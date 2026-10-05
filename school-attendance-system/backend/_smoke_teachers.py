"""
Smoke test — automatic Teacher ID generation.
Tests:
  1. First teacher gets SCHOOL_CODE-1001
  2. Second teacher gets SCHOOL_CODE-1002
  3. Third teacher gets SCHOOL_CODE-1003
  4. teacher_code == login username (used by authenticate_teacher)
  5. No teacher_code in request payload accepted/required
  6. Duplicate mobile rejected
  7. Teacher from another school uses its own serial (independent serials)
  8. Schema: school_id present in created teacher record
  9. Existing tests still pass (update_teacher still works)
 10. teacher_code appears in get_teachers response
"""
import sys, os, json, uuid
sys.path.insert(0, os.path.dirname(__file__))

import app as _app_module
_flask_app = _app_module.app
_client    = _flask_app.test_client()

PASS = "\033[92mPASS\033[0m"
FAIL = "\033[91mFAIL\033[0m"
_results = []

def check(label, ok, detail=""):
    sym = PASS if ok else FAIL
    print(f"  [{sym}] {label}" + (f"  >> {detail}" if detail else ""))
    _results.append(ok)

# ── helpers ───────────────────────────────────────────────────────────────────
_uid = uuid.uuid4().hex[:6].upper()

def _register_school(name_suffix, email_suffix):
    """Register a school and return (school_id, school_code, jwt_token)."""
    reg_payload = {
        "school_name":          f"Smoke Teacher School {name_suffix}",
        "contact_person_name":  "Test Principal",
        "official_email":       f"st_{email_suffix.lower()}@example.com",
        "official_phone":       "9876500001",
        "address":              "1 Test Road",
        "city":                 "TestCity",
        "state":                "TestState",
        "pincode":              "400001",
        "admin_password":       "Test@1234",
        "confirm_admin_password": "Test@1234",
    }
    with _flask_app.app_context():
        resp = _client.post("/api/schools/register",
                            data=json.dumps(reg_payload),
                            content_type="application/json")
        d = resp.get_json()
        if resp.status_code != 201:
            print(f"  [SETUP] School registration failed: {d}")
            return None, None, None
        school_id   = d["school"]["id"]
        school_code = d["school"]["school_code"]
        username    = d["admin"]["username"]  # == school_code

    # Approve the school so the Teacher Admin can log in
    with _flask_app.app_context():
        # Login as super_admin to approve
        login_resp = _client.post("/api/admin/login",
                                  data=json.dumps({"username": "admin_dev", "password": "DevTestAdmin123!"}),
                                  content_type="application/json")
        sa_token = login_resp.get_json().get("token", "")
        _client.post(f"/api/schools/{school_id}/approve",
                     headers={"Authorization": f"Bearer {sa_token}"},
                     content_type="application/json")

    # Login as Teacher Admin
    with _flask_app.app_context():
        login_resp = _client.post("/api/admin/login",
                                  data=json.dumps({"username": username, "password": "Test@1234"}),
                                  content_type="application/json")
        ld = login_resp.get_json()
        token = ld.get("token", "")

    return school_id, school_code, token


def _create_teacher(token, name, mobile):
    with _flask_app.app_context():
        resp = _client.post("/api/teachers",
                            data=json.dumps({
                                "name":        name,
                                "mobile":      mobile,
                                "password":    "Teacher@123",
                                "department":  "Math",
                                "designation": "Teacher",
                            }),
                            headers={"Authorization": f"Bearer {token}"},
                            content_type="application/json")
        return resp.status_code, resp.get_json()


print("\n" + "="*65)
print("SMOKE TEST — Automatic Teacher ID Generation")
print("="*65)

# ── Setup: register two schools ───────────────────────────────────────────────
print("\n[Setup] Registering School A…")
school_a_id, school_a_code, token_a = _register_school(f"A{_uid}", f"sca{_uid}")
if not token_a:
    print("FATAL: School A setup failed — aborting."); sys.exit(1)
print(f"  School A: {school_a_code}  (id={school_a_id[:8]}…)")

