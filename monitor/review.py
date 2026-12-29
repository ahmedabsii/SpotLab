"""Short-lived, untrusted analysis leads. Never bypass admission in Pipeline."""

import re
import unicodedata

HINTS = {
    "analysis": r"\bANALYSIS\b|تحليل",
    "bullish": r"\b(?:BULLISH|UPSIDE|LONG|BUY|UPTREND)\b|صعود|شراء",
    "support": r"\bSUPPORT\b|دعم",
    "breakout": r"\b(?:BREAKOUT|BREAKING OUT|BROKE OUT)\b|اختراق",
    "rebound": r"\b(?:RECLAIMED|BOUNCED?|REBOUND|HIGHER LOW)\b|ارتداد",
    "resistance": r"\bRESISTANCE\b|مقاومة",
}
BLOCK = r"\b(?:FUTURES?|PERPETUALS?|PERP|NO|NOT|NEVER|AVOID|WAIT|CANCEL|BEARISH|DOWNSIDE|SHORT|SELL|EXIT|CLOSE|HIT|DONE|CLOSED|FILLED|ACHIEVED|REACHED|UPDATE|RECAP|NEWS|AD|GIVEAWAY|JOIN|VIP|IF|UNLESS|DON'T|INVALIDATED|LEVERAGE|IGNORE|INSTRUCTIONS?)\b|لا تدخل|هبوط|بيع|انتظر|خروج|إذا|تم تحقيق|[0-9]+X\b"


def filtered(m):
    body = unicodedata.normalize("NFKC", m.raw_text or "")
    if hasattr(m, "get_entities_text"):
        for entity, fragment in m.get_entities_text():
            if type(entity).__name__ in (
                "MessageEntityUrl",
                "MessageEntityTextUrl",
                "MessageEntityMention",
                "MessageEntityMentionName",
                "MessageEntityEmail",
                "MessageEntityPhone",
            ):
                body = body.replace(unicodedata.normalize("NFKC", fragment), " ")
    body = "".join(c for c in body if unicodedata.category(c) != "Cf")
    body = re.sub(
        r"(?i)\S*(?:@|://|www\.|\b[\w-]+\.[a-z]{2,}\b|\b(?:\d{1,3}\.){3}\d{1,3}\b)\S*",
        " ",
        body,
    )
    return body.strip()


def lead(m, label, now):
    if (
        label
        not in (
            "analysis",
            "other",
            "format_review",
            "conditional_review",
            "channel_review",
            "template_review",
            "incomplete",
            "missing_reference",
        )
        or m.reply_to
        or m.fwd_from
        or getattr(m, "edit_date", None)
        or not -1 <= now - m.date.timestamp() <= 120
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
        return None
    raw = m.raw_text or ""
    if re.search(r"[^\x00-\x7F]", raw) and (
        unicodedata.normalize("NFKC", raw) != raw
        or any(unicodedata.category(c) == "Cf" for c in raw)
    ):
        return None
    body = filtered(m)
    text = body.upper().replace("’", "'")
    if len(text) > 1500 or re.search(BLOCK, text):
        return None
    facts = [key for key, pattern in HINTS.items() if re.search(pattern, text)]
    if not facts:
        return None
    if re.search(
        r"\b[A-Z0-9]+/(?!USDT\b)[A-Z]+\b|USDT[.:-][A-Z]|[#$][A-Z0-9]+[-_.][A-Z0-9]|[#$][A-Z0-9]*[^\x00-\x7F]",
        text,
    ):
        return None
    pairs = set(re.findall(r"\b([A-Z0-9]{2,15})/?USDT\b", text))
    pairs.update(
        t.removesuffix("USDT")
        for t in re.findall(r"[#$]([A-Z][A-Z0-9]{1,14})\b", text)
        if t not in ("ANALYSIS", "USDT", "LONG")
    )
    if len(pairs) != 1:
        return None
    base = pairs.pop()
    if base.endswith("USDT") or not re.fullmatch(r"[A-Z0-9]{2,15}", base):
        return None
    return dict(base=base, facts=facts, stamp=int(m.date.timestamp()), caption=body)


def capture(queue, source, m, kind, label, now):
    key = (source, m.id)
    if kind == "edit":
        queue.pop(key, None)
        return
    candidate = lead(m, label, now)
    if candidate:
        queue[key] = dict(source=source, message=m.id, **candidate)
        while len(queue) > 25:
            queue.pop(next(iter(queue)))
