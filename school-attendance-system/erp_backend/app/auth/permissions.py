"""Centralized RBAC role-permission matrix, future namespaces, and fail-closed authorization checks."""

from __future__ import annotations

from typing import Iterable

from app.utils.exceptions import ForbiddenError

# ---------------------------------------------------------------------------
# Active Step 5 Platform Permissions (SUPER_ADMIN only; school_id MUST be None)
# ---------------------------------------------------------------------------
PLATFORM_PERMISSIONS: frozenset[str] = frozenset(
    {
        "platform:schools:read",
        "platform:schools:write",
        "platform:subscriptions:read",
        "platform:subscriptions:write",
        "platform:modules:read",
        "platform:modules:write",
        "platform:features:read",
        "platform:features:write",
        "platform:access:read",
        "platform:audit:read",
    }
)

# ---------------------------------------------------------------------------
# Active Step 5 School Permissions (School-scoped identities only)
# ---------------------------------------------------------------------------
SCHOOL_ACTIVE_PERMISSIONS: frozenset[str] = frozenset(
    {
        "school:access:read",
        "school:cashiers:read",
        "school:cashiers:create",
        "school:cashiers:update",
        "school:cashiers:status",
        "school:cashiers:password_reset",
        "school:audit:read",
        # Step 6 — Academic Management permissions
        "academics:sessions:read",
        "academics:sessions:create",
        "academics:sessions:update",
        "academics:sessions:activate",
        "academics:sessions:close",
        "academics:classes:read",
        "academics:classes:manage",
        "academics:sections:read",
        "academics:sections:manage",
        "academics:subjects:read",
        "academics:subjects:manage",
        "academics:assignments:read",
        "academics:assignments:manage",
        "academics:assignments:read_own",
        "academics:configuration:read",
        # Step 7 — Admissions, Students, Guardians, Enrollments, Import, Promotion, Lifecycle & Files
        "admissions:read",
        "admissions:create",
        "admissions:review",
        "admissions:approve",
        "admissions:reject",
        "students:read",
        "students:update",
        "students:documents:manage",
        "students:guardians:read",
        "students:guardians:manage",
        "students:enrollments:read",
        "students:enrollments:manage",
        "students:import:preview",
        "students:import:execute",
        "students:promotion:preview",
        "students:promotion:execute",
        "students:lifecycle:manage",
        "students:medical:read",
        "students:medical:manage",
        "students:identifiers:read",
        "students:identifiers:manage",
        "files:read",
        "files:upload",
        "files:delete",
        # Step 8 — Fee Configuration, Assignments, Concessions, Billing, Invoices, Late Fees & Reports
        "fees:heads:read",
        "fees:heads:write",
        "fees:structures:read",
        "fees:structures:write",
        "fees:assignments:read",
        "fees:assignments:write",
        "fees:concessions:read",
        "fees:concessions:write",
        "fees:concessions:approve",
        "fees:policies:read",
        "fees:policies:write",
        "billing:periods:read",
        "billing:periods:write",
        "billing:late_fees:read",
        "billing:late_fees:write",
        "billing:late_fees:apply",
        "billing:invoices:read",
        "billing:invoices:preview",
        "billing:invoices:generate",
        "billing:invoices:bulk_generate",
        "billing:invoices:pdf",
        "billing:invoices:void",
        "billing:supplementary_charges:preview",
        "billing:supplementary_charges:create",
        "reports:finance:read",
        # Step 8I — School Settings, Centralized Branding & Private Signatories
        "school:settings:read",
        "school:settings:write",
        "school:branding:read",
        "school:branding:write",
        "school:signatories:manage",
        # Step 9C.2–9C.4 — Payments (outstanding lookup + preview + atomic collection)
        "payments:read",
        "payments:preview",
        "payments:collect",
        # Step 9D.6 — Advance utilization & carry-forward
        "payments:advance:utilize",
        # Step 9E.2 — Receipt lookup, search and history
        "payments:receipts:read",
        # Step 9F.2–9F.3 — Refund request, approval & manual completion
        "payments:refunds:read",
        "payments:refunds:request",
        "payments:refunds:approve",
        "payments:refunds:complete",
        # Step 9F.4 — Payment reversal management (TEACHER_ADMIN only)
        "payments:reversals:manage",
        # Step 9F.5 — Basic cheque intake, history, clearance & bounce
        "payments:cheques:read",
        "payments:cheques:collect",
        "payments:cheques:manage",
        # Step 9G — Collection reports & cashier daily closing
        "payments:reports:read",
        "payments:closings:read",
        "payments:closings:submit",
        "payments:closings:approve",
        # Step 10 — Examination & Admit Card Management
        "exams:read",
        "exams:manage",
        "exams:schedules:read",
        "exams:schedules:write",
        "exams:marks:read",
        "exams:marks:write",
        "exams:results:read",
        "exams:results:publish",
        "exams:grading:manage",
        "admit_cards:read",
        "admit_cards:issue",
        "admit_cards:override_fee_gate",
        # Step 11 — Transport Management & Mobile-First Student Attendance
        "transport:routes:read",
        "transport:routes:write",
        "transport:assignments:read",
        "transport:assignments:write",
        "attendance:student:read",
        "attendance:student:mark",
        "attendance:student:correct",
        "attendance:student:reports:read",
        "attendance:mobile_devices:register",
        "attendance:mobile_devices:manage",
        # Step 12 — School Notices, Centralized Reports Hub & School Dashboard
        "communication:notices:read",
        "communication:notices:manage",
        "reports:hub:read",
        "school:dashboard:read",
    }
)

