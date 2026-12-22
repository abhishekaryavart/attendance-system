"""Step 14.4G.18 desktop regression tests: Deepak Kumar fixture + real jsPDF Receipt & Statement PDFs."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

import pytest

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)


def _node_or_skip() -> str:
    exe = shutil.which("node")
    if not exe:
        pytest.skip("Node.js not available in PATH")
    return exe


def test_step14_4g18_deepak_statement_ui_real_jspdf_a4_a5_and_samples(tmp_path):
    SCRATCH_DIR = str(tmp_path)
    node = _node_or_skip()
    docs_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_documents.js")
    fee_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_fee_management.js")
    jspdf_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "jspdf.umd.min.js")
    autotable_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "jspdf.plugin.autotable.min.js")
    xlsx_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "xlsx.full.min.js")

    harness = r"""
const fs = require('fs');
const vm = require('vm');
const path = require('path');
const assert = require('assert');

function makeEl(id) {
    return {
        id, value: '', checked: false, disabled: false, innerHTML: '', textContent: '',
        style: { display: '' }, dataset: {}, options: [], selectedIndex: 0,
        classList: { _s: new Set(), add(c){this._s.add(c);}, remove(c){this._s.delete(c);}, contains(c){return this._s.has(c);} },
        addEventListener() {}, removeAttribute() {},
    };
}
const els = {};
[
    'hist_stu_search', 'hist_picker_drop', 'hist_ay', 'hist_from', 'hist_to', 'hist_since_admission',
    'hist_amt_col', 'hist_statement_box', 'hist-tbody', 'fee-alert', 'fee-offline-banner', 'fee-offline-detail',
].forEach((id) => { els[id] = makeEl(id); });

