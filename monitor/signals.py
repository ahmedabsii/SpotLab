"""Conservative, deterministic caption classification. Never creates orders."""

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal as D

from instrument import unsafe


@dataclass(frozen=True)
class Setup:
    pair: str
    side: str
    low: D
    high: D
    stop: D
    targets: tuple
    reference: str = ""
    leverage: int = 1
    target_override: int = 0


NUM = r"[0-9]{1,12}(?:\.[0-9]{1,14})?"
LEV = r"[1-9][0-9]{0,2}(?:\.[0-9]{1,4})?"
LEV_RANGE = rf"{LEV}(?: *- *{LEV})?"


def signal_limit(value):
    """Use the lower endpoint, floor positive fractions and enforce the absolute paper limit."""
    return min(10, *(int(D(part)) for part in value.split("-")))


ENTRY = r"ENTRY(?: ZONE| RANGE| PRICE)?"
STOP = r"(?:SL|STOP[ -]?LOSS)"


def one(pattern, text):
    values = re.findall(pattern, text, re.M)
    return values[0] if len(values) == 1 else None


def parse(source, body, reply=False, forward=False, edited=False):
    if edited:
        return "edit_review", None
    if forward:
        return "forward_review", None
    if not body.strip():
        return "no_text", None
    if len(body) > 5000:
        return "oversize", None
    text = (
        unicodedata.normalize("NFKC", body)
        .upper()
        .translate(str.maketrans("–—−", "---"))
    )
    text = re.sub(r"[\u064b-\u065f\ufe0f\u200b-\u200f]", "", text)
    text = re.sub(r"[^A-Z0-9\u0600-\u06ff\n:#$/.,%()|+\-]", " ", text)
    text = "\n".join(" ".join(line.split()).strip(" |") for line in text.splitlines())
    if re.search(r"\bCANCEL(?:LED|ED)?\b|إلغاء|الغاء", text):
        return "cancel_review", None
    if re.search(r"RE[ -]?ENT(?:ER|RY)|أعد الدخول|الدخول الثاني|اعادة الدخول", text):
        return "reentry_review", None
    if reply:
        return "reply_review", None
    if re.search(
        r"\bUPDATE\b|\bPROFIT\s*[:%]|\b(?:HIT|DONE|REACHED|CLOSED|FILLED)\b|MOVE (?:SL|STOP)|تم تحقيق|تحقق الهدف",
        text,
    ):
        return "update_or_result", None
    if re.search(
        r"\b(?:JOIN NOW|SIGN UP|REGISTER NOW|JUST IN|BREAKING NEWS)\b|لا تدخل|عدم التسرع|لا ينصح|DO NOT (BUY|SELL|ENTER)",
        text,
    ):
        return "commentary", None
    if not re.search(r"^ENTRY\b", text, re.M):
        return ("analysis" if "ANALYSIS" in text else "other"), None
    ref = ""
    if source == "profile_a":
        ref = one(r"^SIGNAL ID\s*:\s*#(B[0-9]+)$", text)
        base = one(r"^COIN\s*:\s*#?([A-Z0-9]{1,16})/USDT(?: .*)?$", text)
        side = one(r"^DIRECTION\s*:\s*(LONG|SHORT)\b", text)
        if not ref:
            return "missing_reference", None
    elif source == "profile_b":
        base = one(r"^#([A-Z0-9]{1,16})(?: (?:LONG|SHORT))?$", text)
        side = one(r"^(?:#[A-Z0-9]+ )?(LONG|SHORT)$", text)
    elif source == "profile_c":
        head = one(r"^[#$]?([A-Z0-9]{1,16}) (LONG|SHORT)$", text)
        if not head:
            return "format_review", None
        base, side = head
    elif source in ("profile_d", "profile_e"):
        base = one(r"^[#$]?([A-Z0-9]{1,16})/USDT\b", text)
        side = one(r"^(?:DIRECTION\s*:\s*|[#$]?[A-Z0-9]+/USDT )?(LONG|SHORT)$", text)
        if "ANALYSIS" in text or not side:
            return "conditional_review", None
    else:
        return "unknown_source", None
    if not base or not side:
        return "format_review", None
    if unsafe(body) or base.endswith("USDT"):
        return "ambiguous_symbol", None
    mentioned = {
        v.removesuffix("USDT")
        for v in re.findall(r"(?:[#$]([A-Z][A-Z0-9]{0,15})\b)", text)
        if v != ref
    }
    mentioned.update(re.findall(r"\b([A-Z0-9]{1,16})/USDT\b", text))
    if mentioned - {base} or len(set(re.findall(r"\b(?:LONG|SHORT)\b", text))) != 1:
        return "conflict", None
    if re.search(
        r"\b(?:WAIT|UNLESS|POTENTIAL|IF|CONDITIONAL|RETEST)\b|انتظر|إذا", text
    ):
        return "conditional_review", None
    entries = one(rf"^{ENTRY} *:? *\$?({NUM})(?: *- *\$?({NUM}))?$", text)
    stop = one(rf"^{STOP} *:? *\$?({NUM})$", text)
    if (
        not entries
        or not stop
        or len(re.findall(rf"^(?:ENTRY\b|{STOP}\b)", text, re.M)) != 2
    ):
        return "incomplete", None
    levels = []
    for line in text.splitlines():
        if not re.match(r"^(?:TARGETS?\b|TP(?:\d|\b))", line):
            continue
        group = re.fullmatch(rf"TARGETS *: *((?:\$?{NUM} *- *)*\$?{NUM})", line)
        single = re.fullmatch(
            rf"(?:TARGET|TP) *([0-9]{{0,2}}) *[:\-] *\$?({NUM})", line
        )
        if group and not levels:
            levels.extend(D(n) for n in re.findall(NUM, group[1]))
        elif single and (
            single[1] == str(len(levels) + 1) or (not single[1] and not levels)
        ):
            levels.append(D(single[2]))
        else:
            return "target_review", None
    if not levels:
        return "incomplete", None
    low, high, stop = D(entries[0]), D(entries[1] or entries[0]), D(stop)
    long = side == "LONG"
    if (
        not 0 < low <= high
        or min(stop, *levels) <= 0
        or not (
            stop < low <= high < levels[0] if long else levels[0] < low <= high < stop
        )
    ):
        return "invalid_levels", None
    if any((a >= b if long else a <= b) for a, b in zip(levels, levels[1:])):
        return "invalid_levels", None
    leverage = re.search(rf"(?:LEVERAGE *: *|\()({LEV_RANGE})X", text)
    limit = signal_limit(leverage[1]) if leverage else 1
    return "candidate", Setup(
        base + "USDT", side, low, high, stop, tuple(levels), ref, limit
    )


