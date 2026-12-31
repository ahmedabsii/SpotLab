"""One-shot operator replay. Never call admission, learning, or paper execution."""

import asyncio
import json
import time
from collections import Counter
from statistics import median

from interpret import caption, verify
from learning import missed
from templates import recognize


class Audit:
    def __init__(self):
        self.samples = {}
        self.ready = False
        self.until = 0

    def take(self, key, answer=None):
        if not self.ready:
            return {}
        if time.monotonic() > self.until:
            self.samples.clear()
        if key not in self.samples:
            return {}
        m, sent = self.samples[key]
        if not sent and answer is None:
            if key == "single":
                self.samples.pop(key)
                return {"signal": caption(m), "posted": int(m.date.timestamp())}
            self.samples[key] = (m, True)
            return {"signal": caption(m)}
        if sent and answer is not None:
            self.samples.pop(key)
            return {"status": verify(m, answer)}
        return {}

    async def run(self, registry, path):
        flag = path.with_suffix(".single")
        if flag.exists():
            try:
                code = int(flag.read_text())
                flag.unlink()
                if code != 3:
                    raise ValueError("Only configured replay source accepted")
                await self.single(registry, code)
            except Exception as exc:
                print("Single replay unavailable", type(exc).__name__)
            return
        if not path.exists():
            return
        path.unlink()
        print("Starting operator replay")
        try:
            await self.replay(registry, path)
        except Exception as exc:
            print("Replay unavailable", type(exc).__name__)

    async def single(self, r, code):
        # Only a previously observed, supported ticket in an active channel.
        peer, mid, detail = r.db.execute(
            """SELECT t.peer,o.mid,o.detail FROM observations o
            JOIN tracked t USING(source) WHERE t.active=1 AND t.code=? AND
            o.origin='history' AND o.status='listed' ORDER BY o.mid DESC LIMIT 1""",
            (code,),
        ).fetchone()
        async for d in r.client.iter_dialogs():
            if d.id == peer:
                break
        else:
            raise ValueError()
        m = await r.client.get_messages(d.entity, ids=mid)
        if (
            not m
            or peer not in r.active
            or m.chat_id != peer
            or m.id != mid
            or not caption(m)
            or m.grouped_id
        ):
            raise ValueError()
        found = recognize(m)
        if not found or not detail.startswith(found[1].pair + " "):
            raise ValueError()
        self.samples["single"] = (m, False)
        self.until = time.monotonic() + 600
        self.ready = True
        asyncio.get_running_loop().call_later(600, self.samples.clear)
        print("Single replay ready")

    async def replay(self, r, path):
        counts = Counter()
        timings = []
        changed = 0
        for _ in range(40):
            if r.pipe.feed.rows:
                break
            await asyncio.sleep(1)
        if not r.pipe.feed.rows:
            raise ValueError("catalog")
        peers = {}
        async for dialog in r.client.iter_dialogs():
            if dialog.id in r.active:
                peers[dialog.id] = dialog.entity
                if len(peers) == len(r.active):
                    break
        print("Replay channels", len(peers))
        for peer, entity in peers.items():
            src = r.active[peer][0]
            rows = list(
                r.db.execute(
                    "SELECT mid,status FROM observations WHERE source=? AND origin='history' ORDER BY mid",
                    (src,),
                )
            )
            for i in range(0, len(rows), 100):
                if peer not in r.active:
                    break
                chunk = rows[i : i + 100]
                messages = await r.client.get_messages(
                    entity, ids=[row[0] for row in chunk]
                )
                for (mid, old), m in zip(chunk, messages, strict=True):
                    if not m or m.id != mid or m.chat_id != peer:
                        counts["missing"] += 1
                        continue
                    start = time.perf_counter_ns()
                    found = recognize(m)
                    status = r.pipe.feed.status(found[1].pair) if found else missed(m)
                    timings.append((time.perf_counter_ns() - start) / 1e6)
                    counts[status] += 1
                    changed += status != old
                    if (
                        status in ("listed", "analysis", "update")
                        and status not in self.samples
                        and caption(m)
                        and len(caption(m)) <= 650
                    ):
                        self.samples[status] = (m, False)
                print("Replay processed", len(timings))
                await asyncio.sleep(1)
        self.until = time.monotonic() + 600
        self.ready = True
        asyncio.get_running_loop().call_later(600, self.samples.clear)
        path.with_suffix(".json").write_text(
            json.dumps(
                dict(
                    counts=counts,
                    changed=changed,
                    n=len(timings),
                    median_ms=median(timings),
                    p95_ms=sorted(timings)[int(len(timings) * 0.95)],
                    available=list(self.samples),
                )
            )
        )
