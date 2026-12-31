# Telegram paper trading

## Channel trading modes

Use the private bot. Tap an option, check the preview and confirm it or reply yes directly to the preview. Each change applies at the next paper entry. SQLite saves the settings across restarts. Positions retain the policy in effect at entry.

| Command | Choice | Default |
|---|---|---|
| `/mode` | Conservative closes 100% at TP1, Balanced at TP2, Aggressive at TP3 | TP1 |
| `/protection` | Fixed stop or stepped protection | Fixed |
| `/leverage` | Standard ceiling of 3× or higher-risk paper ceiling of 10× | 3× |
| `/open` | Primary positions, effective leverage ceiling and actual exposure | |
| `/performance` | Primary results and separate comparison totals | |

With stepped protection, a TP3 trade moves its stop to entry after TP1, then to TP1 after TP2. TP2 trades only take the first step. TP1 exits immediately at its target. The same logic applies in reverse for shorts. A stop at entry can still lose money after fees or a price gap. A verified publisher exit, stop or 24-hour timeout can close a trade early.

If a verified signal lacks the selected target, the bot requests a one-trade exception at the highest available target when a preview slot is available. Without approval there is no trade. Telegram updates announcing targets never substitute for quotes.

**Sizing.** First take the lower end of a leverage range and round down. Apply the smaller of that number and the owner ceiling. Missing leverage means a 1× ceiling. A short still depends on borrowed units. A 2.9× signal permits 2× under either setting. A 5–10× signal permits 3× under Standard and 5× under Higher risk. The target mode never changes the ceiling. Hermes cannot set it.

The primary balance starts at 1,000 simulated USDT. Size is the smaller of the risk-based and ceiling-based quantities, rounded down to the market lot step. The risk calculation budgets 0.5% of realized equity for distance to the stop plus estimated costs. Even under the higher ceiling the current cost assumptions can keep exposure near or below 1×. The cap does not model actual borrowing rights, liquidation, funding or exchange leverage tiers. Manual orders remain separate.

One primary trade may be open at a time. The other available targets run as independent comparisons using the same entry and quantity. Their results never fund the primary portfolio or keep its slot busy. A five-minute cooldown applies per pair. Compare counts as well as net results, since some signals lack later targets. The new Telegram totals omit older partial-exit experiments. Existing legacy positions still use their saved exit plans.

## Which posts can qualify?

The deployed monitor requires [channel consent](../control/README.md#channel-consent-and-review) and independent verification for every paper ticket. Memory-only regression fixtures may exercise the original parser paths. The persistent paper journal cannot enable fixture mode.

## How to verify the math

On Oracle run this offline exercise in an in-memory database.

    cd /opt/spotlab-tg/monitor
    /opt/spotlab-tg/venv/bin/python -B demo.py
    /opt/spotlab-tg/venv/bin/python -B -m unittest -q

A fictional long enters at 100 with a stop at 95. Targets are 105, 110, 115 and 120. The price hits 105, then 110, then 95. Conservative realizes +4.4031, balanced +8.9899 and aggressive −4.7704 virtual USDT after modeled costs. These results illustrate the arithmetic of one reversal. They are excluded from the service database.

## Assumptions and recovery

The service consumes fresh bid/ask snapshots, closing longs against bid and shorts against ask. A gap over several targets fills each simulation at its selected target. Stops and timeouts use the next observed executable side and can lose more than the planned risk. Fixed assumptions are 0.1% per side and 0.01% per started borrowing hour on simulated principal. The model does not simulate liquidation, order-book depth, partial exchange fills, actual loan availability. Neither real account permissions nor profitability are established.

The trials and fills tables in /var/lib/spotlab-monitor/samples.sqlite persist across restarts. They retain structured trade data until the experiment is archived. Each batch commits atomically. Active pairs are resubscribed on restart. Any price crossing during a disconnected interval can be missed. No fresh price means no fill. An unavailable or suspended instrument can leave a simulation waiting. Check the status and service logs. The monitor guide covers service start and stop commands.

## Publisher exits and mandatory stops (issue #16)

The parser requires a stop. The paper engine checks again before writing any position. The stop must be finite and positive, below both the entry range and bid for longs, or above both the range and ask for shorts. A later edit cannot remove or move it.

The listener runs exits.request before looking for new entries. The following examples use synthetic data.

- Reply directly to the original signal with `Close now`, `Exit immediately`, `Get out now` or `اخرج من الصفقة الآن`.
- Replace the original text with a supported command, or append the command on its own final line to a valid matching ticket.
- In the same channel, post `Close #B001 now` for a matching signal reference.

The command must arrive within 60 seconds and match a single open or waiting signal. Forwarded posts, partial closes, commentary, TP updates and standalone coin names cannot trigger this action. Other wording can be missed. No language model makes the decision. The filter uses the channel identity, so it cannot distinguish individual admins posting as that channel.

A valid exit cancels a pending entry or closes the remaining quantity across the three strategies, even when new entries are paused. SQLite records the request by channel and original message before attempting a fill. A usable quote must be at most four seconds old and timestamped at or after entry. Without one the request survives restart and waits for a fresh quote. A crossed stop takes priority. Inspect publisher_exits for requests and fills.reason for outcomes. These are simulated fills. A disconnected listener can miss commands and price crossings.
