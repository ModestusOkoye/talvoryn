-- BigQuery Standard SQL. Read-only discovery in the free US Sandbox.
-- Dry-run first; maximum bytes billed 2147483648. No automation or production writes.
-- These exact dates have indexed daily partitions; completeness still needs validation.
-- This is NOT an all-time holder census. Find large balances in two indexed snapshots.
-- The 2023 list is an independent history-research queue, not a claim of 2020 holdings,
-- continuity, unchanged ownership, or no sales. Use older on-chain evidence for those.
-- Candidate rankings are raw: keep custody, protocols and unknowns explicitly labelled
-- downstream; never use this list by itself as an investor ranking or trade score.
-- Units: NEAR. Pilot uses the three verified schema fields, not locks/wrapped exposure.
WITH slices AS (
  SELECT epoch_date, account_id, COUNT(*) AS source_rows,
    IF(COUNT(*) = 1 AND COUNTIF(liquid IS NOT NULL OR staked IS NOT NULL OR
        unstaked_not_liquid IS NOT NULL) = 1,
      ANY_VALUE(COALESCE(liquid, 0) + COALESCE(staked, 0) +
        COALESCE(unstaked_not_liquid, 0)), NULL) AS held_near
  FROM `bigquery-public-data.crypto_near_mainnet_us.ft_balances_daily`
  WHERE epoch_date IN (DATE '2023-01-01', DATE '2026-12-02')
    AND account_id IS NOT NULL
  GROUP BY epoch_date, account_id
), ranked AS (
  SELECT *, ROW_NUMBER() OVER (
    PARTITION BY epoch_date ORDER BY held_near DESC, account_id
  ) AS candidate_rank
  FROM slices WHERE held_near > 0
), candidate_ids AS (
  SELECT DISTINCT account_id FROM ranked WHERE candidate_rank <= 100
), health AS (
  SELECT
    COUNTIF(epoch_date = DATE '2023-01-01' AND held_near > 0) AS baseline_positive_rows,
    COUNTIF(epoch_date = DATE '2026-12-02' AND held_near > 0) AS current_positive_rows,
    COUNTIF(epoch_date = DATE '2023-01-01' AND source_rows > 1) AS baseline_duplicates,
    COUNTIF(epoch_date = DATE '2026-12-02' AND source_rows > 1) AS current_duplicates
  FROM slices
)
SELECT x.account_id,
  c.candidate_rank AS current_rank,
  h.candidate_rank AS baseline_rank,
  IFNULL(c.candidate_rank <= 100, FALSE) AS current_large_holder_candidate,
  IFNULL(h.candidate_rank <= 100, FALSE) AS historical_research_candidate,
  c.held_near AS current_near,
  h.held_near AS baseline_near,
  cs.source_rows AS current_source_rows,
  hs.source_rows AS baseline_source_rows,
  health.*
FROM candidate_ids x
LEFT JOIN ranked c ON x.account_id = c.account_id AND c.epoch_date = DATE '2026-12-02'
LEFT JOIN ranked h ON x.account_id = h.account_id AND h.epoch_date = DATE '2023-01-01'
LEFT JOIN slices cs ON x.account_id = cs.account_id AND cs.epoch_date = DATE '2026-12-02'
LEFT JOIN slices hs ON x.account_id = hs.account_id AND hs.epoch_date = DATE '2023-01-01'
CROSS JOIN health
ORDER BY LEAST(COALESCE(current_rank, 2147483647), COALESCE(baseline_rank, 2147483647)),
  x.account_id;

-- A missing record isn't proof of a zero balance or a sale. In this view,
-- held_near is NULL for missing, zero, all-null, or ambiguous duplicate rows;
-- source_rows distinguishes absence from observed rows. Audit duplicates or
-- unexpected row counts before making any coverage or ranking claims.
-- Baseline selection is independent of today's ranks; it can find past large
-- wallets that fell out. It does not identify all early holders who left
-- before Jan 2023. For 2020, discover from early receipts plus genesis/lockup
-- records separately, with explicit source coverage and actual receipt evidence.
