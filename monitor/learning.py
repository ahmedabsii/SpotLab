"""Shadow-only induction from typed fields. History cannot call the entry pipeline."""

import asyncio
import re
import time
import unicodedata

from templates import eligible, recognize

WINDOW = 200


def missed(m):
    text = m.raw_text or ""
    if m.fwd_from:
        return "forward"
    if m.reply_to:
        return "reply"
    if getattr(m, "edit_date", None):
        return "previously_edited"
    if not eligible(m):
        return "formatting"
    if not text.strip():
        return "no_text"
    if re.search(
        r"\b(?:HIT|REACHED|CLOSED|FILLED|ACHIEVED|UPDATE|CANCELLED)\b", text, re.I
    ):
        return "update"
    if re.search(r"\bANALYSIS\b", text, re.I):
        return "analysis"
    if re.search(r"\b(?:FUTURES?|PERPETUALS?|PERP)\b", text, re.I):
        return "wrong_market"
    if re.search(r"\b(?:SL|STOP LOSS) *: *(?:ABOVE|BELOW|UNDER|OVER)\b", text, re.I):
        return "relative_stop"
    if re.search(r"\b(?:ENTRY|STOP LOSS|SL|TARGETS?)\b", text, re.I):
        return "unmatched_ticket"
    return "other"


def masked_shape(m):
    # Only diagnostic field names, placeholders and punctuation, never the underlying caption.
    allowed = set(
        "SIGNAL ID COIN SYMBOL LONG SHORT USDT SWING TYPE ENTRY ENTRY ZONE RANGE PRICE TARGET TARGETS STOP LOSS DIRECTION TP SL LEVERAGE MARKET SCALP TRADE TAKE PROFIT BUY SELL AT ANALYSIS HIT UPDATE X BELOW ABOVE UNDER OVER AROUND APPROX NEAR AT ON CROSS ISOLATED SPOT FUTURES MID TERM SHORT LONG HIGH RISK EXCHANGE BINANCE BYBIT LEVERAGED DCA OPEN CLOSE CLOSING WEEKLY DAILY ABOVE BELOW IF AFTER BREAKOUT WAIT MARKET CURRENT CMP HOLD X TARGETS MOON MORE OR AND TYPE SCALPING SCALP".split()
    )
    text = unicodedata.normalize("NFKC", (m.raw_text or "")[:1200]).upper()

    def mask(match):
        token = match[0]
        if token in allowed:
            return token
        if token.isnumeric():
            return "N"
        if (
            len(token) == 1
            and unicodedata.category(token) in ("So", "Po", "Sm", "Sk", "Mn")
            and not token.isascii()
        ):
            return f"<U+{ord(token):X}>"
        if token.isalpha():
            return "?"
        return token if token in "\n :#$/|%()-.=–—+" else "_"

    return re.sub(r"[^\W\d_]+|\d+|.", mask, text, flags=re.S)[:400]


