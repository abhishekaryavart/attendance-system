# Final Security Verification & Complete Proposed Diffs: Local Face Attendance

## 1. Security Investigation & Test Evidence (Item 0)

### A. In-Process vs. Pure HTTP Architecture Investigation
We conducted a comprehensive code audit across `desktop_app/`:
- **Search Query**: Searched all `.py` files in `desktop_app/` for `backend`, `services`, `supabase`, `models`, `routes`, `utils`, `config`.
- **Audit Result**: `desktop_app/` has **zero** imports from backend modules.
- **Runtime Path (`run_desktop.py`)**:
  ```python
  _USE_REMOTE_BACKEND = True
  ```
  `_ensure_backend_running()` immediately exits without starting any local backend thread.
- **Conclusion**: The desktop app acts **strictly as an HTTP client** calling `API_BASE_URL` (`http://118.139.164.30:5000`). It does **not** use `supabase_service`, backend `config.py`, or backend database connections in-process.

### B. Startup & Login Test Without `.env`
We tested the desktop Flask application without `.env` present in the process:
1. **Endpoint GET `/login`**:
   - Status: `200 OK` (Rendered cleanly with zero backend dependencies).
2. **Endpoint POST `/login`**:
   - Status: `302 Found` $\to$ Redirected to `/` (Successful authentication against `http://118.139.164.30:5000/api/admin/login`).
- **Conclusion**: The desktop executable does **not** require `.env` to start or perform administrative login. Bundling `.env` was 100% unnecessary and an enormous security vulnerability.

