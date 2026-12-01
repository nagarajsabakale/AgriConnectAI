"""Isolated API tests for crop listings using an in-memory repository fake."""

import io
import base64
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from flask_jwt_extended import create_access_token

from app import create_app
from app.api import auth as auth_routes
from app.api import listings as listing_routes
from app.extensions import db
from app.models import CropListing
from app.services import listings as listing_service


class MemorySession:
    def __init__(self, listings):
        self.listings = listings
        self.pending = []

    def add(self, listing):
        listing.id = max(self.listings, default=0) + len(self.pending) + 1
        now = datetime.now(timezone.utc)
        listing.created_at = now
        listing.updated_at = now
        self.pending.append(listing)

    def flush(self):
        # IDs are assigned by add() in this fake, mirroring a database flush.
        return None

    def commit(self):
        for listing in self.pending:
            self.listings[listing.id] = listing
        self.pending.clear()

    def rollback(self):
        self.pending.clear()

    def get(self, model, listing_id):
        assert model is CropListing
        return self.listings.get(listing_id)

    def remove(self):
        return None


def payload(**overrides):
    values = {
        "crop_name": "Tomato",
        "variety": "Roma",
        "description": "Freshly harvested tomatoes",
        "total_quantity": "125.500",
        "quantity_unit": "kg",
        "quality_grade": "A",
        "harvest_date": "2026-11-25",
        "expected_price": "24.50",
        "minimum_price": "20.00",
        "location": "Mysuru, Karnataka",
        "expiry_time": (datetime.now(timezone.utc) + timedelta(days=3)).isoformat(),
    }
    values.update(overrides)
    return values


@pytest.fixture
def listing_client(monkeypatch, tmp_path):
    records = {}
    farmer = SimpleNamespace(id=101, role="FARMER", is_active=True)
    other_farmer = SimpleNamespace(id=102, role="FARMER", is_active=True)
    buyer = SimpleNamespace(id=103, role="BUYER", is_active=True)
    admin = SimpleNamespace(id=104, role="ADMIN", is_active=True)
    users = {user.id: user for user in (farmer, other_farmer, buyer, admin)}
    session = MemorySession(records)
    monkeypatch.setattr(db, "session", session)
    monkeypatch.setattr(listing_routes, "award_once", lambda **_kwargs: True)
    monkeypatch.setattr(auth_routes, "find_user_by_id", lambda user_id: users.get(user_id))
    monkeypatch.setattr(listing_routes, "get_listing_by_id", lambda listing_id: records.get(listing_id))
    monkeypatch.setattr(
        listing_routes,
        "get_farmer_listings",
        lambda farmer_id: sorted(
            (item for item in records.values() if item.farmer_id == farmer_id),
            key=lambda item: (item.created_at, item.id),
            reverse=True,
        ),
    )

    app = create_app(
        "testing",
        {
            "SQLALCHEMY_DATABASE_URI": "postgresql+psycopg://test.invalid/test_db",
            "SECRET_KEY": "listing-tests-only-secret-long-enough",
            "JWT_SECRET_KEY": "listing-tests-only-jwt-long-enough-32-bytes",
            "UPLOAD_FOLDER": str(tmp_path),
        },
    )
    client = app.test_client()
    tokens = {}
    with app.app_context():
        for user in users.values():
            tokens[user.role + str(user.id)] = create_access_token(
                identity=str(user.id), additional_claims={"role": user.role}
            )
    return client, records, tokens, users


def request_headers(tokens, identity="FARMER101"):
    return {"Authorization": f"Bearer {tokens[identity]}"}


def create(client, tokens, body=None, identity="FARMER101", **kwargs):
    return client.post(
        "/api/listings",
        json=body if body is not None else payload(**kwargs),
        headers=request_headers(tokens, identity),
    )


def test_farmer_can_create_listing_and_inventory_is_initialized(listing_client):
    client, records, tokens, _users = listing_client
    response = create(client, tokens)
    assert response.status_code == 201
    listing = response.get_json()["data"]["listing"]
    assert listing["farmer_id"] == 101
    assert listing["accepted_quantity"] == "0.000"
    assert listing["remaining_quantity"] == listing["total_quantity"] == "125.500"
    assert listing["status"] == "OPEN"
    assert listing["harvest_date"] == "2026-11-25"
    assert len(records) == 1


@pytest.mark.parametrize("identity", ["BUYER103", "ADMIN104"])
def test_non_farmer_cannot_create_listing(listing_client, identity):
    client, records, tokens, _users = listing_client
    assert create(client, tokens, identity=identity).status_code == 403
    assert records == {}


def test_listing_creation_requires_authentication(listing_client):
    client, _records, _tokens, _users = listing_client
    assert client.post("/api/listings", json=payload()).status_code == 401


def test_missing_required_field_is_rejected(listing_client):
    client, _records, tokens, _users = listing_client
    body = payload()
    body.pop("crop_name")
    assert create(client, tokens, body).status_code == 400


