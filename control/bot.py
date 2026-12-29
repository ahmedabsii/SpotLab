"""Private Telegram commands. Only the authenticated monitor owner's private chat is accepted."""

import json
import os
import re
import socket
import sys
import threading
import time
import urllib.request
from decimal import Decimal
from pathlib import Path

# The systemd service uses Python isolated mode. Import only from its admin-owned directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channel_admin
import orders
import preferences
import reviews

VIEW = Path("/var/lib/spotlab-view/summary.json")
PAUSE = Path("/var/lib/spotlab-control/paused")
HELP = """SpotLab • paper trading
/settings  Review budget, channels, risk filters and confirmation settings
/status  Monitor health
/results  Closed trials after modeled costs
/open  Simulated positions
/channels  Tracked channels and stable codes
/validate  Inspect automatic format checks for C1
/examples  Inspect examples for C1 F1
/approve  Confirm one format for automatic paper entries
/disable  Suspend one format or all for C1
/relearn  Revoke approvals and rescan C1
/findchannel  Search your joined broadcast channels by name
/addchannel  Track a joined channel by username or ID
/removechannel  Stop tracking a channel by its C code
/checks  Entry decisions
/pause  Block new paper entries
/resume  Allow new paper entries
/draft <request>  Preview a free Hermes spot draft
/order  Manual paper order examples
/portfolio  Manual paper wallet
/cancel  Clear manual preview
/ask <question>  Send your question and numbered paper stats to free Hermes via Nous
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


# The shared systemd socket accepts one worker at a time. Its last output
# descriptor closes at process exit, after the final JSON line has been sent.
MODEL_SLOT = threading.Lock()


def explain(paper):
    if not MODEL_SLOT.acquire(timeout=3):
        raise TimeoutError("Hermes busy")
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(65)
            s.connect("/run/spotlab-explain.sock")
            s.sendall(json.dumps(paper).encode() + b"\n")
            with s.makefile("rb") as stream:
                output = stream.read(40000)
            return json.loads(output)["answer"][:3500]
    finally:
        # Allow systemd to reap the old instance before the next connect.
        time.sleep(0.5)
        MODEL_SLOT.release()


def ask_payload(question, data):
    # Keep identifiers, the pause flag and free-text position descriptions local.
    channels = [
        dict(
            code=data.get("tracked", {}).get(key, {}).get("code", i),
            posts=sum(counts.values()),
            candidates=counts.get("candidate", 0),
            paper=data["by_channel"][key],
        )
        for i, (key, counts) in enumerate(data["channels"].items(), 1)
    ]
    return dict(
        question=question,
        paper=data["paper"],
        channels=channels,
        latest=data["latest"],
        open_count=len(data["open"]),
    )


def respond(command, data):
    if command in ("/start", "/help"):
        return HELP
    if command == "/pause":
        PAUSE.touch(mode=0o600, exist_ok=True)
        return "New paper entries paused. Open simulations continue to use their exits."
    if not 0 <= time.time() - data["updated"] <= 35:
        return "Monitor snapshot stale. Check the Oracle service."
    parts = command.split(maxsplit=1)
    if parts and parts[0] == "/draft":
        if len(parts) != 2 or not 1 <= len(parts[1]) <= 1000:
            return "Example: /draft Buy 100 USDT of Bitcoin with 2% stop loss and 5% take profit. Sends text to Nous."
        try:
            answer = explain({"draft": parts[1]})
            if not answer.startswith("Hermes · simulation only\n"):
                return answer
            command = answer.split("\n", 1)[1].strip()
            asset, budget, sl, tp = orders.parse(command)
            raw = parts[1].strip()
            if not raw.isascii():
                raise ValueError()
            # Independently bind the asset and ordered percentages to the owner text.
            intent = re.fullmatch(
                r"(?:PLEASE )?BUY (?:([A-Z0-9]{2,15}) (?:WITH |FOR )?[0-9.]+ USDT|[0-9.]+ USDT (?:OF )?([A-Z0-9]{2,15}))[, ]+(?:WITH )?(?:SL|STOP(?: LOSS)?) *:? *[0-9.]+ *(?:%)(?:[, ]+(?:AND )?(?:TP|TARGET|TAKE PROFIT) *:? *[0-9.]+ *%)?[.!]?",
                " ".join(raw.upper().split()),
            )
            if not intent or orders.symbol(intent[1] or intent[2]) != asset:
                raise ValueError()
            if sl is None:
                raise ValueError("Hold requires explicit /order hold")
            # An invented amount or percentage must never reach the preview.
            amounts = [
                Decimal(n)
                for n in re.findall(
                    r"(?<![A-Za-z0-9.,])([0-9]+(?:\.[0-9]+)?)\s*USDT\b", parts[1], re.I
                )
            ]
            percentages = [
                Decimal(n)
                for n in re.findall(r"(?<![0-9.,])([0-9]+(?:\.[0-9]+)?)\s*%", parts[1])
            ]
            if (
                budget is None
                or amounts != [budget]
                or percentages != [sl] + ([tp] if tp else [])
            ):
                raise ValueError()
            return command
        except Exception:
            return "No validated suggestion. Include asset, USDT amount and stop percentage. See /order."
    if parts and parts[0] == "/ask":
        if len(parts) != 2 or not 1 <= len(parts[1].strip()) <= 1000:
            return "Use /ask followed by 1–1000 characters. Your question and paper stats go to Nous. Never send secrets."
        try:
            return explain(ask_payload(parts[1].strip(), data))
        except Exception:
            return "Free Hermes unavailable. Try later or use /results."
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
    if parts and parts[0] == "/channels":
        return channel_admin.listing(command, data)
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


def send(token, owner, text):
    return api(
        token,
        "sendMessage",
        dict(
            chat_id=owner,
            text=text,
            protect_content=True,
            link_preview_options={"is_disabled": True},
        ),
    )


def answer(token, cmd, data, draft=None):
    try:
        response = respond(cmd, data)
        if draft and response.lower().startswith("/order "):
            desk, generation, request = draft
            owner = data["owner"]
            desk.finish_draft(
                generation,
                owner,
                request,
                response,
                lambda body: send(
                    token, owner, "Hermes draft · verify every value\n" + body
                ),
                PAUSE.exists,
            )
        else:
            send(token, data["owner"], response)
    except Exception as e:
        print("Hermes reply failed", type(e).__name__, flush=True)


def dispatch(token, cmd, data, worker, desk=None, request=None):
    # Only the polling thread calls dispatch. Do not queue stale AI requests.
    if cmd.split(maxsplit=1)[0] not in ("/ask", "/explain", "/draft"):
        send(token, data["owner"], respond(cmd, data))
        return worker
    draft = None
    if cmd.split(maxsplit=1)[0] == "/draft" and desk is not None:
        draft = (desk, desk.begin_draft(), request)
    if worker and worker.is_alive():
        send(
            token,
            data["owner"],
            "Hermes is answering another request. Please try again shortly.",
        )
        return worker
    worker = threading.Thread(
        target=answer, args=(token, cmd, data, draft), daemon=True
    )
    worker.start()
    return worker


def menu(token, owner):
    scope = {"type": "chat", "chat_id": owner}
    commands = [
        dict(command="start", description="Show private SpotLab commands"),
        dict(command="help", description="Command guide"),
    ]
    for line in HELP.splitlines():
        if line.startswith("/"):
            commands.append(
                dict(command=line.split()[0][1:], description=line.split("  ", 1)[1])
            )
    if api(token, "getMyCommands", dict(scope=scope)) != commands:
        api(token, "setMyCommands", dict(scope=scope, commands=commands))
    if api(token, "getMyCommands", dict(scope=scope)) != commands:
        raise RuntimeError("Menu verification failed")
    return len(commands)


def register_menu(token):
    for _ in range(3):
        try:
            print(
                "Private menu verified",
                menu(token, json.loads(VIEW.read_text())["owner"]),
                flush=True,
            )
            return
        except Exception as exc:
            print("Private menu unavailable", type(exc).__name__, flush=True)
            time.sleep(30)


def signals():
    db = orders.connect(orders.DB)
    db.execute(
        "CREATE TABLE IF NOT EXISTS signal_budget(day INTEGER PRIMARY KEY,used INTEGER)"
    )
    while True:
        time.sleep(1)
        try:
            owner = json.loads(VIEW.read_text())["owner"]
            cfg = preferences.load(db, owner)
            if PAUSE.exists() or cfg["captions"] != "on" or cfg["reviews"] != "on":
                continue
            day = int(time.time() // 86400)
            row = db.execute(
                "SELECT used FROM signal_budget WHERE day=?", (day,)
            ).fetchone()
            if row and row[0] >= int(cfg["signals"]):
                continue
            job = channel_admin.request(owner, "signal", cfg["sources"])
            if (
                not job.get("signal")
                or preferences.load(db, owner) != cfg
                or PAUSE.exists()
            ):
                continue
            db.execute(
                "INSERT INTO signal_budget VALUES(?,1) ON CONFLICT(day) DO UPDATE SET used=used+1",
                (day,),
            )
            db.commit()
            answer = explain({"signal": job["signal"]})
            if preferences.load(db, owner) == cfg and not PAUSE.exists():
                channel_admin.request(
                    owner,
                    "interpreted",
                    json.dumps(dict(key=job["key"], answer=answer)),
                )
        except Exception:
            time.sleep(3)


def main():
    token = (
        (Path(os.environ["CREDENTIALS_DIRECTORY"]) / "spotlab-bot").read_text().strip()
    )
    threading.Thread(target=register_menu, args=(token,), daemon=True).start()
    desk = orders.Desk(orders.connect(orders.DB), orders.Market())
    threading.Thread(target=orders.watch, args=(orders.DB,), daemon=True).start()
    threading.Thread(
        target=reviews.loop,
        args=(
            desk,
            lambda: json.loads(VIEW.read_text()),
            PAUSE.exists,
            explain,
            lambda owner, body: send(token, owner, body),
        ),
        daemon=True,
    ).start()
    threading.Thread(
        target=channel_admin.training,
        args=(VIEW, explain, lambda owner, text: send(token, owner, text)),
        daemon=True,
    ).start()
    threading.Thread(target=signals, daemon=True).start()
    worker = None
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
                if cmd and desk.handle(
                    owner, msg, lambda body: send(token, owner, body), PAUSE.exists
                ):
                    continue
                if not cmd.startswith("/"):
                    continue
                worker = dispatch(token, cmd, data, worker, desk, msg["message_id"])
        except Exception as e:
            print("Polling error", type(e).__name__, flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()
