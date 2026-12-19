import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import threading
import time
from collections import defaultdict
from typing import Literal, Optional
from xml.sax.saxutils import escape as xml_escape
import httpx
from dotenv import load_dotenv
from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
import auth
from catalog_rag import ingest_catalog_pdf, ingest_catalog_text
from cloudinary_storage import upload_to_cloudinary
from db import (
    DEFAULT_ROLE_PERMISSIONS,
    ensure_schema_updates,
    format_escalation_phones,
    get_conn,
    normalize_phone,
    parse_escalation_phones,
)
from sales_agent import (
    analyze_whatsapp_attachment,
    fetch_live_business_data,
    handle_demo_whatsapp_message,
    handle_whatsapp_message,
    resolve_live_sources,
    save_message,
    transcribe_whatsapp_audio,
)

load_dotenv()
WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "whatsflow_verify_123")
WHATSAPP_ACCESS_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip()
PAYSTACK_SECRET_KEY = os.getenv("PAYSTACK_SECRET_KEY", "").strip()

AiTone = Literal["friendly_lagos", "playful", "informal", "formal", "concise", "luxury", "developer_technical"]
PaymentMode = Literal["bank_transfer", "paystack", "flutterwave", "paystack_and_transfer", "cash_on_delivery"]

_is_render = os.getenv("RENDER", "").strip().lower() == "true"
_enable_docs_env = os.getenv("ENABLE_API_DOCS", "").strip().lower()
_show_api_docs = (_enable_docs_env == "true") if _enable_docs_env else (not _is_render)

app = FastAPI(
    title="WhatsFlow AI: Multi-Tenant WhatsApp Sales API",
    docs_url="/docs" if _show_api_docs else None,
    redoc_url="/redoc" if _show_api_docs else None,
    openapi_url="/openapi.json" if _show_api_docs else None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000", "*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class LiveApiSourceItem(BaseModel):
    name: str = Field(..., min_length=1)
    url: str = Field(..., min_length=4)
    description: Optional[str] = None


class LiveApiConfigUpdate(BaseModel):
    live_api_sources: list[LiveApiSourceItem] = Field(default_factory=list)
    live_api_key: Optional[str] = None
    developer_pin: Optional[str] = None


class StaffCreateRequest(BaseModel):
    full_name: str = Field(..., min_length=1)
    phone: str = Field(..., min_length=6)
    role: str = Field(default="cashier", min_length=2)


class StaffUpdateRequest(BaseModel):
    full_name: Optional[str] = None
    phone: Optional[str] = None
    role: Optional[str] = None


class RolePermissionsUpdateRequest(BaseModel):
    role: str = Field(..., min_length=2)
    permissions: list[str] = Field(default_factory=list)
    ai_tone: AiTone = "friendly_lagos"


class PinVerifyRequest(BaseModel):
    pin_type: Literal["staff", "developer"]
    pin: str = Field(..., min_length=1)


class PinUpdateRequest(BaseModel):
    pin_type: Literal["staff", "developer"]
    current_pin: Optional[str] = None
    new_pin: str = Field(default="")


class BusinessCreate(BaseModel):
    name: str = Field(..., min_length=2)
    industry: str = "retail"
    whatsapp_phone_id: Optional[str] = None
    welcome_message: str = "Hello! How can I help you today?"
    ai_tone: AiTone = "friendly_lagos"
    escalation_phone: Optional[str] = None
    payment_mode: PaymentMode = "bank_transfer"
    bank_details: Optional[str] = None
    assistant_name: Optional[str] = None
    business_summary: Optional[str] = None
    escalation_stages: str = "serious_buyer,urgent_or_complaint,human_requested"
    live_products_url: Optional[str] = None
    live_sales_url: Optional[str] = None
    live_api_key: Optional[str] = None
    live_api_sources: Optional[list[LiveApiSourceItem]] = None
    developer_pin: Optional[str] = None
    owner_name: str = Field(..., min_length=2)
    owner_phone: Optional[str] = None


class BusinessSettingsUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2)
    industry: Optional[str] = None
    ai_tone: AiTone = "friendly_lagos"
    welcome_message: str = Field(..., min_length=2)
    escalation_phone: Optional[str] = None
    whatsapp_phone_id: Optional[str] = None
    payment_mode: PaymentMode = "bank_transfer"
    bank_details: Optional[str] = None
    assistant_name: Optional[str] = None
    business_summary: Optional[str] = None
    escalation_stages: Optional[str] = None
    auto_remind_hours: Optional[int] = Field(default=None, ge=0, le=23)
    live_products_url: Optional[str] = None
    live_sales_url: Optional[str] = None
    live_api_key: Optional[str] = None
    live_api_sources: Optional[list[LiveApiSourceItem]] = None
    developer_pin: Optional[str] = None
    owner_name: str = Field(..., min_length=2)
    owner_phone: Optional[str] = None


class AiToggleRequest(BaseModel):
    customer_phone: str = Field(..., min_length=6)
    ai_paused: bool


class RenameChatRequest(BaseModel):
    customer_phone: str = Field(..., min_length=6)
    customer_name: str = Field(default="")


class CatalogTextRequest(BaseModel):
    filename: str = "price_list.txt"
    raw_text: str = Field(..., min_length=10)


class EscalationLearnRequest(BaseModel):
    answer: str = Field(..., min_length=2)
    question: Optional[str] = None
    resolve: bool = True


class SimulateChatRequest(BaseModel):
    business_id: int = 1
    customer_phone: str = Field(..., min_length=6)
    message: str = Field(..., min_length=1)


class ManualReplyRequest(BaseModel):
    customer_phone: str = Field(..., min_length=6)
    message: str = Field(..., min_length=1)


class OrderStatusUpdate(BaseModel):
    payment_status: Literal["pending", "paid", "fulfilled", "cancelled"]


class AuthLoginRequest(BaseModel):
    passcode: str = Field(..., min_length=1)


class UserRegisterRequest(BaseModel):
    email: str = Field(..., min_length=4)
    password: str = Field(..., min_length=6)
    full_name: str = Field(default="")


class UserLoginEmailRequest(BaseModel):
    email: str = Field(..., min_length=4)
    password: str = Field(..., min_length=1)


class CustomPermissionCreateRequest(BaseModel):
    label: str = Field(..., min_length=2)
    description: str = Field(default="")


class BusinessMemberAddRequest(BaseModel):
    email: str = Field(..., min_length=4)
    role: Literal["owner", "agent"] = "agent"
    full_name: Optional[str] = None
    password: Optional[str] = None


class DemoChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=500)
    ai_tone: AiTone = "friendly_lagos"
    history: list[dict] = Field(default_factory=list)


def send_whatsapp_cloud_reply(phone_number_id: str, to_phone: str, text: str) -> bool:
    token = os.getenv("WHATSAPP_ACCESS_TOKEN", WHATSAPP_ACCESS_TOKEN).strip()
    if not token:
        return False
    url = f"https://graph.facebook.com/v21.0/{phone_number_id}/messages"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    payload = {
        "messaging_product": "whatsapp",
        "to": to_phone.lstrip("+").strip(),
        "type": "text",
        "text": {"body": text},
    }
    for attempt in range(2):
        try:
            res = httpx.post(url, json=payload, headers=headers, timeout=15)
            if res.status_code in (200, 201):
                return True
            if res.status_code < 500 or attempt == 1:
                return False
        except Exception:
            if attempt == 1:
                return False
        time.sleep(0.8)
    return False


def mark_whatsapp_message_read(phone_number_id: str, message_id: str) -> bool:
    """Send Meta read receipt so the customer sees blue double-ticks (✓✓)."""
    token = os.getenv("WHATSAPP_ACCESS_TOKEN", WHATSAPP_ACCESS_TOKEN).strip()
    if not token or not phone_number_id or not message_id:
        return False
    url = f"https://graph.facebook.com/v21.0/{phone_number_id}/messages"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    payload = {
        "messaging_product": "whatsapp",
        "status": "read",
        "message_id": message_id,
    }
    try:
        res = httpx.post(url, json=payload, headers=headers, timeout=8)
        return res.status_code in (200, 201)
    except Exception:
        return False


def _dispatch_escalation_whatsapp(result: dict, fallback_phone_id: str | None = None) -> bool:
    """Send a proactive WhatsApp alert to all configured escalation phone numbers when triggered."""
    alert = result.get("escalation_alert")
    if not alert:
        return False
    target_phones = alert.get("target_phones") or parse_escalation_phones(alert.get("target_phone"))
    phone_id = (alert.get("whatsapp_phone_id") or fallback_phone_id or "").strip()
    if not target_phones or not phone_id:
        result["escalation_sent"] = False
        return False
    results = [send_whatsapp_cloud_reply(phone_id, phone, alert["message"]) for phone in target_phones]
    sent = any(results)
    result["escalation_sent"] = sent
    if sent and alert.get("escalation_id"):
        try:
            with get_conn() as conn, conn.cursor() as cur:
                cur.execute(
                    "UPDATE whatsflow_escalations SET whatsapp_sent = TRUE WHERE id = %s",
                    (alert["escalation_id"],),
                )
        except Exception:
            pass
    return sent


def download_whatsapp_media(media_id: str) -> tuple[bytes, str] | None:
    """Fetch audio/media bytes from Meta WhatsApp Cloud API."""
    token = os.getenv("WHATSAPP_ACCESS_TOKEN", WHATSAPP_ACCESS_TOKEN).strip()
    if not token or not media_id:
        return None
    headers = {"Authorization": f"Bearer {token}"}
    meta_res = httpx.get(f"https://graph.facebook.com/v21.0/{media_id}", headers=headers, timeout=15)
    if meta_res.status_code != 200:
        return None
    info = meta_res.json()
    media_url = info.get("url")
    mime_type = (info.get("mime_type") or "audio/ogg").split(";")[0].strip()
    if not media_url:
        return None
    file_res = httpx.get(media_url, headers=headers, timeout=25)
    if file_res.status_code != 200:
        return None
    return file_res.content, mime_type


def is_chat_ai_paused(business_id: int, customer_phone: str) -> bool:
    ensure_schema_updates()
    norm = normalize_phone(customer_phone)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT ai_paused FROM whatsflow_chat_states WHERE business_id = %s AND customer_phone = %s",
            (business_id, norm),
        )
        row = cur.fetchone()
    return bool(row[0]) if row else False


def mark_order_paid_from_paystack(order_id: int) -> dict | None:
    sql = """
        UPDATE whatsflow_orders o
        SET payment_status = 'paid'
        FROM whatsflow_businesses b
        WHERE o.id = %s AND b.id = o.business_id
        RETURNING o.id, o.business_id, o.customer_phone, o.customer_name, o.item_summary, o.amount_ngn, b.name, b.whatsapp_phone_id
    """
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(sql, (order_id,))
        row = cur.fetchone()
    if not row:
        return None
    return {
        "order_id": row[0],
        "business_id": row[1],
        "customer_phone": row[2],
        "customer_name": row[3],
        "item_summary": row[4],
        "amount_ngn": float(row[5] or 0),
        "business_name": row[6],
        "whatsapp_phone_id": row[7],
    }


