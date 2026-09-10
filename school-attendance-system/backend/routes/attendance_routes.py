from flask import Blueprint, request, jsonify, g
from services.attendance_service import (
    process_attendance_scan,
    get_today_attendance_for_teacher,
    get_teacher_attendance_history
)
from utils.security import require_role

attendance_bp = Blueprint('attendance', __name__)


@attendance_bp.route('/api/attendance/today', methods=['GET'])
@require_role('teacher')
def get_today_attendance():
    """
    Get Authenticated Teacher's Today Attendance.
    GET /api/attendance/today
    Requires: Authenticated Teacher JWT header.
    """
    teacher_id = g.current_user['user_id']
    status_code, payload = get_today_attendance_for_teacher(teacher_id)
    return jsonify(payload), status_code


@attendance_bp.route('/api/attendance/scan', methods=['POST'])
@require_role('teacher')
def scan_attendance_qr():
    """
    Teacher Attendance Scan Endpoint.
    POST /api/attendance/scan
    Requires: Authenticated Teacher JWT header.
    Request body: {"token": "<raw_scanned_qr_token>"}
    """
    data = request.get_json(silent=True) or {}
    token = data.get('token', '')

    if not token or not isinstance(token, str):
        return jsonify({
            "error": "invalid_request",
            "message": "Scanned QR token is required."
        }), 400

    teacher_id = g.current_user['user_id']
    ip_address = request.remote_addr

    status_code, payload = process_attendance_scan(teacher_id, token, ip_address)
    return jsonify(payload), status_code


@attendance_bp.route('/api/attendance/history', methods=['GET'])
@require_role('teacher')
def get_attendance_history():
    """
    Get Authenticated Teacher's Attendance History.
    GET /api/attendance/history?page=1&limit=20&month=2026-09
    Requires: Authenticated Teacher JWT header.
    """
    teacher_id = g.current_user['user_id']
    try:
        page = int(request.args.get('page', 1))
    except (ValueError, TypeError):
        page = 1

    try:
        limit = int(request.args.get('limit', 20))
    except (ValueError, TypeError):
        limit = 20

    month = request.args.get('month', None)

    status_code, payload = get_teacher_attendance_history(teacher_id, page=page, limit=limit, month=month)
    return jsonify(payload), status_code
