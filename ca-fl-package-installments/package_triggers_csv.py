#!/usr/bin/env python3
"""Dump every live Divorce PACKAGE (TX/FL/CA) and what opens each of its installments.

One row per installment. An installment with no trigger is charged at sale -- that is
the model, not a gap (`installments[].triggers[]`, first to fire wins).

    VINNY_API_KEY=... ./package_triggers_csv.py --out ~/Downloads/divorce-package-triggers.csv
"""
import argparse
import csv
import os
import sys

import requests

HOSTS = {
    "production": "https://api.platform.flaretechnologies.com",
    "staging": "https://api.artemis.flaretechnologies.com",
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", choices=list(HOSTS), default="production")
    ap.add_argument("--out", required=True)
    ap.add_argument("--include-inactive", action="store_true")
    ap.add_argument("--pivot",
                    help="one row per package instead: state, package, and what opens each of these "
                         "installment numbers, e.g. --pivot 2,3. NA where the package has no such installment")
    args = ap.parse_args()

    key = os.environ.get("VINNY_API_KEY")
    if not key:
        sys.exit("VINNY_API_KEY not set")
    s = requests.Session()
    s.headers["x-api-key"] = key
    host = HOSTS[args.env]

    def get(path, **params):
        r = s.get(f"{host}{path}", params=params, timeout=60)
        r.raise_for_status()
        return r.json()

    milestones = {m["id"]: m["name"] for m in get("/catalog/service-milestones", limit=500)}

    packages = [
        x
        for x in get("/catalog/services/list", searchTerm="Divorce Package", limit=200)["results"]
        if "PACKAGE" in (x.get("properties") or [])
        and (args.include_inactive or x["metadata"]["status"] == "ACTIVE")
    ]

    rows = []
    for st in sorted(packages, key=lambda x: x["serviceCode"]):
        # the package's own milestone list -- a trigger naming anything else never fires
        own = {e.get("serviceMilestoneId"): [p.get("name") for p in (e.get("steps") or [])]
               for e in (st.get("serviceMilestonesList") or [])}
        state = ", ".join((st.get("stateInfo") or {}).keys())
        insts = st.get("installments") or []
        for idx, inst in enumerate(insts):
            trigs = inst.get("triggers") or []
            parts, dead = [], []
            for t in trigs:
                mid = t.get("serviceMilestoneId")
                name = milestones.get(mid, f"<unknown {mid}>")
                step = t.get("stepName") or ""
                parts.append(f"{name} / {step} +{t.get('nscDelayDays', 0)}d")
                if mid not in own:
                    dead.append(f"{name}: not on this package")
                elif step and step not in own[mid]:
                    dead.append(f"{name}: no step '{step}' (has {own[mid]})")
            rows.append(
                {
                    "state": state,
                    "service_code": st["serviceCode"],
                    "package": st["serviceTypeName"],
                    "status": st["metadata"]["status"],
                    "package_price": (st.get("pricing") or {}).get("price"),
                    "installments": len(insts),
                    "installment_no": idx + 1,
                    "display_name": (inst.get("content") or {}).get("displayName"),
                    "tagline": (inst.get("content") or {}).get("tagline"),
                    "amount": inst.get("amount"),
                    "opens_on": " OR ".join(parts) if parts else "at sale (no triggers)",
                    "trigger_count": len(trigs),
                    "dead_triggers": "; ".join(dead),
                    "service_type_id": st["serviceTypeId"],
                    "version": st["versionId"],
                }
            )

    if args.pivot:
        nums = [int(n) for n in args.pivot.split(",")]
        by_code = {}
        for r in rows:
            by_code.setdefault(r["service_code"], {})[r["installment_no"]] = r
        rows = [
            {"state": v[min(v)]["state"], "package": v[min(v)]["package"],
             **{f"opens_installment_{n}": v[n]["opens_on"] if n in v else "NA" for n in nums}}
            for v in by_code.values()
        ]

    out = os.path.expanduser(args.out)
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    print(out)
    print(f"packages: {len(packages)}  rows: {len(rows)}")
    if args.pivot:
        return
    bad = [r for r in rows if r["dead_triggers"]]
    print(f"dead triggers: {len(bad) or 'none'}")
    for r in bad:
        print("  ", r["service_code"], r["installment_no"], r["dead_triggers"])
    orphan = [r for r in rows if r["installment_no"] > 1 and r["trigger_count"] == 0]
    print(f"installments past the first charging at sale: {len(orphan) or 'none'}")
    for r in orphan:
        print("  ", r["service_code"], r["installment_no"])


if __name__ == "__main__":
    main()
