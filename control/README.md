# Private Telegram dashboard and Hermes

The monitor and its channel profiles work independently of the control bot. The controller uses a new BotFather bot. It reads a summary updated every ten seconds. The owner ID comes from the existing authenticated Telegram account. The first person to contact the bot cannot claim it.

## Activate on the VM

1. Open [@BotFather](https://t.me/BotFather), send /newbot and choose a name and a username ending in bot. Keep the token private. Use a fresh bot with no webhook. Optionally disable group joins in BotFather.
2. Run the first command below and paste the token into the hidden terminal prompt. The helper checks the bot using getMe, rejects an existing webhook and stores the encrypted token under /etc/spotlab. The host administrator can decrypt it.
3. Open the displayed bot URL from the same Telegram account used for monitoring. Send /start, /status and /results in its private chat.
4. Run the second command. Open the official Nous device sign-in URL printed in the terminal. Choose the free account. Do not buy credits, enable top-ups or share the code. OAuth credentials stay under the separate spotlabai account.

    sudo /usr/local/sbin/spotlab-bot-setup

    sudo -Hu spotlabai /var/lib/spotlabai/release/venv314/bin/hermes auth add nous --type oauth --no-browser

## Commands

| Command | Effect |
|---|---|
| /status | Shows market health and whether paper entries are enabled. |
| /dashboard | [Compare channels](../monitor/DASHBOARD.md), inspect missed signals and review stop fills. Use /dashboard C1 for one channel. |
| /signals | Browse channel records with Previous and Next. Tap a post number for its timeline. |
| /signal C1 123 | Inspect [Hermes classification, checks and entry outcome](../monitor/ENTRY.md). |
| /channels | Shows tracked channels and permanent C codes. |
| /checks | Shows aggregate reasons for entry decisions. |
| /open | Lists channel positions and the manual wallet, including unprotected holdings. |
| /results | Shows closed channel results and separate realized manual results. |
| /pause | Blocks future entries. Existing positions keep their exits. |
| /resume | Re-enables eligible entries if the monitor is fresh. |
| /ask <question> | Sends one question and numbered paper statistics to free Hermes. |
| /explain | Sends only three sets of numeric closed-trial totals to Hermes for a short explanation. Requires at least one close and verified free access. |

The controller accepts only direct private messages with matching sender and chat IDs, rejects forwarded commands, and ignores messages over two minutes old. It opens no public port. It cannot submit exchange orders, run shell commands, change exchange leverage or retrieve the Telegram session. A bot username can be discoverable even when access is restricted.

## Asking Hermes

Open the bot's private chat from the Telegram account used for monitoring. Send one complete question per message, up to 1,000 characters after the command. Each question starts fresh. The worker does not receive previous chat turns. Questions work even before the first simulation closes.

    /ask How many simulations are open? Explain the difference between a signal and a simulation.
    /ask Compare conservative, balanced and aggressive results. Is the sample large enough to draw conclusions?
    /ask Which channel has the highest balanced win rate? Show wins and closes.
    /ask What was the last exit reason for each strategy?

Use /channels for the local mapping from active C codes to your channel aliases. Refer to those codes in questions to avoid sharing names. The controller sends your question verbatim and selected snapshot data through Hermes to Nous. Never include passwords, keys, private captions or identifying details. Telegram and the provider can process the text. The controller does not pass your account ID, channel aliases, message history, position descriptions, credentials or database to the worker.

The snapshot includes the open simulation count, 30-day post and candidate counts, all-time wins, closes and net simulated USDT by channel and strategy, and the latest final exit reason and whole-trade net per strategy when available. See [channel trading modes](../monitor/PAPER.md#channel-trading-modes) for /mode, /leverage, /protection and /performance. Only available targets are compared. The snapshot cannot establish why a market moved. Verify numbers with /results, /open and /channels.

The bot checks the sender, private chat, message age and snapshot freshness. It handles one AI request at a time so /status and /pause remain usable. The isolated worker verifies free account status and zero pricing for an explicit :free model on each request. Tools and paid fallback are disabled. A failed check, timeout or unavailable quota returns an error. Try again later or use the local commands. /ask cannot change settings or place orders. Send /pause or /resume separately to control paper entries.

Run the controller tests from the control directory with `python3 -m unittest -v test_control`. They use mocks. To verify a deployment, try /ask followed by a question about open simulations and compare the answer with /open.

## Architecture and maintenance

spotlabtg writes a restricted snapshot containing the owner ID, statistics and temporary filtered review candidates. spotlabctl can read the snapshot but cannot open the monitor database or Telegram session. A persistent pause file is the only control input. spotlabai handles a single local socket request with tools disabled and without access to the bot token. The worker requires a free Nous account, an explicit :free model and zero prompt and completion pricing. A provider outage or rejected check leaves local commands usable. The price check is a guard, not a provider spending limit. The service does not configure payments.

The pinned release is NousResearch/hermes-agent v1.1.2 using Python 3.14.11. Its archive CLI printed vunknown, so the release tag and archive checksum are recorded. The installation script expects the previously provisioned Ubuntu monitor and users. Inspect it before running with administrator access.

    systemctl is-active spotlab-monitor spotlab-explain.socket spotlab-control
    sudo journalctl -u spotlab-control -n 15 --no-pager
    sudo systemctl disable --now spotlab-control spotlab-explain.socket

Stopping the controller does not reset a previous pause. Resume before disabling if appropriate. To revoke access use BotFather's token revocation and the Nous account's connected apps. No user secrets belong in Git or chat.

## Manual paper orders and analysis reviews

Type `/` in the owner's private chat. On startup the controller registers the command list for that chat and verifies it through Telegram. The commands still work when a Telegram client has cached an older menu.

### Start with the buttons

Send `/start` to open the paper menu. **New order** opens the same guide as `/order`. Choose Buy with stop, Hold without stop or Sell holding. Enter a ticker, then tap a preset or type the requested number. For a buy, enter the stop percentage and choose a target or Skip. A sale covers the whole selected holding. Use Back to revise an answer. Edit invalidates the preview and returns to the last question. Confirm applies only to the current preview.

Each question expires after three minutes. The separate confirmation timer starts when the preview is prepared. Opening the guide preserves an active preview. Cancel that preview first to start over. The guide uses public Bybit spot quotes and no model calls. Channel simulations use Gate data separately.

- **Positions** shows channel positions, manual cash, holdings and recent manual closes. **Results** includes realized performance. **Dashboard** compares channels only.
- **Settings → Trading modes** groups channel targets, leverage caps and stop protection. **Preferences** shows editable values. Use Telegram Reply when prompted for a value.
- **Channels** groups search, tracking and automation controls. **Ask Hermes** sends only an explicit reply to its question prompt with channel statistics. Use `/cancel` to exit.

### Optional typed shortcuts

1. Send `/draft Buy Bitcoin with 100 USDT, stop loss 2%, take profit 5%`. The question goes to free Hermes. The response must match a narrow order format and the amount and percentage values in the request. Check the asset and which percentage was assigned to each exit. A model can misunderstand the wording.
2. Alternatively send `/order buy BTC with 100 USDT SL 2% TP 5%` or `/order convert 100 USDT to BTC SL 2% TP 5%`. These routes use Python and public quotes without an AI call.
3. Check the paper label, side, asset, size, fee and exit prices. Use Telegram's Reply action on that exact preview and type `yes`. A standalone yes does nothing. Send `/cancel` or `no` to discard the pending action. A new order replaces the previous preview. Approval expires, is consumed once and cannot survive a controller restart.
4. Check `/portfolio` for remaining manual cash, holdings and the last three manual closes. Use `/order sell BTC` to preview selling the entire manual BTC position, then confirm. The wallet and channel strategies have separate ledgers. /results reports each separately.

Choosing Hold without stop or typing `/order hold BTC with 100 USDT` explicitly requests a holding with no automatic stop or target. Review the warning and confirm it. Ordinary manual buys require a stop. Hermes cannot create a holding. The manual wallet starts with 1,000 virtual USDT, uses 1× spot, and allows five different assets, one position each. Direct asset-to-asset conversions, live account balances, withdrawals, borrowing and private Bybit API calls are unavailable. To rotate between assets, confirm a sale to USDT and then a separate purchase.

Python caches [instrument rules](https://bybit-exchange.github.io/docs/v5/market/instrument) for 15 minutes and refreshes them at confirmation. It uses the public [order book](https://bybit-exchange.github.io/docs/v5/market/orderbook) for an executable-side estimate, rejects stale quotes and checks best-level size. Buying with 100 USDT at an illustrative price of 100 sets a 2% stop at 98 and 5% target at 105. Quantity rounds down to fit the budget including the simulated 0.1% fee. Stops round up to the tick and targets round down. Size and percentages recalculate from the confirmation quote within the allowed drift. Confirming includes the automatic exits shown. The controller checks protected positions at the bid in a loop with a three-second delay between passes. Outages, thin markets and polling gaps can cause missed triggers or worse fills. Automatic exits assume the full remaining quantity can fill at the observed bid.

### Optional channel reviews

The three-strategy experiment requires channel consent. This extra path only handles selected posts that did not pass the normal parser. An analysis label alone never opens a position. A fresh single-symbol post with trading cues can be considered. The filter skips forwards, replies, edits, common conditional language, promotions, results and conflicting directions. No chart pixels are used. Edits withdraw queued proposals when observed. Deleted posts and unrelated follow-up messages are not a reliable cancellation mechanism.

The monitor holds up to 25 filtered candidates for five minutes in memory and in the restricted local snapshot. It strips recognized links, handles and contact entities. Names and other sensitive information can remain. The snapshot can persist until the next successful publish. Filtered text stays out of the sample journal. The controller stores review IDs for deduplication. With reviews enabled, only selected facts and public market data go to Nous unless caption sharing is also enabled. With captions enabled, filtered candidate text also goes to Nous. Treat channel content and model output as untrusted. Only share material you have permission to process.

The controller estimates stop and target distances from the low and high of 20 completed [15-minute candles](https://bybit-exchange.github.io/docs/v5/market/kline). These are experimental levels, separate from publisher instructions. It rejects unsuitable ranges and checks the estimated reward relative to risk after modeled fees. Free Hermes can abstain or return a case and counterargument. Unsupported replies, missing data and model failures produce no order. The controller rechecks the source snapshot, price and risk before a paper fill. This path supports long spot proposals only. Every accepted proposal needs a direct owner reply and uses the manual wallet. A rationale can be mistaken and does not establish profitability.

### Customize from Telegram

Open Settings → Preferences to see current values and select a limit. Send a change and reply `yes` directly to its preview. A setting change replaces any pending order. Settings persist in the controller's manual.sqlite database. New installations start with reviews and caption sharing off. The following commands show how to customize them.

| Example | Effect |
|---|---|
| `/settings reviews on` | Enable AI review proposals. Use off to disable. |
| `/settings captions on` | Share filtered captions with Nous. Use off for facts only. |
| `/settings budget 50` | Set review budget in paper USDT, 5–1,000. |
| `/settings sources C1,C3` | Review selected channels from /channels, or use all. Does not change the automated experiment. |
| `/settings cooldown 5` | Minimum minutes between AI review attempts, 1–60. |
| `/settings maxstop 5` | Maximum proposed stop distance in percent, 1–10. |
| `/settings reward 1.5` | Minimum estimated reward/risk, 1–5. |
| `/settings ttl 60` | Confirmation lifetime in seconds, 15–180. |
| `/settings drift 0.25` | Maximum confirmation price change in percent, 0.05–1. |

The /pause command blocks new entries and reviews while exits continue. /resume restores entries. The bot keeps the original commands separate from AI responses. Neither Hermes nor a channel can issue a confirmation.

## Manage monitored channels

Use the controller from the owner's private chat. Type `/` to see available commands. Changes take effect without a server restart. The bot cannot join or leave Telegram channels for you.

1. Send `/channels` to see tracked channels and their permanent codes. Use `/channels 2` for the next page.
2. To add a public channel you already follow, send `/addchannel @username` or `/addchannel https://t.me/username`. For a private channel, send `/findchannel name` and copy its signed numeric ID into `/addchannel -1001234567890`. Search covers joined broadcast channels and returns the first twelve matches. Use a narrower search if needed. Never send an invite link.
3. Verify the title and ID, then reply `yes` to that specific preview before it expires. Use `/cancel` to discard a pending change. A new change replaces any outstanding action.
4. To stop tracking a channel, send `/removechannel C2` with its actual code and confirm. Use `/addchannel C2` and confirm to restore it while you are still a member.

Confirming a new channel enables monitoring and automatic **paper** entries for independently verified future signals. Check the preview before you confirm. No history is loaded. A removed channel needs a new confirmation to restore it. A custom list under `/settings sources` applies to both signal interpretation and optional analysis reviews.

Removal blocks future posts, manual review proposals and entries awaiting prices from that source. It also stops publisher exit instructions. Existing positions retain their configured price exits. Unprotected manual holdings still require a manual sale. Historical results remain in lifetime totals and do not change channel codes. Removing the last channel leaves the monitor idle until one is added.

The listener stores the registry in its own SQLite database. The original JSON file seeds it on first run. Editing that file later does not override owner changes. A restricted local Unix socket handles channel discovery and single-use changes. Only the monitor uses the Telegram user session. Channel titles and peer IDs stay out of the statistical model prompt. Search results go only to the owner.

## Channel consent and review

Existing channels remain monitored after migration. Legacy layout IDs and scans no longer control admission. Channel consent never grants access to a real account. Global pause, source selection, caption consent, AI limits and risk checks still apply. Optional analysis suggestions continue to require separate confirmation.

| Command | Action |
|---|---|
| `/validate` | Choose a channel. `/validate C1` opens its report directly. |
| `/signals C1` | Show ticket records and blocked reasons. Append a page number or use /signals to pick a channel. |
| `/approve C1` | Preview enabling automatic paper entries for future verified signals. |
| `/disable C1` | Withdraw pending entries and disable automation. Keep monitoring and price exits. |
| `/backtest C1` | Request the historical study below. |
| `/usage` | See the local signal request allowance and UTC reset. Provider credits are unavailable. |
| `/settings signals 5` | Set the local automatic signal check limit from 0 to 1,000 per UTC day. Zero blocks automatic entries. |

Confirm or Cancel buttons are bound to the exact private preview and the authenticated owner. A direct reply of yes also works. A standalone yes cannot authorize an order. A new change can replace a pending preview. Restarts clear outstanding previews. The former /examples command redirects to channel validation. Ordinary text gets local guidance. Use /ask explicitly to send a question and channel statistics to the free model. Usage questions are handled locally.

### Optional history study

Only an explicit backtest requests up to 200 recent posts for a channel. The worker uses local field recognition, current instrument eligibility and public spot prices. It checks at most the ten newest supported tickets. A simulated entry requires the next full one-minute candle to open inside the published entry range. The study checks the next 60 candles for the first target or protective stop. A candle touching both is ambiguous. Missing prices, recent posts and missed entries are reported separately.

The study uses no model tokens and cannot open positions or grant consent. It excludes spreads, fees, publisher exits, intraminute sequencing and changes in historical listing eligibility. Results describe this limited sample. They do not estimate the three strategies’ profitability.

**Symbol safety.** Automatic paper entries require the exact Bybit USDT spot instrument, active status and public margin eligibility. The engine rechecks the pair, base and quote at entry. Unknown market, mismatched venue metadata, ambiguous characters, extra symbols, invalid exits and stale market data block entries. There is no nearest-name matching or substitution of a scaled token. The explicit manual names Bitcoin and Ethereum resolve to BTC and ETH. The /draft command also checks the requested asset, amount and ordered percentages against the owner's text. A typo that itself spells a real, different ticker or two projects sharing a ticker can still fool a ticker-only check. Never use these tests as authorization for real money.

### Channel actions and signal records (#48)

Open **Channels → Add channel** and reply with part of the name, a public Telegram URL, a username or a numeric channel ID. Pick a joined broadcast channel. The monitor resolves the selected ID again before offering the confirmation. Tracked matches go directly to their controls. Use a narrower search if more than twelve results match. A private invite link cannot join a channel for you.

Green Enabled and white Disabled refer to permission for future paper entries. Monitoring continues while disabled. Global pause, source filters, caption sharing, the free daily allowance and paper risk limits still apply. Choose a channel to see its signals, results, verification, backtest or pause and removal controls. **Positions** provides a sell preview on each manual holding. Confirm the full sale separately.

**Signals** starts with live records. History opens a separate paginated view. Tap the post number to distinguish the initial parser observation from Hermes verification and the final entry decision. Ask about the latest signal using one channel name or C code to retrieve a local timeline without sending that history to the model.

### Position limits and entry receipts (#50)

Choose **Settings → Daily AI checks** or **Settings → Open positions**, reply with a whole number and confirm the preview. Shortcuts include `/settings signals 20` and `/settings positions 3`. The defaults remain five automatic checks per UTC day and one open primary channel position. The check budget covers signal attempts, including failures. Questions, manual drafts and analysis reviews are separate. The local ceiling does not indicate provider capacity. Free-only model and access checks remain in force.

Choose 1–10 simultaneous channel positions. Each new primary position gets at most an equal share of realized paper equity and the same fraction of the account risk budget. Existing allocations remain reserved until they close. Raising the limit during an existing trade can therefore leave no capital available until that trade closes. Lowering it never forces an exit. The same pair cannot have two open primary positions. TP comparison trials share the allocation and do not consume additional slots. The manual wallet is separate.

The paper engine queues an owner notification with the primary fill transaction. It includes the channel, pair, direction, size, entry, selected take profit and initial stop. The notification worker checks every four seconds and retries unacknowledged notices for up to an hour. A delivery followed by an acknowledgment failure can repeat. Manual confirmations also show exits in the fill receipt.
