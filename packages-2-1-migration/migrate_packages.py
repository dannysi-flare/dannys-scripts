#!/usr/bin/env python3
"""Duplicate the 32 active old-model packages (CA, TX, FL) into the Package 2.0 model (CAT-27).

New service types only; the old ones are not touched. Every new node is created INACTIVE.
The logic follows the AZ/GA/IL build (../divorce-packages-az-ga-il/build_v2.py):
  - each installment is a phase, at the installment amount; root weights follow the money split
  - each old milestone is a scope that carries that milestone (steps, client texts, case updates)
  - the $0 installment add-on becomes a CO_PILOT scope, OPTIONAL, weight 0
  - identical scopes and phases are shared inside a state
  - the old package's resources (drafts, questionnaires) go on the new root

No workflows: Aviv derives them from the scope milestones (WF-141). A phase trigger needs a scope
workflow, so the roots go in with no triggers. The planned triggers are in the --plan output; add
them once the workflows exist, before any package is activated.

    mongosh "$MONGODB_PRODUCTION_URI" --quiet dump.js > prod32.json
    python3 migrate_packages.py prod32.json [--plan plan.json] [--env prod --apply]
"""
import argparse
import copy
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "divorce-packages-az-ga-il"))
import build_packages as bp  # noqa: E402
from build_packages import slug  # noqa: E402
from build_v2 import APPEARANCE, FINANCIAL, phase_weights  # noqa: E402

OUT = Path(__file__).parent / "outputs"
STATES = {"01": "CA", "03": "TX", "04": "FL"}
R, O, A = "REQUIRED", "OPTIONAL", "ALTERNATIVE"
FILING_STAGE = {"Petition", "Petition & Temp order drafting", "Filing with waiver of service", "Filing & serving",
                "Response", "Drafting", "Answer & Temp order drafting", "Filed/Served", "Reviewing Existing Work"}
SERVICE_GROUP = {"Filing with waiver of service", "Filing & serving"}
TEMP_ORDERS = {"Petition & Temp order drafting", "Answer & Temp order drafting"}
TEMP = ("Temporary Orders", "Temporary orders", "If needed, your attorney drafts a request for temporary orders, "
        "such as parenting time and support, while your case is open.")
RESPONSE = ("Response", "Preparing your response", "Your attorney drafts your response to the case and gets your "
            "signature.")
# Old milestone name -> (scope label, client title, client description)
LABELS = {
    "Petition": ("Petition", "Preparing your petition",
                 "Your attorney drafts the papers that start your case and gets your signature."),
    "Petition & Temp order drafting": TEMP,
    "Answer & Temp order drafting": ("Answer Temporary Orders",) + TEMP[1:],
    "Filing with waiver of service": ("Filing with Waiver of Service", "Filing with a waiver",
                                      "Your attorney files your papers and asks the other party to sign a waiver "
                                      "of service."),
    "Filing & serving": ("Filing & Serving", "Filing and serving",
                         "Your attorney files your papers and arranges for the other party to be served."),
    "Response": RESPONSE,
    "Drafting": RESPONSE,
    "Filed/Served": ("Response Filing", "Filing your response",
                     "Your attorney files your response with the court and serves the other party."),
    "Reviewing Existing Work": ("Reviewing Existing Work", "Reviewing your case",
                                "Your attorney reviews the work already done on your case and takes the next "
                                "action."),
    "Default": ("Default Judgment", "Default judgment",
                "If the other party does not respond in time, your attorney asks the court to finish the case "
                "without them."),
    "Status Conference Prep": ("Status Conference Prep", "Status conference",
                               "Your attorney prepares the status conference statement for the court."),
    "Case Management Conference Prep": ("Case Management Conference Prep", "Case management conference",
                                        "Your attorney prepares you and your case for the case management "
                                        "conference."),
    "Disclosures": ("Disclosures",) + FINANCIAL,
    "Negotiations/Revisions": ("Negotiations & Revisions", "Negotiating settlement",
                               "Your attorney drafts a settlement letter with your proposed terms and revises it "
                               "with you. If the other party agrees, your case moves to the final papers."),
    "Mediation prep": ("Mediation Prep", "Preparing for mediation",
                       "Your attorney prepares your settlement proposal for mediation."),
    "Final Decree": ("Final Decree", "Final decree",
                     "Your attorney drafts the final papers, gets the signatures, and files them to finish your case."),
}
CP = {"CA": "Settlement Conference", "TX": "Mediation", "FL": "Mediation"}


