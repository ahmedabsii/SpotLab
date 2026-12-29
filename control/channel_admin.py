"""Narrow controller client. No access to Telegram user sessions or signal storage."""

import json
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
        mode = f"/validate C{code}"
        lines.append(
            f"C{code} {name} · {sum(counts.values())} posts · {counts.get('candidate', 0)} candidates · {mode}"
        )
    if page < pages:
        lines.append(f"More · /channels {page + 1}")
    lines.append("/findchannel name · /addchannel @username · /removechannel C1")
    return "\n".join(lines)


def training(view, explain, send):
    while True:
        try:
            data = json.loads(view.read_text())
            if 0 <= time.time() - data["updated"] < 25:
                owner = data["owner"]
                job = request(owner, "training", "")
                if "notice" in job:
                    send(owner, job["notice"])
                if "layout" in job:
                    answer = explain(dict(layout=job["layout"]))
                    verdict = (
                        answer.removeprefix("Hermes · simulation only\n")
                        .strip()
                        .lower()
                    )
                    if verdict in ("pass", "reject"):
                        request(owner, "assessed", str(job["fid"]) + " " + verdict)
        except Exception as exc:
            print("Training check unavailable", type(exc).__name__, flush=True)
        time.sleep(15)
