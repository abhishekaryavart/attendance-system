"""Repository for independent platform_super_admins table (no school_id)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class SuperAdminRow:
    id: str
    username: str
    display_name: str
    email: str | None
    password_hash: str
    role: str
    status: str
    token_version: int
    last_login_at: datetime | None
    password_changed_at: datetime | None


class SuperAdminRepository(BaseRepository):
    """Data access for erp_db.platform_super_admins."""

    @staticmethod
    def normalize_username(username: str) -> str:
        return (username or "").strip().lower()

    def get_by_username(self, cur, username: str) -> SuperAdminRow | None:
        norm = self.normalize_username(username)
        row = self.fetch_one(
            cur,
            """
            SELECT id::text, username, display_name, email, password_hash, role, status,
                   token_version, last_login_at, password_changed_at
            FROM platform_super_admins
            WHERE username = %s;
            """,
            (norm,),
        )
        return self._to_row(row) if row else None

    def get_by_id(self, cur, admin_id: str) -> SuperAdminRow | None:
        row = self.fetch_one(
            cur,
            """
            SELECT id::text, username, display_name, email, password_hash, role, status,
                   token_version, last_login_at, password_changed_at
            FROM platform_super_admins
            WHERE id = %s;
            """,
            (admin_id,),
        )
        return self._to_row(row) if row else None

    def list_admins(self, cur) -> list[SuperAdminRow]:
        rows = self.fetch_all(
            cur,
            """
            SELECT id::text, username, display_name, email, password_hash, role, status,
                   token_version, last_login_at, password_changed_at
            FROM platform_super_admins
            ORDER BY username ASC;
            """,
        )
        return [self._to_row(r) for r in rows]

    def count_active(self, cur, *, exclude_admin_id: str | None = None) -> int:
        if exclude_admin_id:
            row = self.fetch_one(
                cur,
                "SELECT COUNT(*) FROM platform_super_admins WHERE status = 'active' AND id <> %s;",
                (exclude_admin_id,),
            )
        else:
            row = self.fetch_one(cur, "SELECT COUNT(*) FROM platform_super_admins WHERE status = 'active';")
        return int(row[0]) if row else 0

    def create_admin(
        self,
        cur,
        *,
        username: str,
        display_name: str,
        password_hash: str,
        email: str | None = None,
        status: str = "active",
        created_by: str | None = None,
    ) -> SuperAdminRow:
        norm_username = self.normalize_username(username)
        norm_email = email.strip().lower()[:255] if email and email.strip() else None
        row = self.fetch_one(
            cur,
            """
            INSERT INTO platform_super_admins (
                username, display_name, email, password_hash, role, status, token_version, created_by
            ) VALUES (%s, %s, %s, %s, 'SUPER_ADMIN', %s, 1, %s)
            RETURNING id::text, username, display_name, email, password_hash, role, status,
                      token_version, last_login_at, password_changed_at;
            """,
            (norm_username, display_name, norm_email, password_hash, status, created_by),
        )
        return self._to_row(row)

    def update_last_login(self, cur, admin_id: str) -> None:
        cur.execute(
            "UPDATE platform_super_admins SET last_login_at = CURRENT_TIMESTAMP WHERE id = %s;",
            (admin_id,),
        )

    def update_status(self, cur, *, admin_id: str, status: str) -> SuperAdminRow | None:
        row = self.fetch_one(
            cur,
            """
            UPDATE platform_super_admins
            SET status = %s,
                token_version = token_version + 1
            WHERE id = %s
            RETURNING id::text, username, display_name, email, password_hash, role, status,
                      token_version, last_login_at, password_changed_at;
            """,
            (status, admin_id),
        )
        return self._to_row(row) if row else None

    def update_password(self, cur, *, admin_id: str, password_hash: str) -> SuperAdminRow | None:
        row = self.fetch_one(
            cur,
            """
            UPDATE platform_super_admins
            SET password_hash = %s,
                token_version = token_version + 1,
                password_changed_at = CURRENT_TIMESTAMP
            WHERE id = %s
            RETURNING id::text, username, display_name, email, password_hash, role, status,
                      token_version, last_login_at, password_changed_at;
            """,
            (password_hash, admin_id),
        )
        return self._to_row(row) if row else None

    def increment_token_version(self, cur, admin_id: str) -> SuperAdminRow | None:
        row = self.fetch_one(
            cur,
            """
            UPDATE platform_super_admins
            SET token_version = token_version + 1
            WHERE id = %s
            RETURNING id::text, username, display_name, email, password_hash, role, status,
                      token_version, last_login_at, password_changed_at;
            """,
            (admin_id,),
        )
        return self._to_row(row) if row else None

    @staticmethod
    def _to_row(row: tuple) -> SuperAdminRow:
        return SuperAdminRow(
            id=row[0],
            username=row[1],
            display_name=row[2],
            email=row[3],
            password_hash=row[4],
            role=row[5],
            status=row[6],
            token_version=int(row[7]),
            last_login_at=row[8],
            password_changed_at=row[9],
        )

