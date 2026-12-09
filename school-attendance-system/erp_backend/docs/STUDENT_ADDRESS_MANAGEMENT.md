# IndicPro ERP Student Address Management (Step 7I)

## Dual Independent Address Architecture
Implemented in **Migration 016** (`erp_database/migrations/016_comprehensive_student_profile.sql`) and [student_profile_helpers.py](file:///e:/school%20attendance%20app/school-attendance-system/erp_backend/app/services/student_profile_helpers.py):

- **Tables Covered:** Both `admission_applications` and `students` store two distinct, structured address blocks:
  1. **Current Residential Address (`current_address`):**
     - `address_line_1` (`students.current_address_line_1` / `admission_applications.current_address_line_1`, max 200)
     - `address_line_2` (`current_address_line_2`, max 200)
     - `village_or_locality` (`current_village_or_locality`, max 120)
     - `city` (`students.city` / `admission_applications.current_city`, max 100)
     - `district` (`current_district`, max 100)
     - `state` (`students.state` / `admission_applications.current_state`, max 100)
     - `pincode` (`students.pincode` / `admission_applications.current_pincode`, expanded to `VARCHAR(20)`)
     - `country` (`current_country`, max 80)
  2. **Permanent Home Address (`permanent_address`):**
     - `address_line_1` (`permanent_address_line_1`), `address_line_2` (`permanent_address_line_2`), `village_or_locality` (`permanent_village_or_locality`), `city` (`permanent_city`), `district` (`permanent_district`), `state` (`permanent_state`), `pincode` (`permanent_pincode`), `country` (`permanent_country`).

## Write-Time Copy Behavior (`same_as_current_address`)
- Setting `same_as_current_address: true` in a create/update payload copies the resolved `current_address` fields into `permanent_address` **at write time**.
- Subsequent updates where `current_address` changes without re-specifying `same_as_current_address: true` leave `permanent_address` strictly intact so hostel/temporary relocations never overwrite permanent records.

## Legacy Compatibility & Non-Destructive Backfill
- Existing top-level flat fields (`address`, `city`, `state`, `pincode`) remain accepted on write and mapped to `students.address` / `students.city` / `students.state` / `students.pincode` and `current_address.address_line_1`.
- Migration `016` non-destructively seeded `current_address_line_1` from existing non-null `address` values without fabricating `district`, `country`, `village_or_locality`, or `permanent_*` columns.
- Cross-school reads or updates return `404` / `403`.
