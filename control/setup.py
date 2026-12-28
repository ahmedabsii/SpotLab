#!/usr/bin/python3 -I
import getpass
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
import warnings
from pathlib import Path

warnings.simplefilter("error", getpass.GetPassWarning)
os.umask(0o077)


def main():
    if not sys.stdin.isatty():
        sys.exit("Interactive terminal required")
    path = Path("/etc/spotlab/spotlab-bot")
    if path.exists():
        sys.exit("Token already configured. Use systemctl status spotlab-control.")
    token = getpass.getpass("Dedicated @BotFather token (hidden): ").strip()
    if not re.fullmatch(r"[0-9]{5,15}:[A-Za-z0-9_-]{30,90}", token):
        sys.exit("Invalid token format.")

    def call(method):
        with urllib.request.urlopen(
            "https://api.telegram.org/bot" + token + "/" + method, timeout=12
        ) as r:
            return json.load(r)["result"]

    bot = call("getMe")
    if not bot["is_bot"] or call("getWebhookInfo")["url"]:
        sys.exit("Use a new bot without an existing webhook.")
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        tmp = Path(folder) / path.name
        subprocess.run(
            ["systemd-creds", "--with-key=host", "encrypt", "-", str(tmp)],
            input=token.encode(),
            check=True,
        )
        tmp.chmod(0o600)
        os.link(tmp, path)
    subprocess.run(["systemctl", "enable", "--now", "spotlab-control"], check=True)
    print(
        "Open https://t.me/"
        + bot["username"]
        + " in the same Telegram account as your monitor. Send /start then /status."
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        sys.exit("Setup stopped: " + type(e).__name__ + ". No token printed.")
