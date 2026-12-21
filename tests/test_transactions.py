"""tests/test_transactions.py - CRUD, Transfers, Budgets, CSV/PDF Reports, and API Auth."""

import io
import json
from tests.conftest import register_and_login
from backend.analytics import compute_dashboard_data
from backend.auth import hash_api_token
from database import BankAccount, Budget, Transaction, User, db, rupees_to_paise


def test_transaction_crud_and_transfer_no_double_count(client, app):
    register_and_login(client, email="crud@example.com")

    with app.app_context():
        user = User.query.filter_by(email="crud@example.com").first()
        a1 = BankAccount(
            user_id=user.id,
            bank_name="HDFC",
            account_nickname="HDFC Main",
            masked_account="XX1111",
            opening_balance_paise=rupees_to_paise(10000),
        )
        a2 = BankAccount(
            user_id=user.id,
            bank_name="SBI",
            account_nickname="SBI Wallet",
            masked_account="XX2222",
            opening_balance_paise=rupees_to_paise(2000),
        )
        db.session.add_all([a1, a2])
        db.session.commit()
        a1_id, a2_id, uid = a1.id, a2.id, user.id

    # Add debit transaction
    res = client.post(
        "/transactions",
        data={
            "action": "add",
            "amount": "500.50",
            "transaction_type": "debit",
            "merchant": "Swiggy",
            "category": "Auto",
            "payment_method": "Google Pay",
            "account_id": str(a1_id),
            "transaction_date": "2026-12-09T12:30",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert b"Swiggy" in res.data

    # Add internal transfer between own accounts (should NOT inflate income or expenses)
    client.post(
        "/transactions",
        data={
            "action": "add",
            "amount": "3000",
            "transaction_type": "transfer",
            "merchant": "Self Transfer",
            "category": "Transfers",
            "payment_method": "Bank Transfer",
            "account_id": str(a1_id),
            "transfer_account_id": str(a2_id),
            "transaction_date": "2026-12-09T14:00",
        },
        follow_redirects=True,
    )

    with app.app_context():
        dash = compute_dashboard_data(uid)
        # Opening total = 12000, minus 500.50 debit = 11499.50 (transfer didn't change net balance!)
        assert dash["summary"]["total_recorded_balance"] == "₹11,499.50"
        assert dash["summary"]["total_expenses"] == "₹500.50"
        assert dash["summary"]["total_income"] == "₹0.00"

        txn = Transaction.query.filter_by(user_id=uid, merchant="Swiggy").first()
        assert txn.category == "Food and Dining"
        assert txn.amount_paise == 50050
        txn_id = txn.id

    # Edit transaction
    client.post(
        "/transactions",
        data={
            "action": "edit",
            "transaction_id": str(txn_id),
            "amount": "600.00",
            "transaction_type": "debit",
            "merchant": "Swiggy Instamart",
            "category": "Groceries",
            "payment_method": "PhonePe",
            "account_id": str(a1_id),
            "transaction_date": "2026-12-09T12:30",
            "status": "completed",
        },
        follow_redirects=True,
    )

    with app.app_context():
        edited = db.session.get(Transaction, txn_id)
        assert edited.merchant == "Swiggy Instamart"
        assert edited.amount_paise == 60000

    # Delete transaction
    client.post(
        "/transactions",
        data={"action": "delete", "transaction_id": str(txn_id)},
        follow_redirects=True,
    )
    with app.app_context():
        assert db.session.get(Transaction, txn_id) is None


def test_budgets_reports_csv_and_api_auth(client, app):
    register_and_login(client, email="budget@example.com")

    # Create budget
    client.post(
        "/budgets",
        data={
            "action": "save",
            "category": "Food and Dining",
            "month": "12",
            "year": "2026",
            "budget_amount": "5000",
        },
        follow_redirects=True,
    )

    # Add spending via transactions
    client.post(
        "/transactions",
        data={
            "action": "add",
            "amount": "3500",
            "transaction_type": "debit",
            "merchant": "Zomato",
            "category": "Food and Dining",
            "payment_method": "Google Pay",
            "transaction_date": "2026-12-05T19:00",
        },
        follow_redirects=True,
    )

    b_page = client.get("/budgets?month=12&year=2026")
    assert b_page.status_code == 200
    assert b"70.0%" in b_page.data
    assert b"1,500.00" in b_page.data

    # Export CSV & PDF report
    csv_res = client.get("/reports/download?report_type=budget_utilization&month=12&year=2026&format=csv")
    assert csv_res.status_code == 200
    assert b"Food and Dining" in csv_res.data

    pdf_res = client.get("/reports/download?report_type=monthly_expense&month=12&year=2026&format=pdf")
    assert pdf_res.status_code == 200
    assert pdf_res.data[:4] == b"%PDF"

    # API authentication check (logout first so cookie auth doesn't apply)
    client.get("/logout")
    unauth = client.get("/api/v1/transactions")
    assert unauth.status_code == 401

    with app.app_context():
        user = User.query.filter_by(email="budget@example.com").first()
        user.api_token_hash = hash_api_token("fs_test_token_123")
        db.session.commit()

    auth_api = client.get(
        "/api/v1/transactions",
        headers={"Authorization": "Bearer fs_test_token_123"},
    )
    assert auth_api.status_code == 200
    payload = json.loads(auth_api.data)
    assert payload["count"] == 1

    # Push a new SMS transaction via REST API and verify /dashboard/live-data sees it immediately
    sync_res = client.post(
        "/api/v1/sms-sync",
        headers={"Authorization": "Bearer fs_test_token_123"},
        json={"sms_text": "INR 199.00 debited from A/c XX1234 towards Spotify via Google Pay. Ref 55667788."},
    )
    assert sync_res.status_code == 201

    # Log back into web session to test live polling endpoint
    client.post(
        "/login",
        data={"email": "budget@example.com", "password": "Password123"},
        follow_redirects=True,
    )
    live_res = client.get("/dashboard/live-data")
    assert live_res.status_code == 200
    live_data = json.loads(live_res.data)
    assert live_data["txn_count"] == 2
    assert live_data["recent_transactions"][0]["merchant"] == "Spotify"


def test_pdf_statement_import_flow(client, app):
    register_and_login(client, email="pdfuser@example.com")

    # Download generated sample bank statement PDF
    sample_pdf = client.get("/download-sample-pdf")
    assert sample_pdf.status_code == 200
    assert sample_pdf.data[:4] == b"%PDF"

    # Upload PDF for extraction & preview
    preview_res = client.post(
        "/import-csv",
        data={
            "step": "upload",
            "statement_file": (io.BytesIO(sample_pdf.data), "sample_statement.pdf"),
        },
        content_type="multipart/form-data",
    )
    assert preview_res.status_code == 200
    assert b"Rahul Sharma Friend UPI" in preview_res.data
    assert b"Swiggy Lunch Order" in preview_res.data

    # Confirm importing the 5 extracted rows
    confirm_res = client.post(
        "/import-csv",
        data={
            "step": "confirm",
            "row_count": "2",
            "include_0": "on",
            "date_0": "2026-12-01",
            "merchant_0": "Tech Internship Stipend",
            "amount_0": "25000.00",
            "type_0": "credit",
            "category_0": "Salary",
            "payment_method_0": "Bank Transfer",
            "reference_0": "NEFT20261201",
            "include_1": "on",
            "date_1": "2026-12-07",
            "merchant_1": "Rahul Sharma Friend UPI",
            "amount_1": "500.00",
            "type_1": "debit",
            "category_1": "Transfers",
            "payment_method_1": "Google Pay",
            "reference_1": "UPI70011999",
        },
        follow_redirects=True,
    )
    assert confirm_res.status_code == 200
    assert b"Smart Import complete: 2 added, 0 skipped." in confirm_res.data

    with app.app_context():
        user = User.query.filter_by(email="pdfuser@example.com").first()
        imported = Transaction.query.filter_by(user_id=user.id, source="pdf_import").all()
        assert len(imported) == 2
