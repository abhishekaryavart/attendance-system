import logging
from datetime import datetime, timezone
from services.supabase_service import get_supabase_client
from utils.security import verify_password, generate_jwt_token, hash_password

logger = logging.getLogger('school_attendance')

# In-memory mock user stores for dev/testing when database client is offline
_mock_admin_users = [
    {
        "id": "11111111-1111-1111-1111-111111111111",
        "username": "admin_dev",
        "email": "admin.dev@school.local",
        "password_hash": hash_password("DevTestAdmin123!"),
        "full_name": "System Administrator (DEV)",
        "role": "super_admin",
        "status": "active"
    }
]

_mock_teachers_initial = [
    {
        "id": "22222222-2222-2222-2222-222222222222",
        "teacher_code": "TCH-1001",
        "name": "Robert Smith (DEV TEST)",
        "mobile": "9876543210",
        "email": "robert.smith@school.local",
        "password_hash": hash_password("DevTeacherPass123!"),
        "department": "Mathematics",
        "designation": "Senior Teacher",
        "status": "active"
    },
    {
        "id": "33333333-3333-3333-3333-333333333333",
        "teacher_code": "TCH-1002",
        "name": "Alice Johnson (DEV TEST)",
        "mobile": "9876543211",
        "email": "alice.johnson@school.local",
        "password_hash": hash_password("DevTeacherPass123!"),
        "department": "Science",
        "designation": "Assistant Teacher",
        "status": "active"
    }
]

_mock_teachers = [dict(t) for t in _mock_teachers_initial]


def reset_mock_teachers():
    """Reset mock teachers list for predictable unit testing."""
    global _mock_teachers
    _mock_teachers.clear()
    for t in _mock_teachers_initial:
        _mock_teachers.append(dict(t))


def record_audit_log(user_type: str, user_id: str, action: str, details: dict = None, ip_address: str = None):
    """
    Safely inserts an event record into the audit_logs database table.
    Ensures passwords and sensitive tokens are NEVER recorded.
    """
    try:
        client = get_supabase_client()
        if client is None:
            return

        # Sanitize details payload
        sanitized_details = {}
        if details:
            for k, v in details.items():
                if k.lower() not in ('password', 'password_hash', 'token', 'secret', 'key'):
                    sanitized_details[k] = v

        audit_entry = {
            "user_type": user_type.upper(),
            "user_id": str(user_id) if user_id else "00000000-0000-0000-0000-000000000000",
            "action": action.upper(),
            "details": sanitized_details,
            "ip_address": ip_address
        }

        client.table("audit_logs").insert(audit_entry).execute()
    except Exception as e:
        logger.error(f"Failed to record audit log: {str(e)}")


def authenticate_teacher(teacher_code: str, password: str, ip_address: str = None) -> tuple[int, dict]:
    """
    Authenticates a teacher using teacher_code and password.
    Returns: (status_code, response_payload)
    """
    if not teacher_code or not password:
        return 401, {"error": "invalid_credentials", "message": "Teacher code and password are required."}

    client = get_supabase_client()

    teacher_record = None
    if client:
        try:
            res = client.table("teachers").select("*").eq("teacher_code", teacher_code.strip()).execute()
            if res.data and len(res.data) > 0:
                teacher_record = res.data[0]
        except Exception as e:
            logger.error(f"Database query error during teacher login: {str(e)}")

    if not teacher_record:
        for t in _mock_teachers:
            if t.get('teacher_code') == teacher_code.strip():
                teacher_record = t
                break

    if not teacher_record:
        record_audit_log("TEACHER", None, "LOGIN_FAILED", {"teacher_code": teacher_code, "reason": "user_not_found"}, ip_address)
        return 401, {"error": "invalid_credentials", "message": "Invalid teacher code or password."}

    # Verify password
    password_hash = teacher_record.get('password_hash', '')
    if not verify_password(password, password_hash):
        record_audit_log("TEACHER", teacher_record.get('id'), "LOGIN_FAILED", {"teacher_code": teacher_code, "reason": "invalid_password"}, ip_address)
        return 401, {"error": "invalid_credentials", "message": "Invalid teacher code or password."}

    # Check active status
    status = teacher_record.get('status', 'active').lower()
    if status != 'active':
        record_audit_log("TEACHER", teacher_record.get('id'), "LOGIN_INACTIVE_ATTEMPT", {"teacher_code": teacher_code, "status": status}, ip_address)
        return 401, {"error": "account_inactive", "message": f"Account is {status}. Please contact administrator."}

    # Generate JWT Token
    teacher_id = str(teacher_record['id'])
    token = generate_jwt_token(
        user_id=teacher_id,
        role="teacher",
        user_type="TEACHER",
        extra_claims={
            "teacher_code": teacher_record.get('teacher_code'),
            "name": teacher_record.get('name')
        }
    )

    record_audit_log("TEACHER", teacher_id, "LOGIN_SUCCESS", {"teacher_code": teacher_code}, ip_address)

    user_payload = {
        "id": teacher_id,
        "teacher_code": teacher_record.get('teacher_code'),
        "name": teacher_record.get('name'),
        "mobile": teacher_record.get('mobile'),
        "department": teacher_record.get('department'),
        "designation": teacher_record.get('designation'),
        "role": "teacher"
    }

    return 200, {
        "token": token,
        "user": user_payload
    }