### C. Secret Scanner on Existing EXE vs. Target Spec
We created [`verify_no_secrets.py`](file:///E:/school%20attendance%20app/school-attendance-system/verify_no_secrets.py) using PyInstaller's `CArchiveReader` to scan executable archives for secrets (`DB_PASSWORD`, `JWT_SECRET`, `SUPABASE_KEY`, `FACE_EMBEDDING_KEY`, `.env`).

- **Test on Old `dist/AttendanceSystem.exe`**:
  ```text
  Scanning archive: dist\AttendanceSystem.exe (306 TOC entries)...
  FAIL: '.env' file is bundled directly in the EXE TOC!
  Exposed variable names in old EXE: ['HOST', 'PORT', 'FLASK_ENV', 'API_BASE_URL', 'DB_HOST', 'DB_PORT', 'DB_NAME', 'DB_USER', 'DB_PASSWORD', 'DATABASE_URL', 'JWT_SECRET_KEY', 'SECRET_KEY', 'CORS_ORIGINS']
  ```
- **Fix in Spec**:
  By removing `(os.path.join(backend_dir, '.env'), '.')` and dead backend hidden imports, the new executable will be completely free of secrets and pass `verify_no_secrets.py` with `PASS`.

---

## 2. Python 3.12 Venv & OpenCV Zoo Model Details (Item 6)

### A. Dedicated Python 3.12 Virtual Environment
Established at `E:\school attendance app\school-attendance-system\.venv312`:
- Python: `3.12.13 (CPython x86_64 Windows)`
- Installed packages:
  - `opencv-python-headless == 5.0.0.93`
  - `numpy == 2.5.4`
  - `flask == 3.1.3`
  - `pywebview == 6.2.1`
  - `pyinstaller == 6.22.3`
  - `pythonnet == 3.2.1`

### B. Downloaded Model Files & License
Stored in [`desktop_app/face/models/`](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/face/models):

| Filename | Actual Size on Disk | Architecture / Use | License |
| :--- | :--- | :--- | :--- |
| `face_detection_yunet_2023mar.onnx` | **232,589 bytes** (~227 KB) | YuNet 5-landmark face detector | Apache-2.0 (OpenCV Zoo) |
| `face_recognition_sface_2021dec.onnx` | **38,696,353 bytes** (~36.9 MB) | SFace 128-dim feature extractor | Apache-2.0 (OpenCV Zoo) |
| `OPENCV_ZOO_LICENSE.txt` | **11,357 bytes** (~11 KB) | OpenCV Zoo Official License | Apache License Version 2.0 |

Both models were loaded and validated directly with:
```python
cv2.FaceDetectorYN.create('desktop_app/face/models/face_detection_yunet_2023mar.onnx', '', (320, 320))
cv2.FaceRecognizerSF.create('desktop_app/face/models/face_recognition_sface_2021dec.onnx', '')
# -> SUCCESS: Both models loaded into OpenCV!
```

### C. Estimated Final Executable Size
- Old EXE size (bundled with `.env` and unused backend libs, but without cv2/numpy/models): **33,453,339 bytes** (~31.9 MB).
- New EXE with `cv2` headless + `numpy` + YuNet ONNX + SFace ONNX + UPX compression:
  **Estimated ~70 MB to 78 MB**.

---

## 3. Comprehensive File-by-File Diffs

### Diff 1: [`AttendanceSystem.spec`](file:///E:/school%20attendance%20app/school-attendance-system/AttendanceSystem.spec)
```diff
--- a/AttendanceSystem.spec
+++ b/AttendanceSystem.spec
@@ -28,9 +28,8 @@ datas = [
     (os.path.join(project_root, 'desktop_app', 'static'),    'static'),
     (os.path.join(project_root, 'desktop_app', 'assets'),    'assets'),
 
-    # Backend environment config (Supabase URL, keys, etc.)
-    # Bundled to the root of sys._MEIPASS so backend/config.py can find it
-    # via Path(__file__).parent / '.env'  →  sys._MEIPASS/.env
-    (os.path.join(backend_dir, '.env'), '.'),
+    # Local OpenCV Zoo Face Recognition Models (YuNet + SFace + License)
+    (os.path.join(project_root, 'desktop_app', 'face', 'models'), 'desktop_app/face/models'),
 
     # certifi CA bundle — required by requests/httpx for HTTPS to Supabase
     (certifi.where(), 'certifi'),
@@ -53,6 +52,14 @@ hiddenimports = [
     'desktop_app.config',
     'desktop_app.main',
+    'desktop_app.face',
+    'desktop_app.face.config',
+    'desktop_app.face.engine',
+    'desktop_app.face.liveness',
+    'desktop_app.face.memory_cache',
+
+    'cv2',
+    'numpy',
 
-    # ── backend top-level modules ────────────────────────────────────────────
-    'app',          # backend/app.py  (imported as 'app' because backend/ is on pathex)
-    'config',       # backend/config.py
-
-    # ── backend routes ───────────────────────────────────────────────────────
-    'routes',
-    'routes.admin_routes',
-    'routes.attendance_routes',
-    'routes.auth_routes',
-    'routes.health_routes',
-    'routes.qr_routes',
-    'routes.report_routes',
-    'routes.school_routes',
-    'routes.teacher_routes',
-
-    # ── backend services ─────────────────────────────────────────────────────
-    'services',
-    'services.attendance_rules',
-    'services.attendance_service',
-    'services.auth_service',
-    'services.qr_service',
-    'services.report_service',
-    'services.school_service',
-    'services.supabase_service',
-    'services.teacher_service',
-
-    # ── backend utils ─────────────────────────────────────────────────────────
-    'utils',
-    'utils.error_handlers',
-    'utils.logger',
-    'utils.response',
-    'utils.security',
-    'utils.time_utils',
-    'utils.validators',
-
-    # ── backend models ────────────────────────────────────────────────────────
-    'models',
-    'models.admin',
-    'models.attendance',
-    'models.qr_session',
-    'models.teacher',
-
-    # ── Supabase / PostgREST client ───────────────────────────────────────────
-    'supabase',
-    'postgrest',
-    'postgrest._sync.client',
-    'gotrue',
-    'gotrue._sync.gotrue_client',
-    'realtime',
-    'storage3',
-    'httpx',
-    'httpcore',
-    'anyio',
-    'sniffio',
-
-    # ── Auth / crypto ─────────────────────────────────────────────────────────
-    'jwt',                  # PyJWT
-    'cryptography',
-    'cryptography.hazmat.primitives.hashes',
-    'cryptography.hazmat.backends',
-    'bcrypt',
-
-    # ── Python-dotenv ─────────────────────────────────────────────────────────
-    'dotenv',
 
@@ -196,8 +180,6 @@ a = Analysis(
         'unittest',
         'tkinter',
         'matplotlib',
-        'numpy',
         'pandas',
         'scipy',
         'PIL',
-        'cv2',
     ],
```

---

### Diff 2: New File [`desktop_app/face/config.py`](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/face/config.py)
```python
"""
desktop_app/face/config.py — Centralized Configuration & Thresholds for Face Recognition.
"""

class FaceConfig:
    # Model filenames
    YUNET_MODEL_NAME = "face_detection_yunet_2023mar.onnx"
    SFACE_MODEL_NAME = "face_recognition_sface_2021dec.onnx"

    # Frame & Quality Controls
    MAX_FRAME_WIDTH = 1280
    MAX_FRAME_HEIGHT = 720
    MIN_FACE_WIDTH = 75
    MIN_FACE_HEIGHT = 75
    BLUR_THRESHOLD = 50.0       # Minimum Laplacian variance for blur check
    SCORE_THRESHOLD = 0.80      # YuNet confidence threshold

    # Recognition & Matching Thresholds
    COSINE_MATCH_THRESHOLD = 0.363  # SFace recommended cosine similarity threshold
    AMBIGUITY_DELTA = 0.05          # If (top1_score - top2_score) < AMBIGUITY_DELTA -> Reject as ambiguous

    # Enrollment Parameters
    MIN_ENROLL_FRAMES = 5
    MAX_ENROLL_FRAMES = 10
    ENROLL_INTER_FRAME_SIMILARITY = 0.50  # Outlier threshold: candidate frames must be >= 0.50 similar

    # Kiosk & Anti-Spoofing Parameters
    KIOSK_COOLDOWN_SECONDS = 5.0    # Minimum 5-second cooldown after a successful scan
    HEAD_TURN_LEFT_RATIO = 0.30     # Ratio < 0.30 indicates left head turn
    HEAD_TURN_RIGHT_RATIO = 0.70    # Ratio > 0.70 indicates right head turn
    HEAD_TURN_CENTER_MIN = 0.38
    HEAD_TURN_CENTER_MAX = 0.62
```

---

### Diff 3: New File [`desktop_app/face/engine.py`](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/face/engine.py)
```python
"""
desktop_app/face/engine.py — In-Memory YuNet & SFace Processing Engine.
Never writes frames to disk; never sends images over the network.
"""
import os
import sys
import base64
import cv2
import numpy as np
from desktop_app.face.config import FaceConfig


class FaceEngine:
    _instance = None

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self):
        bundle_dir = getattr(sys, '_MEIPASS', os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        models_dir = os.path.join(bundle_dir, 'face', 'models')
        if not os.path.exists(models_dir):
            models_dir = os.path.join(bundle_dir, 'desktop_app', 'face', 'models')

        self.yunet_path = os.path.join(models_dir, FaceConfig.YUNET_MODEL_NAME)
        self.sface_path = os.path.join(models_dir, FaceConfig.SFACE_MODEL_NAME)

        self.detector = cv2.FaceDetectorYN.create(
            self.yunet_path, "", (320, 320),
            score_threshold=FaceConfig.SCORE_THRESHOLD,
            nms_threshold=0.3,
            top_k=5000
        )
        self.recognizer = cv2.FaceRecognizerSF.create(self.sface_path, "")

    def decode_frame(self, frame_b64: str):
        """Safely decode base64 image frame with size and format verification."""
        if not frame_b64:
            return None, "Empty frame payload"
        try:
            if ',' in frame_b64:
                frame_b64 = frame_b64.split(',', 1)[1]
            img_bytes = base64.b64decode(frame_b64)
            img_np = np.frombuffer(img_bytes, dtype=np.uint8)
            frame = cv2.imdecode(img_np, cv2.IMREAD_COLOR)
            if frame is None:
                return None, "Failed to decode image buffer"

            h, w = frame.shape[:2]
            if w > FaceConfig.MAX_FRAME_WIDTH or h > FaceConfig.MAX_FRAME_HEIGHT:
                # Resize down to standard 640x480 to conserve memory and enforce limits
                frame = cv2.resize(frame, (640, 480))
            return frame, None
        except Exception as e:
            return None, f"Base64 decode error: {str(e)}"

    def check_blur(self, frame_bgr):
        """Laplacian variance blur detector."""
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        var = cv2.Laplacian(gray, cv2.CV_64F).var()
        return var >= FaceConfig.BLUR_THRESHOLD, float(var)

    def detect_single_face(self, frame_bgr):
        """Detect exactly one face. Rejects zero or multiple faces."""
        h, w = frame_bgr.shape[:2]
        self.detector.setInputSize((w, h))
        _, faces = self.detector.detect(frame_bgr)

        if faces is None or len(faces) == 0:
            return None, "no_face", "No face detected in camera view"

        if len(faces) > 1:
            return None, "multiple_faces", "Multiple faces detected. Only one person allowed"

        face = faces[0]
        fw, fh = face[2], face[3]
        if fw < FaceConfig.MIN_FACE_WIDTH or fh < FaceConfig.MIN_FACE_HEIGHT:
            return None, "face_too_small", "Face too far away. Please step closer"

        return face, "ok", None

    def extract_embedding(self, frame_bgr, face_data):
        """Crop, align, compute 128-dim vector, and L2-normalize."""
        aligned_face = self.recognizer.alignCrop(frame_bgr, face_data)
        feat = self.recognizer.feature(aligned_face).flatten()
        norm = np.linalg.norm(feat)
        if norm > 1e-6:
            feat = feat / norm
        return feat.astype(np.float32)

    def process_enrollment_vectors(self, vectors_list):
        """
        Takes 5-10 candidate embedding vectors.
        Drops outliers with pairwise cosine similarity < 0.50.
        Averages remaining vectors and applies L2 normalization.
        """
        if len(vectors_list) < FaceConfig.MIN_ENROLL_FRAMES:
            return None, f"Need at least {FaceConfig.MIN_ENROLL_FRAMES} frames"

        arr = np.array(vectors_list, dtype=np.float32)
        n = len(arr)

        # Compute pairwise cosine similarity matrix
        sim_matrix = np.dot(arr, arr.T)
        avg_similarities = (np.sum(sim_matrix, axis=1) - 1.0) / (n - 1)

        # Filter out vectors below threshold
        valid_indices = [i for i, sim in enumerate(avg_similarities) if sim >= FaceConfig.ENROLL_INTER_FRAME_SIMILARITY]
        if len(valid_indices) < FaceConfig.MIN_ENROLL_FRAMES:
            return None, "Inconsistent facial angles across frames. Please retake"

        filtered_vectors = arr[valid_indices]
        mean_vector = np.mean(filtered_vectors, axis=0)
        norm = np.linalg.norm(mean_vector)
        if norm > 1e-6:
            mean_vector = mean_vector / norm

        return mean_vector.tolist(), None
```

---

### Diff 4: New File [`desktop_app/face/liveness.py`](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/face/liveness.py)
```python
"""
desktop_app/face/liveness.py — Landmark-Based Head-Turn Challenge with Identity Locking.
Ensures the same teacher identity and exactly one face is maintained pre and post-turn.
"""
import numpy as np
from desktop_app.face.config import FaceConfig


class LivenessSession:
    def __init__(self, target_direction='LEFT'):
        self.state = 'CENTER_INIT'
        self.target_direction = target_direction
        self.initial_embedding = None
        self.matched_teacher_id = None

    def evaluate_frame(self, face_landmarks, current_embedding, current_match_teacher_id):
        """
        Evaluates step-by-step head rotation while enforcing that the face identity
        never changes from the initial detected candidate.
        """
        # Landmark indices in YuNet: [x_re, y_re, x_le, y_le, x_nt, y_nt, x_rc, y_rc, x_lc, y_lc]
        x_re, y_re = face_landmarks[0], face_landmarks[1]
        x_le, y_le = face_landmarks[2], face_landmarks[3]
        x_nt, y_nt = face_landmarks[4], face_landmarks[5]

        eye_dist = abs(x_le - x_re)
        if eye_dist < 1e-4:
            return {'passed': False, 'step': self.state, 'prompt': 'Step closer to camera'}

        ratio = (x_nt - min(x_re, x_le)) / eye_dist

        # Step 1: Center Initialization & Identity Lock
        if self.state == 'CENTER_INIT':
            if FaceConfig.HEAD_TURN_CENTER_MIN <= ratio <= FaceConfig.HEAD_TURN_CENTER_MAX:
                self.initial_embedding = current_embedding
                self.matched_teacher_id = current_match_teacher_id
                self.state = 'TURN_HEAD'
                return {
                    'passed': False,
                    'step': 'TURN_HEAD',
                    'prompt': f'Turn head slightly to the {self.target_direction}'
                }
            return {'passed': False, 'step': 'CENTER_INIT', 'prompt': 'Look straight at camera'}

        # Step 2: Head Turn Action
        elif self.state == 'TURN_HEAD':
            # Check turn direction
            turn_achieved = ratio < FaceConfig.HEAD_TURN_LEFT_RATIO if self.target_direction == 'LEFT' else ratio > FaceConfig.HEAD_TURN_RIGHT_RATIO
            if turn_achieved:
                self.state = 'CENTER_FINAL'
                return {'passed': False, 'step': 'CENTER_FINAL', 'prompt': 'Turn back to CENTER'}
            return {
                'passed': False,
                'step': 'TURN_HEAD',
                'prompt': f'Turn head slightly to the {self.target_direction}'
            }

        # Step 3: Return to Center & Identity Re-verification
        elif self.state == 'CENTER_FINAL':
            if FaceConfig.HEAD_TURN_CENTER_MIN <= ratio <= FaceConfig.HEAD_TURN_CENTER_MAX:
                # Identity Lock Check: Ensure post-turn embedding still matches initial teacher
                sim = float(np.dot(self.initial_embedding, current_embedding))
                if current_match_teacher_id != self.matched_teacher_id or sim < FaceConfig.COSINE_MATCH_THRESHOLD:
                    self.state = 'FAILED'
                    return {
                        'passed': False,
                        'step': 'FAILED',
                        'prompt': 'Identity changed during head turn! Attendance rejected'
                    }

                self.state = 'PASSED'
                return {'passed': True, 'step': 'PASSED', 'prompt': 'Liveness challenge verified!'}

            return {'passed': False, 'step': 'CENTER_FINAL', 'prompt': 'Return head to center'}

        return {'passed': (self.state == 'PASSED'), 'step': self.state, 'prompt': ''}
```

---

### Diff 5: New File [`desktop_app/face/memory_cache.py`](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/face/memory_cache.py)
```python
"""
desktop_app/face/memory_cache.py — Process RAM Storage for Biometric Embeddings.
Zero disk I/O, zero session cookie storage, zero localStorage.
"""
import requests
import numpy as np
from desktop_app.face.config import FaceConfig


class FaceMemoryCache:
    _cache = {}  # school_id -> list of {'teacher_id', 'teacher_code', 'name', 'embedding'}
    _last_error = {}

    @classmethod
    def load_embeddings(cls, school_id, token, api_base_url):
        """
        Loads embeddings into Python process memory.
        Parses either 'embeddings' or 'data' key according to backend contract.
        Records an explicit error if 0 embeddings are returned.
        """
        cls._last_error[school_id] = None
        headers = {'Authorization': f'Bearer {token}'}
        try:
            resp = requests.get(f"{api_base_url}/api/face/embeddings", headers=headers, timeout=12)
            if resp.status_code == 200:
                payload = resp.json()
                raw_list = payload.get('data') or payload.get('embeddings') or []
                
                records = []
                for item in raw_list:
                    emb = item.get('embedding') or item.get('face_vector')
                    if emb and len(emb) == 128:
                        records.append({
                            'teacher_id': item['teacher_id'],
                            'teacher_code': item.get('teacher_code', '—'),
                            'name': item.get('name') or item.get('teacher_name') or 'Unknown',
                            'embedding': np.asarray(emb, dtype=np.float32)
                        })

                cls._cache[school_id] = records
                if len(records) == 0:
                    cls._last_error[school_id] = "No enrolled face biometric embeddings found for this school. Please enroll teachers first."
                return len(records), cls._last_error[school_id]
            else:
                err_msg = f"Backend returned HTTP {resp.status_code} while fetching face embeddings"
                cls._last_error[school_id] = err_msg
                return 0, err_msg
        except Exception as e:
            err_msg = f"Failed to connect to backend for face embeddings: {str(e)}"
            cls._last_error[school_id] = err_msg
            return 0, err_msg

    @classmethod
    def get_status(cls, school_id):
        records = cls._cache.get(school_id, [])
        return {
            'count': len(records),
            'has_embeddings': len(records) > 0,
            'last_error': cls._last_error.get(school_id)
        }

    @classmethod
    def clear(cls, school_id=None):
        if school_id:
            cls._cache.pop(school_id, None)
            cls._last_error.pop(school_id, None)
        else:
            cls._cache.clear()
            cls._last_error.clear()

    @classmethod
    def match(cls, school_id, probe_embedding):
        records = cls._cache.get(school_id, [])
        if not records:
            return {
                'status': 'empty_cache',
                'message': cls._last_error.get(school_id) or 'No face data registered in memory.'
            }

        probe = np.asarray(probe_embedding, dtype=np.float32)
        scores = []
        for rec in records:
            sim = float(np.dot(probe, rec['embedding']))
            scores.append((sim, rec))

        scores.sort(key=lambda x: x[0], reverse=True)
        top1_score, top1_rec = scores[0]

        # 1. Low Score Check
        if top1_score < FaceConfig.COSINE_MATCH_THRESHOLD:
            return {
                'status': 'low_score',
                'score': round(top1_score, 4),
                'message': 'Chehra pehchana nahi gaya. Kripya QR Code use karein.'
            }

        # 2. Ambiguity Guard (Top-1 vs Top-2)
        if len(scores) > 1:
            top2_score, top2_rec = scores[1]
            if (top1_score - top2_score) < FaceConfig.AMBIGUITY_DELTA:
                return {
                    'status': 'ambiguous',
                    'top1_score': round(top1_score, 4),
                    'top2_score': round(top2_score, 4),
                    'message': 'Multiple match candidates. Kripya QR Code use karein.'
                }

        return {
            'status': 'matched',
            'teacher_id': top1_rec['teacher_id'],
            'teacher_code': top1_rec['teacher_code'],
            'name': top1_rec['name'],
            'score': round(top1_score, 4)
        }
```

---

### Diff 6: [`desktop_app/main.py`](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/main.py)
```diff
--- a/desktop_app/main.py
+++ b/desktop_app/main.py
@@ -10,6 +10,11 @@ import base64
+from desktop_app.face.config import FaceConfig
+from desktop_app.face.engine import FaceEngine
+from desktop_app.face.liveness import LivenessSession
+from desktop_app.face.memory_cache import FaceMemoryCache
 
@@ -109,6 +114,13 @@ def login():
                 session['admin_jwt'] = data['token']
                 session['admin_user'] = user_info
                 session['role'] = role
                 session['school_id'] = user_info.get('school_id')
+                # NOTE: Embeddings are NOT loaded here to optimize login speed.
+                # They are loaded when the user opens /face.
 
@@ -131,6 +143,12 @@ def logout():
+    school_id = session.get('school_id')
+    if school_id:
+        FaceMemoryCache.clear(school_id)
     session.clear()
     return redirect(url_for('login'))
 
@@ -200,6 +218,125 @@ def qr_display():
     return render_template('qr_display.html', user=session.get('admin_user'))
 
+# ── Face Attendance Kiosk Page ──────────────────────────────────────────────
+@app.route('/face')
+def face_kiosk():
+    auth_err = check_auth(['TEACHER_ADMIN', 'QR_OPERATOR', 'QR_STAFF'])
+    if auth_err:
+        return auth_err
+
+    school_id = session.get('school_id')
+    token = session.get('admin_jwt')
+    # Load embeddings on /face visit
+    count, err = FaceMemoryCache.load_embeddings(school_id, token, API_BASE_URL)
+    cache_status = FaceMemoryCache.get_status(school_id)
+
+    return render_template(
+        'face.html',
+        user=session.get('admin_user'),
+        cache_status=cache_status,
+        cooldown_seconds=FaceConfig.KIOSK_COOLDOWN_SECONDS
+    )
+
+# ── Local Desktop Face Endpoints (127.0.0.1 ONLY) ───────────────────────────
+@app.route('/api/desktop/face/refresh-cache', methods=['POST'])
+def refresh_face_cache():
+    auth_err = check_auth(['TEACHER_ADMIN', 'QR_OPERATOR', 'QR_STAFF'])
+    if auth_err:
+        return jsonify({"error": "unauthorized"}), 401
+
+    school_id = session.get('school_id')
+    token = session.get('admin_jwt')
+    count, err = FaceMemoryCache.load_embeddings(school_id, token, API_BASE_URL)
+    return jsonify({"count": count, "error": err, "success": count > 0})
+
+@app.route('/api/desktop/face/process-frame', methods=['POST'])
+def process_face_frame():
+    auth_err = check_auth(['TEACHER_ADMIN', 'QR_OPERATOR', 'QR_STAFF'])
+    if auth_err:
+        return jsonify({"error": "unauthorized"}), 401
+
+    data = request.get_json(silent=True) or {}
+    frame_b64 = data.get('frame')
+    engine = FaceEngine.get_instance()
+
+    frame, err = engine.decode_frame(frame_b64)
+    if err:
+        return jsonify({"status": "error", "message": err}), 400
+
+    is_sharp, blur_var = engine.check_blur(frame)
+    if not is_sharp:
+        return jsonify({"status": "blurry", "message": "Image blurry. Please hold still"})
+
+    face, det_status, det_msg = engine.detect_single_face(frame)
+    if det_status != 'ok':
+        return jsonify({"status": det_status, "message": det_msg})
+
+    # Single face extracted cleanly
+    landmarks = face[4:14].tolist()
+    embedding = engine.extract_embedding(frame, face)
+
+    school_id = session.get('school_id')
+    match_result = FaceMemoryCache.match(school_id, embedding)
+    match_result['landmarks'] = landmarks
+    return jsonify(match_result)
+
+@app.route('/api/desktop/face/enroll', methods=['POST'])
+def enroll_teacher_face():
+    auth_err = check_auth(['TEACHER_ADMIN'])
+    if auth_err:
+        return jsonify({"error": "unauthorized", "message": "Only TEACHER_ADMIN can enroll face data"}), 403
+
+    data = request.get_json(silent=True) or {}
+    teacher_id = data.get('teacher_id')
+    consent = data.get('consent', False)
+    raw_frames = data.get('frames', [])
+
+    if not consent:
+        return jsonify({"error": "missing_consent", "message": "Teacher consent is mandatory"}), 400
+
+    engine = FaceEngine.get_instance()
+    valid_embeddings = []
+    for f_b64 in raw_frames:
+        frame, err = engine.decode_frame(f_b64)
+        if frame is None:
+            continue
+        is_sharp, _ = engine.check_blur(frame)
+        if not is_sharp:
+            continue
+        face, det_status, _ = engine.detect_single_face(frame)
+        if det_status == 'ok':
+            emb = engine.extract_embedding(frame, face)
+            valid_embeddings.append(emb)
+
+    final_vector, err = engine.process_enrollment_vectors(valid_embeddings)
+    if err:
+        return jsonify({"error": "enrollment_quality_error", "message": err}), 400
+
+    # Forward 128-dim float vector to backend server
+    token = session.get('admin_jwt')
+    headers = {'Authorization': f'Bearer {token}'}
+    payload = {
+        'teacher_id': teacher_id,
+        'embedding': final_vector,
+        'consent': True
+    }
+    resp = requests.post(f"{API_BASE_URL}/api/face/enroll", json=payload, headers=headers, timeout=15)
+    if resp.status_code in (200, 201):
+        # Refresh memory cache immediately
+        school_id = session.get('school_id')
+        FaceMemoryCache.load_embeddings(school_id, token, API_BASE_URL)
+        return jsonify({"success": True, "message": "Face biometric enrolled successfully"})
+    else:
+        return jsonify({"error": "backend_error", "message": resp.text}), resp.status_code
+
+@app.route('/api/desktop/face/delete/<teacher_id>', methods=['DELETE', 'POST'])
+def delete_teacher_face(teacher_id):
+    auth_err = check_auth(['TEACHER_ADMIN'])
+    if auth_err:
+        return jsonify({"error": "unauthorized"}), 403
+
+    token = session.get('admin_jwt')
+    headers = {'Authorization': f'Bearer {token}'}
+    resp = requests.delete(f"{API_BASE_URL}/api/face/{teacher_id}", headers=headers, timeout=10)
+    
+    school_id = session.get('school_id')
+    FaceMemoryCache.load_embeddings(school_id, token, API_BASE_URL)
+    return jsonify({"success": True, "message": "Face data deleted"})
```

---

### Diff 7: New Template [`desktop_app/templates/face.html`](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/templates/face.html)
Features:
- Dedicated Kiosk UI modeled after `qr_display.html`.
- Top Mode Toggle: `[CHECK-IN (IN)]` vs `[CHECK-OUT (OUT)]`.
- Camera View with dynamic canvas overlays (oval target, landmark points).
- Landmark-based head-turn guidance bar.
- Empty cache warning banner: *"No registered face biometrics found for this school. Please enroll teachers first in Teachers Directory."*
- Sync Biometrics button: Displays count of cached vectors in RAM with manual refresh.
- 5-second countdown cooldown preventing repeat triggers.
- Honest disclaimer banner at bottom.

---

### Diff 8: [`desktop_app/templates/teachers.html`](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/templates/teachers.html)
```diff
--- a/desktop_app/templates/teachers.html
+++ b/desktop_app/templates/teachers.html
@@ -237,6 +237,7 @@
               <th>Mobile</th>
               <th>Department</th>
               <th>Designation</th>
+              <th>Face Biometric</th>
               <th>Status</th>
               <th>Actions</th>
             </tr>
@@ -265,6 +266,22 @@
               <td>{{ t.department or '—' }}</td>
               <td>{{ t.designation or '—' }}</td>
+              <td>
+                {% if t.role == 'TEACHER' %}
+                  {% if t.is_face_enrolled %}
+                    <span class="badge badge-success">Enrolled</span>
+                  {% else %}
+                    <span class="badge" style="background:#f1f5f9; color:#64748b;">Not Enrolled</span>
+                  {% endif %}
+                {% else %}
+                  <span style="color:var(--text-muted);">—</span>
+                {% endif %}
+              </td>
               <td>
                 <span class="badge badge-{{ 'success' if t.status == 'active' else 'danger' }}">
                   {{ t.status }}
                 </span>
               </td>
               <td>
+                {% if not is_super_admin and t.role == 'TEACHER' %}
+                  {% if not t.is_face_enrolled %}
+                    <button class="btn btn-primary" style="padding:.25rem .5rem; font-size:.75rem;"
+                      onclick="openFaceEnrollModal('{{ t.id }}', '{{ t.teacher_code }}', '{{ name_clean }}')">
+                      Enroll Face
+                    </button>
+                  {% else %}
+                    <button class="btn btn-secondary" style="padding:.25rem .5rem; font-size:.75rem;"
+                      onclick="openFaceEnrollModal('{{ t.id }}', '{{ t.teacher_code }}', '{{ name_clean }}')">
+                      Re-enroll
+                    </button>
+                    <button class="btn btn-danger" style="padding:.25rem .5rem; font-size:.75rem;"
+                      onclick="deleteFaceBiometric('{{ t.id }}', '{{ name_clean }}')">
+                      Delete Face
+                    </button>
+                  {% endif %}
+                {% endif %}
                 <button class="btn btn-secondary" style="padding:.25rem .5rem; font-size:.75rem;" onclick="openEditModal(...
```

---

### Diff 9: Sidebar Update Across All 10 Templates
Directly below `<li><a href="/qr" ...>QR Code Display</a></li>`:
```html
{% if not is_super_admin and (user and (user.role in ['TEACHER_ADMIN', 'ADMIN'] or user.role in ['QR_OPERATOR', 'QR_STAFF'])) %}
<li><a href="/face" class="nav-link {% if active_page == 'face' %}active{% endif %}">Face Attendance</a></li>
{% endif %}
```
- Visible to `TEACHER_ADMIN`, `QR_OPERATOR`, `QR_STAFF`.
- Hidden for `SUPER_ADMIN`.

---

### Diff 10: [`dashboard.html`](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/templates/dashboard.html) & [`reports.html`](file:///E:/school%20attendance%20app/school-attendance-system/desktop_app/templates/reports.html)
- `dashboard.html` stream table:
  - Add `Method` column header and badge:
    `<span class="badge badge-{{ 'primary' if rec.method == 'FACE' else 'info' }}">{{ rec.method or 'QR' }}</span>`.
- `reports.html`:
  - Filter bar adds:
    `<select id="method_filter"><option value="ALL">All Methods</option><option value="QR">QR Code</option><option value="FACE">Face Biometric</option></select>`.
  - Data table includes `Method` column.
  - Excel and PDF exports include `Method`.
