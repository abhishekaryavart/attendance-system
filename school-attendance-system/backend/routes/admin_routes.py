from flask import Blueprint, request, jsonify, g
from services.auth_service import authenticate_admin
from services.teacher_service import (
    get_teachers,
    get_teacher_by_id,
    create_teacher,
    update_teacher
)
from services.report_service import get_admin_attendance_summary
from utils.security import require_role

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
@require_role('admin')
def get_dashboard_stats():
    """
    Step 4 test route for admin access verification.
    """
    return jsonify({"status": "success", "message": "Admin dashboard access granted"}), 200


@admin_bp.route('/api/admin/attendance/summary', methods=['GET'])
@require_role('admin')
def admin_attendance_summary():
    """
    Admin Attendance Summary Endpoint.
    GET /api/admin/attendance/summary?date=YYYY-MM-DD
    Requires: Authenticated Admin JWT.
    """
    date_str = request.args.get('date', None)
    status_code, payload = get_admin_attendance_summary(date_str)
    return jsonify(payload), status_code


@admin_bp.route('/api/teachers', methods=['GET'])
@require_role('admin')
def list_teachers():
    """
    List Teachers Endpoint (Paginated).
    GET /api/teachers?page=1&limit=20&status=active&department=Science&search=Smith
    Requires: Authenticated Admin JWT.
    """
    try:
        page = int(request.args.get('page', 1))
        limit = int(request.args.get('limit', 20))
    except ValueError:
        return jsonify({"error": "invalid_request", "message": "page and limit must be valid integers."}), 400

    status = request.args.get('status', None)
    department = request.args.get('department', None)
    search = request.args.get('search', None)

    status_code, payload = get_teachers(page, limit, status, department, search)
    return jsonify(payload), status_code


@admin_bp.route('/api/teachers/<teacher_id>', methods=['GET'])
@require_role('admin')
def get_teacher_details(teacher_id):
    """
    Get Single Teacher Details Endpoint.
    GET /api/teachers/<teacher_id>
    Requires: Authenticated Admin JWT.
    """
    status_code, payload = get_teacher_by_id(teacher_id)
    return jsonify(payload), status_code


@admin_bp.route('/api/teachers', methods=['POST'])
@require_role('admin')
def create_new_teacher():
    """
    Create Teacher Account Endpoint.
    POST /api/teachers
    Requires: Authenticated Admin JWT.
    Payload: { "teacher_code": "T001", "name": "Teacher Name", "mobile": "9876543210", "password": "pass", "department": "Sci", "designation": "Tch" }
    """
    data = request.get_json(silent=True) or {}
    admin_id = g.current_user['user_id']
    ip_address = request.remote_addr

    status_code, payload = create_teacher(admin_id, data, ip_address)
    return jsonify(payload), status_code


@admin_bp.route('/api/teachers/<teacher_id>', methods=['PUT'])
@require_role('admin')
def update_teacher_profile(teacher_id):
    """
    Update Teacher Profile Endpoint.
    PUT /api/teachers/<teacher_id>
    Requires: Authenticated Admin JWT.
    Payload: { "name": "Updated Name", "department": "Math", "password": "newpass" }
    """
    data = request.get_json(silent=True) or {}
    admin_id = g.current_user['user_id']
    ip_address = request.remote_addr

    status_code, payload = update_teacher(admin_id, teacher_id, data, ip_address)
    return jsonify(payload), status_code
