#!/usr/bin/env python3
"""
AS-3683 — Migrate CA jointHousehold[] into the unified californiaHousehold[]
array. Separate, dedicated script (not part of the generic 19-type migration)
because Household doesn't fit the generic pattern at all:

  - No dateAcquired/dateIncurred field ever existed on jointHousehold[] items
    (they're just {grossFMV, debt}) -- so it's invisible to the generic
    migration's schema-driven discovery, which requires a date field to
    identify a type pair.
  - No soleHousehold exists at all -- joint is the only side, so there's no
    classification ambiguity: every item is unconditionally "During marriage"
    (matches the same joint-always-DM rule the generic migration already
    uses elsewhere, just applied here without needing a date to get there).
  - The target shape isn't a straight passthrough: per Danny's mapping
    (2026-07-22), the new .description field doesn't come from an old
    description (there isn't one) -- it's populated FROM the old .grossFMV
    value, which is ALSO separately copied into the new .grossFMV. So the
    dollar amount ends up in both fields on the new item, by design:

      jointHouseholdQuestion    -> californiaHouseholdQuestion  (direct copy)
      jointHousehold[]          -> californiaHousehold[]
      jointHousehold[].grossFMV -> californiaHousehold[].description
      (none)                    -> californiaHousehold[].acquisitionPeriod = ["During marriage"]
      jointHousehold[].grossFMV -> californiaHousehold[].grossFMV
      jointHousehold[].debt     -> californiaHousehold[].debt

Source jointHousehold[]/jointHouseholdQuestion are READ-ONLY, never modified.
Only CREATEs or fills an EMPTY californiaHousehold[]/californiaHouseholdQuestion
-- if either already has a value, that field is skipped entirely for that
user (never appended to, never overwritten), same safety rule as the main
migration.

Default DRY-RUN. Pass --apply to write. Safe to re-run.
"""
import argparse, json, os, sys
from datetime import datetime, timezone

import pymongo

SCHEMA_BY_ENV = {
    "staging": "66dee37286565b000812bb21",
    "production": "66dec1950af2fa0007b0e36a",
}
DURING_MARRIAGE = "During marriage"


def nz(v):
    return v is not None and not (isinstance(v, str) and v.strip() == "")


