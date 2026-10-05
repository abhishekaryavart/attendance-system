from flask import Blueprint, request, jsonify, g
from services.attendance_service import (
    process_attendance_scan,
    get_today_attendance_for_teacher,
    get_teacher_attendance_history
)
from utils.security import require_role, validate_school_access

attendance_bp = Blueprint('attendance', __name__)


@attendance_bp.route('/api/attendance/today', methods=['GET'])
@require_role('TEACHER')
def get_today_attendance():
    """
    Get Authenticated Teacher's Today Attendance.
    GET /api/attendance/today
    Requires: Authenticated Teacher JWT header.
    """
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

    teacher_id = g.current_user['user_id']
    status_code, payload = get_today_attendance_for_teacher(teacher_id, school_id=school_id)
    return jsonify(payload), status_code


@attendance_bp.route('/api/attendance/scan', methods=['POST'])
@require_role('TEACHER')
def scan_attendance_qr():
    """
    Teacher Attendance Scan Endpoint.
    POST /api/attendance/scan
    Requires: Authenticated Teacher JWT header.
    Request body: {"token": "<raw_scanned_qr_token>"}
    """
    data = request.get_json(silent=True) or {}
    requested_school_id = data.get('school_id') or data.get('school_code')
    school_id, err_resp, err_code = validate_school_access(requested_school_id)
    if err_resp:
        return jsonify(err_resp), err_code

    token = data.get('token', '')

    if not token or not isinstance(token, str):
        return jsonify({
            "error": "invalid_request",
            "message": "Scanned QR token is required."
        }), 400

    teacher_id = g.current_user['user_id']
    ip_address = request.remote_addr
    mode = data.get('mode')

    status_code, payload = process_attendance_scan(teacher_id, token, school_id=school_id, mode=mode, ip_address=ip_address)
    return jsonify(payload), status_code


@attendance_bp.route('/api/attendance/history', methods=['GET'])
@require_role('TEACHER')
def get_attendance_history():
    """
    Get Authenticated Teacher's Attendance History.
    GET /api/attendance/history?page=1&limit=20&month=2026-09
    Requires: Authenticated Teacher JWT header.
    """
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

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
    start_date = request.args.get('start_date', None)
    end_date = request.args.get('end_date', None)
    status_filter = request.args.get('status', None)

    status_code, payload = get_teacher_attendance_history(
        teacher_id, 
        school_id=school_id, 
        page=page, 
        limit=limit, 
        month=month,
        start_date=start_date,
        end_date=end_date,
        status_filter=status_filter
    )
    return jsonify(payload), status_code
