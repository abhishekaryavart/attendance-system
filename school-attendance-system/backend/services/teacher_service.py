import uuid
import logging
from services.supabase_service import get_supabase_client
from services.auth_service import record_audit_log, _mock_teachers
from utils.security import hash_password

logger = logging.getLogger('school_attendance')


def sanitize_teacher_record(teacher: dict) -> dict:
    """Removes sensitive fields like password_hash from teacher dictionary."""
    if not teacher:
        return {}
    clean = teacher.copy()
    clean.pop('password_hash', None)
    clean.pop('password', None)
    return clean


def get_teachers(page: int = 1, limit: int = 20, status: str = None, department: str = None, search: str = None) -> tuple[int, dict]:
    """
    Paginated teacher list retrieval for Admin.
    """
    if not isinstance(page, int) or page < 1:
        return 400, {"error": "invalid_request", "message": "Page must be a positive integer."}

    if not isinstance(limit, int) or limit < 1 or limit > 100:
        return 400, {"error": "invalid_request", "message": "Limit must be between 1 and 100."}

    client = get_supabase_client()
    teachers_list = []

    if client:
        try:
            query = client.table("teachers").select("*")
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
        teachers_list = _mock_teachers.copy()

    # Apply in-memory filtering for mock store / fallback
    filtered = []
    for t in teachers_list:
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


def get_teacher_by_id(teacher_id: str) -> tuple[int, dict]:
    """Retrieves a single teacher profile by UUID."""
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

    return 200, {"teacher": sanitize_teacher_record(teacher)}


def create_teacher(admin_id: str, data: dict, ip_address: str = None) -> tuple[int, dict]:
    """
    Creates a new teacher account.
    """
    if not data or not isinstance(data, dict):
        return 400, {"error": "invalid_request", "message": "Request payload is required."}

    teacher_code = data.get('teacher_code', '').strip()
    name = data.get('name', '').strip()
    mobile = data.get('mobile', '').strip()
    password = data.get('password', '').strip()
    department = data.get('department', '').strip()
    designation = data.get('designation', '').strip()
    email = data.get('email', '').strip() or None
    status = data.get('status', 'active').strip().lower()

    if not teacher_code or not name or not mobile or not password or not department or not designation:
        return 400, {
            "error": "invalid_request",
            "message": "teacher_code, name, mobile, password, department, and designation are required."
        }

    # Validate duplicate code/mobile in mock list
    for t in _mock_teachers:
        if t.get('teacher_code') == teacher_code:
            return 409, {"error": "conflict", "message": f"Teacher code '{teacher_code}' already exists."}
        if t.get('mobile') == mobile:
            return 409, {"error": "conflict", "message": f"Mobile number '{mobile}' already exists."}

    hashed_pw = hash_password(password)
    new_id = str(uuid.uuid4())

    new_teacher = {
        "id": new_id,
        "teacher_code": teacher_code,
        "name": name,
        "mobile": mobile,
        "email": email,
        "password_hash": hashed_pw,
        "department": department,
        "designation": designation,
        "status": status
    }

    client = get_supabase_client()
    if client:
        try:
            res = client.table("teachers").insert(new_teacher).execute()
            if res.data and len(res.data) > 0:
                new_teacher = res.data[0]
        except Exception as e:
            logger.error(f"Database error creating teacher: {str(e)}")
            if "duplicate" in str(e).lower() or "unique" in str(e).lower():
                return 409, {"error": "conflict", "message": "Teacher code or mobile number already exists."}

    _mock_teachers.append(new_teacher)

    record_audit_log(
        user_type="ADMIN",
        user_id=admin_id,
        action="TEACHER_CREATED",
        details={"teacher_id": new_id, "teacher_code": teacher_code, "name": name},
        ip_address=ip_address
    )

    return 201, {
        "status": "success",
        "message": "Teacher created successfully",
        "teacher": sanitize_teacher_record(new_teacher)
    }


def update_teacher(admin_id: str, teacher_id: str, data: dict, ip_address: str = None) -> tuple[int, dict]:
    """
    Updates existing teacher profile information.
    """
    if not teacher_id or not isinstance(teacher_id, str):
        return 400, {"error": "invalid_request", "message": "Valid teacher_id is required."}

    if not data or not isinstance(data, dict):
        return 400, {"error": "invalid_request", "message": "Request payload is required."}

    client = get_supabase_client()
    teacher = None

    if client:
        try:
            res = client.table("teachers").select("*").eq("id", teacher_id.strip()).execute()
            if res.data and len(res.data) > 0:
                teacher = res.data[0]
        except Exception as e:
            logger.error(f"Error fetching teacher for update: {str(e)}")

    if not teacher:
        for t in _mock_teachers:
            if t.get('id') == teacher_id.strip():
                teacher = t
                break

    if not teacher:
        return 404, {"error": "not_found", "message": "Teacher not found."}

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
            client.table("teachers").update(updates).eq("id", teacher_id.strip()).execute()
        except Exception as e:
            logger.error(f"Database error updating teacher: {str(e)}")

    record_audit_log(
        user_type="ADMIN",
        user_id=admin_id,
        action="TEACHER_UPDATED",
        details={"teacher_id": teacher_id, "updated_fields": list(updates.keys())},
        ip_address=ip_address
    )

    return 200, {
        "status": "success",
        "message": "Teacher updated successfully",
        "teacher": sanitize_teacher_record(teacher)
    }
