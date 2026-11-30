# DA-19: data schema types

`backfill_data_schema_types.py` gives `data-collection.dataschemas` a type by purpose:

- The docoloco schema and each JURISDICTION schema get `QUESTIONNAIRE`.
- The required documents schema gets `DOCUMENTS`.
- The script unsets the other legacy `FORM` and `SCHEMA` values.
- The script drops the old jurisdiction index. The service creates the new index on boot.

Run it in an environment before the vinny deploy of #8794 to that environment.

```bash
./venv/bin/python3 da-19-data-schema-types/backfill_data_schema_types.py --env staging            # dry run
./venv/bin/python3 da-19-data-schema-types/backfill_data_schema_types.py --env staging --apply    # writes backup_*.jsonl first
./venv/bin/python3 da-19-data-schema-types/backfill_data_schema_types.py --env staging --revert da-19-data-schema-types/backup_staging_<stamp>.jsonl
```

Staging ran on 2026-11-30 (77 documents). Production waits for the merge.
