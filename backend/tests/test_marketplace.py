"""Marketplace API tests with SQLAlchemy statement inspection and fake rows."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from flask_jwt_extended import create_access_token
from sqlalchemy import Update
from sqlalchemy.dialects import postgresql

from app import create_app
from app.api import auth as auth_routes
from app.extensions import db


def listing(listing_id=1, *, status="OPEN", remaining="12.500", price="25.00", crop="Tomato", variety="Roma", location="Mysuru"):
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        id=listing_id,
        farmer_id=201,
        crop_name=crop,
        variety=variety,
        description="Fresh harvest",
        image_filename=None,
        remaining_quantity=Decimal(remaining),
        accepted_quantity=Decimal("0"),
        total_quantity=Decimal("12.500"),
        quantity_unit="kg",
        quality_grade="A",
        harvest_date=None,
        expected_price=Decimal(price),
        minimum_price=Decimal("20.00"),
        location=location,
        status=status,
        expiry_time=now + timedelta(days=1),
        created_at=now,
        updated_at=now,
    )


class FakeResult:
    rowcount = 0

    def __init__(self, row=None):
        self.row = row

    def first(self):
        return self.row


class FakeRows:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows


class MarketplaceSession:
    def __init__(self, rows, farmer_name="Test Farmer"):
        self.rows = rows
        self.farmer_name = farmer_name
        self.count_statement = None
        self.list_statement = None
        self.detail_statement = None

    def execute(self, statement):
        if isinstance(statement, Update):
            return FakeResult()
        self.detail_statement = statement
        return FakeResult((self.rows[0], self.farmer_name) if self.rows else None)

    def scalar(self, statement):
        self.count_statement = statement
        return len(self.rows)

    def scalars(self, statement):
        self.list_statement = statement
        return FakeRows(self.rows)

    def rollback(self):
        return None

    def remove(self):
        return None


@pytest.fixture
def marketplace(monkeypatch):
    rows = [listing()]
    farmer = SimpleNamespace(id=201, role="FARMER", is_active=True)
    buyer = SimpleNamespace(id=202, role="BUYER", is_active=True)
    admin = SimpleNamespace(id=203, role="ADMIN", is_active=True)
    users = {user.id: user for user in (farmer, buyer, admin)}
    session = MarketplaceSession(rows)
    monkeypatch.setattr(db, "session", session)
    monkeypatch.setattr(auth_routes, "find_user_by_id", lambda user_id: users.get(user_id))
    app = create_app(
        "testing",
        {
            "SQLALCHEMY_DATABASE_URI": "postgresql+psycopg://test.invalid/test_db",
            "SECRET_KEY": "market-tests-only-secret-long-enough",
            "JWT_SECRET_KEY": "market-tests-only-jwt-secret-long-enough",
            "FRONTEND_ORIGIN": "http://localhost:5173",
        },
    )
    tokens = {}
    with app.app_context():
        for user in users.values():
            tokens[user.role] = create_access_token(
                identity=str(user.id), additional_claims={"role": user.role}
            )
    return app.test_client(), session, tokens


def headers(tokens, role="BUYER"):
    return {"Authorization": f"Bearer {tokens[role]}"}


def test_buyer_can_browse_paginated_marketplace(marketplace):
    client, _session, tokens = marketplace
    response = client.get("/api/marketplace/listings", headers=headers(tokens))
    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["total"] == 1
    assert data["page"] == 1
    assert data["per_page"] == 12
    assert data["items"][0]["crop_name"] == "Tomato"


@pytest.mark.parametrize("role", ["FARMER", "ADMIN"])
def test_non_buyer_cannot_browse_marketplace(marketplace, role):
    client, _session, tokens = marketplace
    assert client.get("/api/marketplace/listings", headers=headers(tokens, role)).status_code == 403


def test_marketplace_requires_authentication(marketplace):
    client, _session, _tokens = marketplace
    assert client.get("/api/marketplace/listings").status_code == 401


def test_search_location_price_quality_filters_are_sql_parameters(marketplace):
    client, session, tokens = marketplace
    response = client.get(
        "/api/marketplace/listings?search=tom&location=Mys&min_price=10.25&max_price=40&quality=A",
        headers=headers(tokens),
    )
    assert response.status_code == 200
    sql = str(session.list_statement.compile(dialect=postgresql.dialect()))
    params = session.list_statement.compile().params
    assert "ILIKE" in sql
    assert "crop_name" in sql and "variety" in sql
    assert "location" in sql and "quality_grade" in sql
    assert "%tom%" in params.values()
    assert "%Mys%" in params.values()
    assert Decimal("10.25") in params.values()
    assert Decimal("40") in params.values()
    assert "A" in params.values()


def test_status_quantity_and_expiry_filters_exclude_unavailable_listings(marketplace):
    client, session, tokens = marketplace
    assert client.get("/api/marketplace/listings", headers=headers(tokens)).status_code == 200
    sql = str(session.list_statement.compile(dialect=postgresql.dialect()))
    params = session.list_statement.compile().params
    assert "status IN" in sql
    assert "remaining_quantity" in sql
    assert "expiry_time" in sql
    status_values = next(value for value in params.values() if isinstance(value, (list, tuple)))
    assert status_values == ["OPEN", "PARTIALLY_SOLD"]


@pytest.mark.parametrize(
    "query",
    [
        "?page=0",
        "?page=nope",
        "?per_page=51",
        "?min_price=bad",
        "?min_price=40&max_price=10",
        "?quality=" + "x" * 41,
        "?sort=highest",
    ],
)
def test_invalid_marketplace_filters_return_bad_request(marketplace, query):
    client, _session, tokens = marketplace
    assert client.get("/api/marketplace/listings" + query, headers=headers(tokens)).status_code == 400


@pytest.mark.parametrize(
    "sort,expression",
    [
        ("price_low", "expected_price ASC"),
        ("price_high", "expected_price DESC"),
        ("newest", "created_at DESC"),
    ],
)
def test_sort_values_generate_expected_database_ordering(marketplace, sort, expression):
    client, session, tokens = marketplace
    assert client.get(f"/api/marketplace/listings?sort={sort}", headers=headers(tokens)).status_code == 200
    sql = str(session.list_statement.compile(dialect=postgresql.dialect()))
    assert expression in sql


def test_pagination_uses_database_limit_and_offset(marketplace):
    client, session, tokens = marketplace
    response = client.get("/api/marketplace/listings?page=3&per_page=7", headers=headers(tokens))
    assert response.status_code == 200
    data = response.get_json()["data"]
    assert (data["page"], data["per_page"], data["pages"]) == (3, 7, 1)
    sql = str(session.list_statement.compile(dialect=postgresql.dialect()))
    assert "LIMIT" in sql and "OFFSET" in sql


def test_detail_includes_farmer_display_name_but_no_sensitive_data(marketplace):
    client, session, tokens = marketplace
    response = client.get("/api/marketplace/listings/1", headers=headers(tokens))
    assert response.status_code == 200
    data = response.get_json()["data"]["listing"]
    assert data["farmer_name"] == "Test Farmer"
    assert "email" not in data and "phone" not in data and "password_hash" not in data
    assert session.detail_statement is not None


@pytest.mark.parametrize(
    "row",
    [
        listing(status="CANCELLED"),
        listing(status="EXPIRED"),
        listing(status="SOLD_OUT"),
        listing(status="OPEN", remaining="0"),
    ],
)
def test_detail_rejects_listing_unavailable_for_new_bids(monkeypatch, marketplace, row):
    client, session, tokens = marketplace
    monkeypatch.setattr(session, "rows", [row])
    response = client.get("/api/marketplace/listings/1", headers=headers(tokens))
    assert response.status_code == 404


def test_partial_listing_with_quantity_is_public_and_cors_is_enabled(marketplace):
    client, session, tokens = marketplace
    session.rows = [listing(status="PARTIALLY_SOLD", remaining="3.250")]
    response = client.get(
        "/api/marketplace/listings",
        headers={**headers(tokens), "Origin": "http://localhost:5173"},
    )
    assert response.status_code == 200
    assert response.get_json()["data"]["items"][0]["remaining_quantity"] == "3.250"
    assert response.headers["Access-Control-Allow-Origin"] == "http://localhost:5173"


def test_cors_preflight_allows_authorization_header(marketplace):
    client, _session, _tokens = marketplace
    response = client.options(
        "/api/marketplace/listings",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    assert response.status_code == 200
    assert response.headers["Access-Control-Allow-Origin"] == "http://localhost:5173"
    assert "Authorization" in response.headers["Access-Control-Allow-Headers"]
