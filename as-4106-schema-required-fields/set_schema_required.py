#!/usr/bin/env python3
"""Set `flare_required: true` on the required-fields list in the Docoloco Schema $defs (AS-4106).

After draft-driver-100x #353 the csv-schema-merge treats `flare_required` on a $def as schema-owned:
a CSV can't write it, and a $def `true` wins on every form the next merge builds. So the $defs have
to be seeded directly, through the data-collection API (same PUT the csv-schema-deploy skill uses).

Only the listed $defs are touched. Anything else differing after the edit aborts the run. Every
--apply run writes a log with the full pre-change schema and each field's previous value, and
`revert` restores exactly those values (not the whole backup, so later deploys survive).

Both subcommands are dry-run unless `--apply` is passed:

    ./set_schema_required.py set
    ./set_schema_required.py set --apply
    ./set_schema_required.py revert --log logs/<file>.json --apply

Production: `--base-url https://api.platform.flaretechnologies.com` with a production X_API_KEY.
"""
import argparse
import copy
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

SCHEMA_KEY = "Docoloco Schema"
DEFAULT_BASE_URL = "https://api.artemis.flaretechnologies.com"
ALLOWED_HOST_SUFFIXES = (".flaretechnologies.com", ".helloflare.com")
LOG_DIR = Path(__file__).resolve().parent / "logs"

# "Required Only" tab of the Izzy Required Fields Recs sheet, signed off by Noa.
FIELDS = [
    "clientDob",
    "clientPhone",
    "firstName",
    "lastName",
    "clientSSN",
    "clientEmail",
    "addressCity",
    "addressStreet",
    "clientState",
    "clientZip",
    "opposingPartyFirstName",
    "opposingPartyLastName",
    "opposingPartyGender",
    "numberChildren",
    "dateMarried",
    "ssn3",
    "dl3",
]

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger("as-4106-schema-required")


def load_key() -> str:
    """Read X_API_KEY from the environment or the repo `.env`. Never logged."""
    key = os.environ.get("X_API_KEY")
    if not key:
        env_file = Path(__file__).resolve().parent.parent / ".env"
        if env_file.exists():
            for line in env_file.read_text().splitlines():
                name, _, value = line.partition("=")
                if name.strip() == "X_API_KEY":
                    key = value.strip().strip("\"'")
                    break
    if not key:
        sys.exit("X_API_KEY is not set — export it or put it in the repo's .env (see env.example)")
    return key


def call(base: str, method: str, path: str, body: dict | None = None) -> dict:
    """Send a request to a Flare host and return the parsed JSON body."""
    host = urlparse(base).hostname or ""
    if not host.endswith(ALLOWED_HOST_SUFFIXES):
        sys.exit(f"refusing to send the API key to {host!r} — expected a Flare host")
    data = json.dumps(body).encode() if body is not None else None
    headers = {"x-api-key": load_key(), "Content-Type": "application/json"}
    with urlopen(Request(f"{base}{path}", data=data, headers=headers, method=method), timeout=300) as response:
        return json.load(response)


def fetch_schema(base: str) -> dict:
    """Fetch the Docoloco Schema document ({id, name, key, schema, updatedAt, ...})."""
    found = call(base, "GET", f"/data-collection/data-schemas?keys[]={quote(SCHEMA_KEY)}")["dataSchemas"]
    if len(found) != 1:
        sys.exit(f"expected exactly one {SCHEMA_KEY!r}, got {len(found)}")
    return found[0]


def put_schema(base: str, doc: dict, schema: dict) -> dict:
    """PUT the schema back, keeping the document's own name/key (they read swapped, so never hardcode)."""
    result = call(base, "PUT", f"/data-collection/data-schemas/{doc['id']}", {"name": doc["name"], "key": doc["key"], "schema": schema})
    if "id" not in result or "error" in result or "statusCode" in result:
        sys.exit(f"PUT failed: {json.dumps(result)[:500]}")
    return result


