# AS-3465 — `openRelatedCaseNumbers` number → string

[AS-3465](https://linear.app/helloflare/issue/AS-3465) — the MD "case number" datapoint
(`openRelatedCaseNumbers`) was modelled as `type: number`, so it renders the wrong UI
component ("amount") instead of a free-text field. The fix flips the field's type to
`string`. The "amount" component is derived purely from `type: number` — there is no
separate `flare_uiComponent` attribute — so flipping `type` is the whole UI change.

Per the [MD-migration plan](https://flarehello.slack.com/archives/C0BCQLP5B3Q/p1782287228990799)
this is the standard docoloco **three-layer** change. The same type lives in three
independent places and missing any one leaves the system inconsistent:

| Layer | Where | How it's written |
|-------|-------|------------------|
| 1. Schema | Docoloco Schema `$defs.openRelatedCaseNumbers.type` | data-collection **API** (`PUT /data-collection/data-schemas/<id>`) |
| 2. Forms | each form INLINES its own copy in `schema.properties` (a schema edit does **not** propagate) | data-collection **API** (`PUT /data-collection/forms/<id>`), forms discovered dynamically |
| 3. Datapoints | stored user answers in `data-collection.datapoints` | direct **Mongo** write |

Affected forms (staging, discovered dynamically — prod is re-discovered at run time):
`MD-ALL-FORMS`, `MD-UNCONTESTED-BUNDLE ` (note trailing space), `MD-ANSWER-COUNTERCOMPLAINT`.

## Safety model

- **DRY-RUN by default**; only `--apply` writes. A production dry-run gives a full audit
  against real data with read-only creds.
- **Idempotent** — anything already `string` is skipped.
- **No data loss** — every datapoint's original numeric value is logged (`oldValue` →
  `newValue`), so `revert_migration.py` restores exactly what changed.
- Schema/form PUTs assert the **only** change is this one field's type (`$defs`/property
  counts unchanged) before writing.
- Number→string conversion is **smart**: integer-valued doubles drop the `.0`
  (`12345.0` → `"12345"`); genuine decimals are kept; null/empty and already-string
  values are skipped.
- Per-datapoint entries are targeted by `(groupSchemaId, entrySchemaId, contextType,
  contextId)`. A doc with two indistinguishable entries for the field is skipped and
  flagged (`ambiguous_entries`) rather than risk clobbering.

## Credentials

- **API**: header `x-api-key`. Key from `--api-key` or env `DATA_COLLECTION_API_KEY` /
  `DC_API_KEY`. Staging key is in `~/.claude/.claude.local.md`. Hosts: staging
  `api.artemis.flaretechnologies.com`, prod `api.platform.flaretechnologies.com`.
- **Mongo**: `MONGODB_STAGING_URI` / `MONGODB_PRODUCTION_URI` from env, or `--uri`.
  Production requires the VPN, and a **write** cred for `--apply`.

## Usage

```bash
# Full dry-run on staging (all three phases)
DATA_COLLECTION_API_KEY=... python migrate_openrelatedcasenumbers_to_string.py --env staging

# Apply on staging
DATA_COLLECTION_API_KEY=... python migrate_openrelatedcasenumbers_to_string.py --env staging --apply

# One phase at a time
python migrate_openrelatedcasenumbers_to_string.py --env staging --phase datapoints --apply

# Test datapoints against a single user
python migrate_openrelatedcasenumbers_to_string.py --env staging --phase datapoints --user <userId>

# Production (after staging is verified)
DATA_COLLECTION_API_KEY=... python migrate_openrelatedcasenumbers_to_string.py --env production --apply
```

Each run writes `migration_log_<env>_<phase>_<stamp>.jsonl`.

## Recommended order

1. Staging dry-run (`--phase all`), review the log.
2. Staging `--apply`, verify the field renders as a text field and stored values are strings.
3. Production dry-run, review counts against real data.
4. Production `--apply`.

## Revert

```bash
python revert_migration.py --env <env> --log migration_log_<env>_<phase>_<stamp>.jsonl --apply
```

Reverses each logged change: schema/form types back to `number` (API), and each datapoint
back to its logged original number (Mongo). Add `--only-if-unchanged` to skip datapoints a
user edited after the migration.
