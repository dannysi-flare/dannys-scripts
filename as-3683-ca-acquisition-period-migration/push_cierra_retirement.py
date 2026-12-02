#!/usr/bin/env python3
"""
AS-3683 — Manual one-off: push Cierra Clark's real CA soleRetirement item
(FERS, $190,720) into her `retirement` array.

Context: her `retirement` field already has a value from the Plaid-based
financial-disclosures integration ({"description": "Education IRA Plan",
"dollarValue": 2038.55}, source FINANCIAL_DISCLOSURES_PROVIDER) — completely
unrelated to her CA divorce case. The general migration's idempotency check
correctly refused to touch an already-populated field, which meant her real
soleRetirement data (source LEGAL_TEAM) never got migrated. This is a manual,
one-off fix for her specifically, not a change to the migration script's
general behavior.

Appends (does not replace) her FERS item into the existing `retirement`
array, so the pre-existing Plaid item is preserved as-is:
  {"grossFMV": 190720, "description": "FERS", "acquisitionPeriod": ["Before marriage"]}
  (dateAcquired 2009-02-16 is before her dateMarried 2015-11-01 -> clean match,
  no fallback needed. dateAcquired dropped, same as the general migration.)

Known residual risk (documented, not resolved by this script): whatever
consumes the Plaid-sourced `retirement` field for its own purpose (some
financial-disclosures reporting, not investigated) will now see this extra
item too. Only the CA-side eachif templates were confirmed safe (an item
with no acquisitionPeriod is filtered out of both FL-160s automatically).

Default DRY-RUN. Pass --apply to write. Safe to re-run: skips if the FERS
description is already present in the array.
"""
import argparse, os, sys
from datetime import datetime, timezone

import pymongo

SCHEMA_ID = "66dec1950af2fa0007b0e36a"  # production CA-ALL-FORMS dataSchemaId
USER_ID = "693ceebb3ef2b8948032621b"

NEW_ITEM = {"grossFMV": 190720, "description": "FERS", "acquisitionPeriod": ["Before marriage"]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--uri")
    ap.add_argument("--apply", action="store_true", help="actually write (default: dry-run)")
    args = ap.parse_args()

    uri = args.uri or os.environ.get("MONGODB_PRODUCTION_URI")
    if not uri:
        sys.exit("No URI. Set MONGODB_PRODUCTION_URI or pass --uri")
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
    entry = next((e for e in group["dataPoints"] if e["key"] == "retirement" and e["dataSchemaId"] == SCHEMA_ID), None)
    if entry is None:
        sys.exit("no 'retirement' entry found -- expected the pre-existing Plaid value to be there")

    existing = entry.get("value") or []
    already_present = any(it.get("description") == NEW_ITEM["description"] for it in existing if isinstance(it, dict))

    mode = "APPLY" if args.apply else "DRY-RUN"
    now = datetime.now(timezone.utc)
    print(f"=== AS-3683 push Cierra's soleRetirement [{mode}] user={USER_ID} ===")
    print(f"  existing retirement[]: {existing}")

    if already_present:
        print(f"  skip -- '{NEW_ITEM['description']}' already present in the array")
        return

    new_value = existing + [NEW_ITEM]
    verb = "push" if args.apply else "would push"
    print(f"  {verb} item: {NEW_ITEM}")
    print(f"  resulting retirement[]: {new_value}")

    if args.apply:
        col.update_one(
            {"_id": doc["_id"]},
            {"$set": {"dataPoints.$[g].dataPoints.$[e].value": new_value,
                      "dataPoints.$[g].dataPoints.$[e].updatedAt": now}},
            array_filters=[{"g.dataSchemaId": SCHEMA_ID}, {"e.key": "retirement", "e.dataSchemaId": SCHEMA_ID}])
        print("\nwritten.")
    else:
        print("\nDRY-RUN only -- no writes. Re-run with --apply to write.")


if __name__ == "__main__":
    main()
