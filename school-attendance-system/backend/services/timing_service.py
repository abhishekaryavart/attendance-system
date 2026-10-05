import uuid
import logging
import math
from datetime import datetime, timezone
from services.supabase_service import get_supabase_client
from services.auth_service import record_audit_log
from services.attendance_rules import validate_school_settings, get_school_settings, DEFAULT_SCHOOL_SETTINGS, _mock_teacher_timings

logger = logging.getLogger('school_attendance')

_mock_timing_history = []

def record_timing_history(school_id, teacher_id, teacher_name, setting_type, action, previous_values, new_values, admin_id):
    client = get_supabase_client()
    now_iso = datetime.now(timezone.utc).isoformat()
    record = {
        "id": str(uuid.uuid4()),
        "school_id": school_id,
        "teacher_id": teacher_id,
        "teacher_name": teacher_name,
        "setting_type": setting_type,
        "action": action,
        "previous_values": previous_values,
        "new_values": new_values,
        "changed_by": admin_id,
        "changed_at": now_iso
    }
    if client:
        try:
            client.table("timing_history").insert(record).execute()
        except Exception as e:
            logger.error(f"Failed to record timing history: {str(e)}")
    else:
        _mock_timing_history.append(record)

def update_school_timing(admin_id: str, school_id: str, data: dict, ip_address: str = None) -> tuple[int, dict]:
    old_settings = get_school_settings(school_id)
    
    new_settings = {
        "early_in_before": data.get("early_in_before", old_settings["early_in_before"]),
        "school_start_time": data.get("school_start_time", old_settings["school_start_time"]),
        "late_after": data.get("late_after", old_settings["late_after"]),
        "early_out_before": data.get("early_out_before", old_settings["early_out_before"]),
        "school_end_time": data.get("school_end_time", old_settings["school_end_time"]),
        "timezone": data.get("timezone", old_settings["timezone"]),
        "auto_absent_enabled": str(data.get("auto_absent_enabled", old_settings.get("auto_absent_enabled", False))).lower() in ['true', '1', 't'],
        "auto_absent_cutoff_time": data.get("auto_absent_cutoff_time", old_settings.get("auto_absent_cutoff_time", "12:00:00")),
        "sunday_working": str(data.get("sunday_working", old_settings.get("sunday_working", False))).lower() in ['true', '1', 't'],
    }
    
    is_valid, err = validate_school_settings(new_settings)
    if not is_valid:
        return 400, {"error": "validation_error", "message": err}
        
    from database.db_connection import get_transaction
    import json
    try:
        with get_transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM school_settings WHERE school_id = %s LIMIT 1", (school_id,))
                exists = cur.fetchone()
                
                if exists:
                    cur.execute("""
                        UPDATE school_settings 
                        SET early_in_before=%s, school_start_time=%s, late_after=%s, early_out_before=%s, school_end_time=%s, timezone=%s, auto_absent_enabled=%s, auto_absent_cutoff_time=%s, sunday_working=%s
                        WHERE school_id=%s
                    """, (new_settings['early_in_before'], new_settings['school_start_time'], new_settings['late_after'], new_settings['early_out_before'], new_settings['school_end_time'], new_settings['timezone'], new_settings['auto_absent_enabled'], new_settings['auto_absent_cutoff_time'], new_settings['sunday_working'], school_id))
                else:
                    cur.execute("""
                        INSERT INTO school_settings (school_id, early_in_before, school_start_time, late_after, early_out_before, school_end_time, timezone, auto_absent_enabled, auto_absent_cutoff_time, sunday_working)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """, (school_id, new_settings['early_in_before'], new_settings['school_start_time'], new_settings['late_after'], new_settings['early_out_before'], new_settings['school_end_time'], new_settings['timezone'], new_settings['auto_absent_enabled'], new_settings['auto_absent_cutoff_time'], new_settings['sunday_working']))
                
                now_iso = datetime.now(timezone.utc).isoformat()
                history_id = str(uuid.uuid4())
                cur.execute("""
                    INSERT INTO timing_history (id, school_id, setting_type, action, previous_values, new_values, changed_by, changed_at)
                    VALUES (%s, %s, 'SCHOOL_DEFAULT', 'UPDATED', %s, %s, %s, %s)
                """, (history_id, school_id, json.dumps(old_settings), json.dumps(new_settings), admin_id, now_iso))
                
    except Exception as e:
        logger.error(f"Error updating school settings: {str(e)}")
        return 500, {"error": "database_error", "message": str(e)}
        
    record_audit_log("ADMIN", admin_id, "SCHOOL_TIMING_UPDATED", {"school_id": school_id}, ip_address, school_id=school_id)
    return 200, {"status": "success", "message": "School timing updated successfully"}

