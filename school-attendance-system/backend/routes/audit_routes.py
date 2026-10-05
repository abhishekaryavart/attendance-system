from flask import Blueprint, request, jsonify, make_response
from utils.security import require_role
from services.audit_service import (
    get_audit_logs,
    get_audit_dashboard_stats,
    export_audit_logs_excel,
    export_audit_logs_pdf,
)
from datetime import datetime
import logging

logger = logging.getLogger('school_attendance')

audit_bp = Blueprint('audit', __name__)


def _extract_filters():
    """Extract all supported audit filter params from the current request."""
    return {
        'school_id':      request.args.get('school_id'),
        'category':       request.args.get('category'),
        'severity':       request.args.get('severity'),
        'result':         request.args.get('result'),
        'date_from':      request.args.get('date_from'),
        'date_to':        request.args.get('date_to'),
        'user_id_search': request.args.get('user_id'),
        'search':         request.args.get('search'),
    }


@audit_bp.route('/api/admin/audit/logs', methods=['GET'])
@require_role('SUPER_ADMIN')
def fetch_audit_logs():
    try:
        page  = max(1, int(request.args.get('page',  1)))
        limit = max(1, min(200, int(request.args.get('limit', 50))))
    except (ValueError, TypeError):
        page, limit = 1, 50

    status, payload = get_audit_logs(_extract_filters(), page, limit)
    return jsonify(payload), status


@audit_bp.route('/api/admin/audit/stats', methods=['GET'])
@require_role('SUPER_ADMIN')
def fetch_audit_stats():
    status, payload = get_audit_dashboard_stats()
    return jsonify(payload), status


@audit_bp.route('/api/admin/audit/export/excel', methods=['GET'])
@require_role('SUPER_ADMIN')
def export_audit_excel():
    """Generate and stream a .xlsx file of the full filtered audit log."""
    try:
        xlsx_bytes = export_audit_logs_excel(_extract_filters())
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        filename = f'audit_logs_{ts}.xlsx'
        resp = make_response(xlsx_bytes)
        resp.headers['Content-Type'] = (
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        resp.headers['Content-Disposition'] = f'attachment; filename="{filename}"'
        resp.headers['Content-Length'] = len(xlsx_bytes)
        return resp
    except Exception as e:
        logger.error(f'export_audit_excel error: {e}', exc_info=True)
        return jsonify({'error': 'export_failed', 'message': str(e)}), 500


@audit_bp.route('/api/admin/audit/export/pdf', methods=['GET'])
@require_role('SUPER_ADMIN')
def export_audit_pdf():
    """Generate and stream a multi-page A4 PDF of the full filtered audit log."""
    try:
        pdf_bytes = export_audit_logs_pdf(_extract_filters())
        # Sanity-check: a valid (even empty) reportlab PDF is always > 500 bytes.
        # If we got less, something silently failed during generation.
        if not pdf_bytes or len(pdf_bytes) < 200:
            logger.error(
                f'export_audit_pdf: generated PDF is suspiciously small '
                f'({len(pdf_bytes) if pdf_bytes else 0} bytes) — treating as failure.'
            )
            return jsonify({
                'error': 'export_failed',
                'message': 'PDF generation produced an invalid or empty file. '
                           'Database may be unavailable or no records matched the filters.'
            }), 500
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        filename = f'audit_logs_{ts}.pdf'
        resp = make_response(pdf_bytes)
        resp.headers['Content-Type'] = 'application/pdf'
        resp.headers['Content-Disposition'] = f'attachment; filename="{filename}"'
        resp.headers['Content-Length'] = len(pdf_bytes)
        logger.info(f'export_audit_pdf: streaming {len(pdf_bytes)} bytes as {filename}')
        return resp
    except Exception as e:
        logger.error(f'export_audit_pdf error: {type(e).__name__}: {e}', exc_info=True)
        return jsonify({'error': 'export_failed', 'message': str(e)}), 500
