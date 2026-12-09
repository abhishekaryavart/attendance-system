"""Centralized JSON exception and HTTP error handlers."""

from __future__ import annotations

import logging

import psycopg2
from flask import Flask, make_response
from werkzeug.exceptions import HTTPException

from app.database.pool import sanitize_db_error
from app.utils.exceptions import AppError
from app.utils.logging import sanitize_log_text
from app.utils.responses import error_response

logger = logging.getLogger("erp_backend.errors")


def register_error_handlers(app: Flask) -> None:
    @app.errorhandler(AppError)
    def _handle_app_error(exc: AppError):
        resp = make_response(
            error_response(
                code=exc.error_code,
                message=sanitize_log_text(exc.message),
                status_code=exc.status_code,
            )
        )
        for hk, hv in (exc.headers or {}).items():
            resp.headers[hk] = hv
        return resp

    @app.errorhandler(psycopg2.Error)
    def _handle_psycopg2_error(exc: psycopg2.Error):
        sanitized = sanitize_db_error(exc)
        logger.warning(
            "Database error mapped to safe response",
            extra={"error_code": sanitized.error_code, "pgcode": getattr(exc, "pgcode", None)},
        )
        return error_response(
            code=sanitized.error_code,
            message=sanitized.message,
            status_code=sanitized.status_code,
        )

    @app.errorhandler(404)
    def _handle_404(_exc):
        return error_response(
            code="NOT_FOUND",
            message="The requested resource was not found.",
            status_code=404,
        )

    @app.errorhandler(405)
    def _handle_405(_exc):
        return error_response(
            code="METHOD_NOT_ALLOWED",
            message="HTTP method is not allowed for this endpoint.",
            status_code=405,
        )

    @app.errorhandler(HTTPException)
    def _handle_http_exception(exc: HTTPException):
        code = (exc.name or "HTTP_ERROR").upper().replace(" ", "_")
        return error_response(
            code=code,
            message=exc.description or "Request could not be processed.",
            status_code=exc.code or 400,
        )

    @app.errorhandler(Exception)
    def _handle_unexpected_exception(exc: Exception):
        logger.exception("Unhandled server exception: %s", sanitize_log_text(str(exc)))
        return error_response(
            code="INTERNAL_SERVER_ERROR",
            message="An internal server error occurred.",
            status_code=500,
        )