def update_teacher_timing(admin_id: str, school_id: str, teacher_id: str, data: dict, ip_address: str = None) -> tuple[int, dict]:
    old_settings = None
    teacher_name = f"Teacher {teacher_id}"
    
    from database.db_connection import get_transaction
    import json
    try:
        with get_transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT name FROM teachers WHERE id=%s AND school_id=%s", (teacher_id, school_id))
                res = cur.fetchone()
                if res and res[0]:
                    teacher_name = res[0]
                    
                cur.execute("SELECT early_in_before, school_start_time, late_after, early_out_before, school_end_time, timezone FROM teacher_timings WHERE teacher_id=%s AND school_id=%s", (teacher_id, school_id))
                old_row = cur.fetchone()
                if old_row:
                    old_settings = {
                        "early_in_before": str(old_row[0]) if old_row[0] else None,
                        "school_start_time": str(old_row[1]) if old_row[1] else None,
                        "late_after": str(old_row[2]) if old_row[2] else None,
                        "early_out_before": str(old_row[3]) if old_row[3] else None,
                        "school_end_time": str(old_row[4]) if old_row[4] else None,
                        "timezone": old_row[5]
                    }
                
                action = "UPDATED" if old_settings else "CREATED"
                base_settings = old_settings if old_settings else get_school_settings(school_id)
                new_settings = {
                    "early_in_before": data.get("early_in_before", base_settings.get("early_in_before")),
                    "school_start_time": data.get("school_start_time", base_settings.get("school_start_time")),
                    "late_after": data.get("late_after", base_settings.get("late_after")),
                    "early_out_before": data.get("early_out_before", base_settings.get("early_out_before")),
                    "school_end_time": data.get("school_end_time", base_settings.get("school_end_time")),
                    "timezone": data.get("timezone", base_settings.get("timezone", "Asia/Kolkata")),
                }
                
                is_valid, err = validate_school_settings(new_settings)
                if not is_valid:
                    conn.rollback()
                    return 400, {"error": "validation_error", "message": err}
                
                if old_settings:
                    cur.execute("""
                        UPDATE teacher_timings
                        SET early_in_before=%s, school_start_time=%s, late_after=%s, early_out_before=%s, school_end_time=%s, timezone=%s
                        WHERE teacher_id=%s AND school_id=%s
                    """, (new_settings['early_in_before'], new_settings['school_start_time'], new_settings['late_after'], new_settings['early_out_before'], new_settings['school_end_time'], new_settings['timezone'], teacher_id, school_id))
                else:
                    cur.execute("""
                        INSERT INTO teacher_timings (teacher_id, school_id, early_in_before, school_start_time, late_after, early_out_before, school_end_time, timezone)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """, (teacher_id, school_id, new_settings['early_in_before'], new_settings['school_start_time'], new_settings['late_after'], new_settings['early_out_before'], new_settings['school_end_time'], new_settings['timezone']))
                
                now_iso = datetime.now(timezone.utc).isoformat()
                history_id = str(uuid.uuid4())
                cur.execute("""
                    INSERT INTO timing_history (id, school_id, teacher_id, teacher_name, setting_type, action, previous_values, new_values, changed_by, changed_at)
                    VALUES (%s, %s, %s, %s, 'INDIVIDUAL_TEACHER', %s, %s, %s, %s, %s)
                """, (history_id, school_id, teacher_id, teacher_name, action, json.dumps(old_settings) if old_settings else None, json.dumps(new_settings), admin_id, now_iso))
                
    except Exception as e:
        return 500, {"error": "database_error", "message": str(e)}

    record_audit_log("ADMIN", admin_id, "TEACHER_TIMING_UPDATED", {"teacher_id": teacher_id}, ip_address, school_id=school_id)
    return 200, {"status": "success", "message": "Teacher timing updated successfully"}

