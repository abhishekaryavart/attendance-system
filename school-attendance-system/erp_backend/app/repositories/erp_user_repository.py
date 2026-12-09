"""Repository for ERP-native erp_users (cashiers and ERP staff)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class ERPUserRow:
    id: str
    school_id: str
    user_code: str
    username: str
    full_name: str
    mobile: str
    email: str | None
    password_hash: str
    role: str
    status: str
    token_version: int
    last_login_at: datetime | None


class ERPUserRepository(BaseRepository):
    """Data access for erp_db.erp_users."""

    def get_by_username(self, cur, username: str) -> ERPUserRow | None:
        row = self.fetch_one(
            cur,
            """
            SELECT id::text, school_id::text, user_code, username, full_name,
                   mobile, email, password_hash, role, status, token_version, last_login_at
            FROM erp_users
            WHERE username = %s;
            """,
            (username,),
        )
        return self._to_row(row) if row else None

    def get_by_id(self, cur, user_id: str) -> ERPUserRow | None:
        row = self.fetch_one(
            cur,
            """
            SELECT id::text, school_id::text, user_code, username, full_name,
                   mobile, email, password_hash, role, status, token_version, last_login_at
            FROM erp_users
            WHERE id = %s;
            """,
            (user_id,),
        )
        return self._to_row(row) if row else None

    def get_by_id_for_school(self, cur, school_id: str, user_id: str) -> ERPUserRow | None:
        row = self.fetch_one(
            cur,
            """
            SELECT id::text, school_id::text, user_code, username, full_name,
                   mobile, email, password_hash, role, status, token_version, last_login_at
            FROM erp_users
            WHERE school_id = %s AND id = %s;
            """,
            (school_id, user_id),
        )
        return self._to_row(row) if row else None

    def list_by_school(self, cur, school_id: str, *, role: str | None = None) -> list[ERPUserRow]:
        if role:
            rows = self.fetch_all(
                cur,
                """
                SELECT id::text, school_id::text, user_code, username, full_name,
                       mobile, email, password_hash, role, status, token_version, last_login_at
                FROM erp_users
                WHERE school_id = %s AND role = %s
                ORDER BY user_code ASC;
                """,
                (school_id, role),
            )
        else:
            rows = self.fetch_all(
                cur,
                """
                SELECT id::text, school_id::text, user_code, username, full_name,
                       mobile, email, password_hash, role, status, token_version, last_login_at
                FROM erp_users
                WHERE school_id = %s
                ORDER BY user_code ASC;
                """,
                (school_id,),
            )
        return [self._to_row(r) for r in rows]

    def update_status_for_school(self, cur, *, school_id: str, user_id: str, status: str) -> ERPUserRow | None:
        row = self.fetch_one(
            cur,
            """
            UPDATE erp_users
            SET status = %s,
                token_version = token_version + 1
            WHERE school_id = %s AND id = %s
            RETURNING id::text, school_id::text, user_code, username, full_name,
                      mobile, email, password_hash, role, status, token_version, last_login_at;
            """,
            (status, school_id, user_id),
        )
        return self._to_row(row) if row else None

    def update_profile_for_school(
        self,
        cur,
        *,
        school_id: str,
        user_id: str,
        full_name: str,
        mobile: str,
        email: str | None,
    ) -> ERPUserRow | None:
        row = self.fetch_one(
            cur,
            """
            UPDATE erp_users
            SET full_name = %s,
                mobile = %s,
                email = %s
            WHERE school_id = %s AND id = %s
            RETURNING id::text, school_id::text, user_code, username, full_name,
                      mobile, email, password_hash, role, status, token_version, last_login_at;
            """,
            (full_name, mobile, email, school_id, user_id),
        )
        return self._to_row(row) if row else None

    def update_password_for_school(self, cur, *, school_id: str, user_id: str, password_hash: str) -> ERPUserRow | None:
        row = self.fetch_one(
            cur,
            """
            UPDATE erp_users
            SET password_hash = %s,
                token_version = token_version + 1,
                password_changed_at = CURRENT_TIMESTAMP
            WHERE school_id = %s AND id = %s
            RETURNING id::text, school_id::text, user_code, username, full_name,
                      mobile, email, password_hash, role, status, token_version, last_login_at;
            """,
            (password_hash, school_id, user_id),
        )
        return self._to_row(row) if row else None

    def increment_token_version_for_school(self, cur, *, school_id: str, user_id: str) -> ERPUserRow | None:
        row = self.fetch_one(
            cur,
            """
            UPDATE erp_users
            SET token_version = token_version + 1
            WHERE school_id = %s AND id = %s
            RETURNING id::text, school_id::text, user_code, username, full_name,
                      mobile, email, password_hash, role, status, token_version, last_login_at;
            """,
            (school_id, user_id),
        )
        return self._to_row(row) if row else None

    def create_user(
        self,
        cur,
        *,
        school_id: str,
        user_code: str,
        username: str,
        full_name: str,
        mobile: str,
        email: str | None,
        password_hash: str,
        role: str = "CASHIER",
        status: str = "active",
        created_by: str | None = None,
    ) -> ERPUserRow:
        row = self.fetch_one(
            cur,
            """
            INSERT INTO erp_users (
                school_id, user_code, username, full_name, mobile, email,
                password_hash, role, status, token_version, created_by
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 1, %s)
            RETURNING id::text, school_id::text, user_code, username, full_name,
                      mobile, email, password_hash, role, status, token_version, last_login_at;
            """,
            (
                school_id,
                user_code,
                username,
                full_name,
                mobile,
                email,
                password_hash,
                role,
                status,
                created_by,
            ),
        )
        return self._to_row(row)

    def update_last_login(self, cur, user_id: str) -> None:
        cur.execute(
            """
            UPDATE erp_users
            SET last_login_at = CURRENT_TIMESTAMP
            WHERE id = %s;
            """,
            (user_id,),
        )

    @staticmethod
    def _to_row(row: tuple) -> ERPUserRow:
        return ERPUserRow(
            id=row[0],
            school_id=row[1],
            user_code=row[2],
            username=row[3],
            full_name=row[4],
            mobile=row[5],
            email=row[6],
            password_hash=row[7],
            role=row[8],
            status=row[9],
            token_version=int(row[10]),
            last_login_at=row[11],
        )

