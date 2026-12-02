#!/usr/bin/env python3
"""Rebuild the AZ, GA and IL divorce packages from Jeremy's Complete Journey docs (2026-11-16/17).

14 SKUs: AZ I/R x WK/NK, GA IM/RM/IN x WK/NK, IL I/R x WK/NK. Three phases each, one per installment.
A scope that already exists (with Aviv's workflow) is reused by its service code. A new scope gets a
new workflow template in Aviv's format. No existing template key gets a new version.

Deviations from the docs:
- A trigger must watch an earlier phase. GA Mediation prep moves to phase 2. GA without mediation
  charges phase 3 at Negotiations "Client delivery/revisions" (doc: Final Decree "Draft Final Documents").
- Without-children splits are not in the docs: AZ takes the $1,000 off installment 3; GA uses
  placeholders.

Dry run by default. --apply writes. --retire sets the 16 v1 roots, their phases and the unused
v1 scopes INACTIVE.
"""
import argparse
import json
from pathlib import Path

import build_packages as bp
from build_packages import Api, milestone_id, slug, title

STATUS = "enum<NOT_STARTED, IN_PROGRESS, COMPLETED>"
APPEARANCE = ("Court appearance", "A specialized appearance attorney will step in to represent you in court. "
              "They'll get up to speed on your case and prepare you before the date.")
CP_STEPS = ["Preparing for appearance", "Court appearance"]
NEGOTIATE = ("Negotiating settlement", "If you and your spouse still need to work out the terms of your divorce, "
             "your attorney will draft a settlement letter to share with them. If your spouse agrees, your case "
             "moves straight to the final decree.")
FINANCIAL = ("Compiling financial details", "Your attorney will prepare your financial disclosure documents, which "
             "provide a comprehensive overview of your financial situation and are required by the court when "
             "dividing assets and determining support.")
CLIENT_DELIVERY = ("Negotiations/Revisions", "Client delivery/revisions")
MSA_SIGNED = ("Marital Settlement Agreement", "Pending signatures")

# Scopes that exist from v1. Their workflows are Aviv's; their trigger milestones are unchanged.
REUSED = {"pet_nm": "Divorce Petition & Service", "resp_nm": "Divorce Response & Filing", "default": None,
          "medprep": None, "decree": None, "cp_mediation": None, "cp_default": None, "cp_proveup": None}

