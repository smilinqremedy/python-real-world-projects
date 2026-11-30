"""
Data import, validation, and aggregation for Smart Energy Consumption Optimization.
Supports CSV meter reading imports (cumulative meter readings or interval kWh),
validates dates and numeric bounds, and aggregates daily, weekly, and monthly usage.
"""
from __future__ import annotations

import csv
import math
import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple


class ValidationError(ValueError):
    """Raised when imported meter data fails structural or value validation."""


@dataclass(frozen=True)
class EnergyRecord:
    """Validated single-day or interval electricity consumption record."""

    timestamp: datetime
    meter_reading_kwh: Optional[float]
    consumption_kwh: float
    is_peak_hour: bool = False

    @property
    def day(self) -> date:
        return self.timestamp.date()


def parse_timestamp(raw: str) -> datetime:
    """Parse ISO-8601 or common date/datetime strings into a datetime object."""
    text = (raw or "").strip()
    if not text:
        raise ValidationError("Empty date/timestamp field.")
    formats = (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d",
        "%d/%m/%Y",
        "%m/%d/%Y",
    )
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValidationError(f"Invalid date format: '{raw}'. Expected YYYY-MM-DD or YYYY-MM-DD HH:MM:SS.")


def parse_float(raw: Any, field_name: str) -> float:
    """Parse a finite non-negative float from CSV input."""
    if raw is None or str(raw).strip() == "":
        raise ValidationError(f"Missing numeric value for '{field_name}'.")
    try:
        value = float(str(raw).strip())
    except ValueError as exc:
        raise ValidationError(f"Non-numeric '{field_name}': '{raw}'.") from exc
    if not math.isfinite(value):
        raise ValidationError(f"Non-finite '{field_name}': '{raw}'.")
    if value < 0:
        raise ValidationError(f"Negative '{field_name}' ({value}) is invalid.")
    return value


