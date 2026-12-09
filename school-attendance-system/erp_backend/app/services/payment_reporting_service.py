"""Step 9G Collection Reports and Basic Cashier Daily Closing Service (Phase 1 LightWeight JSON)."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.audit_repository import AuditRepository
from app.repositories.payment_reporting_repository import CashierClosingRow, PaymentReportingRepository
from app.services.academic_helpers import parse_iso_date
from app.services.billing_math import ZERO, money_str, to_money
from app.services.id_generator import IDGenerator
from app.utils.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.utils.validators import parse_positive_int, parse_uuid, require_non_empty_str

REPORT_ALIASES: dict[str, str] = {
    "daily": "daily",
    "daily_collections": "daily",
    "cashiers": "cashiers",
    "cashier_wise": "cashiers",
    "payment_modes": "payment_modes",
    "modes": "payment_modes",
    "students": "students",
    "student_wise": "students",
    "classes": "classes",
    "class_wise": "classes",
    "outstanding": "outstanding",
    "outstanding_fees": "outstanding",
    "advances": "advances",
    "available_advances": "advances",
    "refunds_reversals_cheques": "refunds_reversals_cheques",
    "exceptions": "refunds_reversals_cheques",
}

VALID_CLOSING_STATUSES = frozenset({"SUBMITTED", "APPROVED"})
_CTRL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_IST_TZ = timezone(timedelta(hours=5, minutes=30))

ALLOWED_CLOSING_SUBMIT_FIELDS = frozenset(
    {
        "business_date",
        "opening_cash_amount",
        "actual_counted_cash",
        "authorized_cash_corrections",
        "correction_reason",
        "correction_authorized_by",
        "closing_remarks",
        "remarks",
        "idempotency_key",
    }
)
ALLOWED_CLOSING_APPROVE_FIELDS = frozenset({"confirmed", "approval_remarks", "remarks", "idempotency_key"})


def _parse_money(raw: Any, field: str, *, allow_negative: bool = False) -> Decimal:
    if raw is None or isinstance(raw, bool):
        raise ValidationError(f"Field '{field}' must be a numeric amount.", error_code="INVALID_AMOUNT")
    try:
        dec = Decimal(str(raw).strip()) if isinstance(raw, (str, int, Decimal)) else Decimal(str(raw))
    except (InvalidOperation, ValueError):
        raise ValidationError(f"Field '{field}' is not a valid decimal.", error_code="INVALID_AMOUNT") from None
    if not dec.is_finite():
        raise ValidationError(f"Field '{field}' must be finite.", error_code="INVALID_AMOUNT")
    exp = dec.as_tuple().exponent
    if isinstance(exp, int) and exp < -2:
        raise ValidationError(f"Field '{field}' cannot exceed 2 decimal places.", error_code="INVALID_MONEY_PRECISION")
    if not allow_negative and dec < ZERO:
        raise ValidationError(f"Field '{field}' cannot be negative.", error_code="INVALID_AMOUNT")
    if abs(dec) > Decimal("999999999.99"):
        raise ValidationError(f"Field '{field}' exceeds allowed bound.", error_code="INVALID_AMOUNT")
    return to_money(dec)


def _clean_text(raw: Any, field: str, *, max_len: int = 500) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValidationError(f"Field '{field}' must be a string.")
    cleaned = _CTRL_CHARS_RE.sub("", raw).strip()
    if not cleaned:
        return None
    if len(cleaned) > max_len:
        raise ValidationError(f"Field '{field}' exceeds maximum length of {max_len}.")
    return cleaned


def _validate_keys(payload: Any, allowed: frozenset[str], label: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValidationError(f"{label} must be a JSON object.")
    extra = set(payload.keys()) - allowed
    if extra:
        raise ValidationError(
            f"Unsupported fields in {label}: {', '.join(sorted(extra))}.",
            error_code="UNSUPPORTED_FIELDS",
        )
    return payload


def _serialize_closing(row: CashierClosingRow) -> dict[str, Any]:
    return {
        "closing_id": row.id,
        "closing_no": row.closing_no,
        "school_id": row.school_id,
        "cashier_id": row.cashier_id,
        "cashier_role": row.cashier_role,
        "cashier_code": row.cashier_code,
        "cashier_name": row.cashier_name,
        "business_date": row.business_date.isoformat(),
        "opening_cash_tracked": row.opening_cash_amount is not None,
        "opening_cash_amount": money_str(row.opening_cash_amount) if row.opening_cash_amount is not None else None,
        "confirmed_cash_collections": money_str(row.confirmed_cash_collections),
        "cash_refunds_outflow": money_str(row.cash_refunds_outflow),
        "authorized_cash_corrections": money_str(row.authorized_cash_corrections),
        "correction_reason": row.correction_reason,
        "correction_authorized_by": row.correction_authorized_by,
        "correction_authorized_by_name": row.correction_authorized_by_name,
        "expected_closing_cash": money_str(row.expected_closing_cash) if row.expected_closing_cash is not None else None,
        "actual_counted_cash": money_str(row.actual_counted_cash),
        "difference_amount": money_str(row.difference_amount) if row.difference_amount is not None else None,
        "non_cash_summary": row.non_cash_summary_snapshot,
        "status": row.status,
        "closing_remarks": row.closing_remarks,
        "closed_at": row.closed_at.astimezone(timezone.utc).isoformat(),
        "approved_by": row.approved_by,
        "approved_by_name": row.approved_by_name,
        "approved_by_code": row.approved_by_code,
        "approved_at": row.approved_at.astimezone(timezone.utc).isoformat() if row.approved_at else None,
        "approval_remarks": row.approval_remarks,
    }


def _aggregate_flow_buckets(raw: dict[str, Any]) -> dict[str, Any]:
    """Build daily, cashier, mode, student, class buckets & grand totals cleanly without double-counting."""
    is_slice = raw["is_slice"]
    by_day: dict[str, dict[str, Any]] = {}
    by_cashier: dict[str, dict[str, Any]] = {}
    by_mode: dict[str, dict[str, Any]] = {}
    by_student: dict[str, dict[str, Any]] = {}
    by_class: dict[str, dict[str, Any]] = {}

    def _empty_bucket(meta: dict[str, Any]) -> dict[str, Any]:
        return {
            **meta,
            "_gross": ZERO,
            "_refunds": ZERO,
            "_reversals": ZERO,
            "_bounced": ZERO,
            "_pay_cnt": 0,
            "_ref_cnt": 0,
            "_rev_cnt": 0,
            "_bnc_cnt": 0,
            "_cash_gross": ZERO,
            "_non_cash_gross": ZERO,
            "_alloc": ZERO,
            "_adv": ZERO,
            "_students": set(),
        }

    total_gross = ZERO
    total_refunds = ZERO
    total_reversals = ZERO
    total_bounced = ZERO
    total_pay_cnt = 0
    total_ref_cnt = 0
    total_rev_cnt = 0
    total_bnc_cnt = 0

    for row in raw["gross_rows"]:
        op_dt = row[0].isoformat() if isinstance(row[0], date) else str(row[0])
        cid, crole, cname, ccode, mode = row[1], row[2], row[3], row[4], row[5]
        cnt, amt = int(row[6]), to_money(row[7])
        total_gross = to_money(total_gross + amt)
        total_pay_cnt += cnt

        day_b = by_day.setdefault(op_dt, _empty_bucket({"date": op_dt}))
        day_b["_gross"] = to_money(day_b["_gross"] + amt)
        day_b["_pay_cnt"] += cnt

        csh_b = by_cashier.setdefault(
            cid,
            _empty_bucket({"actor_id": cid, "actor_role": crole, "actor_name": cname, "actor_code": ccode}),
        )
        csh_b["_gross"] = to_money(csh_b["_gross"] + amt)
        csh_b["_pay_cnt"] += cnt
        if mode == "CASH":
            csh_b["_cash_gross"] = to_money(csh_b["_cash_gross"] + amt)
        else:
            csh_b["_non_cash_gross"] = to_money(csh_b["_non_cash_gross"] + amt)

        mode_b = by_mode.setdefault(mode, _empty_bucket({"payment_mode": mode}))
        mode_b["_gross"] = to_money(mode_b["_gross"] + amt)
        mode_b["_pay_cnt"] += cnt

        if is_slice:
            sid, scode, sadm, sname, clsid, clscode, clsname = row[8], row[9], row[10], row[11], row[12], row[13], row[14]
            alloc_amt, adv_amt = to_money(row[15]), to_money(row[16])
            stu_b = by_student.setdefault(
                sid,
                _empty_bucket(
                    {
                        "student_id": sid,
                        "student_code": scode,
                        "admission_no": sadm,
                        "student_name": sname,
                        "class_id": clsid,
                        "class_name": clsname,
                    }
                ),
            )
            stu_b["_gross"] = to_money(stu_b["_gross"] + amt)
            stu_b["_alloc"] = to_money(stu_b["_alloc"] + alloc_amt)
            stu_b["_adv"] = to_money(stu_b["_adv"] + adv_amt)
            stu_b["_pay_cnt"] += cnt

            cls_key = clsid or "__UNASSIGNED__"
            cls_b = by_class.setdefault(
                cls_key,
                _empty_bucket({"class_id": clsid, "class_code": clscode, "class_name": clsname or "Unassigned"}),
            )
            cls_b["_gross"] = to_money(cls_b["_gross"] + amt)
            cls_b["_alloc"] = to_money(cls_b["_alloc"] + alloc_amt)
            cls_b["_adv"] = to_money(cls_b["_adv"] + adv_amt)
            cls_b["_pay_cnt"] += cnt
            cls_b["_students"].add(sid)

    for row in raw["refund_rows"]:
        op_dt = row[0].isoformat() if isinstance(row[0], date) else str(row[0])
        cid, mode, _rmode, sid, clsid = row[1], row[2], row[3], row[4], row[5]
        cnt, amt = int(row[6]), to_money(row[7])
        total_refunds = to_money(total_refunds + amt)
        total_ref_cnt += cnt

        for bucket_map, key, meta in (
            (by_day, op_dt, {"date": op_dt}),
            (by_cashier, cid, {"actor_id": cid, "actor_role": None, "actor_name": None, "actor_code": None}),
            (by_mode, mode, {"payment_mode": mode}),
        ):
            b = bucket_map.setdefault(key, _empty_bucket(meta))
            b["_refunds"] = to_money(b["_refunds"] + amt)
            b["_ref_cnt"] += cnt

        if is_slice:
            if sid:
                sb = by_student.setdefault(sid, _empty_bucket({"student_id": sid, "student_code": None, "admission_no": None, "student_name": None, "class_id": clsid, "class_name": None}))
                sb["_refunds"] = to_money(sb["_refunds"] + amt)
                sb["_ref_cnt"] += cnt
            cls_key = clsid or "__UNASSIGNED__"
            cb = by_class.setdefault(cls_key, _empty_bucket({"class_id": clsid, "class_code": None, "class_name": "Unassigned"}))
            cb["_refunds"] = to_money(cb["_refunds"] + amt)
            cb["_ref_cnt"] += cnt

    for row in raw["reversal_rows"]:
        op_dt = row[0].isoformat() if isinstance(row[0], date) else str(row[0])
        st, cid, mode = row[1], row[2], row[3]
        cnt, amt = int(row[4]), to_money(row[5])
        is_bnc = st == "BOUNCED"
        if is_bnc:
            total_bounced = to_money(total_bounced + amt)
            total_bnc_cnt += cnt
        else:
            total_reversals = to_money(total_reversals + amt)
            total_rev_cnt += cnt

        for bucket_map, key, meta in (
            (by_day, op_dt, {"date": op_dt}),
            (by_cashier, cid, {"actor_id": cid, "actor_role": None, "actor_name": None, "actor_code": None}),
            (by_mode, mode, {"payment_mode": mode}),
        ):
            b = bucket_map.setdefault(key, _empty_bucket(meta))
            if is_bnc:
                b["_bounced"] = to_money(b["_bounced"] + amt)
                b["_bnc_cnt"] += cnt
            else:
                b["_reversals"] = to_money(b["_reversals"] + amt)
                b["_rev_cnt"] += cnt

        if is_slice:
            sid, clsid = row[6], row[7]
            if sid:
                sb = by_student.setdefault(sid, _empty_bucket({"student_id": sid, "student_code": None, "admission_no": None, "student_name": None, "class_id": clsid, "class_name": None}))
                if is_bnc:
                    sb["_bounced"] = to_money(sb["_bounced"] + amt)
                    sb["_bnc_cnt"] += cnt
                else:
                    sb["_reversals"] = to_money(sb["_reversals"] + amt)
                    sb["_rev_cnt"] += cnt
            cls_key = clsid or "__UNASSIGNED__"
            cb = by_class.setdefault(cls_key, _empty_bucket({"class_id": clsid, "class_code": None, "class_name": "Unassigned"}))
            if is_bnc:
                cb["_bounced"] = to_money(cb["_bounced"] + amt)
                cb["_bnc_cnt"] += cnt
            else:
                cb["_reversals"] = to_money(cb["_reversals"] + amt)
                cb["_rev_cnt"] += cnt

    def _finalize(b: dict[str, Any], *, include_cash_split: bool = False, include_slice_split: bool = False) -> dict[str, Any]:
        net = to_money(b["_gross"] - b["_refunds"] - b["_reversals"] - b["_bounced"])
        out = {k: v for k, v in b.items() if not k.startswith("_")}
        out.update(
            {
                "payment_count": b["_pay_cnt"],
                "refund_count": b["_ref_cnt"],
                "reversal_count": b["_rev_cnt"],
                "bounced_count": b["_bnc_cnt"],
                "gross_collection": money_str(b["_gross"]),
                "refunds_amount": money_str(b["_refunds"]),
                "reversals_amount": money_str(b["_reversals"]),
                "bounced_amount": money_str(b["_bounced"]),
                "net_collection": money_str(net),
            }
        )
        if include_cash_split:
            out["cash_gross"] = money_str(b["_cash_gross"])
            out["non_cash_gross"] = money_str(b["_non_cash_gross"])
        if include_slice_split:
            out["gross_allocated"] = money_str(b["_alloc"])
            out["gross_advance"] = money_str(b["_adv"])
            if b["_students"]:
                out["student_count"] = len(b["_students"])
        return out

    net_total = to_money(total_gross - total_refunds - total_reversals - total_bounced)
    summary = {
        "payment_count": total_pay_cnt,
        "refund_count": total_ref_cnt,
        "reversal_count": total_rev_cnt,
        "bounced_count": total_bnc_cnt,
        "gross_collection": money_str(total_gross),
        "refunds_amount": money_str(total_refunds),
        "reversals_amount": money_str(total_reversals),
        "bounced_amount": money_str(total_bounced),
        "net_collection": money_str(net_total),
        "pending_cheques_excluded": {
            "count": raw["pending_cheque_count"],
            "amount": money_str(raw["pending_cheque_amount"]),
        },
    }
    return {
        "summary": summary,
        "daily": sorted((_finalize(v) for v in by_day.values()), key=lambda x: x["date"], reverse=True),
        "cashiers": sorted((_finalize(v, include_cash_split=True) for v in by_cashier.values()), key=lambda x: Decimal(x["net_collection"]), reverse=True),
        "payment_modes": sorted((_finalize(v) for v in by_mode.values()), key=lambda x: x["payment_mode"]),
        "students": sorted((_finalize(v, include_slice_split=True) for v in by_student.values()), key=lambda x: Decimal(x["net_collection"]), reverse=True),
        "classes": sorted((_finalize(v, include_slice_split=True) for v in by_class.values()), key=lambda x: Decimal(x["net_collection"]), reverse=True),
    }


class PaymentReportingService:
    """School-scoped collection reports & cashier daily closing workflow."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        id_generator: IDGenerator,
        repo: PaymentReportingRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._id_gen = id_generator
        self._repo = repo or PaymentReportingRepository()
        self._audit = audit_repo or AuditRepository()

    @staticmethod
    def _paginate(items: list[dict[str, Any]], limit: int, offset: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        total = len(items)
        page = items[offset : offset + limit]
        return page, {
            "limit": limit,
            "offset": offset,
            "total_count": total,
            "returned_count": len(page),
            "has_more": (offset + len(page)) < total,
        }

    # -----------------------------------------------------------------------
    # 1. Collection Reports (Read-Only JSON)
    # -----------------------------------------------------------------------

    def generate_collection_report(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        report_name: str,
        filters: dict[str, Any] | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = require_non_empty_str(actor_role, "actor_role", 30).upper()
        canon_report = REPORT_ALIASES.get((report_name or "").strip().lower())
        if not canon_report:
            raise ValidationError(f"Unsupported collection report '{report_name}'.", error_code="UNSUPPORTED_REPORT")

        safe_limit = parse_positive_int(limit, "limit", minimum=1, maximum=100)
        safe_offset = parse_positive_int(offset, "offset", minimum=0, maximum=100000)

        raw_f = filters or {}
        if norm_role == "CASHIER" and canon_report in ("outstanding", "advances"):
            raise ForbiddenError(
                "School-wide outstanding and advance portfolio reports require School Administrator access.",
                error_code="INSUFFICIENT_PERMISSION",
            )

        raw_cashier = _clean_text(raw_f.get("cashier_id"), "cashier_id", max_len=64)
        filter_cashier_id: str | None = None
        if raw_cashier is not None:
            if norm_role == "CASHIER":
                raise ForbiddenError(
                    "Filtering reports by cashier_id is restricted to School Administrators.",
                    error_code="INSUFFICIENT_PERMISSION",
                )
            filter_cashier_id = parse_uuid(raw_cashier, "cashier_id")

        cashier_actor_id = norm_actor if norm_role == "CASHIER" else None
        raw_from = _clean_text(raw_f.get("from_date"), "from_date", max_len=20)
        raw_to = _clean_text(raw_f.get("to_date"), "to_date", max_len=20)
        from_dt = parse_iso_date(raw_from, "from_date") if raw_from else None
        to_dt = parse_iso_date(raw_to, "to_date") if raw_to else None
        if from_dt and to_dt and from_dt > to_dt:
            raise ValidationError("from_date must be on or before to_date.", error_code="INVALID_DATE_RANGE")

        raw_ay = _clean_text(raw_f.get("academic_year_id"), "academic_year_id", max_len=64)
        raw_cls = _clean_text(raw_f.get("class_id"), "class_id", max_len=64)
        raw_stu = _clean_text(raw_f.get("student_id"), "student_id", max_len=64)
        norm_ay = parse_uuid(raw_ay, "academic_year_id") if raw_ay else None
        norm_cls = parse_uuid(raw_cls, "class_id") if raw_cls else None
        norm_stu = parse_uuid(raw_stu, "student_id") if raw_stu else None
        overdue_only = str(raw_f.get("overdue_only") or "").strip().lower() in ("true", "1", "yes")

        scope = "OWN_COLLECTIONS_ONLY" if norm_role == "CASHIER" else "SCHOOL_WIDE"

        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    if canon_report in ("daily", "cashiers", "payment_modes", "students", "classes"):
                        force_slice = canon_report in ("students", "classes")
                        raw = self._repo._query_student_attributed_flows(
                            cur,
                            school_id=norm_school,
                            cashier_actor_id=cashier_actor_id,
                            filter_cashier_id=filter_cashier_id,
                            from_date=from_dt,
                            to_date=to_dt,
                            academic_year_id=norm_ay,
                            class_id=norm_cls,
                            student_id=norm_stu,
                            include_header_payment_metrics=(not force_slice and norm_ay is None and norm_cls is None and norm_stu is None),
                        )
                        agg = _aggregate_flow_buckets(raw)
                        items, pag = self._paginate(agg[canon_report], safe_limit, safe_offset)
                        return {
                            "report": canon_report,
                            "scope": scope,
                            "summary": agg["summary"],
                            "items": items,
                            "pagination": pag,
                        }

                    if canon_report == "outstanding":
                        res = self._repo.query_outstanding_fees(
                            cur,
                            school_id=norm_school,
                            academic_year_id=norm_ay,
                            class_id=norm_cls,
                            student_id=norm_stu,
                            overdue_only=overdue_only,
                            limit=safe_limit,
                            offset=safe_offset,
                        )
                        s = res["summary"]
                        items = [
                            {
                                "student_id": r[0],
                                "student_code": r[1],
                                "admission_no": r[2],
                                "student_name": r[3],
                                "class_id": r[4],
                                "class_name": r[5],
                                "academic_year_id": r[6],
                                "academic_year_code": r[7],
                                "invoice_count": int(r[8]),
                                "total_billed": money_str(to_money(r[9])),
                                "total_paid": money_str(to_money(r[10])),
                                "total_adjusted": money_str(to_money(r[11])),
                                "outstanding_amount": money_str(to_money(r[12])),
                                "overdue_amount": money_str(to_money(r[13])),
                            }
                            for r in res["rows"]
                        ]
                        return {
                            "report": "outstanding",
                            "scope": scope,
                            "summary": {
                                "student_count": int(s[0]) if s else 0,
                                "invoice_count": int(s[1]) if s else 0,
                                "total_billed": money_str(to_money(s[2]) if s and s[2] is not None else ZERO),
                                "total_paid": money_str(to_money(s[3]) if s and s[3] is not None else ZERO),
                                "total_adjusted": money_str(to_money(s[4]) if s and s[4] is not None else ZERO),
                                "total_outstanding": money_str(to_money(s[5]) if s and s[5] is not None else ZERO),
                                "total_overdue": money_str(to_money(s[6]) if s and s[6] is not None else ZERO),
                            },
                            "items": items,
                            "pagination": {
                                "limit": safe_limit,
                                "offset": safe_offset,
                                "total_count": res["total_count"],
                                "returned_count": len(items),
                                "has_more": (safe_offset + len(items)) < res["total_count"],
                            },
                        }

                    if canon_report == "advances":
                        res = self._repo.query_available_advances(
                            cur,
                            school_id=norm_school,
                            academic_year_id=norm_ay,
                            class_id=norm_cls,
                            student_id=norm_stu,
                            limit=safe_limit,
                            offset=safe_offset,
                        )
                        s = res["summary"]
                        items = [
                            {
                                "student_id": r[0],
                                "student_code": r[1],
                                "admission_no": r[2],
                                "student_name": r[3],
                                "student_status": r[4],
                                "class_id": r[5],
                                "class_name": r[6],
                                "credit_count": int(r[7]),
                                "original_amount": money_str(to_money(r[8])),
                                "utilized_amount": money_str(to_money(r[9])),
                                "refunded_amount": money_str(to_money(r[10])),
                                "reversed_amount": money_str(to_money(r[11])),
                                "available_balance": money_str(to_money(r[12])),
                            }
                            for r in res["rows"]
                        ]
                        return {
                            "report": "advances",
                            "scope": scope,
                            "summary": {
                                "student_count": int(s[0]) if s else 0,
                                "credit_count": int(s[1]) if s else 0,
                                "original_amount": money_str(to_money(s[2]) if s and s[2] is not None else ZERO),
                                "utilized_amount": money_str(to_money(s[3]) if s and s[3] is not None else ZERO),
                                "refunded_amount": money_str(to_money(s[4]) if s and s[4] is not None else ZERO),
                                "reversed_amount": money_str(to_money(s[5]) if s and s[5] is not None else ZERO),
                                "total_available_balance": money_str(to_money(s[6]) if s and s[6] is not None else ZERO),
                            },
                            "items": items,
                            "pagination": {
                                "limit": safe_limit,
                                "offset": safe_offset,
                                "total_count": res["total_count"],
                                "returned_count": len(items),
                                "has_more": (safe_offset + len(items)) < res["total_count"],
                            },
                        }

                    res = self._repo.query_refunds_reversals_cheques(
                        cur,
                        school_id=norm_school,
                        cashier_actor_id=cashier_actor_id,
                        filter_cashier_id=filter_cashier_id,
                        from_date=from_dt,
                        to_date=to_dt,
                        academic_year_id=norm_ay,
                        limit=safe_limit,
                        offset=safe_offset,
                    )
                    rf_by_status = {r[0]: {"count": int(r[1]), "amount": money_str(to_money(r[2]))} for r in res["refund_summary"]}
                    chq_buckets = {
                        "PENDING": {"count": 0, "amount": "0.00"},
                        "CLEARED": {"count": 0, "amount": "0.00"},
                        "BOUNCED_PRE_CLEARANCE": {"count": 0, "amount": "0.00"},
                        "BOUNCED_POST_CLEARANCE": {"count": 0, "amount": "0.00"},
                    }
                    for st, was_cleared, cnt, amt in res["cheque_summary"]:
                        dec = to_money(amt)
                        if st == "PENDING":
                            chq_buckets["PENDING"] = {"count": int(cnt), "amount": money_str(dec)}
                        elif st == "BOUNCED":
                            k = "BOUNCED_POST_CLEARANCE" if was_cleared else "BOUNCED_PRE_CLEARANCE"
                            chq_buckets[k] = {"count": int(cnt), "amount": money_str(dec)}
                        elif was_cleared:
                            prev = Decimal(chq_buckets["CLEARED"]["amount"])
                            chq_buckets["CLEARED"] = {"count": chq_buckets["CLEARED"]["count"] + int(cnt), "amount": money_str(to_money(prev + dec))}
                    rv_s = res["reversal_summary"]
                    return {
                        "report": "refunds_reversals_cheques",
                        "scope": scope,
                        "summary": {
                            "refunds_by_status": rf_by_status,
                            "reversals": {
                                "count": int(rv_s[0]) if rv_s else 0,
                                "amount": money_str(to_money(rv_s[1]) if rv_s and rv_s[1] is not None else ZERO),
                            },
                            "cheques_by_lifecycle": chq_buckets,
                        },
                        "refunds": [
                            {
                                "refund_id": r[0],
                                "refund_no": r[1],
                                "payment_id": r[2],
                                "payment_no": r[3],
                                "student_id": r[4],
                                "student_name": r[5],
                                "amount": money_str(to_money(r[6])),
                                "refund_mode": r[7],
                                "status": r[8],
                                "reason": r[9],
                                "processed_at": r[10].isoformat() if r[10] else None,
                                "created_at": r[11].isoformat() if r[11] else None,
                            }
                            for r in res["refund_rows"]
                        ],
                        "reversals": [
                            {
                                "payment_id": r[0],
                                "payment_no": r[1],
                                "payment_mode": r[2],
                                "amount": money_str(to_money(r[3])),
                                "reversal_reason": r[4],
                                "reversed_at": r[5].isoformat() if r[5] else None,
                                "paid_at": r[6].isoformat() if r[6] else None,
                            }
                            for r in res["reversal_rows"]
                        ],
                        "cheques": [
                            {
                                "payment_id": r[0],
                                "payment_no": r[1],
                                "cheque_number": r[2],
                                "bank_name": r[3],
                                "cheque_date": r[4].isoformat() if r[4] else None,
                                "amount": money_str(to_money(r[5])),
                                "status": r[6],
                                "cleared_date": r[7].isoformat() if r[7] else None,
                                "bounced_date": r[8].isoformat() if r[8] else None,
                                "bounce_reason": r[9],
                                "recorded_at": r[10].isoformat() if r[10] else None,
                            }
                            for r in res["cheque_rows"]
                        ],
                    }
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

    # -----------------------------------------------------------------------
    # 2. Basic Cashier Daily Closing
    # -----------------------------------------------------------------------

    def preview_cash_closing(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        business_date_raw: str | None = None,
        target_cashier_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = require_non_empty_str(actor_role, "actor_role", 30).upper()
        if target_cashier_id is not None:
            if norm_role == "CASHIER" and parse_uuid(target_cashier_id, "cashier_id") != norm_actor:
                raise ForbiddenError("Cashiers can preview only their own daily closing.", error_code="INSUFFICIENT_PERMISSION")
            eff_cashier = parse_uuid(target_cashier_id, "cashier_id")
        else:
            eff_cashier = norm_actor

        bdate = parse_iso_date(business_date_raw, "business_date") if business_date_raw else datetime.now(_IST_TZ).date()

        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    figs = self._repo.get_cash_closing_source_figures(
                        cur,
                        school_id=norm_school,
                        cashier_id=eff_cashier,
                        business_date=bdate,
                    )
                    existing = self._repo.get_closing_by_cashier_date(cur, norm_school, eff_cashier, bdate)
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        return {
            "school_id": norm_school,
            "cashier_id": eff_cashier,
            "business_date": bdate.isoformat(),
            "cash_payment_count": figs["cash_payment_count"],
            "confirmed_cash_collections": money_str(figs["confirmed_cash_collections"]),
            "cash_refunds_amount": money_str(figs["cash_refunds_amount"]),
            "same_day_cash_reversals_amount": money_str(figs["same_day_cash_reversals_amount"]),
            "cash_refunds_outflow": money_str(figs["cash_refunds_outflow"]),
            "net_day_cash_movement": money_str(to_money(figs["confirmed_cash_collections"] - figs["cash_refunds_outflow"])),
            "non_cash_summary": figs["non_cash_summary_snapshot"],
            "already_submitted": existing is not None,
            "existing_closing": _serialize_closing(existing) if existing else None,
        }

    def submit_cash_closing(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        actor_code: str,
        payload: Any,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = require_non_empty_str(actor_role, "actor_role", 30).upper()
        if norm_role not in ("CASHIER", "TEACHER_ADMIN"):
            raise ForbiddenError("Only cashiers and school admins may submit a cash closing.", error_code="INSUFFICIENT_PERMISSION")

        _validate_keys(payload, ALLOWED_CLOSING_SUBMIT_FIELDS, "cashier closing payload")
        if not payload.get("business_date"):
            raise ValidationError("Field 'business_date' is required.", error_code="MISSING_BUSINESS_DATE")
        bdate = parse_iso_date(payload["business_date"], "business_date")

        opening_raw = payload.get("opening_cash_amount")
        opening_cash = _parse_money(opening_raw, "opening_cash_amount") if opening_raw is not None else None
        actual_counted = _parse_money(payload.get("actual_counted_cash"), "actual_counted_cash")

        corr_raw = payload.get("authorized_cash_corrections")
        correction = _parse_money(corr_raw, "authorized_cash_corrections", allow_negative=True) if corr_raw is not None else ZERO
        corr_reason = _clean_text(payload.get("correction_reason"), "correction_reason", max_len=500)
        raw_corr_auth = _clean_text(payload.get("correction_authorized_by"), "correction_authorized_by", max_len=64)
        corr_auth_by = parse_uuid(raw_corr_auth, "correction_authorized_by") if raw_corr_auth else None
        if correction != ZERO:
            if not corr_reason or not corr_auth_by:
                raise ValidationError(
                    "Non-zero authorized_cash_corrections require both correction_reason and correction_authorized_by.",
                    error_code="CORRECTION_AUTHORIZATION_REQUIRED",
                )
        else:
            corr_reason = None
            corr_auth_by = None

        raw_remarks = payload.get("closing_remarks") if payload.get("closing_remarks") is not None else payload.get("remarks")
        closing_remarks = _clean_text(raw_remarks, "closing_remarks", max_len=500)

        idem_raw = require_non_empty_str(payload.get("idempotency_key"), "idempotency_key", 110)
        idem_digest = hashlib.sha256(idem_raw.encode("utf-8")).hexdigest()[:64]
        db_idem_key = f"CLS:{idem_digest}"

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    actor_info = self._repo.get_actor_identity_info(cur, norm_school, norm_actor, norm_role)
                    if not actor_info:
                        raise ForbiddenError("Active cashier/admin account not found in this school.", error_code="INACTIVE_ACTOR")
                    actor_name, db_code = actor_info
                    eff_code = db_code or actor_code
                    server_now = self._repo.get_server_timestamp(cur)
                    if bdate > server_now.astimezone(_IST_TZ).date():
                        raise ValidationError("business_date cannot be in the future.", error_code="INVALID_BUSINESS_DATE")

                    if corr_auth_by is not None:
                        if not self._repo.is_valid_correction_authorizer(cur, norm_school, corr_auth_by):
                            raise ForbiddenError(
                                "correction_authorized_by must be an active TEACHER_ADMIN or ACCOUNTANT in this school.",
                                error_code="INVALID_CORRECTION_AUTHORIZER",
                            )

                    existing_idem = self._repo.get_closing_by_idempotency_key(cur, norm_school, db_idem_key)
                    if existing_idem is not None:
                        if existing_idem.cashier_id != norm_actor:
                            raise ForbiddenError("Idempotency key belongs to another actor.", error_code="IDEMPOTENCY_ACTOR_MISMATCH")
                        if (
                            existing_idem.business_date != bdate
                            or existing_idem.opening_cash_amount != opening_cash
                            or existing_idem.actual_counted_cash != actual_counted
                            or existing_idem.authorized_cash_corrections != correction
                        ):
                            raise ConflictError(
                                "idempotency_key already used with a different cashier closing payload.",
                                error_code="IDEMPOTENCY_KEY_CONFLICT",
                            )
                        return {"closing": _serialize_closing(existing_idem), "idempotent_replay": True}, False

                    dup = self._repo.get_closing_by_cashier_date(cur, norm_school, norm_actor, bdate)
                    if dup is not None:
                        raise ConflictError(
                            f"Daily closing already submitted for {bdate.isoformat()} ({dup.closing_no}).",
                            error_code="DUPLICATE_CASHIER_CLOSING",
                        )

                    figs = self._repo.get_cash_closing_source_figures(
                        cur,
                        school_id=norm_school,
                        cashier_id=norm_actor,
                        business_date=bdate,
                    )
                    confirmed_cash = figs["confirmed_cash_collections"]
                    cash_outflow = figs["cash_refunds_outflow"]

                    if opening_cash is not None:
                        expected_closing: Decimal | None = to_money(opening_cash + confirmed_cash - cash_outflow + correction)
                        difference: Decimal | None = to_money(actual_counted - expected_closing)
                        if difference != ZERO and not closing_remarks:
                            raise ValidationError(
                                f"Remarks are required when physical cash differs from expected closing ({money_str(difference)}).",
                                error_code="CASH_DIFFERENCE_REMARKS_REQUIRED",
                            )
                    else:
                        expected_closing = None
                        difference = None

                    closing_no_res = self._id_gen.next_id(cur, norm_school, "CASHIER_CLOSING", require_active_school=True)
                    closing_id = self._repo.insert_cashier_closing(
                        cur,
                        school_id=norm_school,
                        closing_no=closing_no_res.business_id,
                        cashier_id=norm_actor,
                        cashier_role=norm_role,
                        cashier_code=eff_code,
                        business_date=bdate,
                        opening_cash_amount=opening_cash,
                        confirmed_cash_collections=confirmed_cash,
                        cash_refunds_outflow=cash_outflow,
                        authorized_cash_corrections=correction,
                        correction_reason=corr_reason,
                        correction_authorized_by=corr_auth_by,
                        expected_closing_cash=expected_closing,
                        actual_counted_cash=actual_counted,
                        difference_amount=difference,
                        non_cash_summary_snapshot=figs["non_cash_summary_snapshot"],
                        closing_remarks=closing_remarks,
                        closed_at=server_now,
                        idempotency_key=db_idem_key,
                    )
                    created_row = self._repo.get_closing_by_id(cur, norm_school, closing_id)
                    if created_row is None:
                        raise NotFoundError("Created closing record not found.")

                    self._audit.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=eff_code,
                        actor_role=norm_role,
                        action="CASHIER_CLOSING_SUBMITTED",
                        category="PAYMENTS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="CASHIER_CLOSING",
                        entity_id=closing_id,
                        entity_code=closing_no_res.business_id,
                        details={
                            "business_date": bdate.isoformat(),
                            "confirmed_cash_collections": money_str(confirmed_cash),
                            "cash_refunds_outflow": money_str(cash_outflow),
                            "actual_counted_cash": money_str(actual_counted),
                            "opening_cash_tracked": opening_cash is not None,
                            "difference_amount": money_str(difference) if difference is not None else None,
                            "actor_name": actor_name,
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    return {"closing": _serialize_closing(created_row), "idempotent_replay": False}, True
        except (ValidationError, ForbiddenError, NotFoundError, ConflictError):
            raise
        except psycopg2.IntegrityError as exc:
            raise ConflictError("Duplicate cashier daily closing for this date or idempotency key.", error_code="DUPLICATE_CASHIER_CLOSING") from exc
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

    def list_closings(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        filters: dict[str, Any] | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = require_non_empty_str(actor_role, "actor_role", 30).upper()
        safe_limit = parse_positive_int(limit, "limit", minimum=1, maximum=100)
        safe_offset = parse_positive_int(offset, "offset", minimum=0, maximum=100000)

        raw = filters or {}
        raw_cid = _clean_text(raw.get("cashier_id"), "cashier_id", max_len=64)
        filter_cid: str | None = None
        if raw_cid is not None:
            if norm_role == "CASHIER":
                raise ForbiddenError("Filtering closings by cashier_id is restricted to School Administrators.", error_code="INSUFFICIENT_PERMISSION")
            filter_cid = parse_uuid(raw_cid, "cashier_id")

        raw_st = _clean_text(raw.get("status"), "status", max_len=20)
        eff_st: str | None = None
        if raw_st:
            eff_st = raw_st.upper()
            if eff_st not in VALID_CLOSING_STATUSES:
                raise ValidationError(f"Unsupported closing status '{eff_st}'.", error_code="INVALID_CLOSING_STATUS")

        raw_from = _clean_text(raw.get("from_date"), "from_date", max_len=20)
        raw_to = _clean_text(raw.get("to_date"), "to_date", max_len=20)
        from_dt = parse_iso_date(raw_from, "from_date") if raw_from else None
        to_dt = parse_iso_date(raw_to, "to_date") if raw_to else None
        if from_dt and to_dt and from_dt > to_dt:
            raise ValidationError("from_date must be on or before to_date.", error_code="INVALID_DATE_RANGE")

        cashier_actor_id = norm_actor if norm_role == "CASHIER" else None
        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    total = self._repo.count_closings(
                        cur,
                        school_id=norm_school,
                        cashier_actor_id=cashier_actor_id,
                        filter_cashier_id=filter_cid,
                        status=eff_st,
                        from_date=from_dt,
                        to_date=to_dt,
                    )
                    rows = self._repo.list_closings(
                        cur,
                        school_id=norm_school,
                        cashier_actor_id=cashier_actor_id,
                        filter_cashier_id=filter_cid,
                        status=eff_st,
                        from_date=from_dt,
                        to_date=to_dt,
                        limit=safe_limit,
                        offset=safe_offset,
                    )
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        items = [_serialize_closing(r) for r in rows]
        return {
            "scope": "OWN_CLOSINGS_ONLY" if norm_role == "CASHIER" else "SCHOOL_WIDE",
            "closings": items,
            "pagination": {
                "limit": safe_limit,
                "offset": safe_offset,
                "total_count": total,
                "returned_count": len(items),
                "has_more": (safe_offset + len(items)) < total,
            },
        }

    def get_closing_detail(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        closing_id: str,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = require_non_empty_str(actor_role, "actor_role", 30).upper()
        norm_closing = parse_uuid(closing_id, "closing_id")
        cashier_actor_id = norm_actor if norm_role == "CASHIER" else None

        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    row = self._repo.get_closing_by_id(
                        cur, norm_school, norm_closing, cashier_actor_id=cashier_actor_id
                    )
                    if not row:
                        raise NotFoundError("Cashier daily closing not found.", error_code="CLOSING_NOT_FOUND")
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc

        return {"closing": _serialize_closing(row)}

    def approve_cash_closing(
        self,
        *,
        school_id: str,
        actor_id: str,
        actor_role: str,
        actor_code: str,
        closing_id: str,
        payload: Any,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_role = require_non_empty_str(actor_role, "actor_role", 30).upper()
        if norm_role != "TEACHER_ADMIN":
            raise ForbiddenError("Only School Administrators may approve cashier daily closings.", error_code="INSUFFICIENT_PERMISSION")

        norm_closing = parse_uuid(closing_id, "closing_id")
        _validate_keys(payload, ALLOWED_CLOSING_APPROVE_FIELDS, "closing approval payload")
        if payload.get("confirmed") is not True:
            raise ValidationError("Approval requires 'confirmed': true.", error_code="CONFIRMATION_REQUIRED")
        raw_rem = payload.get("approval_remarks") if payload.get("approval_remarks") is not None else payload.get("remarks")
        app_remarks = _clean_text(raw_rem, "approval_remarks", max_len=500)

        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    actor_info = self._repo.get_actor_identity_info(cur, norm_school, norm_actor, norm_role)
                    if not actor_info:
                        raise ForbiddenError("Active administrator account not found.", error_code="INACTIVE_ACTOR")
                    actor_name, db_code = actor_info
                    eff_code = db_code or actor_code
                    server_now = self._repo.get_server_timestamp(cur)

                    row = self._repo.get_closing_by_id(cur, norm_school, norm_closing, for_update=True)
                    if not row:
                        raise NotFoundError("Cashier daily closing not found.", error_code="CLOSING_NOT_FOUND")
                    if row.cashier_id == norm_actor:
                        raise ForbiddenError("Self-approval of own daily closing is prohibited.", error_code="SELF_APPROVAL_FORBIDDEN")
                    if row.status == "APPROVED":
                        if row.approved_by == norm_actor and row.approval_remarks == app_remarks:
                            return {"closing": _serialize_closing(row), "idempotent_replay": True}
                        raise ConflictError(
                            f"Cashier closing {row.closing_no} is already APPROVED and immutable.",
                            error_code="CLOSING_ALREADY_APPROVED",
                        )
                    if row.difference_amount is not None and row.difference_amount != ZERO and not row.closing_remarks and not app_remarks:
                        raise ValidationError(
                            "Remarks are required before approving a closing with a cash difference.",
                            error_code="CASH_DIFFERENCE_REMARKS_REQUIRED",
                        )

                    updated = self._repo.approve_cashier_closing(
                        cur,
                        school_id=norm_school,
                        closing_id=norm_closing,
                        approved_by=norm_actor,
                        approved_at=server_now,
                        approval_remarks=app_remarks,
                    )
                    if not updated:
                        raise ConflictError("Cashier closing state changed concurrently.", error_code="CLOSING_STATE_CONFLICT")
                    reloaded = self._repo.get_closing_by_id(cur, norm_school, norm_closing)

                    self._audit.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=eff_code,
                        actor_role=norm_role,
                        action="CASHIER_CLOSING_APPROVED",
                        category="PAYMENTS",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type="CASHIER_CLOSING",
                        entity_id=norm_closing,
                        entity_code=row.closing_no,
                        details={
                            "cashier_id": row.cashier_id,
                            "business_date": row.business_date.isoformat(),
                            "confirmed_cash_collections": money_str(row.confirmed_cash_collections),
                            "actual_counted_cash": money_str(row.actual_counted_cash),
                            "difference_amount": money_str(row.difference_amount) if row.difference_amount is not None else None,
                            "actor_name": actor_name,
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )
                    return {"closing": _serialize_closing(reloaded), "idempotent_replay": False}
        except (ValidationError, ForbiddenError, NotFoundError, ConflictError):
            raise
        except psycopg2.Error as exc:
            raise sanitize_db_error(exc) from exc
