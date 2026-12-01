"""Market price observations and deterministic market analysis endpoints."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import logging

from flask import Blueprint, current_app, jsonify, request
from sqlalchemy import and_, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from ..extensions import db
from ..models import MarketPriceObservation as Price, MarketSyncState
from .auth import roles_required
from ..services.market_data import MarketDataError, synchronize

market_intelligence_blueprint = Blueprint("market_intelligence", __name__)
logger = logging.getLogger(__name__)
ALLOWED_ROLES = ("FARMER", "BUYER", "ADMIN")


def _error(message, status):
    return jsonify(status="error", message=message), status


def _ok(data, message="Market intelligence data loaded."):
    return jsonify(status="success", message=message, data=data)


def _date_arg(name):
    raw = request.args.get(name)
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise ValueError(f"{name} must use YYYY-MM-DD format.") from None


def _filters(query, *, include_date=True):
    for arg, column in (("commodity", Price.commodity_normalized), ("state", Price.state_normalized),
                        ("district", Price.district_normalized), ("market", Price.market_normalized)):
        value = request.args.get(arg)
        if value:
            if len(value) > 160:
                raise ValueError(f"{arg} is too long.")
            query = query.where(column == " ".join(value.strip().casefold().split()))
    if include_date:
        start, end = _date_arg("start_date"), _date_arg("end_date")
        exact = _date_arg("date")
        if exact and (start or end):
            raise ValueError("Use either date or a date range, not both.")
        if start and end and start > end:
            raise ValueError("start_date cannot be after end_date.")
        if start:
            query = query.where(Price.arrival_date >= start)
        if end:
            query = query.where(Price.arrival_date <= end)
        if exact:
            query = query.where(Price.arrival_date == exact)
    return query


def _serialize(row):
    return {"id": row.id, "commodity": row.commodity, "variety": row.variety,
            "state": row.state, "district": row.district, "market": row.market,
            "arrival_date": row.arrival_date.isoformat(), "min_price": str(row.min_price),
            "max_price": str(row.max_price), "modal_price": str(row.modal_price),
            "unit": row.unit, "source_unit": row.source_unit, "source": row.source,
            "retrieved_at": row.retrieved_at.isoformat() if row.retrieved_at else None}


def _freshness(latest, retrieved):
    return {"latest_arrival_date": latest.isoformat() if latest else None,
            "retrieved_at": retrieved.isoformat() if retrieved else None,
            "label": "unavailable" if latest is None else ("delayed" if (date.today() - latest).days > 3 else "recent")}


@market_intelligence_blueprint.get("/summary")
@roles_required(*ALLOWED_ROLES)
def summary():
    try:
        row = db.session.execute(select(func.count(Price.id), func.count(func.distinct(Price.commodity_normalized)),
            func.count(func.distinct(Price.state_normalized + "|" + Price.district_normalized + "|" + Price.market_normalized)),
            func.max(Price.arrival_date), func.max(Price.retrieved_at))).one()
        sync = db.session.get(MarketSyncState, 1)
        return _ok({"observations": row[0], "commodities_count": row[1], "markets_count": row[2],
                    "latest_data_date": row[3].isoformat() if row[3] else None,
                    "last_successful_sync": sync.last_success_at.isoformat() if sync and sync.last_success_at else None,
                    "sync_status": sync.status if sync else "never", "sync_error": sync.error_message if sync and sync.status == "failed" else None,
                    "demand_data": {"available": False, "message": "The selected price dataset does not provide reliable arrival-volume demand indicators."},
                    "prediction": {"available": False, "message": "No price prediction is provided; historical observations are descriptive."}})
    except SQLAlchemyError:
        logger.exception("Market summary query failed")
        return _error("Market data is temporarily unavailable.", 503)


@market_intelligence_blueprint.get("/commodities")
@roles_required(*ALLOWED_ROLES)
def commodities():
    rows = db.session.execute(select(func.min(Price.commodity).label("name"), Price.commodity_normalized)
                              .group_by(Price.commodity_normalized).order_by(Price.commodity_normalized)).all()
    return _ok([{"name": row.name, "id": row.commodity_normalized} for row in rows])


@market_intelligence_blueprint.get("/locations")
@roles_required(*ALLOWED_ROLES)
def locations():
    query = select(Price.state, Price.district, Price.market, Price.state_normalized,
                   Price.district_normalized, Price.market_normalized).distinct()
    state = request.args.get("state")
    district = request.args.get("district")
    if state:
        query = query.where(Price.state_normalized == " ".join(state.strip().casefold().split()))
    if district:
        query = query.where(Price.district_normalized == " ".join(district.strip().casefold().split()))
    rows = db.session.execute(query.order_by(Price.state, Price.district, Price.market)).all()
    return _ok({"states": sorted({r.state for r in rows}), "districts": sorted({r.district for r in rows}),
                "markets": [{"state": r.state, "district": r.district, "market": r.market} for r in rows]})


@market_intelligence_blueprint.get("/prices")
@roles_required(*ALLOWED_ROLES)
def prices():
    try:
        query = _filters(select(Price))
        per_page, page = int(request.args.get("per_page", 20)), int(request.args.get("page", 1))
        if page < 1 or per_page < 1 or per_page > 100:
            raise ValueError("page must be positive and per_page must be between 1 and 100.")
        sort_by, direction = request.args.get("sort_by", "arrival_date"), request.args.get("sort_order", "desc")
        sort_columns = {"arrival_date": Price.arrival_date, "modal_price": Price.modal_price, "commodity": Price.commodity_normalized, "market": Price.market_normalized}
        if sort_by not in sort_columns or direction not in {"asc", "desc"}:
            raise ValueError("Unsupported sort_by or sort_order value.")
        order_col = sort_columns[sort_by].asc() if direction == "asc" else sort_columns[sort_by].desc()
        count = db.session.scalar(select(func.count()).select_from(query.subquery())) or 0
        rows = db.session.scalars(query.order_by(order_col, Price.id.desc()).limit(per_page).offset((page - 1) * per_page)).all()
        return _ok({"items": [_serialize(row) for row in rows], "page": page, "per_page": per_page,
                    "total": count, "pages": (count + per_page - 1) // per_page,
                    "freshness": _freshness(max((r.arrival_date for r in rows), default=None), max((r.retrieved_at for r in rows if r.retrieved_at), default=None))})
    except (ValueError, TypeError):
        return _error("Invalid market price filters or pagination.", 400)


@market_intelligence_blueprint.get("/trends")
@roles_required(*ALLOWED_ROLES)
def trends():
    try:
        query = _filters(select(Price), include_date=True).order_by(Price.arrival_date)
        rows = db.session.scalars(query.limit(1000)).all()
        if not request.args.get("commodity") or not request.args.get("market"):
            return _ok({"observations": [], "count": 0, "unit": "₹/quintal", "average_modal_price": None,
                        "change_percent": None, "trend": "select_commodity_and_market",
                        "method": "Select one commodity and one market before calculating a historical trend."})
        values = [Decimal(row.modal_price) for row in rows]
        first, last = (values[0], values[-1]) if len(values) >= 2 else (None, None)
        change = ((last - first) / first * 100) if first not in (None, Decimal(0)) else None
        trend = "insufficient_data" if len(values) < 2 else ("increasing" if last > first else "decreasing" if last < first else "stable")
        return _ok({"observations": [_serialize(row) for row in rows], "count": len(rows), "unit": "₹/quintal",
                    "average_modal_price": str(sum(values) / len(values)) if values else None,
                    "change_percent": str(change.quantize(Decimal("0.01"))) if change is not None else None,
                    "trend": trend, "method": "Compares first and last available observed modal price; no missing dates are interpolated."})
    except ValueError:
        return _error("Invalid trend filters or date range.", 400)


@market_intelligence_blueprint.get("/compare")
@roles_required(*ALLOWED_ROLES)
def compare():
    commodity = request.args.get("commodity", "").strip()
    names = [part.strip() for part in request.args.get("markets", "").split(",") if part.strip()]
    if not commodity or not names or len(names) > 10:
        return _error("commodity and 1 to 10 comma-separated markets are required.", 400)
    rows = db.session.scalars(select(Price).where(Price.commodity_normalized == commodity.casefold(),
        Price.market_normalized.in_([name.casefold() for name in names])).order_by(Price.arrival_date.desc())).all()
    latest = {}
    for row in rows:
        latest.setdefault(row.market_normalized, row)
    if latest:
        newest = max(row.arrival_date for row in latest.values())
        compatible = [row for row in latest.values() if (newest - row.arrival_date).days <= 7 and row.unit == "₹/quintal"]
    else:
        compatible = []
    baseline = max((Decimal(r.modal_price) for r in compatible), default=None)
    return _ok({"items": [{**_serialize(r), "difference_from_highest": str(Decimal(r.modal_price) - baseline)} for r in compatible],
                "method": "Same commodity and normalized unit; observations more than seven days apart are excluded."})


@market_intelligence_blueprint.get("/recommendations")
@roles_required(*ALLOWED_ROLES)
def recommendations():
    commodity = request.args.get("commodity", "").strip()
    if not commodity:
        return _error("commodity is required.", 400)
    query = select(Price).where(Price.commodity_normalized == commodity.casefold()).order_by(Price.arrival_date.desc())
    state, district = request.args.get("state"), request.args.get("district")
    if state:
        query = query.where(Price.state_normalized == state.strip().casefold())
    if district:
        query = query.where(Price.district_normalized == district.strip().casefold())
    rows = db.session.scalars(query.limit(1000)).all()
    latest = {}
    for row in rows:
        latest.setdefault(row.market_normalized, row)
    if latest:
        newest = max(row.arrival_date for row in latest.values())
        latest = {key: row for key, row in latest.items() if (newest - row.arrival_date).days <= 7 and row.unit == "₹/quintal"}
    expected = request.args.get("expected_price")
    quantity = request.args.get("quantity")
    try:
        expected_price = Decimal(expected) if expected is not None else None
        if expected_price is not None and (not expected_price.is_finite() or expected_price < 0):
            raise InvalidOperation
        quantity_value = Decimal(quantity) if quantity is not None else None
        if quantity_value is not None and (not quantity_value.is_finite() or quantity_value <= 0):
            raise InvalidOperation
    except InvalidOperation:
        return _error("expected_price must be a non-negative number.", 400)
    ordered = sorted(latest.values(), key=lambda row: Decimal(row.modal_price), reverse=True)
    top_price = Decimal(ordered[0].modal_price) if ordered else None
    return _ok({"items": [{**_serialize(r), "price_difference_from_expected": str(Decimal(r.modal_price) - expected_price) if expected_price is not None else None,
        "price_difference_from_top": str(Decimal(r.modal_price) - top_price),
        "reason": "Among the most recent comparable observed modal prices for this commodity."} for r in ordered[:10]],
        "limitations": "Observed wholesale modal prices only. Transport, quality, fees, quantity, and selling costs are not included; no profit or demand estimate is made.",
        "quantity_input": str(quantity_value) if quantity_value is not None else None,
        "freshness": _freshness(max((r.arrival_date for r in ordered), default=None), max((r.retrieved_at for r in ordered if r.retrieved_at), default=None))})


@market_intelligence_blueprint.post("/sync")
@roles_required("ADMIN")
def sync():
    now = datetime.now(timezone.utc)
    try:
        result = synchronize(current_app.config.get("DATA_GOV_IN_API_KEY"), current_app.config.get("DATA_GOV_IN_RESOURCE_ID"))
        previous = db.session.get(MarketSyncState, 1)
        values = {"id": 1, "status": "success", "last_attempt_at": now,
                  "last_success_at": now, "error_message": None, "records_upserted": result["records_upserted"]}
        if previous and previous.last_success_at:
            values["last_success_at"] = now
        db.session.execute(insert(MarketSyncState).values(**values).on_conflict_do_update(index_elements=[MarketSyncState.id], set_={k: v for k, v in values.items() if k != "id"}))
        db.session.commit()
        return _ok(result, "Market data synchronization completed.")
    except MarketDataError as exc:
        db.session.rollback()
        msg = str(exc)[:240]
        db.session.execute(insert(MarketSyncState).values(id=1, status="failed", last_attempt_at=now,
            last_success_at=None, error_message=msg, records_upserted=0).on_conflict_do_update(
                index_elements=[MarketSyncState.id], set_={"status": "failed", "last_attempt_at": now, "error_message": msg, "records_upserted": 0}))
        db.session.commit()
        return _error(msg, 503)
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("Market synchronization database operation failed")
        return _error("Market data could not be saved; existing observations were preserved.", 503)
