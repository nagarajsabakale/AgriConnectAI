"""Farmer crop listing management endpoints."""

import re
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from flask import Blueprint, current_app, g, jsonify, request, send_from_directory, url_for
from sqlalchemy.exc import SQLAlchemyError

from ..extensions import db
from ..models import CropListing
from ..services.listings import get_farmer_listings, get_listing_by_id
from ..services.rewards import RewardError, award_once
from ..rewards_policy import REWARD_POLICY
from .auth import roles_required

listings_blueprint = Blueprint("listings", __name__)
QUANTITY_UNITS = {"kg", "g", "quintal", "ton", "piece"}
EDITABLE_FIELDS = {
    "crop_name", "variety", "description", "total_quantity", "quantity_unit",
    "quality_grade", "harvest_date", "expected_price", "minimum_price",
    "location", "expiry_time",
}
SERVER_MANAGED_FIELDS = {
    "id", "farmer_id", "accepted_quantity", "remaining_quantity", "status",
    "created_at", "updated_at", "image_filename",
}
IMAGE_TYPES = {
    ".jpg": ("jpeg", ".jpg"),
    ".jpeg": ("jpeg", ".jpg"),
    ".png": ("png", ".png"),
    ".webp": ("webp", ".webp"),
}
GENERATED_IMAGE_PATTERN = re.compile(r"^[0-9a-f]{32}\.(jpg|png|webp)$")


class ListingInputError(ValueError):
    pass


def _error(message: str, status: int):
    return jsonify(status="error", message=message), status


def _success(message: str, data, status: int = 200):
    return jsonify(status="success", message=message, data=data), status


def _read_fields() -> dict:
    if request.is_json:
        body = request.get_json(silent=True)
        if isinstance(body, dict):
            return body
        raise ListingInputError("A JSON object is required.")
    if request.mimetype in {"multipart/form-data", "application/x-www-form-urlencoded"}:
        return request.form.to_dict()
    raise ListingInputError("Send listing fields as JSON or multipart form data.")


