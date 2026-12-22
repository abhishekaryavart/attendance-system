"""Modular Desktop ERP Blueprint: Core Views & Authenticated Local Proxy Endpoints.

Covers Step 13A.2 Core Foundation:
- ERP Workspace landing (/erp/workspace) for ERP-native CASHIER & desktop TEACHER sessions
- ERP School Settings, Branding, Assets & Cashier Accounts (/erp/settings)
- Mobile Device Approval & Revocation (/erp/mobile-devices, gated by Migration 021 readiness)
- Platform Super Admin ERP Console (/erp/platform, strictly isolated from school scope)
- Honest Pending Module Status views (/erp/pending/<slug>, zero misleading functional forms)
- Defense-in-depth read-only Student Attendance enforcement (no desktop mark/correct routes)
"""

from __future__ import annotations

import hmac
import uuid
from typing import Any
from urllib.parse import urlparse

import requests
from flask import (
    Blueprint,
    abort,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from desktop_app.config import DesktopConfig
from desktop_app.erp_cache import ERPCentralCache, MANUAL_PAYMENT_MODES
from desktop_app.erp_client import (
    ACTIVE_ERP_WORKSPACES,
    PENDING_ERP_MODULES,
    ROLE_DESKTOP_PERMISSIONS,
    build_erp_navigation_context,
    erp_client,
    sanitize_client_error_message,
    scrub_sensitive_fields,
)
from desktop_app.image_utils import optimize_branding_image, optimize_student_photo
from desktop_app.receipt_share_helper import (
    detect_share_capabilities,
    normalize_phone_number,
    prepare_and_launch_share,
)

desktop_erp_bp = Blueprint("desktop_erp", __name__)

_ALLOWED_SIGNATORY_TYPES = frozenset(
    {
        "principal-signature",
        "authorized-signature",
        "school-stamp",
    }
)


def _check_loopback_origin() -> bool:
    remote_ip = request.remote_addr
    if remote_ip not in ("127.0.0.1", "::1", "localhost"):
        return False

    allowed_hosts = ("127.0.0.1", "localhost")
    for hdr in ("Origin", "Referer"):
        val = request.headers.get(hdr)
        if val is None:
            continue
        if not val.strip():
            return False
        try:
            parsed = urlparse(val)
            if parsed.scheme not in ("http", "https") or parsed.hostname not in allowed_hosts:
                return False
            effective_port = parsed.port
            if effective_port is None:
                effective_port = 443 if parsed.scheme == "https" else 80
            if effective_port != 5050:
                return False
        except Exception:
            return False
    return True


def _verify_desktop_csrf() -> bool:
    expected = session.get("_desktop_csrf_token")
    if not isinstance(expected, str) or not expected:
        return False
    presented = (
        request.headers.get("X-CSRF-Token")
        or (request.form.get("_csrf_token") if request.form else None)
        or ""
    ).strip()
    if not presented:
        return False
    return hmac.compare_digest(expected, presented)


def _enforce_write_csrf():
    if not _check_loopback_origin():
        return _json_proxy_response(
            {
                "ok": False,
                "status_code": 403,
                "error": {"code": "LOOPBACK_ORIGIN_REQUIRED", "message": "Local desktop origin required."},
            }
        )
    if not _verify_desktop_csrf():
        return _json_proxy_response(
            {
                "ok": False,
                "status_code": 403,
                "error": {"code": "CSRF_VALIDATION_FAILED", "message": "Invalid or missing desktop CSRF token."},
            }
        )
    return None


def _json_proxy_response(res: dict[str, Any]):
    status = int(res.get("status_code") or (200 if res.get("ok") else 500))
    if res.get("ok"):
        payload = {
            "success": True,
            "data": scrub_sensitive_fields(res.get("data")),
            "message": res.get("message") or "OK",
        }
    else:
        err = dict(res.get("error") or {"code": f"HTTP_{status}", "message": "Request failed."})
        err["message"] = sanitize_client_error_message(err.get("message"), "Request failed.")
        payload = {
            "success": False,
            "error": scrub_sensitive_fields(err),
        }
    resp = make_response(jsonify(payload), status)
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


def _no_store_html(html: str, status: int = 200):
    resp = make_response(html, status)
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


def _require_school_role(allowed_roles: tuple[str, ...]):
    if not (session.get("admin_jwt") or session.get("erp_jwt")):
        if session.get("erp_platform_jwt") and str(session.get("role", "")).upper() == "SUPER_ADMIN":
            return abort(403)
        return redirect(url_for("login"))

    role = str(session.get("role") or "").upper()
    if role == "SUPER_ADMIN" or not session.get("school_id"):
        return abort(403)
    if role not in allowed_roles:
        return abort(403)
    return None


def _require_school_api_role(allowed_roles: tuple[str, ...]):
    if not (session.get("admin_jwt") or session.get("erp_jwt")):
        if session.get("erp_platform_jwt"):
            return _json_proxy_response(
                {
                    "ok": False,
                    "status_code": 403,
                    "error": {"code": "SCHOOL_SCOPE_REQUIRED", "message": "School-scoped session required."},
                }
            )
        return _json_proxy_response(
            {
                "ok": False,
                "status_code": 401,
                "error": {"code": "AUTHENTICATION_REQUIRED", "message": "Please sign in first."},
            }
        )
    role = str(session.get("role") or "").upper()
    if role == "SUPER_ADMIN" or not session.get("school_id") or role not in allowed_roles:
        return _json_proxy_response(
            {
                "ok": False,
                "status_code": 403,
                "error": {"code": "INSUFFICIENT_PERMISSION", "message": "Unauthorized role for this operation."},
            }
        )
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        csrf_err = _enforce_write_csrf()
        if csrf_err is not None:
            return csrf_err
    return None


def _require_platform_api():
    if not (session.get("admin_jwt") or session.get("erp_platform_jwt")):
        if session.get("erp_jwt"):
            return _json_proxy_response(
                {
                    "ok": False,
                    "status_code": 403,
                    "error": {"code": "PLATFORM_ACCESS_DENIED", "message": "Platform Super Admin scope required."},
                }
            )
        return _json_proxy_response(
            {
                "ok": False,
                "status_code": 401,
                "error": {"code": "AUTHENTICATION_REQUIRED", "message": "Please sign in first."},
            }
        )
    role = str(session.get("role") or "").upper()
    if role != "SUPER_ADMIN" or session.get("school_id") is not None:
        return _json_proxy_response(
            {
                "ok": False,
                "status_code": 403,
                "error": {"code": "PLATFORM_ACCESS_DENIED", "message": "Platform Super Admin scope required."},
            }
        )
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        csrf_err = _enforce_write_csrf()
        if csrf_err is not None:
            return csrf_err
    return None


# ==============================================================================
# 1. Defense-in-Depth Block on Desktop Student Attendance Writes
# ==============================================================================


@desktop_erp_bp.route("/api/desktop/erp/student-attendance/mark", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
@desktop_erp_bp.route("/api/desktop/erp/student-attendance/correct", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
def block_desktop_student_attendance_writes():
    return _json_proxy_response(
        {
            "ok": False,
            "status_code": 403,
            "error": {
                "code": "DESKTOP_STUDENT_ATTENDANCE_READ_ONLY",
                "message": "Desktop Student Attendance is strictly read-only. Attendance marking and corrections are mobile-only.",
            },
        }
    )


# ==============================================================================
# 2. ERP Workspace & Honest Pending Module Views
# ==============================================================================


@desktop_erp_bp.route("/erp/workspace")
def erp_workspace():
    guard = _require_school_role(("TEACHER_ADMIN", "TEACHER", "CASHIER"))
    if guard is not None:
        return guard

    erp_client.fetch_effective_access()
    readiness = erp_client.fetch_readiness()
    identity = session.get("erp_identity") or session.get("admin_user") or {}
    return _no_store_html(
        render_template(
            "erp_workspace.html",
            user=session.get("admin_user"),
            erp_identity=scrub_sensitive_fields(identity),
            readiness=readiness,
        )
    )


@desktop_erp_bp.route("/api/desktop/erp/effective-access/refresh", methods=["POST"])
def refresh_desktop_effective_access():
    guard = _require_school_api_role(("TEACHER_ADMIN", "TEACHER", "CASHIER"))
    if guard is not None:
        return guard
    csrf_err = _enforce_write_csrf()
    if csrf_err is not None:
        return csrf_err
    erp_client.invalidate_access_cache()
    access = erp_client.fetch_effective_access(force=True)
    if access:
        erp_client.preload_central_cache(force=True, access=access)
    nav_ctx = build_erp_navigation_context()
    return _json_proxy_response(
        {
            "ok": bool(access),
            "status_code": 200 if access else 503,
            "data": {
                "effective_access": access,
                "erp_subscription_valid": nav_ctx["erp_subscription_valid"],
                "active_module_count": len(nav_ctx["erp_active_nav_items"]),
                "cache_status": ERPCentralCache.get_status(erp_client.get_cache_scope()),
            },
            "message": "ERP modules and permissions refreshed.",
            "error": None
            if access
            else {"code": "ERP_ACCESS_UNAVAILABLE", "message": "Unable to refresh ERP access rights right now."},
        }
    )


@desktop_erp_bp.route("/api/desktop/erp/reconnect", methods=["POST"])
def reconnect_desktop_erp():
    guard = _require_school_api_role(("TEACHER_ADMIN", "TEACHER", "CASHIER"))
    if guard is not None:
        return guard
    csrf_err = _enforce_write_csrf()
    if csrf_err is not None:
        return csrf_err
    res = erp_client.reconnect_school_erp()
    nav_ctx = build_erp_navigation_context()
    data = dict(res.get("data") or {})
    data["erp_state"] = nav_ctx["erp_state"]
    data["erp_subscription_valid"] = nav_ctx["erp_subscription_valid"]
    data["active_module_count"] = len(nav_ctx["erp_active_nav_items"])
    data["cache_status"] = ERPCentralCache.get_status(erp_client.get_cache_scope())
    return _json_proxy_response(
        {
            "ok": bool(res.get("ok")),
            "status_code": int(res.get("status_code") or (200 if res.get("ok") else 503)),
            "data": data,
            "message": "ERP connection restored." if res.get("ok") else None,
            "error": res.get("error"),
        }
    )


@desktop_erp_bp.route("/api/desktop/erp/cache/status", methods=["GET"])
def proxy_erp_cache_status():
    guard = _require_school_api_role(("TEACHER_ADMIN", "TEACHER", "CASHIER"))
    if guard is not None:
        return guard
    scope = erp_client.get_cache_scope()
    return _json_proxy_response(
        {
            "ok": True,
            "status_code": 200,
            "data": {"cache_status": ERPCentralCache.get_status(scope)},
            "error": None,
        }
    )


@desktop_erp_bp.route("/api/desktop/erp/cache/master", methods=["GET"])
def proxy_erp_cache_master():
    guard = _require_school_api_role(("TEACHER_ADMIN", "TEACHER", "CASHIER"))
    if guard is not None:
        return guard
    scope = erp_client.get_cache_scope()
    if not ERPCentralCache.is_stage1_fresh(scope):
        erp_client.preload_central_cache(force=False, async_stage1=False)
    return _json_proxy_response(
        {
            "ok": True,
            "status_code": 200,
            "data": ERPCentralCache.get_master_bundle(scope),
            "error": None,
        }
    )


@desktop_erp_bp.route("/api/desktop/erp/cache/refresh", methods=["POST"])
def proxy_erp_cache_refresh():
    guard = _require_school_api_role(("TEACHER_ADMIN", "TEACHER", "CASHIER"))
    if guard is not None:
        return guard
    csrf_err = _enforce_write_csrf()
    if csrf_err is not None:
        return csrf_err
    scope = erp_client.get_cache_scope()
    if scope is not None:
        ERPCentralCache.invalidate(scope, categories=("all",))
    status = erp_client.preload_central_cache(force=True)
    return _json_proxy_response(
        {
            "ok": True,
            "status_code": 200,
            "data": {
                "cache_status": status,
                "master": ERPCentralCache.get_master_bundle(scope),
            },
            "message": "Central ERP desktop cache refreshed.",
            "error": None,
        }
    )


@desktop_erp_bp.route("/api/desktop/erp/cache/search", methods=["GET"])
def proxy_erp_cache_search():
    guard = _require_school_api_role(("TEACHER_ADMIN", "TEACHER", "CASHIER"))
    if guard is not None:
        return guard
    scope = erp_client.get_cache_scope()
    use_api_only = (request.args.get("source") or "").strip().lower() == "api"
    if not use_api_only and not ERPCentralCache.is_stage2_fresh(scope):
        erp_client.preload_central_cache(force=False)
    result = ERPCentralCache.search_students_and_guardians(
        None if use_api_only else scope,
        query=request.args.get("q") or request.args.get("search") or "",
        academic_year_id=request.args.get("academic_year_id") or "",
        class_id=request.args.get("class_id") or "",
        section_id=request.args.get("section_id") or "",
        roll_no=request.args.get("roll_no") or "",
        status=request.args.get("status") or "",
        limit=int(request.args.get("limit") or 40) if str(request.args.get("limit") or "").isdigit() else 40,
        erp_client=erp_client,
        allow_api_fallback=True,
    )
    return _json_proxy_response(
        {
            "ok": True,
            "status_code": 200,
            "data": result,
            "error": None,
        }
    )


@desktop_erp_bp.route("/erp/pending/<module_slug>")
def erp_pending_module(module_slug: str):
    guard = _require_school_role(("TEACHER_ADMIN", "TEACHER", "CASHIER"))
    if guard is not None:
        return guard

    meta = PENDING_ERP_MODULES.get(module_slug)
    active_meta = ACTIVE_ERP_WORKSPACES.get(module_slug)
    if meta is None and active_meta is None:
        return abort(404)

    role = str(session.get("role") or "").upper()
    role_perms = ROLE_DESKTOP_PERMISSIONS.get(role, frozenset())
    target_meta = meta or active_meta
    if not any(p in role_perms for p in target_meta["required_any_perm"]):
        return abort(403)

    if active_meta is not None:
        return redirect(active_meta["href"])

    access = erp_client.fetch_effective_access() or {}
    readiness = erp_client.fetch_readiness()
    modules_map = access.get("modules") if isinstance(access.get("modules"), dict) else {}
    module_statuses = [
        modules_map.get(mk) or {"module_key": mk, "effective_enabled": False, "blocked_reason": "UNKNOWN"}
        for mk in meta["module_keys"]
    ]

    return _no_store_html(
        render_template(
            "erp_pending_module.html",
            user=session.get("admin_user"),
            module_meta=meta,
            module_statuses=module_statuses,
            readiness=readiness,
        )
    )


# ==============================================================================
# 3. ERP School Settings, Branding, Signatories & Cashier Accounts
# ==============================================================================


@desktop_erp_bp.route("/erp/settings")
def erp_school_settings():
    guard = _require_school_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard

    erp_client.fetch_effective_access()
    readiness = erp_client.fetch_readiness()
    nav_ctx = build_erp_navigation_context()

    settings_data = None
    branding_data = None
    cashiers_list: list[dict[str, Any]] = []
    page_error = None

    set_res = erp_client.request("GET", "/api/erp/school/settings", scope="school")
    if set_res["ok"] and isinstance(set_res.get("data"), dict):
        settings_data = set_res["data"].get("settings")
    else:
        page_error = set_res.get("error") or {"code": "SETTINGS_UNAVAILABLE", "message": "Unable to load ERP school settings."}

    br_res = erp_client.request("GET", "/api/erp/school/settings/report-branding", scope="school")
    if br_res["ok"] and isinstance(br_res.get("data"), dict):
        branding_data = br_res["data"].get("report_branding")

    if nav_ctx.get("can_cashier_admin"):
        c_res = erp_client.request("GET", "/api/erp/school/cashiers", scope="school")
        if c_res["ok"] and isinstance(c_res.get("data"), dict):
            cashiers_list = c_res["data"].get("cashiers") or []

    migration_020_ready = bool(
        readiness.get("ready")
        and readiness.get("migration_020_applied")
        and isinstance(branding_data, dict)
        and "show_website" in branding_data
    )

    return _no_store_html(
        render_template(
            "erp_settings.html",
            user=session.get("admin_user"),
            school_settings=settings_data,
            report_branding=branding_data,
            cashiers=cashiers_list,
            readiness=readiness,
            migration_020_ready=migration_020_ready,
            page_error=page_error,
        )
    )


@desktop_erp_bp.route("/api/desktop/erp/readiness", methods=["GET"])
def proxy_erp_readiness():
    if not (session.get("admin_jwt") or session.get("erp_jwt") or session.get("erp_platform_jwt")):
        return _json_proxy_response(
            {
                "ok": False,
                "status_code": 401,
                "error": {"code": "AUTHENTICATION_REQUIRED", "message": "Authentication required."},
            }
        )
    force = request.args.get("refresh") == "1"
    state = erp_client.fetch_readiness(force=force)
    return _json_proxy_response({"ok": True, "status_code": 200, "data": state})


@desktop_erp_bp.route("/api/desktop/erp/school/settings", methods=["GET", "PATCH"])
def proxy_erp_school_settings():
    guard = _require_school_api_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard

    if request.method == "GET":
        return _json_proxy_response(erp_client.request("GET", "/api/erp/school/settings", scope="school"))

    payload = request.get_json(silent=True) or {}
    return _json_proxy_response(
        erp_client.request("PATCH", "/api/erp/school/settings", scope="school", json_body=payload)
    )


def _build_subscription_fallback_payload(
    *,
    cached_access: dict[str, Any] | None,
    verification_status: str,
    verification_message: str,
) -> dict[str, Any]:
    """Assemble sanitized fallback snapshot without fabricating timing or plan fields."""
    access = cached_access if isinstance(cached_access, dict) else {}
    school_raw = access.get("school") if isinstance(access.get("school"), dict) else {}
    admin_user = session.get("admin_user") if isinstance(session.get("admin_user"), dict) else {}
    erp_ident = session.get("erp_identity") if isinstance(session.get("erp_identity"), dict) else {}

    school_name = (
        school_raw.get("school_name")
        or school_raw.get("name")
        or session.get("school_name")
        or erp_ident.get("school_name")
        or admin_user.get("school_name")
        or ""
    )
    school_code = (
        school_raw.get("school_code")
        or school_raw.get("code")
        or session.get("school_code")
        or erp_ident.get("school_code")
        or admin_user.get("school_code")
        or ""
    )

    if not school_name or not school_code:
        # Attempt read-only authorized school settings lookup when endpoint unavailable on older staging backend.
        set_res = erp_client.request("GET", "/api/erp/school/settings", scope="school")
        if set_res.get("ok") and isinstance(set_res.get("data"), dict):
            settings_obj = set_res["data"].get("settings") if isinstance(set_res["data"].get("settings"), dict) else set_res["data"]
            school_name = school_name or settings_obj.get("school_name") or settings_obj.get("name") or ""
            school_code = school_code or settings_obj.get("school_code") or settings_obj.get("code") or ""

    subs_in = access.get("subscriptions") if isinstance(access.get("subscriptions"), dict) else {}
    subs_out: dict[str, Any] = {}
    for scope_key in ("ERP", "ATTENDANCE"):
        raw_sub = subs_in.get(scope_key)
        if not isinstance(raw_sub, dict):
            continue
        sub_copy = dict(raw_sub)
        eff_st = str(sub_copy.get("effective_status") or sub_copy.get("status") or "").upper()
        has_sub_record = bool(
            sub_copy.get("subscription_id")
            or sub_copy.get("id")
            or sub_copy.get("plan_code")
            or sub_copy.get("plan_name")
            or sub_copy.get("is_valid")
        )
        sub_copy["has_record"] = has_sub_record
        sub_copy["last_known_active"] = bool(sub_copy.get("is_valid")) or eff_st in ("ACTIVE", "TRIAL", "GRACE")
        subs_out[scope_key] = sub_copy

    return {
        "read_only": True,
        "verification_status": verification_status,
        "verification_message": verification_message,
        "last_verified_server_utc": session.get("erp_access_last_verified_server_utc")
        or access.get("server_time_utc"),
        "server_time_utc": access.get("server_time_utc"),
        "server_time_local": access.get("server_time_local"),
        "school_timezone": access.get("school_timezone") or "Asia/Kolkata",
        "school": {
            "name": str(school_name or "").strip(),
            "code": str(school_code or "").strip(),
        },
        "subscriptions": subs_out,
        "modules": access.get("modules") or {},
        "features": access.get("features") or {},
    }


def _sanitize_live_subscription_payload(raw_data: dict[str, Any]) -> dict[str, Any]:
    """Ensure verified subscription payload carries school name/code and hides internal UUID from UI."""
    payload = dict(raw_data)
    school_raw = payload.get("school") if isinstance(payload.get("school"), dict) else {}
    admin_user = session.get("admin_user") if isinstance(session.get("admin_user"), dict) else {}
    payload["school"] = {
        "name": str(
            school_raw.get("school_name")
            or school_raw.get("name")
            or admin_user.get("school_name")
            or ""
        ).strip(),
        "code": str(
            school_raw.get("school_code")
            or school_raw.get("code")
            or admin_user.get("school_code")
            or ""
        ).strip(),
    }
    payload.setdefault("verification_status", "VERIFIED")
    return payload


@desktop_erp_bp.route("/erp/my-subscription", methods=["GET"])
def my_subscription_page():
    """Teacher Admin read-only My Subscription page and Activation Certificate view."""
    guard = _require_school_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard

    res = erp_client.request("GET", "/api/erp/school/subscription", scope="school")
    readiness = erp_client.fetch_readiness()
    sub_payload: dict[str, Any] = {}
    verification_status = "VERIFIED"
    page_error: str | None = None

    if res["ok"] and isinstance(res.get("data"), dict):
        sub_payload = _sanitize_live_subscription_payload(res["data"])
        verification_status = str(sub_payload.get("verification_status") or "VERIFIED")
        session["erp_access_verified"] = True
        if sub_payload.get("server_time_utc"):
            session["erp_access_last_verified_server_utc"] = sub_payload.get("server_time_utc")
    else:
        status_code = int(res.get("status_code") or 0)
        page_error = "Subscription verification is temporarily unavailable."
        if status_code == 404:
            verification_status = "ENDPOINT_UNAVAILABLE"
            cached_access = erp_client.fetch_effective_access() or session.get("erp_access")
        else:
            verification_status = "UNVERIFIED_OFFLINE"
            session["erp_access_verified"] = False
            cached_access = session.get("erp_access")

        sub_payload = _build_subscription_fallback_payload(
            cached_access=cached_access if isinstance(cached_access, dict) else None,
            verification_status=verification_status,
            verification_message=page_error,
        )

    return _no_store_html(
        render_template(
            "erp_my_subscription.html",
            user=session.get("admin_user"),
            subscription_data=sub_payload,
            verification_status=verification_status,
            readiness=readiness,
            page_error=page_error,
        )
    )


@desktop_erp_bp.route("/api/desktop/erp/school/subscription", methods=["GET"])
def proxy_erp_school_subscription():
    guard = _require_school_api_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard
    res = erp_client.request("GET", "/api/erp/school/subscription", scope="school")
    if res["ok"] and isinstance(res.get("data"), dict):
        sanitized = _sanitize_live_subscription_payload(res["data"])
        session["erp_access_verified"] = True
        if sanitized.get("server_time_utc"):
            session["erp_access_last_verified_server_utc"] = sanitized.get("server_time_utc")
        return _json_proxy_response({"ok": True, "status_code": 200, "data": sanitized, "message": res.get("message")})

    if int(res.get("status_code") or 0) == 404:
        cached_access = erp_client.fetch_effective_access() or session.get("erp_access")
        fallback = _build_subscription_fallback_payload(
            cached_access=cached_access if isinstance(cached_access, dict) else None,
            verification_status="ENDPOINT_UNAVAILABLE",
            verification_message="Subscription verification is temporarily unavailable.",
        )
        return _json_proxy_response(
            {
                "ok": True,
                "status_code": 200,
                "data": fallback,
                "message": "Subscription verification is temporarily unavailable.",
            }
        )

    if res.get("status_code") not in (401, 403):
        session["erp_access_verified"] = False
        return _json_proxy_response(
            {
                "ok": False,
                "status_code": res.get("status_code") or 503,
                "error": {
                    "code": (res.get("error") or {}).get("code") or "VERIFICATION_UNAVAILABLE",
                    "message": "Subscription verification is temporarily unavailable.",
                },
            }
        )
    return _json_proxy_response(res)


@desktop_erp_bp.route("/api/desktop/erp/school/settings/reset-legacy", methods=["POST"])
def proxy_erp_reset_legacy_settings():
    guard = _require_school_api_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard

    payload = request.get_json(silent=True) or {}
    return _json_proxy_response(
        erp_client.request("POST", "/api/erp/school/settings/reset-legacy", scope="school", json_body=payload)
    )


@desktop_erp_bp.route("/api/desktop/erp/school/settings/report-branding", methods=["GET", "PATCH"])
def proxy_erp_report_branding():
    guard = _require_school_api_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard

    if request.method == "GET":
        return _json_proxy_response(
            erp_client.request("GET", "/api/erp/school/settings/report-branding", scope="school")
        )

    raw_payload = request.get_json(silent=True)
    if not isinstance(raw_payload, dict):
        return _json_proxy_response(
            {
                "ok": False,
                "status_code": 400,
                "error": {"code": "VALIDATION_ERROR", "message": "JSON object payload is required."},
            }
        )

    # Guard against sending staged Migration 020 fields before schema activation
    readiness = erp_client.fetch_readiness()
    if "show_website" in raw_payload and not (readiness.get("ready") and readiness.get("migration_020_applied")):
        return _json_proxy_response(
            {
                "ok": False,
                "status_code": 409,
                "error": {
                    "code": "MIGRATION_020_NOT_ACTIVATED",
                    "message": "Website visibility preference (show_website) requires staged Migration 020 activation.",
                },
            }
        )

    return _json_proxy_response(
        erp_client.request("PATCH", "/api/erp/school/settings/report-branding", scope="school", json_body=raw_payload)
    )


@desktop_erp_bp.route("/api/desktop/erp/school/settings/logo", methods=["POST", "DELETE"])
def proxy_erp_school_logo():
    guard = _require_school_api_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard

    if request.method == "DELETE":
        return _json_proxy_response(
            erp_client.request("DELETE", "/api/erp/school/settings/logo", scope="school")
        )

    if "file" not in request.files:
        return _json_proxy_response(
            {
                "ok": False,
                "status_code": 400,
                "error": {"code": "VALIDATION_ERROR", "message": "Image file is required."},
            }
        )

    uploaded = request.files["file"]
    try:
        opt_bytes, opt_name, opt_mime = optimize_branding_image(
            uploaded.read(),
            uploaded.filename or "logo.png",
            max_width=800,
            max_height=800,
        )
    except ValueError as exc:
        return _json_proxy_response(
            {
                "ok": False,
                "status_code": 400,
                "error": {"code": "INVALID_IMAGE", "message": str(exc)},
            }
        )

    res = erp_client.request(
        "POST",
        "/api/erp/school/settings/logo",
        scope="school",
        files={"file": (opt_name, opt_bytes, opt_mime)},
    )
    return _json_proxy_response(res)


@desktop_erp_bp.route("/api/desktop/erp/school/settings/logo/download", methods=["GET"])
def proxy_erp_school_logo_download():
    guard = _require_school_api_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard

    raw, content_type, disp, err = erp_client.download_binary(
        "/api/erp/school/settings/logo/download",
        scope="school",
    )
    if err or raw is None:
        return _json_proxy_response(err or {"ok": False, "status_code": 404, "error": {"code": "NOT_FOUND", "message": "Logo not found."}})

    resp = make_response(raw)
    resp.headers["Content-Type"] = content_type or "image/png"
    if disp:
        resp.headers["Content-Disposition"] = disp
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@desktop_erp_bp.route("/api/desktop/erp/school/settings/branding-assets/<asset_type>", methods=["GET", "POST", "DELETE"])
def proxy_erp_signatory_asset(asset_type: str):
    guard = _require_school_api_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard

    clean_type = (asset_type or "").strip().lower()
    if clean_type not in _ALLOWED_SIGNATORY_TYPES:
        return _json_proxy_response(
            {
                "ok": False,
                "status_code": 400,
                "error": {"code": "INVALID_BRANDING_ASSET_TYPE", "message": "Unsupported branding asset type."},
            }
        )

    target_path = f"/api/erp/school/settings/branding-assets/{clean_type}"
    if request.method == "GET":
        return _json_proxy_response(erp_client.request("GET", target_path, scope="school"))
    if request.method == "DELETE":
        return _json_proxy_response(erp_client.request("DELETE", target_path, scope="school"))

    if "file" not in request.files:
        return _json_proxy_response(
            {
                "ok": False,
                "status_code": 400,
                "error": {"code": "VALIDATION_ERROR", "message": "Image file is required."},
            }
        )

    uploaded = request.files["file"]
    max_w, max_h = (800, 800) if clean_type == "school-stamp" else (600, 240)
    try:
        opt_bytes, opt_name, opt_mime = optimize_branding_image(
            uploaded.read(),
            uploaded.filename or f"{clean_type}.png",
            max_width=max_w,
            max_height=max_h,
        )
    except ValueError as exc:
        return _json_proxy_response(
            {
                "ok": False,
                "status_code": 400,
                "error": {"code": "INVALID_IMAGE", "message": str(exc)},
            }
        )

    return _json_proxy_response(
        erp_client.request(
            "POST",
            target_path,
            scope="school",
            files={"file": (opt_name, opt_bytes, opt_mime)},
        )
    )


@desktop_erp_bp.route("/api/desktop/erp/school/settings/branding-assets/<asset_type>/download", methods=["GET"])
def proxy_erp_signatory_asset_download(asset_type: str):
    guard = _require_school_api_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard

    clean_type = (asset_type or "").strip().lower()
    if clean_type not in _ALLOWED_SIGNATORY_TYPES:
        return _json_proxy_response(
            {
                "ok": False,
                "status_code": 400,
                "error": {"code": "INVALID_BRANDING_ASSET_TYPE", "message": "Unsupported branding asset type."},
            }
        )

    raw, content_type, disp, err = erp_client.download_binary(
        f"/api/erp/school/settings/branding-assets/{clean_type}/download",
        scope="school",
    )
    if err or raw is None:
        return _json_proxy_response(err or {"ok": False, "status_code": 404, "error": {"code": "NOT_FOUND", "message": "Asset not found."}})

    resp = make_response(raw)
    resp.headers["Content-Type"] = content_type or "image/png"
    if disp:
        resp.headers["Content-Disposition"] = disp
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@desktop_erp_bp.route("/api/desktop/erp/school/cashiers", methods=["GET", "POST"])
def proxy_erp_cashiers():
    guard = _require_school_api_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard

    if request.method == "GET":
        return _json_proxy_response(erp_client.request("GET", "/api/erp/school/cashiers", scope="school"))

    payload = request.get_json(silent=True) or {}
    return _json_proxy_response(
        erp_client.request("POST", "/api/erp/school/cashiers", scope="school", json_body=payload)
    )


@desktop_erp_bp.route("/api/desktop/erp/school/cashiers/<cashier_id>", methods=["PATCH"])
def proxy_erp_cashier_update(cashier_id: str):
    uid = _valid_uuid(cashier_id)
    if not uid:
        return _bad_id_response("cashier_id")
    guard = _require_school_api_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard
    payload = request.get_json(silent=True) or {}
    return _json_proxy_response(
        erp_client.request("PATCH", f"/api/erp/school/cashiers/{uid}", scope="school", json_body=payload)
    )


@desktop_erp_bp.route("/api/desktop/erp/school/cashiers/<cashier_id>/<action>", methods=["POST"])
def proxy_erp_cashier_action(cashier_id: str, action: str):
    uid = _valid_uuid(cashier_id)
    if not uid:
        return _bad_id_response("cashier_id")
    guard = _require_school_api_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard
    if action not in ("activate", "deactivate", "reset-password"):
        return _json_proxy_response(
            {
                "ok": False,
                "status_code": 400,
                "error": {"code": "INVALID_ACTION", "message": "Unsupported cashier action."},
            }
        )
    payload = request.get_json(silent=True) if action == "reset-password" else None
    return _json_proxy_response(
        erp_client.request(
            "POST",
            f"/api/erp/school/cashiers/{uid}/{action}",
            scope="school",
            json_body=payload,
        )
    )


@desktop_erp_bp.route("/api/desktop/erp/auth/logout-all", methods=["POST"])
def proxy_erp_logout_all():
    csrf_err = _enforce_write_csrf()
    if csrf_err is not None:
        return csrf_err
    auth_source = session.get("auth_source")
    if auth_source == "ERP_CASHIER" and session.get("erp_jwt"):
        res = erp_client.request("POST", "/api/erp/auth/logout-all", scope="school")
        erp_client.clear_school_erp_session()
        session.clear()
        return _json_proxy_response(res)
    if str(session.get("role", "")).upper() == "SUPER_ADMIN" and session.get("erp_platform_jwt"):
        res = erp_client.request("POST", "/api/erp/auth/logout-all", scope="platform")
        erp_client.clear_platform_session()
        return _json_proxy_response(res)
    return _json_proxy_response(
        {
            "ok": False,
            "status_code": 400,
            "error": {
                "code": "LOGOUT_ALL_UNSUPPORTED",
                "message": "Logout-all is supported only for self-managed Cashier and ERP Platform Super Admin sessions.",
            },
        }
    )


# ==============================================================================
# 4. Mobile Device Approval (Authoritatively Gated by Staged Migration 021)
# ==============================================================================


@desktop_erp_bp.route("/erp/mobile-devices")
def erp_mobile_devices_view():
    guard = _require_school_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard

    erp_client.fetch_effective_access()
    readiness = erp_client.fetch_readiness(force=request.args.get("refresh") == "1")
    migration_021_ready = bool(readiness.get("ready") and readiness.get("migration_021_applied"))

    status_filter = (request.args.get("status") or "").strip().upper()
    devices: list[dict[str, Any]] = []
    page_error = None

    if migration_021_ready:
        params = {"status": status_filter} if status_filter in ("PENDING", "APPROVED", "REVOKED") else None
        res = erp_client.request("GET", "/api/erp/mobile-devices", scope="school", params=params)
        if res["ok"] and isinstance(res.get("data"), dict):
            raw_items = res["data"].get("devices") or res["data"].get("items") or []
            devices = scrub_sensitive_fields(raw_items)
        else:
            page_error = res.get("error")

    return _no_store_html(
        render_template(
            "erp_mobile_devices.html",
            user=session.get("admin_user"),
            readiness=readiness,
            migration_021_ready=migration_021_ready,
            devices=devices,
            current_status=status_filter,
            page_error=page_error,
        )
    )


@desktop_erp_bp.route("/api/desktop/erp/mobile-devices", methods=["GET"])
def proxy_list_mobile_devices():
    guard = _require_school_api_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard

    readiness = erp_client.fetch_readiness()
    if not (readiness.get("ready") and readiness.get("migration_021_applied")):
        return _json_proxy_response(
            {
                "ok": False,
                "status_code": 503,
                "error": {
                    "code": "MIGRATION_021_STAGED",
                    "message": "Mobile device management is disabled until staged Database Migration 021 is promoted and applied.",
                },
            }
        )

    params = {}
    if request.args.get("status"):
        params["status"] = request.args["status"]
    if request.args.get("staff_id"):
        params["staff_id"] = request.args["staff_id"]
    return _json_proxy_response(erp_client.request("GET", "/api/erp/mobile-devices", scope="school", params=params))


@desktop_erp_bp.route("/api/desktop/erp/mobile-devices/<device_id>/approve", methods=["POST"])
def proxy_approve_mobile_device(device_id: str):
    guard = _require_school_api_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard

    readiness = erp_client.fetch_readiness()
    if not (readiness.get("ready") and readiness.get("migration_021_applied")):
        return _json_proxy_response(
            {
                "ok": False,
                "status_code": 503,
                "error": {
                    "code": "MIGRATION_021_STAGED",
                    "message": "Mobile device approval requires Database Migration 021 activation.",
                },
            }
        )

    return _json_proxy_response(
        erp_client.request("POST", f"/api/erp/mobile-devices/{device_id}/approve", scope="school")
    )


@desktop_erp_bp.route("/api/desktop/erp/mobile-devices/<device_id>/revoke", methods=["POST"])
def proxy_revoke_mobile_device(device_id: str):
    guard = _require_school_api_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard

    readiness = erp_client.fetch_readiness()
    if not (readiness.get("ready") and readiness.get("migration_021_applied")):
        return _json_proxy_response(
            {
                "ok": False,
                "status_code": 503,
                "error": {
                    "code": "MIGRATION_021_STAGED",
                    "message": "Mobile device revocation requires Database Migration 021 activation.",
                },
            }
        )

    payload = request.get_json(silent=True) or {}
    return _json_proxy_response(
        erp_client.request("POST", f"/api/erp/mobile-devices/{device_id}/revoke", scope="school", json_body=payload)
    )


# ==============================================================================
# 5. Isolated Platform Super Admin ERP Console & Proxies
# ==============================================================================


def _fetch_legacy_schools_for_platform() -> tuple[list[dict[str, Any]], str | None]:
    """Fetch authorized school registry entries using the existing legacy Super Admin JWT."""
    if not session.get("admin_jwt"):
        return [], None
    legacy_base, url_err = erp_client.resolve_legacy_base_url()
    if url_err or not legacy_base:
        return [], (url_err or {}).get("error", {}).get("message") or "Attendance API URL unavailable."
    try:
        r = requests.get(
            f"{legacy_base}/api/schools",
            headers={"Authorization": f"Bearer {session['admin_jwt']}"},
            timeout=(DesktopConfig.ERP_CONNECT_TIMEOUT, DesktopConfig.ERP_READ_TIMEOUT),
        )
        if r.status_code == 200:
            payload = r.json() if hasattr(r, "json") else {}
            schools = payload.get("schools", []) if isinstance(payload, dict) else []
            return (schools if isinstance(schools, list) else []), None
        return [], f"Unable to load school registry (HTTP {r.status_code})."
    except Exception:
        return [], "Unable to reach Attendance service to load school registry."


@desktop_erp_bp.route("/erp/platform", methods=["GET"])
def platform_console():
    if not (session.get("admin_jwt") or session.get("erp_platform_jwt")):
        if session.get("erp_jwt"):
            return abort(403)
        return redirect(url_for("login"))

    role = str(session.get("role") or "").upper()
    if role != "SUPER_ADMIN" or session.get("school_id") is not None:
        return abort(403)

    readiness = erp_client.fetch_readiness()
    has_platform_token = bool(session.get("erp_platform_jwt"))
    platform_summary = None
    catalog = None
    audit_logs: list[dict[str, Any]] = []
    schools_list, legacy_schools_error = _fetch_legacy_schools_for_platform()
    platform_error = None

    if has_platform_token:
        sum_res = erp_client.request("GET", "/api/erp/platform/summary", scope="platform")
        if sum_res["ok"]:
            platform_summary = sum_res["data"]
        elif sum_res["status_code"] == 401:
            has_platform_token = False
            platform_error = sum_res.get("error")
        else:
            platform_error = sum_res.get("error")

    if has_platform_token:
        cat_res = erp_client.request("GET", "/api/erp/platform/catalog", scope="platform")
        if cat_res["ok"]:
            catalog = cat_res["data"]

        aud_res = erp_client.request(
            "GET",
            "/api/erp/platform/audit-logs",
            scope="platform",
            params={"limit": 25, "offset": 0},
        )
        if aud_res["ok"] and isinstance(aud_res.get("data"), dict):
            audit_logs = aud_res["data"].get("logs") or []

    return _no_store_html(
        render_template(
            "erp_platform.html",
            user=session.get("admin_user"),
            has_platform_token=has_platform_token,
            platform_identity=session.get("erp_platform_identity"),
            platform_summary=platform_summary,
            catalog=catalog,
            audit_logs=audit_logs,
            schools=schools_list,
            legacy_schools_error=legacy_schools_error,
            legacy_auth_error=None,
            selected_school_id=(request.args.get("school_id") or "").strip(),
            readiness=readiness,
            platform_error=platform_error,
        )
    )


@desktop_erp_bp.route("/erp/platform/auth", methods=["POST"])
def platform_console_auth():
    if not (session.get("admin_jwt") or session.get("erp_platform_jwt")):
        return abort(401)
    if str(session.get("role") or "").upper() != "SUPER_ADMIN" or session.get("school_id") is not None:
        return abort(403)
    if not _check_loopback_origin() or not _verify_desktop_csrf():
        return abort(403)

    username = (request.form.get("username") or "").strip()
    password = (request.form.get("password") or "").strip()
    res = erp_client.login_platform_super_admin(
        username=username,
        password=password,
        preserve_legacy_super_admin=True,
    )
    if res["ok"]:
        return redirect(url_for("desktop_erp.platform_console"))

    err_msg = (res.get("error") or {}).get("message") or "ERP Platform authentication failed."
    schools_list, legacy_schools_error = _fetch_legacy_schools_for_platform()
    return _no_store_html(
        render_template(
            "erp_platform.html",
            user=session.get("admin_user"),
            has_platform_token=False,
            platform_identity=None,
            platform_summary=None,
            catalog=None,
            audit_logs=[],
            schools=schools_list,
            legacy_schools_error=legacy_schools_error,
            legacy_auth_error=None,
            selected_school_id="",
            readiness=erp_client.fetch_readiness(),
            platform_error={"code": "PLATFORM_AUTH_FAILED", "message": err_msg},
        ),
        status=401,
    )


@desktop_erp_bp.route("/erp/platform/logout", methods=["POST"])
def platform_console_logout():
    """Sign out ONLY from ERP Platform Super Admin while preserving Attendance Super Admin session."""
    if not (session.get("admin_jwt") or session.get("erp_platform_jwt")):
        return abort(401)
    if str(session.get("role") or "").upper() != "SUPER_ADMIN" or session.get("school_id") is not None:
        return abort(403)
    if not _check_loopback_origin() or not _verify_desktop_csrf():
        return abort(403)

    has_legacy = bool(session.get("admin_jwt"))
    erp_client.logout_platform_session()
    if has_legacy:
        return redirect(url_for("desktop_erp.platform_console"))
    session.clear()
    return redirect(url_for("login"))


@desktop_erp_bp.route("/erp/platform/legacy-auth", methods=["POST"])
def platform_console_legacy_auth():
    """Authenticate genuine Attendance Super Admin alongside an existing ERP Platform session."""
    if not (session.get("admin_jwt") or session.get("erp_platform_jwt")):
        return abort(401)
    if str(session.get("role") or "").upper() != "SUPER_ADMIN" or session.get("school_id") is not None:
        return abort(403)
    if not _check_loopback_origin() or not _verify_desktop_csrf():
        return abort(403)

    username = (request.form.get("username") or "").strip()
    password = (request.form.get("password") or "").strip()
    legacy_base, url_err = erp_client.resolve_legacy_base_url()

    err_status = 401
    err_msg = "Invalid Attendance Super Admin credentials."
    if url_err or not legacy_base:
        err_status = 503
        err_msg = (url_err or {}).get("error", {}).get("message") or "Attendance service is unavailable."
    elif not username or not password:
        err_status = 400
        err_msg = "Attendance username and password are required."
    else:
        try:
            resp = requests.post(
                f"{legacy_base}/api/admin/login",
                json={"username": username, "password": password},
                timeout=30,
            )
            data = resp.json() if hasattr(resp, "json") else {}
            if resp.status_code == 200 and isinstance(data, dict) and data.get("token"):
                user_info = data.get("user") if isinstance(data.get("user"), dict) else {}
                legacy_role = str(user_info.get("role") or "").upper()
                if legacy_role != "SUPER_ADMIN" or user_info.get("school_id") is not None:
                    err_status = 403
                    err_msg = "Only a database-backed Attendance SUPER_ADMIN account can unlock Attendance Platform menus."
                else:
                    session["admin_jwt"] = data["token"]
                    session["admin_user"] = user_info
                    session["role"] = "SUPER_ADMIN"
                    session["school_id"] = None
                    session["auth_source"] = "DUAL_SUPER_ADMIN"
                    return redirect(url_for("desktop_erp.platform_console"))
            else:
                err_status = 401 if resp.status_code in (400, 401) else 503
                err_msg = (
                    (data.get("message") or data.get("error"))
                    if isinstance(data, dict)
                    else None
                ) or "Attendance Super Admin authentication failed."
        except Exception:
            err_status = 503
            err_msg = "Unable to connect to Attendance authentication service."

    readiness = erp_client.fetch_readiness()
    has_platform_token = bool(session.get("erp_platform_jwt"))
    platform_summary = None
    catalog = None
    audit_logs: list[dict[str, Any]] = []
    if has_platform_token:
        sum_res = erp_client.request("GET", "/api/erp/platform/summary", scope="platform")
        if sum_res["ok"]:
            platform_summary = sum_res["data"]
        cat_res = erp_client.request("GET", "/api/erp/platform/catalog", scope="platform")
        if cat_res["ok"]:
            catalog = cat_res["data"]
        aud_res = erp_client.request(
            "GET",
            "/api/erp/platform/audit-logs",
            scope="platform",
            params={"limit": 25, "offset": 0},
        )
        if aud_res["ok"] and isinstance(aud_res.get("data"), dict):
            audit_logs = aud_res["data"].get("logs") or []

    return _no_store_html(
        render_template(
            "erp_platform.html",
            user=session.get("admin_user"),
            has_platform_token=has_platform_token,
            platform_identity=session.get("erp_platform_identity"),
            platform_summary=platform_summary,
            catalog=catalog,
            audit_logs=audit_logs,
            schools=[],
            legacy_schools_error=None,
            legacy_auth_error=err_msg,
            selected_school_id="",
            readiness=readiness,
            platform_error=None,
        ),
        status=err_status,
    )


@desktop_erp_bp.route("/api/desktop/erp/platform/summary", methods=["GET"])
def proxy_platform_summary():
    guard = _require_platform_api()
    if guard is not None:
        return guard
    return _json_proxy_response(erp_client.request("GET", "/api/erp/platform/summary", scope="platform"))


@desktop_erp_bp.route("/api/desktop/erp/platform/catalog", methods=["GET"])
def proxy_platform_catalog():
    guard = _require_platform_api()
    if guard is not None:
        return guard
    return _json_proxy_response(
        erp_client.request("GET", "/api/erp/platform/catalog", scope="platform", params=request.args)
    )


@desktop_erp_bp.route("/api/desktop/erp/platform/audit-logs", methods=["GET"])
def proxy_platform_audit_logs():
    guard = _require_platform_api()
    if guard is not None:
        return guard
    return _json_proxy_response(
        erp_client.request("GET", "/api/erp/platform/audit-logs", scope="platform", params=request.args)
    )


@desktop_erp_bp.route("/api/desktop/erp/platform/schools/<school_id>/effective-access", methods=["GET"])
def proxy_platform_school_effective_access(school_id: str):
    guard = _require_platform_api()
    if guard is not None:
        return guard
    uid = _valid_uuid(school_id)
    if not uid:
        return _bad_id_response("school_id")
    return _json_proxy_response(
        erp_client.request("GET", f"/api/erp/platform/schools/{uid}/effective-access", scope="platform")
    )


@desktop_erp_bp.route("/api/desktop/erp/platform/schools/<school_id>/onboard", methods=["POST"])
def proxy_platform_onboard_school(school_id: str):
    guard = _require_platform_api()
    if guard is not None:
        return guard
    uid = _valid_uuid(school_id)
    if not uid:
        return _bad_id_response("school_id")
    payload = request.get_json(silent=True) or {}
    res = erp_client.request(
        "POST",
        f"/api/erp/platform/schools/{uid}/onboard",
        scope="platform",
        json_body=payload,
    )
    if res["ok"]:
        erp_client.invalidate_access_cache()
        ERPCentralCache.clear_school_or_user(school_id=uid)
    return _json_proxy_response(res)


@desktop_erp_bp.route("/api/desktop/erp/platform/schools/<school_id>/subscriptions", methods=["GET", "POST"])
def proxy_platform_school_subscriptions(school_id: str):
    guard = _require_platform_api()
    if guard is not None:
        return guard
    uid = _valid_uuid(school_id)
    if not uid:
        return _bad_id_response("school_id")
    if request.method == "GET":
        return _json_proxy_response(
            erp_client.request(
                "GET",
                f"/api/erp/platform/schools/{uid}/subscriptions",
                scope="platform",
                params=request.args,
            )
        )
    payload = request.get_json(silent=True) or {}
    res = erp_client.request(
        "POST",
        f"/api/erp/platform/schools/{uid}/subscriptions",
        scope="platform",
        json_body=payload,
    )
    if res["ok"]:
        erp_client.invalidate_access_cache()
        ERPCentralCache.clear_school_or_user(school_id=uid)
    return _json_proxy_response(res)


@desktop_erp_bp.route(
    "/api/desktop/erp/platform/schools/<school_id>/subscriptions/<subscription_id>",
    methods=["PATCH"],
)
def proxy_platform_update_subscription(school_id: str, subscription_id: str):
    guard = _require_platform_api()
    if guard is not None:
        return guard
    uid = _valid_uuid(school_id)
    if not uid:
        return _bad_id_response("school_id")
    sub_uid = _valid_uuid(subscription_id)
    if not sub_uid:
        return _bad_id_response("subscription_id")
    payload = request.get_json(silent=True) or {}
    res = erp_client.request(
        "PATCH",
        f"/api/erp/platform/schools/{uid}/subscriptions/{sub_uid}",
        scope="platform",
        json_body=payload,
    )
    if res["ok"]:
        erp_client.invalidate_access_cache()
        ERPCentralCache.clear_school_or_user(school_id=uid)
    return _json_proxy_response(res)


@desktop_erp_bp.route(
    "/api/desktop/erp/platform/schools/<school_id>/subscriptions/<subscription_id>/<action>",
    methods=["POST"],
)
def proxy_platform_subscription_action(school_id: str, subscription_id: str, action: str):
    guard = _require_platform_api()
    if guard is not None:
        return guard
    uid = _valid_uuid(school_id)
    if not uid:
        return _bad_id_response("school_id")
    sub_uid = _valid_uuid(subscription_id)
    if not sub_uid:
        return _bad_id_response("subscription_id")
    clean_action = str(action or "").strip().lower()
    if clean_action not in ("suspend", "reactivate", "extend", "renew"):
        return _json_proxy_response(
            {
                "ok": False,
                "status_code": 400,
                "error": {"code": "INVALID_SUBSCRIPTION_ACTION", "message": "Unsupported subscription lifecycle action."},
            }
        )
    payload = request.get_json(silent=True) or {}
    res = erp_client.request(
        "POST",
        f"/api/erp/platform/schools/{uid}/subscriptions/{sub_uid}/{clean_action}",
        scope="platform",
        json_body=payload,
    )
    if res["ok"]:
        erp_client.invalidate_access_cache()
        ERPCentralCache.clear_school_or_user(school_id=uid)
    return _json_proxy_response(res)


@desktop_erp_bp.route("/api/desktop/erp/platform/schools/<school_id>/subscription-history", methods=["GET"])
def proxy_platform_school_subscription_history(school_id: str):
    guard = _require_platform_api()
    if guard is not None:
        return guard
    uid = _valid_uuid(school_id)
    if not uid:
        return _bad_id_response("school_id")
    return _json_proxy_response(
        erp_client.request(
            "GET",
            f"/api/erp/platform/schools/{uid}/subscription-history",
            scope="platform",
            params={"limit": request.args.get("limit", "100")},
        )
    )


@desktop_erp_bp.route("/api/desktop/erp/platform/schools/<school_id>/modules", methods=["GET"])
def proxy_platform_school_modules(school_id: str):
    guard = _require_platform_api()
    if guard is not None:
        return guard
    uid = _valid_uuid(school_id)
    if not uid:
        return _bad_id_response("school_id")
    return _json_proxy_response(
        erp_client.request("GET", f"/api/erp/platform/schools/{uid}/modules", scope="platform")
    )


@desktop_erp_bp.route("/api/desktop/erp/platform/schools/<school_id>/modules/<module_key>", methods=["PUT"])
def proxy_platform_set_module(school_id: str, module_key: str):
    guard = _require_platform_api()
    if guard is not None:
        return guard
    uid = _valid_uuid(school_id)
    if not uid:
        return _bad_id_response("school_id")
    payload = request.get_json(silent=True) or {}
    res = erp_client.request(
        "PUT",
        f"/api/erp/platform/schools/{uid}/modules/{module_key}",
        scope="platform",
        json_body=payload,
    )
    if res["ok"]:
        erp_client.invalidate_access_cache()
        ERPCentralCache.clear_school_or_user(school_id=uid)
    return _json_proxy_response(res)


@desktop_erp_bp.route("/api/desktop/erp/platform/schools/<school_id>/features/<feature_key>", methods=["PUT"])
def proxy_platform_set_feature(school_id: str, feature_key: str):
    guard = _require_platform_api()
    if guard is not None:
        return guard
    uid = _valid_uuid(school_id)
    if not uid:
        return _bad_id_response("school_id")
    payload = request.get_json(silent=True) or {}
    res = erp_client.request(
        "PUT",
        f"/api/erp/platform/schools/{uid}/features/{feature_key}",
        scope="platform",
        json_body=payload,
    )
    if res["ok"]:
        erp_client.invalidate_access_cache()
        ERPCentralCache.clear_school_or_user(school_id=uid)
    return _json_proxy_response(res)


# ==============================================================================
# 6. Step 13A.3 Shared Proxy Helpers (Allowlisted Paths & UUID Path Guards)
# ==============================================================================

_ADMISSION_ACTIONS = frozenset({"submit", "verify-documents", "approve", "reject", "withdraw", "convert"})
_STUDENT_LIFECYCLE_OPS = frozenset({"transfer", "withdraw", "graduate"})
_ATTENDANCE_REPORTS = frozenset({"daily", "monthly", "class_summary", "student_percentage"})
_CENTRALIZED_REPORT_KEYS = frozenset(
    {
        "student_directory",
        "admission_summary",
        "class_strength",
        "student_attendance",
        "student_attendance_daily",
        "student_attendance_monthly",
        "student_attendance_class_summary",
        "student_attendance_percentage",
        "fee_collections",
        "fee_outstanding",
        "fee_demand",
        "payment_exceptions",
        "receipt_register",
        "exam_results_summary",
        "transport_route_occupancy",
    }
)


def _valid_uuid(raw_id: str) -> str | None:
    try:
        return str(uuid.UUID(str(raw_id).strip()))
    except (ValueError, TypeError, AttributeError):
        return None


def _bad_id_response(label: str = "id"):
    return _json_proxy_response(
        {
            "ok": False,
            "status_code": 400,
            "error": {"code": "INVALID_IDENTIFIER", "message": f"Invalid {label} format."},
        }
    )


def _invalidate_cache_for_mutation(erp_path: str, method: str) -> None:
    if method.upper() not in ("POST", "PUT", "PATCH", "DELETE"):
        return
    scope = erp_client.get_cache_scope()
    if scope is None:
        return
    p = (erp_path or "").lower()
    cats: list[str] = []
    if p.startswith("/api/erp/academics/"):
        cats.append("academics")
    if p.startswith("/api/erp/admissions/") or p.startswith("/api/erp/students/import"):
        cats.extend(("students", "guardians"))
    elif p.startswith("/api/erp/students") or p.startswith("/api/erp/enrollments"):
        cats.append("students")
    if p.startswith("/api/erp/guardians") or "/guardians" in p:
        cats.extend(("guardians", "students"))
    if p.startswith("/api/erp/billing/fee-heads") or p.startswith("/api/erp/billing/fee-structures") or p.startswith("/api/erp/billing/billing-periods"):
        cats.append("fee_config")
    if p.startswith("/api/erp/school/settings"):
        cats.append("access")
    if cats:
        ERPCentralCache.invalidate(scope, categories=tuple(dict.fromkeys(cats)))


def _forward_school_json(
    allowed_roles: tuple[str, ...],
    erp_path: str,
    *,
    bulk: bool = False,
    allow_empty_body: bool = False,
):
    guard = _require_school_api_role(allowed_roles)
    if guard is not None:
        return guard

    if request.method in ("GET", "DELETE"):
        res = erp_client.request(
            "GET" if request.method == "GET" else "DELETE",
            erp_path,
            scope="school",
            params=request.args,
        )
        if request.method == "DELETE" and res.get("ok"):
            _invalidate_cache_for_mutation(erp_path, request.method)
        return _json_proxy_response(res)

    payload = request.get_json(silent=True)
    if payload is None:
        if not allow_empty_body:
            payload = {}
    elif not isinstance(payload, dict):
        return _json_proxy_response(
            {
                "ok": False,
                "status_code": 400,
                "error": {"code": "VALIDATION_ERROR", "message": "Request body must be a JSON object."},
            }
        )

    extra_hdrs = {}
    idem = (request.headers.get("Idempotency-Key") or "").strip()
    if idem:
        extra_hdrs["Idempotency-Key"] = idem

    res = erp_client.request(
        request.method,
        erp_path,
        scope="school",
        params=request.args if request.args else None,
        json_body=payload,
        extra_headers=extra_hdrs or None,
        bulk=bulk,
    )
    if res.get("ok"):
        _invalidate_cache_for_mutation(erp_path, request.method)
    return _json_proxy_response(res)


def _stream_school_binary(allowed_roles: tuple[str, ...], erp_path: str):
    guard = _require_school_api_role(allowed_roles)
    if guard is not None:
        return guard

    raw, content_type, disp, err = erp_client.download_binary(
        erp_path,
        scope="school",
        params=request.args if request.args else None,
    )
    if err or raw is None:
        return _json_proxy_response(
            err or {"ok": False, "status_code": 404, "error": {"code": "NOT_FOUND", "message": "Requested file not found."}}
        )
    resp = make_response(raw)
    resp.headers["Content-Type"] = content_type or "application/octet-stream"
    if disp:
        resp.headers["Content-Disposition"] = disp
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


def _role_has_perm(perm: str) -> bool:
    role = str(session.get("role") or "").upper()
    return perm in ROLE_DESKTOP_PERMISSIONS.get(role, frozenset())


# ==============================================================================
# 7. Step 13A.3 Views: Academics, Students, Student Attendance (RO), Notices, Reports
# ==============================================================================


@desktop_erp_bp.route("/erp/academics")
def erp_academics_view():
    guard = _require_school_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard
    erp_client.fetch_effective_access()
    readiness = erp_client.fetch_readiness()
    return _no_store_html(
        render_template("erp_academics.html", user=session.get("admin_user"), readiness=readiness)
    )


@desktop_erp_bp.route("/erp/students")
def erp_students_view():
    guard = _require_school_role(("TEACHER_ADMIN", "TEACHER", "CASHIER"))
    if guard is not None:
        return guard
    erp_client.fetch_effective_access()
    readiness = erp_client.fetch_readiness()
    role = str(session.get("role") or "").upper()
    perms = ROLE_DESKTOP_PERMISSIONS.get(role, frozenset())
    return _no_store_html(
        render_template(
            "erp_students.html",
            user=session.get("admin_user"),
            readiness=readiness,
            stu_caps={
                "admissions_read": "admissions:read" in perms,
                "admissions_create": "admissions:create" in perms,
                "admissions_review": "admissions:review" in perms,
                "admissions_approve": "admissions:approve" in perms,
                "students_update": "students:update" in perms,
                "guardians_read": "students:guardians:read" in perms,
                "guardians_manage": "students:guardians:manage" in perms,
                "enrollments_manage": "students:enrollments:manage" in perms,
                "medical_read": "students:medical:read" in perms,
                "medical_manage": "students:medical:manage" in perms,
                "identifiers_read": "students:identifiers:read" in perms,
                "identifiers_manage": "students:identifiers:manage" in perms,
                "documents_manage": "students:documents:manage" in perms,
                "import_execute": "students:import:execute" in perms,
                "promotion_execute": "students:promotion:execute" in perms,
                "classes_manage": "academics:classes:manage" in perms,
                "lifecycle_manage": "students:lifecycle:manage" in perms,
                "fee_structures_read": "fees:structures:read" in perms,
                "fee_policies_read": "fees:policies:read" in perms,
                "billing_periods_read": "billing:periods:read" in perms,
                "fee_heads_read": "fees:heads:read" in perms,
                "invoices_preview": "billing:invoices:preview" in perms,
                "invoices_generate": "billing:invoices:generate" in perms,
                "supplementary_charges": (
                    "billing:supplementary_charges:preview" in perms
                    and "billing:supplementary_charges:create" in perms
                ),
                "payments_collect": "payments:collect" in perms,
            },
        )
    )


@desktop_erp_bp.route("/erp/student-attendance")
def erp_student_attendance_view():
    guard = _require_school_role(("TEACHER_ADMIN", "TEACHER"))
    if guard is not None:
        return guard
    erp_client.fetch_effective_access()
    readiness = erp_client.fetch_readiness()
    return _no_store_html(
        render_template("erp_student_attendance.html", user=session.get("admin_user"), readiness=readiness)
    )


@desktop_erp_bp.route("/erp/communication")
def erp_communication_view():
    guard = _require_school_role(("TEACHER_ADMIN", "TEACHER"))
    if guard is not None:
        return guard
    erp_client.fetch_effective_access()
    readiness = erp_client.fetch_readiness()
    return _no_store_html(
        render_template(
            "erp_communication.html",
            user=session.get("admin_user"),
            readiness=readiness,
            can_manage_notices=_role_has_perm("communication:notices:manage"),
        )
    )


@desktop_erp_bp.route("/erp/reports")
def erp_reports_view():
    guard = _require_school_role(("TEACHER_ADMIN", "TEACHER", "CASHIER"))
    if guard is not None:
        return guard
    erp_client.fetch_effective_access()
    readiness = erp_client.fetch_readiness()
    return _no_store_html(
        render_template(
            "erp_reports.html",
            user=session.get("admin_user"),
            readiness=readiness,
            can_legacy_staff_reports=str(session.get("role") or "").upper() == "TEACHER_ADMIN"
            and bool(session.get("admin_jwt")),
        )
    )


# ==============================================================================
# 8. Academic Management Proxies (/api/desktop/erp/academics/*)
# ==============================================================================


@desktop_erp_bp.route("/api/desktop/erp/academics/sessions", methods=["GET", "POST"])
def proxy_acad_sessions():
    roles = ("TEACHER_ADMIN", "TEACHER", "CASHIER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, "/api/erp/academics/sessions")


@desktop_erp_bp.route("/api/desktop/erp/academics/sessions/<session_id>", methods=["GET", "PATCH"])
def proxy_acad_session_detail(session_id: str):
    uid = _valid_uuid(session_id)
    if not uid:
        return _bad_id_response("session_id")
    roles = ("TEACHER_ADMIN", "TEACHER", "CASHIER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, f"/api/erp/academics/sessions/{uid}")


@desktop_erp_bp.route("/api/desktop/erp/academics/sessions/<session_id>/<action>", methods=["POST"])
def proxy_acad_session_lifecycle(session_id: str, action: str):
    uid = _valid_uuid(session_id)
    if not uid:
        return _bad_id_response("session_id")
    if action not in ("activate", "close"):
        return _json_proxy_response({"ok": False, "status_code": 400, "error": {"code": "INVALID_ACTION", "message": "Unsupported session action."}})
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/academics/sessions/{uid}/{action}", allow_empty_body=True)


@desktop_erp_bp.route("/api/desktop/erp/academics/classes", methods=["GET", "POST"])
def proxy_acad_classes():
    roles = ("TEACHER_ADMIN", "TEACHER", "CASHIER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, "/api/erp/academics/classes")


@desktop_erp_bp.route("/api/desktop/erp/academics/classes/<class_id>", methods=["GET", "PATCH"])
def proxy_acad_class_detail(class_id: str):
    uid = _valid_uuid(class_id)
    if not uid:
        return _bad_id_response("class_id")
    roles = ("TEACHER_ADMIN", "TEACHER", "CASHIER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, f"/api/erp/academics/classes/{uid}")


@desktop_erp_bp.route("/api/desktop/erp/academics/classes/<class_id>/progression", methods=["PATCH"])
def proxy_acad_class_progression(class_id: str):
    uid = _valid_uuid(class_id)
    if not uid:
        return _bad_id_response("class_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/academics/classes/{uid}/progression")


@desktop_erp_bp.route("/api/desktop/erp/academics/class-progression", methods=["GET"])
def proxy_acad_progression_map():
    return _forward_school_json(("TEACHER_ADMIN", "TEACHER"), "/api/erp/academics/class-progression")


@desktop_erp_bp.route("/api/desktop/erp/academics/class-progression/validate", methods=["POST"])
def proxy_acad_progression_validate():
    return _forward_school_json(("TEACHER_ADMIN",), "/api/erp/academics/class-progression/validate", allow_empty_body=True)


@desktop_erp_bp.route("/api/desktop/erp/academics/sections", methods=["GET", "POST"])
def proxy_acad_sections():
    roles = ("TEACHER_ADMIN", "TEACHER", "CASHIER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, "/api/erp/academics/sections")


@desktop_erp_bp.route("/api/desktop/erp/academics/sections/<section_id>", methods=["GET", "PATCH"])
def proxy_acad_section_detail(section_id: str):
    uid = _valid_uuid(section_id)
    if not uid:
        return _bad_id_response("section_id")
    roles = ("TEACHER_ADMIN", "TEACHER", "CASHIER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, f"/api/erp/academics/sections/{uid}")


@desktop_erp_bp.route("/api/desktop/erp/academics/subjects", methods=["GET", "POST"])
def proxy_acad_subjects():
    roles = ("TEACHER_ADMIN", "TEACHER", "CASHIER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, "/api/erp/academics/subjects")


@desktop_erp_bp.route("/api/desktop/erp/academics/subjects/<subject_id>", methods=["GET", "PATCH"])
def proxy_acad_subject_detail(subject_id: str):
    uid = _valid_uuid(subject_id)
    if not uid:
        return _bad_id_response("subject_id")
    roles = ("TEACHER_ADMIN", "TEACHER", "CASHIER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, f"/api/erp/academics/subjects/{uid}")


@desktop_erp_bp.route("/api/desktop/erp/academics/class-subjects", methods=["GET", "POST"])
def proxy_acad_class_subjects():
    roles = ("TEACHER_ADMIN", "TEACHER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, "/api/erp/academics/class-subjects")


@desktop_erp_bp.route("/api/desktop/erp/academics/class-subjects/<mapping_id>", methods=["PATCH"])
def proxy_acad_class_subject_update(mapping_id: str):
    uid = _valid_uuid(mapping_id)
    if not uid:
        return _bad_id_response("mapping_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/academics/class-subjects/{uid}")


@desktop_erp_bp.route("/api/desktop/erp/academics/teacher-assignments", methods=["GET", "POST"])
def proxy_acad_teacher_assignments():
    return _forward_school_json(("TEACHER_ADMIN",), "/api/erp/academics/teacher-assignments")


@desktop_erp_bp.route("/api/desktop/erp/academics/teacher-assignments/me", methods=["GET"])
def proxy_acad_my_teacher_assignments():
    return _forward_school_json(("TEACHER_ADMIN", "TEACHER"), "/api/erp/academics/teacher-assignments/me")


@desktop_erp_bp.route("/api/desktop/erp/academics/teacher-assignments/<assignment_id>", methods=["PATCH"])
def proxy_acad_teacher_assignment_update(assignment_id: str):
    uid = _valid_uuid(assignment_id)
    if not uid:
        return _bad_id_response("assignment_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/academics/teacher-assignments/{uid}")


@desktop_erp_bp.route("/api/desktop/erp/academics/configuration", methods=["GET"])
def proxy_acad_configuration():
    return _forward_school_json(("TEACHER_ADMIN", "TEACHER", "CASHIER"), "/api/erp/academics/configuration")


@desktop_erp_bp.route("/api/desktop/erp/academics/teachers-directory", methods=["GET"])
def proxy_acad_teachers_directory():
    """Read legacy /api/teachers list cleanly using the school admin JWT for academic assignments."""
    guard = _require_school_api_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard
    legacy_jwt = session.get("admin_jwt")
    if not legacy_jwt:
        return _json_proxy_response({"ok": True, "status_code": 200, "data": {"teachers": []}})
    legacy_base, url_err = erp_client.resolve_legacy_base_url()
    if url_err or not legacy_base:
        return _json_proxy_response(url_err)
    try:
        r = requests.get(
            f"{legacy_base}/api/teachers",
            params={"limit": 500},
            headers={"Authorization": f"Bearer {legacy_jwt}"},
            timeout=(DesktopConfig.ERP_CONNECT_TIMEOUT, DesktopConfig.ERP_READ_TIMEOUT),
        )
        if r.status_code == 200:
            body = r.json()
            rows = body.get("data") or body.get("teachers") or []
            return _json_proxy_response({"ok": True, "status_code": 200, "data": {"teachers": rows}})
        return _json_proxy_response({"ok": False, "status_code": r.status_code, "error": {"code": "LEGACY_TEACHERS_ERROR", "message": "Unable to fetch teachers directory."}})
    except requests.RequestException as exc:
        return _json_proxy_response({"ok": False, "status_code": 503, "error": {"code": "LEGACY_UNAVAILABLE", "message": str(exc)}})


# ==============================================================================
# 9. Admissions, Students, Guardians, Enrollments, Photo, Import & Promotion
# ==============================================================================


@desktop_erp_bp.route("/api/desktop/erp/admissions/applications", methods=["GET", "POST"])
def proxy_admission_applications():
    return _forward_school_json(("TEACHER_ADMIN",), "/api/erp/admissions/applications")


@desktop_erp_bp.route("/api/desktop/erp/admissions/applications/<app_id>", methods=["GET", "PATCH"])
def proxy_admission_application_detail(app_id: str):
    uid = _valid_uuid(app_id)
    if not uid:
        return _bad_id_response("application_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/admissions/applications/{uid}")


@desktop_erp_bp.route("/api/desktop/erp/admissions/applications/<app_id>/<action>", methods=["POST"])
def proxy_admission_action(app_id: str, action: str):
    uid = _valid_uuid(app_id)
    if not uid:
        return _bad_id_response("application_id")
    if action not in _ADMISSION_ACTIONS:
        return _json_proxy_response({"ok": False, "status_code": 400, "error": {"code": "INVALID_ACTION", "message": "Unsupported admission action."}})
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/admissions/applications/{uid}/{action}", allow_empty_body=True)


@desktop_erp_bp.route("/api/desktop/erp/admissions/applications/<app_id>/medical-profile", methods=["GET", "PUT"])
def proxy_admission_medical(app_id: str):
    uid = _valid_uuid(app_id)
    if not uid:
        return _bad_id_response("application_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/admissions/applications/{uid}/medical-profile")


@desktop_erp_bp.route("/api/desktop/erp/admissions/applications/<app_id>/documents", methods=["GET", "POST"])
def proxy_admission_documents(app_id: str):
    uid = _valid_uuid(app_id)
    if not uid:
        return _bad_id_response("application_id")
    guard = _require_school_api_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard
    if request.method == "GET":
        return _json_proxy_response(erp_client.request("GET", f"/api/erp/admissions/applications/{uid}/documents", scope="school", params=request.args))
    if "file" not in request.files:
        return _json_proxy_response({"ok": False, "status_code": 400, "error": {"code": "VALIDATION_ERROR", "message": "Document file is required."}})
    uploaded = request.files["file"]
    form_data: dict[str, str] = {}
    if request.form.get("category"):
        form_data["category"] = str(request.form.get("category")).strip().upper()
    return _json_proxy_response(
        erp_client.request(
            "POST",
            f"/api/erp/admissions/applications/{uid}/documents",
            scope="school",
            data=form_data or None,
            files={"file": (uploaded.filename or "document.pdf", uploaded.read(), uploaded.mimetype or "application/octet-stream")},
        )
    )


@desktop_erp_bp.route("/api/desktop/erp/students", methods=["GET"])
def proxy_students_list():
    return _forward_school_json(("TEACHER_ADMIN", "TEACHER", "CASHIER"), "/api/erp/students")


@desktop_erp_bp.route("/api/desktop/erp/students/<student_id>", methods=["GET", "PATCH"])
def proxy_student_detail(student_id: str):
    uid = _valid_uuid(student_id)
    if not uid:
        return _bad_id_response("student_id")
    roles = ("TEACHER_ADMIN", "TEACHER", "CASHIER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, f"/api/erp/students/{uid}")


@desktop_erp_bp.route("/api/desktop/erp/students/<student_id>/identifiers", methods=["GET", "PATCH"])
def proxy_student_identifiers(student_id: str):
    uid = _valid_uuid(student_id)
    if not uid:
        return _bad_id_response("student_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/students/{uid}/identifiers")


@desktop_erp_bp.route("/api/desktop/erp/students/<student_id>/medical-profile", methods=["GET", "PUT"])
def proxy_student_medical(student_id: str):
    uid = _valid_uuid(student_id)
    if not uid:
        return _bad_id_response("student_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/students/{uid}/medical-profile")


@desktop_erp_bp.route("/api/desktop/erp/students/<student_id>/enrollments", methods=["GET"])
def proxy_student_enrollments(student_id: str):
    uid = _valid_uuid(student_id)
    if not uid:
        return _bad_id_response("student_id")
    return _forward_school_json(("TEACHER_ADMIN", "TEACHER", "CASHIER"), f"/api/erp/students/{uid}/enrollments")


@desktop_erp_bp.route("/api/desktop/erp/students/<student_id>/promotion-history", methods=["GET"])
def proxy_student_promotion_history(student_id: str):
    uid = _valid_uuid(student_id)
    if not uid:
        return _bad_id_response("student_id")
    return _forward_school_json(("TEACHER_ADMIN", "TEACHER"), f"/api/erp/students/{uid}/promotion-history")


@desktop_erp_bp.route("/api/desktop/erp/students/<student_id>/<lifecycle_op>", methods=["POST"])
def proxy_student_lifecycle(student_id: str, lifecycle_op: str):
    uid = _valid_uuid(student_id)
    if not uid:
        return _bad_id_response("student_id")
    if lifecycle_op not in _STUDENT_LIFECYCLE_OPS:
        return _json_proxy_response({"ok": False, "status_code": 400, "error": {"code": "INVALID_ACTION", "message": "Unsupported student lifecycle operation."}})
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/students/{uid}/{lifecycle_op}")


@desktop_erp_bp.route("/api/desktop/erp/students/<student_id>/guardians", methods=["GET", "POST"])
def proxy_student_guardians(student_id: str):
    uid = _valid_uuid(student_id)
    if not uid:
        return _bad_id_response("student_id")
    roles = ("TEACHER_ADMIN", "CASHIER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, f"/api/erp/students/{uid}/guardians")


@desktop_erp_bp.route("/api/desktop/erp/students/<student_id>/guardians/<link_id>", methods=["PATCH"])
def proxy_student_guardian_update(student_id: str, link_id: str):
    uid = _valid_uuid(student_id)
    lid = _valid_uuid(link_id)
    if not uid or not lid:
        return _bad_id_response("student_id or link_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/students/{uid}/guardians/{lid}")


@desktop_erp_bp.route("/api/desktop/erp/students/<student_id>/siblings", methods=["GET"])
def proxy_student_siblings(student_id: str):
    uid = _valid_uuid(student_id)
    if not uid:
        return _bad_id_response("student_id")
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), f"/api/erp/students/{uid}/siblings")


@desktop_erp_bp.route("/api/desktop/erp/students/<student_id>/photo", methods=["POST"])
def proxy_student_photo_upload(student_id: str):
    uid = _valid_uuid(student_id)
    if not uid:
        return _bad_id_response("student_id")
    guard = _require_school_api_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard
    if "file" not in request.files:
        return _json_proxy_response({"ok": False, "status_code": 400, "error": {"code": "VALIDATION_ERROR", "message": "Photo file is required."}})
    uploaded = request.files["file"]
    try:
        opt_bytes, opt_name, opt_mime = optimize_student_photo(
            uploaded.read(),
            uploaded.filename or "student_photo.jpg",
        )
    except ValueError as exc:
        return _json_proxy_response({"ok": False, "status_code": 400, "error": {"code": "INVALID_IMAGE", "message": str(exc)}})
    res = erp_client.request(
        "POST",
        f"/api/erp/students/{uid}/photo",
        scope="school",
        files={"file": (opt_name, opt_bytes, opt_mime)},
    )
    if res.get("ok"):
        ERPCentralCache.invalidate(erp_client.get_cache_scope(), categories=("students",))
    return _json_proxy_response(res)


@desktop_erp_bp.route("/api/desktop/erp/students/<student_id>/documents", methods=["GET", "POST"])
def proxy_student_documents(student_id: str):
    uid = _valid_uuid(student_id)
    if not uid:
        return _bad_id_response("student_id")
    guard = _require_school_api_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard
    if request.method == "GET":
        return _json_proxy_response(erp_client.request("GET", f"/api/erp/students/{uid}/documents", scope="school", params=request.args))
    if "file" not in request.files:
        return _json_proxy_response({"ok": False, "status_code": 400, "error": {"code": "VALIDATION_ERROR", "message": "Document file is required."}})
    uploaded = request.files["file"]
    form_data: dict[str, str] = {}
    if request.form.get("category"):
        form_data["category"] = str(request.form.get("category")).strip().upper()
    if "set_as_student_photo" in request.form:
        form_data["set_as_student_photo"] = str(request.form.get("set_as_student_photo")).strip().lower()
    return _json_proxy_response(
        erp_client.request(
            "POST",
            f"/api/erp/students/{uid}/documents",
            scope="school",
            data=form_data or None,
            files={"file": (uploaded.filename or "document.pdf", uploaded.read(), uploaded.mimetype or "application/octet-stream")},
        )
    )


@desktop_erp_bp.route("/api/desktop/erp/guardians", methods=["GET", "POST"])
def proxy_guardians():
    roles = ("TEACHER_ADMIN", "CASHIER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, "/api/erp/guardians")


@desktop_erp_bp.route("/api/desktop/erp/guardians/links", methods=["GET"])
def proxy_guardian_links():
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), "/api/erp/guardians/links")


@desktop_erp_bp.route("/api/desktop/erp/guardians/<guardian_id>", methods=["GET", "PATCH"])
def proxy_guardian_detail(guardian_id: str):
    uid = _valid_uuid(guardian_id)
    if not uid:
        return _bad_id_response("guardian_id")
    roles = ("TEACHER_ADMIN", "CASHIER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, f"/api/erp/guardians/{uid}")


@desktop_erp_bp.route("/api/desktop/erp/files/<file_id>/download", methods=["GET"])
def proxy_private_file_download(file_id: str):
    uid = _valid_uuid(file_id)
    if not uid:
        return _bad_id_response("file_id")
    return _stream_school_binary(("TEACHER_ADMIN", "TEACHER"), f"/api/erp/files/{uid}/download")


@desktop_erp_bp.route("/api/desktop/erp/enrollments", methods=["GET", "POST"])
def proxy_enrollments():
    roles = ("TEACHER_ADMIN", "TEACHER", "CASHIER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, "/api/erp/enrollments")


@desktop_erp_bp.route("/api/desktop/erp/enrollments/<enrollment_id>", methods=["GET", "PATCH"])
def proxy_enrollment_detail(enrollment_id: str):
    uid = _valid_uuid(enrollment_id)
    if not uid:
        return _bad_id_response("enrollment_id")
    roles = ("TEACHER_ADMIN", "TEACHER", "CASHIER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, f"/api/erp/enrollments/{uid}")


@desktop_erp_bp.route("/api/desktop/erp/students/import/template", methods=["GET"])
def proxy_student_import_template():
    return _stream_school_binary(("TEACHER_ADMIN",), "/api/erp/students/import/template")


@desktop_erp_bp.route("/api/desktop/erp/students/import/preview", methods=["POST"])
def proxy_student_import_preview():
    guard = _require_school_api_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard
    if "file" not in request.files:
        return _json_proxy_response({"ok": False, "status_code": 400, "error": {"code": "VALIDATION_ERROR", "message": "Import CSV/XLSX file is required."}})
    uploaded = request.files["file"]
    raw_bytes = uploaded.read()
    if not raw_bytes:
        return _json_proxy_response({"ok": False, "status_code": 400, "error": {"code": "EMPTY_FILE", "message": "Uploaded import file is empty."}})
    form_data: dict[str, str] = {}
    for key in ("default_academic_year_id", "default_class_id", "class_mapping_json", "session_mapping_json"):
        val = (request.form.get(key) or "").strip()
        if val:
            form_data[key] = val
    return _json_proxy_response(
        erp_client.request(
            "POST",
            "/api/erp/students/import/preview",
            scope="school",
            data=form_data or None,
            files={"file": (uploaded.filename or "students_import.xlsx", raw_bytes, uploaded.mimetype or "application/octet-stream")},
            bulk=True,
        )
    )


@desktop_erp_bp.route("/api/desktop/erp/students/import/execute", methods=["POST"])
def proxy_student_import_execute():
    return _forward_school_json(("TEACHER_ADMIN",), "/api/erp/students/import/execute", bulk=True)


@desktop_erp_bp.route("/api/desktop/erp/students/import/<batch_id>/errors", methods=["GET"])
def proxy_student_import_errors(batch_id: str):
    uid = _valid_uuid(batch_id)
    if not uid:
        return _bad_id_response("batch_id")
    return _stream_school_binary(("TEACHER_ADMIN",), f"/api/erp/students/import/{uid}/errors")


@desktop_erp_bp.route("/api/desktop/erp/students/promotion/preview", methods=["POST"])
def proxy_student_promotion_preview():
    return _forward_school_json(("TEACHER_ADMIN",), "/api/erp/students/promotion/preview", bulk=True)


@desktop_erp_bp.route("/api/desktop/erp/students/promotion/execute", methods=["POST"])
def proxy_student_promotion_execute():
    return _forward_school_json(("TEACHER_ADMIN",), "/api/erp/students/promotion/execute", bulk=True)


# ==============================================================================
# 10. Read-Only Student Attendance, Notices & Centralized Reports Hub
# ==============================================================================


@desktop_erp_bp.route("/api/desktop/erp/student-attendance/history", methods=["GET"])
def proxy_student_attendance_history():
    return _forward_school_json(("TEACHER_ADMIN", "TEACHER"), "/api/erp/student-attendance/history")


@desktop_erp_bp.route("/api/desktop/erp/student-attendance/reports/<report_name>", methods=["GET"])
def proxy_student_attendance_report(report_name: str):
    clean_name = (report_name or "").strip().lower()
    if clean_name not in _ATTENDANCE_REPORTS:
        return _json_proxy_response({"ok": False, "status_code": 404, "error": {"code": "UNKNOWN_REPORT", "message": "Unsupported student attendance report."}})
    return _forward_school_json(("TEACHER_ADMIN", "TEACHER"), f"/api/erp/student-attendance/reports/{clean_name}")


@desktop_erp_bp.route("/api/desktop/erp/communication/notices", methods=["GET", "POST"])
def proxy_communication_notices():
    roles = ("TEACHER_ADMIN", "TEACHER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, "/api/erp/communication/notices")


@desktop_erp_bp.route("/api/desktop/erp/communication/notices/<notice_id>", methods=["GET", "PATCH"])
def proxy_communication_notice_detail(notice_id: str):
    uid = _valid_uuid(notice_id)
    if not uid:
        return _bad_id_response("notice_id")
    roles = ("TEACHER_ADMIN", "TEACHER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, f"/api/erp/communication/notices/{uid}")


@desktop_erp_bp.route("/api/desktop/erp/communication/notices/<notice_id>/<action>", methods=["POST"])
def proxy_communication_notice_lifecycle(notice_id: str, action: str):
    uid = _valid_uuid(notice_id)
    if not uid:
        return _bad_id_response("notice_id")
    if action not in ("publish", "archive"):
        return _json_proxy_response({"ok": False, "status_code": 400, "error": {"code": "INVALID_ACTION", "message": "Unsupported notice lifecycle action."}})
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/communication/notices/{uid}/{action}", allow_empty_body=True)


@desktop_erp_bp.route("/api/desktop/erp/reports/catalog", methods=["GET"])
def proxy_reports_catalog():
    return _forward_school_json(("TEACHER_ADMIN", "TEACHER", "CASHIER"), "/api/erp/reports/catalog")


@desktop_erp_bp.route("/api/desktop/erp/reports/<report_key>", methods=["GET"])
def proxy_reports_execute(report_key: str):
    clean_key = (report_key or "").strip().lower()
    if clean_key not in _CENTRALIZED_REPORT_KEYS:
        return _json_proxy_response({"ok": False, "status_code": 404, "error": {"code": "UNKNOWN_REPORT", "message": "Unsupported report key."}})
    if clean_key == "transport_route_occupancy":
        allowed = ("TEACHER_ADMIN",)
    elif clean_key == "exam_results_summary":
        allowed = ("TEACHER_ADMIN", "TEACHER")
    else:
        allowed = ("TEACHER_ADMIN", "TEACHER", "CASHIER")
    return _forward_school_json(allowed, f"/api/erp/reports/{clean_key}")


# ==============================================================================
# 11. Step 13A.4 Views: Fee Management & Manual Payments
# ==============================================================================

_STRUCTURE_ACTIONS = frozenset({"revisions", "activate", "finalize", "archive"})
_CONCESSION_ACTIONS = frozenset({"approve", "reject", "revoke"})
_BILLING_REPORT_NAMES = frozenset({"demand", "outstanding", "concessions", "invoice_status", "student_dues", "class_summary"})
_PAYMENT_REPORT_NAMES = frozenset({"daily", "mode_wise", "class_wise", "cashier_wise", "student_wise", "outstanding", "advances", "exceptions"})
_REFUND_ACTIONS = frozenset({"approve", "reject", "cancel", "complete"})


def _fee_management_context(initial_section: str) -> dict[str, Any]:
    erp_client.fetch_effective_access()
    readiness = erp_client.fetch_readiness()
    role = str(session.get("role") or "").upper()
    perms = ROLE_DESKTOP_PERMISSIONS.get(role, frozenset())
    rebate_authorize = role == "TEACHER_ADMIN" and "billing:invoices:generate" in perms and "payments:collect" in perms
    scope = erp_client.get_cache_scope()
    if not ERPCentralCache.is_stage1_fresh(scope):
        erp_client.preload_central_cache(force=False, async_stage1=True)
    return {
        "user": session.get("admin_user"),
        "desktop_role": role,
        "readiness": readiness,
        "initial_section": initial_section,
        "cache_status": ERPCentralCache.get_status(scope),
        "payment_modes": list(MANUAL_PAYMENT_MODES),
        "bill_caps": {
            "heads_write": "fees:heads:write" in perms,
            "structures_write": "fees:structures:write" in perms,
            "assignments_write": "fees:assignments:write" in perms,
            "concessions_write": "fees:concessions:write" in perms,
            "concessions_approve": "fees:concessions:approve" in perms,
            "rebate_authorize": rebate_authorize,
            "policies_write": "fees:policies:write" in perms,
            "periods_write": "billing:periods:write" in perms,
            "late_fees_write": "billing:late_fees:write" in perms,
            "late_fees_apply": "billing:late_fees:apply" in perms,
            "invoices_generate": "billing:invoices:generate" in perms,
            "invoices_bulk": "billing:invoices:bulk_generate" in perms,
            "invoices_void": "billing:invoices:void" in perms,
            "supplementary_charges": (
                "billing:supplementary_charges:preview" in perms
                and "billing:supplementary_charges:create" in perms
            ),
            "reports_finance": "reports:finance:read" in perms,
        },
        "pay_caps": {
            "collect": "payments:collect" in perms,
            "rebate_authorize": rebate_authorize,
            "advance_utilize": "payments:advance:utilize" in perms,
            "refund_request": "payments:refunds:request" in perms,
            "refund_approve": "payments:refunds:approve" in perms,
            "refund_complete": "payments:refunds:complete" in perms,
            "reversal_manage": "payments:reversals:manage" in perms,
            "cheque_collect": "payments:cheques:collect" in perms,
            "cheque_manage": "payments:cheques:manage" in perms,
            "reports_read": "payments:reports:read" in perms,
            "closings_submit": "payments:closings:submit" in perms,
            "closings_approve": "payments:closings:approve" in perms,
            "files_read": "files:read" in perms,
        },
    }


@desktop_erp_bp.route("/erp/billing")
def erp_billing_view():
    guard = _require_school_role(("TEACHER_ADMIN", "CASHIER"))
    if guard is not None:
        return guard
    ctx = _fee_management_context("setup" if "fees:structures:write" in ROLE_DESKTOP_PERMISSIONS.get(str(session.get("role") or "").upper(), frozenset()) else "dues")
    return _no_store_html(render_template("erp_billing.html", **ctx))


@desktop_erp_bp.route("/erp/payments")
def erp_payments_view():
    guard = _require_school_role(("TEACHER_ADMIN", "CASHIER"))
    if guard is not None:
        return guard
    ctx = _fee_management_context("collect")
    return _no_store_html(render_template("erp_payments.html", **ctx))


# ==============================================================================
# 12. Billing & Fee Setup Proxies (/api/desktop/erp/billing/*)
# ==============================================================================


@desktop_erp_bp.route("/api/desktop/erp/billing/fee-heads", methods=["GET", "POST"])
def proxy_bill_fee_heads():
    roles = ("TEACHER_ADMIN", "CASHIER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, "/api/erp/billing/fee-heads")


@desktop_erp_bp.route("/api/desktop/erp/billing/fee-heads/<head_id>", methods=["GET", "PATCH"])
def proxy_bill_fee_head_detail(head_id: str):
    uid = _valid_uuid(head_id)
    if not uid:
        return _bad_id_response("head_id")
    roles = ("TEACHER_ADMIN", "CASHIER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, f"/api/erp/billing/fee-heads/{uid}")


@desktop_erp_bp.route("/api/desktop/erp/billing/policy", methods=["GET", "PUT"])
def proxy_bill_policy():
    roles = ("TEACHER_ADMIN", "CASHIER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, "/api/erp/billing/policy")


@desktop_erp_bp.route("/api/desktop/erp/billing/billing-periods", methods=["GET", "POST"])
def proxy_bill_periods():
    roles = ("TEACHER_ADMIN", "CASHIER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, "/api/erp/billing/billing-periods")


@desktop_erp_bp.route("/api/desktop/erp/billing/fee-structures", methods=["GET", "POST"])
def proxy_bill_structures():
    roles = ("TEACHER_ADMIN", "CASHIER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, "/api/erp/billing/fee-structures")


@desktop_erp_bp.route("/api/desktop/erp/billing/fee-structures/<structure_id>", methods=["GET", "PATCH"])
def proxy_bill_structure_detail(structure_id: str):
    uid = _valid_uuid(structure_id)
    if not uid:
        return _bad_id_response("structure_id")
    roles = ("TEACHER_ADMIN", "CASHIER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, f"/api/erp/billing/fee-structures/{uid}")


@desktop_erp_bp.route("/api/desktop/erp/billing/fee-structures/<structure_id>/<action>", methods=["POST"])
def proxy_bill_structure_action(structure_id: str, action: str):
    uid = _valid_uuid(structure_id)
    if not uid:
        return _bad_id_response("structure_id")
    if action not in _STRUCTURE_ACTIONS:
        return _json_proxy_response({"ok": False, "status_code": 400, "error": {"code": "INVALID_ACTION", "message": "Unsupported structure action."}})
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/billing/fee-structures/{uid}/{action}", allow_empty_body=True)


@desktop_erp_bp.route("/api/desktop/erp/billing/student-fee-assignments", methods=["GET", "POST"])
def proxy_bill_assignments():
    roles = ("TEACHER_ADMIN", "CASHIER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, "/api/erp/billing/student-fee-assignments")


@desktop_erp_bp.route("/api/desktop/erp/billing/student-fee-assignments/<assignment_id>/deactivate", methods=["POST"])
def proxy_bill_assignment_deactivate(assignment_id: str):
    uid = _valid_uuid(assignment_id)
    if not uid:
        return _bad_id_response("assignment_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/billing/student-fee-assignments/{uid}/deactivate", allow_empty_body=True)


@desktop_erp_bp.route("/api/desktop/erp/billing/concessions", methods=["GET", "POST"])
def proxy_bill_concessions():
    roles = ("TEACHER_ADMIN", "CASHIER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, "/api/erp/billing/concessions")


@desktop_erp_bp.route("/api/desktop/erp/billing/concessions/<concession_id>/<action>", methods=["POST"])
def proxy_bill_concession_action(concession_id: str, action: str):
    uid = _valid_uuid(concession_id)
    if not uid:
        return _bad_id_response("concession_id")
    if action not in _CONCESSION_ACTIONS:
        return _json_proxy_response({"ok": False, "status_code": 400, "error": {"code": "INVALID_ACTION", "message": "Unsupported concession action."}})
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/billing/concessions/{uid}/{action}", allow_empty_body=True)


@desktop_erp_bp.route("/api/desktop/erp/billing/late-fee-rules", methods=["GET", "POST"])
def proxy_bill_late_fee_rules():
    roles = ("TEACHER_ADMIN", "CASHIER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, "/api/erp/billing/late-fee-rules")


@desktop_erp_bp.route("/api/desktop/erp/billing/late-fee-rules/<rule_id>", methods=["PATCH"])
def proxy_bill_late_fee_rule_update(rule_id: str):
    uid = _valid_uuid(rule_id)
    if not uid:
        return _bad_id_response("rule_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/billing/late-fee-rules/{uid}")


@desktop_erp_bp.route("/api/desktop/erp/billing/invoices/<invoice_id>/apply-late-fee", methods=["POST"])
def proxy_bill_apply_late_fee(invoice_id: str):
    uid = _valid_uuid(invoice_id)
    if not uid:
        return _bad_id_response("invoice_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/billing/invoices/{uid}/apply-late-fee")


@desktop_erp_bp.route("/api/desktop/erp/billing/invoices", methods=["GET"])
def proxy_bill_invoices_list():
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), "/api/erp/billing/invoices")


@desktop_erp_bp.route("/api/desktop/erp/billing/invoices/<invoice_id>", methods=["GET"])
def proxy_bill_invoice_detail(invoice_id: str):
    uid = _valid_uuid(invoice_id)
    if not uid:
        return _bad_id_response("invoice_id")
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), f"/api/erp/billing/invoices/{uid}")


@desktop_erp_bp.route("/api/desktop/erp/billing/prerequisites", methods=["GET"])
def proxy_bill_prerequisites():
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), "/api/erp/billing/prerequisites")


@desktop_erp_bp.route("/api/desktop/erp/billing/invoices/preview", methods=["POST"])
def proxy_bill_invoice_preview():
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), "/api/erp/billing/invoices/preview")


@desktop_erp_bp.route("/api/desktop/erp/billing/invoices/generate", methods=["POST"])
def proxy_bill_invoice_generate():
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), "/api/erp/billing/invoices/generate")


@desktop_erp_bp.route("/api/desktop/erp/billing/invoices/supplementary/preview", methods=["POST"])
def proxy_bill_supplementary_preview():
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), "/api/erp/billing/invoices/supplementary/preview")


@desktop_erp_bp.route("/api/desktop/erp/billing/invoices/supplementary/generate", methods=["POST"])
def proxy_bill_supplementary_generate():
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), "/api/erp/billing/invoices/supplementary/generate")


@desktop_erp_bp.route("/api/desktop/erp/billing/invoices/bulk-preview", methods=["POST"])
def proxy_bill_invoice_bulk_preview():
    return _forward_school_json(("TEACHER_ADMIN",), "/api/erp/billing/invoices/bulk-preview", bulk=True)


@desktop_erp_bp.route("/api/desktop/erp/billing/invoices/bulk-generate", methods=["POST"])
def proxy_bill_invoice_bulk_generate():
    return _forward_school_json(("TEACHER_ADMIN",), "/api/erp/billing/invoices/bulk-generate", bulk=True)


@desktop_erp_bp.route("/api/desktop/erp/billing/invoices/<invoice_id>/void", methods=["POST"])
def proxy_bill_invoice_void(invoice_id: str):
    uid = _valid_uuid(invoice_id)
    if not uid:
        return _bad_id_response("invoice_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/billing/invoices/{uid}/void")


@desktop_erp_bp.route("/api/desktop/erp/billing/invoices/<invoice_id>/document-data", methods=["GET"])
def proxy_bill_invoice_doc_data(invoice_id: str):
    uid = _valid_uuid(invoice_id)
    if not uid:
        return _bad_id_response("invoice_id")
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), f"/api/erp/billing/invoices/{uid}/document-data")


@desktop_erp_bp.route("/api/desktop/erp/billing/students/<student_id>/statement", methods=["GET"])
def proxy_bill_student_statement(student_id: str):
    uid = _valid_uuid(student_id)
    if not uid:
        return _bad_id_response("student_id")
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), f"/api/erp/billing/students/{uid}/statement")


@desktop_erp_bp.route("/api/desktop/erp/billing/reports/<report_name>", methods=["GET"])
def proxy_bill_report(report_name: str):
    clean = (report_name or "").strip().lower()
    if clean not in _BILLING_REPORT_NAMES:
        return _json_proxy_response({"ok": False, "status_code": 404, "error": {"code": "UNKNOWN_REPORT", "message": "Unsupported billing report."}})
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/billing/reports/{clean}")


# ==============================================================================
# 13. Payments, Receipts, Refunds, Reversals, Cheques & Cashier Closing Proxies
# ==============================================================================


@desktop_erp_bp.route("/api/desktop/erp/payments/students/<student_id>/<sub_res>", methods=["GET"])
def proxy_pay_student_sub(student_id: str, sub_res: str):
    uid = _valid_uuid(student_id)
    if not uid:
        return _bad_id_response("student_id")
    if sub_res not in ("outstanding", "family", "advances", "history"):
        return _json_proxy_response({"ok": False, "status_code": 404, "error": {"code": "NOT_FOUND", "message": "Unknown student payment resource."}})
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), f"/api/erp/payments/students/{uid}/{sub_res}")


@desktop_erp_bp.route("/api/desktop/erp/payments/guardians/<guardian_id>/outstanding", methods=["GET"])
def proxy_pay_guardian_outstanding(guardian_id: str):
    uid = _valid_uuid(guardian_id)
    if not uid:
        return _bad_id_response("guardian_id")
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), f"/api/erp/payments/guardians/{uid}/outstanding")


@desktop_erp_bp.route("/api/desktop/erp/payments", methods=["GET", "POST"])
def proxy_payments_root():
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), "/api/erp/payments")


@desktop_erp_bp.route("/api/desktop/erp/payments/preview", methods=["POST"])
def proxy_payments_preview():
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), "/api/erp/payments/preview")


