import unittest
from decimal import Decimal as D

from listener import connect
from pipeline import Pipeline
from replay_entry import exercise
from test_monitor import F
from test_paper import market


class Replay(unittest.IsolatedAsyncioTestCase):
    async def test_full_cycle(self):
        db = connect(":memory:")
        self.addCleanup(db.close)
        p = Pipeline(db)
        market(p)
        p.feed.rows["BTCUSDT"]["priceFilter"] = {"tickSize": "0.1"}
        answer = '{"v":1,"kind":"trade","base":"BTC","side":"LONG","entry":["100"],"stop":"95","targets":["105"]}'
        await exercise(F, 1, p.feed.rows, lambda _: answer, lambda *_: D("100"))
        metrics = {}
        await exercise(
            F,
            1,
            p.feed.rows,
            lambda _: answer,
            lambda *_: D("100"),
            delay=10,
            metrics=metrics,
        )
        self.assertTrue(metrics["simulated_confirmation"])
        self.assertEqual(metrics["verification"], "review")
