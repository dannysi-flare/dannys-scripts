#!/usr/bin/env python3
"""
Give the CA and FL Core Divorce packages their installments, the TX way.

Two phases, in order:

  1. Create one INSTALLMENT service type per tranche (3 per package, 48 in all).
     `installmentKey` on an installment is the id of one of these, so they have to
     exist first. Each carries the tranche amount as its own price, the INSTALLMENT
     property, and a "[INSTALLMENT DO NOT SELL]" name, matching the 20 TX ones.

  2. PATCH each package with `installments[]` plus the PACKAGE property.

Everything goes over the catalog REST API, never Mongo: a direct write skips the
Salesforce sync and leaves the pricebook silently divergent.

Sources:
  amounts + per-payment copy  "FL & CA Pricing Pages - Core Divorce Package.docx"
                              (Danielle Eddleston, 2026-10-15)
  triggers                    "Divorce Package V1 - CA & FL - Stages, Steps,
                              Triggers (v5)" (Omri Aloni, 2026-10-12)
  scope + prices              Danny, 2026-10-16: all 16 packages, the doc's figures win

`pricing.price` is derived as the sum of the amounts, so this moves every package's
total. 10,500 -> 10,400 with mediation, 8,600 -> 8,900 without, and CA 4X 7,500 ->
8,900. That is unavoidable once installments exist, and it is the intended change.

Triggers are written only where they resolve against that package's own milestone
list AND its own step names. Anything that does not resolve is reported and left
off -- a trigger pointing at a step that does not exist never fires and nothing
errors. An installment with no triggers is charged at sale, so a package that comes
out of this with unresolved triggers must stay INACTIVE until they are fixed.

Default is DRY-RUN. Pass --apply to write.
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone

import requests

PROD_HOST = "https://api.platform.flaretechnologies.com"
STAGING_HOST = "https://api.artemis.flaretechnologies.com"

# Danny, per environment. Required audit field on every catalog write.
MODIFIER_ID = {"production": "665d9085f7ca030008f7e0e5", "staging": "674dbaf40db2840007b2eb8a"}

# Divorce. Differs per environment -- staging is NOT the prod id, and writing the prod
# one into staging files the SKU under a practice area that does not exist there.
PRACTICE_AREA_ID = {
    "production": "62ce82bdd8fc9000089d3bdc",
    "staging": "62ab2e61c4d5754ca883c983",
}
# TX installment SKUs carry 1, not 0 or null. A null attorneyFee produces no pricebook
# entries at all, silently -- see pricebook-entry-sync-requirements.
INSTALLMENT_ATTORNEY_FEE = 1

AMOUNTS = {True: [3900, 3600, 2900], False: [3900, 3600, 1400]}  # keyed by has_mediation

TAGLINES = ["Start your Divorce", "Set your Terms", "Finalize your Divorce"]
DISPLAY_NAMES = ["Filing", "Terms", "Finalizing"]
# Short names for the INSTALLMENT SKU titles, matching the TX "Installment 2: Settlement
# negotiation" shape.
TRANCHE_NAMES = ["Filing", "Terms", "Finalizing"]

# ---------------------------------------------------------------------------
# Per-payment copy, verbatim from the pricing doc's four cards.
# Keyed (state, has_mediation). Adjusted per package by adapt_bullets below.
# ---------------------------------------------------------------------------
CARDS = {
    ("CA", True): [
        [
            "Strategy session — with your attorney",
            "Petition, or Answer to a Petition — your divorce papers prepared & filed",
            "Service of process — your spouse served",
            "Preliminary Declaration of Disclosure (PDD) — your financials prepared & filed",
            "Status Conference prep — your attorney gets you ready, if required",
            "Request for Orders — drafted, if needed",
        ],
        [
            "Settlement negotiation — your terms drafted & negotiated",
            "Status Conference — attended for you, if needed",
            "Request for Orders hearing — your attorney appears, if needed",
        ],
        [
            "Settlement Conference prep and support — strategy built with you",
            "Settlement Conference representation — your attorney with you",
            "Marital Settlement Agreement — your terms formalized",
            "Parenting Plan — custody and visitation terms drafted, if you have children",
            "Child support calculation — guideline figures run and filed, if you have children",
            "Judgment of Dissolution — judgment packet prepared & filed",
            "Default judgment hearing — representation, if required",
        ],
    ],
    ("CA", False): [
        [
            "Strategy Session — with your attorney",
            "Petition, or Answer to a Petition — your divorce papers prepared & filed",
            "Service of Process — your spouse served",
            "Preliminary Declaration of Disclosure (PDD) — your financials prepared & filed",
            "Status Conference prep — your attorney gets you ready",
        ],
        [
            "Review of exchanged financials (PDDs) from the opposing party",
            "Status Conference — attended for you",
            "Settlement negotiation — your terms drafted & negotiated",
        ],
        [
            "Marital Settlement Agreement — your terms formalized",
            "Parenting Plan — custody and visitation terms drafted, if you have children",
            "Child Support Calculation — guideline figures run and filed, if you have children",
            "Judgment of Dissolution — judgment packet prepared & filed",
            "Default Judgment Hearing — representation, if required",
        ],
    ],
    ("FL", True): [
        [
            "Strategy session — with your attorney",
            "Petition, or Answer and Counterpetition — your divorce papers prepared & filed",
            "Financial Affidavit — income, assets and debts, prepared & filed",
            "Service of process — your spouse served",
            "Case Management Conference prep — your attorney gets you ready, if required",
        ],
        [
            "Mandatory Disclosures — financials exchanged with your spouse",
            "Motion for Temporary Relief — temporary support or custody, if needed",
            "Case Management Conference — attended for you, if needed",
            "Settlement negotiation — your terms drafted & negotiated",
        ],
        [
            "Mediation prep and support — settlement strategy built with you",
            "Mediation representation — your attorney in the room",
            "Marital Settlement Agreement, Parenting Plan & Child Support Worksheet — your terms written up",
            "Final Judgment — drafted & filed",
            "Final hearing — attended",
            "Default judgment hearing — representation, if required",
        ],
    ],
    ("FL", False): [
        [
            "Strategy session — with your attorney",
            "Petition, or Answer and Counterpetition — your divorce papers prepared & filed",
            "Financial Affidavit — income, assets and debts, prepared & filed",
            "Service of process — your spouse served",
            "Case Management Conference prep — if the court sets one",
        ],
        [
            "Mandatory Disclosures — financials exchanged with your spouse",
            "Motion for Temporary Relief — temporary support or custody, if needed",
            "Case Management Conference — attended for you, if needed",
            "Settlement negotiation — your terms drafted & negotiated",
        ],
        [
            "Marital Settlement Agreement, Parenting Plan & Child Support Worksheet — your terms written up",
            "Final Judgment — drafted & filed",
            "Default judgment hearing — representation, if required",
        ],
    ],
}

# FL lumps the three children documents into one bullet, so it is reworded rather than
# dropped on the without-children SKUs.
FL_CHILDREN_BULLET = (
    "Marital Settlement Agreement, Parenting Plan & Child Support Worksheet — your terms written up"
)
FL_NO_CHILDREN_BULLET = "Marital Settlement Agreement — your terms written up"


def adapt_bullets(bullets, has_children, is_response):
    """The cards are written for the initiate-with-children route. Trim for the rest."""
    out = []
    for b in bullets:
        if not has_children:
            if "if you have children" in b:
                continue
            if b == FL_CHILDREN_BULLET:
                out.append(FL_NO_CHILDREN_BULLET)
                continue
        # A response package never serves the opposing party; the "Petition, or Answer"
        # bullet above already covers both routes.
        if is_response and b.lower().startswith("service of process"):
            continue
        # Nor can a respondent be defaulted against -- these packages carry no Default
        # milestone at all.
        if is_response and b.lower().startswith("default judgment hearing"):
            continue
        out.append(b)
    return out


# ---------------------------------------------------------------------------
# The 16 packages. ids read from prod 2026-10-16.
# ---------------------------------------------------------------------------
def pkg(code, sid, state, mediation, response, children):
    return dict(
        code=code,
        service_type_id=sid,
        state=state,
        has_mediation=mediation,
        is_response=response,
        has_children=children,
        sku_prefix=code[:-1],  # "01-01-96-1" -> installment codes 1I1/1I2/1I3
    )


PACKAGES = [
    pkg("01-01-96-1X", "6ac414afde20a6fc2ef3e949", "CA", True, False, True),
    pkg("01-01-96-2X", "6ac414c5d76703bc1c400a57", "CA", True, False, False),
    pkg("01-01-96-3X", "6ac414ec3dd0b2c790d45f1f", "CA", False, False, True),
    pkg("01-01-96-4X", "6ac414fb3dd0b2c790d45f59", "CA", False, False, False),
    pkg("01-01-96-5X", "6ac4150ad76703bc1c400b91", "CA", True, True, True),
    pkg("01-01-96-6X", "6ac4151b3dd0b2c790d4602f", "CA", True, True, False),
    pkg("01-01-96-7X", "6ac415293dd0b2c790d46068", "CA", False, True, True),
    pkg("01-01-96-8X", "6acfb9fb9623710fce42139f", "CA", False, True, False),
    pkg("04-01-96-1X", "6ac41641de20a6fc2ef3f0fe", "FL", True, False, True),
    pkg("04-01-96-2X", "6ac41652d76703bc1c4013c0", "FL", True, False, False),
    pkg("04-01-96-3X", "6ac41661de20a6fc2ef3f14a", "FL", False, False, True),
    pkg("04-01-96-4X", "6ac41672de20a6fc2ef3f1a2", "FL", False, False, False),
    pkg("04-01-96-5X", "6ac4167fd76703bc1c4014b6", "FL", True, True, True),
    pkg("04-01-96-6X", "6ac41697e402320de38110fb", "FL", True, True, False),
    pkg("04-01-96-7X", "6ac416a43dd0b2c790d4685b", "FL", False, True, True),
    pkg("04-01-96-8X", "6ac416b2de20a6fc2ef3f340", "FL", False, True, False),
]

# ---------------------------------------------------------------------------
# Triggers, from Omri's doc section 3. A trigger is (milestone name candidates,
# step name candidates, nscDelayDays); the first candidate that exists on the
# package's own list wins. Candidates exist because the doc's wording and the
# catalog's wording differ -- CA's "Serving complete" is "Service of Petition
# Complete" in the catalog, for instance.
# ---------------------------------------------------------------------------
WAIVER = (["Filing with waiver of service", "Filing with waiver"], ["Filing waiver"], 1)
PROPOSAL = (["Mediation prep", "Settlement conference prep"], ["Preparing your proposal"], 1)
DEFAULT_FILING = (["Default"], ["Filing"], 1)
# Answer/response packages have one filing milestone rather than the waiver/serving pair.
# TX wires their second installment here (03-01-96-6X/7X/8X).
FILED_SERVED = (["Filed/Served"], ["Filing documents", "Filing and serving", "Service complete"], 1)
# Omri, 2026-10-21: the without-mediation routes open payment 3 here. The step is the
# FIRST one on the milestone -- every other phase-3 trigger fires as its phase starts
# (Mediation prep / Preparing your proposal), not after the work is done. CA and FL name
# that step differently.
FINAL_DECREE = (["Final Decree", "Final Judgment"], ["Draft Judgment", "Drafting final judgment"], 1)


def serving(state):
    return (
        ["Filing & serving", "Filing with serving", "Filing and serving"],
        ["Serving completed", "Serving complete", "Service of Petition Complete"],
        30 if state == "CA" else 20,
    )


def amounts_for(p):
    """All 16 sell as three installments.

    Response-without-mediation briefly sold as two (2026-10-19) because nothing defined
    opened a third payment on that route. Omri, 2026-10-21, reversed it: keep three and
    open the third on Final Decree. Prices match the initiate-without family again --
    8,900, which is what the pricing page always said.
    """
    return list(AMOUNTS[p["has_mediation"]])


def package_label(p):
    """The package's serviceTypeName -- same stem as its installment SKUs."""
    return "Marble " + installment_label(p, 0)[len(SKU_PREFIX):].split(" — Installment")[0]