const generatedBuffers = [];
let rebateScenario = false;
const sandbox = {
    console, Math, Date, Set, Promise, JSON, URLSearchParams, Intl, Number, String, Array, Object,
    Uint8Array, ArrayBuffer, Blob: class { constructor(parts){ this.parts = parts; } },
    navigator: { userAgent: 'node' },
    document: {
        getElementById: (id) => els[id] || null,
        querySelector: () => null,
        querySelectorAll: () => [],
        addEventListener: () => {},
        createElement: () => ({ style: {}, setAttribute(){}, appendChild(){}, remove(){}, click(){} }),
        body: { appendChild(){}, removeChild(){} },
    },
    URL: { createObjectURL: () => 'blob:mock', revokeObjectURL: () => {} },
    setTimeout, clearTimeout,
    atob: (b) => Buffer.from(b, 'base64').toString('binary'),
    btoa: (s) => Buffer.from(s, 'binary').toString('base64'),
    window: {
        FEE_MGMT_CFG: {
            billCaps: { structures_write: true, supplementary_charges: true },
            payCaps: { collect: true, reports_read: true },
            graceReadOnly: false,
            initialSection: 'history',
            paymentModes: [{ code: 'CASH', label: 'Cash' }],
        },
        ErpCentralCache: { getMaster: async () => ({ academic_sessions: [{ id: 'ay-26', year_code: '2026-27', name: '2026-27', status: 'ACTIVE' }] }), getStatus: async () => ({}) },
    },
    fetch: async (url) => {
        const u = String(url);
        const mk = (obj) => { const s = JSON.stringify(obj); return { ok: true, status: 200, text: async () => s, json: async () => JSON.parse(s) }; };
        if (rebateScenario && u.includes('/billing/students/stu-deepak/statement')) {
            return mk({success: true, data: {student: {id:'stu-deepak', full_name:'Deepak Kumar'}, invoices: [{
                id:'inv-rebate', invoice_no:'INV-REBATE', academic_year_id:'ay-26', academic_year_code:'2026-27',
                billing_period:'2026-12', issue_date:'2026-12-01', subtotal_amount:'5000.00',
                discount_amount:'500.00', initial_concession_amount:'500.00', rebate_amount:'500.00',
                total_concession_and_rebates:'1000.00', total_amount:'4500.00', net_fee_amount:'4000.00',
                paid_amount:'3500.00', adjusted_amount:'500.00', outstanding_amount:'500.00', status:'PARTIAL'
            }]}});
        }
        if (u.includes('/school/settings/report-branding')) {
            return mk({
                success: true,
                data: {
                    branding: {
                        show_logo: false, show_udise_code: true, show_contact_info: true, show_website: true,
                        show_authorized_signature: true, show_school_stamp: true,
                        authorized_signatory_designation: 'Principal',
                        report_footer_text: 'Annual Academic Session 2026-27',
                    },
                },
            });
        }
        if (u.includes('/school/settings')) {
            return mk({
                success: true,
                data: {
                    settings: {
                        school_name: 'IndicPro Model Public School',
                        udise_code: '09123456789',
                        official_phone: '+91-9876543210',
                        official_email: 'office@indicproschool.edu.in',
                        website: 'https://indicproschool.edu.in',
                        timezone: 'Asia/Kolkata',
                        address: { display: 'Sector 12, Lucknow, Uttar Pradesh' },
                    },
                },
            });
        }
        if (u.includes('/payments/students/stu-deepak/history')) {
            return mk({
                success: true,
                data: {
                    payments: [
                        {
                            payment_id: 'pay-8', payment_no: 'ES5-1002-PAY-000008', payment_mode: 'CASH',
                            receipt_no: 'ES5-1002-RCP-000008', status: 'COMPLETED', paid_at: '2026-12-19T06:00:00Z',
                            student_total_attributed_amount: '1300.00', allocated_amount: '1300.00', advance_amount: '0.00',
                            allocations: [{ invoice_id: 'inv-dec', allocated_amount: '1300.00' }],
                        },
                        {
                            payment_id: 'pay-7', payment_no: 'ES5-1002-PAY-000007', payment_mode: 'UPI',
                            receipt_no: 'ES5-1002-RCP-000007', status: 'COMPLETED', paid_at: '2026-11-12T06:00:00Z',
                            student_total_attributed_amount: '1200.00', allocated_amount: '1200.00', advance_amount: '0.00',
                            allocations: [{ invoice_id: 'inv-nov', allocated_amount: '1200.00' }],
                        },
                        {
                            payment_id: 'pay-6', payment_no: 'ES5-1002-PAY-000006', payment_mode: 'CASH',
                            receipt_no: 'ES5-1002-RCP-000006', status: 'COMPLETED', paid_at: '2026-08-18T06:00:00Z',
                            student_total_attributed_amount: '2000.00', allocated_amount: '2000.00', advance_amount: '0.00',
                            allocations: [{ invoice_id: 'inv-apr', allocated_amount: '2000.00' }],
                        },
                        {
                            payment_id: 'pay-5', payment_no: 'ES5-1002-PAY-000005', payment_mode: 'CASH',
                            receipt_no: 'ES5-1002-RCP-000005', status: 'COMPLETED', paid_at: '2026-04-10T06:00:00Z',
                            student_total_attributed_amount: '1700.00', allocated_amount: '1700.00', advance_amount: '0.00',
                            allocations: [{ invoice_id: 'inv-apr', allocated_amount: '1700.00' }],
                        },
                    ],
                },
            });
        }
        if (u.includes('/payments/students/stu-deepak/advances')) {
            return mk({ success: true, data: { advance_credits: [] } });
        }
        if (u.includes('/billing/students/stu-deepak/statement')) {
            // Deliberately unsorted descending to assert UI chronological sort
            return mk({
                success: true,
                data: {
                    student: { id: 'stu-deepak', full_name: 'Deepak Kumar', student_code: 'ES5-1002-S-0001', admission_no: 'ADM-001', class_name: 'CLASS1', section_name: 'A', admission_date: '2026-04-01' },
                    invoices: [
                        {
                            id: 'inv-dec', invoice_no: 'ES5-1002-INV-000005', academic_year_id: 'ay-26', academic_year_code: '2026-27',
                            billing_period: '2026-12', billing_period_start_date: '2026-12-01', issue_date: '2026-12-01',
                            subtotal_amount: '1300.00', discount_amount: '0.00', total_amount: '1300.00',
                            paid_amount: '1300.00', adjusted_amount: '0.00', outstanding_amount: '0.00', status: 'PAID',
                            items: [
                                { fee_head_name: 'Examination Fee', description: 'Half-Yearly Exam Fee', fee_frequency: 'EXAM_SPECIFIC', net_amount: '200.00' },
                                { fee_head_name: 'Tuition Fee', description: 'Tuition Fee', fee_frequency: 'MONTHLY', net_amount: '1100.00' },
                            ],
                        },
                        {
                            id: 'inv-nov', invoice_no: 'ES5-1002-INV-000004', academic_year_id: 'ay-26', academic_year_code: '2026-27',
                            billing_period: '2026-11', billing_period_start_date: '2026-11-01', issue_date: '2026-11-01',
                            subtotal_amount: '1200.00', discount_amount: '0.00', total_amount: '1200.00',
                            paid_amount: '1200.00', adjusted_amount: '0.00', outstanding_amount: '0.00', status: 'PAID',
                            items: [{ fee_head_name: 'Tuition Fee', description: 'Tuition Fee', fee_frequency: 'MONTHLY', net_amount: '1200.00' }],
                        },
                        {
                            id: 'inv-apr', invoice_no: 'ES5-1002-INV-000001', academic_year_id: 'ay-26', academic_year_code: '2026-27',
                            billing_period: '2026-04', billing_period_start_date: '2026-04-01', issue_date: '2026-04-01',
                            subtotal_amount: '4000.00', discount_amount: '300.00', total_amount: '3700.00',
                            paid_amount: '3700.00', adjusted_amount: '0.00', outstanding_amount: '0.00', status: 'PAID',
                            items: [
                                { fee_head_name: 'Admission Fee', description: 'Admission Fee', fee_frequency: 'ONE_TIME', net_amount: '2500.00' },
                                { fee_head_name: 'Activity Fee', description: 'Science Picnic Charge', fee_frequency: 'CUSTOM', net_amount: '1200.00' },
                            ],
                        },
                    ],
                },
            });
        }
        return mk({ success: true, data: {} });
    },
};
sandbox.window.window = sandbox.window;
sandbox.window.document = sandbox.document;
sandbox.window.URL = sandbox.URL;
sandbox.window.Blob = sandbox.Blob;
sandbox.window.navigator = sandbox.navigator;
sandbox.window.atob = sandbox.atob;
sandbox.window.btoa = sandbox.btoa;
sandbox.self = sandbox.window;

