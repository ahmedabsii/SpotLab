import unittest
from unittest.mock import Mock, patch

import bot
import channel_admin
import explain
import orders
import preferences


class Tests(unittest.TestCase):
    def test_mode_buttons(self):
        db = orders.connect(":memory:")
        self.addCleanup(db.close)
        desk = orders.Desk(db, None)
        with (
            patch.object(bot, "api"),
            patch.object(bot, "send", return_value=dict(message_id=51)) as send,
            patch.object(
                channel_admin,
                "request",
                side_effect=[
                    dict(message="settings", settings=dict(mode="tp1")),
                    dict(message="preview", ticket="key"),
                    dict(message="saved"),
                ],
            ) as rpc,
        ):
            bot.picker("token", 6, "/mode", {})
            action = send.call_args.args[3][2][0]["callback_data"]
            self.assertEqual(action, "mode tp3")

            def tap(action, mid):
                bot.callback(
                    "token",
                    {
                        "id": "abc",
                        "from": {"id": 6},
                        "data": action,
                        "message": {
                            "message_id": mid,
                            "chat": {"id": 6, "type": "private"},
                        },
                    },
                    6,
                    desk,
                )

            tap(action, 40)
            rpc.assert_called_with(6, "mode", "tp3")
            tap("yes", 51)
            rpc.assert_called_with(6, "apply", "key")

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


class Confirmations(unittest.TestCase):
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
            chat("/approve C1", 0)
            chat("yes", 87)
            self.assertEqual(rpc.call_count, 1)
            chat("yes", 88)
            rpc.assert_called_with(9, "apply", "t")


class ChatFlow(unittest.TestCase):
    def setUp(self):
        self.db = orders.connect(":memory:")
        self.addCleanup(self.db.close)
        self.desk = orders.Desk(self.db, None)
        self.db.execute(
            "CREATE TABLE signal_budget(day INTEGER PRIMARY KEY,used INTEGER)"
        )

    def test_private_buttons(self):
        q = dict(
            id="x",
            data="yes",
            message=dict(message_id=87, chat=dict(id=9, type="private")),
        )
        q["from"] = dict(id=9)
        self.desk.handle(
            9,
            dict(text="/settings signals 3", message_id=12),
            Mock(return_value=dict(message_id=88)),
            lambda: False,
        )
        with patch.object(bot, "api"), patch.object(bot, "send"):
            bot.callback("x", q, 9, self.desk)
            self.assertTrue(self.desk.pending)
            q["message"]["message_id"] = 88
            q["from"]["id"] = 10
            bot.callback("x", q, 9, self.desk)
            self.assertTrue(self.desk.pending)
            q["from"]["id"] = 9
            bot.callback("x", q, 9, self.desk)
            self.assertFalse(self.desk.pending)
            self.assertEqual(preferences.load(self.db, 9)["signals"], "3")

    def test_hold_and_usage(self):
        import time

        self.db.execute(
            "INSERT INTO manual(owner,base,qty,price,cost,stop,opened,request) VALUES(9,'BTC','1','9','9','off',0,1)"
        )
        data = dict(updated=time.time(), open=[], paper={})
        self.assertIn("BTC", bot.account(self.db, 9, "/open", data))
        self.assertIn("1 open", bot.account(self.db, 9, "/results", data))
        with patch.object(bot, "explain") as ai:
            self.assertIn(
                "5 of 5", bot.account(self.db, 9, "/ask how much usage left", data)
            )
            ai.assert_not_called()

    def test_picker(self):
        with patch.object(bot, "send") as send:
            self.assertTrue(
                bot.picker(
                    "x",
                    9,
                    "/validate",
                    dict(tracked={"demo": dict(code=7, title="Demo")}),
                )
            )
            self.assertEqual(
                send.call_args.args[3][0][0]["callback_data"], "validate C7"
            )

    def test_buttons_attached_to_preview_only(self):
        with patch.object(bot, "api") as api:
            bot.send("t", 9, "Reply yes to this message within 60s or /cancel.")
            self.assertEqual(
                [
                    b["callback_data"]
                    for b in api.call_args.args[2]["reply_markup"]["inline_keyboard"][0]
                ],
                ["yes", "no"],
            )
            bot.send("t", 9, "No pending preview.")
            self.assertNotIn("reply_markup", api.call_args.args[2])


