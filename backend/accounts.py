"""
backend/accounts.py - Multiple Bank Account Management for FinSync.

Tracks manual bank accounts without storing any banking credentials,
full account numbers, PINs, or OTPs. Computes dynamic account balances
from opening balance + credits/refunds - debits and handles internal transfers
without double-counting across the user's net worth.
"""

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from database import BankAccount, Transaction, db, format_inr, rupees_to_paise

accounts_bp = Blueprint("accounts", __name__)

ACCOUNT_TYPES = ["Savings", "Current", "Salary", "Student", "Digital Wallet"]


def compute_account_metrics(account: BankAccount) -> dict:
    """Calculate live balance, credits, debits, and count for a single bank account."""
    txns = Transaction.query.filter(
        Transaction.user_id == account.user_id,
        Transaction.status == "completed",
        (Transaction.account_id == account.id)
        | (Transaction.transfer_account_id == account.id),
    ).all()

    total_credits_paise = 0
    total_debits_paise = 0

    for txn in txns:
        if txn.transaction_type in ("credit", "refund") and txn.account_id == account.id:
            total_credits_paise += txn.amount_paise
        elif txn.transaction_type == "debit" and txn.account_id == account.id:
            total_debits_paise += txn.amount_paise
        elif txn.transaction_type == "transfer":
            if txn.account_id == account.id:
                total_debits_paise += txn.amount_paise
            if txn.transfer_account_id == account.id:
                total_credits_paise += txn.amount_paise

    current_balance_paise = (
        account.opening_balance_paise + total_credits_paise - total_debits_paise
    )

    return {
        "account": account,
        "txn_count": len(txns),
        "credits_paise": total_credits_paise,
        "debits_paise": total_debits_paise,
        "current_balance_paise": current_balance_paise,
        "current_balance_formatted": format_inr(current_balance_paise),
        "credits_formatted": format_inr(total_credits_paise),
        "debits_formatted": format_inr(total_debits_paise),
    }


@accounts_bp.route("/accounts", methods=["GET", "POST"])
@login_required
def manage_accounts():
    if request.method == "POST":
        action = request.form.get("action", "add")

        if action == "add":
            bank_name = (request.form.get("bank_name") or "").strip()
            nickname = (request.form.get("account_nickname") or "").strip()
            masked = (request.form.get("masked_account") or "").strip().upper()
            acct_type = (request.form.get("account_type") or "Savings").strip()
            opening_raw = request.form.get("opening_balance") or "0"

            if not bank_name or not nickname or not masked:
                flash("Bank name, nickname, and masked digits are required.", "error")
                return redirect(url_for("accounts.manage_accounts"))

            # Enforce masking: keep only last 4 digits prefixed with XX if user typed digits
            digits_only = "".join(ch for ch in masked if ch.isdigit())
            if len(digits_only) > 4:
                flash(
                    "For your security, only enter the last 4 digits (e.g., XX1234), never full account numbers.",
                    "error",
                )
                return redirect(url_for("accounts.manage_accounts"))
            if digits_only and not masked.startswith("XX"):
                masked = f"XX{digits_only.zfill(4)[-4:]}"

            try:
                opening_paise = rupees_to_paise(opening_raw)
            except Exception:
                flash("Invalid opening balance amount.", "error")
                return redirect(url_for("accounts.manage_accounts"))

            account = BankAccount(
                user_id=current_user.id,
                bank_name=bank_name,
                account_nickname=nickname,
                masked_account=masked,
                account_type=acct_type if acct_type in ACCOUNT_TYPES else "Savings",
                opening_balance_paise=opening_paise,
            )
            db.session.add(account)
            db.session.commit()
            flash(f"Added {nickname} ({bank_name}).", "success")

        elif action == "edit":
            acct_id = request.form.get("account_id", type=int)
            account = BankAccount.query.filter_by(
                id=acct_id, user_id=current_user.id
            ).first()
            if not account:
                flash("Account not found.", "error")
                return redirect(url_for("accounts.manage_accounts"))

            bank_name = (request.form.get("bank_name") or "").strip()
            nickname = (request.form.get("account_nickname") or "").strip()
            acct_type = (request.form.get("account_type") or "Savings").strip()
            opening_raw = request.form.get("opening_balance") or "0"

            if bank_name:
                account.bank_name = bank_name
            if nickname:
                account.account_nickname = nickname
            if acct_type in ACCOUNT_TYPES:
                account.account_type = acct_type
            try:
                account.opening_balance_paise = rupees_to_paise(opening_raw)
            except Exception:
                flash("Invalid opening balance amount.", "error")
                return redirect(url_for("accounts.manage_accounts"))

            db.session.commit()
            flash("Account details updated.", "success")

        elif action == "delete":
            acct_id = request.form.get("account_id", type=int)
            account = BankAccount.query.filter_by(
                id=acct_id, user_id=current_user.id
            ).first()
            if not account:
                flash("Account not found.", "error")
            else:
                # Detach transactions safely instead of losing transaction history
                Transaction.query.filter_by(
                    user_id=current_user.id, account_id=account.id
                ).update({"account_id": None})
                Transaction.query.filter_by(
                    user_id=current_user.id, transfer_account_id=account.id
                ).update({"transfer_account_id": None})
                db.session.delete(account)
                db.session.commit()
                flash("Bank account removed (associated transactions preserved).", "info")

        return redirect(url_for("accounts.manage_accounts"))

    accounts = (
        BankAccount.query.filter_by(user_id=current_user.id)
        .order_by(BankAccount.created_at.asc())
        .all()
    )
    account_cards = [compute_account_metrics(acct) for acct in accounts]
    combined_balance_paise = sum(c["current_balance_paise"] for c in account_cards)

    selected_acct_id = request.args.get("account_id", type=int)
    selected_history = []
    selected_account = None
    if selected_acct_id:
        selected_account = BankAccount.query.filter_by(
            id=selected_acct_id, user_id=current_user.id
        ).first()
        if selected_account:
            selected_history = (
                Transaction.query.filter(
                    Transaction.user_id == current_user.id,
                    (Transaction.account_id == selected_account.id)
                    | (Transaction.transfer_account_id == selected_account.id),
                )
                .order_by(Transaction.transaction_date.desc())
                .limit(25)
                .all()
            )

    return render_template(
        "accounts.html",
        account_cards=account_cards,
        account_types=ACCOUNT_TYPES,
        combined_balance=format_inr(combined_balance_paise),
        selected_account=selected_account,
        selected_history=selected_history,
    )
