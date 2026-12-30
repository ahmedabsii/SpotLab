# SpotLab

[![Verify SpotLab](https://github.com/ahmedabsii/SpotLab/actions/workflows/verify.yml/badge.svg)](https://github.com/ahmedabsii/SpotLab/actions/workflows/verify.yml)

A Python experiment that asks how much **exit timing** changes the outcome of the same market signal. Three virtual portfolios enter at the same price and quantity, then sell different fractions at each target. The system never submits orders.

## A reversal, replayed

A fictional long enters at 100, reaches 105 and 110, then reverses to a stop at 95. There are four targets in this exercise. The last two never fill.

| Exit plan | TP1 | TP2 | TP3 | TP4 | Net virtual USDT |
|---|---:|---:|---:|---:|---:|
| Conservative | 60% | 30% | 10% | — | +4.8618 |
| Balanced | 40% | 30% | 20% | 10% | +3.0271 |
| Aggressive | 20% | 20% | 20% | 40% | −0.1837 |

Try the fixture below to reproduce these numbers. They illustrate one path through the code. They are not channel performance data.

## Run the offline example

With Docker Compose, build once and run the demonstration or all 30 tests.

```bash
docker compose build
docker compose run --rm replay
docker compose run --rm replay sh verify.sh
```

The [Docker decision](DOCKER.md) explains the separation between the offline container and Oracle services.

For a native installation use Python 3.12. Installing dependencies needs internet access. The example and tests run without credentials.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r monitor/requirements.txt
python -m unittest -v test_spotlab
(cd monitor && python -m unittest -v && python demo.py)
(cd control && python -m unittest -v)
```

## How it works

```mermaid
flowchart LR
    T[Telegram text or caption] --> G{Strict template}
    G -->|Uncertain| R[Review counts]
    G -->|Explicit| V[Instrument and entry checks]
    B[Bybit public order book] --> V
    V --> P[Three simulated portfolios]
    P --> J[(SQLite journal)]
    J --> D[Private dashboard]
    D -->|Question and selected paper stats| H[Hermes]
```

- [Signal filters](monitor/signals.py) separate new trade tickets from replies, analysis and unsupported formats. Channel consent and independent verification govern paper entries.
- [WebSocket cache](monitor/market.py) tracks both retrieval cost and quote age. A fast lookup can still return an old quote.
- [Sizing](monitor/sizing.py) enforces a 3× entry ceiling and a planned risk budget. [Exit accounting](monitor/paper.py) records partial fills, estimated fees and borrowing costs.
- [Channel consent](control/README.md#channel-consent-and-review) covers future posts. Use /validate for status and /backtest for an optional local history study.
- [Manage monitored channels](control/README.md#manage-monitored-channels) with /channels, /findchannel, /addchannel and /removechannel.
- [Control bot](control/README.md) accepts the owner's private commands. Use `/ask How are the three strategies performing?` for a read-only answer from free Hermes. Tools are disabled. See [manual paper orders and analysis reviews](control/README.md#manual-paper-orders-and-analysis-reviews) for /draft, /order, /portfolio and /settings.
- [Experiment guide](monitor/PAPER.md) covers limitations, costs and restart behavior. [Decision log](DECISIONS.md) records the reasoning and measured timings.

## Project history and privacy

This repository organizes an existing, AI-assisted implementation into a retrospective sequence of commits. Initial deployment and timing measurements predate the import. Docker and CI were added during migration. See the [milestones](MILESTONES.md) and [deployment notes](DEPLOY.md).

The channel IDs are synthetic. No private Telegram session, message history, API credential, production database or host-specific SSH launcher is included. Use only feeds you have permission to process. The simulator cannot verify actual borrowing, liquidity or liquidation behavior.

[How Hermes and Python verify paper entries](monitor/INTERPRET.md)
