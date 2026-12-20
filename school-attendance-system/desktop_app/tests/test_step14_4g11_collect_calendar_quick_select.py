"""Step 14.4G.11 JS behavior tests: Fee Calendar, Quick/Custom Selection, Zero-Due Advance & Stale Guards."""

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


def test_step14_4g11_template_removes_duplicate_auto_fill_and_exposes_custom_zero_controls():
    app = Flask(
        __name__,
        template_folder=os.path.join(ROOT_DIR, "desktop_app", "templates"),
        static_folder=os.path.join(ROOT_DIR, "desktop_app", "static"),
    )
    with app.app_context():
        html = render_template(
            "_erp_fee_management.html",
            bill_caps={"structures_write": True, "heads_write": True, "periods_write": True, "invoices_bulk": True, "invoices_generate": True, "invoices_void": True, "concessions_approve": True, "reports_finance": True},
            pay_caps={"collect": True, "advance_utilize": True, "refunds_request": True, "refunds_approve": True, "refunds_complete": True, "reversals": True, "cheques_manage": True, "closing_submit": True, "closing_approve": True, "files_read": True},
            erp_grace_read_only=False,
            initial_section="collect",
            payment_modes=[{"code": "CASH", "label": "Cash"}, {"code": "UPI", "label": "UPI"}],
        )

    assert 'id="cf_custom_months_bar"' in html
    assert 'id="cf_zero_due_panel"' in html
    assert 'id="cf_explicit_advance_box"' in html
    assert 'id="cf_adv_only_confirm"' in html
    assert "Auto-Allocate Oldest Due First" in html
    # Duplicate Auto-Fill Oldest Due First button removed
    assert "Auto-Fill Oldest Due First" not in html
    assert "Custom Month Selection" in html
    assert "Not Yet Billed / Zero Unpaid Bills" not in html


def test_step14_4g11_full_collect_calendar_quick_select_zero_due_and_stale_guards():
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
        classList: {
            _set: new Set(['btn', 'btn-secondary']),
            add(...xs) { xs.forEach((x) => this._set.add(x)); },
            remove(...xs) { xs.forEach((x) => this._set.delete(x)); },
            contains(x) { return this._set.has(x); },
        },
        addEventListener() {}, removeAttribute() {},
    };
}

const els = new Map();
[
    'fee-alert','fee-offline-banner','fee-offline-detail','fee-cache-badge',
    'cf-live-area','cf-selected-card','cf_stu_photo','cf_stu_photo_fallback','cf_stu_summary',
    'cf_family_controls','cf_dues_kpis','cf_fee_calendar','cf_zero_due_panel','cf_total_received',
    'cf_auto_alloc_btn','cf_alloc_summary_bar','cf_quick_select_bar','cf_custom_months_bar',
    'cf_invoices_box','cf_normal_pay_form','cf_mode','cf_payer','cf_ref',
    'cf_bank_name','cf_other_desc','cf_remarks','cf_ref_wrap','cf_bank_wrap',
    'cf_other_wrap','cf_cheque_wrap','cf_chq_num','cf_chq_date','cf_chq_dep_date',
    'cf_advance_wrap','cf_advance_amount_display','cf_advance_student','cf_advance_confirm',
    'cf_manual_verified','cf_preview_btn','cf_confirm_btn','cf_reconcile_btn','cf-preview-box',
    'cf_explicit_advance_box','cf_adv_only_student','cf_adv_only_amount','cf_adv_only_mode',
    'cf_adv_only_payer','cf_adv_only_ref','cf_adv_only_confirm','cf_adv_only_verified',
    'cf_adv_only_preview_btn','cf_adv_only_confirm_btn','cf_adv_only_preview_box',
    'wiz_presets_body','gen_period','gen_ay','gen_cls','gen_sec',
    'bp_ay','bp_month','bp_year','bp_type','bp_code','bp_name','bp_start','bp_end','bp_due',
].forEach((id) => els.set(id, makeEl(id)));

els.get('cf_mode').value = 'CASH';
const qsButtons = ['ALL', 'PREV_DUES', 'CURR_MONTH', 'CUSTOM'].map((qs) => {
    const b = makeEl('qs_' + qs);
    b.dataset = { qs };
    return b;
});
const allocInputs = {};
const invChks = {};
const calls = [];
let slowDelayResolvers = [];

