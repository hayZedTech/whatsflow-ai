import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from collections import defaultdict
from fastapi import Header, HTTPException

TOKEN_TTL_DAYS = max(1, int(os.getenv("AUTH_TOKEN_TTL_DAYS", "30")))
TOKEN_TTL_SECONDS = TOKEN_TTL_DAYS * 24 * 3600

_login_attempts: dict[str, list[float]] = defaultdict(list)
_demo_requests: dict[str, list[float]] = defaultdict(list)
_widget_requests: dict[str, list[float]] = defaultdict(list)
PUBLIC_WIDGET_RATE_LIMIT_PER_HOUR = max(30, int(os.getenv("PUBLIC_WIDGET_RATE_LIMIT_PER_HOUR", "120")))


def extract_client_ip(request) -> str:
    """Resolve visitor IP cleanly behind reverse proxies (CF / Render X-Forwarded-For)."""
    if request is not None and getattr(request, "headers", None):
        cf_ip = (request.headers.get("cf-connecting-ip") or "").strip()
        if cf_ip:
            return cf_ip
        xff = (request.headers.get("x-forwarded-for") or "").strip()
        if xff:
            first_ip = xff.split(",")[0].strip()
            if first_ip:
                return first_ip
        real_ip = (request.headers.get("x-real-ip") or "").strip()
        if real_ip:
            return real_ip
    if request is not None and getattr(request, "client", None) and getattr(request.client, "host", None):
        return request.client.host
    return "unknown"


def get_owner_passcode() -> str:
    return os.getenv("OWNER_PASSCODE", "").strip()


def is_auth_enabled() -> bool:
    return bool(get_owner_passcode())


def get_app_mode() -> str:
    """
    Returns one of:
    - 'open_local': OWNER_PASSCODE is not set (local dev convenience).
    - 'demo': Public demo sandbox for visitors + Owner unlock via OWNER_PASSCODE.
    - 'private': Full lock screen; everything requires OWNER_PASSCODE.
    """
    if not is_auth_enabled():
        return "open_local"
    raw = os.getenv("APP_MODE", "demo").strip().lower()
    return "private" if raw == "private" else "demo"


def _signing_key() -> bytes:
    secret = os.getenv("AUTH_SECRET", "").strip() or get_owner_passcode() or "whatsflow-local-dev-secret"
    return hashlib.sha256(f"whatsflow-auth::{secret}".encode("utf-8")).digest()


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
    return f"{salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        salt_hex, dk_hex = stored_hash.split("$", 1)
        salt = bytes.fromhex(salt_hex)
        expected = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000).hex()
        return hmac.compare_digest(expected, dk_hex)
    except Exception:
        return False


