import re
import uuid
import logging
from threading import RLock
from datetime import datetime, timezone
from services.supabase_service import get_supabase_client
from services.auth_service import record_audit_log, _mock_admin_users, _mock_schools
from utils.security import hash_password

logger = logging.getLogger('school_attendance')

# Regular Expression Patterns for Server-Side Registration Validation
EMAIL_REGEX = re.compile(r'^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$')
PHONE_REGEX = re.compile(r'^\+?[0-9]{10,15}$')
PINCODE_REGEX = re.compile(r'^\d{6}$')
USERNAME_REGEX = re.compile(r'^[A-Za-z0-9_\-]{3,50}$')
COMMON_SCHOOL_WORDS = {"THE", "OF", "AND"}
_school_registration_lock = RLock()

DEFAULT_SCHOOL_SETTINGS = {
    "early_in_before": "08:50:00",
    "school_start_time": "09:00:00",
    "late_after": "09:10:00",
    "early_out_before": "15:50:00",
    "school_end_time": "16:00:00",
    "timezone": "Asia/Kolkata"
}


def generate_school_short_code(school_name: str) -> str:
    """Build an uppercase school short code without trusting client input."""
    # Preserve the possessive S as its own meaningful word: XAVIER'S -> XAVIER S.
    has_possessive = bool(re.search(r"['’]S\b", str(school_name or ""), flags=re.IGNORECASE))
    normalized = re.sub(r"['’]S\b", " S", str(school_name or ""), flags=re.IGNORECASE)
    normalized = re.sub(r'[^A-Za-z0-9\s]', ' ', normalized).upper()
    words = [word for word in normalized.split() if word and word not in COMMON_SCHOOL_WORDS]
    # A possessive already contributes its meaningful trailing S (XAVIER'S -> X S),
    # so omit the generic final SCHOOL in that form: ST. XAVIER'S SCHOOL -> SXS.
    if has_possessive and words and words[-1] == "SCHOOL":
        words.pop()
    if len(words) >= 2:
        return ''.join(word[0] for word in words)
    if len(words) == 1:
        return words[0][:4]
    return "SCH"


def generate_next_school_code(school_name: str = "") -> str:
    """
    Collision-safe server-side school_code generator for applicant registrations.
    Generates school_code based on school name acronym + 1001 sequence (e.g. New Guru Ashram School -> NGAS-1001).
    """
    prefix = generate_school_short_code(school_name)

    client = get_supabase_client()
    existing_codes = set()

    if client:
        try:
            res = client.table("schools").select("school_code").execute()
            if res.data:
                for r in res.data:
                    if r.get('school_code'):
                        existing_codes.add(r.get('school_code', '').upper())
        except Exception as e:
            logger.error(f"Error querying existing school codes: {str(e)}")

    for s in _mock_schools:
        if s.get('school_code'):
            existing_codes.add(s.get('school_code', '').upper())

    # School usernames use one platform-wide monotonic serial, beginning at 1001.
    serials = [int(match.group(1)) for code in existing_codes
               if (match := re.search(r'-(\d+)$', code))]
    next_serial = max(serials, default=1000) + 1
    return f"{prefix}-{next_serial}"



