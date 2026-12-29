"""Matched paper entries. Only public quotes and SQLite. No exchange client."""

import json
from decimal import Decimal as D
from pathlib import Path

from exits import protected
from instrument import exact
from sizing import size

NAMES = ("conservative", "balanced", "aggressive")
CFG = json.loads(Path(__file__).with_name("settings.json").read_text())
START, RISK, CAP, FEE, RATE = [
    D(CFG[k])
    for k in (
        "starting_equity",
        "risk_fraction",
        "max_leverage",
        "fee_per_side",
        "hourly_rate",
    )
]
HOURS = 24


def weights(name, n):
    if n < 1 or name not in NAMES:
        raise ValueError("invalid exit plan")
    base = {
        "conservative": [60, 30, 10],
        "balanced": [40, 30, 20, 10],
        "aggressive": [20, 20, 20, 15],
    }[name]
    parts = [D(x) / 100 for x in base[:n]]
    if name == "aggressive" and n > 4:
        parts.extend([D(".25") / (n - 4)] * (n - 4))
    parts[-1] = 1 - sum(parts[:-1])
    return parts


def state(name, s, entry, qty, debt, now):
    w = weights(name, len(s.targets))
    return dict(
        reference=s.reference,
        side=s.side,
        entry=str(entry),
        qty=str(qty),
        left=str(qty),
        debt=str(debt),
        opened=now,
        stop=str(s.stop),
        targets=list(map(str, s.targets[: len(w)])),
        weights=list(map(str, w)),
        step=0,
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
        elif sign * (px - goal) >= 0:
            reason = "TP" + str(i + 1)
            price = goal
            if i + 1 < len(p["targets"]):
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
        db.executescript("""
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
        if not exact(s.pair, row):
            return "symbol_mismatch"
        if self.db.execute(
            "SELECT 1 FROM publisher_exits WHERE source=? AND message=?", (source, mid)
        ).fetchone():
            return "publisher_cancelled"
        if self.active:
            return "paper_busy"
        if self.db.execute(
            "SELECT 1 FROM trials WHERE source=? AND message=?", (source, mid)
        ).fetchone():
            return "paper_duplicate"
        if self.db.execute(
            "SELECT 1 FROM trials WHERE pair=? AND opened>?", (s.pair, now - 300)
        ).fetchone():
            return "pair_cooldown"
        equity = {style: START for style in NAMES}
        for style, pnl in self.db.execute("SELECT style,pnl FROM trials"):
            equity[style] += D(pnl)
        long = s.side == "LONG"
        entry = book[1] if long else book[0]
        try:
            lot = row["lotSizeFilter"]
            qty, _ = size(
                min(equity.values()),
                entry,
                s.stop,
                long,
                HOURS,
                min(CAP, D(s.leverage)),
                RISK,
                FEE,
                RATE,
                D(lot["basePrecision"]),
            )
            if qty * entry < D(lot["minOrderAmt"]) or qty > D(lot["maxMarketOrderQty"]):
                return "size_out_of_bounds"
        except (ArithmeticError, ValueError, KeyError):
            return "size_unavailable"
        self.db.execute("SAVEPOINT open_batch")
        try:
            for name in NAMES:
                debt = max(D(0), qty * entry - equity[name]) if long else qty
                payload = state(name, s, entry, qty, debt, now)
                self.db.execute(
                    "INSERT INTO trials VALUES(?,?,?,?,?,NULL,?,?)",
                    (source, mid, name, s.pair, now, "0", json.dumps(payload)),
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
            trades = advance(p, *book[:2], now)
            if trades:
                changes.append(((source, mid, name), p, trades))
        if not changes:
            return
        self.db.execute("SAVEPOINT exit_batch")
        try:
            for key, p, trades in changes:
                closed = now if D(p["left"]) == 0 else None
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
