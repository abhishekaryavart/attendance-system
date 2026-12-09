"""Read-only teacher eligibility lookup over synchronized staff_registry + staff_profiles."""

from __future__ import annotations

from dataclasses import dataclass

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class EligibleStaffCandidate:
    id: str
    school_id: str
    staff_code: str
    full_name: str
    role: str
    status: str
    employee_type: str | None
    profile_active: bool | None


class TeacherAssignmentRepository(BaseRepository):
    """School-scoped lookup of synchronized staff eligibility for academic assignments."""

    def get_staff_candidate(self, cur, school_id: str, teacher_id: str) -> EligibleStaffCandidate | None:
        row = self.fetch_one(
            cur,
            """
            SELECT sr.id::text, sr.school_id::text, sr.staff_code, sr.full_name,
                   sr.role, sr.status, sp.employee_type, sp.is_active
            FROM staff_registry sr
            LEFT JOIN staff_profiles sp
              ON sp.school_id = sr.school_id AND sp.staff_id = sr.id
            WHERE sr.school_id = %s AND sr.id = %s;
            """,
            (school_id, teacher_id),
        )
        if not row:
            return None
        return EligibleStaffCandidate(
            id=row[0],
            school_id=row[1],
            staff_code=row[2],
            full_name=row[3],
            role=row[4],
            status=row[5],
            employee_type=row[6],
            profile_active=row[7],
        )

