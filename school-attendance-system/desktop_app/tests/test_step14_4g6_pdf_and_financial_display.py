"""Step 14.4G.6 desktop verification: Invoice PDF mappings, settled breakdown, advance history & session preservation."""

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
        sess["_desktop_csrf_token"] = "csrf-4g6"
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


def test_billing_template_shows_partial_status_and_full_financial_columns():
    client = desktop_app.test_client()
    _seed_admin(client)
    with patch("desktop_app.erp_client.requests.Session.request", return_value=_ok({"status": "ready", "applied_migrations": 19})):
        resp = client.get("/erp/billing")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert '<option value="PARTIAL">PARTIAL</option>' in html
    for col in ("Total Bill", "Cash/Online Paid", "Advance Adjusted", "Total Settled", "Outstanding"):
        assert col in html


def test_export_invoice_pdf_maps_document_data_fields_and_avoids_silent_zeros():
    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not available in PATH")

    js_path = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_documents.js")
    harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

let texts = [];
let tables = [];
let savedFilename = null;

class FakeJsPDF {
    constructor() {
        this.internal = { pageSize: { getWidth: () => 210, getHeight: () => 297 }, getNumberOfPages: () => 1 };
    }
    setFontSize() {}
    setTextColor() {}
    setDrawColor() {}
    line() {}
    text(str) { texts.push(String(str)); }
    autoTable(opts) {
        tables.push(opts);
        this.lastAutoTable = { finalY: (opts.startY || 50) + 30 };
    }
    save(name) { savedFilename = name; }
}

const sandbox = {
    console, Promise, String, Array, Math, parseInt, RegExp, URLSearchParams,
    window: { jspdf: { jsPDF: FakeJsPDF } },
    alert(msg) { throw new Error('Unexpected alert: ' + msg); },
    fetch: async () => ({ ok: false, status: 404 }),
};
sandbox.window.window = sandbox.window;
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);

