import uuid
import logging
from datetime import datetime, timezone
from services.supabase_service import get_supabase_client
from services.auth_service import record_audit_log, verify_active_user
from services.qr_service import validate_qr_token
from services.attendance_rules import (
    get_school_settings,
    calculate_in_status,
    calculate_out_status
)
from utils.time_utils import get_current_utc_timestamp, get_attendance_date

logger = logging.getLogger('school_attendance')

# In-memory store for dev/testing mode when database client is not configured
_mock_attendance_records = []


def reset_mock_attendance_records():
    """Reset in-memory mock attendance records in-place (useful during unit tests)."""
    global _mock_attendance_records
    _mock_attendance_records.clear()


def get_today_attendance_for_teacher(teacher_id: str, school_id: str = None) -> tuple[int, dict]:
    """
    Fetches today's attendance record for an authenticated teacher within their school context.
    Uses school timezone configured in school_settings.
    """
    if not teacher_id:
        return 400, {"error": "invalid_request", "message": "Teacher ID is required."}

    effective_school_id = str(school_id).strip() if school_id else "a0000000-0000-0000-0000-000000001001"
    settings = get_school_settings(effective_school_id, teacher_id)
    school_tz = settings.get("timezone", "Asia/Kolkata")
    attendance_date = get_attendance_date(school_tz)

    client = get_supabase_client()
    existing_record = None

    if client:
        try:
            query = client.table("attendance").select("*").eq("teacher_id", teacher_id).eq("attendance_date", attendance_date)
            if school_id:
                query = query.eq("school_id", effective_school_id)
            att_res = query.execute()
            if att_res.data and len(att_res.data) > 0:
                existing_record = att_res.data[0]
        except Exception as e:
            logger.error(f"Error querying attendance record for today: {str(e)}")

    if not existing_record:
        for rec in _mock_attendance_records:
            if rec['teacher_id'] == teacher_id and rec['attendance_date'] == attendance_date:
                if not school_id or rec.get('school_id', effective_school_id) == effective_school_id:
                    existing_record = rec
                    break

    if not existing_record:
        return 200, {
            "status": "success",
            "attendance": None
        }

    return 200, {
        "status": "success",
        "attendance": {
            "id": existing_record.get('id'),
            "school_id": existing_record.get('school_id', effective_school_id),
            "attendance_date": existing_record.get('attendance_date'),
            "in_time": existing_record.get('in_time'),
            "out_time": existing_record.get('out_time'),
            "in_status": existing_record.get('in_status'),
            "out_status": existing_record.get('out_status')
        }
    }


