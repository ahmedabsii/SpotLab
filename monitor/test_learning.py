import time
import unittest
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
        self.l.queue(self.src)

    async def scan(self):
        await self.l.scan(self.client, -1001234567890, self.src)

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
            self.assertLessEqual(s.leverage, 3)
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
        self.assertEqual((s.pair, s.leverage), ("BTCUSDT", 3))
        self.assertIsNone(recognize(msg(ticket.replace("95", "below 95"))))
        self.assertIsNone(recognize(msg(ticket.replace("#BTC", "#BT🔥C"))))
        self.assertIsNone(recognize(msg(ticket + "\nBinance futures")))

    async def test_approval(self):
        await self.scan()
        self.assertEqual(self.l.counts(1), (3, 0))
        self.assertEqual(self.l.counts(2), (1, 0))
        self.assertIn("unlisted 1", self.l.report(1, self.src))
        self.assertFalse(self.p.paper.active)
        self.assertEqual(
            self.db.execute("select count(*) from checks").fetchone()[0], 0
        )
        self.assertIn("notice", self.l.work())
        job = self.l.work()
        self.assertEqual(job["fid"], 1)
        self.assertNotIn("BTC", job["layout"])

        async def call(op, arg):
            return await self.registry.handle(dict(op=op, arg=arg, owner=1))

        await call("assessed", "1 pass")
        self.assertNotIn("ticket", await call("approve", "C1 F1"))
        self.assertEqual(self.emit(F, 12)[2], "format_shadow")
        self.assertIn("notice", self.l.work())
        preview = await call("approve", "C1 F1")
        self.assertFalse(self.p.paper.active)
        result = await call("apply", preview["ticket"])
        self.assertIn("enabled", result["message"])
        self.assertNotIn("enabled", (await call("apply", preview["ticket"]))["message"])
        self.assertEqual(self.emit(B, 13)[2], "format_shadow")
        self.assertEqual(self.emit(F.replace("BTC", "BTCC"), 14)[2], "unlisted")
        self.assertFalse(self.p.paper.active)
        self.db.execute("update layouts set enabled=0 where id=1")
        self.assertEqual(self.emit(F.replace("105", "109"), 15)[2], "awaiting_hermes")
        self.assertFalse(self.p.paper.active)
        job = self.p.jobs.claim("c1")
        while job and "109" not in job["signal"]:
            self.p.jobs.finish(job["key"], "{}")
            job = self.p.jobs.claim("c1")
        answer = '{"v":1,"kind":"trade","base":"BTC","side":"LONG","entry":["100"],"stop":"95","targets":["109"]}'
        self.assertEqual(self.p.jobs.finish(job["key"], answer), {"status": "verified"})
        self.assertEqual(self.p.jobs.finish(job["key"], answer), {})
        self.assertIn("verified 1", self.l.report(1, self.src))
        self.assertEqual(
            self.db.execute("select count(*) from trials").fetchone()[0], 3
        )
        self.assertEqual(
            self.db.execute("select distinct pair from trials").fetchone()[0], "BTCUSDT"
        )

    async def test_no_shortcut(self):
        await self.scan()
        self.emit(F, 12)
        self.assertFalse(self.l.command("approve", "C1 F1")[1])
        self.db.execute("update layouts set ai='pass' where id=1")
        self.assertTrue(self.l.command("approve", "C1 F1")[1])
        self.p.handle(self.src, msg(F, 12), "edit", time.time())
        self.assertFalse(self.l.command("approve", "C1 F1")[1])
        self.assertFalse(self.p.paper.active)
        self.l.command("relearn", "C1", True)
        self.assertEqual(self.l.counts(1), (0, 0))
        await self.scan()
        self.assertFalse(self.l.command("approve", "C1 F1")[1])

    async def test_drift_and_disable(self):
        await self.scan()
        self.db.execute("update layouts set ai='pass',mode='approved'")
        for mid in range(11, 14):
            self.emit("Unknown format\nEntry: 100\nMaybe", mid)
        self.assertIn("suspended", self.l.report(1, self.src))
        self.l.command("disable", "C1", True)
        self.assertIn("disabled", self.l.report(1, self.src))
        self.assertEqual(self.emit(F, 15)[2], "format_shadow")
        self.assertFalse(self.p.paper.active)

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
                "format_shadow",
            )
        self.assertFalse(self.p.paper.active)
