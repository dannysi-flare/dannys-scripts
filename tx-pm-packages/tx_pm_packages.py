#!/usr/bin/env python3
"""Build the TX Paternity (SAPCR) and Modification packages on the prod catalog.

Turns the four INACTIVE shells (03-01-96-13X/14X/15X/16X) into sellable packages:
corrects the milestones they inherited verbatim from divorce, and writes the
installments. Source of truth is the brief "Paternity & Modification Packages (TX)".

Writes go over REST so the Salesforce sync fires. Never write these over Mongo:
installments drive pricing.price, which the sync reads.

Usage:
    ./tx_pm_packages.py                      # dry run against the API
    ./tx_pm_packages.py --apply              # write
    ./tx_pm_packages.py --check FIXTURE.json # verify the transform offline, no API

Env: CATALOG_API_KEY (vinny prod x-api-key)
"""

import argparse
import json
import re
import os
import sys
import urllib.error
import urllib.request

API = "https://api.platform.flaretec.io"
MODIFIER_ID = "665d9085f7ca030008f7e0e5"  # Danny, prod

# Milestones, by prod id. Shared docs - never renamed, only overridden per SKU.
TEMP_ORDER_DRAFTING = {"6aa140f7346909440ea34a88"}  # "Petition/Answer & Temp order drafting"
FILING_WITH_WAIVER = "69668dbe279c583aa7272397"
FILING_AND_SERVING = "69668e12279c583aa7272ba0"
DEFAULT_MS = "6aa1411a2a50788f8d266064"
DISCOVERY = "6aa1411b346909440ea34b87"
MEDIATION_PREP = "6aa1411b346909440ea34b89"
DISCLOSURES = "6630a70cedd4dc0007cac020"

AMOUNTS = [3900, 3000, 1500]  # = $8,400, mirrors TX divorce with Mediation

# A package installment is billed in Salesforce through a companion [INSTALLMENT DO NOT SELL]
# service type. The link is installmentKey == that companion's serviceTypeId, and its price is
# the amount. Verified on 9 of 9 divorce installments. So the companions come first.
# serviceTypeIds of the TX divorce companions 03-01-96-I1/I2/I3, used as the shape to copy.
COMPANION_TEMPLATES = ["6aa1437778dd51ef1951de87",
                       "6aa1437878dd51ef1951de8b",
                       "6aa143780422cc0bc5a76cbb"]
INSTALLMENT_LABELS = [
    "Installment 1: Petition or response",
    "Installment 2: Settlement negotiation",
    "Installment 3: Mediation and final order",
]

# Per SKU: milestone portions after the edits, and whether paternity rules apply.
PLAN = {
    "03-01-96-13X": {
        "id": "6af39da5da503eb4eb2d50db",
        "paternity": False,
        "portions": {"Petition": 30, "Filing with waiver of service": 5, "Filing & serving": 5,
                     "Default": 5, "Negotiations/Revisions": 10, "Disclosures": 10,
                     "Discovery": 15, "Mediation prep": 10, "Final Decree": 10},
    },
    "03-01-96-14X": {
        "id": "6af39dbe7e7d7e3449367f3f",
        "paternity": False,
        "portions": {"Drafting": 30, "Filed/Served": 10, "Negotiations/Revisions": 15,
                     "Disclosures": 10, "Discovery": 15, "Mediation prep": 10, "Final Decree": 10},
    },
    "03-01-96-15X": {
        "id": "6af39e25dda584796953eebe",
        "paternity": True,
        "portions": {"Petition": 30, "Filing & serving": 5, "Genetic testing": 20, "Default": 5,
                     "Negotiations/Revisions": 10, "Disclosures": 10, "Mediation prep": 10,
                     "Final Decree": 10},
    },
    "03-01-96-16X": {
        "id": "6af39e0cda503eb4eb2d53b5",
        "paternity": True,
        "portions": {"Drafting": 25, "Filed/Served": 10, "Genetic testing": 20,
                     "Negotiations/Revisions": 15, "Disclosures": 10, "Mediation prep": 10,
                     "Final Decree": 10},
    },
}

# Short labels are safe to swap. Prose is not - see strip_divorce_prose.
LABELS = {
    "Finalizing divorce": "Finalizing your order",
    "Preparing final papers (if default)": "Preparing the final order (if default)",
    "Requesting info from spouse": "Requesting info from the other party",
    "Reviewing your spouse's responses": "Reviewing the other party's responses",
    "Notifying your spouse": "Notifying the other party",
}

# Anything matching this is divorce copy. We blank it rather than invent a rewrite:
# an empty field is an obvious gap, wrong text reads as correct.
DIVORCE_PROSE = re.compile(r"divorc|spous|decree|marri|60-day|60 days", re.I)

GENETIC_STEPS = [
    {"name": "Testing pending", "completionPercent": 50},
    {"name": "Results served/filed", "completionPercent": 100},
]


def request(method, path, body=None, key=None):
    req = urllib.request.Request(f"{API}{path}", method=method)
    req.add_header("x-api-key", key)
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, data) as r:
            return json.loads(r.read() or "{}")
    except urllib.error.HTTPError as e:
        sys.exit(f"{method} {path} -> {e.code}: {e.read().decode()[:400]}")


