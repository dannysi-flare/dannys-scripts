#!/usr/bin/env python3
"""Build the AZ, GA and IL divorce packages (Package 2.0 composition model) on staging.

Source: Jeremy's V1 drafts, forwarded by Gal on 2026-11-08 for the 17 Nov launch.
Every scope carries a workflow template and no catalog milestones. Phase triggers name a
workflow milestone (`workflowMilestoneId`) that fires when the trigger step completes.

Changes from the drafts, by decision on 2026-11-08:
- Mediation Prep moves from phase 3 to phase 2. A trigger must watch an earlier phase.
- Response with mediation: Settlement REQUIRED, Mediation Prep OPTIONAL (droppable).
- 2026-11-09: the $0 add-ons "included in base package" (Mediation, Default hearing, Prove up /
  Final hearing) are CO_PILOT scopes, OPTIONAL with weight 0, with the CP add-on stage
  "Appearance" (Prep -> Appearance). --add-cp adds them to the packages already on staging.

Dry run by default. Use --apply to write. Created ids go to outputs/<timestamp>.json.
"""
import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ENVS = {
    "staging": {"BASE": "https://api.artemis.flaretec.io", "API_KEY": "vinny_9645e175f13a790be83d225b9b2af4e57fea05d2002395f12b2a094d8b2bd2fd",
                "DANNY": "674dbaf40db2840007b2eb8a", "PRACTICE_AREA": "62ab2e61c4d5754ca883c983", "NAME_PREFIX": ""},
    # prod catalog-ms is not on the public gateway: kubectl -n vinny port-forward deploy/catalog-ms 14002:80
    "prod": {"BASE": "http://localhost:14002", "API_KEY": "",
             "DANNY": "665d9085f7ca030008f7e0e5", "PRACTICE_AREA": "62ce82bdd8fc9000089d3bdc",
             "NAME_PREFIX": "[DO NOT SELL] "},
}
ENV = "staging"
globals().update(ENVS[ENV])
STATE_NAMES = {"AZ": "Arizona", "GA": "Georgia", "IL": "Illinois"}

NEGOTIATIONS = ["Waiting for client to send agreement", "Drafting letter", "Client delivery & revisions"]

# Stage name -> steps, per state. Taken from the drafts.
STEPS = {
    "AZ": {
        "Petition": ["Drafting", "Pending client signature"],
        "Temporary orders": ["Drafting", "Pending client signature"],
        "Filing with waiver of service": ["Filing petition", "Pending opposing party waiver", "Filing waiver"],
        "Filing & serving": ["Filing petition / summons request", "Waiting for summons",
                             "Serving opposing party", "Serving completed"],
        "Response & counterpetition": ["Drafting documents", "Pending signature"],
        "Filing": ["Filing documents"],
        "Default": ["Drafting decree", "Pending client signature", "60-day hold",
                    "Filing & finalization (possible default hearing)"],
        "Negotiations & revisions": NEGOTIATIONS,
        "Disclosures": ["Gathering information"],
        "Mediation prep": ["Preparing your proposal"],
        "Appearance": ["Prep", "Appearance"],
        "Final decree": ["Drafting decree", "Pending parties' signatures", "60-day hold", "Filing & finalization"],
    },
    "GA": {
        "Petition": ["Drafting complaint", "Pending client signature"],
        "Temporary orders": ["Drafting motion for temporary hearing", "Pending client signature"],
        "Filing with waiver of service": ["Filing complaint", "Pending opposing party waiver", "Filing waiver"],
        "Filing & serving": ["Filing complaint", "Waiting for accepted documents",
                             "Serving opposing party", "Serving completed"],
        "Response & answer": ["Drafting response", "Pending signature"],
        "Filing": ["Filing response"],
        "Default": ["Waiting for response window", "Drafting final judgment", "Pending client signature", "Filing"],
        "Negotiations & revisions": NEGOTIATIONS,
        "Disclosures": ["Gathering information"],
        "Mediation prep": ["Preparing your proposal"],
        "Appearance": ["Prep", "Appearance"],
        "Final decree": ["Drafting final judgment", "Revising judgment", "Pending parties' signatures",
                         "Filing & finalization"],
    },
    "IL": {
        "Petition": ["Drafting petition", "Pending client signature"],
        "Temporary orders": ["Drafting", "Pending client signature"],
        "Filing & serving": ["Filing petition", "Serving opposing party", "Serving completed"],
        "Response & counter-petition": ["Drafting response and counter-petition", "Pending signature"],
        "Filing": ["Filing response and counter-petition"],
        "Default": ["Waiting for response window", "Drafting default package", "Pending client signature",
                    "Filing", "Prove-up hearing"],
        "Negotiations & revisions": NEGOTIATIONS,
        "Disclosures": ["Gathering information", "Financial Affidavit"],
        "Mediation prep": ["Preparing your proposal"],
        "Appearance": ["Prep", "Appearance"],
        "Allocation judgment (parenting plan)": ["Drafting allocation judgment",
                                                 "Allocation judgment pending signature"],
        "Marital settlement agreement": ["Marital settlement agreement"],
        "Final judgment": ["Drafting final judgment", "Filing & finalization"],
    },
}

