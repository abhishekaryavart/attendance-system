import uuid
import logging
import json
import io
from datetime import datetime, timezone
from services.supabase_service import get_supabase_client

logger = logging.getLogger('school_attendance')


# ─────────────────────────────────────────────────────────────────────────────
# Schema migration helper
# ─────────────────────────────────────────────────────────────────────────────

def _ensure_audit_tables_extended(pool):
    """Adds new columns to audit_logs if they don't exist yet."""
    if not pool:
        return
    conn = pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT column_name
                FROM information_schema.columns
                WHERE table_name = 'audit_logs'
            """)
            existing = {row[0] for row in cur.fetchall()}

            new_cols = [
                ("category",          "VARCHAR(50)"),
                ("result",            "VARCHAR(50)"),
                ("severity",          "VARCHAR(50)"),
                ("actor_user_id",     "UUID"),
                ("target_user_id",    "UUID"),
                ("system_id",         "VARCHAR(100)"),
                ("session_reference", "VARCHAR(255)"),
                ("user_agent",        "VARCHAR(512)"),
                ("http_method",       "VARCHAR(10)"),
                ("request_path",      "VARCHAR(255)"),
                ("http_status",       "INTEGER"),
            ]
            for col, dtype in new_cols:
                if col not in existing:
                    cur.execute(f"ALTER TABLE audit_logs ADD COLUMN {col} {dtype};")
                    logger.info(f"audit_logs: added column {col}")

        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.error(f"_ensure_audit_tables_extended error: {e}")
    finally:
        pool.putconn(conn)


# ─────────────────────────────────────────────────────────────────────────────
# Internal helpers
# ─────────────────────────────────────────────────────────────────────────────

def _get_pool():
    """Returns the psycopg2 pool or None — never crashes."""
    client = get_supabase_client()
    if not client:
        return None
    return getattr(client, 'pool', None)


def _serialize_row(row: dict) -> dict:
    """
    Makes a DB row JSON-safe:
    - datetime  → ISO string
    - details   → dict (parse if stored as string)
    - UUID      → str
    - None      → None (kept as-is, JSON null)
    """
    out = {}
    for k, v in row.items():
        if isinstance(v, datetime):
            out[k] = v.isoformat()
        elif k == 'details':
            if v is None:
                out[k] = {}
            elif isinstance(v, dict):
                out[k] = v
            elif isinstance(v, str):
                try:
                    out[k] = json.loads(v)
                except (ValueError, TypeError):
                    out[k] = {"raw": v}
            else:
                out[k] = {"raw": str(v)}
        elif hasattr(v, 'isoformat'):          # date, time
            out[k] = v.isoformat()
        else:
            out[k] = v
    # Guarantee all expected fields exist (NULL-safe defaults)
    for field in ('category', 'result', 'severity', 'system_id', 'user_agent',
                  'http_method', 'request_path', 'http_status',
                  'actor_user_id', 'target_user_id'):
        if field not in out:
            out[field] = None
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Public API — record
# ─────────────────────────────────────────────────────────────────────────────

def record_audit_event(
    event_type: str,
    category: str = "SYSTEM",
    result: str = "SUCCESS",
    severity: str = "INFO",
    user_id: str = None,
    user_type: str = "SYSTEM",
    actor_user_id: str = None,
    target_user_id: str = None,
    school_id: str = None,
    system_id: str = None,
    session_reference: str = None,
    ip_address: str = None,
    user_agent: str = None,
    http_method: str = None,
    request_path: str = None,
    http_status: int = None,
    details: dict = None,
):
    """Centralized audit event recorder with full security context."""
    from flask import g, request as flask_req, has_request_context
    if has_request_context():
        if not system_id and getattr(g, 'request_id', None):
            system_id = g.request_id
        if not ip_address and getattr(g, 'client_ip', None):
            ip_address = g.client_ip
        if not user_agent:
            try:
                user_agent = flask_req.user_agent.string
            except Exception:
                pass
        if not http_method:
            try:
                http_method = flask_req.method
            except Exception:
                pass
        if not request_path:
            try:
                request_path = flask_req.path
            except Exception:
                pass

    pool = _get_pool()
    if not pool:
        logger.debug(f"audit skipped (no pool): {event_type}")
        return

    _ensure_audit_tables_extended(pool)

    # Sanitize details — never log secrets
    sanitized = {}
    if details:
        blocked = {'password', 'password_hash', 'token', 'secret', 'key',
                   'refresh_token', 'authorization'}
        for k, v in details.items():
            if k.lower() not in blocked:
                sanitized[k] = v

    entry = {
        "action":            str(event_type)[:255],
        "user_id":           str(user_id) if user_id else "00000000-0000-0000-0000-000000000000",
        "user_type":         str(user_type)[:50],
        "school_id":         str(school_id) if school_id else None,
        "ip_address":        str(ip_address)[:100] if ip_address else None,
        "details":           json.dumps(sanitized),   # store as JSON string
        "category":          str(category).upper()[:50],
        "result":            str(result).upper()[:50],
        "severity":          str(severity).upper()[:50],
        "actor_user_id":     str(actor_user_id) if actor_user_id else None,
        "target_user_id":    str(target_user_id) if target_user_id else None,
        "system_id":         str(system_id)[:100] if system_id else None,
        "session_reference": str(session_reference)[:255] if session_reference else None,
        "user_agent":        str(user_agent)[:512] if user_agent else None,
        "http_method":       str(http_method).upper()[:10] if http_method else None,
        "request_path":      str(request_path)[:255] if request_path else None,
        "http_status":       int(http_status) if http_status else None,
    }

    # Drop None values so DB uses column defaults
    entry = {k: v for k, v in entry.items() if v is not None}

    conn = pool.getconn()
    try:
        with conn.cursor() as cur:
            keys = list(entry.keys())
            cols = ', '.join(keys)
            placeholders = ', '.join(['%s'] * len(keys))
            cur.execute(
                f"INSERT INTO audit_logs ({cols}) VALUES ({placeholders})",
                [entry[k] for k in keys],
            )
        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.error(f"record_audit_event failed [{event_type}]: {e}")
    finally:
        pool.putconn(conn)


# ─────────────────────────────────────────────────────────────────────────────
# Public API — brute force detection
# ─────────────────────────────────────────────────────────────────────────────

def detect_brute_force(ip_address: str, user_id: str) -> bool:
    if not ip_address and not user_id:
        return False
    pool = _get_pool()
    if not pool:
        return False
    conn = pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT COUNT(*) FROM audit_logs
                WHERE action = 'LOGIN_FAILED'
                  AND (ip_address = %s OR target_user_id::text = %s OR user_id::text = %s)
                  AND created_at >= NOW() - INTERVAL '15 minutes'
            """, (ip_address, str(user_id) if user_id else '', str(user_id) if user_id else ''))
            count = cur.fetchone()[0]
            return count >= 5
    except Exception as e:
        logger.error(f"detect_brute_force error: {e}")
        return False
    finally:
        pool.putconn(conn)


