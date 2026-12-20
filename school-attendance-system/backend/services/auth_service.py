import logging
from datetime import datetime, timezone
from services.supabase_service import get_supabase_client
from utils.security import verify_password, generate_jwt_token, hash_password

logger = logging.getLogger('school_attendance')

import os
from flask import current_app, has_app_context


def is_mock_allowed() -> bool:
    """Ensure mock fallback is never accidentally used in production."""
    if os.getenv('FLASK_ENV', 'development').lower() == 'production':
        return False
    if has_app_context() and not current_app.config.get('TESTING', False) and current_app.config.get('DEBUG', True) is False:
        return False
    return True

# In-memory mock user stores for dev/testing when database client is offline
_mock_admin_users_initial = [
    {
        "id": "11111111-1111-1111-1111-111111111111",
        "school_id": "a0000000-0000-0000-0000-000000001001",
        "username": "admin_dev",
        "email": "admin.dev@school.local",
        "password_hash": hash_password("DevTestAdmin123!"),
        "full_name": "System Administrator (DEV)",
        "role": "SUPER_ADMIN",
        "status": "active"
    },
    {
        "id": "11111111-1111-1111-1111-222222222222",
        "school_id": "a0000000-0000-0000-0000-000000001001",
        "username": "teacher_admin_ngas",
        "email": "teacher.admin@ngas.local",
        "password_hash": hash_password("DevTestAdmin123!"),
        "full_name": "NGAS Teacher Admin",
        "role": "TEACHER_ADMIN",
        "status": "active"
    },
    {
        "id": "11111111-1111-1111-1111-333333333333",
        "school_id": "a0000000-0000-0000-0000-000000001001",
        "username": "qr_operator_ngas",
        "email": "qr.operator@ngas.local",
        "password_hash": hash_password("DevTestAdmin123!"),
        "full_name": "NGAS QR Operator",
        "role": "QR_OPERATOR",
        "status": "active"
    }
]

_mock_admin_users = [dict(a) for a in _mock_admin_users_initial]

