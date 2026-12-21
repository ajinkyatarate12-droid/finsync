"""
backend/subscriptions.py - Subscription Tracker & Recurring Detection Module.

Detects recurring transaction candidates from the user's history, lets users
confirm subscriptions, manages renewal dates, computes monthly and annual
costs, and raises upcoming renewal reminders.
"""

from datetime import date, datetime, timedelta
from typing import Dict, List

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from backend.analytics import detect_recurring_transactions
from backend.categorizer import EXPENSE_CATEGORIES
from database import Notification, Subscription, Transaction, db, format_inr, rupees_to_paise, utc_now

subscriptions_bp = Blueprint("subscriptions", __name__)

BILLING_CYCLES = ["weekly", "monthly", "quarterly", "yearly"]


def _monthly_equivalent_paise(amount_paise: int, cycle: str) -> int:
    if cycle == "weekly":
        return int(amount_paise * 52 / 12)
    if cycle == "quarterly":
        return int(amount_paise / 3)
    if cycle == "yearly":
        return int(amount_paise / 12)
    return amount_paise


def _annual_equivalent_paise(amount_paise: int, cycle: str) -> int:
    if cycle == "weekly":
        return amount_paise * 52
    if cycle == "quarterly":
        return amount_paise * 4
    if cycle == "yearly":
        return amount_paise
    return amount_paise * 12


def _advance_renewal_date(current_dt: date, cycle: str) -> date:
    if cycle == "weekly":
        return current_dt + timedelta(days=7)
    if cycle == "quarterly":
        return current_dt + timedelta(days=90)
    if cycle == "yearly":
        return current_dt + timedelta(days=365)
    return current_dt + timedelta(days=30)


def get_subscription_summary(user_id: int) -> Dict:
    """Compute active monthly/annual subscription spend and upcoming renewal reminders."""
    subs = (
        Subscription.query.filter_by(user_id=user_id)
        .order_by(Subscription.next_renewal_date.asc())
        .all()
    )
    today = utc_now().date()
    active_subs = [s for s in subs if s.status == "active"]

    monthly_total = sum(_monthly_equivalent_paise(s.amount_paise, s.billing_cycle) for s in active_subs)
    annual_total = sum(_annual_equivalent_paise(s.amount_paise, s.billing_cycle) for s in active_subs)

    upcoming = []
    enriched = []
    for s in subs:
        days_until = (s.next_renewal_date - today).days
        is_due_soon = s.status == "active" and 0 <= days_until <= s.reminder_days
        is_overdue = s.status == "active" and days_until < 0
        row = {
            "sub": s,
            "amount_formatted": format_inr(s.amount_paise),
            "monthly_formatted": format_inr(_monthly_equivalent_paise(s.amount_paise, s.billing_cycle)),
            "annual_formatted": format_inr(_annual_equivalent_paise(s.amount_paise, s.billing_cycle)),
            "days_until": days_until,
            "is_due_soon": is_due_soon,
            "is_overdue": is_overdue,
        }
        enriched.append(row)
        if s.status == "active" and days_until <= 14:
            upcoming.append(row)

    return {
        "subscriptions": enriched,
        "upcoming": upcoming,
        "active_count": len(active_subs),
        "monthly_total_paise": monthly_total,
        "monthly_total_formatted": format_inr(monthly_total),
        "annual_total_paise": annual_total,
        "annual_total_formatted": format_inr(annual_total),
    }