def resolve_package(cat, p, env):
    """PACKAGES carries prod service type ids. Every other env resolves by serviceCode."""
    if env == "production":
        return cat.service_type(p["service_type_id"])
    found = cat.find_by_code(p["code"], package_label(p))
    return cat.service_type(found["serviceTypeId"]) if found else None


def triggers_for(p):
    """-> {installment index: [trigger spec, ...]}. Index 0 is always charged at sale.

    Omri's doc only tabulates the with-mediation initiate route and a single response
    row, because TX sells the without-mediation families as TWO installments. These
    follow the TX wiring for the equivalent package:
      - response packages open installment 2 on Filed/Served (TX 6X/7X/8X)
      - installment 3 opens on Default, plus mediation prep where the route has it
    Response-without-mediation has no third payment at all -- see amounts_for.
    Anything still unresolved is reported rather than guessed at.
    """
    if p["is_response"]:
        # A respondent never defaults, so the mediated route opens on the proposal and
        # the unmediated one on the judgment itself.
        return {1: [FILED_SERVED], 2: [PROPOSAL] if p["has_mediation"] else [FINAL_DECREE]}
    t = {1: [WAIVER, serving(p["state"])], 2: [DEFAULT_FILING]}
    if p["has_mediation"]:
        t[2] = [DEFAULT_FILING, PROPOSAL]
    else:
        t[2] = [DEFAULT_FILING, FINAL_DECREE]
    return t


