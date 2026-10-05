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


bundle_dir = get_bundle_dir()
template_dir = os.path.join(bundle_dir, 'templates')
static_dir = os.path.join(bundle_dir, 'static')

app = Flask(
    __name__,
    template_folder=template_dir,
    static_folder=static_dir
)
app.secret_key = DesktopConfig.SECRET_KEY
API_BASE_URL = DesktopConfig.API_BASE_URL


@app.context_processor
def inject_role_flags():
    """Expose server-validated role flags to every desktop template."""
    return {"is_super_admin": str(session.get('role', '')).upper() == 'SUPER_ADMIN'}


def check_auth(allowed_roles=None):
    if 'admin_jwt' not in session:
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

        try:
            resp = requests.post(
                f"{API_BASE_URL}/api/admin/login",
                json={"username": username, "password": password},
                timeout=30
            )
            data = resp.json()

            if resp.status_code == 200 and data.get('token'):
                user_info = data.get('user', {})
                role = str(user_info.get('role', 'TEACHER_ADMIN')).upper()

                session['admin_jwt'] = data['token']
                session['admin_user'] = user_info
                session['role'] = role
                session['school_id'] = user_info.get('school_id')

                # Dynamic role-based routing upon successful authentication
                if role == 'SUPER_ADMIN':
                    return redirect(url_for('schools_management'))
                elif role in ('QR_OPERATOR', 'QR_STAFF'):
                    return redirect(url_for('qr_display'))
                else:
                    return redirect(url_for('dashboard'))
            else:
                error_code = data.get('error', '')
                if error_code == 'school_inactive' or 'inactive' in str(data.get('message', '')).lower():
                    error_msg = "Your school account is currently inactive. Please contact the IndicPro administrator."
                else:
                    error_msg = data.get('message') or data.get('error') or 'Invalid login credentials.'
                return render_template('login.html', error=error_msg)
        except Exception as e:
            return render_template('login.html', error=f"Backend connection error: {str(e)}")

    return render_template('login.html')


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


@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))


@app.route('/')
def dashboard():
    auth_redirect = check_auth(allowed_roles=['SUPER_ADMIN', 'TEACHER_ADMIN'])
    if auth_redirect:
        return auth_redirect

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    stats = {"total_teachers": 0, "present_count": 0, "late_count": 0, "absent_count": 0}
    recent_records = []
    error_msg = None

    from concurrent.futures import ThreadPoolExecutor, as_completed
    from datetime import datetime
    today_val = datetime.now().strftime("%Y-%m-%d")

    def fetch_summary():
        return requests.get(f"{API_BASE_URL}/api/admin/attendance/summary", headers=headers, timeout=20)

    def fetch_daily():
        return requests.get(f"{API_BASE_URL}/api/reports/daily?date={today_val}", headers=headers, timeout=20)

    with ThreadPoolExecutor(max_workers=2) as executor:
        f_summary = executor.submit(fetch_summary)
        f_daily   = executor.submit(fetch_daily)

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

    return render_template(
        'dashboard.html',
        user=session.get('admin_user'),
        stats=stats,
        recent_records=recent_records,
        inactive_error=error_msg
    )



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



def run_desktop_app():
    port = 5050
    print(f"Starting IndicPro Desktop Portal on http://127.0.0.1:{port}")

    # Health check — bail early with a visible error if the backend is down.
    try:
        health_resp = requests.get(f"{API_BASE_URL}/api/health", timeout=30)
        health_resp.raise_for_status()
    except Exception as e:
        error_msg = f"Startup Error: Backend API at {API_BASE_URL} is unavailable.\n\nDetails: {str(e)}"
        print(f"FATAL: {error_msg}")
        try:
            import tkinter as tk
            from tkinter import messagebox
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror("Backend Connection Error", error_msg)
            root.destroy()
        except ImportError:
            pass
        sys.exit(1)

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
