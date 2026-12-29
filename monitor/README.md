# SpotLab signal monitor

The system service spotlab-monitor receives new channel updates on the Oracle VM. It cannot place orders. The original user service spotlab still monitors manually submitted paper positions separately. The listener has a dedicated [three-strategy journal](PAPER.md). It leaves the manual practice journal alone.

## Read the results

On the VM run the following from any terminal.

    sudo -u spotlabtg /usr/bin/python3 -IB /opt/spotlab-tg/monitor/report.py

To check service status and logs on the VM use

    systemctl is-active spotlab-monitor
    sudo -u spotlabtg /usr/bin/python3 -IB /opt/spotlab-tg/monitor/report.py
    sudo journalctl -u spotlab-monitor -n 20 --no-pager

A heartbeat updates every 10 seconds. The market update counter is cumulative since process start. A fresh book is a bid/ask snapshot no more than four seconds old. Compare two reports to verify that updates are increasing. A fresh heartbeat alone does not prove Telegram is delivering posts. No posts means there is no sample, not zero latency.

The timing database uses Telegram's whole-second post timestamp and Oracle wall time at the start of the handler. For observed difference d, the reported interval is max(0,d−1) through d seconds assuming aligned clocks and truncated timestamps. Negative readings are listed separately. The median uses all nonnegative posts per channel. Nearest-rank p95 appears after 20 samples. This includes news and individual album items, excludes edits, and does not measure phone upload, order acknowledgment or fills. A late update after a reconnect can increase the measured delay. History used by the isolated format audit does not count toward live latency.

## Follow a post through the code

The live listener now gates all automatic paper entries on [per-format approval](../control/README.md#automatic-format-validation). The original profiles below describe supported syntax only.

1. channels.json maps **marked Telethon IDs** to the five stable profiles. Changing folder order cannot add a new channel. Telegram login still gives access to the whole account. Application filters restrict processing to the selected IDs.
2. listener.py records the receive time before classifying text. Telethon delivers the current message body or caption without downloading the attached photo. Other chats are filtered out. The listener sends no chat messages and does not mark posts read.
3. signals.py separates replies, forwarded messages, edits, cancellations, results, re-entry instructions and commentary. Unknown formats remain unclassified or flagged. New candidates require a single pair and direction, positive ordered prices, an entry, a stop and at least one target. It does not guess missing levels. It does not interpret chart pixels, use Hermes or forward content to an AI provider.
4. pipeline.py deduplicates message IDs, supplied Profile A references and candidate album IDs. The first edit per message is recorded separately. Stale candidates older than five minutes skip public checks. An unrecognized symbol is never silently replaced with a similar one.
5. market.py refreshes the Bybit public spot catalog every ten minutes and stops accepting a catalog older than 15 minutes. It checks exact USDT listing, Trading status and public UTA margin flag. The startup watch list is BTC, ETH, FET, ONDO, HYPE and TAO against USDT, filtered by current eligibility. Up to 20 additional eligible pairs subscribe on demand. Cold candidates can wait up to five seconds for a snapshot. Books are cleared after disconnection. Reconnection uses backoff.
6. The best ask for a long or bid for a short must fit the configured 1% range buffer and both sides must remain between stop and first target. public_checks_only is a diagnostic result. It does not establish available liquidity, borrowing, collateral, account eligibility, sizing, target allocations, approval or execution. The signal monitor uses a separate settings.json snapshot. Keep it synchronized deliberately with the paper settings.

## Profile coverage

| Key | Channel | Recognized candidate pattern | Limitation |
|---|---|---|---|
| profile_d | Profile D | Explicit PAIR/USDT, LONG or SHORT, labeled entry, target and stop | Provisional. Observed two-sided analysis is skipped. A complete original entry has not been confirmed. |
| profile_a | Profile A | Signal ID, coin, direction, entry range, target list and stop | Unrecognized punctuation can cause review. |
| profile_b | Profile B | Hashtag ticker, English side and labels, numbered targets | Some Arabic warning and re-entry phrases are screened. Free-form Arabic orders are not interpreted. |
| profile_c | Profile C | Ticker and side, entry zone, numbered targets and stop-loss | Optional break-even language is not an instruction to move a stop. |
| profile_e | Profile E | Explicit pair and side with entry, target and SL | Provisional. Conditional analysis or implicit direction stays under review. |

The tests use invented levels, not a historical accuracy study. Inspect false negatives using examples you are permitted to share. No action is taken on an ambiguous update, a parser error or a positive match. Only an explicit template with successful public checks can launch a paper comparison.

## Storage and access

The service runs as spotlabtg. Systemd supplies two encrypted credentials at runtime. The original session is still account-wide and root or a sudo administrator can access it. The SQLite database at /var/lib/spotlab-monitor/samples.sqlite is inside a service-only directory. It stores IDs, timestamps, profile names, classification labels, recognized symbols and public check outcomes. No raw posts, captions, photos, codes or session keys are stored in it. Samples, references and checks are pruned hourly after 30 days. The heartbeat is a single overwritten row. Structured trial and fill records are kept separately in the same database for the lifetime of the experiment. No backfill occurs during downtime.

Stop and disable monitoring with sudo systemctl disable --now spotlab-monitor. Restore it with sudo systemctl enable --now spotlab-monitor. Stop it before using the old interactive login or Saved Messages timing helper. The login wrapper refuses a concurrent run while the monitor is active. Revoke the session via Telegram Settings → Devices if needed. Stopping the service does not erase its database or revoke the session.

## Reproduce on this provisioned Oracle host

This presumes the existing spotlabtg user, encrypted credentials and root-owned /opt/spotlab-tg/venv. From a trusted unpacked spotlab/monitor directory on the VM run

    sudo /opt/spotlab-tg/venv/bin/pip install -r requirements.txt
    /opt/spotlab-tg/venv/bin/python -B -m unittest -v
    sudo install -d -m755 /opt/spotlab-tg/monitor
    sudo install -m644 *.py *.json *.md /opt/spotlab-tg/monitor/
    sudo install -m644 spotlab-monitor.service /etc/systemd/system/
    sudo install -m700 ../telegram/launcher.py /usr/local/sbin/spotlab-telegram
    sudo systemctl daemon-reload
    # Provision /etc/spotlab-channels.json and the control directories first.
    sudo systemctl enable spotlab-monitor
    sudo systemctl restart spotlab-monitor

To run the public-only feed exercise from the installed directory use /opt/spotlab-tg/venv/bin/python -B bench_feed.py. The temporary benchmark does not connect to Telegram. A service restart briefly interrupts collection.

## References

- [Bybit order book snapshots](https://bybit-exchange.github.io/docs/v5/websocket/public/orderbook)
- [Bybit connection and heartbeat](https://bybit-exchange.github.io/docs/v5/ws/connect)
- [Bybit instrument definitions](https://bybit-exchange.github.io/docs/v5/market/instrument)
- [Telethon message events](https://docs.telethon.dev/en/stable/modules/events.html)
