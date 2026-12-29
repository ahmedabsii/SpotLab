"""Reproducible, offline, in-memory comparison. No injected production messages."""

import time
from decimal import Decimal as D

from listener import connect
from pipeline import Pipeline
from test_paper import book, market, msg


def run():
    db = connect(":memory:")
    p = Pipeline(db, fixture=True)
    market(p)
    book(p, "99.99", "100")
    simulated = msg(
        "BTC Long\nEntry Zone: 100-101\nTarget 1: 105\nTarget 2: 110\nTarget 3: 115\nTarget 4: 120\nStop-Loss: 95"
    )
    print("Fictional long at 100. TP1 and TP2 hit, followed by a stop at 95.")
    print(p.handle("profile_c", simulated, "post", time.time()))
    for i, px in enumerate(("105", "110", "95"), 1):
        t = time.time() + i
        p.paper.tick("BTCUSDT", (D(px), D(px), t), t)
    for name, net in db.execute(
        "select style,pnl from trials where closed is not null"
    ):
        print(name, "net virtual USDT", round(D(net), 4))
    db.close()


if __name__ == "__main__":
    run()
