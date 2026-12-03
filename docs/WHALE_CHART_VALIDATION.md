# How we verify a Talvoryn metric

A project page needs three different views, not a single unexplained score: **technicals** (price trend and trading volume), **fundamentals** (what the project earns and its growth), and **on-chain** (what wallets do). Before comparing two projects, record whether each metric refers to the asset, the protocol or the chain; use the same units and windows wherever a comparison is meaningful. Missing or non-comparable data is not zero. Start with NEAR and one second project before opening the selector widely.

## NEAR: exchange flow is not balance accumulation

- Define the currently charted metric as exchange inflows **to** the tracked sample minus outflows **from** that sample. This includes transfers involving known exchange addresses and qualifying swaps. It is not net buying or a change in all whale balances.
- For a separate balance accumulation metric, freeze a cohort at the start of the period, define what holdings count (liquid native NEAR, and separately staking and wrapped positions), and compare start and end holdings. Label exchange custody separately, remove internal transfers where ownership is verified, and test that wrapping and staking do not inflate accumulation.
- Validate a representative window from public chain evidence to normalized transfers, then independently calculate the figure, compare the API payload, and check the number and date displayed in the UI. Save evidence such as transaction IDs, cohort coverage and provider limitations beside the calculation; don't promote a metric that lacks them.

## First reconciliation (30-day sample)

The public Whale Accumulation card showed +413.5K NEAR. Its shared cohort cutoff was 2026-11-23 18:27 UTC; 47 of 47 included wallets had complete history through that cutoff, not through the date of the audit.

Two successful native NEAR transfers independently verified against NEAR archival RPC contributed +413,380.54036654 and +95.43. Talvoryn stores the first amount to six decimals in the ledger. The API total of +413,475.970366 rounds to the number on screen. The first transfer was about 99.98% of the total. Transaction IDs `58yDTjyQrHt8cMyxu3ri5zFjojBtEQmtmkiBZZRuM5Z8` and `E17fgRvqo8ZT1BdspPjVwu3xgk4SYG4LCPaXLYxnmSMr`. A separate 799.97 NEAR deposit occurred after the shared cutoff and is correctly excluded. This confirms the transfers and arithmetic, not ultimate wallet ownership, provider completeness or real buying.

The two wallet batches run ten minutes apart. A shared refresh cooldown could skip the second batch; the oldest wallet checkpoint sets the public cutoff. A dated label and batch-specific cooldown are required before the card can be treated as current.
