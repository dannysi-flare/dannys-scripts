#!/usr/bin/env python3
"""
AS-4690 - Backfill the role property (SERVICE / PHASE / SCOPE) onto existing package tree nodes.

vinny PR #8068 makes the role predicates read the node's `properties`; new sales write the role
by position. Nodes sold before that carry no role property (and older ones only `packageRole`).

Rules, per node with `rootServiceId`:
  - no parentServiceId                                -> SERVICE
  - PHASE in properties, or packageRole PHASE/INSTALLMENT -> PHASE
  - any other child                                   -> SCOPE
Any other role property already on the node is replaced. Plain services are not touched.

Writes a JSONL log with each node's `before` properties; revert_node_roles.py restores them.
Default is DRY-RUN. Pass --apply to write.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

import pymongo

ROLES = {"SERVICE", "PHASE", "SCOPE"}
LEGACY_PHASE_ROLES = {"PHASE", "INSTALLMENT"}


def role_of(doc):
    """The role a tree node gets from where it sits."""
    if not doc.get("parentServiceId"):
        return "SERVICE"
    if "PHASE" in (doc.get("properties") or []) or doc.get("packageRole") in LEGACY_PHASE_ROLES:
        return "PHASE"
    return "SCOPE"


def main():
    """Backfill role properties on tree nodes; dry-run unless --apply."""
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
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log_path = os.path.join(os.path.dirname(__file__), f"backfill_log_{args.env}_{stamp}.jsonl")
    counts = {"updated": 0, "skipped": 0}

    with open(log_path, "w") as log:
        for doc in col.find({"rootServiceId": {"$exists": True}}, {"properties": 1, "parentServiceId": 1, "packageRole": 1}):
            before = doc.get("properties")
            role = role_of(doc)
            after = [p for p in (before or []) if p not in ROLES] + [role]
            if before == after:
                counts["skipped"] += 1
                continue
            counts["updated"] += 1
            log.write(json.dumps({"_id": str(doc["_id"]), "before": before, "after": after, "applied": args.apply}) + "\n")
            if args.apply:
                col.update_one({"_id": doc["_id"]}, {"$set": {"properties": after}})

    print(f"{'APPLIED' if args.apply else 'DRY-RUN'} {args.env}: {counts} -> {log_path}")


if __name__ == "__main__":
    main()
