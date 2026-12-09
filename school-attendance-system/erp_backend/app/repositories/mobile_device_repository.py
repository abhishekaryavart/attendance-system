"""Repository for Step 11H Mobile Attendance Device Registration & Replay Nonces (Migration 021)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class MobileDeviceRow:
    id: str
    school_id: str
    staff_id: str
    staff_code: str | None
    staff_name: str | None
    staff_role: str | None
    staff_status: str | None
    device_label: str | None
    status: str
    claim_token_sha256: str | None
    claim_expires_at: datetime | None
    claim_token_used_at: datetime | None
    credential_sha256: str | None
    credential_issued_at: datetime | None
    approved_by: str | None
    approved_at: datetime | None
    revoked_by: str | None
    revoked_at: datetime | None
    revoke_reason: str | None
    last_used_at: datetime | None
    created_at: datetime | None
    updated_at: datetime | None

    def to_public_dict(self) -> dict[str, Any]:
        """Return safe device representation with ZERO credential/token hashes."""
        return {
            "id": self.id,
            "school_id": self.school_id,
            "staff_id": self.staff_id,
            "staff_code": self.staff_code,
            "staff_name": self.staff_name,
            "staff_role": self.staff_role,
            "device_label": self.device_label,
            "status": self.status,
            "credential_claimed": self.credential_sha256 is not None,
            "claim_expires_at": self.claim_expires_at.isoformat() if self.claim_expires_at else None,
            "credential_issued_at": self.credential_issued_at.isoformat() if self.credential_issued_at else None,
            "approved_by": self.approved_by,
            "approved_at": self.approved_at.isoformat() if self.approved_at else None,
            "revoked_by": self.revoked_by,
            "revoked_at": self.revoked_at.isoformat() if self.revoked_at else None,
            "revoke_reason": self.revoke_reason,
            "last_used_at": self.last_used_at.isoformat() if self.last_used_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class MobileDeviceRepository(BaseRepository):
    """Tenant-scoped SQL access for `mobile_attendance_devices` and `mobile_auth_nonces`."""

    _SELECT = """
        SELECT d.id::text, d.school_id::text, d.staff_id::text,
               sf.staff_code, sf.full_name, sf.role, sf.status,
               d.device_label, d.status,
               d.claim_token_sha256, d.claim_expires_at, d.claim_token_used_at,
               d.credential_sha256, d.credential_issued_at,
               d.approved_by::text, d.approved_at,
               d.revoked_by::text, d.revoked_at, d.revoke_reason,
               d.last_used_at, d.created_at, d.updated_at
        FROM mobile_attendance_devices d
        JOIN staff_registry sf
          ON sf.school_id = d.school_id AND sf.id = d.staff_id
    """

    @staticmethod
    def _to_row(r: tuple[Any, ...]) -> MobileDeviceRow:
        return MobileDeviceRow(
            id=r[0],
            school_id=r[1],
            staff_id=r[2],
            staff_code=r[3],
            staff_name=r[4],
            staff_role=r[5],
            staff_status=r[6],
            device_label=r[7],
            status=r[8],
            claim_token_sha256=r[9].strip() if isinstance(r[9], str) else r[9],
            claim_expires_at=r[10],
            claim_token_used_at=r[11],
            credential_sha256=r[12].strip() if isinstance(r[12], str) else r[12],
            credential_issued_at=r[13],
            approved_by=r[14],
            approved_at=r[15],
            revoked_by=r[16],
            revoked_at=r[17],
            revoke_reason=r[18],
            last_used_at=r[19],
            created_at=r[20],
            updated_at=r[21],
        )

    def lock_staff_devices(self, cur, school_id: str, staff_id: str) -> None:
        cur.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s));",
            (f"erp_mob_dev:{school_id}:{staff_id}",),
        )

    def consume_nonce(
        self,
        cur,
        *,
        school_id: str,
        purpose: str,
        nonce_sha256: str,
        staff_id: str,
        ttl_seconds: int = 900,
        cleanup_batch_limit: int = 200,
    ) -> bool:
        """Bounded cleanup of expired nonces followed by atomic single-use insertion."""
        safe_ttl = max(60, min(int(ttl_seconds), 86400))
        safe_limit = max(1, min(int(cleanup_batch_limit), 1000))
        cur.execute(
            """
            DELETE FROM mobile_auth_nonces
            WHERE ctid IN (
                SELECT ctid
                FROM mobile_auth_nonces
                WHERE expires_at <= CURRENT_TIMESTAMP
                LIMIT %s
            );
            """,
            (safe_limit,),
        )
        row = self.fetch_one(
            cur,
            """
            INSERT INTO mobile_auth_nonces (
                school_id, purpose, nonce_sha256, staff_id, expires_at
            )
            VALUES (%s, %s, %s, %s, CURRENT_TIMESTAMP + (%s * INTERVAL '1 second'))
            ON CONFLICT (school_id, purpose, nonce_sha256) DO NOTHING
            RETURNING nonce_sha256;
            """,
            (school_id, purpose, nonce_sha256, staff_id, safe_ttl),
        )
        return row is not None

    def get_by_id(self, cur, school_id: str, device_id: str, *, for_update: bool = False) -> MobileDeviceRow | None:
        lock_sql = " FOR UPDATE OF d" if for_update else ""
        row = self.fetch_one(
            cur,
            f"{self._SELECT} WHERE d.school_id = %s AND d.id = %s{lock_sql};",
            (school_id, device_id),
        )
        return self._to_row(row) if row else None

    def get_staff_device_by_status(
        self,
        cur,
        *,
        school_id: str,
        staff_id: str,
        status: str,
        for_update: bool = False,
    ) -> MobileDeviceRow | None:
        lock_sql = " FOR UPDATE OF d" if for_update else ""
        row = self.fetch_one(
            cur,
            f"{self._SELECT} WHERE d.school_id = %s AND d.staff_id = %s AND d.status = %s{lock_sql} LIMIT 1;",
            (school_id, staff_id, status),
        )
        return self._to_row(row) if row else None

    def is_claim_expired(self, cur, school_id: str, device_id: str) -> bool:
        row = self.fetch_one(
            cur,
            """
            SELECT (claim_expires_at IS NOT NULL AND claim_expires_at < CURRENT_TIMESTAMP)
            FROM mobile_attendance_devices
            WHERE school_id = %s AND id = %s;
            """,
            (school_id, device_id),
        )
        return bool(row and row[0])

    def supersede_expired_pending(
        self,
        cur,
        *,
        school_id: str,
        device_id: str,
        actor_id: str,
    ) -> bool:
        row = self.fetch_one(
            cur,
            """
            UPDATE mobile_attendance_devices
            SET status = 'REVOKED',
                claim_token_sha256 = NULL,
                credential_sha256 = NULL,
                revoked_by = %s,
                revoked_at = CURRENT_TIMESTAMP,
                revoke_reason = 'EXPIRED_PENDING_SUPERSEDED'
            WHERE school_id = %s
              AND id = %s
              AND status = 'PENDING'
              AND claim_expires_at < CURRENT_TIMESTAMP
            RETURNING id::text;
            """,
            (actor_id, school_id, device_id),
        )
        return row is not None

    def create_pending(
        self,
        cur,
        *,
        school_id: str,
        staff_id: str,
        device_label: str | None,
        claim_token_sha256: str,
        claim_ttl_seconds: int,
    ) -> MobileDeviceRow:
        row = self.fetch_one(
            cur,
            """
            INSERT INTO mobile_attendance_devices (
                school_id, staff_id, device_label, status,
                claim_token_sha256, claim_expires_at
            )
            VALUES (%s, %s, %s, 'PENDING', %s, CURRENT_TIMESTAMP + (%s * INTERVAL '1 second'))
            RETURNING id::text;
            """,
            (school_id, staff_id, device_label, claim_token_sha256, int(claim_ttl_seconds)),
        )
        assert row is not None
        loaded = self.get_by_id(cur, school_id, row[0])
        assert loaded is not None
        return loaded

    def list_devices(
        self,
        cur,
        *,
        school_id: str,
        status: str | None = None,
        staff_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[MobileDeviceRow]:
        clauses = ["d.school_id = %s"]
        params: list[Any] = [school_id]
        if status:
            clauses.append("d.status = %s")
            params.append(status)
        if staff_id:
            clauses.append("d.staff_id = %s")
            params.append(staff_id)
        params.extend([limit, offset])
        rows = self.fetch_all(
            cur,
            f"""
            {self._SELECT}
            WHERE {' AND '.join(clauses)}
            ORDER BY d.created_at DESC
            LIMIT %s OFFSET %s;
            """,
            tuple(params),
        )
        return [self._to_row(r) for r in rows]

    def approve(
        self,
        cur,
        *,
        school_id: str,
        device_id: str,
        approved_by: str,
    ) -> MobileDeviceRow | None:
        row = self.fetch_one(
            cur,
            """
            UPDATE mobile_attendance_devices
            SET status = 'APPROVED',
                approved_by = %s,
                approved_at = CURRENT_TIMESTAMP
            WHERE school_id = %s
              AND id = %s
              AND status = 'PENDING'
              AND claim_expires_at >= CURRENT_TIMESTAMP
            RETURNING id::text;
            """,
            (approved_by, school_id, device_id),
        )
        if row is None:
            return None
        return self.get_by_id(cur, school_id, row[0])

    def claim_credential(
        self,
        cur,
        *,
        school_id: str,
        staff_id: str,
        device_id: str,
        credential_sha256: str,
    ) -> MobileDeviceRow | None:
        row = self.fetch_one(
            cur,
            """
            UPDATE mobile_attendance_devices
            SET credential_sha256 = %s,
                credential_issued_at = CURRENT_TIMESTAMP,
                claim_token_used_at = CURRENT_TIMESTAMP,
                claim_token_sha256 = NULL
            WHERE school_id = %s
              AND id = %s
              AND staff_id = %s
              AND status = 'APPROVED'
              AND credential_sha256 IS NULL
              AND claim_token_used_at IS NULL
              AND claim_token_sha256 IS NOT NULL
              AND claim_expires_at >= CURRENT_TIMESTAMP
            RETURNING id::text;
            """,
            (credential_sha256, school_id, device_id, staff_id),
        )
        if row is None:
            return None
        return self.get_by_id(cur, school_id, row[0])

    def revoke(
        self,
        cur,
        *,
        school_id: str,
        device_id: str,
        revoked_by: str,
        revoke_reason: str,
    ) -> MobileDeviceRow | None:
        row = self.fetch_one(
            cur,
            """
            UPDATE mobile_attendance_devices
            SET status = 'REVOKED',
                claim_token_sha256 = NULL,
                credential_sha256 = NULL,
                revoked_by = %s,
                revoked_at = CURRENT_TIMESTAMP,
                revoke_reason = %s
            WHERE school_id = %s
              AND id = %s
              AND status IN ('PENDING', 'APPROVED')
            RETURNING id::text;
            """,
            (revoked_by, revoke_reason, school_id, device_id),
        )
        if row is None:
            return None
        return self.get_by_id(cur, school_id, row[0])

    def touch_last_used(self, cur, *, school_id: str, device_id: str) -> None:
        cur.execute(
            """
            UPDATE mobile_attendance_devices
            SET last_used_at = CURRENT_TIMESTAMP
            WHERE school_id = %s AND id = %s AND status = 'APPROVED';
            """,
            (school_id, device_id),
        )

    def is_active_claimed_approved_device(
        self,
        cur,
        *,
        school_id: str,
        staff_id: str,
        device_id: str,
    ) -> bool:
        row = self.fetch_one(
            cur,
            """
            SELECT 1
            FROM mobile_attendance_devices
            WHERE school_id = %s
              AND id = %s
              AND staff_id = %s
              AND status = 'APPROVED'
              AND credential_sha256 IS NOT NULL
            LIMIT 1;
            """,
            (school_id, device_id, staff_id),
        )
        return row is not None
