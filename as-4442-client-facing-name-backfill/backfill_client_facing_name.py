#!/usr/bin/env python3
"""
AS-4442 - Backfill `content.clientFacingName` from `serviceTypeName` on catalog service types.

Follow-up to vinny PR #7675, which added the field as optional. This seeds it so it can be
made required. RUN ONLY AFTER #7675 IS MERGED AND DEPLOYED - before that, nothing writes or
reads the field and a backfilled value would be stripped by the DTO whitelist on the next edit.

Collection: catalog.servicescatalog - one document per serviceTypeId + versionId.

Rules:
  - clientFacingName missing / null / ""  -> set to serviceTypeName (the fix)
  - clientFacingName already a non-empty  -> skip, hand-set copy wins (idempotent re-runs)
    string
  - serviceTypeName missing or blank      -> ANOMALY. Nothing to copy from; reported, never
                                             touched. These are what would break the field
                                             once it is non-nullable, so they need a name by
                                             hand before the required-field change ships.
  - clientFacingName present but not a    -> ANOMALY. Never touched.
    string
  - content missing entirely              -> ANOMALY. Never touched; this script will not
                                             create the subdocument.

Every version of a service type is backfilled, not just the latest. Services carry a
serviceTypeVersionId and getServiceByVersionId serves those pinned versions (read by
graphql-gateway-ms service-milestone-progress, documents-ms wet-signature-reviewing and
business-flow-manager-ms service-closures-flow), so --latest-only would leave those reading
null - and a null is exactly what breaks once clientFacingName becomes non-nullable.

For the same reason this does NOT add a new version per service type: a new latest version
leaves all of history bare, and costs ~20.6k inserts plus a version bump on every service
type for no functional change.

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

DB = "catalog"
COLLECTION = "servicescatalog"

# Only what classify() and the log need. Service type documents carry milestone lists,
# installments and resources; streaming 58k of them whole is pointless I/O.
PROJECTION = {
    "serviceTypeId": 1,
    "versionId": 1,
    "serviceCode": 1,
    "serviceTypeName": 1,
    "content.clientFacingName": 1,
}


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


def classify(doc):
    """Return (action, reason, new_value). new_value is None when nothing is written."""
    content = doc.get("content")
    if not isinstance(content, dict):
        return "anomaly", "content_missing", None

    current = content.get("clientFacingName")
    if current is not None and not isinstance(current, str):
        return "anomaly", "client_facing_name_not_a_string", None

    if isinstance(current, str) and current.strip():
        return "skipped", "already_set", None

    name = doc.get("serviceTypeName")
    if not isinstance(name, str) or not name.strip():
        return "anomaly", "no_service_type_name_to_copy", None

    return "backfill", "copied_from_service_type_name", name


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", choices=["staging", "production"], default="staging")
    ap.add_argument("--uri", help="override mongo URI")
    ap.add_argument("--apply", action="store_true", help="actually write (default: dry-run)")
    ap.add_argument("--latest-only", action="store_true",
                    help="only the highest version per serviceTypeId (leaves pinned versions null)")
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

    stats = dict(scanned=0, backfilled=0, skipped=0, anomalies=0)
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
    cursor = col.find(query, PROJECTION, no_cursor_timeout=True, session=session).batch_size(200)
    try:
        for doc in cursor:
            if args.limit and stats["scanned"] >= args.limit:
                break
            stats["scanned"] += 1

            action, reason, new_value = classify(doc)
            content = doc.get("content") if isinstance(doc.get("content"), dict) else {}
            rec = doc_key(doc)
            rec.update(env=args.env, action=action, reason=reason,
                       before=content.get("clientFacingName"),
                       # Distinguishes an absent field from an explicit null, so revert can
                       # put back exactly the shape that was there.
                       beforePresent="clientFacingName" in content)

            if action == "anomaly":
                stats["anomalies"] += 1
                anomalyf.write(json.dumps(rec, default=str) + "\n")
                logf.write(json.dumps(rec, default=str) + "\n")
                continue

            if action == "skipped":
                stats["skipped"] += 1
                logf.write(json.dumps(rec, default=str) + "\n")
                continue

            stats["backfilled"] += 1
            rec.update(after=new_value)
            logf.write(json.dumps(rec, default=str) + "\n")
            pending.append(pymongo.UpdateOne(
                {"_id": doc["_id"]}, {"$set": {"content.clientFacingName": new_value}}))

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
    """Post-run consistency check. Must be 0 before clientFacingName can be made required."""
    unusable = col.count_documents({"content.clientFacingName": {"$in": [None, ""]}})
    print(f"\nverify[{env}]: documents with no usable clientFacingName -> {unusable}")
    return unusable == 0


if __name__ == "__main__":
    main()
