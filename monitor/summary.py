"""Atomic export of aggregate diagnostics only. No Telegram text or session access for the bot."""

import json
import os
import time
from decimal import Decimal as D
from pathlib import Path


def snapshot(db, owner):
    data = {
        "owner": owner,
        "updated": int(time.time()),
        "paper": {},
        "channels": {},
        "open": [],
    }
    data["market"] = db.execute(
        "select pairs,books,updates,reconnects from health"
    ).fetchone()
    for name in ("conservative", "balanced", "aggressive"):
        rows = db.execute(
            "select closed,pnl,pair,payload from trials where style=?", (name,)
        ).fetchall()
        complete = [D(r[1]) for r in rows if r[0]]
        data["paper"][name] = dict(
            closed=len(complete),
            wins=sum(x > 0 for x in complete),
            net=str(round(sum(complete, D("0")), 4)),
        )
        for closed, _, pair, payload in rows:
            if not closed:
                p = json.loads(payload)
                data["open"].append(
                    f"{name} {pair} {p['side']} at {p['entry']}, left {p['left']}, SL {p['stop']}, next TP {p['targets'][p['step']]}"
                )
    for name in ("profile_d", "profile_e", "profile_b", "profile_c", "profile_a"):
        data["channels"][name] = dict(
            db.execute(
                "select label,count(*) from samples where source=? and kind='post' group by label",
                (name,),
            )
        )
    data["checks"] = dict(
        db.execute("select status,count(*) from checks group by status")
    )
    return data


def publish(db, owner):
    if "SPOTLAB_VIEW" not in os.environ:
        return
    path = Path(os.environ["SPOTLAB_VIEW"])
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(snapshot(db, owner)))
    tmp.chmod(0o640)
    tmp.replace(path)


def paused():
    return "SPOTLAB_PAUSE" in os.environ and Path(os.environ["SPOTLAB_PAUSE"]).is_file()
