"""Secure interactive CLI for provisioning independent platform_super_admins accounts.

Never accepts plaintext passwords on command-line arguments.
Always prompts via getpass with confirmation and enforces strong password policy.
"""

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
    parser = argparse.ArgumentParser(
        description="Provision an independent IndicPro ERP Platform Super Admin account (interactive getpass only)."
    )
    parser.add_argument("--username", help="Username (case-normalized lowercase; prompted if omitted).")
    parser.add_argument("--display-name", help="Display name (prompted if omitted).")
    parser.add_argument("--email", default=None, help="Optional administrator email.")
    return parser


def run_interactive_create(
    argv: list[str] | None = None,
    *,
    input_fn: Callable[[str], str] = input,
    getpass_fn: Callable[[str], str] = getpass.getpass,
) -> tuple[int, dict]:
    parser = build_parser()
    args = parser.parse_args(argv)

    username = (args.username if args.username is not None else input_fn("Super Admin username: ")).strip()
    display_name = (args.display_name if args.display_name is not None else input_fn("Display name: ")).strip()
    email = args.email
    if args.username is None and email is None:
        raw_email = input_fn("Email (optional, press Enter to skip): ").strip()
        email = raw_email or None

    pw1 = getpass_fn("Password (min 12 chars, upper/lower/digit/symbol): ")
    pw2 = getpass_fn("Confirm password: ")
    if pw1 != pw2:
        return 1, {"success": False, "error": "Passwords do not match."}

    cfg = load_config()
    db = DatabaseManager(
        dsn=cfg.ERP_DATABASE_URL,
        minconn=1,
        maxconn=2,
        connect_timeout=cfg.ERP_DB_CONNECT_TIMEOUT,
    )
    svc = SuperAdminService(db)
    try:
        created = svc.create_super_admin(
            username=username,
            display_name=display_name,
            password=pw1,
            email=email,
        )
        return 0, {"success": True, "super_admin": created}
    except AppError as exc:
        return 1, {"success": False, "error": exc.message, "code": exc.error_code}
    finally:
        pw1 = ""
        pw2 = ""
        db.close_all()


def main(argv: list[str] | None = None) -> int:
    code, result = run_interactive_create(argv)
    print(json.dumps(result, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())

