import asyncio
import json
import time
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import patch

from listener import connect
from pipeline import Pipeline
from signals import parse
from test_monitor import B, C
from test_paper import book, market, msg


class ExitTests(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        self.addCleanup(self.db.close)
        self.p = Pipeline(self.db, fixture=True)
        market(self.p)
        book(self.p)
        book(self.p, pair="ETHUSDT")

    def send(
        self,
        text,
        mid=2,
        reply=None,
        source="profile_a",
        edit=False,
        age=0,
        forward=False,
    ):
        m = msg(text, mid)
        m.date = datetime.fromtimestamp(time.time() - age, timezone.utc)
        if edit:
            m.edit_date = m.date
        if reply:
            m.reply_to = SimpleNamespace(reply_to_msg_id=reply)
        m.fwd_from = forward
        return self.p.handle(source, m, "edit" if edit else "post", time.time())[2]

    def fresh(self, bid="102", ask="103", pair="BTCUSDT"):
        self.p.feed.books[pair] = (D(bid), D(ask), time.time(), time.monotonic())

    def fills(self):
        return self.db.execute("SELECT reason,price FROM fills").fetchall()

    def test_remaining_modes_exit_once_even_paused(self):
        self.assertEqual(self.send(B, 1), "paper_opened")
        now = time.time()
        self.p.paper.tick("BTCUSDT", (D(106), D(107), now), now)
        self.fresh()
        with patch("pipeline.paused", return_value=True):
            self.assertEqual(self.send("Exit now!", reply=1), "exit_closed")
        self.send("Exit now!", reply=1)
        self.send("Close now", 3, 1)
        self.assertEqual(self.fills().count(("publisher_exit", "102")), 2)
        self.assertEqual(len(self.fills()), 3)
        for style, data in self.db.execute("SELECT style,payload FROM trials"):
            amounts = self.db.execute(
                "SELECT quantity FROM fills WHERE style=?", (style,)
            )
            self.assertEqual(sum(D(a[0]) for a in amounts), D(json.loads(data)["qty"]))

    def test_short_original_edit(self):
        self.assertEqual(self.send(C, 1, source="profile_c"), "paper_opened")
        self.fresh("101", "102", "ETHUSDT")
        self.assertEqual(
            self.send(C + "\nClose now", 1, source="profile_c", edit=True),
            "exit_closed",
        )
        self.assertEqual(self.fills(), [("publisher_exit", "102")] * 2)

    def test_link_and_language(self):
        self.send(B, 1)
        self.fresh()
        self.assertEqual(self.send("اخرج من الصفقة الآن", reply=1), "exit_closed")

    def test_ignore(self):
        self.send(B, 1)
        self.fresh()
        for text in (
            "Close half now",
            "Close now?",
            "Do not close now",
            "If price drops\nClose now",
            "TP1 hit",
            "Close #B002 now",
        ):
            self.send(text, reply=1)
        self.send("Close now")
        self.send("Close now", reply=4)
        self.send("Close now", reply=1, source="profile_c")
        self.send("Close now", reply=1, age=100)
        self.send("Close now", reply=1, forward=True)
        self.send(B + "\nTP1 hit", 1, edit=True)
        self.send("Close now", 4, edit=True)
        self.assertFalse(self.fills())
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM publisher_exits").fetchone()[0], 0
        )
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM trials").fetchone()[0], 3
        )

    def test_restart(self):
        self.send(B, 1)
        self.p.feed.books.clear()
        self.assertEqual(self.send("Close #B001 now"), "exit_pending")
        self.p = Pipeline(self.db, fixture=True)
        now = time.time()
        self.p.paper.tick("BTCUSDT", (D(100), D(101), now - 8), now)
        self.assertFalse(self.fills())
        self.p.paper.tick("BTCUSDT", (D(101), D(102), now), now)
        self.assertEqual(self.fills(), [("publisher_exit", "101")] * 3)

    def test_stop_priority(self):
        self.send(B, 1)
        self.fresh("91", "92")
        self.send("Exit now", reply=1)
        self.assertEqual(self.fills(), [("stop", "91")] * 3)

    def test_invalid_stop(self):
        for source, text, wrong in [("profile_a", B, "100"), ("profile_c", C, "101")]:
            s = parse(source, text)[1]
            for stop in [None, D(0), D(-1), D("NaN"), D("Infinity"), D(wrong)]:
                self.assertEqual(
                    self.p.paper.enter(
                        source,
                        1,
                        replace(s, stop=stop),
                        self.p.feed.book(s.pair),
                        self.p.feed.rows[s.pair],
                        time.time(),
                    ),
                    "invalid_stop",
                )
        self.send(B.split("STOP LOSS")[0], 1)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM trials").fetchone()[0], 0
        )

    def test_cancel_during_quote_wait(self):
        async def run():
            self.p.feed.books.clear()
            self.assertEqual(self.send(B, 1), "waiting_for_book")
            self.assertEqual(self.send("Get out now", reply=1), "publisher_cancelled")
            book(self.p)
            await asyncio.sleep(0.32)
            self.assertFalse(self.p.paper.active)
            self.assertEqual(
                self.db.execute("SELECT status FROM checks").fetchone()[0],
                "publisher_cancelled",
            )

        asyncio.run(run())
