"""Step 14.4G.13 desktop UI & JS tests: Fee Setup row validation/revisions/copy + Admission fee preview/billing."""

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


def test_step14_4g13_fee_setup_validation_revision_copy_and_month_gen(tmp_path):
    node = _node_or_skip()
    app = Flask(
        __name__,
        template_folder=os.path.join(ROOT_DIR, "desktop_app", "templates"),
        static_folder=os.path.join(ROOT_DIR, "desktop_app", "static"),
    )
    with app.app_context():
        html = render_template(
            "_erp_fee_management.html",
            bill_caps={"structures_write": True, "heads_write": True, "periods_write": True, "policies_write": True, "invoices_bulk": True, "invoices_generate": True, "invoices_void": True, "concessions_approve": True, "reports_finance": True},
            pay_caps={"collect": True, "advance_utilize": True, "refunds_request": True, "refunds_approve": True, "refunds_complete": True, "reversals": True, "cheques_manage": True, "closing_submit": True, "closing_approve": True, "files_read": True},
            erp_grace_read_only=False,
            initial_section="setup",
            payment_modes=[{"code": "CASH", "label": "Cash"}],
        )
    assert 'id="wiz_existing_banner"' in html
    assert 'id="wiz_ef_from"' in html
    assert 'id="fs-modal"' in html
    assert 'id="bp_gen_all_btn"' in html

    fee_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_fee_management.js")
    harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

function makeEl(id, extra) {
    return Object.assign({
        id, value: '', innerHTML: '', textContent: '', checked: false, disabled: false,
        style: { display: '', background: '', borderColor: '' }, dataset: {}, options: [], selectedIndex: 0,
        classList: { _s: new Set(), add(...xs){ xs.forEach(x=>this._s.add(x)); }, remove(...xs){ xs.forEach(x=>this._s.delete(x)); }, contains(x){ return this._s.has(x); } },
        addEventListener() {}, removeAttribute() {},
    }, extra || {});
}

const ids = [
    'fee-alert','fee-offline-banner','fee-offline-detail','fee-cache-badge',
    'wiz_ay','wiz_cls','wiz_name','wiz_ef_from','wiz_ef_to','wiz_presets_body','wiz-preview-box',
    'wiz_existing_banner','wiz_form_wrap','wiz_cancel_edit_btn','wiz_save_draft_btn','wiz_save_finalize_btn',
    'fh-list','fs-list','bp-list','bp_ay','bp_type','bp_month','bp_year','bp_month_wrap','bp_year_wrap',
    'bp_code','bp_name','bp_start','bp_end','bp_due','bp_bounds_hint','bp_bulk_due_day','bp_gen_all_btn','bp_gen_preview_box',
    'gen_ay','gen_cls','gen_sec','gen_period','gen_multi_periods','gen_issue','gen_due','gen_date_hint','gen-preview-box','gen_confirm_btn',
    'pol_mid_session','pol_rounding','pol_grace','pol_status_badge','fs-modal','fs_modal_title','fs_modal_alert','fs_modal_body',
    'fs_copy_ay','fs_copy_cls','fs_copy_name','fs_copy_preview','fs_rev_name','fs_rev_from','fs_rev_to',
    'inv-tbody','cf_filter_ay','inv_ay','due_ay','hist_ay','as_ay','co_ay','cf_filter_cls','due_cls','as_head','lfr_head'
];
const els = {};
ids.forEach((id) => { els[id] = makeEl(id); });
els.bp_bulk_due_day.value = '10';

// Simulated preset rows in DOM
let rowInputs = [
    { idx: 0, checked: true, amt: '', due: '', opt: false, cname: '', ccat: 'ADMISSION', cfreq: 'ONE_TIME', rowEl: makeEl('r0'), amtEl: makeEl('a0'), cnameEl: null, dueEl: makeEl('d0'), optEl: makeEl('o0') },
    { idx: 1, checked: true, amt: '1200', due: '10', opt: false, cname: '', ccat: 'TUITION', cfreq: 'MONTHLY', rowEl: makeEl('r1'), amtEl: makeEl('a1'), cnameEl: null, dueEl: makeEl('d1'), optEl: makeEl('o1') },
];

const apiCalls = [];
let structuresData = [];
let periodCodes = [];

