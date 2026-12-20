"""JSON error handling for the API."""

from __future__ import annotations

from flask import Flask, jsonify, request
from werkzeug.exceptions import HTTPException, InternalServerError

class ApiError(Exception):
    """A business / validation error rendered as JSON."""

    def __init__(
        self, code: str, message: str, status: int = 400, retry_after=None
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.retry_after = retry_after

    def to_dict(self):
        return {"error": {"code": self.code, "message": self.message}}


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


def register_error_handlers(app: Flask) -> None:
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


