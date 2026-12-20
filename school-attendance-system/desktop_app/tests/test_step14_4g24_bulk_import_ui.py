"""Step 14.4G.24 desktop bulk import tests: CSV BOM/multiline, XLSX parsing, 1/10/166 UI workflow & proxy forwarding."""

from __future__ import annotations

import csv
import io
import json
import os
import shutil
import subprocess
import sys
from unittest.mock import patch

import openpyxl
import pytest

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from desktop_app.erp_client import erp_client  # noqa: E402
from desktop_app.main import app as desktop_app  # noqa: E402

SCHOOL_ID = "22222222-2222-2222-2222-222222222222"
BATCH_ID = "55555555-5555-5555-5555-555555555555"

TEMPLATE_COLUMNS = (
    "admission_no", "full_name", "academic_year_code", "class_code", "section_name",
    "roll_no", "date_of_birth", "gender", "guardian_name", "guardian_phone",
    "guardian_relationship", "guardian_email", "mobile", "email", "address",
    "previous_school", "blood_group", "nationality", "category", "religion",
    "identification_mark", "current_address_line_1", "current_address_line_2",
    "current_village_or_locality", "current_city", "current_district", "current_state",
    "current_pincode", "current_country", "same_as_current_address",
    "permanent_address_line_1", "permanent_address_line_2", "permanent_village_or_locality",
    "permanent_city", "permanent_district", "permanent_state", "permanent_pincode",
    "permanent_country", "admission_type", "previous_class", "previous_education_board",
    "previous_school_address", "tc_number", "tc_date", "transport_required",
    "hostel_required", "guardian_occupation", "guardian_alternate_mobile",
    "guardian_is_emergency_contact",
)


def _synth_csv(count: int) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(TEMPLATE_COLUMNS)
    for i in range(1, count + 1):
        row = [""] * len(TEMPLATE_COLUMNS)
        row[0] = f"{i:05d}"  # Leading zero
        row[1] = f"Test Student {i:03d}"
        row[2] = "2026-27"
        row[3] = "CLS-1"
        row[4] = "A"
        row[5] = f"{i:03d}"
        row[6] = "2016-05-14"
        row[7] = "FEMALE" if i % 2 == 0 else "MALE"
        row[8] = f"Test Guardian {i:03d}"
        row[9] = f"98111{i:05d}"
        row[10] = "GUARDIAN"
        row[14] = f"Plot {i}, First Cross,\nDemo Nagar"  # Multiline quoted address
        w.writerow(row)
    return buf.getvalue().encode("utf-8-sig")


def _synth_xlsx(count: int) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(list(TEMPLATE_COLUMNS))
    for i in range(1, count + 1):
        row = [""] * len(TEMPLATE_COLUMNS)
        row[0] = f"{i:05d}"
        row[1] = f"Test Student {i:03d}"
        row[2] = "2026-27"
        row[3] = "CLS-1"
        row[4] = "A"
        row[5] = f"{i:03d}"
        row[8] = f"Test Guardian {i:03d}"
        row[9] = f"98111{i:05d}"
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


@pytest.fixture()
def client():
    desktop_app.config["TESTING"] = True
    with desktop_app.test_client() as c:
        with c.session_transaction() as sess:
            sess["admin_jwt"] = "leg-tok"
            sess["erp_jwt"] = "sch-tok"
            sess["role"] = "TEACHER_ADMIN"
            sess["school_id"] = SCHOOL_ID
            sess["_desktop_csrf_token"] = "csrf-g24"
            sess["admin_user"] = {"username": "ta", "role": "TEACHER_ADMIN", "school_id": SCHOOL_ID}
        yield c


