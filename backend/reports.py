"""
backend/reports.py - Branded FinSync Financial Reports (CSV & PDF Export).

Generates 7 structured reports directly from the authenticated user's database
records using ReportLab for PDFs and Python's csv module for spreadsheets.
"""

import csv
import io
from datetime import datetime
from typing import Dict, List, Tuple

from flask import Blueprint, Response, render_template, request
from flask_login import current_user, login_required
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from backend.accounts import compute_account_metrics
from backend.budgets import get_budget_summaries
from backend.transactions import UPI_PLATFORMS
from database import BankAccount, Transaction, format_inr, utc_now

reports_bp = Blueprint("reports", __name__)

REPORT_TYPES = [
    ("monthly_expense", "Monthly Expense Report"),
    ("transaction_history", "Transaction History Report"),
    ("income_expense", "Income & Expense Report"),
    ("category_expense", "Category-wise Expense Report"),
    ("bank_account", "Bank Account Report"),
    ("upi_transaction", "UPI Transaction Report"),
    ("budget_utilization", "Budget Utilization Report"),
]


def _pdf_safe_inr(paise: int) -> str:
    """Format INR for default Helvetica PDF fonts (uses 'Rs.' to avoid glyph issues)."""
    rupees = paise / 100.0
    sign = "-" if rupees < 0 else ""
    return f"{sign}Rs. {abs(rupees):,.2f}"


def _build_report_payload(
    user_id: int, report_type: str, month: int, year: int
) -> Tuple[str, List[str], List[List[str]], List[Tuple[str, str]]]:
    """Return (title, headers, rows, summary_pairs) for the requested report."""
    month_start = datetime(year, month, 1)
    month_end = datetime(year + 1, 1, 1) if month == 12 else datetime(year, month + 1, 1)
    period_label = month_start.strftime("%B %Y")

    all_txns = (
        Transaction.query.filter_by(user_id=user_id, status="completed")
        .order_by(Transaction.transaction_date.desc())
        .all()
    )
    month_txns = [
        t for t in all_txns if month_start <= t.transaction_date < month_end
    ]

    if report_type == "monthly_expense":
        debits = [t for t in month_txns if t.transaction_type == "debit"]
        total = sum(t.amount_paise for t in debits)
        headers = ["Date", "Merchant", "Category", "Method", "Amount (INR)"]
        rows = [
            [
                t.transaction_date.strftime("%Y-%m-%d"),
                t.merchant,
                t.category,
                t.payment_method,
                _pdf_safe_inr(t.amount_paise),
            ]
            for t in debits
        ]
        summary = [
            ("Period", period_label),
            ("Expense Transactions", str(len(debits))),
            ("Total Monthly Expense", _pdf_safe_inr(total)),
        ]
        return f"Monthly Expense Report ({period_label})", headers, rows, summary

    if report_type == "income_expense":
        income = sum(t.amount_paise for t in month_txns if t.transaction_type in ("credit", "refund"))
        expense = sum(t.amount_paise for t in month_txns if t.transaction_type == "debit")
        net = income - expense
        headers = ["Metric", "Count", "Amount (INR)"]
        rows = [
            [
                "Income & Refunds",
                str(sum(1 for t in month_txns if t.transaction_type in ("credit", "refund"))),
                _pdf_safe_inr(income),
            ],
            [
                "Expenses (Debits)",
                str(sum(1 for t in month_txns if t.transaction_type == "debit")),
                _pdf_safe_inr(expense),
            ],
            ["Net Cash Flow", str(len(month_txns)), _pdf_safe_inr(net)],
        ]
        summary = [("Period", period_label), ("Net Cash Flow", _pdf_safe_inr(net))]
        return f"Income & Expense Report ({period_label})", headers, rows, summary

    if report_type == "category_expense":
        debits = [t for t in month_txns if t.transaction_type == "debit"]
        by_cat: Dict[str, int] = {}
        counts: Dict[str, int] = {}
        for t in debits:
            by_cat[t.category] = by_cat.get(t.category, 0) + t.amount_paise
            counts[t.category] = counts.get(t.category, 0) + 1
        total = sum(by_cat.values())
        headers = ["Category", "Transactions", "Total Spent", "Share (%)"]
        rows = []
        for cat, amt in sorted(by_cat.items(), key=lambda x: x[1], reverse=True):
            share = (amt / total * 100) if total > 0 else 0
            rows.append([cat, str(counts[cat]), _pdf_safe_inr(amt), f"{share:.1f}%"])
        summary = [("Period", period_label), ("Total Category Spend", _pdf_safe_inr(total))]
        return f"Category-wise Expense Report ({period_label})", headers, rows, summary

    if report_type == "bank_account":
        accounts = BankAccount.query.filter_by(user_id=user_id).all()
        headers = ["Bank", "Nickname", "Masked A/c", "Type", "Opening", "Recorded Balance"]
        rows = []
        total_bal = 0
        for a in accounts:
            m = compute_account_metrics(a)
            total_bal += m["current_balance_paise"]
            rows.append(
                [
                    a.bank_name,
                    a.account_nickname,
                    a.masked_account,
                    a.account_type,
                    _pdf_safe_inr(a.opening_balance_paise),
                    _pdf_safe_inr(m["current_balance_paise"]),
                ]
            )
        summary = [("Tracked Accounts", str(len(accounts))), ("Combined Recorded Balance", _pdf_safe_inr(total_bal))]
        return "Bank Account Summary Report", headers, rows, summary

    if report_type == "upi_transaction":
        upi_txns = [t for t in all_txns if t.payment_method in UPI_PLATFORMS]
        total_upi = sum(t.amount_paise for t in upi_txns if t.transaction_type == "debit")
        headers = ["Date", "Platform", "Merchant", "Type", "Reference", "Amount"]
        rows = [
            [
                t.transaction_date.strftime("%Y-%m-%d"),
                t.payment_method,
                t.merchant,
                t.transaction_type.title(),
                t.transaction_reference or "-",
                _pdf_safe_inr(t.amount_paise),
            ]
            for t in upi_txns
        ]
        summary = [("Total UPI Transactions", str(len(upi_txns))), ("Total UPI Spending", _pdf_safe_inr(total_upi))]
        return "UPI Transaction Report", headers, rows, summary

    if report_type == "budget_utilization":
        budgets = get_budget_summaries(user_id, month, year)
        headers = ["Category", "Budget Limit", "Spent", "Remaining", "Utilization", "Status"]
        rows = [
            [
                b["category"],
                _pdf_safe_inr(b["budget_paise"]),
                _pdf_safe_inr(b["spent_paise"]),
                _pdf_safe_inr(b["remaining_paise"]),
                f"{b['utilization_pct']}%",
                b["status_label"],
            ]
            for b in budgets
        ]
        summary = [("Period", period_label), ("Budgets Configured", str(len(budgets)))]
        return f"Budget Utilization Report ({period_label})", headers, rows, summary

    # Default: transaction_history
    headers = ["Date", "Merchant", "Category", "Method", "Type", "Amount", "Source"]
    rows = [
        [
            t.transaction_date.strftime("%Y-%m-%d %H:%M"),
            t.merchant,
            t.category,
            t.payment_method,
            t.transaction_type.title(),
            _pdf_safe_inr(t.amount_paise),
            t.source,
        ]
        for t in all_txns
    ]
    summary = [("Total Records", str(len(all_txns)))]
    return "Complete Transaction History Report", headers, rows, summary


