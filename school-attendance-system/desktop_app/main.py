import os
import sys
import requests
import base64
import os
from flask import Flask, render_template, request, redirect, url_for, session, jsonify, abort, make_response


# ---------------------------------------------------------------------------
# Frozen-safe path helpers
# ---------------------------------------------------------------------------
# get_bundle_dir() must be defined BEFORE any local imports because it is
# also used to locate templates/static in the frozen bundle.
# ---------------------------------------------------------------------------

def get_bundle_dir():
    """Return the directory that contains bundled data files.

    When frozen by PyInstaller, sys._MEIPASS is the temp extraction folder.
    When running from source, it is the directory that contains this file.
    """
    if getattr(sys, 'frozen', False):
        return sys._MEIPASS
    return os.path.dirname(os.path.abspath(__file__))


def _ensure_project_root_on_path():
    """Ensure the project root (parent of desktop_app/) is on sys.path.

    This is needed so that 'from desktop_app.config import DesktopConfig'
    resolves correctly when the file is run:
      - as 'python desktop_app/main.py' from project root (sys.path[0] is
        project root — already OK)
      - as 'python -m desktop_app.main' (sys.path[0] is project root — OK)
      - frozen inside the EXE (sys._MEIPASS is on sys.path but the package
        directory may not be — we add it explicitly)
      - imported as 'desktop_app.main' in a test (site-packages path — OK if
        project root was added by the test runner)
    """
    # The directory that contains the desktop_app/ package folder
    if getattr(sys, 'frozen', False):
        # Frozen: sys._MEIPASS already contains all modules; nothing to add
        return
    this_file = os.path.abspath(__file__)
    pkg_dir   = os.path.dirname(this_file)          # …/desktop_app
    proj_root = os.path.dirname(pkg_dir)             # …/school-attendance-system
    if proj_root not in sys.path:
        sys.path.insert(0, proj_root)


_ensure_project_root_on_path()

# Now safe to import from the desktop_app package in all execution contexts
from desktop_app.config import DesktopConfig  # noqa: E402
from desktop_app.erp_client import build_erp_navigation_context, erp_client, erp_logger, log_erp_timing  # noqa: E402
from desktop_app.face.config import FaceConfig  # noqa: E402
from desktop_app.face.engine import FaceEngine, format_enrollment_feedback  # noqa: E402
from desktop_app.face.liveness import LivenessSession  # noqa: E402
from desktop_app.face.memory_cache import FaceMemoryCache  # noqa: E402
from desktop_app.erp_cache import ERPCentralCache  # noqa: E402

import re

_UNSUPPORTED_CASHIER_LOGIN_RE = re.compile(
    r"(?:^[A-Za-z0-9_-]+-(?:TM|ACC|LIB)-\d+$|^transport_manager|^accountant|^librarian)",
    re.IGNORECASE,
)


bundle_dir = get_bundle_dir()

app = Flask(
    __name__,
    root_path=bundle_dir,
    template_folder='templates',
    static_folder='static'
)
app.secret_key = DesktopConfig.SECRET_KEY
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Strict',
    SESSION_COOKIE_SECURE=False,  # Running on local loopback http://127.0.0.1:5050
    SEND_FILE_MAX_AGE_DEFAULT=0,
)
API_BASE_URL = DesktopConfig.API_BASE_URL


@app.url_defaults
def _version_static_assets(endpoint, values):
    """Append file-mtime cache-buster (?v=...) so PyWebView/WebView2 never serves stale static JS."""
    if endpoint != 'static' or 'v' in values:
        return
    filename = values.get('filename')
    if not filename:
        return
    try:
        asset_path = os.path.join(app.static_folder or '', filename)
        if os.path.isfile(asset_path):
            values['v'] = int(os.path.getmtime(asset_path))
    except OSError:
        pass


@app.after_request
def _disable_static_js_cache(response):
    """Ensure local WebView2 always revalidates desktop JS/CSS assets instead of keeping 12h HTTP cache."""
    if request.path.startswith('/static/'):
        response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
    return response


def check_local_origin():
    """Security guard for /api/desktop/face/* endpoints:
    Restricts requests to loopback interface and validates Origin/Referer."""
    remote_ip = request.remote_addr
    if remote_ip not in ('127.0.0.1', '::1', 'localhost'):
        return False

    origin = request.headers.get('Origin')
    referer = request.headers.get('Referer')
    allowed_hosts = ('127.0.0.1', 'localhost')

    def is_allowed_url(url_val):
        if not url_val:
            return True  # Local WebView2 requests may omit Origin/Referer on same-origin POST
        from urllib.parse import urlparse
        try:
            parsed = urlparse(url_val)
            return parsed.hostname in allowed_hosts and parsed.port in (5050, None)
        except Exception:
            return False

    return is_allowed_url(origin) and is_allowed_url(referer)


@app.context_processor
def inject_role_flags():
    """Expose server-validated role and ERP entitlement flags to every desktop template."""
    ctx = build_erp_navigation_context()
    ctx["active_path"] = request.path
    return ctx



