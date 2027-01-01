"""Owner-only spot simulator. Public Bybit reads only, no API key or order endpoint."""

import json
import re
import sqlite3
import threading
import time
import urllib.request
from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_UP
from decimal import Decimal as D
from pathlib import Path

import channel_admin
import preferences

DB = Path("/var/lib/spotlab-control/manual.sqlite")
FEE = D("0.001")
HELP = """Manual spot simulator · 1x
/order buy BTC with 100 USDT stop loss 2% take profit 5%
/order hold BTC with 100 USDT  (no stop or target)
/order convert 100 USDT to BTC SL 2% TP 5%
/order sell BTC  (entire manual position)
/portfolio  Manual paper wallet
/cancel  Discard preview
Reply yes directly to one preview before it expires. No exchange orders."""
NUMBER = r"[0-9]{1,9}(?:\.[0-9]{1,8})?"
COIN = r"[A-Z0-9]{2,15}"
LEVELS = rf" (?:SL|STOP LOSS) ({NUMBER})%(?: (?:TP|TAKE PROFIT) ({NUMBER})%)?"


class Reject(Exception):
    pass


def symbol(s):
    if s.endswith("USDT"):
        raise Reject("Use the base ticker alone, e.g. BTC.")
    return {"BITCOIN": "BTC", "ETHEREUM": "ETH"}.get(s, s)


def parse(text):
    if not text.isascii():
        raise Reject("Use an exact ASCII ticker.")
    text = " ".join(text.upper().split())
    m = re.fullmatch(rf"/ORDER HOLD ({COIN}) WITH ({NUMBER}) USDT", text)
    if m and D(m[2]) > 0:
        return symbol(m[1]), D(m[2]), None, None
    m = re.fullmatch(rf"/ORDER SELL ({COIN})", text)
    if m:
        return symbol(m[1]), None, None, None
    m = re.fullmatch(
        rf"/ORDER BUY ({COIN}) (?:FOR |WITH )?({NUMBER}) USDT" + LEVELS, text
    )
    if m:
        base, amount, sl, tp = m.groups()
    else:
        m = re.fullmatch(rf"/ORDER CONVERT ({NUMBER}) USDT TO ({COIN})" + LEVELS, text)
        if not m:
            raise Reject(HELP)
        amount, base, sl, tp = m.groups()
    if not (0 < D(amount) and 0 < D(sl) < 100 and (tp is None or D(tp) > 0)):
        raise Reject(
            "Use a positive amount, stop below 100% and positive optional target."
        )
    return symbol(base), D(amount), D(sl), D(tp) if tp else None


def public(endpoint, pair):
    url = f"https://api.bybit.com/v5/market/{endpoint}?category=spot&symbol={pair}"
    if endpoint == "orderbook":
        url += "&limit=1"
    if endpoint == "kline":
        url += "&interval=15&limit=21"
    with urllib.request.urlopen(url, timeout=4) as response:
        data = json.load(response)
    if data["retCode"] != 0:
        raise Reject("Bybit rejected this market lookup. Check the pair.")
    return data["result"]


class Market:
    def __init__(self):
        self.cache = {}

    def rules(self, pair, refresh=False):
        if (
            not refresh
            and pair in self.cache
            and time.monotonic() < self.cache[pair][0]
        ):
            return self.cache[pair][1]
        rows = public("instruments-info", pair)["list"]
        if (
            len(rows) != 1
            or rows[0]["symbol"] != pair
            or rows[0]["quoteCoin"] != "USDT"
            or rows[0]["baseCoin"] + "USDT" != pair
            or rows[0]["status"] != "Trading"
        ):
            raise Reject("No active spot market for this pair.")
        row = rows[0]
        lot = row["lotSizeFilter"]
        rules = tuple(
            map(
                D,
                [
                    row["priceFilter"]["tickSize"],
                    lot["basePrecision"],
                    lot["minOrderQty"],
                    lot["maxMarketOrderQty"],
                    lot["minOrderAmt"],
                    lot["maxOrderAmt"],
                ],
            )
        )
        if not all(n.is_finite() and n > 0 for n in rules):
            raise Reject("Invalid trading rules.")
        self.cache[pair] = (time.monotonic() + 900, rules)
        return rules

    def book(self, pair):
        r = public("orderbook", pair)
        bid, bsize = map(D, r["b"][0])
        ask, asize = map(D, r["a"][0])
        if (
            r["s"] != pair
            or not 0 <= time.time() - r["ts"] / 1000 <= 4
            or not 0 < bid <= ask
            or not all(n.is_finite() and n > 0 for n in (bid, bsize, ask, asize))
        ):
            raise Reject("No fresh two-sided price. Try again.")
        return bid, bsize, ask, asize


