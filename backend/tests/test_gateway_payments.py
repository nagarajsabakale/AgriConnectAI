"""Mocked AgriConnect-to-gateway integration tests; no network/provider calls."""

import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from cryptography.fernet import Fernet
from flask_jwt_extended import create_access_token
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError

from app import create_app
from app.extensions import db
from app.models import (
    Bid, CropListing, FarmerPaymentMerchant, GatewayWebhookEvent, Invoice, Payment,
    TradeAllocation, User,
)
from app.services.gateway_client import GatewayClient, GatewayError, GatewayNotFound, GatewayUnavailable
from app.services.gateway_crypto import credential_fingerprint, encrypt_credential


@pytest.fixture
def gateway_app():
    encryption_key = Fernet.generate_key().decode("ascii")
    app = create_app("testing", {
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "SECRET_KEY": "gateway-test-secret-at-least-thirty-two-bytes",
        "JWT_SECRET_KEY": "gateway-test-jwt-secret-at-least-thirty-two-bytes",
        "GATEWAY_BASE_URL": "http://127.0.0.1:8000",
        "GATEWAY_CREDENTIAL_ENCRYPTION_KEY": encryption_key,
        "GATEWAY_TIMEOUT_SECONDS": 2,
        "GATEWAY_WEBHOOK_TOLERANCE_SECONDS": 300,
    })
    with app.app_context():
        @event.listens_for(db.engine, "connect")
        def enable_sqlite_foreign_keys(connection, _record):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        db.create_all()
        farmer = User(full_name="Farmer One", email="farmer@example.test", phone="9110000101",
                      password_hash=User.hash_password("TestPassword123"), role="FARMER")
        buyer = User(full_name="Buyer One", email="buyer@example.test", phone="9110000102",
                     password_hash=User.hash_password("TestPassword123"), role="BUYER")
        other_buyer = User(full_name="Buyer Two", email="buyer2@example.test", phone="9110000103",
                           password_hash=User.hash_password("TestPassword123"), role="BUYER")
        other_farmer = User(full_name="Farmer Two", email="farmer2@example.test", phone="9110000104",
                            password_hash=User.hash_password("TestPassword123"), role="FARMER")
        admin = User(full_name="Administrator", email="admin@example.test", phone="9110000105",
                     password_hash=User.hash_password("TestPassword123"), role="ADMIN")
        db.session.add_all([farmer, buyer, other_buyer, other_farmer, admin])
        db.session.flush()
        listing = CropListing(
            farmer_id=farmer.id, crop_name="Tomato", total_quantity=Decimal("10"),
            accepted_quantity=Decimal("2"), remaining_quantity=Decimal("8"), quantity_unit="kg",
            expected_price=Decimal("25"), minimum_price=Decimal("20"), location="Mysuru",
            status="PARTIALLY_SOLD", expiry_time=datetime.now(timezone.utc) + timedelta(days=1),
        )
        db.session.add(listing)
        db.session.flush()
        bid = Bid(listing_id=listing.id, buyer_id=buyer.id, bid_price=Decimal("25.00"),
                  requested_quantity=Decimal("2"), status="ACCEPTED")
        db.session.add(bid)
        db.session.flush()
        allocation = TradeAllocation(
            listing_id=listing.id, bid_id=bid.id, buyer_id=buyer.id, farmer_id=farmer.id,
            accepted_quantity=Decimal("2"), price_per_unit=Decimal("25.00"),
            total_amount=Decimal("50.00"),
        )
        db.session.add(allocation)
        db.session.commit()
        user_rows = {
            "farmer": farmer, "buyer": buyer, "other_buyer": other_buyer,
            "other_farmer": other_farmer, "admin": admin,
        }
        ids = {key: value.id for key, value in user_rows.items()}
        ids["allocation"] = allocation.id
        tokens = {key: create_access_token(identity=str(user.id), additional_claims={"role": user.role})
                  for key, user in user_rows.items()}
    yield app, tokens, ids
    with app.app_context():
        db.drop_all()


def auth(token):
    return {"Authorization": "Bearer " + token}


