"""Repository for school-scoped file metadata registry (erp_db.files)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class FileRow:
    id: str
    school_id: str
    owner_entity_type: str
    owner_entity_id: str
    owner_entity_code: str | None
    category: str
    original_filename: str
    storage_provider: str
    storage_key: str
    mime_type: str
    file_size_bytes: int
    checksum_sha256: str | None
    visibility: str
    uploaded_by: str
    uploaded_by_role: str | None
    image_width: int | None
    image_height: int | None
    is_deleted: bool
    deleted_at: datetime | None
    deleted_by: str | None
    created_at: datetime | None
    updated_at: datetime | None


class FileRepository(BaseRepository):
    """Tenant-scoped SQL access for erp_db.files."""

    _SELECT = """
        SELECT id::text, school_id::text, owner_entity_type, owner_entity_id::text,
               owner_entity_code, category, original_filename, storage_provider,
               storage_key, mime_type, file_size_bytes, checksum_sha256, visibility,
               uploaded_by::text, uploaded_by_role, image_width, image_height,
               is_deleted, deleted_at, deleted_by::text, created_at, updated_at
        FROM files
    """

    def create(
        self,
        cur,
        *,
        file_id: str,
        school_id: str,
        owner_entity_type: str,
        owner_entity_id: str,
        owner_entity_code: str | None,
        category: str,
        original_filename: str,
        storage_provider: str,
        storage_key: str,
        mime_type: str,
        file_size_bytes: int,
        checksum_sha256: str,
        visibility: str,
        uploaded_by: str,
        uploaded_by_role: str | None,
        image_width: int | None = None,
        image_height: int | None = None,
    ) -> FileRow:
        row = self.fetch_one(
            cur,
            f"""
            INSERT INTO files (
                id, school_id, owner_entity_type, owner_entity_id, owner_entity_code,
                category, original_filename, storage_provider, storage_key, mime_type,
                file_size_bytes, checksum_sha256, visibility, uploaded_by, uploaded_by_role,
                image_width, image_height
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id::text, school_id::text, owner_entity_type, owner_entity_id::text,
                      owner_entity_code, category, original_filename, storage_provider,
                      storage_key, mime_type, file_size_bytes, checksum_sha256, visibility,
                      uploaded_by::text, uploaded_by_role, image_width, image_height,
                      is_deleted, deleted_at, deleted_by::text, created_at, updated_at;
            """,
            (
                file_id,
                school_id,
                owner_entity_type,
                owner_entity_id,
                owner_entity_code,
                category,
                original_filename,
                storage_provider,
                storage_key,
                mime_type,
                file_size_bytes,
                checksum_sha256,
                visibility,
                uploaded_by,
                uploaded_by_role,
                image_width,
                image_height,
            ),
        )
        return self._to_row(row)

    def get_by_id(self, cur, school_id: str, file_id: str, *, include_deleted: bool = False) -> FileRow | None:
        del_clause = "" if include_deleted else " AND is_deleted = FALSE"
        row = self.fetch_one(
            cur,
            f"{self._SELECT} WHERE school_id = %s AND id = %s{del_clause};",
            (school_id, file_id),
        )
        return self._to_row(row) if row else None

    def list_by_owner(
        self,
        cur,
        *,
        school_id: str,
        owner_entity_type: str,
        owner_entity_id: str,
        category: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[FileRow]:
        clauses = [
            "school_id = %s",
            "owner_entity_type = %s",
            "owner_entity_id = %s",
            "is_deleted = FALSE",
        ]
        params: list[object] = [school_id, owner_entity_type, owner_entity_id]
        if category is not None:
            clauses.append("category = %s")
            params.append(category)
        params.extend([limit, offset])
        rows = self.fetch_all(
            cur,
            f"""
            {self._SELECT}
            WHERE {' AND '.join(clauses)}
            ORDER BY created_at DESC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [self._to_row(r) for r in rows]

    def list_active_photos_for_admissions(
        self, cur, *, school_id: str, admission_ids: list[str]
    ) -> dict[str, str]:
        """Batch-fetch latest active PHOTO file ID for a list of admission application IDs."""
        if not admission_ids:
            return {}
        rows = self.fetch_all(
            cur,
            """
            SELECT DISTINCT ON (owner_entity_id) owner_entity_id::text, id::text
            FROM files
            WHERE school_id = %s
              AND owner_entity_type = 'ADMISSION'
              AND owner_entity_id = ANY(%s::uuid[])
              AND category = 'PHOTO'
              AND is_deleted = FALSE
            ORDER BY owner_entity_id, created_at DESC;
            """,
            (school_id, admission_ids),
        )
        return {r[0]: r[1] for r in rows}

    def list_student_and_admission_files(
        self,
        cur,
        *,
        school_id: str,
        student_id: str,
        admission_application_id: str | None = None,
        category: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[FileRow]:
        """List non-deleted files attached directly to a student plus preserved origin admission documents."""
        if admission_application_id:
            owner_clause = (
                "((owner_entity_type = 'STUDENT' AND owner_entity_id = %s) "
                "OR (owner_entity_type = 'ADMISSION' AND owner_entity_id = %s))"
            )
            params: list[object] = [school_id, student_id, admission_application_id]
        else:
            owner_clause = "(owner_entity_type = 'STUDENT' AND owner_entity_id = %s)"
            params = [school_id, student_id]

        clauses = ["school_id = %s", owner_clause, "is_deleted = FALSE"]
        if category is not None:
            clauses.append("category = %s")
            params.append(category)
        params.extend([limit, offset])
        rows = self.fetch_all(
            cur,
            f"""
            {self._SELECT}
            WHERE {' AND '.join(clauses)}
            ORDER BY created_at DESC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [self._to_row(r) for r in rows]

    def soft_delete(self, cur, *, school_id: str, file_id: str, deleted_by: str) -> FileRow | None:
        row = self.fetch_one(
            cur,
            f"""
            UPDATE files
            SET is_deleted = TRUE,
                deleted_at = CURRENT_TIMESTAMP,
                deleted_by = %s
            WHERE school_id = %s AND id = %s AND is_deleted = FALSE
            RETURNING id::text, school_id::text, owner_entity_type, owner_entity_id::text,
                      owner_entity_code, category, original_filename, storage_provider,
                      storage_key, mime_type, file_size_bytes, checksum_sha256, visibility,
                      uploaded_by::text, uploaded_by_role, image_width, image_height,
                      is_deleted, deleted_at, deleted_by::text, created_at, updated_at;
            """,
            (deleted_by, school_id, file_id),
        )
        return self._to_row(row) if row else None

    @staticmethod
    def _to_row(row: tuple) -> FileRow:
        return FileRow(
            id=row[0],
            school_id=row[1],
            owner_entity_type=row[2],
            owner_entity_id=row[3],
            owner_entity_code=row[4],
            category=row[5],
            original_filename=row[6],
            storage_provider=row[7],
            storage_key=row[8],
            mime_type=row[9],
            file_size_bytes=int(row[10]),
            checksum_sha256=row[11],
            visibility=row[12],
            uploaded_by=row[13],
            uploaded_by_role=row[14],
            image_width=int(row[15]) if row[15] is not None else None,
            image_height=int(row[16]) if row[16] is not None else None,
            is_deleted=bool(row[17]),
            deleted_at=row[18],
            deleted_by=row[19],
            created_at=row[20],
            updated_at=row[21],
        )
