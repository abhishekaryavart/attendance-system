import re
import uuid
import logging
from threading import RLock
from datetime import datetime, timezone
from services.supabase_service import get_supabase_client
from services.auth_service import record_audit_log, _mock_teachers, _mock_schools
from utils.security import hash_password

logger = logging.getLogger('school_attendance')

# Per-school serial generation is protected against concurrent requests.
_teacher_code_lock = RLock()


# ─────────────────────────────────────────────────────────────────────────────
# Teacher ID generation
# ─────────────────────────────────────────────────────────────────────────────

def _get_school_code_for_school(school_id: str, client) -> str | None:
    """
    Returns the school_code (e.g. 'NGAS-1001') for the given school UUID.
    Checks the live database first, falls back to in-memory mock store.
    """
    if client:
        try:
            res = client.table("schools").select("school_code").eq("id", str(school_id).strip()).execute()
            if res.data and res.data[0].get("school_code"):
                return str(res.data[0]["school_code"]).strip().upper()
        except Exception as e:
            logger.error(f"Error fetching school_code for school_id={school_id}: {e}")

    # Fallback: in-memory mock store (used in tests / offline mode)
    for s in _mock_schools:
        if s.get("id") == str(school_id).strip():
            return str(s.get("school_code", "")).strip().upper()
    return None


def _get_next_teacher_serial(school_id: str, school_code: str, user_type: str, client) -> int:
    """
    Returns the next teacher serial number for a school.
    Serials start at 1001 and increment by 1 for every teacher in that school,
    including deactivated and deleted ones (serials are never reused).

    Queries the live DB for the maximum existing serial for this school's
    teacher_code pattern, then increments. Falls back to mock store.
    """
    is_qrs = (user_type == 'QR_STAFF')
    prefix = f"{school_code}-QRS-" if is_qrs else f"{school_code}-"
    max_serial = 1000  # next will be 1001

    if client:
        try:
            res = client.table("teachers").select("teacher_code").eq("school_id", str(school_id).strip()).execute()
            for row in (res.data or []):
                code = str(row.get("teacher_code", ""))
                if code.startswith(prefix):
                    if not is_qrs and "-QRS-" in code:
                        continue
                    tail = code[len(prefix):]
                    if tail.isdigit():
                        max_serial = max(max_serial, int(tail))
        except Exception as e:
            logger.error(f"Error querying max teacher serial for school {school_id}: {e}")

    # Also scan mock store (covers offline/test mode and any in-flight records)
    for t in _mock_teachers:
        if t.get("school_id") == str(school_id).strip():
            code = str(t.get("teacher_code", ""))
            if code.startswith(prefix):
                if not is_qrs and "-QRS-" in code:
                    continue
                tail = code[len(prefix):]
                if tail.isdigit():
                    max_serial = max(max_serial, int(tail))

    return max_serial + 1


def generate_teacher_code(school_id: str, school_code: str, user_type: str = 'TEACHER', client=None) -> str:
    """
    Generates the next unique Teacher ID for a school.

    Format:  {SCHOOL_CODE}-{SERIAL}
    Example: NGAS-1001-1001  (first teacher for school NGAS-1001)
             NGAS-1001-1002  (second teacher)

    Thread-safe: uses a module-level RLock so concurrent requests in the same
    process cannot generate the same serial.  The unique DB index on
    (school_id, teacher_code) provides the final safety net against races
    across multiple processes / instances.
    """
    with _teacher_code_lock:
        serial = _get_next_teacher_serial(school_id, school_code, user_type, client)
        if user_type == 'QR_STAFF':
            return f"{school_code}-QRS-{serial}"
        return f"{school_code}-{serial}"


def sanitize_teacher_record(teacher: dict) -> dict:
    """Removes sensitive fields like password_hash from teacher dictionary."""
    if not teacher:
        return {}
    clean = teacher.copy()
    clean.pop('password_hash', None)
    clean.pop('password', None)
    return clean