def oid(x):
    return x["$oid"] if isinstance(x, dict) else x


def plain(x):
    """Mongo extended JSON -> REST JSON."""
    if isinstance(x, dict):
        return oid(x) if set(x) == {"$oid"} else {k: plain(v) for k, v in x.items()}
    return [plain(v) for v in x] if isinstance(x, list) else x


def family(name):
    return "Modification" if "Modification" in name else "Parentage" if "Parentage" in name else "Divorce"


def short(code):
    return code.rsplit("-", 1)[1]


def split_weights(items):
    """[(key, portion)] -> {key: int weight}, summing to 100 (largest remainder)."""
    total = sum(p for _, p in items) or 1
    raw = {k: 100 * p / total for k, p in items}
    w = {k: int(v) for k, v in raw.items()}
    for k in sorted(raw, key=lambda k: raw[k] - w[k], reverse=True)[:100 - sum(w.values())]:
        w[k] += 1
    return w


def scope_milestone(entry, steps):
    """The old milestone entry as the scope's only milestone, cut to `steps` (completion rescaled)."""
    m = copy.deepcopy(entry)
    keep = [s for s in m["steps"] if s["name"] in steps]
    names = [s["name"] for s in m["steps"]]
    before = m["steps"][names.index(steps[0]) - 1]["completionPercent"] if names.index(steps[0]) else 0
    for s in keep:
        s["completionPercent"] = round(100 * (s["completionPercent"] - before) / (keep[-1]["completionPercent"] - before))
    return dict(m, steps=keep, portion=100, isOptional=False, isRelevantByDefault=True)


