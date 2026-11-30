"""
SQLite data store and service layer for Intelligent Spaced-Repetition Learning System.
Strictly grounds all progress statistics in recorded review logs.
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from scheduler import schedule_simple_interval, schedule_sm2


class SpacedRepetitionService:
    """Manages topics, flashcards, review scheduling, and recorded learning analytics."""

    def __init__(self, db_path: str = "spaced_repetition.db"):
        self.db_path = db_path
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS topics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    description TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS flashcards (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    topic_id INTEGER NOT NULL,
                    question TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    repetitions INTEGER NOT NULL DEFAULT 0,
                    interval_days INTEGER NOT NULL DEFAULT 0,
                    ease_factor REAL NOT NULL DEFAULT 2.5,
                    next_review_date TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (topic_id) REFERENCES topics(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS review_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    card_id INTEGER NOT NULL,
                    reviewed_at TEXT NOT NULL,
                    quality INTEGER NOT NULL CHECK (quality BETWEEN 0 AND 5),
                    is_correct INTEGER NOT NULL CHECK (is_correct IN (0, 1)),
                    algorithm TEXT NOT NULL,
                    previous_interval INTEGER NOT NULL,
                    new_interval INTEGER NOT NULL,
                    new_ease_factor REAL NOT NULL,
                    FOREIGN KEY (card_id) REFERENCES flashcards(id) ON DELETE CASCADE
                );
                """
            )

    def create_topic(self, name: str, description: str = "") -> int:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Topic name cannot be empty.")
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO topics (name, description, created_at) VALUES (?, ?, ?)",
                (clean_name, description.strip(), now),
            )
            return int(cur.lastrowid)

    def list_topics(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT t.*, COUNT(f.id) AS card_count
                FROM topics t
                LEFT JOIN flashcards f ON f.topic_id = t.id
                GROUP BY t.id
                ORDER BY t.name ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def add_flashcard(
        self,
        topic_id: int,
        question: str,
        answer: str,
        initial_due_date: Optional[date] = None,
    ) -> int:
        q = question.strip()
        a = answer.strip()
        if not q or not a:
            raise ValueError("Flashcard question and answer cannot be empty.")
        due = (initial_due_date or date.today()).isoformat()
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            topic = conn.execute("SELECT id FROM topics WHERE id = ?", (topic_id,)).fetchone()
            if not topic:
                raise ValueError(f"Topic ID {topic_id} does not exist.")
            cur = conn.execute(
                """
                INSERT INTO flashcards (topic_id, question, answer, next_review_date, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (topic_id, q, a, due, now),
            )
            return int(cur.lastrowid)

    def get_due_cards(
        self,
        as_of: Optional[date] = None,
        topic_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        ref_date = (as_of or date.today()).isoformat()
        query = """
            SELECT f.*, t.name AS topic_name
            FROM flashcards f
            JOIN topics t ON t.id = f.topic_id
            WHERE f.next_review_date <= ?
        """
        params: List[Any] = [ref_date]
        if topic_id is not None:
            query += " AND f.topic_id = ?"
            params.append(topic_id)
        query += " ORDER BY f.next_review_date ASC, f.ease_factor ASC"
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(query, params).fetchall()]

    def get_upcoming_schedule(
        self,
        within_days: int = 7,
        as_of: Optional[date] = None,
    ) -> List[Dict[str, Any]]:
        start = as_of or date.today()
        end = start + timedelta(days=within_days)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT f.id, f.question, f.next_review_date, f.interval_days, f.ease_factor, t.name AS topic_name
                FROM flashcards f
                JOIN topics t ON t.id = f.topic_id
                WHERE f.next_review_date <= ?
                ORDER BY f.next_review_date ASC, t.name ASC
                """,
                (end.isoformat(),),
            ).fetchall()
            return [dict(r) for r in rows]

    def record_review(
        self,
        card_id: int,
        quality: int,
        algorithm: str = "sm2",
        review_date: Optional[date] = None,
    ) -> Dict[str, Any]:
        """Record a learner's recall rating (0-5), update difficulty/interval, and persist review log."""
        algo = algorithm.strip().lower()
        if algo not in {"sm2", "simple"}:
            raise ValueError("Algorithm must be 'sm2' or 'simple'.")

        with self._connect() as conn:
            card = conn.execute("SELECT * FROM flashcards WHERE id = ?", (card_id,)).fetchone()
            if not card:
                raise ValueError(f"Flashcard ID {card_id} not found.")

            if algo == "simple":
                upd = schedule_simple_interval(card["repetitions"], quality, review_date=review_date)
            else:
                upd = schedule_sm2(
                    card["repetitions"],
                    card["interval_days"],
                    card["ease_factor"],
                    quality,
                    review_date=review_date,
                )

            is_correct = 1 if quality >= 3 else 0
            now = datetime.now(timezone.utc).isoformat()
            conn.execute(
                """
                UPDATE flashcards
                SET repetitions = ?, interval_days = ?, ease_factor = ?, next_review_date = ?
                WHERE id = ?
                """,
                (upd.repetitions, upd.interval_days, upd.ease_factor, upd.next_review_date, card_id),
            )
            conn.execute(
                """
                INSERT INTO review_logs
                (card_id, reviewed_at, quality, is_correct, algorithm, previous_interval, new_interval, new_ease_factor)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    card_id,
                    now,
                    quality,
                    is_correct,
                    upd.algorithm,
                    card["interval_days"],
                    upd.interval_days,
                    upd.ease_factor,
                ),
            )

            return {
                "card_id": card_id,
                "quality": quality,
                "is_correct": bool(is_correct),
                "algorithm": upd.algorithm,
                "repetitions": upd.repetitions,
                "interval_days": upd.interval_days,
                "ease_factor": upd.ease_factor,
                "next_review_date": upd.next_review_date,
            }

    def get_learning_statistics(self, as_of: Optional[date] = None) -> Dict[str, Any]:
        """
        Compute learning statistics strictly from recorded flashcards and review_logs.
        Avoids unsupported retention claims when no reviews have been recorded.
        """
        ref_date = (as_of or date.today()).isoformat()
        with self._connect() as conn:
            total_topics = conn.execute("SELECT COUNT(*) FROM topics").fetchone()[0]
            total_cards = conn.execute("SELECT COUNT(*) FROM flashcards").fetchone()[0]
            due_now = conn.execute(
                "SELECT COUNT(*) FROM flashcards WHERE next_review_date <= ?", (ref_date,)
            ).fetchone()[0]
            review_stats = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_reviews,
                    SUM(is_correct) AS correct_reviews,
                    AVG(quality) AS avg_quality
                FROM review_logs
                """
            ).fetchone()
            topic_rows = conn.execute(
                """
                SELECT
                    t.name AS topic,
                    COUNT(DISTINCT f.id) AS total_cards,
                    COUNT(r.id) AS recorded_reviews,
                    SUM(CASE WHEN r.is_correct = 1 THEN 1 ELSE 0 END) AS correct_reviews
                FROM topics t
                LEFT JOIN flashcards f ON f.topic_id = t.id
                LEFT JOIN review_logs r ON r.card_id = f.id
                GROUP BY t.id
                ORDER BY t.name ASC
                """
            ).fetchall()

        total_reviews = int(review_stats["total_reviews"] or 0)
        correct_reviews = int(review_stats["correct_reviews"] or 0)
        avg_quality = round(float(review_stats["avg_quality"]), 2) if total_reviews > 0 else None
        accuracy_pct = round((correct_reviews / total_reviews) * 100.0, 1) if total_reviews > 0 else None

        topic_breakdown = []
        for tr in topic_rows:
            rec_rev = int(tr["recorded_reviews"] or 0)
            corr = int(tr["correct_reviews"] or 0)
            topic_breakdown.append(
                {
                    "topic": tr["topic"],
                    "total_cards": tr["total_cards"],
                    "recorded_reviews": rec_rev,
                    "recorded_accuracy_pct": round((corr / rec_rev) * 100.0, 1) if rec_rev > 0 else None,
                }
            )

        return {
            "total_topics": total_topics,
            "total_cards": total_cards,
            "due_now": due_now,
            "total_recorded_reviews": total_reviews,
            "recorded_correct_reviews": correct_reviews,
            "recorded_accuracy_pct": accuracy_pct,
            "avg_recorded_quality": avg_quality,
            "data_status": (
                "Measured from recorded review logs."
                if total_reviews > 0
                else "No review sessions recorded yet; accuracy cannot be reported."
            ),
            "topic_breakdown": topic_breakdown,
        }