RESPONSE_STAGE = {"AZ": "Response & counterpetition", "GA": "Response & answer", "IL": "Response & counter-petition"}
DEFAULT_TRIGGER_STEP = {"AZ": "60-day hold", "GA": "Filing", "IL": "Filing"}
PROVE_UP = {"AZ": ("Prove-Up Hearing", "prove-up-hearing"), "GA": ("Final Hearing", "final-hearing"),
            "IL": ("Prove-Up Hearing", "prove-up-hearing")}
CP_SCOPES = ("cp_mediation", "cp_default", "cp_proveup")

# Trigger steps: (stage, step). Each gets a workflow milestone.
WAIVER = ("Filing with waiver of service", "Filing waiver")
SERVED = ("Filing & serving", "Serving completed")
MEDIATION = ("Mediation prep", "Preparing your proposal")


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


SMALL_WORDS = {"a", "an", "and", "as", "for", "in", "of", "on", "or", "the", "to", "with"}


def title(text):
    words = text.split(" ")
    def cap(w):
        i = next((k for k, c in enumerate(w) if c.isalpha()), len(w))
        return w[:i] + w[i:i + 1].upper() + w[i + 1:]
    return " ".join(w if i and w.lower() in SMALL_WORDS else cap(w) for i, w in enumerate(words))


def task_id(stage, step):
    return f"{slug(stage)}-{slug(step)}"


def milestone_id(stage, step):
    return f"{task_id(stage, step)}-done"


def scopes_for(st):
    """Scope key -> (name, workflow key suffix, [(stage, weight)], [trigger (stage, step)])."""
    resp, filing = RESPONSE_STAGE[st], ("Filing", STEPS[st]["Filing"][-1])
    pet_m = [("Petition", 50), ("Temporary orders", 25)]
    if st == "IL":
        pet_m += [("Filing & serving", 25)]
        pet_nm = [("Petition", 78), ("Filing & serving", 22)]
        pet_triggers = [SERVED]
    else:
        pet_m += [("Filing with waiver of service", 13), ("Filing & serving", 12)]
        pet_nm = [("Petition", 78), ("Filing with waiver of service", 11), ("Filing & serving", 11)]
        pet_triggers = [WAIVER, SERVED]
    scopes = {
        "pet_m": ("Divorce Petition", "petition", pet_m, pet_triggers),
        "pet_nm": ("Divorce Petition (without mediation)", "petition-no-mediation", pet_nm, pet_triggers),
        "resp_m": ("Divorce Response", "response",
                   [(resp, 50), ("Temporary orders", 25), ("Filing", 25)], [filing]),
        "resp_nm": ("Divorce Response (without mediation)", "response-no-mediation",
                    [(resp, 78), ("Filing", 22)], [filing]),
        "default": ("Divorce Default Judgment", "default-judgment", [("Default", 100)],
                    [("Default", DEFAULT_TRIGGER_STEP[st])]),
        "settle_m": ("Divorce Settlement & Disclosures", "settlement-disclosures",
                     [("Negotiations & revisions", 50), ("Disclosures", 50)], []),
        "medprep": ("Divorce Mediation Prep", "mediation-prep", [("Mediation prep", 100)], [MEDIATION]),
    }
    hearing, hearing_key = PROVE_UP[st]
    appearance = [("Appearance", 100)]
    scopes["cp_mediation"] = ("Divorce Mediation (co-pilot)", "cp-mediation", appearance, [])
    scopes["cp_default"] = ("Divorce Default Hearing (co-pilot)", "cp-default-hearing", appearance, [])
    scopes["cp_proveup"] = (f"Divorce {hearing} (co-pilot)", f"cp-{hearing_key}", appearance, [])
    if st == "IL":
        scopes["decree"] = ("Divorce Final Decree (with children)", "final-decree",
                            [("Allocation judgment (parenting plan)", 22), ("Marital settlement agreement", 22),
                             ("Final judgment", 56)], [])
        scopes["decree_nk"] = ("Divorce Final Decree (without children)", "final-decree-no-children",
                               [("Marital settlement agreement", 38), ("Final judgment", 62)], [])
    else:
        scopes["decree"] = ("Divorce Final Decree", "final-decree", [("Final decree", 100)], [])
    return scopes