def step(value, increment, rounding):
    return (value / increment).to_integral_value(rounding=rounding) * increment


def fmt(n):
    return format(n.normalize(), "f")


@dataclass(frozen=True)
class Plan:
    base: str
    budget: D | None
    sl: D | None
    tp: D | None
    price: D
    qty: D
    stop: D | None
    target: D | None
    position: int | None
    hold: bool = False

    def preview(self, cfg=preferences.DEFAULTS):
        gross = self.qty * self.price
        side = "Buy" if self.budget else "Sell entire manual position"
        lines = [
            "PAPER ONLY · Spot market · 1x · no borrowing",
            f"{side} {fmt(self.qty)} {self.base} at ~{fmt(self.price)} USDT",
            f"Value {fmt(gross)} USDT · estimated fee {fmt(gross * FEE)} USDT",
        ]
        if self.hold:
            lines.extend(
                [
                    f"Max spend incl. fee {fmt(self.budget)} USDT",
                    "HOLD · NO STOP LOSS · NO TAKE PROFIT. No automatic exit. Sell manually.",
                ]
            )
        elif self.budget:
            lines.extend(
                [
                    f"Max spend incl. fee {fmt(self.budget)} USDT",
                    f"Stop loss {fmt(self.sl)}% → {fmt(self.stop)} USDT",
                    f"Take profit {fmt(self.tp)}% → {fmt(self.target)} USDT"
                    if self.tp
                    else "Take profit off",
                ]
            )
        else:
            lines.append(
                f"Estimated proceeds {fmt(gross * (1 - FEE))} USDT. Ends position and exits."
            )
        lines.append(
            f"Reply yes to this message within {cfg['ttl']}s or /cancel. Max price change {cfg['drift']}%. Size and exits recalculate at the simulated fill. Stops can slip."
        )
        return "\n".join(lines)


def connect(path):
    db = sqlite3.connect(path, timeout=5, check_same_thread=False)
    db.row_factory = sqlite3.Row
    return db


