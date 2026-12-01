"""Tests for application creation and the health endpoint."""

import os
from unittest.mock import Mock

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app import create_app
from app.extensions import db


@pytest.fixture
def app(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    application = create_app(
        "testing",
        {"SQLALCHEMY_DATABASE_URI": "postgresql+psycopg://test.invalid/test_db"},
    )
    yield application


@pytest.fixture
def client(app):
    return app.test_client()


def test_application_factory_creates_flask_app(app):
    assert app.name == "app"
    assert app.config["TESTING"] is True


def test_health_without_database_configuration_is_safe(client):
    client.application.config["SQLALCHEMY_DATABASE_URI"] = None
    response = client.get("/api/health")

    assert response.status_code == 503
    assert response.get_json() == {
        "status": "error",
        "application": "AgriConnect AI",
        "api": "running",
        "database": "unavailable",
    }


def test_health_reports_connected_when_database_check_succeeds(app, client, monkeypatch):
    execute = Mock(return_value=Mock(scalar_one=lambda: 1))
    session = Mock(execute=execute)
    monkeypatch.setattr(db, "session", session)

    # Bind only for this test so the health route exercises its actual SELECT 1 call.
    app.config["SQLALCHEMY_DATABASE_URI"] = "postgresql+psycopg://test.invalid/test_db"
    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.get_json() == {
        "status": "success",
        "application": "AgriConnect AI",
        "api": "running",
        "database": "connected",
    }
    execute.assert_called_once()
    assert str(execute.call_args.args[0]) == "SELECT 1"


def test_health_handles_database_failure_without_leaking_details(app, client, monkeypatch):
    failure = OperationalError("SELECT 1", {}, Exception("sensitive connection details"))
    execute = Mock(side_effect=failure)
    remove = Mock()
    monkeypatch.setattr(db, "session", Mock(execute=execute, remove=remove))
    app.config["SQLALCHEMY_DATABASE_URI"] = "postgresql+psycopg://test.invalid/test_db"

    response = client.get("/api/health")
    body = response.get_data(as_text=True)

    assert response.status_code == 503
    assert response.get_json()["database"] == "unavailable"
    assert "sensitive connection details" not in body
    assert "test.invalid" not in body
    # Flask-SQLAlchemy removes scoped sessions during app-context teardown.


@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not configured")
def test_health_connects_to_separate_test_database(monkeypatch):
    """Optional integration check; it only executes SELECT 1, never writes data."""
    application = create_app(
        "testing",
        {"SQLALCHEMY_DATABASE_URI": os.environ["TEST_DATABASE_URL"]},
    )
    response = application.test_client().get("/api/health")

    assert response.status_code == 200
    assert response.get_json()["database"] == "connected"
