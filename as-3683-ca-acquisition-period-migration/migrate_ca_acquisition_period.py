#!/usr/bin/env python3
"""
AS-3683 — Migrate CA joint/sole asset & debt items into the unified
array + acquisitionPeriod/incurredPeriod model (see AS-3666), plus the
joint*Question/sole*Question boolean gate fields into california*Question.

Two migrations in one run, sharing the same connection/user filtering:
  1. Array migration (original scope) — joint*[]/sole*[] -> california*[].
  2. Boolean-question migration (folded in 2026-07-26, previously the
     separate one-off migrate_ca_boolean_questions.py) — OR-merges
     joint*Question/sole*Question into california*Question. Hardcoded from
     the confirmed CSV mapping, not schema-discovered, since the live schema
     no longer defines the old joint*Question/sole*Question names at all
     (only california*Question survives there) -- but real datapoints
     documents still carry the old keys. See QUESTION_PAIRS below.

Source of truth: the old jointXxx[]/soleXxx[] arrays are READ-ONLY and never
modified. We only CREATE or fill an EMPTY unified array (e.g.
californiaRealEstate[], californiaSavings[], californiaCreditCards[]).
Nothing is overwritten or deleted.

Type-pair discovery is SCHEMA-DRIVEN, not hardcoded: we read the live
CA-ALL-FORMS dataSchema and find every joint*/sole* array field whose items
carry a dateAcquired or dateIncurred key, then pair them by base name
(jointRealEstate/soleRealEstate -> californiaRealEstate, jointCreditCards/
soleCreditCards -> californiaCreditCards, etc — "california" confirmed from
Izzy's actual CSV/schema, 2026-07-22). This mirrors the actual production
schema instead of a hand-maintained list, so newly-added asset/debt types are
picked up for free and nothing (e.g. jointCash, which is a scalar) is
migrated by mistake.

Rules (per Danny, 2026-07-12, fallback revised 2026-07-19, joint items
date-classified 2026-07-26, in-window dates resolved directly 2026-07-26):
  - Both jointXxx[] and soleXxx[] items are inferred from the item's own date
    vs. the user's dateMarried / dateSeparated:
        item date <  dateMarried                -> "Before marriage"
        dateMarried <= item date <= dateSeparated -> "During marriage"
        item date >  dateSeparated               -> "After separation"
    "Through inheritance" is NEVER inferred by this migration — there's no
    signal for it in the old data model.
    (Until 2026-07-26, joint items always got an unconditional "During
    marriage" with no date check at all. Retired after a real production
    record showed a joint checking account dated 24 years after separation
    still being marked "During marriage" — not a script bug, but a design
    rule that no longer held up against real data. Separately, an in-window
    date used to be treated as ambiguous and given the fallback rather than
    "During marriage" directly -- also retired the same day, after a real
    record showed a sole property dated squarely inside the marriage window
    getting the two-value fallback instead of the one clean answer the dates
    actually support.)
  - Any item whose period can't be cleanly resolved this way (missing item
    date, missing dateMarried, or missing dateSeparated when the item
    postdates the marriage) gets a fallback — not a guess at a single value —
    and is still logged to needs_attorney_review_*.jsonl with the reason, for
    manual follow-up/audit. The fallback differs by side, matching each
    side's original default:
        sole  -> ["Before marriage", "After separation"] (both non-DM options)
        joint -> ["During marriage"] (single value, joint's original default)
    "Through inheritance" is never part of either fallback, for the same
    no-signal reason as above.
  - If dateMarried is missing entirely, every item for that user gets its
    side's fallback (and is logged).
  - If a unified field (e.g. californiaRealEstate[]) is already populated, it
    is skipped entirely by default — never appended to, never overwritten.
    Pass --overwrite to instead recompute every field from the read-only
    joint/sole source data under the current rules and overwrite whatever's
    already there (still gated by --apply; the previous value is preserved
    in the log for rollback). Only used for retroactively correcting
    already-migrated data under a superseded rule (e.g. this 2026-07-26
    change) -- never the default, since it's the one mode that can change an
    already-correct value.
  - The old dateAcquired/dateIncurred field is dropped from the new item
    (it's *replaced* by the period field per the design spec) but the full
    original item is preserved in the log for audit/rollback.

Default is DRY-RUN. Pass --apply to write. Safe to re-run (already-migrated
fields are skipped + logged, not re-written, unless --overwrite is passed).

Connection: reads MONGODB_STAGING_URI / MONGODB_PRODUCTION_URI from env, or
--uri. See revert_migration.py to undo a run from its migration_log.
"""
import argparse, json, os, re, sys
from datetime import datetime, timezone

