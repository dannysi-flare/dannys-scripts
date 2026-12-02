#!/usr/bin/env python3
"""
Add the PMB to Doug Kutsko's street address on his existing clients' data points.

Request: Noa Gilady, Slack DM 2026-11-25. Doug's profile (users.users 630904a8df669f000848e225)
holds the PMB in attorneyData.lawFirm.address.unit. Hydration copies it to a separate
attorneyStreetAddressUnit data point, and the Ohio forms read only attorneyStreetAddress,
so the PMB never reaches the forms.

Collection: data-collection.datapoints. One document per user:
  { userId, dataPoints: [ { dataSchemaId, dataPoints: [ { key, value, updatedAt, ... } ] } ] }

Rules:
  - attorneyStreetAddress == OLD and attorneyLastName == "Kutsko" in the same group
      -> set value to NEW and bump updatedAt
  - any other value (already fixed by hand, other spellings, typos) -> not touched
  - attorneyStreetAddressUnit -> not touched (the Ohio forms do not read it)

Default is DRY-RUN. Pass --apply to write.
Connection: MONGODB_STAGING_URI / MONGODB_PRODUCTION_URI from env.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

import pymongo

DB = "data-collection"
COLLECTION = "datapoints"
KEY = "attorneyStreetAddress"
OLD = "1985 W. Henderson Rd."
NEW = "1985 W. Henderson Rd., PMB 61539"
LAST_NAME = "Kutsko"


def find_targets(col):
    """Yield (doc _id, userId, dataSchemaId) for each group that holds the old Kutsko street."""
    pipeline = [
        {"$match": {"dataPoints.dataPoints": {"$elemMatch": {"key": KEY, "value": OLD}}}},
        {"$unwind": "$dataPoints"},
        {"$match": {"dataPoints.dataPoints": {"$elemMatch": {"key": KEY, "value": OLD}}}},
        {"$match": {"dataPoints.dataPoints": {"$elemMatch": {"key": "attorneyLastName", "value": LAST_NAME}}}},
        {"$project": {"userId": 1, "dataSchemaId": "$dataPoints.dataSchemaId"}},
    ]
    for row in col.aggregate(pipeline):
        yield row["_id"], row["userId"], row["dataSchemaId"]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env", choices=["staging", "production"], required=True)
    parser.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    parser.add_argument("--limit", type=int, default=0, help="stop after N documents")
    args = parser.parse_args()

    uri = os.environ[f"MONGODB_{args.env.upper()}_URI"]
    col = pymongo.MongoClient(uri)[DB][COLLECTION]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    mode = "apply" if args.apply else "dryrun"
    log_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"backfill_log_{args.env}_{mode}_{stamp}.jsonl")

    targets = list(find_targets(col))
    if args.limit:
        targets = targets[: args.limit]

    changed = 0
    with open(log_path, "w") as log:
        for doc_id, user_id, schema_id in targets:
            entry = {"_id": str(doc_id), "userId": user_id, "dataSchemaId": schema_id, "key": KEY, "old": OLD, "new": NEW}
            if args.apply:
                res = col.update_one(
                    {"_id": doc_id},
                    {"$set": {
                        "dataPoints.$[g].dataPoints.$[e].value": NEW,
                        "dataPoints.$[g].dataPoints.$[e].updatedAt": datetime.now(timezone.utc),
                    }},
                    array_filters=[{"g.dataSchemaId": schema_id}, {"e.key": KEY, "e.value": OLD}],
                )
                entry["modified"] = res.modified_count
                changed += res.modified_count
            log.write(json.dumps(entry) + "\n")
            print(json.dumps(entry))

    remaining = sum(1 for _ in find_targets(col))
    print(f"\nmode={mode} env={args.env} targets={len(targets)} modified={changed} still_old={remaining}")
    print(f"log: {log_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
