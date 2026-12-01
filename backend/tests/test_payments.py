"""Payment foundation and merchant review tests on an isolated SQLite database."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from flask_jwt_extended import create_access_token
from cryptography.fernet import Fernet
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError

from app import create_app
from app.extensions import db
from app.models import Bid, CropListing, FarmerPaymentMerchant, Payment, TradeAllocation, User
from app.services.gateway_client import GatewayClient
from app.services.payments import PaymentStateError, VerifiedPaymentEvidence, transition_payment


@pytest.fixture
def payment_app():
    app = create_app("testing", {
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "SECRET_KEY": "payment-tests-secret-at-least-thirty-two-bytes",
        "JWT_SECRET_KEY": "payment-tests-jwt-secret-at-least-thirty-two-bytes",
        "GATEWAY_CREDENTIAL_ENCRYPTION_KEY": Fernet.generate_key().decode("ascii"),
        "GATEWAY_BASE_URL": "http://127.0.0.1:8000",
    })
    with app.app_context():
        @event.listens_for(db.engine, "connect")
        def enable_sqlite_foreign_keys(connection, _record):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        db.create_all()
        farmer = User(full_name="Farmer One", email="farmer1@example.test", phone="9110000001",
                      password_hash=User.hash_password("TestPassword123"), role="FARMER")
        buyer = User(full_name="Buyer One", email="buyer1@example.test", phone="9110000002",
                     password_hash=User.hash_password("TestPassword123"), role="BUYER")
        other_buyer = User(full_name="Buyer Two", email="buyer2@example.test", phone="9110000003",
                           password_hash=User.hash_password("TestPassword123"), role="BUYER")
        admin = User(full_name="Admin One", email="admin@example.test", phone="9110000004",
                     password_hash=User.hash_password("TestPassword123"), role="ADMIN")
        db.session.add_all([farmer, buyer, other_buyer, admin])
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
        ids = {"farmer": farmer.id, "buyer": buyer.id, "other_buyer": other_buyer.id,
               "admin": admin.id, "allocation": allocation.id}
        tokens = {
            key: create_access_token(identity=str(user.id), additional_claims={"role": user.role})
            for key, user in (("farmer", farmer), ("buyer", buyer),
                              ("other_buyer", other_buyer), ("admin", admin))
        }
    yield app, tokens, ids
    with app.app_context():
        db.drop_all()


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def active_profile(app, ids):
    from app.services.gateway_crypto import credential_fingerprint, encrypt_credential

    with app.app_context():
        profile = FarmerPaymentMerchant(
            farmer_id=ids["farmer"], gateway_merchant_reference="farmer-gateway-001",
            status="ACTIVE", environment="SANDBOX",
            ownership_verified_at=datetime.now(timezone.utc),
            gateway_api_key_encrypted=encrypt_credential("test_key_farmer_001"),
            gateway_api_secret_encrypted=encrypt_credential("farmer-api-secret-001"),
            gateway_webhook_secret_encrypted=encrypt_credential("farmer-webhook-secret-001"),
            gateway_key_fingerprint=credential_fingerprint("test_key_farmer_001"),
        )
        db.session.add(profile)
        db.session.commit()
        return profile.id


def test_buyer_payment_uses_allocation_values_and_stable_retry_id(payment_app, monkeypatch):
    app, tokens, ids = payment_app
    active_profile(app, ids)
    posts = []

    def fake_request(self, method, path, body=None):
        if (method, path) == ("GET", "accounts"):
            return {"success": True, "environment": "sandbox", "data": [{
                "id": 9, "provider": "phonepe_pg", "is_active": True, "is_default": True,
            }]}
        if (method, path) == ("POST", "orders"):
            posts.append(body)
            return {"success": True, "data": {
                "order_id": "GW-ORDER-1", "client_order_id": body["client_order_id"],
                "amount": body["amount"], "currency": "INR", "status": "pending",
                "environment": "sandbox", "sandbox_mode": "provider",
                "payment_provider": "phonepe_pg", "payment_url": "http://127.0.0.1:8000/pay/GW-ORDER-1",
            }}
        raise AssertionError("Unexpected gateway request in test.")

    monkeypatch.setattr(GatewayClient, "_request", fake_request)
    client = app.test_client()
    response = client.post(f"/api/payments/allocations/{ids['allocation']}", headers=auth(tokens["buyer"]))
    assert response.status_code == 201
    payload = response.get_json()["data"]["payment"]
    assert payload["expected_amount"] == "50.00"
    assert payload["buyer_id"] == ids["buyer"]
    assert payload["farmer_id"] == ids["farmer"]
    assert "gateway_merchant_reference" not in payload
    assert payload["gateway_environment"] == "SANDBOX"
    assert payload["client_order_id"] == f"agri-allocation-{ids['allocation']}"
    assert payload["status"] == "PENDING"
    assert payload["gateway_order_reference"] == "GW-ORDER-1"
    assert payload["gateway_payment_provider"] == "phonepe_pg"
    assert payload["gateway_sandbox_mode"] == "provider"
    assert payload["checkout_url"] == "http://127.0.0.1:8000/pay/GW-ORDER-1"
    assert posts == [{
        "amount": "50.00",
        "client_order_id": f"agri-allocation-{ids['allocation']}",
        "payment_account_id": 9,
        "note": f"AgriConnect allocation {ids['allocation']}",
    }]
    with app.app_context():
        profile = db.session.query(FarmerPaymentMerchant).filter_by(farmer_id=ids["farmer"]).one()
        profile.status = "SUSPENDED"
        db.session.commit()
    retry = client.post(f"/api/payments/allocations/{ids['allocation']}", headers=auth(tokens["buyer"]))
    assert retry.status_code == 200
    assert retry.get_json()["data"]["payment"]["id"] == payload["id"]
    with app.app_context():
        assert db.session.query(Payment).count() == 1
    assert len(posts) == 1


def test_payment_creation_rejects_client_supplied_amount_and_parties(payment_app):
    app, tokens, ids = payment_app
    active_profile(app, ids)
    response = app.test_client().post(
        f"/api/payments/allocations/{ids['allocation']}", headers=auth(tokens["buyer"]),
        json={"amount": "0.01", "buyer_id": ids["other_buyer"], "farmer_id": ids["other_buyer"]},
    )
    assert response.status_code == 400
    with app.app_context():
        assert db.session.query(Payment).count() == 0


@pytest.mark.parametrize("role", ["other_buyer", "farmer"])
def test_only_allocation_buyer_can_initiate_payment(payment_app, role):
    app, tokens, ids = payment_app
    active_profile(app, ids)
    response = app.test_client().post(
        f"/api/payments/allocations/{ids['allocation']}", headers=auth(tokens[role])
    )
    assert response.status_code == 403
    with app.app_context():
        assert db.session.query(Payment).count() == 0


def test_payment_requires_active_farmer_merchant_profile(payment_app):
    app, tokens, ids = payment_app
    response = app.test_client().post(
        f"/api/payments/allocations/{ids['allocation']}", headers=auth(tokens["buyer"])
    )
    assert response.status_code == 409


def test_farmer_profile_requires_admin_review_and_never_accepts_credentials(payment_app):
    app, tokens, ids = payment_app
    client = app.test_client()
    submitted = client.post("/api/payments/merchant-profile", headers=auth(tokens["farmer"]),
                            json={"gateway_merchant_reference": "farmer-gateway-001"})
    assert submitted.status_code == 201
    data = submitted.get_json()["data"]["merchant_profile"]
    assert data["status"] == "PENDING_VERIFICATION"
    assert data["environment"] == "SANDBOX"
    assert "api_secret" not in str(submitted.get_json()).lower()
    assert client.post("/api/payments/merchant-profile", headers=auth(tokens["farmer"]),
                       json={"gateway_merchant_reference": "other", "api_secret": "should-not-appear"}).status_code == 400
    profile_id = data["id"]
    assert client.patch(f"/api/payments/admin/merchant-profiles/{profile_id}",
                        headers=auth(tokens["farmer"]), json={"status": "ACTIVE", "environment": "LIVE"}).status_code == 403
    approved = client.patch(f"/api/payments/admin/merchant-profiles/{profile_id}",
                            headers=auth(tokens["admin"]), json={
                                "status": "ACTIVE", "environment": "SANDBOX",
                                "ownership_verified": True,
                                "gateway_api_key": "test_key_farmer_001",
                                "gateway_api_secret": "private-api-secret",
                                "gateway_webhook_secret": "private-webhook-secret",
                            })
    assert approved.status_code == 200
    assert approved.get_json()["data"]["merchant_profile"]["reviewed_by"] == ids["admin"]
    assert approved.get_json()["data"]["merchant_profile"]["credentials_configured"] is True
    assert "private-api-secret" not in str(approved.get_json())
    assert "private-webhook-secret" not in str(approved.get_json())


def test_payment_cannot_be_linked_to_allocation_with_different_buyer_or_farmer(payment_app):
    app, _tokens, ids = payment_app
    active_profile(app, ids)
    with app.app_context():
        payment = Payment(
            allocation_id=ids["allocation"], buyer_id=ids["other_buyer"], farmer_id=ids["farmer"],
            expected_amount=Decimal("50.00"), gateway_merchant_reference="farmer-gateway-001",
            client_order_id=f"agri-allocation-{ids['allocation']}", gateway_environment="SANDBOX",
        )
        db.session.add(payment)
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()
        assert db.session.query(Payment).count() == 0


def test_payment_status_transition_requires_verified_server_result(payment_app):
    app, _tokens, ids = payment_app
    active_profile(app, ids)
    with app.app_context():
        payment = Payment(
            allocation_id=ids["allocation"], buyer_id=ids["buyer"], farmer_id=ids["farmer"],
            expected_amount=Decimal("50.00"), gateway_merchant_reference="farmer-gateway-001",
            client_order_id=f"agri-allocation-{ids['allocation']}", gateway_environment="SANDBOX",
        )
        db.session.add(payment)
        db.session.commit()
        with pytest.raises(PaymentStateError):
            transition_payment(payment, "PAID")
        with pytest.raises(PaymentStateError):
            transition_payment(payment, "REFUNDED")
        transition_payment(payment, "PENDING", gateway_status="PENDING")
        assert payment.status == "PENDING"
        payment.gateway_order_reference = "gateway-order-123"
        evidence = VerifiedPaymentEvidence(
            payment_id=payment.id,
            gateway_merchant_reference=payment.gateway_merchant_reference,
            gateway_order_reference=payment.gateway_order_reference,
            client_order_id=payment.client_order_id,
            amount=Decimal("50.00"),
            currency="INR",
            environment="SANDBOX",
            provider="phonepe_pg",
            gateway_status="COMPLETED",
            transaction_reference="provider-reference-123",
        )
        transition_payment(payment, "PAID", evidence=evidence)
        assert payment.paid_at is not None
        assert payment.provider_transaction_reference == "provider-reference-123"
        with pytest.raises(PaymentStateError):
            transition_payment(payment, "PAID", evidence=evidence)


def test_payment_status_is_not_client_mutable_and_reads_are_party_scoped(payment_app):
    app, tokens, ids = payment_app
    active_profile(app, ids)
    client = app.test_client()
    created = client.post(f"/api/payments/allocations/{ids['allocation']}", headers=auth(tokens["buyer"]))
    payment_id = created.get_json()["data"]["payment"]["id"]
    assert client.patch(f"/api/payments/{payment_id}", headers=auth(tokens["buyer"]), json={"status": "PAID"}).status_code == 405
    assert client.get(f"/api/payments/{payment_id}", headers=auth(tokens["other_buyer"])).status_code == 403
    response = client.get(f"/api/payments/{payment_id}", headers=auth(tokens["farmer"]))
    assert response.status_code == 200
    assert "api_secret" not in str(response.get_json()).lower()
