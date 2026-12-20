"""Reusable ERP API Client, unified session manager, and role/entitlement navigation helper.

Security & architectural invariants:
1. All ERP JWTs remain strictly inside server-side Flask session storage; raw tokens are
   never exposed to templates, JavaScript, localStorage, or client-readable cookies.
2. Zero direct database connections; all communication is HTTP/HTTPS JSON/multipart REST.
3. Production connections strictly require HTTPS.
4. Safe token renewal: proactive renewal runs before sending requests; reactive 401
   renewal auto-retries ONLY safe read methods (GET/HEAD/OPTIONS) or requests carrying an
   explicit Idempotency-Key header — never duplicating non-idempotent write mutations.
5. Backend role & scope contracts enforced fail-closed:
   - Legacy exchange issues STANDARD school-scoped LEGACY_STAFF tokens matching the
     authenticated legacy role and school_id.
   - /api/erp/auth/cashier/login is strictly restricted to ERP_CASHIER + role == 'CASHIER'
     (unsupported roles such as TRANSPORT_MANAGER are never routed or accepted via cashier login).
   - /api/erp/auth/super-admin/login is strictly isolated in erp_platform_* session keys
     (PLATFORM_SUPER_ADMIN, role == 'SUPER_ADMIN', school_id is None).
"""

from __future__ import annotations

import logging
import secrets
import threading
import time
from typing import Any, Mapping
from unittest.mock import NonCallableMock
from urllib.parse import urlparse

import requests
from flask import session

from desktop_app.config import DesktopConfig, validate_service_base_url
from desktop_app.erp_cache import CacheScope, ERPCentralCache

erp_logger = logging.getLogger("indicpro.erp")
if not erp_logger.handlers:
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("%(message)s"))
    erp_logger.addHandler(_h)
    erp_logger.setLevel(logging.INFO)


def _sanitize_url_for_log(raw_url: str) -> str:
    """Return scheme://host[:port]/path with credentials, query strings, and fragments stripped."""
    try:
        p = urlparse(str(raw_url or ""))
        host = p.hostname or ""
        if not host:
            return "<invalid-url>"
        port = f":{p.port}" if p.port else ""
        return f"{p.scheme}://{host}{port}{p.path or '/'}"
    except Exception:
        return "<unparseable-url>"


def log_erp_timing(
    method: str,
    url: str,
    status_or_err: int | str,
    elapsed_ms: float,
    *,
    error_code: str = "",
    request_id: str = "",
) -> None:
    safe_url = _sanitize_url_for_log(url)
    extra = ""
    if error_code:
        extra += f" code={error_code}"
    if request_id:
        extra += f" request_id={request_id}"
    msg = f"[ERP_TIMING] {str(method or 'GET').upper()} {safe_url} status={status_or_err}{extra} elapsed_ms={elapsed_ms:.1f}"
    if isinstance(status_or_err, int) and status_or_err < 400 and elapsed_ms < 2000.0:
        erp_logger.info(msg)
    else:
        erp_logger.warning(msg)

SAFE_RETRY_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
LEGACY_EXCHANGEABLE_ROLES = frozenset({"TEACHER_ADMIN", "TEACHER", "QR_OPERATOR", "QR_STAFF"})

SENSITIVE_RESPONSE_KEYS = frozenset(
    {
        "access_token",
        "legacy_token",
        "device_credential",
        "claim_token",
        "credential_sha256",
        "claim_token_sha256",
        "password_hash",
    }
)

# Mobile-only attendance write / self-registration permissions NEVER granted to desktop sessions
MOBILE_ONLY_DESKTOP_EXCLUDED: frozenset[str] = frozenset(
    {
        "attendance:student:mark",
        "attendance:student:correct",
        "attendance:mobile_devices:register",
    }
)

_TEACHER_DESKTOP_PERMISSIONS: frozenset[str] = frozenset(
    {
        "school:access:read",
        "academics:sessions:read",
        "academics:classes:read",
        "academics:sections:read",
        "academics:subjects:read",
        "academics:assignments:read_own",
        "academics:configuration:read",
        "students:read",
        "students:enrollments:read",
        "exams:read",
        "exams:schedules:read",
        "exams:marks:read",
        "exams:marks:write",
        "exams:results:read",
        "attendance:student:read",
        "attendance:student:reports:read",
        "communication:notices:read",
        "reports:hub:read",
    }
)

_CASHIER_DESKTOP_PERMISSIONS: frozenset[str] = frozenset(
    {
        "school:access:read",
        "academics:sessions:read",
        "academics:classes:read",
        "academics:sections:read",
        "academics:subjects:read",
        "academics:configuration:read",
        "students:read",
        "students:enrollments:read",
        "students:guardians:read",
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
        "payments:read",
        "payments:preview",
        "payments:collect",
        "payments:advance:utilize",
        "payments:receipts:read",
        "payments:refunds:read",
        "payments:refunds:request",
        "payments:cheques:read",
        "payments:cheques:collect",
        "payments:reports:read",
        "payments:closings:read",
        "payments:closings:submit",
        "reports:hub:read",
    }
)

_TEACHER_ADMIN_DESKTOP_PERMISSIONS: frozenset[str] = (
    _TEACHER_DESKTOP_PERMISSIONS
    | _CASHIER_DESKTOP_PERMISSIONS
    | frozenset(
        {
            "school:cashiers:read",
            "school:cashiers:create",
            "school:cashiers:update",
            "school:cashiers:status",
            "school:cashiers:password_reset",
            "school:audit:read",
            "school:dashboard:read",
            "school:settings:read",
            "school:settings:write",
            "school:branding:read",
            "school:branding:write",
            "school:signatories:manage",
            "academics:sessions:create",
            "academics:sessions:update",
            "academics:sessions:activate",
            "academics:sessions:close",
            "academics:classes:manage",
            "academics:sections:manage",
            "academics:subjects:manage",
            "academics:assignments:read",
            "academics:assignments:manage",
            "admissions:read",
            "admissions:create",
            "admissions:review",
            "admissions:approve",
            "admissions:reject",
            "students:update",
            "students:documents:manage",
            "students:guardians:manage",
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
            "fees:heads:write",
            "fees:structures:write",
            "fees:assignments:write",
            "fees:concessions:write",
            "fees:concessions:approve",
            "fees:policies:write",
            "billing:periods:write",
            "billing:late_fees:write",
            "billing:late_fees:apply",
            "billing:invoices:bulk_generate",
            "billing:invoices:void",
            "reports:finance:read",
            "payments:refunds:approve",
            "payments:refunds:complete",
            "payments:reversals:manage",
            "payments:cheques:manage",
            "payments:closings:approve",
            "exams:manage",
            "exams:schedules:write",
            "exams:results:publish",
            "exams:grading:manage",
            "admit_cards:read",
            "admit_cards:issue",
            "admit_cards:override_fee_gate",
            "transport:routes:read",
            "transport:routes:write",
            "transport:assignments:read",
            "transport:assignments:write",
            "attendance:mobile_devices:manage",
            "communication:notices:manage",
        }
    )
)

# Synchronized desktop permission matrix (parity-tested against erp_backend/app/auth/permissions.py)
ROLE_DESKTOP_PERMISSIONS: dict[str, frozenset[str]] = {
    "TEACHER_ADMIN": _TEACHER_ADMIN_DESKTOP_PERMISSIONS - MOBILE_ONLY_DESKTOP_EXCLUDED,
    "TEACHER": _TEACHER_DESKTOP_PERMISSIONS - MOBILE_ONLY_DESKTOP_EXCLUDED,
    "CASHIER": _CASHIER_DESKTOP_PERMISSIONS - MOBILE_ONLY_DESKTOP_EXCLUDED,
    "QR_OPERATOR": frozenset({"school:access:read"}),
    "QR_STAFF": frozenset({"school:access:read"}),
}

