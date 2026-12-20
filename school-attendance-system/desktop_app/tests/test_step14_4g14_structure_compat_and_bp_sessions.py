"""Step 14.4G.14 desktop UI & JS tests: Fee Structure item fallback compatibility + Billing Session dropdown & preview."""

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


def test_step14_4g14_structure_compat_and_bp_sessions_end_to_end():
    node = _node_or_skip()
    app = Flask(
        __name__,
        template_folder=os.path.join(ROOT_DIR, "desktop_app", "templates"),
        static_folder=os.path.join(ROOT_DIR, "desktop_app", "static"),
    )
    with app.app_context():
        html = render_template(
            "_erp_fee_management.html",
            bill_caps={
                "structures_write": True,
                "heads_write": True,
                "periods_write": True,
                "policies_write": True,
                "invoices_bulk": True,
                "invoices_generate": True,
                "invoices_void": True,
                "concessions_approve": True,
                "reports_finance": True,
            },
            pay_caps={
                "collect": True,
                "advance_utilize": True,
                "refunds_request": True,
                "refunds_approve": True,
                "refunds_complete": True,
                "reversals": True,
                "cheques_manage": True,
                "closing_submit": True,
                "closing_approve": True,
                "files_read": True,
            },
            erp_grace_read_only=False,
            initial_section="setup",
            payment_modes=[{"code": "CASH", "label": "Cash"}],
        )

    assert 'id="wiz_form_wrap"' in html
    assert 'id="bp_gen_preview_box"' in html
    assert 'Preview Missing Session Months' in html

    fee_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_fee_management.js")
    harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

function makeEl(id, extra) {
    const obj = {
        id,
        value: '',
        innerHTML: '',
        textContent: '',
        checked: false,
        disabled: false,
        readOnly: false,
        style: { display: '', background: '', borderColor: '' },
        dataset: {},
        options: [],
        selectedIndex: 0,
        classList: {
            _s: new Set(),
            add(...xs) { xs.forEach((x) => this._s.add(x)); },
            remove(...xs) { xs.forEach((x) => this._s.delete(x)); },
            contains(x) { return this._s.has(x); },
        },
        addEventListener() {},
        removeAttribute() {},
    };
    return Object.assign(obj, extra || {});
}

function attachSelectParser(sel) {
    Object.defineProperty(sel, 'innerHTML', {
        get() { return this._html || ''; },
        set(val) {
            this._html = String(val || '');
            const opts = [];
            let firstSelected = '';
            const re = /<option\b([^>]*)>([\s\S]*?)<\/option>/gi;
            let m;
            while ((m = re.exec(this._html))) {
                const attrs = m[1] || '';
                const text = (m[2] || '').replace(/<[^>]+>/g, '');
                const vm2 = attrs.match(/value="([^"]*)"/i);
                const valStr = vm2 ? vm2[1] : text;
                const isSel = /\bselected\b/i.test(attrs);
                if (isSel) firstSelected = valStr;
                opts.push({ value: valStr, text, selected: isSel, dataset: {} });
            }
            this.options = opts;
            if (firstSelected) {
                this.value = firstSelected;
                this.selectedIndex = opts.findIndex((o) => o.value === firstSelected);
            } else if (opts.length) {
                this.value = opts[0].value;
                this.selectedIndex = 0;
            } else {
                this.value = '';
                this.selectedIndex = -1;
            }
        },
    });
}

