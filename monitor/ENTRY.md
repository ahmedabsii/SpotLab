# From a signal to a paper entry

Open `/signals`, select a channel and use Previous or Next. Tap a post number for the UTC timeline. You can also use `/signals C1 2` and `/signal C1 123`. Earlier Bybit records retain the original decisions. Missing quotes and model output cannot be reconstructed.

## Why Gate

In one sample of 52 structured records across 45 symbols, 46 had a matching tradable Gate spot pair and 19 had a matching Bybit spot pair. This is a present-day catalog comparison. It includes repeated assets, forwards and edited snapshots. It does not measure eligibility at publication or fill rates. The separate manual wallet and analysis previews retain their existing Bybit feed so open holdings keep their original market.

Gate public spot rules determine exact base, USDT quote, tradable status, lot precision and market size bounds. [Public loan flags](https://www.gate.com/docs/developers/apiv4/en/unified/) screen simulated borrowing when required. They do not guarantee balances, account access, borrowable amounts or identity beyond a ticker. Missing or restricted pairs cannot fall back to another asset. Existing paper fees and interest remain estimates. No API key or private order endpoint is used.

## Price rule

For each edge of the published range, extend it by the smaller of 2% of that edge and one third of the distance to its adjacent exit. A long uses the stop below and TP1 above. A short reverses those levels. The rule reserves at least two thirds of each gap. That is a risk constraint chosen for testing, with no profitability claim.

For an entry of 0.0250–0.0260 with stop 0.0240 and TP1 at 0.0270, the paper band is approximately 0.024667–0.026333. In the sample above, the median allowance toward TP1 was 1.16%. The allowance exceeded 1% on 36 records. The fee and risk model still sizes from the observed entry.

## Timing and visibility

After verification, check the long ask or short bid immediately. Allow up to five seconds for a first fresh quote. If outside the band, sample the cached [Gate best bid and ask](https://www.gate.com/docs/developers/apiv4/ws/en/) every 30 seconds until five minutes after publication. Forwarded calls use their original time. A transient touch between samples can be missed. The stream remains connected for protective exits and immediate invalidation at stop or TP1. No repeated Hermes requests or polling of REST prices. Quotes older than four seconds cannot fill a position.

Cancel pending entries on edits, linked publisher exits, disabled channels, mode changes, pause, feed disconnect or monitor restart. No catch-up orders are submitted. Active positions retain their own exit rules. The optional historical study uses complete one-minute bars and a different entry proxy. It cannot establish a 30-second fill.

The owner journal records a validated model category, verification result, timings, relevant prices, watch checks and outcomes. It stores no raw model replies, private reasoning or channel captions. The controller sends private notices for watch starts, decisions and primary exits. Individual price retries stay in the timeline. Undelivered alerts retry for up to one hour and can repeat if an acknowledgement is lost. The journal remains available afterward. Historical studies send no entry notices.
