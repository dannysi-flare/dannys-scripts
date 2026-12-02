#!/usr/bin/env python3
"""
Enable the PACKAGE service types in the versioned service catalog.

Background:
  `catalog.servicescatalog` is copy-on-write: one document per (serviceTypeId, versionId),
  and every read path takes the MAX versionId per serviceTypeId
  (apps/catalog-ms/src/services/dal/base-service-catalog-dal.service.ts). So "enable a
  service type" means publishing a NEW version whose metadata.status is ACTIVE — not
  mutating the current one, which would rewrite history in place.

Scope (per Danny, 2026-09-14):
  - Service types whose `properties` contains PACKAGE, whose LATEST version is INACTIVE.
  - Excludes 6aa2703ba2f345d3a4f2d397 (serviceCode 03-01-96-XX), which is a test record
    ("[TEST-NOT LIVE DO NOT SELL-not relevant]"). See EXCLUDED_SERVICE_TYPE_IDS.
  - INSTALLMENT service types are deliberately NOT touched: all 20 were already ACTIVE at
    their latest version when this was written, so there is nothing to enable.
  - Service type NAMES are left alone. Seven of these are still prefixed
    "[NOT LIVE DO NOT SELL]" and that text will show wherever the catalog is rendered.
    Danny decided to enable them as-is; renaming is a separate change.

What a run writes:
  For each in-scope service type, one INSERT: a full copy of the latest document with a new
  _id, versionId + 1, metadata.status = ACTIVE, modifierId = MODIFIER_ID, updatedAt = now.
  Nothing is ever updated or deleted. The unique index on (serviceTypeId, versionId) means a
  concurrent publish makes this fail loudly rather than double-publish.

Idempotent: a service type whose latest version is already ACTIVE is skipped.

Default is DRY-RUN. Pass --apply to write.
Revert: --revert <migration_log.jsonl> deletes exactly the documents that run inserted.
Connection: MONGODB_STAGING_URI / MONGODB_PRODUCTION_URI from env, or --uri.
Production requires VPN.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

import pymongo
from bson import ObjectId
from pymongo.errors import PyMongoError

# Danny. Required audit field on ServiceType.
MODIFIER_ID = "665d9085f7ca030008f7e0e5"

PACKAGE_PROPERTY = "PACKAGE"
STATUS_ACTIVE = "ACTIVE"
STATUS_INACTIVE = "INACTIVE"

# "[TEST-NOT LIVE DO NOT SELL-not relevant] Marble Divorce Package with Mediation (with children)"
EXCLUDED_SERVICE_TYPE_IDS = {"6aa2703ba2f345d3a4f2d397"}

# A tripwire, not a business rule: 8 inactive PACKAGE types existed when this was written.
# If a query mistake or a catalog change suddenly matches far more, stop and look.
MAX_EXPECTED = 15


def utcnow():
    return datetime.now(timezone.utc)


def latest_versions(coll):
    """Latest version of every PACKAGE service type, newest version per serviceTypeId."""
    return list(
        coll.aggregate(
            [
                {"$match": {"properties": PACKAGE_PROPERTY}},
                {"$sort": {"serviceTypeId": 1, "versionId": 1}},
                {"$group": {"_id": "$serviceTypeId", "doc": {"$last": "$$ROOT"}}},
                {"$replaceRoot": {"newRoot": "$doc"}},
                {"$sort": {"serviceCode": 1}},
            ]
        )
    )


def build_next_version(doc):
    """Copy of `doc` published as the next version, enabled and attributed."""
    new_doc = dict(doc)
    new_doc["_id"] = ObjectId()
    new_doc["versionId"] = int(doc.get("versionId", 0)) + 1
    new_doc["modifierId"] = MODIFIER_ID
    new_doc["updatedAt"] = utcnow()
    metadata = dict(doc.get("metadata") or {})
    metadata["status"] = STATUS_ACTIVE
    new_doc["metadata"] = metadata
    return new_doc


def do_revert(coll, log_path):
    ids = []
    with open(log_path) as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            entry = json.loads(line)
            if entry.get("action") == "insert_version" and entry.get("new_id"):
                ids.append(ObjectId(entry["new_id"]))
    if not ids:
        print(f"No inserted documents recorded in {log_path}; nothing to revert.")
        return 0
    print(f"Deleting {len(ids)} document(s) inserted by {log_path} ...")
    res = coll.delete_many({"_id": {"$in": ids}})
    print(f"Deleted {res.deleted_count}/{len(ids)}.")
    return 0 if res.deleted_count == len(ids) else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--env", choices=["staging", "production"], default="staging")
    ap.add_argument("--uri", help="Overrides --env")
    ap.add_argument("--catalog-db", default="catalog")
    ap.add_argument("--apply", action="store_true", help="Write. Without it, dry-run.")
    ap.add_argument("--revert", metavar="LOG", help="Delete the documents a prior run inserted.")
    args = ap.parse_args()

    uri = args.uri or os.environ.get(
        "MONGODB_PRODUCTION_URI" if args.env == "production" else "MONGODB_STAGING_URI"
    )
    if not uri:
        print("No connection string. Set MONGODB_{STAGING,PRODUCTION}_URI or pass --uri.", file=sys.stderr)
        return 2

    client = pymongo.MongoClient(uri)
    coll = client[args.catalog_db]["servicescatalog"]

    if args.revert:
        return do_revert(coll, args.revert)

    docs = latest_versions(coll)
    to_enable, skipped = [], []
    for doc in docs:
        stid = str(doc.get("serviceTypeId"))
        status = (doc.get("metadata") or {}).get("status")
        if stid in EXCLUDED_SERVICE_TYPE_IDS:
            skipped.append((doc, "excluded (test record)"))
        elif status == STATUS_ACTIVE:
            skipped.append((doc, "already ACTIVE"))
        elif status != STATUS_INACTIVE:
            skipped.append((doc, f"unexpected status {status!r}"))
        else:
            to_enable.append(doc)

    mode = "APPLY" if args.apply else "DRY-RUN"
    print(f"[{mode}] {args.env} · {args.catalog_db}.servicescatalog · modifierId={MODIFIER_ID}")
    print(f"PACKAGE service types (latest version): {len(docs)}\n")

    for doc, why in skipped:
        print(f"  skip    {str(doc.get('serviceCode') or '-'):<14} {why}")
    if skipped:
        print()
    for doc in to_enable:
        print(
            f"  enable  {str(doc.get('serviceCode') or '-'):<14} "
            f"v{doc.get('versionId')} -> v{int(doc.get('versionId', 0)) + 1}   "
            f"{doc.get('serviceTypeName')}"
        )
    print(f"\n{len(to_enable)} to enable, {len(skipped)} skipped.")

    if not to_enable:
        return 0
    if len(to_enable) > MAX_EXPECTED:
        print(f"\nABORT: {len(to_enable)} exceeds MAX_EXPECTED={MAX_EXPECTED}.", file=sys.stderr)
        return 1
    if not args.apply:
        print("\nDry run. Re-run with --apply to write.")
        return 0

    stamp = utcnow().strftime("%Y%m%dT%H%M%SZ")
    log_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), f"migration_log_{args.env}_{stamp}.jsonl"
    )
    failures = 0
    with open(log_path, "w") as log:
        for doc in to_enable:
            new_doc = build_next_version(doc)
            try:
                coll.insert_one(new_doc)
            except PyMongoError as exc:
                failures += 1
                print(f"  FAILED  {doc.get('serviceCode')}: {exc}", file=sys.stderr)
                log.write(json.dumps({"action": "error", "serviceTypeId": str(doc.get("serviceTypeId")),
                                      "serviceCode": doc.get("serviceCode"), "error": str(exc)}) + "\n")
                continue
            log.write(json.dumps({
                "action": "insert_version",
                "serviceTypeId": str(doc.get("serviceTypeId")),
                "serviceCode": doc.get("serviceCode"),
                "serviceTypeName": doc.get("serviceTypeName"),
                "from_version": doc.get("versionId"),
                "new_version": new_doc["versionId"],
                "new_id": str(new_doc["_id"]),
                "previous_id": str(doc.get("_id")),
                "modifierId": MODIFIER_ID,
                "at": utcnow().isoformat(),
            }) + "\n")
            print(f"  wrote   {str(doc.get('serviceCode') or '-'):<14} v{new_doc['versionId']}  _id={new_doc['_id']}")

    print(f"\nLog: {log_path}")
    print(f"Revert: python3 {os.path.basename(__file__)} --env {args.env} --revert {os.path.basename(log_path)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
