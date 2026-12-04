#!/usr/bin/env python3
"""Offline tests for incident classification. No GitHub or Cloudflare calls."""
import runpy
import unittest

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
    def test_runner_commit_hash_is_not_rate_limiting(self):
        logs = ("2026-12-04T04:35:42Z Commit: b8a594ea514ff44cadb5342986c68b1eac6e22ed\n"
                "UTC boundaries verified\n"
                "AssertionError: Missing closing epoch coverage")
        self.assertEqual(module["classify"]("Reconstruct", logs, [])[0],
                         "Closing epoch not verified")

    def test_commit_hash_or_similar_status_does_not_mean_429(self):
        for logs in ("Commit: b8a594ea514ff44cadb5342986c68b1eac6e22ed",
                     "response status: 4290", "Test rate limit handling"):
            with self.subTest(logs=logs):
                self.assertEqual(module["classify"]("Reconstruct", logs, [])[0],
                                 "Blockchain verification failed")

    def test_explicit_provider_rate_limit_patterns(self):
        for logs in ("RPC HTTP 429 method=block", "response status: 429",
                     "HTTP/1.1 429", "Rate limit exceeded"):
            with self.subTest(logs=logs):
                self.assertEqual(module["classify"]("Reconstruct", logs, [])[0], "Rate limiting")

    def test_unknown(self):
        result = module["classify"]("Other", "unexpected exception", [])
        self.assertEqual(result[0], "Unclassified workflow failure")
if __name__ == "__main__":
    unittest.main(verbosity=2)
