# Decision log · 28 December 2026

| Decision | Reason and consequence |
|---|---|
| Use the existing Ubuntu 24.04 ARM VM | Python 3.12 and systemd were available. No package installs, new cloud resources, Docker or paid AI required. Oracle billing was not inspected. |
| Use SSH with a dedicated filename | Use an owner-only key and verify the host fingerprint independently. |
| Simulate first | A borrowing toggle does not confirm API rights or legal eligibility. Only public GET requests are implemented. |
| Enforce 3× at entry | Gross paper trade value cannot exceed three times simulated equity at entry. One position at a time. The cap is not a target. Price moves can raise leverage later. This version does not continuously deleverage or set Bybit leverage. |
| Require explicit exits | Each practice signal needs a stop, one target, entry range and expiry in hours. No inferred exits, averaging down, partial targets or follow-up instructions. |
| Use transparent assumptions | Start with 1,000 virtual USDT, 0.5% planned risk, 0.1% fee per side and 0.01% borrowing cost per started hour. These are teaching examples, not verified Bybit rates. Size reserves fees and interest. A gap can lose more. |
| Use manual JSON first | Real channel IDs and formats are unknown. A label is not authentication. Do not forward third-party content into an AI model. Confirm permitted use before ingesting messages. |

## Open work before live trading

- Verify the applicable Turkish rules and Bybit account permissions for spot borrowing, short sales and automated orders. Cross or portfolio margin can expose other collateral. A dedicated account also needs eligibility checks.
- Obtain permitted examples for one channel. Authenticate source IDs from Telegram metadata. Test edits, duplicates, stale signals and conflicting updates. Reject futures prices that do not match the spot book.
- Model borrow availability, actual costs, lot sizes, depth, partial fills, portfolio collateral, margin calls and liquidation. Current debt is a calculation only. No repayment occurs.
- Require exchange-side protection, confirmed repayment including interest, reconciliation after disconnects, daily loss limits, a kill switch and monitoring. Simulate failures before any funded deployment. A polling loop cannot guarantee execution at stops.

## References

