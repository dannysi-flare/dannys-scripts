#!/usr/bin/env python3
"""
AS-3465 — Revert the openRelatedCaseNumbers number->string migration using its log.

Reverses exactly what a migration run did, per the migration_log_*.jsonl:
  - schema     record (action updated)   -> flip $defs.openRelatedCaseNumbers.type back to number (API)
  - form       record (action updated)   -> flip properties.openRelatedCaseNumbers.type back to number (API)
  - datapoint  record (action converted) -> restore each entry's stored value to its logged
                                            ORIGINAL number (Mongo). Uses the same (group/entry
                                            schema id, contextType, contextId) targeting as the
                                            forward run, so only the migrated entries are touched.

DRY-RUN by default. Pass --apply to write. Idempotent.

Note: datapoint revert restores the numeric value verbatim from the log. If a user edited the
field after the migration, the log's `newValue` no longer matches what's stored; pass
--only-if-unchanged to skip those (revert only entries whose current value still equals the
migrated string).
"""
import argparse
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import pymongo

FIELD = "openRelatedCaseNumbers"
HOST_BY_ENV = {
    "staging": "https://api.artemis.flaretechnologies.com",
    "production": "https://api.platform.flaretechnologies.com",
}
DB_NAME = "data-collection"


def api_get(host, path, api_key, timeout=60):
    req = urllib.request.Request(host + path, headers={"x-api-key": api_key})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def api_put(host, path, api_key, body, timeout=120):
    req = urllib.request.Request(
        host + path, data=json.dumps(body).encode(), method="PUT",
        headers={"x-api-key": api_key, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode()
        return json.loads(raw) if raw.strip() else {}


def num_back(s):
    """Turn a logged number (already a real int/float in the log) into itself; if the log
    stored the original numeric oldValue we just reuse it."""
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", choices=["staging", "production"], default="staging")
    ap.add_argument("--log", required=True, help="migration_log_*.jsonl produced by the migration")
    ap.add_argument("--api-key", help="x-api-key (or env DATA_COLLECTION_API_KEY / DC_API_KEY)")
    ap.add_argument("--uri")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--only-if-unchanged", action="store_true",
                    help="datapoints: only revert entries whose current value still equals the migrated string")
    args = ap.parse_args()

    host = HOST_BY_ENV[args.env]
    api_key = args.api_key or os.environ.get("DATA_COLLECTION_API_KEY") or os.environ.get("DC_API_KEY")
    recs = [json.loads(l) for l in open(args.log) if l.strip()]

    schema_recs = [r for r in recs if r.get("phase") == "schema" and r.get("action") == "updated"]
    form_recs = [r for r in recs if r.get("phase") == "form" and r.get("action") == "updated"]
    dp_recs = [r for r in recs if r.get("phase") == "datapoint" and r.get("action") == "converted"]

    mode = "APPLY" if args.apply else "DRY-RUN"
    print(f"=== AS-3465 REVERT [{mode}] env={args.env} ===")
    print(f"log: {args.log}")
    print(f"  schema updates to revert: {len(schema_recs)}")
    print(f"  form updates to revert:   {len(form_recs)}")
    print(f"  datapoint docs to revert: {len(dp_recs)}")

    need_api = bool(schema_recs or form_recs)
    if need_api and not api_key:
        sys.exit("No API key. Pass --api-key or set DATA_COLLECTION_API_KEY / DC_API_KEY.")

    # ---- schema ----
    for r in schema_recs:
        sid = r["schemaId"]
        resp = api_get(host, "/data-collection/data-schemas?keys[]=" +
                       urllib.parse.quote("Docoloco Schema"), api_key)
        s = resp["dataSchemas"][0]
        schema = s["schema"]
        cur = schema.get("$defs", {}).get(FIELD, {}).get("type")
        print(f"  schema {sid}: {FIELD}.type currently '{cur}' -> 'number'")
        if cur != "string":
            print("    (not string; skip)"); continue
        schema["$defs"][FIELD]["type"] = "number"
        if args.apply:
            out = api_put(host, f"/data-collection/data-schemas/{sid}", api_key,
                          {"name": s.get("name", "docoloco"), "key": s.get("key", "Docoloco Schema"),
                           "schema": schema})
            print(f"    PUT -> {'OK' if out.get('id') else 'ERROR ' + json.dumps(out)[:200]}")

    # ---- forms ----
    for r in form_recs:
        fid = r["formId"]
        f = api_get(host, f"/data-collection/forms/{fid}", api_key)
        schema = f.get("schema") or {}
        prop = (schema.get("properties") or {}).get(FIELD, {})
        cur = prop.get("type")
        print(f"  form {f.get('key')!r} ({fid}): {FIELD}.type currently '{cur}' -> 'number'")
        if cur != "string":
            print("    (not string; skip)"); continue
        prop["type"] = "number"
        if args.apply:
            out = api_put(host, f"/data-collection/forms/{fid}", api_key,
                          {"name": f.get("name"), "key": f.get("key"),
                           "dataSchemaId": f.get("dataSchemaId"), "schema": schema})
            print(f"    PUT -> {'OK' if out.get('id') else 'ERROR ' + json.dumps(out)[:200]}")

    # ---- datapoints ----
    if dp_recs:
        uri = args.uri or os.environ.get(
            "MONGODB_STAGING_URI" if args.env == "staging" else "MONGODB_PRODUCTION_URI")
        if not uri:
            sys.exit("No URI. Set MONGODB_%s_URI or pass --uri" % args.env.upper())
        if "/" + DB_NAME not in uri:
            uri = uri.replace("/marble?", "/%s?" % DB_NAME)
        col = pymongo.MongoClient(uri, serverSelectionTimeoutMS=20000)[DB_NAME]["datapoints"]
        now = datetime.now(timezone.utc)
        restored = entries = skipped = 0
        from bson import ObjectId
        for r in dp_recs:
            doc_id = ObjectId(r["_id"])
            for ch in r.get("changes", []):
                filt = [{"g.dataSchemaId": ch["groupSchemaId"]},
                        {"e.key": FIELD, "e.dataSchemaId": ch["entrySchemaId"],
                         "e.contextType": ch["contextType"], "e.contextId": ch["contextId"]}]
                if args.only_if_unchanged:
                    filt[1]["e.value"] = ch["newValue"]   # only when still the migrated string
                entries += 1
                if not args.apply:
                    continue
                res = col.update_one(
                    {"_id": doc_id},
                    {"$set": {"dataPoints.$[g].dataPoints.$[e].value": num_back(ch["oldValue"]),
                              "dataPoints.$[g].dataPoints.$[e].updatedAt": now}},
                    array_filters=filt)
                if res.modified_count:
                    restored += res.modified_count
                else:
                    skipped += 1
        print(f"  datapoint entries targeted: {entries} | restored: {restored} | not-matched: {skipped}")

    if not args.apply:
        print("\nDRY-RUN only — no writes. Re-run with --apply to revert.")


if __name__ == "__main__":
    main()
