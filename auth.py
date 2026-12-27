import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from collections import defaultdict
from fastapi import Header, HTTPException

TOKEN_TTL_DAYS = max(1, int(os.getenv("AUTH_TOKEN_TTL_DAYS", "30")))
TOKEN_TTL_SECONDS = TOKEN_TTL_DAYS * 24 * 3600

_login_attempts: dict[str, list[float]] = defaultdict(list)
_demo_requests: dict[str, list[float]] = defaultdict(list)
_widget_requests: dict[str, list[float]] = defaultdict(list)
_named_rate_buckets: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
_rate_lock = threading.Lock()
_user_auth_cache: dict[int, tuple[float, dict | None]] = {}
_user_auth_lock = threading.Lock()
_USER_AUTH_CACHE_TTL = 20.0
PUBLIC_WIDGET_RATE_LIMIT_PER_HOUR = max(30, int(os.getenv("PUBLIC_WIDGET_RATE_LIMIT_PER_HOUR", "120")))


def _prune_rate_bucket(bucket: dict[str, list[float]], now: float, window: float, max_keys: int = 4096) -> None:
    if len(bucket) <= max_keys:
        return
    stale = [k for k, ts in bucket.items() if not ts or (now - ts[-1]) >= window]
    for k in stale:
        bucket.pop(k, None)
    if len(bucket) > max_keys:
        for k in list(bucket.keys())[: len(bucket) - max_keys]:
            bucket.pop(k, None)


def check_rate_limit(bucket_name: str, key: str, max_hits: int, window_sec: float, detail: str) -> None:
    """Thread-safe, memory-bounded sliding-window rate limiter."""
    now = time.time()
    clean_key = (key or "unknown").strip().lower()[:128]
    with _rate_lock:
        bucket = _named_rate_buckets[bucket_name]
        _prune_rate_bucket(bucket, now, window_sec)
        recent = [t for t in bucket[clean_key] if now - t < window_sec]
        if len(recent) >= max_hits:
            bucket[clean_key] = recent
            raise HTTPException(status_code=429, detail=detail)
        recent.append(now)
        bucket[clean_key] = recent


def clear_rate_limit(bucket_name: str, key: str) -> None:
    clean_key = (key or "unknown").strip().lower()[:128]
    with _rate_lock:
        _named_rate_buckets[bucket_name].pop(clean_key, None)


def extract_client_ip(request) -> str:
    """Resolve visitor IP cleanly while avoiding spoofable CF-Connecting-IP headers unless explicitly behind Cloudflare."""
    if request is not None and getattr(request, "headers", None):
        if os.getenv("TRUST_CLOUDFLARE_IP", "").strip().lower() == "true":
            cf_ip = (request.headers.get("cf-connecting-ip") or "").strip()
            if cf_ip:
                return cf_ip
        xff = (request.headers.get("x-forwarded-for") or "").strip()
        if xff:
            parts = [p.strip() for p in xff.split(",") if p.strip()]
            if parts:
                # Render appends the real client IP at the rightmost trusted hop; pick rightmost when on Render
                return parts[-1] if os.getenv("RENDER", "").strip().lower() == "true" else parts[0]
        real_ip = (request.headers.get("x-real-ip") or "").strip()
        if real_ip:
            return real_ip
    if request is not None and getattr(request, "client", None) and getattr(request.client, "host", None):
        return request.client.host
    return "unknown"


def get_owner_passcode() -> str:
    return os.getenv("OWNER_PASSCODE", "").strip()


def is_auth_enabled() -> bool:
    if get_owner_passcode():
        return True
    # Fail closed in production Render deployments even if OWNER_PASSCODE is omitted
    return os.getenv("RENDER", "").strip().lower() == "true"


def invalidate_user_auth_cache(user_id: int | None = None) -> None:
    with _user_auth_lock:
        if user_id is None:
            _user_auth_cache.clear()
        else:
            _user_auth_cache.pop(int(user_id), None)


