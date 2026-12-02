#!/usr/bin/env python3
"""
AS-4123 — ServiceDraft -> DataRequest shadow-write alignment check.

Read-only. Verifies that the phase-1 dual-write (PR #7091, merged 2026-08-02) is keeping
`data-requests-ms`'s `servicedrafts` collection and `datarequests` collection in sync, for
every ServiceDraft touched since the dual-write went live.

For each ServiceDraft updated at/after --since, finds its sibling "drafts" DataRequest via
the SAME correlation the app itself uses (`findDraftsDataRequestForService` in
apps/data-requests-ms/src/docoloco/utils/data-request-correlation.util.ts`):
  - userId match
  - tags contains both the serviceId and 'drafts'
  - isMiniQuestionnaire != true (this matters — DataRequestsDal.getDataRequests() excludes
    mini-questionnaires by default, so a naive join that skips this filter will find a false
    "ambiguous" 2-way match between the real drafts DataRequest and an unrelated mini-q one
    that happens to share the same serviceId+'drafts' tags. Learned this the hard way.)

Then checks whether the sibling's reviewStatus/status matches what the dual-write should
have produced:
  CLIENT            -> reviewStatus NEEDS_REVIEW
  PENDING_ATTORNEY  -> reviewStatus PENDING_REVIEW
  ATTORNEY          -> reviewStatus PENDING_REVIEW
  COMPLETED         -> DataRequest.status COMPLETED
  CANCELED          -> DataRequest.status CANCELED

Buckets the result into aligned / mismatched / ambiguous (2+ sibling matches) / no-match
(0 sibling matches), and writes the non-aligned ones to a JSONL file for follow-up.

## Known, already-understood mismatch patterns (see AS-4123 for full writeup)

Do NOT treat every mismatch as a new bug — as of 2026-08-09 there are two recurring,
understood causes, both "fails safe" (no wrong data written, just a skipped dual-write):

1. **Pre-deploy timing artifact**: the ServiceDraft's last real *status-changing* update
   happened before the 2026-08-02 merge; a later, unrelated field-only touch bumped
   `updatedAt` into this script's window without ever going through the instrumented
   `updateServiceDrafts` status-transition code path.

2. **Terminal-sibling race** (the one actually worth watching): a service gets
   canceled/lost -> `closeServiceDraftsAndDataRequests` in `docoloco.service.ts` cancels the
   drafts DataRequest and the ServiceDraft in two separate, non-atomic steps (two sequential
   `Promise.all()`s, not one). A transient failure between/during them (confirmed in prod
   logs — e.g. a Kafka emit ECONNRESET inside `emitServiceDraftEvent`) can cancel the
   DataRequest while leaving the ServiceDraft stuck at a non-terminal status. That orphaned
   ServiceDraft can later get swept into ATTORNEY by `DataPointsService.completeIntakeQuestionnaire`
   (which blanket-transitions ALL of a user's CLIENT drafts, without checking whether each
   one's own service/DataRequest is still active) — hence every observed instance of this
   pattern so far has `sdStatus: ATTORNEY`. This is an ONGOING trickle, not a one-time
   historical gap — expect this script to keep finding a few new ones on every run until the
   root cause (the non-atomic cancel, or the blanket sweep) is fixed.

Connection: reads MONGODB_STAGING_URI / MONGODB_PRODUCTION_URI from env, or --uri.
Targets data-requests-ms's own database (`data-requests`), collections `servicedrafts` +
`datarequests`.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

import pymongo

DB_NAME = "data-requests"

EXPECTED_REVIEW_STATUS = {
    "CLIENT": "NEEDS_REVIEW",
    "PENDING_ATTORNEY": "PENDING_REVIEW",
    "ATTORNEY": "PENDING_REVIEW",
}
EXPECTED_TERMINAL_STATUS = {
    "COMPLETED": "COMPLETED",
    "CANCELED": "CANCELED",
}

DEFAULT_SINCE = "2026-08-02T11:21:24Z"  # PR #7091 merge time


def find_matching_data_requests(dr_col, user_id, service_id):
    return list(
        dr_col.find(
            {
                "userId": user_id,
                "tags": {"$all": [service_id, "drafts"]},
                "isMiniQuestionnaire": {"$ne": True},
            }
        )
    )


def classify(service_draft, matches):
    sd_status = service_draft.get("status")
    if len(matches) == 0:
        return "no_match", None
    if len(matches) > 1:
        return "ambiguous", None

    dr = matches[0]
    if sd_status in EXPECTED_REVIEW_STATUS:
        expected = EXPECTED_REVIEW_STATUS[sd_status]
        actual = dr.get("reviewStatus")
        return ("aligned" if actual == expected else "mismatch"), {
            "kind": "reviewStatus",
            "expected": expected,
            "actual": actual,
            "dr": dr,
        }
    if sd_status in EXPECTED_TERMINAL_STATUS:
        expected = EXPECTED_TERMINAL_STATUS[sd_status]
        actual = dr.get("status")
        return ("aligned" if actual == expected else "mismatch"), {
            "kind": "status",
            "expected": expected,
            "actual": actual,
            "dr": dr,
        }
    # CLIENT_RESUBMISSION etc. — out of phase-1 scope, not evaluated.
    return "not_applicable", None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--env", choices=["staging", "production"], default="production")
    ap.add_argument("--uri", help="override mongo URI")
    ap.add_argument("--since", default=DEFAULT_SINCE, help="ISO8601 — only check ServiceDrafts updated at/after this")
    ap.add_argument("--out-dir", default=os.path.dirname(os.path.abspath(__file__)))
    args = ap.parse_args()

    uri = args.uri or os.environ.get("MONGODB_STAGING_URI" if args.env == "staging" else "MONGODB_PRODUCTION_URI")
    if not uri:
        sys.exit(f"No URI. Set MONGODB_{args.env.upper()}_URI or pass --uri")

    since = datetime.fromisoformat(args.since.replace("Z", "+00:00"))

    client = pymongo.MongoClient(uri, serverSelectionTimeoutMS=20000)
    db = client[DB_NAME]
    sd_col = db["servicedrafts"]
    dr_col = db["datarequests"]

    buckets = {"aligned": [], "mismatch": [], "ambiguous": [], "no_match": [], "not_applicable": []}

    cursor = sd_col.find({"updatedAt": {"$gte": since}})
    for sd in cursor:
        matches = find_matching_data_requests(dr_col, sd.get("userId"), sd.get("serviceId"))
        bucket, detail = classify(sd, matches)
        entry = {"serviceDraft": sd, "detail": detail}
        buckets[bucket].append(entry)

    total = sum(len(v) for v in buckets.values())
    print(f"Checked {total} ServiceDrafts updated since {args.since} ({args.env})")
    print(f"  aligned:         {len(buckets['aligned'])}")
    print(f"  mismatch:        {len(buckets['mismatch'])}")
    print(f"  ambiguous (2+):  {len(buckets['ambiguous'])}")
    print(f"  no_match (0):    {len(buckets['no_match'])}")
    print(f"  not_applicable:  {len(buckets['not_applicable'])}  (e.g. CLIENT_RESUBMISSION, out of phase-1 scope)")

    problem_count = len(buckets["mismatch"]) + len(buckets["ambiguous"]) + len(buckets["no_match"])
    if problem_count == 0:
        print("\nNo mismatches, ambiguous matches, or orphaned ServiceDrafts. Shadow write looks healthy.")
        return

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    os.makedirs(args.out_dir, exist_ok=True)
    out_path = os.path.join(args.out_dir, f"shadow_alignment_issues_{args.env}_{stamp}.jsonl")

    def default(o):
        return str(o)

    with open(out_path, "w") as f:
        for bucket_name in ("mismatch", "ambiguous", "no_match"):
            for entry in buckets[bucket_name]:
                row = {"bucket": bucket_name, **entry}
                f.write(json.dumps(row, default=default) + "\n")

    print(f"\n{problem_count} record(s) need a look — written to {out_path}")
    print(
        "Before treating any of these as a NEW bug, check against the two known patterns "
        "documented at the top of this script and in AS-4123: pre-deploy timing artifacts, "
        "and the ATTORNEY-status terminal-sibling race from completeIntakeQuestionnaire."
    )


if __name__ == "__main__":
    main()
