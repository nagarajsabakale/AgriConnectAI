"""Health and database connectivity endpoint."""

import logging

from flask import current_app, jsonify
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from ..extensions import db
from . import api_blueprint

logger = logging.getLogger(__name__)


@api_blueprint.get("/health")
def health_check():
    """Report API status and verify the configured database with SELECT 1."""
    if not current_app.config.get("SQLALCHEMY_DATABASE_URI"):
        return jsonify(
            status="error",
            application="AgriConnect AI",
            api="running",
            database="unavailable",
        ), 503

    try:
        db.session.execute(text("SELECT 1"))
    except SQLAlchemyError:
        # Do not log exception details: driver errors may contain connection data.
        logger.warning("Database health check failed.")
        return jsonify(
            status="error",
            application="AgriConnect AI",
            api="running",
            database="unavailable",
        ), 503

    return jsonify(
        status="success",
        application="AgriConnect AI",
        api="running",
        database="connected",
    ), 200