def fetch_live_user_auth_state(user_id: int) -> dict | None:
    """Fetch live user token_version, status, and role from DB (short TTL cache, invalidated on security mutations)."""
    if os.getenv("PYTEST_CURRENT_TEST"):
        return None
    uid = int(user_id)
    now = time.time()
    with _user_auth_lock:
        cached = _user_auth_cache.get(uid)
        if cached and (now - cached[0]) < _USER_AUTH_CACHE_TTL:
            return cached[1]
    try:
        from db import get_conn

        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT COALESCE(token_version, 1), COALESCE(status, 'active'),
                       LOWER(TRIM(COALESCE(role, 'store_owner'))), COALESCE(email, ''), COALESCE(full_name, '')
                FROM whatsflow_users
                WHERE id = %s
                LIMIT 1
                """,
                (uid,),
            )
            row = cur.fetchone()
        state = (
            {
                "exists": True,
                "token_version": int(row[0] or 1),
                "status": (row[1] or "active").strip().lower(),
                "role": (row[2] or "store_owner").strip().lower(),
                "email": (row[3] or "").strip().lower(),
                "full_name": (row[4] or "").strip(),
            }
            if row
            else {"exists": False}
        )
    except Exception:
        return None
    with _user_auth_lock:
        if len(_user_auth_cache) > 2048:
            _user_auth_cache.clear()
        _user_auth_cache[uid] = (now, state)
    return state


def create_signed_state(purpose: str, data: dict, ttl_seconds: int = 900) -> str:
    """Create a short-lived HMAC-signed token for OAuth states and public per-call voice sessions."""
    now = int(time.time())
    return _sign_payload(
        {
            "purpose": purpose,
            "data": data,
            "nonce": secrets.token_hex(8),
            "iat": now,
            "exp": now + max(30, int(ttl_seconds)),
        }
    )


def verify_signed_state(token: str | None, expected_purpose: str) -> dict | None:
    """Verify an HMAC-signed state token created by create_signed_state."""
    if not token or "." not in token:
        return None
    b64, sig = token.split(".", 1)
    expected_sig = hmac.new(_signing_key(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return None
    try:
        padding = "=" * (-len(b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(b64 + padding).decode("utf-8"))
        if payload.get("purpose") != expected_purpose:
            return None
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        data = payload.get("data")
        return data if isinstance(data, dict) else None
    except Exception:
        return None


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


def _resolve_verified_payload(token: str | None) -> dict | None:
    payload = decode_token(token)
    if not payload:
        return None
    if payload.get("user_id") is not None:
        live = fetch_live_user_auth_state(int(payload["user_id"]))
        if live is not None:
            if not live.get("exists"):
                return None
            if live.get("status") not in ("active", "approved"):
                return None
            if int(live.get("token_version", 1)) != int(payload.get("tv", 1) or 1):
                return None
            payload = {
                **payload,
                "role": live.get("role") or payload.get("role"),
                "email": live.get("email") or payload.get("email"),
                "full_name": live.get("full_name") if live.get("full_name") is not None else payload.get("full_name"),
            }
    return payload


def verify_owner_token(token: str | None) -> bool:
    if not is_auth_enabled():
        return True
    return _resolve_verified_payload(token) is not None


def get_auth_actor(authorization: str | None = Header(default=None)) -> dict:
    """Return the signed-in SaaS user if using a user token, or master owner context otherwise."""
    payload = _resolve_verified_payload(extract_bearer_token(authorization))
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
    with _rate_lock:
        _prune_rate_bucket(_login_attempts, now, window)
        recent = [t for t in _login_attempts[client_ip] if now - t < window]
        _login_attempts[client_ip] = recent
        if len(recent) >= 10:
            raise HTTPException(
                status_code=429,
                detail="Too many failed unlock attempts. Please wait 5 minutes and try again.",
            )

    if not hmac.compare_digest(passcode.strip(), expected):
        with _rate_lock:
            _login_attempts[client_ip].append(now)
        raise HTTPException(status_code=401, detail="Incorrect passcode.")

    with _rate_lock:
        _login_attempts[client_ip].clear()
    return create_owner_token()


def check_demo_rate_limit(client_ip: str) -> None:
    """Protect Gemini tokens on the public demo sandbox (max 15 requests/hour per IP)."""
    now = time.time()
    window = 3600.0
    with _rate_lock:
        _prune_rate_bucket(_demo_requests, now, window)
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
    with _rate_lock:
        _prune_rate_bucket(_widget_requests, now, window)
        recent = [t for t in _widget_requests[client_ip] if now - t < window]
        _widget_requests[client_ip] = recent
        if len(recent) >= PUBLIC_WIDGET_RATE_LIMIT_PER_HOUR:
            raise HTTPException(
                status_code=429,
                detail="You have sent too many messages in a short time. Please wait a couple of minutes or click 'Chat on WhatsApp' below to continue with our team.",
            )
        _widget_requests[client_ip].append(now)
