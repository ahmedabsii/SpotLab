#!/usr/bin/python3 -I
"""Root handles systemd credentials only. The network client runs unprivileged."""

import fcntl
import json
import os
import resource
import subprocess
import sys
import tempfile
from pathlib import Path

base = Path("/etc/spotlab")
session = base / "telegram-session"
app = base / "telegram-app"
root = Path("/opt/spotlab-tg")


def decrypt(path):
    return subprocess.check_output(
        ["/usr/bin/systemd-creds", "decrypt", str(path), "-"]
    )


def save(data):
    with tempfile.TemporaryDirectory(dir=base) as temp:
        tmp = Path(temp) / session.name
        subprocess.run(
            ["/usr/bin/systemd-creds", "--with-key=host", "encrypt", "-", str(tmp)],
            input=data,
            check=True,
        )
        tmp.chmod(0o600)
        if decrypt(tmp) != data:
            sys.exit("Credential verification failed.")
        os.replace(tmp, session)


def main():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.umask(0o077)
    mode = sys.argv[1] if len(sys.argv) == 2 else "login"
    if mode not in ("login", "probe", "test", "latency"):
        sys.exit("Unknown operation")
    if mode in ("login", "latency") and not sys.stdin.isatty():
        sys.exit("Interactive terminal required.")
    if (
        mode in ("login", "latency")
        and subprocess.run(
            ["/usr/bin/systemctl", "is-active", "--quiet", "spotlab-monitor"]
        ).returncode
        == 0
    ):
        sys.exit("Monitor is active. Stop it before opening a second Telegram session.")
    lock = open(base / "telegram.lock", "a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if mode == "latency" and not session.exists():
        sys.exit("Run login first.")
    cfg = {} if mode == "test" else json.loads(decrypt(app))
    if mode in ("login", "latency") and session.exists():
        cfg["session"] = decrypt(session).decode()
    cmd = [
        "/usr/bin/setpriv",
        "--reuid=spotlabtg",
        "--regid=spotlabtg",
        "--clear-groups",
        "--no-new-privs",
        str(root / "venv/bin/python"),
        "-I",
        "-B",
        str(root / "client.py"),
        mode,
    ]
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        cwd=root,
        env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "LANG": "C.UTF-8"},
    )
    proc.stdin.write(json.dumps(cfg).encode() + b"\n")
    proc.stdin.close()
    for line in proc.stdout:
        if mode != "login" or not 100 < len(line) < 2048:
            proc.kill()
            sys.exit("Unexpected response.")
        save(line.strip())
        print("Telegram session encrypted and saved on Oracle.", flush=True)
    if proc.wait():
        sys.exit("Client stopped. No trade was sent.")


try:
    main()
except BlockingIOError:
    sys.exit("Another Telegram helper is active.")
except KeyboardInterrupt:
    sys.exit("Stopped.")
except Exception as exc:
    sys.exit("Credential helper stopped: " + type(exc).__name__)
