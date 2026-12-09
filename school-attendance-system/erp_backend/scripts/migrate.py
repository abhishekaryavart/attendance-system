"""Explicit CLI for managing erp_db SQL migrations and seed data.

Reuses validated SQL files directly from ../erp_database/ without duplication.
Never runs automatically at application startup and never executes rollbacks.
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
from app.database.migrations import MigrationManager  # noqa: E402
from app.database.pool import DatabaseManager  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="IndicPro ERP Database Migration CLI")
    parser.add_argument(
        "command",
        choices=["status", "apply", "verify", "seed"],
        help="Migration operation to perform.",
    )
    args = parser.parse_args(argv)

    cfg = load_config()
    db = DatabaseManager(
        dsn=cfg.ERP_DATABASE_URL,
        minconn=1,
        maxconn=2,
        connect_timeout=cfg.ERP_DB_CONNECT_TIMEOUT,
    )
    manager = MigrationManager(db)
    try:
        if args.command == "status":
            result = manager.status()
        elif args.command == "apply":
            result = manager.apply_all()
        elif args.command == "verify":
            result = manager.verify()
        elif args.command == "seed":
            result = manager.run_seed()
        else:
            parser.error(f"Unknown command: {args.command}")
            return 2
        print(json.dumps(result, indent=2))
        return 0
    finally:
        db.close_all()


if __name__ == "__main__":
    raise SystemExit(main())

