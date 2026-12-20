"""Step 14.4G.10 desktop tests: UI rendering, 4-scope bulk gen, Fee Calendar, primary amount flow, annual statement & real jsPDF generation."""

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


def test_step14_4g10_template_structure_and_role_guards():
    app = Flask(
        __name__,
        template_folder=os.path.join(ROOT_DIR, "desktop_app", "templates"),
        static_folder=os.path.join(ROOT_DIR, "desktop_app", "static"),
    )
    with app.app_context():
        html_admin = render_template(
            "_erp_fee_management.html",
            bill_caps={"structures_write": True, "heads_write": True, "periods_write": True, "invoices_bulk": True, "invoices_generate": True, "invoices_void": True, "concessions_approve": True, "reports_finance": True},
            pay_caps={"collect": True, "advance_utilize": True, "refunds_request": True, "refunds_approve": True, "refunds_complete": True, "reversals": True, "cheques_manage": True, "closing_submit": True, "closing_approve": True, "files_read": True},
            erp_grace_read_only=False,
            initial_section="collect",
            payment_modes=[{"code": "CASH", "label": "Cash"}],
        )
        html_cashier = render_template(
            "_erp_fee_management.html",
            bill_caps={"structures_write": False, "heads_write": False, "periods_write": False, "invoices_bulk": False, "invoices_write": False, "invoices_void": False, "concessions_approve": False, "reports_finance": False},
            pay_caps={"collect": True, "advance_utilize": True, "refunds_request": True, "refunds_approve": False, "refunds_complete": False, "reversals": False, "cheques_manage": False, "closing_submit": True, "closing_approve": False, "files_read": False},
            erp_grace_read_only=False,
            initial_section="collect",
            payment_modes=[{"code": "CASH", "label": "Cash"}],
        )

    for html in (html_admin, html_cashier):
        assert 'id="cf_fee_calendar"' in html
        assert 'id="cf_total_received"' in html
        assert 'id="cf_alloc_summary_bar"' in html
        assert 'id="cf_advance_confirm"' in html
        assert 'id="hist_ay"' in html
        assert 'id="hist_from"' in html
        assert 'id="hist_to"' in html
        assert 'id="hist_since_admission"' in html
        assert 'id="hist_statement_box"' in html
        assert "Statement PDF" in html
        assert "Statement Excel" in html
        assert "Print Statement" in html
        # Primary Amount Received appears BEFORE invoice allocation table in Collect Fee
        assert html.index('id="cf_total_received"') < html.index('id="cf_invoices_box"')

    # Admin bulk generation scopes
    for val in ('value="single"', 'value="bulk"', 'value="section"', 'value="all"'):
        assert val in html_admin
    assert 'id="gen_sec_wrap"' in html_admin
    assert 'id="gen_multi_periods"' in html_admin
    assert 'id="gen_progress_box"' in html_admin
    # Cashier without invoices_bulk cannot see bulk/section/all scopes
    assert 'value="section"' not in html_cashier
    assert 'value="all"' not in html_cashier

    # Guided Fee Setup presets must not hardcode non-empty fee amounts
    fee_js_path = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_fee_management.js")
    with open(fee_js_path, "r", encoding="utf-8") as fh:
        fee_js = fh.read()
    m = re.search(r"STANDARD_FEE_PRESETS\s*=\s*\[(.*?)\];", fee_js, re.S)
    assert m is not None
    assert "defaultAmount: '1500" not in m.group(1)
    assert "defaultAmount: '1200" not in m.group(1)


def test_step14_4g10_multi_scope_bulk_generation_batch_progress_and_retry():
    node = _node_or_skip()
    fee_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_fee_management.js")
    docs_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_documents.js")
    harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

