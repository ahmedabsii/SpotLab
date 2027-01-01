"""Independent 24-hour price-touch study, with no account or execution access."""

from decimal import Decimal as D
from types import SimpleNamespace

from pipeline import Pipeline


def replay(s, start, end, prices):
    """Rows are (UTC seconds, open, low, high, duration). Ticks have duration zero."""
    lower, upper = map(float, Pipeline.bounds(SimpleNamespace(tol=D(".02")), s))
    long = s.side == "LONG"
    stop = float(s.stop)
    targets = list(map(float, s.targets[:3]))
    results = ["Pending"] * len(targets) + ["No TP"] * (3 - len(targets))
    entered = None
    next_check = start
    prior = start
    for t, open_price, low, high, duration in prices:
        if t <= start or t + duration > end:
            continue
        if t - prior > 300:
            break
        if entered is None:
            if t > start + 300:
                return dict(status="No fill")
            if (
                (open_price <= stop or open_price >= targets[0])
                if long
                else (open_price >= stop or open_price <= targets[0])
            ):
                return dict(status="Exit crossed")
            if t >= next_check:
                if lower <= open_price <= upper:
                    entered = t
                    price = open_price
                next_check = t + 30
            if entered is None:
                if (
                    (low <= stop or high >= targets[0])
                    if long
                    else (high >= stop or low <= targets[0])
                ):
                    return dict(status="Exit crossed")
                prior = t + duration
                continue
        if t + duration > entered + 86400:
            prior = min(t, end)
            break
        prior = t + duration
        stopped = low <= stop if long else high >= stop
        for i, target in enumerate(targets):
            if results[i] != "Pending":
                continue
            hit = high >= target if long else low <= target
            if hit and stopped:
                if open_price >= target if long else open_price <= target:
                    results[i] = "TP"
                elif open_price <= stop if long else open_price >= stop:
                    results[i] = "SL"
                else:
                    results[i] = "Ambiguous"
            elif hit:
                results[i] = "TP"
            elif stopped:
                results[i] = "SL"
        if "Pending" not in results:
            break
    if entered is None:
        return dict(status="No fill" if prior >= start + 300 else "Data gap")
    remaining = "Open" if end < entered + 86400 else "24h"
    if prior < min(end, entered + 86400) - 60:
        remaining = "Data gap"
    return dict(
        status="Entered",
        fill=price,
        time=int(entered),
        result=[remaining if x == "Pending" else x for x in results],
    )


def render(meta, channels, records, destination):
    """Generate a private, offline HTML report. Do not publish the filled template."""
    import json
    from pathlib import Path

    template = Path(__file__).with_suffix(".html").read_text()
    data = json.dumps([meta, channels, records]).replace("<", r"\u003c")
    Path(destination).write_text(template.replace("STUDY_DATA", data), encoding="utf-8")
