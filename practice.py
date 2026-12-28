"""Generate a fictional example near the current public quote for manual practice."""

import json
import time

from spotlab import D, quote

bid, ask = quote("BTCUSDT")
now = int(time.time())


def level(multiplier):
    return str((ask * D(multiplier)).quantize(D("0.01")))


print(
    json.dumps(
        dict(
            channel="practice",
            id=str(now),
            timestamp=now,
            pair="BTCUSDT",
            side="LONG",
            low=level(".999"),
            high=level("1.001"),
            stop=level(".98"),
            target=level("1.04"),
            hours=1,
            leverage="10",
        ),
        indent=2,
    )
)
