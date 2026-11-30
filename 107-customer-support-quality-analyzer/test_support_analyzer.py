"""
Automated unit tests for Project 107: AI-Powered Customer Support Quality Analyzer.
"""
import json
import os
import shutil
import tempfile
import unittest

from analyzer import (
    ETHICAL_GOVERNANCE_NOTE,
    TranscriptValidationError,
    analyze_batch,
    generate_sample_transcripts,
    load_transcripts,
)


class TestSupportQualityAnalyzer(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp()
        self.sample_path = os.path.join(self.tmp_dir, "transcripts.json")
        generate_sample_transcripts(self.sample_path)

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_validates_and_analyzes_conversations(self):
        convs = load_transcripts(self.sample_path)
        self.assertEqual(len(convs), 4)

        report = analyze_batch(convs)
        self.assertEqual(report["total_conversations"], 4)
        self.assertEqual(report["governance_note"], ETHICAL_GOVERNANCE_NOTE)
        self.assertIn("Billing & Refunds", report["topic_distribution"])
        self.assertIn("Technical Support", report["topic_distribution"])

        # ANON-1002 has an unresolved technical API question & >15m delay
        by_id = {c["conversation_id"]: c for c in report["conversation_reports"]}
        self.assertGreaterEqual(len(by_id["ANON-1002"]["unresolved_questions"]), 1)
        self.assertEqual(by_id["ANON-1001"]["questions_resolved"], by_id["ANON-1001"]["questions_detected"])
        self.assertEqual(by_id["ANON-1001"]["timing"]["first_response_minutes"], 3.0)
        self.assertFalse(by_id["ANON-1004"]["timing"]["timestamps_available"])

    def test_rejects_malformed_transcripts(self):
        bad_path = os.path.join(self.tmp_dir, "bad.json")
        with open(bad_path, "w", encoding="utf-8") as f:
            json.dump([{"conversation_id": "X1", "messages": [{"speaker": "bot", "text": "hi"}]}], f)
        with self.assertRaises(TranscriptValidationError):
            load_transcripts(bad_path)


if __name__ == "__main__":
    unittest.main()
