"""Shared by the manual exercise and the three-way paper simulation."""

from decimal import ROUND_DOWN
from decimal import Decimal as D


def size(
    equity, entry, stop, long, hours, limit, risk, fee, rate, step=D("0.00000001")
):
    if not (
        0 < limit <= 3
        and 0 < risk <= 1
        and min(equity, entry, stop, step) > 0
        and entry != stop
    ):
        raise ValueError("unsafe sizing inputs")
    cost = (entry + stop) * fee + max(entry, stop) * rate * (hours + 1)
    ceiling = min(equity * risk / (abs(entry - stop) + cost), equity * limit / entry)
    qty = (ceiling / step).to_integral_value(rounding=ROUND_DOWN) * step
    if not 0 < qty * entry <= equity * limit:
        raise ValueError("invalid size")
    debt = max(D(0), qty * entry - equity) if long else qty
    return qty, debt
