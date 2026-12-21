"""
database.py - SQLAlchemy relational database models and money helpers for FinSync.

Monetary values are stored as exact integer paise (1 INR = 100 paise) to avoid
floating-point rounding errors in financial calculations.
"""

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from flask_login import UserMixin
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash

db = SQLAlchemy()


def utc_now() -> datetime:
    """Return current naive UTC datetime for consistent SQLite/PostgreSQL storage."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def rupees_to_paise(amount) -> int:
    """Convert a rupee amount (str, int, float, or Decimal) safely to integer paise."""
    if amount is None or amount == "":
        return 0
    dec = Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return int(dec * 100)


def paise_to_decimal(paise: int) -> Decimal:
    """Convert integer paise to a 2-decimal-place Decimal in rupees."""
    if paise is None:
        return Decimal("0.00")
    return (Decimal(int(paise)) / Decimal(100)).quantize(Decimal("0.01"))


def format_inr(paise: int) -> str:
    """Format integer paise nicely as Indian Rupees (e.g., ₹1,250.00)."""
    dec = paise_to_decimal(paise)
    sign = "-" if dec < 0 else ""
    abs_val = abs(dec)
    return f"{sign}₹{abs_val:,.2f}"


class User(UserMixin, db.Model):
    """Registered FinSync user account."""

    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    dark_mode = db.Column(db.Boolean, default=False, nullable=False)

    # Android / REST API integration settings (token stored as SHA-256 hash)
    api_token_hash = db.Column(db.String(128), nullable=True, index=True)
    api_token_prefix = db.Column(db.String(16), nullable=True)
    sms_sync_enabled = db.Column(db.Boolean, default=True, nullable=False)
    sms_last_sync_at = db.Column(db.DateTime, nullable=True)

    created_at = db.Column(db.DateTime, default=utc_now, nullable=False)

    # Relationships (cascade delete ensures full user data deletion works cleanly)
    accounts = db.relationship(
        "BankAccount", backref="user", lazy=True, cascade="all, delete-orphan"
    )
    transactions = db.relationship(
        "Transaction", backref="user", lazy=True, cascade="all, delete-orphan"
    )
    budgets = db.relationship(
        "Budget", backref="user", lazy=True, cascade="all, delete-orphan"
    )
    sms_logs = db.relationship(
        "SMSImportLog", backref="user", lazy=True, cascade="all, delete-orphan"
    )
    notifications = db.relationship(
        "Notification", backref="user", lazy=True, cascade="all, delete-orphan"
    )
    savings_goals = db.relationship(
        "SavingsGoal", backref="user", lazy=True, cascade="all, delete-orphan"
    )
    subscriptions = db.relationship(
        "Subscription", backref="user", lazy=True, cascade="all, delete-orphan"
    )
    expense_groups = db.relationship(
        "ExpenseGroup", backref="user", lazy=True, cascade="all, delete-orphan"
    )

    def set_password(self, password: str) -> None:
        """Hash and store the user's password securely using Werkzeug."""
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        """Verify a plaintext password against the stored hash."""
        return check_password_hash(self.password_hash, password)


class BankAccount(db.Model):
    """Manually tracked bank account or wallet (no bank credentials stored)."""

    __tablename__ = "bank_accounts"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    bank_name = db.Column(db.String(100), nullable=False)
    account_nickname = db.Column(db.String(100), nullable=False)
    masked_account = db.Column(db.String(20), nullable=False)  # e.g., XX1234
    account_type = db.Column(db.String(40), nullable=False, default="Savings")
    opening_balance_paise = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, default=utc_now, nullable=False)

    transactions = db.relationship(
        "Transaction",
        foreign_keys="Transaction.account_id",
        backref="account",
        lazy=True,
    )

    @property
    def opening_balance(self) -> Decimal:
        return paise_to_decimal(self.opening_balance_paise)