def make_profile(app, ids, *, reference="farmer-gateway-verified", key="test_key_farmer_unique"):
    with app.app_context():
        profile = FarmerPaymentMerchant(
            farmer_id=ids["farmer"],
            gateway_merchant_reference=reference,
            status="ACTIVE",
            environment="SANDBOX",
            reviewed_by=ids["admin"],
            ownership_verified_at=datetime.now(timezone.utc),
            gateway_api_key_encrypted=encrypt_credential(key),
            gateway_api_secret_encrypted=encrypt_credential("private-api-secret"),
            gateway_webhook_secret_encrypted=encrypt_credential("private-webhook-secret"),
            gateway_key_fingerprint=credential_fingerprint(key),
        )
        db.session.add(profile)
        db.session.commit()
        return profile.id


def install_gateway_mock(monkeypatch, *, status="pending", utr=None, fail_create=False,
                         order_exists_after_failure=True, account_provider="phonepe_pg",
                         account_mode="provider", overrides=None):
    state = {"status": status, "utr": utr, "exists": False, "posts": 0, "gets": 0,
             "fail_create": fail_create, "order_exists_after_failure": order_exists_after_failure,
             "account_provider": account_provider, "account_mode": account_mode,
             "overrides": overrides or {}}

    def order_data(payment_client_order_id, amount="50.00"):
        data = {
            "order_id": "GATEWAY-ORDER-1",
            "client_order_id": payment_client_order_id,
            "amount": amount,
            "currency": "INR",
            "status": state["status"],
            "environment": "sandbox",
            "sandbox_mode": state["account_mode"],
            "payment_provider": state["account_provider"],
            "payment_url": "http://127.0.0.1:8000/pay/GATEWAY-ORDER-1",
            "utr": state["utr"],
        }
        data.update(state["overrides"])
        return {"success": True, "data": data}

    def fake_request(self, method, path, body=None):
        if method == "GET" and path == "accounts":
            return {"success": True, "environment": "sandbox", "data": [{
                "id": 17, "provider": state["account_provider"], "is_active": True,
                "is_default": True,
            }]}
        if method == "POST" and path == "orders":
            state["posts"] += 1
            state["client_order_id"] = body["client_order_id"]
            if state["fail_create"]:
                state["exists"] = state["order_exists_after_failure"]
                raise GatewayUnavailable("Mock network timeout.")
            state["exists"] = True
            return order_data(body["client_order_id"], body["amount"])
        if method == "GET" and path.startswith("orders/"):
            state["gets"] += 1
            if not state["exists"]:
                raise GatewayNotFound("Mock not found.")
            return order_data(state["client_order_id"])
        raise AssertionError("Unexpected gateway request: " + method + " " + path)

    monkeypatch.setattr(GatewayClient, "_request", fake_request)
    return state


def initiate(client, token, allocation_id):
    return client.post("/api/payments/allocations/" + str(allocation_id), headers=auth(token), json={})


def webhook_request(client, token, *, event_id="event-001", event_type="order.paid",
                    sequence=1, timestamp=None, signature_override=None):
    timestamp = int(time.time()) if timestamp is None else timestamp
    payload = {
        "event_id": event_id,
        "event_sequence": sequence,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "event": event_type,
        "data": {
            "order_id": "GATEWAY-ORDER-1",
            "client_order_id": "agri-allocation-1",
            "amount": "50.00",
            "currency": "INR",
            "status": {
                "order.paid": "paid", "order.pending": "pending", "order.timeout": "pending",
                "order.failed": "failed", "order.expired": "expired", "order.under_review": "review",
            }[event_type],
            "environment": "sandbox",
            "sandbox_mode": "provider",
            "payment_provider": "phonepe_pg",
            "utr": "UTR-VERIFIED-1",
            "customer": {"email": "must-not-be-stored@example.test"},
        },
    }
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    signed = str(timestamp).encode("ascii") + b"." + raw
    signature = hmac.new(b"private-webhook-secret", signed, hashlib.sha256).hexdigest()
    if signature_override is not None:
        signature = signature_override
    return client.post("/api/payments/webhook", data=raw, content_type="application/json", headers={
        "X-Signature": f"t={timestamp},v1={signature}",
        "X-Signature-Timestamp": str(timestamp),
        "X-Webhook-Timestamp": str(timestamp),
        "X-Event": event_type,
        "X-Event-Id": event_id,
    })


