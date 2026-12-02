#!/usr/bin/env python3
"""Remove the "[DO NOT SELL] " name prefix from the roots in fix_prices.TARGET and every node under them.

GA INWK/INNK, the v1 packages and nodes used only by them keep the prefix. Dry run by default.

    python3 strip_prefix.py --env prod [--apply]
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
    print(f"env={bp.ENV} base={bp.BASE} apply={args.apply} prefix={bp.NAME_PREFIX!r}")
    log = []
    api = Api(args.apply, log)
    api.load_existing()
    nodes, todo = {}, [api.existing[code] for code in TARGET]
    while todo:
        sid = str(todo.pop())
        if sid not in nodes:
            nodes[sid] = api.get(f"/catalog/services/{sid}")
            todo += [e["serviceTypeId"] for e in nodes[sid].get("composition") or []]
    print(f"  {len(nodes)} nodes")
    try:
        for sid, live in sorted(nodes.items(), key=lambda kv: kv[1]["serviceCode"]):
            name = live["serviceTypeName"]
            if name.startswith(bp.NAME_PREFIX):
                print(f"  {live['serviceCode']:22} {name[len(bp.NAME_PREFIX):]}")
                api.patch(f"/catalog/services/{sid}",
                          {"modifierId": bp.DANNY, "serviceTypeName": name[len(bp.NAME_PREFIX):]})
    finally:
        if args.apply:
            bp.write_output({"strip_prefix": True}, log)


if __name__ == "__main__":
    main()