@subscriptions_bp.route("/subscriptions", methods=["GET", "POST"])
@login_required
def manage_subscriptions():
    if request.method == "POST":
        action = request.form.get("action", "add")

        if action in ("add", "confirm_detected"):
            merchant = (request.form.get("merchant") or "").strip()
            category = (request.form.get("category") or "Subscriptions").strip()
            cycle = (request.form.get("billing_cycle") or "monthly").strip().lower()
            reminder_days = request.form.get("reminder_days", 3, type=int) or 3
            raw_date = (request.form.get("next_renewal_date") or "").strip()

            if not merchant:
                flash("Merchant or service name is required.", "error")
                return redirect(url_for("subscriptions.manage_subscriptions"))

            if cycle not in BILLING_CYCLES:
                cycle = "monthly"

            try:
                amount_paise = rupees_to_paise(request.form.get("amount"))
                if amount_paise <= 0:
                    raise ValueError
            except Exception:
                flash("Please enter a valid positive subscription amount.", "error")
                return redirect(url_for("subscriptions.manage_subscriptions"))

            if raw_date:
                try:
                    renewal_date = datetime.strptime(raw_date, "%Y-%m-%d").date()
                except ValueError:
                    flash("Invalid renewal date.", "error")
                    return redirect(url_for("subscriptions.manage_subscriptions"))
            else:
                renewal_date = _advance_renewal_date(utc_now().date(), cycle)

            sub = Subscription(
                user_id=current_user.id,
                merchant=merchant,
                category=category if category in EXPENSE_CATEGORIES else "Subscriptions",
                amount_paise=amount_paise,
                billing_cycle=cycle,
                next_renewal_date=renewal_date,
                reminder_days=max(0, min(30, reminder_days)),
                status="active",
                source_detected=(action == "confirm_detected"),
            )
            db.session.add(sub)
            if (renewal_date - utc_now().date()).days <= sub.reminder_days:
                db.session.add(
                    Notification(
                        user_id=current_user.id,
                        message=f"Subscription reminder: {merchant} ({format_inr(amount_paise)}) renews on {renewal_date.strftime('%d %b %Y')}.",
                        notification_type="info",
                    )
                )
            db.session.commit()
            flash(f"Subscription '{merchant}' saved.", "success")

        elif action == "toggle_status":
            sub_id = request.form.get("subscription_id", type=int)
            sub = Subscription.query.filter_by(id=sub_id, user_id=current_user.id).first()
            if sub:
                new_status = (request.form.get("status") or "active").lower()
                if new_status in ("active", "paused", "cancelled"):
                    sub.status = new_status
                    db.session.commit()
                    flash(f"{sub.merchant} marked as {new_status}.", "info")

        elif action == "mark_renewed":
            sub_id = request.form.get("subscription_id", type=int)
            sub = Subscription.query.filter_by(id=sub_id, user_id=current_user.id).first()
            if sub:
                sub.next_renewal_date = _advance_renewal_date(sub.next_renewal_date, sub.billing_cycle)
                db.session.commit()
                flash(
                    f"Advanced {sub.merchant} next renewal to {sub.next_renewal_date.strftime('%d %b %Y')}.",
                    "success",
                )

        elif action == "delete":
            sub_id = request.form.get("subscription_id", type=int)
            sub = Subscription.query.filter_by(id=sub_id, user_id=current_user.id).first()
            if sub:
                db.session.delete(sub)
                db.session.commit()
                flash("Subscription deleted.", "info")

        return redirect(url_for("subscriptions.manage_subscriptions"))

    summary = get_subscription_summary(current_user.id)

    # Detect recurring candidates from transaction history that are not yet confirmed
    existing_merchants = {s["sub"].merchant.lower() for s in summary["subscriptions"]}
    txns = Transaction.query.filter_by(user_id=current_user.id, status="completed").all()
    detected_all = detect_recurring_transactions(txns)
    candidates = [
        d for d in detected_all if d["merchant"].strip().lower() not in existing_merchants
    ]

    default_renewal = (utc_now().date() + timedelta(days=30)).strftime("%Y-%m-%d")

    return render_template(
        "subscriptions.html",
        summary=summary,
        candidates=candidates,
        billing_cycles=BILLING_CYCLES,
        categories=EXPENSE_CATEGORIES,
        default_renewal=default_renewal,
    )
