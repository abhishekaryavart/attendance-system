from flask import Blueprint, request, jsonify, g
from services.auth_service import authenticate_admin
from services.teacher_service import (
    get_teachers,
    get_teacher_by_id,
    create_teacher,
    update_teacher,
    reset_teacher_password
)
from services.report_service import get_admin_attendance_summary
from services.timing_service import (
    update_school_timing,
    update_teacher_timing,
    reset_teacher_timing,
    get_timing_history
)
from utils.security import require_role, validate_school_access

admin_bp = Blueprint('admin', __name__)


@admin_bp.route('/api/admin/login', methods=['POST'])
def admin_login():
    """
    Admin Login Endpoint.
    POST /api/admin/login
    Request body: {"username": "admin_username", "password": "admin_password"}
    """
    data = request.get_json(silent=True) or {}
    username = data.get('username', '')
    password = data.get('password', '')
    ip_address = request.remote_addr

    status_code, payload = authenticate_admin(username, password, ip_address)
    return jsonify(payload), status_code


@admin_bp.route('/api/admin/dashboard-stats', methods=['GET'])
@require_role('TEACHER_ADMIN')
def get_dashboard_stats():
    """
    Dashboard stats access verification route.
    Requires: TEACHER_ADMIN or SUPER_ADMIN role.
    """
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

    return jsonify({
        "status": "success",
        "message": "Admin dashboard access granted",
        "school_id": school_id
    }), 200


@admin_bp.route('/api/admin/attendance/summary', methods=['GET'])
@require_role('TEACHER_ADMIN')
def admin_attendance_summary():
    """
    Admin Attendance Summary Endpoint.
    GET /api/admin/attendance/summary?date=YYYY-MM-DD
    Requires: Authenticated TEACHER_ADMIN or SUPER_ADMIN JWT.
    """
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

    date_str = request.args.get('date', None)
    status_code, payload = get_admin_attendance_summary(date_str, school_id=school_id)
    return jsonify(payload), status_code


@admin_bp.route('/api/teachers', methods=['GET'])
@require_role('TEACHER_ADMIN')
def list_teachers():
    """
    List Teachers Endpoint (Paginated).
    GET /api/teachers?page=1&limit=20&status=active&department=Science&search=Smith
    Requires: Authenticated TEACHER_ADMIN or SUPER_ADMIN JWT.
    """
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

    try:
        page = int(request.args.get('page', 1))
        limit = int(request.args.get('limit', 20))
    except ValueError:
        return jsonify({"error": "invalid_request", "message": "page and limit must be valid integers."}), 400

    status = request.args.get('status', None)
    department = request.args.get('department', None)
    search = request.args.get('search', None)

    status_code, payload = get_teachers(page, limit, status, department, search, school_id=school_id)
    return jsonify(payload), status_code


@admin_bp.route('/api/teachers/<teacher_id>', methods=['GET'])
@require_role('TEACHER_ADMIN')
def get_teacher_details(teacher_id):
    """
    Get Single Teacher Details Endpoint.
    GET /api/teachers/<teacher_id>
    Requires: Authenticated TEACHER_ADMIN or SUPER_ADMIN JWT.
    """
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

    status_code, payload = get_teacher_by_id(teacher_id, school_id=school_id)
    return jsonify(payload), status_code


@admin_bp.route('/api/teachers', methods=['POST'])
@require_role('TEACHER_ADMIN')
def create_new_teacher():
    """
    Create Teacher Account Endpoint.
    POST /api/teachers
    Requires: Authenticated TEACHER_ADMIN or SUPER_ADMIN JWT.
    Payload: { "teacher_code": "T001", "name": "Teacher Name", "mobile": "9876543210", "password": "pass", "department": "Sci", "designation": "Tch" }
    """
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

    data = request.get_json(silent=True) or {}
    admin_id = g.current_user['user_id']
    ip_address = request.remote_addr

    status_code, payload = create_teacher(admin_id, data, school_id=school_id, ip_address=ip_address)
    return jsonify(payload), status_code


@admin_bp.route('/api/teachers/<teacher_id>', methods=['PUT'])
@require_role('TEACHER_ADMIN')
def update_teacher_profile(teacher_id):
    """
    Update Teacher Profile Endpoint.
    PUT /api/teachers/<teacher_id>
    Requires: Authenticated TEACHER_ADMIN or SUPER_ADMIN JWT.
    Payload: { "name": "Updated Name", "department": "Math", "password": "newpass" }
    """
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

    data = request.get_json(silent=True) or {}
    admin_id = g.current_user['user_id']
    ip_address = request.remote_addr

    status_code, payload = update_teacher(admin_id, teacher_id, data, school_id=school_id, ip_address=ip_address)
    return jsonify(payload), status_code

