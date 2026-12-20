"""Step 14.4G.21A Desktop Regression Tests: Inline Class Progression Configuration & Promotion Refresh."""

from __future__ import annotations

import json
import os
import re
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


def _extract_script(html: str) -> str:
    scripts = re.findall(r"<script(?![^>]*src=)[^>]*>(.*?)</script>", html, flags=re.DOTALL | re.IGNORECASE)
    return "\n".join(scripts)


def test_step14_4g21a_desktop_rbac_proxy_and_template_contracts(monkeypatch):
    import time
    import desktop_app.erp_routes as erp_routes
    from desktop_app.main import app as desktop_app

    stu_html = open(os.path.join(ROOT_DIR, "desktop_app", "templates", "erp_students.html"), "r", encoding="utf-8").read()
    acad_html = open(os.path.join(ROOT_DIR, "desktop_app", "templates", "erp_academics.html"), "r", encoding="utf-8").read()

    assert "savePromotionClassProgression" in stu_html
    assert "suggestNextClassForPromotion" in stu_html
    assert "Destination Class" in stu_html and "Target Session" in stu_html
    assert "prog-modal" in acad_html and "saveProgressionModal" in acad_html
    assert "Enter destination Class UUID" not in acad_html

    fake_erp = type(
        "FakeErp",
        (),
        {
            "request": lambda *a, **kw: {"ok": True, "status_code": 200, "data": {"class": {"id": "55555555-5555-4555-8555-555555555501"}}},
            "fetch_effective_access": lambda *a, **kw: {},
            "fetch_readiness": lambda *a, **kw: {"reachable": True, "ready": True, "applied_migrations": 19},
            "get_cache_scope": lambda *a, **kw: None,
            "is_grace_read_only": lambda *a, **kw: False,
        },
    )()
    monkeypatch.setattr(erp_routes, "erp_client", fake_erp)

    client = desktop_app.test_client()
    cid = "55555555-5555-4555-8555-555555555501"
    tid = "55555555-5555-4555-8555-555555555502"
    csrf_hdrs = {"X-CSRF-Token": "csrf-tok", "Origin": "http://127.0.0.1:5050"}
    base_access = {
        "school_id": "11111111-1111-4111-8111-111111111111",
        "subscriptions": {"ATTENDANCE": {"is_valid": True}, "ERP": {"is_valid": True, "effective_status": "ACTIVE"}},
        "modules": {"SCHOOL": {"effective_enabled": True}, "STUDENTS": {"effective_enabled": True}},
    }

    with client.session_transaction() as sess:
        sess["admin_jwt"] = "leg"
        sess["erp_jwt"] = "tok"
        sess["erp_exp"] = time.time() + 600
        sess["school_id"] = "11111111-1111-4111-8111-111111111111"
        sess["role"] = "TEACHER"
        sess["admin_user"] = {"id": "u1", "username": "t1", "role": "TEACHER"}
        sess["_desktop_csrf_token"] = "csrf-tok"
        sess["erp_readiness"] = {"reachable": True, "ready": True, "applied_migrations": 19}
        sess["erp_readiness_fetched_at"] = time.time()
        sess["erp_access"] = base_access
    assert client.patch(f"/api/desktop/erp/academics/classes/{cid}/progression", json={"next_class_id": tid}, headers=csrf_hdrs).status_code == 403
    tch_page = client.get("/erp/students").get_data(as_text=True)
    assert "classes_manage: false" in tch_page

    with client.session_transaction() as sess:
        sess["role"] = "CASHIER"
    assert client.patch(f"/api/desktop/erp/academics/classes/{cid}/progression", json={"next_class_id": tid}, headers=csrf_hdrs).status_code == 403

    with client.session_transaction() as sess:
        sess["role"] = "TEACHER_ADMIN"
    assert client.patch(f"/api/desktop/erp/academics/classes/{cid}/progression", json={"next_class_id": tid}, headers=csrf_hdrs).status_code == 200
    adm_page = client.get("/erp/students").get_data(as_text=True)
    assert "classes_manage: true" in adm_page


