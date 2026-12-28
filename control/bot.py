"""Private Telegram commands. Only the authenticated monitor owner's private chat is accepted."""

import json
import os
import socket
import time
import urllib.request
from pathlib import Path

VIEW = Path("/var/lib/spotlab-view/summary.json")
PAUSE = Path("/var/lib/spotlab-control/paused")
HELP = """SpotLab • paper trading
/status  Monitor health
/results  Closed trials after modeled costs
/open  Simulated positions
/channels  Last 30 days
/checks  Entry decisions
/pause  Block new paper entries
/resume  Allow new paper entries
/explain  Send aggregate closed results to free Hermes
No real orders. Never send passwords or keys."""


def allowed(msg, owner, now):
    return (
        type(owner) is int
        and owner > 0
        and msg.get("chat", {}).get("type") == "private"
        and msg["chat"].get("id") == owner
        and msg.get("from", {}).get("id") == owner
        and not msg.get("forward_origin")
        and not msg.get("via_bot")
        and 0 <= now - msg.get("date", 0) <= 120
    )


def explain(paper):
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(65)
        s.connect("/run/spotlab-explain.sock")
        s.sendall(json.dumps(paper).encode() + b"\n")
        output = s.makefile("rb").readline(16000)
        return json.loads(output)["answer"][:3500]


def respond(command, data):
    if command in ("/start", "/help"):
        return HELP
    if command == "/pause":
        PAUSE.touch(mode=0o600, exist_ok=True)
        return "New paper entries paused. Open simulations continue to use their exits."
    if time.time() - data["updated"] > 35:
        return "Monitor snapshot stale. Check the Oracle service."
    if command == "/resume":
        PAUSE.unlink(missing_ok=True)
        return "New paper entries enabled. All signal checks still apply."
    if command == "/status":
        pairs, books, updates, reconnects = data["market"]
        return f"Paper entries {'paused' if PAUSE.exists() else 'enabled'} · {len(data['open'])} open simulations\n{pairs} USDT pairs · {books} fresh books\n{updates} updates · {reconnects} reconnects"
    if command == "/open":
        return "\n".join(data["open"]) or "No open paper positions."
    if command == "/results":
        return "Closed simulations · net USDT\n" + "\n".join(
            f"{k}  {p['net']} · {p['wins']}/{p['closed']} wins"
            for k, p in data["paper"].items()
        )
    if command == "/checks":
        return (
            json.dumps(data["checks"], indent=2)
            if data["checks"]
            else "No public entry checks yet."
        )
    if command == "/channels":
        return "\n".join(
            f"{k} · {sum(v.values())} posts · {v.get('candidate', 0)} candidates"
            for k, v in data["channels"].items()
        )
    if command == "/explain":
        if not any(v["closed"] for v in data["paper"].values()):
            return "No completed simulations to explain yet. No AI request made."
        try:
            return explain(data["paper"])
        except Exception:
            return "Free Hermes unavailable. Use /results."
    return HELP


def api(token, method, payload):
    req = urllib.request.Request(
        "https://api.telegram.org/bot" + token + "/" + method,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=40) as r:
        reply = json.load(r)
    if not reply.get("ok"):
        raise RuntimeError("Bot API error")
    return reply["result"]


def main():
    token = (
        (Path(os.environ["CREDENTIALS_DIRECTORY"]) / "spotlab-bot").read_text().strip()
    )
    offset = 0
    while True:
        try:
            for update in api(
                token,
                "getUpdates",
                dict(timeout=25, offset=offset, allowed_updates=["message"]),
            ):
                offset = update["update_id"] + 1
                msg = update.get("message", {})
                data = json.loads(VIEW.read_text())
                owner = data["owner"]
                if not allowed(msg, owner, time.time()):
                    continue
                cmd = msg.get("text", "").strip()
                if not cmd.startswith("/"):
                    continue
                text = respond(cmd, data)
                api(
                    token,
                    "sendMessage",
                    dict(
                        chat_id=owner,
                        text=text,
                        protect_content=True,
                        link_preview_options={"is_disabled": True},
                    ),
                )
        except Exception as e:
            print("Polling error", type(e).__name__, flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()