def process_attendance_scan(teacher_id: str, raw_token: str, school_id: str = None, mode: str = None, ip_address: str = None) -> tuple[int, dict]:
    """
    Processes a teacher's QR scan for check-in or check-out attendance within their school scope.

    Rules:
    1. Validates teacher active status.
    2. Validates raw_token format.
    3. Validates QR session via server-side SHA-256 hash lookup, active status, 60s expiration, AND school_id match.
    4. Determines IN/OUT mode from validated QR session in database.
    5. Computes attendance_date using configured school timezone.
    6. Calculates in_status (EARLY_IN, ON_TIME, LATE_IN) or out_status (EARLY_OUT, ON_TIME_OUT, LATE_OUT).
    7. Enforces one attendance record per teacher per attendance_date per school.
    8. Prevents duplicate IN scan (409 already_checked_in).
    9. Prevents OUT before IN (409 check_in_required).
    10. Prevents duplicate OUT scan (409 already_checked_out).
    11. Logs audit events with school_id without exposing tokens or passwords.

    Returns:
        tuple: (status_code, response_dict)
    """
    # 1. Request Input Validation
    if not raw_token or not isinstance(raw_token, str):
        return 400, {"error": "invalid_request", "message": "Scanned QR token is required."}

    raw_token_clean = raw_token.strip()
    if not raw_token_clean or len(raw_token_clean) > 500:
        return 400, {"error": "invalid_request", "message": "Invalid QR token format or length."}

    effective_school_id = str(school_id).strip() if school_id else "a0000000-0000-0000-0000-000000001001"

    # 2. Teacher Active Check
    if not verify_active_user(teacher_id, "TEACHER"):
        record_audit_log("TEACHER", teacher_id, "ATTENDANCE_SCAN_FAILED", {"reason": "account_inactive"}, ip_address, school_id=effective_school_id)
        return 401, {"error": "account_inactive", "message": "Teacher account is deactivated."}

    # 3. QR Token Validation (with expected_school_id)
    is_valid_qr, qr_error, qr_session = validate_qr_token(raw_token_clean, expected_school_id=effective_school_id)

    if not is_valid_qr or not qr_session:
        reason = "qr_expired" if qr_error == "expired_token" else ("school_mismatch" if qr_error == "school_mismatch" else "qr_invalid")
        record_audit_log("TEACHER", teacher_id, "ATTENDANCE_SCAN_FAILED", {"reason": reason, "qr_error": qr_error}, ip_address, school_id=effective_school_id)

        if qr_error == "expired_token":
            return 400, {"error": "qr_expired", "message": "The scanned QR code has expired (60s limit)."}
        elif qr_error == "school_mismatch":
            return 403, {"error": "forbidden", "message": "Cross-tenant error: This QR code belongs to a different school."}
        elif qr_error == "school_inactive":
            return 403, {"error": "school_inactive", "message": "Your school account is currently inactive. Please contact the IndicPro administrator."}
        elif qr_error == "mode_mismatch":
            return 400, {"error": "mode_mismatch", "message": "QR mode mismatch."}
        else:
            return 400, {"error": "qr_invalid", "message": "Invalid or inactive QR code."}

    qr_session_id = qr_session.get('id')
    qr_mode = qr_session.get('mode', '').upper()

    if qr_mode not in ('IN', 'OUT'):
        return 400, {"error": "qr_invalid", "message": "QR session mode is invalid."}

    # 4. Fetch School Settings & Compute Date
    settings = get_school_settings(effective_school_id, teacher_id)
    school_tz = settings.get("timezone", "Asia/Kolkata")

    now_utc = get_current_utc_timestamp()
    attendance_date = get_attendance_date(school_tz)
    now_iso = now_utc.isoformat()

    # 5. Fetch Existing Today's Attendance Record
    client = get_supabase_client()
    existing_record = None

    if client:
        try:
            query = client.table("attendance").select("*").eq("teacher_id", teacher_id).eq("attendance_date", attendance_date)
            if school_id:
                query = query.eq("school_id", effective_school_id)
            att_res = query.execute()
            if att_res.data and len(att_res.data) > 0:
                existing_record = att_res.data[0]
        except Exception as e:
            logger.error(f"Error querying attendance record: {str(e)}")

    if not existing_record:
        for rec in _mock_attendance_records:
            if rec['teacher_id'] == teacher_id and rec['attendance_date'] == attendance_date:
                if not school_id or rec.get('school_id', effective_school_id) == effective_school_id:
                    existing_record = rec
                    break

    # --- IN MODE PROCESSING ---
    if qr_mode == "IN":
        if existing_record and existing_record.get('in_time') is not None:
            record_audit_log("TEACHER", teacher_id, "ATTENDANCE_SCAN_FAILED", {"reason": "already_checked_in", "attendance_date": attendance_date}, ip_address, school_id=effective_school_id)
            return 409, {"error": "already_checked_in", "message": "Teacher has already checked in for today."}

        # Calculate IN status
        calculated_in_status = calculate_in_status(now_utc, settings)
        attendance_id = existing_record.get('id') if existing_record else None

        if client:
            try:
                if existing_record:
                    upd_res = client.table("attendance").update({
                        "in_time": now_iso,
                        "in_status": calculated_in_status,
                        "in_qr_session_id": qr_session_id,
                        "updated_at": now_iso
                    }).eq("id", attendance_id).execute()
                    if upd_res.data and len(upd_res.data) > 0:
                        existing_record = upd_res.data[0]
                else:
                    new_rec = {
                        "school_id": effective_school_id,
                        "teacher_id": teacher_id,
                        "attendance_date": attendance_date,
                        "in_time": now_iso,
                        "in_status": calculated_in_status,
                        "out_status": None,
                        "in_qr_session_id": qr_session_id
                    }
                    ins_res = client.table("attendance").insert(new_rec).execute()
                    if ins_res.data and len(ins_res.data) > 0:
                        existing_record = ins_res.data[0]
                        attendance_id = existing_record.get('id')
            except Exception as e:
                logger.error(f"Database error during IN scan: {str(e)}")
                if "duplicate" in str(e).lower() or "unique" in str(e).lower() or "uq_" in str(e).lower():
                    return 409, {"error": "already_checked_in", "message": "Teacher has already checked in for today."}

        # Mock store fallback if DB client offline
        if not existing_record or not existing_record.get('in_time'):
            if not attendance_id:
                attendance_id = str(uuid.uuid4())

            new_mock_rec = {
                "id": attendance_id,
                "school_id": effective_school_id,
                "teacher_id": teacher_id,
                "attendance_date": attendance_date,
                "in_time": now_iso,
                "out_time": None,
                "in_status": calculated_in_status,
                "out_status": None,
                "in_qr_session_id": qr_session_id,
                "out_qr_session_id": None
            }
            _mock_attendance_records.append(new_mock_rec)
            existing_record = new_mock_rec

        record_audit_log("TEACHER", teacher_id, "ATTENDANCE_IN", {"attendance_id": attendance_id, "qr_session_id": qr_session_id, "attendance_date": attendance_date, "in_status": calculated_in_status}, ip_address, school_id=effective_school_id)

        return 200, {
            "status": "success",
            "message": "Check-in recorded successfully",
            "attendance": {
                "attendance_date": attendance_date,
                "school_id": effective_school_id,
                "in_time": existing_record.get('in_time'),
                "out_time": existing_record.get('out_time'),
                "in_status": existing_record.get('in_status'),
                "out_status": existing_record.get('out_status')
            }
        }

    # --- OUT MODE PROCESSING ---
    elif qr_mode == "OUT":
        if not existing_record or existing_record.get('in_time') is None:
            record_audit_log("TEACHER", teacher_id, "ATTENDANCE_SCAN_FAILED", {"reason": "check_in_required", "attendance_date": attendance_date}, ip_address, school_id=effective_school_id)
            return 409, {"error": "check_in_required", "message": "Check-in is required before check-out."}

        if existing_record.get('out_time') is not None:
            record_audit_log("TEACHER", teacher_id, "ATTENDANCE_SCAN_FAILED", {"reason": "already_checked_out", "attendance_date": attendance_date}, ip_address, school_id=effective_school_id)
            return 409, {"error": "already_checked_out", "message": "Teacher has already checked out for today."}

        # Calculate OUT status
        calculated_out_status = calculate_out_status(now_utc, settings)
        attendance_id = existing_record.get('id')

        if client:
            try:
                upd_res = client.table("attendance").update({
                    "out_time": now_iso,
                    "out_status": calculated_out_status,
                    "out_qr_session_id": qr_session_id,
                    "updated_at": now_iso
                }).eq("id", attendance_id).execute()
                if upd_res.data and len(upd_res.data) > 0:
                    existing_record = upd_res.data[0]
            except Exception as e:
                logger.error(f"Database error during OUT scan: {str(e)}")

        # Update mock store fallback if DB client offline
        existing_record['out_time'] = now_iso
        existing_record['out_status'] = calculated_out_status
        existing_record['out_qr_session_id'] = qr_session_id

        record_audit_log("TEACHER", teacher_id, "ATTENDANCE_OUT", {"attendance_id": attendance_id, "qr_session_id": qr_session_id, "attendance_date": attendance_date, "out_status": calculated_out_status}, ip_address, school_id=effective_school_id)

        return 200, {
            "status": "success",
            "message": "Check-out recorded successfully",
            "attendance": {
                "attendance_date": attendance_date,
                "school_id": effective_school_id,
                "in_time": existing_record.get('in_time'),
                "out_time": existing_record.get('out_time'),
                "in_status": existing_record.get('in_status'),
                "out_status": existing_record.get('out_status')
            }
        }

    return 400, {"error": "qr_invalid", "message": "Invalid QR mode."}


