import uuid
import logging
from datetime import datetime, timezone
from services.supabase_service import get_supabase_client
from services.teacher_service import get_teachers

logger = logging.getLogger('school_attendance')

def _ensure_notification_tables(client):
    """Ensure notification tables exist in PostgreSQL."""
    pool = getattr(client, 'pool', None)
    if not pool:
        return
    
    conn = pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS notifications (
                    id UUID PRIMARY KEY,
                    school_scope VARCHAR(50) NOT NULL,
                    recipient_type VARCHAR(50) NOT NULL,
                    title VARCHAR(255) NOT NULL,
                    message TEXT NOT NULL,
                    priority VARCHAR(50) NOT NULL,
                    sender_user_id UUID NOT NULL,
                    recipient_count INTEGER DEFAULT 0,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
                );
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS notification_recipients (
                    id UUID PRIMARY KEY,
                    notification_id UUID NOT NULL REFERENCES notifications(id) ON DELETE CASCADE,
                    recipient_id UUID NOT NULL,
                    is_read BOOLEAN DEFAULT FALSE,
                    read_at TIMESTAMP WITH TIME ZONE,
                    UNIQUE(notification_id, recipient_id)
                );
            """)
        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.error(f"Error ensuring notification tables exist: {e}")
    finally:
        pool.putconn(conn)

def resolve_recipients(school_scope: str, recipient_type: str, selected_teacher_ids: list) -> list:
    """
    Returns a unified, deduped list of recipient user UUIDs based on targeting rules.
    """
    client = get_supabase_client()
    if not client:
        logger.error("resolve_recipients: database client unavailable")
        return []

    recipients_set = set()

    # Determine schools to fetch from
    school_ids = []
    if school_scope == 'ALL':
        try:
            res = client.table('schools').select('id, status').eq('status', 'ACTIVE').execute()
            if res.data:
                for row in res.data:
                    school_ids.append(str(row['id']).strip())
        except Exception as e:
            logger.error(f"resolve_recipients: error fetching active schools: {e}")
    else:
        school_ids = [str(school_scope).strip()]

    logger.info(f"[NOTIF DEBUG] resolve_recipients: school_ids={school_ids} recipient_type={recipient_type}")

    for s_id in school_ids:
        # ── Teacher Admins ────────────────────────────────────────────────────
        if recipient_type in ('ALL', 'TEACHER_ADMINS', 'TEACHER_ADMIN'):
            try:
                res = (client.table('admin_users')
                       .select('id, role, status, school_id')
                       .eq('school_id', s_id)
                       .execute())

                all_for_school = res.data or []
                logger.info(f"[NOTIF DEBUG] admin_users for school {s_id}: total={len(all_for_school)}")
                for row in all_for_school:
                    logger.info(f"  admin row: id={row.get('id')} role='{row.get('role')}' status='{row.get('status')}'")

                # Filter in Python — avoids any DB-level case/type issues
                for row in all_for_school:
                    role_val   = str(row.get('role',   '')).strip().upper()
                    status_val = str(row.get('status', '')).strip().lower()
                    # Accept both TEACHER_ADMIN and ADMIN as equivalent
                    is_teacher_admin = role_val in ('TEACHER_ADMIN', 'ADMIN', 'TEACHERADMIN')
                    is_active        = status_val in ('active', '1', 'true', 'enabled')
                    if is_teacher_admin and is_active:
                        recipients_set.add(str(row['id']).strip())
                        logger.info(f"  [NOTIF DEBUG] Added Teacher Admin: {row['id']}")
                    else:
                        logger.info(f"  [NOTIF DEBUG] Skipped: role={role_val} active={is_active}")

            except Exception as e:
                logger.error(f"resolve_recipients: error fetching admin_users for school {s_id}: {e}")

        # ── Teachers ──────────────────────────────────────────────────────────
        if recipient_type in ('ALL', 'TEACHERS'):
            try:
                status_code, payload = get_teachers(page=1, limit=10000, school_id=s_id)
                if status_code == 200 and 'data' in payload:
                    teachers_added = 0
                    for t in payload['data']:
                        if str(t.get('status', '')).lower() == 'active' and t.get('id'):
                            recipients_set.add(str(t['id']).strip())
                            teachers_added += 1
                    logger.info(f"[NOTIF DEBUG] Teachers added for school {s_id}: {teachers_added}")
            except Exception as e:
                logger.error(f"resolve_recipients: error fetching teachers for school {s_id}: {e}")

        # ── Selected Teachers ─────────────────────────────────────────────────
        if recipient_type == 'SELECTED_TEACHER':
            if school_scope == 'ALL':
                logger.warning("resolve_recipients: SELECTED_TEACHER with ALL scope — skipping")
                continue
            try:
                if selected_teacher_ids:
                    res = client.table('teachers').select('id, school_id').in_('id', selected_teacher_ids).execute()
                    if res.data:
                        for row in res.data:
                            if str(row.get('school_id', '')).strip() == s_id:
                                recipients_set.add(str(row['id']).strip())
            except Exception as e:
                logger.error(f"resolve_recipients: error fetching specific teachers: {e}")

    final_list = list(recipients_set)
    logger.info(f"[NOTIF DEBUG] resolve_recipients final count: {len(final_list)} ids={final_list}")
    return final_list

def preview_notification_targets(school_scope, recipient_type, selected_teacher_ids):
    """
    Returns breakdown of targets for UI validation.
    """
    recips = resolve_recipients(school_scope, recipient_type, selected_teacher_ids)

    client = get_supabase_client()
    admins_count   = 0
    teachers_count = 0

    if recips and client:
        try:
            # Count how many are in admin_users (= Teacher Admins)
            res_a = client.table('admin_users').select('id').in_('id', recips).execute()
            admin_ids = {str(r['id']).strip() for r in (res_a.data or [])}
            admins_count = len(admin_ids)

            # Count how many are in teachers table
            res_t = client.table('teachers').select('id').in_('id', recips).execute()
            teacher_ids = {str(r['id']).strip() for r in (res_t.data or [])}
            teachers_count = len(teacher_ids)

            # If both counts are 0 but recips is non-empty, fall back: 
            # anything not in teachers = admin
            if admins_count == 0 and teachers_count == 0 and recips:
                admins_count = len(recips)

        except Exception as e:
            logger.error(f"preview_notification_targets breakdown error: {e}")
            admins_count = len(recips)

    logger.info(f"[NOTIF DEBUG] preview: total={len(recips)} admins={admins_count} teachers={teachers_count}")

    return 200, {
        "breakdown": {
            "teacher_admins": admins_count,
            "teachers": teachers_count,
            "total": len(recips)
        }
    }

def create_notification(data: dict, sender_user_id: str) -> tuple[int, dict]:
    """
    Validates rules, fetches exact explicit recipients, deduplicates, and saves logic.
    """
    school_scope = str(data.get('school_scope', '')).strip()
    recipient_type = str(data.get('recipient_type', '')).strip().upper()
    selected_teacher_ids = data.get('selected_teacher_ids', [])
    title = str(data.get('title', '')).strip()
    message = str(data.get('message', '')).strip()
    priority = str(data.get('priority', 'normal')).strip()

    if not school_scope or not recipient_type or not title or not message:
        return 400, {"error": "invalid_request", "message": "School, Recipient Type, Title, and Message are required."}

    if school_scope == 'ALL' and recipient_type == 'SELECTED_TEACHER':
        return 400, {"error": "validation_error", "message": "Individual teacher selection is available only when a specific school is selected."}

    client = get_supabase_client()
    _ensure_notification_tables(client)

    # Calculate targets strictly mimicking the rules (duplicate prevention inside Set)
    recipients = resolve_recipients(school_scope, recipient_type, selected_teacher_ids)

    if not recipients:
        return 400, {"error": "validation_error", "message": "No eligible recipients found based on targeting rules."}

    notif_id = str(uuid.uuid4())
    
    # Store Notification Record
    notif_entry = {
        "id": notif_id,
        "school_scope": school_scope[:50],
        "recipient_type": recipient_type[:50],
        "title": title[:255],
        "message": message,
        "priority": priority[:50],
        "sender_user_id": sender_user_id,
        "recipient_count": len(recipients),
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    
    try:
        client.table("notifications").insert(notif_entry).execute()
    except Exception as e:
        logger.error(f"Failed to insert notification: {e}")
        return 500, {"error": "internal_error", "message": "Failed to store notification."}

    # Store individual recipients
    recipients_data = []
    for r_id in recipients:
        recipients_data.append({
            "id": str(uuid.uuid4()),
            "notification_id": notif_id,
            "recipient_id": r_id,
            "is_read": False,
            "read_at": None
        })
        
    try:
        if recipients_data:
            client.table("notification_recipients").insert(recipients_data).execute()
    except Exception as e:
        logger.error(f"Failed to insert recipients: {e}")
        return 500, {"error": "internal_error", "message": "Failed to map notification recipients."}
        
    return 201, {
        "status": "success",
        "message": "Notification dispatched successfully.",
        "notification_id": notif_id,
        "recipient_count": len(recipients)
    }

def get_my_notifications(user_id: str):
    client = get_supabase_client()
    if not client:
        return 503, {"error": "database_unavailable", "message": "Database not reachable."}
    try:
        from psycopg2.extras import RealDictCursor
        pool = getattr(client, 'pool', None)
        if not pool:
            return 503, {"error": "database_unavailable", "message": "Database pool not available."}
        conn = pool.getconn()
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("""
                    SELECT n.id, n.title, n.message, n.priority, n.created_at, nr.is_read
                    FROM notifications n
                    JOIN notification_recipients nr ON n.id = nr.notification_id
                    WHERE nr.recipient_id = %s
                    ORDER BY n.created_at DESC
                    LIMIT 100
                """, (user_id,))
                rows = cur.fetchall()
                data = [dict(r) for r in rows]
                for d in data:
                    if d.get('created_at'):
                        d['created_at'] = d['created_at'].isoformat()
                return 200, {"data": data}
        finally:
            pool.putconn(conn)
    except Exception as e:
        logger.error(f"Fetch notifications error: {e}")
        return 500, {"error": "internal_error", "message": str(e)}

def mark_notification_read(notif_id: str, user_id: str):
    client = get_supabase_client()
    try:
        res = client.table("notification_recipients").update({
            "is_read": True,
            "read_at": datetime.now(timezone.utc).isoformat()
        }).eq("notification_id", notif_id).eq("recipient_id", user_id).execute()
        return 200, {"status": "success"}
    except Exception as e:
        logger.error(f"Mark read error: {e}")
        return 500, {"error": "internal_error", "message": str(e)}

def get_unread_count(user_id: str):
    client = get_supabase_client()
    if not client:
        return 200, {"unread_count": 0}
    try:
        pool = getattr(client, 'pool', None)
        if not pool:
            return 200, {"unread_count": 0}
        conn = pool.getconn()
        try:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT COUNT(*)
                    FROM notification_recipients
                    WHERE recipient_id = %s AND is_read = FALSE
                """, (user_id,))
                count = cur.fetchone()[0]
                return 200, {"unread_count": count}
        finally:
            pool.putconn(conn)
    except Exception as e:
        logger.error(f"Unread count error: {e}")
        return 200, {"unread_count": 0}

def mark_all_read(user_id: str):
    client = get_supabase_client()
    if not client:
        return 503, {"error": "database_unavailable", "message": "Database not reachable."}
    try:
        pool = getattr(client, 'pool', None)
        if not pool:
            return 503, {"error": "database_unavailable", "message": "Database pool not available."}
        conn = pool.getconn()
        try:
            with conn.cursor() as cur:
                cur.execute("""
                    UPDATE notification_recipients
                    SET is_read = TRUE, read_at = %s
                    WHERE recipient_id = %s AND is_read = FALSE
                """, (datetime.now(timezone.utc).isoformat(), user_id))
                conn.commit()
                return 200, {"status": "success"}
        finally:
            pool.putconn(conn)
    except Exception as e:
        logger.error(f"Mark all read error: {e}")
        return 500, {"error": "internal_error", "message": str(e)}
