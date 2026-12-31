"""Induce exact layouts from an allowlist of ticket fields. No model-supplied regex or code."""

import re
from dataclasses import replace

from instrument import unsafe
from signals import ENTRY, LEV_RANGE, NUM, STOP, explicit, parse, signal_limit
from tickets import extract


def forward_delay(m):
    """Telegram's original publication time must survive a forward."""
    stamp = getattr(m.fwd_from, "date", None)
    if not stamp or not getattr(stamp, "tzinfo", None):
        return None
    return m.date.timestamp() - stamp.timestamp()


def fresh_forward(m, now=None):
    if not m.fwd_from:
        return True
    delay = forward_delay(m)
    return (
        delay is not None
        and 0 <= delay <= 120
        and (now is None or -1 <= now - m.fwd_from.date.timestamp() <= 120)
    )


def eligible(m):
    return not (
        m.reply_to
        or not fresh_forward(m)
        or getattr(m, "edit_date", None)
        or any(
            type(e).__name__
            in (
                "MessageEntityStrike",
                "MessageEntitySpoiler",
                "MessageEntityBlockquote",
            )
            for e in getattr(m, "entities", None) or ()
        )
    )


def generic(lines):
    # Every line has one meaning. Unknown prose or repeated fields fail closed.
    fields = {}
    targets = []
    for line in lines:
        head = re.fullmatch(
            r"(?:(?:PAIR|COIN|SYMBOL) *: *)?[#$]?([A-Z0-9]{2,16})(?:/USDT)?(?: (LONG|SHORT))?",
            line,
        )
        direction = re.fullmatch(r"(?:DIRECTION *: *)?(LONG|SHORT)", line)
        if direction:
            items = {"side": direction[1]}
        elif head and head[1] not in (
            "LONG",
            "SHORT",
            "ENTRY",
            "STOP",
            "TP",
            "SL",
            "TARGET",
            "USDT",
            "BUY",
            "SELL",
            "SIGNAL",
            "UPDATE",
            "ANALYSIS",
        ):
            items = {"base": head[1]}
            if head[2]:
                items["side"] = head[2]
        elif match := re.fullmatch(
            rf"{ENTRY} *[:=] *\$?({NUM}(?: *- *\$?{NUM})?)", line
        ):
            items = {"entry": match[1]}
        elif match := re.fullmatch(rf"{STOP} *[:=] *\$?({NUM})", line):
            items = {"stop": match[1]}
        elif match := re.fullmatch(
            rf"(?:TP|TARGET|TAKE PROFIT) *([0-9]{{0,2}}) *[:=-] *\$?({NUM})", line
        ):
            if match[1] and match[1] != str(len(targets) + 1):
                return None
            if not match[1] and targets:
                return None
            targets.append(match[2])
            continue
        elif match := re.fullmatch(
            rf"TARGETS *[:=] *((?:\$?{NUM} *- *)+\$?{NUM})", line
        ):
            if targets:
                return None
            targets.extend(re.findall(NUM, match[1]))
            continue
        elif match := re.fullmatch(rf"LEVERAGE *: *({LEV_RANGE})X", line):
            items = {"lev": signal_limit(match[1])}
        else:
            return None
        if fields.keys() & items.keys():
            return None
        fields.update(items)
    if not {"base", "side", "entry", "stop"} <= fields.keys() or not targets:
        return None
    canonical = f"{fields['base']}/USDT {fields['side']}\nENTRY: {fields['entry']}\nTARGETS: {' - '.join(targets)}\nSL: {fields['stop']}"
    s = parse("profile_d", canonical)[1]
    if s:
        return replace(s, leverage=fields.get("lev", 1))


def recognize(m):
    body = m.raw_text or ""
    if not eligible(m) or not body or len(body) > 2000:
        return None
    reason, setup = extract(body)
    if reason == "ticket":
        return "numbered targets", setup
    if unsafe(body):
        return None
    # Decorative icons are allowed only at field boundaries. Never join ticker fragments.
    body = re.sub(
        r"(?m)^[ \t]*[🔹🔸📊🔴🟢💵💰🟩🟥📍⚙📌🎯🔻🔺⚡🔥🚀🔵🟡💎📈📉💲🔘➡🛑✅💸🪙🧿🔰⭐📣🏆🪫📥💥🔔📎💹🔐🔑🔶🟠🔱🟣⚪💠🟨🛡💼📤🔊🧨❗🏁💫⏺🔽🔼✔\ufe0f]+[ \t]*",
        "",
        body,
    )
    body = re.sub(r"(?m)^[‼〽⚠❗]\ufe0f? *(?=LEVERAGE *:)", "", body, flags=re.I)
    body = re.sub(r"(?m)^[⛔❌]\ufe0f? *(?=(?:STOP LOSS|SL) *:)", "", body, flags=re.I)
    text = body.upper().translate(str.maketrans("–—−", "---"))
    text = re.sub(r"[🔥⚡🚀🟩🟥📈📉✅🎯🛑🔴🟢🔹🔸💰📍📌➖🔻🔺❗⚠️💎📊\ufe0f]", " ", text)
    text = re.sub(r"[\u064b-\u065f]", "", text)
    lines = [" ".join(x.split()) for x in text.splitlines() if x.strip()]
    if not 3 <= len(lines) <= 22:
        return None
    matches = []
    for profile in ("profile_a", "profile_b", "profile_c"):
        if explicit(profile, body):
            s = parse(profile, body)[1]
            if not s:
                return None
            matches.append(s)
    g = generic(lines)
    if g:
        matches.append(g)
    if not matches:
        return None
    s = matches[0]
    if any(replace(other, leverage=s.leverage) != s for other in matches):
        return None
    if len(s.targets) > 12 or not s.pair[:-4].strip("0123456789"):
        return None
    # Replace only a single isolated ticker, never a substring of an instruction.
    layout = "\n".join(lines)
    base = s.pair[:-4]
    if re.search(
        r"\b" + base + r"\b",
        "ENTRY LONG SHORT LEVERAGE STOP LOSS TP TARGETS SIGNAL TYPE SWING SCALP DIRECTION COIN PAIR SYMBOL PRICE RANGE ZONE AFTER REACHING THE FIRST TARGET YOU CAN PUT REST OF POSITION TO BREAKEVEN",
    ):
        return None
    layout, count = re.subn(r"\b" + base + r"\b", "<ASSET>", layout)
    if count != 1:
        return None
    if s.reference:
        layout = layout.replace("#" + s.reference, "#<REF>")
    layout = re.sub(r"\b(?:LONG|SHORT)\b", "<SIDE>", layout)
    layout = re.sub(r"[0-9]+(?:\.[0-9]+)?", "<N>", layout)
    if len(layout) > 512 or not layout.isascii():
        return None
    return layout, s