@desktop_erp_bp.route("/api/desktop/erp/payments/<payment_id>", methods=["GET"])
def proxy_payment_detail(payment_id: str):
    uid = _valid_uuid(payment_id)
    if not uid:
        return _bad_id_response("payment_id")
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), f"/api/erp/payments/{uid}")


@desktop_erp_bp.route("/api/desktop/erp/payments/<payment_id>/allocations", methods=["GET"])
def proxy_payment_allocations(payment_id: str):
    uid = _valid_uuid(payment_id)
    if not uid:
        return _bad_id_response("payment_id")
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), f"/api/erp/payments/{uid}/allocations")


@desktop_erp_bp.route("/api/desktop/erp/payments/advances/preview", methods=["POST"])
def proxy_payments_adv_preview():
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), "/api/erp/payments/advances/preview")


@desktop_erp_bp.route("/api/desktop/erp/payments/advances/utilize", methods=["POST"])
def proxy_payments_adv_utilize():
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), "/api/erp/payments/advances/utilize")


@desktop_erp_bp.route("/api/desktop/erp/payments/receipts", methods=["GET"])
def proxy_receipts_list():
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), "/api/erp/payments/receipts")


@desktop_erp_bp.route("/api/desktop/erp/payments/receipts/<receipt_id>", methods=["GET"])
def proxy_receipt_detail(receipt_id: str):
    uid = _valid_uuid(receipt_id)
    if not uid:
        return _bad_id_response("receipt_id")
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), f"/api/erp/payments/receipts/{uid}")


