"""CSV and XLSX bulk student import service using bounded read/write-only openpyxl (Step 7E)."""

from __future__ import annotations

import csv
import hashlib
import io
import os
import re
import zipfile
from datetime import datetime, timedelta, timezone
from typing import Any

import openpyxl
import psycopg2

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.academic_session_repository import AcademicSessionRepository
from app.repositories.audit_repository import AuditRepository
from app.repositories.class_repository import ClassRepository
from app.repositories.enrollment_repository import EnrollmentRepository
from app.repositories.guardian_repository import GuardianRepository
from app.repositories.section_repository import SectionRepository
from app.repositories.student_import_repository import ImportBatchRow, StudentImportRepository
from app.repositories.student_repository import StudentRepository
from app.services.academic_helpers import parse_iso_date
from app.services.admission_service import split_student_name
from app.services.id_generator import IDGenerator
from app.services.student_profile_helpers import (
    ADDRESS_FIELD_LIMITS,
    normalize_admission_type,
    normalize_blood_group,
    parse_bool_flag,
    resolve_addresses_payload,
)
from app.utils.exceptions import ConflictError, NotFoundError, ValidationError
from app.utils.validators import parse_uuid, require_non_empty_str

TEMPLATE_COLUMNS = (
    "admission_no",
    "full_name",
    "academic_year_code",
    "class_code",
    "section_name",
    "roll_no",
    "date_of_birth",
    "gender",
    "guardian_name",
    "guardian_phone",
    "guardian_relationship",
    "guardian_email",
    "mobile",
    "email",
    "address",
    "previous_school",
    "blood_group",
    "nationality",
    "category",
    "religion",
    "identification_mark",
    "current_address_line_1",
    "current_address_line_2",
    "current_village_or_locality",
    "current_city",
    "current_district",
    "current_state",
    "current_pincode",
    "current_country",
    "same_as_current_address",
    "permanent_address_line_1",
    "permanent_address_line_2",
    "permanent_village_or_locality",
    "permanent_city",
    "permanent_district",
    "permanent_state",
    "permanent_pincode",
    "permanent_country",
    "admission_type",
    "previous_class",
    "previous_education_board",
    "previous_school_address",
    "tc_number",
    "tc_date",
    "transport_required",
    "hostel_required",
    "guardian_occupation",
    "guardian_alternate_mobile",
    "guardian_is_emergency_contact",
)

TEMPLATE_SAMPLE_ROW = [
    "ADM-2026-001",
    "Sample Student",
    "2026-27",
    "CLS-1",
    "A",
    "01",
    "2016-05-14",
    "FEMALE",
    "Parent Name",
    "9800000100",
    "MOTHER",
    "parent@example.edu",
    "",
    "",
    "12 MG Road",
    "Prior School",
    "O+",
    "Indian",
    "GENERAL",
    "",
    "",
    "12 MG Road",
    "Near Central Park",
    "Indiranagar",
    "Bengaluru",
    "Bengaluru Urban",
    "Karnataka",
    "560038",
    "India",
    "true",
    "",
    "",
    "",
    "",
    "",
    "",
    "",
    "",
    "NEW",
    "",
    "",
    "",
    "",
    "",
    "false",
    "false",
    "Engineer",
    "",
    "true",
]

FORBIDDEN_RESTRICTED_IMPORT_COLUMNS = frozenset(
    {
        "pen_number",
        "apaar_id",
        "allergies",
        "existing_medical_conditions",
        "chronic_conditions",
        "regular_medication",
        "medications",
        "special_medical_requirements",
        "disability_requirements",
        "medical_notes",
        "emergency_contact_name",
        "emergency_contact_relationship",
        "emergency_contact_number",
    }
)

MAX_XLSX_ZIP_ENTRIES = 200
MAX_XLSX_UNCOMPRESSED_BYTES = 20 * 1024 * 1024
MAX_CELL_LENGTH = 500
MAX_IMPORT_COLUMNS = 60
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _neutralize_csv_cell(val: Any) -> str:
    text = "" if val is None else str(val)
    if text and text[0] in _FORMULA_PREFIXES:
        return "'" + text
    return text


def _normalize_cell_str(val: Any, *, field_name: str) -> str:
    if val is None:
        return ""
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        if val.is_integer():
            return str(int(val))
        return str(val).strip()
    if isinstance(val, str):
        cleaned = val.strip()
        if cleaned.startswith("="):
            raise ValidationError(
                f"Formula expressions are forbidden in import column '{field_name}'.",
                error_code="FORMULA_CELL_FORBIDDEN",
            )
        if len(cleaned) > MAX_CELL_LENGTH:
            raise ValidationError(
                f"Value in '{field_name}' exceeds max length {MAX_CELL_LENGTH}.",
                error_code="CELL_TOO_LONG",
            )
        return cleaned
    if hasattr(val, "strftime"):
        return val.strftime("%Y-%m-%d")
    s = str(val).strip()
    if len(s) > MAX_CELL_LENGTH:
        raise ValidationError(f"Value in '{field_name}' exceeds max length {MAX_CELL_LENGTH}.")
    return s


def _norm_lookup_key(raw: str | None) -> str:
    return "".join(ch for ch in str(raw or "").strip().upper() if ch.isalnum())


def _trim_trailing_empty_headers(raw_headers: list[str]) -> list[str]:
    out = list(raw_headers)
    while out and not out[-1]:
        out.pop()
    return out