@app.get("/health", tags=["System"])
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/v1/auth/status", tags=["Auth"])
def get_auth_status(authorization: Optional[str] = Header(default=None)) -> dict:
    mode = auth.get_app_mode()
    actor = auth.get_auth_actor(authorization)
    user_info = (
        {
            "id": actor["user_id"],
            "email": actor["email"],
            "full_name": actor["full_name"],
            "role": actor["role"],
        }
        if actor["user_id"] is not None
        else None
    )
    return {
        "app_mode": mode,
        "auth_enabled": auth.is_auth_enabled(),
        "authenticated": auth.is_owner_authenticated(authorization),
        "demo_available": mode == "demo",
        "user": user_info,
    }


@app.post("/api/v1/auth/login", tags=["Auth"])
def owner_login(payload: AuthLoginRequest, request: Request) -> dict:
    client_ip = request.client.host if request.client else "unknown"
    token = auth.verify_passcode_with_rate_limit(payload.passcode, client_ip)
    return {
        "token": token,
        "authenticated": True,
        "app_mode": auth.get_app_mode(),
    }


@app.post("/api/v1/auth/register", tags=["Auth"])
def register_user(payload: UserRegisterRequest) -> dict:
    """Create a new SaaS user account with email + password."""
    ensure_schema_updates()
    clean_email = payload.email.strip().lower()
    if "@" not in clean_email or "." not in clean_email.split("@", 1)[-1]:
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    pw_hash = auth.hash_password(payload.password)
    clean_name = payload.full_name.strip() or clean_email.split("@", 1)[0]
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM whatsflow_users WHERE email = %s", (clean_email,))
        if cur.fetchone():
            raise HTTPException(status_code=409, detail="An account with this email already exists.")
        cur.execute(
            """
            INSERT INTO whatsflow_users (email, full_name, password_hash, role)
            VALUES (%s, %s, %s, 'owner')
            RETURNING id, email, full_name, role
            """,
            (clean_email, clean_name, pw_hash),
        )
        row = cur.fetchone()
    token = auth.create_user_token(row[0], row[1], row[3], row[2] or "")
    return {
        "token": token,
        "authenticated": True,
        "app_mode": auth.get_app_mode(),
        "user": {"id": row[0], "email": row[1], "full_name": row[2], "role": row[3]},
    }


@app.post("/api/v1/auth/login-email", tags=["Auth"])
def login_with_email(payload: UserLoginEmailRequest) -> dict:
    """Sign in with email + password."""
    ensure_schema_updates()
    clean_email = payload.email.strip().lower()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, email, full_name, password_hash, role FROM whatsflow_users WHERE email = %s",
            (clean_email,),
        )
        row = cur.fetchone()
    if not row or not auth.verify_password(payload.password, row[3]):
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    token = auth.create_user_token(row[0], row[1], row[4], row[2] or "")
    return {
        "token": token,
        "authenticated": True,
        "app_mode": auth.get_app_mode(),
        "user": {"id": row[0], "email": row[1], "full_name": row[2], "role": row[4]},
    }


@app.post("/api/v1/demo/chat", tags=["Public Demo Sandbox"])
async def demo_sandbox_chat(payload: DemoChatRequest, request: Request) -> dict:
    if auth.get_app_mode() != "demo":
        raise HTTPException(status_code=403, detail="Public demo sandbox is disabled in private mode.")
    client_ip = request.client.host if request.client else "unknown"
    auth.check_demo_rate_limit(client_ip)
    try:
        return await asyncio.to_thread(
            handle_demo_whatsapp_message,
            payload.message.strip(),
            payload.history,
            payload.ai_tone,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Demo AI failed: {exc}") from exc


@app.get("/api/v1/businesses", tags=["Businesses"], dependencies=[Depends(auth.require_owner)])
def list_businesses(actor: dict = Depends(auth.get_auth_actor)) -> list[dict]:
    ensure_schema_updates()
    uid = actor.get("user_id")
    with get_conn() as conn, conn.cursor() as cur:
        if uid is not None:
            cur.execute(
                """
                SELECT id, name, industry, whatsapp_phone_id, welcome_message,
                       COALESCE(ai_tone, 'friendly_lagos'), escalation_phone,
                       COALESCE(payment_mode, 'bank_transfer'), bank_details, created_at,
                       COALESCE(assistant_name, ''), COALESCE(business_summary, ''),
                       COALESCE(escalation_stages, 'serious_buyer,urgent_or_complaint,human_requested'),
                       COALESCE(auto_remind_hours, 0),
                       COALESCE(live_products_url, ''),
                       COALESCE(live_sales_url, ''),
                       live_api_key,
                       COALESCE(live_api_sources, ''),
                       staff_pin_hash,
                       developer_pin_hash,
                       COALESCE(owner_name, '')
                FROM whatsflow_businesses
                WHERE owner_user_id = %s
                   OR id IN (SELECT business_id FROM whatsflow_business_members WHERE user_id = %s)
                ORDER BY id ASC
                """,
                (uid, uid),
            )
        else:
            cur.execute(
                """
                SELECT id, name, industry, whatsapp_phone_id, welcome_message,
                       COALESCE(ai_tone, 'friendly_lagos'), escalation_phone,
                       COALESCE(payment_mode, 'bank_transfer'), bank_details, created_at,
                       COALESCE(assistant_name, ''), COALESCE(business_summary, ''),
                       COALESCE(escalation_stages, 'serious_buyer,urgent_or_complaint,human_requested'),
                       COALESCE(auto_remind_hours, 0),
                       COALESCE(live_products_url, ''),
                       COALESCE(live_sales_url, ''),
                       live_api_key,
                       COALESCE(live_api_sources, ''),
                       staff_pin_hash,
                       developer_pin_hash,
                       COALESCE(owner_name, '')
                FROM whatsflow_businesses
                ORDER BY id ASC
                """
            )
        rows = cur.fetchall()
    return [
        {
            "id": r[0],
            "name": r[1],
            "industry": r[2],
            "has_whatsapp_phone": bool(r[3]),
            "whatsapp_phone_id": None,
            "welcome_message": r[4],
            "ai_tone": r[5],
            "escalation_phone": r[6],
            "payment_mode": r[7],
            "bank_details": r[8],
            "created_at": r[9].isoformat() if r[9] else None,
            "assistant_name": r[10],
            "business_summary": r[11],
            "escalation_stages": r[12],
            "auto_remind_hours": int(r[13] or 0),
            "live_products_url": r[14] or None,
            "live_sales_url": r[15] or None,
            "has_live_api_key": bool(r[16]),
            "live_api_sources": resolve_live_sources(r[17], r[14], r[15]),
            "has_staff_pin": bool(r[18]),
            "has_developer_pin": bool(r[19]),
            "owner_name": r[20],
        }
        for r in rows
    ]


@app.post("/api/v1/businesses", tags=["Businesses"], dependencies=[Depends(auth.require_owner)])
def create_business(payload: BusinessCreate, actor: dict = Depends(auth.get_auth_actor)) -> dict:
    ensure_schema_updates()
    uid = actor.get("user_id")
    owner_clean = payload.owner_name.strip()
    if len(owner_clean) < 2:
        raise HTTPException(status_code=422, detail="Business Owner Name must be at least 2 characters.")
    sources_json = (
        json.dumps([s.model_dump() for s in payload.live_api_sources])
        if payload.live_api_sources is not None
        else None
    )
    sql = """
        INSERT INTO whatsflow_businesses (name, industry, whatsapp_phone_id, welcome_message, ai_tone, escalation_phone, payment_mode, bank_details, assistant_name, business_summary, escalation_stages, owner_user_id, live_products_url, live_sales_url, live_api_key, live_api_sources, owner_name)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id, name, industry, whatsapp_phone_id, welcome_message, ai_tone, escalation_phone, payment_mode, bank_details, created_at, COALESCE(assistant_name, ''), COALESCE(business_summary, ''), COALESCE(escalation_stages, 'serious_buyer,urgent_or_complaint,human_requested'), COALESCE(auto_remind_hours, 0), COALESCE(live_products_url, ''), COALESCE(live_sales_url, ''), live_api_key, COALESCE(live_api_sources, ''), COALESCE(owner_name, '')
    """
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                sql,
                (
                    payload.name,
                    payload.industry,
                    payload.whatsapp_phone_id,
                    payload.welcome_message,
                    payload.ai_tone,
                    format_escalation_phones(payload.escalation_phone),
                    payload.payment_mode,
                    payload.bank_details,
                    payload.assistant_name or None,
                    payload.business_summary or None,
                    payload.escalation_stages or "serious_buyer,urgent_or_complaint,human_requested",
                    uid,
                    (payload.live_products_url or "").strip() or None,
                    (payload.live_sales_url or "").strip() or None,
                    (payload.live_api_key or "").strip() or None,
                    sources_json,
                    owner_clean,
                ),
            )
            r = cur.fetchone()
            if uid is not None and r:
                cur.execute(
                    """
                    INSERT INTO whatsflow_business_members (business_id, user_id, role)
                    VALUES (%s, %s, 'owner')
                    ON CONFLICT (business_id, user_id) DO NOTHING
                    """,
                    (r[0], uid),
                )
            if r:
                owner_phone_clean = normalize_phone(payload.owner_phone) if (payload.owner_phone or "").strip() else ""
                cur.execute(
                    """
                    INSERT INTO whatsflow_staff (business_id, full_name, phone, role)
                    VALUES (%s, %s, %s, 'owner')
                    ON CONFLICT (business_id, phone) DO NOTHING
                    """,
                    (r[0], owner_clean, owner_phone_clean),
                )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "id": r[0],
        "name": r[1],
        "industry": r[2],
        "has_whatsapp_phone": bool(r[3]),
        "whatsapp_phone_id": None,
        "welcome_message": r[4],
        "ai_tone": r[5],
        "escalation_phone": r[6],
        "payment_mode": r[7],
        "bank_details": r[8],
        "created_at": r[9].isoformat() if r[9] else None,
        "assistant_name": r[10],
        "business_summary": r[11],
        "escalation_stages": r[12],
        "auto_remind_hours": int(r[13] or 0),
        "live_products_url": r[14] or None,
        "live_sales_url": r[15] or None,
        "has_live_api_key": bool(r[16]),
        "live_api_sources": resolve_live_sources(r[17], r[14], r[15]),
        "owner_name": r[18],
    }


