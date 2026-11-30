"""
Streamlit Interface for AI-Powered Image Caption Generator.
"""
import json
import os
import tempfile

import streamlit as st

from captioner import CAPTION_DISCLAIMER, ImageCaptionService, ImageValidationError

st.set_page_config(page_title="Image Caption Generator", page_icon="🖼️", layout="wide")
st.title("🖼️ AI-Powered Image Caption Generator")
st.caption(CAPTION_DISCLAIMER)

service = ImageCaptionService()

uploaded = st.file_uploader("Upload a JPEG or PNG image", type=["jpg", "jpeg", "png"])
if uploaded is not None:
    suffix = os.path.splitext(uploaded.name)[1] or ".png"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(uploaded.getvalue())
        tmp_path = tmp.name

    try:
        res = service.generate_caption(tmp_path)
        col1, col2 = st.columns([1, 1.2])
        with col1:
            st.image(uploaded, caption=f"{uploaded.name} ({res.width}x{res.height})", use_container_width=True)
        with col2:
            st.info(f"**Model:** `{res.model_name}`\n\n{res.confidence_note}")
            edited = st.text_area("Review & Edit Caption", value=res.generated_caption, height=110)
            if st.button("Save Caption to History"):
                rec_id = service.save_caption(res, edited_caption=edited)
                st.success(f"Saved caption #{rec_id} for {uploaded.name}.")
    except ImageValidationError as exc:
        st.error(str(exc))
    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)

st.subheader("Caption History & Export")
history = service.list_history(limit=25)
if history:
    st.dataframe(history, use_container_width=True)
    st.download_button(
        "Export Captions as JSON",
        data=json.dumps({"captions": history}, indent=2).encode("utf-8"),
        file_name="captions_export.json",
    )
else:
    st.info("No saved captions yet.")