WAIVER_TERM = {"AZ": "Acceptance of Service", "GA": "Acknowledgment of Service", "IL": None}
PETITION_TERM = {"AZ": "petition", "GA": "complaint for divorce", "IL": "petition for dissolution of marriage"}


def scope_descriptions(st):
    """Scope key -> (legalDescription, clientDescription). whatIsIncluded comes from the stages."""
    pet, waiver = PETITION_TERM[st], WAIVER_TERM[st]
    serve = (f"The attorney files the {pet} and gets the {waiver} from the other spouse, "
             f"or serves the other spouse.") if waiver else f"The attorney files the {pet} and serves the other spouse."
    decree = {"AZ": "the consent decree", "GA": "the final judgment and decree", "IL": "the judgment for dissolution"}[st]
    hearing = PROVE_UP[st][0].lower()
    d = {
        "pet_m": (f"The attorney drafts the {pet} and the motion for temporary orders. {serve}",
                  f"We prepare and file your {pet}, ask the court for temporary orders, and notify your spouse."),
        "pet_nm": (f"The attorney drafts the {pet}. {serve}",
                   f"We prepare and file your {pet} and notify your spouse."),
        "resp_m": ("The attorney drafts the response and the counter-petition, and the motion for temporary orders. "
                   "The attorney files them.",
                   "We prepare and file your response to your spouse's case, and ask the court for temporary orders."),
        "resp_nm": ("The attorney drafts and files the response and the counter-petition.",
                    "We prepare and file your response to your spouse's case."),
        "default": ("The attorney drafts and files the default documents when the other spouse does not respond.",
                    "If your spouse does not respond, we ask the court to finish the divorce without them."),
        "medprep": ("The attorney prepares the client's settlement proposal for mediation.",
                    "We prepare your proposal for mediation."),
        "cp_mediation": ("A co-pilot attorney prepares for and attends the mediation with the client. $0 add-on.",
                         "An attorney goes to mediation with you. This is included in your package."),
        "cp_default": ("A co-pilot attorney prepares for and attends the default hearing, if the court requires one. "
                       "$0 add-on.",
                       "If the court asks for a default hearing, an attorney goes with you. This is included."),
        "cp_proveup": (f"A co-pilot attorney prepares for and attends the {hearing}, if the court requires one. "
                       "$0 add-on.",
                       f"If the court asks for a {hearing}, an attorney goes with you. This is included."),
    }
    for key in ("settle_m", "settle_nmi", "settle_nmr"):
        d[key] = ("The attorney negotiates the settlement terms, and gathers and exchanges the mandatory disclosures.",
                  "We negotiate the terms of your divorce and collect the financial information from both sides.")
    for key in ("decree", "decree_nk"):
        d[key] = (f"The attorney drafts {decree}, gets the signatures, and files it to finish the divorce.",
                  "We prepare the final papers, get the signatures, and file them to finish your divorce.")
    if st == "IL":
        d["decree"] = ("The attorney drafts the allocation judgment (parenting plan), the marital settlement "
                       f"agreement and {decree}, and files them to finish the divorce.",
                       "We prepare your parenting plan, your settlement agreement and the final papers, "
                       "and file them to finish your divorce.")
    return d


def what_is_included(st, stages):
    return "\n".join(f"{title(stage)}: {', '.join(title(x) for x in STEPS[st][stage])}" for stage, _ in stages)


def scope_description(st, key):
    name, _, stages, _ = scopes_for(st)[key]
    legal, client = scope_descriptions(st)[key]
    included = (f"{name.removeprefix('Divorce ').removesuffix(' (co-pilot)')}: Prep, Appearance"
                if key in CP_SCOPES else what_is_included(st, stages))
    return {"legalDescription": legal, "clientDescription": client, "whatIsIncluded": included}


