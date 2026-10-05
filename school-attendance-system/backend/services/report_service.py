import logging
from datetime import datetime, timezone, timedelta
from calendar import monthrange
from services.supabase_service import get_supabase_client
from services.auth_service import _mock_teachers
from services.attendance_service import _mock_attendance_records
from services.attendance_rules import get_school_settings
from utils.time_utils import get_attendance_date, validate_date_string, validate_month_string

logger = logging.getLogger('school_attendance')

VALID_ATTENDANCE_STATUSES = {
    'EARLY_IN', 'ON_TIME', 'LATE_IN', 'ABSENT', 'SP',
    'EARLY_OUT', 'ON_TIME_OUT', 'LATE_OUT', 'MISSING_OUT'
}


def get_daily_report(date_str: str, department: str = None, designation: str = None, status: str = None, attendance_status: str = None, school_id: str = None) -> tuple[int, dict]:
    """
    Retrieves daily attendance report for all teachers for a specific date (YYYY-MM-DD) within a school scope.
    Includes summary statistics and supports filtering.
    """
    if not validate_date_string(date_str):
        return 400, {"error": "invalid_request", "message": "Date must be in valid YYYY-MM-DD format."}

    if attendance_status:
        att_status_clean = attendance_status.strip().upper()
        if att_status_clean not in VALID_ATTENDANCE_STATUSES:
            return 400, {"error": "invalid_request", "message": f"Invalid attendance_status filter '{attendance_status}'."}

    settings = get_school_settings(school_id)
    school_tz = settings.get("timezone", "Asia/Kolkata")
    today_date = get_attendance_date(school_tz)

    is_finalized_day = (date_str < today_date)

    try:
        client = get_supabase_client()
    except Exception as e:
        logger.error(f"get_daily_report: DB client error: {e}")
        client = None
    teachers_list = []
    attendance_records = []

    if client:
        try:
            t_query = client.table("teachers").select("*")
            if school_id:
                t_query = t_query.eq("school_id", str(school_id).strip())
            t_res = t_query.execute()
            if t_res.data:
                teachers_list = t_res.data

            att_query = client.table("attendance").select("*").eq("attendance_date", date_str)
            if school_id:
                att_query = att_query.eq("school_id", str(school_id).strip())
            att_res = att_query.execute()
            if att_res.data:
                attendance_records = att_res.data
        except Exception as e:
            logger.error(f"Error querying daily report data: {str(e)}")

    if not teachers_list:
        teachers_list = [t for t in _mock_teachers if not school_id or t.get('school_id') == str(school_id).strip()]
        attendance_records = [rec for rec in _mock_attendance_records if rec['attendance_date'] == date_str and (not school_id or rec.get('school_id') == str(school_id).strip())]

    att_by_teacher = {str(rec['teacher_id']): rec for rec in attendance_records}

    records = []
    summary = {
        "total_teachers": 0,
        "present": 0,
        "absent": 0,
        "special": 0,
        "checked_in": 0,
        "checked_out": 0,
        "missing_out": 0,
        "early_in": 0,
        "on_time_in": 0,
        "late_in": 0,
        "early_out": 0,
        "on_time_out": 0,
        "late_out": 0
    }

    for t in teachers_list:
        t_id = str(t['id'])

        # Teacher filters
        if status and t.get('status', '').lower() != status.strip().lower():
            continue
        if department and t.get('department', '').lower() != department.strip().lower():
            continue
        if designation and t.get('designation', '').lower() != designation.strip().lower():
            continue

        summary["total_teachers"] += 1

        att = att_by_teacher.get(t_id)

        in_time = att.get('in_time') if att else None
        out_time = att.get('out_time') if att else None
        in_status = att.get('in_status') if att else None
        out_status = att.get('out_status') if att else None

        if not att and is_finalized_day:
            in_status = "ABSENT"

        reason = att.get('reason') if att else None

        if in_time is not None:
            summary["present"] += 1
            summary["checked_in"] += 1

        if out_time is not None:
            summary["checked_out"] += 1

        if in_status == "ABSENT":
            summary["absent"] += 1
        elif in_status == "SP":
            summary["special"] += 1
        elif in_status == "EARLY_IN":
            summary["early_in"] += 1
        elif in_status == "ON_TIME":
            summary["on_time_in"] += 1
        elif in_status == "LATE_IN":
            summary["late_in"] += 1

        if out_status == "MISSING_OUT":
            summary["missing_out"] += 1
        elif out_status == "EARLY_OUT":
            summary["early_out"] += 1
        elif out_status == "ON_TIME_OUT":
            summary["on_time_out"] += 1
        elif out_status == "LATE_OUT":
            summary["late_out"] += 1

        rec_entry = {
            "teacher_id": t_id,
            "school_id": t.get('school_id', school_id),
            "teacher_code": t.get('teacher_code'),
            "teacher_name": t.get('name'),
            "department": t.get('department'),
            "designation": t.get('designation'),
            "attendance_date": date_str,
            "in_time": in_time,
            "in_status": in_status,
            "out_time": out_time,
            "out_status": out_status,
            "reason": reason
        }

        # Attendance status filter
        if attendance_status:
            target_status = attendance_status.strip().upper()
            if in_status != target_status and out_status != target_status:
                continue

        records.append(rec_entry)

    return 200, {
        "date": date_str,
        "school_id": school_id,
        "summary": summary,
        "records": records
    }

