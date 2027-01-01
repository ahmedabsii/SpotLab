"""Separate evidence of a published ticket from the authority to open a position."""

import re
import unicodedata
from decimal import Decimal as D

import dashboard
import journal
from signals import LEV_RANGE, NUM, Setup, signal_limit


def intent(body):
    text = body[:2000].upper()
    if not re.search(
        r"#[A-Z0-9]+(?:/|_| +/?)USDT\b|\b[A-Z0-9]{2,15}/USDT\b|#[A-Z0-9]+\b", text
    ):
        return False
    return bool(
        re.search(r"\b(?:LONG|SHORT)\b", text)
        and re.search(r"\b(?:SL|STOP[ -]?LOSS)\b", text)
        and re.search(r"\b(?:TARGETS?|TP\d*|TAKE PROFIT)\b", text)
    )


def extract(body):
    """Return a normalized, validated setup or a specific reason to abstain.
    This layer does not grant entry permission, even for a perfect match.
    """
    if not intent(body):
        return None, None
    if len(body) > 2000:
        return "oversize", None
    if any(
        unicodedata.category(c) == "Cf"
        or (not c.isascii() and (c.isalpha() or c.isnumeric()))
        for c in body
    ):
        return "unsafe text", None
    sides = set(re.findall(r"\b(?:LONG|SHORT)\b", body.upper()))
    if len(sides) != 1:
        return "conflicting directions", None
    # Strip only known field-leading decorations. Never merge adjacent digits or tickers.
    lines = []
    body = re.sub(
        r"(?i)\n[ \t]*📌 *premium *👉(?: *(?:https?://[^\s]+|@[A-Za-z0-9_]+))?[ ✅️]*\s*\Z",
        "",
        body,
    )
    for line in body.splitlines():
        line = " ".join(line.split())
        if not line:
            continue
        line = re.sub(r"^[📊💥✔️📈🔖📍🟢🔴👉🌐🎯❌➕🔥⭐]+ *", "", line)
        line = re.sub(r"(?i)^(TARGETS *:) *🎯️? *", r"\1 ", line)
        if not line.isascii() and any(not c.isascii() and c not in "’×" for c in line):
            return "unsupported notation", None
        lines.append(line.upper())
    if not 5 <= len(lines) <= 18:
        return "unsupported layout", None
    header = re.fullmatch(r"LET['’]S (LONG|SHORT) #([A-Z0-9]{1,16})/USDT", lines[0])
    coin = re.fullmatch(r"COIN *: *#([A-Z0-9]{1,16})/USDT", lines[0])
    position = re.fullmatch(r"COIN *:? *#([A-Z0-9]{2,16})/USDT", lines[0])
    direction = re.fullmatch(r"POSITION *: *(LONG|SHORT)", lines[1])
    if position and direction and len(lines) == 6:
        side, base = direction[1], position[1]
        leverage, entry = lines[2:4]
        prefix = "(?:ENTRIES|ENTRY)"
        # A space after each comma distinguishes target separators from digit grouping.
        packed = re.fullmatch(rf"TARGETS *: *({NUM}(?: *, +{NUM}){{0,11}})", lines[4])
        if not packed:
            return "ambiguous targets", None
        targets = [f"{i}) {n.strip()}" for i, n in enumerate(packed[1].split(","), 1)]
        label = r"([1-9][0-9]?)\) *"
    elif header and lines[3] in ("PROFIT TARGET:", "PROFIT TARGET :"):
        side, base = header.groups()
        leverage, entry = lines[1:3]
        targets = lines[4:-1]
        prefix = "TAKE ENTRIES"
        label = r"([1-9][0-9]?)\) *"
    elif coin and lines[1] in ("LONG", "SHORT"):
        side, base = lines[1], coin[1]
        entry, leverage = lines[2:4]
        targets = lines[4:-1]
        prefix = "ENTRY"
        label = r"TARGET ([1-9][0-9]?) *: *"
    else:
        return "unsupported layout", None
    if base.endswith("USDT") or not base.strip("0123456789"):
        return "ambiguous ticker", None
    lev = re.fullmatch(rf"LEVERAGE *: *(?:CROSS )?({LEV_RANGE})[X×]", leverage)
    prices = re.fullmatch(rf"{prefix} *: *({NUM})(?: *- *({NUM}))?", entry)
    sl = re.fullmatch(rf"STOP[ -]?LOSS *: *({NUM})", lines[-1])
    if not lev or not prices or not sl or not 1 <= len(targets) <= 12:
        return "unsupported fields", None
    levels = []
    for i, line in enumerate(targets, 1):
        match = re.fullmatch(label + rf"({NUM})", line)
        if not match or int(match[1]) != i:
            return "target numbering", None
        levels.append(D(match[2]))
    lo, hi = sorted([D(prices[1]), D(prices[2] or prices[1])])
    stop = D(sl[1])
    path = [stop, lo, hi, *levels] if side == "LONG" else [stop, hi, lo, *levels]
    if min(path) <= 0 or any(
        (a >= b if side == "LONG" else a <= b)
        for j, (a, b) in enumerate(zip(path, path[1:]))
        if j != 1
    ):
        return "invalid levels", None
    s = Setup(
        base + "USDT", side, lo, hi, stop, tuple(levels), leverage=signal_limit(lev[1])
    )
    if len(base) < 2:
        return "unsupported ticker", s
    return "ticket", s