print("[Setup] Registering School B…")
school_b_id, school_b_code, token_b = _register_school(f"B{_uid}", f"scb{_uid}")
if not token_b:
    print("FATAL: School B setup failed — aborting."); sys.exit(1)
print(f"  School B: {school_b_code}  (id={school_b_id[:8]}…)\n")

# ── Test 1: First teacher = SCHOOL_CODE-1001 ──────────────────────────────────
print("Test 1: First teacher for School A → serial 1001")
sc1, d1 = _create_teacher(token_a, "Rahul Kumar", f"98700{_uid[:5]}")
check("HTTP 201", sc1 == 201, f"got {sc1}: {d1.get('message','')}")
t1_code = d1.get("teacher", {}).get("teacher_code", "")
check("teacher_code present", bool(t1_code), t1_code)
check("teacher_code starts with school_code", t1_code.startswith(school_a_code), t1_code)
check("serial is 1001", t1_code.endswith("-1001"), t1_code)
check("school_id in response", d1.get("teacher", {}).get("school_id") == school_a_id,
      str(d1.get("teacher", {}).get("school_id", ""))[:12])

# ── Test 2: Second teacher = SCHOOL_CODE-1002 ────────────────────────────────
print("\nTest 2: Second teacher for School A → serial 1002")
sc2, d2 = _create_teacher(token_a, "Priya Sharma", f"98701{_uid[:5]}")
check("HTTP 201", sc2 == 201, f"got {sc2}")
t2_code = d2.get("teacher", {}).get("teacher_code", "")
check("serial is 1002", t2_code.endswith("-1002"), t2_code)

# ── Test 3: Third teacher = SCHOOL_CODE-1003 ─────────────────────────────────
print("\nTest 3: Third teacher for School A → serial 1003")
sc3, d3 = _create_teacher(token_a, "Suresh Nair", f"98702{_uid[:5]}")
check("HTTP 201", sc3 == 201, f"got {sc3}")
t3_code = d3.get("teacher", {}).get("teacher_code", "")
check("serial is 1003", t3_code.endswith("-1003"), t3_code)

# ── Test 4: teacher_code is the login username ────────────────────────────────
print("\nTest 4: teacher_code is login username (authenticate_teacher)")
with _flask_app.app_context():
    from services.auth_service import authenticate_teacher
    auth_sc, auth_d = authenticate_teacher(t1_code, "Teacher@123")
    check("login HTTP 200", auth_sc == 200, str(auth_sc))
    check("token returned",  bool(auth_d.get("token")), "")
    check("teacher_code in JWT claims",
          auth_d.get("user", {}).get("teacher_code") == t1_code, t1_code)

# ── Test 5: no teacher_code in payload required ───────────────────────────────
print("\nTest 5: teacher_code NOT required from client (ignored if supplied)")
with _flask_app.app_context():
    resp5 = _client.post("/api/teachers",
                         data=json.dumps({
                             "teacher_code": "FAKE-9999",  # should be ignored
                             "name":        "Test Ignore Code",
                             "mobile":      f"98703{_uid[:5]}",
                             "password":    "Teacher@123",
                             "department":  "Science",
                             "designation": "Teacher",
                         }),
                         headers={"Authorization": f"Bearer {token_a}"},
                         content_type="application/json")
    d5 = resp5.get_json()
    check("HTTP 201", resp5.status_code == 201, f"got {resp5.status_code}")
    t5_code = d5.get("teacher", {}).get("teacher_code", "")
    check("backend-generated code, not FAKE-9999", t5_code != "FAKE-9999", t5_code)
    check("serial continues (1004)", t5_code.endswith("-1004"), t5_code)

# ── Test 6: duplicate mobile rejected ────────────────────────────────────────
print("\nTest 6: Duplicate mobile rejected")
sc6, d6 = _create_teacher(token_a, "Dup Mobile", f"98700{_uid[:5]}")  # same mobile as t1
check("HTTP 409", sc6 == 409, f"got {sc6}: {d6.get('message','')}")
check("error=conflict", d6.get("error") == "conflict", d6.get("error",""))

