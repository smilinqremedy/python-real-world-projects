"""
Export traffic analytics and prediction comparison reports to CSV and JSON.
"""
from __future__ import annotations

import csv
import json
import os
from datetime import datetime, timezone
from typing import Any, Dict


def export_traffic_reports(
    output_dir: str,
    eda_summary: Dict[str, Any],
    model_results: Dict[str, Any],
) -> Dict[str, str]:
    os.makedirs(output_dir, exist_ok=True)
    pred_csv = os.path.join(output_dir, "traffic_predictions.csv")
    with open(pred_csv, "w", encoding="utf-8", newline="") as handle:
        fieldnames = [
            "timestamp",
            "location",
            "actual_volume",
            "gbt_predicted",
            "ridge_predicted",
            "best_predicted",
            "abs_error",
        ]
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(model_results["predictions"])

    summary_json = os.path.join(output_dir, "traffic_report_summary.json")
    payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "location": model_results["location"],
        "split_info": model_results["split_info"],
        "best_model": model_results["best_model"],
        "metrics": model_results["metrics"],
        "peak_periods": [
            p for p in eda_summary["peak_periods"] if p["location"] == model_results["location"]
        ],
    }
    with open(summary_json, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)

    return {"predictions_csv": pred_csv, "summary_json": summary_json}
