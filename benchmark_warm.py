"""Compare the default fresh HTTPS quote path to a reused HTTPS connection."""

import http.client
import json
import statistics
import time

from spotlab import number, quote, require


def warm(client):
    client.request("GET", "/v5/market/tickers?category=spot&symbol=BTCUSDT")
    response = client.getresponse()
    data = json.loads(response.read())
    require(
        response.status == 200
        and data["retCode"] == 0
        and abs(time.time() - data["time"] / 1000) < 15,
        "bad quote",
    )
    (row,) = data["result"]["list"]
    require(
        row["symbol"] == "BTCUSDT"
        and 0 < number(row["bid1Price"]) <= number(row["ask1Price"]),
        "bad book",
    )


if __name__ == "__main__":
    client = http.client.HTTPSConnection("api.bybit.com", timeout=8)
    try:
        warm(client)
        sock = client.sock
        require(sock is not None, "no persistent connection")
        groups = {"fresh": [], "reused": []}
        for i in range(10):
            for name in list(groups) if i % 2 == 0 else list(groups)[::-1]:
                time.sleep(0.2)
                t = time.perf_counter()
                if name == "fresh":
                    quote("BTCUSDT")
                else:
                    warm(client)
                    require(client.sock is sock, "connection changed")
                groups[name].append(1000 * (time.perf_counter() - t))
        for name, values in groups.items():
            print(
                name,
                len(values),
                "min median max ms",
                *[round(f(values), 1) for f in (min, statistics.median, max)],
            )
    finally:
        client.close()
