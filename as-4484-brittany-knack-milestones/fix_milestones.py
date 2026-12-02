#!/usr/bin/env python3
"""
AS-4484 - Bring a production service's milestones in line with the mutually-exclusive model.

The OR between milestones (Petition vs Petition & Temp order drafting, Final Decree vs Default,
Filing with waiver vs Filing & serving) exists only in the miranda attorney app, as a hardcoded
per-environment id map in apps/attorney/.../service-milestones/utils/milestone.consts.ts. The
catalog could not express it. vinny PR #7746 (squashed dfbd7e554, live in prod since
2026-09-16 08:38 UTC) adds `isRelevantByDefault` so it can express the *default state* half.

For each --service this does two writes:

1. catalog.servicescatalog, on the exact version the service PINS - set
   `isRelevantByDefault: false` on the four milestones that should start unchecked, and make
   Final Decree optional (miranda's active-milestone-card.tsx sets
   `disabled={disabled || !milestoneItem.isOptional}`, so a non-optional milestone's checkbox
   cannot be touched and the decree switch is one-directional until it is).

   Edits the pinned version IN PLACE rather than adding a new one: services read the version
   they pin, so a new version fixes nobody. See the second brain's
   backfill-shape-under-version-pinning. Several services can share a version - it is fixed once.

   Written over the driver rather than
   PATCH /catalog/services/:serviceTypeId/versions/:versionId/milestones because that endpoint
   is functionally a $set here (its own docstring warns it does NOT sync with services-ms and
   creates no version), so there is no sync side effect to preserve. REST would add
   IsPortionSum100 validation; this script checks the portion sum itself instead.

2. services.services - merge progress.milestones to what buildInitialServiceProgress would
   produce against the corrected catalog. Existing entries are NEVER overwritten, which is what
   preserves a waiver answer the client has already given.

Pair roles: Petition and Final Decree are the primaries and stay relevant. Petition & Temp order
drafting and Default are the alternatives. The waiver pair has no primary - both start off until
the client answers, matching what the attorney gateway's AUTOPILOT_*_MILESTONE_ID fallback
already derives.

BEFORE RUNNING on a new SKU, check catalog.installments[].triggers[] (ARRAY, plural - a query
written against a singular `trigger` silently reports "no triggers"). Nulling a milestone an
installment hangs off strands the charge forever: work done, client never billed, nothing errors.
Every installment must keep a trigger on a milestone that stays on, or have one trigger per
branch of a pair. This script prints the audit and refuses without --installments-checked.

Default is DRY-RUN. Pass --apply to write. Prior state is logged for revert_fix.py.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

import pymongo
from bson import ObjectId

# VINNY_MARBLE_SUPPORT_ID, the systemUserId services-ms seeds progress with.
SYSTEM_USER_ID = "668d51df8a63d40008c63c35"

# Production milestone ids. Staging ids differ - never copy these between environments.
STARTS_NOT_RELEVANT = {
    "6aa140f7346909440ea34a88": "Petition & Temp order drafting",
    "6aa1411a2a50788f8d266064": "Default",
    "69668dbe279c583aa7272397": "Filing with waiver of service",
    "69668e12279c583aa7272ba0": "Filing & serving",
}
MAKE_OPTIONAL = {"68c15b161f2f3b0007f8f1fa": "Final Decree"}

# The alternative each primary can be switched to. No alternative present -> leave it mandatory.
COUNTERPART_OF_PRIMARY = {"68c15b161f2f3b0007f8f1fa": "6aa1411a2a50788f8d266064"}  # Final Decree -> Default

# The mutually-exclusive pairs, mirroring miranda's MILESTONE_PAIRS_PROD. Being "off by default" is
# not terminal for a pair member: exactly one half gets switched on, by the client's waiver answer
# (updateServiceMilestonesFromWaiverSelection / BFM flipToServingMilestone) or by the attorney in
# the app. So an installment carrying a trigger on BOTH halves still fires on whichever branch runs.
PAIRS = {
    "decree": ("68c15b161f2f3b0007f8f1fa", "6aa1411a2a50788f8d266064"),
    "petition": ("68c15afa2ab2f50008511c9d", "6aa140f7346909440ea34a88"),
    "waiver": ("69668dbe279c583aa7272397", "69668e12279c583aa7272ba0"),
}

# enrichProgressWithCatalogMilestones derives null for an absent milestone when the catalog says
# isRelevantByDefault: false, and failing that when the attorney gateway env fallback covers it.
ENV_FALLBACK_NULLED = {"69668dbe279c583aa7272397", "69668e12279c583aa7272ba0"}


def percent_completed(milestones, milestone_list):
    """Port of calculatePercentCompletedOfService - portion-weighted over the FULL catalog list.

    absent or 0 -> portion counts in the denominator, 0 in the numerator
    null        -> excluded from both (not relevant)
    """
    numerator = denominator = 0
    for item in milestone_list:
        entry = milestones.get(str(item["serviceMilestoneId"]))
        pct = entry.get("milestonePercentCompleted") if entry else None
        if entry is None or pct == 0:
            denominator += item["portion"]
        elif pct:
            denominator += item["portion"]
            numerator += pct * item["portion"]
    if denominator == 0:
        return 0
    pct = round(numerator / denominator, 2)
    # Keep an integral result an int - the stored field is an int and this value feeds the data
    # layer; flipping it to a double would be a gratuitous type change.
    return int(pct) if pct == int(pct) else pct


def build_initial_progress(milestone_list, existing, now):
    """Port of buildInitialServiceProgress at the isRelevantByDefault revision (PR #7746)."""
    milestones = dict(existing.get("milestones") or {})
    for item in milestone_list:
        mid = str(item["serviceMilestoneId"])
        if mid in milestones:
            continue  # never overwrite progress that already exists
        starts_not_relevant = bool(item.get("isOptional")) and item.get("isRelevantByDefault") is False
        if item.get("isOptional") and not starts_not_relevant:
            continue  # other optional milestones stay absent
        milestones[mid] = {
            "serviceMilestoneId": ObjectId(mid),
            "milestonePercentCompleted": None if starts_not_relevant else 0,
            "updatedAt": now,
            # ObjectId, not str. The schema is objectIdPropHandler and mongoose casts the string
            # the TS passes; writing raw over pymongo there is no cast, so do it here.
            "updatedBy": ObjectId(SYSTEM_USER_ID),
        }
    return {"percentCompleted": percent_completed(milestones, milestone_list), "milestones": milestones}


# Counterpart of each milestone we would turn off, so we can refuse to turn one off when its
# alternative is not on this service type.
COUNTERPART = {
    "6aa140f7346909440ea34a88": "68c15afa2ab2f50008511c9d",  # Petition & Temp order -> Petition
    "6aa1411a2a50788f8d266064": "68c15b161f2f3b0007f8f1fa",  # Default -> Final Decree
    "69668dbe279c583aa7272397": "69668e12279c583aa7272ba0",  # waiver -> serving
    "69668e12279c583aa7272ba0": "69668dbe279c583aa7272397",  # serving -> waiver
}


def corrected_milestone_list(current):
    """Returns (new list, changes, skipped-lone-halves).

    A milestone is only defaulted off when its counterpart is present on THIS service type. The
    pair map is global but each service type carries an arbitrary subset of it, and turning off a
    lone half leaves the case with no milestone for that stage and nothing to switch back to.
    """
    present = {str(i["serviceMilestoneId"]) for i in current}
    out, changes, lone = [], [], []
    for item in current:
        item = dict(item)
        mid = str(item["serviceMilestoneId"])
        if mid in MAKE_OPTIONAL and item.get("isOptional") is not True:
            # Only worth making optional so the attorney can switch to the alternative. With no
            # counterpart on this service type there is nothing to switch to, and dropping the
            # mandatory flag would just let the stage be turned off with no replacement.
            if COUNTERPART_OF_PRIMARY[mid] not in present:
                lone.append(f"{MAKE_OPTIONAL[mid]} (isOptional flip)")
            else:
                changes.append(f"{MAKE_OPTIONAL[mid]}: isOptional {item.get('isOptional')} -> True")
                item["isOptional"] = True
        if mid in STARTS_NOT_RELEVANT and item.get("isRelevantByDefault") is not False:
            if COUNTERPART[mid] not in present:
                lone.append(STARTS_NOT_RELEVANT[mid])
            else:
                changes.append(f"{STARTS_NOT_RELEVANT[mid]}: isRelevantByDefault -> False")
                item["isRelevantByDefault"] = False
        out.append(item)
    return out, changes, lone


def summarize(milestones, milestone_list, names, indent="      "):
    for item in milestone_list:
        mid = str(item["serviceMilestoneId"])
        entry = milestones.get(mid)
        if entry is None:
            if item.get("isOptional") and item.get("isRelevantByDefault") is False:
                renders = "UNCHECKED (catalog)"
            elif mid in ENV_FALLBACK_NULLED:
                renders = "UNCHECKED (env fallback)"
            else:
                renders = "CHECKED"
            state = f"absent  -> renders {renders}"
        elif entry.get("milestonePercentCompleted") is None:
            state = "null    -> renders UNCHECKED"
        else:
            state = f"{entry['milestonePercentCompleted']:<7} -> renders CHECKED"
        print(f"{indent}{state}  {names.get(mid, mid)}")


def installment_audit(version_doc, names, off_ids):
    """Print each installment's triggers and flag any that could never fire.

    An installment is safe when at least one trigger sits on a milestone that stays on, OR when its
    triggers cover BOTH halves of a mutually-exclusive pair - exactly one of those gets switched on,
    so the charge fires on whichever branch the case takes. Only a trigger set that is entirely off
    with no covered pair is genuinely stranded.
    """
    stranded = []
    for inst in version_doc.get("installments") or []:
        trigs = inst.get("triggers") or []
        if not trigs:
            print(f"      ${inst.get('amount')}: no triggers (charged at sale) - unaffected")
            continue
        trig_ids = {str(t.get("serviceMilestoneId")) for t in trigs}
        desc, live = [], 0
        for t in trigs:
            mid = str(t.get("serviceMilestoneId"))
            goes_off = mid in off_ids
            live += 0 if goes_off else 1
            desc.append(f"{names.get(mid, mid)}/{t.get('stepName', '-')}{' [OFF]' if goes_off else ''}")
        covered = [k for k, (a, b) in PAIRS.items() if a in trig_ids and b in trig_ids]
        if live:
            verdict = "OK - a trigger stays on"
        elif covered:
            verdict = f"OK - covers both halves of the {'/'.join(covered)} pair, one will switch on"
        else:
            verdict = "STRANDED - every trigger off with no pair covering it"
            stranded.append(inst.get("amount"))
        print(f"      ${inst.get('amount')}: {', '.join(desc)}  -> {verdict}")
    return stranded


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--service", action="append", required=True, help="service _id (repeatable)")
    ap.add_argument("--apply", action="store_true", help="write (default is dry-run)")
    ap.add_argument("--allow-non-latest", action="store_true", help="permit editing a pinned version that is no longer latest")
    ap.add_argument("--installments-checked", action="store_true", help="acknowledge the installment audit below")
    ap.add_argument("--uri", default=os.environ.get("MONGODB_PRODUCTION_URI"))
    args = ap.parse_args()
    if not args.uri:
        sys.exit("No URI. Set MONGODB_PRODUCTION_URI or pass --uri.")

    client = pymongo.MongoClient(args.uri)
    catalog, services = client["catalog"], client["services"]
    now = datetime.now(timezone.utc)

    svcs = []
    for sid in args.service:
        s = services["services"].find_one({"_id": ObjectId(sid)})
        if not s:
            sys.exit(f"Service {sid} not found.")
        if s.get("serviceTypeVersionId") is None:
            sys.exit(f"Service {sid} is unpinned (no serviceTypeVersionId) - refusing.")
        svcs.append(s)

    # One catalog write per distinct pinned version, even if several services share it.
    versions = {}
    for s in svcs:
        versions.setdefault((s["serviceTypeId"], s["serviceTypeVersionId"]), None)

    catalog_plan, stranded_any = {}, []
    for (stid, vid) in versions:
        doc = catalog["servicescatalog"].find_one({"serviceTypeId": stid, "versionId": vid})
        if not doc:
            sys.exit(f"No catalog doc for serviceType {stid} v{vid}.")
        latest = catalog["servicescatalog"].find_one({"serviceTypeId": stid}, sort=[("versionId", -1)])
        is_latest = latest and latest.get("versionId") == vid
        if not is_latest and not args.allow_non_latest:
            sys.exit(f"v{vid} is not latest (latest is v{latest['versionId']}). Pass --allow-non-latest to edit it anyway.")
        new_list, changes, lone = corrected_milestone_list(doc["serviceMilestonesList"])
        total = sum(i["portion"] for i in new_list)
        if total != 100:
            sys.exit(f"portion sum is {total}, not 100, on serviceType {stid} v{vid} - refusing.")
        names = {
            str(m["_id"]): m["name"]
            for m in catalog["servicemilestones"].find(
                {"_id": {"$in": [m["serviceMilestoneId"] for m in doc["serviceMilestonesList"]]}}
            )
        }
        off_ids = {str(i["serviceMilestoneId"]) for i in new_list if i.get("isRelevantByDefault") is False}
        print(f"\n=== catalog {doc['serviceTypeName']}  v{vid}{'' if is_latest else '  (NOT LATEST)'}  doc {doc['_id']}")
        print("  changes:" + ("" if changes else " none (already correct)"))
        for c in changes:
            print(f"    {c}")
        for l in lone:
            print(f"    SKIPPED {l}: counterpart not on this service type (lone half - would leave the stage with no milestone)")
        print(f"  portion sum: {total}")
        print("  installment audit:")
        stranded_any += installment_audit(doc, names, off_ids)
        catalog_plan[(stid, vid)] = (doc, new_list, names)

    service_plan = []
    for s in svcs:
        doc, new_list, names = catalog_plan[(s["serviceTypeId"], s["serviceTypeVersionId"])]
        old_progress = s.get("progress") or {}
        new_progress = build_initial_progress(new_list, old_progress, now)
        print(f"\n=== service {s['_id']}  case {s.get('caseId')}  status={s.get('status')}  pins v{s['serviceTypeVersionId']}")
        print("  progress before:" + ("" if old_progress else "  (NO progress subdocument)"))
        summarize(old_progress.get("milestones") or {}, doc["serviceMilestonesList"], names)
        print(f"      percentCompleted: {old_progress.get('percentCompleted', '<none>')}")
        print("  progress after:")
        summarize(new_progress["milestones"], new_list, names)
        print(f"      percentCompleted: {new_progress['percentCompleted']}")
        extra = set(old_progress) - {"milestones", "percentCompleted"}
        if extra:
            print(f"  NOTE other progress keys preserved (leaf-key $set): {sorted(extra)}")
        service_plan.append((s, old_progress, new_progress))

    if stranded_any:
        sys.exit(f"\nREFUSING: installments {stranded_any} would have every trigger on a milestone turned off.")
    if not args.installments_checked:
        print("\nRead the installment audit above, then re-run with --installments-checked.")
        return
    if not args.apply:
        print("\nDRY RUN - nothing written. Re-run with --apply.")
        return

    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    log_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"fix_log_{stamp}.json")
    with open(log_path, "w") as fh:
        json.dump(
            {
                "ranAt": stamp,
                "catalogTargets": [
                    {"catalogDocId": str(doc["_id"]), "priorServiceMilestonesList": json.loads(json.dumps(doc["serviceMilestonesList"], default=str))}
                    for doc, _, _ in catalog_plan.values()
                ],
                "serviceTargets": [
                    {"serviceId": str(s["_id"]), "priorProgress": json.loads(json.dumps(old, default=str))}
                    for s, old, _ in service_plan
                ],
            },
            fh,
            indent=1,
        )
    print(f"\nprior state -> {log_path}")

    for (doc, new_list, _) in catalog_plan.values():
        r = catalog["servicescatalog"].update_one(
            {"_id": doc["_id"], "versionId": doc["versionId"]}, {"$set": {"serviceMilestonesList": new_list}}
        )
        print(f"catalog {doc['_id']} matched={r.matched_count} modified={r.modified_count}")

    for (s, _, new_progress) in service_plan:
        # Leaf keys, not the whole `progress` subdocument - $set on the parent would silently drop
        # siblings such as progress.readyToClose.
        r = services["services"].update_one(
            {"_id": s["_id"]},
            {"$set": {"progress.milestones": new_progress["milestones"], "progress.percentCompleted": new_progress["percentCompleted"]}},
        )
        print(f"service {s['_id']} matched={r.matched_count} modified={r.modified_count}")

    print("\nverify:")
    for (s, _, _) in service_plan:
        doc, new_list, names = catalog_plan[(s["serviceTypeId"], s["serviceTypeVersionId"])]
        cur = services["services"].find_one({"_id": s["_id"]}, {"progress": 1})["progress"]
        print(f"  service {s['_id']}  percentCompleted={cur['percentCompleted']}  keys={sorted(cur.keys())}")
        summarize(cur["milestones"], new_list, names, indent="      ")


if __name__ == "__main__":
    main()