def test_credentials_are_authenticated_encryption_and_admin_responses_never_reveal_them(gateway_app):
    app, tokens, ids = gateway_app
    profile_id = make_profile(app, ids)
    with app.app_context():
        profile = db.session.get(FarmerPaymentMerchant, profile_id)
        assert "private-api-secret" not in profile.gateway_api_secret_encrypted
        assert profile.gateway_credentials()["api_secret"] == "private-api-secret"
    client = app.test_client()
    farmer_view = client.get("/api/payments/merchant-profile", headers=auth(tokens["farmer"]))
    assert farmer_view.status_code == 200
    assert farmer_view.get_json()["data"]["merchant_profile"]["credentials_configured"] is True
    assert "private-api-secret" not in str(farmer_view.get_json())
    admin_view = client.get("/api/payments/admin/merchant-profiles", headers=auth(tokens["admin"]))
    assert admin_view.status_code == 200
    assert "private-api-secret" not in str(admin_view.get_json())
    assert "private-webhook-secret" not in str(admin_view.get_json())
    assert client.get("/api/payments/admin/merchant-profiles", headers=auth(tokens["farmer"])).status_code == 403


def test_admin_must_explicitly_verify_ownership_and_shared_key_is_rejected(gateway_app):
    app, tokens, ids = gateway_app
    client = app.test_client()
    submitted = client.post("/api/payments/merchant-profile", headers=auth(tokens["farmer"]),
                            json={"gateway_merchant_reference": "farmer-pending"})
    assert submitted.status_code == 201
    profile_id = submitted.get_json()["data"]["merchant_profile"]["id"]
    credentials = {
        "status": "ACTIVE", "environment": "SANDBOX",
        "gateway_api_key": "test_key_unique_reviewed",
        "gateway_api_secret": "private-secret",
    }
    missing_review = client.patch(f"/api/payments/admin/merchant-profiles/{profile_id}",
                                  headers=auth(tokens["admin"]), json=credentials)
    assert missing_review.status_code == 409
    approved = client.patch(f"/api/payments/admin/merchant-profiles/{profile_id}",
                            headers=auth(tokens["admin"]), json={**credentials, "ownership_verified": True})
    assert approved.status_code == 200
    assert approved.get_json()["data"]["merchant_profile"]["status"] == "ACTIVE"
    assert approved.get_json()["data"]["merchant_profile"]["ownership_verified"] is True

    other_ref = client.post("/api/payments/merchant-profile", headers=auth(tokens["other_farmer"]),
                            json={"gateway_merchant_reference": "second-farmer-ref"})
    assert other_ref.status_code == 201
    other_profile_id = other_ref.get_json()["data"]["merchant_profile"]["id"]
    duplicate_key = client.patch(
        f"/api/payments/admin/merchant-profiles/{other_profile_id}",
        headers=auth(tokens["admin"]),
        json={**credentials, "ownership_verified": True},
    )
    assert duplicate_key.status_code == 409
    assert "private-secret" not in str(duplicate_key.get_json())


def test_gateway_request_uses_exact_auth_headers_and_never_puts_credentials_in_url(gateway_app):
    app, _tokens, ids = gateway_app
    make_profile(app, ids)

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _limit):
            return b'{"success":true,"data":[]}'

    class Opener:
        request = None
        timeout = None

        def open(self, req, timeout):
            self.request = req
            self.timeout = timeout
            return Response()

    with app.app_context():
        profile = db.session.get(FarmerPaymentMerchant, 1)
        client = GatewayClient(profile)
        opener = Opener()
        client.opener = opener
        client._request("GET", "accounts")
    assert opener.request.get_header("X-api-key") == "test_key_farmer_unique"
    assert opener.request.get_header("X-api-secret") == "private-api-secret"
    assert "private-api-secret" not in opener.request.full_url
    assert "test_key_farmer_unique" not in opener.request.full_url
    assert opener.timeout == 2


def test_only_explicit_provider_accounts_are_eligible_not_internal_simulator(gateway_app, monkeypatch):
    app, _tokens, ids = gateway_app
    make_profile(app, ids)
    state = install_gateway_mock(monkeypatch, account_provider="manual", account_mode="simulator")
    with app.app_context():
        profile = db.session.get(FarmerPaymentMerchant, 1)
        with pytest.raises(GatewayError):
            GatewayClient(profile).list_provider_accounts()
    assert state["posts"] == 0


