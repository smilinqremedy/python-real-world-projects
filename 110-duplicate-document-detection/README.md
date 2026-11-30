# Project 110: AI-Powered Duplicate Document Detection System

A document deduplication and similarity clustering system combining cryptographic hashing for exact byte-level duplicates with TF-IDF cosine similarity for near-duplicate documents, persisted in SQLite.

---

## Identical Files vs. Textually / Semantically Similar Documents

| Dimension | Exact Duplicates (SHA-256) | Near-Duplicates (TF-IDF Cosine Similarity) |
|-----------|-----------------------------|--------------------------------------------|
| **Method** | Cryptographic hash (`hashlib.sha256`) of raw file bytes | Extract text $\rightarrow$ normalize tokens $\rightarrow$ TF-IDF vectors $\rightarrow$ cosine similarity |
| **Sensitivity** | A single changed byte or whitespace character produces a completely different hash | Tolerates minor edits, reformatting, or version revisions (e.g., `v1` vs. `v2`) |
| **Use Case** | Finding bit-for-bit identical copies wasting storage | Finding revised drafts, exported PDF vs. TXT copies, or slightly edited reports |

---

## Non-Destructive Cleanup Policy
> **Safety Guarantee:** This system **never deletes or modifies files automatically**. It flags duplicate groups, ranks similarity scores, persists audit trails in SQLite, and requires explicit human confirmation before any destructive action.

---

## Running the Project
```bash
cd 110-duplicate-document-detection
python3 main.py --dir path/to/documents --threshold 0.75
streamlit run app.py
python3 -m unittest discover -s . -p "test_*.py" -v
```
