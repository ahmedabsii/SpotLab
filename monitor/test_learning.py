import time
import unittest
from datetime import timedelta
from types import SimpleNamespace

from listener import connect
from pipeline import Pipeline
from registry import Registry
from templates import recognize
from test_monitor import B, C, F, S
from test_paper import book, market, msg


class History:
    async def iter_dialogs(self):
        yield SimpleNamespace(id=-1001234567890, entity="test")

    async def iter_messages(self, entity, limit):
        assert limit == 200
        for i in range(3):
            yield msg(F.replace("105", str(105 + i)), i + 1)
        yield msg("Analysis only", 5)
        yield msg(B, 6)
        yield msg(F.replace("BTC", "NOLIST"), 7)


class LearningTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = connect(":memory:")
        self.addCleanup(self.db.close)
        self.p = Pipeline(self.db)
        self.p.owner = 1
        market(self.p)
        book(self.p)
        self.l = self.p.learning
        self.src = "profile_d"
        self.client = History()
        self.registry = Registry(
            self.db, self.p, self.client, {-1001234567890: self.src}
        )

    def emit(self, body, i):
        m = msg(body, i)
        return self.p.handle(self.src, m, "post", time.time())

    def test_layouts(self):
        for ticket in [
            B,
            S,
            C,
            F,
            "Pair: BTC/USDT\nDirection: LONG\nSL: 95\nEntry price: 100\nTP1: 105",
        ]:
            result = recognize(msg(ticket))
            self.assertTrue(result, ticket)
            shape, s = result
            self.assertNotIn("BTC", shape)
            self.assertNotIn("100", shape)
            self.assertNotIn("ETH", shape)
            self.assertLessEqual(s.leverage, 10)
        for bad in [
            F + "\nWait",
            F + "\n#ETH",
            F + "\nSL: 91",
            F.replace("SL:", "Exit:"),
            F + "\nTP1 hit",
            F.replace("100", "90"),
            F + "\nExample only",
            F.replace("BTC/USDT", "BTC/USDC"),
        ]:
            self.assertIsNone(recognize(msg(bad)), bad)

    def test_decorated_ticket_and_relative_stops(self):
        ticket = "🔱 #BTC\n🟢 LONG\n‼️ Leverage: 10x\n✅ Entry Range: 100\n🔥 Target 1 - 105\n⛔️ Stop Loss: 95"
        s = recognize(msg(ticket))[1]
        self.assertEqual((s.pair, s.leverage), ("BTCUSDT", 10))
        self.assertIsNone(recognize(msg(ticket.replace("95", "below 95"))))
        self.assertIsNone(recognize(msg(ticket.replace("#BTC", "#BT🔥C"))))
        self.assertIsNone(recognize(msg(ticket + "\nBinance futures")))

    async def call(self, op, arg):
        return await self.registry.handle(dict(op=op, arg=arg, owner=1))

    async def enable(self):
        preview = await self.call("approve", "C1")
        self.assertIn(
            "enabled", (await self.call("apply", preview["ticket"]))["message"]
        )
        self.assertNotIn(
            "enabled", (await self.call("apply", preview["ticket"]))["message"]
        )
        self.db.execute("UPDATE consent SET enabled=0")

    answer = '{"v":1,"kind":"trade","base":"BTC","side":"LONG","entry":["100"],"stop":"95","targets":["105"]}'

    async def test_position_ticket(self):
        import json

        from interpret import verify
        from tickets import page

        body = "Coin #BTC/USDT\n\nPosition: LONG \nLeverage:\xa0 Cross 20×\nEntries:\xa0 101 - 99\nTargets: 🎯 105, 110, 120\nStop Loss: 95"
        answer = json.dumps(
            dict(
                v=1,
                kind="trade",
                base="BTC",
                side="LONG",
                entry=["101", "99"],
                stop="95",
                targets=["105", "110", "120"],
            )
        )
        self.assertEqual(
            verify(msg(body + "\n📌 Premium 👉@example_channel✅"), answer), "verified"
        )
        self.assertIsNone(
            recognize(msg(body + "\n📌 Premium 👉@example_channel✅ WAIT"))
        )
        self.assertEqual(self.emit(body, 30)[2], "monitor_only")
        self.assertFalse(self.p.jobs.pending)
        self.assertIn("Monitoring only", page(self.db, "C1")["message"])
        await self.enable()
        self.assertEqual(self.emit(body, 31)[2], "awaiting_hermes")
        key = self.p.jobs.claim("all")["key"]
        self.assertEqual(self.p.jobs.finish(key, answer)["status"], "verified")
        self.assertIn("BTCUSDT", self.p.paper.active)
        self.assertEqual(self.p.jobs.finish(key, answer), {})
        self.assertEqual(verify(msg(body), answer.replace("110", "112")), "mismatch")
        for bad in (
            body + "\nTP1 hit",
            body.replace("BTC", "B🎯TC"),
            body.replace("95", ""),
            body.replace("105, 110", "105,110"),
            body.replace("105", "90"),
            body + "\nif confirmed",
        ):
            self.assertIsNone(recognize(msg(bad)), bad)

    async def test_approval(self):
        self.assertEqual(self.emit(F, 12)[2], "monitor_only")
        self.assertFalse(self.p.jobs.pending)
        self.assertNotIn("ticket", await self.call("approve", "C1 F1"))
        await self.enable()
        self.assertEqual(self.emit(F.replace("BTC", "BTCC"), 14)[2], "unlisted")
        self.assertEqual(self.emit(F, 15)[2], "awaiting_hermes")
        self.assertFalse(self.p.paper.active)
        job = self.p.jobs.claim("c1")
        self.assertEqual(
            self.p.jobs.finish(job["key"], self.answer), {"status": "verified"}
        )
        self.assertEqual(self.p.jobs.finish(job["key"], self.answer), {})
        self.assertIn("verified 1", self.l.report(1, self.src))
        self.assertEqual(
            self.db.execute("select count(*) from trials").fetchone()[0], 1
        )

    def forward(self, mid, delay=3, body=F):
        m = msg(body, mid)
        m.fwd_from = SimpleNamespace(
            date=m.date - timedelta(seconds=delay),
            from_id=SimpleNamespace(channel_id=123456),
            channel_post=11,
        )
        return m

    async def test_forward_approval(self):
        await self.enable()
        m = self.forward(23)
        self.assertEqual(
            self.p.handle(self.src, m, "post", time.time())[2], "awaiting_hermes"
        )
        job = self.p.jobs.claim("c1")
        self.assertEqual(job["signal"], F)
        preview = self.p.jobs.finish(job["key"], self.answer)
        self.assertIn("Forwarded signal", preview["preview"])
        from tickets import report

        self.assertIn("1 forwarded", report(self.db, "C1"))
        self.assertFalse(self.p.paper.active)
        self.assertIn("paper_opened", self.p.jobs.confirm(preview["review"])["message"])
        self.assertNotIn(
            "paper_opened", self.p.jobs.confirm(preview["review"])["message"]
        )

    async def test_original_plus_forward_and_second_channel(self):
        await self.enable()
        m = self.forward(23)
        original = msg(F, 11)
        original.peer_id = m.fwd_from.from_id
        original.date = m.fwd_from.date
        self.p.handle(self.src, original, "post", time.time())
        self.assertTrue(self.p.jobs.claim("c1"))
        self.db.execute("INSERT INTO tracked VALUES(8,987,'extra_8','test',1,0)")
        self.db.execute("INSERT INTO consent VALUES('extra_8',0)")
        self.p.handle("extra_8", m, "post", time.time())
        hidden = self.forward(24)
        hidden.fwd_from = SimpleNamespace(date=original.date)
        self.p.handle(self.src, hidden, "post", time.time())
        self.assertEqual(self.p.jobs.claim("all"), {})
        self.assertEqual(
            self.db.execute(
                "SELECT count(*) FROM interpretations WHERE status='duplicate_origin'"
            ).fetchone()[0],
            2,
        )

    async def test_forward_safety(self):
        await self.enable()
        for mid, delay in [(21, 121), (22, -3), (23, 10), (24, 1), (25, 2)]:
            m = self.forward(mid, delay)
            if mid == 23:
                m.fwd_from.date = None
            if mid == 24:
                m.reply_to = True
            if mid == 25:
                m.raw_text = F + "\nBTC TP1 hit"
            self.p.handle(self.src, m, "post", time.time())
        self.assertFalse(self.p.jobs.pending)
        m = self.forward(30)
        self.p.handle(self.src, m, "post", time.time())
        job = self.p.jobs.claim("all")
        preview = self.p.jobs.finish(job["key"], self.answer)
        self.p.handle(self.src, m, "edit", time.time())
        self.assertNotIn(
            "paper_opened", self.p.jobs.confirm(preview["review"])["message"]
        )
        self.assertFalse(self.p.paper.active)

    async def test_missing_level_requires_confirmation(self):
        await self.enable()
        self.db.execute("UPDATE paper_policy SET mode='tp3'")
        self.emit(F, 15)
        job = self.p.jobs.claim("c1")
        preview = self.p.jobs.finish(job["key"], self.answer)
        self.assertIn("TP3 missing", preview["preview"])
        self.assertFalse(self.p.paper.active)
        self.assertIn("paper_opened", self.p.jobs.confirm(preview["review"])["message"])
        self.assertEqual(
            self.p.jobs.confirm(preview["review"])["message"],
            "Signal expired or withdrawn. No entry.",
        )

    async def test_edited_and_disabled(self):
        await self.enable()
        self.emit(F, 12)
        job = self.p.jobs.claim("all")
        self.p.handle(self.src, msg(F, 12), "edit", time.time())
        self.assertFalse(self.p.jobs.finish(job["key"], self.answer))
        self.emit(B, 13)
        self.assertTrue(self.p.jobs.pending)
        self.l.command("disable", "C1", True)
        self.assertFalse(self.p.jobs.pending)
        self.assertEqual(self.emit(F, 15)[2], "monitor_only")
        self.assertFalse(self.p.paper.active)

    async def test_numeric_boundary(self):
        await self.enable()
        self.p.feed.rows["BTCUSDT"]["priceFilter"] = {"tickSize": "0.01"}
        self.emit("#BTC LONG\nEntry: 100\nTargets: 105\nSL: Below 95", 85)
        job = self.p.jobs.claim("all")
        self.assertEqual(
            self.p.jobs.finish(job["key"], self.answer)["status"], "verified"
        )
        self.assertIn(
            "94.99", self.db.execute("SELECT payload FROM trials LIMIT 1").fetchone()[0]
        )

    async def test_unfamiliar(self):
        await self.enable()
        self.emit("Going long BTC/USDT at 100, stop at 95, target 105", 12)
        job = self.p.jobs.claim("all")
        result = self.p.jobs.finish(job["key"], self.answer)
        self.assertEqual(result["status"], "review")
        self.assertFalse(self.p.paper.active)
        self.assertIn("paper_opened", self.p.jobs.confirm(result["review"])["message"])
        self.assertIn("expired", self.p.jobs.confirm(result["review"])["message"])

    async def test_only_explicit_backtest(self):
        self.assertIsNone(self.registry.study.task)
        self.assertIn("Checking", (await self.call("backtest", "C1"))["message"])
        await self.registry.study.task
        report = (await self.call("notice", ""))["notice"]
        self.assertIn("6 historical posts", report)
        self.assertIn("unlisted 1", report)
        self.assertFalse(self.p.jobs.pending)
        self.assertFalse(self.p.paper.active)
        self.assertFalse(
            self.db.execute("select count(*) from observations").fetchone()[0]
        )

    def test_candles(self):
        from backtest import outcome

        s = recognize(msg(F))[1]
        rows = [[i * 60000, "100", "101", "99", "100"] for i in reversed(range(60))]
        self.assertEqual(outcome(s, 0, rows), "neither")
        rows[-1][2] = "105"
        self.assertEqual(outcome(s, 0, rows), "TP1 first")
        rows[-1][3] = "94"
        self.assertEqual(outcome(s, 0, rows), "ambiguous")
        rows[-1][2] = "101"
        self.assertEqual(outcome(s, 0, rows), "stop first")

    async def test_all_original_profiles_start_in_shadow(self):
        for i, (source, body) in enumerate(
            [
                ("profile_a", B),
                ("profile_b", S),
                ("profile_c", C),
                ("profile_d", F),
                ("profile_e", F),
                ("extra_6", F),
            ]
        ):
            self.assertEqual(
                self.p.handle(source, msg(body, i + 1), "post", time.time())[2],
                "monitor_only",
            )
        self.assertFalse(self.p.paper.active)

    async def test_add_does_not_fetch_history(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        async def dialogs():
            yield SimpleNamespace(
                id=-1008888888888,
                name="Test channel",
                entity=SimpleNamespace(broadcast=True, username="anotherchannel"),
            )

        self.client.iter_dialogs = dialogs
        self.client.iter_messages = AsyncMock(
            side_effect=AssertionError("unexpected history read")
        )
        preview = await self.call("addchannel", "@anotherchannel")
        self.assertIn("automatic PAPER", preview["message"])
        await self.call("apply", preview["ticket"])
        code, src = self.db.execute(
            "select code,source from tracked where peer=-1008888888888"
        ).fetchone()
        self.assertIsNone(self.registry.study.task)
        self.client.iter_messages.assert_not_called()
        self.assertTrue(
            self.db.execute("select 1 from consent where source=?", (src,)).fetchone()
        )
        self.db.execute("update consent set enabled=0")
        self.db.execute("update tracked set since=0")
        self.p.handle(src, msg(F, 87), "post", time.time())
        job = self.p.jobs.claim("all")
        removal = await self.call("removechannel", f"C{code}")
        await self.call("apply", removal["ticket"])
        self.assertFalse(self.p.jobs.finish(job["key"], self.answer))
        self.assertFalse(
            self.db.execute("select 1 from consent where source=?", (src,)).fetchone()
        )
        self.assertFalse(self.p.paper.active)
