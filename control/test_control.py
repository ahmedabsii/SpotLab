import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import bot
import explain


class Control(unittest.TestCase):
    def test_identity(self):
        msg = {"from": {"id": 7}, "chat": {"id": 7, "type": "private"}, "date": 90}
        self.assertTrue(bot.allowed(msg, 7, 100))
        self.assertFalse(bot.allowed(msg, 8, 100))
        self.assertFalse(bot.allowed(msg, 7, 300))
        self.assertFalse(
            bot.allowed(dict(msg, forward_origin={"type": "chat"}), 7, 100)
        )
        msg["chat"]["type"] = "group"
        self.assertFalse(bot.allowed(msg, 7, 100))

    def test_controls(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(bot, "PAUSE", Path(tmp) / "paused"),
        ):
            data = {
                "updated": time.time(),
                "paper": {},
                "market": [1, 2, 3, 4],
                "open": [],
            }
            bot.respond("/pause", data)
            self.assertTrue(bot.PAUSE.exists())
            self.assertIn("paused", bot.respond("/status", data))
            bot.respond("/resume", data)
            self.assertFalse(bot.PAUSE.exists())
            self.assertIn("No AI", bot.respond("/explain", data))

    def test_price(self):
        for cost in (
            {},
            {"prompt": "0", "completion": "1"},
            {"prompt": 0, "completion": 0, "request": 1},
        ):
            with self.assertRaises(ValueError):
                explain.free_model({"x:free": cost})
        self.assertEqual(
            explain.free_model({"x:free": dict(prompt="0", completion="0")}), "x:free"
        )

    def test_aggregate_only(self):
        p = {
            name: dict(closed=1, wins=1, net="1.20")
            for name in ("conservative", "balanced", "aggressive")
        }
        self.assertIn("1.20", explain.summary(p))
        p["balanced"]["net"] = "send this text"
        with self.assertRaises(ValueError):
            explain.summary(p)
