"""Step 6 Academic Management Tests.

Coverage:
- Academic session lifecycle (create, list, get, update, activate, close, concurrent)
- Concurrent session activation conflict
- Historical session preservation after close
- Class management (create, list, get, update, duplicate rejection)
- Section management (create, list, get, update, class-scoped listing)
- Subject management (create, list, get, update, type validation)
- Class-subject mappings (create, list, update, tenant isolation)
- Teacher assignment (class teacher, subject teacher, own-assignment, inactive rejection)
- QR_STAFF / QR_OPERATOR rejection on write endpoints
- SUPER_ADMIN school-data rejection (platform scope vs school scope)
- Cross-school access rejection (tenant isolation)
- Unauthorized teacher/cashier write rejection
- Disabled academic module rejection
- Expired ERP subscription rejection
- Attendance-only subscription rejection for ERP endpoints
- READ_ONLY grace policy on ERP subscription
- Revoked token rejection
- SQL injection resistance
- Mass assignment rejection (disallowed field)
- Audit logging
- Transaction rollback on duplicate class_code
- Concurrent duplicate creation (same class_code)
- Academic configuration snapshot
- Pagination bounds (limit/offset)
"""

from __future__ import annotations

import threading
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app import create_app
from app.legacy.identity_provider import VerifiedLegacyIdentity
from app.utils.exceptions import UnauthorizedError
from tests.conftest import get_test_app_pool_overrides, get_test_db_manager_kwargs


# ---------------------------------------------------------------------------
# Shared mock legacy provider
# ---------------------------------------------------------------------------

class _MockProvider:
    def __init__(self, mapping: dict) -> None:
        self._m = mapping

    def verify_legacy_token(self, t: str) -> VerifiedLegacyIdentity:
        if t not in self._m:
            raise UnauthorizedError("Invalid token.", error_code="INVALID_LEGACY_CREDENTIAL")
        return self._m[t]


def _h(tok: str) -> dict:
    return {"Authorization": f"Bearer {tok}"}


# ---------------------------------------------------------------------------
# Fixture: step6_env
# Creates two schools, one TEACHER, one QR_STAFF, one CASHIER per school A.
# Provisions ERP + ATTENDANCE subscriptions for school A only.
# Issues JWT tokens for each principal.
# ---------------------------------------------------------------------------

