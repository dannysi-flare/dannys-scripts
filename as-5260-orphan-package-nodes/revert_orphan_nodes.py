#!/usr/bin/env python3
"""
AS-5260 - Revert a backfill_orphan_nodes.py run from its JSONL log.

Unsets `removedAt` on each logged node that the run applied.
Default is DRY-RUN. Pass --apply to write.
"""
import argparse
import json
import os
import sys

import pymongo
from bson import ObjectId


def main():
    """Revert logged removedAt writes; dry-run unless --apply."""
    ap = argparse.ArgumentParser()
    ap.add_argument("log", help="backfill_log_*.jsonl from an --apply run")
    ap.add_argument("--env", choices=["staging", "production"], default="staging")
    ap.add_argument("--uri", help="override mongo URI")
    ap.add_argument("--apply", action="store_true", help="actually write (default: dry-run)")
    args = ap.parse_args()

    uri = args.uri or os.environ.get(
        "MONGODB_STAGING_URI" if args.env == "staging" else "MONGODB_PRODUCTION_URI")
    if not uri:
        sys.exit("No URI. Set MONGODB_%s_URI or pass --uri" % args.env.upper())

    col = pymongo.MongoClient(uri)["services"]["services"]
    n = 0
    with open(args.log) as log:
        for line in log:
            rec = json.loads(line)
            if not rec.get("applied"):
                continue
            n += 1
            if args.apply:
                col.update_one({"_id": ObjectId(rec["_id"])}, {"$unset": {"removedAt": ""}})
    print(f"{'REVERTED' if args.apply else 'DRY-RUN'} {n} nodes")


if __name__ == "__main__":
    main()
