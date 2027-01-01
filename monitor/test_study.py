import json
import unittest
from decimal import Decimal as D

from interpret import executable, flexible, verify
from market import Feed, perpetual_rows
from signals import Setup
from study import replay
from test_paper import msg
from test_tickets import A


class MarketStudy(unittest.TestCase):
    def test_exact_contract(self):
        raw = dict(
            name="O_USDT",
            type="direct",
            status="trading",
            in_delisting=False,
            is_pre_market=False,
            quanto_multiplier="10",
            order_price_round="0.001",
            order_size_min="0.1",
            order_size_max=100,
            leverage_min="1",
            leverage_max="20",
        )
        for change in [
            dict(is_pre_market=True),
            dict(in_delisting=True),
            dict(type="inverse"),
            dict(status="closed"),
            dict(order_size_min=0),
        ]:
            self.assertFalse(perpetual_rows([raw | change]))
        contracts = perpetual_rows([raw])
        pair = "OUSDT"
        feed = Feed()
        feed.refresh_rows({}, contracts)
        self.assertTrue(feed.select(pair))
        self.assertEqual(feed.rows[pair]["lotSizeFilter"]["basePrecision"], "1.0")
        self.assertFalse(feed.select("OOUSDT", True))
        feed.refresh_rows({pair: {"id": "O_USDT"}}, contracts)
        self.assertFalse(feed.rows[pair].get("perpetual"))
        feed.books[pair] = (1, 2, 3, 4)
        feed.select(pair, True)
        self.assertNotIn(pair, feed.books)
        feed.pinned.add(pair)
        feed.refresh_rows({pair: {}}, contracts)
        self.assertTrue(feed.rows[pair]["perpetual"])
        feed.refresh_rows({pair: {}}, {})
        self.assertTrue(feed.rows[pair]["exitOnly"])

    def test_one_letter_and_extra_targets(self):
        m = msg(A.replace("BTC", "O").replace("110", "110\n4) 115"))
        answer = dict(
            v=1,
            kind="trade",
            base="O",
            side="LONG",
            entry=["98", "100"],
            stop="93",
            targets=["102", "104", "110"],
        )
        self.assertEqual(verify(m, json.dumps(answer)), "verified")
        self.assertEqual(verify(m, json.dumps(answer | dict(base="OO"))), "mismatch")

    def test_geometry(self):
        m = msg(
            "#O /USDT (LONG) 🔼🔼\n⌛LEVERAGE : 25X TO 75X\n📊 SHORT ABOVE (100)(101)\n🪙 TARGETS\n🥇 98\n🥈 96\n🥉 94\n⚠️ STOPLOSS : 105"
        )
        s = flexible(m)
        self.assertEqual(s.side, "SHORT")
        self.assertLessEqual(s.leverage, 10)
        self.assertIsNone(flexible(msg(m.raw_text.replace("94", "106"))))
        self.assertEqual(
            executable(s, "SL: above 105", {"priceFilter": {"tickSize": "0.01"}}).stop,
            D("105.01"),
        )

    def test_replay(self):
        s = Setup("OUSDT", "LONG", D(100), D(100), D(95), (D(105), D(110), D(115)))
        self.assertEqual(
            replay(
                s,
                0,
                900,
                [(1, 100, 100, 100, 0), (2, 111, 111, 111, 0), (3, 94, 94, 94, 0)],
            )["result"],
            ["TP", "TP", "SL"],
        )
        self.assertEqual(
            replay(s, 0, 900, [(60, 100, 90, 120, 60)])["result"], ["Ambiguous"] * 3
        )
        self.assertEqual(
            replay(s, 0, 900, [(60, 106, 90, 120, 60)])["status"], "Exit crossed"
        )
        self.assertEqual(replay(s, 0, 900, [])["status"], "Data gap")

    def test_arrow_and_boundary(self):
        m = msg(
            "#O/USDT SHORT 🔼\nEntry: 100\nTP1: 110\nTP2: 120\nTP3: 130\n❌Stop Loss: Below 90"
        )
        s = flexible(m)
        self.assertEqual(s.side, "LONG")
        self.assertEqual(
            executable(s, m.raw_text, {"priceFilter": {"tickSize": "0.01"}}).stop,
            D("89.99"),
        )
        self.assertIsNone(flexible(msg(m.raw_text + "\nDo not enter")))
