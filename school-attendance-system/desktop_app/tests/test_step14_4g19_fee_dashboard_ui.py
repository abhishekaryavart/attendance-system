"""Step 14.4G.19 Desktop Regression Tests: Fee Dashboard Filters, Color Cards, Charts & RBAC."""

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


def test_step14_4g19_dashboard_html_colors_and_desktop_proxy_rbac(monkeypatch):
    from flask import Flask
    import desktop_app.erp_routes as erp_routes

    html_path = os.path.join(ROOT_DIR, "desktop_app", "templates", "_erp_fee_management.html")
    html = open(html_path, "r", encoding="utf-8").read()
    for hex_color in ("#2563eb", "#4338ca", "#15803d", "#dc2626", "#d97706", "#7e22ce", "#0e7490", "#475569"):
        assert hex_color in html.lower(), f"Missing semantic color {hex_color}"
    for cid in ("dash_chart_trend", "dash_chart_demand", "dash_chart_modes", "dash_prog_settled", "dash_ay", "dash_view_mode", "dash_month"):
        assert cid in html

    app = Flask(__name__)
    app.secret_key = "test-secret"
    app.register_blueprint(erp_routes.desktop_erp_bp)
    fake_erp = type("FakeErp", (), {"request": lambda *a, **kw: {"ok": True, "status_code": 200, "data": {"scope": "SCHOOL_WIDE", "cards": {}}}})()
    monkeypatch.setattr(erp_routes, "erp_client", fake_erp)

    client = app.test_client()
    assert client.get("/api/desktop/erp/payments/dashboard-summary").status_code == 401

    with client.session_transaction() as sess:
        sess["erp_jwt"] = "tok"
        sess["school_id"] = "11111111-1111-4111-8111-111111111111"
        sess["role"] = "TEACHER"
    assert client.get("/api/desktop/erp/payments/dashboard-summary").status_code == 403

    for allowed_role in ("TEACHER_ADMIN", "CASHIER"):
        with client.session_transaction() as sess:
            sess["role"] = allowed_role
        assert client.get("/api/desktop/erp/payments/dashboard-summary").status_code == 200


def test_step14_4g19_js_dashboard_cards_charts_zero_colors_and_drilldown():
    node = _node_or_skip()
    docs_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_documents.js")
    fee_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_fee_management.js")

    harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

function makeEl(id) {
    return {
        id, value: '', checked: false, disabled: false, innerHTML: '', textContent: '',
        style: { display: '', width: '', opacity: '' }, dataset: {}, options: [], selectedIndex: 0,
        classList: { _s: new Set(), add(c){this._s.add(c);}, remove(c){this._s.delete(c);}, contains(c){return this._s.has(c);} },
        addEventListener() {}, removeAttribute() {},
    };
}
const els = {};
[
    'dash_ay', 'dash_view_mode', 'dash_month', 'dash_from_date', 'dash_to_date',
    'dash_month_wrap', 'dash_from_wrap', 'dash_to_wrap', 'dash_scope_clarifier', 'dash_scope_badges',
    'dash_demand_scope_tag', 'dash_collection_scope_tag', 'dash_role_notice',
    'dash_demand_section', 'dash_outstanding_section', 'dash_progress_wrap', 'dash_chart_demand_card',
    'dash_card_adv_bal', 'dash_gross_demand', 'dash_gross_demand_sub', 'dash_concessions',
    'dash_card_concessions', 'dash_net_demand', 'dash_fee_settled', 'dash_fee_settled_sub',
    'dash_today_gross', 'dash_gross_col_sub', 'dash_today_net', 'dash_today_count', 'dash_receipts_sub',
    'dash_total_outstanding', 'dash_card_total_out', 'dash_total_out_sub',
    'dash_payable_dues', 'dash_card_payable_out', 'dash_payable_sub',
    'dash_upcoming_outstanding', 'dash_card_upcoming_out',
    'dash_due_count', 'dash_card_stu_out', 'dash_payable_students', 'dash_card_stu_payable',
    'dash_pending_cheques', 'dash_card_cheques', 'dash_pending_cheques_sub',
    'dash_avail_advance', 'dash_refunds_reversals', 'dash_refunds_sub',
    'dash_prog_settled', 'dash_prog_payable', 'dash_prog_upcoming',
    'dash_prog_settled_lbl', 'dash_prog_payable_lbl', 'dash_prog_upcoming_lbl', 'dash_progress_summary_txt',
    'dash_chart_trend', 'dash_chart_trend_empty', 'dash_chart_demand', 'dash_chart_demand_empty',
    'dash_chart_modes', 'dash_chart_modes_empty', 'dash_recent_box',
    'due_ay', 'due_cls', 'due-tbody', 'sec-dashboard', 'sec-dues',
].forEach((id) => { els[id] = makeEl(id); });
els.dash_view_mode.value = 'FULL_SESSION';

