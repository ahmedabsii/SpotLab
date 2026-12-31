# Telegram channel dashboard

Open `/dashboard` in the private bot. The first page summarizes the active channels. Tap a channel or type `/dashboard C1` to see that channel. The time filters use the last 24 hours, 7 days, 30 days or all available time. Refresh updates the message. The default is 30 days.

## Read the numbers

The unit is one live channel post. The time filter uses receipt of the signal, so an older entry that closes today stays with its original group. A late edit does not create a second call. An active channel retains earlier recorded calls when it is re-enabled. Archived history studies, manual orders and background strategy comparisons do not count.

- **Entered** includes open and closed primary paper positions.
- **Pending** includes jobs in the model queue, active approval previews and live entry watches.
- **Missed** includes detected entry candidates that ended without a primary position. Open Missed to see post numbers, pairs and reasons. Price checks, unavailable markets, account limits, pauses and lack of approval can all prevent entry.
- **Excluded** lists duplicates and other logged posts without sufficient evidence of a trade. Inspect this list for possible parser misses. SpotLab cannot infer how many calls were never delivered or never recognized as ticket-like posts.

Calls equal entered plus pending plus missed. A missed call says nothing about its hypothetical profitability. The dashboard uses observed paper outcomes only. Use `/performance` to compare exit strategies separately.

## Stops and results

Tap Stops for a paginated list of actual primary stop fills. Tap a post number to inspect the signal timeline. Each trade retains the selected target, direction, entry, original and last stop, exit reason, simulated execution price and time, and net result in USDT. The underlying journal stores the quantity, fee and estimated interest. Slippage through a stop can make the fill price differ from the stop threshold.

A stop is an exit reason. A loss is a negative net outcome. A tightened stop can realize a profit, and an entry-price stop can lose money after costs. Only positive net results count as wins. Win rate divides wins by all closed primary trades, including flat closes. No closes yields a dash. Results mix the settings actually chosen at entry, so the sample size and chosen modes matter when comparing publishers.

## Implementation and retention

The owner-only RPC reads the existing SQLite journal. It joins the selected trial to its own final fill by channel, message and style. It does not create orders, call the exchange or send records to Hermes. Before the normal 30-day cleanup, the monitor preserves the receipt time, classification and final entry decision for live ticket records in channel_archive. No raw captions are copied. Previously purged details cannot be recovered.

Run `docker compose run --rm replay sh verify.sh` after building. The fixtures include three simultaneous strategy outcomes on a single post, a profitable adjusted stop, a loss that gaps through the initial stop, a shadow-only stop, restart recovery, retention, pagination and owner-only callbacks.
