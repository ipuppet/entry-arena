"""Browser security policy: origin checks, CORS and response headers."""

from __future__ import annotations

from urllib.parse import urlparse

from flask import Flask, request
from flask_login import current_user

from app.infra.rate_limit import SlidingWindowLimiter
from app.infra.redis import redis_client, redis_prefix
from app.errors import ApiError


def register_security(app: Flask) -> None:
    """Browser hardening, CORS and Origin checks for the separated frontend."""

    app.extensions["rate_limiter"] = SlidingWindowLimiter(
        redis_client(app),
        key_prefix=f"{redis_prefix(app)}:rl",
    )

    @app.before_request
    def _same_origin_for_mutations():
        if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
            return None
        if not request.path.startswith("/api"):
            return None
        origin = request.headers.get("Origin")
        if not origin:
            return None
        if origin_allowed(app, origin, request.host_url):
            return None
        raise ApiError("CSRF_ORIGIN", "请求来源不被允许", 403)

    @app.before_request
    def _guard_websocket_handshake():
        """Reject unauthenticated or untrusted WebSocket upgrades before accepting."""
        rule = request.url_rule
        if rule is None or not getattr(rule, "websocket", False):
            return None
        origin = request.headers.get("Origin")
        if not origin or not origin_allowed(app, origin, request.host_url):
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
        if not origin or not origin_allowed(app, origin, request.host_url):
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


def origin_allowed(app: Flask, origin: str, host_url: str) -> bool:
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
