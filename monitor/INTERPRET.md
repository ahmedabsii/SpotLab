# Interpreting a signal

SpotLab uses the Hermes auxiliary client and its Nous login for one bounded completion. It does not run a conversational agent loop on publisher text. The complete instructions are in [SIGNAL](../control/explain.py). Tools, retries and paid fallback are absent from this call. The worker checks free account status and current zero prices before requesting a model ending in `:free`. If the installed Hermes client changes or refuses a request, the ticket cannot advance.

## Version 1

A fictional new entry looks like this.

```json
{"v":1,"kind":"trade","base":"BTC","side":"LONG","entry":["100","101"],"stop":"95","targets":["105","110"]}
```

A non-entry has exactly two fields.

```json
{"v":1,"kind":"update"}
```

Other non-entry kinds are `analysis`, `conditional`, `exit`, `incomplete` and `other`. Even an exit classification has no authority to close anything. Linked urgent exit commands continue through the dedicated local handler without waiting for inference.

## Follow a post through the code

1. The listener receives text or a media caption from a tracked channel. The local parser records a live observation. Channel addition and startup never initiate learning scans. Replies, edits, stale posts and unsafe formatting cannot become new entries. Ticket-like misses with stop and entry language can also reach interpretation. Ordinary chatter stays local. Existing optional analysis reviews have a separate owner-confirmation flow.
2. The controller checks consent, selected sources, pause state and the daily counter. It sends a filtered caption without channel IDs, links or handles. It charges one slot before requesting a completion. The monitor holds a one-use random job key for up to 90 seconds. An edit or channel withdrawal invalidates the job.
3. [verify](interpret.py) rejects malformed JSON, duplicate keys, extra fields, missing stops, numeric coercions and conflicting values. Python reconstructs the setup from the original text. It compares the exact base, side, both bounds, stop and every ordered target as decimals. For alternative wordings such as a direction before an explicit USDT pair and inline price labels, a second independent extractor requires matching fields and a single-use owner preview. Unknown or conflicting evidence stays blocked. No model-supplied code, symbol aliases, leverage or budget are accepted.
4. Only an approved channel can advance, beginning with future signals. There is no minimum example count or format approval. Python checks current spot instrument identity, margin eligibility, fresh quotes, price tolerance, stop and target placement, duplication, age and pause status. The existing paper engine caps leverage at 3x and simulates three strategies. No authenticated exchange orders exist in this path.

Use `/settings signals 5` and reply yes to the preview. Range 0–50 per UTC day. Zero stops these checks and blocks new automatic paper entries. Reviews and captions must both be on. Source selection applies to both. This counter excludes /ask, drafts, analysis reviews and operator audits. The monitor stores verification status and elapsed milliseconds in `interpretations`. A verified result can still be blocked at admission.

## Replay

An operator can create `audit.once` in the monitor state directory and restart the monitor. [audit.py](audit.py) consumes that flag, re-fetches historical IDs from active channels and writes aggregate timing and counts to `audit.json`. It cannot call paper admission. It retains at most three example messages in memory for ten minutes, one short eligible example per selected class. No model call happens automatically during replay. Each sample is claimable once through the local owner-checked socket. Never commit captions, IDs, session files or credentials.

## First audit results

The local replay re-fetched 1,000 original IDs from five channels. No IDs were missing. All 1,000 status labels agreed with the earlier run. The prior database retained labels and IDs, so identical source text cannot be established.

| Status | Count |
| --- | ---: |
| Previously edited | 297 |
| Analysis | 209 |
| Replies | 199 |
| Other | 183 |
| Updates | 69 |
| Unmatched ticket language | 21 |
| Wrong market | 11 |
| No text | 6 |
| Relative stop | 4 |
| Complete supported ticket with listed pair | 1 |

Local recognition and cached catalog checks took 0.00488 ms at the median and 0.703683 ms at p95. These timings exclude fetching Telegram messages and waiting for a quote. The many immediate metadata exclusions lower the median.

The operator limited testing to three attempts. The first eligible short caption in each of three Python categories was selected, so the sample is intentionally biased.

| Local category | Hermes outcome | Socket round trip |
| --- | --- | ---: |
| Listed ticket | All required fields verified, including three targets | 5.166 s |
| Analysis | Connection dropped before completion | unavailable |
| Update | Analysis, no entry. The caption used “closed” in market commentary | 6.262 s |

Both completed calls agreed on entry eligibility. One class label differed. The sample cannot estimate precision or recall, and identical local labels measure repeatability only. No model test was retried. The controller now serializes requests and waits for the worker to close the connection. This change was checked offline using a mock. Realtime verification outcomes are available with `/validate C1` for each channel over the last 24 hours. Those timings include queuing. A model timeout, dropped request or quota limit can cause a missed entry.

## Single-ticket paper entry verification

A subsequent operator test fetched one previously listed ticket from an active channel. It reconstructed a fresh Telethon event from its filtered caption in an isolated process. The process used an empty SQLite memory database, the normal listener callbacks, a temporary channel approval, public market metadata and a single request to the deployed free Hermes socket. It called the same signal claim and completion handlers directly. It never inserted history into the active paper ledger.

The historical next-minute opening price exceeded the 1% entry tolerance. This proxy failed the price check. It does not establish the bid or ask when the signal was first received. A controlled quote at the published entry then exercised all three paper strategies. The model round trip took 7.53 seconds. There were three entries, three partial TP1 fills and three protective stops on the remaining quantities. Redelivering the model answer, original event and edited event produced no additional entries. All exit prices were synthetic.

