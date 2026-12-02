#!/usr/bin/env python3
"""
AS-3392 — Audit: do any data-requests-ms `datarequests` documents reference more than
one `dataSchemaId` across their items[]?

Read-only. This is the pre-migration check for "Hoist dataSchemaId to DataRequest root":
the whole refactor (and the backfill migration in this same folder) assumes every
DataRequest's items already agree on a single dataSchemaId in practice (data-requests-ms
has enforced this at write-time for a while). This script verifies that assumption against
real data before we trust it, rather than discovering a violation via a bad backfill.

Reports three buckets per document:
  - clean:        exactly one distinct non-null items[].dataSchemaId (expected case)
  - multi_schema: more than one distinct non-null items[].dataSchemaId (the violation we're
                  checking for — should be zero)
  - no_schema:    zero items have a dataSchemaId at all (can't be backfilled from items;
                  the migration script will need to skip these and they need separate review)

Connection: reads MONGODB_STAGING_URI / MONGODB_PRODUCTION_URI from env, or --uri.
Targets the data-requests-ms database (`data-requests`), collection `datarequests`.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

import pymongo

DB_NAME = "data-requests"
COLLECTION_NAME = "datarequests"


def distinct_item_schema_ids(doc):
    return sorted({item.get("dataSchemaId") for item in doc.get("items", []) if item.get("dataSchemaId")})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", choices=["staging", "production"], default="staging")
    ap.add_argument("--uri", help="override mongo URI")
    ap.add_argument("--status", help="restrict to a single DataRequest status (e.g. PENDING)")
    ap.add_argument("--limit", type=int, default=0, help="scan at most N docs (0=all)")
    ap.add_argument("--out-dir", default=os.path.dirname(os.path.abspath(__file__)))
    args = ap.parse_args()

    uri = args.uri or os.environ.get("MONGODB_STAGING_URI" if args.env == "staging" else "MONGODB_PRODUCTION_URI")
    if not uri:
        sys.exit("No URI. Set MONGODB_%s_URI or pass --uri" % args.env.upper())

    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    os.makedirs(args.out_dir, exist_ok=True)
    multi_schema_path = os.path.join(args.out_dir, f"multi_schema_data_requests_{args.env}_{stamp}.jsonl")
    no_schema_path = os.path.join(args.out_dir, f"no_schema_data_requests_{args.env}_{stamp}.jsonl")

    client = pymongo.MongoClient(uri, serverSelectionTimeoutMS=20000)
    col = client[DB_NAME][COLLECTION_NAME]

    stats = dict(scanned=0, clean=0, multi_schema=0, no_schema=0, already_migrated=0)

    multi_f = open(multi_schema_path, "w")
    no_schema_f = open(no_schema_path, "w")

    query = {"status": args.status} if args.status else {}
    cursor = col.find(
        query,
        {"items.dataSchemaId": 1, "dataSchemaId": 1, "userId": 1, "status": 1},
        no_cursor_timeout=True,
    ).batch_size(200)
    try:
        for doc in cursor:
            if args.limit and stats["scanned"] >= args.limit:
                break
            stats["scanned"] += 1

            if doc.get("dataSchemaId"):
                stats["already_migrated"] += 1
                continue

            ids = distinct_item_schema_ids(doc)
            if len(ids) > 1:
                stats["multi_schema"] += 1
                multi_f.write(
                    json.dumps(
                        {"_id": str(doc["_id"]), "userId": doc.get("userId"), "dataSchemaIds": ids},
                        default=str,
                    )
                    + "\n"
                )
            elif len(ids) == 0:
                stats["no_schema"] += 1
                no_schema_f.write(
                    json.dumps(
                        {"_id": str(doc["_id"]), "userId": doc.get("userId"), "status": doc.get("status")},
                        default=str,
                    )
                    + "\n"
                )
            else:
                stats["clean"] += 1
    finally:
        cursor.close()
        multi_f.close()
        no_schema_f.close()

    status_label = f" status={args.status}" if args.status else ""
    print(f"=== AS-3392 audit env={args.env} db={DB_NAME}.{COLLECTION_NAME}{status_label} ===")
    for k, v in stats.items():
        print(f"  {k}: {v}")
    print(f"\nlogs:\n  {multi_schema_path}\n  {no_schema_path}")

    if stats["multi_schema"] > 0:
        print(
            f"\n*** FOUND {stats['multi_schema']} data request(s) referencing more than one dataSchemaId. ***"
            f"\n*** Review {multi_schema_path} before running the migration. ***"
        )
    else:
        print("\nNo multi-schema data requests found — the single-schema-per-request assumption holds.")

    if stats["no_schema"] > 0:
        print(
            f"\n{stats['no_schema']} data request(s) have no dataSchemaId on any item — "
            f"the migration script cannot backfill these from items and will skip them. "
            f"See {no_schema_path}."
        )


if __name__ == "__main__":
    main()
