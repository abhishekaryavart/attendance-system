from flask import Blueprint, request, jsonify, g
from services.auth_service import authenticate_teacher, verify_active_user
from utils.security import require_auth, require_role

auth_bp = Blueprint('auth', __name__)


@auth_bp.route('/api/auth/login', methods=['POST'])
def teacher_login():
    """
    Teacher Login Endpoint.
    POST /api/auth/login
    Input: {"teacher_code": "...", "password": "..."}
    """
    data = request.get_json(silent=True) or {}
    teacher_code = (data.get('teacher_code') or data.get('username') or '').strip()
    password = data.get('password', '')

    if not teacher_code or not password:
        return jsonify({
            "error": "invalid_credentials",
            "message": "Both teacher_code and password are required."
        }), 401

    ip_address = request.remote_addr
    status_code, payload = authenticate_teacher(teacher_code, password, ip_address)
    return jsonify(payload), status_code


@auth_bp.route('/api/auth/me', methods=['GET'])
@require_auth
def get_current_user_profile():
    """
    Get Current Authenticated Profile Endpoint.
    GET /api/auth/me
    Protected: Accessible by authenticated Teachers and Admins.
    """
    current_user = g.current_user
    user_id = current_user['user_id']
    user_type = current_user['user_type']

    if not verify_active_user(user_id, user_type):
        return jsonify({
            "error": "account_inactive",
            "message": "User account has been deactivated."
        }), 401

    return jsonify({
        "success": True,
        "user": {
            "id": user_id,
            "role": current_user['role'],
            "user_type": user_type,
            "claims": current_user['claims']
        }
    }), 200


@auth_bp.route('/api/auth/teacher-only-test', methods=['GET'])
@require_role('teacher')
def teacher_only_test():
    """
    Test endpoint requiring Teacher role.
    GET /api/auth/teacher-only-test
    """
    return jsonify({
        "status": "ok",
        "message": "Teacher access granted.",
        "user_id": g.current_user['user_id']
    }), 200

@auth_bp.route('/api/auth/change-password', methods=['POST'])
@require_auth
def change_password_route():
    """
    Change Password Endpoint.
    POST /api/auth/change-password
    Requires: Authenticated JWT.
    Payload: {"current_password": "...", "new_password": "..."}
    """
    data = request.get_json(silent=True) or {}
    current_pw = data.get('current_password') or data.get('old_password')
    new_pw = data.get('new_password')
    
    user_id = g.current_user['user_id']
    user_type = g.current_user['user_type']
    ip_address = request.remote_addr
    
    from services.auth_service import change_password
    status_code, payload = change_password(user_id, user_type, current_pw, new_pw, ip_address)
    return jsonify(payload), status_code