def assert_only_changed(before: dict, after: dict, allowed: set[str]) -> None:
    """Abort unless the only differing $defs are the allowed ones, with the same $defs key set."""
    b, a = before.get("$defs", {}), after.get("$defs", {})
    if set(b) != set(a):
        sys.exit(f"$defs key set changed: -{sorted(set(b) - set(a))} +{sorted(set(a) - set(b))}")
    changed = {k for k in b if b[k] != a[k]}
    if not changed <= allowed:
        sys.exit(f"unexpected $defs changed: {sorted(changed - allowed)}")
    if {k: v for k, v in before.items() if k != "$defs"} != {k: v for k, v in after.items() if k != "$defs"}:
        sys.exit("something outside $defs changed")


def write_log(operation: str, payload: dict) -> Path:
    """Persist what an --apply run changed, so `revert` has something to read."""
    LOG_DIR.mkdir(exist_ok=True)
    path = LOG_DIR / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{operation}.json"
    path.write_text(json.dumps({"operation": operation, "recordedAt": datetime.now(timezone.utc).isoformat(), **payload}, indent=1))
    log.info("log written: %s", path)
    return path


def cmd_set(args: argparse.Namespace) -> None:
    doc = fetch_schema(args.base_url)
    before = doc["schema"]
    defs = before.get("$defs", {})
    log.info("%s %s @ %s — %d $defs, updatedAt %s", doc["key"], doc["id"], args.base_url, len(defs), doc.get("updatedAt"))

    missing = [f for f in FIELDS if f not in defs]
    if missing:
        sys.exit(f"not in $defs, refusing to create them: {missing}")

    after = copy.deepcopy(before)
    previous = {}
    for field in FIELDS:
        current = defs[field].get("flare_required", "<unset>")
        if current is True:
            log.info("  %-24s already true", field)
            continue
        previous[field] = current
        after["$defs"][field]["flare_required"] = True
        log.info("  %-24s %s -> true", field, current)

    if not previous:
        log.info("nothing to change")
        return
    assert_only_changed(before, after, set(previous))
    log.info("%d $defs to change", len(previous))

    if not args.apply:
        log.info("dry run — pass --apply to PUT")
        return

    write_log("set", {"baseUrl": args.base_url, "schemaId": doc["id"], "updatedAtBefore": doc.get("updatedAt"), "previous": previous, "schemaBefore": before})
    put_schema(args.base_url, doc, after)
    verify = fetch_schema(args.base_url)["schema"]
    assert_only_changed(before, verify, set(previous))
    bad = [f for f in previous if verify["$defs"][f].get("flare_required") is not True]
    if bad:
        sys.exit(f"PUT returned OK but these are not true on re-read: {bad}")
    log.info("done — %d $defs now flare_required: true, $defs count %d", len(previous), len(verify["$defs"]))


def cmd_revert(args: argparse.Namespace) -> None:
    record = json.loads(Path(args.log).read_text())
    if record["baseUrl"] != args.base_url:
        sys.exit(f"log is for {record['baseUrl']}, not {args.base_url}")
    doc = fetch_schema(args.base_url)
    if doc["id"] != record["schemaId"]:
        sys.exit(f"schema id changed: log {record['schemaId']}, now {doc['id']}")

    before = doc["schema"]
    after = copy.deepcopy(before)
    for field, value in record["previous"].items():
        target = after["$defs"].get(field)
        if target is None:
            log.warning("  %-24s no longer in $defs, skipping", field)
            continue
        if value == "<unset>":
            target.pop("flare_required", None)
        else:
            target["flare_required"] = value
        log.info("  %-24s -> %s", field, value)
    assert_only_changed(before, after, set(record["previous"]))

    if not args.apply:
        log.info("dry run — pass --apply to PUT")
        return
    write_log("revert", {"baseUrl": args.base_url, "schemaId": doc["id"], "revertedLog": str(args.log), "schemaBefore": before})
    put_schema(args.base_url, doc, after)
    log.info("reverted %d $defs", len(record["previous"]))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    sub = parser.add_subparsers(dest="command", required=True)
    p_set = sub.add_parser("set", help="set flare_required: true on the listed $defs")
    p_set.add_argument("--apply", action="store_true")
    p_set.set_defaults(func=cmd_set)
    p_rev = sub.add_parser("revert", help="restore the values a logged `set` run replaced")
    p_rev.add_argument("--log", required=True)
    p_rev.add_argument("--apply", action="store_true")
    p_rev.set_defaults(func=cmd_revert)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
