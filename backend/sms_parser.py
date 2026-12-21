"""
backend/sms_parser.py - Synthetic Financial SMS Parsing Engine for FinSync.

Parses bank and UPI notification SMS messages using regular expressions while
filtering out OTPs, promotional messages, and non-transaction alerts.
Designed to preserve privacy: generates a SHA-256 fingerprint for deduplication
without storing raw SMS content in the database.
"""

import hashlib
import re
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, Optional

from backend.categorizer import categorizer
from database import rupees_to_paise, utc_now

# Non-transaction patterns that MUST be excluded immediately
NON_TRANSACTION_PATTERNS = [
    r"\botp\b",
    r"\bone\s*time\s*password\b",
    r"\bverification\s*code\b",
    r"\bdo\s*not\s*share\b",
    r"\blogin\s*code\b",
    r"\bcvv\b",
    r"\bpin\s*reset\b",
    r"\bpre-?approved\s*loan\b",
    r"\bapply\s*now\b",
    r"\bcashback\s*offer\b",
    r"\bwin\s*upto\b",
    r"\bpromo\b",
    r"\bclick\s*here\b",
    r"\be-?statement\s*is\s*ready\b",
]

FAILED_PATTERNS = [
    r"\bfailed\b",
    r"\bdeclined\b",
    r"\bunsuccessful\b",
    r"\bcancelled\b",
    r"\brejected\b",
    r"\binsufficient\s*funds\b",
    r"\bcould\s*not\s*be\s*processed\b",
]

REFUND_PATTERNS = [
    r"\brefund(?:ed)?\b",
    r"\breversal\b",
    r"\breversed\b",
    r"\bcashback\s*credited\b",
]

DEBIT_PATTERNS = [
    r"\bdebited\b",
    r"\bspent\b",
    r"\bpaid\b",
    r"\bwithdrawn\b",
    r"\bpurchase\b",
    r"\bsent\b",
    r"\bdeducted\b",
    r"\bdr\b",
]

CREDIT_PATTERNS = [
    r"\bcredited\b",
    r"\breceived\b",
    r"\bdeposited\b",
    r"\bcr\b",
]

# Known Indian banks to detect from SMS text
KNOWN_BANKS = [
    "HDFC", "ICICI", "SBI", "State Bank", "Axis", "Kotak", "IndusInd",
    "Yes Bank", "IDFC", "Bank of Baroda", "BOB", "PNB", "Canara",
    "Union Bank", "Federal", "RBL", "AU Small Finance", "Paytm Payments Bank",
]

# UPI app identifiers — ONLY assigned when explicitly present in the message
UPI_APP_KEYWORDS = {
    "Google Pay": ["google pay", "gpay", "g-pay", "okicici", "okaxis", "okhdfcbank", "oksbi"],
    "PhonePe": ["phonepe", "ybl", "ibl", "axl"],
    "Paytm": ["paytm"],
    "BHIM UPI": ["bhim", "@upi"],
}


def compute_message_fingerprint(raw_text: str) -> str:
    """Return a SHA-256 hash of normalized SMS text so raw SMS need not be stored."""
    normalized = re.sub(r"\s+", " ", (raw_text or "").strip().lower())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def build_deduplication_key(
    amount_paise: int,
    transaction_type: str,
    txn_date: datetime,
    reference: Optional[str] = None,
    masked_account: Optional[str] = None,
    merchant: Optional[str] = None,
) -> str:
    """Create a deterministic deduplication key for SMS, CSV, and API imports."""
    if reference:
        base = f"ref:{reference.strip().upper()}:{amount_paise}:{transaction_type}"
    else:
        date_key = txn_date.strftime("%Y-%m-%d")
        acct_key = (masked_account or "NA").upper()
        merch_key = re.sub(r"\s+", "", (merchant or "UNKNOWN").upper())[:20]
        base = f"fallback:{date_key}:{amount_paise}:{transaction_type}:{acct_key}:{merch_key}"
    return hashlib.sha256(base.encode("utf-8")).hexdigest()


def _extract_amount_paise(text: str) -> Optional[int]:
    """Extract currency amount in INR / Rs / ₹ (or 'debited/credited by X') and return integer paise."""
    patterns = [
        r"(?:INR|Rs\.?|₹)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)",
        r"([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(?:INR|Rs\.?)",
        r"(?:debited|credited)\s+by\s+(?:INR|Rs\.?|₹)?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)",
    ]
    for pat in patterns:
        match = re.search(pat, text, flags=re.IGNORECASE)
        if match:
            cleaned = match.group(1).replace(",", "")
            try:
                val = Decimal(cleaned)
                if val > 0:
                    return rupees_to_paise(val)
            except Exception:
                continue
    return None


