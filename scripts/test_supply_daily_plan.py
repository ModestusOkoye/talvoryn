#!/usr/bin/env python3
"""Offline schedule, frontier, failed-run and exact stage-selection guards."""
import datetime as dt
import unittest
from supply_daily_plan import verify_reservation, reservation_exists, admit_event, require_recent_gap, next_window, select_stage, choose_mode, artifact_name, WORKFLOW, STEP_COLLECT, STEP_COMPARE, STEP_RETAIN

TODAY=dt.date(2026,12,31)
NOW=dt.datetime(2026,12,31,9,23,tzinfo=dt.timezone.utc)
START="2026-12-30"
ROW={"date":"2026-12-29","endBlock":"BAuKvysuUe8PoGHSavHrNSz8Vvz8tj6rhFxTQT8hRGoa","mintYocto":"79659337791385917036965125725","burnYocto":"841752376309052759721506034"}
LIVE={"meta":{"lastVerifiedMergeThrough":"2026-12-29"},"daily":[ROW]}
RID=1457792167
def sample(**changes):
    return {"id":123,"name":artifact_name(START),"expired":False,"expires_at":"2027-01-06T09:00:00Z","digest":"sha256:"+"a"*64,"size_in_bytes":468192,
            "workflow_run":{"id":456,"repository_id":RID,"head_repository_id":RID,"head_branch":"main","head_sha":"abc"},**changes}

def api_factory(artifacts,run_changes=None,step_changes=None):
    run={"path":WORKFLOW,"head_branch":"main","head_sha":"abc","event":"schedule","status":"completed","conclusion":"success"}
    run.update(run_changes or {})
    steps={k:"success" for k in (STEP_COLLECT,STEP_COMPARE,STEP_RETAIN)}
    steps.update(step_changes or {})
    jobs={"total_count":1,"jobs":[{"name":"verify","steps":[{"name":k,"conclusion":v} for k,v in steps.items()]}]}
    def api(path):
        if path.startswith("/actions/artifacts?"):
            return {"total_count":len(artifacts),"artifacts":artifacts}
        if path=="/actions/runs/456":return run
        if path=="/actions/runs/456/jobs?per_page=100":return jobs
        raise AssertionError(path)
    return api

class FrontierTests(unittest.TestCase):
    def test_exact_dec29_anchor(self):self.assertEqual(next_window(LIVE,TODAY),("2026-12-30","2026-12-31"))
    def test_failed_day_remains_earliest_gap(self):self.assertEqual(next_window(LIVE,dt.date(2027,1,3)),("2026-12-30","2026-12-31"))
    def test_no_missing_completed_day(self):self.assertIsNone(next_window(LIVE,dt.date(2026,12,30)))
    def test_manual_exact_earliest_missing(self):self.assertEqual(next_window(LIVE,TODAY,START,"2026-12-31"),(START,"2026-12-31"))
    def test_manual_already_verified_no_recollect(self):self.assertIsNone(next_window(LIVE,TODAY,"2026-12-29",START))
    def test_manual_gap_jump_refused(self):
        with self.assertRaises(ValueError):next_window(LIVE,dt.date(2027,1,2),"2026-12-31","2027-01-01")
    def test_manual_incomplete_day_refused(self):
        with self.assertRaises(ValueError):next_window(LIVE,TODAY,"2026-12-31","2027-01-01")
    def test_missing_frontier_refused(self):
        with self.assertRaises(ValueError):next_window({**LIVE,"meta":{}},TODAY)
    def test_duplicate_rows_refused(self):
        with self.assertRaises(ValueError):next_window({**LIVE,"daily":[ROW,ROW]},TODAY)
    def test_incomplete_anchor_refused(self):
        with self.assertRaises(ValueError):next_window({**LIVE,"daily":[{**ROW,"endBlock":""}]},TODAY)

class StageTests(unittest.TestCase):
    def select(self,artifacts,**kw):return select_stage(api_factory(artifacts,**kw),RID,START,NOW)
    def test_validated_exact_stage(self):self.assertEqual(self.select([sample()]),(123,456))
    def test_empty_stage_collect(self):self.assertIsNone(self.select([]))
    def test_expired_stage_collect(self):self.assertIsNone(self.select([sample(expired=True)]))
    def test_wrong_date_untrusted(self):self.assertIsNone(self.select([sample(name="near-supply-stage-2026-12-29")]))
    def test_name_alone_wrong_workflow_untrusted(self):self.assertIsNone(self.select([sample()],run_changes={"path":"other.yml"}))
    def test_other_branch_untrusted(self):self.assertIsNone(self.select([sample(workflow_run={**sample()["workflow_run"],"head_branch":"other"})]))
    def test_failed_collection_not_valid_stage(self):
        self.assertIsNone(self.select([sample()],run_changes={"conclusion":"failure"},step_changes={STEP_COLLECT:"failure",STEP_COMPARE:"skipped",STEP_RETAIN:"skipped"}))
    def test_failed_validation_not_valid_stage(self):self.assertIsNone(self.select([sample()],run_changes={"conclusion":"failure"},step_changes={STEP_COMPARE:"failure"}))
    def test_failed_upload_not_valid_stage(self):self.assertIsNone(self.select([sample()],run_changes={"conclusion":"failure"},step_changes={STEP_RETAIN:"failure"}))
    def test_later_publish_failure_stage_still_valid(self):
        self.assertEqual(self.select([sample()],run_changes={"conclusion":"failure"},step_changes={"Publish verified days to Cloudflare D1 (only when explicitly enabled)":"failure"}),(123,456))
    def test_in_progress_refuse_duplicate(self):
        with self.assertRaises(ValueError):self.select([sample()],run_changes={"status":"in_progress"})
    def test_metadata_truncation_refuse_duplicate(self):
        with self.assertRaises(ValueError):select_stage(lambda p:{"artifacts":[],"total_count":101},RID,START,NOW)
    def test_incomplete_artifact_identity_refuse_duplicate(self):
        with self.assertRaises(ValueError):self.select([sample(workflow_run={})])
    def test_successful_run_without_stage_proof_refused(self):
        with self.assertRaises(ValueError):self.select([sample()],step_changes={STEP_COMPARE:"skipped"})
    def test_bad_digest_refused(self):
        with self.assertRaises(ValueError):self.select([sample(digest=None)])
    def test_gate_off_prior_stage_skip(self):self.assertEqual(choose_mode((START,"2026-12-31"),(123,456),False),"skip")
    def test_gate_on_scheduled_prior_stage_reuses_without_rpc(self):self.assertEqual(choose_mode((START,"2026-12-31"),(123,456),False,True),"reuse")
    def test_gate_on_without_prior_stage_collects_next_missing(self):self.assertEqual(choose_mode((START,"2026-12-31"),None,False,True),"collect")
    def test_gate_on_no_gap_skip(self):self.assertEqual(choose_mode(None,None,False,True),"skip")
    def test_explicit_reuse_no_provider(self):self.assertEqual(choose_mode((START,"2026-12-31"),(123,456),True),"reuse")
    def test_manual_reuse_missing_refuse_not_collect(self):
        with self.assertRaises(ValueError):choose_mode((START,"2026-12-31"),None,True)
    def test_no_gap_skip(self):self.assertEqual(choose_mode(None,None,False),"skip")
    def test_no_stage_collect(self):self.assertEqual(choose_mode((START,"2026-12-31"),None,False),"collect")


