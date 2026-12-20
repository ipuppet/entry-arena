"""Flask application factory."""

from __future__ import annotations

from datetime import timedelta

from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix

from app.config import Config, validate_database_url, validate_secret
from app.errors import register_error_handlers
from app.extensions import db, login_manager, migrate, sock
from app.limits import apply_defaults as apply_policy_defaults
from app.infra.realtime import CompetitionHub
from app.security import register_security

__all__ = ["create_app"]


def create_app(config_object=None) -> Flask:
    # The frontend is deployed separately.  Disable Flask's implicit
    # `app/static` route so this process only exposes the JSON/WebSocket API.
    app = Flask(__name__, instance_relative_config=True, static_folder=None)

    app.config.from_object(Config)
    apply_policy_defaults(app)
    if config_object is not None:
        if isinstance(config_object, dict):
            app.config.update(config_object)
        else:
            app.config.from_object(config_object)

    # Fixed framework defaults that are not deployment settings.  setdefault
    # keeps explicit overrides (for example in tests) working.
    app.config.setdefault("SQLALCHEMY_TRACK_MODIFICATIONS", False)
    if app.config.get("MAX_CONTENT_LENGTH") is None:
        # Flask ships this key with a None default; keep the 2 MiB JSON cap.
        app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024
    app.config.setdefault("SOCK_SERVER_OPTIONS", {"ping_interval": 25})
    app.config.setdefault("REMEMBER_COOKIE_HTTPONLY", True)
    app.config.setdefault(
        "REMEMBER_COOKIE_SAMESITE", app.config["SESSION_COOKIE_SAMESITE"]
    )
    app.config.setdefault("REMEMBER_COOKIE_SECURE", app.config["SESSION_COOKIE_SECURE"])
    app.config.setdefault("REMEMBER_COOKIE_DURATION", timedelta(days=30))

    validate_secret(app.config.get("SECRET_KEY"), testing=bool(app.config.get("TESTING")))
    app.config["SQLALCHEMY_DATABASE_URI"] = validate_database_url(
        app.config.get("SQLALCHEMY_DATABASE_URI")
    )
    Config.init_app(app)

    app.json.ensure_ascii = False

    proxy_hops = app.config["TRUSTED_PROXY_HOPS"] or 0
    if proxy_hops > 0:
        app.wsgi_app = ProxyFix(
            app.wsgi_app, x_for=proxy_hops, x_proto=proxy_hops, x_host=proxy_hops
        )

    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    sock.init_app(app)
    app.extensions["competition_hub"] = CompetitionHub(
        max_per_user=app.config["WS_MAX_CONNECTIONS_PER_USER"],
        max_total=app.config["WS_MAX_CONNECTIONS_TOTAL"],
    )

    # Importing the models registers them on `db.metadata` (also needed by
    # Flask-Migrate autogenerate).
    from app import models  # noqa: F401

    from app.api import register_blueprints

    register_blueprints(app)

    from app.cli import register_cli

    register_cli(app)

    from app.infra.scheduler import start_competition_scheduler

    start_competition_scheduler(app)

    register_error_handlers(app)
    register_security(app)
    return app