def _extract_masked_account(text: str) -> Optional[str]:
    """Extract masked account or card digits like XX1234, X4321, or *9876."""
    patterns = [
        r"(?:A/c|Ac|Acct|Account|Card)\s*(?:no\.?|ending|with)?\s*[:#-]?\s*([Xx*]{1,6}\d{3,4})",
        r"(?:A/c|Ac|Acct|Account|Card)\s*(?:ending|no\.?)\s*(\d{4})",
        r"\b([Xx]{2,4}\d{3,4})\b",
    ]
    for pat in patterns:
        match = re.search(pat, text, flags=re.IGNORECASE)
        if match:
            token = match.group(1).upper()
            if token.isdigit():
                return f"XX{token}"
            return token
    return None


def _extract_reference(text: str) -> Optional[str]:
    """Extract UPI RRN / Ref / Refno / UTR number when present."""
    patterns = [
        r"(?:UPI\s*Ref(?:\s*No\.?)?|Ref\s*No\.?|Refno|Ref|UTR|RRN|Txn\s*ID|UPI)\s*[:#-]?\s*([A-Za-z0-9]{6,22})",
    ]
    for pat in patterns:
        match = re.search(pat, text, flags=re.IGNORECASE)
        if match:
            return match.group(1).upper()
    return None


def _extract_bank_name(text: str) -> Optional[str]:
    """Identify bank name from SMS body using word boundaries (avoid VPA handle false positives)."""
    for bank in KNOWN_BANKS:
        if re.search(rf"\b{re.escape(bank)}\b", text, flags=re.IGNORECASE):
            return "SBI" if bank.lower() == "state bank" else bank
    return None


def _extract_date(text: str, fallback: Optional[datetime] = None) -> datetime:
    """Parse common Indian banking SMS date formats (DD-MM-YY, DD/MM/YYYY, DD-Mon-YY)."""
    date_patterns = [
        (r"\b(\d{2}[-/]\d{2}[-/]\d{4})\b", ["%d-%m-%Y", "%d/%m/%Y"]),
        (r"\b(\d{2}[-/]\d{2}[-/]\d{2})\b", ["%d-%m-%y", "%d/%m/%y"]),
        (r"\b(\d{2}[-/\s][A-Za-z]{3}[-/\s]\d{2,4})\b", ["%d-%b-%Y", "%d-%b-%y", "%d %b %Y", "%d %b %y"]),
        (r"\b(\d{2}[A-Za-z]{3}\d{2,4})\b", ["%d%b%Y", "%d%b%y"]),
        (r"\b(\d{4}-\d{2}-\d{2})\b", ["%Y-%m-%d"]),
    ]
    for pat, fmts in date_patterns:
        match = re.search(pat, text)
        if match:
            raw_date = match.group(1)
            for fmt in fmts:
                try:
                    parsed = datetime.strptime(raw_date, fmt)
                    now = fallback or utc_now()
                    return parsed.replace(hour=now.hour, minute=now.minute, second=now.second)
                except ValueError:
                    continue
    return fallback or utc_now()


def _extract_payment_method(text: str) -> str:
    """
    Determine payment method strictly from evidence in the SMS text.
    Never invents a specific UPI app if the text does not indicate one.
    """
    lower = text.lower()
    is_upi = "upi" in lower or "vpa" in lower or "@" in lower

    # Check explicit UPI platform keywords
    for app_name, indicators in UPI_APP_KEYWORDS.items():
        if any(ind in lower for ind in indicators):
            return app_name

    if is_upi:
        return "UPI (Unknown)"
    if "debit card" in lower or "atm" in lower or "pos " in lower:
        return "Debit Card"
    if "credit card" in lower:
        return "Credit Card"
    if any(k in lower for k in ["neft", "imps", "rtgs", "netbanking", "bank transfer"]):
        return "Bank Transfer"
    if "cash" in lower:
        return "Cash"
    return "Bank Transfer"