def register_school(data: dict, ip_address: str = None) -> tuple[int, dict]:
    """
    Public School Registration Service (Phase 2C).
    Creates a new school in INACTIVE status with initial TEACHER_ADMIN and platform school_settings.
    """
    if not data or not isinstance(data, dict):
        return 400, {"error": "invalid_request", "message": "Registration payload is required."}

    school_name = str(data.get('school_name', '')).strip()
    contact_person_name = str(data.get('contact_person_name', '')).strip()
    official_email = str(data.get('official_email', '')).strip().lower()
    official_phone = str(data.get('official_phone', '')).strip()
    address = str(data.get('address', '')).strip()
    city = str(data.get('city', '')).strip()
    state = str(data.get('state', '')).strip()
    pincode = str(data.get('pincode', '')).strip()
    admin_password = str(data.get('admin_password', '')).strip()
    password_confirmation = str(data.get('confirm_admin_password', ''))

    # Security check: Prevent client from overriding server-controlled fields
    if 'status' in data and str(data['status']).upper() == 'ACTIVE':
        logger.warning(f"Registration security warning: Client attempted to force ACTIVE status for '{school_name}'")

    if 'role' in data and str(data['role']).upper() in ('SUPER_ADMIN', 'QR_OPERATOR'):
        return 403, {"error": "forbidden", "message": "Client cannot select an elevated administrative role."}

    # 1. Validation of required text fields
    if not school_name or len(school_name) < 3 or len(school_name) > 200:
        return 400, {"error": "invalid_request", "message": "school_name is required and must be between 3 and 200 characters."}

    if not contact_person_name or len(contact_person_name) < 2 or len(contact_person_name) > 100:
        return 400, {"error": "invalid_request", "message": "contact_person_name is required and must be between 2 and 100 characters."}

    if not official_email or not EMAIL_REGEX.match(official_email):
        return 400, {"error": "invalid_request", "message": "A valid official_email address is required."}

    if not official_phone or not PHONE_REGEX.match(official_phone):
        return 400, {"error": "invalid_request", "message": "A valid official_phone number (10-15 digits) is required."}

    if not address or len(address) < 3 or len(address) > 500:
        return 400, {"error": "invalid_request", "message": "address is required and must be under 500 characters."}

    if not city or len(city) < 2 or len(city) > 100:
        return 400, {"error": "invalid_request", "message": "city is required and must be under 100 characters."}

    if not state or len(state) < 2 or len(state) > 100:
        return 400, {"error": "invalid_request", "message": "state is required and must be under 100 characters."}

    if not pincode or not PINCODE_REGEX.match(pincode):
        return 400, {"error": "invalid_request", "message": "pincode is required and must be a valid 6-digit numeric postal code."}

    if not admin_password or len(admin_password) < 8:
        return 400, {"error": "invalid_request", "message": "admin_password is required and must be at least 8 characters long."}
    if password_confirmation and password_confirmation != admin_password:
        return 400, {"error": "invalid_request", "message": "Teacher Admin password confirmation does not match."}

    # 2. The school username is immutable and generated only by the backend.
    # Any client-supplied school_code is deliberately ignored.
    with _school_registration_lock:
        school_code = generate_next_school_code(school_name)

    # 3. The generated school username is also the Teacher Admin login username.
    # Any client-supplied admin_username is deliberately ignored.
    admin_username = school_code

    # 4. Duplicate Uniqueness Checks
    client = get_supabase_client()

    # Check school_code uniqueness
    if client:
        try:
            res_code = client.table("schools").select("id").eq("school_code", school_code).execute()
            if res_code.data and len(res_code.data) > 0:
                return 409, {"error": "conflict", "message": f"School code '{school_code}' is already registered."}

            res_email = client.table("schools").select("id").eq("official_email", official_email).execute()
            if res_email.data and len(res_email.data) > 0:
                return 409, {"error": "conflict", "message": f"Official email '{official_email}' is already registered to a school."}

            res_user = client.table("admin_users").select("id").eq("username", admin_username).execute()
            if res_user.data and len(res_user.data) > 0:
                return 409, {"error": "conflict", "message": f"Admin username '{admin_username}' is already taken."}
        except Exception as e:
            logger.error(f"Error checking duplicate registration in DB: {str(e)}")

    for s in _mock_schools:
        if s.get('school_code') == school_code:
            return 409, {"error": "conflict", "message": f"School code '{school_code}' is already registered."}
        if s.get('official_email') == official_email:
            return 409, {"error": "conflict", "message": f"Official email '{official_email}' is already registered to a school."}

    for a in _mock_admin_users:
        if a.get('username') == admin_username:
            return 409, {"error": "conflict", "message": f"Admin username '{admin_username}' is already taken."}

    # 5. Server-side UUID generation & Hashing
    school_id = str(uuid.uuid4())
    admin_id = str(uuid.uuid4())
    settings_id = str(uuid.uuid4())
    hashed_pw = hash_password(admin_password)
    now_iso = datetime.now(timezone.utc).isoformat()

    new_school = {
        "id": school_id,
        "school_code": school_code,
        "school_name": school_name,
        "status": "INACTIVE",  # FORCED SERVER-SIDE INACCORDANCE WITH PHASE 2C LIFECYCLE
        "approval_status": "PENDING",
        "contact_person_name": contact_person_name,
        "official_email": official_email,
        "official_phone": official_phone,
        "address": address,
        "city": city,
        "state": state,
        "pincode": pincode,
        "created_at": now_iso,
        "updated_at": now_iso
    }

    new_settings = {
        "id": settings_id,
        "school_id": school_id,
        "early_in_before": DEFAULT_SCHOOL_SETTINGS["early_in_before"],
        "school_start_time": DEFAULT_SCHOOL_SETTINGS["school_start_time"],
        "late_after": DEFAULT_SCHOOL_SETTINGS["late_after"],
        "early_out_before": DEFAULT_SCHOOL_SETTINGS["early_out_before"],
        "school_end_time": DEFAULT_SCHOOL_SETTINGS["school_end_time"],
        "timezone": DEFAULT_SCHOOL_SETTINGS["timezone"],
        "created_at": now_iso,
        "updated_at": now_iso
    }

    new_admin = {
        "id": admin_id,
        "school_id": school_id,
        "username": admin_username,
        "email": official_email,
        "password_hash": hashed_pw,
        "full_name": contact_person_name,
        "role": "TEACHER_ADMIN",  # FORCED SERVER-SIDE
        "status": "active",
        "created_at": now_iso,
        "updated_at": now_iso
    }

    # 6. Atomic Transaction Execution
    if client:
        school_inserted   = False
        settings_inserted = False
        admin_inserted    = False
        try:
            client.table("schools").insert(new_school).execute()
            school_inserted = True

            client.table("school_settings").insert(new_settings).execute()
            settings_inserted = True

            client.table("admin_users").insert(new_admin).execute()
            admin_inserted = True

        except Exception as e:
            raw_error = str(e)
            # Always log the full error detail for backend debugging.
            logger.error(
                f"Database error during school registration for '{school_name}' "
                f"(school_inserted={school_inserted}, settings_inserted={settings_inserted}, "
                f"admin_inserted={admin_inserted}): {raw_error}"
            )

            # Attempt compensating cleanup on partial insert
            if admin_inserted:
                try:
                    client.table("admin_users").delete().eq("id", admin_id).execute()
                except Exception as ce:
                    logger.error(f"Cleanup admin_users failed: {ce}")
            if settings_inserted:
                try:
                    client.table("school_settings").delete().eq("id", settings_id).execute()
                except Exception as ce:
                    logger.error(f"Cleanup school_settings failed: {ce}")
            if school_inserted:
                try:
                    client.table("schools").delete().eq("id", school_id).execute()
                except Exception as ce:
                    logger.error(f"Cleanup schools failed: {ce}")

            # Map known DB error patterns to meaningful user messages
            raw_lower = raw_error.lower()
            if "duplicate" in raw_lower or "unique" in raw_lower or "23505" in raw_error or "already exists" in raw_lower:
                if "official_email" in raw_lower or "email" in raw_lower:
                    return 409, {"error": "conflict", "message": f"The email address '{official_email}' is already registered to another school."}
                if "school_code" in raw_lower or "school_username" in raw_lower:
                    return 409, {"error": "conflict", "message": f"School username '{school_code}' is already taken. Please try again."}
                if "username" in raw_lower:
                    return 409, {"error": "conflict", "message": f"Admin username '{admin_username}' is already taken. Please try again."}
                return 409, {"error": "conflict", "message": "A school with this name, email, or username is already registered."}

            if "column" in raw_lower and "does not exist" in raw_lower:
                logger.error(
                    f"SCHEMA MISMATCH: The database is missing a required column. "
                    f"Please apply database/migrations/003_schools_full_schema.sql. Raw: {raw_error}"
                )
                return 500, {"error": "schema_error", "message": "Registration service configuration error. Please contact the administrator."}

            if "connection" in raw_lower or "timeout" in raw_lower or "could not connect" in raw_lower:
                return 503, {"error": "db_unavailable", "message": "Registration service is temporarily unavailable. Please try again in a few minutes."}

            if "check constraint" in raw_lower or "violates check" in raw_lower:
                logger.error(f"CHECK CONSTRAINT violation during registration: {raw_error}")
                return 500, {"error": "schema_error", "message": "Registration service configuration error (constraint violation). Please contact the administrator."}

            return 500, {"error": "internal_error", "message": "Registration could not be completed. Please try again or contact the administrator."}

    # Save to mock stores for testing / offline mode
    _mock_schools.append(new_school)
    _mock_admin_users.append(new_admin)

    # 7. Audit Logging (NO SECRETS OR PASSWORDS LOGGED)
    record_audit_log(
        user_type="SYSTEM",
        user_id=admin_id,
        action="SCHOOL_REGISTERED",
        details={
            "school_id": school_id,
            "school_code": school_code,
            "school_name": school_name,
            "official_email": official_email,
            "contact_person_name": contact_person_name,
            "status": "INACTIVE",
            "approval_status": "PENDING"
        },
        ip_address=ip_address,
        school_id=school_id
    )

    return 201, {
        "status": "success",
        "message": "School registered successfully. Your school account is currently INACTIVE pending administrator review.",
        "school": {
            "id": school_id,
            "school_code": school_code,
            "school_name": school_name,
            "status": "INACTIVE",
            "approval_status": "PENDING",
            "contact_person_name": contact_person_name,
            "official_email": official_email,
            "official_phone": official_phone,
            "address": address,
            "city": city,
            "state": state,
            "pincode": pincode
        },
        "admin": {
            "id": admin_id,
            "username": admin_username,
            "email": official_email,
            "role": "TEACHER_ADMIN"
        }
    }


