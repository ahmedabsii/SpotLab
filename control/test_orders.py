import time
import unittest
from decimal import Decimal as D
from unittest.mock import patch

import bot
import explain
import orders

BUY = "/order buy BTC with 100 USDT stop loss 2% take profit 5%"


class Quotes:
    bid = D("99.9")
    ask = D("100")

    def rules(self, pair, refresh):
        return tuple(map(D, ["0.1", "0.000001", "0.000001", "100", "5", "1000000"]))

    def book(self, pair):
        return self.bid, D(100), self.ask, D(100)


class Manual(unittest.TestCase):
    def setUp(self):
        self.db = orders.connect(":memory:")
        self.addCleanup(self.db.close)
        self.market = Quotes()
        self.desk = orders.Desk(self.db, self.market)
        self.replies = []

    def send(self, body):
        self.replies.append(body)
        return dict(message_id=len(self.replies))

    def chat(self, text, reply=None, owner=77, paused=False):
        self.desk.handle(
            owner,
            dict(
                text=text,
                message_id=100 + len(self.replies),
                reply_to_message=dict(message_id=reply),
            ),
            self.send,
            lambda: paused,
        )
        return self.replies[-1]

    def opened(self):
        return orders.positions(self.db, 77)

    def test_math_and_identity(self):
        preview = self.chat(BUY)
        self.assertIn("2% → 98 USDT", preview)
        self.assertIn("5% → 105 USDT", preview)
        self.chat("yes")
        self.chat("yes", 1, owner=8)
        self.chat("yes", 2)
        self.assertEqual(self.opened(), [])
        receipt = self.chat("YES", 1)
        self.assertIn("Take profit · sell at 105 USDT", receipt)
        self.assertIn("Stop loss · 98 USDT", receipt)
        self.chat("yes", 1)
        self.assertEqual(len(self.opened()), 1)
        self.assertEqual(self.opened()[0]["stop"], "98")
        self.assertGreaterEqual(orders.cash(self.db, 77), 900)

    def test_fail_closed(self):
        for cmd in [
            BUY + " 4x",
            BUY + " maybe",
            BUY.replace("2%", "0%"),
            "/order buy BTC with 100 USDT",
            BUY.replace("100", "1200"),
            BUY.replace("100", "1"),
        ]:
            self.chat(cmd)
            self.assertIsNone(self.desk.pending)
        self.chat(BUY, paused=True)
        self.assertIsNone(self.desk.pending)
        self.chat(BUY)
        self.chat("yes", len(self.replies), paused=True)
        self.assertFalse(self.opened())

    def test_replacement_cancel_expiry(self):
        self.chat(BUY)
        self.chat(BUY)
        self.chat("yes", 1)
        self.chat("/cancel")
        self.chat("yes", 2)
        self.chat(BUY)
        with patch("orders.time.monotonic", return_value=time.monotonic() + 61):
            self.assertIn("expired", self.chat("yes", len(self.replies)))
        self.assertFalse(self.opened())

    def test_reprice(self):
        self.chat(BUY)
        self.market.ask = D(101)
        self.assertIn("changed", self.chat("yes", 1))
        self.assertFalse(self.opened())
        self.market.ask = D("100.2")
        self.chat(BUY)
        self.market.ask = D("100.1")
        self.chat("yes", 3)
        self.assertEqual(self.opened()[0]["stop"], "98.1")

    def test_stop_and_replay(self):
        self.chat(BUY)
        self.chat("yes", 1)
        self.market.bid = D(95)
        orders.check_exits(self.db, self.market)
        orders.check_exits(self.db, self.market)
        self.assertFalse(self.opened())
        self.assertLess(orders.cash(self.db, 77), 995)
        self.assertIn("stop", self.chat("/portfolio"))

    def test_explicit_holding_only(self):
        self.assertIn("NO STOP LOSS", self.chat("/order hold Bitcoin with 50 USDT"))
        self.assertFalse(self.opened())
        self.chat("yes", 1)
        self.market.bid = D(1)
        orders.check_exits(self.db, self.market)
        self.assertEqual(self.opened()[0]["stop"], "off")
        with patch.object(
            bot,
            "explain",
            return_value="Hermes · simulation only\n/order hold BTC with 50 USDT",
        ):
            self.assertIn(
                "No validated",
                bot.respond("/draft buy BTC with 50 USDT", dict(updated=time.time())),
            )

    def test_sell(self):
        self.chat("/order convert 100 USDT to Bitcoin SL 2%")
        self.chat("yes", 1)
        self.chat("/order sell BTC")
        self.assertTrue(self.opened())
        self.chat("yes", 3)
        self.assertFalse(self.opened())
        self.assertIn("manual", self.chat("/portfolio"))

    def test_target_before_sell_confirmation(self):
        self.chat(BUY)
        self.chat("yes", 1)
        self.chat("/order sell BTC")
        self.market.bid = D(106)
        self.market.ask = D(107)
        orders.check_exits(self.db, self.market)
        self.chat("yes", 3)
        self.assertIn("target", self.chat("/portfolio"))
        self.assertGreater(orders.cash(self.db, 77), 1000)

    def test_draft_is_inert(self):
        with patch.object(
            bot, "explain", return_value="Hermes · simulation only\n" + BUY
        ):
            self.assertIn(
                "No validated", bot.respond("/draft buy BTC", dict(updated=time.time()))
            )
            self.assertEqual(
                BUY,
                bot.respond(
                    "/draft buy BTC for 100 USDT SL 2% TP 5%", dict(updated=time.time())
                ),
            )
        self.assertIsNone(self.desk.pending)
        self.assertIn("INCOMPLETE", explain.build_prompt({"draft": "buy BTC"}))
        with patch.object(
            bot, "explain", return_value="Hermes · simulation only\n/pause"
        ):
            self.assertIn(
                "No validated", bot.respond("/draft buy BTC", dict(updated=time.time()))
            )

    def test_async_draft_requires_owner_yes(self):
        with (
            patch.object(
                bot, "explain", return_value="Hermes · simulation only\n" + BUY
            ),
            patch.object(
                bot, "send", side_effect=lambda token, owner, text: self.send(text)
            ),
            patch.object(bot, "PAUSE") as pause,
        ):
            pause.exists.return_value = False
            worker = bot.dispatch(
                "fake",
                "/draft Buy Bitcoin with 100 USDT stop 2% target 5%",
                dict(updated=time.time(), owner=77),
                None,
                self.desk,
                111,
            )
            worker.join(3)
            self.assertFalse(self.opened())
            self.assertIn("PAPER ONLY", self.replies[0])
            self.chat("yes", 1)
            self.assertTrue(self.opened())

    def test_cancel_while_hermes_thinks(self):
        generation = self.desk.begin_draft()
        self.chat("/cancel")
        self.desk.finish_draft(generation, 77, 1, BUY, self.send, lambda: False)
        self.assertIsNone(self.desk.pending)

    def test_cache_refresh_and_stale(self):
        self.assertEqual(orders.parse(BUY)[0], "BTC")
        market = orders.Market()
        row = dict(
            symbol="BTCUSDT",
            baseCoin="BTC",
            quoteCoin="USDT",
            status="Trading",
            priceFilter=dict(tickSize="1"),
            lotSizeFilter=dict(
                basePrecision="1",
                minOrderQty="1",
                maxMarketOrderQty="100",
                minOrderAmt="1",
                maxOrderAmt="100",
            ),
        )
        with patch.object(orders, "public", return_value=dict(list=[row])) as fetch:
            market.rules("BTCUSDT")
            market.rules("BTCUSDT")
            market.rules("BTCUSDT", True)
            self.assertEqual(fetch.call_count, 2)
            fetch.return_value = dict(
                s="BTCUSDT", b=[["99", "2"]], a=[["100", "3"]], ts=0
            )
            with self.assertRaises(orders.Reject):
                market.book("BTCUSDT")


class DraftIdentity(unittest.TestCase):
    def test_reject_substitution_and_swapped_exits(self):
        with patch.object(
            bot, "explain", return_value="Hermes · simulation only\n" + BUY
        ):
            for request in [
                "buy BTCC for 100 USDT SL 2% TP 5%",
                "buy ETH for 100 USDT SL 2% TP 5%",
                "buy BTC for 100 USDT SL 5% TP 2%",
                "do not buy BTC for 100 USDT SL 2% TP 5%",
            ]:
                self.assertIn(
                    "No validated",
                    bot.respond("/draft " + request, dict(updated=time.time())),
                )