def test_step14_4g21a_js_promotion_guidance_ordering_confirm_and_refresh(tmp_path):
    node = _node_or_skip()
    stu_html = open(os.path.join(ROOT_DIR, "desktop_app", "templates", "erp_students.html"), "r", encoding="utf-8").read()
    stu_script = _extract_script(stu_html)
    # Replace Jinja template expressions inside script cleanly (admin capabilities=true, erp_grace_read_only=false)
    stu_script = re.sub(r"\{\{[^}]*erp_grace_read_only[^}]*\}\}", "false", stu_script)
    stu_script = re.sub(r"\{\{[^}]+\}\}", "true", stu_script)
    stu_script = re.sub(r"\{%[^%]+%\}", "", stu_script)
    stu_script += "\nwindow.stuState = stuState;\n"

    acad_html = open(os.path.join(ROOT_DIR, "desktop_app", "templates", "erp_academics.html"), "r", encoding="utf-8").read()
    acad_script = _extract_script(acad_html)
    acad_script = re.sub(r"\{\{[^}]+\}\}", "false", acad_script)
    acad_script = re.sub(r"\{%[^%]+%\}", "", acad_script)
    acad_script += "\nwindow.state = state;\n"

    harness = (
        f"const stuScript = {json.dumps(stu_script)};\n"
        f"const acadScript = {json.dumps(acad_script)};\n"
        + r"""
const vm = require('vm');
const assert = require('assert');

function makeEl(id) {
    return {
        id, value: '', checked: false, disabled: false, innerHTML: '', textContent: '',
        style: { display: '', opacity: '' }, dataset: {}, options: [], selectedIndex: 0,
        classList: { _s: new Set(), add(c){this._s.add(c);}, remove(c){this._s.delete(c);}, contains(c){return this._s.has(c);} },
        addEventListener() {}, scrollIntoView() {}, focus() {},
    };
}

const AY_26 = '44444444-4444-4444-8444-444444444401';
const AY_27 = '44444444-4444-4444-8444-444444444402';
const CLS_1 = '55555555-5555-4555-8555-555555555501';
const CLS_2 = '55555555-5555-4555-8555-555555555502';
const CLS_10 = '55555555-5555-4555-8555-555555555510';

const els = {};
[
    'stu-alert', 'pro_from_ay', 'pro_to_ay', 'pro_from_cls', 'pro_preview_btn', 'pro-preview-box', 'pro_exec_btn',
    `pro_cfg_next_${CLS_1}`, `pro_cfg_save_${CLS_1}`, 'studentCameraModal',
].forEach((id) => { els[id] = makeEl(id); });
els.pro_from_ay.value = AY_26;
els.pro_to_ay.value = AY_27;
els.pro_from_cls.value = '';

let cls1Next = null;
let patchCalls = 0;
let execCalls = 0;
let confirmAnswer = false;

const docStu = {
    getElementById: (id) => {
        if (!els[id]) els[id] = makeEl(id);
        return els[id];
    },
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener: () => {},
};
const winStu = {
    document: docStu,
    location: { search: '' },
    confirm: () => confirmAnswer,
    ErpDocs: { escHtml: (s) => String(s ?? ''), formatAddress: () => '' },
    addEventListener: () => {},
    crypto: { randomUUID: () => '11111111-1111-4111-8111-111111111111' },
    URLSearchParams,
    Intl,
};
winStu.window = winStu;
winStu.fetch = async (url, opts) => {
    if (String(url).startsWith('/api/desktop/erp/enrollments')) {
        return {
            ok: true, status: 200,
            json: async () => ({
                success: true,
                data: {
                    enrollments: [
                        { id: 'e1', class_id: CLS_1, student_name: 'Aarav', student_code: 'S-01' },
                        { id: 'e2', class_id: CLS_1, student_name: 'Diya', student_code: 'S-02' },
                    ],
                },
            }),
        };
    }
    if (url === `/api/desktop/erp/academics/classes/${CLS_1}/progression`) {
        patchCalls += 1;
        const b = JSON.parse(opts.body);
        cls1Next = b.next_class_id;
        return {
            ok: true, status: 200,
            json: async () => ({
                success: true,
                data: {
                    class: { id: CLS_1, class_code: 'CLASS1', name: 'Class 1', numeric_order: 1, is_active: true, is_terminal: false, next_class_id: cls1Next, next_class_code: 'CLASS2', next_class_name: 'Class 2' },
                },
            }),
        };
    }
    if (url === '/api/desktop/erp/students/promotion/preview') {
        const b = JSON.parse(opts.body);
        if (!cls1Next) {
            return {
                ok: true, status: 200,
                json: async () => ({
                    success: true,
                    data: {
                        all_valid: false, preview_token: null,
                        items: b.items.map((it, idx) => ({
                            source_enrollment_id: it.source_enrollment_id,
                            student_name: idx === 0 ? 'Aarav' : 'Diya',
                            student_code: idx === 0 ? 'S-01' : 'S-02',
                            source_class_id: CLS_1, source_class_code: 'CLASS1', source_class_name: 'Class 1',
                            destination_class_id: null, destination_academic_year_code: '2027-28',
                            decision: 'PROMOTE', valid: false, error_code: 'MISSING_NEXT_CLASS',
                            errors: ['Please configure the next class for CLASS1 before promoting students.'],
                        })),
                    },
                }),
            };
        }
        return {
            ok: true, status: 200,
            json: async () => ({
                success: true,
                data: {
                    all_valid: true, preview_token: 'tok-valid',
                    items: b.items.map((it, idx) => ({
                        source_enrollment_id: it.source_enrollment_id,
                        student_name: idx === 0 ? 'Aarav' : 'Diya',
                        student_code: idx === 0 ? 'S-01' : 'S-02',
                        source_class_id: CLS_1, source_class_code: 'CLASS1', source_class_name: 'Class 1',
                        destination_class_id: CLS_2, destination_class_code: 'CLASS2', destination_class_name: 'Class 2',
                        destination_academic_year_code: '2027-28',
                        decision: 'PROMOTE', valid: true, error_code: null, errors: [],
                    })),
                },
            }),
        };
    }
    if (url === '/api/desktop/erp/students/promotion/execute') {
        execCalls += 1;
    }
    return { ok: true, status: 200, json: async () => ({ success: true, data: {} }) };
};

const ctxStu = vm.createContext(winStu);
vm.runInContext(stuScript, ctxStu);
ctxStu.stuState.sessions = [
    { id: AY_26, year_code: '2026-27', name: '2026-27' },
    { id: AY_27, year_code: '2027-28', name: '2027-28' },
];
ctxStu.stuState.classes = [
    { id: CLS_1, class_code: 'CLASS1', name: 'Class 1', numeric_order: 1, is_active: true, is_terminal: false, next_class_id: null },
    { id: CLS_2, class_code: 'CLASS2', name: 'Class 2', numeric_order: 2, is_active: true, is_terminal: false, next_class_id: CLS_10 },
    { id: CLS_10, class_code: 'CLASS10', name: 'Class 10', numeric_order: 10, is_active: true, is_terminal: true, next_class_id: null },
];

(async () => {
    // 1. Suggestion logic: unambiguous numeric_order suggests CLASS2; duplicate order refuses to guess
    const sugg = ctxStu.suggestNextClassForPromotion(ctxStu.stuState.classes[0], ctxStu.stuState.classes);
    assert.strictEqual(sugg.id, CLS_2);
    const ambig = ctxStu.suggestNextClassForPromotion(
        ctxStu.stuState.classes[0],
        [...ctxStu.stuState.classes, { id: 'c2b', class_code: 'CLASS2B', name: 'Class 2B', numeric_order: 2, is_active: true }]
    );
    assert.strictEqual(ambig, null);

    // 2. Preview shows exact non-technical guidance + affected class & student count + Next Class dropdown
    await ctxStu.previewPromotion();
    const h1 = els['pro-preview-box'].innerHTML;
    assert(h1.includes('Please configure the next class for CLASS1 before promoting students.'));
    assert(h1.includes('Affected Class: <strong>Class 1 (CLASS1)</strong>'));
    assert(h1.includes('Affected Students: <strong>2</strong>'));
    assert(h1.includes(`pro_cfg_next_${CLS_1}`));
    assert(h1.includes('Save Class Progression'));
    assert.strictEqual(ctxStu.stuState.promoPlan.all_valid, false);

    // 3. Explicit confirmation required: cancelling does NOT call PATCH
    els[`pro_cfg_next_${CLS_1}`].value = CLS_2;
    confirmAnswer = false;
    await ctxStu.savePromotionClassProgression(CLS_1, els[`pro_cfg_save_${CLS_1}`]);
    assert.strictEqual(patchCalls, 0);

    // 4. Confirming calls PATCH, NEVER auto-promotes, and automatically refreshes preview
    confirmAnswer = true;
    await ctxStu.savePromotionClassProgression(CLS_1, els[`pro_cfg_save_${CLS_1}`]);
    assert.strictEqual(patchCalls, 1);
    assert.strictEqual(execCalls, 0);
    assert.strictEqual(ctxStu.stuState.promoPlan.all_valid, true);
    const h2 = els['pro-preview-box'].innerHTML;
    assert(h2.includes('Destination Class'));
    assert(h2.includes('Target Session'));
    assert(h2.includes('Class 2 (CLASS2)'));
    assert(h2.includes('2027-28'));
    assert(h2.includes('PROMOTE'));
    assert(h2.includes('Execute Atomic Promotion'));

    // 5. Verify erp_academics.html visual progression modal compiles and saves cleanly without UUID prompt()
    const acadEls = {};
    ['prog-modal', 'prog_cls_id', 'prog_modal_title', 'prog_is_terminal', 'prog_next_class_id', 'prog_next_wrap', 'prog_save_btn', 'acad-alert'].forEach((id) => { acadEls[id] = makeEl(id); });
    const winAcad = {
        document: { getElementById: (id) => acadEls[id] || makeEl(id), querySelectorAll: () => [], querySelector: () => null, addEventListener: () => {} },
        location: { search: '?tab=classes' },
        confirm: () => true,
        escHtml: (s) => String(s ?? ''),
        fetch: async () => ({ ok: true, status: 200, json: async () => ({ success: true, data: {} }) }),
        addEventListener: () => {},
        URLSearchParams,
    };
    winAcad.window = winAcad;
    const ctxAcad = vm.createContext(winAcad);
    vm.runInContext(acadScript, ctxAcad);
    ctxAcad.state.classes = ctxStu.stuState.classes;
    ctxAcad.promptProgression(CLS_1, 'Class 1');
    assert.strictEqual(acadEls['prog-modal'].style.display, 'flex');
    assert(acadEls.prog_next_class_id.innerHTML.includes('Class 2 (CLASS2)'));
    assert(!acadEls.prog_next_class_id.innerHTML.includes('Class 1 (CLASS1)'));
    acadEls.prog_is_terminal.checked = true;
    ctxAcad.onProgressionTerminalToggle();
    assert.strictEqual(acadEls.prog_next_class_id.disabled, true);
    assert.strictEqual(acadEls.prog_next_class_id.value, '');

    console.log('ALL_21A_JS_CHECKS_OK');
})();
"""
    )
    js_file = tmp_path / "run_21a_ui.js"
    js_file.write_text(harness, encoding="utf-8")
    proc = subprocess.run([node, str(js_file)], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"STDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    assert "ALL_21A_JS_CHECKS_OK" in proc.stdout
