"""Interpretations are untrusted. Only a complete independent match can advance."""

import json
import re
import secrets
import time
from decimal import Decimal

from review import filtered
from signals import NUM
from templates import eligible, recognize

KINDS = {"analysis", "conditional", "update", "exit", "incomplete", "other", "trade"}


def distinct(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate key")
    return dict(pairs)


def verify(m, answer):
    if not isinstance(answer, str) or len(answer) > 2000:
        return "invalid"
    try:
        data = json.loads(answer, object_pairs_hook=distinct)
    except (ValueError, RecursionError):
        return "invalid"
    if type(data) is not dict or type(data.get("v")) is not int or data["v"] != 1:
        return "invalid"
    kind = data.get("kind")
    if type(kind) is not str or kind not in KINDS:
        return "invalid"
    if kind != "trade":
        return kind if set(data) == {"v", "kind"} else "invalid"
    if set(data) != {"v", "kind", "base", "side", "entry", "stop", "targets"}:
        return "invalid"
    e, t = data["entry"], data["targets"]
    if not (
        type(e) is list and 1 <= len(e) <= 2 and type(t) is list and 1 <= len(t) <= 12
    ):
        return "invalid"
    values = e + [data["stop"]] + t
    if any(type(n) is not str or not re.fullmatch(NUM, n) for n in values):
        return "invalid"
    found = recognize(m)
    if not found:
        return "unverified"
    s = found[1]
    if (
        data["base"] != s.pair[:-4]
        or data["side"] != s.side
        or (
            Decimal(e[0]),
            Decimal(e[-1]),
            Decimal(data["stop"]),
            tuple(map(Decimal, t)),
        )
        != (s.low, s.high, s.stop, s.targets)
        or not 1 <= s.leverage <= 3
    ):
        return "mismatch"
    return "verified"


def caption(m):
    if eligible(m) and len(m.raw_text or "") <= 2000:
        body = filtered(m)
        if 0 < len(body) <= 1500 and not re.search(
            r"@|://|www\.|\b[\w-]+\.[a-zA-Z]{2,}\b", body, re.I
        ):
            return body


class Jobs:
    def __init__(self, pipe):
        self.pipe = pipe
        self.pending = {}
        pipe.db.execute(
            "CREATE TABLE IF NOT EXISTS interpretations(source TEXT,mid INTEGER,stamp REAL,status TEXT,ms INTEGER,PRIMARY KEY(source,mid))"
        )

    def expire(self, source=None, mid=None):
        for key, (src, m, start, _) in list(self.pending.items()):
            if time.time() - start > 90 or (
                src == source and (mid is None or mid == m.id)
            ):
                self.pending.pop(key)
                self.log(
                    src,
                    m,
                    start,
                    "expired" if time.time() - start > 90 else "withdrawn",
                )

    def log(self, source, m, start, status):
        self.pipe.db.execute(
            "INSERT OR REPLACE INTO interpretations VALUES(?,?,?,?,?)",
            (source, m.id, start, status, round(1000 * (time.time() - start))),
        )

    def add(self, source, m, start):
        self.expire()
        if len(self.pending) >= 12 or not caption(m):
            self.log(source, m, start, "skipped")
            return False
        self.pending[secrets.token_hex(16)] = (source, m, start, False)
        return True

    def claim(self, sources):
        self.expire()
        for key, (src, m, start, sent) in self.pending.items():
            if sent:
                continue
            row = self.pipe.db.execute(
                "SELECT code FROM tracked WHERE source=? AND active=1 AND since<=?",
                (src, m.date.timestamp()),
            ).fetchone()
            if row and (sources == "all" or "c" + str(row[0]) in sources.split(",")):
                self.pending[key] = (src, m, start, True)
                return dict(key=key, signal=caption(m))
        return {}

    def finish(self, key, answer):
        self.expire()
        if key not in self.pending or not self.pending[key][-1]:
            return {}
        src, m, start, _ = self.pending.pop(key)
        status = verify(m, answer)
        self.log(src, m, start, status)
        if (
            status == "verified"
            and self.pipe.db.execute(
                "SELECT 1 FROM tracked WHERE source=? AND active=1 AND since<=?",
                (src, m.date.timestamp()),
            ).fetchone()
        ):
            s = recognize(m)[1]
            if self.pipe.learning.authorized(src, m.id, m.date.timestamp()):
                self.pipe.advance(src, m, s, time.time(), "candidate")
        return {"status": status}
