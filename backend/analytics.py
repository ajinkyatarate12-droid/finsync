"""
backend/analytics.py - Pandas-Powered Financial Analytics Engine for FinSync.

Computes dashboard summary cards, Chart.js datasets, and multi-granularity
analytics (daily, weekly, monthly, yearly, merchant, account, and payment method)
while strictly isolating each user's data and excluding failed/transfer double-counts.
"""

import json
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import pandas as pd
from flask import Blueprint, render_template, request
from flask_login import current_user, login_required

from backend.budgets import get_budget_summaries
from backend.transactions import UPI_PLATFORMS
from database import BankAccount, Transaction, format_inr, rupees_to_paise, utc_now

analytics_bp = Blueprint("analytics", __name__)


def transactions_to_dataframe(txns: List[Transaction]) -> pd.DataFrame:
    """Convert SQLAlchemy Transaction objects into a clean Pandas DataFrame."""
    if not txns:
        return pd.DataFrame(
            columns=[
                "id", "amount", "amount_paise", "type", "merchant", "category",
                "payment_method", "account_name", "date", "status", "source",
            ]
        )

    rows = []
    for t in txns:
        rows.append(
            {
                "id": t.id,
                "amount": round(t.amount_paise / 100.0, 2),
                "amount_paise": t.amount_paise,
                "type": t.transaction_type,
                "merchant": t.merchant,
                "category": t.category,
                "payment_method": t.payment_method,
                "account_name": t.account.account_nickname if t.account else "Unassigned",
                "date": pd.Timestamp(t.transaction_date),
                "status": t.status,
                "source": t.source,
            }
        )
    return pd.DataFrame(rows)


def detect_recurring_transactions(txns: List[Transaction]) -> List[Dict[str, Any]]:
    """
    Detect likely recurring payments (e.g., subscriptions or utilities) where
    the same merchant appears >= 2 times with similar amounts (>= 7 days apart).
    """
    debits = [
        t for t in txns
        if t.transaction_type == "debit" and t.status == "completed"
    ]
    by_merchant: Dict[str, List[Transaction]] = {}
    for t in debits:
        key = t.merchant.strip().lower()
        by_merchant.setdefault(key, []).append(t)

    recurring = []
    for _, items in by_merchant.items():
        if len(items) < 2:
            continue
        items_sorted = sorted(items, key=lambda x: x.transaction_date)
        amounts = [x.amount_paise for x in items_sorted]
        avg_amt = sum(amounts) / len(amounts)
        if avg_amt <= 0:
            continue
        # Check if amounts stay within 15% and occur across different days
        span_days = (items_sorted[-1].transaction_date - items_sorted[0].transaction_date).days
        consistent_amount = all(abs(a - avg_amt) <= avg_amt * 0.15 for a in amounts)
        if consistent_amount and span_days >= 7:
            recurring.append(
                {
                    "merchant": items_sorted[-1].merchant,
                    "category": items_sorted[-1].category,
                    "count": len(items_sorted),
                    "avg_amount_paise": int(avg_amt),
                    "avg_amount_formatted": format_inr(int(avg_amt)),
                    "last_date": items_sorted[-1].transaction_date.strftime("%d %b %Y"),
                }
            )
    return sorted(recurring, key=lambda x: x["avg_amount_paise"], reverse=True)


