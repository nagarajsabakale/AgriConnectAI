"""Authenticated read-only reward ledger APIs."""

import logging

from flask import Blueprint, g, jsonify, request
from sqlalchemy import case, func, select
from sqlalchemy.exc import SQLAlchemyError

from ..extensions import db
from ..models import RewardTransaction
from ..services.rewards import balance_for, policy_for_user
from .auth import roles_required

rewards_blueprint = Blueprint("rewards", __name__)
logger = logging.getLogger(__name__)


def _success(message, data):
    return jsonify(status="success", message=message, data=data)


def _error(message, code):
    return jsonify(status="error", message=message), code


def _transaction_json(row):
    return {
        "id": row.id,
        "points": row.points,
        "transaction_type": row.transaction_type,
        "reason": row.reason,
        "reference_type": row.reference_type,
        "reference_id": row.reference_id,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


@rewards_blueprint.get("/summary")
@roles_required()
def summary():
    try:
        totals = db.session.execute(select(
            func.coalesce(func.sum(case((RewardTransaction.points > 0, RewardTransaction.points), else_=0)), 0),
            func.coalesce(func.sum(case((RewardTransaction.points < 0, -RewardTransaction.points), else_=0)), 0),
        ).where(RewardTransaction.user_id == g.current_user.id)).one()
        recent = db.session.scalars(select(RewardTransaction).where(
            RewardTransaction.user_id == g.current_user.id
        ).order_by(RewardTransaction.created_at.desc(), RewardTransaction.id.desc()).limit(5)).all()
        earned, redeemed = int(totals[0]), int(totals[1])
        return _success("Your reward summary.", {
            "balance": earned - redeemed,
            "total_earned": earned,
            "total_redeemed": redeemed,
            "recent_activity": [_transaction_json(row) for row in recent],
        })
    except SQLAlchemyError:
        db.session.rollback()
        logger.warning("Rewards summary query failed.")
        return _error("Reward information is temporarily unavailable.", 503)


@rewards_blueprint.get("/transactions")
@roles_required()
def transactions():
    try:
        page = int(request.args.get("page", "1"))
        per_page = int(request.args.get("per_page", "20"))
        if page < 1 or per_page < 1 or per_page > 100:
            raise ValueError
    except (TypeError, ValueError):
        return _error("page must be positive and per_page must be between 1 and 100.", 400)
    try:
        base = select(RewardTransaction).where(RewardTransaction.user_id == g.current_user.id)
        total = db.session.scalar(select(func.count()).select_from(base.subquery())) or 0
        rows = db.session.scalars(base.order_by(
            RewardTransaction.created_at.desc(), RewardTransaction.id.desc()
        ).offset((page - 1) * per_page).limit(per_page)).all()
        return _success("Your reward transactions.", {
            "items": [_transaction_json(row) for row in rows], "page": page,
            "per_page": per_page, "total": total,
            "pages": (total + per_page - 1) // per_page,
        })
    except SQLAlchemyError:
        db.session.rollback()
        logger.warning("Rewards transaction query failed.")
        return _error("Reward history is temporarily unavailable.", 503)


@rewards_blueprint.get("/policy")
@roles_required()
def policy():
    return _success("Current reward earning policy.", {"activities": policy_for_user(g.current_user.role)})
