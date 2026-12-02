#!/usr/bin/env python3
"""
AS-3683 — Revert a migration run using its migration_log_*.jsonl.

For each record:
  - action == "created": the migration PUSHED a new unified entry (key=<type>)
    where none existed, so revert removes that entry from the group.
  - action == "filled":  the migration filled a previously EMPTY unified
    entry, so revert sets its value back to [].
Only touches the unified field named in each record; jointXxx[]/soleXxx[] are
never modified by the migration or by this revert.

Default DRY-RUN. Pass --apply to write. Safe to re-run (idempotent).
"""
import argparse, json, os, sys
import pymongo

SCHEMA_BY_ENV = {"staging": "66dee37286565b000812bb21", "production": "66dec1950af2fa0007b0e36a"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", choices=["staging", "production"], default="staging")
    ap.add_argument("--uri")
    ap.add_argument("--log", required=True, help="migration_log_*.jsonl produced by the migration")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    schema_id = SCHEMA_BY_ENV[args.env]
    uri = args.uri or os.environ.get(
        "MONGODB_STAGING_URI" if args.env == "staging" else "MONGODB_PRODUCTION_URI")
    if not uri:
        sys.exit("No URI. Set MONGODB_%s_URI or pass --uri" % args.env.upper())
    if "/data-collection" not in uri:
        uri = uri.replace("/marble?", "/data-collection?")

    recs = [json.loads(l) for l in open(args.log) if l.strip()]
    targets = [r for r in recs if r.get("action") in ("created", "filled")]
    mode = "APPLY" if args.apply else "DRY-RUN"
    print(f"=== REVERT [{mode}] env={args.env} schema={schema_id} ===")
    print(f"log: {args.log}\nrecords to revert: {len(targets)} "
          f"(created={sum(r['action']=='created' for r in targets)}, "
          f"filled={sum(r['action']=='filled' for r in targets)})")

    cl = pymongo.MongoClient(uri, serverSelectionTimeoutMS=20000)
    col = cl["data-collection"]["datapoints"]
    reverted = pulled = emptied = notfound = 0

    for r in targets:
        uid, key = r["userId"], r["type"]
        doc = col.find_one({"userId": uid})
        if not doc:
            notfound += 1; continue
        if not args.apply:
            reverted += 1; continue
        if r["action"] == "created":
            res = col.update_one(
                {"_id": doc["_id"]},
                {"$pull": {"dataPoints.$[g].dataPoints": {"key": key, "dataSchemaId": schema_id}}},
                array_filters=[{"g.dataSchemaId": schema_id}])
            pulled += res.modified_count
        else:  # filled -> restore empty
            res = col.update_one(
                {"_id": doc["_id"]},
                {"$set": {"dataPoints.$[g].dataPoints.$[e].value": []}},
                array_filters=[{"g.dataSchemaId": schema_id}, {"e.key": key, "e.dataSchemaId": schema_id}])
            emptied += res.modified_count
        reverted += 1

    print(f"\nprocessed: {reverted} | created->removed: {pulled} | filled->emptied: {emptied} | not_found: {notfound}")
    if not args.apply:
        print("\nDRY-RUN only — no writes. Re-run with --apply to revert.")


if __name__ == "__main__":
    main()
