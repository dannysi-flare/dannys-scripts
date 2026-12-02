#!/usr/bin/env python3
"""Write Jeremy's package language (AZ/GA/IL Divorce Package Language sheets, 2026-11-19) to the v2 packages.

Roots and included add-ons (co-pilot scopes): name, client-facing name and the six description fields.
Phases: the installment title (clientFacingName) and "What's included". Prices, taglines, demo content
and weights are not written. Dry run by default; --apply writes.

    python3 apply_language.py --env staging --sheets language/ [--apply]
"""
import argparse
import json
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import build_packages as bp
from build_packages import Api

FIELDS = {"Legal description": "legalDescription", "Client description": "clientDescription",
          "Sales description": "salesDescription", "What happens next": "whatHappensNext",
          "What is included": "whatIsIncluded", "What is not included": "whatIsNotIncluded"}
INCL = {"AZ Incl - RMC": "AZPKG-S-CP-RMC", "AZ Incl - Status Conferences": "AZPKG-S-CP-STATUS",
        "AZ Incl - Default Hearing": "AZPKG-S-CP-DEFAULT", "AZ Incl - Mediation 1hr": "AZPKG-S-CP-MEDIATION",
        "GA Incl - Status Conferences": "GAPKG-S-CP-STATUS", "GA Incl - Mediation": "GAPKG-S-CP-MEDIATION",
        "GA Incl - Final Hearing": "GAPKG-S-CP-PROVEUP", "GA Incl - Publication Hearing": "GAPKG-S-CP-PUBLICATION",
        "IL Incl - Court Appearances": "ILPKG-S-CP-APPEAR", "IL Incl - Prove-up Hearing": "ILPKG-S-CP-PROVEUP",
        "IL Incl - Default Prove-up": "ILPKG-S-CP-DEFAULT"}
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}


def read_xlsx(path):
    """Sheet name -> [(column A, column B)]."""
    z = zipfile.ZipFile(path)
    text = lambda el: "".join(t.text or "" for t in el.iter(f"{{{NS['m']}}}t"))
    shared = [text(si) for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", NS)]
    rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
    out = {}
    for s in ET.fromstring(z.read("xl/workbook.xml")).find("m:sheets", NS):
        target = rels[s.get(f"{{{NS['r']}}}id")].lstrip("/")
        rows = []
        for row in ET.fromstring(z.read(target if target.startswith("xl/") else "xl/" + target)).iter(f"{{{NS['m']}}}row"):
            cells = {}
            for c in row.findall("m:c", NS):
                v, inline = c.find("m:v", NS), c.find("m:is", NS)
                val = (shared[int(v.text)] if c.get("t") == "s" else v.text) if v is not None else \
                    (text(inline) if inline is not None else None)
                cells[re.match(r"[A-Z]+", c.get("r")).group()] = val
            rows.append((cells.get("A"), cells.get("B")))
        out[s.get("name")] = rows
    return out


def wanted(st, rows):
    """(service code, serviceTypeName, content fields, [(phase title, what's included)]) from one tab."""
    kv = {a: b for a, b in rows if a and b}
    name, _, code = kv["Service name"].partition(" · ")
    desc = {k: kv[f].strip() for f, k in FIELDS.items() if (kv.get(f) or "").strip() not in ("", "-")}
    titles = [b for a, b in rows if a == "Title"]
    included = [b for a, b in rows if a == "What's included"]
    phases = list(zip(titles, included)) if code.strip().endswith("-ROOT") else []
    return code.strip(), f"{bp.NAME_PREFIX}{name.strip()} [{st} pkg]", kv["Client-facing name"].strip(), desc, phases


def norm(s):
    return re.sub(r"\s+", " ", s or "").strip()


def update(api, sid, name, client, desc):
    live = api.get(f"/catalog/services/{sid}")
    content = live["content"]
    old = content.get("description") or {}
    changes = [k for k, v in desc.items() if norm(old.get(k)) != norm(v)]
    if norm(content.get("clientFacingName")) != norm(client):
        changes.append("clientFacingName")
    body = {"modifierId": bp.DANNY, "content": dict(content, clientFacingName=client, description=dict(old, **desc))}
    if name and live["serviceTypeName"] != name:
        changes.append("serviceTypeName")
        body["serviceTypeName"] = name
    print(f"  {live['serviceCode']:24} {', '.join(changes) or 'no change'}")
    if changes:
        api.patch(f"/catalog/services/{sid}", body)
    return live


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--env", choices=bp.ENVS, default="staging")
    parser.add_argument("--sheets", type=Path, required=True, help="folder with AZ.xlsx, GA.xlsx, IL.xlsx")
    args = parser.parse_args()
    bp.ENV = args.env
    vars(bp).update(bp.ENVS[args.env])
    print(f"env={bp.ENV} base={bp.BASE} apply={args.apply}")
    log = []
    api = Api(args.apply, log)
    api.load_existing()
    ids = api.existing
    try:
        for st in ("AZ", "GA", "IL"):
            print(f"== {st}")
            phases = {}
            for tab, rows in read_xlsx(args.sheets / f"{st}.xlsx").items():
                if "add ons" in tab:
                    continue
                code, name, client, desc, phase_rows = wanted(st, rows)
                code = INCL.get(tab, code)
                live = update(api, ids[code], name, client, desc)
                for entry, (title, included) in zip(live.get("composition") or [], phase_rows):
                    phases.setdefault(entry["serviceTypeId"], set()).add((title.strip(), included.strip()))
            for pid, texts in phases.items():
                if len(texts) > 1:
                    print(f"  phase {pid} skipped: the SKUs that share it disagree: {sorted(t for t, _ in texts)}")
                    continue
                (title, included), = texts
                update(api, pid, None, title, {"whatIsIncluded": included})
    finally:
        if args.apply:
            bp.write_output({"language": True}, log)


if __name__ == "__main__":
    main()