def _extract_merchant(text: str) -> str:
    """Extract merchant, payee, or friend name/VPA from common SMS prepositions."""
    patterns = [
        r"(?:UPI\s+payment\s+to|paid\s+to|sent\s+to|transferred\s+to|trf\s+to)\s+([A-Za-z0-9 &._@-]{2,45}?)(?:\s+(?:on|via|Refno|Ref|UPI|Avl|Bal|from|through|using)|[.\n,;]|$)",
        r"(?:towards|at|to)\s+([A-Za-z0-9 &._@-]{2,45}?)(?:\s+(?:on|via|Refno|Ref|UPI|Avl|Bal|from|through|using)|[.\n,;]|$)",
        r"(?:from|by)\s+([A-Za-z0-9 &._@-]{2,45}?)(?:\s+(?:on|via|Refno|Ref|UPI|Avl|Bal|to)|[.\n,;]|$)",
        r"VPA\s+([A-Za-z0-9._-]+@[A-Za-z0-9]+)",
    ]
    for pat in patterns:
        match = re.search(pat, text, flags=re.IGNORECASE)
        if match:
            candidate = match.group(1).strip(" .-:")
            # Ignore false captures that look like "UPI" or "A/c XX1234"
            if candidate and not re.match(r"^(?:upi|a/c|xx\d+|rs|inr)$", candidate, re.I):
                return candidate[:80]
    return "Unknown Merchant"


def parse_financial_sms(raw_sms: str, reference_time: Optional[datetime] = None) -> Dict[str, Any]:
    """
    Parse a synthetic bank or UPI SMS string into structured transaction fields.

    Returns a dict with:
      - status: 'valid', 'failed_txn', 'ignored_non_txn', or 'needs_review'
      - reason: explanation string
      - data: structured fields when applicable
      - fingerprint: SHA-256 hash of raw SMS
    """
    text = (raw_sms or "").strip()
    fingerprint = compute_message_fingerprint(text)

    if not text or len(text) < 10:
        return {
            "status": "ignored_non_txn",
            "reason": "Message is empty or too short to be a financial alert.",
            "fingerprint": fingerprint,
            "data": None,
        }

    lower = text.lower()

    # 1. Exclude OTPs, verification codes, and promotional alerts
    for pat in NON_TRANSACTION_PATTERNS:
        if re.search(pat, lower):
            return {
                "status": "ignored_non_txn",
                "reason": "Excluded OTP, security alert, or promotional message.",
                "fingerprint": fingerprint,
                "data": None,
            }

    # 2. Extract amount — required for any financial transaction
    amount_paise = _extract_amount_paise(text)
    if not amount_paise:
        return {
            "status": "ignored_non_txn",
            "reason": "No valid transaction amount detected.",
            "fingerprint": fingerprint,
            "data": None,
        }

    # 3. Detect failed transactions (excluded from completed spending)
    is_failed = any(re.search(pat, lower) for pat in FAILED_PATTERNS)

    # 4. Determine transaction type (refund, debit, credit)
    txn_type = None
    if any(re.search(pat, lower) for pat in REFUND_PATTERNS):
        txn_type = "refund"
    elif any(re.search(pat, lower) for pat in DEBIT_PATTERNS):
        txn_type = "debit"
    elif any(re.search(pat, lower) for pat in CREDIT_PATTERNS):
        txn_type = "credit"

    uncertain_reasons = []
    if txn_type is None:
        txn_type = "debit"
        uncertain_reasons.append("Transaction direction (debit/credit) was ambiguous")

    masked_account = _extract_masked_account(text)
    bank_name = _extract_bank_name(text)
    reference = _extract_reference(text)
    txn_date = _extract_date(text, fallback=reference_time)
    payment_method = _extract_payment_method(text)
    merchant = _extract_merchant(text)

    if merchant == "Unknown Merchant":
        uncertain_reasons.append("Merchant name could not be confidently extracted")

    category, cat_method = categorizer.categorize(
        merchant=merchant, description=text[:140], transaction_type=txn_type
    )

    dedup_key = build_deduplication_key(
        amount_paise=amount_paise,
        transaction_type=txn_type,
        txn_date=txn_date,
        reference=reference,
        masked_account=masked_account,
        merchant=merchant,
    )

    if is_failed:
        status = "failed_txn"
        reason = "Detected failed/declined transaction; excluded from completed spending."
    elif uncertain_reasons:
        status = "needs_review"
        reason = "; ".join(uncertain_reasons)
    else:
        status = "valid"
        reason = f"Parsed cleanly (category matched via {cat_method})."

    return {
        "status": status,
        "reason": reason,
        "fingerprint": fingerprint,
        "data": {
            "amount_paise": amount_paise,
            "amount": float(Decimal(amount_paise) / Decimal(100)),
            "transaction_type": txn_type,
            "merchant": merchant,
            "description": f"Imported via SMS ({bank_name or 'Bank'} {masked_account or ''})".strip(),
            "category": category,
            "payment_method": payment_method,
            "bank_name": bank_name,
            "masked_account": masked_account,
            "transaction_date": txn_date,
            "transaction_reference": reference,
            "deduplication_key": dedup_key,
            "txn_status": "failed" if is_failed else ("needs_review" if status == "needs_review" else "completed"),
        },
    }
