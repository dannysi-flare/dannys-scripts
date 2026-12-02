#!/usr/bin/env python3
"""
LEX-5837 - Remove the ATTORNEY_METADATA_CREATOR_DESCRIPTION sentinel from documents requests.

`documentsRequest` (business-flow-manager-ms) stamps the constant 'Clients attorney' onto
metadata.creatorDescription for every attorney document request. Nothing reads it: no vinny
service, no GraphQL type, no miranda component, no Snowflake view. It duplicates provenance
that `tags` and `metadata.creatorType` already carry.

PR #7561 repurposes that field to hold the attorney's real per-document description, so the
read path has to reject the sentinel by value:

    if (!description || description === ATTORNEY_METADATA_CREATOR_DESCRIPTION) continue;

Unsetting the field on the legacy rows is what lets that clause be deleted.

ORDER MATTERS
    Run this only AFTER the write side stops emitting the sentinel - i.e. after the
    `?? ATTORNEY_METADATA_CREATOR_DESCRIPTION` fallback is dropped from documentsRequest,
    which needs @IsOptional() on DataRequestMetadataDto.creatorDescription (it currently
    carries @IsNotEmpty(), so omitting the field fails validation).
    Run it before that and every new request recreates the condition.

Safe to unset: data-requests-ms casts the mongo doc straight to DataRequestDto in
convertDataRequestToDataRequestDto with no validation or transform, so an absent field
does not throw on read.

Prod as of 2026-09-03: 4506 documentsRequest rows, all carrying the sentinel, none
carrying a real description.

Usage:
    # dry run (default) - counts only, writes nothing
    ./cleanup_creator_description.py --env production

    # apply, writing a JSONL log next to the script
    ./cleanup_creator_description.py --env production --apply

    # put it back from that log
    ./cleanup_creator_description.py --env production --revert cleanup_log_production_*.jsonl --apply
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

import pymongo
from bson import ObjectId

DB = "data-requests"
COLLECTION = "datarequests"
TAG = "documentsRequest"
FIELD = "metadata.creatorDescription"
SENTINEL = "Clients attorney"  # ATTORNEY_METADATA_CREATOR_DESCRIPTION

FILTER = {"tags": TAG, FIELD: SENTINEL}


def connect(env, uri_override):
    """Return the datarequests collection for the chosen environment."""
    uri = uri_override or os.environ.get(
        "MONGODB_STAGING_URI" if env == "staging" else "MONGODB_PRODUCTION_URI")
    if not uri:
        sys.exit(f"No URI. Set MONGODB_{env.upper()}_URI or pass --uri")
    return pymongo.MongoClient(uri, serverSelectionTimeoutMS=20000)[DB][COLLECTION]


def revert(col, log_path, apply_writes):
    """Restore the sentinel on every _id recorded in a previous --apply run's log."""
    with open(log_path) as f:
        ids = [ObjectId(json.loads(line)["_id"]) for line in f if line.strip()]
    if apply_writes and ids:
        col.update_many({"_id": {"$in": ids}}, {"$set": {FIELD: SENTINEL}})
    return {"read": len(ids), "restored": len(ids) if apply_writes else 0}


def cleanup(col, log_path, apply_writes):
    """Unset the sentinel field, logging every touched _id so the run can be reverted."""
    ids = [d["_id"] for d in col.find(FILTER, {"_id": 1})]
    if not apply_writes:
        return {"matched": len(ids), "unset": 0}

    with open(log_path, "w") as out:
        for _id in ids:
            out.write(json.dumps({"_id": str(_id), "before": SENTINEL}) + "\n")

    # Update by the id list, not FILTER: rows created between the read and the write
    # would otherwise be touched without appearing in the log, and so be unrevertable.
    result = col.update_many({"_id": {"$in": ids}}, {"$unset": {FIELD: ""}})
    return {"matched": len(ids), "unset": result.modified_count}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--env", choices=["staging", "production"], default="staging")
    ap.add_argument("--uri", help="override mongo URI")
    ap.add_argument("--apply", action="store_true", help="actually write (default: dry-run)")
    ap.add_argument("--revert", metavar="LOG", help="restore the sentinel from an --apply log")
    args = ap.parse_args()

    col = connect(args.env, args.uri)
    mode = "APPLY" if args.apply else "DRY-RUN"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            f"cleanup_log_{args.env}_{stamp}.jsonl")

    if args.revert:
        stats = revert(col, args.revert, args.apply)
    else:
        stats = cleanup(col, log_path, args.apply)
        stats["remaining"] = col.count_documents(FILTER)

    print(f"[{mode}] {args.env} {json.dumps(stats)}")
    if args.apply and not args.revert:
        print(f"log: {log_path}")
    if not args.apply:
        print("\nDry run - nothing written. Re-run with --apply.")


if __name__ == "__main__":
    main()
