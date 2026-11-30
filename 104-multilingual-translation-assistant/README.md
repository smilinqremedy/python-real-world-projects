# Project 104: AI-Powered Multilingual Text Translation Assistant

A multilingual text translation system with automatic source-language detection, paragraph boundary preservation, local SQLite translation history, multi-format export, a FastAPI backend, and a Streamlit UI.

---

## Supported Languages
| Code | Language |
|------|----------|
| `en` | English |
| `es` | Spanish |
| `fr` | French |
| `de` | German |
| `pt` | Portuguese |
| `it` | Italian |

---

## Model Selection, Tokenization & Inference Explained

1. **Model Selection**:
   - In transformer-based translation, encoder–decoder architectures such as **MarianMT** (`Helsinki-NLP/opus-mt-{src}-{tgt}`) or multilingual sequence-to-sequence models (**M2M100 / NLLB**) map source-language sequences into contextual embeddings and autoregressively decode target-language tokens.
   - When `ENABLE_HF_TRANSLATION=1` and `transformers`/`torch` are installed, the engine loads `Helsinki-NLP/opus-mt-{src}-{tgt}` pipelines. When running completely offline, it falls back deterministically to a phrase-first bilingual lexicon engine so tests and local workflows operate without external network calls.
2. **Tokenization**:
   - Neural translation models use subword tokenizers (SentencePiece / BPE) so rare or compound words decompose into known subword units rather than `<unk>`.
   - Before inference, inputs are validated against empty strings and `MAX_INPUT_CHARS = 5000`, then split along paragraph boundaries (`\n\n`) so document formatting survives translation.
3. **Inference**:
   - Each non-empty paragraph is translated independently while blank separators are preserved and rejoined.

---

## Limitations & Accuracy Notice
> **Notice:** Automated translation is **not guaranteed to be perfectly accurate**.
> - **Idioms & Metaphors**: Figurative expressions rarely translate word-for-word and may lose intended tone.
> - **Cultural Context & Register**: Formal vs. informal pronouns (e.g., *tú* vs. *usted*, *tu* vs. *vous*) depend on social context outside short snippets.
> - **Low-Resource Languages**: Languages with scarce parallel corpora experience significantly higher error rates and terminology drift.

---

## Running the Project
```bash
cd 104-multilingual-translation-assistant
python3 main.py --text "Good morning friend.\n\nThank you for the document." --target es
uvicorn api:app --reload
streamlit run app.py
python3 -m unittest discover -s . -p "test_*.py" -v
```
