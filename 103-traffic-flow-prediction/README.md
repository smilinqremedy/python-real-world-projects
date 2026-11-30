# Project 103: AI-Powered Traffic Flow Prediction System

A time-series traffic analytics and forecasting system that cleans historical sensor logs, identifies peak congestion periods by location, trains and compares multiple regression algorithms chronologically, and exports prediction reports.

---

## How Time-Series Forecasting Differs from Ordinary Classification

1. **Continuous Temporal Targets vs. Discrete Labels**: Ordinary classification assigns each independent sample to a finite class (e.g., spam vs. ham). Traffic volume forecasting predicts a **continuous quantity** (vehicles/hour) evolving over time.
2. **Temporal Dependence & Autocorrelation**: Consecutive hourly traffic readings are strongly correlated with prior hours ($t-1$, $t-2$) and yesterday's same hour ($t-24$). Standard i.i.d. classification assumes rows are independent.
3. **Chronological Validation vs. Random Train/Test Split**: Randomly shuffling rows lets future traffic conditions leak into training features ("data leakage"), inflating offline accuracy while failing in production. This system enforces **strict chronological splitting** (`train_end < test_start`) and computes all lag and rolling features strictly from past timestamps.
4. **Regression Metrics**: Instead of accuracy or F1, models are evaluated with **MAE** (average error in vehicles/hour), **RMSE** (penalizes large congestion-spike misses), and **$R^2$** (variance explained).

---

## Architecture
```text
103-traffic-flow-prediction/
├── data_handler.py             # CSV import, cleaning, validation, EDA & peak detection
├── predictor.py                # Leak-free lag/cyclical features, Ridge vs. GBT, metrics
├── reporter.py                 # CSV & JSON report export
├── main.py                     # CLI runner
├── app.py                      # Streamlit dashboard
├── test_traffic_prediction.py  # Automated unittest suite
└── requirements.txt
```

## Running the Project
```bash
cd 103-traffic-flow-prediction
python3 main.py --generate-sample --location Downtown_A
streamlit run app.py
python3 -m unittest discover -s . -p "test_*.py" -v
```
