"""
Local SQLite persistence and export helpers for translation history.
"""
from __future__ import annotations

import csv
import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


class TranslationHistoryStore:
    def __init__(self, db_path: str = "translation_history.db"):
        self.db_path = db_path
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS translations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    source_language TEXT NOT NULL,
                    detected_language TEXT NOT NULL,
                    target_language TEXT NOT NULL,
                    original_text TEXT NOT NULL,
                    translated_text TEXT NOT NULL,
                    backend_used TEXT NOT NULL
                )
                """
            )

    def save_record(
        self,
        source_language: str,
        detected_language: str,
        target_language: str,
        original_text: str,
        translated_text: str,
        backend_used: str,
    ) -> int:
        created_at = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO translations
                (created_at, source_language, detected_language, target_language, original_text, translated_text, backend_used)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    created_at,
                    source_language,
                    detected_language,
                    target_language,
                    original_text,
                    translated_text,
                    backend_used,
                ),
            )
            return int(cur.lastrowid)

    def list_history(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM translations ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def export_translation(self, translated_text: str, output_path: str, fmt: Optional[str] = None) -> str:
        parent = os.path.dirname(output_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        resolved_fmt = (fmt or os.path.splitext(output_path)[1].lstrip(".") or "txt").lower()
        if resolved_fmt == "json":
            with open(output_path, "w", encoding="utf-8") as handle:
                json.dump({"translated_text": translated_text}, handle, indent=2, ensure_ascii=False)
        elif resolved_fmt == "csv":
            with open(output_path, "w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["paragraph_index", "translated_paragraph"])
                for idx, para in enumerate(translated_text.split("\n\n"), start=1):
                    writer.writerow([idx, para])
        else:
            with open(output_path, "w", encoding="utf-8") as handle:
                handle.write(translated_text)
        return output_path
