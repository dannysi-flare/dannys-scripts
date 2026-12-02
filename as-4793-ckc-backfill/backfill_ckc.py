#!/usr/bin/env python3
"""
Book the CKC for clients who closed won after vinny PR 7953 and never got one (AS-4793).

Input: clients.csv (caseId, customerId, attorneyId, wonAt) - the clients confirmed missing
from BookIt. Each row is re-checked right before booking, and skipped if:
  - the case is not found
  - the CKC is already done (case.introCalls[attorneyId].strategyReviewCallCompleteDate)
  - the attorney is no longer a responsible attorney on the case's services
  - a CKC was booked since closed won (scheduler send-reminder task for customer + attorney)

Booking is POST <bfm-url>/new-client-call/schedule {caseId, customerId, attorneyId}, the same
createNewClientCall the closed-deal flow runs (it also checks the CKC blacklist).
Reach business-flow-manager-ms with: kubectl port-forward -n vinny deploy/business-flow-manager-ms 8080:80

Writes ckc_backfill_log_<stamp>.jsonl; revert_ckc.py cancels what it booked.
Default is DRY-RUN. Pass --apply to book.
"""
import argparse
import csv
import json
import os
import sys
import time
from datetime import datetime, timezone

import pymongo
import requests
from bson import ObjectId

HERE = os.path.dirname(os.path.abspath(__file__))
SINCE = datetime(2026, 10, 13, tzinfo=timezone.utc)


def ids(value):
    """A hex id as both string and ObjectId, since collections differ."""
    return [value, ObjectId(value)] if ObjectId.is_valid(value) else [value]


def skip_reason(client, row):
    """Why this row must not be booked now, or None."""
    case = client["services"]["casecontainers"].find_one({"_id": {"$in": ids(row["caseId"])}}, {"introCalls": 1})
    if not case:
        return "case not found"
    if ((case.get("introCalls") or {}).get(row["attorneyId"]) or {}).get("strategyReviewCallCompleteDate"):
        return "CKC already done"
    responsible = client["services"]["services"].find_one({
        "caseId": {"$in": ids(row["caseId"])},
        "legalTeam": {"$elemMatch": {"userId": {"$in": ids(row["attorneyId"])}, "role": "RESPONSIBLE_ATTORNEY"}},
    }, {"_id": 1})
    if not responsible:
        return "attorney no longer responsible"
    booked = client["scheduler"]["delayedtasks"].find_one({
        "taskData.url": {"$regex": "new-client-call/send-reminder"},
        "taskData.data.customerId": row["customerId"],
        "taskData.data.attorneyId": row["attorneyId"],
        "createdAt": {"$gte": SINCE},
    }, {"_id": 1})
    if booked:
        return "CKC booked since"
    return None


def main():
    """Re-check each client and book their CKC; dry-run unless --apply."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--bfm-url", default="http://localhost:8080")
    ap.add_argument("--csv", default=os.path.join(HERE, "clients.csv"))
    ap.add_argument("--limit", type=int, help="only the first N rows (try a few first)")
    ap.add_argument("--apply", action="store_true", help="actually book (default: dry-run)")
    args = ap.parse_args()

    uri = os.environ.get("MONGODB_PRODUCTION_URI")
    if not uri:
        sys.exit("Set MONGODB_PRODUCTION_URI")
    client = pymongo.MongoClient(uri)
    rows = list(csv.DictReader(open(args.csv)))[: args.limit]

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log_path = os.path.join(HERE, f"ckc_backfill_log_{'apply' if args.apply else 'dryrun'}_{stamp}.jsonl")
    counts = {}
    with open(log_path, "w") as log:
        for row in rows:
            body = {k: row[k] for k in ("caseId", "customerId", "attorneyId")}
            reason = skip_reason(client, row)
            if reason:
                result = f"skip: {reason}"
            elif not args.apply:
                result = "would book"
            else:
                try:
                    resp = requests.post(f"{args.bfm_url}/new-client-call/schedule", json=body, timeout=60)
                    result = "booked" if resp.ok else f"error {resp.status_code}: {resp.text[:200]}"
                except requests.RequestException as e:
                    result = f"error: {e}"
                time.sleep(1)
            counts[result.split(":")[0]] = counts.get(result.split(":")[0], 0) + 1
            log.write(json.dumps({**body, "result": result}) + "\n")
            print(f"{row['caseId']} {row['attorneyId']}  {result}")

    print(json.dumps(counts, indent=1))
    print(f"log: {log_path}")


if __name__ == "__main__":
    main()
