-- DuneSQL read-only pilot, not a production feed. No dependency on R2 or the old roster.
-- Source examples: https://dune.com/queries/9149258 and https://dune.com/queries/9087775
-- Compares the same start-date top 100 candidate ACCOUNTS at both ends of a 30-day window.
-- Balances are measured NEAR, not trades. Not a count of unique owners. This first
-- pass models direct liquid, staked and unstaking balances per published example.
-- It does NOT claim to cover separately attributed vesting/lockup, wrapped NEAR
-- or liquid-staking receipt positions. Confirm field semantics and control ownership
-- from source samples before expanding coverage or attributing changes to purchases.
-- Do not run an unbounded scan: this test looks at the most recent 33 calendar dates.
-- Re-run manually first. Do not configure automatic billing or change production.
--
-- Release gates: verify actual latest data date and completeness, establish a reviewed,
-- dated label map (CEX/custody, bridges, protocol/treasury, pooled contracts, aliases),
-- reconcile component movements and account deletion/missing rows on chain, and verify
-- the API/UI outputs against the same snapshots. The provisional exclusions below are
-- deliberately insufficient for publication; unknowns remain unknown. If duplicate
-- rows occur at a selected date, establish the canonical snapshot key before reporting.
WITH scoped AS (
    SELECT epoch_date, account_id,
           coalesce(liquid, 0) + coalesce(staked, 0)
               + coalesce(unstaked_not_liquid, 0) AS balance_near
    FROM near.balances
    WHERE epoch_date BETWEEN current_date - INTERVAL '33' DAY
                         AND current_date - INTERVAL '1' DAY
      AND account_id IS NOT NULL
), dates AS (
    SELECT max(epoch_date) AS end_day FROM scoped
), snapshots AS (
    SELECT epoch_date, account_id, count(*) AS source_rows,
           CASE WHEN count(*) = 1 THEN max(balance_near) END AS balance_near
    FROM scoped CROSS JOIN dates
    WHERE epoch_date IN (end_day, end_day - INTERVAL '30' DAY)
    GROUP BY 1, 2
), checks AS (
    SELECT count_if(epoch_date = end_day - INTERVAL '30' DAY) AS start_accounts,
           count_if(epoch_date = end_day) AS end_accounts,
           count_if(source_rows > 1) AS duplicate_account_dates
    FROM snapshots CROSS JOIN dates
), cohort AS (
    SELECT account_id, balance_near AS start_near
    FROM snapshots CROSS JOIN dates CROSS JOIN checks
    WHERE epoch_date = end_day - INTERVAL '30' DAY
      AND duplicate_account_dates = 0
      AND start_accounts > 0 AND end_accounts > 0
      AND end_day >= current_date - INTERVAL '3' DAY
      AND balance_near > 0
      -- Examples only; extend with audited labels before publishing any signal.
      AND account_id NOT IN ('system', 'wrap.near', 'binancecold3.near')
      AND NOT regexp_like(account_id, '\.(poolv1|pool|lockup)\.near$')
    ORDER BY balance_near DESC, account_id
    LIMIT 100
)
SELECT d.end_day - INTERVAL '30' DAY AS start_day,
       d.end_day, c.account_id, c.start_near,
       s.balance_near AS end_near,
       s.balance_near - c.start_near AS change_near,
       s.account_id IS NOT NULL AS end_observed
FROM cohort c CROSS JOIN dates d
LEFT JOIN snapshots s ON s.account_id = c.account_id AND s.epoch_date = d.end_day
ORDER BY c.start_near DESC, c.account_id;

-- A missing end record is not zero; reconcile or withhold the aggregate.
-- An empty result is not zero activity: verify date coverage/duplicates before reuse.
-- On verified production inputs, show net change and number up/down (breadth).
-- If one account dominates, display its contribution separately. Never infer buys from
-- balance change: movements can reflect transfers, custody changes, unlocks or rewards.