def test_order_creation_reconciles_timeout_without_creating_second_order(gateway_app, monkeypatch):
    app, tokens, ids = gateway_app
    make_profile(app, ids)
    state = install_gateway_mock(monkeypatch, fail_create=True, order_exists_after_failure=True)
    response = initiate(app.test_client(), tokens["buyer"], ids["allocation"])
    assert response.status_code == 201
    payment = response.get_json()["data"]["payment"]
    assert payment["gateway_order_reference"] == "GATEWAY-ORDER-1"
    assert payment["checkout_url"].endswith("/pay/GATEWAY-ORDER-1")
    assert state["posts"] == 1
    assert state["gets"] == 1


def test_uncertain_gateway_timeout_is_reviewed_and_never_reposted(gateway_app, monkeypatch):
    app, tokens, ids = gateway_app
    make_profile(app, ids)
    state = install_gateway_mock(monkeypatch, fail_create=True, order_exists_after_failure=False)
    client = app.test_client()
    first = initiate(client, tokens["buyer"], ids["allocation"])
    assert first.status_code == 503
    assert first.get_json()["data"]["payment"]["status"] == "UNDER_REVIEW"
    second = initiate(client, tokens["buyer"], ids["allocation"])
    assert second.status_code == 503
    assert state["posts"] == 1
    assert state["gets"] == 2


def test_status_refresh_marks_paid_only_after_validated_gateway_status(gateway_app, monkeypatch):
    app, tokens, ids = gateway_app
    make_profile(app, ids)
    state = install_gateway_mock(monkeypatch, status="pending")
    client = app.test_client()
    created = initiate(client, tokens["buyer"], ids["allocation"])
    payment_id = created.get_json()["data"]["payment"]["id"]
    state["status"] = "paid"
    state["utr"] = "VERIFIED-UTR-001"
    refreshed = client.post(f"/api/payments/{payment_id}/refresh", headers=auth(tokens["buyer"]), json={})
    assert refreshed.status_code == 200
    payment = refreshed.get_json()["data"]["payment"]
    assert payment["status"] == "PAID"
    assert payment["provider_transaction_reference"] == "VERIFIED-UTR-001"
    assert payment["paid_at"] is not None
    with app.app_context():
        assert db.session.query(Invoice).filter_by(payment_id=payment_id).count() == 1


@pytest.mark.parametrize("override", [
    {"amount": "49.99"},
    {"currency": "USD"},
    {"environment": "live"},
    {"client_order_id": "different-order"},
    {"payment_provider": "paytm_pg"},
    {"sandbox_mode": "simulator"},
    {"order_id": ""},
])
def test_mismatched_gateway_status_response_never_marks_payment_paid(gateway_app, monkeypatch, override):
    app, tokens, ids = gateway_app
    make_profile(app, ids)
    state = install_gateway_mock(monkeypatch, status="pending")
    client = app.test_client()
    created = initiate(client, tokens["buyer"], ids["allocation"])
    payment_id = created.get_json()["data"]["payment"]["id"]
    state["status"] = "paid"
    state["utr"] = "VERIFIED-UTR-001"
    state["overrides"] = override
    refreshed = client.post(f"/api/payments/{payment_id}/refresh", headers=auth(tokens["buyer"]), json={})
    assert refreshed.status_code == 503
    with app.app_context():
        assert db.session.get(Payment, payment_id).status == "PENDING"


@pytest.mark.parametrize(("gateway_status", "expected"), [
    ("pending", "PENDING"), ("failed", "FAILED"), ("expired", "EXPIRED"),
])
def test_nonpaid_gateway_statuses_never_mark_payment_paid(gateway_app, monkeypatch, gateway_status, expected):
    app, tokens, ids = gateway_app
    make_profile(app, ids)
    install_gateway_mock(monkeypatch, status=gateway_status)
    client = app.test_client()
    created = initiate(client, tokens["buyer"], ids["allocation"])
    payment_id = created.get_json()["data"]["payment"]["id"]
    refreshed = client.post(f"/api/payments/{payment_id}/refresh", headers=auth(tokens["buyer"]), json={})
    assert refreshed.status_code == 200
    assert refreshed.get_json()["data"]["payment"]["status"] == expected


