"""Two rotating, same-host SQLite snapshots, without copying session credentials."""

import os
import shutil
import sqlite3
import time
from contextlib import closing
from pathlib import Path


def snapshot(root, now):
    def reader(name):
        return closing(sqlite3.connect(f"file:{root}/{name}.sqlite?mode=ro", uri=True))

    with reader("forward") as db:
        end = db.execute("SELECT finish FROM window").fetchone()[0]
    if now > end + 3 * 86400:
        return
    target = root / f"forward-backup-{int(now // 86400) % 2}"
    target.mkdir(mode=0o700, exist_ok=True)
    for name in ("forward", "samples", "prices"):
        if (
            shutil.disk_usage(root).free
            < (root / f"{name}.sqlite").stat().st_size + 1024**3
        ):
            raise OSError("Insufficient snapshot space")
        tmp = target / (name + ".partial")
        with reader(name) as src, closing(sqlite3.connect(tmp)) as dst:
            src.backup(dst, pages=512)
            if dst.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise RuntimeError("Snapshot failed integrity check")
        os.replace(tmp, target / (name + ".sqlite"))
        print("Snapshot verified", name)


if __name__ == "__main__":
    os.umask(0o077)
    snapshot(Path("/var/lib/spotlab-monitor"), time.time())