const selectIds = [
    'wiz_ay', 'wiz_cls', 'bp_ay', 'bp_type', 'bp_month', 'bp_year',
    'gen_mode', 'gen_ay', 'gen_cls', 'gen_sec', 'gen_period',
    'cf_filter_ay', 'inv_ay', 'due_ay', 'hist_ay', 'as_ay', 'co_ay',
    'as_head', 'lfr_head', 'fs_copy_ay', 'fs_copy_cls',
];
const plainIds = [
    'fee-alert', 'fee-offline-banner', 'fee-offline-detail', 'fee-cache-badge',
    'wiz_name', 'wiz_ef_from', 'wiz_ef_to', 'wiz_presets_body', 'wiz-preview-box',
    'wiz_existing_banner', 'wiz_form_wrap', 'wiz_cancel_edit_btn', 'wiz_save_draft_btn', 'wiz_save_finalize_btn',
    'fh-list', 'fs-list', 'bp-list', 'bp_month_wrap', 'bp_year_wrap',
    'bp_code', 'bp_name', 'bp_start', 'bp_end', 'bp_due', 'bp_bounds_hint',
    'bp_bulk_due_day', 'bp_gen_all_btn', 'bp_confirm_gen_btn', 'bp_gen_preview_box',
    'gen_stu_wrap', 'gen_cls_wrap', 'gen_sec_wrap', 'gen_stu_id', 'gen_stu_search', 'gen_stu_selected_badge',
    'gen_multi_periods', 'gen_issue', 'gen_due', 'gen_date_hint', 'gen-preview-box', 'gen_confirm_btn', 'gen_opt_heads',
    'pol_mid_session', 'pol_rounding', 'pol_grace', 'pol_status_badge',
    'fs-modal', 'fs_modal_title', 'fs_modal_alert', 'fs_modal_body',
    'fs_copy_name', 'fs_copy_preview', 'fs_rev_name', 'fs_rev_from', 'fs_rev_to', 'fs_rev_btn',
    'inv-tbody', 'cf_filter_cls', 'due_cls', 'cf_filter_sec',
];
const els = {};
selectIds.forEach((id) => { els[id] = makeEl(id); attachSelectParser(els[id]); });
plainIds.forEach((id) => { els[id] = makeEl(id); });
els.bp_type.value = 'MONTHLY';
els.bp_bulk_due_day.value = '10';
els.gen_mode.value = 'single';

const apiCalls = [];
const sessionsServer = [
    { id: 'ay-old', year_code: '2025-26', name: '2025-26', status: 'CLOSED', start_date: '2025-04-01', end_date: '2026-03-31' },
    { id: 'ay-act', year_code: '2026-27', name: '2026-27', status: 'ACTIVE', is_current: true, start_date: '2026-04-01', end_date: '2027-03-31' },
    { id: 'ay-upc', year_code: '2027-28', name: '2027-28', status: 'UPCOMING', start_date: '2027-04-01', end_date: '2028-03-31' },
];
const billPeriodsServer = [
    { id: 'bp-dec', academic_year_id: 'ay-act', academic_year_code: '2026-27', period_code: '2026-12', name: 'December 2026', period_type: 'MONTHLY', start_date: '2026-12-01', end_date: '2026-12-31', due_date: '2026-12-10', is_active: true },
];

// Simulate old backend: list endpoint ignores include_items=true and omits .items completely!
const structureListOldBackend = [
    { id: 'fs-draft-1', structure_code: 'FS_C1_D1', name: 'Class 1 Old Draft', academic_year_id: 'ay-act', academic_year_code: '2026-27', class_id: 'cls-1', class_name: 'Class 1', version_no: 2, status: 'DRAFT' },
    { id: 'fs-draft-2', structure_code: 'FS_C1_D2', name: 'Class 1 Second Draft', academic_year_id: 'ay-act', academic_year_code: '2026-27', class_id: 'cls-1', class_name: 'Class 1', version_no: 3, status: 'DRAFT' },
    { id: 'fs-fin-1', structure_code: 'FS_C1_F1', name: 'Class 1 Annual Plan', academic_year_id: 'ay-act', academic_year_code: '2026-27', class_id: 'cls-1', class_name: 'Class 1', version_no: 1, status: 'FINALIZED' },
    { id: 'fs-err-1', structure_code: 'FS_C2_ERR', name: 'Class 2 Broken Detail', academic_year_id: 'ay-act', academic_year_code: '2026-27', class_id: 'cls-2', class_name: 'Class 2', version_no: 1, status: 'FINALIZED' },
];
const structureDetailsById = {
    'fs-fin-1': {
        id: 'fs-fin-1', structure_code: 'FS_C1_F1', name: 'Class 1 Annual Plan',
        academic_year_id: 'ay-act', academic_year_code: '2026-27', class_id: 'cls-1', class_name: 'Class 1',
        version_no: 1, status: 'FINALIZED',
        items: [
            { fee_head_id: 'fh-adm', head_code: 'ADMISSION', head_name: 'Admission Fee', head_frequency: 'ONE_TIME', head_category: 'ADMISSION', amount: '1500.00', due_day: null, is_optional: false },
            { fee_head_id: 'fh-tui', head_code: 'TUITION', head_name: 'Monthly Tuition Fee', head_frequency: 'MONTHLY', head_category: 'TUITION', amount: '1200.00', due_day: 10, is_optional: true },
        ],
    },
    'fs-draft-1': {
        id: 'fs-draft-1', structure_code: 'FS_C1_D1', name: 'Class 1 Old Draft',
        academic_year_id: 'ay-act', academic_year_code: '2026-27', class_id: 'cls-1', class_name: 'Class 1',
        version_no: 2, status: 'DRAFT',
        items: [
            { fee_head_id: 'fh-tui', head_code: 'TUITION', head_name: 'Monthly Tuition Fee', head_frequency: 'MONTHLY', head_category: 'TUITION', amount: '1350.00', due_day: 15, is_optional: false },
        ],
    },
    'fs-draft-2': {
        id: 'fs-draft-2', structure_code: 'FS_C1_D2', name: 'Class 1 Second Draft',
        academic_year_id: 'ay-act', academic_year_code: '2026-27', class_id: 'cls-1', class_name: 'Class 1',
        version_no: 3, status: 'DRAFT',
        items: [
            { fee_head_id: 'fh-tui', head_code: 'TUITION', head_name: 'Monthly Tuition Fee', head_frequency: 'MONTHLY', head_category: 'TUITION', amount: '1400.00', due_day: 12, is_optional: false },
        ],
    },
};

