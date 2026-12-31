"""Exercise the deployed paper pipeline in memory. No production registry writes."""

import asyncio
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path

from telethon import TelegramClient
from telethon.sessions import MemorySession
from telethon.tl.types import (
    Message,
    MessageFwdHeader,
    PeerChannel,
    UpdateEditChannelMessage,
    UpdateNewChannelMessage,
)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from listener import connect, register
from market import catalog
from pipeline import Pipeline
from registry import Registry
from summary import PROFILES
from templates import recognize


def historical_open(pair, posted):
    start = (posted // 60 + 1) * 60000
    url = f"https://api.bybit.com/v5/market/kline?category=spot&symbol={pair}&interval=1&start={start}&end={start + 59999}&limit=1"
    with urllib.request.urlopen(url, timeout=6) as response:
        data = json.load(response)
    row = data["result"]
    if (
        data["retCode"]
        or row["category"] != "spot"
        or row["symbol"] != pair
        or int(row["list"][0][0]) != start
    ):
        raise ValueError("missing historical candle")
    return D(row["list"][0][1])


async def exercise(
    body,
    posted,
    rows,
    completion,
    price=historical_open,
    *,
    extra=False,
    metrics=None,
    delay=None,
):
    if os.getenv("SPOTLAB_VIEW") or not __debug__:
        raise RuntimeError("Isolated process with assertions required")
    db = connect(":memory:")
    assert not db.execute("PRAGMA database_list").fetchone()[2]
    pipe = Pipeline(db)
    pipe.owner = 1
    pipe.feed.rows = rows
    pipe.feed.updated = time.monotonic()
    client = TelegramClient(MemorySession(), 1, "0" * 32)
    peer = PeerChannel(1234567890)
    reg = Registry(
        db, pipe, client, {-1001234567890: "extra_8" if extra else PROFILES[2]}
    )
    code = "C" + str(db.execute("select code from tracked").fetchone()[0])
    register(client, db, pipe, reg)

    async def rpc(op, arg):
        return await reg.handle(dict(op=op, arg=arg, owner=1))

    preview = await rpc("approve", code)
    assert "enabled" in (await rpc("apply", preview["ticket"]))["message"]
    await asyncio.sleep(1.05)

    async def deliver(edit=False):
        now = datetime.now(timezone.utc)
        m = Message(
            id=42,
            peer_id=peer,
            from_id=peer,
            date=now,
            fwd_from=MessageFwdHeader(date=now - timedelta(seconds=delay))
            if delay is not None
            else None,
            message=body + ("\nTP1 hit" if edit else ""),
            post=True,
            out=False,
            edit_date=now if edit else None,
        )
        event_type = UpdateEditChannelMessage if edit else UpdateNewChannelMessage
        for handler, builder in client.list_event_handlers():
            await builder.resolve(client)
            event = builder.build(event_type(m, 1, 1))
            if event:
                event._set_client(client)
                if builder.filter(event):
                    await handler(event)
        return m

    start = time.perf_counter()
    message = await deliver()
    s = recognize(message)[1]
    assert pipe.feed.status(s.pair) == "listed"
    job = await rpc("signal", code.lower())
    assert job["signal"] and not pipe.paper.active

    def quote(bid, ask):
        pipe.feed.ingest(
            dict(
                topic="orderbook.1." + s.pair,
                type="snapshot",
                ts=int(time.time() * 1000),
                data=dict(s=s.pair, b=[[str(bid), "100000"]], a=[[str(ask), "100000"]]),
            )
        )

    tick = D(rows[s.pair]["priceFilter"]["tickSize"])
    long = s.side == "LONG"

    def book(px):
        quote(px - tick, px) if long else quote(px, px + tick)

    try:
        px = price(s.pair, posted)
        book(px)
        decision = pipe.check(s)[0]
        print("Next minute opening price as quote proxy", px, decision)
    except Exception as exc:
        print("Candle unavailable", type(exc).__name__)
        decision = "missing"
    if decision != "public_checks_only":
        px = s.low
        print("Using synthetic in-range quote")
    book(px)
    assert pipe.check(s)[0] == "public_checks_only"
    begin = time.perf_counter()
    answer = completion({"signal": job["signal"]})
    duration = time.perf_counter() - begin
    book(px)
    payload = json.dumps(dict(key=job["key"], answer=answer))
    result = await rpc("interpreted", payload)
    if delay is not None:
        assert result.get("review") and not pipe.paper.active
        if metrics is not None:
            metrics["simulated_confirmation"] = True
        confirmed = await rpc("confirm_signal", result["review"])
        assert "paper_opened" in confirmed["message"]
    if metrics is not None:
        metrics.update(
            hermes_s=round(duration, 3),
            elapsed_s=round(time.perf_counter() - start, 3),
            verification=result.get("status"),
            price=str(px),
        )
    print(
        "Interpretation",
        result.get("status"),
        "seconds",
        round(duration, 3),
        "handler through entry including candle lookup",
        round(time.perf_counter() - start, 3),
    )
    assert result.get("status") == ("review" if delay is not None else "verified")
    positions = list(
        db.execute("select style,payload from trials where closed is null")
    )
    print("Decision", db.execute("select status from checks").fetchall())
    count = min(3, len(s.targets))
    assert len(positions) == count
    for style, payload_state in positions:
        state = json.loads(payload_state)
        assert (
            D(state["entry"]) == px
            and D(state["stop"]) == s.stop
            and D(state["qty"]) > 0
        )
        assert state["side"] == s.side and list(map(D, state["targets"])) == list(
            s.targets[: len(state["targets"])]
        )
        if metrics is not None:
            metrics.setdefault("positions", {})[style] = state["qty"]
        print(
            style,
            "qty",
            state["qty"],
            "entry",
            state["entry"],
            "stop",
            state["stop"],
            "targets",
            state["targets"],
        )
    assert not await rpc("interpreted", payload)
    await deliver()
    await deliver(True)
    assert (
        not pipe.jobs.pending
        and db.execute("select count(*) from trials").fetchone()[0] == count
    )
    await asyncio.sleep(0.02)
    quote(s.targets[0], s.targets[0] + tick) if long else quote(
        s.targets[0] - tick, s.targets[0]
    )
    await asyncio.sleep(0.02)
    quote(s.stop, s.stop + tick) if long else quote(s.stop - tick, s.stop)
    fills = dict(db.execute("select reason,count(*) from fills group by reason"))
    print("Duplicate, edit and reply replay blocked. Synthetic exit fills", fills)
    assert fills.get("TP1") == 1 and fills.get("stop", 0) == count - 1
    assert (
        db.execute("select count(*) from trials where closed is not null").fetchone()[0]
        == count
    )
    if metrics is not None:
        metrics.update(fills=fills, duplicate_blocked=True)
    db.close()


def main():
    # Explicit one-shot operator action. The production worker remains untouched.
    if not __debug__ or sys.argv[1:] != ["--single-free-check"]:
        raise SystemExit(
            "Use --single-free-check after staging one C3 historical ticket"
        )
    sys.path.insert(0, "/opt/spotlab-control")
    import sqlite3

    import bot
    import channel_admin
    import orders
    import preferences

    owner = json.loads(bot.VIEW.read_text())["owner"]
    db = sqlite3.connect("file:" + str(orders.DB) + "?mode=ro", uri=True)
    cfg = preferences.load(db, owner)
    assert cfg["reviews"] == cfg["captions"] == "on" and not bot.PAUSE.exists()
    assert cfg["sources"] == "all" or "c3" in cfg["sources"].split(",")
    used = db.execute(
        "select used from signal_budget where day=?", (int(time.time() // 86400),)
    ).fetchone()
    assert int(cfg["signals"]) > (used[0] if used else 0)
    rows = catalog()
    item = channel_admin.request(owner, "audit", json.dumps({"key": "single"}))
    asyncio.run(exercise(item["signal"], item["posted"], rows, bot.explain))


if __name__ == "__main__":
    main()
