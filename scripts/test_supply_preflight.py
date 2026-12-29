#!/usr/bin/env python3
"""Offline regression checks: no RPC credentials, no production writes."""
import sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import refresh_supply as s
import refresh_supply_daily as daily

def fake_block(height):
    if height in (100,99):
        raise RuntimeError("RPC HTTP 422 method=block params={'block_id': 100} response=UNKNOWN_BLOCK")
    return {'header':{'height':height,'hash':str(height)}}
with patch.object(s,'block',side_effect=fake_block):
    assert s.produced_at_or_before(100)['header']['height']==98
    try:
        s.produced_at_or_before(100,limit=2)
        raise AssertionError('Expected bounded search failure')
    except RuntimeError as e:
        assert 'No produced block' in str(e)
with patch.object(s,'block',side_effect=RuntimeError('RPC HTTP 422 response=invalid API key')):
    try:
        s.produced_at_or_before(100)
        raise AssertionError('Provider authentication error must propagate')
    except RuntimeError as e:
        assert 'invalid API key' in str(e)
assert not s.missing_height(RuntimeError('RPC HTTP 422 response=invalid request'))
assert s.missing_height(ValueError('UNKNOWN_BLOCK'))
assert not s.missing_height(RuntimeError('RPC HTTP 404 response=Route not found'))
probes=s.finalized_epoch_probes(1000,1600,400,1650)
assert probes==[600,800,1000,1200,1400,1600,1650],probes
assert s.finalized_epoch_probes(1000,1300,400,2000)[-1]==1600
with patch.object(s,'block',side_effect=RuntimeError('UNKNOWN_BLOCK')) as rpc:
    try:s.epoch_successor({'header':{'height':1648}},1650)
    except RuntimeError as e:assert 'No finalized epoch successor' in str(e)
    else:raise AssertionError('Expected missing successor')
    assert [c.args[0] for c in rpc.call_args_list]==[1649,1650]
print('Offline skipped-height, bounded retry, and provider-error tests passed')

window=('2026-12-03','2026-12-04')
late=s.MissingClosingEpochCoverage('Missing closing epoch coverage')
with patch.object(s,'collect',side_effect=[late,{'verified': True}]) as rpc, patch.object(daily.time,'sleep') as sleep:
    assert daily.collect_verified_window(*window)=={'verified':True}
    assert rpc.call_count==2 and sleep.call_args_list[0].args==(30,)
with patch.object(s,'collect',side_effect=late) as rpc, patch.object(daily.time,'sleep') as sleep:
    try:daily.collect_verified_window(*window)
    except s.MissingClosingEpochCoverage:pass
    else:raise AssertionError('Unverified closing epoch must not pass')
    assert rpc.call_count==3 and [x.args for x in sleep.call_args_list]==[(30,),(90,)]
for err in (AssertionError('Epoch gap'),AssertionError('Reward-map cross-check failed'),RuntimeError('HTTP 401')):
    with patch.object(s,'collect',side_effect=err) as rpc, patch.object(daily.time,'sleep') as sleep:
        try:daily.collect_verified_window(*window)
        except (AssertionError,RuntimeError) as got:assert got is err
        else:raise AssertionError('Unrelated verification failures must not pass')
        assert rpc.call_count==1 and sleep.call_count==0
print('Closing epoch retries are bounded, read-only and specific')

# Credentials never reach a different institution nor get into the evidence label.
from urllib.error import HTTPError
from io import BytesIO
import os
with patch.dict(os.environ, {'FASTNEAR_API_KEY':'synthetic-fastnear-key','TATUM_API_KEY':'synthetic-tatum-key'}):
    with patch.object(s,'RPC','https://archival-rpc.mainnet.fastnear.com'):
        assert s.request_headers()['Authorization']=='Bearer synthetic-fastnear-key'
    with patch.object(s,'RPC','https://private-test.example/key-in-route?apiKey=synthetic-url-key'):
        assert 'Authorization' not in s.request_headers() and 'x-api-key' not in s.request_headers()
        assert 'synthetic' not in s.source_label() and 'private-test' not in s.source_label()
    with patch.object(s,'RPC','https://near-mainnet.gateway.tatum.io'):
        assert s.request_headers()['x-api-key']=='synthetic-tatum-key'
        assert 'Authorization' not in s.request_headers()
    with patch.object(s,'RPC','https://archival-rpc.mainnet.near.org'):
        assert 'Authorization' not in s.request_headers() and 'x-api-key' not in s.request_headers()
        assert s.request_interval()>=61
    with patch.object(s,'RPC','https://near-mainnet.gateway.tatum.io'), patch.dict(os.environ,{'TATUM_API_KEY':''}):
        assert s.request_interval()>=15 and 'x-api-key' not in s.request_headers()
    with patch.object(s,'RPC','https://archival-rpc.mainnet.fastnear.com'), patch.object(s.OPENER,'open',side_effect=HTTPError('https://example.test/secret',402,'Payment Required',{},BytesIO(b'private token'))) as request, patch.object(s.time,'sleep'):
        try:s.rpc('block',{'finality':'final'})
        except RuntimeError as error:
            assert 'HTTP 402' in str(error) and 'private token' not in str(error)
        else:raise AssertionError('Exhausted trial must fail')
        assert request.call_count==1
with patch.dict(os.environ,{'NEAR_RPC_REQUEST_BUDGET':'1'}),patch.object(s,'request_count',1),patch.object(s.OPENER,'open') as request:
    try:s.rpc('block',{'finality':'final'})
    except s.RpcBudgetExceeded:pass
    else:raise AssertionError('Request budget must stop before networking')
    request.assert_not_called()
print('Provider identity, isolated auth, terminal quota errors and capped retries verified')