def compute_dashboard_data(user_id: int) -> Dict[str, Any]:
    """Compute live summary metrics and 6 Chart.js datasets for the main dashboard."""
    now = utc_now()
    accounts = BankAccount.query.filter_by(user_id=user_id).all()
    all_txns = (
        Transaction.query.filter_by(user_id=user_id)
        .order_by(Transaction.transaction_date.desc())
        .all()
    )

    completed_txns = [t for t in all_txns if t.status == "completed"]

    # Total recorded balance = sum(opening balances) + credits + refunds - debits
    # Note: internal 'transfer' transactions move money between own accounts and cancel out!
    opening_sum_paise = sum(a.opening_balance_paise for a in accounts)
    total_income_paise = sum(
        t.amount_paise for t in completed_txns if t.transaction_type in ("credit", "refund")
    )
    total_expense_paise = sum(
        t.amount_paise for t in completed_txns if t.transaction_type == "debit"
    )
    total_recorded_balance_paise = opening_sum_paise + total_income_paise - total_expense_paise
    net_cash_flow_paise = total_income_paise - total_expense_paise

    # Current month spending & remaining budget
    monthly_spending_paise = sum(
        t.amount_paise
        for t in completed_txns
        if t.transaction_type == "debit"
        and t.transaction_date.year == now.year
        and t.transaction_date.month == now.month
    )

    budgets = get_budget_summaries(user_id, now.month, now.year)
    overall_budget = next((b for b in budgets if b["category"] == "Overall"), None)
    if overall_budget:
        remaining_budget_paise = overall_budget["remaining_paise"]
        has_budget = True
    elif budgets:
        # Sum category budgets if no Overall budget was explicitly set
        total_b = sum(b["budget_paise"] for b in budgets)
        remaining_budget_paise = total_b - monthly_spending_paise
        has_budget = True
    else:
        remaining_budget_paise = 0
        has_budget = False

    df = transactions_to_dataframe(completed_txns)

    # 1 & 5. Monthly Income vs Expenses & Monthly Savings Trends (last 6 months)
    month_labels: List[str] = []
    month_keys: List[str] = []
    for offset in range(5, -1, -1):
        ref = (now.replace(day=1) - timedelta(days=offset * 28)).replace(day=1)
        # Ensure unique ordered YYYY-MM buckets
        key = ref.strftime("%Y-%m")
        if key not in month_keys:
            month_keys.append(key)
            month_labels.append(ref.strftime("%b %Y"))
    # Exact 6-month calendar sequence
    month_keys = []
    month_labels = []
    y, m = now.year, now.month
    for _ in range(6):
        month_keys.append(f"{y:04d}-{m:02d}")
        month_labels.append(datetime(y, m, 1).strftime("%b %Y"))
        m -= 1
        if m == 0:
            m = 12
            y -= 1
    month_keys.reverse()
    month_labels.reverse()

    monthly_income_series = [0.0] * len(month_keys)
    monthly_expense_series = [0.0] * len(month_keys)
    monthly_savings_series = [0.0] * len(month_keys)

    if not df.empty:
        df["ym"] = df["date"].dt.strftime("%Y-%m")
        for idx, ym in enumerate(month_keys):
            sub = df[df["ym"] == ym]
            inc = float(sub[sub["type"].isin(["credit", "refund"])]["amount"].sum())
            exp = float(sub[sub["type"] == "debit"]["amount"].sum())
            monthly_income_series[idx] = round(inc, 2)
            monthly_expense_series[idx] = round(exp, 2)
            monthly_savings_series[idx] = round(inc - exp, 2)

    # 2. Category-wise Expense Distribution
    cat_labels: List[str] = []
    cat_values: List[float] = []
    if not df.empty:
        exp_df = df[df["type"] == "debit"]
        if not exp_df.empty:
            grouped = exp_df.groupby("category")["amount"].sum().sort_values(ascending=False)
            cat_labels = list(grouped.index)
            cat_values = [round(float(v), 2) for v in grouped.values]

    # 3. Weekly Spending Trends (last 6 weeks)
    weekly_labels: List[str] = []
    weekly_values: List[float] = []
    for w in range(5, -1, -1):
        week_end = now - timedelta(days=w * 7)
        week_start = week_end - timedelta(days=6)
        weekly_labels.append(f"{week_start.strftime('%d %b')}")
        if not df.empty:
            mask = (
                (df["type"] == "debit")
                & (df["date"] >= pd.Timestamp(week_start.replace(hour=0, minute=0, second=0)))
                & (df["date"] <= pd.Timestamp(week_end.replace(hour=23, minute=59, second=59)))
            )
            weekly_values.append(round(float(df.loc[mask, "amount"].sum()), 2))
        else:
            weekly_values.append(0.0)

    # 4. UPI vs Bank/Card/Cash Payment Comparison
    upi_total = 0.0
    bank_transfer_total = 0.0
    card_total = 0.0
    cash_total = 0.0
    if not df.empty:
        exp_df = df[df["type"] == "debit"]
        upi_total = round(float(exp_df[exp_df["payment_method"].isin(UPI_PLATFORMS)]["amount"].sum()), 2)
        bank_transfer_total = round(float(exp_df[exp_df["payment_method"] == "Bank Transfer"]["amount"].sum()), 2)
        card_total = round(float(exp_df[exp_df["payment_method"].isin(["Debit Card", "Credit Card"])]["amount"].sum()), 2)
        cash_total = round(float(exp_df[exp_df["payment_method"] == "Cash"]["amount"].sum()), 2)

    # 6. Daily Transaction Activity (last 14 days)
    daily_labels: List[str] = []
    daily_amounts: List[float] = []
    daily_counts: List[int] = []
    for d in range(13, -1, -1):
        day = (now - timedelta(days=d)).date()
        daily_labels.append(day.strftime("%d %b"))
        if not df.empty:
            day_df = df[df["date"].dt.date == day]
            daily_amounts.append(round(float(day_df[day_df["type"] == "debit"]["amount"].sum()), 2))
            daily_counts.append(int(len(day_df)))
        else:
            daily_amounts.append(0.0)
            daily_counts.append(0)

    charts_payload = {
        "monthly": {
            "labels": month_labels,
            "income": monthly_income_series,
            "expenses": monthly_expense_series,
            "savings": monthly_savings_series,
        },
        "categories": {
            "labels": cat_labels,
            "values": cat_values,
        },
        "weekly": {
            "labels": weekly_labels,
            "values": weekly_values,
        },
        "payment_split": {
            "labels": ["UPI Apps", "Bank Transfer", "Cards", "Cash"],
            "values": [upi_total, bank_transfer_total, card_total, cash_total],
        },
        "daily": {
            "labels": daily_labels,
            "amounts": daily_amounts,
            "counts": daily_counts,
        },
    }

    return {
        "summary": {
            "total_recorded_balance": format_inr(total_recorded_balance_paise),
            "total_income": format_inr(total_income_paise),
            "total_expenses": format_inr(total_expense_paise),
            "net_cash_flow": format_inr(net_cash_flow_paise),
            "net_cash_flow_positive": net_cash_flow_paise >= 0,
            "monthly_spending": format_inr(monthly_spending_paise),
            "remaining_budget": format_inr(remaining_budget_paise) if has_budget else "No Budget Set",
            "has_budget": has_budget,
            "remaining_budget_positive": remaining_budget_paise >= 0,
            "account_count": len(accounts),
            "txn_count": len(all_txns),
        },
        "recent_transactions": all_txns[:8],
        "charts_json": json.dumps(charts_payload),
        "has_data": len(all_txns) > 0,
    }


