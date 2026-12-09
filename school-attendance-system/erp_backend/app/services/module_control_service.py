"""Super Admin module and feature configuration service."""

from __future__ import annotations

from typing import Any

from app.database.pool import DatabaseManager
from app.repositories.audit_repository import AuditRepository
from app.repositories.module_control_repository import ModuleControlRepository
from app.repositories.school_registry_repository import SchoolRegistryRepository
from app.utils.exceptions import NotFoundError, ValidationError
from app.utils.validators import parse_uuid, require_non_empty_str


class ModuleControlService:
    """Manages catalog inspection and per-school module/feature toggles."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        mc_repo: ModuleControlRepository | None = None,
        school_repo: SchoolRegistryRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._mc_repo = mc_repo or ModuleControlRepository()
        self._school_repo = school_repo or SchoolRegistryRepository()
        self._audit_repo = audit_repo or AuditRepository()

    def get_catalog(self, *, include_deprecated: bool = False) -> dict[str, Any]:
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                modules = self._mc_repo.list_modules(cur, include_inactive=include_deprecated)
                features = self._mc_repo.list_features(cur, include_inactive=include_deprecated)
        return {
            "modules": [
                {
                    "module_key": m.module_key,
                    "name": m.name,
                    "description": m.description,
                    "is_core": m.is_core,
                    "default_enabled": m.default_enabled,
                    "sort_order": m.sort_order,
                    "is_active": m.is_active,
                    "subscription_scope": m.subscription_scope,
                }
                for m in modules
            ],
            "features": [
                {
                    "feature_key": f.feature_key,
                    "module_key": f.module_key,
                    "name": f.name,
                    "description": f.description,
                    "default_enabled": f.default_enabled,
                    "is_active": f.is_active,
                }
                for f in features
            ],
        }

    def list_school_modules(self, school_id: str) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                if self._school_repo.get_by_id(cur, norm_school) is None:
                    raise NotFoundError("School not found in school_registry.")
                catalog = self._mc_repo.list_modules(cur, include_inactive=False)
                overrides = self._mc_repo.list_school_modules(cur, norm_school)

        items: list[dict[str, Any]] = []
        for mod in catalog:
            ov = overrides.get(mod.module_key)
            configured = ov.is_enabled if ov is not None else mod.default_enabled
            items.append(
                {
                    "module_key": mod.module_key,
                    "name": mod.name,
                    "subscription_scope": mod.subscription_scope,
                    "is_core": mod.is_core,
                    "default_enabled": mod.default_enabled,
                    "has_school_override": ov is not None,
                    "is_enabled": configured,
                }
            )
        return items

    def set_school_module(
        self,
        *,
        school_id: str,
        module_key: str,
        is_enabled: bool,
        actor_id: str,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        clean_key = require_non_empty_str(module_key, "module_key", 40).upper()
        if not isinstance(is_enabled, bool):
            raise ValidationError("Field 'is_enabled' must be a boolean.")

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                school = self._school_repo.get_by_id(cur, norm_school)
                if school is None:
                    raise NotFoundError("School not found in school_registry.")

                mod = self._mc_repo.get_module_by_key(cur, clean_key)
                if mod is None:
                    raise NotFoundError(f"Module '{clean_key}' does not exist.")
                if not mod.is_active:
                    raise ValidationError(
                        f"Module '{clean_key}' is deprecated/inactive and cannot be toggled directly."
                    )

                # Policy: is_core does NOT block Super Admin from disabling/enabling for a school.
                self._mc_repo.upsert_school_module(
                    cur,
                    school_id=norm_school,
                    module_id=mod.id,
                    is_enabled=is_enabled,
                    updated_by=norm_actor,
                )
                self._audit_repo.insert_platform_audit(
                    cur,
                    actor_user_id=norm_actor,
                    actor_role="SUPER_ADMIN",
                    action="SCHOOL_MODULE_UPDATED",
                    category="MODULE_CONTROL",
                    result="SUCCESS",
                    severity="INFO",
                    target_type="MODULE",
                    target_id=mod.id,
                    target_code=mod.module_key,
                    details={
                        "school_id": norm_school,
                        "school_code": school.school_code,
                        "is_enabled": is_enabled,
                        "subscription_scope": mod.subscription_scope,
                    },
                    ip_address=ip_address,
                    request_id=request_id,
                )

        return {
            "school_id": norm_school,
            "module_key": mod.module_key,
            "subscription_scope": mod.subscription_scope,
            "is_enabled": is_enabled,
        }

    def set_school_feature(
        self,
        *,
        school_id: str,
        feature_key: str,
        is_enabled: bool,
        config: dict[str, Any] | None = None,
        actor_id: str,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        clean_key = require_non_empty_str(feature_key, "feature_key", 60).upper()
        if not isinstance(is_enabled, bool):
            raise ValidationError("Field 'is_enabled' must be a boolean.")
        if config is not None and not isinstance(config, dict):
            raise ValidationError("Field 'config' must be a JSON object.")

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                school = self._school_repo.get_by_id(cur, norm_school)
                if school is None:
                    raise NotFoundError("School not found in school_registry.")

                feat = self._mc_repo.get_feature_by_key(cur, clean_key)
                if feat is None:
                    raise NotFoundError(f"Feature '{clean_key}' does not exist.")
                if not feat.is_active:
                    raise ValidationError(f"Feature '{clean_key}' is inactive.")

                self._mc_repo.upsert_school_feature(
                    cur,
                    school_id=norm_school,
                    module_id=feat.module_id,
                    feature_id=feat.id,
                    feature_key=feat.feature_key,
                    is_enabled=is_enabled,
                    config=config,
                    updated_by=norm_actor,
                )
                self._audit_repo.insert_platform_audit(
                    cur,
                    actor_user_id=norm_actor,
                    actor_role="SUPER_ADMIN",
                    action="SCHOOL_FEATURE_UPDATED",
                    category="FEATURE_CONTROL",
                    result="SUCCESS",
                    severity="INFO",
                    target_type="FEATURE",
                    target_id=feat.id,
                    target_code=feat.feature_key,
                    details={
                        "school_id": norm_school,
                        "school_code": school.school_code,
                        "module_key": feat.module_key,
                        "is_enabled": is_enabled,
                    },
                    ip_address=ip_address,
                    request_id=request_id,
                )

        return {
            "school_id": norm_school,
            "feature_key": feat.feature_key,
            "module_key": feat.module_key,
            "is_enabled": is_enabled,
            "config": config if config is not None else {},
        }

