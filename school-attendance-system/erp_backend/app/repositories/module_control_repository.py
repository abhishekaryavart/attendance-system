"""Repositories for modules, features, school_modules, and school_features."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class ModuleRow:
    id: str
    module_key: str
    name: str
    description: str | None
    is_core: bool
    default_enabled: bool
    sort_order: int
    is_active: bool
    subscription_scope: str


@dataclass(frozen=True)
class FeatureRow:
    id: str
    module_id: str | None
    module_key: str | None
    feature_key: str
    name: str
    description: str | None
    default_enabled: bool
    is_active: bool


@dataclass(frozen=True)
class SchoolModuleRow:
    id: str
    school_id: str
    module_id: str
    module_key: str
    is_enabled: bool


@dataclass(frozen=True)
class SchoolFeatureRow:
    id: str
    school_id: str
    module_id: str | None
    feature_id: str | None
    feature_key: str
    is_enabled: bool
    config: dict[str, Any]


class ModuleControlRepository(BaseRepository):
    """Data access for global module/feature catalogs and per-school overrides."""

    def list_modules(self, cur, *, include_inactive: bool = False) -> list[ModuleRow]:
        where = "" if include_inactive else "WHERE is_active = TRUE"
        rows = self.fetch_all(
            cur,
            f"""
            SELECT id::text, module_key, name, description, is_core,
                   default_enabled, sort_order, is_active, subscription_scope
            FROM modules
            {where}
            ORDER BY sort_order ASC, module_key ASC;
            """,
        )
        return [self._to_module(r) for r in rows]

    def get_module_by_key(self, cur, module_key: str) -> ModuleRow | None:
        row = self.fetch_one(
            cur,
            """
            SELECT id::text, module_key, name, description, is_core,
                   default_enabled, sort_order, is_active, subscription_scope
            FROM modules
            WHERE module_key = %s;
            """,
            (module_key,),
        )
        return self._to_module(row) if row else None

    def list_features(self, cur, *, include_inactive: bool = False) -> list[FeatureRow]:
        where = "" if include_inactive else "WHERE f.is_active = TRUE"
        rows = self.fetch_all(
            cur,
            f"""
            SELECT f.id::text, f.module_id::text, m.module_key, f.feature_key,
                   f.name, f.description, f.default_enabled, f.is_active
            FROM features f
            LEFT JOIN modules m ON m.id = f.module_id
            {where}
            ORDER BY m.sort_order ASC NULLS LAST, f.feature_key ASC;
            """,
        )
        return [self._to_feature(r) for r in rows]

    def get_feature_by_key(self, cur, feature_key: str) -> FeatureRow | None:
        row = self.fetch_one(
            cur,
            """
            SELECT f.id::text, f.module_id::text, m.module_key, f.feature_key,
                   f.name, f.description, f.default_enabled, f.is_active
            FROM features f
            LEFT JOIN modules m ON m.id = f.module_id
            WHERE f.feature_key = %s;
            """,
            (feature_key,),
        )
        return self._to_feature(row) if row else None

    def list_school_modules(self, cur, school_id: str) -> dict[str, SchoolModuleRow]:
        rows = self.fetch_all(
            cur,
            """
            SELECT sm.id::text, sm.school_id::text, sm.module_id::text, m.module_key, sm.is_enabled
            FROM school_modules sm
            JOIN modules m ON m.id = sm.module_id
            WHERE sm.school_id = %s;
            """,
            (school_id,),
        )
        return {
            r[3]: SchoolModuleRow(id=r[0], school_id=r[1], module_id=r[2], module_key=r[3], is_enabled=bool(r[4]))
            for r in rows
        }

    def upsert_school_module(
        self,
        cur,
        *,
        school_id: str,
        module_id: str,
        is_enabled: bool,
        updated_by: str,
    ) -> None:
        cur.execute(
            """
            INSERT INTO school_modules (
                school_id, module_id, is_enabled, enabled_at, disabled_at, updated_by
            ) VALUES (
                %s, %s, %s,
                CASE WHEN %s THEN CURRENT_TIMESTAMP ELSE NULL END,
                CASE WHEN NOT %s THEN CURRENT_TIMESTAMP ELSE NULL END,
                %s
            )
            ON CONFLICT (school_id, module_id)
            DO UPDATE SET
                is_enabled = EXCLUDED.is_enabled,
                enabled_at = CASE WHEN EXCLUDED.is_enabled THEN CURRENT_TIMESTAMP ELSE school_modules.enabled_at END,
                disabled_at = CASE WHEN NOT EXCLUDED.is_enabled THEN CURRENT_TIMESTAMP ELSE NULL END,
                updated_by = EXCLUDED.updated_by;
            """,
            (school_id, module_id, is_enabled, is_enabled, is_enabled, updated_by),
        )

    def list_school_features(self, cur, school_id: str) -> dict[str, SchoolFeatureRow]:
        rows = self.fetch_all(
            cur,
            """
            SELECT id::text, school_id::text, module_id::text, feature_id::text,
                   feature_key, is_enabled, config
            FROM school_features
            WHERE school_id = %s;
            """,
            (school_id,),
        )
        return {
            r[4]: SchoolFeatureRow(
                id=r[0],
                school_id=r[1],
                module_id=r[2],
                feature_id=r[3],
                feature_key=r[4],
                is_enabled=bool(r[5]),
                config=dict(r[6] or {}),
            )
            for r in rows
        }

    def upsert_school_feature(
        self,
        cur,
        *,
        school_id: str,
        module_id: str | None,
        feature_id: str | None,
        feature_key: str,
        is_enabled: bool,
        config: dict[str, Any] | None,
        updated_by: str,
    ) -> None:
        cur.execute(
            """
            INSERT INTO school_features (
                school_id, module_id, feature_id, feature_key, is_enabled, config, updated_by
            ) VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s)
            ON CONFLICT (school_id, feature_key)
            DO UPDATE SET
                module_id = EXCLUDED.module_id,
                feature_id = EXCLUDED.feature_id,
                is_enabled = EXCLUDED.is_enabled,
                config = CASE WHEN %s THEN EXCLUDED.config ELSE school_features.config END,
                updated_by = EXCLUDED.updated_by;
            """,
            (
                school_id,
                module_id,
                feature_id,
                feature_key,
                is_enabled,
                json.dumps(config or {}),
                updated_by,
                config is not None,
            ),
        )

    @staticmethod
    def _to_module(row: tuple) -> ModuleRow:
        return ModuleRow(
            id=row[0],
            module_key=row[1],
            name=row[2],
            description=row[3],
            is_core=bool(row[4]),
            default_enabled=bool(row[5]),
            sort_order=int(row[6]),
            is_active=bool(row[7]),
            subscription_scope=row[8],
        )

    @staticmethod
    def _to_feature(row: tuple) -> FeatureRow:
        return FeatureRow(
            id=row[0],
            module_id=row[1],
            module_key=row[2],
            feature_key=row[3],
            name=row[4],
            description=row[5],
            default_enabled=bool(row[6]),
            is_active=bool(row[7]),
        )

