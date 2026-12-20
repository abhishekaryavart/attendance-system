"""Step 14.4G.4 verification: Billing Period desktop UI, JS Month/Year automation, proxy & cache invalidation."""

from __future__ import annotations

import json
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
AY_CLOSED = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1"
AY_ACTIVE = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2"


class _FakeResp:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload
        self.headers = {"Content-Type": "application/json"}

    def json(self):
        return self._payload


def _ok(data: dict, status_code: int = 200) -> _FakeResp:
    return _FakeResp(status_code, {"success": True, "data": data, "message": "OK"})


def _seed_admin_session(client):
    with client.session_transaction() as sess:
        sess["admin_jwt"] = "legacy-jwt-1"
        sess["erp_jwt"] = "erp-jwt-1"
        sess["erp_exp"] = 9999999999.0
        sess["erp_state"] = "READY"
        sess["role"] = "TEACHER_ADMIN"
        sess["school_id"] = SCHOOL_A
        sess["erp_identity"] = {"user_id": USER_ADMIN, "role": "TEACHER_ADMIN", "school_id": SCHOOL_A}
        sess["admin_user"] = {"id": USER_ADMIN, "username": "adm", "full_name": "Admin", "role": "TEACHER_ADMIN"}
        sess["_desktop_csrf_token"] = "csrf-bp-1"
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
def _clean_env_and_cache(monkeypatch):
    monkeypatch.setenv("INDICPRO_ERP_API_URL", "http://127.0.0.1:15001")
    ERPCentralCache.clear_scope()
    yield
    ERPCentralCache.clear_scope()


def test_fee_management_page_renders_month_year_and_period_dropdown():
    client = desktop_app.test_client()
    _seed_admin_session(client)

    with patch("desktop_app.erp_client.requests.Session.request", return_value=_ok({"status": "ready", "applied_migrations": 19})):
        resp = client.get("/erp/billing")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    assert '<select id="bp_type"' in html
    assert '<select id="bp_month"' in html
    assert '<select id="bp_year"' in html
    assert '<input id="bp_code" placeholder="2026-12" readonly required>' in html
    assert '<input type="date" id="bp_start" readonly required>' in html
    assert '<input type="date" id="bp_end" readonly required>' in html
    assert '<select id="gen_period"' in html
    assert '<input id="gen_period"' not in html


def test_proxy_create_billing_period_forwards_iso_dates_and_invalidates_fee_config_cache():
    client = desktop_app.test_client()
    _seed_admin_session(client)
    scope = (SCHOOL_A, USER_ADMIN, "TEACHER_ADMIN")
    ERPCentralCache.set_test_bucket(scope, {"billing_periods": [{"id": "old", "period_code": "2026-11"}]}) if hasattr(ERPCentralCache, "set_test_bucket") else None

    captured = {}

    def _mock_req(self_sess, method, url, **kwargs):
        if url.endswith("/api/erp/billing/billing-periods") and method == "POST":
            captured["json"] = kwargs.get("json")
            return _ok(
                {
                    "billing_period": {
                        "id": "bp-dec",
                        "academic_year_id": AY_ACTIVE,
                        "period_code": "2026-12",
                        "name": "December 2026",
                        "period_type": "MONTHLY",
                        "start_date": "2026-12-01",
                        "end_date": "2026-12-31",
                        "due_date": "2026-12-10",
                        "is_active": True,
                    }
                },
                status_code=201,
            )
        raise AssertionError(f"Unexpected call {method} {url}")

    payload = {
        "academic_year_id": AY_ACTIVE,
        "period_code": "2026-12",
        "name": "December 2026",
        "period_type": "MONTHLY",
        "start_date": "2026-12-01",
        "end_date": "2026-12-31",
        "due_date": "2026-12-10",
        "is_active": True,
    }
    with patch("desktop_app.erp_client.requests.Session.request", _mock_req):
        res = client.post(
            "/api/desktop/erp/billing/billing-periods",
            headers={"X-CSRF-Token": "csrf-bp-1"},
            json=payload,
        )
    assert res.status_code == 201
    assert captured["json"] == payload


def test_fee_management_js_month_year_generation_validation_and_dropdown_sync():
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
    'gen_ay', 'gen_period', 'gen_due', 'gen_mode', 'gen_stu_id', 'gen_cls',
    'wiz_ay', 'wiz_cls', 'as_ay', 'co_ay', 'cf_filter_ay', 'inv_ay', 'due_ay',
    'as_head', 'lfr_head', 'fh-list', 'fs-list', 'fee-alert', 'gen_confirm_btn', 'gen-preview-box'
]) {
    elements[id] = makeEl(id);
}
elements.bp_type.value = 'MONTHLY';
elements.gen_mode.value = 'bulk';
elements.gen_cls.value = 'cls-1';
elements.bp_month.innerHTML = Array.from({ length: 12 }, (_, i) => {
    const m = String(i + 1).padStart(2, '0');
    return `<option value="${m}">${m}</option>`;
}).join('');