# ---------------------------------------------------------------------------


class Catalog:
    def __init__(self, host, api_key, apply_writes, log):
        self.host, self.apply, self.log = host, apply_writes, log
        self.s = requests.Session()
        self.s.headers.update({"x-api-key": api_key, "Content-Type": "application/json"})

    def get(self, path, **kw):
        r = self.s.get(f"{self.host}{path}", timeout=60, **kw)
        r.raise_for_status()
        return r.json()

    def write(self, method, path, body, what):
        if not self.apply:
            print(f"    DRY-RUN {method} {path}  {what}")
            return None
        r = self.s.request(method, f"{self.host}{path}", data=json.dumps(body), timeout=90)
        if not r.ok:
            raise RuntimeError(f"{method} {path} -> {r.status_code} {r.text[:600]}")
        out = r.json()
        self.log.write(
            json.dumps(
                {
                    "at": datetime.now(timezone.utc).isoformat(),
                    "method": method,
                    "path": path,
                    "what": what,
                    "serviceTypeId": out.get("serviceTypeId"),
                    "versionId": out.get("versionId"),
                    "request": body,
                }
            )
            + "\n"
        )
        self.log.flush()
        return out

    def service_type(self, sid):
        return self.get(f"/catalog/services/{sid}")

    def find_by_code(self, code, name_hint=None):
        """searchTerm only matches serviceTypeName and content.description.legalDescription
        (service-catalog.dal.ts buildTextSearchCondition) -- NEVER serviceCode. A bare code
        search therefore always returns nothing, which silently turns every "skip if it
        already exists" check into "create a duplicate". Search the name, match the code.
        """
        for term in filter(None, (name_hint, code)):
            res = self.get("/catalog/services/list", params={"searchTerm": term, "limit": 200})
            hits = [i for i in res.get("results", []) if i.get("serviceCode") == code]
            if name_hint:
                # A duplicate carries the same serviceCode, so the code alone is not
                # enough -- take the exact name and leave anything prefixed (e.g.
                # "[DUPLICATE DO NOT USE] ...") alone.
                exact = [i for i in hits if i.get("serviceTypeName") == name_hint]
                if exact:
                    return exact[0]
            elif hits:
                return hits[0]
        return None


