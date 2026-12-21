"""
backend/insights.py - Predictive Analytics & Smart Financial Insights Engine.

Provides:
1. Monthly expense forecasting via Scikit-learn LinearRegression (strictly when
   >= 2 months of historical debit data exist, with confidence & limitation notes).
2. Unusual transaction detection via Scikit-learn IsolationForest (when >= 8
   completed debit transactions exist).
3. Rule-based spending trend, budget alert, and recurring payment insights.
"""

import json
from datetime import timedelta
from typing import Any, Dict, List

import numpy as np
from flask import Blueprint, render_template
from flask_login import current_user, login_required

from backend.analytics import detect_recurring_transactions, transactions_to_dataframe
from backend.budgets import get_budget_summaries
from database import Transaction, format_inr, utc_now

insights_bp = Blueprint("insights", __name__)


def detect_unusual_transactions_iforest(debits_df) -> Dict[str, Any]:
    """
    Use Scikit-learn IsolationForest on completed debit transactions when at least
    8 debits exist. Never fabricates anomalies on tiny datasets.
    """
    if debits_df is None or len(debits_df) < 8:
        count = 0 if debits_df is None else len(debits_df)
        return {
            "available": False,
            "items": [],
            "note": f"Need at least 8 completed debit transactions for Isolation Forest (currently {count}).",
        }

    try:
        from sklearn.ensemble import IsolationForest

        work = debits_df.copy()
        work["dow"] = work["date"].dt.day_of_week.astype(float)
        work["hour"] = work["date"].dt.hour.astype(float)
        cat_freq = work["category"].value_counts().to_dict()
        work["cat_freq"] = work["category"].map(cat_freq).astype(float)

        features = work[["amount_paise", "dow", "hour", "cat_freq"]].values.astype(float)
        model = IsolationForest(contamination=0.12, random_state=42)
        preds = model.fit_predict(features)
        scores = model.decision_function(features)

        median_paise = float(work["amount_paise"].median())
        anomalies = []
        for idx, pred in enumerate(preds):
            if pred == -1:
                row = work.iloc[idx]
                amt = int(row["amount_paise"])
                # Only surface high-value or notably atypical debits
                reason = (
                    f"{amt / max(median_paise, 1):.1f}x your median expense"
                    if amt > median_paise
                    else "Unusual amount/timing pattern"
                )
                anomalies.append(
                    {
                        "id": int(row["id"]),
                        "date": row["date"].strftime("%d %b %Y"),
                        "merchant": str(row["merchant"]),
                        "category": str(row["category"]),
                        "amount_paise": amt,
                        "amount": format_inr(amt),
                        "score": round(float(scores[idx]), 3),
                        "reason": reason,
                    }
                )

        anomalies.sort(key=lambda x: x["amount_paise"], reverse=True)
        return {
            "available": True,
            "items": anomalies[:6],
            "analyzed_count": len(work),
            "note": f"Analyzed {len(work)} debit transactions using Scikit-learn Isolation Forest.",
        }
    except Exception:
        return {
            "available": False,
            "items": [],
            "note": "Isolation Forest analysis unavailable for current records.",
        }


