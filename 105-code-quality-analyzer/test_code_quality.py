"""
Automated unit tests for Project 105: AI-Powered Software Code Quality Analyzer.
"""
import unittest

from analyzer import SAFETY_DISCLAIMER, analyze_source


class TestCodeQualityAnalyzer(unittest.TestCase):
    def test_detects_unused_imports_mutable_defaults_and_complexity(self):
        sample = '''
import os
import math
from json import *

def BadFunc(items=[]):
    try:
        for i in items:
            if i > 0 and i < 10:
                if i % 2 == 0:
                    if i == 4:
                        return math.sqrt(i)
    except:
        return eval("1+1")
    return 0
'''
        report = analyze_source(sample, filename="sample.py", max_complexity=4, max_function_lines=8)
        self.assertTrue(report["syntax_valid"])
        rule_ids = {f["rule_id"] for f in report["deterministic_findings"]}

        self.assertIn("IMP001", rule_ids)  # unused 'os'
        self.assertIn("IMP002", rule_ids)  # wildcard import
        self.assertIn("BUG001", rule_ids)  # mutable default
        self.assertIn("QUA001", rule_ids)  # bare except
        self.assertIn("SEC001", rule_ids)  # eval call
        self.assertIn("COMP001", rule_ids)  # complexity > 4
        self.assertIn("MAINT001", rule_ids)  # long function > 8
        self.assertIn("STY005", rule_ids)  # BadFunc not snake_case
        self.assertEqual(report["disclaimer"], SAFETY_DISCLAIMER)
        self.assertIn("does NOT guarantee code security", report["disclaimer"])
        self.assertGreaterEqual(len(report["ai_suggestions"]), 3)

    def test_never_executes_side_effect_code(self):
        dangerous = '''
"""Module that would raise or execute if imported/eval'd."""
raise RuntimeError("MUST NOT EXECUTE")
'''
        report = analyze_source(dangerous, filename="danger.py")
        self.assertTrue(report["syntax_valid"])

    def test_handles_syntax_error_gracefully(self):
        broken = "def broken(:\n    pass\n"
        report = analyze_source(broken, filename="broken.py")
        self.assertFalse(report["syntax_valid"])
        self.assertEqual(report["quality_score"], 0)
        self.assertEqual(report["deterministic_findings"][0]["rule_id"], "SYN001")


if __name__ == "__main__":
    unittest.main()
