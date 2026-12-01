"""Profile and password reset authorization/security tests on SQLite."""

from datetime import datetime, timedelta, timezone
from io import BytesIO

import pytest
from cryptography.fernet import Fernet
from flask_jwt_extended import create_access_token
from PIL import Image
from sqlalchemy import event, select

from app import create_app
from app.api import auth as auth_routes
from app.extensions import db
from app.models import FarmerPaymentMerchant, PasswordResetAttempt, User


@pytest.fixture
def profile_app(tmp_path):
    app = create_app("testing", {
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "SECRET_KEY": "profile-test-secret-at-least-thirty-two-bytes",
        "JWT_SECRET_KEY": "profile-test-jwt-secret-at-least-thirty-two-bytes",
        "PROFILE_PHOTO_FOLDER": str(tmp_path / "profile-photos"),
        "MAIL_SERVER": "smtp.example.test",
        "MAIL_PORT": 587,
        "MAIL_DEFAULT_SENDER": "noreply@example.test",
        "MAIL_USE_TLS": True,
        "PUBLIC_APP_URL": "http://localhost:5173",
    })
    with app.app_context():
        @event.listens_for(db.engine, "connect")
        def sqlite_foreign_keys(connection, _record):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        db.create_all()
        users = [
            User(full_name="Farmer One", email="farmer@example.test", phone="9130000001",
                 password_hash=User.hash_password("OldPassword123"), role="FARMER"),
            User(full_name="Buyer One", email="buyer@example.test", phone="9130000002",
                 password_hash=User.hash_password("OldPassword123"), role="BUYER"),
            User(full_name="Other Buyer", email="other@example.test", phone="9130000003",
                 password_hash=User.hash_password("OldPassword123"), role="BUYER"),
            User(full_name="Admin One", email="admin@example.test", phone="9130000004",
                 password_hash=User.hash_password("OldPassword123"), role="ADMIN"),
        ]
        db.session.add_all(users)
        db.session.commit()
        ids = {key: user.id for key, user in zip(("farmer", "buyer", "other", "admin"), users)}
        tokens = {key: create_access_token(identity=str(user.id), additional_claims={"auth_version": 0})
                  for key, user in zip(("farmer", "buyer", "other", "admin"), users)}
    yield app, tokens, ids
    with app.app_context():
        db.drop_all()


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_profile_edit_and_ownership_scope(profile_app):
    app, tokens, ids = profile_app
    client = app.test_client()
    response = client.patch("/api/auth/profile", headers=auth(tokens["farmer"]), json={
        "full_name": "Updated Farmer", "email": "updated@example.test", "phone": "9130000099",
    })
    assert response.status_code == 200
    assert response.get_json()["data"]["user"]["full_name"] == "Updated Farmer"
    assert client.patch("/api/auth/profile", headers=auth(tokens["farmer"]), json={"role": "ADMIN"}).status_code == 400
    assert client.patch("/api/auth/profile", headers=auth(tokens["farmer"]), json={"phone": "bad"}).status_code == 400
    assert client.patch("/api/auth/profile", headers=auth(tokens["farmer"]), json={"email": "other@example.test"}).status_code == 409
    assert client.get("/api/auth/profile", headers=auth(tokens["admin"])).status_code == 403
    assert client.get("/api/auth/profile").status_code == 401


def test_role_specific_profile_completion_requires_approved_verified_mapping(profile_app):
    app, tokens, ids = profile_app
    client = app.test_client()
    farmer = client.get("/api/auth/profile", headers=auth(tokens["farmer"])).get_json()["data"]["completion"]
    buyer = client.get("/api/auth/profile", headers=auth(tokens["buyer"])).get_json()["data"]["completion"]
    assert farmer["percentage"] == 60
    assert farmer["merchant_mapping_status"] == "Not submitted"
    assert buyer["percentage"] == 75
    with app.app_context():
        db.session.add(FarmerPaymentMerchant(
            farmer_id=ids["farmer"], gateway_merchant_reference="farmer-ref", status="PENDING_VERIFICATION",
            environment="SANDBOX",
        ))
        db.session.commit()
    pending = client.get("/api/auth/profile", headers=auth(tokens["farmer"])).get_json()["data"]["completion"]
    assert pending["percentage"] == 60
    assert pending["merchant_mapping_status"] == "Pending verification"
    with app.app_context():
        mapping = db.session.scalar(select(FarmerPaymentMerchant))
        mapping.status = "ACTIVE"
        mapping.ownership_verified_at = datetime.now(timezone.utc)
        mapping.gateway_api_key_encrypted = "encrypted-key"
        mapping.gateway_api_secret_encrypted = "encrypted-secret"
        db.session.commit()
        db.session.get(User, ids["farmer"]).profile_photo_filename = "profile-" + "a" * 32 + ".jpg"
        db.session.commit()
    approved = client.get("/api/auth/profile", headers=auth(tokens["farmer"])).get_json()["data"]["completion"]
    assert approved["percentage"] == 100
    assert approved["merchant_mapping_status"] == "Approved"


