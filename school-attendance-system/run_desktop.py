"""
run_desktop.py — IndicPro School Attendance Desktop Application
===============================================================
Single entry point for both development and the frozen EXE.

What this script does
---------------------
1. Fixes sys.path so every internal package (desktop_app, backend modules)
   is importable regardless of how or from where this script is launched.

2. Starts the Flask backend API server in a background daemon thread on
   http://127.0.0.1:5000 — identical to running `python backend/app.py`.

3. Waits up to 10 seconds for the backend to become healthy before opening
   the desktop PyWebView window.  If the backend is already running on the
   network (INDICPRO_API_URL env var points elsewhere) the thread is skipped.

4. Launches the desktop Flask/PyWebView app via desktop_app.main.run_desktop_app().

Frozen-EXE notes
----------------
PyInstaller sets sys.frozen = True and extracts all bundled files to
sys._MEIPASS.  The spec adds both the project root and the backend dir to
pathex so all imports are collected; this script re-establishes the same
paths at runtime so the frozen process finds every module.
"""

import os
import sys
import time
import threading


# ---------------------------------------------------------------------------
# 1.  Path setup — must happen before ANY project import
# ---------------------------------------------------------------------------

def _setup_paths():
    """Add project root and backend/ to sys.path in every execution context."""
    if getattr(sys, 'frozen', False):
        # Frozen: PyInstaller extracted everything to sys._MEIPASS.
        # Both project-root-level packages (desktop_app) and backend-level
        # packages (config, routes, services, utils, models) were collected
        # there, so we just need to ensure _MEIPASS is first on the path.
        meipass = sys._MEIPASS
        if meipass not in sys.path:
            sys.path.insert(0, meipass)
            
        # DEBUG START
        try:
            with open('pyinst_debug.txt', 'w') as f:
                f.write(f"sys._MEIPASS: {meipass}\n")
                dirs = os.listdir(meipass)
                f.write(f"MEIPASS root contents: {dirs}\n")
                if 'templates' in dirs:
                    f.write(f"Templates contents: {os.listdir(os.path.join(meipass, 'templates'))}\n")
                else:
                    f.write("TEMPLATES FOLDER MISSING IN MEIPASS!\n")
        except Exception as e:
            pass
        # DEBUG END
        
        return

    # Development / source: resolve relative to THIS file's location.
    this_dir = os.path.dirname(os.path.abspath(__file__))   # project root
    backend_dir = os.path.join(this_dir, 'backend')

    for p in (this_dir, backend_dir):
        if p not in sys.path:
            sys.path.insert(0, p)


_setup_paths()


# ---------------------------------------------------------------------------
# 2.  Backend startup (only when the desktop app IS the backend)
# ---------------------------------------------------------------------------

_BACKEND_PORT = int(os.getenv('BACKEND_PORT', '5000'))
_BACKEND_HOST = '127.0.0.1'

# Hardcoded to use remote backend (118.139.164.30)
_USE_REMOTE_BACKEND = True


def _start_backend_thread():
    """
    Import and start the backend Flask app in a daemon thread.
    Uses a daemon thread so it shuts down automatically when the main
    PyWebView / Flask desktop process exits.
    """
    try:
        # backend/app.py uses bare imports like 'from config import get_config'
        # which work because backend/ is on sys.path (added by _setup_paths).
        from app import app as backend_app  # backend/app.py
        import logging
        # Silence Werkzeug's banner — desktop users don't need to see it
        log = logging.getLogger('werkzeug')
        log.setLevel(logging.ERROR)
        backend_app.run(
            host=_BACKEND_HOST,
            port=_BACKEND_PORT,
            debug=False,
            use_reloader=False,   # MUST be False inside a thread
            threaded=True,
        )
    except Exception as exc:
        print(f"[run_desktop] Backend thread error: {exc}", file=sys.stderr)


def _wait_for_backend(timeout: int = 15) -> bool:
    """
    Poll the backend health endpoint until it responds or timeout expires.
    Returns True if the backend came up, False otherwise.
    """
    import urllib.request
    health_url = f'http://{_BACKEND_HOST}:{_BACKEND_PORT}/api/health'
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(health_url, timeout=1) as resp:
                if resp.status < 500:
                    return True
        except Exception:
            pass
        time.sleep(0.25)
    return False


def _ensure_backend_running():
    """Start the backend thread and wait for it to be healthy."""
    if _USE_REMOTE_BACKEND:
        print('[run_desktop] Using remote backend — skipping local server start.')
        return

    print(f'[run_desktop] Starting backend on http://{_BACKEND_HOST}:{_BACKEND_PORT} ...')
    t = threading.Thread(target=_start_backend_thread, name='BackendThread', daemon=True)
    t.start()

    if _wait_for_backend(timeout=15):
        print('[run_desktop] Backend is ready.')
    else:
        # Not fatal — the desktop app will show "Backend connection error" in
        # the UI for each request, which is better than a hard crash.
        print('[run_desktop] WARNING: backend did not respond within 15 s. '
              'The UI will show connection errors until it comes up.',
              file=sys.stderr)


# ---------------------------------------------------------------------------
# 3.  Launch the desktop app
# ---------------------------------------------------------------------------

def main():
    _ensure_backend_running()

    # desktop_app/main.py sets its own sys.path via _ensure_project_root_on_path()
    # and imports DesktopConfig safely, so a plain import is all we need here.
    from desktop_app.main import run_desktop_app
    run_desktop_app()


if __name__ == '__main__':
    main()
