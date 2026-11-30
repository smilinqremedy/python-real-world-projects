# Project 102: Smart Energy Consumption Optimization System

A data processing, anomaly detection, tariff modeling, and chronological time-series forecasting application that helps households and businesses understand electricity usage and identify opportunities to reduce avoidable waste.

---

## Real-World Problem
Households and businesses frequently receive utility bills without visibility into which days drove excess consumption, how usage varies across peak vs. off-peak tariffs, or what future demand looks like.

---

## Data-Processing & Forecasting Logic (Conceptual Guide)

### 1. Ingestion & Validation
Raw CSV meter data is validated before any aggregation or modeling:
- **Date validation**: Accepts ISO-8601 and standard calendar formats, deduplicates timestamps, and sorts records chronologically.
- **Meter & consumption validation**: Rejects non-numeric, `NaN`, or negative values. When cumulative `meter_reading_kwh` values are supplied, the system verifies non-decreasing monotonic counters and computes interval consumption as $\Delta E_t = M_t - M_{t-1}$.

### 2. Aggregation & Anomaly Detection
Validated readings are aggregated into **daily**, **weekly (ISO week)**, and **monthly** series.
Unusual usage days are flagged when any of the following hold:
- **Z-score**: $z_t = (x_t - \mu) / \sigma \ge \text{threshold}$.
- **IQR Fence**: $x_t > Q_3 + 1.5 \times (Q_3 - Q_1)$.
- **Rolling Baseline Deviation**: Usage exceeds the preceding 7-day average by $\ge 45\%$ (computed strictly from prior days so future readings never leak into past alerts).

### 3. Chronological Train/Test Splitting & Forecasting
Unlike ordinary tabular datasets, time-series observations are autocorrelated and ordered in time. **Random shuffling causes data leakage** because future consumption values would appear inside the training set.
- **Chronological Split**: The earliest 80% of supervised rows form the training set, and the latest 20% form the holdout test set (`train_end_date < test_start_date`).
- **Leak-Free Features**: Lagged usage ($t-1$, $t-7$), trailing 7-day and 14-day rolling averages, weekend indicator, and cyclical day-of-week encodings ($\sin, \cos$).
- **Benchmarking**: A Ridge-regularized linear regression model is compared against a 7-day seasonal-naive baseline using **MAE**, **RMSE**, **MAPE**, and **$R^2$**.

### 4. Tariff Cost Modeling & Recommendations Disclaimer
Supports **Flat**, **Progressive Tiered Slabs**, and **Time-of-Use (Peak / Off-Peak)** pricing plus monthly standing charges.
> **Disclaimer:** Estimated savings and cost reductions are indicative projections derived from historical patterns and configured tariff assumptions. Actual savings depend on appliance efficiency, weather, occupancy, and utility tariff changes, and are **not guaranteed**.

---

## Architecture
```text
102-smart-energy-optimization/
├── data_processor.py             # CSV import, validation, daily/weekly/monthly aggregation
├── analyzer.py                   # Anomaly detection, tariff billing, recommendations
├── forecaster.py                 # Chronological split, lag features, Ridge OLS & baseline
├── reporter.py                   # CSV and JSON report export
├── main.py                       # CLI runner
├── app.py                        # Streamlit dashboard
├── test_energy_optimization.py   # Automated unittest suite
└── requirements.txt
```

## Running the Project
```bash
cd 102-smart-energy-optimization
python3 main.py --generate-sample --tariff tiered --horizon 7
streamlit run app.py
python3 -m unittest discover -s . -p "test_*.py" -v
```