def steps_of(entry, milestone_names):
    """Service-level steps win over the shared milestone's defaultSteps, and here they
    are always populated. Returns (milestone name, [step names])."""
    name = milestone_names.get(entry.get("serviceMilestoneId"), "?")
    return name, [s.get("name") for s in (entry.get("steps") or [])]


def resolve_trigger(spec, milestones):
    """milestones: [(name, [step names], milestone id)]. -> (trigger dict, note) or (None, why)."""
    ms_names, step_names, nsc = spec
    for want in ms_names:
        for name, steps, mid in milestones:
            if name.lower() != want.lower():
                continue
            for s in step_names:
                for actual in steps:
                    if actual.lower() == s.lower():
                        note = None if actual == step_names[0] else f"step '{actual}' (doc says '{step_names[0]}')"
                        return (
                            {"serviceMilestoneId": mid, "stepName": actual, "nscDelayDays": nsc},
                            note,
                        )
            return None, f"milestone '{name}' has no step in {step_names} (has {steps})"
    return None, f"no milestone named any of {ms_names}"


def family_parts(p):
    """-> (base, kids), the two halves every package and SKU name is built from."""
    family = ("Answer " if p["is_response"] and p["state"] == "FL" else "") + (
        "Response " if p["is_response"] and p["state"] == "CA" else ""
    )
    mediation_word = "Settlement Conference" if p["state"] == "CA" else "Mediation"
    base = f"{family}Divorce Package {'with' if p['has_mediation'] else 'without'} {mediation_word}"
    return base, ("with children" if p["has_children"] else "without children")


