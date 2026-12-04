-- BigQuery Standard SQL, US location, no paid Dune, no R2.
-- Run the statements separately in a no-billing Sandbox project; start with metadata.
-- Source table name and liquid/epoch_date/account_id demonstrated in:
-- https://axlnd3r.github.io/NePu/intents/
-- Console access was unavailable in the test environment and the unauthenticated API
-- returned 401. These queries are staged for a signed-in Sandbox, not run in production.
-- Don't assume this table is a current or comprehensive full-holder snapshot.
-- Check data dates, its schema and the balance definition before ranking anyone.
--
-- 1. Read visible partitions without scanning balance rows. If not date-partitioned
--    on epoch_date, stop and re-evaluate scan size; don't scan the full history.
SELECT partition_id, total_rows, total_logical_bytes, last_modified_time
FROM `bigquery-public-data.crypto_near_mainnet_us.INFORMATION_SCHEMA.PARTITIONS`
WHERE table_name = 'ft_balances_daily'
  AND REGEXP_CONTAINS(partition_id, r'^[0-9]{8}$')
ORDER BY partition_id DESC
LIMIT 7;

-- 2. Confirm names/types and partitioning before running the final statement.
SELECT column_name, data_type, is_partitioning_column
FROM `bigquery-public-data.crypto_near_mainnet_us.INFORMATION_SCHEMA.COLUMNS`
WHERE table_name = 'ft_balances_daily'
ORDER BY ordinal_position;

-- 3. Read one complete date only. Replace sample date with the verified complete
--    partition. In query settings, dry-run first and cap maximum bytes billed at
--    2 GiB (2147483648). A cap failure stops testing; don't raise it automatically.
--    These are candidate accounts by LIQUID balance, not total holdings or whale
--    score. Don't infer that accounts absent from a partition have zero balances.
--    Duplicate rows must be understood before interpreting a candidate ranking.
WITH candidates AS (
  SELECT account_id, ANY_VALUE(liquid) AS liquid_near, COUNT(*) AS records
  FROM `bigquery-public-data.crypto_near_mainnet_us.ft_balances_daily`
  WHERE epoch_date = DATE '2026-12-02'
    AND account_id IS NOT NULL
  GROUP BY account_id
)
SELECT account_id, IF(records = 1, liquid_near, NULL) AS liquid_near, records
FROM candidates
ORDER BY (records > 1) DESC, liquid_near DESC, account_id
LIMIT 200;

-- If source is usable: choose candidate groups from point-in-time snapshots,
-- pin a cohort across each comparison, and persist only small observations.
-- Refresh composition weekly or when defining a new period. Each daily job
-- consumes one new snapshot/date and emits a summary, not a chain replay.
-- If no fresh, complete native/staked source is available, label a liquid-only
-- measure as such or withhold the whale score. No silent Dune fallback.