ACTIVE_ERP_WORKSPACES: dict[str, dict[str, Any]] = {
    "academics": {
        "slug": "academics",
        "href": "/erp/academics",
        "title": "Academic Management",
        "nav_label": "Academics",
        "module_keys": ("SCHOOL",),
        "required_any_perm": ("academics:sessions:read",),
        "read_only": False,
    },
    "students": {
        "slug": "students",
        "href": "/erp/students",
        "title": "Admissions & Student Records",
        "nav_label": "Admissions & Students",
        "module_keys": ("ADMISSION", "STUDENTS"),
        "required_any_perm": ("admissions:read", "students:read"),
        "read_only": False,
    },
    "billing": {
        "slug": "billing",
        "href": "/erp/billing",
        "title": "Fee Setup & Invoices",
        "nav_label": "Fees & Billing",
        "module_keys": ("BILLING",),
        "required_any_perm": ("billing:invoices:read",),
        "read_only": False,
    },
    "payments": {
        "slug": "payments",
        "href": "/erp/payments",
        "title": "Manual Payments, Receipts & Closing",
        "nav_label": "Payments & Receipts",
        "module_keys": ("PAYMENTS",),
        "required_any_perm": ("payments:read",),
        "read_only": False,
    },
    "student-attendance": {
        "slug": "student-attendance",
        "href": "/erp/student-attendance",
        "title": "Student Attendance Reports (Read-Only)",
        "nav_label": "Student Attendance",
        "module_keys": ("STUDENT_ATTENDANCE",),
        "required_any_perm": ("attendance:student:reports:read",),
        "read_only": True,
    },
    "exams": {
        "slug": "exams",
        "href": "/erp/exams",
        "title": "Examinations, Admit Cards & Results",
        "nav_label": "Examinations",
        "module_keys": ("EXAMS", "ADMIT_CARDS"),
        "required_any_perm": ("exams:read",),
        "read_only": False,
    },
    "transport": {
        "slug": "transport",
        "href": "/erp/transport",
        "title": "Transport Management",
        "nav_label": "Transport",
        "module_keys": ("TRANSPORT",),
        "required_any_perm": ("transport:routes:read",),
        "read_only": False,
    },
    "communication": {
        "slug": "communication",
        "href": "/erp/communication",
        "title": "School Notices",
        "nav_label": "School Notices",
        "module_keys": ("COMMUNICATION",),
        "required_any_perm": ("communication:notices:manage", "communication:notices:read"),
        "read_only": False,
    },
    "reports": {
        "slug": "reports",
        "href": "/erp/reports",
        "title": "Centralized Reports Hub",
        "nav_label": "ERP Reports Hub",
        "module_keys": ("REPORTS",),
        "required_any_perm": ("reports:hub:read",),
        "read_only": False,
    },
}

# All Phase 1 ERP workspaces are active in Step 13A.5
PENDING_ERP_MODULES: dict[str, dict[str, Any]] = {}


def scrub_sensitive_fields(payload: Any) -> Any:
    """Recursively strip credentials, token secrets, and hashes from proxy payloads."""
    if isinstance(payload, dict):
        return {
            k: scrub_sensitive_fields(v)
            for k, v in payload.items()
            if str(k) not in SENSITIVE_RESPONSE_KEYS
        }
    if isinstance(payload, list):
        return [scrub_sensitive_fields(item) for item in payload]
    return payload


def sanitize_client_error_message(raw_message: Any, fallback: str = "Operation could not be completed.") -> str:
    """Ensure raw database constraint names, stack traces, or connection URLs never leak to UI."""
    text = str(raw_message or "").strip()
    if not text:
        return fallback
    lower = text.lower()
    if "uq_school_active_subscription_scope" in lower:
        return "An active subscription already exists for this school and scope. Please edit or cancel the existing subscription instead."
    if any(
        tok in lower
        for tok in (
            "violates unique constraint",
            "duplicate resource",
            "traceback (most recent call last)",
            "postgresql://",
            "postgres://",
            "psycopg2",
            "pgcode",
            "detail: key",
            "sqlstate",
        )
    ):
        return fallback
    return text


def _is_requests_mocked(method: str) -> bool:
    fn = getattr(requests, method.lower(), None)
    req_fn = getattr(requests, "request", None)
    return isinstance(fn, NonCallableMock) or isinstance(req_fn, NonCallableMock)


