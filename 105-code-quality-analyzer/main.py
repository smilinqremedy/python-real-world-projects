"""
Command-Line Interface for AI-Powered Software Code Quality Analyzer.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from analyzer import analyze_source


def main() -> int:
    parser = argparse.ArgumentParser(description="Static Python Code Quality Analyzer (never executes code)")
    parser.add_argument("--file", type=str, required=True, help="Path to Python (.py) file to analyze")
    parser.add_argument("--max-line-length", type=int, default=100)
    parser.add_argument("--max-func-lines", type=int, default=40)
    parser.add_argument("--max-complexity", type=int, default=10)
    parser.add_argument("--export-json", type=str, default=None, help="Optional path to save JSON report")
    args = parser.parse_args()

    if not os.path.exists(args.file):
        print(f"File not found: {args.file}", file=sys.stderr)
        return 1

    with open(args.file, "r", encoding="utf-8") as handle:
        src = handle.read()

    report = analyze_source(
        src,
        filename=os.path.basename(args.file),
        max_line_length=args.max_line_length,
        max_function_lines=args.max_func_lines,
        max_complexity=args.max_complexity,
    )

    print(f"=== Code Quality Report: {report['filename']} ===")
    print(f"Quality Score: {report['quality_score']}/100 | Lines: {report['total_lines']}")
    print("\n[1] DETERMINISTIC STATIC FINDINGS:")
    if not report["deterministic_findings"]:
        print("  None.")
    for item in report["deterministic_findings"]:
        print(f"  Line {item['line']:>3} [{item['severity'].upper()}] {item['rule_id']}: {item['message']}")

    print("\n[2] FUNCTION COMPLEXITY METRICS:")
    for fm in report["function_metrics"]:
        print(
            f"  {fm['name']} (L{fm['start_line']}-L{fm['end_line']}): "
            f"{fm['line_count']} lines, complexity={fm['cyclomatic_complexity']}, nesting={fm['max_nesting_depth']}"
        )

    print("\n[3] ADVISORY IMPROVEMENT SUGGESTIONS (Non-Deterministic):")
    for sug in report["ai_suggestions"]:
        print(f"  * {sug['title']} ({sug['related_rule']})\n    Why: {sug['explanation']}\n    Fix: {sug['recommended_action']}")

    print(f"\n{report['disclaimer']}")

    if args.export_json:
        parent = os.path.dirname(args.export_json)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(args.export_json, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2)
        print(f"Report saved to: {args.export_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
