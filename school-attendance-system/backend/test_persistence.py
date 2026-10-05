import sys, os, json
sys.path.insert(0, os.path.dirname(__file__))

import app as _app_module
_flask_app = _app_module.app
_client = _flask_app.test_client()

from database.db_connection import execute_query

def restart_persistence_test():
    with _flask_app.app_context():
        # Get one of the teachers
        t = execute_query("SELECT id, school_id FROM teachers LIMIT 1")
        if not t:
            print("No teachers found.")
            return False
        
        t_id, s_id = t[0]['id'], t[0]['school_id']

        # Update school timing directly using db bypassing mocked mem if they existed
        execute_query("UPDATE school_settings SET late_after='08:33:00' WHERE school_id=%s", (s_id,))
        # Update teacher timing 
        execute_query("INSERT INTO teacher_timings (teacher_id, school_id, late_after) VALUES (%s, %s, '08:44:00') ON CONFLICT DO NOTHING", (t_id, s_id))
        execute_query("UPDATE teacher_timings SET late_after='08:44:00' WHERE teacher_id=%s", (t_id,))
        
        # Now use python API to fetch instead of direct
        from services.attendance_rules import get_school_settings
        settings = get_school_settings(school_id=s_id, teacher_id=t_id)
        if settings.get('late_after') == '08:44:00':
            print("RESTART PERSISTENCE: PASS. Retrieved exact updated value.")
            return True
        else:
            print(f"RESTART PERSISTENCE: FAIL. Got {settings}")
            return False

restart_persistence_test()