UUID_REGEX = re.compile(r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')


def is_valid_uuid(uuid_str: str) -> bool:
    """Validates string against UUID4 format."""
    if not uuid_str or not isinstance(uuid_str, str):
        return False
    return bool(UUID_REGEX.match(uuid_str.strip()))


def sanitize_school_record(school: dict) -> dict:
    """Returns a clean school dict removing sensitive fields."""
    if not school or not isinstance(school, dict):
        return {}
    teacher_admin_username = None
    school_id = school.get("id")
    if school_id:
        client = get_supabase_client()
        if client:
            try:
                result = (client.table("admin_users").select("username, role")
                          .eq("school_id", school_id).execute())
                for admin in result.data or []:
                    if str(admin.get("role", "")).upper() in ("TEACHER_ADMIN", "ADMIN"):
                        teacher_admin_username = admin.get("username")
                        break
            except Exception as e:
                logger.error(f"Error retrieving school administrator: {str(e)}")
        if not teacher_admin_username:
            for admin in _mock_admin_users:
                if (admin.get("school_id") == school_id and
                        str(admin.get("role", "")).upper() in ("TEACHER_ADMIN", "ADMIN")):
                    teacher_admin_username = admin.get("username")
                    break

    return {
        "id": school.get("id"),
        "school_code": school.get("school_code"),
        "school_name": school.get("school_name"),
        "status": school.get("status"),
        "approval_status": school.get("approval_status", "PENDING" if school.get("status") == "INACTIVE" else "APPROVED"),
        "contact_person_name": school.get("contact_person_name"),
        "official_email": school.get("official_email"),
        "official_phone": school.get("official_phone"),
        "address": school.get("address"),
        "city": school.get("city"),
        "state": school.get("state"),
        "pincode": school.get("pincode"),
        "deactivation_reason": school.get("deactivation_reason"),
        "created_at": school.get("created_at"),
        "updated_at": school.get("updated_at"),
        "teacher_admin_username": teacher_admin_username
    }


def list_schools(filters: dict = None) -> tuple[int, dict]:
    """
    Lists all schools with optional filtering for SUPER_ADMIN.
    Filters supported: status, school_code, school_name, official_email.
    """
    filters = filters or {}
    status_filter = str(filters.get('status', '')).strip().upper() if filters.get('status') else None
    code_filter = str(filters.get('school_code', '')).strip().upper() if filters.get('school_code') else None
    name_filter = str(filters.get('school_name', '')).strip().lower() if filters.get('school_name') else None
    email_filter = str(filters.get('official_email', '')).strip().lower() if filters.get('official_email') else None

    client = get_supabase_client()
    schools = []

    if client:
        try:
            query = client.table("schools").select("*")
            if status_filter:
                query = query.eq("status", status_filter)
            if code_filter:
                query = query.eq("school_code", code_filter)
            res = query.execute()
            if res.data:
                schools = res.data
        except Exception as e:
            logger.error(f"Database error querying schools: {str(e)}")

    if not schools:
        for s in _mock_schools:
            match = True
            if status_filter and str(s.get('status', '')).upper() != status_filter:
                match = False
            if code_filter and str(s.get('school_code', '')).upper() != code_filter:
                match = False
            if name_filter and name_filter not in str(s.get('school_name', '')).lower():
                match = False
            if email_filter and str(s.get('official_email', '')).lower() != email_filter:
                match = False
            if match:
                schools.append(s)

    sanitized = [sanitize_school_record(s) for s in schools]
    return 200, {"status": "success", "count": len(sanitized), "schools": sanitized}


def get_school_by_id(school_id: str) -> tuple[int, dict]:
    """
    Retrieves complete school details by UUID for SUPER_ADMIN.
    """
    if not is_valid_uuid(school_id):
        return 400, {"error": "invalid_request", "message": "Valid UUID school_id is required."}

    sid = school_id.strip()
    client = get_supabase_client()
    school = None

    if client:
        try:
            res = client.table("schools").select("*").eq("id", sid).execute()
            if res.data and len(res.data) > 0:
                school = res.data[0]
        except Exception as e:
            logger.error(f"Database error fetching school details: {str(e)}")

    if not school:
        for s in _mock_schools:
            if s.get('id') == sid:
                school = s
                break

    if not school:
        return 404, {"error": "not_found", "message": "School not found."}

    return 200, {"status": "success", "school": sanitize_school_record(school)}


def approve_school(school_id: str, actor_id: str = None, ip_address: str = None) -> tuple[int, dict]:
    """
    Phase 2D SUPER_ADMIN Action: Approves an INACTIVE school (INACTIVE -> ACTIVE).
    """
    if not is_valid_uuid(school_id):
        return 400, {"error": "invalid_request", "message": "Valid UUID school_id is required."}

    sid = school_id.strip()
    client = get_supabase_client()
    school = None

    if client:
        try:
            res = client.table("schools").select("*").eq("id", sid).execute()
            if res.data and len(res.data) > 0:
                school = res.data[0]
        except Exception as e:
            logger.error(f"Database error fetching school for approval: {str(e)}")

    if not school:
        for s in _mock_schools:
            if s.get('id') == sid:
                school = s
                break

    if not school:
        return 404, {"error": "not_found", "message": "School not found."}

    current_status = str(school.get('status', 'INACTIVE')).upper()
    if current_status == 'ACTIVE':
        return 409, {"error": "conflict", "message": "School is already ACTIVE and cannot be approved again."}

    now_iso = datetime.now(timezone.utc).isoformat()
    updated_fields = {
        "status": "ACTIVE",
        "approval_status": "APPROVED",
        "deactivation_reason": None,
        "updated_at": now_iso
    }

    if client:
        try:
            client.table("schools").update(updated_fields).eq("id", sid).execute()
        except Exception as e:
            logger.error(f"Database error approving school: {str(e)}")

    # Update in-memory record
    school["status"] = "ACTIVE"
    school["deactivation_reason"] = None
    school["updated_at"] = now_iso

    for s in _mock_schools:
        if s.get('id') == sid:
            s["status"] = "ACTIVE"
            s["deactivation_reason"] = None
            s["updated_at"] = now_iso
            break

    # Audit Logging
    record_audit_log(
        user_type="ADMIN",
        user_id=actor_id or "00000000-0000-0000-0000-000000000000",
        action="SCHOOL_APPROVED",
        details={
            "school_id": sid,
            "school_code": school.get("school_code"),
            "previous_status": "INACTIVE",
            "new_status": "ACTIVE"
        },
        ip_address=ip_address,
        school_id=sid
    )

    return 200, {
        "status": "success",
        "message": f"School '{school.get('school_name')}' approved successfully.",
        "school": sanitize_school_record(school)
    }


def reject_school(school_id: str, actor_id: str = None, reason: str = None, ip_address: str = None) -> tuple[int, dict]:
    """Rejects a pending registration without changing any school-scoped users."""
    if not is_valid_uuid(school_id):
        return 400, {"error": "invalid_request", "message": "Valid UUID school_id is required."}

    sid = school_id.strip()
    client = get_supabase_client()
    school = None
    if client:
        try:
            result = client.table("schools").select("*").eq("id", sid).execute()
            if result.data:
                school = result.data[0]
        except Exception as e:
            logger.error(f"Database error fetching school for rejection: {str(e)}")
    if not school:
        school = next((item for item in _mock_schools if item.get("id") == sid), None)
    if not school:
        return 404, {"error": "not_found", "message": "School not found."}
    if str(school.get("status", "INACTIVE")).upper() != "INACTIVE":
        return 409, {"error": "conflict", "message": "Only pending INACTIVE schools can be rejected."}

    now_iso = datetime.now(timezone.utc).isoformat()
    rejection_reason = str(reason).strip() if reason and str(reason).strip() else "Registration rejected by SUPER_ADMIN"
    updated_fields = {"status": "REJECTED", "deactivation_reason": rejection_reason, "updated_at": now_iso}
    updated_fields["approval_status"] = "REJECTED"
    if client:
        try:
            client.table("schools").update(updated_fields).eq("id", sid).execute()
        except Exception as e:
            logger.error(f"Database error rejecting school: {str(e)}")
    school.update(updated_fields)
    for item in _mock_schools:
        if item.get("id") == sid:
            item.update(updated_fields)
            break
    record_audit_log("ADMIN", actor_id or "00000000-0000-0000-0000-000000000000", "SCHOOL_REJECTED", {
        "school_id": sid, "school_code": school.get("school_code"), "previous_status": "INACTIVE",
        "new_status": "REJECTED", "reason": rejection_reason
    }, ip_address=ip_address, school_id=sid)
    return 200, {"status": "success", "message": f"School '{school.get('school_name')}' rejected successfully.", "school": sanitize_school_record(school)}


def deactivate_school(school_id: str, actor_id: str = None, reason: str = None, ip_address: str = None) -> tuple[int, dict]:
    """
    Phase 2D SUPER_ADMIN Action: Deactivates an ACTIVE school (ACTIVE -> DEACTIVATED).
    Teacher statuses remain completely untouched.
    """
    if not is_valid_uuid(school_id):
        return 400, {"error": "invalid_request", "message": "Valid UUID school_id is required."}

    sid = school_id.strip()
    client = get_supabase_client()
    school = None

    if client:
        try:
            res = client.table("schools").select("*").eq("id", sid).execute()
            if res.data and len(res.data) > 0:
                school = res.data[0]
        except Exception as e:
            logger.error(f"Database error fetching school for deactivation: {str(e)}")

    if not school:
        for s in _mock_schools:
            if s.get('id') == sid:
                school = s
                break

    if not school:
        return 404, {"error": "not_found", "message": "School not found."}

    current_status = str(school.get('status', 'ACTIVE')).upper()
    if current_status != 'ACTIVE':
        return 409, {"error": "conflict", "message": "Only ACTIVE schools can be deactivated."}

    deactivation_reason = str(reason).strip() if reason and str(reason).strip() else "Administrative deactivation by SUPER_ADMIN"
    now_iso = datetime.now(timezone.utc).isoformat()
    updated_fields = {
        "status": "DEACTIVATED",
        "deactivation_reason": deactivation_reason,
        "updated_at": now_iso
    }

    if client:
        try:
            client.table("schools").update(updated_fields).eq("id", sid).execute()
        except Exception as e:
            logger.error(f"Database error deactivating school: {str(e)}")

    # Update in-memory record
    school["status"] = "DEACTIVATED"
    school["deactivation_reason"] = deactivation_reason
    school["updated_at"] = now_iso

    for s in _mock_schools:
        if s.get('id') == sid:
            s["status"] = "DEACTIVATED"
            s["deactivation_reason"] = deactivation_reason
            s["updated_at"] = now_iso
            break

    # Audit Logging
    record_audit_log(
        user_type="ADMIN",
        user_id=actor_id or "00000000-0000-0000-0000-000000000000",
        action="SCHOOL_DEACTIVATED",
        details={
            "school_id": sid,
            "school_code": school.get("school_code"),
            "previous_status": "ACTIVE",
            "new_status": "DEACTIVATED",
            "reason": deactivation_reason
        },
        ip_address=ip_address,
        school_id=sid
    )

    return 200, {
        "status": "success",
        "message": f"School '{school.get('school_name')}' deactivated successfully.",
        "school": sanitize_school_record(school)
    }


def reactivate_school(school_id: str, actor_id: str = None, ip_address: str = None) -> tuple[int, dict]:
    """
    Phase 2D SUPER_ADMIN Action: Reactivates a DEACTIVATED school (DEACTIVATED -> ACTIVE).
    Teacher statuses remain completely untouched.
    """
    if not is_valid_uuid(school_id):
        return 400, {"error": "invalid_request", "message": "Valid UUID school_id is required."}

    sid = school_id.strip()
    client = get_supabase_client()
    school = None

    if client:
        try:
            res = client.table("schools").select("*").eq("id", sid).execute()
            if res.data and len(res.data) > 0:
                school = res.data[0]
        except Exception as e:
            logger.error(f"Database error fetching school for reactivation: {str(e)}")

    if not school:
        for s in _mock_schools:
            if s.get('id') == sid:
                school = s
                break

    if not school:
        return 404, {"error": "not_found", "message": "School not found."}

    current_status = str(school.get('status', 'INACTIVE')).upper()
    if current_status != 'DEACTIVATED':
        return 409, {"error": "conflict", "message": "Only DEACTIVATED schools can be reactivated."}

    now_iso = datetime.now(timezone.utc).isoformat()
    updated_fields = {
        "status": "ACTIVE",
        "deactivation_reason": None,
        "updated_at": now_iso
    }

    if client:
        try:
            client.table("schools").update(updated_fields).eq("id", sid).execute()
        except Exception as e:
            logger.error(f"Database error reactivating school: {str(e)}")

    # Update in-memory record
    school["status"] = "ACTIVE"
    school["deactivation_reason"] = None
    school["updated_at"] = now_iso

    for s in _mock_schools:
        if s.get('id') == sid:
            s["status"] = "ACTIVE"
            s["deactivation_reason"] = None
            s["updated_at"] = now_iso
            break

    # Audit Logging
    record_audit_log(
        user_type="ADMIN",
        user_id=actor_id or "00000000-0000-0000-0000-000000000000",
        action="SCHOOL_REACTIVATED",
        details={
            "school_id": sid,
            "school_code": school.get("school_code"),
            "previous_status": "DEACTIVATED",
            "new_status": "ACTIVE"
        },
        ip_address=ip_address,
        school_id=sid
    )

    return 200, {
        "status": "success",
        "message": f"School '{school.get('school_name')}' reactivated successfully.",
        "school": sanitize_school_record(school)
    }
