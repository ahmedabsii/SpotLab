import unittest
from unittest.mock import Mock, patch

import bot
import channel_admin
import explain
import orders
import preferences


class Tests(unittest.TestCase):
    def test_channel_approval(self):
        db = orders.connect(":memory:")
        self.addCleanup(db.close)
        desk = orders.Desk(db, None)
        send = Mock(return_value=dict(message_id=51))

        def handle(text, mid=51):
            desk.handle(
                6,
                dict(text=text, message_id=9, reply_to_message=dict(message_id=mid)),
                send,
                lambda: False,
            )

        with patch.object(
            channel_admin,
            "request",
            side_effect=[{"ticket": "abc", "message": "Track?"}, {"message": "done"}],
        ) as rpc:
            handle("/addchannel @example")
            handle("yes", 50)
            self.assertEqual(rpc.call_count, 1)
            handle("yes")
            rpc.assert_called_with(6, "apply", "abc")
            handle("yes")
            self.assertEqual(rpc.call_count, 2)

    def test_cancel(self):
        db = orders.connect(":memory:")
        self.addCleanup(db.close)
        desk = orders.Desk(db, None)
        with patch.object(
            channel_admin,
            "request",
            return_value={"ticket": "abc", "message": "Remove?"},
        ) as rpc:
            for text in ("/removechannel C2", "/cancel", "yes"):
                desk.handle(
                    6,
                    dict(text=text, message_id=1, reply_to_message=dict(message_id=2)),
                    Mock(return_value=dict(message_id=2)),
                    lambda: False,
                )
            self.assertEqual(rpc.call_count, 1)

    def test_stable_codes_without_names(self):
        paper = {
            k: dict(closed=0, wins=0, net="0")
            for k in ["balanced", "conservative", "aggressive"]
        }
        d = dict(
            channels={"extra_8": {}},
            tracked={"extra_8": dict(code=8, title="Private name")},
            paper=paper,
            by_channel={"extra_8": paper},
            latest={},
            open=[],
        )
        self.assertIn("C8 Private name", channel_admin.listing("/channels", d))
        prompt = explain.build_prompt(bot.ask_payload("test", d))
        self.assertNotIn("Private name", prompt)
        self.assertIn("C8:", prompt)
        self.assertTrue(preferences.change("/settings sources C8"))
        d["channels"] = {}
        self.assertIn("0 tracked", channel_admin.listing("/channels", d))
        self.assertNotIn("C8:", explain.build_prompt(bot.ask_payload("test", d)))


class Formats(unittest.TestCase):
    def test_fictional_example(self):
        example = explain.fictional(
            "#<ASSET> <SIDE>\nENTRY: <N>-<N>\nTARGET <N>: <N>\nTARGET <N>: <N>\nSTOP LOSS: <N>"
        )
        self.assertIn("#DEMO LONG", example)
        self.assertIn("TARGET 2: 104", example)
        self.assertNotIn("<N>", example)
        self.assertIn("STOP LOSS: 95", example)

    def test_template_prompt(self):
        self.assertIn(
            "PASS",
            explain.build_prompt(
                dict(layout="<ASSET> <SIDE>\nENTRY: <N>\nSL: <N>\nTP: <N>")
            ),
        )
        with self.assertRaises(ValueError):
            explain.build_prompt(dict(layout="https://private"))

    def test_owner_confirmation(self):
        db = orders.connect(":memory:")
        self.addCleanup(db.close)
        desk = orders.Desk(db, None)
        send = Mock(return_value=dict(message_id=88))

        def chat(text, reply):
            desk.handle(
                9,
                dict(text=text, message_id=2, reply_to_message=dict(message_id=reply)),
                send,
                lambda: False,
            )

        with patch.object(
            channel_admin,
            "request",
            side_effect=[dict(ticket="t", message="Enable?"), dict(message="enabled")],
        ) as rpc:
            chat("/approve C1 F1", 0)
            chat("yes", 87)
            self.assertEqual(rpc.call_count, 1)
            chat("yes", 88)
            rpc.assert_called_with(9, "apply", "t")
