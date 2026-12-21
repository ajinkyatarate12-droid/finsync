"""
backend/importer.py - Smart Import Engine for FinSync.

Supports local extraction and validation for:
  1. UPI payment screenshots (.png, .jpg, .jpeg, .webp) via OpenCV + Pillow + EasyOCR
  2. Shopping receipts (.png, .jpg, .jpeg, .webp) via OpenCV + Pillow + EasyOCR
  3. Bank statement PDFs (.pdf) via pdfplumber (HDFC, SBI, ICICI, Kotak, Axis, FinSync PDFs)
  4. CSV files (.csv) via Python csv
  5. Excel workbooks (.xlsx, .xls) via Pandas + openpyxl

All extracted rows go through RapidFuzz intelligent duplicate detection and an
editable preview table before saving to the user's isolated SQLAlchemy records.
"""

import csv
import io
import os
import re
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

import pandas as pd
import pdfplumber
from flask import (
    Blueprint,
    Response,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user, login_required
from PIL import Image, ImageDraw
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from backend.categorizer import CATEGORIES, categorizer
from backend.duplicate_detector import evaluate_duplicate
from backend.sms_parser import _extract_payment_method, build_deduplication_key
from backend.transactions import PAYMENT_METHODS, TRANSACTION_TYPES
from database import BankAccount, Transaction, db, rupees_to_paise, utc_now

importer_bp = Blueprint("importer", __name__)

_OCR_READER = None

_DATE_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%d-%m-%Y",
    "%d/%m/%Y",
    "%d-%b-%Y",
    "%d %b %Y",
    "%d-%B-%Y",
    "%d %B %Y",
    "%d-%b-%y",
    "%d %b %y",
    "%d/%m/%y",
    "%d-%m-%y",
)

_LINE_DATE_REGEX = re.compile(
    r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|\d{1,2}[-\s][A-Za-z]{3,9}[-\s]\d{2,4})\b"
)


def _get_ocr_reader():
    """Lazily initialize EasyOCR Reader only when OCR is actually used."""
    global _OCR_READER
    if _OCR_READER is None:
        import easyocr

        _OCR_READER = easyocr.Reader(["en"], gpu=False, verbose=False)
    return _OCR_READER


def _parse_statement_date(raw: str) -> datetime:
    raw = (raw or "").strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    raise ValueError(f"Unrecognized date format: '{raw}'")


def _auto_guess_column(headers: List[str], candidates: List[str]) -> str:
    lower_map = {h.strip().lower(): h for h in headers}
    for cand in candidates:
        for h_low, h_orig in lower_map.items():
            if cand in h_low:
                return h_orig
    return ""


def _clean_amount_str(raw: str) -> str:
    return (
        (raw or "")
        .replace(",", "")
        .replace("₹", "")
        .replace("Rs.", "")
        .replace("Rs", "")
        .replace("INR", "")
        .strip()
    )


def _try_parse_positive_paise(raw: str) -> int:
    cleaned = _clean_amount_str(raw)
    if not cleaned:
        return 0
    cleaned = re.sub(r"\s*(?:DR|CR)\.?$", "", cleaned, flags=re.IGNORECASE).strip()
    val = Decimal(cleaned)
    if val <= 0:
        return 0
    return rupees_to_paise(val)


def _ocr_image_bytes(raw_bytes: bytes) -> List[str]:
    """Preprocess an uploaded screenshot or receipt using Pillow + OpenCV and run EasyOCR."""
    import cv2
    import numpy as np

    # Validate image safely via Pillow first
    img_pil = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
    img_np = np.array(img_pil)
    gray = cv2.cvtColor(img_np, cv2.COLOR_RGB2GRAY)

    # Upscale small screenshots for sharper OCR recognition
    h, w = gray.shape[:2]
    if w < 1000:
        scale = 1000.0 / max(w, 1)
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)

    # Contrast normalization (CLAHE)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    enhanced = clahe.apply(gray)

    reader = _get_ocr_reader()
    lines = reader.readtext(enhanced, detail=0, paragraph=False)
    return [re.sub(r"\s+", " ", str(line)).strip() for line in lines if str(line).strip()]


