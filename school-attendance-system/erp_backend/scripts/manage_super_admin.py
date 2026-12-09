"""Operator-controlled CLI for listing, resetting password, activating, or deactivating Super Admins."""

from __future__ import annotations

import argparse
import getpass
import json
import sys
from pathlib import Path
from typing import Callable

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.config import load_config  # noqa: E402
from app.database.pool import DatabaseManager  # noqa: E402
from app.services.super_admin_service import SuperAdminService  # noqa: E402
from app.utils.exceptions import AppError  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Manage IndicPro ERP Platform Super Admin accounts.")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="List configured platform Super Admin accounts (sanitized).")

    p_pw = sub.add_parser("reset-password", help="Interactively reset a Super Admin password via getpass.")
    p_pw.add_argument("--username", required=True, help="Super Admin username.")

    for cmd in ("activate", "deactivate", "suspend"):
        p_st = sub.add_parser(cmd, help=f"{cmd.capitalize()} a Super Admin account.")
        p_st.add_argument("--username", required=True, help="Super Admin username.")

    return parser


def run_manage(
    argv: list[str] | None = None,
    *,
    getpass_fn: Callable[[str], str] = getpass.getpass,
) -> tuple[int, dict]:
    parser = build_parser()
    args = parser.parse_args(argv)

    cfg = load_config()
    db = DatabaseManager(
        dsn=cfg.ERP_DATABASE_URL,
        minconn=1,
        maxconn=2,
        connect_timeout=cfg.ERP_DB_CONNECT_TIMEOUT,
    )
    svc = SuperAdminService(db)
    try:
        if args.command == "list":
            return 0, {"success": True, "super_admins": svc.list_super_admins()}

        if args.command == "reset-password":
            pw1 = getpass_fn("New password (min 12 chars, upper/lower/digit/symbol): ")
            pw2 = getpass_fn("Confirm new password: ")
            if pw1 != pw2:
                return 1, {"success": False, "error": "Passwords do not match."}
            updated = svc.reset_password(username=args.username, new_password=pw1)
            return 0, {"success": True, "super_admin": updated}

        status_map = {"activate": "active", "deactivate": "inactive", "suspend": "suspended"}
        updated = svc.set_status(username=args.username, status=status_map[args.command])
        return 0, {"success": True, "super_admin": updated}
    except AppError as exc:
        return 1, {"success": False, "error": exc.message, "code": exc.error_code}
    finally:
        db.close_all()


def main(argv: list[str] | None = None) -> int:
    code, result = run_manage(argv)
    print(json.dumps(result, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())

