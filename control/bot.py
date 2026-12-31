"""Private Telegram commands. Only the authenticated monitor owner's private chat is accepted."""

import json
import os
import re
import socket
import sys
import threading
import time
import urllib.error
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
/dashboard  Compare channels, missed entries, stop exits and net results
/mode  Select a full exit at TP1, TP2 or TP3
/leverage  Choose the maximum paper exposure, 3x or 10x
/protection  Keep fixed stops or step them up at earlier targets
/performance  Compare single-target strategies after modeled costs
/settings  Review budget, channels, risk filters and confirmation settings
/usage  Daily signal checks and remaining local allowance
/status  Monitor health
/results  Closed trials after modeled costs
/open  Open channel trades and manual holdings
/channels  Tracked channels and stable codes
/signals  Browse signals by channel and tap a number for its history
/signal  See one decision timeline with /signal C1 123
/validate  Show C1 live verification results
/approve  Enable automatic paper entries for C1
/disable  Stop automatic paper entries for C1
/backtest  Study up to 200 past posts for C1 without AI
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
        return f"Paper entries globally {'paused' if PAUSE.exists() else 'enabled'} · {len(data['open'])} open channel simulations\n{pairs} Gate spot USDT pairs · {books} fresh books\n{updates} updates · {reconnects} reconnects"
    if command == "/open":
        return "Gate spot · channel paper positions\n" + (
            "\n".join(data["open"]) or "No open channel positions."
        )
    if command in ("/results", "/performance"):
        primary = data.get("primary", dict(net="0", wins=0, closed=0))
        return (
            f"Selected modes · {primary['net']} USDT · {primary['wins']}/{primary['closed']} wins\nSingle-target comparisons · net USDT\n"
            + "\n".join(
                f"{k}  {p['net']} · {p['wins']}/{p['closed']} wins"
                for k, p in data["paper"].items()
            )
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


def send(token, owner, text, keyboard=None):
    if "Reply yes to this message within " in text:
        keyboard = [
            [
                dict(text="Confirm", callback_data="yes"),
                dict(text="Cancel", callback_data="no"),
            ]
        ]
    extra = {"reply_markup": {"inline_keyboard": keyboard}} if keyboard else {}
    return api(
        token,
        "sendMessage",
        dict(
            chat_id=owner,
            text=text,
            **extra,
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


def signals(desk, token):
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
                reason = (
                    "paused"
                    if PAUSE.exists()
                    else "captions_off"
                    if cfg["captions"] != "on"
                    else "reviews_off"
                )
                channel_admin.request(owner, "signal_blocked", reason)
                continue
            day = int(time.time() // 86400)
            row = db.execute(
                "SELECT used FROM signal_budget WHERE day=?", (day,)
            ).fetchone()
            if (row[0] if row else 0) >= int(cfg["signals"]):
                channel_admin.request(owner, "signal_blocked", "daily_limit")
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
            generation = desk.generation
            answer = explain({"signal": job["signal"]})
            if preferences.load(db, owner) == cfg and not PAUSE.exists():
                result = channel_admin.request(
                    owner,
                    "interpreted",
                    json.dumps(dict(key=job["key"], answer=answer)),
                )
                if result.get("review"):
                    desk.offer_signal(
                        owner,
                        result,
                        lambda body: send(token, owner, body),
                        cfg,
                        generation,
                    )
        except Exception:
            time.sleep(3)


def usage(db, owner):
    cfg = preferences.load(db, owner)
    limit = int(cfg["signals"])
    row = db.execute(
        "SELECT used FROM signal_budget WHERE day=?", (int(time.time() // 86400),)
    ).fetchone()
    used = row[0] if row else 0
    return (
        f"Signal checks today · {used} used · {max(0, limit - used)} of {limit} left. Resets at 00:00 UTC.\n"
        "Local limit only. Nous token balance is unavailable. /ask, drafts and analysis reviews are separate. No AI used for this reply."
    )


def account(db, owner, cmd, data):
    if cmd == "/usage" or re.match(
        r"(?i)^/ask\s+.*(?:\b(?:usage|quota)\b|(?:free|remaining|hermes|nous).*\b(?:tokens?|credits?)\b|\b(?:tokens?|credits?) (?:left|remaining)\b)",
        cmd,
    ):
        return usage(db, owner)
    if cmd not in ("/open", "/results", "/status"):
        return None
    current = orders.positions(db, owner)
    text = respond(cmd, data)
    if cmd == "/open":
        return text + "\n\n" + orders.portfolio(db, owner)
    if cmd == "/status":
        count = sum(1 for c in data.get("tracked", {}).values() if c.get("automatic"))
        return (
            text
            + f"\n{data.get('mode', '')}\n{len(current)} manual holdings · {count} channels approved for paper automation"
        )
    closed = [
        Decimal(row[0])
        for row in db.execute(
            "SELECT net FROM manual WHERE owner=? AND closed IS NOT NULL", (owner,)
        )
    ]
    return (
        text
        + f"\n\nManual paper wallet · {len(closed)} closed · {sum(closed, Decimal(0)):.4f} USDT realized · {len(current)} open. See /portfolio."
    )


def callback(token, query, owner, desk):
    message = query.get("message") or {}
    chat = message.get("chat") or {}
    if (
        query.get("from", {}).get("id") != owner
        or chat.get("id") != owner
        or chat.get("type") != "private"
    ):
        return
    action = query.get("data", "")
    mid = message.get("message_id")
    if not mid:
        return
    api(token, "answerCallbackQuery", dict(callback_query_id=query["id"]))
    if action in ("yes", "no"):
        with desk.lock:
            if not desk.pending or desk.pending[:2] != (owner, mid):
                send(
                    token,
                    owner,
                    "That preview is no longer active. Use the most recent preview.",
                )
                return
            msg = dict(
                text=action, message_id=mid, reply_to_message=dict(message_id=mid)
            )
            desk._handle(
                owner, msg, lambda body: send(token, owner, body), PAUSE.exists
            )
        return
    if action.startswith("dash ") and len(action) <= 64:
        show_dashboard(token, owner, action[5:], mid)
        return
    if re.fullmatch(r"signals C[1-9][0-9]{0,8}(?: [1-9][0-9]{0,5})?", action):
        signal_page(token, owner, action.split(" ", 1)[1], mid)
        return
    if re.fullmatch(r"trace C[1-9][0-9]{0,8} [1-9][0-9]{0,10}", action):
        send(
            token,
            owner,
            channel_admin.request(owner, "signal_info", action[6:])["message"],
        )
        return
    if action == "channels_for_signals":
        picker(token, owner, "/signals", json.loads(VIEW.read_text()))
        return
    if action in ("performance", "mode", "protection", "leverage"):
        picker(token, owner, "/" + action, json.loads(VIEW.read_text()))
        return
    if re.fullmatch(
        r"(?:(?:validate|approve|disable|backtest|removechannel) C[1-9][0-9]{0,8}|mode tp[123]|leverage (?:3|10)x|protection (?:on|off))",
        action,
    ):
        desk.handle(
            owner,
            dict(text="/" + action, message_id=mid),
            lambda body: send(token, owner, body),
            PAUSE.exists,
        )


def signal_page(token, owner, arg, mid=None):
    page = channel_admin.request(owner, "signals", arg)
    text = page["message"]
    buttons = []
    if "page" in page:
        code, n, last = page["code"], page["page"], page["pages"]
        for label, index in [("‹ Previous", n - 1), ("Next ›", n + 1)]:
            if 1 <= index <= last:
                buttons.append(
                    dict(text=label, callback_data=f"signals C{code} {index}")
                )
    keyboard = ([buttons] if buttons else []) + [
        [dict(text="Choose channel", callback_data="channels_for_signals")]
    ]
    if page.get("ids"):
        keyboard.insert(
            0,
            [
                dict(text=f"#{num}", callback_data=f"trace C{code} {num}")
                for num in page["ids"]
            ],
        )
    if mid:
        try:
            return api(
                token,
                "editMessageText",
                dict(
                    chat_id=owner,
                    message_id=mid,
                    text=text,
                    reply_markup=dict(inline_keyboard=keyboard),
                ),
            )
        except (OSError, ValueError, RuntimeError):
            pass
    return send(token, owner, text, keyboard)


def show_dashboard(token, owner, arg, mid=None):
    page = channel_admin.request(owner, "dashboard", arg)
    text = page["message"]
    keys = page.get("keyboard")
    if mid and keys:
        try:
            return api(
                token,
                "editMessageText",
                dict(
                    chat_id=owner,
                    message_id=mid,
                    text=text,
                    reply_markup=dict(inline_keyboard=keys),
                ),
            )
        except urllib.error.HTTPError as exc:
            if exc.code == 400 and b"message is not modified" in exc.read(2048).lower():
                return
        except (OSError, ValueError, RuntimeError):
            pass
    return send(token, owner, text, keys)


def picker(token, owner, cmd, data):
    if cmd.split(" ", 1)[0] == "/dashboard":
        match = re.fullmatch(r"/dashboard(?: [Cc]([1-9][0-9]{0,8}))?", cmd)
        if match:
            show_dashboard(token, owner, f"30 {match[1] or '0'} summary 1")
        else:
            send(token, owner, "Use /dashboard or /dashboard C1.")
        return True
    if cmd == "/signal" or cmd.startswith("/signal "):
        send(
            token,
            owner,
            channel_admin.request(owner, "signal_info", cmd[7:].strip())["message"],
        )
        return True
    if cmd.startswith("/signals "):
        signal_page(token, owner, cmd.split(" ", 1)[1])
        return True
    if cmd == "/performance":
        send(
            token,
            owner,
            respond(cmd, data),
            [[dict(text="Compare channels", callback_data="dash 30 0 summary 1")]],
        )
        return True
    choices = {
        "/mode": [
            ("tp1", "Conservative · TP1"),
            ("tp2", "Balanced · TP2"),
            ("tp3", "Aggressive · TP3"),
        ],
        "/leverage": [
            ("3x", "Standard · up to 3×"),
            ("10x", "Higher risk · up to 10×"),
        ],
        "/protection": [("off", "Keep original stop"), ("on", "Step at TP1 and TP2")],
    }
    if cmd in choices:
        op = cmd[1:]
        info = channel_admin.request(owner, op, "")
        if "settings" not in info:
            send(token, owner, info["message"])
            return True
        buttons = [
            [
                dict(
                    text=("✓ " if v == info["settings"][op] else "") + label,
                    callback_data=op + " " + v,
                )
            ]
            for v, label in choices[cmd]
        ]
        if cmd == "/mode":
            buttons.extend(
                [
                    [
                        dict(text="Leverage cap", callback_data="leverage"),
                        dict(text="Stop protection", callback_data="protection"),
                    ],
                    [dict(text="Compare performance", callback_data="performance")],
                ]
            )
        hint = {
            "/mode": "Close 100% at one target. Missing levels need approval.",
            "/leverage": "Use the lower signal limit and cap. Risk sizing can reduce exposure further. 10× has higher risk. Liquidation is not modeled.",
            "/protection": "At TP1 move the stop to entry. At TP2 move it to TP1. Fees and gaps can still cause a loss.",
        }
        send(
            token,
            owner,
            "Channel paper trades · "
            + info["message"]
            + "\n"
            + hint[cmd]
            + "\nChanges apply to new trades only.",
            buttons,
        )
        return True
    if cmd not in (
        "/signals",
        "/validate",
        "/approve",
        "/disable",
        "/backtest",
        "/removechannel",
    ):
        return False
    options = [
        dict(
            text=f"C{v['code']} · {v['title'][:35]}",
            callback_data=cmd[1:] + f" C{v['code']}",
        )
        for v in data.get("tracked", {}).values()
    ]
    if not options:
        send(token, owner, "No active channels. Use /addchannel.")
    else:
        send(
            token,
            owner,
            f"Choose a channel for {cmd} or type {cmd} C1.",
            [[b] for b in options[:30]],
        )
    return True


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
        target=channel_admin.notices,
        args=(VIEW, lambda owner, text: send(token, owner, text)),
        daemon=True,
    ).start()
    desk.db.execute(
        "CREATE TABLE IF NOT EXISTS signal_budget(day INTEGER PRIMARY KEY,used INTEGER)"
    )
    threading.Thread(target=signals, args=(desk, token), daemon=True).start()
    worker = None
    offset = 0
    while True:
        try:
            for update in api(
                token,
                "getUpdates",
                dict(
                    timeout=25,
                    offset=offset,
                    allowed_updates=["message", "callback_query"],
                ),
            ):
                offset = update["update_id"] + 1
                msg = update.get("message", {})
                data = json.loads(VIEW.read_text())
                owner = data["owner"]
                if "callback_query" in update:
                    callback(token, update["callback_query"], owner, desk)
                    continue
                if not allowed(msg, owner, time.time()):
                    continue
                cmd = msg.get("text", "").strip()
                if not cmd:
                    continue
                if cmd.startswith("/"):
                    parts = cmd.split(maxsplit=1)
                    cmd = " ".join([parts[0].lower(), *parts[1:]])
                    if parts[0].lower() == "/examples":
                        cmd = "/validate" + (
                            " " + parts[1].split()[0] if len(parts) > 1 else ""
                        )
                    msg = dict(msg, text=cmd)
                if picker(token, owner, cmd, data):
                    continue
                local = account(desk.db, owner, cmd, data)
                if local:
                    send(token, owner, local)
                    continue
                if cmd and desk.handle(
                    owner, msg, lambda body: send(token, owner, body), PAUSE.exists
                ):
                    continue
                if not cmd.startswith("/"):
                    send(
                        token,
                        owner,
                        "Use /ask followed by a question for Hermes, /usage for local limits or /help for commands. No text sent to AI.",
                    )
                    continue
                worker = dispatch(token, cmd, data, worker, desk, msg["message_id"])
        except Exception as e:
            print("Polling error", type(e).__name__, flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()
