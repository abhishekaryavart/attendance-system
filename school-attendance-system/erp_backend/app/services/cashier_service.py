"""Internal-only cashier account provisioning service using centralized IDGenerator."""

from __future__ import annotations

from dataclasses import dataclass

from app.auth.password_service import PasswordService
from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.audit_repository import AuditRepository
from app.repositories.erp_user_repository import ERPUserRepository, ERPUserRow
from app.repositories.school_registry_repository import SchoolRegistryRepository
from app.services.id_generator import IDGenerator
from app.utils.exceptions import ForbiddenError, NotFoundError, ValidationError
from app.utils.validators import parse_uuid, require_non_empty_str

SYSTEM_ACTOR_UUID = "00000000-0000-0000-0000-000000000001"
VALID_CASHIER_STATUSES = frozenset({"active", "inactive", "suspended"})


@dataclass(frozen=True)
class CashierAccountSummary:
    id: str
    school_id: str
    user_code: str
    username: str
    full_name: str
    mobile: str
    email: str | None
    role: str
    status: str


class CashierService:
    """Internal service for creating school-scoped CASHIER accounts in erp_users."""

    def __init__(
        self,
        db: DatabaseManager,
        id_generator: IDGenerator,
        *,
        user_repo: ERPUserRepository | None = None,
        school_repo: SchoolRegistryRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._id_gen = id_generator
        self._user_repo = user_repo or ERPUserRepository()
        self._school_repo = school_repo or SchoolRegistryRepository()
        self._audit_repo = audit_repo or AuditRepository()

    def create_cashier(
        self,
        *,
        school_id: str,
        full_name: str,
        mobile: str,
        password: str,
        email: str | None = None,
        created_by: str | None = None,
        actor_role: str = "SYSTEM",
        request_id: str | None = None,
    ) -> CashierAccountSummary:
        norm_school_id = parse_uuid(school_id, "school_id")
        clean_name = require_non_empty_str(full_name, "full_name", max_length=100)
        clean_mobile = require_non_empty_str(mobile, "mobile", max_length=20)
        clean_email = email.strip()[:255] if email and email.strip() else None
        actor_id = parse_uuid(created_by, "created_by") if created_by else SYSTEM_ACTOR_UUID
        pw_hash = PasswordService.hash_password(password)

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    school = self._school_repo.get_by_id(cur, norm_school_id)
                    if school is None:
                        raise NotFoundError("School not found in school_registry.")
                    if school.status != "ACTIVE":
                        raise ForbiddenError("Cannot create cashier for an inactive school.")

                    generated = self._id_gen.next_id(cur, norm_school_id, "CASHIER", require_active_school=True)
                    created: ERPUserRow = self._user_repo.create_user(
                        cur,
                        school_id=norm_school_id,
                        user_code=generated.business_id,
                        username=generated.business_id,
                        full_name=clean_name,
                        mobile=clean_mobile,
                        email=clean_email,
                        password_hash=pw_hash,
                        role="CASHIER",
                        status="active",
                        created_by=actor_id,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school_id,
                        actor_user_id=actor_id,
                        actor_role=actor_role,
                        action="CASHIER_ACCOUNT_CREATED",
                        category="USER_MANAGEMENT",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="CASHIER",
                        entity_id=created.id,
                        entity_code=created.user_code,
                        details={"role": created.role},
                        request_id=request_id,
                    )
        except Exception as exc:
            if hasattr(exc, "pgcode"):
                raise sanitize_db_error(exc) from exc
            raise

        return self._to_summary(created)

    def list_cashiers(self, school_id: str) -> list[dict]:
        norm_school = parse_uuid(school_id, "school_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                rows = self._user_repo.list_by_school(cur, norm_school, role="CASHIER")
        return [self._to_public_dict(u) for u in rows]

    def get_cashier(self, *, school_id: str, cashier_id: str) -> dict:
        norm_school = parse_uuid(school_id, "school_id")
        norm_cashier = parse_uuid(cashier_id, "cashier_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                existing = self._user_repo.get_by_id_for_school(cur, norm_school, norm_cashier)
                if existing is None or existing.role != "CASHIER":
                    raise NotFoundError("Cashier account not found for this school.")
        return self._to_public_dict(existing)

    def update_cashier_profile(
        self,
        *,
        school_id: str,
        cashier_id: str,
        payload: dict,
        actor_id: str,
        actor_role: str = "TEACHER_ADMIN",
        request_id: str | None = None,
    ) -> dict:
        norm_school = parse_uuid(school_id, "school_id")
        norm_cashier = parse_uuid(cashier_id, "cashier_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        allowed_fields = frozenset({"full_name", "mobile", "email"})
        disallowed = sorted(set(payload.keys()) - allowed_fields)
        if disallowed:
            raise ValidationError(
                f"Disallowed or immutable fields in cashier profile update: {', '.join(disallowed)}."
            )
        if not payload:
            raise ValidationError("At least one permitted field (full_name, mobile, email) is required.")

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    existing = self._user_repo.get_by_id_for_school(cur, norm_school, norm_cashier)
                    if existing is None or existing.role != "CASHIER":
                        raise NotFoundError("Cashier account not found for this school.")

                    new_name = (
                        require_non_empty_str(payload["full_name"], "full_name", max_length=100)
                        if "full_name" in payload
                        else existing.full_name
                    )
                    new_mobile = (
                        require_non_empty_str(payload["mobile"], "mobile", max_length=20)
                        if "mobile" in payload
                        else existing.mobile
                    )
                    if "email" in payload:
                        raw_email = payload["email"]
                        if raw_email is None or (isinstance(raw_email, str) and not raw_email.strip()):
                            new_email = None
                        else:
                            new_email = require_non_empty_str(raw_email, "email", max_length=255)
                    else:
                        new_email = existing.email

                    updated = self._user_repo.update_profile_for_school(
                        cur,
                        school_id=norm_school,
                        user_id=norm_cashier,
                        full_name=new_name,
                        mobile=new_mobile,
                        email=new_email,
                    )
                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_role=actor_role,
                        action="CASHIER_PROFILE_UPDATED",
                        category="USER_MANAGEMENT",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="CASHIER",
                        entity_id=updated.id,
                        entity_code=updated.user_code,
                        details={"updated_fields": sorted(payload.keys())},
                        request_id=request_id,
                    )
        except Exception as exc:
            if hasattr(exc, "pgcode"):
                raise sanitize_db_error(exc) from exc
            raise
        return self._to_public_dict(updated)

    def reset_cashier_password(
        self,
        *,
        school_id: str,
        cashier_id: str,
        new_password: str,
        actor_id: str,
        actor_role: str = "TEACHER_ADMIN",
        request_id: str | None = None,
    ) -> dict:
        norm_school = parse_uuid(school_id, "school_id")
        norm_cashier = parse_uuid(cashier_id, "cashier_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        if not isinstance(new_password, str):
            raise ValidationError("Field 'new_password' must be a string.")
        pw_hash = PasswordService.hash_password(new_password)

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                existing = self._user_repo.get_by_id_for_school(cur, norm_school, norm_cashier)
                if existing is None or existing.role != "CASHIER":
                    raise NotFoundError("Cashier account not found for this school.")
                updated = self._user_repo.update_password_for_school(
                    cur,
                    school_id=norm_school,
                    user_id=norm_cashier,
                    password_hash=pw_hash,
                )
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=norm_school,
                    actor_user_id=norm_actor,
                    actor_role=actor_role,
                    action="CASHIER_PASSWORD_RESET",
                    category="SECURITY",
                    result="SUCCESS",
                    severity="WARNING",
                    entity_type="CASHIER",
                    entity_id=updated.id,
                    entity_code=updated.user_code,
                    details={"token_version": updated.token_version},
                    request_id=request_id,
                )
        return self._to_public_dict(updated)

    def update_cashier_status(
        self,
        *,
        school_id: str,
        cashier_id: str,
        status: str,
        actor_id: str,
        actor_role: str = "TEACHER_ADMIN",
        request_id: str | None = None,
    ) -> dict:
        norm_school = parse_uuid(school_id, "school_id")
        norm_cashier = parse_uuid(cashier_id, "cashier_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        clean_status = require_non_empty_str(status, "status", 20).lower()
        if clean_status not in VALID_CASHIER_STATUSES:
            raise ValidationError("Status must be one of: active, inactive, suspended.")

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                existing = self._user_repo.get_by_id_for_school(cur, norm_school, norm_cashier)
                if existing is None or existing.role != "CASHIER":
                    raise NotFoundError("Cashier account not found for this school.")
                updated = self._user_repo.update_status_for_school(
                    cur,
                    school_id=norm_school,
                    user_id=norm_cashier,
                    status=clean_status,
                )
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=norm_school,
                    actor_user_id=norm_actor,
                    actor_role=actor_role,
                    action="CASHIER_STATUS_UPDATED",
                    category="USER_MANAGEMENT",
                    result="SUCCESS",
                    severity="INFO",
                    entity_type="CASHIER",
                    entity_id=updated.id,
                    entity_code=updated.user_code,
                    details={"old_status": existing.status, "new_status": clean_status},
                    request_id=request_id,
                )
        return self._to_public_dict(updated)

    @staticmethod
    def _to_public_dict(u: ERPUserRow) -> dict:
        return {
            "id": u.id,
            "school_id": u.school_id,
            "user_code": u.user_code,
            "username": u.username,
            "full_name": u.full_name,
            "mobile": u.mobile,
            "email": u.email,
            "role": u.role,
            "status": u.status,
            "token_version": u.token_version,
            "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
        }

    @staticmethod
    def _to_summary(u: ERPUserRow) -> CashierAccountSummary:
        return CashierAccountSummary(
            id=u.id,
            school_id=u.school_id,
            user_code=u.user_code,
            username=u.username,
            full_name=u.full_name,
            mobile=u.mobile,
            email=u.email,
            role=u.role,
            status=u.status,
        )

