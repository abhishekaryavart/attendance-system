"""Step 14.4G.12 desktop UI & JS tests: Academic Sessions lifecycle actions + Fee Calendar session/zero-due fixes."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys

import pytest
from flask import Flask, render_template

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)


def _node_or_skip() -> str:
    exe = shutil.which("node")
    if not exe:
        pytest.skip("Node.js is not available in PATH")
    return exe


def _render_academics_html() -> str:
    app = Flask(
        __name__,
        template_folder=os.path.join(ROOT_DIR, "desktop_app", "templates"),
        static_folder=os.path.join(ROOT_DIR, "desktop_app", "static"),
    )
    app.jinja_env.globals["csrf_token"] = lambda: "test-csrf"
    with app.test_request_context("/erp/academics"):
        return render_template(
            "erp_academics.html",
            school_name="Demo Public School",
            school_code="ES5-1002",
            role="TEACHER_ADMIN",
            current_role="TEACHER_ADMIN",
            is_super_admin=False,
            is_qr_kiosk=False,
            is_cashier=False,
            has_legacy_session=True,
            show_erp_school_nav=True,
            erp_active_nav_items=[],
            active_path="/erp/academics",
            desktop_csrf_token="test-csrf",
            permissions={"academics:sessions:write", "academics:classes:write", "academics:teachers:assign"},
            erp_grace_read_only=False,
        )


def test_step14_4g12_academics_template_and_js_actions_work(tmp_path):
    node = _node_or_skip()
    html = _render_academics_html()
    assert 'id="sess_preset"' in html
    assert 'value="APR_MAR"' in html
    assert 'value="JAN_DEC"' in html
    assert 'value="CUSTOM"' in html
    assert 'id="sess-modal"' in html
    assert 'id="ed_sess_save_btn"' in html
    assert "openSessionModal(" in html

    # Extract last inline <script> block cleanly and verify syntax + behavior in Node VM
    scripts = re.findall(r"<script>([\s\S]*?)</script>", html)
    assert scripts, "Expected inline script block in erp_academics.html"
    inline_js = scripts[-1]

    js_file = tmp_path / "academics_inline.js"
    js_file.write_text(inline_js, encoding="utf-8")
    tmp_js_check = subprocess.run([node, "--check", str(js_file)], text=True, capture_output=True, timeout=10)
    assert tmp_js_check.returncode == 0, f"Inline JS syntax error:\n{tmp_js_check.stderr}"

    harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

function makeEl(id) {
    return {
        id, value: '', innerHTML: '', textContent: '', disabled: false, readOnly: false,
        checked: false, style: { display: '' }, dataset: {},
        classList: { add() {}, remove() {} },
        querySelectorAll() { return []; },
    };
}
const els = {};
['sess_preset','sess_code','sess_name','sess_start','sess_end','sess_create_duration','sess_create_btn',
 'sessions-tbody','setup-checklist','acad-alert','classes-tbody','sections-tbody','subjects-tbody',
 'mappings-tbody','assignments-tbody','cls_next','sec_class_id','map_ay_id','map_cls_id','map_sec_id',
 'map_sub_id','ta_type','ta_ay_id','ta_teacher_id','ta_sec_id','ta_map_id',
 'sess-modal','sess_modal_title','sess_modal_alert','sess_modal_view_body','sess_modal_edit_form',
 'ed_sess_id','ed_sess_code','ed_sess_code_hint','ed_sess_name','ed_sess_start','ed_sess_end',
 'ed_sess_hint','ed_sess_save_btn'].forEach((id) => { els[id] = makeEl(id); });

let sessions = [
    { id: 'ay-up', year_code: '2027-28', name: 'Session 2027-28', start_date: '2027-04-01', end_date: '2028-03-31', duration_days: 366, status: 'UPCOMING', is_current: false },
    { id: 'ay-act', year_code: '2026-27', name: 'Session 2026-27', start_date: '2026-04-01', end_date: '2027-03-31', duration_days: 365, status: 'ACTIVE', is_current: true },
    { id: 'ay-cls', year_code: '2025-26', name: 'Session 2025-26', start_date: '2025-04-01', end_date: '2026-03-31', duration_days: 365, status: 'CLOSED', is_current: false },
];
const calls = [];
let cacheRefreshes = 0;
let patchErrorOnce = false;
let confirmAnswer = true;

const sandbox = {
    console, Date, Math, Set, Promise, JSON, URLSearchParams, Object, Array,
    setTimeout, clearTimeout,
    confirm: (msg) => { calls.push({ type: 'confirm', msg }); return confirmAnswer; },
    window: {
        escHtml: (v) => String(v ?? ''),
        ErpCentralCache: {
            async refresh() { cacheRefreshes += 1; return {}; },
            async getMaster() { return { academic_sessions: sessions, classes: [], subjects: [], sections: [] }; },
        },
        showToast: () => {},
    },
    document: {
        addEventListener(ev, fn) { if (ev === 'DOMContentLoaded') this._ready = fn; },
        getElementById(id) { return els[id] || null; },
        querySelectorAll() { return []; },
        querySelector() { return null; },
    },
    fetch: async (url, opts) => {
        const method = (opts && opts.method) || 'GET';
        calls.push({ url, method, body: opts && opts.body ? JSON.parse(opts.body) : null });
        if (url.startsWith('/api/desktop/erp/academics/sessions?') && method === 'GET' && !url.includes('include_summary')) {
            return { ok: true, status: 200, async json() { return { success: true, data: { sessions } }; } };
        }
        if (url.includes('/academics/sessions/') && url.includes('include_summary=true')) {
            const id = url.split('/academics/sessions/')[1].split('?')[0];
            const found = sessions.find((x) => x.id === id);
            return { ok: true, status: 200, async json() { return { success: true, data: { session: Object.assign({}, found, { dependency_summary: { billing_periods_count: 1, enrollments_count: 2, invoices_count: 1, structure_sets_count: 1, attendance_count: 0 } }) } }; } };
        }
        if (url.startsWith('/api/desktop/erp/academics/sessions/') && method === 'PATCH') {
            if (patchErrorOnce) {
                patchErrorOnce = false;
                return { ok: false, status: 409, async json() { return { success: false, error: { code: 'SESSION_DATE_RANGE_CONFLICT', message: 'Updated dates overlap 2025-26.' } }; } };
            }
            const id = url.split('/academics/sessions/')[1];
            const body = JSON.parse(opts.body);
            const idx = sessions.findIndex((x) => x.id === id);
            sessions[idx] = Object.assign({}, sessions[idx], body);
            return { ok: true, status: 200, async json() { return { success: true, data: { session: sessions[idx] } }; } };
        }
        if (url.endsWith('/activate') && method === 'POST') {
            return { ok: false, status: 409, async json() { return { success: false, error: { code: 'ACTIVE_SESSION_ALREADY_EXISTS', message: 'Close existing active session first.' } }; } };
        }
        if (url.endsWith('/close') && method === 'POST') {
            const id = url.split('/academics/sessions/')[1].replace('/close', '');
            const idx = sessions.findIndex((x) => x.id === id);
            sessions[idx] = Object.assign({}, sessions[idx], { status: 'CLOSED', is_current: false });
            return { ok: true, status: 200, async json() { return { success: true, data: { session: sessions[idx] } }; } };
        }
        return { ok: true, status: 200, async json() { return { success: true, data: { classes: [], sections: [], subjects: [], assignments: [], mappings: [], teachers: [] } }; } };
    },
};
sandbox.window.window = sandbox.window;
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);

(async () => {
    await sandbox.document._ready();

    // 1. ACTIONS column has exact lifecycle actions per status (UPCOMING / ACTIVE / CLOSED)
    const tblHtml = els['sessions-tbody'].innerHTML;
    assert.ok(tblHtml.includes("openSessionModal(this.dataset.sid,'view')"));
    assert.ok(tblHtml.includes("openSessionModal(this.dataset.sid,'edit')"));
    assert.ok(tblHtml.includes("sessionAction(this.dataset.sid,'activate'"));
    assert.ok(tblHtml.includes('Restricted Edit'));
    assert.ok(tblHtml.includes("sessionAction(this.dataset.sid,'close'"));
    assert.ok(tblHtml.includes('View Only'));
    // Ensure ay-cls only has View Only (not edit/activate/close)
    const clsRow = tblHtml.split('<tr>').find((r) => r.includes('2025-26'));
    assert.ok(clsRow && clsRow.includes('View Only'));
    assert.ok(!clsRow.includes("'edit'") && !clsRow.includes("'activate'") && !clsRow.includes("'close'"));

    // 2. Jan-Dec preset populates dates & calculates live duration
    els['sess_preset'].value = 'JAN_DEC';
    els['sess_code'].value = '';
    els['sess_name'].value = '';
    sandbox.applySessionPreset();
    assert.ok(els['sess_start'].value.endsWith('-01-01'));
    assert.ok(els['sess_end'].value.endsWith('-12-31'));
    assert.ok(els['sess_create_duration'].textContent.includes('days'));

    // 3. View modal loads dependency summary via include_summary=true
    await sandbox.openSessionModal('ay-act', 'view');
    assert.ok(els['sess_modal_view_body'].innerHTML.includes('Billing Periods: <strong>1</strong>'));
    sandbox.closeSessionModal();

    // 4. Edit ACTIVE locks year_code, surfaces 409 error in modal without closing, and succeeds on PATCH + refreshes cache
    await sandbox.openSessionModal('ay-act', 'edit');
    assert.strictEqual(els['ed_sess_code'].readOnly, true);
    patchErrorOnce = true;
    els['ed_sess_name'].value = 'Session 2026-27 Edited';
    await sandbox.saveEditedSession({ preventDefault() {} });
    assert.strictEqual(els['sess-modal'].style.display, 'flex');
    assert.ok(els['sess_modal_alert'].textContent.includes('overlap'));

    const prevRefreshes = cacheRefreshes;
    await sandbox.saveEditedSession({ preventDefault() {} });
    assert.strictEqual(els['sess-modal'].style.display, 'none');
    assert.ok(calls.some((c) => c.method === 'PATCH' && c.url.includes('/academics/sessions/ay-act') && !('year_code' in c.body)));
    assert.ok(cacheRefreshes > prevRefreshes);

    // 5. Close requires confirm; cancelling aborts POST; confirming sends POST /close + refreshes cache
    confirmAnswer = false;
    const preCloseCalls = calls.length;
    await sandbox.sessionAction('ay-act', 'close', '2026-27', makeEl('b'));
    assert.strictEqual(calls.filter((c) => c.method === 'POST' && c.url.includes('/close')).length, 0);
    assert.strictEqual(calls.length, preCloseCalls + 1);

    confirmAnswer = true;
    await sandbox.sessionAction('ay-act', 'close', '2026-27', makeEl('b'));
    assert.strictEqual(calls.filter((c) => c.method === 'POST' && c.url.includes('/close')).length, 1);
    assert.ok(cacheRefreshes > prevRefreshes + 1);

    console.log('ACADEMICS_4G12_OK');
})().catch((e) => { console.error(e); process.exit(1); });
"""
    proc = subprocess.run([node, "-e", harness, str(js_file)], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "ACADEMICS_4G12_OK" in proc.stdout


def test_step14_4g12_fee_calendar_session_switching_zero_due_and_optional_enrollment_fallback():
    node = _node_or_skip()
    fee_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_fee_management.js")

    harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

function makeEl(id) {
    return {
        id, value: '', innerHTML: '', textContent: '', checked: false, disabled: false,
        style: { display: '' }, dataset: {}, options: [], selectedIndex: 0,
        classList: {
            _set: new Set(['btn', 'btn-secondary']),
            add(...xs) { xs.forEach((x) => this._set.add(x)); },
            remove(...xs) { xs.forEach((x) => this._set.delete(x)); },
            contains(x) { return this._set.has(x); },
        },
        addEventListener() {}, removeAttribute() {},
    };
}
const ids = [
    'fee_cache_badge','fee_offline_banner','fee_alert_box','fee_alert_msg',
    'cf_search_q','cf_filter_ay','cf_filter_cls','cf_filter_sec','cf_filter_roll','cf_filter_status',
    'cf_search_source','cf_guardian_matches','cf_search_results','cf-live-area','cf-selected-card',
    'cf_stu_photo','cf_stu_photo_fallback','cf_stu_summary','cf_family_controls','cf_dues_kpis',
    'cf_fee_calendar','cf_zero_due_panel','cf_normal_collect_wrap','cf_total_received',
    'cf_auto_alloc_btn','cf_alloc_summary_bar','cf_quick_select_bar','cf_custom_months_bar',
    'cf_invoices_box','cf_normal_pay_form','cf_mode','cf_payer','cf_ref','cf_bank_name','cf_other_desc',
    'cf_remarks','cf_advance_wrap','cf_advance_student','cf_advance_amount_display',
    'cf_preview_btn','cf_confirm_btn','cf_preview_box','cf_explicit_advance_box','cf_open_advance_btn',
    'cf_adv_only_student','cf_adv_only_amount','cf_adv_only_mode','cf_adv_only_payer','cf_adv_only_ref',
    'cf_adv_only_confirm','cf_adv_only_preview_btn','cf_adv_only_confirm_btn','cf_adv_only_preview_box',
    'dash_date','dash_kpis','dash_pay_modes','dash_recent_collections',
    'fh_start','fh_end','fh_mode','fh_status','tbl_fee_history','rc_start','rc_end','rc_status','tbl_receipts',
    'du_ay','du_cls','tbl_dues','adv_stu_search','tbl_advances','dc_date','tbl_daily_close',
    'setup_ay','gen_ay','gen_scope','gen_cls','gen_period','gen-preview-box',
    'cf_cheque_wrap','cf_ref_wrap','cf_bank_wrap','cf_other_wrap'
];
const elements = {};
ids.forEach((id) => { elements[id] = makeEl(id); });

let scenario = 'UNPAID_WITH_FUTURE_SESSION';
const sessions = [
    { id: 'ay-26', year_code: '2026-27', name: 'Session 2026-27', start_date: '2026-04-01', end_date: '2027-03-31', duration_days: 365, status: 'ACTIVE', is_current: true },
    { id: 'ay-27', year_code: '2027-28', name: 'Upcoming 2027-28', start_date: '2027-04-01', end_date: '2028-03-31', duration_days: 366, status: 'UPCOMING', is_current: false },
];

const sandbox = {
    console, Math, Date, Set, Promise, JSON, URLSearchParams,
    setTimeout, clearTimeout,
    localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
    document: {
        addEventListener(ev, fn) { if (ev === 'DOMContentLoaded') this._ready = fn; },
        getElementById(id) { return elements[id] || null; },
        querySelectorAll(sel) {
            if (sel === '.fee-nav-btn' || sel === '.fee-section') return [];
            if (sel === '.cf-qs-btn') return [makeEl('q1'), makeEl('q2')];
            return [];
        },
        querySelector() { return null; },
    },
    window: {
        __FEE_UI_CONFIG__: {
            schoolName: 'Demo School',
            schoolCode: 'ES5-1002',
            billCaps: { structures_write: true, heads_write: true, periods_write: true, invoices_generate: true, invoices_bulk: true, invoices_void: true, concessions_approve: true, reports_finance: true },
            payCaps: { collect: true, advance_utilize: true, refunds_request: true, refunds_approve: true, refunds_complete: true, reversals: true, cheques_manage: true, closing_submit: true, closing_approve: true, files_read: true },
            paymentModes: [{ code: 'CASH', label: 'Cash' }, { code: 'UPI', label: 'UPI' }],
            graceReadOnly: false,
            initialSection: 'collect',
        },
        ErpCentralCache: {
            async getMaster() {
                return {
                    status: { stage1_ready: true, stage2_ready: true },
                    academic_sessions: sessions,
                    classes: [{ id: 'cls-1', code: 'CLASS1', name: 'CLASS1' }],
                    sections: [],
                    fee_heads: [],
                    billing_periods: [{ id: 'bp-dec', academic_year_id: 'ay-26', period_code: '2026-12', name: 'December 2026', period_type: 'MONTHLY', start_date: '2026-12-01', end_date: '2026-12-31', due_date: '2026-12-10', is_active: true }],
                };
            },
            async getStatus() { return { stage2_ready: true }; },
            async getStudents() { return []; },
        },
        showToast() {},
    },
    fetch: async (url) => {
        if (url.includes('/students/stu-1/enrollments')) {
            if (scenario === 'ENROLLMENT_503') {
                return { ok: false, status: 503, async json() { return { success: false, error: { code: 'UNAVAILABLE', message: 'Temporarily unavailable' } }; } };
            }
            return { ok: true, status: 200, async json() { return { success: true, data: { enrollments: [{ id: 'enr-26', academic_year_id: 'ay-26', academic_year_code: '2026-27', class_name: 'CLASS1', section_name: 'A', status: 'ENROLLED' }] } }; } };
        }
        if (url.includes('/payments/students/stu-1/outstanding')) {
            if (scenario === 'ZERO_DUE') {
                return { ok: true, status: 200, async json() { return { success: true, data: { student: { student_id: 'stu-1', student_code: 'S-001', student_name: 'Aarav', admission_date: '2026-12-01', current_enrollment: { academic_year_id: 'ay-26', academic_year_code: '2026-27', class_name: 'CLASS1' } }, summary: { total_outstanding: '0.00', previous_session_outstanding: '0.00' }, invoices: [] } }; } };
            }
            return {
                ok: true, status: 200,
                async json() {
                    return {
                        success: true,
                        data: {
                            student: { student_id: 'stu-1', student_code: 'S-001', student_name: 'Aarav', admission_date: '2026-12-01', current_enrollment: { academic_year_id: 'ay-26', academic_year_code: '2026-27', class_name: 'CLASS1' } },
                            summary: { total_outstanding: '2200.00', previous_session_outstanding: '0.00' },
                            invoices: [{
                                invoice_id: 'inv-dec', invoice_no: 'INV-001', academic_year_id: 'ay-26', academic_year_code: '2026-27',
                                billing_period: '2026-12', due_date: '2026-12-16', total_amount: '2700.00', paid_amount: '0.00',
                                adjusted_amount: '500.00', total_settled_amount: '500.00', remaining_amount: '2200.00', status: 'PARTIAL',
                                items: [{ fee_head_name: 'Tuition', net_amount: '2700.00' }],
                            }],
                        },
                    };
                },
            };
        }
        if (url.includes('/billing/students/stu-1/statement')) {
            if (scenario === 'STATEMENT_500') {
                return { ok: false, status: 500, async json() { return { success: false, error: { code: 'ERR', message: 'Statement failed' } }; } };
            }
            const invs = scenario === 'ZERO_DUE'
                ? [{ id: 'inv-dec', invoice_no: 'INV-001', academic_year_id: 'ay-26', academic_year_code: '2026-27', billing_period: '2026-12', total_amount: '2700.00', paid_amount: '2200.00', adjusted_amount: '500.00', outstanding_amount: '0.00', status: 'PAID', items: [{ fee_head_name: 'Tuition', net_amount: '2700.00' }] }]
                : [{ id: 'inv-dec', invoice_no: 'INV-001', academic_year_id: 'ay-26', academic_year_code: '2026-27', billing_period: '2026-12', total_amount: '2700.00', paid_amount: '0.00', adjusted_amount: '500.00', outstanding_amount: '2200.00', status: 'PARTIAL', items: [{ fee_head_name: 'Tuition', net_amount: '2700.00' }] }];
            return { ok: true, status: 200, async json() { return { success: true, data: { summary: { current_demand: '2700.00', total_collected: scenario === 'ZERO_DUE' ? '2200.00' : '0.00', total_adjusted: '500.00', total_settled: scenario === 'ZERO_DUE' ? '2700.00' : '500.00', total_outstanding: scenario === 'ZERO_DUE' ? '0.00' : '2200.00' }, invoices: invs } }; } };
        }
        if (url.includes('/payments/students/stu-1/advances')) {
            return { ok: true, status: 200, async json() { return { success: true, data: { available_advance_balance: '100.00' } }; } };
        }
        if (url.includes('/payments/students/stu-1/family')) {
            return { ok: true, status: 200, async json() { return { success: true, data: { guardian_groups: [] } }; } };
        }
        return { ok: true, status: 200, async json() { return { success: true, data: { items: [], billing_periods: [], fee_heads: [], fee_structures: [] } }; } };
    },
};
sandbox.window.window = sandbox.window;
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);

