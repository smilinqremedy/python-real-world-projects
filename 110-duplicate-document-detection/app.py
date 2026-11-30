"""
Streamlit Interface for AI-Powered Duplicate Document Detection System.
Never deletes files automatically; requires explicit review and confirmation.
"""
import json
import os
import tempfile

import pandas as pd
import streamlit as st

from detector import DuplicateDetectorService

st.set_page_config(page_title="Duplicate Document Detector", page_icon="📄", layout="wide")
st.title("📄 AI-Powered Duplicate Document Detection System")
st.info("Safety policy: This tool never deletes files automatically. Review recommendations before taking action.")

svc = DuplicateDetectorService()
threshold = st.sidebar.slider("Near-Duplicate Cosine Threshold", 0.30, 0.99, 0.75, 0.05)

uploaded_files = st.file_uploader(
    "Upload 2 or more documents (.txt, .md, .csv, .json, .html, .pdf)",
    type=["txt", "md", "csv", "json", "html", "htm", "pdf"],
    accept_multiple_files=True,
)

if uploaded_files and len(uploaded_files) >= 2 and st.button("Analyze Duplicates"):
    with tempfile.TemporaryDirectory() as tmp_dir:
        paths = []
        for uf in uploaded_files:
            dest = os.path.join(tmp_dir, uf.name)
            with open(dest, "wb") as handle:
                handle.write(uf.getvalue())
            paths.append(dest)
        entries = svc.ingest_paths(paths)
        report = svc.analyze_documents(entries, similarity_threshold=threshold)

    c1, c2, c3 = st.columns(3)
    c1.metric("Documents Scanned", report["documents_scanned"])
    c2.metric("Exact Duplicates (SHA-256)", len(report["exact_duplicates"]))
    c3.metric("Near-Duplicates (TF-IDF)", len(report["near_duplicates"]))

    all_pairs = report["exact_duplicates"] + report["near_duplicates"]
    if all_pairs:
        st.subheader("Recommended Duplicate Groups & Pairs")
        st.dataframe(pd.DataFrame(all_pairs), use_container_width=True)
    else:
        st.success("No exact or near-duplicate documents found above threshold.")

    st.download_button(
        "Download Duplicate Report (JSON)",
        data=json.dumps(report, indent=2).encode("utf-8"),
        file_name="duplicate_report.json",
    )

st.subheader("Analysis Run History (SQLite)")
runs = svc.list_runs()
if runs:
    st.dataframe(pd.DataFrame(runs), use_container_width=True)
