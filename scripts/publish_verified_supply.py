#!/usr/bin/env python3
"""Safely append blockchain-verified daily supply to the live D1 dataset."""
import argparse
import datetime as dt
import json
import os
import sys
import urllib.request
import urllib.error
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
URL = (os.environ.get("TALVORYN_WORKER_URL") or "https://talvoryn-data.paulsimonmodus.workers.dev").rstrip("/")
TOKEN = os.environ.get("OWNER_API_TOKEN")
PROTECTED_BEFORE = "2026-11-01"

def require(condition, message):
    if not condition:
        sys.exit("SAFE PUBLISH REFUSED: " + message)

RETRYABLE_READ_STATUSES = {429, 500, 502, 503, 504}
MAX_READ_ATTEMPTS = 3
KNOWN_WORKER_ERRORS = {
    "Unauthorized", "Use POST", "Use GET", "If-Match revision required",
    "Dataset changed during publication", "Import too large", "Unknown import dataset",
    "Data request failed; inspect source health", "Durable storage is not connected",
    "Verified supply import failed",
}

KNOWN_IMPORT_KINDS = {"d1_storage_limit", "d1_daily_limit", "d1_busy_or_timeout",
                      "d1_error", "unexpected_import_error"}

def worker_error(error):
    try:
        body = json.loads(error.read(2048))
        message = body.get("error")
        if not isinstance(message, str) or message not in KNOWN_WORKER_ERRORS:
            return None
        kind = body.get("kind")
        return message + " (" + kind + ")" if isinstance(kind, str) and kind in KNOWN_IMPORT_KINDS else message
    except (AttributeError, OSError, ValueError):
        return None

def revision_comparison(confirmed, intended):
    if not isinstance(confirmed, dict) or not isinstance(confirmed.get("daily"), list):
        return {"shape": "unrecognized"}
    if any(not isinstance(r, dict) or not isinstance(r.get("date"), str)
           for r in confirmed["daily"]):
        return {"shape": "invalid daily rows"}
    actual = {r["date"]: r for r in confirmed["daily"]}
    expected = {r["date"]: r for r in intended["daily"]}
    return {
        "missingDates": sorted(expected.keys() - actual.keys())[:8],
        "extraDates": sorted(actual.keys() - expected.keys())[:8],
        "differentDates": sorted(d for d in actual.keys() & expected.keys()
                                 if actual[d] != expected[d])[:8],
        "boundariesMatch": confirmed.get("boundaries") == intended.get("boundaries"),
        "metaMatches": confirmed.get("meta") == intended.get("meta"),
    }

