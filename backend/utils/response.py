from datetime import datetime, timezone
from flask import jsonify


def api_response(success=True, message="", data=None, error=None, status_code=200):
    """
    Generate a standardized JSON API response structure.

    Response structure:
    {
        "success": bool,
        "message": str,
        "data": dict | list | None,
        "error": dict | None,
        "timestamp": ISO 8601 UTC timestamp string
    }
    """
    payload = {
        "success": success,
        "message": message,
        "data": data,
        "error": error,
        "timestamp": datetime.now(timezone.utc).isoformat()
    }
    return jsonify(payload), status_code


def success_response(data=None, message="Success", status_code=200):
    """Helper for successful API responses."""
    return api_response(
        success=True,
        message=message,
        data=data,
        error=None,
        status_code=status_code
    )


def error_response(message="An error occurred", status_code=400, error_type="BadRequest", details=None):
    """Helper for error API responses."""
    error_payload = {
        "code": status_code,
        "type": error_type,
        "details": details
    }
    return api_response(
        success=False,
        message=message,
        data=None,
        error=error_payload,
        status_code=status_code
    )
