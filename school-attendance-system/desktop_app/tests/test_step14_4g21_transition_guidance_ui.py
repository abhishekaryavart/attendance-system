"""Step 14.4G.21 Desktop Regression Tests: Session Transition Guidance, Action Buttons & Amber Warnings."""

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


def test_step14_4g21_proxy_rbac_and_template_contracts(monkeypatch):
    from flask import Flask
    import desktop_app.erp_routes as erp_routes

    acad_html = open(os.path.join(ROOT_DIR, "desktop_app", "templates", "erp_academics.html"), "r", encoding="utf-8").read()
    stu_html = open(os.path.join(ROOT_DIR, "desktop_app", "templates", "erp_students.html"), "r", encoding="utf-8").read()
    fee_html = open(os.path.join(ROOT_DIR, "desktop_app", "templates", "_erp_fee_management.html"), "r", encoding="utf-8").read()

    assert "pending_promotion_count" in acad_html
    assert "Closing the session does NOT automatically promote students or create next-session enrollments" in acad_html
    assert "Go to Student Promotion" in acad_html
    assert "confirmCloseSession" in acad_html
    assert "reqFromAy" in stu_html and "reqToAy" in stu_html and "reqTab" in stu_html
    assert 'id="gen_context_banner"' in fee_html

    app = Flask(__name__)
    app.secret_key = "test-secret"
    app.register_blueprint(erp_routes.desktop_erp_bp)
    fake_erp = type("FakeErp", (), {"request": lambda *a, **kw: {"ok": True, "status_code": 200, "data": {"status": "READY"}}})()
    monkeypatch.setattr(erp_routes, "erp_client", fake_erp)

    client = app.test_client()
    assert client.get("/api/desktop/erp/billing/prerequisites?academic_year_id=11111111-1111-4111-8111-111111111111").status_code == 401

    with client.session_transaction() as sess:
        sess["erp_jwt"] = "tok"
        sess["school_id"] = "11111111-1111-4111-8111-111111111111"
        sess["role"] = "TEACHER"
    assert client.get("/api/desktop/erp/billing/prerequisites?academic_year_id=11111111-1111-4111-8111-111111111111").status_code == 403

    for allowed_role in ("TEACHER_ADMIN", "CASHIER"):
        with client.session_transaction() as sess:
            sess["role"] = allowed_role
        assert client.get("/api/desktop/erp/billing/prerequisites?academic_year_id=11111111-1111-4111-8111-111111111111").status_code == 200


