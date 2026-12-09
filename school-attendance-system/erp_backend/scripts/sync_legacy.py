"""Explicit CLI for read-only legacy registry synchronization (schools & staff).

Never runs automatically on application startup and never writes to attendance_db.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.config import load_config  # noqa: E402
from app.database.pool import DatabaseManager  # noqa: E402
from app.legacy.connection import LegacyDatabaseManager  # noqa: E402
from app.services.legacy_sync_service import LegacySyncService  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="IndicPro Legacy Registry Synchronization CLI")
    parser.add_argument("--schools", action="store_true", help="Synchronize school_registry only.")
    parser.add_argument("--staff", action="store_true", help="Synchronize staff_registry only.")
    parser.add_argument("--all", action="store_true", help="Synchronize schools first, then staff.")
    parser.add_argument("--dry-run", action="store_true", help="Evaluate sync diffs without mutating erp_db.")
    args = parser.parse_args(argv)

    if args.all or (not args.schools and not args.staff):
        sync_schools = True
        sync_staff = True
    else:
        sync_schools = args.schools
        sync_staff = args.staff

    cfg = load_config()
    erp_db = DatabaseManager(
        dsn=cfg.ERP_DATABASE_URL,
        minconn=1,
        maxconn=2,
        connect_timeout=cfg.ERP_DB_CONNECT_TIMEOUT,
    )
    legacy_db = LegacyDatabaseManager(
        dsn=cfg.LEGACY_DB_READONLY_URL,
        minconn=cfg.LEGACY_DB_POOL_MIN,
        maxconn=cfg.LEGACY_DB_POOL_MAX,
        connect_timeout=cfg.LEGACY_DB_CONNECT_TIMEOUT,
        statement_timeout_ms=cfg.LEGACY_DB_STATEMENT_TIMEOUT_MS,
    )
    try:
        service = LegacySyncService(
            erp_db=erp_db,
            legacy_db=legacy_db,
            confirmed_test_codes=cfg.ERP_CONFIRMED_TEST_SCHOOL_CODES,
            allowed_school_codes=cfg.ERP_CONFIRMED_TEST_SCHOOL_CODES if cfg.ERP_ENV == "staging" else None,
        )
        summary = service.run(
            sync_schools=sync_schools,
            sync_staff=sync_staff,
            dry_run=args.dry_run,
        )
        print(json.dumps(summary, indent=2))
        return 0
    finally:
        legacy_db.close_all()
        erp_db.close_all()


if __name__ == "__main__":
    raise SystemExit(main())

