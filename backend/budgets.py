"""
backend/budgets.py - Monthly Budget Management and Utilization Tracking.

Supports an overall monthly budget plus category-wise budgets with
color-coded utilization progress bars (green < 65%, amber 65-89%, red >= 90%).
"""

from datetime import datetime
from typing import Dict, List

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from backend.categorizer import EXPENSE_CATEGORIES
from database import Budget, Transaction, db, format_inr, rupees_to_paise, utc_now

budgets_bp = Blueprint("budgets", __name__)

BUDGET_CHOICES: List[str] = ["Overall"] + EXPENSE_CATEGORIES


def get_budget_summaries(user_id: int, month: int, year: int) -> List[Dict]:
    """Compute spent, remaining, utilization %, and visual status for each budget."""
    budgets = (
        Budget.query.filter_by(user_id=user_id, month=month, year=year)
        .order_by(Budget.category.asc())
        .all()
    )
    if not budgets:
        return []

    month_start = datetime(year, month, 1)
    month_end = datetime(year + 1, 1, 1) if month == 12 else datetime(year, month + 1, 1)

    debits = Transaction.query.filter(
        Transaction.user_id == user_id,
        Transaction.transaction_type == "debit",
        Transaction.status == "completed",
        Transaction.transaction_date >= month_start,
        Transaction.transaction_date < month_end,
    ).all()

    total_spent = sum(t.amount_paise for t in debits)
    by_category: Dict[str, int] = {}
    for t in debits:
        by_category[t.category] = by_category.get(t.category, 0) + t.amount_paise

    results = []
    for b in budgets:
        spent = total_spent if b.category == "Overall" else by_category.get(b.category, 0)
        remaining = b.budget_amount_paise - spent
        pct = (spent / b.budget_amount_paise * 100) if b.budget_amount_paise > 0 else 0.0

        if pct >= 100:
            bar_color = "red"
            status_label = "Exceeded"
        elif pct >= 80:
            bar_color = "amber"
            status_label = "Near Limit"
        else:
            bar_color = "green"
            status_label = "On Track"

        results.append(
            {
                "id": b.id,
                "category": b.category,
                "budget_paise": b.budget_amount_paise,
                "spent_paise": spent,
                "remaining_paise": remaining,
                "budget_formatted": format_inr(b.budget_amount_paise),
                "spent_formatted": format_inr(spent),
                "remaining_formatted": format_inr(remaining),
                "utilization_pct": round(pct, 1),
                "bar_width_pct": min(round(pct, 1), 100.0),
                "bar_color": bar_color,
                "status_label": status_label,
                "month": b.month,
                "year": b.year,
            }
        )

    # Put Overall first
    results.sort(key=lambda x: (0 if x["category"] == "Overall" else 1, x["category"]))
    return results


@budgets_bp.route("/budgets", methods=["GET", "POST"])
@login_required
def manage_budgets():
    now = utc_now()
    selected_month = request.args.get("month", now.month, type=int)
    selected_year = request.args.get("year", now.year, type=int)

    if request.method == "POST":
        action = request.form.get("action", "save")

        if action in ("add", "save", "edit"):
            category = (request.form.get("category") or "Overall").strip()
            month = request.form.get("month", now.month, type=int)
            year = request.form.get("year", now.year, type=int)

            if category not in BUDGET_CHOICES:
                flash("Invalid budget category.", "error")
                return redirect(url_for("budgets.manage_budgets", month=month, year=year))

            try:
                amount_paise = rupees_to_paise(request.form.get("budget_amount"))
                if amount_paise <= 0:
                    raise ValueError
            except Exception:
                flash("Budget amount must be a positive number.", "error")
                return redirect(url_for("budgets.manage_budgets", month=month, year=year))

            budget_id = request.form.get("budget_id", type=int)
            existing = None
            if budget_id:
                existing = Budget.query.filter_by(
                    id=budget_id, user_id=current_user.id
                ).first()
            if not existing:
                existing = Budget.query.filter_by(
                    user_id=current_user.id, category=category, month=month, year=year
                ).first()

            if existing:
                existing.budget_amount_paise = amount_paise
                flash(f"Updated {category} budget.", "success")
            else:
                db.session.add(
                    Budget(
                        user_id=current_user.id,
                        category=category,
                        budget_amount_paise=amount_paise,
                        month=month,
                        year=year,
                    )
                )
                flash(f"Created {category} budget.", "success")

            db.session.commit()
            return redirect(url_for("budgets.manage_budgets", month=month, year=year))

        elif action == "delete":
            budget_id = request.form.get("budget_id", type=int)
            budget = Budget.query.filter_by(
                id=budget_id, user_id=current_user.id
            ).first()
            if budget:
                db.session.delete(budget)
                db.session.commit()
                flash("Budget removed.", "info")
            return redirect(
                url_for("budgets.manage_budgets", month=selected_month, year=selected_year)
            )

    summaries = get_budget_summaries(current_user.id, selected_month, selected_year)
    return render_template(
        "budgets.html",
        summaries=summaries,
        budget_choices=BUDGET_CHOICES,
        selected_month=selected_month,
        selected_year=selected_year,
    )