# ─────────────────────────────────────────────────────────────────────────────
# Public API — fetch logs
# ─────────────────────────────────────────────────────────────────────────────

# ─────────────────────────────────────────────────────────────────────────────
# Shared filter builder (used by paginated list AND exports)
# ─────────────────────────────────────────────────────────────────────────────

def _build_where_clause(filters: dict):
    """
    Builds a (where_sql, params) tuple from a filters dict.
    Returns ('', []) when no filters are active.
    """
    conditions = []
    params = []

    sid = (filters.get('school_id') or '').strip()
    if sid and sid.upper() != 'ALL':
        conditions.append("school_id::text = %s")
        params.append(sid)

    cat = (filters.get('category') or '').strip().upper()
    if cat and cat != 'ALL':
        conditions.append("category = %s")
        params.append(cat)

    sev = (filters.get('severity') or '').strip().upper()
    if sev and sev != 'ALL':
        conditions.append("severity = %s")
        params.append(sev)

    res = (filters.get('result') or '').strip().upper()
    if res and res != 'ALL':
        conditions.append("result = %s")
        params.append(res)

    if filters.get('date_from'):
        conditions.append("DATE(created_at) >= %s")
        params.append(filters['date_from'])
    if filters.get('date_to'):
        conditions.append("DATE(created_at) <= %s")
        params.append(filters['date_to'])

    if filters.get('user_id_search'):
        s = f"%{filters['user_id_search']}%"
        conditions.append(
            "(user_id::text ILIKE %s"
            " OR actor_user_id::text ILIKE %s"
            " OR target_user_id::text ILIKE %s)"
        )
        params.extend([s, s, s])

    if filters.get('search'):
        s = f"%{filters['search']}%"
        conditions.append(
            "(action ILIKE %s"
            " OR COALESCE(ip_address,'') ILIKE %s"
            " OR COALESCE(system_id,'') ILIKE %s"
            " OR COALESCE(request_path,'') ILIKE %s)"
        )
        params.extend([s, s, s, s])

    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    return where, params


