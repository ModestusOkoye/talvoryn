import { test } from 'node:test';
import assert from 'node:assert/strict';
import { refreshHolderPulse } from './holder-refresh.mjs';

const cohort = ['alpha.near', 'beta.near', 'gamma.near'];
const row = (accountId, heldNear) => ({ accountId, heldNear });
const day = (date, rows) => ({ date, rows });
const start = day('2026-11-26', [row(cohort[0], 100), row(cohort[1], 45), row(cohort[2], 10)]);
const initial = () => refreshHolderPulse(null, start, cohort).checkpoint;

test('first full snapshot starts a checkpoint but makes no change claim', () => {
  const result = refreshHolderPulse(null, start, cohort);
  assert.deepEqual(result, { ok: true, summary: null, checkpoint: {
    date: start.date, cohort, balances: [100, 45, 10],
  } });
});

test('compares the fixed cohort by ID even if rows arrive out of order', () => {
  const result = refreshHolderPulse(initial(), day('2026-11-27', [
    row(cohort[2], 10), row('new-holder.near', 1000), row(cohort[0], 130), row(cohort[1], 40),
  ]), cohort);
  assert.deepEqual(result.summary, { from: start.date, to: '2026-11-27', compared: 3,
    gapDays: 0, more: 1, less: 1, unchanged: 1, balanceChangeNear: 25 });
});

test('retries and older snapshots leave the checkpoint unchanged', () => {
  const checkpoint = initial();
  for (const date of [start.date, '2026-11-25']) {
    const result = refreshHolderPulse(checkpoint, day(date, []), cohort);
    assert.equal(result.reason, 'already_processed');
    assert.equal(result.checkpoint, checkpoint);
  }
});

test('missing account is not zero and cannot move the checkpoint', () => {
  const checkpoint = initial();
  const result = refreshHolderPulse(checkpoint, day('2026-11-27', start.rows.slice(0, 2)), cohort);
  assert.deepEqual(result.missing, [cohort[2]]);
  assert.equal(result.reason, 'incomplete_snapshot');
  assert.equal(result.checkpoint, checkpoint);
});

test('duplicate rows or invalid balances reject the entire refresh', () => {
  const checkpoint = initial();
  for (const badBalance of [-1, NaN, Infinity, null, '10']) {
    const result = refreshHolderPulse(checkpoint, day('2026-11-27', [
      ...start.rows.slice(0, 2), row(cohort[0], 55), row(cohort[2], badBalance),
    ]), cohort);
    assert.equal(result.reason, 'incomplete_snapshot');
    assert.deepEqual(result.duplicates, [cohort[0]]);
    assert.deepEqual(result.missing, [cohort[2]]);
    assert.equal(result.checkpoint, checkpoint);
  }
});

test('a source row with explicit zero is accepted and a date gap is reported', () => {
  const result = refreshHolderPulse(initial(), day('2026-11-30', [
    ...start.rows.slice(0, 2), row(cohort[2], 0),
  ]), cohort);
  assert.equal(result.ok, true);
  assert.equal(result.summary.gapDays, 3);
  assert.equal(result.summary.balanceChangeNear, -10);
  assert.equal(result.summary.less, 1);
});

test('changing membership requires a new baseline instead of mixing cohorts', () => {
  const checkpoint = initial();
  const result = refreshHolderPulse(checkpoint, day('2026-11-27', start.rows), ['new-holder.near', ...cohort]);
  assert.equal(result.reason, 'cohort_changed');
  assert.equal(result.checkpoint, checkpoint);
});

test('impossible dates and duplicate cohort members fail fast', () => {
  assert.throws(() => refreshHolderPulse(null, day('2026-02-30', []), cohort), /calendar date/);
  assert.throws(() => refreshHolderPulse(null, start, [cohort[0], cohort[0]]), /unique/);
});
