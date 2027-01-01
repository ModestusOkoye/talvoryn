#!/usr/bin/env python3
"""Read-only bounded next-missing-day and validated artifact selection for daily supply."""
import datetime as dt
import gzip
import hashlib
import json
import os
import pathlib
import re
import shutil
import sys
import urllib.parse
import urllib.request

WORKER = "https://talvoryn-data.paulsimonmodus.workers.dev"
ENDPOINT = "https://near-mainnet.gateway.tatum.io"
WORKFLOW = ".github/workflows/verify-supply-recent.yml"
STEP_COLLECT = "Reconstruct and validate recent supply"
STEP_COMPARE = "Compare verified day to live frontier (read only)"
STEP_RETAIN = "Retain validated stage evidence"
ROW_FILES = ("supply-daily.json", "supply-history.json", "supply-validation.json")
UTC = dt.timezone.utc

def require(condition, reason):
    if not condition:
        raise ValueError(reason)

def parse_day(s):
    require(isinstance(s,str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}',s), "invalid ISO day")
    return dt.date.fromisoformat(s)

def next_window(live, today, requested_start="", requested_end=""):
    """Fail closed on unknown live frontier; never fetch past a missing day."""
    rows=live.get("daily"); require(isinstance(rows,list) and rows, "live rows unavailable")
    dates=[parse_day(r.get("date")) for r in rows]
    require(dates==sorted(set(dates)), "live dates unordered or duplicated")
    anchor=parse_day(live.get("meta",{}).get("lastVerifiedMergeThrough"))
    require(anchor==dates[-1] and anchor<today, "verified frontier inconsistent")
    require(bool(rows[-1].get("endBlock")) and rows[-1].get("mintYocto") is not None
            and rows[-1].get("burnYocto") is not None, "verified frontier evidence incomplete")
    start=anchor+dt.timedelta(days=1); end=start+dt.timedelta(days=1)
    if requested_start or requested_end:
        require(bool(requested_start and requested_end), "manual dates must both be provided")
        a,b=parse_day(requested_start),parse_day(requested_end)
        require(b==a+dt.timedelta(days=1) and b<=today, "manual window must be one completed UTC day")
        if a<=anchor:
            return None  # verified frontier already reaches this day; do not recollect
        require(a==start and b==end, "manual date must be earliest missing completed UTC day")
    if end>today:
        return None
    require(start>=dt.date(2026,11,1), "protected history; use reviewed migration")
    return start.isoformat(),end.isoformat()

def artifact_name(start):
    return "near-supply-stage-"+start

def select_stage(api, repository_id, start, now):
    """Select only unexpired immutable exact-day artifact from successful main stage steps."""
    name=artifact_name(start)
    response=api("/actions/artifacts?"+urllib.parse.urlencode({"name":name,"per_page":100}))
    artifacts=response.get("artifacts")
    require(isinstance(artifacts,list) and response.get("total_count")==len(artifacts),
            "incomplete GitHub artifact metadata; refuse duplicate collection")
    valid=[]
    for a in artifacts:
        if a.get("name")!=name or a.get("expired") is True: continue
        require(a.get("expired") is False,"unknown artifact expiry")
        try: expires=dt.datetime.fromisoformat(a["expires_at"].replace("Z","+00:00"))
        except (KeyError,AttributeError,ValueError): raise ValueError("unverifiable artifact expiry")
        if expires<=now: continue
        wr=a.get("workflow_run") or {}
        require(all(k in wr for k in ("head_branch","repository_id","head_repository_id","id","head_sha")),"incomplete artifact workflow identity; refuse duplicate collection")
        if wr.get("head_branch")!="main" or wr.get("repository_id")!=repository_id or wr.get("head_repository_id")!=repository_id: continue
        rid=wr.get("id")
        require(isinstance(rid,int) and rid>0,"invalid stage run ID")
        run=api(f"/actions/runs/{rid}")
        require(all(k in run for k in ("path","head_branch","event","status","head_sha","conclusion")),"incomplete run metadata; refuse duplicate collection")
        if run.get("path")!=WORKFLOW or run.get("head_branch")!="main" or run.get("event") not in ("schedule","workflow_dispatch"): continue
        require(run.get("status")=="completed","stage is not finished; refuse duplicate collection")
        require(run.get("head_sha")==wr.get("head_sha"),"artifact/run commit mismatch")
        jobs=api(f"/actions/runs/{rid}/jobs?per_page=100")
        require(isinstance(jobs.get("jobs"),list) and jobs.get("total_count")==len(jobs["jobs"]),
                "incomplete stage job metadata")
        for job in jobs["jobs"]:
            if job.get("name")!="verify": continue
            steps={s.get("name"):s.get("conclusion") for s in job.get("steps",[])}
            if not all(steps.get(k)=="success" for k in (STEP_COLLECT,STEP_COMPARE,STEP_RETAIN)):
                require(run.get("conclusion")!="success","successful run lacks validated stage proof; inspect before collecting again")
                continue  # incomplete/failed collection isn't a validated stage
            # A later publication failure doesn't invalidate the successfully retained read-only artifact.
            require(run.get("conclusion")=="success" or steps.get("Publish verified days to Cloudflare D1 (only when explicitly enabled)")=="failure",
                    "unexpected failed stage; inspect before collecting again")
            require(re.fullmatch(r"sha256:[a-f0-9]{64}",a.get("digest") or "") and isinstance(a.get("id"),int)
                    and isinstance(a.get("size_in_bytes"),int) and a["size_in_bytes"]>0,
                    "validated stage artifact identity invalid")
            valid.append((a["id"],rid))
    return max(valid) if valid else None

def reservation_exists(api, start):
    """Any exact reservation means collection was admitted; never auto-retry unresolved evidence."""
    name="near-supply-reservation-"+start
    response=api("/actions/artifacts?"+urllib.parse.urlencode({"name":name,"per_page":100}))
    artifacts=response.get("artifacts")
    require(isinstance(artifacts,list) and response.get("total_count")==len(artifacts),
            "incomplete reservation metadata; refuse collection")
    require(all(isinstance(a,dict) and a.get("name")==name for a in artifacts),
            "unexpected reservation metadata; refuse collection")
    return bool(artifacts)

def verify_reservation(api, env, now=None):
    """Collection can start only once the durable admission marker is independently visible."""
    aid=int(env["RESERVATION_ARTIFACT_ID"])
    name="near-supply-reservation-"+parse_day(env["START"]).isoformat()
    digest=env["RESERVATION_ARTIFACT_DIGEST"]
    require(aid>0 and re.fullmatch(r"[a-f0-9]{64}",digest),"invalid reservation upload receipt")
    a=api(f"/actions/artifacts/{aid}")
    wr=a.get("workflow_run") or {}
    now=now or dt.datetime.now(UTC)
    try:expires=dt.datetime.fromisoformat(a["expires_at"].replace("Z","+00:00"))
    except (KeyError,AttributeError,ValueError):raise ValueError("reservation expiry not verified")
    require(expires>=now+dt.timedelta(days=7) and isinstance(a.get("size_in_bytes"),int) and
            0<a["size_in_bytes"]<=4096,"reservation retention/size inadequate")
    rid=int(env["GITHUB_REPOSITORY_ID"])
    require(a.get("id")==aid and a.get("name")==name and a.get("digest")=="sha256:"+digest and
            a.get("expired") is False and wr.get("id")==int(env["GITHUB_RUN_ID"]) and
            wr.get("repository_id")==rid and wr.get("head_repository_id")==rid and
            wr.get("head_branch")=="main" and wr.get("head_sha")==env["GITHUB_SHA"],
            "reservation readback identity/digest mismatch")
    response=api("/actions/artifacts?"+urllib.parse.urlencode({"name":name,"per_page":100}))
    records=response.get("artifacts")
    require(isinstance(records,list) and response.get("total_count")==len(records)==1 and
            records[0].get("id")==aid and records[0].get("name")==name and
            records[0].get("digest")=="sha256:"+digest,
            "unique reservation is not visible in exact-day list; refuse archival collection")

def run_verify_reservation():
    admit_event(os.environ)
    token=os.environ["GH_TOKEN"]
    require(bool(token),"GitHub read-only metadata token missing")
    repo=os.environ["GITHUB_REPOSITORY"]
    verify_reservation(lambda path:get_json("https://api.github.com/repos/"+repo+path,token),os.environ)
    print("Verified unique immutable reservation before archival requests",flush=True)

def choose_mode(window, stage, reuse, auto_reuse=False, reserved=False):
    if window is None:
        return "skip"
    if stage:
        return "reuse" if reuse or auto_reuse else "skip"
    require(not reuse, "no validated unexpired stage for requested recovery; do not recollect")
    return "hold" if reserved else "collect"

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def get_json(url,token=None):
    headers={"Accept":"application/json","User-Agent":"Mozilla/5.0","Cache-Control":"no-cache"}
    if token: headers["Authorization"]="Bearer "+token
    req=urllib.request.Request(url,headers=headers)
    try:
        with urllib.request.build_opener(NoRedirect()).open(req,timeout=25) as result:
            return json.load(result)
    except Exception as e:
        raise RuntimeError(f"Read-only metadata check failed: {type(e).__name__}; no provider requests") from None

def admit_event(env):
    require(env.get("GITHUB_REPOSITORY")=="ModestusOkoye/talvoryn" and
            env.get("GITHUB_REPOSITORY_ID")=="1457792167" and
            env.get("GITHUB_REF")=="refs/heads/main" and
            env.get("GITHUB_EVENT_NAME") in ("schedule","workflow_dispatch"),
            "only approved default-main repository workflow may select collection")

def require_recent_gap(window,today):
    require((today-parse_day(window[0])).days<=6,"stale gap needs reviewed recovery")

def run_plan():
    admit_event(os.environ)
    today=dt.datetime.now(UTC).date()
    live=get_json(WORKER+"/data/supply-daily.json")
    window=next_window(live,today,os.getenv("REQUEST_START",""),os.getenv("REQUEST_END",""))
    reuse=os.getenv("REUSE_VALIDATED_STAGE","").lower()=="true"
    auto_reuse=os.getenv("AUTO_REUSE_VALIDATED_STAGE","").lower()=="true"
    stage=None
    reserved=False
    if window:
        repo=os.environ["GITHUB_REPOSITORY"]
        require(repo=="ModestusOkoye/talvoryn","unexpected GitHub repository")
        token=os.environ["GH_TOKEN"]
        require(bool(token),"GitHub read-only metadata token missing")
        api=lambda path:get_json("https://api.github.com/repos/"+repo+path,token)
        stage=select_stage(api,int(os.environ["GITHUB_REPOSITORY_ID"]),window[0],dt.datetime.now(UTC))
        if stage is None:
            # Reservation retained 30d; never auto-collect a gap beyond 6 UTC days.
            require_recent_gap(window,today)
            reserved=reservation_exists(api,window[0])
    mode=choose_mode(window,stage,reuse,auto_reuse,reserved)
    start,end=window or ("","")
    print("Daily plan:",mode,"window",start,end,"validated prior artifact",stage or "none",flush=True)
    with open(os.environ["GITHUB_OUTPUT"],"a") as out:
        for k,v in (("mode",mode),("start",start),("end",end),("artifact_id",stage[0] if stage else ""),("run_id",stage[1] if stage else "")):
            print(f"{k}={v}",file=out)
    with open(os.environ["GITHUB_ENV"],"a") as out:
        print(f"START={start}\nEND={end}",file=out)

def restore_stage(folder,start,end,destination):
    """Validate exact expected files, hashes, date and raw evidence before reuse; no RPC."""
    folder=pathlib.Path(folder); dest=pathlib.Path(destination)
    results=folder/"recent-supply-results"; raw=folder/"dist/data/supply-evidence"
    manifest=results/"SHA256SUMS"
    require(manifest.is_file() and not manifest.is_symlink(),"stage manifest missing")
    expected={f"recent-supply-results/{n}" for n in ROW_FILES}; found=set()
    for line in manifest.read_text().splitlines():
        bits=line.split()
        require(len(bits)==2 and re.fullmatch(r"[a-f0-9]{64}",bits[0]) and bits[1] in expected and bits[1] not in found,"invalid stage manifest")
        file=folder/bits[1];require(file.is_file() and not file.is_symlink(),"stage file missing")
        require(hashlib.sha256(file.read_bytes()).hexdigest()==bits[0],"stage file checksum mismatch")
        found.add(bits[1])
    require(found==expected,"stage manifest incomplete")
    daily=json.loads((results/ROW_FILES[0]).read_text()); history=json.loads((results/ROW_FILES[1]).read_text()); validation=json.loads((results/ROW_FILES[2]).read_text())
    require([r["date"] for r in daily["daily"]]==[start] and all(x.get("meta",{}).get("from")==start and x["meta"].get("toExclusive")==end and x["meta"].get("rpc")==ENDPOINT for x in (daily,history)),"stage date/provider mismatch")
    require(validation.get("allBlockchainChecksPassed") is True and validation.get("dailySupplyConservation")=="passed" and daily.get("dailyMonthlyReconciliation")=="passed","stage did not pass validation")
    files=list(raw.glob("*.json.gz"))
    require(0<len(files)<=150,"stage raw evidence missing or excess")
    for f in files:
        require(f.is_file() and not f.is_symlink(),"invalid raw evidence file")
        with gzip.open(f,"rt") as stream: obj=json.load(stream)
        require(obj.get("endpoint")==ENDPOINT and "error" not in obj.get("response",{}),"unexpected evidence endpoint/error")
        key=hashlib.sha256(json.dumps({"endpointFingerprint":hashlib.sha256(ENDPOINT.encode()).hexdigest(),"req":obj["request"]},sort_keys=True).encode()).hexdigest()
        require(f.name==key+".json.gz","raw request digest mismatch")
    (dest/"supply-evidence").mkdir(parents=True,exist_ok=True)
    require(not list((dest/"supply-evidence").glob("*.json.gz")),"unexpected existing evidence; refuse mixed stage")
    for n in ROW_FILES: shutil.copyfile(results/n,dest/n)
    for f in files: shutil.copyfile(f,dest/"supply-evidence"/f.name)
    print("Validated immutable stage hashes, exact date and",len(files),"raw files; replay blockchain validator offline next")

if __name__=="__main__":
    try:
        if len(sys.argv)==2 and sys.argv[1]=="plan":run_plan()
        elif len(sys.argv)==2 and sys.argv[1]=="verify-reservation":run_verify_reservation()
        elif len(sys.argv)==6 and sys.argv[1]=="restore":restore_stage(*sys.argv[2:])
        else: raise ValueError("usage: supply_daily_plan.py plan | verify-reservation | restore FOLDER START END DEST")
    except (ValueError,RuntimeError,KeyError,TypeError) as error:
        print("SAFE DAILY PLAN/RESTORE REFUSED:",str(error) if isinstance(error,(ValueError,RuntimeError)) else type(error).__name__,file=sys.stderr)
        sys.exit(1)
