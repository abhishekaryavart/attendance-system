from flask import Blueprint, request, jsonify, g
from utils.security import require_role, require_auth
from services.school_service import (
    register_school,
    generate_next_school_code,
    list_schools,
    get_school_by_id,
    approve_school,
    reject_school,
    deactivate_school,
    reactivate_school
)
from services.auth_service import reset_school_admin_password
from services.teacher_service import get_teachers

school_bp = Blueprint('school', __name__)


@school_bp.route('/api/schools/register', methods=['POST'])
def register_new_school():
    """
    Public School Registration Endpoint (Phase 2C).
    POST /api/schools/register
    No authentication required.
    """
    data = request.get_json(silent=True) or {}
    ip_address = request.remote_addr

    status_code, payload = register_school(data, ip_address=ip_address)
    return jsonify(payload), status_code


@school_bp.route('/api/schools', methods=['GET'])
@require_role('SUPER_ADMIN')
def get_all_schools():
    """
    Lists all schools in the platform (SUPER_ADMIN only).
    GET /api/schools?status=INACTIVE&school_code=SCH-1002
    Statuses: INACTIVE (pending approval), ACTIVE, REJECTED, DEACTIVATED.
    """
    filters = {
        "status": request.args.get('status'),
        "school_code": request.args.get('school_code'),
        "school_name": request.args.get('school_name'),
        "official_email": request.args.get('official_email')
    }
    status_code, payload = list_schools(filters)
    return jsonify(payload), status_code


@school_bp.route('/api/schools/<school_id>', methods=['GET'])
@require_role('SUPER_ADMIN')
def get_school_details_route(school_id):
    """
    Retrieves complete school details by UUID (SUPER_ADMIN only).
    GET /api/schools/<school_id>
    """
    status_code, payload = get_school_by_id(school_id)
    return jsonify(payload), status_code


@school_bp.route('/api/schools/profile', methods=['GET'])
@require_auth
def get_my_school_profile():
    """
    Retrieves the school details for the currently authenticated user.
    GET /api/schools/profile
    """
    school_id = g.current_user.get('school_id') or g.current_user.get('claims', {}).get('school_id')
    if not school_id:
        return jsonify({"error": "no_school", "message": "User is not associated with any school."}), 400
    
    status_code, payload = get_school_by_id(school_id)
    return jsonify(payload), status_code


@school_bp.route('/api/schools/<school_id>/approve', methods=['POST'])
@require_role('SUPER_ADMIN')
def approve_school_route(school_id):
    """
    Approves an INACTIVE school (INACTIVE -> ACTIVE) (SUPER_ADMIN only).
    POST /api/schools/<school_id>/approve
    """
    actor_id = getattr(g, 'current_user', {}).get('id')
    ip_address = request.remote_addr

    status_code, payload = approve_school(school_id, actor_id=actor_id, ip_address=ip_address)
    return jsonify(payload), status_code


@school_bp.route('/api/schools/username-preview', methods=['GET'])
def school_username_preview():
    """Returns a non-reserving backend preview of the next generated username."""
    school_name = str(request.args.get('school_name', '')).strip()
    if len(school_name) < 3:
        return jsonify({"error": "invalid_request", "message": "school_name must contain at least 3 characters."}), 400
    return jsonify({"school_username": generate_next_school_code(school_name)}), 200


@school_bp.route('/api/schools/<school_id>/reject', methods=['POST'])
@require_role('SUPER_ADMIN')
def reject_school_route(school_id):
    """Rejects a pending (INACTIVE) school registration (SUPER_ADMIN only)."""
    data = request.get_json(silent=True) or {}
    actor_id = getattr(g, 'current_user', {}).get('id')
    status_code, payload = reject_school(
        school_id,
        actor_id=actor_id,
        reason=data.get('reason'),
        ip_address=request.remote_addr,
    )
    return jsonify(payload), status_code




@school_bp.route('/api/schools/<school_id>/reset-admin-password', methods=['POST'])
@require_role('SUPER_ADMIN')
def reset_admin_password_route(school_id):
    """Resets the Teacher Admin password for a specific school (SUPER_ADMIN only)."""
    data = request.get_json(silent=True) or {}
    new_password = data.get('new_password')
    actor_id = getattr(g, 'current_user', {}).get('id')
    ip_address = request.remote_addr

    status_code, payload = reset_school_admin_password(
        school_id=school_id, 
        super_admin_id=actor_id, 
        new_password=new_password, 
        ip_address=ip_address
    )
    return jsonify(payload), status_code


@school_bp.route('/api/schools/<school_id>/teachers', methods=['GET'])
@require_role('SUPER_ADMIN')
def get_school_teachers_super_admin(school_id):
    """Returns the list of teachers for a specific school (SUPER_ADMIN only)."""
    # 100 limit is fine for a quick list in the UI, if more they can be paged later.
    status_code, payload = get_teachers(page=1, limit=1000, school_id=school_id)
    return jsonify(payload), status_code


@school_bp.route('/api/schools/<school_id>/deactivate', methods=['POST'])
@require_role('SUPER_ADMIN')
def deactivate_school_route(school_id):
    """
    Deactivates an ACTIVE school (ACTIVE -> INACTIVE) (SUPER_ADMIN only).
    POST /api/schools/<school_id>/deactivate
    Payload: { "reason": "Reason string" }
    """
    data = request.get_json(silent=True) or {}
    reason = data.get('reason')
    actor_id = getattr(g, 'current_user', {}).get('id')
    ip_address = request.remote_addr

    status_code, payload = deactivate_school(school_id, actor_id=actor_id, reason=reason, ip_address=ip_address)
    return jsonify(payload), status_code


@school_bp.route('/api/schools/<school_id>/reactivate', methods=['POST'])
@require_role('SUPER_ADMIN')
def reactivate_school_route(school_id):
    """
    Reactivates an INACTIVE school (INACTIVE -> ACTIVE) (SUPER_ADMIN only).
    POST /api/schools/<school_id>/reactivate
    """
    actor_id = getattr(g, 'current_user', {}).get('id')
    ip_address = request.remote_addr

    status_code, payload = reactivate_school(school_id, actor_id=actor_id, ip_address=ip_address)
    return jsonify(payload), status_code
