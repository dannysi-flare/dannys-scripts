#!/usr/bin/env python3
"""Clone the 16 CA/FL divorce packages from production into staging.

Staging has none of them -- it only carries the TX family -- so the installments work
cannot simply be re-run there. This builds the prerequisites:

  1. the shared service milestones staging is missing
  2. the 16 package service types, with milestone ids remapped prod -> staging

Installments are NOT written here. Once this has run, the packages exist in staging and
ca_fl_package_installments.py --env staging does the rest, resolving them by serviceCode.

Dry run by default.

    export VINNY_API_KEY=...            # prod, to read from
    export VINNY_STAGING_API_KEY=...    # staging, to write to
    ./mirror_to_staging.py
    ./mirror_to_staging.py --apply
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

from ca_fl_package_installments import (
    MODIFIER_ID,
    PACKAGES,
    PROD_HOST,
    STAGING_HOST,
    Catalog,
)

# Fields the catalog owns. Sending them back on a create either errors or pins a version.
STRIP = {
    "serviceTypeId", "versionId", "_id", "id", "__v",
    "createdAt", "updatedAt", "createdOn", "updatedOn",
    "installments",          # written later, keys must be staging SKU ids
    "isLatestVersion", "publishedAt", "modifierId",
}


def milestone_index(cat):
    """name -> id, for whichever environment `cat` points at."""
    res = cat.get("/catalog/service-milestones", params={"limit": 500})
    items = res if isinstance(res, list) else (res.get("results") or res.get("items") or [])
    return {m.get("name"): str(m.get("_id") or m.get("id")) for m in items}, items


def clone_body(src, ms_map, modifier):
    """Prod service type -> staging create body."""
    body = {k: v for k, v in src.items() if k not in STRIP}
    body["modifierId"] = modifier
    body.setdefault("metadata", {})
    body["metadata"] = {**body["metadata"], "createdById": modifier, "status": "INACTIVE"}

    remapped = []
    for e in body.get("serviceMilestonesList") or []:
        e = dict(e)
        name = e.pop("_name")
        e["serviceMilestoneId"] = ms_map[name]
        remapped.append(e)
    if remapped:
        body["serviceMilestonesList"] = remapped
    return body


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--only", help="comma-separated service codes")
    ap.add_argument("--skip-milestones", action="store_true")
    args = ap.parse_args()

    prod_key = os.environ.get("VINNY_API_KEY")
    stg_key = os.environ.get("VINNY_STAGING_API_KEY")
    if not prod_key or not stg_key:
        sys.exit("need VINNY_API_KEY (prod, read) and VINNY_STAGING_API_KEY (staging, write)")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            f"mirror_log_staging_{stamp}.jsonl")
    log = open(log_path, "a") if args.apply else open(os.devnull, "w")
    prod = Catalog(PROD_HOST, prod_key, False, open(os.devnull, "w"))   # read-only
    stg = Catalog(STAGING_HOST, stg_key, args.apply, log)
    modifier = MODIFIER_ID["staging"]

    packages = PACKAGES
    if args.only:
        want = {c.strip() for c in args.only.split(",")}
        packages = [p for p in packages if p["code"] in want]

    prod_ms_by_id = {v: k for k, v in milestone_index(prod)[0].items()}
    stg_ms, _ = milestone_index(stg)

    print(f"apply={args.apply}  packages={len(packages)}")
    if args.apply:
        print(f"log: {log_path}")
    print()

    # --- what each package needs, and what staging is missing
    sources, needed = {}, {}
    for p in packages:
        src = prod.service_type(p["service_type_id"])
        for e in src.get("serviceMilestonesList") or []:
            name = prod_ms_by_id.get(str(e.get("serviceMilestoneId")))
            if name is None:
                sys.exit(f"{p['code']}: milestone {e.get('serviceMilestoneId')} unknown in prod")
            e["_name"] = name          # carried through clone_body, popped there
            needed.setdefault(name, []).append(p["code"])
        sources[p["code"]] = src

    missing = sorted(n for n in needed if n not in stg_ms)
    print(f"milestones used: {len(needed)}   missing in staging: {len(missing)}")
    for n in missing:
        print(f"    MISSING  {n}   ({len(needed[n])} packages)")
    print()

    if missing and not args.skip_milestones:
        prod_ms_full = {m.get("name"): m for m in milestone_index(prod)[1]}
        for name in missing:
            src = prod_ms_full[name]
            # These four carry no defaultSteps in prod, and the validator rejects an
            # empty array ("last step should have 100% completion"). Omit it entirely.
            # Harmless here: service-level steps always win and the packages set them.
            body = {"name": name}
            if src.get("defaultSteps"):
                body["defaultSteps"] = src["defaultSteps"]
            for opt in ("description", "clientFacing", "isProofRequired"):
                if src.get(opt) is not None:
                    body[opt] = src[opt]
            created = stg.write("POST", "/catalog/service-milestones", body, f"milestone {name}")
            stg_ms[name] = str((created or {}).get("id") or (created or {}).get("_id") or f"<new {name}>")
            print(f"    created milestone  {name}  {stg_ms[name]}")
        print()
    elif missing:
        sys.exit("staging is missing milestones; drop --skip-milestones to create them")

    # --- the packages
    done, skipped = 0, 0
    for p in packages:
        code = p["code"]
        existing = stg.find_by_code(code)
        if existing:
            print(f"{code}  exists in staging  {existing['serviceTypeId']}  -- skipped")
            skipped += 1
            continue
        src = sources[code]
        body = clone_body(src, stg_ms, modifier)
        created = stg.write("POST", "/catalog/services", body, f"clone {code}")
        sid = (created or {}).get("serviceTypeId", f"<new {code}>")
        print(f"{code}  {src['serviceTypeName']}")
        print(f"    created {sid}  price={(body.get('pricing') or {}).get('price')}"
              f"  milestones={len(body.get('serviceMilestonesList') or [])}"
              f"  states={list((body.get('stateInfo') or {}).keys())}")
        done += 1

    print()
    print(f"{'APPLIED' if args.apply else 'DRY RUN'} — {done} cloned, {skipped} already present")
    if done and args.apply:
        print("\nNext: ./ca_fl_package_installments.py --env staging --apply")


if __name__ == "__main__":
    main()
