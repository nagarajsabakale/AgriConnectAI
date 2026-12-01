"""Authentication endpoint tests using an isolated in-memory repository fake.

These unit tests exercise route validation and JWT behavior without connecting
to or modifying the development PostgreSQL database.
"""

import pytest
from click.testing import CliRunner
from flask_jwt_extended import create_access_token

from app import create_app
from app.api import auth as auth_routes
from app.extensions import db
from app.models import User


class MemorySession:
    def __init__(self, users):
        self.users = users
        self.pending = []

    def add(self, user):
        user.id = max(self.users, default=0) + len(self.pending) + 1
        user.is_active = True
        self.pending.append(user)

    def commit(self):
        for user in self.pending:
            self.users[user.id] = user
        self.pending.clear()

    def rollback(self):
        self.pending.clear()

    def get(self, model, user_id):
        assert model is User
        return self.users.get(user_id)

    def scalar(self, statement):
        if "count(" in str(statement).lower():
            return sum(user.role == "ADMIN" for user in self.users.values())
        return 0

    def remove(self):
        return None


@pytest.fixture
def auth_client(monkeypatch):
    users = {}
    session = MemorySession(users)
    monkeypatch.setattr(db, "session", session)
    monkeypatch.setattr(
        auth_routes, "find_user_by_email",
        lambda email: next((user for user in users.values() if user.email == email), None),
    )
    monkeypatch.setattr(
        auth_routes, "find_user_by_phone",
        lambda phone: next((user for user in users.values() if user.phone == phone), None),
    )
    monkeypatch.setattr(auth_routes, "find_user_by_id", lambda user_id: users.get(user_id))

    app = create_app(
        "testing",
        {
            "SQLALCHEMY_DATABASE_URI": "postgresql+psycopg://test.invalid/test_db",
            "SECRET_KEY": "unit-test-only-secret-at-least-thirty-two-bytes",
            "JWT_SECRET_KEY": "unit-test-only-jwt-secret-at-least-thirty-two-bytes",
        },
    )
    return app.test_client(), users


def registration_payload(**overrides):
    payload = {
        "full_name": "Sample User",
        "email": "sample@example.com",
        "phone": "9876543210",
        "password": "SamplePassword123",
        "role": "FARMER",
    }
    payload.update(overrides)
    return payload


def register(client, **overrides):
    return client.post("/api/auth/register", json=registration_payload(**overrides))


def login(client, email="sample@example.com", password="SamplePassword123"):
    response = client.post("/api/auth/login", json={"email": email, "password": password})
    return response, response.get_json().get("data", {}).get("access_token")


def auth_headers(token):
    return {"Authorization": f"Bearer {token}"}


def test_farmer_registration_succeeds_and_normalizes_email(auth_client):
    client, users = auth_client
    response = register(client, email=" Farmer@Example.COM ")

    assert response.status_code == 201
    assert response.get_json()["data"]["user"]["role"] == "FARMER"
    assert response.get_json()["data"]["user"]["email"] == "farmer@example.com"
    assert "password_hash" not in response.get_json()["data"]["user"]
    assert len(users) == 1


def test_buyer_registration_succeeds(auth_client):
    client, _users = auth_client
    response = register(
        client,
        full_name="Sample Buyer",
        email="buyer@example.com",
        phone="9876543211",
        role="BUYER",
    )
    assert response.status_code == 201
    assert response.get_json()["data"]["user"]["role"] == "BUYER"


def test_public_registration_rejects_admin(auth_client):
    client, users = auth_client
    response = register(client, role="ADMIN")
    assert response.status_code == 403
    assert len(users) == 0


def test_registration_requires_explicit_role(auth_client):
    client, _users = auth_client
    payload = registration_payload()
    payload.pop("role")
    response = client.post("/api/auth/register", json=payload)
    assert response.status_code == 400


def test_duplicate_email_is_rejected(auth_client):
    client, _users = auth_client
    assert register(client).status_code == 201
    response = register(client, phone="9876543212")
    assert response.status_code == 409


def test_duplicate_phone_is_rejected(auth_client):
    client, _users = auth_client
    assert register(client).status_code == 201
    response = register(client, email="other@example.com")
    assert response.status_code == 409


def test_invalid_email_is_rejected(auth_client):
    client, _users = auth_client
    assert register(client, email="not-an-email").status_code == 400


def test_invalid_phone_is_rejected(auth_client):
    client, _users = auth_client
    assert register(client, phone="12345abcde").status_code == 400


def test_short_password_is_rejected(auth_client):
    client, _users = auth_client
    assert register(client, password="short").status_code == 400


def test_registration_stores_hash_only(auth_client):
    client, users = auth_client
    response = register(client)
    user = next(iter(users.values()))
    assert response.status_code == 201
    assert user.password_hash != "SamplePassword123"
    assert user.verify_password("SamplePassword123")
    assert "password_hash" not in response.get_json()["data"]["user"]


