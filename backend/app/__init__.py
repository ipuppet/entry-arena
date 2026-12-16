"""Flask application factory."""

from __future__ import annotations

from urllib.parse import urlparse

from flask import Flask, jsonify, request
from flask_login import current_user
from werkzeug.exceptions import HTTPException, InternalServerError
from werkzeug.middleware.proxy_fix import ProxyFix

from app.config import Config, validate_database_url, validate_secret
from app.extensions import db, login_manager, migrate, sock
from app.realtime import CompetitionHub
from app.utils import ApiError

__all__ = ["create_app"]


def create_app(config_object=None) -> Flask:
    # The frontend is deployed separately.  Disable Flask's implicit
    # `app/static` route so this process only exposes the JSON/WebSocket API.
    app = Flask(__name__, instance_relative_config=True, static_folder=None)

    app.config.from_object(Config)
    if config_object is not None:
        if isinstance(config_object, dict):
            app.config.update(config_object)
        else:
            app.config.from_object(config_object)
    validate_secret(app.config.get("SECRET_KEY"), testing=bool(app.config.get("TESTING")))
    app.config["SQLALCHEMY_DATABASE_URI"] = validate_database_url(
        app.config.get("SQLALCHEMY_DATABASE_URI")
    )
    Config.init_app(app)

    app.json.ensure_ascii = False

    proxy_hops = app.config.get("TRUSTED_PROXY_HOPS", 0) or 0
    if proxy_hops > 0:
        app.wsgi_app = ProxyFix(
            app.wsgi_app, x_for=proxy_hops, x_proto=proxy_hops, x_host=proxy_hops
        )

    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    sock.init_app(app)
    app.extensions["competition_hub"] = CompetitionHub(
        max_per_user=app.config.get("WS_MAX_CONNECTIONS_PER_USER", 4),
        max_total=app.config.get("WS_MAX_CONNECTIONS_TOTAL", 32),
    )

    # Importing the models registers them on `db.metadata` (also needed by
    # Flask-Migrate autogenerate).
    from app import models  # noqa: F401

    from app.api import register_blueprints

    register_blueprints(app)

    from app.cli import register_cli

    register_cli(app)

    from app.scheduler import start_competition_scheduler

    start_competition_scheduler(app)

    _register_error_handlers(app)
    _register_security(app)
    return app


def _error_code(status: int) -> str:
    return {
        400: "BAD_REQUEST",
        401: "UNAUTHORIZED",
        403: "FORBIDDEN",
        404: "NOT_FOUND",
        405: "METHOD_NOT_ALLOWED",
        409: "CONFLICT",
        413: "PAYLOAD_TOO_LARGE",
        415: "UNSUPPORTED_MEDIA_TYPE",
        422: "UNPROCESSABLE_ENTITY",
        429: "TOO_MANY_REQUESTS",
    }.get(status, "HTTP_ERROR")


def _register_error_handlers(app: Flask) -> None:
    @app.errorhandler(ApiError)
    def _handle_api_error(err: ApiError):
        response = jsonify(err.to_dict())
        response.status_code = err.status
        if err.retry_after:
            response.headers["Retry-After"] = str(err.retry_after)
        return response

    @app.errorhandler(HTTPException)
    def _handle_http_error(err: HTTPException):
        if not request.path.startswith("/api"):
            return err
        status = err.code or 500
        return (
            jsonify(
                {
                    "error": {
                        "code": _error_code(status),
                        "message": err.description or "请求失败",
                    }
                }
            ),
            status,
        )

    @app.errorhandler(InternalServerError)
    def _handle_500(err):  # pragma: no cover - safety net
        app.logger.exception("Unhandled error")
        if request.path.startswith("/api"):
            return (
                jsonify({"error": {"code": "INTERNAL_ERROR", "message": "服务器内部错误"}}),
                500,
            )
        return "服务器内部错误", 500

    @app.after_request
    def _no_cache_api(response):
        if request.path.startswith("/api"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response


def _register_security(app: Flask) -> None:
    """Browser hardening, CORS and Origin checks for the separated frontend."""

    from app.rate_limit import SlidingWindowLimiter

    app.extensions["rate_limiter"] = SlidingWindowLimiter()

    @app.before_request
    def _same_origin_for_mutations():
        if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
            return None
        if not request.path.startswith("/api"):
            return None
        origin = request.headers.get("Origin")
        if not origin:
            return None
        if _origin_allowed(app, origin, request.host_url):
            return None
        raise ApiError("CSRF_ORIGIN", "请求来源不被允许", 403)

    @app.before_request
    def _guard_websocket_handshake():
        """Reject unauthenticated or untrusted WebSocket upgrades before accepting."""
        rule = request.url_rule
        if rule is None or not getattr(rule, "websocket", False):
            return None
        origin = request.headers.get("Origin")
        if not origin or not _origin_allowed(app, origin, request.host_url):
            raise ApiError("CSRF_ORIGIN", "请求来源不被允许", 403)
        if not current_user.is_authenticated:
            raise ApiError("UNAUTHORIZED", "请先登录", 401)
        return None

    @app.after_request
    def _cors_headers(response):
        """Allow credentialed cross-origin API calls from configured frontends."""
        if not request.path.startswith("/api"):
            return response
        origin = request.headers.get("Origin")
        if not origin or not _origin_allowed(app, origin, request.host_url):
            return response
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Access-Control-Allow-Methods"] = (
            "GET, POST, PUT, PATCH, DELETE, OPTIONS"
        )
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, Accept"
        response.headers["Access-Control-Max-Age"] = "600"
        response.headers.add("Vary", "Origin")
        return response

    @app.after_request
    def _security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; "
            "style-src 'self' 'unsafe-inline'; script-src 'self'; "
            "connect-src 'self'; font-src 'self' data:; frame-ancestors 'none'; "
            "base-uri 'self'; form-action 'self'",
        )
        if app.config.get("SESSION_COOKIE_SECURE"):
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response


def _origin_allowed(app: Flask, origin: str, host_url: str) -> bool:
    """Return whether a browser Origin may access the API or open a socket.

    Compare the full normalized scheme/host/port.  Comparing only the netloc
    would let an Origin using a different scheme bypass the check.
    """
    if not origin or origin == "null":
        return False
    parsed = urlparse(origin)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    normalized_origin = origin.rstrip("/").lower()
    trusted = {
        str(item).rstrip("/").lower()
        for item in (app.config.get("FRONTEND_ORIGINS") or [])
    }
    return (
        normalized_origin in trusted
        or normalized_origin == str(host_url).rstrip("/").lower()
    )
