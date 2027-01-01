"""Private Telegram evidence. History refreshes never enter the trading pipeline."""

import asyncio
import json
import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

DAY = 86400
SCHEMA = """
CREATE TABLE IF NOT EXISTS window(id INTEGER PRIMARY KEY CHECK(id=1),start INTEGER,finish INTEGER);
CREATE TABLE IF NOT EXISTS observations(
 id INTEGER PRIMARY KEY,peer INTEGER,source TEXT,mid INTEGER,kind TEXT,
 received REAL,posted INTEGER,edited INTEGER,pts INTEGER,caption TEXT,metadata TEXT);
CREATE INDEX IF NOT EXISTS versions ON observations(peer,mid,id);
CREATE INDEX IF NOT EXISTS chronology ON observations(peer,posted);
CREATE UNIQUE INDEX IF NOT EXISTS original ON observations(peer,mid) WHERE kind='post';
CREATE UNIQUE INDEX IF NOT EXISTS tombstone ON observations(peer,mid) WHERE kind='delete';
CREATE TABLE IF NOT EXISTS symbols(
 observation INTEGER,pair TEXT,until REAL,PRIMARY KEY(observation,pair));
CREATE INDEX IF NOT EXISTS expiry ON symbols(until);
CREATE TABLE IF NOT EXISTS decisions(observation INTEGER PRIMARY KEY,label TEXT,symbol TEXT,market TEXT);
CREATE TABLE IF NOT EXISTS scans(peer INTEGER,at REAL,full INTEGER,seen INTEGER,status TEXT);
CREATE TABLE IF NOT EXISTS health(at REAL PRIMARY KEY,channels TEXT);
CREATE TABLE IF NOT EXISTS gaps(start REAL,finish REAL);
CREATE TRIGGER IF NOT EXISTS no_change BEFORE UPDATE ON observations BEGIN SELECT RAISE(ABORT,'immutable'); END;
CREATE TRIGGER IF NOT EXISTS no_purge BEFORE DELETE ON observations BEGIN SELECT RAISE(ABORT,'immutable'); END;
"""


def timestamp(d):
    return int(d.timestamp()) if d else None


