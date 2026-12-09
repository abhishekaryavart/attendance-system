"""Repository for Step 12 Basic School Notice Communication Management (Migration 010)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.repositories.base import BaseRepository

NOTICE_ACTIVE_PREFIX = "NOTICE:"
NOTICE_ARCHIVED_PREFIX = "NOTICE_ARCHIVED:"


def encode_notice_event_type(category: str, *, archived: bool = False) -> str:
    prefix = NOTICE_ARCHIVED_PREFIX if archived else NOTICE_ACTIVE_PREFIX
    return f"{prefix}{category.strip().upper()}"


def decode_notice_state_and_category(status: str, sent_at: datetime | None, event_type: str | None) -> tuple[str, str]:
    ev = (event_type or "").strip().upper()
    if ev.startswith(NOTICE_ARCHIVED_PREFIX):
        cat = ev[len(NOTICE_ARCHIVED_PREFIX) :] or "GENERAL"
        return "ARCHIVED", cat
    cat = ev[len(NOTICE_ACTIVE_PREFIX) :] if ev.startswith(NOTICE_ACTIVE_PREFIX) else (ev or "GENERAL")
    if status == "SENT" and sent_at is not None:
        return "PUBLISHED", cat
    return "DRAFT", cat


def resolve_audience_scope(audience_type: str, targeted_staff_count: int) -> str:
    if audience_type == "ALL_PARENTS":
        return "SCHOOL_WIDE"
    if audience_type == "CLASS":
        return "CLASS"
    if audience_type == "SECTION":
        return "SECTION"
    if audience_type == "STAFF":
        return "SPECIFIC_TEACHERS" if targeted_staff_count > 0 else "ALL_TEACHERS"
    return audience_type


@dataclass(frozen=True)
class SchoolNoticeRow:
    id: str
    school_id: str
    channel: str
    event_type: str
    audience_type: str
    class_id: str | None
    class_code: str | None
    class_name: str | None
    section_id: str | None
    section_name: str | None
    title: str
    body: str
    status: str
    created_by: str
    created_by_name: str | None
    sent_at: datetime | None
    created_at: datetime | None
    updated_at: datetime | None
    targeted_staff_count: int
    target_teacher_ids: tuple[str, ...] = ()

    @property
    def notice_state(self) -> str:
        state, _ = decode_notice_state_and_category(self.status, self.sent_at, self.event_type)
        return state

    @property
    def category(self) -> str:
        _, cat = decode_notice_state_and_category(self.status, self.sent_at, self.event_type)
        return cat

    @property
    def audience_scope(self) -> str:
        return resolve_audience_scope(self.audience_type, self.targeted_staff_count)

    def to_dict(self, *, include_target_teachers: bool = False) -> dict[str, Any]:
        state, cat = decode_notice_state_and_category(self.status, self.sent_at, self.event_type)
        payload: dict[str, Any] = {
            "id": self.id,
            "school_id": self.school_id,
            "title": self.title,
            "body": self.body,
            "category": cat,
            "state": state,
            "db_status": self.status,
            "channel": self.channel,
            "audience_scope": self.audience_scope,
            "audience_type": self.audience_type,
            "class_id": self.class_id,
            "class_code": self.class_code,
            "class_name": self.class_name,
            "section_id": self.section_id,
            "section_name": self.section_name,
            "targeted_teacher_count": self.targeted_staff_count,
            "created_by": self.created_by,
            "created_by_name": self.created_by_name,
            "published_at": self.sent_at.isoformat() if self.sent_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
        if include_target_teachers:
            payload["target_teacher_ids"] = list(self.target_teacher_ids)
        return payload


class CommunicationRepository(BaseRepository):
    """Tenant-scoped SQL access for `communication_messages` and `communication_deliveries` (`IN_APP` notices)."""

    _SELECT = """
        SELECT cm.id::text, cm.school_id::text, cm.channel, COALESCE(cm.event_type, 'NOTICE:GENERAL'),
               cm.audience_type, cm.class_id::text, c.class_code, c.name,
               cm.section_id::text, sec.name,
               COALESCE(cm.subject, ''), cm.body, cm.status,
               cm.created_by::text, sf.full_name,
               cm.sent_at, cm.created_at, cm.updated_at,
               (
                   SELECT COUNT(*)::int
                   FROM communication_deliveries cd
                   WHERE cd.school_id = cm.school_id
                     AND cd.message_id = cm.id
                     AND cd.recipient_type = 'STAFF'
               ) AS targeted_staff_count
        FROM communication_messages cm
        LEFT JOIN classes c
          ON c.school_id = cm.school_id AND c.id = cm.class_id
        LEFT JOIN sections sec
          ON sec.school_id = cm.school_id AND sec.id = cm.section_id
        LEFT JOIN staff_registry sf
          ON sf.school_id = cm.school_id AND sf.id = cm.created_by
    """

    @staticmethod
    def _to_row(r: tuple[Any, ...], target_ids: tuple[str, ...] = ()) -> SchoolNoticeRow:
        return SchoolNoticeRow(
            id=r[0],
            school_id=r[1],
            channel=r[2],
            event_type=r[3],
            audience_type=r[4],
            class_id=r[5],
            class_code=r[6],
            class_name=r[7],
            section_id=r[8],
            section_name=r[9],
            title=r[10],
            body=r[11],
            status=r[12],
            created_by=r[13],
            created_by_name=r[14],
            sent_at=r[15],
            created_at=r[16],
            updated_at=r[17],
            targeted_staff_count=int(r[18] or 0),
            target_teacher_ids=target_ids,
        )

    def verify_class_section(self, cur, school_id: str, class_id: str, section_id: str | None) -> bool:
        if section_id:
            row = self.fetch_one(
                cur,
                """
                SELECT 1
                FROM classes c
                JOIN sections s ON s.school_id = c.school_id AND s.class_id = c.id
                WHERE c.school_id = %s AND c.id = %s AND s.id = %s;
                """,
                (school_id, class_id, section_id),
            )
        else:
            row = self.fetch_one(
                cur,
                "SELECT 1 FROM classes WHERE school_id = %s AND id = %s;",
                (school_id, class_id),
            )
        return row is not None

    def resolve_active_teachers(self, cur, school_id: str, teacher_ids: list[str]) -> dict[str, str]:
        """Return `{staff_id: staff_code}` for active teachers/admins in `school_id`."""
        if not teacher_ids:
            return {}
        rows = self.fetch_all(
            cur,
            """
            SELECT id::text, staff_code
            FROM staff_registry
            WHERE school_id = %s
              AND status = 'active'
              AND role IN ('TEACHER', 'TEACHER_ADMIN')
              AND id = ANY(%s::uuid[]);
            """,
            (school_id, teacher_ids),
        )
        return {r[0]: r[1] for r in rows}

    def list_target_teacher_ids(self, cur, school_id: str, notice_id: str) -> tuple[str, ...]:
        rows = self.fetch_all(
            cur,
            """
            SELECT recipient_id::text
            FROM communication_deliveries
            WHERE school_id = %s AND message_id = %s AND recipient_type = 'STAFF'
            ORDER BY created_at ASC, recipient_id ASC;
            """,
            (school_id, notice_id),
        )
        return tuple(r[0] for r in rows)

    def get_notice_by_id(
        self,
        cur,
        school_id: str,
        notice_id: str,
        *,
        for_update: bool = False,
        include_targets: bool = False,
    ) -> SchoolNoticeRow | None:
        lock_sql = " FOR UPDATE OF cm" if for_update else ""
        row = self.fetch_one(
            cur,
            f"""
            {self._SELECT}
            WHERE cm.school_id = %s
              AND cm.id = %s
              AND cm.channel = 'IN_APP'
              AND (cm.event_type LIKE 'NOTICE:%%' OR cm.event_type LIKE 'NOTICE_ARCHIVED:%%')
            {lock_sql};
            """,
            (school_id, notice_id),
        )
        if row is None:
            return None
        targets = self.list_target_teacher_ids(cur, school_id, notice_id) if include_targets else ()
        return self._to_row(row, targets)

    def create_notice(
        self,
        cur,
        *,
        school_id: str,
        title: str,
        body: str,
        event_type: str,
        audience_type: str,
        class_id: str | None,
        section_id: str | None,
        created_by: str,
        publish_now: bool,
        target_teachers: dict[str, str],
    ) -> SchoolNoticeRow:
        total_rec = len(target_teachers)
        db_status = "SENT" if publish_now else "QUEUED"
        sent_cnt = total_rec if publish_now else 0
        row = self.fetch_one(
            cur,
            """
            INSERT INTO communication_messages (
                school_id, channel, trigger_mode, event_type, audience_type,
                class_id, section_id, subject, body,
                total_recipients, sent_count, failed_count, status, created_by, sent_at
            )
            VALUES (
                %s, 'IN_APP', 'MANUAL', %s, %s,
                %s, %s, %s, %s,
                %s, %s, 0, %s, %s,
                CASE WHEN %s THEN CURRENT_TIMESTAMP ELSE NULL END
            )
            RETURNING id::text;
            """,
            (
                school_id,
                event_type,
                audience_type,
                class_id,
                section_id,
                title,
                body,
                total_rec,
                sent_cnt,
                db_status,
                created_by,
                publish_now,
            ),
        )
        assert row is not None
        notice_id = row[0]
        self._replace_staff_deliveries(
            cur,
            school_id=school_id,
            notice_id=notice_id,
            target_teachers=target_teachers,
            published=publish_now,
        )
        loaded = self.get_notice_by_id(cur, school_id, notice_id, include_targets=True)
        assert loaded is not None
        return loaded

    def _replace_staff_deliveries(
        self,
        cur,
        *,
        school_id: str,
        notice_id: str,
        target_teachers: dict[str, str],
        published: bool,
    ) -> None:
        cur.execute(
            "DELETE FROM communication_deliveries WHERE school_id = %s AND message_id = %s AND recipient_type = 'STAFF';",
            (school_id, notice_id),
        )
        deliv_status = "SENT" if published else "PENDING"
        for tid, tcode in target_teachers.items():
            cur.execute(
                """
                INSERT INTO communication_deliveries (
                    school_id, message_id, recipient_type, recipient_id, destination, status, sent_at
                )
                VALUES (
                    %s, %s, 'STAFF', %s, %s, %s,
                    CASE WHEN %s THEN CURRENT_TIMESTAMP ELSE NULL END
                );
                """,
                (school_id, notice_id, tid, tcode or tid, deliv_status, published),
            )

    def update_draft_notice(
        self,
        cur,
        *,
        school_id: str,
        notice_id: str,
        title: str,
        body: str,
        event_type: str,
        audience_type: str,
        class_id: str | None,
        section_id: str | None,
        target_teachers: dict[str, str] | None,
    ) -> SchoolNoticeRow | None:
        params: list[Any] = [title, body, event_type, audience_type, class_id, section_id]
        extra_set = ""
        if target_teachers is not None:
            extra_set = ", total_recipients = %s"
            params.append(len(target_teachers))
        params.extend([school_id, notice_id])

        row = self.fetch_one(
            cur,
            f"""
            UPDATE communication_messages
            SET subject = %s,
                body = %s,
                event_type = %s,
                audience_type = %s,
                class_id = %s,
                section_id = %s
                {extra_set}
            WHERE school_id = %s
              AND id = %s
              AND channel = 'IN_APP'
              AND status = 'QUEUED'
              AND sent_at IS NULL
              AND event_type LIKE 'NOTICE:%%'
            RETURNING id::text;
            """,
            tuple(params),
        )
        if row is None:
            return None
        if target_teachers is not None:
            self._replace_staff_deliveries(
                cur,
                school_id=school_id,
                notice_id=notice_id,
                target_teachers=target_teachers,
                published=False,
            )
        return self.get_notice_by_id(cur, school_id, notice_id, include_targets=True)

    def publish_notice(self, cur, *, school_id: str, notice_id: str) -> SchoolNoticeRow | None:
        row = self.fetch_one(
            cur,
            """
            UPDATE communication_messages
            SET status = 'SENT',
                sent_at = CURRENT_TIMESTAMP,
                sent_count = total_recipients
            WHERE school_id = %s
              AND id = %s
              AND channel = 'IN_APP'
              AND status = 'QUEUED'
              AND sent_at IS NULL
              AND event_type LIKE 'NOTICE:%%'
            RETURNING id::text;
            """,
            (school_id, notice_id),
        )
        if row is None:
            return None
        cur.execute(
            """
            UPDATE communication_deliveries
            SET status = 'SENT',
                sent_at = CURRENT_TIMESTAMP
            WHERE school_id = %s AND message_id = %s AND recipient_type = 'STAFF';
            """,
            (school_id, notice_id),
        )
        return self.get_notice_by_id(cur, school_id, notice_id, include_targets=True)

    def archive_notice(self, cur, *, school_id: str, notice_id: str, archived_event_type: str) -> SchoolNoticeRow | None:
        row = self.fetch_one(
            cur,
            """
            UPDATE communication_messages
            SET event_type = %s
            WHERE school_id = %s
              AND id = %s
              AND channel = 'IN_APP'
              AND event_type LIKE 'NOTICE:%%'
            RETURNING id::text;
            """,
            (archived_event_type, school_id, notice_id),
        )
        if row is None:
            return None
        return self.get_notice_by_id(cur, school_id, notice_id, include_targets=True)

    @staticmethod
    def _teacher_audience_sql() -> str:
        return """
            (
                cm.audience_type = 'ALL_PARENTS'
                OR (
                    cm.audience_type = 'STAFF'
                    AND (
                        NOT EXISTS (
                            SELECT 1 FROM communication_deliveries cd_any
                            WHERE cd_any.school_id = cm.school_id
                              AND cd_any.message_id = cm.id
                              AND cd_any.recipient_type = 'STAFF'
                        )
                        OR EXISTS (
                            SELECT 1 FROM communication_deliveries cd_me
                            WHERE cd_me.school_id = cm.school_id
                              AND cd_me.message_id = cm.id
                              AND cd_me.recipient_type = 'STAFF'
                              AND cd_me.recipient_id = %s
                        )
                    )
                )
                OR (
                    cm.audience_type = 'CLASS'
                    AND (
                        EXISTS (
                            SELECT 1 FROM class_teacher_assignments cta
                            JOIN academic_years ay ON ay.school_id = cta.school_id AND ay.id = cta.academic_year_id
                            WHERE cta.school_id = cm.school_id
                              AND cta.class_id = cm.class_id
                              AND cta.teacher_id = %s
                              AND cta.status = 'ACTIVE'
                              AND ay.status = 'ACTIVE'
                        )
                        OR EXISTS (
                            SELECT 1 FROM class_subjects cs
                            JOIN academic_years ay ON ay.school_id = cs.school_id AND ay.id = cs.academic_year_id
                            WHERE cs.school_id = cm.school_id
                              AND cs.class_id = cm.class_id
                              AND cs.teacher_id = %s
                              AND ay.status = 'ACTIVE'
                        )
                    )
                )
                OR (
                    cm.audience_type = 'SECTION'
                    AND (
                        EXISTS (
                            SELECT 1 FROM class_teacher_assignments cta
                            JOIN academic_years ay ON ay.school_id = cta.school_id AND ay.id = cta.academic_year_id
                            WHERE cta.school_id = cm.school_id
                              AND cta.class_id = cm.class_id
                              AND cta.section_id = cm.section_id
                              AND cta.teacher_id = %s
                              AND cta.status = 'ACTIVE'
                              AND ay.status = 'ACTIVE'
                        )
                        OR EXISTS (
                            SELECT 1 FROM class_subjects cs
                            JOIN academic_years ay ON ay.school_id = cs.school_id AND ay.id = cs.academic_year_id
                            WHERE cs.school_id = cm.school_id
                              AND cs.class_id = cm.class_id
                              AND (cs.section_id = cm.section_id OR cs.section_id IS NULL)
                              AND cs.teacher_id = %s
                              AND ay.status = 'ACTIVE'
                        )
                    )
                )
            )
        """

    def list_notices_for_admin(
        self,
        cur,
        *,
        school_id: str,
        state: str | None = None,
        category: str | None = None,
        class_id: str | None = None,
        section_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[SchoolNoticeRow]:
        clauses = [
            "cm.school_id = %s",
            "cm.channel = 'IN_APP'",
            "(cm.event_type LIKE 'NOTICE:%%' OR cm.event_type LIKE 'NOTICE_ARCHIVED:%%')",
        ]
        params: list[Any] = [school_id]
        if state == "DRAFT":
            clauses.append("cm.status = 'QUEUED' AND cm.sent_at IS NULL AND cm.event_type LIKE 'NOTICE:%%'")
        elif state == "PUBLISHED":
            clauses.append("cm.status = 'SENT' AND cm.sent_at IS NOT NULL AND cm.event_type LIKE 'NOTICE:%%'")
        elif state == "ARCHIVED":
            clauses.append("cm.event_type LIKE 'NOTICE_ARCHIVED:%%'")
        if category:
            clauses.append("(cm.event_type = %s OR cm.event_type = %s)")
            params.extend([encode_notice_event_type(category, archived=False), encode_notice_event_type(category, archived=True)])
        if class_id:
            clauses.append("cm.class_id = %s")
            params.append(class_id)
        if section_id:
            clauses.append("cm.section_id = %s")
            params.append(section_id)
        params.extend([limit, offset])

        rows = self.fetch_all(
            cur,
            f"""
            {self._SELECT}
            WHERE {' AND '.join(clauses)}
            ORDER BY COALESCE(cm.sent_at, cm.created_at) DESC, cm.created_at DESC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [self._to_row(r) for r in rows]

    def list_published_notices_for_teacher(
        self,
        cur,
        *,
        school_id: str,
        teacher_id: str,
        category: str | None = None,
        class_id: str | None = None,
        section_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[SchoolNoticeRow]:
        clauses = [
            "cm.school_id = %s",
            "cm.channel = 'IN_APP'",
            "cm.status = 'SENT'",
            "cm.sent_at IS NOT NULL",
            "cm.event_type LIKE 'NOTICE:%%'",
            self._teacher_audience_sql(),
        ]
        params: list[Any] = [school_id, teacher_id, teacher_id, teacher_id, teacher_id, teacher_id]
        if category:
            clauses.append("cm.event_type = %s")
            params.append(encode_notice_event_type(category, archived=False))
        if class_id:
            clauses.append("cm.class_id = %s")
            params.append(class_id)
        if section_id:
            clauses.append("cm.section_id = %s")
            params.append(section_id)
        params.extend([limit, offset])

        rows = self.fetch_all(
            cur,
            f"""
            {self._SELECT}
            WHERE {' AND '.join(clauses)}
            ORDER BY cm.sent_at DESC, cm.created_at DESC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [self._to_row(r) for r in rows]

    def get_published_notice_for_teacher(
        self,
        cur,
        *,
        school_id: str,
        teacher_id: str,
        notice_id: str,
    ) -> SchoolNoticeRow | None:
        row = self.fetch_one(
            cur,
            f"""
            {self._SELECT}
            WHERE cm.school_id = %s
              AND cm.id = %s
              AND cm.channel = 'IN_APP'
              AND cm.status = 'SENT'
              AND cm.sent_at IS NOT NULL
              AND cm.event_type LIKE 'NOTICE:%%'
              AND {self._teacher_audience_sql()};
            """,
            (school_id, notice_id, teacher_id, teacher_id, teacher_id, teacher_id, teacher_id),
        )
        return self._to_row(row) if row else None
