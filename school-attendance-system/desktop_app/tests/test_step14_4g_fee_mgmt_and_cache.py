"""Step 14.4G offline verification: Generalized Fee Management UI, Central Desktop Data Cache & Benchmarks."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

import pytest

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from desktop_app.erp_cache import ERPCentralCache, normalize_mobile_number
from desktop_app.erp_client import erp_client
from desktop_app.main import app as desktop_app

SCHOOL_A = "11111111-1111-4111-8111-111111111111"
SCHOOL_B = "99999999-9999-4999-8999-999999999999"
USER_ADMIN = "22222222-2222-4222-8222-222222222221"
USER_CASHIER = "22222222-2222-4222-8222-222222222222"
AY_2025 = "aaaaaaaa-0000-4000-8000-000000002025"
AY_2026 = "aaaaaaaa-0000-4000-8000-000000002026"
CLS_1 = "cccccccc-0000-4000-8000-000000000001"
SEC_A = "dddddddd-0000-4000-8000-000000000001"
GRD_1 = "gggggggg-0000-4000-8000-000000000001"
GRD_2 = "gggggggg-0000-4000-8000-000000000002"
CSRF_HDRS = {"X-CSRF-Token": "csrf-step144g"}


def _find_node() -> str | None:
    node = shutil.which("node")
    if node:
        return node
    cand = r"F:\python dsvv\node\node.EXE"
    return cand if os.path.isfile(cand) else None


def _make_access(*, students=True, billing=True, payments=True, school=True):
    return {
        "subscriptions": {"ERP": {"is_valid": True, "effective_status": "ACTIVE", "plan_name": "Standard"}},
        "modules": {
            "SCHOOL": {"effective_enabled": school, "subscription_scope": "ERP"},
            "ADMISSION": {"effective_enabled": students, "subscription_scope": "ERP"},
            "STUDENTS": {"effective_enabled": students, "subscription_scope": "ERP"},
            "BILLING": {"effective_enabled": billing, "subscription_scope": "ERP"},
            "PAYMENTS": {"effective_enabled": payments, "subscription_scope": "ERP"},
            "REPORTS": {"effective_enabled": True, "subscription_scope": "ERP"},
        },
    }


def _ok_resp(data, status=200):
    class _R:
        def __init__(self):
            self.status_code = status
            self.headers = {"Content-Type": "application/json"}

        def json(self):
            return {"success": True, "data": data, "message": "OK"}

    return _R()


def _set_sess(client, *, school_id=SCHOOL_A, user_id=USER_ADMIN, role="TEACHER_ADMIN"):
    with client.session_transaction() as sess:
        sess.clear()
        sess["role"] = role
        sess["school_id"] = school_id
        sess["erp_jwt"] = f"jwt-{school_id}-{role}"
        sess["erp_exp"] = 9999999999.0
        sess["auth_source"] = "ERP_CASHIER" if role == "CASHIER" else "LEGACY_EXCHANGE"
        if role != "CASHIER":
            sess["admin_jwt"] = f"legacy-{school_id}-{role}"
        sess["admin_user"] = {"id": user_id, "username": role.lower(), "full_name": f"{role} User", "role": role}
        sess["erp_identity"] = {"user_id": user_id, "school_id": school_id, "role": role, "school_code": "ES5-1002"}
        sess["erp_access"] = _make_access()
        sess["erp_access_fetched_at"] = time.time()
        sess["_desktop_csrf_token"] = "csrf-step144g"


@pytest.fixture(autouse=True)
def _clean_cache():
    ERPCentralCache.clear_scope()
    yield
    ERPCentralCache.clear_scope()


@pytest.fixture()
def client():
    desktop_app.config["TESTING"] = True
    with desktop_app.test_client() as c:
        yield c


def _build_synthetic_directory(n_students=255):
    """Build >100 students, multiple siblings (2 and 3), and two unrelated guardians sharing one mobile."""
    students = []
    for i in range(n_students):
        sid = f"33333333-0000-4000-8000-{i:012d}"
        students.append(
            {
                "id": sid,
                "school_id": SCHOOL_A,
                "student_code": f"ES5-STU-{i+1:04d}",
                "admission_no": f"ADM-{1000+i}",
                "full_name": f"Student {i+1}",
                "status": "WITHDRAWN" if i == 250 else "ACTIVE",
                "photo_file_id": f"ffff0000-0000-4000-8000-{i:012d}",
                "photo_download_url": f"/api/erp/files/ffff0000-0000-4000-8000-{i:012d}/download",
                # Sensitive fields that MUST be stripped by ERPCentralCache
                "pen_number": "12345678901",
                "apaar_id": "999888777666",
                "aadhaar_last4": "4321",
                "blood_group": "B+",
                "current_enrollment": {
                    "academic_year_id": AY_2026,
                    "academic_year_code": "2026-27",
                    "class_id": CLS_1,
                    "class_name": "Class 1",
                    "section_id": SEC_A,
                    "section_name": "A",
                    "roll_no": str(i + 1),
                    "enrollment_status": "ACTIVE",
                },
            }
        )

    # Guardians: GRD_1 and GRD_2 share mobile +91 98765-43210, unrelated!
    guardians = [
        {"id": GRD_1, "school_id": SCHOOL_A, "full_name": "Ramesh Sharma", "mobile": "9876543210", "is_active": True},
        {"id": GRD_2, "school_id": SCHOOL_A, "full_name": "Vikram Verma", "mobile": "9876543210", "is_active": True},
    ]
    for g in range(2, 150):
        guardians.append(
            {
                "id": f"44444444-0000-4000-8000-{g:012d}",
                "school_id": SCHOOL_A,
                "full_name": f"Parent {g}",
                "mobile": f"98000{g:05d}",
                "is_active": True,
            }
        )

    # Link first 3 students to GRD_1 (3 siblings!) and next 2 students to GRD_2 (2 siblings sharing same mobile!)
    links = [
        {"id": "l-1", "student_id": students[0]["id"], "student_code": students[0]["student_code"], "student_name": students[0]["full_name"], "guardian_id": GRD_1, "guardian_name": "Ramesh Sharma", "guardian_mobile": "9876543210", "relationship": "FATHER", "is_primary_contact": True, "is_fee_payer": True, "is_active": True},
        {"id": "l-2", "student_id": students[1]["id"], "student_code": students[1]["student_code"], "student_name": students[1]["full_name"], "guardian_id": GRD_1, "guardian_name": "Ramesh Sharma", "guardian_mobile": "9876543210", "relationship": "FATHER", "is_primary_contact": True, "is_fee_payer": True, "is_active": True},
        {"id": "l-3", "student_id": students[2]["id"], "student_code": students[2]["student_code"], "student_name": students[2]["full_name"], "guardian_id": GRD_1, "guardian_name": "Ramesh Sharma", "guardian_mobile": "9876543210", "relationship": "FATHER", "is_primary_contact": True, "is_fee_payer": True, "is_active": True},
        {"id": "l-4", "student_id": students[3]["id"], "student_code": students[3]["student_code"], "student_name": students[3]["full_name"], "guardian_id": GRD_2, "guardian_name": "Vikram Verma", "guardian_mobile": "9876543210", "relationship": "FATHER", "is_primary_contact": True, "is_fee_payer": True, "is_active": True},
        {"id": "l-5", "student_id": students[4]["id"], "student_code": students[4]["student_code"], "student_name": students[4]["full_name"], "guardian_id": GRD_2, "guardian_name": "Vikram Verma", "guardian_mobile": "9876543210", "relationship": "FATHER", "is_primary_contact": True, "is_fee_payer": True, "is_active": True},
    ]
    return students, guardians, links


def test_central_cache_preload_255_students_search_normalization_and_benchmarks(client):
    assert normalize_mobile_number("+91 98765-43210") == "9876543210"
    assert normalize_mobile_number("098765 43210") == "9876543210"

    students, guardians, links = _build_synthetic_directory(255)
    calls = []

    def fake_get(url, **kw):
        params = kw.get("params") or {}
        calls.append((url, dict(params)))
        if url.endswith("/api/erp/school/settings"):
            return _ok_resp({"settings": {"school_id": SCHOOL_A, "school_name": "IndicPro Model School"}})
        if url.endswith("/api/erp/school/settings/report-branding"):
            return _ok_resp({"report_branding": {"show_logo": False}})
        if url.endswith("/api/erp/academics/sessions"):
            return _ok_resp({"sessions": [{"id": AY_2025, "year_code": "2025-26", "name": "2025-26", "status": "CLOSED"}, {"id": AY_2026, "year_code": "2026-27", "name": "2026-27", "status": "ACTIVE"}]})
        if url.endswith("/api/erp/academics/classes"):
            return _ok_resp({"classes": [{"id": CLS_1, "code": "C1", "name": "Class 1"}]})
        if url.endswith("/api/erp/academics/sections"):
            return _ok_resp({"sections": [{"id": SEC_A, "class_id": CLS_1, "name": "A"}]})
        if url.endswith("/api/erp/billing/fee-heads"):
            return _ok_resp({"fee_heads": [{"id": "fh-1", "head_code": "TUITION", "name": "Monthly Tuition Fee", "frequency": "MONTHLY"}]})
        if url.endswith("/api/erp/billing/billing-periods"):
            return _ok_resp({"billing_periods": [{"id": "bp-1", "period_code": "2026-04", "name": "April 2026"}]})
        if url.endswith("/api/erp/billing/fee-structures"):
            return _ok_resp({"fee_structures": []})
        if url.endswith("/api/erp/students"):
            lim = int(params.get("limit", 100))
            off = int(params.get("offset", 0))
            assert lim <= 100
            return _ok_resp({"students": students[off : off + lim]})
        if url.endswith("/api/erp/guardians"):
            lim = int(params.get("limit", 100))
            off = int(params.get("offset", 0))
            assert lim <= 100
            return _ok_resp({"guardians": guardians[off : off + lim]})
        if url.endswith("/api/erp/guardians/links"):
            lim = int(params.get("limit", 100))
            off = int(params.get("offset", 0))
            return _ok_resp({"links": links[off : off + lim]})
        raise AssertionError(f"Unexpected GET {url}")

    _set_sess(client, role="CASHIER", user_id=USER_CASHIER, school_id=SCHOOL_A)

    with client.application.test_request_context(), patch("requests.get", side_effect=fake_get):
        with client.session_transaction() as sess:
            pass

    # Execute preload cleanly in app context with Cashier session
    with patch("requests.get", side_effect=fake_get):
        st_resp = client.get("/api/desktop/erp/cache/search?q=ADM-1254")
        assert st_resp.status_code == 200
        body = st_resp.get_json()["data"]
        assert body["source"] == "CACHE"
        assert len(body["students"]) == 1
        assert body["students"][0]["admission_no"] == "ADM-1254"

    preload_count = len(calls)
    assert preload_count > 0

    # Verify repeated searches make ZERO backend requests!
    calls.clear()
    queries = [
        "/api/desktop/erp/cache/search?q=ES5-STU-0001",
        "/api/desktop/erp/cache/search?q=ADM-1002",
        "/api/desktop/erp/cache/search?q=Student+150",
        "/api/desktop/erp/cache/search?q=Ramesh+Sharma",
        "/api/desktop/erp/cache/search?q=%2B91+98765-43210",
        "/api/desktop/erp/cache/search?q=098765+43210",
        "/api/desktop/erp/cache/search?q=&status=WITHDRAWN",
        "/api/desktop/erp/cache/search?q=&class_id=" + CLS_1 + "&roll_no=12",
        "/api/desktop/erp/cache/master",
        "/api/desktop/erp/cache/status",
    ]
    for q_url in queries:
        r = client.get(q_url)
        assert r.status_code == 200
    assert len(calls) == 0, f"Repeated cached searches triggered {len(calls)} backend requests!"

    # Shared mobile number MUST keep Ramesh Sharma (3 siblings) and Vikram Verma (2 siblings) SEPARATE!
    mob_res = client.get("/api/desktop/erp/cache/search?q=%2B91+98765-43210").get_json()["data"]
    assert mob_res["source"] == "CACHE"
    groups = mob_res["guardian_groups"]
    assert len(groups) == 2
    g_by_id = {g["guardian_id"]: g for g in groups}
    assert len(g_by_id[GRD_1]["linked_students"]) == 3
    assert len(g_by_id[GRD_2]["linked_students"]) == 2

    # Cashier cache MUST strip sensitive medical/ID fields and MUST exclude photo_file_id without files:read
    cached_stu0 = mob_res["students"][0]
    for restricted in ("pen_number", "apaar_id", "aadhaar_last4", "blood_group", "photo_file_id"):
        assert restricted not in cached_stu0

    status_data = client.get("/api/desktop/erp/cache/status").get_json()["data"]["cache_status"]
    assert status_data["counts"]["students"] == 255
    assert status_data["counts"]["guardians"] == 150
    assert status_data["estimated_memory_bytes"] > 10000
    print(f"\n[BENCHMARK 255 students + 150 guardians] preload_requests={preload_count}, repeated_search_requests=0, ram_bytes={status_data['estimated_memory_bytes']}")


def test_cache_school_role_isolation_invalidation_fallback_and_logout_cleanup(client):
    # Populate School A Admin cache cleanly
    _set_sess(client, school_id=SCHOOL_A, user_id=USER_ADMIN, role="TEACHER_ADMIN")
    students_a, guardians_a, links_a = _build_synthetic_directory(5)

    def fake_get_a(url, **kw):
        if url.endswith("/students"):
            return _ok_resp({"students": students_a})
        if url.endswith("/guardians"):
            return _ok_resp({"guardians": guardians_a[:2]})
        if url.endswith("/guardians/links"):
            return _ok_resp({"links": links_a})
        if url.endswith("/sessions"):
            return _ok_resp({"sessions": [{"id": AY_2026, "name": "School A Session", "status": "ACTIVE"}]})
        return _ok_resp({})

    with patch("requests.get", side_effect=fake_get_a):
        r = client.get("/api/desktop/erp/cache/search?q=Student+1")
        assert r.status_code == 200
        assert r.get_json()["data"]["students"][0]["full_name"] == "Student 1"
        # TEACHER_ADMIN has files:read -> authorized photo_download_url allowed
        assert "photo_download_url" in r.get_json()["data"]["students"][0]

    # School B Cashier session MUST NOT see School A cached records!
    _set_sess(client, school_id=SCHOOL_B, user_id="77777777-0000-4000-8000-000000000001", role="CASHIER")
    with patch("requests.get", return_value=_ok_resp({"students": [{"id": "s-b", "school_id": SCHOOL_B, "full_name": "School B Student", "student_code": "SB-1"}], "guardians": [], "links": [], "sessions": []})):
        r_b = client.get("/api/desktop/erp/cache/search?q=Student+1")
        names_b = [s["full_name"] for s in r_b.get_json()["data"]["students"]]
        assert "Student 1" not in names_b

    # Switch back to School A Admin and mutate guardian -> invalidates guardians/students category cleanly!
    _set_sess(client, school_id=SCHOOL_A, user_id=USER_ADMIN, role="TEACHER_ADMIN")
    scope_a = (SCHOOL_A, USER_ADMIN, "TEACHER_ADMIN")
    assert ERPCentralCache.is_stage2_fresh(scope_a) is True
    with patch("requests.post", return_value=_ok_resp({"guardian": {"id": GRD_1}}, 201)):
        mut = client.post("/api/desktop/erp/guardians", json={"full_name": "New Parent", "mobile": "9111111111"}, headers=CSRF_HDRS)
        assert mut.status_code == 201
    assert ERPCentralCache.is_stage2_fresh(scope_a) is False

    # Bounded API fallback test (?source=api enforces limit <= 100)
    fallback_calls = []

    def fake_api_fallback(url, **kw):
        fallback_calls.append((url, dict(kw.get("params") or {})))
        if url.endswith("/students"):
            assert int(kw["params"]["limit"]) <= 100
            return _ok_resp({"students": [{"id": "fb-1", "student_code": "FB-1", "full_name": "Fallback Match"}]})
        return _ok_resp({"guardians": []})

    with patch("requests.get", side_effect=fake_api_fallback):
        fb = client.get("/api/desktop/erp/cache/search?source=api&q=Fallback").get_json()["data"]
        assert fb["source"] == "API_FALLBACK"
        assert fb["students"][0]["student_code"] == "FB-1"

    # Logout MUST wipe cache cleanly
    with patch("requests.post", return_value=_ok_resp({})):
        out = client.get("/logout")
        assert out.status_code in (302, 200)
    assert ERPCentralCache.get_status(scope_a)["active"] is False


def test_cross_module_cache_reuse_in_rendered_templates(client):
    _set_sess(client, school_id=SCHOOL_A, user_id=USER_ADMIN, role="TEACHER_ADMIN")
    with patch("desktop_app.erp_routes.erp_client.fetch_readiness", return_value={"ready": True, "applied_migrations": 19}):
        for route in ("/erp/academics", "/erp/exams", "/erp/transport", "/erp/billing", "/erp/payments"):
            html = client.get(route).get_data(as_text=True)
            assert "ErpCentralCache" in html or "erp_fee_management.js" in html


def test_js_generalized_fee_workflow_family_allocations_cheque_offline_and_receipt_pdf():
    node = _find_node()
    if not node:
        pytest.skip("Node.js unavailable")

    main_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "main.js")
    docs_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_documents.js")
    fee_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_fee_management.js")

    harness = """
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