def test_step14_4g21_js_billing_guidance_shortcuts_and_normal_generation():
    import json
    node = _node_or_skip()
    docs_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_documents.js")
    fee_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_fee_management.js")

    harness = (
        f"const docs_js = {json.dumps(docs_js)};\n"
        f"const fee_js = {json.dumps(fee_js)};\n"
        + r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

function makeEl(id) {
    return {
        id, value: '', checked: false, disabled: false, open: false, innerHTML: '', textContent: '',
        focused: false, scrolled: false,
        style: { display: '' }, dataset: {}, options: [], selectedIndex: 0,
        classList: { _s: new Set(), add(c){this._s.add(c);}, remove(c){this._s.delete(c);}, contains(c){return this._s.has(c);} },
        addEventListener() {}, focus() { this.focused = true; }, scrollIntoView() { this.scrolled = true; },
    };
}

const AY_27 = '33333333-3333-4333-8333-333333333302';
const CLS_1 = '44444444-4444-4444-8444-444444444401';
const CLS_2 = '44444444-4444-4444-8444-444444444402';
const BP_27 = '55555555-5555-4555-8555-555555555501';

const els = {};
[
    'fee-alert', 'gen_mode', 'gen_stu_wrap', 'gen_cls_wrap', 'gen_sec_wrap', 'gen_stu_id', 'gen_stu_search',
    'gen_cls', 'gen_sec', 'gen_ay', 'gen_period', 'gen_multi_periods', 'gen_progress_box',
    'gen_issue', 'gen_due', 'gen_date_hint', 'gen_confirm_btn', 'gen_context_banner', 'gen-preview-box',
    'sec-setup', 'wiz_ay', 'wiz_cls', 'wiz_name', 'wiz_ef_from', 'wiz_ef_to', 'wiz-preview-box',
    'wiz_presets_body', 'wiz_existing_banner', 'bp_details', 'bp_ay', 'bp_type', 'bp_month', 'bp_year',
    'bp_code', 'bp_name', 'bp_start', 'bp_end', 'bp_due', 'bp_bounds_hint', 'pol_details',
].forEach((id) => { els[id] = makeEl(id); });

els.gen_ay.value = AY_27;
els.gen_ay.options = [{ value: AY_27 }];
els.gen_cls.value = CLS_2;
els.gen_cls.options = [{ value: CLS_1 }, { value: CLS_2 }];
els.gen_mode.value = 'bulk';
els.gen_issue.value = '2027-04-01';
els.gen_due.value = '2027-04-10';
els.gen_period.value = '2027-04';
els.gen_period.selectedIndex = 0;
els.gen_period.options = [{ value: '2027-04', dataset: { bpId: BP_27, dueDate: '2027-04-10' } }];
els.wiz_ay.options = [{ value: AY_27 }];
els.wiz_cls.options = [{ value: CLS_1 }, { value: CLS_2 }];
els.bp_ay.options = [{ value: AY_27 }];

let toasts = [];
let scenario = 'PENDING_PROMOTION';
let navigatedTo = '';
const cfg = {
    school_id: '11111111-1111-4111-8111-111111111111',
    graceReadOnly: false,
    billCaps: { structures_write: true, invoices_generate: true, invoices_bulk: true, periods_write: true },
    payCaps: {},
};

const documentObj = {
    getElementById: (id) => els[id] || null,
    querySelector: (sel) => {
        if (sel === '#gen_ay option:checked') return els.gen_ay.options[0];
        return null;
    },
    querySelectorAll: () => [],
    addEventListener: () => {},
};
const windowObj = {
    document: documentObj,
    location: { href: '/erp/fees' },
    FEE_CONFIG: cfg,
    showToast: (msg, lvl) => { toasts.push({ msg, lvl }); },
    addEventListener: () => {},
    crypto: { randomUUID: () => '11111111-2222-3333-4444-555555555555' },
};
Object.defineProperty(windowObj.location, 'href', {
    get: () => navigatedTo || '/erp/fees',
    set: (v) => { navigatedTo = v; },
});
windowObj.window = windowObj;

windowObj.fetch = async (url, opts) => {
    if (String(url).startsWith('/api/desktop/erp/billing/prerequisites')) {
        if (scenario === 'PENDING_PROMOTION') {
            return { ok: true, status: 200, json: async () => ({ success: true, data: {
                academic_year: { id: AY_27, year_code: '2027-28', status: 'UPCOMING' },
                class: { id: CLS_2, name: 'Class 2' },
                eligible_student_count: 0,
                status: 'NO_STUDENTS_PENDING_PROMOTION',
                message: 'Please complete student promotion to the new academic session before generating fee bills.',
                action: 'GO_TO_PROMOTION',
            } }) };
        }
        return { ok: true, status: 200, json: async () => ({ success: true, data: {
            academic_year: { id: AY_27, year_code: '2027-28', status: 'UPCOMING' },
            class: { id: CLS_2, name: 'Class 2' },
            eligible_student_count: 6,
            status: 'READY',
            message: '6 active enrolled student(s) ready for bill preview.',
            action: null,
        } }) };
    }
    if (url === '/api/desktop/erp/billing/invoices/bulk-preview') {
        if (scenario === 'PENDING_PROMOTION') {
            return { ok: false, status: 400, json: async () => ({ success: false, error: {
                code: 'NO_STUDENTS_PENDING_PROMOTION',
                message: 'Please complete student promotion to the new academic session before generating fee bills.',
            } }) };
        }
        if (scenario === 'PROMOTED_OTHER') {
            return { ok: false, status: 400, json: async () => ({ success: false, error: {
                code: 'NO_STUDENTS_PROMOTED_OTHER_CLASS',
                message: 'No students are enrolled in the selected class. Please select the appropriate class.',
            } }) };
        }
        if (scenario === 'NO_ENROLLMENT') {
            return { ok: false, status: 400, json: async () => ({ success: false, error: {
                code: 'NO_STUDENTS_ENROLLED',
                message: 'Please enroll students in the selected academic session and class.',
            } }) };
        }
        if (scenario === 'NO_STRUCTURE') {
            return { ok: true, status: 200, json: async () => ({ success: true, data: {
                candidate_count: 0,
                skipped_count: 2,
                candidates: [],
                skipped: [{ student_code: 'STU-1', reason: 'NO_ACTIVE_FEE_STRUCTURE', message: 'Missing' }],
                request_params: { academic_year_id: AY_27, class_id: CLS_2 },
            } }) };
        }
        return { ok: true, status: 200, json: async () => ({ success: true, data: {
            preview_id: 'p1', preview_hash: 'h1', candidate_count: 2, skipped_count: 0,
            candidates: [{
                student_id: 's1', student_name: 'Aarav', student_code: 'STU-001',
                academic_year_id: AY_27, academic_year_code: '2027-28',
                class_code: 'CLS2', billing_period: '2027-04',
                issue_date: '2027-04-01', due_date: '2027-04-10',
                subtotal_amount: '1200.00', discount_amount: '0.00', total_amount: '1200.00',
                items: [{ fee_head_name: 'Tuition', unit_amount: '1200.00', discount_amount: '0.00', net_amount: '1200.00' }],
            }],
            skipped: [],
        } }) };
    }
    return { ok: true, status: 200, json: async () => ({ success: true, data: {} }) };
};

const ctx = vm.createContext(windowObj);
ctx.window = ctx; ctx.document = documentObj; ctx.fetch = windowObj.fetch; ctx.Intl = Intl; ctx.crypto = windowObj.crypto; ctx.URLSearchParams = URLSearchParams;
vm.runInContext(fs.readFileSync(docs_js, 'utf8'), ctx);
vm.runInContext(fs.readFileSync(fee_js, 'utf8'), ctx);

const FeeUI = ctx.FeeUI;
FeeUI.state.master = {
    academic_sessions: [{ id: AY_27, year_code: '2027-28', name: '2027-28', status: 'UPCOMING', start_date: '2027-04-01', end_date: '2028-03-31' }],
    classes: [{ id: CLS_1, class_code: 'CLS1', name: 'Class 1' }, { id: CLS_2, class_code: 'CLS2', name: 'Class 2' }],
    sections: [], fee_structures: [], fee_heads: [],
};
FeeUI.state.billPeriods = [{ id: BP_27, academic_year_id: AY_27, period_code: '2027-04', name: 'April 2027', due_date: '2027-04-10', is_active: true }];

(async () => {
    // A. Context banner shows Session, Class & Eligible Enrolled Students + Amber promotion warning
    await FeeUI.refreshGenBillingContext();
    assert(els.gen_context_banner.innerHTML.includes('2027-28'));
    assert(els.gen_context_banner.innerHTML.includes('Class 2'));
    assert(els.gen_context_banner.innerHTML.includes('Eligible Enrolled Students: <strong>0</strong>'));
    assert(els.gen_context_banner.innerHTML.includes('Go to Student Promotion'));

    // B. Preview with PENDING_PROMOTION triggers ONE amber warning toast (not red error)
    toasts = [];
    await FeeUI.previewInvoiceGen();
    assert.strictEqual(toasts.length, 1);
    assert.strictEqual(toasts[0].lvl, 'warning');
    assert(toasts[0].msg.includes('Please complete student promotion'));
    assert(els['gen-preview-box'].innerHTML.includes('#fffbeb'));
    assert(els['gen-preview-box'].innerHTML.includes('GO_TO_PROMOTION'));

    // C. Preview with PROMOTED_OTHER_CLASS guides Change Class
    scenario = 'PROMOTED_OTHER';
    els.gen_cls.value = CLS_1;
    toasts = [];
    await FeeUI.previewInvoiceGen();
    assert.strictEqual(toasts[0].lvl, 'warning');
    assert(toasts[0].msg.includes('Please select the appropriate class'));
    assert(els['gen-preview-box'].innerHTML.includes('Change Class'));
    FeeUI.handleGuidanceAction('CHANGE_CLASS', AY_27, CLS_1);
    assert.strictEqual(els.gen_cls.focused, true);

    // D. Preview with NO_ENROLLMENT guides Student Enrollment + deep-link preserves session & class
    scenario = 'NO_ENROLLMENT';
    toasts = [];
    await FeeUI.previewInvoiceGen();
    assert.strictEqual(toasts[0].lvl, 'warning');
    assert(toasts[0].msg.includes('Please enroll students in the selected academic session and class.'));
    assert(els['gen-preview-box'].innerHTML.includes('Go to Student Enrollment'));
    FeeUI.handleGuidanceAction('GO_TO_ENROLLMENT', AY_27, CLS_2);
    assert(navigatedTo.includes('/erp/students?tab=admission'));
    assert(navigatedTo.includes(AY_27));
    assert(navigatedTo.includes(CLS_2));

    // E. Promotion shortcut preserves target session & class
    FeeUI.handleGuidanceAction('GO_TO_PROMOTION', AY_27, CLS_2);
    assert(navigatedTo.includes('/erp/students?tab=promotion'));
    assert(navigatedTo.includes('to_ay=' + AY_27));
    assert(navigatedTo.includes('from_cls=' + CLS_2));

    // F. Missing Fee Structure guides Configure Fee Structure & sets wiz_ay/wiz_cls
    scenario = 'NO_STRUCTURE';
    toasts = [];
    await FeeUI.previewInvoiceGen();
    assert.strictEqual(toasts[0].lvl, 'warning');
    assert(toasts[0].msg.includes('Please configure the fee structure'));
    assert(els['gen-preview-box'].innerHTML.includes('Configure Fee Structure'));
    FeeUI.handleGuidanceAction('CONFIGURE_FEE_STRUCTURE', AY_27, CLS_2);
    assert.strictEqual(els.wiz_ay.value, AY_27);
    assert.strictEqual(els.wiz_cls.value, CLS_2);

    // G. Missing Billing Period shows amber warning & opens #bp_details with session selected
    FeeUI.state.billPeriods = [];
    els.gen_period.value = '';
    toasts = [];
    await FeeUI.previewInvoiceGen();
    assert.strictEqual(toasts[0].lvl, 'warning');
    assert(toasts[0].msg.includes('Please configure the billing period'));
    assert(els['gen-preview-box'].innerHTML.includes('Configure Billing Period'));
    FeeUI.handleGuidanceAction('CONFIGURE_BILLING_PERIOD', AY_27, CLS_2);
    assert.strictEqual(els.bp_details.open, true);
    assert.strictEqual(els.bp_ay.value, AY_27);

    // H. Normal ready state displays Session, Class & Eligible Enrolled Students count
    FeeUI.state.billPeriods = [{ id: BP_27, academic_year_id: AY_27, period_code: '2027-04', name: 'April 2027', due_date: '2027-04-10', is_active: true }];
    els.gen_period.value = '2027-04';
    els.gen_cls.value = CLS_2;
    scenario = 'READY';
    toasts = [];
    await FeeUI.previewInvoiceGen();
    assert.strictEqual(els.gen_confirm_btn.style.display, 'inline-block');
    assert(els['gen-preview-box'].innerHTML.includes('Ready to Bill:'));
    assert(els['gen-preview-box'].innerHTML.includes('Eligible Enrolled Students: <strong>2</strong>'));
    console.log('ALL_JS_TRANSITION_GUIDANCE_CHECKS_OK');
})();
"""
    )
    proc = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"STDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    assert "ALL_JS_TRANSITION_GUIDANCE_CHECKS_OK" in proc.stdout
