"""Repository for student_import_batches and student_import_rows (Step 7E)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class ImportBatchRow:
    id: str
    school_id: str
    source_file_id: str | None
    filename: str
    total_rows: int
    success_rows: int
    failed_rows: int
    status: str
    error_summary: list[dict[str, Any]]
    uploaded_by: str
    completed_at: datetime | None
    preview_hash: str | None
    preview_expires_at: datetime | None
    idempotency_key: str | None
    created_at: datetime | None
    updated_at: datetime | None


@dataclass(frozen=True)
class ImportItemRow:
    id: str
    school_id: str
    batch_id: str
    row_number: int
    raw_payload: dict[str, Any]
    status: str
    created_student_id: str | None
    error_message: str | None


class StudentImportRepository(BaseRepository):
    """Tenant-scoped SQL access for erp_db.student_import_batches & student_import_rows."""

    _BATCH_SELECT = """
        SELECT id::text, school_id::text, source_file_id::text, filename,
               total_rows, success_rows, failed_rows, status, error_summary,
               uploaded_by::text, completed_at, preview_hash, preview_expires_at,
               idempotency_key, created_at, updated_at
        FROM student_import_batches
    """

    def create_batch(
        self,
        cur,
        *,
        school_id: str,
        filename: str,
        total_rows: int,
        failed_rows: int,
        error_summary: list[dict[str, Any]],
        uploaded_by: str,
        preview_hash: str,
        preview_expires_at: datetime,
    ) -> ImportBatchRow:
        row = self.fetch_one(
            cur,
            """
            INSERT INTO student_import_batches (
                school_id, filename, total_rows, success_rows, failed_rows,
                status, error_summary, uploaded_by, preview_hash, preview_expires_at
            ) VALUES (%s, %s, %s, 0, %s, 'PENDING', %s::jsonb, %s, %s, %s)
            RETURNING id::text;
            """,
            (
                school_id,
                filename,
                total_rows,
                failed_rows,
                json.dumps(error_summary),
                uploaded_by,
                preview_hash,
                preview_expires_at,
            ),
        )
        return self.get_batch(cur, school_id, row[0])

    def insert_rows_bulk(
        self,
        cur,
        *,
        school_id: str,
        batch_id: str,
        rows: list[tuple[int, dict[str, Any], str, str | None]],
    ) -> None:
        if not rows:
            return
        chunk_size = 50
        for start in range(0, len(rows), chunk_size):
            chunk = rows[start : start + chunk_size]
            placeholders = ", ".join(["(%s, %s, %s, %s::jsonb, %s, %s)"] * len(chunk))
            params: list[Any] = []
            for row_number, payload, status, err in chunk:
                params.extend((school_id, batch_id, row_number, json.dumps(payload), status, err))
            cur.execute(
                f"""
                INSERT INTO student_import_rows (
                    school_id, batch_id, row_number, raw_payload, status, error_message
                ) VALUES {placeholders};
                """,
                tuple(params),
            )

    def get_batch(self, cur, school_id: str, batch_id: str, *, for_update: bool = False) -> ImportBatchRow | None:
        if for_update:
            self.fetch_one(
                cur,
                "SELECT id::text FROM student_import_batches WHERE school_id = %s AND id = %s FOR UPDATE;",
                (school_id, batch_id),
            )
        row = self.fetch_one(
            cur,
            f"{self._BATCH_SELECT} WHERE school_id = %s AND id = %s;",
            (school_id, batch_id),
        )
        return self._to_batch(row) if row else None

    def get_batch_by_idempotency_key(self, cur, school_id: str, key: str) -> ImportBatchRow | None:
        row = self.fetch_one(
            cur,
            f"{self._BATCH_SELECT} WHERE school_id = %s AND idempotency_key = %s;",
            (school_id, key),
        )
        return self._to_batch(row) if row else None

    def list_batches(self, cur, school_id: str, *, limit: int = 50, offset: int = 0) -> list[ImportBatchRow]:
        rows = self.fetch_all(
            cur,
            f"{self._BATCH_SELECT} WHERE school_id = %s ORDER BY created_at DESC LIMIT %s OFFSET %s;",
            (school_id, limit, offset),
        )
        return [self._to_batch(r) for r in rows]

    def list_batch_rows(self, cur, school_id: str, batch_id: str) -> list[ImportItemRow]:
        rows = self.fetch_all(
            cur,
            """
            SELECT id::text, school_id::text, batch_id::text, row_number,
                   raw_payload, status, created_student_id::text, error_message
            FROM student_import_rows
            WHERE school_id = %s AND batch_id = %s
            ORDER BY row_number ASC;
            """,
            (school_id, batch_id),
        )
        return [
            ImportItemRow(
                id=r[0],
                school_id=r[1],
                batch_id=r[2],
                row_number=int(r[3]),
                raw_payload=r[4] or {},
                status=r[5],
                created_student_id=r[6],
                error_message=r[7],
            )
            for r in rows
        ]

    def mark_row_result(
        self,
        cur,
        *,
        school_id: str,
        row_id: str,
        status: str,
        created_student_id: str | None = None,
        error_message: str | None = None,
    ) -> None:
        cur.execute(
            """
            UPDATE student_import_rows
            SET status = %s,
                created_student_id = %s,
                error_message = %s
            WHERE school_id = %s AND id = %s;
            """,
            (status, created_student_id, error_message, school_id, row_id),
        )

    def complete_batch(
        self,
        cur,
        *,
        school_id: str,
        batch_id: str,
        success_rows: int,
        failed_rows: int,
        status: str,
        error_summary: list[dict[str, Any]],
        idempotency_key: str | None,
    ) -> ImportBatchRow | None:
        cur.execute(
            """
            UPDATE student_import_batches
            SET success_rows = %s,
                failed_rows = %s,
                status = %s,
                error_summary = %s::jsonb,
                idempotency_key = COALESCE(idempotency_key, %s),
                completed_at = CURRENT_TIMESTAMP
            WHERE school_id = %s AND id = %s;
            """,
            (success_rows, failed_rows, status, json.dumps(error_summary), idempotency_key, school_id, batch_id),
        )
        return self.get_batch(cur, school_id, batch_id)

    @staticmethod
    def _to_batch(row: tuple) -> ImportBatchRow:
        return ImportBatchRow(
            id=row[0],
            school_id=row[1],
            source_file_id=row[2],
            filename=row[3],
            total_rows=int(row[4]),
            success_rows=int(row[5]),
            failed_rows=int(row[6]),
            status=row[7],
            error_summary=list(row[8] or []),
            uploaded_by=row[9],
            completed_at=row[10],
            preview_hash=row[11],
            preview_expires_at=row[12],
            idempotency_key=row[13],
            created_at=row[14],
            updated_at=row[15],
        )
