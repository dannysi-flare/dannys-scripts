#!/usr/bin/env python3
"""
AS-4466 - Revert a backfill run from its JSONL log: $pull the draft resource from every
document the run actually wrote (action == "backfill"). Default is DRY-RUN; pass --apply.
"""
import argparse
import json
import os
import sys

import pymongo
from bson import ObjectId

RESOURCE_KEY = "6aa77673a1ace1df4b94cae8"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log", help="backfill_log_*.jsonl produced by an --apply run")
    ap.add_argument("--env", choices=["staging", "production"], default="staging")
    ap.add_argument("--uri")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    uri = args.uri or os.environ.get(
        "MONGODB_STAGING_URI" if args.env == "staging" else "MONGODB_PRODUCTION_URI")
    if not uri:
        sys.exit("No URI. Set MONGODB_%s_URI or pass --uri" % args.env.upper())

    ids = [ObjectId(json.loads(l)["_id"]) for l in open(args.log)
           if l.strip() and json.loads(l)["action"] == "backfill"]
    col = pymongo.MongoClient(uri, serverSelectionTimeoutMS=20000)[
        "catalog"]["servicescatalog"]

    if args.apply:
        res = col.update_many({"_id": {"$in": ids}},
                              {"$pull": {"serviceResources": {"resourceKey": RESOURCE_KEY}}})
        print(f"[APPLY] matched={res.matched_count} modified={res.modified_count}")
    else:
        print(f"[DRY-RUN] would pull the draft from {len(ids)} documents. Re-run with --apply.")


if __name__ == "__main__":
    main()
