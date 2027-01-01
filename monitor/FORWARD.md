# The 90-day paper study

The question is whether a subscriber could have acted on a signal as first published. Freeze the original, keep corrections and exits in time order, and compare against independent public prices. No exchange credentials, order API, new model calls or historical trade submissions are part of this recorder.

## Cohort and evidence

The first launch stores a UTC start and exclusive end exactly 90 days apart in forward.sqlite. Restarts reuse them. The cohort follows the active Telegram channel list. The heartbeat records membership every 30 seconds. Changes to the list affect coverage and must be disclosed when comparing channels.

* The listener writes every delivered channel post in scope before the parser runs, including rejected text, forwards and captions. It keeps text, timestamps, channel and message keys, reply, album and forwarding metadata. It does not save image files or read charts.
* The observations table is append-only. Each original has one (peer, mid) identity. Edits get separate rows even in the same second. A first delivery already edited is labelled first_seen_edited. A channel deletion leaves a delete record and withdraws pending work. It does not erase a loss or establish an exit price. Decisions hold the initial classification. The existing samples.sqlite journal and trials contain subsequent paper activity.
* Approximately every 15 minutes the listener checks the trailing day. It checks the full in-scope history on startup and roughly daily. Recovered snapshots and revisions never enter the execution pipeline. Absence on a completed scan is marked missing, separately from a Telegram deletion.
* [Telegram deletion events can be absent](https://docs.telethon.dev/en/stable/modules/events.html#telethon.events.messagedeleted.MessageDeleted). A message published and removed between observations can be lost. History cannot reconstruct unseen original wording or intermediate edits. Report failed scans, heartbeat gaps over 90 seconds, orphan deletions and recovered-only records. A healthy heartbeat alone cannot prove completeness.

## Public market evidence

An independent worker reads candidate symbols and parser results. It checks exact USDT markets in the [Gate public API](https://www.gate.com/docs/developers/apiv4/en/). A symbol hint is permission to collect data only. Unlisted instruments, ambiguous identifiers and missed tickers need review. A message with no identifiable symbol still has a text record.

* The worker subscribes to spot and USDT perpetual best bids and asks where listed. It stores one-second open, extremes, close, update counts, first and last exchange timestamps and first receipt time for active candidates. BTC provides a one-minute connection reference on both feeds between signals. Only intervals with updates have rows.
* The study follows each identified market through five minutes for entry plus 24 hours after that, measured from publication. It collects one-minute spot and perpetual trade candles and perpetual mark candles, including the publication minute. The worker allows a 24-hour and 15-minute tail after the last eligible post. Late discoveries can recover candles, never the original live book. Check errors for sparse data even on completed tracks.
* No quote proves a fill. Ignore pre-receipt moves in a partial candle. A long enters at the ask and exits at the bid, reversed for shorts. If timing, depth or target versus stop order cannot be established, flag uncertainty. Do not invent ticks, assume a favorable sequence or treat missing data as zero return.

## Evaluation plan

Audit one channel at a time against original posts, including parser rejections. Publish counts of originals, updates, exits, duplicate signals, missed setups, missing markets, missing prices, unfilled and unresolved cases before presenting returns. Keep any manually corrected interpretation separate from the live system result.

For the later comparison use six independent paper accounts per channel, one per TP1/TP2/TP3 exit and 3x/10x ceiling. Each starts with 1,000 USDT and allocates 100 USDT margin per entry subject to available capital. Apply the signal leverage rule and round down under the ceiling. Require a stop and the selected target. Record missing targets separately. Report total return as 100 times (ending equity / 1000 minus 1), with drawdown and unresolved exposure. Label 0.008% per side as a scenario assumption, disclose funding and liquidation assumptions, and apply no arbitrary extra slippage penalty. These comparison rules leave the running paper bot's existing sizing and settings unchanged. The recorder does not automatically generate the final return report.

## Operations

Install listener.py, forward.py, forward_prices.py and forward_backup.py alongside the existing monitor. Keep SPOTLAB_CHANNELS pointed at the private configuration. Install forward.conf in the spotlab-monitor.service.d directory and the price service, backup service and timer under /etc/systemd/system. Only restart the monitor when no pending entries or active trials need protection. After installing the files on the host, use

```sh
sudo systemctl daemon-reload
sudo systemctl restart spotlab-monitor
sudo systemctl enable --now spotlab-prices.service spotlab-forward-backup.timer
sudo systemctl start spotlab-forward-backup.service
sudo -u spotlabtg /opt/spotlab-tg/venv/bin/python -IB /opt/spotlab-tg/monitor/forward.py
systemctl is-active spotlab-monitor spotlab-prices spotlab-forward-backup.timer
```

During capture, check that both heartbeat times advance, both reference feeds update, and each enabled channel has recent successful scans. Investigate warnings in prices.sqlite and failures in the systemd journal. The listener continues normal paper operation after capture ends.

All databases remain under /var/lib/spotlab-monitor with owner-only permissions. At 03:10 UTC the timer rotates two local backup slots via SQLite online backups with integrity checks and per-file atomic replacement. The backups share the same disk and are not disaster recovery. Backups cease updating three days after cutoff. Keep the data private. Never commit captions, session material, identifiers or databases. To restore, stop writers, preserve current files including WAL sidecars and verify a copy in a separate directory before a controlled replacement. Never delete the window to restart a study.

Run ./verify.sh for offline regression tests. The Telethon event fixtures exercise repeat deliveries, successive edits and channel-specific deletions. Separately verify streaming and candle ingestion with a fictional post in a temporary directory outside live state.
