#!/usr/bin/env python3
"""Offline regression tests for the production supply publisher. No network or D1 writes."""
import datetime as dt
import json
import runpy
import unittest
import urllib.error
from unittest.mock import patch, MagicMock

p = runpy.run_path("scripts/publish_verified_supply.py", run_name="supply_test")
merge = p["merge"]
validate = p["validate"]
today = (dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=1)).isoformat()
next_day = dt.datetime.now(dt.timezone.utc).date().isoformat()

def row(day, mint="100", burn="5"):
    return {"date": day, "mintYocto": mint, "burnYocto": burn,
            "mint": int(mint)/10**24, "burn": int(burn)/10**24,
            "startBlock": "start-" + day, "endBlock": "end-" + day}

def boundary(day):
    return {"before": {"hash": "hash-" + day}}

class PublisherSafety(unittest.TestCase):
    def setUp(self):
        self.old = row("2026-10-31", "99", "2")
        self.new = row(today)
        self.live = {"meta": {"original": True}, "daily": [self.old], "boundaries": {"2026-10-31": boundary("2026-10-31")}}
        self.incoming = {"daily": [self.new], "boundaries": {today: boundary(today), next_day: boundary(next_day)}}

    def test_append_preserves_historical_record_and_boundaries(self):
        merged, added, protected = merge(self.incoming, {today:self.new}, self.live)
        self.assertEqual(added, [today])
        self.assertEqual(merged["daily"][0], self.old)
        self.assertEqual(merged["boundaries"]["2026-10-31"], self.live["boundaries"]["2026-10-31"])
        self.assertIn(today, merged["boundaries"])
        self.assertIn("2026-10-31", protected)
        self.assertEqual(self.live["daily"], [self.old])

    def test_existing_identical_day_is_noop(self):
        live = {**self.live, "daily":[self.old,self.new]}
        merged, added, _ = merge(self.incoming, {today:self.new}, live)
        self.assertEqual(added, [])
        self.assertEqual(merged["daily"], live["daily"])

    def test_conflicting_existing_yocto_refused(self):
        live = {**self.live, "daily":[self.old,row(today,"101","5")]}
        with self.assertRaises(SystemExit):
            merge(self.incoming, {today:self.new}, live)

    def test_conflicting_block_evidence_refused(self):
        live = {**self.live, "daily":[self.old,{**self.new,"endBlock":"wrong"}]}
        with self.assertRaises(SystemExit):
            merge(self.incoming, {today:self.new}, live)

    def test_conflicting_boundary_refused(self):
        live = {**self.live, "boundaries":{today:{"before":{"hash":"wrong"}}}}
        with self.assertRaises(SystemExit):
            merge(self.incoming, {today:self.new}, live)

    def test_duplicate_dates_refused(self):
        with self.assertRaises(SystemExit):
            p["indexed"]([self.new,self.new],"incoming")

    def test_live_history_is_not_mutated(self):
        before = json.dumps(self.live,sort_keys=True)
        merge(self.incoming, {today:self.new}, self.live)
        self.assertEqual(json.dumps(self.live,sort_keys=True),before)

    def test_recovery_refuses_mismatched_adjacent_block(self):
        previous = (dt.date.fromisoformat(today) - dt.timedelta(days=1)).isoformat()
        live = {**self.live, "daily": [self.old, row(previous)]}
        with self.assertRaisesRegex(SystemExit, "adjacent block hash mismatch"):
            merge(self.incoming, {today: self.new}, live)

    def test_read_only_mode_only_fetches_public_data(self):
        env = p["main"].__globals__
        mocked = unittest.mock.Mock(return_value=self.live)
        with patch.dict(env, {"request": mocked, "validate": lambda: (self.incoming, {today: self.new})}):
            p["main"](dry_run=True)
        mocked.assert_called_once_with("/data/supply-daily.json")

class ContiguousDailySafety(unittest.TestCase):
    def setUp(self):
        self.day = "2026-12-29"
        self.last = "2026-12-28"
        self.live = {"meta": {"lastVerifiedMergeThrough": self.last},
                     "daily": [row(self.last)]}
        self.entry = {**row(self.day), "startBlock": self.live["daily"][0]["endBlock"]}
        self.guard = p["require_contiguous_append"]

    def test_exact_verified_frontier_append_accepted(self):
        self.guard({self.day: self.entry}, self.live, [self.day])

    def test_gap_refused(self):
        with self.assertRaisesRegex(SystemExit, "verified daily gap"):
            self.guard({"2026-12-30": row("2026-12-30")}, self.live, ["2026-12-30"])

    def test_missing_anchor_refused(self):
        with self.assertRaisesRegex(SystemExit, "frontier missing"):
            self.guard({self.day:self.entry}, {**self.live,"meta":{}}, [self.day])

    def test_inconsistent_anchor_refused(self):
        with self.assertRaisesRegex(SystemExit, "frontier missing"):
            self.guard({self.day:self.entry}, {**self.live,"daily":[row(self.last),row("2026-12-30")]}, [self.day])

    def test_missing_frontier_hash_refused(self):
        with self.assertRaisesRegex(SystemExit, "frontier block mismatch"):
            self.guard({self.day:row(self.day)}, {**self.live,"daily":[{"date":self.last}]}, [self.day])

    def test_existing_retry_has_no_write(self):
        self.guard({self.day:self.entry}, self.live, [])

    def test_strict_publication_never_requests_broad_refresh(self):
        incoming = {"daily": [self.entry], "boundaries": {}}
        calls = unittest.mock.Mock(side_effect=[self.live, self.live, {"hash":"a"*64}, self.live])
        publish = unittest.mock.Mock(return_value={"hash":"new"})
        with patch.dict(p["main"].__globals__, {"TOKEN":"test-only", "request":calls,
                "validate":lambda:(incoming,{self.day:self.entry}), "publish_or_confirm":publish}):
            p["main"](require_contiguous=True)
        publish.assert_called_once()
        self.assertEqual(calls.call_count,4)
        self.assertNotIn(unittest.mock.call("/api/admin/refresh",{},authorized=True),calls.call_args_list)

    def test_legacy_manual_publication_still_requests_refresh(self):
        incoming = {"daily": [self.entry], "boundaries": {}}
        calls = unittest.mock.Mock(side_effect=[self.live, self.live, {"hash":"a"*64}, self.live, {}])
        publish = unittest.mock.Mock(return_value={"hash":"new"})
        with patch.dict(p["main"].__globals__, {"TOKEN":"test-only", "request":calls,
                "validate":lambda:(incoming,{self.day:self.entry}), "publish_or_confirm":publish}):
            p["main"]()
        publish.assert_called_once()
        calls.assert_called_with("/api/admin/refresh",{},authorized=True)

