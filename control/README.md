# Private Telegram dashboard and Hermes

The monitor and its five signal profiles work independently of the control bot. The controller uses a new BotFather bot. It reads a summary updated every ten seconds. The owner ID comes from the existing authenticated Telegram account. The first person to contact the bot cannot claim it.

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
| /channels | Shows per-profile counts over the retained measurement window. |
| /checks | Shows aggregate reasons for entry decisions. |
| /open | Lists open simulations, remaining quantities and exits. |
| /results | Shows closed trades only, wins and modeled net USDT. |
| /pause | Blocks future entries. Existing positions keep their exits. |
| /resume | Re-enables eligible entries if the monitor is fresh. |
| /ask <question> | Sends one question and numbered paper statistics to free Hermes. |
| /explain | Sends only three sets of numeric closed-trial totals to Hermes for a short explanation. Requires at least one close and verified free access. |

The controller accepts only direct private messages with matching sender and chat IDs, rejects forwarded commands, and ignores messages over two minutes old. It opens no public port. It cannot place trades, run shell commands, change leverage or retrieve raw messages. A bot username can be discoverable even when access is restricted.

## Asking Hermes

Open the bot's private chat from the Telegram account used for monitoring. Send one complete question per message, up to 1,000 characters after the command. Each question starts fresh. The worker does not receive previous chat turns. Questions work even before the first simulation closes.

    /ask How many simulations are open? Explain the difference between a signal and a simulation.
    /ask Compare conservative, balanced and aggressive results. Is the sample large enough to draw conclusions?
    /ask Which channel has the highest balanced win rate? Show wins and closes.
    /ask What was the last exit reason for each strategy?

Use /channels for the local mapping from C1 through C5 to your channel aliases. Refer to those codes in questions to avoid sharing names. The controller sends your question verbatim and selected snapshot data through Hermes to Nous. Never include passwords, keys, private captions or identifying details. Telegram and the provider can process the text. The controller does not pass your account ID, channel aliases, message history, position descriptions, credentials or database to the worker.

The snapshot includes the open simulation count, 30-day post and candidate counts, all-time wins, closes and net simulated USDT by channel and strategy, and the latest final exit reason and whole-trade net per strategy when available. The strategies run on the same signals. A final stop can follow profitable partial exits. The snapshot cannot establish why a market moved. Verify numbers with /results, /open and /channels.

The bot checks the sender, private chat, message age and snapshot freshness. It handles one AI request at a time so /status and /pause remain usable. The isolated worker verifies free account status and zero pricing for an explicit :free model on each request. Tools and paid fallback are disabled. A failed check, timeout or unavailable quota returns an error. Try again later or use the local commands. /ask cannot change settings or place orders. Send /pause or /resume separately to control paper entries.

Run the controller tests from the control directory with `python3 -m unittest -v test_control`. They use mocks. To verify a deployment, try /ask followed by a question about open simulations and compare the answer with /open.

## Architecture and maintenance

spotlabtg writes a group-readable snapshot containing the owner ID and aggregate statistics. spotlabctl can read the snapshot but cannot open the monitor database or Telegram session. A persistent pause file is the only control input. spotlabai handles a single local socket request with tools disabled and without access to the bot token. The worker requires a free Nous account, an explicit :free model and zero prompt and completion pricing. A provider outage or rejected check leaves local commands usable. The price check is a guard, not a provider spending limit. The service does not configure payments.

The pinned release is NousResearch/hermes-agent v1.1.2 using Python 3.14.11. Its archive CLI printed vunknown, so the release tag and archive checksum are recorded. The installation script expects the previously provisioned Ubuntu monitor and users. Inspect it before running with administrator access.

    systemctl is-active spotlab-monitor spotlab-explain.socket spotlab-control
    sudo journalctl -u spotlab-control -n 15 --no-pager
    sudo systemctl disable --now spotlab-control spotlab-explain.socket

Stopping the controller does not reset a previous pause. Resume before disabling if appropriate. To revoke access use BotFather's token revocation and the Nous account's connected apps. No user secrets belong in Git or chat.