@desktop_erp_bp.route("/api/desktop/erp/payments/receipts/<receipt_id>/document-data", methods=["GET"])
def proxy_receipt_doc_data(receipt_id: str):
    uid = _valid_uuid(receipt_id)
    if not uid:
        return _bad_id_response("receipt_id")
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), f"/api/erp/payments/receipts/{uid}/document-data")


@desktop_erp_bp.route("/api/desktop/erp/payments/receipts/<receipt_id>/share-contacts", methods=["GET"])
def proxy_receipt_share_contacts(receipt_id: str):
    uid = _valid_uuid(receipt_id)
    if not uid:
        return _bad_id_response("receipt_id")
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), f"/api/erp/payments/receipts/{uid}/share-contacts")


@desktop_erp_bp.route("/api/desktop/erp/receipts/share-capabilities", methods=["GET"])
def receipt_share_capabilities():
    guard = _require_school_api_role(("TEACHER_ADMIN", "CASHIER"))
    if guard is not None:
        return guard
    return _json_proxy_response({"ok": True, "status_code": 200, "data": detect_share_capabilities()})


@desktop_erp_bp.route("/api/desktop/erp/receipts/normalize-phone", methods=["POST"])
def receipt_normalize_phone():
    guard = _require_school_api_role(("TEACHER_ADMIN", "CASHIER"))
    if guard is not None:
        return guard
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return _json_proxy_response(
            {"ok": False, "status_code": 400, "error": {"code": "VALIDATION_ERROR", "message": "Invalid JSON body."}}
        )
    res = normalize_phone_number(body.get("phone"))
    return _json_proxy_response(
        {
            "ok": bool(res.get("ok")),
            "status_code": 200 if res.get("ok") else 400,
            "data": res if res.get("ok") else None,
            "error": None if res.get("ok") else {"code": "INVALID_PHONE", "message": res.get("error") or "Invalid phone number."},
        }
    )


