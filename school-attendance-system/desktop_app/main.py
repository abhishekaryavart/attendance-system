import os
import sys
import requests
from flask import Flask, render_template, request, redirect, url_for, session, jsonify
from desktop_app.config import DesktopConfig

def get_bundle_dir():
    if getattr(sys, 'frozen', False):
        return sys._MEIPASS
    return os.path.dirname(os.path.abspath(__file__))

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

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()

        try:
            resp = requests.post(
                f"{API_BASE_URL}/api/admin/login",
                json={"username": username, "password": password},
                timeout=5
            )
            data = resp.json()

            if resp.status_code == 200 and data.get('token'):
                session['admin_jwt'] = data['token']
                session['admin_user'] = data.get('user', {'full_name': username, 'role': 'admin'})
                return redirect(url_for('dashboard'))
            else:
                error_msg = data.get('message') or data.get('error') or 'Invalid login credentials.'
                return render_template('login.html', error=error_msg)
        except Exception as e:
            return render_template('login.html', error=f"Backend connection error: {str(e)}")

    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

@app.route('/')
def dashboard():
    if 'admin_jwt' not in session:
        return redirect(url_for('login'))

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    stats = {"total_teachers": 0, "present_count": 0, "late_count": 0, "absent_count": 0}
    recent_records = []

    try:
        r = requests.get(f"{API_BASE_URL}/api/admin/attendance/summary", headers=headers, timeout=5)
        if r.status_code == 200:
            stats = r.json().get('summary', r.json())
    except Exception as e:
        print(f"Error fetching summary: {e}")

    try:
        r_rep = requests.get(f"{API_BASE_URL}/api/admin/reports/daily", headers=headers, timeout=5)
        if r_rep.status_code == 200:
            data = r_rep.json()
            recent_records = data.get('records', [])[:10]
    except Exception as e:
        print(f"Error fetching daily reports: {e}")

    return render_template('dashboard.html', user=session.get('admin_user'), stats=stats, recent_records=recent_records)

@app.route('/qr')
def qr_display():
    if 'admin_jwt' not in session:
        return redirect(url_for('login'))
    return render_template('qr_display.html', user=session.get('admin_user'))

@app.route('/api/qr/generate', methods=['POST'])
def generate_qr_proxy():
    if 'admin_jwt' not in session:
        return jsonify({"error": "Unauthorized"}), 401

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    payload = request.get_json() or {}

    try:
        r = requests.post(f"{API_BASE_URL}/api/qr/generate", json=payload, headers=headers, timeout=5)
        try:
            return jsonify(r.json()), r.status_code
        except Exception:
            return (r.text, r.status_code, {'Content-Type': 'application/json'})
    except Exception as e:
        return jsonify({"error": f"Failed to connect to API: {str(e)}"}), 503

@app.route('/teachers')
def teachers():
    if 'admin_jwt' not in session:
        return redirect(url_for('login'))

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    teachers_list = []

    try:
        r = requests.get(f"{API_BASE_URL}/api/teachers", headers=headers, timeout=5)
        if r.status_code == 200:
            data = r.json()
            teachers_list = data.get('data', data.get('teachers', []))
    except Exception as e:
        print(f"Error fetching teachers: {e}")

    return render_template('teachers.html', user=session.get('admin_user'), teachers=teachers_list)

@app.route('/api/teachers', methods=['POST'])
def create_teacher_proxy():
    if 'admin_jwt' not in session:
        return jsonify({"error": "Unauthorized"}), 401

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    payload = request.get_json() or {}

    try:
        r = requests.post(f"{API_BASE_URL}/api/teachers", json=payload, headers=headers, timeout=5)
        try:
            return jsonify(r.json()), r.status_code
        except Exception:
            return (r.text, r.status_code, {'Content-Type': 'application/json'})
    except Exception as e:
        return jsonify({"error": f"Failed to connect to API: {str(e)}"}), 503

@app.route('/api/teachers/<teacher_id>', methods=['PUT'])
def update_teacher_proxy(teacher_id):
    if 'admin_jwt' not in session:
        return jsonify({"error": "Unauthorized"}), 401

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    payload = request.get_json() or {}

    try:
        r = requests.put(f"{API_BASE_URL}/api/teachers/{teacher_id}", json=payload, headers=headers, timeout=5)
        try:
            return jsonify(r.json()), r.status_code
        except Exception:
            return (r.text, r.status_code, {'Content-Type': 'application/json'})
    except Exception as e:
        return jsonify({"error": f"Failed to connect to API: {str(e)}"}), 503

@app.route('/reports')
def reports():
    if 'admin_jwt' not in session:
        return redirect(url_for('login'))

    headers = {"Authorization": f"Bearer {session['admin_jwt']}"}
    report_records = []

    try:
        r = requests.get(f"{API_BASE_URL}/api/admin/reports/daily", headers=headers, timeout=5)
        if r.status_code == 200:
            report_records = r.json().get('records', [])
    except Exception as e:
        print(f"Error fetching reports: {e}")

    return render_template('reports.html', user=session.get('admin_user'), reports=report_records)

@app.route('/settings')
def settings():
    if 'admin_jwt' not in session:
        return redirect(url_for('login'))
    return render_template('settings.html', user=session.get('admin_user'))

def run_desktop_app():
    port = 5050
    print(f"Starting School Attendance Desktop Portal on http://127.0.0.1:{port}")

    try:
        import webview
        window = webview.create_window(
            DesktopConfig.APP_TITLE,
            app,
            width=DesktopConfig.WINDOW_WIDTH,
            height=DesktopConfig.WINDOW_HEIGHT,
            resizable=True
        )
        webview.start()
    except Exception as e:
        print(f"WebView launch note ({e}), falling back to Flask web server...")
        app.run(host='127.0.0.1', port=port, debug=False)

if __name__ == '__main__':
    run_desktop_app()