def get_teachers(page: int = 1, limit: int = 20, status: str = None, department: str = None, search: str = None, school_id: str = None) -> tuple[int, dict]:
    """
    Paginated teacher list retrieval for Admin (school-scoped).
    """
    if not isinstance(page, int) or page < 1:
        return 400, {"error": "invalid_request", "message": "Page must be a positive integer."}

    if not isinstance(limit, int) or limit < 1 or limit > 1000:
        return 400, {"error": "invalid_request", "message": "Limit must be between 1 and 1000."}

    client = get_supabase_client()
    teachers_list = []

    if client:
        try:
            query = client.table("teachers").select("*")
            if school_id:
                query = query.eq("school_id", str(school_id).strip())
            if status:
                query = query.eq("status", status.strip().lower())
            if department:
                query = query.eq("department", department.strip())

            res = query.execute()
            if res.data:
                teachers_list = res.data
        except Exception as e:
            logger.error(f"Error querying teachers from database: {str(e)}")

    if not teachers_list:
        # Fallback to mock store
        teachers_list = [t for t in _mock_teachers if not school_id or t.get('school_id') == str(school_id).strip()]

    # Apply in-memory filtering for mock store / fallback
    filtered = []
    for t in teachers_list:
        if school_id and t.get('school_id') and t.get('school_id') != str(school_id).strip():
            continue
        if status and t.get('status', '').lower() != status.strip().lower():
            continue
        if department and t.get('department', '').lower() != department.strip().lower():
            continue
        if search:
            s_lower = search.strip().lower()
            t_code = t.get('teacher_code', '').lower()
            t_name = t.get('name', '').lower()
            t_mobile = t.get('mobile', '').lower()
            if s_lower not in t_code and s_lower not in t_name and s_lower not in t_mobile:
                continue
        filtered.append(t)

    total = len(filtered)
    total_pages = (total + limit - 1) // limit if total > 0 else 1

    start_idx = (page - 1) * limit
    end_idx = start_idx + limit
    paginated = filtered[start_idx:end_idx]

    sanitized_data = [sanitize_teacher_record(t) for t in paginated]

    return 200, {
        "data": sanitized_data,
        "pagination": {
            "page": page,
            "limit": limit,
            "total": total,
            "total_pages": total_pages
        }
    }


def get_teacher_by_id(teacher_id: str, school_id: str = None) -> tuple[int, dict]:
    """Retrieves a single teacher profile by UUID with strict school scoping."""
    if not teacher_id or not isinstance(teacher_id, str):
        return 400, {"error": "invalid_request", "message": "Valid teacher_id is required."}

    client = get_supabase_client()
    teacher = None

    if client:
        try:
            res = client.table("teachers").select("*").eq("id", teacher_id.strip()).execute()
            if res.data and len(res.data) > 0:
                teacher = res.data[0]
        except Exception as e:
            logger.error(f"Error fetching teacher by ID: {str(e)}")

    if not teacher:
        for t in _mock_teachers:
            if t.get('id') == teacher_id.strip():
                teacher = t
                break

    if not teacher:
        return 404, {"error": "not_found", "message": "Teacher not found."}

    # Cross-tenant check
    if school_id and teacher.get('school_id') and str(teacher.get('school_id')) != str(school_id).strip():
        return 403, {"error": "forbidden", "message": "Cross-tenant access to teacher profile forbidden."}

    return 200, {"teacher": sanitize_teacher_record(teacher)}



