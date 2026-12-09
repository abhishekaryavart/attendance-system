"""Read-only legacy integration layer."""

from app.legacy.connection import LegacyDatabaseManager
from app.legacy.identity_provider import (
    LegacyAuthIntrospectionProvider,
    LegacyIdentityProvider,
    UnconfiguredLegacyIdentityProvider,
    VerifiedLegacyIdentity,
)
from app.legacy.school_repository import LegacySchoolRecord, LegacySchoolRepository
from app.legacy.staff_repository import LegacyStaffRecord, LegacyStaffRepository

__all__ = [
    "LegacyAuthIntrospectionProvider",
    "LegacyDatabaseManager",
    "LegacyIdentityProvider",
    "LegacySchoolRecord",
    "LegacySchoolRepository",
    "LegacyStaffRecord",
    "LegacyStaffRepository",
    "UnconfiguredLegacyIdentityProvider",
    "VerifiedLegacyIdentity",
]

