#!/usr/bin/env python3
"""Set the v2 package roots in fix_prices.TARGET ACTIVE. GA INWK/INNK stay INACTIVE.

The phases and scopes under these roots were already ACTIVE (checked 2026-11-24). Dry run by default.

    python3 activate_roots.py --env prod [--apply]
"""
import argparse

import build_packages as bp
from build_packages import Api
from fix_prices import TARGET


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
    try:
        for code in TARGET:
            sid = api.existing[code]
            live = api.get(f"/catalog/services/{sid}")
            old = live["metadata"].get("status")
            print(f"  {code:18} {old} -> ACTIVE  {'' if old != 'ACTIVE' else 'no change'}")
            if old != "ACTIVE":
                api.patch(f"/catalog/services/{sid}",
                          {"modifierId": bp.DANNY, "metadata": dict(live["metadata"], status="ACTIVE")})
    finally:
        if args.apply:
            bp.write_output({"activate": True}, log)


if __name__ == "__main__":
    main()
