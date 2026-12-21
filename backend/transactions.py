"""
backend/transactions.py - Transaction CRUD, Search/Filter/Sort, UPI Tracker, and Demo Seeder.

Supports debit, credit, refund, and internal transfer transactions while
preventing double-counting on transfers between the user's own accounts.
"""

import csv
import io
import json
import os
from datetime import datetime, timedelta
from typing import List, Optional

from flask import (
    Blueprint,
    Response,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required
from sqlalchemy import or_

from backend.categorizer import CATEGORIES, categorizer
from backend.sms_parser import build_deduplication_key
from database import (
    BankAccount,
    Budget,
    Notification,
    Transaction,
    db,
    format_inr,
    rupees_to_paise,
    utc_now,
)

transactions_bp = Blueprint("transactions", __name__)

PAYMENT_METHODS: List[str] = [
    "Google Pay",
    "PhonePe",
    "Paytm",
    "BHIM UPI",
    "Other UPI",
    "UPI (Unknown)",
    "Bank Transfer",
    "Debit Card",
    "Credit Card",
    "Cash",
]

UPI_PLATFORMS: List[str] = [
    "Google Pay",
    "PhonePe",
    "Paytm",
    "BHIM UPI",
    "Other UPI",
    "UPI (Unknown)",
]

TRANSACTION_TYPES: List[str] = ["debit", "credit", "refund", "transfer"]


def _parse_datetime(raw: str) -> datetime:
    """Parse HTML datetime-local or ISO date strings safely."""
    raw = (raw or "").strip()
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return utc_now()


def _check_budget_alerts(user_id: int, category: str, txn_date: datetime) -> None:
    """Create a notification when a user crosses 80% or 100% of a monthly budget."""
    budgets = Budget.query.filter_by(
        user_id=user_id, month=txn_date.month, year=txn_date.year
    ).filter(Budget.category.in_([category, "Overall"])).all()

    if not budgets:
        return

    month_start = datetime(txn_date.year, txn_date.month, 1)
    if txn_date.month == 12:
        month_end = datetime(txn_date.year + 1, 1, 1)
    else:
        month_end = datetime(txn_date.year, txn_date.month + 1, 1)

    completed_debits = Transaction.query.filter(
        Transaction.user_id == user_id,
        Transaction.transaction_type == "debit",
        Transaction.status == "completed",
        Transaction.transaction_date >= month_start,
        Transaction.transaction_date < month_end,
    ).all()

    for b in budgets:
        if b.budget_amount_paise <= 0:
            continue
        if b.category == "Overall":
            spent = sum(t.amount_paise for t in completed_debits)
        else:
            spent = sum(t.amount_paise for t in completed_debits if t.category == b.category)
        pct = (spent / b.budget_amount_paise) * 100
        if pct >= 100:
            msg = f"Budget exceeded: You have used {pct:.0f}% of your {b.category} budget for {txn_date.strftime('%B %Y')}."
        elif pct >= 80:
            msg = f"Budget alert: You have used {pct:.0f}% of your {b.category} budget for {txn_date.strftime('%B %Y')}."
        else:
            continue

        existing = Notification.query.filter_by(
            user_id=user_id, message=msg
        ).first()
        if not existing:
            db.session.add(
                Notification(
                    user_id=user_id,
                    message=msg,
                    notification_type="budget_alert",
                )
            )


@transactions_bp.route("/transactions", methods=["GET", "POST"])
@login_required
def list_transactions():
    user_accounts = (
        BankAccount.query.filter_by(user_id=current_user.id)
        .order_by(BankAccount.account_nickname.asc())
        .all()
    )

    if request.method == "POST":
        action = request.form.get("action", "add")

        if action == "add":
            return _handle_add_transaction(user_accounts)
        elif action == "edit":
            return _handle_edit_transaction(user_accounts)
        elif action == "delete":
            return _handle_delete_transaction()

    # Search, Filter & Sort parameters
    q = (request.args.get("q") or "").strip()
    filter_type = (request.args.get("type") or "").strip()
    filter_category = (request.args.get("category") or "").strip()
    filter_method = (request.args.get("method") or "").strip()
    filter_account = request.args.get("account_id", type=int)
    filter_status = (request.args.get("status") or "").strip()
    sort_by = request.args.get("sort", "date_desc")

    query = Transaction.query.filter_by(user_id=current_user.id)

    if q:
        like_term = f"%{q}%"
        query = query.filter(
            or_(
                Transaction.merchant.ilike(like_term),
                Transaction.description.ilike(like_term),
                Transaction.transaction_reference.ilike(like_term),
            )
        )
    if filter_type in TRANSACTION_TYPES:
        query = query.filter(Transaction.transaction_type == filter_type)
    if filter_category:
        query = query.filter(Transaction.category == filter_category)
    if filter_method:
        query = query.filter(Transaction.payment_method == filter_method)
    if filter_account:
        query = query.filter(
            (Transaction.account_id == filter_account)
            | (Transaction.transfer_account_id == filter_account)
        )
    if filter_status in ("completed", "failed", "needs_review"):
        query = query.filter(Transaction.status == filter_status)

    if sort_by == "date_asc":
        query = query.order_by(Transaction.transaction_date.asc())
    elif sort_by == "amount_desc":
        query = query.order_by(Transaction.amount_paise.desc())
    elif sort_by == "amount_asc":
        query = query.order_by(Transaction.amount_paise.asc())
    else:
        query = query.order_by(Transaction.transaction_date.desc())

    txns = query.all()

    return render_template(
        "transactions.html",
        transactions=txns,
        accounts=user_accounts,
        categories=CATEGORIES,
        payment_methods=PAYMENT_METHODS,
        txn_types=TRANSACTION_TYPES,
        filters={
            "q": q,
            "type": filter_type,
            "category": filter_category,
            "method": filter_method,
            "account_id": filter_account,
            "status": filter_status,
            "sort": sort_by,
        },
        format_inr=format_inr,
    )


def _handle_add_transaction(user_accounts: List[BankAccount]):
    valid_acct_ids = {a.id for a in user_accounts}
    try:
        amount_paise = rupees_to_paise(request.form.get("amount"))
        if amount_paise <= 0:
            raise ValueError("Amount must be positive.")
    except Exception:
        flash("Please enter a valid positive amount.", "error")
        return redirect(url_for("transactions.list_transactions"))

    txn_type = (request.form.get("transaction_type") or "debit").lower()
    if txn_type not in TRANSACTION_TYPES:
        txn_type = "debit"

    merchant = (request.form.get("merchant") or "").strip() or "General Merchant"
    description = (request.form.get("description") or "").strip()
    payment_method = (request.form.get("payment_method") or "UPI (Unknown)").strip()
    if payment_method not in PAYMENT_METHODS:
        payment_method = "UPI (Unknown)"

    txn_date = _parse_datetime(request.form.get("transaction_date"))
    reference = (request.form.get("transaction_reference") or "").strip() or None
    status = (request.form.get("status") or "completed").strip()
    if status not in ("completed", "failed", "needs_review"):
        status = "completed"

    account_id = request.form.get("account_id", type=int)
    if account_id not in valid_acct_ids:
        account_id = None

    transfer_account_id = request.form.get("transfer_account_id", type=int)
    if txn_type == "transfer":
        if not account_id or not transfer_account_id or account_id == transfer_account_id:
            flash(
                "Internal transfers require two different bank accounts (From and To).",
                "error",
            )
            return redirect(url_for("transactions.list_transactions"))
        if transfer_account_id not in valid_acct_ids:
            flash("Invalid destination account.", "error")
            return redirect(url_for("transactions.list_transactions"))
    else:
        transfer_account_id = None

    category = (request.form.get("category") or "").strip()
    if not category or category == "Auto":
        category, _ = categorizer.categorize(merchant, description, txn_type)
    elif category not in CATEGORIES:
        category = "Others"

    dedup_key = build_deduplication_key(
        amount_paise=amount_paise,
        transaction_type=txn_type,
        txn_date=txn_date,
        reference=reference,
        merchant=merchant,
    )

    txn = Transaction(
        user_id=current_user.id,
        account_id=account_id,
        transfer_account_id=transfer_account_id,
        amount_paise=amount_paise,
        transaction_type=txn_type,
        merchant=merchant,
        description=description,
        category=category,
        payment_method=payment_method,
        transaction_date=txn_date,
        transaction_reference=reference,
        source="manual",
        status=status,
        deduplication_key=dedup_key,
    )
    db.session.add(txn)
    if txn_type == "debit" and status == "completed":
        _check_budget_alerts(current_user.id, category, txn_date)
    db.session.commit()
    flash("Transaction added successfully.", "success")
    return redirect(url_for("transactions.list_transactions"))


def _handle_edit_transaction(user_accounts: List[BankAccount]):
    txn_id = request.form.get("transaction_id", type=int)
    txn = Transaction.query.filter_by(id=txn_id, user_id=current_user.id).first()
    if not txn:
        flash("Transaction not found.", "error")
        return redirect(url_for("transactions.list_transactions"))

    valid_acct_ids = {a.id for a in user_accounts}
    try:
        amount_paise = rupees_to_paise(request.form.get("amount"))
        if amount_paise <= 0:
            raise ValueError
        txn.amount_paise = amount_paise
    except Exception:
        flash("Invalid amount.", "error")
        return redirect(url_for("transactions.list_transactions"))

    txn_type = (request.form.get("transaction_type") or txn.transaction_type).lower()
    if txn_type in TRANSACTION_TYPES:
        txn.transaction_type = txn_type

    txn.merchant = (request.form.get("merchant") or txn.merchant).strip()
    txn.description = (request.form.get("description") or "").strip()

    category = (request.form.get("category") or txn.category).strip()
    if category in CATEGORIES:
        txn.category = category

    payment_method = (request.form.get("payment_method") or txn.payment_method).strip()
    if payment_method in PAYMENT_METHODS:
        txn.payment_method = payment_method

    account_id = request.form.get("account_id", type=int)
    txn.account_id = account_id if account_id in valid_acct_ids else None

    if txn.transaction_type == "transfer":
        transfer_acct = request.form.get("transfer_account_id", type=int)
        if not txn.account_id or not transfer_acct or txn.account_id == transfer_acct:
            flash("Transfers require two distinct accounts.", "error")
            return redirect(url_for("transactions.list_transactions"))
        txn.transfer_account_id = transfer_acct
    else:
        txn.transfer_account_id = None

    txn.transaction_date = _parse_datetime(request.form.get("transaction_date"))
    txn.transaction_reference = (request.form.get("transaction_reference") or "").strip() or None
    status = (request.form.get("status") or txn.status).strip()
    if status in ("completed", "failed", "needs_review"):
        txn.status = status

    db.session.commit()
    flash("Transaction updated.", "success")
    return redirect(url_for("transactions.list_transactions"))


def _handle_delete_transaction():
    txn_id = request.form.get("transaction_id", type=int)
    txn = Transaction.query.filter_by(id=txn_id, user_id=current_user.id).first()
    if not txn:
        flash("Transaction not found.", "error")
    else:
        db.session.delete(txn)
        db.session.commit()
        flash("Transaction deleted.", "info")
    return redirect(url_for("transactions.list_transactions"))


@transactions_bp.route("/transactions/export")
@login_required
def export_transactions_csv():
    """Export all user transactions as a clean CSV download."""
    txns = (
        Transaction.query.filter_by(user_id=current_user.id)
        .order_by(Transaction.transaction_date.desc())
        .all()
    )
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "Transaction ID",
            "Date",
            "Merchant",
            "Description",
            "Category",
            "Payment Method",
            "Type",
            "Amount (INR)",
            "Account",
            "Reference",
            "Source",
            "Status",
        ]
    )
    for t in txns:
        acct_label = t.account.account_nickname if t.account else "Unassigned"
        writer.writerow(
            [
                t.id,
                t.transaction_date.strftime("%Y-%m-%d %H:%M"),
                t.merchant,
                t.description,
                t.category,
                t.payment_method,
                t.transaction_type,
                str(t.amount),
                acct_label,
                t.transaction_reference or "",
                t.source,
                t.status,
            ]
        )

    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=finsync_transactions.csv"},
    )


