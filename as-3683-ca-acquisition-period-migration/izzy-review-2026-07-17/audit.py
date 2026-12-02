#!/usr/bin/env python3
"""Ad-hoc audit of Izzy's updated CA-ALL-FORMS CSV (AS-3683 review, 2026-07-19)."""
import csv
import re
from collections import defaultdict

PATH = "CA-ALL-FORMS-v2.csv"

rows = []
with open(PATH, newline="") as f:
    r = csv.reader(f)
    header = next(r)
    for row in r:
        if not any(row):
            continue
        row = row + [""] * (16 - len(row))
        rows.append(row)

# columns (0-indexed): 0 Part, 1 BigBucket, 2 LittleBucket, 3 mini_q, 4 DataPoint,
# 5 Existing/New, 6 Dependencies, 7 UIComponent, 8 ProofRequired, 9 ClientLabel,
# 10 HintText, 11 SelectionOptions, 12 Required, 13 ValidationText, 14 AttorneyLabel

def base_array(name):
    m = re.match(r"^([A-Za-z0-9]+)\[\]", name)
    return m.group(1) if m else None

print(f"Total data-point rows: {len(rows)}\n")

# 1. Duplicate Data Point names (schema-collision risk, like the TaxRefund bug)
by_name = defaultdict(list)
for row in rows:
    by_name[row[4]].append(row)
dupes = {k: v for k, v in by_name.items() if len(v) > 1 and k}
print(f"=== 1. Duplicate Data Point names ({len(dupes)}) ===")
for name, occs in dupes.items():
    kinds = {o[5] for o in occs}
    print(f"  {name}  x{len(occs)}  ({'/'.join(kinds)})")
print()

# 2. For every NEW array base, what fields does it have?
new_rows = [row for row in rows if row[5] == "NEW"]
arrays = defaultdict(dict)  # base -> {suffix: row}
for row in new_rows:
    name = row[4]
    base = base_array(name)
    if not base:
        continue
    if name == f"{base}[]":
        arrays[base].setdefault("__self__", row)
        continue
    m = re.match(rf"^{re.escape(base)}\[\]\.(.+)$", name)
    if m:
        arrays[base][m.group(1)] = row

print(f"=== 2. NEW unified arrays found: {len(arrays)} ===")
period_field = {}
missing_period = []
for base, fields in sorted(arrays.items()):
    has_acq = "acquisitionPeriod" in fields
    has_inc = "incurredPeriod" in fields
    has_old_date = "dateAcquired" in fields
    has_old_inc = "dateIncurred" in fields
    has_amt_dm = "amountDuringMarriage" in fields
    has_amt_om = "amountOutsideMarriage" in fields
    flag = []
    if not has_acq and not has_inc:
        flag.append("NO acquisitionPeriod/incurredPeriod")
    if has_old_date:
        flag.append("still has dateAcquired")
    if has_old_inc:
        flag.append("still has dateIncurred")
    if (has_acq or has_inc) and not (has_amt_dm and has_amt_om):
        flag.append(f"missing amount split (dm={has_amt_dm} om={has_amt_om})")
    if flag:
        missing_period.append((base, flag, sorted(fields.keys())))

for base, flag, field_names in missing_period:
    print(f"  {base}[]  ISSUES: {'; '.join(flag)}")
    print(f"    fields: {field_names}")
print()

# 3. Check amountDuringMarriage/amountOutsideMarriage Dependencies syntax consistency
print("=== 3. amountDuringMarriage / amountOutsideMarriage Dependencies (raw) ===")
for base, fields in sorted(arrays.items()):
    for suffix in ("amountDuringMarriage", "amountOutsideMarriage"):
        if suffix in fields:
            dep = fields[suffix][6].replace("\n", " ")
            print(f"  {base}[].{suffix}: {dep}")
print()

# 4. Selection options lettering check (A) B) C)... ) for Multi-select / Selection fields
print("=== 4. Selection-type rows missing lettered options ===")
for row in rows:
    ui = row[7]
    opts = row[11]
    if ("select" in ui.lower() or "enum" in ui.lower()) and not opts.strip():
        print(f"  {row[4]}  (UI={ui})  <- NO options listed")
print()

print("=== 4b. Selection options present but not lettered A)/B)/... ===")
for row in rows:
    opts = row[11].strip()
    if opts and not re.match(r"^[A-Z]\)", opts):
        print(f"  {row[4]}: {opts[:80]}")
print()

# 5. acquisitionPeriod/incurredPeriod fields: check enum options match the 4 canonical values
print("=== 5. acquisitionPeriod/incurredPeriod enum option check ===")
expected = {"Before marriage", "During marriage", "After separation", "Through inheritance"}
for row in rows:
    if row[4].endswith(".acquisitionPeriod") or row[4].endswith(".incurredPeriod"):
        opts = row[11]
        found = set(re.findall(r"[A-Z]\)\s*([A-Za-z ]+?)(?=\s+[A-Z]\)|$)", opts))
        missing = expected - found
        extra = found - expected
        if missing or extra:
            print(f"  {row[4]}: options={opts!r}  missing={missing} extra={extra}")
print()

# 6. Dependencies referencing acquisitionPeriod - check operator casing/shape
print("=== 6. Dependencies referencing acquisitionPeriod/incurredPeriod (non acquisitionPeriod/incurredPeriod rows) ===")
for row in rows:
    dep = row[6]
    if ("acquisitionPeriod" in dep or "incurredPeriod" in dep) and not (row[4].endswith("acquisitionPeriod") or row[4].endswith("incurredPeriod")):
        print(f"  {row[4]}: {dep!r}")
print()

# 7. flare_bucket-equivalent: Big Bucket values used per NEW row - check for stray old bucket usage
print("=== 7. Big Bucket values for NEW rows (should be unified ASSETS/DEBTS, not JOINT_/PERSONAL_) ===")
buckets_new = defaultdict(int)
for row in new_rows:
    buckets_new[row[1]] += 1
for b, c in sorted(buckets_new.items()):
    print(f"  {b}: {c}")
print()

# 8. Dangling Dependencies: gate references a field name that doesn't exist anywhere in Data Point column
all_names = {row[4] for row in rows}
print("=== 8. Dependencies referencing a field name not found anywhere in the sheet ===")
seen = set()
for row in rows:
    dep = row[6]
    for m in re.finditer(r"\b([a-zA-Z][a-zA-Z0-9]*(?:\[\])?(?:\.[a-zA-Z][a-zA-Z0-9]*)?)\s*(?:=|>|<|INCLUDES|<>|,)", dep):
        token = m.group(1)
        if token in ("IF", "THEN", "ASK", "TRUE", "FALSE") or token in all_names or token in seen:
            continue
        base = token.split(".")[0].replace("[]", "")
        if any(n.startswith(base) for n in all_names):
            continue
        seen.add(token)
        print(f"  {row[4]}  depends on unknown '{token}'  (raw: {dep!r})")
