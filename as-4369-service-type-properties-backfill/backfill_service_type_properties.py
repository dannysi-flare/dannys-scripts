#!/usr/bin/env python3
"""
AS-4369 - Backfill `properties: ["EXPRESS"]` onto catalog service types with `isExpress: true`.

Follow-up to vinny PR #7473, which added the `properties` array and made catalog-ms reconcile
EXPRESS against `isExpress` on every persisted version. That dual-write only touches documents
that get written, so existing docs stay bare until they next take a version bump. This closes
the gap so reads can move onto `properties`.

RUN ONLY AFTER #7473 IS MERGED AND DEPLOYED. Running it earlier lets new writes land without
the reconciliation and the data drifts again.

Collection: catalog.servicescatalog - one document per serviceTypeId + versionId.

Rules:
  - isExpress: true, EXPRESS missing  -> add EXPRESS, keep any other properties (the fix)
  - isExpress: true, EXPRESS present  -> skip, already reconciled (idempotent re-runs)
  - isExpress not true, EXPRESS set   -> ANOMALY. Reported, not touched, unless
                                         --repair-stale-express is passed.
  - properties present but not a list -> ANOMALY. Never touched.
  - isExpress not true, no properties -> left alone. Mongoose applies the schema default []
                                         on hydration, so reads already return []. Pass
                                         --init-empty to write it anyway.

By default every version of a service type is backfilled, not just the latest. Reads mostly
resolve the latest via the version-sort aggregation, but getServiceByVersionId serves pinned
versions (services carry a serviceTypeVersionId), so --latest-only would leave those reading [].

`updatedAt` is deliberately NOT bumped - this is a derived-field backfill, not a catalog edit,
and touching it would make every service type look freshly modified in clerk.

Default is DRY-RUN. Pass --apply to write.

Connection: reads MONGODB_STAGING_URI / MONGODB_PRODUCTION_URI from env, or --uri.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

import pymongo
from bson import ObjectId

EXPRESS = "EXPRESS"
DB = "catalog"
COLLECTION = "servicescatalog"


def doc_key(doc):
    """Identity of one versioned service-type document, for logs."""
    return {
        "_id": doc.get("_id"),
        "serviceTypeId": doc.get("serviceTypeId"),
        "versionId": doc.get("versionId"),
        "serviceCode": doc.get("serviceCode"),
        "serviceTypeName": doc.get("serviceTypeName"),
    }


def latest_version_ids(col):
    """_ids of the highest-versionId document per serviceTypeId."""
    pipeline = [
        {"$sort": {"versionId": pymongo.ASCENDING}},
        {"$group": {"_id": "$serviceTypeId", "docId": {"$last": "$_id"}}},
    ]
    return [row["docId"] for row in col.aggregate(pipeline)]


def classify(doc, init_empty):
    """Return (action, reason, new_properties). new_properties is None when nothing is written."""
    is_express = doc.get("isExpress") is True
    props = doc.get("properties")

    if props is not None and not isinstance(props, list):
        return "anomaly", "properties_not_a_list", None

    if is_express:
        if props and EXPRESS in props:
            return "skipped", "already_reconciled", None
        others = [p for p in (props or []) if p != EXPRESS]
        return "backfill", "added_express", others + [EXPRESS]

    if props and EXPRESS in props:
        return "anomaly", "stale_express_without_isExpress", [p for p in props if p != EXPRESS]

    if props is None and init_empty:
        return "init", "empty_properties", []

    return "skipped", "nothing_to_do", None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", choices=["staging", "production"], default="staging")
    ap.add_argument("--uri", help="override mongo URI")
    ap.add_argument("--apply", action="store_true", help="actually write (default: dry-run)")
    ap.add_argument("--latest-only", action="store_true",
                    help="only the highest version per serviceTypeId (leaves pinned versions bare)")
    ap.add_argument("--init-empty", action="store_true",
                    help="also write properties: [] on non-express docs that have no properties")
    ap.add_argument("--repair-stale-express", action="store_true",
                    help="also drop EXPRESS from docs where isExpress is not true")
    ap.add_argument("--service-type-id", help="restrict to a single serviceTypeId (testing)")
    ap.add_argument("--limit", type=int, default=0, help="process at most N docs (0=all)")
    ap.add_argument("--out-dir", default=os.path.dirname(os.path.abspath(__file__)))
    args = ap.parse_args()

    uri = args.uri or os.environ.get(
        "MONGODB_STAGING_URI" if args.env == "staging" else "MONGODB_PRODUCTION_URI")
    if not uri:
        sys.exit("No URI. Set MONGODB_%s_URI or pass --uri" % args.env.upper())

    mode = "APPLY" if args.apply else "DRY-RUN"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    os.makedirs(args.out_dir, exist_ok=True)
    log_path = os.path.join(args.out_dir, f"backfill_log_{args.env}_{stamp}.jsonl")
    anomaly_path = os.path.join(args.out_dir, f"anomalies_{args.env}_{stamp}.jsonl")

    client = pymongo.MongoClient(uri, serverSelectionTimeoutMS=20000)
    col = client[DB][COLLECTION]

    query = {}
    if args.service_type_id:
        query["serviceTypeId"] = ObjectId(args.service_type_id)
    if args.latest_only:
        query["_id"] = {"$in": latest_version_ids(col)}

    print(f"[{mode}] {args.env} {DB}.{COLLECTION} "
          f"({'latest version only' if args.latest_only else 'all versions'})")
    print(f"log: {log_path}")

    stats = dict(scanned=0, backfilled=0, initialized=0, skipped=0, anomalies=0, repaired=0)
    pending = []

    def flush():
        if not pending or not args.apply:
            pending.clear()
            return
        col.bulk_write(pending, ordered=False)
        pending.clear()

    logf = open(log_path, "w")
    anomalyf = open(anomaly_path, "w")

    session = client.start_session()
    cursor = col.find(query, no_cursor_timeout=True, session=session).batch_size(200)
    try:
        for doc in cursor:
            if args.limit and stats["scanned"] >= args.limit:
                break
            stats["scanned"] += 1

            action, reason, new_props = classify(doc, args.init_empty)
            rec = doc_key(doc)
            rec.update(env=args.env, action=action, reason=reason,
                       isExpress=doc.get("isExpress"), before=doc.get("properties"))

            if action == "anomaly":
                stats["anomalies"] += 1
                anomalyf.write(json.dumps(rec, default=str) + "\n")
                if reason == "stale_express_without_isExpress" and args.repair_stale_express:
                    rec.update(action="repaired", after=new_props)
                    stats["repaired"] += 1
                    pending.append(pymongo.UpdateOne({"_id": doc["_id"]},
                                                     {"$set": {"properties": new_props}}))
                logf.write(json.dumps(rec, default=str) + "\n")
                continue

            if action == "skipped":
                stats["skipped"] += 1
                logf.write(json.dumps(rec, default=str) + "\n")
                continue

            stats["backfilled" if action == "backfill" else "initialized"] += 1
            rec.update(after=new_props)
            logf.write(json.dumps(rec, default=str) + "\n")
            pending.append(pymongo.UpdateOne({"_id": doc["_id"]},
                                             {"$set": {"properties": new_props}}))

            if len(pending) >= 500:
                flush()
        flush()
    finally:
        cursor.close()
        session.end_session()
        logf.close()
        anomalyf.close()

    print(f"\n[{mode}] {json.dumps(stats)}")
    if stats["anomalies"]:
        print(f"anomalies: {anomaly_path}")
    if not args.apply:
        print("\nDry run - nothing written. Re-run with --apply.")

    verify(col, args.env)


def verify(col, env):
    """Post-run consistency check. Both counts must be 0 once the backfill has applied."""
    missing = col.count_documents({"isExpress": True, "properties": {"$ne": EXPRESS}})
    stale = col.count_documents({"isExpress": {"$ne": True}, "properties": EXPRESS})
    print(f"\nverify[{env}]: isExpress=true without EXPRESS -> {missing}, "
          f"EXPRESS without isExpress=true -> {stale}")
    return missing == 0 and stale == 0


if __name__ == "__main__":
    main()
