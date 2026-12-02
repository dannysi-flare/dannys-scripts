#!/usr/bin/env python3
"""Move the drafts of the 32 CAT-27 packages from the roots to their phase-1 scopes (prod, 2026-11-29).

At sale the root expands to its scopes, and data-requests-ms reads drafts only from scopes, so drafts on
a root are never created. Each package's resources go on the first REQUIRED scope of phase 1 (the
"carrier"). Packages that share a carrier but have other drafts get a copy of the carrier, and a copy of
phase 1 when phase 1 is shared. Then the roots lose the copied resources. Dry run by default.

    python3 fix_drafts.py --env prod [--apply]
"""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import migrate_packages as mp
from migrate_packages import bp, short

HERE = Path(__file__).parent
BUILD = HERE / "outputs" / "prod_20261129T095541Z.json"


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--env", choices=bp.ENVS, default="staging")
    a = ap.parse_args()
    bp.ENV = a.env
    vars(bp).update(bp.ENVS[a.env])
    plan = json.loads((HERE / "data" / "plan.json").read_text())
    dump = json.loads((HERE / "data" / "prod32.json").read_text())
    build = json.loads(BUILD.read_text())
    ids = {**build["created"]["scopes"], **build["created"]["phases"]}
    posted = {e["body"]["serviceCode"]: e["body"] for e in build["log"] if e["method"] == "POST"}
    res = {p["serviceCode"]: mp.plain(p.get("serviceResources") or []) for p in dump["packages"]}
    log = []
    api = bp.Api(a.apply, log)
    print(f"env={bp.ENV} base={bp.BASE} apply={a.apply}")

    # carrier scope and draft set per root
    rows = []
    for r in plan["roots"]:
        p1 = r["phases"][0]
        carrier = next(e[0] for e in plan["phases"][p1]["entries"] if e[1] == "REQUIRED")
        rows.append({"root": r, "p1": p1, "carrier": carrier, "res": res[r["old"]],
                     "rkey": tuple(sorted(x["resourceKey"] for x in res[r["old"]]))})

    def users(rs):
        return "/".join(short(x["root"]["old"]) for x in rs)

    # 1. one carrier scope per (carrier, draft set)
    carrier_of = {}  # (carrier code, rkey) -> (code, id)
    for code in dict.fromkeys(x["carrier"] for x in rows):
        sets = list(dict.fromkeys(x["rkey"] for x in rows if x["carrier"] == code))
        for n, rkey in enumerate(sets, 1):
            members = [x for x in rows if x["carrier"] == code and x["rkey"] == rkey]
            name = f"{posted[code]['serviceTypeName']} {users(members)}"
            if n == 1:
                sid = ids[code]
                api.patch(f"/catalog/services/{sid}", {"modifierId": bp.DANNY, "serviceTypeName": name})
                new_code = code
            else:
                new_code = f"{code}-D{n}"
                sid = api.post("/catalog/services", dict(posted[code], serviceCode=new_code,
                                                         serviceTypeName=name))["serviceTypeId"]
            carrier_of[(code, rkey)] = (new_code, sid)
            r0 = members[0]["res"]
            if a.apply:
                have = api.get(f"/catalog/services/{sid}").get("serviceResources") or []
                add = [x for x in r0 if x["resourceKey"] not in {h["resourceKey"] for h in have}]
                if add:
                    api.write("PUT", f"/catalog/services/{sid}/resources",
                              {"modifierId": bp.DANNY, "serviceResources": have + add})
            print(f"  carrier {new_code:44} {sid}  {len(r0):>2} resources  {users(members)}")

    # 2. phase 1 per (phase 1, carrier); the first group keeps the existing phase
    new_p1 = {}  # root code -> phase-1 id it must use
    for p1 in dict.fromkeys(x["p1"] for x in rows):
        groups = {}
        for x in (x for x in rows if x["p1"] == p1):
            groups.setdefault(carrier_of[(x["carrier"], x["rkey"])], []).append(x)
        for n, ((ccode, cid), members) in enumerate(groups.items(), 1):
            body = posted[p1]
            comp = [dict(e, serviceTypeId=cid) if e["serviceTypeId"] == ids[members[0]["carrier"]] else e
                    for e in body["composition"]]
            name = body["serviceTypeName"].rsplit(" ", 1)[0] + " " + users(members)
            if n == 1:
                pid = ids[p1]
                api.patch(f"/catalog/services/{pid}", {"modifierId": bp.DANNY, "serviceTypeName": name,
                                                       "composition": comp})
                pcode = p1
            else:
                pcode = f"{p1}-D{n}"
                pid = api.post("/catalog/services", dict(body, serviceCode=pcode, serviceTypeName=name,
                                                         composition=comp))["serviceTypeId"]
            for x in members:
                new_p1[x["root"]["code"]] = pid
            print(f"  phase1  {pcode:44} {pid}  carrier {ccode}  {users(members)}")

    # 3. roots: point at their phase 1, drop the copied resources
    for x in rows:
        rid = build["created"]["packages"][x["root"]["code"]]["root"]
        if a.apply:
            live = api.get(f"/catalog/services/{rid}")
            comp = live["composition"]
            if comp[0]["serviceTypeId"] != new_p1[x["root"]["code"]]:
                api.patch(f"/catalog/services/{rid}", {"modifierId": bp.DANNY, "composition":
                                                       [dict(comp[0], serviceTypeId=new_p1[x["root"]["code"]])] + comp[1:]})
            if live.get("serviceResources"):
                api.write("PUT", f"/catalog/services/{rid}/resources", {"modifierId": bp.DANNY, "serviceResources": []})
        print(f"  root    {x['root']['code']:44} {rid}  phase1 {new_p1[x['root']['code']]}")

    if a.apply:
        out = HERE / "outputs" / f"{bp.ENV}_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}_fix_drafts.json"
        out.write_text(json.dumps({"carriers": {f"{k[0]}|{','.join(k[1])}": v for k, v in carrier_of.items()},
                                   "phase1": new_p1, "log": log}, indent=1))
        print(f"wrote {out}")


if __name__ == "__main__":
    main()
