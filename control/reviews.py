"""Selected evidence only. Hermes may abstain, never choose prices or authorize entry."""

import json
import re
import time
from decimal import Decimal as D

import orders
import preferences


def evidence(item, cfg):
    pair = item["base"] + "USDT"
    if not re.fullmatch(r"[A-Z0-9]{2,15}USDT", pair):
        raise ValueError()
    candles = orders.public("kline", pair)
    rows = candles["list"]
    if (
        candles["symbol"] != pair
        or len(rows) != 21
        or not 0 <= time.time() - int(rows[0][0]) / 1000 < 900
        or any(int(a[0]) - int(b[0]) != 900000 for a, b in zip(rows, rows[1:]))
    ):
        raise ValueError("stale candle history")
    closed = rows[1:]
    low = min(D(r[3]) for r in closed)
    high = max(D(r[2]) for r in closed)
    bid, _, ask, _ = orders.Market().book(pair)
    if not 0 < low < bid <= ask < high:
        return None
    sl = ((ask - low) * 100 / ask).quantize(D(".01"))
    tp = ((high - ask) * 100 / ask).quantize(D(".01"))
    if not D("0.50") <= sl <= D(cfg["maxstop"]) or tp - D(".20") < D(cfg["reward"]) * (
        sl + D(".20")
    ):
        return None
    move = ((D(closed[0][4]) / D(closed[4][4]) - 1) * 100).quantize(D(".01"))
    return dict(
        base=item["base"],
        facts=item["facts"],
        ask=orders.fmt(ask),
        low=orders.fmt(low),
        high=orders.fmt(high),
        hour_pct=orders.fmt(move),
        sl=orders.fmt(sl),
        tp=orders.fmt(tp),
    )


def verdict(answer):
    prefix = "Hermes · simulation only\n"
    if not answer.startswith(prefix):
        return None
    try:
        result = json.loads(answer[len(prefix) :])
    except ValueError:
        return None
    if (
        not isinstance(result, dict)
        or set(result) != {"decision", "case", "risk"}
        or result["decision"] != "review"
    ):
        return None
    for key in ("case", "risk"):
        if not isinstance(result[key], str):
            return None
        result[key] = result[key].translate(str.maketrans("–—−‑‘’", "----''"))
        if not re.fullmatch(
            r"[a-zA-Z0-9 .,()%+'’:-]{12,500}", result[key]
        ) or re.search(
            r"\b(?:yes|approve|confirm|guaranteed|reply|password|execute)\b|[a-z0-9]\.[a-z]{2,}\b",
            result[key],
            re.I,
        ):
            return None
    return result["case"] + "\nRisk · " + result["risk"]


def current(read, owner, item, paused):
    data = read()
    return (
        not paused()
        and data["owner"] == owner
        and 0 <= time.time() - data["updated"] <= 25
        and item in data.get("reviews", [])
        and 0 <= time.time() - item["stamp"] <= 300
    )


def process(desk, db, read, paused, explain, send):
    data = read()
    owner = data["owner"]
    cfg = preferences.load(db, owner)
    if cfg["reviews"] != "on":
        return
    if paused() or not data.get("reviews") or time.time() - data["updated"] > 25:
        return
    if db.execute(
        "SELECT 1 FROM reviewed WHERE stamp>?",
        (time.time() - int(cfg["cooldown"]) * 60,),
    ).fetchone():
        return
    for item in reversed(data["reviews"]):
        source = item["source"]
        index = (
            data.get("tracked", {})
            .get(source, {})
            .get("code", list(data["channels"]).index(source) + 1)
        )
        code = "c" + str(index)
        if cfg["sources"] != "all" and code not in cfg["sources"].split(","):
            continue
        mid = item["message"]
        if not current(read, owner, item, paused):
            continue
        with db:
            if not db.execute(
                "INSERT OR IGNORE INTO reviewed VALUES(?,?,0)", (source, mid)
            ).rowcount:
                continue
        generation = desk.generation
        ev = evidence(item, cfg)
        if not ev:
            continue
        with db:
            db.execute(
                "UPDATE reviewed SET stamp=? WHERE source=? AND message=?",
                (time.time(), source, mid),
            )
        if not current(read, owner, item, paused) or preferences.load(db, owner) != cfg:
            return
        ev["caption"] = item.get("caption", "") if cfg["captions"] == "on" else ""
        reason = verdict(explain(dict(review=ev)))
        if not reason:
            return

        def gate(plan=None):
            if not current(read, owner, item, paused):
                return False
            if plan is None:
                return True
            price = plan.price
            fees = orders.FEE
            risk = price * (1 + fees) - plan.stop * (1 - fees)
            reward = plan.target * (1 - fees) - price * (1 + fees)
            return (
                abs(price - D(ev["ask"])) <= D(ev["ask"]) * D(cfg["drift"]) / 100
                and D(ev["low"]) < price < D(ev["high"])
                and reward >= risk * D(cfg["reward"])
            )

        def notify(body):
            return send(
                owner,
                f"Analysis review · C{index} {data.get('tracked', {}).get(source, {}).get('title', source)} #{mid} · {ev['base']}\nPublisher gave no verified entry instruction.\n"
                f"Tags · {', '.join(item['facts'])}\nLast 20 closed 15m candles · {ev['low']}–{ev['high']} USDT. 1h move {ev['hour_pct']}%.\n"
                f"Hermes · {reason}\nModelled exits based on that range.\n" + body,
            )

        # Separate namespace from positive Telegram user message IDs.
        request = -index * 10**12 - mid
        params = (item["base"], D(cfg["budget"]), D(ev["sl"]), D(ev["tp"]))
        desk.propose(owner, request, params, notify, gate, generation)
        return


def loop(desk, read, paused, explain, send):
    db = orders.connect(orders.DB)
    db.execute(
        "CREATE TABLE IF NOT EXISTS reviewed(source TEXT,message INTEGER,stamp REAL,PRIMARY KEY(source,message))"
    )
    while True:
        try:
            process(desk, db, read, paused, explain, send)
        except Exception as exc:
            print("Analysis review skipped", type(exc).__name__, flush=True)
        time.sleep(5)
