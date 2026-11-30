"""
Command-Line Interface for Intelligent Spaced-Repetition Learning System.
"""
from __future__ import annotations

import argparse
import sys

from storage import SpacedRepetitionService


def main() -> int:
    parser = argparse.ArgumentParser(description="Intelligent Spaced-Repetition Learning System")
    parser.add_argument("--db", type=str, default="spaced_repetition.db", help="SQLite database path")
    parser.add_argument("--add-topic", type=str, help="Create a new learning topic")
    parser.add_argument("--add-card", nargs=3, metavar=("TOPIC_ID", "QUESTION", "ANSWER"), help="Add flashcard")
    parser.add_argument("--review", nargs=2, metavar=("CARD_ID", "QUALITY_0_TO_5"), help="Submit review rating (0-5)")
    parser.add_argument("--algorithm", choices=["sm2", "simple"], default="sm2", help="Scheduling algorithm")
    parser.add_argument("--due", action="store_true", help="List due flashcards")
    parser.add_argument("--stats", action="store_true", help="Show recorded learning statistics")
    args = parser.parse_args()

    svc = SpacedRepetitionService(db_path=args.db)

    if args.add_topic:
        tid = svc.create_topic(args.add_topic)
        print(f"Created topic '{args.add_topic}' with ID {tid}")
        return 0

    if args.add_card:
        tid_str, q, a = args.add_card
        cid = svc.add_flashcard(int(tid_str), q, a)
        print(f"Created flashcard ID {cid} under topic {tid_str}")
        return 0

    if args.review:
        cid_str, q_str = args.review
        res = svc.record_review(int(cid_str), int(q_str), algorithm=args.algorithm)
        print(f"Reviewed card {res['card_id']} [{res['algorithm']}]: next due {res['next_review_date']} (interval={res['interval_days']}d, ease={res['ease_factor']})")
        return 0

    if args.due:
        cards = svc.get_due_cards()
        print(f"Due flashcards ({len(cards)}):")
        for c in cards:
            print(f"  [{c['id']}] ({c['topic_name']}) {c['question']} | due={c['next_review_date']}, ease={c['ease_factor']}")
        return 0

    if args.stats:
        st = svc.get_learning_statistics()
        print(st)
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
