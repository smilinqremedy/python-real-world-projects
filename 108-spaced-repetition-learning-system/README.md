# Project 108: Intelligent Spaced-Repetition Learning System

A spaced-repetition flashcard and revision scheduler backed by SQLite, FastAPI, and Streamlit, supporting both a Simple Interval Ladder and the adaptive SM-2 algorithm.

---

## Scheduling Logic: Simple Interval vs. SM-2

### 1. Simple Progressive Interval Algorithm
A fixed-step ladder (`1 → 3 → 7 → 14 → 30 → 60` days):
- Correct recall (`quality >= 3`) moves the card one step forward.
- Incorrect recall (`quality < 3`) resets the card to `1` day.
- Easy to understand and debug, though it treats all cards identically regardless of difficulty.

### 2. SM-2 (SuperMemo 2) Algorithm
SM-2 adapts intervals per card using an **Ease Factor ($EF$, starting at $2.5$, minimum $1.3$)** and learner recall quality $q \in \{0, 1, 2, 3, 4, 5\}$:
- If $q < 3$: reset `repetitions = 0` and `interval = 1` day.
- If $q \ge 3$: `repetitions += 1`, with $I_1 = 1$, $I_2 = 6$, and $I_n = \text{round}(I_{n-1} \times EF')$ for $n \ge 3$.
- Update Ease Factor:
  $$EF' = \max\!\left(1.3,\; EF + \big(0.1 - (5 - q)(0.08 + (5 - q)\cdot 0.02)\big)\right)$$
- **Is SM-2 appropriate?** Yes—for fact/concept flashcards with a single active-recall prompt, SM-2 reliably separates easy items (rapidly expanding intervals) from hard items (lower $EF$, frequent review) with transparent, deterministic math.

---

## Database Design (SQLite)
- `topics(id, name, description, created_at)`
- `flashcards(id, topic_id FK, question, answer, repetitions, interval_days, ease_factor, next_review_date, created_at)`
- `review_logs(id, card_id FK, reviewed_at, quality, is_correct, algorithm, previous_interval, new_interval, new_ease_factor)`

All progress metrics (`recorded_accuracy_pct`, `avg_recorded_quality`) are computed strictly from `review_logs`; when zero reviews exist, the system explicitly reports `None` / `"No review sessions recorded yet"` rather than making unsupported mastery claims.

---

## Running the Project
```bash
cd 108-spaced-repetition-learning-system
uvicorn api:app --reload
streamlit run app.py
python3 -m unittest discover -s . -p "test_*.py" -v
```
