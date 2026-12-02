#!/usr/bin/env python3
"""
Backfill the beneficiary mini-questionnaire DataRequest for in-flight K-1 users.

Why this exists
---------------
The beneficiary mini-q is created by data-requests-ms at deal-close time, in
`DocolocoService.createMiniQuestionnairesFromServiceResources` -- it iterates the
service type's `mini_q_form_key` resources and creates one DataRequest per resource.
That resource was only just added to the catalog, so every user whose deal closed
BEFORE it existed has no mini-q DataRequest. New deals are fine; in-flight ones
need this backfill.

Scope (per Danny, 2026-07-29)
-----------------------------
Only users who:
  1. have a DataRequest whose items[].key is the trigger form key
     (default IMMIGRATION-K1-VISA-ALL-FORMS), AND
  2. have at least one serviceDraft in a NON-CLOSING status.

"Non-closing" mirrors NON_TERMINAL_SERVICE_DRAFTS_STATUSES in
libs/data-requests-types/src/lib/docoloco.dto.ts -- i.e. everything except
COMPLETED and CANCELED.

  --> CLIENT, PENDING_ATTORNEY, ATTORNEY, CLIENT_RESUBMISSION

IMPORTANT -- why --service-type-ids is mandatory
-----------------------------------------------
The trigger form key is NOT unique to K-1. It is a draft-catalog `formKey`
(catalog.draftscatalog) shared by generic immigration draft types -- G-1145,
G-1450, G-1650, signature pages, etc. Those draft types are attached to
non-K-1 service types too, so filtering on the form key ALONE also catches
unrelated services. On staging (2026-07-29) it caught 5 services on
"Marble Legal Permanent Resident Card Renewal - I-90" [IMMEXP2], which must
NOT receive a K-1 beneficiary mini-q.

So the service-type allowlist is required. Use --list-candidates first to see
the distribution before choosing, and pass --all-service-types only if you
genuinely mean every match.

Reads population from Mongo (read-only). Creates DataRequests through the REST
API (POST /data-requests) rather than inserting into Mongo, so the service's own
validation, defaults and Kafka events all fire exactly as they would at runtime.

Default DRY-RUN. Pass --apply to write. Safe to re-run: a service that already
has a mini-q DataRequest for the target form key is skipped.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timezone

import pymongo
from bson import ObjectId

# Mirrors TERMINAL_SERVICE_DRAFTS_STATUSES in docoloco.dto.ts -- the closing states.
TERMINAL_SERVICE_DRAFTS_STATUSES = ["COMPLETED", "CANCELED"]
ALL_SERVICE_DRAFTS_STATUSES = [
    "CLIENT",
    "PENDING_ATTORNEY",
    "ATTORNEY",
    "CLIENT_RESUBMISSION",
    "COMPLETED",
    "CANCELED",
]
NON_TERMINAL_SERVICE_DRAFTS_STATUSES = [
    s for s in ALL_SERVICE_DRAFTS_STATUSES if s not in TERMINAL_SERVICE_DRAFTS_STATUSES
]

# DRAFTS_TAG in apps/data-requests-ms/src/docoloco/consts.ts
DRAFTS_TAG = "drafts"
# Fallback in createMiniQuestionnairesFromServiceResources when options.tags is empty.
DEFAULT_MINI_Q_TAGS = ["mini-q:questionnaire-splitting"]

TRIGGER_FORM_KEY = "IMMIGRATION-K1-VISA-ALL-FORMS"
# Service type carrying the mini_q_form_key resource; the mini-q config is read from
# its catalog entry so the catalog stays the single source of truth. Per-env, because
# service type ids do not carry across environments.
SOURCE_SERVICE_TYPE_ID_BY_ENV = {
    "staging": "69dc9653e76bdedf9b3f4f9b",  # Marble K-1 Visa - Step 1: I-129F K-1 beneficiary split
    "production": "6940925ddf934b51863426a6",  # Marble K-1 Visa - Step 1: I-129F [IMMEXP1]
}

API_BASE_BY_ENV = {
    "staging": "https://api.artemis.flaretechnologies.com",
    "production": "https://api.platform.flaretechnologies.com",
}

# The K-1 service types -- the confirmed scope (Danny, 2026-07-29: "only for K1").
# Deliberately excludes the I-90 Green Card Renewal type and the orphaned types with
# no catalog document, both of which the shared trigger form key also matches.
# Service type ids differ per environment: re-derive prod's with --list-candidates.
K1_SERVICE_TYPE_IDS_BY_ENV = {
    "staging": [
        "69c2c9119e297178da3b8992",  # Marble K-1 Visa - Step 1: I-129F
        "69b80208ecc977b865d7bf3a",  # Marble K-1 Visa - Step 1: I-129F - copy
        "69dc9653e76bdedf9b3f4f9b",  # Marble K-1 Visa - Step 1: I-129F K-1 beneficiary split
    ],
    # Derived from --list-candidates against production, 2026-07-29. Both are genuinely
    # K-1; unlike staging, prod shows no I-90/unrelated over-match from the shared
    # trigger form key.
    "production": [
        "6940925ddf934b51863426a6",  # Marble K-1 Visa - Step 1: I-129F [IMMEXP1]      -- 251
        "6a54f8911149f524bfb022a4",  # Marble K-1 Visa Bundle - Step 1 + Step 2 [IMMEXP6] -- 5
    ],
}


# --------------------------------------------------------------------------- utils
def stamp():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


class JsonlWriter:
    """Append-only jsonl sink, matching the repo's migration_log_* convention."""

    def __init__(self, out_dir, name, env, run_stamp, enabled=True):
        self.path = os.path.join(out_dir, f"{name}_{env}_{run_stamp}.jsonl")
        self.enabled = enabled
        self._fh = None
        self.count = 0

    def write(self, record):
        self.count += 1
        if not self.enabled:
            return
        if self._fh is None:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            self._fh = open(self.path, "a", encoding="utf-8")
        self._fh.write(json.dumps(record, default=str) + "\n")
        self._fh.flush()

    def close(self):
        if self._fh:
            self._fh.close()