def load_and_validate_csv(
    csv_path: str,
    strict: bool = False,
) -> Tuple[List[EnergyRecord], List[Dict[str, Any]]]:
    """
    Import electricity readings from CSV and validate dates, meter readings, and consumption.

    Supported columns:
      - `date` or `timestamp` (required)
      - `consumption_kwh` (optional if `meter_reading_kwh` is provided)
      - `meter_reading_kwh` (optional; cumulative counter must be non-decreasing)
      - `is_peak` / `period` (optional; peak vs off-peak flag)

    Returns (validated_sorted_records, validation_issues).
    If `strict=True`, raises ValidationError on the first invalid row.
    """
    issues: List[Dict[str, Any]] = []
    raw_rows: List[Tuple[int, datetime, Optional[float], Optional[float], bool]] = []

    with open(csv_path, "r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValidationError("CSV file is empty or missing header row.")

        normalized_fields = {f.strip().lower(): f for f in reader.fieldnames if f}
        date_col = normalized_fields.get("timestamp") or normalized_fields.get("date")
        if not date_col:
            raise ValidationError("CSV must contain a 'date' or 'timestamp' column.")

        cons_col = normalized_fields.get("consumption_kwh")
        meter_col = normalized_fields.get("meter_reading_kwh")
        if not cons_col and not meter_col:
            raise ValidationError("CSV must include 'consumption_kwh' or 'meter_reading_kwh'.")

        peak_col = normalized_fields.get("is_peak") or normalized_fields.get("period")

        for line_num, row in enumerate(reader, start=2):
            try:
                ts = parse_timestamp(row.get(date_col, ""))
                meter_val = (
                    parse_float(row[meter_col], "meter_reading_kwh")
                    if meter_col and str(row.get(meter_col, "")).strip() != ""
                    else None
                )
                cons_val = (
                    parse_float(row[cons_col], "consumption_kwh")
                    if cons_col and str(row.get(cons_col, "")).strip() != ""
                    else None
                )
                if meter_val is None and cons_val is None:
                    raise ValidationError("Both meter_reading_kwh and consumption_kwh are empty.")

                is_peak = False
                if peak_col:
                    raw_peak = str(row.get(peak_col, "")).strip().lower()
                    is_peak = raw_peak in {"1", "true", "yes", "peak"}
                else:
                    is_peak = 17 <= ts.hour <= 21

                raw_rows.append((line_num, ts, meter_val, cons_val, is_peak))
            except ValidationError as exc:
                if strict:
                    raise
                issues.append({"line": line_num, "error": str(exc), "row": dict(row)})

    # Sort chronologically before checking monotonic meter readings & deduplicating
    raw_rows.sort(key=lambda item: item[1])

    records: List[EnergyRecord] = []
    seen_timestamps = set()
    prev_meter: Optional[float] = None

    for line_num, ts, meter_val, cons_val, is_peak in raw_rows:
        if ts in seen_timestamps:
            msg = f"Duplicate timestamp '{ts.isoformat()}' skipped."
            if strict:
                raise ValidationError(msg)
            issues.append({"line": line_num, "error": msg})
            continue
        seen_timestamps.add(ts)

        computed_cons = cons_val
        if meter_val is not None:
            if prev_meter is not None and meter_val < prev_meter:
                msg = (
                    f"Meter reading decreased from {prev_meter:.2f} to {meter_val:.2f} "
                    f"at {ts.isoformat()}."
                )
                if strict:
                    raise ValidationError(msg)
                issues.append({"line": line_num, "error": msg})
                continue
            if computed_cons is None:
                computed_cons = 0.0 if prev_meter is None else round(meter_val - prev_meter, 4)
            prev_meter = meter_val

        assert computed_cons is not None
        if computed_cons > 10000.0:
            msg = f"Implausibly high single-period consumption ({computed_cons} kWh)."
            if strict:
                raise ValidationError(msg)
            issues.append({"line": line_num, "error": msg})
            continue

        records.append(
            EnergyRecord(
                timestamp=ts,
                meter_reading_kwh=meter_val,
                consumption_kwh=round(computed_cons, 4),
                is_peak_hour=is_peak,
            )
        )

    if not records:
        raise ValidationError("No valid electricity consumption records remain after validation.")

    return records, issues


def aggregate_consumption(records: List[EnergyRecord]) -> Dict[str, List[Dict[str, Any]]]:
    """Calculate daily, weekly (ISO week), and monthly consumption totals and averages."""
    daily_map: Dict[str, Dict[str, Any]] = {}
    weekly_map: Dict[str, Dict[str, Any]] = {}
    monthly_map: Dict[str, Dict[str, Any]] = {}

    for rec in records:
        d_key = rec.day.isoformat()
        iso_year, iso_week, _ = rec.day.isocalendar()
        w_key = f"{iso_year}-W{iso_week:02d}"
        m_key = rec.day.strftime("%Y-%m")

        for bucket, key in ((daily_map, d_key), (weekly_map, w_key), (monthly_map, m_key)):
            if key not in bucket:
                bucket[key] = {
                    "period": key,
                    "total_kwh": 0.0,
                    "peak_kwh": 0.0,
                    "off_peak_kwh": 0.0,
                    "readings": 0,
                }
            bucket[key]["total_kwh"] += rec.consumption_kwh
            if rec.is_peak_hour:
                bucket[key]["peak_kwh"] += rec.consumption_kwh
            else:
                bucket[key]["off_peak_kwh"] += rec.consumption_kwh
            bucket[key]["readings"] += 1

    def finalize(mapping: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
        result = []
        for key in sorted(mapping.keys()):
            entry = dict(mapping[key])
            entry["total_kwh"] = round(entry["total_kwh"], 3)
            entry["peak_kwh"] = round(entry["peak_kwh"], 3)
            entry["off_peak_kwh"] = round(entry["off_peak_kwh"], 3)
            entry["avg_kwh_per_reading"] = round(entry["total_kwh"] / entry["readings"], 3)
            result.append(entry)
        return result

    return {
        "daily": finalize(daily_map),
        "weekly": finalize(weekly_map),
        "monthly": finalize(monthly_map),
    }


def generate_sample_csv(
    output_path: str,
    n_days: int = 120,
    start_date: date = date(2026, 1, 1),
    seed: int = 42,
) -> str:
    """
    Generate realistic daily household/small-business meter readings CSV
    with weekday/weekend patterns, seasonal drift, and a few injected spikes.
    """
    rng = random.Random(seed)
    cumulative_meter = 12500.0
    spike_days = {18, 47, 83, 105}

    with open(output_path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", "meter_reading_kwh", "consumption_kwh", "period"])
        for i in range(n_days):
            current = start_date + timedelta(days=i)
            weekday_factor = 1.15 if current.weekday() < 5 else 0.90
            seasonal = 2.2 * math.sin(2 * math.pi * i / 60.0)
            base_kwh = 16.5 * weekday_factor + seasonal + rng.gauss(0.0, 1.4)
            if i in spike_days:
                base_kwh += rng.uniform(14.0, 22.0)
            consumption = round(max(4.0, base_kwh), 2)
            cumulative_meter = round(cumulative_meter + consumption, 2)
            period = "peak" if current.weekday() < 5 and i % 3 == 0 else "off_peak"
            writer.writerow([current.isoformat(), cumulative_meter, consumption, period])

    return output_path
