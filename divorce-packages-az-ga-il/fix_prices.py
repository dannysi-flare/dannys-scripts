#!/usr/bin/env python3
"""Set the v2 phase prices from the "New package SKUs" sheet (Package roots tab), and the root weights to match.

The root weights follow the phase prices (build_v2.phase_weights). GA INWK/INNK are left out: the sheet has
2 installments there and prod has 3 phases. The script stops if a changed phase is shared with a root that is
not in TARGET, or if two roots want different prices for one phase. Dry run by default; --apply writes.

    python3 fix_prices.py --env prod [--apply]
"""
import argparse

import build_packages as bp
from build_packages import Api
from build_v2 import phase_weights

AZ = GA = IL = [3900, 3600, 1400]
TARGET = {**{f"AZPKG2-{s}-ROOT": AZ for s in ("IWK", "INK", "RWK", "RNK")},
          **{f"GAPKG2-{s}-ROOT": GA for s in ("IMWK", "IMNK", "RMWK", "RMNK")},
          **{f"ILPKG2-{s}-ROOT": IL for s in ("IWK", "INK", "RWK", "RNK")}}
OTHER_ROOTS = ("GAPKG2-INWK-ROOT", "GAPKG2-INNK-ROOT")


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
    roots = {code: api.get(f"/catalog/services/{api.existing[code]}") for code in [*TARGET, *OTHER_ROOTS]}

    want, users = {}, {}
    for code, root in roots.items():
        for i, entry in enumerate(root["composition"]):
            pid = entry["serviceTypeId"]
            users.setdefault(pid, []).append(code)
            if code in TARGET:
                if want.setdefault(pid, TARGET[code][i]) != TARGET[code][i]:
                    raise SystemExit(f"phase {pid}: roots {users[pid]} want different prices")
    phases = {pid: api.get(f"/catalog/services/{pid}") for pid in want}
    for pid, live in phases.items():
        if live["pricing"].get("price") != want[pid] and set(users[pid]) - set(TARGET):
            raise SystemExit(f"phase {live['serviceCode']} is shared with {users[pid]}; not changed")

    try:
        for pid, price in want.items():
            live = phases[pid]
            old = live["pricing"].get("price")
            print(f"  {live['serviceCode']:18} {old} -> {price}  {'' if old != price else 'no change'}  {users[pid]}")
            if old != price:
                api.patch(f"/catalog/services/{pid}", {"modifierId": bp.DANNY, "pricing": dict(live["pricing"], price=price)})
        for code in TARGET:
            comp = roots[code]["composition"]
            weights = phase_weights(TARGET[code])
            old = [e["weight"] for e in comp]
            print(f"  {code:18} weights {old} -> {weights}  {'' if old != weights else 'no change'}")
            if old != weights:
                api.patch(f"/catalog/services/{api.existing[code]}",
                          {"modifierId": bp.DANNY, "composition": [dict(e, weight=w) for e, w in zip(comp, weights)]})
    finally:
        if args.apply:
            bp.write_output({"prices": True}, log)


if __name__ == "__main__":
    main()