def latest_service_type(catalog, service_type_id):
    """servicescatalog is versioned; return the highest-versionId document."""
    docs = list(catalog["servicescatalog"].find({"serviceTypeId": ObjectId(service_type_id)}))
    if not docs:
        return None
    return max(docs, key=lambda d: d.get("versionId", 0))


def read_mini_q_config(catalog, service_type_id):
    """Pull the mini_q_form_key resource config off a service type in the catalog.

    Returns (form_key, tags, requires_review), or (None, None, None, reason) shape via
    the `error` element when the config isn't available yet -- the caller decides whether
    that's fatal. It is fatal for a write, but NOT for --list-candidates: the candidate
    population is independent of the mini-q config, and being able to size the migration
    BEFORE the catalog/form deploy is exactly what you want when planning a release.

    Returns: (form_key, tags, requires_review, error_or_None)
    """
    doc = latest_service_type(catalog, service_type_id)
    if not doc:
        return None, None, None, (
            f"Service type {service_type_id} not found in catalog.servicescatalog. "
            "Service type ids differ per environment -- pass --source-service-type-id "
            "for this env, or --mini-q-form-key/--tags to bypass the catalog read."
        )
    resources = [
        r
        for r in (doc.get("serviceResources") or [])
        if "mini_q_form_key" in (r.get("resourceSelector") or [])
    ]
    if not resources:
        return None, None, None, (
            f"Service type {service_type_id} ({doc.get('serviceTypeName')}) has no "
            "mini_q_form_key resource. Deploy the catalog change before backfilling."
        )
    if len(resources) > 1:
        return None, None, None, (
            f"Service type {service_type_id} has {len(resources)} mini_q_form_key resources "
            f"({[r.get('resourceKey') for r in resources]}). Pass --mini-q-form-key to disambiguate."
        )
    resource = resources[0]
    options = resource.get("options") or {}
    tags = options.get("tags") or list(DEFAULT_MINI_Q_TAGS)
    return resource["resourceKey"], tags, bool(options.get("requiresReview")), None


def resolve_service_id(data_request):
    """serviceId is frequently absent on older DataRequests (only 4/51 had it on
    staging) -- the closed-deal handler also stuffs service.id into tags[], so fall
    back to the 24-hex tag that isn't the DRAFTS_TAG or a form key."""
    if data_request.get("serviceId"):
        return str(data_request["serviceId"])
    for tag in data_request.get("tags") or []:
        tag = str(tag)
        if len(tag) == 24:
            try:
                ObjectId(tag)
            except Exception:
                continue
            return tag
    return None


