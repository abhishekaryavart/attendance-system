"""Password hashing, strength policy, and constant-time verification for ERP accounts."""

from __future__ import annotations

from werkzeug.security import check_password_hash, generate_password_hash

from app.utils.exceptions import ValidationError

PASSWORD_HASH_METHOD = "pbkdf2:sha256:600000"
MIN_PASSWORD_LENGTH = 8
MIN_SUPER_ADMIN_PASSWORD_LENGTH = 12
_WEAK_PASSWORDS = frozenset({"password", "password123", "admin123", "changeme", "superadmin", "123456789012"})
# Used to equalize timing when a username does not exist during login
_DUMMY_PASSWORD_HASH = generate_password_hash("dummy-timing-equalizer-value", method=PASSWORD_HASH_METHOD)


class PasswordService:
    """Wraps PBKDF2-HMAC-SHA256 (600,000 iterations) hashing and policy verification."""

    @staticmethod
    def hash_password(raw_password: str) -> str:
        if not isinstance(raw_password, str) or len(raw_password) < MIN_PASSWORD_LENGTH:
            raise ValidationError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters long.")
        return generate_password_hash(raw_password, method=PASSWORD_HASH_METHOD)

    @staticmethod
    def validate_strong_password(raw_password: str, *, min_length: int = MIN_SUPER_ADMIN_PASSWORD_LENGTH) -> str:
        if not isinstance(raw_password, str) or len(raw_password) < min_length:
            raise ValidationError(f"Password must be at least {min_length} characters long.")
        if raw_password.strip() != raw_password:
            raise ValidationError("Password cannot begin or end with whitespace.")
        if raw_password.lower() in _WEAK_PASSWORDS:
            raise ValidationError("Chosen password is too weak.")
        has_upper = any(ch.isupper() for ch in raw_password)
        has_lower = any(ch.islower() for ch in raw_password)
        has_digit = any(ch.isdigit() for ch in raw_password)
        has_symbol = any(not ch.isalnum() for ch in raw_password)
        if not (has_upper and has_lower and has_digit and has_symbol):
            raise ValidationError(
                "Password must include uppercase, lowercase, digit, and special symbol characters."
            )
        return raw_password

    @staticmethod
    def hash_super_admin_password(raw_password: str) -> str:
        validated = PasswordService.validate_strong_password(
            raw_password, min_length=MIN_SUPER_ADMIN_PASSWORD_LENGTH
        )
        return generate_password_hash(validated, method=PASSWORD_HASH_METHOD)

    @staticmethod
    def verify_password(raw_password: str, password_hash: str) -> bool:
        if not raw_password or not password_hash:
            return False
        try:
            return bool(check_password_hash(password_hash, raw_password))
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def verify_dummy(raw_password: str) -> None:
        check_password_hash(_DUMMY_PASSWORD_HASH, raw_password or "")
