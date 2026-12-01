"""Reward ledger and workflow integration tests using an isolated SQLite database."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from flask_jwt_extended import create_access_token
from sqlalchemy import func, select

from app import create_app
from app.extensions import db
from app.models import (
    Bid, CropListing, Payment, RewardTransaction, TradeAllocation,
    TradeAllocationEvent, User,
)
from app.services.rewards import RewardError, award_once, balance_for, redeem


@pytest.fixture
def reward_app(monkeypatch):
    app = create_app("testing", {
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "SECRET_KEY": "reward-tests-secret-at-least-thirty-two-bytes",
        "JWT_SECRET_KEY": "reward-tests-jwt-secret-at-least-thirty-two-bytes",
    })
    with app.app_context():
        db.create_all()
        farmer = User(full_name="Test Farmer", email="farmer@example.test", phone="9100000001",
                      password_hash=User.hash_password("TestPassword123"), role="FARMER")
        buyer = User(full_name="Test Buyer", email="buyer@example.test", phone="9100000002",
                     password_hash=User.hash_password("TestPassword123"), role="BUYER")
        other = User(full_name="Other Farmer", email="other@example.test", phone="9100000003",
                     password_hash=User.hash_password("TestPassword123"), role="FARMER")
        db.session.add_all([farmer, buyer, other])
        db.session.commit()
        tokens = {}
        for user in (farmer, buyer, other):
            tokens[user.id] = create_access_token(identity=str(user.id), additional_claims={"role": user.role})
        ids = {"farmer": farmer.id, "buyer": buyer.id, "other": other.id}
    # SQLite drops timezone metadata for DateTime columns; production PostgreSQL preserves it.
    from app.api import bids as bid_routes
    original_locked_listing = bid_routes._locked_listing

    def locked_listing_with_utc(listing_id):
        listing = original_locked_listing(listing_id)
        if listing is not None and listing.expiry_time.tzinfo is None:
            listing.expiry_time = listing.expiry_time.replace(tzinfo=timezone.utc)
        return listing

    monkeypatch.setattr(bid_routes, "_locked_listing", locked_listing_with_utc)
    yield app, tokens, ids
    with app.app_context():
        db.drop_all()


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def listing_body(**updates):
    body = {
        "crop_name": "Tomato", "total_quantity": "20", "quantity_unit": "kg",
        "expected_price": "25", "minimum_price": "20", "location": "Mysuru",
        "expiry_time": (datetime.now(timezone.utc) + timedelta(days=2)).isoformat(),
    }
    body.update(updates)
    return body


def balance(client, token):
    response = client.get("/api/rewards/summary", headers=auth(token))
    assert response.status_code == 200
    return response.get_json()["data"]


def test_first_listing_bid_and_accepted_allocation_award_once(reward_app):
    app, tokens, ids = reward_app
    client = app.test_client()
    farmer_token, buyer_token = tokens[ids["farmer"]], tokens[ids["buyer"]]
    first_listing = client.post("/api/listings", headers=auth(farmer_token), json=listing_body())
    assert first_listing.status_code == 201
    listing_id = first_listing.get_json()["data"]["listing"]["id"]
    assert balance(client, farmer_token)["balance"] == 10

    second_listing = client.post("/api/listings", headers=auth(farmer_token), json=listing_body(crop_name="Onion"))
    assert second_listing.status_code == 201
    assert balance(client, farmer_token)["balance"] == 10

    bid = client.post("/api/bids", headers=auth(buyer_token), json={
        "listing_id": listing_id, "bid_price": "25", "requested_quantity": "8",
    })
    assert bid.status_code == 201
    bid_id = bid.get_json()["data"]["bid"]["id"]
    assert balance(client, buyer_token)["balance"] == 5
    revision = client.put(f"/api/bids/{bid_id}", headers=auth(buyer_token), json={
        "bid_price": "26", "requested_quantity": "7",
    })
    assert revision.status_code == 200
    assert balance(client, buyer_token)["balance"] == 5

    confirmation = {"confirmed": True, "confirmed_bid_price": "26.00", "confirmed_quantity": "7.000"}
    accepted = client.patch(f"/api/bids/{bid_id}/accept", headers=auth(farmer_token), json=confirmation)
    assert accepted.status_code == 200
    assert balance(client, farmer_token)["balance"] == 35
    assert client.patch(f"/api/bids/{bid_id}/accept", headers=auth(farmer_token), json=confirmation).status_code == 409
    assert balance(client, farmer_token)["balance"] == 35
    assert balance(client, buyer_token)["balance"] == 5

    with app.app_context():
        farmer_rows = db.session.query(RewardTransaction).filter_by(user_id=ids["farmer"]).all()
        assert sorted(row.points for row in farmer_rows) == [10, 25]
        assert all("accepted" in row.reason.lower() or "listing" in row.reason.lower() for row in farmer_rows)


def _accepted_trade(app, client, tokens, ids):
    farmer_token, buyer_token = tokens[ids["farmer"]], tokens[ids["buyer"]]
    listing_response = client.post("/api/listings", headers=auth(farmer_token), json=listing_body())
    listing_id = listing_response.get_json()["data"]["listing"]["id"]
    bid_response = client.post("/api/bids", headers=auth(buyer_token), json={
        "listing_id": listing_id, "bid_price": "26.50", "requested_quantity": "8",
    })
    bid_id = bid_response.get_json()["data"]["bid"]["id"]
    accepted = client.patch(f"/api/bids/{bid_id}/accept", headers=auth(farmer_token), json={
        "confirmed": True, "confirmed_bid_price": "26.50", "confirmed_quantity": "8.000",
    })
    assert accepted.status_code == 200
    return listing_id, bid_id, accepted.get_json()["data"]["allocation"]["id"]


def test_acceptance_requires_explicit_confirmation_before_mutation(reward_app):
    app, tokens, ids = reward_app
    client = app.test_client()
    farmer_token, buyer_token = tokens[ids["farmer"]], tokens[ids["buyer"]]
    listing_id = client.post("/api/listings", headers=auth(farmer_token), json=listing_body()).get_json()["data"]["listing"]["id"]
    bid_id = client.post("/api/bids", headers=auth(buyer_token), json={
        "listing_id": listing_id, "bid_price": "25", "requested_quantity": "8",
    }).get_json()["data"]["bid"]["id"]
    response = client.patch(f"/api/bids/{bid_id}/accept", headers=auth(farmer_token))
    assert response.status_code == 400
    stale = client.patch(f"/api/bids/{bid_id}/accept", headers=auth(farmer_token), json={
        "confirmed": True, "confirmed_bid_price": "25.00", "confirmed_quantity": "7.000",
    })
    assert stale.status_code == 409
    with app.app_context():
        listing = db.session.get(CropListing, listing_id)
        bid = db.session.get(Bid, bid_id)
        assert listing.remaining_quantity == 20
        assert bid.status == "ACTIVE"
        assert db.session.query(TradeAllocation).filter_by(bid_id=bid_id).count() == 0


def test_farmer_can_cancel_unpaid_allocation_once_and_inventory_is_audited(reward_app):
    app, tokens, ids = reward_app
    client = app.test_client()
    listing_id, bid_id, allocation_id = _accepted_trade(app, client, tokens, ids)
    response = client.patch(f"/api/bids/allocations/{allocation_id}/cancel",
        headers=auth(tokens[ids["farmer"]]), json={"confirmed": True, "reason": "Buyer and farmer agreed to cancel."})
    assert response.status_code == 200
    assert response.get_json()["data"]["allocation"]["status"] == "CANCELLED"
    assert response.get_json()["data"]["allocation"]["remaining_quantity"] == "20.000"
    assert response.get_json()["data"]["allocation"]["listing_status"] == "OPEN"
    repeated = client.patch(f"/api/bids/allocations/{allocation_id}/cancel",
        headers=auth(tokens[ids["farmer"]]), json={"confirmed": True, "reason": "Repeated action."})
    assert repeated.status_code == 409
    buyer_view = client.get("/api/bids/buyer", headers=auth(tokens[ids["buyer"]])).get_json()["data"]["bids"][0]
    farmer_view = client.get("/api/bids/farmer", headers=auth(tokens[ids["farmer"]])).get_json()["data"]["bids"][0]
    assert buyer_view["status"] == farmer_view["status"] == "CANCELLED"
    assert buyer_view["allocation"]["status"] == farmer_view["allocation"]["status"] == "CANCELLED"
    assert buyer_view["allocation"]["payment_status"] is None
    with app.app_context():
        listing = db.session.get(CropListing, listing_id)
        bid = db.session.get(Bid, bid_id)
        allocation = db.session.get(TradeAllocation, allocation_id)
        events = db.session.query(TradeAllocationEvent).filter_by(allocation_id=allocation_id).all()
        assert listing.accepted_quantity == 0
        assert listing.remaining_quantity == 20
        assert bid.status == allocation.status == "CANCELLED"
        assert len(events) == 1
        assert events[0].actor_id == ids["farmer"]
        assert events[0].accepted_quantity == 8
        assert events[0].remaining_quantity_after == 20
        assert events[0].reason == "Buyer and farmer agreed to cancel."


@pytest.mark.parametrize("payment_status", [
    "CREATED", "PENDING", "PAID", "FAILED", "EXPIRED", "UNDER_REVIEW", "REFUND_PENDING", "REFUNDED",
])
def test_any_existing_payment_state_blocks_allocation_reversal(reward_app, payment_status):
    app, tokens, ids = reward_app
    client = app.test_client()
    listing_id, bid_id, allocation_id = _accepted_trade(app, client, tokens, ids)
    with app.app_context():
        payment = Payment(
            allocation_id=allocation_id,
            buyer_id=ids["buyer"],
            farmer_id=ids["farmer"],
            expected_amount=Decimal("212.00"),
            gateway_merchant_reference="test-merchant",
            client_order_id=f"test-order-{payment_status.lower()}",
            gateway_environment="SANDBOX",
            status=payment_status,
        )
        db.session.add(payment)
        db.session.commit()
        payment_id = payment.id
    response = client.patch(f"/api/bids/allocations/{allocation_id}/cancel",
        headers=auth(tokens[ids["farmer"]]), json={"confirmed": True, "reason": "Cannot cancel payment state."})
    assert response.status_code == 409
    assert "payment attempt exists" in response.get_json()["message"].lower()
    with app.app_context():
        listing = db.session.get(CropListing, listing_id)
        bid = db.session.get(Bid, bid_id)
        allocation = db.session.get(TradeAllocation, allocation_id)
        payment = db.session.get(Payment, payment_id)
        assert listing.remaining_quantity == 12
        assert listing.accepted_quantity == 8
        assert listing.status == "PARTIALLY_SOLD"
        assert bid.status == "ACCEPTED"
        assert allocation.status == "ACTIVE"
        assert payment.status == payment_status
        assert db.session.query(TradeAllocationEvent).filter_by(allocation_id=allocation_id).count() == 0


def test_only_owning_farmer_can_cancel_allocation(reward_app):
    app, tokens, ids = reward_app
    client = app.test_client()
    _listing_id, _bid_id, allocation_id = _accepted_trade(app, client, tokens, ids)
    buyer = client.patch(f"/api/bids/allocations/{allocation_id}/cancel",
        headers=auth(tokens[ids["buyer"]]), json={"confirmed": True, "reason": "Not allowed."})
    other_farmer = client.patch(f"/api/bids/allocations/{allocation_id}/cancel",
        headers=auth(tokens[ids["other"]]), json={"confirmed": True, "reason": "Not allowed."})
    assert buyer.status_code == 403
    assert other_farmer.status_code == 404


def test_invalid_business_operations_do_not_award_points(reward_app):
    app, tokens, ids = reward_app
    client = app.test_client()
    farmer_token, buyer_token = tokens[ids["farmer"]], tokens[ids["buyer"]]
    bad = client.post("/api/listings", headers=auth(farmer_token), json=listing_body(total_quantity="0"))
    assert bad.status_code == 400
    assert balance(client, farmer_token)["balance"] == 0

    valid = client.post("/api/listings", headers=auth(farmer_token), json=listing_body())
    listing_id = valid.get_json()["data"]["listing"]["id"]
    bad_bid = client.post("/api/bids", headers=auth(buyer_token), json={
        "listing_id": listing_id, "bid_price": "1", "requested_quantity": "3",
    })
    assert bad_bid.status_code == 400
    assert balance(client, buyer_token)["balance"] == 0
    with app.app_context():
        assert db.session.query(RewardTransaction).filter_by(user_id=ids["buyer"]).count() == 0


def test_reward_failure_rolls_back_the_qualifying_business_operation(reward_app, monkeypatch):
    app, tokens, ids = reward_app
    from app.api import listings as listing_routes

    def reject_reward(**_kwargs):
        raise RewardError("ledger unavailable")

    monkeypatch.setattr(listing_routes, "award_once", reject_reward)
    response = app.test_client().post("/api/listings", headers=auth(tokens[ids["farmer"]]), json=listing_body())
    assert response.status_code == 500
    with app.app_context():
        from app.models import CropListing
        assert db.session.query(CropListing).filter_by(farmer_id=ids["farmer"]).count() == 0
        assert db.session.query(RewardTransaction).filter_by(user_id=ids["farmer"]).count() == 0


def test_duplicate_idempotency_key_cannot_insert_a_second_credit(reward_app):
    app, _tokens, ids = reward_app
    with app.app_context():
        first = award_once(user_id=ids["farmer"], points=10, reason="First valid listing",
                           idempotency_key="farmer:first_listing:test", reference_type=None, reference_id=None)
        second = award_once(user_id=ids["farmer"], points=10, reason="First valid listing",
                            idempotency_key="farmer:first_listing:test", reference_type=None, reference_id=None)
        db.session.commit()
        assert first is True
        assert second is False
        assert db.session.query(RewardTransaction).filter_by(user_id=ids["farmer"]).count() == 1
        assert balance_for(ids["farmer"]) == 10


def test_ledger_is_private_authenticated_paginated_and_read_only(reward_app):
    app, tokens, ids = reward_app
    client = app.test_client()
    farmer_token = tokens[ids["farmer"]]
    assert client.get("/api/rewards/summary").status_code == 401
    assert client.get("/api/rewards/transactions", headers=auth(tokens[ids["other"]])).status_code == 200
    with app.app_context():
        for index in range(3):
            db.session.add(RewardTransaction(user_id=ids["farmer"], points=1, transaction_type="EARN",
                reason=f"Test credit {index}", idempotency_key=f"test:{index}"))
        db.session.commit()
    page = client.get("/api/rewards/transactions?page=1&per_page=2", headers=auth(farmer_token))
    assert page.status_code == 200
    assert page.get_json()["data"]["total"] == 3
    assert len(page.get_json()["data"]["items"]) == 2
    assert client.post("/api/rewards/transactions", headers=auth(farmer_token), json={"points": 500}).status_code == 405
    assert client.patch("/api/rewards/summary", headers=auth(farmer_token), json={"balance": 500}).status_code == 405
    policy = client.get("/api/rewards/policy", headers=auth(farmer_token)).get_json()["data"]["activities"]
    assert next(rule for rule in policy if rule["key"] == "farmer_profile")["enabled"] is False


def test_internal_redemption_rejects_negative_balance_and_is_idempotent(reward_app):
    app, _tokens, ids = reward_app
    with app.app_context():
        with pytest.raises(RewardError, match="Insufficient"):
            redeem(user_id=ids["farmer"], points=1, reason="Test redemption", idempotency_key="redeem:too-much")
        db.session.add(RewardTransaction(user_id=ids["farmer"], points=3, transaction_type="EARN",
            reason="Test credit", idempotency_key="credit:test"))
        db.session.commit()
        assert redeem(user_id=ids["farmer"], points=2, reason="Test redemption", idempotency_key="redeem:test") == 1
        db.session.commit()
        assert db.session.scalar(select(func.sum(RewardTransaction.points)).where(
            RewardTransaction.user_id == ids["farmer"])) == 1
        assert redeem(user_id=ids["farmer"], points=2, reason="Test redemption", idempotency_key="redeem:test") == 1
        db.session.commit()
        assert db.session.scalar(select(func.count()).select_from(RewardTransaction).where(
            RewardTransaction.idempotency_key == "redeem:test")) == 1
        with pytest.raises(RewardError, match="Insufficient"):
            redeem(user_id=ids["farmer"], points=2, reason="Overspend", idempotency_key="redeem:overspend")
