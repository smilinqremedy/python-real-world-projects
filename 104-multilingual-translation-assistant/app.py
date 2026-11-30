"""
Streamlit UI for AI-Powered Multilingual Text Translation Assistant.
"""
import json
import streamlit as st

from storage import TranslationHistoryStore
from translator import ACCURACY_DISCLAIMER, SUPPORTED_LANGUAGES, TranslationEngine, TranslationError

st.set_page_config(page_title="Multilingual Translation Assistant", page_icon="🌐", layout="wide")
st.title("🌐 AI-Powered Multilingual Text Translation Assistant")
st.caption(ACCURACY_DISCLAIMER)

engine = TranslationEngine()
store = TranslationHistoryStore()

col1, col2 = st.columns(2)
with col1:
    source_options = {"auto": "Auto-Detect"} | SUPPORTED_LANGUAGES
    source_lang = st.selectbox("Source Language", list(source_options.keys()), format_func=lambda k: f"{source_options[k]} ({k})")
with col2:
    target_lang = st.selectbox("Target Language", list(SUPPORTED_LANGUAGES.keys()), index=1, format_func=lambda k: f"{SUPPORTED_LANGUAGES[k]} ({k})")

input_text = st.text_area("Enter text to translate (up to 5,000 characters):", height=180)

if st.button("Translate"):
    try:
        result = engine.translate(input_text, source_lang=source_lang, target_lang=target_lang)
        store.save_record(
            result.source_language,
            result.detected_language,
            result.target_language,
            result.original_text,
            result.translated_text,
            result.backend_used,
        )
        st.success(
            f"Translated ({result.detected_language} → {result.target_language}) | "
            f"Paragraphs: {result.paragraph_count} | Confidence: {result.detection_confidence:.0%}"
        )
        st.text_area("Translated Output", value=result.translated_text, height=180)
        st.download_button("Export as TXT", data=result.translated_text.encode("utf-8"), file_name="translation.txt")
        st.download_button(
            "Export as JSON",
            data=json.dumps({"translated_text": result.translated_text, "target": result.target_language}, indent=2).encode("utf-8"),
            file_name="translation.json",
        )
    except TranslationError as exc:
        st.error(str(exc))

st.subheader("Recent Translation History")
history = store.list_history(limit=15)
if history:
    st.dataframe(history, use_container_width=True)
else:
    st.info("No local translation history recorded yet.")
