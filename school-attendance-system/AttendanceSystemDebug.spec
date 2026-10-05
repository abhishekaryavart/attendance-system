# -*- mode: python ; coding: utf-8 -*-
# =============================================================================
# AttendanceSystemDebug.spec  —  Debug build with visible console window
# =============================================================================
# Build command (run from project root):
#   python -m PyInstaller --clean AttendanceSystemDebug.spec
#
# Output: dist/AttendanceSystemDebug.exe
# Use this to capture startup tracebacks before switching to the prod build.
# =============================================================================

import os
import certifi

project_root = os.path.abspath(os.path.dirname(SPEC))
backend_dir  = os.path.join(project_root, 'backend')

datas = [
    (os.path.join(project_root, 'desktop_app', 'templates'), 'templates'),
    (os.path.join(project_root, 'desktop_app', 'static'),    'static'),
    (os.path.join(project_root, 'desktop_app', 'assets'),    'assets'),
    (os.path.join(backend_dir, '.env'), '.'),
    (certifi.where(), 'certifi'),
]

hiddenimports = [
    'desktop_app', 'desktop_app.config', 'desktop_app.main',
    'app', 'config',
    'routes', 'routes.admin_routes', 'routes.attendance_routes',
    'routes.auth_routes', 'routes.health_routes', 'routes.qr_routes',
    'routes.report_routes', 'routes.school_routes', 'routes.teacher_routes',
    'services', 'services.attendance_rules', 'services.attendance_service',
    'services.auth_service', 'services.qr_service', 'services.report_service',
    'services.school_service', 'services.supabase_service', 'services.teacher_service',
    'utils', 'utils.error_handlers', 'utils.logger', 'utils.response',
    'utils.security', 'utils.time_utils', 'utils.validators',
    'models', 'models.admin', 'models.attendance', 'models.qr_session', 'models.teacher',
    'flask', 'flask.templating', 'flask_cors',
    'werkzeug', 'werkzeug.serving', 'werkzeug.middleware.proxy_fix',
    'jinja2', 'jinja2.ext', 'markupsafe',
    'requests', 'requests.adapters', 'urllib3', 'urllib3.util.ssl_',
    'urllib3.util.retry', 'certifi',
    'supabase', 'postgrest', 'postgrest._sync.client',
    'gotrue', 'gotrue._sync.gotrue_client',
    'realtime', 'storage3', 'httpx', 'httpcore', 'anyio', 'sniffio',
    'jwt', 'cryptography', 'cryptography.hazmat.primitives.hashes',
    'cryptography.hazmat.backends', 'bcrypt',
    'dotenv',
    'webview', 'webview.platforms', 'webview.platforms.winforms',
    'clr', 'clr_loader', 'pythonnet',
    'threading', 'queue', 'logging.handlers',
    'uuid', 'json', 're', 'hashlib', 'hmac', 'base64', 'datetime', 'pathlib',
    'urllib.request', 'urllib.parse', 'http.client', 'ssl', 'socket',
    'encodings.utf_8', 'encodings.ascii', 'encodings.latin_1',
]

a = Analysis(
    [os.path.join(project_root, 'run_desktop.py')],
    pathex=[project_root, backend_dir],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tests', 'pytest', 'unittest', 'tkinter', 'matplotlib', 'numpy'],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='AttendanceSystemDebug',
    debug=True,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,                       # Show console window for tracebacks
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
