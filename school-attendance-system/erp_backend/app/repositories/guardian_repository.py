"""Repository for school-scoped guardians and soft-endable student_guardians relationships."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import re

from app.repositories.base import BaseRepository


def _digits_only(raw: str | None) -> str:
    return re.sub(r"\D", "", str(raw or ""))


@dataclass(frozen=True)
class GuardianRow:
    id: str
    school_id: str
    full_name: str
    mobile: str
    alternate_mobile: str | None
    email: str | None
    occupation: str | None
    address: str | None
    photo_file_id: str | None
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


@dataclass(frozen=True)
class StudentGuardianLinkRow:
    id: str
    school_id: str
    student_id: str
    student_code: str
    student_name: str
    student_status: str
    guardian_id: str
    guardian_name: str
    guardian_mobile: str
    guardian_email: str | None
    guardian_photo_file_id: str | None
    relationship: str
    is_primary_contact: bool
    is_emergency_contact: bool
    is_fee_payer: bool
    can_pickup: bool
    is_active: bool
    ended_at: datetime | None
    ended_by: str | None
    end_reason: str | None
    created_at: datetime | None


class GuardianRepository(BaseRepository):
    """Tenant-scoped SQL access for erp_db.guardians and erp_db.student_guardians."""

    _GUARDIAN_SELECT = """
        SELECT id::text, school_id::text, full_name, mobile, alternate_mobile,
               email, occupation, address, photo_file_id::text, is_active, created_at, updated_at
        FROM guardians
    """

    _LINK_SELECT = """
        SELECT sg.id::text, sg.school_id::text, sg.student_id::text,
               s.student_code, s.full_name, s.status,
               sg.guardian_id::text, g.full_name, g.mobile, g.email, g.photo_file_id::text,
               sg.relationship, sg.is_primary_contact, sg.is_emergency_contact, sg.is_fee_payer,
               sg.can_pickup, sg.is_active, sg.ended_at, sg.ended_by::text,
               sg.end_reason, sg.created_at
        FROM student_guardians sg
        JOIN students s ON s.school_id = sg.school_id AND s.id = sg.student_id
        JOIN guardians g ON g.school_id = sg.school_id AND g.id = sg.guardian_id
    """

    def create(
        self,
        cur,
        *,
        school_id: str,
        full_name: str,
        mobile: str,
        alternate_mobile: str | None = None,
        email: str | None = None,
        occupation: str | None = None,
        address: str | None = None,
    ) -> GuardianRow:
        row = self.fetch_one(
            cur,
            """
            INSERT INTO guardians (school_id, full_name, mobile, alternate_mobile, email, occupation, address)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING id::text, school_id::text, full_name, mobile, alternate_mobile,
                      email, occupation, address, photo_file_id::text, is_active, created_at, updated_at;
            """,
            (school_id, full_name, mobile, alternate_mobile, email, occupation, address),
        )
        return self._to_guardian(row)

    def get_by_id(self, cur, school_id: str, guardian_id: str) -> GuardianRow | None:
        row = self.fetch_one(
            cur,
            f"{self._GUARDIAN_SELECT} WHERE school_id = %s AND id = %s;",
            (school_id, guardian_id),
        )
        return self._to_guardian(row) if row else None

    def list_by_school(
        self,
        cur,
        school_id: str,
        *,
        search: str | None = None,
        is_active: bool | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[GuardianRow]:
        clauses = ["school_id = %s"]
        params: list[object] = [school_id]
        if is_active is not None:
            clauses.append("is_active = %s")
            params.append(is_active)
        if search:
            like = f"%{search}%"
            digits = _digits_only(search)
            if len(digits) >= 6:
                tail = digits[-10:] if len(digits) > 10 else digits
                d_like = f"%{tail}%"
                clauses.append(
                    "(full_name ILIKE %s OR mobile ILIKE %s OR COALESCE(email, '') ILIKE %s "
                    "OR regexp_replace(mobile, '[^0-9]', '', 'g') LIKE %s "
                    "OR regexp_replace(COALESCE(alternate_mobile, ''), '[^0-9]', '', 'g') LIKE %s)"
                )
                params.extend([like, like, like, d_like, d_like])
            else:
                clauses.append("(full_name ILIKE %s OR mobile ILIKE %s OR COALESCE(email, '') ILIKE %s)")
                params.extend([like, like, like])
        params.extend([limit, offset])

        rows = self.fetch_all(
            cur,
            f"""
            {self._GUARDIAN_SELECT}
            WHERE {' AND '.join(clauses)}
            ORDER BY full_name ASC, created_at DESC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [self._to_guardian(r) for r in rows]

    def update_guardian(
        self,
        cur,
        *,
        school_id: str,
        guardian_id: str,
        full_name: str,
        mobile: str,
        alternate_mobile: str | None,
        email: str | None,
        occupation: str | None,
        address: str | None,
        is_active: bool,
    ) -> GuardianRow | None:
        row = self.fetch_one(
            cur,
            """
            UPDATE guardians
            SET full_name = %s,
                mobile = %s,
                alternate_mobile = %s,
                email = %s,
                occupation = %s,
                address = %s,
                is_active = %s
            WHERE school_id = %s AND id = %s
            RETURNING id::text, school_id::text, full_name, mobile, alternate_mobile,
                      email, occupation, address, photo_file_id::text, is_active, created_at, updated_at;
            """,
            (full_name, mobile, alternate_mobile, email, occupation, address, is_active, school_id, guardian_id),
        )
        return self._to_guardian(row) if row else None

    def count_active_linked_students(self, cur, *, school_id: str, guardian_id: str) -> int:
        row = self.fetch_one(
            cur,
            """
            SELECT COUNT(*) FROM student_guardians
            WHERE school_id = %s AND guardian_id = %s AND is_active = TRUE;
            """,
            (school_id, guardian_id),
        )
        return int(row[0]) if row else 0

    def link_student(
        self,
        cur,
        *,
        school_id: str,
        student_id: str,
        guardian_id: str,
        relationship: str,
        is_primary_contact: bool = False,
        is_emergency_contact: bool = False,
        is_fee_payer: bool = False,
        can_pickup: bool = True,
    ) -> StudentGuardianLinkRow:
        inserted = self.fetch_one(
            cur,
            """
            INSERT INTO student_guardians (
                school_id, student_id, guardian_id, relationship,
                is_primary_contact, is_emergency_contact, is_fee_payer, can_pickup, is_active
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, TRUE)
            RETURNING id::text;
            """,
            (school_id, student_id, guardian_id, relationship, is_primary_contact, is_emergency_contact, is_fee_payer, can_pickup),
        )
        return self.get_link_by_id(cur, school_id, inserted[0])

    def get_link_by_id(self, cur, school_id: str, link_id: str) -> StudentGuardianLinkRow | None:
        row = self.fetch_one(
            cur,
            f"{self._LINK_SELECT} WHERE sg.school_id = %s AND sg.id = %s;",
            (school_id, link_id),
        )
        return self._to_link(row) if row else None

    def list_links_for_student(
        self, cur, *, school_id: str, student_id: str, include_history: bool = False
    ) -> list[StudentGuardianLinkRow]:
        active_clause = "" if include_history else " AND sg.is_active = TRUE AND g.is_active = TRUE"
        rows = self.fetch_all(
            cur,
            f"""
            {self._LINK_SELECT}
            WHERE sg.school_id = %s AND sg.student_id = %s{active_clause}
            ORDER BY sg.is_active DESC, sg.is_primary_contact DESC, sg.is_fee_payer DESC, sg.created_at ASC;
            """,
            (school_id, student_id),
        )
        return [self._to_link(r) for r in rows]

    def list_links_for_guardian(
        self, cur, *, school_id: str, guardian_id: str, include_history: bool = False
    ) -> list[StudentGuardianLinkRow]:
        active_clause = "" if include_history else " AND sg.is_active = TRUE"
        rows = self.fetch_all(
            cur,
            f"""
            {self._LINK_SELECT}
            WHERE sg.school_id = %s AND sg.guardian_id = %s{active_clause}
            ORDER BY sg.is_active DESC, s.full_name ASC;
            """,
            (school_id, guardian_id),
        )
        return [self._to_link(r) for r in rows]

    def list_links_by_school(
        self,
        cur,
        school_id: str,
        *,
        is_active: bool | None = True,
        limit: int = 100,
        offset: int = 0,
    ) -> list[StudentGuardianLinkRow]:
        clauses = ["sg.school_id = %s"]
        params: list[object] = [school_id]
        if is_active is not None:
            clauses.append("sg.is_active = %s")
            params.append(is_active)
            if is_active:
                clauses.append("g.is_active = TRUE")
        params.extend([limit, offset])
        rows = self.fetch_all(
            cur,
            f"""
            {self._LINK_SELECT}
            WHERE {' AND '.join(clauses)}
            ORDER BY sg.created_at ASC, sg.id ASC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [self._to_link(r) for r in rows]

    def list_siblings_for_student(self, cur, *, school_id: str, student_id: str) -> list[dict]:
        rows = self.fetch_all(
            cur,
            """
            SELECT DISTINCT sib.id::text, sib.student_code, sib.admission_no,
                   sib.full_name, sib.status, g.id::text AS shared_guardian_id,
                   g.full_name AS shared_guardian_name, sg_sib.relationship
            FROM student_guardians sg_me
            JOIN student_guardians sg_sib
              ON sg_sib.school_id = sg_me.school_id
             AND sg_sib.guardian_id = sg_me.guardian_id
             AND sg_sib.student_id <> sg_me.student_id
             AND sg_sib.is_active = TRUE
            JOIN guardians g
              ON g.school_id = sg_me.school_id
             AND g.id = sg_me.guardian_id
             AND g.is_active = TRUE
            JOIN students sib
              ON sib.school_id = sg_sib.school_id
             AND sib.id = sg_sib.student_id
            WHERE sg_me.school_id = %s
              AND sg_me.student_id = %s
              AND sg_me.is_active = TRUE
            ORDER BY sib.full_name ASC, sib.student_code ASC;
            """,
            (school_id, student_id),
        )
        return [
            {
                "student_id": r[0],
                "student_code": r[1],
                "admission_no": r[2],
                "full_name": r[3],
                "status": r[4],
                "shared_guardian_id": r[5],
                "shared_guardian_name": r[6],
                "relationship": r[7],
            }
            for r in rows
        ]

    def update_link(
        self,
        cur,
        *,
        school_id: str,
        link_id: str,
        relationship: str,
        is_primary_contact: bool,
        is_emergency_contact: bool,
        is_fee_payer: bool,
        can_pickup: bool,
    ) -> StudentGuardianLinkRow | None:
        updated = self.fetch_one(
            cur,
            """
            UPDATE student_guardians
            SET relationship = %s,
                is_primary_contact = %s,
                is_emergency_contact = %s,
                is_fee_payer = %s,
                can_pickup = %s
            WHERE school_id = %s AND id = %s AND is_active = TRUE
            RETURNING id::text;
            """,
            (relationship, is_primary_contact, is_emergency_contact, is_fee_payer, can_pickup, school_id, link_id),
        )
        return self.get_link_by_id(cur, school_id, link_id) if updated else None

    def soft_end_link(
        self,
        cur,
        *,
        school_id: str,
        link_id: str,
        ended_by: str,
        end_reason: str,
    ) -> StudentGuardianLinkRow | None:
        updated = self.fetch_one(
            cur,
            """
            UPDATE student_guardians
            SET is_active = FALSE,
                is_primary_contact = FALSE,
                is_emergency_contact = FALSE,
                is_fee_payer = FALSE,
                ended_at = CURRENT_TIMESTAMP,
                ended_by = %s,
                end_reason = %s
            WHERE school_id = %s AND id = %s AND is_active = TRUE
            RETURNING id::text;
            """,
            (ended_by, end_reason, school_id, link_id),
        )
        return self.get_link_by_id(cur, school_id, link_id) if updated else None

    @staticmethod
    def _to_guardian(row: tuple) -> GuardianRow:
        return GuardianRow(
            id=row[0],
            school_id=row[1],
            full_name=row[2],
            mobile=row[3],
            alternate_mobile=row[4],
            email=row[5],
            occupation=row[6],
            address=row[7],
            photo_file_id=row[8],
            is_active=bool(row[9]),
            created_at=row[10],
            updated_at=row[11],
        )

    @staticmethod
    def _to_link(row: tuple) -> StudentGuardianLinkRow:
        return StudentGuardianLinkRow(
            id=row[0],
            school_id=row[1],
            student_id=row[2],
            student_code=row[3],
            student_name=row[4],
            student_status=row[5],
            guardian_id=row[6],
            guardian_name=row[7],
            guardian_mobile=row[8],
            guardian_email=row[9],
            guardian_photo_file_id=row[10],
            relationship=row[11],
            is_primary_contact=bool(row[12]),
            is_emergency_contact=bool(row[13]),
            is_fee_payer=bool(row[14]),
            can_pickup=bool(row[15]),
            is_active=bool(row[16]),
            ended_at=row[17],
            ended_by=row[18],
            end_reason=row[19],
            created_at=row[20],
        )
