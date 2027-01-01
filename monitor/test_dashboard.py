import json
import time
import unittest
from decimal import Decimal as D
from unittest.mock import patch

import dashboard
import tickets
from listener import connect
from pipeline import Pipeline
from registry import Registry
from templates import recognize
from test_monitor import B
from test_paper import book, market, msg


class DashboardTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = connect(":memory:")
        self.addCleanup(self.db.close)
        self.pipe = Pipeline(self.db)
        self.pipe.owner = 1
        self.source = "extra_8"
        self.reg = Registry(self.db, self.pipe, None, {-1001234567890: self.source})
        self.db.execute("INSERT INTO consent VALUES(?,0)", (self.source,))
        self.code = self.db.execute("select code from tracked").fetchone()[0]
        market(self.pipe)
        book(self.pipe)

    def panel(self, view="summary", days=30, page=1):
        return dashboard.panel(self.pipe, f"{days} {self.code} {view} {page}")

    def saved(self, mid, status, age=0, label="candidate", origin="live"):
        t = time.time() - age
        self.db.execute(
            "insert into signal_log values(?,?,?,?,?)",
            (self.source, mid, origin, "edited", "BTCUSDT LONG"),
        )
        self.db.execute(
            "insert into samples values(?,?,'post',?,?,?,?,?,?)",
            (self.source, mid, t, int(t), label, "BTCUSDT", status, 0),
        )
        if status:
            self.db.execute(
                "insert into checks values(?,?,?,?,?,?)",
                (self.source, mid, "BTCUSDT", t, status, 0),
            )

    def open(self, mode="tp3", protection="off"):
        self.db.execute(
            "update paper_policy set mode=?,protection=?", (mode, protection)
        )
        m = msg(B, 42)
        self.pipe.handle(self.source, m, "post", time.time())
        self.assertIn("1 pending", self.panel()["message"])
        s = recognize(m)[1]
        job = self.pipe.jobs.claim("all")
        answer = dict(
            v=1,
            kind="trade",
            base="BTC",
            side="LONG",
            entry=list(map(str, (s.low, s.high))),
            stop=str(s.stop),
            targets=list(map(str, s.targets)),
        )
        self.pipe.jobs.finish(job["key"], json.dumps(answer))
        self.assertEqual(
            self.db.execute("select count(*) from trials").fetchone()[0], 3
        )
        self.assertIn("1 open", self.panel()["message"])

    def tick(self, px):
        at = time.time() + 1
        self.pipe.paper.tick("BTCUSDT", (D(px), D(px), at), at)

    def test_primary_stop_and_restart(self):
        self.open()
        self.tick(94)
        self.tick(93)
        self.pipe = Pipeline(self.db)
        text = self.panel()["message"]
        self.assertIn("1 closed · 1 SL", text)
        self.assertIn("Wins 0 · Losses 1", text)
        self.assertIn("0 missed", text)
        self.assertIn("Stop loss at 94", self.panel("stops")["message"])
        self.assertIn("Stop loss at 94", tickets.trace(self.db, f"C{self.code} 42"))
        self.assertEqual(
            len(self.db.execute("select * from fills where reason='stop'").fetchall()),
            3,
        )

    def test_adjusted_stop_can_be_a_win(self):
        self.open(protection="on")
        self.tick(111)
        self.tick(104)
        self.assertIn("1 SL · 100.0%", self.panel()["message"])
        text = self.panel("stops")["message"]
        self.assertIn("SL 95 → 105", text)
        self.assertIn("Adjusted stop at 104", text)

    def test_shadow_stop_excluded(self):
        self.open("tp1")
        self.tick(106)
        self.tick(93)
        self.assertIn("1 closed · 0 SL", self.panel()["message"])
        self.assertIn("TP1 at 105", self.panel("trades")["message"])

    def test_archive_and_time_filters(self):
        self.saved(1, "unlisted", 86400 * 31)
        self.saved(2, "outside_range", 86400 * 2)
        self.saved(3, "paper_busy")
        self.saved(4, None, label="analysis", origin="history")
        self.saved(5, None, label="reply_review")
        self.saved(6, "paper_duplicate")
        self.assertIn("1 missed", self.panel(days=1)["message"])
        self.assertIn("2 missed", self.panel(days=7)["message"])
        self.assertIn("2 excluded", self.panel()["message"])
        cut = time.time() - 86400 * 30
        for _ in range(2):
            dashboard.archive(self.db, cut)
        self.db.execute("delete from samples where received<?", (cut,))
        self.db.execute("delete from checks where stamp<?", (cut,))
        text = self.panel(days=0)["message"]
        self.assertIn("3 missed", text)
        self.assertIn("1 × Pair not listed", text)
        self.assertIn("1 × Outside entry range", text)
        self.assertIn("1 × Open position limit reached", text)

    async def test_navigation_and_owner(self):
        for mid in range(12):
            self.saved(mid + 1, "unlisted")
        for n in range(10):
            self.db.execute(
                "insert into tracked values(?,?,?,?,1,0)",
                (n + 100, n + 100, f"test{n}", "Channel"),
            )
        self.assertIn(
            "Page 2/2", dashboard.panel(self.pipe, "30 0 summary 2")["message"]
        )
        links = []
        for page in (1, 2, 3):
            panel = self.panel("missed", page=page)
            for row in panel["keyboard"]:
                for b in row:
                    value = b["callback_data"]
                    self.assertLessEqual(len(value.encode()), 64)
                    if value.startswith("trace "):
                        links.append(value)
        self.assertEqual(len(set(links)), 12)
        reply = await self.reg.handle(
            dict(op="dashboard", arg="30 0 summary 1", owner=2)
        )
        self.assertNotIn("keyboard", reply)
        self.assertIn("Try /dashboard", dashboard.panel(self.pipe, "bogus")["message"])

    def test_paused_and_expired(self):
        with patch("pipeline.paused", return_value=True):
            self.pipe.handle(self.source, msg(B, 15), "post", time.time())
        self.assertIn("Entries paused", self.panel()["message"])
        self.saved(16, "expired")
        self.assertIn("Entry window expired", self.panel()["message"])