SKU_PREFIX = "[INSTALLMENT DO NOT SELL] "


def installment_label(p, idx):
    """The INSTALLMENT SKU's exact serviceTypeName, prefix included. Also the only way to
    find one again -- the catalog's searchTerm matches serviceTypeName, never serviceCode.
    See Catalog.find_by_code, which compares this verbatim."""
    base, kids = family_parts(p)
    return f"{SKU_PREFIX}{base} ({kids}) — Installment {idx + 1}: {TRANCHE_NAMES[idx]}"


def installment_sku(p, idx, amount, milestone_general_id, env):
    """The create body for one INSTALLMENT service type, shaped like the TX ones."""
    base, kids = family_parts(p)
    label = installment_label(p, idx)
    ordinal = ["First", "Second", "Third"][idx]
    return {
        "modifierId": None,  # filled by caller
        "serviceCode": f"{p['sku_prefix']}I{idx + 1}",
        "serviceTypeName": label,
        "metadata": {"status": "ACTIVE", "createdById": None},
        "content": {
            "practiceAreaId": PRACTICE_AREA_ID[env],
            "firm": "Marble",
            "category": "Start divorce process",
            "clientFacingName": label,
            "description": {
                "legalDescription": (
                    f"{ordinal} installment of the {base} ({kids}). "
                    + ("Charged at closed won." if idx == 0 else "Charged when the case reaches that stage.")
                ),
                "whatComesNext": [],
            },
            "isAddendumProduct": False,
            "isLastService": False,
        },
        "stateInfo": {p["state"]: {}},
        "elements": {
            "isProcessOfServiceRequired": not p["is_response"],
            "isNotaryRequired": False,
            "isCommunicationsWithOpposingPartyRequired": True,
        },
        "serviceMilestonesList": [
            {
                "serviceMilestoneId": milestone_general_id,
                "portion": 100,
                "isProofRequired": True,
                "isOptional": False,
            }
        ],
        "isExpress": True,
        "properties": ["INSTALLMENT", "EXPRESS"],
        "isLikelyToRepeat": False,
        "includesAppearance": False,
        "pricing": {"attorneyFee": INSTALLMENT_ATTORNEY_FEE, "price": amount, "hasCoCounselPayout": False},
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--env", choices=["production", "staging"], default="production")
    ap.add_argument("--apply", action="store_true", help="actually write; default is a dry run")
    ap.add_argument("--only", help="comma-separated serviceCodes to limit to, e.g. 01-01-96-1X")
    ap.add_argument("--phase", choices=["skus", "patch", "both"], default="both")
    ap.add_argument(
        "--allow-unresolved",
        action="store_true",
        help="patch a package even when a trigger did not resolve (that installment then charges at sale)",
    )
    args = ap.parse_args()

    api_key = os.environ.get("VINNY_API_KEY")
    if not api_key:
        sys.exit("VINNY_API_KEY not set")
    host = PROD_HOST if args.env == "production" else STAGING_HOST
    modifier = MODIFIER_ID[args.env]

    packages = PACKAGES
    if args.only:
        wanted = {c.strip() for c in args.only.split(",")}
        packages = [p for p in PACKAGES if p["code"] in wanted]
        if not packages:
            sys.exit(f"--only matched nothing; known codes: {[p['code'] for p in PACKAGES]}")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"write_log_{args.env}_{stamp}.jsonl")
    log = open(log_path, "a") if args.apply else open(os.devnull, "w")

    cat = Catalog(host, api_key, args.apply, log)

    milestone_names = {m["id"]: m["name"] for m in cat.get("/catalog/service-milestones", params={"limit": 500})}
    general_id = next((i for i, n in milestone_names.items() if n == "General"), None)
    if not general_id:
        sys.exit("could not find the 'General' milestone")

    print(f"env={args.env}  apply={args.apply}  packages={len(packages)}  phase={args.phase}")
    if args.apply:
        print(f"write log: {log_path}")
    print()

    problems = []
    for p in packages:
        st = resolve_package(cat, p, args.env)
        if st is None:
            problems.append(f"{p['code']}: not found in {args.env}")
            print(f"{p['code']}  NOT FOUND in {args.env}\n")
            continue
        amounts = amounts_for(p)
        total = sum(amounts)
        current = (st.get("pricing") or {}).get("price")
        print(f"{p['code']}  {st['serviceTypeName']}")
        print(f"    v{st['versionId']} {st['metadata']['status']}  price {current} -> {total}  {amounts}")

        # --- phase 1: the INSTALLMENT SKUs
        keys = []
        for idx, amount in enumerate(amounts):
            code = f"{p['sku_prefix']}I{idx + 1}"
            existing = cat.find_by_code(code, installment_label(p, idx))
            if existing:
                keys.append(existing["serviceTypeId"])
                print(f"    {code}  exists  {existing['serviceTypeId']}  ${(existing.get('pricing') or {}).get('price')}")
                continue
            if args.phase == "patch":
                problems.append(f"{p['code']}: {code} missing and --phase=patch")
                keys.append(None)
                continue
            body = installment_sku(p, idx, amount, general_id, args.env)
            body["modifierId"] = modifier
            body["metadata"]["createdById"] = modifier
            created = cat.write("POST", "/catalog/services", body, f"create {code} ${amount}")
            keys.append(created["serviceTypeId"] if created else f"<new {code}>")
            print(f"    {code}  created ${amount}  {keys[-1]}")

        if args.phase == "skus":
            print()
            continue

        # --- phase 2: the installments array
        ms_list = [
            (*steps_of(e, milestone_names), e.get("serviceMilestoneId"))
            for e in (st.get("serviceMilestonesList") or [])
        ]
        wanted = triggers_for(p)
        installments, unresolved = [], []
        for idx, amount in enumerate(amounts):
            bullets = adapt_bullets(CARDS[(p["state"], p["has_mediation"])][idx], p["has_children"], p["is_response"])
            item = {
                "installmentKey": keys[idx],
                "amount": amount,
                "content": {
                    "tagline": TAGLINES[idx],
                    "displayName": DISPLAY_NAMES[idx],
                    "whatIsIncluded": bullets,
                },
            }
            specs = wanted.get(idx, [])
            if idx > 0 and not specs:
                unresolved.append(f"installment {idx + 1}: the doc defines no trigger for this route")
            resolved = []
            for spec in specs:
                trig, note = resolve_trigger(spec, ms_list)
                if trig:
                    resolved.append(trig)
                    print(
                        f"      inst{idx + 1} trigger: {milestone_names.get(trig['serviceMilestoneId'])}"
                        f" / {trig['stepName']} +{trig['nscDelayDays']}d"
                        + (f"   [{note}]" if note else "")
                    )
                else:
                    unresolved.append(f"installment {idx + 1}: {note}")
            if resolved:
                item["triggers"] = resolved
            installments.append(item)

        for u in unresolved:
            print(f"      UNRESOLVED  {u}")
            problems.append(f"{p['code']}: {u}")

        if unresolved and not args.allow_unresolved:
            print("    SKIPPED (pass --allow-unresolved to write anyway)\n")
            continue
        if any(k is None for k in keys):
            print("    SKIPPED (missing installment SKU)\n")
            continue

        # EXPRESS is re-derived from isExpress on every write; sending it back is harmless.
        props = sorted(set(st.get("properties") or []) | {"PACKAGE"})
        body = {
            "modifierId": modifier,
            "installments": installments,
            "properties": props,
        }
        # st, not p: PACKAGES carries prod ids and every other env resolves by name.
        cat.write("PATCH", f"/catalog/services/{st['serviceTypeId']}", body, f"installments on {p['code']}")
        print(f"    patched  properties={props}\n")
        time.sleep(0.3)

    log.close()
    if problems:
        print("\nProblems:")
        for x in problems:
            print(" -", x)
    print(f"\n{'APPLIED' if args.apply else 'DRY RUN'} — {len(packages)} packages")


if __name__ == "__main__":
    main()
