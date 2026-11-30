"""
Historical traffic dataset generation, CSV ingestion, validation, and exploratory analysis.
"""
from __future__ import annotations

import csv
import math
import random
import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple


class TrafficDataError(ValueError):
    """Raised when traffic CSV records fail validation."""


@dataclass(frozen=True)
class TrafficRecord:
    """Validated hourly traffic measurement for a sensor/intersection location."""

    timestamp: datetime
    location: str
    vehicle_count: int
    avg_speed_kmh: Optional[float] = None


def _parse_dt(raw: str) -> datetime:
    text = (raw or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise TrafficDataError(f"Invalid timestamp '{raw}'.")


def load_and_clean_traffic_csv(
    csv_path: str,
    strict: bool = False,
) -> Tuple[List[TrafficRecord], List[Dict[str, Any]]]:
    """
    Import historical traffic CSV, validate timestamps/locations/counts,
    and deduplicate (location, timestamp) pairs in chronological order.
    """
    issues: List[Dict[str, Any]] = []
    parsed: List[TrafficRecord] = []

    with open(csv_path, "r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise TrafficDataError("CSV file is empty or missing headers.")

        cols = {c.strip().lower(): c for c in reader.fieldnames if c}
        ts_col = cols.get("timestamp") or cols.get("datetime") or cols.get("date")
        loc_col = cols.get("location") or cols.get("junction") or cols.get("sensor_id")
        vol_col = cols.get("vehicle_count") or cols.get("traffic_volume") or cols.get("volume")
        spd_col = cols.get("avg_speed_kmh") or cols.get("speed_kmh")

        if not (ts_col and loc_col and vol_col):
            raise TrafficDataError(
                "CSV must contain 'timestamp', 'location', and 'vehicle_count' (or 'traffic_volume') columns."
            )

        for idx, row in enumerate(reader, start=2):
            try:
                ts = _parse_dt(row.get(ts_col, ""))
                location = str(row.get(loc_col, "")).strip()
                if not location:
                    raise TrafficDataError("Empty location field.")

                raw_vol = str(row.get(vol_col, "")).strip()
                if raw_vol == "":
                    raise TrafficDataError("Missing vehicle_count.")
                vol_f = float(raw_vol)
                if not math.isfinite(vol_f) or vol_f < 0 or vol_f > 50000:
                    raise TrafficDataError(f"Out-of-bounds vehicle_count: {raw_vol}")
                vol = int(round(vol_f))

                speed: Optional[float] = None
                if spd_col and str(row.get(spd_col, "")).strip() != "":
                    spd_f = float(str(row[spd_col]).strip())
                    if not math.isfinite(spd_f) or spd_f < 0 or spd_f > 200:
                        raise TrafficDataError(f"Invalid avg_speed_kmh: {row[spd_col]}")
                    speed = round(spd_f, 2)

                parsed.append(TrafficRecord(timestamp=ts, location=location, vehicle_count=vol, avg_speed_kmh=speed))
            except (TrafficDataError, ValueError) as exc:
                if strict:
                    raise TrafficDataError(f"Line {idx}: {exc}") from exc
                issues.append({"line": idx, "error": str(exc)})

    # Sort chronologically and deduplicate (location, timestamp)
    parsed.sort(key=lambda r: (r.location, r.timestamp))
    cleaned: List[TrafficRecord] = []
    seen = set()
    for rec in parsed:
        key = (rec.location, rec.timestamp)
        if key in seen:
            issues.append({"line": None, "error": f"Duplicate record for {rec.location} at {rec.timestamp.isoformat()}"})
            continue
        seen.add(key)
        cleaned.append(rec)

    if not cleaned:
        raise TrafficDataError("No valid traffic records remained after cleaning.")

    cleaned.sort(key=lambda r: (r.timestamp, r.location))
    return cleaned, issues


def analyze_by_time_and_location(records: List[TrafficRecord]) -> Dict[str, Any]:
    """Summarize traffic volume across locations and hours, and identify peak congestion periods."""
    by_location: Dict[str, List[int]] = {}
    by_hour: Dict[int, List[int]] = {h: [] for h in range(24)}
    by_loc_hour: Dict[Tuple[str, int], List[int]] = {}

    for rec in records:
        by_location.setdefault(rec.location, []).append(rec.vehicle_count)
        by_hour[rec.timestamp.hour].append(rec.vehicle_count)
        by_loc_hour.setdefault((rec.location, rec.timestamp.hour), []).append(rec.vehicle_count)

    location_summary = []
    for loc in sorted(by_location):
        vals = by_location[loc]
        location_summary.append(
            {
                "location": loc,
                "records": len(vals),
                "mean_volume": round(statistics.mean(vals), 1),
                "max_volume": max(vals),
                "min_volume": min(vals),
                "p90_volume": round(sorted(vals)[int(0.9 * (len(vals) - 1))], 1),
            }
        )

    hourly_profile = []
    for hour in range(24):
        vals = by_hour[hour]
        avg_v = round(statistics.mean(vals), 1) if vals else 0.0
        hourly_profile.append({"hour": hour, "avg_volume": avg_v, "samples": len(vals)})

    # Identify peak hours per location (top 3 hours by average volume)
    peak_periods: List[Dict[str, Any]] = []
    for loc in sorted(by_location):
        loc_hours = [
            (hour, statistics.mean(by_loc_hour[(loc, hour)]))
            for hour in range(24)
            if (loc, hour) in by_loc_hour
        ]
        loc_hours.sort(key=lambda item: item[1], reverse=True)
        loc_mean = statistics.mean(by_location[loc])
        for hour, avg_vol in loc_hours[:3]:
            ratio = avg_vol / max(loc_mean, 1.0)
            congestion = "Severe" if ratio >= 1.45 else ("High" if ratio >= 1.2 else "Moderate")
            peak_periods.append(
                {
                    "location": loc,
                    "hour": f"{hour:02d}:00",
                    "avg_volume": round(avg_vol, 1),
                    "congestion_level": congestion,
                }
            )

    return {
        "location_summary": location_summary,
        "hourly_profile": hourly_profile,
        "peak_periods": peak_periods,
    }


def generate_sample_traffic_csv(
    output_path: str,
    n_days: int = 30,
    locations: Tuple[str, ...] = ("Downtown_A", "Highway_North_B", "TechPark_C"),
    seed: int = 42,
) -> str:
    """Generate synthetic hourly historical traffic dataset across multiple locations."""
    rng = random.Random(seed)
    start = datetime(2026, 3, 1, 0, 0, 0)
    loc_bases = {
        "Downtown_A": 420.0,
        "Highway_North_B": 680.0,
        "TechPark_C": 310.0,
    }

    with open(output_path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["timestamp", "location", "vehicle_count", "avg_speed_kmh"])
        for day_offset in range(n_days):
            for hour in range(24):
                ts = start + timedelta(days=day_offset, hours=hour)
                is_weekend = ts.weekday() >= 5
                # Bimodal commuter rush peaks around 8am and 17pm on weekdays
                if not is_weekend:
                    morning_peak = math.exp(-((hour - 8) ** 2) / 4.5)
                    evening_peak = math.exp(-((hour - 17) ** 2) / 5.5)
                    diurnal = 0.35 + 0.95 * morning_peak + 1.1 * evening_peak
                else:
                    midday_peak = math.exp(-((hour - 13) ** 2) / 14.0)
                    diurnal = 0.30 + 0.65 * midday_peak

                for loc in locations:
                    base = loc_bases.get(loc, 400.0)
                    trend = 1.0 + 0.002 * day_offset
                    vol = max(15, int(round(base * diurnal * trend + rng.gauss(0, base * 0.06))))
                    # Speed drops nonlinearly as volume rises
                    free_flow = 65.0 if "Highway" in loc else 48.0
                    congestion_factor = min(0.75, (vol / (base * 2.2)) ** 1.4)
                    speed = round(max(10.0, free_flow * (1.0 - congestion_factor) + rng.gauss(0, 2.0)), 1)
                    writer.writerow([ts.strftime("%Y-%m-%d %H:%M:%S"), loc, vol, speed])

    return output_path
