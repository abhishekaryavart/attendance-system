"""Request ID assignment and safe request duration logging middleware."""

from __future__ import annotations

import logging
import re
import time
import uuid

from flask import Flask, g, request

logger = logging.getLogger("erp_backend.http")

_SAFE_REQ_ID_RE = re.compile(r"^[A-Za-z0-9\-_]{8,64}$")


def register_request_hooks(app: Flask) -> None:
    @app.before_request
    def _assign_request_context() -> None:
        incoming = request.headers.get("X-Request-ID", "").strip()
        g.request_id = incoming if _SAFE_REQ_ID_RE.match(incoming) else uuid.uuid4().hex
        g.request_started_at = time.perf_counter()

    @app.after_request
    def _log_request_completion(response):
        started = getattr(g, "request_started_at", None)
        duration_ms = round((time.perf_counter() - started) * 1000, 2) if started is not None else 0.0
        req_id = getattr(g, "request_id", None)
        if req_id:
            response.headers["X-Request-ID"] = req_id

        # Log only safe metadata — never headers, tokens, or request/financial bodies.
        logger.info(
            "HTTP request completed",
            extra={
                "method": request.method,
                "path": request.path,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
            },
        )
        return response