@pytest.mark.parametrize("quantity", ["0", "-3", "not-a-number"])
def test_invalid_quantity_is_rejected(listing_client, quantity):
    client, _records, tokens, _users = listing_client
    assert create(client, tokens, total_quantity=quantity).status_code == 400


@pytest.mark.parametrize("price", ["0", "-1", "abc"])
def test_invalid_price_is_rejected(listing_client, price):
    client, _records, tokens, _users = listing_client
    assert create(client, tokens, expected_price=price).status_code == 400


def test_minimum_price_cannot_exceed_expected_price(listing_client):
    client, _records, tokens, _users = listing_client
    assert create(client, tokens, minimum_price="25.00").status_code == 400


def test_unsupported_quantity_unit_is_rejected(listing_client):
    client, _records, tokens, _users = listing_client
    assert create(client, tokens, quantity_unit="sack").status_code == 400


@pytest.mark.parametrize(
    "expiry",
    [
        "2020-01-01T00:00:00+00:00",
        "2035-01-01T00:00:00",
        "not-a-datetime",
    ],
)
def test_invalid_or_expired_listing_expiry_is_rejected(listing_client, expiry):
    client, _records, tokens, _users = listing_client
    assert create(client, tokens, expiry_time=expiry).status_code == 400


def test_farmer_listings_only_include_owned_rows(listing_client):
    client, _records, tokens, _users = listing_client
    create(client, tokens)
    create(client, tokens, identity="FARMER102", crop_name="Potato")
    response = client.get("/api/listings/my", headers=request_headers(tokens))
    listings = response.get_json()["data"]["listings"]
    assert response.status_code == 200
    assert len(listings) == 1
    assert listings[0]["crop_name"] == "Tomato"


def test_farmer_cannot_update_another_farmers_listing(listing_client):
    client, _records, tokens, _users = listing_client
    created = create(client, tokens, identity="FARMER102")
    listing_id = created.get_json()["data"]["listing"]["id"]
    response = client.put(
        f"/api/listings/{listing_id}",
        json={"crop_name": "Changed"},
        headers=request_headers(tokens, "FARMER101"),
    )
    assert response.status_code == 404


def test_farmer_cannot_cancel_another_farmers_listing(listing_client):
    client, _records, tokens, _users = listing_client
    created = create(client, tokens, identity="FARMER102")
    listing_id = created.get_json()["data"]["listing"]["id"]
    response = client.patch(
        f"/api/listings/{listing_id}/cancel",
        headers=request_headers(tokens, "FARMER101"),
    )
    assert response.status_code == 404


def test_farmer_can_update_an_open_unallocated_listing(listing_client):
    client, _records, tokens, _users = listing_client
    listing_id = create(client, tokens).get_json()["data"]["listing"]["id"]
    response = client.put(
        f"/api/listings/{listing_id}",
        json={"expected_price": "26.75"},
        headers=request_headers(tokens),
    )
    assert response.status_code == 200
    assert response.get_json()["data"]["listing"]["expected_price"] == "26.75"


def test_client_cannot_change_server_managed_listing_fields(listing_client):
    client, _records, tokens, _users = listing_client
    listing_id = create(client, tokens).get_json()["data"]["listing"]["id"]
    response = client.put(
        f"/api/listings/{listing_id}",
        json={"farmer_id": 102, "crop_name": "Changed"},
        headers=request_headers(tokens),
    )
    assert response.status_code == 400


def test_farmer_can_cancel_and_cancelled_listing_cannot_be_edited(listing_client):
    client, _records, tokens, _users = listing_client
    listing_id = create(client, tokens).get_json()["data"]["listing"]["id"]
    cancelled = client.patch(
        f"/api/listings/{listing_id}/cancel", headers=request_headers(tokens)
    )
    assert cancelled.status_code == 200
    assert cancelled.get_json()["data"]["listing"]["status"] == "CANCELLED"
    edited = client.put(
        f"/api/listings/{listing_id}",
        json={"crop_name": "Changed"},
        headers=request_headers(tokens),
    )
    assert edited.status_code == 409


def test_listing_with_accepted_quantity_cannot_be_cancelled_or_updated(listing_client):
    client, records, tokens, _users = listing_client
    listing_id = create(client, tokens).get_json()["data"]["listing"]["id"]
    records[listing_id].accepted_quantity = 1
    records[listing_id].remaining_quantity -= 1
    update = client.put(
        f"/api/listings/{listing_id}", json={"crop_name": "Changed"}, headers=request_headers(tokens)
    )
    cancel = client.patch(f"/api/listings/{listing_id}/cancel", headers=request_headers(tokens))
    assert update.status_code == 409
    assert cancel.status_code == 409


def test_expired_listing_transitions_to_expired_and_cannot_be_edited(listing_client):
    client, records, tokens, _users = listing_client
    response = create(client, tokens)
    listing_id = response.get_json()["data"]["listing"]["id"]
    records[listing_id].expiry_time = datetime.now(timezone.utc) - timedelta(seconds=1)
    edited = client.put(
        f"/api/listings/{listing_id}", json={"crop_name": "Changed"}, headers=request_headers(tokens)
    )
    assert edited.status_code == 409
    assert records[listing_id].status == "EXPIRED"