const sandbox = {
    console, Date, Math, Set, Promise, JSON, URLSearchParams, Number, String, Array, Object,
    setTimeout, clearTimeout,
    localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
    window: {
        FEE_MGMT_CFG: {
            billCaps: { structures_write: true, heads_write: true, periods_write: true, policies_write: true, invoices_generate: true, invoices_bulk: true },
            payCaps: {}, graceReadOnly: false, initialSection: 'setup', paymentModes: [],
        },
        crypto: { randomUUID: () => 'id-' + Math.random().toString(16).slice(2) },
        showToast: (m) => { els._lastToast = m; },
    },
    document: {
        readyState: 'complete',
        addEventListener() {},
        getElementById: (id) => els[id] || null,
        querySelectorAll: (sel) => {
            if (sel === '.wiz-chk') return rowInputs.map((r) => ({ checked: r.checked, dataset: { idx: String(r.idx) } }));
            if (sel === '.fee-section' || sel === '.fee-nav-btn') return [];
            return [];
        },
        querySelector: (sel) => {
            let m = sel.match(/^tr\[data-wiz-row="(\d+)"\]$/);
            if (m) return rowInputs[Number(m[1])]?.rowEl || null;
            m = sel.match(/^\.wiz-amt\[data-idx="(\d+)"\]$/);
            if (m) { const r = rowInputs[Number(m[1])]; if (r) { r.amtEl.value = r.amt; return r.amtEl; } }
            m = sel.match(/^\.wiz-due\[data-idx="(\d+)"\]$/);
            if (m) { const r = rowInputs[Number(m[1])]; if (r) { r.dueEl.value = r.due; return r.dueEl; } }
            m = sel.match(/^\.wiz-opt\[data-idx="(\d+)"\]$/);
            if (m) { const r = rowInputs[Number(m[1])]; if (r) { r.optEl.checked = r.opt; return r.optEl; } }
            return null;
        },
    },
    fetch: async (url, opts) => {
        const method = (opts && opts.method) || 'GET';
        const body = opts && opts.body ? JSON.parse(opts.body) : null;
        apiCalls.push({ url: String(url), method, body });
        if (String(url).startsWith('/api/desktop/erp/cache/master')) {
            return {
                ok: true, status: 200,
                json: async () => ({
                    success: true,
                    data: {
                        status: { stage1_ready: true, stage2_ready: true },
                        academic_sessions: [
                            { id: 'ay-1', year_code: '2026-27', name: '2026-27', status: 'ACTIVE', start_date: '2026-04-01', end_date: '2027-03-31' },
                            { id: 'ay-2', year_code: '2027-28', name: '2027-28', status: 'UPCOMING', start_date: '2027-04-01', end_date: '2028-03-31' },
                        ],
                        classes: [{ id: 'cls-1', code: 'CLASS1', name: 'Class 1' }, { id: 'cls-2', code: 'CLASS2', name: 'Class 2' }],
                        sections: [],
                        fee_heads: [
                            { id: 'fh-adm', head_code: 'ADMISSION', name: 'Admission Fee', category: 'ADMISSION', frequency: 'ONE_TIME', is_optional: false },
                            { id: 'fh-tui', head_code: 'TUITION', name: 'Monthly Tuition Fee', category: 'TUITION', frequency: 'MONTHLY', is_optional: false },
                        ],
                        fee_structures: structuresData,
                        billing_periods: periodCodes.map((c, idx) => ({ id: 'bp-' + idx, academic_year_id: 'ay-1', period_code: c, name: c, period_type: 'MONTHLY', is_active: true })),
                    },
                }),
            };
        }
        if (String(url).includes('/billing/fee-heads') && method === 'GET') {
            return {
                ok: true, status: 200,
                json: async () => ({
                    success: true,
                    data: {
                        fee_heads: [
                            { id: 'fh-adm', head_code: 'ADMISSION', name: 'Admission Fee', category: 'ADMISSION', frequency: 'ONE_TIME', is_optional: false },
                            { id: 'fh-tui', head_code: 'TUITION', name: 'Monthly Tuition Fee', category: 'TUITION', frequency: 'MONTHLY', is_optional: false },
                        ],
                    },
                }),
            };
        }
        if (String(url).includes('/billing/fee-structures?')) {
            assert.ok(String(url).includes('include_items=true'));
            return { ok: true, status: 200, json: async () => ({ success: true, data: { fee_structures: structuresData } }) };
        }
        if (String(url) === '/api/desktop/erp/billing/fee-structures' && method === 'POST') {
            const st = {
                id: 'fs-' + (structuresData.length + 1), structure_code: body.structure_code, name: body.name,
                academic_year_id: body.academic_year_id, academic_year_code: '2026-27', class_id: body.class_id, class_name: 'Class 1',
                version_no: 1, status: body.finalize ? 'FINALIZED' : 'DRAFT',
                items: body.items.map((it) => ({ fee_head_id: it.fee_head_id, head_code: it.fee_head_id === 'fh-adm' ? 'ADMISSION' : 'TUITION', head_name: it.fee_head_id === 'fh-adm' ? 'Admission Fee' : 'Monthly Tuition Fee', head_frequency: it.fee_head_id === 'fh-adm' ? 'ONE_TIME' : 'MONTHLY', amount: it.amount, is_optional: !!it.is_optional })),
            };
            structuresData.push(st);
            return { ok: true, status: 201, json: async () => ({ success: true, data: { fee_structure: st } }) };
        }
        if (String(url) === '/api/desktop/erp/billing/fee-structures/fs-1' && method === 'GET') {
            return { ok: true, status: 200, json: async () => ({ success: true, data: { fee_structure: structuresData[0] } }) };
        }
        if (String(url) === '/api/desktop/erp/billing/fee-structures/fs-1' && method === 'PATCH') {
            structuresData[0].name = body.name;
            return { ok: true, status: 200, json: async () => ({ success: true, data: { fee_structure: structuresData[0] } }) };
        }
        if (String(url) === '/api/desktop/erp/billing/fee-structures/fs-1/finalize' && method === 'POST') {
            structuresData[0].status = 'FINALIZED';
            return { ok: true, status: 200, json: async () => ({ success: true, data: { fee_structure: structuresData[0] } }) };
        }
        if (String(url) === '/api/desktop/erp/billing/fee-structures/fs-1/revisions' && method === 'POST') {
            const rev = Object.assign({}, structuresData[0], { id: 'fs-rev', version_no: 2, status: 'DRAFT', name: body.name });
            structuresData.push(rev);
            return { ok: true, status: 201, json: async () => ({ success: true, data: { fee_structure: rev } }) };
        }
        if (String(url) === '/api/desktop/erp/billing/billing-periods' && method === 'POST') {
            periodCodes.push(body.period_code);
            return { ok: true, status: 201, json: async () => ({ success: true, data: { billing_period: body } }) };
        }
        if (String(url) === '/api/desktop/erp/billing/policy') {
            return { ok: true, status: 200, json: async () => ({ success: true, data: { policy: { mid_session_policy: 'FULL_PERIOD' } } }) };
        }
        return { ok: true, status: 200, json: async () => ({ success: true, data: { fee_heads: [], fee_structures: structuresData, billing_periods: [], invoices: [], rules: [] } }) };
    },
};
sandbox.window.window = sandbox.window;
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);

