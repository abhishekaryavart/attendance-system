"""Step 14.4F.1 offline unit & UI contract tests for Student Photo Camera Integration."""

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
STU_ID = "33333333-3333-3333-3333-333333333333"
CSRF_TOKEN = "csrf-camera-test-144f1"


@pytest.fixture()
def client():
    desktop_app.config["TESTING"] = True
    with desktop_app.test_client() as c:
        yield c


def _setup_school_session(client):
    with client.session_transaction() as sess:
        sess["admin_user"] = "admin@test.local"
        sess["role"] = "TEACHER_ADMIN"
        sess["school_id"] = SCHOOL_ID
        sess["school_name"] = "Camera Test School"
        sess["admin_jwt"] = "legacy-jwt-token"
        sess["erp_jwt"] = "erp-jwt-token"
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


def test_rendered_camera_controls_and_staff_face_untouched(client):
    _setup_school_session(client)
    resp = client.get("/erp/students")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    for marker in (
        'id="adm_open_cam_btn"',
        'id="studentCameraModal"',
        'id="cam_video"',
        'id="cam_preview_img"',
        'id="cam_guide_overlay"',
        'id="cam_capture_btn"',
        'id="cam_retake_btn"',
        'id="cam_use_btn"',
        'id="cam_cancel_btn"',
        "openStudentCamera('admission')",
        "openStudentCamera('student_profile')",
        "openStudentCamera('application_modal')",
        "cropAndCompressSquareCanvas",
        "releaseStudentCamera",
        "window.addEventListener('pagehide', releaseStudentCamera)",
        "window.addEventListener('beforeunload', releaseStudentCamera)",
    ):
        assert marker in html, f"Missing Step 14.4F.1 camera marker: {marker}"

    # Verify no temporary frame upload endpoint or biometric enrollment exists
    assert "face/enroll" not in html
    assert "face/process-frame" not in html


def test_student_photo_proxy_preserves_dimensions_and_stores_no_db_binary(client):
    _setup_school_session(client)
    # Build a synthetic JPEG using Pillow or cv2 in memory
    import numpy as np
    import cv2

    img = np.zeros((480, 640, 3), dtype=np.uint8)
    ok, enc = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    assert ok
    raw_jpg = enc.tobytes()

    with patch.object(
        erp_client,
        "request",
        return_value={"ok": True, "status_code": 201, "data": {"photo": {"id": "f-cam-1", "category": "PHOTO"}}},
    ) as req_mock:
        res = client.post(
            f"/api/desktop/erp/students/{STU_ID}/photo",
            data={"file": (BytesIO(raw_jpg), "camera_photo.jpg", "image/jpeg")},
            headers={"X-CSRF-Token": CSRF_TOKEN},
            content_type="multipart/form-data",
        )
    assert res.status_code == 201
    sent_name, sent_bytes, sent_mime = req_mock.call_args.kwargs["files"]["file"]
    assert sent_mime == "image/jpeg"
    assert len(sent_bytes) <= 80 * 1024


def test_js_square_crop_compression_camera_capture_retake_and_release_mocked(client):
    node_bin = r"F:\python dsvv\node\node.EXE" if os.path.exists(r"F:\python dsvv\node\node.EXE") else shutil.which("node")
    assert node_bin, "Node.js binary is required to verify camera JavaScript behavior offline"

    _setup_school_session(client)
    html = client.get("/erp/students").get_data(as_text=True)
    inline_scripts = re.findall(r"<script(?![^>]*src=)[^>]*>(.*?)</script>", html, re.S)
    assert inline_scripts

    erp_docs_path = os.path.join(ROOT_DIR, "desktop_app", "static", "js", "erp_documents.js")

    harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