def plan(dump):
    """Build the full plan from the dump. No network."""
    ms = {oid(m["_id"]): m["name"] for m in dump["milestones"]}
    addons = {oid(a["serviceTypeId"]): a for a in dump["addons"]}
    scopes, phases, roots = {}, {}, []

    def scope(st, fam, label, client, steps, entry, cp=False):
        key = (st, fam, label, tuple(steps))
        if key not in scopes:
            n = sum(1 for k in scopes if k[:3] == key[:3])
            tail = f"-{n + 1}" if n else ""
            scopes[key] = {"key": key, "name": f"{fam} {label}" + (f" · variant {n + 1}" if n else ""),
                           "code": f"{st}PKG21-S-{slug(fam + ' ' + label).upper()}{tail}", "stage": label,
                           "steps": list(steps), "client": client, "cp": cp, "triggers": set(), "users": [],
                           "milestone": scope_milestone(entry, list(steps))}
        return scopes[key]

    for p in dump["packages"]:
        st, fam, code = STATES[p["serviceCode"][:2]], family(p["serviceTypeName"]), p["serviceCode"]
        inst = p["installments"]
        n_ph = len(inst)
        trig_of = {}  # (milestone name, step) -> phase it opens
        for k, i in enumerate(inst[1:], 2):
            for t in i.get("triggers") or []:
                trig_of[(ms[oid(t["serviceMilestoneId"])], t["stepName"])] = k
        decree_split = any(m == "Final Decree" for m, _ in trig_of)
        placed = {k: [] for k in range(1, n_ph + 1)}  # phase -> [(scope, selection, group, portion, milestone)]
        for m in p["serviceMilestonesList"]:
            mname = ms[oid(m["serviceMilestoneId"])]
            steps = [s["name"] for s in m["steps"]]
            label, *client = LABELS[mname]
            if mname == "Final Decree" and fam != "Divorce":
                label, client = "Final Order", ["Final order", client[1]]
            if decree_split and mname == "Final Decree":
                # The last phase opens on the decree's first step: drafting stays in phase 2.
                placed[2].append((scope(st, fam, f"{label} Drafting", tuple(client), steps[:1], m), R, None,
                                  m["portion"] / len(steps), mname))
                placed[3].append((scope(st, fam, f"{label} Signatures & Filing", tuple(client), steps[1:], m), R,
                                  None, m["portion"] * (len(steps) - 1) / len(steps), mname))
                continue
            ph = 1 if mname in FILING_STAGE else 3 if mname == "Final Decree" and n_ph == 3 else 2
            if mname in SERVICE_GROUP and any(mn == mname for mn, _ in trig_of):
                sel, grp = A, "service"
            elif m.get("isRelevantByDefault") is False or mname in TEMP_ORDERS:
                sel, grp = O, None
            else:
                sel, grp = R, None
            placed[ph].append((scope(st, fam, label, tuple(client), steps, m), sel, grp, m["portion"], mname))
        cp = None
        if inst[-1].get("addonServiceType"):
            addon = addons[oid(inst[-1]["addonServiceType"])]
            entry = addon["serviceMilestonesList"][0]
            cp = scope(st, fam, f"{CP[st]} (co-pilot)", APPEARANCE, [s["name"] for s in entry["steps"]], entry, True)
            cp["addon"] = addon["serviceCode"]
        phase_keys = []
        for n in range(1, n_ph + 1):
            items = placed[n]
            w = split_weights([(s["code"], por) for s, _, _, por, _ in items])
            entries = [(s["code"], sel, grp, w[s["code"]]) for s, sel, grp, _, _ in items]
            used = [s for s, *_ in items]
            if n == n_ph and cp:
                entries.append((cp["code"], O, None, 0))
                used.append(cp)
            for s in used:
                s["users"].append(code)
            c, amount = inst[n - 1]["content"], inst[n - 1]["amount"]
            pkey = (st, n, amount, json.dumps(c, sort_keys=True), tuple(entries))
            phases.setdefault(pkey, {"key": pkey, "n": n, "title": c["displayName"], "price": amount, "content": c,
                                     "entries": entries, "users": [], "fam": fam, "st": st})["users"].append(code)
            phase_keys.append(pkey)
        triggers = {}
        for (mname, step), k in trig_of.items():
            hits = [s for s, _, _, _, mn in placed[k - 1] if mn == mname and step in s["steps"]]
            assert len(hits) == 1, (code, mname, step, [s["code"] for s in hits])
            s = hits[0]
            s["triggers"].add(step)
            nsc = next(t.get("nscDelayDays") for t in inst[k - 1]["triggers"]
                       if ms[oid(t["serviceMilestoneId"])] == mname and t["stepName"] == step)
            triggers.setdefault(k, []).append({"phase": k - 1, "scope": s["code"], "stage": s["stage"],
                                               "step": step, "nsc": nsc,
                                               "workflowMilestoneId": bp.milestone_id(s["stage"], step)})
        roots.append({"old": p, "code": f"{st}PKG21-{short(code)}-ROOT", "st": st, "fam": fam,
                      "name": f"{p['serviceTypeName'].strip()} [{st} pkg 2.1]", "phases": phase_keys,
                      "triggers": triggers, "weights": phase_weights([i["amount"] for i in inst])})
    for ph in phases.values():
        ph["code"] = f"{ph['st']}PKG21-{short(ph['users'][0])}-P{ph['n']}"
        ph["name"] = (f"{ph['fam']} phase {ph['n']} · {ph['title']} [{ph['st']} pkg 2.1] "
                      f"{'/'.join(short(u) for u in ph['users'])}")
    return scopes, phases, roots


def check(scopes, phases, roots):
    """The catalog-ms composition rules (composition.utils.ts), on the plan, planned triggers included."""
    assert len({s["code"] for s in scopes.values()}) == len(scopes), "scope code collision"
    assert len({p["code"] for p in phases.values()}) == len(phases), "phase code collision"
    for s in scopes.values():
        cps = [x["completionPercent"] for x in s["milestone"]["steps"]]
        assert s["milestone"]["steps"] and cps[-1] == 100 and cps == sorted(cps), (s["code"], cps)
    for ph in phases.values():
        codes = [e[0] for e in ph["entries"]]
        assert len(codes) == len(set(codes)), ph["code"]
        assert sum(e[3] for e in ph["entries"]) == 100, (ph["code"], ph["entries"])
        assert all((e[1] == A) == bool(e[2]) for e in ph["entries"]), ph["code"]
    for r in roots:
        assert sum(r["weights"]) == 100
        assert set(r["triggers"]) == set(range(2, len(r["phases"]) + 1)), (r["code"], "phase without trigger")
        for k, ts in r["triggers"].items():
            sel = {e[0]: (e[1], e[2]) for e in phases[r["phases"][k - 2]]["entries"]}
            assert all(t["scope"] in sel for t in ts), r["code"]
            assert any(sel[t["scope"]][0] != O for t in ts), (r["code"], k, "only OPTIONAL targets")
            for grp in {sel[t["scope"]][1] for t in ts} - {None}:
                assert {c for c, (_, g) in sel.items() if g == grp} <= {t["scope"] for t in ts}, (r["code"], grp)
    print(f"self-check ok: {len(scopes)} scopes, {len(phases)} phases, {len(roots)} roots")


