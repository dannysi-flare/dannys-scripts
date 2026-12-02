# Migration: draft-catalog-versioning (AS-3129)

Brings `catalog.draftscatalog` onto the lineage-versioning model (same pattern as
service-types), so draft templates get version history + rollback. Companion to
vinny [PR #6700](https://github.com/Marble-rnd/vinny/pull/6700) (code-only — this
migration was deliberately split out).

## What it does (idempotent)

1. **Backfill** `draftTypeId = _id`, `versionId = 1` on every doc lacking
   `draftTypeId`. Lineage id == original `_id`, so ids stored elsewhere (e.g.
   documents-ms `sourceParam`) keep resolving once reads collapse to `draftTypeId`.
2. **Drop** every unique index incompatible with copy-on-write — any unique index
   except `_id_` and the target composite `{draftTypeId, versionId}`. Versions of a
   lineage share every other field, so legacy unique `key_1` **and** `name_1` would
   make the first PATCH (insert v2 with the same key+name) fail with E11000.
   Cross-lineage key uniqueness moves to the app on create.
3. **Ensure** target indexes with the correct uniqueness: unique composite
   `{draftTypeId, versionId}` + non-unique `{draftTypeId}`, `{versionId}`, `{key}`.
   An index on the same keys but wrong `unique` flag (e.g. a non-unique composite
   from an earlier run) is dropped and rebuilt.

## ⚠️ Deploy ordering

1. **Run this migration first**, while the old (pre-versioning) catalog-ms is live.
2. **Then deploy** the versioning-aware catalog-ms (PR #6700).
3. **Then deploy** downstream consumers (clerk gateway, documents-ms, …).

Running step 2 before step 1 makes latest-per-lineage reads (which match on
`draftTypeId`) return nothing for legacy documents.

## Run

Default is **dry-run**. Reads `MONGODB_STAGING_URI` / `MONGODB_PRODUCTION_URI`
from env (or pass `--uri`).

```bash
# 1. Dry-run on staging — inspect counts + the JSONL log
python migrate_draft_catalog_versioning.py --env staging

# 2. Apply on staging
python migrate_draft_catalog_versioning.py --env staging --apply

# (optional) test the backfill on one draft first; index steps are skipped
python migrate_draft_catalog_versioning.py --env staging --id <draft _id> --apply

# 3. Dry-run then apply on production (after staging is verified)
python migrate_draft_catalog_versioning.py --env production
python migrate_draft_catalog_versioning.py --env production --apply
```

## Flags

- `--env staging|production` (default staging) — picks the env URI.
- `--uri` — override the connection string.
- `--apply` — actually write (default: dry-run).
- `--id <ObjectId>` — restrict the backfill to a single draft `_id` (testing).
  Index steps are skipped (indexes are collection-global).
- `--limit N` — backfill at most N docs (0 = all).
- `--out-dir` — where to write the JSONL audit log (default: this folder).

Every run writes `migration_log_<env>_<timestamp>.jsonl` with one line per
backfilled doc and per index change.

## Verify after apply

```javascript
// in mongosh against the catalog db
db.draftscatalog.countDocuments({ draftTypeId: { $exists: false } })   // expect 0
db.draftscatalog.getIndexes()   // expect unique { draftTypeId:1, versionId:1 }; no unique key_1
```