The test excludes live Telegram delivery, controller polling delays and the live order book at publication. Only a future eligible post in an approved channel can demonstrate that path. Check /validate, /checks and /open. The operator request used one free completion outside the daily automated counter.

The offline suite runs [a synthetic rehearsal](test_replay_entry.py) without credentials or model access. For an explicitly authorized operator replay, stage code 3 in the monitor state directory as audit.single and restart the monitor. The ticket must be an active C3 history record that still passes local parsing. Within ten minutes the controller account can run the installed replay_entry.py with the monitor interpreter and the --single-free-check option once. The tool consumes the staged sample before inference. No automatic retry runs.

## Measuring missed signals

Open `/signals` in the private bot and choose a channel. Tap Previous or Next, then a post number to see its [decision timeline](ENTRY.md). Each row shows the original post number, its origin, market or exclusion status, and any model or admission outcome. Prices appear when the parser can reconstruct the ticket. A historical row cannot create a position. New posts are logged automatically. An optional `/backtest C1` can populate historical records. The journal contains extracted values and decisions, with no message text. A record marked listed passed the instrument check at inspection time. It still needs the other entry checks.

For a coverage check, select a consecutive window before looking at parser results. Review text and captions for publications that present a new trade with direction, entry, targets and a stop, including contradictory attempts. Label result announcements, incomplete directional hints, news and commentary separately. A publisher's later edits and reposts may change the visible evidence. Count posts separately from unique trades. Do not infer a profitable trading history from parser results.

### Retrospective 200-post check

| Stage | Result |
| --- | ---: |
| Ticket-like posts identified by caption review | 58 |
| Previous Python routing candidates before budget checks | 35 |
| Previous independently verified layouts | 0 |
| Revised ticket detections | 58 |
| Structured with validated numeric fields | 50 |
| Structured with supported ticker length | 48 |
| Original eligible message type and supported structure | 29 |
| Passed current public listing and margin checks | 10 |
| Passed a next-minute price proxy | 7 |
| Free model calls on this window | 1 |

The two common layouts use a directional heading with numbered targets or a separate coin and direction with labeled targets. The old code rejected both. The update permits narrow field decorations and both orders of entry endpoints. Python still rejects invented values, missing stops and substituted assets. The list preserves two one-character symbols as unsupported. Among the remaining eight attempts, two had conflicting directions, three had inconsistent numbers and three used unsupported notation.

After excluding edits, forwards and replies first, 35 ticket-like posts remained. Six had structural or ticker issues, 17 lacked a current matching listing and two lacked the required margin flag. Three of the ten remaining setups failed the price proxy. The proxy uses the next full minute open with a one-tick spread. It does not reconstruct the actual quote at receipt.

The layouts were developed against the same window. The 58 matches are a regression result, not a blind estimate of future recall. The evaluation scored two hundred posts locally. It did not send the full set to a model. One selected eligible ticket passed free model verification and opened all three simulations in an isolated database. The test used synthetic exit quotes. The running ledger, daily request limit, occupied-position check and cooldown remain separate constraints. Use a later unseen window to estimate future coverage.

## Ten-day paper replay (#36)

An operator can place the numeric active source code in audit.window beside the audit marker before monitor startup. The service consumes it once and writes audit.sample in its protected state directory. Keep the service umask at 0077. The window covers the previous 864000 seconds, excluding the end. Review locally and label all posts before selecting five unique tickets by one-based index, newest first. Never commit the sample.

Pipe the sample on stdin to the installed replay_window.py as the control service user with --five-free-checks followed by those five numbers. This explicitly requests up to five free calls outside normal daily scheduling. It checks consent, pause and source settings. Remove the temporary sample after recording results. No background sampling is enabled by this change.

Of 28 posts, eight were entry calls, 13 target updates and seven other posts. Seven calls were structurally readable. Three unedited originals passed intake. Four edited snapshots and one forward were excluded. No non-entry passed. The forward also had unsupported target numbering.

All three originals and the two newest edited snapshots passed as fresh simulated events. The five free calls took 6.136, 6.182, 6.329, 6.074 and 6.515 seconds. Event to paper entry took 6.140, 6.184, 6.331, 6.076 and 6.518 seconds. Each opened three variants in memory, blocked duplicates and followed simulated TP1 then stop exits. Separate ledgers, assumed listings and midpoint quotes isolate interpretation. This excludes delivery, service polling, liquidity and real portfolio constraints. Historical edits cannot establish what arrived originally. This small regression sample overlaps prior development data.

## Forwarded signals (issue #40)

The receiving channel must already be tracked, approved for paper trading and allowed by the owner’s signal settings. Forwarding a post does not follow or approve its origin. Use `/signals C1` to see forwarded ticket counts and decisions. Historical rows remain read-only. The counts include repeated posts, while model requests are deduplicated.

Telegram must provide the original date. Both the forwarding delay and age at model dispatch are limited to 120 seconds. A copy first forwarded after this window cannot revive an old entry. On model dispatch the monitor reserves the original channel and post number when available, plus a hash of the filtered caption with the original second. These local references persist across restarts for 30 days. Hidden origins and rewritten copies can make reliable matching impossible. Identical captions in the same second can also collide.

Every verified forward requires an explicit one-time owner confirmation. A preview can be suppressed by an existing pending request. No confirmation means no entry. The usual market, stop, risk and duplicate checks still apply. Forwarded close instructions never control existing positions. Unsupported numbering remains blocked. Backtests label qualifying forwarded posts separately and do not grant consent. An isolated replay can simulate a confirmation only in its in-memory fixture.
