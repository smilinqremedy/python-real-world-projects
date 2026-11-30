"""
Time-based feature engineering, chronological train/test validation,
and multi-algorithm traffic-volume forecasting (Ridge Regression vs. Gradient Boosted Trees).
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

from data_handler import TrafficRecord


@dataclass
class FeatureRow:
    timestamp_iso: str
    location: str
    features: List[float]
    target: float


def engineer_chronological_features(
    records: List[TrafficRecord],
    location: str,
) -> List[FeatureRow]:
    """
    Build strictly leak-free time-based and autoregressive lag features for a single location.
    All lag and rolling features use strictly historical observations (< current index).
    """
    loc_records = sorted([r for r in records if r.location == location], key=lambda r: r.timestamp)
    if len(loc_records) < 30:
        raise ValueError(f"Location '{location}' needs at least 30 hourly records (got {len(loc_records)}).")

    rows: List[FeatureRow] = []
    volumes = [float(r.vehicle_count) for r in loc_records]

    for idx in range(24, len(loc_records)):
        rec = loc_records[idx]
        hour = rec.timestamp.hour
        dow = rec.timestamp.weekday()
        is_weekend = 1.0 if dow >= 5 else 0.0
        is_rush = 1.0 if (not is_weekend and (7 <= hour <= 9 or 16 <= hour <= 19)) else 0.0

        lag_1 = volumes[idx - 1]
        lag_2 = volumes[idx - 2]
        lag_24 = volumes[idx - 24]
        roll_3 = statistics.mean(volumes[idx - 3 : idx])
        roll_24 = statistics.mean(volumes[idx - 24 : idx])

        feats = [
            1.0,  # intercept
            math.sin(2.0 * math.pi * hour / 24.0),
            math.cos(2.0 * math.pi * hour / 24.0),
            math.sin(2.0 * math.pi * dow / 7.0),
            math.cos(2.0 * math.pi * dow / 7.0),
            is_weekend,
            is_rush,
            lag_1,
            lag_2,
            lag_24,
            roll_3,
            roll_24,
        ]
        rows.append(
            FeatureRow(
                timestamp_iso=rec.timestamp.strftime("%Y-%m-%d %H:%M:%S"),
                location=location,
                features=feats,
                target=volumes[idx],
            )
        )
    return rows


class RidgeRegressor:
    """L2-regularized linear regression solved via exact normal equations."""

    def __init__(self, alpha: float = 10.0):
        self.alpha = alpha
        self.weights: List[float] = []

    def fit(self, X: List[List[float]], y: List[float]) -> "RidgeRegressor":
        d = len(X[0])
        A = [[0.0] * d for _ in range(d)]
        b = [0.0] * d
        for row, target in zip(X, y):
            for i in range(d):
                b[i] += row[i] * target
                for j in range(d):
                    A[i][j] += row[i] * row[j]
        for i in range(1, d):
            A[i][i] += self.alpha

        aug = [A[i][:] + [b[i]] for i in range(d)]
        for col in range(d):
            piv = max(range(col, d), key=lambda r: abs(aug[r][col]))
            aug[col], aug[piv] = aug[piv], aug[col]
            pv = aug[col][col]
            if abs(pv) < 1e-12:
                continue
            for j in range(col, d + 1):
                aug[col][j] /= pv
            for r in range(d):
                if r != col and aug[r][col] != 0.0:
                    f = aug[r][col]
                    for j in range(col, d + 1):
                        aug[r][j] -= f * aug[col][j]

        self.weights = [aug[i][d] for i in range(d)]
        return self

    def predict(self, X: List[List[float]]) -> List[float]:
        return [max(0.0, sum(w * v for w, v in zip(self.weights, row))) for row in X]


class _RegressionNode:
    def __init__(self, value: float = 0.0, feat_idx: int = -1, threshold: float = 0.0, left=None, right=None):
        self.value = value
        self.feat_idx = feat_idx
        self.threshold = threshold
        self.left = left
        self.right = right


class GradientBoostedTreesRegressor:
    """
    Pure-Python Gradient Boosted Decision Trees (XGBoost-style residual boosting)
    so nonlinear interactions (rush hour x weekend x lag) are modeled without external dependencies.
    """

    def __init__(self, n_estimators: int = 45, learning_rate: float = 0.12, max_depth: int = 3):
        self.n_estimators = n_estimators
        self.learning_rate = learning_rate
        self.max_depth = max_depth
        self.base_score = 0.0
        self.trees: List[_RegressionNode] = []

    def _build_tree(self, X: List[List[float]], residuals: List[float], depth: int) -> _RegressionNode:
        n = len(residuals)
        mean_val = sum(residuals) / n
        if depth >= self.max_depth or n < 8:
            return _RegressionNode(value=mean_val)

        total_sum = sum(residuals)
        best_gain = 0.0
        best_feat = -1
        best_thresh = 0.0
        best_split_idx = -1

        n_feats = len(X[0])
        for feat in range(1, n_feats):  # skip constant intercept col 0
            pairs = sorted(((X[i][feat], residuals[i]) for i in range(n)), key=lambda p: p[0])
            left_sum = 0.0
            left_n = 0
            # Sample candidate thresholds for speed
            step = max(1, n // 16)
            for idx in range(0, n - 1):
                left_sum += pairs[idx][1]
                left_n += 1
                if (idx + 1) % step != 0 and idx != n - 2:
                    continue
                if pairs[idx][0] == pairs[idx + 1][0]:
                    continue
                right_n = n - left_n
                if left_n < 3 or right_n < 3:
                    continue
                right_sum = total_sum - left_sum
                gain = (left_sum ** 2) / left_n + (right_sum ** 2) / right_n - (total_sum ** 2) / n
                if gain > best_gain:
                    best_gain = gain
                    best_feat = feat
                    best_thresh = 0.5 * (pairs[idx][0] + pairs[idx + 1][0])
                    best_split_idx = 1

        if best_split_idx == -1:
            return _RegressionNode(value=mean_val)

        left_X, left_r, right_X, right_r = [], [], [], []
        for row, r in zip(X, residuals):
            if row[best_feat] <= best_thresh:
                left_X.append(row)
                left_r.append(r)
            else:
                right_X.append(row)
                right_r.append(r)

        return _RegressionNode(
            feat_idx=best_feat,
            threshold=best_thresh,
            left=self._build_tree(left_X, left_r, depth + 1),
            right=self._build_tree(right_X, right_r, depth + 1),
        )

    def _predict_tree(self, node: _RegressionNode, row: List[float]) -> float:
        while node.feat_idx != -1:
            node = node.left if row[node.feat_idx] <= node.threshold else node.right
        return node.value

    def fit(self, X: List[List[float]], y: List[float]) -> "GradientBoostedTreesRegressor":
        self.base_score = sum(y) / len(y)
        preds = [self.base_score] * len(y)
        self.trees = []
        for _ in range(self.n_estimators):
            residuals = [target - pred for target, pred in zip(y, preds)]
            tree = self._build_tree(X, residuals, 0)
            self.trees.append(tree)
            for i, row in enumerate(X):
                preds[i] += self.learning_rate * self._predict_tree(tree, row)
        return self

    def predict(self, X: List[List[float]]) -> List[float]:
        out = []
        for row in X:
            val = self.base_score + sum(self.learning_rate * self._predict_tree(t, row) for t in self.trees)
            out.append(max(0.0, val))
        return out


def evaluate_predictions(y_true: List[float], y_pred: List[float]) -> Dict[str, float]:
    """Compute MAE, RMSE, and R-squared."""
    n = len(y_true)
    mae = sum(abs(a - p) for a, p in zip(y_true, y_pred)) / n
    rmse = math.sqrt(sum((a - p) ** 2 for a, p in zip(y_true, y_pred)) / n)
    mean_y = sum(y_true) / n
    ss_tot = sum((a - mean_y) ** 2 for a in y_true)
    ss_res = sum((a - p) ** 2 for a, p in zip(y_true, y_pred))
    r2 = 1.0 - (ss_res / ss_tot) if ss_tot > 1e-9 else 0.0
    return {"mae": round(mae, 2), "rmse": round(rmse, 2), "r2": round(r2, 4)}


def train_and_compare_models(
    records: List[TrafficRecord],
    location: str,
    test_ratio: float = 0.2,
) -> Dict[str, Any]:
    """
    Chronologically split traffic features for `location`, train Ridge Regression
    and Gradient Boosted Trees, and compare against persistence baseline.
    """
    rows = engineer_chronological_features(records, location)
    split_idx = max(10, int(len(rows) * (1.0 - test_ratio)))
    if split_idx >= len(rows):
        split_idx = len(rows) - 1

    train_rows = rows[:split_idx]
    test_rows = rows[split_idx:]

    X_train = [r.features for r in train_rows]
    y_train = [r.target for r in train_rows]
    X_test = [r.features for r in test_rows]
    y_test = [r.target for r in test_rows]

    ridge = RidgeRegressor(alpha=10.0).fit(X_train, y_train)
    gbt = GradientBoostedTreesRegressor(n_estimators=45, learning_rate=0.12, max_depth=3).fit(X_train, y_train)

    ridge_preds = ridge.predict(X_test)
    gbt_preds = gbt.predict(X_test)
    # lag_24 is feature index 9
    baseline_preds = [row[9] for row in X_test]

    metrics = {
        "GradientBoostedTrees": evaluate_predictions(y_test, gbt_preds),
        "RidgeRegression": evaluate_predictions(y_test, ridge_preds),
        "Persistence24hBaseline": evaluate_predictions(y_test, baseline_preds),
    }

    best_model = min(
        ("GradientBoostedTrees", "RidgeRegression"),
        key=lambda name: metrics[name]["rmse"],
    )
    best_preds = gbt_preds if best_model == "GradientBoostedTrees" else ridge_preds

    comparison_rows = [
        {
            "timestamp": r.timestamp_iso,
            "location": location,
            "actual_volume": round(r.target, 1),
            "gbt_predicted": round(gp, 1),
            "ridge_predicted": round(rp, 1),
            "best_predicted": round(bp, 1),
            "abs_error": round(abs(r.target - bp), 1),
        }
        for r, gp, rp, bp in zip(test_rows, gbt_preds, ridge_preds, best_preds)
    ]

    return {
        "location": location,
        "split_info": {
            "train_samples": len(train_rows),
            "test_samples": len(test_rows),
            "train_end": train_rows[-1].timestamp_iso,
            "test_start": test_rows[0].timestamp_iso,
            "test_end": test_rows[-1].timestamp_iso,
        },
        "best_model": best_model,
        "metrics": metrics,
        "predictions": comparison_rows,
    }
