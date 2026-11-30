"""
Exact and Near-Duplicate Document Detection Engine.
- Exact duplicates via SHA-256 cryptographic file hashing.
- Near-duplicates via text extraction, normalization, TF-IDF cosine similarity,
  and union-find clustering.
- Never deletes files automatically; produces reviewable recommendations only.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

SUPPORTED_EXTENSIONS = {".txt", ".md", ".csv", ".json", ".html", ".htm", ".pdf"}

_STOPWORDS = {
    "the", "a", "an", "and", "or", "in", "on", "at", "to", "for", "of", "with",
    "by", "from", "is", "are", "was", "were", "be", "been", "this", "that", "it",
}


@dataclass
class DocumentEntry:
    file_path: str
    filename: str
    extension: str
    size_bytes: int
    sha256_hash: str
    raw_text: str
    normalized_tokens: List[str]


def compute_sha256(file_path: str) -> str:
    """Calculate SHA-256 cryptographic hash of a file in chunks."""
    digest = hashlib.sha256()
    with open(file_path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def extract_text_from_file(file_path: str) -> str:
    """Extract text from TXT, MD, CSV, JSON, HTML, or PDF files."""
    ext = os.path.splitext(file_path)[1].lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Unsupported file extension '{ext}'. Supported: {sorted(SUPPORTED_EXTENSIONS)}")

    if ext == ".pdf":
        try:
            import fitz  # type: ignore

            with fitz.open(file_path) as doc:
                return "\n".join(page.get_text("text") for page in doc)
        except ImportError:
            # Lightweight fallback extracting readable text literals from simple PDFs
            with open(file_path, "rb") as handle:
                raw_bytes = handle.read()
            decoded = raw_bytes.decode("latin-1", errors="ignore")
            literals = re.findall(r"\(([^()]{2,})\)", decoded)
            return " ".join(literals) if literals else re.sub(r"[^\x20-\x7E\n]+", " ", decoded)

    with open(file_path, "r", encoding="utf-8", errors="replace") as handle:
        content = handle.read()

    if ext in {".html", ".htm"}:
        content = re.sub(r"<script[^>]*>.*?</script>", " ", content, flags=re.DOTALL | re.IGNORECASE)
        content = re.sub(r"<style[^>]*>.*?</style>", " ", content, flags=re.DOTALL | re.IGNORECASE)
        content = re.sub(r"<[^>]+>", " ", content)
    return content


def normalize_text(text: str) -> List[str]:
    """Normalize text by lowercasing, stripping punctuation, and filtering stopwords."""
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    return [t for t in tokens if len(t) > 1 and t not in _STOPWORDS]


def compute_tfidf_vectors(docs_tokens: List[List[str]]) -> List[Dict[str, float]]:
    """Build L2-normalized TF-IDF sparse vectors for a corpus of token lists."""
    n_docs = len(docs_tokens)
    df: Dict[str, int] = {}
    for tokens in docs_tokens:
        for term in set(tokens):
            df[term] = df.get(term, 0) + 1

    vectors: List[Dict[str, float]] = []
    for tokens in docs_tokens:
        if not tokens:
            vectors.append({})
            continue
        tf: Dict[str, int] = {}
        for tok in tokens:
            tf[tok] = tf.get(tok, 0) + 1
        total_len = len(tokens)

        vec: Dict[str, float] = {}
        sq_norm = 0.0
        for term, count in tf.items():
            idf = math.log((1.0 + n_docs) / (1.0 + df[term])) + 1.0
            weight = (count / total_len) * idf
            vec[term] = weight
            sq_norm += weight * weight

        norm = math.sqrt(sq_norm) or 1.0
        vectors.append({term: w / norm for term, w in vec.items()})
    return vectors


def cosine_similarity(vec_a: Dict[str, float], vec_b: Dict[str, float]) -> float:
    """Compute cosine similarity between two L2-normalized sparse vectors."""
    if not vec_a or not vec_b:
        return 0.0
    if len(vec_a) > len(vec_b):
        vec_a, vec_b = vec_b, vec_a
    return min(1.0, max(0.0, sum(w * vec_b.get(t, 0.0) for t, w in vec_a.items())))


class DuplicateDetectorService:
    """Indexes documents, detects exact & near duplicates, clusters groups, and logs to SQLite."""

    def __init__(self, db_path: str = "duplicate_analysis.db"):
        self.db_path = db_path
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS analysis_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    document_count INTEGER NOT NULL,
                    exact_pair_count INTEGER NOT NULL,
                    near_pair_count INTEGER NOT NULL,
                    similarity_threshold REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS document_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id INTEGER NOT NULL,
                    file_path TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    sha256_hash TEXT NOT NULL,
                    group_id INTEGER NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES analysis_runs(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS similarity_pairs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id INTEGER NOT NULL,
                    file_a TEXT NOT NULL,
                    file_b TEXT NOT NULL,
                    match_type TEXT NOT NULL,
                    similarity_score REAL NOT NULL,
                    recommendation TEXT NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES analysis_runs(id) ON DELETE CASCADE
                );
                """
            )

    def ingest_paths(self, file_paths: List[str]) -> List[DocumentEntry]:
        entries: List[DocumentEntry] = []
        for path in sorted(set(file_paths)):
            if not os.path.isfile(path):
                continue
            ext = os.path.splitext(path)[1].lower()
            if ext not in SUPPORTED_EXTENSIONS:
                continue
            raw_text = extract_text_from_file(path)
            entries.append(
                DocumentEntry(
                    file_path=os.path.abspath(path),
                    filename=os.path.basename(path),
                    extension=ext,
                    size_bytes=os.path.getsize(path),
                    sha256_hash=compute_sha256(path),
                    raw_text=raw_text,
                    normalized_tokens=normalize_text(raw_text),
                )
            )
        return entries

    def ingest_directory(self, directory: str, recursive: bool = True) -> List[DocumentEntry]:
        found: List[str] = []
        if recursive:
            for root, _, files in os.walk(directory):
                for name in files:
                    if os.path.splitext(name)[1].lower() in SUPPORTED_EXTENSIONS:
                        found.append(os.path.join(root, name))
        else:
            for name in os.listdir(directory):
                full = os.path.join(directory, name)
                if os.path.isfile(full) and os.path.splitext(name)[1].lower() in SUPPORTED_EXTENSIONS:
                    found.append(full)
        return self.ingest_paths(found)

    def analyze_documents(
        self,
        entries: List[DocumentEntry],
        similarity_threshold: float = 0.75,
    ) -> Dict[str, Any]:
        """
        Detect exact duplicates (SHA-256) and near-duplicates (TF-IDF cosine >= threshold),
        cluster related files, persist results to SQLite, and emit safe recommendations.
        """
        if len(entries) < 2:
            raise ValueError("At least 2 supported documents are required for duplicate detection.")

        vectors = compute_tfidf_vectors([e.normalized_tokens for e in entries])

        # Union-Find for grouping related documents
        parent = list(range(len(entries)))

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a: int, b: int) -> None:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        exact_pairs: List[Dict[str, Any]] = []
        near_pairs: List[Dict[str, Any]] = []

        for i in range(len(entries)):
            for j in range(i + 1, len(entries)):
                a, b = entries[i], entries[j]
                if a.sha256_hash == b.sha256_hash:
                    union(i, j)
                    exact_pairs.append(
                        {
                            "file_a": a.file_path,
                            "file_b": b.file_path,
                            "match_type": "exact_hash",
                            "similarity_score": 1.0,
                            "recommendation": (
                                f"Identical SHA-256 ({a.sha256_hash[:12]}...). "
                                f"Review and confirm before archiving/removing duplicate copy '{b.filename}'."
                            ),
                        }
                    )
                else:
                    sim = round(cosine_similarity(vectors[i], vectors[j]), 4)
                    if sim >= similarity_threshold:
                        union(i, j)
                        near_pairs.append(
                            {
                                "file_a": a.file_path,
                                "file_b": b.file_path,
                                "match_type": "near_duplicate_tfidf",
                                "similarity_score": sim,
                                "recommendation": (
                                    f"High textual similarity ({sim:.1%}). Inspect differences manually "
                                    "before consolidating; do not delete without confirmation."
                                ),
                            }
                        )

        # Build deterministic group IDs
        root_to_gid: Dict[int, int] = {}
        doc_groups: List[Dict[str, Any]] = []
        clusters: Dict[int, List[Dict[str, Any]]] = {}

        for idx, entry in enumerate(entries):
            root = find(idx)
            if root not in root_to_gid:
                root_to_gid[root] = len(root_to_gid) + 1
            gid = root_to_gid[root]
            doc_record = {
                "file_path": entry.file_path,
                "filename": entry.filename,
                "size_bytes": entry.size_bytes,
                "sha256_hash": entry.sha256_hash,
                "group_id": gid,
            }
            doc_groups.append(doc_record)
            clusters.setdefault(gid, []).append(doc_record)

        related_clusters = [
            {"group_id": gid, "count": len(members), "files": members}
            for gid, members in sorted(clusters.items())
            if len(members) > 1
        ]

        # Persist analysis to SQLite
        created_at = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO analysis_runs
                (created_at, document_count, exact_pair_count, near_pair_count, similarity_threshold)
                VALUES (?, ?, ?, ?, ?)
                """,
                (created_at, len(entries), len(exact_pairs), len(near_pairs), similarity_threshold),
            )
            run_id = int(cur.lastrowid)
            for dr in doc_groups:
                conn.execute(
                    """
                    INSERT INTO document_records
                    (run_id, file_path, filename, size_bytes, sha256_hash, group_id)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (run_id, dr["file_path"], dr["filename"], dr["size_bytes"], dr["sha256_hash"], dr["group_id"]),
                )
            for pair in exact_pairs + near_pairs:
                conn.execute(
                    """
                    INSERT INTO similarity_pairs
                    (run_id, file_a, file_b, match_type, similarity_score, recommendation)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (run_id, pair["file_a"], pair["file_b"], pair["match_type"], pair["similarity_score"], pair["recommendation"]),
                )

        return {
            "run_id": run_id,
            "created_at": created_at,
            "documents_scanned": len(entries),
            "similarity_threshold": similarity_threshold,
            "exact_duplicates": exact_pairs,
            "near_duplicates": near_pairs,
            "related_clusters": related_clusters,
            "safety_notice": "No files were modified or deleted. User confirmation is required before any cleanup action.",
        }

    def list_runs(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM analysis_runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [dict(r) for r in rows]

    def export_report(self, report: Dict[str, Any], output_path: str) -> str:
        parent = os.path.dirname(output_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        if output_path.lower().endswith(".csv"):
            pairs = report["exact_duplicates"] + report["near_duplicates"]
            with open(output_path, "w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(
                    handle,
                    fieldnames=["file_a", "file_b", "match_type", "similarity_score", "recommendation"],
                )
                writer.writeheader()
                writer.writerows(pairs)
        else:
            with open(output_path, "w", encoding="utf-8") as handle:
                json.dump(report, handle, indent=2)
        return output_path
