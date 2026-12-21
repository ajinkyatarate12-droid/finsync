"""
backend/assistant.py - Local Python AI Financial Assistant for FinSync.

Answers natural-language financial questions strictly from the authenticated
user's SQLAlchemy database records. Never sends private financial records to
external AI services.
"""

from datetime import timedelta
from typing import Dict, List

from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required

from backend.analytics import compute_dashboard_data, detect_recurring_transactions
from backend.budgets import get_budget_summaries
from backend.categorizer import EXPENSE_CATEGORIES
from backend.insights import generate_smart_insights
from backend.savings import get_savings_summaries
from backend.splits import get_pending_splits_overview
from backend.subscriptions import get_subscription_summary
from database import Transaction, format_inr, utc_now

assistant_bp = Blueprint("assistant", __name__)


def answer_financial_query(user_id: int, question: str) -> Dict[str, str]:
    """Process a user's question locally using database queries and rule-based NLP."""
    q = (question or "").strip().lower()
    if not q:
        return {
            "reply": "Ask me about your spending summary, categories, budgets, monthly comparison, recurring expenses, savings goals, or split balances."
        }

    now = utc_now()
    dash = compute_dashboard_data(user_id)
    summary = dash["summary"]

    if not dash["has_data"] and not any(w in q for w in ("goal", "saving", "split", "owe", "subscription")):
        return {
            "reply": "You do not have any recorded transactions yet. Add a transaction, use Smart Import, or load synthetic demo data from the Overview page."
        }

    # 1. Category-specific query (e.g. "how much did I spend on food?")
    for cat in EXPENSE_CATEGORIES:
        cat_keywords = [cat.lower()] + [w for w in cat.lower().split() if w not in ("and", "others")]
        if any(kw in q for kw in cat_keywords):
            txns = Transaction.query.filter_by(
                user_id=user_id, transaction_type="debit", status="completed", category=cat
            ).all()
            total_paise = sum(t.amount_paise for t in txns)
            month_paise = sum(
                t.amount_paise
                for t in txns
                if t.transaction_date.year == now.year and t.transaction_date.month == now.month
            )
            return {
                "reply": (
                    f"In **{cat}**, you spent **{format_inr(month_paise)}** this month "
                    f"and **{format_inr(total_paise)}** overall across {len(txns)} completed transaction(s)."
                )
            }

    # 2. Budget status query
    if any(k in q for k in ("budget", "limit", "remaining")):
        budgets = get_budget_summaries(user_id, now.month, now.year)
        if not budgets:
            return {"reply": "You have not set any budgets for this month yet. Visit the Budgets page to create one."}
        lines = [
            f"• {b['category']}: spent {b['spent_formatted']} of {b['budget_formatted']} ({b['utilization_pct']}% used, {b['remaining_formatted']} remaining)"
            for b in budgets[:5]
        ]
        return {"reply": f"Here is your {now.strftime('%B %Y')} budget status:\n" + "\n".join(lines)}

    # 3. Monthly comparison query
    if any(k in q for k in ("compare", "last month", "previous month", "month over month", "trend")):
        txns = Transaction.query.filter_by(user_id=user_id, transaction_type="debit", status="completed").all()
        cur_ym = now.strftime("%Y-%m")
        prev_ym = (now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        cur_sum = sum(t.amount_paise for t in txns if t.transaction_date.strftime("%Y-%m") == cur_ym)
        prev_sum = sum(t.amount_paise for t in txns if t.transaction_date.strftime("%Y-%m") == prev_ym)
        if prev_sum == 0:
            return {
                "reply": f"This month's spending is **{format_inr(cur_sum)}**. There are no recorded expenses in {prev_ym} to compare against."
            }
        diff_pct = ((cur_sum - prev_sum) / prev_sum) * 100
        direction = "higher" if diff_pct >= 0 else "lower"
        return {
            "reply": (
                f"This month you spent **{format_inr(cur_sum)}** compared to **{format_inr(prev_sum)}** last month "
                f"({abs(diff_pct):.1f}% {direction})."
            )
        }

    # 4. Recurring / Subscriptions query
    if any(k in q for k in ("recurring", "subscription", "renewal", "netflix", "spotify")):
        sub_sum = get_subscription_summary(user_id)
        txns = Transaction.query.filter_by(user_id=user_id, status="completed").all()
        detected = detect_recurring_transactions(txns)
        parts: List[str] = []
        if sub_sum["active_count"] > 0:
            parts.append(
                f"You have **{sub_sum['active_count']} active subscription(s)** costing **{sub_sum['monthly_total_formatted']}/month** ({sub_sum['annual_total_formatted']}/year)."
            )
        if detected:
            names = ", ".join(f"{d['merchant']} ({d['avg_amount_formatted']})" for d in detected[:4])
            parts.append(f"Detected recurring payments: {names}.")
        if not parts:
            return {"reply": "No confirmed subscriptions or recurring payments were detected yet."}
        return {"reply": " ".join(parts)}

    # 5. Forecast / Unusual spending query
    if any(k in q for k in ("predict", "forecast", "next month", "unusual", "anomaly", "outlier")):
        ins = generate_smart_insights(user_id)
        fc = ins["forecast"]
        anom = ins["anomalies"]
        fc_msg = (
            f"Estimated next-month spending: **{fc['estimated_next_month']}** ({fc['method']}; {fc['confidence']} confidence)."
            if fc["available"]
            else fc["note"]
        )
        anom_msg = (
            f" {len(anom['items'])} unusual transaction(s) flagged (e.g., {anom['items'][0]['merchant']} for {anom['items'][0]['amount']})."
            if anom["available"] and anom["items"]
            else f" {anom['note']}"
        )
        return {"reply": fc_msg + anom_msg}

    # 6. Savings goals query
    if any(k in q for k in ("saving", "goal", "target")):
        goals = get_savings_summaries(user_id)
        if not goals:
            return {"reply": "You have no savings goals yet. Open Savings Goals to create your first target."}
        lines = [
            f"• {g['goal'].name}: {g['current_formatted']} / {g['target_formatted']} ({g['progress_pct']}%)"
            for g in goals[:4]
        ]
        return {"reply": "Your savings goals:\n" + "\n".join(lines)}

    # 7. Split expenses query
    if any(k in q for k in ("split", "owe", "group", "friend")):
        sp = get_pending_splits_overview(user_id)
        if sp["pending_count"] == 0:
            return {"reply": "All your split expense groups are settled up (0 pending settlements)."}
        lines = [f"• {it['group_name']}: {it['from_name']} owes {it['to_name']} {it['amount_formatted']}" for it in sp["items"]]
        return {"reply": f"Pending split settlements ({sp['pending_total_formatted']} total):\n" + "\n".join(lines)}

    # 8. Top merchants / category analysis
    if any(k in q for k in ("top", "highest", "merchant", "where", "category")):
        txns = Transaction.query.filter_by(user_id=user_id, transaction_type="debit", status="completed").all()
        by_cat: Dict[str, int] = {}
        by_merch: Dict[str, int] = {}
        for t in txns:
            by_cat[t.category] = by_cat.get(t.category, 0) + t.amount_paise
            by_merch[t.merchant] = by_merch.get(t.merchant, 0) + t.amount_paise
        top_cat = max(by_cat.items(), key=lambda x: x[1]) if by_cat else ("N/A", 0)
        top_merch = max(by_merch.items(), key=lambda x: x[1]) if by_merch else ("N/A", 0)
        return {
            "reply": (
                f"Your highest spending category is **{top_cat[0]}** ({format_inr(top_cat[1])}), "
                f"and your top merchant is **{top_merch[0]}** ({format_inr(top_merch[1])})."
            )
        }

    # 9. General summary / balance fallback
    return {
        "reply": (
            f"Summary across {summary['account_count']} account(s): "
            f"Recorded Balance **{summary['total_recorded_balance']}**, "
            f"Total Income **{summary['total_income']}**, "
            f"Total Expenses **{summary['total_expenses']}**, "
            f"This Month's Spending **{summary['monthly_spending']}**, "
            f"Remaining Budget **{summary['remaining_budget']}**."
        )
    }


@assistant_bp.route("/assistant/ask", methods=["POST"])
@login_required
def ask_assistant():
    payload = request.get_json(silent=True) or {}
    question = str(payload.get("question") or "").strip()
    return jsonify(answer_financial_query(current_user.id, question))
