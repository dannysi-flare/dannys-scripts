#!/usr/bin/env python3
"""
DA-19 — Give `data-collection.dataschemas` a type by purpose.

The new `DataSchemaType` enum holds QUESTIONNAIRE and DOCUMENTS. The legacy FORM and SCHEMA
values (2023, when forms lived in this collection) and the pilot JURISDICTION value go away.

Changes:
  - the docoloco schema                  -> type QUESTIONNAIRE (it has no jurisdiction)
  - every JURISDICTION schema            -> type QUESTIONNAIRE (keeps its jurisdiction)
  - the required documents schema        -> type DOCUMENTS
  - every other FORM or SCHEMA schema    -> type unset
  - the old jurisdiction unique index (filter `type: JURISDICTION`) is dropped; the service
    creates the new one on boot.

Run it BEFORE the deploy of the new code in each environment: the new DTO enum refuses a PUT
that sends a legacy type back (the draft-driver-100x schema deploy script reads and PUTs the
documents schema). Mongoose does not check the enum on `findByIdAndUpdate`.

Dry run by default. `--apply` writes a backup JSONL of {_id, type} for every changed document
first. `--revert <backup.jsonl>` puts the old types back and drops the new index.

Connection: MONGODB_STAGING_URI / MONGODB_PRODUCTION_URI from env, or --uri.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

import pymongo
from bson import ObjectId

DB_NAME = "data-collection"
COLLECTION_NAME = "dataschemas"
INDEX_NAME = "jurisdiction.practiceArea_1_jurisdiction.state_1"
NEW_INDEX_FILTER = {"jurisdiction.practiceArea": {"$exists": True}}

QUESTIONNAIRE = "QUESTIONNAIRE"
DOCUMENTS = "DOCUMENTS"
LEGACY_TYPES = ["FORM", "SCHEMA"]
JURISDICTION = "JURISDICTION"

# DOCOLOCO_SCHEMA_ID from the vinny .env files; the documents schema is the one the required
# document forms point to (checked 2026-11-30: 158 forms in production, 89 in staging).
SCHEMA_IDS = {
    "production": {"docoloco": "66dec1950af2fa0007b0e36a", "documents": "64b53287f3ba780008d8791a"},
    "staging": {"docoloco": "66dee37286565b000812bb21", "documents": "64995fcfc468040008443d10"},
}


def plan(col, env):
    """Return a list of (_id, old_type, new_type); new_type None means unset."""
    ids = SCHEMA_IDS[env]
    docoloco_id, documents_id = ObjectId(ids["docoloco"]), ObjectId(ids["documents"])
    changes = []

    for doc_id, new_type in [(docoloco_id, QUESTIONNAIRE), (documents_id, DOCUMENTS)]:
        doc = col.find_one({"_id": doc_id}, {"key": 1, "type": 1})
        if not doc:
            sys.exit(f"Schema {doc_id} not found in {env}")
        if doc.get("type") != new_type:
            changes.append((doc["_id"], doc.get("key"), doc.get("type"), new_type))

    for doc in col.find({"type": JURISDICTION}, {"key": 1, "type": 1}):
        changes.append((doc["_id"], doc.get("key"), doc["type"], QUESTIONNAIRE))

    for doc in col.find({"type": {"$in": LEGACY_TYPES}, "_id": {"$ne": documents_id}}, {"key": 1, "type": 1}):
        changes.append((doc["_id"], doc.get("key"), doc["type"], None))

    return changes


def write_type(col, doc_id, new_type):
    update = {"$set": {"type": new_type}} if new_type else {"$unset": {"type": ""}}
    col.update_one({"_id": doc_id}, update)


def drop_old_index(col, log):
    index = col.index_information().get(INDEX_NAME)
    if index and index.get("partialFilterExpression") != NEW_INDEX_FILTER:
        col.drop_index(INDEX_NAME)
        log(f"dropped index {INDEX_NAME} with filter {index.get('partialFilterExpression')}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--env", choices=["staging", "production"], required=True)
    ap.add_argument("--uri", help="override the Mongo URI")
    ap.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    ap.add_argument("--revert", help="backup JSONL from an --apply run; restores the old types")
    ap.add_argument("--out-dir", default=os.path.dirname(os.path.abspath(__file__)))
    args = ap.parse_args()

    uri = args.uri or os.environ.get(f"MONGODB_{args.env.upper()}_URI")
    if not uri:
        sys.exit(f"No URI. Set MONGODB_{args.env.upper()}_URI or pass --uri")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log_path = os.path.join(args.out_dir, f"log_{args.env}_{stamp}.txt")
    log_file = open(log_path, "w") if (args.apply or args.revert) else None

    def log(line):
        print(line)
        if log_file:
            log_file.write(line + "\n")

    col = pymongo.MongoClient(uri, serverSelectionTimeoutMS=20000)[DB_NAME][COLLECTION_NAME]

    if args.revert:
        with open(args.revert) as f:
            rows = [json.loads(line) for line in f]
        for row in rows:
            write_type(col, ObjectId(row["_id"]), row["type"])
            log(f"reverted {row['_id']} -> {row['type']}")
        if INDEX_NAME in col.index_information():
            col.drop_index(INDEX_NAME)
            log(f"dropped index {INDEX_NAME}; the running service recreates its own")
        log(f"reverted {len(rows)} documents in {args.env}")
        return

    changes = plan(col, args.env)
    for doc_id, key, old, new in changes:
        log(f"{doc_id} {key!r}: {old} -> {new or '(unset)'}")
    index = col.index_information().get(INDEX_NAME)
    log(f"index {INDEX_NAME}: {index.get('partialFilterExpression') if index else 'absent'}")
    log(f"{len(changes)} documents to change in {args.env}")

    if not args.apply:
        print("Dry run. Pass --apply to write.")
        return

    backup_path = os.path.join(args.out_dir, f"backup_{args.env}_{stamp}.jsonl")
    with open(backup_path, "w") as f:
        for doc_id, _, old, _ in changes:
            f.write(json.dumps({"_id": str(doc_id), "type": old}) + "\n")
    log(f"backup: {backup_path}")

    for doc_id, _, _, new in changes:
        write_type(col, doc_id, new)
    drop_old_index(col, log)

    left = col.count_documents({"type": {"$in": LEGACY_TYPES + [JURISDICTION]}})
    log(f"applied {len(changes)} changes; documents with a legacy type left: {left}")
    if left:
        sys.exit(1)


if __name__ == "__main__":
    main()
