"""
backend/auth.py - Authentication, Session Security, Rate Limiting, and Profile Management.

Handles user registration, login, logout, login rate limiting, password changes,
API token generation/revocation, dark mode preference, and full account deletion.
"""

import hashlib
import re
import secrets
import time
from collections import defaultdict
from typing import Dict, List

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required, login_user, logout_user
from flask_wtf import FlaskForm
from wtforms import BooleanField, PasswordField, StringField
from wtforms.validators import DataRequired, EqualTo, Length, Regexp

from database import Notification, User, db

auth_bp = Blueprint("auth", __name__)

# Simple in-memory rate limiter keyed by (ip_address, email)
_FAILED_LOGIN_LOG: Dict[str, List[float]] = defaultdict(list)

EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


def _rate_limit_key(email: str) -> str:
    ip = request.remote_addr or "local"
    return f"{ip}:{(email or '').strip().lower()}"


def is_login_rate_limited(email: str) -> bool:
    """Return True if recent failed login attempts exceed the configured threshold."""
    max_attempts = current_app.config.get("LOGIN_MAX_ATTEMPTS", 5)
    window = current_app.config.get("LOGIN_WINDOW_SECONDS", 300)
    key = _rate_limit_key(email)
    now = time.time()
    recent = [ts for ts in _FAILED_LOGIN_LOG.get(key, []) if now - ts < window]
    _FAILED_LOGIN_LOG[key] = recent
    return len(recent) >= max_attempts


def record_failed_login(email: str) -> None:
    key = _rate_limit_key(email)
    _FAILED_LOGIN_LOG[key].append(time.time())


def clear_failed_logins(email: str) -> None:
    key = _rate_limit_key(email)
    _FAILED_LOGIN_LOG.pop(key, None)


def hash_api_token(raw_token: str) -> str:
    """Hash API tokens with SHA-256 so plaintext tokens are never stored in DB."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


class RegisterForm(FlaskForm):
    name = StringField(
        "Full Name",
        validators=[
            DataRequired(message="Full name is required."),
            Length(min=2, max=100, message="Name must be between 2 and 100 characters."),
        ],
    )
    email = StringField(
        "Email Address",
        validators=[
            DataRequired(message="Email address is required."),
            Regexp(EMAIL_REGEX, message="Please enter a valid email address."),
        ],
    )
    password = PasswordField(
        "Password",
        validators=[
            DataRequired(message="Password is required."),
            Length(min=8, max=128, message="Password must be at least 8 characters."),
        ],
    )
    confirm_password = PasswordField(
        "Confirm Password",
        validators=[
            DataRequired(message="Please confirm your password."),
            EqualTo("password", message="Passwords do not match."),
        ],
    )


class LoginForm(FlaskForm):
    email = StringField(
        "Email Address",
        validators=[
            DataRequired(message="Email address is required."),
            Regexp(EMAIL_REGEX, message="Please enter a valid email address."),
        ],
    )
    password = PasswordField(
        "Password",
        validators=[DataRequired(message="Password is required.")],
    )
    remember = BooleanField("Remember me")


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.overview"))

    form = RegisterForm()
    if form.validate_on_submit():
        normalized_email = form.email.data.strip().lower()
        existing = User.query.filter_by(email=normalized_email).first()
        if existing:
            flash("An account with this email already exists. Please log in.", "error")
            return render_template("register.html", form=form), 400

        user = User(
            name=form.name.data.strip(),
            email=normalized_email,
        )
        user.set_password(form.password.data)
        db.session.add(user)
        db.session.flush()

        welcome = Notification(
            user_id=user.id,
            message="Welcome to FinSync! Add a bank account or load sample demo data to explore.",
            notification_type="info",
        )
        db.session.add(welcome)
        db.session.commit()

        login_user(user)
        flash("Account created successfully! Welcome to FinSync.", "success")
        return redirect(url_for("dashboard.overview"))

    return render_template("register.html", form=form)


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.overview"))

    form = LoginForm()
    if form.validate_on_submit():
        normalized_email = form.email.data.strip().lower()

        if is_login_rate_limited(normalized_email):
            flash(
                "Too many failed login attempts. Please wait 5 minutes before trying again.",
                "error",
            )
            return render_template("login.html", form=form), 429

        user = User.query.filter_by(email=normalized_email).first()
        if user and user.check_password(form.password.data):
            clear_failed_logins(normalized_email)
            login_user(user, remember=bool(form.remember.data))
            flash(f"Welcome back, {user.name}!", "success")
            next_page = request.args.get("next")
            if next_page and next_page.startswith("/"):
                return redirect(next_page)
            return redirect(url_for("dashboard.overview"))

        record_failed_login(normalized_email)
        flash("Invalid email or password. Please try again.", "error")
        return render_template("login.html", form=form), 401

    return render_template("login.html", form=form)


@auth_bp.route("/logout", methods=["POST", "GET"])
@login_required
def logout():
    logout_user()
    flash("You have been safely logged out.", "info")
    return redirect(url_for("home"))


@auth_bp.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    if request.method == "POST":
        action = request.form.get("action", "")

        if action == "update_profile":
            name = (request.form.get("name") or "").strip()
            dark_mode = request.form.get("dark_mode") == "on"
            if len(name) < 2:
                flash("Name must be at least 2 characters.", "error")
            else:
                current_user.name = name
                current_user.dark_mode = dark_mode
                db.session.commit()
                flash("Profile preferences updated.", "success")

        elif action == "change_password":
            old_pw = request.form.get("current_password") or ""
            new_pw = request.form.get("new_password") or ""
            confirm_pw = request.form.get("confirm_password") or ""
            if not current_user.check_password(old_pw):
                flash("Current password is incorrect.", "error")
            elif len(new_pw) < 8:
                flash("New password must be at least 8 characters.", "error")
            elif new_pw != confirm_pw:
                flash("New passwords do not match.", "error")
            else:
                current_user.set_password(new_pw)
                db.session.commit()
                flash("Password changed successfully.", "success")

        elif action == "generate_api_token":
            raw_token = f"fs_{secrets.token_urlsafe(24)}"
            current_user.api_token_hash = hash_api_token(raw_token)
            current_user.api_token_prefix = raw_token[:10] + "..."
            db.session.commit()
            # Show raw token once via flash so user can copy it for Android/API tests
            flash(
                f"New API token generated (copy now, shown once): {raw_token}",
                "success",
            )

        elif action == "revoke_api_token":
            current_user.api_token_hash = None
            current_user.api_token_prefix = None
            db.session.commit()
            flash("API token revoked.", "info")

        elif action == "delete_account":
            confirm_email = (request.form.get("confirm_email") or "").strip().lower()
            if confirm_email != current_user.email:
                flash("Email confirmation did not match. Account not deleted.", "error")
            else:
                user_to_delete = db.session.get(User, current_user.id)
                logout_user()
                db.session.delete(user_to_delete)
                db.session.commit()
                flash("Your account and all financial records have been deleted.", "info")
                return redirect(url_for("home"))

        return redirect(url_for("auth.settings"))

    return render_template("settings.html")


@auth_bp.route("/toggle-dark-mode", methods=["POST"])
@login_required
def toggle_dark_mode():
    current_user.dark_mode = not current_user.dark_mode
    db.session.commit()
    return {"dark_mode": current_user.dark_mode}
