"""Step 14.11 regression tests: Fee Receipt PDF Remaining Due (Selected Bills) & Counter Remarks."""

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


def test_step14_11_receipt_selected_bills_remaining_due_and_counter_remarks():
    node = _node_or_skip()
    docs_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_documents.js")

    harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const renderedPdfs = [];

class FakeJsPDF {
    constructor(opts) {
        this.opts = opts || {};
        this.pages = [1];
        this.curPage = 1;
        this.texts = [];
        this.lines = [];
        this.rects = [];
        this.tables = [];
        this.lastAutoTable = { finalY: 110 };
        this.internal = {
            pageSize: {
                getWidth: () => ((opts && opts.format === 'a5') ? 148 : 210),
                getHeight: () => ((opts && opts.format === 'a5') ? 210 : 297),
            },
            getNumberOfPages: () => this.pages.length,
        };
    }
    setFontSize() {}
    setFont() {}
    setTextColor() {}
    setDrawColor() {}
    setFillColor() {}
    rect(x, y, w, h, style) { this.rects.push({ page: this.curPage, x, y, w, h, style }); }
    line(x1, y1, x2, y2) { this.lines.push({ page: this.curPage, x1, y1, x2, y2 }); }
    getTextWidth(txt) { return String(txt || '').length * 1.8; }
    text(txt, x, y) { this.texts.push({ page: this.curPage, txt: String(txt), x, y }); }
    textWithLink(txt, x, y) { this.texts.push({ page: this.curPage, txt: String(txt), x, y }); }
    addPage() { this.pages.push(this.pages.length + 1); this.curPage = this.pages.length; }
    setPage(n) { this.curPage = n; }
    autoTable(cfg) {
        this.tables.push(cfg);
        this.lastAutoTable = { finalY: (cfg.startY || 80) + 28 };
    }
    save(name) { renderedPdfs.push({ name, instance: this }); }
    output() { return 'data:application/pdf;base64,ZmFrZQ=='; }
}

const sandbox = {
    window: { jspdf: { jsPDF: FakeJsPDF } },
    document: { createElement: () => ({}), querySelector: () => null },
    fetch: async () => ({ ok: false }),
    alert: (m) => { throw new Error('Unexpected alert: ' + m); },
    Blob: function(parts) { this.parts = parts; },
    URL: { createObjectURL: () => 'blob:mock', revokeObjectURL: () => {} },
    navigator: {},
    console,
    Date,
};
sandbox.window.document = sandbox.document;
vm.runInNewContext(fs.readFileSync('__DOCS__', 'utf8'), sandbox);
const ErpDocs = sandbox.window.ErpDocs;

