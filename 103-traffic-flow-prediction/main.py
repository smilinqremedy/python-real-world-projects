"""
Command-Line Interface for AI-Powered Traffic Flow Prediction System.
"""
from __future__ import annotations

import argparse
import os
import sys

from data_handler import (
    TrafficDataError,
    analyze_by_time_and_location,
    generate_sample_traffic_csv,
    load_and_clean_traffic_csv,
)
from predictor import train_and_compare_models
from reporter import export_traffic_reports


def main() -> int:
    parser = argparse.ArgumentParser(description="AI-Powered Traffic Flow Prediction System")
    parser.add_argument("--csv", type=str, default="sample_traffic_data.csv", help="Path to historical traffic CSV")
    parser.add_argument("--generate-sample", action="store_true", help="Generate sample historical dataset")
    parser.add_argument("--days", type=int, default=30, help="Days of synthetic data if generating")
    parser.add_argument("--location", type=str, default=None, help="Target location to model")
    parser.add_argument("--export-dir", type=str, default="reports", help="Directory for exported reports")
    args = parser.parse_args()

    if args.generate_sample or not os.path.exists(args.csv):
        generate_sample_traffic_csv(args.csv, n_days=args.days)
        print(f"Generated sample historical traffic dataset: {args.csv}")

    try:
        records, issues = load_and_clean_traffic_csv(args.csv, strict=False)
    except TrafficDataError as exc:
        print(f"Data error: {exc}", file=sys.stderr)
        return 1

    eda = analyze_by_time_and_location(records)
    locations = [item["location"] for item in eda["location_summary"]]
    target_loc = args.location or locations[0]
    if target_loc not in locations:
        print(f"Location '{target_loc}' not found. Available: {locations}", file=sys.stderr)
        return 1

    print(f"Loaded {len(records)} clean records across {len(locations)} locations ({len(issues)} issue(s) skipped).")
    print("\n--- Location Summary ---")
    for loc in eda["location_summary"]:
        print(f"  {loc['location']}: mean={loc['mean_volume']} veh/h, max={loc['max_volume']}, p90={loc['p90_volume']}")

    print(f"\n--- Peak Congestion Periods ({target_loc}) ---")
    for peak in [p for p in eda["peak_periods"] if p["location"] == target_loc]:
        print(f"  {peak['hour']} -> avg {peak['avg_volume']} veh/h [{peak['congestion_level']}]")

    results = train_and_compare_models(records, location=target_loc)
    print(f"\n--- Chronological Model Comparison ({target_loc}) ---")
    print(f"Train ended: {results['split_info']['train_end']} | Test: {results['split_info']['test_start']}..{results['split_info']['test_end']}")
    for name, m in results["metrics"].items():
        print(f"  {name:24s} -> MAE: {m['mae']}, RMSE: {m['rmse']}, R2: {m['r2']}")
    print(f"Best model by RMSE: {results['best_model']}")

    paths = export_traffic_reports(args.export_dir, eda, results)
    print(f"\nReports exported: {paths}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
