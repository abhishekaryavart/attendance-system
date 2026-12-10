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

    erp_client.fetch_effective_access(force=True)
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
    access = erp_client.fetch_effective_access(force=True)
    nav_ctx = build_erp_navigation_context()
    return _json_proxy_response(
        {
            "ok": bool(access),
            "status_code": 200 if access else 503,
            "data": {
                "effective_access": access,
                "erp_subscription_valid": nav_ctx["erp_subscription_valid"],
                "active_module_count": len(nav_ctx["erp_active_nav_items"]),
            },
            "message": "ERP modules and permissions refreshed.",
            "error": None
            if access
            else {"code": "ERP_ACCESS_UNAVAILABLE", "message": "Unable to refresh ERP access rights right now."},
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
    schools_list: list[dict[str, Any]] = []
    platform_error = None

    # Populate school registry selector from existing authorized legacy Super Admin endpoint when available
    if session.get("admin_jwt"):
        legacy_base, url_err = erp_client.resolve_legacy_base_url()
        if not url_err and legacy_base:
            try:
                r = requests.get(
                    f"{legacy_base}/api/schools",
                    headers={"Authorization": f"Bearer {session['admin_jwt']}"},
                    timeout=(DesktopConfig.ERP_CONNECT_TIMEOUT, DesktopConfig.ERP_READ_TIMEOUT),
                )
                if r.status_code == 200:
                    schools_list = r.json().get("schools", [])
            except Exception:
                pass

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
    return _no_store_html(
        render_template(
            "erp_platform.html",
            user=session.get("admin_user"),
            has_platform_token=False,
            platform_identity=None,
            platform_summary=None,
            catalog=None,
            audit_logs=[],
            schools=[],
            selected_school_id="",
            readiness=erp_client.fetch_readiness(),
            platform_error={"code": "PLATFORM_AUTH_FAILED", "message": err_msg},
        ),
        status=401,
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
    return _json_proxy_response(res)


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
        return _json_proxy_response(
            erp_client.request("GET" if request.method == "GET" else "DELETE", erp_path, scope="school", params=request.args)
        )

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

    return _json_proxy_response(
        erp_client.request(
            request.method,
            erp_path,
            scope="school",
            params=request.args if request.args else None,
            json_body=payload,
            extra_headers=extra_hdrs or None,
            bulk=bulk,
        )
    )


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
                "lifecycle_manage": "students:lifecycle:manage" in perms,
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
    return _json_proxy_response(
        erp_client.request(
            "POST",
            f"/api/erp/students/{uid}/photo",
            scope="school",
            files={"file": (opt_name, opt_bytes, opt_mime)},
        )
    )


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
    return _stream_school_binary(("TEACHER_ADMIN", "TEACHER", "CASHIER"), f"/api/erp/files/{uid}/download")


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
    return _json_proxy_response(
        erp_client.request(
            "POST",
            "/api/erp/students/import/preview",
            scope="school",
            files={"file": (uploaded.filename or "students_import.xlsx", uploaded.read(), uploaded.mimetype or "application/octet-stream")},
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


@desktop_erp_bp.route("/erp/billing")
def erp_billing_view():
    guard = _require_school_role(("TEACHER_ADMIN", "CASHIER"))
    if guard is not None:
        return guard
    erp_client.fetch_effective_access()
    readiness = erp_client.fetch_readiness()
    role = str(session.get("role") or "").upper()
    perms = ROLE_DESKTOP_PERMISSIONS.get(role, frozenset())
    return _no_store_html(
        render_template(
            "erp_billing.html",
            user=session.get("admin_user"),
            readiness=readiness,
            bill_caps={
                "heads_write": "fees:heads:write" in perms,
                "structures_write": "fees:structures:write" in perms,
                "assignments_write": "fees:assignments:write" in perms,
                "concessions_write": "fees:concessions:write" in perms,
                "concessions_approve": "fees:concessions:approve" in perms,
                "policies_write": "fees:policies:write" in perms,
                "periods_write": "billing:periods:write" in perms,
                "late_fees_write": "billing:late_fees:write" in perms,
                "late_fees_apply": "billing:late_fees:apply" in perms,
                "invoices_generate": "billing:invoices:generate" in perms,
                "invoices_bulk": "billing:invoices:bulk_generate" in perms,
                "invoices_void": "billing:invoices:void" in perms,
                "reports_finance": "reports:finance:read" in perms,
            },
        )
    )


@desktop_erp_bp.route("/erp/payments")
def erp_payments_view():
    guard = _require_school_role(("TEACHER_ADMIN", "CASHIER"))
    if guard is not None:
        return guard
    erp_client.fetch_effective_access()
    readiness = erp_client.fetch_readiness()
    role = str(session.get("role") or "").upper()
    perms = ROLE_DESKTOP_PERMISSIONS.get(role, frozenset())
    return _no_store_html(
        render_template(
            "erp_payments.html",
            user=session.get("admin_user"),
            readiness=readiness,
            pay_caps={
                "collect": "payments:collect" in perms,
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
            },
        )
    )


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


@desktop_erp_bp.route("/api/desktop/erp/billing/invoices/preview", methods=["POST"])
def proxy_bill_invoice_preview():
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), "/api/erp/billing/invoices/preview")


@desktop_erp_bp.route("/api/desktop/erp/billing/invoices/generate", methods=["POST"])
def proxy_bill_invoice_generate():
    return _forward_school_json(("TEACHER_ADMIN", "CASHIER"), "/api/erp/billing/invoices/generate")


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
