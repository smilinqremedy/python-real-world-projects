"""
Command-Line Interface for Smart Energy Consumption Optimization System.
"""
from __future__ import annotations

import argparse
import os
import sys

from analyzer import (
    TariffConfig,
    detect_unusual_consumption,
    estimate_electricity_costs,
    generate_recommendations,
)
from data_processor import (
    ValidationError,
    aggregate_consumption,
    generate_sample_csv,
    load_and_validate_csv,
)
from forecaster import train_and_forecast
from reporter import export_reports


def main() -> int:
    parser = argparse.ArgumentParser(description="Smart Energy Consumption Optimization System")
    parser.add_argument("--csv", type=str, default="sample_meter_readings.csv", help="Path to meter readings CSV")
    parser.add_argument("--generate-sample", action="store_true", help="Generate sample meter readings CSV first")
    parser.add_argument("--days", type=int, default=120, help="Number of days for sample generation")
    parser.add_argument("--tariff", choices=["flat", "tiered", "tou"], default="tiered", help="Tariff billing mode")
    parser.add_argument("--flat-rate", type=float, default=0.18, help="Flat rate per kWh")
    parser.add_argument("--horizon", type=int, default=7, help="Forecast horizon in days")
    parser.add_argument("--export-dir", type=str, default="reports", help="Directory for exported reports")
    args = parser.parse_args()

    if args.generate_sample or not os.path.exists(args.csv):
        generate_sample_csv(args.csv, n_days=args.days)
        print(f"Generated sample electricity readings: {args.csv}")

    try:
        records, issues = load_and_validate_csv(args.csv, strict=False)
    except ValidationError as exc:
        print(f"Validation failed: {exc}", file=sys.stderr)
        return 1

    print(f"Loaded {len(records)} valid records ({len(issues)} validation issue(s) skipped).")
    aggregations = aggregate_consumption(records)
    anomalies = detect_unusual_consumption(aggregations["daily"])

    tariff = TariffConfig(mode=args.tariff, flat_rate_per_kwh=args.flat_rate)
    cost_summary = estimate_electricity_costs(aggregations["monthly"], tariff)
    rec_payload = generate_recommendations(aggregations["daily"], anomalies, cost_summary, records)

    forecast_payload = None
    if len(aggregations["daily"]) >= 21:
        forecast_payload = train_and_forecast(aggregations["daily"], horizon_days=args.horizon)

    print("\n--- Consumption & Cost Summary ---")
    print(f"Total Usage: {cost_summary['total_kwh']:.2f} kWh")
    print(f"Estimated Cost ({tariff.mode}): {tariff.currency}{cost_summary['total_estimated_cost']:.2f}")
    print(f"Detected Anomalies: {len(anomalies)}")
    for item in anomalies[:5]:
        print(f"  * {item['period']}: {item['consumption_kwh']} kWh ({item['severity']}) - {', '.join(item['reasons'])}")

    if forecast_payload:
        m = forecast_payload["metrics"]["ridge_lag_regression"]
        b = forecast_payload["metrics"]["seasonal_naive_baseline"]
        print("\n--- Chronological Forecast Evaluation ---")
        print(
            f"Train end: {forecast_payload['split_info']['train_end_date']} | "
            f"Test: {forecast_payload['split_info']['test_start_date']}..{forecast_payload['split_info']['test_end_date']}"
        )
        print(f"Ridge Lag Regression -> MAE: {m['mae']} kWh, RMSE: {m['rmse']} kWh, MAPE: {m['mape']}%, R2: {m['r2']}")
        print(f"Seasonal Baseline    -> MAE: {b['mae']} kWh, RMSE: {b['rmse']} kWh, MAPE: {b['mape']}%")
        print(f"Next {args.horizon}-Day Forecast:")
        for fc in forecast_payload["future_forecast"]:
            print(f"  {fc['date']}: {fc['predicted_kwh']} kWh")

    print("\n--- Practical Recommendations ---")
    for rec in rec_payload["recommendations"]:
        print(f"[{rec['priority']}] {rec['category']}: {rec['action']}")
    print(f"\n{rec_payload['disclaimer']}")

    exported = export_reports(
        args.export_dir,
        aggregations,
        anomalies,
        cost_summary,
        rec_payload,
        forecast_payload,
    )
    print(f"\nReports exported to: {exported}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
