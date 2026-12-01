"""Buyer bids, farmer decisions, and partial quantity allocations."""

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from flask import Blueprint, current_app, g, jsonify, request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from ..extensions import db
from ..models import Bid, BidHistory, CropListing, Payment, TradeAllocation, TradeAllocationEvent, User
from ..rewards_policy import REWARD_POLICY
from ..services.rewards import RewardError, award_once
from .auth import roles_required

bids_blueprint = Blueprint("bids", __name__)


def _success(message, data, status=200):
    return jsonify(status="success", message=message, data=data), status


def _error(message, status):
    return jsonify(status="error", message=message), status


def _body():
    value = request.get_json(silent=True)
    return value if request.is_json and isinstance(value, dict) else None


def _decimal(body, name, places, max_integer_digits):
    raw = body.get(name)
    if isinstance(raw, bool) or raw is None:
        raise ValueError(f"{name} must be a positive number.")
    try:
        value = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError, AttributeError):
        raise ValueError(f"{name} must be a positive number.") from None
    if not value.is_finite() or value <= 0:
        raise ValueError(f"{name} must be a positive number.")
    if max(0, -value.normalize().as_tuple().exponent) > places:
        raise ValueError(f"{name} supports at most {places} decimal places.")
    if value.adjusted() >= max_integer_digits:
        raise ValueError(f"{name} is too large.")
    return value


def _time(value):
    return value.isoformat() if value else None


def _active_highest(listing_id, excluding=None):
    query = select(func.max(Bid.bid_price)).where(
        Bid.listing_id == listing_id, Bid.status == "ACTIVE"
    )
    if excluding is not None:
        query = query.where(Bid.id != excluding)
    return db.session.scalar(query)


def _bid_detail(bid, listing=None, buyer=None, label=None, include_payment_status=False):
    result = {
        "id": bid.id,
        "listing_id": bid.listing_id,
        "bid_price": str(bid.bid_price),
        "requested_quantity": str(bid.requested_quantity),
        "offer_value": str((bid.bid_price * bid.requested_quantity).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )),
        "status": bid.status,
        "created_at": _time(bid.created_at),
        "updated_at": _time(bid.updated_at),
    }
    if listing is not None:
        result.update({"crop_name": listing.crop_name, "quantity_unit": listing.quantity_unit,
                       "remaining_quantity": str(listing.remaining_quantity),
                       "listing_status": listing.status})
    if buyer is not None:
        result["buyer"] = {"full_name": buyer.full_name, "email": buyer.email, "phone": buyer.phone}
    if label is not None:
        result["anonymous_buyer"] = label
    result["history"] = [{
        "previous_price": str(item.previous_price), "revised_price": str(item.revised_price),
        "previous_quantity": str(item.previous_quantity), "revised_quantity": str(item.revised_quantity),
        "created_at": _time(item.created_at),
    } for item in sorted(bid.history, key=lambda row: (row.created_at, row.id))]
    if bid.allocation is not None:
        allocation = {
            "id": bid.allocation.id,
            "accepted_quantity": str(bid.allocation.accepted_quantity),
            "price_per_unit": str(bid.allocation.price_per_unit),
            "total_amount": str(bid.allocation.total_amount),
            "status": bid.allocation.status,
            "created_at": _time(bid.allocation.created_at),
        }
        if bid.allocation.status == "CANCELLED":
            cancelled = next((event for event in sorted(
                bid.allocation.events, key=lambda row: (row.created_at, row.id), reverse=True
            ) if event.event_type == "CANCELLED"), None)
            if cancelled is not None:
                allocation.update({
                    "cancelled_at": _time(cancelled.created_at),
                    "cancellation_reason": cancelled.reason,
                    "remaining_quantity_after": str(cancelled.remaining_quantity_after),
                })
        if include_payment_status:
            payment = db.session.scalar(select(Payment.status).where(
                Payment.allocation_id == bid.allocation.id
            ))
            allocation["payment_status"] = payment
        result["allocation"] = allocation
    return result


def _locked_listing(listing_id):
    return db.session.scalar(select(CropListing).where(CropListing.id == listing_id).with_for_update())


