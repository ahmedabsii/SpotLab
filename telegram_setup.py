#!/usr/bin/python3 -I
"""Run as root over interactive SSH. No Telegram network access."""

import getpass
import json
import os
import re
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path

warnings.simplefilter("error", getpass.GetPassWarning)
os.umask(0o077)
directory = Path("/etc/spotlab")
target = directory / "telegram-app"


def store(payload, test):
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        f = Path(tmp) / target.name
        cmd = ["/usr/bin/systemd-creds", "--name=" + target.name]
        subprocess.run(
            cmd + ["--with-key=host", "encrypt", "-", str(f)], input=payload, check=True
        )
        f.chmod(0o600)
        check = subprocess.check_output(cmd + ["decrypt", str(f), "-"])
        if check != payload:
            sys.exit("Verification failed. Nothing saved.")
        if not test:
            os.link(f, target)


def main():
    if os.geteuid() != 0:
        sys.exit("Requires administrator privileges on Oracle.")
    directory.mkdir(mode=0o700, exist_ok=True)
    if sys.argv[1:] == ["--self-test"]:
        store(b"fictional test data", True)
        print("Encryption self-test passed. No app credentials saved.")
        return
    if sys.argv[1:] or not sys.stdin.isatty():
        sys.exit("Use the interactive setup command.")
    if target.exists():
        sys.exit("Credentials already exist. No changes made.")
    api_id = getpass.getpass("Telegram API ID (hidden): ").strip()
    if not re.fullmatch("[1-9][0-9]{0,9}", api_id):
        sys.exit("Expected a positive numeric API ID. Nothing saved.")
    api_hash = getpass.getpass("Telegram API hash (hidden): ").strip()
    if not re.fullmatch("[a-fA-F0-9]{32}", api_hash):
        sys.exit("Expected a 32-character hexadecimal hash. Nothing saved.")
    store(json.dumps(dict(api_id=int(api_id), api_hash=api_hash)).encode(), False)
    print(
        "Saved and verified encrypted Telegram app credentials. Telegram login is still pending."
    )


try:
    main()
except (KeyboardInterrupt, EOFError, getpass.GetPassWarning):
    sys.exit("Input cancelled or hidden input unavailable.")
