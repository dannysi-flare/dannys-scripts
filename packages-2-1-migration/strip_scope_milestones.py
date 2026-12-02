#!/usr/bin/env python3
"""Empty the catalog milestones of every scope under the CAT-27 roots (prod, 2026-11-29).

A package scope has no milestones and no workflow until Aviv's workflow is attached. The old milestone
steps stay in data/plan.json and on the review page. Dry run by default.

    python3 strip_scope_milestones.py --env prod [--apply]
"""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from migrate_packages import bp

HERE = Path(__file__).parent


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--env", choices=bp.ENVS, default="staging")
    a = ap.parse_args()
    bp.ENV = a.env
    vars(bp).update(bp.ENVS[a.env])
    roots = json.loads((HERE / "outputs" / "prod_20261129T095541Z.json").read_text())["created"]["packages"]
    log = []
    api = bp.Api(a.apply, log)
    scopes = {}
    for r in roots.values():
        for e in api.get(f"/catalog/services/{r['root']}")["composition"]:
            for s in api.get(f"/catalog/services/{e['serviceTypeId']}")["composition"]:
                scopes[s["serviceTypeId"]] = None
    print(f"env={bp.ENV} apply={a.apply} scopes={len(scopes)}")
    for sid in scopes:
        live = api.get(f"/catalog/services/{sid}")
        if live.get("workflowTemplateKey"):
            raise SystemExit(f"{live['serviceCode']} has a workflow; not expected")
        api.patch(f"/catalog/services/{sid}", {"modifierId": bp.DANNY, "serviceMilestonesList": []})
        print(f"  {live['serviceCode']:48} {sid}")
    if a.apply:
        out = HERE / "outputs" / f"{bp.ENV}_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}_strip_milestones.json"
        out.write_text(json.dumps({"log": log}, indent=1))
        print(f"wrote {out}")


if __name__ == "__main__":
    main()
