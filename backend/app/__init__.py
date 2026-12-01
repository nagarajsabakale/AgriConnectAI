"""Flask application factory for AgriConnect AI."""

from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, jsonify, request
from werkzeug.exceptions import RequestEntityTooLarge

from .config import get_config
from .extensions import db, jwt, migrate


def create_app(config_name: str = "development", test_config: dict | None = None) -> Flask:
    """Create and configure the Flask application."""
    project_root = Path(__file__).resolve().parents[2]
    load_dotenv(project_root / ".env")

    app = Flask(__name__)
    if config_name not in {"development", "testing", "production"}:
        config_name = "development"
    app.config.update(get_config(config_name))
    if test_config:
        app.config.update(test_config)

    # SQLAlchemy requires a URL during initialization. Leave it unbound when
    # configuration is absent so the API can start and report DB unavailable.
    if app.config.get("SQLALCHEMY_DATABASE_URI"):
        db.init_app(app)
    migrate.init_app(app, db)
    jwt.init_app(app)

    # Register the User model with SQLAlchemy metadata for migration discovery.
    from .models import (  # noqa: F401
        Bid,
        BidHistory,
        CropListing,
        FarmerPaymentMerchant,
        GatewayWebhookEvent,
        Invoice,
        MarketPriceObservation,
        PasswordResetAttempt,
        Payment,
        RewardTransaction,
        TradeAllocation,
        TradeAllocationEvent,
        User,
    )

    from .api import api_blueprint
    from .api.auth import auth_blueprint
    from .api.listings import listings_blueprint

    app.register_blueprint(api_blueprint, url_prefix="/api")
    app.register_blueprint(auth_blueprint, url_prefix="/api/auth")
    app.register_blueprint(listings_blueprint, url_prefix="/api/listings")

    from .api.marketplace import marketplace_blueprint
    from .api.bids import bids_blueprint
    from .api.assistant import assistant_blueprint
    from .api.market_intelligence import market_intelligence_blueprint
    from .api.rewards import rewards_blueprint
    from .api.payments import payments_blueprint
    from .api.transactions import transactions_blueprint

    app.register_blueprint(marketplace_blueprint, url_prefix="/api/marketplace")
    app.register_blueprint(bids_blueprint, url_prefix="/api/bids")
    app.register_blueprint(assistant_blueprint, url_prefix="/api/assistant")
    app.register_blueprint(market_intelligence_blueprint, url_prefix="/api/market-intelligence")
    app.register_blueprint(rewards_blueprint, url_prefix="/api/rewards")
    app.register_blueprint(payments_blueprint, url_prefix="/api/payments")
    app.register_blueprint(transactions_blueprint, url_prefix="/api")

    @app.after_request
    def add_frontend_cors(response):
        origin = request.headers.get("Origin")
        if origin and origin == app.config["FRONTEND_ORIGIN"]:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
            response.headers["Access-Control-Max-Age"] = "600"
            response.vary.add("Origin")
        return response

    @app.errorhandler(RequestEntityTooLarge)
    def request_too_large(_error):
        return jsonify(status="error", message="Uploaded request exceeds the 5 MB limit."), 413

    from .services.admin_cli import register_admin_command

    register_admin_command(app)
    return app