@app.get("/api/v1/businesses/{business_id}/members", tags=["Team"], dependencies=[Depends(auth.require_owner)])
def list_business_members(business_id: int) -> list[dict]:
    """List staff & owner members assigned to this business."""
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT u.id, u.email, COALESCE(u.full_name, ''), m.role, m.created_at
            FROM whatsflow_business_members m
            JOIN whatsflow_users u ON u.id = m.user_id
            WHERE m.business_id = %s
            ORDER BY m.created_at ASC
            """,
            (business_id,),
        )
        rows = cur.fetchall()
    return [
        {
            "user_id": r[0],
            "email": r[1],
            "full_name": r[2],
            "role": r[3],
            "created_at": r[4].isoformat() if r[4] else None,
        }
        for r in rows
    ]


@app.post("/api/v1/businesses/{business_id}/members", tags=["Team"], dependencies=[Depends(auth.require_owner)])
def add_business_member(business_id: int, payload: BusinessMemberAddRequest) -> dict:
    """Invite or attach a staff member/owner to this business by email."""
    ensure_schema_updates()
    clean_email = payload.email.strip().lower()
    if "@" not in clean_email:
        raise HTTPException(status_code=400, detail="Valid email is required.")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, email, COALESCE(full_name, '') FROM whatsflow_users WHERE email = %s", (clean_email,))
        u = cur.fetchone()
        if not u:
            if not payload.password or len(payload.password) < 6:
                raise HTTPException(
                    status_code=404,
                    detail="User not found. Provide an initial password (6+ chars) to create their staff account.",
                )
            pw_hash = auth.hash_password(payload.password)
            c_name = (payload.full_name or "").strip() or clean_email.split("@", 1)[0]
            cur.execute(
                """
                INSERT INTO whatsflow_users (email, full_name, password_hash, role)
                VALUES (%s, %s, %s, %s)
                RETURNING id, email, COALESCE(full_name, '')
                """,
                (clean_email, c_name, pw_hash, payload.role),
            )
            u = cur.fetchone()
        cur.execute(
            """
            INSERT INTO whatsflow_business_members (business_id, user_id, role)
            VALUES (%s, %s, %s)
            ON CONFLICT (business_id, user_id) DO UPDATE SET role = EXCLUDED.role
            RETURNING created_at
            """,
            (business_id, u[0], payload.role),
        )
        m_row = cur.fetchone()
    return {
        "user_id": u[0],
        "email": u[1],
        "full_name": u[2],
        "role": payload.role,
        "created_at": m_row[0].isoformat() if m_row and m_row[0] else None,
    }


@app.delete("/api/v1/businesses/{business_id}/members/{user_id}", tags=["Team"], dependencies=[Depends(auth.require_owner)])
def remove_business_member(business_id: int, user_id: int) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "DELETE FROM whatsflow_business_members WHERE business_id = %s AND user_id = %s RETURNING user_id",
            (business_id, user_id),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Team member not found.")
    return {"removed_user_id": row[0]}


@app.delete("/api/v1/businesses/{business_id}", tags=["Businesses"], dependencies=[Depends(auth.require_owner)])
def delete_business(business_id: int) -> dict:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM whatsflow_catalog_chunks WHERE business_id = %s", (business_id,))
        cur.execute("DELETE FROM whatsflow_chat_states WHERE business_id = %s", (business_id,))
        cur.execute("DELETE FROM whatsflow_messages WHERE business_id = %s", (business_id,))
        cur.execute("DELETE FROM whatsflow_orders WHERE business_id = %s", (business_id,))
        cur.execute("DELETE FROM whatsflow_staff WHERE business_id = %s", (business_id,))
        cur.execute("DELETE FROM whatsflow_role_permissions WHERE business_id = %s", (business_id,))
        cur.execute("DELETE FROM whatsflow_custom_permissions WHERE business_id = %s", (business_id,))
        cur.execute("DELETE FROM whatsflow_businesses WHERE id = %s RETURNING id, name", (business_id,))
        deleted = cur.fetchone()
    if not deleted:
        raise HTTPException(status_code=404, detail="Business not found.")
    return {"deleted_id": deleted[0], "name": deleted[1]}


def _require_developer_pin_if_set(business_id: int, provided_pin: str | None) -> None:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT developer_pin_hash FROM whatsflow_businesses WHERE id = %s", (business_id,))
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Business not found.")
    pin_hash = row[0]
    if pin_hash and not auth.verify_password((provided_pin or "").strip(), pin_hash):
        raise HTTPException(
            status_code=403,
            detail="Developer PIN required to update WhatsApp Phone ID or Live Database API settings.",
        )


@app.patch("/api/v1/businesses/{business_id}/settings", tags=["Businesses"], dependencies=[Depends(auth.require_owner)])
def update_business_settings(business_id: int, payload: BusinessSettingsUpdate) -> dict:
    ensure_schema_updates()
    if payload.owner_name is not None and len(payload.owner_name.strip()) < 2:
        raise HTTPException(status_code=422, detail="Business Owner Name must be at least 2 characters.")
    if (payload.whatsapp_phone_id or "").strip() or (payload.live_api_key or "").strip():
        _require_developer_pin_if_set(business_id, payload.developer_pin)
    sources_json = (
        json.dumps([s.model_dump() for s in payload.live_api_sources])
        if payload.live_api_sources is not None
        else None
    )
    sql = """
        UPDATE whatsflow_businesses
        SET name = COALESCE(NULLIF(%s, ''), name),
            industry = COALESCE(NULLIF(%s, ''), industry),
            ai_tone = %s,
            welcome_message = %s,
            escalation_phone = %s,
            whatsapp_phone_id = COALESCE(NULLIF(%s, ''), whatsapp_phone_id),
            payment_mode = %s,
            bank_details = %s,
            assistant_name = %s,
            business_summary = %s,
            escalation_stages = COALESCE(%s, escalation_stages),
            auto_remind_hours = COALESCE(%s, auto_remind_hours),
            live_products_url = %s,
            live_sales_url = %s,
            live_api_key = COALESCE(NULLIF(%s, ''), live_api_key),
            live_api_sources = COALESCE(%s, live_api_sources),
            owner_name = %s
        WHERE id = %s
        RETURNING id, name, industry, whatsapp_phone_id, welcome_message, ai_tone, escalation_phone, payment_mode, bank_details, created_at, COALESCE(assistant_name, ''), COALESCE(business_summary, ''), COALESCE(escalation_stages, 'serious_buyer,urgent_or_complaint,human_requested'), COALESCE(auto_remind_hours, 0), COALESCE(live_products_url, ''), COALESCE(live_sales_url, ''), live_api_key, COALESCE(live_api_sources, ''), staff_pin_hash, developer_pin_hash, COALESCE(owner_name, '')
    """
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                sql,
                (
                    (payload.name or "").strip(),
                    (payload.industry or "").strip(),
                    payload.ai_tone,
                    payload.welcome_message,
                    format_escalation_phones(payload.escalation_phone),
                    (payload.whatsapp_phone_id or "").strip(),
                    payload.payment_mode,
                    payload.bank_details or None,
                    payload.assistant_name or None,
                    payload.business_summary or None,
                    payload.escalation_stages,
                    payload.auto_remind_hours,
                    (payload.live_products_url or "").strip() or None,
                    (payload.live_sales_url or "").strip() or None,
                    (payload.live_api_key or "").strip(),
                    sources_json,
                    (payload.owner_name or "").strip() or None,
                    business_id,
                ),
            )
            r = cur.fetchone()
            owner_clean = (payload.owner_name or "").strip()
            if r and len(owner_clean) >= 2:
                cur.execute(
                    """
                    INSERT INTO whatsflow_staff (business_id, full_name, phone, role)
                    SELECT %s, %s, '', 'owner'
                    WHERE NOT EXISTS (
                        SELECT 1 FROM whatsflow_staff
                        WHERE business_id = %s AND LOWER(TRIM(full_name)) = LOWER(%s)
                    )
                    ON CONFLICT (business_id, phone) DO NOTHING
                    """,
                    (business_id, owner_clean, business_id, owner_clean),
                )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not r:
        raise HTTPException(status_code=404, detail="Business not found.")
    return {
        "id": r[0],
        "name": r[1],
        "industry": r[2],
        "has_whatsapp_phone": bool(r[3]),
        "whatsapp_phone_id": None,
        "welcome_message": r[4],
        "ai_tone": r[5],
        "escalation_phone": r[6],
        "payment_mode": r[7],
        "bank_details": r[8],
        "created_at": r[9].isoformat() if r[9] else None,
        "assistant_name": r[10],
        "business_summary": r[11],
        "escalation_stages": r[12],
        "auto_remind_hours": int(r[13] or 0),
        "live_products_url": r[14] or None,
        "live_sales_url": r[15] or None,
        "has_live_api_key": bool(r[16]),
        "live_api_sources": resolve_live_sources(r[17], r[14], r[15]),
        "has_staff_pin": bool(r[18]),
        "has_developer_pin": bool(r[19]),
        "owner_name": r[20],
    }


@app.patch("/api/v1/businesses/{business_id}/live-api", tags=["Businesses"], dependencies=[Depends(auth.require_owner)])
def update_business_live_api(business_id: int, payload: LiveApiConfigUpdate) -> dict:
    """Save a business's live database table endpoints & API key directly (protected by Developer PIN if set)."""
    ensure_schema_updates()
    _require_developer_pin_if_set(business_id, payload.developer_pin)
    sources_json = json.dumps([s.model_dump() for s in payload.live_api_sources])
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE whatsflow_businesses
            SET live_api_sources = %s,
                live_api_key = COALESCE(NULLIF(%s, ''), live_api_key)
            WHERE id = %s
            RETURNING id, live_api_key, COALESCE(live_api_sources, ''), COALESCE(live_products_url, ''), COALESCE(live_sales_url, '')
            """,
            (sources_json, (payload.live_api_key or "").strip(), business_id),
        )
        r = cur.fetchone()
    if not r:
        raise HTTPException(status_code=404, detail="Business not found.")
    return {
        "id": r[0],
        "has_live_api_key": bool(r[1]),
        "live_api_sources": resolve_live_sources(r[2], r[3], r[4]),
    }


@app.post("/api/v1/businesses/{business_id}/live-api/test", tags=["Businesses"], dependencies=[Depends(auth.require_owner)])
async def test_business_live_api(business_id: int) -> dict:
    """Test all configured live database table endpoints for this business."""
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT COALESCE(live_products_url, ''), COALESCE(live_sales_url, ''), COALESCE(live_api_key, ''), COALESCE(live_api_sources, '') FROM whatsflow_businesses WHERE id = %s",
            (business_id,),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Business not found.")
    sources = resolve_live_sources(row[3], row[0], row[1])
    results = []
    for src in sources:
        res = await asyncio.to_thread(fetch_live_business_data, src["url"], row[2], {"table": src["name"], "limit": 5})
        count = len(res["items"]) if isinstance(res.get("items"), list) else (1 if res.get("ok") and res.get("items") else 0)
        results.append({
            "name": src["name"],
            "url": src["url"],
            "ok": bool(res.get("ok")),
            "count": count,
            "error": res.get("error"),
        })
    return {"business_id": business_id, "results": results}


@app.get("/api/v1/businesses/{business_id}/live-api/schema", tags=["Businesses"], dependencies=[Depends(auth.require_owner)])
async def get_business_live_api_schema(business_id: int) -> dict:
    """Discover field names from each configured live database table endpoint."""
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT COALESCE(live_products_url, ''), COALESCE(live_sales_url, ''), COALESCE(live_api_key, ''), COALESCE(live_api_sources, '') FROM whatsflow_businesses WHERE id = %s",
            (business_id,),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Business not found.")
    sources = resolve_live_sources(row[3], row[0], row[1])
    if not sources:
        return {"business_id": business_id, "tables": []}

    async def _inspect(src: dict) -> dict:
        res = await asyncio.to_thread(fetch_live_business_data, src["url"], row[2], {"table": src["name"], "limit": 1})
        fields: list[str] = []
        items = res.get("items")
        if isinstance(items, list) and items and isinstance(items[0], dict):
            fields = [str(k) for k in items[0].keys()]
        elif isinstance(items, dict):
            fields = [str(k) for k in items.keys()]
        return {
            "name": src["name"],
            "description": src.get("description") or "",
            "ok": bool(res.get("ok")),
            "fields": fields,
        }

    tables = await asyncio.gather(*(_inspect(src) for src in sources))
    return {"business_id": business_id, "tables": list(tables)}


@app.get("/api/v1/businesses/{business_id}/staff", tags=["Staff & Security"], dependencies=[Depends(auth.require_owner)])
def list_staff(business_id: int) -> list[dict]:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, full_name, phone, role, created_at FROM whatsflow_staff WHERE business_id = %s ORDER BY id ASC",
            (business_id,),
        )
        rows = cur.fetchall()
    return [
        {
            "id": r[0],
            "full_name": r[1],
            "phone": r[2],
            "role": r[3],
            "created_at": r[4].isoformat() if r[4] else None,
        }
        for r in rows
    ]


@app.post("/api/v1/businesses/{business_id}/staff", tags=["Staff & Security"], dependencies=[Depends(auth.require_owner)])
def add_staff(business_id: int, payload: StaffCreateRequest) -> dict:
    ensure_schema_updates()
    norm_phone = normalize_phone(payload.phone)
    clean_name = payload.full_name.strip()
    clean_role = payload.role.strip().lower() or "cashier"
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO whatsflow_staff (business_id, full_name, phone, role)
                VALUES (%s, %s, %s, %s)
                RETURNING id, full_name, phone, role, created_at
                """,
                (business_id, clean_name, norm_phone, clean_role),
            )
            r = cur.fetchone()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Staff phone already exists for this business or invalid input.") from exc
    return {
        "id": r[0],
        "full_name": r[1],
        "phone": r[2],
        "role": r[3],
        "created_at": r[4].isoformat() if r[4] else None,
    }