@transactions_bp.route("/upi")
@login_required
def upi_tracker():
    """Dedicated UPI Transaction Tracker grouped strictly by verified UPI platform."""
    upi_txns = (
        Transaction.query.filter(
            Transaction.user_id == current_user.id,
            Transaction.payment_method.in_(UPI_PLATFORMS),
            Transaction.status == "completed",
        )
        .order_by(Transaction.transaction_date.desc())
        .all()
    )

    now = utc_now()
    platform_stats = {
        p: {"count": 0, "spent_paise": 0, "received_paise": 0}
        for p in UPI_PLATFORMS
    }
    merchant_totals = {}
    monthly_upi_spent_paise = 0
    total_upi_spent_paise = 0

    for t in upi_txns:
        bucket = platform_stats.get(t.payment_method, platform_stats["UPI (Unknown)"])
        bucket["count"] += 1
        if t.transaction_type == "debit":
            bucket["spent_paise"] += t.amount_paise
            total_upi_spent_paise += t.amount_paise
            if t.transaction_date.year == now.year and t.transaction_date.month == now.month:
                monthly_upi_spent_paise += t.amount_paise
            merchant_totals[t.merchant] = merchant_totals.get(t.merchant, 0) + t.amount_paise
        elif t.transaction_type in ("credit", "refund"):
            bucket["received_paise"] += t.amount_paise

    frequent_merchants = sorted(
        merchant_totals.items(), key=lambda x: x[1], reverse=True
    )[:6]

    platform_chart = {
        "labels": UPI_PLATFORMS,
        "spent": [round(platform_stats[p]["spent_paise"] / 100, 2) for p in UPI_PLATFORMS],
        "counts": [platform_stats[p]["count"] for p in UPI_PLATFORMS],
    }

    return render_template(
        "upi.html",
        upi_txns=upi_txns,
        platform_stats=platform_stats,
        upi_platforms=UPI_PLATFORMS,
        total_upi_spent=format_inr(total_upi_spent_paise),
        monthly_upi_spent=format_inr(monthly_upi_spent_paise),
        total_upi_count=len(upi_txns),
        frequent_merchants=[
            {"merchant": m, "amount": format_inr(amt)} for m, amt in frequent_merchants
        ],
        platform_chart_json=json.dumps(platform_chart),
        format_inr=format_inr,
    )