def parse_ocr_lines_to_row(lines: List[str], doc_kind: str = "upi_screenshot") -> Dict[str, str]:
    """
    Parse OCR text lines from a UPI payment screenshot or shopping receipt into a
    single normalized statement row ready for editable preview.
    """
    full_text = "\n".join(lines)
    lower = full_text.lower()

    # 1. Extract Date
    date_str = utc_now().strftime("%Y-%m-%d")
    for line in lines:
        m = _LINE_DATE_REGEX.search(line)
        if m:
            try:
                date_str = _parse_statement_date(m.group(1)).strftime("%Y-%m-%d")
                break
            except ValueError:
                continue

    # 2. Extract Amount
    amount_val = ""
    if doc_kind == "shopping_receipt":
        # Prefer lines mentioning Grand Total / Net Amount / Total / Paid
        for line in reversed(lines):
            if re.search(r"\b(?:grand\s*total|net\s*amount|total\s*amount|total|amount\s*paid|payable)\b", line, re.I):
                m = re.search(r"(?:INR|Rs\.?|₹)?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)", line, re.I)
                if m and _try_parse_positive_paise(m.group(1)) > 0:
                    amount_val = m.group(1).replace(",", "")
                    break
    if not amount_val:
        cur_matches = re.findall(r"(?:INR|Rs\.?|₹)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)", full_text, re.I)
        candidates = []
        for c in cur_matches:
            try:
                p = _try_parse_positive_paise(c)
                if p > 0:
                    candidates.append((p, c.replace(",", "")))
            except Exception:
                continue
        if candidates:
            # For receipts pick highest currency value; for UPI screenshots pick first prominent amount
            amount_val = max(candidates, key=lambda x: x[0])[1] if doc_kind == "shopping_receipt" else candidates[0][1]

    if not amount_val:
        # Fallback decimal number search
        dec_matches = re.findall(r"\b([0-9][0-9,]*\.[0-9]{2})\b", full_text)
        if dec_matches:
            amount_val = dec_matches[-1].replace(",", "")

    # 3. Transaction Type
    if any(k in lower for k in ["refund", "reversed"]):
        txn_type = "refund"
    elif any(k in lower for k in ["received from", "credited to", "money received"]):
        txn_type = "credit"
    else:
        txn_type = "debit"

    # 4. Reference / Invoice Number
    ref = ""
    ref_match = re.search(
        r"(?:UPI\s*(?:Transaction\s*ID|Ref(?:\s*No\.?)?)|UTR|RRN|Txn\s*ID|Transaction\s*ID|Invoice\s*(?:No\.?)?|Bill\s*No\.?)\s*[:#-]?\s*([A-Za-z0-9-]{6,26})",
        full_text,
        flags=re.IGNORECASE,
    )
    if ref_match:
        ref = ref_match.group(1).upper()

    # 5. Payment Method
    payment_method = _extract_payment_method(full_text)
    if payment_method in ("Bank Transfer", "UPI (Unknown)") and "google" in lower and "pay" in lower:
        payment_method = "Google Pay"
    if doc_kind == "upi_screenshot" and payment_method == "Bank Transfer":
        payment_method = "UPI (Unknown)"
    elif doc_kind == "shopping_receipt" and payment_method == "Bank Transfer":
        payment_method = "Cash" if "cash" in lower else ("Debit Card" if "card" in lower else "UPI (Unknown)" if "upi" in lower else "Cash")

    # 6. Merchant Extraction
    merchant = "Unknown Merchant"
    if doc_kind == "upi_screenshot":
        m_pat = re.search(
            r"(?:Paid\s*t[oa0]|Sent\s*t[oa0]|To|Received\s*from)\s*[:\-]?\s*([A-Za-z0-9 &._@-]{2,45})",
            full_text,
            flags=re.IGNORECASE,
        )
        if m_pat:
            merchant = m_pat.group(1).strip().splitlines()[0][:60]
        else:
            for line in lines:
                if (
                    len(line) >= 3
                    and not re.search(r"^(?:paid|payment|success|completed|upi|rs|inr|₹|\d)", line, re.I)
                    and any(ch.isalpha() for ch in line)
                ):
                    merchant = line[:60]
                    break
    else:
        # Shopping receipt: pick first clean store header line
        for line in lines[:6]:
            if (
                len(line) >= 3
                and not re.search(r"(?:tax\s*invoice|receipt|gstin|bill|date|phone|tel|www\.)", line, re.I)
                and any(ch.isalpha() for ch in line)
            ):
                merchant = line[:60]
                break

    cat, _ = categorizer.categorize(merchant, full_text[:150], txn_type)

    return {
        "Date": date_str,
        "Merchant": merchant,
        "Description": f"OCR extracted ({doc_kind.replace('_', ' ')})",
        "Amount": amount_val or "0.00",
        "Type": txn_type,
        "Category": cat,
        "Payment Method": payment_method,
        "Reference": ref,
    }


