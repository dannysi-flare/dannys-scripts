# AS-4123 — ServiceDraft/DataRequest shadow-write alignment check

Read-only verification that `data-requests-ms`'s phase-1 dual-write ([PR #7091](https://github.com/Marble-rnd/vinny/pull/7091),
merged 2026-08-02) is keeping the legacy `servicedrafts` collection and the new `datarequests`
collection in sync. Background/full plan: [AS-4123](https://linear.app/helloflare/issue/AS-4123).

## Usage

```bash
# against production (default), only ServiceDrafts touched since the dual-write shipped
python3 check_shadow_alignment.py

# against staging
python3 check_shadow_alignment.py --env staging

# narrower window
python3 check_shadow_alignment.py --since 2026-08-08T00:00:00Z
```

Requires `MONGODB_PRODUCTION_URI` / `MONGODB_STAGING_URI` in your environment (see the
`mongo-staging` skill / `~/.claude/.claude.local.md` for where these come from), or pass
`--uri` directly. **Production creds here are read-only** — this script only ever runs
`find()`, never writes.

## What it checks

For every ServiceDraft updated at/after `--since` (default: the PR #7091 merge time), finds
its sibling "drafts" DataRequest using the exact same correlation logic the app itself uses
(`userId` + `tags` containing `[serviceId, 'drafts']`, excluding `isMiniQuestionnaire: true`),
then checks whether `ServiceDraft.status` maps onto the sibling's `reviewStatus`/`status` the
way the dual-write is supposed to produce. See the docstring at the top of
`check_shadow_alignment.py` for the exact mapping and for the two already-understood,
non-bug mismatch patterns found so far (a pre-deploy timing artifact, and an ongoing
"terminal-sibling race" trickle from `completeIntakeQuestionnaire` — see AS-4123's comments
for the full root-cause writeup).

## Output

Prints a summary (aligned / mismatch / ambiguous / no-match counts) to stdout. If anything
other than "aligned" is found, writes the offending records to a timestamped
`shadow_alignment_issues_<env>_<stamp>.jsonl` in this folder for follow-up — **check new
findings against the two known patterns above before treating them as a new bug.**

## History

Originally run ad-hoc via `mongosh --eval` during phase-1 verification (2026-08-04 through
2026-08-09); converted to this script so the check is reusable/handoff-able rather than
re-derived from scratch each time. If this needs to become a recurring/scheduled check
(e.g. feeding phase 2's comparison tooling or a Coralogix/Slack alert), that's a natural next
step — currently it's just a manual, on-demand script.
