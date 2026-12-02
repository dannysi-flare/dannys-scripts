# K-1 beneficiary mini-questionnaire backfill

Creates the missing beneficiary mini-q `DataRequest` for K-1 users whose deal closed
before the `mini_q_form_key` resource existed on the service type.

The mini-q is normally created at deal-close by
`DocolocoService.createMiniQuestionnairesFromServiceResources`
(`apps/data-requests-ms/src/docoloco/docoloco.service.ts`), one per `mini_q_form_key`
resource on the service type. New deals are covered; in-flight ones need this.

## Scope

A service is backfilled when **all** hold:

1. It has a `DataRequest` whose `items[].key` is the trigger form key
   (default `IMMIGRATION-K1-VISA-ALL-FORMS`).
2. It has at least one `serviceDraft` in a **non-closing** status —
   `CLIENT`, `PENDING_ATTORNEY`, `ATTORNEY`, `CLIENT_RESUBMISSION`
   (mirrors `NON_TERMINAL_SERVICE_DRAFTS_STATUSES`; excludes `COMPLETED`/`CANCELED`).
3. Its `serviceTypeId` is in the `--service-type-ids` allowlist.
4. It doesn't already have a mini-q `DataRequest` for the target form key.

### Why the allowlist is mandatory

`IMMIGRATION-K1-VISA-ALL-FORMS` is a **draft-catalog `formKey`**
(`catalog.draftscatalog`), not a service-type `resourceKey`. It's shared by generic
immigration draft types — G-1145, G-1450, G-1650, signature pages — which are attached
to non-K-1 service types too. Filtering on the form key alone over-matches.

On staging (2026-07-29) the form key alone matched 48 eligible services across 6 service
types, including **5 on "Marble Legal Permanent Resident Card Renewal - I-90" [IMMEXP2]**,
which must not receive a K-1 beneficiary mini-q. Always run `--list-candidates` first.

## Behaviour

- Reads the population from Mongo **read-only**.
- Creates via `POST /data-requests` (not a Mongo insert) so the service's own validation,
  defaults and Kafka events fire exactly as at runtime.
- Reads the mini-q form key, `options.tags` and `options.requiresReview` from the source
  service type's catalog entry, so the catalog stays the single source of truth. Exits if
  that resource is absent — don't backfill before the catalog change is deployed.
- **Default dry run.** `--apply` writes.
- Idempotent: re-running skips services that already have the mini-q.
- Writes `migration_log_* / skipped_* / failed_*` jsonl alongside the script.

## Usage

Scope is K-1 only. `--k1` uses the built-in per-env K-1 allowlist — the normal path.

### You must port-forward first

`data-requests-ms` is **not** exposed through the public API gateway —
`POST https://api.artemis.flaretechnologies.com/data-requests` returns 404 (only
`/data-collection/*` is public). So `--api-base` must point at a port-forward.

On staging the correct service is **`data-requests-ms`** in the `artemis` namespace —
*not* `staging-data-requests-ms`, which has no running pods. Confirm you're on the right
one by reading back a known DataRequest id before writing; a wrong pick writes into a
different environment's database.

```bash
aws sso login --sso-session flare      # if your SSO token has expired

CTX=danny.s@helloflare.com@marble-staging.us-east-2.eksctl.io
kubectl --context "$CTX" -n artemis port-forward svc/data-requests-ms 8082:80 &

# sanity check: should return the user's existing trigger DataRequest
curl -s "http://localhost:8082/data-requests?userId=<userId>"
```

Use `kubectl --context` rather than `kubectl config use-context` — the local default
context is often `marble-production`, and switching it globally affects other sessions.

```bash
export MONGODB_STAGING_URI='mongodb+srv://...'      # or MONGODB_PRODUCTION_URI
export X_API_KEY='...'                              # only needed with --apply

# 1. See the distribution and confirm the mini-q config. Always start here.
./backfill_k1_beneficiary_miniq.py --env staging --list-candidates

# 2. Dry run over the K-1 service types. Staging: 37 to create.
./backfill_k1_beneficiary_miniq.py --env staging --k1

# 3. One test user, for real.
./backfill_k1_beneficiary_miniq.py --env staging --k1 \
  --user-id <userId> --api-base http://localhost:8082 --apply

# 4. Full staging run.
./backfill_k1_beneficiary_miniq.py --env staging --k1 \
  --api-base http://localhost:8082 --apply

# 5. Production, once staging is verified. --k1 deliberately refuses until you
#    derive prod's service-type ids and add them to K1_SERVICE_TYPE_IDS_BY_ENV.
./backfill_k1_beneficiary_miniq.py --env production --list-candidates
./backfill_k1_beneficiary_miniq.py --env production --k1 \
  --api-base http://localhost:8082 --apply
```

### Verifying a created mini-q

`GET /data-requests?userId=…` **will not show it.** The DAL defaults to
`{isMiniQuestionnaire: {$ne: true}}` when the filter is unspecified, to preserve
existing-caller behaviour. Pass the filter explicitly:

```bash
curl -s "http://localhost:8082/data-requests?userId=<userId>&isMiniQuestionnaire=true"
```

A bare `?tag=mini-q:beneficiary-aos` also returns 0 for the same reason — combine it with
`&isMiniQuestionnaire=true`. Or fetch by id, which bypasses the filter entirely.

Useful flags: `--limit N`, `--user-id`, `--service-id`, `--service-type-ids` (explicit
override), `--mini-q-form-key`, `--tags`, `--requires-review true|false`,
`--trigger-form-key`, `--all-service-types`.

Staging numbers (2026-07-29): 51 candidates → 37 to create, 11 skipped as non-K-1
service types, 3 skipped for having only closing-state serviceDrafts.

## Notes

- `serviceId` is absent on most older `DataRequest` rows (only 4 of 51 on staging had it);
  the closed-deal handler also writes `service.id` into `tags[]`, so the script falls back
  to the 24-hex tag. `userId`/`caseId` come off the `serviceDraft`, which always has them.
- The mini-q tag **must** keep its `mini-q:` prefix. `mini-questionnaires.resolver.ts`
  finds it via `tags.find(t => t.startsWith('mini-q:'))` and returns no schema without it;
  `ROLE_TO_TAG[Role.BENEFICIARY]` is `mini-q:beneficiary-aos`, and that tag is what scopes
  a beneficiary to their own slice rather than the petitioner's.
- Service-type ids differ between staging and production — re-derive them with
  `--list-candidates` against prod before the prod run.
