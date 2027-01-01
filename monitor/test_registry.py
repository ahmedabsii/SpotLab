import asyncio
import time
import unittest
from datetime import datetime, timezone
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import patch

from listener import connect, register
from pipeline import Pipeline
from registry import Registry
from summary import PROFILES, snapshot
from test_monitor import B, F
from test_paper import book, market, msg


class Fake:
    def __init__(self, seed):
        self.peers = {**seed, -1009999999999: "TestRoom"}
        self.handlers = []

    def on(self, event):
        def hook(cb):
            self.handlers.append((event, cb))

        return hook

    async def iter_dialogs(self):
        for peer, name in self.peers.items():
            yield SimpleNamespace(
                id=peer,
                name=name,
                entity=SimpleNamespace(username=name, broadcast=True),
            )
        yield SimpleNamespace(
            id=4, name="unrelated", entity=SimpleNamespace(broadcast=False)
        )


class Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = connect(":memory:")
        self.addCleanup(self.db.close)
        self.p = Pipeline(self.db, fixture=True)
        self.p.owner = 11
        self.seed = {-1009000000000 - i: k for i, k in enumerate(PROFILES, 1)}
        self.client = Fake(self.seed)
        self.reg = Registry(self.db, self.p, self.client, self.seed)
        register(self.client, self.db, self.p, self.reg)
        mock = patch("registry.publish")
        mock.start()
        self.addCleanup(mock.stop)

    async def change(self, op, arg):
        preview = await self.reg.handle(dict(owner=11, op=op, arg=arg))
        self.assertIn("ticket", preview)
        confirm = dict(owner=11, op="apply", arg=preview["ticket"])
        result = await self.reg.handle(confirm)
        self.assertIn("already applied", (await self.reg.handle(confirm))["message"])
        return result

    async def test_slots(self):
        async def call(value=""):
            return await self.reg.handle(dict(owner=11, op="positions", arg=value))

        self.assertEqual((await call())["limit"], 1)
        for bad in ["0", "11", "1.5", "2x"]:
            self.assertNotIn("ticket", await call(bad))
        self.assertIn("ticket", await call("3"))
        self.assertEqual((await call())["limit"], 1)
        await self.change("positions", "3")
        Pipeline(self.db, fixture=True)
        self.assertEqual((await call())["limit"], 3)

    async def test_paper_controls(self):
        async def read():
            return (await self.reg.handle(dict(owner=11, op="mode")))["settings"]

        self.assertNotIn(
            "ticket", await self.reg.handle(dict(owner=99, op="leverage", arg="10x"))
        )
        self.assertNotIn(
            "ticket", await self.reg.handle(dict(owner=11, op="leverage", arg="50x"))
        )
        await self.reg.handle(dict(owner=11, op="leverage", arg="10x"))
        self.assertEqual((await read())["leverage"], "3x")
        for k, v in [("mode", "tp3"), ("leverage", "10x"), ("protection", "on")]:
            await self.change(k, v)
        Pipeline(self.db, fixture=True)
        self.assertEqual(
            await read(), dict(mode="tp3", leverage="10x", protection="on")
        )

    async def test_filter_survives_restart(self):
        finder = await self.reg.handle(dict(owner=11, op="findchannel", arg="TestRoom"))
        self.assertIn("TestRoom", finder["message"])
        link = await self.reg.handle(
            dict(owner=11, op="findchannel", arg="https://t.me/TestRoom")
        )
        self.assertEqual(finder["matches"], link["matches"])
        self.assertIsNone(link["matches"][0]["code"])
        self.assertNotIn("unrelated", finder["message"])
        peer = -1009999999999
        event, cb = self.client.handlers[0]
        e = SimpleNamespace(chat_id=peer, is_channel=True, message=msg(F))
        self.assertFalse(event.func(e))
        await self.change("addchannel", "@testroom")
        self.assertTrue(event.func(e))
        e.message.date = datetime.fromtimestamp(time.time() - 90, timezone.utc)
        await cb(e)
        self.assertFalse(self.p.leads)
        e.message.date = datetime.fromtimestamp(time.time() + 1, timezone.utc)
        await cb(e)
        self.assertIn(("extra_6", 1), self.p.leads)
        self.assertFalse(self.p.paper.active)
        await self.change("removechannel", "C6")
        self.assertFalse(event.func(e))
        self.assertFalse(self.p.leads)
        self.reg = Registry(self.db, self.p, self.client, self.seed)
        self.assertNotIn(peer, self.reg.active)
        await self.change("addchannel", "C6")
        self.assertEqual(self.reg.active[peer][0], "extra_6")
        self.assertEqual(snapshot(self.db, 11)["tracked"]["extra_6"]["code"], 6)

    async def test_zero_and_restore(self):
        for i in range(1, 6):
            await self.change("removechannel", "C" + str(i))
        self.reg = Registry(self.db, self.p, self.client, self.seed)
        self.assertFalse(self.reg.active)
        self.assertFalse(snapshot(self.db, 11)["channels"])
        await self.change("addchannel", "C4")
        self.assertEqual(snapshot(self.db, 11)["tracked"][PROFILES[3]]["code"], 4)

    async def test_wrong_identity_and_unjoined(self):
        for owner, arg in [
            (12, "@TestRoom"),
            (11, "@unrelated"),
            (11, "@unknown"),
            (11, "t.me/+abc"),
        ]:
            self.assertNotIn(
                "ticket",
                await self.reg.handle(dict(owner=owner, op="addchannel", arg=arg)),
            )
        self.assertEqual(len(self.reg.active), 5)

    async def test_remove_pending(self):
        market(self.p)
        self.assertEqual(
            self.p.handle("profile_a", msg(B), "post", time.time())[2],
            "waiting_for_book",
        )
        await self.change("removechannel", "C5")
        book(self.p)
        await asyncio.sleep(0.32)
        self.assertFalse(self.p.paper.active)
        self.assertEqual(
            self.db.execute("SELECT status FROM checks").fetchone()[0],
            "channel_removed",
        )

    async def test_keep_exits(self):
        market(self.p)
        book(self.p)
        self.assertEqual(
            self.p.handle("profile_a", msg(B), "post", time.time())[2], "paper_opened"
        )
        await self.change("removechannel", "C5")
        now = time.time() + 1
        self.p.paper.tick("BTCUSDT", (D(94), D(95), now), now)
        self.assertEqual(
            self.db.execute(
                "SELECT COUNT(*) FROM fills WHERE reason='stop'"
            ).fetchone()[0],
            3,
        )