def utc(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def candidates(text):
    """Research identifiers only. Never pass these guesses to order admission."""
    body = text.upper()
    bases = set(re.findall(r"(?<![A-Z0-9])([A-Z0-9]{1,16}) *(?:[/_-] *)?USDT\b", body))
    bases.update(re.findall(r"[#$]([A-Z][A-Z0-9]{0,15})\b", body))
    for pattern in (
        r"(?m)^\s*([A-Z0-9]{1,16}) +(?:LONG|SHORT)\b",
        r"\b(?:LONG|SHORT|BUY|SELL|PAIR|COIN|SYMBOL) *:? +([A-Z0-9]{1,16})\b",
    ):
        bases.update(re.findall(pattern, body))
    return {
        b.removesuffix("USDT") + "USDT"
        for b in bases
        if not b.isdigit() and b != "USDT"
    }


class Recorder:
    def __init__(self, path, now):
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript(SCHEMA)
        self.db.execute(
            "INSERT OR IGNORE INTO window VALUES(1,?,?)",
            (int(now), int(now) + 90 * DAY),
        )
        self.start, self.finish = self.db.execute(
            "SELECT start,finish FROM window"
        ).fetchone()
        self.last = (
            self.db.execute("SELECT max(at) FROM health").fetchone()[0] or self.start
        )

    def active(self, wall):
        return self.start <= wall < self.finish

    def watch(self, key, pairs, posted):
        self.db.executemany(
            "INSERT OR IGNORE INTO symbols VALUES(?,?,?)",
            [
                (key, p, posted + DAY + 300)
                for p in pairs
                if re.fullmatch("[A-Z0-9]{1,16}USDT", p)
            ],
        )

    def capture(self, peer, src, m, kind, wall, pts=None):
        posted = timestamp(m.date)
        edit = timestamp(getattr(m, "edit_date", None))
        if not self.active(wall) or not self.start <= posted < self.finish:
            return
        body = m.raw_text or ""
        fwd = m.fwd_from
        meta = json.dumps(
            dict(
                reply=getattr(m, "reply_to_msg_id", None),
                album=getattr(m, "grouped_id", None),
                forward=bool(fwd),
                forwarded_at=timestamp(getattr(fwd, "date", None)),
                forward_post=getattr(fwd, "channel_post", None),
                media=type(getattr(m, "media", None)).__name__,
                entities=[
                    (type(e).__name__, e.offset, e.length)
                    for e in getattr(m, "entities", None) or []
                ],
            ),
            sort_keys=True,
        )
        if kind == "post" and edit:
            kind = "first_seen_edited"
        last = self.db.execute(
            "SELECT kind,edited,caption,metadata,pts FROM observations WHERE peer=? AND mid=? ORDER BY id DESC LIMIT 1",
            (peer, m.id),
        ).fetchone()
        if last:
            if last[0] == "delete" or (
                kind == "first_seen_edited" and last[1:] == (edit, body, meta, pts)
            ):
                return
            if kind == "snapshot":
                if last[1:4] == (edit, body, meta) or (last[1] or 0) > (edit or 0):
                    return
                kind = "recovered_revision"
            if kind == "edit" and last == (kind, edit, body, meta, pts):
                return
        self.db.execute("BEGIN")
        try:
            cur = self.db.execute(
                "INSERT OR IGNORE INTO observations VALUES(NULL,?,?,?,?,?,?,?,?,?,?)",
                (peer, src, m.id, kind, wall, posted, edit, pts, body, meta),
            )
            if cur.rowcount:
                self.watch(cur.lastrowid, candidates(body), posted)
            self.db.commit()
            return cur.lastrowid if cur.rowcount else None
        except Exception:
            self.db.rollback()
            raise

    def decision(self, key, m, result):
        if key is None:
            return
        self.db.execute("INSERT INTO decisions VALUES(?,?,?,?)", (key, *result))
        if result[1]:
            self.watch(key, [result[1]], timestamp(m.date))

    def remove(self, peer, src, mid, wall, pts=None, kind="delete"):
        if not self.active(wall):
            return
        row = self.db.execute(
            "SELECT kind,posted FROM observations WHERE peer=? AND mid=? ORDER BY id DESC LIMIT 1",
            (peer, mid),
        ).fetchone()
        if kind == "missing" and (not row or row[0] in ("delete", "missing")):
            return
        self.db.execute(
            "INSERT OR IGNORE INTO observations VALUES(NULL,?,?,?,?,?,?,NULL,?,NULL,NULL)",
            (peer, src, mid, kind, wall, row[1] if row else None, pts),
        )

    def beat(self, registry, now):
        if not self.active(now):
            return
        if now - self.last > 90:
            self.db.execute("INSERT INTO gaps VALUES(?,?)", (self.last, now))
        self.db.execute(
            "INSERT INTO health VALUES(?,?)",
            (now, json.dumps(registry.active, sort_keys=True)),
        )
        self.last = now

    async def reconcile(self, client, registry, peer, entity, full, wall):
        """Only a completed scan can mark absence. Never infer deletion from ID gaps."""
        src, since = registry.active[peer]
        cutoff = max(self.start, since, 0 if full else int(wall) - DAY)
        seen = set()
        async for m in client.iter_messages(
            entity,
            offset_date=datetime.fromtimestamp(int(wall), timezone.utc),
            wait_time=1,
        ):
            if registry.active.get(peer) != (src, since):
                return
            if timestamp(m.date) < cutoff:
                break
            seen.add(m.id)
            self.capture(peer, src, m, "snapshot", time.time())
        if registry.active.get(peer) != (src, since):
            return
        now = time.time()
        known = self.db.execute(
            "SELECT DISTINCT mid FROM observations WHERE peer=? AND posted>=? AND posted<? AND received<?",
            (peer, cutoff, int(wall) - 60, wall),
        )
        for mid in {x[0] for x in known} - seen:
            self.remove(peer, src, mid, now, kind="missing")
        self.db.execute(
            "INSERT INTO scans VALUES(?,?,?,?,?)",
            (peer, now, int(full), len(seen), "ok"),
        )

    async def scan(self, client, registry):
        checked = set()
        while self.active(time.time()):
            try:
                peers = set(registry.active)
                entities = {}
                async for d in client.iter_dialogs():
                    if d.id in peers:
                        entities[d.id] = d.entity
                    if len(entities) == len(peers):
                        break
                for peer in peers:
                    if not self.active(time.time()):
                        return
                    if peer not in registry.active:
                        continue
                    now = time.time()
                    last = self.db.execute(
                        "SELECT max(at) FROM scans WHERE peer=? AND full=1 AND status='ok'",
                        (peer,),
                    ).fetchone()[0]
                    full = peer not in checked or not last or now - last >= DAY
                    try:
                        await self.reconcile(
                            client, registry, peer, entities[peer], full, now
                        )
                        checked.add(peer)
                    except Exception as exc:
                        self.db.execute(
                            "INSERT INTO scans VALUES(?,?,?,?,?)",
                            (peer, time.time(), int(full), 0, type(exc).__name__),
                        )
                        print("Forward scan incomplete", type(exc).__name__)
                        if getattr(exc, "seconds", 0):
                            await asyncio.sleep(exc.seconds)
                    await asyncio.sleep(2)
            except Exception as exc:
                print("Forward dialog scan incomplete", type(exc).__name__)
                self.db.execute(
                    "INSERT INTO scans VALUES(NULL,?,0,0,?)",
                    (time.time(), type(exc).__name__),
                )
                await asyncio.sleep(getattr(exc, "seconds", 0))
            await asyncio.sleep(900)

    async def run(self, client, registry):
        async def pulse():
            while self.active(time.time()):
                self.beat(registry, time.time())
                await asyncio.sleep(30)

        await asyncio.gather(pulse(), self.scan(client, registry))


def withdraw(pipe, source, mid):
    pipe.jobs.expire(source, mid)
    pipe.leads.pop((source, mid), None)
    pipe.stop_wait((source, mid), "publisher_deleted")


def status(directory):
    db = sqlite3.connect(f"file:{directory}/forward.sqlite?mode=ro", uri=True)
    start, end = db.execute("SELECT start,finish FROM window").fetchone()
    print("Forward study UTC", utc(start), "to", utc(end))
    print(
        "Last listener heartbeat",
        db.execute("SELECT datetime(max(at),'unixepoch') FROM health").fetchone()[0],
    )
    print(
        "Recorded events",
        dict(db.execute("SELECT kind,count(*) FROM observations GROUP BY kind")),
    )
    print(
        "History checks",
        dict(db.execute("SELECT status,count(*) FROM scans GROUP BY status")),
    )
    print(
        "Listener gaps over 90s", db.execute("SELECT count(*) FROM gaps").fetchone()[0]
    )
    prices = sqlite3.connect(f"file:{directory}/prices.sqlite?mode=ro", uri=True)
    print(
        "Last market heartbeat",
        prices.execute("SELECT datetime(max(at),'unixepoch') FROM pulses").fetchone()[
            0
        ],
    )
    print(
        "Quote intervals", prices.execute("SELECT count(*) FROM quotes").fetchone()[0]
    )
    print(
        "Market data warnings",
        prices.execute("SELECT count(*) FROM errors").fetchone()[0],
    )
    print("Price candles", prices.execute("SELECT count(*) FROM candles").fetchone()[0])
    print(
        "Market requests",
        dict(prices.execute("SELECT status,count(*) FROM tracks GROUP BY status")),
    )


if __name__ == "__main__":
    status(Path("/var/lib/spotlab-monitor"))
