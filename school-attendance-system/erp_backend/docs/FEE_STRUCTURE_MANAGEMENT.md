# Versioned Fee Structure Management (`fee_structure_sets` & `fee_structures`)

- **Lifecycle:** `DRAFT` (editable via `PATCH /fee-structures/<id>`) -> `ACTIVE` (`/activate`) -> `FINALIZED` (`/finalize`) / `ARCHIVED` (`/archive`).
- **Revision History:** `POST /fee-structures/<id>/revisions` clones a new version (`version_no + 1`) linked via `previous_revision_id`.
- **Overlap Guard & Historical Immutability:** Activating an overlapping revision fails with `409 OVERLAPPING_ACTIVE_FEE_STRUCTURE` unless `archive_overlapping: true` transitions conflicting active versions to `ARCHIVED`. `FINALIZED`, `ARCHIVED`, and invoice-referenced structures are immutable at both service and DB trigger levels (`erp_protect_immutable_fee_structure_line()`).
- **Historical Invoice Integrity:** Fee items issued prior to a revision retain their snapshotted `unit_amount`, `source_structure_id`, and `source_structure_set_id`.