@desktop_erp_bp.route("/api/desktop/erp/receipts/prepare-share", methods=["POST"])
def receipt_prepare_share():
    guard = _require_school_api_role(("TEACHER_ADMIN", "CASHIER"))
    if guard is not None:
        return guard
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return _json_proxy_response(
            {"ok": False, "status_code": 400, "error": {"code": "VALIDATION_ERROR", "message": "Request body must be a JSON object."}}
        )
    try:
        result = prepare_and_launch_share(
            channel=str(body.get("channel") or ""),
            receipt_no=str(body.get("receipt_no") or ""),
            pdf_base64=str(body.get("pdf_base64") or ""),
            recipient=body.get("recipient"),
            message=str(body.get("message") or ""),
            subject=str(body.get("subject") or ""),
            confirm_recipient=bool(body.get("confirm_recipient")),
            reveal_file=bool(body.get("reveal_file")),
        )
    except ValueError as exc:
        return _json_proxy_response(
            {"ok": False, "status_code": 400, "error": {"code": "SHARE_VALIDATION_ERROR", "message": str(exc)}}
        )
    return _json_proxy_response({"ok": True, "status_code": 200, "data": result, "message": result.get("message") or "OK"})


@desktop_erp_bp.route("/api/desktop/erp/payments/<payment_id>/refund-eligibility", methods=["GET"])
def proxy_payment_refund_eligibility(payment_id: str):
    uid = _valid_uuid(payment_id)
    if not uid:
        return _bad_id_response("payment_id")
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), f"/api/erp/payments/{uid}/refund-eligibility")


