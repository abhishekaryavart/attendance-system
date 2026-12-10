"""Private school-scoped student file & photograph storage service using Pillow & Migration 003."""

from __future__ import annotations

import hashlib
import io
import os
import re
import time
import uuid
import warnings
from pathlib import Path
from typing import Any, Callable

import psycopg2
from PIL import Image, UnidentifiedImageError

from app.database.pool import DatabaseManager, sanitize_db_error
from app.repositories.audit_repository import AuditRepository
from app.repositories.file_repository import FileRepository, FileRow
from app.utils.exceptions import NotFoundError, ValidationError
from app.utils.validators import parse_uuid

ALLOWED_STUDENT_CATEGORIES = frozenset(
    {"PHOTO", "DOCUMENT", "ID_PROOF", "BIRTH_CERT", "TC", "PREVIOUS_MARKSHEET", "ADDRESS_PROOF", "OTHER"}
)
ALLOWED_OWNER_TYPES = frozenset({"STUDENT", "ADMISSION", "GUARDIAN"})
SCHOOL_BRANDING_CATEGORIES = frozenset({"LOGO", "PRINCIPAL_SIGNATURE", "AUTHORIZED_SIGNATURE", "SCHOOL_STAMP"})
SIGNATORY_BRANDING_CATEGORIES = frozenset({"PRINCIPAL_SIGNATURE", "AUTHORIZED_SIGNATURE", "SCHOOL_STAMP"})
ALLOWED_IMAGE_FORMATS = frozenset({"JPEG", "PNG", "WEBP"})
BRANDING_IMAGE_MAX_BYTES = 2 * 1024 * 1024
BRANDING_LOGO_MAX_DIM = 1600
BRANDING_SIGNATORY_MAX_DIM = 1200
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _sanitize_filename(raw_name: str | None, fallback_ext: str) -> str:
    base = os.path.basename((raw_name or f"file.{fallback_ext}").replace("\\", "/")).strip()
    cleaned = _SAFE_NAME_RE.sub("_", base).strip("._")
    if not cleaned:
        cleaned = f"upload.{fallback_ext}"
    if "." not in cleaned:
        cleaned = f"{cleaned}.{fallback_ext}"
    return cleaned[:180]


def serialize_file_metadata(row: FileRow) -> dict[str, Any]:
    """Serialize file metadata WITHOUT exposing server filesystem paths or storage_key paths."""
    return {
        "id": row.id,
        "school_id": row.school_id,
        "owner_entity_type": row.owner_entity_type,
        "owner_entity_id": row.owner_entity_id,
        "owner_entity_code": row.owner_entity_code,
        "category": row.category,
        "original_filename": row.original_filename,
        "mime_type": row.mime_type,
        "file_size_bytes": row.file_size_bytes,
        "image_width": row.image_width,
        "image_height": row.image_height,
        "checksum_sha256": row.checksum_sha256,
        "visibility": row.visibility,
        "uploaded_by": row.uploaded_by,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "download_url": f"/api/erp/files/{row.id}/download",
    }