def renormalise(steps):
    """Keep ascending order and land the last step on 100 after a removal."""
    n = len(steps)
    for i, step in enumerate(steps):
        step["completionPercent"] = 100 if i == n - 1 else round(100 * (i + 1) / n)
    return steps


def strip_divorce_prose(cf, where, gaps):
    """Blank any client-facing prose written for divorce. Record it as a gap."""
    if not cf:
        return cf
    if cf.get("description") and DIVORCE_PROSE.search(cf["description"]):
        cf["description"] = None
        gaps.append(f"{where}.description")
    kept_faqs = []
    for faq in cf.get("faqs") or []:
        blob = f"{faq.get('question', '')} {faq.get('answer', '')}"
        if DIVORCE_PROSE.search(blob):
            gaps.append(f"{where}.faq: {faq.get('question', '')[:60]}")
        else:
            kept_faqs.append(faq)
    if cf.get("faqs") is not None:
        cf["faqs"] = kept_faqs
    return cf


def fix_steps(steps, where, gaps):
    """Apply the brief: no 60-day hold, an order rather than a decree."""
    kept = [s for s in steps if s["name"] != "60-day hold"]
    changed = len(kept) != len(steps)
    for s in kept:
        if s["name"] == "Drafting decree":
            s["name"] = "Drafting order"
        cf = s.get("clientFacing") or {}
        if cf.get("displayName") in LABELS:
            cf["displayName"] = LABELS[cf["displayName"]]
        s["clientFacing"] = strip_divorce_prose(cf, f"{where}/{s['name']}", gaps)
    if changed:
        renormalise(kept)
    return kept


def build_milestones(doc, plan, names, genetic_id, gaps):
    """Drop what the brief excludes, insert genetic testing, re-weight to 100."""
    out = []
    for entry in doc["serviceMilestonesList"]:
        ms_id = entry["serviceMilestoneId"]
        name = names[ms_id]
        if ms_id in TEMP_ORDER_DRAFTING or name.endswith("& Temp order drafting"):
            continue  # temp orders are a paid add-on, not in the base package
        if plan["paternity"] and ms_id in (FILING_WITH_WAIVER, DISCOVERY):
            continue  # the brief: paternity has no discovery stage
        if plan["paternity"] and ms_id == DISCLOSURES:
            for s in entry["steps"]:
                if s["name"] == "Gathering information":
                    s["name"] = "Gathering financial information"
        entry["steps"] = fix_steps(entry["steps"], name, gaps)
        entry["clientFacing"] = strip_divorce_prose(entry.get("clientFacing"), name, gaps)
        if name == "Final Decree":
            cf = entry.get("clientFacing") or {}
            cf["displayName"] = "Final order"
            entry["clientFacing"] = cf
        entry["portion"] = plan["portions"][name]
        out.append(entry)
        # genetic testing sits right after filing and serving
        if plan["paternity"] and name in ("Filing & serving", "Filed/Served"):
            out.append({
                "serviceMilestoneId": genetic_id,
                "portion": plan["portions"]["Genetic testing"],
                "isProofRequired": False,
                "isOptional": False,
                "isRelevantByDefault": True,
                "clientFacing": {"displayName": "Genetic testing", "description":
                                 "The court orders genetic testing. Your attorney gets the order "
                                 "entered, and the results are filed with the court.",
                                 "sla": None, "faqs": []},
                "steps": [dict(s) for s in GENETIC_STEPS],
            })
    return out


def create_companions(code, doc, key, apply):
    """Create the 3 [INSTALLMENT DO NOT SELL] SKUs and return their serviceTypeIds."""
    short = doc["serviceTypeName"].replace("Marble ", "")
    out = []
    for i, amount in enumerate(AMOUNTS):
        child_code = f"{code[:-1]}I{i + 1}"      # 03-01-96-13X -> 03-01-96-13I1
        name = f"[INSTALLMENT DO NOT SELL] {short} \u2014 {INSTALLMENT_LABELS[i]}"
        if not apply:
            print(f"   would create {child_code}  ${amount:,}  {name[:70]}")
            out.append(f"<{child_code}>")
            continue
        tpl = request("GET", f"/catalog/services/{COMPANION_TEMPLATES[i]}", key=key)
        body = {
            "modifierId": MODIFIER_ID,
            "serviceCode": child_code,
            "serviceTypeName": name,
            "metadata": {"status": "INACTIVE", "createdById": MODIFIER_ID},
            "content": tpl["content"],
            "properties": ["INSTALLMENT", "EXPRESS", "LEGACY"],
            "pricing": {"price": amount, "attorneyFee": 1, "hasCoCounselPayout": False},
            "stateInfo": {"TX": {}},
            "serviceMilestonesList": tpl.get("serviceMilestonesList", []),
        }
        created = request("POST", "/catalog/services", key=key, body=body)
        print(f"   created {child_code}  ${amount:,}  serviceTypeId={created['serviceTypeId']}")
        out.append(created["serviceTypeId"])
    return out