@desktop_erp_bp.route("/api/desktop/erp/payments/refunds", methods=["GET", "POST"])
def proxy_refunds_root():
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), "/api/erp/payments/refunds")


@desktop_erp_bp.route("/api/desktop/erp/payments/refunds/<refund_id>", methods=["GET"])
def proxy_refund_detail(refund_id: str):
    uid = _valid_uuid(refund_id)
    if not uid:
        return _bad_id_response("refund_id")
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), f"/api/erp/payments/refunds/{uid}")


@desktop_erp_bp.route("/api/desktop/erp/payments/refunds/<refund_id>/<action>", methods=["POST"])
def proxy_refund_action(refund_id: str, action: str):
    uid = _valid_uuid(refund_id)
    if not uid:
        return _bad_id_response("refund_id")
    if action not in _REFUND_ACTIONS:
        return _json_proxy_response({"ok": False, "status_code": 400, "error": {"code": "INVALID_ACTION", "message": "Unsupported refund action."}})
    roles = ("TEACHER_ADMIN", "CASHIER") if action == "cancel" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, f"/api/erp/payments/refunds/{uid}/{action}", allow_empty_body=True)


@desktop_erp_bp.route("/api/desktop/erp/payments/<payment_id>/reversal-eligibility", methods=["GET"])
def proxy_reversal_eligibility(payment_id: str):
    uid = _valid_uuid(payment_id)
    if not uid:
        return _bad_id_response("payment_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/payments/{uid}/reversal-eligibility")


