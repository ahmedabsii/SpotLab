"""Public data only. No account endpoints or orders."""

import asyncio
import json
import time
import urllib.request
from decimal import Decimal as D

from instrument import exact
from websockets.asyncio.client import connect


def catalog():
    with urllib.request.urlopen(
        "https://api.bybit.com/v5/market/instruments-info?category=spot", timeout=10
    ) as r:
        result = json.load(r)
    if result["retCode"] or result["result"]["category"] != "spot":
        raise ValueError("catalog")
    rows = {
        x["symbol"]: x
        for x in result["result"]["list"]
        if x["quoteCoin"] == "USDT" and x["baseCoin"] + "USDT" == x["symbol"]
    }
    if len(rows) != sum(x["quoteCoin"] == "USDT" for x in result["result"]["list"]):
        raise ValueError("Duplicate or inconsistent USDT instruments")
    if "BTCUSDT" not in rows:
        raise ValueError("incomplete catalog")
    return rows


class Feed:
    def __init__(self):
        self.rows = {}
        self.updated = 0
        self.wanted = dict.fromkeys(
            ["BTCUSDT", "ETHUSDT", "FETUSDT", "ONDOUSDT", "HYPEUSDT", "TAOUSDT"]
        )
        self.books = {}
        self.pinned = set()
        self.on_book = None
        self.count = 0
        self.reconnects = 0

    def status(self, pair):
        if not self.rows or time.monotonic() - self.updated > 900:
            return "catalog_unavailable"
        row = self.rows.get(pair)
        if not row:
            return "unlisted"
        if row["status"] != "Trading":
            return "inactive"
        if row.get("marginTrading") not in ("utaOnly", "both"):
            return "no_uta_margin"
        if not exact(pair, row):
            return "symbol_mismatch"
        return "listed"

    def want(self, pair):
        if pair not in self.wanted and len(self.wanted) >= 26:
            victim = next(
                (p for p in list(self.wanted)[6:] if p not in self.pinned), None
            )
            if victim is None:
                return
            del self.wanted[victim]
        self.wanted[pair] = None

    def ingest(self, msg):
        pair = msg["data"]["s"]
        if msg["topic"] != "orderbook.1." + pair or msg["type"] != "snapshot":
            raise ValueError("book format")
        data = msg["data"]
        if not data["b"] or not data["a"]:
            self.books.pop(pair, None)
            return
        bid, ask = D(data["b"][0][0]), D(data["a"][0][0])
        if not 0 < bid <= ask or not ask.is_finite():
            raise ValueError("bad spread")
        self.books[pair] = (bid, ask, int(msg["ts"]) / 1000, time.monotonic())
        self.count += 1
        if self.on_book and pair in self.pinned:
            self.on_book(pair, self.book(pair), time.time())

    def book(self, pair):
        item = self.books.get(pair)
        if (
            item
            and time.monotonic() - item[3] <= 4
            and -0.5 <= time.time() - item[2] <= 4
        ):
            return item[:3]

    async def refresh(self):
        while True:
            try:
                self.rows = await asyncio.to_thread(catalog)
                self.updated = time.monotonic()
                print("USDT spot catalog refreshed", len(self.rows))
            except Exception as e:
                print("catalog failure", type(e).__name__)
                await asyncio.sleep(30)
                continue
            await asyncio.sleep(600)

    async def stream(self):
        delay = 1
        while True:
            try:
                async with connect(
                    "wss://stream.bybit.com/v5/public/spot",
                    proxy=None,
                    open_timeout=10,
                    close_timeout=3,
                ) as ws:
                    active = set()
                    self.last = time.monotonic()
                    ping = time.monotonic()
                    check = 0
                    while True:
                        now = time.monotonic()
                        if now - check >= 0.25:
                            targets = {
                                p for p in self.wanted if self.status(p) == "listed"
                            }
                            for op, pairs in [
                                ("unsubscribe", active - targets),
                                ("subscribe", targets - active),
                            ]:
                                topics = ["orderbook.1." + p for p in sorted(pairs)]
                                for i in range(0, len(topics), 10):
                                    await ws.send(
                                        json.dumps(dict(op=op, args=topics[i : i + 10]))
                                    )
                            for p in active - targets:
                                self.books.pop(p, None)
                            active = targets
                            check = now
                        if now - ping >= 18:
                            await ws.send('{"op":"ping"}')
                            ping = now
                        try:
                            msg = json.loads(await asyncio.wait_for(ws.recv(), 0.3))
                        except asyncio.TimeoutError:
                            if active and now - self.last > 12:
                                raise TimeoutError("silent feed")
                            continue
                        if msg.get("success") is False:
                            raise ValueError("subscription")
                        if msg.get("topic", "").startswith("orderbook.1."):
                            if msg["data"]["s"] in active:
                                self.ingest(msg)
                                self.last = time.monotonic()
                                delay = 1
            except Exception as e:
                print("reconnecting market feed", type(e).__name__)
            self.books.clear()
            self.reconnects += 1
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)