def _extract_rows_from_pdf(raw_bytes: bytes, pdf_password: Optional[str] = None) -> List[Dict[str, str]]:
    """
    Extract normalized rows from supported Indian bank statement PDFs (HDFC, SBI,
    ICICI, Kotak, Axis, and FinSync PDFs) via pdfplumber tables + line fallback.
    """
    normalized_rows: List[Dict[str, str]] = []

    with pdfplumber.open(io.BytesIO(raw_bytes), password=pdf_password or None) as pdf:
        for page in pdf.pages:
            tables = page.extract_tables() or []
            for tbl in tables:
                if not tbl or len(tbl) < 2:
                    continue
                header_idx = None
                for idx, row in enumerate(tbl[:4]):
                    joined = " ".join((c or "").lower() for c in row)
                    if "date" in joined and (
                        "amount" in joined or "debit" in joined or "withdrawal" in joined or "credit" in joined
                    ):
                        header_idx = idx
                        break
                if header_idx is None:
                    continue

                headers = [re.sub(r"\s+", " ", (c or "").strip()) for c in tbl[header_idx]]
                date_col = _auto_guess_column(headers, ["date", "txn date"])
                merch_col = _auto_guess_column(headers, ["merchant", "payee", "narration", "particulars", "description"])
                desc_col = _auto_guess_column(headers, ["description", "remarks", "narration", "particulars"])
                amt_col = _auto_guess_column(headers, ["amount", "inr", "value"])
                debit_col = _auto_guess_column(headers, ["debit", "withdrawal", "dr"])
                credit_col = _auto_guess_column(headers, ["credit", "deposit", "cr"])
                type_col = _auto_guess_column(headers, ["type", "dr/cr"])
                cat_col = _auto_guess_column(headers, ["category"])
                method_col = _auto_guess_column(headers, ["method", "platform", "mode", "payment"])
                ref_col = _auto_guess_column(headers, ["ref", "utr", "rrn", "chq"])

                for raw_row in tbl[header_idx + 1 :]:
                    if not raw_row or len(raw_row) < len(headers):
                        continue
                    row_dict = {
                        headers[i]: re.sub(r"\s+", " ", (raw_row[i] or "").strip())
                        for i in range(len(headers))
                        if headers[i]
                    }
                    raw_date = row_dict.get(date_col, "")
                    if not raw_date or not _LINE_DATE_REGEX.search(raw_date):
                        continue

                    amt_str = ""
                    txn_type = "debit"
                    if debit_col or credit_col:
                        d_val = row_dict.get(debit_col, "") if debit_col else ""
                        c_val = row_dict.get(credit_col, "") if credit_col else ""
                        try:
                            if d_val and _try_parse_positive_paise(d_val) > 0:
                                amt_str = d_val
                                txn_type = "debit"
                            elif c_val and _try_parse_positive_paise(c_val) > 0:
                                amt_str = c_val
                                txn_type = "credit"
                        except Exception:
                            pass
                    if not amt_str and amt_col:
                        amt_str = row_dict.get(amt_col, "")
                        raw_type = (row_dict.get(type_col, "") or "").lower()
                        if "cr" in raw_type or "credit" in raw_type:
                            txn_type = "credit"
                        elif "refund" in raw_type:
                            txn_type = "refund"
                        elif "transfer" in raw_type:
                            txn_type = "transfer"

                    if not amt_str:
                        continue

                    merchant = row_dict.get(merch_col, "") or row_dict.get(desc_col, "") or "PDF Statement Entry"
                    desc = row_dict.get(desc_col, "")
                    method = row_dict.get(method_col, "") or _extract_payment_method(f"{merchant} {desc}")

                    normalized_rows.append(
                        {
                            "Date": _LINE_DATE_REGEX.search(raw_date).group(1),
                            "Merchant": merchant[:80],
                            "Description": desc[:180],
                            "Amount": _clean_amount_str(amt_str),
                            "Type": txn_type,
                            "Category": row_dict.get(cat_col, ""),
                            "Payment Method": method,
                            "Reference": row_dict.get(ref_col, ""),
                        }
                    )

        if normalized_rows:
            return normalized_rows[:250]

        for page in pdf.pages:
            text = page.extract_text() or ""
            for raw_line in text.splitlines():
                line = re.sub(r"\s+", " ", raw_line).strip()
                if len(line) < 12:
                    continue
                date_match = _LINE_DATE_REGEX.search(line)
                if not date_match:
                    continue

                cur_matches = re.findall(
                    r"(?:INR|Rs\.?|₹)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)",
                    line,
                    flags=re.IGNORECASE,
                )
                if cur_matches:
                    amt_raw = cur_matches[0]
                else:
                    rest = line[date_match.end() :]
                    num_matches = re.findall(r"\b([0-9][0-9,]*\.[0-9]{2})\b", rest)
                    if not num_matches:
                        continue
                    amt_raw = num_matches[0] if len(num_matches) >= 2 else num_matches[-1]

                try:
                    if _try_parse_positive_paise(amt_raw) <= 0:
                        continue
                except Exception:
                    continue

                lower = line.lower()
                if any(k in lower for k in ["refund", "reversal"]):
                    txn_type = "refund"
                elif any(k in lower for k in ["credit", "cr ", " cr", "received", "deposit"]):
                    txn_type = "credit"
                else:
                    txn_type = "debit"

                middle = line[date_match.end() :]
                middle = re.sub(r"(?:INR|Rs\.?|₹)\s*[0-9,]+(?:\.[0-9]{1,2})?", "", middle, flags=re.I)
                middle = re.sub(r"\b[0-9,]+\.[0-9]{2}\b", "", middle)
                middle = re.sub(r"\b(?:DR|CR)\b", "", middle, flags=re.I).strip(" -|:,")
                merchant = (middle[:60] if middle else "PDF Transaction").strip()

                ref_match = re.search(r"\b(?:UTR|RRN|Ref|UPI)[:\s#-]*([A-Za-z0-9]{6,20})\b", line, flags=re.I)
                normalized_rows.append(
                    {
                        "Date": date_match.group(1),
                        "Merchant": merchant,
                        "Description": line[:180],
                        "Amount": amt_raw.replace(",", ""),
                        "Type": txn_type,
                        "Category": "",
                        "Payment Method": _extract_payment_method(line),
                        "Reference": ref_match.group(1) if ref_match else "",
                    }
                )

    return normalized_rows[:250]


