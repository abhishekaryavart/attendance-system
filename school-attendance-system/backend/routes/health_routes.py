from flask import Blueprint, current_app, jsonify
from utils.response import success_response
from services.supabase_service import test_database_connection

health_bp = Blueprint('health', __name__)


@health_bp.route('/health', methods=['GET'])
@health_bp.route('/api/health', methods=['GET'])
def health_check():
    """
    Health Check Endpoint.
    GET /api/health
    Confirms backend server operational status.
    """
    health_data = {
        "status": "healthy",
        "service": "School Teacher Attendance System Backend API",
        "version": "1.0.0",
        "environment": current_app.config.get('ENV', 'development')
    }
    return success_response(
        data=health_data,
        message="Backend is running successfully",
        status_code=200
    )


@health_bp.route('/api/db/health', methods=['GET'])
def db_health_check():
    """
    Protected Database Health Check Endpoint.
    GET /api/db/health
    Executes a safe read-only query to confirm Flask -> Supabase database connectivity.

    Responses:
    - 200 OK: {"status": "ok", "database": "connected"}
    - 503 Service Unavailable: {"status": "error", "database": "not_configured"}
    - 503 Service Unavailable: {"status": "error", "database": "unavailable"}
    """
    status_code, result = test_database_connection()
    return jsonify(result), status_code
