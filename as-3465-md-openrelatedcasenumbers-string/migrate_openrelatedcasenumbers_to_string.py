#!/usr/bin/env python3
"""
AS-3465 — Change docoloco field `openRelatedCaseNumbers` from number -> string.

The field is a "case number", but it was modelled as `type: number`, which renders
the wrong UI component ("amount") instead of a free-text field. The "amount" component
is derived purely from `type: number`; there is no separate `flare_uiComponent` attribute,
so flipping `type` to `string` is the whole UI change.

This is the standard docoloco THREE-LAYER change — the same string/type lives in three
independent places, and missing any one leaves the system inconsistent:

  1. SCHEMA  — the Docoloco Schema `$defs.openRelatedCaseNumbers.type`. Edited via the
               data-collection API (GET/PUT /data-collection/data-schemas/<id>).
  2. FORMS   — every form INLINES its own copy of the property in `schema.properties`;
               a schema edit does NOT propagate. Each affected form is patched via the
               API (GET/PUT /data-collection/forms/<id>). Discovered dynamically.
  3. DATAPOINTS — already-stored user answers in `data-collection.datapoints` hold a
               numeric value and must be converted to the string form. This is the only
               layer touched by direct Mongo write.

Safety model (mirrors AS-3316 / AS-3284):
  - DRY-RUN by default; only `--apply` writes. A production dry-run produces the full
    audit against real data with read-only creds.
  - Idempotent — re-running skips anything already `string`.
  - Source value of every datapoint is logged (old -> new) so revert_migration.py can
    restore exactly what was changed.
  - Schema/form PUTs verify the ONLY change is this one field's type (def/property counts
    unchanged) before writing.

Connections:
  - API:   host per --env, header `x-api-key`. Key from --api-key or env
           DATA_COLLECTION_API_KEY / DC_API_KEY. (Staging key lives in ~/.claude/.claude.local.md.)
  - Mongo: MONGODB_STAGING_URI / MONGODB_PRODUCTION_URI from env, or --uri.
           (production requires the VPN and a write cred for --apply.)

Usage:
  # Full dry-run on staging (all three phases)
  python migrate_openrelatedcasenumbers_to_string.py --env staging

  # Apply on staging
  python migrate_openrelatedcasenumbers_to_string.py --env staging --apply

  # Just one phase
  python migrate_openrelatedcasenumbers_to_string.py --env staging --phase datapoints --apply

  # Production (after staging is verified)
  python migrate_openrelatedcasenumbers_to_string.py --env production --apply
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import pymongo

FIELD = "openRelatedCaseNumbers"

SCHEMA_BY_ENV = {
    "staging": "66dee37286565b000812bb21",
    "production": "66dec1950af2fa0007b0e36a",
}
HOST_BY_ENV = {
    "staging": "https://api.artemis.flaretechnologies.com",
    "production": "https://api.platform.flaretechnologies.com",
}

DB_NAME = "data-collection"
COLLECTION = "datapoints"


# --------------------------------------------------------------------------- API helpers
def api_get(host, path, api_key, timeout=60):
    url = host + path
    req = urllib.request.Request(url, headers={"x-api-key": api_key})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def api_put(host, path, api_key, body, timeout=120):
    url = host + path
    data = json.dumps(body).encode()
    req = urllib.request.Request(
        url, data=data, method="PUT",
        headers={"x-api-key": api_key, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode()
        return json.loads(raw) if raw.strip() else {}


# --------------------------------------------------------------------------- conversion
def num_to_str(v):
    """Smart number -> string. Integer-valued doubles drop the `.0`.
    Returns None when v is not a (non-bool) number — caller decides how to log it."""
    if isinstance(v, bool):          # bool is a subclass of int — never a case number
        return None
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if v.is_integer():
            return str(int(v))
        s = ("%f" % v).rstrip("0").rstrip(".")   # avoid scientific notation
        return s
    return None


def is_emptyish(v):
    return v is None or (isinstance(v, str) and v.strip() == "") or v == []


# --------------------------------------------------------------------------- schema phase
def run_schema(args, host, api_key, schema_id, logf, stats):
    print(f"\n--- PHASE: schema ({FIELD} type number->string) ---")
    resp = api_get(host, "/data-collection/data-schemas?keys[]=" +
                   urllib.parse.quote("Docoloco Schema"), api_key)
    s = resp["dataSchemas"][0]
    sid = s["id"]
    schema = s["schema"]
    defs = schema.get("$defs", {})
    before_defs = len(defs)
    field_def = defs.get(FIELD)

    rec = {"phase": "schema", "schemaId": sid, "defsCount": before_defs}
    if field_def is None:
        rec.update(action="skipped", reason="field_not_in_schema")
        print(f"  {FIELD} not present in schema $defs — nothing to do.")
        logf.write(json.dumps(rec, default=str) + "\n"); return
    old_type = field_def.get("type")
    rec["oldType"] = old_type
    if old_type == "string":
        stats["schema_already"] += 1
        rec.update(action="skipped", reason="already_string")
        print(f"  {FIELD}.type already 'string' — idempotent skip.")
        logf.write(json.dumps(rec, default=str) + "\n"); return
    if old_type != "number":
        rec.update(action="skipped", reason=f"unexpected_type:{old_type}")
        print(f"  WARNING: {FIELD}.type is '{old_type}', not 'number'. Skipping (manual review).")
        logf.write(json.dumps(rec, default=str) + "\n"); return

    field_def["type"] = "string"
    # safety: only this one field's type changed; def count is identical
    assert len(schema.get("$defs", {})) == before_defs, "def count changed!"
    assert schema["$defs"][FIELD]["type"] == "string"
    rec.update(newType="string")
    print(f"  {FIELD}.type: number -> string  ($defs unchanged: {before_defs})")

    if args.apply:
        body = {"name": s.get("name", "docoloco"),
                "key": s.get("key", "Docoloco Schema"),
                "schema": schema}
        out = api_put(host, f"/data-collection/data-schemas/{sid}", api_key, body)
        ok = bool(out.get("id")) and not out.get("error") and not out.get("statusCode")
        rec.update(action="updated" if ok else "error", apiResponseId=out.get("id"),
                   apiError=out.get("error") or out.get("message"))
        stats["schema_updated"] += 1 if ok else 0
        stats["errors"] += 0 if ok else 1
        print(f"  PUT schema -> {'OK' if ok else 'ERROR: ' + json.dumps(out)[:300]}")
    else:
        rec.update(action="would_update")
    logf.write(json.dumps(rec, default=str) + "\n")


# --------------------------------------------------------------------------- forms phase
def discover_form_ids(mongo_db):
    """Return [(id, key)] for every form whose inlined schema has FIELD as a property.
    Cheap string pre-filter, then precise parse. Read-only."""
    out = []
    for f in mongo_db["forms"].find(
            {"dataSchema": {"$regex": FIELD}}, {"key": 1, "dataSchema": 1}):
        try:
            sch = json.loads(f["dataSchema"])
        except Exception:
            continue
        prop = (sch.get("properties") or {}).get(FIELD)
        if isinstance(prop, dict):           # it's an actual property, not just a condition ref
            out.append((str(f["_id"]), f.get("key")))
    return out


def run_forms(args, host, api_key, mongo_db, logf, stats):
    print(f"\n--- PHASE: forms ({FIELD} property type number->string) ---")
    if args.forms:
        candidates = [(fid, None) for fid in args.forms]
        print(f"  using {len(candidates)} form id(s) from --forms")
    else:
        candidates = discover_form_ids(mongo_db)
        print(f"  discovered {len(candidates)} form(s) inlining {FIELD}:")
        for fid, k in candidates:
            print(f"    - {k!r}  ({fid})")

    for fid, _ in candidates:
        rec = {"phase": "form", "formId": fid}
        try:
            f = api_get(host, f"/data-collection/forms/{fid}", api_key)
        except Exception as ex:
            stats["errors"] += 1
            rec.update(action="error", reason="get_failed", error=str(ex))
            logf.write(json.dumps(rec, default=str) + "\n")
            print(f"  {fid}: GET failed: {ex}"); continue

        key = f.get("key")
        rec["formKey"] = key
        schema = f.get("schema") or {}
        props = schema.get("properties") or {}
        before_props = len(props)
        prop = props.get(FIELD)
        if not isinstance(prop, dict):
            rec.update(action="skipped", reason="field_not_a_property")
            logf.write(json.dumps(rec, default=str) + "\n")
            print(f"  {key!r}: {FIELD} not a property — skip."); continue
        old_type = prop.get("type")
        rec["oldType"] = old_type
        if old_type == "string":
            stats["forms_already"] += 1
            rec.update(action="skipped", reason="already_string")
            logf.write(json.dumps(rec, default=str) + "\n")
            print(f"  {key!r}: already string — skip."); continue
        if old_type != "number":
            rec.update(action="skipped", reason=f"unexpected_type:{old_type}")
            logf.write(json.dumps(rec, default=str) + "\n")
            print(f"  {key!r}: type '{old_type}' (not number) — skip (manual review)."); continue

        prop["type"] = "string"             # preserves flare_condition / flare_required / etc.
        assert len(schema.get("properties", {})) == before_props
        assert schema["properties"][FIELD]["type"] == "string"
        rec.update(newType="string", propsCount=before_props)
        print(f"  {key!r}: {FIELD}.type number -> string  (properties unchanged: {before_props})")

        if args.apply:
            body = {"name": f.get("name"), "key": key,
                    "dataSchemaId": f.get("dataSchemaId"), "schema": schema}
            try:
                out = api_put(host, f"/data-collection/forms/{fid}", api_key, body)
                ok = bool(out.get("id")) and not out.get("error") and not out.get("statusCode")
                rec.update(action="updated" if ok else "error",
                           apiError=out.get("error") or out.get("message"))
                stats["forms_updated"] += 1 if ok else 0
                stats["errors"] += 0 if ok else 1
                print(f"    PUT -> {'OK' if ok else 'ERROR: ' + json.dumps(out)[:300]}")
            except Exception as ex:
                stats["errors"] += 1
                rec.update(action="error", error=str(ex))
                print(f"    PUT failed: {ex}")
        else:
            rec.update(action="would_update")
        logf.write(json.dumps(rec, default=str) + "\n")


# --------------------------------------------------------------------------- datapoints phase
def plan_doc(doc):
    """Return list of changes for one datapoints doc:
       [{groupSchemaId, entrySchemaId, contextId, contextType, oldValue, newValue}], skips[]"""
    changes, skips = [], []
    # uniqueness guard: identify each FIELD entry by (groupSchemaId, entrySchemaId,
    # contextType, contextId). If two entries share that tuple we cannot target one
    # safely with arrayFilters, so we skip the whole doc and flag it.
    seen = {}
    for g in doc.get("dataPoints", []):
        gsid = g.get("dataSchemaId")
        for e in g.get("dataPoints", []):
            if e.get("key") != FIELD:
                continue
            v = e.get("value")
            tup = (gsid, e.get("dataSchemaId"), e.get("contextType"), e.get("contextId"))
            seen[tup] = seen.get(tup, 0) + 1
            if isinstance(v, str):
                skips.append({"reason": "already_string", "value": v}); continue
            if is_emptyish(v):
                skips.append({"reason": "empty", "value": v}); continue
            nv = num_to_str(v)
            if nv is None:
                skips.append({"reason": "non_numeric_value", "valueType": type(v).__name__,
                              "value": v}); continue
            changes.append({"groupSchemaId": gsid, "entrySchemaId": e.get("dataSchemaId"),
                            "contextType": e.get("contextType"), "contextId": e.get("contextId"),
                            "oldValue": v, "newValue": nv})
    ambiguous = [t for t, n in seen.items() if n > 1]
    return changes, skips, ambiguous


def run_datapoints(args, mongo_db, logf, stats):
    print(f"\n--- PHASE: datapoints ({FIELD} value number->string) ---")
    col = mongo_db[COLLECTION]
    q = {"dataPoints.dataPoints.key": FIELD}
    if args.user:
        q["userId"] = args.user
    total = col.count_documents(q)
    print(f"  candidate docs: {total}")
    now = datetime.now(timezone.utc)

    cursor = col.find(q, {"userId": 1, "dataPoints": 1},
                      no_cursor_timeout=True).batch_size(200)
    try:
        for doc in cursor:
            if args.limit and stats["dp_scanned"] >= args.limit:
                break
            stats["dp_scanned"] += 1
            uid = doc.get("userId")
            changes, skips, ambiguous = plan_doc(doc)
            rec = {"phase": "datapoint", "userId": uid, "_id": str(doc["_id"])}

            if ambiguous:
                stats["dp_ambiguous"] += 1
                rec.update(action="skipped", reason="ambiguous_entries",
                           ambiguousTuples=[list(t) for t in ambiguous],
                           changes=changes, skips=skips)
                logf.write(json.dumps(rec, default=str) + "\n"); continue
            if not changes:
                stats["dp_nochange"] += 1
                rec.update(action="skipped", reason="nothing_to_convert", skips=skips)
                logf.write(json.dumps(rec, default=str) + "\n"); continue

            rec.update(action="converted", changes=changes, skips=skips)
            if args.apply:
                try:
                    for ch in changes:
                        col.update_one(
                            {"_id": doc["_id"]},
                            {"$set": {"dataPoints.$[g].dataPoints.$[e].value": ch["newValue"],
                                      "dataPoints.$[g].dataPoints.$[e].updatedAt": now}},
                            array_filters=[
                                {"g.dataSchemaId": ch["groupSchemaId"]},
                                {"e.key": FIELD, "e.dataSchemaId": ch["entrySchemaId"],
                                 "e.contextType": ch["contextType"],
                                 "e.contextId": ch["contextId"]}])
                    stats["dp_converted"] += 1
                    stats["dp_values"] += len(changes)
                except Exception as ex:
                    stats["errors"] += 1
                    rec.update(action="error", error=str(ex))
                    logf.write(json.dumps(rec, default=str) + "\n"); continue
            else:
                stats["dp_converted"] += 1
                stats["dp_values"] += len(changes)
            logf.write(json.dumps(rec, default=str) + "\n")
    finally:
        cursor.close()


# --------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="AS-3465 openRelatedCaseNumbers number->string migration")
    ap.add_argument("--env", choices=["staging", "production"], default="staging")
    ap.add_argument("--phase", choices=["schema", "forms", "datapoints", "all"], default="all")
    ap.add_argument("--apply", action="store_true", help="actually write (default: dry-run)")
    ap.add_argument("--api-key", help="x-api-key (or env DATA_COLLECTION_API_KEY / DC_API_KEY)")
    ap.add_argument("--uri", help="override mongo URI")
    ap.add_argument("--forms", nargs="*", help="explicit form ids (skip Mongo discovery)")
    ap.add_argument("--user", help="restrict datapoints to one userId (testing)")
    ap.add_argument("--limit", type=int, default=0, help="datapoints: process at most N docs")
    ap.add_argument("--out-dir", default=os.path.dirname(os.path.abspath(__file__)))
    args = ap.parse_args()

    schema_id = SCHEMA_BY_ENV[args.env]
    host = HOST_BY_ENV[args.env]
    need_api = args.phase in ("schema", "forms", "all")
    need_mongo = args.phase in ("forms", "datapoints", "all")

    api_key = args.api_key or os.environ.get("DATA_COLLECTION_API_KEY") or os.environ.get("DC_API_KEY")
    if need_api and not api_key:
        sys.exit("No API key. Pass --api-key or set DATA_COLLECTION_API_KEY / DC_API_KEY "
                 "(staging key is in ~/.claude/.claude.local.md).")

    mongo_db = None
    if need_mongo:
        uri = args.uri or os.environ.get(
            "MONGODB_STAGING_URI" if args.env == "staging" else "MONGODB_PRODUCTION_URI")
        if not uri:
            sys.exit("No URI. Set MONGODB_%s_URI or pass --uri" % args.env.upper())
        if "/" + DB_NAME not in uri:
            uri = uri.replace("/marble?", "/%s?" % DB_NAME)
        mongo_db = pymongo.MongoClient(uri, serverSelectionTimeoutMS=20000)[DB_NAME]

    mode = "APPLY" if args.apply else "DRY-RUN"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    os.makedirs(args.out_dir, exist_ok=True)
    log_path = os.path.join(args.out_dir, f"migration_log_{args.env}_{args.phase}_{stamp}.jsonl")
    logf = open(log_path, "w")

    stats = dict(schema_updated=0, schema_already=0, forms_updated=0, forms_already=0,
                 dp_scanned=0, dp_converted=0, dp_values=0, dp_nochange=0,
                 dp_ambiguous=0, errors=0)

    print(f"=== AS-3465 migration [{mode}] env={args.env} phase={args.phase} ===")
    try:
        if args.phase in ("schema", "all"):
            run_schema(args, host, api_key, schema_id, logf, stats)
        if args.phase in ("forms", "all"):
            run_forms(args, host, api_key, mongo_db, logf, stats)
        if args.phase in ("datapoints", "all"):
            run_datapoints(args, mongo_db, logf, stats)
    finally:
        logf.close()

    print("\n=== summary ===")
    for k, v in stats.items():
        print(f"  {k}: {v}")
    print(f"\nlog: {log_path}")
    if not args.apply:
        print("\nDRY-RUN only — no writes. Re-run with --apply to migrate.")
    if stats["errors"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
