"""
Streamlit Dashboard for AI-Powered Customer Support Quality Analyzer.
"""
import json
import os
import tempfile

import pandas as pd
import streamlit as st

from analyzer import (
    ETHICAL_GOVERNANCE_NOTE,
    TranscriptValidationError,
    analyze_batch,
    generate_sample_transcripts,
    load_transcripts,
)

st.set_page_config(page_title="Support Quality Analyzer", page_icon="💬", layout="wide")
st.title("💬 AI-Powered Customer Support Quality Analyzer")
st.warning(ETHICAL_GOVERNANCE_NOTE)

uploaded = st.file_uploader("Upload Anonymized Support Transcripts (JSON or CSV)", type=["json", "csv"])
use_sample = st.checkbox("Use built-in anonymized sample transcripts", value=uploaded is None)

path = None
tmp = None
if uploaded is not None:
    suffix = os.path.splitext(uploaded.name)[1] or ".json"
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
    tmp.write(uploaded.getvalue())
    tmp.close()
    path = tmp.name
elif use_sample:
    path = "sample_transcripts.json"
    if not os.path.exists(path):
        generate_sample_transcripts(path)

if not path:
    st.stop()

try:
    convs = load_transcripts(path)
    report = analyze_batch(convs)
except TranscriptValidationError as exc:
    st.error(f"Validation error: {exc}")
    st.stop()
finally:
    if tmp and os.path.exists(tmp.name):
        os.unlink(tmp.name)

c1, c2, c3 = st.columns(3)
c1.metric("Conversations Analyzed", report["total_conversations"])
c2.metric("Average Quality Index", f"{report['avg_quality_index']} / 100")
c3.metric("Total Unresolved Questions", sum(t["unresolved_question_total"] for t in report["team_trends"]))

tabs = st.tabs(["📊 Team Trends & Topics", "📝 Conversation Reports", "📥 Export"])
with tabs[0]:
    st.subheader("Team-Level Quality Trends")
    st.dataframe(pd.DataFrame(report["team_trends"]), use_container_width=True)
    st.subheader("Topic Distribution")
    st.bar_chart(pd.Series(report["topic_distribution"]))

with tabs[1]:
    for conv in report["conversation_reports"]:
        with st.expander(f"{conv['conversation_id']} — {conv['topic']} (Score: {conv['overall_quality_index']})"):
            st.write(f"**Team:** {conv['team']} | **Resolution Rate:** {conv['resolution_rate_pct']}% | **Completeness:** {conv['completeness_score_pct']}%")
            st.write(f"**Timing:** {conv['timing']}")
            if conv["unresolved_questions"]:
                st.error("Unresolved Questions:")
                for uq in conv["unresolved_questions"]:
                    st.write(f"- {uq['question_text']} (*{uq['resolution_note']}*)")

with tabs[2]:
    st.download_button(
        "Download Full Quality Report (JSON)",
        data=json.dumps(report, indent=2).encode("utf-8"),
        file_name="support_quality_report.json",
    )