# ----------------------------------------------------------------------- population
def build_population(db_dr, db_services, trigger_form_key):
    """Candidate services carrying the trigger form key, joined to their
    non-terminal serviceDrafts and their service document."""
    candidates = {}
    for data_request in db_dr["datarequests"].find({"items.key": trigger_form_key}):
        service_id = resolve_service_id(data_request)
        if service_id:
            candidates.setdefault(service_id, str(data_request["_id"]))

    if not candidates:
        return [], {}

    drafts_by_service = {}
    for draft in db_dr["servicedrafts"].find({"serviceId": {"$in": list(candidates)}}):
        drafts_by_service.setdefault(draft["serviceId"], []).append(draft)

    services = {
        str(s["_id"]): s
        for s in db_services["services"].find({"_id": {"$in": [ObjectId(x) for x in candidates]}})
    }

    rows = []
    for service_id, trigger_dr_id in candidates.items():
        drafts = drafts_by_service.get(service_id, [])
        open_drafts = [d for d in drafts if d.get("status") in NON_TERMINAL_SERVICE_DRAFTS_STATUSES]
        service = services.get(service_id)
        # userId/caseId come off the serviceDraft (always populated) with the service
        # document as fallback -- the trigger DataRequest often has neither.
        source = open_drafts[0] if open_drafts else (drafts[0] if drafts else {})
        rows.append(
            {
                "serviceId": service_id,
                "triggerDataRequestId": trigger_dr_id,
                "userId": source.get("userId") or (service or {}).get("userId"),
                "caseId": source.get("caseId") or (service or {}).get("caseId"),
                "serviceTypeId": str((service or {}).get("serviceTypeId") or "") or None,
                "serviceStatus": (service or {}).get("status"),
                "draftStatuses": sorted({d.get("status") for d in drafts}),
                "eligible": bool(open_drafts),
            }
        )
    return rows, services


def already_has_mini_q(db_dr, service_id, mini_q_form_key):
    """Idempotency guard. Matches on serviceId OR the tag fallback, since the
    runtime writes serviceId but older rows only carry the tag."""
    return (
        db_dr["datarequests"].count_documents(
            {
                "$or": [{"serviceId": service_id}, {"tags": service_id}],
                "items.key": mini_q_form_key,
            },
            limit=1,
        )
        > 0
    )