class SignalHistory(unittest.TestCase):
    def test_page_actions(self):
        with (
            patch.object(bot, "api") as api,
            patch.object(
                channel_admin,
                "request",
                return_value={
                    "message": "two",
                    "code": 8,
                    "page": 2,
                    "pages": 3,
                    "ids": [42],
                },
            ) as rpc,
        ):
            event = {
                "id": "id",
                "from": {"id": 6},
                "message": {"message_id": 5, "chat": {"id": 6, "type": "private"}},
                "data": "signals C8 2",
            }
            bot.callback("token", event, 7, None)
            rpc.assert_not_called()
            bot.callback("token", event, 6, None)
            rpc.assert_called_once_with(6, "signals", "C8 2")
            self.assertEqual(api.call_args.args[1], "editMessageText")
            keys = api.call_args.args[2]["reply_markup"]["inline_keyboard"]
            self.assertEqual(
                [x["callback_data"] for row in keys for x in row],
                ["trace C8 42", "signals C8 1", "signals C8 3", "channels_for_signals"],
            )
            bot.callback("token", event | {"data": "trace C8 42"}, 6, None)
            rpc.assert_called_with(6, "signal_info", "C8 42")


class ChannelDashboard(unittest.TestCase):
    def test_owner_dashboard(self):
        panel = {
            "message": "Stats",
            "keyboard": [[dict(text="Stops", callback_data="dash 7 1 stops 1")]],
        }
        with (
            patch.object(bot, "api") as api,
            patch.object(channel_admin, "request", return_value=panel) as rpc,
        ):
            self.assertTrue(bot.picker("t", 5, "/dashboard", {}))
            rpc.assert_called_with(5, "dashboard", "30 0 summary 1")
            self.assertEqual(api.call_args.args[1], "sendMessage")
            bot.picker("t", 5, "/dashboard c8", {})
            rpc.assert_called_with(5, "dashboard", "30 8 summary 1")
            query = dict(
                id="a",
                data="dash 7 1 stops 1",
                message=dict(message_id=10, chat=dict(id=5, type="private")),
            )
            query["from"] = {"id": 5}
            rpc.reset_mock()
            bot.callback("t", query, 4, None)
            rpc.assert_not_called()
            bot.callback("t", query, 5, None)
            rpc.assert_called_once_with(5, "dashboard", "7 1 stops 1")
            self.assertEqual(api.call_args.args[1], "editMessageText")


class ContextActions(unittest.TestCase):
    data = dict(
        tracked={
            "one": dict(title="Example Signals", code=1, automatic=True),
            "two": dict(title="Sample", code=2, automatic=False),
        }
    )

    def test_enable_and_disable_have_state(self):
        for op in ("/approve", "/disable", "/signals"):
            with patch.object(bot, "send") as send:
                bot.picker("x", 7, op, self.data)
                rows = send.call_args.args[3]
                self.assertIn("Enabled", rows[0][0]["text"])
                self.assertIn("Disabled", rows[1][0]["text"])
                if op == "/approve":
                    self.assertEqual(rows[0][0]["callback_data"], "channel C1")
                    self.assertEqual(rows[1][0]["callback_data"], "approve C2")
        self.assertIn("disable C1", str(channel_admin.panel(self.data, "C1")))
        self.assertIn("approve C2", str(channel_admin.panel(self.data, "C2")))

    def test_joined_results(self):
        matches = [
            dict(title="Example", username="example", code=1, peer="-1001234567"),
            dict(title="Private", username="", code=None, peer="-1001234568"),
        ]
        with patch.object(channel_admin, "request", return_value=dict(matches=matches)):
            _, keys = channel_admin.search(7, "ex")
            self.assertEqual(keys[0][0]["callback_data"], "channel C1")
            self.assertEqual(keys[1][0]["callback_data"], "addchannel -1001234568")

    def test_local_question(self):
        with patch.object(
            channel_admin,
            "request",
            side_effect=[dict(ids=[23]), dict(message="No position")],
        ) as rpc:
            result = bot.account(
                None, 7, "/ask What happened to the recent Example signal?", self.data
            )
            self.assertIn("No position", result)
            rpc.assert_called_with(7, "signal_info", "C1 23")
