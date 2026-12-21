"""
backend/duplicate_detector.py - Intelligent Cross-Source Duplicate Detection.

Evaluates candidate imported transactions against existing database records and
within-batch rows using:
  - Transaction reference number
  - Exact monetary amount (integer paise)
  - Transaction date proximity
  - Fuzzy merchant name similarity (RapidFuzz)
  - Transaction type & associated bank account

Never auto-deletes legitimate transactions based solely on matching amounts.
"""

from datetime import datetime
from typing import Any, Dict, List, Optional

from rapidfuzz import fuzz

from database import Transaction


def score_duplicate_candidate(
    candidate: Dict[str, Any],
    existing: Transaction,
) -> Dict[str, Any]:
    """
    Compute a duplicate confidence score (0-100) between a candidate dict and an
    existing Transaction ORM object, returning score, level, and human-readable reasons.
    """
    score = 0
    reasons: List[str] = []

    cand_ref = (candidate.get("reference") or "").strip().upper()
    ex_ref = (existing.transaction_reference or "").strip().upper()
    cand_amt = int(candidate.get("amount_paise") or 0)
    cand_type = (candidate.get("transaction_type") or "debit").lower()
    cand_acct = candidate.get("account_id")
    cand_dt: datetime = candidate.get("transaction_date")
    cand_merch = (candidate.get("merchant") or "").strip().lower()
    ex_merch = (existing.merchant or "").strip().lower()

    # 1. Deduplication key exact hit
    if candidate.get("deduplication_key") and existing.deduplication_key:
        if candidate["deduplication_key"] == existing.deduplication_key:
            return {
                "score": 98,
                "level": "high",
                "matched_id": existing.id,
                "matched_merchant": existing.merchant,
                "reasons": ["Exact deduplication key match"],
            }

    # 2. Reference number match
    ref_match = bool(cand_ref and ex_ref and cand_ref == ex_ref)
    if ref_match:
        score += 45
        reasons.append(f"Matching reference ({cand_ref})")

    # 3. Amount match (alone is only 20 points — never enough to flag as duplicate!)
    amt_match = cand_amt > 0 and cand_amt == existing.amount_paise
    if amt_match:
        score += 20
        reasons.append("Exact amount match")

    # 4. Transaction type match
    type_match = cand_type == (existing.transaction_type or "").lower()
    if type_match and (amt_match or ref_match):
        score += 10

    # 5. Date proximity
    if cand_dt and existing.transaction_date:
        day_diff = abs((cand_dt.date() - existing.transaction_date.date()).days)
        if day_diff == 0:
            score += 20
            reasons.append("Same date")
        elif day_diff <= 2:
            score += 12
            reasons.append(f"Date within {day_diff} day(s)")

    # 6. RapidFuzz merchant similarity
    if cand_merch and ex_merch:
        sim = fuzz.token_sort_ratio(cand_merch, ex_merch)
        if sim >= 88:
            score += 25
            reasons.append(f"Merchant match ({int(sim)}%)")
        elif sim >= 68:
            score += 15
            reasons.append(f"Similar merchant ({int(sim)}%)")

    # 7. Associated bank account match
    if cand_acct and existing.account_id and int(cand_acct) == int(existing.account_id):
        score += 10
        reasons.append("Same bank account")

    # Guardrail: matching amount + type alone (without date, ref, or merchant similarity)
    # must stay below uncertain review threshold so legitimate recurring amounts aren't blocked.
    if not ref_match and not any("date" in r.lower() or "merchant" in r.lower() for r in reasons):
        score = min(score, 30)

    final_score = min(100, score)
    if final_score >= 80:
        level = "high"
    elif final_score >= 55:
        level = "uncertain"
    else:
        level = "unique"

    return {
        "score": final_score,
        "level": level,
        "matched_id": existing.id,
        "matched_merchant": existing.merchant,
        "reasons": reasons,
    }


def evaluate_duplicate(
    candidate: Dict[str, Any],
    existing_txns: List[Transaction],
    seen_batch: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Compare candidate against existing DB transactions and previously seen batch rows."""
    best: Dict[str, Any] = {
        "score": 0,
        "level": "unique",
        "matched_id": None,
        "matched_merchant": None,
        "reasons": [],
    }

    for ex in existing_txns:
        res = score_duplicate_candidate(candidate, ex)
        if res["score"] > best["score"]:
            best = res
        if best["score"] >= 98:
            break

    # Also check within the same uploaded file batch
    if seen_batch and best["score"] < 98:
        cand_amt = int(candidate.get("amount_paise") or 0)
        cand_dt: datetime = candidate.get("transaction_date")
        cand_merch = (candidate.get("merchant") or "").strip().lower()
        cand_ref = (candidate.get("reference") or "").strip().upper()
        cand_type = (candidate.get("transaction_type") or "").lower()

        for prev in seen_batch:
            batch_score = 0
            reasons = []
            prev_ref = (prev.get("reference") or "").strip().upper()
            if cand_ref and prev_ref and cand_ref == prev_ref:
                batch_score += 50
                reasons.append("Duplicate ref in file")
            if cand_amt > 0 and cand_amt == int(prev.get("amount_paise") or 0) and cand_type == prev.get("transaction_type"):
                batch_score += 25
                if cand_dt and prev.get("transaction_date") and cand_dt.date() == prev["transaction_date"].date():
                    batch_score += 20
                    reasons.append("Same date & amount in file")
                sim = fuzz.token_sort_ratio(cand_merch, (prev.get("merchant") or "").lower())
                if sim >= 75:
                    batch_score += 20
                    reasons.append(f"Similar merchant in file ({int(sim)}%)")

            batch_score = min(100, batch_score)
            if batch_score > best["score"]:
                best = {
                    "score": batch_score,
                    "level": "high" if batch_score >= 80 else ("uncertain" if batch_score >= 55 else "unique"),
                    "matched_id": None,
                    "matched_merchant": prev.get("merchant"),
                    "reasons": reasons or ["Potential duplicate in uploaded file"],
                }

    return best