class Transaction(db.Model):
    """Unified financial transaction across UPI apps, bank accounts, cards, and cash."""

    __tablename__ = "transactions"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    account_id = db.Column(db.Integer, db.ForeignKey("bank_accounts.id"), nullable=True)
    # Optional destination account when transaction_type == 'transfer'
    transfer_account_id = db.Column(
        db.Integer, db.ForeignKey("bank_accounts.id"), nullable=True
    )

    amount_paise = db.Column(db.Integer, nullable=False)
    # Supported: debit, credit, refund, transfer
    transaction_type = db.Column(db.String(20), nullable=False)
    merchant = db.Column(db.String(120), nullable=False)
    description = db.Column(db.String(255), nullable=False, default="")
    category = db.Column(db.String(60), nullable=False, default="Others")
    payment_method = db.Column(db.String(60), nullable=False, default="UPI (Unknown)")
    transaction_date = db.Column(db.DateTime, nullable=False, default=utc_now, index=True)
    transaction_reference = db.Column(db.String(100), nullable=True)
    # Source: manual, sms_simulator, csv_import, api
    source = db.Column(db.String(40), nullable=False, default="manual")
    # Status: completed, failed, needs_review
    status = db.Column(db.String(30), nullable=False, default="completed")
    deduplication_key = db.Column(db.String(128), nullable=True, index=True)
    created_at = db.Column(db.DateTime, default=utc_now, nullable=False)

    transfer_account = db.relationship(
        "BankAccount", foreign_keys=[transfer_account_id], lazy=True
    )

    __table_args__ = (
        db.Index("ix_txn_user_date", "user_id", "transaction_date"),
    )

    @property
    def amount(self) -> Decimal:
        return paise_to_decimal(self.amount_paise)

    @property
    def amount_float(self) -> float:
        return float(self.amount)


class Budget(db.Model):
    """Monthly overall or category-specific spending budget."""

    __tablename__ = "budgets"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    category = db.Column(db.String(60), nullable=False)  # "Overall" or category name
    budget_amount_paise = db.Column(db.Integer, nullable=False)
    month = db.Column(db.Integer, nullable=False)
    year = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, default=utc_now, nullable=False)

    __table_args__ = (
        db.UniqueConstraint(
            "user_id", "category", "month", "year", name="uq_user_budget_period"
        ),
    )

    @property
    def budget_amount(self) -> Decimal:
        return paise_to_decimal(self.budget_amount_paise)


class SMSImportLog(db.Model):
    """Privacy-preserving log of SMS parsing attempts (does not store raw SMS text)."""

    __tablename__ = "sms_import_logs"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    transaction_id = db.Column(
        db.Integer, db.ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True
    )
    message_fingerprint = db.Column(db.String(128), nullable=False, index=True)
    # Status: imported, duplicate, failed_txn, ignored_non_txn, needs_review
    processing_status = db.Column(db.String(40), nullable=False)
    parser_note = db.Column(db.String(255), nullable=True)
    imported_at = db.Column(db.DateTime, default=utc_now, nullable=False)


class Notification(db.Model):
    """In-app alerts for budgets, SMS imports, and financial insights."""

    __tablename__ = "notifications"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    message = db.Column(db.String(255), nullable=False)
    notification_type = db.Column(db.String(40), nullable=False, default="info")
    is_read = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=utc_now, nullable=False)


class SavingsGoal(db.Model):
    """Personal savings goal with target amount, deadline, and contribution history."""

    __tablename__ = "savings_goals"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    target_amount_paise = db.Column(db.Integer, nullable=False)
    current_amount_paise = db.Column(db.Integer, nullable=False, default=0)
    target_date = db.Column(db.Date, nullable=True)
    notes = db.Column(db.String(255), nullable=False, default="")
    created_at = db.Column(db.DateTime, default=utc_now, nullable=False)

    contributions = db.relationship(
        "SavingsContribution",
        backref="goal",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="SavingsContribution.contributed_at.desc()",
    )

    @property
    def target_amount(self) -> Decimal:
        return paise_to_decimal(self.target_amount_paise)

    @property
    def current_amount(self) -> Decimal:
        return paise_to_decimal(self.current_amount_paise)