import pymongo

SCHEMA_BY_ENV = {
    "staging": "66dee37286565b000812bb21",
    "production": "66dec1950af2fa0007b0e36a",
}

# Enum values, NOT the "BM/DM/AS/INH" shorthand from the design doc. Every other
# enum field in the live CA-ALL-FORMS schema (custodyPhysical, taxesStatus,
# disabilityOrigin, ...) uses full human-readable phrases, never letter codes
# -- so acquisitionPeriod/incurredPeriod almost certainly will too. UNCONFIRMED:
# the field doesn't exist in the schema yet (that's Izzy's CSV/schema work,
# still not started as of AS-3683) -- reconcile these literal strings with her
# once she lands it.
DURING_MARRIAGE = "During marriage"
BEFORE_MARRIAGE = "Before marriage"
AFTER_SEPARATION = "After separation"
THROUGH_INHERITANCE = "Through inheritance"  # never assigned by this migration

TYPE_PREFIX_RE = re.compile(r"^(joint|sole)([A-Z].*)$")
PERIOD_FIELD_BY_DATE_FIELD = {"dateAcquired": "acquisitionPeriod", "dateIncurred": "incurredPeriod"}


# Known suffix renames where Izzy's CSV mapping does NOT preserve the
# joint/sole suffix verbatim in the california-prefixed target name.
# Confirmed via the CSV mapping's array-definition rows (2026-07-26):
# jointOtherAssets[]/soleOtherAssets[] -> californiaOtherAsset[] (singular).
# Every other type keeps the suffix unchanged; this is the only known
# exception. Without this override, base_key() silently wrote real converted
# data for 76 production users into a nonexistent "californiaOtherAssets"
# (plural) key the schema/form never reads -- fixed as a one-off rename
# (rename_other_assets_key.py) and now fixed here so it can't recur.
SUFFIX_OVERRIDES = {"OtherAssets": "OtherAsset"}


def base_key(suffix):
    # "california" prefix confirmed from Izzy's actual deployed CSV/schema
    # (californiaRealEstate, californiaSavings, ...) -- not the bare
    # lowercased-suffix name this migration used before that was confirmed.
    return "california" + SUFFIX_OVERRIDES.get(suffix, suffix)