def test_webhook_signature_is_verified_and_success_requires_status_api(gateway_app, monkeypatch):
    app, tokens, ids = gateway_app
    make_profile(app, ids)
    state = install_gateway_mock(monkeypatch, status="pending")
    client = app.test_client()
    created = initiate(client, tokens["buyer"], ids["allocation"])
    payment_id = created.get_json()["data"]["payment"]["id"]
    state["status"] = "paid"
    state["utr"] = "WEBHOOK-VERIFIED-UTR"
    response = webhook_request(client, tokens["buyer"])
    assert response.status_code == 200
    assert response.get_json()["data"]["payment_status"] == "PAID"
    assert state["gets"] == 1
    with app.app_context():
        payment = db.session.get(Payment, payment_id)
        assert db.session.query(Invoice).filter_by(payment_id=payment_id).count() == 1
        stored_event = db.session.query(GatewayWebhookEvent).filter_by(event_id="event-001").one()
        assert payment.status == "PAID"
        assert stored_event.outcome == "status_verified"
        assert "must-not-be-stored@example.test" not in json.dumps(stored_event.payload)
    duplicate = webhook_request(client, tokens["buyer"])
    assert duplicate.status_code == 200
    assert duplicate.get_json()["data"]["duplicate"] is True
    assert state["gets"] == 1


def test_webhook_rejects_invalid_signature_and_stale_timestamp(gateway_app, monkeypatch):
    app, tokens, ids = gateway_app
    make_profile(app, ids)
    install_gateway_mock(monkeypatch)
    client = app.test_client()
    initiate(client, tokens["buyer"], ids["allocation"])
    bad_signature = webhook_request(client, tokens["buyer"], signature_override="0" * 64)
    assert bad_signature.status_code == 401
    stale = webhook_request(client, tokens["buyer"], event_id="event-stale",
                            timestamp=int(time.time()) - 3600)
    assert stale.status_code == 401
    with app.app_context():
        assert db.session.query(GatewayWebhookEvent).count() == 0


def test_out_of_order_webhook_is_audited_but_does_not_change_payment(gateway_app, monkeypatch):
    app, tokens, ids = gateway_app
    make_profile(app, ids)
    state = install_gateway_mock(monkeypatch)
    client = app.test_client()
    created = initiate(client, tokens["buyer"], ids["allocation"])
    payment_id = created.get_json()["data"]["payment"]["id"]
    with app.app_context():
        payment = db.session.get(Payment, payment_id)
        payment.last_gateway_event_sequence = 8
        db.session.commit()
    response = webhook_request(client, tokens["buyer"], event_id="older-event",
                               event_type="order.pending", sequence=7)
    assert response.status_code == 200
    assert response.get_json()["data"]["ignored"] is True
    assert state["gets"] == 0
    with app.app_context():
        payment = db.session.get(Payment, payment_id)
        event_row = db.session.query(GatewayWebhookEvent).filter_by(event_id="older-event").one()
        assert payment.status == "PENDING"
        assert event_row.outcome == "ignored_out_of_order"


def test_buyer_and_farmer_payment_reads_are_party_scoped(gateway_app, monkeypatch):
    app, tokens, ids = gateway_app
    make_profile(app, ids)
    install_gateway_mock(monkeypatch)
    client = app.test_client()
    created = initiate(client, tokens["buyer"], ids["allocation"])
    payment_id = created.get_json()["data"]["payment"]["id"]
    assert client.get(f"/api/payments/{payment_id}", headers=auth(tokens["other_buyer"])).status_code == 403
    assert client.get(f"/api/payments/{payment_id}", headers=auth(tokens["other_farmer"])).status_code == 403
    assert client.get(f"/api/payments/{payment_id}", headers=auth(tokens["farmer"])).status_code == 200


def test_duplicate_webhook_event_ids_are_prevented_by_database_constraint(gateway_app):
    app, _tokens, ids = gateway_app
    make_profile(app, ids)
    with app.app_context():
        payment = Payment(
            allocation_id=ids["allocation"], buyer_id=ids["buyer"], farmer_id=ids["farmer"],
            expected_amount=Decimal("50.00"), gateway_merchant_reference="farmer-gateway-verified",
            client_order_id=f"agri-allocation-{ids['allocation']}", gateway_environment="SANDBOX",
        )
        db.session.add(payment)
        db.session.flush()
        for sequence in (1, 2):
            db.session.add(GatewayWebhookEvent(
                payment_id=payment.id, event_id="same-event", sequence=sequence,
                event_type="order.pending", gateway_order_reference="GATEWAY-ORDER-1",
                payload={}, outcome="received",
            ))
            if sequence == 1:
                db.session.flush()
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()