_WORD_TO_GRADE: dict[str, int] = {
    "ONE": 1, "TWO": 2, "THREE": 3, "FOUR": 4, "FIVE": 5,
    "SIX": 6, "SEVEN": 7, "EIGHT": 8, "NINE": 9, "TEN": 10,
    "ELEVEN": 11, "TWELVE": 12,
    "FIRST": 1, "SECOND": 2, "THIRD": 3, "FOURTH": 4, "FIFTH": 5,
    "SIXTH": 6, "SEVENTH": 7, "EIGHTH": 8, "NINTH": 9, "TENTH": 10,
    "ELEVENTH": 11, "TWELFTH": 12,
}
_ROMAN_TO_GRADE: dict[str, int] = {
    "I": 1, "II": 2, "III": 3, "IV": 4, "V": 5,
    "VI": 6, "VII": 7, "VIII": 8, "IX": 9, "X": 10,
    "XI": 11, "XII": 12,
}
_CLASS_PREFIX_RE = re.compile(r"^(?:CLASSES|CLASS|CLS|STD|STANDARD|GRADE|GR|LEVEL|YEAR|YR)[\s._:-]*")


def canonicalize_class_label(raw_label: str | None) -> str:
    """Normalize equivalent class labels (e.g. TWO, 2, II, Class 2, CLS2 -> GRADE_2; Nursery/LKG/UKG)."""
    text = str(raw_label or "").strip().upper()
    if not text:
        return ""
    compact = re.sub(r"[\s._:/-]+", "", text)
    if compact in ("PLAYGROUP", "PLAY", "PG", "PRENURSERY", "PRENUR"):
        return "PRE_PLAY"
    if compact in ("NURSERY", "NUR", "NURS"):
        return "PRE_NURSERY"
    if compact in ("LKG", "LOWERKG", "KG1", "JUNIORKG", "JRKG"):
        return "PRE_LKG"
    if compact in ("UKG", "UPPERKG", "KG2", "SENIORKG", "SRKG"):
        return "PRE_UKG"
    if compact in ("KG", "KINDERGARTEN", "PREP"):
        return "PRE_KG"

    stripped = _CLASS_PREFIX_RE.sub("", text).strip()
    stripped_compact = re.sub(r"[\s._:/-]+", "", stripped)
    if not stripped_compact:
        return f"CUSTOM_{compact}"

    # Check numeric digits (e.g. 2, 02, 2ND)
    m_num = re.fullmatch(r"0*(\d{1,2})(?:ST|ND|RD|TH)?", stripped_compact)
    if m_num:
        g = int(m_num.group(1))
        if 1 <= g <= 12:
            return f"GRADE_{g}"

    if stripped_compact in _WORD_TO_GRADE:
        return f"GRADE_{_WORD_TO_GRADE[stripped_compact]}"
    if stripped_compact in _ROMAN_TO_GRADE:
        return f"GRADE_{_ROMAN_TO_GRADE[stripped_compact]}"

    return f"CUSTOM_{compact}"