(async () => {
    // 1. Authoritative ES5-1002-INV-000001 document-data payload
    const docData = {
        document_metadata: { presentation_copy_notice: 'Presentation copy' },
        school: {
            school_id: 's1',
            school_name: 'IndicPro Model School',
            udise_code: '09123456789',
            official_phone: '9999999999',
            address: { display: 'Lucknow, UP' },
            has_historical_branding_snapshot: true,
            branding: {
                show_logo: false,
                show_udise_code: true,
                authorized_signatory_designation: 'Principal',
                report_header_text: 'Term Fee Invoice',
                report_footer_text: 'Thank you for timely fee payment',
            },
        },
        student: {
            student_code: 'ES5-1002-S-0001',
            admission_no: 'ADM-001',
            student_name: 'Aarav Sharma',
            class_code: 'CLASS1',
            section_name: 'A',
        },
        academic_session: { year_code: '2026-27', year_name: '2026-27' },
        invoice: {
            id: 'inv-1',
            invoice_no: 'ES5-1002-INV-000001',
            billing_period: '2026-12',
            issue_date: '2026-12-16',
            due_date: '2026-12-16',
            status: 'PARTIAL',
            original_subtotal_amount: '2700.00',
            total_discount_amount: '0.00',
            fine_amount: '0.00',
            final_total_amount: '2700.00',
            paid_amount: '0.00',
            adjusted_amount: '500.00',
            total_settled_amount: '500.00',
            invoice_balance_due: '2200.00',
            items: [
                { fee_head_name: 'Admission Fee', fee_frequency: 'ONE_TIME', quantity: 1, original_amount: '1500.00', discount_amount: '0.00', net_amount: '1500.00' },
                { fee_head_name: 'Monthly Tuition Fee', fee_frequency: 'MONTHLY', quantity: 1, original_amount: '1200.00', discount_amount: '0.00', net_amount: '1200.00' },
            ],
        },
        current_account_summary: { advance_credit: '0.00' },
    };

    await sandbox.window.ErpDocs.exportInvoicePDF(docData);
    assert.strictEqual(savedFilename, 'ES5-1002-INV-000001.pdf');

    const allText = texts.join('\n');
    assert.ok(allText.includes('IndicPro Model School'));
    assert.ok(allText.includes('UDISE: 09123456789'));
    assert.ok(allText.includes('Academic Session: 2026-27'));
    assert.ok(allText.includes('Billing Month: 2026-12'));
    assert.ok(allText.includes('ES5-1002-S-0001'));
    assert.ok(allText.includes('CLASS1 A'));
    assert.ok(allText.includes('Principal'));
    assert.ok(allText.includes('Thank you for timely fee payment'));

    assert.strictEqual(tables.length, 2);
    const itemsRows = tables[0].body;
    assert.strictEqual(itemsRows[0][0], 'Admission Fee');
    assert.strictEqual(itemsRows[0][5], 'INR 1500.00');
    assert.strictEqual(itemsRows[1][0], 'Monthly Tuition Fee');
    assert.strictEqual(itemsRows[1][5], 'INR 1200.00');

    const sumMap = Object.fromEntries(tables[1].body);
    assert.strictEqual(sumMap['Total Bill'], 'INR 2700.00');
    assert.strictEqual(sumMap['Cash / Online Paid'], 'INR 0.00');
    assert.strictEqual(sumMap['Advance Adjusted'], 'INR 500.00');
    assert.strictEqual(sumMap['Total Settled (Paid + Adjusted)'], 'INR 500.00');
    assert.strictEqual(sumMap['Outstanding Balance Due'], 'INR 2200.00');

    // 2. Missing financial fields must render '—' (never silently fake '0.00')
    texts = [];
    tables = [];
    await sandbox.window.ErpDocs.exportInvoicePDF({
        school: { school_name: 'S1' },
        student: { student_name: 'S' },
        invoice: { invoice_no: 'INV-MISSING', items: [] },
    });
    const missingMap = Object.fromEntries(tables[1].body);
    assert.strictEqual(missingMap['Total Bill'], '—');
    assert.strictEqual(missingMap['Cash / Online Paid'], '—');
    assert.strictEqual(missingMap['Advance Adjusted'], '—');
    assert.strictEqual(missingMap['Total Settled (Paid + Adjusted)'], '—');
    assert.strictEqual(missingMap['Outstanding Balance Due'], '—');
    console.log('PDF_4G6_OK');
})().catch((e) => { console.error(e); process.exit(1); });
"""
    proc = subprocess.run([node_exe, "-e", harness, js_path], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "PDF_4G6_OK" in proc.stdout


def test_fee_ui_lists_collect_history_and_preserves_session_after_generation():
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
        id, value: '', innerHTML: '', textContent: '', style: {},
        checked: false, disabled: false, readOnly: false,
        options: [], selectedIndex: 0, dataset: {},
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
    'inv_status', 'inv_period', 'inv-tbody', 'hist-tbody',
    'cf-selected-card', 'cf_stu_photo', 'cf_stu_photo_fallback', 'cf_stu_summary',
    'cf_family_controls', 'cf_dues_kpis', 'cf_invoices_box', 'cf_advance_student',
    'cf_total_received', 'cf_payer', 'cf_mode', 'cf_excess_notice', 'cf_selected_total',
    'as_head', 'lfr_head', 'fh-list', 'fs-list', 'fee-alert', 'gen_confirm_btn', 'gen-preview-box'
]) {
    elements[id] = makeEl(id, { removeAttribute() {} });
}
elements.bp_type.value = 'MONTHLY';
elements.gen_mode.value = 'single';

function syncOpts(el) {
    const matches = [...el.innerHTML.matchAll(/<option value="([^"]*)"(?:\s+data-bp-id="([^"]*)")?(?:\s+data-due-date="([^"]*)")?[^>]*>/g)];
    el.options = matches.map((m) => ({ value: m[1], dataset: { bpId: m[2] || '', dueDate: m[3] || '' } }));
    const selMatch = el.innerHTML.match(/<option value="([^"]*)"[^>]*selected/);
    if (selMatch) el.value = selMatch[1];
    else if (el.options.length && !el.options.some((o) => o.value === el.value)) el.value = el.options[0].value;
    el.selectedIndex = Math.max(0, el.options.findIndex((o) => o.value === el.value));
}
for (const id of ['bp_ay', 'bp_year', 'gen_ay', 'inv_ay', 'gen_period', 'wiz_ay', 'as_ay', 'co_ay', 'due_ay', 'cf_filter_ay']) {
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

const sessions = [
    { id: 'ay-26', year_code: '2026-27', name: '2026-27', status: 'ACTIVE', start_date: '2026-04-01', end_date: '2027-03-31' },
    { id: 'ay-27', year_code: '2027-28', name: '2027-28', status: 'UPCOMING', start_date: '2027-04-01', end_date: '2028-03-31' },
];

const sandbox = {
    console, Date, Math, Number, String, Array, Set, JSON, URLSearchParams, parseFloat, parseInt, isNaN,
    setTimeout: () => 0,
    window: {
        ERP_FEE_CONFIG: { initialSection: 'setup', billCaps: { structures_write: true, policies_write: true, invoices_void: false }, payCaps: { files_read: false } },
        ErpCentralCache: {
            async getMaster() {
                return {
                    status: { stage1_ready: true, stage2_ready: true },
                    academic_sessions: sessions,
                    classes: [{ id: 'cls-1', code: 'CLASS1', name: 'CLASS1' }],
                    sections: [],
                    fee_heads: [],
                    billing_periods: [
                        { id: 'bp-dec', academic_year_id: 'ay-26', academic_year_code: '2026-27', period_code: '2026-12', name: 'December 2026', period_type: 'MONTHLY', start_date: '2026-12-01', end_date: '2026-12-31', due_date: '2026-12-10', is_active: true },
                        { id: 'bp-27', academic_year_id: 'ay-27', academic_year_code: '2027-28', period_code: '2027-04', name: 'April 2027', period_type: 'MONTHLY', start_date: '2027-04-01', end_date: '2027-04-30', due_date: '2027-04-10', is_active: true },
                    ],
                };
            },
            async refresh() { return { master: await this.getMaster() }; },
            async getStatus() { return { stage2_ready: true }; },
        },
        showToast() {},
    },
    document: {
        addEventListener(ev, fn) { if (ev === 'DOMContentLoaded') this._ready = fn; },
        getElementById(id) { return elements[id] || null; },
        querySelectorAll() { return []; },
        querySelector() { return null; },
    },
    fetch: async (url) => {
        if (url.includes('/billing/invoices/preview')) {
            return { ok: true, status: 200, async json() { return { success: true, data: { preview_id: 'p1', preview_hash: 'h1', candidate_count: 1, skipped_count: 0, candidates: [{ student_id: 'stu-1', student_code: 'ES5-1002-S-0001', student_name: 'Aarav', academic_year_id: 'ay-27', billing_period: '2027-04', issue_date: '2026-12-16', due_date: '2027-04-10', subtotal_amount: '1200.00', discount_amount: '0.00', total_amount: '1200.00', items: [] }], skipped: [] } }; } };
        }
        if (url.includes('/billing/invoices/generate')) {
            return { ok: true, status: 201, async json() { return { success: true, data: { generated_count: 1 } }; } };
        }
        if (url.includes('/billing/invoices?')) {
            return {
                ok: true, status: 200,
                async json() {
                    return {
                        success: true,
                        data: {
                            invoices: [{
                                id: 'inv-1', invoice_no: 'ES5-1002-INV-000001', student_name: 'Aarav Sharma', student_code: 'ES5-1002-S-0001',
                                academic_year_code: '2026-27', billing_period: '2026-12', due_date: '2026-12-16',
                                total_amount: '2700.00', paid_amount: '0.00', adjusted_amount: '500.00', total_settled_amount: '500.00', outstanding_amount: '2200.00', status: 'PARTIAL',
                            }],
                        },
                    };
                },
            };
        }
        if (url.includes('/payments/students/stu-1/history')) {
            return {
                ok: true, status: 200,
                async json() {
                    return {
                        success: true,
                        data: {
                            payments: [{
                                id: 'pay-1', payment_no: 'ES5-1002-PAY-000001', paid_at: '2026-12-10T10:00:00Z',
                                payer_name: 'Rajesh Sharma', payment_mode: 'CASH', total_amount: '500.00',
                                student_allocated_amount: '0.00', student_advance_amount: '500.00', student_total_attributed_amount: '500.00',
                                is_advance_only: true, status: 'COMPLETED',
                                receipt: { receipt_id: 'rct-1', receipt_no: 'ES5-1002-RCT-000001', status: 'ISSUED' },
                            }],
                        },
                    };
                },
            };
        }
        if (url.includes('/payments/students/stu-1/outstanding')) {
            return {
                ok: true, status: 200,
                async json() {
                    return {
                        success: true,
                        data: {
                            student: { student_id: 'stu-1', student_code: 'ES5-1002-S-0001', student_name: 'Aarav Sharma', current_enrollment: { class_name: 'CLASS1', academic_year_code: '2026-27' } },
                            summary: { total_outstanding: '2200.00', previous_session_outstanding: '0.00' },
                            invoices: [{
                                invoice_id: 'inv-1', invoice_no: 'ES5-1002-INV-000001', academic_year_code: '2026-27', billing_period: '2026-12',
                                due_date: '2026-12-16', total_amount: '2700.00', paid_amount: '0.00', adjusted_amount: '500.00',
                                total_settled_amount: '500.00', remaining_amount: '2200.00', status: 'PARTIAL', is_overdue: false,
                                items: [{ fee_head_name: 'Admission Fee', net_amount: '1500.00' }, { fee_head_name: 'Monthly Tuition Fee', net_amount: '1200.00' }],
                            }],
                        },
                    };
                },
            };
        }
        if (url.includes('/billing/students/stu-1/statement')) {
            return { ok: true, status: 200, async json() { return { success: true, data: { summary: { current_demand: '2700.00', total_collected: '0.00', total_adjusted: '500.00', total_settled: '500.00', total_outstanding: '2200.00', advance_credit: '0.00' }, invoices: [] } }; } };
        }
        if (url.includes('/payments/students/stu-1/advances')) {
            return { ok: true, status: 200, async json() { return { success: true, data: { available_advance_balance: '0.00' } }; } };
        }
        if (url.includes('/payments/students/stu-1/family')) {
            return { ok: true, status: 200, async json() { return { success: true, data: { guardian_groups: [] } }; } };
        }
        return { ok: true, status: 200, async json() { return { success: true, data: { items: [], fee_heads: [], fee_structures: [], billing_periods: [], rules: [] } }; } };
    },
};
sandbox.window.window = sandbox.window;
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);

(async () => {
    const FeeUI = sandbox.window.FeeUI;
    await sandbox.document._ready();

    // 1. Invoice table shows Total Bill 2700, Cash/Online Paid 0, Advance Adjusted 500, Total Settled 500, Outstanding 2200
    await FeeUI.loadInvoices();
    const invHtml = elements['inv-tbody'].innerHTML;
    assert.ok(invHtml.includes('INR 2700.00'));
    assert.ok(invHtml.includes('INR 0.00'));
    assert.ok(invHtml.includes('INR 500.00'));
    assert.ok(invHtml.includes('INR 2200.00'));

    // 2. Payment history shows 500.00 (NOT 0.00), Advance Deposit note, receipt_no & Receipt PDF button even when receipt_no is nested under receipt
    await FeeUI.loadFeeHistory('stu-1');
    const histHtml = elements['hist-tbody'].innerHTML;
    assert.ok(histHtml.includes('INR 500.00'), histHtml);
    assert.ok(histHtml.includes('Advance Deposit'));
    assert.ok(histHtml.includes('ES5-1002-RCT-000001'));
    assert.ok(histHtml.includes("FeeUI.downloadReceiptPDF('rct-1', false)"));

    // 3. Collect screen displays Cash/Online Paid, Advance Adjusted, Total Settled & Partial badge cleanly
    await FeeUI.selectStudentForCollect('stu-1');
    const kpiHtml = elements.cf_dues_kpis.innerHTML;
    assert.ok(kpiHtml.includes('Cash/Online Paid'));
    assert.ok(kpiHtml.includes('Advance Adjusted'));
    assert.ok(kpiHtml.includes('Total Settled'));
    const cfInvHtml = elements.cf_invoices_box.innerHTML;
    assert.ok(cfInvHtml.includes('Partial'));
    assert.ok(cfInvHtml.includes('INR 2700.00'));
    assert.ok(cfInvHtml.includes('INR 500.00'));
    assert.ok(cfInvHtml.includes('INR 2200.00'));

    // 4. Selected academic session ('ay-27') preserved after refresh AND invoice generation
    elements.gen_ay.value = 'ay-27';
    FeeUI.populateGenPeriodDropdown();
    await FeeUI.manualRefreshCache();
    assert.strictEqual(elements.gen_ay.value, 'ay-27');

    // Preview with missing c.academic_year_code falls back cleanly to selected session label ('2027-28') and generates without losing ay-27
    elements.gen_stu_id.value = 'stu-1';
    FeeUI.state.pickerStudentsById['stu-1'] = { id: 'stu-1', full_name: 'Aarav', student_code: 'ES5-1002-S-0001', current_enrollment: { class_code: 'CLASS1' } };
    await FeeUI.previewInvoiceGen();
    assert.ok(elements['gen-preview-box'].innerHTML.includes('2027-28'));
    assert.ok(elements['gen-preview-box'].innerHTML.includes('CLASS1'));
    await FeeUI.executeInvoiceGen();
    assert.strictEqual(elements.gen_ay.value, 'ay-27');

    console.log('UI_4G6_OK');
})().catch((e) => { console.error(e); process.exit(1); });
"""
    proc = subprocess.run([node_exe, "-e", harness, js_path], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "UI_4G6_OK" in proc.stdout


def test_receipts_table_and_original_reprint_pdfs_for_advance_and_fee_payment():
    # 1. Desktop proxy permission check for CASHIER vs TEACHER on receipt endpoints
    client = desktop_app.test_client()
    with client.session_transaction() as sess:
        sess["admin_jwt"] = "legacy-jwt-c"
        sess["erp_jwt"] = "erp-jwt-c"
        sess["erp_exp"] = 9999999999.0
        sess["erp_state"] = "READY"
        sess["role"] = "CASHIER"
        sess["school_id"] = SCHOOL_A
        sess["erp_identity"] = {"user_id": USER_ADMIN, "role": "CASHIER", "school_id": SCHOOL_A}
        sess["admin_user"] = {"id": USER_ADMIN, "username": "cashier", "full_name": "Cashier", "role": "CASHIER"}
        sess["_desktop_csrf_token"] = "csrf-4g6"
        sess["erp_access"] = {
            "school_id": SCHOOL_A,
            "subscriptions": {"ATTENDANCE": {"is_valid": True}, "ERP": {"is_valid": True, "effective_status": "ACTIVE"}},
            "modules": {"PAYMENTS": {"effective_enabled": True, "subscription_scope": "ERP"}},
        }
        sess["erp_access_fetched_at"] = 9999999999.0

    with patch("desktop_app.erp_client.requests.Session.request", return_value=_ok({"receipts": []})):
        assert client.get("/api/desktop/erp/payments/receipts").status_code == 200
        assert client.get("/api/desktop/erp/payments/receipts/66666666-0000-4000-8000-000000000001/document-data?reprint=true").status_code == 200

    with client.session_transaction() as sess:
        sess["role"] = "TEACHER"
        sess["erp_identity"] = {"user_id": USER_ADMIN, "role": "TEACHER", "school_id": SCHOOL_A}
        sess["admin_user"] = {"id": USER_ADMIN, "username": "t1", "full_name": "Teacher", "role": "TEACHER"}
    assert client.get("/api/desktop/erp/payments/receipts").status_code == 403

    # 2. JS VM verification: loadReceipts + Original PDF + Reprint PDF + missing-field non-zero safeguard
    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not available in PATH")

    docs_js_path = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_documents.js")
    fee_js_path = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_fee_management.js")

    harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const pdfCalls = [];
class FakeJsPDF {
    constructor() {
        this.texts = [];
        this.tables = [];
        this.saved = [];
        this.internal = { pageSize: { getWidth: () => 210, getHeight: () => 297 }, getNumberOfPages: () => 1 };
        pdfCalls.push(this);
    }
    setFontSize() {}
    setTextColor() {}
    setDrawColor() {}
    line() {}
    text(str) { this.texts.push(String(str)); }
    autoTable(opts) {
        this.tables.push(opts);
        this.lastAutoTable = { finalY: (opts.startY || 50) + 30 };
    }
    save(name) { this.saved.push(name); }
}

const elements = {
    rct_search: { value: '' },
    'rct-tbody': { innerHTML: '' },
};

const sandbox = {
    console, Promise, String, Array, Number, Math, parseInt, RegExp, URLSearchParams, Set,
    window: {
        jspdf: { jsPDF: FakeJsPDF },
        ERP_ACCESS_CONTEXT: { role: 'CASHIER' },
        ERP_MASTER_CACHE: { bootstrap: () => Promise.resolve({ ready: true }), getAcademicYears: () => [] },
    },
    document: {
        getElementById(id) { return elements[id] || null; },
        querySelectorAll() { return []; },
        addEventListener() {},
    },
    alert(msg) { throw new Error('Unexpected alert: ' + msg); },
    fetch: async (url) => {
        if (url.startsWith('/api/desktop/erp/payments/receipts?')) {
            return {
                ok: true,
                status: 200,
                async json() {
                    return {
                        success: true,
                        data: {
                            receipts: [
                                {
                                    receipt_id: 'rct-1',
                                    receipt_no: 'ES5-1002-RCP-000001',
                                    payment_no: 'ES5-1002-PAY-000001',
                                    payment_mode: 'CASH',
                                    total_amount: '500.00',
                                    allocated_amount: '0.00',
                                    advance_amount: '500.00',
                                    receipt_type: 'ADVANCE_ONLY',
                                    is_advance_only: true,
                                    issued_at: '2026-12-10T10:00:00Z',
                                    payer_name: 'Rajesh Sharma',
                                    student_name: 'Aarav Sharma',
                                    status: 'ACTIVE',
                                },
                                {
                                    receipt_id: 'rct-2',
                                    receipt_no: 'ES5-1002-RCP-000002',
                                    // Also test fallback extraction when top-level keys are omitted in legacy payload
                                    issued_at: '2026-12-16T11:00:00Z',
                                    payer_name: 'Rajesh Sharma',
                                    student: { student_name: 'Aarav Sharma', admission_no: 'ADM-001' },
                                    receipt_type: 'INVOICE_PAYMENT',
                                    status: 'ACTIVE',
                                    original_receipt_data: {
                                        receipt_no: 'ES5-1002-RCP-000002',
                                        payment_no: 'ES5-1002-PAY-000002',
                                        payment_mode: 'UPI',
                                        total_amount: '2200.00',
                                        allocated_amount: '2200.00',
                                        advance_amount: '0.00',
                                    },
                                    current_payment_status: { payment_no: 'ES5-1002-PAY-000002', refunded_amount: '0.00', net_settled_amount: '2200.00' },
                                },
                                {
                                    receipt_id: 'rct-missing',
                                    receipt_no: 'ES5-1002-RCP-999999',
                                    status: 'ACTIVE',
                                    // Missing monetary fields must render '—', NOT 'INR 0.00'
                                },
                            ],
                        },
                    };
                },
            };
        }
        return { ok: false, status: 404, async json() { return { success: false }; } };
    },
};
sandbox.window.window = sandbox.window;
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);
vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), sandbox);

