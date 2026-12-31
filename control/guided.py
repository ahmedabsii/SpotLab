"""Short-lived, owner-bound prompts. The desk still owns every confirmation."""

import re
import time
from decimal import Decimal

import orders
import preferences


def keys(rows, prefix="go "):
    return [
        [dict(text=label, callback_data=prefix + value) for label, value in row]
        for row in rows
        if row
    ]


class Order:
    def __init__(self, owner):
        self.owner = owner
        self.values = []
        self.mid = None
        self.until = 0
        self.preview = False

    def show(self, send, error=""):
        v = self.values
        choices = []
        if not v:
            title = "What would you like to do?"
            choices = [
                [("Buy with stop", "buy"), ("Hold without stop", "hold")],
                [("Sell holding", "sell")],
            ]
        elif len(v) == 1:
            title = "Type the ticker, for example BTC."
            if v[0] == "sell":
                title = "Which holding should I sell in full?"
                choices = [[(s, s)] for s in self.held]
                if not choices:
                    title = "No open manual holdings to sell."
        elif len(v) == 2:
            title = "How much USDT? Choose or type an amount."
            choices = [[(a, a) for a in ("10", "25", "50", "100")]]
        else:
            stop = len(v) == 3
            title = (
                "Stop loss" if stop else "Take profit"
            ) + " · choose or type a percentage."
            choices = [
                [
                    (a + "%", a)
                    for a in (("1", "2", "3", "5") if stop else ("2", "5", "10"))
                ]
            ]
            if not stop:
                choices[0].append(("Skip", "skip"))
        if self.duplicate:
            choices = [[("View holding", "view"), ("Sell all · preview", "sellall")]]
        choices.append(([("‹ Back", "back")] if v else []) + [("Cancel", "cancel")])
        context = " · ".join(
            [
                *v[:2],
                *([v[2] + " USDT"] if len(v) > 2 else []),
                *(["SL " + v[3] + "%"] if len(v) > 3 else []),
            ]
        )
        body = (
            "Paper spot · Bybit · 1×"
            + (" · " + context if context else "")
            + "\n"
            + error
            + title
        )
        self.mid = send(body, keys(choices, "step "))["message_id"]
        self.until = time.monotonic() + 180

    def start(self, desk, send):
        self.held = [r["base"] for r in orders.positions(desk.db, self.owner)]
        self.duplicate = None
        self.show(send)

    def input(self, desk, msg, send, paused, button=False):
        value = msg["text"].strip()
        reply = (msg.get("reply_to_message") or {}).get("message_id")
        if time.monotonic() >= self.until:
            desk.guide = None
            return send("Order prompt expired. Start again with /order.")
        if (button and msg["message_id"] != self.mid) or (
            not button
            and (
                self.preview
                or (reply and reply != self.mid)
                or msg["message_id"] <= self.mid
            )
        ):
            return send("Use the latest order prompt.")
        v = self.values
        if self.preview:
            if (
                value != "edit"
                or not desk.pending
                or desk.pending[:2] != (self.owner, self.mid)
            ):
                return send("Preview inactive. Use /order.")
            desk.pending = None
            self.preview = False
            v.pop()
            return self.show(send)
        if button and value == "cancel":
            desk.guide = None
            return send("Order cancelled. Holdings unchanged.")
        if button and value == "back" and v:
            v.pop()
            self.duplicate = None
            return self.show(send)
        if button and self.duplicate and value == "view":
            send(orders.portfolio(desk.db, self.owner))
            return self.show(send)
        if button and self.duplicate and value == "sellall":
            v[:] = ["sell"]
            value = self.duplicate
        self.duplicate = None
        try:
            if not v:
                if value.lower() not in ("buy", "hold", "sell"):
                    raise orders.Reject("Choose an action.")
                value = value.lower()
            elif len(v) == 1:
                if not value.isascii() or not re.fullmatch(orders.COIN, value.upper()):
                    raise orders.Reject("Enter one base ticker.")
                value = orders.symbol(value.upper())
                rows = orders.positions(desk.db, self.owner)
                if v[0] != "sell":
                    if any(r["base"] == value for r in rows):
                        self.duplicate = value
                        raise orders.Reject(
                            f"You already hold {value}. Choose another asset or review your holding."
                        )
                    if len(rows) >= 5:
                        raise orders.Reject("All five slots are full. See /portfolio.")
                    desk.market.rules(value + "USDT", False)
                elif value not in self.held:
                    raise orders.Reject("Choose an existing holding.")
            elif len(v) == 4 and value.lower() == "skip":
                value = "skip"
            else:
                if len(v) > 2:
                    value = value.removesuffix("%")
                if not re.fullmatch(orders.NUMBER, value) or Decimal(value) <= 0:
                    raise orders.Reject("Enter a positive number.")
                if len(v) == 3 and Decimal(value) >= 100:
                    raise orders.Reject("Stop must be below 100%.")
                if len(v) == 2 and Decimal(value) > orders.cash(desk.db, self.owner):
                    raise orders.Reject("Amount exceeds the available paper balance.")
            if len(v) + 1 < {"sell": 2, "hold": 3, "buy": 5}[(v or [value])[0]]:
                v.append(value)
                return self.show(send)
            action, base, *args = [*v, value]
            cmd = f"/order {action} {base}"
            if args:
                cmd += f" with {args[0]} USDT"
            if action == "buy":
                cmd += f" SL {args[1]}%"
                if args[2] != "skip":
                    cmd += f" TP {args[2]}%"

            def preview(body):
                return send(
                    body,
                    keys(
                        [[("Confirm", "yes"), ("Edit", "step edit"), ("Cancel", "no")]],
                        "",
                    ),
                )

            desk.route(self.owner, msg, cmd, "/order", preview, paused)
            v.append(value)
            self.preview = True
            self.mid = desk.pending[1]
            self.until = desk.pending[2] + int(
                preferences.load(desk.db, self.owner)["ttl"]
            )
        except orders.Reject as exc:
            return self.show(send, str(exc) + "\n")
        except (OSError, ValueError, KeyError, IndexError):
            return self.show(send, "Quote unavailable. Retry or cancel.\n")