_mock_teachers_initial = [
    {
        "id": "22222222-2222-2222-2222-222222222222",
        "school_id": "a0000000-0000-0000-0000-000000001001",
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
        "school_id": "a0000000-0000-0000-0000-000000001001",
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

_mock_schools_initial = [
    {
        "id": "a0000000-0000-0000-0000-000000001001",
        "school_code": "NGAS-1001",
        "school_name": "New Guru Ashram Public School",
        "status": "ACTIVE",
        "contact_person_name": "NGAS Admin",
        "official_email": "admin.dev@school.local",
        "official_phone": "9876543210",
        "address": "Main Campus",
        "city": "Delhi",
        "state": "Delhi",
        "pincode": "110001"
    }
]

_mock_schools = [dict(s) for s in _mock_schools_initial]

_mock_teachers = [dict(t) for t in _mock_teachers_initial]


def reset_mock_teachers():
    """Reset mock stores list for predictable unit testing."""
    global _mock_teachers, _mock_admin_users, _mock_schools
    _mock_teachers.clear()
    for t in _mock_teachers_initial:
        _mock_teachers.append(dict(t))
    _mock_admin_users.clear()
    for a in _mock_admin_users_initial:
        _mock_admin_users.append(dict(a))
    _mock_schools.clear()
    for s in _mock_schools_initial:
        _mock_schools.append(dict(s))


from services.audit_service import record_audit_event

def record_audit_log(user_type: str, user_id: str, action: str, details: dict = None, ip_address: str = None, school_id: str = None):
    """
    Safely inserts an event record into the audit_logs database table.
    Redirected to centralized audit service.
    """
    try:
        # Determine success or failure based on action
        result = "SUCCESS"
        severity = "INFO"
        if "FAILED" in action or "REVOKED" in action or "EXPIRED" in action:
            result = "FAILURE"
            severity = "WARNING"
            
        category = "AUTHENTICATION"
        if "ATTENDANCE" in action or action in ("ABSENT_TO_SP", "MARKED_SPECIAL_ATTENDANCE"):
            category = "ATTENDANCE"
        elif "USER" in action or "ROLE" in action or "TEACHER" in action:
            category = "USER_MANAGEMENT"
        elif "PASSWORD" in action:
            category = "PASSWORD"
        elif "SCHOOL" in action:
            category = "SCHOOL_MANAGEMENT"
        elif "NOTIFICATION" in action:
            category = "NOTIFICATION"
            
        record_audit_event(
            event_type=action.upper(),
            category=category,
            result=result,
            severity=severity,
            user_id=user_id,
            user_type=user_type,
            actor_user_id=user_id,
            school_id=school_id,
            ip_address=ip_address,
            details=details
        )
    except Exception as e:
        logger.error(f"Failed to record audit log stub: {str(e)}")


def is_school_active(school_id: str) -> bool:
    """Checks if a school is active in the database or mock context."""
    if not school_id:
        return True
    client = get_supabase_client()
    if client:
        try:
            res = client.table("schools").select("status").eq("id", str(school_id).strip()).execute()
            if res.data and len(res.data) > 0:
                status = str(res.data[0].get('status', 'ACTIVE')).upper()
                return status == 'ACTIVE'
            if not is_mock_allowed():
                return False
        except Exception as e:
            logger.error(f"Error checking school active status: {str(e)}")
            if not is_mock_allowed():
                return False
    elif not is_mock_allowed():
        return False

    if is_mock_allowed():
        for s in _mock_schools:
            if s.get('id') == str(school_id).strip():
                status = str(s.get('status', 'ACTIVE')).upper()
                return status == 'ACTIVE'

    return True


def authenticate_teacher(teacher_code: str, password: str, ip_address: str = None) -> tuple[int, dict]:
    """
    Authenticates a teacher using teacher_code and password.
    Returns: (status_code, response_payload)
    """
    if not teacher_code or not password:
        return 401, {"error": "invalid_credentials", "message": "Teacher code and password are required."}

    try:
        client = get_supabase_client()
    except Exception as e:
        logger.error(f"PostgreSQL connection failed during teacher login: {e}")
        return 503, {"error": "database_unavailable", "message": "The system database is currently offline or unreachable."}

    teacher_record = None
    if client:
        try:
            res = client.table("teachers").select("*").eq("teacher_code", teacher_code.strip()).execute()
            if res.data and len(res.data) > 0:
                teacher_record = res.data[0]
        except Exception as e:
            logger.error(f"Database query error during teacher login: {str(e)}")
    elif not is_mock_allowed():
        return 503, {"error": "database_unavailable", "message": "The system database is currently offline or unreachable."}

    if not teacher_record and is_mock_allowed():
        for t in _mock_teachers:
            if t.get('teacher_code') == teacher_code.strip():
                teacher_record = t
                break

    if not teacher_record:
        record_audit_log("TEACHER", None, "LOGIN_FAILED", {"teacher_code": teacher_code, "reason": "user_not_found"}, ip_address)
        return 401, {"error": "invalid_credentials", "message": "Invalid teacher code or password."}

    school_id = teacher_record.get('school_id')
    
    # Check brute force limit
    from services.audit_service import detect_brute_force, record_audit_event
    if detect_brute_force(ip_address, teacher_record.get('id')):
        record_audit_event("REPEATED_LOGIN_FAILURE", category="SECURITY", result="BLOCKED", severity="HIGH", user_id=teacher_record.get('id'), ip_address=ip_address, school_id=school_id, details={"reason": "brute_force"})
        return 429, {"error": "rate_limit", "message": "Too many failed login attempts. Suspicious activity detected."}

    # Verify password
    password_hash = teacher_record.get('password_hash', '')
    if not verify_password(password, password_hash):
        record_audit_log("TEACHER", teacher_record.get('id'), "LOGIN_FAILED", {"teacher_code": teacher_code, "reason": "invalid_password"}, ip_address, school_id=school_id)
        return 401, {"error": "invalid_credentials", "message": "Invalid teacher code or password."}

    # Check active status
    status = (teacher_record.get('status') or 'active').lower()
    if status != 'active':
        record_audit_log("TEACHER", teacher_record.get('id'), "LOGIN_INACTIVE_ATTEMPT", {"teacher_code": teacher_code, "status": status}, ip_address, school_id=school_id)
        return 401, {"error": "account_inactive", "message": f"Account is {status}. Please contact administrator."}

    # Check school active status
    if school_id and not is_school_active(school_id):
        record_audit_log("TEACHER", teacher_record.get('id'), "LOGIN_SCHOOL_INACTIVE", {"teacher_code": teacher_code, "school_id": school_id}, ip_address, school_id=school_id)
        return 401, {"error": "account_inactive", "message": "School account is inactive. Please contact administrator."}

    # Generate JWT Token with school_id
    teacher_id = str(teacher_record['id'])
    token = generate_jwt_token(
        user_id=teacher_id,
        role="TEACHER",
        user_type="TEACHER",
        school_id=school_id,
        extra_claims={
            "teacher_code": teacher_record.get('teacher_code'),
            "name": teacher_record.get('name')
        }
    )

    record_audit_log("TEACHER", teacher_id, "LOGIN_SUCCESS", {"teacher_code": teacher_code}, ip_address, school_id=school_id)

    user_payload = {
        "id": teacher_id,
        "school_id": school_id,
        "teacher_code": teacher_record.get('teacher_code'),
        "name": teacher_record.get('name'),
        "mobile": teacher_record.get('mobile'),
        "department": teacher_record.get('department'),
        "designation": teacher_record.get('designation'),
        "role": "TEACHER"
    }

    return 200, {
        "token": token,
        "user": user_payload
    }


def map_admin_role(raw_role: str) -> str:
    """Maps legacy admin roles to Phase 2B RBAC roles."""
    if not raw_role:
        return "TEACHER_ADMIN"
    r = str(raw_role).strip().lower()
    if r in ('super_admin', 'superadmin'):
        return "SUPER_ADMIN"
    elif r in ('admin', 'teacher_admin', 'teacheradmin'):
        return "TEACHER_ADMIN"
    elif r in ('staff', 'qr_operator', 'qroperator', 'operator'):
        return "QR_OPERATOR"
    elif r in ('qr_staff',):
        return "QR_STAFF"
    return "TEACHER_ADMIN"


def authenticate_admin(username: str, password: str, ip_address: str = None) -> tuple[int, dict]:
    """
    Authenticates an administrator, teacher admin, or QR operator using username and password.
    Returns: (status_code, response_payload)
    """
    if not username or not password:
        return 401, {"error": "invalid_credentials", "message": "Username and password are required."}

    try:
        client = get_supabase_client()
    except Exception as e:
        logger.error(f"PostgreSQL connection failed during admin login: {e}")
        return 503, {"error": "database_unavailable", "message": "The system database is currently offline or unreachable."}

    admin_record = None

    if client:
        try:
            res = client.table("admin_users").select("*").eq("username", username.strip()).execute()
            if res.data and len(res.data) > 0:
                admin_record = res.data[0]
        except Exception as e:
            logger.error(f"Database query error during admin login: {str(e)}")
    elif not is_mock_allowed():
        return 503, {"error": "database_unavailable", "message": "The system database is currently offline or unreachable."}

    if not admin_record and is_mock_allowed():
        for a in _mock_admin_users:
            if a.get('username') == username.strip():
                admin_record = a
                break

    if not admin_record:
        if client:
            try:
                res = client.table("teachers").select("*").eq("teacher_code", username.strip()).execute()
                if res.data and len(res.data) > 0 and res.data[0].get('role') == 'QR_STAFF':
                    admin_record = res.data[0]
                    admin_record['username'] = admin_record['teacher_code']
                    admin_record['full_name'] = admin_record['name']
                    admin_record['email'] = admin_record.get('email', '')
            except Exception:
                pass
                
        if not admin_record and is_mock_allowed():
            for t in _mock_teachers:
                if t.get('teacher_code') == username.strip() and t.get('role') == 'QR_STAFF':
                    admin_record = t.copy()
                    admin_record['username'] = admin_record['teacher_code']
                    admin_record['full_name'] = admin_record['name']
                    admin_record['email'] = admin_record.get('email', '')
                    break

    if not admin_record:
        record_audit_log("ADMIN", None, "LOGIN_FAILED", {"username": username, "reason": "user_not_found"}, ip_address)
        return 401, {"error": "invalid_credentials", "message": "Invalid username or password."}

    school_id = admin_record.get('school_id')
    
    # Check brute force limit
    from services.audit_service import detect_brute_force, record_audit_event
    if detect_brute_force(ip_address, admin_record.get('id')):
        record_audit_event("REPEATED_LOGIN_FAILURE", category="SECURITY", result="BLOCKED", severity="HIGH", user_id=admin_record.get('id'), ip_address=ip_address, school_id=school_id, details={"reason": "brute_force"})
        return 429, {"error": "rate_limit", "message": "Too many failed login attempts. Suspicious activity detected."}

    # Verify password
    password_hash = admin_record.get('password_hash', '')
    if not verify_password(password, password_hash):
        record_audit_log("ADMIN", admin_record.get('id'), "LOGIN_FAILED", {"username": username, "reason": "invalid_password"}, ip_address, school_id=school_id)
        return 401, {"error": "invalid_credentials", "message": "Invalid username or password."}

    # Check active status
    status = (admin_record.get('status') or 'active').lower()
    if status != 'active':
        record_audit_log("ADMIN", admin_record.get('id'), "LOGIN_INACTIVE_ATTEMPT", {"username": username, "status": status}, ip_address, school_id=school_id)
        return 401, {"error": "account_inactive", "message": f"Account is {status}. Please contact administrator."}

    admin_id = str(admin_record['id'])
    admin_role = map_admin_role(admin_record.get('role'))

    if client and "teacher_code" not in admin_record:
        try:
            client.table("admin_users").update({"last_login_at": datetime.now(timezone.utc).isoformat()}).eq("id", admin_id).execute()
        except Exception as e:
            logger.error(f"Failed to update admin last_login_at: {str(e)}")

    token = generate_jwt_token(
        user_id=admin_id,
        role=admin_role,
        user_type="ADMIN",
        school_id=school_id,
        extra_claims={
            "username": admin_record.get('username'),
            "full_name": admin_record.get('full_name')
        }
    )

    record_audit_log("ADMIN", admin_id, "LOGIN_SUCCESS", {"username": username, "role": admin_role}, ip_address, school_id=school_id)

    user_payload = {
        "id": admin_id,
        "school_id": school_id,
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
                status = (res.data[0].get('status') or 'active').lower()
                return status == 'active'
            if not is_mock_allowed():
                return False
        except Exception as e:
            logger.error(f"Error checking active user status: {str(e)}")
            if not is_mock_allowed():
                return False
    elif not is_mock_allowed():
        return False

    if is_mock_allowed():
        if user_type.upper() == "TEACHER":
            for t in _mock_teachers:
                if t.get('id') == user_id:
                    return (t.get('status') or 'active').lower() == 'active'
        else:
            for a in _mock_admin_users:
                if a.get('id') == user_id:
                    return (a.get('status') or 'active').lower() == 'active'

    return True

def change_password(user_id: str, user_type: str, current_password: str, new_password: str, ip_address: str = None) -> tuple[int, dict]:
    """
    Changes the password for the current authenticated user (teacher or admin).
    """
    if not current_password or not new_password:
        return 400, {"error": "invalid_request", "message": "Current and new passwords are required."}
    
    if len(new_password) < 6:
        return 400, {"error": "invalid_request", "message": "New password must be at least 6 characters long."}
        
    client = get_supabase_client()
    table_name = "teachers" if user_type.upper() == "TEACHER" else "admin_users"
    
    user_record = None
    if client:
        try:
            res = client.table(table_name).select("*").eq("id", str(user_id).strip()).execute()
            if res.data and len(res.data) > 0:
                user_record = res.data[0]
        except Exception as e:
            logger.error(f"Error fetching user for password change: {str(e)}")
            
    if not user_record and is_mock_allowed():
        if user_type.upper() == "TEACHER":
            for t in _mock_teachers:
                if t.get('id') == str(user_id).strip():
                    user_record = t
                    break
        else:
            for a in _mock_admin_users:
                if a.get('id') == str(user_id).strip():
                    user_record = a
                    break

    if not user_record:
        return 404, {"error": "not_found", "message": "User not found."}
        
    # Verify current password
    if not verify_password(current_password, user_record.get('password_hash', '')):
        record_audit_log(user_type, user_id, "PASSWORD_CHANGE_FAILED", {"reason": "invalid_current_password"}, ip_address)
        return 401, {"error": "invalid_credentials", "message": "Current password is incorrect."}
        
    # Update password
    hashed_pw = hash_password(new_password)
    if client:
        try:
            client.table(table_name).update({"password_hash": hashed_pw}).eq("id", str(user_id).strip()).execute()
        except Exception as e:
            logger.error(f"Error updating password: {e}")
            return 500, {"error": "internal_error", "message": "Failed to update password."}
    else:
        # Update mock in-memory
        user_record['password_hash'] = hashed_pw
            
    record_audit_log(user_type, user_id, "PASSWORD_CHANGED", {}, ip_address)
    return 200, {"status": "success", "message": "Password updated successfully."}

def reset_school_admin_password(school_id: str, super_admin_id: str, new_password: str, ip_address: str = None) -> tuple[int, dict]:
    """
    Resets the Teacher Admin password for a specified school.
    Restricted to Super Admin logic.
    """
    if not school_id or not new_password:
        return 400, {'error': 'invalid_request', 'message': 'school_id and new_password are required.'}
    if len(new_password) < 6:
        return 400, {'error': 'invalid_request', 'message': 'New password must be at least 6 characters long.'}

    client = get_supabase_client()
    target_admin = None

    if client:
        try:
            res = client.table('admin_users').select('*').eq('school_id', str(school_id).strip()).eq('role', 'TEACHER_ADMIN').execute()
            if res.data and len(res.data) > 0:
                target_admin = res.data[0]
        except Exception as e:
            logger.error(f'Error querying teacher admin: {e}')

    if not target_admin and is_mock_allowed():
        for a in _mock_admin_users:
            if a.get('school_id') == str(school_id).strip() and a.get('role') == 'TEACHER_ADMIN':
                target_admin = a
                break

    if not target_admin:
        return 404, {'error': 'not_found', 'message': 'Teacher Admin account not found for this school.'}

    hashed_pw = hash_password(new_password)
    target_admin_id = target_admin['id']

    if client:
        try:
            client.table('admin_users').update({'password_hash': hashed_pw}).eq('id', target_admin_id).execute()
        except Exception as e:
            logger.error(f'Error updating password: {e}')
            return 500, {'error': 'internal_error', 'message': 'Failed to update password.'}
    else:
        target_admin['password_hash'] = hashed_pw

    record_audit_log('ADMIN', super_admin_id, 'SCHOOL_TEACHER_ADMIN_PASSWORD_RESET', {'target_teacher_admin_id': target_admin_id}, ip_address, school_id=school_id)
    return 200, {'status': 'success', 'message': 'Teacher Admin password has been reset successfully.'}

