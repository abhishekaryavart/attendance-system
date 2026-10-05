import secrets
import logging
from datetime import datetime, timedelta, timezone
from services.supabase_service import get_supabase_client
from services.auth_service import record_audit_log
from utils.security import hash_token

logger = logging.getLogger('school_attendance')

# In-memory store for dev/testing mode when database client is not configured
_mock_qr_sessions = []


def reset_mock_qr_sessions():
    """Reset in-memory mock QR sessions in-place (useful during unit tests)."""
    global _mock_qr_sessions
    _mock_qr_sessions.clear()


def generate_qr_session(mode: str, admin_id: str, school_id: str = None, ip_address: str = None) -> tuple[int, dict]:
    """
    Generates a new dynamic QR session for IN or OUT attendance scoped to a school.

    Rules:
    - Mode must be strictly 'IN' or 'OUT'.
    - Deactivates previous active QR sessions for that specific mode and school.
    - Generates 32-byte cryptographically secure random token string.
    - Computes token_hash = SHA256(raw_token) for database storage.
    - Expiration is set to server-side UTC issued_at + 60 seconds.
    - Returns raw token ONLY in caller API response payload. Never logs raw token.

    Returns:
        tuple: (status_code, response_dict)
    """
    if not mode or not isinstance(mode, str) or mode.strip().upper() not in ('IN', 'OUT'):
        return 400, {
            "error": "invalid_mode",
            "message": "Mode is required and must be either 'IN' or 'OUT'."
        }

    normalized_mode = mode.strip().upper()
    effective_school_id = str(school_id).strip() if school_id else "a0000000-0000-0000-0000-000000001001"

    # Generate cryptographically secure random raw token (urlsafe 32 bytes)
    raw_token = secrets.token_urlsafe(32)
    token_hash = hash_token(raw_token)

    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(seconds=60)

    client = get_supabase_client()
    session_id = None

    if client:
        try:
            # 1. Deactivate previous active QR sessions for this mode and school
            client.table("qr_sessions").update({"is_active": False}).eq("mode", normalized_mode).eq("school_id", effective_school_id).eq("is_active", True).execute()

            # 2. Insert new active QR session
            new_session = {
                "school_id": effective_school_id,
                "mode": normalized_mode,
                "token_hash": token_hash,
                "issued_at": now.isoformat(),
                "expires_at": expires_at.isoformat(),
                "is_active": True
            }

            res = client.table("qr_sessions").insert(new_session).execute()
            if res.data and len(res.data) > 0:
                session_id = res.data[0].get('id')
        except Exception as e:
            logger.error(f"Error creating QR session in database: {str(e)}")

    # Fallback to mock session tracking if DB client is not configured
    if not session_id:
        import uuid
        session_id = str(uuid.uuid4())
        # Deactivate previous mock sessions for this mode and school
        for sess in _mock_qr_sessions:
            if sess['mode'] == normalized_mode and sess.get('school_id', effective_school_id) == effective_school_id:
                sess['is_active'] = False

        _mock_qr_sessions.append({
            "id": session_id,
            "school_id": effective_school_id,
            "mode": normalized_mode,
            "token_hash": token_hash,
            "issued_at": now.isoformat(),
            "expires_at": expires_at.isoformat(),
            "is_active": True
        })

    # Log audit log (omits raw_token and token_hash)
    record_audit_log(
        user_type="ADMIN",
        user_id=admin_id,
        action="QR_GENERATED",
        details={"mode": normalized_mode, "qr_session_id": session_id, "school_id": effective_school_id},
        ip_address=ip_address,
        school_id=effective_school_id
    )

    return 200, {
        "session_id": session_id,
        "school_id": effective_school_id,
        "mode": normalized_mode,
        "token": raw_token,
        "issued_at": now.isoformat(),
        "expires_at": expires_at.isoformat(),
        "expires_in": 60
    }