def create_teacher(admin_id: str, data: dict, school_id: str = None, ip_address: str = None) -> tuple[int, dict]:
    """
    Creates a new teacher account within a school.
    The teacher_code (Teacher ID) is generated automatically on the backend
    using the school's username (school_code) + a per-school serial number
    starting at 1001.  Clients must NOT supply a teacher_code.
    """
    if not data or not isinstance(data, dict):
        return 400, {"error": "invalid_request", "message": "Request payload is required."}

    name        = str(data.get('name',        '')).strip()
    mobile      = str(data.get('mobile',      '')).strip()
    password    = str(data.get('password',    '')).strip()
    department  = str(data.get('department',  '')).strip()
    designation = str(data.get('designation', '')).strip()
    email       = str(data.get('email',       '')).strip() or None
    status      = str(data.get('status', 'active')).strip().lower()
    role        = str(data.get('role', 'TEACHER')).strip().upper()
    if role not in ['TEACHER', 'QR_STAFF']:
        role = 'TEACHER'

    # ── Required field validation ────────────────────────────────────────────
    if not name:
        return 400, {"error": "invalid_request", "message": "Teacher name is required."}
    if not mobile:
        return 400, {"error": "invalid_request", "message": "Mobile number is required."}
    if not password or len(password) < 6:
        return 400, {"error": "invalid_request", "message": "Password is required and must be at least 6 characters."}

    # ── Resolve school_id ────────────────────────────────────────────────────
    effective_school_id = str(school_id).strip() if school_id else None
    if not effective_school_id:
        return 400, {"error": "invalid_request", "message": "school_id is required to create a teacher."}

    client = get_supabase_client()

    # ── Look up the school's username (school_code) ──────────────────────────
    school_code = _get_school_code_for_school(effective_school_id, client)
    if not school_code:
        logger.error(f"Cannot create teacher: school_code not found for school_id={effective_school_id}")
        return 400, {"error": "invalid_request", "message": "School not found. Cannot create teacher."}

    # ── Generate unique Teacher ID ────────────────────────────────────────────
    teacher_code = generate_teacher_code(effective_school_id, school_code, role, client)

    # ── Duplicate mobile check (within this school) ──────────────────────────
    if client:
        try:
            res_mob = client.table("teachers") \
                .select("id") \
                .eq("school_id", effective_school_id) \
                .eq("mobile", mobile) \
                .execute()
            if res_mob.data:
                return 409, {"error": "conflict", "message": f"Mobile number '{mobile}' is already registered in this school."}
        except Exception as e:
            logger.error(f"Error checking duplicate mobile: {e}")

    # Also check mock store
    for t in _mock_teachers:
        if t.get("school_id") == effective_school_id and t.get("mobile") == mobile:
            return 409, {"error": "conflict", "message": f"Mobile number '{mobile}' is already registered in this school."}

    # ── Build teacher record ─────────────────────────────────────────────────
    hashed_pw  = hash_password(password)
    new_id     = str(uuid.uuid4())
    now_iso    = datetime.now(timezone.utc).isoformat()

    new_teacher = {
        "id":           new_id,
        "school_id":    effective_school_id,
        "teacher_code": teacher_code,         # auto-generated, equals login username
        "name":         name,
        "mobile":       mobile,
        "email":        email,
        "password_hash": hashed_pw,
        "department":   department,
        "designation":  designation,
        "status":       status,
        "role":         role,
        "created_at":   now_iso,
        "updated_at":   now_iso,
    }

    # ── Persist ──────────────────────────────────────────────────────────────
    if client:
        try:
            res = client.table("teachers").insert(new_teacher).execute()
            if res.data and len(res.data) > 0:
                new_teacher = res.data[0]
        except Exception as e:
            raw = str(e)
            logger.error(f"Database error creating teacher for school {effective_school_id}: {raw}")
            raw_lower = raw.lower()
            if "duplicate" in raw_lower or "unique" in raw_lower or "23505" in raw:
                if "mobile" in raw_lower:
                    return 409, {"error": "conflict", "message": f"Mobile number '{mobile}' is already registered."}
                if "teacher_code" in raw_lower:
                    return 409, {"error": "conflict", "message": "Teacher ID conflict — please try again."}
                return 409, {"error": "conflict", "message": "A teacher with this mobile number already exists."}
            if "column" in raw_lower and "does not exist" in raw_lower:
                logger.error(f"SCHEMA MISMATCH creating teacher: {raw} — apply migration 004.")
                return 500, {"error": "schema_error", "message": "Teacher creation failed (schema error). Please contact the administrator."}
            return 500, {"error": "internal_error", "message": "Teacher creation could not be completed. Please try again."}

    # Always add to mock store (dev / offline fallback)
    _mock_teachers.append(new_teacher)

    record_audit_log(
        user_type="ADMIN",
        user_id=admin_id,
        action="TEACHER_CREATED",
        details={
            "teacher_id":   new_id,
            "teacher_code": teacher_code,
            "name":         name,
            "school_id":    effective_school_id,
            "school_code":  school_code,
        },
        ip_address=ip_address,
        school_id=effective_school_id
    )

    return 201, {
        "status":  "success",
        "message": "Teacher created successfully.",
        "teacher": sanitize_teacher_record(new_teacher)
    }