// Simulate ErpCentralCache with empty academic_sessions on initial cache read!
const centralMasterEmptySessions = {
    status: { stage1_ready: true, stage2_ready: true },
    academic_sessions: [],
    classes: [
        { id: 'cls-1', code: 'CLASS1', name: 'Class 1' },
        { id: 'cls-2', code: 'CLASS2', name: 'Class 2' },
    ],
    sections: [],
    fee_heads: [
        { id: 'fh-adm', head_code: 'ADMISSION', name: 'Admission Fee', category: 'ADMISSION', frequency: 'ONE_TIME', is_optional: false },
        { id: 'fh-tui', head_code: 'TUITION', name: 'Monthly Tuition Fee', category: 'TUITION', frequency: 'MONTHLY', is_optional: false },
    ],
    fee_structures: [],
    billing_periods: [],
};

const sandbox = {
    console, Date, Math, Set, Promise, JSON, URLSearchParams, Number, String, Array, Object,
    setTimeout, clearTimeout,
    crypto: { randomUUID: () => 'id-' + Math.random().toString(16).slice(2) },
    localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
    window: {
        FEE_MGMT_CFG: {
            billCaps: { structures_write: true, heads_write: true, periods_write: true, policies_write: true, invoices_generate: true, invoices_bulk: true },
            payCaps: {}, graceReadOnly: false, initialSection: 'setup', paymentModes: [],
        },
        ErpCentralCache: {
            async getMaster() { return centralMasterEmptySessions; },
            async refresh() { return { master: centralMasterEmptySessions }; },
            async getStatus() { return centralMasterEmptySessions.status; },
        },
        crypto: { randomUUID: () => 'id-' + Math.random().toString(16).slice(2) },
        showToast: () => {},
    },
    document: {
        readyState: 'complete',
        addEventListener() {},
        getElementById: (id) => els[id] || null,
        querySelectorAll: (sel) => {
            if (sel === '.fee-section' || sel === '.fee-nav-btn' || sel === '.gen-multi-bp-chk:checked' || sel === '.gen-opt-chk:checked') return [];
            if (sel === '.wiz-chk') return [];
            return [];
        },
        querySelector: () => null,
    },
    fetch: async (url, opts) => {
        const method = (opts && opts.method) || 'GET';
        const body = opts && opts.body ? JSON.parse(opts.body) : null;
        apiCalls.push({ url: String(url), method, body });

        if (String(url).startsWith('/api/desktop/erp/academics/sessions')) {
            return { ok: true, status: 200, json: async () => ({ success: true, data: { sessions: sessionsServer } }) };
        }
        if (String(url).startsWith('/api/desktop/erp/billing/fee-heads')) {
            return { ok: true, status: 200, json: async () => ({ success: true, data: { fee_heads: centralMasterEmptySessions.fee_heads } }) };
        }
        if (String(url).startsWith('/api/desktop/erp/billing/fee-structures?')) {
            return { ok: true, status: 200, json: async () => ({ success: true, data: { fee_structures: structureListOldBackend } }) };
        }
        const detailMatch = String(url).match(/\/api\/desktop\/erp\/billing\/fee-structures\/([^/?]+)$/);
        if (detailMatch && method === 'GET') {
            const sid = detailMatch[1];
            if (sid === 'fs-err-1') {
                return { ok: false, status: 500, json: async () => ({ success: false, error: { message: 'Item lookup temporarily failed' } }) };
            }
            const det = structureDetailsById[sid];
            return { ok: true, status: 200, json: async () => ({ success: true, data: { fee_structure: det } }) };
        }
        if (String(url).startsWith('/api/desktop/erp/billing/billing-periods') && method === 'GET') {
            return { ok: true, status: 200, json: async () => ({ success: true, data: { billing_periods: billPeriodsServer } }) };
        }
        if (String(url) === '/api/desktop/erp/billing/billing-periods' && method === 'POST') {
            const created = Object.assign({ id: 'bp-' + billPeriodsServer.length, academic_year_code: '2026-27' }, body);
            billPeriodsServer.push(created);
            return { ok: true, status: 201, json: async () => ({ success: true, data: { billing_period: created } }) };
        }
        if (String(url) === '/api/desktop/erp/billing/invoices/bulk-preview' && method === 'POST') {
            return { ok: true, status: 200, json: async () => ({ success: true, data: { candidates: [{ student_id: 's1', full_name: 'Demo', total_amount: '1200.00' }], skipped: [] } }) };
        }
        if (String(url) === '/api/desktop/erp/billing/policy') {
            return { ok: true, status: 200, json: async () => ({ success: true, data: { policy: { mid_session_policy: 'FULL_PERIOD' } } }) };
        }
        return { ok: true, status: 200, json: async () => ({ success: true, data: { invoices: [], rules: [] } }) };
    },
};
sandbox.window.window = sandbox.window;
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), sandbox);

