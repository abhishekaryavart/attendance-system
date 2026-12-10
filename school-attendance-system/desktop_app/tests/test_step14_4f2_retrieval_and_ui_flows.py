"""Step 14.4F.2 offline JS/UI end-to-end retrieval, PATCH diff, error vs empty, and conversion tests."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import pytest

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from desktop_app.main import app as desktop_app

SCHOOL_ID = "11111111-1111-1111-1111-111111111111"
CSRF_TOKEN = "csrf-test-144f2"


@pytest.fixture()
def client():
    desktop_app.config["TESTING"] = True
    with desktop_app.test_client() as c:
        yield c


def _setup_session(client):
    with client.session_transaction() as sess:
        sess["admin_user"] = "admin@test.local"
        sess["role"] = "TEACHER_ADMIN"
        sess["school_id"] = SCHOOL_ID
        sess["school_name"] = "ES5-1002 Test School"
        sess["admin_jwt"] = "legacy-jwt"
        sess["erp_jwt"] = "erp-jwt"
        sess["erp_exp"] = 9999999999
        sess["_desktop_csrf_token"] = CSRF_TOKEN
        sess["erp_readiness"] = {"reachable": True, "ready": True, "applied_migrations": 19}
        sess["erp_access"] = {
            "erp_subscription": {"is_valid": True, "status": "ACTIVE"},
            "grace_read_only": False,
            "modules": {
                "SCHOOL": {"enabled": True},
                "ACADEMICS": {"enabled": True},
                "ADMISSION": {"enabled": True},
                "STUDENTS": {"enabled": True},
                "FILES": {"enabled": True},
            },
            "features": {},
        }


def test_student_profile_and_application_retrieval_patch_and_error_states_in_js(client):
    node_bin = r"F:\python dsvv\node\node.EXE" if os.path.exists(r"F:\python dsvv\node\node.EXE") else shutil.which("node")
    assert node_bin

    _setup_session(client)
    html = client.get("/erp/students").get_data(as_text=True)
    inline_scripts = re.findall(r"<script(?![^>]*src=)[^>]*>(.*?)</script>", html, re.S)
    assert inline_scripts

    erp_docs_path = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_documents.js")

    harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const elements = {};
function makeEl(id) {
    if (!elements[id]) {
        const classes = new Set();
        elements[id] = {
            id,
            value: '',
            textContent: '',
            innerHTML: '',
            src: '',
            checked: false,
            disabled: false,
            files: [],
            style: {},
            dataset: {},
            classList: {
                add: (c) => classes.add(c),
                remove: (c) => classes.delete(c),
                contains: (c) => classes.has(c),
            },
            scrollIntoView: () => {},
            reset: () => {},
        };
    }
    return elements[id];
}

let apiRouter = async () => { throw new Error('unmocked fetch'); };
const recordedRequests = [];

const sandbox = {
    window: {
        location: { origin: 'http://127.0.0.1:5050' },
        addEventListener: () => {},
        crypto: { randomUUID: () => '11111111-1111-1111-1111-111111111111' },
    },
    document: {
        hidden: false,
        getElementById: (id) => makeEl(id),
        querySelectorAll: () => [],
        createElement: (tag) => makeEl('_dyn_' + tag),
        addEventListener: () => {},
    },
    navigator: {},
    fetch: async (url, opts) => {
        recordedRequests.push({ url, method: (opts && opts.method) || 'GET', body: opts && opts.body });
        return apiRouter(url, opts || {});
    },
    FormData: class FakeFormData { constructor() { this.fields = []; } append(k, v) { this.fields.push([k, v]); } },
    File: class FakeFile { constructor(parts, name, opts) { this.name = name; this.type = (opts && opts.type) || 'image/jpeg'; this.size = 40000; } },
    FileReader: class FakeReader { readAsDataURL() { this.result = 'data:image/jpeg;base64,AA=='; if (this.onload) this.onload(); } },
    URLSearchParams,
    encodeURIComponent,
    console,
    Date,
    Math,
    Object,
    Array,
    Promise,
    Error,
    Number,
    String,
    Boolean,
    JSON,
    Set,
};
sandbox.window.window = sandbox.window;
sandbox.window.document = sandbox.document;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(__ERP_DOCS_PATH__, 'utf8'), sandbox);
vm.runInContext(fs.readFileSync(__INLINE_JS_PATH__, 'utf8') + '; this.stuState = stuState;', sandbox);

function okResp(data, status = 200) {
    return { ok: true, status, json: async () => ({ success: true, data }) };
}
function errResp(msg, status = 500) {
    return { ok: false, status, json: async () => ({ success: false, error: { code: 'ERR', message: msg } }) };
}

(async () => {
    const STU_ID = '77777777-7777-7777-7777-777777777777';
    const APP_ID = '66666666-6666-6666-6666-666666666666';
    const PHOTO_ID = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee';

    // 1. Flat GET /students/<id> response loads complete Student Profile (never blank!)
    apiRouter = async (url, opts) => {
        if (url.startsWith(`/api/desktop/erp/students/${STU_ID}?`) || url === `/api/desktop/erp/students/${STU_ID}`) {
            return okResp({
                id: STU_ID,
                student_code: 'STU-2026-0001',
                admission_no: '00142',
                first_name: 'Aarav',
                last_name: 'Sharma',
                full_name: 'Aarav Sharma',
                mobile: '9876543210',
                status: 'ACTIVE',
                admission_date: '2026-04-02',
                admission_type: 'NEW',
                photo_file_id: PHOTO_ID,
                current_address: { address_line_1: '12 MG Road', address_line_2: 'Block B', city: 'Jaipur', state: 'Rajasthan', pincode: '302001', country: 'India' },
                permanent_address: { address_line_1: '99 Fort', city: 'Udaipur', state: 'Rajasthan', pincode: '313001', country: 'India' },
                current_enrollment: { academic_year_code: '2027-28', class_name: 'Class 2', section_name: 'B', roll_no: '07', enrollment_status: 'ACTIVE' },
            });
        }
        if (url.endsWith('/enrollments')) return okResp({ enrollments: [{ academic_year_code: '2027-28', academic_year_status: 'UPCOMING', class_name: 'Class 2', section_name: 'B', roll_no: '07', enrollment_status: 'ACTIVE' }] });
        if (url.endsWith('/guardians')) return okResp({ guardians: [{ full_name: 'Rajesh Sharma', relationship: 'FATHER', mobile: '9999999999', is_primary_contact: true }] });
        if (url.endsWith('/siblings')) return okResp({ siblings: [] });
        if (url.endsWith('/medical-profile')) return okResp({ medical_profile: { allergies: 'Peanuts' } });
        if (url.endsWith('/documents')) return okResp({ documents: [{ id: PHOTO_ID, category: 'PHOTO', original_filename: 'photo.jpg', file_size_bytes: 42000, owner_entity_type: 'ADMISSION' }] });
        if (url.endsWith('/identifiers')) return okResp({ identifiers: { pen_number_masked: '******1234', apaar_id_masked: '******9999' } });
        if (url.startsWith('/api/desktop/erp/guardians')) return okResp({ guardians: [] });
        return okResp({});
    };

    await sandbox.openStudentProfile(STU_ID);
    assert.strictEqual(makeEl('modal-stu-name').textContent, 'Aarav Sharma');
    assert(makeEl('modal-stu-sub').textContent.includes('00142'));
    assert(makeEl('modal-stu-sub').textContent.includes('Class 2'));
    assert(makeEl('modal-stu-photo').src.includes(`/api/desktop/erp/files/${PHOTO_ID}/download`));
    const bodyHtml = makeEl('modal-stu-body').innerHTML;
    assert(bodyHtml.includes('value="Aarav"'), 'Student first name must populate');
    assert(bodyHtml.includes('value="Block B"'), 'Nested current_address.address_line_2 must populate');
    assert(bodyHtml.includes('value="Udaipur"'), 'Permanent city must populate');
    assert(bodyHtml.includes('photo.jpg'), 'Merged admission photo document must appear in student docs');
    assert(bodyHtml.includes('sp_save_btn'), 'Save Profile button must render on valid load');

    // 2. PATCH diff: changing ONLY mobile sends ONLY { mobile: "9111122222" } — zero blank overwrite!
    // Wire fake form inputs to match loaded values except sp_mobile
    const bundleStu = sandbox.stuState.activeStudentBundle.student;
    makeEl('sp_first').value = bundleStu.first_name;
    makeEl('sp_middle').value = '';
    makeEl('sp_last').value = bundleStu.last_name;
    makeEl('sp_dob').value = '';
    makeEl('sp_gender').value = '';
    makeEl('sp_blood').value = '';
    makeEl('sp_mobile').value = '9111122222'; // ONLY edited field
    makeEl('sp_email').value = '';
    makeEl('sp_nat').value = '';
    makeEl('sp_cat').value = '';
    makeEl('sp_rel').value = '';
    makeEl('sp_id_mark').value = '';
    makeEl('sp_adm_type').value = bundleStu.admission_type;
    makeEl('sp_prev_school').value = '';
    makeEl('sp_prev_saddr').value = '';
    makeEl('sp_prev_cls').value = '';
    makeEl('sp_prev_board').value = '';
    makeEl('sp_tc_no').value = '';
    makeEl('sp_tc_date').value = '';
    makeEl('sp_transport').checked = false;
    makeEl('sp_hostel').checked = false;
    makeEl('sp_same_addr').checked = false;
    makeEl('sp_c_line1').value = '12 MG Road';
    makeEl('sp_c_line2').value = 'Block B';
    makeEl('sp_c_village').value = '';
    makeEl('sp_c_city').value = 'Jaipur';
    makeEl('sp_c_district').value = '';
    makeEl('sp_c_state').value = 'Rajasthan';
    makeEl('sp_c_pin').value = '302001';
    makeEl('sp_c_country').value = 'India';
    makeEl('sp_p_line1').value = '99 Fort';
    makeEl('sp_p_line2').value = '';
    makeEl('sp_p_village').value = '';
    makeEl('sp_p_city').value = 'Udaipur';
    makeEl('sp_p_district').value = '';
    makeEl('sp_p_state').value = 'Rajasthan';
    makeEl('sp_p_pin').value = '313001';
    makeEl('sp_p_country').value = 'India';

    let capturedPatch = null;
    const prevRouter = apiRouter;
    apiRouter = async (url, opts) => {
        if (url === `/api/desktop/erp/students/${STU_ID}` && opts.method === 'PATCH') {
            capturedPatch = JSON.parse(opts.body);
            return okResp({ student: Object.assign({}, bundleStu, capturedPatch) });
        }
        return prevRouter(url, opts);
    };
    await sandbox.saveStudentProfileEdit({ preventDefault: () => {} });
    assert.strictEqual(JSON.stringify(capturedPatch), JSON.stringify({ mobile: '9111122222' }));

    // 3. Primary GET failure must NEVER open an empty editable form
    apiRouter = async () => errResp('Database temporarily unavailable', 503);
    await sandbox.openStudentProfile(STU_ID);
    assert.strictEqual(sandbox.stuState.activeStudentBundle, null);
    assert(makeEl('modal-stu-body').innerHTML.includes('Failed to load student profile'));
    assert(!makeEl('modal-stu-body').innerHTML.includes('sp_save_btn'), 'Must NOT render Save button on retrieval failure');

    // 4. Admission Application modal: Documents API error must NOT display "No admission files uploaded yet."
    apiRouter = async (url) => {
        if (url === `/api/desktop/erp/admissions/applications/${APP_ID}`) {
            return okResp({
                application: {
                    id: APP_ID,
                    application_no: 'APP-2026-0001',
                    admission_status: 'ENROLLED',
                    student_name: 'Aarav Sharma',
                    guardian_name: 'Rajesh',
                    guardian_phone: '9999999999',
                    admission_type: 'NEW',
                    converted_student_id: STU_ID,
                    converted_student_code: 'STU-2026-0001',
                    converted_admission_no: '00142',
                    converted_student_photo_file_id: PHOTO_ID,
                }
            });
        }
        if (url.endsWith('/documents')) return errResp('Module FILES is disabled for this school.', 403);
        if (url.endsWith('/medical-profile')) return okResp({ medical_profile: null });
        return okResp({});
    };
    await sandbox.openApplicationModal(APP_ID);
    const appErrHtml = makeEl('appm-body').innerHTML;
    assert(appErrHtml.includes('Could not load documents: Module FILES is disabled'));
    assert(!appErrHtml.includes('No admission files uploaded yet'), 'API error must NOT show empty state message');
    // Still displays converted_student_photo_file_id if available!
    assert(appErrHtml.includes(`/api/desktop/erp/files/${PHOTO_ID}/download`));

    // 5. Application documents empty vs populated check
    apiRouter = async (url) => {
        if (url === `/api/desktop/erp/admissions/applications/${APP_ID}`) {
            return okResp({
                application: {
                    id: APP_ID,
                    application_no: 'APP-2026-0001',
                    admission_status: 'APPLIED',
                    student_name: 'Aarav Sharma',
                    guardian_name: 'Rajesh',
                    guardian_phone: '9999999999',
                    admission_type: 'NEW',
                }
            });
        }
        if (url.endsWith('/documents')) return okResp({ documents: [] });
        if (url.endsWith('/medical-profile')) return okResp({ medical_profile: null });
        return okResp({});
    };
    await sandbox.openApplicationModal(APP_ID);
    assert(makeEl('appm-body').innerHTML.includes('No admission files uploaded yet'));

    // 6. Direct admission upload failure -> retry without duplicate student creation
    let postAdmissionCount = 0;
    let postPhotoCount = 0;
    apiRouter = async (url, opts) => {
        if (url === '/api/desktop/erp/admissions/applications' && opts.method === 'POST') {
            postAdmissionCount += 1;
            return okResp({ application: { id: APP_ID }, student_id: STU_ID, student_code: 'STU-2026-0001', admission_no: '00142' }, 201);
        }
        if (url === `/api/desktop/erp/students/${STU_ID}/photo` && opts.method === 'POST') {
            postPhotoCount += 1;
            if (postPhotoCount === 1) return errResp('Temporary upload failure', 503);
            return okResp({ document: { id: PHOTO_ID } }, 201);
        }
        return okResp({ students: [], applications: [] });
    };
    makeEl('adm_mode').value = 'DIRECT';
    makeEl('adm_ay').value = '33333333-3333-3333-3333-333333333333';
    makeEl('adm_cls').value = '44444444-4444-4444-4444-444444444444';
    makeEl('adm_type').value = 'NEW';
    makeEl('adm_no').value = '00142';
    makeEl('adm_name').value = 'Aarav Sharma';
    makeEl('adm_gname').value = 'Rajesh';
    makeEl('adm_gphone').value = '9876543210';
    makeEl('adm_same_addr').checked = true;
    sandbox.stuState.admCompressedPhoto = new sandbox.File(['img'], 'cam.jpg', { type: 'image/jpeg' });
    await sandbox.submitAdmission({ preventDefault: () => {} });
    assert.strictEqual(postAdmissionCount, 1);
    assert.strictEqual(postPhotoCount, 1);
    assert(sandbox.stuState.pendingFollowup !== null, 'Followup must stay staged for retry');

    await sandbox.retryPendingFollowups();
    assert.strictEqual(postAdmissionCount, 1, 'Retry MUST NOT duplicate student/application creation');
    assert.strictEqual(postPhotoCount, 2, 'Retry MUST upload pending photo cleanly');
    assert.strictEqual(sandbox.stuState.pendingFollowup, null);

    console.log('STEP_14_4F2_JS_HARNESS_OK');
})().catch((err) => { console.error(err); process.exit(1); });
"""

    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as js_tmp:
        js_tmp.write("\n".join(inline_scripts))
        inline_path = js_tmp.name

    final_harness = (
        harness.replace("__ERP_DOCS_PATH__", json.dumps(erp_docs_path))
        .replace("__INLINE_JS_PATH__", json.dumps(inline_path))
    )
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as run_tmp:
        run_tmp.write(final_harness)
        harness_path = run_tmp.name

    try:
        proc = subprocess.run([node_bin, harness_path], capture_output=True, text=True, timeout=20)
        assert proc.returncode == 0, f"Step 14.4F.2 JS harness failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
        assert "STEP_14_4F2_JS_HARNESS_OK" in proc.stdout
    finally:
        for p in (inline_path, harness_path):
            try:
                os.unlink(p)
            except OSError:
                pass