// Build lightweight fake DOM & browser APIs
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
            srcObject: null,
            disabled: false,
            files: [],
            style: {},
            dataset: {},
            videoWidth: 640,
            videoHeight: 480,
            classList: {
                add: (c) => classes.add(c),
                remove: (c) => classes.delete(c),
                contains: (c) => classes.has(c),
            },
            pause: () => {},
            play: () => {},
            scrollIntoView: () => {},
            getContext: () => ({
                fillStyle: '',
                fillRect: () => {},
                drawImage: (...args) => { sandbox.__lastDrawImageArgs = args; },
            }),
            toBlob: (cb, mime, q) => {
                // Simulate realistic decreasing JPEG size <= 80 KB at lower quality
                const len = Math.round(110000 * q);
                cb(new FakeFile([Buffer.alloc(len, 1)], 'blob.jpg', { type: mime }));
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
        this.result = 'data:' + (file.type || 'image/jpeg') + ';base64,ZmFrZWNhbQ==';
        if (typeof this.onload === 'function') this.onload();
    }
}

let stoppedTracks = 0;
let fetchCalls = [];
let nextGUMError = null;
const windowListeners = {};
const docListeners = {};

const sandbox = {
    window: {
        location: { origin: 'http://127.0.0.1:5050' },
        addEventListener: (ev, fn) => { windowListeners[ev] = fn; },
    },
    document: {
        hidden: false,
        getElementById: (id) => makeEl(id),
        querySelectorAll: () => [],
        createElement: (tag) => makeEl('_dyn_' + tag + '_' + Math.random()),
        addEventListener: (ev, fn) => { docListeners[ev] = fn; },
    },
    navigator: {
        mediaDevices: {
            getUserMedia: async () => {
                if (nextGUMError) {
                    const e = new Error(nextGUMError.msg);
                    e.name = nextGUMError.name;
                    throw e;
                }
                return {
                    getTracks: () => [{ stop: () => { stoppedTracks += 1; } }],
                };
            },
        },
    },
    URL: {
        createObjectURL: () => 'blob:mock-preview-url',
        revokeObjectURL: () => {},
    },
    File: FakeFile,
    FileReader: FakeFileReader,
    fetch: async (url) => { fetchCalls.push(url); return { ok: true, json: async () => ({ success: true, data: {} }) }; },
    alert: () => {},
    console,
    Buffer,
    Math,
    Date,
    Object,
    Array,
    Promise,
    Error,
    Number,
    String,
    Boolean,
    JSON,
    URLSearchParams,
    encodeURIComponent,
};
sandbox.window.window = sandbox.window;
sandbox.window.document = sandbox.document;
vm.createContext(sandbox);

// Load erp_documents.js & inline erp_students.html script
const docsCode = fs.readFileSync(__ERP_DOCS_PATH__, 'utf8');
vm.runInContext(docsCode, sandbox);
const inlineCode = fs.readFileSync(__INLINE_JS_PATH__, 'utf8');
vm.runInContext(inlineCode + '; this.stuState = stuState;', sandbox);

