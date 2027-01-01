import asyncio
import sqlite3
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from forward import DAY, Recorder, candidates
from forward_prices import Collector, pull
from listener import channels, connect, register
from pipeline import Pipeline
from telethon import TelegramClient
from telethon.sessions import MemorySession
from telethon.tl.types import (
    Message,
    PeerChannel,
    UpdateDeleteChannelMessages,
    UpdateDeleteMessages,
    UpdateEditChannelMessage,
    UpdateNewChannelMessage,
)
from test_paper import msg


class TestForward(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "forward.sqlite"
        self.start = int(time.time()) - 360
        self.r = Recorder(self.path, self.start)
        self.addCleanup(self.r.db.close)
        self.peer = next(iter(channels))
        self.reg = NS(active={self.peer: ("s", 0)})
        self.m = msg("#O/USDT LONG\nEntry: 1\nSL: 0.95\nTP1: 1.1")
        self.m.date = datetime.fromtimestamp(self.start + 60, timezone.utc)

    def capture(self, kind="post"):
        return self.r.capture(self.peer, "s", self.m, kind, time.time())

    async def test_real_event_builders(self):
        client = TelegramClient(MemorySession(), 1, "0" * 32)
        db = connect(":memory:")
        self.addCleanup(db.close)
        pipe = Pipeline(db, fixture=True)
        register(client, db, pipe, recorder=self.r)

        async def send(n, update):
            callback, builder = client.list_event_handlers()[n]
            await builder.resolve(client)
            event = builder.build(update)
            event.original_update = update
            event._set_client(client)
            if builder.filter(event):
                await callback(event)

        peer = PeerChannel(abs(self.peer) - 10**12)
        m = Message(
            id=42,
            peer_id=peer,
            from_id=peer,
            date=self.m.date,
            message="Analysis #O/USDT",
            post=True,
            out=False,
        )
        await send(0, UpdateNewChannelMessage(m, 1, 1))
        await send(0, UpdateNewChannelMessage(m, 1, 1))
        m.edit_date = self.m.date
        for i in [2, 3, 4]:
            m.message = f"revision {i}"
            await send(1, UpdateEditChannelMessage(m, i, 1))
        await send(2, UpdateDeleteMessages([42], 5, 1))
        await send(2, UpdateDeleteChannelMessages(peer.channel_id, [42, 43], 6, 2))
        await send(2, UpdateDeleteChannelMessages(peer.channel_id, [42], 7, 1))
        self.assertEqual(
            self.r.db.execute(
                "SELECT kind,caption FROM observations ORDER BY id"
            ).fetchall(),
            [
                ("post", "Analysis #O/USDT"),
                ("edit", "revision 2"),
                ("edit", "revision 3"),
                ("edit", "revision 4"),
                ("delete", None),
                ("delete", None),
            ],
        )
        self.assertFalse(pipe.paper.active)
        with self.assertRaises(sqlite3.IntegrityError):
            self.r.db.execute("DELETE FROM observations")

    def test_restart_and_cutoff(self):
        self.capture()
        again = Recorder(self.path, self.start + 20 * DAY)
        self.addCleanup(again.db.close)
        self.assertEqual(again.finish, self.start + 90 * DAY)
        self.assertFalse(again.capture(self.peer, "s", self.m, "post", time.time()))
        self.assertFalse(again.capture(self.peer, "s", self.m, "edit", again.finish))
        again.beat(self.reg, self.start + 300)
        self.assertEqual(again.db.execute("SELECT count(*) FROM gaps").fetchone()[0], 1)
        self.assertEqual(
            again.db.execute("SELECT count(*) FROM observations").fetchone()[0], 1
        )

    async def test_archive_only_recovery(self):
        self.capture()
        data = [self.m]

        async def it(*args, **kwargs):
            for m in data:
                yield m

        async def scan():
            await self.r.reconcile(
                NS(iter_messages=it), self.reg, self.peer, None, True, time.time() + 10
            )

        await scan()
        self.m.raw_text = "edited"
        await scan()
        data.clear()
        await scan()
        await scan()
        self.r.remove(self.peer, "s", 1, time.time())
        self.assertEqual(
            [
                x[0]
                for x in self.r.db.execute("select kind from observations order by id")
            ],
            ["post", "recovered_revision", "missing", "delete"],
        )
        self.assertFalse(self.r.db.execute("select * from decisions").fetchall())

    def test_explicit_symbols(self):
        for text in ["#O", "O/USDT", "#O_USDT", "O LONG", "LONG O", "Coin: #OUSDT"]:
            self.assertIn("OUSDT", candidates(text))
        self.assertNotIn("OUSDT", candidates("#OO/USDT"))

    async def test_market_separation_restart_and_actual_ticks(self):
        self.capture()
        now = int(time.time())
        c = Collector(self.root)
        self.addCleanup(c.db.close)
        self.addCleanup(c.events.close)
        c.catalog.updated = time.monotonic()
        c.catalog.spot = {"OUSDT": dict(id="O_USDT")}
        c.catalog.contracts = {"OUSDT": dict(id="O_USDT", perpetual=True)}
        c.catalog.rows = c.catalog.spot
        with c.db:
            c.discover(now)
            c.subscriptions(now)
            c.discover(now)
        self.assertEqual(c.db.execute("select count(*) from tracks").fetchone()[0], 3)
        for f, kind, base in [(c.spot, "spot", 1), (c.perp, "futures", 3)]:
            for i in [0, 1]:
                f.gate_tick(
                    dict(
                        event="update",
                        channel=kind + ".book_ticker",
                        result=dict(
                            s="O_USDT",
                            a=str(base + 1 + i),
                            b=str(base + i),
                            A=1,
                            B=1,
                            t=now * 1000 + i,
                        ),
                    ),
                    {"OUSDT"},
                    kind,
                )
            f.flush(c.db, now + 5)
        self.assertEqual(
            c.db.execute(
                "select bid_low,ask_high,updates from quotes order by venue"
            ).fetchall(),
            [("3", "5", 2), ("1", "3", 2)],
        )
        self.assertEqual(c.db.execute("select last from cursor").fetchone()[0], 1)

        async def inline(fn, *args):
            return fn(*args)

        with (
            patch("forward_prices.asyncio.to_thread", inline),
            patch(
                "forward_prices.pull",
                return_value=[("spot", "OUSDT", now, "1", "2", "1", "2", "1", now)],
            ),
        ):
            task = asyncio.create_task(c.prices())
            for _ in range(100):
                await asyncio.sleep(0.01)
                if c.db.execute("SELECT count(*) FROM candles").fetchone()[0]:
                    break
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(c.db.execute("select close from candles").fetchone(), ("2",))

    def test_mark_and_spot(self):
        with patch(
            "forward_prices.fetch",
            return_value=[dict(t=120, o="1", l="1", h="2", c="1", v=0)],
        ) as f:
            self.assertEqual(
                pull("mark", "OUSDT", 120, 180)[0][3:7], ("1", "2", "1", "1")
            )
            self.assertIn("mark_O_USDT", f.call_args[0][0])
        with patch(
            "forward_prices.fetch",
            return_value=[["120", "0", "2", "3", "1", "1", "100", "true"]],
        ):
            self.assertEqual(
                pull("spot", "OUSDT", 120, 180)[0][3:7], ("1", "3", "1", "2")
            )
