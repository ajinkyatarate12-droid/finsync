"""
app.py - Main Flask Application Entry Point for FinSync.

Initializes SQLAlchemy, Flask-Login, Flask-WTF CSRF protection, security headers,
and registers all modular backend blueprints.
"""

from flask import Flask, render_template
from flask_login import LoginManager, current_user
from flask_wtf.csrf import CSRFProtect

from backend.accounts import accounts_bp
from backend.analytics import analytics_bp
from backend.api import api_bp, dashboard_bp
from backend.assistant import assistant_bp
from backend.auth import auth_bp
from backend.budgets import budgets_bp
from backend.calendar_view import calendar_bp
from backend.importer import importer_bp
from backend.insights import insights_bp
from backend.reports import reports_bp
from backend.savings import savings_bp
from backend.splits import splits_bp
from backend.subscriptions import subscriptions_bp
from backend.transactions import transactions_bp
from config import Config
from database import Notification, User, db, format_inr

csrf = CSRFProtect()
login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.login_message = "Please log in to access your FinSync dashboard."
login_manager.login_message_category = "info"


@login_manager.user_loader
def load_user(user_id: str):
    try:
        return db.session.get(User, int(user_id))
    except Exception:
        return None


def create_app(config_class=Config) -> Flask:
    """Application factory pattern supporting both production/dev and pytest configs."""
    app = Flask(__name__)
    app.config.from_object(config_class)

    db.init_app(app)
    csrf.init_app(app)
    login_manager.init_app(app)

    # Register modular blueprints
    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(transactions_bp)
    app.register_blueprint(accounts_bp)
    app.register_blueprint(budgets_bp)
    app.register_blueprint(analytics_bp)
    app.register_blueprint(insights_bp)
    app.register_blueprint(importer_bp)
    app.register_blueprint(reports_bp)
    app.register_blueprint(savings_bp)
    app.register_blueprint(subscriptions_bp)
    app.register_blueprint(splits_bp)
    app.register_blueprint(calendar_bp)
    app.register_blueprint(assistant_bp)
    app.register_blueprint(api_bp)

    # REST API v1 uses Bearer token / X-API-Key auth rather than browser cookies
    csrf.exempt(api_bp)

    @app.context_processor
    def inject_globals():
        unread_count = 0
        if current_user.is_authenticated:
            unread_count = Notification.query.filter_by(
                user_id=current_user.id, is_read=False
            ).count()
        return {
            "unread_notifications_count": unread_count,
            "format_inr": format_inr,
        }

    @app.after_request
    def apply_security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        return response

    @app.route("/")
    def home():
        return render_template("index.html")

    with app.app_context():
        db.create_all()

    return app


app = create_app()


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=app.config.get("PORT", 5001))
