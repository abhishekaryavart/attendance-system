"""Flask application factory for IndicPro ERP Backend."""

from __future__ import annotations

import atexit
import weakref
from typing import Any

from flask import Flask

from app.api import register_blueprints
from app.auth.authentication_service import AuthenticationService
from app.auth.rate_limiter import BoundedAuthRateLimiter
from app.auth.token_service import ERPTokenService
from app.config import BaseConfig, load_config
from app.database.migrations import MigrationManager
from app.database.pool import DatabaseManager
from app.legacy.identity_provider import (
    LegacyAuthIntrospectionProvider,
    LegacyIdentityProvider,
    UnconfiguredLegacyIdentityProvider,
)
from app.middleware import register_error_handlers, register_request_hooks
from app.repositories.audit_repository import AuditRepository
from app.repositories.revoked_token_repository import RevokedTokenRepository
from app.services.academic_configuration_service import AcademicConfigurationService
from app.services.academic_mapping_service import AcademicMappingService
from app.services.academic_session_service import AcademicSessionService
from app.services.admission_service import AdmissionService
from app.services.billing_report_service import BillingReportService
from app.services.cashier_service import CashierService
from app.services.centralized_report_service import CentralizedReportService
from app.services.class_service import ClassService
from app.services.communication_service import CommunicationService
from app.services.concession_assignment_service import ConcessionAssignmentService
from app.services.enrollment_service import EnrollmentService
from app.services.entitlement_service import EntitlementService
from app.services.exam_service import ExamService
from app.services.fee_configuration_service import FeeConfigurationService
from app.services.file_storage_service import FileStorageService
from app.services.guardian_service import GuardianService
from app.services.id_generator import IDGenerator
from app.services.invoice_document_service import InvoiceDocumentService
from app.services.invoice_service import InvoiceService
from app.services.late_fee_service import LateFeeService
from app.services.medical_profile_service import MedicalProfileService
from app.services.mobile_device_service import MobileDeviceService
from app.services.module_control_service import ModuleControlService
from app.services.cheque_service import ChequeService
from app.services.payment_reporting_service import PaymentReportingService
from app.services.payment_reversal_service import PaymentReversalService
from app.services.payment_service import PaymentService
from app.services.receipt_service import ReceiptService
from app.services.refund_service import RefundService
from app.services.school_branding_service import SchoolBrandingService
from app.services.school_onboarding_service import SchoolOnboardingService
from app.services.school_settings_service import SchoolSettingsService
from app.services.section_service import SectionService
from app.services.student_attendance_service import StudentAttendanceService
from app.services.student_import_service import StudentImportService
from app.services.student_promotion_service import StudentPromotionService
from app.services.student_service import StudentService
from app.services.subject_service import SubjectService
from app.services.subscription_service import SubscriptionService
from app.services.super_admin_service import SuperAdminService
from app.services.teacher_assignment_service import TeacherAssignmentService
from app.services.transport_service import TransportService
from app.utils.logging import configure_logging
from app.version import APP_VERSION


def _close_db_on_exit(db_ref: weakref.ref[DatabaseManager]) -> None:
    db = db_ref()
    if db is not None:
        db.close_all()


