import json
import math
import sqlite3
import statistics
import time
from datetime import datetime, timezone
from decimal import Decimal as D
from pathlib import Path

db = sqlite3.connect("file:/var/lib/spotlab-monitor/samples.sqlite?mode=ro", uri=True)


def when(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")


print("UTC", when(time.time()))
h = db.execute("SELECT * FROM health").fetchone()
if h:
    print(
        "Last heartbeat",
        when(h[1]),
        "USDT pairs",
        h[2],
        "fresh books",
        h[3],
        "updates",
        h[4],
        "reconnects",
        h[5],
        "catalog age seconds",
        h[6],
    )
for source in json.loads(
    Path(__file__).with_name("channels.json").read_text()
).values():
    rows = list(
        db.execute(
            "SELECT received-stamp,received FROM samples WHERE source=? AND kind='post'",
            (source,),
        )
    )
    ages = sorted(a for a, _ in rows if a >= 0)
    print(source, "posts", len(rows), "clock anomalies", len(rows) - len(ages))
    if ages:
        print(" latest", when(max(t for _, t in rows)))
        for label, n in [
            ("median", statistics.median(ages)),
            ("p95", ages[math.ceil(0.95 * len(ages)) - 1]),
        ]:
            if label == "median" or len(ages) >= 20:
                print(
                    " ",
                    label,
                    "approximate seconds",
                    round(max(0, n - 1), 3),
                    "to",
                    round(n, 3),
                )
    print(
        " classifications",
        dict(
            db.execute(
                "SELECT label,count(*) FROM samples WHERE source=? GROUP BY label",
                (source,),
            )
        ),
    )
    print(
        " market checks",
        dict(
            db.execute(
                "SELECT status,count(*) FROM checks WHERE source=? GROUP BY status",
                (source,),
            )
        ),
    )
print(
    "Rolling 30 days. Posts include album items. Edits excluded from timing. No real orders."
)


print("\nTELEGRAM PAPER COMPARISON | all-time USDT | realized after modeled costs")
start = D(
    json.loads(Path(__file__).with_name("settings.json").read_text())["starting_equity"]
)
for name in ("conservative", "balanced", "aggressive"):
    rows = db.execute(
        "SELECT source,pair,closed,pnl,payload FROM trials WHERE style=? ORDER BY opened",
        (name,),
    ).fetchall()
    pnl = sum((D(r[3]) for r in rows), D(0))
    closed = [r for r in rows if r[2] is not None]
    print(
        f"{name:13} closed {len(closed)} | wins {sum(D(r[3]) > 0 for r in closed)} | net {pnl:+.4f} | realized balance {start + pnl:.4f}"
    )
    for source, pair, end, net, data in rows:
        if end is None:
            p = json.loads(data)
            print(
                "  open",
                source,
                pair,
                p["side"],
                "entry",
                p["entry"],
                "remaining",
                p["left"],
                "next TP",
                p["targets"][p["step"]],
                "stop",
                p["stop"],
            )
print("Matched results by channel | fully closed three-way trials only")
for channel, n, c, b, a in db.execute("""WITH groups AS (
    SELECT source,message,
    max(CASE WHEN style='conservative' THEN CAST(pnl AS REAL) END) AS c,
    max(CASE WHEN style='balanced' THEN CAST(pnl AS REAL) END) AS b,
    max(CASE WHEN style='aggressive' THEN CAST(pnl AS REAL) END) AS a
    FROM trials GROUP BY source,message HAVING count(closed)=3
    ) SELECT source,count(*),sum(c),sum(b),sum(a) FROM groups GROUP BY source"""):
    print(
        f"{channel}: {n} complete | conservative {c:+.4f} balanced {b:+.4f} aggressive {a:+.4f}"
    )
print("Recent simulated fills | UTC, channel, pair, style, exit, price, net USDT")
for t, source, pair, name, reason, price, net in db.execute(
    "SELECT f.at,f.source,t.pair,f.style,f.reason,f.price,f.net FROM fills f JOIN trials t USING(source,message,style) ORDER BY f.rowid DESC LIMIT 12"
):
    print(when(t), source, pair, name, reason, price, round(D(net), 5))