// Load REAL jsPDF + AutoTable plugin in CommonJS context cleanly
global.window = sandbox.window;
global.self = sandbox.window;
global.navigator = sandbox.navigator;
global.document = sandbox.document;
global.atob = sandbox.atob;
global.btoa = sandbox.btoa;
const jspdfPkg = require('__JSPDF__');
sandbox.window.jspdf = jspdfPkg;
global.jspdf = jspdfPkg;
const atPkg = require('__AUTOTABLE__');
if (atPkg && typeof atPkg.applyPlugin === 'function') atPkg.applyPlugin(jspdfPkg.jsPDF);
if (typeof (new jspdfPkg.jsPDF()).autoTable !== 'function' && atPkg && typeof atPkg.default === 'function') {
    jspdfPkg.jsPDF.API.autoTable = function (opts) { return atPkg.default(this, opts); };
}
assert(jspdfPkg && jspdfPkg.jsPDF, 'Real jsPDF must initialize cleanly');

vm.createContext(sandbox);

// Wrap jsPDF constructor to save generated real binary PDFs to scratch and inspect PDF bytes!
const RealJsPDF = sandbox.window.jspdf.jsPDF;
assert(typeof (new RealJsPDF()).autoTable === 'function', 'autoTable plugin must attach to jsPDF');
sandbox.window.jspdf.jsPDF = function (...args) {
    const inst = new RealJsPDF(...args);
    const origSave = inst.save.bind(inst);
    inst.save = function (fname) {
        const ab = inst.output('arraybuffer');
        const buf = Buffer.from(ab);
        generatedBuffers.push({ fname, buf });
        const outFile = path.join('__SCRATCH__', fname);
        fs.writeFileSync(outFile, buf);
        return outFile;
    };
    const origOutput = inst.output.bind(inst);
    inst.output = function (type, opts) {
        const res = origOutput(type, opts);
        if (type === 'blob') {
            const ab = origOutput('arraybuffer');
            const buf = Buffer.from(ab);
            generatedBuffers.push({ fname: 'last.pdf', buf });
        }
        return res;
    };
    return inst;
};

vm.runInContext(fs.readFileSync('__DOCS__', 'utf8'), sandbox);
vm.runInContext(fs.readFileSync('__FEE__', 'utf8'), sandbox);

