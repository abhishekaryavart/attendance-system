"""Bounded maintenance CLI for purging expired records from erp_revoked_tokens."""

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
from app.repositories.revoked_token_repository import RevokedTokenRepository  # noqa: E402


def run_purge(
    *,
    batch_size: int = 1000,
    max_batches: int = 20,
    clock_tolerance_seconds: int = 60,
) -> dict[str, int]:
    cfg = load_config()
    db = DatabaseManager(
        dsn=cfg.ERP_DATABASE_URL,
        minconn=1,
        maxconn=2,
        connect_timeout=cfg.ERP_DB_CONNECT_TIMEOUT,
    )
    repo = RevokedTokenRepository()
    total_deleted = 0
    batches_executed = 0
    try:
        for _ in range(max(1, min(max_batches, 500))):
            with db.transaction() as conn:
                with conn.cursor() as cur:
                    deleted = repo.purge_expired(
                        cur,
                        batch_limit=batch_size,
                        clock_tolerance_seconds=clock_tolerance_seconds,
                    )
            batches_executed += 1
            total_deleted += deleted
            if deleted < batch_size:
                break
        with db.connection() as conn:
            with conn.cursor() as cur:
                remaining = repo.count_all(cur)
    finally:
        db.close_all()

    return {
        "deleted": total_deleted,
        "batches": batches_executed,
        "remaining": remaining,
        "clock_tolerance_seconds": clock_tolerance_seconds,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Purge expired ERP JWT revocation records.")
    parser.add_argument("--batch-size", type=int, default=1000)
    parser.add_argument("--max-batches", type=int, default=20)
    parser.add_argument("--clock-tolerance-seconds", type=int, default=60)
    args = parser.parse_args(argv)

    summary = run_purge(
        batch_size=args.batch_size,
        max_batches=args.max_batches,
        clock_tolerance_seconds=args.clock_tolerance_seconds,
    )
    print(json.dumps({"success": True, **summary}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

