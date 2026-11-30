"""
Command-Line Interface for AI-Powered Duplicate Document Detection System.
"""
from __future__ import annotations

import argparse
import sys

from detector import DuplicateDetectorService


def main() -> int:
    parser = argparse.ArgumentParser(description="AI-Powered Duplicate Document Detection System")
    parser.add_argument("--dir", type=str, help="Directory of documents to scan")
    parser.add_argument("--files", nargs="+", help="Explicit list of document files to compare")
    parser.add_argument("--threshold", type=float, default=0.75, help="Near-duplicate cosine similarity threshold (0-1)")
    parser.add_argument("--export", type=str, default=None, help="Optional export file path (.json or .csv)")
    parser.add_argument("--db", type=str, default="duplicate_analysis.db", help="SQLite results database")
    args = parser.parse_args()

    svc = DuplicateDetectorService(db_path=args.db)
    if args.dir:
        entries = svc.ingest_directory(args.dir)
    elif args.files:
        entries = svc.ingest_paths(args.files)
    else:
        parser.print_help()
        return 0

    try:
        report = svc.analyze_documents(entries, similarity_threshold=args.threshold)
    except ValueError as exc:
        print(f"Analysis error: {exc}", file=sys.stderr)
        return 1

    print(f"Run #{report['run_id']} | Scanned {report['documents_scanned']} document(s)")
    print(f"Exact Duplicates: {len(report['exact_duplicates'])} | Near-Duplicates: {len(report['near_duplicates'])}")

    for p in report["exact_duplicates"] + report["near_duplicates"]:
        print(f"  [{p['match_type']}] sim={p['similarity_score']} -> {p['file_a']} <-> {p['file_b']}")
        print(f"     Recommendation: {p['recommendation']}")

    print(f"\nClusters of related files: {len(report['related_clusters'])}")
    print(report["safety_notice"])

    if args.export:
        out = svc.export_report(report, args.export)
        print(f"Report exported to: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
