"""Resolve versioned manufacturing events without modifying their raw source."""

from __future__ import annotations

from typing import Any

import pandas as pd


EVENT_ID = "Event_ID"
CORRECTION_VERSION = "Correction_Version"
EVENT_TIME_COLUMNS = ("Event_Time", "Date")


def reconcile_versioned_events(frame: pd.DataFrame) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    """Keep the latest unambiguous correction per event; quarantine invalid rows."""
    if EVENT_ID not in frame.columns and CORRECTION_VERSION not in frame.columns:
        return frame, []

    event_time_column = next((name for name in EVENT_TIME_COLUMNS if name in frame.columns), None)
    if EVENT_ID not in frame.columns or CORRECTION_VERSION not in frame.columns or not event_time_column:
        return frame.iloc[0:0].copy(), [
            {
                "row_index": int(index),
                "field": "Event_ID/Correction_Version/Event_Time",
                "value": "missing event identity, correction version, or event time",
                "rule": "versioned_event_contract",
            }
            for index in frame.index
        ]

    records: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    for index, row in frame.iterrows():
        event_id = row[EVENT_ID]
        version = pd.to_numeric(row[CORRECTION_VERSION], errors="coerce")
        event_time = pd.to_datetime(row[event_time_column], errors="coerce", utc=True)
        if (
            pd.isna(event_id)
            or not str(event_id).strip()
            or pd.isna(version)
            or float(version) < 1
            or not float(version).is_integer()
            or pd.isna(event_time)
        ):
            violations.append({
                "row_index": int(index),
                "field": "Event_ID/Correction_Version/Event_Time",
                "value": f"{event_id!s}/{row[CORRECTION_VERSION]!s}/{row[event_time_column]!s}",
                "rule": "valid_versioned_event",
            })
            continue
        record = row.to_dict()
        record[CORRECTION_VERSION] = int(version)
        record["__event_time_sort"] = event_time
        record["__source_row"] = int(index)
        records.append(record)

    accepted: list[dict[str, Any]] = []
    conflicted_events: set[str] = set()
    groups: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for record in records:
        groups.setdefault((str(record[EVENT_ID]), record[CORRECTION_VERSION]), []).append(record)

    for (event_id, version), rows in groups.items():
        payloads = {
            tuple(
                (column, repr(row[column]))
                for column in frame.columns
                if column != CORRECTION_VERSION
            )
            for row in rows
        }
        if len(payloads) > 1:
            conflicted_events.add(event_id)
            violations.extend(
                {
                    "row_index": row["__source_row"],
                    "field": CORRECTION_VERSION,
                    "value": version,
                    "rule": "conflicting_same_version",
                }
                for row in rows
            )
        else:
            accepted.append(rows[0])

    accepted = [row for row in accepted if str(row[EVENT_ID]) not in conflicted_events]
    latest: dict[str, dict[str, Any]] = {}
    for row in accepted:
        event_id = str(row[EVENT_ID])
        current = latest.get(event_id)
        if current is None or row[CORRECTION_VERSION] > current[CORRECTION_VERSION]:
            latest[event_id] = row

    resolved = sorted(
        latest.values(),
        key=lambda row: (row["__event_time_sort"], str(row[EVENT_ID]), row[CORRECTION_VERSION]),
    )
    result = pd.DataFrame(
        [{column: row[column] for column in frame.columns} for row in resolved],
        columns=frame.columns,
    )
    result.attrs.update(frame.attrs)
    result.attrs["versioned_event_rows"] = True
    return result.reset_index(drop=True), violations
