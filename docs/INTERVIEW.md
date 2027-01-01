# S10 Interview Evidence

- Reconciliation: `app/etl/corrections.py`
- ETL provenance: `app/etl/pipeline.py`
- Deterministic KPI: `app/etl/kpi_engine.py`
- Tests: `tests/test_versioned_corrections.py`

This evidence is local synthetic replay only. It does not validate a live
Azure deployment or the durable ETL worker under a real broker.
