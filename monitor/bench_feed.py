import asyncio
import statistics
import time

from market import Feed


async def main():
    f = Feed()
    for method in [f.refresh, f.stream]:
        asyncio.create_task(method())
    for _ in range(150):
        if f.book("BTCUSDT"):
            break
        await asyncio.sleep(0.1)
    if not f.book("BTCUSDT"):
        raise RuntimeError("no fresh BTC book")
    ages = []
    costs = []
    for _ in range(40):
        await asyncio.sleep(0.125)
        t = time.perf_counter_ns()
        book = f.book("BTCUSDT")
        elapsed = (time.perf_counter_ns() - t) / 1000
        if book:
            costs.append(elapsed)
            ages.append((time.time() - book[2]) * 1000)
    print(
        "BTC fresh reads",
        len(costs),
        "of 40. Median lookup us",
        round(statistics.median(costs), 2),
        "median age ms",
        round(statistics.median(ages), 1),
        "max age ms",
        round(max(ages), 1),
        "all pairs updates",
        f.count,
        "reconnects",
        f.reconnects,
        "books",
        sorted(f.books),
    )


asyncio.run(main())
