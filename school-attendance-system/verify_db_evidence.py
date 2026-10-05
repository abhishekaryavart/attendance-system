import os, sys, json
from datetime import datetime, date, time
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), 'backend')))
def jdef(obj):
    if isinstance(obj, (datetime, date, time)): return obj.isoformat()
    return str(obj)
from dotenv import load_dotenv
load_dotenv('backend/.env')
from services.supabase_service import get_supabase_client

try:
    client = get_supabase_client()
    target_date = "2024-04-15"
    
    schools = client.table("schools").select("id").limit(1).execute()
    school_id = str(schools.data[0]['id'])

    teachers = client.table("teachers").select("id, name, status").eq("school_id", school_id).execute()
    
    # We filter using python since name matching might be fuzzy
    ta0 = next((t for t in teachers.data if 'Active Teacher 0' in t['name']), None)
    ta1 = next((t for t in teachers.data if 'Active Teacher 1' in t['name']), None)
    ti1 = next((t for t in teachers.data if 'Inactive Teacher' in t['name']), None)

    print(json.dumps({"ta0": ta0, "ta1": ta1, "ti1": ti1}, indent=2, default=jdef))

    records = client.table("attendance").select("*").eq("attendance_date", target_date).eq("school_id", school_id).execute()

    print("EVIDENCE DATA:")
    print(json.dumps(records.data, indent=2, default=jdef))
    
    print("\n--- Testing Teacher with late IN (Scenario D) ---")
    from services.attendance_rules import finalize_daily_attendance
    late_teacher = client.table("teachers").select("id").eq("school_id", school_id).eq("status", "active").limit(3).execute().data[2]['id']
    late_att = {
        "school_id": school_id,
        "teacher_id": late_teacher,
        "attendance_date": target_date,
        "in_time": "2024-04-15T09:30:00Z", # Late
        "in_status": "LATE_IN"
    }
    client.table("attendance").delete().eq("teacher_id", late_teacher).eq("attendance_date", target_date).execute()
    client.table("attendance").insert(late_att).execute()
    finalize_daily_attendance(target_date, school_id=school_id)
    late_record = client.table("attendance").select("*").eq("teacher_id", late_teacher).eq("attendance_date", target_date).execute()
    print("SCENARIO D RECORD:")
    print(json.dumps(late_record.data, indent=2, default=jdef))
    
except Exception as e:
    print(f"Error generating evidence: {e}")
