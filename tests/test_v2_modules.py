"""tests/test_v2_modules.py - Tests for Smart Import, RapidFuzz, AI Assistant, IForest, Savings, Subscriptions, Splits, Calendar."""

import io
import json
from datetime import timedelta

from tests.conftest import register_and_login
from backend.duplicate_detector import evaluate_duplicate
from backend.importer import parse_ocr_lines_to_row
from backend.insights import generate_smart_insights
from database import (
    ExpenseGroup,
    GroupParticipant,
    SavingsGoal,
    Subscription,
    Transaction,
    User,
    db,
    rupees_to_paise,
    utc_now,
)


def test_smart_import_excel_and_ocr_helpers(client, app):
    register_and_login(client, email="smart@example.com")

    # Download sample Excel and sample UPI screenshot PNG
    xlsx_res = client.get("/download-sample-excel")
    assert xlsx_res.status_code == 200
    assert len(xlsx_res.data) > 100

    png_res = client.get("/download-sample-screenshot")
    assert png_res.status_code == 200
    assert png_res.data[:4] == b"\x89PNG"

    # Upload Excel workbook -> Map -> Preview -> Confirm
    map_res = client.post(
        "/smart-import",
        data={
            "step": "upload",
            "import_mode": "tabular",
            "statement_file": (io.BytesIO(xlsx_res.data), "sample_transactions.xlsx"),
        },
        content_type="multipart/form-data",
    )
    assert map_res.status_code == 200
    assert b"Excel Workbook" in map_res.data

    preview_res = client.post(
        "/smart-import",
        data={
            "step": "preview",
            "col_date": "Date",
            "col_merchant": "Merchant",
            "col_description": "Description",
            "col_amount": "Amount",
            "col_type": "Type",
            "col_category": "Category",
            "col_payment_method": "Payment Method",
            "col_reference": "Reference",
        },
    )
    assert preview_res.status_code == 200
    assert b"College Book Store" in preview_res.data

    confirm_res = client.post(
        "/smart-import",
        data={
            "step": "confirm",
            "row_count": "1",
            "include_0": "on",
            "date_0": "2026-12-02",
            "merchant_0": "Zomato",
            "description_0": "Dinner order",
            "amount_0": "420.00",
            "type_0": "debit",
            "category_0": "Food and Dining",
            "payment_method_0": "PhonePe",
            "reference_0": "UPI90011223",
        },
        follow_redirects=True,
    )
    assert confirm_res.status_code == 200
    assert b"Smart Import complete: 1 added" in confirm_res.data

    # Test OCR text extraction logic for UPI screenshot and shopping receipt
    upi_row = parse_ocr_lines_to_row(
        [
            "Google Pay",
            "Paid to: Swiggy India",
            "Rs. 385.00",
            "2026-12-12",
            "UPI Transaction ID: 432198765432",
        ],
        doc_kind="upi_screenshot",
    )
    assert upi_row["Amount"] == "385.00"
    assert upi_row["Payment Method"] == "Google Pay"
    assert "Swiggy" in upi_row["Merchant"]

    receipt_row = parse_ocr_lines_to_row(
        [
            "DMART SUPERMARKET",
            "Date: 12-12-2026",
            "Milk 60.00",
            "Grand Total Rs. 1,240.00",
            "Bill No: INV887766",
        ],
        doc_kind="shopping_receipt",
    )
    assert receipt_row["Amount"] == "1240.00"
    assert receipt_row["Merchant"] == "DMART SUPERMARKET"


def test_intelligent_duplicate_detection_rapidfuzz(app):
    with app.app_context():
        now = utc_now()
        existing = [
            Transaction(
                id=1,
                user_id=1,
                account_id=10,
                amount_paise=50000,
                transaction_type="debit",
                merchant="Swiggy India",
                category="Food and Dining",
                payment_method="Google Pay",
                transaction_date=now,
                transaction_reference="UPI123456",
            )
        ]

        # 1. Exact ref + fuzzy merchant + same day + same amount => high confidence
        high_dup = evaluate_duplicate(
            {
                "amount_paise": 50000,
                "transaction_type": "debit",
                "transaction_date": now,
                "merchant": "Swiggy",
                "reference": "UPI123456",
                "account_id": 10,
            },
            existing,
        )
        assert high_dup["level"] == "high"
        assert high_dup["score"] >= 80

        # 2. Matching amount ONLY on a different day & different merchant => NOT flagged!
        legit = evaluate_duplicate(
            {
                "amount_paise": 50000,
                "transaction_type": "debit",
                "transaction_date": now - timedelta(days=10),
                "merchant": "Completely Different Cafe",
                "reference": "",
                "account_id": 10,
            },
            existing,
        )
        assert legit["level"] == "unique"
        assert legit["score"] < 55