@desktop_erp_bp.route("/api/desktop/erp/payments/<payment_id>/reverse", methods=["POST"])
def proxy_reverse_payment(payment_id: str):
    uid = _valid_uuid(payment_id)
    if not uid:
        return _bad_id_response("payment_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/payments/{uid}/reverse")


@desktop_erp_bp.route("/api/desktop/erp/payments/cheques", methods=["GET", "POST"])
def proxy_cheques_root():
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), "/api/erp/payments/cheques")


@desktop_erp_bp.route("/api/desktop/erp/payments/cheques/<payment_id>", methods=["GET"])
def proxy_cheque_detail(payment_id: str):
    uid = _valid_uuid(payment_id)
    if not uid:
        return _bad_id_response("payment_id")
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), f"/api/erp/payments/cheques/{uid}")


@desktop_erp_bp.route("/api/desktop/erp/payments/cheques/<payment_id>/<action>", methods=["POST"])
def proxy_cheque_action(payment_id: str, action: str):
    uid = _valid_uuid(payment_id)
    if not uid:
        return _bad_id_response("payment_id")
    if action not in ("clear", "bounce"):
        return _json_proxy_response({"ok": False, "status_code": 400, "error": {"code": "INVALID_ACTION", "message": "Unsupported cheque action."}})
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/payments/cheques/{uid}/{action}")


