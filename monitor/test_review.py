import time
import unittest

from listener import connect
from pipeline import Pipeline
from review import lead
from test_paper import msg


class Reviews(unittest.TestCase):
    def test_redaction(self):
        row = lead(
            msg(
                "$BTC Analysis bullish @private https://example.com/coin t.me/test email@example.com"
            ),
            "analysis",
            time.time(),
        )
        self.assertEqual(row["caption"], "$BTC Analysis bullish")

    def test_filter(self):
        for s in ["$BTC", "BTC/USDT", "BTCUSDT", "#BTC"]:
            m = msg(s + " ANALYSIS bullish support")
            row = lead(m, "analysis", time.time())
            self.assertEqual(row["base"], "BTC")
            self.assertIn("support", row["facts"])
        for text in [
            "BTC/USDT hit target",
            "$BTC analysis wait",
            "$BTC bullish #ETH",
            "$BTC EXIT",
            "$BTC bearish analysis",
            "$BTC analysis if price climbs",
            "$BTC analysis do not buy",
            "$BTC analysis 10x",
            "$BTC analysis VIP",
            "$BTC analysis sold short",
        ]:
            self.assertIsNone(lead(msg(text), "analysis", time.time()), text)
        self.assertIsNone(lead(msg("$BTC analysis"), "analysis", time.time() + 130))

    def test_never_opens_or_processes_edit(self):
        db = connect(":memory:")
        self.addCleanup(db.close)
        pipe = Pipeline(db)
        m = msg("$BTC ANALYSIS bullish support")
        pipe.handle("profile_d", m, "post", time.time())
        self.assertEqual(len(pipe.leads), 1)
        self.assertFalse(pipe.paper.active)
        pipe.handle("profile_d", m, "edit", time.time())
        self.assertFalse(pipe.leads)
        self.assertFalse(pipe.paper.active)