@app.patch("/api/v1/businesses/{business_id}/staff/{staff_id}", tags=["Staff & Security"], dependencies=[Depends(auth.require_owner)])
def update_staff(business_id: int, staff_id: int, payload: StaffUpdateRequest) -> dict:
    ensure_schema_updates()
    norm_phone = normalize_phone(payload.phone) if payload.phone else None
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE whatsflow_staff
            SET full_name = COALESCE(NULLIF(%s, ''), full_name),
                phone = COALESCE(NULLIF(%s, ''), phone),
                role = COALESCE(NULLIF(%s, ''), role)
            WHERE id = %s AND business_id = %s
            RETURNING id, full_name, phone, role, created_at
            """,
            (
                (payload.full_name or "").strip(),
                norm_phone or "",
                (payload.role or "").strip().lower(),
                staff_id,
                business_id,
            ),
        )
        r = cur.fetchone()
    if not r:
        raise HTTPException(status_code=404, detail="Staff member not found.")
    return {
        "id": r[0],
        "full_name": r[1],
        "phone": r[2],
        "role": r[3],
        "created_at": r[4].isoformat() if r[4] else None,
    }


@app.delete("/api/v1/businesses/{business_id}/staff/{staff_id}", tags=["Staff & Security"], dependencies=[Depends(auth.require_owner)])
def delete_staff(business_id: int, staff_id: int) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM whatsflow_staff WHERE id = %s AND business_id = %s RETURNING id", (staff_id, business_id))
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Staff member not found.")
    return {"deleted_id": row[0]}


@app.get("/api/v1/businesses/{business_id}/staff/roles", tags=["Staff & Security"], dependencies=[Depends(auth.require_owner)])
def get_role_permissions(business_id: int) -> dict[str, dict]:
    ensure_schema_updates()
    roles_map: dict[str, dict] = {
        k: {
            "permissions": list(v),
            "ai_tone": "developer_technical" if k == "developer" else "friendly_lagos",
        }
        for k, v in DEFAULT_ROLE_PERMISSIONS.items()
    }
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT role, permissions, COALESCE(ai_tone, 'friendly_lagos') FROM whatsflow_role_permissions WHERE business_id = %s",
            (business_id,),
        )
        for role, raw_perms, tone in cur.fetchall():
            roles_map[role] = {
                "permissions": [p.strip() for p in (raw_perms or "").split(",") if p.strip()],
                "ai_tone": tone or "friendly_lagos",
            }
    return roles_map


@app.put("/api/v1/businesses/{business_id}/staff/roles", tags=["Staff & Security"], dependencies=[Depends(auth.require_owner)])
def save_role_permissions(business_id: int, payload: RolePermissionsUpdateRequest) -> dict:
    ensure_schema_updates()
    clean_role = payload.role.strip().lower()
    clean_perms = ",".join(p.strip() for p in payload.permissions if p.strip())
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO whatsflow_role_permissions (business_id, role, permissions, ai_tone)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (business_id, role) DO UPDATE
            SET permissions = EXCLUDED.permissions, ai_tone = EXCLUDED.ai_tone
            """,
            (business_id, clean_role, clean_perms, payload.ai_tone),
        )
    return {
        "role": clean_role,
        "permissions": [p for p in clean_perms.split(",") if p],
        "ai_tone": payload.ai_tone,
    }


@app.delete("/api/v1/businesses/{business_id}/staff/roles/{role}", tags=["Staff & Security"], dependencies=[Depends(auth.require_owner)])
def delete_custom_role(business_id: int, role: str) -> dict:
    ensure_schema_updates()
    clean_role = role.strip().lower()
    if clean_role in DEFAULT_ROLE_PERMISSIONS:
        raise HTTPException(status_code=400, detail="Default system roles cannot be deleted.")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "DELETE FROM whatsflow_role_permissions WHERE business_id = %s AND role = %s RETURNING role",
            (business_id, clean_role),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Custom role not found.")
    return {"deleted_role": row[0]}


@app.get("/api/v1/businesses/{business_id}/staff/permissions", tags=["Staff & Security"], dependencies=[Depends(auth.require_owner)])
def list_custom_permissions(business_id: int) -> list[dict]:
    """List custom business-specific permission toggles."""
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, perm_key, label, COALESCE(description, ''), created_at FROM whatsflow_custom_permissions WHERE business_id = %s ORDER BY id ASC",
            (business_id,),
        )
        rows = cur.fetchall()
    return [
        {
            "id": r[0],
            "perm_key": r[1],
            "label": r[2],
            "description": r[3],
            "created_at": r[4].isoformat() if r[4] else None,
        }
        for r in rows
    ]


@app.post("/api/v1/businesses/{business_id}/staff/permissions", tags=["Staff & Security"], dependencies=[Depends(auth.require_owner)])
def create_custom_permission(business_id: int, payload: CustomPermissionCreateRequest) -> dict:
    """Create a custom business-specific permission toggle (e.g. 'View Lab Results')."""
    ensure_schema_updates()
    clean_label = payload.label.strip()
    if len(clean_label) < 2:
        raise HTTPException(status_code=422, detail="Permission label must be at least 2 characters.")
    slug = re.sub(r"[^a-z0-9]+", "_", clean_label.lower()).strip("_") or "rule"
    perm_key = f"custom_{slug}"
    clean_desc = (payload.description or "").strip() or f"Allow this role to access or perform: {clean_label}."
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO whatsflow_custom_permissions (business_id, perm_key, label, description)
                VALUES (%s, %s, %s, %s)
                RETURNING id, perm_key, label, description, created_at
                """,
                (business_id, perm_key, clean_label, clean_desc),
            )
            r = cur.fetchone()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Custom permission with this name already exists.") from exc
    return {
        "id": r[0],
        "perm_key": r[1],
        "label": r[2],
        "description": r[3],
        "created_at": r[4].isoformat() if r[4] else None,
    }


@app.delete("/api/v1/businesses/{business_id}/staff/permissions/{perm_key}", tags=["Staff & Security"], dependencies=[Depends(auth.require_owner)])
def delete_custom_permission(business_id: int, perm_key: str) -> dict:
    """Delete a custom business-specific permission toggle."""
    ensure_schema_updates()
    clean_key = perm_key.strip().lower()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "DELETE FROM whatsflow_custom_permissions WHERE business_id = %s AND perm_key = %s RETURNING perm_key",
            (business_id, clean_key),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Custom permission not found.")
    return {"deleted_perm_key": row[0]}


@app.post("/api/v1/businesses/{business_id}/pins/verify", tags=["Staff & Security"], dependencies=[Depends(auth.require_owner)])
def verify_business_pin(business_id: int, payload: PinVerifyRequest) -> dict:
    ensure_schema_updates()
    col = "staff_pin_hash" if payload.pin_type == "staff" else "developer_pin_hash"
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {col} FROM whatsflow_businesses WHERE id = %s", (business_id,))
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Business not found.")
    if not row[0]:
        return {"verified": True, "pin_configured": False}
    if not auth.verify_password(payload.pin.strip(), row[0]):
        raise HTTPException(status_code=403, detail=f"Incorrect {payload.pin_type} PIN.")
    return {"verified": True, "pin_configured": True}


@app.put("/api/v1/businesses/{business_id}/pins", tags=["Staff & Security"], dependencies=[Depends(auth.require_owner)])
def update_business_pin(business_id: int, payload: PinUpdateRequest) -> dict:
    ensure_schema_updates()
    col = "staff_pin_hash" if payload.pin_type == "staff" else "developer_pin_hash"
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {col} FROM whatsflow_businesses WHERE id = %s", (business_id,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Business not found.")
        if row[0] and not auth.verify_password((payload.current_pin or "").strip(), row[0]):
            raise HTTPException(status_code=403, detail=f"Current {payload.pin_type} PIN is incorrect.")
        new_clean = payload.new_pin.strip()
        if new_clean and len(new_clean) < 4:
            raise HTTPException(status_code=400, detail="PIN must be at least 4 characters (or leave empty to clear).")
        new_hash = auth.hash_password(new_clean) if new_clean else None
        cur.execute(f"UPDATE whatsflow_businesses SET {col} = %s WHERE id = %s", (new_hash, business_id))
    return {"pin_type": payload.pin_type, "has_pin": bool(new_hash)}


@app.get("/api/v1/businesses/{business_id}/analytics", tags=["Analytics"], dependencies=[Depends(auth.require_owner)])
def get_business_analytics(business_id: int) -> dict:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                COUNT(*) AS total_orders,
                COALESCE(SUM(CASE WHEN payment_status IN ('paid', 'fulfilled') THEN amount_ngn ELSE 0 END), 0) AS paid_revenue,
                COALESCE(SUM(CASE WHEN payment_status = 'pending' THEN amount_ngn ELSE 0 END), 0) AS pending_revenue,
                COUNT(*) FILTER (WHERE payment_status = 'pending') AS pending_orders,
                COUNT(*) FILTER (WHERE payment_status IN ('paid', 'fulfilled')) AS completed_orders
            FROM whatsflow_orders
            WHERE business_id = %s AND deleted_at IS NULL
            """,
            (business_id,),
        )
        ord_row = cur.fetchone()

        cur.execute(
            """
            SELECT COUNT(*) AS total_messages, COUNT(DISTINCT customer_phone) AS unique_customers
            FROM whatsflow_messages
            WHERE business_id = %s AND deleted_at IS NULL
            """,
            (business_id,),
        )
        msg_row = cur.fetchone()

        cur.execute(
            "SELECT COUNT(DISTINCT filename) FROM whatsflow_catalog_chunks WHERE business_id = %s",
            (business_id,),
        )
        catalog_count = cur.fetchone()[0]

    unique_customers = int(msg_row[1] or 0)
    non_cancelled_orders = int((ord_row[3] or 0) + (ord_row[4] or 0))
    conversion_rate = round((non_cancelled_orders / unique_customers) * 100, 1) if unique_customers > 0 else 0.0

    return {
        "total_orders": int(ord_row[0] or 0),
        "paid_revenue": float(ord_row[1] or 0),
        "pending_revenue": float(ord_row[2] or 0),
        "pending_orders": int(ord_row[3] or 0),
        "completed_orders": int(ord_row[4] or 0),
        "total_messages": int(msg_row[0] or 0),
        "unique_customers": unique_customers,
        "catalog_sources": int(catalog_count or 0),
        "conversion_rate": conversion_rate,
    }


