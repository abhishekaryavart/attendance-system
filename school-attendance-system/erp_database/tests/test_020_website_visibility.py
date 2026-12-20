"""Prepared Verification Tests for Proposed Migration 020 (Do Not Execute Against DB Yet)."""

from __future__ import annotations

import os
from pathlib import Path

ERP_DB_DIR = Path(__file__).resolve().parent.parent
MIGRATION_020_SQL = ERP_DB_DIR / "migrations" / "020_school_branding_website_visibility.sql"
ROLLBACK_020_SQL = ERP_DB_DIR / "rollbacks" / "020_school_branding_website_visibility_rollback.sql"


def test_020_proposal_sql_guards_and_safety_offline():
    """Verify Migration 020 forward and rollback scripts enforce required structural safeguards."""
    fwd = MIGRATION_020_SQL.read_text(encoding="utf-8")
    rb = ROLLBACK_020_SQL.read_text(encoding="utf-8")

    # Forward migration checks
    assert "BEGIN;" in fwd and "COMMIT;" in fwd
    assert "ADD COLUMN IF NOT EXISTS show_website BOOLEAN NOT NULL DEFAULT TRUE" in fwd
    assert "receipts" not in fwd.lower() or "preserves" in fwd.lower()
    assert "update fee_invoices" not in fwd.lower()
    assert "update receipts" not in fwd.lower()

    # Guarded rollback checks (must refuse on show_website = FALSE with no force override)
    assert "BEGIN;" in rb and "COMMIT;" in rb
    assert "WHERE show_website IS FALSE" in rb
    assert "RAISE EXCEPTION" in rb
    assert "force" not in rb.lower() or "no destructive force override" in rb.lower()
    assert "drop column if exists website" not in rb.lower()
    assert "DROP COLUMN IF EXISTS show_website" in rb


def run_migration_020_scratch_validation(conn) -> None:
    """Deferred scratch-DB execution harness (only callable after Migration 020 approval).

    Raises RuntimeError unless ERP_ALLOW_PROPOSAL_020_TEST=1 is explicitly set.
    """
    if os.environ.get("ERP_ALLOW_PROPOSAL_020_TEST") != "1":
        raise RuntimeError(
            "Migration 020 is a proposal only and must not be applied to any database without approval."
        )

    fwd_sql = MIGRATION_020_SQL.read_text(encoding="utf-8")
    rb_sql = ROLLBACK_020_SQL.read_text(encoding="utf-8")

    with conn.cursor() as cur:
        cur.execute(fwd_sql)
        cur.execute(
            """
            SELECT column_name, data_type, is_nullable, column_default
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = 'school_branding_settings'
              AND column_name = 'show_website';
            """
        )
        col = cur.fetchone()
        assert col is not None and col[0] == "show_website" and col[2] == "NO"

        # Guard refusal when any school has show_website = FALSE
        cur.execute("UPDATE school_branding_settings SET show_website = FALSE;")
        refused = False
        try:
            cur.execute("SAVEPOINT sp_rb020;")
            cur.execute(rb_sql)
        except Exception:
            conn.rollback()
            refused = True
        assert refused, "Rollback 020 must refuse when any school has show_website = FALSE."
