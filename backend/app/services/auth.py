"""Small persistence helpers shared by authentication routes and CLI code."""

from sqlalchemy import select

from ..extensions import db
from ..models import User


def find_user_by_email(email: str) -> User | None:
    return db.session.scalar(select(User).where(User.email == email))


def find_user_by_phone(phone: str) -> User | None:
    return db.session.scalar(select(User).where(User.phone == phone))


def find_user_by_id(user_id: int) -> User | None:
    return db.session.get(User, user_id)