@transactions_bp.route("/load-demo-data", methods=["POST"])
@login_required
def load_demo_data():
    """Populate realistic synthetic accounts, transactions, and budgets for demo purposes."""
    if Transaction.query.filter_by(user_id=current_user.id).count() > 0:
        flash("Your account already has transactions. Clear or manage them directly.", "info")
        return redirect(url_for("dashboard.overview"))

    hdfc = BankAccount(
        user_id=current_user.id,
        bank_name="HDFC Bank",
        account_nickname="Primary Savings",
        masked_account="XX1234",
        account_type="Savings",
        opening_balance_paise=rupees_to_paise(18500),
    )
    sbi = BankAccount(
        user_id=current_user.id,
        bank_name="SBI",
        account_nickname="Student Expense A/c",
        masked_account="XX5678",
        account_type="Student",
        opening_balance_paise=rupees_to_paise(6200),
    )
    db.session.add_all([hdfc, sbi])
    db.session.flush()

    now = utc_now()
    sample_entries = [
        # Current month income & expenses
        (1, 25000, "credit", "Tech Internship Stipend", "Monthly stipend credit", "Salary", "Bank Transfer", hdfc.id, None, "NEFT990121"),
        (2, 5000, "transfer", "Self Transfer to SBI", "Monthly allowance split", "Transfers", "Bank Transfer", hdfc.id, sbi.id, "IMPS441022"),
        (2, 340, "debit", "Swiggy", "Lunch order", "Food and Dining", "Google Pay", sbi.id, None, "UPI41200911"),
        (3, 199, "debit", "Spotify", "Student premium plan", "Subscriptions", "PhonePe", sbi.id, None, "UPI41201122"),
        (4, 649, "debit", "Netflix", "Monthly streaming renewal", "Subscriptions", "Google Pay", hdfc.id, None, "UPI41201344"),
        (5, 1280, "debit", "DMart", "Weekly groceries and snacks", "Groceries", "Paytm", sbi.id, None, "UPI41201889"),
        (6, 260, "debit", "Uber", "Cab to college campus", "Transportation", "Google Pay", sbi.id, None, "UPI41202210"),
        (7, 1450, "debit", "Amazon", "USB-C hub & notebook", "Shopping", "Debit Card", hdfc.id, None, "POS8821001"),
        (8, 420, "debit", "Zomato", "Dinner with friends", "Food and Dining", "PhonePe", sbi.id, None, "UPI41202567"),
        (9, 899, "debit", "JioFiber", "Monthly Wi-Fi broadband", "Utilities", "BHIM UPI", hdfc.id, None, "UPI41202901"),
        (10, 480, "debit", "Apollo Pharmacy", "Vitamins & first aid", "Healthcare", "UPI (Unknown)", sbi.id, None, "UPI41203122"),
        (11, 2500, "debit", "College Library & Lab Fees", "Semester lab manual fees", "Education", "Bank Transfer", hdfc.id, None, "NEFT881209"),
        (12, 320, "refund", "Amazon Refund", "Returned phone case", "Other Income", "Debit Card", hdfc.id, None, "REF771201"),
        # Previous month entries for analytics & insights comparison
        (33, 25000, "credit", "Tech Internship Stipend", "Last month stipend", "Salary", "Bank Transfer", hdfc.id, None, "NEFT880101"),
        (34, 199, "debit", "Spotify", "Student premium plan", "Subscriptions", "PhonePe", sbi.id, None, "UPI31201122"),
        (35, 649, "debit", "Netflix", "Monthly streaming renewal", "Subscriptions", "Google Pay", hdfc.id, None, "UPI31201344"),
        (36, 1550, "debit", "Swiggy", "Hostel & exam week meals", "Food and Dining", "Google Pay", sbi.id, None, "UPI31204411"),
        (38, 2200, "debit", "Flipkart", "Backpack & mouse", "Shopping", "Credit Card", hdfc.id, None, "CC771200"),
        (40, 899, "debit", "JioFiber", "Monthly Wi-Fi broadband", "Utilities", "BHIM UPI", hdfc.id, None, "UPI31202901"),
        (65, 22000, "credit", "Freelance Python Project", "Dashboard UI task", "Other Income", "Bank Transfer", hdfc.id, None, "NEFT770122"),
        (66, 3100, "debit", "IRCTC", "Train ticket home", "Travel", "Paytm", hdfc.id, None, "UPI21209876"),
        (68, 1900, "debit", "Zomato", "Weekend dining", "Food and Dining", "PhonePe", sbi.id, None, "UPI21207711"),
    ]

    for days_ago, amt, ttype, merch, desc, cat, method, acct, to_acct, ref in sample_entries:
        dt = now - timedelta(days=days_ago)
        amt_paise = rupees_to_paise(amt)
        db.session.add(
            Transaction(
                user_id=current_user.id,
                account_id=acct,
                transfer_account_id=to_acct,
                amount_paise=amt_paise,
                transaction_type=ttype,
                merchant=merch,
                description=desc,
                category=cat,
                payment_method=method,
                transaction_date=dt,
                transaction_reference=ref,
                source="manual",
                status="completed",
                deduplication_key=build_deduplication_key(amt_paise, ttype, dt, ref),
            )
        )

    # Monthly Budgets
    budgets_seed = [
        ("Overall", 15000),
        ("Food and Dining", 3000),
        ("Shopping", 2500),
        ("Transportation", 1500),
        ("Subscriptions", 1000),
    ]
    for cat, amt in budgets_seed:
        db.session.add(
            Budget(
                user_id=current_user.id,
                category=cat,
                budget_amount_paise=rupees_to_paise(amt),
                month=now.month,
                year=now.year,
            )
        )

    db.session.add(
        Notification(
            user_id=current_user.id,
            message="Loaded synthetic demo data (2 accounts, 22 transactions, and 5 budgets).",
            notification_type="info",
        )
    )
    db.session.commit()
    flash("Synthetic demo data loaded! Explore your live dashboard.", "success")
    return redirect(url_for("dashboard.overview"))
