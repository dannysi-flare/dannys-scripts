#!/usr/bin/env python3
"""
Revert fix_milestones.py by restoring the prior state captured in its fix_log_*.json.

Restores the whole `serviceMilestonesList` on the catalog version and the whole `progress`
subdocument on the service, exactly as they were read before the run. Wholesale restore rather
than un-setting individual fields, so a partially applied run reverts cleanly too.

Default is DRY-RUN. Pass --apply to write.
"""
import argparse
import glob
import json
import os
import sys
from datetime import datetime

import pymongo
from bson import ObjectId


def revive(value):
    """Re-hydrate the str-dumped log back into ObjectIds and datetimes where the schema needs it."""
    if isinstance(value, dict):
        return {k: revive(v) for k, v in value.items()}
    if isinstance(value, list):
        return [revive(v) for v in value]
    if isinstance(value, str):
        if len(value) == 24:
            try:
                return ObjectId(value)
            except Exception:
                pass
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            pass
    return value


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--log", help="fix_log_*.json to revert (default: most recent in this directory)")
    ap.add_argument("--apply", action="store_true", help="write (default is dry-run)")
    ap.add_argument("--uri", default=os.environ.get("MONGODB_PRODUCTION_URI"))
    args = ap.parse_args()
    if not args.uri:
        sys.exit("No URI. Set MONGODB_PRODUCTION_URI or pass --uri.")

    log_path = args.log or max(glob.glob(os.path.join(here, "fix_log_*.json")), default=None)
    if not log_path:
        sys.exit("No fix_log_*.json found - nothing to revert.")
    with open(log_path) as fh:
        log = json.load(fh)
    print(f"reverting from {os.path.basename(log_path)} (run at {log['ranAt']})")

    # Two log shapes: the original single-target one, and the multi-target one.
    catalog_targets = log.get("catalogTargets") or [
        {"catalogDocId": log["catalogDocId"], "priorServiceMilestonesList": log["priorServiceMilestonesList"]}
    ]
    service_targets = log.get("serviceTargets") or [
        {"serviceId": log["serviceId"], "priorProgress": log["priorProgress"]}
    ]

    for t in catalog_targets:
        t["_list"] = revive(t["priorServiceMilestonesList"])
        # ObjectId coercion is the only thing that can silently corrupt a restore, so prove it first.
        for item in t["_list"]:
            assert isinstance(item["serviceMilestoneId"], ObjectId), item["serviceMilestoneId"]
        print(f"  catalog {t['catalogDocId']}: restore {len(t['_list'])} milestones")
    for t in service_targets:
        t["_progress"] = revive(t["priorProgress"])
        n = len(t["_progress"].get("milestones") or {})
        shape = f"{n} entries" if t["_progress"] else "NO progress subdocument (will be unset)"
        print(f"  service {t['serviceId']}: restore {shape}")

    if not args.apply:
        print("\nDRY RUN - nothing written. Re-run with --apply.")
        return

    client = pymongo.MongoClient(args.uri)
    for t in catalog_targets:
        r = client["catalog"]["servicescatalog"].update_one(
            {"_id": ObjectId(t["catalogDocId"])}, {"$set": {"serviceMilestonesList": t["_list"]}}
        )
        print(f"catalog {t['catalogDocId']} matched={r.matched_count} modified={r.modified_count}")
    for t in service_targets:
        # A service that had no progress at all must end up with none again, not an empty subdoc.
        update = {"$set": {"progress": t["_progress"]}} if t["_progress"] else {"$unset": {"progress": ""}}
        r = client["services"]["services"].update_one({"_id": ObjectId(t["serviceId"])}, update)
        print(f"service {t['serviceId']} matched={r.matched_count} modified={r.modified_count}")


if __name__ == "__main__":
    main()
