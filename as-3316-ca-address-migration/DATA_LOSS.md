# AS-3316 — Data-loss in the Excel-tab migration mapping

**Finding:** Applying the "Migration DPs April 26" tab mapping *verbatim* causes **permanent
data loss** for any user with **2+ children living at different addresses**. This is a
**structural** flaw in the mapping, not an edge case.

- Env: **prod**, `data-collection.datapoints`, docoloco schema `66dec1950af2fa0007b0e36a`
- Affected class: users where `children[]` has 2+ items with distinct `address` (current)
  and/or distinct `oldAddy` (prior) values.
- Count: **25+ users found** (query was capped at 25 — true count is higher; drawn from the
  ~799 prod users that have old `children[]` address data).
- **Not covered by the 30-user `blockers.json` exclusion list** — those users have an empty
  `address[]`, so the migration *would run* on them and silently lose data. This is a
  **second, larger** data-loss class distinct from the both-populated blocker.

---

## Root cause — per-child history vs. flat fixed-slot target

- **Old model:** address history is stored **per child** inside `children[]`
  (each child item carries its own `address`, `addyDate`, `oldAddy`, `oldAddyDate`,
  `oldAddyWho`, …).
- **Tab target:** a **flat array with 3 fixed slots** (Primary `address[0]`,
  Secondary `address[1]`, Tertiary `address[2]`), written per child.

The tab mapping (verbatim):

| Old (per child)               | New (fixed slot)                 |
|-------------------------------|----------------------------------|
| `children[].address`          | `address[0].childrenAddressCity` |
| `children[].addyDate`         | `address[0].childrenStartDate`   |
| `children[].residence`        | `address[0].adultName`           |
| `children[].residenceOther`   | `address[0].residenceOther`      |
| `children[].resOtherAddy`     | `address[0].adultAddress`        |
| `children[].oldAddy`          | `address[1].childrenAddressCity` |
| `children[].oldAddyDate`      | `address[1].childrenStartDate`   |
| `children[].oldAddyWho`       | `address[1].adultName`           |
| `children[].oldAddyRelationship` | `address[1].adultName`        |
| `children[].oldAddy`          | `address[2].childrenAddressCity` |
| `children[].oldAddyDate`      | `address[2].childrenStartDate`   |
| `children[].oldAddyWho`       | `address[2].adultName`           |
| `children[].oldAddyRelationship` | `address[2].adultName`        |

Because the targets are **fixed indices** written **once per child**, iterating multiple
children means **last-write-wins** → every child but the last is overwritten and lost.

> Secondary problems in the same mapping:
> - **Two old fields → one target:** `oldAddyWho` *and* `oldAddyRelationship` both map to
>   `address[1].adultName` (and `address[2].adultName`) → one overwrites the other.
> - **Secondary == Tertiary:** `oldAddy/oldAddyDate/oldAddyWho` map to **both** `address[1]`
>   and `address[2]` identically — the source has only one prior-address set, so Tertiary is a
>   copy-paste artifact.
> - **Full address → city field:** `children[].address` is a full address blob
>   ("123 Main St, City, ST 00000") mapped into `childrenAddressCity` (a City field).

---

## Evidence — concrete prod users (migration WOULD run on both; `address[]` is empty)

### Example 1 — `68f751fa65515500075fc3d6` (2 children, 4 distinct addresses)

```
child[0]: current "11109 indian lore ct"          (addyDate 2011-08-08)
          old     "Derech Menachem Begin 160"      (oldAddyDate 2011-07-07, oldAddyWho "My spouse")
child[1]: current "123 Flint St"                   (addyDate 2021-04-04)
          old     "Banana St."                     (oldAddyDate 1992-05-05, oldAddyWho "Me and my spouse equally")
address[] (new): []   ← empty → user is NOT excluded → migration runs
```

Applying the tab (migrate child[0], then child[1], into the same fixed slots):

```
address[0].childrenAddressCity:  "11109 indian lore ct"        →  OVERWRITTEN by  "123 Flint St"
address[1].childrenAddressCity:  "Derech Menachem Begin 160"   →  OVERWRITTEN by  "Banana St."
```

**LOST:** child[0]'s `"11109 indian lore ct"` and `"Derech Menachem Begin 160"` — 2 of the
user's 4 addresses are permanently gone. Only child[1] survives.

### Example 2 — `6940f4f79dd8e67cf80694e4` (3 children, 3 distinct current + prior)

```
child[0]: current "3510 Mckenzie st Riverside CA 92503"   (addyDate 2022-09-01, residence "My spouse")
child[1]: current "1430 s Parton st Santa Ana CA 92707"   (addyDate 2025-08-15, residence "Me")
          old     "3510 Mckenzie st Riverside, CA 92503"  (oldAddyDate 2022-09-01, oldAddyWho "My spouse")
child[2]: current "1430 S. Parton st Santa Ana CA 92707"  (addyDate 2026-02-24, residence "Me")
          old     "3510 Mckenzie st, Riverside CA 92503"  (oldAddyDate 2022-09-01, oldAddyWho "My spouse")
address[] (new): []   ← empty → migration runs
```

3 children, up to 6 address-points, only 3 fixed slots → collapse + overwrite loses data.

---

## Recommendation

The fixed-slot mapping cannot represent per-child address history. Options to raise with
Noa/Izzy before any migration runs:

1. **Make `address[]` a true append target** — emit one `address[]` item per
   (child × address-period), dedup identical addresses, instead of writing fixed indices.
   Requires confirming `address[]` is case-level collective (vs. per-child).
2. **Confirm whether `address[]` is meant to be per-child** (parallel to `children[]`). If so,
   the flat single-array model in the tab is wrong.
3. **Resolve the two-fields-into-one** (`oldAddyWho` + `oldAddyRelationship` → `adultName`) and
   the duplicate Secondary/Tertiary rows.

This data-loss class is **independent of, and larger than**, the 30-user both-populated blocker
in `blockers.json`.

---

### How this was generated
- Candidate scan: `/tmp/dataloss.js` (aggregation: `children[]` with 2+ items and ≥2 distinct
  `address` or `oldAddy` values, scoped to schema `66dec1950af2fa0007b0e36a`).
- Full per-user dump: `/tmp/showloss.js`.
