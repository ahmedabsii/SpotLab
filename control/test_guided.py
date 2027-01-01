import time
import unittest
from unittest.mock import patch

import bot
import orders
from test_orders import Quotes


class Guided(unittest.TestCase):
    def setUp(self):
        self.db = orders.connect(":memory:")
        self.addCleanup(self.db.close)
        self.desk = orders.Desk(self.db, Quotes())
        self.sent = []
        self.data = dict(
            owner=7, paper={}, updated=time.time(), checks={"outside_range": 2}
        )
        self.api = self.enterContext(
            patch.object(bot, "api", side_effect=self.telegram)
        )
        self.enterContext(patch.object(bot, "PAUSE", **{"exists.return_value": False}))

    def telegram(self, token, method, payload):
        if method == "sendMessage":
            self.sent.append(payload)
            return dict(message_id=len(self.sent))

    def say(self, text, reply=None):
        msg = dict(
            text=text,
            message_id=100 + len(self.sent),
            reply_to_message=dict(message_id=reply),
        )
        return bot.navigate("t", 7, self.desk, msg, self.data)

    def tap(self, action, mid=None, user=7):
        query = {
            "from": {"id": user},
            "data": action,
            "id": "abc",
            "message": {
                "message_id": mid or len(self.sent),
                "chat": {"id": 7, "type": "private"},
            },
        }
        msg = bot.callback("t", query, 7, self.desk)
        if msg:
            return bot.navigate("t", 7, self.desk, msg, self.data)

    def test_trade_and_manual_results(self):
        self.say("/start")
        self.tap("go order")
        self.tap("step buy")
        self.say("btc")
        self.say("50")
        self.say("101%")
        self.assertIn("below 100", self.sent[-1]["text"])
        self.say("2%")
        self.tap("step 5")
        preview = len(self.sent)
        self.assertIn("Edit", str(self.sent[-1]))
        self.tap("step edit")
        self.tap("step skip")
        self.tap("yes", preview)
        self.assertFalse(orders.positions(self.db, 7))
        mid = self.desk.pending[1]
        self.tap("yes", mid)
        self.tap("yes", mid)
        self.assertEqual(len(orders.positions(self.db, 7)), 1)
        self.say("/order")
        self.tap("step hold")
        self.say("BTC")
        self.assertIn("already hold", self.sent[-1]["text"])
        self.tap("step sellall")
        self.assertIn("Sell entire", self.sent[-1]["text"])
        self.tap("yes")
        self.assertFalse(orders.positions(self.db, 7))
        result = bot.account(self.db, 7, "/explain", self.data)
        self.assertIn("Recently closed", result)
        self.assertIn("Outside range · 2", bot.respond("/checks", self.data))

    def test_stale_back_cancel_and_pause(self):
        self.say("/order")
        self.tap("step buy", user=8)
        self.assertEqual(self.desk.guide.values, [])
        self.tap("step buy")
        self.tap("step hold", 1)
        self.assertEqual(self.desk.guide.values, ["buy"])
        self.tap("step back", 2)
        self.tap("step hold")
        with patch.object(
            self.desk.market, "rules", side_effect=orders.Reject("Not listed")
        ):
            self.say("XYZ")
        self.assertIn("Not listed", self.sent[-1]["text"])
        self.say("BTC")
        bot.PAUSE.exists.return_value = True
        self.tap("step 50")
        self.assertIn("paused", self.sent[-1]["text"])
        bot.PAUSE.exists.return_value = False
        self.tap("step 50")
        self.assertIn("NO STOP LOSS", self.sent[-1]["text"])
        mid = self.desk.pending[1]
        self.say("/order")
        self.assertEqual(self.desk.pending[1], mid)
        self.tap("no", mid)
        self.assertIsNone(self.desk.pending)
        self.say("/order")
        self.desk.guide.until = 0
        self.tap("step buy")
        self.assertIsNone(self.desk.guide)
        self.say("/order")
        self.tap("step cancel")
        self.assertIsNone(self.desk.guide)

    def test_position_limit_prompt(self):
        with patch.object(
            bot.channel_admin,
            "request",
            return_value={"message": "Open position limit · 1"},
        ):
            self.say("/settings")
            self.assertIn("go positions", str(self.sent[-1]))
            self.assertIn("go set_signals", str(self.sent[-1]))
            self.tap("go positions")
            self.assertEqual(self.say("3", len(self.sent)), "/positions 3")
            self.assertEqual(self.say("/settings positions 4"), "/positions 4")

    def test_separate_settings_and_private_reply(self):
        self.say("/start")
        self.assertEqual(self.tap("go signals"), "/signals")
        self.tap("go limits")
        self.assertIn("go set_signals", str(self.sent[-1]))
        self.tap("go set_signals")
        self.assertEqual(self.say("4", len(self.sent)), "/settings signals 4")
        self.tap("go ask")
        prompt = len(self.sent)
        self.assertIsNone(self.say("unrelated"))
        self.assertEqual(self.say("Question", prompt), "/ask Question")
        self.assertEqual(self.say("another message"), "another message")
