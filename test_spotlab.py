import time
import unittest
from decimal import Decimal as D

from spotlab import database, evaluate, plan, run

NOW = int(time.time())
BASE = dict(
    channel="practice",
    id="1",
    timestamp=NOW,
    pair="BTCUSDT",
    side="LONG",
    low="99",
    high="101",
    stop="98",
    target="104",
    hours=2,
    leverage="20",
)
BOOK = (D("99.99"), D("100"))
SHORT = dict(BASE, side="SHORT", stop="102", target="96")


def make(s):
    return plan(s, BOOK, D(1000), NOW)


class TestPaper(unittest.TestCase):
    def test_cap(self):
        from unittest.mock import patch

        import spotlab

        with patch.object(spotlab, "RISK", D(".1")):
            self.assertEqual(D(make(BASE)["exposure"]), 3)
            self.assertEqual(D(make(dict(BASE, leverage="1"))["exposure"]), 1)
            self.assertLessEqual(D(make(SHORT)["exposure"]), 3)

    def test_fail_closed(self):
        for changes in [
            dict(timestamp=NOW - 301),
            dict(timestamp=NOW + 1),
            dict(stop="105"),
            dict(target="95"),
            dict(channel="unknown"),
            dict(high="99"),
            dict(leverage="NaN"),
            dict(hours=0),
            dict(pair="BAD"),
            dict(extra=True),
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                make(dict(BASE, **changes))
        with self.assertRaises(ValueError):
            make({k: v for k, v in BASE.items() if k != "stop"})

    def test_entry_edges(self):
        from unittest.mock import patch

        for pct in (0, 1, 2):
            with patch("spotlab.TOL", D(pct) / 100):
                for signal, sign in [(BASE, 1), (SHORT, -1)]:
                    s = dict(
                        signal,
                        low="100",
                        high="100",
                        stop=str(100 - 5 * sign),
                        target=str(100 + 5 * sign),
                    )
                    edge = D(100 + sign * pct)

                    def simulate(price):
                        book = (
                            (price - D(".01"), price)
                            if sign == 1
                            else (price, price + D(".01"))
                        )
                        return plan(s, book, D(1000), NOW)

                    self.assertEqual(D(simulate(edge)["entry"]), edge)
                    with self.assertRaisesRegex(ValueError, "tolerance"):
                        simulate(edge + sign * D(".01"))

    def test_range_and_sizing(self):
        from unittest.mock import patch

        with patch("spotlab.TOL", D(".01")):
            p = plan(BASE, (D("102"), D("102.01")), D(1000), NOW)
            self.assertLess(D(p["qty"]), D(make(BASE)["qty"]))
            with self.assertRaisesRegex(ValueError, "tolerance"):
                plan(BASE, (D("102"), D("102.02")), D(1000), NOW)

    def test_crossed_levels(self):
        from unittest.mock import patch

        with patch("spotlab.TOL", D(".01")):
            for s in [
                dict(BASE, target="101.2"),
                dict(SHORT, stop="101.2"),
                dict(SHORT, target="98.5"),
                dict(BASE, stop="98.5"),
            ]:
                price = D("101.3") if "101.2" in s.values() else D("98.4")
                with self.assertRaisesRegex(ValueError, "stop breached"):
                    plan(s, (price, price), D(1000), NOW)

    def test_short(self):
        p = make(SHORT)
        self.assertEqual(p["debt"], p["qty"])
        self.assertGreater(D(evaluate(p, (D(94), D(95)), NOW)["pnl"]), 0)
        self.assertEqual(evaluate(p, (D(101), D(103)), NOW)["reason"], "stop")

    def test_long(self):
        p = make(BASE)
        self.assertIsNone(evaluate(p, BOOK, NOW + 1))
        self.assertEqual(evaluate(p, BOOK, NOW + 7200)["reason"], "timeout")
        self.assertLess(D(evaluate(p, (D(97), D(98)), NOW)["pnl"]), -5)

    def test_journal(self):
        db = database(":memory:")
        run(db, BASE, lambda _: BOOK)
        with self.assertRaisesRegex(ValueError, "one paper"):
            run(db, dict(BASE, id="2"), lambda _: BOOK)
        self.assertEqual(run(db, fetch=lambda _: (D(105), D(106)))["reason"], "target")
        self.assertGreater(D(run(db)["paper_equity"]), 1000)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            run(db, BASE, lambda _: BOOK)
        db.close()