class ReservationSafety(unittest.TestCase):
    WINDOW=("2027-01-01","2027-01-02")
    def test_late_primary_and_backup_serialized(self):
        # Both share one GitHub concurrency group. First observes no marker;
        # second begins only after marker and either stage or partial failure.
        w=self.WINDOW
        self.assertEqual(choose_mode(w,None,False,False,False),"collect")
        self.assertEqual(choose_mode(w,None,False,False,True),"hold")
        self.assertEqual(choose_mode(w,(1,2),False,False,True),"skip")
        self.assertEqual(choose_mode(w,(1,2),False,True,True),"reuse")
        self.assertEqual(choose_mode(None,None,False,False,True),"skip")
        with self.assertRaises(ValueError):choose_mode(w,None,True,False,True)
    def test_reservation_metadata(self):
        name="near-supply-reservation-2027-01-01"
        self.assertTrue(reservation_exists(lambda _:{"total_count":1,"artifacts":[{"name":name,"expired":True}]},"2027-01-01"))
        self.assertFalse(reservation_exists(lambda _:{"total_count":0,"artifacts":[]},"2027-01-01"))
        for data in [{"total_count":1,"artifacts":[]},{"total_count":1,"artifacts":[{"name":"other"}]},{}]:
            with self.assertRaises(ValueError):reservation_exists(lambda _:data,"2027-01-01")
    def test_expiration_cutoff(self):
        require_recent_gap(self.WINDOW,dt.date(2027,1,7))
        with self.assertRaises(ValueError):require_recent_gap(self.WINDOW,dt.date(2027,1,8))
    def test_readback_before_provider(self):
        env={"START":"2027-01-01","RESERVATION_ARTIFACT_ID":"1","RESERVATION_ARTIFACT_DIGEST":"a"*64,"GITHUB_REPOSITORY_ID":"1457792167","GITHUB_RUN_ID":"2","GITHUB_SHA":"b"*40}
        marker={"id":1,"name":"near-supply-reservation-2027-01-01","digest":"sha256:"+"a"*64,"expires_at":"2027-01-31T09:23:00Z","size_in_bytes":350,"expired":False,"workflow_run":{"id":2,"repository_id":1457792167,"head_repository_id":1457792167,"head_branch":"main","head_sha":"b"*40}}
        def api(path): return marker if path=="/actions/artifacts/1" else {"total_count":1,"artifacts":[marker]}
        now=dt.datetime(2027,1,2,tzinfo=dt.timezone.utc)
        verify_reservation(api,env,now)
        for records in [[],[marker,marker],[dict(marker,digest="bad")]]:
            with self.assertRaises(ValueError):
                verify_reservation(lambda path:marker if path=="/actions/artifacts/1" else {"total_count":len(records),"artifacts":records},env,now)
        with self.assertRaises(ValueError):verify_reservation(lambda _:dict(marker,expired=True),env,now)
        with self.assertRaises(ValueError):verify_reservation(lambda _:dict(marker,expires_at="2027-01-03T00:00:00Z"),env,now)
    def test_main_only_admission(self):
        env={"GITHUB_REPOSITORY":"ModestusOkoye/talvoryn","GITHUB_REPOSITORY_ID":"1457792167","GITHUB_REF":"refs/heads/main","GITHUB_EVENT_NAME":"schedule"}
        admit_event(env)
        admit_event(dict(env,GITHUB_EVENT_NAME="workflow_dispatch"))
        for changes in [{"GITHUB_REPOSITORY":"other/talvoryn"},{"GITHUB_REPOSITORY_ID":"1"},{"GITHUB_REF":"refs/heads/recovery/2027-01-01"},{"GITHUB_EVENT_NAME":"create"},{"GITHUB_EVENT_NAME":"push"},{"GITHUB_EVENT_NAME":"issues"}]:
            with self.assertRaises(ValueError):admit_event(dict(env,**changes))

if __name__=="__main__":unittest.main(verbosity=2)