class FileStorageService:
    """Validated private file and photograph service backed by erp_db.files and ERP_STORAGE_ROOT."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        storage_root: str,
        photo_max_bytes: int = 5 * 1024 * 1024,
        photo_max_width: int = 800,
        photo_max_height: int = 800,
        image_max_decoded_pixels: int = 12_000_000,
        document_max_bytes: int = 10 * 1024 * 1024,
        repo: FileRepository | None = None,
        audit_repo: AuditRepository | None = None,
    ) -> None:
        self._db = db
        self._storage_root = Path(storage_root).resolve()
        self._photo_max_bytes = photo_max_bytes
        self._photo_max_width = photo_max_width
        self._photo_max_height = photo_max_height
        self._image_max_decoded_pixels = image_max_decoded_pixels
        self._document_max_bytes = document_max_bytes
        self._repo = repo or FileRepository()
        self._audit_repo = audit_repo or AuditRepository()

    def _safe_resolve(self, storage_key: str) -> Path:
        candidate = (self._storage_root / storage_key).resolve()
        if not candidate.is_relative_to(self._storage_root):
            raise ValidationError("Invalid file storage path.", error_code="INVALID_STORAGE_PATH")
        return candidate

    def _process_image_bytes(
        self,
        raw_bytes: bytes,
        *,
        max_bytes: int,
        is_photo: bool,
        max_width: int | None = None,
        max_height: int | None = None,
        preserve_transparency: bool = False,
    ) -> tuple[bytes, str, str, int, int]:
        if not raw_bytes or len(raw_bytes) > max_bytes:
            limit_mb = max(1, max_bytes // (1024 * 1024))
            raise ValidationError(
                f"Image exceeds maximum allowed size of {limit_mb} MB.",
                error_code="FILE_TOO_LARGE",
            )

        prev_max = Image.MAX_IMAGE_PIXELS
        Image.MAX_IMAGE_PIXELS = self._image_max_decoded_pixels
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(raw_bytes)) as verify_img:
                    verify_img.verify()
                with Image.open(io.BytesIO(raw_bytes)) as img:
                    fmt = (img.format or "").upper()
                    if fmt not in ALLOWED_IMAGE_FORMATS:
                        raise ValidationError(
                            "Unsupported image format. Allowed: JPEG, PNG, WEBP.",
                            error_code="UNSAFE_FILE_TYPE",
                        )
                    w, h = img.size
                    if w <= 0 or h <= 0 or (w * h) > self._image_max_decoded_pixels:
                        raise ValidationError(
                            "Image pixel dimensions exceed allowed safety limits.",
                            error_code="IMAGE_DIMENSIONS_EXCEEDED",
                        )

                    has_alpha = ("A" in (img.mode or "")) or ("transparency" in img.info)
                    target_fmt = "PNG" if (fmt == "PNG" or (preserve_transparency and has_alpha)) else "JPEG"
                    if target_fmt == "JPEG" and img.mode not in ("RGB", "L"):
                        clean = img.convert("RGB")
                    elif target_fmt == "PNG" and img.mode not in ("RGB", "RGBA", "L", "LA"):
                        clean = img.convert("RGBA" if has_alpha else "RGB")
                    else:
                        clean = img.copy()

                    cap_w = max_width if max_width is not None else (self._photo_max_width if is_photo else None)
                    cap_h = max_height if max_height is not None else (self._photo_max_height if is_photo else None)
                    if cap_w and cap_h and (clean.width > cap_w or clean.height > cap_h):
                        clean.thumbnail((cap_w, cap_h), Image.Resampling.LANCZOS)

                    out_w, out_h = clean.size
                    out_buf = io.BytesIO()
                    if target_fmt == "PNG":
                        clean.save(out_buf, format="PNG", optimize=True)
                        return out_buf.getvalue(), "image/png", "png", int(out_w), int(out_h)
                    clean.save(out_buf, format="JPEG", quality=90 if max_width else 88, optimize=True)
                    return out_buf.getvalue(), "image/jpeg", "jpg", int(out_w), int(out_h)
        except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
            raise ValidationError(
                "Image exceeds maximum decoded pixel threshold.",
                error_code="DECOMPRESSION_BOMB_REJECTED",
            ) from exc
        except (UnidentifiedImageError, OSError, ValueError) as exc:
            raise ValidationError(
                "Invalid, corrupted, or unsupported image file.",
                error_code="INVALID_IMAGE",
            ) from exc
        finally:
            Image.MAX_IMAGE_PIXELS = prev_max

    def prepare_school_branding_image(
        self,
        *,
        category: str,
        raw_bytes: bytes,
    ) -> tuple[bytes, str, str, int, int]:
        clean_cat = (category or "").strip().upper()
        if clean_cat not in SCHOOL_BRANDING_CATEGORIES:
            raise ValidationError(f"Unsupported school branding asset category '{clean_cat}'.")
        max_dim = BRANDING_LOGO_MAX_DIM if clean_cat == "LOGO" else BRANDING_SIGNATORY_MAX_DIM
        return self._process_image_bytes(
            raw_bytes,
            max_bytes=BRANDING_IMAGE_MAX_BYTES,
            is_photo=False,
            max_width=max_dim,
            max_height=max_dim,
            preserve_transparency=True,
        )

    def _validate_and_prepare_payload(self, raw_bytes: bytes, *, category: str) -> tuple[bytes, str, str, int | None, int | None]:
        if category == "PHOTO":
            return self._process_image_bytes(raw_bytes, max_bytes=self._photo_max_bytes, is_photo=True)

        if not raw_bytes or len(raw_bytes) > self._document_max_bytes:
            raise ValidationError(
                f"Document exceeds maximum allowed size of {self._document_max_bytes // (1024 * 1024)} MB.",
                error_code="FILE_TOO_LARGE",
            )

        # Reject executable / dangerous headers cleanly before touching storage
        head = raw_bytes[:16]
        if head.startswith(b"%PDF-"):
            if len(raw_bytes) < 32 or b"%%EOF" not in raw_bytes[-2048:]:
                raise ValidationError("Malformed PDF file structure.", error_code="INVALID_PDF")
            return raw_bytes, "application/pdf", "pdf", None, None

        # Allow valid raster document scans (PNG/JPEG/WEBP) via Pillow re-encoding
        if head.startswith(b"\x89PNG\r\n\x1a\n") or head.startswith(b"\xff\xd8\xff") or (head[:4] == b"RIFF" and head[8:12] == b"WEBP"):
            return self._process_image_bytes(raw_bytes, max_bytes=self._document_max_bytes, is_photo=False)

        raise ValidationError(
            "Unsupported or unsafe file type. Only valid PDF documents or JPEG/PNG/WEBP images are permitted.",
            error_code="UNSAFE_FILE_TYPE",
        )

    def _verify_owner_exists(self, cur, *, school_id: str, owner_type: str, owner_id: str) -> str | None:
        if owner_type == "STUDENT":
            cur.execute("SELECT student_code FROM students WHERE school_id = %s AND id = %s;", (school_id, owner_id))
            r = cur.fetchone()
            if not r:
                raise NotFoundError("Target student not found for this school.")
            return r[0]
        if owner_type == "ADMISSION":
            cur.execute(
                "SELECT application_no FROM admission_applications WHERE school_id = %s AND id = %s;",
                (school_id, owner_id),
            )
            r = cur.fetchone()
            if not r:
                raise NotFoundError("Target admission application not found for this school.")
            return r[0]
        if owner_type == "GUARDIAN":
            cur.execute(
                "SELECT full_name FROM guardians WHERE school_id = %s AND id = %s AND is_active = TRUE;",
                (school_id, owner_id),
            )
            r = cur.fetchone()
            if not r:
                raise NotFoundError("Target active guardian not found for this school.")
            return r[0]
        raise ValidationError("Unsupported file owner type.")

    def upload_student_file(
        self,
        *,
        school_id: str,
        owner_entity_type: str,
        owner_entity_id: str,
        category: str,
        original_filename: str | None,
        raw_bytes: bytes,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
        set_as_student_photo: bool = False,
    ) -> dict[str, Any]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_owner = parse_uuid(owner_entity_id, "owner_entity_id")
        norm_actor = parse_uuid(actor_id, "actor_id")

        clean_type = (owner_entity_type or "").strip().upper()
        if clean_type not in ALLOWED_OWNER_TYPES:
            raise ValidationError("owner_entity_type must be STUDENT, ADMISSION, or GUARDIAN.")

        clean_cat = (category or "DOCUMENT").strip().upper()
        if clean_cat not in ALLOWED_STUDENT_CATEGORIES:
            raise ValidationError(f"Unsupported file category '{clean_cat}'.")

        processed_bytes, mime_type, ext, img_w, img_h = self._validate_and_prepare_payload(raw_bytes, category=clean_cat)
        safe_orig = _sanitize_filename(original_filename, ext)
        checksum = hashlib.sha256(processed_bytes).hexdigest()
        file_id = str(uuid.uuid4())
        storage_key = f"{norm_school}/{clean_type.lower()}/{uuid.uuid4().hex}.{ext}"
        abs_path = self._safe_resolve(storage_key)

        written_on_disk = False
        superseded_storage_key: str | None = None
        try:
            with self._db.transaction() as conn:
                with conn.cursor() as cur:
                    owner_code = self._verify_owner_exists(
                        cur, school_id=norm_school, owner_type=clean_type, owner_id=norm_owner
                    )
                    if clean_type in ("STUDENT", "GUARDIAN") and (clean_cat == "PHOTO" or set_as_student_photo):
                        table = "students" if clean_type == "STUDENT" else "guardians"
                        cur.execute(
                            f"SELECT photo_file_id::text FROM {table} WHERE school_id = %s AND id = %s;",
                            (norm_school, norm_owner),
                        )
                        old_photo = cur.fetchone()
                        if old_photo and old_photo[0]:
                            old_row = self._repo.get_by_id(cur, norm_school, old_photo[0])
                            if old_row is not None and old_row.owner_entity_type == clean_type:
                                deleted_old = self._repo.soft_delete(
                                    cur, school_id=norm_school, file_id=old_photo[0], deleted_by=norm_actor
                                )
                                if deleted_old is not None:
                                    superseded_storage_key = deleted_old.storage_key

                    abs_path.parent.mkdir(parents=True, exist_ok=True)
                    abs_path.write_bytes(processed_bytes)
                    written_on_disk = True

                    created = self._repo.create(
                        cur,
                        file_id=file_id,
                        school_id=norm_school,
                        owner_entity_type=clean_type,
                        owner_entity_id=norm_owner,
                        owner_entity_code=owner_code,
                        category=clean_cat,
                        original_filename=safe_orig,
                        storage_provider="LOCAL",
                        storage_key=storage_key,
                        mime_type=mime_type,
                        file_size_bytes=len(processed_bytes),
                        checksum_sha256=checksum,
                        visibility="PRIVATE",
                        uploaded_by=norm_actor,
                        uploaded_by_role=actor_role,
                        image_width=img_w,
                        image_height=img_h,
                    )
                    if clean_type == "STUDENT" and (clean_cat == "PHOTO" or set_as_student_photo):
                        cur.execute(
                            "UPDATE students SET photo_file_id = %s WHERE school_id = %s AND id = %s;",
                            (created.id, norm_school, norm_owner),
                        )
                    elif clean_type == "GUARDIAN" and (clean_cat == "PHOTO" or set_as_student_photo):
                        cur.execute(
                            "UPDATE guardians SET photo_file_id = %s WHERE school_id = %s AND id = %s;",
                            (created.id, norm_school, norm_owner),
                        )

                    self._audit_repo.insert_erp_audit(
                        cur,
                        school_id=norm_school,
                        actor_user_id=norm_actor,
                        actor_user_code=actor_code,
                        actor_role=actor_role,
                        action="STUDENT_FILE_UPLOADED",
                        category="FILES",
                        result="SUCCESS",
                        severity="INFO",
                        entity_type=clean_type,
                        entity_id=norm_owner,
                        entity_code=owner_code,
                        details={
                            "file_id": created.id,
                            "category": clean_cat,
                            "mime_type": mime_type,
                            "file_size_bytes": created.file_size_bytes,
                            "image_width": img_w,
                            "image_height": img_h,
                            "checksum_sha256": checksum,
                        },
                        ip_address=ip_address,
                        request_id=request_id,
                    )
        except Exception as exc:
            if written_on_disk and abs_path.exists():
                try:
                    abs_path.unlink()
                except OSError:
                    pass
            if isinstance(exc, psycopg2.Error):
                raise sanitize_db_error(exc) from exc
            raise
        if superseded_storage_key:
            self.unlink_storage_key_safe(superseded_storage_key)
        return serialize_file_metadata(created)

    def write_school_branding_asset_in_cursor(
        self,
        cur,
        *,
        school_id: str,
        school_code: str,
        category: str,
        original_filename: str | None,
        processed_bytes: bytes,
        mime_type: str,
        ext: str,
        image_width: int,
        image_height: int,
        actor_id: str,
        actor_role: str,
    ) -> tuple[FileRow, Path]:
        safe_orig = _sanitize_filename(original_filename, ext)
        checksum = hashlib.sha256(processed_bytes).hexdigest()
        file_id = str(uuid.uuid4())
        storage_key = f"{school_id}/school/{uuid.uuid4().hex}.{ext}"
        abs_path = self._safe_resolve(storage_key)
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        abs_path.write_bytes(processed_bytes)
        created = self._repo.create(
            cur,
            file_id=file_id,
            school_id=school_id,
            owner_entity_type="SCHOOL",
            owner_entity_id=school_id,
            owner_entity_code=school_code,
            category=category,
            original_filename=safe_orig,
            storage_provider="LOCAL",
            storage_key=storage_key,
            mime_type=mime_type,
            file_size_bytes=len(processed_bytes),
            checksum_sha256=checksum,
            visibility="PRIVATE",
            uploaded_by=actor_id,
            uploaded_by_role=actor_role,
            image_width=image_width,
            image_height=image_height,
        )
        return created, abs_path

    def soft_delete_file_in_cursor(self, cur, *, school_id: str, file_id: str, deleted_by: str) -> FileRow | None:
        return self._repo.soft_delete(cur, school_id=school_id, file_id=file_id, deleted_by=deleted_by)

    def unlink_storage_key_safe(self, storage_key: str | None) -> None:
        if not storage_key:
            return
        try:
            abs_path = self._safe_resolve(storage_key)
            if abs_path.is_file():
                abs_path.unlink()
        except Exception:
            pass

    @staticmethod
    def safe_unlink_path(path: Path | None) -> None:
        if path is None:
            return
        try:
            if path.is_file():
                path.unlink()
        except OSError:
            pass

    def list_owner_files(
        self,
        *,
        school_id: str,
        owner_entity_type: str,
        owner_entity_id: str,
        category: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_owner = parse_uuid(owner_entity_id, "owner_entity_id")
        clean_type = (owner_entity_type or "").strip().upper()
        if clean_type not in ALLOWED_OWNER_TYPES:
            raise ValidationError("owner_entity_type must be STUDENT, ADMISSION, or GUARDIAN.")
        clean_cat = category.strip().upper() if category else None
        if clean_cat and clean_cat not in ALLOWED_STUDENT_CATEGORIES:
            raise ValidationError(f"Unsupported category filter '{clean_cat}'.")

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                self._verify_owner_exists(cur, school_id=norm_school, owner_type=clean_type, owner_id=norm_owner)
                rows = self._repo.list_by_owner(
                    cur,
                    school_id=norm_school,
                    owner_entity_type=clean_type,
                    owner_entity_id=norm_owner,
                    category=clean_cat,
                    limit=limit,
                    offset=offset,
                )
        return [serialize_file_metadata(r) for r in rows]

    def list_student_documents_with_admission(
        self,
        *,
        school_id: str,
        student_id: str,
        category: str | None = None,
        include_admission: bool = True,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_sid = parse_uuid(student_id, "student_id")
        clean_cat = category.strip().upper() if category else None
        if clean_cat and clean_cat not in ALLOWED_STUDENT_CATEGORIES:
            raise ValidationError(f"Unsupported category filter '{clean_cat}'.")

        with self._db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT admission_application_id::text FROM students WHERE school_id = %s AND id = %s;",
                    (norm_school, norm_sid),
                )
                stu_row = cur.fetchone()
                if not stu_row:
                    raise NotFoundError("Target student not found for this school.")
                adm_id = stu_row[0] if include_admission else None
                rows = self._repo.list_student_and_admission_files(
                    cur,
                    school_id=norm_school,
                    student_id=norm_sid,
                    admission_application_id=adm_id,
                    category=clean_cat,
                    limit=limit,
                    offset=offset,
                )
        return [serialize_file_metadata(r) for r in rows]

    def get_file_for_download(
        self,
        *,
        school_id: str,
        file_id: str,
        actor_id: str,
        actor_role: str,
        actor_code: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
        access_guard: Callable[[Any, FileRow], None] | None = None,
    ) -> tuple[FileRow, Path]:
        norm_school = parse_uuid(school_id, "school_id")
        norm_fid = parse_uuid(file_id, "file_id")
        norm_actor = parse_uuid(actor_id, "actor_id")

        with self._db.transaction() as conn:
            with conn.cursor() as cur:
                row = self._repo.get_by_id(cur, norm_school, norm_fid)
                if row is None:
                    raise NotFoundError("File not found for this school.")
                if access_guard is not None:
                    access_guard(cur, row)
                abs_path = self._safe_resolve(row.storage_key)
                if not abs_path.is_file():
                    raise NotFoundError("Stored file payload is unavailable.")
                audit_action = (
                    "SCHOOL_BRANDING_ASSET_ACCESSED"
                    if row.owner_entity_type == "SCHOOL"
                    else "STUDENT_FILE_ACCESSED"
                )
                audit_cat = "SCHOOL" if row.owner_entity_type == "SCHOOL" else "FILES"
                self._audit_repo.insert_erp_audit(
                    cur,
                    school_id=norm_school,
                    actor_user_id=norm_actor,
                    actor_user_code=actor_code,
                    actor_role=actor_role,
                    action=audit_action,
                    category=audit_cat,
                    result="SUCCESS",
                    severity="INFO",
                    entity_type=row.owner_entity_type,
                    entity_id=row.owner_entity_id,
                    entity_code=row.owner_entity_code,
                    details={"file_id": row.id, "category": row.category},
                    ip_address=ip_address,
                    request_id=request_id,
                )
        return row, abs_path

    def cleanup_expired_temp_uploads(self, *, max_age_seconds: int = 3600) -> int:
        """Bounded cleanup of expired scratch/temporary upload artifacts without background workers."""
        temp_dir = self._storage_root / "_tmp"
        if not temp_dir.is_dir():
            return 0
        cutoff = time.time() - max_age_seconds
        removed = 0
        for item in temp_dir.iterdir():
            if removed >= 200:
                break
            try:
                if item.is_file() and item.stat().st_mtime < cutoff:
                    item.unlink()
                    removed += 1
            except OSError:
                continue
        return removed
