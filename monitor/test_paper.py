"""End-to-end simulation fixtures. No credentials, network or persistent database."""

import asyncio
import json
import time
import unittest
from datetime import datetime, timezone
from decimal import Decimal as D
from types import SimpleNamespace

from listener import connect
from paper import NAMES, weights
from pipeline import Pipeline
from test_monitor import B, C, F, S


def msg(body, mid=1, **kw):
    return SimpleNamespace(
        raw_text=body,
        id=mid,
        reply_to=None,
        fwd_from=None,
        grouped_id=None,
        date=datetime.now(timezone.utc),
        **kw,
    )


def market(p):
    for pair in ("BTCUSDT", "ETHUSDT"):
        p.feed.rows[pair] = dict(
            symbol=pair,
            baseCoin=pair[:-4],
            quoteCoin="USDT",
            status="Trading",
            marginTrading="utaOnly",
            lotSizeFilter=dict(
                basePrecision="0.000001", minOrderAmt="5", maxMarketOrderQty="100"
            ),
        )
    p.feed.updated = time.monotonic()


def book(p, bid="100", ask="100.1", pair="BTCUSDT", age=0.05):
    p.feed.ingest(
        dict(
            topic="orderbook.1." + pair,
            type="snapshot",
            ts=int((time.time() - age) * 1000),
            data=dict(s=pair, b=[[bid, "10"]], a=[[ask, "10"]]),
        )
    )


class PaperTests(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        self.addCleanup(self.db.close)
        self.p = Pipeline(self.db, fixture=True)
        market(self.p)
        book(self.p)
        book(self.p, pair="ETHUSDT")

    def count(self, table):
        return self.db.execute("SELECT count(*) FROM " + table).fetchone()[0]

    def send(self, body=B, source="profile_a", mid=1):
        return self.p.handle(source, msg(body, mid), "post", time.time())

    def tick(self, price, elapsed=2):
        t = time.time() + elapsed
        pair = next(iter(self.p.paper.active))
        self.p.paper.tick(pair, (D(price), D(price), t), t)

    def test_allocations(self):
        for name in NAMES:
            for n in range(1, 14):
                w = weights(name, n)
                self.assertEqual(sum(w), 1)
                self.assertGreater(min(w), 0)
                self.assertLessEqual(len(w), n)
        self.assertEqual(weights("aggressive", 4)[-1], D(".4"))
        self.assertEqual(weights("aggressive", 8)[-1], D(".0625"))

    def test_no_speculation(self):
        for i, addon in enumerate(
            [
                "Could break resistance soon",
                "Example only",
                "BEARISH OUTLOOK",
                "Previous successful call",
                "🚫",
                "DO NOT TRADE",
                "?",
                "ممكن تخترق المقاومة",
                "MAYBE",
                "Not a signal",
            ]
        ):
            for s, b in [("profile_a", B), ("profile_b", S), ("profile_c", C)]:
                self.send(b + "\n" + addon, s, i + 1)
                self.send(addon + "\n" + b, s, i + 100)
        for s in ("profile_d", "profile_e"):
            self.assertEqual(self.send(F, s)[0], "channel_review")
        self.assertEqual(self.count("trials"), 0)

    def test_entry_and_tp_stop(self):
        self.assertEqual(self.send()[2], "paper_opened")
        self.assertEqual(self.count("trials"), 3)
        self.assertEqual(self.send(C, "profile_c", 2)[2], "paper_busy")
        self.tick("106")
        self.assertEqual(self.count("fills"), 3)
        self.tick("107")
        self.assertEqual(self.count("fills"), 3)
        self.tick("94")
        self.assertEqual(self.count("fills"), 6)
        pnls = dict(self.db.execute("select style,pnl from trials"))
        self.assertGreater(D(pnls["conservative"]), D(pnls["balanced"]))
        self.assertGreater(D(pnls["balanced"]), D(pnls["aggressive"]))
        self.assertFalse(self.p.paper.active)

    def test_restart_and_gap(self):
        self.send()
        self.tick("106")
        self.p = Pipeline(self.db, fixture=True)
        self.assertIn("BTCUSDT", self.p.feed.pinned)
        self.tick("116", 4)
        self.assertEqual(self.count("fills"), 9)
        self.assertEqual(
            self.db.execute(
                "SELECT count(*) FROM trials WHERE closed IS NULL"
            ).fetchone()[0],
            0,
        )
        for style, data in self.db.execute("SELECT style,payload FROM trials"):
            qty = sum(
                D(r[0])
                for r in self.db.execute(
                    "select quantity from fills where style=?", (style,)
                )
            )
            self.assertEqual(qty, D(json.loads(data)["qty"]))

    def test_short(self):
        self.assertEqual(self.send(C, "profile_c")[2], "paper_opened")
        self.tick("88")
        self.assertEqual(self.count("fills"), 6)
        for net, interest in self.db.execute("SELECT net,interest FROM fills"):
            self.assertTrue(D(net) > 0 and D(interest) > 0)

    def test_timeout(self):
        self.send(S, "profile_b")
        self.tick("100", 86500)
        self.assertEqual(
            self.db.execute(
                "select count(*) from fills where reason='timeout'"
            ).fetchone()[0],
            3,
        )

    def test_bad_books(self):
        book(self.p, "108", "109")
        self.assertEqual(self.send()[2], "outside_range")
        self.assertEqual(self.count("trials"), 0)

    def test_report_by_channel(self):
        from summary import snapshot

        self.send()
        self.tick("106")
        self.assertEqual(snapshot(self.db, 7)["latest"], {})
        self.tick("94", 4)
        d = snapshot(self.db, 7)
        self.assertEqual(d["by_channel"]["profile_a"], d["paper"])
        self.assertEqual(d["by_channel"]["profile_b"]["balanced"]["closed"], 0)
        self.assertEqual(d["latest"]["balanced"]["reason"], "stop")
        self.assertEqual(d["latest"]["balanced"]["net"], d["paper"]["balanced"]["net"])

    def test_snapshot_path(self):
        self.send()
        book(self.p, "116", "117", age=9)
        self.assertEqual(self.count("fills"), 0)
        time.sleep(0.003)
        book(self.p, "116", "117", age=0)
        self.assertEqual(self.count("fills"), 9)

    def test_lower_leverage(self):
        from signals import parse

        self.assertEqual(parse("profile_b", S.replace("20x", "1x"))[1].leverage, 1)
        self.assertEqual(parse("profile_a", B.replace("5-10x", "2-5x"))[1].leverage, 2)

    def test_risk(self):
        self.send()
        for (data,) in self.db.execute("select payload from trials"):
            p = json.loads(data)
            self.assertLessEqual(D(p["entry"]) * D(p["qty"]), 3000)
            self.assertLessEqual((D(p["entry"]) - D(p["stop"])) * D(p["qty"]), 5)


class ColdBook(unittest.IsolatedAsyncioTestCase):
    async def test_async_and_edited(self):
        for edited in (True, False):
            db = connect(":memory:")
            p = Pipeline(db, fixture=True)
            market(p)
            self.assertEqual(
                p.handle("profile_a", msg(B), "post", time.time())[2],
                "waiting_for_book",
            )
            if edited:
                db.execute(
                    "insert into samples(source,message,kind) values('profile_a',1,'edit')"
                )
            book(p)
            await asyncio.sleep(0.45)
            self.assertEqual(
                db.execute("select count(*) from trials").fetchone()[0],
                0 if edited else 3,
            )
            db.close()