def serialize_batch(row: ImportBatchRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "school_id": row.school_id,
        "filename": row.filename,
        "total_rows": row.total_rows,
        "success_rows": row.success_rows,
        "failed_rows": row.failed_rows,
        "status": row.status,
        "error_summary": row.error_summary,
        "preview_hash": row.preview_hash,
        "preview_expires_at": row.preview_expires_at.isoformat() if row.preview_expires_at else None,
        "idempotency_key": row.idempotency_key,
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


class StudentImportService:
    """Bounded, two-phase (preview -> confirm/execute) bulk student import service."""

    def __init__(
        self,
        db: DatabaseManager,
        id_generator: IDGenerator,
        *,
        max_file_bytes: int = 5 * 1024 * 1024,
        max_rows: int = 1000,
        preview_ttl_seconds: int = 1800,
        repo: StudentImportRepository | None = None,
        student_repo: StudentRepository | None = None,
        guardian_repo: GuardianRepository | None = None,
        enrollment_repo: EnrollmentRepository | None = None,
        session_repo: AcademicSessionRepository | None = None,
        class_repo: ClassRepository | None = None,
        section_repo: SectionRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._id_gen = id_generator
        self._max_file_bytes = max_file_bytes
        self._max_rows = max_rows
        self._preview_ttl_seconds = preview_ttl_seconds
        self._repo = repo or StudentImportRepository()
        self._student_repo = student_repo or StudentRepository()
        self._guardian_repo = guardian_repo or GuardianRepository()
        self._enrollment_repo = enrollment_repo or EnrollmentRepository()
        self._session_repo = session_repo or AcademicSessionRepository()
        self._class_repo = class_repo or ClassRepository()
        self._section_repo = section_repo or SectionRepository()
        self._audit_repo = audit_repo or AuditRepository()

    def build_template(self, fmt: str = "csv") -> tuple[bytes, str, str]:
        clean = (fmt or "csv").strip().lower()
        if clean == "xlsx":
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "students_import"
            ws.append(list(TEMPLATE_COLUMNS))
            ws.append(TEMPLATE_SAMPLE_ROW)
            # Mark text-sensitive identifier/date columns with explicit '@' text format to preserve leading zeros
            text_cols = {"admission_no", "academic_year_code", "class_code", "roll_no", "date_of_birth", "guardian_phone", "mobile", "guardian_alternate_mobile", "current_pincode", "permanent_pincode", "tc_date"}
            for idx, col_name in enumerate(TEMPLATE_COLUMNS, start=1):
                if col_name in text_cols:
                    cell = ws.cell(row=2, column=idx)
                    cell.number_format = "@"
            buf = io.BytesIO()
            wb.save(buf)
            wb.close()
            return (
                buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "student_import_template.xlsx",
            )
        if clean == "csv":
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(TEMPLATE_COLUMNS)
            writer.writerow(TEMPLATE_SAMPLE_ROW)
            return buf.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8", "student_import_template.csv"
        raise ValidationError("Template format must be 'csv' or 'xlsx'.")

    def _parse_upload_rows(self, filename: str, raw_bytes: bytes) -> list[tuple[int, dict[str, str]]]:
        if not raw_bytes:
            raise ValidationError("Uploaded import file is empty.", error_code="EMPTY_FILE")
        if len(raw_bytes) > self._max_file_bytes:
            raise ValidationError(
                f"Import file exceeds limit of {self._max_file_bytes // (1024 * 1024)} MB.",
                error_code="FILE_TOO_LARGE",
            )

        ext = os.path.splitext((filename or "").strip())[1].lower()
        if ext in (".xlsm", ".xlsb", ".xltm"):
            raise ValidationError("Macro-enabled spreadsheet formats are forbidden.", error_code="UNSAFE_FILE_TYPE")

        if ext == ".csv":
            try:
                text = raw_bytes.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise ValidationError("CSV file must be valid UTF-8 text.", error_code="INVALID_CSV") from exc
            reader = csv.reader(io.StringIO(text, newline=""))
            all_rows = list(reader)
            if not all_rows:
                raise ValidationError("CSV import file contains no header row.")
            headers = _trim_trailing_empty_headers([_normalize_cell_str(h, field_name="header").lower() for h in all_rows[0]])
            if not headers:
                raise ValidationError("CSV import file contains no valid header columns.")
            if len(headers) > MAX_IMPORT_COLUMNS:
                raise ValidationError("CSV exceeds maximum supported column count.")
            forbidden = sorted(h for h in headers if h in FORBIDDEN_RESTRICTED_IMPORT_COLUMNS)
            if forbidden:
                raise ValidationError(
                    f"Restricted medical/identifier columns cannot be bulk imported: {', '.join(forbidden)}.",
                    error_code="RESTRICTED_IMPORT_COLUMN",
                )
            data_rows = all_rows[1:]
            if len(data_rows) > self._max_rows:
                raise ValidationError(
                    f"Import exceeds maximum row limit of {self._max_rows} rows.",
                    error_code="ROW_LIMIT_EXCEEDED",
                )
            parsed: list[tuple[int, dict[str, str]]] = []
            for idx, r in enumerate(data_rows, start=2):
                if not any(str(c).strip() for c in r):
                    continue
                if len(r) > len(headers) and any(str(x).strip() for x in r[len(headers):]):
                    raise ValidationError(f"Row {idx} has extra unmapped columns.")
                row_dict = {
                    headers[i]: _normalize_cell_str(r[i] if i < len(r) else "", field_name=headers[i])
                    for i in range(len(headers))
                    if headers[i]
                }
                parsed.append((idx, row_dict))
            if not parsed:
                raise ValidationError("Import file contains zero data rows.", error_code="EMPTY_IMPORT_ROWS")
            return parsed

        if ext == ".xlsx":
            # Reject ZIP / decompression bombs strictly before openpyxl opens stream
            try:
                with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
                    infos = zf.infolist()
                    if len(infos) > MAX_XLSX_ZIP_ENTRIES:
                        raise ValidationError("XLSX archive exceeds safe ZIP entry limit.", error_code="UNSAFE_XLSX")
                    total_uncomp = sum(info.file_size for info in infos)
                    if total_uncomp > MAX_XLSX_UNCOMPRESSED_BYTES:
                        raise ValidationError(
                            "XLSX uncompressed size exceeds safety threshold.", error_code="ZIP_BOMB_REJECTED"
                        )
                    for info in infos:
                        if info.filename.lower().endswith("vbaproject.bin"):
                            raise ValidationError("Macro-containing workbooks are forbidden.", error_code="UNSAFE_XLSX")
            except zipfile.BadZipFile as exc:
                raise ValidationError("Malformed or invalid XLSX file.", error_code="INVALID_XLSX") from exc

            wb = None
            try:
                wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=False)
                ws = wb.active
                rows_iter = ws.iter_rows(values_only=True)
                try:
                    header_raw = next(rows_iter)
                except StopIteration as exc:
                    raise ValidationError("XLSX sheet has no header row.") from exc
                headers = _trim_trailing_empty_headers([_normalize_cell_str(h, field_name="header").lower() for h in header_raw])
                if not headers:
                    raise ValidationError("XLSX sheet contains no valid header columns.")
                if len(headers) > MAX_IMPORT_COLUMNS:
                    raise ValidationError("XLSX exceeds maximum supported column count.")
                forbidden = sorted(h for h in headers if h in FORBIDDEN_RESTRICTED_IMPORT_COLUMNS)
                if forbidden:
                    raise ValidationError(
                        f"Restricted medical/identifier columns cannot be bulk imported: {', '.join(forbidden)}.",
                        error_code="RESTRICTED_IMPORT_COLUMN",
                    )

                parsed_x: list[tuple[int, dict[str, str]]] = []
                for idx, r in enumerate(rows_iter, start=2):
                    if len(parsed_x) >= self._max_rows:
                        raise ValidationError(
                            f"Import exceeds maximum row limit of {self._max_rows} rows.",
                            error_code="ROW_LIMIT_EXCEEDED",
                        )
                    if r is None or not any(c is not None and str(c).strip() != "" for c in r):
                        continue
                    row_dict = {
                        headers[i]: _normalize_cell_str(r[i] if i < len(r) else "", field_name=headers[i])
                        for i in range(len(headers))
                        if headers[i]
                    }
                    parsed_x.append((idx, row_dict))
                if not parsed_x:
                    raise ValidationError("XLSX sheet contains zero data rows.", error_code="EMPTY_IMPORT_ROWS")
                return parsed_x
            except ValidationError:
                raise
            except Exception as exc:
                raise ValidationError("Malformed or unreadable XLSX workbook.", error_code="INVALID_XLSX") from exc
            finally:
                if wb is not None:
                    wb.close()

        raise ValidationError("Unsupported file format. Only .csv and .xlsx are accepted.", error_code="UNSAFE_FILE_TYPE")

    def _validate_single_row(
        self,
        row_num: int,
        data: dict[str, str],
        *,
        sessions_by_code: dict[str, Any],
        sessions_by_norm: dict[str, Any],
        classes_by_code: dict[str, Any],
        classes_by_norm: dict[str, Any],
        classes_by_canonical: dict[str, Any] | None = None,
        sections_by_key: dict[tuple[str, str], Any],
        default_session: Any = None,
        default_class: Any = None,
        class_mapping: dict[str, Any] | None = None,
        session_mapping: dict[str, Any] | None = None,
        existing_adm_nos: set[str],
        seen_adm_in_file: set[str],
        existing_rolls: set[tuple[str, str, str, str]],
        seen_rolls_in_file: set[tuple[str, str, str, str]],
    ) -> tuple[dict[str, Any] | None, str | None, str | None]:
        adm_raw = (data.get("admission_no") or "").strip()
        full_name = " ".join((data.get("full_name") or "").split())
        year_raw = (data.get("academic_year_code") or "").strip()
        year_code = year_raw.upper()
        cls_raw = (data.get("class_code") or data.get("class_name") or data.get("class") or "").strip()
        cls_code = cls_raw.upper()
        sec_name = (data.get("section_name") or data.get("section_code") or "").strip()
        roll_no = (data.get("roll_no") or "").strip() or None
        dob_raw = (data.get("date_of_birth") or "").strip() or None
        gender = (data.get("gender") or "").strip().upper() or None
        g_name = " ".join((data.get("guardian_name") or "").split())
        g_phone = (data.get("guardian_phone") or "").strip()
        g_rel = ((data.get("guardian_relationship") or "GUARDIAN").strip().upper())

        if not adm_raw:
            return None, "Missing admission_no.", "VALIDATION"
        adm_norm = " ".join(adm_raw.split())
        if adm_norm.upper() in existing_adm_nos:
            return None, f"Duplicate admission_no '{adm_norm}' already exists in school.", "DUPLICATE"
        if adm_norm.upper() in seen_adm_in_file:
            return None, f"Duplicate admission_no '{adm_norm}' repeated in import file.", "DUPLICATE"
        if not full_name:
            return None, "Missing full_name.", "VALIDATION"

        ay = None
        if session_mapping and year_code and year_code in session_mapping:
            ay = session_mapping[year_code]
        elif year_code and year_code in sessions_by_code:
            ay = sessions_by_code[year_code]
        elif year_code and _norm_lookup_key(year_raw) in sessions_by_norm:
            ay = sessions_by_norm[_norm_lookup_key(year_raw)]
        elif not year_code and default_session is not None:
            ay = default_session
        if ay is None:
            return None, f"Unknown academic_year_code '{year_code}'.", "VALIDATION"
        if ay.status == "CLOSED":
            return None, f"Academic year '{ay.year_code}' is CLOSED.", "VALIDATION"

        cls = None
        if class_mapping and cls_code and cls_code in class_mapping:
            cls = class_mapping[cls_code]
        elif cls_code and cls_code in classes_by_code:
            cls = classes_by_code[cls_code]
        elif cls_code and _norm_lookup_key(cls_raw) in classes_by_norm:
            cls = classes_by_norm[_norm_lookup_key(cls_raw)]
        elif cls_code and classes_by_canonical and canonicalize_class_label(cls_raw) in classes_by_canonical:
            cls = classes_by_canonical[canonicalize_class_label(cls_raw)]
        elif not cls_code and default_class is not None:
            cls = default_class
        if cls is None:
            return None, f"Unmapped or unknown class '{cls_raw}'. Map or create this class before importing.", "VALIDATION"
        if not cls.is_active:
            return None, f"Class '{cls.class_code}' is inactive.", "VALIDATION"

        sec_id = None
        if sec_name:
            sec = sections_by_key.get((cls.id, sec_name.upper()))
            if sec is None or not sec.is_active:
                return None, f"Active section '{sec_name}' not found under class '{cls.class_code}'.", "VALIDATION"
            sec_id = sec.id

        if roll_no is not None:
            rkey = (ay.id, cls.id, sec_id or "NONE", roll_no.strip().lower())
            if rkey in existing_rolls or rkey in seen_rolls_in_file:
                return None, f"Duplicate roll_no '{roll_no}' for {cls.class_code}/{sec_name or '-'} in {ay.year_code}.", "DUPLICATE"
            seen_rolls_in_file.add(rkey)

        dob_val = None
        if dob_raw:
            try:
                dob_val = parse_iso_date(dob_raw, "date_of_birth").isoformat()
            except ValidationError:
                return None, f"Invalid date_of_birth '{dob_raw}' (expected YYYY-MM-DD).", "VALIDATION"
        if gender is not None and gender not in ("MALE", "FEMALE", "OTHER"):
            return None, f"Invalid gender '{gender}'.", "VALIDATION"
        if not g_name or not g_phone:
            return None, "guardian_name and guardian_phone are required.", "VALIDATION"
        if g_rel not in ("FATHER", "MOTHER", "GUARDIAN", "OTHER"):
            return None, f"Invalid guardian_relationship '{g_rel}'.", "VALIDATION"

        try:
            blood_group = normalize_blood_group(data.get("blood_group"))
            admission_type = normalize_admission_type(data.get("admission_type"), default="NEW")
            tc_date_raw = (data.get("tc_date") or "").strip() or None
            tc_date_val = parse_iso_date(tc_date_raw, "tc_date").isoformat() if tc_date_raw else None
            transport_req = parse_bool_flag(data.get("transport_required"), "transport_required", default=False)
            hostel_req = parse_bool_flag(data.get("hostel_required"), "hostel_required", default=False)
            g_is_emerg = parse_bool_flag(
                data.get("guardian_is_emergency_contact"), "guardian_is_emergency_contact", default=False
            )

            addr_payload: dict[str, Any] = {}
            if (data.get("address") or "").strip():
                addr_payload["address"] = (data.get("address") or "").strip()
            cur_sub: dict[str, Any] = {}
            perm_sub: dict[str, Any] = {}
            for k in ADDRESS_FIELD_LIMITS:
                cv = (data.get(f"current_{k}") or "").strip()
                if cv:
                    cur_sub[k] = cv
                pv = (data.get(f"permanent_{k}") or "").strip()
                if pv:
                    perm_sub[k] = pv
            if cur_sub:
                addr_payload["current_address"] = cur_sub
            if perm_sub:
                addr_payload["permanent_address"] = perm_sub
            if (data.get("same_as_current_address") or "").strip():
                addr_payload["same_as_current_address"] = data.get("same_as_current_address")
            cur_addr, perm_addr, same_flag, flat_addr = resolve_addresses_payload(addr_payload)
        except ValidationError as exc:
            return None, exc.message, "VALIDATION"

        seen_adm_in_file.add(adm_norm.upper())
        return {
            "row_number": row_num,
            "admission_no": adm_norm,
            "full_name": full_name,
            "academic_year_id": ay.id,
            "academic_year_code": ay.year_code,
            "class_id": cls.id,
            "class_code": cls.class_code,
            "section_id": sec_id,
            "section_name": sec_name or None,
            "roll_no": roll_no,
            "date_of_birth": dob_val,
            "gender": gender,
            "blood_group": blood_group,
            "nationality": (data.get("nationality") or "").strip()[:80] or None,
            "category": (data.get("category") or "").strip()[:40] or None,
            "religion": (data.get("religion") or "").strip()[:60] or None,
            "identification_mark": (data.get("identification_mark") or "").strip()[:200] or None,
            "guardian_name": g_name,
            "guardian_phone": g_phone,
            "guardian_relationship": g_rel,
            "guardian_email": (data.get("guardian_email") or "").strip() or None,
            "guardian_occupation": (data.get("guardian_occupation") or "").strip()[:100] or None,
            "guardian_alternate_mobile": (data.get("guardian_alternate_mobile") or "").strip()[:20] or None,
            "guardian_is_emergency_contact": g_is_emerg,
            "mobile": (data.get("mobile") or "").strip() or None,
            "email": (data.get("email") or "").strip() or None,
            "address": flat_addr,
            "current_address": cur_addr,
            "permanent_address": perm_addr,
            "same_as_current_address": same_flag,
            "previous_school": (data.get("previous_school") or "").strip() or None,
            "previous_school_address": (data.get("previous_school_address") or "").strip()[:255] or None,
            "previous_class": (data.get("previous_class") or "").strip()[:60] or None,
            "previous_education_board": (data.get("previous_education_board") or "").strip()[:100] or None,
            "tc_number": (data.get("tc_number") or "").strip()[:60] or None,
            "tc_date": tc_date_val,
            "admission_type": admission_type,
            "transport_required": transport_req,
            "hostel_required": hostel_req,
        }, None, None

    def preview_import(
        self,
        *,
        school_id: str,
        filename: str,
        raw_bytes: bytes,
        default_academic_year_id: str | None = None,
        default_class_id: str | None = None,
        class_mapping: dict[str, str] | None = None,
        session_mapping: dict[str, str] | None = None,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Parse and validate import without creating any student/guardian/enrollment rows."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        norm_def_ay = parse_uuid(default_academic_year_id, "default_academic_year_id") if default_academic_year_id else None
        norm_def_cls = parse_uuid(default_class_id, "default_class_id") if default_class_id else None
        parsed_rows = self._parse_upload_rows(filename, raw_bytes)
        file_sha = hashlib.sha256(raw_bytes).hexdigest()

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                all_sessions = self._session_repo.list_by_school(cur, norm_school, limit=100, offset=0)
                sessions = {s.year_code.upper(): s for s in all_sessions}
                sessions_by_id = {s.id: s for s in all_sessions}
                # Unambiguous normalized session-name lookup
                sess_name_hits: dict[str, list[Any]] = {}
                for s in all_sessions:
                    sess_name_hits.setdefault(_norm_lookup_key(getattr(s, "name", "") or s.year_code), []).append(s)
                sessions_by_norm = {k: v[0] for k, v in sess_name_hits.items() if k and len(v) == 1}

                all_classes = self._class_repo.list_all_for_school(cur, norm_school)
                classes = {c.class_code.upper(): c for c in all_classes}
                classes_by_id = {c.id: c for c in all_classes}
                cls_name_hits: dict[str, list[Any]] = {}
                cls_canon_hits: dict[str, list[Any]] = {}
                for c in all_classes:
                    if not c.is_active:
                        continue
                    cls_name_hits.setdefault(_norm_lookup_key(c.name), []).append(c)
                    for cand_lbl in (c.class_code, c.name):
                        ck = canonicalize_class_label(cand_lbl)
                        if ck and not any(x.id == c.id for x in cls_canon_hits.get(ck, [])):
                            cls_canon_hits.setdefault(ck, []).append(c)
                classes_by_norm = {k: v[0] for k, v in cls_name_hits.items() if k and len(v) == 1}
                classes_by_canonical = {k: v[0] for k, v in cls_canon_hits.items() if k and len(v) == 1}

                default_session = None
                if norm_def_ay:
                    default_session = sessions_by_id.get(norm_def_ay)
                    if default_session is None:
                        raise ValidationError("Selected default academic session not found for this school.")
                    if default_session.status == "CLOSED":
                        raise ValidationError("Selected default academic session is CLOSED.")

                default_class = None
                if norm_def_cls:
                    default_class = classes_by_id.get(norm_def_cls)
                    if default_class is None or not default_class.is_active:
                        raise ValidationError("Selected default class is inactive or not found for this school.")

                resolved_cls_map: dict[str, Any] = {}
                if isinstance(class_mapping, dict):
                    for src_code, target_cid in class_mapping.items():
                        src_u = str(src_code or "").strip().upper()
                        tgt_obj = classes_by_id.get(str(target_cid or "").strip())
                        if src_u and tgt_obj and tgt_obj.is_active:
                            resolved_cls_map[src_u] = tgt_obj

                resolved_sess_map: dict[str, Any] = {}
                if isinstance(session_mapping, dict):
                    for src_code, target_sid in session_mapping.items():
                        src_u = str(src_code or "").strip().upper()
                        tgt_obj = sessions_by_id.get(str(target_sid or "").strip())
                        if src_u and tgt_obj and tgt_obj.status != "CLOSED":
                            resolved_sess_map[src_u] = tgt_obj

                secs = self._section_repo.list_by_school(cur, norm_school, limit=500, offset=0)
                sections_by_key = {(s.class_id, s.name.upper()): s for s in secs}

                cur.execute(
                    "SELECT UPPER(BTRIM(admission_no)) FROM students WHERE school_id = %s AND admission_no IS NOT NULL;",
                    (norm_school,),
                )
                existing_adm_nos = {r[0] for r in cur.fetchall()}

                cur.execute(
                    """
                    SELECT academic_year_id::text, class_id::text, COALESCE(section_id::text, 'NONE'), LOWER(BTRIM(roll_no))
                    FROM student_enrollments
                    WHERE school_id = %s AND roll_no IS NOT NULL;
                    """,
                    (norm_school,),
                )
                existing_rolls = {(r[0], r[1], r[2], r[3]) for r in cur.fetchall()}

                seen_adm: set[str] = set()
                seen_rolls: set[tuple[str, str, str, str]] = set()
                db_rows_payload: list[tuple[int, dict[str, Any], str, str | None]] = []
                errors: list[dict[str, Any]] = []
                valid_count = 0
                invalid_count = 0
                duplicate_count = 0

                source_class_counts: dict[str, int] = {}
                for r_num, r_data in parsed_rows:
                    raw_c = (r_data.get("class_code") or r_data.get("class_name") or r_data.get("class") or "").strip()
                    source_class_counts[raw_c] = source_class_counts.get(raw_c, 0) + 1
                    cleaned, err, err_kind = self._validate_single_row(
                        r_num,
                        r_data,
                        sessions_by_code=sessions,
                        sessions_by_norm=sessions_by_norm,
                        classes_by_code=classes,
                        classes_by_norm=classes_by_norm,
                        classes_by_canonical=classes_by_canonical,
                        sections_by_key=sections_by_key,
                        default_session=default_session,
                        default_class=default_class,
                        class_mapping=resolved_cls_map,
                        session_mapping=resolved_sess_map,
                        existing_adm_nos=existing_adm_nos,
                        seen_adm_in_file=seen_adm,
                        existing_rolls=existing_rolls,
                        seen_rolls_in_file=seen_rolls,
                    )
                    if err:
                        kind = err_kind or "VALIDATION"
                        if kind == "DUPLICATE":
                            duplicate_count += 1
                        else:
                            invalid_count += 1
                        errors.append(
                            {
                                "row_number": r_num,
                                "error": err,
                                "error_type": kind,
                                "admission_no": (r_data.get("admission_no") or "").strip(),
                                "full_name": (r_data.get("full_name") or "").strip(),
                            }
                        )
                        db_rows_payload.append((r_num, r_data, "FAILED", err))
                    else:
                        valid_count += 1
                        db_rows_payload.append((r_num, cleaned, "PENDING", None))

                expires_at = datetime.now(timezone.utc) + timedelta(seconds=self._preview_ttl_seconds)
                map_sig = f"{norm_def_ay or ''}:{norm_def_cls or ''}:{sorted(resolved_cls_map.keys())}"
                preview_hash = hashlib.sha256(
                    f"{norm_school}:{file_sha}:{len(parsed_rows)}:{valid_count}:{map_sig}".encode("utf-8")
                ).hexdigest()
                batch = self._repo.create_batch(
                    cur,
                    school_id=norm_school,
                    filename=os.path.basename(filename or "import.csv")[:255],
                    total_rows=len(parsed_rows),
                    failed_rows=len(errors),
                    error_summary=errors[:200],
                    uploaded_by=norm_actor,
                    preview_hash=preview_hash,
                    preview_expires_at=expires_at,
                )
                self._repo.insert_rows_bulk(cur, school_id=norm_school, batch_id=batch.id, rows=db_rows_payload)
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=norm_school,
                    actor_user_id=norm_actor,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action="STUDENT_IMPORT_PREVIEWED",
                    category="STUDENTS",
                    result="SUCCESS",
                    severity="INFO",
                    entity_type="IMPORT_BATCH",
                    entity_id=batch.id,
                    entity_code=batch.filename,
                    details={
                        "total_rows": batch.total_rows,
                        "valid_rows": valid_count,
                        "invalid_rows": invalid_count,
                        "duplicate_rows": duplicate_count,
                        "failed_rows": len(errors),
                    },
                    ip_address=ip_address,
                    request_id=request_id,
                )
        class_mapping_analysis = []
        for src_label, cnt in source_class_counts.items():
            src_u = src_label.upper()
            canon = canonicalize_class_label(src_label)
            matched_cls = None
            status = "MISSING"
            if src_u and src_u in resolved_cls_map:
                matched_cls = resolved_cls_map[src_u]
                status = "MAPPED"
            elif src_u and src_u in classes:
                matched_cls = classes[src_u]
                status = "MATCHED" if matched_cls.is_active else "INACTIVE"
            elif src_u and _norm_lookup_key(src_label) in classes_by_norm:
                matched_cls = classes_by_norm[_norm_lookup_key(src_label)]
                status = "MATCHED"
            elif src_u and canon in classes_by_canonical:
                matched_cls = classes_by_canonical[canon]
                status = "MATCHED"
            elif src_u and len(cls_canon_hits.get(canon, [])) > 1:
                status = "AMBIGUOUS"
            elif not src_u:
                if default_class is not None:
                    matched_cls = default_class
                    status = "MAPPED"
                else:
                    status = "BLANK"
            class_mapping_analysis.append(
                {
                    "source_class": src_label,
                    "student_count": cnt,
                    "canonical_key": canon,
                    "status": status,
                    "target_class_id": matched_cls.id if matched_cls else None,
                    "target_class_code": matched_cls.class_code if matched_cls else None,
                    "target_class_name": matched_cls.name if matched_cls else None,
                }
            )

        return {
            "batch": serialize_batch(batch),
            "total_rows": batch.total_rows,
            "valid_rows": valid_count,
            "invalid_rows": invalid_count,
            "duplicate_rows": duplicate_count,
            "failed_rows": len(errors),
            "preview_hash": preview_hash,
            "class_mapping_analysis": class_mapping_analysis,
            "row_errors": errors[:500],
            "guardian_linking_preview": [
                {
                    "row_number": p["row_number"],
                    "admission_no": p["admission_no"],
                    "student": p["full_name"],
                    "class_code": p["class_code"],
                    "section_name": p.get("section_name"),
                    "academic_year_code": p["academic_year_code"],
                    "guardian": p["guardian_name"],
                    "phone": p["guardian_phone"],
                }
                for _, p, st, _ in db_rows_payload
                if st == "PENDING"
            ][:100],
        }

    def execute_import(
        self,
        *,
        school_id: str,
        batch_id: str,
        preview_hash: str,
        idempotency_key: str | None = None,
        allow_partial: bool = False,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Confirm and execute previewed batch with stale-preview, expiry, and idempotency guards."""
        norm_school = parse_uuid(school_id, "school_id")
        norm_bid = parse_uuid(batch_id, "batch_id")
        norm_actor = parse_uuid(actor_id, "actor_id")
        clean_hash = require_non_empty_str(preview_hash, "preview_hash", 64)
        clean_idem = require_non_empty_str(idempotency_key, "idempotency_key", 80) if idempotency_key else None

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                if clean_idem:
                    prior = self._repo.get_batch_by_idempotency_key(cur, norm_school, clean_idem)
                    if prior is not None:
                        if prior.id == norm_bid and prior.preview_hash == clean_hash:
                            return {"idempotent_replay": True, "batch": serialize_batch(prior)}
                        raise ConflictError(
                            "Idempotency key has already been used for a different import payload.",
                            error_code="IDEMPOTENCY_CONFLICT",
                        )

                batch = self._repo.get_batch(cur, norm_school, norm_bid, for_update=True)
                if batch is None:
                    raise NotFoundError("Import batch not found for this school.")
                if batch.status != "PENDING":
                    raise ConflictError(
                        f"Import batch '{batch.id}' was already executed (status: {batch.status}).",
                        error_code="BATCH_ALREADY_EXECUTED",
                    )
                if batch.preview_hash != clean_hash:
                    raise ConflictError("Import preview hash mismatch (stale or altered preview).", error_code="STALE_IMPORT_PREVIEW")
                if batch.preview_expires_at and batch.preview_expires_at < datetime.now(timezone.utc):
                    raise ConflictError("Import preview has expired; upload and preview again.", error_code="EXPIRED_IMPORT_PREVIEW")

                items = self._repo.list_batch_rows(cur, norm_school, norm_bid)
                if not items:
                    raise ConflictError(
                        "Import batch contains zero rows and cannot be executed.",
                        error_code="EMPTY_IMPORT_BATCH",
                    )
                if not any(it.status == "PENDING" for it in items):
                    raise ConflictError(
                        "Import batch contains zero valid rows to import.",
                        error_code="NO_VALID_IMPORT_ROWS",
                    )
                if not allow_partial and any(it.status == "FAILED" for it in items):
                    raise ConflictError(
                        "Import contains validation errors and partial import was not confirmed.",
                        error_code="IMPORT_VALIDATION_ERRORS",
                    )

                cur.execute("SELECT is_test FROM school_registry WHERE id = %s;", (norm_school,))
                is_test_school = bool((cur.fetchone() or [False])[0])

                success_cnt = 0
                fail_cnt = 0
                exec_errors: list[dict[str, Any]] = []

                for it in items:
                    if it.status != "PENDING":
                        fail_cnt += 1
                        exec_errors.append({"row_number": it.row_number, "error": it.error_message or "Pre-validation failed"})
                        continue
                    p = it.raw_payload
                    sp_name = f"imp_row_{it.row_number}"
                    cur.execute(f"SAVEPOINT {sp_name};")
                    try:
                        # Revalidate capacity & active state live at execution time
                        ay = self._session_repo.get_by_id(cur, norm_school, p["academic_year_id"])
                        if ay is None or ay.status == "CLOSED":
                            raise ValueError("Target academic session is unavailable or closed.")
                        if p.get("section_id"):
                            sec = self._section_repo.get_by_id(cur, norm_school, p["section_id"])
                            if sec is None or not sec.is_active:
                                raise ValueError("Target section is inactive or missing.")
                            self._enrollment_repo.lock_section_allocation(
                                cur, school_id=norm_school, academic_year_id=ay.id, class_id=p["class_id"], section_id=sec.id
                            )
                            if sec.capacity is not None:
                                cnt = self._enrollment_repo.count_active_in_section(
                                    cur, school_id=norm_school, academic_year_id=ay.id, section_id=sec.id
                                )
                                if cnt >= sec.capacity:
                                    raise ValueError(f"Section '{sec.name}' capacity ({sec.capacity}) exceeded.")

                        gen_id = self._id_gen.next_id(cur, norm_school, "STUDENT", require_active_school=True)
                        fn, mn, ln, full_n = split_student_name(p["full_name"])
                        cur_addr = p.get("current_address") or {}
                        perm_addr = p.get("permanent_address") or {}
                        stu = self._student_repo.create(
                            cur,
                            school_id=norm_school,
                            student_code=gen_id.business_id,
                            admission_no=p["admission_no"],
                            admission_application_id=None,
                            first_name=fn,
                            middle_name=mn,
                            last_name=ln,
                            full_name=full_n,
                            date_of_birth=parse_iso_date(p["date_of_birth"], "date_of_birth") if p.get("date_of_birth") else None,
                            gender=p.get("gender"),
                            blood_group=p.get("blood_group"),
                            nationality=p.get("nationality"),
                            category=p.get("category"),
                            religion=p.get("religion"),
                            identification_mark=p.get("identification_mark"),
                            mobile=p.get("mobile"),
                            email=p.get("email"),
                            previous_school=p.get("previous_school"),
                            previous_school_address=p.get("previous_school_address"),
                            previous_class=p.get("previous_class"),
                            previous_education_board=p.get("previous_education_board"),
                            tc_number=p.get("tc_number"),
                            tc_date=parse_iso_date(p["tc_date"], "tc_date") if p.get("tc_date") else None,
                            admission_type=p.get("admission_type") or "NEW",
                            transport_required=bool(p.get("transport_required", False)),
                            hostel_required=bool(p.get("hostel_required", False)),
                            address=p.get("address"),
                            city=cur_addr.get("city"),
                            state=cur_addr.get("state"),
                            pincode=cur_addr.get("pincode"),
                            current_address=cur_addr or None,
                            permanent_address=perm_addr or None,
                            same_as_current_address=bool(p.get("same_as_current_address", False)),
                            is_test=is_test_school,
                        )
                        g = self._guardian_repo.create(
                            cur,
                            school_id=norm_school,
                            full_name=p["guardian_name"],
                            mobile=p["guardian_phone"],
                            alternate_mobile=p.get("guardian_alternate_mobile"),
                            email=p.get("guardian_email"),
                            occupation=p.get("guardian_occupation"),
                            address=p.get("address"),
                        )
                        self._guardian_repo.link_student(
                            cur,
                            school_id=norm_school,
                            student_id=stu.id,
                            guardian_id=g.id,
                            relationship=p.get("guardian_relationship") or "GUARDIAN",
                            is_primary_contact=True,
                            is_fee_payer=True,
                            is_emergency_contact=bool(p.get("guardian_is_emergency_contact", False)),
                        )
                        self._enrollment_repo.create(
                            cur,
                            school_id=norm_school,
                            student_id=stu.id,
                            academic_year_id=p["academic_year_id"],
                            class_id=p["class_id"],
                            section_id=p.get("section_id"),
                            roll_no=p.get("roll_no"),
                            enrollment_status="ACTIVE",
                        )
                        cur.execute(f"RELEASE SAVEPOINT {sp_name};")
                        self._repo.mark_row_result(
                            cur, school_id=norm_school, row_id=it.id, status="IMPORTED", created_student_id=stu.id
                        )
                        success_cnt += 1
                    except Exception as row_exc:
                        cur.execute(f"ROLLBACK TO SAVEPOINT {sp_name};")
                        cur.execute(f"RELEASE SAVEPOINT {sp_name};")
                        err_msg = str(row_exc).splitlines()[0][:240]
                        if not allow_partial:
                            raise ConflictError(
                                f"Import aborted on row {it.row_number}: {err_msg}",
                                error_code="IMPORT_ROW_FAILED",
                            ) from row_exc
                        self._repo.mark_row_result(
                            cur, school_id=norm_school, row_id=it.id, status="FAILED", error_message=err_msg
                        )
                        fail_cnt += 1
                        exec_errors.append({"row_number": it.row_number, "error": err_msg})

                if success_cnt == 0 and fail_cnt > 0:
                    final_status = "FAILED"
                elif fail_cnt > 0:
                    final_status = "PARTIAL"
                else:
                    final_status = "COMPLETED"

                done_batch = self._repo.complete_batch(
                    cur,
                    school_id=norm_school,
                    batch_id=norm_bid,
                    success_rows=success_cnt,
                    failed_rows=fail_cnt,
                    status=final_status,
                    error_summary=exec_errors[:200],
                    idempotency_key=clean_idem,
                )
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=norm_school,
                    actor_user_id=norm_actor,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action="STUDENT_IMPORT_EXECUTED",
                    category="STUDENTS",
                    result="SUCCESS",
                    severity="INFO",
                    entity_type="IMPORT_BATCH",
                    entity_id=done_batch.id,
                    entity_code=done_batch.filename,
                    details={
                        "status": final_status,
                        "success_rows": success_cnt,
                        "failed_rows": fail_cnt,
                        "idempotency_key": clean_idem,
                    },
                    ip_address=ip_address,
                    request_id=request_id,
                )
        return {"idempotent_replay": False, "batch": serialize_batch(done_batch)}

    def get_batch_summary(self, *, school_id: str, batch_id: str) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_bid = parse_uuid(batch_id, "batch_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                b = self._repo.get_batch(cur, norm_school, norm_bid)
                if b is None:
                    raise NotFoundError("Import batch not found for this school.")
                rows = self._repo.list_batch_rows(cur, norm_school, norm_bid)
        return {
            "batch": serialize_batch(b),
            "rows": [
                {
                    "row_number": r.row_number,
                    "status": r.status,
                    "created_student_id": r.created_student_id,
                    "error_message": r.error_message,
                }
                for r in rows
            ],
        }

    def export_error_report_csv(self, *, school_id: str, batch_id: str) -> tuple[bytes, str]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_bid = parse_uuid(batch_id, "batch_id")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                b = self._repo.get_batch(cur, norm_school, norm_bid)
                if b is None:
                    raise NotFoundError("Import batch not found for this school.")
                rows = self._repo.list_batch_rows(cur, norm_school, norm_bid)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["row_number", "status", "admission_no", "full_name", "error_message"])
        for r in rows:
            if r.status == "FAILED":
                writer.writerow(
                    [
                        r.row_number,
                        _neutralize_csv_cell(r.status),
                        _neutralize_csv_cell(r.raw_payload.get("admission_no")),
                        _neutralize_csv_cell(r.raw_payload.get("full_name")),
                        _neutralize_csv_cell(r.error_message),
                    ]
                )
        return buf.getvalue().encode("utf-8"), f"import_errors_{batch_id[:8]}.csv"