def _find_bid(bid_id):
    return db.session.scalar(select(Bid).where(Bid.id == bid_id))


def _set_bid_status(bid_id, status):
    bid = _find_bid(bid_id)
    if bid is None:
        return None
    bid.status = status
    db.session.commit()
    return bid


@bids_blueprint.post("")
@roles_required("BUYER")
def create_bid():
    body = _body()
    if body is None:
        return _error("A JSON object is required.", 400)
    try:
        listing_id = int(body.get("listing_id"))
        if listing_id < 1:
            raise ValueError
    except (TypeError, ValueError):
        return _error("listing_id must be a positive integer.", 400)
    try:
        price = _decimal(body, "bid_price", 2, 10)
        quantity = _decimal(body, "requested_quantity", 3, 11)
    except ValueError as exc:
        return _error(str(exc), 400)
    try:
        listing = _locked_listing(listing_id)
        now = datetime.now(timezone.utc)
        if listing is None:
            db.session.rollback()
            return _error("Listing was not found.", 404)
        if listing.farmer_id == g.current_user.id:
            db.session.rollback()
            return _error("You cannot bid on your own listing.", 403)
        if listing.status not in {"OPEN", "PARTIALLY_SOLD"} or listing.remaining_quantity <= 0 or listing.expiry_time <= now:
            db.session.rollback()
            return _error("This listing is no longer accepting bids.", 409)
        if quantity > listing.remaining_quantity:
            db.session.rollback()
            return _error("requested_quantity exceeds the current remaining quantity.", 400)
        existing = db.session.scalar(select(Bid).where(
            Bid.listing_id == listing.id, Bid.buyer_id == g.current_user.id, Bid.status == "ACTIVE"
        ))
        if existing:
            db.session.rollback()
            return _error("You already have an active bid. Revise that bid instead.", 409)
        highest = _active_highest(listing.id)
        increment = Decimal(current_app.config.get("BID_MIN_INCREMENT", "1.00"))
        floor = listing.minimum_price if highest is None else highest + increment
        if price < floor:
            db.session.rollback()
            return _error(f"bid_price must be at least ₹{floor} per unit.", 400)
        bid = Bid(listing_id=listing.id, buyer_id=g.current_user.id, bid_price=price,
                  requested_quantity=quantity, status="ACTIVE")
        db.session.add(bid)
        db.session.flush()
        reward = next(rule for rule in REWARD_POLICY if rule["key"] == "buyer_first_bid")
        award_once(user_id=g.current_user.id, points=reward["points"],
                   reason="First valid bid placed",
                   idempotency_key=f"buyer:first_bid:{g.current_user.id}",
                   reference_type="bid", reference_id=bid.id)
        db.session.commit()
        return _success("Bid placed successfully.", {"bid": _bid_detail(bid, listing)}, 201)
    except IntegrityError:
        db.session.rollback()
        return _error("An active bid already exists for this listing.", 409)
    except (SQLAlchemyError, RewardError):
        db.session.rollback()
        return _error("The bid could not be placed. Please try again.", 503)


@bids_blueprint.get("/listing/<int:listing_id>")
@roles_required("BUYER")
def listing_bids(listing_id):
    try:
        rows = db.session.execute(select(Bid).where(Bid.listing_id == listing_id)
                                  .order_by(Bid.created_at, Bid.id)).scalars().all()
        labels = {}
        result = []
        for bid in rows:
            labels.setdefault(bid.buyer_id, f"Buyer {len(labels) + 1}")
            result.append(_bid_detail(bid, label=labels[bid.buyer_id]))
        return _success("Listing bids.", {"bids": result, "highest_active_price": str(max(
            (bid.bid_price for bid in rows if bid.status == "ACTIVE"), default=Decimal("0")
        ))})
    except SQLAlchemyError:
        db.session.rollback()
        return _error("Bids are temporarily unavailable.", 503)


@bids_blueprint.get("/buyer")
@roles_required("BUYER")
def buyer_bids():
    try:
        rows = db.session.execute(select(Bid, CropListing).join(CropListing)
                                  .where(Bid.buyer_id == g.current_user.id)
                                  .order_by(Bid.created_at.desc(), Bid.id.desc())).all()
        return _success("Your bids.", {"bids": [
            _bid_detail(bid, listing, include_payment_status=True) for bid, listing in rows
        ]})
    except SQLAlchemyError:
        db.session.rollback()
        return _error("Your bids are temporarily unavailable.", 503)


