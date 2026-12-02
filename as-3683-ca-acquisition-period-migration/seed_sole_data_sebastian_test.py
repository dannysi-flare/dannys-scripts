#!/usr/bin/env python3
"""
AS-3683 — Add sole-side asset data to an existing staging test user so the
migration has a non-self-seeded candidate exercising the full BM/AS
date-inference path (not just the DM-only path).

Target user: 69afd947267c4727e8d4c30a (sebastian.test.cwu4@themis-tech.io,
"Sebastian test") — an existing staging test account that already has joint
data across 8 asset types (including the two known-broken ones,
jointProfitSharing/jointAccountsReceivable, useful for confirming the
migration correctly skips those). dateMarried=2000-01-01,
dateSeparated=2000-02-01 (already on the account, untouched here).

Adds sole items for the 3 types that already have joint counterparts on this
user (RealEstate, Savings, Vehicles), flips the matching soleXxxQuestion
booleans from false to true (they exist but are currently false — a real
client wouldn't have sole items with the gate still false), and — like the
first seed script — deliberately includes one item with a missing date to
keep the attorney-review fallback path covered too:

  soleRealEstate[0]  dateAcquired 1998-05-15 (before marriage)   -> BM
  soleRealEstate[1]  dateAcquired 2015-09-01 (after separation)  -> AS
  soleSavings[0]     dateAcquired 1997-11-20 (before marriage)   -> BM
  soleSavings[1]     dateAcquired MISSING                        -> flagged
  soleVehicles[0]    dateAcquired 2016-03-10 (after separation)  -> AS

Only adds keys that don't already exist / flips only the 3 named booleans
(and only if currently false); safe to re-run. Default DRY-RUN, --apply to
write. Staging only — hardcoded, no --env flag.
"""
import argparse, os, sys
from datetime import datetime, timezone

import pymongo

SCHEMA_ID = "66dee37286565b000812bb21"  # staging CA-ALL-FORMS dataSchemaId
USER_ID = "69afd947267c4727e8d4c30a"

NEW_ARRAY_FIELDS = {
    "soleRealEstate": [
        {"description": "212 Birch Ln (pre-marriage)", "dateAcquired": "1998-05-15", "grossFMV": 4, "debt": 1},
        {"description": "88 Cedar Ct (post-separation)", "dateAcquired": "2015-09-01", "grossFMV": 6, "debt": 2},
    ],
    "soleSavings": [
        {"description": "Sole Savings ...3310 (pre-marriage)", "dateAcquired": "1997-11-20", "grossFMV": 3, "debt": 0},
        {"description": "Sole Savings ...7741 (no date on record)", "grossFMV": 1, "debt": 0},
    ],
    "soleVehicles": [
        {"description": "2016 sedan (post-separation)", "dateAcquired": "2016-03-10", "grossFMV": 2, "debt": 1},
    ],
}
FLIP_TRUE_BOOLEANS = ["soleRealEstateQuestion", "soleSavingsQuestion", "soleVehiclesQuestion"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--uri")
    ap.add_argument("--apply", action="store_true", help="actually write (default: dry-run)")
    args = ap.parse_args()

    uri = args.uri or os.environ.get("MONGODB_STAGING_URI")
    if not uri:
        sys.exit("No URI. Set MONGODB_STAGING_URI or pass --uri")
    if "/data-collection" not in uri:
        uri = uri.replace("/marble?", "/data-collection?")

    cl = pymongo.MongoClient(uri, serverSelectionTimeoutMS=20000)
    col = cl["data-collection"]["datapoints"]

    doc = col.find_one({"userId": USER_ID})
    if not doc:
        sys.exit(f"no datapoints doc found for userId={USER_ID}")
    group = next((g for g in doc["dataPoints"] if g["dataSchemaId"] == SCHEMA_ID), None)
    if group is None:
        sys.exit(f"no CA schema group ({SCHEMA_ID}) on this user")
    entries_by_key = {e["key"]: e for e in group["dataPoints"] if e["dataSchemaId"] == SCHEMA_ID}
    sample = next(iter(entries_by_key.values()))

    mode = "APPLY" if args.apply else "DRY-RUN"
    now = datetime.now(timezone.utc)
    print(f"=== AS-3683 seed sole data [{mode}] user={USER_ID} ===")

    to_push = []
    for key, items in NEW_ARRAY_FIELDS.items():
        if key in entries_by_key:
            print(f"  skip  {key:<16} already exists — left untouched")
            continue
        to_push.append({
            "key": key, "value": items, "type": "array",
            "contextType": sample.get("contextType"), "contextId": sample.get("contextId"),
            "dataSchemaId": SCHEMA_ID, "source": sample.get("source", {"type": "SYSTEM"}),
            "createdAt": now, "updatedAt": now,
        })
        verb = "push" if args.apply else "would push"
        print(f"  {verb:<10} {key:<16} {len(items)} item(s)")

    to_flip = []
    for key in FLIP_TRUE_BOOLEANS:
        entry = entries_by_key.get(key)
        if entry is None:
            print(f"  skip  {key:<24} not found on this user")
            continue
        if entry.get("value") is True:
            print(f"  skip  {key:<24} already true")
            continue
        to_flip.append(key)
        verb = "flip->true" if args.apply else "would flip->true"
        print(f"  {verb:<16} {key}")

    if not to_push and not to_flip:
        print("\nnothing to seed — all target keys already present/true.")
        return

    if args.apply:
        if to_push:
            col.update_one(
                {"_id": doc["_id"]},
                {"$push": {"dataPoints.$[g].dataPoints": {"$each": to_push}}},
                array_filters=[{"g.dataSchemaId": SCHEMA_ID}])
        for key in to_flip:
            col.update_one(
                {"_id": doc["_id"]},
                {"$set": {"dataPoints.$[g].dataPoints.$[e].value": True,
                          "dataPoints.$[g].dataPoints.$[e].updatedAt": now}},
                array_filters=[{"g.dataSchemaId": SCHEMA_ID}, {"e.key": key, "e.dataSchemaId": SCHEMA_ID}])
        print(f"\nseeded {len(to_push)} array field(s), flipped {len(to_flip)} boolean(s) on user {USER_ID}.")
    else:
        print(f"\nDRY-RUN only — {len(to_push)} array field(s) + {len(to_flip)} boolean(s) would change. "
              f"Re-run with --apply to write.")


if __name__ == "__main__":
    main()