class RetrySafety(unittest.TestCase):
    def test_transient_get_recovers_after_two_failures(self):
        error = urllib.error.HTTPError("https://example.test", 503, "Unavailable", {}, None)
        response = MagicMock()
        response.__enter__.return_value = response
        with patch.object(p["urllib"].request, "urlopen", side_effect=[error, error, response]) as call, \
             patch.object(p["time"], "sleep") as sleep, \
             patch.object(p["json"], "load", return_value={"ok": True}):
            self.assertEqual(p["request"]("/data/supply-daily.json"), {"ok": True})
            self.assertEqual(call.call_count, 3)
            self.assertEqual(sleep.call_count, 2)

    def test_post_503_is_never_replayed(self):
        error = urllib.error.HTTPError("https://example.test", 503, "Unavailable", {}, None)
        with patch.object(p["urllib"].request, "urlopen", side_effect=error) as call:
            with self.assertRaises(SystemExit):
                p["request"]("/api/admin/import/supply-daily", {"daily": []}, authorized=False)
            self.assertEqual(call.call_count, 1)

    def test_reports_only_allowlisted_worker_error(self):
        import io
        for message, expected in (("Dataset changed during publication", "Dataset changed during publication"),
                                  ("upstream confidential data", None)):
            error = urllib.error.HTTPError("https://example.test", 409, "Conflict", {},
                                           io.BytesIO(json.dumps({"error": message}).encode()))
            with patch.object(p["urllib"].request, "urlopen", side_effect=error):
                with self.assertRaises(SystemExit) as result:
                    p["request"]("/api/admin/import/supply-daily", {})
            details = json.loads(str(result.exception).split(": ", 1)[1])
            self.assertEqual(details["workerError"], expected)
            self.assertNotIn("confidential", str(result.exception))

    def test_get_403_not_retried(self):
        error = urllib.error.HTTPError("https://example.test", 403, "Forbidden", {}, None)
        with patch.object(p["urllib"].request, "urlopen", side_effect=error) as call:
            with self.assertRaises(SystemExit):
                p["request"]("/data/supply-daily.json")
            self.assertEqual(call.call_count, 1)

    def test_transport_failure_post_not_replayed(self):
        with patch.object(p["urllib"].request, "urlopen", side_effect=TimeoutError()) as call:
            with self.assertRaises(SystemExit):
                p["request"]("/api/admin/import/supply-daily", {}, authorized=False)
            self.assertEqual(call.call_count, 1)

class AmbiguousWriteSafety(unittest.TestCase):
    def setUp(self):
        self.day = today
        self.entry = row(self.day)
        self.protected = row("2026-10-31")
        self.merged = {"daily": [self.protected, self.entry], "boundaries": {}, "meta": {}}
        self.rows = {self.day: self.entry}
        self.protected_rows = {"2026-10-31": json.dumps(self.protected, sort_keys=True)}

    def test_timeout_after_committed_write_accepts_exact_readback(self):
        with patch.dict(p["publish_or_confirm"].__globals__, {"request": unittest.mock.Mock(
                side_effect=[SystemExit("timeout"), self.merged, self.merged])}) as env:
            result = p["publish_or_confirm"](self.merged, self.rows, self.protected_rows, "a"*64)
            self.assertEqual(result["hash"], "confirmed-by-full-readback")
            self.assertEqual(env["request"].call_count, 3)

    def test_timeout_without_commit_refuses_replay(self):
        incomplete = {**self.merged, "daily": [self.protected]}
        mock = unittest.mock.Mock(side_effect=[SystemExit("timeout"), incomplete])
        with patch.dict(p["publish_or_confirm"].__globals__, {"request": mock}):
            with self.assertRaises(SystemExit):
                p["publish_or_confirm"](self.merged, self.rows, self.protected_rows, "a"*64)
        self.assertEqual(mock.call_count, 2)

    def test_success_response_but_wrong_readback_is_refused(self):
        mock = unittest.mock.Mock(side_effect=[{"hash": "ok"}, {**self.merged, "daily": [self.protected]}])
        with patch.dict(p["publish_or_confirm"].__globals__, {"request": mock}):
            with self.assertRaises(SystemExit):
                p["publish_or_confirm"](self.merged, self.rows, self.protected_rows, "a"*64)
        self.assertEqual(mock.call_count, 2)

    def test_success_response_and_exact_readback(self):
        mock = unittest.mock.Mock(side_effect=[{"hash": "ok"}, self.merged])
        with patch.dict(p["publish_or_confirm"].__globals__, {"request": mock}):
            self.assertEqual(p["publish_or_confirm"](self.merged, self.rows, self.protected_rows, "a"*64)["hash"], "ok")
        self.assertEqual(mock.call_count, 2)

if __name__ == "__main__":
    unittest.main(verbosity=2)
