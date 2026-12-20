# -*- mode: python ; coding: utf-8 -*-
# =============================================================================
# AttendanceSystem.spec  —  IndicPro School Attendance Desktop EXE
# =============================================================================
# Build command (run from project root):
#   python -m PyInstaller --clean AttendanceSystem.spec
#
# Output: dist/AttendanceSystem.exe
# =============================================================================

import os
import certifi

# Project root is the directory that contains this spec file.
project_root = os.path.abspath(os.path.dirname(SPEC))
backend_dir  = os.path.join(project_root, 'backend')

# ---------------------------------------------------------------------------
# Data files bundled into the EXE
# ---------------------------------------------------------------------------
# Each tuple is (source_path_on_disk, destination_folder_inside_bundle).
# PyInstaller extracts these to sys._MEIPASS at runtime.
# ---------------------------------------------------------------------------
datas = [
    # Desktop UI assets
    (os.path.join(project_root, 'desktop_app', 'templates'), 'templates'),
    (os.path.join(project_root, 'desktop_app', 'static'),    'static'),
    (os.path.join(project_root, 'desktop_app', 'assets'),    'assets'),

    # Local Face Recognition ONNX Models (YuNet detector & SFace recognizer)
    (os.path.join(project_root, 'desktop_app', 'face', 'models'), 'desktop_app/face/models'),
    (os.path.join(project_root, 'desktop_app', 'face', 'models'), 'face/models'),

    # certifi CA bundle — required by requests/httpx for HTTPS to Supabase
    (certifi.where(), 'certifi'),
]

# ---------------------------------------------------------------------------
# Hidden imports
# ---------------------------------------------------------------------------
# PyInstaller's static analysis misses:
#   • packages loaded via importlib / __import__
#   • flask blueprint modules (registered at runtime)
#   • pythonnet / webview platform-specific backends
#   • supabase client internals
# ---------------------------------------------------------------------------
hiddenimports = [
    # ── desktop app & face recognition ──────────────────────────────────────
    'desktop_app',
    'desktop_app.config',
    'desktop_app.main',
    'desktop_app.erp_client',
    'desktop_app.erp_routes',
    'desktop_app.erp_cache',
    'desktop_app.image_utils',
    'desktop_app.face',
    'desktop_app.face.config',
    'desktop_app.face.engine',
    'desktop_app.face.liveness',
    'desktop_app.face.memory_cache',
    'cv2',
    'numpy',

    # ── backend top-level modules ────────────────────────────────────────────
    'app',          # backend/app.py  (imported as 'app' because backend/ is on pathex)
    'config',       # backend/config.py

    # ── backend routes ───────────────────────────────────────────────────────
    'routes',
    'routes.admin_routes',
    'routes.attendance_routes',
    'routes.auth_routes',
    'routes.health_routes',
    'routes.qr_routes',
    'routes.report_routes',
    'routes.school_routes',
    'routes.teacher_routes',

    # ── backend services ─────────────────────────────────────────────────────
    'services',
    'services.attendance_rules',
    'services.attendance_service',
    'services.auth_service',
    'services.qr_service',
    'services.report_service',
    'services.school_service',
    'services.supabase_service',
    'services.teacher_service',

    # ── backend utils ─────────────────────────────────────────────────────────
    'utils',
    'utils.error_handlers',
    'utils.logger',
    'utils.response',
    'utils.security',
    'utils.time_utils',
    'utils.validators',

    # ── backend models ────────────────────────────────────────────────────────
    'models',
    'models.admin',
    'models.attendance',
    'models.qr_session',
    'models.teacher',

    # ── Flask / Werkzeug ──────────────────────────────────────────────────────
    'flask',
    'flask.templating',
    'flask_cors',
    'werkzeug',
    'werkzeug.serving',
    'werkzeug.middleware.proxy_fix',
    'jinja2',
    'jinja2.ext',
    'markupsafe',

    # ── HTTP / networking ─────────────────────────────────────────────────────
    'requests',
    'requests.adapters',
    'urllib3',
    'urllib3.util.ssl_',
    'urllib3.util.retry',
    'certifi',

    # ── Supabase / PostgREST client ───────────────────────────────────────────
    'supabase',
    'postgrest',
    'postgrest._sync.client',
    'gotrue',
    'gotrue._sync.gotrue_client',
    'realtime',
    'storage3',
    'httpx',
    'httpcore',
    'anyio',
    'sniffio',

    # ── Auth / crypto ─────────────────────────────────────────────────────────
    'jwt',                  # PyJWT
    'cryptography',
    'cryptography.hazmat.primitives.hashes',
    'cryptography.hazmat.backends',
    'bcrypt',

    # ── Python-dotenv ─────────────────────────────────────────────────────────
    'dotenv',

    # ── PyWebView ─────────────────────────────────────────────────────────────
    'webview',
    'webview.platforms',
    'webview.platforms.winforms',   # Windows WinForms backend
    'clr',                          # pythonnet (required by winforms backend)
    'clr_loader',
    'pythonnet',

    # ── Standard library extras missed by analysis ────────────────────────────
    'threading',
    'queue',
    'logging.handlers',
    'email.mime.text',
    'email.mime.multipart',
    'uuid',
    'json',
    're',
    'hashlib',
    'hmac',
    'base64',
    'datetime',
    'pathlib',
    'urllib.request',
    'urllib.parse',
    'http.client',
    'ssl',
    'socket',
    'encodings.utf_8',
    'encodings.ascii',
    'encodings.latin_1',
]

# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------
a = Analysis(
    # Entry point: run_desktop.py at project root
    [os.path.join(project_root, 'run_desktop.py')],

    # pathex must include BOTH project_root AND backend/ so that PyInstaller
    # can trace bare imports like 'from config import get_config' (backend-style)
    # AND package imports like 'from desktop_app.config import DesktopConfig'.
    pathex=[project_root, backend_dir],

    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],

    # Exclude test files and unused heavy packages
    excludes=[
        'tests',
        'pytest',
        'unittest',
        'tkinter',
        'matplotlib',
        'pandas',
        'scipy',
        'PIL',
    ],

    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

# ---------------------------------------------------------------------------
# Production EXE  (console=False — no terminal window)
# ---------------------------------------------------------------------------
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='AttendanceSystem',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,                      # No terminal window in production
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(project_root, 'desktop_app', 'assets', 'icon.ico')
          if os.path.exists(os.path.join(project_root, 'desktop_app', 'assets', 'icon.ico'))
          else None,
)
