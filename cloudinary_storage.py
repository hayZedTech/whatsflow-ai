import hashlib
import os
import time
from urllib.parse import urlparse
import httpx
from dotenv import load_dotenv

load_dotenv()


def _get_cloudinary_credentials() -> tuple[str, str, str] | None:
    """Resolve (cloud_name, api_key, api_secret) from env vars or CLOUDINARY_URL."""
    cloud_url = os.getenv("CLOUDINARY_URL", "").strip()
    if cloud_url.startswith("cloudinary://"):
        parsed = urlparse(cloud_url)
        if parsed.hostname and parsed.username and parsed.password:
            return parsed.hostname, parsed.username, parsed.password

    cloud_name = os.getenv("CLOUDINARY_CLOUD_NAME", "").strip()
    api_key = os.getenv("CLOUDINARY_API_KEY", "").strip()
    api_secret = os.getenv("CLOUDINARY_API_SECRET", "").strip()
    if cloud_name and api_key and api_secret:
        return cloud_name, api_key, api_secret
    return None


def is_cloudinary_configured() -> bool:
    return _get_cloudinary_credentials() is not None


def upload_to_cloudinary(
    file_bytes: bytes,
    filename: str = "file",
    folder: str = "uploads",
    resource_type: str = "auto",
) -> str | None:
    """Upload bytes to Cloudinary inside the isolated app folder and return secure_url."""
    creds = _get_cloudinary_credentials()
    if not creds or not file_bytes:
        return None
    cloud_name, api_key, api_secret = creds
    app_folder = (os.getenv("CLOUDINARY_APP_FOLDER", "whatsflow-ai") or "whatsflow-ai").strip().strip("/")
    sub = (folder or "").strip().strip("/")
    if sub.startswith(f"{app_folder}/") or sub == app_folder:
        target_folder = sub
    elif sub:
        target_folder = f"{app_folder}/{sub}"
    else:
        target_folder = app_folder

    timestamp = str(int(time.time()))
    to_sign = f"folder={target_folder}&timestamp={timestamp}{api_secret}"
    signature = hashlib.sha1(to_sign.encode("utf-8")).hexdigest()

    url = f"https://api.cloudinary.com/v1_1/{cloud_name}/{resource_type}/upload"
    try:
        res = httpx.post(
            url,
            data={
                "api_key": api_key,
                "timestamp": timestamp,
                "folder": target_folder,
                "signature": signature,
            },
            files={"file": (filename or "upload", file_bytes)},
            timeout=30,
        )
        if res.status_code in (200, 201):
            return res.json().get("secure_url")
    except Exception:
        return None
    return None


def _extract_cloudinary_public_id(media_url: str) -> tuple[str, str] | None:
    """Extract (resource_type, public_id) from a Cloudinary secure_url."""
    raw = (media_url or "").strip()
    if not raw or "res.cloudinary.com" not in raw:
        return None
    try:
        parsed = urlparse(raw)
        parts = [p for p in parsed.path.split("/") if p]
        # Path shape: /<cloud_name>/<resource_type>/upload/[v1234/]<folder/file.ext>
        if len(parts) < 4 or parts[2] != "upload":
            return None
        resource_type = parts[1]
        if resource_type not in ("image", "video", "raw"):
            resource_type = "image"
        rest = parts[3:]
        if rest and rest[0].startswith("v") and rest[0][1:].isdigit():
            rest = rest[1:]
        if not rest:
            return None
        joined = "/".join(rest)
        if resource_type != "raw" and "." in rest[-1]:
            joined = joined.rsplit(".", 1)[0]
        return resource_type, joined
    except Exception:
        return None


def delete_from_cloudinary(media_url: str) -> bool:
    """Delete an uploaded asset from Cloudinary by its secure_url (best-effort, never raises)."""
    creds = _get_cloudinary_credentials()
    extracted = _extract_cloudinary_public_id(media_url)
    if not creds or not extracted:
        return False
    cloud_name, api_key, api_secret = creds
    resource_type, public_id = extracted
    timestamp = str(int(time.time()))
    to_sign = f"public_id={public_id}&timestamp={timestamp}{api_secret}"
    signature = hashlib.sha1(to_sign.encode("utf-8")).hexdigest()
    url = f"https://api.cloudinary.com/v1_1/{cloud_name}/{resource_type}/destroy"
    try:
        res = httpx.post(
            url,
            data={
                "api_key": api_key,
                "timestamp": timestamp,
                "public_id": public_id,
                "signature": signature,
            },
            timeout=20,
        )
        return res.status_code in (200, 201)
    except Exception:
        return False
