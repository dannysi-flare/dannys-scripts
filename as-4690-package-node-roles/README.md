# AS-4690 package node roles backfill

Adds the SERVICE / PHASE / SCOPE role property to package tree nodes sold before vinny #8068.

```bash
python3 backfill_node_roles.py --env staging            # dry-run, writes a log
python3 backfill_node_roles.py --env staging --apply
python3 revert_node_roles.py <log> --env staging --apply
```
