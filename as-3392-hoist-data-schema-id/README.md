# AS-3392 — Hoist `dataSchemaId` to `DataRequest` root

Part of the vinny refactor moving `dataSchemaId` off each `RequestedItem` in a
`DataRequest.items[]` array and onto the `DataRequest` document itself, so "one data
request → one schema" is structural rather than runtime-validated. See Linear AS-3392.

Two scripts, run in order:

1. **`find_multi_schema_data_requests.py`** — read-only audit. Scans `datarequests` and
   reports any document whose items reference more than one distinct `dataSchemaId`
   (expected: zero — data-requests-ms has enforced this at write-time for a while, this
   just verifies it against real data), plus any document where no item has a
   `dataSchemaId` at all (can't be backfilled from items).
2. **`migrate_hoist_data_schema_id.py`** — backfill migration. For every document missing
   a root `dataSchemaId`, sets it from the first non-null `items[].dataSchemaId` found.
   Idempotent (only targets docs missing the root field) — safe to re-run.

## Why two separate scripts

The audit's whole point is to validate the migration's assumption *before* trusting it.
If the audit finds multi-schema violations, don't run the migration blind — review
`multi_schema_data_requests_*.jsonl` first and decide how to handle those specific docs
(the migration will silently use the first item's schema id for them, same as
data-requests-ms's own pre-existing "first item wins" read-time behavior, but that's a
judgment call worth making explicitly rather than by default).

## Running it

Both scripts default to **staging**; production needs VPN.

```bash
# 1. Audit staging, then production
MONGODB_STAGING_URI="..." python3 find_multi_schema_data_requests.py --env staging
MONGODB_PRODUCTION_URI="..." python3 find_multi_schema_data_requests.py --env production

# 2. Dry-run the migration (default — no writes), review the log
MONGODB_STAGING_URI="..." python3 migrate_hoist_data_schema_id.py --env staging

# 3. Apply on staging, verify, then production
MONGODB_STAGING_URI="..." python3 migrate_hoist_data_schema_id.py --env staging --apply
MONGODB_PRODUCTION_URI="..." python3 migrate_hoist_data_schema_id.py --env production --apply
```

**Sequencing matters**: run the migration against an environment *before* deploying the
data-requests-ms code that stops writing item-level `dataSchemaId` — otherwise there's a
window where new documents could land without the root field. The service's dual-read
fallback (root, falling back to the old item scan) makes this order-tolerant in practice,
but running the backfill first avoids relying on that fallback at all.

### Arguments

| Flag | Default | Notes |
|------|---------|-------|
| `--env staging\|production` | `staging` | Picks `MONGODB_STAGING_URI` / `MONGODB_PRODUCTION_URI` |
| `--uri` | — | Override the connection string |
| `--apply` | off (dry-run) | `migrate_hoist_data_schema_id.py` only — actually write |
| `--limit` | `0` (all) | Cap docs scanned/processed (sampling) |
| `--out-dir` | script's own folder | Where logs/JSONL files land |

Both scripts connect to the `data-requests` database, `datarequests` collection
(data-requests-ms's own dedicated Mongo database — k8s secret `db-data-requests`,
namespace `vinny` for prod / `artemis` for staging, key `mongoUri`).
