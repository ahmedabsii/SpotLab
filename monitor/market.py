"""Public data only. No account endpoints or orders."""

import asyncio
import json
import re
import time
import urllib.request
from decimal import Decimal as D

from instrument import exact
from websockets.asyncio.client import connect

ROOT = "https://api.gateio.ws/api/v4/"


def fetch(path):
    with urllib.request.urlopen(
        urllib.request.Request(ROOT + path, headers={"X-Gate-Size-Decimal": "1"}),
        timeout=8,
    ) as r:
        return json.load(r)


def gate_rows(pairs, loans):
    enabled = {
        r["name"]
        for r in loans
        if r["loan_status"] == "enable" and D(r["total_max_borrow_amount"]) > 0
    }
    rows = {}
    for r in pairs:
        base = r["base"]
        if (
            r["quote"] != "USDT"
            or r["trade_status"] != "tradable"
            or r.get("type") != "normal"
        ):
            continue
        if (
            r["id"] != base + "_USDT"
            or not base.isascii()
            or not base.isalnum()
            or not base.isupper()
        ):
            continue
        symbol = base + "USDT"
        if symbol in rows:
            raise ValueError("duplicate listing")
        if not all(
            type(r.get(k)) is int and 0 <= r[k] <= 18
            for k in ("precision", "amount_precision")
        ):
            continue
        step = D(1).scaleb(-r["amount_precision"])
        limits = (
            r.get("min_base_amount", step),
            r.get("min_quote_amount"),
            r.get("market_order_max_stock"),
            r.get("market_order_max_money"),
        )
        if not all(x and D(x).is_finite() and D(x) > 0 for x in limits):
            continue
        rows[symbol] = dict(
            venue="Gate",
            id=r["id"],
            symbol=symbol,
            baseCoin=base,
            quoteCoin="USDT",
            status="Trading",
            borrowBase=base in enabled,
            borrowQuote="USDT" in enabled,
            priceFilter={"tickSize": str(D(1).scaleb(-r["precision"]))},
            lotSizeFilter=dict(
                basePrecision=str(step),
                minOrderQty=limits[0],
                minOrderAmt=limits[1],
                maxMarketOrderQty=limits[2],
                maxOrderAmt=limits[3],
            ),
        )
    return rows


def perpetual_rows(contracts):
    """Only exact, linear USDT contracts. Normalize contract counts to base units."""
    rows = {}
    for c in contracts:
        name = c.get("name", "")
        if (
            not re.fullmatch(r"[A-Z0-9]{1,16}_USDT", name)
            or c.get("type") != "direct"
            or c.get("status") != "trading"
            or c.get("in_delisting", True)
            or c.get("is_pre_market", True)
        ):
            continue
        base = name[:-5]
        if base.isdigit() or base.endswith("USDT"):
            continue
        try:
            mult, tick, lo, hi, minimum, maximum = [
                D(str(c[k]))
                for k in (
                    "quanto_multiplier",
                    "order_price_round",
                    "order_size_min",
                    "order_size_max",
                    "leverage_min",
                    "leverage_max",
                )
            ]
            hi = min(hi, D(str(c.get("market_order_size_max", hi))))
            if (
                not all(
                    n.is_finite() and n > 0
                    for n in (mult, tick, lo, hi, minimum, maximum)
                )
                or hi < lo
                or minimum > maximum
            ):
                continue
        except (ArithmeticError, KeyError, ValueError):
            continue
        symbol = base + "USDT"
        if symbol in rows:
            raise ValueError("duplicate contract")
        rows[symbol] = dict(
            venue="Gate",
            perpetual=True,
            id=name,
            symbol=symbol,
            baseCoin=base,
            quoteCoin="USDT",
            status="Trading",
            minimum=str(minimum),
            maximum=str(maximum),
            multiplier=str(mult),
            priceFilter={"tickSize": str(tick)},
            lotSizeFilter=dict(
                basePrecision=str(mult * lo),
                minOrderQty=str(mult * lo),
                maxMarketOrderQty=str(mult * hi),
                minOrderAmt="0",
            ),
        )
    return rows