def request(path, data=None, authorized=False, expected_revision=None):
    """Retry only GET requests; never blindly replay a possibly committed POST."""
    # Cloudflare blocks the custom Python user agent (403); browser-style requests pass authentication.
    headers = {"Accept": "application/json", "User-Agent": "Mozilla/5.0"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if authorized:
        require(bool(TOKEN), "OWNER_API_TOKEN missing")
        headers["Authorization"] = "Bearer " + TOKEN
    if expected_revision is not None:
        require(bool(authorized) and isinstance(expected_revision, str) and len(expected_revision) == 64, "invalid expected revision")
        headers["If-Match"] = expected_revision
    method = "POST" if data is not None else "GET"
    payload = json.dumps(data).encode() if data is not None else None
    attempts = MAX_READ_ATTEMPTS if method == "GET" else 1
    for attempt in range(attempts):
        req = urllib.request.Request(URL + path, data=payload, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            details = {"path": path, "method": method, "status": error.code,
                       "server": error.headers.get("Server"),
                       "cfRay": error.headers.get("CF-Ray"),
                       "cfMitigated": error.headers.get("cf-mitigated")}
            if method == "GET" and error.code in RETRYABLE_READ_STATUSES and attempt + 1 < attempts:
                print("Transient read error; retry", attempt + 2, "of", attempts, "status", error.code, flush=True)
                time.sleep(min(2 ** attempt, 4))
                continue
            details["workerError"] = worker_error(error) if error.fp is not None else None
            sys.exit("SAFE PUBLISH HTTP ERROR: " + json.dumps(details))
        except (ValueError, UnicodeError):
            sys.exit("SAFE PUBLISH RESPONSE ERROR: non-JSON " + method + " response at " + path)
        except (TimeoutError, urllib.error.URLError) as error:
            if method == "GET" and attempt + 1 < attempts:
                print("Transient read transport failure; retry", attempt + 2, "of", attempts, flush=True)
                time.sleep(min(2 ** attempt, 4))
                continue
            sys.exit("SAFE PUBLISH TRANSPORT ERROR: " + json.dumps(
                {"path": path, "method": method, "errorType": type(error).__name__,
                 "writeOutcome": "unknown; verify readback before any manual retry" if method == "POST" else "no write attempted"}))

def indexed(rows, label):
    require(isinstance(rows, list), label + " daily rows missing")
    dates = [r["date"] for r in rows]
    require(dates == sorted(set(dates)), label + " dates duplicated or unordered")
    return {r["date"]: r for r in rows}

def validate():
    incoming = json.loads((ROOT / "dist/data/supply-daily.json").read_text())
    report = json.loads((ROOT / "dist/data/supply-validation.json").read_text())
    require(report.get("allBlockchainChecksPassed") is True and report.get("dailySupplyConservation") == "passed", "blockchain validation failed")
    require(incoming.get("dailyMonthlyReconciliation") == "passed", "monthly reconciliation failed")
    rows = indexed(incoming.get("daily"), "incoming")
    require(bool(rows), "no incoming days")
    today = dt.datetime.now(dt.timezone.utc).date()
    for day, row in rows.items():
        parsed = dt.date.fromisoformat(day)
        require(day >= PROTECTED_BEFORE and parsed < today, "protected or incomplete UTC day: " + day)
        for field in ("mintYocto", "burnYocto", "startBlock", "endBlock"):
            require(isinstance(row.get(field), str) and bool(row[field]), "missing verified " + field + " on " + day)
        require(int(row["mintYocto"]) >= 0 and int(row["burnYocto"]) >= 0, "negative yocto on " + day)
    boundaries = incoming.get("boundaries")
    require(isinstance(boundaries, dict), "incoming boundary evidence missing")
    for day in rows:
        next_day = (dt.date.fromisoformat(day) + dt.timedelta(days=1)).isoformat()
        require(day in boundaries and next_day in boundaries, "boundary evidence missing for " + day)
    return incoming, rows

def merge(incoming, rows, live):
    old = indexed(live.get("daily"), "live")
    original_protected = {d: json.dumps(r, sort_keys=True) for d, r in old.items() if d < PROTECTED_BEFORE}
    updated = {d: dict(r) for d, r in old.items()}
    new_days = []
    for day, row in rows.items():
        prior = updated.get(day)
        if prior is None:
            updated[day] = dict(row)
            new_days.append(day)
            continue
        for field in ("mintYocto", "burnYocto", "startBlock", "endBlock"):
            require(prior.get(field) is not None and str(prior[field]) == str(row[field]), "existing day differs: " + day + " " + field)
        for field in ("mint", "burn"):
            if prior.get(field) is not None:
                require(abs(float(prior[field]) - float(row[field])) < 1e-8, "existing amount differs: " + day + " " + field)
    for day in rows:
        previous = (dt.date.fromisoformat(day) - dt.timedelta(days=1)).isoformat()
        following = (dt.date.fromisoformat(day) + dt.timedelta(days=1)).isoformat()
        for left, right in ((previous, day), (day, following)):
            if left in updated and right in updated:
                a, b = updated[left].get("endBlock"), updated[right].get("startBlock")
                if a and b:
                    require(a == b, "adjacent block hash mismatch: " + left + " / " + right)
    require(all(json.dumps(updated[d], sort_keys=True) == value for d, value in original_protected.items()), "historical rows changed")
    existing_boundaries = dict(live.get("boundaries") or {})
    for day, evidence in incoming["boundaries"].items():
        if day in existing_boundaries:
            require(existing_boundaries[day] == evidence, "boundary evidence conflict: " + day)
        else:
            existing_boundaries[day] = evidence
    merged = dict(live)
    merged["daily"] = [updated[d] for d in sorted(updated)]
    merged["boundaries"] = existing_boundaries
    merged["meta"] = {**live.get("meta", {}), "lastVerifiedMergeThrough": max(max(rows), live.get("meta", {}).get("lastVerifiedMergeThrough") or ""), "lastVerifiedMergeAt": dt.datetime.now(dt.timezone.utc).isoformat()}
    return merged, new_days, original_protected

def publish_or_confirm(merged, rows, protected, expected_revision):
    """Resolve an ambiguous POST outcome by readback, never by replaying the POST."""
    try:
        result = request("/api/admin/import/supply-daily", merged, authorized=True, expected_revision=expected_revision)
        require(isinstance(result, dict) and bool(result.get("hash")),
                "Cloudflare import did not return a hash; write outcome requires inspection")
    except SystemExit as error:
        print("Publication response failed; checking live dataset before stopping", flush=True)
        message = str(error)
        if message.startswith(("SAFE PUBLISH HTTP ERROR:", "SAFE PUBLISH TRANSPORT ERROR:",
                               "SAFE PUBLISH RESPONSE ERROR:", "SAFE PUBLISH REFUSED:")):
            print(message, flush=True)
        confirmed = request("/data/supply-daily.json")
        if confirmed != merged:
            print("Readback comparison:", json.dumps(revision_comparison(confirmed, merged)), flush=True)
            sys.exit("SAFE PUBLISH REFUSED: ambiguous write outcome; live dataset does not exactly match intended payload; manual investigation required")
        print("Import response failed but complete intended dataset is already live", flush=True)
        result = {"hash": "confirmed-by-full-readback"}
    confirmed = request("/data/supply-daily.json")
    require(confirmed == merged, "post-publication dataset differs from intended payload")
    after = indexed(confirmed.get("daily"), "confirmed")
    for day, row in rows.items():
        require(day in after, "missing published day " + day)
        for field in ("mintYocto", "burnYocto", "startBlock", "endBlock"):
            require(str(after[day].get(field)) == str(row[field]),
                    "readback mismatch " + day + " " + field)
    for day, serialized in protected.items():
        require(json.dumps(after.get(day), sort_keys=True) == serialized,
                "protected history changed: " + day)
    return result

def require_contiguous_append(rows, live, new_days):
    """Daily workflow must resume from the verified live frontier, never jump a gap."""
    if not new_days:
        return
    old = indexed(live.get("daily"), "live")
    anchor = live.get("meta", {}).get("lastVerifiedMergeThrough")
    require(isinstance(anchor, str) and anchor in old and anchor == max(old),
            "verified live frontier missing or inconsistent; use reviewed recovery")
    previous = anchor
    for day in sorted(new_days):
        expected = (dt.date.fromisoformat(previous) + dt.timedelta(days=1)).isoformat()
        require(day == expected, "verified daily gap: expected " + expected + " before " + day)
        previous_row = old[previous] if previous in old else rows[previous]
        require(bool(previous_row.get("endBlock")) and
                previous_row["endBlock"] == rows[day].get("startBlock"),
                "verified frontier block mismatch: " + previous + " / " + day)
        previous = day

def main(dry_run=False, require_contiguous=False):
    incoming, rows = validate()
    live = request("/data/supply-daily.json")
    merged, new_days, protected = merge(incoming, rows, live)
    if require_contiguous:
        require_contiguous_append(rows, live, new_days)
    print("Checked", len(rows), "verified days;", len(new_days), "new days;", len(protected), "protected historical rows", flush=True)
    if dry_run:
        print("Read-only publication plan:", json.dumps({"datesToAppend": new_days, "protectedHistoricalRows": len(protected)}), flush=True)
        return
    if not new_days:
        print("No new dates; no production write needed", flush=True)
        return
    require(bool(TOKEN), "OWNER_API_TOKEN missing")
    # Recheck immediately before the write to avoid overwriting an updated dataset.
    latest = request("/data/supply-daily.json")
    require(latest == live, "live dataset changed since comparison")
    revision = request("/api/admin/revision/supply-daily", authorized=True)
    require(isinstance(revision, dict) and isinstance(revision.get("hash"), str), "live dataset revision missing")
    require(request("/data/supply-daily.json") == live, "live dataset changed before revision-guarded write")
    result = publish_or_confirm(merged, rows, protected, revision["hash"])
    print("Published and verified", len(new_days), "new dates, hash:", result["hash"], flush=True)
    if require_contiguous:
        print("Performance will recompute on the existing Worker schedule; no duplicate collection requested", flush=True)
    else:
        request("/api/admin/refresh", {}, authorized=True)
        print("Requested performance refresh", flush=True)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Validate and compare with live data; never write.")
    parser.add_argument("--require-contiguous", action="store_true", help="Require every new day to extend the verified live frontier without gaps.")
    args = parser.parse_args()
    main(args.dry_run, args.require_contiguous)