def set_descriptions(api, st, created, only=None):
    """PATCH the description of every scope already on staging. The root rolls them up in Salesforce."""
    scope_ids = {}
    for f in sorted((Path(__file__).parent / "outputs").glob(f"{ENV}_*.json")):
        scope_ids.update(json.loads(f.read_text())["created"].get("scopes", {}))
    only = only or scopes_for(st)
    for key, (name, _, stages, _) in scopes_for(st).items():
        if key not in only:
            continue
        sid = scope_ids[f"{st}:{key}"]
        live = api.get(f"/catalog/services/{sid}")
        content = dict(live["content"], description=dict(
            live["content"].get("description") or {}, **scope_description(st, key)))
        out = api.patch(f"/catalog/services/{sid}", {"modifierId": DANNY, "content": content})
        print(f"  scope {live['serviceCode']:24} v{out.get('versionId')}")


def trig(phase_no, scope_key, stage_step, nsc):
    return {"phase": phase_no, "scope": scope_key, "milestone": milestone_id(*stage_step), "nsc": nsc}


def packages_for(st):
    """Package variants. Each phase: (title, price, weight, [(scope, selection, group, weight)], [triggers])."""
    pet_triggers = [trig(1, "pet_nm", SERVED, 20)] if st == "IL" else [
        trig(1, "pet_nm", WAIVER, 1), trig(1, "pet_nm", SERVED, 20)]
    pet_m_triggers = [dict(t, scope="pet_m") for t in pet_triggers]
    default_trigger = trig(2, "default", ("Default", DEFAULT_TRIGGER_STEP[st]), 1)
    filing = ("Filing", STEPS[st]["Filing"][-1])
    alt = ("ALTERNATIVE", "resolution")
    cp_med, cp_def, cp_pro = [(k, "OPTIONAL", None, 0) for k in CP_SCOPES]
    variants = []
    decrees = [("decree", "(with children)", "WK"), ("decree_nk", "(without children)", "NK")] if st == "IL" \
        else [("decree", "", "")]
    for decree, kids, kcode in decrees:
        variants += [
            ("IM" + kcode, f"Marble Divorce Package with Mediation {kids}", "Start divorce process", [
                ("Petition", 3900, 40, [("pet_m", "REQUIRED", None, 100)], []),
                ("Drafting & negotiating terms", 3000, 50,
                 [("default", *alt, 10), ("settle_m", *alt, 60), ("medprep", *alt, 30), cp_def, cp_med],
                 pet_m_triggers),
                ("Mediation & final decree", 1500, 10, [(decree, "REQUIRED", None, 100), cp_pro],
                 [default_trigger, trig(2, "medprep", MEDIATION, 1)]),
            ]),
            ("IN" + kcode, f"Marble Divorce Package without Mediation {kids}", "Start divorce process", [
                ("Petition", 3900, 45, [("pet_nm", "REQUIRED", None, 100)], []),
                ("Drafting & negotiating terms", 3000, 55,
                 [("default", *alt, 18), ("settle_m", *alt, 55), (decree, "REQUIRED", None, 27), cp_def, cp_pro],
                 pet_triggers),
            ]),
            ("RM" + kcode, f"Marble Answer Divorce Package with Mediation {kids}", "Start divorce process", [
                ("Response", 3900, 40, [("resp_m", "REQUIRED", None, 100)], []),
                ("Drafting & negotiating terms", 3000, 50,
                 [("settle_m", "REQUIRED", None, 67), ("medprep", "OPTIONAL", None, 33), cp_med],
                 [trig(1, "resp_m", filing, 1)]),
                ("Mediation & final decree", 1500, 10, [(decree, "REQUIRED", None, 100), cp_pro],
                 [trig(2, "medprep", MEDIATION, 1)]),
            ]),
            ("RN" + kcode, f"Marble Answer Divorce Package without Mediation {kids}", "Start divorce process", [
                ("Response", 3900, 45, [("resp_nm", "REQUIRED", None, 100)], []),
                ("Drafting & negotiating terms", 3000, 55,
                 [("settle_m", "REQUIRED", None, 64), (decree, "REQUIRED", None, 36), cp_pro],
                 [trig(1, "resp_nm", filing, 1)]),
            ]),
        ]
    return [(code, name.strip(), cat, phases) for code, name, cat, phases in variants]


def eq(path, value):
    return {"path": path, "op": "equals", "value": value}


