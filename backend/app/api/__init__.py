"""API blueprint registry (`/api` prefix)."""

from __future__ import annotations

from flask import Blueprint


def register_blueprints(app) -> None:
    from app.api import admin, auth, banks, competitions, practice

    # A fresh parent blueprint per app keeps `create_app()` re-entrant (tests
    # and the Flask CLI create more than one application instance).
    api_bp = Blueprint("api", __name__, url_prefix="/api")
    api_bp.register_blueprint(auth.bp)
    api_bp.register_blueprint(banks.bp)
    api_bp.register_blueprint(practice.bp)
    api_bp.register_blueprint(competitions.bp)
    api_bp.register_blueprint(admin.bp)
    app.register_blueprint(api_bp)
