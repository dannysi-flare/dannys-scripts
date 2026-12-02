# AS-3625 — Initialize active services' mandatory milestones

Backfills missing **mandatory** milestones for **OPEN** services so the rolled-up
`progress.percentCompleted` is correct.

## Why

A service's percentage is rolled up over the full catalog milestone list, but milestones only
appeared in `progress.milestones` once touched. A never-started mandatory milestone was therefore
absent, and the stored / data-layer percentage could read **100%** before the service was actually
complete (breaking the client-table "ready to close" flag). The services-ms forward fix seeds
mandatory milestones at service open; this migration backfills services that opened before it.

## What it does

For each **OPEN** service:

1. Loads the milestone list for the service's pinned catalog version (`servicescatalog`, matched on
   `serviceTypeId` + `versionId`).
2. Finds **mandatory** (non-`isOptional`) milestones missing from `progress.milestones`.
3. If any are missing, seeds them at `0`, recomputes `progress.percentCompleted` over the full
   catalog list, and persists both via a surgical `$set` (existing milestone entries are untouched).

Optional milestones are left alone. Services already containing all mandatory milestones are
skipped. Idempotent — safe to re-run. No events are emitted (the data layer re-syncs from Mongo).

> ⚠️ The percent roll-up is a **re-implementation** of `@vinny/services-utils`
> `calculatePercentCompletedOfService`. If that TypeScript logic changes, update `calc_percent_completed`
> here to match.

## Running it

Dry-run is the **default** (no writes).

```bash
# 1. Dry run on staging — review the summary + log
MONGODB_STAGING_URI="..." VINNY_MARBLE_SUPPORT_ID="<id>" \
  python3 as-3625-service-milestones/migrate_active_service_milestones.py --env staging

# 2. Pilot a few services for real
MONGODB_STAGING_URI="..." VINNY_MARBLE_SUPPORT_ID="<id>" \
  python3 .../migrate_active_service_milestones.py --env staging --apply --service-ids "<id1>,<id2>"

# 3. Full apply (staging, then production — prod needs VPN)
MONGODB_PRODUCTION_URI="..." VINNY_MARBLE_SUPPORT_ID="<id>" \
  python3 .../migrate_active_service_milestones.py --env production --apply
```

### Arguments / env

| Flag | Default | Notes |
|------|---------|-------|
| `--env staging\|production` | `staging` | Picks `MONGODB_STAGING_URI` / `MONGODB_PRODUCTION_URI` |
| `--uri` | — | Override the connection string |
| `--apply` | off (dry-run) | Write changes |
| `--catalog-db` | `catalog` | DB holding `servicescatalog` (same cluster) |
| `--service-ids` | — | Comma-separated service `id`s for a pilot run |
| `--limit` | `0` (all) | Cap services scanned (sampling) |
| `--system-user-id` | `$VINNY_MARBLE_SUPPORT_ID` | `updatedBy` on seeded milestones (must be a valid ObjectId) |

## Output

- `migration_log_<env>_<stamp>.jsonl` — one record per updated/skipped service.
- `dropped_from_100_<env>_<stamp>.jsonl` — services that were wrongly at `100%` and corrected
  downward (the direct measure of the bug's blast radius).
- Printed summary: `{ scanned, skipped_no_catalog, already_initialized, updated, dropped_from_100, errors }`.