@desktop_erp_bp.route("/api/desktop/erp/payments/dashboard-summary", methods=["GET"])
def proxy_fee_dashboard_summary():
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), "/api/erp/payments/dashboard-summary")


@desktop_erp_bp.route("/api/desktop/erp/payments/reports/<report_name>", methods=["GET"])
def proxy_payment_report(report_name: str):
    clean = (report_name or "").strip().lower()
    if clean not in _PAYMENT_REPORT_NAMES:
        return _json_proxy_response({"ok": False, "status_code": 404, "error": {"code": "UNKNOWN_REPORT", "message": "Unsupported collection report."}})
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), f"/api/erp/payments/reports/{clean}")


@desktop_erp_bp.route("/api/desktop/erp/payments/cashier-closings/preview", methods=["GET"])
def proxy_cashier_closing_preview():
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), "/api/erp/payments/cashier-closings/preview")


@desktop_erp_bp.route("/api/desktop/erp/payments/cashier-closings", methods=["GET", "POST"])
def proxy_cashier_closings_root():
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), "/api/erp/payments/cashier-closings")


@desktop_erp_bp.route("/api/desktop/erp/payments/cashier-closings/<closing_id>", methods=["GET"])
def proxy_cashier_closing_detail(closing_id: str):
    uid = _valid_uuid(closing_id)
    if not uid:
        return _bad_id_response("closing_id")
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), f"/api/erp/payments/cashier-closings/{uid}")


