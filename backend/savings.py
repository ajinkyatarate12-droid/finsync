"""
backend/savings.py - Savings Goals Management Module for FinSync.

Allows users to create target savings goals, record contributions, view
remaining amounts, track progress bars, and inspect contribution history.
"""

from datetime import datetime
from typing import Dict, List

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from database import (
    SavingsContribution,
    SavingsGoal,
    db,
    format_inr,
    rupees_to_paise,
    utc_now,
)

savings_bp = Blueprint("savings", __name__)


def get_savings_summaries(user_id: int) -> List[Dict]:
    """Build live summary metrics for all savings goals belonging to a user."""
    goals = (
        SavingsGoal.query.filter_by(user_id=user_id)
        .order_by(SavingsGoal.created_at.desc())
        .all()
    )
    today = utc_now().date()
    summaries: List[Dict] = []

    for g in goals:
        remaining_paise = max(0, g.target_amount_paise - g.current_amount_paise)
        pct = (
            min(100.0, round((g.current_amount_paise / g.target_amount_paise) * 100, 1))
            if g.target_amount_paise > 0
            else 0.0
        )
        days_left = (g.target_date - today).days if g.target_date else None
        status = (
            "Completed"
            if g.current_amount_paise >= g.target_amount_paise
            else ("Overdue" if days_left is not None and days_left < 0 else "In Progress")
        )
        summaries.append(
            {
                "goal": g,
                "target_formatted": format_inr(g.target_amount_paise),
                "current_formatted": format_inr(g.current_amount_paise),
                "remaining_paise": remaining_paise,
                "remaining_formatted": format_inr(remaining_paise),
                "progress_pct": pct,
                "days_left": days_left,
                "status": status,
                "contributions": g.contributions[:10],
            }
        )
    return summaries


@savings_bp.route("/savings", methods=["GET", "POST"])
@login_required
def manage_savings():
    if request.method == "POST":
        action = request.form.get("action", "add_goal")

        if action == "add_goal":
            name = (request.form.get("name") or "").strip()
            notes = (request.form.get("notes") or "").strip()
            raw_date = (request.form.get("target_date") or "").strip()

            if len(name) < 2:
                flash("Goal name must be at least 2 characters.", "error")
                return redirect(url_for("savings.manage_savings"))

            try:
                target_paise = rupees_to_paise(request.form.get("target_amount"))
                initial_paise = rupees_to_paise(request.form.get("initial_amount") or "0")
                if target_paise <= 0 or initial_paise < 0:
                    raise ValueError
            except Exception:
                flash("Please enter valid positive goal amounts.", "error")
                return redirect(url_for("savings.manage_savings"))

            target_date = None
            if raw_date:
                try:
                    target_date = datetime.strptime(raw_date, "%Y-%m-%d").date()
                except ValueError:
                    flash("Invalid target date format.", "error")
                    return redirect(url_for("savings.manage_savings"))

            goal = SavingsGoal(
                user_id=current_user.id,
                name=name,
                target_amount_paise=target_paise,
                current_amount_paise=initial_paise,
                target_date=target_date,
                notes=notes,
            )
            db.session.add(goal)
            db.session.flush()

            if initial_paise > 0:
                db.session.add(
                    SavingsContribution(
                        goal_id=goal.id,
                        user_id=current_user.id,
                        amount_paise=initial_paise,
                        note="Initial contribution",
                    )
                )

            db.session.commit()
            flash(f"Savings goal '{name}' created!", "success")

        elif action == "contribute":
            goal_id = request.form.get("goal_id", type=int)
            goal = SavingsGoal.query.filter_by(
                id=goal_id, user_id=current_user.id
            ).first()
            if not goal:
                flash("Savings goal not found.", "error")
                return redirect(url_for("savings.manage_savings"))

            try:
                contrib_paise = rupees_to_paise(request.form.get("amount"))
                if contrib_paise <= 0:
                    raise ValueError
            except Exception:
                flash("Contribution amount must be positive.", "error")
                return redirect(url_for("savings.manage_savings"))

            note = (request.form.get("note") or "Savings contribution").strip()
            goal.current_amount_paise += contrib_paise
            db.session.add(
                SavingsContribution(
                    goal_id=goal.id,
                    user_id=current_user.id,
                    amount_paise=contrib_paise,
                    note=note,
                )
            )
            db.session.commit()
            flash(f"Added {format_inr(contrib_paise)} to '{goal.name}'.", "success")

        elif action == "delete_goal":
            goal_id = request.form.get("goal_id", type=int)
            goal = SavingsGoal.query.filter_by(
                id=goal_id, user_id=current_user.id
            ).first()
            if goal:
                db.session.delete(goal)
                db.session.commit()
                flash("Savings goal removed.", "info")

        return redirect(url_for("savings.manage_savings"))

    summaries = get_savings_summaries(current_user.id)
    total_saved_paise = sum(s["goal"].current_amount_paise for s in summaries)
    total_target_paise = sum(s["goal"].target_amount_paise for s in summaries)

    return render_template(
        "savings.html",
        summaries=summaries,
        total_saved=format_inr(total_saved_paise),
        total_target=format_inr(total_target_paise),
        format_inr=format_inr,
    )
