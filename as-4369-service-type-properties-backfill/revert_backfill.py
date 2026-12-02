#!/usr/bin/env python3
"""
AS-4369 - Revert a backfill run from its JSONL log.

Restores each touched document's `properties` to the `before` value the log recorded.
Where `before` was absent (the field did not exist), the field is unset again rather
than written as [], so the document goes back to exactly its pre-run shape.

Only records the log marked as an actual write (backfill / init / repaired) are reverted;
skipped and untouched-anomaly records are ignored.

Default is DRY-RUN. Pass --apply to write.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

import pymongo
from bson import ObjectId

WRITE_ACTIONS = {"backfill", "init", "repaired"}
DB = "catalog"
COLLECTION = "servicescatalog"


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

            before = rec.get("before")
            _id = ObjectId(rec["_id"])
            if before is None:
                stats["unset"] += 1
                ops.append(pymongo.UpdateOne({"_id": _id}, {"$unset": {"properties": ""}}))
            else:
                stats["reverted"] += 1
                ops.append(pymongo.UpdateOne({"_id": _id}, {"$set": {"properties": before}}))
            outf.write(json.dumps({**rec, "revertedTo": before}, default=str) + "\n")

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