@pytest.fixture()
def step6_env(migrated_scratch_db_url):
    from app.auth.password_service import PasswordService
    from app.database.pool import DatabaseManager

    db = DatabaseManager(dsn=migrated_scratch_db_url, **get_test_db_manager_kwargs(migrated_scratch_db_url, local_maxconn=3))

    sch_a = str(uuid.uuid4())
    sch_b = str(uuid.uuid4())
    code_a = f"S6A-{uuid.uuid4().hex[:5].upper()}"
    code_b = f"S6B-{uuid.uuid4().hex[:5].upper()}"

    admin_a   = str(uuid.uuid4())
    teacher_a = str(uuid.uuid4())
    qr_staff_a = str(uuid.uuid4())
    cashier_a_id = str(uuid.uuid4())
    admin_b   = str(uuid.uuid4())
    teacher_b = str(uuid.uuid4())

    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                VALUES
                    (%s, %s, 'Step6 School A', 'ACTIVE', 'APPROVED', TRUE),
                    (%s, %s, 'Step6 School B', 'ACTIVE', 'APPROVED', TRUE);

                INSERT INTO staff_registry
                    (id, school_id, staff_code, source_table, full_name, role, status, is_test)
                VALUES
                    (%s, %s, %s, 'admin_users', 'Admin A', 'TEACHER_ADMIN', 'active', TRUE),
                    (%s, %s, %s, 'teachers',    'Teacher A', 'TEACHER',       'active', TRUE),
                    (%s, %s, %s, 'teachers',    'QR Staff A', 'QR_STAFF',     'active', TRUE),
                    (%s, %s, %s, 'admin_users', 'Admin B',   'TEACHER_ADMIN', 'active', TRUE),
                    (%s, %s, %s, 'teachers',    'Teacher B', 'TEACHER',       'active', TRUE);

                INSERT INTO erp_users
                    (id, school_id, user_code, username, full_name, mobile, password_hash, role, status)
                VALUES
                    (%s, %s, %s, %s, 'Cashier A', '9800000099', %s, 'CASHIER', 'active');
                """,
                (
                    sch_a, code_a,
                    sch_b, code_b,
                    admin_a,   sch_a, code_a,
                    teacher_a, sch_a, f"{code_a}-T-001",
                    qr_staff_a, sch_a, f"{code_a}-QR-001",
                    admin_b,   sch_b, code_b,
                    teacher_b, sch_b, f"{code_b}-T-001",
                    cashier_a_id, sch_a, f"{code_a}-C-001", f"{code_a}-C-001",
                    PasswordService.hash_password("CashierPass#2026"),
                ),
            )
    db.close_all()

    provider = _MockProvider({
        "tok-admin-a":   VerifiedLegacyIdentity(admin_a,    sch_a, "TEACHER_ADMIN", "ADMIN",  "mock"),
        "tok-teacher-a": VerifiedLegacyIdentity(teacher_a,  sch_a, "TEACHER",       "TEACHER","mock"),
        "tok-qr-a":      VerifiedLegacyIdentity(qr_staff_a, sch_a, "QR_STAFF",      "STAFF",  "mock"),
        "tok-admin-b":   VerifiedLegacyIdentity(admin_b,    sch_b, "TEACHER_ADMIN", "ADMIN",  "mock"),
        "tok-teacher-b": VerifiedLegacyIdentity(teacher_b,  sch_b, "TEACHER",       "TEACHER","mock"),
    })

    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": migrated_scratch_db_url,
            "ERP_SECRET_KEY":     "step6-app-secret-key-at-least-64-bytes-long-for-hmac-safety-pad0001",
            "ERP_JWT_SECRET_KEY": "step6-jwt-secret-key-at-least-64-bytes-long-for-hmac-safety-pad0002",
            **get_test_app_pool_overrides(migrated_scratch_db_url, local_maxconn=3),
        },
        load_dotenv_file=False,
        legacy_identity_provider=provider,
    )

    sa_name = f"s6sa_{uuid.uuid4().hex[:6]}"
    app.extensions["super_admin_service"].create_super_admin(
        username=sa_name,
        display_name="Step6 SA",
        password="SuperAdminStrong#2026!",
    )

    client = app.test_client()

    def xch(tok: str) -> str:
        r = client.post("/api/erp/auth/exchange", json={"legacy_token": tok})
        assert r.status_code == 200, f"exchange failed for {tok}: {r.get_json()}"
        return r.get_json()["data"]["access_token"]

    sa_r = client.post(
        "/api/erp/auth/super-admin/login",
        json={"username": sa_name, "password": "SuperAdminStrong#2026!"},
    )
    assert sa_r.status_code == 200

    toks = {
        "super_admin": sa_r.get_json()["data"]["access_token"],
        "admin_a":     xch("tok-admin-a"),
        "teacher_a":   xch("tok-teacher-a"),
        "qr_staff_a":  xch("tok-qr-a"),
        "admin_b":     xch("tok-admin-b"),
        "teacher_b":   xch("tok-teacher-b"),
    }

    # Cashier token via ERP login (needs ERP sub first)
    now = datetime.now(timezone.utc)
    for sid in (sch_a, sch_b):
        client.post(
            f"/api/erp/platform/schools/{sid}/subscriptions",
            headers=_h(toks["super_admin"]),
            json={
                "subscription_scope": "ERP",
                "plan_code": "ERP-PRO",
                "plan_name": "ERP Pro",
                "status": "ACTIVE",
                "starts_at": (now - timedelta(days=1)).isoformat(),
                "ends_at":   (now + timedelta(days=365)).isoformat(),
            },
        )

    c_login = client.post(
        "/api/erp/auth/cashier/login",
        json={"username": f"{code_a}-C-001", "password": "CashierPass#2026"},
    )
    assert c_login.status_code == 200
    toks["cashier_a"] = c_login.get_json()["data"]["access_token"]

    try:
        yield {
            "app": app,
            "client": client,
            "sch_a": sch_a,
            "sch_b": sch_b,
            "code_a": code_a,
            "code_b": code_b,
            "admin_a": admin_a,
            "teacher_a": teacher_a,
            "qr_staff_a": qr_staff_a,
            "admin_b": admin_b,
            "teacher_b": teacher_b,
            "tokens": toks,
        }
    finally:
        app.extensions["db"].close_all()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_BASE = "/api/erp/academics"


def _create_session(client, tok, *, year_code=None, name=None, start_offset=0, end_offset=365, extra=None):
    yc = year_code or f"AY-{uuid.uuid4().hex[:6].upper()}"
    nm = name or f"Session {uuid.uuid4().hex[:4]}"
    now = datetime.now(timezone.utc)
    payload = {
        "year_code": yc,
        "name": nm,
        "start_date": (now + timedelta(days=start_offset)).strftime("%Y-%m-%d"),
        "end_date":   (now + timedelta(days=end_offset)).strftime("%Y-%m-%d"),
    }
    if extra:
        payload.update(extra)
    return client.post(f"{_BASE}/sessions", headers=_h(tok), json=payload)


def _create_class(client, tok, *, class_code=None, name=None, order=0):
    cc = class_code or f"CLS-{uuid.uuid4().hex[:5].upper()}"
    nm = name or f"Class {uuid.uuid4().hex[:4]}"
    return client.post(f"{_BASE}/classes", headers=_h(tok), json={
        "class_code": cc, "name": nm, "numeric_order": order
    })


def _create_section(client, tok, class_id, *, name=None):
    nm = name or uuid.uuid4().hex[:4].upper()
    return client.post(f"{_BASE}/sections", headers=_h(tok), json={
        "class_id": class_id, "name": nm
    })


def _create_subject(client, tok, *, subject_code=None, name=None, subject_type="CORE"):
    sc = subject_code or f"SUB-{uuid.uuid4().hex[:5].upper()}"
    nm = name or f"Subject {uuid.uuid4().hex[:4]}"
    return client.post(f"{_BASE}/subjects", headers=_h(tok), json={
        "subject_code": sc, "name": nm, "subject_type": subject_type
    })


# ===========================================================================
# ACADEMIC SESSIONS
# ===========================================================================

class TestAcademicSessions:

    def test_create_and_list_sessions(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]

        r = _create_session(client, toks["admin_a"])
        assert r.status_code == 201, r.get_json()
        sess = r.get_json()["data"]["session"]
        assert sess["status"] == "UPCOMING"
        assert sess["is_current"] is False
        assert sess["school_id"] == step6_env["sch_a"]

        # Appears in list
        lst = client.get(f"{_BASE}/sessions", headers=_h(toks["admin_a"]))
        assert lst.status_code == 200
        ids = [s["id"] for s in lst.get_json()["data"]["sessions"]]
        assert sess["id"] in ids

    def test_get_specific_session(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        sess = _create_session(client, toks["admin_a"]).get_json()["data"]["session"]

        r = client.get(f"{_BASE}/sessions/{sess['id']}", headers=_h(toks["admin_a"]))
        assert r.status_code == 200
        assert r.get_json()["data"]["session"]["id"] == sess["id"]

    def test_update_session_name_and_dates(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        sess = _create_session(client, toks["admin_a"]).get_json()["data"]["session"]
        now = datetime.now(timezone.utc)

        r = client.patch(f"{_BASE}/sessions/{sess['id']}", headers=_h(toks["admin_a"]), json={
            "name": "Updated Session Name",
            "end_date": (now + timedelta(days=400)).strftime("%Y-%m-%d"),
        })
        assert r.status_code == 200
        updated = r.get_json()["data"]["session"]
        assert updated["name"] == "Updated Session Name"
        assert updated["id"] == sess["id"]

    def test_mass_assignment_rejected_on_session(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        sess = _create_session(client, toks["admin_a"]).get_json()["data"]["session"]

        # Cross-tenant school_id spoofing is blocked first at tenant isolation layer (403)
        r_cross = client.patch(f"{_BASE}/sessions/{sess['id']}", headers=_h(toks["admin_a"]), json={
            "school_id": step6_env["sch_b"],
        })
        assert r_cross.status_code == 403
        assert r_cross.get_json()["error"]["code"] == "CROSS_TENANT_FORBIDDEN"

        # Disallowed/immutable fields (is_current, status, school_id) are rejected (400)
        r_mass = client.patch(f"{_BASE}/sessions/{sess['id']}", headers=_h(toks["admin_a"]), json={
            "is_current": True,
            "status": "ACTIVE",
        })
        assert r_mass.status_code == 400
        assert "disallowed" in r_mass.get_json()["error"]["message"].lower()

    def test_activate_session_and_current_flag(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        sess = _create_session(client, toks["admin_a"]).get_json()["data"]["session"]

        r = client.post(f"{_BASE}/sessions/{sess['id']}/activate", headers=_h(toks["admin_a"]))
        assert r.status_code == 200
        activated = r.get_json()["data"]["session"]
        assert activated["is_current"] is True
        assert activated["status"] == "ACTIVE"

        # /sessions/current returns it
        cur_r = client.get(f"{_BASE}/sessions/current", headers=_h(toks["admin_a"]))
        assert cur_r.status_code == 200
        assert cur_r.get_json()["data"]["session"]["id"] == sess["id"]

    def test_concurrent_session_activation_blocked(self, step6_env):
        """Two sessions cannot both be current; second activate while one is active → 409."""
        client = step6_env["client"]
        toks   = step6_env["tokens"]

        s1 = _create_session(client, toks["admin_a"]).get_json()["data"]["session"]
        s2 = _create_session(client, toks["admin_a"], start_offset=400, end_offset=765).get_json()["data"]["session"]

        client.post(f"{_BASE}/sessions/{s1['id']}/activate", headers=_h(toks["admin_a"]))

        r2 = client.post(f"{_BASE}/sessions/{s2['id']}/activate", headers=_h(toks["admin_a"]))
        assert r2.status_code == 409
        assert r2.get_json()["error"]["code"] == "ACTIVE_SESSION_ALREADY_EXISTS"

    def test_activate_already_current_session_idempotent_conflict(self, step6_env):
        """Activating the already-current session returns 409 SESSION_ALREADY_ACTIVE."""
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        sess = _create_session(client, toks["admin_a"]).get_json()["data"]["session"]
        client.post(f"{_BASE}/sessions/{sess['id']}/activate", headers=_h(toks["admin_a"]))

        r = client.post(f"{_BASE}/sessions/{sess['id']}/activate", headers=_h(toks["admin_a"]))
        assert r.status_code == 409
        assert r.get_json()["error"]["code"] == "SESSION_ALREADY_ACTIVE"

    def test_close_session_preserves_history(self, step6_env):
        """Closing a session sets is_current=False and status=CLOSED; record preserved in list."""
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        sess = _create_session(client, toks["admin_a"]).get_json()["data"]["session"]
        client.post(f"{_BASE}/sessions/{sess['id']}/activate", headers=_h(toks["admin_a"]))

        r = client.post(f"{_BASE}/sessions/{sess['id']}/close", headers=_h(toks["admin_a"]))
        assert r.status_code == 200
        closed = r.get_json()["data"]["session"]
        assert closed["status"] == "CLOSED"
        assert closed["is_current"] is False

        # Historical record still visible in list with status filter
        lst = client.get(f"{_BASE}/sessions?status=CLOSED", headers=_h(toks["admin_a"]))
        assert lst.status_code == 200
        ids = [s["id"] for s in lst.get_json()["data"]["sessions"]]
        assert sess["id"] in ids

    def test_reactivate_closed_session_blocked(self, step6_env):
        """Closed sessions cannot be reactivated."""
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        sess = _create_session(client, toks["admin_a"]).get_json()["data"]["session"]
        client.post(f"{_BASE}/sessions/{sess['id']}/activate", headers=_h(toks["admin_a"]))
        client.post(f"{_BASE}/sessions/{sess['id']}/close", headers=_h(toks["admin_a"]))

        r = client.post(f"{_BASE}/sessions/{sess['id']}/activate", headers=_h(toks["admin_a"]))
        assert r.status_code == 409
        assert r.get_json()["error"]["code"] == "SESSION_CLOSED"

    def test_duplicate_year_code_rejected(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        fixed_code = f"AY-DUP-{uuid.uuid4().hex[:4].upper()}"
        assert _create_session(client, toks["admin_a"], year_code=fixed_code).status_code == 201
        r2 = _create_session(client, toks["admin_a"], year_code=fixed_code)
        assert r2.status_code == 409

    def test_session_cross_school_isolation(self, step6_env):
        """Session created in school A not visible or accessible from school B."""
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        sess = _create_session(client, toks["admin_a"]).get_json()["data"]["session"]

        r = client.get(f"{_BASE}/sessions/{sess['id']}", headers=_h(toks["admin_b"]))
        assert r.status_code == 404


# ===========================================================================
# CLASSES
# ===========================================================================

class TestClasses:

    def test_create_and_list_classes(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]

        r = _create_class(client, toks["admin_a"], order=1)
        assert r.status_code == 201, r.get_json()
        cls = r.get_json()["data"]["class"]
        assert cls["school_id"] == step6_env["sch_a"]
        assert cls["is_active"] is True

        lst = client.get(f"{_BASE}/classes", headers=_h(toks["admin_a"]))
        assert lst.status_code == 200
        ids = [c["id"] for c in lst.get_json()["data"]["classes"]]
        assert cls["id"] in ids

    def test_class_code_normalized_uppercase(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        r = _create_class(client, toks["admin_a"], class_code="cls-lower-test")
        assert r.status_code == 201
        assert r.get_json()["data"]["class"]["class_code"] == "CLS-LOWER-TEST"

    def test_duplicate_class_code_rejected(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        code = f"CLS-DUP-{uuid.uuid4().hex[:4].upper()}"
        assert _create_class(client, toks["admin_a"], class_code=code).status_code == 201
        assert _create_class(client, toks["admin_a"], class_code=code).status_code == 409

    def test_concurrent_duplicate_class_code(self, step6_env):
        """Thread-safe duplicate rejection: at most one of two concurrent creates succeeds."""
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        code = f"CLS-CONC-{uuid.uuid4().hex[:4].upper()}"
        results = []

        def create():
            r = _create_class(client, toks["admin_a"], class_code=code, name=f"Class {uuid.uuid4().hex[:3]}")
            results.append(r.status_code)

        t1 = threading.Thread(target=create)
        t2 = threading.Thread(target=create)
        t1.start(); t2.start()
        t1.join(); t2.join()

        assert results.count(201) == 1
        assert results.count(409) == 1

    def test_update_class(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        cls = _create_class(client, toks["admin_a"]).get_json()["data"]["class"]

        r = client.patch(f"{_BASE}/classes/{cls['id']}", headers=_h(toks["admin_a"]), json={
            "name": "Updated Class Name", "numeric_order": 5
        })
        assert r.status_code == 200
        assert r.get_json()["data"]["class"]["name"] == "Updated Class Name"
        assert r.get_json()["data"]["class"]["numeric_order"] == 5

    def test_mass_assignment_rejected_on_class(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        cls = _create_class(client, toks["admin_a"]).get_json()["data"]["class"]

        # Cross-tenant school_id spoofing is blocked at tenant isolation layer (403)
        r_cross = client.patch(f"{_BASE}/classes/{cls['id']}", headers=_h(toks["admin_a"]), json={
            "school_id": step6_env["sch_b"]
        })
        assert r_cross.status_code == 403
        assert r_cross.get_json()["error"]["code"] == "CROSS_TENANT_FORBIDDEN"

        # Same-school or disallowed field in PATCH body is rejected by allowlist (400)
        r_mass = client.patch(f"{_BASE}/classes/{cls['id']}", headers=_h(toks["admin_a"]), json={
            "school_id": step6_env["sch_a"]
        })
        assert r_mass.status_code == 400
        assert "school_id" in r_mass.get_json()["error"]["message"].lower()

    def test_class_cross_school_isolation(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        cls = _create_class(client, toks["admin_a"]).get_json()["data"]["class"]

        r = client.get(f"{_BASE}/classes/{cls['id']}", headers=_h(toks["admin_b"]))
        assert r.status_code == 404

    def test_teacher_can_read_classes_not_write(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]

        r_read = client.get(f"{_BASE}/classes", headers=_h(toks["teacher_a"]))
        assert r_read.status_code == 200

        r_write = _create_class(client, toks["teacher_a"])
        assert r_write.status_code == 403

    def test_cashier_cannot_write_classes(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        r = _create_class(client, toks["cashier_a"])
        assert r.status_code == 403

    def test_qr_staff_cannot_read_or_write_classes(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        assert client.get(f"{_BASE}/classes", headers=_h(toks["qr_staff_a"])).status_code == 403
        assert _create_class(client, toks["qr_staff_a"]).status_code == 403

    def test_super_admin_cannot_access_school_academics(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        assert client.get(f"{_BASE}/classes", headers=_h(toks["super_admin"])).status_code == 403
        assert _create_class(client, toks["super_admin"]).status_code == 403


# ===========================================================================
# SECTIONS
# ===========================================================================

class TestSections:

    def test_create_and_list_sections(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        cls = _create_class(client, toks["admin_a"]).get_json()["data"]["class"]

        r = _create_section(client, toks["admin_a"], cls["id"], name="A")
        assert r.status_code == 201, r.get_json()
        sec = r.get_json()["data"]["section"]
        assert sec["class_id"] == cls["id"]
        assert sec["school_id"] == step6_env["sch_a"]

        lst = client.get(f"{_BASE}/sections?class_id={cls['id']}", headers=_h(toks["admin_a"]))
        assert lst.status_code == 200
        ids = [s["id"] for s in lst.get_json()["data"]["sections"]]
        assert sec["id"] in ids

    def test_list_sections_via_class_route(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        sess = _create_session(client, toks["admin_a"]).get_json()["data"]["session"]
        assert client.post(f"{_BASE}/sessions/{sess['id']}/activate", headers=_h(toks["admin_a"])).status_code == 200
        cls = _create_class(client, toks["admin_a"]).get_json()["data"]["class"]
        sec = _create_section(client, toks["admin_a"], cls["id"]).get_json()["data"]["section"]

        r = client.get(f"{_BASE}/classes/{cls['id']}/sections", headers=_h(toks["admin_a"]))
        assert r.status_code == 200
        ids = [s["id"] for s in r.get_json()["data"]["sections"]]
        assert sec["id"] in ids

    def test_duplicate_section_name_in_class_rejected(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        cls = _create_class(client, toks["admin_a"]).get_json()["data"]["class"]
        assert _create_section(client, toks["admin_a"], cls["id"], name="B").status_code == 201
        assert _create_section(client, toks["admin_a"], cls["id"], name="B").status_code == 409

    def test_update_section(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        sess = _create_session(client, toks["admin_a"]).get_json()["data"]["session"]
        assert client.post(f"{_BASE}/sessions/{sess['id']}/activate", headers=_h(toks["admin_a"])).status_code == 200
        cls = _create_class(client, toks["admin_a"]).get_json()["data"]["class"]
        sec = _create_section(client, toks["admin_a"], cls["id"]).get_json()["data"]["section"]

        r = client.patch(f"{_BASE}/sections/{sec['id']}", headers=_h(toks["admin_a"]), json={"capacity": 40})
        assert r.status_code == 200
        assert r.get_json()["data"]["section"]["capacity"] == 40

    def test_section_cross_school_isolation(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        sess = _create_session(client, toks["admin_a"]).get_json()["data"]["session"]
        assert client.post(f"{_BASE}/sessions/{sess['id']}/activate", headers=_h(toks["admin_a"])).status_code == 200
        cls = _create_class(client, toks["admin_a"]).get_json()["data"]["class"]
        sec = _create_section(client, toks["admin_a"], cls["id"]).get_json()["data"]["section"]

        r = client.get(f"{_BASE}/sections/{sec['id']}", headers=_h(toks["admin_b"]))
        assert r.status_code == 404

    def test_section_in_wrong_class_rejected(self, step6_env):
        """Creating a section with class_id from school B while authenticated as school A rejected."""
        client = step6_env["client"]
        toks   = step6_env["tokens"]

        # Create class in school B
        cls_b = _create_class(client, toks["admin_b"]).get_json()["data"]["class"]
        r = _create_section(client, toks["admin_a"], cls_b["id"])
        # class_id belongs to sch_b → not found in sch_a → 404
        assert r.status_code == 404


# ===========================================================================
# SUBJECTS
# ===========================================================================

class TestSubjects:

    def test_create_and_list_subjects(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]

        r = _create_subject(client, toks["admin_a"])
        assert r.status_code == 201, r.get_json()
        sub = r.get_json()["data"]["subject"]
        assert sub["school_id"] == step6_env["sch_a"]
        assert sub["subject_type"] == "CORE"

        lst = client.get(f"{_BASE}/subjects", headers=_h(toks["admin_a"]))
        assert lst.status_code == 200
        ids = [s["id"] for s in lst.get_json()["data"]["subjects"]]
        assert sub["id"] in ids

    def test_subject_type_filter(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        _create_subject(client, toks["admin_a"], subject_type="CORE")
        _create_subject(client, toks["admin_a"], subject_type="ELECTIVE")

        r = client.get(f"{_BASE}/subjects?subject_type=ELECTIVE", headers=_h(toks["admin_a"]))
        assert r.status_code == 200
        types = {s["subject_type"] for s in r.get_json()["data"]["subjects"]}
        assert types == {"ELECTIVE"}

    def test_invalid_subject_type_rejected(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        r = _create_subject(client, toks["admin_a"], subject_type="INVALID")
        assert r.status_code == 400

    def test_duplicate_subject_code_rejected(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        code = f"SUB-DUP-{uuid.uuid4().hex[:4].upper()}"
        assert _create_subject(client, toks["admin_a"], subject_code=code).status_code == 201
        assert _create_subject(client, toks["admin_a"], subject_code=code).status_code == 409

    def test_update_subject(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        sub = _create_subject(client, toks["admin_a"]).get_json()["data"]["subject"]

        r = client.patch(f"{_BASE}/subjects/{sub['id']}", headers=_h(toks["admin_a"]), json={
            "name": "Updated Subject Name"
        })
        assert r.status_code == 200
        assert r.get_json()["data"]["subject"]["name"] == "Updated Subject Name"

    def test_teacher_can_read_subjects_not_write(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        assert client.get(f"{_BASE}/subjects", headers=_h(toks["teacher_a"])).status_code == 200
        assert _create_subject(client, toks["teacher_a"]).status_code == 403


# ===========================================================================
# CLASS-SUBJECT MAPPINGS
# ===========================================================================

class TestClassSubjectMappings:

    @pytest.fixture()
    def mapping_scaffold(self, step6_env):
        """Provides a session, class, section, and subject ready for mapping tests."""
        client = step6_env["client"]
        toks   = step6_env["tokens"]

        sess = _create_session(client, toks["admin_a"]).get_json()["data"]["session"]
        client.post(f"{_BASE}/sessions/{sess['id']}/activate", headers=_h(toks["admin_a"]))

        cls  = _create_class(client, toks["admin_a"], order=1).get_json()["data"]["class"]
        sec  = _create_section(client, toks["admin_a"], cls["id"]).get_json()["data"]["section"]
        subj = _create_subject(client, toks["admin_a"]).get_json()["data"]["subject"]
        return {**step6_env, "sess": sess, "cls": cls, "sec": sec, "subj": subj}

    def test_create_and_list_class_subject_mapping(self, mapping_scaffold):
        s = mapping_scaffold
        client = s["client"]
        toks   = s["tokens"]

        r = client.post(f"{_BASE}/class-subjects", headers=_h(toks["admin_a"]), json={
            "academic_year_id": s["sess"]["id"],
            "class_id": s["cls"]["id"],
            "subject_id": s["subj"]["id"],
            "is_mandatory": True,
        })
        assert r.status_code == 201, r.get_json()
        m = r.get_json()["data"]["mapping"]
        assert m["class_id"] == s["cls"]["id"]
        assert m["subject_id"] == s["subj"]["id"]

        lst = client.get(
            f"{_BASE}/class-subjects?academic_year_id={s['sess']['id']}",
            headers=_h(toks["admin_a"]),
        )
        assert lst.status_code == 200
        ids = [x["id"] for x in lst.get_json()["data"]["mappings"]]
        assert m["id"] in ids

    def test_mapping_duplicate_rejected(self, mapping_scaffold):
        s = mapping_scaffold
        client = s["client"]
        toks   = s["tokens"]
        payload = {
            "academic_year_id": s["sess"]["id"],
            "class_id": s["cls"]["id"],
            "subject_id": s["subj"]["id"],
        }
        assert client.post(f"{_BASE}/class-subjects", headers=_h(toks["admin_a"]), json=payload).status_code == 201
        assert client.post(f"{_BASE}/class-subjects", headers=_h(toks["admin_a"]), json=payload).status_code == 409

    def test_mapping_with_teacher_assignment(self, mapping_scaffold):
        s = mapping_scaffold
        client = s["client"]
        toks   = s["tokens"]

        r = client.post(f"{_BASE}/class-subjects", headers=_h(toks["admin_a"]), json={
            "academic_year_id": s["sess"]["id"],
            "class_id": s["cls"]["id"],
            "subject_id": s["subj"]["id"],
            "teacher_id": s["teacher_a"],
        })
        assert r.status_code == 201
        m = r.get_json()["data"]["mapping"]
        assert m.get("teacher_id") == s["teacher_a"]

    def test_mapping_cross_school_isolation(self, mapping_scaffold):
        s = mapping_scaffold
        client = s["client"]
        toks   = s["tokens"]
        m = client.post(f"{_BASE}/class-subjects", headers=_h(toks["admin_a"]), json={
            "academic_year_id": s["sess"]["id"],
            "class_id": s["cls"]["id"],
            "subject_id": s["subj"]["id"],
        }).get_json()["data"]["mapping"]

        r = client.patch(f"{_BASE}/class-subjects/{m['id']}", headers=_h(toks["admin_b"]), json={
            "is_mandatory": False
        })
        assert r.status_code == 404

    def test_mapping_in_closed_session_read_only(self, mapping_scaffold):
        s = mapping_scaffold
        client = s["client"]
        toks   = s["tokens"]
        m = client.post(f"{_BASE}/class-subjects", headers=_h(toks["admin_a"]), json={
            "academic_year_id": s["sess"]["id"],
            "class_id": s["cls"]["id"],
            "subject_id": s["subj"]["id"],
        }).get_json()["data"]["mapping"]

        client.post(f"{_BASE}/sessions/{s['sess']['id']}/close", headers=_h(toks["admin_a"]))

        r = client.patch(f"{_BASE}/class-subjects/{m['id']}", headers=_h(toks["admin_a"]), json={
            "is_mandatory": False
        })
        assert r.status_code == 409
        assert r.get_json()["error"]["code"] == "SESSION_CLOSED"


# ===========================================================================
# TEACHER ASSIGNMENTS
# ===========================================================================

class TestTeacherAssignments:

    @pytest.fixture()
    def ta_scaffold(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        sess = _create_session(client, toks["admin_a"]).get_json()["data"]["session"]
        client.post(f"{_BASE}/sessions/{sess['id']}/activate", headers=_h(toks["admin_a"]))
        cls  = _create_class(client, toks["admin_a"]).get_json()["data"]["class"]
        sec  = _create_section(client, toks["admin_a"], cls["id"]).get_json()["data"]["section"]
        subj = _create_subject(client, toks["admin_a"]).get_json()["data"]["subject"]
        # Map subject to class so subject teacher assignment has a mapping to target
        client.post(f"{_BASE}/class-subjects", headers=_h(toks["admin_a"]), json={
            "academic_year_id": sess["id"],
            "class_id": cls["id"],
            "subject_id": subj["id"],
        })
        return {**step6_env, "sess": sess, "cls": cls, "sec": sec, "subj": subj}

    def test_assign_class_teacher_to_section(self, ta_scaffold):
        s = ta_scaffold
        client = s["client"]
        toks   = s["tokens"]

        r = client.post(f"{_BASE}/teacher-assignments", headers=_h(toks["admin_a"]), json={
            "assignment_type": "CLASS_TEACHER",
            "teacher_id": s["teacher_a"],
            "section_id": s["sec"]["id"],
        })
        assert r.status_code == 201, r.get_json()
        a = r.get_json()["data"]["assignment"]
        assert a["teacher_id"] == s["teacher_a"]

    def test_assign_subject_teacher_to_mapping(self, ta_scaffold):
        s = ta_scaffold
        client = s["client"]
        toks   = s["tokens"]

        r = client.post(f"{_BASE}/teacher-assignments", headers=_h(toks["admin_a"]), json={
            "assignment_type": "SUBJECT_TEACHER",
            "teacher_id": s["teacher_a"],
            "academic_year_id": s["sess"]["id"],
            "class_id": s["cls"]["id"],
            "subject_id": s["subj"]["id"],
        })
        assert r.status_code == 201, r.get_json()

    def test_teacher_own_assignment_access(self, ta_scaffold):
        s = ta_scaffold
        client = s["client"]
        toks   = s["tokens"]

        # Assign teacher_a as class teacher
        client.post(f"{_BASE}/teacher-assignments", headers=_h(toks["admin_a"]), json={
            "assignment_type": "CLASS_TEACHER",
            "teacher_id": s["teacher_a"],
            "section_id": s["sec"]["id"],
        })

        # teacher_a can see own assignments via /me endpoint
        r = client.get(f"{_BASE}/teacher-assignments/me", headers=_h(toks["teacher_a"]))
        assert r.status_code == 200
        data = r.get_json()["data"]
        assert "class_teacher_assignments" in data or "section_teacher_assignments" in data

    def test_teacher_cannot_read_all_assignments(self, ta_scaffold):
        """TEACHER has read_own but NOT read (all); listing all is 403."""
        s = ta_scaffold
        client = s["client"]
        toks   = s["tokens"]
        r = client.get(f"{_BASE}/teacher-assignments", headers=_h(toks["teacher_a"]))
        assert r.status_code == 403

    def test_inactive_teacher_assignment_rejected(self, ta_scaffold):
        """Assigning an inactive teacher to a section is rejected 400."""
        s = ta_scaffold
        client = s["client"]
        toks   = s["tokens"]

        # Deactivate teacher_a in staff_registry
        with s["app"].extensions["db"].transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE staff_registry SET status = 'inactive' WHERE id = %s",
                    (s["teacher_a"],),
                )

        r = client.post(f"{_BASE}/teacher-assignments", headers=_h(toks["admin_a"]), json={
            "assignment_type": "CLASS_TEACHER",
            "teacher_id": s["teacher_a"],
            "section_id": s["sec"]["id"],
        })
        assert r.status_code == 400
        assert r.get_json()["error"]["code"] == "TEACHER_INACTIVE"

        # Restore
        with s["app"].extensions["db"].transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE staff_registry SET status = 'active' WHERE id = %s",
                    (s["teacher_a"],),
                )

    def test_qr_staff_ineligible_as_academic_teacher(self, ta_scaffold):
        """QR_STAFF role cannot be assigned as a class teacher."""
        s = ta_scaffold
        client = s["client"]
        toks   = s["tokens"]

        r = client.post(f"{_BASE}/teacher-assignments", headers=_h(toks["admin_a"]), json={
            "assignment_type": "CLASS_TEACHER",
            "teacher_id": s["qr_staff_a"],
            "section_id": s["sec"]["id"],
        })
        assert r.status_code == 400
        assert r.get_json()["error"]["code"] == "INELIGIBLE_TEACHER_ROLE"

    def test_teacher_assignment_cross_school_rejected(self, ta_scaffold):
        """Teacher from school B cannot be assigned in school A."""
        s = ta_scaffold
        client = s["client"]
        toks   = s["tokens"]

        r = client.post(f"{_BASE}/teacher-assignments", headers=_h(toks["admin_a"]), json={
            "assignment_type": "CLASS_TEACHER",
            "teacher_id": s["teacher_b"],   # belongs to sch_b
            "section_id": s["sec"]["id"],
        })
        assert r.status_code == 404  # teacher_b not found in sch_a staff_registry

    def test_cashier_cannot_manage_assignments(self, ta_scaffold):
        s = ta_scaffold
        client = s["client"]
        toks   = s["tokens"]
        r = client.post(f"{_BASE}/teacher-assignments", headers=_h(toks["cashier_a"]), json={
            "assignment_type": "CLASS_TEACHER",
            "teacher_id": s["teacher_a"],
            "section_id": s["sec"]["id"],
        })
        assert r.status_code == 403


# ===========================================================================
# SUBSCRIPTION & MODULE ENFORCEMENT
# ===========================================================================

class TestSubscriptionAndModuleEnforcement:

    def test_expired_erp_subscription_blocks_academics(self, step6_env):
        """Expiring the ERP subscription blocks academics endpoints entirely."""
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        sch_a  = step6_env["sch_a"]

        # Expire the existing ERP sub for school A
        subs_r = client.get(
            f"/api/erp/platform/schools/{sch_a}/subscriptions",
            headers=_h(toks["super_admin"]),
        )
        assert subs_r.status_code == 200
        erp_subs = [s for s in subs_r.get_json()["data"]["subscriptions"]
                    if s["subscription_scope"] == "ERP" and s["status"] == "ACTIVE"]
        assert erp_subs, "ERP subscription not found for school A"

        client.patch(
            f"/api/erp/platform/schools/{sch_a}/subscriptions/{erp_subs[0]['id']}",
            headers=_h(toks["super_admin"]),
            json={"status": "EXPIRED"},
        )

        r = client.get(f"{_BASE}/classes", headers=_h(toks["admin_a"]))
        assert r.status_code == 403
        assert "ERP" in r.get_json()["error"]["message"]

    def test_attendance_only_subscription_blocks_academics(self, step6_env):
        """School with only ATTENDANCE subscription (no ERP) cannot access academics."""
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        sch_b  = step6_env["sch_b"]

        # School B already has ERP sub from fixture — cancel it
        subs_r = client.get(
            f"/api/erp/platform/schools/{sch_b}/subscriptions",
            headers=_h(toks["super_admin"]),
        )
        erp_subs_b = [s for s in subs_r.get_json()["data"]["subscriptions"]
                      if s["subscription_scope"] == "ERP" and s["status"] == "ACTIVE"]
        for sub in erp_subs_b:
            client.patch(
                f"/api/erp/platform/schools/{sch_b}/subscriptions/{sub['id']}",
                headers=_h(toks["super_admin"]),
                json={"status": "CANCELLED"},
            )

        # Give school B only ATTENDANCE
        now = datetime.now(timezone.utc)
        client.post(
            f"/api/erp/platform/schools/{sch_b}/subscriptions",
            headers=_h(toks["super_admin"]),
            json={
                "subscription_scope": "ATTENDANCE",
                "plan_code": "ATT-ONLY",
                "plan_name": "Attendance Only",
                "status": "ACTIVE",
                "starts_at": (now - timedelta(days=1)).isoformat(),
                "ends_at":   (now + timedelta(days=365)).isoformat(),
            },
        )

        r = client.get(f"{_BASE}/classes", headers=_h(toks["admin_b"]))
        assert r.status_code == 403
        assert "ERP" in r.get_json()["error"]["message"]

    def test_erp_read_only_grace_allows_get_blocks_post(self, step6_env):
        """ERP subscription in READ_ONLY grace: GET 200, POST 403."""
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        sch_a  = step6_env["sch_a"]
        now    = datetime.now(timezone.utc)

        # Expire existing ERP sub
        subs_r = client.get(
            f"/api/erp/platform/schools/{sch_a}/subscriptions",
            headers=_h(toks["super_admin"]),
        )
        erp_subs = [s for s in subs_r.get_json()["data"]["subscriptions"]
                    if s["subscription_scope"] == "ERP" and s["status"] == "ACTIVE"]
        for sub in erp_subs:
            client.patch(
                f"/api/erp/platform/schools/{sch_a}/subscriptions/{sub['id']}",
                headers=_h(toks["super_admin"]),
                json={"status": "EXPIRED"},
            )

        # Create GRACE READ_ONLY ERP sub
        r_grace = client.post(
            f"/api/erp/platform/schools/{sch_a}/subscriptions",
            headers=_h(toks["super_admin"]),
            json={
                "subscription_scope": "ERP",
                "plan_code": "ERP-GRACE",
                "plan_name": "ERP Grace",
                "status": "GRACE",
                "starts_at": (now - timedelta(days=30)).isoformat(),
                "ends_at":   (now - timedelta(days=1)).isoformat(),
                "grace_ends_at": (now + timedelta(days=5)).isoformat(),
                "grace_policy": "READ_ONLY",
            },
        )
        assert r_grace.status_code == 201

        assert client.get(f"{_BASE}/classes", headers=_h(toks["admin_a"])).status_code == 200
        assert _create_class(client, toks["admin_a"]).status_code == 403


# ===========================================================================
# SECURITY: revoked token, SQL injection, audit
# ===========================================================================

class TestAcademicsSecurity:

    def test_revoked_token_rejected(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]

        # Logout admin_a — token becomes revoked
        r_lo = client.post("/api/erp/auth/logout", headers=_h(toks["admin_a"]))
        assert r_lo.status_code == 200

        r = client.get(f"{_BASE}/classes", headers=_h(toks["admin_a"]))
        assert r.status_code == 401
        assert r.get_json()["error"]["code"] == "TOKEN_REVOKED"

    def test_sql_injection_in_class_code_stored_safely(self, step6_env):
        """Malicious class_code stored as literal string, not executed."""
        client = step6_env["client"]
        toks   = step6_env["tokens"]

        malicious = "'; DROP TABLE classes; --"
        r = client.post(f"{_BASE}/classes", headers=_h(toks["admin_a"]), json={
            "class_code": malicious.upper(),
            "name": "Injection Test",
        })
        # Stored (or rejected by length/format), never executed
        # If stored: 201; if rejected by length/format: 400 — either is safe
        assert r.status_code in (201, 400, 409)
        # classes table must still exist
        lst = client.get(f"{_BASE}/classes", headers=_h(toks["admin_a"]))
        assert lst.status_code == 200

    def test_no_auth_header_rejected_401(self, step6_env):
        client = step6_env["client"]
        r = client.get(f"{_BASE}/classes")
        assert r.status_code == 401

    def test_audit_log_created_for_class_creation(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]

        _create_class(client, toks["admin_a"])

        audit = client.get("/api/erp/school/audit-logs", headers=_h(toks["admin_a"]))
        assert audit.status_code == 200
        actions = {log["action"] for log in audit.get_json()["data"]["logs"]}
        assert "ACADEMIC_CLASS_CREATED" in actions

    def test_audit_log_created_for_session_activation(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]

        sess = _create_session(client, toks["admin_a"]).get_json()["data"]["session"]
        client.post(f"{_BASE}/sessions/{sess['id']}/activate", headers=_h(toks["admin_a"]))

        audit = client.get("/api/erp/school/audit-logs", headers=_h(toks["admin_a"]))
        actions = {log["action"] for log in audit.get_json()["data"]["logs"]}
        assert "ACADEMIC_SESSION_ACTIVATED" in actions

    def test_mass_assignment_rejection_for_session_id_in_class(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        cls = _create_class(client, toks["admin_a"]).get_json()["data"]["class"]

        r = client.patch(f"{_BASE}/classes/{cls['id']}", headers=_h(toks["admin_a"]), json={
            "id": str(uuid.uuid4()),
        })
        assert r.status_code == 400


# ===========================================================================
# ACADEMIC CONFIGURATION SNAPSHOT
# ===========================================================================

class TestAcademicConfiguration:

    def test_configuration_returns_all_entities(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]

        # Setup: session + class + section + subject
        sess = _create_session(client, toks["admin_a"]).get_json()["data"]["session"]
        client.post(f"{_BASE}/sessions/{sess['id']}/activate", headers=_h(toks["admin_a"]))
        cls  = _create_class(client, toks["admin_a"]).get_json()["data"]["class"]
        _create_section(client, toks["admin_a"], cls["id"])
        _create_subject(client, toks["admin_a"])

        r = client.get(f"{_BASE}/configuration", headers=_h(toks["admin_a"]))
        assert r.status_code == 200
        data = r.get_json()["data"]
        assert "sessions" in data
        assert "classes" in data
        assert "sections" in data
        assert "subjects" in data
        assert "class_subjects" in data
        assert data["current_session"]["id"] == sess["id"]

    def test_teacher_configuration_excludes_all_assignments(self, step6_env):
        """TEACHER role only gets read_own; teacher_assignments key absent; my_assignments present."""
        client = step6_env["client"]
        toks   = step6_env["tokens"]

        r = client.get(f"{_BASE}/configuration", headers=_h(toks["teacher_a"]))
        assert r.status_code == 200
        data = r.get_json()["data"]
        assert "teacher_assignments" not in data
        # my_assignments may be present but empty when no assignments exist
        assert "sessions" in data

    def test_cashier_configuration_read(self, step6_env):
        """CASHIER has academics:configuration:read — GET succeeds."""
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        r = client.get(f"{_BASE}/configuration", headers=_h(toks["cashier_a"]))
        assert r.status_code == 200

    def test_qr_staff_configuration_blocked(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        r = client.get(f"{_BASE}/configuration", headers=_h(toks["qr_staff_a"]))
        assert r.status_code == 403


# ===========================================================================
# PAGINATION
# ===========================================================================

class TestPagination:

    def test_bounded_limit_maximum_200(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        r = client.get(f"{_BASE}/classes?limit=99999", headers=_h(toks["admin_a"]))
        assert r.status_code == 400 or r.get_json()["data"]["limit"] <= 200

    def test_negative_offset_rejected(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]
        r = client.get(f"{_BASE}/classes?offset=-1", headers=_h(toks["admin_a"]))
        assert r.status_code == 400

    def test_offset_paging_returns_correct_subset(self, step6_env):
        client = step6_env["client"]
        toks   = step6_env["tokens"]

        for i in range(5):
            _create_class(client, toks["admin_a"], order=i)

        page1 = client.get(f"{_BASE}/classes?limit=3&offset=0", headers=_h(toks["admin_a"]))
        page2 = client.get(f"{_BASE}/classes?limit=3&offset=3", headers=_h(toks["admin_a"]))
        assert page1.status_code == 200 and page2.status_code == 200

        ids1 = {c["id"] for c in page1.get_json()["data"]["classes"]}
        ids2 = {c["id"] for c in page2.get_json()["data"]["classes"]}
        # Pages are disjoint
        assert ids1.isdisjoint(ids2)


# ===========================================================================
# ADDITIONAL MANDATORY STEP 6 EDGE CASES & REGRESSION SAFEGUARDS
# ===========================================================================

class TestAdditionalStep6Coverage:

    def test_concurrent_multithread_session_activation(self, step6_env):
        """5 concurrent threads trying to activate sessions -> strictly one succeeds (200), rest 409."""
        from concurrent.futures import ThreadPoolExecutor

        client = step6_env["client"]
        app = step6_env["app"]
        toks = step6_env["tokens"]

        s1 = _create_session(client, toks["admin_a"]).get_json()["data"]["session"]
        s2 = _create_session(client, toks["admin_a"], start_offset=400, end_offset=765).get_json()["data"]["session"]
        targets = [s1["id"], s2["id"], s1["id"], s2["id"], s1["id"]]

        def _hit(sid: str) -> int:
            c = app.test_client()
            resp = c.post(f"{_BASE}/sessions/{sid}/activate", headers=_h(toks["admin_a"]))
            return resp.status_code

        with ThreadPoolExecutor(max_workers=5) as ex:
            statuses = list(ex.map(_hit, targets))

        assert statuses.count(200) == 1
        assert statuses.count(409) == 4

    def test_session_invalid_dates_historical_filter_and_closed_patch_blocked(self, step6_env):
        client = step6_env["client"]
        toks = step6_env["tokens"]
        code = f"BAD-{uuid.uuid4().hex[:6].upper()}"

        r_bad = client.post(f"{_BASE}/sessions", headers=_h(toks["admin_a"]), json={
            "year_code": code,
            "name": "Invalid Date Range",
            "start_date": "2026-06-01",
            "end_date": "2026-05-01",
        })
        assert r_bad.status_code == 400

        sess = _create_session(client, toks["admin_a"]).get_json()["data"]["session"]
        assert client.post(f"{_BASE}/sessions/{sess['id']}/activate", headers=_h(toks["admin_a"])).status_code == 200
        assert client.post(f"{_BASE}/sessions/{sess['id']}/close", headers=_h(toks["admin_a"])).status_code == 200

        r_hist = client.get(f"{_BASE}/sessions?status=HISTORICAL", headers=_h(toks["admin_a"]))
        assert r_hist.status_code == 200
        assert sess["id"] in [x["id"] for x in r_hist.get_json()["data"]["sessions"]]

        r_patch = client.patch(f"{_BASE}/sessions/{sess['id']}", headers=_h(toks["admin_a"]), json={
            "name": "Should Fail"
        })
        assert r_patch.status_code == 409
        assert r_patch.get_json()["error"]["code"] == "SESSION_CLOSED"

    def test_section_capacity_validation_and_inactive_class_rejected(self, step6_env):
        client = step6_env["client"]
        toks = step6_env["tokens"]

        c1 = _create_class(client, toks["admin_a"], order=1).get_json()["data"]["class"]
        c2 = _create_class(client, toks["admin_a"], order=2).get_json()["data"]["class"]

        for bad_cap in (0, -5):
            r_cap = client.post(f"{_BASE}/sections", headers=_h(toks["admin_a"]), json={
                "class_id": c1["id"],
                "name": "BadCap",
                "capacity": bad_cap,
            })
            assert r_cap.status_code == 400

        # Same section name 'A' is valid in two distinct classes in the same school
        assert client.post(f"{_BASE}/sections", headers=_h(toks["admin_a"]), json={
            "class_id": c1["id"], "name": "A", "capacity": 40
        }).status_code == 201
        assert client.post(f"{_BASE}/sections", headers=_h(toks["admin_a"]), json={
            "class_id": c2["id"], "name": "A", "capacity": 40
        }).status_code == 201

        # Deactivating c2 blocks creating new sections under c2
        assert client.patch(f"{_BASE}/classes/{c2['id']}", headers=_h(toks["admin_a"]), json={
            "is_active": False
        }).status_code == 200
        r_inact = client.post(f"{_BASE}/sections", headers=_h(toks["admin_a"]), json={
            "class_id": c2["id"], "name": "B"
        })
        assert r_inact.status_code == 400

    def test_mapping_exam_reference_blocks_compulsory_change(self, step6_env):
        """Downstream exam_schedules reference blocks flipping mandatory subject to optional (409)."""
        client = step6_env["client"]
        toks = step6_env["tokens"]
        sch_a = step6_env["sch_a"]

        sess = _create_session(client, toks["admin_a"]).get_json()["data"]["session"]
        cls = _create_class(client, toks["admin_a"]).get_json()["data"]["class"]
        subj = _create_subject(client, toks["admin_a"]).get_json()["data"]["subject"]

        m_r = client.post(f"{_BASE}/class-subjects", headers=_h(toks["admin_a"]), json={
            "academic_year_id": sess["id"],
            "class_id": cls["id"],
            "subject_id": subj["id"],
            "is_mandatory": True,
        })
        assert m_r.status_code == 201
        mapping_id = m_r.get_json()["data"]["mapping"]["id"]

        exam_id = str(uuid.uuid4())
        with step6_env["app"].extensions["db"].transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO exams (id, school_id, exam_code, academic_year_id, name, start_date, end_date)
                    VALUES (%s, %s, %s, %s, 'Midterm Test', '2026-09-01', '2026-09-10');
                    INSERT INTO exam_schedules (school_id, exam_id, class_id, subject_id, exam_date, max_marks, pass_marks)
                    VALUES (%s, %s, %s, %s, '2026-09-02', 100, 35);
                    """,
                    (
                        exam_id, sch_a, f"EX-{uuid.uuid4().hex[:6]}", sess["id"],
                        sch_a, exam_id, cls["id"], subj["id"],
                    ),
                )

        r_block = client.patch(f"{_BASE}/class-subjects/{mapping_id}", headers=_h(toks["admin_a"]), json={
            "is_mandatory": False,
        })
        assert r_block.status_code == 409
        assert r_block.get_json()["error"]["code"] == "REFERENCED_BY_EXAMS"

    def test_teacher_assignment_update_end_ngas_and_non_teaching_rejection(self, step6_env):
        client = step6_env["client"]
        toks = step6_env["tokens"]
        sch_a = step6_env["sch_a"]
        db = step6_env["app"].extensions["db"]

        ngas_teacher_id = str(uuid.uuid4())
        non_teach_id = str(uuid.uuid4())
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO staff_registry
                        (id, school_id, staff_code, source_table, full_name, role, status, is_test)
                    VALUES
                        (%s, %s, 'NGAS-1001-1001', 'teachers', 'Legacy NGAS Teacher', 'TEACHER', 'active', TRUE),
                        (%s, %s, 'EMP-NT-01',      'teachers', 'Non Teaching Staff',  'TEACHER', 'active', TRUE);
                    INSERT INTO staff_profiles
                        (school_id, staff_id, staff_code, employee_type, is_active)
                    VALUES
                        (%s, %s, 'EMP-NT-01', 'NON_TEACHING', TRUE);
                    """,
                    (ngas_teacher_id, sch_a, non_teach_id, sch_a, sch_a, non_teach_id),
                )

        sess = _create_session(client, toks["admin_a"]).get_json()["data"]["session"]
        assert client.post(f"{_BASE}/sessions/{sess['id']}/activate", headers=_h(toks["admin_a"])).status_code == 200
        cls = _create_class(client, toks["admin_a"]).get_json()["data"]["class"]
        sec = _create_section(client, toks["admin_a"], cls["id"]).get_json()["data"]["section"]

        # NON_TEACHING profile rejected even if role is TEACHER
        r_nt = client.post(f"{_BASE}/teacher-assignments", headers=_h(toks["admin_a"]), json={
            "assignment_type": "CLASS_TEACHER",
            "section_id": sec["id"],
            "teacher_id": non_teach_id,
        })
        assert r_nt.status_code == 400
        assert r_nt.get_json()["error"]["code"] == "INELIGIBLE_TEACHER_ROLE"

        # Assign NGAS-1001-1001 teacher without mangling staff_code
        r_assign = client.post(f"{_BASE}/teacher-assignments", headers=_h(toks["admin_a"]), json={
            "assignment_type": "CLASS_TEACHER",
            "section_id": sec["id"],
            "teacher_id": ngas_teacher_id,
        })
        assert r_assign.status_code == 201
        assigned = r_assign.get_json()["data"]["assignment"]
        assert assigned["teacher_code"] == "NGAS-1001-1001"

        # Historical assignment persists when teacher later marked inactive, while new assignment fails
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE staff_registry SET status = 'inactive' WHERE id = %s;", (ngas_teacher_id,))

        r_hist = client.get(f"{_BASE}/teacher-assignments?section_id={sec['id']}", headers=_h(toks["admin_a"]))
        assert r_hist.status_code == 200
        assert r_hist.get_json()["data"]["class_teacher_assignments"][0]["teacher_code"] == "NGAS-1001-1001"

        sec2 = _create_section(client, toks["admin_a"], cls["id"], name="B").get_json()["data"]["section"]
        r_new_inact = client.post(f"{_BASE}/teacher-assignments", headers=_h(toks["admin_a"]), json={
            "assignment_type": "CLASS_TEACHER",
            "section_id": sec2["id"],
            "teacher_id": ngas_teacher_id,
        })
        assert r_new_inact.status_code == 400
        assert r_new_inact.get_json()["error"]["code"] == "TEACHER_INACTIVE"

        # Reassign sec to active teacher_a then end assignment (teacher_id = None)
        r_upd = client.patch(f"{_BASE}/teacher-assignments/{sec['id']}", headers=_h(toks["admin_a"]), json={
            "assignment_type": "CLASS_TEACHER",
            "teacher_id": step6_env["teacher_a"],
        })
        assert r_upd.status_code == 200
        assert r_upd.get_json()["data"]["assignment"]["teacher_id"] == step6_env["teacher_a"]

        r_end = client.patch(f"{_BASE}/teacher-assignments/{sec['id']}", headers=_h(toks["admin_a"]), json={
            "assignment_type": "CLASS_TEACHER",
            "teacher_id": None,
        })
        assert r_end.status_code == 200
        assert r_end.get_json()["data"]["assignment"]["teacher_id"] is None

    def test_disabled_module_expired_attendance_locked_grace_cashier_hiding_and_stale_tv(self, step6_env):
        client = step6_env["client"]
        toks = step6_env["tokens"]
        sch_a = step6_env["sch_a"]
        now = datetime.now(timezone.utc)

        # Assign a teacher first to verify CASHIER cannot see teacher_id/class_teacher_id
        sess = _create_session(client, toks["admin_a"]).get_json()["data"]["session"]
        assert client.post(f"{_BASE}/sessions/{sess['id']}/activate", headers=_h(toks["admin_a"])).status_code == 200
        cls = _create_class(client, toks["admin_a"]).get_json()["data"]["class"]
        sec = _create_section(client, toks["admin_a"], cls["id"]).get_json()["data"]["section"]
        assert client.post(f"{_BASE}/teacher-assignments", headers=_h(toks["admin_a"]), json={
            "assignment_type": "CLASS_TEACHER",
            "section_id": sec["id"],
            "teacher_id": step6_env["teacher_a"],
        }).status_code == 201

        assert client.get(f"{_BASE}/teacher-assignments", headers=_h(toks["cashier_a"])).status_code == 403
        assert client.get(f"{_BASE}/teacher-assignments/me", headers=_h(toks["cashier_a"])).status_code == 403
        cfg_c = client.get(f"{_BASE}/configuration", headers=_h(toks["cashier_a"])).get_json()["data"]
        assert "teacher_assignments" not in cfg_c
        assert "my_assignments" not in cfg_c
        assert all("class_teacher_id" not in s for s in cfg_c["sections"])

        # Expired ATTENDANCE subscription does NOT block academics when ERP subscription is active
        assert client.post(
            f"/api/erp/platform/schools/{sch_a}/subscriptions",
            headers=_h(toks["super_admin"]),
            json={
                "subscription_scope": "ATTENDANCE",
                "plan_code": "ATT-EXP",
                "plan_name": "Attendance Expired",
                "status": "EXPIRED",
                "starts_at": (now - timedelta(days=60)).isoformat(),
                "ends_at": (now - timedelta(days=1)).isoformat(),
            },
        ).status_code == 201
        assert client.get(f"{_BASE}/classes", headers=_h(toks["admin_a"])).status_code == 200

        # Disabled SCHOOL module blocks academics even with active ERP subscription
        r_mod_off = client.put(
            f"/api/erp/platform/schools/{sch_a}/modules/SCHOOL",
            headers=_h(toks["super_admin"]),
            json={"is_enabled": False},
        )
        assert r_mod_off.status_code == 200
        assert client.get(f"{_BASE}/classes", headers=_h(toks["admin_a"])).status_code == 403
        assert client.put(
            f"/api/erp/platform/schools/{sch_a}/modules/SCHOOL",
            headers=_h(toks["super_admin"]),
            json={"is_enabled": True},
        ).status_code == 200

        # LOCKED grace policy blocks both GET and POST
        subs = client.get(f"/api/erp/platform/schools/{sch_a}/subscriptions", headers=_h(toks["super_admin"])).get_json()["data"]["subscriptions"]
        for s in subs:
            if s["subscription_scope"] == "ERP" and s["status"] == "ACTIVE":
                r_exp = client.patch(
                    f"/api/erp/platform/schools/{sch_a}/subscriptions/{s['id']}",
                    headers=_h(toks["super_admin"]),
                    json={"status": "EXPIRED"},
                )
                assert r_exp.status_code == 200
        r_locked = client.post(
            f"/api/erp/platform/schools/{sch_a}/subscriptions",
            headers=_h(toks["super_admin"]),
            json={
                "subscription_scope": "ERP",
                "plan_code": "ERP-LOCKED",
                "plan_name": "ERP Locked Grace",
                "status": "GRACE",
                "starts_at": (now - timedelta(days=30)).isoformat(),
                "ends_at": (now - timedelta(days=1)).isoformat(),
                "grace_ends_at": (now + timedelta(days=2)).isoformat(),
                "grace_policy": "LOCKED",
            },
        )
        assert r_locked.status_code == 201
        assert client.get(f"{_BASE}/classes", headers=_h(toks["admin_a"])).status_code == 403
        assert _create_class(client, toks["admin_a"]).status_code == 403

        # Stale token version via logout-all rejects cashier token with 401
        assert client.post("/api/erp/auth/logout-all", headers=_h(toks["cashier_a"])).status_code == 200
        r_stale = client.get(f"{_BASE}/classes", headers=_h(toks["cashier_a"]))
        assert r_stale.status_code == 401

