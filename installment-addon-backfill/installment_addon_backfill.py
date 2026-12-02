#!/usr/bin/env python3
"""Copy an installment's addonServiceType from the newest catalog version onto every older version.

A bought service reads its installments from the catalog version it was bought on
(services.service.ts: getServiceType(serviceTypeId, serviceTypeVersionId)). An addon set
in Clerk today lands only on the newest version, so cases bought earlier never get it.
This script writes the same addon onto the older versions of the same lineage.

Dry run by default. Pass --apply to write. Every write is logged to a revert file.
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone

from bson import ObjectId
from pymongo import MongoClient


def lineages_with_addon(coll):
    """serviceTypeIds whose newest version carries at least one installment addon."""
    ids = coll.distinct("serviceTypeId", {"installments.addonServiceType": {"$exists": True}})
    return [str(i) for i in ids]


def versions(coll, service_type_id):
    return list(
        coll.find(
            {"serviceTypeId": ObjectId(service_type_id)},
            {"serviceTypeName": 1, "serviceCode": 1, "versionId": 1, "installments": 1, "metadata.status": 1},
        ).sort("versionId", 1)
    )


def plan_for_lineage(coll, service_type_id):
    """Return (newest, [(doc, index, addon)], [skip reasons])."""
    docs = versions(coll, service_type_id)
    if not docs:
        return None, [], [f"{service_type_id}: no versions found"]

    newest = docs[-1]
    source = newest.get("installments") or []
    addons = {i: inst.get("addonServiceType") for i, inst in enumerate(source) if inst.get("addonServiceType")}
    if not addons:
        return newest, [], [f"{service_type_id}: newest version v{newest.get('versionId')} has no installment addon"]

    writes, skips = [], []
    for doc in docs[:-1]:
        target = doc.get("installments") or []
        if len(target) != len(source):
            skips.append(
                f"{service_type_id} v{doc.get('versionId')}: {len(target)} installments, newest has {len(source)}"
            )
            continue
        for index, addon in addons.items():
            current = target[index].get("addonServiceType")
            if current and str(current) == str(addon):
                continue
            if current:
                skips.append(
                    f"{service_type_id} v{doc.get('versionId')} installment {index + 1}: "
                    f"already points at a different addon {current}"
                )
                continue
            writes.append((doc, index, addon))
    return newest, writes, skips


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--service-type-id", action="append", default=[], help="lineage to backfill; repeatable")
    parser.add_argument("--all", action="store_true", help="every lineage whose newest version has an addon")
    parser.add_argument("--apply", action="store_true", help="write; without it the script only reports")
    parser.add_argument("--revert-file", default="revert.json", help="where to log the applied writes")
    args = parser.parse_args()

    uri = os.environ.get("MONGODB_PRODUCTION_URI")
    if not uri:
        sys.exit("Set MONGODB_PRODUCTION_URI (prod Mongo needs the VPN).")

    coll = MongoClient(uri).get_database("catalog").get_collection("servicescatalog")

    targets = args.service_type_id
    if args.all:
        targets = lineages_with_addon(coll)
    if not targets:
        sys.exit("Pass --service-type-id or --all.")

    all_writes, all_skips = [], []
    for service_type_id in targets:
        newest, writes, skips = plan_for_lineage(coll, service_type_id)
        all_skips += skips
        if newest:
            print(
                f"\n{newest.get('serviceCode')} {newest.get('serviceTypeName')} "
                f"({service_type_id}) newest v{newest.get('versionId')}"
            )
        for doc, index, addon in writes:
            print(f"  v{doc.get('versionId')} [{doc.get('metadata', {}).get('status')}] "
                  f"installment {index + 1} -> {addon}")
        all_writes += writes

    print(f"\n{len(all_writes)} version(s) to update, {len(all_skips)} skipped")
    for skip in all_skips:
        print(f"  skip: {skip}")

    if not args.apply:
        print("\nDry run. Pass --apply to write.")
        return

    revert = []
    for doc, index, addon in all_writes:
        coll.update_one({"_id": doc["_id"]}, {"$set": {f"installments.{index}.addonServiceType": ObjectId(addon)}})
        revert.append({"_id": str(doc["_id"]), "field": f"installments.{index}.addonServiceType"})
    with open(args.revert_file, "w") as handle:
        json.dump({"at": datetime.now(timezone.utc).isoformat(), "unset": revert}, handle, indent=2)
    print(f"Updated {len(revert)} version(s). Revert list: {args.revert_file}")


if __name__ == "__main__":
    main()
