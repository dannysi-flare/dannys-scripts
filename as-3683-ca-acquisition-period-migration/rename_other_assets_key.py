#!/usr/bin/env python3
"""
AS-3683 -- One-off fix: rename californiaOtherAssets -> californiaOtherAsset.

Root cause: migrate_ca_acquisition_period.py's base_key() derives the target
key mechanically ("california" + suffix stripped of joint/sole prefix). For
every other type the CSV mapping keeps the suffix unchanged, but for
OtherAssets Izzy's mapping renames it: jointOtherAssets[]/soleOtherAssets[] ->
californiaOtherAsset[] (singular). base_key() doesn't know that, so it wrote
real converted data (correct acquisitionPeriod values) into a
"californiaOtherAssets" (plural) key that doesn't exist in the schema/form --
orphaned data, invisible to the questionnaire, which only reads the singular
"californiaOtherAsset".

Confirmed via production audit (2026-07-26): 76 users have the wrong-key
"californiaOtherAssets", 0 of them already have the correct
"californiaOtherAsset" populated -- so this is a clean rename, not a merge.

This is a pure key rename on the existing datapoint entry (value, type,
contextId, source, createdAt all preserved) -- not a re-conversion, since the
array items themselves were already correctly migrated.

Default DRY-RUN. Pass --apply to write. Safe to re-run: skips any user where
the correct key is already populated (never overwrites).
"""
import argparse, json, os, sys
from datetime import datetime, timezone

import pymongo

SCHEMA_BY_ENV = {
    "staging": "66dee37286565b000812bb21",
    "production": "66dec1950af2fa0007b0e36a",
}
OLD_KEY = "californiaOtherAssets"
NEW_KEY = "californiaOtherAsset"


def entries_by_key(group, schema_id):
    return {e["key"]: e for e in group.get("dataPoints", []) if e.get("dataSchemaId") == schema_id}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", choices=["staging", "production"], default="staging")
    ap.add_argument("--uri")
    ap.add_argument("--apply", action="store_true", help="actually write (default: dry-run)")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--user", help="restrict to a single userId (testing)")
    ap.add_argument("--out-dir", default=os.path.dirname(os.path.abspath(__file__)))
    args = ap.parse_args()

    schema_id = SCHEMA_BY_ENV[args.env]
    uri = args.uri or os.environ.get(
        "MONGODB_STAGING_URI" if args.env == "staging" else "MONGODB_PRODUCTION_URI")
    if not uri:
        sys.exit("No URI. Set MONGODB_%s_URI or pass --uri" % args.env.upper())
    if "/data-collection" not in uri:
        uri = uri.replace("/marble?", "/data-collection?")
    mode = "APPLY" if args.apply else "DRY-RUN"
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    os.makedirs(args.out_dir, exist_ok=True)
    log_path = os.path.join(args.out_dir, f"rename_other_assets_{args.env}_{stamp}.jsonl")

    cl = pymongo.MongoClient(uri, serverSelectionTimeoutMS=20000)
    col = cl["data-collection"]["datapoints"]

    q = {"dataPoints.dataPoints": {"$elemMatch": {"key": OLD_KEY, "dataSchemaId": schema_id}}}
    if args.user:
        q["userId"] = args.user

    stats = dict(scanned=0, renamed=0, skipped_conflict=0, errors=0)

    logf = open(log_path, "w")
    cursor = col.find(q, no_cursor_timeout=True).batch_size(200)
    try:
        for doc in cursor:
            if args.limit and stats["scanned"] >= args.limit:
                break
            stats["scanned"] += 1
            uid = doc.get("userId")
            groups = [g for g in doc.get("dataPoints", []) if g.get("dataSchemaId") == schema_id]
            if len(groups) != 1:
                continue
            entries = entries_by_key(groups[0], schema_id)
            rec = {"userId": uid, "env": args.env}

            old_entry = entries.get(OLD_KEY)
            new_entry = entries.get(NEW_KEY)
            if old_entry is None:
                continue
            if new_entry is not None and new_entry.get("value") is not None:
                stats["skipped_conflict"] += 1
                rec.update(action="skipped_conflict", existing=new_entry.get("value"))
                logf.write(json.dumps(rec, default=str) + "\n")
                continue

            rec.update(action="renamed", value=old_entry.get("value"))
            if args.apply:
                try:
                    col.update_one(
                        {"_id": doc["_id"]},
                        {"$set": {"dataPoints.$[g].dataPoints.$[e].key": NEW_KEY,
                                  "dataPoints.$[g].dataPoints.$[e].updatedAt": now},
                         },
                        array_filters=[{"g.dataSchemaId": schema_id},
                                       {"e.key": OLD_KEY, "e.dataSchemaId": schema_id}])
                except Exception as ex:
                    stats["errors"] += 1
                    rec.update(action="error", error=str(ex))
                    logf.write(json.dumps(rec, default=str) + "\n")
                    continue
            stats["renamed"] += 1
            logf.write(json.dumps(rec, default=str) + "\n")
    finally:
        cursor.close()
        logf.close()

    print(f"=== AS-3683 rename {OLD_KEY} -> {NEW_KEY} [{mode}] env={args.env} schema={schema_id} ===")
    for k, v in stats.items():
        print(f"  {k}: {v}")
    print(f"\nlog:\n  {log_path}")
    if not args.apply:
        print("\nDRY-RUN only -- no writes. Re-run with --apply to migrate.")


if __name__ == "__main__":
    main()