@app.get("/api/v1/businesses/{business_id}/catalog", tags=["Catalog"], dependencies=[Depends(auth.require_owner)])
def list_catalog_sources(business_id: int) -> list[dict]:
    ensure_schema_updates()
    sql = """
        SELECT filename, COUNT(*) AS chunk_count, MAX(created_at) AS updated_at, MIN(content) AS sample_preview, MAX(source_url) AS source_url
        FROM whatsflow_catalog_chunks
        WHERE business_id = %s
        GROUP BY filename
        ORDER BY MAX(created_at) DESC
    """
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(sql, (business_id,))
        rows = cur.fetchall()
    return [
        {
            "filename": r[0],
            "chunk_count": int(r[1]),
            "updated_at": r[2].isoformat() if r[2] else None,
            "preview": (r[3] or "")[:140],
            "source_url": r[4],
        }
        for r in rows
    ]


@app.delete("/api/v1/businesses/{business_id}/catalog/{filename}", tags=["Catalog"], dependencies=[Depends(auth.require_owner)])
def delete_catalog_source(business_id: int, filename: str) -> dict:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "DELETE FROM whatsflow_catalog_chunks WHERE business_id = %s AND filename = %s",
            (business_id, filename),
        )
        deleted = cur.rowcount
    if deleted == 0:
        raise HTTPException(status_code=404, detail="Catalog source not found.")
    return {"filename": filename, "chunks_deleted": deleted}


@app.post("/api/v1/businesses/{business_id}/catalog/text", tags=["Catalog"], dependencies=[Depends(auth.require_owner)])
async def upload_catalog_text(business_id: int, payload: CatalogTextRequest) -> dict:
    try:
        return await asyncio.to_thread(ingest_catalog_text, business_id, payload.raw_text, payload.filename)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/v1/businesses/{business_id}/catalog/pdf", tags=["Catalog"], dependencies=[Depends(auth.require_owner)])
async def upload_catalog_pdf(business_id: int, file: UploadFile = File(...)) -> dict:
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only .pdf files are supported.")
    try:
        pdf_bytes = await file.read()
        return await asyncio.to_thread(ingest_catalog_pdf, business_id, pdf_bytes, file.filename)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/api/v1/businesses/{business_id}/conversations", tags=["WhatsApp Chat"], dependencies=[Depends(auth.require_owner)])
def list_conversations(business_id: int) -> list[dict]:
    ensure_schema_updates()
    sql = """
        SELECT DISTINCT ON (m.customer_phone)
            m.customer_phone,
            m.content AS last_message,
            m.role AS last_role,
            m.created_at AS last_message_at,
            (SELECT COUNT(*) FROM whatsflow_messages m2 WHERE m2.business_id = m.business_id AND m2.customer_phone = m.customer_phone AND m2.deleted_at IS NULL) AS message_count,
            COALESCE(
                NULLIF((SELECT cs.customer_name FROM whatsflow_chat_states cs WHERE cs.business_id = m.business_id AND cs.customer_phone = m.customer_phone), ''),
                (SELECT o.customer_name FROM whatsflow_orders o WHERE o.business_id = m.business_id AND o.customer_phone = m.customer_phone AND o.deleted_at IS NULL ORDER BY o.created_at DESC LIMIT 1)
            ) AS customer_name,
            (SELECT COUNT(*) FROM whatsflow_orders o WHERE o.business_id = m.business_id AND o.customer_phone = m.customer_phone AND o.payment_status != 'cancelled' AND o.deleted_at IS NULL) AS order_count,
            COALESCE((SELECT cs.ai_paused FROM whatsflow_chat_states cs WHERE cs.business_id = m.business_id AND cs.customer_phone = m.customer_phone), FALSE) AS ai_paused
        FROM whatsflow_messages m
        WHERE m.business_id = %s AND m.deleted_at IS NULL
        ORDER BY m.customer_phone, m.created_at DESC, m.id DESC
    """
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(sql, (business_id,))
        rows = cur.fetchall()
    convs = [
        {
            "customer_phone": r[0],
            "last_message": r[1],
            "last_role": r[2],
            "last_message_at": r[3].isoformat() if r[3] else None,
            "message_count": int(r[4] or 0),
            "customer_name": r[5],
            "order_count": int(r[6] or 0),
            "ai_paused": bool(r[7]),
        }
        for r in rows
    ]
    convs.sort(key=lambda c: c["last_message_at"] or "", reverse=True)
    return convs


@app.post("/api/v1/businesses/{business_id}/conversations/ai-toggle", tags=["WhatsApp Chat"], dependencies=[Depends(auth.require_owner)])
def toggle_conversation_ai(business_id: int, payload: AiToggleRequest) -> dict:
    ensure_schema_updates()
    norm_phone = normalize_phone(payload.customer_phone)
    sql = """
        INSERT INTO whatsflow_chat_states (business_id, customer_phone, ai_paused, updated_at)
        VALUES (%s, %s, %s, NOW())
        ON CONFLICT (business_id, customer_phone)
        DO UPDATE SET ai_paused = EXCLUDED.ai_paused, updated_at = NOW()
        RETURNING customer_phone, ai_paused
    """
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(sql, (business_id, norm_phone, payload.ai_paused))
        row = cur.fetchone()
    return {"customer_phone": row[0], "ai_paused": bool(row[1])}


@app.post("/api/v1/businesses/{business_id}/conversations/rename", tags=["WhatsApp Chat"], dependencies=[Depends(auth.require_owner)])
def rename_conversation_contact(business_id: int, payload: RenameChatRequest) -> dict:
    ensure_schema_updates()
    norm_phone = normalize_phone(payload.customer_phone)
    clean_name = payload.customer_name.strip()
    sql = """
        INSERT INTO whatsflow_chat_states (business_id, customer_phone, ai_paused, customer_name, updated_at)
        VALUES (%s, %s, FALSE, %s, NOW())
        ON CONFLICT (business_id, customer_phone)
        DO UPDATE SET customer_name = EXCLUDED.customer_name, updated_at = NOW()
        RETURNING customer_phone, customer_name
    """
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(sql, (business_id, norm_phone, clean_name or None))
        row = cur.fetchone()
        if clean_name:
            cur.execute(
                "UPDATE whatsflow_orders SET customer_name = %s WHERE business_id = %s AND customer_phone = %s",
                (clean_name, business_id, norm_phone),
            )
    return {"customer_phone": row[0], "customer_name": row[1]}


@app.post("/api/v1/chat/simulate", tags=["WhatsApp Chat"], dependencies=[Depends(auth.require_owner)])
async def simulate_chat(payload: SimulateChatRequest) -> dict:
    try:
        result = await asyncio.to_thread(
            handle_whatsapp_message, payload.business_id, payload.customer_phone, payload.message
        )
        await asyncio.to_thread(_dispatch_escalation_whatsapp, result)
        return result
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/v1/chat/voice", tags=["WhatsApp Chat"], dependencies=[Depends(auth.require_owner)])
async def send_voice_chat(
    business_id: int = Form(...),
    customer_phone: str = Form(...),
    composer_mode: str = Form("customer_ai"),
    audio: UploadFile = File(...),
) -> dict:
    """Transcribe a recorded voice note and process it as customer message or store reply."""
    audio_bytes = await audio.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Empty voice recording.")
    if len(audio_bytes) > 12 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Voice recording exceeds 12MB limit.")
    mime = (audio.content_type or "audio/webm").split(";")[0].strip()
    try:
        transcript = await asyncio.to_thread(transcribe_whatsapp_audio, audio_bytes, mime)
        if not transcript:
            raise HTTPException(status_code=422, detail="Could not transcribe any speech from recording.")
        media_url = await asyncio.to_thread(
            upload_to_cloudinary,
            audio_bytes,
            audio.filename or "voicenote.webm",
            f"whatsflow-ai/voice/biz_{business_id}",
            "video",
        )
        text_body = f"[Voice Note]: {transcript}"
        norm_phone = normalize_phone(customer_phone)
        if composer_mode == "human_reply":
            with get_conn() as conn, conn.cursor() as cur:
                cur.execute("SELECT whatsapp_phone_id FROM whatsflow_businesses WHERE id = %s", (business_id,))
                row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Business not found.")
            created_at = await asyncio.to_thread(
                save_message,
                business_id,
                norm_phone,
                "assistant",
                text_body,
                media_data=None if media_url else audio_bytes,
                media_mime=mime,
                media_url=media_url,
                media_name=audio.filename or "voicenote.webm",
            )
            if row[0] and os.getenv("WHATSAPP_ACCESS_TOKEN", WHATSAPP_ACCESS_TOKEN).strip():
                await asyncio.to_thread(send_whatsapp_cloud_reply, row[0], norm_phone, text_body)
            return {
                "business_id": business_id,
                "customer_phone": norm_phone,
                "transcript": transcript,
                "content": text_body,
                "created_at": created_at,
                "composer_mode": "human_reply",
                "media_url": media_url,
            }
        result = await asyncio.to_thread(
            handle_whatsapp_message,
            business_id,
            norm_phone,
            text_body,
            media_data=None if media_url else audio_bytes,
            media_mime=mime,
            media_url=media_url,
            media_name=audio.filename or "voicenote.webm",
        )
        await asyncio.to_thread(_dispatch_escalation_whatsapp, result)
        return {"transcript": transcript, "user_message": text_body, "media_url": media_url, **result}
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/v1/chat/attachment", tags=["WhatsApp Chat"], dependencies=[Depends(auth.require_owner)])
async def send_attachment_chat(
    business_id: int = Form(...),
    customer_phone: str = Form(...),
    caption: str = Form(""),
    file: UploadFile = File(...),
) -> dict:
    """Read an uploaded image, PDF, or text file and generate an AI response."""
    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if len(file_bytes) > 12 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="File exceeds 12MB limit.")
    filename = file.filename or "attachment"
    mime = (file.content_type or "application/octet-stream").split(";")[0].strip()
    try:
        analyzed = await asyncio.to_thread(
            analyze_whatsapp_attachment, file_bytes, mime, filename, caption.strip()
        )
        media_url = await asyncio.to_thread(
            upload_to_cloudinary,
            file_bytes,
            filename,
            f"whatsflow-ai/attachments/biz_{business_id}",
            "auto",
        )
        norm_phone = normalize_phone(customer_phone)
        display_msg = f"[Attached: {filename}]" + (f" {caption.strip()}" if caption.strip() else "")
        result = await asyncio.to_thread(
            handle_whatsapp_message,
            business_id,
            norm_phone,
            analyzed,
            media_mime=mime,
            media_url=media_url,
            media_name=filename,
        )
        await asyncio.to_thread(_dispatch_escalation_whatsapp, result)
        return {
            "filename": filename,
            "user_message": display_msg,
            "analyzed_text": analyzed,
            "media_url": media_url,
            "media_mime": mime,
            **result,
        }
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/v1/businesses/{business_id}/messages/manual", tags=["WhatsApp Chat"], dependencies=[Depends(auth.require_owner)])
async def send_manual_reply(business_id: int, payload: ManualReplyRequest) -> dict:
    """Human Takeover: allows the business owner to send a direct manual reply to the customer."""
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT whatsapp_phone_id FROM whatsflow_businesses WHERE id = %s", (business_id,))
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Business not found.")

    norm_phone = normalize_phone(payload.customer_phone)
    created_at = await asyncio.to_thread(save_message, business_id, norm_phone, "assistant", payload.message)
    sent_live = False
    if row[0] and os.getenv("WHATSAPP_ACCESS_TOKEN", WHATSAPP_ACCESS_TOKEN).strip():
        sent_live = await asyncio.to_thread(send_whatsapp_cloud_reply, row[0], norm_phone, payload.message)

    return {
        "business_id": business_id,
        "customer_phone": norm_phone,
        "role": "assistant",
        "content": payload.message,
        "created_at": created_at,
        "sent_via_whatsapp_cloud": sent_live,
    }


