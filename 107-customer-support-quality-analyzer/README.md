# Project 107: AI-Powered Customer Support Quality Analyzer

An NLP and operational analytics application that ingests anonymized support transcripts, evaluates response latency, identifies unresolved customer questions, classifies topics, and summarizes team-level trends.

---

## NLP & Analytics Techniques Used

1. **Question Detection**: Combines punctuation cues (`?`) and interrogative clause prefixes (`how`, `what`, `why`, `can`, `could`, etc.) across sentence boundaries.
2. **Unresolved Question Heuristic**: Compares question content tokens against subsequent `agent` turns and inspects customer follow-ups for unresolved signals (e.g., *"didn't answer"*, *"still doesn't work"*).
3. **Topic Categorization**: Applies transparent domain-weighted term frequency scoring across five categories (`Billing & Refunds`, `Technical Support`, `Account & Access`, `Shipping & Delivery`, `General Inquiry`).
4. **Transparent Quality Index**:
   - **With timestamps**: $50\%$ Question Resolution Rate $+ 30\%$ Structural Completeness (greeting, actionable steps, closing) $+ 20\%$ Response Timeliness.
   - **Without timestamps**: $60\%$ Question Resolution Rate $+ 40\%$ Structural Completeness.

---

## Ethical Use & Limitations
> **Governance Notice:** This tool measures structural and topical indicators in text transcripts. It does **NOT** objectively measure human empathy, tone nuance, or personal character, and must **never** be used as the sole basis for employee disciplinary or HR decisions.

---

## Running the Project
```bash
cd 107-customer-support-quality-analyzer
python3 main.py --generate-sample
streamlit run app.py
python3 -m unittest discover -s . -p "test_*.py" -v
```