def test_login_returns_jwt_for_registered_user(auth_client):
    client, _users = auth_client
    assert register(client).status_code == 201
    response, token = login(client, email="SAMPLE@example.com")
    assert response.status_code == 200
    assert isinstance(token, str) and token
    assert response.get_json()["data"]["user"]["role"] == "FARMER"


def test_login_rejects_invalid_password(auth_client):
    client, _users = auth_client
    register(client)
    response, _token = login(client, password="wrong-password")
    assert response.status_code == 401
    assert response.get_json()["message"] == "Invalid email or password."


def test_login_rejects_unknown_email_generically(auth_client):
    client, _users = auth_client
    response, _token = login(client, email="unknown@example.com")
    assert response.status_code == 401
    assert response.get_json()["message"] == "Invalid email or password."


def test_inactive_user_cannot_login(auth_client):
    client, users = auth_client
    register(client)
    next(iter(users.values())).is_active = False
    response, _token = login(client)
    assert response.status_code == 403


def test_me_requires_jwt(auth_client):
    client, _users = auth_client
    response = client.get("/api/auth/me")
    assert response.status_code == 401


def test_me_returns_safe_current_user(auth_client):
    client, _users = auth_client
    register(client)
    _response, token = login(client)
    response = client.get("/api/auth/me", headers=auth_headers(token))
    assert response.status_code == 200
    user = response.get_json()["data"]["user"]
    assert user["email"] == "sample@example.com"
    assert "password_hash" not in user


def test_farmer_is_denied_admin_route(auth_client):
    client, _users = auth_client
    register(client)
    _response, token = login(client)
    response = client.get("/api/auth/admin-test", headers=auth_headers(token))
    assert response.status_code == 403


def test_admin_can_access_admin_route(auth_client):
    client, users = auth_client
    admin = User(
        full_name="Test Administrator",
        email="admin@example.com",
        phone="9876500000",
        password_hash=User.hash_password("AdminPassword123"),
        role="ADMIN",
        is_active=True,
    )
    admin.id = 99
    users[admin.id] = admin
    with client.application.app_context():
        token = create_access_token(identity=str(admin.id), additional_claims={"role": "ADMIN"})

    response = client.get("/api/auth/admin-test", headers=auth_headers(token))
    assert response.status_code == 200
    assert response.get_json()["data"]["role"] == "ADMIN"


def test_buyer_is_denied_farmer_route(auth_client):
    client, _users = auth_client
    register(client, role="BUYER")
    _response, token = login(client)
    response = client.get("/api/auth/farmer-test", headers=auth_headers(token))
    assert response.status_code == 403


def test_farmer_can_access_farmer_route(auth_client):
    client, _users = auth_client
    register(client)
    _response, token = login(client)
    response = client.get("/api/auth/farmer-test", headers=auth_headers(token))
    assert response.status_code == 200
    assert response.get_json()["data"]["role"] == "FARMER"


def test_buyer_can_access_buyer_route(auth_client):
    client, _users = auth_client
    register(client, role="BUYER")
    _response, token = login(client)
    response = client.get("/api/auth/buyer-test", headers=auth_headers(token))
    assert response.status_code == 200
    assert response.get_json()["data"]["role"] == "BUYER"


def test_invalid_jwt_is_rejected(auth_client):
    client, _users = auth_client
    response = client.get("/api/auth/me", headers=auth_headers("not-a-token"))
    assert response.status_code == 401


def test_inactive_user_cannot_use_existing_token(auth_client):
    client, users = auth_client
    register(client)
    _response, token = login(client)
    next(iter(users.values())).is_active = False
    response = client.get("/api/auth/me", headers=auth_headers(token))
    assert response.status_code == 401


def test_cli_creates_initial_admin_with_hidden_password(auth_client):
    client, users = auth_client
    result = CliRunner().invoke(
        client.application.cli,
        ["create-admin"],
        input=(
            "Test Administrator\nadmin@example.com\n9876500000\n"
            "AdminPassword123\nAdminPassword123\n"
        ),
    )

    assert result.exit_code == 0
    assert "Initial administrator account created." in result.output
    assert "AdminPassword123" not in result.output
    admin = next(user for user in users.values() if user.role == "ADMIN")
    assert admin.verify_password("AdminPassword123")
    assert admin.password_hash != "AdminPassword123"


def test_cli_refuses_a_second_admin(auth_client):
    client, users = auth_client
    existing = User(
        full_name="Existing Administrator",
        email="existing-admin@example.com",
        phone="9876500001",
        password_hash=User.hash_password("ExistingAdmin123"),
        role="ADMIN",
        is_active=True,
    )
    existing.id = 77
    users[existing.id] = existing

    result = CliRunner().invoke(client.application.cli, ["create-admin"])
    assert result.exit_code != 0
    assert "administrator already exists" in result.output.lower()
    assert len(users) == 1
