import asyncio
import json
import re
import time
from decimal import Decimal as D
from pathlib import Path

from exits import protected, request
from interpret import Jobs, caption
from learning import Learning
from market import Feed
from paper import Paper
from review import capture
from signals import explicit, parse
from summary import paused, publish
from templates import fresh_forward


class Pipeline:
    def __init__(self, db, *, fixture=False):
        self.waiting = {}
        self.leads = {}
        self.db = db
        self.jobs = Jobs(self)
        if fixture and db.execute("PRAGMA database_list").fetchone()[2]:
            raise ValueError("Fixture replay requires a memory database")
        self.learning = None if fixture else Learning(self)
        self.feed = Feed()
        self.paper = Paper(db)
        self.feed.pinned = self.paper.active
        self.feed.on_book = self.paper.tick
        for pair in self.paper.active:
            self.feed.want(pair)
        self.tol = (
            D(
                json.loads(Path(__file__).with_name("settings.json").read_text())[
                    "entry_tolerance_pct"
                ]
            )
            / 100
        )
        if not 0 <= self.tol <= D(".02"):
            raise ValueError("entry tolerance")
        db.execute(
            "CREATE TABLE IF NOT EXISTS health (id INTEGER PRIMARY KEY, stamp REAL, pairs INTEGER, books INTEGER, updates INTEGER, reconnects INTEGER, catalog_age REAL)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS refs (source TEXT, ref TEXT, stamp REAL, PRIMARY KEY(source,ref))"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS checks (source TEXT, message INTEGER, pair TEXT, stamp REAL, status TEXT, age_ms REAL, PRIMARY KEY(source,message))"
        )

    def check(self, setup):
        pair = setup.pair
        status = self.feed.status(pair)
        if status != "listed":
            return status, None
        self.feed.want(pair)
        book = self.feed.book(pair)
        if not book:
            return "waiting_for_book", None
        if not protected(setup, book):
            return "crossed_exit", None
        bid, ask, stamp = book
        age = round(1000 * (time.time() - stamp), 2)
        long = setup.side == "LONG"
        entry = ask if long else bid
        if age < 0 or age > 4000:
            return "stale_book", age
        if not setup.low * (1 - self.tol) <= entry <= setup.high * (1 + self.tol):
            return "outside_range", age
        if not (
            setup.stop < bid <= ask < setup.targets[0]
            if long
            else setup.targets[0] < bid <= ask < setup.stop
        ):
            return "crossed_exit", age
        return "public_checks_only", age

    def save(self, source, mid, setup, status, age):
        self.db.execute(
            "INSERT OR REPLACE INTO checks VALUES(?,?,?,?,?,?)",
            (source, mid, setup.pair, time.time(), status, age),
        )

    def admit(self, source, mid, setup, status, stamp):
        if paused():
            return "paper_paused"
        if status != "public_checks_only":
            return status
        if self.feed.status(setup.pair) != "listed":
            return "instrument_changed"
        if self.learning:
            if not self.learning.authorized(source, mid, stamp):
                return "monitor_only"
        elif source not in ("profile_a", "profile_b", "profile_c"):
            return "channel_review"
        if self.db.execute(
            "SELECT 1 FROM samples WHERE source=? AND message=? AND kind='edit'",
            (source, mid),
        ).fetchone():
            return "edited_review"
        now = time.time()
        if not 0 <= now - stamp <= 300:
            return "expired"
        book = self.feed.book(setup.pair)
        if not book:
            return "stale_book"
        return self.paper.enter(
            source, mid, setup, book, self.feed.rows[setup.pair], now
        )

    async def recheck(self, source, mid, setup, stamp):
        try:
            for _ in range(20):
                await asyncio.sleep(0.25)
                if (source, mid) not in self.waiting:
                    return
                status, age = self.check(setup)
                if status != "waiting_for_book":
                    break
            status = self.admit(source, mid, setup, status, stamp)
            self.save(
                source,
                mid,
                setup,
                "book_timeout" if status == "waiting_for_book" else status,
                age,
            )
        except Exception as exc:
            print("book check failure", type(exc).__name__)

        finally:
            self.waiting.pop((source, mid), None)

    def handle(self, source, m, kind, wall):
        result = self.classify(source, m, kind, wall)
        try:
            if (
                kind == "edit"
                or not self.db.execute(
                    "SELECT 1 FROM samples WHERE source=? AND message=?", (source, m.id)
                ).fetchone()
            ):
                withdraw = kind == "edit" and (source, m.id) in self.leads
                capture(self.leads, source, m, kind, result[0], wall)
                if withdraw and hasattr(self, "owner"):
                    publish(self.db, self.owner, list(self.leads.values()))
        except Exception as exc:
            print("Analysis filter unavailable", type(exc).__name__)
        return result

    def classify(self, source, m, kind, wall):
        if kind == "edit":
            self.jobs.expire(source, m.id)

        found = None
        if self.learning:
            found = self.learning.observe(
                source, m, "edit" if kind == "edit" else "live"
            )
        result = request(self, source, m, kind, wall)
        if result:
            self.jobs.expire(source)
            return result
        label, s = parse(
            "profile_d" if source.startswith("extra_") else source,
            m.raw_text or "",
            bool(m.reply_to),
            bool(m.fwd_from),
            kind == "edit",
        )
        if self.learning:
            if kind == "post" and not fresh_forward(m, wall):
                if found:
                    self.save(source, m.id, found[1], "stale_forward", None)
                return "stale_forward", None, None
            if not found:
                if (
                    kind == "post"
                    and self.learning.authorized(source, m.id, m.date.timestamp())
                    and not paused()
                    and -1 <= wall - m.date.timestamp() <= 120
                    and (
                        not m.fwd_from
                        or not re.search(
                            r"\b(HIT|REACHED|CLOSED|FILLED|ACHIEVED|UPDATE|CANCELLED|RECAP)\b",
                            m.raw_text or "",
                            re.I,
                        )
                    )
                    and caption(m)
                    and re.search(r"\b(?:SL|STOP(?:[ -]?LOSS)?)\b", m.raw_text, re.I)
                    and re.search(
                        r"\b(?:ENTRY|LONG|SHORT|BUY|SELL)\b", m.raw_text, re.I
                    )
                    and not self.db.execute(
                        "SELECT 1 FROM samples WHERE source=? AND message=?",
                        (source, m.id),
                    ).fetchone()
                ):
                    self.jobs.add(source, m, wall)
                    return "interpret_review", None, None
                return (
                    (label, None, None) if not s else ("template_review", s.pair, None)
                )
            _, s = found
            status = self.feed.status(s.pair)
            if status != "listed":
                self.save(source, m.id, s, status, None)
                return "instrument_blocked", s.pair, status
            if not self.learning.authorized(source, m.id, m.date.timestamp()):
                self.save(source, m.id, s, "monitor_only", None)
                return "monitor_only", s.pair, "monitor_only"
            queued = (
                not paused()
                and -1 <= wall - m.date.timestamp() <= 120
                and self.jobs.add(source, m, wall)
            )
            return (
                "candidate",
                s.pair,
                "awaiting_hermes" if queued else "hermes_skipped",
            )
        elif not s:
            return label, None, None
        elif source in ("profile_d", "profile_e") or source.startswith("extra_"):
            return "channel_review", s.pair, None
        elif not explicit(source, m.raw_text) or getattr(m, "edit_date", None):
            return "template_review", s.pair, None
        if any(
            type(entity).__name__
            in (
                "MessageEntityStrike",
                "MessageEntitySpoiler",
                "MessageEntityBlockquote",
            )
            for entity in getattr(m, "entities", None) or ()
        ):
            return "format_review", s.pair, None
        if not -1 <= wall - m.date.timestamp() <= 300:
            return "stale_signal", s.pair, None
        if self.db.execute(
            "SELECT 1 FROM samples WHERE source=? AND message=? AND kind='post'",
            (source, m.id),
        ).fetchone():
            return "duplicate", None, None
        return self.advance(source, m, s, wall, label)

    def advance(self, source, m, s, wall, label):
        if paused() or not -1 <= wall - m.date.timestamp() <= 300:
            return "blocked", s.pair, None
        keys = []
        if m.grouped_id:
            keys.append("album:" + str(m.grouped_id))
        if s.reference:
            keys.append("signal:" + s.reference)
        for key in keys:
            if not self.db.execute(
                "INSERT OR IGNORE INTO refs VALUES(?,?,?)", (source, key, wall)
            ).rowcount:
                return "duplicate", s.pair, None
        status, age = self.check(s)
        status = self.admit(source, m.id, s, status, m.date.timestamp())
        self.save(source, m.id, s, status, age)
        if status == "waiting_for_book":
            self.waiting[source, m.id] = (s, wall)
            asyncio.create_task(self.recheck(source, m.id, s, m.date.timestamp()))
        return label, s.pair, status

    async def heartbeat(self):
        counter = 0
        while True:
            self.jobs.expire()
            f = self.feed
            self.db.execute(
                "INSERT OR REPLACE INTO health VALUES(1,?,?,?,?,?,?)",
                (
                    time.time(),
                    len(f.rows),
                    sum(bool(f.book(p)) for p in f.wanted),
                    f.count,
                    f.reconnects,
                    round(time.monotonic() - f.updated, 1) if f.rows else None,
                ),
            )
            if counter % 360 == 0:
                cut = time.time() - 30 * 86400
                for table, col in [
                    ("samples", "received"),
                    ("checks", "stamp"),
                    ("refs", "stamp"),
                ]:
                    self.db.execute(f"DELETE FROM {table} WHERE {col}<?", (cut,))
            try:
                self.leads = {
                    key: item
                    for key, item in self.leads.items()
                    if time.time() - item["stamp"] <= 300
                }
                publish(self.db, self.owner, list(self.leads.values()))
            except Exception as exc:
                print("summary unavailable", type(exc).__name__)
            counter += 1
            await asyncio.sleep(10)

    async def run(self):
        await asyncio.gather(self.feed.refresh(), self.feed.stream(), self.heartbeat())
