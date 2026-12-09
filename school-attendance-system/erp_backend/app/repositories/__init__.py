"""Database repositories package."""

from app.repositories.academic_mapping_repository import AcademicMappingRepository, ClassSubjectRow
from app.repositories.academic_session_repository import AcademicSessionRepository, AcademicSessionRow
from app.repositories.admission_repository import AdmissionRepository, AdmissionRow
from app.repositories.audit_repository import AuditRepository
from app.repositories.base import BaseRepository
from app.repositories.fee_config_repository import (
    BillingPeriodRepository,
    BillingPeriodRow,
    BillingPolicyRepository,
    BillingPolicyRow,
    FeeHeadRepository,
    FeeHeadRow,
    FeeStructureLineRow,
    FeeStructureRepository,
    FeeStructureSetRow,
)
from app.repositories.invoice_repository import (
    FeeInvoiceItemRow,
    FeeInvoiceRow,
    InvoiceGenerationBatchRow,
    InvoiceRepository,
    LateFeeApplicationRow,
    LateFeeRepository,
    LateFeeRuleRow,
)
from app.repositories.student_fee_repository import (
    ConcessionRepository,
    ConcessionRow,
    StudentFeeAssignmentRepository,
    StudentFeeAssignmentRow,
)
from app.repositories.class_repository import ClassRepository, ClassRow
from app.repositories.class_teacher_assignment_repository import (
    ClassTeacherAssignmentRepository,
    ClassTeacherAssignmentRow,
    UnreconciledLegacySectionRow,
)
from app.repositories.enrollment_repository import EnrollmentRepository, EnrollmentRow
from app.repositories.erp_user_repository import ERPUserRepository, ERPUserRow
from app.repositories.file_repository import FileRepository, FileRow
from app.repositories.guardian_repository import GuardianRepository, GuardianRow, StudentGuardianLinkRow
from app.repositories.id_counter_repository import IDCounterRepository
from app.repositories.module_control_repository import (
    FeatureRow,
    ModuleControlRepository,
    ModuleRow,
    SchoolFeatureRow,
    SchoolModuleRow,
)
from app.repositories.revoked_token_repository import RevokedTokenRepository
from app.repositories.school_branding_repository import SchoolBrandingRepository, SchoolBrandingRow
from app.repositories.school_registry_repository import ERPSchoolRow, SchoolRegistryRepository
from app.repositories.section_repository import SectionRepository, SectionRow
from app.repositories.staff_registry_repository import ERPStaffRow, StaffRegistryRepository
from app.repositories.student_import_repository import ImportBatchRow, ImportItemRow, StudentImportRepository
from app.repositories.student_medical_repository import MedicalProfileRow, StudentMedicalRepository
from app.repositories.student_repository import StudentRepository, StudentRow
from app.repositories.subject_repository import SubjectRepository, SubjectRow
from app.repositories.subscription_repository import SubscriptionRepository, SubscriptionRow
from app.repositories.super_admin_repository import SuperAdminRepository, SuperAdminRow
from app.repositories.teacher_assignment_repository import EligibleStaffCandidate, TeacherAssignmentRepository

__all__ = [
    "AcademicMappingRepository",
    "AcademicSessionRepository",
    "AcademicSessionRow",
    "AdmissionRepository",
    "AdmissionRow",
    "AuditRepository",
    "BaseRepository",
    "BillingPeriodRepository",
    "BillingPeriodRow",
    "BillingPolicyRepository",
    "BillingPolicyRow",
    "ClassRepository",
    "ClassRow",
    "ClassSubjectRow",
    "ClassTeacherAssignmentRepository",
    "ClassTeacherAssignmentRow",
    "ConcessionRepository",
    "ConcessionRow",
    "EnrollmentRepository",
    "EnrollmentRow",
    "ERPSchoolRow",
    "ERPStaffRow",
    "ERPUserRepository",
    "ERPUserRow",
    "EligibleStaffCandidate",
    "FeatureRow",
    "FeeHeadRepository",
    "FeeHeadRow",
    "FeeInvoiceItemRow",
    "FeeInvoiceRow",
    "FeeStructureLineRow",
    "FeeStructureRepository",
    "FeeStructureSetRow",
    "FileRepository",
    "FileRow",
    "GuardianRepository",
    "GuardianRow",
    "IDCounterRepository",
    "ImportBatchRow",
    "ImportItemRow",
    "InvoiceGenerationBatchRow",
    "InvoiceRepository",
    "LateFeeApplicationRow",
    "LateFeeRepository",
    "LateFeeRuleRow",
    "MedicalProfileRow",
    "ModuleControlRepository",
    "ModuleRow",
    "RevokedTokenRepository",
    "SchoolBrandingRepository",
    "SchoolBrandingRow",
    "SchoolFeatureRow",
    "SchoolModuleRow",
    "SchoolRegistryRepository",
    "SectionRepository",
    "SectionRow",
    "StaffRegistryRepository",
    "StudentFeeAssignmentRepository",
    "StudentFeeAssignmentRow",
    "StudentGuardianLinkRow",
    "StudentImportRepository",
    "StudentMedicalRepository",
    "StudentRepository",
    "StudentRow",
    "SubjectRepository",
    "SubjectRow",
    "SubscriptionRepository",
    "SubscriptionRow",
    "SuperAdminRepository",
    "SuperAdminRow",
    "TeacherAssignmentRepository",
    "UnreconciledLegacySectionRow",
]
