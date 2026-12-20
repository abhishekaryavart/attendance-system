"""Step 14.4F.3 offline tests: Annual Promotion pagination, Student Profile PDF photo, Document Camera & presets."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from io import BytesIO
from unittest.mock import patch

import pytest

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from desktop_app.erp_client import erp_client
from desktop_app.main import app as desktop_app

SCHOOL_ID = "11111111-1111-1111-1111-111111111111"
APP_ID = "22222222-2222-2222-2222-222222222222"
STU_ID = "33333333-3333-3333-3333-333333333333"
CSRF_TOKEN = "csrf-test-144f3"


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


def test_rendered_document_camera_buttons_and_document_proxy_preserve_category_and_bytes(client):
    _setup_session(client)
    html = client.get("/erp/students").get_data(as_text=True)

    for marker in (
        'id="adm_doc_open_cam_btn"',
        "openStudentCamera('admission_doc', 'DOCUMENT')",
        "openStudentCamera('student_doc', 'DOCUMENT')",
        'id="cam_guide_doc_svg"',
        'id="cam_rotate_btn"',
        "fetchAllPaginated",
        "captureAndCompressDocumentCanvas",
        "PROMOTION_BATCH_LIMIT",
    ):
        assert marker in html, f"Missing Step 14.4F.3 UI marker: {marker}"

    # Verify supporting document JPEG upload forwards exact category & UUID without clipping
    import cv2
    import numpy as np

    doc_img = np.full((1200, 1600, 3), 240, dtype=np.uint8)
    ok, enc = cv2.imencode(".jpg", doc_img, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    assert ok
    doc_bytes = enc.tobytes()

    with patch.object(
        erp_client,
        "request",
        return_value={"ok": True, "status_code": 201, "data": {"document": {"id": "doc-1", "category": "TC"}}},
    ) as req_mock:
        res = client.post(
            f"/api/desktop/erp/students/{STU_ID}/documents",
            data={"file": (BytesIO(doc_bytes), "tc_scan.jpg", "image/jpeg"), "category": "TC"},
            headers={"X-CSRF-Token": CSRF_TOKEN},
            content_type="multipart/form-data",
        )
    assert res.status_code == 201
    assert req_mock.call_args.kwargs["data"]["category"] == "TC"
    assert req_mock.call_args.kwargs["files"]["file"][1] == doc_bytes


def test_js_promotion_pagination_pdf_photo_and_document_camera_workflows(client):
    node_bin = r"F:\python dsvv\node\node.EXE" if os.path.exists(r"F:\python dsvv\node\node.EXE") else shutil.which("node")
    assert node_bin

    _setup_session(client)
    html = client.get("/erp/students").get_data(as_text=True)
    inline_scripts = re.findall(r"<script(?![^>]*src=)[^>]*>(.*?)</script>", html, re.S)
    assert inline_scripts

    erp_docs_path = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_documents.js")
    main_js_path = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "main.js")

    harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const elements = {};
function makeEl(id) {
    if (!elements[id]) {
        const classes = new Set();
        const children = [];
        elements[id] = {
            id,
            value: '',
            textContent: '',
            innerHTML: '',
            src: '',
            srcObject: null,
            checked: false,
            disabled: false,
            files: [],
            style: {},
            dataset: {},
            videoWidth: 1920,
            videoHeight: 1080,
            width: 1920,
            height: 1080,
            children,
            classList: {
                add: (c) => classes.add(c),
                remove: (c) => classes.delete(c),
                contains: (c) => classes.has(c),
            },
            appendChild: (c) => { children.push(c); return c; },
            addEventListener: () => {},
            pause: () => {},
            play: () => {},
            scrollIntoView: () => {},
            setAttribute: () => {},
            getAttribute: () => '',
            querySelectorAll: () => [],
            getContext: () => ({
                save: () => {},
                restore: () => {},
                translate: () => {},
                rotate: () => {},
                fillStyle: '',
                fillRect: () => {},
                drawImage: (...args) => { sandbox.__lastDrawImageArgs = args; },
            }),
            toBlob: (cb, mime, q) => {
                // Simulate realistic size (180-420 KB at legible quality for docs, <= 60 KB for 400x400 photos)
                const isDoc = elements[id].width > 600 || elements[id].height > 600;
                const sz = isDoc ? Math.round(420000 * q) : Math.round(70000 * q);
                cb(new FakeFile([Buffer.alloc(sz, 1)], 'out.jpg', { type: mime }));
            },
        };
    }
    return elements[id];
}

class FakeFile {
    constructor(parts, name, opts) {
        this.parts = parts;
        this.name = name || 'file.jpg';
        this.type = (opts && opts.type) || 'image/jpeg';
        this.size = parts.reduce((acc, p) => acc + (p.length || p.size || 0), 0);
    }
}

class FakeFileReader {
    readAsDataURL(file) {
        this.result = 'data:' + (file.type || 'image/jpeg') + ';base64,ZmFrZWltZw==';
        if (typeof this.onload === 'function') this.onload();
        if (typeof this.onloadend === 'function') this.onloadend();
    }
}

let fetchHandler = async () => ({ ok: true, status: 200, json: async () => ({ success: true, data: {} }) });
let stoppedTracks = 0;
let createdToasts = [];
let nextImgDims = { w: 200, h: 400 };
const pdfImages = [];
const pdfTexts = [];
const pdfSaved = [];

class FakeImage {
    set src(val) {
        this.naturalWidth = nextImgDims.w;
        this.naturalHeight = nextImgDims.h;
        this.width = nextImgDims.w;
        this.height = nextImgDims.h;
        if (typeof this.onload === 'function') this.onload();
    }
}

class FakeJsPDF {
    constructor() {
        this.internal = {
            pageSize: { getWidth: () => 210, getHeight: () => 297 },
            getNumberOfPages: () => 1,
        };
    }
    setFontSize() {}
    setTextColor() {}
    setDrawColor() {}
    setFillColor() {}
    line() {}
    rect() {}
    setPage() {}
    text(txt, x, y) { pdfTexts.push({ txt: String(txt), x, y }); }
    addImage(dataUrl, fmt, x, y, w, h) { pdfImages.push({ dataUrl, fmt, x, y, w, h }); }
    autoTable() {}
    save(name) { pdfSaved.push(name); }
}

const sandbox = {
    window: {
        location: { origin: 'http://127.0.0.1:5050' },
        addEventListener: () => {},
        jspdf: { jsPDF: FakeJsPDF },
        matchMedia: () => ({ matches: false }),
    },
    document: {
        readyState: 'complete',
        hidden: false,
        body: makeEl('__body__'),
        head: makeEl('__head__'),
        getElementById: (id) => makeEl(id),
        querySelector: () => null,
        querySelectorAll: () => [],
        createElement: (tag) => {
            const el = makeEl('_dyn_' + tag + '_' + Math.random());
            if (tag === 'div' && el.className && String(el.className).includes('indicpro-toast')) createdToasts.push(el);
            return el;
        },
        addEventListener: () => {},
    },
    navigator: {
        mediaDevices: {
            getUserMedia: async () => ({
                getTracks: () => [{ stop: () => { stoppedTracks += 1; } }],
            }),
        },
    },
    URL: {
        createObjectURL: () => 'blob:mock-doc-url',
        revokeObjectURL: () => {},
    },
    Image: FakeImage,
    File: FakeFile,
    FileReader: FakeFileReader,
    FormData: class FakeFormData { constructor() { this.fields = []; } append(k, v) { this.fields.push([k, v]); } },
    Headers: Map,
    setTimeout: () => 1,
    clearTimeout: () => {},
    requestAnimationFrame: (fn) => fn(),
    performance: { now: () => 0 },
    fetch: async (url, opts) => fetchHandler(url, opts || {}),
    confirm: () => true,
    alert: () => {},
    URLSearchParams,
    encodeURIComponent,
    console,
    Buffer,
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

// Track toast creations accurately by spying appendChild on container
const origAppend = makeEl('__body__').appendChild;
sandbox.document.createElement = (tag) => {
    const el = makeEl('_dyn_' + tag + '_' + Math.random());
    if (tag === 'div') {
        Object.defineProperty(el, 'className', {
            get: () => el._cn || '',
            set: (v) => {
                el._cn = v;
                if (String(v).includes('indicpro-toast ')) createdToasts.push(el);
            }
        });
    }
    return el;
};

vm.runInContext(fs.readFileSync(__MAIN_JS_PATH__, 'utf8'), sandbox);
vm.runInContext(fs.readFileSync(__ERP_DOCS_PATH__, 'utf8'), sandbox);
vm.runInContext(fs.readFileSync(__INLINE_JS_PATH__, 'utf8') + '; this.stuState = stuState;', sandbox);

(async () => {
    const ErpDocs = sandbox.window.ErpDocs;
    sandbox.stuState.classes = [{ id: 'c1', is_terminal: false }, { id: 'c2', is_terminal: true }];
    makeEl('pro_from_ay').value = 'ay1';
    makeEl('pro_to_ay').value = 'ay2';
    makeEl('pro_from_cls').value = 'c1';

    // 1. Test bounded Promotion Pagination for N = 1, 100, 101, 255 enrollments (never limit > 100, no duplicates!)
    for (const totalN of [1, 100, 101, 255]) {
        const allEnrs = Array.from({ length: totalN }, (_, idx) => ({
            id: `enr-${idx + 1}`,
            class_id: idx % 2 === 0 ? 'c1' : 'c2',
            student_name: `Stu ${idx + 1}`,
            student_code: `STU-${idx + 1}`,
            source_class_code: 'C1',
        }));
        const enrRequests = [];
        const previewBatches = [];

        fetchHandler = async (url, opts) => {
            if (url.startsWith('/api/desktop/erp/enrollments')) {
                const u = new URLSearchParams(url.split('?')[1] || '');
                const lim = Number(u.get('limit'));
                const off = Number(u.get('offset') || 0);
                assert(lim <= 100, `Limit must never exceed 100 (got ${lim})`);
                assert.strictEqual(u.get('academic_year_id'), 'ay1');
                assert.strictEqual(u.get('class_id'), 'c1');
                enrRequests.push({ lim, off });
                const slice = allEnrs.slice(off, off + lim);
                return { ok: true, status: 200, json: async () => ({ success: true, data: { enrollments: slice, limit: lim, offset: off } }) };
            }
            if (url === '/api/desktop/erp/students/promotion/preview') {
                const body = JSON.parse(opts.body);
                assert.strictEqual(body.destination_academic_year_id, 'ay2');
                assert(body.items.length <= 500);
                previewBatches.push(body.items);
                return {
                    ok: true, status: 200,
                    json: async () => ({
                        success: true,
                        data: {
                            preview_token: 'tok-' + previewBatches.length,
                            all_valid: true,
                            items: body.items.map(x => ({
                                source_enrollment_id: x.source_enrollment_id,
                                decision: x.decision,
                                student_name: 'Stu',
                                student_code: 'S',
                                valid: true,
                                errors: [],
                            }))
                        }
                    })
                };
            }
            return { ok: true, status: 200, json: async () => ({ success: true, data: {} }) };
        };

        await sandbox.previewPromotion();
        assert.strictEqual(sandbox.stuState.promoPlan.total_count, totalN);
        const flatIds = previewBatches.flat().map(x => x.source_enrollment_id);
        assert.strictEqual(new Set(flatIds).size, totalN, 'Zero duplicate or missing candidates');
        if (totalN === 255) {
            assert.deepStrictEqual(enrRequests.map(r => r.off), [0, 100, 200]);
        }
    }

    // 2. Test partial batch failure (> 500 candidates) & duplicate toast suppression
    const many550 = Array.from({ length: 550 }, (_, idx) => ({ id: `enr550-${idx}`, class_id: 'c1' }));
    fetchHandler = async (url, opts) => {
        if (url.startsWith('/api/desktop/erp/enrollments')) {
            const u = new URLSearchParams(url.split('?')[1] || '');
            const lim = Number(u.get('limit'));
            const off = Number(u.get('offset') || 0);
            return { ok: true, status: 200, json: async () => ({ success: true, data: { enrollments: many550.slice(off, off + lim) } }) };
        }
        if (url === '/api/desktop/erp/students/promotion/preview') {
            const b = JSON.parse(opts.body);
            return { ok: true, status: 200, json: async () => ({ success: true, data: { preview_token: 't-' + b.items.length, all_valid: true, items: b.items.map(i => ({ ...i, valid: true })) } }) };
        }
        if (url === '/api/desktop/erp/students/promotion/execute') {
            const b = JSON.parse(opts.body);
            if (b.preview_token === 't-50') {
                return { ok: false, status: 409, json: async () => ({ success: false, error: { message: 'Second batch conflict' } }) };
            }
            return { ok: true, status: 200, json: async () => ({ success: true, data: { promoted: b.items.length } }) };
        }
        return { ok: true, status: 200, json: async () => ({ success: true, data: {} }) };
    };
    await sandbox.previewPromotion();
    assert.strictEqual(sandbox.stuState.promoPlan.batches.length, 2);
    await sandbox.executePromotion();
    assert(makeEl('stu-alert').textContent.includes('Partial promotion failure after 500 students succeeded'));

    // Duplicate toast suppression check
    createdToasts = [];
    sandbox.window.showToast('Same error', 'error');
    sandbox.window.showToast('Same error', 'error');
    assert.strictEqual(createdToasts.length, 1, 'Duplicate identical error toast within 1s must be suppressed');

    // 3. Test Student Profile PDF photograph embedding (aspect preserved, missing & failed cases)
    const PHOTO_UUID = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee';
    const LOGO_UUID = '11111111-2222-3333-4444-555555555555';
    nextImgDims = { w: 200, h: 400 }; // Tall photo (1:2) inside 28x32 frame -> must NOT stretch!
    fetchHandler = async (url) => {
        if (url === '/api/desktop/erp/school/settings') {
            return { ok: true, status: 200, json: async () => ({ data: { settings: { school_name: 'IndicPro Public School', udise_code: 'UDISE123', address_display: 'Jaipur' } } }) };
        }
        if (url === '/api/desktop/erp/school/settings/report-branding') {
            return { ok: true, status: 200, json: async () => ({ data: { report_branding: { show_logo: true, logo_download_url: `/api/erp/files/${LOGO_UUID}/download` } } }) };
        }
        if (url === `/api/desktop/erp/files/${LOGO_UUID}/download` || url === `/api/desktop/erp/files/${PHOTO_UUID}/download`) {
            return { ok: true, status: 200, blob: async () => new FakeFile([Buffer.from('img')], 'p.jpg', { type: 'image/jpeg' }) };
        }
        return { ok: false, status: 404, json: async () => ({}) };
    };
    pdfImages.length = 0; pdfTexts.length = 0; pdfSaved.length = 0;
    const okPdfRes = await ErpDocs.exportStudentProfilePDF({
        student: {
            student_code: 'STU-1', admission_no: '00142', full_name: 'Aarav Sharma',
            photo_file_id: PHOTO_UUID,
            photo_download_url: `/api/erp/files/${PHOTO_UUID}/download`,
            current_enrollment: { class_name: 'Class 2', section_name: 'B', roll_no: '07', academic_year_code: '2026-27' },
        },
        guardians: [{ full_name: 'Rajesh', relationship: 'FATHER', mobile: '9876543210' }],
    });
    assert.strictEqual(okPdfRes.photoEmbedded, true);
    assert.strictEqual(okPdfRes.photoWarning, null);
    assert.strictEqual(pdfImages.length, 2, 'Should embed school logo AND student photo');
    const embeddedStuImg = pdfImages[1];
    assert(Math.abs((embeddedStuImg.w / embeddedStuImg.h) - 0.5) < 0.02, 'PDF photo aspect ratio 200:400 must be preserved without stretching');

    // Failed image download -> explicit warning & never silently omitted
    fetchHandler = async (url) => {
        if (url.includes(PHOTO_UUID)) return { ok: false, status: 403, blob: async () => null };
        return { ok: true, status: 200, json: async () => ({ data: {} }) };
    };
    pdfImages.length = 0; pdfTexts.length = 0;
    const failPdfRes = await ErpDocs.exportStudentProfilePDF({
        student: { student_code: 'STU-1', full_name: 'Aarav', photo_file_id: PHOTO_UUID },
    });
    assert.strictEqual(failPdfRes.photoEmbedded, false);
    assert(failPdfRes.photoWarning && failPdfRes.photoWarning.includes('HTTP 403'));
    assert(pdfTexts.some(t => t.txt.includes('Warning: HTTP 403')));

    // Missing photo -> graceful placeholder without error
    const noPhotoRes = await ErpDocs.exportStudentProfilePDF({ student: { student_code: 'STU-2', full_name: 'No Photo Kid' } });
    assert.strictEqual(noPhotoRes.photoEmbedded, false);
    assert.strictEqual(noPhotoRes.photoWarning, null);

    // 4. Test Document Camera (rectangular guide, full doc dimensions 1800px, rotation 90°, zero premature upload, track release)
    const d0 = ErpDocs.computeFullDocumentDimensions(1920, 1080, 1800, 0);
    assert.deepEqual(d0, { width: 1800, height: 1013, effW: 1920, effH: 1080, rotationDeg: 0 });
    const d90 = ErpDocs.computeFullDocumentDimensions(1920, 1080, 1800, 90);
    assert.deepEqual(d90, { width: 1013, height: 1800, effW: 1080, effH: 1920, rotationDeg: 90 });

    let postCalls = [];
    fetchHandler = async (url, opts) => {
        if (opts && opts.method === 'POST') postCalls.push({ url, body: opts.body });
        if (url.includes('/students/stu-uuid-1') && (!opts || !opts.method || opts.method === 'GET')) {
            return { ok: true, status: 200, json: async () => ({ success: true, data: { id: 'stu-uuid-1', student_code: 'S1', full_name: 'Student', enrollments: [], documents: [{ id: 'doc-1', category: 'TC', original_filename: 'document_scan.jpg', file_size_bytes: 200000 }] } }) };
        }
        return { ok: true, status: 201, json: async () => ({ success: true, data: {} }) };
    };

    sandbox.stuState.activeStudentBundle = { student: { id: 'stu-uuid-1' } };
    makeEl('sp_doc_cat').value = 'TC';
    await sandbox.openStudentCamera('student_doc', 'DOCUMENT');
    assert.strictEqual(sandbox.stuState.cameraMode, 'DOCUMENT');
    assert.strictEqual(makeEl('cam_guide_doc_svg').style.display, 'block');
    assert.strictEqual(makeEl('cam_guide_photo_svg').style.display, 'none');

    await sandbox.captureStudentCameraPhoto();
    assert.strictEqual(makeEl('cam_rotate_btn').style.display, 'inline-block');
    assert(sandbox.stuState.cameraCapturedFile.size >= 150 * 1024 && sandbox.stuState.cameraCapturedFile.size <= 500 * 1024);

    await sandbox.rotateStudentCameraPhoto();
    assert.strictEqual(sandbox.stuState.cameraRotationDeg, 90);
    assert(makeEl('cam-meta').textContent.includes('1013×1800'));
    assert.strictEqual(postCalls.length, 0, 'Must NOT upload temporary document frames during capture/rotate');

    const stopsBeforeConfirm = stoppedTracks;
    sandbox.confirmStudentCameraPhoto();
    assert.strictEqual(stoppedTracks, stopsBeforeConfirm + 1, 'Camera track must release immediately after Use Document');
    assert(sandbox.stuState.spStagedDocFile instanceof FakeFile);
    assert.strictEqual(makeEl('sp_doc_preview_wrap').style.display, 'flex');
    assert.strictEqual(postCalls.length, 0, 'Upload happens only after clicking Save / Upload Doc');

    // Explicit Save Document uploads once with category TC to correct student UUID & reloads persisted profile
    await sandbox.uploadActiveStudentDoc();
    assert.strictEqual(postCalls.length, 1);
    assert.strictEqual(postCalls[0].url, '/api/desktop/erp/students/stu-uuid-1/documents');

    console.log('STEP_14_4F3_JS_HARNESS_OK');
})().catch((err) => { console.error(err); process.exit(1); });
"""

    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as js_tmp:
        js_tmp.write("\n".join(inline_scripts))
        inline_path = js_tmp.name

    final_harness = (
        harness.replace("__MAIN_JS_PATH__", json.dumps(main_js_path))
        .replace("__ERP_DOCS_PATH__", json.dumps(erp_docs_path))
        .replace("__INLINE_JS_PATH__", json.dumps(inline_path))
    )
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as run_tmp:
        run_tmp.write(final_harness)
        harness_path = run_tmp.name

    try:
        proc = subprocess.run([node_bin, harness_path], capture_output=True, text=True, timeout=20)
        assert proc.returncode == 0, f"Step 14.4F.3 JS harness failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
        assert "STEP_14_4F3_JS_HARNESS_OK" in proc.stdout
    finally:
        for p in (inline_path, harness_path):
            try:
                os.unlink(p)
            except OSError:
                pass