(async () => {
    const FeeUI = sandbox.window.FeeUI;
    await sandbox.document._ready();

    // 1. Selected Session 2026-27 shows session metadata & 2700.00 billed + Overall Account section
    await FeeUI.selectStudentForCollect('stu-1');
    let kpi = elements.cf_dues_kpis.innerHTML;
    let cal = elements.cf_fee_calendar.innerHTML;
    assert.ok(kpi.includes('Selected Session (2026-27) Summary'));
    assert.ok(kpi.includes('Overall Account'));
    assert.ok(kpi.includes('INR 2700.00'));
    assert.ok(cal.includes('Session 2026-27'));
    assert.ok(cal.includes('365 days'));
    assert.ok(cal.includes('ACTIVE'));
    assert.ok(!cal.includes('Not Enrolled in 2026-27'));

    // 2. Switching to UPCOMING 2027-28 shows Not Enrolled, clears 2700.00 from Selected Session Summary, preserves Overall Outstanding 2200.00
    FeeUI.switchCalendarSession('stu-1', 'ay-27');
    kpi = elements.cf_dues_kpis.innerHTML;
    cal = elements.cf_fee_calendar.innerHTML;
    assert.ok(kpi.includes('Selected Session (2027-28) Summary'));
    assert.ok(kpi.includes('Session Billed</small><strong>INR 0.00</strong>'));
    assert.ok(!kpi.includes('INR 2700.00')); // MUST NOT leak active session demand into 2027-28
    assert.ok(kpi.includes('Total Outstanding</small><strong style="color:#b91c1c;">INR 2200.00</strong>'));
    assert.ok(cal.includes('Upcoming 2027-28'));
    assert.ok(cal.includes('UPCOMING'));
    assert.ok(cal.includes('Not Enrolled in 2027-28'));

    // 3. Optional /enrollments returning 503 must NOT set offline mode
    scenario = 'ENROLLMENT_503';
    await FeeUI.selectStudentForCollect('stu-1');
    assert.strictEqual(FeeUI.state.offline, false);
    // Even without enrollments response, UPCOMING 2027-28 must NOT assume enrollment
    FeeUI.switchCalendarSession('stu-1', 'ay-27');
    assert.ok(elements.cf_fee_calendar.innerHTML.includes('Not Enrolled in 2027-28'));

    // 4. Statement failure shows explicit Unavailable for missing session totals instead of INR 0.00
    scenario = 'STATEMENT_500';
    await FeeUI.selectStudentForCollect('stu-1');
    FeeUI.switchCalendarSession('stu-1', 'ay-27');
    kpi = elements.cf_dues_kpis.innerHTML;
    assert.ok(kpi.includes('Unavailable'));

    // 5. Zero Outstanding hides normal collection controls/form, shows No Outstanding Fee Bills, keeps calendar visible, Advance toggles cleanly
    scenario = 'ZERO_DUE';
    await FeeUI.selectStudentForCollect('stu-1');
    assert.strictEqual(elements.cf_normal_collect_wrap.style.display, 'none');
    assert.strictEqual(elements.cf_normal_pay_form.style.display, 'none');
    assert.ok(elements.cf_zero_due_panel.innerHTML.includes('No Outstanding Fee Bills'));
    assert.ok(elements.cf_fee_calendar.innerHTML.includes('Fee Calendar'));
    assert.strictEqual(elements.cf_explicit_advance_box.style.display, 'none');
    FeeUI.toggleZeroDueAdvanceForm(true);
    assert.strictEqual(elements.cf_explicit_advance_box.style.display, 'block');

    console.log('FEE_4G12_OK');
})().catch((e) => { console.error(e); process.exit(1); });
"""
    proc = subprocess.run([node, "-e", harness, fee_js], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "FEE_4G12_OK" in proc.stdout