@bids_blueprint.get("/farmer")
@roles_required("FARMER")
def farmer_bids():
    try:
        rows = db.session.execute(select(Bid, CropListing, User)
                                  .join(CropListing, Bid.listing_id == CropListing.id)
                                  .join(User, Bid.buyer_id == User.id)
                                  .where(CropListing.farmer_id == g.current_user.id)
                                  .order_by(Bid.created_at.desc(), Bid.id.desc())).all()
        return _success("Bids on your listings.", {
            "bids": [_bid_detail(bid, listing, buyer, include_payment_status=True)
                     for bid, listing, buyer in rows]
        })
    except SQLAlchemyError:
        db.session.rollback()
        return _error("Received bids are temporarily unavailable.", 503)


@bids_blueprint.put("/<int:bid_id>")
@roles_required("BUYER")
def revise_bid(bid_id):
    body = _body()
    if body is None:
        return _error("A JSON object is required.", 400)
    try:
        price = _decimal(body, "bid_price", 2, 10)
        quantity = _decimal(body, "requested_quantity", 3, 11)
    except ValueError as exc:
        return _error(str(exc), 400)
    try:
        initial = _find_bid(bid_id)
        if initial is None or initial.buyer_id != g.current_user.id:
            db.session.rollback()
            return _error("Bid was not found.", 404)
        listing = _locked_listing(initial.listing_id)
        bid = db.session.scalar(select(Bid).where(Bid.id == bid_id).with_for_update())
        if bid is None or bid.buyer_id != g.current_user.id:
            db.session.rollback()
            return _error("Bid was not found.", 404)
        if bid.status != "ACTIVE":
            db.session.rollback()
            return _error("Only active bids can be revised.", 409)
        if listing.status not in {"OPEN", "PARTIALLY_SOLD"} or listing.expiry_time <= datetime.now(timezone.utc) or listing.remaining_quantity <= 0:
            db.session.rollback()
            return _error("This listing no longer accepts bid revisions.", 409)
        if quantity > listing.remaining_quantity:
            db.session.rollback()
            return _error("requested_quantity exceeds the current remaining quantity.", 400)
        highest = _active_highest(listing.id, excluding=bid.id)
        increment = Decimal(current_app.config.get("BID_MIN_INCREMENT", "1.00"))
        floor = listing.minimum_price if highest is None else highest + increment
        if price < floor:
            db.session.rollback()
            return _error(f"bid_price must be at least ₹{floor} per unit.", 400)
        db.session.add(BidHistory(bid_id=bid.id, previous_price=bid.bid_price, revised_price=price,
                                  previous_quantity=bid.requested_quantity, revised_quantity=quantity))
        bid.bid_price, bid.requested_quantity = price, quantity
        db.session.commit()
        return _success("Bid revised successfully.", {"bid": _bid_detail(bid, listing)})
    except SQLAlchemyError:
        db.session.rollback()
        return _error("The bid could not be revised. Please try again.", 503)


@bids_blueprint.patch("/<int:bid_id>/withdraw")
@roles_required("BUYER")
def withdraw_bid(bid_id):
    try:
        initial = _find_bid(bid_id)
        if initial is None or initial.buyer_id != g.current_user.id:
            db.session.rollback()
            return _error("Bid was not found.", 404)
        _locked_listing(initial.listing_id)
        bid = db.session.scalar(select(Bid).where(Bid.id == bid_id).with_for_update())
        if bid is None or bid.buyer_id != g.current_user.id:
            db.session.rollback()
            return _error("Bid was not found.", 404)
        if bid.status != "ACTIVE":
            db.session.rollback()
            return _error("Only active bids can be withdrawn.", 409)
        bid.status = "WITHDRAWN"
        db.session.commit()
        return _success("Bid withdrawn.", {"bid": _bid_detail(bid)})
    except SQLAlchemyError:
        db.session.rollback()
        return _error("The bid could not be withdrawn. Please try again.", 503)