class Learning:
    def __init__(self, pipe):
        self.db = pipe.db
        self.pipe = pipe
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS scans(source TEXT PRIMARY KEY,state TEXT,retry REAL DEFAULT 0,notified INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS layouts(id INTEGER PRIMARY KEY AUTOINCREMENT,source TEXT,pattern TEXT,ai TEXT DEFAULT 'waiting',mode TEXT DEFAULT 'shadow',retry REAL DEFAULT 0,notified INTEGER DEFAULT 0,enabled REAL DEFAULT 0,UNIQUE(source,pattern));
        CREATE TABLE IF NOT EXISTS observations(source TEXT,mid INTEGER,origin TEXT,status TEXT,fid INTEGER,detail TEXT,PRIMARY KEY(source,mid));
        CREATE INDEX IF NOT EXISTS by_layout ON observations(fid,status);
        UPDATE scans SET state='queued' WHERE state='scanning';
        """)
        self.generations = {}

    def queue(self, source):
        self.db.execute(
            "INSERT OR IGNORE INTO scans(source,state) VALUES(?,'queued')", (source,)
        )

    def reset(self, source, active):
        self.generations[source] = self.generations.get(source, 0) + 1
        # Delete the scan last so an interrupted reset cannot revive a rule.
        for table in ("layouts", "observations", "scans"):
            self.db.execute(f"DELETE FROM {table} WHERE source=?", (source,))
        if active:
            self.queue(source)

    def counts(self, fid):
        return self.db.execute(
            """SELECT count(DISTINCT detail),count(DISTINCT CASE WHEN origin='live' THEN detail END)
            FROM observations WHERE fid=? AND status='listed'""",
            (fid,),
        ).fetchone()

    def ready(self, fid):
        n, live = self.counts(fid)
        return n >= 3 and live >= 1

    def authorized(self, source, mid, stamp):
        row = self.db.execute(
            """SELECT l.id,l.enabled FROM observations o JOIN layouts l ON o.fid=l.id AND o.source=l.source
           JOIN scans s ON s.source=l.source WHERE o.source=? AND o.mid=? AND o.origin='live' AND o.status='listed'
           AND l.mode='approved' AND l.ai='pass' AND s.state='complete'""",
            (source, mid),
        ).fetchone()
        return bool(row and stamp >= row[1] and self.ready(row[0]))

    def observe(self, source, m, origin):
        key = (source, m.id)
        if origin == "edit":
            self.db.execute(
                "UPDATE observations SET status='edited' WHERE source=? AND mid=?", key
            )
            self.db.execute(
                "INSERT OR IGNORE INTO observations VALUES(?,?,'edit','edited',NULL,NULL)",
                key,
            )
            return None
        if self.db.execute(
            "SELECT 1 FROM observations WHERE source=? AND mid=?", key
        ).fetchone():
            return None
        found = recognize(m)
        fid = detail = None
        if found:
            pattern, s = found
            previous = self.db.execute(
                "SELECT id FROM layouts WHERE source=? AND pattern=?", (source, pattern)
            ).fetchone()
            fid = (
                previous[0]
                if previous
                else self.db.execute(
                    "INSERT INTO layouts(source,pattern) VALUES(?,?)", (source, pattern)
                ).lastrowid
            )
            status = self.pipe.feed.status(s.pair)
            detail = f"{s.pair} {s.side} · entry {s.low}–{s.high} · SL {s.stop} · TP {' / '.join(map(str, s.targets))} · cap {s.leverage}x"
            if origin == "live" and not -1 <= time.time() - m.date.timestamp() <= 300:
                status = "stale"
        else:
            status = missed(m)
            if status == "unmatched_ticket":
                detail = masked_shape(m)
        self.db.execute(
            "INSERT INTO observations VALUES(?,?,?,?,?,?)",
            (*key, origin, status, fid, detail),
        )
        if origin == "live":
            # Only consecutive ticket-like misses count toward suspension.
            recent = self.db.execute(
                """SELECT status FROM observations WHERE source=? AND origin='live'
                AND (fid IS NOT NULL OR status='unmatched_ticket') ORDER BY mid DESC LIMIT 3""",
                (source,),
            ).fetchall()
            if recent == [("unmatched_ticket",)] * 3:
                self.db.execute(
                    "UPDATE layouts SET mode='suspended',notified=0 WHERE source=? AND mode='approved'",
                    (source,),
                )
        return found

    async def scan(self, client, peer, source):
        version = self.generations.get(source, 0)
        self.db.execute("UPDATE scans SET state='scanning' WHERE source=?", (source,))
        try:
            # A StringSession need not have a cached access hash.
            async for dialog in client.iter_dialogs():
                if dialog.id == peer:
                    entity = dialog.entity
                    break
            else:
                raise ValueError("missing dialog")
            async for m in client.iter_messages(entity, limit=WINDOW):
                if self.generations.get(source, 0) != version:
                    return
                self.observe(source, m, "history")
                await asyncio.sleep(0)
            if self.generations.get(source, 0) == version:
                self.db.execute(
                    "UPDATE scans SET state='complete' WHERE source=?", (source,)
                )
        except Exception as exc:
            print("History scan deferred", type(exc).__name__, flush=True)
            if self.generations.get(source, 0) == version:
                self.db.execute(
                    "UPDATE scans SET state='retry',retry=? WHERE source=?",
                    (time.time() + max(600, getattr(exc, "seconds", 0)), source),
                )

    async def run(self, registry):
        while True:
            for peer, (source, _) in list(registry.active.items()):
                if peer not in registry.active:
                    continue
                self.queue(source)
                if (
                    self.pipe.feed.rows
                    and time.monotonic() - self.pipe.feed.updated < 900
                    and self.db.execute(
                        "SELECT 1 FROM scans WHERE source=? AND state IN ('queued','retry') AND retry<=?",
                        (source, time.time()),
                    ).fetchone()
                ):
                    await self.scan(registry.client, peer, source)
                    await asyncio.sleep(2)
            await asyncio.sleep(5)

    def report(self, code, source):
        state = self.db.execute(
            "SELECT state FROM scans WHERE source=?", (source,)
        ).fetchone()
        lines = [
            f"C{code} · {state[0] if state else 'queued'} · up to {WINDOW} recent posts"
        ]
        for origin in ("history", "live"):
            counts = dict(
                self.db.execute(
                    "SELECT status,count(*) FROM observations WHERE source=? AND origin=? GROUP BY status",
                    (source, origin),
                )
            )
            lines.append(
                f"{origin} {sum(counts.values())} · "
                + ", ".join(f"{k} {v}" for k, v in counts.items())
            )
        verified = self.db.execute(
            "SELECT status,count(*),round(avg(ms)) FROM interpretations WHERE source=? AND stamp>=? GROUP BY status ORDER BY status",
            (source, time.time() - 86400),
        ).fetchall()
        if verified:
            lines.append("Signal checks · 24h · count and mean time including queue")
            lines.extend(f"{status} {n} · {int(ms)} ms" for status, n, ms in verified)
        rows = self.db.execute(
            "SELECT id,mode,ai FROM layouts WHERE source=? ORDER BY id", (source,)
        ).fetchall()
        for fid, mode, ai in rows:
            n, live = self.counts(fid)
            state = (
                "ready"
                if self.ready(fid) and ai == "pass" and mode == "shadow"
                else mode
            )
            lines.append(
                f"F{fid} · {state} · Hermes {ai} · {n} distinct eligible, {live} live"
            )
        if not rows:
            lines.append("No complete supported ticket yet. Automatic entries blocked.")
        lines.append(
            "Needs 3 distinct eligible examples including 1 live, Hermes pass and your approval. Counts measure coverage, not accuracy. /examples C"
            + str(code)
            + " F<number>"
        )
        return "\n".join(lines)[:3400]

    def examples(self, code, source, fid):
        row = self.db.execute(
            "SELECT pattern FROM layouts WHERE source=? AND id=?", (source, fid)
        ).fetchone()
        if not row:
            return "Unknown format. Use /validate C" + str(code)
        lines = [f"C{code} F{fid} · normalized layout", row[0]]
        for mid, origin, status, detail in self.db.execute(
            "SELECT mid,origin,status,detail FROM observations WHERE source=? AND fid=? ORDER BY mid DESC LIMIT 5",
            (source, fid),
        ):
            lines.append(f"#{mid} {origin} {status} · {detail}")
        return "\n".join(lines)[:3400]

    def work(self):
        for source, code, state, notified in self.db.execute(
            "SELECT s.source,t.code,s.state,s.notified FROM scans s JOIN tracked t USING(source) WHERE t.active=1 AND state='complete' ORDER BY t.code"
        ):
            if not notified:
                self.db.execute("UPDATE scans SET notified=1 WHERE source=?", (source,))
                return dict(notice=self.report(code, source))
            for fid, pattern, ai, mode, retry, sent in self.db.execute(
                "SELECT id,pattern,ai,mode,retry,notified FROM layouts WHERE source=? ORDER BY id",
                (source,),
            ):
                n, live = self.counts(fid)
                if n >= 3 and ai == "waiting" and retry < time.time():
                    self.db.execute(
                        "UPDATE layouts SET retry=? WHERE id=?",
                        (time.time() + 900, fid),
                    )
                    return dict(fid=fid, layout=pattern)
                if not sent and (
                    mode == "suspended"
                    or (mode == "shadow" and ai == "pass" and n >= 3 and live)
                ):
                    self.db.execute("UPDATE layouts SET notified=1 WHERE id=?", (fid,))
                    prefix = (
                        "Suspended after format changes."
                        if mode == "suspended"
                        else f"Review the original posts before /approve C{code} F{fid}."
                    )
                    return dict(notice=prefix + "\n" + self.examples(code, source, fid))
        return {}

    def command(self, op, arg, apply=False):
        match = re.fullmatch(r"C([1-9][0-9]{0,8})(?: +F([1-9][0-9]{0,9}))?", arg, re.I)
        if not match:
            return (
                "Use /validate C1, /examples C1 F1, /approve C1 F1, /disable C1 or /relearn C1.",
                False,
            )
        code = int(match[1])
        fid = int(match[2]) if match[2] else None
        row = self.db.execute(
            "SELECT source FROM tracked WHERE code=? AND active=1", (code,)
        ).fetchone()
        if not row:
            return "Unknown active code. See /channels.", False
        source = row[0]
        if op == "validate":
            return self.report(code, source), False
        if op == "examples":
            return self.examples(code, source, fid), False
        if op == "relearn" and not fid:
            if not apply:
                return (
                    f"Revoke all C{code} approvals and rescan up to {WINDOW} posts?",
                    True,
                )
            self.reset(source, True)
            return "Approvals cleared. Automatic scan queued.", False
        if op == "disable":
            if not apply:
                return f"Disable automatic paper entries for C{code}" + (
                    f" F{fid}" if fid else " (all formats)"
                ) + "? Existing exits continue.", True
            changed = self.db.execute(
                "UPDATE layouts SET mode='disabled' WHERE source=? AND (? IS NULL OR id=?)",
                (source, fid, fid),
            ).rowcount
            return f"Disabled {changed} formats. New formats remain in shadow.", False
        if op == "approve" and fid:
            row = self.db.execute(
                "SELECT mode FROM layouts JOIN scans USING(source) WHERE source=? AND id=? AND ai='pass' AND state='complete'",
                (source, fid),
            ).fetchone()
            if not row or not self.ready(fid) or row[0] == "suspended":
                return (
                    "Approval blocked. Check /validate or /relearn for suspended formats.",
                    False,
                )
            if not apply:
                return (
                    f"Enable automatic PAPER entries only for C{code} F{fid}? Future exact matches can open without further confirmation.\n"
                    + self.examples(code, source, fid)[:2700],
                    True,
                )
            self.db.execute(
                "UPDATE layouts SET mode='approved',enabled=? WHERE id=?",
                (int(time.time()) + 1, fid),
            )
            return f"C{code} F{fid} enabled for future paper entries.", False
        return "Specify a channel and format code from /validate.", False