def create_app(
    config_name: str | None = None,
    config_overrides: dict[str, Any] | None = None,
    *,
    load_dotenv_file: bool = True,
    legacy_identity_provider: LegacyIdentityProvider | None = None,
    legacy_school_fetcher=None,
) -> Flask:
    """Create and configure the IndicPro ERP Flask application.

    Database connections are created lazily on first acquisition so pre-fork
    WSGI servers (e.g. Gunicorn) never share open sockets across workers.
    Legacy synchronization DB connections are NEVER initialized at app startup.
    """
    cfg: BaseConfig = load_config(
        config_name=config_name,
        overrides=config_overrides,
        load_dotenv_file=load_dotenv_file,
    )
    configure_logging(cfg.ERP_LOG_LEVEL)

    app = Flask(__name__)
    app.config.from_mapping(
        {
            "ENV": cfg.ERP_ENV,
            "ERP_ENV": cfg.ERP_ENV,
            "ERP_HOST": cfg.ERP_HOST,
            "ERP_PORT": cfg.ERP_PORT,
            "APP_VERSION": APP_VERSION,
            "DEBUG": cfg.DEBUG,
            "TESTING": cfg.TESTING,
            "SECRET_KEY": cfg.SECRET_KEY,
            "JSON_SORT_KEYS": cfg.JSON_SORT_KEYS,
            "PROPAGATE_EXCEPTIONS": cfg.PROPAGATE_EXCEPTIONS,
            "MAX_CONTENT_LENGTH": cfg.MAX_CONTENT_LENGTH,
        }
    )

    db_manager = DatabaseManager(
        dsn=cfg.ERP_DATABASE_URL,
        minconn=cfg.ERP_DB_POOL_MIN,
        maxconn=cfg.ERP_DB_POOL_MAX,
        connect_timeout=cfg.ERP_DB_CONNECT_TIMEOUT,
    )
    id_generator = IDGenerator(db=db_manager)
    token_service = ERPTokenService(
        secret_key=cfg.ERP_JWT_SECRET_KEY,
        issuer=cfg.ERP_JWT_ISSUER,
        audience=cfg.ERP_JWT_AUDIENCE,
        algorithm=cfg.ERP_JWT_ALGORITHM,
        ttl_seconds=cfg.ERP_ACCESS_TOKEN_TTL_SECONDS,
    )

    if legacy_identity_provider is not None:
        provider = legacy_identity_provider
    elif cfg.ERP_LEGACY_AUTH_INTROSPECT_URL:
        provider = LegacyAuthIntrospectionProvider(
            introspect_url=cfg.ERP_LEGACY_AUTH_INTROSPECT_URL,
            timeout_seconds=cfg.ERP_LEGACY_AUTH_TIMEOUT_SECONDS,
        )
    else:
        provider = UnconfiguredLegacyIdentityProvider()

    auth_service = AuthenticationService(
        db=db_manager,
        token_service=token_service,
        legacy_provider=provider,
        allowed_school_codes=cfg.ERP_CONFIRMED_TEST_SCHOOL_CODES if cfg.ERP_ENV == "staging" else None,
    )
    cashier_service = CashierService(db=db_manager, id_generator=id_generator)

    app.extensions["erp_config"] = cfg
    app.extensions["db"] = db_manager
    app.extensions["migration_manager"] = MigrationManager(db=db_manager)
    app.extensions["id_generator"] = id_generator
    app.extensions["token_service"] = token_service
    app.extensions["auth_service"] = auth_service
    app.extensions["auth_rate_limiter"] = BoundedAuthRateLimiter(
        window_seconds=cfg.ERP_AUTH_RATE_LIMIT_WINDOW_SECONDS,
        ip_max_requests=cfg.ERP_AUTH_RATE_LIMIT_IP_MAX,
        account_max_requests=cfg.ERP_AUTH_RATE_LIMIT_ACCOUNT_MAX,
        max_keys=cfg.ERP_AUTH_RATE_LIMIT_MAX_KEYS,
    )
    app.extensions["cashier_service"] = cashier_service
    app.extensions["super_admin_service"] = SuperAdminService(db=db_manager)
    app.extensions["revoked_token_repo"] = RevokedTokenRepository()
    app.extensions["audit_repo"] = AuditRepository()
    app.extensions["subscription_service"] = SubscriptionService(
        db=db_manager,
        default_timezone=cfg.ERP_DEFAULT_SCHOOL_TIMEZONE,
    )
    app.extensions["module_control_service"] = ModuleControlService(db=db_manager)
    app.extensions["entitlement_service"] = EntitlementService(
        db=db_manager,
        default_timezone=cfg.ERP_DEFAULT_SCHOOL_TIMEZONE,
    )
    app.extensions["academic_session_service"] = AcademicSessionService(db=db_manager)
    app.extensions["class_service"] = ClassService(db=db_manager)
    app.extensions["section_service"] = SectionService(db=db_manager)
    app.extensions["subject_service"] = SubjectService(db=db_manager)
    app.extensions["academic_mapping_service"] = AcademicMappingService(db=db_manager)
    app.extensions["teacher_assignment_service"] = TeacherAssignmentService(db=db_manager)
    app.extensions["academic_configuration_service"] = AcademicConfigurationService(db=db_manager)
    file_storage_service = FileStorageService(
        db=db_manager,
        storage_root=cfg.ERP_STORAGE_ROOT,
        photo_max_bytes=cfg.ERP_PHOTO_MAX_BYTES,
        photo_max_width=cfg.ERP_PHOTO_MAX_WIDTH,
        photo_max_height=cfg.ERP_PHOTO_MAX_HEIGHT,
        image_max_decoded_pixels=cfg.ERP_IMAGE_MAX_DECODED_PIXELS,
        document_max_bytes=cfg.ERP_DOCUMENT_MAX_BYTES,
    )
    school_branding_service = SchoolBrandingService(db=db_manager)
    school_settings_service = SchoolSettingsService(
        db=db_manager,
        file_storage=file_storage_service,
        branding_service=school_branding_service,
        legacy_db_url=cfg.LEGACY_DB_READONLY_URL,
        legacy_school_fetcher=legacy_school_fetcher,
        allowed_school_codes=cfg.ERP_CONFIRMED_TEST_SCHOOL_CODES if cfg.ERP_ENV == "staging" else None,
    )
    school_onboarding_service = SchoolOnboardingService(
        db=db_manager,
        legacy_db_url=cfg.LEGACY_DB_READONLY_URL,
        legacy_db_minconn=cfg.LEGACY_DB_POOL_MIN,
        legacy_db_maxconn=cfg.LEGACY_DB_POOL_MAX,
        legacy_db_connect_timeout=cfg.LEGACY_DB_CONNECT_TIMEOUT,
        legacy_db_statement_timeout_ms=cfg.LEGACY_DB_STATEMENT_TIMEOUT_MS,
        confirmed_test_codes=cfg.ERP_CONFIRMED_TEST_SCHOOL_CODES,
        allowed_school_codes=cfg.ERP_CONFIRMED_TEST_SCHOOL_CODES if cfg.ERP_ENV == "staging" else None,
    )
    app.extensions["file_storage_service"] = file_storage_service
    app.extensions["school_branding_service"] = school_branding_service
    app.extensions["school_settings_service"] = school_settings_service
    app.extensions["school_onboarding_service"] = school_onboarding_service
    app.extensions["admission_service"] = AdmissionService(db=db_manager, id_generator=id_generator)
    app.extensions["student_service"] = StudentService(db=db_manager)
    app.extensions["guardian_service"] = GuardianService(db=db_manager)
    app.extensions["medical_profile_service"] = MedicalProfileService(db=db_manager)
    app.extensions["enrollment_service"] = EnrollmentService(db=db_manager)
    app.extensions["student_import_service"] = StudentImportService(
        db=db_manager,
        id_generator=id_generator,
        max_file_bytes=cfg.ERP_IMPORT_MAX_BYTES,
        max_rows=cfg.ERP_IMPORT_MAX_ROWS,
        preview_ttl_seconds=cfg.ERP_IMPORT_PREVIEW_TTL_SECONDS,
    )
    app.extensions["student_promotion_service"] = StudentPromotionService(
        db=db_manager,
        secret_key=cfg.ERP_SECRET_KEY,
        max_batch_size=cfg.ERP_PROMOTION_MAX_BATCH,
        preview_ttl_seconds=cfg.ERP_IMPORT_PREVIEW_TTL_SECONDS,
    )
    app.extensions["fee_configuration_service"] = FeeConfigurationService(db=db_manager)
    app.extensions["concession_assignment_service"] = ConcessionAssignmentService(db=db_manager)
    app.extensions["invoice_service"] = InvoiceService(
        db=db_manager,
        id_generator=id_generator,
        max_batch_size=cfg.ERP_BILLING_MAX_BATCH,
        preview_ttl_seconds=cfg.ERP_BILLING_PREVIEW_TTL_SECONDS,
        branding_service=school_branding_service,
    )
    app.extensions["late_fee_service"] = LateFeeService(
        db=db_manager,
        id_generator=id_generator,
        branding_service=school_branding_service,
    )
    app.extensions["invoice_document_service"] = InvoiceDocumentService(
        db=db_manager,
        branding_service=school_branding_service,
    )
    app.extensions["billing_report_service"] = BillingReportService(db=db_manager)
    app.extensions["payment_service"] = PaymentService(
        db=db_manager,
        id_generator=id_generator,
        branding_service=school_branding_service,
        preview_ttl_seconds=cfg.ERP_PAYMENT_PREVIEW_TTL_SECONDS,
        max_allocations=cfg.ERP_PAYMENT_MAX_ALLOCATIONS,
    )
    app.extensions["receipt_service"] = ReceiptService(
        db=db_manager,
        file_storage=file_storage_service,
    )
    app.extensions["refund_service"] = RefundService(
        db=db_manager,
        id_generator=id_generator,
    )
    app.extensions["payment_reversal_service"] = PaymentReversalService(
        db=db_manager,
    )
    app.extensions["cheque_service"] = ChequeService(
        db=db_manager,
        id_generator=id_generator,
        branding_service=school_branding_service,
    )
    app.extensions["payment_reporting_service"] = PaymentReportingService(
        db=db_manager,
        id_generator=id_generator,
        default_timezone=cfg.ERP_DEFAULT_SCHOOL_TIMEZONE,
    )
    app.extensions["exam_service"] = ExamService(
        db=db_manager,
        id_generator=id_generator,
        branding_service=school_branding_service,
        entitlement_service=app.extensions["entitlement_service"],
    )
    app.extensions["transport_service"] = TransportService(
        db=db_manager,
        id_generator=id_generator,
    )
    app.extensions["student_attendance_service"] = StudentAttendanceService(
        db=db_manager,
    )
    app.extensions["mobile_device_service"] = MobileDeviceService(
        db=db_manager,
    )
    app.extensions["communication_service"] = CommunicationService(
        db=db_manager,
    )
    app.extensions["centralized_report_service"] = CentralizedReportService(
        db=db_manager,
        entitlement_service=app.extensions["entitlement_service"],
        billing_report_service=app.extensions["billing_report_service"],
        payment_reporting_service=app.extensions["payment_reporting_service"],
        receipt_service=app.extensions["receipt_service"],
        student_attendance_service=app.extensions["student_attendance_service"],
    )

    register_request_hooks(app)
    register_error_handlers(app)
    register_blueprints(app)

    atexit.register(_close_db_on_exit, weakref.ref(db_manager))
    atexit.register(lambda svc_ref=weakref.ref(school_onboarding_service): svc_ref() and svc_ref().close())
    return app
