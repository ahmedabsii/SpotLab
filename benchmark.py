"""Time public quotes without Telegram, trading, or journal writes."""

from statistics import median
from time import perf_counter, sleep

from spotlab import quote

if __name__ == "__main__":
    samples = []
    for _ in range(20):
        start = perf_counter()
        try:
            quote("BTCUSDT")
        except Exception as error:
            print(type(error).__name__)
        else:
            samples.append(1000 * (perf_counter() - start))
        sleep(0.25)
    print("successes:", len(samples), "/ 20")
    if samples:
        print(
            "min, median, max ms:",
            *(round(x, 1) for x in (min(samples), median(samples), max(samples))),
        )
