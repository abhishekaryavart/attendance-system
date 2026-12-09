# Centralized `IDGenerator` Service Guide

`IDGenerator` (`erp_backend/app/services/id_generator.py`) is an **internal-only** backend service that generates atomic, school-scoped, non-reusable business identifiers for all new ERP entities.

---

## Source-of-Truth Database Tables

1. **`id_entity_types`** — Defines active `entity_type`, `default_prefix_code`, and minimum `default_pad_length` (never duplicated in Python).
2. **`school_registry`** — Resolves trusted `school_code` from `school_id` and blocks `DEACTIVATED` / `REJECTED` schools.
3. **`id_counters`** — Stores `(school_id, entity_type)` atomic `last_serial` state incremented via:
   ```sql
   INSERT INTO id_counters (school_id, entity_type, prefix, pad_length, last_serial)
   VALUES (%s, %s, %s, %s, 1)
   ON CONFLICT (school_id, entity_type)
   DO UPDATE SET last_serial = id_counters.last_serial + 1
   RETURNING prefix, pad_length, last_serial;
   ```

---

## Supported Entity Types (12)

| Entity Type | Prefix Code | Minimum Digits | Example (`DSVV-1009`) |
| :--- | :---: | :---: | :--- |
| `STUDENT` | `S` | 4 | `DSVV-1009-S-0001` |
| `CASHIER` | `C` | 3 | `DSVV-1009-C-001` |
| `INVOICE` | `INV` | 6 | `DSVV-1009-INV-000001` |
| `PAYMENT` | `PAY` | 6 | `DSVV-1009-PAY-000001` |
| `RECEIPT` | `RCP` | 6 | `DSVV-1009-RCP-000001` |
| `ADMIT_CARD` | `ADM` | 6 | `DSVV-1009-ADM-000001` |
| `REFUND` | `REF` | 6 | `DSVV-1009-REF-000001` |
| `ADJUSTMENT` | `ADJ` | 6 | `DSVV-1009-ADJ-000001` |
| `APPLICATION` | `APP` | 6 | `DSVV-1009-APP-000001` |
| `EXAM` | `EXM` | 4 | `DSVV-1009-EXM-0001` |
| `VEHICLE` | `VEH` | 3 | `DSVV-1009-VEH-001` |
| `ROUTE` | `RTE` | 3 | `DSVV-1009-RTE-001` |

Legacy attendance entities (`SCHOOL`, `TEACHER`, `QR_STAFF`, `ADMIN_USER`) are explicitly rejected.

---

## Guarantees & Safety Rules

- **Caller Transaction Participation:** Use `id_generator.next_id(cur, school_id, entity_type)` inside `with db.transaction() as conn:` so the counter increment commits or rolls back atomically with the business record.
- **No Truncation / Overflow Protection:** Serials exceeding `pad_length` expand naturally (e.g., `10000` -> `DSVV-1009-S-10000`). If the formatted string exceeds `VARCHAR(40)`, `IDOverflowError` is raised safely.
- **No Monthly/Yearly Reset:** Counters are strictly monotonic per `(school_id, entity_type)`.
- **No Public API:** `IDGenerator` is never exposed over HTTP.

---

## Usage Examples

### Participating in a Caller Transaction (Recommended)

```python
id_gen = current_app.extensions["id_generator"]
db = current_app.extensions["db"]

with db.transaction() as conn:
    with conn.cursor() as cur:
        generated = id_gen.next_id(cur, school_id=school_id, entity_type="INVOICE")
        cur.execute(
            "INSERT INTO fee_invoices (..., invoice_no, ...) VALUES (..., %s, ...);",
            (..., generated.business_id, ...),
        )
```

### Standalone Transaction

```python
generated = id_gen.generate(school_id=school_id, entity_type="STUDENT")
```

