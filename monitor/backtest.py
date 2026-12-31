"""On-demand first-target study. No writes to observations or simulation tables."""

import asyncio
import json
import time
import urllib.request
from collections import Counter
from decimal import Decimal as D

import tickets
from learning import WINDOW, missed
from templates import recognize


def outcome(s, start, rows):
    if len(rows) != 60:
        return "missing prices"
    long = s.side == "LONG"
    for i, row in enumerate(reversed(rows)):
        if int(row[0]) != start + i * 60000:
            return "missing prices"
        opening, high, low, close = map(D, row[1:5])
        if not 0 < low <= min(opening, close) <= max(opening, close) <= high:
            return "invalid candle"
        if not i and not s.low <= opening <= s.high:
            return "outside entry"
        stop = low <= s.stop if long else high >= s.stop
        target = high >= s.targets[0] if long else low <= s.targets[0]
        if stop and target:
            return "ambiguous"
        if stop:
            return "stop first"
        if target:
            return "TP1 first"
    return "neither"


def candles(s, start):
    url = f"https://api.bybit.com/v5/market/kline?category=spot&symbol={s.pair}&interval=1&start={start}&end={start + 3599999}&limit=60"
    with urllib.request.urlopen(url, timeout=6) as r:
        data = json.load(r)
    result = data["result"]
    if (
        data["retCode"] != 0
        or result["category"] != "spot"
        or result["symbol"] != s.pair
    ):
        raise ValueError()
    return outcome(s, start, result["list"])


class Study:
    def __init__(self):
        self.task = None
        self.source = None
        self.result = None

    def start(self, r, arg):
        row = r.db.execute(
            "SELECT source,peer,code FROM tracked WHERE active=1 AND 'C'||code=?",
            (arg.upper(),),
        ).fetchone()
        if not row:
            return "Use /backtest C1 with an active channel."
        if self.result or (self.task and not self.task.done()):
            return "A backtest is already running."
        self.source, peer, code = row
        self.task = asyncio.create_task(self.run(r, peer, code))
        return f"C{code} · Checking up to {WINDOW} recent posts locally. Results will arrive here. No AI or paper orders."

    def cancel(self, src):
        if self.source == src:
            if self.task:
                self.task.cancel()
            self.result = None

    async def run(self, r, peer, code):
        try:
            async for d in r.client.iter_dialogs():
                if d.id == peer:
                    break
            else:
                raise ValueError()
            counts = Counter()
            trials = Counter()
            async for m in r.client.iter_messages(d.entity, limit=WINDOW):
                found = recognize(m)
                tickets.record(r.db, self.source, m, "history", found, r.pipe.feed)
                if not found:
                    counts[missed(m)] += 1
                    continue
                s = found[1]
                status = r.pipe.feed.status(s.pair)
                counts[("forwarded " if m.fwd_from else "") + status] += 1
                if status != "listed" or sum(trials.values()) >= 10:
                    continue
                start = (int(m.date.timestamp()) // 60 + 1) * 60000
                if start + 3600000 > time.time() * 1000:
                    trials["too recent"] += 1
                    continue
                try:
                    trials[await asyncio.to_thread(candles, s, start)] += 1
                except Exception:
                    trials["prices unavailable"] += 1

            def show(values):
                return ", ".join(f"{key} {n}" for key, n in values.items()) or "none"

            self.result = (
                f"C{code} · {sum(counts.values())} historical posts · /signals C{code}\n{show(counts)}\n"
                f"Newest 10 supported tickets at most · {show(trials)}\n"
                "Local parser and current listings only. Next minute open must be in range. TP1 vs stop over 60 minutes. Same candle is ambiguous. Excludes fees, slippage and publisher exits. No AI or orders."
            )
        except Exception:
            self.result = f"C{code} · Could not read history. Check channel access."
