"""
Command-Line Interface for AI-Powered Website Accessibility Auditor.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from auditor import TargetValidationError, audit_html, fetch_public_html, load_local_html


def main() -> int:
    parser = argparse.ArgumentParser(description="AI-Powered Website Accessibility Auditor")
    parser.add_argument("--file", type=str, help="Path to local HTML file")
    parser.add_argument("--url", type=str, help="Authorized public HTTP/HTTPS URL")
    parser.add_argument("--allow-domain", action="append", help="Optional authorized domain allowlist entry")
    parser.add_argument("--export-json", type=str, default=None, help="Save JSON audit report")
    args = parser.parse_args()

    if not args.file and not args.url:
        parser.print_help()
        return 0

    try:
        if args.file:
            html = load_local_html(args.file)
            report = audit_html(html, source_label=args.file)
        else:
            allow = set(args.allow_domain) if args.allow_domain else None
            html = fetch_public_html(args.url, allowed_domains=allow)
            report = audit_html(html, source_label=args.url)
    except TargetValidationError as exc:
        print(f"Blocked / Invalid target: {exc}", file=sys.stderr)
        return 1

    print(f"=== Accessibility Audit: {report['source']} ===")
    print(f"Automated Score: {report['automated_score']}/100 | Issues: {report['summary']['total_issues']}")
    for issue in report["issues"]:
        print(f"  Line {issue['line']:>3} [{issue['severity'].upper()}] {issue['rule_id']} ({issue['wcag_ref']}): {issue['message']}")
        print(f"     Why: {issue['why_it_matters']}")
        print(f"     Fix: {issue['suggested_fix']}")
    print(f"\n{report['disclaimer']}")

    if args.export_json:
        parent = os.path.dirname(args.export_json)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(args.export_json, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2)
        print(f"Report exported to: {args.export_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
