#!/usr/bin/env python3
"""
Rename the package root role property SERVICE -> PACKAGE_ROOT (vinny package-model D51).

Touches, wherever `properties` contains "SERVICE":
  - catalog.servicescatalog  (every version of the authored package types)
  - services.services        (sold PACKAGE_ROOT nodes)
"SERVICE" is replaced in place; every other property and the order are kept.

Writes backfill_log_<env>_<stamp>.jsonl with each doc's `before`; revert_role.py replays it.
Default is DRY-RUN. Pass --apply to write.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

import pymongo

OLD, NEW = "SERVICE", "PACKAGE_ROOT"
COLLECTIONS = [("catalog", "servicescatalog"), ("services", "services")]


def renamed(properties):
    """Properties with OLD swapped for NEW, without duplicating NEW."""
    out = []
    for p in properties:
        p = NEW if p == OLD else p
        if p not in out:
            out.append(p)
    return out


def main():
    """Rename the role on catalog types and sold nodes; dry-run unless --apply."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", choices=["staging", "production"], default="staging")
    ap.add_argument("--uri", help="override mongo URI (e.g. a colored sandbox DB)")
    ap.add_argument("--apply", action="store_true", help="actually write (default: dry-run)")
    args = ap.parse_args()

    uri = args.uri or os.environ.get(
        "MONGODB_STAGING_URI" if args.env == "staging" else "MONGODB_PRODUCTION_URI")
    if not uri:
        sys.exit("No URI. Set MONGODB_%s_URI or pass --uri" % args.env.upper())

    client = pymongo.MongoClient(uri)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log_path = os.path.join(os.path.dirname(__file__), f"backfill_log_{args.env}_{stamp}.jsonl")

    with open(log_path, "w") as log:
        for db, name in COLLECTIONS:
            col = client[db][name]
            n = 0
            for doc in col.find({"properties": OLD}, {"properties": 1}):
                before = doc["properties"]
                after = renamed(before)
                if args.apply:
                    col.update_one({"_id": doc["_id"], "properties": OLD}, {"$set": {"properties": after}})
                log.write(json.dumps({"db": db, "collection": name, "_id": str(doc["_id"]),
                                      "before": before, "after": after, "applied": args.apply}) + "\n")
                n += 1
            left = col.count_documents({"properties": OLD})
            print(f"{'APPLIED' if args.apply else 'DRY-RUN'} {db}.{name}: {n} docs, {left} still carry {OLD}")
    print(f"log: {log_path}")


if __name__ == "__main__":
    assert renamed(["SERVICE", "EXPRESS"]) == ["PACKAGE_ROOT", "EXPRESS"]
    assert renamed(["PACKAGE_ROOT", "SERVICE"]) == ["PACKAGE_ROOT"]
    main()