def workflow_definition(key, st, stages, triggers):
    inputs, wf_stages, deliverables = [], [], []
    for stage, weight in stages:
        steps = STEPS[st][stage]
        tasks, progress = [], []
        for i, step in enumerate(steps):
            tid = task_id(stage, step)
            status = f"service:{tid}-status"
            inputs.append({"name": f"{tid}-status", "type": "enum<INACTIVE, ACTIVE, COMPLETED>"})
            active = eq(status, "ACTIVE")
            if i:
                active = {"all": [eq(f"service:{task_id(stage, steps[i - 1])}-completed", True), active]}
            tasks.append({"id": tid, "content": {"internal": {"name": title(step)}}, "activeWhen": active, "completesWhen": eq(status, "COMPLETED"),
                          "produces": f"service:{tid}-completed"})
            progress.append({"at": round(100 * (i + 1) / len(steps)), "when": eq(f"service:{tid}-completed", True)})
        milestones = [{"id": milestone_id(s, step), "when": eq(f"service:{task_id(s, step)}-completed", True),
                       "produces": f"service:{milestone_id(s, step)}"}
                      for s, step in triggers if s == stage]
        wf_stages.append({"id": slug(stage), "content": {"internal": {"name": title(stage)}}, "tasks": tasks, "milestones": milestones, "automations": []})
        deliverables.append({"id": slug(stage), "weight": weight, "progress": progress})
    return {"id": key, "kind": "SERVICE", "inputs": inputs, "stages": wf_stages, "deliverables": deliverables}


def service_payload(st, code, name, client_name, category, properties, extra, description=None):
    desc = (f"{STATE_NAMES[st]} divorce package, Package 2.0 build from the V1 draft "
            f"(2026-11-08). Prices are TX placeholders.")
    return {
        "modifierId": DANNY,
        "serviceCode": code,
        "serviceTypeName": NAME_PREFIX + name,
        "metadata": {"createdById": DANNY, "status": "ACTIVE"},
        "content": {
            "practiceAreaId": PRACTICE_AREA, "firm": "Marble", "category": category,
            "clientFacingName": client_name,
            "description": {"legalDescription": desc, "clientDescription": client_name, "whatComesNext": [],
                            **(description or {})},
            "isRequiresAdditionalExpenseForClient": False, "isAddendumProduct": False, "isLastService": False,
        },
        "stateInfo": {st: {}},
        "properties": properties,
        "isLikelyToRepeat": False,
        "includesAppearance": False,
        "serviceResources": [],
        "elements": {"isProcessOfServiceRequired": True, "isNotaryRequired": False,
                     "isCommunicationsWithOpposingPartyRequired": True},
        "requiresAdditionalInfo": False,
        "postWorkExpectedExternalResponseInDays": 0,
        **extra,
    }