@app.get("/api/v1/businesses/{business_id}/messages", tags=["WhatsApp Chat"], dependencies=[Depends(auth.require_owner)])
def list_messages(business_id: int, customer_phone: Optional[str] = None, limit: int = 80) -> list[dict]:
    ensure_schema_updates()
    if customer_phone:
        norm_phone = normalize_phone(customer_phone)
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, customer_phone, role, content, created_at, media_mime, media_url, media_name
                FROM whatsflow_messages
                WHERE business_id = %s AND customer_phone = %s AND deleted_at IS NULL
                ORDER BY created_at ASC, id ASC LIMIT %s
                """,
                (business_id, norm_phone, limit),
            )
            rows = cur.fetchall()
    else:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, customer_phone, role, content, created_at, media_mime, media_url, media_name
                FROM whatsflow_messages
                WHERE business_id = %s AND deleted_at IS NULL
                ORDER BY created_at DESC, id DESC LIMIT %s
                """,
                (business_id, limit),
            )
            rows = cur.fetchall()
    return [
        {
            "id": r[0],
            "customer_phone": r[1],
            "role": r[2],
            "content": r[3],
            "created_at": r[4].isoformat() if r[4] else None,
            "has_audio": bool(r[5] and str(r[5]).startswith("audio/")),
            "media_mime": r[5],
            "media_url": r[6],
            "media_name": r[7],
        }
        for r in rows
    ]


@app.get(
    "/api/v1/businesses/{business_id}/messages/{message_id}/audio",
    tags=["WhatsApp Chat"],
    dependencies=[Depends(auth.require_owner)],
)
def get_message_audio(business_id: int, message_id: int) -> Response:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT media_data, media_mime FROM whatsflow_messages WHERE id = %s AND business_id = %s",
            (message_id, business_id),
        )
        row = cur.fetchone()
    if not row or not row[0]:
        raise HTTPException(status_code=404, detail="Audio recording not found.")
    return Response(content=bytes(row[0]), media_type=row[1] or "audio/webm")


@app.delete("/api/v1/businesses/{business_id}/messages", tags=["WhatsApp Chat"], dependencies=[Depends(auth.require_owner)])
def clear_customer_chat(business_id: int, customer_phone: str) -> dict:
    norm_phone = normalize_phone(customer_phone)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE whatsflow_messages SET deleted_at = NOW() WHERE business_id = %s AND customer_phone = %s AND deleted_at IS NULL",
            (business_id, norm_phone),
        )
        deleted = cur.rowcount
        cur.execute(
            "DELETE FROM whatsflow_chat_states WHERE business_id = %s AND customer_phone = %s",
            (business_id, norm_phone),
        )
    return {"customer_phone": norm_phone, "messages_deleted": deleted, "soft_deleted": True}


@app.post("/api/v1/businesses/{business_id}/messages/restore", tags=["WhatsApp Chat"], dependencies=[Depends(auth.require_owner)])
def restore_customer_chat(business_id: int, customer_phone: str) -> dict:
    """Restore soft-deleted messages for a customer thread from backend backup."""
    norm_phone = normalize_phone(customer_phone)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE whatsflow_messages SET deleted_at = NULL WHERE business_id = %s AND customer_phone = %s AND deleted_at IS NOT NULL",
            (business_id, norm_phone),
        )
        restored = cur.rowcount
    return {"customer_phone": norm_phone, "messages_restored": restored}


@app.delete("/api/v1/businesses/{business_id}/messages/{message_id}", tags=["WhatsApp Chat"], dependencies=[Depends(auth.require_owner)])
def delete_single_message(business_id: int, message_id: int) -> dict:
    """Soft-delete a single message from the store inbox while keeping a backend backup."""
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE whatsflow_messages SET deleted_at = NOW() WHERE id = %s AND business_id = %s AND deleted_at IS NULL RETURNING id",
            (message_id, business_id),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Message not found.")
    return {"deleted_id": row[0], "soft_deleted": True}


@app.post("/api/v1/businesses/{business_id}/messages/{message_id}/restore", tags=["WhatsApp Chat"], dependencies=[Depends(auth.require_owner)])
def restore_single_message(business_id: int, message_id: int) -> dict:
    """Restore a single soft-deleted message from backend backup."""
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE whatsflow_messages SET deleted_at = NULL WHERE id = %s AND business_id = %s AND deleted_at IS NOT NULL RETURNING id",
            (message_id, business_id),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Deleted message not found.")
    return {"restored_id": row[0]}


@app.get("/api/v1/businesses/{business_id}/trash", tags=["Trash"], dependencies=[Depends(auth.require_owner)])
def list_trash(business_id: int) -> dict:
    """List soft-deleted messages and orders so the owner can restore them."""
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, customer_phone, role, content, created_at, deleted_at
            FROM whatsflow_messages
            WHERE business_id = %s AND deleted_at IS NOT NULL
            ORDER BY deleted_at DESC, id DESC
            LIMIT 50
            """,
            (business_id,),
        )
        msg_rows = cur.fetchall()
        cur.execute(
            """
            SELECT id, customer_phone, customer_name, item_summary, amount_ngn, payment_status, deleted_at
            FROM whatsflow_orders
            WHERE business_id = %s AND deleted_at IS NOT NULL
            ORDER BY deleted_at DESC, id DESC
            LIMIT 50
            """,
            (business_id,),
        )
        ord_rows = cur.fetchall()
    return {
        "messages": [
            {
                "id": r[0],
                "customer_phone": r[1],
                "role": r[2],
                "content": r[3],
                "created_at": r[4].isoformat() if r[4] else None,
                "deleted_at": r[5].isoformat() if r[5] else None,
            }
            for r in msg_rows
        ],
        "orders": [
            {
                "id": r[0],
                "customer_phone": r[1],
                "customer_name": r[2],
                "item_summary": r[3],
                "amount_ngn": float(r[4]) if r[4] is not None else 0.0,
                "payment_status": r[5],
                "deleted_at": r[6].isoformat() if r[6] else None,
            }
            for r in ord_rows
        ],
    }


@app.get("/api/v1/businesses/{business_id}/orders", tags=["Orders"], dependencies=[Depends(auth.require_owner)])
def list_orders(business_id: int) -> list[dict]:
    sql = """
        SELECT id, customer_phone, customer_name, item_summary, amount_ngn,
               payment_status, payment_url, COALESCE(payment_method, 'bank_transfer'), created_at
        FROM whatsflow_orders
        WHERE business_id = %s AND deleted_at IS NULL
        ORDER BY created_at DESC
    """
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(sql, (business_id,))
        rows = cur.fetchall()
    return [
        {
            "id": r[0],
            "customer_phone": r[1],
            "customer_name": r[2],
            "item_summary": r[3],
            "amount_ngn": float(r[4]) if r[4] is not None else 0.0,
            "payment_status": r[5],
            "payment_url": r[6],
            "payment_method": r[7],
            "created_at": r[8].isoformat() if r[8] else None,
        }
        for r in rows
    ]


@app.patch("/api/v1/orders/{order_id}/status", tags=["Orders"], dependencies=[Depends(auth.require_owner)])
def update_order_status(order_id: int, payload: OrderStatusUpdate) -> dict:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE whatsflow_orders SET payment_status = %s WHERE id = %s RETURNING id, payment_status",
            (payload.payment_status, order_id),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Order not found.")
    return {"id": row[0], "payment_status": row[1]}


@app.delete("/api/v1/orders/{order_id}", tags=["Orders"], dependencies=[Depends(auth.require_owner)])
def delete_order(order_id: int) -> dict:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE whatsflow_orders SET deleted_at = NOW() WHERE id = %s AND deleted_at IS NULL RETURNING id", (order_id,))
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Order not found.")
    return {"deleted_id": row[0], "soft_deleted": True}


@app.post("/api/v1/orders/{order_id}/restore", tags=["Orders"], dependencies=[Depends(auth.require_owner)])
def restore_order(order_id: int) -> dict:
    """Restore a soft-deleted order from backend backup."""
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE whatsflow_orders SET deleted_at = NULL WHERE id = %s AND deleted_at IS NOT NULL RETURNING id", (order_id,))
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Deleted order not found.")
    return {"restored_id": row[0]}


@app.get("/api/v1/businesses/{business_id}/events", tags=["Analytics"], dependencies=[Depends(auth.require_owner)])
async def stream_business_events(business_id: int, request: Request) -> StreamingResponse:
    """Server-Sent Events stream for real-time inbox, order, and escalation updates."""
    global _MAIN_EVENT_LOOP
    _MAIN_EVENT_LOOP = asyncio.get_running_loop()
    queue: asyncio.Queue[str] = asyncio.Queue(maxsize=50)
    _EVENT_SUBSCRIBERS[business_id].add(queue)

    async def event_generator():
        try:
            yield ": connected\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=25.0)
                    yield f"data: {msg}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            _EVENT_SUBSCRIBERS[business_id].discard(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/v1/businesses/{business_id}/escalations", tags=["Escalations"], dependencies=[Depends(auth.require_owner)])
def list_escalations(business_id: int, include_resolved: bool = False) -> list[dict]:
    """List customer follow-up escalations (with customer phone and original question) for the business owner."""
    ensure_schema_updates()
    where_resolved = "" if include_resolved else "AND resolved = FALSE"
    sql = f"""
        SELECT id, customer_phone, stage, stage_label, question, summary, target_phone, whatsapp_sent, resolved, created_at
        FROM whatsflow_escalations
        WHERE business_id = %s {where_resolved}
        ORDER BY resolved ASC, created_at DESC
        LIMIT 50
    """
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(sql, (business_id,))
        rows = cur.fetchall()
    return [
        {
            "id": r[0],
            "customer_phone": r[1],
            "stage": r[2],
            "stage_label": r[3],
            "question": r[4],
            "summary": r[5],
            "target_phone": r[6],
            "whatsapp_sent": bool(r[7]),
            "resolved": bool(r[8]),
            "created_at": r[9].isoformat() if r[9] else None,
        }
        for r in rows
    ]


@app.patch("/api/v1/escalations/{escalation_id}/resolve", tags=["Escalations"], dependencies=[Depends(auth.require_owner)])
def resolve_escalation(escalation_id: int) -> dict:
    """Mark an escalation follow-up as handled by the owner."""
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE whatsflow_escalations SET resolved = TRUE WHERE id = %s RETURNING id, resolved",
            (escalation_id,),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Escalation not found.")
    return {"id": row[0], "resolved": bool(row[1])}


@app.post("/api/v1/escalations/{escalation_id}/learn", tags=["Escalations"], dependencies=[Depends(auth.require_owner)])
async def learn_from_escalation(escalation_id: int, payload: EscalationLearnRequest) -> dict:
    """Save the owner's answer to an unanswered escalation directly into the business AI catalog."""
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT business_id, question FROM whatsflow_escalations WHERE id = %s",
            (escalation_id,),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Escalation not found.")
    biz_id = int(row[0])
    q_text = (payload.question or row[1] or "Customer Inquiry").strip()
    a_text = payload.answer.strip()
    qa_text = f"Customer FAQ\nQuestion: {q_text}\nAnswer: {a_text}"
    filename = f"learned_faq_{escalation_id}.txt"
    try:
        ingest_res = await asyncio.to_thread(ingest_catalog_text, biz_id, qa_text, filename)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if payload.resolve:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute("UPDATE whatsflow_escalations SET resolved = TRUE WHERE id = %s", (escalation_id,))
    return {
        "escalation_id": escalation_id,
        "business_id": biz_id,
        "filename": filename,
        "chunks_indexed": ingest_res.get("chunks_indexed", 1),
        "resolved": payload.resolve,
    }


