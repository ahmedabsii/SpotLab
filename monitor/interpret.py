"""Interpretations are untrusted. Only a complete independent match can advance."""

import hashlib
import json
import re
import secrets
import time
from dataclasses import replace
from decimal import Decimal

import journal
import tickets
from instrument import unsafe
from paper import policy
from review import filtered
from signals import LEV_RANGE, NUM, signal_limit
from summary import paused
from templates import eligible, fresh_forward, generic, recognize

KINDS = {"analysis", "conditional", "update", "exit", "incomplete", "other", "trade"}


def distinct(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate key")
    return dict(pairs)


def evidence(body):
    """Independently ground unfamiliar model proposals in labeled fields, for review only."""
    if unsafe(body) or re.search(
        r"(?i)\b(?:HIT|REACHED|CLOSED|FILLED|UPDATE|CANCEL(?:LED)?|RECAP|MOVE +(?:THE +)?(?:SL|STOP)|FUTURES?|PERP(?:ETUAL)?|IGNORE|INSTRUCTIONS?|ANALYSIS|AVOID|NEVER|NOT|WAIT|UNLESS|IF)\b",
        body,
    ):
        return None
    text = body.upper().translate(str.maketrans("–—−×", "---X"))
    targets = []
    base = side = stop = entry = lev = ref = None
    in_list = False
    for raw in text.splitlines():
        line = " ".join(raw.split()).lstrip("📌📊🟢🔴🎯📈💥❌👉🔥⭐✔️🔖➖⚠ ")
        if stop and (
            line == "📣"
            or re.fullmatch(
                r"USE ONLY [0-9]+(?:\.[0-9]+)?% *MARGIN OF YOUR TOTAL PORTFOLIO[❤️😘😇 ]*",
                line,
            )
        ):
            continue
        if not line:
            continue
        if stop and re.fullmatch(r"- *@[A-Z0-9_]+✅?", line):
            continue
        if line == "🔼 TAKE PROFIT TARGETS" and not targets:
            continue
        if in_list:
            numbered = re.fullmatch(rf"([1-9])️?⃣ *({NUM})", line)
            marker = re.fullmatch(rf"(?:🚩|[🥇🥈🥉]) *({NUM})", line)
            if numbered:
                if int(numbered[1]) != len(targets) + 1:
                    return
                targets.append(Decimal(numbered[2]))
                continue
            if marker:
                if line[0] != "🚩" and "🥇🥈🥉".index(line[0]) != len(targets):
                    return
                targets.append(Decimal(marker[1]))
                continue
            if not targets:
                return
            in_list = False
        if m := re.fullmatch(r"([A-Z0-9]{2,16})/USDT +- +(LONG|SHORT) SIGNAL", line):
            if base or side:
                return
            base, side = m.groups()
        elif m := re.fullmatch(
            r"➕?#([A-Z0-9]{2,16})(?: +|_|/)USDT *[|]? *(LONG|SHORT) *[🔼🔽]*", line
        ):
            if base or side:
                return
            base, side = m.groups()
        elif re.fullmatch(r"(?:TAKE PROFIT|🪙 *TARGETS) *:?", line):
            if targets:
                return
            in_list = True
        elif m := re.fullmatch(
            rf"⌛LEVERAGE *: *({LEV_RANGE})X TO ({LEV_RANGE})X", line
        ):
            if lev:
                return
            lev = m[1] + "-" + m[2]
        elif m := re.fullmatch(rf"ENTRY *\(({NUM})\) *\(({NUM})\)", line):
            if entry:
                return
            entry = sorted(map(Decimal, m.groups()))
        elif m := re.fullmatch(r"SIGNAL ID *: *#(B[0-9]+)", line):
            if ref:
                return
            ref = m[1]
        elif m := re.fullmatch(
            rf"(?:COIN|PAIR|SYMBOL) *:? *#?([A-Z0-9]{{2,16}})/?USDT(?: *\(({LEV_RANGE})X\))?",
            line,
        ):
            if base or (lev and m[2]):
                return
            base = m[1]
            lev = m[2] or lev
        elif m := re.fullmatch(
            r"(?:DIRECTION|POSITION|SIDE) *: *(LONG|SHORT)(?: *\| *TYPE *: *(?:SWING|SCALP|INTRADAY))?",
            line,
        ):
            if side:
                return
            side = m[1]
        elif m := re.fullmatch(rf"LEVERAGE *: *(?:CROSS )?({LEV_RANGE})X", line):
            if lev:
                return
            lev = m[1]
        elif m := re.fullmatch(
            rf"(?:ENTRY(?: RANGE| ZONE| PRICE| TARGETS)?|ENTRIES|TAKE ENTRIES) *[:=] *\$?({NUM})\$?(?: *- *\$?({NUM})\$?)?",
            line,
        ):
            if entry:
                return
            entry = sorted(map(Decimal, (m[1], m[2] or m[1])))
        elif m := re.fullmatch(rf"(?:SL|STOP[ -]?LOSS) *[:=] *\$?({NUM})\$?", line):
            if stop is not None:
                return
            stop = Decimal(m[1])
        elif m := re.fullmatch(
            rf"(?:TARGETS|TAKE PROFITS?|TPS) *[:=] *[🎯️ ]*({NUM}(?:(?: *- *|, +){NUM}){{0,11}})\$?",
            line,
        ):
            if targets:
                return
            targets = list(map(Decimal, re.findall(NUM, m[1])))
        elif m := re.fullmatch(
            rf"(?:TARGET|TP) *([1-9][0-9]?) *[:=-] *\$?({NUM})", line
        ):
            if int(m[1]) != len(targets) + 1:
                return
            targets.append(Decimal(m[2]))
        elif (
            ref
            and stop
            and base
            and entry
            and targets
            and side
            and not re.search(
                r"[#$]|/USDT|\b(?:LONG|SHORT|SL|STOP|TARGETS?|ENTRY|ENTRIES|LEVERAGE|TP[0-9]*)\b",
                line,
            )
        ):
            continue
        else:
            return
    if (
        not (base and side and stop and entry and targets and len(targets) <= 12)
        or base.endswith("USDT")
        or base.isdigit()
    ):
        return
    fields = [
        base + "/USDT " + side,
        f"ENTRY: {entry[0]:f} - {entry[1]:f}",
        f"SL: {stop:f}",
    ]
    fields.extend(f"TP{i}: {n:f}" for i, n in enumerate(targets, 1))
    setup = generic(fields)
    if setup:
        return replace(
            setup, reference=ref or "", leverage=signal_limit(lev) if lev else 1
        )


def flexible(m):
    """Rebuild independently labeled facts for a single owner-reviewed ticket."""
    body = m.raw_text or ""
    # A full-line keycap is a list index, never part of a ticker or price.
    body = re.sub(rf"(?m)^([1-9])️?⃣ *({NUM})[ \t]*$", r"\1️⃣ \2", body)
    if not eligible(m) or len(body) > 1500 or unsafe(body):
        return None
    grounded = evidence(body)
    if grounded:
        return grounded
    text = body.upper().translate(str.maketrans("–—−", "---"))
    if not re.search(r"\b[A-Z0-9]{2,15}/USDT\b", text):
        return None
    text = re.sub(
        r"\b(?:GOING +|OPEN +)?(LONG|SHORT) +([#$]?[A-Z0-9]{2,15}/USDT)\b",
        r"\2 \1",
        text,
    )
    text = re.sub(r"\b(LONG|SHORT) +(AT|FROM) +(?=\$?\d)", r"\1 | ENTRY: ", text)
    text = re.sub(
        r",?\s+(?=(?:ENTRY|TP\d*|TAKE PROFIT|TARGETS?|STOP|SL|LEVERAGE)\b)", "|", text
    )
    lines = []
    for line in re.split(r"[|;\n]|,\s+(?=[A-Z])", text):
        line = " ".join(line.split())
        if not line:
            continue
        line = re.sub(
            r"^(ENTRY(?: PRICE| RANGE| ZONE)?|STOP(?: LOSS)?|SL|TP\d*|TARGETS?|TAKE PROFIT|LEVERAGE)(?: +(?:AT|IS|FROM))? *[:=]? +(?=\$?\d)",
            r"\1: ",
            line,
        )
        line = re.sub(r"^STOP *:", "SL:", line)
        lines.append(line)
    setup = generic(lines)
    return setup if setup and len(setup.targets) <= 12 else None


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
    s = found[1] if found else flexible(m)
    if not s:
        return "unverified"
    if (
        data["base"] != s.pair[:-4]
        or data["side"] != s.side
        or (
            min(map(Decimal, e)),
            max(map(Decimal, e)),
            Decimal(data["stop"]),
            tuple(map(Decimal, t)),
        )
        != (s.low, s.high, s.stop, s.targets)
        or not 1 <= s.leverage <= 10
    ):
        return "mismatch"
    return "verified" if found else "review"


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
        self.reviews = {}
        pipe.db.execute(
            "CREATE TABLE IF NOT EXISTS interpretations(source TEXT,mid INTEGER,stamp REAL,status TEXT,ms INTEGER,PRIMARY KEY(source,mid))"
        )

    def expire(self, source=None, mid=None):
        for key, (src, m, start, s) in list(self.reviews.items()):
            if time.time() - start > 90 or (
                source == src and (mid is None or m.id == mid)
            ):
                self.reviews.pop(key)
                journal.event(
                    self.pipe.db,
                    src,
                    m.id,
                    "Owner review",
                    "Expired or withdrawn · no entry",
                )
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
        journal.event(
            self.pipe.db,
            source,
            m.id,
            "Verification",
            status,
            status not in ("verified", "review", "withdrawn"),
        )
        self.pipe.db.execute(
            "INSERT OR REPLACE INTO interpretations VALUES(?,?,?,?,?)",
            (source, m.id, start, status, round(1000 * (time.time() - start))),
        )

    def add(self, source, m, start):
        self.expire()
        if (
            len(self.pending) >= 12
            or not caption(m)
            or any(
                src == source and old.id == m.id
                for src, old, _, _ in self.pending.values()
            )
        ):
            self.log(source, m, start, "skipped")
            return False
        self.pipe.db.execute(
            "INSERT OR IGNORE INTO signal_log VALUES(?,?,'live','interpretation requested',NULL)",
            (source, m.id),
        )
        journal.event(self.pipe.db, source, m.id, "Hermes", "Queued")
        self.pending[secrets.token_hex(16)] = (source, m, start, False)
        return True

    def reserve(self, m):
        # A forwarded copy and its original share a timestamp and usually a channel post ID.
        # Hash the filtered caption as a fallback for hidden origins. Never persist the text.
        header = m.fwd_from
        peer = (
            getattr(header, "from_id", None) if header else getattr(m, "peer_id", None)
        )
        mid = getattr(header, "channel_post", None) if header else m.id
        stamp = int((header.date if header else m.date).timestamp())
        keys = []
        if getattr(peer, "channel_id", None) and mid:
            keys.append(f"origin:{peer.channel_id}:{mid}")
        body = " ".join(caption(m).split())
        keys.append(f"caption:{stamp}:{hashlib.sha256(body.encode()).hexdigest()}")
        db = self.pipe.db
        if any(
            db.execute(
                "SELECT 1 FROM refs WHERE source='relay' AND ref=?", (k,)
            ).fetchone()
            for k in keys
        ):
            return False
        db.executemany(
            "INSERT INTO refs VALUES('relay',?,?)", [(k, time.time()) for k in keys]
        )
        return True

    def blocked(self, reason):
        if reason not in ("daily_limit", "reviews_off", "captions_off", "paused"):
            return {}
        for key, (src, m, start, sent) in list(self.pending.items()):
            if not sent:
                self.pending.pop(key)
                self.log(src, m, start, reason)
        return {}

    def claim(self, sources):
        self.expire()
        for key, (src, m, start, sent) in list(self.pending.items()):
            if sent:
                continue
            row = self.pipe.db.execute(
                "SELECT code FROM tracked WHERE source=? AND active=1 AND since<=?",
                (src, m.date.timestamp()),
            ).fetchone()
            if row and sources != "all" and "c" + str(row[0]) not in sources.split(","):
                continue
            if row:
                fresh = fresh_forward(m, time.time())
                if not fresh or not self.reserve(m):
                    self.pending.pop(key)
                    self.log(
                        src,
                        m,
                        start,
                        "stale_forward" if not fresh else "duplicate_origin",
                    )
                    continue
                journal.event(
                    self.pipe.db, src, m.id, "Hermes", "Claimed by controller"
                )
                self.pending[key] = (src, m, start, True)
                return dict(key=key, signal=caption(m))
        return {}

    def finish(self, key, answer):
        self.expire()
        if key not in self.pending or not self.pending[key][-1]:
            return {}
        src, m, start, _ = self.pending.pop(key)
        status = verify(m, answer)
        kind = "invalid or unavailable"
        if status != "invalid":
            kind = json.loads(answer)["kind"]
        journal.event(self.pipe.db, src, m.id, "Hermes", kind)
        if status in ("unverified", "mismatch", "incomplete"):
            why = tickets.extract(m.raw_text or "")[0]
            if re.search(
                r"(?i)\b(?:SL|STOP[ -]?LOSS) *: *(?:ABOVE|BELOW|OVER|UNDER)\b",
                m.raw_text or "",
            ):
                why = "Publisher gave a relative stop without an exact exit price"
            if why and why != "ticket":
                journal.event(
                    self.pipe.db, src, m.id, "Field check", tickets.display(why)
                )

        cfg = policy(self.pipe.db)
        selected = int(cfg["mode"][-1])
        known = recognize(m) if status == "verified" else None
        if known and (m.fwd_from or len(known[1].targets) < selected):
            status = "review"
        self.log(src, m, start, status)
        if (
            status == "review"
            and not paused()
            and self.pipe.learning.authorized(src, m.id, m.date.timestamp())
        ):
            s = known[1] if known else flexible(m)
            target = min(selected, len(s.targets))
            note = (
                "Check the wording and sizing. Publisher allocation is not applied. "
                if not known
                else ""
            )
            if m.fwd_from:
                note = "Forwarded signal · check the original before approving. " + note
            if target != selected:
                note += f"TP{selected} missing. Use TP{target} for this trade only? "
                s = replace(s, target_override=target)
            ceiling = min(s.leverage, int(cfg["leverage"][:-1]))
            self.pipe.db.execute(
                "UPDATE signal_log SET detail=COALESCE(detail,?) WHERE source=? AND mid=?",
                (tickets.description(s), src, m.id),
            )
            if self.pipe.feed.status(s.pair) != "listed":
                self.pipe.save(src, m.id, s, "instrument_blocked", None)
                return {"status": "instrument_blocked"}
            code = self.pipe.db.execute(
                "SELECT code FROM tracked WHERE source=?", (src,)
            ).fetchone()[0]
            token = secrets.token_hex(16)
            journal.event(
                self.pipe.db,
                src,
                m.id,
                "Owner review",
                note + f"TP{target} · confirmation required",
            )
            self.reviews[token] = (src, m, start, s)
            self.pipe.feed.want(s.pair)
            return dict(
                status="review",
                review=token,
                preview=f"C{code} · post {m.id} · Confirm PAPER only · {note}\n{s.pair} {s.side} · {s.low}–{s.high} · stop {s.stop} · targets {' / '.join(map(str, s.targets))} · max {ceiling}x\nFull exit at TP{target} · stepped stop {cfg['protection']} · risk sizing at fill. Check the original.\nFiltered caption\n{caption(m)}",
            )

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

    def confirm(self, key):
        self.expire()
        record = self.reviews.pop(key, None)
        if record:
            src, m, start, s = record
            found = recognize(m)
            if (
                not paused()
                and self.pipe.learning.authorized(src, m.id, m.date.timestamp())
                and (found[1] if found else flexible(m))
                == replace(s, target_override=0)
            ):
                journal.event(self.pipe.db, src, m.id, "Owner review", "Confirmed")
                label, _, status = self.pipe.advance(
                    src, m, s, time.time(), "candidate"
                )
                return {"message": f"Paper signal · {status or label}. See /checks."}
        return {"message": "Signal expired or withdrawn. No entry."}
