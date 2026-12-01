"""Official data.gov.in market price synchronization boundary."""

from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import logging
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy import text

from ..extensions import db
from ..models import MarketPriceObservation

logger = logging.getLogger(__name__)
SOURCE = "data.gov.in / Agmarknet"
API_ROOT = "https://api.data.gov.in/resource/"
PAGE_SIZE = 100
MAX_PAGES = 20


class MarketDataError(Exception):
    """Safe provider or configuration failure."""


def _clean_text(value, field, max_length):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > max_length:
        raise MarketDataError(f"Market data record has an invalid {field}.")
    return value.strip()


def _get(record, *names):
    lowered = {str(key).strip().lower().replace(" ", "_"): value for key, value in record.items()}
    for name in names:
        value = lowered.get(name.lower().replace(" ", "_"))
        if value not in (None, ""):
            return value
    return None


def normalize_record(record, retrieved_at=None):
    if not isinstance(record, dict):
        raise MarketDataError("Market data provider returned an invalid record.")
    commodity = _clean_text(_get(record, "commodity"), "commodity", 120)
    state = _clean_text(_get(record, "state"), "state", 120)
    district = _clean_text(_get(record, "district"), "district", 120)
    market = _clean_text(_get(record, "market"), "market", 160)
    raw_date = _get(record, "arrival_date", "arrival date", "date")
    try:
        arrival_date = datetime.strptime(str(raw_date), "%d/%m/%Y").date() if "/" in str(raw_date) else date.fromisoformat(str(raw_date))
        prices = [Decimal(str(_get(record, key))) for key in ("min_price", "max_price", "modal_price")]
    except (TypeError, ValueError, InvalidOperation):
        raise MarketDataError("Market data provider returned an invalid date or price.") from None
    if (any(not price.is_finite() or price < 0 for price in prices)
            or prices[1] < prices[0] or not prices[0] <= prices[2] <= prices[1]):
        raise MarketDataError("Market data provider returned invalid price values.")
    # Agmarknet market prices are reported in Rs/quintal. No conversion is
    # attempted for any other unit because source units must be unambiguous.
    source_unit = str(_get(record, "unit", "price_unit") or "Rs/Quintal").strip()
    unit_key = re.sub(r"[^a-z]", "", source_unit.lower())
    if unit_key not in {"rsquintal", "inrquintal", "rupeesquintal", "quintal"}:
        raise MarketDataError("Market data uses an unsupported price unit; no conversion was applied.")
    variety = _get(record, "variety")
    if variety is not None:
        variety = _clean_text(str(variety), "variety", 120)
    normalized = lambda value: " ".join(value.casefold().split())
    identity = "|".join((normalized(commodity), normalized(variety or ""), normalized(state), normalized(district), normalized(market), arrival_date.isoformat()))
    key = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    return {
        "commodity": commodity, "commodity_normalized": normalized(commodity), "variety": variety,
        "state": state, "state_normalized": normalized(state), "district": district,
        "district_normalized": normalized(district), "market": market,
        "market_normalized": normalized(market), "arrival_date": arrival_date,
        "min_price": prices[0], "max_price": prices[1], "modal_price": prices[2],
        "unit": "₹/quintal", "source_unit": source_unit, "source": SOURCE,
        "source_record_key": key, "retrieved_at": retrieved_at or datetime.now(timezone.utc),
        "raw_record": record,
    }


def fetch_records(api_key, resource_id, *, opener=urlopen):
    """Fetch a bounded number of pages using data.gov.in's documented resource API."""
    records = []
    for page in range(MAX_PAGES):
        params = urlencode({"api-key": api_key, "format": "json", "offset": page * PAGE_SIZE, "limit": PAGE_SIZE})
        request = Request(f"{API_ROOT}{resource_id}?{params}", headers={"Accept": "application/json"})
        try:
            with opener(request, timeout=15) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except Exception as exc:
            # Do not log request URLs: the API key is a query parameter.
            logger.warning("Market data provider request failed (%s).", type(exc).__name__)
            raise MarketDataError("Official market data is temporarily unavailable.") from None
        if not isinstance(payload, dict) or not isinstance(payload.get("records"), list):
            raise MarketDataError("Official market data returned an unexpected response.")
        page_records = payload["records"]
        records.extend(page_records)
        if len(page_records) < PAGE_SIZE:
            break
    return records


def synchronize(api_key, resource_id):
    if not api_key:
        raise MarketDataError("DATA_GOV_IN_API_KEY is not configured; market data cannot be synchronized.")
    if not resource_id or not re.fullmatch(r"[a-fA-F0-9-]{16,64}", resource_id):
        raise MarketDataError("The official data.gov.in resource ID is invalid.")
    # Transaction-scoped PostgreSQL advisory lock prevents concurrent syncs.
    if not db.session.execute(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": 8127341001}).scalar():
        raise MarketDataError("A market data synchronization is already running.")
    records = fetch_records(api_key, resource_id)
    retrieved_at = datetime.now(timezone.utc)
    normalized = [normalize_record(row, retrieved_at) for row in records]
    count = 0
    for item in normalized:
        statement = insert(MarketPriceObservation).values(**item)
        updates = {column: getattr(statement.excluded, column) for column in (
            "commodity", "variety", "state", "district", "market", "min_price", "max_price",
            "modal_price", "unit", "source_unit", "retrieved_at", "raw_record",
        )}
        db.session.execute(statement.on_conflict_do_update(
            constraint="uq_market_price_source_record", set_=updates
        ))
        count += 1
    return {"records_received": len(records), "records_upserted": count, "retrieved_at": retrieved_at.isoformat()}