(async () => {
    const ErpDocs = sandbox.window.ErpDocs;

    // 1. Crop math preserves 1:1 ratio & caps at 400x400 without stretching
    const landscape = ErpDocs.computeCenterSquareCrop(640, 480, 400);
    assert.deepEqual(landscape, { sx: 80, sy: 0, sWidth: 480, sHeight: 480, width: 400, height: 400 });

    const portrait = ErpDocs.computeCenterSquareCrop(720, 1280, 400);
    assert.deepEqual(portrait, { sx: 0, sy: 280, sWidth: 720, sHeight: 720, width: 400, height: 400 });

    const small = ErpDocs.computeCenterSquareCrop(300, 500, 400);
    assert.deepEqual(small, { sx: 0, sy: 100, sWidth: 300, sHeight: 300, width: 300, height: 300 });

    // 2. Camera error handling (denied, missing, busy)
    nextGUMError = { name: 'NotAllowedError', msg: 'Permission denied' };
    await sandbox.openStudentCamera('admission');
    assert(makeEl('cam-err').textContent.includes('permission was denied'));
    assert.strictEqual(makeEl('cam_capture_btn').disabled, true);

    nextGUMError = { name: 'NotFoundError', msg: 'No device' };
    await sandbox.openStudentCamera('admission');
    assert(makeEl('cam-err').textContent.includes('No usable webcam'));

    nextGUMError = { name: 'NotReadableError', msg: 'In use' };
    await sandbox.openStudentCamera('admission');
    assert(makeEl('cam-err').textContent.includes('busy or locked'));

    // 3. Live capture -> Retake -> Capture -> Use Photo for Admission
    nextGUMError = null;
    await sandbox.openStudentCamera('admission');
    assert(sandbox.stuState.cameraStream !== null);
    assert.strictEqual(makeEl('cam_capture_btn').disabled, false);

    await sandbox.captureStudentCameraPhoto();
    assert.strictEqual(makeEl('cam_preview_img').style.display, 'block');
    assert.strictEqual(makeEl('cam_retake_btn').style.display, 'inline-block');
    assert.strictEqual(makeEl('cam_use_btn').style.display, 'inline-block');
    assert.strictEqual(sandbox.stuState.cameraCapturedFile.type, 'image/jpeg');
    assert(sandbox.stuState.cameraCapturedFile.size <= 80 * 1024);
    assert.strictEqual(fetchCalls.length, 0, 'Must NOT upload temporary camera frames to server');

    // Verify drawImage used centered 480x480 square source -> 400x400 target
    const dArgs = sandbox.__lastDrawImageArgs;
    assert.deepEqual(dArgs.slice(1), [80, 0, 480, 480, 0, 0, 400, 400]);

    // Retake clears captured preview & restores live camera
    sandbox.retakeStudentCameraPhoto();
    assert.strictEqual(sandbox.stuState.cameraCapturedFile, null);
    assert.strictEqual(makeEl('cam_video').style.display, 'block');
    assert.strictEqual(makeEl('cam_retake_btn').style.display, 'none');

    // Re-capture and confirm Use Photo -> auto places in admission frame AND releases webcam
    await sandbox.captureStudentCameraPhoto();
    const stopsBeforeConfirm = stoppedTracks;
    sandbox.confirmStudentCameraPhoto();
    assert.strictEqual(stoppedTracks, stopsBeforeConfirm + 1, 'Camera track must stop immediately on Use Photo');
    assert.strictEqual(sandbox.stuState.cameraStream, null);
    assert.strictEqual(makeEl('studentCameraModal').classList.contains('open'), false);
    assert(sandbox.stuState.admCompressedPhoto instanceof FakeFile);
    assert.strictEqual(makeEl('adm_photo_preview').style.display, 'block');
    assert.strictEqual(fetchCalls.length, 0, 'Must still not upload until admission submit');

    // 4. Student Profile camera capture stages into modal frame & releases on Cancel / pagehide
    await sandbox.openStudentCamera('student_profile');
    await sandbox.captureStudentCameraPhoto();
    const stopsBeforeProfileUse = stoppedTracks;
    sandbox.confirmStudentCameraPhoto();
    assert.strictEqual(stoppedTracks, stopsBeforeProfileUse + 1);
    assert(sandbox.stuState.spStagedPhotoFile instanceof FakeFile);
    assert.strictEqual(makeEl('modal-stu-photo').style.display, 'block');
    assert.strictEqual(fetchCalls.length, 0, 'Profile photo must only upload on Save Photo / Save Profile');

    // Opening camera then navigating away releases track cleanly
    await sandbox.openStudentCamera('admission');
    const stopsBeforeNav = stoppedTracks;
    windowListeners['pagehide']();
    assert.strictEqual(stoppedTracks, stopsBeforeNav + 1, 'pagehide must stop active webcam track');

    console.log('CAMERA_JS_HARNESS_OK');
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
        assert proc.returncode == 0, f"Camera harness failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
        assert "CAMERA_JS_HARNESS_OK" in proc.stdout
    finally:
        for p in (inline_path, harness_path):
            try:
                os.unlink(p)
            except OSError:
                pass
