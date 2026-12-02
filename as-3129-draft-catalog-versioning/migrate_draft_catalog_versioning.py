#!/usr/bin/env python3
"""
AS-3129 — Introduce lineage versioning to the drafts catalog (`catalog.draftscatalog`).

Brings existing draft documents onto the same lineage-versioning model as
service-types, so draft templates get version history + easy rollback.

Three steps (idempotent — safe to re-run):
  1. BACKFILL `draftTypeId = _id` and `versionId = 1` on every document that
     lacks `draftTypeId`. Keeping the lineage id equal to the existing `_id`
     means every draft id already stored elsewhere (notably documents-ms
     `sourceParam`) keeps resolving once reads collapse to `draftTypeId`.
  2. DROP every unique index incompatible with copy-on-write — i.e. any unique
     index except `_id_` and the target composite `{draftTypeId, versionId}`.
     Versions of a lineage share every other field (legacy `key_1` AND `name_1`),
     so a single-field unique constraint makes the first PATCH (which inserts v2
     with the same key+name) fail with E11000. Cross-lineage key uniqueness now
     lives in the app (DraftCatalogDal.assertKeyAvailable).
  3. ENSURE the target indexes exist with the correct uniqueness: unique composite
     `{draftTypeId, versionId}`, plus non-unique `{draftTypeId}`, `{versionId}`,
     `{key}`. An index on the same keys but wrong `unique` flag is rebuilt.

DEPLOY ORDER (must be respected):
  1. Run this migration FIRST, while the old (pre-versioning) catalog-ms is live.
  2. THEN deploy the versioning-aware catalog-ms (PR #6700).
  3. THEN deploy downstream consumers (clerk gateway, documents-ms, etc.).
  Running step 2 before step 1 makes latest-per-lineage reads (which match on
  `draftTypeId`) return nothing for legacy docs.

Default is DRY-RUN. Pass --apply to write.

Usage:
  # Dry-run on staging (default)
  python migrate_draft_catalog_versioning.py --env staging

  # Apply on staging
  python migrate_draft_catalog_versioning.py --env staging --apply

  # Test a single draft by _id (backfill only; index steps are skipped)
  python migrate_draft_catalog_versioning.py --env staging --id 665f... --apply

  # Production (after staging is verified)
  python migrate_draft_catalog_versioning.py --env production --apply

Connection: reads MONGODB_STAGING_URI / MONGODB_PRODUCTION_URI from env, or --uri.
The `catalog` database + `draftscatalog` collection are selected explicitly,
regardless of the database in the URI path.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

import pymongo
from bson import ObjectId

DB_NAME = "catalog"
COLLECTION = "draftscatalog"

# The ONLY unique index compatible with copy-on-write is the composite lineage key.
# Versions share every other field, so any other unique index (legacy `key_1`,
# `name_1`, …) must be dropped or the first PATCH (insert v2 with same key+name)
# fails with E11000.
TARGET_COMPOSITE_KEYS = [("draftTypeId", 1), ("versionId", 1)]

# Target indexes: (keys, kwargs). The composite is the only unique one.
TARGET_INDEXES = [
    (TARGET_COMPOSITE_KEYS, {"unique": True}),
    ([("draftTypeId", 1)], {}),
    ([("versionId", 1)], {}),
    ([("key", 1)], {}),
]


def index_signature(keys):
    """Mongo's default index name, e.g. [("draftTypeId",1),("versionId",1)] -> 'draftTypeId_1_versionId_1'."""
    return "_".join(f"{f}_{d}" for f, d in keys)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", choices=["staging", "production"], default="staging")
    ap.add_argument("--uri", help="override mongo URI")
    ap.add_argument("--apply", action="store_true", help="actually write (default: dry-run)")
    ap.add_argument("--id", dest="doc_id",
                    help="restrict backfill to a single draft _id (testing). Index steps are skipped.")
    ap.add_argument("--limit", type=int, default=0, help="backfill at most N docs (0=all)")
    ap.add_argument("--out-dir", default=os.path.dirname(os.path.abspath(__file__)))
    args = ap.parse_args()

    uri = args.uri or os.environ.get(
        "MONGODB_STAGING_URI" if args.env == "staging" else "MONGODB_PRODUCTION_URI")
    if not uri:
        sys.exit("No URI. Set MONGODB_%s_URI or pass --uri" % args.env.upper())

    mode = "APPLY" if args.apply else "DRY-RUN"
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    os.makedirs(args.out_dir, exist_ok=True)
    log_path = os.path.join(args.out_dir, f"migration_log_{args.env}_{stamp}.jsonl")

    cl = pymongo.MongoClient(uri, serverSelectionTimeoutMS=20000)
    col = cl[DB_NAME][COLLECTION]

    stats = dict(scanned=0, backfilled=0, already_versioned=0, errors=0,
                 index_dropped=0, indexes_created=0)
    logf = open(log_path, "w")

    print(f"=== AS-3129 draft-catalog-versioning [{mode}] env={args.env} db={DB_NAME}.{COLLECTION} ===")

    # ---- Step 1: backfill draftTypeId / versionId ----
    q = {"draftTypeId": {"$exists": False}}
    if args.doc_id:
        try:
            q = {"_id": ObjectId(args.doc_id), "draftTypeId": {"$exists": False}}
        except Exception:
            sys.exit(f"--id {args.doc_id!r} is not a valid ObjectId")

    total_docs = col.count_documents({})
    need_backfill = col.count_documents(q)
    already = total_docs - col.count_documents({"draftTypeId": {"$exists": False}})
    stats["already_versioned"] = already
    print(f"\n[1/3] Backfill: {total_docs} total doc(s), {need_backfill} need draftTypeId/versionId, "
          f"{already} already versioned")

    cursor = col.find(q, no_cursor_timeout=True).batch_size(200)
    try:
        for doc in cursor:
            if args.limit and stats["scanned"] >= args.limit:
                break
            stats["scanned"] += 1
            _id = doc["_id"]
            version_id = doc.get("versionId", 1)  # keep an existing versionId if somehow present
            rec = {"_id": str(_id), "key": doc.get("key"), "name": doc.get("name"),
                   "set": {"draftTypeId": str(_id), "versionId": version_id}, "env": args.env}
            if args.apply:
                try:
                    col.update_one({"_id": _id},
                                   {"$set": {"draftTypeId": _id, "versionId": version_id}})
                    rec["action"] = "backfilled"
                except Exception as ex:
                    stats["errors"] += 1
                    rec["action"] = "error"; rec["error"] = str(ex)
                    logf.write(json.dumps(rec, default=str) + "\n"); continue
            else:
                rec["action"] = "would_backfill"
            stats["backfilled"] += 1
            logf.write(json.dumps(rec, default=str) + "\n")
    finally:
        cursor.close()

    # ---- Steps 2 & 3: index changes (collection-global; skipped when targeting a single --id) ----
    if args.doc_id:
        print("\n[2-3/3] Index changes SKIPPED (--id targets a single doc; indexes are collection-global).")
    else:
        existing = {ix["name"]: ix for ix in col.list_indexes()}

        def keys_of(ix):
            return [(f, d) for f, d in ix.get("key", {}).items()]

        # Step 2: drop every unique index incompatible with copy-on-write — i.e.
        # any unique index except _id_ and the target composite. Versions share
        # key/name/etc, so a stale unique `key_1`/`name_1` rejects the v2 insert.
        print("\n[2/3] Drop copy-on-write-incompatible unique indexes:")
        dropped_any = False
        for name, ix in list(existing.items()):
            if name == "_id_":
                continue
            if ix.get("unique") and keys_of(ix) != TARGET_COMPOSITE_KEYS:
                dropped_any = True
                if args.apply:
                    col.drop_index(name)
                    print(f"    - dropped unique index {name}")
                else:
                    print(f"    - would drop unique index {name}")
                stats["index_dropped"] += 1
                existing.pop(name, None)
                logf.write(json.dumps({"action": "drop_index" if args.apply else "would_drop_index",
                                       "index": name, "reason": "unique-incompatible-with-copy-on-write"},
                                      default=str) + "\n")
        if not dropped_any:
            print("    - none (no incompatible unique indexes present)")

        # Step 3: ensure target indexes exist with the CORRECT uniqueness. If an
        # index on the same keys exists but has the wrong `unique` flag (e.g. a
        # non-unique composite left by an earlier migration), drop and recreate it.
        print("[3/3] Ensure target indexes:")
        for keys, kwargs in TARGET_INDEXES:
            sig = index_signature(keys)
            want_unique = bool(kwargs.get("unique"))
            unique_label = " unique" if want_unique else ""
            match = next((ix for ix in existing.values() if keys_of(ix) == keys), None)
            if match and bool(match.get("unique")) == want_unique:
                print(f"    - {sig}{unique_label}: already exists")
                continue
            if match:  # same keys, wrong uniqueness -> rebuild
                if args.apply:
                    col.drop_index(match["name"])
                    print(f"    - {sig}: dropped (wrong uniqueness, rebuilding)")
                else:
                    print(f"    - {sig}: would drop (wrong uniqueness, rebuilding)")
                stats["index_dropped"] += 1
                existing.pop(match["name"], None)
                logf.write(json.dumps({"action": "drop_index" if args.apply else "would_drop_index",
                                       "index": match["name"], "reason": "wrong-uniqueness"},
                                      default=str) + "\n")
            if args.apply:
                col.create_index(keys, **kwargs)
                print(f"    - {sig}{unique_label}: created")
            else:
                print(f"    - {sig}{unique_label}: would create")
            stats["indexes_created"] += 1
            logf.write(json.dumps({"action": "create_index" if args.apply else "would_create_index",
                                   "index": sig, "unique": want_unique}, default=str) + "\n")

    logf.close()
    print("\n=== summary ===")
    for k, v in stats.items():
        print(f"  {k}: {v}")
    print(f"\nlog: {log_path}")
    if not args.apply:
        print("\nDRY-RUN only — no writes. Re-run with --apply to migrate.")


if __name__ == "__main__":
    main()
