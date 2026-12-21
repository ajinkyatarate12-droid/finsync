"""Shared pytest fixtures for FinSync test suite."""

import os
import sys

import pytest

# Ensure project root is importable
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from backend.auth import _FAILED_LOGIN_LOG
from config import TestConfig
from database import User, db


@pytest.fixture
def app():
    _FAILED_LOGIN_LOG.clear()
    application = create_app(TestConfig)
    with application.app_context():
        db.create_all()
        yield application
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


def register_and_login(client, name="Test Student", email="student@example.com", password="Password123"):
    client.post(
        "/register",
        data={
            "name": name,
            "email": email,
            "password": password,
            "confirm_password": password,
        },
        follow_redirects=True,
    )
    return client