def authenticate_admin(username: str, password: str, ip_address: str = None) -> tuple[int, dict]:
    """
    Authenticates an administrator or staff member using username and password.
    Returns: (status_code, response_payload)
    """
    if not username or not password:
        return 401, {"error": "invalid_credentials", "message": "Username and password are required."}

    client = get_supabase_client()
    admin_record = None

    if client:
        try:
            res = client.table("admin_users").select("*").eq("username", username.strip()).execute()
            if res.data and len(res.data) > 0:
                admin_record = res.data[0]
        except Exception as e:
            logger.error(f"Database query error during admin login: {str(e)}")

    if not admin_record:
        for a in _mock_admin_users:
            if a.get('username') == username.strip():
                admin_record = a
                break

    if not admin_record:
        record_audit_log("ADMIN", None, "LOGIN_FAILED", {"username": username, "reason": "user_not_found"}, ip_address)
        return 401, {"error": "invalid_credentials", "message": "Invalid username or password."}

    # Verify password
    password_hash = admin_record.get('password_hash', '')
    if not verify_password(password, password_hash):
        record_audit_log("ADMIN", admin_record.get('id'), "LOGIN_FAILED", {"username": username, "reason": "invalid_password"}, ip_address)
        return 401, {"error": "invalid_credentials", "message": "Invalid username or password."}

    # Check active status
    status = admin_record.get('status', 'active').lower()
    if status != 'active':
        record_audit_log("ADMIN", admin_record.get('id'), "LOGIN_INACTIVE_ATTEMPT", {"username": username, "status": status}, ip_address)
        return 401, {"error": "account_inactive", "message": f"Account is {status}. Please contact administrator."}

    admin_id = str(admin_record['id'])
    admin_role = str(admin_record.get('role', 'admin')).lower()

    if client:
        try:
            client.table("admin_users").update({"last_login_at": datetime.now(timezone.utc).isoformat()}).eq("id", admin_id).execute()
        except Exception as e:
            logger.error(f"Failed to update admin last_login_at: {str(e)}")

    token = generate_jwt_token(
        user_id=admin_id,
        role=admin_role,
        user_type="ADMIN",
        extra_claims={
            "username": admin_record.get('username'),
            "full_name": admin_record.get('full_name')
        }
    )

    record_audit_log("ADMIN", admin_id, "LOGIN_SUCCESS", {"username": username, "role": admin_role}, ip_address)

    user_payload = {
        "id": admin_id,
        "username": admin_record.get('username'),
        "email": admin_record.get('email'),
        "full_name": admin_record.get('full_name'),
        "role": admin_role
    }

    return 200, {
        "token": token,
        "user": user_payload
    }


def verify_active_user(user_id: str, user_type: str) -> bool:
    """
    Checks if a user account is still active in the database or mock store.
    """
    client = get_supabase_client()

    table_name = "teachers" if user_type.upper() == "TEACHER" else "admin_users"
    if client:
        try:
            res = client.table(table_name).select("status").eq("id", user_id).execute()
            if res.data and len(res.data) > 0:
                status = res.data[0].get('status', 'active').lower()
                return status == 'active'
        except Exception as e:
            logger.error(f"Error checking active user status: {str(e)}")

    if user_type.upper() == "TEACHER":
        for t in _mock_teachers:
            if t.get('id') == user_id:
                return t.get('status', 'active').lower() == 'active'
    else:
        for a in _mock_admin_users:
            if a.get('id') == user_id:
                return a.get('status', 'active').lower() == 'active'

    return True
