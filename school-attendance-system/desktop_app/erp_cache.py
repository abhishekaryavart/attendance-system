"""desktop_app/erp_cache.py — Centralized Process-RAM Session Cache for IndicPro Desktop ERP.

Architectural & Security Rules (mirroring desktop_app/face/memory_cache.py):
1. Stored EXCLUSIVELY in process RAM — never written to disk, SQLite, Flask cookies,
   browser localStorage/sessionStorage, or plaintext files.
2. Strictly isolated per (school_id, user_id, role). Wiped immediately on logout,
   account change, session expiration, or explicit invalidation.
3. Stores ONLY lightweight authorized master metadata & directory search index.
   NEVER preloads student/guardian photographs, documents, medical records, or
   restricted identity identifiers (PEN, APAAR, Aadhaar).
4. Cached role permissions & module access are UI hints only; the ERP backend remains
   the single authoritative gatekeeper for permissions and all financial balances.
5. Staged progressive preloading with bounded pages (limit <= 100), request
   deduplication (single-flight), and 5-minute default TTL (configurable).
"""

from __future__ import annotations

import copy
import json
import re
import sys
import threading
import time
from typing import Any

from desktop_app.config import DesktopConfig

CacheScope = tuple[str, str, str]  # (school_id, user_id, role)

MANUAL_PAYMENT_MODES: tuple[dict[str, Any], ...] = (
    {"code": "CASH", "label": "Cash", "requires_ref": False, "is_cheque": False},
    {"code": "UPI", "label": "UPI (Manual Ref)", "requires_ref": True, "is_cheque": False},
    {"code": "BANK_TRANSFER", "label": "Bank Transfer", "requires_ref": True, "is_cheque": False},
    {"code": "NEFT", "label": "NEFT", "requires_ref": True, "is_cheque": False},
    {"code": "RTGS", "label": "RTGS", "requires_ref": True, "is_cheque": False},
    {"code": "IMPS", "label": "IMPS", "requires_ref": True, "is_cheque": False},
    {"code": "CARD", "label": "Card (POS / Manual Ref)", "requires_ref": True, "is_cheque": False},
    {"code": "CHEQUE", "label": "Cheque (Pending Clearance)", "requires_ref": True, "is_cheque": True},
    {"code": "OTHER", "label": "Other Manual Mode", "requires_ref": True, "is_cheque": False},
)

_RESTRICTED_STUDENT_KEYS = frozenset(
    {
        "pen_number",
        "pen_number_masked",
        "apaar_id",
        "apaar_id_masked",
        "aadhaar_last4",
        "blood_group",
        "medical_conditions",
        "allergies",
        "current_address",
        "permanent_address",
        "address",
    }
)


def normalize_mobile_number(raw: Any) -> str:
    """Normalize phone/mobile numbers (+91, 0 prefix, spaces, hyphens) for search matching."""
    digits = re.sub(r"\D", "", str(raw or ""))
    if len(digits) > 10 and digits.startswith("91"):
        digits = digits[-10:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits


def _sanitize_student_record(row: dict[str, Any], *, include_photo_ref: bool) -> dict[str, Any]:
    enr = row.get("current_enrollment") if isinstance(row.get("current_enrollment"), dict) else None
    clean_enr = (
        {
            "id": enr.get("id"),
            "academic_year_id": enr.get("academic_year_id"),
            "academic_year_code": enr.get("academic_year_code"),
            "class_id": enr.get("class_id"),
            "class_code": enr.get("class_code"),
            "class_name": enr.get("class_name"),
            "section_id": enr.get("section_id"),
            "section_name": enr.get("section_name"),
            "roll_no": enr.get("roll_no"),
            "enrollment_status": enr.get("enrollment_status"),
        }
        if enr
        else None
    )
    out: dict[str, Any] = {
        "id": str(row.get("id") or ""),
        "school_id": str(row.get("school_id") or ""),
        "student_code": row.get("student_code") or "",
        "admission_no": row.get("admission_no") or "",
        "full_name": row.get("full_name") or "",
        "status": row.get("status") or "ACTIVE",
        "admission_date": row.get("admission_date"),
        "mobile": row.get("mobile") or "",
        "current_enrollment": clean_enr,
    }
    if include_photo_ref:
        out["photo_file_id"] = row.get("photo_file_id")
        out["photo_download_url"] = row.get("photo_download_url")
    return out


def _sanitize_guardian_record(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row.get("id") or ""),
        "school_id": str(row.get("school_id") or ""),
        "full_name": row.get("full_name") or "",
        "mobile": row.get("mobile") or "",
        "alternate_mobile": row.get("alternate_mobile") or "",
        "is_active": bool(row.get("is_active", True)),
        "norm_mobile": normalize_mobile_number(row.get("mobile")),
        "norm_alt_mobile": normalize_mobile_number(row.get("alternate_mobile")),
    }


def _sanitize_link_record(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row.get("id") or ""),
        "student_id": str(row.get("student_id") or ""),
        "student_code": row.get("student_code") or "",
        "student_name": row.get("student_name") or "",
        "guardian_id": str(row.get("guardian_id") or ""),
        "guardian_name": row.get("guardian_name") or "",
        "guardian_mobile": row.get("guardian_mobile") or "",
        "norm_mobile": normalize_mobile_number(row.get("guardian_mobile")),
        "relationship": row.get("relationship") or "",
        "is_primary_contact": bool(row.get("is_primary_contact", False)),
        "is_fee_payer": bool(row.get("is_fee_payer", False)),
        "is_active": bool(row.get("is_active", True)),
    }


