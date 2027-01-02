# S10 Interview Evidence

- Reconciliation: `app/etl/corrections.py`
- ETL provenance: `app/etl/pipeline.py`
- Deterministic KPI: `app/etl/kpi_engine.py`
- Tests: `tests/test_versioned_corrections.py`

This evidence is local synthetic replay only. It does not validate a live
Azure deployment or the durable ETL worker under a real broker.

45-second answer: the ETL reconciles event id plus correction version,
selects the latest unambiguous correction, and quarantines conflicts.
At candidate `50c7a9d...`, 7 focused synthetic tests pass. The proof uses
in-memory frames and temporary CSV files, not a live durable worker.

Vietnamese 2-minute walkthrough: raw provenance is hashed before parsing;
correction rows are grouped by event id and version, conflicting same-version
payloads are quarantined, and the latest valid version is selected. The
focused tests cover shuffle replay, stale revision, malformed field count,
KPI recomputation, and byte preservation. They do not prove broker
redelivery, real PostgreSQL stage state, or external artifact replay.
