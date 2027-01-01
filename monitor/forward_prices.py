"""Isolated public Gate evidence collector. No Telegram session or order client."""

import asyncio
import json
import sqlite3
import sys
import time
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from market import Feed, fetch

ROOT = Path("/var/lib/spotlab-monitor")
SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks(observation INTEGER,pair TEXT,venue TEXT,start INTEGER,until INTEGER,
 status TEXT,metadata TEXT,cursor INTEGER,due INTEGER,PRIMARY KEY(observation,pair,venue));
CREATE INDEX IF NOT EXISTS due ON tracks(status,due);
CREATE TABLE IF NOT EXISTS cursor(id INTEGER PRIMARY KEY,last INTEGER);
INSERT OR IGNORE INTO cursor VALUES(1,0);
CREATE TABLE IF NOT EXISTS pulses(at INTEGER PRIMARY KEY,spot INTEGER,perp INTEGER,subs INTEGER,reconnects INTEGER);
CREATE TABLE IF NOT EXISTS errors(at REAL,stage TEXT,pair TEXT,reason TEXT);
CREATE TABLE IF NOT EXISTS quotes(venue TEXT,pair TEXT,bucket INTEGER,first_ms INTEGER,last_ms INTEGER,received REAL,
 bid_open TEXT,ask_open TEXT,bid_low TEXT,bid_high TEXT,ask_low TEXT,ask_high TEXT,bid_close TEXT,ask_close TEXT,updates INTEGER,
 PRIMARY KEY(venue,pair,bucket)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS candles(venue TEXT,pair TEXT,stamp INTEGER,open TEXT,high TEXT,low TEXT,close TEXT,volume TEXT,received REAL,
 PRIMARY KEY(venue,pair,stamp)) WITHOUT ROWID;
"""


def pull(venue, pair, start, end):
    symbol = pair[:-4] + "_USDT"
    endpoint = (
        "spot/candlesticks?currency_pair="
        if venue == "spot"
        else "futures/usdt/candlesticks?contract="
    )
    if venue == "mark":
        symbol = "mark_" + symbol
    rows = fetch(f"{endpoint}{symbol}&interval=1m&from={start}&to={end - 1}")
    result = []
    for row in rows:
        if venue == "spot":
            if str(row[-1]).lower() != "true":
                continue
            t, o, h, low, c, v = row[0], row[5], row[3], row[4], row[2], row[6]
        else:
            t, o, h, low, c, v = (row[k] for k in ("t", "o", "h", "l", "c", "v"))
        if not start <= int(t) < end or int(t) % 60:
            continue
        if (
            not 0
            < Decimal(low)
            <= min(Decimal(o), Decimal(c))
            <= max(Decimal(o), Decimal(c))
            <= Decimal(h)
        ):
            raise ValueError("OHLC")
        result.append(
            (venue, pair, int(t), str(o), str(h), str(low), str(c), str(v), time.time())
        )
    return result


class Observer(Feed):
    def __init__(self, venue):
        super().__init__()
        self.venue = venue
        self.wanted = {}
        self.buckets = {}

    def update(self, pair, bid, ask, ts):
        super().update(pair, bid, ask, ts)
        received = time.time()
        if abs(received - ts / 1000) > 10:
            return
        # One-minute baseline only. Use one-second intervals on signal markets.
        step = self.wanted.get(pair, 60)
        key = (pair, ts // (step * 1000) * step)
        if key not in self.buckets:
            self.buckets[key] = [
                ts,
                ts,
                received,
                bid,
                ask,
                bid,
                bid,
                ask,
                ask,
                bid,
                ask,
                1,
            ]
        else:
            a = self.buckets[key]
            a[1] = ts
            a[5:] = [
                min(bid, a[5]),
                max(bid, a[6]),
                min(ask, a[7]),
                max(ask, a[8]),
                bid,
                ask,
                a[-1] + 1,
            ]

    def flush(self, db, now, force=False):
        for (pair, bucket), a in list(self.buckets.items()):
            if not force and bucket + self.wanted.get(pair, 60) + 1 > now:
                continue
            db.execute(
                """INSERT INTO quotes VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(venue,pair,bucket) DO UPDATE SET
              last_ms=excluded.last_ms,bid_close=excluded.bid_close,ask_close=excluded.ask_close,
              bid_low=CASE WHEN CAST(bid_low AS REAL)<CAST(excluded.bid_low AS REAL) THEN bid_low ELSE excluded.bid_low END,
              ask_low=CASE WHEN CAST(ask_low AS REAL)<CAST(excluded.ask_low AS REAL) THEN ask_low ELSE excluded.ask_low END,
              bid_high=CASE WHEN CAST(bid_high AS REAL)>CAST(excluded.bid_high AS REAL) THEN bid_high ELSE excluded.bid_high END,
              ask_high=CASE WHEN CAST(ask_high AS REAL)>CAST(excluded.ask_high AS REAL) THEN ask_high ELSE excluded.ask_high END,
              updates=updates+excluded.updates WHERE excluded.last_ms>=last_ms""",
                (
                    self.venue,
                    pair,
                    bucket,
                    *[str(x) if isinstance(x, Decimal) else x for x in a],
                ),
            )
            del self.buckets[pair, bucket]


class Collector:
    def __init__(self, root):
        self.events = sqlite3.connect(f"file:{root}/forward.sqlite?mode=ro", uri=True)
        self.start, self.end = self.events.execute(
            "SELECT start,finish FROM window"
        ).fetchone()
        self.db = sqlite3.connect(root / "prices.sqlite")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.catalog = Feed()
        self.spot = Observer("spot")
        self.perp = Observer("perp")

    def discover(self, now):
        # Read committed batches. Decisions may add symbols after the raw event.
        last = self.db.execute("SELECT last FROM cursor").fetchone()[0]
        events = self.events.execute(
            """SELECT s.rowid,s.observation,s.pair,o.posted,s.until
        FROM symbols s JOIN observations o ON s.observation=o.id WHERE s.rowid>? ORDER BY s.rowid LIMIT 500""",
            (last,),
        ).fetchall()
        for seq, key, pair, start, until in events:
            for venue in ["spot", "perp", "mark"]:
                self.db.execute(
                    "INSERT OR IGNORE INTO tracks VALUES(?,?,?,?,?,'pending',NULL,?,?)",
                    (key, pair, venue, start, until, start // 60 * 60, now),
                )
            self.db.execute("UPDATE cursor SET last=? WHERE id=1", (seq,))
        if not self.catalog.rows or time.monotonic() - self.catalog.updated > 900:
            return
        for key, pair, venue, start in self.db.execute(
            """SELECT observation,pair,venue,start FROM tracks
          WHERE status IN ('pending','unlisted') AND due<=? AND (status='pending' OR until>strftime('%s','now'))""",
            (now,),
        ).fetchall():
            row = (
                self.catalog.spot if venue == "spot" else self.catalog.contracts
            ).get(pair)
            if not row:
                self.db.execute(
                    "UPDATE tracks SET status='unlisted',due=? WHERE observation=? AND pair=? AND venue=?",
                    (now + 3600, key, pair, venue),
                )
                continue
            self.db.execute(
                "UPDATE tracks SET status='watch',metadata=?,due=? WHERE observation=? AND pair=? AND venue=?",
                (json.dumps(row), max(now, start // 60 * 60 + 75), key, pair, venue),
            )

    def subscriptions(self, now):
        for f, rows in [
            (self.spot, self.catalog.spot),
            (self.perp, self.catalog.contracts),
        ]:
            f.rows = rows
            f.updated = self.catalog.updated
            f.wanted = {"BTCUSDT": 60}
            for (pair,) in self.db.execute(
                "SELECT DISTINCT pair FROM tracks WHERE status='watch' AND until>? AND venue=?",
                (now, f.venue),
            ):
                f.wanted[pair] = 1

    async def prices(self):
        while True:
            now = int(time.time())
            task = self.db.execute(
                """SELECT observation,venue,pair,cursor,until FROM tracks
             WHERE status='watch' AND due<=? ORDER BY due LIMIT 1""",
                (now,),
            ).fetchone()
            if not task:
                await asyncio.sleep(2)
                continue
            key, venue, pair, start, until = task
            boundary = (until + 59) // 60 * 60
            end = min((now - 10) // 60 * 60, start + 480 * 60, boundary)
            try:
                if end <= start:
                    await asyncio.sleep(1)
                    continue
                rows = await asyncio.to_thread(pull, venue, pair, start, end)
            except Exception as exc:
                with self.db:
                    self.db.execute(
                        "INSERT INTO errors VALUES(?,?,?,?)",
                        (now, venue, pair, type(exc).__name__),
                    )
                    self.db.execute(
                        "UPDATE tracks SET due=? WHERE observation=? AND pair=? AND venue=?",
                        (now + 120, key, pair, venue),
                    )
            else:
                with self.db:
                    self.db.executemany(
                        "INSERT OR IGNORE INTO candles VALUES(?,?,?,?,?,?,?,?,?)", rows
                    )
                    if len(rows) < (end - start) // 60:
                        self.db.execute(
                            "INSERT INTO errors VALUES(?,?,?,?)",
                            (now, venue, pair, f"sparse {start}-{end} ({len(rows)})"),
                        )
                    self.db.execute(
                        "UPDATE tracks SET cursor=?,due=?,status=? WHERE observation=? AND pair=? AND venue=?",
                        (
                            end,
                            min(end + 310, boundary + 15),
                            "complete" if end >= boundary else "watch",
                            key,
                            pair,
                            venue,
                        ),
                    )
            await asyncio.sleep(0.3)

    async def run(self):
        if time.time() >= self.end + 86400 + 900:
            return
        jobs = [
            asyncio.create_task(c)
            for c in (
                self.catalog.refresh(),
                self.spot.socket("spot"),
                self.perp.socket("futures"),
                self.prices(),
            )
        ]
        last = 0
        try:
            while time.time() < self.end + 86400 + 900:
                for j in jobs:
                    if j.done():
                        j.result()
                        raise RuntimeError("market worker stopped")
                now = int(time.time())
                with self.db:
                    self.discover(now)
                    self.subscriptions(now)
                    for f in [self.spot, self.perp]:
                        f.flush(self.db, now)
                    if now - last >= 30:
                        self.db.execute(
                            "INSERT OR REPLACE INTO pulses VALUES(?,?,?,?,?)",
                            (
                                now,
                                self.spot.count,
                                self.perp.count,
                                len(self.spot.wanted) + len(self.perp.wanted) - 2,
                                self.spot.reconnects + self.perp.reconnects,
                            ),
                        )
                        last = now
                await asyncio.sleep(0.5)
        finally:
            for j in jobs:
                j.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)
            with self.db:
                for f in [self.spot, self.perp]:
                    f.flush(self.db, time.time(), True)


if __name__ == "__main__":
    asyncio.run(Collector(ROOT).run())
