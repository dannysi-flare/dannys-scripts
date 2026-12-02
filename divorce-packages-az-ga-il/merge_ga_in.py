#!/usr/bin/env python3
"""Merge phase 3 into phase 2 for GA INWK/INNK (2 installments, 3900/2500, from the SKU sheet), then open them.

For each package:
  1. Phase 2 gets the phase-3 scopes (required after required, optional after optional), price 2500, and a new
     title. The required weights keep the old 3000/1500 split between the two phases.
  2. The root drops phase 3 (and its trigger), gets weights 61/39, loses the name prefix and goes ACTIVE.
Then the shared phase 3 goes INACTIVE. Dry run by default; --apply writes.

    python3 merge_ga_in.py --env prod [--apply]
"""
import argparse

import build_packages as bp
from build_packages import Api
from build_v2 import phase_weights

ROOTS = ("GAPKG2-INWK-ROOT", "GAPKG2-INNK-ROOT")
PRICES = [3900, 2500]
TITLE = "Disclosure, Settlement & Final Decree"


def merged(p2, p3):
    """Phase-2 composition with the phase-3 scopes; required weights scaled by the old phase prices."""
    a, b = p2["pricing"]["price"], p3["pricing"]["price"]
    have = {str(e["serviceTypeId"]) for e in p2["composition"]}
    extra = [e for e in p3["composition"] if str(e["serviceTypeId"]) not in have]
    req = [dict(e, weight=e["weight"] * a / (a + b)) for e in p2["composition"] if e["selection"] == "REQUIRED"]
    req += [dict(e, weight=e["weight"] * b / (a + b)) for e in extra if e["selection"] == "REQUIRED"]
    for e in req:
        e["weight"] = round(e["weight"])
    req[-1]["weight"] += 100 - sum(e["weight"] for e in req)
    opt = [e for e in p2["composition"] + extra if e["selection"] != "REQUIRED"]
    return req + opt


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--env", choices=bp.ENVS, default="staging")
    args = parser.parse_args()
    bp.ENV = args.env
    vars(bp).update(bp.ENVS[args.env])
    print(f"env={bp.ENV} base={bp.BASE} apply={args.apply}")
    log = []
    api = Api(args.apply, log)
    api.load_existing()
    get = lambda sid: api.get(f"/catalog/services/{sid}")
    codes = lambda comp: [get(e["serviceTypeId"])["serviceCode"] for e in comp]
    roots = {code: get(api.existing[code]) for code in ROOTS}
    p3_ids = {str(r["composition"][2]["serviceTypeId"]) for r in roots.values() if len(r["composition"]) == 3}
    if any(len(r["composition"]) != 3 for r in roots.values()) or len(p3_ids) != 1:
        raise SystemExit("roots are not in the 3-phase shape this script expects; nothing changed")
    p3 = get(p3_ids.pop())
    try:
        for code, root in roots.items():
            p1, p2 = (get(e["serviceTypeId"]) for e in root["composition"][:2])
            if p1["pricing"].get("price") != PRICES[0]:
                raise SystemExit(f"{p1['serviceCode']} price is {p1['pricing'].get('price')}, not {PRICES[0]}")
            comp = merged(p2, p3)
            name = f"Divorce phase 2 · {TITLE} [GA pkg] {code.split('-')[1]}"
            content = dict(p2["content"], clientFacingName=TITLE,
                           description=dict(p2["content"]["description"], clientDescription=TITLE,
                                            whatIsIncluded=p2["content"]["description"]["whatIsIncluded"].rstrip()
                                            + "\n" + p3["content"]["description"]["whatIsIncluded"].strip()))
            print(f"== {code}\n  {p2['serviceCode']}: price {p2['pricing']['price']} -> {PRICES[1]}; name -> {name}")
            for c, e in zip(codes(comp), comp):
                print(f"      {c:22} {e['selection']:8} {e['weight']}")
            api.patch(f"/catalog/services/{p2['serviceTypeId']}", {
                "modifierId": bp.DANNY, "serviceTypeName": name, "content": content, "composition": comp,
                "pricing": dict(p2["pricing"], price=PRICES[1])})
            entries = [dict(e, weight=w) for e, w in zip(root["composition"][:2], phase_weights(PRICES))]
            new_name = root["serviceTypeName"].removeprefix(bp.NAME_PREFIX)
            print(f"  root: phases {codes(root['composition'])} -> {codes(entries)}, weights "
                  f"{[e['weight'] for e in entries]}; name -> {new_name}; status -> ACTIVE")
            api.patch(f"/catalog/services/{root['serviceTypeId']}", {
                "modifierId": bp.DANNY, "composition": entries, "serviceTypeName": new_name,
                "metadata": dict(root["metadata"], status="ACTIVE")})
        print(f"== {p3['serviceCode']}: status {p3['metadata'].get('status')} -> INACTIVE")
        api.patch(f"/catalog/services/{p3['serviceTypeId']}",
                  {"modifierId": bp.DANNY, "metadata": dict(p3["metadata"], status="INACTIVE")})
    finally:
        if args.apply:
            bp.write_output({"merge_ga_in": True}, log)


if __name__ == "__main__":
    main()
