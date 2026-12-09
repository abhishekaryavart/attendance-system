"""Repository for individual ERP JWT revocation records (erp_revoked_tokens)."""

from __future__ import annotations

from datetime import datetime

from app.repositories.base import BaseRepository


class RevokedTokenRepository(BaseRepository):
    """Stores and checks revoked JWT jti identifiers until token expiration + leeway."""

    def revoke_token(
        self,
        cur,
        *,
        jti: str,
        subject_id: str,
        identity_type: str,
        expires_at: datetime,
        revoked_by: str,
        reason: str = "LOGOUT",
    ) -> bool:
        row = self.fetch_one(
            cur,
            """
            INSERT INTO erp_revoked_tokens (
                jti, subject_id, identity_type, expires_at, revoked_by, reason
            ) VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (jti) DO NOTHING
            RETURNING id::text;
            """,
            (jti, subject_id, identity_type, expires_at, revoked_by, reason[:64]),
        )
        return row is not None

    def is_revoked(self, cur, jti: str) -> bool:
        row = self.fetch_one(
            cur,
            "SELECT EXISTS (SELECT 1 FROM erp_revoked_tokens WHERE jti = %s);",
            (jti,),
        )
        return bool(row and row[0])

    def purge_expired(self, cur, *, batch_limit: int = 1000, clock_tolerance_seconds: int = 60) -> int:
        safe_limit = max(1, min(int(batch_limit), 10000))
        safe_tolerance = max(0, int(clock_tolerance_seconds))
        cur.execute(
            """
            WITH expired AS (
                SELECT id
                FROM erp_revoked_tokens
                WHERE expires_at < (CURRENT_TIMESTAMP - (%s * INTERVAL '1 second'))
                ORDER BY expires_at ASC
                LIMIT %s
            )
            DELETE FROM erp_revoked_tokens t
            USING expired e
            WHERE t.id = e.id;
            """,
            (safe_tolerance, safe_limit),
        )
        return int(cur.rowcount or 0)

    def count_all(self, cur) -> int:
        row = self.fetch_one(cur, "SELECT COUNT(*) FROM erp_revoked_tokens;")
        return int(row[0]) if row else 0

