"""
backend/calendar_view.py - Interactive Monthly Transaction Calendar for FinSync.

Serves the calendar page and JSON event feed for FullCalendar.js, displaying
recorded income, expenses, transfers, and transaction details per day.
"""

from datetime import datetime

from flask import Blueprint, jsonify, render_template, request
from flask_login import current_user, login_required

from database import Transaction, format_inr

calendar_bp = Blueprint("calendar_view", __name__)


@calendar_bp.route("/calendar")
@login_required
def calendar_page():
    return render_template("calendar.html")


@calendar_bp.route("/calendar/events")
@login_required
def calendar_events():
    """Return user's transactions formatted as FullCalendar event objects."""
    start_str = (request.args.get("start") or "")[:10]
    end_str = (request.args.get("end") or "")[:10]

    query = Transaction.query.filter_by(user_id=current_user.id)
    if start_str:
        try:
            query = query.filter(Transaction.transaction_date >= datetime.strptime(start_str, "%Y-%m-%d"))
        except ValueError:
            pass
    if end_str:
        try:
            query = query.filter(
                Transaction.transaction_date <= datetime.strptime(end_str, "%Y-%m-%d").replace(hour=23, minute=59, second=59)
            )
        except ValueError:
            pass

    txns = query.order_by(Transaction.transaction_date.asc()).all()

    events = []
    for t in txns:
        if t.transaction_type in ("credit", "refund"):
            color = "#16A34A"
            sign = "+"
        elif t.transaction_type == "transfer":
            color = "#2563EB"
            sign = ""
        else:
            color = "#DC2626"
            sign = "-"

        events.append(
            {
                "id": str(t.id),
                "title": f"{sign}{format_inr(t.amount_paise)} • {t.merchant}",
                "start": t.transaction_date.strftime("%Y-%m-%d"),
                "backgroundColor": color,
                "borderColor": color,
                "textColor": "#FFFFFF",
                "extendedProps": {
                    "merchant": t.merchant,
                    "amount": format_inr(t.amount_paise),
                    "type": t.transaction_type.title(),
                    "category": t.category,
                    "method": t.payment_method,
                    "description": t.description or "No description",
                    "status": t.status,
                    "date": t.transaction_date.strftime("%d %b %Y, %H:%M"),
                },
            }
        )

    return jsonify(events)
