import asyncio
import json
import logging
import os
import sqlite3
import sys
import time
from pathlib import Path

from telethon import TelegramClient, events
from telethon.sessions import StringSession

sys.path.insert(0, str(Path(__file__).resolve().parent))
from forward import Recorder, withdraw
from pipeline import Pipeline
from registry import Registry

logging.disable(logging.CRITICAL)
channels = {
    int(k): v
    for k, v in json.loads(
        Path(
            os.environ.get(
                "SPOTLAB_CHANNELS", Path(__file__).with_name("channels.json")
            )
        ).read_text()
    ).items()
}


def connect(path):
    db = sqlite3.connect(path, isolation_level=None)
    db.execute("""CREATE TABLE IF NOT EXISTS samples(
      source TEXT, message INTEGER, kind TEXT, received REAL, stamp INTEGER,
      label TEXT, symbol TEXT, market TEXT, cpu_ms REAL,
      PRIMARY KEY(source,message,kind))""")
    return db


def register(client, db, pipe, registry=None, recorder=None):
    def selected(e):
        return e.chat_id in (registry.active if registry else channels)

    async def record(e, kind):
        wall = time.time()
        start = time.perf_counter()
        if not selected(e) or not e.is_channel:
            return
        m = e.message
        if registry:
            source, since = registry.active[e.chat_id]
            if m.date.timestamp() < since:
                return
        else:
            source = channels[e.chat_id]
        key = None
        if recorder and recorder.active(wall):
            try:
                key = recorder.capture(
                    e.chat_id,
                    source,
                    m,
                    kind,
                    wall,
                    getattr(getattr(e, "original_update", None), "pts", None),
                )
                if kind == "post" and m.date.timestamp() >= recorder.start:
                    if key is None:
                        return
                    if getattr(m, "edit_date", None):
                        kind = "edit"
            except Exception as exc:
                print("Forward capture failure", type(exc).__name__)
                await client.disconnect()
                return
        stamp = (m.edit_date if kind == "edit" else m.date) or m.date
        try:
            result = pipe.handle(source, m, kind, wall)
        except Exception as ex:
            print("classification failure", type(ex).__name__)
            result = ("error", None, None)
        try:
            if recorder:
                recorder.decision(key, m, result)
            db.execute(
                "INSERT OR IGNORE INTO samples VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    source,
                    m.id,
                    kind,
                    wall,
                    int(stamp.timestamp()),
                    *result,
                    (time.perf_counter() - start) * 1000,
                ),
            )
        except sqlite3.Error as ex:
            print("database failure", type(ex).__name__)
            await client.disconnect()

    @client.on(events.NewMessage(func=selected, incoming=True))
    async def new(e):
        await record(e, "post")

    @client.on(events.MessageEdited(func=selected))
    async def edit(e):
        await record(e, "edit")

    if recorder:

        @client.on(events.MessageDeleted(func=selected))
        async def deleted(e):
            if not selected(e) or not e.is_channel:
                return
            source = registry.active[e.chat_id][0] if registry else channels[e.chat_id]
            for mid in e.deleted_ids:
                try:
                    recorder.remove(
                        e.chat_id,
                        source,
                        mid,
                        time.time(),
                        getattr(e.original_update, "pts", None),
                    )
                except sqlite3.Error as exc:
                    print("Forward deletion capture failure", type(exc).__name__)
                    await client.disconnect()
                    return
                withdraw(pipe, source, mid)


async def main():
    if "SPOTLAB_CHANNELS" not in os.environ:
        raise RuntimeError("Private channel configuration required")
    creds = Path(os.environ["CREDENTIALS_DIRECTORY"])
    cfg = json.loads((creds / "telegram-app").read_bytes())
    session = StringSession((creds / "telegram-session").read_text().strip())
    client = TelegramClient(
        session,
        cfg["api_id"],
        cfg["api_hash"],
        device_model="SpotLab Oracle",
        catch_up=False,
        connection_retries=3,
    )
    db = connect(Path(os.environ["STATE_DIRECTORY"]) / "samples.sqlite")
    pipe = Pipeline(db)
    registry = Registry(db, pipe, client, channels)
    recorder = (
        Recorder(Path(os.environ["STATE_DIRECTORY"]) / "forward.sqlite", time.time())
        if os.getenv("SPOTLAB_FORWARD") == "1"
        else None
    )
    register(client, db, pipe, registry, recorder)
    server = None
    try:
        await client.connect()
        me = await client.get_me()
        if not me:
            raise RuntimeError("invalid session")
        pipe.owner = me.id
        server = await registry.start()
        print("Telegram authenticated. Active channel filters:", len(registry.active))
        task = asyncio.gather(
            pipe.run(),
            *([recorder.run(client, registry)] if recorder else []),
            registry.audit.run(
                registry, Path(os.environ["STATE_DIRECTORY"]) / "audit.once"
            ),
        )
        done, _ = await asyncio.wait(
            [task, client.disconnected], return_when=asyncio.FIRST_COMPLETED
        )
        if task in done:
            await task
        raise RuntimeError("connection ended")
    finally:
        if server:
            server.close()
        await client.disconnect()
        if recorder:
            recorder.db.close()
        db.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as ex:
        print("Listener stopped:", type(ex).__name__)
        sys.exit(1)
