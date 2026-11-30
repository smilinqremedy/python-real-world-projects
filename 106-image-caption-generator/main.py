"""
Command-Line Interface for AI-Powered Image Caption Generator.
"""
from __future__ import annotations

import argparse
import sys

from captioner import ImageCaptionService, ImageValidationError


def main() -> int:
    parser = argparse.ArgumentParser(description="AI-Powered Image Caption Generator")
    parser.add_argument("--image", type=str, help="Path to JPEG or PNG image")
    parser.add_argument("--edit", type=str, default=None, help="Optional human-edited caption override")
    parser.add_argument("--export", type=str, default=None, help="Optional export file path (.json/.csv/.txt)")
    parser.add_argument("--history", action="store_true", help="List saved caption history")
    args = parser.parse_args()

    service = ImageCaptionService()
    if args.history:
        for item in service.list_history():
            print(f"[{item['id']}] {item['filename']}: {item['edited_caption']}")
        return 0

    if not args.image:
        parser.print_help()
        return 0

    try:
        res = service.generate_caption(args.image)
    except ImageValidationError as exc:
        print(f"Image validation error: {exc}", file=sys.stderr)
        return 1

    rec_id = service.save_caption(res, edited_caption=args.edit)
    print(f"Image: {res.image_path} ({res.image_format}, {res.width}x{res.height})")
    print(f"Model: {res.model_name}")
    print(f"Info:  {res.confidence_note}")
    print(f"Generated Caption: {res.generated_caption}")
    if args.edit:
        print(f"Saved Edited Caption: {args.edit}")
    print(f"Saved Record ID: {rec_id}")
    print(f"\n{res.disclaimer}")

    if args.export:
        out = service.export_history(args.export)
        print(f"Exported history to: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