def compute_full_analytics(
    user_id: int,
    start_date_str: Optional[str] = None,
    end_date_str: Optional[str] = None,
) -> Dict[str, Any]:
    """Compute Pandas analytics over an optional date range."""
    query = Transaction.query.filter_by(user_id=user_id, status="completed")

    start_dt = None
    end_dt = None
    if start_date_str:
        try:
            start_dt = datetime.strptime(start_date_str, "%Y-%m-%d")
            query = query.filter(Transaction.transaction_date >= start_dt)
        except ValueError:
            pass
    if end_date_str:
        try:
            end_dt = datetime.strptime(end_date_str, "%Y-%m-%d").replace(hour=23, minute=59, second=59)
            query = query.filter(Transaction.transaction_date <= end_dt)
        except ValueError:
            pass

    txns = query.order_by(Transaction.transaction_date.desc()).all()
    df = transactions_to_dataframe(txns)

    debits_df = df[df["type"] == "debit"] if not df.empty else df
    credits_df = df[df["type"].isin(["credit", "refund"])] if not df.empty else df

    total_spent_paise = int(debits_df["amount_paise"].sum()) if not debits_df.empty else 0
    total_income_paise = int(credits_df["amount_paise"].sum()) if not credits_df.empty else 0

    # Average daily expenses across active day span
    avg_daily_paise = 0
    highest_category = "N/A"
    highest_category_amount = format_inr(0)

    if not debits_df.empty:
        span_days = max(1, (debits_df["date"].max() - debits_df["date"].min()).days + 1)
        avg_daily_paise = int(total_spent_paise / span_days)
        cat_series = debits_df.groupby("category")["amount_paise"].sum().sort_values(ascending=False)
        if not cat_series.empty:
            highest_category = str(cat_series.index[0])
            highest_category_amount = format_inr(int(cat_series.iloc[0]))

    # Month-over-month change (current month vs previous month across all user completed debits)
    now = utc_now()
    cur_ym = now.strftime("%Y-%m")
    prev_month_dt = now.replace(day=1) - timedelta(days=1)
    prev_ym = prev_month_dt.strftime("%Y-%m")

    mom_change_pct = None
    if not debits_df.empty:
        temp = debits_df.copy()
        temp["ym"] = temp["date"].dt.strftime("%Y-%m")
        cur_sum = int(temp[temp["ym"] == cur_ym]["amount_paise"].sum())
        prev_sum = int(temp[temp["ym"] == prev_ym]["amount_paise"].sum())
        if prev_sum > 0:
            mom_change_pct = round(((cur_sum - prev_sum) / prev_sum) * 100, 1)

    # Granular breakdowns
    def _group_table(frame: pd.DataFrame, col: str, top_n: int = 10) -> List[Dict[str, Any]]:
        if frame.empty:
            return []
        grp = (
            frame.groupby(col)
            .agg(total_paise=("amount_paise", "sum"), count=("id", "count"))
            .sort_values("total_paise", ascending=False)
            .head(top_n)
        )
        return [
            {
                "label": str(idx),
                "total_paise": int(row["total_paise"]),
                "total_formatted": format_inr(int(row["total_paise"])),
                "count": int(row["count"]),
            }
            for idx, row in grp.iterrows()
        ]

    category_breakdown = _group_table(debits_df, "category", 15)
    merchant_breakdown = _group_table(debits_df, "merchant", 10)
    account_breakdown = _group_table(debits_df, "account_name", 10)
    method_breakdown = _group_table(debits_df, "payment_method", 10)

    # Time series: Daily, Weekly, Monthly, Yearly
    daily_series = {"labels": [], "values": []}
    weekly_series = {"labels": [], "values": []}
    monthly_series = {"labels": [], "income": [], "expenses": []}
    yearly_series = {"labels": [], "values": []}

    if not df.empty:
        if not debits_df.empty:
            d_grp = debits_df.groupby(debits_df["date"].dt.strftime("%Y-%m-%d"))["amount"].sum().tail(30)
            daily_series = {"labels": list(d_grp.index), "values": [round(float(v), 2) for v in d_grp.values]}

            w_grp = debits_df.groupby(debits_df["date"].dt.strftime("%Y-W%W"))["amount"].sum().tail(12)
            weekly_series = {"labels": list(w_grp.index), "values": [round(float(v), 2) for v in w_grp.values]}

            y_grp = debits_df.groupby(debits_df["date"].dt.strftime("%Y"))["amount"].sum()
            yearly_series = {"labels": list(y_grp.index), "values": [round(float(v), 2) for v in y_grp.values]}

        df_m = df.copy()
        df_m["ym"] = df_m["date"].dt.strftime("%Y-%m")
        all_yms = sorted(df_m["ym"].unique())[-12:]
        monthly_series["labels"] = all_yms
        monthly_series["income"] = [
            round(float(df_m[(df_m["ym"] == ym) & (df_m["type"].isin(["credit", "refund"]))]["amount"].sum()), 2)
            for ym in all_yms
        ]
        monthly_series["expenses"] = [
            round(float(df_m[(df_m["ym"] == ym) & (df_m["type"] == "debit")]["amount"].sum()), 2)
            for ym in all_yms
        ]

    recurring = detect_recurring_transactions(txns)

    charts_payload = {
        "daily": daily_series,
        "weekly": weekly_series,
        "monthly": monthly_series,
        "yearly": yearly_series,
        "categories": {
            "labels": [c["label"] for c in category_breakdown],
            "values": [round(c["total_paise"] / 100, 2) for c in category_breakdown],
        },
        "methods": {
            "labels": [m["label"] for m in method_breakdown],
            "values": [round(m["total_paise"] / 100, 2) for m in method_breakdown],
        },
    }

    return {
        "has_data": len(txns) > 0,
        "total_spent": format_inr(total_spent_paise),
        "total_income": format_inr(total_income_paise),
        "avg_daily_expense": format_inr(avg_daily_paise),
        "highest_category": highest_category,
        "highest_category_amount": highest_category_amount,
        "mom_change_pct": mom_change_pct,
        "category_breakdown": category_breakdown,
        "merchant_breakdown": merchant_breakdown,
        "account_breakdown": account_breakdown,
        "method_breakdown": method_breakdown,
        "recurring": recurring,
        "charts_json": json.dumps(charts_payload),
    }


@analytics_bp.route("/analytics")
@login_required
def analytics_page():
    start_date = (request.args.get("start_date") or "").strip()
    end_date = (request.args.get("end_date") or "").strip()

    data = compute_full_analytics(current_user.id, start_date, end_date)
    return render_template(
        "analytics.html",
        data=data,
        start_date=start_date,
        end_date=end_date,
    )