def update_teacher(admin_id: str, teacher_id: str, data: dict, school_id: str = None, ip_address: str = None) -> tuple[int, dict]:
    """
    Updates existing teacher profile information within authorization scope.
    """
    if not teacher_id or not isinstance(teacher_id, str):
        return 400, {"error": "invalid_request", "message": "Valid teacher_id is required."}

    if not data or not isinstance(data, dict):
        return 400, {"error": "invalid_request", "message": "Request payload is required."}

    client = get_supabase_client()
    teacher = None

    for t in _mock_teachers:
        if t.get('id') == teacher_id.strip():
            teacher = t
            break

    if client and not teacher:
        try:
            res = client.table("teachers").select("*").eq("id", teacher_id.strip()).execute()
            if res.data and len(res.data) > 0:
                teacher = res.data[0]
        except Exception as e:
            logger.error(f"Error fetching teacher for update: {str(e)}")

    if not teacher:
        return 404, {"error": "not_found", "message": "Teacher not found."}

    # Cross-tenant IDOR protection check
    if school_id and teacher.get('school_id') and str(teacher.get('school_id')) != str(school_id).strip():
        return 403, {"error": "forbidden", "message": "Cross-tenant teacher profile update forbidden."}

    # Update allowed fields
    updatable_fields = ['name', 'mobile', 'email', 'department', 'designation', 'status']
    updates = {}

    for field in updatable_fields:
        if field in data and data[field] is not None:
            updates[field] = str(data[field]).strip()

    if 'password' in data and data['password']:
        updates['password_hash'] = hash_password(str(data['password']).strip())

    if not updates:
        return 400, {"error": "invalid_request", "message": "No valid updatable fields provided."}

    # Apply updates to memory / DB
    teacher.update(updates)

    if client:
        try:
            query = client.table("teachers").update(updates).eq("id", teacher_id.strip())
            if school_id:
                query = query.eq("school_id", str(school_id).strip())
            query.execute()
        except Exception as e:
            logger.error(f"Database error updating teacher: {str(e)}")

    record_audit_log(
        user_type="ADMIN",
        user_id=admin_id,
        action="TEACHER_UPDATED",
        details={"teacher_id": teacher_id, "updated_fields": list(updates.keys())},
        ip_address=ip_address,
        school_id=school_id
    )

    return 200, {
        "status": "success",
        "message": "Teacher updated successfully",
        "teacher": sanitize_teacher_record(teacher)
    }

def reset_teacher_password(admin_id: str, teacher_id: str, new_password: str, school_id: str = None, ip_address: str = None) -> tuple[int, dict]:
    """
    Resets the password for a Teacher or QR Staff.
    Verifies that the target user belongs to the same school.
    """
    if not teacher_id or not isinstance(teacher_id, str):
        return 400, {"error": "invalid_request", "message": "Valid teacher_id is required."}

    if not new_password or len(new_password) < 6:
        return 400, {"error": "invalid_request", "message": "Password is required and must be at least 6 characters."}

    client = get_supabase_client()
    teacher = None

    for t in _mock_teachers:
        if t.get('id') == teacher_id.strip():
            teacher = t
            break

    if client and not teacher:
        try:
            res = client.table("teachers").select("*").eq("id", teacher_id.strip()).execute()
            if res.data and len(res.data) > 0:
                teacher = res.data[0]
        except Exception as e:
            logger.error(f"Error fetching user for password reset: {str(e)}")

    if not teacher:
        return 404, {"error": "not_found", "message": "User not found."}

    # Cross-tenant check
    if school_id and teacher.get('school_id') and str(teacher.get('school_id')) != str(school_id).strip():
        return 403, {"error": "forbidden", "message": "Cross-tenant access to user profile forbidden."}

    hashed_pw = hash_password(new_password)
    teacher['password_hash'] = hashed_pw

    if client:
        try:
            client.table("teachers").update({"password_hash": hashed_pw}).eq("id", teacher_id.strip()).execute()
        except Exception as e:
            logger.error(f"Error updating password in database: {str(e)}")
            return 500, {"error": "internal_error", "message": "Failed to update password."}

    record_audit_log(
        user_type="ADMIN",
        user_id=admin_id,
        action="PASSWORD_RESET",
        details={"teacher_id": teacher_id},
        ip_address=ip_address,
        school_id=school_id
    )

    return 200, {"status": "success", "message": "Password reset successfully."}
