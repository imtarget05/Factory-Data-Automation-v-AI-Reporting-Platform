# Replayable Manufacturing KPI Corrections

Implementation commit: `7b09609`.

The ETL now hashes raw files before parsing, reconciles event id plus
correction version, keeps the latest unambiguous correction, and quarantines
invalid or conflicting versions. The reconciliation result is deterministic
for shuffled replay and carries the source hash in frame attributes.

Raw local command:

```text
python3 -m pytest -q tests/test_versioned_corrections.py
```

Raw result:

```text
4 passed in 2.13s
```

The test also verifies 100 shuffled/replayed/corrected batches against an
independent KPI oracle and checks zero denominators produce `NaN`.