global.window = {
    FEE_MGMT_CFG: { billCaps: {}, payCaps: { collect: true, files_read: true }, graceReadOnly: false, initialSection: 'collect', paymentModes: [{ code: 'CASH', label: 'Cash' }] },
    crypto: { randomUUID: () => 'idem-' + Math.random().toString(16).slice(2, 10) },
};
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
        if (sel === '.cf-qs-btn') return qsButtons;
        if (sel === '.cf-alloc-input') return Object.values(allocInputs);
        if (sel === '.cf-inv-chk') return Object.values(invChks);
        return [];
    },
    addEventListener: () => {},
};
global.alert = (m) => { throw new Error('Unexpected alert: ' + m); };

const stuFixtures = {
    // 1. Multi-month + multi-session + partial + unpaid + pre-admission student
    'stu-multi': {
        out: {
            student: { student_id: 'stu-multi', student_code: 'S-1', admission_no: 'A-1', student_name: 'Aarav', admission_date: '2026-08-01', current_enrollment: { academic_year_id: 'ay-10mo', academic_year_code: '2026-27', class_name: 'Class 1', section_name: 'A' } },
            summary: { total_outstanding: '2900.00', previous_session_outstanding: '500.00' },
            invoices: [
                { invoice_id: 'inv-prev-ay', invoice_no: 'INV-PREV', academic_year_id: 'ay-prev', academic_year_code: '2025-26', billing_period: '2026-03', due_date: '2026-03-15', total_amount: '500.00', paid_amount: '0.00', adjusted_amount: '0.00', remaining_amount: '500.00', status: 'UNPAID', is_previous_session: true, items: [{ fee_head_name: 'Prev Arrear', fee_frequency: 'MONTHLY', net_amount: '500.00' }] },
                { invoice_id: 'inv-oct', invoice_no: 'INV-OCT', academic_year_id: 'ay-10mo', academic_year_code: '2026-27', billing_period: '2026-10', due_date: '2026-10-10', total_amount: '1200.00', paid_amount: '500.00', adjusted_amount: '0.00', remaining_amount: '700.00', status: 'PARTIAL', is_overdue: true, is_previous_session: false, items: [{ fee_head_name: 'Monthly Tuition Fee', fee_frequency: 'MONTHLY', net_amount: '1200.00' }] },
                { invoice_id: 'inv-dec', invoice_no: 'INV-DEC', academic_year_id: 'ay-10mo', academic_year_code: '2026-27', billing_period: '2026-12', due_date: '2026-12-25', total_amount: '1700.00', paid_amount: '0.00', adjusted_amount: '0.00', remaining_amount: '1700.00', status: 'UNPAID', is_previous_session: false, items: [{ fee_head_name: 'Tuition Fee', fee_frequency: 'MONTHLY', net_amount: '1200.00' }, { fee_head_name: 'Exam Fee', fee_frequency: 'EXAM_SPECIFIC', net_amount: '500.00' }] },
            ],
        },
        stmt: {
            student: { id: 'stu-multi', admission_date: '2026-08-01' },
            summary: { current_demand: '4100.00', total_collected: '1700.00', total_adjusted: '0.00', total_settled: '1700.00', previous_outstanding: '500.00', total_outstanding: '2900.00' },
            invoices: [
                { id: 'inv-sep', invoice_id: 'inv-sep', invoice_no: 'INV-SEP', academic_year_id: 'ay-10mo', academic_year_code: '2026-27', billing_period: '2026-09', total_amount: '1200.00', paid_amount: '1200.00', adjusted_amount: '0.00', outstanding_amount: '0.00', status: 'PAID', items: [{ fee_head_name: 'Monthly Tuition Fee', fee_frequency: 'MONTHLY', net_amount: '1200.00' }] },
                { id: 'inv-oct', invoice_id: 'inv-oct', invoice_no: 'INV-OCT', academic_year_id: 'ay-10mo', academic_year_code: '2026-27', billing_period: '2026-10', total_amount: '1200.00', paid_amount: '500.00', adjusted_amount: '0.00', outstanding_amount: '700.00', status: 'PARTIAL', items: [{ fee_head_name: 'Monthly Tuition Fee', fee_frequency: 'MONTHLY', net_amount: '1200.00' }] },
                { id: 'inv-dec', invoice_id: 'inv-dec', invoice_no: 'INV-DEC', academic_year_id: 'ay-10mo', academic_year_code: '2026-27', billing_period: '2026-12', total_amount: '1700.00', paid_amount: '0.00', adjusted_amount: '0.00', outstanding_amount: '1700.00', status: 'UNPAID', items: [{ fee_head_name: 'Tuition Fee', fee_frequency: 'MONTHLY', net_amount: '1200.00' }, { fee_head_name: 'Exam Fee', fee_frequency: 'EXAM_SPECIFIC', net_amount: '500.00' }] },
            ],
        },
    },
    // 2. Fully paid student: 2700 billed & settled, 0 outstanding
    'stu-paid': {
        out: {
            student: { student_id: 'stu-paid', student_code: 'S-PAID', admission_no: 'A-2', student_name: 'Diya Paid', admission_date: '2026-06-01', current_enrollment: { academic_year_id: 'ay-10mo', academic_year_code: '2026-27', class_name: 'Class 1' } },
            summary: { total_outstanding: '0.00', previous_session_outstanding: '0.00' },
            invoices: [],
        },
        stmt: {
            student: { id: 'stu-paid', admission_date: '2026-06-01' },
            summary: { current_demand: '2700.00', total_collected: '2700.00', total_adjusted: '0.00', total_settled: '2700.00', total_outstanding: '0.00' },
            invoices: [
                { id: 'inv-p1', invoice_id: 'inv-p1', invoice_no: 'INV-P1', academic_year_id: 'ay-10mo', academic_year_code: '2026-27', billing_period: '2026-12', total_amount: '2700.00', paid_amount: '2700.00', adjusted_amount: '0.00', outstanding_amount: '0.00', status: 'PAID' },
            ],
        },
    },
    // 3. Zero-billed student (no invoices ever generated)
    'stu-unbilled': {
        out: {
            student: { student_id: 'stu-unbilled', student_code: 'S-NEW', admission_no: 'A-3', student_name: 'Kiran New', admission_date: '2026-06-01', current_enrollment: { academic_year_id: 'ay-10mo', academic_year_code: '2026-27', class_name: 'Class 1' } },
            summary: { total_outstanding: '0.00', previous_session_outstanding: '0.00' },
            invoices: [],
        },
        stmt: {
            student: { id: 'stu-unbilled', admission_date: '2026-06-01' },
            summary: { current_demand: '0.00', total_collected: '0.00', total_adjusted: '0.00', total_settled: '0.00', total_outstanding: '0.00' },
            invoices: [],
        },
    },
    // 4. Incomplete/missing API data student (must NOT show Zero Due)
    'stu-missing-data': {
        out: {
            student: { student_id: 'stu-missing-data', student_code: 'S-MISS', admission_no: 'A-4', student_name: 'Missing Sum' },
            summary: {},
            invoices: [],
        },
        stmtError: 503,
    },
    // 5. Slow prior student for stale response test
    'stu-slow': {
        delay: true,
        out: {
            student: { student_id: 'stu-slow', student_code: 'S-SLOW', admission_no: 'A-5', student_name: 'Old Slow Student', current_enrollment: { academic_year_id: 'ay-10mo', academic_year_code: '2026-27' } },
            summary: { total_outstanding: '9999.00', previous_session_outstanding: '0.00' },
            invoices: [{ invoice_id: 'inv-slow', invoice_no: 'INV-SLOW', billing_period: '2026-12', total_amount: '9999.00', paid_amount: '0.00', adjusted_amount: '0.00', remaining_amount: '9999.00', status: 'UNPAID' }],
        },
        stmt: { student: { id: 'stu-slow' }, summary: { total_outstanding: '9999.00' }, invoices: [] },
    },
};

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
                    // Intentionally a 10-month session (Jun 2026 - Mar 2027) & ONLY Dec configured -> verifies non-hardcoded session enumeration & missing config distinction!
                    academic_sessions: [
                        { id: 'ay-10mo', year_code: '2026-27', name: '2026-27', status: 'ACTIVE', start_date: '2026-06-01', end_date: '2027-03-31' },
                        { id: 'ay-prev', year_code: '2025-26', name: '2025-26', status: 'COMPLETED', start_date: '2025-04-01', end_date: '2026-03-31' },
                    ],
                    classes: [{ id: 'c1', code: 'C1', name: 'Class 1' }],
                    sections: [],
                    fee_heads: [],
                    billing_periods: [
                        { id: 'bp-dec', academic_year_id: 'ay-10mo', period_code: '2026-12', name: 'December 2026', period_type: 'MONTHLY', start_date: '2026-12-01', end_date: '2026-12-31', due_date: '2026-12-25', is_active: true },
                    ],
                },
            }),
        };
    }
    const mOut = u.match(/\/payments\/students\/([^/]+)\/outstanding/);
    if (mOut) {
        const fx = stuFixtures[mOut[1]];
        if (fx.delay) await new Promise((res) => slowDelayResolvers.push(res));
        return { ok: true, status: 200, json: async () => ({ success: true, data: fx.out }) };
    }
    const mFam = u.match(/\/payments\/students\/([^/]+)\/family/);
    if (mFam) return { ok: true, status: 200, json: async () => ({ success: true, data: { guardian_groups: [] } }) };
    const mAdv = u.match(/\/payments\/students\/([^/]+)\/advances/);
    if (mAdv) return { ok: true, status: 200, json: async () => ({ success: true, data: { available_advance_balance: '0.00' } }) };
    const mStmt = u.match(/\/billing\/students\/([^/]+)\/statement/);
    if (mStmt) {
        const fx = stuFixtures[mStmt[1]];
        if (fx.stmtError) return { ok: false, status: fx.stmtError, json: async () => ({ success: false, error: { message: 'Unavailable' } }) };
        return { ok: true, status: 200, json: async () => ({ success: true, data: fx.stmt }) };
    }
    if (u.startsWith('/api/desktop/erp/payments/guardians/grd-1/outstanding')) {
        return {
            ok: true, status: 200,
            json: async () => ({
                success: true,
                data: {
                    guardian: { guardian_id: 'grd-1', full_name: 'Parent Guardian' },
                    family_payment_eligible: true,
                    students: [
                        { student_id: 'stu-fam-1', student_code: 'SF-1', admission_no: 'AF-1', student_name: 'Child One', current_enrollment: { academic_year_id: 'ay-10mo', academic_year_code: '2026-27' }, summary: { total_outstanding: '1200.00' }, invoices: [{ invoice_id: 'inv-f1', invoice_no: 'INV-F1', billing_period: '2026-12', due_date: '2026-12-10', total_amount: '1200.00', paid_amount: '0.00', adjusted_amount: '0.00', remaining_amount: '1200.00', status: 'UNPAID' }] },
                        { student_id: 'stu-fam-2', student_code: 'SF-2', admission_no: 'AF-2', student_name: 'Child Two', current_enrollment: { academic_year_id: 'ay-10mo', academic_year_code: '2026-27' }, summary: { total_outstanding: '800.00' }, invoices: [{ invoice_id: 'inv-f2', invoice_no: 'INV-F2', billing_period: '2026-12', due_date: '2026-12-10', total_amount: '800.00', paid_amount: '0.00', adjusted_amount: '0.00', remaining_amount: '800.00', status: 'UNPAID' }] },
                    ],
                },
            }),
        };
    }
    if (u === '/api/desktop/erp/payments/preview') {
        return {
            ok: true, status: 200,
            json: async () => ({
                success: true,
                data: {
                    preview_id: 'prev-adv-1', preview_hash: 'h-1',
                    total_amount: body.total_amount,
                    allocated_amount: (body.allocations && body.allocations.length) ? body.allocations[0].amount : '0.00',
                    advance_amount: body.create_advance_for_excess ? body.total_amount : '0.00',
                    allocations: body.allocations || [],
                },
            }),
        };
    }
    if (u === '/api/desktop/erp/payments') {
        return { ok: true, status: 200, json: async () => ({ success: true, data: { payment: { payment_no: 'PAY-ADV-1' }, receipt: { receipt_id: 'rct-adv-1', receipt_no: 'RCP-ADV-1' } } }) };
    }
    return { ok: true, status: 200, json: async () => ({ success: true, data: {} }) };
};