def get_audit_logs(filters: dict, page: int = 1, limit: int = 50):
    """
    Returns paginated audit log records.
    Response: { data: [...], pagination: { page, limit, total, pages } }
    """
    pool = _get_pool()
    if not pool:
        logger.error("get_audit_logs: database pool unavailable")
        return 503, {"error": "database_unavailable", "message": "Database not reachable."}

    try:
        from psycopg2.extras import RealDictCursor
        conn = pool.getconn()
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                where, params = _build_where_clause(filters)

                # Total count
                cur.execute(f"SELECT COUNT(*) FROM audit_logs {where}", params)
                row = cur.fetchone()
                total = row['count'] if row else 0

                # Paginated rows
                offset = (page - 1) * limit
                cur.execute(
                    f"SELECT * FROM audit_logs {where} "
                    f"ORDER BY created_at DESC LIMIT %s OFFSET %s",
                    params + [limit, offset],
                )
                rows = [_serialize_row(dict(r)) for r in cur.fetchall()]

                pages = max(1, (total + limit - 1) // limit)
                return 200, {
                    "data": rows,
                    "pagination": {
                        "page":  page,
                        "limit": limit,
                        "total": total,
                        "pages": pages,
                    },
                }
        finally:
            pool.putconn(conn)

    except Exception as e:
        logger.error(f"get_audit_logs exception: {e}", exc_info=True)
        return 500, {"error": "internal_error", "message": f"Failed to fetch audit logs: {str(e)}"}


# ─────────────────────────────────────────────────────────────────────────────
# Public API — dashboard statistics
# ─────────────────────────────────────────────────────────────────────────────

def get_audit_dashboard_stats():
    """
    Returns aggregate counts for the audit dashboard stat cards.
    Response: { total_events, successful_logins, failed_logins,
                attendance_events, security_events, suspicious_events }
    """
    pool = _get_pool()
    if not pool:
        logger.error("get_audit_dashboard_stats: database pool unavailable")
        return 503, {"error": "database_unavailable", "message": "Database not reachable."}

    try:
        conn = pool.getconn()
        try:
            with conn.cursor() as cur:

                def count(sql, args=()):
                    cur.execute(sql, args)
                    return cur.fetchone()[0]

                total       = count("SELECT COUNT(*) FROM audit_logs")
                succ_login  = count("SELECT COUNT(*) FROM audit_logs WHERE action = 'LOGIN_SUCCESS'")
                fail_login  = count("SELECT COUNT(*) FROM audit_logs WHERE action = 'LOGIN_FAILED'")
                attendance  = count("SELECT COUNT(*) FROM audit_logs WHERE category = 'ATTENDANCE'")
                security    = count("SELECT COUNT(*) FROM audit_logs WHERE category = 'SECURITY'")
                suspicious  = count("""
                    SELECT COUNT(*) FROM audit_logs
                    WHERE severity IN ('HIGH', 'CRITICAL')
                       OR result   IN ('BLOCKED', 'WARNING')
                       OR action   IN ('REPEATED_LOGIN_FAILURE',
                                       'CROSS_TENANT_VIOLATION_ATTEMPT',
                                       'FORBIDDEN_ACCESS',
                                       'INVALID_TOKEN',
                                       'EXPIRED_TOKEN')
                """)

                return 200, {
                    "total_events":      total,
                    "successful_logins": succ_login,
                    "failed_logins":     fail_login,
                    "attendance_events": attendance,
                    "security_events":   security,
                    "suspicious_events": suspicious,
                }
        finally:
            pool.putconn(conn)

    except Exception as e:
        logger.error(f"get_audit_dashboard_stats exception: {e}", exc_info=True)
        return 500, {"error": "internal_error", "message": f"Failed to fetch stats: {str(e)}"}


# ─────────────────────────────────────────────────────────────────────────────
# Server-side Export Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _get_all_audit_rows(filters: dict) -> list:
    """
    Fetches matching audit rows for export functions, hard-limited to 2500 rows 
    to prevent memory/timeout issues during PDF generation.
    Returns a list of serialized row dicts, or raises on error.
    """
    pool = _get_pool()
    if not pool:
        raise RuntimeError(
            "Database is currently unreachable. Please ensure the PostgreSQL server is running "
            "and try again in a few seconds."
        )

    from psycopg2.extras import RealDictCursor
    conn = pool.getconn()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            where, params = _build_where_clause(filters)
            cur.execute(
                f"SELECT * FROM audit_logs {where} ORDER BY created_at DESC LIMIT 2500",
                params,
            )
            rows = [_serialize_row(dict(r)) for r in cur.fetchall()]
            logger.info(f"_get_all_audit_rows: fetched {len(rows)} rows for export")
            return rows
    finally:
        pool.putconn(conn)



def _get_school_info() -> dict:
    """
    Returns platform / school settings for export headers.
    Falls back to IndicPro defaults when DB is unavailable.
    """
    defaults = {
        "school_name": "IndicPro School Attendance System",
        "address": "India",
        "official_email": "contact@indicpro.com",
        "official_phone": "+91-XXXX-XXXXXX",
        "website": "indicpro.com",
    }
    try:
        client = get_supabase_client()
        if client:
            res = client.table("schools").select(
                "school_name, address, official_email, official_phone"
            ).limit(1).execute()
            if res.data:
                s = res.data[0]
                defaults.update({
                    k: s[k] for k in defaults if k in s and s[k]
                })
    except Exception:
        pass
    return defaults


def export_audit_logs_excel(filters: dict) -> bytes:
    """
    Generates a .xlsx file from the full filtered audit log result set.
    Returns raw bytes ready to send as HTTP response.
    """
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment

    rows = _get_all_audit_rows(filters)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Audit Logs"

    # ── Header row ──────────────────────────────────────────────────────────
    header_font  = Font(bold=True, color="FFFFFF")
    header_fill  = PatternFill("solid", fgColor="1E3A8A")
    header_align = Alignment(horizontal="center", vertical="center", wrap_text=True)

    columns = [
        "S.No.", "Timestamp", "Event", "Category", "Result",
        "User ID", "Role", "School ID", "System ID",
        "IP Address", "User Agent", "Severity",
        "HTTP Method", "Request Path", "HTTP Status", "Details",
    ]
    ws.append(columns)
    for cell in ws[1]:
        cell.font  = header_font
        cell.fill  = header_fill
        cell.alignment = header_align

    col_widths = [6, 22, 30, 18, 12, 38, 15, 38, 20, 18, 40, 12, 12, 40, 12, 50]
    for i, width in enumerate(col_widths, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = width
    ws.row_dimensions[1].height = 28

    # ── Data rows ────────────────────────────────────────────────────────────
    BLOCKED_FIELDS = {
        'password', 'password_hash', 'token', 'secret', 'key',
        'refresh_token', 'authorization',
    }
    for i, r in enumerate(rows, 1):
        uid = r.get('user_id') or ''
        if uid == '00000000-0000-0000-0000-000000000000':
            uid = 'SYSTEM'

        det = r.get('details') or {}
        if isinstance(det, dict):
            safe_details = {k: v for k, v in det.items() if k.lower() not in BLOCKED_FIELDS}
            details_str = json.dumps(safe_details, ensure_ascii=False)
        else:
            details_str = str(det)

        ts = r.get('created_at', '')
        try:
            ts = datetime.fromisoformat(ts).strftime('%Y-%m-%d %H:%M:%S') if ts else ''
        except Exception:
            pass

        ws.append([
            i,
            ts,
            r.get('action') or '',
            r.get('category') or '',
            r.get('result') or '',
            uid,
            r.get('user_type') or '',
            str(r.get('school_id') or ''),
            r.get('system_id') or '',
            r.get('ip_address') or '',
            r.get('user_agent') or '',
            r.get('severity') or '',
            r.get('http_method') or '',
            r.get('request_path') or '',
            r.get('http_status') or '',
            details_str,
        ])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_audit_logs_pdf(filters: dict) -> bytes:
    """
    Generates a multi-page A4 PDF from the full filtered audit log result set.
    Returns raw bytes ready to send as HTTP response.
    """
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, HRFlowable
    )
    from reportlab.platypus import PageBreak

    rows = _get_all_audit_rows(filters)
    school = _get_school_info()
    generated_at = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    PAGE_W, PAGE_H = landscape(A4)
    MARGIN = 15 * mm
    COPYRIGHT = "\u00a9 IndicPro.com | In Collaboration with NGAS | All Rights Reserved"

    buf = io.BytesIO()

    def _header_footer(canvas, doc):
        canvas.saveState()
        # Header
        canvas.setFont('Helvetica-Bold', 13)
        canvas.setFillColor(colors.HexColor('#1E3A8A'))
        canvas.drawString(MARGIN, PAGE_H - 18 * mm, school['school_name'])
        canvas.setFont('Helvetica', 8)
        canvas.setFillColor(colors.HexColor('#475569'))
        canvas.drawString(
            MARGIN, PAGE_H - 24 * mm,
            f"{school.get('address','')}  |  "
            f"Email: {school.get('official_email','')}  |  "
            f"Mobile: {school.get('official_phone','')}  |  "
            f"{school.get('website','indicpro.com')}"
        )
        canvas.setFont('Helvetica-Bold', 10)
        canvas.setFillColor(colors.HexColor('#334155'))
        canvas.drawString(MARGIN, PAGE_H - 30 * mm, 'AUDIT & SECURITY LOGS')
        canvas.setFont('Helvetica', 8)
        canvas.setFillColor(colors.HexColor('#64748B'))
        canvas.drawString(MARGIN, PAGE_H - 35 * mm, f'Generated: {generated_at}')
        canvas.setStrokeColor(colors.HexColor('#CBD5E1'))
        canvas.line(MARGIN, PAGE_H - 37 * mm, PAGE_W - MARGIN, PAGE_H - 37 * mm)

        # Footer
        canvas.setFont('Helvetica', 7)
        canvas.setFillColor(colors.HexColor('#64748B'))
        canvas.drawString(MARGIN, 10 * mm, COPYRIGHT)
        page_text = f'Page {doc.page}'
        canvas.drawRightString(PAGE_W - MARGIN, 10 * mm, page_text)
        canvas.setStrokeColor(colors.HexColor('#CBD5E1'))
        canvas.line(MARGIN, 14 * mm, PAGE_W - MARGIN, 14 * mm)
        canvas.restoreState()

    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(A4),
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=42 * mm,
        bottomMargin=20 * mm,
        title='Audit & Security Logs',
        author='IndicPro',
    )

    styles = getSampleStyleSheet()
    tiny = ParagraphStyle('tiny', fontSize=6, leading=8)
    tiny.wordWrap = 'CJK'  # forces breaking of long words (e.g. URLs) to prevent layout loops


    # Filter summary
    active_filters = []
    for k in ('category', 'severity', 'result', 'search', 'date_from', 'date_to'):
        v = filters.get(k)
        if v and str(v).strip().upper() not in ('', 'ALL'):
            active_filters.append(f"{k.replace('_', ' ').title()}: {v}")
    filter_line = '  |  '.join(active_filters) if active_filters else 'No filters applied — showing all records'

    story = [
        Paragraph(f'<font size="8" color="#475569">Filters: {filter_line}</font>', styles['Normal']),
        Paragraph(f'<font size="8" color="#475569">Total records exported: {len(rows)}</font>', styles['Normal']),
        Spacer(1, 4 * mm),
    ]

    # Table data
    col_headers = ['#', 'Timestamp', 'Event', 'Category', 'Result',
                   'Severity', 'User / Actor', 'IP Address', 'HTTP', 'Details']
    table_data = [col_headers]

    BLOCKED_FIELDS = {
        'password', 'password_hash', 'token', 'secret', 'key',
        'refresh_token', 'authorization',
    }
    for i, r in enumerate(rows, 1):
        uid = r.get('user_id') or ''
        if uid == '00000000-0000-0000-0000-000000000000':
            uid = 'SYSTEM'
        elif len(uid) > 18:
            uid = uid[:16] + '...'

        det = r.get('details') or {}
        if isinstance(det, dict):
            safe_det = {k: v for k, v in det.items() if k.lower() not in BLOCKED_FIELDS}
            det_str = json.dumps(safe_det, ensure_ascii=False)[:120]
        else:
            det_str = str(det)[:120]

        ts = r.get('created_at', '')
        try:
            ts = datetime.fromisoformat(ts).strftime('%Y-%m-%d\n%H:%M:%S') if ts else ''
        except Exception:
            pass

        http_info = ' '.join(filter(None, [
            r.get('http_method') or '',
            (r.get('request_path') or '')[:25],
            f"({r.get('http_status')})" if r.get('http_status') else '',
        ]))

        table_data.append([
            str(i),
            Paragraph(ts, tiny),
            Paragraph(r.get('action') or '', tiny),
            Paragraph(r.get('category') or '', tiny),
            Paragraph(r.get('result') or '', tiny),
            Paragraph(r.get('severity') or '', tiny),
            Paragraph(uid, tiny),
            Paragraph(r.get('ip_address') or '', tiny),
            Paragraph(http_info, tiny),
            Paragraph(det_str, tiny),
        ])

    AVAIL_W = PAGE_W - 2 * MARGIN
    col_widths_pdf = [
        10 * mm, 25 * mm, 45 * mm, 22 * mm, 20 * mm,
        18 * mm, 40 * mm, 28 * mm, 30 * mm, None,
    ]
    # Let the last column fill remaining space
    fixed = sum(w for w in col_widths_pdf if w is not None)
    col_widths_pdf[-1] = AVAIL_W - fixed

    tbl = Table(table_data, colWidths=col_widths_pdf, repeatRows=1)
    tbl.setStyle(TableStyle([
        ('BACKGROUND',   (0, 0), (-1, 0),  colors.HexColor('#1E3A8A')),
        ('TEXTCOLOR',    (0, 0), (-1, 0),  colors.white),
        ('FONTNAME',     (0, 0), (-1, 0),  'Helvetica-Bold'),
        ('FONTSIZE',     (0, 0), (-1, 0),  7),
        ('ALIGN',        (0, 0), (-1, 0),  'CENTER'),
        ('VALIGN',       (0, 0), (-1, -1), 'TOP'),
        ('FONTNAME',     (0, 1), (-1, -1), 'Helvetica'),
        ('FONTSIZE',     (0, 1), (-1, -1), 6),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#F8FAFC')]),
        ('GRID',         (0, 0), (-1, -1), 0.25, colors.HexColor('#CBD5E1')),
        ('LEFTPADDING',  (0, 0), (-1, -1), 3),
        ('RIGHTPADDING', (0, 0), (-1, -1), 3),
        ('TOPPADDING',   (0, 0), (-1, -1), 2),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
    ]))
    story.append(tbl)

    doc.build(story, onFirstPage=_header_footer, onLaterPages=_header_footer)
    return buf.getvalue()
