"""
backend/splits.py - Split Expenses & Group Settlement Calculator for FinSync.

Supports group creation, participant management, equal and unequal expense
splitting, simplified settlement calculation ("who owes whom"), and manual
repayment tracking. Does NOT perform any real payment processing.
"""

from datetime import datetime
from typing import Any, Dict, List

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from database import (
    ExpenseGroup,
    GroupExpense,
    GroupExpenseSplit,
    GroupParticipant,
    GroupSettlement,
    db,
    format_inr,
    rupees_to_paise,
    utc_now,
)

splits_bp = Blueprint("splits", __name__)


def compute_group_balances(group: ExpenseGroup) -> Dict[str, Any]:
    """
    Calculate net balance per participant (paid - owed + settlements_paid - settlements_received)
    and generate simplified settlement suggestions using a greedy two-pointer algorithm.
    """
    net_paise: Dict[int, int] = {p.id: 0 for p in group.participants}
    name_map: Dict[int, str] = {p.id: p.name for p in group.participants}

    total_spent_paise = 0
    for exp in group.expenses:
        total_spent_paise += exp.total_amount_paise
        if exp.paid_by_participant_id in net_paise:
            net_paise[exp.paid_by_participant_id] += exp.total_amount_paise
        for sp in exp.splits:
            if sp.participant_id in net_paise:
                net_paise[sp.participant_id] -= sp.share_amount_paise

    for stl in group.settlements:
        if stl.from_participant_id in net_paise:
            net_paise[stl.from_participant_id] += stl.amount_paise
        if stl.to_participant_id in net_paise:
            net_paise[stl.to_participant_id] -= stl.amount_paise

    # Separate creditors (+) and debtors (-)
    creditors = [
        [pid, bal] for pid, bal in net_paise.items() if bal > 0
    ]
    debtors = [
        [pid, -bal] for pid, bal in net_paise.items() if bal < 0
    ]
    creditors.sort(key=lambda x: x[1], reverse=True)
    debtors.sort(key=lambda x: x[1], reverse=True)

    suggestions: List[Dict[str, Any]] = []
    i, j = 0, 0
    while i < len(debtors) and j < len(creditors):
        d_id, d_amt = debtors[i]
        c_id, c_amt = creditors[j]
        pay = min(d_amt, c_amt)
        if pay > 0:
            suggestions.append(
                {
                    "from_id": d_id,
                    "from_name": name_map.get(d_id, "Member"),
                    "to_id": c_id,
                    "to_name": name_map.get(c_id, "Member"),
                    "amount_paise": pay,
                    "amount_formatted": format_inr(pay),
                }
            )
        debtors[i][1] -= pay
        creditors[j][1] -= pay
        if debtors[i][1] == 0:
            i += 1
        if creditors[j][1] == 0:
            j += 1

    balances = [
        {
            "participant": p,
            "net_paise": net_paise[p.id],
            "net_formatted": format_inr(net_paise[p.id]),
        }
        for p in group.participants
    ]

    return {
        "total_spent_paise": total_spent_paise,
        "total_spent_formatted": format_inr(total_spent_paise),
        "balances": balances,
        "suggestions": suggestions,
        "pending_count": len(suggestions),
        "pending_total_paise": sum(s["amount_paise"] for s in suggestions),
    }


def get_pending_splits_overview(user_id: int) -> Dict[str, Any]:
    """Summarize pending split balances across all user groups for the Dashboard widget."""
    groups = ExpenseGroup.query.filter_by(user_id=user_id).all()
    pending_items = []
    total_pending_paise = 0

    for grp in groups:
        info = compute_group_balances(grp)
        total_pending_paise += info["pending_total_paise"]
        for s in info["suggestions"]:
            pending_items.append(
                {
                    "group_id": grp.id,
                    "group_name": grp.name,
                    "from_name": s["from_name"],
                    "to_name": s["to_name"],
                    "amount_formatted": s["amount_formatted"],
                }
            )

    return {
        "group_count": len(groups),
        "pending_count": len(pending_items),
        "pending_total_formatted": format_inr(total_pending_paise),
        "items": pending_items[:5],
    }