class Api(bp.Api):
    def load_existing(self):
        """Service codes created by earlier --apply runs of this script in this env."""
        self.existing, self.existing_wf = {}, set()
        for f in sorted(OUT.glob(f"{bp.ENV}_*.json")):
            for e in json.loads(f.read_text())["log"]:
                if e["path"] == "/catalog/services" and e["method"] == "POST":
                    self.existing[e["body"]["serviceCode"]] = e["response"]["serviceTypeId"]


def base(old, code, name, client_name, properties, extra, description):
    content = plain(old["content"])
    return {
        "modifierId": bp.DANNY, "serviceCode": code, "serviceTypeName": name,
        "metadata": {"createdById": bp.DANNY, "status": "INACTIVE"},
        "content": {"practiceAreaId": content["practiceAreaId"], "firm": content.get("firm", "Marble"),
                    "category": content["category"], "clientFacingName": client_name,
                    "description": {"whatComesNext": [], **description},
                    "isRequiresAdditionalExpenseForClient": False, "isAddendumProduct": False,
                    "isLastService": False},
        "stateInfo": plain(old["stateInfo"]), "properties": properties, "isLikelyToRepeat": False,
        "includesAppearance": False, "serviceResources": [], "elements": plain(old["elements"]),
        "requiresAdditionalInfo": False, "postWorkExpectedExternalResponseInDays": 0, **extra,
    }


def build(api, scopes, phases, roots, created):
    old_by_code = {r["old"]["serviceCode"]: r["old"] for r in roots}
    ids = {}
    for s in sorted(scopes.values(), key=lambda s: s["code"]):
        old = old_by_code[s["users"][0]]
        src = s.get("addon") or ", ".join(s["users"])
        desc = {"legalDescription": f"{s['stage']}. {'$0 co-pilot add-on, included in the package. ' if s['cp'] else ''}"
                                    f"Migrated from {src} (Packages 2.1, CAT-27).",
                "clientDescription": s["client"][1], "whatIsIncluded": f"{s['stage']}: {', '.join(s['steps'])}"}
        out = api.post("/catalog/services", base(
            old, s["code"], f"{s['name']} [{s['key'][0]} pkg 2.1]", s["client"][0],
            ["SCOPE", "EXPRESS"] + (["CO_PILOT"] if s["cp"] else []),
            {"serviceMilestonesList": [plain(s["milestone"])], "pricing": {}, "includesAppearance": s["cp"]}, desc))
        ids[s["code"]] = out["serviceTypeId"]
        created["scopes"][s["code"]] = ids[s["code"]]
        print(f"  scope {s['code']:52} {ids[s['code']]}  {len(s['users'])} pkgs")
    for ph in sorted(phases.values(), key=lambda p: p["code"]):
        c = ph["content"]
        comp = [{"serviceTypeId": ids[code], "selection": sel, "weight": w, **({"alternativeGroup": g} if g else {})}
                for code, sel, g, w in ph["entries"]]
        desc = {"legalDescription": f"Phase {ph['n']} of {', '.join(ph['users'])}. Migrated from installment "
                                    f"{ph['n']} (Packages 2.1, CAT-27).",
                "clientDescription": c.get("tagline") or c["displayName"],
                "whatIsIncluded": "\n".join(c.get("whatIsIncluded") or [])}
        out = api.post("/catalog/services", base(
            old_by_code[ph["users"][0]], ph["code"], ph["name"], ph["title"], ["PHASE", "EXPRESS"],
            {"composition": comp, "pricing": {"attorneyFee": 0, "approximateFilingFees": 0, "price": ph["price"],
                                              "hasCoCounselPayout": False}}, desc))
        ids[ph["code"]] = out["serviceTypeId"]
        created["phases"][ph["code"]] = ids[ph["code"]]
        print(f"  phase {ph['code']:24} {ids[ph['code']]}  ${ph['price']}  {'/'.join(map(short, ph['users']))}")
    for r in roots:
        old = r["old"]
        pids = [ids[phases[k]["code"]] for k in r["phases"]]
        entries = [{"serviceTypeId": pid, "selection": R, "weight": w} for pid, w in zip(pids, r["weights"])]
        props = ["PACKAGE_ROOT"] + [x for x in old["properties"] if x not in ("PACKAGE", "LEGACY", "PACKAGE_ROOT")]
        pricing = {k: old["pricing"][k] for k in ("attorneyFee", "approximateFilingFees", "hasCoCounselPayout")
                   if k in old["pricing"]}
        out = api.post("/catalog/services", base(
            old, r["code"], r["name"], old["content"]["clientFacingName"].strip(), props,
            {"composition": entries, "pricing": pricing, "includesAppearance": old.get("includesAppearance", False),
             "isLikelyToRepeat": old.get("isLikelyToRepeat", False)},
            plain(old["content"]["description"])))
        rid = out["serviceTypeId"]
        res = plain(old.get("serviceResources") or [])
        if res and api.apply:
            have = api.get(f"/catalog/services/{rid}").get("serviceResources") or []
            keys = {x["resourceKey"] for x in have}
            add = [x for x in res if x["resourceKey"] not in keys]
            if add:
                api.write("PUT", f"/catalog/services/{rid}/resources",
                          {"modifierId": bp.DANNY, "serviceResources": have + add})
        created["packages"][r["code"]] = {"root": rid, "phases": pids, "old": old["serviceCode"]}
        print(f"  root  {r['code']:24} {rid}  ${sum(phases[k]['price'] for k in r['phases'])}  "
              f"w={r['weights']}  +{len(res)} resources  <- {old['serviceCode']}")


