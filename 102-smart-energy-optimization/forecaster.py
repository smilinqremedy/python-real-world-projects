"""
Chronological time-series forecasting for daily electricity consumption.
Uses strict chronological train/test splitting (no random shuffling / no lookahead leakage),
engineers lag and calendar features, compares a seasonal-naive baseline against Ridge OLS
regression, and evaluates MAE, RMSE, MAPE, and R-squared.
"""
from __future__ import annotations

import math
import statistics
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Tuple


def _build_feature_row(
    history_vals: List[float],
    target_date: date,
    day_index: int,
) -> List[float]:
    """
    Construct leak-free features strictly from prior values in `history_vals`
    and known calendar attributes of `target_date`.
    """
    lag_1 = history_vals[-1]
    lag_7 = history_vals[-7] if len(history_vals) >= 7 else lag_1
    rolling_7 = statistics.mean(history_vals[-7:])
    rolling_14 = statistics.mean(history_vals[-14:])
    dow = target_date.weekday()
    is_weekend = 1.0 if dow >= 5 else 0.0
    sin_week = math.sin(2.0 * math.pi * dow / 7.0)
    cos_week = math.cos(2.0 * math.pi * dow / 7.0)
    return [
        1.0,  # intercept
        lag_1,
        lag_7,
        rolling_7,
        rolling_14,
        is_weekend,
        sin_week,
        cos_week,
        float(day_index) / 100.0,
    ]


def _solve_ridge_ols(
    X: List[List[float]],
    y: List[float],
    alpha: float = 1.0,
) -> List[float]:
    """
    Solve (X^T X + alpha * I) w = X^T y via Gaussian elimination with partial pivoting.
    Pure-Python implementation ensuring zero external dependency failures.
    """
    n_features = len(X[0])
    # Normal equations matrix A = X^T X + alpha*I (do not regularize intercept index 0)
    A = [[0.0] * n_features for _ in range(n_features)]
    b = [0.0] * n_features

    for row, target in zip(X, y):
        for i in range(n_features):
            b[i] += row[i] * target
            for j in range(n_features):
                A[i][j] += row[i] * row[j]

    for i in range(1, n_features):
        A[i][i] += alpha

    # Augment [A | b] and solve with partial pivoting
    aug = [A[i][:] + [b[i]] for i in range(n_features)]
    for col in range(n_features):
        pivot_row = max(range(col, n_features), key=lambda r: abs(aug[r][col]))
        aug[col], aug[pivot_row] = aug[pivot_row], aug[col]
        pivot_val = aug[col][col]
        if abs(pivot_val) < 1e-12:
            continue
        for j in range(col, n_features + 1):
            aug[col][j] /= pivot_val
        for r in range(n_features):
            if r != col and aug[r][col] != 0.0:
                factor = aug[r][col]
                for j in range(col, n_features + 1):
                    aug[r][j] -= factor * aug[col][j]

    return [aug[i][n_features] for i in range(n_features)]


def _predict_row(weights: List[float], features: List[float]) -> float:
    return max(0.0, sum(w * x for w, x in zip(weights, features)))


def compute_metrics(y_true: List[float], y_pred: List[float]) -> Dict[str, float]:
    """Compute MAE, RMSE, MAPE (%), and R-squared."""
    n = len(y_true)
    if n == 0:
        return {"mae": 0.0, "rmse": 0.0, "mape": 0.0, "r2": 0.0}

    abs_errs = [abs(a - p) for a, p in zip(y_true, y_pred)]
    sq_errs = [(a - p) ** 2 for a, p in zip(y_true, y_pred)]
    pct_errs = [abs(a - p) / max(abs(a), 1e-6) * 100.0 for a, p in zip(y_true, y_pred)]

    mae = sum(abs_errs) / n
    rmse = math.sqrt(sum(sq_errs) / n)
    mape = sum(pct_errs) / n

    mean_y = sum(y_true) / n
    ss_tot = sum((a - mean_y) ** 2 for a in y_true)
    ss_res = sum(sq_errs)
    r2 = 1.0 - (ss_res / ss_tot) if ss_tot > 1e-9 else 0.0

    return {
        "mae": round(mae, 3),
        "rmse": round(rmse, 3),
        "mape": round(mape, 2),
        "r2": round(r2, 4),
    }


def train_and_forecast(
    daily_rows: List[Dict[str, Any]],
    test_ratio: float = 0.2,
    horizon_days: int = 7,
) -> Dict[str, Any]:
    """
    Train forecasting models using strict chronological splitting and project `horizon_days`.
    """
    if len(daily_rows) < 21:
        raise ValueError(
            f"At least 21 daily records are required for lagged chronological forecasting (got {len(daily_rows)})."
        )

    dates = [datetime.strptime(r["period"], "%Y-%m-%d").date() for r in daily_rows]
    values = [float(r["total_kwh"]) for r in daily_rows]

    warmup = 14
    X_all: List[List[float]] = []
    y_all: List[float] = []
    d_all: List[date] = []
    baseline_preds: List[float] = []

    for idx in range(warmup, len(values)):
        history = values[:idx]
        X_all.append(_build_feature_row(history, dates[idx], idx))
        y_all.append(values[idx])
        d_all.append(dates[idx])
        # 7-day seasonal naive baseline
        baseline_preds.append(history[-7])

    split_idx = max(5, int(len(X_all) * (1.0 - test_ratio)))
    if split_idx >= len(X_all):
        split_idx = len(X_all) - 1

    X_train, y_train = X_all[:split_idx], y_all[:split_idx]
    X_test, y_test = X_all[split_idx:], y_all[split_idx:]
    d_test = d_all[split_idx:]
    base_test_preds = baseline_preds[split_idx:]

    weights = _solve_ridge_ols(X_train, y_train, alpha=2.5)
    ridge_test_preds = [_predict_row(weights, x) for x in X_test]

    ridge_metrics = compute_metrics(y_test, ridge_test_preds)
    baseline_metrics = compute_metrics(y_test, base_test_preds)

    # Refit on full supervised dataset before projecting future out-of-sample days
    full_weights = _solve_ridge_ols(X_all, y_all, alpha=2.5)
    roll_history = list(values)
    last_date = dates[-1]
    future_forecast: List[Dict[str, Any]] = []

    for step in range(1, horizon_days + 1):
        next_date = last_date + timedelta(days=step)
        feat = _build_feature_row(roll_history, next_date, len(values) - 1 + step)
        pred_kwh = round(_predict_row(full_weights, feat), 2)
        roll_history.append(pred_kwh)
        future_forecast.append(
            {
                "date": next_date.isoformat(),
                "predicted_kwh": pred_kwh,
            }
        )

    return {
        "split_info": {
            "total_supervised_samples": len(X_all),
            "train_samples": len(X_train),
            "test_samples": len(X_test),
            "train_end_date": d_all[split_idx - 1].isoformat(),
            "test_start_date": d_test[0].isoformat(),
            "test_end_date": d_test[-1].isoformat(),
        },
        "metrics": {
            "ridge_lag_regression": ridge_metrics,
            "seasonal_naive_baseline": baseline_metrics,
        },
        "backtest": [
            {
                "date": dt.isoformat(),
                "actual_kwh": round(act, 2),
                "predicted_kwh": round(pred, 2),
                "baseline_kwh": round(base, 2),
            }
            for dt, act, pred, base in zip(d_test, y_test, ridge_test_preds, base_test_preds)
        ],
        "future_forecast": future_forecast,
    }
