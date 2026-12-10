# IndicPro ERP — Step 14.4F.1: Student Photo Camera Integration Report

## 1. Summary of Changes

Implemented desktop webcam passport photo capture inside the existing Admission and Student Profile workflows using HTML5 `navigator.mediaDevices.getUserMedia` + Canvas cropping/compression, matching the existing WebView2 camera architecture used by staff attendance while keeping staff Face Attendance untouched.

### Modified / Added Files

- [erp_documents.js](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/static/js/erp_documents.js)
  - Added `ErpDocs.computeCenterSquareCrop(srcW, srcH, maxDim)` (centered 1:1 crop preserving aspect ratio with no stretching or upscaling).
  - Added `ErpDocs.cropAndCompressSquareCanvas(source, options)` supporting live `<video>` frames and uploaded `File` images, cropping center square, capping dimensions at `400×400` px, and compressing JPEG iteratively toward `30–80 KB`.
- [erp_students.html](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/templates/erp_students.html)
  - Added **Open Camera** (`adm_open_cam_btn`, `ea_open_cam_btn`, `sp_open_cam_btn`) beside the existing Upload Photo controls in New/Direct Admission, Application Detail/Edit Modal, and Student Profile View/Edit Modal.
  - Added reusable **Student Passport Photo Camera** modal (`#studentCameraModal`) with live square viewport (`object-fit: cover`), passport head-and-shoulders alignment overlay (`#cam_guide_overlay`), **Capture Photo**, **Retake**, **Use Photo**, and **Cancel** controls.
  - Placed captured photos automatically into the target photo frame (`#adm_photo_preview`, `#ea_photo_preview`, `#modal-stu-photo`) without stretching and without uploading temporary frames to the server.
  - Preserved upload/save deferral until official Admission Submit / Direct Admit, Application Save / Upload Photo, or Student Profile Save / Save Photo, keeping retry-without-duplicate-student intact.
  - Added immediate webcam track release (`releaseStudentCamera()`) upon **Use Photo**, **Cancel**, modal close, tab switch, `Escape`, `visibilitychange`, `pagehide`, and `beforeunload`, plus clean error messages for permission denied (`NotAllowedError`), missing camera (`NotFoundError`), hardware conflicts (`NotReadableError`), and missing APIs.
- [test_step14_4f1_student_camera.py](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/tests/test_step14_4f1_student_camera.py)
  - Added offline Flask + Node.js VM DOM/Canvas/camera harness tests verifying square crop math, error handling, capture -> retake -> use-photo flow, zero temporary uploads, camera stream track release, proxy upload compression, and exclusion of biometric enrollment endpoints.

---

## 2. Storage, Security, and Architecture Guarantees

- **Desktop-Only Image Processing:** Cropping, resizing (`<= 400×400` px), and JPEG compression happen in browser/WebView2 Canvas and existing desktop `optimize_student_photo` before upload.
- **No Database Binaries / No Embeddings:** Uses existing `POST /api/desktop/erp/students/<id>/photo` and `POST /api/desktop/erp/admissions/applications/<id>/documents` (`category=PHOTO`), storing private files under school-scoped local storage and saving only `file_id` / metadata in PostgreSQL `files` and `students.photo_file_id`. No student biometric enrollment or face embeddings were introduced.
- **Staff Face Attendance Preserved:** `face.html`, `face_engine.py`, `teachers.html`, and staff attendance routes remain untouched, and student webcam tracks are released immediately so they never lock staff attendance webcams.

---

## 3. Verification Results (Offline / Mocked vs Physical Webcam)

| Check | Scope / Environment | Result |
|---|---|---|
| `compileall -q erp_backend\app desktop_app\erp_client.py desktop_app\erp_routes.py desktop_app\image_utils.py` | Local Python 3.14 | **PASS** (exit 0) |
| `node --check desktop_app\static\js\erp_documents.js` | Local Node.js | **PASS** (exit 0) |
| `.venv312\Scripts\python.exe -m pytest --noconftest -p no:cacheprovider desktop_app\tests\test_step14_4f1_student_camera.py desktop_app\tests\test_step14_4f_admission_student_ui.py desktop_app\tests\test_step14_4d_permission_and_subscription_parity.py desktop_app\tests\test_step14_4a_platform_and_sidebar.py -v` | Mocked `getUserMedia`, Canvas `drawImage`/`toBlob`, Flask test client & `erp_client` proxy | **13 PASSED, 0 FAILED** |
| `erp_backend\.venv\Scripts\python.exe -m pytest -p no:cacheprovider erp_backend\tests\test_step14_4f_admission_student_contracts.py -v` | Mocked backend DB/repos | **5 PASSED, 0 FAILED** |
| `erp_backend\.pytest_cache\v\cache\lastfailed` count | Preserved cache state | **29 preserved** |

### Deferred Physical Webcam & Live Staging Validation

The following end-to-end checks require interactive execution in the Windows WebView2 desktop runtime against a physical webcam and live staging server (`ES5-1002`), and remain **PENDING MANUAL VERIFICATION**:
1. Physical webcam permission prompt, live preview alignment, capture, retake, cancel, and LED turn-off release inside Windows WebView2.
2. Live Direct Admission, Application Admission -> Conversion, and Student Profile photo replacement persistence + reopening student profile + printing/downloading ID/Admit card/profile PDFs against the staging PostgreSQL/API server.
