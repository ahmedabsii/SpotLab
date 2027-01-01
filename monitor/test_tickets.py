import json
import time
import unittest
from decimal import Decimal as D

from interpret import verify
from listener import connect
from pipeline import Pipeline
from registry import Registry
from templates import recognize
from test_paper import market, msg
from tickets import extract, record, report

A = """📊 Let’s LONG #BTC/USDT
💥 Leverage:  Cross 20×
✔️ Take Entries: 100 - 98
📈 Profit TARGET:
1) 102
2) 104
3) 110
🔖 Stop Loss: 93"""

B = """📍Coin : #BTC/USDT
🔴 SHORT
👉 Entry: 100 - 102
🌐 Leverage: 20x
🎯 Target 1: 98
🎯 Target 2: 96
❌ StopLoss: 105"""


class Tickets(unittest.TestCase):
    def test_direction_bounds_and_verifier(self):
        m = msg(A)
        s = recognize(m)[1]
        self.assertEqual((s.low, s.high, s.stop, s.leverage), (98, 100, 93, 10))
        self.assertEqual(recognize(msg(B))[1].targets, (D(98), D(96)))
        for e in [["100", "98"], ["98", "100"]]:
            data = dict(
                v=1,
                kind="trade",
                base="BTC",
                side="LONG",
                entry=e,
                stop="93",
                targets=["102", "104", "110"],
            )
            self.assertEqual(verify(m, json.dumps(data)), "verified")
            data["entry"] = ["100", "99"]
            self.assertEqual(verify(m, json.dumps(data)), "mismatch")

    def test_leverage_rounds_down(self):
        for raw, limit in [("2.99", 2), ("10-5.8", 5), ("1.9-3", 1), ("100", 10)]:
            self.assertEqual(
                recognize(msg(A.replace("20×", raw + "×")))[1].leverage, limit
            )
        self.assertIsNone(recognize(msg(A.replace("20×", "0.5×"))))

    def test_abstain(self):
        for body in [
            A + "\nTP1 hit",
            A.replace("100", "1000"),
            A.replace("2)", "3)"),
            A.replace("BTC", "BТC"),
            A.replace("BTC", "ßTC"),
            A.replace("BTC", "B🔥TC"),
            A.replace("LONG", "LONG SHORT"),
            A.replace("BTC", "1"),
            B.replace("105", "101"),
            A.replace("Cross", "Futures"),
            A.replace("93", ""),
            B + "\n#ETH",
        ]:
            self.assertIsNone(recognize(msg(body)), body)
        self.assertIsNone(recognize(msg(A, edit_date=True)))
        self.assertEqual(extract("#BTC/USDT TP1 hit")[0], None)

    def test_visibility_before_eligibility(self):
        db = connect(":memory:")
        self.addCleanup(db.close)
        p = Pipeline(db)
        market(p)
        reg = Registry(db, p, None, {-1001234567890: "extra_8"})
        src = next(iter(reg.active.values()))[0]
        code = db.execute("select code from tracked").fetchone()[0]
        p.handle(src, msg(A, 11), "post", time.time())
        record(db, src, msg(B, 8, edit_date=True), "history", None, p.feed)
        result = report(db, f"C{code}")
        self.assertIn("2 structured", result)
        self.assertIn("monitor_only", result)
        self.assertIn("edited", result)
        self.assertFalse(p.paper.active)
        self.assertFalse(p.jobs.pending)
