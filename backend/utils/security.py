import os
import jwt
import hashlib
from datetime import datetime, timedelta, timezone
from functools import wraps
from flask import request, jsonify, g, current_app
from werkzeug.security import generate_password_hash, check_password_hash
import logging

logger = logging.getLogger('school_attendance')


def hash_password(password: str) -> str:
    """Hashes a plaintext password securely using PBKDF2:SHA256."""
    return generate_password_hash(password, method='pbkdf2:sha256:600000')


def verify_password(password: str, hashed_password: str) -> bool:
    """Verifies a plaintext password against a password hash securely."""
    if not password or not hashed_password:
        return False
    try:
        return check_password_hash(hashed_password, password)
    except Exception as e:
        logger.error(f"Error checking password hash: {str(e)}")
        return False


def hash_token(raw_token: str) -> str:
    """Generates a SHA-256 hash string for raw token validation and storage."""
    if not raw_token:
        return ""
    return hashlib.sha256(raw_token.encode('utf-8')).hexdigest()


def get_secret_key():
    """Safely retrieves the application SECRET_KEY with strict production checks."""
    secret_key = None
    try:
        if current_app:
            secret_key = current_app.config.get('SECRET_KEY')
    except RuntimeError:
        pass

    if not secret_key:
        secret_key = os.getenv('SECRET_KEY')

    # Strict production validation
    is_prod = os.getenv('FLASK_ENV') == 'production' or os.getenv('ENV') == 'production'
    if is_prod and (not secret_key or secret_key.startswith('dev-secret')):
        raise RuntimeError("CRITICAL SECURITY ERROR: Production environment requires a strong, unique SECRET_KEY environment variable.")

    if not secret_key:
        secret_key = 'dev-secret-key-change-in-production-12345'

    return secret_key


def generate_jwt_token(user_id: str, role: str, user_type: str, extra_claims: dict = None, expires_in_hours: int = 24) -> str:
    """
    Generates a cryptographically signed JWT authentication token.
    Claims: sub (user_id), role, user_type, iat, exp.
    """
    secret_key = get_secret_key()
    now = datetime.now(timezone.utc)

    payload = {
        "sub": str(user_id),
        "user_id": str(user_id),
        "role": str(role).lower(),
        "user_type": str(user_type).upper(),
        "iat": now,
        "exp": now + timedelta(hours=expires_in_hours)
    }

    if extra_claims:
        payload.update(extra_claims)

    token = jwt.encode(payload, secret_key, algorithm="HS256")
    return token


def decode_jwt_token(token: str) -> tuple[dict | None, str | None]:
    """
    Decodes and verifies a signed JWT authentication token strictly specifying HS256.
    Returns: (payload_dict, error_type)
    """
    secret_key = get_secret_key()

    try:
        payload = jwt.decode(
            token,
            secret_key,
            algorithms=["HS256"],
            options={
                "verify_signature": True,
                "verify_exp": True,
                "require": ["sub", "role", "user_type"]
            }
        )
        return payload, None
    except jwt.ExpiredSignatureError:
        return None, "expired"
    except jwt.InvalidTokenError:
        return None, "invalid"
    except Exception as e:
        logger.error(f"Error decoding JWT token: {str(e)}")
        return None, "invalid"


def require_auth(f):
    """
    Decorator requiring valid JWT Authentication header.
    Expects header: Authorization: Bearer <token>
    Attaches payload info to flask context g.current_user.
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        auth_header = request.headers.get('Authorization', '')

        if not auth_header:
            return jsonify({"error": "authentication_required", "message": "Authorization header missing."}), 401

        parts = auth_header.split()
        if len(parts) != 2 or parts[0].lower() != 'bearer':
            return jsonify({"error": "invalid_or_expired_token", "message": "Invalid Authorization header format."}), 401

        token = parts[1]
        payload, error = decode_jwt_token(token)

        if error == "expired":
            return jsonify({"error": "invalid_or_expired_token", "message": "Token has expired."}), 401
        elif error or not payload:
            return jsonify({"error": "invalid_or_expired_token", "message": "Invalid authentication token."}), 401

        user_id = payload.get('sub') or payload.get('user_id')
        role = payload.get('role')
        user_type = payload.get('user_type')

        if not user_id or not role or not user_type:
            return jsonify({"error": "invalid_or_expired_token", "message": "Token missing required claims."}), 401

        g.current_user = {
            "user_id": str(user_id),
            "role": str(role).lower(),
            "user_type": str(user_type).upper(),
            "claims": payload
        }

        return f(*args, **kwargs)
    return decorated_function


def require_role(*allowed_roles):
    """
    Decorator enforcing role-based access control (RBAC).
    Normalizes allowed roles and checks against g.current_user['role'].
    """
    normalized_allowed = [r.lower() for r in allowed_roles]

    if 'admin' in normalized_allowed:
        normalized_allowed.extend(['super_admin', 'staff'])

    def decorator(f):
        @wraps(f)
        @require_auth
        def decorated_function(*args, **kwargs):
            user_role = g.current_user.get('role', '').lower()

            if user_role not in normalized_allowed:
                return jsonify({"error": "forbidden", "message": "Insufficient permissions to access this endpoint."}), 403

            return f(*args, **kwargs)
        return decorated_function
    return decorator
