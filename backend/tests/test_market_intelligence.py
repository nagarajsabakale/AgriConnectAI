"""Market intelligence tests use only mocked provider data and an isolated SQLite database."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
from urllib.error import HTTPError

import pytest
from flask_jwt_extended import create_access_token

from app import create_app
from app.extensions import db
from app.models import MarketPriceObservation, User
from app.services.market_data import MarketDataError, fetch_records, normalize_record


@pytest.fixture
def market_client():
    app = create_app("testing", {
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "SECRET_KEY": "market-test-secret-key-long-enough",
        "JWT_SECRET_KEY": "market-test-jwt-secret-key-long-enough",
        "SQLALCHEMY_ENGINE_OPTIONS": {},
    })
    with app.app_context():
        db.create_all()
        users = {}
        for number, role in enumerate(("FARMER", "BUYER", "ADMIN"), 1):
            user = User(full_name=f"Test {role}", email=f"{role.lower()}@example.test", phone=f"999999999{number}",
                        password_hash="not-used", role=role, is_active=True)
            db.session.add(user)
            users[role] = user
        db.session.commit()
        tokens = {role: create_access_token(identity=str(user.id), additional_claims={"role": role})
                  for role, user in users.items()}
        # Test fixtures use explicit, labeled synthetic observations and never touch PostgreSQL.
        now = datetime.now(timezone.utc)
        for number, (market, state, district, price, days) in enumerate((
            ("Mysuru", "Karnataka", "Mysuru", "2500", 0),
            ("Mandya", "Karnataka", "Mandya", "2200", 1),
            ("Mysuru", "Karnataka", "Mysuru", "2400", 3),
        ), 1):
            db.session.add(MarketPriceObservation(
                commodity="Tomato", commodity_normalized="tomato", variety="Roma", state=state,
                state_normalized=state.casefold(), district=district, district_normalized=district.casefold(),
                market=market, market_normalized=market.casefold(), arrival_date=date.today() - timedelta(days=days),
                min_price=Decimal("1800"), max_price=Decimal("2800"), modal_price=Decimal(price), unit="₹/quintal",
                source_unit="Rs/Quintal", source="data.gov.in / Agmarknet", source_record_key=f"test-{number}",
                retrieved_at=now, raw_record={"fixture": "synthetic"},
            ))
        db.session.commit()
        client = app.test_client()
        yield client, tokens
        db.session.remove()
        db.drop_all()


def auth(tokens, role="FARMER"):
    return {"Authorization": f"Bearer {tokens[role]}"}


def test_normalize_agmarknet_record_and_source_provenance():
    record = {"State": "Karnataka", "District": "Mysuru", "Market": "Mysuru",
              "Commodity": "Tomato", "Variety": "Roma", "Arrival_Date": "30/11/2026",
              "Min_Price": "1800", "Max_Price": "2800", "Modal_Price": "2400"}
    result = normalize_record(record)
    assert result["arrival_date"] == date(2026, 11, 30)
    assert result["modal_price"] == Decimal("2400")
    assert result["unit"] == "₹/quintal"
    assert result["source_unit"] == "Rs/Quintal"
    assert result["raw_record"] == record
    assert len(result["source_record_key"]) == 64


@pytest.mark.parametrize("record", [
    {"Commodity": "Tomato"},
    {"State": "Karnataka", "District": "Mysuru", "Market": "Mysuru", "Commodity": "Tomato",
     "Arrival_Date": "invalid", "Min_Price": "x", "Max_Price": "3", "Modal_Price": "2"},
    {"State": "Karnataka", "District": "Mysuru", "Market": "Mysuru", "Commodity": "Tomato",
     "Arrival_Date": "2026-11-30", "Min_Price": "5", "Max_Price": "2", "Modal_Price": "3"},
    {"State": "Karnataka", "District": "Mysuru", "Market": "Mysuru", "Commodity": "Tomato",
     "Arrival_Date": "2026-11-30", "Min_Price": "1", "Max_Price": "5", "Modal_Price": "3", "Unit": "kg"},
])
def test_reject_invalid_required_fields_dates_prices_and_unknown_units(record):
    with pytest.raises(MarketDataError):
        normalize_record(record)


def test_fetch_records_paginates_and_stops_on_short_page():
    class Response:
        def __init__(self, rows): self.rows = rows
        def __enter__(self): return self
        def __exit__(self, *_args): return False
        def read(self): return json.dumps({"records": self.rows}).encode()
    calls = []
    def opener(request, timeout):
        calls.append((request.full_url, timeout))
        return Response([{"row": 1}] if len(calls) == 1 else [])
    assert fetch_records("not-a-real-key", "resource-id-12345678", opener=opener) == [{"row": 1}]
    assert len(calls) == 1 and calls[0][1] == 15
    assert "offset=0" in calls[0][0] and "limit=100" in calls[0][0]


@pytest.mark.parametrize("payload", [None, {"unexpected": []}, {"records": "not-list"}])
def test_fetch_records_rejects_unexpected_shapes(payload):
    class Response:
        def __enter__(self): return self
        def __exit__(self, *_args): return False
        def read(self): return json.dumps(payload).encode()
    with pytest.raises(MarketDataError):
        fetch_records("x", "resource-id-12345678", opener=lambda *_a, **_k: Response())


def test_fetch_records_sanitizes_provider_connection_error():
    with pytest.raises(MarketDataError, match="temporarily unavailable"):
        fetch_records("secret-value", "resource-id-12345678", opener=lambda *_a, **_k: (_ for _ in ()).throw(TimeoutError("secret-value")))


@pytest.mark.parametrize("status", [400, 401, 403, 429, 500, 503])
def test_provider_http_errors_are_bounded_sanitized_failures(status):
    calls = []
    def opener(request, timeout):
        calls.append(request.full_url)
        raise HTTPError(request.full_url, status, "provider error", {}, None)
    with pytest.raises(MarketDataError, match="temporarily unavailable") as error:
        fetch_records("secret-key-marker", "resource-id-12345678", opener=opener)
    assert len(calls) == 1
    assert "secret-key-marker" not in str(error.value)


def test_provider_malformed_json_is_reported_safely():
    class Response:
        def __enter__(self): return self
        def __exit__(self, *_args): return False
        def read(self): return b"not-json"
    with pytest.raises(MarketDataError, match="temporarily unavailable"):
        fetch_records("key", "resource-id-12345678", opener=lambda *_a, **_k: Response())


def test_read_endpoints_return_observed_data_only(market_client):
    client, tokens = market_client
    assert client.get("/api/market-intelligence/summary", headers=auth(tokens)).json["data"]["observations"] == 3
    assert client.get("/api/market-intelligence/commodities", headers=auth(tokens)).json["data"][0]["name"] == "Tomato"
    locations = client.get("/api/market-intelligence/locations?state=Karnataka", headers=auth(tokens)).json["data"]
    assert locations["states"] == ["Karnataka"] and len(locations["markets"]) == 2
    prices = client.get("/api/market-intelligence/prices?commodity=Tomato&per_page=1", headers=auth(tokens)).json["data"]
    assert (prices["total"], prices["page"], len(prices["items"])) == (3, 1, 1)
    assert prices["items"][0]["unit"] == "₹/quintal"


def test_trends_comparison_and_recommendations_are_deterministic(market_client):
    client, tokens = market_client
    trend = client.get("/api/market-intelligence/trends?commodity=tomato&market=Mysuru", headers=auth(tokens)).json["data"]
    assert trend["count"] == 2 and trend["trend"] == "increasing"
    comparison = client.get("/api/market-intelligence/compare?commodity=tomato&markets=Mysuru,Mandya", headers=auth(tokens)).json["data"]
    assert len(comparison["items"]) == 2
    recs = client.get("/api/market-intelligence/recommendations?commodity=tomato&expected_price=2300&quantity=2", headers=auth(tokens)).json["data"]
    assert recs["items"][0]["market"] == "Mysuru"
    assert recs["quantity_input"] == "2"
    assert "not included" in recs["limitations"]


def test_trend_direction_stable_and_insufficient_observations(market_client):
    client, tokens = market_client
    with client.application.app_context():
        latest = db.session.scalar(db.select(MarketPriceObservation).where(MarketPriceObservation.market == "Mysuru").order_by(MarketPriceObservation.arrival_date.desc()))
        older = db.session.scalar(db.select(MarketPriceObservation).where(MarketPriceObservation.market == "Mysuru").order_by(MarketPriceObservation.arrival_date.asc()))
        latest.modal_price = Decimal("2000")
        db.session.commit()
    assert client.get("/api/market-intelligence/trends?commodity=tomato&market=Mysuru", headers=auth(tokens)).json["data"]["trend"] == "decreasing"
    with client.application.app_context():
        for row in db.session.scalars(db.select(MarketPriceObservation).where(MarketPriceObservation.market == "Mysuru")):
            row.modal_price = Decimal("2400")
        db.session.commit()
    assert client.get("/api/market-intelligence/trends?commodity=tomato&market=Mysuru", headers=auth(tokens)).json["data"]["trend"] == "stable"
    single = client.get("/api/market-intelligence/trends?commodity=tomato&market=Mandya", headers=auth(tokens)).json["data"]
    assert single["trend"] == "insufficient_data" and single["change_percent"] is None
    missing = client.get("/api/market-intelligence/trends?commodity=Unknown&market=Mandya", headers=auth(tokens)).json["data"]
    assert missing["count"] == 0 and missing["average_modal_price"] is None


def test_comparison_excludes_incompatible_units_and_demand_is_explicitly_unavailable(market_client):
    client, tokens = market_client
    with client.application.app_context():
        mandya = db.session.scalar(db.select(MarketPriceObservation).where(MarketPriceObservation.market == "Mandya"))
        mandya.unit = "₹/kg"
        db.session.commit()
    comparison = client.get("/api/market-intelligence/compare?commodity=tomato&markets=Mysuru,Mandya", headers=auth(tokens)).json["data"]
    assert [item["market"] for item in comparison["items"]] == ["Mysuru"]
    summary = client.get("/api/market-intelligence/summary", headers=auth(tokens)).json["data"]
    assert summary["demand_data"]["available"] is False


@pytest.mark.parametrize("query", ["?page=0", "?per_page=101", "?start_date=2026-12-02&end_date=2026-12-01", "?sort_by=bad"])
def test_invalid_market_price_filters_return_400(market_client, query):
    client, tokens = market_client
    assert client.get("/api/market-intelligence/prices" + query, headers=auth(tokens)).status_code == 400


@pytest.mark.parametrize("role", ["FARMER", "BUYER"])
def test_reads_require_authentication_and_admin_sync_is_forbidden_to_non_admins(market_client, role):
    client, tokens = market_client
    assert client.get("/api/market-intelligence/summary").status_code == 401
    response = client.post("/api/market-intelligence/sync", headers=auth(tokens, role), json={})
    assert response.status_code == 403


def test_admin_sync_reports_missing_credentials_without_provider_call(market_client):
    client, tokens = market_client
    response = client.post("/api/market-intelligence/sync", headers=auth(tokens, "ADMIN"), json={})
    assert response.status_code == 503
    assert "not configured" in response.json["message"]
    assert "api-key" not in response.get_data(as_text=True)
