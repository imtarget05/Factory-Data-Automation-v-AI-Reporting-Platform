from __future__ import annotations

import csv
import hashlib
import random

import pandas as pd
import pytest

from app.etl import pipeline
from app.etl.corrections import reconcile_versioned_events
from app.etl.kpi_engine import calculate_daily_production
from app.etl.pipeline import load_and_clean_all


def _rows(batch: int) -> list[dict]:
    rows = []
    for event_number in range(8):
        event_id = f"line-{batch}-event-{event_number}"
        target = 100 + event_number
        first_actual = 70 + event_number
        rows.append({
            "Event_ID": event_id,
            "Correction_Version": 1,
            "Event_Time": "2026-01-01T08:00:00Z",
            "Date": "2026-01-01",
            "Target_Qty": target,
            "Actual_Qty": first_actual,
            "Good_Qty": first_actual - 2,
            "Reject_Qty": 2,
            "Cycle_Time_sec": 30.0,
        })
        if event_number % 2 == 0:
            corrected = first_actual + 5
            rows.append({
                **rows[-1],
                "Correction_Version": 2,
                "Actual_Qty": corrected,
                "Good_Qty": corrected - 2,
            })
        if event_number % 3 == 0:
            rows.append(dict(rows[-1]))
    return rows


def _golden(rows: list[dict]) -> dict[str, int]:
    latest: dict[str, dict] = {}
    for row in rows:
        if row["Event_ID"] not in latest or row["Correction_Version"] > latest[row["Event_ID"]]["Correction_Version"]:
            latest[row["Event_ID"]] = row
    return {
        "target": sum(row["Target_Qty"] for row in latest.values()),
        "actual": sum(row["Actual_Qty"] for row in latest.values()),
        "good": sum(row["Good_Qty"] for row in latest.values()),
        "reject": sum(row["Reject_Qty"] for row in latest.values()),
    }


def test_one_hundred_shuffled_replay_batches_match_independent_kpi_oracle():
    for batch in range(100):
        rows = _rows(batch)
        expected = _golden(rows)
        shuffled = list(rows)
        random.Random(8700 + batch).shuffle(shuffled)
        raw = pd.DataFrame(shuffled + shuffled[:3])
        raw.attrs["source_sha256"] = hashlib.sha256(repr(shuffled).encode()).hexdigest()

        resolved, violations = reconcile_versioned_events(raw)
        assert violations == []
        assert len(resolved) == 8
        assert resolved["Event_ID"].is_unique
        assert resolved["Correction_Version"].max() == 2

        daily = calculate_daily_production(resolved).iloc[0]
        assert int(daily["Total_Target"]) == expected["target"]
        assert int(daily["Total_Actual"]) == expected["actual"]
        assert int(daily["Total_Good"]) == expected["good"]
        assert int(daily["Total_Reject"]) == expected["reject"]
        assert resolved.attrs["source_sha256"] == raw.attrs["source_sha256"]
        assert raw.attrs["source_sha256"] == hashlib.sha256(repr(shuffled).encode()).hexdigest()


def test_invalid_and_conflicting_corrections_are_quarantined():
    rows = _rows(1)
    rows.extend([
        {**rows[0], "Correction_Version": 3, "Actual_Qty": rows[0]["Actual_Qty"] + 1},
        {**rows[0], "Correction_Version": 3, "Actual_Qty": rows[0]["Actual_Qty"] + 2},
        {**rows[1], "Correction_Version": 0},
        {**rows[1], "Event_Time": "not-a-time"},
    ])
    resolved, violations = reconcile_versioned_events(pd.DataFrame(rows))
    assert len(violations) == 4
    assert "line-1-event-0" not in set(resolved["Event_ID"])


def test_canonical_rows_follow_corrected_event_time_not_import_order():
    rows = [
        {**_rows(3)[0], "Event_ID": "later", "Event_Time": "2026-01-02T09:00:00Z"},
        {**_rows(3)[1], "Event_ID": "earlier", "Event_Time": "2026-01-01T09:00:00Z"},
    ]
    resolved, violations = reconcile_versioned_events(pd.DataFrame(rows))
    assert violations == []
    assert resolved["Event_ID"].tolist() == ["earlier", "later"]


def test_replay_with_mismatched_revision_uses_latest_version_not_import_order():
    original = _rows(4)[0]
    corrected = {
        **original,
        "Correction_Version": 2,
        "Actual_Qty": original["Actual_Qty"] + 5,
        "Good_Qty": original["Good_Qty"] + 5,
    }
    stale_replay = {
        **original,
        "Correction_Version": 1,
        "Actual_Qty": original["Actual_Qty"] - 10,
    }

    resolved, violations = reconcile_versioned_events(
        pd.DataFrame([corrected, stale_replay])
    )

    assert violations == []
    assert resolved["Event_ID"].tolist() == [original["Event_ID"]]
    assert resolved.iloc[0]["Correction_Version"] == 2
    assert resolved.iloc[0]["Actual_Qty"] == corrected["Actual_Qty"]