def _build_order_reminder_text(
    cust_name: str | None,
    order_id: int,
    item_summary: str,
    amount_ngn: float,
    biz_name: str,
    payment_url: str | None,
    bank_details: str | None,
) -> str:
    clean_name = cust_name or "there"
    extra = (
        f" You can complete payment here: {payment_url}"
        if payment_url
        else (f" Transfer details: {bank_details}" if bank_details else "")
    )
    return (
        f"Hi {clean_name}, gentle reminder from {biz_name} regarding your pending Order #{order_id} "
        f"({item_summary}, NGN {float(amount_ngn or 0):,.0f}).{extra} Let us know if you need any help."
    )


def run_due_order_reminders(business_id: int | None = None) -> int:
    """Send one-time automatic payment reminders for pending orders within Meta's 24h session window."""
    ensure_schema_updates()
    biz_filter = "AND o.business_id = %s" if business_id is not None else ""
    params = (business_id,) if business_id is not None else ()
    sql = f"""
        SELECT o.id, o.business_id, o.customer_phone, o.customer_name, o.item_summary, o.amount_ngn,
               o.payment_url, b.name, b.whatsapp_phone_id, b.bank_details
        FROM whatsflow_orders o
        JOIN whatsflow_businesses b ON b.id = o.business_id
        WHERE o.payment_status = 'pending'
          AND o.deleted_at IS NULL
          AND o.reminded_at IS NULL
          AND COALESCE(b.auto_remind_hours, 0) > 0
          AND b.whatsapp_phone_id IS NOT NULL
          AND b.whatsapp_phone_id != ''
          AND o.created_at <= NOW() - (b.auto_remind_hours || ' hours')::interval
          AND o.created_at >= NOW() - INTERVAL '23 hours'
          {biz_filter}
        ORDER BY o.created_at ASC
        LIMIT 25
    """
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
    sent_count = 0
    for r in rows:
        order_id, biz_id, cust_phone, cust_name, item_summary, amount_ngn, payment_url, biz_name, phone_id, bank_details = r
        reminder_text = _build_order_reminder_text(
            cust_name, order_id, item_summary, float(amount_ngn or 0), biz_name, payment_url, bank_details
        )
        sent = send_whatsapp_cloud_reply(phone_id, cust_phone, reminder_text)
        if sent:
            save_message(biz_id, cust_phone, "assistant", reminder_text)
            with get_conn() as conn, conn.cursor() as cur:
                cur.execute("UPDATE whatsflow_orders SET reminded_at = NOW() WHERE id = %s", (order_id,))
            publish_business_event(biz_id, "inbox_update", {"customer_phone": normalize_phone(cust_phone), "has_order": True})
            sent_count += 1
    return sent_count


@app.post("/api/v1/businesses/{business_id}/orders/run-reminders", tags=["Orders"], dependencies=[Depends(auth.require_owner)])
async def trigger_due_order_reminders(business_id: int) -> dict:
    """Manually trigger due automatic payment reminders for a business."""
    count = await asyncio.to_thread(run_due_order_reminders, business_id)
    return {"business_id": business_id, "reminders_sent": count}


@app.on_event("startup")
async def _start_order_reminder_worker() -> None:
    async def _loop() -> None:
        while True:
            await asyncio.sleep(300)
            try:
                await asyncio.to_thread(run_due_order_reminders)
            except Exception:
                pass

    asyncio.create_task(_loop())


@app.post("/api/v1/orders/{order_id}/remind", tags=["Orders"], dependencies=[Depends(auth.require_owner)])
async def send_order_payment_reminder(order_id: int) -> dict:
    """Send a polite WhatsApp payment reminder for a pending order."""
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT o.id, o.business_id, o.customer_phone, o.customer_name, o.item_summary, o.amount_ngn,
                   o.payment_status, o.payment_url, COALESCE(o.payment_method, 'bank_transfer'),
                   b.name, b.whatsapp_phone_id, b.bank_details
            FROM whatsflow_orders o
            JOIN whatsflow_businesses b ON b.id = o.business_id
            WHERE o.id = %s
            """,
            (order_id,),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Order not found.")

    reminder_text = _build_order_reminder_text(
        row[3], row[0], row[4], float(row[5] or 0), row[9], row[7], row[11]
    )
    await asyncio.to_thread(save_message, row[1], row[2], "assistant", reminder_text)
    sent_live = False
    if row[10]:
        sent_live = await asyncio.to_thread(send_whatsapp_cloud_reply, row[10], row[2], reminder_text)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE whatsflow_orders SET reminded_at = NOW() WHERE id = %s", (order_id,))
    return {
        "order_id": row[0],
        "customer_phone": normalize_phone(row[2]),
        "message": reminder_text,
        "sent_via_whatsapp_cloud": sent_live,
    }


# Real Paystack Auto-Verification Webhook (HMAC-SHA512 verified)
@app.post("/webhook/paystack", tags=["Paystack Webhook"])
async def receive_paystack_webhook(
    request: Request,
    x_paystack_signature: Optional[str] = Header(default=None),
) -> dict:
    raw_body = await request.body()
    secret = os.getenv("PAYSTACK_SECRET_KEY", PAYSTACK_SECRET_KEY).strip()
    if not secret:
        raise HTTPException(status_code=503, detail="PAYSTACK_SECRET_KEY is not configured.")

    expected_sig = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha512).hexdigest()
    if not x_paystack_signature or not hmac.compare_digest(expected_sig, x_paystack_signature):
        raise HTTPException(status_code=401, detail="Invalid Paystack signature.")

    payload = json.loads(raw_body.decode("utf-8"))
    if payload.get("event") != "charge.success":
        return {"status": "ignored", "event": payload.get("event")}

    data = payload.get("data", {})
    metadata = data.get("metadata") or {}
    order_id = metadata.get("order_id")

    if not order_id:
        ref = str(data.get("reference", ""))
        m = re.match(r"^WF-\d+-(\d+)-", ref)
        if m:
            order_id = int(m.group(1))

    if not order_id:
        return {"status": "ignored", "reason": "no_order_id_in_metadata_or_reference"}

    paid_order = await asyncio.to_thread(mark_order_paid_from_paystack, int(order_id))
    if not paid_order:
        raise HTTPException(status_code=404, detail=f"Order #{order_id} not found.")

    receipt_text = (
        f"Payment confirmed for Order #{paid_order['order_id']} ({paid_order['item_summary']}, "
        f"NGN {paid_order['amount_ngn']:,.0f})! Thank you, {paid_order['customer_name'] or 'valued customer'}. "
        f"Your order at {paid_order['business_name']} is now being prepared."
    )
    await asyncio.to_thread(
        save_message, paid_order["business_id"], paid_order["customer_phone"], "assistant", receipt_text
    )
    if paid_order.get("whatsapp_phone_id"):
        await asyncio.to_thread(
            send_whatsapp_cloud_reply, paid_order["whatsapp_phone_id"], paid_order["customer_phone"], receipt_text
        )

    return {"status": "paid", "order_id": paid_order["order_id"], "receipt_sent": True}


# Real Flutterwave Auto-Verification Webhook (verif-hash verified)
@app.post("/webhook/flutterwave", tags=["Flutterwave Webhook"])
async def receive_flutterwave_webhook(
    request: Request,
    verif_hash: Optional[str] = Header(default=None, alias="verif-hash"),
) -> dict:
    expected_hash = os.getenv("FLUTTERWAVE_WEBHOOK_HASH", "").strip()
    if not expected_hash:
        raise HTTPException(status_code=503, detail="FLUTTERWAVE_WEBHOOK_HASH is not configured.")
    if not verif_hash or not hmac.compare_digest(expected_hash, verif_hash):
        raise HTTPException(status_code=401, detail="Invalid Flutterwave verif-hash.")

    payload = await request.json()
    event = payload.get("event")
    data = payload.get("data", {})
    if event != "charge.completed" or data.get("status") != "successful":
        return {"status": "ignored", "event": event}

    meta = data.get("meta") or payload.get("meta_data") or {}
    order_id = meta.get("order_id")
    if not order_id:
        ref = str(data.get("tx_ref", ""))
        m = re.match(r"^WF-\d+-(\d+)-", ref)
        if m:
            order_id = int(m.group(1))
    if not order_id:
        return {"status": "ignored", "reason": "no_order_id_found"}

    paid_order = await asyncio.to_thread(mark_order_paid_from_paystack, int(order_id))
    if not paid_order:
        raise HTTPException(status_code=404, detail=f"Order #{order_id} not found.")

    receipt_text = (
        f"Flutterwave payment confirmed for Order #{paid_order['order_id']} ({paid_order['item_summary']}, "
        f"NGN {paid_order['amount_ngn']:,.0f})! Thank you, {paid_order['customer_name'] or 'valued customer'}. "
        f"Your order at {paid_order['business_name']} is now being prepared."
    )
    await asyncio.to_thread(
        save_message, paid_order["business_id"], paid_order["customer_phone"], "assistant", receipt_text
    )
    if paid_order.get("whatsapp_phone_id"):
        await asyncio.to_thread(
            send_whatsapp_cloud_reply, paid_order["whatsapp_phone_id"], paid_order["customer_phone"], receipt_text
        )

    return {"status": "paid", "provider": "flutterwave", "order_id": paid_order["order_id"], "receipt_sent": True}


# Real Meta WhatsApp Business Cloud API Verification Endpoint
@app.get("/webhook/whatsapp", tags=["Meta WhatsApp Webhook"])
def verify_whatsapp_webhook(
    hub_mode: Optional[str] = Query(default=None, alias="hub.mode"),
    hub_verify_token: Optional[str] = Query(default=None, alias="hub.verify_token"),
    hub_challenge: Optional[str] = Query(default=None, alias="hub.challenge"),
):
    if hub_mode == "subscribe" and hub_verify_token == WHATSAPP_VERIFY_TOKEN and hub_challenge:
        return PlainTextResponse(content=hub_challenge, status_code=200)
    raise HTTPException(status_code=403, detail="Invalid WhatsApp verification token.")


def _verify_meta_signature(raw_body: bytes, signature_header: str | None) -> None:
    app_secret = (os.getenv("WHATSAPP_APP_SECRET", "") or os.getenv("META_APP_SECRET", "")).strip()
    if not app_secret:
        return
    if not signature_header or not signature_header.startswith("sha256="):
        raise HTTPException(status_code=401, detail="Missing or invalid Meta X-Hub-Signature-256.")
    expected = "sha256=" + hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature_header.strip()):
        raise HTTPException(status_code=401, detail="Invalid Meta webhook signature.")


def _verify_twilio_signature(request: Request, form_data: dict[str, str], signature_header: str | None) -> None:
    auth_token = os.getenv("TWILIO_AUTH_TOKEN", "").strip()
    if not auth_token:
        return
    if not signature_header:
        raise HTTPException(status_code=401, detail="Missing Twilio X-Twilio-Signature.")

    param_str = "".join(f"{k}{form_data[k]}" for k in sorted(form_data.keys()))
    raw_url = str(request.url)
    candidate_urls = [raw_url]
    if raw_url.startswith("http://"):
        candidate_urls.append("https://" + raw_url[len("http://"):])

    for url in candidate_urls:
        mac = hmac.new(auth_token.encode("utf-8"), (url + param_str).encode("utf-8"), hashlib.sha1).digest()
        expected = base64.b64encode(mac).decode("ascii")
        if hmac.compare_digest(expected, signature_header.strip()):
            return
    raise HTTPException(status_code=401, detail="Invalid Twilio webhook signature.")


_SEEN_WEBHOOK_IDS: set[str] = set()
_EVENT_SUBSCRIBERS: dict[int, set[asyncio.Queue[str]]] = defaultdict(set)
_MAIN_EVENT_LOOP: asyncio.AbstractEventLoop | None = None


def publish_business_event(business_id: int, event_type: str, payload: dict | None = None) -> None:
    """Broadcast a real-time SSE event to connected dashboard tabs for this business."""
    subs = list(_EVENT_SUBSCRIBERS.get(business_id, ()))
    if not subs:
        return
    message = json.dumps({"type": event_type, "business_id": business_id, **(payload or {})})

    def _enqueue(q: asyncio.Queue[str]) -> None:
        if q.full():
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            q.put_nowait(message)
        except asyncio.QueueFull:
            pass

    loop = _MAIN_EVENT_LOOP
    if loop and loop.is_running():
        for q in subs:
            loop.call_soon_threadsafe(_enqueue, q)
    else:
        for q in subs:
            _enqueue(q)


def _claim_webhook_message_id(message_id: str) -> bool:
    """Return True if this Meta wamid has not been claimed yet, False if it is a duplicate retry."""
    if not message_id:
        return True
    if message_id in _SEEN_WEBHOOK_IDS:
        return False
    ensure_schema_updates()
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO whatsflow_processed_webhooks (message_id)
                VALUES (%s)
                ON CONFLICT (message_id) DO NOTHING
                """,
                (message_id,),
            )
            if cur.rowcount == 0:
                _SEEN_WEBHOOK_IDS.add(message_id)
                return False
    except Exception:
        pass
    if len(_SEEN_WEBHOOK_IDS) > 2000:
        _SEEN_WEBHOOK_IDS.clear()
    _SEEN_WEBHOOK_IDS.add(message_id)
    return True