@bids_blueprint.patch("/<int:bid_id>/accept")
@roles_required("FARMER")
def accept_bid(bid_id):
    body = _body()
    if (body is None or body.get("confirmed") is not True
            or not isinstance(body.get("confirmed_bid_price"), str)
            or not isinstance(body.get("confirmed_quantity"), str)):
        return _error("Explicit confirmation of the displayed bid price and quantity is required.", 400)
    try:
        initial = _find_bid(bid_id)
        if initial is None:
            db.session.rollback()
            return _error("Bid was not found.", 404)
        listing = _locked_listing(initial.listing_id)
        bid = db.session.scalar(select(Bid).where(Bid.id == bid_id).with_for_update())
        if bid is None:
            db.session.rollback()
            return _error("Bid was not found.", 404)
        if listing.farmer_id != g.current_user.id:
            db.session.rollback()
            return _error("You cannot decide bids on another farmer's listing.", 403)
        if bid.status != "ACTIVE":
            db.session.rollback()
            return _error("This bid is no longer active.", 409)
        if (body["confirmed_bid_price"] != str(bid.bid_price)
                or body["confirmed_quantity"] != str(bid.requested_quantity)):
            db.session.rollback()
            return _error("This bid changed after it was displayed. Review the updated terms and confirm again.", 409)
        if listing.status in {"CANCELLED", "SOLD_OUT"}:
            db.session.rollback()
            return _error("This listing cannot accept another allocation.", 409)
        quantity = bid.requested_quantity
        if quantity > listing.remaining_quantity:
            db.session.rollback()
            return _error("The remaining quantity is below this bid. Ask the buyer to revise it.", 409)
        listing.accepted_quantity += quantity
        listing.remaining_quantity -= quantity
        if listing.remaining_quantity == 0:
            listing.status = "SOLD_OUT"
        elif listing.expiry_time <= datetime.now(timezone.utc) or listing.status == "EXPIRED":
            listing.status = "EXPIRED"
        else:
            listing.status = "PARTIALLY_SOLD"
        bid.status = "ACCEPTED"
        total = (bid.bid_price * quantity).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        allocation = TradeAllocation(listing_id=listing.id, bid_id=bid.id, buyer_id=bid.buyer_id,
                                     farmer_id=listing.farmer_id, accepted_quantity=quantity,
                                     price_per_unit=bid.bid_price, total_amount=total, status="ACTIVE")
        db.session.add(allocation)
        db.session.flush()
        reward = next(rule for rule in REWARD_POLICY if rule["key"] == "farmer_first_allocation")
        award_once(user_id=listing.farmer_id, points=reward["points"],
                   reason="First trade allocation accepted",
                   idempotency_key=f"farmer:first_allocation:{listing.farmer_id}",
                   reference_type="allocation", reference_id=allocation.id)
        db.session.commit()
        return _success("Bid accepted and quantity allocated.", {
            "bid": _bid_detail(bid, listing), "allocation": {
                "id": allocation.id, "status": allocation.status,
                "accepted_quantity": str(quantity), "quantity_unit": listing.quantity_unit,
                "price_per_unit": str(bid.bid_price), "total_amount": str(total),
                "remaining_quantity": str(listing.remaining_quantity),
            }
        })
    except IntegrityError:
        db.session.rollback()
        return _error("This bid has already been allocated.", 409)
    except (SQLAlchemyError, RewardError):
        db.session.rollback()
        return _error("The bid could not be accepted. Please try again.", 503)


