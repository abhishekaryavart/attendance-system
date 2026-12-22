"""Step 14.4G.16 desktop UI & JS tests: Payable vs Upcoming fee classification & safe allocation."""

from __future__ import annotations

import os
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


def test_step14_4g16_fee_classification_scenarios_and_safe_allocation():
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
            initial_section="collect",
            payment_modes=[{"code": "CASH", "label": "Cash"}],
        )

    assert 'data-qs="PAYABLE"' in html
    assert 'data-qs="ALL"' in html
    assert 'Include Upcoming (All)' in html
    assert 'data-qs="CLEAR"' in html

    fee_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_fee_management.js")
    harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

// Deterministic clock helper supporting Scenario A (2026-12-19), Scenario B (2027-01-15), and Rollover (2027-02-01)
let MOCK_NOW_ISO = '2026-12-19T10:00:00.000Z';
const RealDate = Date;
class MockDate extends RealDate {
    constructor(...args) {
        if (args.length === 0) super(MOCK_NOW_ISO);
        else super(...args);
    }
    static now() { return RealDate.parse(MOCK_NOW_ISO); }
}

function makeEl(id, extra) {
    return Object.assign({
        id, value: '', innerHTML: '', textContent: '', checked: false, disabled: false, readOnly: false,
        style: { display: '', background: '', borderColor: '', opacity: '' }, dataset: {}, options: [], selectedIndex: 0,
        classList: { _s: new Set(['btn', 'btn-secondary']), add(...xs){ xs.forEach(x=>this._s.add(x)); }, remove(...xs){ xs.forEach(x=>this._s.delete(x)); }, contains(x){ return this._s.has(x); } },
        addEventListener() {}, removeAttribute() {},
    }, extra || {});
}

const ids = [
    'fee-alert','fee-offline-banner','fee-offline-detail','fee-cache-badge',
    'cf_search_q','cf_filter_ay','cf_filter_cls','cf_filter_sec','cf_filter_roll','cf_filter_status',
    'cf_search_source','cf_guardian_matches','cf_search_results','cf-live-area','cf-selected-card',
    'cf_stu_photo','cf_stu_photo_fallback','cf_stu_summary','cf_family_controls','cf_dues_kpis',
    'cf_fee_calendar','cf_zero_due_panel','cf_normal_collect_wrap','cf_total_received',
    'cf_auto_alloc_btn','cf_alloc_summary_bar','cf_quick_select_bar','cf_custom_months_bar',
    'cf_invoices_box','cf_normal_pay_form','cf_mode','cf_payer','cf_ref','cf_bank_name','cf_other_desc',
    'cf_remarks','cf_advance_wrap','cf_advance_student','cf_advance_amount_display','cf_advance_confirm',
    'cf_preview_btn','cf_confirm_btn','cf_preview_box','cf-preview-box','cf_explicit_advance_box','cf_open_advance_btn',
    'cf_adv_only_student','cf_adv_only_amount','cf_adv_only_mode','cf_adv_only_payer','cf_adv_only_ref',
    'cf_adv_only_confirm','cf_adv_only_preview_btn','cf_adv_only_confirm_btn','cf_adv_only_preview_box',
    'cf_cheque_wrap','cf_ref_wrap','cf_bank_wrap','cf_other_wrap'
];
const els = {};
ids.forEach((id) => { els[id] = makeEl(id); });
els.cf_mode.value = 'CASH';
const qsButtons = ['PAYABLE','PREV_DUES','CURR_MONTH','ALL','CUSTOM','CLEAR'].map((qs) => makeEl('qs_' + qs, { dataset: { qs } }));

let scenarioKey = 'SCEN_A_OLD_STAGING';
const apiCalls = [];

