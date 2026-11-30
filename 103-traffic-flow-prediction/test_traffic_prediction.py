"""
Automated unit tests for Project 103: AI-Powered Traffic Flow Prediction System.
"""
import csv
import os
import shutil
import tempfile
import unittest

from data_handler import (
    TrafficDataError,
    analyze_by_time_and_location,
    generate_sample_traffic_csv,
    load_and_clean_traffic_csv,
)
from predictor import train_and_compare_models
from reporter import export_traffic_reports


class TestTrafficFlowPrediction(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp()
        self.csv_path = os.path.join(self.tmp_dir, "traffic.csv")
        generate_sample_traffic_csv(self.csv_path, n_days=14, seed=11)

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_load_clean_and_eda(self):
        records, issues = load_and_clean_traffic_csv(self.csv_path, strict=True)
        self.assertEqual(len(records), 14 * 24 * 3)
        self.assertEqual(len(issues), 0)

        eda = analyze_by_time_and_location(records)
        self.assertEqual(len(eda["location_summary"]), 3)
        self.assertEqual(len(eda["hourly_profile"]), 24)
        self.assertEqual(len(eda["peak_periods"]), 9)

    def test_validation_rejects_bad_rows(self):
        bad_csv = os.path.join(self.tmp_dir, "bad_traffic.csv")
        with open(bad_csv, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["timestamp", "location", "vehicle_count", "avg_speed_kmh"])
            w.writerow(["2026-03-01 08:00:00", "Downtown_A", "450", "32.5"])
            w.writerow(["2026-03-01 09:00:00", "Downtown_A", "-12", "30.0"])  # invalid negative
            w.writerow(["bad-ts", "Downtown_A", "300", "40.0"])  # invalid ts

        records, issues = load_and_clean_traffic_csv(bad_csv, strict=False)
        self.assertEqual(len(records), 1)
        self.assertEqual(len(issues), 2)

        with self.assertRaises(TrafficDataError):
            load_and_clean_traffic_csv(bad_csv, strict=True)

    def test_chronological_model_comparison_and_export(self):
        records, _ = load_and_clean_traffic_csv(self.csv_path)
        eda = analyze_by_time_and_location(records)
        res = train_and_compare_models(records, location="Downtown_A", test_ratio=0.2)

        self.assertLess(res["split_info"]["train_end"], res["split_info"]["test_start"])
        self.assertIn("GradientBoostedTrees", res["metrics"])
        self.assertIn("RidgeRegression", res["metrics"])
        self.assertGreater(res["metrics"]["GradientBoostedTrees"]["r2"], 0.5)
        self.assertGreater(res["metrics"]["RidgeRegression"]["r2"], 0.3)

        paths = export_traffic_reports(os.path.join(self.tmp_dir, "reports"), eda, res)
        self.assertTrue(os.path.exists(paths["predictions_csv"]))
        self.assertTrue(os.path.exists(paths["summary_json"]))


if __name__ == "__main__":
    unittest.main()