def test_profile_photo_validation_replacement_and_private_download(profile_app):
    app, tokens, _ids = profile_app
    client = app.test_client()
    assert client.get("/api/auth/profile/photo", headers=auth(tokens["farmer"])).status_code == 404
    invalid = client.post("/api/auth/profile/photo", headers=auth(tokens["farmer"]),
                          data={"photo": (BytesIO(b"not-an-image"), "photo.jpg")}, content_type="multipart/form-data")
    assert invalid.status_code == 400
    image = Image.new("RGB", (8, 8), "green")
    data = BytesIO()
    image.save(data, format="PNG")
    uploaded = client.post("/api/auth/profile/photo", headers=auth(tokens["farmer"]),
                           data={"photo": (BytesIO(data.getvalue()), "profile.png")}, content_type="multipart/form-data")
    assert uploaded.status_code == 200
    assert uploaded.get_json()["data"]["user"]["profile_photo_url"] == "/api/auth/profile/photo"
    photo = client.get("/api/auth/profile/photo", headers=auth(tokens["farmer"]))
    assert photo.status_code == 200 and photo.mimetype == "image/jpeg"
    assert photo.headers["Cache-Control"] == "private, no-store"
    assert client.get("/api/auth/profile/photo", headers=auth(tokens["other"])).status_code == 404
    assert client.get("/api/auth/profile/photo").status_code == 401
    removed = client.delete("/api/auth/profile/photo", headers=auth(tokens["farmer"]))
    assert removed.status_code == 200


def test_password_change_checks_current_and_invalidates_old_session(profile_app):
    app, tokens, ids = profile_app
    client = app.test_client()
    bad = client.post("/api/auth/password/change", headers=auth(tokens["buyer"]), json={
        "current_password": "wrong", "new_password": "AValidNewPassword123",
    })
    assert bad.status_code == 400
    weak = client.post("/api/auth/password/change", headers=auth(tokens["buyer"]), json={
        "current_password": "OldPassword123", "new_password": "short",
    })
    assert weak.status_code == 400
    changed = client.post("/api/auth/password/change", headers=auth(tokens["buyer"]), json={
        "current_password": "OldPassword123", "new_password": "AValidNewPassword123",
    })
    assert changed.status_code == 200
    assert client.get("/api/auth/me", headers=auth(tokens["buyer"])).status_code == 401
    with app.app_context():
        user = db.session.get(User, ids["buyer"])
        assert user.verify_password("AValidNewPassword123")
        assert user.auth_version == 1


def test_forgot_reset_is_non_enumerating_single_use_expiring_and_revokes_sessions(profile_app, monkeypatch):
    app, tokens, ids = profile_app
    sent = []
    monkeypatch.setattr(auth_routes, "_send_reset_email", lambda email, token: sent.append((email, token)))
    client = app.test_client()
    existing = client.post("/api/auth/password/forgot", json={"email": "buyer@example.test"})
    missing = client.post("/api/auth/password/forgot", json={"email": "missing@example.test"})
    assert existing.status_code == missing.status_code == 202
    assert existing.get_json()["message"] == missing.get_json()["message"]
    assert "token" not in str(existing.get_json()).lower()
    assert len(sent) == 1
    email, raw_token = sent[0]
    assert email == "buyer@example.test"
    with app.app_context():
        reset = db.session.scalar(select(PasswordResetAttempt).where(PasswordResetAttempt.user_id == ids["buyer"]))
        assert reset.token_hash != raw_token
        assert (reset.expires_at.replace(tzinfo=timezone.utc) if reset.expires_at.tzinfo is None
                else reset.expires_at) > datetime.now(timezone.utc)
    response = client.post("/api/auth/password/reset", json={"token": raw_token, "new_password": "BrandNewPassword123"})
    assert response.status_code == 200
    assert client.post("/api/auth/password/reset", json={"token": raw_token, "new_password": "SecondPassword123"}).status_code == 400
    assert client.get("/api/auth/me", headers=auth(tokens["buyer"])).status_code == 401
    with app.app_context():
        buyer = db.session.get(User, ids["buyer"])
        assert buyer.verify_password("BrandNewPassword123")
        assert buyer.auth_version == 1


def test_reset_token_expiry_and_rate_limit(profile_app, monkeypatch):
    app, _tokens, ids = profile_app
    sent = []
    monkeypatch.setattr(auth_routes, "_send_reset_email", lambda email, token: sent.append(token))
    client = app.test_client()
    assert client.post("/api/auth/password/forgot", json={"email": "buyer@example.test"}).status_code == 202
    with app.app_context():
        reset = db.session.scalar(select(PasswordResetAttempt).where(PasswordResetAttempt.user_id == ids["buyer"]))
        reset.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.session.commit()
    expired = client.post("/api/auth/password/reset", json={"token": sent[0], "new_password": "BrandNewPassword123"})
    assert expired.status_code == 400
    # New app clients share the same address, so subsequent requests hit the persistent limiter.
    for _ in range(5):
        client.post("/api/auth/password/forgot", json={"email": "buyer@example.test"})
    assert len(sent) <= 5
    response = client.post("/api/auth/password/forgot", json={"email": "unknown@example.test"})
    assert response.status_code == 202
    assert response.get_json()["message"] == "If an account matches that email, password reset instructions will be sent."


def test_email_delivery_failure_keeps_response_account_neutral(profile_app, monkeypatch):
    app, _tokens, ids = profile_app
    def fail_send(_email, _token):
        raise RuntimeError("mock SMTP failure")
    monkeypatch.setattr(auth_routes, "_send_reset_email", fail_send)
    client = app.test_client()
    known = client.post("/api/auth/password/forgot", json={"email": "buyer@example.test"})
    unknown = client.post("/api/auth/password/forgot", json={"email": "unknown@example.test"})
    assert known.status_code == unknown.status_code == 202
    assert known.get_json()["message"] == unknown.get_json()["message"]
    with app.app_context():
        token_attempt = db.session.scalar(select(PasswordResetAttempt).where(
            PasswordResetAttempt.user_id == ids["buyer"]
        ))
        assert token_attempt.used_at is not None