vm.runInThisContext(fs.readFileSync(process.argv[1], 'utf8'));
vm.runInThisContext(fs.readFileSync(process.argv[2], 'utf8'));

(async () => {
    // Fix "current month" check deterministically if real wall clock isn't Dec 2026; check current behavior!
    await window.FeeUI.initFeeManagement();

    // Test 1: 10-month session renders ALL 10 months (Jun 2026..Mar 2027), NOT just December 2026!
    await window.FeeUI.selectStudentForCollect('stu-multi');
    const cal1 = els.get('cf_fee_calendar').innerHTML;
    assert.ok(cal1.includes('June 2026') && cal1.includes('2026-06'));
    assert.ok(cal1.includes('March 2027') && cal1.includes('2027-03'));
    assert.ok(cal1.includes('NOT APPLICABLE'), 'Jun/Jul before 2026-08-01 admission must be NOT APPLICABLE');
    assert.ok(cal1.includes('September 2026') && cal1.includes('PAID'));
    assert.ok(cal1.includes('October 2026') && cal1.includes('PARTIAL'));
    assert.ok(cal1.includes('December 2026') && cal1.includes('UNPAID'));
    assert.ok(cal1.includes('Billing period not configured yet'), 'Unconfigured months must distinguish missing config');
    assert.ok(cal1.includes('Previous Session Dues'), '2025-26 arrears must render separately');

    // Session switcher renders both 2026-27 and 2025-26; switching shows 2025-26 calendar cleanly!
    window.FeeUI.switchCalendarSession('stu-multi', 'ay-prev');
    assert.ok(els.get('cf_fee_calendar').innerHTML.includes('2025-26'));
    window.FeeUI.switchCalendarSession('stu-multi', 'ay-10mo');

    // Independent fee-head breakdown toggle works without toggling invoice selection
    const allocBeforeExpand = window.FeeUI.state.allocMap['inv-dec'];
    const evtStopMock = { stopPropagationCalled: false, stopPropagation() { this.stopPropagationCalled = true; } };
    window.FeeUI.toggleCalendarPeriodDetail('cf_cal_detail_cal_stu-multi_2026-12', 'cal_stu-multi_2026-12', evtStopMock);
    assert.strictEqual(evtStopMock.stopPropagationCalled, true);
    assert.strictEqual(window.FeeUI.state.allocMap['inv-dec'], allocBeforeExpand);
    assert.ok(window.FeeUI.state.expandedCalKeys.has('cal_stu-multi_2026-12'));

    // Test 2: Quick Selection modes + Custom Month Selection checkboxes
    window.FeeUI.quickSelectFees('PREV_DUES');
    assert.strictEqual(window.FeeUI.state.allocMap['inv-prev-ay'], '500.00');
    assert.strictEqual(window.FeeUI.state.allocMap['inv-oct'], '700.00');
    assert.strictEqual(window.FeeUI.state.allocMap['inv-dec'], '0.00');

    window.FeeUI.quickSelectFees('CUSTOM');
    assert.strictEqual(els.get('cf_total_received').value, '0.00');
    const customHtml = els.get('cf_custom_months_bar').innerHTML;
    assert.ok(customHtml.includes('October 2026') && customHtml.includes('PARTIAL'));
    assert.ok(customHtml.includes('December 2026') && customHtml.includes('UNPAID'));
    assert.ok(customHtml.includes('data-period="2026-09" disabled'), 'PAID month must be disabled in Custom Selection');
    assert.ok(customHtml.includes('data-period="2027-01" disabled'), 'NOT YET BILLED month must be disabled in Custom Selection');

    // Multi-month selection in Custom Mode: pick Oct (700) + Dec (1700) -> 2400.00 total!
    window.FeeUI.toggleCustomMonthCheck('inv-oct', '700.00', true);
    window.FeeUI.toggleCustomMonthCheck('inv-dec', '1700.00', true);
    assert.strictEqual(els.get('cf_total_received').value, '2400.00');

    // Test 3: Single Auto-Allocate oldest due date first -> entering 1000 gives Oct 700 (oldest due 2026-10-10) + Dec 300 (remaining)!
    els.get('cf_total_received').value = '1000';
    window.FeeUI.onPrimaryAmountInput();
    assert.strictEqual(window.FeeUI.state.allocMap['inv-oct'], '700.00');
    assert.strictEqual(window.FeeUI.state.allocMap['inv-dec'], '300.00');
    assert.strictEqual(window.FeeUI.state.allocMap['inv-prev-ay'], '0.00');

    // Manual override preserved when editing single row
    window.FeeUI.onAllocInputChange('inv-dec', '250.00');
    assert.strictEqual(window.FeeUI.state.allocMap['inv-dec'], '250.00');

    // Test 4: Zero Outstanding — Fully Paid (2700 settled, 0 due)
    els.get('fee-alert').textContent = '';
    await window.FeeUI.selectStudentForCollect('stu-paid');
    assert.strictEqual(els.get('fee-alert').textContent, '', 'Loading zero-due paid student must NOT fire error toast');
    assert.ok(els.get('cf_zero_due_panel').innerHTML.includes('No Outstanding Fee Bills'));
    assert.ok(els.get('cf_zero_due_panel').innerHTML.includes('INR 2700.00 settled'));
    assert.strictEqual(els.get('cf_total_received').disabled, true);
    assert.strictEqual(els.get('cf_preview_btn').disabled, true);
    assert.strictEqual(els.get('cf_auto_alloc_btn').disabled, true);
    assert.strictEqual(qsButtons[0].disabled, true);

    // Explicit separate Advance Fee workflow when zero due
    window.FeeUI.toggleZeroDueAdvanceForm(true);
    assert.strictEqual(els.get('cf_explicit_advance_box').style.display, 'block');
    els.get('cf_adv_only_amount').value = '500';
    els.get('cf_adv_only_payer').value = 'Diya Parent';
    els.get('cf_adv_only_confirm').checked = false;
    await window.FeeUI.previewAdvanceOnlyDeposit();
    assert.strictEqual(calls.filter((c) => c.url === '/api/desktop/erp/payments/preview').length, 0, 'Must require explicit advance confirmation');
    els.get('cf_adv_only_confirm').checked = true;
    await window.FeeUI.previewAdvanceOnlyDeposit();
    const advPrev = calls.filter((c) => c.url === '/api/desktop/erp/payments/preview').pop();
    assert.strictEqual(advPrev.body.create_advance_for_excess, true);
    assert.strictEqual(advPrev.body.allocations.length, 0);
    els.get('cf_adv_only_verified').checked = true;
    await window.FeeUI.confirmAdvanceOnlyDeposit();
    assert.ok(els.get('fee-alert').textContent.includes('RCP-ADV-1'));

    // Test 5: Zero Billed student distinguished clearly from All Fees Paid
    await window.FeeUI.selectStudentForCollect('stu-unbilled');
    assert.ok(els.get('cf_zero_due_panel').innerHTML.includes('No fee bills have been generated yet'));
    assert.ok(els.get('cf_invoices_box').innerHTML.includes('Not Yet Billed'));

    // Test 6: Missing API data NEVER treated as zero dues!
    await window.FeeUI.selectStudentForCollect('stu-missing-data');
    assert.strictEqual(window.FeeUI.state.zeroOutstandingLocked, false);
    assert.ok(els.get('cf_zero_due_panel').innerHTML.includes('Live Fee Balance Incomplete'));
    assert.ok(els.get('cf_fee_calendar').innerHTML.includes('statement endpoint unavailable'));

    // Test 7: Family collection + custom selection across siblings
    await window.FeeUI.selectGuardianGroup('grd-1');
    assert.strictEqual(els.get('cf_total_received').value, '2000.00');
    assert.strictEqual(window.FeeUI.state.collectMode, 'FAMILY');

    // Test 8: Stale async response protection (slow request arrives AFTER fast request)
    const slowP = window.FeeUI.selectStudentForCollect('stu-slow');
    const fastP = window.FeeUI.selectStudentForCollect('stu-multi');
    await fastP;
    assert.strictEqual(window.FeeUI.state.collectStudents[0].student_id, 'stu-multi');
    // Now resolve the delayed stu-slow response -> MUST be ignored!
    while (slowDelayResolvers.length) slowDelayResolvers.shift()();
    await slowP;
    assert.strictEqual(window.FeeUI.state.collectStudents[0].student_id, 'stu-multi', 'Stale response must NEVER overwrite current student');
    assert.strictEqual(window.FeeUI.state.allocMap['inv-slow'], undefined);

    console.log('ALL_4G11_BEHAVIOR_OK');
})().catch((e) => { console.error(e); process.exit(1); });
"""
    proc = subprocess.run([node, "-e", harness, docs_js, fee_js], capture_output=True, text=True, timeout=20)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "ALL_4G11_BEHAVIOR_OK" in proc.stdout
