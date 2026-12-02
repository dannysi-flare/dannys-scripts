#!/usr/bin/env python3
"""
Report which backfilled clients (AS-4793/AS-4794) scheduled their CKC, read-only against BookIt.

Reads the "booked" rows from the apply logs and checks BookIt (person.flare_id = vinny id) for
1-on-1 requests since the bug started. Each (customer, attorney) gets one category:
  - ckc_scheduled: a NEW_CLIENT_CALL request with this attorney has a live meeting
  - other_1on1:    no live CKC, but another 1-on-1 with this attorney has a live meeting
  - not_scheduled: neither (the reminder audience)

Credentials: /aws-secrets production/bookee/dbClusterCreds us-east-2, then pass --env-file
/tmp/aws-secrets.env (or export the PG* vars yourself). PGHOST must be the cluster-ro- reader endpoint.
Run: uv run --with 'psycopg[binary]' ckc_schedule_status.py --env-file /tmp/aws-secrets.env
Writes ckc_schedule_status_<stamp>.csv next to this script.
"""
import argparse
import csv
import glob
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone

import psycopg

HERE = os.path.dirname(os.path.abspath(__file__))
SINCE = "2026-10-13T00:00:00Z"

QUERY = """
SELECT c.flare_id, p.flare_id, r.metadata->>'meetingType', r.status, m.status, m.date_time
FROM request r
JOIN person c ON c.id = r.customer_id
LEFT JOIN person p ON p.id = r.provider_id
LEFT JOIN meeting m ON m.request_id = r.id
WHERE c.flare_id = ANY(%s) AND r.created_at >= %s
"""


def booked_rows():
    """The (customer, attorney, case) rows the backfill booked, from every apply log."""
    rows = {}
    for path in sorted(glob.glob(os.path.join(HERE, "ckc_backfill_log_apply_*.jsonl"))):
        for line in open(path):
            row = json.loads(line)
            if row["result"] == "booked":
                rows[(row["customerId"], row["attorneyId"])] = row
    return list(rows.values())


def load_env_file(path):
    """Map the /aws-secrets dbClusterCreds export file to PG* vars, on the reader endpoint."""
    keys = {"username": "PGUSER", "password": "PGPASSWORD", "host": "PGHOST", "port": "PGPORT", "Database": "PGDATABASE"}
    for line in open(path):
        key, _, value = line.removeprefix("export ").strip().partition("=")
        if key in keys:
            os.environ[keys[key]] = value.strip("'\"")
    os.environ["PGHOST"] = os.environ["PGHOST"].replace("cluster-", "cluster-ro-", 1)


def main():
    """Categorize each backfilled client by what they booked in BookIt since the bug."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--env-file", help="the /aws-secrets output, e.g. /tmp/aws-secrets.env")
    args = ap.parse_args()
    if args.env_file:
        load_env_file(args.env_file)
    if "cluster-ro-" not in os.environ.get("PGHOST", ""):
        sys.exit("Set the PG* env vars to the BookIt reader endpoint (cluster-ro-)")

    rows = booked_rows()
    with psycopg.connect() as conn:
        requests = conn.execute(QUERY, ([r["customerId"] for r in rows], SINCE)).fetchall()

    out_path = os.path.join(HERE, f"ckc_schedule_status_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.csv")
    counts = Counter()
    with open(out_path, "w", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(["caseId", "customerId", "attorneyId", "category", "meetingAt", "ckcRequestStatuses"])
        for row in rows:
            mine = [r for r in requests if r[0] == row["customerId"] and r[1] in (row["attorneyId"], None)]
            live = [r for r in mine if r[4] and r[4] != "CANCELLED"]
            ckc_live = [r for r in live if r[2] == "NEW_CLIENT_CALL"]
            category = "ckc_scheduled" if ckc_live else "other_1on1" if live else "not_scheduled"
            counts[category] += 1
            meeting_at = (ckc_live or live)[0][5] if live else ""
            statuses = "|".join(sorted({r[3] for r in mine if r[2] == "NEW_CLIENT_CALL"}))
            writer.writerow([row["caseId"], row["customerId"], row["attorneyId"], category, meeting_at, statuses])

    print(f"backfilled: {len(rows)}")
    print(json.dumps(counts, indent=1))
    print(f"csv: {out_path}")


if __name__ == "__main__":
    main()