# ---------------------------------------------------------------------------
# Reserved Future ERP Module Namespaces (deferred non-Phase-1 permissions)
# ---------------------------------------------------------------------------
FUTURE_PERMISSION_NAMESPACES: dict[str, tuple[str, ...]] = {
    "student_attendance": (
        "attendance:student:biometric",
        "attendance:student:notifications",
    ),
    "exams": (
        "exams:moderation:manage",
        "exams:question_bank:manage",
    ),
    "admit_cards": (
        "admit_cards:bulk_print_batch",
        "admit_cards:qr_gate_scan",
    ),
    "fees": (
        "fees:adjustments:write",
        "fees:writeoffs:approve",
    ),
    "billing": (
        "billing:credit_notes:write",
        "billing:reversals:create",
    ),
    "payments": (
        "payments:refunds:create",
        "payments:reversals:create",
    ),
    "accounts": (
        "accounts:ledger:read",
        "accounts:reconcile",
    ),
    "transport": (
        "transport:gps:read",
        "transport:fuel_logs:manage",
    ),
    "library": (
        "library:catalog:read",
        "library:circulation:write",
    ),
    "reports": (
        "reports:attendance:read",
        "reports:export",
    ),
}

ALL_DEFINED_PERMISSIONS: frozenset[str] = (
    PLATFORM_PERMISSIONS | SCHOOL_ACTIVE_PERMISSIONS
)

PLATFORM_ROLES: frozenset[str] = frozenset({"SUPER_ADMIN"})
SCHOOL_ROLES: frozenset[str] = frozenset(
    {
        "TEACHER_ADMIN",
        "QR_OPERATOR",
        "TEACHER",
        "QR_STAFF",
        "CASHIER",
        "ACCOUNTANT",
        "TRANSPORT_MANAGER",
        "LIBRARIAN",
    }
)
KNOWN_ROLES: frozenset[str] = PLATFORM_ROLES | SCHOOL_ROLES