@admin_bp.route('/api/teachers/<teacher_id>/reset-password', methods=['POST'])
@require_role('TEACHER_ADMIN')
def reset_teacher_password_route(teacher_id):
    """
    Reset Password Endpoint.
    POST /api/teachers/<teacher_id>/reset-password
    Payload: { "new_password": "..." }
    """
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

    data = request.get_json(silent=True) or {}
    new_password = data.get('new_password')
    admin_id = g.current_user['user_id']
    ip_address = request.remote_addr

    status_code, payload = reset_teacher_password(admin_id, teacher_id, new_password, school_id=school_id, ip_address=ip_address)
    return jsonify(payload), status_code


@admin_bp.route('/api/admin/timing-settings', methods=['GET'])
@require_role('TEACHER_ADMIN')
def get_school_timing_route():
    """Get School Default Timing."""
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code
        
    from services.attendance_rules import get_school_settings
    teacher_id = request.args.get('teacher_id')
    settings = get_school_settings(school_id, teacher_id=teacher_id)
    return jsonify({"status": "success", "settings": settings}), 200

@admin_bp.route('/api/admin/timing-settings', methods=['POST'])
@require_role('TEACHER_ADMIN')
def update_school_timing_route():
    """Update School Default Timing."""
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

    data = request.get_json(silent=True) or {}
    admin_id = getattr(g, 'current_user', {}).get('user_id')
    status_code, payload = update_school_timing(admin_id, school_id, data, request.remote_addr)
    return jsonify(payload), status_code


@admin_bp.route('/api/admin/teachers/<teacher_id>/timing', methods=['POST'])
@require_role('TEACHER_ADMIN')
def update_teacher_timing_route(teacher_id):
    """Update Individual Teacher Timing."""
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

    data = request.get_json(silent=True) or {}
    admin_id = getattr(g, 'current_user', {}).get('user_id')
    status_code, payload = update_teacher_timing(admin_id, school_id, teacher_id, data, request.remote_addr)
    return jsonify(payload), status_code


@admin_bp.route('/api/admin/teachers/<teacher_id>/timing', methods=['DELETE'])
@require_role('TEACHER_ADMIN')
def reset_teacher_timing_route(teacher_id):
    """Reset Individual Teacher Timing to School Default."""
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

    admin_id = getattr(g, 'current_user', {}).get('user_id')
    status_code, payload = reset_teacher_timing(admin_id, school_id, teacher_id, request.remote_addr)
    return jsonify(payload), status_code


@admin_bp.route('/api/admin/attendance/auto-finalize', methods=['POST'])
@require_role('TEACHER_ADMIN')
def trigger_auto_finalize():
    """Trigger Automatic Absence Finalization."""
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

    data = request.get_json(silent=True) or {}
    target_date = data.get('date')
    
    from services.attendance_rules import get_school_settings, finalize_daily_attendance, convert_to_school_local_time
    from datetime import datetime, timezone
    
    settings = get_school_settings(school_id)
    
    if not target_date:
        tz_name = settings.get("timezone", "Asia/Kolkata")
        try:
            from zoneinfo import ZoneInfo
            current_localdt = datetime.now(timezone.utc).astimezone(ZoneInfo(tz_name.strip()))
        except Exception:
            from datetime import timedelta
            current_localdt = datetime.now(timezone.utc).astimezone(timezone(timedelta(hours=5, minutes=30)))
        target_date = current_localdt.strftime("%Y-%m-%d")

    result = finalize_daily_attendance(target_date, settings=settings, school_id=school_id)
    
    status_code = 200 if result.get("status") == "success" else 400
    return jsonify(result), status_code

@admin_bp.route('/api/admin/attendance/special', methods=['POST'])
@require_role('TEACHER_ADMIN')
def mark_special_attendance_route():
    """Mark Special Attendance for a Teacher."""
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

    from services.attendance_service import mark_special_attendance
    data = request.get_json(silent=True) or {}
    admin_id = getattr(g, 'current_user', {}).get('user_id')
    
    status_code, payload = mark_special_attendance(admin_id, school_id, data, request.remote_addr)
    return jsonify(payload), status_code


@admin_bp.route('/api/admin/timing-history', methods=['GET'])
@require_role('TEACHER_ADMIN')
def admin_timing_history():
    """Get Timing History."""
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

    page = int(request.args.get('page', 1))
    limit = int(request.args.get('limit', 20))
    teacher_id = request.args.get('teacher_id')
    setting_type = request.args.get('setting_type')
    
    status_code, payload = get_timing_history(school_id, page, limit, teacher_id, setting_type)
    return jsonify(payload), status_code

@admin_bp.route('/api/admin/school-profile', methods=['GET'])
@require_role('TEACHER_ADMIN')
def get_admin_school_profile():
    """Get the school profile for the current Teacher Admin."""
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

    from services.school_service import get_school_by_id
    status_code, payload = get_school_by_id(school_id)
    return jsonify(payload), status_code

