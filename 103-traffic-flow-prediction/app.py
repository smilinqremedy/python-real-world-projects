"""
Streamlit Dashboard for AI-Powered Traffic Flow Prediction System.
"""
import json
import os
import tempfile

import matplotlib.pyplot as plt
import pandas as pd
import streamlit as st

from data_handler import (
    analyze_by_time_and_location,
    generate_sample_traffic_csv,
    load_and_clean_traffic_csv,
)
from predictor import train_and_compare_models

st.set_page_config(page_title="Traffic Flow Prediction", page_icon="🚦", layout="wide")
st.title("🚦 AI-Powered Traffic Flow Prediction System")
st.markdown("Analyze historical congestion patterns, compare forecasting models chronologically, and export reports.")

st.sidebar.header("Dataset & Model Settings")
uploaded = st.sidebar.file_uploader("Upload Historical Traffic CSV", type=["csv"])
use_sample = st.sidebar.checkbox("Use built-in 30-day sample dataset", value=uploaded is None)
test_ratio = st.sidebar.slider("Chronological Test Split Ratio", min_value=0.1, max_value=0.4, value=0.2, step=0.05)

csv_path = None
tmp = None
if uploaded is not None:
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".csv")
    tmp.write(uploaded.getvalue())
    tmp.close()
    csv_path = tmp.name
elif use_sample:
    csv_path = "sample_traffic_data.csv"
    if not os.path.exists(csv_path):
        generate_sample_traffic_csv(csv_path, n_days=30)

if not csv_path:
    st.info("Upload a traffic CSV or enable the sample dataset.")
    st.stop()

try:
    records, issues = load_and_clean_traffic_csv(csv_path)
finally:
    if tmp and os.path.exists(tmp.name):
        os.unlink(tmp.name)

eda = analyze_by_time_and_location(records)
locations = [item["location"] for item in eda["location_summary"]]
selected_loc = st.sidebar.selectbox("Select Location", locations)

results = train_and_compare_models(records, location=selected_loc, test_ratio=test_ratio)
best_metrics = results["metrics"][results["best_model"]]

c1, c2, c3, c4 = st.columns(4)
c1.metric("Best Algorithm", results["best_model"])
c2.metric("Test MAE", f"{best_metrics['mae']} veh/h")
c3.metric("Test RMSE", f"{best_metrics['rmse']} veh/h")
c4.metric("Test R²", f"{best_metrics['r2']}")

tabs = st.tabs(["📊 Traffic Patterns & Peaks", "🤖 Model Comparison", "📥 Export Reports"])

with tabs[0]:
    st.subheader("Hourly Average Traffic Volume")
    hourly_df = pd.DataFrame(eda["hourly_profile"])
    fig, ax = plt.subplots(figsize=(9, 3.5))
    ax.bar(hourly_df["hour"], hourly_df["avg_volume"], color="#2b8cbe")
    ax.set_xlabel("Hour of Day")
    ax.set_ylabel("Avg Vehicles / Hour")
    st.pyplot(fig)

    col_a, col_b = st.columns(2)
    with col_a:
        st.subheader("Location Summary")
        st.dataframe(pd.DataFrame(eda["location_summary"]), use_container_width=True)
    with col_b:
        st.subheader(f"Peak Periods ({selected_loc})")
        peaks = [p for p in eda["peak_periods"] if p["location"] == selected_loc]
        st.dataframe(pd.DataFrame(peaks), use_container_width=True)

with tabs[1]:
    st.subheader(f"Predicted vs. Actual Traffic ({selected_loc})")
    st.caption(
        f"Chronological split: train ended {results['split_info']['train_end']} | "
        f"test {results['split_info']['test_start']} to {results['split_info']['test_end']}"
    )
    metrics_df = pd.DataFrame(
        [{"model": k, **v} for k, v in results["metrics"].items()]
    )
    st.dataframe(metrics_df, use_container_width=True)

    pred_df = pd.DataFrame(results["predictions"])
    fig2, ax2 = plt.subplots(figsize=(10, 3.8))
    ax2.plot(pred_df["actual_volume"].values, label="Actual", linewidth=1.8)
    ax2.plot(pred_df["gbt_predicted"].values, label="Gradient Boosted Trees", linestyle="--")
    ax2.plot(pred_df["ridge_predicted"].values, label="Ridge Regression", linestyle=":")
    ax2.set_ylabel("Vehicles / Hour")
    ax2.legend()
    st.pyplot(fig2)

with tabs[2]:
    pred_csv = pd.DataFrame(results["predictions"]).to_csv(index=False).encode("utf-8")
    st.download_button("Download Predictions CSV", data=pred_csv, file_name=f"{selected_loc}_predictions.csv")
    summary_bytes = json.dumps(
        {"location": selected_loc, "metrics": results["metrics"], "split": results["split_info"]}, indent=2
    ).encode("utf-8")
    st.download_button("Download Summary JSON", data=summary_bytes, file_name=f"{selected_loc}_summary.json")
