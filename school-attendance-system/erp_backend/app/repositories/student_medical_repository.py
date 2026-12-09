"""Repository for restricted school-scoped student_medical_profiles (Step 7I PHI Isolation)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class MedicalProfileRow:
    id: str
    school_id: str
    student_id: str | None
    admission_application_id: str | None
    blood_group: str | None
    allergies: str | None
    existing_medical_conditions: str | None
    regular_medication: str | None
    special_medical_requirements: str | None
    disability_requirements: str | None
    emergency_contact_name: str | None
    emergency_contact_relationship: str | None
    emergency_contact_number: str | None
    created_at: datetime | None
    updated_at: datetime | None


class StudentMedicalRepository(BaseRepository):
    """Restricted SQL access for student_medical_profiles. Joins single authoritative blood_group."""

    _SELECT_BASE = """
        SELECT smp.id::text, smp.school_id::text, smp.student_id::text, smp.admission_application_id::text,
               COALESCE(s.blood_group, aa.blood_group) AS blood_group,
               smp.allergies, smp.existing_medical_conditions, smp.regular_medication,
               smp.special_medical_requirements, smp.disability_requirements,
               smp.emergency_contact_name, smp.emergency_contact_relationship, smp.emergency_contact_number,
               smp.created_at, smp.updated_at
        FROM student_medical_profiles smp
        LEFT JOIN students s ON s.school_id = smp.school_id AND s.id = smp.student_id
        LEFT JOIN admission_applications aa ON aa.school_id = smp.school_id AND aa.id = smp.admission_application_id
    """

    def get_by_student(self, cur, school_id: str, student_id: str) -> MedicalProfileRow | None:
        row = self.fetch_one(
            cur,
            f"{self._SELECT_BASE} WHERE smp.school_id = %s AND smp.student_id = %s;",
            (school_id, student_id),
        )
        return self._to_row(row) if row else None

    def get_by_admission(self, cur, school_id: str, application_id: str) -> MedicalProfileRow | None:
        row = self.fetch_one(
            cur,
            f"{self._SELECT_BASE} WHERE smp.school_id = %s AND smp.admission_application_id = %s;",
            (school_id, application_id),
        )
        return self._to_row(row) if row else None

    def upsert_for_student(
        self,
        cur,
        *,
        school_id: str,
        student_id: str,
        allergies: str | None,
        existing_medical_conditions: str | None,
        regular_medication: str | None,
        special_medical_requirements: str | None,
        disability_requirements: str | None,
        emergency_contact_name: str | None,
        emergency_contact_relationship: str | None,
        emergency_contact_number: str | None,
    ) -> MedicalProfileRow:
        existing = self.get_by_student(cur, school_id, student_id)
        if existing is None:
            self.fetch_one(
                cur,
                """
                INSERT INTO student_medical_profiles (
                    school_id, student_id, allergies, existing_medical_conditions, regular_medication,
                    special_medical_requirements, disability_requirements,
                    emergency_contact_name, emergency_contact_relationship, emergency_contact_number
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id::text;
                """,
                (
                    school_id, student_id, allergies, existing_medical_conditions, regular_medication,
                    special_medical_requirements, disability_requirements,
                    emergency_contact_name, emergency_contact_relationship, emergency_contact_number,
                ),
            )
        else:
            self.fetch_one(
                cur,
                """
                UPDATE student_medical_profiles
                SET allergies = %s,
                    existing_medical_conditions = %s,
                    regular_medication = %s,
                    special_medical_requirements = %s,
                    disability_requirements = %s,
                    emergency_contact_name = %s,
                    emergency_contact_relationship = %s,
                    emergency_contact_number = %s
                WHERE school_id = %s AND id = %s
                RETURNING id::text;
                """,
                (
                    allergies, existing_medical_conditions, regular_medication,
                    special_medical_requirements, disability_requirements,
                    emergency_contact_name, emergency_contact_relationship, emergency_contact_number,
                    school_id, existing.id,
                ),
            )
        return self.get_by_student(cur, school_id, student_id)  # type: ignore[return-value]

    def upsert_for_admission(
        self,
        cur,
        *,
        school_id: str,
        application_id: str,
        allergies: str | None,
        existing_medical_conditions: str | None,
        regular_medication: str | None,
        special_medical_requirements: str | None,
        disability_requirements: str | None,
        emergency_contact_name: str | None,
        emergency_contact_relationship: str | None,
        emergency_contact_number: str | None,
    ) -> MedicalProfileRow:
        existing = self.get_by_admission(cur, school_id, application_id)
        if existing is None:
            self.fetch_one(
                cur,
                """
                INSERT INTO student_medical_profiles (
                    school_id, admission_application_id, allergies, existing_medical_conditions, regular_medication,
                    special_medical_requirements, disability_requirements,
                    emergency_contact_name, emergency_contact_relationship, emergency_contact_number
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id::text;
                """,
                (
                    school_id, application_id, allergies, existing_medical_conditions, regular_medication,
                    special_medical_requirements, disability_requirements,
                    emergency_contact_name, emergency_contact_relationship, emergency_contact_number,
                ),
            )
        else:
            self.fetch_one(
                cur,
                """
                UPDATE student_medical_profiles
                SET allergies = %s,
                    existing_medical_conditions = %s,
                    regular_medication = %s,
                    special_medical_requirements = %s,
                    disability_requirements = %s,
                    emergency_contact_name = %s,
                    emergency_contact_relationship = %s,
                    emergency_contact_number = %s
                WHERE school_id = %s AND id = %s
                RETURNING id::text;
                """,
                (
                    allergies, existing_medical_conditions, regular_medication,
                    special_medical_requirements, disability_requirements,
                    emergency_contact_name, emergency_contact_relationship, emergency_contact_number,
                    school_id, existing.id,
                ),
            )
        return self.get_by_admission(cur, school_id, application_id)  # type: ignore[return-value]

    def attach_admission_medical_to_student(self, cur, *, school_id: str, application_id: str, student_id: str) -> None:
        cur.execute(
            """
            UPDATE student_medical_profiles
            SET student_id = %s
            WHERE school_id = %s AND admission_application_id = %s AND student_id IS NULL;
            """,
            (student_id, school_id, application_id),
        )

    @staticmethod
    def _to_row(row: tuple) -> MedicalProfileRow:
        return MedicalProfileRow(
            id=row[0],
            school_id=row[1],
            student_id=row[2],
            admission_application_id=row[3],
            blood_group=row[4],
            allergies=row[5],
            existing_medical_conditions=row[6],
            regular_medication=row[7],
            special_medical_requirements=row[8],
            disability_requirements=row[9],
            emergency_contact_name=row[10],
            emergency_contact_relationship=row[11],
            emergency_contact_number=row[12],
            created_at=row[13],
            updated_at=row[14],
        )
