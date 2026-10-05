import os
import sys
import uuid
import datetime
import unittest
from datetime import timedelta, timezone
from dotenv import load_dotenv

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
load_dotenv(os.path.join(os.path.dirname(__file__), '..', '.env'))

from services.attendance_service import mark_special_attendance, get_today_attendance_for_teacher
from services.attendance_rules import finalize_daily_attendance
from services.timing_service import update_school_timing
from services.supabase_service import get_supabase_client

class TestSpecialAttendance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = get_supabase_client()
        if not cls.client:
            raise unittest.SkipTest("Database not available")
        cls._ensure_teachers()

    @classmethod
    def _ensure_teachers(cls):
        schools = cls.client.table("schools").select("id").limit(1).execute()
        if not schools.data:
            raise unittest.SkipTest("No schools found in DB")
        cls.school_id = str(schools.data[0]['id'])
        
        all_schools = cls.client.table("schools").select("id").execute()
        other_schools = [s['id'] for s in all_schools.data if str(s['id']) != cls.school_id]
        cls.school_id2 = str(other_schools[0]) if other_schools else None

        cls.admin_id = str(uuid.uuid4())
        cls.target_date_sunday = "2024-04-14" # Sunday
        cls.target_date_monday = "2024-04-15" # Monday
        
        # Cleanup
        cls.client.table("attendance").delete().eq("school_id", cls.school_id).in_("attendance_date", [cls.target_date_sunday, cls.target_date_monday]).execute()
        
        teachers = cls.client.table("teachers").select("id, status").eq("school_id", cls.school_id).execute()
        active = [t for t in teachers.data if t['status'] == 'active']
        
        while len(active) < 2:
            tid = str(uuid.uuid4())
            cls.client.table("teachers").insert({
                "id": tid, "school_id": cls.school_id, "teacher_code": f"SP-{len(active)}",
                "name": f"SP Teacher {len(active)}", "mobile": f"8888888{len(active)}1", "password_hash": "x",
                "department": "Test", "designation": "Test", "status": "active"
            }).execute()
            active.append({"id": tid, "status": "active"})
            
        cls.teacher_sp1 = active[0]['id']
        cls.teacher_sp2 = active[1]['id']

    def setUp(self):
        self.client.table("attendance").delete().eq("school_id", self.school_id).in_("attendance_date", [self.target_date_sunday, self.target_date_monday]).execute()
        update_school_timing(self.admin_id, self.school_id, {
            "auto_absent_enabled": True,
            "auto_absent_cutoff_time": "00:00:00",
            "sunday_working": False
        })
        
    def test_01_mark_special_attendance(self):
        # 1. Authorized TEACHER_ADMIN creates Sunday SP successfully
        data = {
            "teacher_id": self.teacher_sp1,
            "attendance_date": self.target_date_sunday,
            "reason": "Sunday Exam Duty"
        }
        status, payload = mark_special_attendance(self.admin_id, self.school_id, data)
        self.assertEqual(status, 200)
        self.assertEqual(payload['status'], 'success')
        
    def test_02_missing_fields(self):
        # 8. Missing reason/required fields are validated
        data = {
            "teacher_id": self.teacher_sp1,
            "attendance_date": self.target_date_sunday,
            "reason": " "
        }
        status, payload = mark_special_attendance(self.admin_id, self.school_id, data)
        self.assertEqual(status, 400)
        
    def test_03_invalid_cross_tenant_teacher(self):
        # 6. Cross-tenant teacher selection is rejected & 7. Invalid Teacher ID
        if not self.school_id2:
            self.skipTest("No second school available for cross-tenant check")
            
        data = {
            "teacher_id": self.teacher_sp1,
            "attendance_date": self.target_date_sunday,
            "reason": "Cross Tenant Test"
        }
        status, payload = mark_special_attendance(self.admin_id, self.school_id2, data)
        self.assertEqual(status, 404)
        
    def test_04_duplicate_sp_mark(self):
        # 5. Duplicate SP for the same teacher and date is rejected
        data = {
            "teacher_id": self.teacher_sp1,
            "attendance_date": self.target_date_sunday,
            "reason": "Sunday Duty"
        }
        status1, payload1 = mark_special_attendance(self.admin_id, self.school_id, data)
        self.assertEqual(status1, 200)
        
        status2, payload2 = mark_special_attendance(self.admin_id, self.school_id, data)
        self.assertEqual(status2, 409)
        self.assertIn("already has a Special Attendance (SP) record", payload2['message'])
        
        # Verify it hasn't duplicated rows
        recs = self.client.table("attendance").select("id").eq("teacher_id", self.teacher_sp1).eq("attendance_date", self.target_date_sunday).execute()
        self.assertEqual(len(recs.data), 1)
        
    def test_04c_prevent_overwriting_absent(self):
        # Insert ABSENT record manually
        self.client.table("attendance").insert({
            "school_id": self.school_id,
            "teacher_id": self.teacher_sp2,
            "attendance_date": self.target_date_monday,
            "in_status": "ABSENT"
        }).execute()
        
        data = {
            "teacher_id": self.teacher_sp2,
            "attendance_date": self.target_date_monday,
            "reason": "Overwriting ABSENT"
        }
        status, payload = mark_special_attendance(self.admin_id, self.school_id, data)
        self.assertEqual(status, 409)
        self.assertIn("already marked ABSENT", payload['message'])
        
    def test_05_sunday_sp_remains_after_finalization(self):
        # 4. Sunday SP record remains available after finalization
        data = {
            "teacher_id": self.teacher_sp1,
            "attendance_date": self.target_date_sunday,
            "reason": "Sunday Event"
        }
        mark_special_attendance(self.admin_id, self.school_id, data)
        
        # Trigger finalization
        update_school_timing(self.admin_id, self.school_id, {
            "auto_absent_enabled": True,
            "auto_absent_cutoff_time": "00:00:00",
            "sunday_working": True # Make Sunday a working day to force finalizer to run
        })
        
        res = finalize_daily_attendance(self.target_date_sunday, school_id=self.school_id)
        self.assertEqual(res['status'], 'success')
        
        # Verify SP wasn't overwritten by ABSENT
        recs = self.client.table("attendance").select("in_status").eq("teacher_id", self.teacher_sp1).eq("attendance_date", self.target_date_sunday).execute()
        self.assertEqual(recs.data[0]['in_status'], 'SP')
        
    def test_06_monday_sp_prevents_absent(self):
        # 9. Monday-Saturday ABSENT behavior unchanged but SP protects it
        data = {
            "teacher_id": self.teacher_sp1,
            "attendance_date": self.target_date_monday,
            "reason": "Offsite Meeting"
        }
        mark_special_attendance(self.admin_id, self.school_id, data)
        
        res = finalize_daily_attendance(self.target_date_monday, school_id=self.school_id)
        self.assertEqual(res['status'], 'success')
        
        # teacher_sp1 should be SP, teacher_sp2 should be ABSENT
        rec1 = self.client.table("attendance").select("in_status").eq("teacher_id", self.teacher_sp1).eq("attendance_date", self.target_date_monday).execute()
        self.assertEqual(rec1.data[0]['in_status'], 'SP')
        
        rec2 = self.client.table("attendance").select("in_status").eq("teacher_id", self.teacher_sp2).eq("attendance_date", self.target_date_monday).execute()
        self.assertEqual(rec2.data[0]['in_status'], 'ABSENT')
        
    def test_07_sp_on_real_attendance_rejected(self):
        # Insert real attendance
        self.client.table("attendance").insert({
            "school_id": self.school_id,
            "teacher_id": self.teacher_sp1,
            "attendance_date": self.target_date_monday,
            "in_time": datetime.datetime.now(timezone.utc).isoformat(),
            "in_status": "ON_TIME"
        }).execute()
        
        data = {
            "teacher_id": self.teacher_sp1,
            "attendance_date": self.target_date_monday,
            "reason": "Trying SP after check-in"
        }
        status, payload = mark_special_attendance(self.admin_id, self.school_id, data)
        self.assertEqual(status, 409)
        self.assertIn("already has actual IN attendance", payload['message'])

if __name__ == '__main__':
    unittest.main()
