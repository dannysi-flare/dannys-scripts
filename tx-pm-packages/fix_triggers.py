#!/usr/bin/env python3
"""Correct the installment-2 triggers on the TX Paternity/Modification packages.

Jeremy's review on 2026-11-16 (Slack thread 1794401864.239109):
  1. 15X Parentage must also offer the waiver path, like 13X and the TX divorce
     petitioner packages 03-01-96-1X/4X.
  2. 14X and 16X must mirror the Answer Core Divorce packages 03-01-96-2X/6X:
     "Filing documents" +1 day, not "Service completed" +20 days. An answer has no
     formal serving or wait period.

Touches installments only. Milestones belong to Jeremy.

Usage:
    ./fix_triggers.py            # dry run
    ./fix_triggers.py --apply

Env: CATALOG_API_KEY (vinny prod x-api-key)
"""

import argparse
import json
import os
import sys
import urllib.request

API = "https://api.platform.flaretec.io"
MODIFIER_ID = "665d9085f7ca030008f7e0e5"  # Danny, prod

FILING_WITH_WAIVER = "69668dbe279c583aa7272397"
FILED_SERVED = "6630a70cf1ff8d000819971b"

WAIVER_TRIGGER = {"serviceMilestoneId": FILING_WITH_WAIVER,
                  "stepName": "Filing waiver", "nscDelayDays": 1}
ANSWER_TRIGGER = {"serviceMilestoneId": FILED_SERVED,
                  "stepName": "Filing documents", "nscDelayDays": 1}

PLAN = {
    "6af39e25dda584796953eebe": ("03-01-96-15X Parentage", "add_waiver"),
    "6af39dbe7e7d7e3449367f3f": ("03-01-96-14X Answer Modification", "answer_filing"),
    "6af39e0cda503eb4eb2d53b5": ("03-01-96-16X Answer Parentage", "answer_filing"),
}


def request(method, path, key, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method,
                                 headers={"x-api-key": key,
                                          "Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=60))
    except urllib.error.HTTPError as e:
        sys.exit(f"{method} {path} -> {e.code}: {e.read().decode()[:400]}")


def fix(installments, action):
    """Return a new installments list with installment 2's triggers corrected."""
    out = json.loads(json.dumps(installments))
    triggers = out[1].get("triggers") or []
    if action == "add_waiver":
        if any(t["serviceMilestoneId"] == FILING_WITH_WAIVER for t in triggers):
            return out, False
        out[1]["triggers"] = [dict(WAIVER_TRIGGER)] + triggers
    else:
        if triggers == [ANSWER_TRIGGER]:
            return out, False
        out[1]["triggers"] = [dict(ANSWER_TRIGGER)]
    return out, True


def describe(triggers, names):
    return " OR ".join(f"{names.get(t['serviceMilestoneId'], '?')}/{t['stepName']}"
                       f" +{t.get('nscDelayDays')}D" for t in triggers) or "at sale"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="write to the catalog")
    args = ap.parse_args()
    key = os.environ.get("CATALOG_API_KEY")
    if not key:
        sys.exit("CATALOG_API_KEY is not set")

    ms = request("GET", "/catalog/service-milestones?pageSize=500", key)
    names = {m.get("id"): m["name"] for m in ms}

    for sid, (label, action) in PLAN.items():
        doc = request("GET", f"/catalog/services/{sid}", key)
        before = doc.get("installments") or []
        assert len(before) == 3, f"{label}: expected 3 installments, found {len(before)}"
        after, changed = fix(before, action)

        print(f"\n=== {label}  v{doc['versionId']}")
        print(f"   before: {describe(before[1].get('triggers') or [], names)}")
        print(f"   after : {describe(after[1].get('triggers') or [], names)}")
        if not changed:
            print("   already correct, nothing to write")
            continue
        assert sum(i["amount"] for i in after) == 8400, f"{label}: amounts must total 8400"
        assert [i["installmentKey"] for i in before] == [i["installmentKey"] for i in after], \
            f"{label}: installment keys must not change"
        assert "triggers" not in after[0], f"{label}: installment 1 is charged at sale"
        if args.apply:
            request("PATCH", f"/catalog/services/{sid}", key,
                    {"modifierId": MODIFIER_ID, "installments": after})
            print("   WROTE")

    print("\nDry run. Pass --apply to write." if not args.apply else "\nDone.")


if __name__ == "__main__":
    main()
