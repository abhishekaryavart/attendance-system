from flask import Blueprint, request, jsonify, g
from services.teacher_service import (
    get_teachers,
    get_teacher_by_id,
    create_teacher,
    update_teacher,
    reset_teacher_password,
)
from utils.security import require_role, validate_school_access

teacher_bp = Blueprint('teacher', __name__)


@teacher_bp.route('/api/teachers', methods=['GET'])
@require_role('TEACHER_ADMIN')
def list_teachers():
    """
    GET /api/teachers
    Paginated, filterable teacher list scoped to the authenticated admin's school.
    Query params: page, limit, status, department, search
    """
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

    try:
        page  = int(request.args.get('page',  1))
        limit = int(request.args.get('limit', 20))
    except ValueError:
        return jsonify({"error": "invalid_request", "message": "page and limit must be integers."}), 400

    status     = request.args.get('status')
    department = request.args.get('department')
    search     = request.args.get('search')

    status_code, payload = get_teachers(
        page=page,
        limit=limit,
        status=status,
        department=department,
        search=search,
        school_id=school_id,
    )
    return jsonify(payload), status_code


@teacher_bp.route('/api/teachers/<teacher_id>', methods=['GET'])
@require_role('TEACHER_ADMIN')
def get_teacher(teacher_id):
    """
    GET /api/teachers/<teacher_id>
    Returns a single teacher record scoped to the authenticated admin's school.
    """
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

    status_code, payload = get_teacher_by_id(teacher_id, school_id=school_id)
    return jsonify(payload), status_code


@teacher_bp.route('/api/teachers', methods=['POST'])
@require_role('TEACHER_ADMIN')
def create_teacher_route():
    """
    POST /api/teachers
    Creates a new teacher (or QR staff) within the authenticated admin's school.
    Body: { name, mobile, password, department, designation, email?, role? }
    """
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

    data = request.get_json(silent=True)
    if not data:
        return jsonify({"error": "invalid_request", "message": "JSON body required."}), 400

    admin_id   = g.current_user.get('user_id')
    ip_address = getattr(g, 'client_ip', request.remote_addr)

    status_code, payload = create_teacher(
        admin_id=admin_id,
        data=data,
        school_id=school_id,
        ip_address=ip_address,
    )
    return jsonify(payload), status_code


@teacher_bp.route('/api/teachers/<teacher_id>', methods=['PUT'])
@require_role('TEACHER_ADMIN')
def update_teacher_route(teacher_id):
    """
    PUT /api/teachers/<teacher_id>
    Updates an existing teacher record within the authenticated admin's school.
    Body: { name?, mobile?, email?, department?, designation?, status?, password? }
    """
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

    data = request.get_json(silent=True)
    if not data:
        return jsonify({"error": "invalid_request", "message": "JSON body required."}), 400

    admin_id   = g.current_user.get('user_id')
    ip_address = getattr(g, 'client_ip', request.remote_addr)

    status_code, payload = update_teacher(
        admin_id=admin_id,
        teacher_id=teacher_id,
        data=data,
        school_id=school_id,
        ip_address=ip_address,
    )
    return jsonify(payload), status_code


@teacher_bp.route('/api/teachers/<teacher_id>/reset-password', methods=['POST'])
@require_role('TEACHER_ADMIN')
def reset_teacher_password_route(teacher_id):
    """
    POST /api/teachers/<teacher_id>/reset-password
    Resets the password for a teacher or QR staff member.
    Body: { new_password: string }
    """
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

    data = request.get_json(silent=True) or {}
    new_password = data.get('new_password', '').strip()

    if not new_password or len(new_password) < 6:
        return jsonify({
            "error": "invalid_request",
            "message": "new_password is required and must be at least 6 characters.",
        }), 400

    admin_id   = g.current_user.get('user_id')
    ip_address = getattr(g, 'client_ip', request.remote_addr)

    status_code, payload = reset_teacher_password(
        admin_id=admin_id,
        teacher_id=teacher_id,
        new_password=new_password,
        school_id=school_id,
        ip_address=ip_address,
    )
    return jsonify(payload), status_code
