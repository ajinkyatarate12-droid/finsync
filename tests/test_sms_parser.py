"""tests/test_sms_parser.py - SMS Regex Extraction, Exclusion, and Deduplication Tests."""

from backend.api import process_sms_for_user
from backend.sms_parser import parse_financial_sms
from database import SMSImportLog, Transaction, User, db


def test_parse_standard_upi_sms_unknown_platform():
    sms = "INR 500.00 debited from A/c XX1234 towards UPI payment to ABC STORE."
    res = parse_financial_sms(sms)
    assert res["status"] == "valid"
    data = res["data"]
    assert data["amount_paise"] == 50000
    assert data["transaction_type"] == "debit"
    assert data["masked_account"] == "XX1234"
    assert data["merchant"] == "ABC STORE"
    # Must NOT invent Google Pay / PhonePe when SMS only mentions generic UPI
    assert data["payment_method"] == "UPI (Unknown)"


def test_parse_explicit_upi_app_and_refund():
    sms_gpay = "Rs.340.00 debited from A/c XX5678 on 09-12-26 to Swiggy via Google Pay. UPI Ref 412398765432."
    res = parse_financial_sms(sms_gpay)
    assert res["status"] == "valid"
    assert res["data"]["payment_method"] == "Google Pay"
    assert res["data"]["category"] == "Food and Dining"
    assert res["data"]["transaction_reference"] == "412398765432"

    sms_refund = "Refund of Rs. 499.00 from Amazon has been credited to your HDFC Bank A/c XX1234."
    res_ref = parse_financial_sms(sms_refund)
    assert res_ref["status"] == "valid"
    assert res_ref["data"]["transaction_type"] == "refund"
    assert res_ref["data"]["bank_name"] == "HDFC"


def test_exclude_otp_promo_and_failed_transactions():
    otp = "482910 is your OTP for HDFC Bank transaction of INR 1,500.00. Do not share."
    assert parse_financial_sms(otp)["status"] == "ignored_non_txn"

    promo = "Pre-approved loan up to Rs 5,00,000! Click here to apply now."
    assert parse_financial_sms(promo)["status"] == "ignored_non_txn"

    failed = "UPI txn of Rs. 950.00 from A/c XX5678 to Zomato via PhonePe FAILED due to insufficient funds."
    res_failed = parse_financial_sms(failed)
    assert res_failed["status"] == "failed_txn"
    assert res_failed["data"]["txn_status"] == "failed"


def test_duplicate_detection_in_sms_import(app):
    with app.app_context():
        user = User(name="SMS User", email="sms@example.com")
        user.set_password("Password123")
        db.session.add(user)
        db.session.commit()

        sms = "INR 260.00 debited from A/c XX1234 towards Uber via PhonePe. Ref 99887766."
        first = process_sms_for_user(user, sms)
        assert first["status"] == "imported"

        second = process_sms_for_user(user, sms)
        assert second["status"] == "duplicate"

        assert Transaction.query.filter_by(user_id=user.id).count() == 1
        assert SMSImportLog.query.filter_by(user_id=user.id).count() == 2


def test_parse_sbi_friend_transfer_sms():
    sms = "Dear UPI user A/C X1234 debited by 1.0 on date 11Dec26 trf to RAHUL SHARMA Refno 412345678901 -SBI"
    res = parse_financial_sms(sms)
    assert res["status"] == "valid"
    assert res["data"]["amount_paise"] == 100
    assert res["data"]["transaction_type"] == "debit"
    assert res["data"]["merchant"] == "RAHUL SHARMA"
    assert res["data"]["transaction_reference"] == "412345678901"
    assert res["data"]["bank_name"] == "SBI"