function buildPayload(key) {
    if (key === 'SCEN_A_OLD_STAGING') {
        // Older staging payload (NO period_bucket / NO total_payable_outstanding), Jan/Feb/Mar 2027 only!
        return {
            stu: { student_id: 'stu-a', student_code: 'S-A', admission_no: 'A-1', full_name: 'Student A', status: 'ACTIVE', academic_year_id: 'ay-26', academic_year_code: '2026-27' },
            out: {
                summary: { total_outstanding: '3600.00', current_session_outstanding: '3600.00', previous_session_outstanding: '0.00' },
                invoices: [
                    { invoice_id: 'inv-jan', invoice_no: 'INV-01', academic_year_id: 'ay-26', academic_year_code: '2026-27', billing_period: '2027-01', due_date: '2027-01-10', total_amount: '1200.00', paid_amount: '0.00', adjusted_amount: '0.00', remaining_amount: '1200.00', status: 'ISSUED', is_overdue: false },
                    { invoice_id: 'inv-feb', invoice_no: 'INV-02', academic_year_id: 'ay-26', academic_year_code: '2026-27', billing_period: '2027-02', due_date: '2027-02-10', total_amount: '1200.00', paid_amount: '0.00', adjusted_amount: '0.00', remaining_amount: '1200.00', status: 'ISSUED', is_overdue: false },
                    { invoice_id: 'inv-mar', invoice_no: 'INV-03', academic_year_id: 'ay-26', academic_year_code: '2026-27', billing_period: '2027-03', due_date: '2027-03-10', total_amount: '1200.00', paid_amount: '0.00', adjusted_amount: '0.00', remaining_amount: '1200.00', status: 'ISSUED', is_overdue: false },
                ],
            },
        };
    }
    if (key === 'SCEN_B_JAN2027') {
        return {
            stu: { student_id: 'stu-b', student_code: 'S-B', admission_no: 'B-1', full_name: 'Student B', status: 'ACTIVE', academic_year_id: 'ay-26', academic_year_code: '2026-27' },
            out: {
                summary: { total_outstanding: '5300.00', current_session_outstanding: '5300.00', previous_session_outstanding: '0.00' },
                invoices: [
                    { invoice_id: 'i-nov', invoice_no: 'INV-11', academic_year_id: 'ay-26', academic_year_code: '2026-27', billing_period: '2026-11', due_date: '2026-11-10', total_amount: '1200.00', paid_amount: '700.00', adjusted_amount: '0.00', remaining_amount: '500.00', status: 'PARTIAL', is_overdue: true },
                    { invoice_id: 'i-dec', invoice_no: 'INV-12', academic_year_id: 'ay-26', academic_year_code: '2026-27', billing_period: '2026-12', due_date: '2026-12-10', total_amount: '1200.00', paid_amount: '0.00', adjusted_amount: '0.00', remaining_amount: '1200.00', status: 'OVERDUE', is_overdue: true },
                    { invoice_id: 'i-jan', invoice_no: 'INV-01', academic_year_id: 'ay-26', academic_year_code: '2026-27', billing_period: '2027-01', due_date: '2027-01-10', total_amount: '1200.00', paid_amount: '0.00', adjusted_amount: '0.00', remaining_amount: '1200.00', status: 'ISSUED', is_overdue: true },
                    { invoice_id: 'i-feb', invoice_no: 'INV-02', academic_year_id: 'ay-26', academic_year_code: '2026-27', billing_period: '2027-02', due_date: '2027-02-10', total_amount: '1200.00', paid_amount: '0.00', adjusted_amount: '0.00', remaining_amount: '1200.00', status: 'ISSUED', is_overdue: false },
                    { invoice_id: 'i-mar', invoice_no: 'INV-03', academic_year_id: 'ay-26', academic_year_code: '2026-27', billing_period: '2027-03', due_date: '2027-03-10', total_amount: '1200.00', paid_amount: '0.00', adjusted_amount: '0.00', remaining_amount: '1200.00', status: 'ISSUED', is_overdue: false },
                ],
            },
        };
    }
    if (key === 'NON_MONTHLY_AND_PREV_SESSION') {
        return {
            stu: { student_id: 'stu-nm', student_code: 'S-NM', admission_no: 'NM-1', full_name: 'Student NM', status: 'ACTIVE', academic_year_id: 'ay-26', academic_year_code: '2026-27' },
            out: {
                summary: { total_outstanding: '3500.00', current_session_outstanding: '3000.00', previous_session_outstanding: '500.00' },
                invoices: [
                    { invoice_id: 'i-prev-ay', invoice_no: 'INV-P1', academic_year_id: 'ay-25', academic_year_code: '2025-26', is_previous_session: true, billing_period: 'ANNUAL-2025', due_date: '2025-05-10', total_amount: '500.00', paid_amount: '0.00', adjusted_amount: '0.00', remaining_amount: '500.00', status: 'OVERDUE', is_overdue: true },
                    { invoice_id: 'i-q4', invoice_no: 'INV-Q4', academic_year_id: 'ay-26', academic_year_code: '2026-27', billing_period: 'Q4-2026', billing_period_id: 'bp-q4', due_date: '2027-01-10', total_amount: '2000.00', paid_amount: '0.00', adjusted_amount: '0.00', remaining_amount: '2000.00', status: 'ISSUED', is_overdue: false },
                    { invoice_id: 'i-next-ay', invoice_no: 'INV-FUT', academic_year_id: 'ay-27', academic_year_code: '2027-28', billing_period: '2027-04', due_date: '2027-04-10', total_amount: '1000.00', paid_amount: '0.00', adjusted_amount: '0.00', remaining_amount: '1000.00', status: 'ISSUED', is_overdue: false },
                ],
            },
        };
    }
    return {
        stu: { student_id: 'stu-unk', student_code: 'S-UNK', admission_no: 'U-1', full_name: 'Student Unknown', status: 'ACTIVE', academic_year_id: 'ay-26', academic_year_code: '2026-27' },
        out: {
            summary: { total_outstanding: '900.00', current_session_outstanding: '900.00', previous_session_outstanding: '0.00' },
            pagination: { has_more: false },
            invoices: [
                { invoice_id: 'i-unk', invoice_no: 'INV-U1', academic_year_id: 'ay-26', academic_year_code: '2026-27', billing_period: 'TERM-X', due_date: '2027-01-10', total_amount: '900.00', paid_amount: '0.00', adjusted_amount: '0.00', remaining_amount: '900.00', status: 'ISSUED', is_overdue: false },
            ],
        },
    };
}

