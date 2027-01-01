"""Matched paper entries. Only public quotes and SQLite. No exchange client."""

import json
from decimal import Decimal as D
from pathlib import Path

import journal
from exits import protected
from instrument import exact
from sizing import size

NAMES = ("conservative", "balanced", "aggressive")
CFG = json.loads(Path(__file__).with_name("settings.json").read_text())
START, RISK, FEE, RATE = [
    D(CFG[k])
    for k in (
        "starting_equity",
        "risk_fraction",
        "fee_per_side",
        "hourly_rate",
    )
]
HOURS = 24


OPTIONS = {
    "mode": ("tp1", "tp2", "tp3"),
    "leverage": ("3x", "10x"),
    "protection": ("off", "on"),
}


def position_limit(db):
    return db.execute("SELECT slots FROM position_limit WHERE id=1").fetchone()[0]


def policy(db):
    row = db.execute(
        "SELECT mode,leverage,protection FROM paper_policy WHERE id=1"
    ).fetchone()
    if not row or any(
        value not in choices for value, choices in zip(row, OPTIONS.values())
    ):
        raise ValueError("Invalid paper settings")
    return dict(zip(OPTIONS, row))


def describe(cfg):
    return f"{cfg['mode'].upper()} · {cfg['leverage']} ceiling · stepped stop {cfg['protection']}"


def state(name, s, entry, qty, debt, now, cfg, primary, ceiling, equity):
    goal = NAMES.index(name)
    return dict(
        primary=primary,
        policy=cfg,
        ceiling=ceiling,
        exposure=str(qty * entry / equity),
        original_stop=str(s.stop),
        goal=goal,
        reference=s.reference,
        side=s.side,
        entry=str(entry),
        qty=str(qty),
        left=str(qty),
        debt=str(debt),
        opened=now,
        stop=str(s.stop),
        targets=list(map(str, s.targets[:3])),
        step=goal,
        pnl="0",
        fee=str(FEE),
        rate=str(RATE),
        expiry=now + 3600 * HOURS,
    )


