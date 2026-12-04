# NEAR Holder Signals: first build

Status: **research and read-only testing**. No production, billing, credentials, cron or storage changes. Paid Dune is not a dependency.

## What is already proven
The BigQuery Sandbox returned balance snapshots through 2026-12-02. A fixed Nov 26 cohort matched all 100 accounts on Dec 2. One known exchange cold address accounted for 53M of the 65.79M NEAR raw net decline. This validates the comparison and demonstrates why the raw list cannot be a score. The change's underlying transactions are not yet reconciled.

## Step 1: NEAR only, two overlapping cohorts
- **Current large holders:** auto-rank by liquid + staked + unstaking NEAR at the start of a window; review balance-field semantics, labels, and wrapped/staked accounting before publication. The first 100 are the candidate sample, not a hard-coded roster or a claim about individuals.
- **Early holders:** separate genesis/early allocation from early market-era acquisition when evidence supports that distinction. Require evidence of a meaningful early position and continuity; track earliest verified date and historical coverage. Today's balance and account age are not enough. If coverage only starts later, say “held since at least [date]” or omit.
- Maintain evidence-backed labels (exchange/custody, bridge, pool, protocol/treasury, reviewed holder, unknown); keep unknowns in research and report their share, never default them to independent investors. No assumed ownership links between addresses.

## Step 2: prove one event of each type before coding a signed score
Audit the biggest pilot balance change and assemble a small positive/negative example set. Use balance snapshots for finding accounts; use successful, finalized receipt/asset movements for explaining events. Supported DEX venues and tagged exchanges are explicit allowlists.
- **Wallet activity**: a verified movement or reactivation; no buy/sell score. Dormancy requires complete history for the declared quiet period, excluding passive dust/rewards from the wake-up rule.
- **Exchange deposit/withdrawal**: successful NEAR transfer at an evidenced exchange boundary; tag separately, never a confirmed sell/buy. Same-entity reshuffles are not external flow.
- **On-chain buy/sell**: successful DEX execution and attributable net asset legs for the same holder. Sell requires NEAR exposure leaving and a distinct asset received; buy is the reverse. Wrap/unwrap, staking/unstaking, bridges, refunds, unlocks, liquidity changes, and plain transfers alone do not qualify. Account for routing and dedupe, rather than treating each receipt as a trade. Leave ambiguous settlements unclassified.
- Every displayed event stores its source, UTC block time, evidence link, direction, reviewed entity label, and reason. “No data” is not “no trades.” Do not blend exchange deposits with executed volume.

## Step 3: feed before ranking
Prototype three useful cards (one per event class) with links. Verify chain -> API -> page values and wording, and test failed receipts, same-exchange reshuffles, unsupported venues, missing history, and multi-receipt duplicate trades. Keep the existing production chart untouched until the pilot passes. For ongoing collection, process only newly finalized dates or events and retain compact results and checkpoints. Verify source quotas, access and an unattended no-billing execution path before enabling a schedule. Repeat on one different chain before assuming portability.

## Next read-only Sandbox check
One query checks how far back the balance snapshots go and whether candidate evidence tables are exposed. This touches metadata only, not the raw blockchain rows. Use US processing location and leave billing off. Origins/receipts tables can differ from the public repository documentation, so inspect actual fields before writing event joins.

```sql
SELECT table_name,
  MIN(partition_id) AS earliest_day,
  MAX(partition_id) AS latest_day,
  COUNT(DISTINCT partition_id) AS days_available
FROM `bigquery-public-data.crypto_near_mainnet_us.INFORMATION_SCHEMA.PARTITIONS`
WHERE table_name IN ('ft_balances_daily', 'receipt_actions', 'ft_events', 'execution_outcomes')
  AND REGEXP_CONTAINS(partition_id, r'^[0-9]{8}$')
GROUP BY table_name
ORDER BY table_name;
```

A missing row here may mean a table is not day-partitioned; it does not alone prove the table is missing. The earliest and latest dates also do not prove uninterrupted coverage. Audit candidate gaps separately.