class Api:
    def __init__(self, apply, log):
        self.apply, self.log, self.fake = apply, log, 0
        self.existing, self.existing_wf = {}, set()

    def post(self, path, body):
        code = body.get("serviceCode") if path == "/catalog/services" else None
        if code in self.existing:
            print(f"  (exists) {code} {self.existing[code]}")
            return {"serviceTypeId": self.existing[code]}
        if path == "/catalog/workflow-templates" and body["templateKey"] in self.existing_wf:
            return {}
        return self.write("POST", path, body)

    def load_existing(self):
        """Service codes and workflow keys created by earlier --apply runs in this env."""
        self.existing, self.existing_wf = {}, set()
        for f in sorted((Path(__file__).parent / "outputs").glob(f"{ENV}_*.json")):
            for e in json.loads(f.read_text())["log"]:
                if e["path"] == "/catalog/services" and e.get("method", "POST") == "POST":
                    self.existing[e["body"]["serviceCode"]] = e["response"]["serviceTypeId"]
                elif e["path"] == "/catalog/workflow-templates":
                    self.existing_wf.add(e["body"]["templateKey"])

    def patch(self, path, body):
        return self.write("PATCH", path, body)

    def write(self, method, path, body):
        if not self.apply:
            self.fake += 1
            return {"serviceTypeId": f"DRYRUN{self.fake:04d}", "id": f"DRYRUN{self.fake:04d}"}
        out = self.send(method, path, body)
        self.log.append({"method": method, "path": path, "body": body, "response": out})
        return out

    def get(self, path):
        return self.send("GET", path, None)

    @staticmethod
    def send(method, path, body):
        req = urllib.request.Request(BASE + path, json.dumps(body).encode() if body is not None else None,
                                     method=method,
                                     headers={"x-api-key": API_KEY, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as resp:
                return json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            sys.exit(f"{method} {path} failed {e.code}: {e.read().decode()[:2000]}")


def post_workflows(api, st, created):
    for name, wf_suffix, stages, triggers in scopes_for(st).values():
        wf_key = f"{st.lower()}-divorce-{wf_suffix}"
        out = api.post("/catalog/workflow-templates", {
            "kind": "SERVICE", "templateKey": wf_key, "createdBy": DANNY,
            "definition": workflow_definition(wf_key, st, stages, triggers)})
        created["workflows"].append(wf_key)
        print(f"  workflow {wf_key:60} v{out.get('version')}")


def create_scope(api, st, key, created):
    """Post the scope's workflow template, then the scope. Returns the scope serviceTypeId."""
    name, wf_suffix, stages, triggers = scopes_for(st)[key]
    wf_key = f"{st.lower()}-divorce-{wf_suffix}"
    api.post("/catalog/workflow-templates", {
        "kind": "SERVICE", "templateKey": wf_key, "createdBy": DANNY,
        "definition": workflow_definition(wf_key, st, stages, triggers)})
    cp = key in CP_SCOPES
    code = f"{st}PKG-S-{key.upper().replace('_', '-')}"
    out = api.post("/catalog/services", service_payload(
        st, code, f"{name} [{st} pkg]", name.replace(" (co-pilot)", ""), "Start divorce process",
        ["SCOPE", "EXPRESS"] + (["CO_PILOT"] if cp else []),
        {"workflowTemplateKey": wf_key, "pricing": {}, "includesAppearance": cp},
        description=scope_description(st, key)))
    created["workflows"].append(wf_key)
    created["scopes"][f"{st}:{key}"] = out["serviceTypeId"]
    print(f"  scope {code:24} {out['serviceTypeId']}  wf={wf_key}")
    return out["serviceTypeId"]


def built_packages():
    """Package and phase ids from the earlier --apply runs."""
    packages = {}
    for f in sorted((Path(__file__).parent / "outputs").glob(f"{ENV}_*.json")):
        packages.update(json.loads(f.read_text())["created"].get("packages", {}))
    return packages


def add_cp(api, st, created):
    """Create the CO_PILOT scopes and add them to the phases of the packages already on staging."""
    cp_ids = {key: create_scope(api, st, key, created) for key in CP_SCOPES}
    built = built_packages()
    for vcode, _, _, phases in packages_for(st):
        phase_ids = built[f"{st}:{vcode}"]["phases"]
        for n, (_, _, _, comp, _) in enumerate(phases, 1):
            new = [{"serviceTypeId": cp_ids[s], "selection": sel, "weight": w}
                   for s, sel, _, w in comp if s in CP_SCOPES]
            if not new:
                continue
            live = api.get(f"/catalog/services/{phase_ids[n - 1]}")
            have = {str(e["serviceTypeId"]) for e in live["composition"]}
            composition = live["composition"] + [e for e in new if e["serviceTypeId"] not in have]
            out = api.patch(f"/catalog/services/{phase_ids[n - 1]}", {"modifierId": DANNY, "composition": composition})
            print(f"  phase {live['serviceCode']:18} v{out.get('versionId')}  +{[s for s, *_ in comp if s in CP_SCOPES]}")


def phase_shape(phase):
    """Two phases with the same shape are interchangeable."""
    comp = tuple(sorted((str(e["serviceTypeId"]), e["selection"], e.get("alternativeGroup"), e["weight"])
                        for e in phase["composition"]))
    return phase["content"].get("clientFacingName"), phase["pricing"].get("price"), comp


def reuse_phases(api, st, created):
    """Inside one state, point every root at one phase per shape and set the unused phases INACTIVE."""
    built = {k: v for k, v in built_packages().items() if k.startswith(f"{st}:")}
    phases, roots = {}, {}
    for key, pkg in built.items():
        roots[key] = api.get(f"/catalog/services/{pkg['root']}")
        for e in roots[key]["composition"]:
            sid = str(e["serviceTypeId"])
            phases.setdefault(sid, api.get(f"/catalog/services/{sid}"))
    users = {}
    for key, root in roots.items():
        for e in root["composition"]:
            users.setdefault(str(e["serviceTypeId"]), []).append(key.split(":")[1])
    canonical, groups = {}, {}
    for sid, phase in phases.items():
        groups.setdefault(phase_shape(phase), []).append(sid)
    for sids in groups.values():
        for sid in sids:
            canonical[sid] = sids[0]
    for key, root in roots.items():
        composition = [dict(e, serviceTypeId=canonical[str(e["serviceTypeId"])],
                            **({"triggers": [dict(t, phaseServiceTypeId=canonical[str(t["phaseServiceTypeId"])])
                                             for t in e["triggers"]]} if e.get("triggers") else {}))
                       for e in root["composition"]]
        if composition != root["composition"]:
            out = api.patch(f"/catalog/services/{root['serviceTypeId']}", {"modifierId": DANNY, "composition": composition})
            print(f"  root  {root['serviceCode']:18} v{out.get('versionId')}")
    for sids in groups.values():
        keep = phases[sids[0]]
        codes = [c for sid in sids for c in users[sid]]
        if len(sids) > 1:
            name = re.sub(r" \S+$", " " + "/".join(codes), keep["serviceTypeName"])
            out = api.patch(f"/catalog/services/{sids[0]}", {"modifierId": DANNY, "serviceTypeName": name})
            print(f"  phase {keep['serviceCode']:18} shared by {codes}  v{out.get('versionId')}")
        for sid in sids[1:]:
            metadata = dict(phases[sid]["metadata"], status="INACTIVE")
            api.patch(f"/catalog/services/{sid}", {"modifierId": DANNY, "metadata": metadata})
            print(f"  phase {phases[sid]['serviceCode']:18} INACTIVE")
    created["packages"].update({k: dict(v, phases=[canonical[p] for p in v["phases"]]) for k, v in built.items()})


def merge_settlement(api, st, created):
    """Point every phase at the one settlement scope and set the two old variants INACTIVE (2026-11-12)."""
    scope_ids = {}
    for f in sorted((Path(__file__).parent / "outputs").glob(f"{ENV}_*.json")):
        scope_ids.update(json.loads(f.read_text())["created"].get("scopes", {}))
    keep = scope_ids[f"{st}:settle_m"]
    drop = {scope_ids[f"{st}:{k}"] for k in ("settle_nmi", "settle_nmr")}
    phase_ids = {p for v in built_packages().values() if v["root"] for p in v["phases"]}
    for k, v in built_packages().items():
        if not k.startswith(f"{st}:"):
            continue
        root = api.get(f"/catalog/services/{v['root']}")
        phase_ids.update(str(e["serviceTypeId"]) for e in root["composition"])
    for pid in sorted(phase_ids):
        phase = api.get(f"/catalog/services/{pid}")
        if not any(str(e["serviceTypeId"]) in drop for e in phase["composition"]):
            continue
        composition = [dict(e, serviceTypeId=keep) if str(e["serviceTypeId"]) in drop else e
                       for e in phase["composition"]]
        out = api.patch(f"/catalog/services/{pid}", {"modifierId": DANNY, "composition": composition})
        print(f"  phase {phase['serviceCode']:18} v{out.get('versionId')}")
    for sid in drop:
        scope = api.get(f"/catalog/services/{sid}")
        api.patch(f"/catalog/services/{sid}", {"modifierId": DANNY,
                                               "metadata": dict(scope["metadata"], status="INACTIVE")})
        print(f"  scope {scope['serviceCode']:18} INACTIVE")


def build_state(api, st, created):
    tag = f"[{st} pkg]"
    scope_ids = {}
    for key in scopes_for(st):
        scope_ids[key] = create_scope(api, st, key, created)

    def shape(title, price, scopes):
        return title, price, tuple(sorted(map(str, scopes)))

    users = {}
    for vcode, _, _, phases in packages_for(st):
        for title, price, _, scopes, _ in phases:
            users.setdefault(shape(title, price, scopes), []).append(vcode)
    shared = {}
    for vcode, name, category, phases in packages_for(st):
        phase_ids, entries = [], []
        for n, (title, price, weight, scopes, triggers) in enumerate(phases, 1):
            key = shape(title, price, scopes)
            if key not in shared:
                composition = [{"serviceTypeId": scope_ids[s], "selection": sel, "weight": w,
                                **({"alternativeGroup": grp} if grp else {})} for s, sel, grp, w in scopes]
                code = f"{st}PKG-{vcode}-P{n}"
                out = api.post("/catalog/services", service_payload(
                    st, code, f"Divorce phase {n} · {title} {tag} {'/'.join(users[key])}", title, category,
                    ["PHASE", "EXPRESS"],
                    {"composition": composition, "pricing": {"attorneyFee": 0, "approximateFilingFees": 0,
                                                             "price": price, "hasCoCounselPayout": False}}))
                shared[key] = out["serviceTypeId"]
                print(f"  phase {code:22} {shared[key]}  {'/'.join(users[key])}")
            phase_ids.append(shared[key])
            entries.append({"serviceTypeId": phase_ids[-1], "selection": "REQUIRED", "weight": weight,
                            **({"triggers": [{"phaseServiceTypeId": phase_ids[t["phase"] - 1],
                                              "serviceTypeId": scope_ids[t["scope"]],
                                              "workflowMilestoneId": t["milestone"],
                                              "nscDelayDays": t["nsc"]} for t in triggers]} if triggers else {})})
        code = f"{st}PKG-{vcode}-ROOT"
        out = api.post("/catalog/services", service_payload(
            st, code, f"{name} {tag}", name.split(" (")[0], category, ["PACKAGE_ROOT", "EXPRESS", "CKC_FIRST"],
            {"composition": entries,
             "pricing": {"attorneyFee": 1250, "approximateFilingFees": 400, "hasCoCounselPayout": True}}))
        created["packages"][f"{st}:{vcode}"] = {"root": out["serviceTypeId"], "phases": phase_ids, "name": name}
        print(f"  package {code:22} {out['serviceTypeId']}  {name}  phases={phase_ids}")


def check():
    """Self-check of the trigger rules on the plan, with no network."""
    for st in STEPS:
        scopes = scopes_for(st)
        for key, (_, _, stages, triggers) in scopes.items():
            assert sum(w for _, w in stages) == 100, (st, key)
            assert key in scope_descriptions(st), (st, key)
            for stage, step in triggers:
                assert stage in dict(stages) and step in STEPS[st][stage], (st, key, stage, step)
        for vcode, _, _, phases in packages_for(st):
            assert sum(p[2] for p in phases) == 100, (st, vcode)
            for n, (_, _, _, comp, triggers) in enumerate(phases, 1):
                assert sum(c[3] for c in comp) == 100, (st, vcode, n)
                for t in triggers:
                    assert t["phase"] < n, (st, vcode, n, t)
                    watched = [c[0] for c in phases[t["phase"] - 1][3]]
                    assert t["scope"] in watched, (st, vcode, n, t)
                    ms = [milestone_id(*x) for x in scopes[t["scope"]][3]]
                    assert t["milestone"] in ms, (st, vcode, n, t)
    print("self-check ok")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="write (default: dry run)")
    parser.add_argument("--states", default="AZ,GA,IL")
    parser.add_argument("--env", choices=ENVS, default="staging")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--workflows-only", action="store_true",
                      help="post a new version of each workflow template; do not create services")
    mode.add_argument("--add-cp", action="store_true",
                      help="create the CO_PILOT scopes and add them to the phases already on staging")
    mode.add_argument("--reuse-phases", action="store_true",
                      help="share identical phases between the packages of one state")
    mode.add_argument("--merge-settlement", action="store_true",
                      help="use one Settlement & Disclosures scope per state")
    mode.add_argument("--descriptions", action="store_true",
                      help="set the description of every scope already on staging")
    args = parser.parse_args()
    global ENV
    ENV = args.env
    globals().update(ENVS[ENV])
    print(f"env={ENV} base={BASE}")
    check()
    log, created = [], {"workflows": [], "scopes": {}, "packages": {}}
    api = Api(args.apply, log)
    if not (args.workflows_only or args.add_cp or args.descriptions or args.reuse_phases or args.merge_settlement):
        api.load_existing()
    try:
        for st in args.states.split(","):
            print(f"== {st}")
            step = (post_workflows if args.workflows_only else add_cp if args.add_cp
                    else set_descriptions if args.descriptions
                    else reuse_phases if args.reuse_phases
                    else merge_settlement if args.merge_settlement else build_state)
            step(api, st, created)
    finally:
        if args.apply:
            write_output(created, log)


def write_output(created, log):
    if True:
        out_dir = Path(__file__).parent / "outputs"
        out_dir.mkdir(exist_ok=True)
        path = out_dir / f"{ENV}_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"
        path.write_text(json.dumps({"created": created, "log": log}, indent=1))
        print(f"wrote {path}")


if __name__ == "__main__":
    main()
