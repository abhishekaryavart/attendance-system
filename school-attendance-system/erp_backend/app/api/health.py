"""Health, readiness, and version endpoints under /api/erp/."""

from __future__ import annotations

from flask import Blueprint, current_app

from app.utils.exceptions import DatabaseError, MigrationError
from app.utils.responses import error_response, success_response
from app.version import API_PREFIX, APP_VERSION, SCHEMA_TARGET, SERVICE_NAME

health_bp = Blueprint("erp_health", __name__, url_prefix=API_PREFIX)


@health_bp.route("/health", methods=["GET"])
def health_check():
    """Service liveness probe (does NOT require database connectivity)."""
    return success_response(
        data={
            "status": "healthy",
            "service": SERVICE_NAME,
            "environment": current_app.config.get("ERP_ENV", "development"),
            "port": current_app.config.get("ERP_PORT", 5001),
        },
        message="ERP backend is running",
        status_code=200,
    )


@health_bp.route("/ready", methods=["GET"])
def readiness_check():
    """Verify database connectivity, migration history, and core schema readiness."""
    db = current_app.extensions.get("db")
    migration_manager = current_app.extensions.get("migration_manager")
    if db is None or migration_manager is None:
        return error_response(
            code="NOT_READY",
            message="ERP backend database services are not initialized.",
            status_code=503,
        )

    try:
        db_status = db.health_check()
        schema_status = migration_manager.check_readiness()
    except (DatabaseError, MigrationError) as exc:
        return error_response(
            code=exc.error_code,
            message=exc.message,
            status_code=503,
        )

    if not schema_status.get("ready"):
        return error_response(
            code="SCHEMA_NOT_READY",
            message=f"ERP database schema is not ready ({schema_status.get('reason', 'UNKNOWN')}).",
            status_code=503,
        )

    return success_response(
        data={
            "status": "ready",
            "database": db_status["database"],
            "latency_ms": db_status["latency_ms"],
            "applied_migrations": schema_status["applied_migrations"],
            "active_id_entity_types": schema_status["active_id_entity_types"],
        },
        message="ERP backend and database schema are ready",
        status_code=200,
    )


@health_bp.route("/version", methods=["GET"])
def version_info():
    """Return centralized ERP backend application version without sensitive configuration."""
    return success_response(
        data={
            "service": SERVICE_NAME,
            "version": APP_VERSION,
            "api_prefix": API_PREFIX,
            "schema_target": SCHEMA_TARGET,
            "environment": current_app.config.get("ERP_ENV", "development"),
        },
        message="ERP backend version information",
        status_code=200,
    )
