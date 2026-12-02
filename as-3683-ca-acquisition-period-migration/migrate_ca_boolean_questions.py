#!/usr/bin/env python3
"""
AS-3683 -- Migrate CA joint*Question/sole*Question boolean gate fields into
the unified california*Question boolean.

Companion to migrate_ca_acquisition_period.py, which migrates the joint/sole
ARRAYS into california*[] but never touched these gate booleans -- confirmed
gap, 2026-07-23: production user 67851aee6a3cf70008fc751b has
californiaLifeInsurance[] already migrated with real data, but no
californiaLifeInsuranceQuestion at all (jointLifeInsuranceQuestion=True,
soleLifeInsuranceQuestion=False on that user).

Pair list is HARDCODED from the confirmed field-mapping CSV ("CA FL 160
Update_Migration - Migration (1).csv"), not schema-introspected like the
array migration: the live CA-ALL-FORMS schema no longer defines the old
joint*Question/sole*Question field names at all (only california*Question
survives there) -- but real datapoints documents still carry the old keys,
since datapoints writes are schema-agnostic. Schema-driven discovery would
find nothing.

Only bases with BOTH a joint and a sole Question field are in scope here --
that's what makes this an OR-merge. Joint-only bases (TaxRefund, Cash, Taxes)
are direct-copy cases, not this script's job. Household is joint-only too and
already handled by migrate_household.py's direct copy.

Rule (per Danny, 2026-07-23):
  california<Type>Question = joint<Type>Question OR sole<Type>Question
  - Either side True  -> True.
  - Both present, both False -> False.
  - Only one side has a real (non-null) value -> that side's value.
  - Neither side has a real value -> skipped (no_source_data), field is
    never created out of nothing.
  - Already-populated california*Question (value is not None -- True AND
    False both count as "already answered") is skipped, never overwritten.

Default DRY-RUN. Pass --apply to write. Safe to re-run.
"""
import argparse, json, os, sys
from datetime import datetime, timezone

import pymongo

SCHEMA_BY_ENV = {
    "staging": "66dee37286565b000812bb21",
    "production": "66dec1950af2fa0007b0e36a",
}

# (joint_key, sole_key, target_key) -- from the confirmed CSV mapping,
# joint-only bases (TaxRefund, Cash, Taxes, Household) excluded.
QUESTION_PAIRS = [
    ("jointRetirementQuestion", "soleRetirementQuestion", "californiaRetirementQuestion"),
    ("jointStocksQuestion", "soleStocksQuestion", "californiaStocksQuestion"),
    ("jointLifeInsuranceQuestion", "soleLifeInsuranceQuestion", "californiaLifeInsuranceQuestion"),
    ("jointCreditUnionQuestion", "soleCreditUnionQuestion", "californiaCreditUnionQuestion"),
    ("jointCheckingQuestion", "soleCheckingQuestion", "californiaCheckingQuestion"),
    ("jointSavingsQuestion", "soleSavingsQuestion", "californiaSavingsQuestion"),
    ("jointVehiclesQuestion", "soleVehiclesQuestion", "californiaVehiclesQuestion"),
    ("jointRealEstateQuestion", "soleRealEstateQuestion", "californiaRealEstateQuestion"),
    ("jointOtherAssetQuestion", "soleOtherAssetsQuestion", "californiaOtherAssetQuestion"),
    ("jointPartnershipQuestion", "solePartnershipQuestion", "californiaPartnershipQuestion"),
    ("jointAccountsReceivableQuestion", "soleAccountsReceivableQuestion", "californiaAccountsReceivableQuestion"),
    ("jointProfitSharingQuestion", "soleProfitSharingQuestion", "californiaProfitSharingQuestion"),
    ("jointLoansQuestion", "soleLoansQuestion", "californiaLoansQuestion"),
    ("jointCreditCardsQuestion", "soleCreditCardsQuestion", "californiaCreditCardsQuestion"),
    ("jointOtherDebtsQuestion", "soleOtherDebtsQuestion", "californiaOtherDebtsQuestion"),
]