@desktop_erp_bp.route("/api/desktop/erp/payments/cashier-closings/<closing_id>/approve", methods=["POST"])
def proxy_cashier_closing_approve(closing_id: str):
    uid = _valid_uuid(closing_id)
    if not uid:
        return _bad_id_response("closing_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/payments/cashier-closings/{uid}/approve")


# ==============================================================================
# 14. Step 13A.5 Views: Examinations & Transport Management
# ==============================================================================


@desktop_erp_bp.route("/erp/exams")
def erp_exams_view():
    guard = _require_school_role(("TEACHER_ADMIN", "TEACHER"))
    if guard is not None:
        return guard
    erp_client.fetch_effective_access()
    readiness = erp_client.fetch_readiness()
    role = str(session.get("role") or "").upper()
    perms = ROLE_DESKTOP_PERMISSIONS.get(role, frozenset())
    exam_caps = {
        "manage": "exams:manage" in perms,
        "grading": "exams:grading:manage" in perms,
        "schedules_write": "exams:schedules:write" in perms,
        "admit_read": "admit_cards:read" in perms,
        "admit_issue": "admit_cards:issue" in perms,
        "override_fee": "admit_cards:override_fee_gate" in perms,
        "marks_write": "exams:marks:write" in perms,
        "results_publish": "exams:results:publish" in perms,
        "results_read": "exams:results:read" in perms,
    }
    return _no_store_html(
        render_template("erp_exams.html", user=session.get("admin_user"), readiness=readiness, exam_caps=exam_caps)
    )


@desktop_erp_bp.route("/erp/transport")
def erp_transport_view():
    guard = _require_school_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard
    erp_client.fetch_effective_access()
    readiness = erp_client.fetch_readiness()
    role = str(session.get("role") or "").upper()
    perms = ROLE_DESKTOP_PERMISSIONS.get(role, frozenset())
    transport_caps = {
        "routes_write": "transport:routes:write" in perms,
        "assignments_read": "transport:assignments:read" in perms,
        "assignments_write": "transport:assignments:write" in perms,
        "assignments_ready": bool(readiness.get("ready") and readiness.get("migration_021_applied", False)),
    }
    return _no_store_html(
        render_template("erp_transport.html", user=session.get("admin_user"), readiness=readiness, transport_caps=transport_caps)
    )


# ==============================================================================
# 15. Step 13A.5 Examinations, Admit Cards & Report Cards Proxies
# ==============================================================================


@desktop_erp_bp.route("/api/desktop/erp/exams/grading-scales", methods=["GET", "PUT"])
def proxy_exams_grading_scales():
    roles = ("TEACHER_ADMIN", "TEACHER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, "/api/erp/exams/grading-scales")


@desktop_erp_bp.route("/api/desktop/erp/exams/eligibility-rules", methods=["GET", "POST"])
def proxy_exams_eligibility_rules():
    return _forward_school_json(("TEACHER_ADMIN",), "/api/erp/exams/eligibility-rules")


@desktop_erp_bp.route("/api/desktop/erp/exams", methods=["GET", "POST"])
def proxy_exams_root():
    roles = ("TEACHER_ADMIN", "TEACHER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, "/api/erp/exams")


@desktop_erp_bp.route("/api/desktop/erp/exams/<exam_id>", methods=["GET", "PATCH"])
def proxy_exam_detail(exam_id: str):
    uid = _valid_uuid(exam_id)
    if not uid:
        return _bad_id_response("exam_id")
    roles = ("TEACHER_ADMIN", "TEACHER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, f"/api/erp/exams/{uid}")


@desktop_erp_bp.route("/api/desktop/erp/exams/<exam_id>/schedules", methods=["GET", "POST"])
def proxy_exam_schedules(exam_id: str):
    uid = _valid_uuid(exam_id)
    if not uid:
        return _bad_id_response("exam_id")
    roles = ("TEACHER_ADMIN", "TEACHER") if request.method == "GET" else ("TEACHER_ADMIN",)
    return _forward_school_json(roles, f"/api/erp/exams/{uid}/schedules")


@desktop_erp_bp.route("/api/desktop/erp/exams/<exam_id>/schedules/<schedule_id>", methods=["PATCH"])
def proxy_exam_schedule_update(exam_id: str, schedule_id: str):
    e_uid = _valid_uuid(exam_id)
    if not e_uid:
        return _bad_id_response("exam_id")
    s_uid = _valid_uuid(schedule_id)
    if not s_uid:
        return _bad_id_response("schedule_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/exams/{e_uid}/schedules/{s_uid}")


@desktop_erp_bp.route("/api/desktop/erp/exams/<exam_id>/admit-cards/eligibility", methods=["GET"])
def proxy_exam_admit_eligibility(exam_id: str):
    e_uid = _valid_uuid(exam_id)
    if not e_uid:
        return _bad_id_response("exam_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/exams/{e_uid}/admit-cards/eligibility")


@desktop_erp_bp.route("/api/desktop/erp/exams/<exam_id>/admit-cards/issue", methods=["POST"])
def proxy_exam_admit_issue(exam_id: str):
    e_uid = _valid_uuid(exam_id)
    if not e_uid:
        return _bad_id_response("exam_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/exams/{e_uid}/admit-cards/issue", bulk=True)


@desktop_erp_bp.route("/api/desktop/erp/exams/<exam_id>/admit-cards", methods=["GET"])
def proxy_exam_admit_list(exam_id: str):
    e_uid = _valid_uuid(exam_id)
    if not e_uid:
        return _bad_id_response("exam_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/exams/{e_uid}/admit-cards")


@desktop_erp_bp.route("/api/desktop/erp/exams/<exam_id>/admit-cards/<admit_card_id>/revoke", methods=["POST"])
def proxy_exam_admit_revoke(exam_id: str, admit_card_id: str):
    e_uid = _valid_uuid(exam_id)
    if not e_uid:
        return _bad_id_response("exam_id")
    a_uid = _valid_uuid(admit_card_id)
    if not a_uid:
        return _bad_id_response("admit_card_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/exams/{e_uid}/admit-cards/{a_uid}/revoke")


@desktop_erp_bp.route("/api/desktop/erp/exams/<exam_id>/admit-cards/<admit_card_id>/document-data", methods=["GET"])
def proxy_exam_admit_doc_data(exam_id: str, admit_card_id: str):
    e_uid = _valid_uuid(exam_id)
    if not e_uid:
        return _bad_id_response("exam_id")
    a_uid = _valid_uuid(admit_card_id)
    if not a_uid:
        return _bad_id_response("admit_card_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/exams/{e_uid}/admit-cards/{a_uid}/document-data")


@desktop_erp_bp.route("/api/desktop/erp/exams/<exam_id>/admit-cards/bulk-document-data", methods=["GET"])
def proxy_exam_admit_bulk_doc_data(exam_id: str):
    e_uid = _valid_uuid(exam_id)
    if not e_uid:
        return _bad_id_response("exam_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/exams/{e_uid}/admit-cards/bulk-document-data", bulk=True)


@desktop_erp_bp.route("/api/desktop/erp/exams/<exam_id>/schedules/<schedule_id>/marks", methods=["GET", "POST"])
def proxy_exam_schedule_marks(exam_id: str, schedule_id: str):
    e_uid = _valid_uuid(exam_id)
    if not e_uid:
        return _bad_id_response("exam_id")
    s_uid = _valid_uuid(schedule_id)
    if not s_uid:
        return _bad_id_response("schedule_id")
    return _forward_school_json(("TEACHER_ADMIN", "TEACHER"), f"/api/erp/exams/{e_uid}/schedules/{s_uid}/marks")


@desktop_erp_bp.route("/api/desktop/erp/exams/<exam_id>/publish", methods=["POST"])
def proxy_exam_publish(exam_id: str):
    e_uid = _valid_uuid(exam_id)
    if not e_uid:
        return _bad_id_response("exam_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/exams/{e_uid}/publish", allow_empty_body=True)


@desktop_erp_bp.route("/api/desktop/erp/exams/<exam_id>/report-cards/students/<student_id>/document-data", methods=["GET"])
def proxy_exam_student_report_card(exam_id: str, student_id: str):
    e_uid = _valid_uuid(exam_id)
    if not e_uid:
        return _bad_id_response("exam_id")
    stu_uid = _valid_uuid(student_id)
    if not stu_uid:
        return _bad_id_response("student_id")
    return _forward_school_json(
        ("TEACHER_ADMIN", "TEACHER"),
        f"/api/erp/exams/{e_uid}/report-cards/students/{stu_uid}/document-data",
    )


@desktop_erp_bp.route("/api/desktop/erp/exams/<exam_id>/report-cards/document-data", methods=["GET"])
def proxy_exam_class_report_cards(exam_id: str):
    e_uid = _valid_uuid(exam_id)
    if not e_uid:
        return _bad_id_response("exam_id")
    return _forward_school_json(("TEACHER_ADMIN", "TEACHER"), f"/api/erp/exams/{e_uid}/report-cards/document-data", bulk=True)


# ==============================================================================
# 16. Step 13A.5 Transport Management Proxies (/api/desktop/erp/transport/*)
# ==============================================================================


@desktop_erp_bp.route("/api/desktop/erp/transport/vehicles", methods=["GET", "POST"])
def proxy_transport_vehicles():
    return _forward_school_json(("TEACHER_ADMIN",), "/api/erp/transport/vehicles")


@desktop_erp_bp.route("/api/desktop/erp/transport/vehicles/<vehicle_id>", methods=["PATCH"])
def proxy_transport_vehicle_update(vehicle_id: str):
    uid = _valid_uuid(vehicle_id)
    if not uid:
        return _bad_id_response("vehicle_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/transport/vehicles/{uid}")


@desktop_erp_bp.route("/api/desktop/erp/transport/routes", methods=["GET", "POST"])
def proxy_transport_routes():
    return _forward_school_json(("TEACHER_ADMIN",), "/api/erp/transport/routes")


@desktop_erp_bp.route("/api/desktop/erp/transport/routes/<route_id>", methods=["GET", "PATCH"])
def proxy_transport_route_detail(route_id: str):
    uid = _valid_uuid(route_id)
    if not uid:
        return _bad_id_response("route_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/transport/routes/{uid}")


@desktop_erp_bp.route("/api/desktop/erp/transport/routes/<route_id>/stops", methods=["POST"])
def proxy_transport_route_stop_add(route_id: str):
    uid = _valid_uuid(route_id)
    if not uid:
        return _bad_id_response("route_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/transport/routes/{uid}/stops")


@desktop_erp_bp.route("/api/desktop/erp/transport/routes/<route_id>/stops/<stop_id>", methods=["PATCH", "DELETE"])
def proxy_transport_route_stop_modify(route_id: str, stop_id: str):
    r_uid = _valid_uuid(route_id)
    if not r_uid:
        return _bad_id_response("route_id")
    s_uid = _valid_uuid(stop_id)
    if not s_uid:
        return _bad_id_response("stop_id")
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/transport/routes/{r_uid}/stops/{s_uid}")


def _check_transport_assignment_migration_ready():
    readiness = erp_client.fetch_readiness()
    if not (readiness.get("ready") and readiness.get("migration_021_applied", False)):
        return _json_proxy_response(
            {
                "ok": False,
                "status_code": 409,
                "error": {
                    "code": "MIGRATION_021_REQUIRED",
                    "message": "Student transport assignments and ownership-scoped transport billing sync require staged Migration 021 to be promoted and applied.",
                },
            }
        )
    return None


@desktop_erp_bp.route("/api/desktop/erp/transport/assignments", methods=["GET", "POST"])
def proxy_transport_assignments():
    guard = _require_school_api_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard
    mig_err = _check_transport_assignment_migration_ready()
    if mig_err is not None:
        return mig_err
    return _forward_school_json(("TEACHER_ADMIN",), "/api/erp/transport/assignments")


@desktop_erp_bp.route("/api/desktop/erp/transport/assignments/<assignment_id>", methods=["PATCH"])
def proxy_transport_assignment_update(assignment_id: str):
    uid = _valid_uuid(assignment_id)
    if not uid:
        return _bad_id_response("assignment_id")
    guard = _require_school_api_role(("TEACHER_ADMIN",))
    if guard is not None:
        return guard
    mig_err = _check_transport_assignment_migration_ready()
    if mig_err is not None:
        return mig_err
    return _forward_school_json(("TEACHER_ADMIN",), f"/api/erp/transport/assignments/{uid}")
