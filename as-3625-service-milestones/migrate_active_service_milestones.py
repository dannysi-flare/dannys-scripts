#!/usr/bin/env python3
"""
AS-3625 — Initialize mandatory milestones for active (OPEN) services that are missing them.

Background:
  A service's percentage is rolled up over the FULL catalog milestone list, but milestones only
  appeared in `progress.milestones` once touched. A never-started mandatory milestone was therefore
  absent, so the stored / data-layer percentage could read 100% before the service was actually
  complete (breaking the client-table "ready to close" flag). The services-ms forward fix seeds
  mandatory milestones at service open; this migration backfills services that opened before it.

Scope (per Danny):
  - OPEN services only.
  - Seed missing MANDATORY (non-optional) milestones at 0 ("Not started").
  - Recompute + persist progress.percentCompleted.
  - Optional milestones are left UNTOUCHED.
  - Surgical $set (never rewrites existing milestone entries). Idempotent.
  - Raw Mongo write — no events (the data layer re-syncs from Mongo).

Percent roll-up — faithful port of @vinny/services-utils calculatePercentCompletedOfService
(libs/services-utils/src/lib/service-percent-completed-calculation/service-percent-completed-calculation.ts):
  portion-weighted over the full catalog list; absent OR 0 => not-started (counts toward the
  denominator, 0 to the numerator); null/undefined on a present entry => not-relevant (excluded).
  NOTE: this is a re-implementation of TypeScript logic that lives in the vinny repo. If that
  calculation changes, this script must be updated to match.

Default is DRY-RUN. Pass --apply to write.
Connection: MONGODB_STAGING_URI / MONGODB_PRODUCTION_URI from env, or --uri. The `services`
collection lives in the `services` db (--services-db, NOT the URI's default `marble` db); the
versioned catalog (servicescatalog) lives in --catalog-db (default 'catalog'), same cluster.
Production requires VPN.
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone

import pymongo
from bson import ObjectId
from pymongo.errors import PyMongoError

OPEN_STATUS = "open"


def to_fixed_2(value: float):
    """Mirror JS `parseFloat(x.toFixed(2))`: integral results collapse to int. The Node BSON
    driver serializes integral JS numbers as int32, so existing stored percentCompleted values
    are ints (e.g. 90, not 90.0); only fractional percentages are doubles. Returning a Python
    int here keeps the BSON type stable and avoids needless int32->double churn."""
    f = float(f"{value:.2f}")
    return int(f) if f.is_integer() else f


def calc_percent_completed(progress_list, milestones_list) -> float:
    """Faithful port of calculatePercentCompletedOfService."""
    by_id = {p["serviceMilestoneId"]: p for p in progress_list}
    total = 0.0
    denom = 0.0
    for milestone in milestones_list:
        portion = milestone.get("portion") or 0
        item = by_id.get(milestone["serviceMilestoneId"])
        pct = item.get("milestonePercentCompleted") if item else None
        not_started = item is None or pct == 0
        if not_started:
            denom += portion
        elif pct:  # truthy (> 0)
            denom += portion
            total += pct * portion
        # pct is None/missing on a present entry -> not relevant -> excluded
    if denom == 0:
        return 0
    return to_fixed_2(total / denom)


def normalize_catalog_milestones(service_type):
    """[{serviceMilestoneId(str), portion, isOptional(bool)}] for a catalog service-type doc."""
    out = []
    for milestone in (service_type or {}).get("serviceMilestonesList") or []:
        out.append(
            {
                "serviceMilestoneId": str(milestone.get("serviceMilestoneId")),
                "portion": milestone.get("portion") or 0,
                "isOptional": bool(milestone.get("isOptional")),
            }
        )
    return out


def default_general_milestones(general_milestone_id):
    """Mirror catalog-ms `getDefaultServiceMilestonesList`: a single non-optional 'General'
    milestone (portion 100) for service types with NO serviceMilestonesList. The catalog API
    injects this in convertToServiceTypeDto, but the raw servicescatalog doc doesn't carry it —
    so this script must substitute it, otherwise milestone-less services never get General seeded."""
    return [{"serviceMilestoneId": str(general_milestone_id), "portion": 100, "isOptional": False}]


def main():
    ap = argparse.ArgumentParser(description="AS-3625 initialize active services' mandatory milestones")
    ap.add_argument("--env", choices=["staging", "production"], default="staging")
    ap.add_argument("--uri", help="override mongo URI")
    ap.add_argument("--apply", action="store_true", help="actually write (default: dry-run)")
    ap.add_argument("--catalog-db", default="catalog", help="db holding servicescatalog (same cluster)")
    ap.add_argument("--services-db", default="services", help="db holding the services collection (same cluster)")
    ap.add_argument("--limit", type=int, default=0, help="process at most N OPEN services (0=all)")
    ap.add_argument("--service-ids", help="comma-separated service `id`s for a pilot run")
    ap.add_argument("--system-user-id", help="updatedBy for seeded milestones (or VINNY_MARBLE_SUPPORT_ID)")
    ap.add_argument("--general-milestone-id", help="General milestone id for milestone-less service types (or GENERAL_SERVICE_MILESTONE_ID; env-specific)")
    ap.add_argument("--out-dir", default=os.path.dirname(os.path.abspath(__file__)))
    args = ap.parse_args()

    uri = args.uri or os.environ.get(
        "MONGODB_STAGING_URI" if args.env == "staging" else "MONGODB_PRODUCTION_URI"
    )
    if not uri:
        sys.exit("No URI. Set MONGODB_%s_URI or pass --uri" % args.env.upper())

    system_user_id = args.system_user_id or os.environ.get("VINNY_MARBLE_SUPPORT_ID")
    if not system_user_id:
        sys.exit("No system user id. Set VINNY_MARBLE_SUPPORT_ID or pass --system-user-id")
    try:
        system_user_oid = ObjectId(system_user_id)
    except Exception:
        sys.exit(f"--system-user-id is not a valid ObjectId: {system_user_id}")

    general_milestone_id = args.general_milestone_id or os.environ.get("GENERAL_SERVICE_MILESTONE_ID")
    if not general_milestone_id:
        sys.exit("No general milestone id. Set GENERAL_SERVICE_MILESTONE_ID or pass --general-milestone-id "
                 "(env-specific: prod 65f704f90fde1000097380c7, staging 65f70090dd6d9d00096c5736)")
    try:
        ObjectId(general_milestone_id)
    except Exception:
        sys.exit(f"--general-milestone-id is not a valid ObjectId: {general_milestone_id}")

    service_ids = [s.strip() for s in args.service_ids.split(",")] if args.service_ids else None
    service_ids = [s for s in service_ids if s] if service_ids else None

    mode = "APPLY" if args.apply else "DRY-RUN"
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    os.makedirs(args.out_dir, exist_ok=True)
    log_path = os.path.join(args.out_dir, f"migration_log_{args.env}_{stamp}.jsonl")
    dropped_path = os.path.join(args.out_dir, f"dropped_from_100_{args.env}_{stamp}.jsonl")

    # socketTimeoutMS bounds a stalled read so a flaky connection RAISES (and we resume) instead
    # of hanging forever on the long-lived cursor; retryReads lets pymongo auto-retry transient drops.
    client = pymongo.MongoClient(uri, serverSelectionTimeoutMS=20000,
                                 connectTimeoutMS=20000, socketTimeoutMS=120000, retryReads=True)
    services_col = client[args.services_db]["services"]
    catalog_col = client[args.catalog_db]["servicescatalog"]

    catalog_cache = {}

    def get_catalog_milestones(service_type_id, version_id):
        """Mandatory/optional milestones for the pinned catalog version. Returns None when no
        catalog doc exists (genuine skip). Mirrors catalog-ms: a doc with an empty
        serviceMilestonesList defaults to the single General milestone, so milestone-less service
        types get General seeded rather than skipped."""
        key = f"{service_type_id}:{version_id}"
        if key not in catalog_cache:
            doc = catalog_col.find_one({"serviceTypeId": service_type_id, "versionId": version_id})
            if doc is None:
                catalog_cache[key] = None
            else:
                ms = normalize_catalog_milestones(doc)
                catalog_cache[key] = ms if ms else default_general_milestones(general_milestone_id)
        return catalog_cache[key]

    query = {"status": OPEN_STATUS}
    if service_ids:
        query["id"] = {"$in": service_ids}

    stats = dict(scanned=0, skipped_no_catalog=0, already_initialized=0, updated=0,
                 percent_changed=0, dropped_from_100=0, errors=0)

    # buffering=1 => line-buffered: every record is flushed to disk immediately, so progress is
    # observable live (no more staring at a 0-byte file while the run silently churns).
    logf = open(log_path, "w", buffering=1)
    dropf = open(dropped_path, "w", buffering=1)

    def process(service):
        """Process a single service doc: write its log/dropped record and (if --apply) the update."""
        stats["scanned"] += 1
        service_id = service.get("id") or str(service.get("_id"))
        service_type_id = service.get("serviceTypeId")
        version_id = service.get("serviceTypeVersionId")
        rec = {"serviceId": service_id, "env": args.env}

        catalog_milestones = (
            get_catalog_milestones(service_type_id, version_id) if service_type_id is not None else []
        )
        if not catalog_milestones:
            stats["skipped_no_catalog"] += 1
            rec.update(action="skipped", reason="no_catalog_milestones",
                       serviceTypeId=str(service_type_id), versionId=version_id)
            logf.write(json.dumps(rec, default=str) + "\n")
            return

        existing = (service.get("progress") or {}).get("milestones") or {}
        existing_keys = set(existing.keys())
        mandatory_missing = [
            m for m in catalog_milestones if not m["isOptional"] and m["serviceMilestoneId"] not in existing_keys
        ]

        if not mandatory_missing:
            stats["already_initialized"] += 1
            return

        progress_list = [
            {"serviceMilestoneId": mid, "milestonePercentCompleted": (val or {}).get("milestonePercentCompleted")}
            for mid, val in existing.items()
        ] + [{"serviceMilestoneId": m["serviceMilestoneId"], "milestonePercentCompleted": 0} for m in mandatory_missing]

        stored_percent = (service.get("progress") or {}).get("percentCompleted")
        old_percent = stored_percent if stored_percent is not None else 0
        new_percent = calc_percent_completed(progress_list, catalog_milestones)
        updated_at = service.get("createdAt") or now

        set_doc = {}
        for m in mandatory_missing:
            set_doc[f"progress.milestones.{m['serviceMilestoneId']}"] = {
                "serviceMilestoneId": ObjectId(m["serviceMilestoneId"]),
                "milestonePercentCompleted": 0,
                "updatedAt": updated_at,
                "updatedBy": system_user_oid,
            }
        # Touch percentCompleted only when it actually changes, OR when it's absent (a service
        # with no prior progress — e.g. a milestone-less type getting General seeded — must end
        # up with {percentCompleted, milestones} to match the forward fix). The live calc already
        # counts an absent mandatory milestone as not-started, so an existing-and-correct percent
        # is left untouched — rewriting it would only flip an int to a double for no reason.
        percent_changed = new_percent != old_percent
        if percent_changed or stored_percent is None:
            set_doc["progress.percentCompleted"] = new_percent
            if percent_changed:
                stats["percent_changed"] += 1

        rec.update(action="update", missing=len(mandatory_missing),
                   oldPercent=old_percent, newPercent=new_percent, percentChanged=percent_changed)

        if old_percent == 100 and new_percent < 100:
            stats["dropped_from_100"] += 1
            dropf.write(json.dumps(rec, default=str) + "\n")

        if args.apply:
            try:
                services_col.update_one({"_id": service["_id"]}, {"$set": set_doc})
            except PyMongoError as ex:
                stats["errors"] += 1
                rec.update(action="error", error=str(ex))
                logf.write(json.dumps(rec, default=str) + "\n")
                return

        stats["updated"] += 1
        logf.write(json.dumps(rec, default=str) + "\n")

    # Resumable scan: sort by _id and, on any cursor/network error, reconnect and resume from the
    # last _id seen. A transient VPN blip no longer hangs forever or aborts the run — it self-heals.
    # (The whole migration is also idempotent across separate runs, so this is belt-and-suspenders.)
    last_id = None
    done = False
    try:
        while not done:
            scan_query = query if last_id is None else {"$and": [query, {"_id": {"$gt": last_id}}]}
            cursor = services_col.find(scan_query, no_cursor_timeout=True).sort("_id", 1).batch_size(200)
            try:
                for service in cursor:
                    if args.limit and stats["scanned"] >= args.limit:
                        done = True
                        break
                    last_id = service["_id"]
                    process(service)
                    if stats["scanned"] % 1000 == 0:
                        print(f"  ...scanned {stats['scanned']} "
                              f"(updated={stats['updated']}, skipped={stats['skipped_no_catalog']}, "
                              f"already={stats['already_initialized']}, last_id={last_id})", flush=True)
                else:
                    done = True  # cursor exhausted cleanly (no break)
            except PyMongoError as ex:
                print(f"  [resume] cursor error after _id={last_id}: {type(ex).__name__}: "
                      f"{str(ex)[:120]} — reconnecting in 3s", flush=True)
                time.sleep(3)
            finally:
                cursor.close()
    finally:
        logf.close()
        dropf.close()

    print(f"=== AS-3625 migration [{mode}] env={args.env} ===")
    for k, v in stats.items():
        print(f"  {k}: {v}")
    print(f"\nlogs:\n  {log_path}\n  {dropped_path}")
    if not args.apply:
        print("\nDRY-RUN only — no writes. Re-run with --apply to migrate.")


if __name__ == "__main__":
    main()