def generate_smart_insights(user_id: int) -> Dict[str, Any]:
    """Generate predictive analytics (LinearRegression + IsolationForest) and rule insights."""
    now = utc_now()
    txns = (
        Transaction.query.filter_by(user_id=user_id, status="completed")
        .order_by(Transaction.transaction_date.desc())
        .all()
    )

    insights: List[Dict[str, str]] = []
    forecast: Dict[str, Any] = {
        "available": False,
        "estimated_next_month": None,
        "estimated_paise": 0,
        "confidence": "Insufficient Data",
        "method": "Scikit-learn Linear Regression",
        "note": "Add debit transactions across at least 2 distinct months to enable forecasting (no fabricated estimates).",
        "history_labels": [],
        "history_values": [],
        "next_month_label": "",
    }
    anomalies: Dict[str, Any] = {
        "available": False,
        "items": [],
        "note": "Need at least 8 completed debit transactions for Isolation Forest anomaly detection.",
    }

    if not txns:
        return {
            "insights": insights,
            "recurring": [],
            "forecast": forecast,
            "anomalies": anomalies,
            "chart_json": json.dumps({"labels": [], "actual": [], "predicted": []}),
            "has_data": False,
        }

    df = transactions_to_dataframe(txns)
    debits = df[df["type"] == "debit"].copy()

    cur_ym = now.strftime("%Y-%m")
    prev_ym = (now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")

    if not debits.empty:
        debits["ym"] = debits["date"].dt.strftime("%Y-%m")
        cur_debits = debits[debits["ym"] == cur_ym]
        prev_debits = debits[debits["ym"] == prev_ym]

        cur_total = int(cur_debits["amount_paise"].sum())
        prev_total = int(prev_debits["amount_paise"].sum())

        if prev_total > 0 and cur_total > 0:
            diff_pct = ((cur_total - prev_total) / prev_total) * 100
            if diff_pct >= 10:
                insights.append(
                    {
                        "type": "warning",
                        "title": "Overall Spending Increase",
                        "message": f"Your overall spending this month is {diff_pct:.1f}% higher than last month ({format_inr(cur_total)} vs {format_inr(prev_total)}).",
                    }
                )
            elif diff_pct <= -10:
                insights.append(
                    {
                        "type": "success",
                        "title": "Spending Reduction",
                        "message": f"Your spending dropped by {abs(diff_pct):.1f}% compared with last month.",
                    }
                )

        if not cur_debits.empty and not prev_debits.empty:
            cur_cats = cur_debits.groupby("category")["amount_paise"].sum()
            prev_cats = prev_debits.groupby("category")["amount_paise"].sum()
            for cat, cur_amt in cur_cats.items():
                prev_amt = int(prev_cats.get(cat, 0))
                if prev_amt > 0:
                    cat_change = ((int(cur_amt) - prev_amt) / prev_amt) * 100
                    if cat_change >= 15:
                        insights.append(
                            {
                                "type": "warning",
                                "title": f"{cat} Trend",
                                "message": f"Your {cat.lower()} expenses increased by {cat_change:.0f}% compared with last month.",
                            }
                        )

        if not cur_debits.empty:
            top_cat = cur_debits.groupby("category")["amount_paise"].sum().sort_values(ascending=False)
            insights.append(
                {
                    "type": "info",
                    "title": "Top Expense Category",
                    "message": f"{top_cat.index[0]} is your highest expense category this month at {format_inr(int(top_cat.iloc[0]))}.",
                }
            )

    budgets = get_budget_summaries(user_id, now.month, now.year)
    for b in budgets:
        if b["utilization_pct"] >= 100:
            insights.append(
                {
                    "type": "danger",
                    "title": f"{b['category']} Budget Exceeded",
                    "message": f"You have used {b['utilization_pct']:.0f}% of your {b['category']} budget ({b['spent_formatted']} of {b['budget_formatted']}).",
                }
            )
        elif b["utilization_pct"] >= 80:
            insights.append(
                {
                    "type": "warning",
                    "title": f"{b['category']} Budget Alert",
                    "message": f"You have used {b['utilization_pct']:.0f}% of your {b['category']} budget.",
                }
            )

    recurring = detect_recurring_transactions(txns)
    if recurring:
        insights.append(
            {
                "type": "info",
                "title": "Recurring Payments Detected",
                "message": f"{len(recurring)} recurring payment(s) detected (e.g., {recurring[0]['merchant']}).",
            }
        )

    # Isolation Forest anomaly detection
    anomalies = detect_unusual_transactions_iforest(debits if not debits.empty else None)

    # Linear Regression Monthly Expense Forecasting
    chart_payload = {"labels": [], "actual": [], "predicted": []}
    if not debits.empty:
        monthly_totals = (
            debits.groupby(debits["date"].dt.strftime("%Y-%m"))["amount_paise"]
            .sum()
            .sort_index()
        )
        labels = list(monthly_totals.index)
        actual_vals = [round(int(v) / 100.0, 2) for v in monthly_totals.values]

        if len(monthly_totals) >= 2:
            from sklearn.linear_model import LinearRegression

            x = np.arange(len(monthly_totals)).reshape(-1, 1)
            y = monthly_totals.values.astype(float)
            model = LinearRegression()
            model.fit(x, y)
            pred_paise = max(0, int(model.predict([[len(monthly_totals)]])[0]))

            next_month_dt = (now.replace(day=28) + timedelta(days=4)).replace(day=1)
            next_label = next_month_dt.strftime("%Y-%m") + " (Est.)"

            confidence = "Moderate" if len(monthly_totals) >= 4 else "Low (limited months)"
            forecast = {
                "available": True,
                "estimated_next_month": format_inr(pred_paise),
                "estimated_paise": pred_paise,
                "months_analyzed": len(monthly_totals),
                "confidence": confidence,
                "method": "Scikit-learn Linear Regression (Estimate)",
                "note": (
                    f"Estimate based on {len(monthly_totals)} month(s) of debit totals. "
                    "Limitation: Linear regression assumes a steady monthly trend and cannot foresee one-off purchases."
                ),
                "history_labels": labels,
                "history_values": actual_vals,
                "next_month_label": next_label,
            }
            chart_payload = {
                "labels": labels + [next_label],
                "actual": actual_vals + [None],
                "predicted": [None] * (len(actual_vals) - 1)
                + [actual_vals[-1], round(pred_paise / 100.0, 2)],
            }
        else:
            chart_payload = {
                "labels": labels,
                "actual": actual_vals,
                "predicted": [None] * len(actual_vals),
            }

    return {
        "insights": insights,
        "recurring": recurring,
        "forecast": forecast,
        "anomalies": anomalies,
        "chart_json": json.dumps(chart_payload),
        "has_data": True,
    }


@insights_bp.route("/insights")
@login_required
def insights_page():
    data = generate_smart_insights(current_user.id)
    return render_template("insights.html", data=data)
