#!/usr/bin/env python3
"""Mongo fallback for `backfill_inline_items.py`: the INLINE items too big for the API (HTTP 413) (AS-4106).

The data-requests API rejects PATCH bodies over ~100 KB, so large partial-resubmission snapshots can't be
written through it. This sets `items.<i>.inlineSchema.properties.<field>.flare_required = true` directly,
one field at a time, without touching anything else in the document (so no size limit applies). Run the
API script first. Whatever it couldn't write is what's left for this one.

Every update is guarded. The filter pins `status: PENDING`, the item's `key` and `type` at that array index,
and each field's current `flare_required` value, so a request changed since the read matches nothing and is
reported instead. No Kafka event is emitted (the API's UPDATE event only feeds the super-schema recompute).
Each written field's previous value is logged, and `revert` restores it under the same kind of guard.

    export MONGO_URI='<staging or prod URI with write access>'
    ./backfill_inline_items_mongo.py backfill
    ./backfill_inline_items_mongo.py backfill --apply
    ./backfill_inline_items_mongo.py revert --log logs/<file>.jsonl --apply
"""
import argparse
import json
import logging
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from bson import ObjectId
from pymongo import MongoClient

from set_schema_required import FIELDS, LOG_DIR

UNSET = "<unset>"

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger("as-4106-inline-items-mongo")


def collection():
    """The data-requests `datarequests` collection from $MONGO_URI. The URI is never logged."""
    uri = os.environ.get("MONGO_URI") or sys.exit("MONGO_URI is not set")
    return MongoClient(uri, appname="as-4106-inline-items-mongo")["data-requests"]["datarequests"]


def stale_query() -> dict:
    """PENDING data requests with an INLINE item holding a listed field that isn't already required."""
    stale = [
        {f"inlineSchema.properties.{f}": {"$exists": True}, f"inlineSchema.properties.{f}.flare_required": {"$ne": True}}
        for f in FIELDS
    ]
    return {"status": "PENDING", "items": {"$elemMatch": {"type": "INLINE", "$or": stale}}}


def plan(doc: dict) -> list[dict]:
    """One entry per INLINE item to change: {index, key, previous: {field: value}}."""
    changes = []
    for index, item in enumerate(doc.get("items") or []):
        if item.get("type") != "INLINE":
            continue
        props = (item.get("inlineSchema") or {}).get("properties") or {}
        previous = {
            f: props[f].get("flare_required", UNSET)
            for f in FIELDS
            if isinstance(props.get(f), dict) and props[f].get("flare_required") is not True
        }
        if previous:
            changes.append({"index": index, "key": item.get("key"), "previous": previous})
    return changes


def guard(dr_id: ObjectId, index: int, key: str, values: dict) -> dict:
    """Filter matching only if the item is still where we read it and each field still holds `values`."""
    path = f"items.{index}"
    query = {"_id": dr_id, "status": "PENDING", f"{path}.type": "INLINE", f"{path}.key": key}
    for f, value in values.items():
        field = f"{path}.inlineSchema.properties.{f}.flare_required"
        query[field] = {"$exists": False} if value == UNSET else value
    return query


def cmd_backfill(args: argparse.Namespace) -> None:
    coll = collection()
    docs = list(coll.find(stale_query(), {"items": 1, "userId": 1}).sort("_id", 1))
    log.info("%d data requests with stale INLINE items", len(docs))

    run_log = LOG_DIR / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-inline-items-mongo.jsonl"
    per_field, written, missed = Counter(), 0, []
    for doc in docs:
        changes = plan(doc)
        count = sum(len(c["previous"]) for c in changes)
        size_kb = len(json.dumps(doc["items"], default=str)) // 1024
        for c in changes:
            per_field.update(c["previous"].keys())
        if not args.apply:
            log.info("  %s  user %s  %3d KB  %d fields", doc["_id"], doc.get("userId"), size_kb, count)
            continue

        for c in changes:
            path = f"items.{c['index']}.inlineSchema.properties"
            update = {"$set": {f"{path}.{f}.flare_required": True for f in c["previous"]}}
            result = coll.update_one(guard(doc["_id"], c["index"], c["key"], c["previous"]), update)
            if result.modified_count != 1:
                log.warning("  %s item %d changed since read — not written", doc["_id"], c["index"])
                missed.append(str(doc["_id"]))
                continue
            LOG_DIR.mkdir(exist_ok=True)
            with run_log.open("a") as f:
                f.write(json.dumps({"id": str(doc["_id"]), "userId": doc.get("userId"), **c}) + "\n")
        written += 1
        log.info("  %s  user %s  %3d KB  %d fields written", doc["_id"], doc.get("userId"), size_kb, count)

    log.info("fields: %s", dict(per_field.most_common()))
    if args.apply:
        log.info("done — %d data requests written, %d not written %s; log: %s", written - len(set(missed)), len(set(missed)), sorted(set(missed)), run_log)
    else:
        log.info("dry run — pass --apply to write")


def cmd_revert(args: argparse.Namespace) -> None:
    coll = collection()
    entries = [json.loads(line) for line in Path(args.log).read_text().splitlines() if line.strip()]
    log.info("%d INLINE items to restore", len(entries))
    for e in entries:
        path = f"items.{e['index']}.inlineSchema.properties"
        to_set = {f"{path}.{f}.flare_required": v for f, v in e["previous"].items() if v != UNSET}
        to_unset = {f"{path}.{f}.flare_required": "" for f, v in e["previous"].items() if v == UNSET}
        if not args.apply:
            log.info("  %s item %d  restore %d fields", e["id"], e["index"], len(e["previous"]))
            continue
        update = {k: v for k, v in (("$set", to_set), ("$unset", to_unset)) if v}
        current = {f: True for f in e["previous"]}
        result = coll.update_one(guard(ObjectId(e["id"]), e["index"], e["key"], current), update)
        if result.modified_count == 1:
            log.info("  %s item %d  restored", e["id"], e["index"])
        else:
            log.warning("  %s item %d  changed since backfill — not restored", e["id"], e["index"])
    if not args.apply:
        log.info("dry run — pass --apply to revert")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p_run = sub.add_parser("backfill", help="set flare_required: true inside stale INLINE snapshots, directly in Mongo")
    p_run.add_argument("--apply", action="store_true")
    p_run.set_defaults(func=cmd_backfill)
    p_rev = sub.add_parser("revert", help="restore the logged previous values")
    p_rev.add_argument("--log", required=True)
    p_rev.add_argument("--apply", action="store_true")
    p_rev.set_defaults(func=cmd_revert)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
