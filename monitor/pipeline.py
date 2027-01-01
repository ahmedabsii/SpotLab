import asyncio
import json
import re
import time
from decimal import Decimal as D
from pathlib import Path

import dashboard
import journal
from exits import protected, request
from interpret import Jobs, caption
from learning import Learning
from market import Feed
from paper import Paper
from review import capture
from signals import explicit, parse
from summary import paused, publish
from templates import fresh_forward

RECHECK_SECONDS = 30


def between_exits(s, book):
    bid, ask = book[:2]
    return (
        s.stop < bid <= ask < s.targets[0]
        if s.side == "LONG"
        else s.targets[0] < bid <= ask < s.stop
    )


class Pipeline:
    def __init__(self, db, *, fixture=False):
        self.waiting = {}
        self.deadlines = {}
        self.next_check = {}
        self.leads = {}
        self.db = db
        self.jobs = Jobs(self)
        if fixture and db.execute("PRAGMA database_list").fetchone()[2]:
            raise ValueError("Fixture replay requires a memory database")
        self.learning = None if fixture else Learning(self)
        self.feed = Feed()
        self.paper = Paper(db)
        dashboard.initialize(db)
        self.feed.pinned = self.paper.active
        self.feed.on_book = self.tick
        for pair, raw in db.execute(
            "SELECT pair,payload FROM trials WHERE closed IS NULL"
        ):
            self.feed.bound[pair] = bool(json.loads(raw).get("perpetual"))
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

        for source, mid in db.execute(
            "SELECT source,message FROM checks WHERE status IN ('watching','waiting_for_book')"
        ).fetchall():
            db.execute(
                "UPDATE checks SET status='restart_cancelled' WHERE source=? AND message=?",
                (source, mid),
            )
            journal.event(
                db,
                source,
                mid,
                "Cancelled",
                "Monitor restarted · no historical entry",
                True,
            )

    def bounds(self, s):
        below, above = (
            (s.stop, s.targets[0]) if s.side == "LONG" else (s.targets[0], s.stop)
        )
        return (
            s.low - min(s.low * self.tol, (s.low - below) / 3),
            s.high + min(s.high * self.tol, (above - s.high) / 3),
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
        if not between_exits(setup, book):
            return "crossed_exit", age
        lower, upper = self.bounds(setup)
        if not lower <= entry <= upper:
            return "outside_range", age
        return "public_checks_only", age

    def save(self, source, mid, setup, status, age):
        self.db.execute(
            "INSERT OR REPLACE INTO checks VALUES(?,?,?,?,?,?)",
            (source, mid, setup.pair, time.time(), status, age),
        )

        if self.learning:
            book = self.feed.book(setup.pair)
            quote = ""
            if book and status in (
                "watching",
                "outside_range",
                "crossed_exit",
                "paper_opened",
                "borrowing_unavailable",
                "paper_busy",
                "size_out_of_bounds",
            ):
                low, high = self.bounds(setup)
                quote = f" · bid {book[0]} ask {book[1]} · allowed {low:.9g}–{high:.9g}"
            message = {
                "watching": "Checking every 30s until "
                + time.strftime(
                    "%H:%M:%S UTC", time.gmtime(self.deadlines.get((source, mid), 0))
                ),
                "unlisted": "Pair unavailable · Hermes skipped",
                "paper_opened": "Paper position opened",
                "crossed_exit": "Stop or TP1 boundary reached · skipped",
                "expired": "Entry window expired",
                "book_timeout": "No fresh quote · skipped",
                "borrowing_unavailable": "Borrowing unavailable for this side",
            }.get(status, status.replace("_", " "))
            if status == "paper_opened":
                row = self.db.execute(
                    "SELECT payload FROM trials WHERE source=? AND message=? AND json_extract(payload,'$.primary')=1",
                    (source, mid),
                ).fetchone()
                if row:
                    state = json.loads(row[0])
                    message += f" · TP{state['goal'] + 1} · {state['qty']} at {state['entry']} · exposure {D(state['exposure']):.3f}×"
            journal.event(
                self.db,
                source,
                mid,
                "Gate perpetual"
                if self.feed.rows.get(setup.pair, {}).get("perpetual")
                else "Gate spot",
                message + quote,
                status not in ("waiting_for_book", "monitor_only", "paper_opened"),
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

    def stop_wait(self, key, status, age=None):
        record = self.waiting.pop(key, None)
        if not record:
            return
        setup, _ = record
        self.deadlines.pop(key, None)
        self.next_check.pop(key, None)
        if not any(item[0].pair == setup.pair for item in self.waiting.values()):
            self.feed.watching.discard(setup.pair)
        self.save(*key, setup, status, age)

    def tick(self, pair, book, now):
        self.paper.tick(pair, book, now)
        if not book:
            return
        for key, (s, stamp) in list(self.waiting.items()):
            if s.pair != pair:
                continue
            if now >= self.deadlines[key]:
                self.stop_wait(key, "expired")
                continue
            # Quotes invalidate pending ideas immediately. They cannot speed up entry retries.
            if key in self.next_check:
                if not between_exits(s, book):
                    self.stop_wait(key, "crossed_exit", (now - book[2]) * 1000)
                continue
            self.evaluate(key)

    def evaluate(self, key):
        if key not in self.waiting:
            return
        now = time.monotonic()
        if time.time() >= self.deadlines[key]:
            self.stop_wait(key, "expired")
            return
        retry = key in self.next_check
        if retry and now < self.next_check[key]:
            return
        s, stamp = self.waiting[key]
        status, age = self.check(s)
        if status in ("outside_range", "waiting_for_book", "stale_book"):
            if not retry and status != "outside_range":
                return
            self.next_check[key] = now + RECHECK_SECONDS
            if not retry:
                self.save(*key, s, "watching", age)
            else:
                quote = self.feed.book(s.pair)
                detail = (
                    f"Outside range · bid {quote[0]} ask {quote[1]}"
                    if status == "outside_range" and quote
                    else "No fresh quote"
                )
                journal.event(self.db, *key, "30s check", detail)
            return
        status = self.admit(*key, s, status, stamp)
        self.stop_wait(key, status, age)

    async def recheck(self, key):
        started = time.monotonic()
        reconnects = self.feed.reconnects
        try:
            while key in self.waiting:
                # This timer checks cancellation and expiry only. No API or model calls.
                left = min(
                    self.deadlines[key] - time.time(),
                    self.next_check.get(key, started + 5) - time.monotonic(),
                )
                await asyncio.sleep(max(0, min(1, left)))
                if key not in self.waiting:
                    break
                if paused():
                    self.stop_wait(key, "paper_paused")
                elif time.time() >= self.deadlines[key]:
                    self.stop_wait(key, "expired")
                elif reconnects != self.feed.reconnects:
                    self.stop_wait(key, "feed_interrupted")
                elif key in self.next_check:
                    if time.monotonic() >= self.next_check[key]:
                        self.evaluate(key)
                elif time.monotonic() - started >= 5:
                    self.stop_wait(key, "book_timeout")
        except Exception:
            self.stop_wait(key, "watch_failed")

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
        if kind == "edit":
            self.stop_wait((source, m.id), "edited_review")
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
                # Keep the initial parsing observation separate from the routing decision.
                if (
                    kind == "post"
                    and self.db.execute(
                        "SELECT 1 FROM signal_log WHERE source=? AND mid=? AND origin='live'",
                        (source, m.id),
                    ).fetchone()
                    and not self.db.execute(
                        "SELECT 1 FROM samples WHERE source=? AND message=?",
                        (source, m.id),
                    ).fetchone()
                ):
                    reason = None
                    if not self.learning.authorized(source, m.id, m.date.timestamp()):
                        reason = "monitor_only"
                    elif paused():
                        reason = "paper_paused"
                    elif not -1 <= wall - m.date.timestamp() <= 120:
                        reason = "stale_signal"
                    elif not caption(m):
                        reason = "ineligible_caption"
                    if reason:
                        journal.event(self.db, source, m.id, "Routing", reason)
                        return reason, None, reason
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
            self.feed.select(s.pair)
            status = self.feed.status(s.pair)
            if status != "listed":
                self.save(source, m.id, s, status, None)
                return "instrument_blocked", s.pair, status
            if not self.learning.authorized(source, m.id, m.date.timestamp()):
                self.save(source, m.id, s, "monitor_only", None)
                return "monitor_only", s.pair, "monitor_only"
            if paused() or not -1 <= wall - m.date.timestamp() <= 120:
                self.save(
                    source,
                    m.id,
                    s,
                    "paper_paused" if paused() else "stale_signal",
                    None,
                )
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
        key = source, m.id
        if status == "waiting_for_book" or (
            self.learning and status == "outside_range"
        ):
            start = m.fwd_from.date.timestamp() if m.fwd_from else m.date.timestamp()
            if start + 300 <= wall:
                status = "expired"
            elif s.pair not in self.feed.wanted:
                status = "feed_capacity"
            else:
                self.waiting[key] = (s, m.date.timestamp())
                self.deadlines[key] = start + 300
                self.feed.watching.add(s.pair)
                if status == "outside_range":
                    self.next_check[key] = time.monotonic() + RECHECK_SECONDS
                    status = "watching"
                asyncio.create_task(self.recheck(key))
        self.save(source, m.id, s, status, age)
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
                if self.learning:
                    dashboard.archive(self.db, cut)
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