def test_pipeline_replays_one_raw_file_to_the_latest_correction_without_mutating_it(tmp_path):
    raw_path = tmp_path / "production.csv"
    raw_path.write_text(
        "\n".join([
            "Event_ID,Correction_Version,Event_Time,Date,Line,Shift,Product,Machine_ID,"
            "Worker_ID,Target_Qty,Actual_Qty,Good_Qty,Reject_Qty,Cycle_Time_sec,Created_At",
            "event-1,1,2026-01-01T08:00:00Z,2026-01-01,L1,Morning,P1,M1,W1,"
            "100,70,68,2,30,2026-01-01T08:01:00Z",
            "event-1,2,2026-01-01T09:00:00Z,2026-01-01,L1,Morning,P1,M1,W1,"
            "100,75,73,2,30,2026-01-01T09:01:00Z",
        ]),
        encoding="utf-8",
    )
    before = raw_path.read_bytes()
    datasets = load_and_clean_all(str(tmp_path))
    after = raw_path.read_bytes()

    assert after == before
    assert set(datasets) == {"production"}
    resolved = datasets["production"]
    assert len(resolved) == 1
    assert resolved.iloc[0]["Event_ID"] == "event-1"
    assert resolved.iloc[0]["Correction_Version"] == 2
    assert resolved.iloc[0]["Actual_Qty"] == 75
    assert resolved.iloc[0]["_source_sha256"] == hashlib.sha256(before).hexdigest()


def test_pipeline_quarantines_malformed_csv_record_and_keeps_valid_rows(tmp_path, monkeypatch):
    raw_path = tmp_path / "production_shift.csv"
    raw_path.write_text(
        "\n".join([
            "Event_ID,Correction_Version,Event_Time,Date,Line,Shift,Product,Machine_ID,"
            "Worker_ID,Target_Qty,Actual_Qty,Good_Qty,Reject_Qty,Cycle_Time_sec,Created_At",
            "event-good,1,2026-01-01T08:00:00Z,2026-01-01,L1,Morning,P1,M1,W1,"
            "100,70,68,2,30,2026-01-01T08:01:00Z",
            "",
            "event-bad,1,2026-01-01T08:00:00Z,2026-01-01,L1,Morning,P1,M1,W2,"
            "100,70,68,2,30,2026-01-01T08:01:00Z,unexpected-column",
        ]),
        encoding="utf-8",
    )
    before = raw_path.read_bytes()
    quarantine_path = tmp_path / "quarantine.csv"
    write_quarantine = pipeline.write_quarantine

    def write_to_test_quarantine(violations, dataset, source_file="", **kwargs):
        return write_quarantine(
            violations,
            dataset=dataset,
            source_file=source_file,
            path=str(quarantine_path),
        )

    monkeypatch.setattr(pipeline, "write_quarantine", write_to_test_quarantine)

    datasets = load_and_clean_all(str(tmp_path))

    assert raw_path.read_bytes() == before
    assert datasets["production"]["Event_ID"].tolist() == ["event-good"]
    with quarantine_path.open(newline="", encoding="utf-8") as stream:
        rejected = list(csv.DictReader(stream))
    assert len(rejected) == 1
    assert rejected[0]["dataset"] == "production"
    assert rejected[0]["source_file"] == "production_shift.csv"
    assert rejected[0]["row_index"] == "1"
    assert rejected[0]["field"] == "__csv_record__"
    assert rejected[0]["rule"] == "field_count_mismatch:expected=15,actual=16"


def test_zero_denominators_are_reported_as_not_available():
    frame = pd.DataFrame([{
        "Event_ID": "zero-output",
        "Correction_Version": 1,
        "Event_Time": "2026-01-01T08:00:00Z",
        "Date": "2026-01-01",
        "Target_Qty": 0,
        "Actual_Qty": 0,
        "Good_Qty": 0,
        "Reject_Qty": 0,
        "Cycle_Time_sec": 0,
    }])
    resolved, _ = reconcile_versioned_events(frame)
    daily = calculate_daily_production(resolved).iloc[0]
    assert pd.isna(daily["Achievement_Rate_pct"])
    assert pd.isna(daily["Reject_Rate_pct"])
    assert pd.isna(daily["Yield_pct"])
