"""
Report generation and CSV/JSON export utilities for Smart Energy Consumption Optimization.
"""
from __future__ import annotations

import csv
import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, List


def export_reports(
    output_dir: str,
    aggregations: Dict[str, List[Dict[str, Any]]],
    anomalies: List[Dict[str, Any]],
    cost_summary: Dict[str, Any],
    recommendations_payload: Dict[str, Any],
    forecast_payload: Dict[str, Any] | None = None,
) -> Dict[str, str]:
    """
    Export daily/monthly consumption CSV reports and a structured JSON summary report.
    Returns paths to the generated artifacts.
    """
    os.makedirs(output_dir, exist_ok=True)

    daily_csv_path = os.path.join(output_dir, "daily_consumption_report.csv")
    with open(daily_csv_path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["period", "total_kwh", "peak_kwh", "off_peak_kwh", "readings", "avg_kwh_per_reading"],
        )
        writer.writeheader()
        writer.writerows(aggregations["daily"])

    monthly_csv_path = os.path.join(output_dir, "monthly_cost_report.csv")
    with open(monthly_csv_path, "w", encoding="utf-8", newline="") as handle:
        fieldnames = [
            "month",
            "total_kwh",
            "peak_kwh",
            "off_peak_kwh",
            "energy_cost",
            "standing_charge",
            "total_bill",
            "effective_rate_per_kwh",
        ]
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(cost_summary["monthly_breakdown"])

    summary_json_path = os.path.join(output_dir, "energy_optimization_summary.json")
    report_payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "total_kwh": cost_summary["total_kwh"],
        "cost_summary": cost_summary,
        "anomaly_count": len(anomalies),
        "anomalies": anomalies,
        "recommendations": recommendations_payload,
        "forecast": forecast_payload,
    }
    with open(summary_json_path, "w", encoding="utf-8") as handle:
        json.dump(report_payload, handle, indent=2)

    return {
        "daily_csv": daily_csv_path,
        "monthly_csv": monthly_csv_path,
        "summary_json": summary_json_path,
    }