@splits_bp.route("/splits", methods=["GET", "POST"])
@login_required
def manage_splits():
    if request.method == "POST":
        action = request.form.get("action", "")

        if action == "create_group":
            name = (request.form.get("name") or "").strip()
            description = (request.form.get("description") or "").strip()
            raw_members = (request.form.get("participants") or "").strip()

            if len(name) < 2:
                flash("Group name must be at least 2 characters.", "error")
                return redirect(url_for("splits.manage_splits"))

            group = ExpenseGroup(
                user_id=current_user.id,
                name=name,
                description=description,
            )
            db.session.add(group)
            db.session.flush()

            # Always include the current user as owner participant
            owner_name = current_user.name.split()[0] if current_user.name else "You"
            db.session.add(GroupParticipant(group_id=group.id, name=f"{owner_name} (You)", is_owner=True))

            seen = {owner_name.lower(), f"{owner_name} (you)".lower(), "you"}
            for raw_p in raw_members.split(","):
                p_name = raw_p.strip()
                if p_name and p_name.lower() not in seen:
                    seen.add(p_name.lower())
                    db.session.add(GroupParticipant(group_id=group.id, name=p_name[:80], is_owner=False))

            db.session.commit()
            flash(f"Created split group '{name}'.", "success")
            return redirect(url_for("splits.manage_splits", group_id=group.id))

        elif action == "add_participant":
            group_id = request.form.get("group_id", type=int)
            group = ExpenseGroup.query.filter_by(id=group_id, user_id=current_user.id).first()
            p_name = (request.form.get("participant_name") or "").strip()
            if group and len(p_name) >= 1:
                db.session.add(GroupParticipant(group_id=group.id, name=p_name[:80], is_owner=False))
                db.session.commit()
                flash(f"Added participant '{p_name}'.", "success")
            return redirect(url_for("splits.manage_splits", group_id=group_id))

        elif action == "add_expense":
            group_id = request.form.get("group_id", type=int)
            group = ExpenseGroup.query.filter_by(id=group_id, user_id=current_user.id).first()
            if not group:
                flash("Group not found.", "error")
                return redirect(url_for("splits.manage_splits"))

            desc = (request.form.get("description") or "").strip()
            paid_by_id = request.form.get("paid_by_id", type=int)
            split_type = (request.form.get("split_type") or "equal").lower()
            raw_date = (request.form.get("expense_date") or "").strip()

            if not desc:
                flash("Expense description is required.", "error")
                return redirect(url_for("splits.manage_splits", group_id=group.id))

            valid_pids = {p.id for p in group.participants}
            if paid_by_id not in valid_pids:
                flash("Select a valid participant who paid.", "error")
                return redirect(url_for("splits.manage_splits", group_id=group.id))

            try:
                total_paise = rupees_to_paise(request.form.get("total_amount"))
                if total_paise <= 0:
                    raise ValueError
            except Exception:
                flash("Total amount must be positive.", "error")
                return redirect(url_for("splits.manage_splits", group_id=group.id))

            exp_dt = utc_now()
            if raw_date:
                try:
                    exp_dt = datetime.strptime(raw_date, "%Y-%m-%d")
                except ValueError:
                    pass

            shares: Dict[int, int] = {}
            if split_type == "unequal":
                sum_shares = 0
                for p in group.participants:
                    raw_share = (request.form.get(f"share_{p.id}") or "0").strip()
                    try:
                        sp_paise = rupees_to_paise(raw_share)
                        if sp_paise < 0:
                            raise ValueError
                    except Exception:
                        flash(f"Invalid split share for {p.name}.", "error")
                        return redirect(url_for("splits.manage_splits", group_id=group.id))
                    if sp_paise > 0:
                        shares[p.id] = sp_paise
                        sum_shares += sp_paise

                if sum_shares != total_paise:
                    flash(
                        f"Unequal shares ({format_inr(sum_shares)}) must equal the total amount ({format_inr(total_paise)}).",
                        "error",
                    )
                    return redirect(url_for("splits.manage_splits", group_id=group.id))
            else:
                selected_ids = [
                    int(pid)
                    for pid in request.form.getlist("split_participants")
                    if pid.isdigit() and int(pid) in valid_pids
                ]
                if not selected_ids:
                    selected_ids = [p.id for p in group.participants]

                n = len(selected_ids)
                base_share = total_paise // n
                remainder = total_paise % n
                for idx, pid in enumerate(selected_ids):
                    shares[pid] = base_share + (1 if idx < remainder else 0)

            exp = GroupExpense(
                group_id=group.id,
                user_id=current_user.id,
                description=desc,
                total_amount_paise=total_paise,
                paid_by_participant_id=paid_by_id,
                split_type=split_type if split_type in ("equal", "unequal") else "equal",
                expense_date=exp_dt,
            )
            db.session.add(exp)
            db.session.flush()

            for pid, amt in shares.items():
                db.session.add(
                    GroupExpenseSplit(
                        expense_id=exp.id,
                        participant_id=pid,
                        share_amount_paise=amt,
                    )
                )

            db.session.commit()
            flash(f"Added split expense '{desc}' ({format_inr(total_paise)}).", "success")
            return redirect(url_for("splits.manage_splits", group_id=group.id))

        elif action == "record_settlement":
            group_id = request.form.get("group_id", type=int)
            group = ExpenseGroup.query.filter_by(id=group_id, user_id=current_user.id).first()
            from_id = request.form.get("from_participant_id", type=int)
            to_id = request.form.get("to_participant_id", type=int)
            note = (request.form.get("note") or "Recorded manual repayment").strip()

            if not group or not from_id or not to_id or from_id == to_id:
                flash("Invalid settlement participants.", "error")
                return redirect(url_for("splits.manage_splits", group_id=group_id))

            try:
                amt_paise = rupees_to_paise(request.form.get("amount"))
                if amt_paise <= 0:
                    raise ValueError
            except Exception:
                flash("Settlement amount must be positive.", "error")
                return redirect(url_for("splits.manage_splits", group_id=group.id))

            db.session.add(
                GroupSettlement(
                    group_id=group.id,
                    from_participant_id=from_id,
                    to_participant_id=to_id,
                    amount_paise=amt_paise,
                    note=note,
                )
            )
            db.session.commit()
            flash(f"Recorded repayment of {format_inr(amt_paise)}.", "success")
            return redirect(url_for("splits.manage_splits", group_id=group.id))

        elif action == "delete_group":
            group_id = request.form.get("group_id", type=int)
            group = ExpenseGroup.query.filter_by(id=group_id, user_id=current_user.id).first()
            if group:
                db.session.delete(group)
                db.session.commit()
                flash("Expense group deleted.", "info")
            return redirect(url_for("splits.manage_splits"))

    groups = (
        ExpenseGroup.query.filter_by(user_id=current_user.id)
        .order_by(ExpenseGroup.created_at.desc())
        .all()
    )
    selected_id = request.args.get("group_id", type=int)
    selected_group = None
    if selected_id:
        selected_group = next((g for g in groups if g.id == selected_id), None)
    if not selected_group and groups:
        selected_group = groups[0]

    selected_summary = compute_group_balances(selected_group) if selected_group else None

    return render_template(
        "splits.html",
        groups=groups,
        selected_group=selected_group,
        selected_summary=selected_summary,
        today_str=utc_now().strftime("%Y-%m-%d"),
        format_inr=format_inr,
    )