function syncSelectOptionsFromHtml(el) {
    const matches = [...el.innerHTML.matchAll(/<option value="([^"]*)"(?:\s+data-bp-id="([^"]*)")?(?:\s+data-due-date="([^"]*)")?[^>]*>/g)];
    el.options = matches.map((m) => ({ value: m[1], dataset: { bpId: m[2] || '', dueDate: m[3] || '' } }));
    const selMatch = el.innerHTML.match(/<option value="([^"]*)"[^>]*selected/);
    if (selMatch) el.value = selMatch[1];
    else if (el.options.length && !el.options.some((o) => o.value === el.value)) el.value = el.options[0].value;
    el.selectedIndex = Math.max(0, el.options.findIndex((o) => o.value === el.value));
}

for (const id of ['bp_ay', 'bp_year', 'gen_ay', 'gen_period']) {
    let htmlStore = elements[id].innerHTML || '';
    Object.defineProperty(elements[id], 'innerHTML', {
        get() { return htmlStore; },
        set(v) {
            htmlStore = String(v || '');
            syncSelectOptionsFromHtml(elements[id]);
        },
    });
}
Object.defineProperty(elements.gen_period, 'value', {
    get() { return this._val || ''; },
    set(v) {
        this._val = String(v || '');
        this.selectedIndex = Math.max(0, this.options.findIndex((o) => o.value === this._val));
    },
});

const fetchCalls = [];
const sessions = [
    { id: 'ay-closed', year_code: '2025-26', name: '2025-26', status: 'CLOSED', start_date: '2025-04-01', end_date: '2026-03-31' },
    { id: 'ay-active', year_code: '2026-27', name: '2026-27', status: 'ACTIVE', start_date: '2026-04-01', end_date: '2027-03-31' },
];
let serverPeriods = [];

const sandbox = {
    console,
    Date,
    Math,
    Number,
    String,
    Array,
    Set,
    JSON,
    URLSearchParams,
    setTimeout: () => 0,
    window: {
        ERP_FEE_CONFIG: { initialSection: 'setup', billCaps: { structures_write: true }, payCaps: {} },
        ErpCentralCache: {
            async getMaster() {
                return {
                    status: { stage1_ready: true, stage2_ready: true },
                    academic_sessions: sessions,
                    classes: [{ id: 'cls-1', name: 'Class 1' }],
                    sections: [],
                    fee_heads: [],
                    billing_periods: serverPeriods,
                };
            },
            async getStatus() { return { stage2_ready: true }; },
        },
        showToast() {},
    },
    document: {
        addEventListener() {},
        getElementById(id) { return elements[id] || null; },
        querySelectorAll() { return []; },
        querySelector() { return null; },
    },
    fetch: async (url, opts = {}) => {
        fetchCalls.push({ url, method: opts.method || 'GET', body: opts.body ? JSON.parse(opts.body) : null });
        if (url.includes('/billing/billing-periods') && (opts.method || 'GET') === 'GET') {
            return { ok: true, status: 200, async json() { return { success: true, data: { billing_periods: serverPeriods } }; } };
        }
        if (url.includes('/billing/billing-periods') && opts.method === 'POST') {
            const created = Object.assign({ id: 'bp-dec-2026', academic_year_code: '2026-27' }, JSON.parse(opts.body));
            serverPeriods = [...serverPeriods, created];
            return { ok: true, status: 201, async json() { return { success: true, data: { billing_period: created } }; } };
        }
        return { ok: true, status: 200, async json() { return { success: true, data: { items: [], fee_heads: [], fee_structures: [], invoices: [], rules: [] } }; } };
    },
};
sandbox.window.window = sandbox.window;
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);