@bids_blueprint.patch("/allocations/<int:allocation_id>/cancel")
@roles_required("FARMER")
def cancel_allocation(allocation_id):
    body = _body()
    if body is None or body.get("confirmed") is not True:
        return _error("Explicit confirmation is required before cancelling this allocation.", 400)
    reason = body.get("reason")
    if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 500:
        return _error("A cancellation reason of 1 to 500 characters is required.", 400)
    try:
        initial = db.session.get(TradeAllocation, allocation_id)
        if initial is None:
            db.session.rollback()
            return _error("Trade allocation was not found.", 404)
        if initial.farmer_id != g.current_user.id:
            db.session.rollback()
            return _error("Trade allocation was not found.", 404)

        allocation = db.session.scalar(select(TradeAllocation).where(
            TradeAllocation.id == allocation_id
        ).with_for_update())
        if allocation is None or allocation.farmer_id != g.current_user.id:
            db.session.rollback()
            return _error("Trade allocation was not found.", 404)
        listing = _locked_listing(allocation.listing_id)
        bid = db.session.scalar(select(Bid).where(Bid.id == allocation.bid_id).with_for_update())
        if listing is None or bid is None or bid.listing_id != listing.id:
            db.session.rollback()
            return _error("Trade allocation could not be verified.", 409)
        if allocation.status != "ACTIVE" or bid.status != "ACCEPTED":
            db.session.rollback()
            return _error("This allocation has already been cancelled or is not active.", 409)

        # Payment initiation takes this same allocation row lock before inserting
        # Payment. Any existing payment means checkout was attempted and must not
        # be reconciled by silently releasing the allocated inventory.
        payment_exists = db.session.scalar(select(Payment.id).where(
            Payment.allocation_id == allocation.id
        ).with_for_update())
        if payment_exists is not None:
            db.session.rollback()
            return _error(
                "A payment attempt exists for this allocation. It cannot be cancelled here; use a controlled payment resolution workflow.",
                409,
            )

        quantity = Decimal(allocation.accepted_quantity)
        if (quantity <= 0 or Decimal(listing.accepted_quantity) < quantity
                or Decimal(listing.remaining_quantity) + quantity > Decimal(listing.total_quantity)):
            db.session.rollback()
            return _error("Inventory no longer matches this allocation; cancellation was not applied.", 409)

        listing.accepted_quantity -= quantity
        listing.remaining_quantity += quantity
        now = datetime.now(timezone.utc)
        if listing.remaining_quantity == 0:
            listing.status = "SOLD_OUT"
        elif listing.expiry_time <= now:
            listing.status = "EXPIRED"
        elif listing.accepted_quantity > 0:
            listing.status = "PARTIALLY_SOLD"
        else:
            listing.status = "OPEN"
        allocation.status = "CANCELLED"
        bid.status = "CANCELLED"
        event = TradeAllocationEvent(
            allocation_id=allocation.id,
            actor_id=g.current_user.id,
            event_type="CANCELLED",
            reason=reason.strip(),
            accepted_quantity=quantity,
            remaining_quantity_after=listing.remaining_quantity,
        )
        db.session.add(event)
        db.session.commit()
        return _success("Allocation cancelled and quantity restored.", {
            "bid": _bid_detail(bid, listing, include_payment_status=True),
            "allocation": {
                "id": allocation.id,
                "status": allocation.status,
                "accepted_quantity": str(quantity),
                "remaining_quantity": str(listing.remaining_quantity),
                "listing_status": listing.status,
                "payment_status": None,
                "cancelled_at": _time(event.created_at),
                "reason": event.reason,
            },
        })
    except IntegrityError:
        db.session.rollback()
        return _error("This allocation has already been cancelled.", 409)
    except SQLAlchemyError:
        db.session.rollback()
        return _error("The allocation could not be cancelled. Please try again.", 503)


@bids_blueprint.patch("/<int:bid_id>/reject")
@roles_required("FARMER")
def reject_bid(bid_id):
    try:
        initial = _find_bid(bid_id)
        if initial is None:
            db.session.rollback()
            return _error("Bid was not found.", 404)
        listing = _locked_listing(initial.listing_id)
        bid = db.session.scalar(select(Bid).where(Bid.id == bid_id).with_for_update())
        if listing.farmer_id != g.current_user.id:
            db.session.rollback()
            return _error("You cannot decide bids on another farmer's listing.", 403)
        if bid.status != "ACTIVE":
            db.session.rollback()
            return _error("This bid is no longer active.", 409)
        bid.status = "REJECTED"
        db.session.commit()
        return _success("Bid rejected.", {"bid": _bid_detail(bid, listing)})
    except SQLAlchemyError:
        db.session.rollback()
        return _error("The bid could not be rejected. Please try again.", 503)