function makeEl(id) {
    return {
        id, value: '', innerHTML: '', textContent: '', checked: false, disabled: false,
        style: { display: '' }, dataset: {}, options: [], selectedIndex: 0,
        classList: { add(){}, remove(){}, contains(){ return false; } },
        addEventListener() {}, removeAttribute() {},
    };
}
const els = new Map();
[
    'fee-alert','fee-offline-banner','fee-offline-detail','fee-cache-badge',
    'gen_mode','gen_stu_wrap','gen_cls_wrap','gen_sec_wrap','gen_cls','gen_sec','gen_ay',
    'gen_period','gen_multi_periods','gen_progress_box','gen_issue','gen_due','gen_date_hint',
    'gen-preview-box','gen_confirm_btn','gen_stu_id','gen_stu_search','inv-tbody',
    'wiz_ay','wiz_cls','wiz_name','wiz_presets_body','wiz-preview-box',
    'bp_ay','bp_month','bp_year','bp_type','bp_code','bp_name','bp_start','bp_end','bp_due',
].forEach((id) => els.set(id, makeEl(id)));

els.get('gen_ay').value = 'ay-1';
els.get('gen_issue').value = '2026-12-16';
els.get('gen_due').value = '2026-12-31';

let multiChkEls = [
    { checked: true, value: '2026-11', dataset: { bpId: 'bp-nov', dueDate: '2026-12-20' } },
    { checked: true, value: '2026-12', dataset: { bpId: 'bp-dec', dueDate: '2026-12-25' } },
];
const apiCalls = [];
let failSecondGenOnce = true;

global.window = {
    FEE_MGMT_CFG: { billCaps: { invoices_bulk: true, structures_write: true }, payCaps: {}, graceReadOnly: false, initialSection: 'setup', paymentModes: [] },
    crypto: { randomUUID: () => 'idem-' + Math.random().toString(16).slice(2, 10) },
};
global.window.window = global.window;
global.document = {
    readyState: 'complete',
    getElementById: (id) => els.get(id) || null,
    querySelector: () => null,
    querySelectorAll: (sel) => {
        if (sel === '.gen-multi-bp-chk:checked') return multiChkEls;
        if (sel === '.gen-opt-chk:checked') return [];
        if (sel === '.fee-section') return [makeEl('sec-setup')];
        return [];
    },
    addEventListener: () => {},
};
global.fetch = async (url, opts) => {
    const method = (opts && opts.method) || 'GET';
    const body = opts && opts.body ? JSON.parse(opts.body) : null;
    const headers = (opts && opts.headers) || {};
    apiCalls.push({ url: String(url), method, body, headers });

    if (String(url).startsWith('/api/desktop/erp/cache/master')) {
        return {
            ok: true, status: 200,
            json: async () => ({
                success: true,
                data: {
                    status: { stage1_ready: true, stage2_ready: true },
                    academic_sessions: [{ id: 'ay-1', year_code: '2026-27', name: '2026-27', status: 'ACTIVE', start_date: '2026-04-01', end_date: '2027-03-31' }],
                    classes: [{ id: 'c1', code: 'C1', name: 'Class 1' }, { id: 'c2', code: 'C2', name: 'Class 2' }],
                    sections: [{ id: 'sec-1a', class_id: 'c1', name: 'A' }, { id: 'sec-2a', class_id: 'c2', name: 'A' }],
                    fee_heads: [],
                    billing_periods: [
                        { id: 'bp-nov', academic_year_id: 'ay-1', period_code: '2026-11', name: 'Nov 2026', period_type: 'MONTHLY', due_date: '2026-11-10', is_active: true },
                        { id: 'bp-dec', academic_year_id: 'ay-1', period_code: '2026-12', name: 'Dec 2026', period_type: 'MONTHLY', due_date: '2026-12-20', is_active: true },
                    ],
                },
            }),
        };
    }
    if (String(url) === '/api/desktop/erp/billing/invoices/bulk-preview') {
        const pid = 'prev-' + body.class_id + '-' + body.billing_period;
        return {
            ok: true, status: 200,
            json: async () => ({
                success: true,
                data: {
                    preview_id: pid,
                    preview_hash: 'hash-' + pid,
                    candidate_count: 2,
                    skipped_count: 1,
                    candidates: [{ student_id: 's1', total_amount: '1200.00' }, { student_id: 's2', total_amount: '1200.00' }],
                    skipped: [{ student_code: 'S3', reason: 'ALREADY_BILLED' }],
                },
            }),
        };
    }
    if (String(url) === '/api/desktop/erp/billing/invoices/bulk-generate') {
        if (body.preview_id === 'prev-c2-2026-11' && failSecondGenOnce) {
            failSecondGenOnce = false;
            return { ok: false, status: 503, json: async () => ({ success: false, error: { code: 'TEMP_TIMEOUT', message: 'Temporary timeout' } }) };
        }
        return { ok: true, status: 200, json: async () => ({ success: true, data: { generated_count: 2 } }) };
    }
    return { ok: true, status: 200, json: async () => ({ success: true, data: { invoices: [], fee_heads: [], fee_structures: [], billing_periods: [], rules: [] } }) };
};

