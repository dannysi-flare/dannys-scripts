#!/usr/bin/env python3
"""
AS-3316 — Migrate CA children[] address-history fields into the flat address[] datapoint.

Source of truth: the old children[] sub-fields are READ-ONLY and never modified.
We only CREATE or fill an EMPTY address[] datapoint. Nothing is overwritten or deleted.

Rules (per Danny, 2026-06-14):
  - Migrate OLD children[] fields -> NEW address[] fields (married field set only).
  - KEEP old fields (never delete).
  - If the old fields don't exist -> do nothing (never write empty address items).
  - If address[] is already populated -> skip + log userId (never override).
  - If children live at different addresses -> use child[0] only + log userId.

Mapping (child[0], married set):
  address[0] (current):  address->childrenAddressCity, addyDate->childrenStartDate,
                         residence->adultName, residenceOther->residenceOther,
                         resOtherAddy->adultAddress
  address[1] (prior):    oldAddy->childrenAddressCity, oldAddyDate->childrenStartDate,
                         oldAddyWho->adultName
  childrenEndDate: no source -> always empty. Slot [2]/Tertiary: unused.

Default is DRY-RUN. Pass --apply to write.

Connection: reads MONGODB_STAGING_URI / MONGODB_PRODUCTION_URI from env, or --uri.
"""
import argparse, json, os, sys
from datetime import datetime, timezone

import pymongo

SCHEMA_BY_ENV = {
    "staging": "66dee37286565b000812bb21",
    "production": "66dec1950af2fa0007b0e36a",
}

# Married source field set. Slot 0 = current/primary, slot 1 = prior/secondary.
CURRENT_SRC = ["address", "addyDate", "residence", "residenceOther", "resOtherAddy"]
PRIOR_SRC = ["oldAddy", "oldAddyDate", "oldAddyWho"]
ALL_SRC = CURRENT_SRC + PRIOR_SRC
# target fields used to decide whether address[] is "already populated"
TGT_FIELDS = ["childrenAddressStreet", "childrenAddressAptUnitEtc", "childrenAddressCity",
              "childrenState", "childrenZip", "childrenAddressCounty", "childrenCountry",
              "addyDate", "adultName", "residenceOther",
              "childrenStartDate", "childrenEndDate", "adultAddress"]


def nz(v):
    return v is not None and not (isinstance(v, str) and v.strip() == "")


# fields surfaced in logs to make a record self-explanatory
LOG_CHILD_FIELDS = ["initials"] + ALL_SRC + ["history"]


def child_old_fields(child):
    """Non-empty address-relevant old fields of one child, for logging."""
    return {f: child.get(f) for f in LOG_CHILD_FIELDS if nz(child.get(f))}


def per_child_addresses(children_val):
    """List the address-relevant data per child so a reviewer can see the differences."""
    out = []
    for i, c in enumerate(children_val):
        if not isinstance(c, dict):
            continue
        out.append({"child": i, "fields": child_old_fields(c)})
    return out


def build_items(child):
    """Build the new address[] items from one child. Returns (items, writes_detail).

    Slot 0 (current): created if any current-group field OR oldAddy is set.
      childrenAddressCity = address, falling back to oldAddy when address is empty.
    Slot 1 (prior): only when a DISTINCT prior exists (both address and oldAddy set),
      so a promoted oldAddy is never duplicated.
    """
    g = child.get
    addr, old = g("address"), g("oldAddy")
    writes = []
    slot0, slot1 = {}, {}

    current_trigger = any(nz(g(k)) for k in CURRENT_SRC) or nz(old)
    if current_trigger:
        if nz(addr):
            slot0["childrenAddressCity"] = addr
            writes.append({"slot": 0, "source": "address", "target": "childrenAddressCity", "value": addr})
        elif nz(old):  # fallback: no current address -> promote oldAddy into slot 0
            slot0["childrenAddressCity"] = old
            writes.append({"slot": 0, "source": "oldAddy(fallback)", "target": "childrenAddressCity", "value": old})
        for src, tgt in [("addyDate", "childrenStartDate"), ("residence", "adultName"),
                         ("residenceOther", "residenceOther"), ("resOtherAddy", "adultAddress")]:
            if nz(g(src)):
                slot0[tgt] = g(src)
                writes.append({"slot": 0, "source": src, "target": tgt, "value": g(src)})

    # distinct prior only when there is a real current address AND a real prior address
    if nz(addr) and nz(old):
        slot1["childrenAddressCity"] = old
        writes.append({"slot": 1, "source": "oldAddy", "target": "childrenAddressCity", "value": old})
        for src, tgt in [("oldAddyDate", "childrenStartDate"), ("oldAddyWho", "adultName")]:
            if nz(g(src)):
                slot1[tgt] = g(src)
                writes.append({"slot": 1, "source": src, "target": tgt, "value": g(src)})

    items = [s for s in (slot0, slot1) if s]
    return items, writes


