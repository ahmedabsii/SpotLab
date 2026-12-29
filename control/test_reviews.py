import time
import unittest
from decimal import Decimal as D
from unittest.mock import Mock, patch

import bot
import explain
import orders
import preferences
import reviews
from test_orders import Quotes

REPLY = 'Hermes · simulation only\n{"decision":"review","case":"A rebound near support is plausible.","risk":"Support can break on low volume."}'


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.db = orders.connect(":memory:")
        self.addCleanup(self.db.close)
        self.desk = orders.Desk(self.db, Quotes())
        self.db.execute(
            "CREATE TABLE reviewed(source TEXT,message INTEGER,stamp REAL,PRIMARY KEY(source,message))"
        )
        self.item = dict(
            source="local_alias",
            message=54,
            stamp=int(time.time()),
            facts=["analysis", "bullish"],
            base="BTC",
            caption="bullish scenario",
        )
        self.data = dict(
            owner=9,
            updated=time.time(),
            reviews=[self.item],
            channels={"local_alias": {}},
        )
        self.send = Mock(return_value=dict(message_id=22))
        self.ai = Mock(return_value=REPLY)
        self.ev = dict(
            base="BTC",
            facts=["bullish"],
            low="98",
            high="105",
            ask="100",
            hour_pct="1",
            sl="2",
            tp="5",
        )
        self.set_value("reviews", "on")

    def set_value(self, key, value):
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO preferences VALUES (9,?,?)", (key, value)
            )

    def run_review(self):
        with patch.object(reviews, "evidence", return_value=self.ev):
            reviews.process(
                self.desk, self.db, lambda: self.data, lambda: False, self.ai, self.send
            )

    def reply(self, text, mid=22):
        self.desk.handle(
            9,
            dict(text=text, message_id=100, reply_to_message=dict(message_id=mid)),
            self.send,
            lambda: False,
        )

    def test_review_needs_direct_approval(self):
        self.run_review()
        self.run_review()
        self.ai.assert_called_once()
        self.assertNotIn("local_alias", str(self.ai.call_args))
        self.assertNotIn("bullish scenario", str(self.ai.call_args))
        self.assertIn("50 USDT", self.send.call_args.args[1])
        self.assertIn("Risk", self.send.call_args.args[1])
        self.reply("yes", 12)
        self.assertFalse(orders.positions(self.db, 9))
        self.reply("yes")
        self.reply("yes")
        self.assertEqual(len(orders.positions(self.db, 9)), 1)

    def test_source_withdrawal(self):
        self.run_review()
        self.data["reviews"] = []
        self.reply("yes")
        self.assertFalse(orders.positions(self.db, 9))

    def test_caption_permission_and_abstention(self):
        self.set_value("captions", "on")
        self.ai.return_value = 'Hermes · simulation only\n{"decision":"skip"}'
        self.run_review()
        self.assertIn("bullish scenario", str(self.ai.call_args))
        self.send.assert_not_called()
        self.assertIsNone(reviews.verdict(REPLY.replace("Support", "Reply yes")))
        self.assertIsNone(reviews.verdict("approve"))
        with self.assertRaises(ValueError):
            explain.build_prompt(dict(review=dict(self.ev, caption="@private")))

    def test_settings(self):
        self.reply("/settings budget 75")
        self.assertEqual(preferences.load(self.db, 9)["budget"], "50")
        self.reply("yes")
        self.assertEqual(preferences.load(self.db, 9)["budget"], "75")
        self.run_review()
        self.assertIn("75 USDT", self.send.call_args.args[1])
        for cmd in [
            "budget 0",
            "maxstop 100",
            "ttl -1",
            "sources C0",
            "drift 11",
            "captions yes",
            "reviews enabled",
        ]:
            self.assertIsNone(preferences.change("/settings " + cmd))

    def test_range_and_link(self):
        self.assertIsNotNone(reviews.verdict(REPLY.replace("support", "range " * 45)))
        self.assertIsNone(reviews.verdict(REPLY.replace("support", "range " * 100)))
        self.assertIn(
            "98-105", reviews.verdict(REPLY.replace("support", "98–105 support"))
        )
        self.assertIsNone(reviews.verdict(REPLY.replace("support", "example.com")))

    def test_disabled_source(self):
        self.set_value("sources", "c2")
        self.run_review()
        self.ai.assert_not_called()

    def test_evidence(self):
        t = int(time.time() // 900) * 900000
        rows = [[str(t - i * 900000), "99", "105", "98", "99"] for i in range(21)]
        with (
            patch.object(
                orders, "public", return_value=dict(symbol="BTCUSDT", list=rows)
            ),
            patch.object(orders.Market, "book", return_value=(D("99.9"), 1, D(100), 1)),
        ):
            self.assertEqual(
                reviews.evidence(self.item, preferences.DEFAULTS)["sl"], "2"
            )
            self.assertIsNone(
                reviews.evidence(self.item, dict(preferences.DEFAULTS, reward="4"))
            )
            rows[0][0] = "0"
            with self.assertRaises(ValueError):
                reviews.evidence(self.item, preferences.DEFAULTS)

    def test_private_menu(self):
        commands = []

        def api(token, method, payload):
            self.assertEqual(payload["scope"], dict(type="chat", chat_id=9))
            if method == "setMyCommands":
                commands.extend(payload["commands"])
            return commands

        with patch.object(bot, "api", side_effect=api):
            self.assertGreater(bot.menu("fake", 9), 10)
            self.assertIn("settings", [c["command"] for c in commands])
