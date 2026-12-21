"""
backend/api.py - Dashboard Overview, SMS Integration Simulator, and REST API.

Provides:
1. Main Financial Dashboard (/dashboard)
2. SMS Integration & Simulator UI (/sms) with privacy controls, synthetic SMS
   testing, duplicate detection, and Android setup documentation.
3. Authenticated REST API (/api/v1/*) for Android companion sync and cross-device access.
"""

import json
import os
from functools import wraps
from typing import Optional

from flask import (
    Blueprint,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required

from backend.analytics import compute_dashboard_data
from backend.auth import hash_api_token
from backend.categorizer import categorizer
from backend.sms_parser import build_deduplication_key, parse_financial_sms
from backend.transactions import PAYMENT_METHODS, TRANSACTION_TYPES
from database import (
    BankAccount,
    Notification,
    SMSImportLog,
    Transaction,
    User,
    db,
    format_inr,
    rupees_to_paise,
    utc_now,
)

dashboard_bp = Blueprint("dashboard", __name__)
api_bp = Blueprint("api", __name__, url_prefix="/api/v1")


def _authenticate_api_request() -> Optional[User]:
    """Authenticate REST API calls via Bearer token, X-API-Key, or active session."""
    auth_header = request.headers.get("Authorization", "")
    raw_token = ""
    if auth_header.lower().startswith("bearer "):
        raw_token = auth_header[7:].strip()
    elif request.headers.get("X-API-Key"):
        raw_token = request.headers.get("X-API-Key", "").strip()

    if raw_token:
        token_hash = hash_api_token(raw_token)
        return User.query.filter_by(api_token_hash=token_hash).first()

    if current_user.is_authenticated:
        return current_user
    return None


def api_auth_required(fn):
    """Decorator enforcing valid API token or authenticated session on REST API routes."""

    @wraps(fn)
    def wrapper(*args, **kwargs):
        user = _authenticate_api_request()
        if not user:
            return (
                jsonify(
                    {
                        "error": "Unauthorized",
                        "message": "Provide a valid Bearer API token in Authorization header or log in.",
                    }
                ),
                401,
            )
        request.api_user = user  # type: ignore[attr-defined]
        return fn(*args, **kwargs)

    return wrapper


def _match_user_account(user_id: int, masked_account: Optional[str]) -> Optional[int]:
    """Match an extracted masked account (e.g., XX1234) to the user's tracked BankAccount."""
    if not masked_account:
        return None
    last4 = "".join(ch for ch in masked_account if ch.isdigit())[-4:]
    if not last4:
        return None
    accounts = BankAccount.query.filter_by(user_id=user_id).all()
    for acct in accounts:
        acct_digits = "".join(ch for ch in acct.masked_account if ch.isdigit())[-4:]
        if acct_digits == last4:
            return acct.id
    return None


def process_sms_for_user(user: User, raw_sms: str, source: str = "sms_simulator") -> dict:
    """
    Run the SMS parser, enforce consent & deduplication, store valid/failed/review
    records, and write a privacy-safe SMSImportLog without saving raw SMS text.
    """
    if not user.sms_sync_enabled:
        return {
            "status": "disabled",
            "message": "SMS integration is paused in your privacy settings. Enable it to import.",
        }

    parsed = parse_financial_sms(raw_sms)
    fingerprint = parsed["fingerprint"]

    # Check if exact SMS fingerprint or deduplication key already exists for this user
    existing_log = SMSImportLog.query.filter_by(
        user_id=user.id, message_fingerprint=fingerprint
    ).first()
    if existing_log:
        log = SMSImportLog(
            user_id=user.id,
            transaction_id=existing_log.transaction_id,
            message_fingerprint=fingerprint,
            processing_status="duplicate",
            parser_note="Duplicate SMS fingerprint detected and skipped.",
        )
        db.session.add(log)
        db.session.commit()
        return {
            "status": "duplicate",
            "message": "Duplicate SMS detected and skipped.",
            "parsed": parsed,
        }

    if parsed["status"] == "ignored_non_txn":
        log = SMSImportLog(
            user_id=user.id,
            transaction_id=None,
            message_fingerprint=fingerprint,
            processing_status="ignored_non_txn",
            parser_note=parsed["reason"],
        )
        db.session.add(log)
        db.session.commit()
        return {
            "status": "ignored_non_txn",
            "message": parsed["reason"],
            "parsed": parsed,
        }

    data = parsed["data"]
    existing_txn = Transaction.query.filter_by(
        user_id=user.id, deduplication_key=data["deduplication_key"]
    ).first()
    if existing_txn:
        log = SMSImportLog(
            user_id=user.id,
            transaction_id=existing_txn.id,
            message_fingerprint=fingerprint,
            processing_status="duplicate",
            parser_note="Duplicate transaction reference/amount/date detected.",
        )
        db.session.add(log)
        db.session.commit()
        return {
            "status": "duplicate",
            "message": "Duplicate transaction already recorded.",
            "parsed": parsed,
        }

    matched_acct_id = _match_user_account(user.id, data.get("masked_account"))

    txn = Transaction(
        user_id=user.id,
        account_id=matched_acct_id,
        amount_paise=data["amount_paise"],
        transaction_type=data["transaction_type"],
        merchant=data["merchant"],
        description=data["description"],
        category=data["category"],
        payment_method=data["payment_method"],
        transaction_date=data["transaction_date"],
        transaction_reference=data["transaction_reference"],
        source=source,
        status=data["txn_status"],
        deduplication_key=data["deduplication_key"],
    )
    db.session.add(txn)
    db.session.flush()

    log_status = (
        "failed_txn"
        if parsed["status"] == "failed_txn"
        else ("needs_review" if parsed["status"] == "needs_review" else "imported")
    )
    log = SMSImportLog(
        user_id=user.id,
        transaction_id=txn.id,
        message_fingerprint=fingerprint,
        processing_status=log_status,
        parser_note=parsed["reason"],
    )
    db.session.add(log)
    user.sms_last_sync_at = utc_now()

    if log_status == "imported":
        db.session.add(
            Notification(
                user_id=user.id,
                message=f"SMS Sync: {data['transaction_type'].title()} of {format_inr(data['amount_paise'])} at {data['merchant']} recorded.",
                notification_type="sms_sync",
            )
        )
    elif log_status == "needs_review":
        db.session.add(
            Notification(
                user_id=user.id,
                message=f"SMS Review Needed: {format_inr(data['amount_paise'])} flagged ({parsed['reason']}).",
                notification_type="sms_sync",
            )
        )

    db.session.commit()
    return {
        "status": log_status,
        "message": parsed["reason"],
        "transaction_id": txn.id,
        "parsed": parsed,
    }


@dashboard_bp.route("/dashboard")
@login_required
def overview():
    from backend.insights import generate_smart_insights
    from backend.savings import get_savings_summaries
    from backend.splits import get_pending_splits_overview
    from backend.subscriptions import get_subscription_summary

    data = compute_dashboard_data(current_user.id)
    notifications = (
        Notification.query.filter_by(user_id=current_user.id)
        .order_by(Notification.created_at.desc())
        .limit(5)
        .all()
    )

    # Dynamic optional dashboard widgets calculated strictly from DB records
    sub_summary = get_subscription_summary(current_user.id)
    savings_goals = get_savings_summaries(current_user.id)[:3]
    insights_data = generate_smart_insights(current_user.id)
    pending_splits = get_pending_splits_overview(current_user.id)

    completed_debits = Transaction.query.filter_by(
        user_id=current_user.id, transaction_type="debit", status="completed"
    ).all()
    merchant_totals = {}
    for t in completed_debits:
        merchant_totals[t.merchant] = merchant_totals.get(t.merchant, 0) + t.amount_paise
    top_merchants = [
        {"merchant": m, "amount": format_inr(amt)}
        for m, amt in sorted(merchant_totals.items(), key=lambda x: x[1], reverse=True)[:4]
    ]

    return render_template(
        "dashboard.html",
        summary=data["summary"],
        recent_transactions=data["recent_transactions"],
        charts_json=data["charts_json"],
        has_data=data["has_data"],
        notifications=notifications,
        latest_txn_id=data["recent_transactions"][0].id if data["recent_transactions"] else 0,
        upcoming_subscriptions=sub_summary["upcoming"][:4],
        savings_goals=savings_goals,
        forecast=insights_data["forecast"],
        unusual_alerts=insights_data["anomalies"],
        top_merchants=top_merchants,
        pending_splits=pending_splits,
        format_inr=format_inr,
    )


@dashboard_bp.route("/dashboard/live-data", methods=["GET"])
@login_required
def live_dashboard_data():
    """JSON polling endpoint so open Dashboard/Transactions views update automatically."""
    data = compute_dashboard_data(current_user.id)
    recent = data["recent_transactions"]
    notifications = (
        Notification.query.filter_by(user_id=current_user.id)
        .order_by(Notification.created_at.desc())
        .limit(5)
        .all()
    )
    unread_count = Notification.query.filter_by(
        user_id=current_user.id, is_read=False
    ).count()

    return jsonify(
        {
            "latest_txn_id": recent[0].id if recent else 0,
            "txn_count": data["summary"]["txn_count"],
            "has_data": data["has_data"],
            "summary": data["summary"],
            "charts": json.loads(data["charts_json"]),
            "unread_notifications_count": unread_count,
            "recent_transactions": [
                {
                    "id": t.id,
                    "date": t.transaction_date.strftime("%d %b %Y"),
                    "merchant": t.merchant,
                    "description": (t.description or "")[:35],
                    "category": t.category,
                    "payment_method": t.payment_method,
                    "transaction_type": t.transaction_type,
                    "amount_formatted": format_inr(t.amount_paise),
                    "status": t.status,
                }
                for t in recent
            ],
            "notifications": [
                {
                    "message": n.message,
                    "created_at": n.created_at.strftime("%d %b %H:%M"),
                }
                for n in notifications
            ],
        }
    )


@dashboard_bp.route("/notifications/mark-read", methods=["POST"])
@login_required
def mark_notifications_read():
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update(
        {"is_read": True}
    )
    db.session.commit()
    flash("Notifications marked as read.", "info")
    return redirect(request.referrer or url_for("dashboard.overview"))


@dashboard_bp.route("/sms", methods=["GET", "POST"])
@login_required
def sms_integration():
    sample_sms_path = os.path.join(
        os.path.dirname(os.path.dirname(__file__)), "data", "sample_sms.json"
    )
    sample_messages = []
    if os.path.exists(sample_sms_path):
        try:
            with open(sample_sms_path, "r", encoding="utf-8") as f:
                sample_messages = json.load(f)
        except Exception:
            sample_messages = []

    preview_result = None

    if request.method == "POST":
        action = request.form.get("action", "import_sms")

        if action == "toggle_sync":
            current_user.sms_sync_enabled = not current_user.sms_sync_enabled
            db.session.commit()
            state_label = "enabled" if current_user.sms_sync_enabled else "paused/disconnected"
            flash(f"SMS synchronization {state_label}.", "info")
            return redirect(url_for("dashboard.sms_integration"))

        raw_sms = (request.form.get("sms_text") or "").strip()
        if action == "preview_sms":
            preview_result = parse_financial_sms(raw_sms)
        elif action == "import_sms":
            res = process_sms_for_user(current_user, raw_sms, source="sms_simulator")
            if res["status"] == "imported":
                flash("SMS parsed and transaction imported into your dashboard!", "success")
            elif res["status"] == "needs_review":
                flash(
                    f"Transaction imported with 'Needs Review' flag: {res['message']}",
                    "warning",
                )
            elif res["status"] in ("failed_txn", "ignored_non_txn", "duplicate", "disabled"):
                flash(res["message"], "info")
            return redirect(url_for("dashboard.sms_integration"))

    logs = (
        SMSImportLog.query.filter_by(user_id=current_user.id)
        .order_by(SMSImportLog.imported_at.desc())
        .limit(20)
        .all()
    )
    imported_count = SMSImportLog.query.filter_by(
        user_id=current_user.id, processing_status="imported"
    ).count()

    return render_template(
        "sms.html",
        sample_messages=sample_messages,
        preview_result=preview_result,
        logs=logs,
        imported_count=imported_count,
        format_inr=format_inr,
    )


# ---------------- REST API v1 (Android / Cross-Device Sync) ----------------


@api_bp.route("/health", methods=["GET"])
def api_health():
    return jsonify({"status": "ok", "service": "FinSync API", "version": "1.0"})


@api_bp.route("/summary", methods=["GET"])
@api_auth_required
def api_summary():
    user: User = request.api_user  # type: ignore[attr-defined]
    data = compute_dashboard_data(user.id)
    return jsonify({"user": user.email, "summary": data["summary"]})


@api_bp.route("/transactions", methods=["GET", "POST"])
@api_auth_required
def api_transactions():
    user: User = request.api_user  # type: ignore[attr-defined]

    if request.method == "GET":
        txns = (
            Transaction.query.filter_by(user_id=user.id)
            .order_by(Transaction.transaction_date.desc())
            .limit(100)
            .all()
        )
        return jsonify(
            {
                "count": len(txns),
                "transactions": [
                    {
                        "id": t.id,
                        "amount": t.amount_float,
                        "type": t.transaction_type,
                        "merchant": t.merchant,
                        "description": t.description,
                        "category": t.category,
                        "payment_method": t.payment_method,
                        "date": t.transaction_date.isoformat(),
                        "reference": t.transaction_reference,
                        "source": t.source,
                        "status": t.status,
                    }
                    for t in txns
                ],
            }
        )

    payload = request.get_json(silent=True) or {}
    try:
        amt_paise = rupees_to_paise(payload.get("amount"))
        if amt_paise <= 0:
            raise ValueError
    except Exception:
        return jsonify({"error": "Invalid positive amount is required."}), 400

    txn_type = str(payload.get("transaction_type", "debit")).lower()
    if txn_type not in TRANSACTION_TYPES:
        return jsonify({"error": "Invalid transaction_type."}), 400

    merchant = str(payload.get("merchant") or "API Merchant").strip()
    description = str(payload.get("description") or "").strip()
    method = str(payload.get("payment_method") or "UPI (Unknown)").strip()
    if method not in PAYMENT_METHODS:
        method = "UPI (Unknown)"

    cat = payload.get("category")
    if not cat:
        cat, _ = categorizer.categorize(merchant, description, txn_type)

    txn_date = utc_now()
    ref = payload.get("transaction_reference")
    dkey = build_deduplication_key(amt_paise, txn_type, txn_date, ref, merchant=merchant)

    if Transaction.query.filter_by(user_id=user.id, deduplication_key=dkey).first():
        return jsonify({"status": "duplicate", "message": "Transaction already exists."}), 200

    txn = Transaction(
        user_id=user.id,
        amount_paise=amt_paise,
        transaction_type=txn_type,
        merchant=merchant,
        description=description,
        category=cat,
        payment_method=method,
        transaction_date=txn_date,
        transaction_reference=ref,
        source="api",
        status="completed",
        deduplication_key=dkey,
    )
    db.session.add(txn)
    db.session.commit()
    return jsonify({"status": "created", "transaction_id": txn.id}), 201


@api_bp.route("/sms-sync", methods=["POST"])
@api_auth_required
def api_sms_sync():
    """
    Receive structured transaction fields (preferred local Android extraction)
    OR synthetic SMS text for server-side parsing during testing.
    """
    user: User = request.api_user  # type: ignore[attr-defined]
    if not user.sms_sync_enabled:
        return jsonify({"status": "disabled", "message": "User disabled SMS sync."}), 403

    payload = request.get_json(silent=True) or {}

    # Option A: Structured payload sent from local Android extractor (privacy-preserving)
    if "amount" in payload and "transaction_type" in payload:
        try:
            amt_paise = rupees_to_paise(payload["amount"])
            if amt_paise <= 0:
                raise ValueError
        except Exception:
            return jsonify({"error": "Invalid amount."}), 400

        txn_type = str(payload["transaction_type"]).lower()
        if txn_type not in TRANSACTION_TYPES:
            return jsonify({"error": "Invalid transaction_type."}), 400

        merchant = str(payload.get("merchant") or "Unknown Merchant").strip()
        method = str(payload.get("payment_method") or "UPI (Unknown)").strip()
        if method not in PAYMENT_METHODS:
            method = "UPI (Unknown)"
        ref = payload.get("transaction_reference")
        masked = payload.get("masked_account")
        txn_date = utc_now()
        dkey = build_deduplication_key(amt_paise, txn_type, txn_date, ref, masked, merchant)

        if Transaction.query.filter_by(user_id=user.id, deduplication_key=dkey).first():
            return jsonify({"status": "duplicate"}), 200

        cat, _ = categorizer.categorize(merchant, payload.get("description", ""), txn_type)
        acct_id = _match_user_account(user.id, masked)
        txn = Transaction(
            user_id=user.id,
            account_id=acct_id,
            amount_paise=amt_paise,
            transaction_type=txn_type,
            merchant=merchant,
            description=str(payload.get("description") or "Synced from Android companion"),
            category=cat,
            payment_method=method,
            transaction_date=txn_date,
            transaction_reference=ref,
            source="api",
            status="completed",
            deduplication_key=dkey,
        )
        db.session.add(txn)
        user.sms_last_sync_at = utc_now()
        db.session.commit()
        return jsonify({"status": "imported", "transaction_id": txn.id}), 201

    # Option B: Raw/synthetic SMS text from JSON, form data, or plain text body
    raw_sms = (payload.get("sms_text") or request.form.get("sms_text") or "").strip()
    if not raw_sms:
        raw_body = request.get_data(as_text=True).strip()
        if raw_body:
            # Handle JSON-like body that had unescaped newlines from mobile automation apps
            if raw_body.startswith("{") and '"sms_text"' in raw_body:
                import re
                m = re.search(r'"sms_text"\s*:\s*"(.*)"\s*\}', raw_body, flags=re.DOTALL)
                raw_sms = m.group(1).strip() if m else raw_body
            elif not raw_body.startswith("{"):
                raw_sms = raw_body
    if not raw_sms:
        return jsonify({"error": "Provide either structured transaction fields or sms_text."}), 400

    res = process_sms_for_user(user, raw_sms, source="api")
    code = 201 if res["status"] in ("imported", "needs_review") else 200
    return jsonify(res), code