def get_range_report(start_date: str, end_date: str, school_id: str = None) -> tuple[int, dict]:
    """Retrieve attendance records for a specific date range."""
    if not validate_date_string(start_date) or not validate_date_string(end_date):
        return 400, {"error": "invalid_request", "message": "Start and End dates must be valid YYYY-MM-DD."}
    if start_date > end_date:
        return 400, {"error": "invalid_request", "message": "Start date cannot remain after end date."}

    try:
        client = get_supabase_client()
    except Exception as e:
        logger.error(f"get_range_report: DB client error: {e}")
        client = None
    attendance_records = []
    teachers_dict = {}

    if client:
        try:
            t_res = client.table("teachers").select("*").eq("school_id", str(school_id).strip()).execute()
            if t_res.data:
                teachers_dict = {str(t['id']): t for t in t_res.data}
                
            att_res = client.table("attendance").select("*").gte("attendance_date", start_date).lte("attendance_date", end_date).eq("school_id", str(school_id).strip()).execute()
            if att_res.data:
                attendance_records = att_res.data
        except Exception as e:
            logger.error(f"Error querying range report data: {str(e)}")

    if not teachers_dict:
        teachers_dict = {str(t['id']): t for t in _mock_teachers if not school_id or t.get('school_id') == str(school_id).strip()}
        attendance_records = [rec for rec in _mock_attendance_records if start_date <= rec['attendance_date'] <= end_date and (not school_id or rec.get('school_id') == str(school_id).strip())]

    records = []
    for att in attendance_records:
        t_id = str(att.get('teacher_id'))
        t = teachers_dict.get(t_id, {})
        
        records.append({
            "teacher_id": t_id,
            "school_id": t.get('school_id', school_id),
            "teacher_code": t.get('teacher_code'),
            "teacher_name": t.get('name'),
            "department": t.get('department'),
            "designation": t.get('designation'),
            "attendance_date": att.get('attendance_date'),
            "in_time": att.get('in_time'),
            "in_status": att.get('in_status'),
            "out_time": att.get('out_time'),
            "out_status": att.get('out_status'),
            "reason": att.get('reason')
        })
        
    records.sort(key=lambda x: (x['attendance_date'], x['teacher_name'] or ""))

    return 200, {
        "start_date": start_date,
        "end_date": end_date,
        "school_id": school_id,
        "records": records
    }



