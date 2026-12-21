"""tests/test_analytics.py - Categorization, Pandas Analytics, and Smart Insights Tests."""

from datetime import timedelta

from backend.analytics import compute_full_analytics
from backend.categorizer import categorizer
from backend.insights import generate_smart_insights
from database import Transaction, User, db, rupees_to_paise, utc_now


def test_expense_categorization_examples():
    assert categorizer.categorize("Swiggy", "Lunch", "debit")[0] == "Food and Dining"
    assert categorizer.categorize("Zomato", "Dinner", "debit")[0] == "Food and Dining"
    assert categorizer.categorize("Uber", "Cab ride", "debit")[0] == "Transportation"
    assert categorizer.categorize("Amazon", "Headphones", "debit")[0] == "Shopping"
    assert categorizer.categorize("Netflix", "Plan", "debit")[0] == "Subscriptions"
    assert categorizer.categorize("College Fees", "Sem 1", "debit")[0] == "Education"


def test_pandas_analytics_and_smart_insights(app):
    with app.app_context():
        user = User(name="Analyst", email="analyst@example.com")
        user.set_password("Password123")
        db.session.add(user)
        db.session.flush()

        now = utc_now()
        entries = [
            (now - timedelta(days=2), 1200, "debit", "Swiggy", "Food and Dining", "Google Pay"),
            (now - timedelta(days=4), 649, "debit", "Netflix", "Subscriptions", "Google Pay"),
            (now - timedelta(days=34), 649, "debit", "Netflix", "Subscriptions", "Google Pay"),
            (now - timedelta(days=35), 400, "debit", "Swiggy", "Food and Dining", "PhonePe"),
            (now - timedelta(days=36), 20000, "credit", "Internship", "Salary", "Bank Transfer"),
        ]
        for dt, amt, tt, merch, cat, method in entries:
            db.session.add(
                Transaction(
                    user_id=user.id,
                    amount_paise=rupees_to_paise(amt),
                    transaction_type=tt,
                    merchant=merch,
                    category=cat,
                    payment_method=method,
                    transaction_date=dt,
                    status="completed",
                )
            )
        db.session.commit()

        analytics = compute_full_analytics(user.id)
        assert analytics["has_data"] is True
        assert analytics["highest_category"] == "Food and Dining"
        assert len(analytics["recurring"]) == 1
        assert analytics["recurring"][0]["merchant"] == "Netflix"

        insights = generate_smart_insights(user.id)
        assert insights["has_data"] is True
        assert insights["forecast"]["available"] is True
        assert "Estimate" in insights["forecast"]["method"]