def _build_preview_items(
    rows: List[Dict[str, Any]],
    col_map: Dict[str, str],
    user_id: int,
    account_id: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Validate rows, auto-categorize, and compute RapidFuzz duplicate confidence scores."""
    existing_txns = Transaction.query.filter_by(user_id=user_id).all()

    preview_items: List[Dict[str, Any]] = []
    seen_batch: List[Dict[str, Any]] = []

    for idx, r in enumerate(rows):
        errors = []
        raw_date = str(r.get(col_map["date"]) or "").strip() if col_map["date"] else ""
        try:
            parsed_dt = _parse_statement_date(raw_date)
            date_str = parsed_dt.strftime("%Y-%m-%d")
        except Exception:
            parsed_dt = utc_now()
            date_str = ""
            errors.append("Invalid date")

        raw_amt = _clean_amount_str(str(r.get(col_map["amount"]) or "")) if col_map["amount"] else ""
        try:
            amt_paise = rupees_to_paise(raw_amt)
            if amt_paise <= 0:
                raise ValueError
            amt_display = f"{amt_paise / 100:.2f}"
        except Exception:
            amt_paise = 0
            amt_display = raw_amt
            errors.append("Invalid amount")

        merchant = str(r.get(col_map["merchant"]) or "").strip() if col_map["merchant"] else ""
        desc = str(r.get(col_map["description"]) or "").strip() if col_map["description"] else ""
        if not merchant:
            merchant = desc[:40] if desc else "Imported Merchant"

        raw_type = (str(r.get(col_map["type"]) or "debit").strip().lower()) if col_map["type"] else "debit"
        if raw_type in ("dr", "debit", "expense", "out"):
            txn_type = "debit"
        elif raw_type in ("cr", "credit", "income", "in"):
            txn_type = "credit"
        elif raw_type == "refund":
            txn_type = "refund"
        elif raw_type == "transfer":
            txn_type = "transfer"
        else:
            txn_type = "debit"

        raw_method = str(r.get(col_map["payment_method"]) or "").strip() if col_map["payment_method"] else ""
        method = raw_method if raw_method in PAYMENT_METHODS else (
            "UPI (Unknown)" if "upi" in raw_method.lower() else "Bank Transfer"
        )

        raw_cat = str(r.get(col_map["category"]) or "").strip() if col_map["category"] else ""
        if raw_cat in CATEGORIES:
            category = raw_cat
        else:
            category, _ = categorizer.categorize(merchant, desc, txn_type)

        ref = str(r.get(col_map["reference"]) or "").strip() if col_map["reference"] else ""

        dup_info = {"score": 0, "level": "unique", "matched_merchant": None, "reasons": []}
        if not errors and amt_paise > 0:
            dkey = build_deduplication_key(
                amount_paise=amt_paise,
                transaction_type=txn_type,
                txn_date=parsed_dt,
                reference=ref or None,
                merchant=merchant,
            )
            candidate = {
                "amount_paise": amt_paise,
                "transaction_type": txn_type,
                "transaction_date": parsed_dt,
                "merchant": merchant,
                "reference": ref,
                "account_id": account_id,
                "deduplication_key": dkey,
            }
            dup_info = evaluate_duplicate(candidate, existing_txns, seen_batch)
            seen_batch.append(candidate)

        dup_level = dup_info["level"]
        is_duplicate = dup_level == "high"
        is_uncertain_dup = dup_level == "uncertain"

        preview_items.append(
            {
                "idx": idx,
                "date": date_str or utc_now().strftime("%Y-%m-%d"),
                "merchant": merchant,
                "description": desc,
                "amount": amt_display,
                "type": txn_type,
                "category": category,
                "payment_method": method,
                "reference": ref,
                "errors": errors,
                "is_duplicate": is_duplicate,
                "is_uncertain_dup": is_uncertain_dup,
                "dup_score": dup_info["score"],
                "dup_reasons": dup_info["reasons"],
                "dup_matched": dup_info["matched_merchant"],
                # High-confidence duplicates unchecked by default; uncertain ones kept checked for user review
                "include": (len(errors) == 0 and not is_duplicate),
            }
        )

    return preview_items


@importer_bp.route("/smart-import", methods=["GET", "POST"])
@importer_bp.route("/import-csv", methods=["GET", "POST"])
@importer_bp.route("/import-statement", methods=["GET", "POST"])
@login_required
def import_csv():
    accounts = BankAccount.query.filter_by(user_id=current_user.id).all()

    if request.method == "POST":
        step = request.form.get("step", "upload")

        if step == "upload":
            import_mode = request.form.get("import_mode", "auto")
            file = request.files.get("statement_file") or request.files.get("csv_file")
            if not file or not file.filename:
                flash("Please choose a file to upload.", "error")
                return redirect(url_for("importer.import_csv"))

            fname = file.filename.lower()
            raw_bytes = file.read()

            # 1. Image OCR (UPI Payment Screenshot or Shopping Receipt)
            if fname.endswith((".png", ".jpg", ".jpeg", ".webp")):
                account_id = request.form.get("account_id", type=int)
                doc_kind = "shopping_receipt" if import_mode == "receipt" else "upi_screenshot"
                try:
                    ocr_lines = _ocr_image_bytes(raw_bytes)
                    if not ocr_lines:
                        flash("No readable text was detected in this image. Try a sharper screenshot.", "warning")
                        return redirect(url_for("importer.import_csv"))
                    extracted_row = parse_ocr_lines_to_row(ocr_lines, doc_kind=doc_kind)
                except Exception:
                    flash("Unable to process this image file. Ensure it is a valid PNG/JPG image.", "error")
                    return redirect(url_for("importer.import_csv"))

                standard_map = {
                    "date": "Date",
                    "merchant": "Merchant",
                    "description": "Description",
                    "amount": "Amount",
                    "type": "Type",
                    "category": "Category",
                    "payment_method": "Payment Method",
                    "reference": "Reference",
                }
                preview_items = _build_preview_items([extracted_row], standard_map, current_user.id, account_id)
                session["import_source"] = f"ocr_{doc_kind}"
                return render_template(
                    "import_csv.html",
                    stage="preview",
                    preview_items=preview_items,
                    categories=CATEGORIES,
                    payment_methods=PAYMENT_METHODS,
                    txn_types=TRANSACTION_TYPES,
                    account_id=account_id,
                    source_label="UPI Screenshot OCR" if doc_kind == "upi_screenshot" else "Shopping Receipt OCR",
                    ocr_raw_lines=ocr_lines,
                )

            # 2. PDF Bank Statement
            if fname.endswith(".pdf"):
                pdf_password = (request.form.get("pdf_password") or "").strip() or None
                account_id = request.form.get("account_id", type=int)
                try:
                    pdf_rows = _extract_rows_from_pdf(raw_bytes, pdf_password)
                except Exception as exc:
                    msg = str(exc).lower()
                    if "password" in msg or "encrypted" in msg:
                        flash("This PDF is password-protected. Please enter the PDF password.", "error")
                    else:
                        flash("Could not read this PDF statement. Ensure it contains selectable text or tables.", "error")
                    return redirect(url_for("importer.import_csv"))

                if not pdf_rows:
                    flash("No transactions matched supported PDF statement layouts.", "warning")
                    return redirect(url_for("importer.import_csv"))

                standard_map = {
                    "date": "Date",
                    "merchant": "Merchant",
                    "description": "Description",
                    "amount": "Amount",
                    "type": "Type",
                    "category": "Category",
                    "payment_method": "Payment Method",
                    "reference": "Reference",
                }
                preview_items = _build_preview_items(pdf_rows, standard_map, current_user.id, account_id)
                session["import_source"] = "pdf_import"
                return render_template(
                    "import_csv.html",
                    stage="preview",
                    preview_items=preview_items,
                    categories=CATEGORIES,
                    payment_methods=PAYMENT_METHODS,
                    txn_types=TRANSACTION_TYPES,
                    account_id=account_id,
                    source_label="PDF Bank Statement",
                )

            # 3. Excel (.xlsx / .xls) via Pandas + openpyxl
            if fname.endswith((".xlsx", ".xls")):
                try:
                    df = pd.read_excel(io.BytesIO(raw_bytes)).fillna("")
                    headers = [str(c).strip() for c in df.columns]
                    rows = [
                        {str(k).strip(): str(v).strip() for k, v in rec.items()}
                        for rec in df.head(250).to_dict(orient="records")
                    ]
                except Exception:
                    flash("Could not parse this Excel file. Ensure it is a valid .xlsx workbook.", "error")
                    return redirect(url_for("importer.import_csv"))

                if not headers or not rows:
                    flash("The uploaded Excel sheet has no rows.", "error")
                    return redirect(url_for("importer.import_csv"))

                session["csv_import_headers"] = headers
                session["csv_import_rows"] = rows
                session["import_source"] = "excel_import"
            elif fname.endswith(".csv"):
                try:
                    text = raw_bytes.decode("utf-8-sig")
                except UnicodeDecodeError:
                    text = raw_bytes.decode("latin-1")

                reader = csv.DictReader(io.StringIO(text))
                headers = list(reader.fieldnames or [])
                rows = [dict(r) for r in reader][:250]

                if not headers or not rows:
                    flash("The uploaded CSV has no headers or transaction rows.", "error")
                    return redirect(url_for("importer.import_csv"))

                session["csv_import_headers"] = headers
                session["csv_import_rows"] = rows
                session["import_source"] = "csv_import"
            else:
                flash("Supported formats: PNG, JPG, PDF, CSV, and XLSX/XLS.", "error")
                return redirect(url_for("importer.import_csv"))

            guessed_map = {
                "date": _auto_guess_column(headers, ["date", "txn date", "time"]),
                "merchant": _auto_guess_column(headers, ["merchant", "payee", "narration", "title"]),
                "description": _auto_guess_column(headers, ["description", "remarks", "details", "narration"]),
                "amount": _auto_guess_column(headers, ["amount", "inr", "value", "debit"]),
                "type": _auto_guess_column(headers, ["type", "dr/cr", "direction"]),
                "category": _auto_guess_column(headers, ["category"]),
                "payment_method": _auto_guess_column(headers, ["method", "payment", "mode", "channel"]),
                "reference": _auto_guess_column(headers, ["ref", "utr", "rrn", "id"]),
            }

            return render_template(
                "import_csv.html",
                stage="map",
                headers=headers,
                sample_rows=rows[:5],
                guessed_map=guessed_map,
                accounts=accounts,
                source_label="Excel Workbook" if fname.endswith((".xlsx", ".xls")) else "CSV Statement",
            )

        elif step == "preview":
            rows = session.get("csv_import_rows", [])
            if not rows:
                flash("Session expired. Please re-upload your statement file.", "error")
                return redirect(url_for("importer.import_csv"))

            col_map = {
                "date": request.form.get("col_date", ""),
                "merchant": request.form.get("col_merchant", ""),
                "description": request.form.get("col_description", ""),
                "amount": request.form.get("col_amount", ""),
                "type": request.form.get("col_type", ""),
                "category": request.form.get("col_category", ""),
                "payment_method": request.form.get("col_payment_method", ""),
                "reference": request.form.get("col_reference", ""),
            }
            account_id = request.form.get("account_id", type=int)
            preview_items = _build_preview_items(rows, col_map, current_user.id, account_id)

            session["csv_account_id"] = account_id
            src_name = "Excel Workbook" if session.get("import_source") == "excel_import" else "CSV Statement"
            return render_template(
                "import_csv.html",
                stage="preview",
                preview_items=preview_items,
                categories=CATEGORIES,
                payment_methods=PAYMENT_METHODS,
                txn_types=TRANSACTION_TYPES,
                account_id=account_id,
                source_label=src_name,
            )

        elif step == "confirm":
            row_count = request.form.get("row_count", type=int) or 0
            account_id = request.form.get("account_id", type=int)
            valid_acct = BankAccount.query.filter_by(id=account_id, user_id=current_user.id).first()
            acct_id_final = valid_acct.id if valid_acct else None
            import_source = session.get("import_source", "csv_import")

            imported = 0
            skipped = 0
            for i in range(row_count):
                if request.form.get(f"include_{i}") != "on":
                    skipped += 1
                    continue
                try:
                    dt = _parse_statement_date(request.form.get(f"date_{i}", ""))
                    amt_paise = rupees_to_paise(request.form.get(f"amount_{i}", "0"))
                    if amt_paise <= 0:
                        raise ValueError
                except Exception:
                    skipped += 1
                    continue

                merchant = (request.form.get(f"merchant_{i}") or "Imported Merchant").strip()
                desc = (request.form.get(f"description_{i}") or "").strip()
                txn_type = (request.form.get(f"type_{i}") or "debit").strip().lower()
                if txn_type not in TRANSACTION_TYPES:
                    txn_type = "debit"
                cat = (request.form.get(f"category_{i}") or "Others").strip()
                if cat not in CATEGORIES:
                    cat = "Others"
                method = (request.form.get(f"payment_method_{i}") or "Bank Transfer").strip()
                if method not in PAYMENT_METHODS:
                    method = "Bank Transfer"
                ref = (request.form.get(f"reference_{i}") or "").strip() or None

                dkey = build_deduplication_key(
                    amount_paise=amt_paise,
                    transaction_type=txn_type,
                    txn_date=dt,
                    reference=ref,
                    merchant=merchant,
                )

                db.session.add(
                    Transaction(
                        user_id=current_user.id,
                        account_id=acct_id_final,
                        amount_paise=amt_paise,
                        transaction_type=txn_type,
                        merchant=merchant,
                        description=desc,
                        category=cat,
                        payment_method=method,
                        transaction_date=dt,
                        transaction_reference=ref,
                        source=import_source,
                        status="completed",
                        deduplication_key=dkey,
                    )
                )
                imported += 1

            db.session.commit()
            session.pop("csv_import_headers", None)
            session.pop("csv_import_rows", None)
            session.pop("csv_account_id", None)
            session.pop("import_source", None)
            flash(f"Smart Import complete: {imported} added, {skipped} skipped.", "success")
            return redirect(url_for("transactions.list_transactions"))

    return render_template("import_csv.html", stage="upload", accounts=accounts)


@importer_bp.route("/download-sample-csv")
@login_required
def download_sample_csv():
    data_path = os.path.join(
        os.path.dirname(os.path.dirname(__file__)), "data", "sample_transactions.csv"
    )
    if os.path.exists(data_path):
        with open(data_path, "r", encoding="utf-8") as f:
            content = f.read()
    else:
        content = (
            "Date,Merchant,Description,Amount,Type,Category,Payment Method,Reference\n"
            "2026-12-01,Swiggy,Lunch order,320.00,debit,Food and Dining,Google Pay,UPI50011223\n"
        )
    return Response(
        content,
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=sample_transactions.csv"},
    )


@importer_bp.route("/download-sample-excel")
@login_required
def download_sample_excel():
    """Generate and download a synthetic Excel (.xlsx) workbook for Smart Import testing."""
    df = pd.DataFrame(
        [
            {"Date": "2026-12-02", "Merchant": "Zomato", "Description": "Dinner order", "Amount": 420.00, "Type": "debit", "Category": "Food and Dining", "Payment Method": "PhonePe", "Reference": "UPI90011223"},
            {"Date": "2026-12-04", "Merchant": "College Book Store", "Description": "Python lab manual", "Amount": 650.00, "Type": "debit", "Category": "Education", "Payment Method": "Google Pay", "Reference": "UPI90011555"},
            {"Date": "2026-12-06", "Merchant": "Internship Stipend", "Description": "Monthly pay", "Amount": 18000.00, "Type": "credit", "Category": "Salary", "Payment Method": "Bank Transfer", "Reference": "NEFT990022"},
        ]
    )
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Transactions")
    return Response(
        buf.getvalue(),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=sample_transactions.xlsx"},
    )


@importer_bp.route("/download-sample-pdf")
@login_required
def download_sample_pdf():
    """Generate and download a synthetic bank statement PDF for testing PDF import."""
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, title="FinSync Sample Bank Statement")
    styles = getSampleStyleSheet()
    elements = [
        Paragraph("<b>Sample Bank &amp; UPI Statement (Synthetic Demo)</b>", styles["Title"]),
        Paragraph("Account: XX1234 &bull; Period: December 2026", styles["Normal"]),
        Spacer(1, 12),
    ]
    table_data = [
        ["Date", "Narration / Merchant", "Method", "Debit (INR)", "Credit (INR)", "Reference"],
        ["2026-12-01", "Tech Internship Stipend", "Bank Transfer", "", "25000.00", "NEFT20261201"],
        ["2026-12-03", "Swiggy Lunch Order", "Google Pay", "345.00", "", "UPI70011223"],
        ["2026-12-05", "Uber Cab Campus", "PhonePe", "215.00", "", "UPI70011488"],
        ["2026-12-07", "Rahul Sharma Friend UPI", "Google Pay", "500.00", "", "UPI70011999"],
        ["2026-12-09", "DMart Groceries", "Paytm", "1280.00", "", "UPI70012555"],
    ]
    table = Table(table_data, repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0F172A")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                ("PADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    elements.append(table)
    doc.build(elements)

    return Response(
        buffer.getvalue(),
        mimetype="application/pdf",
        headers={"Content-Disposition": "attachment; filename=sample_statement.pdf"},
    )


@importer_bp.route("/download-sample-screenshot")
@login_required
def download_sample_screenshot():
    """Generate a synthetic UPI payment screenshot PNG for OCR testing."""
    from PIL import ImageFont

    img = Image.new("RGB", (760, 500), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default(size=24)
    except Exception:
        font = ImageFont.load_default()
    lines = [
        "Google Pay",
        "Payment Successful",
        "Paid to: Swiggy India",
        "Amount: Rs. 385.00",
        "Date: 2026-12-12",
        "UPI Transaction ID: 432198765432",
        "Debited from HDFC Bank XX1234",
    ]
    y = 40
    for ln in lines:
        draw.text((40, y), ln, fill=(15, 23, 42), font=font)
        y += 60
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return Response(
        buf.getvalue(),
        mimetype="image/png",
        headers={"Content-Disposition": "attachment; filename=sample_upi_screenshot.png"},
    )
