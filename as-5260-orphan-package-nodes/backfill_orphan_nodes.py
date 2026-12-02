#!/usr/bin/env python3
"""
AS-5260 - Delete the phases and scopes of deleted package roots.

Before vinny #8829, `DELETE /services/:id` on a package root set `removedAt` on the root only.
Its phases and scopes stayed in the tree with no root. This script sets `removedAt` on every
node whose `rootServiceId` is a deleted PACKAGE_ROOT and that has no `removedAt` yet.

Writes a JSONL log with each node; revert_orphan_nodes.py unsets `removedAt` on the logged nodes.
Default is DRY-RUN. Pass --apply to write.
"""
import argparse
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone

import pymongo


def main():
    """Set removedAt on the nodes of deleted package roots; dry-run unless --apply."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", choices=["staging", "production"], default="staging")
    ap.add_argument("--uri", help="override mongo URI")
    ap.add_argument("--apply", action="store_true", help="actually write (default: dry-run)")
    args = ap.parse_args()

    uri = args.uri or os.environ.get(
        "MONGODB_STAGING_URI" if args.env == "staging" else "MONGODB_PRODUCTION_URI")
    if not uri:
        sys.exit("No URI. Set MONGODB_%s_URI or pass --uri" % args.env.upper())

    col = pymongo.MongoClient(uri)["services"]["services"]
    roots = {doc["_id"]: doc["removedAt"] for doc in col.find(
        {"properties": "PACKAGE_ROOT", "removedAt": {"$ne": None}}, {"removedAt": 1})}
    nodes = list(col.find(
        {"rootServiceId": {"$in": list(roots)}, "_id": {"$nin": list(roots)}, "removedAt": None},
        {"status": 1, "caseId": 1, "rootServiceId": 1}))

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log_path = os.path.join(os.path.dirname(__file__), f"backfill_log_{args.env}_{stamp}.jsonl")
    with open(log_path, "w") as log:
        for doc in nodes:
            removed_at = roots[doc["rootServiceId"]]
            log.write(json.dumps({
                "_id": str(doc["_id"]), "caseId": str(doc.get("caseId")), "rootServiceId": str(doc["rootServiceId"]),
                "status": doc.get("status"), "removedAt": removed_at.isoformat(), "applied": args.apply}) + "\n")
            if args.apply:
                # The root's own delete time, so the node reads as deleted together with its package
                col.update_one({"_id": doc["_id"], "removedAt": None}, {"$set": {"removedAt": removed_at}})

    statuses = Counter(doc.get("status") for doc in nodes)
    print(f"{'APPLIED' if args.apply else 'DRY-RUN'} {args.env}: {len(roots)} deleted roots, "
          f"{len(nodes)} nodes {dict(statuses)} on {len({d.get('caseId') for d in nodes})} cases -> {log_path}")


if __name__ == "__main__":
    main()
