"""Step 6I Tests: Configurable Class Progression & Session-Scoped Historical Class Teacher Assignments."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import psycopg2
import pytest

from app import create_app
from app.legacy.identity_provider import VerifiedLegacyIdentity
from app.utils.exceptions import ConflictError, UnauthorizedError
from tests.conftest import get_test_app_pool_overrides, get_test_db_manager_kwargs

_BASE = "/api/erp/academics"


class _MockProvider:
    def __init__(self, mapping: dict) -> None:
        self._m = mapping

    def verify_legacy_token(self, t: str) -> VerifiedLegacyIdentity:
        if t not in self._m:
            raise UnauthorizedError("Invalid token.", error_code="INVALID_LEGACY_CREDENTIAL")
        return self._m[t]


def _h(tok: str) -> dict:
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture()
def step6i_env(migrated_scratch_db_url):
    from app.auth.password_service import PasswordService
    from app.database.pool import DatabaseManager

    db = DatabaseManager(dsn=migrated_scratch_db_url, **get_test_db_manager_kwargs(migrated_scratch_db_url, local_maxconn=4))
    sch_a = str(uuid.uuid4())
    sch_b = str(uuid.uuid4())
    code_a = f"S6IA{uuid.uuid4().hex[:4].upper()}"
    code_b = f"S6IB{uuid.uuid4().hex[:4].upper()}"

    admin_a = str(uuid.uuid4())
    t1_a = str(uuid.uuid4())
    t2_a = str(uuid.uuid4())
    qr_a = str(uuid.uuid4())
    cashier_a = str(uuid.uuid4())
    admin_b = str(uuid.uuid4())
    t1_b = str(uuid.uuid4())

    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO school_registry (id, school_code, school_name, status, approval_status, is_test)
                VALUES
                    (%s, %s, 'Step6I School A', 'ACTIVE', 'APPROVED', TRUE),
                    (%s, %s, 'Step6I School B', 'ACTIVE', 'APPROVED', TRUE);

                INSERT INTO staff_registry
                    (id, school_id, staff_code, source_table, full_name, role, status, is_test)
                VALUES
                    (%s, %s, %s, 'admin_users', 'Admin A',   'TEACHER_ADMIN', 'active', TRUE),
                    (%s, %s, %s, 'teachers',    'Teacher 1', 'TEACHER',       'active', TRUE),
                    (%s, %s, %s, 'teachers',    'Teacher 2', 'TEACHER',       'active', TRUE),
                    (%s, %s, %s, 'teachers',    'QR Staff',  'QR_STAFF',      'active', TRUE),
                    (%s, %s, %s, 'admin_users', 'Admin B',   'TEACHER_ADMIN', 'active', TRUE),
                    (%s, %s, %s, 'teachers',    'Teacher B', 'TEACHER',       'active', TRUE);

                INSERT INTO erp_users
                    (id, school_id, user_code, username, full_name, mobile, password_hash, role, status)
                VALUES
                    (%s, %s, %s, %s, 'Cashier A', '9800000161', %s, 'CASHIER', 'active');
                """,
                (
                    sch_a, code_a, sch_b, code_b,
                    admin_a, sch_a, code_a,
                    t1_a, sch_a, f"{code_a}-T-01",
                    t2_a, sch_a, f"{code_a}-T-02",
                    qr_a, sch_a, f"{code_a}-QR-01",
                    admin_b, sch_b, code_b,
                    t1_b, sch_b, f"{code_b}-T-01",
                    cashier_a, sch_a, f"{code_a}-C-01", f"{code_a}-C-01",
                    PasswordService.hash_password("Cashier6I#2026"),
                ),
            )
    db.close_all()

    provider = _MockProvider({
        "tok-admin-a": VerifiedLegacyIdentity(admin_a, sch_a, "TEACHER_ADMIN", "ADMIN", "mock"),
        "tok-t1-a": VerifiedLegacyIdentity(t1_a, sch_a, "TEACHER", "TEACHER", "mock"),
        "tok-t2-a": VerifiedLegacyIdentity(t2_a, sch_a, "TEACHER", "TEACHER", "mock"),
        "tok-qr-a": VerifiedLegacyIdentity(qr_a, sch_a, "QR_STAFF", "STAFF", "mock"),
        "tok-admin-b": VerifiedLegacyIdentity(admin_b, sch_b, "TEACHER_ADMIN", "ADMIN", "mock"),
    })

    app = create_app(
        config_name="testing",
        config_overrides={
            "ERP_DATABASE_URL": migrated_scratch_db_url,
            "ERP_SECRET_KEY": "step6i-app-secret-key-at-least-64-bytes-long-for-hmac-safety-0001",
            "ERP_JWT_SECRET_KEY": "step6i-jwt-secret-key-at-least-64-bytes-long-for-hmac-safety-0002",
            **get_test_app_pool_overrides(migrated_scratch_db_url, local_maxconn=4),
        },
        load_dotenv_file=False,
        legacy_identity_provider=provider,
    )
    sa_name = f"s6isa_{uuid.uuid4().hex[:6]}"
    app.extensions["super_admin_service"].create_super_admin(
        username=sa_name, display_name="Step6I SA", password="SuperAdminStrong#2026!"
    )
    client = app.test_client()

    sa_tok = client.post(
        "/api/erp/auth/super-admin/login",
        json={"username": sa_name, "password": "SuperAdminStrong#2026!"},
    ).get_json()["data"]["access_token"]

    now = datetime.now(timezone.utc)
    for sid in (sch_a, sch_b):
        assert client.post(
            f"/api/erp/platform/schools/{sid}/subscriptions",
            headers=_h(sa_tok),
            json={
                "subscription_scope": "ERP",
                "plan_code": "ERP-PRO",
                "plan_name": "ERP Pro",
                "status": "ACTIVE",
                "starts_at": (now - timedelta(days=1)).isoformat(),
                "ends_at": (now + timedelta(days=365)).isoformat(),
            },
        ).status_code == 201

    def xch(tok: str) -> str:
        return client.post("/api/erp/auth/exchange", json={"legacy_token": tok}).get_json()["data"]["access_token"]

    toks = {
        "super_admin": sa_tok,
        "admin_a": xch("tok-admin-a"),
        "t1_a": xch("tok-t1-a"),
        "t2_a": xch("tok-t2-a"),
        "qr_a": xch("tok-qr-a"),
        "admin_b": xch("tok-admin-b"),
        "cashier_a": client.post(
            "/api/erp/auth/cashier/login",
            json={"username": f"{code_a}-C-01", "password": "Cashier6I#2026"},
        ).get_json()["data"]["access_token"],
    }

    try:
        yield {
            "app": app,
            "client": client,
            "sch_a": sch_a,
            "sch_b": sch_b,
            "t1_a": t1_a,
            "t2_a": t2_a,
            "qr_a": qr_a,
            "t1_b": t1_b,
            "tokens": toks,
        }
    finally:
        app.extensions["db"].close_all()


