"""Owner settings. Persist only values from these allowlists."""

import re
from decimal import Decimal

DEFAULTS = dict(
    signals="5",
    reviews="off",
    captions="off",
    budget="50",
    sources="all",
    cooldown="5",
    maxstop="5",
    reward="1.5",
    ttl="60",
    drift="0.25",
)
LIMITS = dict(
    signals=(0, 1000, "automatic signal checks per UTC day, local only"),
    budget=(5, 1000, "USDT"),
    cooldown=(1, 60, "minutes"),
    maxstop=(1, 10, "%"),
    reward=(1, 5, "ratio"),
    ttl=(15, 180, "seconds"),
    drift=(0.05, 1, "%"),
)


def load(db, owner):
    return {
        **DEFAULTS,
        **dict(
            db.execute("SELECT name,value FROM preferences WHERE owner=?", (owner,))
        ),
    }


def change(text):
    parts = text.lower().split()
    if len(parts) != 3:
        return None
    _, key, val = parts
    if key in ("reviews", "captions") and val in ("on", "off"):
        return key, val
    if key == "sources" and re.fullmatch(
        r"all|c[1-9][0-9]{0,8}(?:,c[1-9][0-9]{0,8}){0,99}", val
    ):
        return key, val
    if key in LIMITS and re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,2})?", val):
        low, high, _ = LIMITS[key]
        if key in ("ttl", "cooldown", "signals") and "." in val:
            return None
        if Decimal(str(low)) <= Decimal(val) <= Decimal(high):
            return key, val
    return None


def show(cfg):
    lines = [
        "Paper settings · /settings budget 50",
        "Reply yes to a change preview to save it.",
        "AI reviews and signal checks · /channels shows active codes",
    ]
    for name, value in cfg.items():
        if name in LIMITS:
            lo, hi, unit = LIMITS[name]
            hint = f"{unit}, {lo}–{hi}"
        elif name == "sources":
            hint = "all or C1,C3"
        else:
            hint = "on/off"
        if name == "ttl":
            lines.append("All order previews")
        lines.append(f"{name} = {value} ({hint})")
    lines.append(
        "captions on shares filtered text with Nous. Either captions off or reviews off blocks signal checks and automatic paper entries. Sources apply to both reviews and signals."
    )
    return "\n".join(lines)