def get_monthly_report(month_str: str, teacher_id: str = None, school_id: str = None) -> tuple[int, dict]:
    """
    Retrieves monthly attendance summary for teachers for a specific month (YYYY-MM) within a school scope.
    """
    if not validate_month_string(month_str):
        return 400, {"error": "invalid_request", "message": "Month must be in valid YYYY-MM format."}

    year, month = map(int, month_str.strip().split('-'))
    _, num_days = monthrange(year, month)

    start_date = f"{month_str}-01"
    end_date = f"{month_str}-{num_days:02d}"

    client = get_supabase_client()
    teachers_list = []
    attendance_records = []

    if client:
        try:
            t_query = client.table("teachers").select("*")
            if school_id:
                t_query = t_query.eq("school_id", str(school_id).strip())
            if teacher_id:
                t_query = t_query.eq("id", teacher_id.strip())
            t_res = t_query.execute()
            if t_res.data:
                teachers_list = t_res.data

            att_query = client.table("attendance").select("*").gte("attendance_date", start_date).lte("attendance_date", end_date)
            if school_id:
                att_query = att_query.eq("school_id", str(school_id).strip())
            att_res = att_query.execute()
            if att_res.data:
                attendance_records = att_res.data
        except Exception as e:
            logger.error(f"Error querying monthly report data: {str(e)}")

    if not teachers_list:
        teachers_list = [t for t in _mock_teachers if (not school_id or t.get('school_id') == str(school_id).strip()) and (not teacher_id or t.get('id') == teacher_id.strip())]
        attendance_records = [rec for rec in _mock_attendance_records if start_date <= rec['attendance_date'] <= end_date and (not school_id or rec.get('school_id') == str(school_id).strip())]

    if teacher_id and not teachers_list:
        return 404, {"error": "not_found", "message": "Teacher not found."}

    records_by_teacher = {}
    for rec in attendance_records:
        t_id = str(rec['teacher_id'])
        if t_id not in records_by_teacher:
            records_by_teacher[t_id] = []
        records_by_teacher[t_id].append(rec)

    teachers_summary = []
    single_teacher_details = []

    for t in teachers_list:
        t_id = str(t['id'])
        teacher_recs = records_by_teacher.get(t_id, [])

        working_days = num_days
        present_days = sum(1 for r in teacher_recs if r.get('in_time') is not None)
        absent_days = sum(1 for r in teacher_recs if r.get('in_status') == 'ABSENT')
        special_days = sum(1 for r in teacher_recs if r.get('in_status') == 'SP')
        late_in_days = sum(1 for r in teacher_recs if r.get('in_status') == 'LATE_IN')
        early_in_days = sum(1 for r in teacher_recs if r.get('in_status') == 'EARLY_IN')
        early_out_days = sum(1 for r in teacher_recs if r.get('out_status') == 'EARLY_OUT')
        missing_out_days = sum(1 for r in teacher_recs if r.get('out_status') == 'MISSING_OUT')

        t_summary = {
            "teacher_id": t_id,
            "school_id": t.get('school_id', school_id),
            "teacher_code": t.get('teacher_code'),
            "teacher_name": t.get('name'),
            "working_days": working_days,
            "present_days": present_days,
            "absent_days": absent_days,
            "special_days": special_days,
            "late_in_days": late_in_days,
            "early_in_days": early_in_days,
            "missing_out_days": missing_out_days,
            "early_out_days": early_out_days
        }
        teachers_summary.append(t_summary)

        if teacher_id:
            for r in sorted(teacher_recs, key=lambda x: x['attendance_date']):
                single_teacher_details.append({
                    "date": r.get('attendance_date'),
                    "in_time": r.get('in_time'),
                    "in_status": r.get('in_status'),
                    "out_time": r.get('out_time'),
                    "out_status": r.get('out_status'),
                    "reason": r.get('reason')
                })

    resp = {
        "month": month_str,
        "school_id": school_id,
        "teachers": teachers_summary
    }

    if teacher_id:
        resp["details"] = single_teacher_details

    return 200, resp


def get_admin_attendance_summary(date_str: str = None, school_id: str = None) -> tuple[int, dict]:
    """
    Lightweight summary stats endpoint for Admin Dashboard.
    """
    settings = get_school_settings(school_id)
    school_tz = settings.get("timezone", "Asia/Kolkata")

    if not date_str:
        date_str = get_attendance_date(school_tz)

    if not validate_date_string(date_str):
        return 400, {"error": "invalid_request", "message": "Date must be in valid YYYY-MM-DD format."}

    code, daily_res = get_daily_report(date_str, school_id=school_id)
    if code != 200:
        return code, daily_res

    return 200, {
        "date": date_str,
        "school_id": school_id,
        "summary": daily_res.get("summary", {})
    }