def get_teacher_attendance_history(teacher_id: str, school_id: str = None, page: int = 1, limit: int = 20, month: str = None, start_date: str = None, end_date: str = None, status_filter: str = None) -> tuple[int, dict]:
    """
    Retrieves paginated attendance history for a specific teacher.
    """
    if not teacher_id:
        return 400, {"error": "invalid_request", "message": "Teacher ID is required."}

    effective_school_id = str(school_id).strip() if school_id else "a0000000-0000-0000-0000-000000001001"
    page = max(1, page)
    limit = max(1, min(100, limit))

    client = get_supabase_client()
    records = []
    total_count = 0

    if client:
        try:
            query = client.table("attendance").select("*", count="exact").eq("teacher_id", teacher_id)
            if school_id:
                query = query.eq("school_id", effective_school_id)
            if start_date and end_date:
                query = query.gte("attendance_date", start_date).lte("attendance_date", end_date)
            elif month and len(month) == 7:
                m_start = f"{month}-01"
                m_end = f"{month}-31"
                query = query.gte("attendance_date", m_start).lte("attendance_date", m_end)

            if status_filter and status_filter != 'ALL':
                if status_filter == 'PRESENT':
                    query = query.not_.is_("in_time", "null")
                elif status_filter == 'LATE':
                    # Simplification for LATE since it could be IN or OUT
                    query = query.or_("in_status.eq.LATE_IN,out_status.eq.LATE_OUT")
                elif status_filter == 'EARLY':
                    query = query.or_("in_status.eq.EARLY_IN,out_status.eq.EARLY_OUT")
                elif status_filter == 'SP' or status_filter == 'ABSENT':
                    query = query.eq("in_status", status_filter)
                elif status_filter == 'MISSING_OUT':
                    query = query.eq("out_status", "MISSING_OUT")

            offset = (page - 1) * limit
            res = query.order("attendance_date", desc=True).range(offset, offset + limit - 1).execute()

            if res.data is not None:
                records = res.data
                total_count = res.count if res.count is not None else len(records)
        except Exception as e:
            logger.error(f"Error querying attendance history: {str(e)}")

    if not records and not client:
        filtered = [r for r in _mock_attendance_records if r.get('teacher_id') == teacher_id]
        if school_id:
            filtered = [r for r in filtered if r.get('school_id', effective_school_id) == effective_school_id]
        if start_date and end_date:
            filtered = [r for r in filtered if start_date <= str(r.get('attendance_date', '')) <= end_date]
        elif month and len(month) == 7:
            filtered = [r for r in filtered if str(r.get('attendance_date', '')).startswith(month)]
            
        if status_filter and status_filter != 'ALL':
            if status_filter == 'PRESENT':
                filtered = [r for r in filtered if r.get('in_time')]
            elif status_filter in ('ABSENT', 'SP'):
                filtered = [r for r in filtered if r.get('in_status') == status_filter]
            elif status_filter == 'LATE':
                filtered = [r for r in filtered if r.get('in_status') == 'LATE_IN' or r.get('out_status') == 'LATE_OUT']
            elif status_filter == 'EARLY':
                filtered = [r for r in filtered if r.get('in_status') == 'EARLY_IN' or r.get('out_status') == 'EARLY_OUT']
            elif status_filter == 'MISSING_OUT':
                filtered = [r for r in filtered if r.get('out_status') == 'MISSING_OUT']
                
        filtered.sort(key=lambda x: str(x.get('attendance_date', '')), reverse=True)

        total_count = len(filtered)
        start_idx = (page - 1) * limit
        end_idx = start_idx + limit
        records = filtered[start_idx:end_idx]

    formatted_history = []
    for rec in records:
        formatted_history.append({
            "id": rec.get('id'),
            "school_id": rec.get('school_id', effective_school_id),
            "attendance_date": rec.get('attendance_date'),
            "in_time": rec.get('in_time'),
            "out_time": rec.get('out_time'),
            "in_status": rec.get('in_status'),
            "out_status": rec.get('out_status'),
            "reason": rec.get('reason')
        })

    total_pages = (total_count + limit - 1) // limit if total_count > 0 else 1

    return 200, {
        "status": "success",
        "history": formatted_history,
        "pagination": {
            "page": page,
            "limit": limit,
            "total": total_count,
            "total_pages": total_pages
        }
    }


