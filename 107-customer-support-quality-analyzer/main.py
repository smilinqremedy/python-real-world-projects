"""
Command-Line Interface for AI-Powered Customer Support Quality Analyzer.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from analyzer import (
    TranscriptValidationError,
    analyze_batch,
    generate_sample_transcripts,
    load_transcripts,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="AI-Powered Customer Support Quality Analyzer")
    parser.add_argument("--input", type=str, default="sample_transcripts.json", help="Path to JSON or CSV transcripts")
    parser.add_argument("--generate-sample", action="store_true", help="Generate sample anonymized transcripts")
    parser.add_argument("--export-json", type=str, default=None, help="Optional output path for JSON report")
    args = parser.parse_args()

    if args.generate_sample or not os.path.exists(args.input):
        generate_sample_transcripts(args.input)
        print(f"Generated anonymized sample transcripts: {args.input}")

    try:
        conversations = load_transcripts(args.input)
    except TranscriptValidationError as exc:
        print(f"Transcript validation error: {exc}", file=sys.stderr)
        return 1

    report = analyze_batch(conversations)
    print(f"Analyzed {report['total_conversations']} conversations | Avg Quality Index: {report['avg_quality_index']}/100")
    print(f"Topic Distribution: {report['topic_distribution']}")

    print("\n--- Team Trends ---")
    for t in report["team_trends"]:
        resp_str = f"{t['avg_response_minutes']}m" if t["avg_response_minutes"] is not None else "N/A"
        print(
            f"  {t['team']}: quality={t['avg_quality_index']}, resolution={t['avg_resolution_rate_pct']}%, "
            f"avg_delay={resp_str}, unresolved_qs={t['unresolved_question_total']}"
        )

    print("\n--- Conversation Details ---")
    for c in report["conversation_reports"]:
        print(
            f"  [{c['conversation_id']}] Topic={c['topic']} | Quality={c['overall_quality_index']} | "
            f"Questions={c['questions_resolved']}/{c['questions_detected']} resolved"
        )
        for uq in c["unresolved_questions"]:
            print(f"     ! Unresolved: \"{uq['question_text']}\" -> {uq['resolution_note']}")

    print(f"\n{report['governance_note']}")

    if args.export_json:
        parent = os.path.dirname(args.export_json)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(args.export_json, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2)
        print(f"Exported report to: {args.export_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