def initialize(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS preferences(owner INTEGER,name TEXT,value TEXT,PRIMARY KEY(owner,name));
    CREATE TABLE IF NOT EXISTS wallet(owner INTEGER PRIMARY KEY, cash TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS manual(id INTEGER PRIMARY KEY, owner INTEGER, base TEXT, qty TEXT,
      price TEXT, cost TEXT, stop TEXT NOT NULL, target TEXT, opened REAL, closed REAL,
      exit_price TEXT, reason TEXT, net TEXT, request INTEGER, UNIQUE(owner,request));
    CREATE UNIQUE INDEX IF NOT EXISTS one_manual ON manual(owner,base) WHERE closed IS NULL;
    """)


def cash(db, owner):
    row = db.execute("SELECT cash FROM wallet WHERE owner=?", (owner,)).fetchone()
    return D(row[0]) if row else D(1000)


def positions(db, owner):
    return db.execute(
        "SELECT * FROM manual WHERE owner=? AND closed IS NULL", (owner,)
    ).fetchall()


def portfolio(db, owner):
    lines = [f"Manual paper wallet · {cash(db, owner):,.4f} USDT available"]
    for r in positions(db, owner):
        lines.append(
            f"{r['qty']} {r['base']} at {r['price']} · SL {r['stop']} · TP {r['target'] or 'off'}"
        )
    recent = db.execute(
        "SELECT base,reason,net FROM manual WHERE owner=? AND closed IS NOT NULL ORDER BY closed DESC LIMIT 3",
        (owner,),
    ).fetchall()
    if recent:
        lines.append("Recently closed")
    for r in recent:
        lines.append(f"{r['base']} · {r['reason']} · {D(r['net']):+.4f} USDT net")
    return "\n".join(lines)


def plan(db, owner, params, market, refresh=False):
    base, budget, sl, tp = params
    pair = base + "USDT"
    rows = positions(db, owner)
    current = next((r for r in rows if r["base"] == base), None)
    if budget is None and not current:
        raise Reject("No manual position in this asset.")
    if budget is not None:
        if current:
            raise Reject(
                f"You already hold {base}. See /portfolio or use /order to review a sale."
            )
        if len(rows) >= 5:
            raise Reject("All five manual slots are full. See /portfolio.")
        if budget > cash(db, owner):
            raise Reject("Insufficient manual paper USDT.")
    tick, precision, lo, hi, min_value, max_value = market.rules(pair, refresh)
    bid, bsize, ask, asize = market.book(pair)
    stop = target = None
    if budget is not None:
        qty = step(budget / (ask * (1 + FEE)), precision, ROUND_DOWN)
        price = ask
        if sl is not None:
            stop = step(ask * (1 - sl / 100), tick, ROUND_UP)
        if tp is not None:
            target = step(ask * (1 + tp / 100), tick, ROUND_DOWN)
        if (sl is not None and not 0 < stop < bid) or (
            target is not None and target <= ask
        ):
            raise Reject("Exit too close to the spread or tick size.")
    else:
        qty = D(current["qty"])
        price = bid
    if (
        not lo <= qty <= hi
        or not min_value <= qty * price <= max_value
        or qty > (asize if budget else bsize)
        or qty % precision
    ):
        raise Reject("Outside Bybit size limits or insufficient best-price liquidity.")
    return Plan(
        base,
        budget,
        sl,
        tp,
        price,
        qty,
        stop,
        target,
        current["id"] if current else None,
        hold=budget is not None and sl is None,
    )


def close(db, row, price, reason):
    received = D(row["qty"]) * price * (1 - FEE)
    changed = db.execute(
        "UPDATE manual SET closed=?,exit_price=?,reason=?,net=? WHERE id=? AND closed IS NULL",
        (time.time(), fmt(price), reason, fmt(received - D(row["cost"])), row["id"]),
    ).rowcount
    if not changed:
        raise Reject("Position already closed.")
    db.execute(
        "UPDATE wallet SET cash=? WHERE owner=?",
        (fmt(cash(db, row["owner"]) + received), row["owner"]),
    )


def execute(db, owner, request, p):
    with db:
        db.execute("BEGIN IMMEDIATE")
        if p.budget is not None:
            cost = p.qty * p.price * (1 + FEE)
            balance = cash(db, owner)
            if (
                (
                    p.hold
                    and (p.stop is not None or p.sl is not None or p.target is not None)
                )
                or (not p.hold and (p.stop is None or not 0 < p.stop < p.price))
                or not 0 < cost <= p.budget <= balance
            ):
                raise Reject("Invalid protected purchase.")
            db.execute(
                "INSERT INTO manual(owner,base,qty,price,cost,stop,target,opened,request) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    owner,
                    p.base,
                    fmt(p.qty),
                    fmt(p.price),
                    fmt(cost),
                    "off" if p.hold else fmt(p.stop),
                    fmt(p.target) if p.target else None,
                    time.time(),
                    request,
                ),
            )
            db.execute(
                "INSERT OR REPLACE INTO wallet VALUES(?,?)",
                (owner, fmt(balance - cost)),
            )
        else:
            row = db.execute(
                "SELECT * FROM manual WHERE owner=? AND id=? AND closed IS NULL",
                (owner, p.position),
            ).fetchone()
            if not row:
                raise Reject("Position changed. Review /portfolio.")
            close(db, row, p.price, "manual")
    exits = ""
    if p.budget is not None:
        exits = (
            f"Take profit · sell at {fmt(p.target)} USDT"
            if p.target
            else "Take profit · off"
        ) + "\n"
        exits += (
            f"Stop loss · {fmt(p.stop)} USDT" if p.stop else "Holding · no stop loss"
        ) + "\n"
    return (
        f"Paper fill · {fmt(p.qty)} {p.base} at {fmt(p.price)} USDT\n"
        + exits
        + portfolio(db, owner)
    )


def check_exits(db, market):
    rows = db.execute(
        "SELECT * FROM manual WHERE closed IS NULL AND stop != 'off'"
    ).fetchall()
    for row in rows:
        try:
            bid, size, _, _ = market.book(row["base"] + "USDT")
            if bid <= D(row["stop"]):
                reason = "stop"
            elif row["target"] and bid >= D(row["target"]):
                reason = "target"
            else:
                continue
            with db:
                close(db, row, bid, reason)
        except Exception as exc:
            print("Manual quote/exit unavailable", type(exc).__name__, flush=True)


def watch(path):
    db = connect(path)
    market = Market()
    while True:
        try:
            check_exits(db, market)
        except Exception as exc:
            print("Manual watch failure", type(exc).__name__, flush=True)
        time.sleep(3)


class Desk:
    def __init__(self, db, market):
        self.db = db
        initialize(db)
        self.market = market
        self.lock = threading.Lock()
        self.guide = None
        self.prompt = None
        self.generation = 0
        self.review_gate = None
        self.pending = None

    def propose(self, owner, request, params, send, gate, generation):
        with self.lock:
            if generation != self.generation or not gate():
                return False
            cfg = preferences.load(self.db, owner)
            if self.pending and time.monotonic() - self.pending[2] < int(cfg["ttl"]):
                return False
            p = plan(self.db, owner, params, self.market)
            if p.hold or p.stop is None or p.target is None or not gate(p):
                return False
            started = time.monotonic()
            message = send(p.preview(cfg))
            self.pending = (owner, message["message_id"], started, request, params, p)
            self.review_gate = gate
            return True

    def offer_signal(self, owner, result, send, cfg, generation):
        with self.lock:
            if generation != self.generation or preferences.load(self.db, owner) != cfg:
                return
            if self.pending and time.monotonic() - self.pending[2] < int(cfg["ttl"]):
                return
            started = time.monotonic()
            reply = send(
                result["preview"]
                + f"\nReply yes to this message within {min(90, int(cfg['ttl']))}s or /cancel."
            )
            self.pending = (
                owner,
                reply["message_id"],
                started,
                None,
                "signal",
                (result["review"], cfg),
            )

    def begin_draft(self):
        with self.lock:
            self.pending = None
            self.generation += 1
            return self.generation

    def finish_draft(self, generation, owner, request, command, send, paused):
        with self.lock:
            if generation != self.generation:
                return
            self._handle(owner, dict(text=command, message_id=request), send, paused)

    def handle(self, owner, msg, send, paused):
        with self.lock:
            if msg["text"].strip().split(maxsplit=1)[0].lower() in (
                "/order",
                "/pause",
                "/cancel",
                "no",
            ):
                self.generation += 1
            return self._handle(owner, msg, send, paused)

    def _handle(self, owner, msg, send, paused):
        text = msg["text"].strip()
        word = text.split(maxsplit=1)[0].lower() if text else ""
        if word == "/pause":
            self.pending = None
            return False
        if word not in (
            "/order",
            "/cancel",
            "/portfolio",
            "/signals",
            "/mode",
            "/positions",
            "/leverage",
            "/protection",
            "/validate",
            "/backtest",
            "/approve",
            "/disable",
            "/findchannel",
            "/addchannel",
            "/removechannel",
            "/settings",
        ) and text.lower() not in (
            "yes",
            "no",
        ):
            return False
        try:
            result = self.route(owner, msg, text, word, send, paused)
        except Reject as exc:
            result = str(exc)
        except Exception as exc:
            print("Manual request failure", type(exc).__name__, flush=True)
            result = "Manual request failed. Check /portfolio before trying again."
        if result:
            send(result)
        return True

    def route(self, owner, msg, text, word, send, paused):
        cfg = preferences.load(self.db, owner)
        if word in (
            "/addchannel",
            "/removechannel",
            "/findchannel",
            "/signals",
            "/mode",
            "/positions",
            "/leverage",
            "/protection",
            "/validate",
            "/backtest",
            "/approve",
            "/disable",
        ):
            replacing = self.pending and time.monotonic() - self.pending[2] < int(
                cfg["ttl"]
            )
            if word not in ("/findchannel", "/signals", "/validate", "/backtest"):
                self.pending = None
                self.generation += 1
            arg = text[len(word) :].strip()
            if len(arg) > 100:
                return "Search with a shorter name, username or ID."
            result = channel_admin.request(owner, word[1:], arg)
            if "ticket" not in result:
                return result["message"]
            started = time.monotonic()
            reply = send(
                (
                    "This replaces your previous unconfirmed preview.\n"
                    if replacing
                    else ""
                )
                + result["message"]
                + f"\nReply yes to this message within {cfg['ttl']}s or /cancel."
            )
            self.pending = (
                owner,
                reply["message_id"],
                started,
                msg["message_id"],
                "channel",
                result["ticket"],
            )
            return None
        if word == "/settings":
            if text.lower() == "/settings":
                return preferences.show(cfg)
            self.pending = None
            self.generation += 1
            change = preferences.change(text)
            if not change:
                return "Invalid setting. " + preferences.show(cfg)
            key, value = change
            if key == "sources" and not channel_admin.valid_selection(value):
                return "Use active codes from /channels."
            note = (
                " Filtered captions will be sent to Nous."
                if change == ("captions", "on")
                else ""
            )
            started = time.monotonic()
            reply = send(
                f"Change {key} from {cfg[key]} to {value}?{note} Reply yes to this message within {cfg['ttl']}s or /cancel."
            )
            self.pending = (
                owner,
                reply["message_id"],
                started,
                msg["message_id"],
                None,
                change,
            )
            return None
        if word == "/portfolio":
            return portfolio(self.db, owner)
        if word in ("/cancel", "no"):
            self.pending = None
            return "Preview cleared. Existing positions unchanged."
        if word == "/order":
            self.pending = None
            params = parse(text)
            if params[1] is not None and paused():
                raise Reject("New entries paused.")
            p = plan(self.db, owner, params, self.market)
            started = time.monotonic()
            preview = send(p.preview(cfg))
            self.review_gate = None
            self.pending = (
                owner,
                preview["message_id"],
                started,
                msg["message_id"],
                params,
                p,
            )
            return None
        if not self.pending:
            raise Reject("No pending preview. Use /order.")
        who, mid, start, request, params, previous = self.pending
        if owner != who or (msg.get("reply_to_message") or {}).get("message_id") != mid:
            raise Reject(
                "Tap Confirm on the current preview or swipe that message and reply yes."
            )
        self.pending = None
        if time.monotonic() - start >= int(cfg["ttl"]):
            raise Reject("Preview expired. Request another.")
        if params == "signal":
            if paused() or cfg != previous[1] or time.monotonic() - start >= 90:
                return "Signal expired or settings changed."
            return channel_admin.request(owner, "confirm_signal", previous[0])[
                "message"
            ]
        if params == "channel":
            return channel_admin.request(owner, "apply", previous)["message"]
        if params is None:
            with self.db:
                self.db.execute(
                    "INSERT OR REPLACE INTO preferences VALUES(?,?,?)",
                    (owner, *previous),
                )
            self.generation += 1
            return "Saved. " + preferences.show(preferences.load(self.db, owner))
        if previous.budget is not None and paused():
            raise Reject("New entries paused.")
        current = plan(self.db, owner, params, self.market, True)
        if (
            time.monotonic() - start >= int(cfg["ttl"])
            or current.position != previous.position
            or abs(current.price - previous.price)
            > previous.price * D(cfg["drift"]) / 100
        ):
            raise Reject("Preview expired or changed. Request a new preview.")
        if self.review_gate is not None and not self.review_gate(current):
            raise Reject("Review expired or withdrawn. No trade.")
        return execute(self.db, owner, request, current)
