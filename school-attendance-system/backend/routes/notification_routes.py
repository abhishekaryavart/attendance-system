from flask import Blueprint, request, jsonify, g
from utils.security import require_role, require_auth
from services.notification_service import (
    create_notification,
    preview_notification_targets,
    get_my_notifications,
    mark_notification_read,
    get_unread_count,
    mark_all_read,
)
from services.supabase_service import get_supabase_client

notification_bp = Blueprint('notification', __name__)


# ─────────────────────────────────────────────────────────────────────────────
# SUPER-ADMIN: send / preview / history
# ─────────────────────────────────────────────────────────────────────────────

@notification_bp.route('/api/admin/notifications/preview', methods=['POST'])
@require_role('SUPER_ADMIN')
def notification_preview():
    data = request.get_json(silent=True) or {}
    school_scope         = str(data.get('school_scope', '')).strip()
    recipient_type       = str(data.get('recipient_type', '')).strip()
    selected_teacher_ids = data.get('selected_teacher_ids', [])

    if not school_scope or not recipient_type:
        return jsonify({"error": "invalid_request", "message": "school_scope and recipient_type are required."}), 400

    status_code, payload = preview_notification_targets(school_scope, recipient_type, selected_teacher_ids)
    return jsonify(payload), status_code


@notification_bp.route('/api/admin/notifications/send', methods=['POST'])
@require_role('SUPER_ADMIN')
def send_notification():
    data     = request.get_json(silent=True) or {}
    actor_id = g.current_user.get('user_id')
    status_code, payload = create_notification(data, actor_id)

    if status_code == 201:
        from services.audit_service import record_audit_event
        record_audit_event(
            "NOTIFICATION_SENT", "NOTIFICATION", "SUCCESS", "INFO",
            actor_user_id=actor_id,
            school_id=data.get('school_scope'),
            ip_address=request.remote_addr,
            details={
                "recipient_type": data.get('recipient_type'),
                "count": payload.get('recipient_count'),
            },
        )

    return jsonify(payload), status_code


@notification_bp.route('/api/admin/notifications/history', methods=['GET'])
@require_role('SUPER_ADMIN')
def get_notification_history():
    client = get_supabase_client()
    try:
        res = client.table('notifications').select('*').order('created_at', desc=True).limit(50).execute()
        return jsonify({"data": res.data if res.data else []}), 200
    except Exception as e:
        return jsonify({"error": "internal_error", "message": str(e)}), 500


# ─────────────────────────────────────────────────────────────────────────────
# TEACHER / any authenticated user: read their own notifications
# ─────────────────────────────────────────────────────────────────────────────

@notification_bp.route('/api/notifications', methods=['GET'])
@require_auth
def get_my_notifications_route():
    """Returns notifications for the currently authenticated user (teacher or admin)."""
    user_id = g.current_user.get('user_id')
    if not user_id:
        return jsonify({"error": "unauthorized", "message": "Could not resolve user identity."}), 401

    status_code, payload = get_my_notifications(user_id)
    return jsonify(payload), status_code


@notification_bp.route('/api/notifications/unread-count', methods=['GET'])
@require_auth
def get_unread_count_route():
    """Returns the count of unread notifications for the authenticated user."""
    user_id = g.current_user.get('user_id')
    if not user_id:
        return jsonify({"error": "unauthorized", "message": "Could not resolve user identity."}), 401

    status_code, payload = get_unread_count(user_id)
    return jsonify(payload), status_code


@notification_bp.route('/api/notifications/<notif_id>/read', methods=['POST', 'PATCH'])
@require_auth
def mark_notification_read_route(notif_id):
    """Marks a specific notification as read for the authenticated user."""
    user_id = g.current_user.get('user_id')
    if not user_id:
        return jsonify({"error": "unauthorized", "message": "Could not resolve user identity."}), 401

    status_code, payload = mark_notification_read(notif_id, user_id)
    return jsonify(payload), status_code


@notification_bp.route('/api/notifications/mark-all-read', methods=['POST', 'PATCH'])
@require_auth
def mark_all_read_route():
    """Marks all notifications as read for the authenticated user."""
    user_id = g.current_user.get('user_id')
    if not user_id:
        return jsonify({"error": "unauthorized", "message": "Could not resolve user identity."}), 401

    status_code, payload = mark_all_read(user_id)
    return jsonify(payload), status_code
