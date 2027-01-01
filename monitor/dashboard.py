"""Private channel comparisons. A signal is keyed by receiving channel and post."""

import json
import re
import time
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal as D

PERIODS = {"1": "24h", "7": "7d", "30": "30d", "0": "All time"}
LABELS = {
    "relative_stop": "No exact stop price · publisher specified above or below",
    "ineligible_caption": "Caption ineligible for interpretation",
    "unlisted": "Pair not listed",
    "inactive": "Market inactive",
    "no_uta_margin": "Margin unsupported",
    "borrowing_unavailable": "Borrowing unavailable",
    "outside_range": "Outside entry range",
    "expired": "Entry window expired",
    "book_timeout": "No fresh quote",
    "crossed_exit": "Stop or TP1 reached before entry",
    "paper_busy": "Open position limit reached",
    "pair_busy": "Already holding this pair",
    "capital_reserved": "Capital reserved by existing positions",
    "pair_cooldown": "Pair cooldown",
    "daily_limit": "Hermes daily limit",
    "review": "No approval recorded",
    "withdrawn": "Withdrawn before verification",
    "edited_review": "Edited before entry",
    "monitor_only": "Monitoring only",
    "paper_paused": "Entries paused",
    "restart_cancelled": "Restart cancelled watch",
    "publisher_cancelled": "Publisher cancelled",
    "invalid": "Invalid or missing model response",
    "mismatch": "Model and parser disagreed",
    "unverified": "Could not verify fields",
    "skipped": "Model request skipped",
    "stale_signal": "Signal too old",
    "stale_forward": "Forward too old or undated",
    "size_out_of_bounds": "Order size outside limits",
    "feed_interrupted": "Quote feed disconnected",
}
EXITS = {"stop": "Stop loss", "publisher_exit": "Publisher exit", "timeout": "Timeout"}
PAGE = 8
LIST = 5


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS channel_archive(
        source TEXT,mid INTEGER,received REAL,label TEXT,decision TEXT,
        PRIMARY KEY(source,mid))""")


def archive(db, cut):
    # Save only the minimal outcome before raw timing rows and checks age out.
    db.execute(
        """INSERT OR IGNORE INTO channel_archive
        SELECT l.source,l.mid,s.received,s.label,c.status FROM signal_log l
        JOIN samples s ON s.source=l.source AND s.message=l.mid AND s.kind='post'
        LEFT JOIN checks c ON c.source=l.source AND c.message=l.mid
        WHERE l.origin='live' AND s.received<?""",
        (cut,),
    )


def moment(at):
    return time.strftime("%d %b %Y %H:%M", time.gmtime(at))


def result_text(state, closed, reason, price, pnl):
    stop = state["stop"]
    original = state.get("original_stop", stop)
    line = f"{state['side']} · TP{state['goal'] + 1} · {state.get('venue', 'paper')} · entry {state['entry']} · SL {original}"
    if D(original) != D(stop):
        line += f" → {stop}"
    if closed is None:
        return line + "\nOpen"
    tag = EXITS.get(reason, reason or "Closed")
    if reason == "stop" and D(original) != D(stop):
        tag = "Adjusted stop"
    return (
        line
        + f"\n{moment(closed)} UTC · {tag} at {price or 'unknown'} · {D(pnl):+.4f} USDT"
    )


def trade_detail(db, src, mid):
    row = db.execute(
        """SELECT t.payload,t.closed,f.reason,f.price,t.pnl
        FROM trials t LEFT JOIN fills f ON f.rowid=(SELECT rowid FROM fills
        WHERE source=t.source AND message=t.message AND style=t.style ORDER BY at DESC,rowid DESC LIMIT 1)
        WHERE t.source=? AND t.message=? AND json_extract(t.payload,'$.primary')=1""",
        (src, mid),
    ).fetchone()
    if not row:
        return ""
    return result_text(json.loads(row[0]), *row[1:])


@dataclass
class Call:
    mid: int
    at: float
    pair: str
    kind: str
    why: str = ""
    pnl: D = D(0)
    detail: str = ""


def calls(pipe, now, days, code):
    pending = set(pipe.waiting)
    for jobs in (pipe.jobs.pending, pipe.jobs.reviews):
        pending.update(
            (src, m.id) for src, m, start, _ in jobs.values() if now - start <= 90
        )
    cutoff = now - 86400 * days if days else 0
    rows = pipe.db.execute(
        """SELECT t.code,l.source,l.mid,l.detail,l.verdict,
        COALESCE(s.received,a.received,p.opened,i.stamp,c.stamp,
         (SELECT at FROM signal_events e WHERE e.source=l.source AND e.mid=l.mid ORDER BY id LIMIT 1)) AS seen,
        COALESCE(s.label,a.label),COALESCE(c.status,a.decision,(SELECT e.detail FROM signal_events e WHERE e.source=l.source AND e.mid=l.mid AND e.stage='Routing' ORDER BY id DESC LIMIT 1)),i.status,
        p.pair,p.payload,p.closed,p.pnl,f.reason,f.price
        FROM tracked t JOIN signal_log l ON t.source=l.source AND l.origin='live'
        LEFT JOIN samples s ON s.source=l.source AND s.message=l.mid AND s.kind='post'
        LEFT JOIN channel_archive a ON a.source=l.source AND a.mid=l.mid
        LEFT JOIN interpretations i ON i.source=l.source AND i.mid=l.mid
        LEFT JOIN checks c ON c.source=l.source AND c.message=l.mid
        LEFT JOIN trials p ON p.source=l.source AND p.message=l.mid AND json_extract(p.payload,'$.primary')=1
        LEFT JOIN fills f ON f.rowid=(SELECT rowid FROM fills
          WHERE source=p.source AND message=p.message AND style=p.style ORDER BY at DESC,rowid DESC LIMIT 1)
        WHERE t.active=1 AND (?=0 OR t.code=?) AND seen BETWEEN ? AND ?
        ORDER BY seen DESC,l.mid DESC""",
        (code, code, cutoff, now),
    )
    for (
        n,
        src,
        mid,
        detail,
        verdict,
        at,
        label,
        decision,
        ai,
        pair,
        raw,
        closed,
        pnl,
        exit_type,
        price,
    ) in rows:
        if raw:
            trade = result_text(json.loads(raw), closed, exit_type, price, pnl)
            yield (
                n,
                Call(
                    mid,
                    at,
                    pair,
                    "closed" if closed is not None else "open",
                    exit_type or "",
                    D(pnl),
                    trade,
                ),
            )
            continue
        pair = detail.split()[0] if detail else "Unparsed"
        if ai == "duplicate_origin" or decision == "paper_duplicate":
            yield n, Call(mid, at, pair, "excluded", "Duplicate")
        elif (src, mid) in pending:
            yield n, Call(mid, at, pair, "pending", decision or ai or "Hermes queue")
        elif (
            decision
            or ai in ("verified", "review")
            or label in ("candidate", "instrument_blocked", "monitor_only")
        ):
            reason = decision or ai or "No completed check"
            if not decision and ai == "expired":
                reason = "Interpretation timed out"
            if not decision and ai == "verified":
                reason = "No entry decision recorded"
            yield (
                n,
                Call(
                    mid,
                    at,
                    pair,
                    "missed",
                    LABELS.get(reason, reason.replace("_", " ")),
                ),
            )
        else:
            cause = ai or verdict or label or "Unknown"
            yield (
                n,
                Call(
                    mid,
                    at,
                    pair,
                    "excluded",
                    LABELS.get(cause, cause.replace("_", " ")),
                ),
            )


def stats(items):
    count = Counter(c.kind for c in items)
    closed = [c for c in items if c.kind == "closed"]
    n = len(closed)
    wins = sum(c.pnl > 0 for c in closed)
    losses = sum(c.pnl < 0 for c in closed)
    return dict(
        signals=len(items) - count["excluded"],
        excluded=count["excluded"],
        pending=count["pending"],
        missed=count["missed"],
        opened=n + count["open"],
        active=count["open"],
        closed=n,
        stops=sum(c.why == "stop" for c in closed),
        wins=wins,
        losses=losses,
        flat=n - wins - losses,
        winrate=f"{100 * wins / n:.1f}%" if n else "—",
        net=sum((c.pnl for c in closed), D(0)),
    )


def missed_reasons(items, limit):
    counts = Counter(c.why for c in items if c.kind == "missed")
    result = [f"{v} × {reason}" for reason, v in counts.most_common(limit)]
    if len(counts) > limit:
        result.append(f"+{len(counts) - limit} more reasons · see Missed")
    return result


def comparison(name, items):
    s = stats(items)
    return (
        f"{name}\nCalls {s['signals']} · {s['opened']} entered · {s['missed']} missed · {s['pending']} pending\n"
        f"{s['closed']} closed · {s['stops']} SL · {s['winrate']} win rate · {s['net']:+.4f} USDT"
    )


def panel(pipe, arg, now=None):
    match = re.fullmatch(
        r"(0|1|7|30) (0|[1-9][0-9]{0,8}) (summary|missed|stops|trades|excluded|pending) ([1-9][0-9]{0,6})",
        arg,
    )
    if not match:
        return {"message": "Try /dashboard or /dashboard C1."}
    days, number, view, page = match.groups()
    code, page = int(number), int(page)
    channels = {
        n: title
        for n, title in pipe.db.execute(
            "SELECT code,title FROM tracked WHERE active=1 ORDER BY code"
        )
    }
    if not channels:
        return {"message": "No monitored channels. Use /addchannel."}
    if code and code not in channels:
        return {"message": "Channel no longer tracked. Use /dashboard."}
    groups = {n: [] for n in channels}
    for n, c in calls(pipe, now or time.time(), int(days), code):
        groups[n].append(c)

    def button(title, n=code, section=view, index=1, window=days):
        return dict(text=title, callback_data=f"dash {window} {n} {section} {index}")

    keys = [
        [
            button(("✓ " if w == days else "") + label, window=w)
            for w, label in PERIODS.items()
        ]
    ]
    lines = [f"Paper · {PERIODS[days]} · by signal receipt"]

    def paginate(total, size):
        pages = max(1, (total + size - 1) // size)
        current = min(page, pages)
        lines.append(f"Page {current}/{pages}")
        nav = []
        if current > 1:
            nav.append(button("‹ Previous", index=current - 1))
        if current < pages:
            nav.append(button("Next ›", index=current + 1))
        if nav:
            keys.append(nav)
        return slice((current - 1) * size, current * size)

    if not code:
        all_items = [item for group in groups.values() for item in group]
        lines.append(comparison("All tracked channels", all_items))
        reasons = missed_reasons(all_items, 4)
        if reasons:
            lines += ["Top missed reasons", *reasons]
        lines.append("")
        visible = list(channels)[paginate(len(channels), PAGE)]
        buttons = []
        for n in visible:
            title = channels[n][:28]
            if groups[n]:
                lines.append(comparison(f"C{n} · {title}", groups[n]))
            else:
                lines.append(f"C{n} · {title} · No recorded calls")
            buttons.append(button(f"C{n} · {title[:14]}", n, "summary"))
        keys.extend(buttons[i : i + 2] for i in range(0, len(buttons), 2))
        lines.append(
            "SL counts stop exits. Win rate uses closed trades. Tap a channel for missed reasons."
        )
        keys.append([button("Refresh", index=page)])
    else:
        items = groups[code]
        title = f"C{code} · {channels[code][:48]}"
        s = stats(items)
        if view == "summary":
            lines += [
                comparison(title, items),
                f"{s['active']} open · {s['excluded']} excluded",
                f"Wins {s['wins']} · Losses {s['losses']} · Flat {s['flat']}",
                "Exits",
            ]
            exits = Counter(c.why for c in items if c.kind == "closed")
            lines.append(
                " · ".join(f"{EXITS.get(r, r)} {v}" for r, v in exits.most_common())
                or "No closed trades"
            )
            lines.append("Missed entries")
            reasons = missed_reasons(items, 12)
            lines.extend(reasons)
            if not reasons:
                lines.append("None recorded")
            lines.append(
                "Live signals only. Adjusted stops can lock in profit. Net includes modeled costs."
            )
            keys.extend(
                [
                    [
                        button(f"Missed · {s['missed']}", code, "missed"),
                        button(f"Stops · {s['stops']}", code, "stops"),
                    ],
                    [
                        button("Trades", code, "trades"),
                        button("Pending", code, "pending"),
                        button("Excluded", code, "excluded"),
                    ],
                ]
            )
        else:
            lines.append(f"{title} · {view.title()}")
            selected = [
                c
                for c in items
                if c.kind == view
                or (view == "trades" and c.kind in ("open", "closed"))
                or (view == "stops" and c.kind == "closed" and c.why == "stop")
            ]
            subset = selected[paginate(len(selected), LIST)]
            if not subset:
                lines.append("No matching records")
            links = []
            for c in subset:
                lines.append(
                    f"#{c.mid} · {c.pair} · {moment(c.at)} UTC\n{c.detail or c.why}"
                )
                links.append(
                    dict(text=f"#{c.mid}", callback_data=f"trace C{code} {c.mid}")
                )
            if links:
                keys.append(links)
            keys.append([button("‹ Channel summary", code, "summary")])
        keys.append(
            [
                button(
                    "‹ Compare channels",
                    0,
                    "summary",
                    list(channels).index(code) // PAGE + 1,
                ),
                button("Refresh", index=page),
            ]
        )
    return dict(message="\n".join(lines), keyboard=keys)
