"""Batch of five owner-authorized tests. No live ledger, exchange or Telegram sends."""

import asyncio
import contextlib
import io
import json
import sqlite3
import sys
from decimal import Decimal as D
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from replay_entry import exercise
from tickets import extract


def prepare(sample, indices):
    if (
        not __debug__
        or sample["end"] - sample["start"] != 864000
        or len(set(indices)) != 5
        or len(indices) != 5
    ):
        raise ValueError("Five distinct examples in a ten-day window required")
    cases = []
    for index in indices:
        if not 1 <= index <= len(sample["posts"]):
            raise ValueError("invalid index")
        item = sample["posts"][index - 1]
        if (
            item["gate"] not in ("original", "previously_edited", "forward")
            or (
                item["gate"] == "forward"
                and (
                    not item.get("supported")
                    or item.get("delay") is None
                    or not 0 <= item["delay"] <= 120
                )
            )
            or item["album"]
            or not sample["start"] <= item["stamp"] < sample["end"]
        ):
            raise ValueError("Unsupported or stale replay post")
        reason, s = extract(item["text"])
        if reason != "ticket" or not s or s in [case[2] for case in cases]:
            raise ValueError("Incomplete or repeated example")
        cases.append((index, item, s))
    return cases


async def run(sample, indices, completion):
    for index, item, s in prepare(sample, indices):
        row = dict(
            symbol=s.pair,
            baseCoin=s.pair[:-4],
            quoteCoin="USDT",
            status="Trading",
            marginTrading="utaOnly",
            priceFilter=dict(tickSize="0.00000001"),
            lotSizeFilter=dict(
                basePrecision="0.000001", minOrderAmt="5", maxMarketOrderQty="100000000"
            ),
        )
        result = dict(
            index=index,
            posted=item["stamp"],
            source=item["gate"],
            pair=s.pair,
            side=s.side,
            entry=[str(s.low), str(s.high)],
            stop=str(s.stop),
            targets=list(map(str, s.targets)),
            cap=min(3, s.leverage),
        )
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                await exercise(
                    item["text"],
                    item["stamp"],
                    {s.pair: row},
                    completion,
                    price=lambda *_: (s.low + s.high) / D(2),
                    extra=True,
                    metrics=result,
                    delay=item.get("delay") if item["gate"] == "forward" else None,
                )
            result["pass"] = True
        except Exception as exc:
            result.update({"pass": False, "failure": type(exc).__name__})
        print(json.dumps(result), flush=True)
        yield result


async def main():
    if sys.argv[1:2] != ["--five-free-checks"] or not __debug__:
        raise SystemExit("Specify --five-free-checks and five post indices")
    sys.path.insert(0, "/opt/spotlab-control")
    import bot
    import orders
    import preferences

    sample = json.load(sys.stdin)
    db = sqlite3.connect("file:" + str(orders.DB) + "?mode=ro", uri=True)

    def complete(payload):
        data = json.loads(bot.VIEW.read_text())
        cfg = preferences.load(db, data["owner"])
        assert cfg["reviews"] == cfg["captions"] == "on" and not bot.PAUSE.exists()
        assert any(t["code"] == sample["code"] for t in data["tracked"].values())
        assert cfg["sources"] == "all" or ("c" + str(sample["code"])) in cfg[
            "sources"
        ].split(",")
        return bot.explain(payload)

    async for _ in run(sample, list(map(int, sys.argv[2:])), complete):
        pass


if __name__ == "__main__":
    asyncio.run(main())