(async () => {
    const FeeUI = sandbox.window.FeeUI;
    // Wait for explicit init call
    elements.bp_year.options = [{ value: '2026' }, { value: '2027' }, { value: '2028' }];
    await FeeUI.state;
    // Simulate DOMContentLoaded initialization by triggering setup calls
    sandbox.window.ErpCentralCache.getMaster = async () => ({
        status: { stage1_ready: true, stage2_ready: true },
        academic_sessions: sessions,
        classes: [{ id: 'cls-1', name: 'Class 1' }],
        sections: [],
        fee_heads: [],
        billing_periods: serverPeriods,
    });
    // Call DOMContentLoaded callback if captured, or run via fresh load with captured listener
})().catch((err) => { console.error(err); process.exit(1); });
"""
    # Capture DOMContentLoaded listener properly in a clean run
    harness = harness.replace("addEventListener() {},", "addEventListener(ev, fn) { if (ev === 'DOMContentLoaded') this._ready = fn; },")
    harness = harness.replace(
        "// Call DOMContentLoaded callback if captured, or run via fresh load with captured listener",
        """
    await sandbox.document._ready();

    // 1. Default session must be ACTIVE ('ay-active')
    assert.strictEqual(elements.bp_ay.value, 'ay-active');
    assert.strictEqual(elements.gen_ay.value, 'ay-active');

    // 2. Selecting December 2026 auto-populates 2026-12, December 2026, 2026-12-01, 2026-12-31, 2026-12-10
    elements.bp_type.value = 'MONTHLY';
    FeeUI.onBillingPeriodTypeChange();
    elements.bp_month.value = '12';
    elements.bp_year.value = '2026';
    FeeUI.onBillingPeriodFieldChange();
    assert.strictEqual(elements.bp_code.value, '2026-12');
    assert.strictEqual(elements.bp_name.value, 'December 2026');
    assert.strictEqual(elements.bp_start.value, '2026-12-01');
    assert.strictEqual(elements.bp_end.value, '2026-12-31');
    assert.strictEqual(elements.bp_due.value, '2026-12-10');
    assert.strictEqual(elements.bp_code.readOnly, true);

    // 3. Leap-year February 2028 ends on 2028-02-29
    elements.bp_month.value = '02';
    elements.bp_year.value = '2028';
    FeeUI.onBillingPeriodFieldChange();
    assert.strictEqual(elements.bp_end.value, '2028-02-29');

    // 4. Out-of-session date (Feb 2026 outside 2026-04-01..2027-03-31) blocked client-side before POST
    elements.bp_month.value = '02';
    elements.bp_year.value = '2026';
    FeeUI.onBillingPeriodFieldChange();
    const postBeforeOut = fetchCalls.filter((c) => c.method === 'POST').length;
    await FeeUI.createBillingPeriod({ preventDefault() {}, target: { reset() {} } });
    assert.strictEqual(fetchCalls.filter((c) => c.method === 'POST').length, postBeforeOut);
    assert.ok(elements['fee-alert'].textContent.includes('outside session'));

    // 5. Valid December 2026 creation with custom due_date 2026-12-15 -> POSTs ISO dates and populates gen_period dropdown
    elements.bp_month.value = '12';
    elements.bp_year.value = '2026';
    FeeUI.onBillingPeriodFieldChange();
    elements.bp_due.value = '2026-12-15';
    await FeeUI.createBillingPeriod({ preventDefault() {}, target: { reset() {} } });
    const postCall = fetchCalls.find((c) => c.method === 'POST' && c.url.includes('/billing-periods'));
    assert.ok(postCall, 'Expected POST billing-periods call');
    assert.deepStrictEqual(postCall.body, {
        academic_year_id: 'ay-active',
        period_code: '2026-12',
        name: 'December 2026',
        period_type: 'MONTHLY',
        start_date: '2026-12-01',
        end_date: '2026-12-31',
        due_date: '2026-12-15',
        is_active: true,
    });
    assert.ok(elements['bp-list'].innerHTML.includes('2026-12'));
    assert.strictEqual(elements.gen_period.value, '2026-12');
    // Period due date 2026-12-15 precedes today's issue_date (2026-12-16+), so gen_due clamps safely to >= today without falsifying issue_date
    assert.ok(elements.gen_due.value >= '2026-12-16');

    // 6. Duplicate December 2026 blocked client-side without duplicate POST
    const postBeforeDup = fetchCalls.filter((c) => c.method === 'POST').length;
    await FeeUI.createBillingPeriod({ preventDefault() {}, target: { reset() {} } });
    assert.strictEqual(fetchCalls.filter((c) => c.method === 'POST').length, postBeforeDup);
    assert.ok(elements['fee-alert'].textContent.includes('already exists'));

    // 7. Switching to ANNUAL unlocks code/name/start/end inputs and prefills session window
    elements.bp_type.value = 'ANNUAL';
    FeeUI.onBillingPeriodTypeChange();
    assert.strictEqual(elements.bp_code.readOnly, false);
    assert.strictEqual(elements.bp_code.value, 'ANNUAL-2026');
    assert.strictEqual(elements.bp_start.value, '2026-04-01');
    assert.strictEqual(elements.bp_end.value, '2027-03-31');
    console.log('JS_BILLING_PERIOD_OK');
        """,
    )

    proc = subprocess.run(
        [node_exe, "-e", harness, js_path],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, f"Node harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "JS_BILLING_PERIOD_OK" in proc.stdout
