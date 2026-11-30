"""
Streamlit Dashboard for Smart Energy Consumption Optimization System.
"""
import io
import json
import os
import tempfile

import matplotlib.pyplot as plt
import pandas as pd
import streamlit as st

from analyzer import (
    TariffConfig,
    detect_unusual_consumption,
    estimate_electricity_costs,
    generate_recommendations,
)
from data_processor import (
    ValidationError,
    aggregate_consumption,
    generate_sample_csv,
    load_and_validate_csv,
)
from forecaster import train_and_forecast

st.set_page_config(page_title="Smart Energy Optimization", page_icon="⚡", layout="wide")
st.title("⚡ Smart Energy Consumption Optimization System")
st.markdown("Analyze electricity usage, detect anomalies, forecast demand chronologically, and estimate tariff costs.")

st.sidebar.header("Data & Tariff Settings")
uploaded = st.sidebar.file_uploader("Upload Electricity CSV", type=["csv"])
use_sample = st.sidebar.checkbox("Use built-in sample dataset (120 days)", value=uploaded is None)

tariff_mode = st.sidebar.selectbox("Tariff Model", ["tiered", "flat", "tou"])
flat_rate = st.sidebar.number_input("Flat Rate ($/kWh)", min_value=0.01, value=0.18, step=0.01)
peak_rate = st.sidebar.number_input("Peak Rate ($/kWh)", min_value=0.01, value=0.28, step=0.01)
off_peak_rate = st.sidebar.number_input("Off-Peak Rate ($/kWh)", min_value=0.01, value=0.14, step=0.01)
standing_charge = st.sidebar.number_input("Monthly Standing Charge ($)", min_value=0.0, value=12.0, step=1.0)
horizon = st.sidebar.slider("Forecast Horizon (days)", min_value=3, max_value=30, value=7)
z_thresh = st.sidebar.slider("Anomaly Z-Score Threshold", min_value=1.5, max_value=3.5, value=2.0, step=0.1)

csv_path = None
temp_file = None
if uploaded is not None:
    temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".csv")
    temp_file.write(uploaded.getvalue())
    temp_file.close()
    csv_path = temp_file.name
elif use_sample:
    csv_path = "sample_meter_readings.csv"
    if not os.path.exists(csv_path):
        generate_sample_csv(csv_path, n_days=120)

if not csv_path:
    st.info("Upload a CSV file or enable the sample dataset in the sidebar.")
    st.stop()

try:
    records, issues = load_and_validate_csv(csv_path, strict=False)
finally:
    if temp_file and os.path.exists(temp_file.name):
        os.unlink(temp_file.name)

aggregations = aggregate_consumption(records)
anomalies = detect_unusual_consumption(aggregations["daily"], z_threshold=z_thresh)
tariff = TariffConfig(
    mode=tariff_mode,
    flat_rate_per_kwh=flat_rate,
    peak_rate_per_kwh=peak_rate,
    off_peak_rate_per_kwh=off_peak_rate,
    standing_charge_per_month=standing_charge,
)
cost_summary = estimate_electricity_costs(aggregations["monthly"], tariff)
rec_payload = generate_recommendations(aggregations["daily"], anomalies, cost_summary, records)

col1, col2, col3, col4 = st.columns(4)
col1.metric("Total Consumption", f"{cost_summary['total_kwh']:.1f} kWh")
col2.metric("Estimated Cost", f"${cost_summary['total_estimated_cost']:.2f}")
col3.metric("Avg Daily Usage", f"{rec_payload['avg_daily_kwh']:.2f} kWh")
col4.metric("Unusual Days", len(anomalies))

if issues:
    with st.expander(f"Validation Warnings ({len(issues)} row(s) skipped)"):
        st.dataframe(pd.DataFrame(issues))

tabs = st.tabs(["📊 Usage Trends", "🚨 Anomaly Detection", "📈 Chronological Forecast", "💡 Savings & Export"])

with tabs[0]:
    daily_df = pd.DataFrame(aggregations["daily"])
    monthly_df = pd.DataFrame(cost_summary["monthly_breakdown"])
    st.subheader("Daily Electricity Consumption (kWh)")
    fig, ax = plt.subplots(figsize=(10, 3.5))
    ax.plot(daily_df["period"], daily_df["total_kwh"], color="#1f77b4", linewidth=1.5)
    ax.set_ylabel("kWh")
    ax.set_xticks(daily_df["period"][:: max(1, len(daily_df) // 8)])
    plt.xticks(rotation=30)
    st.pyplot(fig)

    st.subheader("Monthly Cost Breakdown")
    st.dataframe(monthly_df, use_container_width=True)

with tabs[1]:
    st.subheader("Detected Unusual Consumption Days")
    if anomalies:
        st.dataframe(pd.DataFrame(anomalies), use_container_width=True)
    else:
        st.success("No unusual consumption spikes detected at the current threshold.")

with tabs[2]:
    st.subheader("Chronological Train/Test Forecast")
    if len(aggregations["daily"]) >= 21:
        fc = train_and_forecast(aggregations["daily"], horizon_days=horizon)
        m = fc["metrics"]["ridge_lag_regression"]
        b = fc["metrics"]["seasonal_naive_baseline"]
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Test MAE", f"{m['mae']} kWh")
        c2.metric("Test RMSE", f"{m['rmse']} kWh")
        c3.metric("Test MAPE", f"{m['mape']}%")
        c4.metric("Baseline MAE", f"{b['mae']} kWh")
        st.caption(
            f"Chronological Split: Train ended {fc['split_info']['train_end_date']} | "
            f"Test {fc['split_info']['test_start_date']} to {fc['split_info']['test_end_date']}"
        )
        bt_df = pd.DataFrame(fc["backtest"])
        fig2, ax2 = plt.subplots(figsize=(10, 3.5))
        ax2.plot(bt_df["date"], bt_df["actual_kwh"], label="Actual", marker="o")
        ax2.plot(bt_df["date"], bt_df["predicted_kwh"], label="Ridge Forecast", linestyle="--")
        ax2.legend()
        plt.xticks(rotation=30)
        st.pyplot(fig2)

        st.subheader(f"Next {horizon}-Day Projection")
        st.dataframe(pd.DataFrame(fc["future_forecast"]), use_container_width=True)
    else:
        st.warning("Upload at least 21 days of readings to run chronological forecasting.")

with tabs[3]:
    st.subheader("Practical Energy-Saving Recommendations")
    st.info(rec_payload["disclaimer"])
    for rec in rec_payload["recommendations"]:
        st.markdown(f"**[{rec['priority']}] {rec['category']}** — {rec['observation']}")
        st.write(f"Action: {rec['action']}")
        st.caption(rec["indicative_savings"])

    st.subheader("Export Reports")
    daily_csv = pd.DataFrame(aggregations["daily"]).to_csv(index=False).encode("utf-8")
    st.download_button("Download Daily Usage CSV", data=daily_csv, file_name="daily_consumption_report.csv")
    summary_bytes = json.dumps(
        {"cost_summary": cost_summary, "anomalies": anomalies, "recommendations": rec_payload}, indent=2
    ).encode("utf-8")
    st.download_button("Download Optimization Summary JSON", data=summary_bytes, file_name="energy_summary.json")