def reset_teacher_timing(admin_id: str, school_id: str, teacher_id: str, ip_address: str = None) -> tuple[int, dict]:
    old_settings = None
    teacher_name = f"Teacher {teacher_id}"
    from database.db_connection import get_transaction
    import json
    
    try:
        with get_transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT name FROM teachers WHERE id=%s AND school_id=%s", (teacher_id, school_id))
                res = cur.fetchone()
                if res and res[0]:
                    teacher_name = res[0]
                    
                cur.execute("SELECT early_in_before, school_start_time, late_after, early_out_before, school_end_time, timezone FROM teacher_timings WHERE teacher_id=%s AND school_id=%s", (teacher_id, school_id))
                old_row = cur.fetchone()
                if not old_row:
                    conn.rollback()
                    return 404, {"error": "not_found", "message": "No custom timing found for this teacher."}
                    
                old_settings = {
                    "early_in_before": str(old_row[0]) if old_row[0] else None,
                    "school_start_time": str(old_row[1]) if old_row[1] else None,
                    "late_after": str(old_row[2]) if old_row[2] else None,
                    "early_out_before": str(old_row[3]) if old_row[3] else None,
                    "school_end_time": str(old_row[4]) if old_row[4] else None,
                    "timezone": old_row[5]
                }
                
                # Delete timing overrides
                cur.execute("DELETE FROM teacher_timings WHERE teacher_id=%s AND school_id=%s", (teacher_id, school_id))
                
                # Insert history log
                now_iso = datetime.now(timezone.utc).isoformat()
                history_id = str(uuid.uuid4())
                cur.execute("""
                    INSERT INTO timing_history (id, school_id, teacher_id, teacher_name, setting_type, action, previous_values, new_values, changed_by, changed_at)
                    VALUES (%s, %s, %s, %s, 'INDIVIDUAL_TEACHER', 'RESET', %s, NULL, %s, %s)
                """, (history_id, school_id, teacher_id, teacher_name, json.dumps(old_settings), admin_id, now_iso))
                
    except Exception as e:
        logger.error(f"Error resetting teacher timing: {str(e)}")
        return 500, {"error": "database_error", "message": str(e)}
        
    record_audit_log("ADMIN", admin_id, "TEACHER_TIMING_RESET", {"teacher_id": teacher_id}, ip_address, school_id=school_id)
    return 200, {"status": "success", "message": "Teacher timing reset to school default successfully"}

def get_timing_history(school_id: str, page: int = 1, limit: int = 20, teacher_id: str = None, setting_type: str = None) -> tuple[int, dict]:
    client = get_supabase_client()
    page = max(1, page)
    limit = max(1, min(100, limit))
    offset = (page - 1) * limit
    
    records = []
    total_count = 0
    
    if client:
        try:
            query = client.table("timing_history").select("*", count="exact").eq("school_id", school_id)
            if teacher_id:
                query = query.eq("teacher_id", teacher_id)
            if setting_type:
                query = query.eq("setting_type", setting_type)
                
            res = query.order("changed_at", desc=True).range(offset, offset + limit - 1).execute()
            if res.data is not None:
                records = res.data
                total_count = res.count if res.count is not None else len(records)
        except Exception as e:
            logger.error(f"Error querying timing history: {str(e)}")
            return 500, {"error": "database_error", "message": str(e)}
    else:
        filtered = [r for r in _mock_timing_history if r.get('school_id') == school_id]
        if teacher_id:
            filtered = [r for r in filtered if r.get('teacher_id') == teacher_id]
        if setting_type:
            filtered = [r for r in filtered if r.get('setting_type') == setting_type]
            
        filtered.sort(key=lambda x: x.get('changed_at', ''), reverse=True)
        total_count = len(filtered)
        start_idx = offset
        end_idx = start_idx + limit
        records = filtered[start_idx:end_idx]
        
    total_pages = math.ceil(total_count / limit) if total_count > 0 else 1
    
    return 200, {
        "status": "success",
        "history": records,
        "pagination": {
            "page": page,
            "limit": limit,
            "total": total_count,
            "total_pages": total_pages
        }
    }
