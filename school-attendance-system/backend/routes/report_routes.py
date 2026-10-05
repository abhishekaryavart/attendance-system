from flask import Blueprint, request, jsonify
from services.report_service import get_daily_report, get_monthly_report
from utils.security import require_role, validate_school_access

report_bp = Blueprint('report', __name__)


@report_bp.route('/api/reports/daily', methods=['GET'])
@require_role('TEACHER_ADMIN')
def get_daily_attendance_report():
    """
    Daily Attendance Report Endpoint.
    GET /api/reports/daily?date=YYYY-MM-DD&department=Science&designation=Teacher&status=active&attendance_status=LATE_IN
    Requires: Authenticated TEACHER_ADMIN or SUPER_ADMIN JWT.
    """
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

    date_str = request.args.get('date', None)
    if not date_str:
        return jsonify({"error": "invalid_request", "message": "Required query parameter 'date' (YYYY-MM-DD) is missing."}), 400

    department = request.args.get('department', None)
    designation = request.args.get('designation', None)
    status = request.args.get('status', None)
    attendance_status = request.args.get('attendance_status', None)

    status_code, payload = get_daily_report(date_str, department, designation, status, attendance_status, school_id=school_id)
    return jsonify(payload), status_code

@report_bp.route('/api/reports/range', methods=['GET'])
@require_role('TEACHER_ADMIN')
def get_range_attendance_report():
    """
    Range Attendance Report Endpoint.
    GET /api/reports/range?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD
    """
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')
    
    if not start_date or not end_date:
        return jsonify({"error": "invalid_request", "message": "Required query parameters 'start_date' and 'end_date' missing."}), 400

    from services.report_service import get_range_report
    status_code, payload = get_range_report(start_date, end_date, school_id=school_id)
    return jsonify(payload), status_code


@report_bp.route('/api/reports/monthly', methods=['GET'])
@require_role('TEACHER_ADMIN')
def get_monthly_attendance_report():
    """
    Monthly Attendance Report Endpoint.
    GET /api/reports/monthly?month=YYYY-MM&teacher_id=<uuid>
    Requires: Authenticated TEACHER_ADMIN or SUPER_ADMIN JWT.
    """
    school_id, err_resp, err_code = validate_school_access()
    if err_resp:
        return jsonify(err_resp), err_code

    month_str = request.args.get('month', None)
    if not month_str:
        return jsonify({"error": "invalid_request", "message": "Required query parameter 'month' (YYYY-MM) is missing."}), 400

    teacher_id = request.args.get('teacher_id', None)

    status_code, payload = get_monthly_report(month_str, teacher_id, school_id=school_id)
    return jsonify(payload), status_code