@reports_bp.route("/reports")
@login_required
def reports_page():
    now = utc_now()
    selected_type = request.args.get("report_type", "monthly_expense")
    month = request.args.get("month", now.month, type=int)
    year = request.args.get("year", now.year, type=int)

    title, headers, rows, summary = _build_report_payload(
        current_user.id, selected_type, month, year
    )

    return render_template(
        "reports.html",
        report_types=REPORT_TYPES,
        selected_type=selected_type,
        selected_month=month,
        selected_year=year,
        report_title=title,
        headers=headers,
        rows=rows,
        summary=summary,
    )


@reports_bp.route("/reports/download")
@login_required
def download_report():
    now = utc_now()
    report_type = request.args.get("report_type", "monthly_expense")
    fmt = request.args.get("format", "csv").lower()
    month = request.args.get("month", now.month, type=int)
    year = request.args.get("year", now.year, type=int)

    title, headers, rows, summary = _build_report_payload(
        current_user.id, report_type, month, year
    )

    if fmt == "pdf":
        buffer = io.BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=A4, title=f"FinSync - {title}")
        styles = getSampleStyleSheet()
        elements = []

        elements.append(Paragraph("<b>FinSync</b> | All Your Finances. One Place.", styles["Title"]))
        elements.append(Paragraph(f"<b>{title}</b>", styles["Heading2"]))
        elements.append(
            Paragraph(
                f"Generated for: {current_user.name} ({current_user.email}) &bull; Generated on: {now.strftime('%d %b %Y %H:%M UTC')}",
                styles["Normal"],
            )
        )
        elements.append(Spacer(1, 10))

        for k, v in summary:
            elements.append(Paragraph(f"<b>{k}:</b> {v}", styles["Normal"]))
        elements.append(Spacer(1, 14))

        table_data = [headers] + (rows if rows else [["No records found"] + [""] * (len(headers) - 1)])
        table = Table(table_data, repeatRows=1)
        table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0F172A")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 8),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
                    ("PADDING", (0, 0), (-1, -1), 6),
                ]
            )
        )
        elements.append(table)
        doc.build(elements)

        return Response(
            buffer.getvalue(),
            mimetype="application/pdf",
            headers={
                "Content-Disposition": f"attachment; filename=finsync_{report_type}.pdf"
            },
        )

    # CSV export
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([f"FinSync - {title}"])
    for k, v in summary:
        writer.writerow([k, v])
    writer.writerow([])
    writer.writerow(headers)
    for row in rows:
        writer.writerow(row)

    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={
            "Content-Disposition": f"attachment; filename=finsync_{report_type}.csv"
        },
    )