def advance(p, bid, ask, now):
    """At a gap, all crossed targets execute at their stated prices. Stops use the observed book."""
    sign = 1 if p["side"] == "LONG" else -1
    px = bid if sign == 1 else ask
    entry, qty = D(p["entry"]), D(p["qty"])
    fills = []
    while D(p["left"]) > 0:
        i = p["step"]
        goal = D(p["targets"][i])
        price = px
        amount = D(p["left"])
        if sign * (px - D(p["stop"])) <= 0:
            reason = "stop"
        elif p.get("publisher_exit"):
            reason = "publisher_exit"
        elif now >= p["expiry"]:
            reason = "timeout"
        elif "goal" in p and sign * (px - goal) < 0:
            if p["policy"]["protection"] == "on":
                for j in range(i):
                    if sign * (px - D(p["targets"][j])) >= 0:
                        improved = entry if j == 0 else D(p["targets"][j - 1])
                        if sign * (improved - D(p["stop"])) > 0:
                            p["stop"] = str(improved)
            break
        elif sign * (px - goal) >= 0:
            reason = "TP" + str(i + 1)
            price = goal
            if "goal" not in p and i + 1 < len(p["targets"]):
                amount = qty * D(p["weights"][i])
            p["step"] += 1
        else:
            break
        debt = D(p["debt"]) * amount / qty
        interest = (
            debt
            * D(p["rate"])
            * (1 + int(max(0, now - p["opened"]) // 3600))
            * (price if sign == -1 else 1)
        )
        fees = amount * (entry + price) * D(p["fee"])
        net = amount * sign * (price - entry) - fees - interest
        p["pnl"] = str(D(p["pnl"]) + net)
        p["left"] = str(D(p["left"]) - amount)
        fills.append(
            (reason, str(price), str(amount), str(fees), str(interest), str(net))
        )
    return fills


class Paper:
    def __init__(self, db):
        self.db = db
        journal.initialize(db)
        db.executescript("""
        CREATE TABLE IF NOT EXISTS position_limit(
            id INTEGER PRIMARY KEY CHECK(id=1), slots INTEGER NOT NULL CHECK(typeof(slots)='integer' AND slots BETWEEN 1 AND 10));
        INSERT OR IGNORE INTO position_limit VALUES(1,1);
        CREATE TABLE IF NOT EXISTS paper_policy(
            id INTEGER PRIMARY KEY CHECK(id=1),mode TEXT CHECK(mode IN ('tp1','tp2','tp3')),
            leverage TEXT CHECK(leverage IN ('3x','10x')), protection TEXT CHECK(protection IN ('on','off')));
        INSERT OR IGNORE INTO paper_policy VALUES(1,'tp1','3x','off');
        CREATE TABLE IF NOT EXISTS publisher_exits(
          source TEXT,message INTEGER,command INTEGER,received REAL,
          PRIMARY KEY(source,message), UNIQUE(source,command));
        CREATE TABLE IF NOT EXISTS trials(
          source TEXT, message INTEGER, style TEXT, pair TEXT, opened REAL,
          closed REAL, pnl TEXT, payload TEXT, PRIMARY KEY(source,message,style));
        CREATE TABLE IF NOT EXISTS fills(
          source TEXT,message INTEGER,style TEXT,at REAL,reason TEXT,price TEXT,
          quantity TEXT,fees TEXT,interest TEXT,net TEXT,
          PRIMARY KEY(source,message,style,reason));
        """)
        self.active = {
            row[0]
            for row in db.execute(
                "SELECT DISTINCT pair FROM trials WHERE closed IS NULL"
            )
        }

    def enter(self, source, mid, s, book, row, now):
        if not protected(s, book):
            return "invalid_stop"
        if row.get("exitOnly"):
            return "instrument_changed"
        if not exact(s.pair, row):
            return "symbol_mismatch"
        if self.db.execute(
            "SELECT 1 FROM publisher_exits WHERE source=? AND message=?", (source, mid)
        ).fetchone():
            return "publisher_cancelled"
        cfg = policy(self.db)
        target = s.target_override or int(cfg["mode"][-1])
        if not 1 <= target <= min(3, len(s.targets)):
            return "missing_target"
        ceiling = min(int(cfg["leverage"][:-1]), s.leverage)
        if row.get("perpetual"):
            ceiling = min(ceiling, int(D(row["maximum"])))
            if ceiling < D(row["minimum"]):
                return "leverage_unavailable"
        slots = position_limit(self.db)
        live = {
            pair: json.loads(raw)
            for pair, raw in self.db.execute(
                "SELECT pair,payload FROM trials WHERE closed IS NULL AND COALESCE(json_extract(payload,'$.primary'),1)=1"
            )
        }
        if len(live) >= slots:
            return "paper_busy"
        if s.pair in live:
            return "pair_busy"
        if self.db.execute(
            "SELECT 1 FROM trials WHERE source=? AND message=?", (source, mid)
        ).fetchone():
            return "paper_duplicate"
        if self.db.execute(
            "SELECT 1 FROM trials WHERE pair=? AND opened>?", (s.pair, now - 300)
        ).fetchone():
            return "pair_cooldown"
        equity = START + sum(
            (
                D(pnl)
                for pnl, raw in self.db.execute(
                    "SELECT pnl,payload FROM trials WHERE closed IS NOT NULL"
                )
                if json.loads(raw).get("primary")
            ),
            D(0),
        )
        # Comparison strategies mirror a single allocation. Do not spend it again.
        reserved = sum(
            (D(p.get("allocation", str(equity))) for p in live.values()), D(0)
        )
        equity = min(equity / slots, equity - reserved)
        if equity <= 0:
            return "capital_reserved"
        long = s.side == "LONG"
        entry = book[1] if long else book[0]
        try:
            lot = row["lotSizeFilter"]
            qty, required_debt = size(
                equity,
                entry,
                s.stop,
                long,
                HOURS,
                D(ceiling),
                RISK,
                FEE,
                RATE,
                D(lot["basePrecision"]),
                paper_cap=int(cfg["leverage"][:-1]),
            )
            if (
                row.get("venue") == "Gate"
                and not row.get("perpetual")
                and required_debt > 0
                and not row.get("borrowQuote" if long else "borrowBase")
            ):
                return "borrowing_unavailable"
            if (
                qty < D(lot.get("minOrderQty", "0"))
                or qty * entry > D(lot.get("maxOrderAmt", "Infinity"))
                or qty * entry < D(lot["minOrderAmt"])
                or qty > D(lot["maxMarketOrderQty"])
            ):
                return "size_out_of_bounds"
        except (ArithmeticError, ValueError, KeyError):
            return "size_unavailable"
        self.db.execute("SAVEPOINT open_batch")
        try:
            for name in NAMES[: len(s.targets)]:
                debt = max(D(0), qty * entry - equity) if long else qty
                payload = state(
                    name,
                    s,
                    entry,
                    qty,
                    debt,
                    now,
                    cfg,
                    name == NAMES[target - 1],
                    ceiling,
                    equity,
                )
                payload["venue"] = row.get("venue", "fixture")
                payload["perpetual"] = bool(row.get("perpetual"))
                if payload["perpetual"]:
                    payload["rate"] = "0"
                    payload["debt"] = "0"
                payload["allocation"] = str(equity)
                self.db.execute(
                    "INSERT INTO trials VALUES(?,?,?,?,?,NULL,?,?)",
                    (source, mid, name, s.pair, now, "0", json.dumps(payload)),
                )
                if payload["primary"] and payload["venue"] == "Gate":
                    action = "Sell" if long else "Buy to close"
                    journal.event(
                        self.db,
                        source,
                        mid,
                        "Paper opened",
                        f"{s.pair} · {s.side} · Gate {'USDT perpetual' if payload['perpetual'] else 'spot'}\n"
                        f"Filled {qty:f} {s.pair[:-4]} at {entry:f} USDT\n"
                        f"TP{target} · {action} 100% at {s.targets[target - 1]:f} USDT\n"
                        f"Stop loss · {s.stop:f} USDT"
                        + (" · stepped" if cfg["protection"] == "on" else ""),
                        True,
                    )
            self.db.execute("RELEASE open_batch")
        except Exception:
            self.db.execute("ROLLBACK TO open_batch")
            self.db.execute("RELEASE open_batch")
            raise
        self.active.add(s.pair)
        return "paper_opened"

    def tick(self, pair, book, now):
        if pair not in self.active or not book or not 0 <= now - book[2] <= 4:
            return
        rows = self.db.execute(
            "SELECT source,message,style,payload,command FROM trials LEFT JOIN publisher_exits USING(source,message) WHERE pair=? AND closed IS NULL",
            (pair,),
        ).fetchall()
        changes = []
        for source, mid, name, data, command in rows:
            p = json.loads(data)
            if book[2] < p["opened"]:
                continue
            if command is not None:
                p["publisher_exit"] = True
            previous_stop = p["stop"]
            trades = advance(p, *book[:2], now)
            if trades or p["stop"] != previous_stop:
                changes.append(((source, mid, name), p, trades))
        if not changes:
            return
        self.db.execute("SAVEPOINT exit_batch")
        try:
            for key, p, trades in changes:
                closed = now if D(p["left"]) == 0 else None
                if p.get("primary") and p.get("venue") == "Gate":
                    if closed:
                        journal.event(
                            self.db,
                            key[0],
                            key[1],
                            "Paper closed",
                            f"{trades[-1][0]} at {trades[-1][1]} · net {D(p['pnl']):.4f} USDT",
                            True,
                        )
                    else:
                        journal.event(
                            self.db,
                            key[0],
                            key[1],
                            "Protection",
                            f"Stop moved to {p['stop']}",
                        )
                self.db.executemany(
                    "INSERT INTO fills VALUES(?,?,?,?,?,?,?,?,?,?)",
                    [(*key, now, *fill) for fill in trades],
                )
                self.db.execute(
                    "UPDATE trials SET closed=?,pnl=?,payload=? WHERE source=? AND message=? AND style=?",
                    (closed, p["pnl"], json.dumps(p), *key),
                )
            self.db.execute("RELEASE exit_batch")
        except Exception:
            self.db.execute("ROLLBACK TO exit_batch")
            self.db.execute("RELEASE exit_batch")
            raise
        if not self.db.execute(
            "SELECT 1 FROM trials WHERE pair=? AND closed IS NULL", (pair,)
        ).fetchone():
            self.active.discard(pair)
