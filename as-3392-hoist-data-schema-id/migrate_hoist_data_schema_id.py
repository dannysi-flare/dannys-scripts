#!/usr/bin/env python3
"""
AS-3392 — Backfill DataRequest.dataSchemaId (root) from items[].dataSchemaId.

Part of "Hoist dataSchemaId to DataRequest root": the field used to live only on each
RequestedItem; data-requests-ms now also has (and, going forward, only writes to) a
root-level dataSchemaId. This migration backfills that root field on existing documents
so no document is ever missing it once the code that stops writing item-level
dataSchemaId ships.

Source of truth: items[].dataSchemaId is READ-ONLY here and never modified — this only
ADDS the root-level dataSchemaId. Nothing is deleted.

Rules:
  - Skip docs that already have a root dataSchemaId set (idempotent — safe to re-run).
  - Backfill value = the first non-null dataSchemaId found across items[] (matches the
    "first item wins" logic data-requests-ms itself already used at read-time, e.g.
    mini-questionnaires.service.ts's getDataSchemaId, before this refactor).
  - If NO item has a dataSchemaId, skip and log — do not write a bogus value. Run
    find_multi_schema_data_requests.py first to see this bucket ahead of time.
  - If items disagree on dataSchemaId (shouldn't happen — verify with
    find_multi_schema_data_requests.py first), log it and still use the first item's
    value, matching existing data-requests-ms behavior (it always took items[0]/find()).

Default is DRY-RUN. Pass --apply to write.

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
    seen = []
    for item in doc.get("items", []):
        schema_id = item.get("dataSchemaId")
        if schema_id and schema_id not in seen:
            seen.append(schema_id)
    return seen


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", choices=["staging", "production"], default="staging")
    ap.add_argument("--uri", help="override mongo URI")
    ap.add_argument("--apply", action="store_true", help="actually write (default: dry-run)")
    ap.add_argument("--limit", type=int, default=0, help="process at most N candidate docs (0=all)")
    ap.add_argument("--out-dir", default=os.path.dirname(os.path.abspath(__file__)))
    args = ap.parse_args()

    uri = args.uri or os.environ.get("MONGODB_STAGING_URI" if args.env == "staging" else "MONGODB_PRODUCTION_URI")
    if not uri:
        sys.exit("No URI. Set MONGODB_%s_URI or pass --uri" % args.env.upper())

    mode = "APPLY" if args.apply else "DRY-RUN"
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    os.makedirs(args.out_dir, exist_ok=True)
    log_path = os.path.join(args.out_dir, f"migration_log_{args.env}_{stamp}.jsonl")
    skipped_no_source_path = os.path.join(args.out_dir, f"skipped_no_source_{args.env}_{stamp}.jsonl")
    multi_source_path = os.path.join(args.out_dir, f"multi_source_used_first_{args.env}_{stamp}.jsonl")

    client = pymongo.MongoClient(uri, serverSelectionTimeoutMS=20000)
    col = client[DB_NAME][COLLECTION_NAME]

    # Idempotent: only look at docs that haven't been backfilled yet.
    query = {"dataSchemaId": {"$exists": False}}

    stats = dict(scanned=0, backfilled=0, skipped_no_source=0, multi_source_used_first=0, errors=0)

    logf = open(log_path, "w")
    skip_f = open(skipped_no_source_path, "w")
    multi_f = open(multi_source_path, "w")

    cursor = col.find(query, no_cursor_timeout=True).batch_size(200)
    try:
        for doc in cursor:
            if args.limit and stats["scanned"] >= args.limit:
                break
            stats["scanned"] += 1
            doc_id = doc["_id"]
            rec = {"_id": str(doc_id), "userId": doc.get("userId"), "env": args.env}

            schema_ids = distinct_item_schema_ids(doc)
            if not schema_ids:
                stats["skipped_no_source"] += 1
                rec.update(action="skipped", reason="no_item_has_dataSchemaId")
                logf.write(json.dumps(rec, default=str) + "\n")
                skip_f.write(json.dumps(rec, default=str) + "\n")
                continue

            if len(schema_ids) > 1:
                stats["multi_source_used_first"] += 1
                rec.update(multiSchemaIds=schema_ids)
                multi_f.write(json.dumps(rec, default=str) + "\n")

            data_schema_id = schema_ids[0]
            rec.update(action="backfilled", dataSchemaId=data_schema_id)

            if args.apply:
                try:
                    col.update_one({"_id": doc_id}, {"$set": {"dataSchemaId": data_schema_id}})
                except Exception as ex:
                    stats["errors"] += 1
                    rec.update(action="error", error=str(ex))
                    logf.write(json.dumps(rec, default=str) + "\n")
                    continue

            stats["backfilled"] += 1
            logf.write(json.dumps(rec, default=str) + "\n")
    finally:
        cursor.close()
        logf.close()
        skip_f.close()
        multi_f.close()

    print(f"=== AS-3392 migration [{mode}] env={args.env} db={DB_NAME}.{COLLECTION_NAME} ===")
    for k, v in stats.items():
        print(f"  {k}: {v}")
    print(f"\nlogs:\n  {log_path}\n  {skipped_no_source_path}\n  {multi_source_path}")
    if not args.apply:
        print("\nDRY-RUN only — no writes. Re-run with --apply to migrate.")


if __name__ == "__main__":
    main()