def _empty_scope_bucket() -> dict[str, Any]:
    return {
        "created_at": time.time(),
        "generation": 1,
        "stage1_ready": False,
        "stage2_ready": False,
        "stage1_loading": False,
        "stage2_loading": False,
        "stage1_synced_at": 0.0,
        "stage2_synced_at": 0.0,
        "offline_mode": False,
        "last_error": None,
        "metrics": {
            "preload_requests": 0,
            "fallback_requests": 0,
            "manual_refreshes": 0,
            "invalidations": 0,
        },
        # Essential Stage 1 master data
        "school_profile": {},
        "effective_access": {},
        "role_permissions": [],
        "payment_modes": list(MANUAL_PAYMENT_MODES),
        "academic_sessions": [],
        "classes": [],
        "sections": [],
        "fee_heads": [],
        "billing_periods": [],
        # Progressive Stage 2 master data & indexes
        "students": [],
        "students_complete": False,
        "guardians": [],
        "guardians_complete": False,
        "guardian_links": [],
        "links_complete": False,
        "fee_structures": [],
        # Derived fast lookups
        "students_by_id": {},
        "guardians_by_id": {},
        "links_by_student": {},
        "links_by_guardian": {},
        # Endpoint tracking for older-backend / partial degradation safety
        "unsupported_endpoints": [],
        "category_errors": {},
    }


def _estimate_bytes(obj: Any) -> int:
    try:
        return len(json.dumps(obj, separators=(",", ":"), default=str).encode("utf-8"))
    except Exception:
        return sys.getsizeof(obj)