def discover_type_pairs(schema_properties):
    """Introspect joint*/sole* array fields with a dateAcquired/dateIncurred
    item field. Returns {base: {joint_key, sole_key, date_field, period_field}}.
    Bases where joint/sole disagree on which date field they use are dropped
    (logged as a conflict) rather than guessed.

    period_field (the key written on the unified california<base>[] item) is
    schema-driven per base, NOT a fixed rename to acquisitionPeriod/
    incurredPeriod -- confirmed 2026-07-26: ProfitSharing, AccountsReceivable,
    Partnership, Taxes, Loans, CreditCards, OtherDebts never got renamed to
    the new field name at all -- Izzy's schema instead redefines the SAME OLD
    dateAcquired/dateIncurred key in place as the identical Before/During/
    After/Inheritance multiselect. Writing to a new acquisitionPeriod key for
    those (the original assumption) orphaned real migrated data under a key
    the form never reads. So for each base, check the target's OWN item
    definition:
      1. If it already defines the NEW name (acquisitionPeriod/
         incurredPeriod) as an array -- use that (the common rename case).
      2. Else if it still uses the OLD date-field name but that field's type
         is ALREADY an array -- write the period value into that same key.
      3. Else (schema hasn't caught up at all yet) fall back to the rename
         convention; that data stays orphaned until schema catches up, same
         as before -- not a regression, just unresolved on Izzy's side.
    """
    found = {}
    for name, spec in schema_properties.items():
        m = TYPE_PREFIX_RE.match(name)
        if not m or not isinstance(spec, dict) or spec.get("type") != "array":
            continue
        item_props = (spec.get("items") or {}).get("properties") or {}
        date_field = "dateAcquired" if "dateAcquired" in item_props else (
            "dateIncurred" if "dateIncurred" in item_props else None)
        if not date_field:
            continue
        found[(m.group(1), base_key(m.group(2)))] = (name, date_field)

    pairs, conflicts = {}, []
    for (prefix, base), (name, date_field) in found.items():
        entry = pairs.setdefault(base, {"joint_key": None, "sole_key": None, "date_field": date_field})
        if entry["date_field"] != date_field:
            conflicts.append(base)
        entry[f"{prefix}_key"] = name

    def _is_period_array(prop):
        return isinstance(prop, dict) and prop.get("type") == "array"

    for base, entry in pairs.items():
        entry["conflict"] = base in conflicts
        if entry["conflict"]:
            continue
        new_period_name = PERIOD_FIELD_BY_DATE_FIELD[entry["date_field"]]
        target_item_props = ((schema_properties.get(base) or {}).get("items") or {}).get("properties") or {}
        if _is_period_array(target_item_props.get(new_period_name)):
            entry["period_field"] = new_period_name
        elif _is_period_array(target_item_props.get(entry["date_field"])):
            entry["period_field"] = entry["date_field"]
        else:
            entry["period_field"] = new_period_name  # schema not caught up -- unchanged fallback
    return {b: e for b, e in pairs.items() if not e["conflict"]}


def nz(v):
    return v is not None and not (isinstance(v, str) and v.strip() == "")


