from flask import Blueprint, request, jsonify, g
from services.qr_service import generate_qr_session, get_current_qr_session
from utils.security import require_role

qr_bp = Blueprint('qr', __name__)


@qr_bp.route('/api/qr/generate', methods=['POST'])
@require_role('admin')
def generate_qr():
    """
    Generate Dynamic QR Session Endpoint.
    POST /api/qr/generate
    Requires: Admin/Staff authentication.
    Payload: {"mode": "IN"} or {"mode": "OUT"}
    """
    data = request.get_json(silent=True) or {}
    mode = data.get('mode', '')

    if not mode or not isinstance(mode, str):
        return jsonify({
            "error": "invalid_mode",
            "message": "Mode parameter is required and must be 'IN' or 'OUT'."
        }), 400

    admin_id = g.current_user['user_id']
    ip_address = request.remote_addr

    status_code, payload = generate_qr_session(mode, admin_id, ip_address)
    return jsonify(payload), status_code


@qr_bp.route('/api/qr/current', methods=['GET'])
@require_role('admin')
def get_current_qr():
    """
    Get Currently Active QR Session Endpoint.
    GET /api/qr/current?mode=IN
    Requires: Admin/Staff authentication.
    """
    mode = request.args.get('mode', '')

    if not mode or not isinstance(mode, str):
        return jsonify({
            "error": "invalid_mode",
            "message": "Query parameter 'mode' is required and must be 'IN' or 'OUT'."
        }), 400

    status_code, payload = get_current_qr_session(mode)
    return jsonify(payload), status_code