def _parse_decimal(value, label: str, places: int, integer_digits: int) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise ListingInputError(f"{label} must be a positive number.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, AttributeError):
        raise ListingInputError(f"{label} must be a positive number.") from None
    if not number.is_finite() or number <= 0:
        raise ListingInputError(f"{label} must be a positive number.")
    if max(0, -number.normalize().as_tuple().exponent) > places:
        raise ListingInputError(f"{label} supports at most {places} decimal places.")
    if number.adjusted() >= integer_digits:
        raise ListingInputError(f"{label} is too large.")
    return number


def _parse_date(value) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        raise ListingInputError("harvest_date must use YYYY-MM-DD format.")
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise ListingInputError("harvest_date must use YYYY-MM-DD format.") from None


def _optional_text(value, field: str, maximum: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ListingInputError(f"{field} must be text.")
    result = value.strip() or None
    if result is not None and len(result) > maximum:
        raise ListingInputError(f"{field} must be at most {maximum} characters.")
    return result


def _parse_expiry(value) -> datetime:
    if isinstance(value, datetime):
        expiry = value
    elif isinstance(value, str) and value.strip():
        raw = value.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            expiry = datetime.fromisoformat(raw)
        except ValueError:
            raise ListingInputError("expiry_time must be an ISO 8601 datetime.") from None
    else:
        raise ListingInputError("expiry_time is required and must include a timezone.")
    if expiry.tzinfo is None or expiry.utcoffset() is None:
        raise ListingInputError("expiry_time must include a timezone, such as +05:30 or Z.")
    expiry = expiry.astimezone(timezone.utc)
    if expiry <= datetime.now(timezone.utc):
        raise ListingInputError("expiry_time must be in the future.")
    return expiry


def _validate_fields(payload: dict, existing: CropListing | None = None) -> dict:
    unknown = set(payload) - EDITABLE_FIELDS - SERVER_MANAGED_FIELDS
    if unknown:
        raise ListingInputError(f"Unsupported listing field: {sorted(unknown)[0]}.")
    forbidden = set(payload) & SERVER_MANAGED_FIELDS
    if forbidden:
        raise ListingInputError(f"These fields are managed by the server: {', '.join(sorted(forbidden))}.")

    def value(field, default=None):
        if field in payload:
            return payload[field]
        return getattr(existing, field) if existing is not None else default

    crop_name_value = value("crop_name")
    crop_name = crop_name_value.strip() if isinstance(crop_name_value, str) else ""
    if not crop_name or len(crop_name) > 100:
        raise ListingInputError("crop_name is required and must be at most 100 characters.")

    quantity = _parse_decimal(value("total_quantity"), "total_quantity", 3, 11)
    expected_price = _parse_decimal(value("expected_price"), "expected_price", 2, 10)
    minimum_price = _parse_decimal(value("minimum_price"), "minimum_price", 2, 10)
    if minimum_price > expected_price:
        raise ListingInputError("minimum_price must not exceed expected_price.")

    unit_value = value("quantity_unit")
    unit = unit_value.strip().lower() if isinstance(unit_value, str) else ""
    if unit not in QUANTITY_UNITS:
        raise ListingInputError("quantity_unit must be kg, g, quintal, ton, or piece.")

    location_value = value("location")
    location = location_value.strip() if isinstance(location_value, str) else ""
    if not location or len(location) > 160:
        raise ListingInputError("location is required and must be at most 160 characters.")

    variety = _optional_text(value("variety"), "variety", 100)
    description = _optional_text(value("description"), "description", 5000)
    quality_grade = _optional_text(value("quality_grade"), "quality_grade", 40)

    harvest_date = _parse_date(value("harvest_date"))
    expiry = _parse_expiry(value("expiry_time"))
    return {
        "crop_name": crop_name,
        "variety": variety,
        "description": description,
        "total_quantity": quantity,
        "quantity_unit": unit,
        "quality_grade": quality_grade,
        "harvest_date": harvest_date,
        "expected_price": expected_price,
        "minimum_price": minimum_price,
        "location": location,
        "expiry_time": expiry,
    }


def _image_bytes_match(data: bytes, kind: str) -> bool:
    if kind == "jpeg":
        return len(data) >= 4 and data.startswith(b"\xff\xd8\xff")
    if kind == "png":
        return (
            len(data) >= 24
            and data.startswith(b"\x89PNG\r\n\x1a\n")
            and data[12:16] == b"IHDR"
            and int.from_bytes(data[16:20], "big") > 0
            and int.from_bytes(data[20:24], "big") > 0
        )
    if kind == "webp":
        return len(data) >= 16 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    return False


def _save_uploaded_image(upload) -> str | None:
    if upload is None or not upload.filename:
        return None
    suffix = Path(upload.filename).suffix.lower()
    image_type = IMAGE_TYPES.get(suffix)
    if image_type is None:
        raise ListingInputError("Image must be a JPEG, PNG, or WEBP file.")
    kind, generated_suffix = image_type
    data = upload.stream.read(32)
    upload.stream.seek(0)
    if not _image_bytes_match(data, kind):
        raise ListingInputError("Image content does not match its supported file type.")

    filename = f"{uuid.uuid4().hex}{generated_suffix}"
    upload_dir = Path(current_app.config["UPLOAD_FOLDER"])
    upload_dir.mkdir(parents=True, exist_ok=True)
    upload.save(upload_dir / filename)
    return filename


def _remove_uploaded_image(filename: str | None) -> None:
    if filename and GENERATED_IMAGE_PATTERN.fullmatch(filename):
        path = Path(current_app.config["UPLOAD_FOLDER"]) / filename
        try:
            path.unlink(missing_ok=True)
        except OSError:
            current_app.logger.warning("Could not remove an unused crop image file.")


def _listing_json(listing: CropListing) -> dict:
    return {
        "id": listing.id,
        "farmer_id": listing.farmer_id,
        "crop_name": listing.crop_name,
        "variety": listing.variety,
        "description": listing.description,
        "image_filename": listing.image_filename,
        "image_url": url_for("listings.listing_image", filename=listing.image_filename)
        if listing.image_filename else None,
        "total_quantity": str(listing.total_quantity),
        "accepted_quantity": str(listing.accepted_quantity),
        "remaining_quantity": str(listing.remaining_quantity),
        "quantity_unit": listing.quantity_unit,
        "quality_grade": listing.quality_grade,
        "harvest_date": listing.harvest_date.isoformat() if listing.harvest_date else None,
        "expected_price": str(listing.expected_price),
        "minimum_price": str(listing.minimum_price),
        "location": listing.location,
        "status": listing.status,
        "expiry_time": listing.expiry_time.isoformat(),
        "created_at": listing.created_at.isoformat() if listing.created_at else None,
        "updated_at": listing.updated_at.isoformat() if listing.updated_at else None,
    }


def _refresh_expiry(listing: CropListing) -> bool:
    expiry = listing.expiry_time
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    if listing.status not in {"OPEN", "PARTIALLY_SOLD"} or expiry > datetime.now(timezone.utc):
        return False
    if listing.remaining_quantity == 0:
        listing.status = "SOLD_OUT"
    else:
        listing.status = "EXPIRED"
    return True


def _commit_changes() -> bool:
    try:
        db.session.commit()
        return True
    except SQLAlchemyError:
        db.session.rollback()
        return False


@listings_blueprint.post("")
@roles_required("FARMER")
def create_listing():
    uploaded_name = None
    try:
        payload = _read_fields()
        values = _validate_fields(payload)
        uploaded_name = _save_uploaded_image(request.files.get("image"))
    except ListingInputError as exc:
        return _error(str(exc), 400)
    except OSError:
        return _error("The crop image could not be stored.", 500)

    listing = CropListing(
        farmer_id=g.current_user.id,
        accepted_quantity=Decimal("0.000"),
        remaining_quantity=values["total_quantity"],
        status="OPEN",
        image_filename=uploaded_name,
        **values,
    )
    try:
        db.session.add(listing)
        db.session.flush()
        reward = next(rule for rule in REWARD_POLICY if rule["key"] == "farmer_first_listing")
        award_once(
            user_id=g.current_user.id,
            points=reward["points"],
            reason="First valid crop listing created",
            idempotency_key=f"farmer:first_listing:{g.current_user.id}",
            reference_type="listing",
            reference_id=listing.id,
        )
        db.session.commit()
    except (SQLAlchemyError, RewardError):
        db.session.rollback()
        _remove_uploaded_image(uploaded_name)
        return _error("The crop listing could not be created. Please try again.", 500)
    return _success("Crop listing created successfully.", {"listing": _listing_json(listing)}, 201)


@listings_blueprint.get("/my")
@roles_required("FARMER")
def my_listings():
    try:
        listings = get_farmer_listings(g.current_user.id)
        changed = False
        for listing in listings:
            changed = _refresh_expiry(listing) or changed
        if changed and not _commit_changes():
            return _error("Listings could not be retrieved. Please try again.", 500)
        return _success("Your crop listings.", {"listings": [_listing_json(item) for item in listings]})
    except SQLAlchemyError:
        db.session.rollback()
        return _error("Listings could not be retrieved. Please try again.", 500)


@listings_blueprint.get("/images/<filename>")
def listing_image(filename: str):
    if not GENERATED_IMAGE_PATTERN.fullmatch(filename):
        return _error("Image not found.", 404)
    return send_from_directory(current_app.config["UPLOAD_FOLDER"], filename, conditional=True)


@listings_blueprint.get("/<int:listing_id>")
@roles_required()
def get_listing(listing_id: int):
    try:
        listing = get_listing_by_id(listing_id)
        if listing is None:
            return _error("Crop listing not found.", 404)
        if _refresh_expiry(listing) and not _commit_changes():
            return _error("Crop listing could not be retrieved. Please try again.", 500)
        return _success("Crop listing.", {"listing": _listing_json(listing)})
    except SQLAlchemyError:
        db.session.rollback()
        return _error("Crop listing could not be retrieved. Please try again.", 500)


def _owned_listing(listing_id: int):
    listing = get_listing_by_id(listing_id)
    if listing is None or listing.farmer_id != g.current_user.id:
        return None, _error("Crop listing not found.", 404)
    if _refresh_expiry(listing) and not _commit_changes():
        return None, _error("Crop listing could not be updated. Please try again.", 500)
    if listing.status != "OPEN":
        return None, _error("Only OPEN listings can be changed.", 409)
    if listing.accepted_quantity != 0:
        return None, _error("Listings with accepted quantities cannot be changed.", 409)
    return listing, None


@listings_blueprint.put("/<int:listing_id>")
@roles_required("FARMER")
def update_listing(listing_id: int):
    new_image = None
    remove_image = False
    try:
        listing, error = _owned_listing(listing_id)
        if error:
            return error
        payload = _read_fields()
        if "remove_image" in payload:
            raw_remove = payload.pop("remove_image")
            if isinstance(raw_remove, bool):
                remove_image = raw_remove
            elif isinstance(raw_remove, str) and raw_remove.strip().lower() in {"true", "1", "false", "0"}:
                remove_image = raw_remove.strip().lower() in {"true", "1"}
            else:
                raise ListingInputError("remove_image must be true or false.")
        uploaded_file = request.files.get("image")
        has_upload = bool(uploaded_file and uploaded_file.filename)
        if remove_image and has_upload:
            raise ListingInputError("Choose either a replacement image or image removal, not both.")
        if not (set(payload) & EDITABLE_FIELDS) and not has_upload and not remove_image:
            return _error("Provide at least one listing field to update.", 400)
        values = _validate_fields(payload, listing)
        new_image = _save_uploaded_image(uploaded_file)
    except ListingInputError as exc:
        return _error(str(exc), 400)
    except SQLAlchemyError:
        db.session.rollback()
        return _error("Crop listing could not be updated. Please try again.", 500)
    except OSError:
        return _error("The crop image could not be stored.", 500)

    old_image = listing.image_filename
    try:
        for field, value in values.items():
            setattr(listing, field, value)
        listing.remaining_quantity = values["total_quantity"]
        if new_image:
            listing.image_filename = new_image
        elif remove_image:
            listing.image_filename = None
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        _remove_uploaded_image(new_image)
        return _error("Crop listing could not be updated. Please try again.", 500)

    if (new_image or remove_image) and old_image:
        _remove_uploaded_image(old_image)
    return _success("Crop listing updated successfully.", {"listing": _listing_json(listing)})


@listings_blueprint.patch("/<int:listing_id>/cancel")
@roles_required("FARMER")
def cancel_listing(listing_id: int):
    try:
        listing, error = _owned_listing(listing_id)
        if error:
            return error
        listing.status = "CANCELLED"
        if not _commit_changes():
            return _error("Crop listing could not be cancelled. Please try again.", 500)
        return _success("Crop listing cancelled.", {"listing": _listing_json(listing)})
    except SQLAlchemyError:
        db.session.rollback()
        return _error("Crop listing could not be cancelled. Please try again.", 500)