def _mk_class(client, tok: str, code: str, name: str, order: int = 1, **extra) -> dict:
    r = client.post(
        f"{_BASE}/classes",
        headers=_h(tok),
        json={"class_code": code, "name": name, "numeric_order": order, **extra},
    )
    assert r.status_code == 201, r.get_json()
    return r.get_json()["data"]["class"]


def _mk_session(client, tok: str, code: str, start: str, end: str, activate: bool = False) -> dict:
    r = client.post(
        f"{_BASE}/sessions",
        headers=_h(tok),
        json={"year_code": code, "name": f"Year {code}", "start_date": start, "end_date": end},
    )
    assert r.status_code == 201, r.get_json()
    sess = r.get_json()["data"]["session"]
    if activate:
        act = client.post(f"{_BASE}/sessions/{sess['id']}/activate", headers=_h(tok))
        assert act.status_code == 200, act.get_json()
        sess = act.get_json()["data"]["session"]
    return sess


class TestClassProgression:

    def test_custom_progression_terminal_and_unconfigured_validation(self, step6i_env):
        client = step6i_env["client"]
        toks = step6i_env["tokens"]

        # Intentionally non-sequential numeric_order to verify progression never uses numeric_order + 1
        c_kg = _mk_class(client, toks["admin_a"], "KG1", "Kindergarten", order=10)
        c_br = _mk_class(client, toks["admin_a"], "BRIDGE", "Bridge Program", order=2)
        c_fn = _mk_class(client, toks["admin_a"], "GRAD", "Graduating Senior", order=50)
        c_un = _mk_class(client, toks["admin_a"], "SPEC", "Special Prep Unlinked", order=99)

        assert client.patch(
            f"{_BASE}/classes/{c_kg['id']}/progression",
            headers=_h(toks["admin_a"]),
            json={"next_class_id": c_br["id"]},
        ).status_code == 200
        assert client.patch(
            f"{_BASE}/classes/{c_br['id']}/progression",
            headers=_h(toks["admin_a"]),
            json={"next_class_id": c_fn["id"]},
        ).status_code == 200
        assert client.patch(
            f"{_BASE}/classes/{c_fn['id']}/progression",
            headers=_h(toks["admin_a"]),
            json={"is_terminal": True},
        ).status_code == 200

        # Non-terminal c_un with next_class_id=None is reported as UNCONFIGURED, NOT terminal!
        r_map = client.get(f"{_BASE}/class-progression", headers=_h(toks["admin_a"]))
        assert r_map.status_code == 200
        m = r_map.get_json()["data"]
        assert m["graph_consistent"] is True
        assert m["valid"] is False
        assert m["summary"]["configured_next_count"] == 2
        assert m["summary"]["terminal_count"] == 1
        assert m["summary"]["unconfigured_count"] == 1
        by_code = {c["class_code"]: c for c in m["classes"]}
        assert by_code["SPEC"]["progression_state"] == "UNCONFIGURED"
        assert by_code["SPEC"]["is_terminal"] is False
        assert by_code["KG1"]["next_class_code"] == "BRIDGE"
        assert by_code["GRAD"]["progression_state"] == "TERMINAL"

        r_val = client.post(f"{_BASE}/class-progression/validate", headers=_h(toks["admin_a"]))
        assert r_val.status_code == 200
        assert any(w["code"] == "MISSING_NEXT_CLASS_CONFIGURATION" and w["class_code"] == "SPEC" for w in r_val.get_json()["data"]["warnings"])

    def test_progression_rejections_cycles_cross_school_inactive_terminal_deactivation(self, step6i_env):
        client = step6i_env["client"]
        toks = step6i_env["tokens"]

        c1 = _mk_class(client, toks["admin_a"], "P1", "Prog 1", order=1)
        c2 = _mk_class(client, toks["admin_a"], "P2", "Prog 2", order=2)
        c3 = _mk_class(client, toks["admin_a"], "P3", "Prog 3", order=3)
        c4 = _mk_class(client, toks["admin_a"], "P4", "Prog 4", order=4)
        c_inact = _mk_class(client, toks["admin_a"], "PINACT", "Inactive Target", order=5, is_active=False)
        c_term = _mk_class(client, toks["admin_a"], "PTERM", "Terminal", order=6, is_terminal=True)
        c_other = _mk_class(client, toks["admin_b"], "OTHER1", "School B Class", order=1)

        # Self-reference
        r_self = client.patch(f"{_BASE}/classes/{c1['id']}/progression", headers=_h(toks["admin_a"]), json={"next_class_id": c1["id"]})
        assert r_self.status_code == 409
        assert r_self.get_json()["error"]["code"] == "SELF_PROGRESSION_CYCLE"

        # 2-class cycle
        assert client.patch(f"{_BASE}/classes/{c1['id']}/progression", headers=_h(toks["admin_a"]), json={"next_class_id": c2["id"]}).status_code == 200
        r_two = client.patch(f"{_BASE}/classes/{c2['id']}/progression", headers=_h(toks["admin_a"]), json={"next_class_id": c1["id"]})
        assert r_two.status_code == 409
        assert r_two.get_json()["error"]["code"] == "PROGRESSION_CYCLE_DETECTED"

        # 4-class cycle (c1 -> c2 -> c3 -> c4 -> c1)
        assert client.patch(f"{_BASE}/classes/{c2['id']}/progression", headers=_h(toks["admin_a"]), json={"next_class_id": c3["id"]}).status_code == 200
        assert client.patch(f"{_BASE}/classes/{c3['id']}/progression", headers=_h(toks["admin_a"]), json={"next_class_id": c4["id"]}).status_code == 200
        r_four = client.patch(f"{_BASE}/classes/{c4['id']}/progression", headers=_h(toks["admin_a"]), json={"next_class_id": c1["id"]})
        assert r_four.status_code == 409
        assert r_four.get_json()["error"]["code"] == "PROGRESSION_CYCLE_DETECTED"

        # Cross-school target rejected
        r_cross = client.patch(f"{_BASE}/classes/{c4['id']}/progression", headers=_h(toks["admin_a"]), json={"next_class_id": c_other["id"]})
        assert r_cross.status_code == 400
        assert r_cross.get_json()["error"]["code"] == "INVALID_PROGRESSION_TARGET"

        # Inactive target rejected
        r_inact = client.patch(f"{_BASE}/classes/{c4['id']}/progression", headers=_h(toks["admin_a"]), json={"next_class_id": c_inact["id"]})
        assert r_inact.status_code == 400
        assert r_inact.get_json()["error"]["code"] == "INACTIVE_PROGRESSION_TARGET"

        # Terminal with next_class_id rejected
        r_term = client.patch(f"{_BASE}/classes/{c_term['id']}/progression", headers=_h(toks["admin_a"]), json={"next_class_id": c1["id"]})
        assert r_term.status_code == 400
        assert r_term.get_json()["error"]["code"] == "TERMINAL_WITH_NEXT_CLASS"

        # Referenced class deactivation rejected until reconfigured
        r_deact = client.patch(f"{_BASE}/classes/{c2['id']}", headers=_h(toks["admin_a"]), json={"is_active": False})
        assert r_deact.status_code == 409
        assert r_deact.get_json()["error"]["code"] == "PROGRESSION_TARGET_REFERENCED"

        assert client.patch(f"{_BASE}/classes/{c1['id']}/progression", headers=_h(toks["admin_a"]), json={"next_class_id": None}).status_code == 200
        assert client.patch(f"{_BASE}/classes/{c2['id']}", headers=_h(toks["admin_a"]), json={"is_active": False}).status_code == 200

    def test_concurrent_cycle_prevention_http(self, step6i_env):
        client = step6i_env["client"]
        app = step6i_env["app"]
        toks = step6i_env["tokens"]

        ca = _mk_class(client, toks["admin_a"], "CONCA", "Concurrent A", order=1)
        cb = _mk_class(client, toks["admin_a"], "CONCB", "Concurrent B", order=2)

        def _patch(pair: tuple[str, str]) -> int:
            src, dst = pair
            return app.test_client().patch(
                f"{_BASE}/classes/{src}/progression",
                headers=_h(toks["admin_a"]),
                json={"next_class_id": dst},
            ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(_patch, [(ca["id"], cb["id"]), (cb["id"], ca["id"])]))

        assert sorted(statuses) == [200, 409]

    def test_progression_rbac_entitlement_and_audit(self, step6i_env):
        client = step6i_env["client"]
        toks = step6i_env["tokens"]
        sch_a = step6i_env["sch_a"]

        c1 = _mk_class(client, toks["admin_a"], "RB1", "RBAC 1", order=1)
        c2 = _mk_class(client, toks["admin_a"], "RB2", "RBAC 2", order=2)

        for role_tok in (toks["t1_a"], toks["cashier_a"], toks["qr_a"], toks["super_admin"]):
            r = client.patch(f"{_BASE}/classes/{c1['id']}/progression", headers=_h(role_tok), json={"next_class_id": c2["id"]})
            assert r.status_code == 403

        assert client.patch(f"{_BASE}/classes/{c1['id']}/progression", headers=_h(toks["admin_a"]), json={"next_class_id": c2["id"]}).status_code == 200

        # Disabled SCHOOL module blocks progression endpoints
        assert client.put(f"/api/erp/platform/schools/{sch_a}/modules/SCHOOL", headers=_h(toks["super_admin"]), json={"is_enabled": False}).status_code == 200
        assert client.get(f"{_BASE}/class-progression", headers=_h(toks["admin_a"])).status_code == 403
        assert client.put(f"/api/erp/platform/schools/{sch_a}/modules/SCHOOL", headers=_h(toks["super_admin"]), json={"is_enabled": True}).status_code == 200

        # Expired ERP subscription blocks progression endpoints
        subs = client.get(f"/api/erp/platform/schools/{sch_a}/subscriptions", headers=_h(toks["super_admin"])).get_json()["data"]["subscriptions"]
        for s in subs:
            if s["subscription_scope"] == "ERP" and s["status"] == "ACTIVE":
                client.patch(f"/api/erp/platform/schools/{sch_a}/subscriptions/{s['id']}", headers=_h(toks["super_admin"]), json={"status": "EXPIRED"})
        assert client.get(f"{_BASE}/class-progression", headers=_h(toks["admin_a"])).status_code == 403

        logs = client.get("/api/erp/school/audit-logs?category=ACADEMICS", headers=_h(toks["admin_a"]))
        # Subscription expired returns 403? school audit logs doesn't require entitlement, so it works!
        assert logs.status_code == 200
        assert "ACADEMIC_CLASS_PROGRESSION_UPDATED" in {x["action"] for x in logs.get_json()["data"]["logs"]}