# New scope key -> (name, [steps], (client title, client description), co-pilot, [trigger steps]).
# The stage name is the scope name without "Divorce ".
NEW = {
    "AZ": {
        "disc_gather": ("Divorce Disclosures - Gathering Information", ["Gathering information"], FINANCIAL, False, []),
        "disc_send": ("Divorce Disclosures - Sending Out", ["Pending signatures", "Serving the OP"],
                      ("Sharing financial details", "Your attorney will have your disclosure documents signed and "
                       "send them to your spouse. Your spouse will do the same for you."), False, []),
        "interrog": ("Divorce Uniform Interrogatories", ["Drafting", "Serving the OP", "Review (if required)"],
                     ("Questions for your spouse", "Your attorney will send one set of uniform interrogatories, "
                      "which are standard written questions your spouse must answer, and then review the answers."),
                     False, []),
        "negotiations": ("Divorce Negotiations/Revisions", ["Drafting letter", "Client delivery/revisions"],
                         NEGOTIATE, False, [CLIENT_DELIVERY]),
        "legal_advice": ("Divorce Legal Advice", ["Preparing your proposal"],
                         ("Legal advice", "Your attorney will prepare their advice on your options and next steps, "
                          "and go through it with you so you can decide how to move forward."), False, []),
        "cp_rmc": ("Divorce Resolution Management Conference (co-pilot)", ["Preparing RMC statement", "Attendance"],
                   APPEARANCE, True, []),
        "cp_status": ("Divorce Status Conferences, up to 2 (co-pilot)", CP_STEPS, APPEARANCE, True, []),
        "cp_csn": ("Divorce Continued Settlement Negotiations (co-pilot)", ["Prep", "Negotiations"],
                   APPEARANCE, True, []),
    },
    "GA": {
        "spsm": ("Divorce Special Process Server Motion", ["Drafting", "Filed"],
                 ("Special process server", "If the court requires permission to use a private process server, "
                  "your attorney will draft and file a motion asking for it."), False, []),
        "publication": ("Divorce Service by Publication",
                        ["Drafting motion and affidavit of diligent search", "Filed",
                         "File proposed order that grants permission to publish", "Run the publication",
                         "Obtain publisher's affidavit"],
                        ("Serving by publication", "If your spouse can't be found, your attorney will ask the court "
                         "to let you serve them with a published notice, then run the notice and file proof."),
                        False, []),
        "disclosures": ("Divorce Disclosures", ["Gathering information", "Pending signatures", "Serving the OP"],
                        FINANCIAL, False, []),
        "parenting": ("Divorce Parenting Plan & Child Support", ["Preparation", "Filed/Served"],
                      ("Your parenting plan", "Your attorney will prepare your Parenting Plan and Child Support "
                       "Worksheet and file them with the court."), False, []),
        "negotiations": ("Divorce Negotiations/Revisions", ["Drafting letter", "Client delivery/revisions"],
                         NEGOTIATE, False, [CLIENT_DELIVERY]),
        "cp_status": ("Divorce Status Conferences, up to 3 (co-pilot)", CP_STEPS, APPEARANCE, True, []),
        "cp_publication": ("Divorce Publication Motion Hearing (co-pilot)", CP_STEPS, APPEARANCE, True, []),
    },
    "IL": {
        "disclosures": ("Divorce Disclosures", ["Financial Affidavit", "Exchanged with the OP"],
                        ("Compiling financial details", "A financial affidavit is legally required as part of your "
                         "divorce process. It helps determine spousal support, child support, and asset division."),
                        False, []),
        "negotiations": ("Divorce Negotiations/Revisions", ["Drafting letter", "Client delivery/revisions"],
                         NEGOTIATE, False, [CLIENT_DELIVERY]),
        "allocation": ("Divorce Allocation Judgment",
                       ["Drafting Allocation Judgment", "Allocation Judgment Pending Signature",
                        "Filing the Allocation Judgment"], ("Drafting allocation judgment", ""), False, []),
        "msa": ("Divorce Marital Settlement Agreement", ["Drafting", "Pending signatures"],
                ("Marital Settlement Agreement", "The marital settlement agreement specifies how property and debts "
                 "will be divided, any maintenance, and any child support and child expenses."), False, [MSA_SIGNED]),
        "judgment": ("Divorce Judgment", ["Drafting judgment", "Filing/finalization"],
                     ("Drafting your judgment", "Your attorney will draft your Judgment for Dissolution of Marriage, "
                      "which sets out the terms you agreed to. If support is ordered, they'll also prepare the "
                      "support order."), False, []),
        "cp_appear": ("Divorce Court Appearances, up to 3 (co-pilot)", CP_STEPS, APPEARANCE, True, []),
    },
}

R, O, CP = "REQUIRED", "OPTIONAL", "CP"


def v1_trigger(st, key):
    """Trigger milestones of the reused scopes, as the v1 build named them."""
    return {"waiver": milestone_id(*bp.WAIVER), "served": milestone_id(*bp.SERVED),
            "filing": milestone_id("Filing", bp.STEPS[st]["Filing"][-1]),
            "default": milestone_id("Default", bp.DEFAULT_TRIGGER_STEP[st]),
            "medprep": milestone_id(*bp.MEDIATION)}[key]


def trig(st, scope, which, nsc):
    m = v1_trigger(st, which) if isinstance(which, str) else milestone_id(*which)
    return {"scope": scope, "milestone": m, "nsc": nsc}


