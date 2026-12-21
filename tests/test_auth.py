"""tests/test_auth.py - Authentication, Rate Limiting, and User Isolation Tests."""

from tests.conftest import register_and_login
from database import BankAccount, Transaction, User, db, rupees_to_paise


def test_registration_and_duplicate_email(client, app):
    res = client.post(
        "/register",
        data={
            "name": "Ajinkya",
            "email": "ajinkya@example.com",
            "password": "StrongPass123",
            "confirm_password": "StrongPass123",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert b"Financial Overview" in res.data

    # Logout and attempt duplicate registration
    client.get("/logout", follow_redirects=True)
    dup = client.post(
        "/register",
        data={
            "name": "Ajinkya Clone",
            "email": "ajinkya@example.com",
            "password": "StrongPass123",
            "confirm_password": "StrongPass123",
        },
        follow_redirects=True,
    )
    assert dup.status_code == 400
    assert b"already exists" in dup.data


def test_login_logout_and_invalid_attempts_rate_limit(client, app):
    register_and_login(client, email="user1@example.com", password="SecretPassword1")
    client.get("/logout", follow_redirects=True)

    # Protected route redirects when logged out
    protected = client.get("/dashboard", follow_redirects=False)
    assert protected.status_code == 302
    assert "/login" in protected.headers["Location"]

    # 5 failed logins trigger rate limiting on the 6th
    for _ in range(5):
        bad = client.post(
            "/login",
            data={"email": "user1@example.com", "password": "WrongPassword"},
        )
        assert bad.status_code == 401

    limited = client.post(
        "/login",
        data={"email": "user1@example.com", "password": "SecretPassword1"},
    )
    assert limited.status_code == 429
    assert b"Too many failed login attempts" in limited.data


def test_user_data_isolation(client, app):
    # Create User A with a transaction
    with app.app_context():
        user_a = User(name="User A", email="a@example.com")
        user_a.set_password("PasswordA123")
        user_b = User(name="User B", email="b@example.com")
        user_b.set_password("PasswordB123")
        db.session.add_all([user_a, user_b])
        db.session.flush()

        txn_a = Transaction(
            user_id=user_a.id,
            amount_paise=rupees_to_paise(999),
            transaction_type="debit",
            merchant="PrivateMerchantA",
            category="Shopping",
            payment_method="Google Pay",
        )
        acct_a = BankAccount(
            user_id=user_a.id,
            bank_name="HDFC",
            account_nickname="PrivateA",
            masked_account="XX9999",
            opening_balance_paise=100000,
        )
        db.session.add_all([txn_a, acct_a])
        db.session.commit()

    # Log in as User B
    res = client.post(
        "/login",
        data={"email": "b@example.com", "password": "PasswordB123"},
        follow_redirects=True,
    )
    assert res.status_code == 200

    txns_page = client.get("/transactions")
    assert b"PrivateMerchantA" not in txns_page.data

    accts_page = client.get("/accounts")
    assert b"PrivateA" not in accts_page.data
