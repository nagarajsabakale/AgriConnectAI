"""Buyer-facing marketplace browse and detail endpoints."""

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from flask import Blueprint, jsonify, request, url_for
from sqlalchemy import case, func, or_, select, update
from sqlalchemy.exc import SQLAlchemyError

from ..extensions import db
from ..models import CropListing, User
from .auth import roles_required

marketplace_blueprint = Blueprint("marketplace", __name__)
PUBLIC_STATUSES = ("OPEN", "PARTIALLY_SOLD")
SORTS = {"newest", "price_low", "price_high"}


def _error(message: str, status: int):
    return jsonify(status="error", message=message), status


def _success(message: str, data, status: int = 200):
    return jsonify(status="success", message=message, data=data), status


def _positive_int(raw, name: str, default: int, maximum: int | None = None) -> int:
    if raw is None:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a positive integer.") from None
    if value < 1 or (maximum is not None and value > maximum):
        if maximum is not None:
            raise ValueError(f"{name} must be between 1 and {maximum}.")
        raise ValueError(f"{name} must be a positive integer.")
    return value


def _price_filter(raw, name: str) -> Decimal | None:
    if raw is None or not raw.strip():
        return None
    try:
        value = Decimal(raw.strip())
    except (InvalidOperation, ValueError):
        raise ValueError(f"{name} must be a valid non-negative price.") from None
    if not value.is_finite() or value < 0 or max(0, -value.normalize().as_tuple().exponent) > 2:
        raise ValueError(f"{name} must be a valid non-negative price with up to 2 decimals.")
    return value


def _expire_open_listings() -> None:
    """Close expired OPEN or PARTIALLY_SOLD listings in one database update."""
    now = datetime.now(timezone.utc)
    statement = (
        update(CropListing)
        .where(
            CropListing.status.in_(PUBLIC_STATUSES),
            CropListing.expiry_time <= now,
        )
        .values(
            status=case(
                (CropListing.remaining_quantity <= 0, "SOLD_OUT"),
                else_="EXPIRED",
            )
        )
    )
    result = db.session.execute(statement)
    if result.rowcount:
        db.session.commit()


def _eligible_filters():
    now = datetime.now(timezone.utc)
    return [
        CropListing.status.in_(PUBLIC_STATUSES),
        CropListing.remaining_quantity > 0,
        CropListing.expiry_time > now,
    ]


def _public_listing(listing: CropListing, farmer_name: str | None = None) -> dict:
    result = {
        "id": listing.id,
        "crop_name": listing.crop_name,
        "variety": listing.variety,
        "description": listing.description,
        "image_url": url_for("listings.listing_image", filename=listing.image_filename)
        if listing.image_filename else None,
        "remaining_quantity": str(listing.remaining_quantity),
        "quantity_unit": listing.quantity_unit,
        "quality_grade": listing.quality_grade,
        "harvest_date": listing.harvest_date.isoformat() if listing.harvest_date else None,
        "expected_price": str(listing.expected_price),
        "minimum_price": str(listing.minimum_price),
        "location": listing.location,
        "expiry_time": listing.expiry_time.isoformat(),
        "created_at": listing.created_at.isoformat() if listing.created_at else None,
    }
    if farmer_name is not None:
        result["farmer_name"] = farmer_name
    return result


@marketplace_blueprint.get("/listings")
@roles_required("BUYER")
def browse_listings():
    try:
        args = request.args
        page = _positive_int(args.get("page"), "page", 1)
        per_page = _positive_int(args.get("per_page"), "per_page", 12, 50)
        search = args.get("search", "").strip()
        location = args.get("location", "").strip()
        quality = args.get("quality", "").strip()
        if len(search) > 100 or len(location) > 160 or len(quality) > 40:
            return _error("Search, location, or quality filter is too long.", 400)
        min_price = _price_filter(args.get("min_price"), "min_price")
        max_price = _price_filter(args.get("max_price"), "max_price")
        if min_price is not None and max_price is not None and min_price > max_price:
            return _error("min_price must not exceed max_price.", 400)
        sort = args.get("sort", "newest").strip().lower()
        if sort not in SORTS:
            return _error("sort must be newest, price_low, or price_high.", 400)
    except ValueError as exc:
        return _error(str(exc), 400)

    try:
        _expire_open_listings()
        filters = _eligible_filters()
        if search:
            pattern = f"%{search}%"
            filters.append(
                or_(
                    CropListing.crop_name.ilike(pattern),
                    func.coalesce(CropListing.variety, "").ilike(pattern),
                )
            )
        if location:
            filters.append(CropListing.location.ilike(f"%{location}%"))
        if quality:
            filters.append(CropListing.quality_grade.ilike(quality))
        if min_price is not None:
            filters.append(CropListing.expected_price >= min_price)
        if max_price is not None:
            filters.append(CropListing.expected_price <= max_price)

        total = db.session.scalar(
            select(func.count()).select_from(CropListing).where(*filters)
        ) or 0
        if sort == "price_low":
            ordering = (CropListing.expected_price.asc(), CropListing.created_at.desc())
        elif sort == "price_high":
            ordering = (CropListing.expected_price.desc(), CropListing.created_at.desc())
        else:
            ordering = (CropListing.created_at.desc(), CropListing.id.desc())

        listings = db.session.scalars(
            select(CropListing)
            .where(*filters)
            .order_by(*ordering)
            .offset((page - 1) * per_page)
            .limit(per_page)
        ).all()
        pages = (total + per_page - 1) // per_page
        return _success(
            "Marketplace listings.",
            {
                "items": [_public_listing(item) for item in listings],
                "page": page,
                "per_page": per_page,
                "total": total,
                "pages": pages,
            },
        )
    except SQLAlchemyError:
        db.session.rollback()
        return _error("Marketplace listings are temporarily unavailable.", 503)


@marketplace_blueprint.get("/listings/<int:listing_id>")
@roles_required("BUYER")
def marketplace_listing_detail(listing_id: int):
    try:
        _expire_open_listings()
        row = db.session.execute(
            select(CropListing, User.full_name)
            .join(User, User.id == CropListing.farmer_id)
            .where(CropListing.id == listing_id)
        ).first()
        if row is None:
            return _error("Listing is unavailable for new bids.", 404)
        listing, farmer_name = row
        if (
            listing.status not in PUBLIC_STATUSES
            or listing.remaining_quantity <= 0
            or listing.expiry_time <= datetime.now(timezone.utc)
        ):
            return _error("Listing is unavailable for new bids.", 404)
        return _success("Marketplace listing.", {"listing": _public_listing(listing, farmer_name)})
    except SQLAlchemyError:
        db.session.rollback()
        return _error("Marketplace listing is temporarily unavailable.", 503)
