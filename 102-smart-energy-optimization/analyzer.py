"""
Consumption analytics: anomaly detection, configurable tariff cost estimation,
and practical energy-saving recommendations with explicit non-guarantee disclaimers.
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from typing import Any, Dict, List, Tuple

from data_processor import EnergyRecord

SAVINGS_DISCLAIMER = (
    "Note: Estimated cost reductions and energy savings are indicative projections "
    "based on historical consumption patterns and selected tariff assumptions. "
    "Actual savings depend on appliance efficiency, weather, occupancy, and tariff "
    "changes, and are NOT guaranteed."
)


@dataclass(frozen=True)
class TariffConfig:
    """Configurable electricity tariff structure."""

    currency: str = "$"
    mode: str = "tiered"  # "flat", "tiered", or "tou"
    flat_rate_per_kwh: float = 0.18
    standing_charge_per_month: float = 12.0
    peak_rate_per_kwh: float = 0.28
    off_peak_rate_per_kwh: float = 0.14
    tiers: Tuple[Tuple[float, float], ...] = field(
        default_factory=lambda: (
            (300.0, 0.14),   # First 300 kWh/month
            (600.0, 0.20),   # Next 300 kWh/month (up to 600)
            (float("inf"), 0.27),  # Above 600 kWh/month
        )
    )


def detect_unusual_consumption(
    daily_rows: List[Dict[str, Any]],
    z_threshold: float = 2.0,
    rolling_window: int = 7,
) -> List[Dict[str, Any]]:
    """
    Detect unusual daily electricity consumption using both:
      1. Global robust/standard Z-score & IQR fence.
      2. Rolling-baseline spike detection against preceding days.
    """
    if len(daily_rows) < 4:
        return []

    values = [float(r["total_kwh"]) for r in daily_rows]
    mean_val = statistics.mean(values)
    stdev_val = statistics.pstdev(values) or 1e-6

    sorted_vals = sorted(values)
    q1 = sorted_vals[len(sorted_vals) // 4]
    q3 = sorted_vals[(3 * len(sorted_vals)) // 4]
    iqr = max(q3 - q1, 1e-6)
    upper_fence = q3 + 1.5 * iqr

    anomalies: List[Dict[str, Any]] = []
    for idx, row in enumerate(daily_rows):
        val = float(row["total_kwh"])
        z_score = (val - mean_val) / stdev_val

        # Rolling baseline over previous `rolling_window` days (no lookahead)
        start_idx = max(0, idx - rolling_window)
        hist = values[start_idx:idx]
        rolling_avg = statistics.mean(hist) if len(hist) >= 3 else mean_val
        pct_above_baseline = ((val - rolling_avg) / max(rolling_avg, 1e-6)) * 100.0

        reasons = []
        if z_score >= z_threshold:
            reasons.append(f"Z-score {z_score:.2f} >= {z_threshold:.1f}")
        if val > upper_fence:
            reasons.append(f"Above IQR upper fence ({upper_fence:.2f} kWh)")
        if len(hist) >= 3 and pct_above_baseline >= 45.0:
            reasons.append(f"{pct_above_baseline:.1f}% above {len(hist)}-day rolling average")

        if reasons:
            severity = "High" if (z_score >= z_threshold + 1.0 or pct_above_baseline >= 75.0) else "Moderate"
            anomalies.append(
                {
                    "period": row["period"],
                    "consumption_kwh": round(val, 2),
                    "rolling_baseline_kwh": round(rolling_avg, 2),
                    "z_score": round(z_score, 2),
                    "pct_above_baseline": round(pct_above_baseline, 1),
                    "severity": severity,
                    "reasons": reasons,
                }
            )

    return anomalies


def _calculate_tiered_energy_cost(total_kwh: float, tiers: Tuple[Tuple[float, float], ...]) -> float:
    """Apply progressive slab pricing across cumulative monthly consumption."""
    remaining = max(0.0, total_kwh)
    prev_limit = 0.0
    cost = 0.0
    for limit, rate in tiers:
        if remaining <= 0:
            break
        slab_capacity = limit - prev_limit if math.isfinite(limit) else remaining
        used_in_slab = min(remaining, slab_capacity)
        cost += used_in_slab * rate
        remaining -= used_in_slab
        prev_limit = limit
    return cost


def estimate_electricity_costs(
    monthly_rows: List[Dict[str, Any]],
    tariff: TariffConfig,
) -> Dict[str, Any]:
    """Estimate monthly and total electricity bills under the configured tariff."""
    monthly_breakdown: List[Dict[str, Any]] = []
    total_energy_cost = 0.0
    total_standing = 0.0
    total_kwh = 0.0

    for row in monthly_rows:
        m_kwh = float(row["total_kwh"])
        peak_kwh = float(row.get("peak_kwh", 0.0))
        off_peak_kwh = float(row.get("off_peak_kwh", m_kwh - peak_kwh))

        if tariff.mode == "flat":
            energy_cost = m_kwh * tariff.flat_rate_per_kwh
        elif tariff.mode == "tou":
            energy_cost = (
                peak_kwh * tariff.peak_rate_per_kwh
                + off_peak_kwh * tariff.off_peak_rate_per_kwh
            )
        else:
            energy_cost = _calculate_tiered_energy_cost(m_kwh, tariff.tiers)

        standing = tariff.standing_charge_per_month
        bill = energy_cost + standing
        total_energy_cost += energy_cost
        total_standing += standing
        total_kwh += m_kwh

        monthly_breakdown.append(
            {
                "month": row["period"],
                "total_kwh": round(m_kwh, 2),
                "peak_kwh": round(peak_kwh, 2),
                "off_peak_kwh": round(off_peak_kwh, 2),
                "energy_cost": round(energy_cost, 2),
                "standing_charge": round(standing, 2),
                "total_bill": round(bill, 2),
                "effective_rate_per_kwh": round(bill / max(m_kwh, 1e-6), 4),
            }
        )

    return {
        "currency": tariff.currency,
        "tariff_mode": tariff.mode,
        "total_kwh": round(total_kwh, 2),
        "total_energy_cost": round(total_energy_cost, 2),
        "total_standing_charges": round(total_standing, 2),
        "total_estimated_cost": round(total_energy_cost + total_standing, 2),
        "monthly_breakdown": monthly_breakdown,
    }


def generate_recommendations(
    daily_rows: List[Dict[str, Any]],
    anomalies: List[Dict[str, Any]],
    cost_summary: Dict[str, Any],
    records: List[EnergyRecord],
) -> Dict[str, Any]:
    """
    Generate practical, evidence-backed energy-saving recommendations
    from observed consumption patterns, spikes, and peak load ratios.
    """
    recommendations: List[Dict[str, str]] = []
    total_kwh = max(cost_summary["total_kwh"], 1e-6)
    total_cost = cost_summary["total_estimated_cost"]
    currency = cost_summary["currency"]

    avg_daily = statistics.mean(r["total_kwh"] for r in daily_rows) if daily_rows else 0.0
    peak_kwh = sum(r.consumption_kwh for r in records if r.is_peak_hour)
    peak_share = (peak_kwh / total_kwh) * 100.0

    # 1. Spike investigation
    if anomalies:
        excess_kwh = sum(
            max(0.0, a["consumption_kwh"] - a["rolling_baseline_kwh"]) for a in anomalies
        )
        est_saving = total_cost * min(0.25, excess_kwh / total_kwh)
        recommendations.append(
            {
                "category": "Peak Spike Reduction",
                "priority": "High",
                "observation": (
                    f"Detected {len(anomalies)} unusual consumption day(s) averaging "
                    f"{statistics.mean(a['consumption_kwh'] for a in anomalies):.1f} kWh vs. "
                    f"overall daily average of {avg_daily:.1f} kWh."
                ),
                "action": (
                    "Audit high-draw appliances (HVAC, water heaters, space heaters, compressors) "
                    "on flagged dates and check for malfunctioning thermostats or left-on equipment."
                ),
                "indicative_savings": f"~{excess_kwh:.1f} kWh (~{currency}{est_saving:.2f}) if avoidable spikes are eliminated (not guaranteed).",
            }
        )

    # 2. Time-of-use load shifting
    if peak_share >= 25.0:
        shiftable_kwh = peak_kwh * 0.30
        recommendations.append(
            {
                "category": "Load Shifting (Peak Hours)",
                "priority": "High" if peak_share >= 40.0 else "Medium",
                "observation": f"{peak_share:.1f}% of measured usage occurred during peak hours.",
                "action": (
                    "Schedule dishwashers, laundry, EV charging, or batch processing outside "
                    "peak tariff windows (typically late afternoon/early evening)."
                ),
                "indicative_savings": f"Shifting ~30% of peak load ({shiftable_kwh:.1f} kWh) may reduce TOU bills (not guaranteed).",
            }
        )

    # 3. Weekday vs weekend baseload
    weekday_vals = [r.consumption_kwh for r in records if r.timestamp.weekday() < 5]
    weekend_vals = [r.consumption_kwh for r in records if r.timestamp.weekday() >= 5]
    if weekday_vals and weekend_vals:
        wd_avg = statistics.mean(weekday_vals)
        we_avg = statistics.mean(weekend_vals)
        if we_avg > wd_avg * 0.9:
            recommendations.append(
                {
                    "category": "Standby & Baseload Optimization",
                    "priority": "Medium",
                    "observation": (
                        f"Weekend/off-day average ({we_avg:.1f} kWh/day) remains close to "
                        f"weekday usage ({wd_avg:.1f} kWh/day), suggesting persistent standby load."
                    ),
                    "action": (
                        "Use smart power strips, verify HVAC setback schedules during unoccupied hours, "
                        "and power down idle workstations or lighting zones."
                    ),
                    "indicative_savings": "Typically 5%–10% indicative baseload reduction potential (not guaranteed).",
                }
            )

    # 4. General efficiency baseline advice
    recommendations.append(
        {
            "category": "Metering & Preventive Maintenance",
            "priority": "Low",
            "observation": f"Current dataset averages {avg_daily:.2f} kWh/day across {len(daily_rows)} day(s).",
            "action": (
                "Clean HVAC filters quarterly, set water heater thermostats to 50–55°C (120–130°F), "
                "and continue weekly meter monitoring to catch gradual drift early."
            ),
            "indicative_savings": "Supports sustained efficiency over time (savings vary and are not guaranteed).",
        }
    )

    return {
        "disclaimer": SAVINGS_DISCLAIMER,
        "peak_share_pct": round(peak_share, 2),
        "avg_daily_kwh": round(avg_daily, 2),
        "recommendations": recommendations,
    }
