#!/usr/bin/env python3
"""Flag the duplicate staging packages created on 2026-10-19.

mirror_to_staging.py ran twice. Its "already present" guard used Catalog.find_by_code,
which could never work: the catalog's searchTerm matches serviceTypeName and
legalDescription only, never serviceCode, so the lookup always returned None and the
second run cloned all 16 again.

Service types cannot be deleted (no DELETE route on catalog/services), so the duplicates
are renamed instead. They are already INACTIVE. Pass --ids to target a specific set.
"""
import argparse
import os
import sys
from datetime import datetime, timezone

from ca_fl_package_installments import STAGING_HOST, MODIFIER_ID, Catalog

PREFIX = "[DUPLICATE DO NOT USE] "


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--ids", required=True, help="file of '<serviceCode> <serviceTypeId>' lines")
    args = ap.parse_args()

    key = os.environ.get("VINNY_STAGING_API_KEY")
    if not key:
        sys.exit("need VINNY_STAGING_API_KEY")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"mark_dupes_{stamp}.jsonl")
    log = open(path, "a") if args.apply else open(os.devnull, "w")
    cat = Catalog(STAGING_HOST, key, args.apply, log)

    targets = [l.split() for l in open(args.ids) if l.strip()]
    print(f"apply={args.apply}  targets={len(targets)}")
    done = 0
    for code, sid in targets:
        st = cat.service_type(sid)
        name = st["serviceTypeName"]
        if name.startswith(PREFIX):
            print(f"  {code}  {sid}  already marked")
            continue
        if st["metadata"]["status"] != "INACTIVE":
            print(f"  {code}  {sid}  SKIPPED -- status is {st['metadata']['status']}, not INACTIVE")
            continue
        body = {
            "modifierId": MODIFIER_ID["staging"],
            "serviceTypeName": PREFIX + name,
        }
        cat.write("PATCH", f"/catalog/services/{sid}", body, f"mark dupe {code}")
        print(f"  {code}  {sid}  -> {PREFIX}{name}")
        done += 1
    print(f"\n{'APPLIED' if args.apply else 'DRY RUN'} — {done} marked")


if __name__ == "__main__":
    main()