def entries_by_key(group, schema_id):
    out = {}
    for e in group.get("dataPoints", []):
        if e.get("dataSchemaId") == schema_id:
            out[e["key"]] = e
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", choices=["staging", "production"], default="staging")
    ap.add_argument("--uri", help="override mongo URI")
    ap.add_argument("--apply", action="store_true", help="actually write (default: dry-run)")
    ap.add_argument("--limit", type=int, default=0, help="process at most N candidate docs (0=all)")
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
    log_path = os.path.join(args.out_dir, f"migration_log_boolean_question_{args.env}_{stamp}.jsonl")

    cl = pymongo.MongoClient(uri, serverSelectionTimeoutMS=20000)
    col = cl["data-collection"]["datapoints"]

    all_source_keys = sorted({k for j, s, _ in QUESTION_PAIRS for k in (j, s)})
    q = {"dataPoints.dataPoints": {"$elemMatch": {"key": {"$in": all_source_keys}, "dataSchemaId": schema_id}}}
    if args.user:
        q["userId"] = args.user

    stats = dict(scanned=0, complex_skipped=0, fields_created=0, fields_filled=0,
                 fields_skipped_populated=0, fields_skipped_no_data=0, errors=0,
                 result_true=0, result_false=0)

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
                stats["complex_skipped"] += 1
                logf.write(json.dumps({"userId": uid, "action": "skipped",
                                        "reason": "complex_structure", "groups": len(groups)}, default=str) + "\n")
                continue
            group = groups[0]
            entries = entries_by_key(group, schema_id)

            for joint_key, sole_key, target_key in QUESTION_PAIRS:
                joint_entry = entries.get(joint_key)
                sole_entry = entries.get(sole_key)
                target_entry = entries.get(target_key)
                rec = {"userId": uid, "env": args.env, "target": target_key}

                if target_entry is not None and target_entry.get("value") is not None:
                    stats["fields_skipped_populated"] += 1
                    rec.update(action="skipped", reason="already_populated", existing=target_entry.get("value"))
                    logf.write(json.dumps(rec, default=str) + "\n")
                    continue

                joint_val = joint_entry.get("value") if joint_entry is not None else None
                sole_val = sole_entry.get("value") if sole_entry is not None else None
                if joint_val is None and sole_val is None:
                    stats["fields_skipped_no_data"] += 1
                    rec.update(action="skipped", reason="no_source_data")
                    logf.write(json.dumps(rec, default=str) + "\n")
                    continue

                result = bool(joint_val) or bool(sole_val)
                action = "filled" if target_entry is not None else "created"
                rec.update(action=action, jointValue=joint_val, soleValue=sole_val, newValue=result)

                if args.apply:
                    try:
                        if target_entry is not None:
                            col.update_one(
                                {"_id": doc["_id"]},
                                {"$set": {"dataPoints.$[g].dataPoints.$[e].value": result,
                                          "dataPoints.$[g].dataPoints.$[e].updatedAt": now}},
                                array_filters=[{"g.dataSchemaId": schema_id},
                                               {"e.key": target_key, "e.dataSchemaId": schema_id}])
                        else:
                            origin = joint_entry or sole_entry
                            new_entry = {
                                "key": target_key, "value": result, "type": "boolean",
                                "contextType": origin.get("contextType"),
                                "contextId": origin.get("contextId"),
                                "dataSchemaId": schema_id,
                                "source": origin.get("source", {"type": "SYSTEM"}),
                                "createdAt": now, "updatedAt": now,
                            }
                            col.update_one(
                                {"_id": doc["_id"]},
                                {"$push": {"dataPoints.$[g].dataPoints": new_entry}},
                                array_filters=[{"g.dataSchemaId": schema_id}])
                    except Exception as ex:
                        stats["errors"] += 1
                        rec.update(action="error", error=str(ex))
                        logf.write(json.dumps(rec, default=str) + "\n")
                        continue

                stats[f"fields_{action}"] += 1
                stats["result_true" if result else "result_false"] += 1
                logf.write(json.dumps(rec, default=str) + "\n")
    finally:
        cursor.close()
        logf.close()

    print(f"=== AS-3683 boolean-question migration [{mode}] env={args.env} schema={schema_id} ===")
    for k, v in stats.items():
        print(f"  {k}: {v}")
    print(f"\nlog:\n  {log_path}")
    if not args.apply:
        print("\nDRY-RUN only -- no writes. Re-run with --apply to migrate.")


if __name__ == "__main__":
    main()