(async () => {
    const FeeUI = sandbox.window.FeeUI;
    const ErpDocs = sandbox.window.ErpDocs;

    // 1. Deepak Kumar Statement UI & Totals Verification (6500 gross - 300 concession = 6200 net, 6200 paid, 0 due)
    await FeeUI.pickHistoryStudent('stu-deepak');
    const b = FeeUI.state.lastStatementBundle;
    assert(b && b.totals, 'Statement bundle must populate');
    assert.strictEqual(b.totals.gross_demand, '6500.00');
    assert.strictEqual(b.totals.total_concessions, '300.00');
    assert.strictEqual(b.totals.net_demand, '6200.00');
    assert.strictEqual(b.totals.cash_online_paid, '6200.00');
    assert.strictEqual(b.totals.outstanding_balance, '0.00');

    // Chronological sorting: April -> November -> December
    assert.deepStrictEqual(b.rows.map((r) => r.billing_period), ['April 2026', 'November 2026', 'December 2026']);
    // Multiple receipts attached to inv-apr
    assert(b.rows[0].receipt_dates_label.includes('ES5-1002-RCP-000005') && b.rows[0].receipt_dates_label.includes('ES5-1002-RCP-000006'));
    // Readable frequencies, supplementary description preserved, NO raw technical EXAM_SPECIFIC/ONE_TIME/MONTHLY
    assert(b.rows[0].fee_heads_label.includes('Activity Fee — Science Picnic Charge (Additional Charge)'));
    assert(!b.rows[0].fee_heads_label.includes('ONE_TIME'));
    assert(b.rows[2].fee_heads_label.includes('Examination Fee — Half-Yearly Exam Fee (Exam)'));
    assert(!b.rows[2].fee_heads_label.includes('EXAM_SPECIFIC'));
    assert(!b.rows[2].fee_heads_label.includes('Tuition Fee — Tuition Fee'));

    // 2. Real Receipt PDF generation (RCP-000008: INR 200 Examination Fee + INR 1100 Tuition Fee = INR 1300)
    const rcp8Payload = {
        document_metadata: {
            copy_label: 'ORIGINAL',
            is_reprint_request: false,
            presentation_copy_notice: 'Any PDF or print file generated by the desktop application from this payload is a presentation copy of authoritative ERP backend records and is not inherently tamper-proof.',
        },
        school: {
            school_id: 's1',
            school_name: 'IndicPro Model Public School',
            udise_code: '09123456789',
            official_phone: '+91-9876543210',
            official_email: 'office@indicproschool.edu.in',
            website: 'https://indicproschool.edu.in',
            timezone: 'Asia/Kolkata',
            address: { display: 'Sector 12, Lucknow, Uttar Pradesh' },
            has_historical_branding_snapshot: true,
            branding: {
                show_logo: false, show_udise_code: true, show_contact_info: true, effective_show_website: true,
                show_school_stamp: true, authorized_signatory_designation: 'Principal',
                default_paper_size: 'A4',
                report_header_text: 'Official School Fee Receipt',
                report_footer_text: 'Countersigned School Office Copy',
            },
        },
        receipt: {
            receipt_no: 'ES5-1002-RCP-000008',
            receipt_type: 'INVOICE_PAYMENT',
            payment_no: 'ES5-1002-PAY-000008',
            payment_mode: 'CASH',
            issued_at: '2026-12-19T06:00:00Z',
            payer_name: 'Ramesh Kumar',
            status: 'ACTIVE',
            total_received_amount: '1300.00',
            allocated_amount: '1300.00',
            newly_collected_advance_amount: '0.00',
            manual_verification_declaration: 'Manually entered transaction references do not independently verify settlement through a payment gateway or bank API.',
            guardian: { full_name: 'Ramesh Kumar' },
            collected_by: { actor_name: 'Sunita Cashier', actor_code: 'CSH-01' },
            student: {
                student_name: 'Deepak Kumar', admission_no: 'ADM-001',
                current_class: 'CLASS1', current_section: 'A', current_academic_session: '2026-27',
            },
            allocations: [{
                student_name: 'Deepak Kumar',
                invoice_no: 'ES5-1002-INV-000005',
                billing_period: '2026-12',
                academic_year_code: '2026-27',
                allocated_amount: '1300.00',
                fee_particulars: [
                    { fee_head_name: 'Examination Fee', fee_frequency: 'EXAM_SPECIFIC', description: 'Half-Yearly Exam Fee', net_amount: '200.00' },
                    { fee_head_name: 'Tuition Fee', fee_frequency: 'MONTHLY', description: 'Tuition Fee', net_amount: '1100.00' },
                ],
            }],
            status_presentation: {},
        },
        current_status: {},
    };

    await ErpDocs.exportReceiptPDF(rcp8Payload, 'sample_rcp_000008_a4.pdf');
    // Also generate A5 Reprint sample cleanly
    const a5ReprintPayload = JSON.parse(JSON.stringify(rcp8Payload));
    a5ReprintPayload.document_metadata.is_reprint_request = true;
    a5ReprintPayload.school.branding.default_paper_size = 'A5';
    await ErpDocs.exportReceiptPDF(a5ReprintPayload, 'sample_rcp_000008_a5_reprint.pdf');

    // Generate Real Deepak Kumar Annual Statement PDF
    await ErpDocs.exportStudentStatementPDF(b, 'sample_deepak_statement_a4.pdf');

    // Inspect binary PDF outputs cleanly (jsPDF embeds raw uncompressed streams / text strings & /URI links!)
    const a4File = fs.readFileSync(path.join('__SCRATCH__', 'sample_rcp_000008_a4.pdf'), 'latin1');
    const a5File = fs.readFileSync(path.join('__SCRATCH__', 'sample_rcp_000008_a5_reprint.pdf'), 'latin1');
    const stmtFile = fs.readFileSync(path.join('__SCRATCH__', 'sample_deepak_statement_a4.pdf'), 'latin1');

    assert(a4File.startsWith('%PDF-1.'), 'A4 receipt must be valid PDF');
    assert(a5File.startsWith('%PDF-1.'), 'A5 reprint receipt must be valid PDF');
    assert(stmtFile.startsWith('%PDF-1.'), 'Statement must be valid PDF');

    // Check clickable www.indicpro.com URI link + footer strings in generated PDFs
    [a4File, a5File, stmtFile].forEach((raw) => {
        assert(raw.includes('http://www.indicpro.com'), 'Clickable www.indicpro.com /URI link must exist in PDF');
        assert(raw.includes('Simplifying School Administration'), 'IndicPro tagline missing');
        assert(!raw.includes('tamper-proof'), 'Technical tamper-proof disclaimer leaked into PDF');
        assert(!raw.includes('ERP backend records'), 'Technical ERP backend disclaimer leaked into PDF');
        assert(!raw.includes('payment gateway'), 'Technical payment gateway disclaimer leaked into PDF');
        assert(!raw.includes('EXAM_SPECIFIC'), 'Technical EXAM_SPECIFIC code leaked into PDF');
    });
    assert(a4File.includes('December 2026'), 'Formatted month December 2026 must appear in Receipt PDF');
    assert(a4File.includes('INR 200.00') && a4File.includes('INR 1100.00') && a4File.includes('INR 1300.00'), 'Component & total amounts missing');
    assert(a5File.includes('REPRINT'), 'A5 Reprint copy marker missing');
    assert(stmtFile.includes('6500.00') && stmtFile.includes('300.00') && stmtFile.includes('6200.00'), 'Deepak totals missing in Statement PDF');

    rebateScenario = true;
    await FeeUI.pickHistoryStudent('stu-deepak');
    const rb = FeeUI.state.lastStatementBundle;
    assert.strictEqual(rb.totals.gross_demand, '5000.00');
    assert.strictEqual(rb.totals.total_concessions, '1000.00');
    assert.strictEqual(rb.totals.net_demand, '4000.00');
    assert.strictEqual(rb.totals.cash_online_paid, '3500.00');
    assert.strictEqual(rb.totals.advance_adjusted, '0.00');
    assert.strictEqual(rb.totals.outstanding_balance, '500.00');
    assert(els.hist_statement_box.innerHTML.includes('INR 4000.00'));
    const xlsx = require('__XLSX__');
    let workbookBytes;
    sandbox.window.XLSX = xlsx;
    xlsx.writeFile = (workbook) => { workbookBytes = xlsx.write(workbook, {type:'buffer', bookType:'xlsx'}); };
    await FeeUI.exportStudentStatement('xlsx');
    const workbook = xlsx.read(workbookBytes, {type:'buffer'});
    const excelRows = xlsx.utils.sheet_to_json(workbook.Sheets[workbook.SheetNames[0]], {header:1});
    const excel = {columns: excelRows[0], rows: excelRows.slice(1)};
    for (const [column, value] of [['Total Discounts','1000.00'], ['Net Bill','4000.00'], ['Actual Paid','3500.00'], ['Balance','500.00']]) {
        assert.strictEqual(excel.rows[0][excel.columns.indexOf(column)], value);
    }
    await ErpDocs.exportStudentStatementPDF(rb, 'rebate_statement.pdf');
    const rebatePdf = fs.readFileSync(path.join('__SCRATCH__', 'rebate_statement.pdf'), 'latin1');
    for (const value of ['5000.00', '1000.00', '4000.00', '3500.00', '500.00']) assert(rebatePdf.includes(value));

    console.log('STEP14_4G18_REAL_PDF_AND_DEEPAK_OK');
})().catch((e) => { console.error(e); process.exit(1); });
""".replace("__DOCS__", docs_js.replace("\\", "\\\\")).replace("__FEE__", fee_js.replace("\\", "\\\\")).replace("__JSPDF__", jspdf_js.replace("\\", "\\\\")).replace("__AUTOTABLE__", autotable_js.replace("\\", "\\\\")).replace("__XLSX__", xlsx_js.replace("\\", "\\\\")).replace("__SCRATCH__", SCRATCH_DIR.replace("\\", "\\\\"))

    proc = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "STEP14_4G18_REAL_PDF_AND_DEEPAK_OK" in proc.stdout

    # Verify the generated real PDF files on disk
    for fname in ("sample_rcp_000008_a4.pdf", "sample_rcp_000008_a5_reprint.pdf", "sample_deepak_statement_a4.pdf"):
        fpath = os.path.join(SCRATCH_DIR, fname)
        assert os.path.isfile(fpath) and os.path.getsize(fpath) > 2000, f"Invalid generated PDF: {fpath}"


def test_receipt_share_helper_phone_normalization_pdf_staging_and_channels(tmp_path):
    import base64
    from desktop_app.receipt_share_helper import (
        build_receipt_pdf_filename,
        detect_share_capabilities,
        normalize_phone_number,
        prepare_and_launch_share,
    )

    # 1. Phone normalization: Indian mobiles + international preservation + invalid rejection
    assert normalize_phone_number("9876543210")["e164"] == "+919876543210"
    assert normalize_phone_number("09876-543210")["e164"] == "+919876543210"
    assert normalize_phone_number("91 98765 43210")["e164"] == "+919876543210"
    assert normalize_phone_number("+44 7911 123456")["e164"] == "+447911123456"
    assert normalize_phone_number("+1 (415) 555-0123")["e164"] == "+14155550123"
    assert normalize_phone_number("00971501234567")["e164"] == "+971501234567"
    assert normalize_phone_number("9999999999")["ok"] is False
    assert normalize_phone_number("12345")["ok"] is False
    assert normalize_phone_number("abc")["ok"] is False

    # 2. Capability detection never claims WhatsApp registration verification
    caps_full = detect_share_capabilities(
        protocol_probe=lambda s: s in ("whatsapp", "mailto", "sms"),
        desktop_path_probe=lambda: False,
    )
    assert caps_full["whatsapp_desktop_installed"] is True
    assert caps_full["whatsapp_web_supported"] is True
    assert caps_full["email_client_available"] is True
    assert caps_full["sms_client_available"] is True
    assert caps_full["whatsapp_registration_verifiable"] is False

    caps_none = detect_share_capabilities(protocol_probe=lambda _s: False, desktop_path_probe=lambda: False)
    assert caps_none["whatsapp_desktop_installed"] is False
    assert caps_none["email_client_available"] is False
    assert caps_none["sms_client_available"] is False

    # 3. Real PDF staging + recipient confirmation guard + honest launch results
    sample_pdf_b64 = base64.b64encode(b"%PDF-1.4\n%MockReceipt\n").decode("ascii")
    assert build_receipt_pdf_filename("ES5-1002-RCP-000008") == "Fee_Receipt_ES5-1002-RCP-000008.pdf"

    # Recipient confirmation required
    with pytest.raises(ValueError, match="confirm"):
        prepare_and_launch_share(
            channel="WHATSAPP_DESKTOP",
            receipt_no="ES5-1002-RCP-000008",
            pdf_base64=sample_pdf_b64,
            recipient="9876543210",
            message="Hello",
            confirm_recipient=False,
            target_dir=tmp_path,
        )

    launched = []
    res_wa_desk = prepare_and_launch_share(
        channel="WHATSAPP_DESKTOP",
        receipt_no="ES5-1002-RCP-000008",
        pdf_base64=sample_pdf_b64,
        recipient="09876543210",
        message="Dear Ramesh Kumar, Payment received",
        confirm_recipient=True,
        target_dir=tmp_path,
        capabilities_fn=lambda: caps_full,
        clipboard_fn=lambda _p: True,
        launcher_fn=lambda u: launched.append(u),
        reveal_fn=lambda _p: False,
    )
    assert res_wa_desk["launch_status"] == "CHAT_OPENED_PENDING_USER_SEND"
    assert res_wa_desk["recipient_normalized"] == "+919876543210"
    assert res_wa_desk["clipboard_copied"] is True
    assert res_wa_desk["whatsapp_registration_status"] == "UNVERIFIED"
    assert launched[-1].startswith("whatsapp://send?phone=919876543210&text=")
    assert os.path.isfile(res_wa_desk["staged_pdf_path"])
    assert "sent" not in res_wa_desk["message"].lower() and "delivered" not in res_wa_desk["message"].lower()

    # WhatsApp Desktop unavailable -> clean fallback metadata to WhatsApp Web
    res_wa_unavail = prepare_and_launch_share(
        channel="WHATSAPP_DESKTOP",
        receipt_no="ES5-1002-RCP-000008",
        pdf_base64=sample_pdf_b64,
        recipient="+44 7911 123456",
        message="Receipt copy",
        confirm_recipient=True,
        target_dir=tmp_path,
        capabilities_fn=lambda: caps_none,
        clipboard_fn=lambda _p: False,
        launcher_fn=lambda _u: None,
    )
    assert res_wa_unavail["launch_status"] == "WHATSAPP_DESKTOP_UNAVAILABLE"
    assert res_wa_unavail["fallback_channel"] == "WHATSAPP_WEB"
    assert res_wa_unavail["launch_uri"].startswith("https://wa.me/447911123456?text=")

    # Email & SMS when client available vs missing
    res_mail = prepare_and_launch_share(
        channel="EMAIL",
        receipt_no="ES5-1002-RCP-000008",
        pdf_base64=sample_pdf_b64,
        recipient="ramesh@example.com",
        subject="Fee Payment Receipt – Deepak Kumar – ES5-1002-RCP-000008",
        message="Receipt attached",
        confirm_recipient=True,
        target_dir=tmp_path,
        capabilities_fn=lambda: caps_full,
        clipboard_fn=lambda _p: True,
        launcher_fn=lambda u: launched.append(u),
    )
    assert res_mail["launch_status"] == "MAIL_CLIENT_OPENED_PENDING_USER_SEND"
    assert launched[-1].startswith("mailto:ramesh%40example.com?subject=")

    res_sms_miss = prepare_and_launch_share(
        channel="SMS",
        receipt_no="ES5-1002-RCP-000008",
        pdf_base64=sample_pdf_b64,
        recipient="9876543210",
        message="SMS msg",
        confirm_recipient=True,
        target_dir=tmp_path,
        capabilities_fn=lambda: caps_none,
        launcher_fn=lambda _u: None,
    )
    assert res_sms_miss["launch_status"] == "SMS_CLIENT_UNAVAILABLE"
    assert res_sms_miss["launch_uri"].startswith("sms:+919876543210?body=")


def test_desktop_share_proxy_rbac_and_csrf_guards(monkeypatch, tmp_path):
    import base64
    from flask import Flask
    import desktop_app.erp_routes as erp_routes

    app = Flask(__name__)
    app.secret_key = "test-secret"
    app.register_blueprint(erp_routes.desktop_erp_bp)

    sample_pdf_b64 = base64.b64encode(b"%PDF-1.4\n%Test\n").decode("ascii")
    launched = []
    monkeypatch.setattr(erp_routes, "prepare_and_launch_share", lambda **kw: {
        "channel": kw["channel"],
        "filename": f"Fee_Receipt_{kw['receipt_no']}.pdf",
        "staged_pdf_path": str(tmp_path / "Fee_Receipt_R1.pdf"),
        "launch_status": "CHAT_OPENED_PENDING_USER_SEND",
        "message": "Opened WhatsApp Web.",
    })
    monkeypatch.setattr(erp_routes, "detect_share_capabilities", lambda: {"whatsapp_desktop_installed": False, "whatsapp_web_supported": True})

    fake_erp = type("FakeErp", (), {"request": lambda *a, **kw: {"ok": True, "status_code": 200, "data": {"guardian_contacts": [{"full_name": "Ramesh Kumar", "mobile": "9876543210"}]}}})()
    monkeypatch.setattr(erp_routes, "erp_client", fake_erp)

    client = app.test_client()

    # 1. Unauthenticated denied
    assert client.get("/api/desktop/erp/receipts/share-capabilities").status_code == 401

    # 2. SUPER_ADMIN / TEACHER denied for financial receipt sharing
    with client.session_transaction() as sess:
        sess["erp_jwt"] = "tok"
        sess["school_id"] = "11111111-1111-4111-8111-111111111111"
        sess["role"] = "TEACHER"
        sess["_desktop_csrf_token"] = "csrf-123"
    assert client.get("/api/desktop/erp/receipts/share-capabilities").status_code == 403
    assert client.get("/api/desktop/erp/payments/receipts/22222222-2222-4222-8222-222222222222/share-contacts").status_code == 403

    # 3. CASHIER & TEACHER_ADMIN allowed; POST without CSRF rejected
    with client.session_transaction() as sess:
        sess["role"] = "CASHIER"
    assert client.get("/api/desktop/erp/receipts/share-capabilities").status_code == 200
    assert client.get("/api/desktop/erp/payments/receipts/22222222-2222-4222-8222-222222222222/share-contacts").status_code == 200

    # Missing CSRF rejected
    no_csrf = client.post(
        "/api/desktop/erp/receipts/prepare-share",
        json={"channel": "WHATSAPP_WEB", "receipt_no": "R1", "pdf_base64": sample_pdf_b64, "recipient": "9876543210", "confirm_recipient": True},
    )
    assert no_csrf.status_code == 403

    # Valid CSRF succeeds
    ok_res = client.post(
        "/api/desktop/erp/receipts/prepare-share",
        headers={"X-CSRF-Token": "csrf-123"},
        json={"channel": "WHATSAPP_WEB", "receipt_no": "R1", "pdf_base64": sample_pdf_b64, "recipient": "9876543210", "confirm_recipient": True},
    )
    assert ok_res.status_code == 200
    assert ok_res.get_json()["data"]["launch_status"] == "CHAT_OPENED_PENDING_USER_SEND"


def test_js_receipt_share_modal_guardian_detection_message_and_buttons():
    node = _node_or_skip()
    docs_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_documents.js")
    fee_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_fee_management.js")
    modal_html = os.path.join(ROOT_DIR, "desktop_app", "templates", "_erp_receipt_share_modal.html")
    assert os.path.isfile(modal_html)

    harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

function makeEl(id) {
    return {
        id, value: '', checked: false, disabled: false, innerHTML: '', textContent: '',
        style: { display: '' }, dataset: {}, options: [], selectedIndex: 0,
        classList: { _s: new Set(), add(c){this._s.add(c);}, remove(c){this._s.delete(c);}, contains(c){return this._s.has(c);} },
        addEventListener() {}, removeAttribute() {}, select() {},
    };
}
const els = {};
[
    'rct-share-modal', 'rct_share_hdr_meta', 'rct_share_warn', 'rct_share_detect_note',
    'rct_share_recipient_select', 'rct_share_guardian_name', 'rct_share_phone',
    'rct_share_phone_hint', 'rct_share_email', 'rct_share_confirm_chk',
    'rct_share_email_subject', 'rct_share_message', 'rct_share_pdf_filename',
    'rct_share_caps_bar', 'rct_share_reveal_chk', 'rct_share_result',
    'cf-preview-box', 'cf_adv_only_preview_box', 'hist-tbody', 'rct-tbody',
].forEach((id) => { els[id] = makeEl(id); });

let postedShareBody = null;
const sandbox = {
    console, Math, Date, Set, Promise, JSON, URLSearchParams, Intl, Number, String, Array, Object,
    Uint8Array, ArrayBuffer, Blob: class { constructor(parts){ this.parts = parts; } },
    atob: (b) => Buffer.from(b, 'base64').toString('binary'),
    btoa: (s) => Buffer.from(s, 'binary').toString('base64'),
    navigator: { clipboard: { writeText: async () => {} } },
    document: {
        getElementById: (id) => els[id] || null,
        querySelector: () => null,
        querySelectorAll: () => [],
        addEventListener: () => {},
        execCommand: () => true,
    },
    window: {
        FEE_MGMT_CFG: { billCaps: {}, payCaps: { collect: true, reports_read: true }, paymentModes: [] },
        ErpCentralCache: { getMaster: async () => ({}), getStatus: async () => ({}) },
        jspdf: {
            jsPDF: function () {
                return {
                    internal: { pageSize: { getWidth: () => 210, getHeight: () => 297 }, getNumberOfPages: () => 1 },
                    setPage(){}, setFontSize(){}, setTextColor(){}, setDrawColor(){}, setFont(){},
                    setFillColor(){}, rect(){}, text(){}, textWithLink(){}, line(){}, autoTable(){},
                    getTextWidth: () => 20, lastAutoTable: { finalY: 110 },
                    output: (t) => t === 'datauristring' ? 'data:application/pdf;base64,JVBERi0xLjQK' : new ArrayBuffer(12),
                };
            },
        },
    },
    fetch: async (url, init) => {
        const u = String(url);
        const mk = (obj) => ({ ok: true, status: 200, text: async () => JSON.stringify(obj), json: async () => obj });
        if (u.includes('/share-contacts')) {
            return mk({
                success: true,
                data: {
                    guardian_contacts: [
                        { guardian_id: 'g-pri', full_name: 'Ramesh Kumar', relationship: 'FATHER', mobile: '9876543210', alternate_mobile: '+44 7911 123456', email: 'ramesh@example.com', is_primary_contact: true, is_fee_payer: true },
                        { guardian_id: 'g-sec', full_name: 'Sunita Devi', relationship: 'MOTHER', mobile: '9876500002', email: 'sunita@example.com', is_primary_contact: false },
                    ],
                },
            });
        }
        if (u.includes('/share-capabilities')) {
            return mk({ success: true, data: { whatsapp_desktop_installed: true, whatsapp_web_supported: true, email_client_available: true, sms_client_available: false } });
        }
        if (u.includes('/document-data')) {
            return mk({
                success: true,
                data: {
                    document_metadata: { is_reprint_request: false, copy_label: 'ORIGINAL' },
                    school: { school_name: 'IndicPro Model Public School', timezone: 'Asia/Kolkata', branding: {}, has_historical_branding_snapshot: false },
                    receipt: {
                        receipt_id: 'rct-8', receipt_no: 'ES5-1002-RCP-000008', payment_mode: 'CASH',
                        issued_at: '2026-12-19T06:00:00Z', payer_name: 'Ramesh Kumar', status: 'ACTIVE',
                        total_received_amount: '1300.00',
                        student: { student_id: 'stu-1', student_name: 'Deepak Kumar', current_class: 'CLASS1', current_section: 'A', current_academic_session: '2026-27' },
                        allocations: [{ invoice_no: 'INV-5', billing_period: '2026-12', academic_year_code: '2026-27', allocated_amount: '1300.00', fee_particulars: [{ fee_head_name: 'Tuition Fee', net_amount: '1300.00' }] }],
                    },
                    current_status: { original_receipt_amount: '1300.00' },
                },
            });
        }
        if (u.includes('/receipts/prepare-share')) {
            postedShareBody = JSON.parse(init.body);
            return mk({ success: true, data: { launch_status: 'CHAT_OPENED_PENDING_USER_SEND', staged_pdf_path: 'C:\\Downloads\\Fee_Receipt_ES5-1002-RCP-000008.pdf', message: 'Opened WhatsApp Desktop chat for +919876543210.' } });
        }
        return mk({ success: true, data: {} });
    },
};
sandbox.window.window = sandbox.window;
sandbox.window.document = sandbox.document;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync('__DOCS__', 'utf8'), sandbox);
vm.runInContext(fs.readFileSync('__FEE__', 'utf8'), sandbox);

(async () => {
    const FeeUI = sandbox.window.FeeUI;
    const feeSrc = fs.readFileSync('__FEE__', 'utf8');
    // Confirm Share buttons sit beside all 4 existing Receipt PDF buttons
    const shareMatches = feeSrc.match(/FeeUI\.openShareModal\(/g) || [];
    assert(shareMatches.length >= 4, 'Share button must be placed beside Payment Success (Invoice + Advance), Fee History, and Fee Receipts PDF buttons');

    // Open share modal with primary + secondary + alternate guardians
    await FeeUI.openShareModal('rct-8', false);
    assert.strictEqual(els.rct_share_guardian_name.value, 'Ramesh Kumar');
    assert.strictEqual(els.rct_share_phone.value, '+919876543210');
    assert.strictEqual(els.rct_share_email.value, 'ramesh@example.com');
    assert.strictEqual(els.rct_share_pdf_filename.textContent, 'Fee_Receipt_ES5-1002-RCP-000008.pdf');
    assert.strictEqual(els.rct_share_email_subject.value, 'Fee Payment Receipt \u2013 Deepak Kumar \u2013 ES5-1002-RCP-000008');

    const msg = els.rct_share_message.value;
    assert(msg.includes('Dear Ramesh Kumar,'));
    assert(msg.includes('Student: Deepak Kumar'));
    assert(msg.includes('Class: CLASS1 \u2013 A'));
    assert(msg.includes('Academic Session: 2026-27'));
    assert(msg.includes('Amount Received: INR 1300.00'));
    assert(msg.includes('Payment Date: 19-12-2026'));
    assert(msg.includes('Payment Mode: CASH'));
    assert(msg.includes('Receipt No: ES5-1002-RCP-000008'));
    assert(msg.includes('Powered by IndicPro \u2013 Smart School Management ERP'));
    assert(!msg.toLowerCase().includes('outstanding'), 'Message must not include outstanding balances');

    // Confirm recipient checkbox gate works
    els.rct_share_confirm_chk.checked = false;
    await FeeUI.triggerShareChannel('WHATSAPP_DESKTOP');
    assert.strictEqual(postedShareBody, null, 'Sharing must require confirmation checkbox');

    // Manual override updates temporary send without altering records & normalizes Indian mobile
    els.rct_share_guardian_name.value = 'Ramesh Guardian Override';
    FeeUI.onShareGuardianNameEdit();
    assert(els.rct_share_message.value.includes('Dear Ramesh Guardian Override,'));
    els.rct_share_phone.value = '9876543210';
    els.rct_share_confirm_chk.checked = true;
    await FeeUI.triggerShareChannel('WHATSAPP_DESKTOP');
    assert.strictEqual(postedShareBody.recipient, '+919876543210');
    assert.strictEqual(postedShareBody.receipt_no, 'ES5-1002-RCP-000008');
    assert.strictEqual(postedShareBody.confirm_recipient, true);

    console.log('RECEIPT_SMART_SHARE_JS_OK');
})().catch((e) => { console.error(e); process.exit(1); });
""".replace("__DOCS__", docs_js.replace("\\", "\\\\")).replace("__FEE__", fee_js.replace("\\", "\\\\"))

    proc = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "RECEIPT_SMART_SHARE_JS_OK" in proc.stdout
