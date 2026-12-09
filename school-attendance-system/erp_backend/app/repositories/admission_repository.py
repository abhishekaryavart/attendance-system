"""Repository for school-scoped admission_applications (Steps 7A & 7I)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class AdmissionRow:
    id: str
    school_id: str
    application_no: str
    academic_year_id: str
    academic_year_code: str | None
    applied_class_id: str
    applied_class_code: str | None
    applied_class_name: str | None
    student_name: str
    date_of_birth: date | None
    gender: str | None
    blood_group: str | None
    nationality: str | None
    religion: str | None
    category: str | None
    identification_mark: str | None
    student_mobile: str | None
    student_email: str | None
    guardian_name: str
    guardian_phone: str
    guardian_email: str | None
    address: str | None
    current_address_line1: str | None
    current_address_line2: str | None
    current_village_locality: str | None
    current_city: str | None
    current_district: str | None
    current_state: str | None
    current_pincode: str | None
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
    admission_status: str
    application_fee_amount: Decimal
    reviewed_by: str | None
    reviewed_at: datetime | None
    remarks: str | None
    created_at: datetime | None
    updated_at: datetime | None

    def current_address_dict(self) -> dict[str, str | None]:
        return {
            "address_line_1": self.current_address_line1,
            "address_line_2": self.current_address_line2,
            "village_or_locality": self.current_village_locality,
            "city": self.current_city,
            "district": self.current_district,
            "state": self.current_state,
            "pincode": self.current_pincode,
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


class AdmissionRepository(BaseRepository):
    """Tenant-scoped SQL access for erp_db.admission_applications."""

    _SELECT = """
        SELECT aa.id::text, aa.school_id::text, aa.application_no,
               aa.academic_year_id::text, ay.year_code,
               aa.applied_class_id::text, c.class_code, c.name,
               aa.student_name, aa.date_of_birth, aa.gender,
               aa.blood_group, aa.nationality, aa.religion, aa.category,
               aa.identification_mark, aa.student_mobile, aa.student_email,
               aa.guardian_name, aa.guardian_phone, aa.guardian_email,
               aa.address,
               aa.current_address_line1, aa.current_address_line2, aa.current_village_locality,
               aa.current_city, aa.current_district, aa.current_state, aa.current_pincode, aa.current_country,
               aa.same_as_current_address,
               aa.permanent_address_line1, aa.permanent_address_line2, aa.permanent_village_locality,
               aa.permanent_city, aa.permanent_district, aa.permanent_state, aa.permanent_pincode, aa.permanent_country,
               aa.previous_school, aa.previous_school_address, aa.previous_class, aa.previous_education_board,
               aa.tc_number, aa.tc_date, aa.pen_number, aa.apaar_id,
               aa.admission_type, aa.transport_required, aa.hostel_required,
               aa.admission_status, aa.application_fee_amount,
               aa.reviewed_by::text, aa.reviewed_at, aa.remarks,
               aa.created_at, aa.updated_at
        FROM admission_applications aa
        JOIN academic_years ay ON ay.school_id = aa.school_id AND ay.id = aa.academic_year_id
        JOIN classes c ON c.school_id = aa.school_id AND c.id = aa.applied_class_id
    """

    def create(
        self,
        cur,
        *,
        school_id: str,
        application_no: str,
        academic_year_id: str,
        applied_class_id: str,
        student_name: str,
        date_of_birth: date | None,
        gender: str | None,
        guardian_name: str,
        guardian_phone: str,
        guardian_email: str | None,
        address: str | None,
        previous_school: str | None,
        admission_status: str = "APPLIED",
        remarks: str | None = None,
        blood_group: str | None = None,
        nationality: str | None = None,
        religion: str | None = None,
        category: str | None = None,
        identification_mark: str | None = None,
        student_mobile: str | None = None,
        student_email: str | None = None,
        current_address: dict[str, str | None] | None = None,
        permanent_address: dict[str, str | None] | None = None,
        same_as_current_address: bool = False,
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
    ) -> AdmissionRow:
        ca = current_address or {}
        pa = permanent_address or {}
        inserted = self.fetch_one(
            cur,
            """
            INSERT INTO admission_applications (
                school_id, application_no, academic_year_id, applied_class_id,
                student_name, date_of_birth, gender,
                blood_group, nationality, religion, category, identification_mark,
                student_mobile, student_email,
                guardian_name, guardian_phone, guardian_email, address,
                current_address_line1, current_address_line2, current_village_locality,
                current_city, current_district, current_state, current_pincode, current_country,
                same_as_current_address,
                permanent_address_line1, permanent_address_line2, permanent_village_locality,
                permanent_city, permanent_district, permanent_state, permanent_pincode, permanent_country,
                previous_school, previous_school_address, previous_class, previous_education_board,
                tc_number, tc_date, pen_number, apaar_id,
                admission_type, transport_required, hostel_required,
                admission_status, remarks
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s
            )
            RETURNING id::text;
            """,
            (
                school_id, application_no, academic_year_id, applied_class_id,
                student_name, date_of_birth, gender,
                blood_group, nationality, religion, category, identification_mark,
                student_mobile, student_email,
                guardian_name, guardian_phone, guardian_email, address,
                ca.get("address_line_1"), ca.get("address_line_2"), ca.get("village_or_locality"),
                ca.get("city"), ca.get("district"), ca.get("state"), ca.get("pincode"), ca.get("country"),
                same_as_current_address,
                pa.get("address_line_1"), pa.get("address_line_2"), pa.get("village_or_locality"),
                pa.get("city"), pa.get("district"), pa.get("state"), pa.get("pincode"), pa.get("country"),
                previous_school, previous_school_address, previous_class, previous_education_board,
                tc_number, tc_date, pen_number, apaar_id,
                admission_type, transport_required, hostel_required,
                admission_status, remarks,
            ),
        )
        return self.get_by_id(cur, school_id, inserted[0])  # type: ignore[return-value]

    def get_by_id(self, cur, school_id: str, app_id: str, *, for_update: bool = False) -> AdmissionRow | None:
        if for_update:
            self.fetch_one(
                cur,
                "SELECT id::text FROM admission_applications WHERE school_id = %s AND id = %s FOR UPDATE;",
                (school_id, app_id),
            )
        row = self.fetch_one(
            cur,
            f"{self._SELECT} WHERE aa.school_id = %s AND aa.id = %s;",
            (school_id, app_id),
        )
        return self._to_row(row) if row else None

    def list_by_school(
        self,
        cur,
        school_id: str,
        *,
        status: str | None = None,
        academic_year_id: str | None = None,
        applied_class_id: str | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[AdmissionRow]:
        clauses = ["aa.school_id = %s"]
        params: list[object] = [school_id]
        if status is not None:
            clauses.append("aa.admission_status = %s")
            params.append(status)
        if academic_year_id is not None:
            clauses.append("aa.academic_year_id = %s")
            params.append(academic_year_id)
        if applied_class_id is not None:
            clauses.append("aa.applied_class_id = %s")
            params.append(applied_class_id)
        if search:
            like = f"%{search}%"
            clauses.append("(aa.application_no ILIKE %s OR aa.student_name ILIKE %s OR aa.guardian_phone ILIKE %s)")
            params.extend([like, like, like])
        params.extend([limit, offset])

        rows = self.fetch_all(
            cur,
            f"""
            {self._SELECT}
            WHERE {' AND '.join(clauses)}
            ORDER BY aa.created_at DESC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [self._to_row(r) for r in rows]

    def update_fields(
        self,
        cur,
        *,
        school_id: str,
        app_id: str,
        academic_year_id: str,
        applied_class_id: str,
        student_name: str,
        date_of_birth: date | None,
        gender: str | None,
        blood_group: str | None,
        nationality: str | None,
        religion: str | None,
        category: str | None,
        identification_mark: str | None,
        student_mobile: str | None,
        student_email: str | None,
        guardian_name: str,
        guardian_phone: str,
        guardian_email: str | None,
        address: str | None,
        current_address: dict[str, str | None],
        permanent_address: dict[str, str | None],
        same_as_current_address: bool,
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
        remarks: str | None,
    ) -> AdmissionRow | None:
        updated = self.fetch_one(
            cur,
            """
            UPDATE admission_applications
            SET academic_year_id = %s,
                applied_class_id = %s,
                student_name = %s,
                date_of_birth = %s,
                gender = %s,
                blood_group = %s,
                nationality = %s,
                religion = %s,
                category = %s,
                identification_mark = %s,
                student_mobile = %s,
                student_email = %s,
                guardian_name = %s,
                guardian_phone = %s,
                guardian_email = %s,
                address = %s,
                current_address_line1 = %s,
                current_address_line2 = %s,
                current_village_locality = %s,
                current_city = %s,
                current_district = %s,
                current_state = %s,
                current_pincode = %s,
                current_country = %s,
                same_as_current_address = %s,
                permanent_address_line1 = %s,
                permanent_address_line2 = %s,
                permanent_village_locality = %s,
                permanent_city = %s,
                permanent_district = %s,
                permanent_state = %s,
                permanent_pincode = %s,
                permanent_country = %s,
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
                remarks = %s
            WHERE school_id = %s AND id = %s
            RETURNING id::text;
            """,
            (
                academic_year_id, applied_class_id,
                student_name, date_of_birth, gender,
                blood_group, nationality, religion, category, identification_mark,
                student_mobile, student_email,
                guardian_name, guardian_phone, guardian_email, address,
                current_address.get("address_line_1"), current_address.get("address_line_2"),
                current_address.get("village_or_locality"), current_address.get("city"),
                current_address.get("district"), current_address.get("state"),
                current_address.get("pincode"), current_address.get("country"),
                same_as_current_address,
                permanent_address.get("address_line_1"), permanent_address.get("address_line_2"),
                permanent_address.get("village_or_locality"), permanent_address.get("city"),
                permanent_address.get("district"), permanent_address.get("state"),
                permanent_address.get("pincode"), permanent_address.get("country"),
                previous_school, previous_school_address, previous_class, previous_education_board,
                tc_number, tc_date, pen_number, apaar_id,
                admission_type, transport_required, hostel_required, remarks,
                school_id, app_id,
            ),
        )
        return self.get_by_id(cur, school_id, app_id) if updated else None

    def set_status(
        self,
        cur,
        *,
        school_id: str,
        app_id: str,
        admission_status: str,
        reviewed_by: str,
        remarks: str | None = None,
    ) -> AdmissionRow | None:
        updated = self.fetch_one(
            cur,
            """
            UPDATE admission_applications
            SET admission_status = %s,
                reviewed_by = %s,
                reviewed_at = CURRENT_TIMESTAMP,
                remarks = COALESCE(%s, remarks)
            WHERE school_id = %s AND id = %s
            RETURNING id::text;
            """,
            (admission_status, reviewed_by, remarks, school_id, app_id),
        )
        return self.get_by_id(cur, school_id, app_id) if updated else None

    @staticmethod
    def _to_row(row: tuple) -> AdmissionRow:
        return AdmissionRow(
            id=row[0],
            school_id=row[1],
            application_no=row[2],
            academic_year_id=row[3],
            academic_year_code=row[4],
            applied_class_id=row[5],
            applied_class_code=row[6],
            applied_class_name=row[7],
            student_name=row[8],
            date_of_birth=row[9],
            gender=row[10],
            blood_group=row[11],
            nationality=row[12],
            religion=row[13],
            category=row[14],
            identification_mark=row[15],
            student_mobile=row[16],
            student_email=row[17],
            guardian_name=row[18],
            guardian_phone=row[19],
            guardian_email=row[20],
            address=row[21],
            current_address_line1=row[22],
            current_address_line2=row[23],
            current_village_locality=row[24],
            current_city=row[25],
            current_district=row[26],
            current_state=row[27],
            current_pincode=row[28],
            current_country=row[29],
            same_as_current_address=bool(row[30]),
            permanent_address_line1=row[31],
            permanent_address_line2=row[32],
            permanent_village_locality=row[33],
            permanent_city=row[34],
            permanent_district=row[35],
            permanent_state=row[36],
            permanent_pincode=row[37],
            permanent_country=row[38],
            previous_school=row[39],
            previous_school_address=row[40],
            previous_class=row[41],
            previous_education_board=row[42],
            tc_number=row[43],
            tc_date=row[44],
            pen_number=row[45],
            apaar_id=row[46],
            admission_type=row[47],
            transport_required=bool(row[48]),
            hostel_required=bool(row[49]),
            admission_status=row[50],
            application_fee_amount=row[51],
            reviewed_by=row[52],
            reviewed_at=row[53],
            remarks=row[54],
            created_at=row[55],
            updated_at=row[56],
        )
