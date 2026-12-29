# Three-way Telegram paper comparison

The five-channel service runs on Oracle. No exchange account is linked. No orders, loans or chat messages are sent. All three strategies get the same accepted signal, quantity, entry and future public quotes. The practice CLI remains available in its separate sandbox. Both use the same sizing function.

## Check the experiment

On the VM run

    sudo -u spotlabtg /usr/bin/python3 -IB /opt/spotlab-tg/monitor/report.py

The service status comes first. Each channel shows classifications and public checks. A paper_opened check means a matched set of three entries was created. A zero count simply means there are no samples yet. The all-time table gives realized profit after costs, including partial exits. The per-channel comparison counts only sets where all three strategies have finished. Open quantities are shown separately. Realized balances exclude unrealized losses and gains, and recognize the entry fee proportionally on exit.

## Which posts can qualify?

The first parser extracts levels. A second function, explicit in signals.py, requires the **whole** current caption or text to match one of three allowed formats. LONG or SHORT must be an explicit field in a complete trade ticket. A price forecast or a bare buy/sell word is insufficient. No AI is used.

| Source | Paper eligibility |
|---|---|
| Profile A | Signal ID, coin/USDT, direction, entry, targets and stop. |
| Profile B | Hashtag ticker, explicit direction, optional leverage, entry, numbered targets and stop. |
| Profile C | Ticker and direction, entry zone, sequential numbered targets and stop. A specific optional break-even sentence is recognized but does not move the stop. |
| Profile D | Review only. The initial sample contained scenarios and conflicting tickers. Even a fully parsed candidate cannot open a position. |
| Profile E | Review only. Historical examples contained conditional language. |

Replies, edits, forwards, results, cancellation messages, new commentary lines, missing fields, ambiguous direction, invalid stops and screenshots without captions do not initiate paper entries. These rules deliberately miss unfamiliar formats. A historical example copied verbatim as a new original ticket without a distinguishing marker can still look valid. Review labels are recorded without message bodies. Use the original channel post for manual review. Confirm a repeatable template on permitted complete examples and add positive and negative tests before enabling a provisional profile.

## Controlled experiment

Each portfolio starts with 1,000 virtual USDT. A matched group uses the smallest realized balance for common sizing. The planned risk is 0.5% including a fee and interest allowance. The notional ceiling is 3× and falls with a lower parsed leverage request. An entry buys at ask or sells at bid. The 1% range buffer, 300-second signal age limit, 4-second quote freshness limit, ordered exits, public UTA eligibility, base precision, minimum notional and maximum market quantity are checked. A cold pair can wait five seconds for a book. No lingering entry orders are created.

| Strategy | TP1 | TP2 | TP3 | TP4 | TP5 onward |
|---|---:|---:|---:|---:|---|
| Conservative | 60% | 30% | 10% | — | — |
| Balanced | 40% | 30% | 20% | 10% | — |
| Aggressive | 20% | 20% | 20% | 15% | Split 25% equally |

Weights refer to the original position. If a signal has fewer targets, the last available target takes the remainder. With four targets the aggressive split becomes 20/20/20/40. With a single target all strategies exit 100% there, so it provides no evidence about the relative quality of the splits.

The original stop stays fixed after TP1 to isolate the effect of allocations. There is one active matched group at a time. Other qualifying signals during that period are logged as paper_busy and skipped across all three strategies. A five-minute per-pair cooldown prevents quick repeat entries. Each trade has a 24-hour simulation timeout. Edits, comments and subsequent trade-management instructions cannot modify an open experiment. Revisit these research choices before changing the strategy.

## How to verify the math

On Oracle run this offline exercise in an in-memory database.

    cd /opt/spotlab-tg/monitor
    /opt/spotlab-tg/venv/bin/python -B demo.py
    /opt/spotlab-tg/venv/bin/python -B -m unittest -q

A fictional long enters at 100 with a stop at 95. Targets are 105, 110, 115 and 120. The price hits 105, then 110, then 95. Conservative realizes +4.8618, balanced +3.0271 and aggressive −0.1837 virtual USDT after modeled costs. These results illustrate the arithmetic of one reversal. They are excluded from the service database.

## Assumptions and recovery

The service consumes fresh bid/ask snapshots, closing longs against bid and shorts against ask. A gap over several targets fills each at its target. Stops and timeouts use the next observed executable side and can lose more than the planned risk. Fixed assumptions are 0.1% per side and 0.01% per started borrowing hour on simulated principal. The model does not simulate liquidation, order-book depth, partial exchange fills, actual loan availability or minimum sizes on partial exits. It assumes fractional target allocations. Neither real account permissions nor profitability are established.

The trials and fills tables in /var/lib/spotlab-monitor/samples.sqlite persist across restarts. They retain structured trade data until the experiment is archived. Each batch commits atomically. Active pairs are resubscribed on restart. Any price crossing during a disconnected interval can be missed. No fresh price means no fill. An unavailable or suspended instrument can leave a simulation waiting. Check the status and service logs. The monitor guide covers service start and stop commands.

## Publisher exits and mandatory stops (issue #16)

The parser requires a stop. The paper engine checks again before writing any position. The stop must be finite and positive, below both the entry range and bid for longs, or above both the range and ask for shorts. A later edit cannot remove or move it.

The listener runs exits.request before looking for new entries. The following examples use synthetic data.

- Reply directly to the original signal with `Close now`, `Exit immediately`, `Get out now` or `اخرج من الصفقة الآن`.
- Replace the original text with a supported command, or append the command on its own final line to a valid matching ticket.
- In the same channel, post `Close #B001 now` for a matching signal reference.

The command must arrive within 60 seconds and match a single open or waiting signal. Forwarded posts, partial closes, commentary, TP updates and standalone coin names cannot trigger this action. Other wording can be missed. No language model makes the decision. The filter uses the channel identity, so it cannot distinguish individual admins posting as that channel.

A valid exit cancels a pending entry or closes the remaining quantity across the three strategies, even when new entries are paused. SQLite records the request by channel and original message before attempting a fill. A usable quote must be at most four seconds old and timestamped at or after entry. Without one the request survives restart and waits for a fresh quote. A crossed stop takes priority. Inspect publisher_exits for requests and fills.reason for outcomes. These are simulated fills. A disconnected listener can miss commands and price crossings.