// Build lightweight DOM supporting all Fee Management interactive flows
const els = new Map();
function makeEl(id, extra) {
    if (!els.has(id)) {
        els.set(id, Object.assign({
            id, value: '', checked: false, disabled: false, innerHTML: '', textContent: '',
            style: {}, dataset: {}, src: '',
            classList: { _s: new Set(), add(c){this._s.add(c);}, remove(c){this._s.delete(c);}, contains(c){return this._s.has(c);} },
            removeAttribute(a){ if (a === 'src') this.src = ''; },
            setAttribute(){},
            appendChild(){},
            remove(){},
        }, extra || {}));
    }
    return els.get(id);
}
[
  'fee-alert','fee-offline-banner','fee-offline-detail','fee-cache-badge','fee-cache-refresh-btn',
  'cf_search_q','cf_filter_ay','cf_filter_cls','cf_filter_sec','cf_filter_roll','cf_filter_status',
  'cf_search_source','cf_guardian_matches','cf_search_results','cf-live-area','cf-selected-card',
  'cf_stu_photo','cf_stu_photo_fallback','cf_stu_summary','cf_family_controls','cf_dues_kpis',
  'cf_invoices_box','cf_mode','cf_total_received','cf_payer','cf_ref','cf_bank_name','cf_other_desc',
  'cf_remarks','cf_ref_wrap','cf_bank_wrap','cf_cheque_wrap','cf_other_wrap','cf_chq_num',
  'cf_chq_date','cf_chq_dep_date','cf_advance_wrap','cf_advance_amount_display','cf_advance_student',
  'cf_manual_verified','cf_preview_btn','cf_confirm_btn','cf_reconcile_btn','cf-preview-box',
  'cl_date','pr_from','pr_to','cq_date','gen_due','bp_due','hist-tbody','rct-tbody'
].forEach(id => makeEl(id));
els.get('cf_mode').value = 'CASH';
els.get('cf_manual_verified').checked = false; // MUST start unchecked!