# Parsing finds possible levels. Admission requires every line to match a
# previously observed instruction format. Unknown text never authorizes entry.
def explicit(source, body):
    if source not in ("profile_a", "profile_b", "profile_c"):
        return False
    text = (
        unicodedata.normalize("NFKC", body)
        .upper()
        .translate(str.maketrans("–—−", "---"))
    )
    text = re.sub(r"[\u064b-\u065f\ufe0f\u200b-\u200f]", "", text)
    # Keep unfamiliar words and punctuation so fullmatch rejects them.
    text = re.sub(r"[🔥⚡🚀🟩🟥📈📉✅🎯🛑🔴🟢🔹🔸💰📍📌➖🔻🔺❗⚠️💎📊]", " ", text)
    lines = [" ".join(x.split()) for x in text.splitlines() if x.strip()]
    if not lines:
        return False

    def take(pattern):
        if lines and re.fullmatch(pattern, lines[0]):
            lines.pop(0)
            return True
        return False

    if source == "profile_a":
        if not (
            take(r"SIGNAL ID *: *#B[0-9]+")
            and take(rf"COIN *: *#[A-Z0-9]{{1,16}}/USDT(?: *\({LEV_RANGE}X\))?")
            and take(
                r"DIRECTION *: *(LONG|SHORT)(?: *\| *TYPE *: *(SWING|SCALP|INTRADAY))?"
            )
        ):
            return False
    elif source == "profile_b":
        if not take(r"#[A-Z0-9]{1,16} (LONG|SHORT)"):
            if not (take(r"#[A-Z0-9]{1,16}") and take("LONG|SHORT")):
                return False
        take(rf"LEVERAGE *: *{LEV_RANGE}X")
    elif not take(r"[#$]?[A-Z0-9]{1,16} (LONG|SHORT)"):
        return False
    if not take(rf"{ENTRY} *: *\$?{NUM}(?: *- *\$?{NUM})?"):
        return False
    if source == "profile_a":
        if not take(rf"TARGETS *: *(?:\$?{NUM} *- *)*\$?{NUM}"):
            return False
    else:
        count = 0
        while take(rf"(?:TARGET|TP) *{count + 1} *[:\-] *\$?{NUM}"):
            count += 1
        if not count:
            return False
    if not take(rf"{STOP} *: *\$?{NUM}"):
        return False
    if source == "profile_c":
        take(
            r"AFTER REACHING THE FIRST TARGET YOU CAN PUT THE REST OF THE POSITION TO BREAKEVEN\.?"
        )
    return not lines