def _process_meta_webhook_message(business_id: int, phone_number_id: str, msg: dict) -> None:
    """Run slow media/transcription/LLM work in background so Meta gets HTTP 200 in <200ms."""
    try:
        msg_type = msg.get("type")
        from_phone = normalize_phone(msg["from"])
        media_data: bytes | None = None
        media_mime: str | None = None
        media_url: str | None = None
        media_name: str | None = None

        if msg.get("id"):
            mark_whatsapp_message_read(phone_number_id, msg["id"])

        if msg_type == "text":
            text_body = msg["text"]["body"]
        elif msg_type == "audio":
            media_id = (msg.get("audio") or {}).get("id")
            media = download_whatsapp_media(media_id)
            if not media:
                return
            media_data, media_mime = media[0], media[1]
            media_name = f"whatsapp_voice.{media_mime.split('/')[-1]}"
            media_url = upload_to_cloudinary(
                media_data, media_name, f"whatsflow-ai/voice/biz_{business_id}", "video"
            )
            transcript = transcribe_whatsapp_audio(media_data, media_mime)
            if not transcript:
                return
            text_body = f"[Voice Note]: {transcript}"
        elif msg_type in ("image", "document"):
            media_obj = msg.get(msg_type) or {}
            media_id = media_obj.get("id")
            caption = (media_obj.get("caption") or "").strip()
            filename = media_obj.get("filename") or f"whatsapp_{msg_type}"
            media = download_whatsapp_media(media_id)
            if not media:
                return
            media_mime = media[1]
            media_name = filename
            media_url = upload_to_cloudinary(
                media[0], filename, f"whatsflow-ai/whatsapp/biz_{business_id}", "auto"
            )
            text_body = analyze_whatsapp_attachment(media[0], media[1], filename, caption)
        else:
            return

        if is_chat_ai_paused(business_id, from_phone):
            save_message(
                business_id,
                from_phone,
                "user",
                text_body,
                media_data=None if media_url else media_data,
                media_mime=media_mime,
                media_url=media_url,
                media_name=media_name,
            )
            publish_business_event(business_id, "inbox_update", {"customer_phone": from_phone})
            return

        done_event = threading.Event()

        def _send_wait_notice() -> None:
            if not done_event.is_set():
                send_whatsapp_cloud_reply(
                    phone_number_id,
                    from_phone,
                    "One moment...",
                )

        wait_timer = threading.Timer(7.0, _send_wait_notice)
        wait_timer.daemon = True
        wait_timer.start()
        try:
            try:
                result = handle_whatsapp_message(
                    business_id,
                    from_phone,
                    text_body,
                    media_data=None if media_url else media_data,
                    media_mime=media_mime,
                    media_url=media_url,
                    media_name=media_name,
                )
            except Exception as first_exc:
                print(f"[META WEBHOOK RETRY] {first_exc}")
                time.sleep(1.2)
                result = handle_whatsapp_message(
                    business_id,
                    from_phone,
                    text_body,
                    media_data=None if media_url else media_data,
                    media_mime=media_mime,
                    media_url=media_url,
                    media_name=media_name,
                )
        finally:
            done_event.set()
            wait_timer.cancel()
        send_whatsapp_cloud_reply(phone_number_id, from_phone, result["reply"])
        _dispatch_escalation_whatsapp(result, phone_number_id)
        publish_business_event(
            business_id,
            "inbox_update",
            {
                "customer_phone": from_phone,
                "has_order": bool(result.get("order_created")),
                "has_escalation": bool(result.get("escalation_alert")),
            },
        )
    except Exception as exc:
        print(f"[META WEBHOOK BG ERROR] {exc}")
        try:
            if msg.get("from"):
                send_whatsapp_cloud_reply(
                    phone_number_id,
                    normalize_phone(msg["from"]),
                    "Sorry, I hit a brief connection delay on that message. Please send it again in a moment.",
                )
        except Exception:
            pass


# Real Meta WhatsApp Business Cloud API Incoming Message Webhook
@app.post("/webhook/whatsapp", tags=["Meta WhatsApp Webhook"])
async def receive_whatsapp_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_hub_signature_256: Optional[str] = Header(default=None, alias="X-Hub-Signature-256"),
) -> dict:
    raw_body = await request.body()
    _verify_meta_signature(raw_body, x_hub_signature_256)
    body = json.loads(raw_body.decode("utf-8"))
    try:
        entry = body["entry"][0]["changes"][0]["value"]
        messages = entry.get("messages", [])
        if not messages:
            return {"status": "ignored"}

        phone_number_id = entry["metadata"]["phone_number_id"]
        msg = messages[0]
        msg_type = msg.get("type")
        if msg_type not in ("text", "audio", "image", "document"):
            return {"status": "unsupported_type_ignored", "type": msg_type}

        with get_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT id FROM whatsflow_businesses WHERE whatsapp_phone_id = %s", (phone_number_id,))
            row = cur.fetchone()
            if not row:
                return {"status": "unlinked_phone_number"}
            business_id = row[0]

        msg_id = (msg.get("id") or "").strip()
        if msg_id and not await asyncio.to_thread(_claim_webhook_message_id, msg_id):
            return {"status": "duplicate_ignored"}

        background_tasks.add_task(_process_meta_webhook_message, business_id, phone_number_id, msg)
        return {"status": "accepted"}
    except Exception as exc:
        return {"status": "error", "detail": str(exc)}


# Twilio WhatsApp Sandbox / Business Webhook (responds directly with TwiML XML - zero extra API keys needed!)
@app.post("/webhook/twilio", tags=["Twilio WhatsApp Webhook"])
async def receive_twilio_whatsapp_webhook(
    request: Request,
    From: str = Form(...),
    Body: str = Form(...),
    To: str = Form(default=""),
    x_twilio_signature: Optional[str] = Header(default=None, alias="X-Twilio-Signature"),
):
    form_obj = await request.form()
    _verify_twilio_signature(request, {k: str(v) for k, v in form_obj.items()}, x_twilio_signature)

    from_phone = normalize_phone(From.replace("whatsapp:", "").strip())
    to_number = To.replace("whatsapp:", "").strip()
    text_body = Body.strip()

    business_id = 1
    if to_number:
        try:
            with get_conn() as conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT id FROM whatsflow_businesses WHERE whatsapp_phone_id IN (%s, %s) LIMIT 1",
                    (to_number, To.strip()),
                )
                row = cur.fetchone()
                if row:
                    business_id = row[0]
        except Exception:
            business_id = 1

    if await asyncio.to_thread(is_chat_ai_paused, business_id, from_phone):
        await asyncio.to_thread(save_message, business_id, from_phone, "user", text_body)
        return Response(content='<?xml version="1.0" encoding="UTF-8"?><Response></Response>', media_type="application/xml")

    try:
        result = await asyncio.to_thread(handle_whatsapp_message, business_id, from_phone, text_body)
        reply_text = result.get("reply") or "Sorry, I could not process that right now. Please try again."
    except Exception:
        reply_text = "Sorry, our AI sales assistant is briefly busy. Please try again in a moment."

    twiml = f'<?xml version="1.0" encoding="UTF-8"?><Response><Message>{xml_escape(reply_text)}</Message></Response>'
    return Response(content=twiml, media_type="application/xml")