# ------------------------------------------------------------------------------ api
def post_data_request(api_base, api_key, payload, timeout=60):
    request = urllib.request.Request(
        f"{api_base.rstrip('/')}/data-requests",
        data=json.dumps(payload).encode(),
        headers={"x-api-key": api_key, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode() or "{}"), None
    except urllib.error.HTTPError as error:
        return None, f"HTTP {error.code}: {error.read().decode()[:500]}"
    except Exception as error:  # noqa: BLE001 - surface transport errors per row
        return None, f"{type(error).__name__}: {error}"


def build_payload(row, mini_q_form_key, tags, requires_review):
    """Mirrors createMiniQuestionnairesFromServiceResources in docoloco.service.ts."""
    service_id = row["serviceId"]
    payload = {
        "userId": row["userId"],
        "serviceId": service_id,
        "caseId": row["caseId"],
        "description": "Mini-questionnaire",
        "isMiniQuestionnaire": True,
        "tags": [*tags, service_id, DRAFTS_TAG, mini_q_form_key],
        "items": [{"key": mini_q_form_key, "type": "FORMS"}],
        "metadata": {
            "name": "Mini-questionnaire",
            "creatorType": "AUTOMATIC",
            "creatorDescription": (
                f"Service type {row['serviceTypeId']} mini-questionnaire ({', '.join(tags)})"
            ),
        },
        "status": "PENDING",
    }
    if requires_review:
        payload["reviewStatus"] = "NEEDS_REVIEW"
    return payload


# ----------------------------------------------------------------------------- main
def main():
    parser = argparse.ArgumentParser(
        description="Backfill the beneficiary mini-q DataRequest for in-flight K-1 users.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--env", choices=["staging", "production"], default="staging")
    parser.add_argument("--uri", help="Mongo URI override (else MONGODB_<ENV>_URI)")
    parser.add_argument("--api-base", help="API base URL override")
    parser.add_argument("--api-key", help="x-api-key override (else X_API_KEY / VINNY_API_KEY)")
    parser.add_argument(
        "--apply", action="store_true", help="Actually create DataRequests (default: dry run)"
    )
    parser.add_argument(
        "--list-candidates",
        action="store_true",
        help="Print the candidate distribution by service type and exit. Run this first.",
    )
    parser.add_argument(
        "--k1",
        action="store_true",
        help="Use the built-in K-1 service-type allowlist for this env (the normal path).",
    )
    parser.add_argument(
        "--service-type-ids",
        help="Comma-separated allowlist of serviceTypeIds to backfill (required unless "
        "--k1 or --all-service-types). See --list-candidates.",
    )
    parser.add_argument(
        "--all-service-types",
        action="store_true",
        help="Backfill every matching service regardless of service type. Read the "
        "module docstring before using this -- it will include non-K-1 services.",
    )
    parser.add_argument(
        "--source-service-type-id",
        help="Service type to read the mini-q config from (default: per-env, see "
        "SOURCE_SERVICE_TYPE_ID_BY_ENV)",
    )
    parser.add_argument("--trigger-form-key", default=TRIGGER_FORM_KEY)
    parser.add_argument("--mini-q-form-key", help="Override the mini-q form key from the catalog")
    parser.add_argument("--tags", help="Override options.tags (comma-separated)")
    parser.add_argument(
        "--requires-review",
        choices=["true", "false"],
        help="Override options.requiresReview from the catalog",
    )
    parser.add_argument("--user-id", help="Restrict to one userId (single-user test)")
    parser.add_argument("--service-id", help="Restrict to one serviceId (single-user test)")
    parser.add_argument("--limit", type=int, help="Process at most N services")
    parser.add_argument("--out-dir", default=os.path.dirname(os.path.abspath(__file__)))
    args = parser.parse_args()

    uri = args.uri or os.environ.get(
        "MONGODB_STAGING_URI" if args.env == "staging" else "MONGODB_PRODUCTION_URI"
    )
    if not uri:
        sys.exit(f"No Mongo URI. Set MONGODB_{args.env.upper()}_URI or pass --uri")

    api_base = args.api_base or API_BASE_BY_ENV[args.env]
    api_key = args.api_key or os.environ.get("X_API_KEY") or os.environ.get("VINNY_API_KEY")
    if args.apply and not api_key:
        sys.exit("No API key. Set X_API_KEY (or VINNY_API_KEY) or pass --api-key")

    client = pymongo.MongoClient(uri, serverSelectionTimeoutMS=20000)
    db_dr = client["data-requests"]
    db_services = client["services"]
    catalog = client["catalog"]

    source_service_type_id = args.source_service_type_id or SOURCE_SERVICE_TYPE_ID_BY_ENV.get(
        args.env
    )
    if not source_service_type_id:
        sys.exit(f"No source service type configured for env={args.env}; pass --source-service-type-id")
    mini_q_form_key, tags, requires_review, config_error = read_mini_q_config(
        catalog, source_service_type_id
    )
    if args.mini_q_form_key:
        mini_q_form_key, config_error = args.mini_q_form_key, None
    if args.tags:
        tags = [t.strip() for t in args.tags.split(",") if t.strip()]
    if args.requires_review is not None:
        requires_review = args.requires_review == "true"
    # A missing mini-q config only blocks writing. --list-candidates is read-only and
    # deliberately still works, so the migration can be sized before the deploy lands.
    if config_error and not args.list_candidates:
        sys.exit(f"Cannot resolve the mini-q config:\n  {config_error}")

    rows, services = build_population(db_dr, db_services, args.trigger_form_key)

    # --- candidate report ---------------------------------------------------
    if args.list_candidates:
        eligible = [r for r in rows if r["eligible"]]
        print(f"env={args.env}  trigger form key={args.trigger_form_key}")
        if config_error:
            print(f"\n  !! mini-q config NOT available in this env -- writes are blocked:")
            print(f"     {config_error}")
            print("     (candidate population below is unaffected)\n")
        else:
            print(
                f"mini-q form key={mini_q_form_key}  tags={tags}  requiresReview={requires_review}"
            )
        print(f"\ncandidate services: {len(rows)}   eligible (non-closing draft): {len(eligible)}")
        print("\nELIGIBLE by service type:")
        for service_type_id, count in Counter(r["serviceTypeId"] for r in eligible).most_common():
            doc = latest_service_type(catalog, service_type_id) if service_type_id else None
            has_mini_q = bool(
                doc
                and [
                    r
                    for r in (doc.get("serviceResources") or [])
                    if "mini_q_form_key" in (r.get("resourceSelector") or [])
                ]
            )
            print(
                f"  {count:4d}  {service_type_id}  "
                f"{(doc or {}).get('serviceTypeName', '<unknown>')}  "
                f"[{(doc or {}).get('serviceCode')}]  mini_q_resource={has_mini_q}"
            )
        print("\nserviceDraft statuses across candidates:")
        for status, count in Counter(s for r in rows for s in r["draftStatuses"]).most_common():
            closing = " (CLOSING - excluded)" if status in TERMINAL_SERVICE_DRAFTS_STATUSES else ""
            print(f"  {count:4d}  {status}{closing}")
        return

    if not args.all_service_types and not args.service_type_ids and not args.k1:
        sys.exit(
            "Refusing to run without a service-type allowlist.\n"
            "The trigger form key is a shared draft-catalog formKey and also matches "
            "non-K-1 services (e.g. I-90 Green Card Renewal).\n"
            "Pass --k1 for the built-in K-1 allowlist, or --service-type-ids a,b,c "
            "(or --all-service-types if you really mean everything).\n"
            "Run --list-candidates first to see the distribution."
        )
    if args.all_service_types:
        allowed = None
    elif args.service_type_ids:
        allowed = {s.strip() for s in args.service_type_ids.split(",") if s.strip()}
    else:
        allowed = set(K1_SERVICE_TYPE_IDS_BY_ENV.get(args.env) or [])
        if not allowed:
            sys.exit(
                f"--k1 has no service-type ids configured for env={args.env}.\n"
                "Service type ids differ per environment. Run --list-candidates against "
                f"{args.env}, then populate K1_SERVICE_TYPE_IDS_BY_ENV['{args.env}'] "
                "(or pass --service-type-ids explicitly)."
            )

    run_stamp = stamp()
    log = JsonlWriter(args.out_dir, "migration_log_k1_beneficiary_miniq", args.env, run_stamp)
    skipped = JsonlWriter(args.out_dir, "skipped_k1_beneficiary_miniq", args.env, run_stamp)
    failed = JsonlWriter(args.out_dir, "failed_k1_beneficiary_miniq", args.env, run_stamp)

    counts = Counter()
    processed = 0

    print(f"{'APPLY' if args.apply else 'DRY RUN'}  env={args.env}  api={api_base}")
    print(f"mini-q form key={mini_q_form_key}  tags={tags}  requiresReview={requires_review}")
    print(f"allowlist={'ALL' if allowed is None else sorted(allowed)}")
    print(f"candidates={len(rows)}\n")

    for row in sorted(rows, key=lambda r: r["serviceId"]):
        service_id = row["serviceId"]

        if args.service_id and service_id != args.service_id:
            continue
        if args.user_id and row["userId"] != args.user_id:
            continue

        if not row["eligible"]:
            counts["skip_no_open_draft"] += 1
            skipped.write({**row, "reason": "no_non_terminal_service_draft"})
            continue
        if allowed is not None and row["serviceTypeId"] not in allowed:
            counts["skip_service_type"] += 1
            skipped.write({**row, "reason": "service_type_not_in_allowlist"})
            continue
        if not row["userId"] or not row["caseId"]:
            counts["skip_missing_ids"] += 1
            skipped.write({**row, "reason": "missing_userId_or_caseId"})
            continue
        if already_has_mini_q(db_dr, service_id, mini_q_form_key):
            counts["skip_already_has_mini_q"] += 1
            skipped.write({**row, "reason": "mini_q_already_exists"})
            continue

        if args.limit is not None and processed >= args.limit:
            counts["skip_limit"] += 1
            continue

        payload = build_payload(row, mini_q_form_key, tags, requires_review)
        processed += 1

        if not args.apply:
            counts["would_create"] += 1
            log.write({**row, "action": "would_create", "payload": payload})
            print(f"  would create  svc={service_id}  user={row['userId']}  {row['draftStatuses']}")
            continue

        created, error = post_data_request(api_base, api_key, payload)
        if error:
            counts["failed"] += 1
            failed.write({**row, "payload": payload, "error": error})
            print(f"  FAILED        svc={service_id}  {error}")
            continue

        counts["created"] += 1
        log.write({**row, "action": "created", "dataRequestId": created.get("id"), "payload": payload})
        print(f"  created       svc={service_id}  dataRequestId={created.get('id')}")

    print("\n--- summary ---")
    for key in sorted(counts):
        print(f"  {key}: {counts[key]}")
    for writer in (log, skipped, failed):
        if writer.count:
            print(f"  log: {writer.path}")
        writer.close()

    if counts["failed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
