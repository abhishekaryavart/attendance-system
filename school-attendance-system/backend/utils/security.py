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


def normalize_role(role: str) -> str:
    """Normalizes role names to canonical uppercase Phase 2B roles."""
    if not role:
        return ""
    r = str(role).strip().upper()
    if r in ('SUPER_ADMIN', 'SUPERADMIN'):
        return 'SUPER_ADMIN'
    elif r in ('TEACHER_ADMIN', 'ADMIN', 'TEACHERADMIN'):
        return 'TEACHER_ADMIN'
    elif r in ('QR_OPERATOR', 'STAFF', 'QROPERATOR', 'OPERATOR', 'QR_STAFF'):
        return 'QR_OPERATOR'
    elif r in ('TEACHER',):
        return 'TEACHER'
    return r


def generate_jwt_token(user_id: str, role: str, user_type: str, school_id: str = None, extra_claims: dict = None, expires_in_hours: int = 24) -> str:
    """
    Generates a cryptographically signed JWT authentication token.
    Claims: sub (user_id), role, user_type, school_id, iat, exp.
    """
    secret_key = get_secret_key()
    now = datetime.now(timezone.utc)
    canonical_role = normalize_role(role)

    payload = {
        "sub": str(user_id),
        "user_id": str(user_id),
        "role": canonical_role,
        "user_type": str(user_type).upper(),
        "school_id": str(school_id) if school_id else None,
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
            from services.audit_service import record_audit_event
            record_audit_event("INVALID_TOKEN", category="SECURITY", result="FAILURE", severity="WARNING", ip_address=request.remote_addr, request_path=request.path, http_method=request.method, details={"reason": "Invalid Authorization header format."})
            return jsonify({"error": "invalid_or_expired_token", "message": "Invalid Authorization header format."}), 401

        token = parts[1]
        payload, error = decode_jwt_token(token)

        from services.audit_service import record_audit_event
        if error == "expired":
            record_audit_event("EXPIRED_TOKEN", category="SECURITY", result="FAILURE", severity="WARNING", ip_address=request.remote_addr, request_path=request.path, http_method=request.method, details={"reason": "Token has expired."})
            return jsonify({"error": "invalid_or_expired_token", "message": "Token has expired."}), 401
        elif error or not payload:
            record_audit_event("INVALID_TOKEN", category="SECURITY", result="FAILURE", severity="WARNING", ip_address=request.remote_addr, request_path=request.path, http_method=request.method, details={"reason": "Invalid authentication token."})
            return jsonify({"error": "invalid_or_expired_token", "message": "Invalid authentication token."}), 401

        user_id = payload.get('sub') or payload.get('user_id')
        role = payload.get('role')
        user_type = payload.get('user_type')
        school_id = payload.get('school_id')

        if not user_id or not role or not user_type:
            return jsonify({"error": "invalid_or_expired_token", "message": "Token missing required claims."}), 401

        canonical_role = normalize_role(role)

        g.current_user = {
            "user_id": str(user_id),
            "role": canonical_role,
            "user_type": str(user_type).upper(),
            "school_id": str(school_id) if school_id else None,
            "claims": payload
        }

        return f(*args, **kwargs)
    return decorated_function


def require_role(*allowed_roles):
    """
    Decorator enforcing role-based access control (RBAC).
    Normalizes allowed roles and checks against g.current_user['role'].
    Implements role hierarchy:
    - SUPER_ADMIN has access to TEACHER_ADMIN and QR_OPERATOR routes.
    - TEACHER_ADMIN has access to QR_OPERATOR routes.
    - TEACHER is restricted strictly to TEACHER routes.
    """
    target_roles = set()
    for r in allowed_roles:
        canon = normalize_role(r)
        target_roles.add(canon)
        if canon == 'TEACHER_ADMIN':
            target_roles.add('SUPER_ADMIN')
        elif canon == 'QR_OPERATOR':
            target_roles.add('TEACHER_ADMIN')
            target_roles.add('SUPER_ADMIN')

    def decorator(f):
        @wraps(f)
        @require_auth
        def decorated_function(*args, **kwargs):
            user_role = g.current_user.get('role', '')

            if user_role not in target_roles:
                from services.audit_service import record_audit_event
                record_audit_event("FORBIDDEN_ACCESS", category="AUTHORIZATION", result="BLOCKED", severity="WARNING", user_id=g.current_user.get('user_id'), school_id=g.current_user.get('school_id'), ip_address=request.remote_addr, request_path=request.path, http_method=request.method, details={"attempted_role_required": list(target_roles), "user_role": user_role})
                return jsonify({"error": "forbidden", "message": "Insufficient permissions to access this endpoint."}), 403

            return f(*args, **kwargs)
        return decorated_function
    return decorator


def validate_school_access(requested_school_id: str = None) -> tuple[str | None, dict | None, int | None]:
    """
    Enforces Phase 2B & Phase 2C multi-tenant authorization & school status rules:
    - For SUPER_ADMIN: returns (school_id, None, None) using requested_school_id or user_school_id. Exception applies for platform admin.
    - For school-scoped users (TEACHER_ADMIN, QR_OPERATOR, TEACHER):
      1. Effective school_id comes strictly from g.current_user['school_id'].
         If client passes a requested_school_id that does not match g.current_user['school_id'], returns cross-tenant 403 error tuple.
      2. If school.status == 'INACTIVE', blocks operational access with 403 school_inactive error.
    """
    from services.auth_service import is_school_active

    current_user = getattr(g, 'current_user', {})
    if not current_user:
        return None, {"error": "authentication_required", "message": "Authentication context missing."}, 401

    role = current_user.get('role')
    user_school_id = current_user.get('school_id')

    if role == 'SUPER_ADMIN':
        effective_id = str(requested_school_id).strip() if requested_school_id else user_school_id
        return effective_id, None, None

    if requested_school_id and user_school_id and str(requested_school_id).strip() != str(user_school_id).strip():
        from services.audit_service import record_audit_event
        record_audit_event("CROSS_TENANT_VIOLATION_ATTEMPT", category="AUTHORIZATION", result="BLOCKED", severity="HIGH", user_id=current_user.get('user_id'), school_id=user_school_id, ip_address=request.remote_addr, request_path=request.path, http_method=request.method, details={"requested_school_id": requested_school_id})
        return None, {"error": "forbidden", "message": "Cross-tenant access forbidden. You cannot access data for another school."}, 403

    if user_school_id and not is_school_active(user_school_id):
        return None, {
            "error": "school_inactive",
            "message": "Your school account is currently inactive. Please contact the IndicPro administrator."
        }, 403

    return user_school_id, None, None