def check_auth(allowed_roles=None):
    if 'admin_jwt' not in session:
        if session.get('auth_source') == 'ERP_CASHIER' and session.get('erp_jwt'):
            return abort(403)
        if (
            session.get('auth_source') == 'ERP_PLATFORM'
            and session.get('erp_platform_jwt')
            and str(session.get('role', '')).upper() == 'SUPER_ADMIN'
        ):
            # Fail closed: ERP-only platform sessions never gain implicit Attendance privileges
            return abort(403)
        return redirect(url_for('login'))

    role = str(session.get('role', '')).upper()
    if allowed_roles and role not in allowed_roles:
        if role == 'SUPER_ADMIN':
            return redirect(url_for('schools_management'))
        elif role in ('QR_OPERATOR', 'QR_STAFF'):
            return redirect(url_for('qr_display'))
        elif role == 'TEACHER_ADMIN':
            return redirect(url_for('dashboard'))
        return abort(403)
    return None


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()

        legacy_base_url, url_err = erp_client.resolve_legacy_base_url()
        if url_err:
            return render_template('login.html', error=url_err['error']['message'])

        try:
            erp_base_url, _ = erp_client.resolve_erp_base_url()
            erp_logger.info(
                "[ERP_RUNTIME] login legacy_base=%s erp_base=%s",
                legacy_base_url,
                erp_base_url or "<unconfigured>",
            )
            import time as _time
            _t_login = _time.monotonic()
            resp = requests.post(
                f"{legacy_base_url}/api/admin/login",
                json={"username": username, "password": password},
                timeout=30
            )
            log_erp_timing("POST", f"{legacy_base_url}/api/admin/login", resp.status_code, (_time.monotonic() - _t_login) * 1000.0)
            data = resp.json()

            if resp.status_code == 200 and data.get('token'):
                user_info = data.get('user', {})
                role = str(user_info.get('role', 'TEACHER_ADMIN')).upper()
                school_id = user_info.get('school_id')

                session.clear()
                session['admin_jwt'] = data['token']
                session['admin_user'] = user_info
                session['role'] = role
                session['school_id'] = None if role == 'SUPER_ADMIN' else school_id

                # Dynamic role-based routing & ERP session establishment
                if role == 'SUPER_ADMIN':
                    # Platform Super Admin authentication stays strictly isolated from school exchange
                    erp_client.login_platform_super_admin(
                        username=username,
                        password=password,
                        preserve_legacy_super_admin=True,
                    )
                    return redirect(url_for('schools_management'))
                elif role in ('QR_OPERATOR', 'QR_STAFF'):
                    return redirect(url_for('qr_display'))
                else:
                    if school_id:
                        ex_res = erp_client.exchange_legacy_token(
                            legacy_token=data['token'],
                            expected_role=role,
                            expected_school_id=str(school_id),
                        )
                        if ex_res['ok']:
                            eff_access = erp_client.fetch_effective_access(force=True)
                            erp_client.fetch_readiness(force=True)
                            erp_client.preload_central_cache(
                                force=True,
                                access=eff_access,
                                async_stage1=True,
                            )
                    if role == 'TEACHER':
                        return redirect(url_for('desktop_erp.erp_workspace'))
                    return redirect(url_for('dashboard'))
            elif resp.status_code == 401:
                # Never route unsupported ERP roles (e.g. TRANSPORT_MANAGER) through cashier login
                if _UNSUPPORTED_CASHIER_LOGIN_RE.match(username):
                    return render_template(
                        'login.html',
                        error='Unsupported ERP account role: only authorized school admin, teacher, or cashier accounts may sign in.',
                    )

                cashier_res = erp_client.login_cashier(username=username, password=password)
                if cashier_res['ok']:
                    return redirect(url_for('desktop_erp.erp_workspace'))
                if cashier_res['status_code'] == 403 and (cashier_res.get('error') or {}).get('code') == 'UNSUPPORTED_CASHIER_ROLE':
                    return render_template('login.html', error=cashier_res['error']['message'])

                plat_res = erp_client.login_platform_super_admin(
                    username=username,
                    password=password,
                    preserve_legacy_super_admin=False,
                )
                if plat_res['ok']:
                    return redirect(url_for('desktop_erp.platform_console'))

                error_msg = data.get('message') or data.get('error') or 'Invalid login credentials.'
                return render_template('login.html', error=error_msg)
            else:
                error_code = data.get('error', '')
                if error_code == 'school_inactive' or 'inactive' in str(data.get('message', '')).lower():
                    error_msg = "Your school account is currently inactive. Please contact the IndicPro administrator."
                else:
                    error_msg = data.get('message') or data.get('error') or 'Invalid login credentials.'
                return render_template('login.html', error=error_msg)
        except Exception as e:
            return render_template('login.html', error=f"Backend connection error: {str(e)}")

    expired_notice = None
    if request.args.get('expired') == '1':
        expired_notice = 'Your ERP session expired. Please sign in again.'
    return render_template('login.html', error=expired_notice)


@app.route('/register-school', methods=['GET', 'POST'])
def register_school():
    """Public, in-window school-registration flow for the desktop application."""
    if request.method == 'POST':
        registration_data = {
            key: request.form.get(key, '').strip()
            for key in (
                'school_name', 'contact_person_name', 'official_email', 'official_phone',
                'address', 'city', 'state', 'pincode', 'admin_password', 'confirm_admin_password'
            )
        }
        try:
            response = requests.post(
                f"{API_BASE_URL}/api/schools/register",
                json=registration_data,
                timeout=30,
            )
            data = response.json()
            if response.status_code == 201:
                return render_template('register_school.html', confirmation=data)
            return render_template(
                'register_school.html', error=data.get('message') or data.get('error') or 'Registration failed.',
                form_data=registration_data,
            )
        except Exception as e:
            return render_template(
                'register_school.html', error=f"Backend connection error: {str(e)}", form_data=registration_data
            )
    return render_template('register_school.html')


@app.route('/api/desktop/school-username-preview')
def school_username_preview_proxy():
    """Same-window proxy for a backend-generated, non-reserving username preview."""
    school_name = request.args.get('school_name', '').strip()
    try:
        response = requests.get(
            f"{API_BASE_URL}/api/schools/username-preview",
            params={"school_name": school_name},
            timeout=30,
        )
        return jsonify(response.json()), response.status_code
    except Exception as e:
        return jsonify({"error": "backend_unavailable", "message": str(e)}), 503


@app.route('/logout', methods=['GET', 'POST'])
def logout():
    erp_client.logout_erp_sessions()
    school_id = session.get('school_id')
    user_info = session.get('admin_user') if isinstance(session.get('admin_user'), dict) else {}
    ERPCentralCache.clear_school_or_user(
        school_id=str(school_id or ''),
        user_id=str(user_info.get('id') or user_info.get('username') or ''),
    )
    if school_id:
        FaceMemoryCache.clear(school_id)
    session.clear()
    resp = make_response(redirect(url_for('login')))
    resp.headers['Cache-Control'] = 'private, no-store'
    return resp



@app.route('/')
def dashboard():
    auth_redirect = check_auth(allowed_roles=['SUPER_ADMIN', 'TEACHER_ADMIN'])
    if auth_redirect:
        return auth_redirect

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    stats = {"total_teachers": 0, "present_count": 0, "late_count": 0, "absent_count": 0}
    recent_records = []
    error_msg = None
    erp_dashboard = None
    erp_dashboard_error = None

    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime
    today_val = datetime.now().strftime("%Y-%m-%d")
    legacy_base = DesktopConfig.LEGACY_API_BASE_URL

    def fetch_summary():
        return requests.get(f"{legacy_base}/api/admin/attendance/summary", headers=headers, timeout=20)

    def fetch_daily():
        return requests.get(f"{legacy_base}/api/reports/daily?date={today_val}", headers=headers, timeout=20)

    role = str(session.get('role', '')).upper()

    with ThreadPoolExecutor(max_workers=2) as executor:
        f_summary = executor.submit(fetch_summary)
        f_daily   = executor.submit(fetch_daily)

        # Concurrently query ERP school dashboard on the Flask request thread (preserving session context)
        if role == 'TEACHER_ADMIN' and session.get('school_id'):
            if session.get('erp_jwt') or session.get('admin_jwt'):
                erp_client.fetch_effective_access()
                nav_ctx = build_erp_navigation_context()
                if nav_ctx.get('has_school_erp_session') and nav_ctx.get('erp_subscription_valid'):
                    dash_res = erp_client.request("GET", "/api/erp/school/dashboard", scope="school")
                    if dash_res["ok"] and isinstance(dash_res.get("data"), dict):
                        erp_dashboard = dash_res["data"]
                    else:
                        erp_dashboard_error = dash_res.get("error") or {
                            "code": "ERP_DASHBOARD_ERROR",
                            "message": "Unable to load ERP school dashboard.",
                        }
                elif session.get('erp_last_error'):
                    erp_dashboard_error = session.get('erp_last_error')

        try:
            r = f_summary.result()
            if r.status_code == 200:
                stats = r.json().get('summary', r.json())
            elif r.status_code == 403 and r.json().get('error') == 'school_inactive':
                error_msg = "Your school account is currently inactive. Please contact the IndicPro administrator."
        except Exception as e:
            print(f"[Dashboard] summary fetch error: {e}")

        try:
            r_rep = f_daily.result()
            if r_rep.status_code == 200:
                recent_records = r_rep.json().get('records', [])[:10]
        except Exception as e:
            print(f"[Dashboard] daily report fetch error: {e}")

    resp = make_response(
        render_template(
            'dashboard.html',
            user=session.get('admin_user'),
            stats=stats,
            recent_records=recent_records,
            inactive_error=error_msg,
            erp_dashboard=erp_dashboard,
            erp_dashboard_error=erp_dashboard_error,
        )
    )
    resp.headers['Cache-Control'] = 'private, no-store'
    return resp



