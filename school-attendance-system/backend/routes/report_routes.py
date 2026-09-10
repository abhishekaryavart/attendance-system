from flask import Blueprint, request, jsonify
from services.report_service import get_daily_report, get_monthly_report
from utils.security import require_role

report_bp = Blueprint('report', __name__)


@report_bp.route('/api/reports/daily', methods=['GET'])
@require_role('admin')
def get_daily_attendance_report():
    """
    Daily Attendance Report Endpoint.
    GET /api/reports/daily?date=YYYY-MM-DD&department=Science&designation=Teacher&status=active&attendance_status=LATE_IN
    Requires: Authenticated Admin JWT.
    """
    date_str = request.args.get('date', None)
    if not date_str:
        return jsonify({"error": "invalid_request", "message": "Required query parameter 'date' (YYYY-MM-DD) is missing."}), 400

    department = request.args.get('department', None)
    designation = request.args.get('designation', None)
    status = request.args.get('status', None)
    attendance_status = request.args.get('attendance_status', None)

    status_code, payload = get_daily_report(date_str, department, designation, status, attendance_status)
    return jsonify(payload), status_code


@report_bp.route('/api/reports/monthly', methods=['GET'])
@require_role('admin')
def get_monthly_attendance_report():
    """
    Monthly Attendance Report Endpoint.
    GET /api/reports/monthly?month=YYYY-MM&teacher_id=<uuid>
    Requires: Authenticated Admin JWT.
    """
    month_str = request.args.get('month', None)
    if not month_str:
        return jsonify({"error": "invalid_request", "message": "Required query parameter 'month' (YYYY-MM) is missing."}), 400

    teacher_id = request.args.get('teacher_id', None)

    status_code, payload = get_monthly_report(month_str, teacher_id)
    return jsonify(payload), status_code