def catalog():
    pairs = fetch("spot/currency_pairs")
    try:
        loans = fetch("unified/currencies")
    except (OSError, ValueError):
        loans = []
    rows = gate_rows(pairs, loans)
    if "BTCUSDT" not in rows:
        raise ValueError("incomplete catalog")
    return rows


def markets():
    spot = catalog()
    try:
        contracts = perpetual_rows(fetch("futures/usdt/contracts"))
    except (OSError, ValueError):
        contracts = {}
    return spot, contracts


def bars(pair, start, n):
    if not re.fullmatch(r"[A-Z0-9]{1,16}USDT", pair):
        raise ValueError("symbol")
    symbol = pair[:-4] + "_USDT"
    rows = fetch(
        f"spot/candlesticks?currency_pair={symbol}&interval=1m&from={start // 1000}&to={start // 1000 + n * 60 - 1}"
    )
    return sorted(
        [
            [int(r[0]) * 1000, r[5], r[3], r[4], r[2]]
            for r in rows
            if r[-1] == "true" and D(r[1]) > 0
        ],
        reverse=True,
    )


class Feed:
    def __init__(self):
        self.rows = {}
        self.spot = {}
        self.contracts = {}
        self.bound = {}
        self.updated = 0
        self.wanted = dict.fromkeys(
            ["BTCUSDT", "ETHUSDT", "FETUSDT", "ONDOUSDT", "HYPEUSDT", "TAOUSDT"]
        )
        self.books = {}
        self.pinned = set()
        self.watching = set()
        self.on_book = None
        self.count = 0
        self.reconnects = 0

    def select_signal(self, setup, perpetual=False):
        pair = setup.pair
        spot = self.spot.get(pair)
        if (
            spot
            and setup.side == "SHORT"
            and not spot.get("borrowBase")
            and pair in self.contracts
        ):
            perpetual = True
        return self.select(pair, perpetual)

    def select(self, pair, perpetual=False):
        # Never switch the price source underneath an open position or watch.
        if pair in self.pinned or pair in self.watching:
            return not perpetual or bool(self.rows.get(pair, {}).get("perpetual"))
        row = (
            self.contracts.get(pair)
            if perpetual
            else self.spot.get(pair) or self.contracts.get(pair)
        )
        if row is None:
            return not perpetual
        if self.rows.get(pair, {}).get("perpetual") != row.get("perpetual"):
            self.books.pop(pair, None)
        self.rows[pair] = row
        self.bound[pair] = bool(row.get("perpetual"))
        return True

    def refresh_rows(self, spot, contracts):
        self.spot, self.contracts = spot, contracts
        rows = contracts | spot
        for pair in self.pinned | self.watching:
            perp = self.bound.get(pair, bool(self.rows.get(pair, {}).get("perpetual")))
            choice = (contracts if perp else spot).get(pair)
            if choice:
                rows[pair] = choice
            elif pair in self.rows:
                rows[pair] = self.rows[pair] | {"exitOnly": True}
            else:
                rows.pop(pair, None)
        for pair, row in self.rows.items():
            if row.get("perpetual") != rows.get(pair, {}).get("perpetual"):
                self.books.pop(pair, None)
        self.rows = rows
        self.bound = {k: bool(v.get("perpetual")) for k, v in rows.items()} | {
            k: self.bound[k] for k in self.pinned | self.watching if k in self.bound
        }

    def status(self, pair):
        if not self.rows or time.monotonic() - self.updated > 900:
            return "catalog_unavailable"
        row = self.rows.get(pair)
        if not row:
            return "unlisted"
        if row["status"] != "Trading":
            return "inactive"
        if row.get("venue") != "Gate" and row.get("marginTrading") not in (
            "utaOnly",
            "both",
        ):
            return "no_uta_margin"
        if not exact(pair, row):
            return "symbol_mismatch"
        return "listed"

    def want(self, pair):
        if pair not in self.wanted and len(self.wanted) >= 26:
            victim = next(
                (
                    p
                    for p in list(self.wanted)[6:]
                    if p not in self.pinned and p not in self.watching
                ),
                None,
            )
            if victim is None:
                return
            del self.wanted[victim]
        self.wanted[pair] = None

    def gate_tick(self, msg, active, kind="spot"):
        if msg.get("error"):
            raise ValueError("subscription rejected")
        if msg.get("channel") != kind + ".book_ticker" or msg.get("event") != "update":
            return
        x = msg["result"]
        pair = x["s"].removesuffix("_USDT") + "USDT"
        if pair not in active or self.rows.get(pair, {}).get("id") != x["s"]:
            return
        if bool(self.rows[pair].get("perpetual")) != (kind == "futures"):
            return
        if not x["a"] or not x["b"] or min(D(x["A"]), D(x["B"])) <= 0:
            self.books.pop(pair, None)
            return
        if pair in self.books and int(x["t"]) / 1000 < self.books[pair][2]:
            return
        self.update(pair, D(x["b"]), D(x["a"]), int(x["t"]))

    def ingest(self, msg):
        """Offline legacy replay snapshots."""
        pair = msg["data"]["s"]
        if msg["topic"] != "orderbook.1." + pair or msg["type"] != "snapshot":
            raise ValueError("book format")
        data = msg["data"]
        if not data["b"] or not data["a"]:
            self.books.pop(pair, None)
            return
        bid, ask = D(data["b"][0][0]), D(data["a"][0][0])
        self.update(pair, bid, ask, int(msg["ts"]))

    def update(self, pair, bid, ask, ts):
        if not 0 < bid <= ask or not ask.is_finite():
            raise ValueError("bad spread")
        self.books[pair] = (bid, ask, ts / 1000, time.monotonic())
        self.count += 1
        if self.on_book and (pair in self.pinned or pair in self.watching):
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
                self.refresh_rows(*await asyncio.to_thread(markets))
                self.updated = time.monotonic()
                print("USDT market catalog refreshed", len(self.rows))
            except Exception as e:
                print("catalog failure", type(e).__name__)
                await asyncio.sleep(30)
                continue
            await asyncio.sleep(600)

    async def stream(self):
        await asyncio.gather(self.socket("spot"), self.socket("futures"))

    async def socket(self, kind):
        delay = 1
        while True:
            try:
                async with connect(
                    "wss://api.gateio.ws/ws/v4/"
                    if kind == "spot"
                    else "wss://fx-ws.gateio.ws/v4/ws/usdt",
                    proxy=None,
                    open_timeout=10,
                    close_timeout=3,
                ) as ws:
                    active = set()
                    last = time.monotonic()
                    ping = time.monotonic()
                    check = 0
                    while True:
                        now = time.monotonic()
                        if not active:
                            last = now
                        if now - check >= 0.25:
                            targets = {
                                p
                                for p in self.wanted
                                if self.status(p) == "listed"
                                and bool(self.rows[p].get("perpetual"))
                                == (kind == "futures")
                            }
                            for op, pairs in [
                                ("unsubscribe", active - targets),
                                ("subscribe", targets - active),
                            ]:
                                topics = [p[:-4] + "_USDT" for p in sorted(pairs)]
                                for i in range(0, len(topics), 10):
                                    await ws.send(
                                        json.dumps(
                                            dict(
                                                time=int(time.time()),
                                                channel=kind + ".book_ticker",
                                                event=op,
                                                payload=topics[i : i + 10],
                                            )
                                        )
                                    )
                            for p in active - targets:
                                self.books.pop(p, None)
                            active = targets
                            check = now
                        if now - ping >= 18:
                            await ws.ping()
                            ping = now
                        try:
                            msg = json.loads(await asyncio.wait_for(ws.recv(), 0.3))
                        except asyncio.TimeoutError:
                            if active and now - last > 12:
                                raise TimeoutError("silent feed")
                            continue
                        self.gate_tick(msg, active, kind)
                        last = time.monotonic()
                        delay = 1
            except Exception as e:
                print("reconnecting market feed", type(e).__name__)
            for p in list(self.books):
                if bool(self.rows.get(p, {}).get("perpetual")) == (kind == "futures"):
                    self.books.pop(p, None)
            self.reconnects += 1
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)