def plan_json(scopes, phases, roots):
    """The plan as plain data, for the review artifact."""
    sc = {s["code"]: {"name": s["name"], "stage": s["stage"], "steps": s["steps"], "cp": s["cp"],
                      "client": list(s["client"]), "triggers": sorted(s["triggers"]), "users": s["users"]}
          for s in scopes.values()}
    ph = {p["code"]: {"name": p["name"], "title": p["title"], "price": p["price"], "n": p["n"], "users": p["users"],
                      "entries": [list(e) for e in p["entries"]], "content": p["content"]} for p in phases.values()}
    rt = [{"code": r["code"], "old": r["old"]["serviceCode"], "oldId": oid(r["old"]["serviceTypeId"]),
           "name": r["name"], "st": r["st"], "fam": r["fam"], "weights": r["weights"],
           "phases": [phases[k]["code"] for k in r["phases"]], "triggers": {str(k): v for k, v in r["triggers"].items()},
           "resources": len(r["old"].get("serviceResources") or []), "price": r["old"]["pricing"].get("price")}
          for r in roots]
    return {"scopes": sc, "phases": ph, "roots": rt}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("dump")
    parser.add_argument("--plan", help="write the plan JSON here")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--env", choices=bp.ENVS, default="staging")
    args = parser.parse_args()
    bp.ENV = args.env
    vars(bp).update(bp.ENVS[args.env])
    scopes, phases, roots = plan(json.loads(Path(args.dump).read_text()))
    check(scopes, phases, roots)
    if args.plan:
        Path(args.plan).write_text(json.dumps(plan_json(scopes, phases, roots), indent=1))
    print(f"env={bp.ENV} base={bp.BASE} apply={args.apply}")
    log, created = [], {"scopes": {}, "phases": {}, "packages": {}}
    api = Api(args.apply, log)
    api.load_existing()
    try:
        build(api, scopes, phases, roots, created)
    finally:
        if args.apply:
            OUT.mkdir(exist_ok=True)
            path = OUT / f"{bp.ENV}_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"
            path.write_text(json.dumps({"created": created, "log": log}, indent=1))
            print(f"wrote {path}")


if __name__ == "__main__":
    main()
