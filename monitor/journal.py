"""Sanitized audit events for the owner. No captions, raw responses or trade authority."""

import time


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS signal_events(
    id INTEGER PRIMARY KEY AUTOINCREMENT,source TEXT,mid INTEGER,at REAL,
    stage TEXT,detail TEXT,notify INTEGER DEFAULT 0)""")
    db.execute("CREATE INDEX IF NOT EXISTS by_ticket ON signal_events(source,mid,id)")
    db.execute("CREATE INDEX IF NOT EXISTS pending_notice ON signal_events(notify,id)")


def event(db, source, mid, stage, detail, notify=False):
    db.execute(
        "INSERT INTO signal_events(source,mid,at,stage,detail,notify) VALUES(?,?,?,?,?,?)",
        (source, mid, time.time(), stage, str(detail)[:450], int(notify)),
    )


def notice(db):
    row = db.execute(
        """SELECT e.id,t.code,e.mid,e.stage,e.detail,l.detail,t.title FROM signal_events e
        JOIN tracked t USING(source) LEFT JOIN signal_log l USING(source,mid)
        WHERE e.notify=1 AND (t.active=1 OR e.stage IN ('Paper opened','Paper closed')) AND e.at>?
        ORDER BY CASE WHEN e.stage IN ('Paper opened','Paper closed') THEN 0 ELSE 1 END, e.id LIMIT 1""",
        (time.time() - 3600,),
    ).fetchone()
    if not row:
        return {}
    key, code, mid, stage, detail, setup, title = row
    if stage == "Paper opened":
        return dict(
            id=key,
            notice=f"Paper position opened · {title} (C{code})\n{detail}\nSignal #{mid} · simulated fill",
        )
    ai = db.execute(
        "SELECT status FROM interpretations WHERE source=(SELECT source FROM tracked WHERE code=?) AND mid=?",
        (code, mid),
    ).fetchone()
    if ai and stage in ("Gate spot", "Gate perpetual"):
        detail = f"Hermes / verification · {ai[0]}\n" + detail
    return dict(
        id=key,
        notice=f"Paper · C{code} · #{mid}\n{setup or ''}\n{stage} · {detail}\n/signal C{code} {mid}",
    )


def timeline(db, source, mid):
    items = db.execute(
        """SELECT strftime('%H:%M:%S',at,'unixepoch'),stage,detail FROM signal_events
        WHERE source=? AND mid=? ORDER BY id DESC LIMIT 24""",
        (source, mid),
    ).fetchall()
    return [f"{stamp}  {stage} · {detail}" for stamp, stage, detail in reversed(items)]
