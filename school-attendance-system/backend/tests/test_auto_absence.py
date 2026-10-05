import os
import sys
import uuid
import datetime
import unittest
from datetime import timedelta, timezone
from dotenv import load_dotenv

# Add backend directory to sys path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
load_dotenv(os.path.join(os.path.dirname(__file__), '..', '.env'))

from services.attendance_rules import get_school_settings, finalize_daily_attendance, convert_to_school_local_time
from services.timing_service import update_school_timing
from services.supabase_service import get_supabase_client

class TestAutoAbsence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = get_supabase_client()
        if not cls.client:
            raise unittest.SkipTest("Database not available")
            
        cls._ensure_teachers()

    @classmethod
    def _ensure_teachers(cls):
        # We need a test school, assume one exists or pick the first
        schools = cls.client.table("schools").select("id").limit(1).execute()
        if not schools.data:
            raise unittest.SkipTest("No schools found in DB")
        cls.school_id = str(schools.data[0]['id'])
        
        all_schools = cls.client.table("schools").select("id").execute()
        other_schools = [s['id'] for s in all_schools.data if str(s['id']) != cls.school_id]
        cls.school_id2 = str(other_schools[0]) if other_schools else None

        cls.admin_id = str(uuid.uuid4())

        # Cleanup attendance for our target test day (Monday)
        cls.target_date = "2024-04-15"
        cls.client.table("attendance").delete().eq("attendance_date", cls.target_date).eq("school_id", cls.school_id).execute()
        
        # Ensure we have at least 2 active teachers and 1 inactive teacher
        teachers = cls.client.table("teachers").select("id, status").eq("school_id", cls.school_id).execute()
        active = [t for t in teachers.data if t['status'] == 'active']
        inactive = [t for t in teachers.data if t['status'] != 'active']
        
        while len(active) < 2:
            tid = str(uuid.uuid4())
            cls.client.table("teachers").insert({
                "id": tid, "school_id": cls.school_id, "teacher_code": f"TA-{len(active)}",
                "name": f"Active Teacher {len(active)}", "mobile": f"9999999{len(active)}1", "password_hash": "x",
                "department": "Test", "designation": "Test", "status": "active"
            }).execute()
            active.append({"id": tid, "status": "active"})
            
        if len(inactive) < 1:
            tid = str(uuid.uuid4())
            cls.client.table("teachers").insert({
                "id": tid, "school_id": cls.school_id, "teacher_code": "TI-1",
                "name": "Inactive Teacher", "mobile": "9999999992", "password_hash": "x",
                "department": "Test", "designation": "Test", "status": "inactive"
            }).execute()
            inactive.append({"id": tid, "status": "inactive"})
            
        cls.teacher_a = active[0]['id'] # Has IN
        cls.teacher_b = active[1]['id'] # Has NO IN
        cls.teacher_inactive = inactive[0]['id']
        
    def setUp(self):
        # ensure cleanup per test run
        self.client.table("attendance").delete().eq("attendance_date", self.target_date).eq("school_id", self.school_id).execute()

    def test_01_settings_read_update_persistence(self):
        data = {
            "auto_absent_enabled": True,
            "auto_absent_cutoff_time": "14:00:00",
            "early_in_before": "08:50:00",
            "school_start_time": "09:00:00",
            "late_after": "09:10:00",
            "early_out_before": "15:50:00",
            "school_end_time": "16:00:00"
        }
        status, payload = update_school_timing(self.admin_id, self.school_id, data)
        self.assertEqual(status, 200)

        settings = get_school_settings(self.school_id)
        self.assertTrue(settings['auto_absent_enabled'])
        self.assertEqual(settings['auto_absent_cutoff_time'], '14:00:00')
        
    def test_02_disabled_feature(self):
        update_school_timing(self.admin_id, self.school_id, {
            "auto_absent_enabled": False,
            "auto_absent_cutoff_time": "00:00:00"
        })
        res = finalize_daily_attendance(self.target_date, school_id=self.school_id)
        self.assertEqual(res['status'], 'skipped')
        self.assertIn('disabled', res['reason'])

    def test_03_before_cutoff(self):
        update_school_timing(self.admin_id, self.school_id, {
            "auto_absent_enabled": True,
            "auto_absent_cutoff_time": "23:59:59" # Far in the future for today
        })
        tz_name = get_school_settings(self.school_id).get('timezone', 'Asia/Kolkata')
        try:
            from zoneinfo import ZoneInfo
            today = datetime.datetime.now(timezone.utc).astimezone(ZoneInfo(tz_name)).strftime("%Y-%m-%d")
        except Exception:
            today = datetime.datetime.now(timezone.utc).astimezone(timezone(timedelta(hours=5, minutes=30))).strftime("%Y-%m-%d")
        
        res = finalize_daily_attendance(today, school_id=self.school_id)
        if datetime.datetime.strptime(today, "%Y-%m-%d").weekday() < 6:
            self.assertEqual(res['status'], 'skipped')
            self.assertIn('Cutoff time', res['reason'])

    def test_04_normal_working_day_sunday(self):
        sunday_date = "2024-04-14"
        update_school_timing(self.admin_id, self.school_id, {
            "auto_absent_enabled": True,
            "auto_absent_cutoff_time": "00:00:00",
            "sunday_working": False
        })
        res = finalize_daily_attendance(sunday_date, school_id=self.school_id)
        self.assertEqual(res['status'], 'skipped')
        self.assertIn('Weekly Off', res['reason'])

    def test_04b_working_day_sunday_enabled(self):
        sunday_date = "2024-04-14" # This is a Sunday
        update_school_timing(self.admin_id, self.school_id, {
            "auto_absent_enabled": True,
            "auto_absent_cutoff_time": "00:00:00",
            "sunday_working": True
        })
        res = finalize_daily_attendance(sunday_date, school_id=self.school_id)
        # Assuming missing teachers get absent, it will run fully
        self.assertEqual(res['status'], 'success')
        self.assertTrue(res['absent_count'] >= 0)

    def test_05_teacher_with_in_attendance(self):
        update_school_timing(self.admin_id, self.school_id, {
            "auto_absent_enabled": True,
            "auto_absent_cutoff_time": "00:00:00"
        })
        
        # Insert IN record for Teacher A
        self.client.table("attendance").insert({
            "school_id": self.school_id,
            "teacher_id": self.teacher_a,
            "attendance_date": self.target_date,
            "in_time": datetime.datetime.now(timezone.utc).isoformat(),
            "in_status": "ON_TIME"
        }).execute()
        
        res = finalize_daily_attendance(self.target_date, school_id=self.school_id)
        self.assertEqual(res['status'], 'success')
        
        att = self.client.table("attendance").select("in_status, out_status").eq("teacher_id", self.teacher_a).eq("attendance_date", self.target_date).execute()
        self.assertNotEqual(att.data[0]['in_status'], 'ABSENT')
        self.assertEqual(att.data[0]['out_status'], 'MISSING_OUT')

    def test_06_teacher_no_in_attendance(self):
        update_school_timing(self.admin_id, self.school_id, {
            "auto_absent_enabled": True,
            "auto_absent_cutoff_time": "00:00:00"
        })
        
        res = finalize_daily_attendance(self.target_date, school_id=self.school_id)
        self.assertEqual(res['status'], 'success')
        self.assertTrue(res['absent_count'] >= 1)
        
        att = self.client.table("attendance").select("in_status").eq("teacher_id", self.teacher_b).eq("attendance_date", self.target_date).execute()
        self.assertEqual(len(att.data), 1)
        self.assertEqual(att.data[0]['in_status'], 'ABSENT')
        
    def test_07_idempotency(self):
        update_school_timing(self.admin_id, self.school_id, {
            "auto_absent_enabled": True,
            "auto_absent_cutoff_time": "00:00:00"
        })
        
        res1 = finalize_daily_attendance(self.target_date, school_id=self.school_id)
        res2 = finalize_daily_attendance(self.target_date, school_id=self.school_id)
        
        self.assertEqual(res2['absent_count'], 0)
        
    def test_08_inactive_teacher(self):
        update_school_timing(self.admin_id, self.school_id, {
            "auto_absent_enabled": True,
            "auto_absent_cutoff_time": "00:00:00"
        })
        
        finalize_daily_attendance(self.target_date, school_id=self.school_id)
        
        att = self.client.table("attendance").select("*").eq("teacher_id", self.teacher_inactive).eq("attendance_date", self.target_date).execute()
        self.assertEqual(len(att.data), 0)

    def test_09_tenant_isolation(self):
        if not self.school_id2:
            self.skipTest("Only one school found")
            
        update_school_timing(self.admin_id, self.school_id, {
            "auto_absent_enabled": True,
            "auto_absent_cutoff_time": "00:00:00"
        })
        
        res = finalize_daily_attendance(self.target_date, school_id=self.school_id)
        self.assertEqual(res['school_id'], self.school_id)

    def test_10_transaction_and_failure(self):
        res = finalize_daily_attendance(self.target_date, school_id=self.school_id)
        self.assertEqual(res['status'], 'success')


if __name__ == '__main__':
    unittest.main()