def packages(st):
    """SKU -> (name, [(title, price, [(scope, sel, weight)], [triggers])])."""
    served_nsc = {"AZ": 20, "GA": 30, "IL": 20}[st]
    init = [trig(st, "pet_nm", "waiver", 1)] if st != "IL" else []
    init += [trig(st, "pet_nm", "served", served_nsc)]
    resp = [trig(st, "resp_nm", "filing", 1)]
    out = {}
    if st == "AZ":
        for kid, kname, p3 in (("WK", "with children", 2900), ("NK", "without children", 1900)):
            for side, name, p1scope, t2 in (("I", "Marble Divorce Package", "pet_nm", init),
                                            ("R", "Marble Answer Divorce Package", "resp_nm", resp)):
                p2 = [("disc_send", O, 15), ("interrog", O, 15), ("negotiations", R, 55 if side == "I" else 70)]
                t3 = [trig(st, "negotiations", CLIENT_DELIVERY, 1)]
                if side == "I":
                    p2 += [("default", O, 15), ("cp_default", CP, 0)]
                    t3 += [trig(st, "default", "default", 1)]
                p2 += [("cp_rmc", CP, 0), ("cp_status", CP, 0)]
                out[side + kid] = (f"{name} ({kname})", [
                    ("Filing", 3900, [(p1scope, R, 80), ("disc_gather", O, 20)], []),
                    ("Disclosure & Case Management", 3600, p2, t2),
                    ("Settlement & Decree", p3, [("legal_advice", R, 30), ("decree", R, 70), ("cp_mediation", CP, 0),
                                                 ("cp_csn", CP, 0)], t3)])
    elif st == "GA":
        for kid, kname in (("WK", "with children"), ("NK", "without children")):
            disc = [("disclosures", R, 25)] + ([("parenting", R, 20)] if kid == "WK" else [])
            neg = 75 - sum(w for _, _, w in disc) + 25
            for code, name, med in (("IM", "Marble Divorce Package with Mediation", True),
                                    ("RM", "Marble Answer Divorce Package with Mediation", True),
                                    ("IN", "Marble Divorce Package without Mediation", False)):
                p1 = [("pet_nm", R, 70), ("spsm", O, 10), ("publication", O, 20), ("cp_publication", CP, 0)] \
                    if code[0] == "I" else [("resp_nm", R, 100)]
                p2 = disc + [("negotiations", R, neg - (20 if med else 0))] + \
                    ([("medprep", R, 20)] if med else []) + [("cp_status", CP, 0)]
                t3 = [trig(st, "medprep", "medprep", 1)] if med else [trig(st, "negotiations", CLIENT_DELIVERY, 1)]
                p3 = [("decree", R, 100), ("cp_proveup", CP, 0)] + ([("cp_mediation", CP, 0)] if med else [])
                out[code + kid] = (f"{name} ({kname})", [
                    ("Filing & Service" if code[0] == "I" else "Response & Filing", 3900, p1, []),
                    ("Disclosure, Settlement & Status Conferences", 3000, p2, init if code[0] == "I" else resp),
                    ("Mediation & Final Decree" if med else "Final Decree", 1500, p3, t3)])
    else:
        prices = {"IWK": (3900, 3600, 1400), "RWK": (3900, 3600, 1400),
                  "INK": (2500, 1500, 1000), "RNK": (3000, 1500, 1000)}
        for kid, kname in (("WK", "with children"), ("NK", "without children")):
            for side, name, p1scope, t2 in (("I", "Marble Divorce Package", "pet_nm", init),
                                            ("R", "Marble Answer Divorce Package", "resp_nm", resp)):
                p2 = [("disclosures", R, 20), ("negotiations", R, 25), ("msa", R, 25)]
                p2 += [("allocation", R, 20)] if kid == "WK" else []
                p2 += [("default", O, 10)] if side == "I" else []
                p2[1] = ("negotiations", R, 25 + 100 - sum(w for _, _, w in p2))
                p2 += [("cp_appear", CP, 0)]
                t3 = [trig(st, "msa", MSA_SIGNED, 1)] + ([trig(st, "default", "default", 1)] if side == "I" else [])
                a, b, c = prices[side + kid]
                out[side + kid] = (f"{name} ({kname})", [
                    ("Filing", a, [(p1scope, R, 100)], []),
                    ("Case Management & Settlement", b, p2, t2),
                    ("Prove-Up & Judgment", c, [("judgment", R, 100), ("cp_proveup", CP, 0), ("cp_default", CP, 0)],
                     t3)])
    return out


def phase_weights(prices):
    w = [round(100 * p / sum(prices)) for p in prices]
    w[-1] += 100 - sum(w)
    return w