class TestHistoricalClassTeacherAssignments:

    def test_session_scoped_multi_year_replacement_history_and_compatibility(self, step6i_env):
        client = step6i_env["client"]
        toks = step6i_env["tokens"]

        ay_curr = _mk_session(client, toks["admin_a"], "AY26", "2026-04-01", "2027-03-31", activate=True)
        ay_up = _mk_session(client, toks["admin_a"], "AY27", "2027-04-01", "2028-03-31", activate=False)

        cls = _mk_class(client, toks["admin_a"], "HIST1", "History One", order=1)
        sec = client.post(f"{_BASE}/sections", headers=_h(toks["admin_a"]), json={"class_id": cls["id"], "name": "A"}).get_json()["data"]["section"]

        # Assign t1_a for current AY26
        r1 = client.post(f"{_BASE}/teacher-assignments", headers=_h(toks["admin_a"]), json={
            "assignment_type": "CLASS_TEACHER",
            "academic_year_id": ay_curr["id"],
            "section_id": sec["id"],
            "teacher_id": step6i_env["t1_a"],
            "assigned_from": "2026-04-01",
        })
        assert r1.status_code == 201
        cta1 = r1.get_json()["data"]["assignment"]

        # Configure t2_a in UPCOMING AY27 without overwriting current compatibility sections.class_teacher_id
        r_up = client.post(f"{_BASE}/teacher-assignments", headers=_h(toks["admin_a"]), json={
            "assignment_type": "CLASS_TEACHER",
            "academic_year_id": ay_up["id"],
            "section_id": sec["id"],
            "teacher_id": step6i_env["t2_a"],
        })
        assert r_up.status_code == 201
        sec_now = client.get(f"{_BASE}/sections/{sec['id']}", headers=_h(toks["admin_a"])).get_json()["data"]["section"]
        assert sec_now["class_teacher_id"] == step6i_env["t1_a"]

        # Replace t1_a with t2_a mid-year during AY26; history preserved
        r_rep = client.patch(f"{_BASE}/teacher-assignments/{cta1['assignment_id']}", headers=_h(toks["admin_a"]), json={
            "assignment_type": "CLASS_TEACHER",
            "teacher_id": step6i_env["t2_a"],
            "assigned_from": "2026-09-01",
        })
        assert r_rep.status_code == 200
        cta2 = r_rep.get_json()["data"]["assignment"]
        assert cta2["replaced_assignment_id"] == cta1["assignment_id"]
        assert cta2["teacher_id"] == step6i_env["t2_a"]

        # History query shows both REPLACED (2026-04-01..2026-08-31) and ACTIVE (2026-09-01)
        hist = client.get(
            f"{_BASE}/teacher-assignments?assignment_type=CLASS_TEACHER&academic_year_id={ay_curr['id']}&include_history=true",
            headers=_h(toks["admin_a"]),
        ).get_json()["data"]["class_teacher_assignments"]
        assert len(hist) == 2
        statuses = {x["assignment_id"]: (x["status"], x["assigned_until"]) for x in hist}
        assert statuses[cta1["assignment_id"]] == ("REPLACED", "2026-08-31")
        assert statuses[cta2["assignment_id"]] == ("ACTIVE", None)

        # Teacher own history scoped strictly to teacher 1
        me_t1 = client.get(
            f"{_BASE}/teacher-assignments/me?include_history=true",
            headers=_h(toks["t1_a"]),
        ).get_json()["data"]["class_teacher_assignments"]
        assert [x["assignment_id"] for x in me_t1] == [cta1["assignment_id"]]

        # Close AY26 -> preserved and immutable!
        assert client.post(f"{_BASE}/sessions/{ay_curr['id']}/close", headers=_h(toks["admin_a"])).status_code == 200
        r_closed_edit = client.patch(f"{_BASE}/teacher-assignments/{cta2['assignment_id']}", headers=_h(toks["admin_a"]), json={
            "assignment_type": "CLASS_TEACHER",
            "teacher_id": None,
        })
        assert r_closed_edit.status_code == 409
        assert r_closed_edit.get_json()["error"]["code"] == "SESSION_CLOSED"

        # Activate AY27 -> compatibility sections.class_teacher_id projects AY27's t2_a while AY26 history untouched
        assert client.post(f"{_BASE}/sessions/{ay_up['id']}/activate", headers=_h(toks["admin_a"])).status_code == 200
        sec_after = client.get(f"{_BASE}/sections/{sec['id']}", headers=_h(toks["admin_a"])).get_json()["data"]["section"]
        assert sec_after["class_teacher_id"] == step6i_env["t2_a"]
        ay26_hist = client.get(
            f"{_BASE}/teacher-assignments?academic_year_id={ay_curr['id']}&include_history=true",
            headers=_h(toks["admin_a"]),
        ).get_json()["data"]["class_teacher_assignments"]
        assert len(ay26_hist) == 2

    def test_concurrent_assignments_overlap_rejection_and_eligibility(self, step6i_env):
        client = step6i_env["client"]
        app = step6i_env["app"]
        toks = step6i_env["tokens"]

        ay = _mk_session(client, toks["admin_a"], "CONC", "2026-04-01", "2027-03-31", activate=True)
        cls = _mk_class(client, toks["admin_a"], "CONCC", "Conc Class", order=1)
        sec = client.post(f"{_BASE}/sections", headers=_h(toks["admin_a"]), json={"class_id": cls["id"], "name": "A"}).get_json()["data"]["section"]

        # Concurrent 4 threads assigning class teachers to same section-year -> strictly 1 succeeds (201), 3 conflict (409)
        def _assign(i: int) -> int:
            tid = step6i_env["t1_a"] if i % 2 == 0 else step6i_env["t2_a"]
            return app.test_client().post(
                f"{_BASE}/teacher-assignments",
                headers=_h(toks["admin_a"]),
                json={"assignment_type": "CLASS_TEACHER", "academic_year_id": ay["id"], "section_id": sec["id"], "teacher_id": tid},
            ).status_code

        with ThreadPoolExecutor(max_workers=4) as pool:
            res = list(pool.map(_assign, range(4)))
        assert res.count(201) == 1
        assert res.count(409) == 3

        # QR staff, cross-school teacher, and out-of-session dates rejected
        sec2 = client.post(f"{_BASE}/sections", headers=_h(toks["admin_a"]), json={"class_id": cls["id"], "name": "B"}).get_json()["data"]["section"]
        assert client.post(f"{_BASE}/teacher-assignments", headers=_h(toks["admin_a"]), json={
            "assignment_type": "CLASS_TEACHER", "academic_year_id": ay["id"], "section_id": sec2["id"], "teacher_id": step6i_env["qr_a"],
        }).status_code == 400
        assert client.post(f"{_BASE}/teacher-assignments", headers=_h(toks["admin_a"]), json={
            "assignment_type": "CLASS_TEACHER", "academic_year_id": ay["id"], "section_id": sec2["id"], "teacher_id": step6i_env["t1_b"],
        }).status_code == 404
        assert client.post(f"{_BASE}/teacher-assignments", headers=_h(toks["admin_a"]), json={
            "assignment_type": "CLASS_TEACHER", "academic_year_id": ay["id"], "section_id": sec2["id"], "teacher_id": step6i_env["t1_a"],
            "assigned_from": "2025-01-01",
        }).status_code == 400

    def test_ambiguous_legacy_section_reported_for_reconciliation(self, step6i_env):
        client = step6i_env["client"]
        toks = step6i_env["tokens"]
        db = step6i_env["app"].extensions["db"]

        cls = _mk_class(client, toks["admin_a"], "LEG1", "Legacy Class", order=1)
        sec = client.post(f"{_BASE}/sections", headers=_h(toks["admin_a"]), json={"class_id": cls["id"], "name": "LegacySec"}).get_json()["data"]["section"]

        # Simulate legacy sections.class_teacher_id value with no authoritative class_teacher_assignments row
        with db.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE sections SET class_teacher_id = %s WHERE id = %s;", (step6i_env["t1_a"], sec["id"]))

        rec_r = client.get(f"{_BASE}/teacher-assignments/reconciliation", headers=_h(toks["admin_a"]))
        assert rec_r.status_code == 200
        items = rec_r.get_json()["data"]["unreconciled_sections"]
        assert any(i["section_id"] == sec["id"] and i["legacy_class_teacher_id"] == step6i_env["t1_a"] for i in items)
