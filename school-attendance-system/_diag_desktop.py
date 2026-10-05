"""
Desktop app diagnostic — run from project root:
  python _diag_desktop.py
"""
import sys, os

root = os.path.dirname(os.path.abspath(__file__))
print(f"Project root : {root}")
print(f"Python       : {sys.version}")
print(f"CWD          : {os.getcwd()}")
print(f"sys.path[0]  : {sys.path[0]}")
print()

# ── 1. missing 'import os' in main.py ────────────────────────────────────────
main_py = os.path.join(root, 'desktop_app', 'main.py')
with open(main_py, 'r', encoding='utf-8') as f:
    src = f.read()
has_import_os = 'import os' in src
print(f"[1] 'import os' in main.py         : {has_import_os}")

# ── 2. __init__.py presence ───────────────────────────────────────────────────
init_path = os.path.join(root, 'desktop_app', '__init__.py')
has_init = os.path.exists(init_path)
print(f"[2] desktop_app/__init__.py exists : {has_init}")

# ── 3. Can we import desktop_app.config from project root? ───────────────────
sys.path.insert(0, root)
try:
    from desktop_app.config import DesktopConfig
    print(f"[3] desktop_app.config import OK   : title={DesktopConfig.APP_TITLE}")
except Exception as e:
    print(f"[3] desktop_app.config FAILED      : {e}")

# ── 4. Can we import desktop_app.main? ───────────────────────────────────────
try:
    import desktop_app.main as m
    print(f"[4] desktop_app.main import OK     : app={m.app}")
except Exception as e:
    print(f"[4] desktop_app.main FAILED        : {e}")

# ── 5. Flask route count ──────────────────────────────────────────────────────
try:
    from desktop_app.main import app as flask_app
    routes = [r.rule for r in flask_app.url_map.iter_rules()]
    print(f"[5] Flask routes registered        : {len(routes)}")
    for r in sorted(routes):
        print(f"      {r}")
except Exception as e:
    print(f"[5] Flask route check FAILED       : {e}")

# ── 6. Template / static path resolution ─────────────────────────────────────
try:
    from desktop_app.main import template_dir, static_dir
    print(f"[6] template_dir exists            : {os.path.exists(template_dir)} -> {template_dir}")
    print(f"[6] static_dir exists              : {os.path.exists(static_dir)}   -> {static_dir}")
    templates = os.listdir(template_dir) if os.path.exists(template_dir) else []
    print(f"[6] templates found                : {templates}")
except Exception as e:
    print(f"[6] path check FAILED              : {e}")

print("\nDiagnostic complete.")