(async () => {
    const FeeUI = sandbox.window.FeeUI;
    await FeeUI.initFeeManagement();

    // Wait microtasks for async _hydrateStructureDetails inside loadSetupData
    assert.ok(apiCalls.some((c) => c.url.includes('/academics/sessions')), 'Should fallback to /academics/sessions when central cache has empty sessions');

    // 1. Billing period session dropdown populated & defaults to ACTIVE 2026-27 (not CLOSED)
    assert.strictEqual(els.bp_ay.value, 'ay-act');
    assert.ok(els.bp_ay.options.some((o) => o.value === 'ay-act' && o.text.includes('2026-27')));
    assert.ok(els.bp_ay.options.some((o) => o.value === 'ay-upc' && o.text.includes('2027-28')));
    assert.ok(!els.bp_ay.options.some((o) => o.value === 'ay-old'), 'Closed sessions should not clutter eligible bp_ay dropdown');
    assert.ok(els.bp_bounds_hint.textContent.includes('2026-04-01 to 2027-03-31'));
    assert.ok(els.bp_year.options.some((o) => o.value === '2026'));
    assert.ok(els.bp_year.options.some((o) => o.value === '2027'));

    // All other session dropdowns populated cleanly too
    ['wiz_ay', 'gen_ay', 'as_ay', 'co_ay'].forEach((id) => {
        assert.strictEqual(els[id].value, 'ay-act', `${id} should default to ACTIVE session`);
    });

    // 2. Old-backend compatibility: finalized structure is prioritized over pending drafts
    els.wiz_ay.value = 'ay-act';
    els.wiz_cls.value = 'cls-1';
    FeeUI.onWizardContextChange();
    assert.ok(els.wiz_existing_banner.innerHTML.includes('FINALIZED Fee Structure Found'));
    assert.ok(els.wiz_existing_banner.innerHTML.includes('Admission Fee'));
    assert.ok(els.wiz_existing_banner.innerHTML.includes('INR 1500.00'));
    assert.ok(els.wiz_existing_banner.innerHTML.includes('Monthly Tuition Fee'));
    assert.ok(els.wiz_existing_banner.innerHTML.includes('INR 1200.00'));
    assert.ok(els.wiz_existing_banner.innerHTML.includes('Due Day 10'));
    assert.ok(els.wiz_existing_banner.innerHTML.includes('Pending Draft Revisions (2)'));
    assert.strictEqual(els.wiz_form_wrap.style.display, 'none', 'First-time setup form stays hidden when FINALIZED structure exists');

    // Check fs-list groups Finalized before Pending Drafts
    const finPos = els['fs-list'].innerHTML.indexOf('Applicable Finalized / Active Structures');
    const drfPos = els['fs-list'].innerHTML.indexOf('Pending Drafts');
    assert.ok(finPos >= 0 && drfPos > finPos);

    // Clicking Edit Draft hydrates form & never populates 0.00
    await FeeUI.loadDraftIntoWizard('fs-draft-1');
    assert.strictEqual(FeeUI.state.wizEditingDraftId, 'fs-draft-1');
    assert.strictEqual(els.wiz_form_wrap.style.display, 'block');
    assert.ok(els.wiz_presets_body.innerHTML.includes('value="1350.00"'));
    assert.ok(!els.wiz_presets_body.innerHTML.includes('value="0.00"'));

    // Duplicate draft prevention: even when not editing draft, saveGuidedSetup blocks duplicate draft creation
    FeeUI.cancelDraftEdit();
    sandbox.document.querySelectorAll = (sel) => {
        if (sel === '.wiz-chk') return [{ checked: true, dataset: { idx: '1' } }];
        return [];
    };
    sandbox.document.querySelector = (sel) => {
        if (sel === '.wiz-amt[data-idx="1"]') return { value: '1250', style: {} };
        return { value: '', checked: false, style: {} };
    };
    await FeeUI.saveGuidedSetup(false);
    assert.ok(els['fee-alert'].textContent.includes('A pending draft'), 'Should block duplicate draft creation');
    assert.strictEqual(apiCalls.filter((c) => c.url === '/api/desktop/erp/billing/fee-structures' && c.method === 'POST').length, 0);

    // View modal loads real items, frequency, due_day, optional on old backend
    await FeeUI.openStructureModal('fs-fin-1', 'view');
    assert.ok(els.fs_modal_body.innerHTML.includes('Admission Fee'));
    assert.ok(els.fs_modal_body.innerHTML.includes('Due Day'));
    assert.ok(els.fs_modal_body.innerHTML.includes('Optional'));
    assert.ok(els.fs_modal_body.innerHTML.includes('1500.00'));

    // 3. Item fetch failure for fs-err-1 shows explicit error, disables Revision/Copy/Finalize, never shows 0.00
    assert.ok(els['fs-list'].innerHTML.includes('Error loading fee items'));
    assert.ok(els['fs-list'].innerHTML.includes('disabled onclick="FeeUI.openStructureModal(\'fs-err-1\',\'revision\')"'));
    await FeeUI.openStructureModal('fs-err-1', 'revision');
    assert.ok(els.fs_modal_alert.textContent.includes('disabled until items load'));
    assert.ok(!els.fs_modal_body.innerHTML.includes('Create Draft Revision'));
    assert.ok(els.fs_modal_body.innerHTML.includes('Retry'));

    // 4. Billing periods preview skips existing 2026-12 and creates 11 remaining on explicit confirm (0 invoices created)
    FeeUI.generateAllSessionMonths();
    assert.ok(els.bp_gen_preview_box.innerHTML.includes('Existing periods skipped: <strong>1</strong> (2026-12)'));
    assert.ok(els.bp_gen_preview_box.innerHTML.includes('New periods to create: <strong>11</strong>'));
    assert.ok(els.bp_gen_preview_box.innerHTML.includes('No student invoices are generated automatically'));
    const bpPostsBeforeConfirm = apiCalls.filter((c) => c.url.endsWith('/billing-periods') && c.method === 'POST').length;
    assert.strictEqual(bpPostsBeforeConfirm, 0);

    await FeeUI.confirmGenerateAllSessionMonths();
    const bpPostsAfterConfirm = apiCalls.filter((c) => c.url.endsWith('/billing-periods') && c.method === 'POST');
    assert.strictEqual(bpPostsAfterConfirm.length, 11);
    assert.ok(!bpPostsAfterConfirm.some((c) => c.body.period_code === '2026-12'), 'Existing 2026-12 must not be duplicated');
    assert.ok(!apiCalls.some((c) => c.url.includes('/invoices/generate') || c.url.includes('/invoices/bulk-generate')));

    // 5. Validation scoping: individual-bill error only triggers for single mode
    els.gen_mode.value = 'single';
    els.gen_stu_id.value = '';
    els.gen_stu_search.value = '';
    els.gen_issue.value = '2026-12-01';
    els.gen_due.value = '2026-12-10';
    await FeeUI.previewInvoiceGen();
    assert.strictEqual(els['fee-alert'].textContent, 'Pick a student first for individual bill generation.');

    els.gen_mode.value = 'bulk';
    FeeUI.toggleGenScope();
    assert.strictEqual(els['fee-alert'].textContent, '', 'Switching to bulk clears stale individual-bill error');
    await FeeUI.previewInvoiceGen();
    assert.ok(!els['fee-alert'].textContent.includes('Pick a student first'));

    console.log('STEP14_4G14_COMPAT_AND_SESSIONS_OK');
})().catch((err) => { console.error(err); process.exit(1); });
"""
    proc = subprocess.run([node, "-e", harness, fee_js], capture_output=True, text=True, timeout=20)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "STEP14_4G14_COMPAT_AND_SESSIONS_OK" in proc.stdout
