"""
Streamlit Interface for AI-Powered Website Accessibility Auditor.
"""
import json
import pandas as pd
import streamlit as st

from auditor import ACCESSIBILITY_DISCLAIMER, TargetValidationError, audit_html, fetch_public_html

st.set_page_config(page_title="Website Accessibility Auditor", page_icon="♿", layout="wide")
st.title("♿ AI-Powered Website Accessibility Auditor")
st.warning(ACCESSIBILITY_DISCLAIMER)

mode = st.radio("Input Source", ["Upload / Paste HTML", "Authorized Public URL"], horizontal=True)
report = None

if mode == "Upload / Paste HTML":
    uploaded = st.file_uploader("Upload HTML File", type=["html", "htm"])
    sample_html = (
        "<html><head></head><body>\n"
        "<h1>Welcome</h1>\n<h3>Skipped Heading</h3>\n"
        '<img src="banner.png">\n'
        '<form><input type="text" name="email"><button></button></form>\n'
        '<a href="/info">click here</a>\n'
        "</body></html>"
    )
    html_text = st.text_area(
        "HTML Source:",
        value=uploaded.getvalue().decode("utf-8", errors="replace") if uploaded else sample_html,
        height=200,
    )
    if st.button("Audit HTML"):
        try:
            report = audit_html(html_text, source_label=uploaded.name if uploaded else "pasted.html")
        except TargetValidationError as exc:
            st.error(str(exc))
else:
    url = st.text_input("Public HTTP/HTTPS URL (localhost & private IPs blocked):")
    allow_raw = st.text_input("Authorized domain allowlist (comma-separated, optional):")
    if st.button("Fetch & Audit URL"):
        try:
            allow = {d.strip() for d in allow_raw.split(",") if d.strip()} or None
            html_text = fetch_public_html(url, allowed_domains=allow)
            report = audit_html(html_text, source_label=url)
        except TargetValidationError as exc:
            st.error(f"Blocked / Error: {exc}")

if report:
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Automated Score", f"{report['automated_score']}/100")
    c2.metric("Critical", report["summary"]["critical"])
    c3.metric("Serious", report["summary"]["serious"])
    c4.metric("Moderate", report["summary"]["moderate"])

    if report["issues"]:
        st.subheader("Detected Accessibility Findings & Remediation")
        st.dataframe(pd.DataFrame(report["issues"]), use_container_width=True)
    else:
        st.success("No automated structural issues found (manual testing still required).")

    st.download_button(
        "Download JSON Report",
        data=json.dumps(report, indent=2).encode("utf-8"),
        file_name="accessibility_audit_report.json",
    )
