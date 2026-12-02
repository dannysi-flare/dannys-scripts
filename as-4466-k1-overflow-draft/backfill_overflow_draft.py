#!/usr/bin/env python3
"""
AS-4466 - Add the "I-129F Overflow Form" draft to every version of two K-1 service types.

Draft 6aa77673a1ace1df4b94cae8 was added in clerk on 2026-09-14, which produced a new latest
version on each service type (K-1 step 1 -> v39, K-1 bundle -> v10). Everything already
pinned to an older version never sees it: services carry a serviceTypeVersionId and
getServiceByVersionId serves that pinned document. 445 live services pin versions 3-37 of the
step-1 type and 89 pin versions 7-10 of the bundle, so the draft has to land on the history,
not on a new version.

Hence: in-place $push on every version document, adding no versions. `updatedAt` is left
alone - bumping it would make 49 historical versions read as freshly modified in clerk.

Idempotent: a document already carrying the resourceKey is skipped, so re-running is safe.

Default is DRY-RUN. Pass --apply to write.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

import pymongo
from bson import ObjectId

DB = "catalog"
COLLECTION = "servicescatalog"

SERVICE_TYPE_IDS = [
    "6940925ddf934b51863426a6",  # Marble K-1 Visa - Step 1: I-129F
    "6a54f8911149f524bfb022a4",  # Marble K-1 Visa Bundle - Step 1 + Step 2
]
RESOURCE = {"resourceKey": "6aa77673a1ace1df4b94cae8", "resourceSelector": ["docx_draft"]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", choices=["staging", "production"], default="staging")
    ap.add_argument("--uri", help="override mongo URI")
    ap.add_argument("--apply", action="store_true", help="actually write (default: dry-run)")
    args = ap.parse_args()

    uri = args.uri or os.environ.get(
        "MONGODB_STAGING_URI" if args.env == "staging" else "MONGODB_PRODUCTION_URI")
    if not uri:
        sys.exit("No URI. Set MONGODB_%s_URI or pass --uri" % args.env.upper())

    mode = "APPLY" if args.apply else "DRY-RUN"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    here = os.path.dirname(os.path.abspath(__file__))
    out_path = os.path.join(here, f"backfill_log_{args.env}_{stamp}.jsonl")

    col = pymongo.MongoClient(uri, serverSelectionTimeoutMS=20000)[DB][COLLECTION]

    stats = dict(read=0, backfill=0, already=0, no_resources=0)
    ops = []
    with open(out_path, "w") as outf:
        for stid in SERVICE_TYPE_IDS:
            for doc in col.find({"serviceTypeId": ObjectId(stid)},
                                {"serviceTypeId": 1, "versionId": 1, "serviceTypeName": 1,
                                 "serviceResources": 1}).sort("versionId", 1):
                stats["read"] += 1
                resources = doc.get("serviceResources") or []
                if not resources:
                    stats["no_resources"] += 1
                action = "backfill"
                if any(r.get("resourceKey") == RESOURCE["resourceKey"] for r in resources):
                    stats["already"] += 1
                    action = "already"
                else:
                    stats["backfill"] += 1
                    ops.append(pymongo.UpdateOne({"_id": doc["_id"]},
                                                 {"$push": {"serviceResources": RESOURCE}}))
                outf.write(json.dumps({
                    "action": action, "_id": doc["_id"], "serviceTypeId": doc["serviceTypeId"],
                    "versionId": doc.get("versionId"), "serviceTypeName": doc.get("serviceTypeName"),
                    "beforeCount": len(resources),
                }, default=str) + "\n")

    if ops and args.apply:
        for i in range(0, len(ops), 500):
            col.bulk_write(ops[i:i + 500], ordered=False)

    verify = col.count_documents({
        "serviceTypeId": {"$in": [ObjectId(s) for s in SERVICE_TYPE_IDS]},
        "serviceResources.resourceKey": RESOURCE["resourceKey"]})
    print(f"[{mode}] {json.dumps(stats)}")
    print(f"verify: {verify}/{stats['read']} versions carry the draft")
    print(f"log: {out_path}")
    if not args.apply:
        print("\nDry run - nothing written. Re-run with --apply.")


if __name__ == "__main__":
    main()