def test_desktop_import_proxies_forward_mapping_and_empty_file_rejected(client):
    ay_id = "66666666-6666-6666-6666-666666666666"
    cls_id = "77777777-7777-7777-7777-777777777777"

    # Empty upload fails with 400
    r_empty = client.post(
        "/api/desktop/erp/students/import/preview",
        data={"file": (io.BytesIO(b""), "empty.csv")},
        headers={"X-CSRF-Token": "csrf-g24"},
        content_type="multipart/form-data",
    )
    assert r_empty.status_code == 400

    # Valid 166-row upload forwards default mapping + file cleanly
    csv_166 = _synth_csv(166)
    with patch.object(
        erp_client,
        "request",
        return_value={
            "ok": True,
            "status_code": 201,
            "data": {
                "batch": {"id": BATCH_ID, "total_rows": 166, "success_rows": 0, "failed_rows": 0, "preview_hash": "abc123hash", "status": "PENDING"},
                "total_rows": 166,
                "valid_rows": 166,
                "invalid_rows": 0,
                "duplicate_rows": 0,
                "failed_rows": 0,
                "preview_hash": "abc123hash",
                "row_errors": [],
            },
        },
    ) as mock_req:
        r_prev = client.post(
            "/api/desktop/erp/students/import/preview",
            data={"default_academic_year_id": ay_id, "default_class_id": cls_id, "file": (io.BytesIO(csv_166), "students_166.csv")},
            headers={"X-CSRF-Token": "csrf-g24"},
            content_type="multipart/form-data",
        )
    assert r_prev.status_code == 201
    assert r_prev.get_json()["data"]["valid_rows"] == 166
    assert mock_req.call_args.kwargs["data"] == {"default_academic_year_id": ay_id, "default_class_id": cls_id}
    assert mock_req.call_args.kwargs["bulk"] is True

    # Execute forwards preview_hash and idempotency_key
    with patch.object(
        erp_client,
        "request",
        return_value={"ok": True, "status_code": 200, "data": {"batch": {"id": BATCH_ID, "success_rows": 166, "failed_rows": 0, "status": "COMPLETED"}}},
    ) as mock_exe:
        r_exe = client.post(
            "/api/desktop/erp/students/import/execute",
            json={"batch_id": BATCH_ID, "preview_hash": "abc123hash", "idempotency_key": "idem-166", "allow_partial": False},
            headers={"X-CSRF-Token": "csrf-g24"},
        )
    assert r_exe.status_code == 200
    assert mock_exe.call_args.kwargs["json_body"]["preview_hash"] == "abc123hash"


