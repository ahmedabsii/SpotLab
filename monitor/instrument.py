"""Reject ambiguous text before normalizing labels. No ticker guessing."""

import re
import unicodedata


def unsafe(body):
    if any(
        unicodedata.category(c) == "Cf"
        or (not c.isascii() and (c.isalpha() or c.isnumeric()))
        for c in body
    ):
        return True
    return bool(
        re.search(
            r"[A-Za-z0-9][^\x00-\x7f]+[A-Za-z0-9]",
            body.replace("\xa0", " ")
            .replace("–", "-")
            .replace("—", "-")
            .replace("−", "-"),
        )
    )


def exact(pair, row):
    return (
        isinstance(pair, str)
        and bool(re.fullmatch(r"[A-Z0-9]{1,16}USDT", pair))
        and not pair[:-4].endswith("USDT")
        and row.get("symbol") == pair
        and row.get("quoteCoin") == "USDT"
        and row.get("baseCoin") == pair[:-4]
        and row.get("status") == "Trading"
        and (
            row.get("id") == pair[:-4] + "_USDT"
            if row.get("venue") == "Gate"
            else row.get("marginTrading") in ("utaOnly", "both")
        )
    )