(async () => {
    const baseSch = {
        school_name: 'IndicPro Demo School',
        timezone: 'Asia/Kolkata',
        has_historical_branding_snapshot: true,
        branding: { show_logo: false, default_paper_size: 'A4' },
    };

    // 1. Production scenario: 12000 invoice, 8000 prev paid (4000 before), 2100 paid -> 1900 remaining + Counter Remarks
    const prodDoc = {
        document_metadata: { copy_label: 'ORIGINAL', is_reprint_request: false },
        school: baseSch,
        receipt: {
            receipt_no: 'ES5-1002-RCP-000010',
            receipt_type: 'INVOICE_PAYMENT',
            payment_no: 'ES5-1002-PAY-000010',
            payment_mode: 'CASH',
            issued_at: '2026-12-20T09:15:00Z',
            payer_name: 'Mahesh Kumar',
            status: 'ACTIVE',
            total_received_amount: '2100.00',
            allocated_amount: '2100.00',
            newly_collected_advance_amount: '0.00',
            reference_summary: { remarks: '1900 dues hai' },
            student: { student_name: 'Rohan Kumar', admission_no: 'ADM-41', current_class: { class_name: 'Class 5' }, current_section: { section_name: 'A' } },
            academic_session_attribution: { academic_year_code: '2026-27' },
            allocations: [{
                invoice_id: '11111111-1111-4111-8111-111111111101',
                invoice_no: 'INV-DEC-01',
                billing_period: '2026-12',
                academic_year_code: '2026-27',
                invoice_total_amount: '12000.00',
                paid_before: '8000.00',
                remaining_before: '4000.00',
                allocated_amount: '2100.00',
                remaining_after: '1900.00',
                fee_particulars: [{ fee_head_name: 'Monthly Tuition Fee', net_amount: '12000.00' }],
            }],
            status_presentation: {},
        },
        current_status: { total_outstanding: '9999.00', upcoming_outstanding: '4800.00', net_settled_amount: '2100.00' },
    };

    await ErpDocs.exportReceiptPDF(prodDoc, 'rcp_orig.pdf');

    // Reprint later when live current_status changed (e.g. another bill settled/added) -> MUST stay INR 1900.00
    const reprintDoc = JSON.parse(JSON.stringify(prodDoc));
    reprintDoc.document_metadata = { copy_label: 'REPRINT / DUPLICATE COPY', is_reprint_request: true };
    reprintDoc.current_status = { total_outstanding: '0.00', upcoming_outstanding: '0.00', net_settled_amount: '2100.00' };
    await ErpDocs.exportReceiptPDF(reprintDoc, 'rcp_reprint.pdf');

    for (const idx of [0, 1]) {
        const inst = renderedPdfs[idx].instance;
        const txtList = inst.texts.map((t) => t.txt);
        const joined = txtList.join('\n');
        assert(joined.includes('Total Amount Received:'), 'Missing Total Amount Received');
        assert(joined.includes('INR 2100.00'), 'Missing INR 2100.00 received');
        assert(joined.includes('Remaining Due (Selected Bills):'), 'Missing Remaining Due (Selected Bills) label');
        assert(joined.includes('INR 1900.00'), 'Expected INR 1900.00 remaining due');
        assert(joined.includes('Counter Remarks: 1900 dues hai'), 'Expected Counter Remarks text');
        assert(!joined.includes('9999.00'), 'Unselected live total outstanding must never leak');
        assert(!joined.includes('4800.00'), 'Upcoming outstanding must never leak');

        // Ordering check: Remaining Due inside/above Amount in Words; Counter Remarks below Amount in Words & above Authorized Signatory
        const remDueY = inst.texts.find((t) => t.txt === 'Remaining Due (Selected Bills):').y;
        const wordsY = inst.texts.find((t) => t.txt.startsWith('Amount in Words:')).y;
        const remkY = inst.texts.find((t) => t.txt.startsWith('Counter Remarks:')).y;
        const sigY = inst.texts.find((t) => t.txt.includes('Authorized Signatory')).y;
        assert(remDueY < wordsY && wordsY < remkY && remkY < sigY, 'Section vertical ordering invalid');
    }

    // 2. Fully settled selected bills -> INR 0.00 (even with unselected months pending in current_status)
    await ErpDocs.exportReceiptPDF({
        document_metadata: { copy_label: 'ORIGINAL' },
        school: baseSch,
        receipt: {
            receipt_no: 'RCP-FULL-01',
            receipt_type: 'INVOICE_PAYMENT',
            payment_no: 'PAY-FULL-01',
            payment_mode: 'UPI',
            issued_at: '2026-12-20T10:00:00Z',
            payer_name: 'Anita',
            status: 'ACTIVE',
            total_received_amount: '1500.00',
            allocated_amount: '1500.00',
            reference_summary: { remarks: '' }, // Empty remarks -> must be omitted cleanly
            student: { student_name: 'Kiran', admission_no: 'ADM-52' },
            allocations: [{
                invoice_id: '22222222-2222-4222-8222-222222222201',
                invoice_no: 'INV-DEC-02',
                billing_period: '2026-12',
                allocated_amount: '1500.00',
                remaining_after: '0.00',
            }],
            status_presentation: {},
        },
        current_status: { total_outstanding: '3600.00' },
    }, 'rcp_settled.pdf');
    const settledTxt = renderedPdfs[2].instance.texts.map((t) => t.txt).join('\n');
    assert(settledTxt.includes('Remaining Due (Selected Bills):') && settledTxt.includes('INR 0.00'), 'Settled bill must display INR 0.00');
    assert(!settledTxt.includes('Counter Remarks:'), 'Empty remarks must be omitted');
    assert(!settledTxt.includes('3600.00'), 'Unselected outstanding must not leak');

    // 3. Multi-month + sibling payment + duplicate invoice_id guard (counts unique invoice once!)
    await ErpDocs.exportReceiptPDF({
        document_metadata: { copy_label: 'ORIGINAL' },
        school: baseSch,
        receipt: {
            receipt_no: 'RCP-MULTI-FAM',
            receipt_type: 'FAMILY_INVOICE_PAYMENT',
            payment_no: 'PAY-MULTI-FAM',
            payment_mode: 'CARD',
            issued_at: '2026-12-21T11:00:00Z',
            payer_name: 'Guardian X',
            status: 'ACTIVE',
            total_received_amount: '3000.00',
            allocated_amount: '3000.00',
            guardian: { full_name: 'Guardian X' },
            family_students: [
                { student_name: 'S1', allocated_total: '2000.00', advance_amount: '0.00', remaining_outstanding: '7777.00' },
                { student_name: 'S2', allocated_total: '1000.00', advance_amount: '0.00', remaining_outstanding: '8888.00' },
            ],
            reference_summary: { remarks: 'Line1 part paid\nLine2 balance due Jan' },
            allocations: [
                { invoice_id: 'inv-a', invoice_no: 'INV-A', student_name: 'S1', billing_period: '2026-11', allocated_amount: '1000.00', remaining_after: '0.00' },
                { invoice_id: 'inv-b', invoice_no: 'INV-B', student_name: 'S1', billing_period: '2026-12', allocated_amount: '1000.00', remaining_after: '450.25' },
                { invoice_id: 'inv-b', invoice_no: 'INV-B', student_name: 'S1', billing_period: '2026-12', allocated_amount: '1000.00', remaining_after: '450.25' }, // dup guard
                { invoice_no: 'INV-B', student_name: 'S1', billing_period: '2026-12', allocated_amount: '1000.00', remaining_after: '450.25' }, // number-only representation
                { invoice_id: 'inv-b-alias', invoice_no: 'INV-B', student_name: 'S1', billing_period: '2026-12', allocated_amount: '1000.00', remaining_after: '450.25' }, // alternate ID linked by invoice number
                { invoice_id: 'inv-c', invoice_no: 'INV-C', student_name: 'S2', billing_period: '2026-12', allocated_amount: '1000.00', remaining_after: '300.50' },
            ],
            status_presentation: {},
        },
        current_status: { total_outstanding: '16665.00' },
    }, 'rcp_multi_fam.pdf');
    const multiTxt = renderedPdfs[3].instance.texts.map((t) => t.txt).join('\n');
    assert(multiTxt.includes('INR 750.75'), 'Multi-month & sibling unique remaining_after sum must be INR 750.75');
    assert(multiTxt.includes('Counter Remarks: Line1 part paid'), 'Multiline remarks line 1 missing');
    assert(multiTxt.includes('Line2 balance due Jan'), 'Multiline remarks line 2 missing');
    assert(!multiTxt.includes('7777.00') && !multiTxt.includes('8888.00') && !multiTxt.includes('16665.00'), 'Unselected sibling/live balances must not leak');

    // 4. Advance-only receipt omits Remaining Due (Selected Bills)
    await ErpDocs.exportReceiptPDF({
        document_metadata: { copy_label: 'ORIGINAL' },
        school: baseSch,
        receipt: {
            receipt_no: 'RCP-ADV-01',
            receipt_type: 'ADVANCE_ONLY',
            payment_no: 'PAY-ADV-01',
            payment_mode: 'CASH',
            issued_at: '2026-12-21T12:00:00Z',
            payer_name: 'Parent Adv',
            status: 'ACTIVE',
            is_advance_only: true,
            total_received_amount: '500.00',
            allocated_amount: '0.00',
            newly_collected_advance_amount: '500.00',
            reference_summary: { remarks: 'Advance for next month' },
            advance_student: { student_name: 'Neha', admission_no: 'ADM-77' },
            allocations: [],
            status_presentation: {},
        },
        current_status: { total_outstanding: '2200.00' },
    }, 'rcp_adv_only.pdf');
    const advTxt = renderedPdfs[4].instance.texts.map((t) => t.txt).join('\n');
    assert(!advTxt.includes('Remaining Due (Selected Bills):'), 'Advance-only receipt must omit Selected Bills remaining due');
    assert(advTxt.includes('Counter Remarks: Advance for next month'), 'Advance-only receipt must still render counter remarks');
    assert(!advTxt.includes('2200.00'), 'Advance-only receipt must not show live outstanding');

    // 5. Missing/invalid historical snapshot remaining_after -> "Not recorded" (NEVER fabricate INR 0.00!)
    await ErpDocs.exportReceiptPDF({
        document_metadata: { copy_label: 'REPRINT / DUPLICATE COPY', is_reprint_request: true },
        school: baseSch,
        receipt: {
            receipt_no: 'RCP-LEGACY-01',
            receipt_type: 'INVOICE_PAYMENT',
            payment_no: 'PAY-LEGACY-01',
            payment_mode: 'CASH',
            issued_at: '2026-06-10T08:00:00Z',
            payer_name: 'Legacy Payer',
            status: 'ACTIVE',
            total_received_amount: '1000.00',
            allocated_amount: '1000.00',
            reference_summary: {},
            student: { student_name: 'Old Student', admission_no: 'ADM-01' },
            allocations: [{
                invoice_id: 'legacy-inv-1',
                invoice_no: 'INV-OLD-01',
                billing_period: '2026-06',
                allocated_amount: '1000.00',
                // remaining_after intentionally missing
            }],
            status_presentation: {},
        },
        current_status: { total_outstanding: '5500.00' },
    }, 'rcp_legacy.pdf');
    const legTxt = renderedPdfs[5].instance.texts.map((t) => t.txt).join('\n');
    assert(legTxt.includes('Remaining Due (Selected Bills):') && legTxt.includes('Not recorded'), 'Missing snapshot must show Not recorded');
    assert(!legTxt.includes('INR 0.00'), 'Missing snapshot must never fabricate INR 0.00');
    assert(!legTxt.includes('5500.00'), 'Missing snapshot must never fall back to live outstanding');

    // 6. Invalid historical snapshot values must not be truncated or treated as zero.
    await ErpDocs.exportReceiptPDF({
        document_metadata: { is_reprint_request: true },
        school: baseSch,
        receipt: {
            receipt_no: 'RCP-INVALID-SNAPSHOT', receipt_type: 'INVOICE_PAYMENT', payment_no: 'PAY-INVALID-SNAPSHOT',
            payment_mode: 'CASH', payer_name: 'Legacy Payer', total_received_amount: '100.00', allocated_amount: '100.00',
            allocations: [{ invoice_id: 'invalid-inv', invoice_no: 'INV-INVALID', allocated_amount: '100.00', remaining_after: '12.345' }],
            status_presentation: {},
        },
    }, 'rcp_invalid_snapshot.pdf');
    const invalidTxt = renderedPdfs[6].instance.texts.map((t) => t.txt).join('\n');
    assert(invalidTxt.includes('Remaining Due (Selected Bills):') && invalidTxt.includes('Not recorded'), 'Invalid snapshot must show Not recorded');
    assert(!invalidTxt.includes('INR 0.00') && !invalidTxt.includes('INR 12.34'), 'Invalid snapshot must not be truncated or fabricated as zero');

    await ErpDocs.exportReceiptPDF({
        school: baseSch,
        receipt: { receipt_no: 'RCP-NO-ALLOC-SNAPSHOT', receipt_type: 'INVOICE_PAYMENT', allocations: [], status_presentation: {} },
    }, 'rcp_no_alloc_snapshot.pdf');
    const noAllocTxt = renderedPdfs[7].instance.texts.map((t) => t.txt).join('\n');
    assert(noAllocTxt.includes('Remaining Due (Selected Bills):') && noAllocTxt.includes('Not recorded'), 'Missing allocation history must show Not recorded for a non-advance receipt');

    // 7. Long multiline remarks paginate correctly on A4/A5 and stay clear of footer/signature.
    const longRem = Array.from({ length: 18 }, (_, idx) =>
        `Remark line ${idx + 1}: agreed installment plan, original counter note retained for receipt ${idx + 1}, balance and payment schedule confirmed with guardian.`
    ).join('\n');
    const footerText = (txt) => txt.includes('Thank you for your payment')
        || txt.includes('Powered by IndicPro')
        || txt.includes('www.indicpro.com')
        || txt.includes('Simplifying School Administration')
        || txt.startsWith('Page ');
    for (const format of ['A4', 'A5']) {
        const fmtSch = JSON.parse(JSON.stringify(baseSch));
        fmtSch.branding.default_paper_size = format;
        const longDoc = JSON.parse(JSON.stringify(prodDoc));
        longDoc.school = fmtSch;
        longDoc.receipt.reference_summary.remarks = longRem;
        await ErpDocs.exportReceiptPDF(longDoc, `rcp_${format.toLowerCase()}_long.pdf`);
        const inst = renderedPdfs[8 + (format === 'A5' ? 1 : 0)].instance;
        const txt = inst.texts.map((t) => t.txt).join('\n');
        assert(txt.includes('Remaining Due (Selected Bills):') && txt.includes('INR 1900.00'), `${format} missing remaining due`);
        assert(txt.includes('Counter Remarks:') && txt.includes('Remark line 18:'), `${format} missing/wrong long multiline remarks`);
        const footerRuleY = (format === 'A5' ? 210 : 297) - 19;
        const overlapping = inst.texts.filter((t) => !footerText(t.txt) && t.y >= footerRuleY - 1);
        assert.strictEqual(overlapping.length, 0, `${format} body/signature overlapped footer: ` + JSON.stringify(overlapping));
        assert(inst.pages.length > 1, `${format} long remarks should paginate instead of colliding with footer`);
    }

    console.log('STEP14_11_MOCK_PDF_CASES_OK');
})().catch((e) => { console.error(e); process.exit(1); });
""".replace("__DOCS__", docs_js.replace("\\", "\\\\"))

    proc = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "STEP14_11_MOCK_PDF_CASES_OK" in proc.stdout


def test_step14_11_real_jspdf_a4_and_a5_pdf_bytes():
    node = _node_or_skip()
    docs_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_documents.js")
    jspdf_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "jspdf.umd.min.js")
    autotable_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "jspdf.plugin.autotable.min.js")

    harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const savedPdfs = {};
const sandbox = {
    window: {
        document: { createElement: () => ({}), querySelector: () => null },
        location: { origin: 'http://127.0.0.1:5050' },
        navigator: {},
    },
    document: { createElement: () => ({}), querySelector: () => null },
    fetch: async () => ({ ok: false }),
    alert: (m) => { throw new Error('Unexpected alert: ' + m); },
    Blob: function(parts) { this.parts = parts; },
    URL: { createObjectURL: () => 'blob:real', revokeObjectURL: () => {} },
    navigator: {},
    console,
    Date,
    Uint8Array, ArrayBuffer, DataView, Math, Number, String, Array, Object, JSON, RegExp, Set, Map,
    btoa: (s) => Buffer.from(s, 'binary').toString('base64'),
    atob: (b) => Buffer.from(b, 'base64').toString('binary'),
};
sandbox.self = sandbox;
sandbox.global = sandbox;
sandbox.globalThis = sandbox;
sandbox.window.Blob = sandbox.Blob;
sandbox.window.URL = sandbox.URL;
sandbox.window.atob = sandbox.atob;
sandbox.window.btoa = sandbox.btoa;
sandbox.window.window = sandbox.window;

vm.runInNewContext(fs.readFileSync('__JSPDF__', 'utf8'), sandbox);
if (sandbox.jspdf && !sandbox.window.jspdf) sandbox.window.jspdf = sandbox.jspdf;
vm.runInNewContext(fs.readFileSync('__AUTOTABLE__', 'utf8'), sandbox);
vm.runInNewContext(fs.readFileSync('__DOCS__', 'utf8'), sandbox);

const ErpDocs = sandbox.window.ErpDocs;
const origExport = ErpDocs.exportReceiptPDF;

(async () => {
    for (const fmt of ['A4', 'A5']) {
        const res = await origExport({
            document_metadata: { copy_label: fmt === 'A5' ? 'REPRINT / DUPLICATE COPY' : 'ORIGINAL', is_reprint_request: fmt === 'A5' },
            school: {
                school_name: 'IndicPro Real PDF School',
                timezone: 'Asia/Kolkata',
                has_historical_branding_snapshot: true,
                branding: { show_logo: false, default_paper_size: fmt },
            },
            receipt: {
                receipt_no: `RCP-REAL-${fmt}`,
                receipt_type: 'INVOICE_PAYMENT',
                payment_no: `PAY-REAL-${fmt}`,
                payment_mode: 'CASH',
                issued_at: '2026-12-22T05:10:00Z',
                payer_name: 'Guardian One',
                status: 'ACTIVE',
                total_received_amount: '2100.00',
                allocated_amount: '2100.00',
                reference_summary: { remarks: '1900 dues hai\nNext promise 28-12-2026' },
                student: { student_name: 'Rohan Kumar', admission_no: 'ADM-41' },
                academic_session_attribution: { academic_year_code: '2026-27' },
                allocations: [{
                    invoice_id: '33333333-3333-4333-8333-333333333301',
                    invoice_no: 'INV-DEC-01',
                    billing_period: '2026-12',
                    academic_year_code: '2026-27',
                    remaining_before: '4000.00',
                    allocated_amount: '2100.00',
                    remaining_after: '1900.00',
                    fee_particulars: [{ fee_head_name: 'Tuition Fee', net_amount: '12000.00' }],
                }],
                status_presentation: {},
            },
            current_status: { total_outstanding: '9999.00' },
        }, `real_${fmt}.pdf`, { buildOnly: true });

        assert(res && res.doc && res.pdfBase64, `Failed to build real ${fmt} PDF`);
        const raw = Buffer.from(res.pdfBase64, 'base64').toString('latin1');
        assert(raw.startsWith('%PDF-1.'), `${fmt} invalid PDF header`);
        assert(raw.includes('Remaining Due \\(Selected Bills\\):') || raw.includes('Remaining Due (Selected Bills):'), `${fmt} missing remaining due label`);
        assert(raw.includes('INR 1900.00'), `${fmt} missing INR 1900.00`);
        assert(raw.includes('Counter Remarks: 1900 dues hai'), `${fmt} missing counter remarks`);
        assert(raw.includes('Next promise 28-12-2026'), `${fmt} missing multiline remarks line 2`);
        assert(!raw.includes('9999.00'), `${fmt} leaked live total outstanding`);
    }
    console.log('STEP14_11_REAL_JSPDF_OK');
})().catch((e) => { console.error(e); process.exit(1); });
""".replace("__DOCS__", docs_js.replace("\\", "\\\\")).replace("__JSPDF__", jspdf_js.replace("\\", "\\\\")).replace("__AUTOTABLE__", autotable_js.replace("\\", "\\\\"))

    proc = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "STEP14_11_REAL_JSPDF_OK" in proc.stdout