def entries_by_key(group, schema_id):
    return {e["key"]: e for e in group.get("dataPoints", []) if e.get("dataSchemaId") == schema_id}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", choices=["staging", "production"], default="staging")
    ap.add_argument("--uri")
    ap.add_argument("--apply", action="store_true", help="actually write (default: dry-run)")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--user", help="restrict to a single userId (testing)")
    ap.add_argument("--out-dir", default=os.path.dirname(os.path.abspath(__file__)))
    args = ap.parse_args()

    schema_id = SCHEMA_BY_ENV[args.env]
    uri = args.uri or os.environ.get(
        "MONGODB_STAGING_URI" if args.env == "staging" else "MONGODB_PRODUCTION_URI")
    if not uri:
        sys.exit("No URI. Set MONGODB_%s_URI or pass --uri" % args.env.upper())
    if "/data-collection" not in uri:
        uri = uri.replace("/marble?", "/data-collection?")
    mode = "APPLY" if args.apply else "DRY-RUN"
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    os.makedirs(args.out_dir, exist_ok=True)
    log_path = os.path.join(args.out_dir, f"migration_log_household_{args.env}_{stamp}.jsonl")

    cl = pymongo.MongoClient(uri, serverSelectionTimeoutMS=20000)
    col = cl["data-collection"]["datapoints"]

    q = {"dataPoints.dataPoints": {"$elemMatch": {"key": "jointHousehold", "dataSchemaId": schema_id}}}
    if args.user:
        q["userId"] = args.user

    stats = dict(scanned=0, array_created=0, array_skipped_populated=0, array_skipped_no_data=0,
                 question_copied=0, question_skipped_populated=0, question_skipped_no_source=0,
                 items_migrated=0, errors=0)

    logf = open(log_path, "w")
    cursor = col.find(q, no_cursor_timeout=True).batch_size(200)
    try:
        for doc in cursor:
            if args.limit and stats["scanned"] >= args.limit:
                break
            stats["scanned"] += 1
            uid = doc.get("userId")
            groups = [g for g in doc.get("dataPoints", []) if g.get("dataSchemaId") == schema_id]
            if len(groups) != 1:
                continue
            entries = entries_by_key(groups[0], schema_id)
            rec = {"userId": uid, "env": args.env}

            # --- californiaHousehold[] ---
            joint_entry = entries.get("jointHousehold")
            target_entry = entries.get("californiaHousehold")
            source_items = (joint_entry.get("value") or []) if joint_entry else []

            if target_entry is not None and nz(target_entry.get("value")) and target_entry["value"]:
                stats["array_skipped_populated"] += 1
                rec["array_action"] = "skipped_already_populated"
            elif not source_items:
                stats["array_skipped_no_data"] += 1
                rec["array_action"] = "skipped_no_source_data"
            else:
                new_items = []
                for it in source_items:
                    if not isinstance(it, dict):
                        continue
                    new_items.append({
                        "description": it.get("grossFMV"),
                        "acquisitionPeriod": [DURING_MARRIAGE],
                        "grossFMV": it.get("grossFMV"),
                        "debt": it.get("debt"),
                    })
                rec["array_action"] = "filled" if target_entry is not None else "created"
                rec["array_newValue"] = new_items
                rec["array_nItems"] = len(new_items)
                if args.apply:
                    try:
                        if target_entry is not None:
                            col.update_one(
                                {"_id": doc["_id"]},
                                {"$set": {"dataPoints.$[g].dataPoints.$[e].value": new_items,
                                          "dataPoints.$[g].dataPoints.$[e].updatedAt": now}},
                                array_filters=[{"g.dataSchemaId": schema_id},
                                               {"e.key": "californiaHousehold", "e.dataSchemaId": schema_id}])
                        else:
                            new_entry = {
                                "key": "californiaHousehold", "value": new_items, "type": "array",
                                "contextType": joint_entry.get("contextType"),
                                "contextId": joint_entry.get("contextId"),
                                "dataSchemaId": schema_id,
                                "source": joint_entry.get("source", {"type": "SYSTEM"}),
                                "createdAt": now, "updatedAt": now,
                            }
                            col.update_one(
                                {"_id": doc["_id"]},
                                {"$push": {"dataPoints.$[g].dataPoints": new_entry}},
                                array_filters=[{"g.dataSchemaId": schema_id}])
                        stats["array_created"] += 1
                        stats["items_migrated"] += len(new_items)
                    except Exception as ex:
                        stats["errors"] += 1
                        rec["array_action"] = "error"
                        rec["error"] = str(ex)
                else:
                    stats["array_created"] += 1
                    stats["items_migrated"] += len(new_items)

            # --- californiaHouseholdQuestion (direct copy) ---
            joint_q = entries.get("jointHouseholdQuestion")
            target_q = entries.get("californiaHouseholdQuestion")
            if target_q is not None and target_q.get("value") is not None:
                stats["question_skipped_populated"] += 1
                rec["question_action"] = "skipped_already_populated"
            elif joint_q is None or joint_q.get("value") is None:
                stats["question_skipped_no_source"] += 1
                rec["question_action"] = "skipped_no_source_data"
            else:
                rec["question_action"] = "filled" if target_q is not None else "created"
                rec["question_value"] = joint_q.get("value")
                if args.apply:
                    try:
                        if target_q is not None:
                            col.update_one(
                                {"_id": doc["_id"]},
                                {"$set": {"dataPoints.$[g].dataPoints.$[e].value": joint_q.get("value"),
                                          "dataPoints.$[g].dataPoints.$[e].updatedAt": now}},
                                array_filters=[{"g.dataSchemaId": schema_id},
                                               {"e.key": "californiaHouseholdQuestion", "e.dataSchemaId": schema_id}])
                        else:
                            new_q_entry = {
                                "key": "californiaHouseholdQuestion", "value": joint_q.get("value"),
                                "type": joint_q.get("type", "boolean"),
                                "contextType": joint_q.get("contextType"),
                                "contextId": joint_q.get("contextId"),
                                "dataSchemaId": schema_id,
                                "source": joint_q.get("source", {"type": "SYSTEM"}),
                                "createdAt": now, "updatedAt": now,
                            }
                            col.update_one(
                                {"_id": doc["_id"]},
                                {"$push": {"dataPoints.$[g].dataPoints": new_q_entry}},
                                array_filters=[{"g.dataSchemaId": schema_id}])
                        stats["question_copied"] += 1
                    except Exception as ex:
                        stats["errors"] += 1
                        rec["question_action"] = "error"
                        rec["error"] = str(ex)
                else:
                    stats["question_copied"] += 1

            logf.write(json.dumps(rec, default=str) + "\n")
    finally:
        cursor.close()
        logf.close()

    print(f"=== AS-3683 household migration [{mode}] env={args.env} schema={schema_id} ===")
    for k, v in stats.items():
        print(f"  {k}: {v}")
    print(f"\nlog:\n  {log_path}")
    if not args.apply:
        print("\nDRY-RUN only — no writes. Re-run with --apply to migrate.")


if __name__ == "__main__":
    main()
