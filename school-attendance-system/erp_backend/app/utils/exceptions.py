"""Custom sanitized application exceptions for IndicPro ERP Backend."""

from __future__ import annotations


class AppError(Exception):
    """Base exception mapped to a standardized JSON error response."""

    status_code: int = 500
    error_code: str = "INTERNAL_ERROR"

    def __init__(
        self,
        message: str = "An unexpected error occurred.",
        error_code: str | None = None,
        status_code: int | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if error_code is not None:
            self.error_code = error_code
        if status_code is not None:
            self.status_code = status_code
        self.headers = headers or {}


class ConfigurationError(AppError):
    status_code = 500
    error_code = "CONFIGURATION_ERROR"


class ValidationError(AppError):
    status_code = 400
    error_code = "VALIDATION_ERROR"


class NotFoundError(AppError):
    status_code = 404
    error_code = "NOT_FOUND"


class UnauthorizedError(AppError):
    status_code = 401
    error_code = "UNAUTHORIZED"


class ForbiddenError(AppError):
    status_code = 403
    error_code = "FORBIDDEN"


class ConflictError(AppError):
    status_code = 409
    error_code = "CONFLICT"


class RateLimitError(AppError):
    status_code = 429
    error_code = "RATE_LIMIT_EXCEEDED"

    def __init__(
        self,
        message: str = "Too many authentication attempts. Please try again later.",
        *,
        retry_after: int = 60,
        error_code: str = "RATE_LIMIT_EXCEEDED",
    ) -> None:
        safe_retry = max(1, int(retry_after))
        super().__init__(
            message=message,
            error_code=error_code,
            status_code=429,
            headers={"Retry-After": str(safe_retry)},
        )
        self.retry_after = safe_retry


class SyncError(AppError):
    status_code = 500
    error_code = "SYNC_ERROR"


class SyncAlreadyRunningError(SyncError):
    status_code = 409
    error_code = "SYNC_IN_PROGRESS"


class DatabaseError(AppError):
    status_code = 503
    error_code = "DATABASE_ERROR"


class MigrationError(AppError):
    status_code = 500
    error_code = "MIGRATION_ERROR"


class MigrationChecksumMismatchError(MigrationError):
    error_code = "MIGRATION_CHECKSUM_MISMATCH"


class IDGenerationError(AppError):
    status_code = 400
    error_code = "ID_GENERATION_ERROR"


class IDOverflowError(IDGenerationError):
    status_code = 409
    error_code = "ID_LENGTH_OVERFLOW"