const sandbox = {
    console, Math, Set, Promise, JSON, URLSearchParams, Intl, Number, String, Array, Object,
    Date: MockDate,
    setTimeout, clearTimeout,
    crypto: { randomUUID: () => 'id-' + Math.random().toString(16).slice(2) },
    localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
    document: {
        readyState: 'complete',
        addEventListener(ev, fn) { if (ev === 'DOMContentLoaded') this._ready = fn; },
        getElementById: (id) => els[id] || null,
        querySelectorAll: (sel) => {
            if (sel === '.cf-qs-btn') return qsButtons;
            return [];
        },
        querySelector: () => null,
    },
    window: {
        FEE_MGMT_CFG: { billCaps: {}, payCaps: { collect: true }, graceReadOnly: false, initialSection: 'collect', paymentModes: [{ code: 'CASH', label: 'Cash' }] },
        ErpDocs: { getSchoolTimeZone: () => 'Asia/Kolkata' },
        ErpCentralCache: {
            async getMaster() {
                return {
                    status: { stage1_ready: true, stage2_ready: true },
                    academic_sessions: [
                        { id: 'ay-25', year_code: '2025-26', name: '2025-26', status: 'CLOSED', start_date: '2025-04-01', end_date: '2026-03-31' },
                        { id: 'ay-26', year_code: '2026-27', name: '2026-27', status: 'ACTIVE', is_current: true, start_date: '2026-04-01', end_date: '2027-03-31' },
                        { id: 'ay-27', year_code: '2027-28', name: '2027-28', status: 'UPCOMING', start_date: '2027-04-01', end_date: '2028-03-31' },
                    ],
                    classes: [], sections: [], fee_heads: [],
                    billing_periods: [
                        { id: 'bp-q4', academic_year_id: 'ay-26', period_code: 'Q4-2026', name: 'Q4 Jan-Mar 2027', period_type: 'QUARTERLY', start_date: '2027-01-01', end_date: '2027-03-31', due_date: '2027-01-10', is_active: true },
                    ],
                };
            },
            async getStatus() { return { stage2_ready: true }; },
        },
        showToast: () => {},
    },
    fetch: async (url, opts) => {
        const method = (opts && opts.method) || 'GET';
        const body = opts && opts.body ? JSON.parse(opts.body) : null;
        apiCalls.push({ url: String(url), method, body });
        const sc = buildPayload(scenarioKey);

        if (String(url).includes('/outstanding')) {
            return { ok: true, status: 200, json: async () => ({ success: true, data: { student: sc.stu, ...sc.out } }) };
        }
        if (String(url).includes('/family')) {
            return { ok: true, status: 200, json: async () => ({ success: true, data: { guardian_groups: [] } }) };
        }
        if (String(url).includes('/advances')) {
            return { ok: true, status: 200, json: async () => ({ success: true, data: { available_advance_balance: '0.00' } }) };
        }
        if (String(url).includes('/statement')) {
            const stInvs = sc.out.invoices.map((i) => ({ ...i, id: i.invoice_id, outstanding_amount: i.remaining_amount }));
            return { ok: true, status: 200, json: async () => ({ success: true, data: { student: sc.stu, summary: sc.out.summary, invoices: stInvs } }) };
        }
        if (String(url).includes('/enrollments')) {
            return { ok: true, status: 200, json: async () => ({ success: true, data: { enrollments: [{ academic_year_id: 'ay-26', enrollment_status: 'ACTIVE' }] } }) };
        }
        if (String(url) === '/api/desktop/erp/payments/preview' && method === 'POST') {
            return { ok: true, status: 200, json: async () => ({ success: true, data: { preview_id: 'p1', preview_hash: 'h1', total_received_amount: body.total_amount, total_allocated_amount: body.total_amount, advance_amount: body.advance_amount || '0.00', total_outstanding_before: sc.out.summary.total_outstanding, projected_outstanding_after: '0.00' } }) };
        }
        return { ok: true, status: 200, json: async () => ({ success: true, data: {} }) };
    },
};
sandbox.window.window = sandbox.window;
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);