- [Oracle SSH setup](https://docs.oracle.com/en-us/iaas/Content/Compute/Tasks/accessinginstance.htm)
- [Bybit margin modes](https://www.bybit.com/en/help-center/article/FAQ-Spot-Margin-Trading)
- [Bybit borrowing and repayment](https://www.bybit.com/en/help-center/article/Borrowing-Repayment-UTA)
- [Bybit spot margin leverage](https://bybit-exchange.github.io/docs/v5/spot-margin-uta/set-leverage)
- [Telegram content terms](https://telegram.org/tos/content-licensing)
- [Turkish communiqué III-35/B.2, articles 9 and 14](https://www.mkk.com.tr/sites/default/files/2025-11/Kripto_Varlik_Hizmet_Saglayicilarin_Calisma_Usul_ve_Esaslari_ile_Sermaye_Yeterliligi_Hakkinda-Teblig.pdf)

## Telegram review · 28 December 2026

Scope was a sample of visible text and captions in the first five Signals folder entries. No chart interpretation. These are design recommendations only. Parser accuracy, source permissions and automated ingestion remain unverified. No raw posts or images are included.

| Channel | Observation | Proposed first test |
|---|---|---|
| Profile A | Signal ID, pair, direction, range, stop and multiple targets. Result replies can preview an earlier setup. | Group by channel and signal ID. A target-hit reply must never reopen the trade. |
| Profile B | English trade fields alongside Arabic news, warnings and re-entry instructions. A sampled long had a stop above entry. | Reject contradictory levels. Hold re-entry and mixed instructions for review. |
| Profile C | Entry zone, four targets and optional break-even guidance. Progress reports repeat the earlier setup in a quote. | Recognize the original setup separately from a result. Never move the stop solely on a reported fill. |
| Profile D | Two-sided scenarios and promotion. A preview named different assets in heading and body. | Skip analysis. Hold conflicting assets for review. No complete template established in this sample. |
| Profile E | Older news and conditional analysis with entry, target and SL. Latest visible post dated July 2025. | Test historical examples offline. Skip stale posts and never infer an immediate entry from a conditional setup. |

### Proposed processing order

1. Match stable channel IDs selected at setup. Pin order may change. Start at activation and deduplicate by channel and message ID. Preserve edit and reply relationships. Never trade backlog after reconnecting.
2. Use only the current text or caption. Exclude quoted previews, pinned banners, reactions and media. Skip empty captions. Handle an album once.
3. Classify new setup, update, cancellation, result, commentary or uncertain. Only an original setup may become a new candidate. Never combine unrelated posts. Keep follow-ups separate until reliably linked. Use actual fills for position management.
4. Require unambiguous symbol, direction, entry, stop and target list. For longs, stop below the entire entry range and targets above it. Reverse for shorts. Never repair decimals by guessing. Quarantine conditional or incomplete entries. Do not invent holding periods or target allocations.
5. Before simulation, check spot instrument, price, margin direction, borrowing and risk limits. The existing simulator requires one target and a duration. Preserve all targets in a future parser and hold multi-target candidates until allocation and expiry rules are defined.
6. Test each parser on permitted examples withheld from development. Track mistaken new entries separately from missed signals and reviews. Start with Profile A and Profile C in classification-only mode. No AI fallback or live trading is enabled.

## Credential storage · 28 December 2026

Installed telegram_setup.py as /usr/local/sbin/spotlab-telegram-setup owned by root, mode 700. A dummy systemd-creds host-key round trip succeeded. The installer creates /etc/spotlab with mode 700 and will store only encrypted app credentials in a mode 600 file. No real values were entered during testing. The local launcher pins the previously observed host fingerprint. This protects a copied credential file alone. The host key lives on the same VM. Root, passwordless sudo, or a full disk snapshot containing both can allow decryption. Keep any future agent separate from the Ubuntu administrator account.

## Telethon and market entry · 28 December 2026

- Verified metadata only. /etc/spotlab is root:root 700 and telegram-app is a nonempty root:root 600 file inaccessible directly to ubuntu. No credential decryption or Telegram login.
- Installed Ubuntu python3.12-venv and Telethon 1.46.0 in ~/spotlab-telegram-venv. Dependency check and import passed. Use requirements-telegram.txt to reproduce the environment.
- Oracle public BTCUSDT REST quote test via benchmark.py had 20 successes. Minimum 236.1 ms, median 239.3 ms, maximum 292.7 ms. This includes a new HTTPS request each time. Telegram delivery, parsing, borrowing, order submission and fills were not measured.
- Paper market entries use best ask for longs and best bid for shorts. Chose 1% either side of the signal range for initial testing. Reject prices beyond either boundary, at or through the stop or target. Recalculate quantity from the actual quote. No waiting order. The model assumes full size available at the best quote and cannot predict actual slippage.
- Future measurement should use Telethon NewMessage events, a continuously updated order book with a freshness check, and separate timings for event receipt, validated decision, submission, exchange acknowledgment and confirmed fill. Telegram message timestamps have limited precision. Report median and p95 with misses, partial fills and errors. Compare 0%, 1% and 2% on identical signals after costs. Exchange slippage limits are relative to current quotes and cannot alone guarantee a signal-relative price cap.

## Telegram timing experiment · 28 December 2026

The VM reported NTP synchronization. Cold unauthenticated MTProto connect took 985.8 ms. Five warm help.getNearestDc requests took 13.2, 11.7, 13.6, 12.5 and 13.3 ms (median 13.2 ms). The test used the initial Telegram data center. An authenticated session may use a different one. This is not delivery latency. Cold connection setup should not recur per event on a healthy persistent listener.

The interactive test compares Telegram whole-second message timestamps with Oracle receipt, allowing for timestamp precision and clock skew. It excludes phone-to-Telegram upload and does not reproduce channel fan-out. It separately times a live public Bybit quote and a synthetic paper plan. No actual signal parsing, borrowing, order acknowledgement or fill is measured. Three samples demonstrate the measurement path only.

## First authenticated timing results

The user completed three Saved Messages trials. Confirmed the encrypted session file is nonempty, root:root 600 and inaccessible directly to ubuntu. Paper service active.

| Trial | Telegram to handler estimate (ms) | Quote (ms) | Synthetic plan (ms) | Handler to decision (ms) | Estimated timestamp to decision (ms) |
|---|---:|---:|---:|---:|---:|
| 1 | 0–254 | 267.8 | 0.17 | 268.0 | 268.0–522.0 |
| 2 | 0–86 | 237.5 | 0.08 | 237.6 | 237.6–323.6 |
| 3 | 0–324 | 237.4 | 0.07 | 237.6 | 237.6–561.6 |

Ranges assume aligned server clocks and timestamps truncated to seconds. These do not establish a latency bound for other messages. No publishing-device upload, broadcast delivery, actual signal parser, account checks or exchange execution measured.

Follow-up benchmark_warm.py on Oracle alternated 10 fresh BTCUSDT quote requests with 10 on one verified reused connection after warmup. Fresh min/median/max 235.7/238.9/263.3 ms. Reused 230.4/232.3/243.3 ms. Median difference 6.6 ms. Next experiment should compare a continuously updated WebSocket bid/ask cache with REST, logging quote age and skipping stale quotes. No live execution changes.

## Passive monitoring launch · 28 December 2026 UTC

02:44:41 — Oracle authenticated the timing-only service with five fixed channel IDs. No history import. At 02:47:33 the service reconnected with deterministic classifiers and Bybit public-data checks. Restarts can miss posts. No credentials are included in the source bundle.

The live catalog contained 489 spot instruments, including 376 USDT pairs. Public margin support is separate from account borrowing eligibility. The WebSocket benchmark took 40 fresh BTC snapshots from cache over about five seconds, with median lookup time 4.38 microseconds and median quote age 298 ms (max 1334.6 ms). There were 164 updates across the watched books during that exercise and no reconnects. The 4-second freshness rule is for research only. On-demand pairs can take longer. At 02:48:03 the service had five fresh books and 1,373 updates. No channel posts had been recorded at the 02:48:08 check.

Seven monitor tests passed including synthetic Telethon updates for all five selected IDs and a rejected sixth ID. Real signals are still needed to evaluate accuracy. Profile D and Profile E templates are provisional. Record outcomes and latency but no raw text. Do not promote candidate matches to paper orders until signal coverage, multiple targets and expiry policy are resolved. See monitor/README.md.

## Matched paper portfolios · 28 December 2026

This supersedes the earlier observation-only decision. Keep the original practice sandbox separate. Reuse monitor/sizing.py for both size calculations. Run three concurrent virtual positions from a single strict, validated new Telegram setup. Use the smallest balance to keep quantity equal across styles. Hold the original stop constant and expire after 24 hours to compare target splits alone. Keep one group at a time, use residual allocation on short target lists, and record realized costs at each exit. See monitor/PAPER.md for the full table, methods and limitations.

No AI interpretation. Require an exact, complete template after classification. Profile D and Profile E remain review-only until an unambiguous original template is independently confirmed. Timing samples and public checks roll off after 30 days. Structured trial and fill history is retained for comparison. Synthetic replay verified duplicate suppression, profile gates, restart recovery, stale books, asynchronous entry checks and partial exits. No synthetic trades enter the production database.

## Private controls and Hermes · 28 December 2026

Installed the NousResearch/hermes-agent v1.1.2 release archive on Oracle. Python 3.12 lacked required dependencies in this release. The isolated CPython 3.14.11 environment successfully imported Hermes and OpenAI SDK 2.54.0. The shipped archive reports vunknown. Reproduction script in control/install-hermes.sh records the archive digest.

Chose a deterministic private Telegram interface that works independently of inference. The monitor exports a restricted summary. Its Telegram user ID authorizes the control bot. Commands cannot modify an existing position. The optional explanation worker accepts only numeric summaries through a private Unix socket. No tools, paid fallback, channel content, or automatic model calls. Confirmed the zero-tool configuration and tested the refusal path without free authorization. Service activation needs a dedicated BotFather token and Nous account authorization for AI. See control/README.md.

## GitHub migration, Docker and CI

Created a private, sanitized repository. The server uses the original private configuration. Checked-in channel IDs are synthetic and the service requires an external mapping. The offline replay found a working-directory dependency that was corrected by resolving settings and fixtures relative to their modules. The container passed all 30 tests locally. Runtime inspection confirmed UID 10001, zero effective capabilities and only loopback. See [deployment decision](DOCKER.md) and [milestones](MILESTONES.md).

## 16. Keep emergency exits separate from entry parsing

Use a strict command linked to an original signal and persist its identity before simulating a close. This lets a publisher end an existing trade without allowing edits to create exposure. Revalidate the protective stop at the final entry boundary. The trade-off is that free-form warnings require human attention. See monitor/PAPER.md for examples and monitor/test_exits.py for replay tests.

## 18. Owner questions about paper statistics

Route /ask over the existing single-request Unix socket. Export strategy results per numbered channel and final exit summaries from the monitor. The controller keeps the name mapping local and sends only the question and selected statistics. Validate statistics again inside the worker. Use independent questions, no model tools, verified free access and no paid fallback. A separate thread prevents slow inference from blocking paper controls. See control/README.md for limits, examples and verification.

## 20–22. Owner approvals, paper wallet and optional analysis

The owner chooses paper first. No exchange account or private API permission is required. Manual holdings use an explicit separate verb. All other purchases require a stop. The model never receives confirmation authority. Telegram binds approval to the owner, current preview, reply ID and deadline. A separate wallet avoids biasing the existing channel comparison.

Keep unparsed analysis out of automated admission. Source selection, review budget, caption disclosure, cooldown, stop distance, reward/risk, confirmation window and drift are editable from the private command menu. Analysis levels use a recent public range as a testable heuristic. Do not represent them as publisher instructions. The model may decline. The full flow, privacy limits and examples are in control/README.md.

## 24. Live channel selection

Keep the membership list separate from the AI review filter. Use the Telegram account's joined broadcast dialogs for discovery and bind the confirmation to the numeric peer. Retain disabled rows to keep stable C codes and history. Make new sources review-only. Withdraw unconfirmed proposals and pending market checks on removal while leaving existing stop and target processing active. See control/README.md for commands, reactivation and limitations.

## 26. Validate formats per source before automated paper admission

Previous profiles are examples of supported syntax. They no longer grant automatic paper admission. The monitor scans up to 200 recent posts for each newly tracked source. Exclude previously edited messages and replies from evidence. Use a bounded field vocabulary for layout discovery, only anonymized shapes for the model and independent approval per format. Unknown symbols, missing stop prices, new templates and uncertain model responses fail closed. See control/README.md for the validation commands and limitations.

The initial five-source audit covered 1,000 messages. One eligible structured example was found. No format met the three-example and live-observation threshold. The audit provides no estimate of accuracy and no evidence of profitability. Regression tests include missing instruments, wrong quote or base, ambiguous tickers, replay isolation, format drift, edits and cross-format approvals.

## #48 · Verify the full route of a missed signal

A live caption reached the monitor, but consent was off. The earlier log showed a local formatting error under the exchange label. Preserve the initial observation separately from the routing decision. Split live and history pages. Keep explicit enable and disable actions and show current channel permission in each picker.

Known position tickets can use descending entry endpoints, a target symbol and comma-separated exits. A narrow promotional footer is allowed at the end. For unfamiliar layouts, validate the model's numbers against labeled fields independent of field order and offer a one-time owner review only on agreement. Never invent an absolute stop from a relative instruction. Keep the original caption out of persisted diagnostics. Changes do not retroactively authorize entries.

### Sample audit

Read 100 recent posts per channel, eight channels. A keyword screen for direction, stop and target found 101 candidates. Only 51 passed the message eligibility checks on the retrieved versions. Edits can obscure original versions. This is a format audit, not labeled accuracy or trading performance.

| Channel | Eligible | Old strict match | New strict match | Gate catalog blocked before queue | Relative stop blocked | Jobs claimed | Review evidence among jobs | Unverified among jobs |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| C7 | 23 | 4 | 22 | 4 | 0 | 19 | 1 | 0 |
| C8 | 18 | 12 | 12 | 1 | 0 | 17 | 2 | 4 |
| C5 | 10 | 0 | 0 | 0 | 2 | 8 | 8 | 0 |
| Total | 51 | 16 | 34 | 5 | 2 | 44 | 11 | 4 |

For the routing test, replay each eligible caption as a fresh post against an in-memory registry with approval enabled, the current public Gate catalog and a mock queue consumer. Preserve forward delays. Count claimed jobs before model calls, daily quotas and downstream risk checks. Of 44 jobs, 29 matched known forms and 11 could support review if the model agreed. Four remained unverified. Five other channels had no eligible candidates under this screen. No raw messages were committed.

One separate free-model replay of the reported ticket matched all fields and opened an isolated simulation using the next minute's Gate open as a price proxy. Simulated duplicates and edits did not create another position. The proxy cannot establish the original executable price.

## #50 · Configurable capacity and paper receipts

The single-position rule in bf367cf simplified allocation for the original comparison. The five-check default in c1acf71 limited model calls during testing. Both were implementation choices. Neither came from a provider quota. The position setting now supersedes the original single-position constraint. Both defaults remain unchanged pending owner selection.

Keep position capacity in the monitor database and the automatic signal budget in the controller database. Change either through a confirmed owner action. Limit capacity to ten slots to leave room for quote watches on the existing feed. Split capital and stop-risk sizing across slots. Prioritize a single committed primary entry receipt over routine checks, and retain separate comparison outcomes for measurement. Failed batches roll back their notifications.

## #52 · Signal evidence, Gate markets and a three-month comparison

Hermes receives a filtered caption and returns up to the first three price targets. Python checks the complete ordered ladder, exact base symbol, side, entry interval and protective stop. Numeric below/above boundaries use the first valid tick strictly beyond the level. A conflicting decorated direction is resolved only for supported headers where one direction satisfies all prices. Never invent a decimal or match a similar symbol. An unspecified stop, missing entry or conflicting levels still block automatic entry.

Use the exact Gate spot market first. For a missing pair, explicit perpetual or a short without base borrowing, consider the matching linear USDT contract. Request fractional contract sizes, normalize to base units and enforce the configured ceiling, publisher upper bound and venue limits. A minimum above the ceiling blocks entry. Market changes clear the last quote. Active trials and watches retain their feed. Perpetual trials use price changes with the existing fee approximation and zero borrowing interest. Funding, margin tiers and liquidation are outside this paper model.

The private three-calendar-month study covered 1,361 posts and 181 reconstructed setups. Of 90 independent price entries, TP1/2/3 reached 44/28/20 before the original stop. Stops numbered 26/34/38 respectively. Other outcomes were price gaps or 24-hour expirations. Excluding changed, late, reply, unsafe and archive-only records left 50 entries. No historical captions were sent to a model. These counts are conditional on the parser and available data. They cannot establish live recognition accuracy or profitability.

Use monitor/study.py with UTC seconds, a verified Setup and chronologically sorted (timestamp, open, low, high, duration) observations. For spot deals repeat the price with zero duration. For one-minute candles use duration 60. The first observation after posting is eligible, then check at least 30 seconds apart for up to five minutes. Score each target independently for 24 hours. A gap over five minutes interrupts scoring. Ambiguous intrabar outcomes stay unresolved. The offline HTML template is populated by study.render with window metadata, numbered channels and private per-post results. Keep the generated file, captions, channel IDs and quote archives outside Git.