# Default-deny centralized matrix (no wildcards; least-privilege assignments)
ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "SUPER_ADMIN": PLATFORM_PERMISSIONS,
    "TEACHER_ADMIN": SCHOOL_ACTIVE_PERMISSIONS,
    "QR_OPERATOR": frozenset({"school:access:read"}),
    "TEACHER": frozenset(
        {
            "school:access:read",
            "academics:sessions:read",
            "academics:classes:read",
            "academics:sections:read",
            "academics:subjects:read",
            "academics:assignments:read_own",
            "academics:configuration:read",
            # Scoped read within Teacher's active academic assignments only (enforced in service/API)
            "students:read",
            "students:enrollments:read",
            # Step 10 — Scoped teacher exam schedule, marks entry & assigned class/student results
            "exams:read",
            "exams:schedules:read",
            "exams:marks:read",
            "exams:marks:write",
            "exams:results:read",
            # Step 11 / 11H — Scoped mobile-first student attendance & own device registration/claim
            "attendance:student:read",
            "attendance:student:mark",
            "attendance:student:reports:read",
            "attendance:mobile_devices:register",
            # Step 12 — Applicable published notices & assigned-class reports hub
            "communication:notices:read",
            "reports:hub:read",
        }
    ),
    "QR_STAFF": frozenset({"school:access:read"}),
    "CASHIER": frozenset(
        {
            "school:access:read",
            "academics:sessions:read",
            "academics:classes:read",
            "academics:sections:read",
            "academics:subjects:read",
            "academics:configuration:read",
            # Minimal read reference only (no private documents, no admission approvals, no writes)
            "students:read",
            "students:enrollments:read",
            "students:guardians:read",
            # Step 8 Cashier: read-only fee refs + individual invoice preview/generate/document-data/limited statement
            "fees:heads:read",
            "fees:structures:read",
            "fees:assignments:read",
            "fees:concessions:read",
            "fees:policies:read",
            "billing:periods:read",
            "billing:late_fees:read",
            "billing:invoices:read",
            "billing:invoices:preview",
            "billing:invoices:generate",
            "billing:invoices:pdf",
            "billing:supplementary_charges:preview",
            "billing:supplementary_charges:create",
            # Step 9C.2–9C.4 — Cashier outstanding dues + payment preview + atomic collection
            "payments:read",
            "payments:preview",
            "payments:collect",
            # Step 9D.6 — Cashier explicit advance utilization
            "payments:advance:utilize",
            # Step 9E.2 — Cashier own receipt lookup & history
            "payments:receipts:read",
            # Step 9F.2 — Cashier own refund read & request only (never approve/complete)
            "payments:refunds:read",
            "payments:refunds:request",
            # Step 9F.5 — Cashier cheque collection & own cheque history only (never clear/bounce)
            "payments:cheques:read",
            "payments:cheques:collect",
            # Step 9G — Cashier own collection reports & own daily closing submission (never approve)
            "payments:reports:read",
            "payments:closings:read",
            "payments:closings:submit",
            # Step 12 — Authorized financial reports via centralized reports hub
            "reports:hub:read",
        }
    ),
    "ACCOUNTANT": frozenset({"school:access:read"}),
    "TRANSPORT_MANAGER": frozenset(
        {
            "school:access:read",
            "transport:routes:read",
            "transport:routes:write",
            "transport:assignments:read",
            "transport:assignments:write",
            "reports:hub:read",
        }
    ),
    "LIBRARIAN": frozenset({"school:access:read"}),
}


def get_permissions_for_role(role: str | None) -> frozenset[str]:
    """Return granted permissions for `role`, or empty set (default deny) for unknown roles."""
    clean = (role or "").strip().upper()
    return ROLE_PERMISSIONS.get(clean, frozenset())


def authorize_permissions(
    identity,
    required_permissions: Iterable[str],
    *,
    scope: str = "school",
) -> None:
    """Enforce default-deny role & granular permission verification against verified ERP identity."""
    clean_scope = scope.strip().lower()
    if clean_scope not in ("platform", "school"):
        raise ForbiddenError("Invalid authorization scope.", error_code="INVALID_AUTH_SCOPE")

    role = (getattr(identity, "role", "") or "").strip().upper()
    identity_type = getattr(identity, "identity_type", "")
    school_id = getattr(identity, "school_id", None)

    if role not in KNOWN_ROLES:
        raise ForbiddenError("Unknown or unauthorized role.", error_code="UNKNOWN_ROLE")

    if clean_scope == "platform":
        if identity_type != "PLATFORM_SUPER_ADMIN" or role != "SUPER_ADMIN" or school_id is not None:
            raise ForbiddenError("Platform Super Admin privileges required.", error_code="PLATFORM_ACCESS_DENIED")
    else:
        if identity_type == "PLATFORM_SUPER_ADMIN" or role == "SUPER_ADMIN" or not school_id:
            raise ForbiddenError(
                "School-scoped ERP identity is required for school operations.",
                error_code="SCHOOL_SCOPE_REQUIRED",
            )

    req_list = [p.strip() for p in required_permissions if p and p.strip()]
    if not req_list:
        raise ForbiddenError("No permissions specified for protected endpoint.", error_code="PERMISSION_DENIED")

    for perm in req_list:
        if perm not in ALL_DEFINED_PERMISSIONS:
            raise ForbiddenError(f"Unknown permission '{perm}'.", error_code="UNKNOWN_PERMISSION")
        if clean_scope == "platform" and perm not in PLATFORM_PERMISSIONS:
            raise ForbiddenError("Platform endpoint cannot grant school-scoped permission.", error_code="PERMISSION_SCOPE_MISMATCH")
        if clean_scope == "school" and perm not in SCHOOL_ACTIVE_PERMISSIONS:
            raise ForbiddenError("School endpoint cannot grant platform permission.", error_code="PERMISSION_SCOPE_MISMATCH")

    granted = get_permissions_for_role(role)
    missing = [perm for perm in req_list if perm not in granted]
    if missing:
        raise ForbiddenError(
            "Insufficient permissions for this operation.",
            error_code="INSUFFICIENT_PERMISSION",
        )

