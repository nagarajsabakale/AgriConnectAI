"""API blueprints."""

from flask import Blueprint

api_blueprint = Blueprint("api", __name__)

from . import health  # noqa: E402,F401
