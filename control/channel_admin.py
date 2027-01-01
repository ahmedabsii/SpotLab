"""Narrow controller client. No access to Telegram user sessions or signal storage."""

import json
import re
import socket
import time
from pathlib import Path

VIEW = Path("/var/lib/spotlab-view/summary.json")


def request(owner, op, arg):
    try:
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(28)
            sock.connect(str(VIEW.with_name("channels.sock")))
            sock.sendall(
                json.dumps(
                    dict(owner=owner, op=op, arg=arg), ensure_ascii=False
                ).encode()
                + b"\n"
            )
            return json.loads(sock.makefile("rb").readline(16384))
    except (ValueError, OSError):
        return {
            "message": "Channel manager unavailable. Check /channels before retrying."
        }


def valid_selection(value):
    if value == "all":
        return True
    try:
        rows = json.loads(VIEW.read_text())["tracked"]
        return set(value.split(",")) <= {f"c{r['code']}" for r in rows.values()}
    except (KeyError, OSError, ValueError):
        return False


def listing(cmd, data):
    parts = cmd.split()
    if len(parts) > 1 and (
        len(parts) != 2
        or not parts[1].isascii()
        or not parts[1].isdigit()
        or len(parts[1]) > 6
    ):
        return "Use /channels or /channels 2."
    page = int(parts[1]) if len(parts) > 1 else 1
    total = len(data["channels"])
    pages = max(1, (total + 11) // 12)
    if not 1 <= page <= pages:
        return f"Choose a page from 1 to {pages}."
    lines = [f"{total} tracked · posts in 30 days · page {page}/{pages}"]
    for i, (key, counts) in enumerate(data["channels"].items(), 1):
        if (i - 1) // 12 != page - 1:
            continue
        meta = data.get("tracked", {}).get(key, {})
        code = meta.get("code", i)
        name = meta.get("title", key)
        mode = (
            "paper enabled" if meta.get("automatic") else "monitoring only"
        ) + f" · /validate C{code}"
        lines.append(
            f"C{code} {name} · {sum(counts.values())} posts · {counts.get('candidate', 0)} candidates · {mode}"
        )
    if page < pages:
        lines.append(f"More · /channels {page + 1}")
    lines.append("/findchannel name · /addchannel @username · /removechannel C1")
    return "\n".join(lines)


def notices(view, send):
    while True:
        try:
            data = json.loads(view.read_text())
            if 0 <= time.time() - data["updated"] < 25:
                owner = data["owner"]
                job = request(owner, "notice", "")
                if "notice" in job:
                    send(owner, job["notice"])
                    if job.get("id"):
                        request(owner, "ack_notice", str(job["id"]))
        except Exception as exc:
            print("Backtest notification unavailable", type(exc).__name__, flush=True)
        time.sleep(4)


def button(label, action):
    return dict(text=label, callback_data=action)


def channels(data, page=1):
    entries = sorted(data.get("tracked", {}).values(), key=lambda r: r["code"])
    pages = max(1, (len(entries) + 9) // 10)
    page = min(max(page, 1), pages)
    rows = [[button("＋ Add channel", "go addchannel")]]
    for row in entries[(page - 1) * 10 : page * 10]:
        mode = "🟢 Enabled" if row.get("automatic") else "⚪ Disabled"
        rows.append(
            [button(f"{mode} · {row['title'][:36]}", f"channel C{row['code']}")]
        )
    nav = [
        button(label, f"channels {n}")
        for label, n in [("‹ Previous", page - 1), ("Next ›", page + 1)]
        if 1 <= n <= pages
    ]
    if nav:
        rows.append(nav)
    return (
        f"My channels · {len(entries)} · {page}/{pages}\nPaper entries · disabled channels still receive posts.",
        rows,
    )


def search(owner, query):
    result = request(owner, "findchannel", query)
    matches = result.get("matches", [])
    rows = []
    for item in matches:
        title = item["title"][:32]
        if item["username"]:
            title += " @" + item["username"][:18]
        if item["code"]:
            rows.append([button("Tracked · " + title, f"channel C{item['code']}")])
        else:
            rows.append([button("Add · " + title, "addchannel " + item["peer"])])
    rows.append(
        [button("Search again", "go addchannel"), button("My channels", "go channels")]
    )
    return (
        "Joined channels · select one to review" if matches else result["message"]
    ), rows


def panel(data, code):
    record = next(
        (r for r in data["tracked"].values() if f"C{r['code']}" == code), None
    )
    if not record:
        return "Channel no longer tracked.", [[button("My channels", "go channels")]]
    on = record["automatic"]
    title = (
        record["title"]
        + " · "
        + (
            "🟢 Paper entries enabled"
            if on
            else "⚪ Paper entries disabled · monitoring only"
        )
    )
    return title, [
        [
            button("Performance", f"dash 30 {code[1:]} summary 1"),
            button("Signals", f"signals {code}"),
        ],
        [
            button("Verification", "validate " + code),
            button("Backtest", "backtest " + code),
        ],
        [
            button(
                "Pause entries" if on else "Enable paper entries",
                ("disable " if on else "approve ") + code,
            ),
            button("Remove", "removechannel " + code),
        ],
        [button("‹ My channels", "go channels")],
    ]


def recent(owner, question, data):
    text = question.casefold()
    if not re.search(
        r"\b(signal|signals|trade|trades|position|entry)\b", text
    ) or not re.search(r"\b(recent|latest|last|happened|missed|why|today)\b", text):
        return
    codes = []
    for item in data.get("tracked", {}).values():
        name = re.sub(r"\s+signals?\b.*$", "", item["title"].casefold()).strip()
        code = f"C{item['code']}"
        if re.search(r"\b" + code.lower() + r"\b", text) or (
            name and re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text)
        ):
            codes.append(code)
    if len(codes) != 1:
        return
    page = request(owner, "signals", codes[0])
    if not page.get("ids"):
        return page["message"]
    return (
        "Latest live signal · local record\n"
        + request(owner, "signal_info", f"{codes[0]} {page['ids'][0]}")["message"]
    )
