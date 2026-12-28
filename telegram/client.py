"""No account data is logged. Only a random Saved Messages challenge triggers a public quote."""

import asyncio
import getpass
import json
import logging
import os
import re
import secrets
import statistics
import sys
import time
import warnings
from pathlib import Path

from telethon import TelegramClient, errors, events, functions
from telethon.sessions import StringSession

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spotlab

logging.disable(logging.CRITICAL)
warnings.simplefilter("error", getpass.GetPassWarning)


def say(*args):
    print(*args, file=sys.stderr, flush=True)


def paper(book, stamp):
    p = book[1]

    def level(f):
        return format((p * spotlab.D(f)).quantize(spotlab.D(".01")), "f")

    signal = dict(
        channel="practice",
        id="1",
        timestamp=stamp,
        pair="BTCUSDT",
        side="LONG",
        low=level(".999"),
        high=level("1.001"),
        stop=level(".98"),
        target=level("1.04"),
        hours=1,
        leverage="10",
    )
    return spotlab.plan(signal, book, spotlab.D(1000), int(time.time()))


async def measure(client):
    user = await client.get_me()
    phrase = "spotlab " + secrets.token_hex(4)
    queue = asyncio.Queue()

    @client.on(events.NewMessage(chats=[user.id]))
    async def receive(event):
        if event.is_private and event.sender_id == user.id and event.raw_text == phrase:
            queue.put_nowait(
                (event.id, event.date.timestamp(), time.time(), time.perf_counter())
            )

    say(
        "READY. From your PHONE, send this exact text to your own Telegram Saved Messages:"
    )
    say(phrase)
    say("Send it three times, waiting for each result. Timeout: 3 minutes per sample.")
    seen = set()
    while len(seen) < 3:
        mid, stamp, wall, start = await asyncio.wait_for(queue.get(), 180)
        if mid in seen:
            continue
        seen.add(mid)
        age = wall - stamp
        if age < 0:
            say("Timestamp skew detected. Delivery estimate unavailable.")
        else:
            say(
                f"Sample {len(seen)}: approximate Telegram timestamp to handler {max(0, age - 1):.3f}–{age:.3f} s (clock skew possible)"
            )
        try:
            before = time.perf_counter()
            book = await asyncio.to_thread(spotlab.quote, "BTCUSDT")
            after = time.perf_counter()
            paper(book, int(stamp))
            end = time.perf_counter()
            say(
                f"Public quote {(after - before) * 1000:.1f} ms | synthetic plan {(end - after) * 1000:.2f} ms | handler to paper decision {(end - start) * 1000:.1f} ms"
            )
        except Exception as exc:
            say("Paper check failed:", type(exc).__name__)
    say("Finished. No order submitted. Listener disconnecting.")


async def main():
    if os.getuid() == 0:
        sys.exit("Refusing root network client.")
    mode = sys.argv[1]
    cfg = json.loads(sys.stdin.readline())
    if mode == "test":
        if sys.stderr.isatty():
            with open("/dev/tty", "r") as tty:
                say("TTY available.")
        assert (
            paper((spotlab.D(99999), spotlab.D(100000)), int(time.time()))["cap"] == "3"
        )
        say("Isolated client and synthetic plan passed.")
        return
    client = TelegramClient(
        StringSession(cfg.get("session")),
        cfg["api_id"],
        cfg["api_hash"],
        device_model="SpotLab Oracle",
        app_version="0.1",
        connection_retries=1,
        request_retries=1,
        flood_sleep_threshold=0,
        receive_updates=mode != "probe",
    )
    try:
        start = time.perf_counter()
        await client.connect()
        if mode == "probe":
            say(
                f"Cold unauthenticated MTProto connect {(time.perf_counter() - start) * 1000:.1f} ms"
            )
            times = []
            for _ in range(5):
                t = time.perf_counter()
                await client(functions.help.GetNearestDcRequest())
                times.append(round((time.perf_counter() - t) * 1000, 1))
                await asyncio.sleep(0.5)
            say(
                "Unauthenticated Telegram RPC round trips ms:",
                times,
                "median",
                statistics.median(times),
            )
            return
        if not await client.is_user_authorized():
            if mode != "login":
                sys.exit("Session expired. Run login again.")
            phone = getpass.getpass(
                "Phone with country code, e.g. +90... (hidden): "
            ).strip()
            if not re.fullmatch(r"\+[1-9][0-9]{6,14}", phone):
                sys.exit("Invalid international phone format.")
            sent = await client.send_code_request(phone)
            code = getpass.getpass("Telegram login code (hidden): ").strip()
            try:
                await client.sign_in(
                    phone=phone, code=code, phone_code_hash=sent.phone_code_hash
                )
            except errors.SessionPasswordNeededError:
                await client.sign_in(
                    password=getpass.getpass("Telegram two-step password (hidden): ")
                )
        if not await client.get_me():
            sys.exit("Login not confirmed.")
        if mode == "login":
            print(client.session.save(), flush=True)
            say(
                "Authenticated. To start the optional latency test type y, or press Enter to exit."
            )
            with open("/dev/tty", "r") as tty:
                if tty.readline().strip().lower() != "y":
                    return
        await measure(client)
    finally:
        await client.disconnect()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except errors.FloodWaitError as exc:
        sys.exit(
            f"Telegram requested a wait of {exc.seconds} seconds. Do not retry sooner."
        )
    except (KeyboardInterrupt, asyncio.TimeoutError):
        sys.exit("Stopped or timed out. No order submitted.")
    except Exception as exc:
        sys.exit("Telegram helper error: " + type(exc).__name__)
