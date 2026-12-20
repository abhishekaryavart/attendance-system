"""Step 14.4G.17B offline desktop UI, proxy RBAC & JS behavior tests for student supplementary charges."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from unittest.mock import patch

import pytest
from flask import Flask, render_template

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from desktop_app.main import app as desktop_app  # noqa: E402

SCHOOL_ID = "22222222-2222-2222-2222-222222222222"


@pytest.fixture()
def client():
    desktop_app.config["TESTING"] = True
    with desktop_app.test_client() as c:
        yield c


def _login_session(client, role: str):
    with client.session_transaction() as sess:
        sess.clear()
        sess["role"] = role
        sess["school_id"] = SCHOOL_ID
        sess["erp_jwt"] = "erp-tok"
        sess["erp_exp"] = 9999999999.0
        sess["auth_source"] = "ERP_CASHIER" if role == "CASHIER" else "LEGACY_EXCHANGE"
        if role != "CASHIER":
            sess["admin_jwt"] = "legacy-tok"
        sess["admin_user"] = {"id": "33333333-3333-4333-8333-333333333331", "full_name": f"User {role}", "role": role}
        sess["erp_identity"] = {"user_id": "33333333-3333-4333-8333-333333333331", "school_id": SCHOOL_ID, "role": role, "school_code": "ES5-1002"}
        sess["erp_access"] = _access_ok()
        sess["erp_access_fetched_at"] = 9999999999.0
        sess["_desktop_csrf_token"] = "csrf-14g17b"


CSRF_HDRS = {"X-CSRF-Token": "csrf-14g17b"}


def _access_ok():
    return {
        "school": {"id": SCHOOL_ID, "school_code": "ES5-1002", "school_name": "Staging ES5-1002"},
        "subscriptions": {"ATTENDANCE": {"is_valid": True, "effective_status": "ACTIVE"}, "ERP": {"is_valid": True, "effective_status": "ACTIVE"}},
        "modules": {k: {"module_key": k, "effective_enabled": True} for k in ("BILLING", "PAYMENTS", "STUDENTS", "ADMISSION")},
    }


def _node_or_skip() -> str:
    exe = shutil.which("node")
    if not exe:
        pytest.skip("Node.js not available in PATH")
    return exe


def test_desktop_proxy_rbac_and_fail_closed_older_backend(client):
    # Regular Teacher blocked on supplementary routes
    _login_session(client, "TEACHER")
    r_t = client.post("/api/desktop/erp/billing/invoices/supplementary/preview", json={}, headers=CSRF_HDRS)
    assert r_t.status_code == 403

    # Cashier allowed on supplementary routes, but still blocked on fee-heads POST and invoice VOID
    _login_session(client, "CASHIER")
    with patch("desktop_app.erp_routes.erp_client.request", return_value={"ok": True, "status_code": 200, "data": {"preview_id": "p1"}}):
        r_c = client.post("/api/desktop/erp/billing/invoices/supplementary/preview", json={"amount": "300.00"}, headers=CSRF_HDRS)
        assert r_c.status_code == 200
    r_c_head = client.post("/api/desktop/erp/billing/fee-heads", json={"name": "Fake"}, headers=CSRF_HDRS)
    assert r_c_head.status_code == 403
    r_c_void = client.post("/api/desktop/erp/billing/invoices/11111111-1111-4111-8111-111111111111/void", json={"reason": "no"}, headers=CSRF_HDRS)
    assert r_c_void.status_code == 403

    # Older staging backend 404 fails closed cleanly
    _login_session(client, "TEACHER_ADMIN")
    with patch("desktop_app.erp_routes.erp_client.request", return_value={"ok": False, "status_code": 404, "error": {"code": "NOT_FOUND", "message": "Not found"}}):
        r_404 = client.post("/api/desktop/erp/billing/invoices/supplementary/generate", json={"preview_id": "p1"}, headers=CSRF_HDRS)
        assert r_404.status_code == 404
        assert r_404.get_json()["success"] is False

    # Check rendered pages expose capabilities cleanly
    with patch("desktop_app.erp_routes.erp_client.fetch_effective_access", return_value=_access_ok()), \
         patch("desktop_app.erp_routes.erp_client.fetch_readiness", return_value={"ready": True}):
        r_stu = client.get("/erp/students")
        assert r_stu.status_code == 200
        html_stu = r_stu.get_data(as_text=True)
        assert "supp-charge-modal" in html_stu
        assert "erp_supplementary_charge.js" in html_stu
        assert "supplementary_charges: true" in html_stu

        _login_session(client, "TEACHER")
        r_stu_t = client.get("/erp/students")
        assert "supplementary_charges: false" in r_stu_t.get_data(as_text=True)


def test_js_workflows_modal_zero_due_refresh_multi_charge_and_receipt_description():
    node = _node_or_skip()
    app = Flask(
        __name__,
        template_folder=os.path.join(ROOT_DIR, "desktop_app", "templates"),
        static_folder=os.path.join(ROOT_DIR, "desktop_app", "static"),
    )
    with app.app_context():
        html = render_template(
            "_erp_fee_management.html",
            bill_caps={"structures_write": True, "heads_write": True, "periods_write": True, "policies_write": True, "invoices_bulk": True, "invoices_generate": True, "invoices_void": True, "concessions_approve": True, "reports_finance": True, "supplementary_charges": True},
            pay_caps={"collect": True, "advance_utilize": True, "refund_request": True, "refund_approve": True, "refund_complete": True, "reversal_manage": True, "cheque_collect": True, "cheque_manage": True, "reports_read": True, "closings_submit": True, "closings_approve": True, "files_read": True},
            erp_grace_read_only=False,
            initial_section="collect",
            payment_modes=[{"code": "CASH", "label": "Cash"}],
        )
    assert "supp-charge-modal" in html

    supp_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_supplementary_charge.js")
    fee_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_fee_management.js")
    docs_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_documents.js")

    harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

function makeEl(id, extra) {
    return Object.assign({
        id, value: '', innerHTML: '', textContent: '', checked: false, disabled: false, readOnly: false,
        style: { display: '', background: '', borderColor: '', opacity: '' }, dataset: {}, options: [], selectedIndex: 0,
        classList: { _s: new Set(['btn', 'btn-secondary']), add(...xs){ xs.forEach(x=>this._s.add(x)); }, remove(...xs){ xs.forEach(x=>this._s.delete(x)); }, contains(x){ return this._s.has(x); } },
        addEventListener() {}, removeAttribute() {},
    }, extra || {});
}

const domIds = [
    'supp-charge-modal','sup_alert','sup_student_picker_wrap','sup_student_sel','sup_student_readonly',
    'sup_ay','sup_period','sup_head','sup_amount','sup_desc','sup_reason','sup_preview_box','sup_success_box',
    'sup_preview_btn','sup_confirm_btn','sup_open_collect_btn',
    'fee-alert','fee-offline-banner','fee-offline-detail','fee-cache-badge',
    'cf-live-area','cf-selected-card','cf_stu_photo','cf_stu_photo_fallback','cf_stu_summary',
    'cf_family_controls','cf_dues_kpis','cf_fee_calendar','cf_zero_due_panel','cf_normal_collect_wrap',
    'cf_total_received','cf_auto_alloc_btn','cf_alloc_summary_bar','cf_quick_select_bar','cf_custom_months_bar',
    'cf_invoices_box','cf_normal_pay_form','cf_mode','cf_payer','cf_ref','cf_bank_name','cf_other_desc',
    'cf_remarks','cf_cheque_wrap','cf_advance_wrap','cf_advance_amount_display','cf_advance_student',
    'cf_advance_confirm','cf_manual_verified','cf_preview_btn','cf_confirm_btn','cf_reconcile_btn','cf-preview-box',
    'cf_explicit_advance_box','cf_adv_only_student','cf_adv_only_amount','cf_adv_only_mode','cf_adv_only_payer',
    'cf_adv_only_ref','cf_adv_only_confirm','cf_adv_only_preview_btn','cf_adv_only_confirm_btn','cf-adv-only-preview-box',
];
const domMap = {};
domIds.forEach((id) => { domMap[id] = makeEl(id); });

let scenarioInvoices = [];
let generateCalls = 0;
let lastPreviewPayload = null;
let lastGeneratePayload = null;
let fail404 = false;

const _resp = (ok, status, obj) => {
    const raw = JSON.stringify(obj);
    return { ok, status, text: async () => raw, json: async () => JSON.parse(raw) };
};

const fetchMock = async (url, opts) => {
    const u = String(url);
    const bodyArg = opts && opts.body ? JSON.parse(opts.body) : {};
    if (u.includes('/billing/invoices/supplementary/preview')) {
        if (fail404) return _resp(false, 404, { ok: false, success: false, error: { code: 'NOT_FOUND', message: 'Not found' } });
        lastPreviewPayload = bodyArg;
        const amt = Number(bodyArg.amount || 0).toFixed(2);
        const existingPeriodOut = scenarioInvoices.reduce((a, i) => a + Number(i.outstanding_amount || 0), 0);
        return _resp(true, 200, {
            ok: true, success: true,
            data: {
                preview_id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb' + (generateCalls + 1),
                preview_hash: 'a'.repeat(64),
                academic_year_code: '2026-27',
                billing_period: '2026-12',
                billing_period_name: 'December 2026',
                fee_head: { id: bodyArg.fee_head_id, name: 'Activity Fee' },
                description: bodyArg.description,
                amount: amt,
                reason: bodyArg.reason || null,
                existing_period_outstanding: existingPeriodOut.toFixed(2),
                additional_charge_amount: amt,
                revised_period_outstanding: (existingPeriodOut + Number(amt)).toFixed(2),
                revised_total_outstanding: (existingPeriodOut + Number(amt)).toFixed(2),
            },
        });
    }
    if (u.includes('/billing/invoices/supplementary/generate')) {
        if (fail404) return _resp(false, 404, { ok: false, success: false, error: { code: 'NOT_FOUND', message: 'Not found' } });
        generateCalls += 1;
        lastGeneratePayload = bodyArg;
        const amt = lastPreviewPayload ? Number(lastPreviewPayload.amount).toFixed(2) : '300.00';
        const inv = {
            id: 'inv-supp-' + generateCalls,
            invoice_no: 'ES5-1002-INV-00001' + generateCalls,
            billing_period: '2026-12',
            academic_year_id: 'ay-1',
            academic_year_code: '2026-27',
            billing_period_start_date: '2026-12-01',
            billing_period_end_date: '2026-12-31',
            due_date: '2026-12-10',
            total_amount: amt,
            paid_amount: '0.00',
            adjusted_amount: '0.00',
            outstanding_amount: amt,
            remaining_amount: amt,
            status: 'ISSUED',
            period_bucket: 'CURRENT_MONTH',
            is_current_month: true,
            classification_metadata_complete: true,
            items: [{ fee_head_name: 'Activity Fee', description: lastPreviewPayload.description, fee_frequency: 'CUSTOM', net_amount: amt }],
        };
        scenarioInvoices.push(inv);
        return _resp(true, 201, { ok: true, success: true, data: { invoice: inv, invoices: [inv] } });
    }
    if (u.includes('/payments/students/stu-1/outstanding')) {
        const tot = scenarioInvoices.reduce((a, i) => a + Number(i.outstanding_amount || 0), 0).toFixed(2);
        return _resp(true, 200, {
            ok: true, success: true,
            data: {
                student: { student_id: 'stu-1', student_name: 'Deepak Kumar', student_code: 'ES5-1002-S-0001', current_enrollment: { academic_year_id: 'ay-1', academic_year_code: '2026-27', class_name: 'CLASS1', section_name: 'A' } },
                total_outstanding: tot,
                summary: { total_outstanding: tot, previous_dues_outstanding: '0.00', current_month_outstanding: tot, total_payable_outstanding: tot, upcoming_outstanding: '0.00', classification_complete: true },
                invoices: scenarioInvoices.filter((i) => Number(i.outstanding_amount) > 0),
            },
        });
    }
    if (u.includes('/payments/students/stu-1/advances')) {
        return _resp(true, 200, { ok: true, success: true, data: { total_available_balance: '0.00', available_credits: [] } });
    }
    if (u.includes('/billing/students/stu-1/statement')) {
        const totBilled = scenarioInvoices.reduce((a, i) => a + Number(i.total_amount || 0), 0).toFixed(2);
        const totPaid = scenarioInvoices.reduce((a, i) => a + Number(i.paid_amount || 0), 0).toFixed(2);
        const totOut = scenarioInvoices.reduce((a, i) => a + Number(i.outstanding_amount || 0), 0).toFixed(2);
        return _resp(true, 200, {
            ok: true, success: true,
            data: {
                summary: {
                    current_demand: totBilled,
                    total_collected: totPaid,
                    total_settled: totPaid,
                    total_outstanding: totOut,
                    advance_credit: '0.00',
                    previous_dues_outstanding: '0.00',
                    current_month_outstanding: totOut,
                    total_payable_outstanding: totOut,
                    upcoming_outstanding: '0.00',
                    classification_complete: true,
                },
                invoices: scenarioInvoices,
            },
        });
    }
    if (u.includes('/payments/students/stu-1/family')) {
        return _resp(true, 200, { ok: true, success: true, data: { guardians: [], guardian_groups: [] } });
    }
    return _resp(true, 200, { ok: true, success: true, data: {} });
};

// Capture jsPDF autoTable rows to assert Receipt PDF renders custom charge description
const pdfTables = [];
const sandbox = {
    window: {
        location: { href: '', search: '' },
        FEE_MGMT_CFG: {
            billCaps: { structures_write: true, heads_write: true, invoices_generate: true, supplementary_charges: true },
            payCaps: { collect: true, advance_utilize: true, files_read: false },
            graceReadOnly: false,
            initialSection: 'collect',
            paymentModes: [{ code: 'CASH', label: 'Cash' }],
        },
        jspdf: {
            jsPDF: function () {
                return {
                    internal: { pageSize: { getWidth: () => 210, getHeight: () => 297 }, getNumberOfPages: () => 1 },
                    setFontSize(){}, setFont(){}, setTextColor(){}, setDrawColor(){}, setFillColor(){},
                    line(){}, rect(){}, roundedRect(){}, text(){}, addImage(){}, addPage(){}, setPage(){}, save(){},
                    getTextWidth: (t) => String(t).length * 2,
                    splitTextToSize: (t) => [String(t)],
                    autoTable: (opts) => { pdfTables.push(opts); },
                    lastAutoTable: { finalY: 120 },
                };
            },
        },
        ErpCentralCache: {
            getMaster: async () => ({
                academic_sessions: [{ id: 'ay-1', year_code: '2026-27', name: '2026-27', status: 'ACTIVE', start_date: '2026-04-01', end_date: '2027-03-31' }],
                billing_periods: [{ id: 'bp-dec', academic_year_id: 'ay-1', period_code: '2026-12', name: 'December 2026', start_date: '2026-12-01', end_date: '2026-12-31', is_active: true }],
                fee_heads: [{ id: 'fh-act', head_code: 'ACT', name: 'Activity Fee', category: 'OTHER', frequency: 'CUSTOM', is_active: true }],
            }),
            getStatus: async () => ({ stage1_ready: true, stage2_ready: true }),
            searchStudents: async () => [],
        },
    },
    document: {
        getElementById: (id) => domMap[id] || null,
        querySelector: () => null,
        querySelectorAll: () => [],
        addEventListener: () => {},
    },
    fetch: fetchMock,
    navigator: {},
    URLSearchParams,
    Date,
    Intl,
    crypto: { randomUUID: () => '11112222-3333-4444-8555-666677778888' },
    setTimeout,
    clearTimeout,
    console,
};
sandbox.window.window = sandbox.window;
sandbox.window.document = sandbox.document;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync('__DOCS_JS__', 'utf8'), sandbox);
vm.runInContext(fs.readFileSync('__SUPP_JS__', 'utf8'), sandbox);
vm.runInContext(fs.readFileSync('__FEE_JS__', 'utf8'), sandbox);

(async () => {
    const FeeUI = sandbox.window.FeeUI;
    const Modal = sandbox.window.ErpSuppChargeModal;
    assert(FeeUI && typeof FeeUI.openAddSupplementaryCharge === 'function', 'FeeUI.openAddSupplementaryCharge missing');
    assert(Modal && typeof Modal.open === 'function', 'ErpSuppChargeModal missing');

    // Scenario B entry: Zero outstanding initially (December ₹1,200 already PAID)
    scenarioInvoices = [{
        id: 'inv-paid-dec', invoice_no: 'ES5-1002-INV-000001', billing_period: '2026-12',
        academic_year_id: 'ay-1', academic_year_code: '2026-27', billing_period_start_date: '2026-12-01', billing_period_end_date: '2026-12-31',
        due_date: '2026-12-10', total_amount: '1200.00', paid_amount: '1200.00', adjusted_amount: '0.00', outstanding_amount: '0.00', remaining_amount: '0.00',
        status: 'PAID', period_bucket: 'CURRENT_MONTH', is_current_month: true, classification_metadata_complete: true,
        items: [{ fee_head_name: 'Tuition Fee', description: 'Tuition Fee', fee_frequency: 'MONTHLY', net_amount: '1200.00' }],
    }];
    await FeeUI.selectStudentForCollect('stu-1');
    assert.strictEqual(FeeUI.state.zeroOutstandingLocked, true, 'Zero outstanding must lock initially');
    assert(domMap.cf_zero_due_panel.innerHTML.includes('openAddSupplementaryCharge'), 'Zero due panel must include + Add Additional Charge button');

    // Add Activity Charge ₹300 + confirm -> Collect Fee automatically unlocks & refreshes ₹300 payable!
    await FeeUI.openAddSupplementaryCharge();
    domMap.sup_ay.value = 'ay-1';
    domMap.sup_period.value = 'bp-dec';
    domMap.sup_head.value = 'fh-act';
    domMap.sup_desc.value = 'December Science Picnic Fee';
    domMap.sup_amount.value = '300.00';
    domMap.sup_reason.value = 'Student picnic';
    await Modal.preview();
    assert.strictEqual(domMap.sup_confirm_btn.style.display, 'inline-block');
    assert(domMap.sup_preview_box.innerHTML.includes('INR 300.00'));
    await Modal.confirm();
    assert.strictEqual(generateCalls, 1);
    assert.strictEqual(FeeUI.state.zeroOutstandingLocked, false, 'Normal collection must unlock once ₹300 charge is issued');
    assert(domMap.cf_dues_kpis.innerHTML.includes('300.00'), 'KPIs must reflect ₹300.00 payable');

    // Scenario A + C: Add Picnic ₹200 while previous bills unpaid -> total updates to ₹500
    domMap.sup_desc.value = 'Annual Day Costume Charge';
    domMap.sup_amount.value = '200.00';
    await Modal.preview();
    // Editing input invalidates stale preview
    domMap.sup_amount.value = '250.00';
    Modal.invalidatePreview();
    assert.strictEqual(domMap.sup_confirm_btn.style.display, 'none', 'Editing field must invalidate preview');
    await Modal.preview();
    await Modal.confirm();
    assert.strictEqual(generateCalls, 2);
    assert(domMap.cf_dues_kpis.innerHTML.includes('550.00'), 'Revised total (300 + 250 = 550) must render cleanly');

    // Scenario D: Older staging backend 404 fails closed without creating bill
    fail404 = true;
    await Modal.open({ student: { id: 'stu-1', full_name: 'Deepak Kumar', student_code: 'ES5-1002-S-0001' } });
    domMap.sup_desc.value = 'Legacy Staging Test';
    domMap.sup_amount.value = '100.00';
    await Modal.preview();
    assert.strictEqual(domMap.sup_alert.style.display, 'block');
    assert(domMap.sup_alert.textContent.includes('not available on the connected ERP backend'), 'Older backend must fail closed cleanly');
    assert.strictEqual(domMap.sup_confirm_btn.style.display, 'none');

    // Scenario D: Receipt PDF displays custom description alongside fee_head_name & keeps receipt clean
    await sandbox.window.ErpDocs.exportReceiptPDF({
        school: { school_name: 'Staging ES5-1002', has_historical_branding_snapshot: false, branding: {} },
        receipt: {
            receipt_no: 'ES5-1002-RCP-000010',
            issued_at: '2026-12-19T08:00:00Z',
            payment_mode: 'CASH',
            received_amount: '300.00',
            applied_to_fees_amount: '300.00',
            student: { student_name: 'Deepak Kumar', student_code: 'ES5-1002-S-0001', current_class: 'CLASS1', current_section: 'A', current_academic_session: '2026-27' },
            allocations: [{
                invoice_no: 'ES5-1002-INV-000011',
                billing_period: '2026-12',
                academic_year_code: '2026-27',
                allocated_amount: '300.00',
                fee_particulars: [{
                    fee_head_name: 'Activity Fee',
                    description: 'December Science Picnic Fee',
                    fee_frequency: 'CUSTOM',
                    billing_period: '2026-12',
                }],
            }],
        },
        current_status: {},
    }, 'test_supp_receipt.pdf');
    const lastTable = pdfTables[pdfTables.length - 1];
    assert(lastTable && lastTable.body && lastTable.body[0], 'Receipt PDF particulars table missing');
    const headsCol = String(lastTable.body[0][3]);
    assert(headsCol.includes('Activity Fee — December Science Picnic Fee'), 'Custom description must appear alongside fee head name in Receipt PDF: ' + headsCol);

    console.log('ALL_JS_SUPPLEMENTARY_CHECKS_PASSED');
})().catch((e) => { console.error(e); process.exit(1); });
""".replace("__DOCS_JS__", docs_js.replace("\\", "\\\\")).replace("__SUPP_JS__", supp_js.replace("\\", "\\\\")).replace("__FEE_JS__", fee_js.replace("\\", "\\\\"))

    proc = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "ALL_JS_SUPPLEMENTARY_CHECKS_PASSED" in proc.stdout
