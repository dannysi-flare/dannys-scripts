#!/usr/bin/env python3
"""
Cancel the CKCs a backfill_ckc.py --apply run booked (rows logged as "booked").

POST <bfm-url>/new-client-call/cancel {caseId, customerId, attorneyId}.
Default is DRY-RUN. Pass --apply to cancel.
"""
import argparse
import json

import requests


def main():
    """Cancel every booked row in the given apply log."""
    ap = argparse.ArgumentParser()
    ap.add_argument("log", help="ckc_backfill_log_apply_<stamp>.jsonl")
    ap.add_argument("--bfm-url", default="http://localhost:8080")
    ap.add_argument("--apply", action="store_true", help="actually cancel (default: dry-run)")
    args = ap.parse_args()

    for line in open(args.log):
        entry = json.loads(line)
        if entry["result"] != "booked":
            continue
        body = {k: entry[k] for k in ("caseId", "customerId", "attorneyId")}
        if not args.apply:
            print(f"would cancel {body}")
            continue
        resp = requests.post(f"{args.bfm_url}/new-client-call/cancel", json=body, timeout=60)
        print(f"{body['caseId']} {resp.status_code}")


if __name__ == "__main__":
    main()
