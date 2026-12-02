#!/usr/bin/env python3
"""Set `flare_required: true` on the required-fields list in every live Docoloco form (AS-4106 step 3).

The $defs were seeded by `set_schema_required.py`, and csv-schema-merge now carries them onto any form
it rebuilds. This covers the forms nobody re-merges. The client form generator (miranda) is the only
thing that enforces `flare_required`; vinny ignores it (completion % counts every visible field).

Only inline top-level properties are edited. A `$ref`'d property already resolves to the seeded $def.
Each form is written with `expectedVersionId`, so a concurrent edit returns 409 and is skipped. The
data-collection API is copy-on-write, so every write is a new form version, and `revert` rolls each
logged form back to its previous version through `POST /forms/:id/revert`.

Heads-up: every bumped form makes the user-super-schema sweep enqueue recomputes for the users built
from it. Start with a small `--limit` and watch that queue before running the rest.

    ./backfill_form_required.py backfill                      # dry run, all forms
    ./backfill_form_required.py backfill --limit 3 --apply    # canary
    ./backfill_form_required.py backfill --apply
    ./backfill_form_required.py revert --log logs/<file>.jsonl --apply
"""
import argparse
import copy
import json
import logging
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError

from set_schema_required import DEFAULT_BASE_URL, FIELDS, LOG_DIR, call, fetch_schema

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger("as-4106-form-required")


def plan_form(schema: dict) -> tuple[dict, dict]:
    """Return (new schema, {field: previous value}) for the fields this form needs flipped."""
    after = copy.deepcopy(schema)
    previous = {}
    for field in FIELDS:
        node = after.get("properties", {}).get(field)
        if not isinstance(node, dict) or "$ref" in node or node.get("flare_required") is True:
            continue
        previous[field] = node.get("flare_required", "<unset>")
        node["flare_required"] = True
    return after, previous


def assert_only_required_changed(before: dict, after: dict, fields: set[str]) -> None:
    """Abort unless the two schemas differ only in flare_required on the given top-level properties."""
    a, b = copy.deepcopy(before), copy.deepcopy(after)
    for field in fields:
        a["properties"][field].pop("flare_required", None)
        b["properties"][field].pop("flare_required", None)
    if a != b:
        sys.exit("form schema changed beyond flare_required — refusing")


def append_log(path: Path, entry: dict) -> None:
    """Append one written form to the run log right away, so a partial run is still revertible."""
    with path.open("a") as f:
        f.write(json.dumps(entry) + "\n")


def cmd_backfill(args: argparse.Namespace) -> None:
    schema_doc = fetch_schema(args.base_url)
    forms = call(args.base_url, "GET", f"/data-collection/forms?dataSchemaId={schema_doc['id']}")["forms"]
    forms.sort(key=lambda f: f["key"])
    log.info("%d live forms on %s (%s) @ %s", len(forms), schema_doc["key"], schema_doc["id"], args.base_url)

    todo = []
    per_field = Counter()
    for form in forms:
        after, previous = plan_form(form["schema"])
        if previous:
            assert_only_required_changed(form["schema"], after, set(previous))
            todo.append((form, after, previous))
            per_field.update(previous.keys())
    log.info("%d forms need changes, %d fields in total", len(todo), sum(per_field.values()))
    for field in FIELDS:
        log.info("  %-24s %d", field, per_field[field])

    if args.limit is not None:
        todo = todo[: args.limit]
        log.info("--limit %d: %s", args.limit, ", ".join(f["key"] for f, _, _ in todo))

    if not args.apply:
        for form, _, previous in todo:
            log.info("  %-45s v%-3d %2d fields", form["key"], form["versionId"], len(previous))
        log.info("dry run — pass --apply to write")
        return

    LOG_DIR.mkdir(exist_ok=True)
    run_log = LOG_DIR / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-forms-backfill.jsonl"
    written, conflicts, rejected = 0, [], []
    for form, after, previous in todo:
        try:
            result = call(args.base_url, "PUT", f"/data-collection/forms/{form['id']}", {"schema": after, "expectedVersionId": form["versionId"]})
        except HTTPError as error:
            if error.code == 409:
                log.warning("  %-45s edited concurrently (409), skipped", form["key"])
                conflicts.append(form["key"])
                continue
            if error.code == 400:
                # The server validates the whole form; one already out of sync with the schema can't be saved at all.
                log.warning("  %-45s rejected (400), skipped: %s", form["key"], error.read()[:300].decode(errors="replace"))
                rejected.append(form["key"])
                continue
            sys.exit(f"{form['key']}: HTTP {error.code} {error.read()[:300]!r} — stopping; log so far: {run_log}")
        append_log(run_log, {"baseUrl": args.base_url, "id": form["id"], "key": form["key"], "fromVersionId": form["versionId"], "toVersionId": result["versionId"], "previous": previous})
        written += 1
        log.info("  %-45s v%d -> v%d  %d fields", form["key"], form["versionId"], result["versionId"], len(previous))

    log.info("done — %d forms written, %d skipped on 409 %s, %d rejected on 400 %s; log: %s", written, len(conflicts), conflicts, len(rejected), rejected, run_log)


def cmd_revert(args: argparse.Namespace) -> None:
    entries = [json.loads(line) for line in Path(args.log).read_text().splitlines() if line.strip()]
    if any(e["baseUrl"] != args.base_url for e in entries):
        sys.exit(f"log is not for {args.base_url}")
    log.info("%d forms to roll back", len(entries))
    if not args.apply:
        for e in entries:
            log.info("  %-45s v%d -> back to v%d", e["key"], e["toVersionId"], e["fromVersionId"])
        log.info("dry run — pass --apply to revert")
        return

    for e in entries:
        try:
            call(args.base_url, "POST", f"/data-collection/forms/{e['id']}/revert", {"targetVersionId": e["fromVersionId"], "expectedVersionId": e["toVersionId"]})
            log.info("  %-45s reverted to v%d", e["key"], e["fromVersionId"])
        except HTTPError as error:
            log.warning("  %-45s not reverted: HTTP %d (edited since?)", e["key"], error.code)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    sub = parser.add_subparsers(dest="command", required=True)
    p_run = sub.add_parser("backfill", help="set flare_required: true on the listed fields in every live form")
    p_run.add_argument("--limit", type=int, help="only the first N forms that need changes (canary)")
    p_run.add_argument("--apply", action="store_true")
    p_run.set_defaults(func=cmd_backfill)
    p_rev = sub.add_parser("revert", help="roll each form in a run log back to its previous version")
    p_rev.add_argument("--log", required=True)
    p_rev.add_argument("--apply", action="store_true")
    p_rev.set_defaults(func=cmd_revert)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
