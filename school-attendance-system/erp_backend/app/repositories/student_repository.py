"""Repository for school-scoped student master records (Steps 7B & 7I)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
import re

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class StudentRow:
    id: str
    school_id: str
    student_code: str
    admission_no: str | None
    admission_application_id: str | None
    first_name: str
    middle_name: str | None
    last_name: str | None
    full_name: str
    date_of_birth: date | None
    gender: str | None
    blood_group: str | None
    nationality: str | None
    category: str | None
    religion: str | None
    identification_mark: str | None
    aadhaar_last4: str | None
    mobile: str | None
    email: str | None
    previous_school: str | None
    previous_school_address: str | None
    previous_class: str | None
    previous_education_board: str | None
    tc_number: str | None
    tc_date: date | None
    pen_number: str | None
    apaar_id: str | None
    admission_type: str
    transport_required: bool
    hostel_required: bool
    address: str | None
    current_address_line1: str | None
    current_address_line2: str | None
    current_village_locality: str | None
    city: str | None
    current_district: str | None
    state: str | None
    pincode: str | None
    current_country: str | None
    same_as_current_address: bool
    permanent_address_line1: str | None
    permanent_address_line2: str | None
    permanent_village_locality: str | None
    permanent_city: str | None
    permanent_district: str | None
    permanent_state: str | None
    permanent_pincode: str | None
    permanent_country: str | None
    admission_date: date
    photo_file_id: str | None
    status: str
    lifecycle_effective_date: date | None
    lifecycle_reason: str | None
    is_test: bool
    created_at: datetime | None
    updated_at: datetime | None

    def current_address_dict(self) -> dict[str, str | None]:
        return {
            "address_line_1": self.current_address_line1,
            "address_line_2": self.current_address_line2,
            "village_or_locality": self.current_village_locality,
            "city": self.city,
            "district": self.current_district,
            "state": self.state,
            "pincode": self.pincode,
            "country": self.current_country,
        }

    def permanent_address_dict(self) -> dict[str, str | None]:
        return {
            "address_line_1": self.permanent_address_line1,
            "address_line_2": self.permanent_address_line2,
            "village_or_locality": self.permanent_village_locality,
            "city": self.permanent_city,
            "district": self.permanent_district,
            "state": self.permanent_state,
            "pincode": self.permanent_pincode,
            "country": self.permanent_country,
        }


class StudentRepository(BaseRepository):
    """Tenant-scoped SQL access for erp_db.students."""

    _SELECT = """
        SELECT s.id::text, s.school_id::text, s.student_code, s.admission_no,
               s.admission_application_id::text, s.first_name, s.middle_name,
               s.last_name, s.full_name, s.date_of_birth, s.gender,
               s.blood_group, s.nationality, s.category, s.religion, s.identification_mark,
               s.aadhaar_last4, s.mobile, s.email,
               s.previous_school, s.previous_school_address, s.previous_class, s.previous_education_board,
               s.tc_number, s.tc_date, s.pen_number, s.apaar_id,
               s.admission_type, s.transport_required, s.hostel_required,
               s.address,
               s.current_address_line1, s.current_address_line2, s.current_village_locality,
               s.city, s.current_district, s.state, s.pincode, s.current_country,
               s.same_as_current_address,
               s.permanent_address_line1, s.permanent_address_line2, s.permanent_village_locality,
               s.permanent_city, s.permanent_district, s.permanent_state, s.permanent_pincode, s.permanent_country,
               s.admission_date, s.photo_file_id::text,
               s.status, s.lifecycle_effective_date, s.lifecycle_reason,
               s.is_test, s.created_at, s.updated_at
        FROM students s
    """

    def create(
        self,
        cur,
        *,
        school_id: str,
        student_code: str,
        admission_no: str | None,
        admission_application_id: str | None,
        first_name: str,
        middle_name: str | None,
        last_name: str | None,
        full_name: str,
        date_of_birth: date | None,
        gender: str | None,
        blood_group: str | None = None,
        nationality: str | None = None,
        category: str | None = None,
        religion: str | None = None,
        identification_mark: str | None = None,
        mobile: str | None = None,
        email: str | None = None,
        previous_school: str | None = None,
        previous_school_address: str | None = None,
        previous_class: str | None = None,
        previous_education_board: str | None = None,
        tc_number: str | None = None,
        tc_date: date | None = None,
        pen_number: str | None = None,
        apaar_id: str | None = None,
        admission_type: str = "NEW",
        transport_required: bool = False,
        hostel_required: bool = False,
        address: str | None = None,
        city: str | None = None,
        state: str | None = None,
        pincode: str | None = None,
        current_address: dict[str, str | None] | None = None,
        permanent_address: dict[str, str | None] | None = None,
        same_as_current_address: bool = False,
        admission_date: date | None = None,
        status: str = "ACTIVE",
        is_test: bool = False,
    ) -> StudentRow:
        ca = current_address or {}
        pa = permanent_address or {}
        eff_line1 = ca.get("address_line_1") if ca.get("address_line_1") is not None else (address[:200] if address else None)
        eff_city = ca.get("city") if ca.get("city") is not None else city
        eff_state = ca.get("state") if ca.get("state") is not None else state
        eff_pin = ca.get("pincode") if ca.get("pincode") is not None else pincode
        inserted = self.fetch_one(
            cur,
            """
            INSERT INTO students (
                school_id, student_code, admission_no, admission_application_id,
                first_name, middle_name, last_name, full_name,
                date_of_birth, gender, blood_group, nationality, category, religion, identification_mark,
                mobile, email,
                previous_school, previous_school_address, previous_class, previous_education_board,
                tc_number, tc_date, pen_number, apaar_id,
                admission_type, transport_required, hostel_required,
                address,
                current_address_line1, current_address_line2, current_village_locality,
                city, current_district, state, pincode, current_country,
                same_as_current_address,
                permanent_address_line1, permanent_address_line2, permanent_village_locality,
                permanent_city, permanent_district, permanent_state, permanent_pincode, permanent_country,
                admission_date, status, is_test
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                COALESCE(%s, CURRENT_DATE), %s, %s
            )
            RETURNING id::text;
            """,
            (
                school_id, student_code, admission_no, admission_application_id,
                first_name, middle_name, last_name, full_name,
                date_of_birth, gender, blood_group, nationality, category, religion, identification_mark,
                mobile, email,
                previous_school, previous_school_address, previous_class, previous_education_board,
                tc_number, tc_date, pen_number, apaar_id,
                admission_type, transport_required, hostel_required,
                address,
                eff_line1, ca.get("address_line_2"), ca.get("village_or_locality"),
                eff_city, ca.get("district"), eff_state, eff_pin, ca.get("country"),
                same_as_current_address,
                pa.get("address_line_1"), pa.get("address_line_2"), pa.get("village_or_locality"),
                pa.get("city"), pa.get("district"), pa.get("state"), pa.get("pincode"), pa.get("country"),
                admission_date, status, is_test,
            ),
        )
        return self.get_by_id(cur, school_id, inserted[0])  # type: ignore[return-value]

    def get_by_id(self, cur, school_id: str, student_id: str, *, for_update: bool = False) -> StudentRow | None:
        if for_update:
            self.fetch_one(
                cur,
                "SELECT id::text FROM students WHERE school_id = %s AND id = %s FOR UPDATE;",
                (school_id, student_id),
            )
        row = self.fetch_one(
            cur,
            f"{self._SELECT} WHERE s.school_id = %s AND s.id = %s;",
            (school_id, student_id),
        )
        return self._to_row(row) if row else None

    def get_by_application_id(self, cur, school_id: str, app_id: str) -> StudentRow | None:
        row = self.fetch_one(
            cur,
            f"{self._SELECT} WHERE s.school_id = %s AND s.admission_application_id = %s;",
            (school_id, app_id),
        )
        return self._to_row(row) if row else None

    def is_teacher_assigned_to_student(self, cur, *, school_id: str, teacher_id: str, student_id: str) -> bool:
        row = self.fetch_one(
            cur,
            """
            SELECT EXISTS (
                SELECT 1
                FROM student_enrollments se
                WHERE se.school_id = %s
                  AND se.student_id = %s
                  AND (
                      EXISTS (
                          SELECT 1
                          FROM class_teacher_assignments cta
                          WHERE cta.school_id = se.school_id
                            AND cta.academic_year_id = se.academic_year_id
                            AND cta.section_id = se.section_id
                            AND cta.teacher_id = %s
                            AND cta.status = 'ACTIVE'
                      )
                      OR EXISTS (
                          SELECT 1
                          FROM class_subjects cs
                          WHERE cs.school_id = se.school_id
                            AND cs.academic_year_id = se.academic_year_id
                            AND cs.class_id = se.class_id
                            AND (cs.section_id IS NULL OR cs.section_id = se.section_id)
                            AND cs.teacher_id = %s
                      )
                  )
            );
            """,
            (school_id, student_id, teacher_id, teacher_id),
        )
        return bool(row and row[0])

    def list_by_school(
        self,
        cur,
        school_id: str,
        *,
        status: str | None = None,
        search: str | None = None,
        academic_year_id: str | None = None,
        class_id: str | None = None,
        section_id: str | None = None,
        guardian_id: str | None = None,
        teacher_scope_id: str | None = None,
        sort_by: str = "created_at",
        sort_dir: str = "desc",
        limit: int = 50,
        offset: int = 0,
    ) -> list[StudentRow]:
        clauses = ["s.school_id = %s"]
        params: list[object] = [school_id]
        if status is not None:
            clauses.append("s.status = %s")
            params.append(status)
        if guardian_id is not None:
            clauses.append(
                """
                EXISTS (
                    SELECT 1 FROM student_guardians sg_f
                    JOIN guardians g_f ON g_f.school_id = sg_f.school_id AND g_f.id = sg_f.guardian_id
                    WHERE sg_f.school_id = s.school_id
                      AND sg_f.student_id = s.id
                      AND sg_f.is_active = TRUE
                      AND g_f.is_active = TRUE
                      AND sg_f.guardian_id = %s
                )
                """
            )
            params.append(guardian_id)
        if search:
            like = f"%{search}%"
            digits = re.sub(r"\D", "", search)
            roll_clause = (
                "EXISTS (SELECT 1 FROM student_enrollments se_s WHERE se_s.school_id = s.school_id "
                "AND se_s.student_id = s.id AND COALESCE(se_s.roll_no, '') ILIKE %s)"
            )
            if len(digits) >= 6:
                tail = digits[-10:] if len(digits) > 10 else digits
                d_like = f"%{tail}%"
                g_clause = (
                    "EXISTS (SELECT 1 FROM student_guardians sg_s "
                    "JOIN guardians g_s ON g_s.school_id = sg_s.school_id AND g_s.id = sg_s.guardian_id "
                    "WHERE sg_s.school_id = s.school_id AND sg_s.student_id = s.id AND sg_s.is_active = TRUE AND g_s.is_active = TRUE "
                    "AND (g_s.full_name ILIKE %s OR g_s.mobile ILIKE %s "
                    "OR regexp_replace(g_s.mobile, '[^0-9]', '', 'g') LIKE %s "
                    "OR regexp_replace(COALESCE(g_s.alternate_mobile, ''), '[^0-9]', '', 'g') LIKE %s))"
                )
                clauses.append(
                    f"(s.student_code ILIKE %s OR COALESCE(s.admission_no, '') ILIKE %s OR s.full_name ILIKE %s "
                    f"OR regexp_replace(COALESCE(s.mobile, ''), '[^0-9]', '', 'g') LIKE %s OR {roll_clause} OR {g_clause})"
                )
                params.extend([like, like, like, d_like, like, like, like, d_like, d_like])
            else:
                g_clause = (
                    "EXISTS (SELECT 1 FROM student_guardians sg_s "
                    "JOIN guardians g_s ON g_s.school_id = sg_s.school_id AND g_s.id = sg_s.guardian_id "
                    "WHERE sg_s.school_id = s.school_id AND sg_s.student_id = s.id AND sg_s.is_active = TRUE AND g_s.is_active = TRUE "
                    "AND (g_s.full_name ILIKE %s OR g_s.mobile ILIKE %s))"
                )
                clauses.append(
                    f"(s.student_code ILIKE %s OR COALESCE(s.admission_no, '') ILIKE %s OR s.full_name ILIKE %s "
                    f"OR {roll_clause} OR {g_clause})"
                )
                params.extend([like, like, like, like, like, like])
        if academic_year_id or class_id or section_id:
            enr_clauses = ["se.school_id = s.school_id", "se.student_id = s.id"]
            if academic_year_id:
                enr_clauses.append("se.academic_year_id = %s")
                params.append(academic_year_id)
            if class_id:
                enr_clauses.append("se.class_id = %s")
                params.append(class_id)
            if section_id:
                enr_clauses.append("se.section_id = %s")
                params.append(section_id)
            clauses.append(f"EXISTS (SELECT 1 FROM student_enrollments se WHERE {' AND '.join(enr_clauses)})")
        if teacher_scope_id is not None:
            clauses.append(
                """
                EXISTS (
                    SELECT 1
                    FROM student_enrollments se_t
                    WHERE se_t.school_id = s.school_id
                      AND se_t.student_id = s.id
                      AND (
                          EXISTS (
                              SELECT 1 FROM class_teacher_assignments cta
                              WHERE cta.school_id = se_t.school_id
                                AND cta.academic_year_id = se_t.academic_year_id
                                AND cta.section_id = se_t.section_id
                                AND cta.teacher_id = %s
                                AND cta.status = 'ACTIVE'
                          )
                          OR EXISTS (
                              SELECT 1 FROM class_subjects cs
                              WHERE cs.school_id = se_t.school_id
                                AND cs.academic_year_id = se_t.academic_year_id
                                AND cs.class_id = se_t.class_id
                                AND (cs.section_id IS NULL OR cs.section_id = se_t.section_id)
                                AND cs.teacher_id = %s
                          )
                      )
                )
                """
            )
            params.extend([teacher_scope_id, teacher_scope_id])

        sort_col = {
            "created_at": "s.created_at",
            "full_name": "s.full_name",
            "student_code": "s.student_code",
            "admission_date": "s.admission_date",
        }.get(sort_by, "s.created_at")
        order_dir = "ASC" if sort_dir == "asc" else "DESC"
        params.extend([limit, offset])

        rows = self.fetch_all(
            cur,
            f"""
            {self._SELECT}
            WHERE {' AND '.join(clauses)}
            ORDER BY {sort_col} {order_dir}, s.id ASC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [self._to_row(r) for r in rows]

    def update_profile(
        self,
        cur,
        *,
        school_id: str,
        student_id: str,
        admission_no: str | None,
        first_name: str,
        middle_name: str | None,
        last_name: str | None,
        full_name: str,
        date_of_birth: date | None,
        gender: str | None,
        blood_group: str | None,
        nationality: str | None,
        category: str | None,
        religion: str | None,
        identification_mark: str | None,
        mobile: str | None,
        email: str | None,
        previous_school: str | None,
        previous_school_address: str | None,
        previous_class: str | None,
        previous_education_board: str | None,
        tc_number: str | None,
        tc_date: date | None,
        pen_number: str | None,
        apaar_id: str | None,
        admission_type: str,
        transport_required: bool,
        hostel_required: bool,
        address: str | None,
        current_address: dict[str, str | None],
        permanent_address: dict[str, str | None],
        same_as_current_address: bool,
    ) -> StudentRow | None:
        updated = self.fetch_one(
            cur,
            """
            UPDATE students
            SET admission_no = %s,
                first_name = %s,
                middle_name = %s,
                last_name = %s,
                full_name = %s,
                date_of_birth = %s,
                gender = %s,
                blood_group = %s,
                nationality = %s,
                category = %s,
                religion = %s,
                identification_mark = %s,
                mobile = %s,
                email = %s,
                previous_school = %s,
                previous_school_address = %s,
                previous_class = %s,
                previous_education_board = %s,
                tc_number = %s,
                tc_date = %s,
                pen_number = %s,
                apaar_id = %s,
                admission_type = %s,
                transport_required = %s,
                hostel_required = %s,
                address = %s,
                current_address_line1 = %s,
                current_address_line2 = %s,
                current_village_locality = %s,
                city = %s,
                current_district = %s,
                state = %s,
                pincode = %s,
                current_country = %s,
                same_as_current_address = %s,
                permanent_address_line1 = %s,
                permanent_address_line2 = %s,
                permanent_village_locality = %s,
                permanent_city = %s,
                permanent_district = %s,
                permanent_state = %s,
                permanent_pincode = %s,
                permanent_country = %s
            WHERE school_id = %s AND id = %s
            RETURNING id::text;
            """,
            (
                admission_no, first_name, middle_name, last_name, full_name,
                date_of_birth, gender, blood_group, nationality, category, religion, identification_mark,
                mobile, email,
                previous_school, previous_school_address, previous_class, previous_education_board,
                tc_number, tc_date, pen_number, apaar_id,
                admission_type, transport_required, hostel_required,
                address,
                current_address.get("address_line_1"), current_address.get("address_line_2"),
                current_address.get("village_or_locality"), current_address.get("city"),
                current_address.get("district"), current_address.get("state"),
                current_address.get("pincode"), current_address.get("country"),
                same_as_current_address,
                permanent_address.get("address_line_1"), permanent_address.get("address_line_2"),
                permanent_address.get("village_or_locality"), permanent_address.get("city"),
                permanent_address.get("district"), permanent_address.get("state"),
                permanent_address.get("pincode"), permanent_address.get("country"),
                school_id, student_id,
            ),
        )
        return self.get_by_id(cur, school_id, student_id) if updated else None

    def set_blood_group(self, cur, *, school_id: str, student_id: str, blood_group: str | None) -> None:
        cur.execute(
            "UPDATE students SET blood_group = %s WHERE school_id = %s AND id = %s;",
            (blood_group, school_id, student_id),
        )

    def set_lifecycle_status(
        self,
        cur,
        *,
        school_id: str,
        student_id: str,
        status: str,
        effective_date: date,
        reason: str,
    ) -> StudentRow | None:
        updated = self.fetch_one(
            cur,
            """
            UPDATE students
            SET status = %s,
                lifecycle_effective_date = %s,
                lifecycle_reason = %s
            WHERE school_id = %s AND id = %s
            RETURNING id::text;
            """,
            (status, effective_date, reason, school_id, student_id),
        )
        return self.get_by_id(cur, school_id, student_id) if updated else None

    def attach_admission_photo_from_files(
        self, cur, *, school_id: str, application_id: str, student_id: str
    ) -> str | None:
        """Link the latest non-deleted admission PHOTO file onto a newly converted student."""
        row = self.fetch_one(
            cur,
            """
            SELECT id::text
            FROM files
            WHERE school_id = %s
              AND owner_entity_type = 'ADMISSION'
              AND owner_entity_id = %s
              AND category = 'PHOTO'
              AND is_deleted = FALSE
            ORDER BY created_at DESC
            LIMIT 1;
            """,
            (school_id, application_id),
        )
        if not row or not row[0]:
            return None
        cur.execute(
            """
            UPDATE students
            SET photo_file_id = %s
            WHERE school_id = %s AND id = %s AND photo_file_id IS NULL;
            """,
            (row[0], school_id, student_id),
        )
        return row[0]

    @staticmethod
    def _to_row(row: tuple) -> StudentRow:
        return StudentRow(
            id=row[0],
            school_id=row[1],
            student_code=row[2],
            admission_no=row[3],
            admission_application_id=row[4],
            first_name=row[5],
            middle_name=row[6],
            last_name=row[7],
            full_name=row[8],
            date_of_birth=row[9],
            gender=row[10],
            blood_group=row[11],
            nationality=row[12],
            category=row[13],
            religion=row[14],
            identification_mark=row[15],
            aadhaar_last4=row[16],
            mobile=row[17],
            email=row[18],
            previous_school=row[19],
            previous_school_address=row[20],
            previous_class=row[21],
            previous_education_board=row[22],
            tc_number=row[23],
            tc_date=row[24],
            pen_number=row[25],
            apaar_id=row[26],
            admission_type=row[27],
            transport_required=bool(row[28]),
            hostel_required=bool(row[29]),
            address=row[30],
            current_address_line1=row[31],
            current_address_line2=row[32],
            current_village_locality=row[33],
            city=row[34],
            current_district=row[35],
            state=row[36],
            pincode=row[37],
            current_country=row[38],
            same_as_current_address=bool(row[39]),
            permanent_address_line1=row[40],
            permanent_address_line2=row[41],
            permanent_village_locality=row[42],
            permanent_city=row[43],
            permanent_district=row[44],
            permanent_state=row[45],
            permanent_pincode=row[46],
            permanent_country=row[47],
            admission_date=row[48],
            photo_file_id=row[49],
            status=row[50],
            lifecycle_effective_date=row[51],
            lifecycle_reason=row[52],
            is_test=bool(row[53]),
            created_at=row[54],
            updated_at=row[55],
        )
