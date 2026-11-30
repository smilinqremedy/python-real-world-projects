"""
Command-Line Interface for AI-Powered Multilingual Text Translation Assistant.
"""
from __future__ import annotations

import argparse
import sys

from storage import TranslationHistoryStore
from translator import SUPPORTED_LANGUAGES, TranslationEngine, TranslationError


def main() -> int:
    parser = argparse.ArgumentParser(description="AI-Powered Multilingual Text Translation Assistant")
    parser.add_argument("--text", type=str, help="Text to translate")
    parser.add_argument("--source", type=str, default="auto", help="Source language code or 'auto'")
    parser.add_argument("--target", type=str, default="es", help="Target language code")
    parser.add_argument("--export", type=str, default=None, help="Optional export file path (.txt/.json/.csv)")
    parser.add_argument("--history", action="store_true", help="Show recent local translation history")
    parser.add_argument("--list-languages", action="store_true", help="List supported language codes")
    args = parser.parse_args()

    store = TranslationHistoryStore()
    if args.list_languages:
        for code, name in SUPPORTED_LANGUAGES.items():
            print(f"{code}: {name}")
        return 0

    if args.history:
        for item in store.list_history(limit=10):
            print(f"[{item['id']}] {item['detected_language']} -> {item['target_language']}: {item['translated_text'][:70]}")
        return 0

    if not args.text:
        parser.print_help()
        return 0

    engine = TranslationEngine()
    try:
        res = engine.translate(args.text, source_lang=args.source, target_lang=args.target)
    except TranslationError as exc:
        print(f"Input error: {exc}", file=sys.stderr)
        return 1

    store.save_record(
        res.source_language,
        res.detected_language,
        res.target_language,
        res.original_text,
        res.translated_text,
        res.backend_used,
    )

    print(f"Detected: {res.detected_language} (confidence {res.detection_confidence:.2f}) -> Target: {res.target_language}")
    print(f"Paragraphs preserved: {res.paragraph_count} | Backend: {res.backend_used}\n")
    print(res.translated_text)
    print(f"\nDisclaimer: {res.disclaimer}")

    if args.export:
        out = store.export_translation(res.translated_text, args.export)
        print(f"Exported to: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
