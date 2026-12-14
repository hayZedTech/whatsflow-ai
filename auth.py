import base64
import hashlib
import hmac
import json
import os
import time
from collections import defaultdict
from fastapi import Header, HTTPException

TOKEN_TTL_DAYS = max(1, int(os.getenv("AUTH_TOKEN_TTL_DAYS", "30")))
TOKEN_TTL_SECONDS = TOKEN_TTL_DAYS * 24 * 3600

_login_attempts: dict[str, list[float]] = defaultdict(list)
_demo_requests: dict[str, list[float]] = defaultdict(list)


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
    secret = os.getenv("AUTH_SECRET", "").strip() or get_owner_passcode()
    return hashlib.sha256(f"whatsflow-auth::{secret}".encode("utf-8")).digest()


def create_owner_token() -> str:
    payload = {
        "role": "owner",
        "iat": int(time.time()),
        "exp": int(time.time()) + TOKEN_TTL_SECONDS,
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(_signing_key(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def verify_owner_token(token: str | None) -> bool:
    if not is_auth_enabled():
        return True
    if not token or "." not in token:
        return False
    b64, sig = token.split(".", 1)
    expected_sig = hmac.new(_signing_key(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return False
    try:
        padding = "=" * (-len(b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(b64 + padding).decode("utf-8"))
        if payload.get("role") != "owner":
            return False
        if int(payload.get("exp", 0)) < int(time.time()):
            return False
        return True
    except Exception:
        return False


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