def test_desktop_js_parsing_1_10_166_csv_bom_multiline_and_xlsx_ui_flow():
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js runtime unavailable")

    c1_b64 = _synth_csv(1).hex()
    c10_b64 = _synth_csv(10).hex()
    c166_hex = _synth_csv(166).hex()
    x166_hex = _synth_xlsx(166).hex()

    stu_html = open(os.path.join(ROOT_DIR, "desktop_app", "templates", "erp_students.html"), encoding="utf-8").read()
    assert "?format=csv" in stu_html
    assert "?format=xlsx" in stu_html
    js_start = stu_html.index("/* ── 6. Bulk Import")
    js_end = stu_html.index("{% endif %}\n\n/* ── 7. Annual Promotion")
    import_js = stu_html[js_start:js_end]

    script = f"""
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const xlsxSrc = fs.readFileSync(path.join({ROOT_DIR!r}, 'desktop_app/static/js/xlsx.full.min.js'), 'utf8');
const docsSrc = fs.readFileSync(path.join({ROOT_DIR!r}, 'desktop_app/static/js/erp_documents.js'), 'utf8');

const els = {{}};
const makeEl = (id) => {{
    if (!els[id]) els[id] = {{ id, value: '', disabled: false, checked: false, style: {{}}, files: [], textContent: '', innerHTML: '' }};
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
    Set,
    RegExp,
    JSON,
    Error,
    Boolean,
    Uint8Array,
    ArrayBuffer,
    TextEncoder,
    TextDecoder,
    FormData: function() {{ this.entries = {{}}; this.append = (k, v) => {{ this.entries[k] = v; }}; }},
    confirm: () => true,
    stuState: {{ importExecutedBatchIds: {{}}, sessions: [], classes: [] }},
    esc: (v) => String(v == null ? '' : v),
    showStuAlert: () => {{}},
    loadStudentDirectory: () => {{}},
    apiJson: async (url, opts) => {{
        if (url.endsWith('/import/preview')) {{
            return {{
                batch: {{ id: {BATCH_ID!r}, total_rows: 166, success_rows: 0, failed_rows: 0, preview_hash: 'hash-166', status: 'PENDING' }},
                total_rows: 166, valid_rows: 166, invalid_rows: 0, duplicate_rows: 0, failed_rows: 0, preview_hash: 'hash-166', row_errors: []
            }};
        }}
        if (url.endsWith('/import/execute')) {{
            const body = JSON.parse(opts.body);
            if (!body.preview_hash) throw new Error('preview_hash required!');
            sandbox.lastExecuteBody = body;
            return {{ batch: {{ id: body.batch_id, success_rows: 166, failed_rows: 0, status: 'COMPLETED' }} }};
        }}
        return {{}};
    }},
    document: {{ getElementById: (id) => makeEl(id) }},
}};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
sandbox.self = sandbox;
vm.createContext(sandbox);
vm.runInContext(xlsxSrc, sandbox);
vm.runInContext(docsSrc, sandbox);
vm.runInContext({import_js!r}, sandbox);

function makeFakeFile(name, hexStr) {{
    const u8 = Uint8Array.from(Buffer.from(hexStr, 'hex'));
    return {{ name, arrayBuffer: async () => u8.buffer }};
}}

(async () => {{
    // 1. Verify 1, 10, 166 CSV & 166 XLSX client parsing + leading zero & multiline address preservation
    const r1 = await sandbox.window.ErpDocs.parseImportSpreadsheetLocal(makeFakeFile('s1.csv', {c1_b64!r}), ['admission_no', 'full_name', 'guardian_name', 'guardian_phone'], ['pen_number']);
    const r10 = await sandbox.window.ErpDocs.parseImportSpreadsheetLocal(makeFakeFile('s10.csv', {c10_b64!r}), ['admission_no', 'full_name', 'guardian_name', 'guardian_phone'], ['pen_number']);
    const r166c = await sandbox.window.ErpDocs.parseImportSpreadsheetLocal(makeFakeFile('s166.csv', {c166_hex!r}), ['admission_no', 'full_name', 'guardian_name', 'guardian_phone'], ['pen_number']);
    const r166x = await sandbox.window.ErpDocs.parseImportSpreadsheetLocal(makeFakeFile('s166.xlsx', {x166_hex!r}), ['admission_no', 'full_name', 'guardian_name', 'guardian_phone'], ['pen_number']);

    if (!r1.ok || r1.totalRows !== 1) throw new Error('1-row CSV parse failed');
    if (!r10.ok || r10.totalRows !== 10) throw new Error('10-row CSV parse failed');
    if (!r166c.ok || r166c.totalRows !== 166) throw new Error('166-row CSV parse failed: ' + r166c.totalRows);
    if (!r166x.ok || r166x.totalRows !== 166) throw new Error('166-row XLSX parse failed: ' + r166x.totalRows);
    if (r166c.previewObjects[0].admission_no !== '00001') throw new Error('Leading zero stripped in CSV!');
    if (!r166c.previewObjects[0].address.includes('Demo Nagar')) throw new Error('Multiline address damaged in CSV!');

    // 2. Drive complete UI workflow for 166 records
    makeEl('imp_file').files = [makeFakeFile('s166.csv', {c166_hex!r})];
    await sandbox.previewSpreadsheetClient();
    const prevHtml = makeEl('imp-preview-box').innerHTML;
    if (!prevHtml.includes('Total Parsed Records:') || !prevHtml.includes('166') || !prevHtml.includes('00001')) {{
        throw new Error('Client preview did not display 166 records and leading-zero student row');
    }}

    await sandbox.submitImportPreview();
    const dryHtml = makeEl('imp-preview-box').innerHTML;
    if (!dryHtml.includes('VALID ROWS') || !dryHtml.includes('166')) {{
        throw new Error('Server dry-run result still showed 0 instead of 166 valid rows!');
    }}
    if (makeEl('imp_exec_btn').style.display !== 'inline-block' || makeEl('imp_exec_btn').disabled) {{
        throw new Error('Confirm Import button was not enabled after 166 valid rows');
    }}

    await sandbox.executeStudentImport();
    if (!sandbox.lastExecuteBody || sandbox.lastExecuteBody.preview_hash !== 'hash-166') {{
        throw new Error('Execute did not transmit preview_hash');
    }}
    if (!makeEl('imp-preview-box').innerHTML.includes('Imported Students:') || !makeEl('imp-preview-box').innerHTML.includes('166')) {{
        throw new Error('Execute completion UI did not render 166 imported students');
    }}
    console.log('BULK_IMPORT_UI_OK');
}})().catch((e) => {{
    console.error(e);
    process.exit(1);
}});
"""
    proc = subprocess.run([node_bin, "-"], input=script, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    assert "BULK_IMPORT_UI_OK" in proc.stdout


def test_smart_class_mapping_equivalence_create_missing_classes_and_revalidation_js():
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js runtime unavailable")

    stu_html = open(os.path.join(ROOT_DIR, "desktop_app", "templates", "erp_students.html"), encoding="utf-8").read()
    js_start = stu_html.index("/* ── 6. Bulk Import")
    js_end = stu_html.index("{% endif %}\n\n/* ── 7. Annual Promotion")
    import_js = stu_html[js_start:js_end]

    csv_buf = io.StringIO()
    w = csv.writer(csv_buf)
    w.writerow(["admission_no", "full_name", "academic_year_code", "class_code", "guardian_name", "guardian_phone"])
    for idx, cls_val in enumerate(["TWO", "2", "II", "Class 2", "CLS2", "Nursery", "LKG", "UKG", "Montessori Alpha"], start=1):
        w.writerow([f"00{idx:03d}", f"Kid {idx}", "2026-27", cls_val, f"Parent {idx}", f"98111000{idx:02d}"])
    mixed_hex = csv_buf.getvalue().encode("utf-8-sig").hex()

    cls2_id = "11111111-1111-1111-1111-111111111112"
    script = f"""
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const xlsxSrc = fs.readFileSync(path.join({ROOT_DIR!r}, 'desktop_app/static/js/xlsx.full.min.js'), 'utf8');
const docsSrc = fs.readFileSync(path.join({ROOT_DIR!r}, 'desktop_app/static/js/erp_documents.js'), 'utf8');

const els = {{}};
const makeEl = (id) => {{
    if (!els[id]) els[id] = {{ id, value: '', disabled: false, checked: true, style: {{}}, files: [], textContent: '', innerHTML: '' }};
    return els[id];
}};

const createdClasses = [];
const sandbox = {{
    window: {{}},
    console,
    Date, Intl, Math, Number, String, Array, Object, Set, RegExp, JSON, Error, Boolean,
    Uint8Array, ArrayBuffer, TextEncoder, TextDecoder,
    FormData: function() {{ this.entries = {{}}; this.append = (k, v) => {{ this.entries[k] = v; }}; }},
    confirm: () => true,
    CAPS: {{ classes_manage: true, read_only: false }},
    stuState: {{
        importExecutedBatchIds: {{}},
        sessions: [{{ id: 'ay1', year_code: '2026-27', name: '2026-27', status: 'ACTIVE' }}],
        classes: [{{ id: {cls2_id!r}, class_code: 'CLS-2', name: 'Class 2', is_active: true }}],
    }},
    esc: (v) => String(v == null ? '' : v),
    showStuAlert: () => {{}},
    loadStudentDirectory: () => {{}},
    apiJson: async (url, opts) => {{
        if (url === '/api/desktop/erp/academics/classes' && opts && opts.method === 'POST') {{
            const body = JSON.parse(opts.body);
            const newId = 'new-cls-' + (createdClasses.length + 1);
            const rec = {{ id: newId, class_code: body.class_code, name: body.name, numeric_order: body.numeric_order, is_active: true }};
            createdClasses.push(rec);
            return {{ class: rec }};
        }}
        if (url.endsWith('/import/preview')) {{
            sandbox.lastPreviewForm = opts.body.entries;
            const cMap = opts.body.entries.class_mapping_json ? JSON.parse(opts.body.entries.class_mapping_json) : {{}};
            const allMapped = ['TWO', '2', 'II', 'CLASS 2', 'CLS2', 'NURSERY', 'LKG', 'UKG', 'MONTESSORI ALPHA'].every(k => Boolean(cMap[k]));
            return {{
                batch: {{ id: {BATCH_ID!r}, total_rows: 9, success_rows: 0, failed_rows: allMapped ? 0 : 4, preview_hash: 'h-map', status: 'PENDING' }},
                total_rows: 9, valid_rows: allMapped ? 9 : 5, invalid_rows: allMapped ? 0 : 4, duplicate_rows: 0,
                failed_rows: allMapped ? 0 : 4, preview_hash: 'h-map', row_errors: [],
            }};
        }}
        return {{}};
    }},
    document: {{ getElementById: (id) => makeEl(id) }},
}};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
sandbox.self = sandbox;
sandbox.window.showConfirmDialog = async () => true;
vm.createContext(sandbox);
vm.runInContext(xlsxSrc, sandbox);
vm.runInContext(docsSrc, sandbox);
vm.runInContext({import_js!r}, sandbox);

(async () => {{
    const u8 = Uint8Array.from(Buffer.from({mixed_hex!r}, 'hex'));
    makeEl('imp_file').files = [{{ name: 'mixed.csv', arrayBuffer: async () => u8.buffer }}];
    await sandbox.previewSpreadsheetClient(true);

    const mapHtml = makeEl('imp-class-mapping-box').innerHTML;
    if (!mapHtml.includes('Smart Class Mapping (9 Unique Classes)') || !mapHtml.includes('Matched/Mapped: <strong style="color:#166534;">5</strong> · Missing: <strong style="color:#b45309;">4</strong>')) {{
        throw new Error('Unexpected mapping counts: ' + mapHtml.slice(0, 300));
    }}
    // Ensure TWO/2/II/Class 2/CLS2 are mapped cleanly to CLS-2 without creating duplicates
    for (const variant of ['TWO', '2', 'II', 'CLASS 2', 'CLS2']) {{
        if (sandbox.stuState.importClassMapping[variant] !== {cls2_id!r}) {{
            throw new Error('Failed to equate ' + variant + ' to CLS-2');
        }}
    }}

    // Allow admin edit of custom Montessori class code before Create Missing Classes
    const montIdx = sandbox.stuState.importClassAnalysis.findIndex(r => r.source_class === 'Montessori Alpha');
    if (montIdx < 0) throw new Error('Montessori Alpha missing from analysis');
    makeEl('imp_mk_code_' + montIdx).value = 'MONT-A';
    makeEl('imp_mk_name_' + montIdx).value = 'Montessori Alpha';

    await sandbox.createMissingClassesForImport();
    if (createdClasses.length !== 4) throw new Error('Expected 4 newly created classes, got ' + createdClasses.length);
    if (!createdClasses.some(c => c.class_code === 'NUR') || !createdClasses.some(c => c.class_code === 'MONT-A')) {{
        throw new Error('Missing expected created class codes');
    }}
    // Revalidation ran automatically with complete mapping -> 9 valid rows!
    if (!makeEl('imp-preview-box').innerHTML.includes('VALID ROWS') || !makeEl('imp-preview-box').innerHTML.includes('>9<')) {{
        throw new Error('Auto-revalidation did not reflect 9 valid rows after creating missing classes');
    }}
    if (makeEl('imp_exec_btn').style.display !== 'inline-block') {{
        throw new Error('Execute button should be enabled after revalidation succeeds');
    }}
    console.log('SMART_CLASS_MAPPING_OK');
}})().catch((e) => {{
    console.error(e);
    process.exit(1);
}});
"""
    proc = subprocess.run([node_bin, "-"], input=script, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    assert "SMART_CLASS_MAPPING_OK" in proc.stdout