class ERPApiClient:
    """Thread-safe HTTP client for IndicPro ERP backend (:5001) with session-scoped auth."""

    def __init__(self) -> None:
        self._local = threading.local()

    def _get_http_session(self) -> requests.Session:
        sess = getattr(self._local, "http_session", None)
        if sess is None:
            sess = requests.Session()
            self._local.http_session = sess
        return sess

    @staticmethod
    def resolve_erp_base_url() -> tuple[str | None, dict[str, Any] | None]:
        try:
            url = DesktopConfig.get_erp_api_url()
            return url, None
        except ValueError as exc:
            msg = str(exc)
            code = (
                "ERP_URL_NOT_CONFIGURED"
                if "explicitly configured" in msg.lower()
                else "HTTPS_REQUIRED_IN_PRODUCTION"
            )
            return None, {
                "ok": False,
                "status_code": 503,
                "data": None,
                "error": {
                    "code": code,
                    "message": msg,
                },
            }

    @staticmethod
    def _format_connection_error(
        exc: requests.RequestException,
        *,
        base_url: str | None = None,
        endpoint: str | None = None,
        prefix: str = "ERP backend is currently unreachable",
    ) -> dict[str, Any]:
        target = (base_url or "").strip() or "the configured ERP endpoint"
        raw_text = str(exc or "")
        lowered = raw_text.lower()
        is_loopback = "127.0.0.1" in target or "localhost" in target
        is_refused = (
            "10061" in raw_text
            or "connection refused" in lowered
            or "actively refused" in lowered
            or "failed to establish a new connection" in lowered
        )
        if isinstance(exc, requests.Timeout):
            err: dict[str, Any] = {
                "code": "ERP_REQUEST_TIMEOUT",
                "message": (
                    f"ERP backend request timed out while contacting {target}. "
                    "Please check the staging SSH tunnel or server load and retry."
                ),
                "recovery_hint": "Verify tunnel connectivity and click Reconnect ERP or retry the request.",
            }
        elif is_loopback and is_refused:
            err = {
                "code": "ERP_BACKEND_UNAVAILABLE",
                "message": (
                    f"{prefix}: local ERP tunnel at {target} is not reachable (connection refused). "
                    "Start the staging SSH tunnel to VPS 127.0.0.1:5001, then click Reconnect ERP. "
                    "Staff Attendance remains active."
                ),
                "recovery_hint": (
                    "Launch via start_staging_desktop.ps1 / start_staging_desktop.bat or open the SSH tunnel "
                    "to 127.0.0.1:15001 -> 127.0.0.1:5001, then click Reconnect ERP."
                ),
            }
        else:
            err = {
                "code": "ERP_BACKEND_UNAVAILABLE",
                "message": f"{prefix} at {target} ({type(exc).__name__}). Staff Attendance remains active.",
                "recovery_hint": "Verify the ERP service and network connectivity, then click Reconnect ERP.",
            }
        if endpoint:
            err["endpoint"] = endpoint
        return {
            "ok": False,
            "status_code": 503,
            "data": None,
            "error": err,
        }

    @staticmethod
    def resolve_legacy_base_url() -> tuple[str | None, dict[str, Any] | None]:
        try:
            url = DesktopConfig.get_legacy_api_url()
            return url, None
        except ValueError as exc:
            return None, {
                "ok": False,
                "status_code": 503,
                "data": None,
                "error": {
                    "code": "HTTPS_REQUIRED_IN_PRODUCTION",
                    "message": str(exc),
                },
            }

    def _raw_http(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: Mapping[str, Any] | None = None,
        json_body: Any = None,
        data: Any = None,
        files: Any = None,
        timeout: tuple[float, float] | float = (
            DesktopConfig.ERP_CONNECT_TIMEOUT,
            DesktopConfig.ERP_READ_TIMEOUT,
        ),
        stream: bool = False,
    ) -> requests.Response:
        upper = method.upper()
        kwargs: dict[str, Any] = {
            "headers": headers or {},
            "timeout": timeout,
        }
        if params is not None:
            kwargs["params"] = params
        if json_body is not None:
            kwargs["json"] = json_body
        if data is not None:
            kwargs["data"] = data
        if files is not None:
            kwargs["files"] = files
        if stream:
            kwargs["stream"] = True

        # Respect unittest.mock patches on requests.<method> or requests.request in offline tests
        method_fn = getattr(requests, upper.lower(), None)
        t0 = time.monotonic()
        try:
            if isinstance(method_fn, NonCallableMock):
                resp = method_fn(url, **kwargs)
            elif isinstance(getattr(requests, "request", None), NonCallableMock):
                resp = requests.request(upper, url, **kwargs)
            else:
                resp = self._get_http_session().request(upper, url, **kwargs)
            status_code = int(getattr(resp, "status_code", 0) or 0)
            err_code = ""
            req_id = ""
            if status_code >= 400:
                try:
                    hdrs = getattr(resp, "headers", None)
                    if hdrs:
                        req_id = str(hdrs.get("X-Request-ID") or "").strip()[:64]
                    b = resp.json()
                    if isinstance(b, dict):
                        if not req_id and b.get("request_id"):
                            req_id = str(b.get("request_id")).strip()[:64]
                        e = b.get("error")
                        if isinstance(e, dict) and e.get("code"):
                            err_code = str(e.get("code")).strip()[:64]
                        elif isinstance(e, str) and e:
                            err_code = e.strip()[:64]
                except Exception:
                    pass
            log_erp_timing(
                upper,
                url,
                status_code,
                (time.monotonic() - t0) * 1000.0,
                error_code=err_code,
                request_id=req_id,
            )
            return resp
        except requests.RequestException as exc:
            log_erp_timing(upper, url, f"ERR:{type(exc).__name__}", (time.monotonic() - t0) * 1000.0)
            raise

    @staticmethod
    def _parse_erp_response(resp: requests.Response) -> dict[str, Any]:
        status = int(getattr(resp, "status_code", 503) or 503)
        req_id = ""
        try:
            hdrs = getattr(resp, "headers", None)
            if hdrs:
                req_id = str(hdrs.get("X-Request-ID") or "").strip()[:64]
        except Exception:
            req_id = ""
        try:
            body = resp.json()
        except Exception:
            body = None

        if isinstance(body, dict):
            if not req_id and body.get("request_id"):
                req_id = str(body.get("request_id")).strip()[:64]
            if body.get("success") is True and "data" in body:
                return {
                    "ok": 200 <= status < 300,
                    "status_code": status,
                    "data": body.get("data"),
                    "message": body.get("message", ""),
                    "error": None,
                }
            if isinstance(body.get("error"), dict):
                err = body["error"]
                err_out = {
                    "code": str(err.get("code") or f"HTTP_{status}"),
                    "message": sanitize_client_error_message(err.get("message"), "ERP request failed."),
                    "details": err.get("details"),
                }
                if req_id:
                    err_out["request_id"] = req_id
                return {
                    "ok": False,
                    "status_code": status,
                    "data": None,
                    "error": err_out,
                }
            if "error" in body or "message" in body:
                err_out = {
                    "code": str(body.get("error") or f"HTTP_{status}").upper(),
                    "message": sanitize_client_error_message(
                        body.get("message") or body.get("error"),
                        "ERP request failed.",
                    ),
                }
                if req_id:
                    err_out["request_id"] = req_id
                return {
                    "ok": False,
                    "status_code": status,
                    "data": None,
                    "error": err_out,
                }

        err_fallback: dict[str, Any] = {
            "code": "INVALID_ERP_RESPONSE",
            "message": "Received unexpected response format from ERP service.",
        }
        if req_id:
            err_fallback["request_id"] = req_id
        return {
            "ok": False,
            "status_code": status if status >= 400 else 502,
            "data": None,
            "error": err_fallback,
        }

    # ------------------------------------------------------------------
    # Authoritative Readiness & Effective Access
    # ------------------------------------------------------------------

    def fetch_readiness(self, *, force: bool = False) -> dict[str, Any]:
        cached = session.get("erp_readiness")
        fetched_mono = session.get("erp_readiness_mono")
        now_mono = time.monotonic()
        if not force and isinstance(cached, dict):
            if isinstance(fetched_mono, (int, float)):
                if 0.0 <= (now_mono - float(fetched_mono)) < DesktopConfig.ERP_ACCESS_CACHE_TTL_SECONDS:
                    return cached
            else:
                legacy_at = session.get("erp_readiness_fetched_at")
                if isinstance(legacy_at, (int, float)) and 0.0 <= (time.time() - float(legacy_at)) < DesktopConfig.ERP_ACCESS_CACHE_TTL_SECONDS:
                    session["erp_readiness_mono"] = now_mono
                    return cached

        base_url, url_err = self.resolve_erp_base_url()
        if url_err:
            state = {
                "reachable": False,
                "ready": False,
                "applied_migrations": 0,
                "migration_020_applied": False,
                "migration_021_applied": False,
                "error_code": url_err["error"]["code"],
                "message": url_err["error"]["message"],
            }
            session["erp_readiness"] = state
            session["erp_readiness_mono"] = time.monotonic()
            session["erp_readiness_fetched_at"] = session["erp_readiness_mono"]
            return state

        try:
            resp = self._raw_http(
                "GET",
                f"{base_url}/api/erp/ready",
                timeout=(DesktopConfig.ERP_CONNECT_TIMEOUT, DesktopConfig.ERP_SHORT_TIMEOUT),
            )
            parsed = self._parse_erp_response(resp)
            if parsed["ok"] and isinstance(parsed["data"], dict):
                applied = int(parsed["data"].get("applied_migrations") or 0)
                state = {
                    "reachable": True,
                    "ready": parsed["data"].get("status") == "ready",
                    "applied_migrations": applied,
                    "active_id_entity_types": parsed["data"].get("active_id_entity_types") or 0,
                    "migration_020_applied": applied >= 20,
                    "migration_021_applied": applied >= 21,
                    "error_code": None,
                    "message": parsed.get("message") or "ERP schema ready",
                }
            else:
                err = parsed.get("error") or {}
                state = {
                    "reachable": True,
                    "ready": False,
                    "applied_migrations": 0,
                    "migration_020_applied": False,
                    "migration_021_applied": False,
                    "error_code": err.get("code") or "SCHEMA_NOT_READY",
                    "message": err.get("message") or "ERP database schema is not ready.",
                }
        except requests.RequestException as exc:
            conn_err = self._format_connection_error(
                exc,
                base_url=base_url,
                endpoint="/api/erp/ready",
                prefix="ERP backend unavailable",
            )
            state = {
                "reachable": False,
                "ready": False,
                "applied_migrations": 0,
                "migration_020_applied": False,
                "migration_021_applied": False,
                "error_code": conn_err["error"]["code"],
                "message": conn_err["error"]["message"],
                "recovery_hint": conn_err["error"].get("recovery_hint"),
            }

        session["erp_readiness"] = state
        session["erp_readiness_mono"] = time.monotonic()
        session["erp_readiness_fetched_at"] = session["erp_readiness_mono"]
        return state

    def invalidate_access_cache(self) -> None:
        session.pop("erp_access", None)
        session.pop("erp_access_mono", None)
        session.pop("erp_access_fetched_at", None)
        session.pop("erp_access_verified", None)
        session.pop("erp_access_last_verified_server_utc", None)
        ERPCentralCache.invalidate(self.get_cache_scope(), categories=("access",))

    def reconnect_school_erp(self) -> dict[str, Any]:
        """Re-check ERP backend readiness and re-establish an active school ERP session without restarting desktop."""
        readiness = self.fetch_readiness(force=True)
        if not readiness.get("reachable"):
            err_obj = {
                "code": readiness.get("error_code") or "ERP_BACKEND_UNAVAILABLE",
                "message": readiness.get("message") or "ERP backend is unreachable.",
                "recovery_hint": readiness.get("recovery_hint"),
                "endpoint": "/api/erp/ready",
            }
            session["erp_state"] = "UNAVAILABLE"
            session["erp_last_error"] = err_obj
            return {
                "ok": False,
                "status_code": 503,
                "data": {"readiness": readiness},
                "error": err_obj,
            }

        role = str(session.get("role") or "").upper()
        school_id = str(session.get("school_id") or "").strip()
        auth_source = str(session.get("auth_source") or "").upper()
        legacy_jwt = session.get("admin_jwt")
        has_valid_erp_jwt = (
            isinstance(session.get("erp_jwt"), str)
            and bool(session["erp_jwt"].strip())
            and float(session.get("erp_exp") or 0) > (time.time() + 15)
        )

        if auth_source == "ERP_CASHIER":
            if not has_valid_erp_jwt:
                self.clear_school_erp_session()
                return {
                    "ok": False,
                    "status_code": 401,
                    "data": {"readiness": readiness},
                    "error": {
                        "code": "CASHIER_REAUTH_REQUIRED",
                        "message": "ERP backend is online, but your Cashier session expired. Please sign in again.",
                    },
                }
        else:
            if (not has_valid_erp_jwt or session.get("erp_state") != "READY") and legacy_jwt and role in LEGACY_EXCHANGEABLE_ROLES and school_id:
                ex_res = self.exchange_legacy_token(
                    legacy_token=str(legacy_jwt),
                    expected_role=role,
                    expected_school_id=school_id,
                )
                if not ex_res["ok"]:
                    return ex_res
            elif not has_valid_erp_jwt:
                return {
                    "ok": False,
                    "status_code": 401,
                    "data": {"readiness": readiness},
                    "error": {
                        "code": "ERP_REAUTH_REQUIRED",
                        "message": "ERP backend is online, but a fresh sign-in is required to establish an ERP session.",
                    },
                }

        self.invalidate_access_cache()
        access = self.fetch_effective_access(force=True)
        if not access:
            last_err = session.get("erp_last_error") if isinstance(session.get("erp_last_error"), dict) else None
            err_obj = last_err or {
                "code": "ERP_ACCESS_UNAVAILABLE",
                "message": "ERP backend is reachable, but effective permissions could not be loaded.",
                "endpoint": "/api/erp/school/effective-access",
            }
            return {
                "ok": False,
                "status_code": 503,
                "data": {"readiness": readiness},
                "error": err_obj,
            }

        session["erp_state"] = "READY"
        session.pop("erp_last_error", None)
        preload_status = self.preload_central_cache(
            force=True,
            access=access,
            async_stage1=True,
            background=not _is_requests_mocked("get"),
        )
        return {
            "ok": True,
            "status_code": 200,
            "data": {
                "readiness": readiness,
                "effective_access": access,
                "cache_status": preload_status,
            },
            "error": None,
        }

    def get_cache_scope(self) -> CacheScope | None:
        ident = session.get("erp_identity") if isinstance(session.get("erp_identity"), dict) else {}
        admin_user = session.get("admin_user") if isinstance(session.get("admin_user"), dict) else {}
        school_id = session.get("school_id") or ident.get("school_id")
        role = session.get("role") or ident.get("role")
        user_id = ident.get("user_id") or admin_user.get("id") or admin_user.get("username")
        return ERPCentralCache.make_scope(
            school_id=str(school_id or ""),
            user_id=str(user_id or ""),
            role=str(role or ""),
        )

    def preload_central_cache(
        self,
        *,
        force: bool = False,
        background: bool | None = None,
        async_stage1: bool = False,
        allow_async_when_mocked: bool = False,
        stage2_delay_seconds: float | None = None,
        access: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Trigger staged essential + background directory cache preload for current school ERP session."""
        scope = self.get_cache_scope()
        token = session.get("erp_jwt")
        if scope is None or not isinstance(token, str) or not token.strip():
            return {"active": False, "stage1_ready": False, "stage2_ready": False}
        role = str(session.get("role") or "").upper()
        perms = ROLE_DESKTOP_PERMISSIONS.get(role, frozenset())
        eff_access = access if isinstance(access, dict) else self.fetch_effective_access(force=force)
        ident = session.get("erp_identity") if isinstance(session.get("erp_identity"), dict) else {}
        if not isinstance(eff_access, dict):
            return ERPCentralCache.get_status(scope)

        mocked = _is_requests_mocked("get")
        if async_stage1 and (allow_async_when_mocked or not mocked):
            return ERPCentralCache.preload_progressive_background(
                self,
                school_id=scope[0],
                user_id=scope[1],
                role=scope[2],
                token=token.strip(),
                access=eff_access,
                role_perms=perms,
                identity=ident,
                force=force,
                stage2_delay_seconds=0.0 if mocked else stage2_delay_seconds,
            )

        st1 = ERPCentralCache.preload_essential(
            self,
            school_id=scope[0],
            user_id=scope[1],
            role=scope[2],
            token=token.strip(),
            access=eff_access,
            role_perms=perms,
            identity=ident,
            force=force,
        )
        if st1.get("offline_mode"):
            return st1
        run_bg = (not mocked) if background is None else bool(background)
        return ERPCentralCache.preload_directory_background(
            self,
            school_id=scope[0],
            user_id=scope[1],
            role=scope[2],
            token=token.strip(),
            access=eff_access,
            role_perms=perms,
            background=run_bg,
            force=force,
        )

    @staticmethod
    def _cached_subscription_elapsed_monotonically(cached: dict[str, Any], elapsed_seconds: float) -> bool:
        subs = cached.get("subscriptions") if isinstance(cached.get("subscriptions"), dict) else {}
        for sub in subs.values():
            if not isinstance(sub, dict) or not sub.get("is_valid"):
                continue
            rem = sub.get("remaining_seconds")
            if isinstance(rem, (int, float)) and elapsed_seconds >= float(rem):
                return True
        return False

    def fetch_effective_access(self, *, force: bool = False) -> dict[str, Any] | None:
        cached = session.get("erp_access")
        fetched_mono = session.get("erp_access_mono")
        now_mono = time.monotonic()
        if not force and isinstance(cached, dict):
            if isinstance(fetched_mono, (int, float)):
                elapsed = now_mono - float(fetched_mono)
                if (
                    0.0 <= elapsed < DesktopConfig.ERP_ACCESS_CACHE_TTL_SECONDS
                    and not self._cached_subscription_elapsed_monotonically(cached, elapsed)
                ):
                    return cached
            else:
                legacy_at = session.get("erp_access_fetched_at")
                if isinstance(legacy_at, (int, float)) and 0.0 <= (time.time() - float(legacy_at)) < DesktopConfig.ERP_ACCESS_CACHE_TTL_SECONDS:
                    session["erp_access_mono"] = now_mono
                    return cached

        if not session.get("erp_jwt") and not session.get("admin_jwt"):
            return None

        res = self.request("GET", "/api/erp/school/effective-access", scope="school")
        if res["ok"] and isinstance(res["data"], dict):
            fresh_mono = time.monotonic()
            data = dict(res["data"])
            data.setdefault("verification_status", "VERIFIED")
            session["erp_access"] = data
            session["erp_access_mono"] = fresh_mono
            session["erp_access_fetched_at"] = fresh_mono
            session["erp_access_verified"] = True
            if data.get("server_time_utc"):
                session["erp_access_last_verified_server_utc"] = data.get("server_time_utc")
            session["erp_state"] = "READY"
            return data
        if res.get("status_code") in (401, 403):
            session.pop("erp_access", None)
            session.pop("erp_access_mono", None)
            session.pop("erp_access_fetched_at", None)
            session.pop("erp_access_verified", None)
            session.pop("erp_access_last_verified_server_utc", None)
            return None
        session["erp_access_verified"] = False
        session["erp_state"] = "UNAVAILABLE"
        if isinstance(cached, dict):
            offline_copy = dict(cached)
            offline_copy["verification_status"] = "UNVERIFIED_OFFLINE"
            offline_copy["last_verified_server_utc"] = session.get("erp_access_last_verified_server_utc") or cached.get("server_time_utc")
            if isinstance(fetched_mono, (int, float)) and self._cached_subscription_elapsed_monotonically(
                cached, max(0.0, now_mono - float(fetched_mono))
            ):
                # Do not continue asserting cached validity if monotonic window passed expiry while offline.
                subs = {}
                for k, v in (cached.get("subscriptions") or {}).items():
                    if isinstance(v, dict):
                        vc = dict(v)
                        vc["is_valid"] = False
                        vc["effective_status"] = "EXPIRED"
                        subs[k] = vc
                offline_copy["subscriptions"] = subs
            return offline_copy
        return None

    # ------------------------------------------------------------------
    # Authentication, Exchange, Verification & Revocation
    # ------------------------------------------------------------------

    def _revoke_raw_token_best_effort(self, base_url: str, raw_token: str) -> None:
        if not raw_token:
            return
        try:
            self._raw_http(
                "POST",
                f"{base_url}/api/erp/auth/logout",
                headers={"Authorization": f"Bearer {raw_token}"},
                timeout=(2.0, 2.5),
            )
        except Exception:
            pass

    def exchange_legacy_token(
        self,
        *,
        legacy_token: str,
        expected_role: str,
        expected_school_id: str,
    ) -> dict[str, Any]:
        """Exchange a school-scoped legacy JWT for a STANDARD ERP session token."""
        clean_role = (expected_role or "").strip().upper()
        clean_school = str(expected_school_id or "").strip()

        if clean_role not in LEGACY_EXCHANGEABLE_ROLES or not clean_school:
            return {
                "ok": False,
                "status_code": 403,
                "data": None,
                "error": {
                    "code": "EXCHANGE_ROLE_NOT_SUPPORTED",
                    "message": "Legacy ERP exchange is restricted to school-scoped staff accounts.",
                },
            }

        base_url, url_err = self.resolve_erp_base_url()
        if url_err:
            session["erp_state"] = "UNAVAILABLE"
            session["erp_last_error"] = url_err["error"]
            return url_err

        try:
            resp = self._raw_http(
                "POST",
                f"{base_url}/api/erp/auth/exchange",
                json_body={
                    "legacy_token": legacy_token,
                    "session_channel": "STANDARD",
                },
                timeout=(DesktopConfig.ERP_CONNECT_TIMEOUT, DesktopConfig.ERP_SHORT_TIMEOUT + 3.0),
            )
        except requests.RequestException as exc:
            err_res = self._format_connection_error(
                exc,
                base_url=base_url,
                endpoint="/api/erp/auth/exchange",
                prefix="ERP service is unreachable",
            )
            session["erp_state"] = "UNAVAILABLE"
            session["erp_last_error"] = err_res["error"]
            return err_res

        parsed = self._parse_erp_response(resp)
        if not parsed["ok"] or not isinstance(parsed["data"], dict):
            if isinstance(parsed.get("error"), dict):
                parsed["error"].setdefault("endpoint", "/api/erp/auth/exchange")
            session["erp_state"] = "UNAVAILABLE" if parsed["status_code"] >= 500 else "DENIED"
            session["erp_last_error"] = parsed.get("error")
            return parsed

        payload = parsed["data"]
        access_token = payload.get("access_token")
        expires_in = payload.get("expires_in", 900)
        identity = payload.get("identity")

        if not isinstance(access_token, str) or not access_token.strip() or not isinstance(identity, dict):
            err_res = {
                "ok": False,
                "status_code": 502,
                "data": None,
                "error": {
                    "code": "INVALID_EXCHANGE_PAYLOAD",
                    "message": "ERP token exchange did not return a valid session envelope.",
                },
            }
            session["erp_state"] = "UNAVAILABLE"
            session["erp_last_error"] = err_res["error"]
            return err_res

        id_type = str(identity.get("identity_type") or "").upper()
        id_role = str(identity.get("role") or "").upper()
        id_school = str(identity.get("school_id") or "").strip()
        id_channel = str(identity.get("session_channel") or "STANDARD").upper()

        # Fail-closed anti-escalation & cross-school isolation check
        if (
            id_type != "LEGACY_STAFF"
            or id_channel != "STANDARD"
            or id_role != clean_role
            or id_school != clean_school
        ):
            self._revoke_raw_token_best_effort(base_url, access_token)
            err_res = {
                "ok": False,
                "status_code": 403,
                "data": None,
                "error": {
                    "code": "IDENTITY_MISMATCH_BLOCKED",
                    "message": "ERP identity mismatch (role or school scope) blocked.",
                },
            }
            session["erp_state"] = "DENIED"
            session["erp_last_error"] = err_res["error"]
            return err_res

        try:
            ttl = max(60, int(expires_in))
        except (TypeError, ValueError):
            ttl = 900

        session["erp_jwt"] = access_token.strip()
        session["erp_exp"] = time.time() + ttl
        session["erp_identity"] = scrub_sensitive_fields(identity)
        session["auth_source"] = "LEGACY_EXCHANGE"
        session["erp_state"] = "READY"
        session.pop("erp_last_error", None)
        # Ensure platform super-admin token cannot coexist on a school-scoped login
        self.clear_platform_session()
        return {
            "ok": True,
            "status_code": 200,
            "data": {"identity": session["erp_identity"], "expires_in": ttl},
            "error": None,
        }

    def login_cashier(self, *, username: str, password: str) -> dict[str, Any]:
        """Authenticate an ERP-native CASHIER account; strictly blocks non-CASHIER roles."""
        base_url, url_err = self.resolve_erp_base_url()
        if url_err:
            return url_err

        try:
            resp = self._raw_http(
                "POST",
                f"{base_url}/api/erp/auth/cashier/login",
                json_body={"username": username, "password": password},
                timeout=(DesktopConfig.ERP_CONNECT_TIMEOUT, DesktopConfig.ERP_READ_TIMEOUT),
            )
        except requests.RequestException as exc:
            return self._format_connection_error(
                exc,
                base_url=base_url,
                endpoint="/api/erp/auth/cashier/login",
                prefix="ERP authentication service unavailable",
            )

        parsed = self._parse_erp_response(resp)
        if not parsed["ok"] or not isinstance(parsed["data"], dict):
            return parsed

        payload = parsed["data"]
        access_token = payload.get("access_token")
        expires_in = payload.get("expires_in", 900)
        identity = payload.get("identity")
        if not isinstance(access_token, str) or not access_token.strip() or not isinstance(identity, dict):
            return {
                "ok": False,
                "status_code": 502,
                "data": None,
                "error": {
                    "code": "INVALID_CASHIER_AUTH_PAYLOAD",
                    "message": "Invalid cashier authentication payload from ERP service.",
                },
            }

        id_type = str(identity.get("identity_type") or "").upper()
        id_role = str(identity.get("role") or "").upper()
        id_school = str(identity.get("school_id") or "").strip()

        # STRICT CONTRACT GUARD: Do NOT route TRANSPORT_MANAGER or any non-CASHIER role through cashier login
        if id_type != "ERP_CASHIER" or id_role != "CASHIER" or not id_school:
            self._revoke_raw_token_best_effort(base_url, access_token)
            return {
                "ok": False,
                "status_code": 403,
                "data": None,
                "error": {
                    "code": "UNSUPPORTED_CASHIER_ROLE",
                    "message": "Only authorized CASHIER accounts may sign in via cashier authentication.",
                },
            }

        try:
            ttl = max(60, int(expires_in))
        except (TypeError, ValueError):
            ttl = 900

        session.clear()
        clean_ident = scrub_sensitive_fields(identity)
        session["erp_jwt"] = access_token.strip()
        session["erp_exp"] = time.time() + ttl
        session["erp_identity"] = clean_ident
        session["auth_source"] = "ERP_CASHIER"
        session["role"] = "CASHIER"
        session["school_id"] = id_school
        session["admin_user"] = {
            "id": clean_ident.get("user_id"),
            "username": clean_ident.get("user_code"),
            "full_name": clean_ident.get("full_name") or clean_ident.get("user_code") or "Cashier",
            "role": "CASHIER",
            "school_id": id_school,
        }
        session["erp_state"] = "READY"
        eff_access = self.fetch_effective_access(force=True)
        self.fetch_readiness(force=True)
        self.preload_central_cache(
            force=True,
            access=eff_access,
            async_stage1=True,
            background=not _is_requests_mocked("get"),
        )
        return {
            "ok": True,
            "status_code": 200,
            "data": {"identity": clean_ident, "expires_in": ttl},
            "error": None,
        }

    def login_platform_super_admin(
        self,
        *,
        username: str,
        password: str,
        preserve_legacy_super_admin: bool = True,
    ) -> dict[str, Any]:
        """Authenticate an isolated PLATFORM_SUPER_ADMIN token (school_id MUST be None)."""
        base_url, url_err = self.resolve_erp_base_url()
        if url_err:
            session["erp_platform_state"] = "UNAVAILABLE"
            return url_err

        try:
            resp = self._raw_http(
                "POST",
                f"{base_url}/api/erp/auth/super-admin/login",
                json_body={"username": username, "password": password},
                timeout=(DesktopConfig.ERP_CONNECT_TIMEOUT, DesktopConfig.ERP_SHORT_TIMEOUT + 3.0),
            )
        except requests.RequestException as exc:
            session["erp_platform_state"] = "UNAVAILABLE"
            return self._format_connection_error(
                exc,
                base_url=base_url,
                endpoint="/api/erp/auth/super-admin/login",
                prefix="ERP platform service unavailable",
            )

        parsed = self._parse_erp_response(resp)
        if not parsed["ok"] or not isinstance(parsed["data"], dict):
            session["erp_platform_state"] = "UNAUTHENTICATED"
            return parsed

        payload = parsed["data"]
        access_token = payload.get("access_token")
        expires_in = payload.get("expires_in", 900)
        identity = payload.get("identity")
        if not isinstance(access_token, str) or not access_token.strip() or not isinstance(identity, dict):
            session["erp_platform_state"] = "UNAVAILABLE"
            return {
                "ok": False,
                "status_code": 502,
                "data": None,
                "error": {
                    "code": "INVALID_PLATFORM_AUTH_PAYLOAD",
                    "message": "Invalid platform authentication payload from ERP service.",
                },
            }

        id_type = str(identity.get("identity_type") or "").upper()
        id_role = str(identity.get("role") or "").upper()
        id_school = identity.get("school_id")

        if id_type != "PLATFORM_SUPER_ADMIN" or id_role != "SUPER_ADMIN" or id_school is not None:
            self._revoke_raw_token_best_effort(base_url, access_token)
            return {
                "ok": False,
                "status_code": 403,
                "data": None,
                "error": {
                    "code": "PLATFORM_SCOPE_VIOLATION",
                    "message": "Platform Super Admin authentication returned an invalid scope.",
                },
            }

        try:
            ttl = max(60, int(expires_in))
        except (TypeError, ValueError):
            ttl = 900

        if not preserve_legacy_super_admin or str(session.get("role", "")).upper() != "SUPER_ADMIN":
            session.clear()
            session["role"] = "SUPER_ADMIN"
            session["school_id"] = None
            session["auth_source"] = "ERP_PLATFORM"
            session["admin_user"] = {
                "id": identity.get("user_id"),
                "username": identity.get("user_code"),
                "full_name": identity.get("full_name") or "Platform Super Admin",
                "role": "SUPER_ADMIN",
                "school_id": None,
            }

        # Always keep platform session strictly isolated from school-scoped ERP keys
        self.clear_school_erp_session()
        clean_ident = scrub_sensitive_fields(identity)
        session["erp_platform_jwt"] = access_token.strip()
        session["erp_platform_exp"] = time.time() + ttl
        session["erp_platform_identity"] = clean_ident
        session["erp_platform_state"] = "READY"
        return {
            "ok": True,
            "status_code": 200,
            "data": {"identity": clean_ident, "expires_in": ttl},
            "error": None,
        }

    @staticmethod
    def clear_school_erp_session() -> None:
        ident = session.get("erp_identity") if isinstance(session.get("erp_identity"), dict) else {}
        admin_user = session.get("admin_user") if isinstance(session.get("admin_user"), dict) else {}
        ERPCentralCache.clear_school_or_user(
            school_id=str(session.get("school_id") or ident.get("school_id") or ""),
            user_id=str(ident.get("user_id") or admin_user.get("id") or admin_user.get("username") or ""),
        )
        for key in (
            "erp_jwt",
            "erp_exp",
            "erp_identity",
            "erp_access",
            "erp_access_fetched_at",
            "erp_state",
            "erp_last_error",
        ):
            session.pop(key, None)

    @staticmethod
    def clear_platform_session() -> None:
        for key in (
            "erp_platform_jwt",
            "erp_platform_exp",
            "erp_platform_identity",
            "erp_platform_state",
        ):
            session.pop(key, None)

    def logout_platform_session(self) -> None:
        """Best-effort revoke ONLY the ERP Platform Super Admin token, preserving Attendance session."""
        base_url, url_err = self.resolve_erp_base_url()
        if not url_err and base_url:
            tok = session.get("erp_platform_jwt")
            if isinstance(tok, str) and tok.strip():
                self._revoke_raw_token_best_effort(base_url, tok.strip())
        self.clear_platform_session()

    def logout_erp_sessions(self) -> None:
        """Best-effort revoke active school or platform ERP tokens on logout."""
        base_url, url_err = self.resolve_erp_base_url()
        if not url_err and base_url:
            for tok_key in ("erp_jwt", "erp_platform_jwt"):
                tok = session.get(tok_key)
                if isinstance(tok, str) and tok.strip():
                    self._revoke_raw_token_best_effort(base_url, tok.strip())
        self.clear_school_erp_session()
        self.clear_platform_session()

    # ------------------------------------------------------------------
    # Authenticated Request Execution with Safe Token Renewal
    # ------------------------------------------------------------------

    def _ensure_valid_token(self, scope: str) -> tuple[str | None, dict[str, Any] | None]:
        now = time.time()
        if scope == "platform":
            if str(session.get("role", "")).upper() != "SUPER_ADMIN" or session.get("school_id") is not None:
                return None, {
                    "ok": False,
                    "status_code": 403,
                    "data": None,
                    "error": {
                        "code": "PLATFORM_ACCESS_DENIED",
                        "message": "Platform Super Admin scope is required.",
                    },
                }
            tok = session.get("erp_platform_jwt")
            exp = float(session.get("erp_platform_exp") or 0)
            if not tok:
                return None, {
                    "ok": False,
                    "status_code": 401,
                    "data": None,
                    "error": {
                        "code": "PLATFORM_AUTH_REQUIRED",
                        "message": "ERP Platform Super Admin sign-in is required.",
                    },
                }
            if exp and now >= exp:
                self.clear_platform_session()
                session["erp_platform_state"] = "EXPIRED"
                return None, {
                    "ok": False,
                    "status_code": 401,
                    "data": None,
                    "error": {
                        "code": "PLATFORM_SESSION_EXPIRED",
                        "message": "ERP Platform session expired (15-minute limit). Please sign in again.",
                    },
                }
            return str(tok), None

        # School scope
        role = str(session.get("role", "")).upper()
        school_id = session.get("school_id")
        if role == "SUPER_ADMIN" or not school_id:
            return None, {
                "ok": False,
                "status_code": 403,
                "data": None,
                "error": {
                    "code": "SCHOOL_SCOPE_REQUIRED",
                    "message": "School-scoped ERP session is required.",
                },
            }

        auth_source = session.get("auth_source")
        tok = session.get("erp_jwt")
        exp = float(session.get("erp_exp") or 0)

        needs_proactive_renew = (
            not tok
            or (exp and now >= (exp - DesktopConfig.ERP_TOKEN_RENEW_SKEW_SECONDS))
        )

        if needs_proactive_renew:
            if auth_source == "ERP_CASHIER":
                if not tok or (exp and now >= exp):
                    self.clear_school_erp_session()
                    return None, {
                        "ok": False,
                        "status_code": 401,
                        "data": None,
                        "error": {
                            "code": "CASHIER_SESSION_EXPIRED",
                            "message": "Cashier session expired. Please sign in again.",
                        },
                    }
                return str(tok), None

            legacy_jwt = session.get("admin_jwt")
            if legacy_jwt and role in LEGACY_EXCHANGEABLE_ROLES:
                ex_res = self.exchange_legacy_token(
                    legacy_token=str(legacy_jwt),
                    expected_role=role,
                    expected_school_id=str(school_id),
                )
                if ex_res["ok"]:
                    return str(session.get("erp_jwt")), None
                if tok and exp and now < exp:
                    return str(tok), None
                return None, ex_res

            return None, {
                "ok": False,
                "status_code": 401,
                "data": None,
                "error": {
                    "code": "ERP_SESSION_REQUIRED",
                    "message": "Active ERP session is not available. Please sign in again.",
                },
            }

        return str(tok), None

    def request(
        self,
        method: str,
        path: str,
        *,
        scope: str = "school",
        params: Mapping[str, Any] | None = None,
        json_body: Any = None,
        data: Mapping[str, Any] | None = None,
        files: Any = None,
        extra_headers: Mapping[str, str] | None = None,
        bulk: bool = False,
    ) -> dict[str, Any]:
        """Perform an authenticated JSON/multipart ERP API call with safe renewal."""
        clean_method = method.upper()
        clean_path = "/" + path.lstrip("/")
        if not clean_path.startswith("/api/erp/"):
            return {
                "ok": False,
                "status_code": 400,
                "data": None,
                "error": {"code": "INVALID_ERP_PATH", "message": "ERP path must start with /api/erp/."},
            }

        # Defense-in-depth: Desktop NEVER executes student attendance write operations
        if clean_path.startswith("/api/erp/student-attendance/mark") or clean_path.startswith(
            "/api/erp/student-attendance/correct"
        ):
            return {
                "ok": False,
                "status_code": 403,
                "data": None,
                "error": {
                    "code": "DESKTOP_STUDENT_ATTENDANCE_READ_ONLY",
                    "message": "Desktop Student Attendance is strictly read-only. Attendance marking is mobile-only.",
                },
            }

        base_url, url_err = self.resolve_erp_base_url()
        if url_err:
            return url_err

        token, auth_err = self._ensure_valid_token(scope)
        if auth_err or not token:
            return auth_err or {
                "ok": False,
                "status_code": 401,
                "data": None,
                "error": {"code": "AUTHENTICATION_REQUIRED", "message": "ERP authentication required."},
            }

        headers: dict[str, str] = {"Authorization": f"Bearer {token}"}
        if extra_headers:
            for k, v in extra_headers.items():
                if v is not None:
                    headers[str(k)] = str(v)

        read_timeout = DesktopConfig.ERP_BULK_READ_TIMEOUT if bulk else DesktopConfig.ERP_READ_TIMEOUT
        timeout = (DesktopConfig.ERP_CONNECT_TIMEOUT, read_timeout)

        try:
            resp = self._raw_http(
                clean_method,
                f"{base_url}{clean_path}",
                headers=headers,
                params=params,
                json_body=json_body,
                data=data,
                files=files,
                timeout=timeout,
            )
        except requests.RequestException as exc:
            return self._format_connection_error(
                exc,
                base_url=base_url,
                endpoint=clean_path,
                prefix="ERP backend is currently unreachable",
            )

        parsed = self._parse_erp_response(resp)

        # Reactive 401 handling
        if parsed["status_code"] == 401:
            if scope == "platform":
                self.clear_platform_session()
                session["erp_platform_state"] = "EXPIRED"
                return parsed

            role = str(session.get("role", "")).upper()
            school_id = session.get("school_id")
            legacy_jwt = session.get("admin_jwt")
            if session.get("auth_source") == "ERP_CASHIER" or not legacy_jwt:
                self.clear_school_erp_session()
                return parsed

            # Attempt single legacy token re-exchange
            ex_res = self.exchange_legacy_token(
                legacy_token=str(legacy_jwt),
                expected_role=role,
                expected_school_id=str(school_id),
            )
            if not ex_res["ok"]:
                self.clear_school_erp_session()
                return parsed

            if clean_method not in SAFE_RETRY_METHODS:
                # Never duplicate write mutations on reactive auth retry
                return {
                    "ok": False,
                    "status_code": 409,
                    "data": None,
                    "error": {
                        "code": "AUTH_RENEWED_PLEASE_RETRY",
                        "message": "Your ERP session token expired and was renewed safely. Please review and submit again to avoid duplicate changes.",
                    },
                }

            headers["Authorization"] = f"Bearer {session['erp_jwt']}"
            try:
                retry_resp = self._raw_http(
                    clean_method,
                    f"{base_url}{clean_path}",
                    headers=headers,
                    params=params,
                    json_body=json_body,
                    data=data,
                    files=files,
                    timeout=timeout,
                )
                parsed = self._parse_erp_response(retry_resp)
            except requests.RequestException as exc:
                return self._format_connection_error(
                    exc,
                    base_url=base_url,
                    endpoint=clean_path,
                    prefix="ERP backend became unreachable during retry",
                )

        if not parsed["ok"] and isinstance(parsed.get("error"), dict):
            parsed["error"].setdefault("endpoint", clean_path)

        if parsed["status_code"] == 403 and scope == "school":
            err_code = str((parsed.get("error") or {}).get("code") or "")
            if "SUBSCRIPTION" in err_code or "MODULE" in err_code or "ENTITLEMENT" in err_code:
                session.pop("erp_access_fetched_at", None)

        if parsed.get("data") is not None:
            parsed["data"] = scrub_sensitive_fields(parsed["data"])
        return parsed

    def download_binary(
        self,
        path: str,
        *,
        scope: str = "school",
        params: Mapping[str, Any] | None = None,
    ) -> tuple[bytes | None, str | None, str | None, dict[str, Any] | None]:
        """Download an authenticated binary asset (logo/signature/stamp/document/template) safely."""
        clean_path = "/" + path.lstrip("/")
        base_url, url_err = self.resolve_erp_base_url()
        if url_err:
            return None, None, None, url_err

        token, auth_err = self._ensure_valid_token(scope)
        if auth_err or not token:
            return None, None, None, auth_err

        headers = {"Authorization": f"Bearer {token}"}
        try:
            resp = self._raw_http(
                "GET",
                f"{base_url}{clean_path}",
                headers=headers,
                params=params,
                timeout=(DesktopConfig.ERP_CONNECT_TIMEOUT, DesktopConfig.ERP_READ_TIMEOUT),
            )
        except requests.RequestException as exc:
            return None, None, None, self._format_connection_error(
                exc,
                base_url=base_url,
                endpoint=clean_path,
                prefix="ERP file service is unreachable",
            )

        if resp.status_code == 401 and scope == "school" and session.get("admin_jwt"):
            ex = self.exchange_legacy_token(
                legacy_token=str(session["admin_jwt"]),
                expected_role=str(session.get("role", "")),
                expected_school_id=str(session.get("school_id", "")),
            )
            if ex["ok"]:
                headers["Authorization"] = f"Bearer {session['erp_jwt']}"
                try:
                    resp = self._raw_http(
                        "GET",
                        f"{base_url}{clean_path}",
                        headers=headers,
                        params=params,
                        timeout=(DesktopConfig.ERP_CONNECT_TIMEOUT, DesktopConfig.ERP_READ_TIMEOUT),
                    )
                except requests.RequestException as exc:
                    return None, None, None, self._format_connection_error(
                        exc,
                        base_url=base_url,
                        endpoint=clean_path,
                        prefix="ERP file service became unreachable during retry",
                    )

        if resp.status_code != 200:
            return None, None, None, self._parse_erp_response(resp)

        content_type = resp.headers.get("Content-Type", "application/octet-stream")
        disp = resp.headers.get("Content-Disposition", "")
        return resp.content, content_type, disp, None


erp_client = ERPApiClient()


def build_erp_navigation_context() -> dict[str, Any]:
    """Compute server-validated role and entitlement navigation flags for templates."""
    role = str(session.get("role") or "").upper()
    is_super_admin = role == "SUPER_ADMIN"
    is_cashier = role == "CASHIER"
    is_qr_kiosk = role in ("QR_OPERATOR", "QR_STAFF")
    has_legacy_session = bool(session.get("admin_jwt"))
    has_school_erp_session = bool(session.get("erp_jwt")) and bool(session.get("school_id"))
    has_platform_erp_session = bool(session.get("erp_platform_jwt")) and is_super_admin

    erp_access = session.get("erp_access") if isinstance(session.get("erp_access"), dict) else {}
    subs = erp_access.get("subscriptions") if isinstance(erp_access.get("subscriptions"), dict) else {}
    erp_sub = subs.get("ERP") if isinstance(subs.get("ERP"), dict) else {}
    modules_map = erp_access.get("modules") if isinstance(erp_access.get("modules"), dict) else {}

    erp_subscription_valid = bool(erp_sub.get("is_valid", False))
    erp_grace_read_only = (
        erp_sub.get("effective_status") == "GRACE"
        and erp_sub.get("grace_policy") == "READ_ONLY"
    )

    role_perms = ROLE_DESKTOP_PERMISSIONS.get(role, frozenset())

    def mod_enabled(mod_key: str) -> bool:
        info = modules_map.get(mod_key)
        if not isinstance(info, dict):
            return False
        if info.get("subscription_scope") == "SHARED":
            dom = info.get("domain_availability")
            if isinstance(dom, dict):
                return bool(dom.get("ERP", False))
        return bool(info.get("effective_enabled", False))

    show_erp_school_nav = has_school_erp_session and erp_subscription_valid and not is_qr_kiosk

    can_erp_settings = (
        show_erp_school_nav
        and "school:settings:read" in role_perms
        and mod_enabled("SCHOOL")
    )
    can_mobile_devices = (
        show_erp_school_nav
        and "attendance:mobile_devices:manage" in role_perms
        and mod_enabled("STUDENT_ATTENDANCE")
    )
    can_cashier_admin = (
        show_erp_school_nav
        and "school:cashiers:read" in role_perms
        and mod_enabled("STAFF")
    )
    can_my_subscription = has_school_erp_session and role == "TEACHER_ADMIN"

    active_nav_items: list[dict[str, Any]] = []
    if show_erp_school_nav:
        for slug, meta in ACTIVE_ERP_WORKSPACES.items():
            if not any(p in role_perms for p in meta["required_any_perm"]):
                continue
            if not any(mod_enabled(mk) for mk in meta["module_keys"]):
                continue
            active_nav_items.append(
                {
                    "slug": slug,
                    "label": meta["nav_label"],
                    "title": meta["title"],
                    "read_only": meta["read_only"],
                    "href": meta["href"],
                }
            )

    pending_nav_items: list[dict[str, Any]] = []
    if show_erp_school_nav:
        for slug, meta in PENDING_ERP_MODULES.items():
            if not any(p in role_perms for p in meta["required_any_perm"]):
                continue
            if not any(mod_enabled(mk) for mk in meta["module_keys"]):
                continue
            pending_nav_items.append(
                {
                    "slug": slug,
                    "label": meta["nav_label"],
                    "title": meta["title"],
                    "target_step": meta["target_step"],
                    "read_only": meta["read_only"],
                    "href": f"/erp/pending/{slug}",
                }
            )

    readiness = session.get("erp_readiness") if isinstance(session.get("erp_readiness"), dict) else {}

    csrf_token = session.get("_desktop_csrf_token")
    if (has_legacy_session or has_school_erp_session or has_platform_erp_session) and not csrf_token:
        csrf_token = secrets.token_urlsafe(32)
        session["_desktop_csrf_token"] = csrf_token

    return {
        "current_role": role,
        "desktop_csrf_token": csrf_token or "",
        "is_super_admin": is_super_admin,
        "is_cashier": is_cashier,
        "is_qr_kiosk": is_qr_kiosk,
        "has_legacy_session": has_legacy_session,
        "has_school_erp_session": has_school_erp_session,
        "has_platform_erp_session": has_platform_erp_session,
        "erp_platform_identity": scrub_sensitive_fields(session.get("erp_platform_identity")) if has_platform_erp_session else None,
        "erp_state": session.get("erp_state", "UNAVAILABLE"),
        "erp_subscription_valid": erp_subscription_valid,
        "erp_subscription": erp_sub,
        "erp_grace_read_only": erp_grace_read_only,
        "show_erp_school_nav": show_erp_school_nav,
        "can_erp_settings": can_erp_settings,
        "can_mobile_devices": can_mobile_devices,
        "can_cashier_admin": can_cashier_admin,
        "can_my_subscription": can_my_subscription,
        "erp_access_verified": bool(session.get("erp_access_verified", True)),
        "erp_access_last_verified_server_utc": session.get("erp_access_last_verified_server_utc"),
        "erp_active_nav_items": active_nav_items,
        "erp_pending_nav_items": pending_nav_items,
        "erp_readiness": readiness,
    }