def description(s):
    return f"{s.pair} {s.side} · entry {s.low}–{s.high} · SL {s.stop} · TP {' / '.join(map(str, s.targets))} · signal limit {s.leverage}x before owner cap"


def initialize(db):
    journal.initialize(db)
    db.execute("""CREATE TABLE IF NOT EXISTS signal_log(
       source TEXT, mid INTEGER, origin TEXT, verdict TEXT, detail TEXT,
       PRIMARY KEY(source,mid))""")


def record(db, source, m, origin, found, feed):
    """Read-only evidence for the owner. This table never grants admission."""
    if (
        origin == "edit"
        and db.execute(
            "SELECT 1 FROM signal_log WHERE source=? AND mid=?", (source, m.id)
        ).fetchone()
    ):
        journal.event(db, source, m.id, "Telegram", "Post edited · no repeat entry")
        return
    reason, s = extract(m.raw_text or "")
    if found:
        s = found[1]
        reason = "ticket"
    if not reason:
        return
    if reason == "ticket":
        reason = feed.status(s.pair)
    if origin == "edit" or getattr(m, "edit_date", None):
        reason = "edited · " + reason
    elif m.fwd_from:
        reason = "forwarded · " + reason
    elif m.reply_to:
        reason = "reply · " + reason
    elif not found and reason == "listed":
        reason = "format blocked"
    inserted = db.execute(
        "INSERT OR IGNORE INTO signal_log VALUES(?,?,?,?,?)",
        (source, m.id, origin, reason, description(s) if s else None),
    )
    if inserted.rowcount:
        journal.event(db, source, m.id, "Gate catalog" if s else "Local parser", reason)


def display(value):
    return {
        "unsupported fields": "Could not verify all order fields",
        "unsupported notation": "Could not verify field boundaries",
        "invalid levels": "Stop, entry and target prices are inconsistent",
        "conflicting directions": "Conflicting long and short instructions",
        "unverified": "Hermes proposed a trade but Python could not verify all fields",
        "incomplete": "Hermes found missing or ambiguous instructions",
        "review": "Owner confirmation required",
        "unsupported ticker": "Ticker outside supported length",
        "ineligible_caption": "Edited, quoted or ineligible caption",
        "unsupported layout": "Unrecognized field layout",
        "monitor_only": "Monitoring only · Hermes skipped",
        "listed": "Pair listed",
        "interpretation requested": "Sent for review",
    }.get(value, dashboard.LABELS.get(value, (value or "").replace("_", " ")))


def page(db, arg):
    history = arg.startswith("history ")
    meta = {"history": history}
    return dict(message=report(db, arg.removeprefix("history "), meta), **meta)