const calls = [];
let forceOffline = false;
let networkErrorOnPay = false;
const pdfOps = { texts: [], tables: [], saved: [] };

const windowObj = {
    document: null,
    performance: { getEntriesByType: () => [] },
    addEventListener: () => {},
    crypto: { randomUUID: () => '12345678-1234-4123-8123-1234567890ab' },
    FEE_MGMT_CFG: {
        billCaps: { heads_write:true, structures_write:true, concessions_write:true, concessions_approve:true, assignments_write:true, invoices_generate:true, invoices_bulk:true, invoices_void:true, reports_finance:true },
        payCaps: { collect:true, advance_utilize:true, refund_request:true, refund_approve:true, refund_complete:true, reversal_manage:true, cheque_collect:true, cheque_manage:true, reports_read:true, closings_submit:true, closings_approve:true, files_read:false },
        graceReadOnly: false,
        initialSection: 'collect',
        paymentModes: [{code:'CASH',label:'Cash'},{code:'UPI',label:'UPI'},{code:'CHEQUE',label:'Cheque'}],
    },
    jspdf: {
        jsPDF: function () {
            return {
                internal: { pageSize: { getWidth: () => 210, getHeight: () => 297 }, getNumberOfPages: () => 1 },
                setFontSize(){}, setTextColor(){}, setDrawColor(){}, line(){}, addImage(){}, setPage(){},
                text(t){ pdfOps.texts.push(String(t)); },
                autoTable(cfg){ pdfOps.tables.push(cfg); this.lastAutoTable = { finalY: 110 }; },
                save(f){ pdfOps.saved.push(f); },
            };
        }
    },
    XLSX: { utils: { aoa_to_sheet:()=>({}), book_new:()=>({}), book_append_sheet(){} }, writeFile(){} },
    safeDownloadPDF: async (doc, fn) => { pdfOps.saved.push(fn); },
};

