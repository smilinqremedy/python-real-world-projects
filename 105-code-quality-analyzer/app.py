"""
Streamlit Interface for AI-Powered Software Code Quality Analyzer.
"""
import json
import pandas as pd
import streamlit as st

from analyzer import SAFETY_DISCLAIMER, analyze_source

st.set_page_config(page_title="Code Quality Analyzer", page_icon="🔍", layout="wide")
st.title("🔍 AI-Powered Python Code Quality Analyzer")
st.caption("Static AST & complexity inspection (uploaded code is never executed). " + SAFETY_DISCLAIMER)

st.sidebar.header("Thresholds")
max_line_len = st.sidebar.slider("Max Line Length", 79, 140, 100)
max_func_lines = st.sidebar.slider("Max Function Lines", 15, 100, 40)
max_complexity = st.sidebar.slider("Max Cyclomatic Complexity", 4, 25, 10)

uploaded = st.file_uploader("Upload a Python (.py) file", type=["py"])
sample_code = (
    "import os\nimport sys\n\n"
    "def process_items(items=[]):\n"
    "    for x in items:\n"
    "        if x > 0:\n"
    "            if x % 2 == 0:\n"
    "                print(x)\n"
)
code_input = st.text_area(
    "Or paste Python code here:",
    value=uploaded.getvalue().decode("utf-8") if uploaded else sample_code,
    height=220,
)
filename = uploaded.name if uploaded else "snippet.py"

if st.button("Run Static Analysis"):
    report = analyze_source(
        code_input,
        filename=filename,
        max_line_length=max_line_len,
        max_function_lines=max_func_lines,
        max_complexity=max_complexity,
    )
    c1, c2, c3 = st.columns(3)
    c1.metric("Quality Score", f"{report['quality_score']} / 100")
    c2.metric("Static Findings", len(report["deterministic_findings"]))
    c3.metric("Max Complexity", report.get("summary", {}).get("max_cyclomatic_complexity", 0))

    st.subheader("1. Deterministic Static-Analysis Findings")
    if report["deterministic_findings"]:
        st.dataframe(pd.DataFrame(report["deterministic_findings"]), use_container_width=True)
    else:
        st.success("Zero static findings detected.")

    if report["function_metrics"]:
        st.subheader("2. Function Metrics (AST & McCabe Complexity)")
        st.dataframe(pd.DataFrame(report["function_metrics"]), use_container_width=True)

    st.subheader("3. Improvement Suggestions (Advisory)")
    for sug in report["ai_suggestions"]:
        with st.expander(f"{sug['title']} [{sug['related_rule']}]", expanded=True):
            st.write(f"**Why it matters:** {sug['explanation']}")
            st.write(f"**Suggested fix:** {sug['recommended_action']}")

    st.download_button(
        "Download JSON Report",
        data=json.dumps(report, indent=2).encode("utf-8"),
        file_name=f"{filename}_quality_report.json",
    )
