# AS-5260 orphan package nodes backfill

Before vinny #8829, deleting a package root left its phases and scopes in the tree with no root.
This script sets `removedAt` on those nodes. Each node gets the delete time of its root.

```bash
python3 backfill_orphan_nodes.py --env production            # dry-run, writes a log
python3 backfill_orphan_nodes.py --env production --apply
python3 revert_orphan_nodes.py <log> --env production --apply
```

Run it after #8829 is live, so that no new orphan nodes come after the run.