(async () => {
    const FeeUI = sandbox.window.FeeUI;
    await FeeUI.initFeeManagement();

    // 1. SCENARIO A (2026-12-19, older staging payload): Jan/Feb/Mar 2027 = 3600 UPCOMING, 0 Payable
    scenarioKey = 'SCEN_A_OLD_STAGING';
    MOCK_NOW_ISO = '2026-12-19T10:00:00.000Z';
    await FeeUI.selectStudentForCollect('stu-a');
    let kpi = els.cf_dues_kpis.innerHTML;
    assert.ok(kpi.includes('Previous Dues</small><strong>INR 0.00'));
    assert.ok(kpi.includes('Current Month Fee (2026-12)</small><strong>INR 0.00'));
    assert.ok(kpi.includes('Total Payable</small><strong style="color:#1e3a8a;">INR 0.00'));
    assert.ok(kpi.includes('Upcoming Fees</small><strong style="color:#3730a3;">INR 3600.00'));
    assert.ok(kpi.includes('Total Outstanding</small><strong style="color:#b91c1c;">INR 3600.00'));
    assert.strictEqual(els.cf_total_received.value, '0.00', 'Default selected payable must be 0.00 when only Upcoming exist');
    assert.strictEqual(FeeUI.state.zeroOutstandingLocked, false, 'Payment controls remain usable for optional early future payment');
    assert.ok(els.cf_zero_due_panel.innerHTML.includes('No Current Payable Dues — Upcoming Future Bills Only'));
    assert.ok(els.cf_fee_calendar.innerHTML.includes('Upcoming'));
    assert.ok(els.cf_fee_calendar.innerHTML.includes('#eef2ff'), 'Upcoming calendar tiles use neutral indigo styling');

    // Explicit early payment of Feb 2027 works when selected manually
    FeeUI.toggleCalendarInvoiceAlloc('inv-feb', '1200.00');
    assert.strictEqual(FeeUI.state.allocMap['inv-feb'], '1200.00');
    assert.strictEqual(els.cf_total_received.value, '1200.00');
    await FeeUI.previewManualPayment();
    assert.ok(FeeUI.state.preview, 'Explicit future month payment preview should succeed');
    const futPrev = apiCalls.filter((c) => c.url === '/api/desktop/erp/payments/preview').pop();
    assert.strictEqual(futPrev.body.allocations.length, 1);
    assert.strictEqual(futPrev.body.allocations[0].invoice_id, 'inv-feb');

    // Empty CLEAR / empty CUSTOM must NEVER fall back to Upcoming invoices when entering amount
    FeeUI.quickSelectFees('CLEAR');
    els.cf_total_received.value = '1200.00';
    FeeUI.onPrimaryAmountInput();
    assert.strictEqual(FeeUI.state.allocMap['inv-jan'], '0.00');
    assert.strictEqual(FeeUI.state.allocMap['inv-feb'], '0.00');
    assert.strictEqual(FeeUI.state.allocMap['inv-mar'], '0.00');

    // Empty PREV_DUES on Scenario A stays empty and never spills into Upcoming
    FeeUI.quickSelectFees('PREV_DUES');
    els.cf_total_received.value = '500.00';
    FeeUI.onPrimaryAmountInput();
    assert.strictEqual(FeeUI.state.allocMap['inv-jan'], '0.00');

    // 2. SCENARIO B (2027-01-15): Nov 500 + Dec 1200 + Jan 1200 + Feb 1200 + Mar 1200
    scenarioKey = 'SCEN_B_JAN2027';
    MOCK_NOW_ISO = '2027-01-15T10:00:00.000Z';
    await FeeUI.selectStudentForCollect('stu-b');
    kpi = els.cf_dues_kpis.innerHTML;
    assert.ok(kpi.includes('Previous Dues</small><strong>INR 1700.00'));
    assert.ok(kpi.includes('Current Month Fee (2027-01)</small><strong>INR 1200.00'));
    assert.ok(kpi.includes('Total Payable</small><strong style="color:#1e3a8a;">INR 2900.00'));
    assert.ok(kpi.includes('Upcoming Fees</small><strong style="color:#3730a3;">INR 2400.00'));
    assert.ok(kpi.includes('Total Outstanding</small><strong style="color:#b91c1c;">INR 5300.00'));
    assert.strictEqual(els.cf_total_received.value, '2900.00', 'Default PAYABLE selects Nov+Dec+Jan = 2900.00 only');
    assert.strictEqual(FeeUI.state.allocMap['i-feb'], '0.00');
    assert.strictEqual(FeeUI.state.allocMap['i-mar'], '0.00');

    // 2a. Partial payment ₹2,000 -> Nov 500, Dec 1200, Jan 300, Feb/Mar 0
    els.cf_total_received.value = '2000';
    FeeUI.onPrimaryAmountInput();
    assert.strictEqual(FeeUI.state.allocMap['i-nov'], '500.00');
    assert.strictEqual(FeeUI.state.allocMap['i-dec'], '1200.00');
    assert.strictEqual(FeeUI.state.allocMap['i-jan'], '300.00');
    assert.strictEqual(FeeUI.state.allocMap['i-feb'], '0.00');
    assert.strictEqual(FeeUI.state.allocMap['i-mar'], '0.00');

    // 2b. ₹3,500 received WITHOUT selecting Upcoming -> 2900 allocated, Feb/Mar remain 0.00, 600 excess advance requires confirmation
    els.cf_total_received.value = '3500';
    FeeUI.onPrimaryAmountInput();
    assert.strictEqual(FeeUI.state.allocMap['i-nov'], '500.00');
    assert.strictEqual(FeeUI.state.allocMap['i-dec'], '1200.00');
    assert.strictEqual(FeeUI.state.allocMap['i-jan'], '1200.00');
    assert.strictEqual(FeeUI.state.allocMap['i-feb'], '0.00');
    assert.strictEqual(FeeUI.state.allocMap['i-mar'], '0.00');
    assert.strictEqual(els.cf_advance_amount_display.textContent, 'INR 600.00');
    els.cf_advance_confirm.checked = false;
    await FeeUI.previewManualPayment();
    assert.strictEqual(FeeUI.state.preview, null, 'Must block 600 excess advance without explicit confirmation');
    els.cf_advance_confirm.checked = true;
    els.cf_advance_student.value = 'stu-b';
    await FeeUI.previewManualPayment();
    assert.ok(FeeUI.state.preview, 'Preview succeeds once advance confirmation ticked');
    const advPrev = apiCalls.filter((c) => c.url === '/api/desktop/erp/payments/preview').pop();
    assert.strictEqual(advPrev.body.advance_amount, '600.00');

    // 3. Rollover to Feb 2027 without new API call reclassifies Jan as Previous Dues cleanly
    MOCK_NOW_ISO = '2027-02-02T10:00:00.000Z';
    FeeUI.quickSelectFees('PAYABLE');
    kpi = els.cf_dues_kpis.innerHTML;
    assert.ok(kpi.includes('Previous Dues</small><strong>INR 2900.00'));
    assert.ok(kpi.includes('Current Month Fee (2027-02)</small><strong>INR 1200.00'));
    assert.ok(kpi.includes('Total Payable</small><strong style="color:#1e3a8a;">INR 4100.00'));
    assert.ok(kpi.includes('Upcoming Fees</small><strong style="color:#3730a3;">INR 1200.00'));

    // 4. Non-monthly (Q4 Jan-Mar) + Previous Session + Future Session
    scenarioKey = 'NON_MONTHLY_AND_PREV_SESSION';
    MOCK_NOW_ISO = '2027-01-10T10:00:00.000Z';
    await FeeUI.selectStudentForCollect('stu-nm');
    kpi = els.cf_dues_kpis.innerHTML;
    assert.ok(kpi.includes('Previous Dues</small><strong>INR 500.00'));
    assert.ok(kpi.includes('Current Month Fee (2027-01)</small><strong>INR 2000.00'));
    assert.ok(kpi.includes('Total Payable</small><strong style="color:#1e3a8a;">INR 2500.00'));
    assert.ok(kpi.includes('Upcoming Fees</small><strong style="color:#3730a3;">INR 1000.00'));

    // 5. Missing period metadata -> Unavailable KPI & auto-allocation paused (never fabricated 0.00)
    scenarioKey = 'MISSING_METADATA';
    await FeeUI.selectStudentForCollect('stu-unk');
    kpi = els.cf_dues_kpis.innerHTML;
    assert.ok(kpi.includes('Unavailable'));
    assert.strictEqual(FeeUI.state.collectClassificationComplete, false);
    els.cf_total_received.value = '500';
    FeeUI.autoAllocateFromAmount(false);
    assert.ok(els['fee-alert'].textContent.includes('incomplete'));

    console.log('STEP14_4G16_UI_OK');
})().catch((e) => { console.error(e); process.exit(1); });
"""
    proc = subprocess.run([node, "-e", harness, fee_js], capture_output=True, text=True, timeout=20)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "STEP14_4G16_UI_OK" in proc.stdout


def test_step14_4g16_clean_transaction_only_receipt_pdf_and_statement_retention():
    node = _node_or_skip()
    docs_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_documents.js")
    harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const renderedPdfs = [];
function FakeJsPDF() {
    const rec = { texts: [], tables: [], saved: [] };
    renderedPdfs.push(rec);
    return {
        internal: { pageSize: { getWidth: () => 210, getHeight: () => 297 }, getNumberOfPages: () => 1 },
        setPage() {},
        addPage() {},
        setFontSize() {},
        setTextColor() {},
        setDrawColor() {},
        setFillColor() {},
        rect() {},
        line() {},
        splitTextToSize: (t) => [String(t || '')],
        text(t) { rec.texts.push(String(t || '')); },
        autoTable(cfg) { rec.tables.push(cfg); this.lastAutoTable = { finalY: (cfg.startY || 50) + 25 }; },
        save(name) { rec.saved.push(name); },
    };
}

const sandbox = {
    console, Math, Date, Set, Promise, JSON, URLSearchParams, Intl, Number, String, Array, Object,
    window: {
        jspdf: { jsPDF: FakeJsPDF },
        ErpCentralCache: null,
    },
    document: { createElement: () => ({}), body: {} },
    fetch: async () => ({ ok: false }),
};
sandbox.window.window = sandbox.window;
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);

(async () => {
    const ErpDocs = sandbox.window.ErpDocs;
    const baseSch = { school_name: 'IndicPro Public School', timezone: 'Asia/Kolkata', has_historical_branding_snapshot: true, branding: { show_logo: false } };

    // 1. Partial payment: INR 1000 paid against INR 2700 invoice (Admission 1500 + Tuition 1200)
    // Must show ONLY INR 1000.00 paid + Amount in Words, NEVER billed demand (1500/2700), Prev Due, Remaining Balance, or Upcoming!
    await ErpDocs.exportReceiptPDF({
        document_metadata: { copy_label: 'ORIGINAL' },
        school: baseSch,
        receipt: {
            receipt_no: 'RCP-PART-001',
            receipt_type: 'INVOICE_PAYMENT',
            payment_no: 'PAY-PART-001',
            payment_mode: 'UPI',
            issued_at: '2026-12-19T10:30:00Z',
            payer_name: 'Ramesh Parent',
            status: 'ACTIVE',
            total_received_amount: '1000.00',
            allocated_amount: '1000.00',
            newly_collected_advance_amount: '0.00',
            reference_summary: { instrument_ref: 'UTR-998811', bank_name: 'SBI' },
            student: { student_name: 'Aarav', admission_no: 'ADM-10', current_class: { class_name: 'Class 1' }, current_section: { section_name: 'A' } },
            academic_session_attribution: { academic_year_code: '2026-27' },
            allocations: [{
                invoice_no: 'INV-100',
                billing_period: '2026-12',
                academic_year_code: '2026-27',
                remaining_before: '2700.00',
                allocated_amount: '1000.00',
                remaining_after: '1700.00',
                adjusted_amount: '500.00',
                fee_particulars: [
                    { fee_head_name: 'Admission Fee', fee_frequency: 'ONE_TIME', net_amount: '1500.00' },
                    { fee_head_name: 'Monthly Tuition Fee', fee_frequency: 'MONTHLY', net_amount: '1200.00' },
                ],
            }],
            status_presentation: {},
        },
        current_status: { total_outstanding: '5300.00', upcoming_outstanding: '2400.00', net_settled_amount: '1000.00' },
    });

    const partialPdf = renderedPdfs[0];
    const partialText = partialPdf.texts.join('\n') + '\n' + JSON.stringify(partialPdf.tables);
    assert.ok(partialText.includes('RCP-PART-001'));
    assert.ok(partialText.includes('UTR-998811'));
    assert.ok(partialText.includes('Admission Fee'));
    assert.ok(partialText.includes('Monthly Tuition Fee'));
    assert.ok(partialText.includes('December 2026'));
    assert.ok(partialText.includes('INR 1000.00'));
    assert.ok(partialText.includes('Amount in Words: Rupees One Thousand Only'));
    assert.ok(!partialText.includes('2700.00'), 'Receipt must NOT display billed demand or prev due');
    assert.ok(partialText.includes('Remaining Due (Selected Bills):') && partialText.includes('INR 1700.00'), 'Receipt must display selected-bills remaining due from allocation snapshot');
    assert.ok(!partialText.includes('5300.00'), 'Receipt must NOT display total outstanding');
    assert.ok(!partialText.includes('2400.00'), 'Receipt must NOT display upcoming fees');
    assert.ok(!partialText.includes('1500.00'), 'Partial receipt must NOT list unallocated invoice line amounts');
    assert.ok(!partialText.includes('Prior Adv Adj'), 'Receipt must NOT mix prior advance utilization into payment receipt');

    // 2. Multi-month & Family payment + Explicit Advance Deposit + Refunded/Reprint watermark preservation
    await ErpDocs.exportReceiptPDF({
        document_metadata: { copy_label: 'REPRINT / DUPLICATE COPY', is_reprint_request: true },
        school: baseSch,
        receipt: {
            receipt_no: 'RCP-FAM-002',
            receipt_type: 'FAMILY_INVOICE_AND_ADVANCE',
            payment_no: 'PAY-FAM-002',
            payment_mode: 'CASH',
            issued_at: '2027-01-10T09:00:00Z',
            payer_name: 'Suresh Guardian',
            status: 'ACTIVE',
            total_received_amount: '2500.50',
            allocated_amount: '2000.00',
            newly_collected_advance_amount: '500.50',
            guardian: { full_name: 'Suresh Guardian' },
            family_students: [
                { student_name: 'Aarav', admission_no: 'ADM-10', current_class: 'Class 1', current_academic_session: '2026-27', outstanding_before: '2900.00', allocated_total: '1200.00', advance_amount: '500.50', remaining_outstanding: '1700.00' },
                { student_name: 'Diya', admission_no: 'ADM-11', current_class: 'Class 3', current_academic_session: '2026-27', outstanding_before: '1800.00', allocated_total: '800.00', advance_amount: '0.00', remaining_outstanding: '1000.00' },
            ],
            allocations: [
                { student_name: 'Aarav', invoice_no: 'INV-101', billing_period: '2027-01', academic_year_code: '2026-27', remaining_before: '1200.00', allocated_amount: '1200.00', remaining_after: '0.00', fee_particulars: [{ fee_head_name: 'Monthly Tuition Fee', net_amount: '1200.00' }] },
                { student_name: 'Diya', invoice_no: 'INV-102', billing_period: '2027-01', academic_year_code: '2026-27', remaining_before: '1800.00', allocated_amount: '800.00', remaining_after: '1000.00', fee_particulars: [{ fee_head_name: 'Monthly Tuition Fee', net_amount: '1800.00' }] },
            ],
            status_presentation: { is_partially_refunded: true },
        },
        current_status: { refunded_amount: '200.00', net_settled_amount: '2300.50' },
    });

    const famPdf = renderedPdfs[1];
    const famText = famPdf.texts.join('\n') + '\n' + JSON.stringify(famPdf.tables);
    assert.ok(famText.includes('Advance Deposited: INR 500.50'));
    assert.ok(famText.includes('Amount in Words: Rupees Two Thousand Five Hundred and Fifty Paise Only'));
    assert.ok(famText.includes('PARTIALLY REFUNDED'));
    assert.ok(famText.includes('Refunded INR 200.00 | Net Settled: INR 2300.50'));
    assert.ok(!famText.includes('2900.00') && !famText.includes('1700.00') && !famText.includes('1800.00'));

    // 3. Separate Student Fee Statement still retains Outstanding balances & detailed ledger columns
    await ErpDocs.exportStudentStatementPDF({
        student: { full_name: 'Aarav', admission_no: 'ADM-10', class_name: 'Class 1' },
        totals: { total_billed: '5300.00', total_concession: '0.00', cash_online_paid: '1000.00', advance_deposited: '500.00', advance_adjusted: '500.00', refunds_reversals: '0.00', total_settled: '1500.00', outstanding_balance: '3800.00' },
        rows: [{ billing_period: '2026-12', academic_year_code: '2026-27', invoice_no: 'INV-100', issue_date: '2026-12-01', fee_heads_label: 'Admission + Tuition', billed_amount: '2700.00', concession_amount: '0.00', paid_amount: '1000.00', adjusted_amount: '500.00', settled_amount: '1500.00', outstanding_amount: '1200.00', receipt_dates_label: 'RCP-PART-001', status: 'PARTIAL' }],
    });
    const stmtText = JSON.stringify(renderedPdfs[2].tables);
    assert.ok(stmtText.includes('Outstanding Due') && stmtText.includes('3800.00'));

    console.log('STEP14_4G16_CLEAN_RECEIPT_PDF_OK');
})().catch((e) => { console.error(e); process.exit(1); });
"""
    proc = subprocess.run([node, "-e", harness, docs_js], capture_output=True, text=True, timeout=20)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "STEP14_4G16_CLEAN_RECEIPT_PDF_OK" in proc.stdout