(async () => {
    const FeeUI = sandbox.window.FeeUI;
    await FeeUI.initFeeManagement();
    els.wiz_ay.value = 'ay-1';
    els.wiz_cls.value = 'cls-1';
    els.bp_ay.value = 'ay-1';

    // 1. Selected row with empty amount -> highlights invalid row & NEVER says "Select at least one fee head"
    await FeeUI.saveGuidedSetup(false);
    assert.ok(els['fee-alert'].textContent.includes('Admission Fee'));
    assert.ok(!els['fee-alert'].textContent.includes('Select at least one fee head'));
    assert.strictEqual(rowInputs[0].rowEl.style.background, '#fef2f2');
    assert.strictEqual(rowInputs[0].amtEl.style.borderColor, '#dc2626');

    // 2. No rows selected -> exact "Select at least one fee head." message
    rowInputs[0].checked = false;
    rowInputs[1].checked = false;
    await FeeUI.saveGuidedSetup(false);
    assert.ok(els['fee-alert'].textContent.includes('Select at least one fee head'));

    // 3. Valid rows -> clears red highlight, creates DRAFT, then PATCHes same draft (no duplicate POST), then Finalizes
    rowInputs[0].checked = true; rowInputs[0].amt = '1500';
    rowInputs[1].checked = true; rowInputs[1].amt = '1200';
    await FeeUI.previewGuidedSetup();
    assert.strictEqual(rowInputs[0].rowEl.style.background, '');
    await FeeUI.saveGuidedSetup(false);
    assert.strictEqual(apiCalls.filter(c => c.url.endsWith('/fee-structures') && c.method === 'POST').length, 1);
    assert.strictEqual(FeeUI.state.wizEditingDraftId, 'fs-1');

    await FeeUI.saveGuidedSetup(false);
    assert.strictEqual(apiCalls.filter(c => c.url.endsWith('/fee-structures') && c.method === 'POST').length, 1); // no second POST
    assert.strictEqual(apiCalls.filter(c => c.url.endsWith('/fee-structures/fs-1') && c.method === 'PATCH').length, 1);

    await FeeUI.saveGuidedSetup(true);
    assert.strictEqual(structuresData[0].status, 'FINALIZED');
    assert.ok(els.wiz_existing_banner.innerHTML.includes('FINALIZED Fee Structure Found'));

    // 4. Attempting Save & Finalize again when overlapping FINALIZED exists is blocked BEFORE creating an orphaned DRAFT
    const postCountBefore = apiCalls.filter(c => c.url.endsWith('/fee-structures') && c.method === 'POST').length;
    await FeeUI.saveGuidedSetup(true);
    assert.strictEqual(apiCalls.filter(c => c.url.endsWith('/fee-structures') && c.method === 'POST').length, postCountBefore);
    assert.ok(els['fee-alert'].textContent.includes('already covers this class/session'));

    // 5. Revision & Copy modals work
    await FeeUI.openStructureModal('fs-1', 'revision');
    assert.ok(els.fs_modal_title.textContent.includes('Create Revision'));
    els.fs_rev_name.value = 'Class 1 Plan (Rev)';
    await FeeUI.submitStructureRevisionModal('fs-1');
    assert.strictEqual(apiCalls.filter(c => c.url.endsWith('/fs-1/revisions') && c.method === 'POST').length, 1);

    await FeeUI.openStructureModal('fs-1', 'copy');
    els.fs_copy_ay.value = 'ay-2';
    els.fs_copy_cls.value = 'cls-2';
    els.fs_copy_name.value = 'Class 2 2027-28 Copy';
    FeeUI.previewCopyStructureModal('fs-1');
    assert.ok(els.fs_copy_preview.innerHTML.includes('Total INR 2700.00'));
    await FeeUI.confirmCopyStructureModal('fs-1', true);
    assert.ok(structuresData.some(s => s.class_id === 'cls-2' && s.academic_year_id === 'ay-2' && s.status === 'FINALIZED'));

    // 6. Generate missing monthly periods previews first, then creates all 12 Apr-Mar months on confirm
    FeeUI.generateAllSessionMonths();
    assert.strictEqual(periodCodes.length, 0);
    assert.strictEqual(els.bp_gen_preview_box.style.display, 'block');
    assert.ok(els.bp_gen_preview_box.innerHTML.includes('New periods to create: <strong>12</strong>'));
    await FeeUI.confirmGenerateAllSessionMonths();
    assert.strictEqual(periodCodes.length, 12);
    assert.strictEqual(periodCodes[0], '2026-04');
    assert.strictEqual(periodCodes[11], '2027-03');

    console.log('FEE_SETUP_4G13_OK');
})().catch((e) => { console.error(e); process.exit(1); });
"""
    proc = subprocess.run([node, "-e", harness, fee_js], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "FEE_SETUP_4G13_OK" in proc.stdout


def test_step14_4g13_admission_fee_preview_pending_warning_and_explicit_bill_gen(tmp_path):
    node = _node_or_skip()
    app = Flask(
        __name__,
        template_folder=os.path.join(ROOT_DIR, "desktop_app", "templates"),
        static_folder=os.path.join(ROOT_DIR, "desktop_app", "static"),
    )
    app.jinja_env.globals["csrf_token"] = lambda: "test-csrf"
    stu_caps = {
        "admissions_read": True, "admissions_create": True, "admissions_review": True, "admissions_approve": True,
        "students_update": True, "guardians_read": True, "guardians_manage": True, "enrollments_manage": True,
        "medical_read": False, "medical_manage": False, "identifiers_read": True, "identifiers_manage": False,
        "documents_manage": True, "import_execute": False, "promotion_execute": True, "lifecycle_manage": False,
        "fee_structures_read": True, "fee_policies_read": True, "billing_periods_read": True,
        "invoices_preview": True, "invoices_generate": True,
    }
    with app.test_request_context("/erp/students"):
        html = render_template(
            "erp_students.html",
            school_name="Demo School", school_code="ES5-1002", role="TEACHER_ADMIN",
            current_role="TEACHER_ADMIN", is_super_admin=False, is_qr_kiosk=False,
            is_cashier=False, has_legacy_session=True, show_erp_school_nav=True,
            erp_active_nav_items=[], active_path="/erp/students", desktop_csrf_token="test-csrf",
            user={"role": "TEACHER_ADMIN"}, readiness={}, stu_caps=stu_caps, erp_grace_read_only=False,
        )

    assert 'id="adm_fee_preview_box"' in html
    assert 'id="conv_fee_preview_box"' in html
    assert 'id="conv_after_enroll_box"' in html
    assert 'id="adm-fee-after-box"' in html

    scripts = re.findall(r"<script>([\s\S]*?)</script>", html)
    assert scripts
    js_file = tmp_path / "students_inline.js"
    js_file.write_text(scripts[-1], encoding="utf-8")
    chk = subprocess.run([node, "--check", str(js_file)], capture_output=True, text=True, timeout=10)
    assert chk.returncode == 0, f"erp_students.html JS syntax error:\n{chk.stderr}"

    harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

function makeEl(id) {
    return {
        id, value: '', innerHTML: '', textContent: '', checked: false, disabled: false,
        style: { display: '' }, dataset: {}, options: [], selectedIndex: 0,
        classList: { _s: new Set(), add(x){this._s.add(x);}, remove(x){this._s.delete(x);}, contains(x){return this._s.has(x);} },
        addEventListener() {}, reset() {}, scrollIntoView() {},
    };
}
const ids = [
    'conv-err','conv-summary','conv_fee_preview_box','conv_form','conv_adm_no','conv_adm_date','conv_sec_id',
    'conv_roll_no','conv_rel','conv_guardian_id','conv_confirm_g','conv_confirm_g_wrap','conv_emergency',
    'conv_submit_btn','conv_after_enroll_box','convertModal','conv_after_enroll_box_bp','conv_after_enroll_box_issue',
    'conv_after_enroll_box_due','conv_after_enroll_box_gen_btn','conv_after_enroll_box_prev',
    'adm_ay','adm_cls','adm_date','adm_fee_preview_box','adm-fee-after-box','stu-alert','app-tbody','dir-tbody'
];
const els = {};
ids.forEach((id) => { els[id] = makeEl(id); });

let hasLiveFeeStructure = false;
const calls = [];

const sandbox = {
    console, Date, Math, Set, Promise, JSON, URLSearchParams, Object, Array,
    setTimeout, clearTimeout,
    window: {
        showToast() {},
        addEventListener() {},
        escHtml: (v) => String(v ?? ''),
    },
    crypto: { randomUUID: () => 'idem-' + Math.random().toString(16).slice(2) },
    document: {
        addEventListener() {},
        getElementById: (id) => els[id] || makeEl(id),
        querySelectorAll: () => [],
        querySelector: () => null,
    },
    fetch: async (url, opts) => {
        const method = (opts && opts.method) || 'GET';
        const body = opts && opts.body ? JSON.parse(opts.body) : null;
        calls.push({ url: String(url), method, body });
        if (String(url).includes('/billing/fee-heads') && method === 'GET') {
            return {
                ok: true, status: 200,
                json: async () => ({
                    success: true,
                    data: {
                        fee_heads: [
                            { id: 'fh-adm', head_code: 'ADMISSION', name: 'Admission Fee', category: 'ADMISSION', frequency: 'ONE_TIME', is_optional: false },
                            { id: 'fh-tui', head_code: 'TUITION', name: 'Monthly Tuition Fee', category: 'TUITION', frequency: 'MONTHLY', is_optional: false },
                        ],
                    },
                }),
            };
        }
        if (String(url).includes('/billing/fee-structures?')) {
            const list = hasLiveFeeStructure ? [{
                id: 'fs-1', name: 'Class 1 Plan', status: 'FINALIZED',
                items: [
                    { fee_head_id: 'fh-1', head_name: 'Admission Fee', head_category: 'ADMISSION', head_frequency: 'ONE_TIME', amount: '1500.00', is_optional: false },
                    { fee_head_id: 'fh-2', head_name: 'Tuition Fee', head_category: 'TUITION', head_frequency: 'MONTHLY', amount: '1200.00', is_optional: false },
                ],
            }] : [];
            return { ok: true, status: 200, json: async () => ({ success: true, data: { fee_structures: list } }) };
        }
        if (String(url) === '/api/desktop/erp/billing/policy') {
            return { ok: true, status: 200, json: async () => ({ success: true, data: { policy: { mid_session_policy: 'FULL_PERIOD' } } }) };
        }
        if (String(url).includes('/billing/billing-periods?')) {
            return { ok: true, status: 200, json: async () => ({ success: true, data: { billing_periods: [{ id: 'bp-dec', period_code: '2026-12', name: 'December 2026', start_date: '2026-12-01', end_date: '2026-12-31', due_date: '2026-12-10', is_active: true }] } }) };
        }
        if (String(url).includes('/convert') && method === 'POST') {
            return { ok: true, status: 200, json: async () => ({ success: true, data: { student_id: 'stu-new', student_code: 'ES5-1002-S-0009', admission_no: body.admission_no } }) };
        }
        if (String(url) === '/api/desktop/erp/billing/invoices/preview' && method === 'POST') {
            return { ok: true, status: 200, json: async () => ({ success: true, data: { preview_id: 'prv-1', preview_hash: 'h-1', candidates: [{ total_amount: '2700.00', items: [{ fee_head_name: 'Admission Fee', fee_frequency: 'ONE_TIME', net_amount: '1500.00' }, { fee_head_name: 'Tuition Fee', fee_frequency: 'MONTHLY', net_amount: '1200.00' }] }] } }) };
        }
        if (String(url) === '/api/desktop/erp/billing/invoices/generate' && method === 'POST') {
            return { ok: true, status: 201, json: async () => ({ success: true, data: { invoices: [{ id: 'inv-1', invoice_no: 'ES5-1002-INV-000010', total_amount: '2700.00', status: 'ISSUED' }] } }) };
        }
        return { ok: true, status: 200, json: async () => ({ success: true, data: { guardians: [], applications: [], students: [] } }) };
    },
};
sandbox.window.window = sandbox.window;
const ctx = vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);
const bridge = vm.runInContext(`({
    setApplications: (apps) => { stuState.applications = apps; },
    openConvertModal,
    submitConvertApplication,
    previewPostAdmissionInvoice,
    generatePostAdmissionInvoice,
})`, ctx);

(async () => {
    bridge.setApplications([{
        id: 'app-1', application_no: 'APP-001', student_name: 'Riya', applied_class_id: 'cls-1',
        applied_class_name: 'Class 1', academic_year_id: 'ay-1', academic_year_code: '2026-27',
    }]);

    // 1. Missing fee structure shows Pending Fee Setup Warning without blocking admission
    await bridge.openConvertModal('app-1');
    assert.ok(els.conv_fee_preview_box.innerHTML.includes('Pending Fee Setup Warning'));

    // 2. Existing finalized structure resolves Admission + Monthly fee plan & enables post-admission bill generation without auto-payment
    hasLiveFeeStructure = true;
    await bridge.openConvertModal('app-1');
    assert.ok(els.conv_fee_preview_box.innerHTML.includes('Admission Fee'));
    assert.ok(els.conv_fee_preview_box.innerHTML.includes('INR 1500.00'));
    els.conv_adm_no.value = '00142';
    els.conv_adm_date.value = '2026-12-05';
    await bridge.submitConvertApplication({ preventDefault() {} });
    assert.ok(els.conv_after_enroll_box.innerHTML.includes('ES5-1002-S-0009'));

    els.conv_after_enroll_box_bp.value = 'bp-dec';
    els.conv_after_enroll_box_bp.options = [{ value: 'bp-dec', dataset: { code: '2026-12' } }];
    els.conv_after_enroll_box_bp.selectedIndex = 0;
    els.conv_after_enroll_box_issue.value = '2026-12-05';
    els.conv_after_enroll_box_due.value = '2026-12-10';
    await bridge.previewPostAdmissionInvoice('conv_after_enroll_box');
    assert.ok(els.conv_after_enroll_box_prev.innerHTML.includes('Total: INR 2700.00'));
    await bridge.generatePostAdmissionInvoice('conv_after_enroll_box');
    assert.ok(els.conv_after_enroll_box_prev.innerHTML.includes('ES5-1002-INV-000010'));
    assert.ok(!calls.some((c) => c.url.includes('/payments'))); // NEVER records payment automatically!

    console.log('ADMISSION_FEE_4G13_OK');
})().catch((e) => { console.error(e); process.exit(1); });
"""
    proc = subprocess.run([node, "-e", harness, str(js_file)], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "ADMISSION_FEE_4G13_OK" in proc.stdout