vm.runInThisContext(fs.readFileSync(process.argv[1], 'utf8'));
vm.runInThisContext(fs.readFileSync(process.argv[2], 'utf8'));

(async () => {
    await window.FeeUI.initFeeManagement();

    // 1. Custom Fee Setup Row
    window.FeeUI.addCustomWizardRow();
    assert.strictEqual(window.FeeUI.state.customWizardRows.length, 1);

    // 2. Section Wise toggle & filtered sections
    els.get('gen_mode').value = 'section';
    window.FeeUI.toggleGenScope();
    assert.strictEqual(els.get('gen_cls_wrap').style.display, 'flex');
    assert.strictEqual(els.get('gen_sec_wrap').style.display, 'flex');

    // 3. All Students + Multi-Period (2 classes x 2 periods = 4 bounded batches)
    els.get('gen_mode').value = 'all';
    window.FeeUI.toggleGenScope();
    assert.strictEqual(els.get('gen_cls_wrap').style.display, 'none');

    await window.FeeUI.previewInvoiceGen();
    const prevCalls = apiCalls.filter((x) => x.url.endsWith('/bulk-preview'));
    assert.strictEqual(prevCalls.length, 4, 'Expected 2 classes x 2 periods = 4 sequential previews');
    assert.strictEqual(els.get('gen_confirm_btn').style.display, 'inline-block');
    assert.ok(els.get('gen-preview-box').innerHTML.includes('INR 9600.00'));

    // 4. Execute batches: batch 2 fails with 503; Retry runs ONLY failed batch with same Idempotency-Key!
    await window.FeeUI.executeInvoiceGen();
    const genAttempt1 = apiCalls.filter((x) => x.url.endsWith('/bulk-generate'));
    assert.strictEqual(genAttempt1.length, 4);
    const failedBatch = genAttempt1.find((x) => x.body.preview_id === 'prev-c2-2026-11');
    assert.ok(failedBatch);

    await window.FeeUI.retryFailedInvoiceBatches();
    const genAfterRetry = apiCalls.filter((x) => x.url.endsWith('/bulk-generate'));
    assert.strictEqual(genAfterRetry.length, 5, 'Retry must execute ONLY the 1 failed batch');
    assert.strictEqual(genAfterRetry[4].body.preview_id, 'prev-c2-2026-11');
    assert.strictEqual(genAfterRetry[4].headers['Idempotency-Key'], failedBatch.headers['Idempotency-Key'], 'Must preserve Idempotency-Key on retry');
    assert.strictEqual(window.FeeUI.state.lastInvGen, null, 'State cleared once all batches complete');
    console.log('BULK_4SCOPE_OK');
})().catch((e) => { console.error(e); process.exit(1); });
"""
    proc = subprocess.run([node, "-e", harness, docs_js, fee_js], capture_output=True, text=True, timeout=20)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "BULK_4SCOPE_OK" in proc.stdout


def test_step14_4g10_fee_calendar_amount_first_collection_and_annual_statement_pdf(tmp_path):
    node = _node_or_skip()
    jspdf_path = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "jspdf.umd.min.js")
    autotable_path = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "jspdf.plugin.autotable.min.js")
    docs_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_documents.js")
    fee_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_fee_management.js")

    stmt_pdf_out = str(tmp_path / "statement_real.pdf")
    rct_pdf_out = str(tmp_path / "receipt_real.pdf")

    harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

function makeEl(id) {
    return {
        id, value: '', innerHTML: '', textContent: '', checked: false, disabled: false,
        style: { display: '' }, dataset: {}, options: [], selectedIndex: 0,
        classList: { add(){}, remove(){}, contains(){ return false; } },
        addEventListener() {}, removeAttribute() {},
    };
}
const els = new Map();
[
    'fee-alert','fee-offline-banner','fee-offline-detail','fee-cache-badge',
    'cf-selected-card','cf_stu_photo','cf_stu_photo_fallback','cf_stu_summary',
    'cf_family_controls','cf_dues_kpis','cf_fee_calendar','cf_total_received',
    'cf_alloc_summary_bar','cf_invoices_box','cf_mode','cf_payer','cf_ref',
    'cf_bank_name','cf_other_desc','cf_remarks','cf_ref_wrap','cf_bank_wrap',
    'cf_other_wrap','cf_cheque_wrap','cf_chq_num','cf_chq_date','cf_chq_dep_date',
    'cf_advance_wrap','cf_advance_amount_display','cf_advance_student','cf_advance_confirm',
    'cf_manual_verified','cf_preview_btn','cf_confirm_btn','cf_reconcile_btn','cf-preview-box',
    'hist_stu_search','hist_picker_drop','hist_ay','hist_from','hist_to',
    'hist_since_admission','hist_statement_box','hist-tbody','hist_amt_col',
].forEach((id) => els.set(id, makeEl(id)));

els.get('cf_mode').value = 'CASH';
els.get('cf_payer').value = 'Rajesh Sharma';
els.get('cf_manual_verified').checked = true;

let liveRemaining = 2700;
const allocInputs = {};
const invChks = {};
const calls = [];

global.window = {
    FEE_MGMT_CFG: { billCaps: {}, payCaps: { collect: true, files_read: true }, graceReadOnly: false, initialSection: 'collect', paymentModes: [{ code: 'CASH', label: 'Cash' }] },
    crypto: { randomUUID: () => 'idem-' + Math.random().toString(16).slice(2, 10) },
    navigator: {},
    btoa: (s) => Buffer.from(s, 'binary').toString('base64'),
    atob: (s) => Buffer.from(s, 'base64').toString('binary'),
};
global.self = global.window;
global.window.window = global.window;
global.document = {
    readyState: 'complete',
    createElement: () => makeEl('dyn'),
    getElementById: (id) => els.get(id) || null,
    querySelector: (sel) => {
        let m = sel.match(/^\.cf-alloc-input\[data-inv="([^"]+)"\]$/);
        if (m) return allocInputs[m[1]] || null;
        m = sel.match(/^\.cf-inv-chk\[data-inv="([^"]+)"\]$/);
        if (m) return invChks[m[1]] || null;
        return null;
    },
    querySelectorAll: (sel) => {
        if (sel === '.cf-alloc-input') return Object.values(allocInputs);
        if (sel === '.cf-inv-chk') return Object.values(invChks);
        return [];
    },
    addEventListener: () => {},
};
global.alert = (m) => { throw new Error('Unexpected alert: ' + m); };
global.fetch = async (url, opts) => {
    const u = String(url);
    const method = (opts && opts.method) || 'GET';
    const body = opts && opts.body ? JSON.parse(opts.body) : null;
    calls.push({ url: u, method, body });

    if (u.startsWith('/api/desktop/erp/cache/master')) {
        return {
            ok: true, status: 200,
            json: async () => ({
                success: true,
                data: {
                    status: { stage1_ready: true, stage2_ready: true },
                    academic_sessions: [
                        { id: 'ay-26', year_code: '2026-27', name: '2026-27', status: 'ACTIVE', start_date: '2026-04-01', end_date: '2027-03-31' },
                        { id: 'ay-25', year_code: '2025-26', name: '2025-26', status: 'COMPLETED', start_date: '2025-04-01', end_date: '2026-03-31' },
                    ],
                    classes: [{ id: 'cls-1', code: 'CLASS1', name: 'Class 1' }],
                    sections: [{ id: 'sec-a', class_id: 'cls-1', name: 'A' }],
                    fee_heads: [],
                    billing_periods: [
                        { id: 'bp-apr', academic_year_id: 'ay-26', period_code: '2026-04', name: 'April 2026', start_date: '2026-04-01', end_date: '2026-04-30', is_active: true },
                        { id: 'bp-nov', academic_year_id: 'ay-26', period_code: '2026-11', name: 'November 2026', start_date: '2026-11-01', end_date: '2026-11-30', is_active: true },
                        { id: 'bp-dec', academic_year_id: 'ay-26', period_code: '2026-12', name: 'December 2026', start_date: '2026-12-01', end_date: '2026-12-31', is_active: true },
                        { id: 'bp-jan', academic_year_id: 'ay-26', period_code: '2027-01', name: 'January 2027', start_date: '2027-01-01', end_date: '2027-01-31', is_active: true },
                    ],
                },
            }),
        };
    }
    if (u === '/api/desktop/erp/school/settings') {
        return { ok: true, status: 200, json: async () => ({ success: true, data: { settings: { school_name: 'IndicPro Model School', timezone: 'Asia/Kolkata', official_phone: '9999999999', address_display: 'Lucknow, UP' } } }) };
    }
    if (u === '/api/desktop/erp/school/settings/report-branding') {
        return { ok: true, status: 200, json: async () => ({ success: true, data: { report_branding: { show_logo: false, authorized_signatory_designation: 'Principal', report_footer_text: 'Official School Statement Footer — Never Truncated' } } }) };
    }
    if (u.startsWith('/api/desktop/erp/payments/students/stu-1/outstanding')) {
        const remStr = liveRemaining.toFixed(2);
        const paidStr = (2700 - liveRemaining).toFixed(2);
        return {
            ok: true, status: 200,
            json: async () => ({
                success: true,
                data: {
                    student: {
                        student_id: 'stu-1', student_code: 'ES5-1002-S-0001', admission_no: 'ADM-001',
                        student_name: 'Aarav Sharma', admission_date: '2026-05-01',
                        current_enrollment: { academic_year_id: 'ay-26', academic_year_code: '2026-27', class_name: 'CLASS1', section_name: 'A' },
                    },
                    summary: { total_outstanding: remStr, previous_session_outstanding: '0.00' },
                    invoices: liveRemaining > 0 ? [{
                        invoice_id: 'inv-dec', invoice_no: 'ES5-1002-INV-000001', academic_year_id: 'ay-26', academic_year_code: '2026-27',
                        billing_period: '2026-12', due_date: '2026-12-20', total_amount: '2700.00', paid_amount: paidStr, adjusted_amount: '0.00',
                        remaining_amount: remStr, status: liveRemaining < 2700 ? 'PARTIAL' : 'UNPAID', is_previous_session: false,
                        items: [
                            { fee_head_name: 'Admission Fee', fee_frequency: 'ONE_TIME', net_amount: '1500.00' },
                            { fee_head_name: 'Monthly Tuition Fee', fee_frequency: 'MONTHLY', net_amount: '1200.00' },
                        ],
                    }] : [],
                },
            }),
        };
    }
    if (u.startsWith('/api/desktop/erp/payments/students/stu-1/family')) {
        return { ok: true, status: 200, json: async () => ({ success: true, data: { guardian_groups: [] } }) };
    }
    if (u.startsWith('/api/desktop/erp/payments/students/stu-1/advances')) {
        return { ok: true, status: 200, json: async () => ({ success: true, data: { available_advance_balance: '500.00', advance_credits: [{ original_amount: '500.00', utilized_amount: '500.00', available_amount: '0.00' }] } }) };
    }
    if (u.startsWith('/api/desktop/erp/billing/students/stu-1/statement')) {
        return {
            ok: true, status: 200,
            json: async () => ({
                success: true,
                data: {
                    student: { id: 'stu-1', student_code: 'ES5-1002-S-0001', admission_no: 'ADM-001', admission_date: '2026-05-01', full_name: 'Aarav Sharma', class_code: 'CLASS1', section_name: 'A' },
                    summary: { current_demand: '3900.00', total_collected: '3400.00', total_adjusted: '500.00', total_settled: '3900.00', current_outstanding: liveRemaining.toFixed(2), previous_outstanding: '0.00', total_outstanding: liveRemaining.toFixed(2), advance_credit: '0.00' },
                    invoices: [
                        { id: 'inv-nov', invoice_id: 'inv-nov', invoice_no: 'ES5-1002-INV-000000', academic_year_id: 'ay-26', academic_year_code: '2026-27', billing_period: '2026-11', issue_date: '2026-11-05', total_amount: '1200.00', discount_amount: '0.00', paid_amount: '1200.00', adjusted_amount: '0.00', outstanding_amount: '0.00', status: 'PAID', items: [{ fee_head_name: 'Monthly Tuition Fee', fee_frequency: 'MONTHLY', net_amount: '1200.00' }] },
                        { id: 'inv-dec', invoice_id: 'inv-dec', invoice_no: 'ES5-1002-INV-000001', academic_year_id: 'ay-26', academic_year_code: '2026-27', billing_period: '2026-12', issue_date: '2026-12-16', total_amount: '2700.00', discount_amount: '0.00', paid_amount: (2700 - liveRemaining).toFixed(2), adjusted_amount: '0.00', outstanding_amount: liveRemaining.toFixed(2), status: liveRemaining === 0 ? 'PAID' : (liveRemaining < 2700 ? 'PARTIAL' : 'UNPAID'), items: [{ fee_head_name: 'Admission Fee', fee_frequency: 'ONE_TIME', net_amount: '1500.00' }, { fee_head_name: 'Monthly Tuition Fee', fee_frequency: 'MONTHLY', net_amount: '1200.00' }] },
                    ],
                },
            }),
        };
    }
    if (u.startsWith('/api/desktop/erp/payments/students/stu-1/history')) {
        return {
            ok: true, status: 200,
            json: async () => ({
                success: true,
                data: {
                    payments: [
                        // Combined family payment: total 4500, this student share strictly 1200 (must NOT attribute 4500 to stu-1)
                        { payment_no: 'PAY-000001', paid_at: '2026-11-10T10:00:00Z', payer_name: 'Rajesh Sharma', payment_mode: 'CASH', total_received_amount: '4500.00', is_family_payment: true, student_total_attributed_amount: '1200.00', student_allocated_amount: '1200.00', student_advance_amount: '0.00', receipt_no: 'RCP-000001', status: 'COMPLETED', allocations: [{ invoice_id: 'inv-nov', allocated_amount: '1200.00' }] },
                    ],
                },
            }),
        };
    }
    if (u === '/api/desktop/erp/payments/preview') {
        const allocs = body.allocations || [];
        return {
            ok: true, status: 200,
            json: async () => ({
                success: true,
                data: {
                    preview_id: 'pp-1', preview_hash: 'ph-1', total_amount: body.total_amount,
                    allocated_amount: allocs[0] ? allocs[0].amount : '0.00',
                    advance_amount: '0.00', allocations: allocs,
                },
            }),
        };
    }
    if (u === '/api/desktop/erp/payments') {
        liveRemaining -= Number(body.expected_total_amount || 2000);
        return { ok: true, status: 200, json: async () => ({ success: true, data: { payment: { payment_no: 'PAY-000002' }, receipt: { receipt_id: 'rct-2', receipt_no: 'RCP-000002' } } }) };
    }
    return { ok: true, status: 200, json: async () => ({ success: true, data: {} }) };
};

const loadedJsPdf = require(process.argv[1]);
global.jspdf = loadedJsPdf;
global.window.jspdf = loadedJsPdf;
const loadedAutoTable = require(process.argv[2]);
if (typeof loadedAutoTable.applyPlugin === 'function') {
    loadedAutoTable.applyPlugin(loadedJsPdf.jsPDF);
}
vm.runInThisContext(fs.readFileSync(process.argv[3], 'utf8')); // erp_documents.js
vm.runInThisContext(fs.readFileSync(process.argv[4], 'utf8')); // erp_fee_management.js

(async () => {
    await window.FeeUI.initFeeManagement();
    await window.FeeUI.selectStudentForCollect('stu-1');

    // Register dynamic DOM input refs created in template
    allocInputs['inv-dec'] = makeEl('ai-inv-dec');
    allocInputs['inv-dec'].dataset = { inv: 'inv-dec' };
    invChks['inv-dec'] = makeEl('chk-inv-dec');
    invChks['inv-dec'].dataset = { inv: 'inv-dec' };

    // 1. Month-Wise Fee Calendar states: April=NOT APPLICABLE (before admission 2026-05-01), Nov=PAID, Dec=UNPAID, Jan=NOT YET BILLED
    const calHtml = els.get('cf_fee_calendar').innerHTML;
    assert.ok(calHtml.includes('NOT APPLICABLE'), 'Pre-admission month should be NOT APPLICABLE');
    assert.ok(calHtml.includes('PAID'), 'Nov 2026 should be PAID');
    assert.ok(calHtml.includes('UNPAID'), 'Dec 2026 should be UNPAID');
    assert.ok(calHtml.includes('NOT YET BILLED'), 'Jan 2027 should be NOT YET BILLED');
    assert.ok(calHtml.includes('Monthly Tuition Fee (MONTHLY'), 'Calendar breakdown should include fee head & frequency');

    // 2. Primary Amount Received: enter 2000 against 2700 -> auto-allocates 2000, leaves 700 remaining!
    els.get('cf_total_received').value = '2000';
    window.FeeUI.onPrimaryAmountInput();
    assert.strictEqual(window.FeeUI.state.allocMap['inv-dec'], '2000.00');
    assert.ok(els.get('cf_alloc_summary_bar').innerHTML.includes('Remaining Due: <strong style="color:#b91c1c;">INR 700.00</strong>'));

    // 3. Excess advance guard: enter 3000 while cf_advance_confirm=false -> blocked client-side before POST /preview
    els.get('cf_total_received').value = '3000';
    window.FeeUI.onPrimaryAmountInput();
    assert.strictEqual(window.FeeUI.state.allocMap['inv-dec'], '2700.00');
    els.get('cf_advance_confirm').checked = false;
    await window.FeeUI.previewManualPayment();
    assert.strictEqual(calls.filter((c) => c.url === '/api/desktop/erp/payments/preview').length, 0);

    // Confirm valid 2000 partial payment -> live reload drops remaining to 700, then pay 700 -> 0
    els.get('cf_total_received').value = '2000';
    window.FeeUI.onPrimaryAmountInput();
    await window.FeeUI.previewManualPayment();
    assert.strictEqual(calls.filter((c) => c.url === '/api/desktop/erp/payments/preview').length, 1);
    els.get('cf_manual_verified').checked = true;
    await window.FeeUI.confirmManualPayment();
    assert.ok(els.get('cf_fee_calendar').innerHTML.includes('PARTIAL'), 'After 2000 payment against 2700, Dec 2026 must be PARTIAL');

    // 4. Fee History & Annual Statement (all sessions / date filter / family share not double counted & full KPI reconciliation)
    await window.FeeUI.pickHistoryStudent('stu-1');
    const stmtHtml = els.get('hist_statement_box').innerHTML;
    const histBodyHtml = els.get('hist-tbody').innerHTML;
    assert.ok(histBodyHtml.includes('<strong>INR 1200.00</strong>'), 'Family payment must attribute only student share (1200, not 4500)');
    assert.ok(histBodyHtml.includes('Combined Family Receipt: INR 4500.00'));
    assert.ok(stmtHtml.includes('Cash / Online Paid</small><strong>INR 3200.00</strong>'), 'Total cash/online paid across 2026-11 (1200) + 2026-12 (2000) must equal 3200.00');
    assert.ok(stmtHtml.includes('Total Settled</small><strong>INR 3200.00</strong>'));
    assert.ok(stmtHtml.includes('INR 700.00'));
    assert.ok(stmtHtml.includes('RCP-000001'));

    // 5. Generate real Statement PDF + Receipt PDF using real jsPDF into temp output paths
    let savedBytes = {};
    global.window.jspdf.jsPDF.API.save = function(name) {
        savedBytes[name] = Buffer.from(this.output('arraybuffer'));
    };
    await window.FeeUI.exportStudentStatement('pdf');
    const stmtBuf = Object.values(savedBytes)[0];
    assert.ok(stmtBuf && stmtBuf.slice(0, 5).toString() === '%PDF-', 'Expected real Statement PDF bytes');
    fs.writeFileSync(process.argv[5], stmtBuf);

    savedBytes = {};
    await window.ErpDocs.exportReceiptPDF({
        document_metadata: { copy_label: 'ORIGINAL' },
        school: { school_name: 'IndicPro Model School', timezone: 'Asia/Kolkata', has_historical_branding_snapshot: true, branding: { show_logo: false, report_footer_text: 'Real Receipt PDF Test Footer' } },
        receipt: {
            receipt_no: 'ES5-1002-RCP-000002', payment_no: 'ES5-1002-PAY-000002', payment_mode: 'CASH',
            issued_at: '2026-12-16T11:30:00Z', payer_name: 'Rajesh Sharma', total_received_amount: '2200.00',
            allocated_amount: '2200.00', advance_amount: '0.00', status: 'ACTIVE',
            student: { student_name: 'Aarav Sharma', admission_no: 'ADM-001', current_class: { class_code: 'CLASS1' }, current_section: { section_name: 'A' } },
            academic_session_attribution: { academic_year_code: '2026-27' },
            allocations: [{
                invoice_no: 'ES5-1002-INV-000001', billing_period: '2026-12', academic_year_code: '2026-27',
                remaining_before: '2700.00', adjusted_amount: '500.00', allocated_amount: '2200.00', remaining_after: '0.00',
                fee_particulars: [{ fee_head_name: 'Admission Fee', fee_frequency: 'ONE_TIME', net_amount: '1500.00' }, { fee_head_name: 'Monthly Tuition Fee', fee_frequency: 'MONTHLY', net_amount: '1200.00' }],
            }],
        },
        current_payment_status: { payment_status: 'COMPLETED', net_settled_amount: '2200.00', advance_credit: { original_amount: '500.00', utilized_amount: '500.00', available_amount: '0.00' } },
    }, 'real_receipt.pdf');
    const rctBuf = savedBytes['real_receipt.pdf'];
    assert.ok(rctBuf && rctBuf.slice(0, 5).toString() === '%PDF-');
    fs.writeFileSync(process.argv[6], rctBuf);
    console.log('ALL_4G10_UI_PDF_OK');
})().catch((e) => { console.error(e); process.exit(1); });
"""
    proc = subprocess.run(
        [node, "-e", harness, jspdf_path, autotable_path, docs_js, fee_js, stmt_pdf_out, rct_pdf_out],
        capture_output=True,
        text=True,
        timeout=25,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "ALL_4G10_UI_PDF_OK" in proc.stdout
    assert os.path.getsize(stmt_pdf_out) > 2000
    assert os.path.getsize(rct_pdf_out) > 2000
