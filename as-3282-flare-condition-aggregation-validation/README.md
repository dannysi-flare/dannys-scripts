# AS-3282 — aggregateFormSchemas old-vs-new validation

Validates vinny PR [#6897](https://github.com/Marble-rnd/vinny/pull/6897)
(`data-collection/fix/flare-condition-atomic-aggregation`) against real production data before
merge. The PR fixes `aggregateFormSchemas`
(`vinny:libs/data-collection-utils/src/lib/data-collection-utils.ts`) so object-valued `flare_*`
keywords (`flare_condition`, `flare_ai`, `flare_document`) are taken whole from the
most-recently-updated form instead of being deep-merged key-by-key across bundled forms.

## Why a standalone script instead of vinny's own tests

The PR's 7 new unit tests only exercise the three atomic keys it targets. To catch side effects on
*other* fields, this script pulls real production catalog/form data and diffs the actual old vs
new output — not achievable from unit tests alone. Written in JS (not this repo's usual Python)
so it can use the exact `mergician@2.0.2` npm package vinny uses, rather than risk a subtly
different Python re-implementation of its merge semantics.

## What it does

1. Reads production `catalog.servicescatalog` (ACTIVE, latest version per `serviceTypeId`) for
   service-types with ≥2 `docx_draft` resourceSelectors.
2. Resolves each `resourceKey` (a `draftTypeId`, stored as ObjectId) through
   `catalog.draftscatalog` (latest version per lineage) to a `formKey`.
3. Fetches the real form docs from `data-collection.forms` (`dataSchema` JSON string +
   `updatedAt`/`createdAt`).
4. Runs the pre-fix and post-fix `aggregateFormSchemas` logic (ported inline — see the script
   header) on the identical form set, with a dummy `propertiesSchema = { $defs: {} }` (safe
   because `$defs` is assigned identically by both versions and doesn't depend on the merge logic
   under test).
5. Deep-diffs the two output schemas and reports which service-types actually change.

Read-only — never writes to Mongo.

## Setup & usage

```bash
npm install
node validate_aggregate_form_schemas.mjs                   # sorts by updatedAt (the PR's actual approach)
SORT_FIELD=createdAt node validate_aggregate_form_schemas.mjs  # alternative explored via chat
```

Requires `MONGODB_PRODUCTION_URI` in the environment and VPN access to the Atlas prod cluster
(read-only creds are sufficient).

## Findings (2026-07-05)

61 ACTIVE service-types have ≥2 `docx_draft` resourceSelectors; 35 collapse to a single unique
form (PR can't affect them). Of the 26 that merge ≥2 real forms:

| Sort field | Identical | Differ | Notes |
|---|---|---|---|
| `updatedAt` (PR's actual approach) | 21 | 5 | ships as-is in #6897 |
| `createdAt` (explored, not adopted) | 17 | 9 | worse — "living" forms edited long after creation (e.g. `CA-ALL-FORMS`) look permanently old by `createdAt` and lose conflicts they should win |

**Root cause of every diff, in both variants:** *zero* diffs touch `flare_condition`/`flare_ai`/
`flare_document` (the keys AS-3282 targets). The fix's form-reordering-by-timestamp changes
`mergician`'s "last-processed-source-wins" outcome for **all** overlapping scalar fields, not just
the atomic ones — see per-field diffs in `as-3282-diffs-updatedAt.md` / `as-3282-diffs-createdAt.md`.

**Separate, pre-existing data bug found along the way (independent of this PR):** two Texas-only
service types (`03-01-01-6X`, `03-01-01-7X`, "Marble Resolution Package") have a stray Arizona
draft (`AZ Acceptance of Service Template`, formKey `AZPetition`) wired into their `docx_draft`
resourceSelectors — the same draft is correctly used elsewhere by the real AZ service type. This
already causes Arizona-flavored text to leak into the Texas bundle's aggregated schema today,
under both old and new merge code. Not yet filed as a ticket.

Full JSON reports in `outputs/`.