const docObj = {
    readyState: 'complete',
    head: { appendChild(){}, removeChild(){} },
    body: { appendChild(){}, removeChild(){} },
    createElement: (tag) => makeEl('dyn-' + Math.random()),
    getElementById: (id) => els.get(id) || null,
    querySelector: () => null,
    querySelectorAll: (sel) => {
        if (sel === '.fee-section') return [makeEl('sec-collect')];
        if (sel === '.fee-nav-btn') return [];
        if (sel === '.cf-alloc-input') return Array.from(document._allocEls || []);
        if (sel === '.cf-inv-chk') return [];
        return [];
    },
    addEventListener: () => {},
};
windowObj.document = docObj;

global.window = windowObj;
global.document = docObj;
global.safeDownloadPDF = windowObj.safeDownloadPDF;
global.confirm = () => true;
global.alert = () => {};

global.fetch = async (url, opts) => {
    calls.push({ url: String(url), method: (opts && opts.method) || 'GET', body: opts && opts.body ? JSON.parse(opts.body) : null, headers: (opts && opts.headers) || {} });
    if (forceOffline) {
        return { ok: false, status: 503, json: async () => ({ success: false, error: { code: 'ERP_BACKEND_UNAVAILABLE', message: 'Offline' } }) };
    }
    if (String(url) === '/api/desktop/erp/payments' && (opts && opts.method === 'POST') && networkErrorOnPay) {
        throw new Error('Socket timeout');
    }
    if (String(url).startsWith('/api/desktop/erp/cache/master')) {
        return { ok: true, status: 200, json: async () => ({ success: true, data: { academic_sessions:[{id:'ay26', year_code:'2026-27', status:'ACTIVE'}], classes:[], sections:[], fee_heads:[], status:{stage1_ready:true, stage2_ready:true, counts:{students:3, guardians:1}} } }) };
    }
    if (String(url).startsWith('/api/desktop/erp/cache/search')) {
        return { ok: true, status: 200, json: async () => ({ success: true, data: { source:'CACHE', offline_mode:false, students:[{id:'stu1', student_code:'STU-1', admission_no:'ADM-1', full_name:'Aarav'}], guardian_groups:[{guardian_id:'grd1', full_name:'Ramesh', mobile:'9876543210', linked_students:[{student_id:'stu1', full_name:'Aarav', student_code:'STU-1', admission_no:'ADM-1'},{student_id:'stu2', full_name:'Diya', student_code:'STU-2', admission_no:'ADM-2'},{student_id:'stu3', full_name:'Kabir', student_code:'STU-3', admission_no:'ADM-3'}]}] } }) };
    }
    if (String(url).includes('/payments/guardians/grd1/outstanding')) {
        return { ok: true, status: 200, json: async () => ({ success: true, data: {
            guardian: { guardian_id: 'grd1', full_name: 'Ramesh', mobile: '9876543210' },
            family_payment_eligible: true,
            students: [
                { student_id:'stu1', student_code:'STU-1', admission_no:'ADM-1', student_name:'Aarav', student_status:'ACTIVE', summary:{total_outstanding:'2000.00', previous_session_outstanding:'1000.00'}, invoices:[
                    { invoice_id:'inv1', invoice_no:'INV-1', academic_year_code:'2025-26', is_previous_session:true, billing_period:'2025-12', due_date:'2025-12-10', total_amount:'1000.00', paid_amount:'0.00', remaining_amount:'1000.00', status:'OVERDUE', is_overdue:true, items:[{fee_head_name:'Tuition', net_amount:'1000.00'}] },
                    { invoice_id:'inv2', invoice_no:'INV-2', academic_year_code:'2026-27', is_previous_session:false, billing_period:new Date().toISOString().slice(0,7), due_date:'2026-12-10', total_amount:'1000.00', paid_amount:'0.00', remaining_amount:'1000.00', status:'ISSUED', is_overdue:false, items:[{fee_head_name:'Tuition', net_amount:'1000.00'}] },
                ]},
                { student_id:'stu2', student_code:'STU-2', admission_no:'ADM-2', student_name:'Diya', student_status:'ACTIVE', summary:{total_outstanding:'800.00', previous_session_outstanding:'0.00'}, invoices:[
                    { invoice_id:'inv3', invoice_no:'INV-3', academic_year_code:'2026-27', is_previous_session:false, billing_period:'2026-04', due_date:'2026-04-10', total_amount:'800.00', paid_amount:'0.00', remaining_amount:'800.00', status:'ISSUED', is_overdue:false }
                ]},
                { student_id:'stu3', student_code:'STU-3', admission_no:'ADM-3', student_name:'Kabir', student_status:'ACTIVE', summary:{total_outstanding:'500.00', previous_session_outstanding:'0.00'}, invoices:[
                    { invoice_id:'inv4', invoice_no:'INV-4', academic_year_code:'2026-27', is_previous_session:false, billing_period:'2026-04', due_date:'2026-04-10', total_amount:'500.00', paid_amount:'0.00', remaining_amount:'500.00', status:'ISSUED', is_overdue:false }
                ]},
            ]
        }}) };
    }
    if (String(url).includes('/advances') && (opts && opts.method || 'GET') === 'GET') {
        return { ok: true, status: 200, json: async () => ({ success: true, data: { available_advance_balance: '100.00', credits: [] } }) };
    }
    if (String(url).includes('/statement')) {
        return { ok: true, status: 200, json: async () => ({ success: true, data: { summary: { current_demand:'2000.00', total_collected:'500.00', total_outstanding:'2000.00', advance_credit:'100.00' }, invoices: [] } }) };
    }
    if (String(url).includes('/family')) {
        return { ok: true, status: 200, json: async () => ({ success: true, data: { guardian_groups:[{guardian:{guardian_id:'grd1', full_name:'Ramesh'}, family_payment_eligible:true, linked_students:[{student_id:'stu1'},{student_id:'stu2'},{student_id:'stu3'}]}] } }) };
    }
    if (String(url) === '/api/desktop/erp/payments/preview') {
        return { ok: true, status: 200, json: async () => ({ success: true, data: { preview_id:'prv-1', preview_hash:'hash-1234', total_received_amount:'3500.00', total_allocated_amount:'3300.00', advance_amount:'200.00', total_outstanding_before:'3300.00', projected_outstanding_after:'0.00' } }) };
    }
    if (String(url) === '/api/desktop/erp/payments' && opts && opts.method === 'POST') {
        return { ok: true, status: 201, json: async () => ({ success: true, data: { payment: { payment_no: 'PAY-1' }, receipt: { receipt_id: 'rcp-1', receipt_no: 'RCP-1' } } }) };
    }
    if (String(url) === '/api/desktop/erp/payments/cheques' && opts && opts.method === 'POST') {
        return { ok: true, status: 201, json: async () => ({ success: true, data: { payment: { payment_no: 'CHQ-PAY-1', status: 'PENDING' } } }) };
    }
    return { ok: true, status: 200, json: async () => ({ success: true, data: { summary: {}, payments: [], receipts: [], cheques: [], refunds: [], closings: [] } }) };
};

