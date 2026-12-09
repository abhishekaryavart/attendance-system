# Private File Storage Policy (`erp_db.files` & `ERP_STORAGE_ROOT`)

## Core Security Invariants
1. **Zero Binary Data in PostgreSQL**: Neither `files`, `students`, `school_registry`, `school_branding_settings`, nor any ERP table contains `BYTEA`/`BLOB`/base64 columns for images or PDFs. PostgreSQL stores metadata (`storage_key`, `mime_type`, `file_size_bytes`, `image_width`, `image_height`, `checksum_sha256`, `visibility = 'PRIVATE'`).
2. **Private Disk Storage**: Payloads are written exclusively inside `ERP_STORAGE_ROOT/{school_id}/{owner_type}/<uuid>.<ext>` outside any web-root/static directory and served only through authenticated endpoints with `X-Content-Type-Options: nosniff` and `Cache-Control: private, no-store`.
3. **Pillow Validation & Sanitization**:
   - Decodes and validates raster headers (`JPEG`, `PNG`, `WEBP` only) using `Image.verify()` and re-encodes via Pillow to strip EXIF/GPS/embedded metadata.
   - Enforces `ERP_IMAGE_MAX_DECODED_PIXELS` (`12,000,000`) and traps `DecompressionBombError` / `DecompressionBombWarning`.
   - Separate upload resize policies:
     - **Student/Guardian Photos (`PHOTO`)**: up to `ERP_PHOTO_MAX_BYTES` (5 MB), capped at `800x800`.
     - **School Logo (`LOGO`)**: up to 2 MB, capped at `1600x1600`, preserving PNG transparency (`RGBA`).
     - **Signatory & Stamp Assets (`PRINCIPAL_SIGNATURE`, `AUTHORIZED_SIGNATURE`, `SCHOOL_STAMP`)**: up to 2 MB, capped at `1200x1200`, preserving PNG transparency (`RGBA`).
     - **Student/Admission Documents**: valid `%PDF-...%%EOF` (up to `ERP_DOCUMENT_MAX_BYTES`, 10 MB) or validated raster images.
   - Records `image_width` and `image_height` in `erp_db.files`.
4. **Atomic Replacement & Historical Retention**:
   - Uploading a replacement student/guardian photo or an *unreferenced* school branding asset soft-deletes the superseded row in `files` within the same DB transaction and safely unlinks the superseded file from disk after commit.
   - If a superseded or deleted school branding logo is referenced by any historical invoice (`fee_invoices.branding_snapshot`), it is **retained physically on disk and kept active for historical retrieval** (`retained_for_history = true`), never deleting historical invoice assets.
5. **Cross-School & Role Enforcement on `/api/erp/files/<file_id>/download`**:
   - Enforces school tenant matching (`404` across schools) and owner-module entitlement checks BEFORE logging `SUCCESS` or streaming bytes.
   - `SCHOOL` signatory assets (`PRINCIPAL_SIGNATURE`, `AUTHORIZED_SIGNATURE`, `SCHOOL_STAMP`) require explicit `school:signatories:manage` permission (`TEACHER_ADMIN` only).
   - `CASHIER` (`billing:invoices:pdf` + `BILLING.PDF_INVOICE` + `FILES` `ERP`) may retrieve strictly active or invoice-referenced `SCHOOL` `LOGO` files only — never student/guardian photos, unrelated school files, or signatory/stamp assets (`403`).
   - `domain_scope="ANY"` is restricted inside `EntitlementService.assert_access` exclusively to `SCHOOL` and `FILES` shared settings/branding operations, preserving `SUBSCRIPTION_GRACE_READ_ONLY` and `GRACE_LOCKED` restrictions while keeping `STUDENT`, `ADMISSION`, `BILLING`, and `REPORTS` strictly gated by domain subscriptions.
6. **Lightweight Server Architecture (No Server PDF Rendering)**:
   - `fpdf2` and `fonttools` remain excluded from `requirements.txt`. Document & report PDFs/Excels are rendered on the desktop client from authoritative backend JSON payloads and private asset downloads.
