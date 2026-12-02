#!/usr/bin/env python3
"""
Revert backfill_kutsko_pmb.py from its apply log.

For each logged document, sets attorneyStreetAddress back to "old", only where the value is
still "new" (a later edit by a person is kept). Default is DRY-RUN. Pass --apply to write.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

import pymongo
from bson import ObjectId


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", choices=["staging", "production"], required=True)
    parser.add_argument("--log", required=True, help="backfill_log_<env>_apply_<stamp>.jsonl")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    col = pymongo.MongoClient(os.environ[f"MONGODB_{args.env.upper()}_URI"])["data-collection"]["datapoints"]
    total = 0
    with open(args.log) as f:
        for line in f:
            e = json.loads(line)
            if not e.get("modified"):
                continue
            filt = {"_id": ObjectId(e["_id"])}
            arr = [{"g.dataSchemaId": e["dataSchemaId"]}, {"x.key": e["key"], "x.value": e["new"]}]
            if args.apply:
                res = col.update_one(filt, {"$set": {
                    "dataPoints.$[g].dataPoints.$[x].value": e["old"],
                    "dataPoints.$[g].dataPoints.$[x].updatedAt": datetime.now(timezone.utc),
                }}, array_filters=arr)
                total += res.modified_count
            else:
                total += 1
            print(e["_id"], e["userId"], "->", e["old"])
    print(f"{'reverted' if args.apply else 'would revert'}: {total}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