def parse_date(s):
    if not nz(s):
        return None
    try:
        return datetime.strptime(str(s)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


# Fallback for a sole item whose period can't be cleanly resolved from dates:
# both non-DM options, never a guess at a single one, never INH (no signal).
FALLBACK_SOLE_PERIODS = [BEFORE_MARRIAGE, AFTER_SEPARATION]

# Fallback for a joint item whose period can't be cleanly resolved from dates
# (2026-07-26 rule change -- joint items used to always get DURING_MARRIAGE
# unconditionally with no date check at all; confirmed via a real production
# record that this produced an incorrect classification for a joint checking
# account dated 24 years after separation). Joint items are now
# date-classified exactly like sole items, just with DURING_MARRIAGE as their
# own fallback instead of sole's BM/AS -- so a joint item landing outside the
# marriage window still gets the sensible answer, and only genuinely
# unresolvable cases (missing dates) fall back to DM, matching the original
# "joint defaults to during marriage" intent.
FALLBACK_JOINT_PERIODS = [DURING_MARRIAGE]

# (joint_key, sole_key, target_key) for the boolean *Question gate fields --
# from the confirmed CSV mapping ("CA FL 160 Update_Migration - Migration.csv").
# Joint-only bases (TaxRefund, Cash, Taxes) are excluded -- there's no sole
# side to OR against, so they're direct-copy candidates, not this migration's
# job. Household is joint-only too and already handled by migrate_household.py.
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


def classify_item(item_date, date_married, date_separated, fallback):
    """Returns (periods_list, reason_or_None). Never includes THROUGH_INHERITANCE.
    A clean date match returns a single-element list with no reason; anything
    genuinely unresolvable (a missing date, not an in-range one) returns the
    caller's fallback plus the reason it fell back, so the item still gets
    logged to needs_attorney_review even though it's no longer left empty.
    Shared by both joint and sole items (2026-07-26) -- joint items used to
    skip this entirely and get an unconditional DURING_MARRIAGE; now they're
    classified the same way, just with FALLBACK_JOINT_PERIODS instead of
    FALLBACK_SOLE_PERIODS for the missing-date cases.

    An item date landing between dateMarried and dateSeparated used to be
    treated as "ambiguous_within_marriage_window" and given the fallback
    instead of a direct answer (retired 2026-07-26) -- but with all three
    dates present, that's the one case where the math is completely
    unambiguous: it's during the marriage, full stop. The fallback is for
    when the date data itself is missing, not for a clean in-range date."""
    if item_date is None:
        return fallback, "missing_item_date"
    if date_married is None:
        return fallback, "missing_dateMarried"
    if item_date < date_married:
        return [BEFORE_MARRIAGE], None
    if date_separated is None:
        return fallback, "missing_dateSeparated_boundary_unknown"
    if item_date > date_separated:
        return [AFTER_SEPARATION], None
    return [DURING_MARRIAGE], None


def strip_date_field(item, date_field):
    return {k: v for k, v in item.items() if k != date_field}


def entries_by_key(group, schema_id):
    out = {}
    for e in group.get("dataPoints", []):
        if e.get("dataSchemaId") == schema_id:
            out[e["key"]] = e
    return out


def build_unified_items(joint_entry, sole_entry, date_field, period_field, date_married, date_separated):
    """Returns (items, flags) — flags is a list of {item, reason, fallbackPeriod, side}
    for anything migrated via the fallback rather than a clean date match."""
    items, flags = [], []
    for it in (joint_entry.get("value") or []) if joint_entry else []:
        if not isinstance(it, dict):
            continue
        item_date = parse_date(it.get(date_field))
        periods, reason = classify_item(item_date, date_married, date_separated, FALLBACK_JOINT_PERIODS)
        new_it = strip_date_field(it, date_field)
        new_it[period_field] = periods
        items.append(new_it)
        if reason:
            flags.append({"item": it, "reason": reason, "fallbackPeriod": periods, "side": "joint"})
    for it in (sole_entry.get("value") or []) if sole_entry else []:
        if not isinstance(it, dict):
            continue
        item_date = parse_date(it.get(date_field))
        periods, reason = classify_item(item_date, date_married, date_separated, FALLBACK_SOLE_PERIODS)
        new_it = strip_date_field(it, date_field)
        new_it[period_field] = periods
        items.append(new_it)
        if reason:
            flags.append({"item": it, "reason": reason, "fallbackPeriod": periods, "side": "sole"})
    return items, flags


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", choices=["staging", "production"], default="staging")
    ap.add_argument("--uri", help="override mongo URI")
    ap.add_argument("--apply", action="store_true", help="actually write (default: dry-run)")
    ap.add_argument("--overwrite", action="store_true",
                     help="recompute already-populated array fields from source and overwrite them "
                          "(default: skip already-populated fields, never overwrite). Does not affect "
                          "the boolean *Question fields, which are always skip-if-populated.")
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
    log_path = os.path.join(args.out_dir, f"migration_log_{args.env}_{stamp}.jsonl")
    review_path = os.path.join(args.out_dir, f"needs_attorney_review_{args.env}_{stamp}.jsonl")
    skip_pop_path = os.path.join(args.out_dir, f"skipped_already_populated_{args.env}_{stamp}.jsonl")
    question_log_path = os.path.join(args.out_dir, f"migration_log_boolean_question_{args.env}_{stamp}.jsonl")

    cl = pymongo.MongoClient(uri, serverSelectionTimeoutMS=20000)
    db = cl["data-collection"]

    # Discovery runs off the shared Docoloco Schema's $defs, not any single
    # form's own inlined properties -- a form can be mid-revert/mid-deploy at
    # any given moment (as CA-ALL-FORMS was, 2026-07-26: reverted to old
    # joint/sole, no california* properties at all on that form right then),
    # while $defs is the stable superset every form's CSV merge reads from
    # and writes back to, and independently carries both the joint/sole
    # source fields and the california target fields regardless of which
    # forms currently inline them.
    schema_doc = db.dataschemas.find_one({"key": "Docoloco Schema"})
    if not schema_doc:
        sys.exit(f"Docoloco Schema not found in {args.env}")
    defs = json.loads(schema_doc["dataSchema"]).get("$defs", {})
    pairs = discover_type_pairs(defs)
    print(f"discovered {len(pairs)} joint/sole type pairs: {sorted(pairs)}\n")

    all_source_keys = set()
    for e in pairs.values():
        if e["joint_key"]:
            all_source_keys.add(e["joint_key"])
        if e["sole_key"]:
            all_source_keys.add(e["sole_key"])
    for joint_q_key, sole_q_key, _ in QUESTION_PAIRS:
        all_source_keys.add(joint_q_key)
        all_source_keys.add(sole_q_key)

    col = db.datapoints
    q = {"dataPoints.dataPoints": {"$elemMatch": {"key": {"$in": sorted(all_source_keys)}, "dataSchemaId": schema_id}}}
    if args.user:
        q["userId"] = args.user

    stats = dict(scanned=0, complex_skipped=0, types_created=0, types_filled=0,
                 types_overwritten=0, types_unchanged_by_overwrite=0,
                 types_skipped_populated=0, types_skipped_no_data=0,
                 items_migrated=0, items_flagged=0, errors=0,
                 question_created=0, question_filled=0, question_skipped_populated=0,
                 question_skipped_no_data=0, question_result_true=0,
                 question_result_false=0, question_errors=0)

    logf = open(log_path, "w")
    reviewf = open(review_path, "w")
    skipf = open(skip_pop_path, "w")
    question_logf = open(question_log_path, "w")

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
            date_married = parse_date(entries["dateMarried"]["value"]) if "dateMarried" in entries else None
            date_separated = parse_date(entries["dateSeparated"]["value"]) if "dateSeparated" in entries else None

            for base, spec in sorted(pairs.items()):
                joint_entry = entries.get(spec["joint_key"]) if spec["joint_key"] else None
                sole_entry = entries.get(spec["sole_key"]) if spec["sole_key"] else None
                unified_entry = entries.get(base)
                rec = {"userId": uid, "env": args.env, "type": base}

                already_populated = (unified_entry is not None and nz(unified_entry.get("value"))
                                      and unified_entry["value"])
                if already_populated and not args.overwrite:
                    stats["types_skipped_populated"] += 1
                    rec.update(action="skipped", reason="already_populated",
                               existing=unified_entry.get("value"))
                    skipf.write(json.dumps(rec, default=str) + "\n")
                    logf.write(json.dumps(rec, default=str) + "\n")
                    continue

                items, flags = build_unified_items(
                    joint_entry, sole_entry, spec["date_field"], spec["period_field"],
                    date_married, date_separated)
                if not items:
                    stats["types_skipped_no_data"] += 1
                    rec.update(action="skipped", reason="no_source_data")
                    logf.write(json.dumps(rec, default=str) + "\n")
                    continue

                if already_populated:
                    if items == unified_entry.get("value"):
                        stats["types_unchanged_by_overwrite"] += 1
                        rec.update(action="skipped", reason="overwrite_no_change", existing=unified_entry.get("value"))
                        logf.write(json.dumps(rec, default=str) + "\n")
                        continue
                    action = "overwritten"
                    rec["previousValue"] = unified_entry.get("value")
                else:
                    action = "filled" if unified_entry is not None else "created"
                rec.update(action=action, newValue=items, nItems=len(items),
                           nFlagged=len(flags), dateMarried=entries.get("dateMarried", {}).get("value"),
                           dateSeparated=entries.get("dateSeparated", {}).get("value"))

                if args.apply:
                    try:
                        if unified_entry is not None:
                            col.update_one(
                                {"_id": doc["_id"]},
                                {"$set": {"dataPoints.$[g].dataPoints.$[e].value": items,
                                          "dataPoints.$[g].dataPoints.$[e].updatedAt": now}},
                                array_filters=[{"g.dataSchemaId": schema_id},
                                               {"e.key": base, "e.dataSchemaId": schema_id}])
                        else:
                            origin = joint_entry or sole_entry
                            new_entry = {
                                "key": base, "value": items, "type": "array",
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

                stats[f"types_{action}"] += 1
                stats["items_migrated"] += len(items)
                stats["items_flagged"] += len(flags)
                logf.write(json.dumps(rec, default=str) + "\n")
                for f in flags:
                    reviewf.write(json.dumps({"userId": uid, "type": base, **f}, default=str) + "\n")

            # --- boolean *Question fields (OR merge) ---
            for joint_q_key, sole_q_key, target_q_key in QUESTION_PAIRS:
                joint_q_entry = entries.get(joint_q_key)
                sole_q_entry = entries.get(sole_q_key)
                target_q_entry = entries.get(target_q_key)
                qrec = {"userId": uid, "env": args.env, "target": target_q_key}

                if target_q_entry is not None and target_q_entry.get("value") is not None:
                    stats["question_skipped_populated"] += 1
                    qrec.update(action="skipped", reason="already_populated", existing=target_q_entry.get("value"))
                    question_logf.write(json.dumps(qrec, default=str) + "\n")
                    continue

                joint_q_val = joint_q_entry.get("value") if joint_q_entry is not None else None
                sole_q_val = sole_q_entry.get("value") if sole_q_entry is not None else None
                if joint_q_val is None and sole_q_val is None:
                    stats["question_skipped_no_data"] += 1
                    qrec.update(action="skipped", reason="no_source_data")
                    question_logf.write(json.dumps(qrec, default=str) + "\n")
                    continue

                q_result = bool(joint_q_val) or bool(sole_q_val)
                q_action = "filled" if target_q_entry is not None else "created"
                qrec.update(action=q_action, jointValue=joint_q_val, soleValue=sole_q_val, newValue=q_result)

                if args.apply:
                    try:
                        if target_q_entry is not None:
                            col.update_one(
                                {"_id": doc["_id"]},
                                {"$set": {"dataPoints.$[g].dataPoints.$[e].value": q_result,
                                          "dataPoints.$[g].dataPoints.$[e].updatedAt": now}},
                                array_filters=[{"g.dataSchemaId": schema_id},
                                               {"e.key": target_q_key, "e.dataSchemaId": schema_id}])
                        else:
                            q_origin = joint_q_entry or sole_q_entry
                            new_q_entry = {
                                "key": target_q_key, "value": q_result, "type": "boolean",
                                "contextType": q_origin.get("contextType"),
                                "contextId": q_origin.get("contextId"),
                                "dataSchemaId": schema_id,
                                "source": q_origin.get("source", {"type": "SYSTEM"}),
                                "createdAt": now, "updatedAt": now,
                            }
                            col.update_one(
                                {"_id": doc["_id"]},
                                {"$push": {"dataPoints.$[g].dataPoints": new_q_entry}},
                                array_filters=[{"g.dataSchemaId": schema_id}])
                    except Exception as ex:
                        stats["question_errors"] += 1
                        qrec.update(action="error", error=str(ex))
                        question_logf.write(json.dumps(qrec, default=str) + "\n")
                        continue

                stats[f"question_{q_action}"] += 1
                stats["question_result_true" if q_result else "question_result_false"] += 1
                question_logf.write(json.dumps(qrec, default=str) + "\n")
    finally:
        cursor.close()
        logf.close(); reviewf.close(); skipf.close(); question_logf.close()

    print(f"=== AS-3683 migration [{mode}] env={args.env} schema={schema_id} ===")
    for k, v in stats.items():
        print(f"  {k}: {v}")
    print(f"\nlogs:\n  {log_path}\n  {review_path}\n  {skip_pop_path}\n  {question_log_path}")
    if not args.apply:
        print("\nDRY-RUN only — no writes. Re-run with --apply to migrate.")


if __name__ == "__main__":
    main()