# --- SUPER ADMIN SCHOOL MANAGEMENT ROUTES ---

@app.route('/schools')
def schools_management():
    auth_redirect = check_auth(allowed_roles=['SUPER_ADMIN'])
    if auth_redirect:
        return auth_redirect

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    status_filter = request.args.get('status', '')
    schools_list = []
    error_msg = None

    try:
        params = {}
        if status_filter:
            params['status'] = status_filter
        r = requests.get(f"{API_BASE_URL}/api/schools", headers=headers, params=params, timeout=30)
        if r.status_code == 200:
            schools_list = r.json().get('schools', [])
        else:
            error_msg = r.json().get('message', 'Failed to fetch schools directory.')
    except Exception as e:
        error_msg = f"Backend communication error: {str(e)}"

    return render_template(
        'schools.html',
        user=session.get('admin_user'),
        schools=schools_list,
        current_status_filter=status_filter,
        error=error_msg
    )


@app.route('/api/desktop/schools/<school_id>/approve', methods=['POST'])
def proxy_approve_school(school_id):
    if 'admin_jwt' not in session or str(session.get('role', '')).upper() != 'SUPER_ADMIN':
        return jsonify({"error": "forbidden", "message": "SUPER_ADMIN permission required."}), 403

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    try:
        r = requests.post(f"{API_BASE_URL}/api/schools/{school_id}/approve", headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": f"Failed to connect to API: {str(e)}"}), 503


@app.route('/api/desktop/schools/<school_id>', methods=['GET'])
def proxy_school_details(school_id):
    """Same-window, SUPER_ADMIN-only proxy for the school details dialog."""
    if 'admin_jwt' not in session or str(session.get('role', '')).upper() != 'SUPER_ADMIN':
        return jsonify({"error": "forbidden", "message": "SUPER_ADMIN permission required."}), 403

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    try:
        r = requests.get(f"{API_BASE_URL}/api/schools/{school_id}", headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": f"Failed to connect to API: {str(e)}"}), 503


@app.route('/api/desktop/schools/<school_id>/reject', methods=['POST'])
def proxy_reject_school(school_id):
    if 'admin_jwt' not in session or str(session.get('role', '')).upper() != 'SUPER_ADMIN':
        return jsonify({"error": "forbidden", "message": "SUPER_ADMIN permission required."}), 403

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    payload = request.get_json() or {}
    try:
        r = requests.post(f"{API_BASE_URL}/api/schools/{school_id}/reject", json=payload, headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": f"Failed to connect to API: {str(e)}"}), 503


@app.route('/api/desktop/schools/<school_id>/deactivate', methods=['POST'])
def proxy_deactivate_school(school_id):
    if 'admin_jwt' not in session or str(session.get('role', '')).upper() != 'SUPER_ADMIN':
        return jsonify({"error": "forbidden", "message": "SUPER_ADMIN permission required."}), 403

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    payload = request.get_json() or {}
    try:
        r = requests.post(f"{API_BASE_URL}/api/schools/{school_id}/deactivate", json=payload, headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": f"Failed to connect to API: {str(e)}"}), 503


@app.route('/api/desktop/schools/<school_id>/reactivate', methods=['POST'])
def proxy_reactivate_school(school_id):
    if 'admin_jwt' not in session or str(session.get('role', '')).upper() != 'SUPER_ADMIN':
        return jsonify({"error": "forbidden", "message": "SUPER_ADMIN permission required."}), 403

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    try:
        r = requests.post(f"{API_BASE_URL}/api/schools/{school_id}/reactivate", headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": f"Failed to connect to API: {str(e)}"}), 503

@app.route('/api/desktop/schools/<school_id>/reset-admin-password', methods=['POST'])
def proxy_reset_admin_password(school_id):
    if 'admin_jwt' not in session or str(session.get('role', '')).upper() != 'SUPER_ADMIN':
        return jsonify({"error": "forbidden", "message": "SUPER_ADMIN permission required."}), 403

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    payload = request.get_json() or {}
    try:
        r = requests.post(f"{API_BASE_URL}/api/schools/{school_id}/reset-admin-password", json=payload, headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": f"Failed to connect to API: {str(e)}"}), 503

@app.route('/api/desktop/schools/<school_id>/teachers', methods=['GET'])
def proxy_get_school_teachers(school_id):
    if 'admin_jwt' not in session or str(session.get('role', '')).upper() != 'SUPER_ADMIN':
        return jsonify({"error": "forbidden", "message": "SUPER_ADMIN permission required."}), 403

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    try:
        r = requests.get(f"{API_BASE_URL}/api/schools/{school_id}/teachers", headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": f"Failed to connect to API: {str(e)}"}), 503


# --- NOTIFICATIONS ROUTES ---

@app.route('/notifications')
def notifications_view():
    auth_redirect = check_auth(allowed_roles=['SUPER_ADMIN'])
    if auth_redirect:
        return auth_redirect
        
    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    schools_list = []
    try:
        r = requests.get(f"{API_BASE_URL}/api/schools", headers=headers, params={"status": "ACTIVE"}, timeout=30)
        if r.status_code == 200:
            schools_list = r.json().get('schools', [])
    except Exception as e:
        pass
        
    return render_template('notifications.html', user=session.get('admin_user'), schools=schools_list)

@app.route('/api/desktop/notifications/preview', methods=['POST'])
def proxy_notification_preview():
    if 'admin_jwt' not in session or str(session.get('role', '')).upper() != 'SUPER_ADMIN':
        return jsonify({"error": "forbidden", "message": "SUPER_ADMIN permission required."}), 403

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    payload = request.get_json() or {}
    try:
        r = requests.post(f"{API_BASE_URL}/api/admin/notifications/preview", json=payload, headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": f"Failed to connect to API: {str(e)}"}), 503

@app.route('/api/desktop/notifications/send', methods=['POST'])
def proxy_notification_send():
    if 'admin_jwt' not in session or str(session.get('role', '')).upper() != 'SUPER_ADMIN':
        return jsonify({"error": "forbidden", "message": "SUPER_ADMIN permission required."}), 403

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    payload = request.get_json() or {}
    try:
        r = requests.post(f"{API_BASE_URL}/api/admin/notifications/send", json=payload, headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": f"Failed to connect to API: {str(e)}"}), 503

@app.route('/api/desktop/notifications/history', methods=['GET'])
def proxy_notification_history():
    if 'admin_jwt' not in session or str(session.get('role', '')).upper() != 'SUPER_ADMIN':
        return jsonify({"error": "forbidden", "message": "SUPER_ADMIN permission required."}), 403

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    try:
        r = requests.get(f"{API_BASE_URL}/api/admin/notifications/history", headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": f"Failed to connect to API: {str(e)}"}), 503


@app.route('/api/desktop/notifications', methods=['GET'])
def proxy_my_notifications():
    if 'admin_jwt' not in session:
        return jsonify({"error": "unauthorized"}), 401

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    try:
        r = requests.get(f"{API_BASE_URL}/api/notifications", headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": f"Failed to connect to API: {str(e)}"}), 503

@app.route('/api/desktop/notifications/<notif_id>/read', methods=['POST'])
def proxy_mark_notification_read(notif_id):
    if 'admin_jwt' not in session:
        return jsonify({"error": "unauthorized"}), 401

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    try:
        r = requests.post(f"{API_BASE_URL}/api/notifications/{notif_id}/read", headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": f"Failed to connect to API: {str(e)}"}), 503

@app.route('/api/desktop/notifications/unread-count', methods=['GET'])
def proxy_unread_count():
    if 'admin_jwt' not in session:
        return jsonify({"error": "unauthorized"}), 401

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    try:
        r = requests.get(f"{API_BASE_URL}/api/notifications/unread-count", headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": f"Failed to connect to API: {str(e)}"}), 503

@app.route('/api/desktop/notifications/mark-all-read', methods=['POST'])
def proxy_mark_all_read():
    if 'admin_jwt' not in session:
        return jsonify({"error": "unauthorized"}), 401

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    try:
        r = requests.post(f"{API_BASE_URL}/api/notifications/mark-all-read", headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": f"Failed to connect to API: {str(e)}"}), 503

@app.route('/api/desktop/audit/logs', methods=['GET'])
def proxy_audit_logs():
    if 'admin_jwt' not in session: return jsonify({"error": "unauthorized"}), 401
    try:
        headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
        r = requests.get(f"{API_BASE_URL}/api/admin/audit/logs", params=request.args, headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": str(e)}), 503

@app.route('/api/desktop/audit/stats', methods=['GET'])
def proxy_audit_stats():
    if 'admin_jwt' not in session: return jsonify({"error": "unauthorized"}), 401
    try:
        headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
        r = requests.get(f"{API_BASE_URL}/api/admin/audit/stats", headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": str(e)}), 503

@app.route('/api/desktop/audit/export/excel', methods=['GET'])
def proxy_audit_export_excel():
    """Forward audit Excel export to backend, streaming binary response back."""
    if 'admin_jwt' not in session:
        return jsonify({"error": "unauthorized"}), 401
    if str(session.get('role', '')).upper() != 'SUPER_ADMIN':
        return jsonify({"error": "forbidden", "message": "SUPER_ADMIN required."}), 403
    try:
        headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
        r = requests.get(
            f"{API_BASE_URL}/api/admin/audit/export/excel",
            params=request.args,
            headers=headers,
            timeout=120,
            stream=True,
        )
        if r.status_code != 200:
            return jsonify({"error": "export_failed", "message": r.text}), r.status_code
        resp = make_response(r.content)
        resp.headers['Content-Type'] = r.headers.get(
            'Content-Type',
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        resp.headers['Content-Disposition'] = r.headers.get(
            'Content-Disposition',
            'attachment; filename="audit_logs.xlsx"'
        )
        resp.headers['Content-Length'] = len(r.content)
        return resp
    except Exception as e:
        return jsonify({"error": str(e)}), 503


@app.route('/api/desktop/audit/export/pdf', methods=['GET'])
def proxy_audit_export_pdf():
    """Forward audit PDF export to backend, streaming binary response back."""
    if 'admin_jwt' not in session:
        return jsonify({"error": "unauthorized"}), 401
    if str(session.get('role', '')).upper() != 'SUPER_ADMIN':
        return jsonify({"error": "forbidden", "message": "SUPER_ADMIN required."}), 403
    try:
        headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
        r = requests.get(
            f"{API_BASE_URL}/api/admin/audit/export/pdf",
            params=request.args,
            headers=headers,
            timeout=120,
            stream=True,
        )
        if r.status_code != 200:
            return jsonify({"error": "export_failed", "message": r.text}), r.status_code
        resp = make_response(r.content)
        resp.headers['Content-Type'] = r.headers.get('Content-Type', 'application/pdf')
        resp.headers['Content-Disposition'] = r.headers.get(
            'Content-Disposition',
            'attachment; filename="audit_logs.pdf"'
        )
        resp.headers['Content-Length'] = len(r.content)
        return resp
    except Exception as e:
        return jsonify({"error": str(e)}), 503


@app.route('/audit')
def audit_dashboard():
    auth_redirect = check_auth(allowed_roles=['SUPER_ADMIN'])
    if auth_redirect: return auth_redirect
    return render_template('audit.html', user=session.get('admin_user'))

@app.route('/teacher-notifications')
def teacher_notifications():
    # Only Teacher Admins (or possibly Super Admins) can see this page
    auth_redirect = check_auth(allowed_roles=['SUPER_ADMIN', 'TEACHER_ADMIN'])
    if auth_redirect:
        return auth_redirect
    return render_template('teacher_notifications.html', user=session.get('admin_user'))

# --- OPERATIONAL DESKTOP ROUTES ---

@app.route('/qr')
def qr_display():
    auth_redirect = check_auth(allowed_roles=['SUPER_ADMIN', 'TEACHER_ADMIN', 'QR_OPERATOR', 'QR_STAFF'])
    if auth_redirect:
        return auth_redirect
    return render_template('qr_display.html', user=session.get('admin_user'))


@app.route('/api/qr/generate', methods=['POST'])
def generate_qr_proxy():
    if 'admin_jwt' not in session:
        return jsonify({"error": "Unauthorized"}), 401

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    payload = request.get_json() or {}

    try:
        r = requests.post(f"{API_BASE_URL}/api/qr/generate", json=payload, headers=headers, timeout=30)
        try:
            return jsonify(r.json()), r.status_code
        except Exception:
            return (r.text, r.status_code, {'Content-Type': 'application/json'})
    except Exception as e:
        return jsonify({"error": f"Failed to connect to API: {str(e)}"}), 503


# ── FACE ATTENDANCE & BIOMETRIC ROUTES ───────────────────────────────────────

_liveness_sessions = {}

@app.route('/face')
def face_kiosk():
    """Face Attendance Kiosk Terminal (Teacher Admin and QR Operator/Staff only)."""
    auth_redirect = check_auth(allowed_roles=['TEACHER_ADMIN', 'QR_OPERATOR', 'QR_STAFF'])
    if auth_redirect:
        return auth_redirect

    school_id = session.get('school_id')
    token = session.get('admin_jwt')

    # Load biometrics into process RAM when /face is opened (not on login)
    count, err = FaceMemoryCache.load_embeddings(school_id, token, API_BASE_URL)
    cache_status = FaceMemoryCache.get_status(school_id)

    return render_template(
        'face.html',
        user=session.get('admin_user'),
        cache_status=cache_status,
        cooldown_seconds=FaceConfig.KIOSK_COOLDOWN_SECONDS
    )


@app.route('/api/desktop/face/refresh-cache', methods=['POST'])
def refresh_face_cache():
    """Manual sync button to re-fetch embeddings into process RAM."""
    if not check_local_origin():
        return jsonify({"error": "forbidden", "message": "Loopback origin required"}), 403

    auth_err = check_auth(allowed_roles=['TEACHER_ADMIN', 'QR_OPERATOR', 'QR_STAFF'])
    if auth_err:
        return jsonify({"error": "unauthorized"}), 401

    school_id = session.get('school_id')
    token = session.get('admin_jwt')
    count, err = FaceMemoryCache.load_embeddings(school_id, token, API_BASE_URL)
    status = FaceMemoryCache.get_status(school_id)
    return jsonify({
        "success": count > 0,
        "count": count,
        "error": err,
        "status": status
    })


@app.route('/api/desktop/face/process-frame', methods=['POST'])
def process_face_frame():
    """
    In-memory frame processing for kiosk attendance matching and liveness verification.
    Guarantees zero disk writes and loopback origin validation.
    """
    if not check_local_origin():
        return jsonify({"error": "forbidden", "message": "Loopback origin required"}), 403

    if 'admin_jwt' not in session:
        return jsonify({"error": "unauthorized"}), 401

    role = str(session.get('role', '')).upper()
    if role not in ('TEACHER_ADMIN', 'ADMIN', 'QR_OPERATOR', 'QR_STAFF'):
        return jsonify({"error": "forbidden"}), 403

    data = request.get_json(silent=True) or {}
    frame_b64 = data.get('frame')
    client_sess_id = data.get('session_id', 'default_kiosk')
    reset_liv = data.get('reset_liveness', False)

    engine = FaceEngine.get_instance()

    # 1. Base64 & Frame Size Validation
    frame, err = engine.decode_frame(frame_b64)
    if err:
        return jsonify({"status": "error", "message": err}), 400

    # 2. Single Face Enforcement (Exactly 1 face)
    face, det_status, det_msg = engine.detect_single_face(frame)
    if det_status != 'ok':
        return jsonify({"status": det_status, "message": det_msg})

    # 3. Blur Check (evaluated on face ROI to ignore plain blank backgrounds)
    is_sharp, blur_var = engine.check_blur(frame, face=face)
    if not is_sharp:
        return jsonify({
            "status": "blurry",
            "message": "Image blurry. Please hold still facing the camera."
        })

    # 4. Extract 128-dim normalized embedding in RAM
    landmarks = face[4:14]
    embedding = engine.extract_embedding(frame, face)

    # 5. Local Memory Match
    school_id = session.get('school_id')
    match_result = FaceMemoryCache.match(school_id, embedding)

    # 6. Liveness Evaluation with Candidate Identity Lock
    if reset_liv or client_sess_id not in _liveness_sessions:
        _liveness_sessions[client_sess_id] = LivenessSession(target_direction='LEFT')

    liv_session = _liveness_sessions[client_sess_id]
    candidate_id = match_result.get('teacher_id') if match_result.get('status') == 'matched' else None
    liv_result = liv_session.evaluate_frame(landmarks, embedding, candidate_id)

    response_payload = {
        "status": match_result.get("status"),
        "message": match_result.get("message"),
        "score": match_result.get("score"),
        "teacher_id": match_result.get("teacher_id"),
        "teacher_code": match_result.get("teacher_code"),
        "name": match_result.get("name"),
        "landmarks": landmarks.tolist(),
        "liveness": liv_result
    }
    return jsonify(response_payload)


@app.route('/api/desktop/face/attendance', methods=['POST'])
def record_face_attendance():
    """Forwards verified local face attendance match to remote backend API."""
    if not check_local_origin():
        return jsonify({"error": "forbidden", "message": "Loopback origin required"}), 403

    if 'admin_jwt' not in session:
        return jsonify({"error": "unauthorized"}), 401

    data = request.get_json(silent=True) or {}
    teacher_id = data.get('teacher_id')
    mode = data.get('mode', 'IN').upper()
    score = data.get('score', 0.0)
    liveness = data.get('liveness', True)

    if not teacher_id:
        return jsonify({"error": "invalid_request", "message": "teacher_id is required"}), 400

    headers = {
        "Authorization": f"Bearer {session['admin_jwt']}",
        "Content-Type": "application/json"
    }
    school_id = session.get('school_id')
    payload = {
        "teacher_id": teacher_id,
        "school_id": school_id,
        "mode": mode,
        "score": score,
        "liveness": liveness
    }

    print(f"[FACE_ATTENDANCE] Submitting to {API_BASE_URL}/api/attendance/face: {payload}")
    try:
        r = requests.post(
            f"{API_BASE_URL}/api/attendance/face",
            json=payload,
            headers=headers,
            timeout=15
        )
        print(f"[FACE_ATTENDANCE] Backend response HTTP {r.status_code}: {r.text}")
        try:
            resp_body = r.json()
        except Exception:
            resp_body = {"status": r.status_code, "text": r.text}
        return jsonify(resp_body), r.status_code
    except Exception as e:
        print(f"[FACE_ATTENDANCE] Backend connection error: {e}")
        return jsonify({"error": "backend_unavailable", "message": str(e)}), 503


@app.route('/api/desktop/face/check-frame', methods=['POST'])
def check_enroll_frame():
    """Lightweight single-frame quality check for progressive enrollment."""
    if not check_local_origin():
        return jsonify({"error": "forbidden", "message": "Loopback origin required"}), 403

    if 'admin_jwt' not in session:
        return jsonify({"error": "unauthorized"}), 401

    role = str(session.get('role', '')).upper()
    if role not in ('TEACHER_ADMIN', 'ADMIN'):
        return jsonify({"error": "forbidden"}), 403

    data = request.get_json(silent=True) or {}
    frame_b64 = data.get('frame')
    frame_num = data.get('frame_num', 0)

    engine = FaceEngine.get_instance()
    frame, err = engine.decode_frame(frame_b64)
    if err or frame is None:
        return jsonify({"valid": False, "status": "invalid", "message": err or "Decode failed"})

    face, det_status, det_msg = engine.detect_single_face(frame)
    is_sharp, blur_var = engine.check_blur(frame, face=face)

    face_w = int(face[2]) if face is not None else 0
    face_h = int(face[3]) if face is not None else 0

    if FaceConfig.DEBUG_METRICS:
        status_label = 'PASS' if (is_sharp and det_status == 'ok') else ('BLURRY' if not is_sharp else det_status.upper())
        print(f"[FACE_METRICS] Frame #{frame_num}: blur={blur_var:.1f} (thresh={FaceConfig.BLUR_THRESHOLD:.0f}), "
              f"face={'found' if face is not None else 'none'} ({face_w}x{face_h}px, min={FaceConfig.MIN_FACE_WIDTH}px), "
              f"result={status_label}")

    if not is_sharp:
        return jsonify({
            "valid": False,
            "status": "blurry",
            "blur_score": round(blur_var, 1),
            "face_width": face_w,
            "face_height": face_h,
            "message": f"Image blurry (score: {blur_var:.1f}, min: {FaceConfig.BLUR_THRESHOLD:.0f}). Please hold still."
        })

    if det_status != 'ok':
        return jsonify({
            "valid": False,
            "status": det_status,
            "blur_score": round(blur_var, 1),
            "face_width": face_w,
            "face_height": face_h,
            "message": det_msg
        })

    return jsonify({
        "valid": True,
        "status": "ok",
        "blur_score": round(blur_var, 1),
        "face_width": face_w,
        "face_height": face_h,
        "message": "Quality frame passed"
    })


@app.route('/api/desktop/face/enroll', methods=['POST'])
def enroll_teacher_face():
    """Processes candidate frames, averages & normalizes embedding, calls backend /api/face/enroll."""
    if not check_local_origin():
        return jsonify({"error": "forbidden", "message": "Loopback origin required"}), 403

    if 'admin_jwt' not in session:
        return jsonify({"error": "unauthorized"}), 401

    role = str(session.get('role', '')).upper()
    if role not in ('TEACHER_ADMIN', 'ADMIN'):
        return jsonify({"error": "forbidden", "message": "Only TEACHER_ADMIN can enroll face data"}), 403

    data = request.get_json(silent=True) or {}
    teacher_id = data.get('teacher_id')
    consent = data.get('consent', False)
    frames_b64 = data.get('frames', [])

    if not teacher_id:
        return jsonify({"error": "invalid_request", "message": "teacher_id is required"}), 400

    if not consent:
        return jsonify({
            "error": "consent_required",
            "message": "Explicit consent is legally required to enroll biometric templates"
        }), 400

    total_frames = len(frames_b64)
    if total_frames < FaceConfig.MIN_ENROLL_FRAMES:
        return jsonify({
            "error": "insufficient_frames",
            "message": f"At least {FaceConfig.MIN_ENROLL_FRAMES} frames are required for enrollment (received {total_frames})"
        }), 400

    engine = FaceEngine.get_instance()
    extracted_vectors = []
    frame_metrics = []
    rejection_counts = {
        "blurry": 0,
        "face_too_small": 0,
        "no_face": 0,
        "multiple_faces": 0,
        "similarity_low": 0,
        "invalid": 0
    }

    for idx, f_b64 in enumerate(frames_b64):
        frame, err = engine.decode_frame(f_b64)
        if err or frame is None:
            rejection_counts["invalid"] += 1
            frame_metrics.append({"index": idx + 1, "status": "invalid", "error": err or "Decode error"})
            continue

        face, det_status, det_msg = engine.detect_single_face(frame)
        is_sharp, blur_var = engine.check_blur(frame, face=face)
        fw = int(face[2]) if face is not None else 0
        fh = int(face[3]) if face is not None else 0

        metric_entry = {
            "index": idx + 1,
            "blur_score": round(blur_var, 1),
            "face_width": fw,
            "face_height": fh,
            "status": "passed"
        }

        if not is_sharp:
            rejection_counts["blurry"] += 1
            metric_entry["status"] = "blurry"
            frame_metrics.append(metric_entry)
            if FaceConfig.DEBUG_METRICS:
                print(f"[FACE_METRICS] Enroll Frame #{idx+1}: blur={blur_var:.1f} < {FaceConfig.BLUR_THRESHOLD:.0f} (BLURRY)")
            continue

        if det_status != 'ok':
            rejection_counts[det_status] = rejection_counts.get(det_status, 0) + 1
            metric_entry["status"] = det_status
            frame_metrics.append(metric_entry)
            if FaceConfig.DEBUG_METRICS:
                print(f"[FACE_METRICS] Enroll Frame #{idx+1}: face_status={det_status} ({fw}x{fh}px)")
            continue

        emb = engine.extract_embedding(frame, face)
        extracted_vectors.append(emb)
        frame_metrics.append(metric_entry)
        if FaceConfig.DEBUG_METRICS:
            print(f"[FACE_METRICS] Enroll Frame #{idx+1}: PASSED (blur={blur_var:.1f}, size={fw}x{fh}px)")

    # Vector similarity check & mean calculation
    mean_vector, proc_err, sim_details = engine.process_enrollment_vectors(extracted_vectors)
    if sim_details and sim_details.get("rejected_similarity_count", 0) > 0:
        rejection_counts["similarity_low"] += sim_details["rejected_similarity_count"]

    passed_count = len(sim_details.get("valid_indices", [])) if (sim_details and sim_details.get("valid_indices")) else len(extracted_vectors)

    if proc_err or mean_vector is None or passed_count < FaceConfig.MIN_ENROLL_FRAMES:
        feedback_msg, guidance_str = format_enrollment_feedback(
            total=total_frames,
            counts=rejection_counts,
            valid_count=passed_count,
            min_needed=FaceConfig.MIN_ENROLL_FRAMES
        )
        return jsonify({
            "error": "quality_check_failed",
            "message": feedback_msg,
            "rejection_counts": rejection_counts,
            "total_frames": total_frames,
            "passed_frames": passed_count,
            "guidance": guidance_str,
            "frame_metrics": frame_metrics
        }), 400

    headers = {
        "Authorization": f"Bearer {session['admin_jwt']}",
        "Content-Type": "application/json"
    }
    backend_payload = {
        "teacher_id": teacher_id,
        "embedding": mean_vector,
        "consent": True
    }

    try:
        r = requests.post(
            f"{API_BASE_URL}/api/face/enroll",
            json=backend_payload,
            headers=headers,
            timeout=15
        )
        if r.status_code in (200, 201):
            school_id = session.get('school_id')
            token = session.get('admin_jwt')
            FaceMemoryCache.load_embeddings(school_id, token, API_BASE_URL)
            return jsonify({
                "success": True,
                "message": "Face biometric template enrolled successfully",
                "passed_frames": passed_count,
                "total_frames": total_frames,
                "frame_metrics": frame_metrics
            })
        else:
            return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": "backend_unavailable", "message": str(e)}), 503


@app.route('/api/desktop/face/delete/<teacher_id>', methods=['DELETE', 'POST'])
def delete_teacher_face(teacher_id):
    """Deletes face biometric template from backend and purges from process RAM."""
    if not check_local_origin():
        return jsonify({"error": "forbidden", "message": "Loopback origin required"}), 403

    if 'admin_jwt' not in session:
        return jsonify({"error": "unauthorized"}), 401

    role = str(session.get('role', '')).upper()
    if role not in ('TEACHER_ADMIN', 'ADMIN'):
        return jsonify({"error": "forbidden", "message": "Only TEACHER_ADMIN can delete face data"}), 403

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    try:
        r = requests.delete(f"{API_BASE_URL}/api/face/{teacher_id}", headers=headers, timeout=12)
        # Immediate RAM cache refresh
        school_id = session.get('school_id')
        token = session.get('admin_jwt')
        FaceMemoryCache.load_embeddings(school_id, token, API_BASE_URL)
        return jsonify({"success": True, "message": "Face biometric template removed successfully"}), r.status_code
    except Exception as e:
        return jsonify({"error": "backend_unavailable", "message": str(e)}), 503


@app.route('/teachers')
def teachers():

    auth_redirect = check_auth(allowed_roles=['SUPER_ADMIN', 'TEACHER_ADMIN'])
    if auth_redirect:
        return auth_redirect

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    teachers_list = []
    error_msg = None

    try:
        r = requests.get(f"{API_BASE_URL}/api/teachers", headers=headers, timeout=30)
        if r.status_code == 200:
            data = r.json()
            teachers_list = data.get('data', data.get('teachers', []))
        elif r.status_code == 403 and r.json().get('error') == 'school_inactive':
            error_msg = "Your school account is currently inactive. Please contact the IndicPro administrator."

        # Synchronize face biometric enrollment status for each teacher
        try:
            rf = requests.get(f"{API_BASE_URL}/api/face/embeddings", headers=headers, timeout=10)
            if rf.status_code == 200:
                face_data = rf.json().get('data') or rf.json().get('embeddings') or []
                enrolled_ids = {str(item.get('teacher_id')) for item in face_data}
                for t in teachers_list:
                    t['is_face_enrolled'] = str(t.get('id')) in enrolled_ids
            else:
                for t in teachers_list:
                    t['is_face_enrolled'] = False
        except Exception:
            for t in teachers_list:
                t['is_face_enrolled'] = False

    except Exception as e:
        print(f"Error fetching teachers: {e}")

    return render_template('teachers.html', user=session.get('admin_user'), teachers=teachers_list, inactive_error=error_msg)


@app.route('/api/desktop/teachers', methods=['POST'])
def proxy_create_teacher():
    """
    Desktop-internal proxy: POST /api/desktop/teachers
    Injects the session JWT so the backend RBAC can authenticate the caller.
    The JS in teachers.html calls this instead of the backend directly.
    """
    if 'admin_jwt' not in session:
        return jsonify({"error": "unauthorized", "message": "Not logged in."}), 401
    headers = {
        "Authorization": f"Bearer {session['admin_jwt']}",
        "Content-Type": "application/json",
    }
    payload = request.get_json(silent=True) or {}
    try:
        r = requests.post(f"{API_BASE_URL}/api/teachers", json=payload, headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": "backend_unavailable", "message": str(e)}), 503


@app.route('/api/desktop/teachers/<teacher_id>', methods=['GET', 'PUT'])
def proxy_teacher_detail(teacher_id):
    """Desktop proxy for GET and PUT on a single teacher record."""
    if 'admin_jwt' not in session:
        return jsonify({"error": "unauthorized", "message": "Not logged in."}), 401
    headers = {
        "Authorization": f"Bearer {session['admin_jwt']}",
        "Content-Type": "application/json",
    }
    url = f"{API_BASE_URL}/api/teachers/{teacher_id}"
    try:
        if request.method == 'GET':
            r = requests.get(url, headers=headers, timeout=30)
        else:
            payload = request.get_json(silent=True) or {}
            r = requests.put(url, json=payload, headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": "backend_unavailable", "message": str(e)}), 503

@app.route('/api/desktop/teachers/<teacher_id>/reset-password', methods=['POST'])
def proxy_reset_teacher_password(teacher_id):
    """Desktop proxy for POST on password reset."""
    if 'admin_jwt' not in session:
        return jsonify({"error": "unauthorized", "message": "Not logged in."}), 401
    headers = {
        "Authorization": f"Bearer {session['admin_jwt']}",
        "Content-Type": "application/json",
    }
    url = f"{API_BASE_URL}/api/teachers/{teacher_id}/reset-password"
    payload = request.get_json(silent=True) or {}
    try:
        r = requests.post(url, json=payload, headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": "backend_unavailable", "message": str(e)}), 503

@app.route('/api/desktop/school-profile', methods=['GET'])
def proxy_school_profile():
    if 'admin_jwt' not in session:
        return jsonify({"error": "unauthorized", "message": "Not logged in."}), 401
    headers = {
        "Authorization": f"Bearer {session['admin_jwt']}",
        "Content-Type": "application/json",
    }
    try:
        r = requests.get(f"{API_BASE_URL}/api/admin/school-profile", headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": "backend_unavailable", "message": str(e)}), 503


@app.route('/reports')
def reports():
    auth_redirect = check_auth(allowed_roles=['SUPER_ADMIN', 'TEACHER_ADMIN'])
    if auth_redirect:
        return auth_redirect
    return render_template('reports.html', user=session.get('admin_user'))

@app.route('/api/desktop/reports', methods=['GET'])
def proxy_reports():
    if 'admin_jwt' not in session:
        return jsonify({"error": "unauthorized", "message": "Not logged in."}), 401
    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    
    if start_date and end_date:
        url = f"{API_BASE_URL}/api/reports/range"
    elif request.args.get('date'):
        url = f"{API_BASE_URL}/api/reports/daily"
    elif request.args.get('month'):
        url = f"{API_BASE_URL}/api/reports/monthly"
    else:
        return jsonify({"error": "invalid_request", "message": "Missing date parameters"}), 400
        
    try:
        r = requests.get(url, headers=headers, params=request.args, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": "backend_unavailable", "message": str(e)}), 503


@app.route('/api/desktop/timing-settings', methods=['GET', 'POST'])
def proxy_timing_settings():
    if 'admin_jwt' not in session:
        return jsonify({"error": "unauthorized", "message": "Not logged in."}), 401
    headers = {
        "Authorization": f"Bearer {session['admin_jwt']}",
        "Content-Type": "application/json",
    }
    url = f"{API_BASE_URL}/api/admin/timing-settings"
    try:
        if request.method == 'GET':
            r = requests.get(url, headers=headers, params=request.args, timeout=30)
        else:
            payload = request.get_json(silent=True) or {}
            r = requests.post(url, json=payload, headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": "backend_unavailable", "message": str(e)}), 503

@app.route('/api/desktop/attendance/auto-finalize', methods=['POST'])
def proxy_auto_finalize():
    if 'admin_jwt' not in session:
        return jsonify({"error": "unauthorized", "message": "Not logged in."}), 401
    headers = {
        "Authorization": f"Bearer {session['admin_jwt']}",
        "Content-Type": "application/json",
    }
    url = f"{API_BASE_URL}/api/admin/attendance/auto-finalize"
    payload = request.get_json(silent=True) or {}
    try:
        r = requests.post(url, json=payload, headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": "backend_unavailable", "message": str(e)}), 503

@app.route('/api/desktop/attendance/special', methods=['POST'])
def proxy_special_attendance():
    if 'admin_jwt' not in session:
        return jsonify({"error": "unauthorized", "message": "Not logged in."}), 401
    headers = {
        "Authorization": f"Bearer {session['admin_jwt']}",
        "Content-Type": "application/json",
    }
    url = f"{API_BASE_URL}/api/admin/attendance/special"
    payload = request.get_json(silent=True) or {}
    try:
        r = requests.post(url, json=payload, headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": "backend_unavailable", "message": str(e)}), 503

@app.route('/api/desktop/teachers/<teacher_id>/timing', methods=['POST', 'DELETE'])
def proxy_teacher_timing(teacher_id):
    if 'admin_jwt' not in session:
        return jsonify({"error": "unauthorized", "message": "Not logged in."}), 401
    headers = {
        "Authorization": f"Bearer {session['admin_jwt']}",
        "Content-Type": "application/json",
    }
    url = f"{API_BASE_URL}/api/admin/teachers/{teacher_id}/timing"
    try:
        if request.method == 'POST':
            payload = request.get_json(silent=True) or {}
            r = requests.post(url, json=payload, headers=headers, timeout=30)
        elif request.method == 'DELETE':
            r = requests.delete(url, headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": "backend_unavailable", "message": str(e)}), 503

@app.route('/api/desktop/timing-history', methods=['GET'])
def proxy_timing_history():
    if 'admin_jwt' not in session:
        return jsonify({"error": "unauthorized", "message": "Not logged in."}), 401
    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    url = f"{API_BASE_URL}/api/admin/timing-history"
    try:
        r = requests.get(url, headers=headers, params=request.args, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": "backend_unavailable", "message": str(e)}), 503


@app.route('/settings')
def settings():
    auth_redirect = check_auth(allowed_roles=['SUPER_ADMIN', 'TEACHER_ADMIN'])
    if auth_redirect:
        return auth_redirect
        
    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    teachers_list = []
    
    try:
        r = requests.get(f"{API_BASE_URL}/api/teachers?limit=1000", headers=headers, timeout=30)
        if r.status_code == 200:
            data = r.json()
            teachers_list = data.get('data', data.get('teachers', []))
    except Exception as e:
        print(f"Error fetching teachers for settings: {e}")

    return render_template('settings.html', user=session.get('admin_user'), teachers=teachers_list)

@app.route('/change-password')
def change_password():
    auth_redirect = check_auth(allowed_roles=['SUPER_ADMIN', 'TEACHER_ADMIN'])
    if auth_redirect:
        return auth_redirect
    return render_template('change_password.html', user=session.get('admin_user'))

@app.route('/api/desktop/change-password', methods=['POST'])
def proxy_change_password():
    if 'admin_jwt' not in session:
        return jsonify({"error": "unauthorized", "message": "Not logged in."}), 401
        
    headers = {
        "Authorization": f"Bearer {session['admin_jwt']}",
        "Content-Type": "application/json"
    }
    payload = request.get_json(silent=True) or {}
    
    try:
        r = requests.post(f"{API_BASE_URL}/api/auth/change-password", json=payload, headers=headers, timeout=30)
        return jsonify(r.json()), r.status_code
    except Exception as e:
        return jsonify({"error": "backend_unavailable", "message": f"Backend communication error: {str(e)}"}), 503


@app.route('/api/desktop/save-file', methods=['POST'])
def save_file():
    """
    Receives a base64-encoded file from the JS frontend and returns it
    as a proper HTTP download response — works in both browser and PyWebView.
    """
    if 'admin_jwt' not in session:
        return jsonify({"error": "unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    form_data = request.form or {}
    
    filename  = body.get('filename') or form_data.get('filename') or 'download'
    b64data   = body.get('data') or form_data.get('data') or ''
    mime_type = body.get('mime_type') or form_data.get('mime_type') or 'application/octet-stream'

    try:
        file_bytes = base64.b64decode(b64data)
    except Exception as e:
        return jsonify({"error": "invalid_data", "message": str(e)}), 400

    response = make_response(file_bytes)
    response.headers['Content-Type'] = mime_type
    response.headers['Content-Disposition'] = f'attachment; filename="{filename}"'
    response.headers['Content-Length'] = len(file_bytes)
    return response



from desktop_app.erp_routes import desktop_erp_bp  # noqa: E402
app.register_blueprint(desktop_erp_bp)


def run_desktop_app():
    port = 5050
    print(f"Starting IndicPro Desktop Portal on http://127.0.0.1:{port}")
    _leg, _ = erp_client.resolve_legacy_base_url()
    _erp, _erp_err = erp_client.resolve_erp_base_url()
    erp_logger.info(
        "[ERP_RUNTIME] portal=http://127.0.0.1:%s legacy_base=%s erp_base=%s",
        port,
        _leg or API_BASE_URL,
        _erp or (_erp_err or {}).get("error", {}).get("code", "<invalid>"),
    )

    # Health check — check if backend is reachable, but DO NOT exit if it is not.
    # The login page UI will handle and show backend connection errors gracefully.
    try:
        health_resp = requests.get(f"{API_BASE_URL}/api/health", timeout=3)
        health_resp.raise_for_status()
    except Exception as e:
        print(f"WARNING: Backend API at {API_BASE_URL} is unavailable on startup. UI will show error. Details: {e}")

    if _erp:
        try:
            erp_ready_resp = requests.get(f"{_erp}/api/erp/ready", timeout=2)
            if erp_ready_resp.status_code != 200:
                print(
                    f"WARNING: ERP service at {_erp} returned HTTP {erp_ready_resp.status_code}. "
                    "Staff Attendance remains active; use Reconnect ERP after backend recovery."
                )
        except Exception as e:
            print(
                f"WARNING: ERP service at {_erp} is unreachable on startup ({type(e).__name__}). "
                "For staging, verify SSH tunnel on 127.0.0.1:15001 -> VPS 127.0.0.1:5001. "
                "Staff Attendance remains active; use Reconnect ERP once connected."
            )
    elif _erp_err:
        print(f"WARNING: ERP URL configuration issue: {_erp_err.get('error', {}).get('message')}")

    # Always try PyWebView first — works in both dev and frozen EXE.
    try:
        import webview
        try:
            webview.settings['ALLOW_DOWNLOADS'] = True
        except Exception:
            pass

        # class JsApi:
        #     def __init__(self):
        #         self.window = None

        #     def save_base64_file(self, b64data, filename):
        #         import base64
        #         try:
        #             result = self.window.create_file_dialog(
        #                 webview.SAVE_DIALOG, 
        #                 save_filename=filename
        #             )
        #             if not result:
        #                 return {"cancelled": True}
                    
        #             save_path = result[0] if isinstance(result, (list, tuple)) else result
                    
        #             if ',' in b64data:
        #                 b64data = b64data.split(',')[1]
                        
        #             file_bytes = base64.b64decode(b64data)
        #             with open(save_path, 'wb') as f:
        #                 f.write(file_bytes)
                        
        #             return {"ok": True, "path": save_path}
        #         except Exception as e:
        #             import traceback
        #             traceback.print_exc()
        #             return {"error": str(e)}

        # api = JsApi()


        class JsApi:
            def save_base64_file(self, b64data, filename):
                import base64, traceback
                try:
                    win = webview.windows[0]
                    try:
                        dialog_type = webview.FileDialog.SAVE   # pywebview 5.x/6.x
                    except AttributeError:
                        dialog_type = webview.SAVE_DIALOG       # purana version
                    result = win.create_file_dialog(dialog_type, save_filename=filename)
                    if not result:
                        return {"cancelled": True}
                    save_path = result[0] if isinstance(result, (list, tuple)) else result

                    if ',' in b64data:
                        b64data = b64data.split(',', 1)[1]
                    with open(save_path, 'wb') as f:
                        f.write(base64.b64decode(b64data))
                    return {"ok": True, "path": str(save_path)}
                except Exception as e:
                    traceback.print_exc()
                    return {"error": str(e)}

        api = JsApi()







        from desktop_app.config import DesktopConfig
        import threading
        import urllib.request
        import time as _time

        def _start_flask():
            """Run the desktop Flask app in a background daemon thread."""
            app.run(
                host='127.0.0.1',
                port=port,
                debug=False,
                use_reloader=False,
                threaded=True,
            )

        flask_thread = threading.Thread(target=_start_flask, name='DesktopFlaskThread', daemon=True)
        flask_thread.start()

        # Wait for the Flask server to be ready before opening the window.
        deadline = _time.monotonic() + 15
        while _time.monotonic() < deadline:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/login", timeout=1)
                break
            except Exception:
                _time.sleep(0.2)

        window = webview.create_window(
            DesktopConfig.APP_TITLE,
            f"http://127.0.0.1:{port}/login",
            width=DesktopConfig.WINDOW_WIDTH,
            height=DesktopConfig.WINDOW_HEIGHT,
            resizable=True,
            min_size=(900, 600),
            js_api=api
        )
        # api.window = window
        webview.start()
        return  # PyWebView loop exited — app is closing.

    except Exception as e:
        print(f"[desktop] PyWebView unavailable ({e}), falling back to browser mode...")

    # Fallback: open in the system default browser (no PyWebView).
    import threading
    import webbrowser
    import urllib.request
    import time as _time

    url = f"http://127.0.0.1:{port}/login"

    def _open_browser():
        for _ in range(60):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/login", timeout=1)
                break
            except Exception:
                _time.sleep(0.25)
        webbrowser.open(url)

    t = threading.Thread(target=_open_browser, daemon=True)
    t.start()
    print(f"IndicPro Desktop Portal opening at {url}")
    app.run(host='127.0.0.1', port=port, debug=False, use_reloader=False, threaded=True)


if __name__ == '__main__':
    run_desktop_app()
