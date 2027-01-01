import json
import time
import unittest
from decimal import Decimal as D
from unittest.mock import patch

import journal
import tickets
from listener import connect
from market import bars, gate_rows
from pipeline import Pipeline
from registry import Registry
from signals import Setup
from test_monitor import F
from test_paper import market, msg


class GateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = connect(":memory:")
        self.addCleanup(self.db.close)
        self.p = Pipeline(self.db)
        self.p.owner = 1
        self.src = "profile_d"
        self.reg = Registry(self.db, self.p, None, {-1001234567890: self.src})
        self.db.execute("insert into consent values(?,0)", (self.src,))
        market(self.p)
        self.row = dict(
            id="BTC_USDT",
            base="BTC",
            quote="USDT",
            trade_status="tradable",
            type="normal",
            amount_precision=5,
            precision=4,
            min_base_amount="0.001",
            min_quote_amount="1",
            market_order_max_stock="50",
            market_order_max_money="50000",
        )
        self.p.feed.rows = gate_rows([self.row], [])

    def tick(self, px):
        self.p.feed.gate_tick(
            dict(
                channel="spot.book_ticker",
                event="update",
                result=dict(
                    s="BTC_USDT", a=px, b=px, A=100, B=100, t=int(time.time() * 1000)
                ),
            ),
            {"BTCUSDT"},
        )

    def queue(self, mid=101):
        self.tick("102.2")
        self.p.handle(self.src, msg(F, mid), "post", time.time())
        job = self.p.jobs.claim("all")
        answer = dict(
            v=1,
            kind="trade",
            base="BTC",
            side="LONG",
            entry=["100"],
            stop="95",
            targets=["105"],
        )
        self.p.jobs.finish(job["key"], json.dumps(answer))
        self.assertIn((self.src, mid), self.p.waiting)

    async def test_gate_watch(self):
        self.queue()
        self.assertFalse(self.p.paper.active)
        self.assertIn("every 30s", journal.notice(self.db)["notice"])
        key = self.src, 101
        due = self.p.next_check[key]
        self.assertAlmostEqual(due - time.monotonic(), 30, delta=0.1)
        self.assertAlmostEqual(self.p.deadlines[key] - time.time(), 300, delta=0.1)
        self.tick("101.5")
        self.p.evaluate(key)
        self.assertFalse(self.p.paper.active)
        self.tick("102.5")
        self.p.next_check[key] = time.monotonic()
        self.p.evaluate(key)
        self.assertAlmostEqual(self.p.next_check[key] - time.monotonic(), 30, delta=0.1)
        self.tick("101.5")
        self.assertFalse(self.p.paper.active)
        self.p.next_check[key] = time.monotonic()
        self.p.evaluate(key)
        self.tick("101.4")
        self.assertTrue(self.p.paper.active)
        self.assertFalse(self.p.waiting)
        self.assertEqual(
            self.db.execute("select count(*) from trials").fetchone()[0], 1
        )
        trace = tickets.trace(self.db, "C1 101")
        for text in [
            "Hermes · trade",
            "verified",
            "ask 102.2",
            "ask 101.5",
            "position opened",
        ]:
            self.assertIn(text, trace)

    async def test_cancel_on_cross(self):
        self.queue()
        self.tick("105")
        self.tick("100")
        self.assertFalse(self.p.waiting)
        self.assertFalse(self.p.paper.active)
        self.assertIn(
            "Stop or TP1 reached before entry", tickets.trace(self.db, "C1 101")
        )

    async def test_cancel_on_edit(self):
        self.queue()
        self.p.handle(self.src, msg(F, 101), "edit", time.time())
        self.tick("100")
        self.assertFalse(self.p.paper.active)
        self.assertFalse(self.p.waiting)

    async def test_expired(self):
        self.queue()
        self.p.deadlines[self.src, 101] = time.time() - 1
        self.tick("100")
        self.assertFalse(self.p.paper.active)
        self.assertIn("expired", tickets.trace(self.db, "C1 101"))

    async def test_restart_cancelled(self):
        self.queue()
        new = Pipeline(self.db)
        self.assertFalse(new.waiting)
        self.assertIn("Restart cancelled watch", tickets.trace(self.db, "C1 101"))

    def test_rule(self):
        for side, stop, tp in [("LONG", "0.024", "0.027"), ("SHORT", "0.027", "0.024")]:
            s = Setup("ETHUSDT", side, D(".025"), D(".026"), D(stop), (D(tp),))
            low, high = self.p.bounds(s)
            self.assertEqual(high.quantize(D(".00000001")), D(".02633333"))
            self.assertGreater(low, D(".0246"))
        s = Setup("BTCUSDT", "LONG", D(100), D(100), D(80), (D(150),))
        self.assertEqual(self.p.bounds(s), (98, 102))

    def test_missing_loan(self):
        s = Setup("BTCUSDT", "SHORT", D(100), D(100), D(105), (D(95),))
        self.tick("100")
        self.assertEqual(
            self.p.paper.enter(
                self.src,
                1,
                s,
                self.p.feed.book(s.pair),
                self.p.feed.rows[s.pair],
                time.time(),
            ),
            "borrowing_unavailable",
        )
        self.assertFalse(gate_rows([self.row | dict(id="BTCC_USDT")], []))
        self.assertFalse(gate_rows([self.row | dict(trade_status="sellable")], []))

    def test_pagination(self):
        for i in range(12):
            tickets.record(
                self.db,
                self.src,
                msg(F, i + 1),
                "history",
                ("", Setup("BTCUSDT", "LONG", D(100), D(100), D(95), (D(105),))),
                self.p.feed,
            )
        ids = []
        for i in range(1, 4):
            self.assertNotIn("ids", tickets.page(self.db, "C1"))
            page = tickets.page(self.db, f"history C1 {i}")
            ids += page["ids"]
            self.assertEqual(page["pages"], 3)
        self.assertEqual(ids, list(range(12, 0, -1)))
        self.assertNotIn("page", tickets.page(self.db, "history C1 4"))

    def test_candle_order(self):
        with patch(
            "market.fetch",
            return_value=[["60", "3", "102", "104", "98", "100", "1", "true"]],
        ):
            self.assertEqual(
                bars("BTCUSDT", 60000, 1), [[60000, "100", "104", "98", "102"]]
            )
