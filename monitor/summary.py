"""Atomic export of statistics and short-lived filtered review candidates."""

import json
import os
import time
from decimal import Decimal as D
from pathlib import Path

from paper import describe, policy

PROFILES = ("profile_d", "profile_e", "profile_b", "profile_c", "profile_a")


def totals(values):
    return dict(
        closed=len(values),
        wins=sum(x > 0 for x in values),
        net=str(round(sum(values, D("0")), 4)),
    )


def snapshot(db, owner):
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='tracked'"
    ).fetchone():
        profiles = {
            source: dict(code=code, title=title, automatic=bool(auto))
            for source, code, title, auto in db.execute(
                "SELECT source,code,title,enabled FROM tracked LEFT JOIN consent USING(source) WHERE active=1 ORDER BY code"
            )
        }
    else:
        profiles = {
            name: dict(code=i, title=name) for i, name in enumerate(PROFILES, 1)
        }
    data = {
        "tracked": profiles,
        "owner": owner,
        "updated": int(time.time()),
        "paper": {},
        "channels": {},
        "open": [],
        "by_channel": {key: {} for key in profiles},
        "latest": {},
    }
    data["mode"] = describe(policy(db))
    primary = []
    data["market"] = db.execute(
        "select pairs,books,updates,reconnects from health"
    ).fetchone()
    for name in ("conservative", "balanced", "aggressive"):
        rows = db.execute(
            "select closed,pnl,pair,payload,source,message from trials where style=?",
            (name,),
        ).fetchall()
        complete = [
            r for r in rows if r[0] is not None and "primary" in json.loads(r[3])
        ]
        primary.extend(D(r[1]) for r in complete if json.loads(r[3])["primary"])
        data["paper"][name] = totals([D(r[1]) for r in complete])
        for key in profiles:
            data["by_channel"][key][name] = totals(
                [D(r[1]) for r in complete if r[4] == key]
            )
        if complete:
            _, pnl, _, _, source, mid = max(complete, key=lambda r: r[0])
            fill = db.execute(
                "SELECT reason FROM fills WHERE source=? AND message=? AND style=? ORDER BY at DESC,rowid DESC LIMIT 1",
                (source, mid, name),
            ).fetchone()
            if fill:
                data["latest"][name] = dict(reason=fill[0], net=str(round(D(pnl), 4)))
        for closed, _, pair, payload, _, _ in rows:
            if not closed:
                p = json.loads(payload)
                if not p.get("primary", True):
                    continue
                if "goal" in p:
                    data["open"].append(
                        f"{pair} {p['side']} · {'perpetual' if p.get('perpetual') else 'spot'} · TP{p['goal'] + 1} at {p['targets'][p['goal']]} · SL {p['stop']} · entry {p['entry']} · qty {p['left']} · stepped stop {p['policy']['protection']} · cap {p['ceiling']}× · exposure {D(p['exposure']):.4f}×"
                    )
                    continue
                data["open"].append(
                    f"{name} {pair} {p['side']} at {p['entry']}, left {p['left']}, SL {p['stop']}, next TP {p['targets'][p['step']]}"
                )
    data["primary"] = totals(primary)
    for name in profiles:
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


def publish(db, owner, leads=None):
    if "SPOTLAB_VIEW" not in os.environ:
        return
    path = Path(os.environ["SPOTLAB_VIEW"])
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(snapshot(db, owner), reviews=leads or [])))
    tmp.chmod(0o640)
    tmp.replace(path)


def paused():
    return "SPOTLAB_PAUSE" in os.environ and Path(os.environ["SPOTLAB_PAUSE"]).is_file()
