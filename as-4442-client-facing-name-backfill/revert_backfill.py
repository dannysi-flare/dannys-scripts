#!/usr/bin/env python3
"""
AS-4442 - Revert a backfill run from its JSONL log.

Restores each touched document's `content.clientFacingName` to the value the log recorded.
Where the field was absent before the run (`beforePresent: false`) it is unset again rather
than written as null, so the document goes back to exactly its pre-run shape.

Only records marked as an actual write (`backfill`) are reverted; skipped and anomaly
records are ignored - the backfill never wrote them.

Default is DRY-RUN. Pass --apply to write.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

import pymongo
from bson import ObjectId

WRITE_ACTIONS = {"backfill"}
DB = "catalog"
COLLECTION = "servicescatalog"
FIELD = "content.clientFacingName"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log", help="backfill_log_*.jsonl produced by an --apply run")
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
    out_path = os.path.join(os.path.dirname(os.path.abspath(args.log)),
                            f"revert_log_{args.env}_{stamp}.jsonl")

    client = pymongo.MongoClient(uri, serverSelectionTimeoutMS=20000)
    col = client[DB][COLLECTION]

    stats = dict(read=0, reverted=0, unset=0, ignored=0)
    ops = []
    outf = open(out_path, "w")

    with open(args.log) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            stats["read"] += 1
            if rec.get("action") not in WRITE_ACTIONS:
                stats["ignored"] += 1
                continue

            _id = ObjectId(rec["_id"])
            if rec.get("beforePresent"):
                stats["reverted"] += 1
                ops.append(pymongo.UpdateOne({"_id": _id}, {"$set": {FIELD: rec.get("before")}}))
            else:
                stats["unset"] += 1
                ops.append(pymongo.UpdateOne({"_id": _id}, {"$unset": {FIELD: ""}}))
            outf.write(json.dumps({**rec, "revertedTo": rec.get("before")}, default=str) + "\n")

    outf.close()

    if ops and args.apply:
        for i in range(0, len(ops), 500):
            col.bulk_write(ops[i:i + 500], ordered=False)

    print(f"[{mode}] {json.dumps(stats)}")
    print(f"log: {out_path}")
    if not args.apply:
        print("\nDry run - nothing written. Re-run with --apply.")


if __name__ == "__main__":
    main()
