"""Repository for erp_audit_logs and platform_audit_logs."""

from __future__ import annotations

import json
from typing import Any

from app.repositories.base import BaseRepository


class AuditRepository(BaseRepository):
    """Inserts immutable audit entries into school-scoped and platform-level audit logs."""

    def insert_erp_audit(
        self,
        cur,
        *,
        school_id: str,
        actor_user_id: str,
        actor_role: str,
        action: str,
        category: str = "AUTHENTICATION",
        result: str = "SUCCESS",
        severity: str = "INFO",
        actor_user_code: str | None = None,
        entity_type: str | None = None,
        entity_id: str | None = None,
        entity_code: str | None = None,
        details: dict[str, Any] | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> None:
        cur.execute(
            """
            INSERT INTO erp_audit_logs (
                school_id, actor_user_id, actor_user_code, actor_role,
                action, category, result, severity,
                entity_type, entity_id, entity_code, details, ip_address, request_id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s);
            """,
            (
                school_id,
                actor_user_id,
                actor_user_code,
                actor_role,
                action,
                category,
                result,
                severity,
                entity_type,
                entity_id,
                entity_code,
                json.dumps(details or {}),
                ip_address,
                request_id[:40] if request_id else None,
            ),
        )

    def list_erp_audit_logs(self, cur, *, school_id: str, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        rows = self.fetch_all(
            cur,
            """
            SELECT id::text, school_id::text, actor_user_id::text, actor_user_code, actor_role,
                   action, category, result, severity, entity_type, entity_id::text,
                   entity_code, details, ip_address, request_id, created_at
            FROM erp_audit_logs
            WHERE school_id = %s
            ORDER BY created_at DESC
            LIMIT %s OFFSET %s;
            """,
            (school_id, limit, offset),
        )
        return [
            {
                "id": r[0],
                "school_id": r[1],
                "actor_user_id": r[2],
                "actor_user_code": r[3],
                "actor_role": r[4],
                "action": r[5],
                "category": r[6],
                "result": r[7],
                "severity": r[8],
                "entity_type": r[9],
                "entity_id": r[10],
                "entity_code": r[11],
                "details": r[12] or {},
                "ip_address": r[13],
                "request_id": r[14],
                "created_at": r[15].isoformat() if r[15] else None,
            }
            for r in rows
        ]

    def list_platform_audit_logs(
        self,
        cur,
        *,
        limit: int = 50,
        offset: int = 0,
        school_id: str | None = None,
        category: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if school_id:
            clauses.append("(details->>'school_id' = %s OR target_id::text = %s)")
            params.extend([school_id, school_id])
        if category:
            clauses.append("category = %s")
            params.append(category)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.fetch_all(
            cur,
            f"""
            SELECT id::text, actor_user_id::text, actor_user_code, actor_role,
                   action, category, result, severity, target_type, target_id::text,
                   target_code, details, ip_address, request_id, created_at
            FROM platform_audit_logs
            {where_sql}
            ORDER BY created_at DESC
            LIMIT %s OFFSET %s;
            """,
            (*params, limit, offset),
        )
        return [
            {
                "id": r[0],
                "actor_user_id": r[1],
                "actor_user_code": r[2],
                "actor_role": r[3],
                "action": r[4],
                "category": r[5],
                "result": r[6],
                "severity": r[7],
                "target_type": r[8],
                "target_id": r[9],
                "target_code": r[10],
                "details": r[11] or {},
                "ip_address": r[12],
                "request_id": r[13],
                "created_at": r[14].isoformat() if r[14] else None,
            }
            for r in rows
        ]

    def insert_platform_audit(
        self,
        cur,
        *,
        actor_user_id: str,
        actor_role: str,
        action: str,
        category: str = "REGISTRY_SYNC",
        result: str = "SUCCESS",
        severity: str = "INFO",
        actor_user_code: str | None = None,
        target_type: str | None = None,
        target_id: str | None = None,
        target_code: str | None = None,
        details: dict[str, Any] | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> None:
        cur.execute(
            """
            INSERT INTO platform_audit_logs (
                actor_user_id, actor_user_code, actor_role,
                action, category, result, severity,
                target_type, target_id, target_code, details, ip_address, request_id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s);
            """,
            (
                actor_user_id,
                actor_user_code,
                actor_role,
                action,
                category,
                result,
                severity,
                target_type,
                target_id,
                target_code,
                json.dumps(details or {}),
                ip_address,
                request_id[:40] if request_id else None,
            ),
        )

    def list_erp_audit_logs(self, cur, *, school_id: str, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        rows = self.fetch_all(
            cur,
            """
            SELECT id::text, school_id::text, actor_user_id::text, actor_user_code, actor_role,
                   action, category, result, severity, entity_type, entity_id::text,
                   entity_code, details, ip_address, request_id, created_at
            FROM erp_audit_logs
            WHERE school_id = %s
            ORDER BY created_at DESC
            LIMIT %s OFFSET %s;
            """,
            (school_id, limit, offset),
        )
        return [
            {
                "id": r[0],
                "school_id": r[1],
                "actor_user_id": r[2],
                "actor_user_code": r[3],
                "actor_role": r[4],
                "action": r[5],
                "category": r[6],
                "result": r[7],
                "severity": r[8],
                "entity_type": r[9],
                "entity_id": r[10],
                "entity_code": r[11],
                "details": r[12] or {},
                "ip_address": r[13],
                "request_id": r[14],
                "created_at": r[15].isoformat() if r[15] else None,
            }
            for r in rows
        ]

    def list_platform_audit_logs(
        self,
        cur,
        *,
        limit: int = 50,
        offset: int = 0,
        school_id: str | None = None,
        category: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if school_id:
            clauses.append("(details->>'school_id' = %s OR target_id::text = %s)")
            params.extend([school_id, school_id])
        if category:
            clauses.append("category = %s")
            params.append(category)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.fetch_all(
            cur,
            f"""
            SELECT id::text, actor_user_id::text, actor_user_code, actor_role,
                   action, category, result, severity, target_type, target_id::text,
                   target_code, details, ip_address, request_id, created_at
            FROM platform_audit_logs
            {where_sql}
            ORDER BY created_at DESC
            LIMIT %s OFFSET %s;
            """,
            (*params, limit, offset),
        )
        return [
            {
                "id": r[0],
                "actor_user_id": r[1],
                "actor_user_code": r[2],
                "actor_role": r[3],
                "action": r[4],
                "category": r[5],
                "result": r[6],
                "severity": r[7],
                "target_type": r[8],
                "target_id": r[9],
                "target_code": r[10],
                "details": r[11] or {},
                "ip_address": r[12],
                "request_id": r[13],
                "created_at": r[14].isoformat() if r[14] else None,
            }
            for r in rows
        ]

