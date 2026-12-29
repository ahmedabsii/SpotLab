"""Only complete commands with an unambiguous Telegram or ticket link."""

import json
import re

from signals import explicit, parse

COMMAND = re.compile(
    r"(?:(?:CLOSE|EXIT|GET OUT OF)(?: (?:THE )?(?:TRADE|POSITION))?|GET OUT)"
    r"(?: (#[B][0-9]+))? (?:NOW|IMMEDIATELY)[.!]*"
    r"|(?:[اأ]غلق الصفقة|[اأ]غلقوا الصفقة|اخرج(?:وا)? من الصفقة|الخروج من الصفقة) (?:الآن|الان|فورا|فوراً)[.!]*"
)


def protected(s, book):
    try:
        bid, ask = book[:2]
        values = (bid, ask, s.low, s.high, s.stop)
        if not all(v.is_finite() and v > 0 for v in values):
            return False
        return (
            bid <= ask
            and s.low <= s.high
            and (
                (s.side == "LONG" and s.stop < min(bid, s.low))
                or (s.side == "SHORT" and s.stop > max(ask, s.high))
            )
        )
    except (AttributeError, TypeError, ArithmeticError):
        return False


def request(pipe, source, m, kind, wall):
    body = (m.raw_text or "").strip()
    prefix, _, line = body.rpartition("\n")
    cmd = COMMAND.fullmatch(" ".join(line.upper().split()))
    if not cmd:
        return None
    review = ("exit_review", None, None)
    edited = kind == "edit"
    stamp = getattr(m, "edit_date", None) if edited else m.date
    if (
        not stamp
        or not -1 <= wall - stamp.timestamp() <= 60
        or m.fwd_from
        or m.grouped_id
        or (not edited and getattr(m, "edit_date", None))
        or any(
            type(e).__name__
            in (
                "MessageEntityStrike",
                "MessageEntitySpoiler",
                "MessageEntityBlockquote",
            )
            for e in getattr(m, "entities", None) or ()
        )
    ):
        return review
    ref = (cmd.group(1) or "").lstrip("#")
    if edited:
        if m.reply_to:
            return review
        target = m.id
    elif m.reply_to:
        if getattr(m.reply_to, "reply_to_peer_id", None) or getattr(
            m.reply_to, "quote", False
        ):
            return review
        target = getattr(m.reply_to, "reply_to_msg_id", None)
        if not target:
            return review
    elif ref:
        target = None
    else:
        return review
    ticket = None
    if prefix:
        if not edited or not explicit(source, prefix):
            return review
        ticket = parse(source, prefix)[1]
        if not ticket:
            return review
    db = pipe.db
    matches = []
    for mid, pair, opened, data in db.execute(
        "SELECT message,pair,opened,payload FROM trials WHERE source=? AND closed IS NULL GROUP BY message,pair,opened",
        (source,),
    ):
        p = json.loads(data)
        matches.append((mid, pair, opened, p.get("reference", ""), p["side"], False))
    for (src, mid), (s, start) in pipe.waiting.items():
        if source == src:
            matches.append((mid, s.pair, start, s.reference, s.side, True))
    eligible = []
    for mid, pair, start, key, side, waiting in matches:
        if target is not None and target != mid:
            continue
        if ref and ref != key:
            continue
        if ticket and (ticket.pair, ticket.side, ticket.reference) != (pair, side, key):
            continue
        if stamp.timestamp() < int(start) or (not edited and m.id <= mid):
            continue
        eligible.append((mid, pair, waiting))
    if len(eligible) != 1:
        return review
    mid, pair, waiting = eligible[0]
    if not db.execute(
        "INSERT OR IGNORE INTO publisher_exits VALUES(?,?,?,?)",
        (source, mid, m.id, wall),
    ).rowcount:
        return review
    if waiting:
        pipe.waiting.pop((source, mid))
        db.execute(
            "UPDATE checks SET status='publisher_cancelled' WHERE source=? AND message=?",
            (source, mid),
        )
        status = "publisher_cancelled"
    else:
        pipe.paper.tick(pair, pipe.feed.book(pair), wall)
        status = "exit_pending" if pair in pipe.paper.active else "exit_closed"
    return "publisher_exit", pair, status
