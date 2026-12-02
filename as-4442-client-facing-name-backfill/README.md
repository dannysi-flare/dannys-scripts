# AS-4442 — Backfill `content.clientFacingName`

Seeds `catalog.servicescatalog`'s `content.clientFacingName` from `serviceTypeName` on every
service type version, so the field can be made required. Full rules and rationale are in the
docstring at the top of `backfill_client_facing_name.py`.

**Run only after vinny PR #7675 is merged and deployed.** Before that nothing reads or writes
the field, and a backfilled value would be stripped by the DTO whitelist on the next edit.

## Run

```bash
# dry run (default) — staging
./backfill_client_facing_name.py --env staging

# a single service type first, to eyeball the result
./backfill_client_facing_name.py --env staging --service-type-id <id> --apply

# the real thing
./backfill_client_facing_name.py --env staging --apply
./backfill_client_facing_name.py --env production --apply
```

Production needs the VPN up. `verify[...]` at the end must print `0` before the
required-field change ships.

## Rollback

Every `--apply` run writes `backfill_log_<env>_<stamp>.jsonl` with the prior value of each
touched document. Feed it back:

```bash
./revert_backfill.py backfill_log_production_<stamp>.jsonl --env production --apply
```

## Watch for

- `anomalies_<env>_<stamp>.jsonl` — documents with no `serviceTypeName` to copy from, a
  non-string `clientFacingName`, or no `content` at all. Never touched, and each one is a
  document that would break the field once it's non-nullable. Staging had none.
- `--latest-only` exists but leaves version-pinned reads null. Don't use it for this field.
