import assert from 'node:assert/strict';
import test from 'node:test';
import { probeHolderSnapshot, CAP } from './holder-sandbox-probe.mjs';

const cohort = Array.from({ length: 100 }, (_, i) => ({
  f: [{ v: 'holder' + i + '.near' }, { v: String(1000 - i) }, { v: '0' }],
}));
const base = { project: 'demo-sandbox-project', token: 'fake-token', day: '2026-12-02' };
const wrap = payload => ({ ok: true, json: async () => payload });
const data = { jobComplete: true, totalRows: '100', rows: cohort };
function simulated(result = data, estimate = '10485760') {
  const calls = [];
  const fetchImpl = async (url, options) => {
    const body = JSON.parse(options.body);
    calls.push({ url, body });
    return wrap(body.dryRun ? { totalBytesProcessed: estimate } : result);
  };
  return { calls, fetchImpl };
}
test('defaults to an estimate only, with a fixed URL, DATE parameter and scan cap', async () => {
  const fake = simulated();
  const r = await probeHolderSnapshot({ ...base, fetchImpl: fake.fetchImpl });
  assert.deepEqual(r, { day: base.day, estimatedBytes: '10485760', executed: false });
  assert.equal(fake.calls.length, 1);
  const [{ url, body }] = fake.calls;
  assert.equal(url, 'https://bigquery.googleapis.com/bigquery/v2/projects/demo-sandbox-project/queries');
  assert.equal(body.maximumBytesBilled, CAP.toString());
  assert.equal(body.queryParameters[0].parameterValue.value, base.day);
});
test('will not execute a scan above the cap or without a scan estimate', async () => {
  for (const estimate of ['not-available', String(CAP + 1n)]) {
    const fake = simulated(data, estimate);
    await assert.rejects(probeHolderSnapshot({ ...base, execute: true, fetchImpl: fake.fetchImpl }));
    assert.equal(fake.calls.length, 1);
  }
});
test('runs one bounded query when explicitly asked; returns only the 100 candidates', async () => {
  const fake = simulated();
  const r = await probeHolderSnapshot({ ...base, execute: true, fetchImpl: fake.fetchImpl });
  assert.equal(r.rows.length, 100);
  assert.deepEqual(r.rows[0], { accountId: 'holder0.near', heldNear: 1000 });
  assert.deepEqual(fake.calls.map(c => c.body.dryRun), [true, false]);
  assert.equal(fake.calls[1].body.maximumBytesBilled, CAP.toString());
});
test('refuses incomplete, paginated, duplicate and invalid source output', async () => {
  for (const result of [
    { ...data, jobComplete: false }, { ...data, pageToken: 'next' },
    { ...data, rows: cohort.slice(1) },
    { ...data, rows: [...cohort.slice(0, 99), cohort[0]] },
    { ...data, rows: [...cohort.slice(0, 99), { f: [{v:'unknown.near'},{v:'900'},{v:'1'}] }] },
  ]) {
    const fake = simulated(result);
    await assert.rejects(probeHolderSnapshot({ ...base, execute: true, fetchImpl: fake.fetchImpl }));
  }
});
test('rejects a bad project, invalid date or absent token before a request', async () => {
  const fake = simulated();
  for (const input of [{day:'2026-02-30'}, {project:'bad/path'}, {token:''}])
    await assert.rejects(probeHolderSnapshot({ ...base, ...input, fetchImpl: fake.fetchImpl }));
  assert.equal(fake.calls.length, 0);
});