def test_retrieving_expired_listing_marks_it_expired(listing_client):
    client, records, tokens, _users = listing_client
    listing_id = create(client, tokens).get_json()["data"]["listing"]["id"]
    records[listing_id].expiry_time = datetime.now(timezone.utc) - timedelta(seconds=1)
    response = client.get(
        f"/api/listings/{listing_id}", headers=request_headers(tokens)
    )
    assert response.status_code == 200
    assert response.get_json()["data"]["listing"]["status"] == "EXPIRED"
    assert records[listing_id].status == "EXPIRED"


def test_expired_partially_sold_listing_transitions_to_expired(listing_client):
    client, records, tokens, _users = listing_client
    listing_id = create(client, tokens).get_json()["data"]["listing"]["id"]
    listing = records[listing_id]
    listing.accepted_quantity = 1
    listing.remaining_quantity = listing.total_quantity - 1
    listing.status = "PARTIALLY_SOLD"
    listing.expiry_time = datetime.now(timezone.utc) - timedelta(seconds=1)

    response = client.get("/api/listings/my", headers=request_headers(tokens))

    assert response.status_code == 200
    assert response.get_json()["data"]["listings"][0]["status"] == "EXPIRED"
    assert listing.status == "EXPIRED"


def test_invalid_image_extension_and_content_are_rejected(listing_client):
    client, records, tokens, _users = listing_client
    bad_extension = client.post(
        "/api/listings",
        data={**payload(), "image": (io.BytesIO(b"fake image"), "crop.gif")},
        headers=request_headers(tokens),
    )
    bad_content = client.post(
        "/api/listings",
        data={**payload(), "image": (io.BytesIO(b"not a jpeg"), "crop.jpg")},
        headers=request_headers(tokens),
    )
    assert bad_extension.status_code == 400
    assert bad_content.status_code == 400
    assert records == {}


def test_valid_png_upload_is_saved_and_retrievable(listing_client):
    client, _records, tokens, _users = listing_client
    png_header = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9WlZQmcAAAAASUVORK5CYII="
    )
    response = client.post(
        "/api/listings",
        data={**payload(), "image": (io.BytesIO(png_header), "fresh-tomato.png")},
        headers=request_headers(tokens),
    )
    assert response.status_code == 201
    listing = response.get_json()["data"]["listing"]
    assert listing["image_filename"] != "fresh-tomato.png"
    image_response = client.get(listing["image_url"])
    assert image_response.status_code == 200
    assert image_response.data == png_header


def _listing_png():
    return base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9WlZQmcAAAAASUVORK5CYII="
    )


def test_farmer_can_replace_listing_image_and_old_file_is_removed(listing_client):
    client, records, tokens, _users = listing_client
    initial = client.post("/api/listings", data={
        **payload(), "image": (io.BytesIO(_listing_png()), "initial.png")
    }, headers=request_headers(tokens))
    listing = initial.get_json()["data"]["listing"]
    old_url = listing["image_url"]
    replacement_data = _listing_png() + b"replacement"
    updated = client.put(f"/api/listings/{listing['id']}", data={
        "image": (io.BytesIO(replacement_data), "replacement.png")
    }, headers=request_headers(tokens))
    assert updated.status_code == 200
    new_listing = updated.get_json()["data"]["listing"]
    assert new_listing["image_filename"] != listing["image_filename"]
    assert client.get(new_listing["image_url"]).data == replacement_data
    assert client.get(old_url).status_code == 404
    assert records[listing["id"]].image_filename == new_listing["image_filename"]


def test_farmer_can_remove_listing_image(listing_client):
    client, _records, tokens, _users = listing_client
    initial = client.post("/api/listings", data={
        **payload(), "image": (io.BytesIO(_listing_png()), "initial.png")
    }, headers=request_headers(tokens))
    listing = initial.get_json()["data"]["listing"]
    response = client.put(f"/api/listings/{listing['id']}", data={"remove_image": "true"},
                          headers=request_headers(tokens))
    assert response.status_code == 200
    assert response.get_json()["data"]["listing"]["image_filename"] is None
    assert response.get_json()["data"]["listing"]["image_url"] is None
    assert client.get(listing["image_url"]).status_code == 404


def test_other_farmer_cannot_replace_listing_image(listing_client):
    client, records, tokens, _users = listing_client
    initial = client.post("/api/listings", data={
        **payload(), "image": (io.BytesIO(_listing_png()), "initial.png")
    }, headers=request_headers(tokens, "FARMER102"))
    listing = initial.get_json()["data"]["listing"]
    old_filename = records[listing["id"]].image_filename
    response = client.put(f"/api/listings/{listing['id']}", data={
        "image": (io.BytesIO(_listing_png()), "replacement.png")
    }, headers=request_headers(tokens, "FARMER101"))
    assert response.status_code == 404
    assert records[listing["id"]].image_filename == old_filename
