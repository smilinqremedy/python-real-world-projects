"""
Automated unit tests for Project 102: Smart Energy Consumption Optimization System.
"""
import csv
import os
import shutil
import tempfile
import unittest
from datetime import date

from analyzer import (
    SAVINGS_DISCLAIMER,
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


class TestSmartEnergyOptimization(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp()
        self.csv_path = os.path.join(self.tmp_dir, "readings.csv")
        generate_sample_csv(self.csv_path, n_days=90, start_date=date(2026, 1, 1), seed=7)

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_csv_import_and_aggregations(self):
        records, issues = load_and_validate_csv(self.csv_path, strict=True)
        self.assertEqual(len(records), 90)
        self.assertEqual(len(issues), 0)

        aggs = aggregate_consumption(records)
        self.assertEqual(len(aggs["daily"]), 90)
        self.assertGreaterEqual(len(aggs["weekly"]), 12)
        self.assertEqual(len(aggs["monthly"]), 3)

    def test_validation_rejects_decreasing_meter_and_negative_values(self):
        bad_csv = os.path.join(self.tmp_dir, "bad.csv")
        with open(bad_csv, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["date", "meter_reading_kwh", "consumption_kwh"])
            w.writerow(["2026-01-01", "100", "10"])
            w.writerow(["2026-01-02", "90", "12"])  # meter decreased
            w.writerow(["2026-01-03", "115", "-5"])  # negative consumption
            w.writerow(["invalid-date", "120", "5"])  # bad date
            w.writerow(["2026-01-04", "130", "15"])  # valid

        records, issues = load_and_validate_csv(bad_csv, strict=False)
        self.assertEqual(len(records), 2)
        self.assertEqual(len(issues), 3)

        with self.assertRaises(ValidationError):
            load_and_validate_csv(bad_csv, strict=True)

    def test_anomaly_detection_flags_injected_spikes(self):
        records, _ = load_and_validate_csv(self.csv_path)
        daily = aggregate_consumption(records)["daily"]
        anomalies = detect_unusual_consumption(daily, z_threshold=1.8)
        self.assertGreaterEqual(len(anomalies), 1)
        for a in anomalies:
            self.assertGreater(a["consumption_kwh"], a["rolling_baseline_kwh"])

    def test_tariff_cost_modes_and_recommendations_disclaimer(self):
        records, _ = load_and_validate_csv(self.csv_path)
        aggs = aggregate_consumption(records)

        for mode in ("flat", "tiered", "tou"):
            cost = estimate_electricity_costs(aggs["monthly"], TariffConfig(mode=mode))
            self.assertGreater(cost["total_estimated_cost"], 0.0)
            self.assertEqual(len(cost["monthly_breakdown"]), 3)

        anomalies = detect_unusual_consumption(aggs["daily"])
        cost = estimate_electricity_costs(aggs["monthly"], TariffConfig(mode="tiered"))
        recs = generate_recommendations(aggs["daily"], anomalies, cost, records)
        self.assertEqual(recs["disclaimer"], SAVINGS_DISCLAIMER)
        self.assertIn("NOT guaranteed", recs["disclaimer"])
        self.assertGreaterEqual(len(recs["recommendations"]), 2)

    def test_chronological_forecasting_no_leakage(self):
        records, _ = load_and_validate_csv(self.csv_path)
        daily = aggregate_consumption(records)["daily"]
        fc = train_and_forecast(daily, test_ratio=0.2, horizon_days=7)

        split = fc["split_info"]
        self.assertLess(split["train_end_date"], split["test_start_date"])
        self.assertEqual(len(fc["future_forecast"]), 7)
        self.assertGreaterEqual(fc["metrics"]["ridge_lag_regression"]["mae"], 0.0)

    def test_report_export(self):
        records, _ = load_and_validate_csv(self.csv_path)
        aggs = aggregate_consumption(records)
        anomalies = detect_unusual_consumption(aggs["daily"])
        cost = estimate_electricity_costs(aggs["monthly"], TariffConfig())
        recs = generate_recommendations(aggs["daily"], anomalies, cost, records)
        fc = train_and_forecast(aggs["daily"], horizon_days=5)

        out_dir = os.path.join(self.tmp_dir, "out_reports")
        paths = export_reports(out_dir, aggs, anomalies, cost, recs, fc)
        for p in paths.values():
            self.assertTrue(os.path.exists(p))


if __name__ == "__main__":
    unittest.main()