vm.runInThisContext(fs.readFileSync(MAIN_JS, 'utf8'), { filename: MAIN_JS });
vm.runInThisContext(fs.readFileSync(DOCS_JS, 'utf8'), { filename: DOCS_JS });
vm.runInThisContext(fs.readFileSync(FEE_JS, 'utf8'), { filename: FEE_JS });

(async () => {
    await window.FeeUI.initFeeManagement();
    // Manual confirmation checkbox starts UNCHECKED
    assert.strictEqual(els.get('cf_manual_verified').checked, false);

    // Search & load 3-sibling family via verified guardian grd1
    await window.FeeUI.runCollectSearch(false);
    await window.FeeUI.selectGuardianGroup('grd1');
    assert.strictEqual(window.FeeUI.state.collectStudents.length, 3);
    // Total outstanding across 3 siblings: 2000 + 800 + 500 = 3300.00
    assert.strictEqual(els.get('cf_total_received').value, '3300.00');

    // Quick select Previous Dues Only -> inv1 (1000.00 prev session) + inv3 & inv4 (2026-04 < current month? depends on date, at least inv1 is included!)
    window.FeeUI.quickSelectFees('PREV_DUES');
    assert(parseFloat(els.get('cf_total_received').value) >= 1000);

    // Quick select Current Month Only
    window.FeeUI.quickSelectFees('CURR_MONTH');
    assert.strictEqual(window.FeeUI.state.allocMap['inv2'], '1000.00');
    assert.strictEqual(window.FeeUI.state.allocMap['inv1'], '0.00');

    // All Outstanding + 200 excess advance -> requires advance_student_id
    window.FeeUI.quickSelectFees('ALL');
    els.get('cf_total_received').value = '3500.00';
    els.get('cf_advance_student').value = '';
    await window.FeeUI.previewManualPayment();
    // Blocked because advance recipient student not selected!
    assert.strictEqual(window.FeeUI.state.preview, null);

    // Pick Kabir (stu3) as advance recipient -> Family Preview succeeds across 3 siblings!
    els.get('cf_advance_student').value = 'stu3';
    await window.FeeUI.previewManualPayment();
    assert(window.FeeUI.state.preview !== null, 'Expected preview, alert was: ' + els.get('fee-alert').textContent);
    const prevCall = calls.filter(c => c.url === '/api/desktop/erp/payments/preview').pop();
    assert.strictEqual(prevCall.body.is_family_payment, true);
    assert.strictEqual(prevCall.body.payer_guardian_id, 'grd1');
    assert.strictEqual(prevCall.body.advance_amount, '200.00');
    assert.strictEqual(prevCall.body.advance_student_id, 'stu3');
    assert.strictEqual(prevCall.body.allocations.length, 4);

    // Stale preview invalidation when amount changes
    window.FeeUI.invalidatePaymentPreview();
    assert.strictEqual(window.FeeUI.state.preview, null);

    // Re-preview & test ambiguous network failure (NO auto retry; shows Check Transaction Status)
    await window.FeeUI.previewManualPayment();
    els.get('cf_manual_verified').checked = true;
    networkErrorOnPay = true;
    await window.FeeUI.confirmManualPayment();
    const payPosts = calls.filter(c => c.url === '/api/desktop/erp/payments' && c.method === 'POST');
    assert.strictEqual(payPosts.length, 1); // Never auto-retried!
    assert.deepStrictEqual(Object.keys(payPosts[0].body).sort(), ['confirmed_received', 'idempotency_key', 'preview_hash', 'preview_id']);

    // Network resumes -> reconcile status check clears offline banner, then retry with SAME Idempotency-Key succeeds & unchecks box!
    networkErrorOnPay = false;
    await window.FeeUI.reconcilePaymentStatus();
    assert.strictEqual(els.get('cf_confirm_btn').disabled, false);
    await window.FeeUI.confirmManualPayment();
    const payPosts2 = calls.filter(c => c.url === '/api/desktop/erp/payments' && c.method === 'POST');
    assert.strictEqual(payPosts2.length, 2);
    assert.strictEqual(payPosts2[0].body.idempotency_key, payPosts2[1].body.idempotency_key);
    assert.strictEqual(els.get('cf_manual_verified').checked, false);

    // Unchecking 2 siblings leaving 1 sibling switches cleanly to INDIVIDUAL preview (no is_family_payment)
    window.FeeUI.toggleSiblingCheck('stu2', false);
    window.FeeUI.toggleSiblingCheck('stu3', false);
    window.FeeUI.quickSelectFees('ALL');
    els.get('cf_total_received').value = '2000.00';
    await window.FeeUI.previewManualPayment();
    const singleCall = calls.filter(c => c.url === '/api/desktop/erp/payments/preview').pop();
    assert.strictEqual(singleCall.body.is_family_payment, undefined);
    assert.strictEqual(singleCall.body.student_id, 'stu1');

    // CHEQUE mode routes to pending cheques API with allocations!
    els.get('cf_mode').value = 'CHEQUE';
    window.FeeUI.onPaymentModeChange();
    els.get('cf_chq_num').value = 'CHQ9876';
    els.get('cf_bank_name').value = 'State Bank of India';
    els.get('cf_chq_date').value = '2026-12-10';
    await window.FeeUI.previewManualPayment();
    assert.strictEqual(window.FeeUI.state.preview.isCheque, true);
    els.get('cf_manual_verified').checked = true;
    await window.FeeUI.confirmManualPayment();
    const cqPost = calls.filter(c => c.url === '/api/desktop/erp/payments/cheques' && c.method === 'POST').pop();
    assert.strictEqual(cqPost.body.cheque_number, 'CHQ9876');
    assert.strictEqual(cqPost.body.allocations.length, 2);

    // Offline disables confirmation button!
    forceOffline = true;
    await window.FeeUI.runCollectSearch(true);
    assert.strictEqual(els.get('cf_confirm_btn').disabled, true);
    assert.strictEqual(els.get('fee-offline-banner').style.display, 'block');

    // Combined family receipt PDF includes Guardian, all sibling details, fee heads, cashier & watermark
    await window.ErpDocs.exportReceiptPDF({
        document_metadata: { copy_label: 'ORIGINAL', is_reprint_request: false },
        school: { school_name: 'IndicPro Test School', has_historical_branding_snapshot: true, branding: { show_logo: false } },
        collected_by: { actor_name: 'Sunita Cashier', actor_code: 'CSH-01' },
        receipt: {
            receipt_no: 'RCP-FAM-101', payment_no: 'PAY-FAM-101', issued_at: '2026-12-10',
            payment_mode: 'UPI', status: 'ACTIVE', payer_name: 'Ramesh',
            total_received_amount: '3500.00', allocated_amount: '3300.00', newly_collected_advance_amount: '200.00',
            guardian: { guardian_id: 'grd1', full_name: 'Ramesh Sharma' },
            reference_summary: { instrument_ref: 'UTR123456' },
            family_students: [
                { student_name: 'Aarav', admission_no: 'ADM-1', current_class: 'Class 1', current_section: 'A', current_academic_session: '2026-27', outstanding_before: '2000.00', allocated_total: '2000.00', advance_amount: '0.00', remaining_outstanding: '0.00' },
                { student_name: 'Diya', admission_no: 'ADM-2', current_class: 'Class 2', current_section: 'B', current_academic_session: '2026-27', outstanding_before: '800.00', allocated_total: '800.00', advance_amount: '0.00', remaining_outstanding: '0.00' },
            ],
            allocations: [
                { student_name: 'Aarav', invoice_no: 'INV-1', billing_period: '2025-12', academic_year_code: '2025-26', remaining_before: '1000.00', allocated_amount: '1000.00', remaining_after: '0.00', fee_particulars: [{ fee_head_name: 'Tuition Fee', net_amount: '1000.00' }] },
            ],
            status_presentation: {},
        },
        current_status: {},
    });
    assert(pdfOps.texts.some(t => t.includes('Ramesh Sharma')));
    assert(pdfOps.texts.some(t => t.includes('Sunita Cashier')));
    assert(pdfOps.tables.length >= 2);
    assert.strictEqual(pdfOps.saved[0], 'RCP-FAM-101.pdf');

    console.log('STEP14_4G_JS_VM_OK');
})();
"""
    script_body = (
        f"const MAIN_JS = {json.dumps(main_js)};\n"
        f"const DOCS_JS = {json.dumps(docs_js)};\n"
        f"const FEE_JS = {json.dumps(fee_js)};\n"
        + harness
    )
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
        tf.write(script_body)
        tf_path = tf.name
    try:
        proc = subprocess.run([node, tf_path], capture_output=True, text=True, timeout=30)
        assert proc.returncode == 0, f"Node VM failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
        assert "STEP14_4G_JS_VM_OK" in proc.stdout
    finally:
        os.unlink(tf_path)


def test_step14_4g1_background_preload_generation_race_and_invalidation(client):
    """Ensure background Stage 2 worker cannot repopulate after logout/switch/invalidation,
    and verify cache invalidation across admission, student update, guardian link, promotion, and fee structures."""
    import threading
    import time

    scope = (SCHOOL_A, USER_ADMIN, "TEACHER_ADMIN")
    _set_sess(client, school_id=SCHOOL_A, user_id=USER_ADMIN, role="TEACHER_ADMIN")

    entered_fetch = threading.Event()
    release_fetch = threading.Event()

    def slow_background_get(url, **kw):
        if url.endswith("/students"):
            entered_fetch.set()
            release_fetch.wait(timeout=3.0)
            return _ok_resp({"students": [{"id": "stale-1", "student_code": "STALE-1", "full_name": "Stale Student"}]})
        return _ok_resp({"guardians": [], "links": [], "sessions": []})

    with patch("requests.get", side_effect=slow_background_get):
        ERPCentralCache.preload_directory_background(
            erp_client,
            school_id=SCHOOL_A,
            user_id=USER_ADMIN,
            role="TEACHER_ADMIN",
            token="jwt-race",
            access=_make_access(),
            role_perms=frozenset({"students:read", "students:guardians:read", "fees:structures:read"}),
            force=True,
        )
        assert entered_fetch.wait(timeout=2.0), "Background preload thread did not start fetch"
        # Simulate user logout / permission revocation / invalidation WHILE HTTP fetch is in flight
        ERPCentralCache.clear_scope(scope)
        release_fetch.set()
        # Wait briefly for daemon worker to finish and observe generation mismatch
        deadline = time.time() + 2.0
        while time.time() < deadline:
            st = ERPCentralCache.get_status(scope)
            if not st.get("preload_in_progress"):
                break
            time.sleep(0.02)

    st_after = ERPCentralCache.get_status(scope)
    assert st_after["active"] is False
    assert st_after["stage2_ready"] is False
    assert scope not in ERPCentralCache._buckets

    # Verify same generation protection against clear_school_or_user (role/permission revocation)
    entered_fetch.clear()
    release_fetch.clear()
    with patch("requests.get", side_effect=slow_background_get):
        ERPCentralCache.preload_directory_background(
            erp_client,
            school_id=SCHOOL_A,
            user_id=USER_ADMIN,
            role="TEACHER_ADMIN",
            token="jwt-race-2",
            access=_make_access(),
            role_perms=frozenset({"students:read", "students:guardians:read", "fees:structures:read"}),
            force=True,
        )
        assert entered_fetch.wait(timeout=2.0)
        ERPCentralCache.clear_school_or_user(school_id=SCHOOL_A, user_id=USER_ADMIN)
        release_fetch.set()
        deadline = time.time() + 2.0
        while time.time() < deadline:
            if not ERPCentralCache.get_status(scope).get("preload_in_progress"):
                break
            time.sleep(0.02)
    assert ERPCentralCache.get_status(scope)["active"] is False
    assert scope not in ERPCentralCache._buckets

    # Now verify mutation invalidation across admissions, student PATCH, guardian links, promotion, fee structures
    stu_uuid = "55555555-5555-4555-8555-555555555555"
    app_uuid = "66666666-6666-4666-8666-666666666666"
    fs_uuid = "77777777-7777-4777-8777-777777777777"

    def _seed_fresh():
        bucket = ERPCentralCache._get_or_create_bucket(scope)
        bucket["academic_sessions"] = [{"id": AY_2026}]
        bucket["students"] = [{"id": stu_uuid}]
        bucket["students_by_id"] = {stu_uuid: {"id": stu_uuid}}
        bucket["guardians_by_id"] = {GRD_1: {"id": GRD_1}}
        bucket["stage1_ready"] = True
        bucket["stage1_synced_at"] = 9999999999.0
        bucket["stage2_ready"] = True
        bucket["stage2_synced_at"] = 9999999999.0

    # 1) Admission conversion -> invalidates students + guardians
    _seed_fresh()
    with patch("requests.post", return_value=_ok_resp({"student": {"id": stu_uuid}}, 201)):
        r1 = client.post(f"/api/desktop/erp/admissions/applications/{app_uuid}/convert", json={"admission_no": "ADM-9"}, headers=CSRF_HDRS)
        assert r1.status_code == 201
    assert ERPCentralCache.is_stage2_fresh(scope) is False

    # 2) Student update PATCH -> invalidates students
    _seed_fresh()
    with patch("requests.patch", return_value=_ok_resp({"student": {"id": stu_uuid}})):
        r2 = client.patch(f"/api/desktop/erp/students/{stu_uuid}", json={"full_name": "Updated"}, headers=CSRF_HDRS)
        assert r2.status_code == 200
    assert ERPCentralCache.is_stage2_fresh(scope) is False

    # 3) Student guardian link POST -> invalidates students + guardians
    _seed_fresh()
    with patch("requests.post", return_value=_ok_resp({"link": {"id": "l1"}}, 201)):
        r3 = client.post(f"/api/desktop/erp/students/{stu_uuid}/guardians", json={"guardian_id": GRD_1, "relationship": "FATHER"}, headers=CSRF_HDRS)
        assert r3.status_code == 201
    assert ERPCentralCache.is_stage2_fresh(scope) is False

    # 4) Annual promotion execute POST -> invalidates students
    _seed_fresh()
    with patch("requests.post", return_value=_ok_resp({"promoted_count": 1})):
        r4 = client.post("/api/desktop/erp/students/promotion/execute", json={"preview_token": "tok"}, headers=CSRF_HDRS)
        assert r4.status_code == 200
    assert ERPCentralCache.is_stage2_fresh(scope) is False

    # 5) Fee structure finalize POST -> invalidates fee_config (stage1 + stage2)
    _seed_fresh()
    with patch("requests.post", return_value=_ok_resp({"fee_structure": {"id": fs_uuid, "status": "FINALIZED"}})):
        r5 = client.post(f"/api/desktop/erp/billing/fee-structures/{fs_uuid}/finalize", json={}, headers=CSRF_HDRS)
        assert r5.status_code == 200
    assert ERPCentralCache.is_stage1_fresh(scope) is False


def test_step14_4g1_cashier_permissions_admissions_cache_and_exe_spec(client):
    """Verify Cashier search/guardian-mobile/family permissions, blocked photo access without files:read,
    Admissions & Student Records cache reuse, and AttendanceSystem.spec packaging."""
    _set_sess(client, school_id=SCHOOL_A, user_id=USER_CASHIER, role="CASHIER")
    # Cashier ERP session has STUDENTS + GUARDIANS + PAYMENTS read, NOT files:read
    with patch("requests.get") as m_get:
        m_get.side_effect = lambda url, **kw: (
            _ok_resp({"students": [{"id": "s1", "student_code": "STU-1", "full_name": "Aarav", "photo_file_id": "file-1"}]})
            if url.endswith("/students")
            else (
                _ok_resp({"guardians": [{"id": GRD_1, "full_name": "Ramesh", "mobile": "9876543210"}]})
                if url.endswith("/guardians")
                else (
                    _ok_resp({"links": [{"guardian_id": GRD_1, "student_id": "s1", "relationship": "FATHER"}]})
                    if url.endswith("/guardians/links")
                    else _ok_resp({"sessions": [{"id": AY_2026, "name": "2026-27", "status": "ACTIVE"}]})
                )
            )
        )
        # Search by guardian mobile (+91 normalized)
        res_mob = client.get("/api/desktop/erp/cache/search?q=%2B91%2098765-43210")
        assert res_mob.status_code == 200
        data_mob = res_mob.get_json()["data"]
        assert len(data_mob["guardian_groups"]) == 1
        assert len(data_mob["students"]) == 1
        # Cashier lacks files:read -> cached photo_download_url must NOT be emitted
        assert "photo_download_url" not in data_mob["students"][0]

    # Direct authorized file download proxy must reject CASHIER with 403
    valid_file_uuid = "ffffffff-ffff-4fff-8fff-ffffffffffff"
    r_file = client.get(f"/api/desktop/erp/files/{valid_file_uuid}/download")
    assert r_file.status_code == 403

    # Teacher Admin: Admissions & Student Records (/erp/students) reuses ErpCentralCache
    _set_sess(client, school_id=SCHOOL_A, user_id=USER_ADMIN, role="TEACHER_ADMIN")
    with patch("desktop_app.erp_routes.erp_client.fetch_readiness", return_value={"ready": True, "applied_migrations": 21}):
        students_html = client.get("/erp/students").get_data(as_text=True)
        assert "ErpCentralCache" in students_html

    # Verify root AttendanceSystem.spec bundles all new modules, templates and JS
    spec_path = os.path.join(ROOT_DIR, "AttendanceSystem.spec")
    with open(spec_path, "r", encoding="utf-8") as fh:
        spec_src = fh.read()
    for required_token in (
        "'desktop_app', 'templates'",
        "'desktop_app', 'static'",
        "'desktop_app.erp_client'",
        "'desktop_app.erp_routes'",
        "'desktop_app.erp_cache'",
        "'desktop_app.image_utils'",
    ):
        assert required_token in spec_src
    assert os.path.isfile(os.path.join(ROOT_DIR, "desktop_app", "templates", "_erp_fee_management.html"))
    assert os.path.isfile(os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_fee_management.js"))


def test_step14_4g1_js_guided_class_fee_setup_workflow():
    """Execute first-time guided class-wise fee setup preview and save+finalize in Node VM."""
    node = _find_node()
    if not node:
        pytest.skip("Node.js not available for JS execution verification")

    main_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "main.js")
    docs_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_documents.js")
    fee_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_fee_management.js")

    harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const els = new Map();
function makeEl(id) {
    if (!els.has(id)) {
        els.set(id, {
            id, value: '', checked: false, disabled: false, textContent: '', innerHTML: '',
            style: {}, dataset: {},
            classList: { _s: new Set(), add(c){this._s.add(c);}, remove(c){this._s.delete(c);}, contains(c){return this._s.has(c);} },
            setAttribute(){}, removeAttribute(){}, appendChild(){}, remove(){},
        });
    }
    return els.get(id);
}
[
  'fee-alert','fee-offline-banner','fee-offline-detail','fee-cache-badge',
  'wiz_ay','wiz_cls','wiz_name','wiz_presets_body','wiz-preview-box',
  'cf_mode','cf_manual_verified','cf_ref_wrap','cf_bank_wrap','cf_cheque_wrap','cf_other_wrap',
  'fh-list','fs-list','bp-list','gen_opt_heads','as_head','lfr_head'
].forEach(makeEl);
els.get('wiz_ay').value = 'ay-1';
els.get('wiz_cls').value = 'cls-1';
els.get('cf_mode').value = 'CASH';

const wizChks = [
    { checked: true, dataset: { idx: '0' } }, // ADMISSION
    { checked: true, dataset: { idx: '1' } }, // TUITION
];
const wizAmts = { '0': { value: '5000' }, '1': { value: '1500' } };
const wizDues = { '0': { value: '10' }, '1': { value: '10' } };
const wizOpts = { '0': { checked: false }, '1': { checked: false } };

const calls = [];
const windowObj = {
    document: null,
    performance: { getEntriesByType: () => [] },
    addEventListener: () => {},
    confirm: () => true,
    FEE_MGMT_CFG: {
        billCaps: { heads_write:true, structures_write:true, invoices_generate:true, reports_finance:true },
        payCaps: { collect:true, reports_read:true },
        graceReadOnly: false,
        initialSection: 'setup',
        paymentModes: [{code:'CASH',label:'Cash'}],
    },
    ErpCentralCache: {
        getMaster: async () => ({
            status: { stage1_ready: true, stage2_ready: true },
            academic_sessions: [{ id: 'ay-1', year_code: '2026-27', name: '2026-27', status: 'ACTIVE' }],
            classes: [{ id: 'cls-1', code: 'C1', name: 'Class 1' }],
            sections: [],
            fee_heads: [{ id: 'fh-adm', head_code: 'ADMISSION', name: 'Admission Fee', category: 'ADMISSION', frequency: 'ONE_TIME' }],
        }),
        getStatus: async () => ({ stage1_ready: true, stage2_ready: true }),
    },
};
const docObj = {
    readyState: 'complete',
    head: { appendChild(){}, removeChild(){} },
    body: { appendChild(){}, removeChild(){} },
    createElement: () => makeEl('d-' + Math.random()),
    getElementById: (id) => els.get(id) || null,
    querySelector: (sel) => {
        let m = sel.match(/^\.wiz-amt\[data-idx="(\d+)"\]$/); if (m) return wizAmts[m[1]];
        m = sel.match(/^\.wiz-due\[data-idx="(\d+)"\]$/); if (m) return wizDues[m[1]];
        m = sel.match(/^\.wiz-opt\[data-idx="(\d+)"\]$/); if (m) return wizOpts[m[1]];
        return null;
    },
    querySelectorAll: (sel) => {
        if (sel === '.wiz-chk') return wizChks;
        if (sel === '.fee-section') return [makeEl('sec-setup')];
        return [];
    },
    addEventListener: () => {},
};
windowObj.document = docObj;
global.window = windowObj;
global.document = docObj;
global.confirm = () => true;
global.fetch = async (url, opts) => {
    const method = (opts && opts.method) || 'GET';
    const body = opts && opts.body ? JSON.parse(opts.body) : null;
    calls.push({ url: String(url), method, body });
    if (String(url).startsWith('/api/desktop/erp/cache/master')) {
        return { ok: true, status: 200, json: async () => ({ success: true, data: {
            status: { stage1_ready: true, stage2_ready: true },
            academic_sessions: [{ id: 'ay-1', year_code: '2026-27', name: '2026-27', status: 'ACTIVE' }],
            classes: [{ id: 'cls-1', code: 'C1', name: 'Class 1' }],
            sections: [],
            fee_heads: [{ id: 'fh-adm', head_code: 'ADMISSION', name: 'Admission Fee', category: 'ADMISSION', frequency: 'ONE_TIME' }],
        } }) };
    }
    if (String(url).startsWith('/api/desktop/erp/billing/fee-heads') && method === 'GET') {
        return { ok: true, status: 200, json: async () => ({ success: true, data: { fee_heads: [{ id: 'fh-adm', head_code: 'ADMISSION', name: 'Admission Fee', category: 'ADMISSION', frequency: 'ONE_TIME' }] } }) };
    }
    if (String(url) === '/api/desktop/erp/billing/fee-heads' && method === 'POST') {
        return { ok: true, status: 201, json: async () => ({ success: true, data: { fee_head: { id: 'fh-tui', head_code: body.head_code, name: body.name } } }) };
    }
    if (String(url) === '/api/desktop/erp/billing/fee-structures' && method === 'POST') {
        return { ok: true, status: 201, json: async () => ({ success: true, data: { fee_structure: { id: 'fs-new-1', status: 'DRAFT' } } }) };
    }
    if (String(url) === '/api/desktop/erp/billing/fee-structures/fs-new-1/finalize' && method === 'POST') {
        return { ok: true, status: 200, json: async () => ({ success: true, data: { fee_structure: { id: 'fs-new-1', status: 'FINALIZED' } } }) };
    }
    return { ok: true, status: 200, json: async () => ({ success: true, data: { fee_heads: [], fee_structures: [], billing_periods: [], invoices: [], rules: [] } }) };
};

vm.runInThisContext(fs.readFileSync(MAIN_JS, 'utf8'), { filename: MAIN_JS });
vm.runInThisContext(fs.readFileSync(DOCS_JS, 'utf8'), { filename: DOCS_JS });
vm.runInThisContext(fs.readFileSync(FEE_JS, 'utf8'), { filename: FEE_JS });

(async () => {
    await window.FeeUI.initFeeManagement();
    await window.FeeUI.previewGuidedSetup();
    const previewHtml = els.get('wiz-preview-box').innerHTML;
    assert(previewHtml.includes('Total INR 6500.00'), 'Preview should total 5000+1500=6500.00, got: ' + previewHtml);

    await window.FeeUI.saveGuidedSetup(true);
    // Should create ONLY missing TUITION head (reusing existing ADMISSION fh-adm), then create fee-structure, then finalize!
    const headPosts = calls.filter(c => c.url === '/api/desktop/erp/billing/fee-heads' && c.method === 'POST');
    assert.strictEqual(headPosts.length, 1);
    assert.strictEqual(headPosts[0].body.head_code, 'TUITION');
    const fsPost = calls.find(c => c.url === '/api/desktop/erp/billing/fee-structures' && c.method === 'POST');
    assert(fsPost, 'Expected POST fee-structures');
    assert.strictEqual(fsPost.body.academic_year_id, 'ay-1');
    assert.strictEqual(fsPost.body.class_id, 'cls-1');
    assert.strictEqual(fsPost.body.items.length, 2);
    const finPost = calls.find(c => c.url === '/api/desktop/erp/billing/fee-structures/fs-new-1/finalize' && c.method === 'POST');
    assert(finPost, 'Expected POST finalize');
    console.log('STEP14_4G1_GUIDED_SETUP_OK');
})();
"""
    script_body = (
        f"const MAIN_JS = {json.dumps(main_js)};\n"
        f"const DOCS_JS = {json.dumps(docs_js)};\n"
        f"const FEE_JS = {json.dumps(fee_js)};\n"
        + harness
    )
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
        tf.write(script_body)
        tf_path = tf.name
    try:
        proc = subprocess.run([node, tf_path], capture_output=True, text=True, timeout=30)
        assert proc.returncode == 0, f"Node VM failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
        assert "STEP14_4G1_GUIDED_SETUP_OK" in proc.stdout
    finally:
        os.unlink(tf_path)
