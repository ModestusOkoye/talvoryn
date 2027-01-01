#!/usr/bin/env python3
"""Offline tests for incident classification. No GitHub or Cloudflare calls."""
import runpy
import unittest
import copy
import json
import os
from unittest.mock import Mock, patch

module = runpy.run_path("scripts/triage_supply_failure.py", run_name="test_module")
class TriageTests(unittest.TestCase):
    def test_request_specific_403(self):
        result = module["classify"]("Publish", "HTTP Error 403: Forbidden",
                                    [{"status": 200}, {"status": 200}])
        self.assertIn("request-specific", result[0])
    def test_conflict_never_auto_repairs(self):
        result = module["classify"]("Publish", "boundary evidence conflict", [])
        self.assertIn("STOP", result[1])
    def test_rate_limit(self):
        result = module["classify"]("Reconstruct", "HTTP Error 429", [])
        self.assertEqual(result[0], "Rate limiting")
    def test_unknown(self):
        result = module["classify"]("Other", "unexpected exception", [])
        self.assertEqual(result[0], "Unclassified workflow failure")
    def hold_fixture(self):
        sha = "a" * 40
        workflow = {"path": ".github/workflows/verify-supply-recent.yml", "head_branch": "main",
                    "event": "schedule", "status": "completed", "conclusion": "failure",
                    "repository": {"id": 1457792167}, "head_repository": {"id": 1457792167},
                    "head_sha": sha}
        steps = [{"name": name, "conclusion": "success"} for name in module["HOLD_SUCCESS_STEPS"]]
        steps += [{"name": module["HOLD_STEP"], "conclusion": "failure"}]
        steps += [{"name": name, "conclusion": "skipped"} for name in module["HOLD_SKIPPED_STEPS"]]
        jobs = {"total_count": 1, "jobs": [{"id":99, "name": "verify", "status": "completed",
                   "conclusion": "failure", "head_sha": sha, "steps": steps}]}
        return workflow, jobs
    def test_intentional_hold_only(self):
        w, j = self.hold_fixture()
        f = module["intentional_reservation_hold"]
        self.assertEqual(next(s for s in j["jobs"][0]["steps"] if s["name"] == "Post Run actions/setup-python@v5")["conclusion"], "skipped")
        self.assertTrue(f(w, j))
        self.assertTrue(f(dict(w, event="workflow_dispatch"), j))
        for changed in [dict(w, head_branch="other"), dict(w, conclusion="success"),
                        dict(w, head_repository={"id": 999}), dict(w, event="push"), dict(w, path="other"),
                        dict(w, head_sha="bad"), dict(w, event=None), dict(w, repository=[]), dict(w, path=None), None]:
            self.assertFalse(f(changed, j))
        for mutation in ("collector_success", "collector_failure", "planner_failure", "unknown_step",
                         "missing_skip", "truncated", "duplicate", "unknown_success", "head_mismatch",
                         "malformed_steps", "malformed_job", "malformed_response", "setup_post_wrong_conclusion"):
            x = copy.deepcopy(j); steps = x["jobs"][0]["steps"]
            by_name = {s["name"]: s for s in steps}
            if mutation == "collector_success": by_name["Reconstruct and validate recent supply"]["conclusion"] = "success"
            elif mutation == "collector_failure": by_name["Reconstruct and validate recent supply"]["conclusion"] = "failure"
            elif mutation == "planner_failure": by_name[module["PLAN_STEP"]]["conclusion"] = "failure"
            elif mutation == "unknown_step": steps.append({"name":"Other","conclusion":"failure"})
            elif mutation == "missing_skip": steps.pop()
            elif mutation == "truncated": x["total_count"] = 2
            elif mutation == "duplicate": steps.append(dict(steps[1]))
            elif mutation == "unknown_success": steps.append({"name":"Unexpected provider","conclusion":"success"})
            elif mutation == "head_mismatch": x["jobs"][0]["head_sha"] = "b" * 40
            elif mutation == "malformed_steps": x["jobs"][0]["steps"] = [None]
            elif mutation == "malformed_job": x["jobs"] = [None]
            elif mutation == "malformed_response": x = None
            elif mutation == "setup_post_wrong_conclusion": by_name["Post Run actions/setup-python@v5"]["conclusion"] = "failure"
            self.assertFalse(f(w, x), mutation)
    def test_intentional_hold_never_probes_or_posts(self):
        w, j = self.hold_fixture()
        path = Mock()
        glob = module["run"].__globals__
        requests = []
        def read_only(p, method="GET", payload=None):
            requests.append((p, method, payload))
            self.assertEqual(method, "GET")
            self.assertIsNone(payload)
            if p.endswith("/actions/runs/123"): return w
            if p.endswith("/actions/runs/123/jobs?per_page=100"): return j
            self.fail("Unexpected API call " + p)
        with patch.dict(glob, {"REPO": "ModestusOkoye/talvoryn", "TOKEN": "mock",
                               "api": read_only, "inspect_worker": Mock(side_effect=AssertionError("probe")),
                               "Path": Mock(return_value=path)}), patch.dict(os.environ,
                                          {"FAILED_RUN_ID": "123", "MANUAL_RUN_ID": ""}), patch.object(module["subprocess"], "run",
                                          side_effect=AssertionError("logs")):
            module["run"]()
        self.assertEqual(len(requests), 2)
        summary = json.loads(path.write_text.call_args.args[0])
        self.assertEqual(summary["status"], "held_reserved_no_collection")
        self.assertFalse(summary["collection_attempted"])
        self.assertFalse(summary["publication_attempted"])
        self.assertFalse(summary["public_issue_created"])
        self.assertFalse(summary["public_issue_updated"])

    def test_genuine_source_failure_retains_existing_triage_path(self):
        w, j = self.hold_fixture()
        steps = j["jobs"][0]["steps"]
        for step in steps:
            if step["name"] == module["HOLD_STEP"]: step["conclusion"] = "skipped"
            if step["name"] == "Reconstruct and validate recent supply": step["conclusion"] = "failure"
        calls = []
        def mocked_api(p, method="GET", payload=None):
            calls.append((p, method, payload))
            if p.endswith("/actions/runs/123"): return w
            if p.endswith("/actions/runs/123/jobs?per_page=100"): return j
            if p.endswith("/issues?state=open&per_page=100"):
                return [{"number": 7, "body": module["MARKER"], "html_url": "mock"}]
            if p.endswith("/issues/7/comments") and method == "POST": return {}
            self.fail("Unexpected mock call " + p)
        glob = module["run"].__globals__
        path = Mock()
        read_probe = Mock(return_value=[{"status": 200}, {"status": 200}])
        # All actions mocked: no real requests, issues, worker probes, or log retrieval.
        with patch.dict(glob, {"REPO":"ModestusOkoye/talvoryn", "TOKEN":"mock", "api":mocked_api,
                               "inspect_worker":read_probe, "Path":Mock(return_value=path)}), patch.dict(os.environ,
                              {"FAILED_RUN_ID":"123","MANUAL_RUN_ID":""}), patch.object(module["subprocess"], "run", return_value=Mock(returncode=0, stdout="source failure")):
            module["run"]()
        read_probe.assert_called_once()
        self.assertEqual(calls[-1][1], "POST")
        self.assertIn("/issues/7/comments", calls[-1][0])
        summary = json.loads(path.write_text.call_args.args[0])
        self.assertEqual(summary["failed_step"], "Reconstruct and validate recent supply")
        self.assertEqual(summary["classification"], "Blockchain verification failed")

if __name__ == "__main__":
    unittest.main(verbosity=2)