class ERPCentralCache:
    """Thread-safe RAM cache partitioned strictly by (school_id, user_id, role)."""

    _lock = threading.RLock()
    _buckets: dict[CacheScope, dict[str, Any]] = {}
    _inflight: dict[tuple[CacheScope, str], threading.Event] = {}

    @classmethod
    def make_scope(cls, *, school_id: str | None, user_id: str | None, role: str | None) -> CacheScope | None:
        sch = str(school_id or "").strip()
        uid = str(user_id or "").strip()
        rl = str(role or "").strip().upper()
        if not sch or not rl or rl == "SUPER_ADMIN":
            return None
        return (sch, uid or f"role:{rl}", rl)

    @classmethod
    def _get_or_create_bucket(cls, scope: CacheScope) -> dict[str, Any]:
        with cls._lock:
            bucket = cls._buckets.get(scope)
            if bucket is None:
                bucket = _empty_scope_bucket()
                cls._buckets[scope] = bucket
            return bucket

    @classmethod
    def clear_scope(cls, scope: CacheScope | None = None) -> None:
        with cls._lock:
            if scope is None:
                for b in cls._buckets.values():
                    b["generation"] = int(b.get("generation") or 0) + 1
                cls._buckets.clear()
                for ev in cls._inflight.values():
                    ev.set()
                cls._inflight.clear()
                return
            b = cls._buckets.pop(scope, None)
            if b is not None:
                b["generation"] = int(b.get("generation") or 0) + 1
            for stage in ("stage1", "stage2"):
                ev = cls._inflight.pop((scope, stage), None)
                if ev is not None:
                    ev.set()

    @classmethod
    def clear_school_or_user(cls, *, school_id: str | None = None, user_id: str | None = None) -> None:
        sch = str(school_id or "").strip()
        uid = str(user_id or "").strip()
        with cls._lock:
            to_remove = [
                sc
                for sc in cls._buckets
                if (sch and sc[0] == sch) or (uid and sc[1] == uid)
            ]
            for sc in to_remove:
                b = cls._buckets.pop(sc, None)
                if b is not None:
                    b["generation"] = int(b.get("generation") or 0) + 1
                for stage in ("stage1", "stage2"):
                    ev = cls._inflight.pop((sc, stage), None)
                    if ev is not None:
                        ev.set()

    @classmethod
    def invalidate(
        cls,
        scope: CacheScope | None,
        *,
        categories: tuple[str, ...] = ("all",),
        removed_student_ids: tuple[str, ...] = (),
        removed_guardian_ids: tuple[str, ...] = (),
    ) -> None:
        if scope is None:
            return
        with cls._lock:
            bucket = cls._buckets.get(scope)
            if bucket is None:
                return
            bucket["generation"] = int(bucket.get("generation") or 0) + 1
            cats = {c.strip().lower() for c in categories}
            if "all" in cats or "access" in cats:
                bucket["stage1_ready"] = False
                bucket["stage1_synced_at"] = 0.0
                bucket["stage2_ready"] = False
                bucket["stage2_synced_at"] = 0.0
            if "academics" in cats:
                bucket["academic_sessions"] = []
                bucket["classes"] = []
                bucket["sections"] = []
                bucket["stage1_synced_at"] = 0.0
            if "fee_config" in cats:
                bucket["fee_heads"] = []
                bucket["billing_periods"] = []
                bucket["fee_structures"] = []
                bucket["stage1_synced_at"] = 0.0
                bucket["stage2_synced_at"] = 0.0
            if "students" in cats:
                if removed_student_ids:
                    rem = set(removed_student_ids)
                    bucket["students"] = [s for s in bucket["students"] if s.get("id") not in rem]
                    bucket["guardian_links"] = [l for l in bucket["guardian_links"] if l.get("student_id") not in rem]
                    cls._rebuild_indexes_locked(bucket)
                bucket["students_complete"] = False
                bucket["stage2_ready"] = False
                bucket["stage2_synced_at"] = 0.0
            if "guardians" in cats:
                if removed_guardian_ids:
                    rem_g = set(removed_guardian_ids)
                    bucket["guardians"] = [g for g in bucket["guardians"] if g.get("id") not in rem_g]
                    bucket["guardian_links"] = [l for l in bucket["guardian_links"] if l.get("guardian_id") not in rem_g]
                    cls._rebuild_indexes_locked(bucket)
                bucket["guardians_complete"] = False
                bucket["links_complete"] = False
                bucket["stage2_ready"] = False
                bucket["stage2_synced_at"] = 0.0
            bucket["metrics"]["invalidations"] += 1

    @classmethod
    def _rebuild_indexes_locked(cls, bucket: dict[str, Any]) -> None:
        stu_by_id = {s["id"]: s for s in bucket["students"] if s.get("id")}
        grd_by_id = {g["id"]: g for g in bucket["guardians"] if g.get("id")}
        links_by_stu: dict[str, list[dict[str, Any]]] = {}
        links_by_grd: dict[str, list[dict[str, Any]]] = {}
        for lk in bucket["guardian_links"]:
            if not lk.get("is_active", True):
                continue
            sid = lk.get("student_id")
            gid = lk.get("guardian_id")
            if sid:
                links_by_stu.setdefault(sid, []).append(lk)
            if gid:
                links_by_grd.setdefault(gid, []).append(lk)
        bucket["students_by_id"] = stu_by_id
        bucket["guardians_by_id"] = grd_by_id
        bucket["links_by_student"] = links_by_stu
        bucket["links_by_guardian"] = links_by_grd

    @classmethod
    def is_stage1_fresh(cls, scope: CacheScope | None) -> bool:
        if scope is None:
            return False
        with cls._lock:
            b = cls._buckets.get(scope)
            if not b or not b["stage1_ready"]:
                return False
            return (time.time() - float(b["stage1_synced_at"] or 0.0)) < DesktopConfig.ERP_CACHE_TTL_SECONDS

    @classmethod
    def is_stage2_fresh(cls, scope: CacheScope | None) -> bool:
        if scope is None:
            return False
        with cls._lock:
            b = cls._buckets.get(scope)
            if not b or not b["stage2_ready"]:
                return False
            return (time.time() - float(b["stage2_synced_at"] or 0.0)) < DesktopConfig.ERP_CACHE_TTL_SECONDS

    @classmethod
    def _mod_enabled(cls, access: dict[str, Any], mod_key: str) -> bool:
        mods = access.get("modules") if isinstance(access.get("modules"), dict) else {}
        info = mods.get(mod_key)
        if not isinstance(info, dict):
            return False
        if info.get("subscription_scope") == "SHARED":
            dom = info.get("domain_availability")
            if isinstance(dom, dict):
                return bool(dom.get("ERP", False))
        return bool(info.get("effective_enabled", False))

    @classmethod
    def _direct_get(
        cls,
        erp_client: Any,
        *,
        base_url: str,
        token: str,
        path: str,
        params: dict[str, Any] | None = None,
        scope_bucket: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {token}"}
        if scope_bucket is not None:
            with cls._lock:
                scope_bucket["metrics"]["preload_requests"] += 1
        read_to = min(float(DesktopConfig.ERP_READ_TIMEOUT), float(getattr(DesktopConfig, "ERP_PRELOAD_READ_TIMEOUT", 6.0)))
        try:
            resp = erp_client._raw_http(
                "GET",
                f"{base_url}{path}",
                headers=headers,
                params=params,
                timeout=(DesktopConfig.ERP_CONNECT_TIMEOUT, read_to),
            )
            return erp_client._parse_erp_response(resp)
        except Exception as exc:
            return {
                "ok": False,
                "status_code": 503,
                "data": None,
                "error": {"code": "ERP_BACKEND_UNAVAILABLE", "message": str(exc)},
            }

    @classmethod
    def _fetch_paginated(
        cls,
        erp_client: Any,
        *,
        base_url: str,
        token: str,
        path: str,
        list_key: str,
        extra_params: dict[str, Any] | None = None,
        scope_bucket: dict[str, Any] | None = None,
        limit: int = 100,
        max_pages: int | None = None,
    ) -> tuple[list[dict[str, Any]], bool, dict[str, Any]]:
        """Fetch bounded pages (limit <= 100). Returns (items, complete, status_meta)."""
        cap_limit = max(1, min(100, int(limit)))
        cap_pages = max_pages or DesktopConfig.ERP_CACHE_MAX_PAGES
        collected: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        offset = 0
        complete = True

        if scope_bucket is not None:
            with cls._lock:
                if path in (scope_bucket.get("unsupported_endpoints") or []):
                    return [], False, {"offline_error": False, "unsupported": True, "auth_error": False, "forbidden": False, "succeeded": False, "status_code": 404}

        for _ in range(cap_pages):
            params = dict(extra_params or {})
            params["limit"] = cap_limit
            params["offset"] = offset
            res = cls._direct_get(
                erp_client,
                base_url=base_url,
                token=token,
                path=path,
                params=params,
                scope_bucket=scope_bucket,
            )
            if not res.get("ok"):
                complete = False
                sc = int(res.get("status_code") or 503)
                is_unsupported = sc in (400, 404, 405, 501)
                is_auth = sc == 401
                is_forbidden = sc == 403
                is_offline = sc >= 500
                if is_unsupported and scope_bucket is not None:
                    with cls._lock:
                        unsup = scope_bucket.setdefault("unsupported_endpoints", [])
                        if path not in unsup:
                            unsup.append(path)
                return collected, complete, {
                    "offline_error": is_offline,
                    "unsupported": is_unsupported,
                    "auth_error": is_auth,
                    "forbidden": is_forbidden,
                    "succeeded": bool(collected),
                    "status_code": sc,
                    "error": (res.get("error") or {}).get("message"),
                }
            data = res.get("data")
            rows = (data.get(list_key) if isinstance(data, dict) else data) or []
            if not isinstance(rows, list):
                break
            for item in rows:
                if not isinstance(item, dict):
                    continue
                rid = str(item.get("id") or "")
                if rid and rid in seen_ids:
                    continue
                if rid:
                    seen_ids.add(rid)
                collected.append(item)
            if len(rows) < cap_limit:
                break
            offset += cap_limit
        else:
            complete = False

        return collected, complete, {"offline_error": False, "unsupported": False, "auth_error": False, "forbidden": False, "succeeded": True, "status_code": 200}

    @classmethod
    def preload_essential(
        cls,
        erp_client: Any,
        *,
        school_id: str,
        user_id: str,
        role: str,
        token: str,
        access: dict[str, Any] | None,
        role_perms: frozenset[str],
        identity: dict[str, Any] | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Synchronously load essential login-time data with request deduplication."""
        scope = cls.make_scope(school_id=school_id, user_id=user_id, role=role)
        if scope is None:
            return {"ok": False, "skipped": True}
        if not force and cls.is_stage1_fresh(scope):
            return cls.get_status(scope)

        inflight_key = (scope, "stage1")
        wait_evt: threading.Event | None = None
        is_owner = False
        with cls._lock:
            existing_evt = cls._inflight.get(inflight_key)
            if existing_evt is not None:
                wait_evt = existing_evt
            else:
                wait_evt = threading.Event()
                cls._inflight[inflight_key] = wait_evt
                is_owner = True

        if not is_owner and wait_evt is not None:
            wait_evt.wait(timeout=DesktopConfig.ERP_READ_TIMEOUT)
            return cls.get_status(scope)

        bucket = cls._get_or_create_bucket(scope)
        with cls._lock:
            start_gen = int(bucket.get("generation") or 1)
            bucket["stage1_loading"] = True
            bucket["offline_mode"] = False
            bucket["last_error"] = None

        try:
            base_url, url_err = erp_client.resolve_erp_base_url()
            if url_err or not base_url:
                with cls._lock:
                    bucket["offline_mode"] = True
                    bucket["last_error"] = (url_err or {}).get("error", {}).get("message")
                return cls.get_status(scope)

            eff_access = access if isinstance(access, dict) else {}
            if not eff_access:
                acc_res = cls._direct_get(
                    erp_client,
                    base_url=base_url,
                    token=token,
                    path="/api/erp/school/effective-access",
                    scope_bucket=bucket,
                )
                if acc_res.get("ok") and isinstance(acc_res.get("data"), dict):
                    eff_access = acc_res["data"]
                elif int(acc_res.get("status_code") or 0) >= 500:
                    with cls._lock:
                        bucket["offline_mode"] = True
                        bucket["last_error"] = (acc_res.get("error") or {}).get("message")

            school_profile: dict[str, Any] = {
                "school_id": school_id,
                "school_code": (identity or {}).get("school_code") or eff_access.get("school_code") or "",
                "school_name": (identity or {}).get("school_name") or eff_access.get("school_name") or "",
            }
            attempted_ops = 0
            succeeded_ops = 0
            offline_ops = 0
            auth_failed = False
            cat_errors: dict[str, str] = {}

            if "school:settings:read" in role_perms and cls._mod_enabled(eff_access, "SCHOOL"):
                attempted_ops += 1
                st_res = cls._direct_get(
                    erp_client, base_url=base_url, token=token, path="/api/erp/school/settings", scope_bucket=bucket
                )
                if st_res.get("ok") and isinstance(st_res.get("data"), dict):
                    succeeded_ops += 1
                    st = st_res["data"].get("settings")
                    if isinstance(st, dict):
                        school_profile.update(st)
                elif int(st_res.get("status_code") or 0) == 401:
                    auth_failed = True
                elif int(st_res.get("status_code") or 503) >= 500:
                    offline_ops += 1
                    cat_errors["school_settings"] = (st_res.get("error") or {}).get("message") or "unavailable"
            if not auth_failed and "school:branding:read" in role_perms and cls._mod_enabled(eff_access, "SCHOOL"):
                attempted_ops += 1
                br_res = cls._direct_get(
                    erp_client,
                    base_url=base_url,
                    token=token,
                    path="/api/erp/school/settings/report-branding",
                    scope_bucket=bucket,
                )
                if br_res.get("ok") and isinstance(br_res.get("data"), dict):
                    succeeded_ops += 1
                    br = br_res["data"].get("report_branding")
                    if isinstance(br, dict):
                        school_profile["branding"] = br
                elif int(br_res.get("status_code") or 0) == 401:
                    auth_failed = True
                elif int(br_res.get("status_code") or 503) >= 500:
                    cat_errors["report_branding"] = (br_res.get("error") or {}).get("message") or "unavailable"

            sessions: list[dict[str, Any]] = []
            classes: list[dict[str, Any]] = []
            sections: list[dict[str, Any]] = []

            def _record_meta(cat_name: str, meta: dict[str, Any]) -> None:
                nonlocal succeeded_ops, offline_ops, auth_failed
                if meta.get("auth_error"):
                    auth_failed = True
                    return
                if meta.get("succeeded"):
                    succeeded_ops += 1
                elif meta.get("offline_error"):
                    offline_ops += 1
                    cat_errors[cat_name] = str(meta.get("error") or "unavailable")
                elif meta.get("unsupported"):
                    cat_errors[cat_name] = "unsupported_on_backend"

            if not auth_failed and cls._mod_enabled(eff_access, "SCHOOL"):
                if "academics:sessions:read" in role_perms:
                    attempted_ops += 1
                    sessions, _, meta_s = cls._fetch_paginated(
                        erp_client, base_url=base_url, token=token, path="/api/erp/academics/sessions",
                        list_key="sessions", scope_bucket=bucket, limit=100, max_pages=10,
                    )
                    _record_meta("sessions", meta_s)
                if not auth_failed and not (succeeded_ops == 0 and offline_ops > 0) and "academics:classes:read" in role_perms:
                    attempted_ops += 1
                    classes, _, meta_c = cls._fetch_paginated(
                        erp_client, base_url=base_url, token=token, path="/api/erp/academics/classes",
                        list_key="classes", scope_bucket=bucket, limit=100, max_pages=10,
                    )
                    _record_meta("classes", meta_c)
                if not auth_failed and not (succeeded_ops == 0 and offline_ops > 0) and "academics:sections:read" in role_perms:
                    attempted_ops += 1
                    sections, _, meta_sec = cls._fetch_paginated(
                        erp_client, base_url=base_url, token=token, path="/api/erp/academics/sections",
                        list_key="sections", scope_bucket=bucket, limit=100, max_pages=15,
                    )
                    _record_meta("sections", meta_sec)

            fee_heads: list[dict[str, Any]] = []
            billing_periods: list[dict[str, Any]] = []
            if not auth_failed and not (succeeded_ops == 0 and offline_ops > 0) and cls._mod_enabled(eff_access, "BILLING"):
                if "fees:heads:read" in role_perms:
                    attempted_ops += 1
                    fee_heads, _, meta_h = cls._fetch_paginated(
                        erp_client, base_url=base_url, token=token, path="/api/erp/billing/fee-heads",
                        list_key="fee_heads", scope_bucket=bucket, limit=100, max_pages=10,
                    )
                    _record_meta("fee_heads", meta_h)
                if not auth_failed and not (succeeded_ops == 0 and offline_ops > 0) and "billing:periods:read" in role_perms:
                    attempted_ops += 1
                    billing_periods, _, meta_p = cls._fetch_paginated(
                        erp_client, base_url=base_url, token=token, path="/api/erp/billing/billing-periods",
                        list_key="billing_periods", scope_bucket=bucket, limit=100, max_pages=10,
                    )
                    _record_meta("billing_periods", meta_p)

            full_offline = bool(attempted_ops > 0 and succeeded_ops == 0 and offline_ops > 0)
            stage1_ok = bool((not auth_failed) and (succeeded_ops > 0 or attempted_ops == 0))

            with cls._lock:
                if cls._buckets.get(scope) is bucket and int(bucket.get("generation") or 0) == start_gen:
                    bucket["school_profile"] = school_profile
                    bucket["effective_access"] = copy.deepcopy(eff_access)
                    bucket["role_permissions"] = sorted(role_perms)
                    bucket["payment_modes"] = list(MANUAL_PAYMENT_MODES)
                    bucket["academic_sessions"] = sessions
                    bucket["classes"] = classes
                    bucket["sections"] = sections
                    bucket["fee_heads"] = fee_heads
                    bucket["billing_periods"] = billing_periods
                    bucket["category_errors"].update(cat_errors)
                    bucket["stage1_ready"] = stage1_ok
                    bucket["offline_mode"] = full_offline
                    if stage1_ok:
                        bucket["stage1_synced_at"] = time.time()
                    elif cat_errors:
                        bucket["last_error"] = "; ".join(f"{k}: {v}" for k, v in list(cat_errors.items())[:3])
            return cls.get_status(scope)
        finally:
            with cls._lock:
                bucket["stage1_loading"] = False
                if cls._inflight.get(inflight_key) is wait_evt:
                    cls._inflight.pop(inflight_key, None)
                wait_evt.set()

    @classmethod
    def preload_directory_background(
        cls,
        erp_client: Any,
        *,
        school_id: str,
        user_id: str,
        role: str,
        token: str,
        access: dict[str, Any] | None,
        role_perms: frozenset[str],
        background: bool = True,
        force: bool = False,
    ) -> dict[str, Any]:
        """Load progressive directory master data (students, guardians, links, fee structures)."""
        scope = cls.make_scope(school_id=school_id, user_id=user_id, role=role)
        if scope is None:
            return {"ok": False, "skipped": True}
        if not force and cls.is_stage2_fresh(scope):
            return cls.get_status(scope)

        inflight_key = (scope, "stage2")
        with cls._lock:
            if inflight_key in cls._inflight:
                return cls.get_status(scope)
            evt = threading.Event()
            cls._inflight[inflight_key] = evt
            bucket = cls._get_or_create_bucket(scope)
            start_gen = int(bucket.get("generation") or 1)
            bucket["stage2_loading"] = True

        eff_access = copy.deepcopy(access) if isinstance(access, dict) else {}
        perms_copy = frozenset(role_perms)

        def _worker() -> None:
            try:
                base_url, url_err = erp_client.resolve_erp_base_url()
                if url_err or not base_url:
                    with cls._lock:
                        bucket["offline_mode"] = True
                        bucket["last_error"] = (url_err or {}).get("error", {}).get("message")
                    return

                can_photo = "files:read" in perms_copy
                students_out: list[dict[str, Any]] = []
                students_complete = False
                guardians_out: list[dict[str, Any]] = []
                guardians_complete = False
                links_out: list[dict[str, Any]] = []
                links_complete = False
                structures_out: list[dict[str, Any]] = []
                stage2_attempted = 0
                stage2_succeeded = 0
                stage2_offline = 0
                stage2_auth_err = False
                stage2_errors: dict[str, str] = {}

                def _still_valid() -> bool:
                    with cls._lock:
                        return cls._buckets.get(scope) is bucket and int(bucket.get("generation") or 0) == start_gen

                if _still_valid() and cls._mod_enabled(eff_access, "STUDENTS") and "students:read" in perms_copy:
                    stage2_attempted += 1
                    raw_stu, students_complete, meta_stu = cls._fetch_paginated(
                        erp_client, base_url=base_url, token=token, path="/api/erp/students",
                        list_key="students", scope_bucket=bucket, limit=100,
                    )
                    if meta_stu.get("auth_error"):
                        stage2_auth_err = True
                    elif meta_stu.get("succeeded"):
                        stage2_succeeded += 1
                    elif meta_stu.get("offline_error"):
                        stage2_offline += 1
                        stage2_errors["students"] = str(meta_stu.get("error") or "unavailable")
                    students_out = [_sanitize_student_record(r, include_photo_ref=can_photo) for r in raw_stu]

                if not stage2_auth_err and _still_valid() and cls._mod_enabled(eff_access, "STUDENTS") and "students:guardians:read" in perms_copy:
                    stage2_attempted += 1
                    raw_grd, guardians_complete, meta_grd = cls._fetch_paginated(
                        erp_client, base_url=base_url, token=token, path="/api/erp/guardians",
                        list_key="guardians", extra_params={"is_active": "true"},
                        scope_bucket=bucket, limit=100,
                    )
                    if meta_grd.get("auth_error"):
                        stage2_auth_err = True
                    elif meta_grd.get("succeeded"):
                        stage2_succeeded += 1
                    elif meta_grd.get("offline_error"):
                        stage2_offline += 1
                        stage2_errors["guardians"] = str(meta_grd.get("error") or "unavailable")
                    guardians_out = [_sanitize_guardian_record(r) for r in raw_grd]

                    if not stage2_auth_err and _still_valid():
                        raw_lnk, links_complete, meta_lnk = cls._fetch_paginated(
                            erp_client, base_url=base_url, token=token, path="/api/erp/guardians/links",
                            list_key="links", extra_params={"is_active": "true"},
                            scope_bucket=bucket, limit=100,
                        )
                        if meta_lnk.get("auth_error"):
                            stage2_auth_err = True
                        elif meta_lnk.get("unsupported") or meta_lnk.get("forbidden"):
                            links_out = []
                            links_complete = False
                            stage2_errors["guardian_links"] = "unsupported_on_backend"
                        elif meta_lnk.get("succeeded"):
                            stage2_succeeded += 1
                            links_out = [_sanitize_link_record(r) for r in raw_lnk]
                        elif meta_lnk.get("offline_error"):
                            stage2_errors["guardian_links"] = str(meta_lnk.get("error") or "unavailable")
                        else:
                            links_out = [_sanitize_link_record(r) for r in raw_lnk]

                if not stage2_auth_err and _still_valid() and cls._mod_enabled(eff_access, "BILLING") and "fees:structures:read" in perms_copy:
                    stage2_attempted += 1
                    raw_fs, _, meta_fs = cls._fetch_paginated(
                        erp_client, base_url=base_url, token=token, path="/api/erp/billing/fee-structures",
                        list_key="fee_structures", scope_bucket=bucket, limit=100, max_pages=15,
                    )
                    if meta_fs.get("auth_error"):
                        stage2_auth_err = True
                    elif meta_fs.get("succeeded"):
                        stage2_succeeded += 1
                    elif meta_fs.get("offline_error"):
                        stage2_errors["fee_structures"] = str(meta_fs.get("error") or "unavailable")
                    structures_out = raw_fs

                stage2_full_offline = bool(
                    (not stage2_auth_err)
                    and stage2_attempted > 0
                    and stage2_succeeded == 0
                    and stage2_offline > 0
                    and not bucket.get("stage1_ready")
                )
                stage2_ok = bool((not stage2_auth_err) and (stage2_succeeded > 0 or stage2_attempted == 0))

                with cls._lock:
                    if cls._buckets.get(scope) is bucket and int(bucket.get("generation") or 0) == start_gen:
                        if students_out or "students" not in stage2_errors:
                            bucket["students"] = students_out
                            bucket["students_complete"] = students_complete
                        if guardians_out or "guardians" not in stage2_errors:
                            bucket["guardians"] = guardians_out
                            bucket["guardians_complete"] = guardians_complete
                        if links_out or "guardian_links" not in stage2_errors:
                            bucket["guardian_links"] = links_out
                            bucket["links_complete"] = links_complete
                        if structures_out or "fee_structures" not in stage2_errors:
                            bucket["fee_structures"] = structures_out
                        bucket["category_errors"].update(stage2_errors)
                        cls._rebuild_indexes_locked(bucket)
                        bucket["offline_mode"] = stage2_full_offline
                        if stage2_ok:
                            bucket["stage2_ready"] = True
                            bucket["stage2_synced_at"] = time.time()
            finally:
                with cls._lock:
                    bucket["stage2_loading"] = False
                    if cls._inflight.get(inflight_key) is evt:
                        cls._inflight.pop(inflight_key, None)
                    evt.set()

        if background:
            t = threading.Thread(target=_worker, name=f"erp-cache-preload-{scope[0][:8]}", daemon=True)
            t.start()
        else:
            _worker()
        return cls.get_status(scope)

    @classmethod
    def preload_progressive_background(
        cls,
        erp_client: Any,
        *,
        school_id: str,
        user_id: str,
        role: str,
        token: str,
        access: dict[str, Any] | None,
        role_perms: frozenset[str],
        identity: dict[str, Any] | None = None,
        force: bool = False,
        stage1_delay_seconds: float | None = None,
        stage2_delay_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Run Stage 1 essential master load and Stage 2 directory load strictly asynchronously."""
        scope = cls.make_scope(school_id=school_id, user_id=user_id, role=role)
        if scope is None:
            return {"active": False, "stage1_ready": False, "stage2_ready": False}
        bucket = cls._get_or_create_bucket(scope)
        with cls._lock:
            start_gen = int(bucket.get("generation") or 1)
            if not bucket.get("stage1_ready"):
                bucket["stage1_loading"] = True

        s1_delay_sec = (
            float(getattr(DesktopConfig, "ERP_PRELOAD_STAGE1_DELAY_SECONDS", 0.5))
            if stage1_delay_seconds is None
            else max(0.0, float(stage1_delay_seconds))
        )
        delay_sec = (
            float(getattr(DesktopConfig, "ERP_PRELOAD_STAGE2_DELAY_SECONDS", 1.5))
            if stage2_delay_seconds is None
            else max(0.0, float(stage2_delay_seconds))
        )

        def _runner() -> None:
            if s1_delay_sec > 0.0:
                time.sleep(s1_delay_sec)
            with cls._lock:
                still_alive = (
                    cls._buckets.get(scope) is bucket
                    and int(bucket.get("generation") or 0) == start_gen
                )
            if not still_alive:
                return
            st1 = cls.preload_essential(
                erp_client,
                school_id=school_id,
                user_id=user_id,
                role=role,
                token=token,
                access=access,
                role_perms=role_perms,
                identity=identity,
                force=force,
            )
            with cls._lock:
                still_alive = (
                    cls._buckets.get(scope) is bucket
                    and int(bucket.get("generation") or 0) == start_gen
                )
            if not still_alive or st1.get("offline_mode"):
                return
            if delay_sec > 0.0:
                time.sleep(delay_sec)
            with cls._lock:
                still_alive = (
                    cls._buckets.get(scope) is bucket
                    and int(bucket.get("generation") or 0) == start_gen
                )
            if not still_alive:
                return
            cls.preload_directory_background(
                erp_client,
                school_id=school_id,
                user_id=user_id,
                role=role,
                token=token,
                access=access,
                role_perms=role_perms,
                background=False,
                force=force,
            )

        t = threading.Thread(target=_runner, name=f"erp-progressive-preload-{scope[0][:8]}", daemon=True)
        t.start()
        return cls.get_status(scope)

    @classmethod
    def get_status(cls, scope: CacheScope | None) -> dict[str, Any]:
        if scope is None:
            return {"active": False, "stage1_ready": False, "stage2_ready": False, "offline_mode": False}
        with cls._lock:
            b = cls._buckets.get(scope)
            if b is None:
                return {
                    "active": False,
                    "scope": {"school_id": scope[0], "role": scope[2]},
                    "stage1_ready": False,
                    "stage2_ready": False,
                    "offline_mode": False,
                }
            mem_bytes = _estimate_bytes(
                {
                    "sessions": b["academic_sessions"],
                    "classes": b["classes"],
                    "sections": b["sections"],
                    "fee_heads": b["fee_heads"],
                    "billing_periods": b["billing_periods"],
                    "fee_structures": b["fee_structures"],
                    "students": b["students"],
                    "guardians": b["guardians"],
                    "guardian_links": b["guardian_links"],
                }
            )
            return {
                "active": True,
                "scope": {"school_id": scope[0], "user_id": scope[1], "role": scope[2]},
                "ttl_seconds": DesktopConfig.ERP_CACHE_TTL_SECONDS,
                "stage1_ready": b["stage1_ready"],
                "stage2_ready": b["stage2_ready"],
                "stage1_loading": b["stage1_loading"],
                "stage2_loading": b["stage2_loading"],
                "stage1_synced_at": b["stage1_synced_at"],
                "stage2_synced_at": b["stage2_synced_at"],
                "offline_mode": b["offline_mode"],
                "last_error": b["last_error"],
                "counts": {
                    "sessions": len(b["academic_sessions"]),
                    "classes": len(b["classes"]),
                    "sections": len(b["sections"]),
                    "fee_heads": len(b["fee_heads"]),
                    "billing_periods": len(b["billing_periods"]),
                    "fee_structures": len(b["fee_structures"]),
                    "students": len(b["students"]),
                    "guardians": len(b["guardians"]),
                    "guardian_links": len(b["guardian_links"]),
                },
                "completeness": {
                    "students_complete": b["students_complete"],
                    "guardians_complete": b["guardians_complete"],
                    "links_complete": b["links_complete"],
                },
                "metrics": dict(b["metrics"]),
                "unsupported_endpoints": list(b.get("unsupported_endpoints") or []),
                "category_errors": dict(b.get("category_errors") or {}),
                "estimated_memory_bytes": mem_bytes,
            }

    @classmethod
    def get_master_bundle(cls, scope: CacheScope | None) -> dict[str, Any]:
        if scope is None:
            return {"payment_modes": list(MANUAL_PAYMENT_MODES), "status": cls.get_status(None)}
        with cls._lock:
            b = cls._buckets.get(scope)
            status = cls.get_status(scope)
            if b is None:
                return {"payment_modes": list(MANUAL_PAYMENT_MODES), "status": status}
            return {
                "school_profile": copy.deepcopy(b["school_profile"]),
                "payment_modes": copy.deepcopy(b["payment_modes"]),
                "academic_sessions": copy.deepcopy(b["academic_sessions"]),
                "classes": copy.deepcopy(b["classes"]),
                "sections": copy.deepcopy(b["sections"]),
                "fee_heads": copy.deepcopy(b["fee_heads"]),
                "billing_periods": copy.deepcopy(b["billing_periods"]),
                "fee_structures": copy.deepcopy(b["fee_structures"]),
                "status": status,
            }

    @classmethod
    def search_students_and_guardians(
        cls,
        scope: CacheScope | None,
        *,
        query: str = "",
        academic_year_id: str = "",
        class_id: str = "",
        section_id: str = "",
        roll_no: str = "",
        status: str = "",
        limit: int = 40,
        erp_client: Any = None,
        allow_api_fallback: bool = True,
    ) -> dict[str, Any]:
        """Search preloaded RAM index first (0 requests); fallback to bounded API if cache incomplete."""
        clean_q = (query or "").strip()
        q_low = clean_q.lower()
        q_digits = normalize_mobile_number(clean_q)
        ay_f = (academic_year_id or "").strip()
        cls_f = (class_id or "").strip()
        sec_f = (section_id or "").strip()
        roll_f = (roll_no or "").strip().lower()
        stat_f = (status or "").strip().upper()
        max_out = max(1, min(100, int(limit)))

        bucket = None
        if scope is not None:
            with cls._lock:
                bucket = cls._buckets.get(scope)

        cache_usable = bool(bucket and bucket.get("stage2_ready") and bucket.get("students_complete"))
        if cache_usable and bucket is not None:
            with cls._lock:
                stu_matches: list[dict[str, Any]] = []
                matched_gids: set[str] = set()
                links_by_stu = bucket["links_by_student"]
                links_by_grd = bucket["links_by_guardian"]
                grd_by_id = bucket["guardians_by_id"]

                # First detect direct guardian matches (by name or normalized mobile)
                if q_low:
                    for gid, g_rec in grd_by_id.items():
                        g_name = (g_rec.get("full_name") or "").lower()
                        g_mob = g_rec.get("norm_mobile") or ""
                        g_alt = g_rec.get("norm_alt_mobile") or ""
                        if q_low in g_name or (len(q_digits) >= 4 and (q_digits in g_mob or q_digits in g_alt)):
                            matched_gids.add(gid)

                for stu in bucket["students"]:
                    if stat_f and str(stu.get("status") or "").upper() != stat_f:
                        continue
                    enr = stu.get("current_enrollment") or {}
                    if ay_f and str(enr.get("academic_year_id") or "") != ay_f:
                        continue
                    if cls_f and str(enr.get("class_id") or "") != cls_f:
                        continue
                    if sec_f and str(enr.get("section_id") or "") != sec_f:
                        continue
                    if roll_f and roll_f not in str(enr.get("roll_no") or "").lower():
                        continue

                    sid = stu["id"]
                    s_links = links_by_stu.get(sid, [])
                    if q_low:
                        s_code = str(stu.get("student_code") or "").lower()
                        s_adm = str(stu.get("admission_no") or "").lower()
                        s_name = str(stu.get("full_name") or "").lower()
                        s_mob = normalize_mobile_number(stu.get("mobile"))
                        s_roll = str(enr.get("roll_no") or "").lower()
                        direct_hit = (
                            q_low in s_code
                            or q_low in s_adm
                            or q_low in s_name
                            or q_low in s_roll
                            or (len(q_digits) >= 4 and q_digits in s_mob)
                        )
                        guardian_hit = any(
                            (lk.get("guardian_id") in matched_gids)
                            or q_low in str(lk.get("guardian_name") or "").lower()
                            or (len(q_digits) >= 4 and q_digits in (lk.get("norm_mobile") or ""))
                            for lk in s_links
                        )
                        if not (direct_hit or guardian_hit):
                            continue

                    # Annotate with verified guardian summaries and guardian-linked sibling count
                    annotated_links = [
                        {
                            "guardian_id": lk["guardian_id"],
                            "guardian_name": lk["guardian_name"],
                            "guardian_mobile": lk["guardian_mobile"],
                            "relationship": lk["relationship"],
                            "is_primary_contact": lk["is_primary_contact"],
                            "is_fee_payer": lk["is_fee_payer"],
                            "linked_student_count": len(links_by_grd.get(lk["guardian_id"], [])),
                        }
                        for lk in s_links
                    ]
                    item = copy.deepcopy(stu)
                    item["guardians"] = annotated_links
                    stu_matches.append(item)
                    if len(stu_matches) >= max_out:
                        break

                # Build guardian groups keyed strictly by guardian_id (separate groups for shared mobile)
                guardian_groups: list[dict[str, Any]] = []
                for gid in sorted(matched_gids):
                    g_rec = grd_by_id.get(gid)
                    if not g_rec:
                        continue
                    g_links = links_by_grd.get(gid, [])
                    linked_students = []
                    for lk in g_links:
                        st = bucket["students_by_id"].get(lk["student_id"])
                        linked_students.append(
                            {
                                "student_id": lk["student_id"],
                                "student_code": (st or {}).get("student_code") or lk.get("student_code"),
                                "admission_no": (st or {}).get("admission_no") or "",
                                "full_name": (st or {}).get("full_name") or lk.get("student_name"),
                                "status": (st or {}).get("status") or "ACTIVE",
                                "relationship": lk.get("relationship") or "",
                                "current_enrollment": copy.deepcopy((st or {}).get("current_enrollment")),
                            }
                        )
                    guardian_groups.append(
                        {
                            "guardian_id": gid,
                            "full_name": g_rec.get("full_name") or "",
                            "mobile": g_rec.get("mobile") or "",
                            "linked_students": linked_students,
                        }
                    )

                return {
                    "source": "CACHE",
                    "offline_mode": bool(bucket.get("offline_mode")),
                    "students": stu_matches,
                    "guardian_groups": guardian_groups,
                    "status": cls.get_status(scope),
                }

        # Bounded paginated API fallback (respects ERP_API_MAX_LIMIT <= 100)
        if not allow_api_fallback or erp_client is None:
            return {
                "source": "CACHE_UNAVAILABLE",
                "offline_mode": bool(bucket and bucket.get("offline_mode")),
                "students": [],
                "guardian_groups": [],
                "status": cls.get_status(scope),
            }

        if bucket is not None:
            with cls._lock:
                bucket["metrics"]["fallback_requests"] += 1

        api_params: dict[str, Any] = {"limit": min(100, max_out), "offset": 0}
        if clean_q:
            api_params["search"] = clean_q
        if ay_f:
            api_params["academic_year_id"] = ay_f
        if cls_f:
            api_params["class_id"] = cls_f
        if sec_f:
            api_params["section_id"] = sec_f
        if stat_f:
            api_params["status"] = stat_f

        stu_res = erp_client.request("GET", "/api/erp/students", scope="school", params=api_params)
        api_students = ((stu_res.get("data") or {}).get("students") or []) if stu_res.get("ok") else []

        if roll_f:
            api_students = [
                s for s in api_students
                if roll_f in str(((s.get("current_enrollment") or {}).get("roll_no")) or "").lower()
            ]

        api_groups: list[dict[str, Any]] = []
        if clean_q and len(clean_q) >= 2:
            if bucket is not None:
                with cls._lock:
                    bucket["metrics"]["fallback_requests"] += 1
            grd_res = erp_client.request(
                "GET",
                "/api/erp/guardians",
                scope="school",
                params={"search": clean_q, "is_active": "true", "limit": 25, "offset": 0},
            )
            if grd_res.get("ok"):
                for g_row in (grd_res.get("data") or {}).get("guardians") or []:
                    gid = g_row.get("id")
                    if not gid:
                        continue
                    g_det = erp_client.request("GET", f"/api/erp/guardians/{gid}", scope="school")
                    g_obj = ((g_det.get("data") or {}).get("guardian") or g_row) if g_det.get("ok") else g_row
                    api_groups.append(
                        {
                            "guardian_id": gid,
                            "full_name": g_obj.get("full_name") or "",
                            "mobile": g_obj.get("mobile") or "",
                            "linked_students": g_obj.get("linked_students") or [],
                        }
                    )

        return {
            "source": "API_FALLBACK" if stu_res.get("ok") else "OFFLINE",
            "offline_mode": not stu_res.get("ok") and int(stu_res.get("status_code") or 503) >= 500,
            "students": api_students,
            "guardian_groups": api_groups,
            "status": cls.get_status(scope),
        }