def get_schema_entries(doc, schema_id):
    """Return (groups_with_schema, children_entry, address_entry) for the docoloco schema."""
    groups = [g for g in doc.get("dataPoints", []) if g.get("dataSchemaId") == schema_id]
    children = None
    address = None
    for g in groups:
        for e in g.get("dataPoints", []):
            if e.get("dataSchemaId") != schema_id:
                continue
            if e.get("key") == "children" and children is None:
                children = e
            elif e.get("key") == "address" and address is None:
                address = e
    return groups, children, address


def address_is_populated(address_entry):
    if not address_entry:
        return False
    val = address_entry.get("value")
    if not isinstance(val, list):
        return False
    return any(nz(it.get(f)) for it in val if isinstance(it, dict) for f in TGT_FIELDS)


def children_addresses(children_val):
    """distinct non-empty current and prior addresses across all children.
    Returns (current_values, old_values) as original-cased uniques (deduped by normalized form)."""
    def norm(s):
        return " ".join(s.strip().lower().split()) if isinstance(s, str) else s

    def uniques(field):
        seen, out = set(), []
        for c in children_val:
            if isinstance(c, dict) and nz(c.get(field)):
                key = norm(c.get(field))
                if key not in seen:
                    seen.add(key); out.append(c.get(field))
        return out

    return uniques("address"), uniques("oldAddy")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", choices=["staging", "production"], default="staging")
    ap.add_argument("--uri", help="override mongo URI")
    ap.add_argument("--apply", action="store_true", help="actually write (default: dry-run)")
    ap.add_argument("--limit", type=int, default=0, help="process at most N candidate docs (0=all)")
    ap.add_argument("--user", help="restrict to a single userId (testing)")
    ap.add_argument("--out-dir", default=os.path.dirname(os.path.abspath(__file__)))
    args = ap.parse_args()

    schema_id = SCHEMA_BY_ENV[args.env]
    uri = args.uri or os.environ.get(
        "MONGODB_STAGING_URI" if args.env == "staging" else "MONGODB_PRODUCTION_URI")
    if not uri:
        sys.exit("No URI. Set MONGODB_%s_URI or pass --uri" % args.env.upper())
    # ensure data-collection db in path
    if "/data-collection" not in uri:
        uri = uri.replace("/marble?", "/data-collection?")
    mode = "APPLY" if args.apply else "DRY-RUN"
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    os.makedirs(args.out_dir, exist_ok=True)
    log_path = os.path.join(args.out_dir, f"migration_log_{args.env}_{stamp}.jsonl")
    skip_pop_path = os.path.join(args.out_dir, f"skipped_already_populated_{args.env}_{stamp}.jsonl")
    multichild_path = os.path.join(args.out_dir, f"multichild_different_address_{args.env}_{stamp}.jsonl")

    cl = pymongo.MongoClient(uri, serverSelectionTimeoutMS=20000)
    col = cl["data-collection"]["datapoints"]

    q = {"dataPoints.dataPoints": {"$elemMatch": {"key": "children", "dataSchemaId": schema_id}}}
    if args.user:
        q["userId"] = args.user

    stats = dict(scanned=0, no_old_data=0, already_populated=0, multi_child_diff=0,
                 complex_skipped=0, created=0, filled=0, errors=0)

    logf = open(log_path, "w")
    skipf = open(skip_pop_path, "w")
    mcf = open(multichild_path, "w")

    cursor = col.find(q, no_cursor_timeout=True).batch_size(200)
    try:
        for doc in cursor:
            if args.limit and stats["scanned"] >= args.limit:
                break
            stats["scanned"] += 1
            uid = doc.get("userId")
            groups, ch, ad = get_schema_entries(doc, schema_id)
            rec = {"userId": uid, "env": args.env}

            # structural safety: exactly one schema group, one children entry
            if len([g for g in groups]) != 1 or ch is None:
                stats["complex_skipped"] += 1
                rec.update(action="skipped", reason="complex_structure",
                           groups=len(groups), hasChildren=ch is not None)
                logf.write(json.dumps(rec, default=str) + "\n"); continue

            ch_val = ch.get("value") if isinstance(ch.get("value"), list) else []
            child0 = ch_val[0] if ch_val and isinstance(ch_val[0], dict) else {}

            # multi-child different address -> log (with the actual addresses), still use child[0]
            multi_diff = False
            if len(ch_val) > 1:
                curr, old = children_addresses(ch_val)
                if len(curr) > 1 or len(old) > 1:
                    multi_diff = True
                    stats["multi_child_diff"] += 1
                    mcf.write(json.dumps({
                        "userId": uid,
                        "nChildren": len(ch_val),
                        "distinctCurrentAddresses": sorted(a for a in curr if a),
                        "distinctOldAddresses": sorted(a for a in old if a),
                        "usingChild0": child_old_fields(child0),
                        "perChild": per_child_addresses(ch_val),
                    }, default=str) + "\n")

            # rule: old fields must exist
            if not any(nz(child0.get(f)) for f in ALL_SRC):
                stats["no_old_data"] += 1
                rec.update(action="skipped", reason="no_old_data_in_child0",
                           multiChildDifferent=multi_diff, nChildren=len(ch_val))
                logf.write(json.dumps(rec, default=str) + "\n"); continue

            # rule: never override an already-populated address[]
            if address_is_populated(ad):
                stats["already_populated"] += 1
                existing_addr = ad.get("value")
                children_old = per_child_addresses(ch_val)
                # what the migration WOULD have written, for side-by-side comparison
                would_write, _ = build_items(child0)
                skipf.write(json.dumps({
                    "userId": uid,
                    "existingAddress": existing_addr,           # current address[] (NOT overwritten)
                    "childrenOld": children_old,                # old children[] address data
                    "wouldHaveWritten": would_write,            # what we skipped writing
                }, default=str) + "\n")
                rec.update(action="skipped", reason="address_already_populated",
                           multiChildDifferent=multi_diff,
                           existingAddress=existing_addr, childrenOld=children_old,
                           wouldHaveWritten=would_write)
                logf.write(json.dumps(rec, default=str) + "\n"); continue

            items, writes = build_items(child0)
            if not items:
                stats["no_old_data"] += 1
                rec.update(action="skipped", reason="no_nonempty_items")
                logf.write(json.dumps(rec, default=str) + "\n"); continue

            action = "filled" if ad is not None else "created"
            rec.update(action=action, reason="migrated", multiChildDifferent=multi_diff,
                       nChildren=len(ch_val), writes=writes, newAddress=items)

            if args.apply:
                try:
                    if ad is not None:   # fill existing empty address entry
                        col.update_one(
                            {"_id": doc["_id"]},
                            {"$set": {"dataPoints.$[g].dataPoints.$[e].value": items,
                                      "dataPoints.$[g].dataPoints.$[e].updatedAt": now}},
                            array_filters=[{"g.dataSchemaId": schema_id},
                                           {"e.key": "address", "e.dataSchemaId": schema_id}])
                    else:                # create new address entry mirroring children envelope
                        new_entry = {
                            "key": "address", "value": items,
                            "type": ch.get("type"),
                            "contextType": ch.get("contextType"),
                            "contextId": ch.get("contextId"),
                            "dataSchemaId": schema_id,
                            "createdAt": now, "updatedAt": now,
                        }
                        col.update_one(
                            {"_id": doc["_id"]},
                            {"$push": {"dataPoints.$[g].dataPoints": new_entry}},
                            array_filters=[{"g.dataSchemaId": schema_id}])
                except Exception as ex:
                    stats["errors"] += 1
                    rec.update(action="error", error=str(ex))
                    logf.write(json.dumps(rec, default=str) + "\n"); continue

            stats[action] += 1
            logf.write(json.dumps(rec, default=str) + "\n")
    finally:
        cursor.close()
        logf.close(); skipf.close(); mcf.close()

    print(f"=== AS-3316 migration [{mode}] env={args.env} schema={schema_id} ===")
    for k, v in stats.items():
        print(f"  {k}: {v}")
    print(f"\nlogs:\n  {log_path}\n  {skip_pop_path}\n  {multichild_path}")
    if not args.apply:
        print("\nDRY-RUN only — no writes. Re-run with --apply to migrate.")


if __name__ == "__main__":
    main()
