#!/usr/bin/env python3
"""Set `flare_required: true` on the required-fields list inside open INLINE data-request items (AS-4106).

An INLINE item (a partial attorney resubmission) stores its own `inlineSchema` snapshot instead of pointing
at a form. The data-requests aggregator merges it *after* the live forms, replacing whole properties, so a
snapshot built before `backfill_form_required.py` ran still un-requires those fields for that client. New
INLINE items are fine: they are projected from the live aggregated forms.

Candidates come from a read-only Mongo query (PENDING + INLINE + a listed field not already true). Each one
is then re-read and written through the API (`PATCH /data-collection/data-requests/:id` with the full
`items` array, unchanged apart from flare_required). A PATCH without `status` leaves the status alone. The
UPDATE event it emits is ignored by BFM, which only acts on CREATE. The previous `items` are logged per
request before writing, and `revert` PATCHes them back.

    export MONGO_URI='<staging or prod URI>'
    ./backfill_inline_items.py backfill
    ./backfill_inline_items.py backfill --limit 3 --apply
    ./backfill_inline_items.py backfill --apply
    ./backfill_inline_items.py revert --log logs/<file>.jsonl --apply
"""
import argparse
import copy
import json
import logging
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError

from pymongo import MongoClient

from set_schema_required import DEFAULT_BASE_URL, FIELDS, LOG_DIR, call

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger("as-4106-inline-items")


def candidate_ids() -> list[str]:
    """PENDING data requests with an INLINE item holding a listed field that isn't already required."""
    uri = os.environ.get("MONGO_URI") or sys.exit("MONGO_URI is not set")
    client = MongoClient(uri, appname="as-4106-inline-items")
    stale = [
        {f"inlineSchema.properties.{f}": {"$exists": True}, f"inlineSchema.properties.{f}.flare_required": {"$ne": True}}
        for f in FIELDS
    ]
    query = {"status": "PENDING", "items": {"$elemMatch": {"type": "INLINE", "$or": stale}}}
    ids = [str(d["_id"]) for d in client["data-requests"]["datarequests"].find(query, {"_id": 1}).sort("_id", 1)]
    client.close()
    return ids


def plan_items(items: list[dict]) -> tuple[list[dict], dict]:
    """Return (new items, {item index: [fields flipped]}), editing only INLINE snapshots."""
    after = copy.deepcopy(items)
    flipped = {}
    for index, item in enumerate(after):
        if item.get("type") != "INLINE":
            continue
        props = (item.get("inlineSchema") or {}).get("properties") or {}
        fields = [f for f in FIELDS if isinstance(props.get(f), dict) and props[f].get("flare_required") is not True]
        for f in fields:
            props[f]["flare_required"] = True
        if fields:
            flipped[index] = fields
    return after, flipped


def assert_only_required_changed(before: list[dict], after: list[dict], flipped: dict) -> None:
    """Abort unless the items differ only in flare_required on the flipped inline properties."""
    a, b = copy.deepcopy(before), copy.deepcopy(after)
    for index, fields in flipped.items():
        for f in fields:
            a[index]["inlineSchema"]["properties"][f].pop("flare_required", None)
            b[index]["inlineSchema"]["properties"][f].pop("flare_required", None)
    if a != b:
        sys.exit("items changed beyond flare_required — refusing")


def append_log(path: Path, entry: dict) -> None:
    """Append one written data request to the run log right away, so a partial run is still revertible."""
    with path.open("a") as f:
        f.write(json.dumps(entry) + "\n")


def cmd_backfill(args: argparse.Namespace) -> None:
    ids = candidate_ids()
    log.info("%d candidate data requests @ %s", len(ids), args.base_url)
    if args.limit is not None:
        ids = ids[: args.limit]
        log.info("--limit %d", args.limit)

    run_log = LOG_DIR / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-inline-items-backfill.jsonl"
    per_field, written, skipped = Counter(), 0, []
    for dr_id in ids:
        dr = call(args.base_url, "GET", f"/data-collection/data-requests/{dr_id}")
        if dr.get("status") != "PENDING":
            skipped.append(dr_id)
            continue
        after, flipped = plan_items(dr["items"])
        if not flipped:
            skipped.append(dr_id)
            continue
        assert_only_required_changed(dr["items"], after, flipped)
        count = sum(len(v) for v in flipped.values())
        per_field.update(f for fields in flipped.values() for f in fields)

        if not args.apply:
            log.info("  %s  user %s  %d fields", dr_id, dr.get("userId"), count)
            continue
        try:
            call(args.base_url, "PATCH", f"/data-collection/data-requests/{dr_id}", {"items": after})
        except HTTPError as error:
            log.warning("  %s  not written: HTTP %d %s", dr_id, error.code, error.read()[:200].decode(errors="replace"))
            skipped.append(dr_id)
            continue
        LOG_DIR.mkdir(exist_ok=True)
        append_log(run_log, {"baseUrl": args.base_url, "id": dr_id, "userId": dr.get("userId"), "flipped": flipped, "itemsBefore": dr["items"]})
        written += 1
        log.info("  %s  user %s  %d fields written", dr_id, dr.get("userId"), count)

    log.info("fields: %s", dict(per_field.most_common()))
    if args.apply:
        log.info("done — %d written, %d skipped %s; log: %s", written, len(skipped), skipped, run_log)
    else:
        log.info("dry run — %d to write, %d skipped; pass --apply to write", len(ids) - len(skipped), len(skipped))


def cmd_revert(args: argparse.Namespace) -> None:
    entries = [json.loads(line) for line in Path(args.log).read_text().splitlines() if line.strip()]
    if any(e["baseUrl"] != args.base_url for e in entries):
        sys.exit(f"log is not for {args.base_url}")
    log.info("%d data requests to restore", len(entries))
    for e in entries:
        if not args.apply:
            log.info("  %s  would restore %d items", e["id"], len(e["itemsBefore"]))
            continue
        try:
            call(args.base_url, "PATCH", f"/data-collection/data-requests/{e['id']}", {"items": e["itemsBefore"]})
            log.info("  %s  restored", e["id"])
        except HTTPError as error:
            log.warning("  %s  not restored: HTTP %d", e["id"], error.code)
    if not args.apply:
        log.info("dry run — pass --apply to revert")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    sub = parser.add_subparsers(dest="command", required=True)
    p_run = sub.add_parser("backfill", help="set flare_required: true inside open INLINE item snapshots")
    p_run.add_argument("--limit", type=int, help="only the first N candidates (canary)")
    p_run.add_argument("--apply", action="store_true")
    p_run.set_defaults(func=cmd_backfill)
    p_rev = sub.add_parser("revert", help="PATCH each logged data request's previous items back")
    p_rev.add_argument("--log", required=True)
    p_rev.add_argument("--apply", action="store_true")
    p_rev.set_defaults(func=cmd_revert)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
