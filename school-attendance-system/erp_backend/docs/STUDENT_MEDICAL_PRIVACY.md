# IndicPro ERP Student Medical & Restricted Identifier Privacy (Step 7I)

## 1. Medical & Emergency Profile Isolation (`student_medical_profiles`)
- **Schema (`Migration 016`):** Restricted medical/PHI fields live in an isolated table `student_medical_profiles`, linked to `admission_applications` or `students` via tenant-scoped composite foreign keys `(school_id, ...)` (`ck_medical_owner_link` + `uq_medical_student` + `uq_medical_application`).
- **Single Authoritative Blood Group:** `blood_group` is stored strictly once on `students.blood_group` / `admission_applications.blood_group` (`VALID_BLOOD_GROUPS`: `A+`, `A-`, `B+`, `B-`, `AB+`, `AB-`, `O+`, `O-`, `UNKNOWN`, nullable). `student_medical_profiles` does **not** duplicate `blood_group`; `/medical-profile` endpoints read/write the parent column cleanly.
- **Dedicated Endpoints Only:**
  - `GET/PUT /api/erp/admissions/applications/<application_id>/medical-profile` (`admissions:read`/`review` + `students:medical:read`/`manage`, `ADMISSION`)
  - `GET/PUT /api/erp/students/<student_id>/medical-profile` (`students:medical:read`/`manage`, `STUDENTS`)
- **Data Minimization & PHI Isolation Guarantees:**
  - Restricted medical fields (`allergies`, `existing_medical_conditions`, `regular_medication`, `special_medical_requirements`, `disability_requirements`, `emergency_contact_*`) are **never** included in general `GET /api/erp/students`, `GET /api/erp/students/<id>`, `GET /api/erp/admissions/applications`, `TEACHER`/`CASHIER` views, or bulk CSV/XLSX import templates/error exports.
  - `erp_audit_logs` records access/mutation actions (`STUDENT_MEDICAL_ACCESSED`, `STUDENT_MEDICAL_UPDATED`, `ADMISSION_MEDICAL_ACCESSED`, `ADMISSION_MEDICAL_UPDATED`) with PHI-free metadata (`profile_present`, `fields_touched`) only.
  - Only `TEACHER_ADMIN` holds `students:medical:read` and `students:medical:manage`; `TEACHER`, `CASHIER`, `QR_STAFF`, `QR_OPERATOR`, and `SUPER_ADMIN` receive `403`.

---

## 2. Restricted Government Identifiers (`pen_number`, `apaar_id`)
- Stored as `VARCHAR(30)` on `admission_applications` and `students` to preserve leading zeros strictly (`"00123456789"`).
- Partial unique constraints per school on `students` (`uq_students_school_pen`, `uq_students_school_apaar`) prevent duplicate school-level assignment (`409 DUPLICATE_PEN_NUMBER` / `409 DUPLICATE_APAAR_ID`) and trigger full atomic rollback if conflicted during admission conversion.
- **Access Separation:**
  - Standard `TEACHER_ADMIN` detail views expose only masked previews (`pen_number_masked`, `apaar_id_masked`); general list endpoints and `TEACHER`/`CASHIER` views omit both raw and masked fields completely.
  - Full raw values require explicit `students:identifiers:read` / `students:identifiers:manage` permissions via `/api/erp/students/<id>/identifiers` (`GET`/`PATCH`) and `/api/erp/admissions/applications/<id>/identifiers` (`GET`), with audit entries excluding raw ID strings.
  - Standard CSV/XLSX bulk imports reject `pen_number` and `apaar_id` columns (`400 RESTRICTED_IMPORT_COLUMN`).
