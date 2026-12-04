// Read-only BigQuery Sandbox probe. Not a configured job or production connector.
export const CAP = 2n * 1024n ** 3n;
export const QUERY = [
  'WITH daily AS (',
  '  SELECT account_id, COUNT(*) AS source_rows,',
  '    COUNTIF(liquid IS NOT NULL OR staked IS NOT NULL OR unstaked_not_liquid IS NOT NULL) AS populated_rows,',
  '    ANY_VALUE(COALESCE(liquid, 0) + COALESCE(staked, 0) + COALESCE(unstaked_not_liquid, 0)) AS held_near',
  '  FROM `bigquery-public-data.crypto_near_mainnet_us.ft_balances_daily`',
  '  WHERE epoch_date = @day AND account_id IS NOT NULL',
  '  GROUP BY account_id',
  '), health AS (',
  '  SELECT COUNTIF(source_rows != 1 OR populated_rows != 1) AS invalid_accounts FROM daily',
  ') SELECT account_id, held_near, invalid_accounts',
  'FROM daily CROSS JOIN health WHERE source_rows = 1 AND populated_rows = 1 AND held_near > 0',
  'ORDER BY held_near DESC, account_id LIMIT 100',
].join('\n');

function boundedBytes(value) {
  if (!/^\d+$/.test(String(value ?? ''))) throw new Error('BigQuery scan size unavailable');
  const n = BigInt(value);
  if (n > CAP) throw new Error('BigQuery scan exceeds the 2 GiB cap');
  return n.toString();
}

export async function probeHolderSnapshot({
  project, token, day, execute = false, fetchImpl = globalThis.fetch,
}) {
  if (typeof project !== 'string' || !/^[a-z][a-z0-9-]{4,28}[a-z0-9]$/.test(project))
    throw new TypeError('A verified no-billing Google Cloud project is required');
  if (typeof token !== 'string' || !token || /\s/.test(token))
    throw new TypeError('A short-lived Google access token supplied by the runtime is required');
  const ms = Date.parse(day ?? '');
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day ?? '') || !Number.isFinite(ms)
      || new Date(ms).toISOString().slice(0, 10) !== day)
    throw new TypeError('Pass one valid UTC snapshot date');
  const url = 'https://bigquery.googleapis.com/bigquery/v2/projects/' + project + '/queries';
  const body = {
    query: QUERY, location: 'US', useLegacySql: false, maxResults: 100,
    parameterMode: 'NAMED', maximumBytesBilled: CAP.toString(),
    queryParameters: [{ name: 'day', parameterType: { type: 'DATE' }, parameterValue: { value: day } }],
  };
  const run = async dryRun => {
    const res = await fetchImpl(url, {
      method: 'POST', redirect: 'error',
      headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...body, dryRun }),
      signal: AbortSignal.timeout(25000),
    });
    if (!res.ok) throw new Error('BigQuery request failed (HTTP ' + res.status + ')');
    const data = await res.json();
    if (data.errors?.length) throw new Error('BigQuery did not return clean results');
    return data;
  };
  const estimatedBytes = boundedBytes((await run(true)).totalBytesProcessed);
  if (execute !== true) return { day, estimatedBytes, executed: false };
  // Use execute only after independently verifying billing is disabled.
  const data = await run(false);
  if (data.jobComplete !== true || data.pageToken || !Array.isArray(data.rows)
      || data.rows.length !== 100 || String(data.totalRows) !== '100')
    throw new Error('Snapshot is incomplete or the result is not ready; do not publish');
  const rows = data.rows.map(row => {
    const [a, b, invalid] = row?.f ?? [];
    const accountId = a?.v, value = b?.v, heldNear = Number(value);
    if (typeof accountId !== 'string' || !accountId || value === '' || value == null
        || !Number.isFinite(heldNear) || heldNear <= 0 || String(invalid?.v) !== '0')
      throw new Error('Invalid snapshot rows; do not publish');
    return { accountId, heldNear };
  });
  if (new Set(rows.map(r => r.accountId)).size !== rows.length)
    throw new Error('Duplicate snapshot accounts; do not publish');
  return { day, estimatedBytes, executed: true, rows }; // Candidate accounts only, not labels or a score.
}
