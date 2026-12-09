# Migration 020 Proposal — School Branding Website Visibility (`020_school_branding_website_visibility.sql`)

> **Status:** **PROPOSED ONLY — NOT PROMOTED TO `erp_database/migrations/` AND NOT APPLIED TO ANY DATABASE**  
> **Proposal Files:**  
> - Forward SQL: [020_school_branding_website_visibility.sql](../../erp_database/proposals/020_school_branding_website_visibility.sql)  
> - Guarded Rollback: [020_school_branding_website_visibility_rollback.sql](../../erp_database/proposals/020_school_branding_website_visibility_rollback.sql)  
> - Prepared Tests: [test_020_website_visibility.py](../../erp_database/proposals/test_020_website_visibility.py)

---

## 1. Schema Change Summary

- Adds `school_branding_settings.show_website BOOLEAN NOT NULL DEFAULT TRUE` inside a `BEGIN; ... COMMIT;` transaction.
- Reuses `erp_db.school_registry.website VARCHAR(255)` and existing `chk_sr_website` HTTP/HTTPS constraint from Migration `018` (zero duplicate URL columns).
- Preserves Migrations & Rollbacks `001`–`019` untouched and does **not** rewrite `receipts.branding_snapshot` or `fee_invoices.branding_snapshot`.

---

## 2. Guarded Rollback Behavior

- Checks `school_branding_settings` for any row with `show_website IS FALSE`.
- If `count > 0`, raises `MIGRATION_020_ROLLBACK_REFUSED` and aborts transaction with **no destructive force override**.
- Only drops `school_branding_settings.show_website` when safe; leaves `school_registry.website`, `chk_sr_website`, and all historical JSONB snapshots intact.

---

## 3. Required Future Code Changes (Upon Migration 020 Approval)

1. **`erp_backend/app/repositories/school_branding_repository.py`:** Add `"show_website"` to `EDITABLE_BRANDING_PREF_COLUMNS`, `SchoolBrandingRow` (default `True`), `_SELECT`, and `_to_row`.
2. **`erp_backend/app/services/school_settings_service.py`:** Include `"show_website"` in `bool_fields` inside `update_report_branding`.
3. **`erp_backend/app/services/school_branding_service.py`:** Include `"show_website": eff_branding.show_website` in `branding_block` inside `build_branding_payload_in_cursor` (used by future receipt, invoice, admission, admit card, and report card snapshots).
4. **Document Services (`ReceiptService`, `InvoiceDocumentService`, future Step 10/11 document APIs):** Continue defaulting pre-020 frozen snapshots that have a `website` without `show_website` to `show_website = True` (`effective_show_website = bool(has_historical_branding_snapshot and show_website and website)`), and never fetch live website URLs into missing historical snapshots.
5. **Desktop Settings & PDF Rendering (Step 13 `desktop_app/`):** Expose `show_website` toggle under School Branding Settings and render clickable `http://`/`https://` hyperlinks on receipts/invoices/documents only when `effective_show_website == True`.
