#!/usr/bin/env python3
"""
Purge old /docoloco-user test data from STAGING.

The n8n "Create Service User" workflow marks every user it creates with
`name.middle: "N8N-GENERATED"`. Its random phones clash with other staging users
(230 shared phones on 2026-11-09), so old runs are deleted weekly.

Deleted, for users created more than --older-than-days ago:
  - activity-logs.activitylogs   additionalData.caseId in the cases
  - documents.documents          caseId in the cases (the S3 files stay)
  - data-requests.servicedrafts  caseId in the cases, or userId in the users
  - data-collection.datapoints   userId in the users
  - data-requests.datarequests   userId in the users
  - services.services            caseId in the customers' cases
  - services.casecontainers      userId in the customers
  - users.users                  the users

A case is kept when its customer or any user in a service's `legalTeam` has no
marker, so renaming any one of the three users keeps the whole case.

A user is kept when a service outside the purge set references it (as `userId`
or in `legalTeam`). Some n8n attorneys sit on real staging services.

Every deleted document is written to purge_log_<stamp>.jsonl (canonical extended
JSON), so revert.py can insert it back.

Staging only. Default is DRY-RUN. Pass --apply to delete.
"""
import argparse
import os
import sys
from datetime import datetime, timedelta, timezone

from urllib.parse import urlparse

import pymongo
from bson import json_util

STAGING_HOST = "marble-staging2.jycnt.mongodb.net"

MARKER = "N8N-GENERATED"
HERE = os.path.dirname(os.path.abspath(__file__))


def both(ids):
    """Match a field stored as ObjectId or as its string."""
    return list(ids) + [str(i) for i in ids]


def plan(client, older_than_days):
    users = client["users"]["users"]
    services = client["services"]["services"]
    cases = client["services"]["casecontainers"]

    cutoff = datetime.now(timezone.utc) - timedelta(days=older_than_days)
    marked = list(users.find({"name.middle": MARKER, "createdAt": {"$lt": cutoff}}, {"roles": 1}))
    customer_ids = [u["_id"] for u in marked if "Customer" in u.get("roles", [])]
    case_ids = cases.distinct("_id", {"userId": {"$in": both(customer_ids)}})

    user_ids = [u["_id"] for u in marked]
    # A case with an unmarked attorney/paralegal stays; the foreign-service check below then keeps its users.
    held = services.distinct(
        "caseId",
        {"caseId": {"$in": both(case_ids)}, "legalTeam": {"$elemMatch": {"userId": {"$nin": both(user_ids) + [None]}}}},
    )
    held = {str(c) for c in held}
    case_ids = [c for c in case_ids if str(c) not in held]
    foreign = services.find(
        {
            "caseId": {"$nin": both(case_ids)},
            "$or": [{"userId": {"$in": both(user_ids)}}, {"legalTeam.userId": {"$in": both(user_ids)}}],
        },
        {"userId": 1, "legalTeam.userId": 1},
    )
    kept = set()
    for s in foreign:
        kept.add(str(s.get("userId")))
        kept.update(str(m.get("userId")) for m in s.get("legalTeam", []))
    user_ids = [i for i in user_ids if str(i) not in kept]
    case_ids = cases.distinct("_id", {"_id": {"$in": case_ids}, "userId": {"$in": both(user_ids)}})
    return case_ids, user_ids, len(kept & {str(u["_id"]) for u in marked})


def ids_from_log(path):
    """Case and user ids of an earlier --apply run, to clean collections added later."""
    case_ids, user_ids = [], []
    with open(path) as f:
        for line in f:
            row = json_util.loads(line)
            if row["coll"] == "casecontainers":
                case_ids.append(row["doc"]["_id"])
            elif row["coll"] == "users":
                user_ids.append(row["doc"]["_id"])
    return case_ids, user_ids


def steps(case_ids, user_ids):
    return [
        ("activity-logs", "activitylogs", {"additionalData.caseId": {"$in": both(case_ids)}}),
        ("documents", "documents", {"caseId": {"$in": both(case_ids)}}),
        ("data-requests", "servicedrafts", {"$or": [{"caseId": {"$in": both(case_ids)}}, {"userId": {"$in": both(user_ids)}}]}),
        ("data-collection", "datapoints", {"userId": {"$in": both(user_ids)}}),
        ("data-requests", "datarequests", {"userId": {"$in": both(user_ids)}}),
        ("services", "services", {"caseId": {"$in": both(case_ids)}}),
        ("services", "casecontainers", {"_id": {"$in": case_ids}}),
        ("users", "users", {"_id": {"$in": user_ids}}),
    ]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--older-than-days", type=int, default=14)
    p.add_argument("--apply", action="store_true", help="delete (default: dry run)")
    p.add_argument("--from-log", help="take the case/user ids from an earlier purge log")
    p.add_argument("--uri", default=os.environ.get("MONGODB_STAGING_URI"))
    args = p.parse_args()

    if urlparse(args.uri or "").hostname != STAGING_HOST:
        sys.exit(f"refusing: the URI host must be {STAGING_HOST}")

    client = pymongo.MongoClient(args.uri)
    if args.from_log:
        case_ids, user_ids = ids_from_log(args.from_log)
        kept = "n/a (from log)"
    else:
        case_ids, user_ids, kept = plan(client, args.older_than_days)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log_path = os.path.join(HERE, "logs", f"purge_log_{stamp}.jsonl")
    print(f"{'APPLY' if args.apply else 'DRY-RUN'} older than {args.older_than_days}d, kept users: {kept}")

    if args.apply:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        log = open(log_path, "w")
    plan_steps = steps(case_ids, user_ids)
    for db, coll, query in plan_steps:
        col = client[db][coll]
        if not args.apply:
            print(f"  {db}.{coll}: {col.count_documents(query)}")
            continue
        docs = list(col.find(query))
        for d in docs:
            log.write(json_util.dumps({"db": db, "coll": coll, "doc": d}, json_options=json_util.CANONICAL_JSON_OPTIONS) + "\n")
        log.flush()
        deleted = col.delete_many({"_id": {"$in": [d["_id"] for d in docs]}}).deleted_count
        print(f"  {db}.{coll}: deleted {deleted}/{len(docs)}")
    if args.apply:
        log.close()
        print(f"log: {log_path}")
        print("verify, left over:", {f"{db}.{coll}": client[db][coll].count_documents(q) for db, coll, q in plan_steps})


if __name__ == "__main__":
    main()