def stage_workflow(key, stage, steps, client, triggers):
    """One-stage workflow template in Aviv's format: status tasks, a proof task, trigger and complete milestones."""
    sid = slug(stage)
    done = lambda tid: {"any": [bp.eq(f"service:{tid}-completed", True), bp.eq(f"service:{tid}-skipped", True)]}
    inputs, tasks, progress = [], [], []
    ids = [slug(s) for s in steps]
    for i, (tid, step) in enumerate(zip(ids, steps)):
        inputs.append({"name": f"{tid}-status", "type": STATUS})
        active = bp.eq(f"service:{tid}-status", "IN_PROGRESS")
        tasks.append({"id": tid, "activeWhen": {"all": [done(ids[i - 1]), active]} if i else active,
                      "completesWhen": bp.eq(f"service:{tid}-status", "COMPLETED"),
                      "produces": f"service:{tid}-completed", "content": {"internal": {"name": title(step)}}})
        progress.append({"at": round(100 * (i + 1) / len(ids)), "when": done(tid)})
    proof = [f"{sid}-proof-document-{n}" for n in range(1, 6)]
    inputs += [{"name": p, "type": "id"} for p in proof]
    tasks.append({"id": f"{sid}-proof", "activeWhen": done(ids[-1]),
                  "completesWhen": {"any": [{"path": f"service:{p}", "op": "exists"} for p in proof]},
                  "produces": f"service:{sid}-proof-attached", "mandatory": True,
                  "content": {"internal": {"name": "Proof documents",
                                           "description": "The documents that prove this stage is done"},
                              "clientFacing": {"hidden": True}}})
    milestones = [{"id": milestone_id(stage, step), "when": bp.eq(f"service:{slug(step)}-completed", True),
                   "produces": f"service:{milestone_id(stage, step)}"} for s, step in triggers if s == stage]
    milestones.append({"id": f"{sid}-complete",
                       "when": {"all": [done(x) for x in ids] + [bp.eq(f"service:{sid}-proof-attached", True)]},
                       "produces": f"service:{sid}-complete"})
    cf = {"displayName": client[0], **({"description": client[1]} if client[1] else {})}
    return {"id": key, "kind": "SERVICE", "inputs": inputs, "deliverables": [{"id": sid, "weight": 100,
                                                                            "progress": progress}],
            "stages": [{"id": sid, "tasks": tasks, "milestones": milestones, "automations": [],
                        "content": {"internal": {"name": title(stage)}, "clientFacing": cf}}]}


def scope_ids_v1():
    ids = {}
    for f in sorted((Path(bp.__file__).parent / "outputs").glob(f"{bp.ENV}_*.json")):
        ids.update(json.loads(f.read_text())["created"].get("scopes", {}))
    return ids


def create_new_scope(api, st, key, created):
    name, steps, client, cp, triggers = NEW[st][key]
    stage = name.removeprefix("Divorce ").removesuffix(" (co-pilot)")
    wf_key = f"{st.lower()}-divorce-{slug(stage)}"
    api.post("/catalog/workflow-templates", {"kind": "SERVICE", "templateKey": wf_key, "createdBy": bp.DANNY,
                                             "definition": stage_workflow(wf_key, stage, steps, client, triggers)})
    code = f"{st}PKG-S-{key.upper().replace('_', '-')}"
    included = f"{title(stage)}: {', '.join(title(s) for s in steps)}"
    desc = {"legalDescription": f"{stage}. {'$0 co-pilot add-on, included in the package. ' if cp else ''}"
                                f"From the {bp.STATE_NAMES[st]} Complete Journey doc (2026-11-16).",
            "clientDescription": client[1] or client[0], "whatIsIncluded": included}
    out = api.post("/catalog/services", bp.service_payload(
        st, code, f"{name} [{st} pkg]", name.replace(" (co-pilot)", ""), "Start divorce process",
        ["SCOPE", "EXPRESS"] + (["CO_PILOT"] if cp else []),
        {"workflowTemplateKey": wf_key, "pricing": {}, "includesAppearance": cp}, description=desc))
    created["workflows"].append(wf_key)
    created["scopes"][f"{st}:{key}"] = out["serviceTypeId"]
    print(f"  scope {code:26} {out['serviceTypeId']}  wf={wf_key}")
    return out["serviceTypeId"]