let scenario = 'ACTIVE_DUES';
let chartCalls = [];
let destroyedCount = 0;
let dueQueryUrls = [];

class MockChart {
    constructor(ctx, cfg) {
        this.ctx = ctx;
        this.cfg = cfg;
        chartCalls.push({ id: ctx.id, type: cfg.type, datasets: cfg.data.datasets.length, labels: cfg.data.labels.length });
    }
    destroy() { destroyedCount += 1; }
}

const sandbox = {
    console, Math, Date, Set, Promise, JSON, URLSearchParams, Intl, Number, String, Array, Object,
    Chart: MockChart,
    document: {
        getElementById: (id) => els[id] || null,
        querySelector: () => null,
        querySelectorAll: () => [],
        addEventListener: () => {},
    },
    window: {
        Chart: MockChart,
        FEE_MGMT_CFG: { billCaps: { reports_finance: true }, payCaps: { collect: true, reports_read: true }, paymentModes: [] },
        ErpCentralCache: {
            getMaster: async () => ({
                academic_sessions: [
                    { id: 'ay-26', year_code: '2026-27', name: 'Session 2026-27', start_date: '2026-04-01', end_date: '2027-03-31', status: 'ACTIVE', is_current: true },
                ],
            }),
            getStatus: async () => ({}),
        },
    },
    fetch: async (url) => {
        const u = String(url);
        const mk = (obj) => ({ ok: true, status: 200, text: async () => JSON.stringify(obj), json: async () => obj });
        if (u.includes('/payments/dashboard-summary')) {
            if (scenario === 'ZERO_OUT') {
                return mk({
                    success: true,
                    data: {
                        scope: 'SCHOOL_WIDE', portfolio_restricted: false,
                        filters_applied: { academic_year_id: 'ay-25', academic_year_code: '2025-26', view_mode: 'FULL_SESSION', demand_scope_label: 'Session: 2025-26', collection_scope_label: '01-04-2025 to 31-03-2026' },
                        available_sessions: [{ id: 'ay-25', year_code: '2025-26', name: 'Session 2025-26', status: 'CLOSED' }],
                        available_months: [{ code: '2025-04', label: 'April 2025' }],
                        cards: {
                            gross_generated_demand: '2000.00', total_concessions: '0.00', net_generated_demand: '2000.00',
                            total_fee_settled: '2000.00', settled_via_payments: '2000.00', settled_via_advance_utilization: '0.00', invoice_count: 1,
                            gross_collection: '2000.00', net_collection: '2000.00', fresh_invoice_collections: '2000.00', advance_deposits_collected: '0.00',
                            receipts_issued: 1, payment_count: 1, total_outstanding: '0.00', currently_payable_dues: '0.00',
                            previous_dues_outstanding: '0.00', current_month_payable_outstanding: '0.00', upcoming_outstanding: '0.00',
                            students_with_outstanding: 0, students_with_currently_payable_dues: 0, pending_cheques_count: 0,
                            pending_cheques_amount: '0.00', available_advance_balance: '0.00', refunds_amount: '0.00',
                            reversals_amount: '0.00', bounced_amount: '0.00', refunds_reversals_total: '0.00',
                        },
                        progress_bar: { net_demand: '2000.00', settled_amount: '2000.00', currently_payable_dues: '0.00', upcoming_outstanding: '0.00', settled_pct: 100.0, payable_pct: 0.0, upcoming_pct: 0.0 },
                        charts: { monthly_trend: [], monthly_demand_vs_settled: [], payment_modes: [] },
                        recent_collections: [],
                    },
                });
            }
            if (scenario === 'CASHIER') {
                return mk({
                    success: true,
                    data: {
                        scope: 'OWN_COLLECTIONS_ONLY', portfolio_restricted: true,
                        filters_applied: { academic_year_id: 'ay-26', academic_year_code: '2026-27', view_mode: 'TODAY', demand_scope_label: 'Session: 2026-27', collection_scope_label: 'Today' },
                        available_sessions: [], available_months: [],
                        cards: { gross_collection: '1300.00', net_collection: '1300.00', fresh_invoice_collections: '1300.00', advance_deposits_collected: '0.00', receipts_issued: 1, payment_count: 1, pending_cheques_count: 0, pending_cheques_amount: '0.00', refunds_amount: '0.00', reversals_amount: '0.00', bounced_amount: '0.00', refunds_reversals_total: '0.00' },
                        progress_bar: { settled_pct: 0, payable_pct: 0, upcoming_pct: 0 },
                        charts: { monthly_trend: [{ month: '2026-12', label: 'Dec 2026', gross_collection: '1300.00', net_collection: '1300.00', refunds_reversals: '0.00' }], monthly_demand_vs_settled: [], payment_modes: [{ payment_mode: 'CASH', label: 'Cash', payment_count: 1, net_amount: '1300.00', share_pct: 100 }] },
                        recent_collections: [{ payment_no: 'PAY-1', payer_name: 'Ramesh', payment_mode: 'CASH', recognition_date: '2026-12-19', total_amount: '1300.00', status: 'COMPLETED' }],
                    },
                });
            }
            return mk({
                success: true,
                data: {
                    scope: 'SCHOOL_WIDE', portfolio_restricted: false,
                    filters_applied: { academic_year_id: 'ay-26', academic_year_code: '2026-27', view_mode: 'FULL_SESSION', demand_scope_label: 'Session: 2026-27', collection_scope_label: '01-04-2026 to 31-03-2027' },
                    available_sessions: [{ id: 'ay-26', year_code: '2026-27', name: 'Session 2026-27', start_date: '2026-04-01', end_date: '2027-03-31', status: 'ACTIVE' }],
                    available_months: [{ code: '2026-04', label: 'April 2026' }, { code: '2026-12', label: 'December 2026' }],
                    cards: {
                        gross_generated_demand: '8500.00', total_concessions: '400.00', net_generated_demand: '8100.00',
                        total_fee_settled: '5000.00', settled_via_payments: '4500.00', settled_via_advance_utilization: '500.00', invoice_count: 5,
                        gross_collection: '5000.00', net_collection: '4800.00', fresh_invoice_collections: '4500.00', advance_deposits_collected: '500.00',
                        receipts_issued: 2, payment_count: 2, total_outstanding: '3100.00', currently_payable_dues: '1900.00',
                        previous_dues_outstanding: '900.00', current_month_payable_outstanding: '1000.00', upcoming_outstanding: '1200.00',
                        students_with_outstanding: 2, students_with_currently_payable_dues: 2, pending_cheques_count: 1,
                        pending_cheques_amount: '1000.00', available_advance_balance: '350.00', refunds_amount: '200.00',
                        reversals_amount: '0.00', bounced_amount: '0.00', refunds_reversals_total: '200.00',
                    },
                    progress_bar: { net_demand: '8100.00', settled_amount: '5000.00', currently_payable_dues: '1900.00', upcoming_outstanding: '1200.00', settled_pct: 61.7, payable_pct: 23.5, upcoming_pct: 14.8 },
                    charts: {
                        monthly_trend: [{ month: '2026-12', label: 'Dec 2026', gross_collection: '1300.00', net_collection: '1100.00', refunds_reversals: '200.00' }],
                        monthly_demand_vs_settled: [{ month: '2026-12', label: 'Dec 2026', settled: '1300.00', payable_outstanding: '1000.00', upcoming_outstanding: '0.00' }],
                        payment_modes: [{ payment_mode: 'CASH', label: 'Cash', payment_count: 1, net_amount: '3500.00', share_pct: 72.9 }, { payment_mode: 'UPI', label: 'Upi', payment_count: 1, net_amount: '1300.00', share_pct: 27.1 }],
                    },
                    recent_collections: [{ payment_no: 'PAY-2', student_name: 'Deepak Kumar', payment_mode: 'UPI', recognition_date: '2026-12-10', total_amount: '1300.00', status: 'COMPLETED' }],
                },
            });
        }
        if (u.includes('/payments/reports/outstanding')) {
            dueQueryUrls.push(u);
            return mk({ success: true, data: { items: [] } });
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
    // 1. Active Dues -> red outstanding cards, 3 Chart.js instances, Rupee formatting
    await FeeUI.loadFeeDashboard();
    assert.strictEqual(els.dash_gross_demand.textContent, '\u20B98,500.00');
    assert.strictEqual(els.dash_net_demand.textContent, '\u20B98,100.00');
    assert.strictEqual(els.dash_total_outstanding.textContent, '\u20B93,100.00');
    assert(els.dash_card_total_out.classList.contains('dash-red'), 'Outstanding > 0 must use red semantic card');
    assert(els.dash_card_upcoming_out.classList.contains('dash-amber'), 'Upcoming > 0 must use amber semantic card');
    assert(els.dash_card_cheques.classList.contains('dash-amber'), 'Pending cheques > 0 must use amber');
    assert.strictEqual(els.dash_prog_settled.style.width, '61.7%');
    assert.strictEqual(chartCalls.length, 3);
    assert(els.dash_recent_box.innerHTML.includes('\u20B91,300.00') && els.dash_recent_box.innerHTML.includes('Deepak Kumar'));

    // 2. Drilldown to Due Fees passes selected session
    await FeeUI.openDueFeesFromDashboard();
    assert.strictEqual(els.due_ay.value, 'ay-26');
    assert(dueQueryUrls[0].includes('academic_year_id=ay-26'));

    // 3. Zero Outstanding -> green cards & empty chart overlays
    scenario = 'ZERO_OUT';
    await FeeUI.loadFeeDashboard();
    assert(els.dash_card_total_out.classList.contains('dash-green'), 'Zero outstanding must turn emerald green');
    assert(els.dash_card_stu_out.classList.contains('dash-green'));
    assert(els.dash_card_upcoming_out.classList.contains('dash-slate'));
    assert.strictEqual(els.dash_chart_trend_empty.style.display, 'flex');
    assert(destroyedCount >= 3, 'Old Chart.js instances must be destroyed cleanly before redraw');

    // 4. CASHIER portfolio hidden cleanly
    scenario = 'CASHIER';
    await FeeUI.loadFeeDashboard();
    assert.strictEqual(els.dash_demand_section.style.display, 'none');
    assert.strictEqual(els.dash_outstanding_section.style.display, 'none');
    assert.strictEqual(els.dash_role_notice.style.display, 'block');
    assert.strictEqual(els.dash_today_gross.textContent, '\u20B91,300.00');

    console.log('STEP14_4G19_DASHBOARD_UI_OK');
})().catch((e) => { console.error(e); process.exit(1); });
""".replace("__DOCS__", docs_js.replace("\\", "\\\\")).replace("__FEE__", fee_js.replace("\\", "\\\\"))

    proc = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "STEP14_4G19_DASHBOARD_UI_OK" in proc.stdout


def test_step14_4g20_daily_closing_self_approval_colors_and_dedup_alerts():
    node = _node_or_skip()
    docs_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_documents.js")
    fee_js = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_fee_management.js")

    harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

function makeEl(id) {
    return {
        id, value: '', checked: false, disabled: false, innerHTML: '', textContent: '',
        style: { display: '' }, dataset: {}, options: [], selectedIndex: 0,
        classList: { _s: new Set(), add(c){this._s.add(c);}, remove(c){this._s.delete(c);}, contains(c){return this._s.has(c);} },
        addEventListener() {}, removeAttribute() {},
    };
}
const els = { 'cl-list': makeEl('cl-list'), 'fee-alert': makeEl('fee-alert') };
let approveBody = null;
let toastCalls = [];
let confirmPrompts = [];
let roleApprove = true;

const sandbox = {
    console, Math, Date, Set, Promise, JSON, URLSearchParams, Intl, Number, String, Array, Object,
    confirm: (m) => { confirmPrompts.push(m); return true; },
    prompt: () => 'Verified',
    document: {
        getElementById: (id) => els[id] || null,
        querySelector: () => null,
        querySelectorAll: () => [],
        addEventListener: () => {},
    },
    window: {
        get FEE_MGMT_CFG() {
            return { billCaps: {}, payCaps: { closings_approve: roleApprove, closings_submit: true }, graceReadOnly: false, paymentModes: [] };
        },
        showToast: (msg, lvl) => toastCalls.push({ msg, lvl }),
        ErpCentralCache: { getMaster: async () => ({}), getStatus: async () => ({}) },
    },
    fetch: async (url, init) => {
        const u = String(url);
        const mk = (obj) => ({ ok: true, status: 200, text: async () => JSON.stringify(obj), json: async () => obj });
        if (u.includes('/cashier-closings?')) {
            return mk({
                success: true,
                data: {
                    closings: [
                        {
                            closing_id: 'cl-own', closing_no: 'CL-101', business_date: '2026-12-19',
                            cashier_name: 'Admin Self', is_own_closing: true, is_self_approved: false,
                            opening_cash_amount: '500.00', confirmed_cash_collections: '1000.00', cash_refunds_outflow: '100.00',
                            expected_closing_cash: '1400.00', actual_counted_cash: '1390.00', difference_amount: '-10.00',
                            closing_remarks: 'Coin shortage', status: 'SUBMITTED',
                        },
                        {
                            closing_id: 'cl-ex', closing_no: 'CL-102', business_date: '2026-12-18',
                            cashier_name: 'Counter 1', is_own_closing: false, is_self_approved: false,
                            opening_cash_amount: '0.00', confirmed_cash_collections: '500.00', cash_refunds_outflow: '0.00',
                            expected_closing_cash: '500.00', actual_counted_cash: '520.00', difference_amount: '20.00',
                            closing_remarks: 'Extra change', status: 'APPROVED', approved_by_name: 'Admin Self', approved_at: '2026-12-18T11:00:00Z',
                        },
                    ],
                },
            });
        }
        if (u.includes('/approve')) {
            approveBody = JSON.parse(init.body);
            return mk({ success: true, data: { closing: { closing_id: 'cl-own', status: 'APPROVED', is_self_approved: true } } });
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
    // 1. TEACHER_ADMIN sees Approve Own Closing button + labels + Shortage red / Excess amber
    roleApprove = true;
    await FeeUI.loadClosings();
    const admHtml = els['cl-list'].innerHTML;
    assert(admHtml.includes('Approve Own Closing') && admHtml.includes("approveClosing('cl-own')"));
    assert(admHtml.includes('Shortage (INR -10.00)') && admHtml.includes('#dc2626'));
    assert(admHtml.includes('Excess (+INR 20.00)') && admHtml.includes('#d97706'));
    assert(admHtml.includes('Opening Cash:') && admHtml.includes('Cash Collected:') && admHtml.includes('Cash Refunds:') && admHtml.includes('Expected Closing Cash:') && admHtml.includes('Difference Reason:'));

    // 2. Self-approval prompts explicit confirmation & sends self_approval_confirmed: true; toast deduplicated (no #fee-alert banner!)
    await FeeUI.approveClosing('cl-own');
    assert.strictEqual(confirmPrompts.length, 1);
    assert.strictEqual(approveBody.confirmed, true);
    assert.strictEqual(approveBody.self_approval_confirmed, true);
    assert.strictEqual(toastCalls.length, 1);
    assert.strictEqual(els['fee-alert'].style.display, 'none');

    // 3. CASHIER role has approve button hidden
    roleApprove = false;
    await FeeUI.loadClosings();
    assert(!els['cl-list'].innerHTML.includes('approveClosing('));

    console.log('STEP14_4G20_CLOSING_UI_OK');
})().catch((e) => { console.error(e); process.exit(1); });
""".replace("__DOCS__", docs_js.replace("\\", "\\\\")).replace("__FEE__", fee_js.replace("\\", "\\\\"))

    proc = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "STEP14_4G20_CLOSING_UI_OK" in proc.stdout
