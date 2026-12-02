#!/usr/bin/env python3
"""
Add ServiceTypeProperty.LEGACY to every service type that is not a Package 2.0 type.

Package 2.0 types carry PACKAGE_ROOT, PHASE or SCOPE. Every other type gets LEGACY, the old
installments-model PACKAGE and INSTALLMENT types included (decided with Danny, 2026-11-04).

Only the latest version of each serviceTypeId is written (catalog.servicescatalog keeps one
document per version). Services pinned to an older version do not see LEGACY.

Deploy the vinny enum change first: a gateway without LEGACY in its schema fails to serialize it.

Writes legacy_log_<env>_<mode>_<stamp>.jsonl. --revert <log> pulls LEGACY from the documents
that the log marks as written. Default is DRY-RUN. Pass --apply to write.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

import pymongo
from bson import ObjectId

HERE = os.path.dirname(os.path.abspath(__file__))
LEGACY = "LEGACY"
PACKAGE_2_0 = ["PACKAGE_ROOT", "PHASE", "SCOPE"]


def latest_version_ids(col):
    """_ids of the highest-versionId document per serviceTypeId."""
    pipeline = [
        {"$sort": {"versionId": pymongo.ASCENDING}},
        {"$group": {"_id": "$serviceTypeId", "docId": {"$last": "$_id"}}},
    ]
    return [row["docId"] for row in col.aggregate(pipeline, allowDiskUse=True)]


def backfill(col, apply, log):
    """Add LEGACY to the latest non-Package-2.0 versions. Returns counts."""
    counts = {}
    batch = []
    for doc in col.find({"_id": {"$in": latest_version_ids(col)}},
                        {"serviceTypeId": 1, "versionId": 1, "serviceTypeName": 1, "properties": 1}):
        props = doc.get("properties") or []
        if any(p in PACKAGE_2_0 for p in props):
            action = "skip: package 2.0"
        elif LEGACY in props:
            action = "skip: already legacy"
        else:
            action = "written" if apply else "would write"
            batch.append(doc["_id"])
            if apply and len(batch) >= 1000:
                col.update_many({"_id": {"$in": batch}}, {"$addToSet": {"properties": LEGACY}})
                batch = []
        counts[action] = counts.get(action, 0) + 1
        log.write(json.dumps({"_id": str(doc["_id"]), "serviceTypeId": str(doc.get("serviceTypeId")),
                              "versionId": doc.get("versionId"), "name": doc.get("serviceTypeName"),
                              "before": props, "action": action}) + "\n")
    if apply and batch:
        col.update_many({"_id": {"$in": batch}}, {"$addToSet": {"properties": LEGACY}})
    return counts


def revert(col, apply, log_path):
    """Pull LEGACY from every document the log marks as written. Returns counts."""
    ids = [ObjectId(r["_id"]) for r in map(json.loads, open(log_path)) if r["action"] == "written"]
    if apply:
        res = col.update_many({"_id": {"$in": ids}}, {"$pull": {"properties": LEGACY}})
        return {"reverted": res.modified_count}
    return {"would revert": len(ids)}


def main():
    """Parse args, connect, run the backfill or the revert."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", choices=["staging", "production"], default="staging")
    ap.add_argument("--apply", action="store_true", help="write (default: dry-run)")
    ap.add_argument("--revert", metavar="LOG", help="undo a run from its --apply log")
    args = ap.parse_args()

    uri = os.environ.get(f"MONGODB_{args.env.upper()}_URI")
    if not uri:
        sys.exit(f"Set MONGODB_{args.env.upper()}_URI")
    col = pymongo.MongoClient(uri)["catalog"]["servicescatalog"]

    if args.revert:
        counts = revert(col, args.apply, args.revert)
    else:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        log_path = os.path.join(HERE, f"legacy_log_{args.env}_{'apply' if args.apply else 'dryrun'}_{stamp}.jsonl")
        with open(log_path, "w") as log:
            counts = backfill(col, args.apply, log)
        print(f"log: {log_path}")
    print(json.dumps(counts, indent=1))


if __name__ == "__main__":
    main()