def build(api, st, created):
    tag = f"[{st} pkg]"
    v1 = scope_ids_v1()
    pkgs = packages(st)
    used = {s for _, phases in pkgs.values() for _, _, comp, _ in phases for s, _, _ in comp}
    ids = {}
    for key in sorted(used):
        if key in NEW[st]:
            ids[key] = create_new_scope(api, st, key, created)
        else:
            ids[key] = v1[f"{st}:{key}"]
            if REUSED[key] and api.apply:
                live = api.get(f"/catalog/services/{ids[key]}")
                new_name = f"{REUSED[key]} {tag}"
                if live["serviceTypeName"] != bp.NAME_PREFIX + new_name:
                    out = api.patch(f"/catalog/services/{ids[key]}", {
                        "modifierId": bp.DANNY, "serviceTypeName": bp.NAME_PREFIX + new_name,
                        "content": dict(live["content"], clientFacingName=REUSED[key].removeprefix("Divorce "))})
                    print(f"  scope {live['serviceCode']:26} renamed  v{out.get('versionId')}")
    users = {}
    for sku, (_, phases) in pkgs.items():
        for n, (ptitle, price, comp, _) in enumerate(phases, 1):
            users.setdefault((n, ptitle, price, tuple(comp)), []).append(sku)
    shared = {}
    for sku, (name, phases) in pkgs.items():
        phase_ids, entries = [], []
        weights = phase_weights([p[1] for p in phases])
        for n, (ptitle, price, comp, triggers) in enumerate(phases, 1):
            shape = (n, ptitle, price, tuple(comp))
            if shape not in shared:
                composition = [{"serviceTypeId": ids[s], "selection": O if sel == CP else sel, "weight": w}
                               for s, sel, w in comp]
                code = f"{st}PKG2-{sku}-P{n}"
                out = api.post("/catalog/services", bp.service_payload(
                    st, code, f"Divorce phase {n} · {ptitle} {tag} {'/'.join(users[shape])}", ptitle,
                    "Start divorce process", ["PHASE", "EXPRESS"],
                    {"composition": composition, "pricing": {"attorneyFee": 0, "approximateFilingFees": 0,
                                                             "price": price, "hasCoCounselPayout": False}}))
                shared[shape] = out["serviceTypeId"]
                print(f"  phase {code:26} {shared[shape]}  {'/'.join(users[shape])}  ${price}")
            phase_ids.append(shared[shape])
            entries.append({"serviceTypeId": phase_ids[-1], "selection": R, "weight": weights[n - 1],
                            **({"triggers": [{"phaseServiceTypeId": phase_ids[n - 2], "serviceTypeId": ids[x["scope"]],
                                              "workflowMilestoneId": x["milestone"], "nscDelayDays": x["nsc"]}
                                             for x in triggers]} if triggers else {})})
        code = f"{st}PKG2-{sku}-ROOT"
        out = api.post("/catalog/services", bp.service_payload(
            st, code, f"{name} {tag}", name.split(" (")[0], "Start divorce process",
            ["PACKAGE_ROOT", "EXPRESS", "CKC_FIRST"],
            {"composition": entries,
             "pricing": {"attorneyFee": 1250, "approximateFilingFees": 400, "hasCoCounselPayout": True}},
            description={"legalDescription": f"{bp.STATE_NAMES[st]} divorce package, Package 2.0, from the Complete "
                                             f"Journey doc (2026-11-16). Prices are not final."}))
        if bp.ENV == "prod" and api.apply:
            live = api.get(f"/catalog/services/{out['serviceTypeId']}")
            if live["metadata"].get("status") != "INACTIVE":
                api.patch(f"/catalog/services/{out['serviceTypeId']}",
                          {"modifierId": bp.DANNY, "metadata": dict(live["metadata"], status="INACTIVE")})
        created["packages"][f"{st}:v2:{sku}"] = {"root": out["serviceTypeId"], "phases": phase_ids, "name": name}
        print(f"  package {code:24} {out['serviceTypeId']}  {name}  ${sum(p[1] for p in phases)}")


def retire(api, st, created):
    """Set the v1 roots, their phases and the v1 scopes that v2 does not use INACTIVE."""
    v1_pkgs = {k: v for k, v in bp.built_packages().items() if k.startswith(f"{st}:") and ":v2:" not in k}
    used = {s for _, phases in packages(st).values() for _, _, comp, _ in phases for s, _, _ in comp}
    targets = []
    for v in v1_pkgs.values():
        targets.append(v["root"])
        root = api.get(f"/catalog/services/{v['root']}")
        targets += [str(e["serviceTypeId"]) for e in root["composition"]]
    targets += [sid for k, sid in scope_ids_v1().items()
                if k.startswith(f"{st}:") and k.split(":")[1] not in used]
    for sid in dict.fromkeys(targets):
        live = api.get(f"/catalog/services/{sid}")
        if live["metadata"].get("status") == "INACTIVE":
            continue
        api.patch(f"/catalog/services/{sid}", {"modifierId": bp.DANNY,
                                               "metadata": dict(live["metadata"], status="INACTIVE")})
        print(f"  INACTIVE {live['serviceCode']:26} {live['serviceTypeName']}")


