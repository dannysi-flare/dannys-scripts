# Enable PACKAGE service types

Publishes a new ACTIVE version for the divorce-package service types in
`catalog.servicescatalog`.

The catalog is copy-on-write — one document per `(serviceTypeId, versionId)`, and every
read path takes the max `versionId`. So enabling a service type means inserting a new
version with `metadata.status: ACTIVE`, not updating the current document in place.

```bash
python3 enable_package_service_types.py --env production           # dry run
python3 enable_package_service_types.py --env production --apply   # write
python3 enable_package_service_types.py --env production --revert migration_log_production_<stamp>.jsonl
```

Idempotent — a service type whose latest version is already ACTIVE is skipped.

## Run of 2026-09-14

Enabled 7 of 9 PACKAGE service types in production, `modifierId=665d9085f7ca030008f7e0e5`.

| serviceCode | version | note |
|---|---|---|
| 03-01-96-1X | v28 | already ACTIVE, untouched |
| 03-01-96-2X | v22 → v23 | enabled |
| 03-01-96-3X | v9 → v10 | enabled |
| 03-01-96-4X | v7 → v8 | enabled |
| 03-01-96-5X | v9 → v10 | enabled |
| 03-01-96-6X | v7 → v8 | enabled |
| 03-01-96-7X | v9 → v10 | enabled |
| 03-01-96-8X | v10 → v11 | enabled |
| 03-01-96-XX | v6 | excluded — test record, left INACTIVE |

Log: `migration_log_production_20260914T134546Z.jsonl`

### Still open

Seven of the enabled types are named `[NOT LIVE DO NOT SELL] ...`. They are now live with
that text, which will show wherever the catalog is rendered. Renaming is a separate change.

INSTALLMENT service types were not touched: all 20 were already ACTIVE.
