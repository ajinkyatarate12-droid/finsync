"""
migrations/migrate_v2.py - Non-destructive database migration script for FinSync v2.

Creates new feature tables (savings_goals, savings_contributions, subscriptions,
expense_groups, group_participants, group_expenses, group_expense_splits,
group_settlements) while preserving 100% of existing user, account, transaction,
and budget records.
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from config import Config
from database import db


def run_migration() -> None:
    app = create_app(Config)
    with app.app_context():
        db.create_all()
        print("Non-destructive migration v2 completed successfully.")


if __name__ == "__main__":
    run_migration()