# Jeremy's old-format packages (prod, 2026-11-10) that hold the drafts for each v2 SKU.
JEREMY = {
    "AZ": {"IWK": "6af358920bd987d551f20bc3", "INK": "6af358bd7e7d7e344934642b",
           "RWK": "6af358d60bd987d551f20d66", "RNK": "6af358e027774392047df195"},
    "GA": {"IMWK": "6af359597e7d7e3449346a0d", "IMNK": "6af3597d0972de0ee6f540b0",
           "RMWK": "6af3598e27774392047df74d", "RMNK": "6af359a027774392047df7dc",
           "INWK": "6af391ebda503eb4eb2d0823", "INNK": "6af391fada503eb4eb2d085d"},
    "IL": {"IWK": "6af359ad0bd987d551f212de", "INK": "6af359cc27774392047df936",
           "RWK": "6af359dc0bd987d551f213a4", "RNK": "6af359eb7e7d7e3449346d45"},
}


def copy_resources(api, st, created):
    """Add the resources of Jeremy's package to the v2 root. The PUT drops omitted managed resources, so send all."""
    for sku, src in JEREMY[st].items():
        root = bp.built_packages()[f"{st}:v2:{sku}"]["root"]
        have = api.get(f"/catalog/services/{root}").get("serviceResources") or []
        keys = {r["resourceKey"] for r in have}
        add = [r for r in api.get(f"/catalog/services/{src}")["serviceResources"] if r["resourceKey"] not in keys]
        if add:
            api.write("PUT", f"/catalog/services/{root}/resources",
                      {"modifierId": bp.DANNY, "serviceResources": have + add})
        print(f"  {st}PKG2-{sku}-ROOT  +{len(add)} resources (had {len(have)})")


def check():
    for st in NEW:
        new_triggers = {k: [milestone_id(*x) for x in v[4]] for k, v in NEW[st].items()}
        for sku, (_, phases) in packages(st).items():
            assert len(phases) == 3, (st, sku)
            for n, (_, _, comp, triggers) in enumerate(phases, 1):
                assert sum(w for _, _, w in comp) == 100, (st, sku, n, comp)
                assert all(w == 0 for _, sel, w in comp if sel == CP), (st, sku, n)
                assert bool(triggers) == (n > 1), (st, sku, n)
                prev = {s for s, _, _ in phases[n - 2][2]}
                for x in triggers:
                    assert x["scope"] in prev, (st, sku, n, x)
                    if x["scope"] in NEW[st]:
                        assert x["milestone"] in new_triggers[x["scope"]], (st, sku, n, x)
            for s, _, _ in (c for p in phases for c in p[2]):
                assert s in NEW[st] or s in REUSED, (st, s)
    assert sorted(len(packages(st)) for st in NEW) == [4, 4, 6]
    print("self-check ok")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--env", choices=bp.ENVS, default="staging")
    parser.add_argument("--states", default="AZ,GA,IL")
    parser.add_argument("--retire", action="store_true", help="set the v1 packages and unused v1 scopes INACTIVE")
    parser.add_argument("--copy-resources", action="store_true", help="add Jeremy's package resources to the roots")
    args = parser.parse_args()
    bp.ENV = args.env
    vars(bp).update(bp.ENVS[args.env])
    print(f"env={bp.ENV} base={bp.BASE}")
    check()
    log, created = [], {"workflows": [], "scopes": {}, "packages": {}}
    api = Api(args.apply, log)
    api.load_existing()
    try:
        for st in args.states.split(","):
            print(f"== {st}")
            (retire if args.retire else copy_resources if args.copy_resources else build)(api, st, created)
    finally:
        if args.apply:
            bp.write_output(created, log)


if __name__ == "__main__":
    main()
