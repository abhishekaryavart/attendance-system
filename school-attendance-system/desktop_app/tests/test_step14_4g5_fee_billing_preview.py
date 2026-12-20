"""Step 14.4G.5 desktop verification: Student picker fallback, policy setup, dates, and detailed preview."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from unittest.mock import patch

import pytest

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from desktop_app.erp_cache import ERPCentralCache  # noqa: E402
from desktop_app.main import app as desktop_app  # noqa: E402

SCHOOL_A = "11111111-1111-4111-8111-111111111111"
USER_ADMIN = "22222222-2222-4222-8222-222222222221"


class _FakeResp:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload
        self.headers = {"Content-Type": "application/json"}

    def json(self):
        return self._payload


def _ok(data: dict, status_code: int = 200) -> _FakeResp:
    return _FakeResp(status_code, {"success": True, "data": data, "message": "OK"})


def _seed_admin(client):
    with client.session_transaction() as sess:
        sess["admin_jwt"] = "legacy-jwt-1"
        sess["erp_jwt"] = "erp-jwt-1"
        sess["erp_exp"] = 9999999999.0
        sess["erp_state"] = "READY"
        sess["role"] = "TEACHER_ADMIN"
        sess["school_id"] = SCHOOL_A
        sess["erp_identity"] = {"user_id": USER_ADMIN, "role": "TEACHER_ADMIN", "school_id": SCHOOL_A}
        sess["admin_user"] = {"id": USER_ADMIN, "username": "adm", "full_name": "Admin", "role": "TEACHER_ADMIN"}
        sess["_desktop_csrf_token"] = "csrf-4g5"
        sess["erp_access"] = {
            "school_id": SCHOOL_A,
            "subscriptions": {"ATTENDANCE": {"is_valid": True}, "ERP": {"is_valid": True, "effective_status": "ACTIVE"}},
            "modules": {
                "SCHOOL": {"effective_enabled": True, "subscription_scope": "SHARED", "domain_availability": {"ERP": True}},
                "BILLING": {"effective_enabled": True, "subscription_scope": "ERP"},
                "PAYMENTS": {"effective_enabled": True, "subscription_scope": "ERP"},
                "STUDENTS": {"effective_enabled": True, "subscription_scope": "ERP"},
            },
        }
        sess["erp_access_fetched_at"] = 9999999999.0


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setenv("INDICPRO_ERP_API_URL", "http://127.0.0.1:15001")
    ERPCentralCache.clear_scope()
    yield
    ERPCentralCache.clear_scope()


def test_billing_page_renders_policy_form_issue_date_and_student_badge():
    client = desktop_app.test_client()
    _seed_admin(client)
    with patch("desktop_app.erp_client.requests.Session.request", return_value=_ok({"status": "ready", "applied_migrations": 19})):
        resp = client.get("/erp/billing")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'id="pol_form"' in html
    assert 'id="pol_mid_session"' in html
    assert 'id="gen_issue"' in html
    assert 'id="gen_due"' in html
    assert 'id="gen_date_hint"' in html
    assert 'id="gen_stu_selected_badge"' in html
    assert 'FeeUI.onGenStudentSearchInput()' in html


def test_js_student_picker_cache_plus_api_fallback_dates_and_2700_preview():
    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not available in PATH")

    js_path = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_fee_management.js")
    harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

function makeEl(id, extra = {}) {
    return Object.assign({
        id,
        value: '',
        innerHTML: '',
        textContent: '',
        style: {},
        checked: false,
        disabled: false,
        readOnly: false,
        options: [],
        selectedIndex: 0,
        dataset: {},
        classList: { add() {}, remove() {} },
    }, extra);
}

const elements = {};
for (const id of [
    'bp_ay', 'bp_type', 'bp_month', 'bp_year', 'bp_month_wrap', 'bp_year_wrap',
    'bp_code', 'bp_name', 'bp_start', 'bp_end', 'bp_due', 'bp_bounds_hint', 'bp_submit_btn', 'bp-list',
    'pol_status_badge', 'pol_mid_session', 'pol_rounding', 'pol_grace', 'pol_save_btn',
    'gen_ay', 'gen_period', 'gen_issue', 'gen_due', 'gen_date_hint', 'gen_mode',
    'gen_stu_id', 'gen_stu_search', 'gen_picker_drop', 'gen_stu_selected_badge', 'gen_cls',
    'wiz_ay', 'wiz_cls', 'wiz_name', 'as_ay', 'co_ay', 'cf_filter_ay', 'inv_ay', 'due_ay',
    'as_head', 'lfr_head', 'fh-list', 'fs-list', 'fee-alert', 'gen_confirm_btn', 'gen-preview-box'
]) {
    elements[id] = makeEl(id);
}
elements.bp_type.value = 'MONTHLY';
elements.gen_mode.value = 'single';
elements.pol_mid_session.value = 'FULL_PERIOD';
elements.pol_rounding.value = 'HALF_UP';
elements.pol_grace.value = '0';

function syncOpts(el) {
    const matches = [...el.innerHTML.matchAll(/<option value="([^"]*)"(?:\s+data-bp-id="([^"]*)")?(?:\s+data-due-date="([^"]*)")?[^>]*>/g)];
    el.options = matches.map((m) => ({ value: m[1], dataset: { bpId: m[2] || '', dueDate: m[3] || '' } }));
    const selMatch = el.innerHTML.match(/<option value="([^"]*)"[^>]*selected/);
    if (selMatch) el.value = selMatch[1];
    else if (el.options.length && !el.options.some((o) => o.value === el.value)) el.value = el.options[0].value;
    el.selectedIndex = Math.max(0, el.options.findIndex((o) => o.value === el.value));
}

for (const id of ['bp_ay', 'bp_year', 'gen_ay', 'gen_period']) {
    let store = '';
    Object.defineProperty(elements[id], 'innerHTML', {
        get() { return store; },
        set(v) { store = String(v || ''); syncOpts(elements[id]); },
    });
}
Object.defineProperty(elements.gen_period, 'value', {
    get() { return this._val || ''; },
    set(v) { this._val = String(v || ''); this.selectedIndex = Math.max(0, this.options.findIndex((o) => o.value === this._val)); },
});

const STU_UUID = '55555555-5555-4555-8555-555555555501';
const fetchLog = [];
let cacheEmpty = true;

const sandbox = {
    console, Date, Math, Number, String, Array, Set, JSON, URLSearchParams,
    setTimeout: () => 0,
    window: {
        ERP_FEE_CONFIG: { initialSection: 'setup', billCaps: { structures_write: true, policies_write: true }, payCaps: {} },
        ErpCentralCache: {
            async getMaster() {
                return {
                    status: { stage1_ready: true, stage2_ready: true },
                    academic_sessions: [
                        { id: 'ay-26', year_code: '2026-27', name: '2026-27', status: 'ACTIVE', start_date: '2026-04-01', end_date: '2027-03-31' },
                    ],
                    classes: [{ id: 'cls-1', code: 'CLASS1', name: 'CLASS1' }],
                    sections: [],
                    fee_heads: [],
                    billing_periods: [
                        { id: 'bp-dec', academic_year_id: 'ay-26', academic_year_code: '2026-27', period_code: '2026-12', name: 'December 2026', period_type: 'MONTHLY', start_date: '2026-12-01', end_date: '2026-12-31', due_date: '2026-12-10', is_active: true },
                    ],
                };
            },
            async getStatus() { return { stage2_ready: true }; },
            async search({ q }) {
                if (cacheEmpty) return { source: 'CACHE', students: [], guardian_groups: [] };
                return { source: 'CACHE', students: [{ id: STU_UUID, student_code: 'ES5-1002-S-0001', admission_no: 'ADM-01', full_name: 'Aarav Sharma', current_enrollment: { class_code: 'CLASS1', class_name: 'CLASS1' } }] };
            },
        },
        showToast() {},
    },
    document: {
        addEventListener(ev, fn) { if (ev === 'DOMContentLoaded') this._ready = fn; },
        getElementById(id) { return elements[id] || null; },
        querySelectorAll() { return []; },
        querySelector() { return null; },
    },
    fetch: async (url, opts = {}) => {
        const body = opts.body ? JSON.parse(opts.body) : null;
        fetchLog.push({ url, method: opts.method || 'GET', body });
        if (url.startsWith('/api/desktop/erp/students?')) {
            return {
                ok: true,
                status: 200,
                async json() {
                    return {
                        success: true,
                        data: {
                            students: [{ id: STU_UUID, student_code: 'ES5-1002-S-0001', admission_no: 'ADM-01', full_name: 'Aarav Sharma', current_enrollment: { class_code: 'CLASS1', class_name: 'CLASS1' } }],
                        },
                    };
                },
            };
        }
        if (url.endsWith('/api/desktop/erp/billing/policy') && (opts.method || 'GET') === 'GET') {
            return { ok: true, status: 200, async json() { return { success: true, data: { policy: { mid_session_policy: 'FULL_PERIOD', rounding_mode: 'HALF_UP', default_grace_days: 0 } } }; } };
        }
        if (url.endsWith('/api/desktop/erp/billing/billing-periods')) {
            return { ok: true, status: 200, async json() { return { success: true, data: { billing_periods: [{ id: 'bp-dec', academic_year_id: 'ay-26', academic_year_code: '2026-27', period_code: '2026-12', name: 'December 2026', period_type: 'MONTHLY', start_date: '2026-12-01', end_date: '2026-12-31', due_date: '2026-12-10', is_active: true }] } }; } };
        }
        if (url.endsWith('/api/desktop/erp/billing/invoices/preview')) {
            return {
                ok: true,
                status: 200,
                async json() {
                    return {
                        success: true,
                        data: {
                            preview_id: 'prev-1',
                            preview_hash: 'hash-1',
                            candidate_count: 1,
                            skipped_count: 0,
                            candidates: [{
                                student_id: STU_UUID,
                                student_code: 'ES5-1002-S-0001',
                                student_name: 'Aarav Sharma',
                                academic_year_code: '2026-27',
                                class_code: 'CLASS1',
                                class_name: 'CLASS1',
                                billing_period: body.billing_period,
                                issue_date: body.issue_date,
                                due_date: body.due_date,
                                subtotal_amount: '2700.00',
                                discount_amount: '0.00',
                                total_amount: '2700.00',
                                previous_outstanding: '0.00',
                                available_advance: '500.00',
                                items: [
                                    { fee_head_code: 'ADMISSION', fee_head_name: 'Admission Fee', fee_frequency: 'ONE_TIME', unit_amount: '1500.00', discount_amount: '0.00', net_amount: '1500.00', is_one_time_charge: true },
                                    { fee_head_code: 'TUITION', fee_head_name: 'Monthly Tuition Fee', fee_frequency: 'MONTHLY', unit_amount: '1200.00', discount_amount: '0.00', net_amount: '1200.00', is_one_time_charge: false },
                                ],
                            }],
                            skipped: [],
                        },
                    };
                },
            };
        }
        return { ok: true, status: 200, async json() { return { success: true, data: { items: [], fee_heads: [], fee_structures: [], invoices: [], rules: [] } }; } };
    },
};
sandbox.window.window = sandbox.window;
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);

(async () => {
    const FeeUI = sandbox.window.FeeUI;
    await sandbox.document._ready();

    // 1. Period 2026-12 has due_date 2026-12-10 < today's issue_date (2026-12-16+); gen_due clamps >= gen_issue without backdating issue_date
    const today = elements.gen_issue.value;
    assert.ok(today >= '2026-12-16');
    assert.strictEqual(elements.gen_due.value, today);
    assert.ok(elements.gen_date_hint.textContent.includes('2026-12-10'));

    // 2. Central cache miss triggers /api/desktop/erp/students fallback and stores student in pickerStudentsById
    elements.gen_stu_search.value = 'ES5-1002-S-0001';
    await FeeUI.onGenStudentSearchInput();
    assert.strictEqual(elements.gen_stu_id.value, '');
    assert.ok(elements.gen_picker_drop.innerHTML.includes('Aarav Sharma'));
    assert.ok(fetchLog.some((c) => c.url.startsWith('/api/desktop/erp/students?')));

    // 3. Picking student populates UUID, search label & selected badge cleanly
    FeeUI.pickGenStudent(STU_UUID);
    assert.strictEqual(elements.gen_stu_id.value, STU_UUID);
    assert.ok(elements.gen_stu_search.value.includes('ES5-1002-S-0001'));
    assert.ok(elements.gen_stu_selected_badge.textContent.includes('ES5-1002-S-0001'));

    // 4. Typing exact student code directly without picking dropdown ALSO resolves UUID via fallback
    elements.gen_stu_id.value = '';
    elements.gen_stu_search.value = 'ES5-1002-S-0001';
    await FeeUI.previewInvoiceGen();
    assert.strictEqual(elements.gen_stu_id.value, STU_UUID);

    const prevCall = fetchLog.find((c) => c.url.endsWith('/invoices/preview'));
    assert.ok(prevCall, 'Expected POST /invoices/preview');
    assert.strictEqual(prevCall.body.student_id, STU_UUID);
    assert.strictEqual(prevCall.body.issue_date, today);
    assert.strictEqual(prevCall.body.due_date, today);
    assert.strictEqual(prevCall.body.billing_period, '2026-12');
    assert.strictEqual(prevCall.body.billing_period_id, 'bp-dec');

    // 5. Detailed preview box shows line items, 2700.00 total, and 500.00 advance note separately
    const html = elements['gen-preview-box'].innerHTML;
    assert.ok(html.includes('Admission Fee'));
    assert.ok(html.includes('Monthly Tuition Fee'));
    assert.ok(html.includes('1500.00'));
    assert.ok(html.includes('1200.00'));
    assert.ok(html.includes('INR 2700.00'));
    assert.ok(html.includes('INR 500.00'));
    assert.strictEqual(elements.gen_confirm_btn.style.display, 'inline-block');

    // 6. Manual due_date < issue_date blocked cleanly before POST
    const countBefore = fetchLog.filter((c) => c.url.endsWith('/invoices/preview')).length;
    elements.gen_due.value = '2026-12-01';
    await FeeUI.previewInvoiceGen();
    assert.strictEqual(fetchLog.filter((c) => c.url.endsWith('/invoices/preview')).length, countBefore);
    assert.ok(elements['gen-preview-box'].innerHTML.includes('cannot precede'));

    console.log('JS_STEP_14_4G5_OK');
})().catch((err) => { console.error(err); process.exit(1); });
"""
    proc = subprocess.run([node_exe, "-e", harness, js_path], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"Node harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "JS_STEP_14_4G5_OK" in proc.stdout