class SavingsContribution(db.Model):
    """Individual deposit/withdrawal contribution entry toward a savings goal."""

    __tablename__ = "savings_contributions"

    id = db.Column(db.Integer, primary_key=True)
    goal_id = db.Column(
        db.Integer, db.ForeignKey("savings_goals.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    amount_paise = db.Column(db.Integer, nullable=False)
    note = db.Column(db.String(200), nullable=False, default="")
    contributed_at = db.Column(db.DateTime, default=utc_now, nullable=False)


class Subscription(db.Model):
    """Confirmed or manually tracked recurring subscription with renewal reminders."""

    __tablename__ = "subscriptions"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    merchant = db.Column(db.String(120), nullable=False)
    category = db.Column(db.String(60), nullable=False, default="Subscriptions")
    amount_paise = db.Column(db.Integer, nullable=False)
    # Billing cycle: weekly, monthly, quarterly, yearly
    billing_cycle = db.Column(db.String(20), nullable=False, default="monthly")
    next_renewal_date = db.Column(db.Date, nullable=False)
    reminder_days = db.Column(db.Integer, nullable=False, default=3)
    # Status: active, paused, cancelled
    status = db.Column(db.String(20), nullable=False, default="active")
    source_detected = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=utc_now, nullable=False)

    @property
    def amount(self) -> Decimal:
        return paise_to_decimal(self.amount_paise)


class ExpenseGroup(db.Model):
    """Group for splitting shared expenses (hostel, trips, outings) without real payment processing."""

    __tablename__ = "expense_groups"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.String(255), nullable=False, default="")
    created_at = db.Column(db.DateTime, default=utc_now, nullable=False)

    participants = db.relationship(
        "GroupParticipant", backref="group", lazy=True, cascade="all, delete-orphan"
    )
    expenses = db.relationship(
        "GroupExpense",
        backref="group",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="GroupExpense.expense_date.desc()",
    )
    settlements = db.relationship(
        "GroupSettlement",
        backref="group",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="GroupSettlement.settled_at.desc()",
    )


class GroupParticipant(db.Model):
    """Participant inside an ExpenseGroup."""

    __tablename__ = "group_participants"

    id = db.Column(db.Integer, primary_key=True)
    group_id = db.Column(
        db.Integer, db.ForeignKey("expense_groups.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name = db.Column(db.String(80), nullable=False)
    is_owner = db.Column(db.Boolean, default=False, nullable=False)


class GroupExpense(db.Model):
    """A shared expense paid by one participant and split equally or unequally."""

    __tablename__ = "group_expenses"

    id = db.Column(db.Integer, primary_key=True)
    group_id = db.Column(
        db.Integer, db.ForeignKey("expense_groups.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    description = db.Column(db.String(180), nullable=False)
    total_amount_paise = db.Column(db.Integer, nullable=False)
    paid_by_participant_id = db.Column(
        db.Integer, db.ForeignKey("group_participants.id", ondelete="CASCADE"), nullable=False
    )
    split_type = db.Column(db.String(20), nullable=False, default="equal")
    expense_date = db.Column(db.DateTime, default=utc_now, nullable=False)
    created_at = db.Column(db.DateTime, default=utc_now, nullable=False)

    paid_by = db.relationship("GroupParticipant", foreign_keys=[paid_by_participant_id], lazy=True)
    splits = db.relationship(
        "GroupExpenseSplit", backref="expense", lazy=True, cascade="all, delete-orphan"
    )


class GroupExpenseSplit(db.Model):
    """Individual participant's owed share for a GroupExpense."""

    __tablename__ = "group_expense_splits"

    id = db.Column(db.Integer, primary_key=True)
    expense_id = db.Column(
        db.Integer, db.ForeignKey("group_expenses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    participant_id = db.Column(
        db.Integer, db.ForeignKey("group_participants.id", ondelete="CASCADE"), nullable=False
    )
    share_amount_paise = db.Column(db.Integer, nullable=False)
    participant = db.relationship("GroupParticipant", foreign_keys=[participant_id], lazy=True)


class GroupSettlement(db.Model):
    """Recorded manual repayment between two participants in a group."""

    __tablename__ = "group_settlements"

    id = db.Column(db.Integer, primary_key=True)
    group_id = db.Column(
        db.Integer, db.ForeignKey("expense_groups.id", ondelete="CASCADE"), nullable=False, index=True
    )
    from_participant_id = db.Column(
        db.Integer, db.ForeignKey("group_participants.id", ondelete="CASCADE"), nullable=False
    )
    to_participant_id = db.Column(
        db.Integer, db.ForeignKey("group_participants.id", ondelete="CASCADE"), nullable=False
    )
    amount_paise = db.Column(db.Integer, nullable=False)
    note = db.Column(db.String(160), nullable=False, default="Settled manually")
    settled_at = db.Column(db.DateTime, default=utc_now, nullable=False)

    from_participant = db.relationship("GroupParticipant", foreign_keys=[from_participant_id], lazy=True)
    to_participant = db.relationship("GroupParticipant", foreign_keys=[to_participant_id], lazy=True)