def test_savings_subscriptions_splits_calendar_and_assistant(client, app):
    register_and_login(client, email="allmods@example.com")

    # 1. Savings Goals
    s_res = client.post(
        "/savings",
        data={
            "action": "add_goal",
            "name": "MacBook Upgrade",
            "target_amount": "50000",
            "initial_amount": "10000",
            "target_date": "2027-06-01",
        },
        follow_redirects=True,
    )
    assert s_res.status_code == 200
    assert b"MacBook Upgrade" in s_res.data

    with app.app_context():
        goal = SavingsGoal.query.filter_by(name="MacBook Upgrade").first()
        assert goal is not None
        gid = goal.id

    c_res = client.post(
        "/savings",
        data={"action": "contribute", "goal_id": str(gid), "amount": "5000", "note": "Bonus"},
        follow_redirects=True,
    )
    assert b"15,000.00" in c_res.data

    # 2. Subscriptions
    sub_res = client.post(
        "/subscriptions",
        data={
            "action": "add",
            "merchant": "Netflix",
            "amount": "649",
            "billing_cycle": "monthly",
            "next_renewal_date": (utc_now().date() + timedelta(days=2)).strftime("%Y-%m-%d"),
            "reminder_days": "3",
            "category": "Subscriptions",
        },
        follow_redirects=True,
    )
    assert sub_res.status_code == 200
    assert b"Netflix" in sub_res.data

    # 3. Split Expenses (Equal + Unequal validation + Settlement)
    g_res = client.post(
        "/splits",
        data={
            "action": "create_group",
            "name": "Hostel Dinner",
            "participants": "Rahul, Priya",
        },
        follow_redirects=True,
    )
    assert g_res.status_code == 200
    assert b"Hostel Dinner" in g_res.data

    with app.app_context():
        grp = ExpenseGroup.query.filter_by(name="Hostel Dinner").first()
        parts = GroupParticipant.query.filter_by(group_id=grp.id).all()
        owner = next(p for p in parts if p.is_owner)
        rahul = next(p for p in parts if p.name == "Rahul")
        priya = next(p for p in parts if p.name == "Priya")
        grp_id, owner_id, rahul_id, priya_id = grp.id, owner.id, rahul.id, priya.id

    # Equal split of 900 paid by owner across 3 members => Rahul owes 300, Priya owes 300
    e_res = client.post(
        "/splits",
        data={
            "action": "add_expense",
            "group_id": str(grp_id),
            "description": "Pizza Night",
            "total_amount": "900",
            "paid_by_id": str(owner_id),
            "split_type": "equal",
            "split_participants": [str(owner_id), str(rahul_id), str(priya_id)],
        },
        follow_redirects=True,
    )
    assert e_res.status_code == 200
    assert b"Pizza Night" in e_res.data
    assert b"300.00" in e_res.data

    # Unequal split mismatch test
    bad_unequal = client.post(
        "/splits",
        data={
            "action": "add_expense",
            "group_id": str(grp_id),
            "description": "Bad Split",
            "total_amount": "500",
            "paid_by_id": str(owner_id),
            "split_type": "unequal",
            f"share_{owner_id}": "100",
            f"share_{rahul_id}": "100",
            f"share_{priya_id}": "100",
        },
        follow_redirects=True,
    )
    assert b"must equal the total amount" in bad_unequal.data

    # 4. Transaction + Calendar + Dashboard + Assistant
    client.post(
        "/transactions",
        data={
            "action": "add",
            "amount": "350",
            "transaction_type": "debit",
            "merchant": "Swiggy",
            "category": "Food and Dining",
            "payment_method": "Google Pay",
            "transaction_date": utc_now().strftime("%Y-%m-%dT12:00"),
        },
        follow_redirects=True,
    )

    cal_page = client.get("/calendar")
    assert cal_page.status_code == 200
    cal_events = client.get("/calendar/events")
    assert cal_events.status_code == 200
    events = json.loads(cal_events.data)
    assert any("Swiggy" in ev["title"] for ev in events)

    dash_res = client.get("/dashboard")
    assert dash_res.status_code == 200
    assert b"Local Database Connected" in dash_res.data
    assert b"Smart Import" in dash_res.data
    assert b"SMS Integration" not in dash_res.data

    ai_res = client.post("/assistant/ask", json={"question": "How much did I spend on food?"})
    assert ai_res.status_code == 200
    assert "350.00" in json.loads(ai_res.data)["reply"]


def test_isolation_forest_and_insufficient_data_guard(app):
    with app.app_context():
        user = User(name="ML Tester", email="ml@example.com")
        user.set_password("Password123")
        db.session.add(user)
        db.session.flush()

        # With only 2 debits, neither LinearRegression nor IsolationForest fabricates outputs
        now = utc_now()
        db.session.add_all(
            [
                Transaction(user_id=user.id, amount_paise=20000, transaction_type="debit", merchant="Swiggy", category="Food and Dining", transaction_date=now, status="completed"),
                Transaction(user_id=user.id, amount_paise=30000, transaction_type="debit", merchant="Uber", category="Transportation", transaction_date=now, status="completed"),
            ]
        )
        db.session.commit()

        small_res = generate_smart_insights(user.id)
        assert small_res["forecast"]["available"] is False
        assert small_res["anomalies"]["available"] is False

        # Add 7 more debits including a huge outlier across previous month => >= 9 debits, 2 months
        extras = [
            (now - timedelta(days=3), 25000, "Zomato", "Food and Dining"),
            (now - timedelta(days=5), 22000, "Swiggy", "Food and Dining"),
            (now - timedelta(days=7), 18000, "Uber", "Transportation"),
            (now - timedelta(days=32), 21000, "DMart", "Groceries"),
            (now - timedelta(days=34), 19000, "Swiggy", "Food and Dining"),
            (now - timedelta(days=36), 24000, "Blinkit", "Groceries"),
            (now - timedelta(days=1), 950000, "Apple Store", "Shopping"),
        ]
        for dt, amt, merch, cat in extras:
            db.session.add(
                Transaction(user_id=user.id, amount_paise=amt, transaction_type="debit", merchant=merch, category=cat, transaction_date=dt, status="completed")
            )
        db.session.commit()

        full_res = generate_smart_insights(user.id)
        assert full_res["forecast"]["available"] is True
        assert full_res["anomalies"]["available"] is True
        assert any(a["merchant"] == "Apple Store" for a in full_res["anomalies"]["items"])

    # Also render /dashboard and /insights HTML with populated anomalies & pending splits
    client = app.test_client()
    client.post("/login", data={"email": "ml@example.com", "password": "Password123"}, follow_redirects=True)
    assert client.get("/dashboard").status_code == 200
    assert client.get("/insights").status_code == 200