def _sign_payload(payload: dict) -> str:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(_signing_key(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


VALID_TOKEN_ROLES = {"super_admin", "developer", "owner", "store_owner", "store_member", "agent"}
SUPER_ADMIN_ROLES = {"super_admin", "developer"}


DEFAULT_NOTIFICATION_PREFS: dict[str, bool] = {
    "notify_login": True,
    "notify_new_business": True,
    "notify_business_approved": True,
    "notify_api_changes": True,
    "notify_phone_changes": True,
    "notify_account_security": True,
    "notify_setup_help": True,
}

OWNER_DEFAULT_NOTIFICATION_PREFS: dict[str, bool] = {
    key: False for key in DEFAULT_NOTIFICATION_PREFS
}


def default_notification_prefs(role: str | None = None) -> dict[str, bool]:
    if (role or "").strip().lower() in SUPER_ADMIN_ROLES:
        return dict(DEFAULT_NOTIFICATION_PREFS)
    return dict(OWNER_DEFAULT_NOTIFICATION_PREFS)


def parse_notification_prefs(raw: object, role: str | None = "super_admin") -> dict[str, bool]:
    prefs = default_notification_prefs(role)
    parsed = None
    if isinstance(raw, dict):
        parsed = raw
    elif isinstance(raw, str) and raw.strip():
        try:
            loaded = json.loads(raw)
            if isinstance(loaded, dict):
                parsed = loaded
        except Exception:
            parsed = None
    if parsed:
        for key in DEFAULT_NOTIFICATION_PREFS:
            if key in parsed:
                prefs[key] = bool(parsed[key])
    return prefs


def generate_url_token() -> str:
    return secrets.token_urlsafe(32)


def hash_url_token(raw_token: str) -> str:
    return hashlib.sha256((raw_token or "").strip().encode("utf-8")).hexdigest()


def create_owner_token() -> str:
    return _sign_payload(
        {
            "role": "super_admin",
            "iat": int(time.time()),
            "exp": int(time.time()) + TOKEN_TTL_SECONDS,
        }
    )


def create_user_token(
    user_id: int,
    email: str,
    role: str = "store_owner",
    full_name: str = "",
    token_version: int = 1,
) -> str:
    return _sign_payload(
        {
            "role": role,
            "user_id": int(user_id),
            "email": email,
            "full_name": full_name,
            "tv": int(token_version or 1),
            "iat": int(time.time()),
            "exp": int(time.time()) + TOKEN_TTL_SECONDS,
        }
    )


def decode_token(token: str | None) -> dict | None:
    if not token or "." not in token:
        return None
    b64, sig = token.split(".", 1)
    expected_sig = hmac.new(_signing_key(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return None
    try:
        padding = "=" * (-len(b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(b64 + padding).decode("utf-8"))
        if payload.get("role") not in VALID_TOKEN_ROLES:
            return None
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def verify_owner_token(token: str | None) -> bool:
    if not is_auth_enabled():
        return True
    return decode_token(token) is not None


def get_auth_actor(authorization: str | None = Header(default=None)) -> dict:
    """Return the signed-in SaaS user if using a user token, or master owner context otherwise."""
    payload = decode_token(extract_bearer_token(authorization))
    if payload and payload.get("user_id") is not None:
        return {
            "is_master": False,
            "user_id": int(payload["user_id"]),
            "email": payload.get("email"),
            "full_name": payload.get("full_name") or "",
            "role": payload.get("role") or "store_owner",
            "token_version": int(payload.get("tv", 1) or 1),
        }
    return {
        "is_master": True,
        "user_id": None,
        "email": None,
        "full_name": None,
        "role": "super_admin",
    }


def is_super_admin_actor(actor: dict | None) -> bool:
    if not actor:
        return False
    if actor.get("is_master"):
        return True
    return str(actor.get("role") or "").lower() in SUPER_ADMIN_ROLES


def extract_bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.strip().split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


def is_owner_authenticated(authorization: str | None) -> bool:
    if not is_auth_enabled():
        return True
    return verify_owner_token(extract_bearer_token(authorization))


def require_owner(authorization: str | None = Header(default=None)) -> bool:
    """Strictly blocks unauthenticated callers with 401 when OWNER_PASSCODE is set."""
    if not is_owner_authenticated(authorization):
        raise HTTPException(
            status_code=401,
            detail="Owner authentication required. Unlock Owner Mode with your passcode to access store data or AI tokens.",
        )
    return True


def require_super_admin(authorization: str | None = Header(default=None)) -> dict:
    """Strictly require a super_admin or developer session (or master passcode in local/admin mode)."""
    require_owner(authorization)
    actor = get_auth_actor(authorization)
    if not is_super_admin_actor(actor):
        raise HTTPException(
            status_code=403,
            detail="Super Admin or Developer privileges required for this workspace.",
        )
    return actor


def verify_passcode_with_rate_limit(passcode: str, client_ip: str) -> str:
    expected = get_owner_passcode()
    if not expected:
        raise HTTPException(status_code=400, detail="OWNER_PASSCODE is not configured on this server.")

    now = time.time()
    window = 300.0
    recent = [t for t in _login_attempts[client_ip] if now - t < window]
    _login_attempts[client_ip] = recent
    if len(recent) >= 10:
        raise HTTPException(
            status_code=429,
            detail="Too many failed unlock attempts. Please wait 5 minutes and try again.",
        )

    if not hmac.compare_digest(passcode.strip(), expected):
        _login_attempts[client_ip].append(now)
        raise HTTPException(status_code=401, detail="Incorrect passcode.")

    _login_attempts[client_ip].clear()
    return create_owner_token()


def check_demo_rate_limit(client_ip: str) -> None:
    """Protect Gemini tokens on the public demo sandbox (max 15 requests/hour per IP)."""
    now = time.time()
    window = 3600.0
    recent = [t for t in _demo_requests[client_ip] if now - t < window]
    _demo_requests[client_ip] = recent
    if len(recent) >= 15:
        raise HTTPException(
            status_code=429,
            detail="Public demo rate limit reached (15 messages/hour per IP). Unlock Owner Mode or try again later.",
        )
    _demo_requests[client_ip].append(now)


def check_public_widget_rate_limit(client_ip: str) -> None:
    """Anti-spam guard for live Business embed chat widgets and public voice endpoints (default 120/hour per visitor IP)."""
    now = time.time()
    window = 3600.0
    recent = [t for t in _widget_requests[client_ip] if now - t < window]
    _widget_requests[client_ip] = recent
    if len(recent) >= PUBLIC_WIDGET_RATE_LIMIT_PER_HOUR:
        raise HTTPException(
            status_code=429,
            detail="You have sent too many messages in a short time. Please wait a couple of minutes or click 'Chat on WhatsApp' below to continue with our team.",
        )
    _widget_requests[client_ip].append(now)