(async () => {
    await sandbox.window.FeeUI.loadReceipts();
    const html = elements['rct-tbody'].innerHTML;
    assert.ok(html.includes('ES5-1002-RCP-000001'));
    assert.ok(html.includes('ES5-1002-PAY-000001'));
    assert.ok(html.includes('INR 500.00'));
    assert.ok(html.includes('Advance Collection'));

    assert.ok(html.includes('ES5-1002-RCP-000002'));
    assert.ok(html.includes('ES5-1002-PAY-000002'));
    assert.ok(html.includes('UPI'));
    assert.ok(html.includes('INR 2200.00'));
    assert.ok(html.includes('Fee Payment'));

    // Verify missing row did NOT render INR 0.00 anywhere in table
    assert.ok(!html.includes('INR 0.00'), 'Must not silently fabricate INR 0.00');

    // Original & Reprint PDFs for ES5-1002-RCP-000001 (Advance Collection INR 500)
    const advBase = {
        school: {
            school_name: 'IndicPro Model School',
            udise_code: '09123456789',
            has_historical_branding_snapshot: true,
            branding: { show_logo: false, show_udise_code: true, report_footer_text: 'Official Copy', authorized_signatory_designation: 'Accountant' },
        },
        receipt: {
            receipt_no: 'ES5-1002-RCP-000001',
            receipt_type: 'ADVANCE_ONLY',
            is_advance_only: true,
            payment_no: 'ES5-1002-PAY-000001',
            payment_mode: 'CASH',
            issued_at: '2026-12-10T10:00:00Z',
            payer_name: 'Rajesh Sharma',
            status: 'ACTIVE',
            total_received_amount: '500.00',
            allocated_amount: '0.00',
            newly_collected_advance_amount: '500.00',
            academic_session_attribution: { academic_year_code: '2026-27' },
            advance_student: { student_name: 'Aarav Sharma', admission_no: 'ADM-001' },
            allocations: [],
            status_presentation: {},
        },
        current_status: {
            net_settled_amount: '500.00',
            refunded_amount: '0.00',
            advance_credit: { original_amount: '500.00', utilized_amount: '500.00', available_amount: '0.00' },
        },
    };
    await sandbox.window.ErpDocs.exportReceiptPDF({ ...advBase, document_metadata: { copy_label: 'ORIGINAL', is_reprint_request: false } });
    await sandbox.window.ErpDocs.exportReceiptPDF({ ...advBase, document_metadata: { copy_label: 'REPRINT / DUPLICATE COPY', is_reprint_request: true } });

    const pAdvOrig = pdfCalls[0];
    const pAdvRep = pdfCalls[1];
    const pAdvOrigText = pAdvOrig.texts.join(' ');
    assert.ok(pAdvOrig.texts.some(t => t.includes('ADVANCE FEE RECEIPT')) && pAdvOrig.texts.some(t => t.includes('ES5-1002-RCP-000001') && t.includes('ORIGINAL')));
    assert.ok(pAdvOrig.texts.some(t => t.includes('ES5-1002-PAY-000001')) && pAdvOrig.texts.some(t => t.includes('CASH')));
    assert.ok(pAdvOrigText.includes('Total Amount Received:') && pAdvOrigText.includes('INR 500.00') && pAdvOrigText.includes('Applied to Bills: INR 0.00') && pAdvOrigText.includes('Advance Deposited: INR 500.00'));
    assert.ok(pAdvOrigText.includes('Amount in Words: Rupees Five Hundred Only'));
    assert.ok(!pAdvOrigText.includes('Utilized on Bills'));
    assert.ok(pAdvRep.texts.some(t => t.includes('REPRINT') && t.includes('ES5-1002-RCP-000001')));
    assert.ok(pAdvRep.texts.some(t => t === 'DUPLICATE / REPRINT'));
    assert.ok(pAdvRep.texts.some(t => t.includes('INR 500.00')));

    // Fee Payment PDF ES5-1002-RCP-000002 (INR 2200, transaction-only clean receipt without prior/remaining balances)
    await sandbox.window.ErpDocs.exportReceiptPDF({
        document_metadata: { copy_label: 'REPRINT / DUPLICATE COPY', is_reprint_request: true },
        school: advBase.school,
        receipt: {
            receipt_no: 'ES5-1002-RCP-000002',
            receipt_type: 'INVOICE_PAYMENT',
            is_advance_only: false,
            payment_no: 'ES5-1002-PAY-000002',
            payment_mode: 'UPI',
            issued_at: '2026-12-16T11:00:00Z',
            payer_name: 'Rajesh Sharma',
            status: 'ACTIVE',
            total_received_amount: '2200.00',
            allocated_amount: '2200.00',
            newly_collected_advance_amount: '0.00',
            student: { student_name: 'Aarav Sharma', admission_no: 'ADM-001', current_class: 'CLASS1' },
            allocations: [{
                student_name: 'Aarav Sharma',
                invoice_no: 'ES5-1002-INV-000001',
                billing_period: '2026-12',
                academic_year_code: '2026-27',
                adjusted_amount: '500.00',
                remaining_before: '2200.00',
                allocated_amount: '2200.00',
                remaining_after: '0.00',
                fee_particulars: [{ fee_head_name: 'Admission Fee', net_amount: '1500.00' }],
            }],
            status_presentation: {},
        },
        current_status: { refunded_amount: '0.00', net_settled_amount: '2200.00' },
    });
    const pFee = pdfCalls[2];
    const pFeeJoined = pFee.texts.join('\n');
    assert.ok(pFee.texts.some(t => t.includes('Total Amount Received:')) && pFee.texts.some(t => t.includes('INR 2200.00')));
    assert.ok(pFee.texts.some(t => t.includes('Amount in Words: Rupees Two Thousand Two Hundred Only')));
    assert.ok(!pFeeJoined.includes('Prev Due') && !pFeeJoined.includes('Prior Adv Adj'));
    assert.ok(pFeeJoined.includes('Remaining Due (Selected Bills):') && pFee.texts.some(t => t.includes('INR 0.00')));
    assert.strictEqual(JSON.stringify(pFee.tables[0].head[0]), JSON.stringify(['Student', 'Bill & Period', 'Session', 'Fee Particulars', 'Amount Paid']));
    assert.strictEqual(pFee.tables[0].body[0][4], 'INR 2200.00');

    // Missing receipt amount must NOT fabricate INR 0.00
    await sandbox.window.ErpDocs.exportReceiptPDF({
        document_metadata: { copy_label: 'ORIGINAL' },
        school: { school_name: 'S' },
        receipt: { receipt_no: 'RCP-MISSING', status: 'ACTIVE', allocations: [], status_presentation: {} },
        current_status: {},
    });
    const pMiss = pdfCalls[3];
    assert.ok(pMiss.texts.some(t => t.includes('Total Amount Received:')) && !pMiss.texts.some(t => t.includes('INR 0.00')));

    console.log('RECEIPTS_4G6_VM_OK');
})().catch((e) => { console.error(e); process.exit(1); });
"""
    proc = subprocess.run([node_exe, "-e", harness, docs_js_path, fee_js_path], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "RECEIPTS_4G6_VM_OK" in proc.stdout


def test_step14_4g8_dashboard_family_history_timezone_and_nested_receipt_pdfs():
    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js not available in PATH")

    docs_js_path = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_documents.js")
    fee_js_path = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_fee_management.js")

    harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const pdfCalls = [];
class RealishJsPDF {
    constructor() {
        this.pages = [[]];
        this.curPage = 1;
        this.tables = [];
        this.saved = [];
        this.lines = [];
        pdfCalls.push(this);
        this.internal = {
            pageSize: { getWidth: () => 210, getHeight: () => 297 },
            getNumberOfPages: () => this.pages.length,
        };
    }
    setPage(n) { this.curPage = n; }
    addPage() { this.pages.push([]); this.curPage = this.pages.length; }
    setFontSize() {}
    setTextColor() {}
    setDrawColor() {}
    setFillColor() {}
    rect() {}
    line(x1, y1, x2, y2) { this.lines.push({ page: this.curPage, x1, y1, x2, y2 }); }
    splitTextToSize(txt, maxW) {
        const s = String(txt || '');
        const chunk = Math.max(20, Math.floor(maxW / 2.0));
        const out = [];
        for (let i = 0; i < s.length; i += chunk) out.push(s.slice(i, i + chunk));
        return out.length ? out : [''];
    }
    text(str, x, y) { this.pages[this.curPage - 1].push({ text: String(str), x, y }); }
    autoTable(opts) {
        this.tables.push(opts);
        // Simulate taller table when multiple rows exist so multi-page & footer pagination can trigger cleanly
        const rowH = (opts.body && opts.body.length > 10) ? opts.body.length * 14 : 30;
        let fy = (opts.startY || 50) + rowH;
        while (fy > 270) {
            this.addPage();
            fy -= 220;
        }
        this.lastAutoTable = { finalY: fy };
    }
    save(name) { this.saved.push(name); }
    allTexts() { return this.pages.flat().map(p => p.text); }
}

const makeEl = () => ({ innerHTML: '', textContent: '', value: '', style: {} });
const elements = {
    dash_today_gross: makeEl(),
    dash_today_net: makeEl(),
    dash_today_count: makeEl(),
    dash_pending_cheques: makeEl(),
    dash_due_count: makeEl(),
    dash_recent_box: makeEl(),
    hist_amt_col: makeEl(),
    'hist-tbody': makeEl(),
    exc_pay_sel: makeEl(),
    'cq-list': makeEl(),
    cl_date: { value: '2026-12-16' },
    'cl-preview-box': makeEl(),
    'cl-list': makeEl(),
};

const schoolWidePayments = [
    {
        payment_id: 'pay-2',
        payment_no: 'ES5-1002-PAY-000002',
        payment_mode: 'UPI',
        total_received_amount: '2200.00',
        allocated_amount: '2200.00',
        advance_amount: '0.00',
        is_advance_only: false,
        is_family_payment: false,
        paid_at: '2026-12-16T12:20:00Z',
        payer_name: 'Rajesh Sharma',
        student: { student_id: 'stu-1', student_name: 'Aarav Sharma' },
        receipt_id: 'rct-2',
        receipt_no: 'ES5-1002-RCP-000002',
        status: 'COMPLETED',
    },
    {
        payment_id: 'pay-1',
        payment_no: 'ES5-1002-PAY-000001',
        payment_mode: 'CASH',
        total_received_amount: '500.00',
        allocated_amount: '0.00',
        advance_amount: '500.00',
        is_advance_only: true,
        is_family_payment: false,
        paid_at: '2026-12-16T05:30:00Z',
        payer_name: 'Rajesh Sharma',
        advance_student: { student_id: 'stu-1', student_name: 'Aarav Sharma' },
        receipt_id: 'rct-1',
        receipt_no: 'ES5-1002-RCP-000001',
        status: 'COMPLETED',
    },
    {
        payment_id: 'pay-fam',
        payment_no: 'ES5-1002-PAY-000003',
        payment_mode: 'BANK_TRANSFER',
        total_received_amount: '3500.00',
        allocated_amount: '3000.00',
        advance_amount: '500.00',
        is_advance_only: false,
        is_family_payment: true,
        paid_at: '2026-12-16T10:00:00Z',
        payer_name: 'Ramesh Sharma',
        student: { student_id: 'stu-a', student_name: 'Aarav' },
        receipt_id: 'rct-3',
        receipt_no: 'ES5-1002-RCP-000003',
        status: 'COMPLETED',
    },
];

const sandbox = {
    console, Promise, String, Array, Number, Math, parseInt, RegExp, URLSearchParams, Set, Date, Intl,
    window: {
        jspdf: { jsPDF: RealishJsPDF },
        ERP_ACCESS_CONTEXT: { role: 'TEACHER_ADMIN', timezone: 'Asia/Kolkata' },
        FEE_MGMT_CFG: { billCaps: {}, payCaps: { closings_approve: true }, graceReadOnly: false },
        ERP_MASTER_CACHE: { bootstrap: () => Promise.resolve({ ready: true }), getAcademicYears: () => [] },
    },
    document: {
        getElementById(id) { return elements[id] || null; },
        querySelectorAll() { return []; },
        addEventListener() {},
    },
    alert(msg) { throw new Error('Unexpected alert: ' + msg); },
    fetch: async (url) => {
        if (url.startsWith('/api/desktop/erp/payments/reports/daily')) {
            return { ok: true, status: 200, async json() { return { success: true, data: { summary: { gross_collection: '2700.00', net_collection: '2700.00', payment_count: 2 } } }; } };
        }
        if (url.startsWith('/api/desktop/erp/payments/cheques')) {
            return {
                ok: true, status: 200,
                async json() {
                    return { success: true, data: { cheques: [{ id: 'chq-1', instrument_ref: 'CHQ-101', bank_name: 'SBI', total_amount: '1800.00', status: 'PENDING' }] } };
                },
            };
        }
        if (url.startsWith('/api/desktop/erp/billing/reports/outstanding')) {
            return { ok: true, status: 200, async json() { return { success: true, data: { items: [] } }; } };
        }
        if (url.startsWith('/api/desktop/erp/payments/students/stu-b/history')) {
            return {
                ok: true, status: 200,
                async json() {
                    return {
                        success: true,
                        data: {
                            payments: [
                                {
                                    ...schoolWidePayments[2],
                                    student_allocated_amount: '1000.00',
                                    student_advance_amount: '0.00',
                                    student_total_attributed_amount: '1000.00',
                                    is_shared_family_collection: true,
                                },
                                {
                                    // Family payment where student_total_attributed_amount is absent: MUST NOT show INR 3500.00!
                                    ...schoolWidePayments[2],
                                    payment_no: 'ES5-1002-PAY-000004',
                                    is_shared_family_collection: true,
                                },
                            ],
                        },
                    };
                },
            };
        }
        if (url.startsWith('/api/desktop/erp/payments?')) {
            return { ok: true, status: 200, async json() { return { success: true, data: { payments: schoolWidePayments } }; } };
        }
        if (url.startsWith('/api/desktop/erp/payments/cashier-closings/preview')) {
            return {
                ok: true, status: 200,
                async json() {
                    return {
                        success: true, status_code: 200,
                        data: { confirmed_cash_collections: '500.00', cash_refunds_outflow: '0.00', net_day_cash_movement: '500.00', non_cash_summary: { non_cash_total: '2200.00' } },
                    };
                },
            };
        }
        if (url.startsWith('/api/desktop/erp/payments/cashier-closings?')) {
            return {
                ok: true, status: 200,
                async json() {
                    return {
                        success: true,
                        data: { closings: [{ closing_id: 'cl-1', business_date: '2026-12-16', cashier_name: 'Sunita', expected_closing_cash: null, actual_counted_cash: '500.00', difference_amount: null, status: 'SUBMITTED' }] },
                    };
                },
            };
        }
        return { ok: false, status: 404, async json() { return { success: false }; } };
    },
};
sandbox.window.window = sandbox.window;
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);
vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), sandbox);

(async () => {
    const FeeUI = sandbox.window.FeeUI;
    const ErpDocs = sandbox.window.ErpDocs;

    // 1. Dashboard KPIs & Recent Collections (uses total_received_amount + nested student + DD-MM-YYYY)
    await FeeUI.loadFeeDashboard();
    assert.strictEqual(elements.dash_today_gross.textContent, 'INR 2700.00');
    assert.strictEqual(elements.dash_today_net.textContent, 'INR 2700.00');
    assert.strictEqual(elements.dash_today_count.textContent, '2');
    const recentHtml = elements.dash_recent_box.innerHTML;
    assert.ok(recentHtml.includes('ES5-1002-PAY-000001') && recentHtml.includes('INR 500.00') && recentHtml.includes('(Advance)'), recentHtml);
    assert.ok(recentHtml.includes('ES5-1002-PAY-000002') && recentHtml.includes('INR 2200.00'), recentHtml);
    assert.ok(!recentHtml.includes('INR 0.00'), 'Dashboard recent payments must never fall back to INR 0.00');
    assert.ok(recentHtml.includes('16-12-2026'));

    // 2. Fee History: school-wide shows total received (500, 2200, 3500); student-filtered shows ONLY child share (1000) and never full family 3500!
    await FeeUI.loadFeeHistory('');
    assert.strictEqual(elements.hist_amt_col.textContent, 'Total Received');
    const histAll = elements['hist-tbody'].innerHTML;
    assert.ok(histAll.includes('INR 500.00') && histAll.includes('INR 2200.00') && histAll.includes('INR 3500.00'), histAll);
    assert.ok(histAll.includes('16-12-2026'));

    await FeeUI.loadFeeHistory('stu-b');
    assert.strictEqual(elements.hist_amt_col.textContent, 'Student Share (Alloc / Adv)');
    const histB = elements['hist-tbody'].innerHTML;
    assert.ok(histB.includes('<strong>INR 1000.00</strong>'), histB);
    assert.ok(histB.includes('Allocated: INR 1000.00'));
    assert.ok(histB.includes('Combined Family Receipt: INR 3500.00'));
    assert.ok(!histB.includes('<strong>INR 3500.00</strong>'), 'Must NEVER attribute entire family payment to single student');

    // 3. Exceptions dropdown, Cheques & Closing preview/list
    await FeeUI.loadPaymentsForExceptions();
    assert.ok(elements.exc_pay_sel.innerHTML.includes('value="pay-2"') && elements.exc_pay_sel.innerHTML.includes('INR 2200.00'));
    await FeeUI.loadCheques();
    assert.ok(elements['cq-list'].innerHTML.includes('INR 1800.00'));
    await FeeUI.previewClosing();
    assert.ok(elements['cl-preview-box'].innerHTML.includes('INR 500.00') && elements['cl-preview-box'].innerHTML.includes('INR 2200.00'));
    await FeeUI.loadClosings();
    assert.ok(elements['cl-list'].innerHTML.includes('Not tracked') && elements['cl-list'].innerHTML.includes('16-12-2026') && elements['cl-list'].innerHTML.includes("approveClosing('cl-1')"));

    // 4. Both Receipt PDFs with nested current_class/current_section/current_academic_session, IST timestamps & untruncated long declaration/footer
    const longDecl = 'THIS RECEIPT CONFIRMS MANUAL PAYMENT VERIFIED AT THE SCHOOL FEE COUNTER ONLY; PRIOR ADVANCE CREDIT UTILIZATIONS ARE REFLECTED ON INVOICES AND ARE NEVER DOUBLE COUNTED AS CASH.';
    const longFooter = 'IndicPro Model School Official Document Footer — Please retain this receipt for annual fee reconciliation and audit inspection across academic session 2026-27.';
    const nestedStu = {
        student_name: 'Aarav Sharma',
        admission_no: 'ADM-001',
        current_class: { id: 'c1', class_code: 'CLASS1', name: 'Class 1' },
        current_section: { id: 's1', name: 'A' },
        current_academic_session: { id: 'ay26', year_code: '2026-27', name: '2026-27' },
    };

    const manyAllocs = Array.from({ length: 16 }, (_, idx) => ({
        student_name: 'Aarav Sharma',
        invoice_no: `ES5-1002-INV-0000${String(idx + 1).padStart(2, '0')}`,
        billing_period: '2026-12',
        academic_year_code: '2026-27',
        adjusted_amount: idx === 0 ? '500.00' : '0.00',
        remaining_before: '2200.00',
        allocated_amount: '2200.00',
        remaining_after: '0.00',
        fee_particulars: [{ fee_head_name: 'Admission Fee', net_amount: '1500.00' }, { fee_head_name: 'Tuition Fee', net_amount: '1200.00' }],
    }));

    const rcpDocBase = {
        school: {
            school_name: 'IndicPro Model School',
            timezone: 'Asia/Kolkata',
            has_historical_branding_snapshot: true,
            branding: { show_logo: false, report_footer_text: longFooter, authorized_signatory_designation: 'Chief Accountant' },
        },
        receipt: {
            receipt_no: 'ES5-1002-RCP-000002',
            receipt_type: 'INVOICE_PAYMENT',
            payment_no: 'ES5-1002-PAY-000002',
            payment_mode: 'UPI',
            issued_at: '2026-12-16T12:20:00Z', // 16-12-2026, 05:50 PM IST
            payer_name: 'Rajesh Sharma',
            status: 'ACTIVE',
            total_received_amount: '2200.00',
            allocated_amount: '2200.00',
            newly_collected_advance_amount: '0.00',
            student: nestedStu,
            allocations: manyAllocs,
            receipt_declaration: longDecl,
            status_presentation: {},
        },
        current_status: { refunded_amount: '0.00', net_settled_amount: '2200.00' },
    };

    await ErpDocs.exportReceiptPDF({ ...rcpDocBase, document_metadata: { copy_label: 'ORIGINAL', is_reprint_request: false } });
    await ErpDocs.exportReceiptPDF({ ...rcpDocBase, document_metadata: { copy_label: 'REPRINT / DUPLICATE COPY', is_reprint_request: true } });

    for (const pDoc of [pdfCalls[0], pdfCalls[1]]) {
        const joined = pDoc.allTexts().join('\n');
        const flatNoBreak = pDoc.allTexts().join('');
        assert.ok(!joined.includes('[object Object]'), `Unexpected [object Object] in PDF:\n${joined}`);
        assert.ok(joined.includes('Class: CLASS1, Section: A'), `Expected Class: CLASS1, Section: A in:\n${joined}`);
        assert.ok(joined.includes('Session: 2026-27'), `Expected Session 2026-27 in:\n${joined}`);
        assert.ok(joined.includes('16-12-2026, 05:50 PM'), `Expected IST DD-MM-YYYY time in:\n${joined}`);
        assert.ok(flatNoBreak.includes('NEVER DOUBLE COUNTED AS CASH.'), 'Declaration was truncated!');
        assert.ok(flatNoBreak.includes('across academic session 2026-27.'), 'Footer was truncated!');
        assert.ok(pDoc.pages.length >= 2, 'Expected multi-page pagination');
        assert.ok(pDoc.pages[0].some(item => item.text === `Page 1 of ${pDoc.pages.length}`));
        assert.ok(pDoc.pages[pDoc.pages.length - 1].some(item => item.text === `Page ${pDoc.pages.length} of ${pDoc.pages.length}`));
        const sigItem = pDoc.pages[pDoc.pages.length - 1].find(item => item.text.includes('Chief Accountant'));
        assert.ok(sigItem && sigItem.y <= 278, `Signature overlaps footer at y=${sigItem && sigItem.y}`);
    }

    console.log('STEP_14_4G8_ALL_OK');
})().catch((e) => { console.error(e); process.exit(1); });
"""
    proc = subprocess.run([node_exe, "-e", harness, docs_js_path, fee_js_path], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "STEP_14_4G8_ALL_OK" in proc.stdout


def test_step14_4g9_static_js_cache_busting_headers_and_versioned_urls():
    client = desktop_app.test_client()
    _seed_admin(client)
    with patch("desktop_app.erp_client.requests.Session.request", return_value=_ok({"status": "ready", "applied_migrations": 19})):
        page = client.get("/erp/payments")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    docs_mtime = str(int(os.path.getmtime(os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_documents.js"))))
    fee_mtime = str(int(os.path.getmtime(os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_fee_management.js"))))
    assert f"erp_documents.js?v={docs_mtime}" in html
    assert f"erp_fee_management.js?v={fee_mtime}" in html

    asset = client.get(f"/static/js/erp_documents.js?v={docs_mtime}")
    assert asset.status_code == 200
    cc = asset.headers.get("Cache-Control", "")
    assert "no-store" in cc and "no-cache" in cc and "max-age=0" in cc
    assert asset.headers.get("Pragma") == "no-cache"
    assert "applyMultiPageFooters" in asset.get_data(as_text=True)
