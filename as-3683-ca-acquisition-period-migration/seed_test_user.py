#!/usr/bin/env python3
"""
AS-3683 — Seed one staging test user with joint/sole asset data + marriage
dates so migrate_ca_acquisition_period.py has something real to run against.

Target user: 691d8d7e587b974ecb15d5bd ("CA DD DUDI1",
dudi+dd-customer-test-1@helloflare.com) — an existing synthetic/script-generated
CA test account (created for AS-3316 testing) that already has
jointRealEstateQuestion / soleRealEstateQuestion / jointSavingsQuestion /
soleSavingsQuestion all = true, but no actual array items or marriage dates.
Chosen over a real customer so no live client data is ever touched.

Seeds, under the CA dataSchemaId group, only keys that don't already exist:
  dateMarried, dateSeparated, jointRealEstate, soleRealEstate,
  jointSavings, soleSavings

Coverage by design:
  jointRealEstate[0]  -> should migrate to "During marriage" (joint items always do)
  soleRealEstate[0]   -> dateAcquired before dateMarried -> should migrate to "Before marriage"
  soleRealEstate[1]   -> dateAcquired after dateSeparated -> should migrate to "After separation"
  jointSavings[0]     -> should migrate to "During marriage"
  soleSavings[0]      -> before dateMarried -> should migrate to "Before marriage"
  soleSavings[1]      -> dateAcquired MISSING -> should migrate flagged,
                         period = [] (needs_attorney_review)

STAGING ONLY — hardcoded, no --env flag, so this can never accidentally touch
production. Default DRY-RUN. Pass --apply to write. Safe to re-run: any key
that already exists on the user is left untouched and reported as skipped.
"""
import argparse, os, sys
from datetime import datetime, timezone

import pymongo

SCHEMA_ID = "66dee37286565b000812bb21"  # staging CA-ALL-FORMS dataSchemaId
DEFAULT_USER = "691d8d7e587b974ecb15d5bd"

DATE_MARRIED = "2015-06-20"
DATE_SEPARATED = "2023-01-10"

SEED_FIELDS = {
    "dateMarried": {"type": "string", "value": DATE_MARRIED},
    "dateSeparated": {"type": "string", "value": DATE_SEPARATED},
    "jointRealEstate": {"type": "array", "value": [
        {"description": "123 Main St, Sacramento CA", "dateAcquired": "2018-04-15",
         "grossFMV": 500000, "debt": 210000},
    ]},
    "soleRealEstate": {"type": "array", "value": [
        {"description": "456 Oak Ave, Davis CA", "dateAcquired": "2010-01-01",       # Before marriage
         "grossFMV": 300000, "debt": 0},
        {"description": "789 Pine Rd, Woodland CA", "dateAcquired": "2023-08-01",    # After separation
         "grossFMV": 275000, "debt": 150000},
    ]},
    "jointSavings": {"type": "array", "value": [
        {"description": "Chase Savings ...4521", "dateAcquired": "2019-09-01",
         "grossFMV": 20000, "debt": 0},
    ]},
    "soleSavings": {"type": "array", "value": [
        {"description": "Wells Fargo Savings ...1187", "dateAcquired": "2012-03-10",  # Before marriage
         "grossFMV": 8000, "debt": 0},
        {"description": "Local Credit Union ...9042",                                # missing date -> flagged
         "grossFMV": 3000, "debt": 0},
    ]},
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", default=DEFAULT_USER)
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

    doc = col.find_one({"userId": args.user})
    if not doc:
        sys.exit(f"no datapoints doc found for userId={args.user}")
    group = next((g for g in doc["dataPoints"] if g["dataSchemaId"] == SCHEMA_ID), None)
    if group is None:
        sys.exit(f"no CA schema group ({SCHEMA_ID}) on this user")
    existing_keys = {e["key"] for e in group["dataPoints"] if e["dataSchemaId"] == SCHEMA_ID}
    # borrow contextType/contextId/source envelope from a real sibling entry
    sample = next(e for e in group["dataPoints"] if e["dataSchemaId"] == SCHEMA_ID)

    mode = "APPLY" if args.apply else "DRY-RUN"
    now = datetime.now(timezone.utc)
    print(f"=== AS-3683 seed test user [{mode}] user={args.user} ===")

    to_push = []
    for key, spec in SEED_FIELDS.items():
        if key in existing_keys:
            print(f"  skip  {key:<16} already exists — left untouched")
            continue
        entry = {
            "key": key, "value": spec["value"], "type": spec["type"],
            "contextType": sample.get("contextType"), "contextId": sample.get("contextId"),
            "dataSchemaId": SCHEMA_ID, "source": sample.get("source", {"type": "SYSTEM"}),
            "createdAt": now, "updatedAt": now,
        }
        to_push.append(entry)
        desc = spec["value"] if spec["type"] == "string" else f"{len(spec['value'])} item(s)"
        verb = "push" if args.apply else "would push"
        print(f"  {verb:<10} {key:<16} {desc}")

    if not to_push:
        print("\nnothing to seed — all target keys already present.")
        return

    if args.apply:
        col.update_one(
            {"_id": doc["_id"]},
            {"$push": {"dataPoints.$[g].dataPoints": {"$each": to_push}}},
            array_filters=[{"g.dataSchemaId": SCHEMA_ID}])
        print(f"\nseeded {len(to_push)} field(s) on user {args.user}.")
    else:
        print(f"\nDRY-RUN only — {len(to_push)} field(s) would be seeded. Re-run with --apply to write.")


if __name__ == "__main__":
    main()
