// Research-only Holder Signals refresh gate. No network, billing, storage, or deployment.
// Snapshots must already be normalized, with at most one row per NEAR account.
// A zero balance must be evidenced by a source row; missing is not zero.
export function refreshHolderPulse(previous, snapshot, cohort) {
  const day = snapshot?.date;
  const dateValue = Date.parse(day ?? '');
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day ?? '') || !Number.isFinite(dateValue)
      || new Date(dateValue).toISOString().slice(0, 10) !== day)
    throw new TypeError('Snapshot date must be a UTC calendar date');
  // A retry cannot advance the checkpoint or double-count changes.
  if (previous && day <= previous.date) return { ok: false, reason: 'already_processed', checkpoint: previous };
  if (!Array.isArray(cohort) || !cohort.length || new Set(cohort).size !== cohort.length
      || !cohort.every(id => typeof id === 'string' && id.length))
    throw new TypeError('Expected a unique, nonempty fixed cohort');
  if (previous && JSON.stringify(cohort) !== JSON.stringify(previous.cohort))
    return { ok: false, reason: 'cohort_changed', checkpoint: previous };
  if (!Array.isArray(snapshot.rows)) throw new TypeError('Snapshot rows required');
  const requested = new Set(cohort), balances = new Map(), duplicate = new Set();
  for (const { accountId, heldNear } of snapshot.rows) {
    if (!requested.has(accountId)) continue;
    if (balances.has(accountId)) duplicate.add(accountId);
    balances.set(accountId, heldNear);
  }
  const missing = cohort.filter(id => {
    const n = balances.get(id);
    return typeof n !== 'number' || !Number.isFinite(n) || n < 0;
  });
  if (duplicate.size || missing.length)
    return { ok: false, reason: 'incomplete_snapshot', missing,
      duplicates: [...duplicate], checkpoint: previous ?? null };
  const checkpoint = { date: day, cohort: [...cohort], balances: cohort.map(id => balances.get(id)) };
  if (!previous) return { ok: true, summary: null, checkpoint };
  const changed = checkpoint.balances.map((n, i) => n - previous.balances[i]);
  return { ok: true, checkpoint, summary: {
    from: previous.date, to: day, compared: cohort.length,
    gapDays: Math.round((dateValue - Date.parse(previous.date)) / 86400000) - 1,
    more: changed.filter(n => n > 0).length, less: changed.filter(n => n < 0).length,
    unchanged: changed.filter(n => n === 0).length,
    balanceChangeNear: changed.reduce((sum, n) => sum + n, 0)
    // Changes are balances, not evidence of trading. Classify transactions separately.
  }};
}
