"""Paper-only spot margin lab. The only network operation is a public GET."""

import json
import re
import sqlite3
import sys
import time
from decimal import Decimal as D
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
CFG = json.loads((ROOT / "settings.json").read_text())


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def number(value):
    require(
        isinstance(value, str)
        and re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,12})?", value),
        "expected unsigned decimal string",
    )
    return D(value)


CAP, RISK, FEE, RATE, START = map(
    lambda k: number(CFG[k]),
    ("max_leverage", "risk_fraction", "fee_per_side", "hourly_rate", "starting_equity"),
)
require(0 < CAP <= 3 and 0 < RISK <= 1 and START > 0, "unsafe configuration")
TOL = number(CFG.get("entry_tolerance_pct", "0")) / 100
require(TOL <= D("0.02"), "entry tolerance exceeds 2%")
Q = D("0.00000001")


def quote(pair):
    require(
        pair in CFG["pairs"] and re.fullmatch("[A-Z0-9]+USDT", pair), "pair blocked"
    )
    with urlopen(
        "https://api.bybit.com/v5/market/tickers?category=spot&symbol=" + pair,
        timeout=8,
    ) as response:
        data = json.load(response)
    require(
        data["retCode"] == 0 and abs(time.time() - data["time"] / 1000) < 15,
        "bad or stale quote",
    )
    (row,) = data["result"]["list"]
    bid, ask = map(number, (row["bid1Price"], row["ask1Price"]))
    require(row["symbol"] == pair and 0 < bid <= ask, "bad book")
    return bid, ask


def plan(s, book, equity, now):
    require(
        set(s)
        == set(
            "channel id timestamp pair side low high stop target hours leverage".split()
        ),
        "missing or unexpected fields",
    )
    require(
        s["channel"] in CFG["channels"] and s["pair"] in CFG["pairs"],
        "source or pair blocked",
    )
    require(
        isinstance(s["id"], str) and re.fullmatch("[0-9]{1,20}", s["id"]),
        "bad message ID",
    )
    require(
        type(s["timestamp"]) is int and 0 <= now - s["timestamp"] <= 300,
        "stale or future signal",
    )
    require(type(s["hours"]) is int and 1 <= s["hours"] <= 24, "invalid holding period")
    require(s["side"] in ("LONG", "SHORT"), "bad direction")
    long = s["side"] == "LONG"
    low, high, stop, target, requested = [
        number(s[k]) for k in ("low", "high", "stop", "target", "leverage")
    ]
    require(requested >= 1 and equity > 0, "invalid leverage or equity")
    require(
        0 < stop < low <= high < target if long else 0 < target < low <= high < stop,
        "invalid exits",
    )
    bid, ask = book
    entry = ask if long else bid
    require(0 < bid <= ask, "invalid quote")
    require(low * (1 - TOL) <= entry <= high * (1 + TOL), "outside entry tolerance")
    require(
        stop < bid <= ask < target if long else target < bid <= ask < stop,
        "stop breached or target already reached",
    )
    from monitor.sizing import size

    limit = min(CAP, requested, D(3))
    qty, debt = size(equity, entry, stop, long, s["hours"], limit, RISK, FEE, RATE)
    return dict(
        s,
        entry_type="paper_market",
        tolerance_pct=str(TOL * 100),
        entry=str(entry),
        qty=str(qty),
        debt=str(debt),
        opened=now,
        cap=str(limit),
        exposure=str(qty * entry / equity),
    )


def evaluate(p, book, now):
    long = p["side"] == "LONG"
    price = book[0 if long else 1]
    sign = 1 if long else -1
    elapsed = now - p["opened"]
    if sign * (price - D(p["stop"])) <= 0:
        reason = "stop"
    elif sign * (price - D(p["target"])) >= 0:
        reason = "target"
    elif elapsed >= 3600 * p["hours"]:
        reason = "timeout"
    else:
        return None
    qty, entry = D(p["qty"]), D(p["entry"])
    interest = D(p["debt"]) * RATE * (1 + elapsed // 3600) * (1 if long else price)
    pnl = qty * (sign * (price - entry) - FEE * (entry + price)) - interest
    return dict(p, exit=str(price), closed=now, reason=reason, pnl=str(pnl.quantize(Q)))


def database(path):
    db = sqlite3.connect(path, timeout=20, isolation_level=None)
    db.execute(
        "CREATE TABLE IF NOT EXISTS events (key TEXT PRIMARY KEY, state TEXT, data TEXT)"
    )
    return db


def run(db, signal=None, fetch=quote):
    with db:
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute("SELECT key,state,data FROM events ORDER BY rowid").fetchall()
        equity = START + sum(
            D(json.loads(d)["pnl"]) for _, state, d in rows if state == "closed"
        )
        active = [(k, json.loads(d)) for k, state, d in rows if state == "open"]
        if signal is not None:
            key = json.dumps([signal["channel"], signal["id"]])
            require(not any(k == key for k, _, _ in rows), "duplicate")
            require(not active, "one paper trade at a time")
            require(signal["channel"] in CFG["channels"], "channel blocked")
            book = fetch(signal["pair"])
            p = plan(signal, book, equity, int(time.time()))
            db.execute(
                "INSERT INTO events VALUES (?,?,?)", (key, "open", json.dumps(p))
            )
            return p
        if active:
            key, p = active[0]
            out = evaluate(p, fetch(p["pair"]), int(time.time()))
            if out:
                db.execute(
                    "UPDATE events SET state=?,data=? WHERE key=?",
                    ("closed", json.dumps(out), key),
                )
                return out
            return p
        return {"status": "idle", "paper_equity": str(equity)}


if __name__ == "__main__":
    db = database(ROOT / "paper.sqlite")
    cmd = sys.argv[1:]
    if cmd == ["watch"]:
        while True:
            try:
                result = run(db)
                if "reason" in result:
                    print("Paper exit", result["reason"], result["pnl"], flush=True)
            except Exception as exc:
                print("Monitor error:", exc, file=sys.stderr)
            time.sleep(15)
    elif cmd == ["submit"]:
        print(json.dumps(run(db, json.load(sys.stdin)), indent=2))
    elif cmd == ["history"]:
        for row in db.execute(
            "SELECT state,data FROM events ORDER BY rowid DESC LIMIT 20"
        ):
            print(*row)
    elif cmd == ["quote"]:
        print("BTCUSDT bid / ask:", *quote("BTCUSDT"))
    elif cmd == ["check"]:
        print(run(db))
    else:
        sys.exit("Choose quote, submit, history, check or watch")