def report(db, arg, meta=None):
    match = re.fullmatch(r"C([1-9][0-9]{0,8})(?: +([1-9][0-9]{0,5}))?", arg, re.I)
    if not match:
        return "Use /signals C1 or /signals C1 2."
    code, page = int(match[1]), int(match[2] or 1)
    row = db.execute(
        "SELECT source FROM tracked WHERE code=? AND active=1", (code,)
    ).fetchone()
    if not row:
        return "Unknown active channel. See /channels."
    source = row[0]
    scope = "all" if meta is None else ("history" if meta.get("history") else "live")

    total, structured, forwarded = db.execute(
        "SELECT count(*),count(detail),count(CASE WHEN verdict LIKE 'forwarded%' THEN 1 END) FROM signal_log WHERE source=? AND (?='all' OR origin=?)",
        (source, scope, scope),
    ).fetchone()
    if not total:
        if meta is not None:
            meta.update(code=code, page=1, pages=1)
        return f"C{code} · No {scope} signals recorded."
    lines = [
        f"C{code} · {scope.capitalize()} · {total} posts · {structured} structured · {forwarded} forwarded · page {page}/{(total + 4) // 5}",
        "History only · no trades"
        if scope == "history"
        else "Tap a post number for its decision timeline.",
    ]
    ids = []
    for mid, verdict, detail, ai, decision in db.execute(
        """SELECT l.mid,l.verdict,l.detail,i.status,COALESCE(c.status,a.decision,
          (SELECT e.detail FROM signal_events e WHERE e.source=l.source AND e.mid=l.mid AND e.stage='Routing' ORDER BY id DESC LIMIT 1))
          FROM signal_log l LEFT JOIN interpretations i USING(source,mid)
          LEFT JOIN checks c ON c.source=l.source AND c.message=l.mid
          LEFT JOIN channel_archive a ON a.source=l.source AND a.mid=l.mid
          WHERE l.source=? AND (?='all' OR l.origin=?) ORDER BY l.mid DESC LIMIT 5 OFFSET ?""",
        (source, scope, scope, (page - 1) * 5),
    ):
        ids.append(mid)
        lines.append(
            " · ".join(
                str(a)
                for a in (
                    f"#{mid}",
                    display(decision or ai or verdict) if meta is not None else verdict,
                    decision if meta is None else None,
                )
                if a
            )
        )
        if detail:
            lines.append(detail)
    if len(lines) == 2:
        return f"Choose a page from 1 to {(total + 4) // 5}."
    if meta is not None:
        meta.update(code=code, page=page, pages=(total + 4) // 5, ids=ids)
    return "\n".join(lines)


def trace(db, arg):
    match = re.fullmatch(r"C([1-9][0-9]{0,8}) +#?([1-9][0-9]{0,10})", arg, re.I)
    if not match:
        return "Use /signal C1 123."
    code, mid = map(int, match.groups())
    row = db.execute(
        """SELECT t.source,l.origin,l.verdict,l.detail,i.status,i.ms,COALESCE(c.status,a.decision,(SELECT e.detail FROM signal_events e WHERE e.source=t.source AND e.mid=l.mid AND e.stage='Routing' ORDER BY id DESC LIMIT 1)),c.age_ms,
        datetime(s.stamp,'unixepoch'),round(s.received-s.stamp,1)
        FROM tracked t LEFT JOIN signal_log l ON l.source=t.source AND l.mid=?
        LEFT JOIN interpretations i ON i.source=t.source AND i.mid=?
        LEFT JOIN checks c ON c.source=t.source AND c.message=?
        LEFT JOIN channel_archive a ON a.source=t.source AND a.mid=l.mid
        LEFT JOIN samples s ON s.source=t.source AND s.message=? AND s.kind='post'
        WHERE t.active=1 AND t.code=?""",
        (mid, mid, mid, mid, code),
    ).fetchone()
    if not row or not any(row[1:]):
        return "No signal record found."
    source, origin, verdict, setup, ai, ms, status, age, stamp, lag = row
    lines = [f"C{code} · #{mid} · {origin or 'live'}", setup or "No complete setup"]
    if stamp:
        lines.append(f"{stamp} UTC · received after ~{lag}s")
    if verdict:
        lines.append("Initial check · " + display(verdict))
    if ai:
        lines.append(
            f"Interpretation · {display(ai)} after {ms / 1000:.2f}s including queue"
        )
    elif origin == "history":
        lines.append("Historical only · no live entry")
    elif status in (
        "unlisted",
        "inactive",
        "monitor_only",
        "no_uta_margin",
        "relative_stop",
        "ineligible_caption",
        "stale_signal",
        "paper_paused",
    ):
        lines.append("Hermes skipped before interpretation")
    else:
        lines.append("No completed interpretation recorded")
    if status:
        lines.append(
            f"Entry · {display(status)}"
            + (f" · quote age {age:.0f} ms" if age is not None else "")
        )
    trade = dashboard.trade_detail(db, source, mid)
    if trade:
        lines.append("Selected mode · " + trade)
    events = [
        line.replace(
            "Gate catalog · unsupported notation",
            "Local parser · unfamiliar formatting",
        )
        .replace(
            "Local parser · unsupported notation",
            "Local parser · unfamiliar formatting",
        )
        .replace("Routing · monitor_only", "Routing · monitoring only at receipt")
        for line in journal.timeline(db, source, mid)
    ]
    if events:
        lines += ["Timeline · UTC", *events]
    elif origin:
        lines.append("Legacy Bybit record · exact quote was not saved")
    return "\n".join(lines)[:3900]