# ── Test 7: School B has independent serials starting at 1001 ────────────────
print("\nTest 7: School B gets its own serial starting at 1001")
sc7, d7 = _create_teacher(token_b, "Anita Roy", f"98704{_uid[:5]}")
check("HTTP 201", sc7 == 201, f"got {sc7}")
t7_code = d7.get("teacher", {}).get("teacher_code", "")
check("starts with school B code", t7_code.startswith(school_b_code), t7_code)
check("serial is 1001 for school B", t7_code.endswith("-1001"), t7_code)
check("different from school A codes", t7_code != t1_code, f"{t7_code} vs {t1_code}")

# ── Test 8: get_teachers returns teacher_code ────────────────────────────────
print("\nTest 8: teacher_code appears in Teachers Directory listing")
with _flask_app.app_context():
    resp8 = _client.get("/api/teachers",
                        headers={"Authorization": f"Bearer {token_a}"})
    d8 = resp8.get_json()
    check("HTTP 200", resp8.status_code == 200, str(resp8.status_code))
    codes_in_list = [t.get("teacher_code") for t in d8.get("data", [])]
    check("t1_code in list", t1_code in codes_in_list, str(codes_in_list[:3]))

# ── Test 9: update_teacher still works (no regression) ───────────────────────
print("\nTest 9: update_teacher (edit) still works")
t1_id = d1.get("teacher", {}).get("id", "")
with _flask_app.app_context():
    resp9 = _client.put(f"/api/teachers/{t1_id}",
                        data=json.dumps({"department": "Physics"}),
                        headers={"Authorization": f"Bearer {token_a}"},
                        content_type="application/json")
    d9 = resp9.get_json()
    check("HTTP 200", resp9.status_code == 200, str(resp9.status_code))
    check("department updated", d9.get("teacher", {}).get("department") == "Physics",
          d9.get("teacher", {}).get("department", ""))

# ── Test 10: Teacher Admin cannot create teacher in another school ─────────────
print("\nTest 10: Cross-tenant isolation — Teacher Admin A cannot create in School B")
with _flask_app.app_context():
    resp10 = _client.post("/api/teachers",
                          data=json.dumps({
                              "name":        "Cross Tenant Attempt",
                              "mobile":      f"98705{_uid[:5]}",
                              "password":    "Teacher@123",
                              "department":  "IT",
                              "designation": "Teacher",
                              "school_id":   school_b_id,  # attempting cross-tenant
                          }),
                          headers={"Authorization": f"Bearer {token_a}"},
                          content_type="application/json")
    d10 = resp10.get_json()
    # The teacher must be created in school A (not B), because validate_school_access()
    # overrides any client-supplied school_id with the JWT school_id.
    if resp10.status_code == 201:
        actual_sid = d10.get("teacher", {}).get("school_id", "")
        check("teacher created in school A (not B)", actual_sid == school_a_id,
              f"actual={actual_sid[:12]} vs B={school_b_id[:12]}")
    else:
        # 403 is also acceptable (strict cross-tenant rejection)
        check("rejected or isolated to school A", resp10.status_code in (201, 403),
              str(resp10.status_code))

# ── Cleanup ────────────────────────────────────────────────────────────────────
print("\n[Cleanup] Removing smoke-test schools and teachers…")
with _flask_app.app_context():
    from services.supabase_service import get_supabase_client
    c = get_supabase_client()
    if c:
        for sid in [school_a_id, school_b_id]:
            if sid:
                try:
                    c.table("admin_users").delete().eq("school_id", sid).execute()
                    c.table("school_settings").delete().eq("school_id", sid).execute()
                    c.table("teachers").delete().eq("school_id", sid).execute()
                    c.table("schools").delete().eq("id", sid).execute()
                except Exception as e:
                    print(f"  Cleanup warning: {e}")
        print("  Done.")
    else:
        print("  No client — skipped DB cleanup.")

# ── Summary ───────────────────────────────────────────────────────────────────
total  = len(_results)
passed = sum(_results)
print("\n" + "="*65)
print(f"Result: {passed}/{total} checks passed.")
if passed == total:
    print("ALL TESTS PASSED — safe to rebuild EXE.")
else:
    print("SOME TESTS FAILED — fix before rebuilding.")
print("="*65 + "\n")
sys.exit(0 if passed == total else 1)
