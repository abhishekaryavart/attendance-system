from flask import Blueprint, request, jsonify, g
from services.qr_service import generate_qr_session, get_current_qr_session
from utils.security import require_role, validate_school_access

qr_bp = Blueprint('qr', __name__)


@qr_bp.route('/api/qr/generate', methods=['POST'])
@require_role('QR_OPERATOR')
def generate_qr():
    """
    Generate Dynamic QR Session Endpoint.
    POST /api/qr/generate
    Requires: QR_OPERATOR, TEACHER_ADMIN, or SUPER_ADMIN authentication.
    Payload: {"mode": "IN"} or {"mode": "OUT"}
    """
    data = request.get_json(silent=True) or {}
    requested_school_id = data.get('school_id') or data.get('school_code')
    school_id, err_resp, err_code = validate_school_access(requested_school_id)
    if err_resp:
        return jsonify(err_resp), err_code

    admin_id = g.current_user['user_id']
    from services.auth_service import verify_active_user
    if not verify_active_user(admin_id, "ADMIN"):
        return jsonify({"error": "account_inactive", "message": "QR Operator account is deactivated."}), 401

    mode = data.get('mode', '')

    if not mode or not isinstance(mode, str):
        return jsonify({
            "error": "invalid_mode",
            "message": "Mode parameter is required and must be 'IN' or 'OUT'."
        }), 400

    ip_address = request.remote_addr

    status_code, payload = generate_qr_session(mode, admin_id, school_id=school_id, ip_address=ip_address)
    return jsonify(payload), status_code


@qr_bp.route('/api/qr/current', methods=['GET'])
@require_role('QR_OPERATOR')
def get_current_qr():
    """
    Get Currently Active QR Session Endpoint.
    GET /api/qr/current?mode=IN
    Requires: QR_OPERATOR, TEACHER_ADMIN, or SUPER_ADMIN authentication.
    """
    requested_school_id = request.args.get('school_id') or request.args.get('school_code')
    school_id, err_resp, err_code = validate_school_access(requested_school_id)
    if err_resp:
        return jsonify(err_resp), err_code

    admin_id = g.current_user['user_id']
    from services.auth_service import verify_active_user
    if not verify_active_user(admin_id, "ADMIN"):
        return jsonify({"error": "account_inactive", "message": "QR Operator account is deactivated."}), 401

    mode = request.args.get('mode', '')

    if not mode or not isinstance(mode, str):
        return jsonify({
            "error": "invalid_mode",
            "message": "Query parameter 'mode' is required and must be 'IN' or 'OUT'."
        }), 400

    status_code, payload = get_current_qr_session(mode, school_id=school_id)
    return jsonify(payload), status_code