def get_current_qr_session(mode: str, school_id: str = None) -> tuple[int, dict]:
    """
    Retrieves the currently active, non-expired QR session state for a mode and school.
    Does NOT expose token_hash or raw_token.
    """
    if not mode or not isinstance(mode, str) or mode.strip().upper() not in ('IN', 'OUT'):
        return 400, {
            "error": "invalid_mode",
            "message": "Mode parameter is required and must be either 'IN' or 'OUT'."
        }

    normalized_mode = mode.strip().upper()
    now = datetime.now(timezone.utc)
    effective_school_id = str(school_id).strip() if school_id else "a0000000-0000-0000-0000-000000001001"

    client = get_supabase_client()
    session = None

    if client:
        try:
            res = client.table("qr_sessions").select("*").eq("mode", normalized_mode).eq("school_id", effective_school_id).eq("is_active", True).order("created_at", desc=True).limit(1).execute()
            if res.data and len(res.data) > 0:
                session = res.data[0]
        except Exception as e:
            logger.error(f"Error querying active QR session: {str(e)}")

    if not session:
        # Check mock store
        for sess in reversed(_mock_qr_sessions):
            if sess['mode'] == normalized_mode and sess.get('school_id', effective_school_id) == effective_school_id and sess['is_active']:
                session = sess
                break

    if not session:
        return 200, {
            "active": False,
            "mode": normalized_mode,
            "school_id": effective_school_id,
            "message": f"No active {normalized_mode} QR session currently exists."
        }

    # Verify server-side expiration
    expires_at_str = session.get('expires_at')
    expires_at = datetime.fromisoformat(expires_at_str.replace('Z', '+00:00')) if isinstance(expires_at_str, str) else expires_at_str

    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)

    remaining_seconds = int((expires_at - now).total_seconds())

    if remaining_seconds <= 0 or not session.get('is_active', False):
        return 200, {
            "active": False,
            "mode": normalized_mode,
            "school_id": effective_school_id,
            "message": f"The active {normalized_mode} QR session has expired."
        }

    return 200, {
        "active": True,
        "session_id": session.get('id'),
        "school_id": effective_school_id,
        "mode": normalized_mode,
        "issued_at": session.get('issued_at'),
        "expires_at": session.get('expires_at'),
        "expires_in": remaining_seconds
    }


def validate_qr_token(raw_token: str, expected_mode: str = None, expected_school_id: str = None) -> tuple[bool, str, dict | None]:
    """
    Validates a raw QR token against stored SHA-256 hash, server-side expiration, and expected school_id.

    Returns:
        tuple: (is_valid, error_code, session_dict)
    """
    if not raw_token:
        return False, "missing_token", None

    token_hash = hash_token(raw_token)
    client = get_supabase_client()
    session = None

    if client:
        try:
            res = client.table("qr_sessions").select("*").eq("token_hash", token_hash).execute()
            if res.data and len(res.data) > 0:
                session = res.data[0]
        except Exception as e:
            logger.error(f"Error querying QR session for token validation: {str(e)}")

    if not session:
        for sess in _mock_qr_sessions:
            if sess['token_hash'] == token_hash:
                session = sess
                break

    if not session:
        return False, "invalid_token", None

    if not session.get('is_active', False):
        return False, "inactive_session", session

    if expected_mode and session.get('mode', '').upper() != expected_mode.upper():
        return False, "mode_mismatch", session

    # Cross-tenant school mismatch check
    qr_school_id = session.get('school_id')
    if expected_school_id and qr_school_id and str(qr_school_id).strip() != str(expected_school_id).strip():
        return False, "school_mismatch", session

    # Check active status of QR session's school
    from services.auth_service import is_school_active
    if qr_school_id and not is_school_active(qr_school_id):
        return False, "school_inactive", session

    # Check expiration timestamp
    now = datetime.now(timezone.utc)
    expires_at_str = session.get('expires_at')
    expires_at = datetime.fromisoformat(expires_at_str.replace('Z', '+00:00')) if isinstance(expires_at_str, str) else expires_at_str

    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)

    if now >= expires_at:
        return False, "expired_token", session

    return True, "valid", session
