"""Persistence helpers for crop listing queries."""

from sqlalchemy import select

from ..extensions import db
from ..models import CropListing


def get_listing_by_id(listing_id: int) -> CropListing | None:
    return db.session.get(CropListing, listing_id)


def get_farmer_listings(farmer_id: int) -> list[CropListing]:
    statement = (
        select(CropListing)
        .where(CropListing.farmer_id == farmer_id)
        .order_by(CropListing.created_at.desc(), CropListing.id.desc())
    )
    return list(db.session.scalars(statement))
