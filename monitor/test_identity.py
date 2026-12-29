import time
import unittest

from listener import connect
from pipeline import Pipeline
from review import lead
from signals import parse
from templates import recognize
from test_monitor import B
from test_paper import book, market, msg


class Identity(unittest.TestCase):
    def test_unknown_and_wrong_market(self):
        db = connect(":memory:")
        self.addCleanup(db.close)
        p = Pipeline(db, fixture=True)
        market(p)
        book(p)
        self.assertEqual(
            p.handle("profile_a", msg(B.replace("BTC", "BTCC")), "post", time.time())[
                2
            ],
            "unlisted",
        )
        s = parse("profile_a", B)[1]
        for key, bad in [
            ("baseCoin", "ETH"),
            ("quoteCoin", "USD"),
            ("symbol", "BTCCUSDT"),
        ]:
            market(p)
            row = p.feed.rows[s.pair]
            row[key] = bad
            self.assertEqual(p.check(s)[0], "symbol_mismatch")
            self.assertEqual(
                p.paper.enter("profile_a", 3, s, p.feed.book(s.pair), row, time.time()),
                "symbol_mismatch",
            )
        self.assertFalse(p.paper.active)

    def test_no_rewrite(self):
        for base in ["BTCUSDT", "ＢＴＣ", "BT\u200bC", "ВTC", "BTC/ETH", "BTC-USD"]:
            self.assertIsNone(recognize(msg(B.replace("BTC", base))), base)
        for body in [
            "#BTC/ETH analysis",
            "#BTC-USDC analysis",
            "ＢＴＣ/USDT analysis",
            "$BTCUSDT.P analysis",
        ]:
            self.assertIsNone(lead(msg(body), "analysis", time.time()), body)