def build_installments(doc, plan, names, keys):
    """3 installments. Charge 2 opens on service, charge 3 on the mediation or default path."""
    present = {names[m["serviceMilestoneId"]] for m in doc["serviceMilestonesList"]}
    t2 = []
    if "Filing with waiver of service" in present and not plan["paternity"]:
        t2.append({"serviceMilestoneId": FILING_WITH_WAIVER, "stepName": "Filing waiver",
                   "nscDelayDays": 1})
    if "Filing & serving" in present:
        t2.append({"serviceMilestoneId": FILING_AND_SERVING, "stepName": "Serving completed",
                   "nscDelayDays": 20})
    if "Filed/Served" in present:
        t2.append({"serviceMilestoneId": _id_of(doc, names, "Filed/Served"),
                   "stepName": "Service completed", "nscDelayDays": 20})
    t3 = []
    if "Default" in present:
        # was the 60-day hold step, which these packages do not have
        t3.append({"serviceMilestoneId": DEFAULT_MS, "stepName": "Pending client signature",
                   "nscDelayDays": 1})
    t3.append({"serviceMilestoneId": MEDIATION_PREP, "stepName": "Preparing your proposal",
               "nscDelayDays": 1})

    content = [
        ("Get started", "Petition or response"),
        ("Set your terms", "Drafting & negotiating terms"),
        ("Finalize your order", "Mediation & final order"),
    ]
    out = []
    for i, amount in enumerate(AMOUNTS):
        inst = {"installmentKey": keys[i], "amount": amount,
                "content": {"tagline": content[i][0], "displayName": content[i][1],
                            "whatIsIncluded": [content[i][1]]}}
        if i == 1:
            inst["triggers"] = t2
        if i == 2:
            inst["triggers"] = t3
            # Jeremy adds the Mediation add-on in Clerk.
        out.append(inst)
    return out


def _id_of(doc, names, name):
    for m in doc["serviceMilestonesList"]:
        if names[m["serviceMilestoneId"]] == name:
            return m["serviceMilestoneId"]
    raise KeyError(name)


def check_doc(code, installments):
    """Milestones belong to Jeremy; this script only validates what it writes."""
    assert sum(i["amount"] for i in installments) == 8400, f"{code}: amounts must total 8400"
    assert "triggers" not in installments[0], f"{code}: installment 1 is charged at sale"
    for inst in installments[1:]:
        assert inst["triggers"], f"{code}: later installments need a trigger"
    keys = [i["installmentKey"] for i in installments]
    assert len(set(keys)) == 3, f"{code}: installment keys must be distinct: {keys}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="write to the catalog")
    ap.add_argument("--check", metavar="FIXTURE", help="run the transform on a json dump, no API")
    args = ap.parse_args()

    key = os.environ.get("CATALOG_API_KEY")
    if not args.check and not key:
        sys.exit("CATALOG_API_KEY is not set")

    if args.check:
        docs = json.load(open(args.check))
        names = json.load(open(os.path.join(os.path.dirname(args.check), "milestone-names.json")))
    else:
        docs = {c: request("GET", f"/catalog/services/{p['id']}", key=key)
                for c, p in PLAN.items()}
        names = {}
        for doc in docs.values():
            for m in doc["serviceMilestonesList"]:
                ms_id = m["serviceMilestoneId"]
                if ms_id not in names:
                    names[ms_id] = request("GET", f"/catalog/service-milestones/{ms_id}",
                                           key=key)["name"]

    for code, plan in PLAN.items():
        doc = docs[code]
        if args.check:
            keys = [f"<{code[:-1]}I{i + 1}>" for i in range(len(AMOUNTS))]
        else:
            keys = create_companions(code, doc, key, args.apply)
        installments = build_installments(doc, plan, names, keys)
        check_doc(code, installments)
        print(f"\n=== {code}  {doc['serviceTypeName']}  v{doc['versionId']}")
        for i, inst in enumerate(installments, 1):
            trig = " OR ".join(f"{names.get(t['serviceMilestoneId'], '?')}/{t['stepName']}"
                               for t in inst.get("triggers", [])) or "at sale"
            print(f"   installment {i}: ${inst['amount']:,}  key={inst['installmentKey']}  on {trig}"
                  )
        if args.apply:
            request("PATCH", f"/catalog/services/{plan['id']}", key=key, body={
                "modifierId": MODIFIER_ID,
                "installments": installments})
            print(f"   WROTE -> price becomes ${sum(i['amount'] for i in installments):,}")

    print("""
NOT WRITTEN BY THIS SCRIPT - these still describe a divorce and must be rewritten
by product and legal before any of these four SKUs goes ACTIVE:
  content.description.legalDescription   <- this is the contract
  content.description.salesDescription
  content.description.clientDescription
  content.description.whatIsIncluded
  content.description.whatHappensNext
  content.demoContent
  pricing.attorneyFee is 1 on all four packages (divorce carries 1250).
    Note: 1 is correct on the companion INSTALLMENT SKUs - divorce uses 1 there too.""")
    print("\nDry run. Pass --apply to write." if not args.apply else "\nDone.")


if __name__ == "__main__":
    main()
