# SpotLab engineering scope

The experiment compares alternative exit allocations on the same simulated trade. It uses public market data, with no funded account, private exchange endpoints or trade submission. The project began on an ARM Ubuntu Oracle Cloud VM. This Git history reconstructs the implementation by feature and records new packaging and verification work as it happens.

## Boundaries

| Component | Input | Permitted effects |
|---|---|---|
| Practice CLI | Synthetic JSON and public prices | Local practice ledger |
| Telegram listener | Selected channel updates | Timing aggregates, channel registry and paper trials |
| Price feed | Public catalog and best bid/ask | Short-lived price cache |
| Controller | Owner commands in a private chat | Summary replies, confirmed channel changes, pause flag, settings and separate paper wallet |
| Hermes worker | Owner questions and drafts, selected paper statistics, optional filtered analysis | Tool-free text response via a verified free model |

No private channel IDs, production journals, SSH configuration or Telegram credentials belong in Git. The owner must provision their own credentials and use authorized feeds. The service cannot send an order to Bybit. Missing data, unsupported symbols and unclear instructions should lead to a skipped entry.
