"""Live message deduplication and channel-wide paper consent."""

import re
import time

import tickets
from templates import eligible, fresh_forward, recognize

WINDOW = 200


def missed(m):
    text = m.raw_text or ""
    if m.fwd_from and not fresh_forward(m):
        return "forward_stale_or_undated"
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


class Learning:
    def __init__(self, pipe):
        self.db = pipe.db
        self.pipe = pipe
        tickets.initialize(self.db)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS observations(source TEXT,mid INTEGER,origin TEXT,status TEXT,fid INTEGER,detail TEXT,PRIMARY KEY(source,mid))"
        )
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS consent(source TEXT PRIMARY KEY,enabled INTEGER NOT NULL)"
        )

    def reset(self, source, enable):
        self.db.execute("DELETE FROM consent WHERE source=?", (source,))
        if enable:
            self.db.execute(
                "INSERT INTO consent VALUES(?,?)", (source, int(time.time()) + 1)
            )
        self.pipe.jobs.expire(source)
        for key in list(self.pipe.waiting):
            if key[0] == source:
                self.pipe.waiting.pop(key)
                self.db.execute(
                    "UPDATE checks SET status='channel_disabled' WHERE source=? AND message=?",
                    key,
                )

    def authorized(self, source, mid, stamp):
        if not self.db.execute(
            "SELECT 1 FROM consent WHERE source=?", (source,)
        ).fetchone():
            return False
        return bool(
            self.db.execute(
                """SELECT 1 FROM consent c JOIN tracked t USING(source)
            JOIN observations o USING(source) WHERE c.source=? AND t.active=1 AND o.mid=?
            AND o.origin='live' AND o.status!='edited' AND ? >= max(c.enabled,t.since)""",
                (source, mid, stamp),
            ).fetchone()
        )

    def observe(self, source, m, origin):
        if origin == "edit":
            tickets.record(self.db, source, m, origin, None, self.pipe.feed)
            self.db.execute(
                """INSERT INTO observations VALUES(?,?,'edit','edited',NULL,NULL)
             ON CONFLICT(source,mid) DO UPDATE SET status='edited'""",
                (source, m.id),
            )
            return None
        if origin != "live":
            raise ValueError()
        found = recognize(m)
        tickets.record(self.db, source, m, origin, found, self.pipe.feed)
        status = self.pipe.feed.status(found[1].pair) if found else missed(m)
        if m.fwd_from and found:
            status = "forwarded_" + status
        if not self.db.execute(
            "INSERT OR IGNORE INTO observations VALUES(?,?,'live',?,NULL,NULL)",
            (source, m.id, status),
        ).rowcount:
            return None
        return found

    def report(self, code, source):
        auto = self.db.execute(
            "SELECT 1 FROM consent WHERE source=?", (source,)
        ).fetchone()
        lines = [
            f"C{code} · "
            + (
                "Paper automation enabled"
                if auto
                else f"Monitoring only · /approve C{code}"
            )
        ]
        counts = dict(
            self.db.execute(
                "SELECT status,count(*) FROM observations WHERE source=? AND origin='live' GROUP BY status",
                (source,),
            )
        )
        lines.append(
            f"Live observations {sum(counts.values())} · "
            + ", ".join(f"{k} {v}" for k, v in counts.items())
        )
        for status, n, ms in self.db.execute(
            "SELECT status,count(*),round(avg(ms)) FROM interpretations WHERE source=? AND stamp>=? GROUP BY status ORDER BY status",
            (source, time.time() - 86400),
        ):
            lines.append(f"24h · {status} {n} · mean {int(ms)} ms including queue")
        lines.append(
            f"/backtest C{code} for optional history · /disable C{code} to stop automatic entries"
        )
        return "\n".join(lines)

    def command(self, op, arg, apply=False):
        match = re.fullmatch(r"C([1-9][0-9]{0,8})", arg, re.I)
        if not match:
            return f"Use /{op} C1 with one channel code.", False
        code = int(match[1])
        row = self.db.execute(
            "SELECT source,title FROM tracked WHERE code=? AND active=1", (code,)
        ).fetchone()
        if not row:
            return "Unknown active channel. See /channels.", False
        source, title = row
        if op == "validate":
            return self.report(code, source), False
        if op not in ("approve", "disable"):
            raise ValueError()
        enable = op == "approve"
        if not apply:
            return (
                f"C{code} · {title}\n"
                + (
                    "Enable automatic paper entries for future verified signals from this channel? Forwarded entries require separate confirmation. No history scan. Filtered captions and AI settings apply."
                    if enable
                    else "Disable automatic entries and withdraw pending signals? Monitoring and existing positions continue."
                )
            ), True
        self.reset(source, enable)
        return f"C{code} · Paper automation " + (
            "enabled." if enable else "disabled."
        ), False
