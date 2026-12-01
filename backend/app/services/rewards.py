"""Transactional reward ledger operations."""

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from ..extensions import db
from ..models import Bid, CropListing, RewardTransaction, TradeAllocation, User
from ..rewards_policy import REWARD_POLICY


class RewardError(ValueError):
    """A reward operation cannot be completed safely."""


def balance_for(user_id: int) -> int:
    return int(db.session.scalar(
        select(func.coalesce(func.sum(RewardTransaction.points), 0)).where(
            RewardTransaction.user_id == user_id
        )
    ) or 0)


def _validate_reference(user_id: int, reference_type: str | None, reference_id: int | None) -> None:
    if reference_type is None and reference_id is None:
        return
    if reference_type not in {"listing", "bid", "allocation"} or not isinstance(reference_id, int):
        raise RewardError("Invalid reward reference.")
    model = {"listing": CropListing, "bid": Bid, "allocation": TradeAllocation}[reference_type]
    entity = db.session.get(model, reference_id)
    if entity is None:
        raise RewardError("Reward reference does not exist.")
    if reference_type == "listing" and entity.farmer_id != user_id:
        raise RewardError("Reward reference does not belong to this user.")
    if reference_type == "bid" and entity.buyer_id != user_id:
        raise RewardError("Reward reference does not belong to this user.")
    if reference_type == "allocation" and user_id not in {entity.farmer_id, entity.buyer_id}:
        raise RewardError("Reward reference does not belong to this user.")


def _insert_once(*, user_id: int, points: int, transaction_type: str, reason: str,
                 idempotency_key: str, reference_type: str | None = None,
                 reference_id: int | None = None) -> bool:
    if isinstance(points, bool) or not isinstance(points, int) or points <= 0:
        raise RewardError("Points must be a positive integer.")
    if transaction_type not in {"EARN", "REDEEM"}:
        raise RewardError("Invalid reward transaction type.")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 240:
        raise RewardError("A valid transaction reason is required.")
    if not isinstance(idempotency_key, str) or not idempotency_key or len(idempotency_key) > 160:
        raise RewardError("A valid idempotency key is required.")
    _validate_reference(user_id, reference_type, reference_id)

    values = dict(user_id=user_id, points=points if transaction_type == "EARN" else -points,
                  transaction_type=transaction_type, reason=reason.strip(),
                  reference_type=reference_type, reference_id=reference_id,
                  idempotency_key=idempotency_key)
    dialect = db.session.get_bind().dialect.name
    if dialect == "postgresql":
        statement = pg_insert(RewardTransaction).values(**values).on_conflict_do_nothing(
            index_elements=[RewardTransaction.idempotency_key]
        ).returning(RewardTransaction.id)
    elif dialect == "sqlite":
        statement = sqlite_insert(RewardTransaction).values(**values).on_conflict_do_nothing(
            index_elements=[RewardTransaction.idempotency_key]
        ).returning(RewardTransaction.id)
    else:
        if db.session.scalar(select(RewardTransaction.id).where(
            RewardTransaction.idempotency_key == idempotency_key
        )) is not None:
            return False
        statement = RewardTransaction.__table__.insert().values(**values)
    return db.session.execute(statement).scalar_one_or_none() is not None


def award_once(*, user_id: int, points: int, reason: str, idempotency_key: str,
               reference_type: str | None = None, reference_id: int | None = None) -> bool:
    """Serialize per-user first-event awards and insert idempotently in caller transaction."""
    user = db.session.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None:
        raise RewardError("Reward user does not exist.")
    return _insert_once(user_id=user_id, points=points, transaction_type="EARN", reason=reason,
                        idempotency_key=idempotency_key, reference_type=reference_type,
                        reference_id=reference_id)


def redeem(*, user_id: int, points: int, reason: str, idempotency_key: str,
           reference_type: str | None = None, reference_id: int | None = None) -> int:
    """Internal debit primitive for future trusted workflows; no public route calls this."""
    user = db.session.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None:
        raise RewardError("Reward user does not exist.")
    if isinstance(points, bool) or not isinstance(points, int) or points <= 0:
        raise RewardError("Points must be a positive integer.")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 240:
        raise RewardError("A valid transaction reason is required.")
    prior = db.session.scalar(select(RewardTransaction).where(
        RewardTransaction.idempotency_key == idempotency_key
    ))
    if prior is not None:
        if (prior.user_id != user_id or prior.transaction_type != "REDEEM"
                or prior.points != -points or prior.reason != reason.strip()):
            raise RewardError("The idempotency key was already used for a different transaction.")
        return balance_for(user_id)
    if balance_for(user_id) < points:
        raise RewardError("Insufficient points balance.")
    _insert_once(user_id=user_id, points=points, transaction_type="REDEEM", reason=reason,
                 idempotency_key=idempotency_key, reference_type=reference_type,
                 reference_id=reference_id)
    return balance_for(user_id)


def policy_for_user(role: str) -> list[dict]:
    """Return public policy with role-appropriate status for each activity."""
    return [
        {key: value for key, value in rule.items() if key != "roles"} | {
            "enabled": rule["enabled"] and role in rule["roles"]
        }
        for rule in REWARD_POLICY
    ]
