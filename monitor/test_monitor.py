import json
import sqlite3
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from pipeline import Pipeline
from signals import parse
from telethon.tl.types import PeerChannel
from telethon.utils import get_peer_id

B = "🔥 SIGNAL ID: #B001\nCOIN: #BTC/USDT (5-10x)\nDirection: LONG | Type: Swing\nENTRY: 100 – 101\nTARGETS: 105 – 110 - 115\nSTOP LOSS: 95"
S = "#BTC\nLONG\nLeverage: 20x\nEntry Range: 100\nTarget 1 - 105ً\nTarget 2 - 110\nStop Loss: 95"
C = "ETH Short\nEntry Zone: 100-101\nTarget 1: 95\nTarget 2: 90\nStop-Loss: 105\nAfter reaching the first target you can put the rest of the position to breakeven."
F = "$BTC/USDT LONG\nEntry: $100\nTarget: $105\nSL: $95"


class Tests(unittest.TestCase):
    def test_ids(self):
        ids = json.loads(Path(__file__).with_name("channels.json").read_text())
        self.assertEqual(len(ids), 5)
        for id in ids:
            self.assertEqual(get_peer_id(PeerChannel(int(id[4:]))), int(id))

    def test_profiles(self):
        for source, body, count in [
            ("profile_a", B, 3),
            ("profile_b", S, 2),
            ("profile_c", C, 2),
            ("profile_d", F, 1),
            ("profile_e", F, 1),
        ]:
            with self.subTest(source=source):
                label, s = parse(source, body)
                self.assertEqual(label, "candidate")
                self.assertEqual(len(s.targets), count)
                self.assertEqual(
                    s.pair, "ETHUSDT" if source == "profile_c" else "BTCUSDT"
                )

    def test_false_positives(self):
        for body in [
            "",
            "TP3 done",
            "LONG",
            "JUST IN: BTC hits 100",
            "أعد الدخول من السعر الحالي",
            "CANCEL",
            "DO NOT BUY",
            B + "\n#ETH",
            B + "\nSL: 92",
            B.replace("95", "100"),
            B.replace("105", "112"),
            B + "\nSHORT",
            B + "\nProfit: 23%",
            B + "\nIF PRICE BREAKS",
            B.replace("100", "1,00"),
        ]:
            self.assertIsNone(parse("profile_a", body)[1], body)
        self.assertIsNone(parse("profile_b", S.replace("95", "999"))[1])
        self.assertIsNone(parse("profile_d", "$HYPE ANALYSIS\n$TAO/USDT above 150")[1])
        self.assertIsNone(parse("profile_e", F + "\nWait for a retest")[1])

    def test_metadata(self):
        for kw in ["reply", "forward", "edited"]:
            self.assertIsNone(parse("profile_a", B, **{kw: True})[1])

    def test_market(self):
        p = Pipeline(sqlite3.connect(":memory:"))
        f = p.feed
        s = parse("profile_a", B)[1]
        self.assertEqual(p.check(s)[0], "catalog_unavailable")
        f.rows = {
            "BTCUSDT": dict(
                symbol="BTCUSDT",
                baseCoin="BTC",
                quoteCoin="USDT",
                status="Trading",
                marginTrading="none",
            )
        }
        f.updated = time.monotonic()
        self.assertEqual(f.status("UNKNOWNUSDT"), "unlisted")
        self.assertEqual(p.check(s)[0], "no_uta_margin")
        f.rows["BTCUSDT"]["marginTrading"] = "utaOnly"
        self.assertEqual(p.check(s)[0], "waiting_for_book")
        msg = dict(
            topic="orderbook.1.BTCUSDT",
            type="snapshot",
            ts=int(time.time() * 1000),
            data=dict(s="BTCUSDT", a=[["101", "1"]], b=[["100", "1"]]),
        )
        f.ingest(msg)
        self.assertEqual(p.check(s)[0], "public_checks_only")
        msg["ts"] -= 5000
        f.ingest(msg)
        self.assertIsNone(f.book("BTCUSDT"))
        f.updated -= 950
        self.assertEqual(p.check(s)[0], "catalog_unavailable")

    def test_duplicates(self):
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE samples(source,message,kind)")
        p = Pipeline(db, fixture=True)
        m = SimpleNamespace(
            raw_text=B,
            date=datetime.now(timezone.utc),
            id=1,
            reply_to=None,
            fwd_from=None,
            grouped_id=None,
        )
        self.assertEqual(p.handle("profile_a", m, "post", time.time())[0], "candidate")
        m.id = 2
        self.assertEqual(p.handle("profile_a", m, "post", time.time())[0], "duplicate")
        self.assertEqual(
            p.handle("profile_a", m, "post", time.time() + 500)[0], "stale_signal"
        )


class Routing(unittest.IsolatedAsyncioTestCase):
    async def test_telethon_events(self):
        from listener import channels, connect, register
        from telethon import TelegramClient
        from telethon.sessions import MemorySession
        from telethon.tl.types import Message, UpdateNewChannelMessage

        client = TelegramClient(MemorySession(), 1, "0" * 32)
        db = connect(":memory:")
        pipe = Pipeline(db, fixture=True)
        register(client, db, pipe)
        from test_paper import book, market

        market(pipe)
        book(pipe)
        callback, builder = client.list_event_handlers()[0]
        await builder.resolve(client)
        for channel in list(channels) + [-1001234567890]:
            peer = PeerChannel(abs(channel) - 10**12)
            msg = Message(
                id=123,
                peer_id=peer,
                from_id=peer,
                date=datetime.now(timezone.utc),
                message=B
                if channels.get(channel) == "profile_a"
                else "Market commentary",
                post=True,
                out=False,
            )
            event = builder.build(UpdateNewChannelMessage(msg, 1, 1))
            event._set_client(client)
            if builder.filter(event):
                await callback(event)
                await callback(event)
        self.assertEqual(db.execute("select count(*) from samples").fetchone()[0], 5)
        self.assertEqual(
            db.execute("select label from samples where source='profile_a'").fetchone()[
                0
            ],
            "candidate",
        )
        self.assertEqual(db.execute("select count(*) from trials").fetchone()[0], 3)
        time.sleep(0.005)
        book(pipe, "119", "120", age=0)
        self.assertEqual(db.execute("select count(*) from fills").fetchone()[0], 3)
        self.assertNotIn("Market commentary", str(list(db.iterdump())))
        db.close()
