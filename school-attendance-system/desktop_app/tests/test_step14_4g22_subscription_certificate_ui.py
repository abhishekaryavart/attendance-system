"""Step 14.4G.22 desktop tests: clock tampering resistance, My Subscription UI, Platform presets & A4 Certificate PDF."""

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

from desktop_app.erp_client import DesktopConfig, erp_client  # noqa: E402
from desktop_app.main import app as desktop_app  # noqa: E402

SCHOOL_ID = "22222222-2222-2222-2222-222222222222"
SUB_ID = "33333333-3333-3333-3333-333333333333"
BRAIN_SCRATCH_DIR = r"C:\Users\abhis\.gemini\antigravity\brain\33e8b08a-9edc-47c1-a906-d9dda8e6f58a\scratch"


@pytest.fixture()
def client():
    desktop_app.config["TESTING"] = True
    with desktop_app.test_client() as c:
        yield c


def _sample_access(*, remaining_seconds: int = 86400, is_valid: bool = True, effective_status: str = "ACTIVE") -> dict:
    return {
        "server_time_utc": "2026-12-20T05:00:00+00:00",
        "server_time_local": "2026-12-20T10:30:00+05:30",
        "school_timezone": "Asia/Kolkata",
        "school": {"id": SCHOOL_ID, "school_code": "ES5-1002", "school_name": "IndicPro Public School", "status": "ACTIVE"},
        "subscriptions": {
            "ERP": {
                "subscription_id": SUB_ID,
                "subscription_scope": "ERP",
                "plan_code": "PLAN_PROFESSIONAL",
                "plan_name": "Professional Plan",
                "plan_classification": "PROFESSIONAL",
                "status": "ACTIVE" if is_valid else "EXPIRED",
                "effective_status": effective_status,
                "effective_state": effective_status,
                "is_valid": is_valid,
                "activation_at": "2026-12-20T00:00:00+00:00",
                "expires_at": "2027-12-20T00:00:00+00:00",
                "total_duration_days": 365,
                "total_duration_seconds": 365 * 86400,
                "remaining_seconds": remaining_seconds,
                "remaining_days": max(0, remaining_seconds // 86400),
                "validity_progress_percent": 1.5,
                "expiry_reminder_days": 7 if remaining_seconds <= 7 * 86400 else None,
                "timezone": "Asia/Kolkata",
            },
            "ATTENDANCE": {
                "subscription_id": "44444444-4444-4444-4444-444444444444",
                "subscription_scope": "ATTENDANCE",
                "plan_code": "PLAN_ATTENDANCE",
                "plan_name": "Attendance Plan",
                "plan_classification": "ATTENDANCE",
                "status": "ACTIVE",
                "effective_status": "ACTIVE",
                "is_valid": True,
                "total_duration_days": 365,
                "remaining_seconds": 300 * 86400,
                "remaining_days": 300,
            },
        },
        "modules": {
            "STUDENTS": {"module_key": "STUDENTS", "subscription_scope": "ERP", "effective_enabled": is_valid},
            "BILLING": {"module_key": "BILLING", "subscription_scope": "ERP", "effective_enabled": is_valid},
        },
        "features": {},
    }


def _login_session(client, *, role: str, expired: bool = False):
    with client.session_transaction() as sess:
        if role == "SUPER_ADMIN":
            sess["admin_jwt"] = "legacy-super"
            sess["erp_platform_jwt"] = "plat-jwt"
            sess["role"] = "SUPER_ADMIN"
            sess["school_id"] = None
        else:
            sess["admin_jwt"] = "legacy-tok"
            sess["erp_jwt"] = "school-jwt"
            sess["role"] = role
            sess["school_id"] = SCHOOL_ID
            sess["erp_access"] = _sample_access(is_valid=not expired, effective_status="ACTIVE" if not expired else "EXPIRED")
            sess["erp_access_verified"] = True
        sess["_desktop_csrf_token"] = "csrf-g22"
        sess["admin_user"] = {"username": "tester", "full_name": "Test Admin", "role": role, "school_id": sess.get("school_id")}


def test_teacher_admin_my_subscription_rbac_and_sidebar(client):
    # Teacher Admin sees My Subscription even when ERP subscription is expired
    _login_session(client, role="TEACHER_ADMIN", expired=True)
    with patch.object(
        erp_client,
        "request",
        return_value={"ok": True, "status_code": 200, "data": {**_sample_access(is_valid=False, effective_status="EXPIRED"), "read_only": True}},
    ):
        resp = client.get("/erp/my-subscription")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "My Subscription" in html
    assert "IndicPro Public School" in html
    assert SCHOOL_ID not in html  # Internal school UUID must not appear in Teacher Admin view
    assert "Download Activation Certificate" in html
    assert "/erp/my-subscription" in html  # Sidebar link rendered

    # Regular Teacher, Cashier, and Super Admin must get 403 on /erp/my-subscription & its API proxy
    for denied_role in ("TEACHER", "CASHIER", "SUPER_ADMIN"):
        _login_session(client, role=denied_role)
        assert client.get("/erp/my-subscription").status_code == 403
        assert client.get("/api/desktop/erp/school/subscription").status_code == 403


def test_older_staging_404_distinguished_from_offline_and_never_fabricates_fields(client):
    _login_session(client, role="TEACHER_ADMIN")
    # Simulate older staging backend returning minimal effective-access (no timing / no server_time_utc / missing ATTENDANCE)
    with client.session_transaction() as sess:
        sess["erp_access"] = {
            "school": {"id": SCHOOL_ID, "school_code": "ES5-1002", "school_name": "Staging Demo School", "status": "ACTIVE"},
            "subscriptions": {
                "ERP": {"is_valid": True, "effective_status": "ACTIVE", "plan_name": "Phase 1 Standard"},
                "ATTENDANCE": {"is_valid": False, "effective_status": "MISSING"},
            },
            "modules": {},
            "features": {},
        }
        sess["erp_access_mono"] = 1000.0
        sess["erp_access_verified"] = True

    def fake_request(method: str, path: str, **kwargs):
        if path == "/api/erp/school/subscription":
            return {"ok": False, "status_code": 404, "error": {"code": "NOT_FOUND", "message": "404 Not Found"}}
        return {"ok": False, "status_code": 404, "error": {"code": "NOT_FOUND", "message": "404"}}

    with patch("desktop_app.erp_client.time.monotonic", return_value=1001.0), patch.object(
        erp_client, "request", side_effect=fake_request
    ):
        resp = client.get("/erp/my-subscription")
        api_resp = client.get("/api/desktop/erp/school/subscription")

    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "Subscription verification is temporarily unavailable." in html
    assert "ENDPOINT_UNAVAILABLE" in html
    assert "Staging Demo School" in html
    assert "ES5-1002" in html
    assert SCHOOL_ID not in html
    assert "Validity Unverified" in html
    assert "LAST KNOWN ACTIVE" in html
    assert "NOT CONFIGURED" in html

    # API proxy handles older-staging 404 cleanly without turning the session offline
    assert api_resp.status_code == 200
    api_body = api_resp.get_json()
    assert api_body["success"] is True
    data = api_body["data"]
    assert data["verification_status"] == "ENDPOINT_UNAVAILABLE"
    assert data["verification_message"] == "Subscription verification is temporarily unavailable."
    assert data["server_time_utc"] is None
    assert data["school"] == {"name": "Staging Demo School", "code": "ES5-1002"}
    assert "id" not in data["school"]
    assert data["subscriptions"]["ERP"].get("plan_classification") is None
    assert data["subscriptions"]["ERP"].get("remaining_seconds") is None

    with client.session_transaction() as sess:
        assert sess.get("erp_access_verified") is True


def test_my_subscription_js_disables_certificates_and_distinguishes_missing_when_unverified():
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js runtime unavailable")

    tmpl_html = open(os.path.join(ROOT_DIR, "desktop_app", "templates", "erp_my_subscription.html"), encoding="utf-8").read()
    script_start = tmpl_html.index("<script>\n        let _mySubPayload")
    script_end = tmpl_html.rindex("</script>")
    raw_js = tmpl_html[script_start + len("<script>"):script_end]
    # Replace Jinja template vars with test placeholders
    raw_js = raw_js.replace("{{ subscription_data | tojson }}", "{}")
    raw_js = raw_js.replace("{{ verification_status | tojson }}", '"ENDPOINT_UNAVAILABLE"')
    raw_js = raw_js.replace("{{ page_error | tojson }}", '"Subscription verification is temporarily unavailable."')

    node_script = f"""
const vm = require('vm');
const els = {{}};
const makeEl = (id) => {{
    if (!els[id]) els[id] = {{ id, style: {{}}, textContent: '', innerHTML: '' }};
    return els[id];
}};
const sandbox = {{
    window: {{}},
    console,
    Date,
    Intl,
    Math,
    Number,
    String,
    Array,
    Object,
    JSON,
    Boolean,
    performance: {{ now: () => 500 }},
    setInterval: () => 1,
    document: {{
        getElementById: (id) => makeEl(id),
        addEventListener: () => {{}},
    }},
    fetch: async () => ({{ ok: false }}),
}};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext({raw_js!r}, sandbox);

sandbox.renderMySubscription({{
    verification_status: 'ENDPOINT_UNAVAILABLE',
    verification_message: 'Subscription verification is temporarily unavailable.',
    server_time_utc: null,
    school: {{ name: 'Alpha Convent', code: 'ES5-1002' }},
    subscriptions: {{
        ERP: {{ is_valid: true, effective_status: 'ACTIVE', plan_name: 'Phase 1 Standard', has_record: true, last_known_active: true }},
        ATTENDANCE: {{ is_valid: false, effective_status: 'MISSING', has_record: false, last_known_active: false }},
    }},
    modules: {{}},
    features: {{}},
}});

const cardsHtml = els['my-sub-cards'].innerHTML;
if (!cardsHtml.includes('LAST KNOWN ACTIVE')) throw new Error('Missing LAST KNOWN ACTIVE badge');
if (!cardsHtml.includes('Validity Unverified')) throw new Error('Missing Validity Unverified text');
if (!cardsHtml.includes('NOT CONFIGURED') || !cardsHtml.includes('No Subscription Configured')) throw new Error('Missing separate Attendance NOT CONFIGURED state');
if (cardsHtml.includes('Expired (0 remaining)')) throw new Error('Incorrectly rendered Expired (0 remaining) when timing missing!');
if (!cardsHtml.includes('disabled onclick="downloadCertificate(\\'ERP\\', false)"')) throw new Error('Certificate download must be disabled when unverified!');
if (!els['my-sub-school-id'].textContent.includes('School Code: ES5-1002')) throw new Error('School code missing');
if (els['my-sub-school-id'].textContent.includes('UUID')) throw new Error('School UUID leaked in UI');
console.log('MY_SUB_JS_OK');
"""
    proc = subprocess.run([node_bin, "-e", node_script], capture_output=True, text=True, timeout=20)
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    assert "MY_SUB_JS_OK" in proc.stdout


def test_dashboard_responsive_layout_prevents_flex_clipping():
    css_text = open(os.path.join(ROOT_DIR, "desktop_app", "static", "css", "style.css"), encoding="utf-8").read()
    dash_html = open(os.path.join(ROOT_DIR, "desktop_app", "templates", "dashboard.html"), encoding="utf-8").read()

    assert ".main-content > *" in css_text
    assert "flex-shrink: 0" in css_text
    assert "min-height: 0;" in css_text
    assert "overflow-y: auto;" in css_text

    assert 'class="erp-overview-section"' in dash_html
    assert "overflow: visible;" in dash_html
    assert "overflow-x: auto; overflow-y: auto;" in dash_html
    assert "clamp(260px, 44vh, 480px)" in dash_html


def test_offline_fallback_labels_unverified_and_monotonic_ttl_prevents_clock_rollback(client):
    _login_session(client, role="TEACHER_ADMIN")
    # Simulate offline backend on /erp/my-subscription
    with patch.object(
        erp_client,
        "request",
        return_value={"ok": False, "status_code": 503, "error": {"code": "BACKEND_UNAVAILABLE", "message": "Connection refused"}},
    ):
        resp = client.get("/erp/my-subscription")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "UNVERIFIED_OFFLINE" in html
    assert "Subscription verification is temporarily unavailable." in html

    # Verify fetch_effective_access uses time.monotonic(), ignoring backward OS wall-clock jumps,
    # and invalidates cached active entitlement once server-granted remaining_seconds elapse monotonically.
    with desktop_app.test_request_context("/"):
        from flask import session

        session["erp_jwt"] = "school-jwt"
        session["school_id"] = SCHOOL_ID
        with patch("desktop_app.erp_client.time.monotonic", side_effect=[1000.0, 1000.0]), patch(
            "desktop_app.erp_client.time.time", side_effect=[500000.0, 100.0]
        ), patch.object(
            erp_client,
            "request",
            return_value={"ok": True, "status_code": 200, "data": _sample_access(remaining_seconds=10)},
        ) as mock_req:
            first = erp_client.fetch_effective_access(force=False)
            assert first["verification_status"] == "VERIFIED"
            assert mock_req.call_count == 1

        # Even 5s later (inside TTL=60), rollback of wall clock to 10.0 uses monotonic (1005.0 - 1000.0 = 5s < 10s -> cache hit)
        with patch("desktop_app.erp_client.time.monotonic", return_value=1005.0), patch(
            "desktop_app.erp_client.time.time", return_value=10.0
        ), patch.object(erp_client, "request") as mock_req2:
            cached_hit = erp_client.fetch_effective_access(force=False)
            assert cached_hit is not None
            assert mock_req2.call_count == 0

        # 12s later: still < 60s TTL, but remaining_seconds=10 elapsed monotonically -> MUST re-verify and mark offline EXPIRED if unreachable
        with patch("desktop_app.erp_client.time.monotonic", return_value=1012.0), patch.object(
            erp_client,
            "request",
            return_value={"ok": False, "status_code": 503, "error": {"code": "OFFLINE", "message": "down"}},
        ) as mock_req3:
            after_exp = erp_client.fetch_effective_access(force=False)
            assert mock_req3.call_count == 1
            assert after_exp["verification_status"] == "UNVERIFIED_OFFLINE"
            assert after_exp["subscriptions"]["ERP"]["is_valid"] is False


def test_platform_proxy_lifecycle_actions_and_template_controls(client):
    _login_session(client, role="SUPER_ADMIN")
    with patch.object(
        erp_client,
        "request",
        return_value={"ok": True, "status_code": 200, "data": {"subscription": {"id": SUB_ID, "status": "SUSPENDED"}}},
    ) as mock_req:
        r = client.post(
            f"/api/desktop/erp/platform/schools/{SCHOOL_ID}/subscriptions/{SUB_ID}/suspend",
            json={"reason": "Hold"},
            headers={"X-CSRF-Token": "csrf-g22"},
        )
    assert r.status_code == 200
    assert mock_req.call_args.args[:2] == ("POST", f"/api/erp/platform/schools/{SCHOOL_ID}/subscriptions/{SUB_ID}/suspend")

    # Reject unknown lifecycle actions
    r_bad = client.post(
        f"/api/desktop/erp/platform/schools/{SCHOOL_ID}/subscriptions/{SUB_ID}/delete",
        json={},
        headers={"X-CSRF-Token": "csrf-g22"},
    )
    assert r_bad.status_code == 400

    # Platform HTML contains datetime-local controls, plan presets, duration presets & history section
    plat_html = open(os.path.join(ROOT_DIR, "desktop_app", "templates", "erp_platform.html"), encoding="utf-8").read()
    for token in (
        "sub_plan_preset",
        "sub_duration_preset",
        'type="datetime-local" id="sub_starts_at"',
        'type="datetime-local" id="sub_ends_at"',
        "plat-sub-history",
        "runSubscriptionLifecycleAction",
    ):
        assert token in plat_html


def test_activation_certificate_jspdf_generation_and_visual_sample():
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js runtime unavailable for jsPDF generation test")

    os.makedirs(BRAIN_SCRATCH_DIR, exist_ok=True)
    sample_pdf_out = os.path.join(BRAIN_SCRATCH_DIR, "sample_activation_certificate.pdf")

    js_script = f"""
const fs = require('fs');
const vm = require('vm');
const path = require('path');

const jspdfSrc = fs.readFileSync(path.join({ROOT_DIR!r}, 'desktop_app/static/js/jspdf.umd.min.js'), 'utf8');
const docsSrc = fs.readFileSync(path.join({ROOT_DIR!r}, 'desktop_app/static/js/erp_documents.js'), 'utf8');

const sandbox = {{
    window: {{}},
    globalThis: {{}},
    console,
    Date,
    Intl,
    Math,
    Number,
    String,
    Array,
    Object,
    Set,
    RegExp,
    JSON,
    Error,
    Uint8Array,
    ArrayBuffer,
    TextEncoder,
    TextDecoder,
    Blob: function(parts, opts) {{ this.parts = parts; this.type = opts && opts.type; }},
    URL: {{ createObjectURL: () => 'blob:mock', revokeObjectURL: () => {{}} }},
    document: {{ createElement: () => ({{ style: {{}}, click: () => {{}} }}), body: {{ appendChild: () => {{}}, removeChild: () => {{}} }} }},
    navigator: {{}},
    btoa: (s) => Buffer.from(s, 'binary').toString('base64'),
    atob: (s) => Buffer.from(s, 'base64').toString('binary'),
    fetch: async () => ({{ ok: false, status: 404, json: async () => ({{}}) }}),
}};
sandbox.window = sandbox;
sandbox.self = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(jspdfSrc, sandbox);
vm.runInContext(docsSrc, sandbox);

(async () => {{
    const activeBuf = await sandbox.window.ErpDocs.exportSubscriptionCertificatePDF({{
        school: {{ id: {SCHOOL_ID!r}, code: 'ES5-1002', name: 'IndicPro Model High School' }},
        school_timezone: 'Asia/Kolkata',
        server_time_utc: '2026-12-20T05:00:00+00:00',
        verification_status: 'VERIFIED',
        enabled_modules: ['SCHOOL', 'STUDENTS', 'BILLING', 'PAYMENTS', 'EXAMS', 'REPORTS'],
        subscription: {{
            subscription_id: {SUB_ID!r},
            subscription_scope: 'ERP',
            plan_name: 'Professional Plan',
            plan_classification: 'PROFESSIONAL',
            effective_state: 'ACTIVE',
            is_valid: true,
            activation_at: '2026-12-20T03:30:00+00:00',
            expires_at: '2027-12-20T18:29:00+00:00',
            total_duration_days: 365,
            timezone: 'Asia/Kolkata',
        }},
    }}, {{ returnBytes: true }});

    const outNodeBuf = Buffer.from(new Uint8Array(activeBuf));
    if (!outNodeBuf.slice(0, 5).equals(Buffer.from('%PDF-'))) {{
        throw new Error('Generated buffer is not a valid PDF');
    }}
    const rawStr = outNodeBuf.toString('latin1');
    for (const expected of ['Certificate of Activation', 'IndicPro Model High School', {SUB_ID!r}, 'PROFESSIONAL', 'www.indicpro.com', 'Simplifying School Administration']) {{
        if (!rawStr.includes(expected)) {{
            throw new Error('Missing expected certificate text: ' + expected);
        }}
    }}
    fs.writeFileSync({sample_pdf_out!r}, outNodeBuf);

    // Expired subscription must explicitly say NOT ACTIVE and NOT VALID rather than active
    const expiredBuf = await sandbox.window.ErpDocs.exportSubscriptionCertificatePDF({{
        school: {{ id: {SCHOOL_ID!r}, code: 'ES5-1002', name: 'IndicPro Model High School' }},
        school_timezone: 'Asia/Kolkata',
        server_time_utc: '2026-12-20T05:00:00+00:00',
        verification_status: 'VERIFIED',
        subscription: {{
            subscription_id: {SUB_ID!r},
            subscription_scope: 'ERP',
            plan_name: 'Testing Plan',
            plan_classification: 'TESTING',
            effective_state: 'EXPIRED',
            is_valid: false,
            activation_at: '2026-11-01T00:00:00+00:00',
            expires_at: '2026-11-16T00:00:00+00:00',
            total_duration_days: 15,
            timezone: 'Asia/Kolkata',
        }},
    }}, {{ returnBytes: true }});
    const expStr = Buffer.from(new Uint8Array(expiredBuf)).toString('latin1');
    if (!expStr.includes('EXPIRED') || !expStr.includes('not valid for active operational use')) {{
        throw new Error('Expired certificate did not clearly mark non-active state');
    }}
    console.log('PDF_OK bytes=' + outNodeBuf.length);
}})().catch((err) => {{
    console.error(err);
    process.exit(1);
}});
"""
    proc = subprocess.run([node_bin, "-e", js_script], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    assert "PDF_OK" in proc.stdout
    assert os.path.exists(sample_pdf_out) and os.path.getsize(sample_pdf_out) > 3000


def test_platform_school_onboarding_proxy_and_ui_button(client):
    _login_session(client, role="SUPER_ADMIN")
    with patch.object(
        erp_client,
        "request",
        return_value={"ok": True, "status_code": 201, "data": {"erp_school_id": SCHOOL_ID, "sync_status": "ONBOARDED", "staff_sync": {"inserted": 2}}},
    ) as mock_req:
        resp = client.post(
            f"/api/desktop/erp/platform/schools/{SCHOOL_ID}/onboard",
            json={},
            headers={"X-CSRF-Token": "csrf-g22"},
        )
    assert resp.status_code == 201
    assert mock_req.call_args.args[:2] == ("POST", f"/api/erp/platform/schools/{SCHOOL_ID}/onboard")

    # Non-super-admin roles must be denied 403
    _login_session(client, role="TEACHER_ADMIN")
    assert client.post(f"/api/desktop/erp/platform/schools/{SCHOOL_ID}/onboard", json={}, headers={"X-CSRF-Token": "csrf-g22"}).status_code == 403

    plat_html = open(os.path.join(ROOT_DIR, "desktop_app", "templates", "erp_platform.html"), encoding="utf-8").read()
    assert "plat-onboard-prompt" in plat_html
    assert "onboardSelectedSchool()" in plat_html
    assert "Sync &amp; Onboard School to ERP" in plat_html
    assert "SCHOOL_NOT_ONBOARDED" in plat_html
    assert "SCHOOL_NOT_ON_BOARDED" in plat_html
    assert "Verified ERP Admin:" in plat_html

    # Platform console sidebar displays verified production ERP Super Admin name instead of legacy "(DEV)" label,
    # while leaving legacy attendance routes untouched.
    _login_session(client, role="SUPER_ADMIN")
    with client.session_transaction() as sess:
        sess["school_id"] = None
        sess["admin_jwt"] = "legacy-jwt"
        sess["erp_platform_jwt"] = "plat-jwt"
        sess["erp_platform_exp"] = 9999999999
        sess["erp_platform_identity"] = {
            "user_id": "11111111-1111-4111-8111-111111111111",
            "user_code": "prod_sa",
            "full_name": "Production Super Admin",
            "identity_type": "PLATFORM_SUPER_ADMIN",
            "role": "SUPER_ADMIN",
            "school_id": None,
        }
        sess["admin_user"] = {"username": "admin_dev", "full_name": "System Administrator (DEV)", "role": "SUPER_ADMIN"}

    with patch.object(erp_client, "fetch_readiness", return_value={"reachable": True, "ready": True, "applied_migrations": 21}), \
         patch.object(erp_client, "request", return_value={"ok": False, "status_code": 404, "data": None, "error": {"code": "NOT_FOUND", "message": "not found"}}):
        plat_page = client.get("/erp/platform")
        assert plat_page.status_code == 200
        body = plat_page.get_data(as_text=True)
        assert "Production Super Admin" in body
        assert "PLATFORM SUPER ADMIN" in body
        assert "System Administrator (DEV)" not in body
