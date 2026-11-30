"""
Automated unit tests for Project 108: Intelligent Spaced-Repetition Learning System.
"""
import os
import shutil
import tempfile
import unittest
from datetime import date

from scheduler import schedule_simple_interval, schedule_sm2
from storage import SpacedRepetitionService


class TestSpacedRepetitionSystem(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmp_dir, "sr_test.db")
        self.svc = SpacedRepetitionService(db_path=self.db_path)

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_simple_and_sm2_interval_progression(self):
        d0 = date(2026, 4, 1)
        s1 = schedule_simple_interval(0, quality=4, review_date=d0)
        self.assertEqual(s1.interval_days, 1)
        s2 = schedule_simple_interval(s1.repetitions, quality=4, review_date=d0)
        self.assertEqual(s2.interval_days, 3)

        # SM-2 progression: 1d -> 6d -> round(6 * EF)
        m1 = schedule_sm2(0, 0, 2.5, quality=5, review_date=d0)
        self.assertEqual(m1.interval_days, 1)
        self.assertGreater(m1.ease_factor, 2.5)
        m2 = schedule_sm2(m1.repetitions, m1.interval_days, m1.ease_factor, quality=5, review_date=d0)
        self.assertEqual(m2.interval_days, 6)
        m3 = schedule_sm2(m2.repetitions, m2.interval_days, m2.ease_factor, quality=5, review_date=d0)
        self.assertGreater(m3.interval_days, 10)

        # Incorrect recall resets repetitions & interval to 1 and lowers ease factor
        fail = schedule_sm2(m3.repetitions, m3.interval_days, m3.ease_factor, quality=1, review_date=d0)
        self.assertEqual(fail.repetitions, 0)
        self.assertEqual(fail.interval_days, 1)
        self.assertLess(fail.ease_factor, m3.ease_factor)

    def test_sqlite_workflow_and_grounded_statistics(self):
        # Before any reviews, accuracy must be None (not fabricated)
        tid = self.svc.create_topic("Python Data Structures", "Lists, dicts, trees")
        cid = self.svc.add_flashcard(tid, "What is average dict lookup time?", "O(1)", initial_due_date=date(2026, 4, 1))
        init_stats = self.svc.get_learning_statistics(as_of=date(2026, 4, 1))
        self.assertEqual(init_stats["total_recorded_reviews"], 0)
        self.assertIsNone(init_stats["recorded_accuracy_pct"])

        due = self.svc.get_due_cards(as_of=date(2026, 4, 1))
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["id"], cid)

        # Review 1 (correct) -> due in 1 day (2026-04-02)
        res1 = self.svc.record_review(cid, quality=4, algorithm="sm2", review_date=date(2026, 4, 1))
        self.assertEqual(res1["next_review_date"], "2026-04-02")
        self.assertEqual(len(self.svc.get_due_cards(as_of=date(2026, 4, 1))), 0)
        self.assertEqual(len(self.svc.get_upcoming_schedule(within_days=3, as_of=date(2026, 4, 1))), 1)

        # Review 2 (missed) -> recorded accuracy 50%
        self.svc.record_review(cid, quality=2, algorithm="sm2", review_date=date(2026, 4, 2))
        stats = self.svc.get_learning_statistics(as_of=date(2026, 4, 2))
        self.assertEqual(stats["total_recorded_reviews"], 2)
        self.assertEqual(stats["recorded_accuracy_pct"], 50.0)


if __name__ == "__main__":
    unittest.main()