def mark_special_attendance(admin_id: str, school_id: str, data: dict, ip_address: str = None) -> tuple[int, dict]:
    """
    Manually mark Special Attendance (SP) for a specific teacher and date.
    """
    teacher_id = data.get('teacher_id')
    attendance_date = data.get('attendance_date')
    reason = data.get('reason')

    if not teacher_id or not attendance_date or not reason:
        return 400, {"error": "invalid_request", "message": "Teacher ID, attendance_date, and reason are required."}
        
    reason = reason.strip()
    if len(reason) == 0:
        return 400, {"error": "invalid_request", "message": "Reason cannot be empty."}

    client = get_supabase_client()
    if not client:
        return 503, {"error": "database_unavailable", "message": "Database connection is unavailable."}

    effective_school_id = str(school_id).strip() if school_id else "a0000000-0000-0000-0000-000000001001"

    # Validate teacher exists and belongs to school
    t_res = client.table("teachers").select("id").eq("id", teacher_id).eq("school_id", effective_school_id).execute()
    if not t_res.data:
        return 404, {"error": "not_found", "message": "Teacher not found or unauthorized cross-tenant access."}

    try:
        # Check if attendance record already exists for the date
        att_res = client.table("attendance").select("id, in_time, in_status").eq("teacher_id", teacher_id).eq("attendance_date", attendance_date).execute()
        
        if att_res.data and len(att_res.data) > 0:
            existing = att_res.data[0]
            attendance_id = existing.get('id')
            
            # Scenario 1: Teacher has IN attendance (which also covers OUT and MISSING_OUT)
            if existing.get('in_time'):
                return 409, {"error": "already_exists", "message": "Teacher already has actual IN attendance for this date."}
            
            # Scenario 2: Teacher already has SP
            if existing.get('in_status') == 'SP':
                return 409, {"error": "already_exists", "message": "Teacher already has a Special Attendance (SP) record for this date."}
                
            # Scenario 3: Teacher already marked ABSENT
            if existing.get('in_status') == 'ABSENT':
                if data.get('confirm_overwrite') is True:
                    now_iso = get_current_utc_timestamp().isoformat()
                    client.table("attendance").update({
                        "in_status": "SP",
                        "reason": reason,
                        "marked_by": admin_id,
                        "updated_at": now_iso
                    }).eq("id", attendance_id).execute()
                    
                    record_audit_log(
                        user_type="ADMIN",
                        user_id=admin_id,
                        action="ABSENT_TO_SP",
                        details={"teacher_id": teacher_id, "attendance_date": attendance_date, "reason": reason, "attendance_id": attendance_id},
                        ip_address=ip_address,
                        school_id=effective_school_id
                    )
                    
                    return 200, {"status": "success", "message": f"Special attendance successfully marked for {attendance_date}."}
                else:
                    return 409, {"error": "already_exists", "message": "Teacher is already marked ABSENT for this date. Cannot silently overwrite."}
            
            # In case of any other status without in_time, fallback safe reject
            return 409, {"error": "already_exists", "message": "Attendance record already exists for this date."}
        else:
            # Insert new record
            attendance_id = str(uuid.uuid4())
            new_rec = {
                "id": attendance_id,
                "school_id": effective_school_id,
                "teacher_id": teacher_id,
                "attendance_date": attendance_date,
                "in_status": "SP",
                "reason": reason,
                "marked_by": admin_id
            }
            client.table("attendance").insert(new_rec).execute()
            
            record_audit_log(
                user_type="ADMIN",
                user_id=admin_id,
                action="MARKED_SPECIAL_ATTENDANCE",
                details={"teacher_id": teacher_id, "attendance_date": attendance_date, "reason": reason, "attendance_id": attendance_id},
                ip_address=ip_address,
                school_id=effective_school_id
            )
            
            return 200, {"status": "success", "message": f"Special attendance successfully marked for {attendance_date}."}
        
    except Exception as e:
        logger.error(f"Database error saving special attendance: {str(e)}")
        if "duplicate" in str(e).lower() or "unique" in str(e).lower():
             return 409, {"error": "already_exists", "message": "Special attendance already marked for this date."}
        return 500, {"error": "server_error", "message": "An error occurred while marking special attendance."}
