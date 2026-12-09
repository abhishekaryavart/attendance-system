# IndicPro ERP Bulk Student Import (`CSV` / `XLSX`)

## Two-Phase Preview & Confirm Architecture
Implemented in [student_import_service.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/student_import_service.py) using `student_import_batches` and `student_import_rows`:

1. **Templates:** `GET /api/erp/students/import/template?format=csv|xlsx` returns 49 standardized headers (`admission_no`, `full_name`, `academic_year_code`, `class_code`, `section_name`, `roll_no`, `date_of_birth`, `gender`, `guardian_name`, `guardian_phone`, `guardian_relationship`, `guardian_email`, `mobile`, `email`, `address`, `previous_school`, plus optional Step 7I non-sensitive personal, dual-address, TC, transport/hostel, and guardian fields). Legacy 16-column CSV/XLSX files remain 100% backward compatible. Restricted medical/government ID columns (`pen_number`, `apaar_id`, `allergies`, `existing_medical_conditions`, `regular_medication`, `special_medical_requirements`, `disability_requirements`, `emergency_contact_*`) are rejected (`400 RESTRICTED_IMPORT_COLUMN`).
2. **Phase 1 — Preview (`POST /api/erp/students/import/preview` -> `201`):**
   - Validates size (`<= 5 MB`), row cap (`<= 1,000`), column count (`<= 60`), and XLSX archive safety (`<= 200` ZIP entries, `<= 20 MB` decompressed payload).
   - Rejects leading formula characters (`=`) during ingestion (`400 FORMULA_CELL_FORBIDDEN`).
   - Validates referenced academic sessions, classes, sections (`section_name`), case-insensitive trimmed `roll_no` collisions (`LOWER(BTRIM(roll_no))`), blood group / admission type enums, dates, booleans, and existing admission numbers against the school's live database state.
   - Persists batch metadata with `preview_hash` and expiry window (`ERP_IMPORT_PREVIEW_TTL_SECONDS`, default `1800s`).
3. **Phase 2 — Execute (`POST /api/erp/students/import/execute`):**
   - Requires matching `(batch_id, preview_hash)` (`409` on mismatch, expiry, or already-executed batch).
   - Enforces unique `idempotency_key` semantics (`Migration 015`).
   - Supports atomic full-batch rejection when errors exist (`allow_partial=false`) or explicit `allow_partial=true` commit of valid rows only.
   - Reuses existing matching guardian records only when explicitly unique or creates new guardians cleanly, generating permanent `STUDENT` IDs and session enrollments inside one transaction.
4. **Error Export:** `GET /api/erp/students/import/<batch_id>/errors` streams downloadable CSV with formula-injection neutralization (prefixing `'`, before `=`, `+`, `-`, `@`, `\t`, `\r`) and `X-Content-Type-Options: nosniff`.
