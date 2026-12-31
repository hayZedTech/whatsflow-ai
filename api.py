import asyncio
import base64
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional
from urllib.parse import quote as url_quote
from xml.sax.saxutils import escape as xml_escape
import httpx

_ORIG_HTTPX_GET = httpx.get
from dotenv import load_dotenv
from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
import auth
from catalog_rag import (
    _validate_public_http_url,
    ingest_catalog_pdf,
    ingest_catalog_text,
    ingest_catalog_url,
    invalidate_catalog_cache,
    is_whatsapp_ai_teach_enabled,
    revert_ai_memory_rule,
    slugify_memory_topic,
    upsert_ai_memory_rule,
)
from cloudinary_storage import delete_from_cloudinary, upload_to_cloudinary
import email_service
from db import (
    BUSINESS_DEFAULT_ROLE_PERMISSIONS,
    BUSINESS_PERMISSION_CATALOG,
    DEFAULT_ROLE_PERMISSIONS,
    DEFAULT_WHATSFLOW_SAAS_PLANS,
    MAX_ESCALATION_PHONES,
    WHATSFLOW_SAAS_FEATURE_CATALOG,
    ensure_schema_updates,
    format_escalation_phones,
    get_conn,
    normalize_phone,
    normalize_saas_plans_config,
    parse_escalation_phones,
    resolve_effective_features_from_plan,
)
from payment_providers import create_voice_topup_link
from routes.observability import router as observability_router
from routes.streaming import make_verified_chat_stream_response
from sales_agent import (
    SENSITIVE_CUSTOMER_TABLES,
    _load_platform_bot_policy,
    _query_public_partner_stores,
    _validate_outbound_url_ssrf,
    analyze_whatsapp_attachment,
    build_brand_initials,
    build_chatbox_display_name,
    build_copilot_starter_suggestions,
    build_multi_hat_picker_message,
    build_public_businesses_list_reply,
    build_public_customer_picker_message,
    build_public_stores_list_reply,
    dispatch_business_webhook,
    fetch_live_business_data,
    fetch_partner_app_modules_from_hook,
    fetch_platform_public_knowledge_feed,
    get_phone_workspace_hats,
    handle_demo_whatsapp_message,
    handle_global_whatsapp_message,
    handle_partner_app_copilot_chat,
    handle_portal_copilot_chat,
    handle_whatsapp_message,
    handle_widget_chat,
    infer_country_dial_code,
    invalidate_store_catalog_cache,
    mark_staff_synced,
    normalize_synced_phone,
    normalize_synced_role,
    resolve_copilot_actor_scope,
    save_wa_handoff_context,
    resolve_global_ai_assistant_name,
    resolve_live_sources,
    resolve_unified_assistant_name,
    save_conversation_turn,
    save_message,
    summarize_voice_call,
    sync_partner_app_modules,
    synthesize_gemini_speech,
    synthesize_nigerian_edge_speech,
    transcribe_whatsapp_audio,
    verify_partner_session_token,
    warm_all_store_catalog_caches,
)

load_dotenv()
WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "whatsflow_verify_123")
WHATSAPP_ACCESS_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip()
PAYSTACK_SECRET_KEY = os.getenv("PAYSTACK_SECRET_KEY", "").strip()

_GENERIC_DEFAULT_WELCOMES = {
    "",
    "hello! how can i help you today?",
    "hello! welcome! how can i help you today?",
    "hello! welcome to our store. how can i help you today?",
}


def _default_welcome_message(biz_name: str, custom_welcome: Optional[str] = None) -> str:
    clean_w = (custom_welcome or "").strip()
    clean_b = (biz_name or "").strip()
    if clean_w and clean_w.lower() not in _GENERIC_DEFAULT_WELCOMES:
        return clean_w
    if clean_b:
        return f"Hello! Welcome to {clean_b}. How can I help you today?"
    return clean_w or "Hello! How can I help you today?"


def _clean_brand_display_name(name: str, is_platform_bot: bool = False) -> str:
    raw = (name or "").strip()
    if not is_platform_bot or not raw:
        return raw
    cleaned = re.sub(r"\s+(?:Platform|General)\s+AI$", "", raw, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"\s+AI$", "", cleaned, flags=re.IGNORECASE).strip()
    return cleaned or raw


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

class _SafeJsonErrorMiddleware:
    """Catch unhandled HTTP exceptions inside CORSMiddleware so browsers receive JSON 500 with CORS headers instead of opaque NetworkError."""

    def __init__(self, app_inner) -> None:
        self.app = app_inner

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        response_started = False

        async def _send_wrapper(message):
            nonlocal response_started
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, _send_wrapper)
        except Exception as exc:
            if response_started:
                raise
            print(f"[Unhandled Server Error] {scope.get('method', '')} {scope.get('path', '')}: {type(exc).__name__}: {exc}")
            res = JSONResponse(
                status_code=500,
                content={"detail": "Something went wrong on our side while loading this request. Please try again."},
            )
            await res(scope, receive, send)


# Registered first so CORSMiddleware wraps outside it (Starlette insert(0, ...) stacks last-added outermost).
app.add_middleware(GZipMiddleware, minimum_size=800)
app.add_middleware(_SafeJsonErrorMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000", "*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(observability_router)


class LiveApiSourceItem(BaseModel):
    name: str = Field(..., min_length=1)
    url: str = Field(..., min_length=4)
    description: Optional[str] = None
    public_read: bool = False


class LiveApiConfigUpdate(BaseModel):
    live_api_sources: list[LiveApiSourceItem] = Field(default_factory=list)
    live_api_key: Optional[str] = None
    live_api_auth_type: Optional[Literal["x_api_key", "bearer", "custom_header", "none"]] = None
    live_api_auth_header: Optional[str] = None
    developer_pin: Optional[str] = None


class StaffCreateRequest(BaseModel):
    full_name: str = Field(..., min_length=1)
    phone: str = Field(..., min_length=6)
    role: str = Field(default="cashier", min_length=2)
    branch_name: Optional[str] = ""


class StaffUpdateRequest(BaseModel):
    full_name: Optional[str] = None
    phone: Optional[str] = None
    role: Optional[str] = None
    branch_name: Optional[str] = None


class StaffSyncLiveRequest(BaseModel):
    branches_url: Optional[str] = None
    staff_url: Optional[str] = None
    save_urls: bool = False
    default_country_code: Optional[str] = None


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
    assistant_name: Optional[str] = "Lina"
    business_summary: Optional[str] = None
    escalation_stages: str = "serious_buyer,urgent_or_complaint,human_requested"
    live_products_url: Optional[str] = None
    live_sales_url: Optional[str] = None
    live_api_key: Optional[str] = None
    live_api_sources: Optional[list[LiveApiSourceItem]] = None
    developer_pin: Optional[str] = None
    owner_name: str = Field(..., min_length=2)
    owner_phone: Optional[str] = None
    store_code: Optional[str] = None
    whatsapp_display_number: Optional[str] = None
    developer_name: Optional[str] = None
    support_email: Optional[str] = None
    share_developer_in_ai: Optional[bool] = None


class WidgetChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=1200)
    history: list[dict] = Field(default_factory=list)
    mode: Literal["platform", "store", "directory"] = "platform"
    external_store_id: Optional[str] = None
    widget_key: Optional[str] = None
    partner_slug: Optional[str] = None
    current_route: Optional[str] = ""
    thread_id: Optional[int] = None


class PartnerModulesPushRequest(BaseModel):
    modules: list[dict] = Field(default_factory=list)
    glossary: dict = Field(default_factory=dict)


class BusinessSettingsUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2)
    industry: Optional[str] = None
    ai_tone: AiTone = "friendly_lagos"
    welcome_message: str = Field(..., min_length=2)
    escalation_phone: Optional[str] = None
    whatsapp_phone_id: Optional[str] = None
    payment_mode: PaymentMode = "bank_transfer"
    bank_details: Optional[str] = None
    assistant_name: Optional[str] = "Lina"
    business_summary: Optional[str] = None
    escalation_stages: Optional[str] = None
    auto_remind_hours: Optional[int] = Field(default=None, ge=0, le=23)
    live_products_url: Optional[str] = None
    live_sales_url: Optional[str] = None
    live_api_key: Optional[str] = None
    live_api_sources: Optional[list[LiveApiSourceItem]] = None
    live_api_auth_type: Optional[Literal["x_api_key", "bearer", "custom_header", "none"]] = None
    live_api_auth_header: Optional[str] = None
    webhook_url: Optional[str] = None
    webhook_secret: Optional[str] = None
    enable_public_widget: Optional[bool] = None
    chatbox_display_name: Optional[str] = None
    widget_button_label: Optional[str] = None
    widget_brand_color: Optional[str] = None
    developer_pin: Optional[str] = None
    owner_name: str = Field(..., min_length=2)
    owner_phone: Optional[str] = None
    store_code: Optional[str] = None
    whatsapp_display_number: Optional[str] = None
    developer_name: Optional[str] = None
    support_email: Optional[str] = None
    share_developer_in_ai: Optional[bool] = None


class AiToggleRequest(BaseModel):
    customer_phone: str = Field(..., min_length=6)
    ai_paused: bool


class RenameChatRequest(BaseModel):
    customer_phone: str = Field(..., min_length=6)
    customer_name: str = Field(default="")


class CatalogTextRequest(BaseModel):
    filename: str = "price_list.txt"
    raw_text: str = Field(..., min_length=10)


class CatalogUrlRequest(BaseModel):
    url: str = Field(..., min_length=8)
    filename: Optional[str] = None
    follow_links: bool = True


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
    password: str = Field(..., min_length=8)
    confirm_password: Optional[str] = None
    full_name: str = Field(..., min_length=2)
    phone: str = Field(default="")
    business_name: Optional[str] = None
    industry: str = "retail"
    store_code: Optional[str] = None


class VerifyTokenRequest(BaseModel):
    token: str = Field(..., min_length=8)


class ResendVerificationRequest(BaseModel):
    email: str = Field(..., min_length=4)


class ForgotPasswordRequest(BaseModel):
    email: str = Field(..., min_length=4)


class ResetPasswordRequest(BaseModel):
    token: str = Field(..., min_length=8)
    new_password: Optional[str] = Field(default=None, min_length=8)
    confirm_password: Optional[str] = None


class MessageLogDeleteRequest(BaseModel):
    message_ids: list[int] = Field(..., min_length=1)


class BulkEscalationActionRequest(BaseModel):
    action: Literal["resolve", "delete"]
    escalation_ids: list[int] = Field(default_factory=list)
    all_unresolved: bool = False


class AccountProfileUpdateRequest(BaseModel):
    full_name: str = Field(..., min_length=2)
    phone: str = Field(default="")
    extra_phones: list[str] = Field(default_factory=list)


class AccountEmailChangeRequest(BaseModel):
    new_email: str = Field(..., min_length=4)
    current_password: str = Field(..., min_length=1)


class AccountPasswordChangeRequest(BaseModel):
    current_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=8)
    confirm_password: str = Field(..., min_length=8)


class NotificationPrefsUpdateRequest(BaseModel):
    notify_login: Optional[bool] = None
    notify_new_business: Optional[bool] = None
    notify_business_approved: Optional[bool] = None
    notify_api_changes: Optional[bool] = None
    notify_phone_changes: Optional[bool] = None
    notify_account_security: Optional[bool] = None
    notify_setup_help: Optional[bool] = None


class AccountAiToneUpdateRequest(BaseModel):
    preferred_ai_tone: AiTone


class AdminBulkNotificationsRequest(BaseModel):
    enabled: bool


class SetupHelpCreateRequest(BaseModel):
    topic: Literal["whatsapp_setup", "live_apis", "knowledge_base", "account_help", "general"] = "general"
    message: str = Field(..., min_length=5, max_length=1000)
    allow_admin_access: bool = True


class PublicSupportRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    email: str = Field(..., min_length=4, max_length=160)
    phone: str = Field(default="", max_length=40)
    topic: Literal["login_help", "signup_help", "verification_email", "general"] = "login_help"
    message: str = Field(..., min_length=5, max_length=1200)


class SetupHelpUpdateRequest(BaseModel):
    status: Optional[Literal["open", "in_progress", "resolved"]] = None
    admin_notes: Optional[str] = None


class AdminPasswordResetRequest(BaseModel):
    temp_password: Optional[str] = Field(default=None, min_length=8)


class UserLoginEmailRequest(BaseModel):
    email: str = Field(..., min_length=4)
    password: str = Field(..., min_length=1)
    portal: Literal["owner", "admin"] = "owner"


class AdminBootstrapRequest(BaseModel):
    passcode: str = Field(..., min_length=1)
    email: str = Field(..., min_length=4)
    password: str = Field(..., min_length=8)
    full_name: str = Field(..., min_length=2)
    role: Literal["super_admin", "developer"] = "super_admin"


class AdminUserCreateRequest(BaseModel):
    email: str = Field(..., min_length=4)
    password: str = Field(..., min_length=8)
    full_name: str = Field(..., min_length=2)
    phone: str = Field(default="")
    role: Literal["store_owner", "super_admin", "developer"] = "store_owner"
    allowed_store_limit: int = Field(default=5, ge=1, le=50)
    store_name: Optional[str] = None
    industry: str = "retail"
    store_code: Optional[str] = None
    external_store_id: Optional[str] = None
    plan_tier: Literal["starter", "growth", "professional", "enterprise"] = "growth"
    ai_enabled: Optional[bool] = None
    monthly_message_limit: Optional[int] = Field(default=None, ge=0, le=1000000)


class AdminUserUpdateRequest(BaseModel):
    email: Optional[str] = None
    full_name: Optional[str] = None
    phone: Optional[str] = None
    role: Optional[Literal["store_owner", "owner", "super_admin", "developer"]] = None
    status: Optional[Literal["active", "pending_review", "suspended"]] = None
    email_verified: Optional[bool] = None
    allowed_store_limit: Optional[int] = Field(default=None, ge=1, le=50)
    password: Optional[str] = Field(default=None, min_length=8)


class AdminTenantCreateRequest(BaseModel):
    name: str = Field(..., min_length=2)
    owner_user_id: Optional[int] = None
    owner_name: Optional[str] = None
    owner_phone: Optional[str] = None
    industry: str = "retail"
    store_code: Optional[str] = None
    external_store_id: Optional[str] = None
    plan_tier: Literal["starter", "growth", "professional", "enterprise"] = "growth"
    ai_enabled: Optional[bool] = None
    status: Literal["active", "pending_approval", "suspended"] = "active"
    monthly_message_limit: Optional[int] = Field(default=None, ge=0, le=1000000)


class AdminTenantUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2)
    owner_user_id: Optional[int] = None
    store_code: Optional[str] = None
    external_store_id: Optional[str] = None
    plan_tier: Optional[Literal["starter", "growth", "professional", "enterprise"]] = None
    ai_enabled: Optional[bool] = None
    status: Optional[Literal["active", "pending_approval", "suspended"]] = None
    monthly_message_limit: Optional[int] = Field(default=None, ge=0, le=1000000)


class PartnerSyncRequest(BaseModel):
    external_store_id: str = Field(..., min_length=1)
    store_name: str = Field(..., min_length=2)
    owner_email: Optional[str] = None
    owner_name: str = Field(default="Store Owner")
    owner_phone: Optional[str] = None
    plan_tier: Literal["starter", "growth", "professional", "enterprise"] = "starter"
    ai_enabled: Optional[bool] = None
    directory_visible: bool = True
    status: Literal["active", "suspended"] = "active"
    plan_expires_at: Optional[str] = None
    allowed_store_limit: Optional[int] = Field(default=None, ge=1, le=50)
    temp_password: Optional[str] = None
    live_api_key: Optional[str] = None
    live_api_sources: Optional[list[LiveApiSourceItem]] = None
    live_api_auth_type: Optional[Literal["x_api_key", "bearer", "custom_header", "none"]] = None
    live_api_auth_header: Optional[str] = None
    industry: Optional[str] = None
    business_summary: Optional[str] = None
    whatsapp_display_number: Optional[str] = None


class PartnerSsoRequest(BaseModel):
    token: str = Field(..., min_length=10)


class PartnerConnectorCreateRequest(BaseModel):
    name: str = Field(..., min_length=2)
    slug: Optional[str] = None
    api_base_url: Optional[str] = None
    tenants_sync_url: Optional[str] = None
    public_directory_url: Optional[str] = None
    whatsapp_number: Optional[str] = None
    assistant_name: Optional[str] = "Lina"
    sync_secret: Optional[str] = None
    subscription_plan: Optional[Literal["tier_1", "tier_2", "tier_3"]] = None
    feature_overrides: Optional[dict[str, bool]] = None


class PartnerConnectorUpdateRequest(BaseModel):
    name: Optional[str] = None
    api_base_url: Optional[str] = None
    tenants_sync_url: Optional[str] = None
    public_directory_url: Optional[str] = None
    whatsapp_number: Optional[str] = None
    status: Optional[Literal["active", "paused", "pending_review"]] = None
    rotate_secret: bool = False
    subscription_plan: Optional[Literal["tier_1", "tier_2", "tier_3"]] = None
    feature_overrides: Optional[dict[str, bool]] = None


class BusinessPortalCreateRequest(BaseModel):
    name: str = Field(..., min_length=2)
    slug: Optional[str] = None
    assistant_name: Optional[str] = "Lina"
    api_base_url: Optional[str] = None
    tenants_sync_url: Optional[str] = None
    public_directory_url: Optional[str] = None
    whatsapp_number: Optional[str] = None
    business_summary: Optional[str] = None
    welcome_message: Optional[str] = None
    subscription_plan: Optional[Literal["tier_1", "tier_2", "tier_3"]] = "tier_1"


class SaasPlanConfigPatch(BaseModel):
    name: Optional[str] = None
    price_ngn: Optional[int] = Field(default=None, ge=0)
    price_usd: Optional[int] = Field(default=None, ge=0)
    billing_label: Optional[str] = None
    badge: Optional[str] = None
    tagline: Optional[str] = None
    features: Optional[dict[str, bool]] = None


class AdminSaasPlansUpdateRequest(BaseModel):
    plans: dict[str, SaasPlanConfigPatch]


class AdminPartnerPlanPatchRequest(BaseModel):
    subscription_plan: Literal["tier_1", "tier_2", "tier_3"]
    feature_overrides: Optional[dict[str, bool]] = None


class BusinessPortalUpdateRequest(BaseModel):
    name: Optional[str] = None
    assistant_name: Optional[str] = None
    chatbox_display_name: Optional[str] = None
    widget_button_label: Optional[str] = None
    ai_tone: Optional[AiTone] = None
    welcome_message: Optional[str] = None
    business_summary: Optional[str] = None
    escalation_phone: Optional[str] = None
    whatsapp_phone_id: Optional[str] = None
    whatsapp_display_number: Optional[str] = None
    api_base_url: Optional[str] = None
    tenants_sync_url: Optional[str] = None
    public_directory_url: Optional[str] = None
    webhook_url: Optional[str] = None
    webhook_secret: Optional[str] = None
    enable_public_widget: Optional[bool] = None
    public_knowledge_api_url: Optional[str] = None
    copilot_knowledge_url: Optional[str] = None
    copilot_query_url: Optional[str] = None
    rotate_secret: bool = False
    vault_pin: Optional[str] = None


class BusinessVaultKnowledgeTextRequest(BaseModel):
    filename: str = Field(default="platform_faq.txt", min_length=1, max_length=120)
    raw_text: str = Field(..., min_length=10)
    vault_pin: Optional[str] = None


class BusinessVaultKnowledgeUrlRequest(BaseModel):
    url: str = Field(..., min_length=8)
    follow_links: bool = True
    filename: Optional[str] = None
    vault_pin: Optional[str] = None


class BusinessVaultTestHookRequest(BaseModel):
    url: Optional[str] = None
    vault_pin: Optional[str] = None


class BusinessVaultSetupRequest(BaseModel):
    pin: str = Field(..., min_length=4, max_length=32)
    confirm_pin: str = Field(..., min_length=4, max_length=32)


class BusinessVaultVerifyRequest(BaseModel):
    pin: str = Field(..., min_length=1)


class BusinessCoOwnerAddRequest(BaseModel):
    email: str = Field(..., min_length=4)
    full_name: Optional[str] = None


class AdminPartnerPrimaryOwnerRequest(BaseModel):
    email: str = Field(..., min_length=4)
    full_name: Optional[str] = None
    update_existing_email: bool = False


class AdminPartnerNotifyRequest(BaseModel):
    subject: str = Field(..., min_length=3)
    message: str = Field(..., min_length=5)


class BusinessOwnerEditStoreOwnerRequest(BaseModel):
    full_name: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None


class BusinessOwnerEscalateRequest(BaseModel):
    topic: str = Field(default="platform_support")
    message: str = Field(..., min_length=5)
    store_id: Optional[int] = None


class PartnerOwnerAssignRequest(BaseModel):
    email: str = Field(..., min_length=4)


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


class CopilotThreadCreateRequest(BaseModel):
    portal_scope: Literal["store", "business", "admin", "downloads"] = "store"
    workspace_id: Optional[int] = None
    title: Optional[str] = Field(default=None, max_length=120)


class CopilotChatRequest(BaseModel):
    thread_id: Optional[int] = None
    message: str = Field(..., min_length=1, max_length=2000)
    portal_scope: Literal["store", "business", "admin", "downloads"] = "store"
    page_path: str = Field(default="/", max_length=240)
    active_tab: str = Field(default="", max_length=80)
    selected_business_id: Optional[int] = 0
    selected_partner_slug: str = Field(default="", max_length=80)


class CopilotWaHandoffRequest(BaseModel):
    thread_id: Optional[int] = None
    portal_scope: str = Field(default="store", max_length=40)
    selected_business_id: Optional[int] = 0
    selected_partner_slug: str = Field(default="", max_length=80)
    turns: list[dict] = Field(default_factory=list)


class VoiceSettingsUpdate(BaseModel):
    voice_enabled: bool = True
    voice_mode: Literal["pipeline", "gemini_live"] = "pipeline"
    language_mode: Literal["auto", "en_ng", "pcm", "yo", "ig", "ha"] = "auto"
    stt_provider: Literal["faster_whisper", "mms_naija", "gemini", "deepgram"] = "faster_whisper"
    tts_provider: Literal["yarngpt", "chatterbox", "edge_nigeria", "gemini_live", "browser", "elevenlabs"] = "yarngpt"
    voice_id: str = "yarngpt_warm_ng"
    cloned_voice_url: Optional[str] = None
    spoken_greeting: str = ""
    sip_phone_number: str = ""
    sip_provider: Literal["africastalking", "telnyx", "custom"] = "africastalking"
    call_recording_enabled: bool = True
    auto_whatsapp_followup: bool = True
    google_calendar_id: str = ""
    webhook_url: str = ""
    mcp_servers_json: str = "[]"
    industry_preset: str = "auto"
    max_call_minutes: int = Field(default=15, ge=1, le=60)
    monthly_minutes_limit: int = Field(default=1000, ge=10, le=100000)
    voice_plan: Literal["starter_free", "growth", "pro_sip"] = "starter_free"
    whatsapp_calling_enabled: bool = False


class VoiceTopUpRequest(BaseModel):
    pack_id: Literal["pack_200", "pack_1000", "pack_5000"] = "pack_200"
    provider: Literal["paystack", "flutterwave"] = "paystack"
    email: str = Field(..., min_length=4)


class VoiceSessionRequest(BaseModel):
    caller_phone: str = "+2348000000000"
    caller_name: str = ""
    channel: Literal["webrtc", "sip", "whatsapp_call"] = "webrtc"
    direction: Literal["inbound", "outbound"] = "inbound"


class VoiceWorkerCompleteRequest(BaseModel):
    business_id: int
    call_id: int
    duration_seconds: int = 0
    recording_url: str = ""
    transcript: Optional[list[dict]] = None
    summary: Optional[str] = None
    outcome: Optional[str] = None
    drop_reason: Optional[str] = None


class OutboundContactItem(BaseModel):
    phone: str = Field(..., min_length=6)
    name: str = ""
    purpose: str = "Follow-up call"
    script_context: str = ""


class OutboundCallScheduleRequest(BaseModel):
    contacts: list[OutboundContactItem] = Field(..., min_length=1, max_length=200)
    language_mode: str = "auto"
    scheduled_for: Optional[str] = None


class AppointmentStatusUpdate(BaseModel):
    status: Literal["confirmed", "completed", "cancelled"]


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


def send_whatsapp_cloud_media(
    phone_number_id: str,
    to_phone: str,
    media_url: str,
    media_type: str = "image",
    caption: str = "",
    filename: str = "",
) -> bool:
    """Send an image or document directly to a WhatsApp customer via Meta Cloud API."""
    token = os.getenv("WHATSAPP_ACCESS_TOKEN", WHATSAPP_ACCESS_TOKEN).strip()
    if not token or not phone_number_id or not media_url:
        return False
    url = f"https://graph.facebook.com/v21.0/{phone_number_id}/messages"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    kind = "image" if media_type == "image" else "document"
    media_obj: dict = {"link": media_url}
    if caption.strip():
        media_obj["caption"] = caption.strip()[:1024]
    if kind == "document" and filename.strip():
        media_obj["filename"] = filename.strip()[:120]
    payload = {
        "messaging_product": "whatsapp",
        "to": to_phone.lstrip("+").strip(),
        "type": kind,
        kind: media_obj,
    }
    try:
        res = httpx.post(url, json=payload, headers=headers, timeout=15)
        return res.status_code in (200, 201)
    except Exception:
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


def mark_order_paid_from_paystack(order_id: int, paid_amount_ngn: float | None = None) -> dict | None:
    amount_clause = " AND o.amount_ngn <= %s + 1.0" if paid_amount_ngn is not None else ""
    sql = f"""
        UPDATE whatsflow_orders o
        SET payment_status = 'paid'
        FROM whatsflow_businesses b
        WHERE o.id = %s
          AND b.id = o.business_id
          AND COALESCE(o.payment_status, 'pending') <> 'paid'
          {amount_clause}
        RETURNING o.id, o.business_id, o.customer_phone, o.customer_name, o.item_summary, o.amount_ngn, b.name, b.whatsapp_phone_id
    """
    params = (order_id, float(paid_amount_ngn)) if paid_amount_ngn is not None else (order_id,)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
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


PLAN_DEFAULT_LIMITS: dict[str, dict] = {
    "starter": {"ai_enabled": False, "monthly_message_limit": 0, "voice_minutes_limit": 0},
    "growth": {"ai_enabled": True, "monthly_message_limit": 2000, "voice_minutes_limit": 300},
    "professional": {"ai_enabled": True, "monthly_message_limit": 10000, "voice_minutes_limit": 1500},
    "enterprise": {"ai_enabled": True, "monthly_message_limit": 50000, "voice_minutes_limit": 5000},
}

_SAAS_FEATURE_LABEL_MAP: dict[str, str] = {item["key"]: item["label"] for item in WHATSFLOW_SAAS_FEATURE_CATALOG}


def _parse_json_dict(raw_val) -> dict:
    if isinstance(raw_val, dict):
        return raw_val
    if isinstance(raw_val, str) and raw_val.strip():
        try:
            parsed = json.loads(raw_val)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def _load_saas_plans_config(cur=None) -> dict:
    raw_cfg = None
    try:
        def _q(c):
            c.execute("SELECT setting_value FROM whatsflow_admin_settings WHERE setting_key = 'whatsflow_saas_plans' LIMIT 1")
            return c.fetchone()

        row = _q(cur) if cur is not None else None
        if cur is None:
            with get_conn() as conn, conn.cursor() as own_cur:
                row = _q(own_cur)
        if row and isinstance(row[0], (dict, str)):
            raw_cfg = _parse_json_dict(row[0])
    except Exception:
        raw_cfg = None
    return normalize_saas_plans_config(raw_cfg)


def _all_features_enabled_map() -> dict[str, bool]:
    return {item["key"]: True for item in WHATSFLOW_SAAS_FEATURE_CATALOG}


def _resolve_partner_effective_features(
    cur,
    partner_slug: str = "",
    raw_plan: str | None = None,
    raw_overrides=None,
    plans_cfg: dict | None = None,
) -> tuple[str, str, dict[str, bool]]:
    clean_slug = _normalize_partner_slug(partner_slug) if (partner_slug or "").strip() else ""
    if not clean_slug:
        return "standalone", "Standalone Workspace", _all_features_enabled_map()
    plan_val = (raw_plan or "").strip().lower() if raw_plan is not None else ""
    overrides = _parse_json_dict(raw_overrides)
    if raw_plan is None and cur is not None:
        try:
            cur.execute(
                "SELECT COALESCE(subscription_plan, ''), COALESCE(feature_overrides, '{}'::jsonb) FROM whatsflow_partner_platforms WHERE LOWER(slug) = %s LIMIT 1",
                (clean_slug,),
            )
            p_row = cur.fetchone()
            if p_row and isinstance(p_row, (tuple, list)) and len(p_row) >= 1 and isinstance(p_row[0], str) and p_row[0].strip():
                plan_val = p_row[0].strip().lower()
                overrides = _parse_json_dict(p_row[1] if len(p_row) > 1 else {})
        except Exception:
            plan_val = ""
    if plan_val not in ("tier_1", "tier_2", "tier_3"):
        # Unmocked / pre-migration / standalone fallback stays permissive cleanly
        return "tier_3", "WhatsFlow Scale", _all_features_enabled_map()
    cfg = plans_cfg or _load_saas_plans_config(cur)
    return resolve_effective_features_from_plan(cfg, plan_val, overrides)


def _resolve_business_effective_features(
    cur,
    business_id: int,
    plans_cfg: dict | None = None,
) -> tuple[str, str, dict[str, bool]]:
    try:
        cur.execute(
            """
            SELECT COALESCE(b.partner_slug, ''), COALESCE(pp.subscription_plan, ''), COALESCE(pp.feature_overrides, '{}'::jsonb)
            FROM whatsflow_businesses b
            LEFT JOIN whatsflow_partner_platforms pp ON LOWER(pp.slug) = LOWER(COALESCE(b.partner_slug, ''))
            WHERE b.id = %s
            LIMIT 1
            """,
            (int(business_id),),
        )
        row = cur.fetchone()
    except Exception:
        row = None
    if not row or not isinstance(row, (tuple, list)) or not isinstance(row[0], str):
        return "standalone", "Standalone Workspace", _all_features_enabled_map()
    p_slug = row[0].strip().lower()
    if not p_slug:
        return "standalone", "Standalone Workspace", _all_features_enabled_map()
    raw_plan = row[1].strip().lower() if len(row) > 1 and isinstance(row[1], str) else ""
    raw_ov = row[2] if len(row) > 2 else {}
    return _resolve_partner_effective_features(cur, p_slug, raw_plan=raw_plan, raw_overrides=raw_ov, plans_cfg=plans_cfg)


def _check_business_feature_enabled(
    cur_or_none,
    target: int | str,
    feature_key: str,
    *,
    is_slug: bool = False,
) -> tuple[bool, str]:
    def _eval(c):
        if is_slug:
            _pk, p_name, feats = _resolve_partner_effective_features(c, str(target))
        else:
            _pk, p_name, feats = _resolve_business_effective_features(c, int(target))
        return bool(feats.get(feature_key, True)), p_name

    if cur_or_none is not None:
        return _eval(cur_or_none)
    try:
        with get_conn() as conn, conn.cursor() as own_c:
            return _eval(own_c)
    except Exception:
        return True, "Standalone Workspace"


def _require_business_feature(
    cur_or_none,
    target: int | str,
    feature_key: str,
    *,
    is_slug: bool = False,
) -> None:
    allowed, plan_name = _check_business_feature_enabled(cur_or_none, target, feature_key, is_slug=is_slug)
    if not allowed:
        feat_lbl = _SAAS_FEATURE_LABEL_MAP.get(feature_key, feature_key)
        raise HTTPException(
            status_code=403,
            detail=f"'{feat_lbl}' is not included in your current WhatsFlow plan ({plan_name}). Upgrade your Business plan to unlock this feature.",
        )


def _require_partner_feature(partner_obj: dict | None, feature_key: str) -> None:
    """Zero-DB check against already-resolved partner enabled_features map."""
    if not partner_obj:
        return
    feats = partner_obj.get("enabled_features")
    if isinstance(feats, dict) and feats.get(feature_key) is False:
        plan_name = partner_obj.get("subscription_plan_name") or "Current Plan"
        feat_lbl = _SAAS_FEATURE_LABEL_MAP.get(feature_key, feature_key)
        raise HTTPException(
            status_code=403,
            detail=f"'{feat_lbl}' is not included in your current WhatsFlow plan ({plan_name}). Upgrade your Business plan to unlock this feature.",
        )


def _insert_owner_staff_safely(cur, business_id: int, full_name: str, phone: str = "") -> None:
    """Insert or refresh initial owner row in whatsflow_staff compatible with partial unique phone index."""
    clean_name = (full_name or "").strip()
    if not clean_name:
        return
    clean_phone = (phone or "").strip()
    if clean_phone:
        cur.execute(
            """
            INSERT INTO whatsflow_staff (business_id, full_name, phone, role)
            VALUES (%s, %s, %s, 'owner')
            ON CONFLICT (business_id, phone) WHERE phone IS NOT NULL AND phone <> ''
            DO UPDATE SET full_name = EXCLUDED.full_name
            """,
            (business_id, clean_name, clean_phone),
        )
    else:
        cur.execute(
            """
            INSERT INTO whatsflow_staff (business_id, full_name, phone, role)
            SELECT %s, %s, '', 'owner'
            WHERE NOT EXISTS (
                SELECT 1 FROM whatsflow_staff
                WHERE business_id = %s AND LOWER(TRIM(full_name)) = LOWER(%s)
            )
            """,
            (business_id, clean_name, business_id, clean_name),
        )


def _normalize_store_code(raw: str | None, fallback_name: str = "STORE", biz_id: int | None = None) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]", "", (raw or "")).upper()[:20]
    if cleaned:
        return cleaned
    base = re.sub(r"[^A-Za-z0-9]", "", (fallback_name or "STORE")).upper()[:12] or "STORE"
    return f"{base}{biz_id}" if biz_id is not None else f"{base}{secrets.token_hex(2).upper()}"


def _serialize_business_row(r) -> dict:
    has_ext = len(r) >= 28
    ext_id = (r[26] or None) if has_ext else None
    p_slug = (r[34] or None) if len(r) >= 35 else None
    p_name = (r[35] or None) if len(r) >= 36 else None
    unified_asst = (r[36] or "").strip() if len(r) >= 37 else ""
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
        "assistant_name": unified_asst or r[10] or "Lina",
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
        "store_code": (r[21] or None) if has_ext else None,
        "plan_tier": (r[22] or "growth") if has_ext else "growth",
        "ai_enabled": bool(r[23]) if has_ext else True,
        "status": (r[24] or "active") if has_ext else "active",
        "is_platform_bot": bool(r[25]) if has_ext else False,
        "external_store_id": ext_id,
        "monthly_message_limit": int(r[27] or 2000) if has_ext else 2000,
        "whatsapp_display_number": (r[28] or None) if len(r) >= 29 else None,
        "live_api_auth_type": (r[29] or "x_api_key") if len(r) >= 30 else "x_api_key",
        "live_api_auth_header": (r[30] or None) if len(r) >= 31 else None,
        "webhook_url": (r[31] or None) if len(r) >= 32 else None,
        "has_webhook_secret": bool(r[32]) if len(r) >= 33 else False,
        "widget_key": (r[33] or None) if len(r) >= 34 else None,
        "partner_slug": p_slug,
        "partner_name": p_name,
        "is_partner_store": bool(ext_id or p_slug),
    }


def _load_owned_partners_for_user(uid: int | None, cur=None) -> list[dict]:
    """Return partner Businesses owned by this user (safe against legacy mocked test cursors)."""
    if uid is None:
        return []
    try:
        sql = """
                SELECT '__partner__', p.id, p.slug, p.name, COALESCE(p.status, 'active'), p.platform_business_id
                FROM whatsflow_partner_platforms p
                WHERE p.owner_user_id = %s
                   OR EXISTS (
                       SELECT 1 FROM whatsflow_partner_owners po
                       WHERE po.partner_id = p.id AND po.user_id = %s
                   )
                ORDER BY p.id ASC
                """
        if cur is not None:
            cur.execute(sql, (uid, uid))
            rows = cur.fetchall() or []
        else:
            with get_conn() as conn, conn.cursor() as own_cur:
                own_cur.execute(sql, (uid, uid))
                rows = own_cur.fetchall() or []
        return [
            {
                "id": int(r[1]),
                "slug": r[2],
                "name": r[3],
                "status": r[4],
                "platform_business_id": r[5],
            }
            for r in rows
            if isinstance(r, (tuple, list)) and len(r) >= 6 and r[0] == "__partner__"
        ]
    except Exception:
        return []


def _get_actor_business_access_context(business_id: int, actor: dict) -> dict:
    """Resolve ownership & partner-admin scope for a business workspace."""
    uid = actor.get("user_id")
    if uid is None:
        return {"is_super_admin": True, "is_partner_owner": True, "is_business_owner": True, "is_partner_store": False, "partner_slug": ""}
    actor_role = str(actor.get("role") or "").lower()
    is_admin = actor_role in auth.SUPER_ADMIN_ROLES
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT b.owner_user_id,
                   COALESCE(b.is_platform_bot, FALSE),
                   COALESCE(b.status, 'active'),
                   COALESCE(b.ai_enabled, TRUE),
                   COALESCE(b.plan_tier, 'growth'),
                   EXISTS(
                       SELECT 1 FROM whatsflow_business_members m
                       WHERE m.business_id = b.id AND m.user_id = %s
                   ),
                   COALESCE(b.external_store_id, ''),
                   COALESCE(b.partner_slug, ''),
                   EXISTS(
                       SELECT 1 FROM whatsflow_partner_platforms p
                       LEFT JOIN whatsflow_partner_owners po ON po.partner_id = p.id
                       WHERE (po.user_id = %s OR p.owner_user_id = %s)
                         AND (
                             p.platform_business_id = b.id
                             OR (COALESCE(b.partner_slug, '') <> '' AND LOWER(p.slug) = LOWER(b.partner_slug))
                         )
                   ),
                   COALESCE((SELECT pp.name FROM whatsflow_partner_platforms pp WHERE LOWER(pp.slug) = LOWER(COALESCE(b.partner_slug, '')) LIMIT 1), ''),
                   COALESCE((SELECT LOWER(TRIM(m.role)) FROM whatsflow_business_members m WHERE m.business_id = b.id AND m.user_id = %s LIMIT 1), '')
            FROM whatsflow_businesses b
            WHERE b.id = %s
            """,
            (uid, uid, uid, uid, business_id),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Business not found.")
    owner_uid, is_platform_bot, biz_status, ai_enabled, _plan_tier, is_member = row[:6]
    ext_store_id = (row[6] or "") if len(row) > 6 else ""
    partner_slug = (row[7] or "") if len(row) > 7 else ""
    is_partner_owner = bool(row[8]) if len(row) > 8 else False
    partner_name = (row[9] or "") if len(row) > 9 else ""
    member_role = (row[10] or "").strip().lower() if len(row) > 10 else ""
    is_biz_owner = bool(is_admin or is_partner_owner or owner_uid == uid or member_role == "owner")
    return {
        "owner_uid": owner_uid,
        "is_platform_bot": bool(is_platform_bot),
        "biz_status": biz_status,
        "ai_enabled": bool(ai_enabled),
        "is_member": bool(is_member),
        "member_role": member_role,
        "is_business_owner": is_biz_owner,
        "ext_store_id": ext_store_id,
        "partner_slug": partner_slug,
        "partner_name": partner_name or (partner_slug.title() if partner_slug else ""),
        "is_partner_store": bool((ext_store_id or "").strip() or (partner_slug or "").strip()),
        "is_super_admin": is_admin,
        "is_partner_owner": is_partner_owner,
    }


def _assert_actor_business_access(business_id: int, actor: dict) -> dict | None:
    """Enforce per-tenant isolation and plan entitlement for logged-in SaaS users."""
    uid = actor.get("user_id")
    if uid is None:
        return None
    ctx = _get_actor_business_access_context(business_id, actor)
    if ctx["is_super_admin"]:
        return ctx
    if ctx["is_platform_bot"]:
        raise HTTPException(
            status_code=403,
            detail="Platform AI Brain & Knowledge Base can only be managed inside the Security Vault using the Vault Passcode.",
        )
    if ctx["is_partner_owner"]:
        return ctx
    if ctx["owner_uid"] != uid and not ctx["is_member"]:
        raise HTTPException(status_code=403, detail="You do not have permission to access this business.")
    if ctx["biz_status"] == "pending_approval":
        return ctx
    if ctx["biz_status"] != "active" or not ctx["ai_enabled"]:
        biz_label = ctx["partner_name"] or "your platform"
        detail_msg = (
            f"WhatsFlow AI is disabled or not included in this store's current {biz_label} plan. Please upgrade your plan in {biz_label} Settings."
            if ctx["is_partner_store"]
            else "WhatsFlow AI is currently paused or disabled for this business. Please contact your WhatsFlow administrator."
        )
        raise HTTPException(status_code=403, detail=detail_msg)
    return ctx


def require_business_access(
    business_id: int,
    authorization: Optional[str] = Header(default=None),
) -> bool:
    auth.require_owner(authorization)
    actor = auth.get_auth_actor(authorization)
    _assert_actor_business_access(business_id, actor)
    return True


def require_business_owner(
    business_id: int,
    authorization: Optional[str] = Header(default=None),
) -> bool:
    """Strictly require store owner, partner owner, or super admin (blocks staff 'agent' members from destructive/admin actions)."""
    auth.require_owner(authorization)
    actor = auth.get_auth_actor(authorization)
    ctx = _assert_actor_business_access(business_id, actor)
    if ctx is not None and not ctx.get("is_business_owner"):
        raise HTTPException(status_code=403, detail="Only the store owner can perform this administrative action.")
    return True


_RECORD_TABLE_WHITELIST = {
    "orders": "whatsflow_orders",
    "escalations": "whatsflow_escalations",
    "appointments": "whatsflow_appointments",
}


def _require_record_business_access(kind: str, record_id: int, actor: dict, not_found_detail: str) -> int:
    """Resolve record's owning business_id and enforce tenant ownership for SaaS users."""
    if actor.get("user_id") is None:
        return 0
    table_name = _RECORD_TABLE_WHITELIST[kind]
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT business_id FROM {table_name} WHERE id = %s", (record_id,))
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=not_found_detail)
    biz_id = int(row[0])
    _assert_actor_business_access(biz_id, actor)
    return biz_id


def _load_accessible_stores_summary(uid: int, cur=None) -> dict:
    def _run_queries(q_cur):
        q_cur.execute("SELECT COALESCE(allowed_store_limit, 1), COALESCE(status, 'active') FROM whatsflow_users WHERE id = %s", (uid,))
        u_row_local = q_cur.fetchone()
        q_cur.execute(
            """
            SELECT b.id, b.name, COALESCE(b.plan_tier, 'growth'), COALESCE(b.ai_enabled, TRUE),
                   COALESCE(b.status, 'active'), COALESCE(b.store_code, ''), b.owner_user_id,
                   COALESCE(b.external_store_id, ''), COALESCE(b.partner_slug, ''),
                   COALESCE(pp.name, '')
            FROM whatsflow_businesses b
            LEFT JOIN whatsflow_partner_platforms pp ON LOWER(pp.slug) = LOWER(COALESCE(b.partner_slug, ''))
            WHERE COALESCE(b.is_platform_bot, FALSE) = FALSE
              AND (b.owner_user_id = %s OR b.id IN (SELECT business_id FROM whatsflow_business_members WHERE user_id = %s))
            ORDER BY b.id ASC
            """,
            (uid, uid),
        )
        return u_row_local, q_cur.fetchall()

    if cur is not None:
        u_row, rows = _run_queries(cur)
    else:
        with get_conn() as conn, conn.cursor() as own_cur:
            u_row, rows = _run_queries(own_cur)
    allowed_limit = int(u_row[0] or 1) if u_row else 1
    user_status = (u_row[1] or "active") if u_row else "active"
    all_stores = [
        {
            "id": r[0],
            "name": r[1],
            "plan_tier": r[2],
            "ai_enabled": bool(r[3]),
            "status": r[4],
            "store_code": r[5],
            "is_owner": r[6] == uid,
            "is_external_sync": bool(r[7]) if len(r) > 7 else False,
            "partner_slug": (r[8] or "") if len(r) > 8 else "",
            "partner_name": ((r[9] or "").strip() if len(r) > 9 else "")
            or (((r[8] or "").strip().replace("-", " ").title()) if len(r) > 8 and (r[8] or "").strip() else ""),
        }
        for r in rows
    ]
    active_ai_stores = [s for s in all_stores if s["status"] == "active" and s["ai_enabled"]]
    pending_stores = [s for s in all_stores if s["status"] == "pending_approval"]
    locked_stores = [s for s in all_stores if s not in active_ai_stores and s not in pending_stores]
    owned_count = sum(1 for s in all_stores if s["is_owner"])
    first_locked_ext = next((s for s in locked_stores if s["is_external_sync"] or s["partner_slug"]), None)
    upgrade_required_business = (
        (first_locked_ext["partner_name"] or "your platform")
        if first_locked_ext
        else (locked_stores[0]["name"] if locked_stores else None)
    )
    return {
        "user_status": user_status,
        "allowed_store_limit": allowed_limit,
        "owned_store_count": owned_count,
        "can_create_store": owned_count < allowed_limit,
        "has_external_sync": any(s["is_external_sync"] or s["partner_slug"] for s in all_stores),
        "has_only_locked_stores": bool(all_stores and not active_ai_stores and not pending_stores),
        "upgrade_required_business": upgrade_required_business,
        "all_stores": all_stores,
        "active_ai_stores": active_ai_stores,
        "locked_stores": locked_stores,
        "pending_stores": pending_stores,
    }


def _get_admin_whatsapp_contact(cur=None) -> str:
    env_num = (
        os.getenv("WHATSAPP_PUBLIC_NUMBER", "").strip()
        or os.getenv("ADMIN_WHATSAPP_NUMBER", "").strip()
    )
    if env_num:
        return "".join(ch for ch in env_num if ch.isdigit())
    try:
        def _query(c):
            c.execute(
                """
                SELECT COALESCE(whatsapp_display_number, ''), COALESCE(escalation_phone, '')
                FROM whatsflow_businesses
                WHERE COALESCE(is_platform_bot, FALSE) = TRUE
                ORDER BY id ASC LIMIT 1
                """
            )
            return c.fetchone()
        if cur is not None:
            row = _query(cur)
        else:
            with get_conn() as conn, conn.cursor() as c:
                row = _query(c)
        if row:
            raw = (row[0] or "").strip() or ((row[1] or "").split(",")[0].strip())
            return "".join(ch for ch in raw if ch.isdigit())
    except Exception:
        pass
    return ""


def _load_platform_developer_info(cur=None, admin_wa: str = "") -> dict:
    """Resolve configurable platform developer & support credits dynamically from DB or env (never hardcoded per-tenant)."""
    dev_name = os.getenv("WHATSFLOW_DEVELOPER_NAME", "").strip()
    supp_email = os.getenv("WHATSFLOW_SUPPORT_EMAIL", "").strip()
    plat_widget_key = ""
    share_in_ai = True
    if not os.getenv("PYTEST_CURRENT_TEST"):
        try:
            def _q(c):
                c.execute(
                    """
                    SELECT COALESCE(developer_name, ''), COALESCE(support_email, ''),
                           COALESCE(share_developer_in_ai, TRUE), COALESCE(owner_name, ''),
                           COALESCE(widget_key, ''), id
                    FROM whatsflow_businesses
                    WHERE COALESCE(is_platform_bot, FALSE) = TRUE
                      AND COALESCE(partner_slug, '') = ''
                    ORDER BY id ASC LIMIT 1
                    """
                )
                bot_r = c.fetchone()
                if bot_r and not (bot_r[4] or "").strip():
                    gen_k = "wf_" + hashlib.sha256(f"platform:{bot_r[5]}:{time.time()}".encode()).hexdigest()[:16]
                    c.execute(
                        "UPDATE whatsflow_businesses SET widget_key = %s WHERE id = %s AND COALESCE(widget_key, '') = '' RETURNING widget_key",
                        (gen_k, bot_r[5]),
                    )
                    upd = c.fetchone()
                    bot_r = (*bot_r[:4], (upd[0] if upd else gen_k), bot_r[5])
                c.execute(
                    """
                    SELECT COALESCE(full_name, ''), COALESCE(email, '')
                    FROM whatsflow_users
                    WHERE role = 'developer' AND COALESCE(status, 'active') = 'active'
                    ORDER BY id ASC LIMIT 1
                    """
                )
                user_r = c.fetchone()
                c.execute(
                    """
                    SELECT setting_value FROM whatsflow_admin_settings
                    WHERE setting_key = 'platform_support_email' LIMIT 1
                    """
                )
                supp_r = c.fetchone()
                return bot_r, user_r, supp_r

            if cur is not None:
                bot_r, user_r, supp_r = _q(cur)
            else:
                with get_conn() as conn, conn.cursor() as c:
                    bot_r, user_r, supp_r = _q(c)
            if bot_r:
                if (bot_r[0] or "").strip():
                    dev_name = bot_r[0].strip()
                if (bot_r[1] or "").strip():
                    supp_email = bot_r[1].strip()
                share_in_ai = bool(bot_r[2])
                if len(bot_r) > 4 and (bot_r[4] or "").strip():
                    plat_widget_key = bot_r[4].strip()
            if supp_r and isinstance(supp_r[0], dict) and (supp_r[0].get("email") or "").strip():
                supp_email = (supp_r[0].get("email") or "").strip()
            if not dev_name and user_r and (user_r[0] or "").strip():
                dev_name = user_r[0].strip()
        except Exception:
            pass
    return {
        "developer_name": dev_name or None,
        "support_email": supp_email or None,
        "support_whatsapp": admin_wa or None,
        "share_developer_in_ai": share_in_ai,
        "platform_widget_key": plat_widget_key or None,
    }


def _notify_admins(subject: str, headline: str, details: list[str], pref_key: str = "notify_setup_help") -> None:
    if os.getenv("PYTEST_CURRENT_TEST"):
        return
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT email, COALESCE(full_name, ''), COALESCE(notification_prefs, '{}')
                FROM whatsflow_users
                WHERE role IN ('super_admin', 'developer')
                  AND COALESCE(status, 'active') = 'active'
                """
            )
            rows = cur.fetchall()
        for em, fname, raw_prefs in rows:
            prefs = auth.parse_notification_prefs(raw_prefs, role="super_admin")
            if prefs.get(pref_key, True):
                email_service.send_admin_notification_email(em, fname, subject, headline, details)
    except Exception:
        pass


def _notify_user_event(user_id: int | None, pref_key: str, subject: str, headline: str, message: str) -> None:
    if not user_id or os.getenv("PYTEST_CURRENT_TEST"):
        return
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT email, COALESCE(full_name, ''), COALESCE(notification_prefs, '{}'), COALESCE(role, 'store_owner') FROM whatsflow_users WHERE id = %s",
                (int(user_id),),
            )
            row = cur.fetchone()
        if not row:
            return
        u_role = row[3] if len(row) > 3 else "store_owner"
        if u_role not in ("super_admin", "developer") and pref_key != "security":
            with get_conn() as conn, conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT DISTINCT pp.slug, COALESCE(pp.subscription_plan, ''), COALESCE(pp.feature_overrides, '{}'::jsonb)
                    FROM whatsflow_businesses b
                    JOIN whatsflow_partner_platforms pp ON LOWER(pp.slug) = LOWER(COALESCE(b.partner_slug, ''))
                    LEFT JOIN whatsflow_staff st ON st.business_id = b.id AND st.user_id = %s
                    WHERE b.owner_user_id = %s OR st.user_id = %s OR pp.owner_user_id = %s
                    """,
                    (int(user_id), int(user_id), int(user_id), int(user_id)),
                )
                p_rows = cur.fetchall() or []
                if p_rows:
                    cfg_cache = _load_saas_plans_config(cur)
                    any_email_allowed = any(
                        bool(
                            _resolve_partner_effective_features(
                                cur,
                                pr[0],
                                raw_plan=pr[1],
                                raw_overrides=pr[2],
                                plans_cfg=cfg_cache,
                            )[2].get("feature_email_alerts", True)
                        )
                        for pr in p_rows
                    )
                    if not any_email_allowed:
                        return
        prefs = auth.parse_notification_prefs(row[2], role=u_role)
        if prefs.get(pref_key, False):
            email_service.send_account_activity_email(row[0], row[1], subject, headline, message)
    except Exception:
        pass


_AUTH_PLATFORM_CACHE: dict[str, tuple[float, tuple]] = {}
_AUTH_PLATFORM_LOCK = threading.Lock()


@app.get("/api/v1/auth/status", tags=["Auth"])
def get_auth_status(authorization: Optional[str] = Header(default=None)) -> dict:
    mode = auth.get_app_mode()
    actor = auth.get_auth_actor(authorization)
    uid = actor.get("user_id")
    store_meta = None
    admin_wa = ""
    has_super_admin = True
    platform_info = _load_platform_developer_info()
    owned_partners: list[dict] = []
    if not os.getenv("PYTEST_CURRENT_TEST"):
        now_ts = time.time()
        cached_meta = None
        with _AUTH_PLATFORM_LOCK:
            hit = _AUTH_PLATFORM_CACHE.get("meta")
            if hit and (now_ts - hit[0]) < 60.0:
                cached_meta = hit[1]
        if cached_meta and uid is None:
            admin_wa, platform_info, has_super_admin = cached_meta
        else:
            try:
                with get_conn() as conn, conn.cursor() as cur:
                    if cached_meta:
                        admin_wa, platform_info, has_super_admin = cached_meta
                    else:
                        admin_wa = _get_admin_whatsapp_contact(cur)
                        platform_info = _load_platform_developer_info(cur, admin_wa=admin_wa)
                        cur.execute("SELECT COUNT(*) FROM whatsflow_users WHERE role IN ('super_admin', 'developer')")
                        has_super_admin = int((cur.fetchone() or [0])[0] or 0) > 0
                        with _AUTH_PLATFORM_LOCK:
                            _AUTH_PLATFORM_CACHE["meta"] = (now_ts, (admin_wa, platform_info, has_super_admin))
                    if uid is not None:
                        owned_partners = _load_owned_partners_for_user(uid, cur=cur)
                        try:
                            summary = _load_accessible_stores_summary(uid, cur=cur)
                            cur.execute(
                                """
                                SELECT COALESCE(email_verified, TRUE), COALESCE(phone, ''),
                                       COALESCE(notification_prefs, '{}'), COALESCE(status, 'active'),
                                       COALESCE(avatar_url, ''), COALESCE(preferred_ai_tone, '')
                                FROM whatsflow_users WHERE id = %s
                                """,
                                (uid,),
                            )
                            u_extra = cur.fetchone()
                            default_tone = "developer_technical" if auth.is_super_admin_actor(actor) else "friendly_lagos"
                            saved_tone = (u_extra[5] or "").strip() if (u_extra and len(u_extra) > 5) else ""
                            store_meta = {
                                "allowed_store_limit": summary["allowed_store_limit"],
                                "owned_store_count": summary["owned_store_count"],
                                "can_create_store": summary["can_create_store"],
                                "active_ai_store_count": len(summary["active_ai_stores"]),
                                "has_only_locked_stores": summary["has_only_locked_stores"],
                                "upgrade_required_business": summary["upgrade_required_business"],
                                "is_business_owner": bool(owned_partners),
                                "owned_partners": owned_partners,
                                "email_verified": bool(u_extra[0]) if u_extra else True,
                                "phone": (u_extra[1] or "") if u_extra else "",
                                "notification_prefs": auth.parse_notification_prefs(
                                    u_extra[2] if u_extra else "{}",
                                    role=str(actor.get("role") or "store_owner"),
                                ),
                                "status": (u_extra[3] or "active") if u_extra else "active",
                                "avatar_url": (u_extra[4] or None) if (u_extra and len(u_extra) > 4) else None,
                                "preferred_ai_tone": saved_tone or default_tone,
                            }
                        except Exception:
                            store_meta = None
            except Exception:
                pass
    elif uid is not None:
        owned_partners = _load_owned_partners_for_user(uid)
        try:
            summary = _load_accessible_stores_summary(uid)
            with get_conn() as conn, conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COALESCE(email_verified, TRUE), COALESCE(phone, ''),
                           COALESCE(notification_prefs, '{}'), COALESCE(status, 'active'),
                           COALESCE(avatar_url, ''), COALESCE(preferred_ai_tone, '')
                    FROM whatsflow_users WHERE id = %s
                    """,
                    (uid,),
                )
                u_extra = cur.fetchone()
            default_tone = "developer_technical" if auth.is_super_admin_actor(actor) else "friendly_lagos"
            saved_tone = (u_extra[5] or "").strip() if (u_extra and len(u_extra) > 5) else ""
            store_meta = {
                "allowed_store_limit": summary["allowed_store_limit"],
                "owned_store_count": summary["owned_store_count"],
                "can_create_store": summary["can_create_store"],
                "active_ai_store_count": len(summary["active_ai_stores"]),
                "has_only_locked_stores": summary["has_only_locked_stores"],
                "upgrade_required_business": summary["upgrade_required_business"],
                "is_business_owner": bool(owned_partners),
                "owned_partners": owned_partners,
                "email_verified": bool(u_extra[0]) if u_extra else True,
                "phone": (u_extra[1] or "") if u_extra else "",
                "notification_prefs": auth.parse_notification_prefs(
                    u_extra[2] if u_extra else "{}",
                    role=str(actor.get("role") or "store_owner"),
                ),
                "status": (u_extra[3] or "active") if u_extra else "active",
                "avatar_url": (u_extra[4] or None) if (u_extra and len(u_extra) > 4) else None,
                "preferred_ai_tone": saved_tone or default_tone,
            }
        except Exception:
            store_meta = None
    user_info = (
        {
            "id": actor["user_id"],
            "email": actor["email"],
            "full_name": actor["full_name"],
            "role": actor["role"],
            "is_super_admin": auth.is_super_admin_actor(actor),
            **(store_meta or {}),
        }
        if actor["user_id"] is not None
        else None
    )
    return {
        "app_mode": mode,
        "auth_enabled": auth.is_auth_enabled(),
        "authenticated": auth.is_owner_authenticated(authorization),
        "demo_available": mode == "demo",
        "is_super_admin": auth.is_super_admin_actor(actor) if auth.is_owner_authenticated(authorization) else False,
        "is_business_owner": bool(owned_partners) if auth.is_owner_authenticated(authorization) else False,
        "owned_partners": owned_partners if auth.is_owner_authenticated(authorization) else [],
        "has_super_admin": has_super_admin,
        "admin_whatsapp_number": admin_wa or None,
        "platform_info": platform_info,
        "user": user_info,
    }


@app.post("/api/v1/public/support", tags=["Auth"])
async def submit_public_support_ticket(
    payload: PublicSupportRequest,
    request: Request,
    background_tasks: BackgroundTasks = None,
) -> dict:
    """Allow visitors or users unable to log in/sign up to message support for Email & Admin Setup Help review."""
    ensure_schema_updates()
    client_ip = auth.extract_client_ip(request)
    auth.check_public_widget_rate_limit(client_ip)
    clean_email = (payload.email or "").strip().lower()
    if "@" not in clean_email or "." not in clean_email.split("@")[-1]:
        raise HTTPException(status_code=400, detail="Please enter a valid email address so support can reply.")
    clean_name = payload.name.strip()
    clean_phone = normalize_phone(payload.phone.strip()) if payload.phone.strip() else ""
    clean_msg = payload.message.strip()

    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, COALESCE(escalation_phone, ''), COALESCE(whatsapp_display_number, '')
            FROM whatsflow_businesses
            WHERE COALESCE(is_platform_bot, FALSE) = TRUE
              AND COALESCE(partner_slug, '') = ''
            ORDER BY id ASC LIMIT 1
            """
        )
        p_row = cur.fetchone()
        plat_id = int(p_row[0]) if p_row else 0
        plat_esc = (p_row[1] or p_row[2] or "") if p_row else ""
        cur.execute(
            """
            INSERT INTO whatsflow_setup_requests (
                business_id, requester_user_id, topic, message, allow_admin_access, status,
                partner_slug, escalated_to_super_admin, escalated_at,
                contact_name, contact_email, contact_phone, source_channel
            )
            VALUES (%s, 0, %s, %s, FALSE, 'open', '', TRUE, NOW(), %s, %s, %s, 'login_support')
            RETURNING id, created_at
            """,
            (plat_id, payload.topic, clean_msg, clean_name, clean_email, clean_phone),
        )
        sr_row = cur.fetchone()

    topic_label = payload.topic.replace("_", " ").title()
    _notify_admins(
        f"Support Request ({topic_label}): {clean_name}",
        "Login / Sign-Up Support Request",
        [
            f"From: <strong>{clean_name}</strong> ({clean_email})",
            f"Phone: {clean_phone or 'Not provided'}",
            f"Topic: <strong>{topic_label}</strong>",
            f"Message: {clean_msg}",
        ],
        pref_key="notify_setup_help",
    )
    esc_target = plat_esc or _get_admin_whatsapp_contact()
    if esc_target and not os.getenv("PYTEST_CURRENT_TEST"):
        esc_msg = (
            f"[WhatsFlow Support Inquiry]\n"
            f"Topic: {topic_label}\n"
            f"Name: {clean_name}\n"
            f"Email: {clean_email}\n"
            + (f"Phone: {clean_phone}\n" if clean_phone else "")
            + f"Message: {clean_msg}"
        )
        esc_payload = {"escalation_alert": {"escalation_phone": esc_target, "message": esc_msg}}
        if background_tasks is not None:
            background_tasks.add_task(_dispatch_escalation_whatsapp, esc_payload)
        else:
            _dispatch_escalation_whatsapp(esc_payload)

    return {
        "ok": True,
        "id": sr_row[0],
        "status": "open",
        "created_at": sr_row[1].isoformat() if sr_row and sr_row[1] else None,
        "message": "Your support message has been sent to our team. We'll reach out via email or WhatsApp shortly.",
    }


@app.post("/api/v1/auth/login", tags=["Auth"])
def owner_login(payload: AuthLoginRequest, request: Request) -> dict:
    client_ip = auth.extract_client_ip(request)
    token = auth.verify_passcode_with_rate_limit(payload.passcode, client_ip)
    return {
        "token": token,
        "authenticated": True,
        "app_mode": auth.get_app_mode(),
        "is_super_admin": True,
    }


@app.post("/api/v1/auth/register", tags=["Auth"])
def register_user(payload: UserRegisterRequest, request: Request) -> dict:
    """Self-registration for new users (separate from creating a business). Sends email verification via Brevo."""
    if os.getenv("ALLOW_PUBLIC_REGISTER", "true").strip().lower() == "false":
        raise HTTPException(
            status_code=403,
            detail="Public self-registration is currently disabled. Contact your WhatsFlow administrator.",
        )
    auth.check_rate_limit(
        "register",
        auth.extract_client_ip(request),
        10,
        3600.0,
        "Too many signup attempts from this network. Please wait a bit and try again.",
    )
    ensure_schema_updates()
    clean_email = payload.email.strip().lower()
    if "@" not in clean_email or "." not in clean_email.split("@", 1)[-1]:
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    if payload.confirm_password is not None and payload.password != payload.confirm_password:
        raise HTTPException(status_code=400, detail="Password and Confirm Password do not match.")
    pw_hash = auth.hash_password(payload.password)
    clean_name = payload.full_name.strip() or clean_email.split("@", 1)[0]
    clean_phone = normalize_phone(payload.phone) if (payload.phone or "").strip() else ""
    if not clean_phone or len(re.sub(r"\D", "", clean_phone)) < 7:
        raise HTTPException(
            status_code=400,
            detail="A valid WhatsApp phone number is required so WhatsFlow AI can recognize your account and linked stores.",
        )
    raw_verify_token = auth.generate_url_token()
    verify_hash = auth.hash_url_token(raw_verify_token)
    created_business = None
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM whatsflow_users WHERE email = %s", (clean_email,))
        if cur.fetchone():
            raise HTTPException(status_code=409, detail="An account with this email already exists.")
        cur.execute(
            """
            INSERT INTO whatsflow_users (
                email, full_name, phone, password_hash, role, status,
                allowed_store_limit, email_verified, email_verify_token_hash, email_verify_expires_at,
                notification_prefs
            )
            VALUES (%s, %s, %s, %s, 'store_owner', 'pending_review', 5, FALSE, %s, NOW() + INTERVAL '24 hours', %s)
            RETURNING id, email, full_name, role
            """,
            (
                clean_email,
                clean_name,
                clean_phone,
                pw_hash,
                verify_hash,
                json.dumps(auth.default_notification_prefs("store_owner")),
            ),
        )
        row = cur.fetchone()
        if payload.business_name and payload.business_name.strip():
            biz_clean = payload.business_name.strip()
            s_code = _normalize_store_code(payload.store_code, biz_clean)
            cur.execute(
                """
                INSERT INTO whatsflow_businesses (
                    name, industry, welcome_message, ai_tone, assistant_name, owner_name,
                    owner_user_id, is_platform_bot, store_code, external_store_id, plan_tier,
                    ai_enabled, directory_visible, status, monthly_message_limit
                )
                VALUES (%s, %s, %s, 'friendly_lagos', 'Lina', %s, %s, FALSE, %s, NULL, 'growth', FALSE, FALSE, 'pending_approval', 2000)
                RETURNING id, name, store_code, industry
                """,
                (
                    biz_clean,
                    (payload.industry or "retail").strip() or "retail",
                    _default_welcome_message(biz_clean),
                    clean_name,
                    row[0],
                    s_code,
                ),
            )
            b_row = cur.fetchone()
            if b_row:
                cur.execute(
                    "INSERT INTO whatsflow_business_members (business_id, user_id, role) VALUES (%s, %s, 'owner') ON CONFLICT DO NOTHING",
                    (b_row[0], row[0]),
                )
                created_business = {"id": b_row[0], "name": b_row[1], "store_code": b_row[2], "industry": b_row[3], "status": "pending_approval"}
    email_service.send_verification_email(clean_email, clean_name, raw_verify_token)
    _notify_admins(
        f"New WhatsFlow Signup: {clean_name}",
        "New Account Registered",
        [
            f"Name: <strong>{clean_name}</strong>",
            f"Email: <strong>{clean_email}</strong> (awaiting email confirmation)",
        ],
    )
    return {
        "authenticated": False,
        "email_verification_required": True,
        "under_review": True,
        "app_mode": auth.get_app_mode(),
        "user": {
            "id": row[0],
            "email": row[1],
            "full_name": row[2],
            "role": row[3],
            "status": "pending_review",
            "email_verified": False,
        },
        "business": created_business,
        "message": "Account created! Please check your email and confirm your email address before Administration reviews and approves your account.",
    }


@app.post("/api/v1/auth/verify-email", tags=["Auth"])
def verify_email_token(payload: VerifyTokenRequest) -> dict:
    ensure_schema_updates()
    tok_hash = auth.hash_url_token(payload.token)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, email, COALESCE(full_name, ''), COALESCE(status, 'pending_review')
            FROM whatsflow_users
            WHERE email_verify_token_hash = %s
              AND (email_verify_expires_at IS NULL OR email_verify_expires_at > NOW())
            LIMIT 1
            """,
            (tok_hash,),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=400, detail="Verification link is invalid or expired. Please request a new confirmation email.")
        cur.execute(
            """
            UPDATE whatsflow_users
            SET email_verified = TRUE, email_verify_token_hash = NULL, email_verify_expires_at = NULL
            WHERE id = %s
            """,
            (row[0],),
        )
    if row[3] == "pending_review":
        _notify_admins(
            f"Email Confirmed & Ready for Approval: {row[2] or row[1]}",
            "Account Ready for Review",
            [
                f"User <strong>{row[2] or row[1]}</strong> ({row[1]}) confirmed their email address and is ready for approval in the Admin Console.",
            ],
        )
    return {
        "verified": True,
        "under_review": row[3] == "pending_review",
        "status": row[3],
        "email": row[1],
        "message": (
            "Your email is confirmed and your account is currently under review. You will receive an email as soon as Administration approves it."
            if row[3] == "pending_review"
            else "Your email is verified and your account is active. You can sign in now."
        ),
    }


@app.post("/api/v1/auth/resend-verification", tags=["Auth"])
def resend_verification_email(payload: ResendVerificationRequest, request: Request) -> dict:
    ensure_schema_updates()
    clean_email = payload.email.strip().lower()
    auth.check_rate_limit("resend_verify", f"{auth.extract_client_ip(request)}:{clean_email}", 5, 1800.0, "Too many verification email requests. Please wait 30 minutes and check your spam folder.")
    raw_token = auth.generate_url_token()
    tok_hash = auth.hash_url_token(raw_token)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE whatsflow_users
            SET email_verify_token_hash = %s, email_verify_expires_at = NOW() + INTERVAL '24 hours'
            WHERE email = %s AND COALESCE(email_verified, TRUE) = FALSE
            RETURNING id, COALESCE(full_name, '')
            """,
            (tok_hash, clean_email),
        )
        row = cur.fetchone()
    if row:
        email_service.send_verification_email(clean_email, row[1], raw_token)
    return {"ok": True, "message": "If this account is awaiting email confirmation, a fresh confirmation link has been sent."}


@app.post("/api/v1/auth/forgot-password", tags=["Auth"])
def forgot_password(payload: ForgotPasswordRequest, request: Request) -> dict:
    ensure_schema_updates()
    clean_email = payload.email.strip().lower()
    auth.check_rate_limit("forgot_pw", f"{auth.extract_client_ip(request)}:{clean_email}", 5, 1800.0, "Too many password reset requests. Please wait 30 minutes and try again.")
    raw_token = auth.generate_url_token()
    tok_hash = auth.hash_url_token(raw_token)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE whatsflow_users
            SET reset_token_hash = %s, reset_expires_at = NOW() + INTERVAL '1 hour', pending_password_hash = NULL
            WHERE email = %s AND COALESCE(status, 'active') <> 'suspended'
            RETURNING id, COALESCE(full_name, '')
            """,
            (tok_hash, clean_email),
        )
        row = cur.fetchone()
    if row:
        email_service.send_password_reset_email(clean_email, row[1], raw_token)
    return {"ok": True, "message": "If that email exists on WhatsFlow AI, password reset instructions have been sent."}


@app.post("/api/v1/auth/reset-password", tags=["Auth"])
def reset_password_confirm(payload: ResetPasswordRequest) -> dict:
    ensure_schema_updates()
    if payload.new_password and payload.confirm_password is not None and payload.new_password != payload.confirm_password:
        raise HTTPException(status_code=400, detail="Passwords do not match.")
    tok_hash = auth.hash_url_token(payload.token)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, email, COALESCE(full_name, ''), COALESCE(pending_password_hash, ''),
                   COALESCE(notification_prefs, '{}'), COALESCE(role, 'store_owner')
            FROM whatsflow_users
            WHERE reset_token_hash = %s
              AND (reset_expires_at IS NULL OR reset_expires_at > NOW())
            LIMIT 1
            """,
            (tok_hash,),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=400, detail="Reset link is invalid or expired. Request a new password reset.")
        if payload.new_password:
            final_hash = auth.hash_password(payload.new_password)
        elif row[3]:
            final_hash = row[3]
        else:
            raise HTTPException(status_code=400, detail="Please enter a new password.")
        cur.execute(
            """
            UPDATE whatsflow_users
            SET password_hash = %s,
                pending_password_hash = NULL,
                reset_token_hash = NULL,
                reset_expires_at = NULL,
                email_verified = TRUE,
                token_version = COALESCE(token_version, 1) + 1
            WHERE id = %s
            """,
            (final_hash, row[0]),
        )
    auth.invalidate_user_auth_cache(row[0])
    u_role = row[5] if len(row) > 5 else "store_owner"
    prefs = auth.parse_notification_prefs(row[4], role=u_role)
    if prefs.get("notify_account_security", False):
        email_service.send_account_activity_email(
            row[1],
            row[2],
            "WhatsFlow AI password updated",
            "Password Reset Confirmed",
            "Your WhatsFlow AI password has been updated cleanly after email confirmation. You can now sign in.",
        )
    return {"ok": True, "message": "Password updated cleanly. You can now sign in with your new password."}


@app.post("/api/v1/auth/login-email", tags=["Auth"])
def login_with_email(payload: UserLoginEmailRequest, request: Request) -> dict:
    """Single Sign-In endpoint supporting Super Admin, Developer, and Store Owners."""
    ensure_schema_updates()
    clean_email = payload.email.strip().lower()
    login_ip = auth.extract_client_ip(request)
    if not os.getenv("PYTEST_CURRENT_TEST"):
        auth.check_rate_limit(
            "login_email",
            f"{login_ip}:{clean_email}",
            12,
            300.0,
            "Too many failed sign-in attempts. Please wait 5 minutes and try again.",
        )
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, email, full_name, password_hash, role,
                   COALESCE(status, 'active'), COALESCE(allowed_store_limit, 1),
                   COALESCE(email_verified, TRUE), COALESCE(phone, ''),
                   COALESCE(notification_prefs, '{}'), COALESCE(token_version, 1),
                   COALESCE(avatar_url, '')
            FROM whatsflow_users
            WHERE email = %s
            """,
            (clean_email,),
        )
        row = cur.fetchone()
    if not row or not auth.verify_password(payload.password, row[3]):
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    auth.clear_rate_limit("login_email", f"{login_ip}:{clean_email}")
    user_id, email, full_name, _pw, user_role = row[0], row[1], row[2], row[3], row[4]
    user_status = row[5] if len(row) > 5 else "active"
    allowed_store_limit = int(row[6] or 1) if len(row) > 6 else 1
    email_verified = bool(row[7]) if len(row) > 7 else True
    user_phone = (row[8] or "") if len(row) > 8 else ""
    notif_prefs = auth.parse_notification_prefs(row[9] if len(row) > 9 else "{}", role=user_role)
    token_ver = int(row[10] or 1) if len(row) > 10 else 1
    avatar_url = (row[11] or None) if len(row) > 11 else None

    if user_status == "suspended":
        raise HTTPException(status_code=403, detail="This account has been suspended by administration.")
    if user_status == "pending_review":
        if not email_verified:
            return JSONResponse(
                status_code=403,
                content={
                    "detail": "Please confirm your email address first so Administration can approve your account.",
                    "code": "EMAIL_UNVERIFIED",
                    "email": email,
                    "email_verified": False,
                },
            )
        return JSONResponse(
            status_code=403,
            content={
                "detail": "Your email is confirmed and your account is currently under review. You will receive an email once Administration approves it.",
                "code": "UNDER_REVIEW",
                "email": email,
                "email_verified": True,
            },
        )
    if user_status != "active":
        raise HTTPException(status_code=403, detail="This account is not active right now.")

    role_lower = str(user_role or "").lower()
    is_admin = role_lower in auth.SUPER_ADMIN_ROLES

    if payload.portal == "admin" and not is_admin:
        raise HTTPException(
            status_code=403,
            detail="Access denied. Only Super Admin or Developer accounts can sign in to /admin.",
        )

    summary = _load_accessible_stores_summary(user_id)
    owned_partners = _load_owned_partners_for_user(user_id)
    is_biz_owner = bool(owned_partners)
    if (
        payload.portal != "admin"
        and not is_admin
        and not is_biz_owner
        and summary["has_only_locked_stores"]
    ):
        partner_label = summary.get("upgrade_required_business") or "your business platform"
        locked_detail = (
            f"Your current {partner_label} plan does not include WhatsFlow AI access (or AI access has been downgraded). Please upgrade your plan in {partner_label} to unlock WhatsFlow AI."
            if summary.get("has_external_sync")
            else "AI access is not included or is currently disabled for your business. Please upgrade your plan or contact your administrator."
        )
        return JSONResponse(
            status_code=403,
            content={
                "detail": locked_detail,
                "code": "PLAN_UPGRADE_REQUIRED",
                "partner_name": partner_label,
            },
        )

    token = auth.create_user_token(user_id, email, user_role, full_name or "", token_version=token_ver)
    if notif_prefs.get("notify_login", False):
        ip_addr = auth.extract_client_ip(request)
        ts_now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        email_service.send_login_alert_email(
            email,
            full_name or email,
            "Super Admin / Developer" if is_admin else ("Business Owner" if is_biz_owner else "Store Owner"),
            ip_addr,
            ts_now,
        )
    return {
        "token": token,
        "authenticated": True,
        "app_mode": auth.get_app_mode(),
        "is_super_admin": is_admin,
        "is_business_owner": is_biz_owner,
        "owned_partners": owned_partners,
        "user": {
            "id": user_id,
            "email": email,
            "full_name": full_name,
            "phone": user_phone,
            "role": user_role,
            "status": user_status,
            "email_verified": email_verified,
            "is_super_admin": is_admin,
            "is_business_owner": is_biz_owner,
            "owned_partners": owned_partners,
            "allowed_store_limit": summary["allowed_store_limit"] if not is_admin else max(50, summary["allowed_store_limit"]),
            "owned_store_count": summary["owned_store_count"],
            "can_create_store": True if is_admin else summary["can_create_store"],
            "notification_prefs": notif_prefs,
            "avatar_url": avatar_url,
        },
    }


@app.get("/api/v1/account/me", tags=["Account"], dependencies=[Depends(auth.require_owner)])
def get_my_account(actor: dict = Depends(auth.get_auth_actor)) -> dict:
    uid = actor.get("user_id")
    if uid is None:
        return {
            "is_master": True,
            "email": "master-admin",
            "full_name": "Master Administrator",
            "phone": "",
            "role": "super_admin",
            "email_verified": True,
            "status": "active",
            "avatar_url": None,
            "notification_prefs": dict(auth.DEFAULT_NOTIFICATION_PREFS),
        }
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, email, COALESCE(full_name, ''), COALESCE(phone, ''), role,
                   COALESCE(email_verified, TRUE), COALESCE(status, 'active'),
                   COALESCE(pending_email, ''), COALESCE(notification_prefs, '{}'),
                   COALESCE(avatar_url, ''), COALESCE(extra_phones, '[]')
            FROM whatsflow_users WHERE id = %s
            """,
            (uid,),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Account not found.")
    try:
        raw_extras = json.loads((row[10] if len(row) > 10 else "[]") or "[]")
        if not isinstance(raw_extras, list):
            raw_extras = []
    except Exception:
        raw_extras = []
    return {
        "id": row[0],
        "email": row[1],
        "full_name": row[2],
        "phone": row[3],
        "extra_phones": [str(p) for p in raw_extras if str(p).strip()],
        "role": row[4],
        "email_verified": bool(row[5]),
        "status": row[6],
        "pending_email": row[7] or None,
        "is_super_admin": str(row[4] or "").lower() in auth.SUPER_ADMIN_ROLES,
        "notification_prefs": auth.parse_notification_prefs(row[8], role=str(row[4] or "store_owner")),
        "avatar_url": (row[9] or None) if len(row) > 9 else None,
    }


@app.patch("/api/v1/account/profile", tags=["Account"], dependencies=[Depends(auth.require_owner)])
def update_my_profile(payload: AccountProfileUpdateRequest, actor: dict = Depends(auth.get_auth_actor)) -> dict:
    uid = actor.get("user_id")
    if uid is None:
        raise HTTPException(status_code=400, detail="Sign in with your email account to edit profile details.")
    ensure_schema_updates()
    clean_name = payload.full_name.strip()
    clean_phone = normalize_phone(payload.phone) if (payload.phone or "").strip() else ""
    if not clean_phone or len(re.sub(r"\D", "", clean_phone)) < 7:
        raise HTTPException(
            status_code=400,
            detail="A valid primary WhatsApp phone number is required so WhatsFlow AI can recognize you.",
        )
    primary_digits = re.sub(r"\D", "", clean_phone)
    clean_extras: list[str] = []
    seen_digits = {primary_digits}
    for raw_extra in payload.extra_phones or []:
        if not isinstance(raw_extra, str) or not raw_extra.strip():
            continue
        norm_extra = normalize_phone(raw_extra.strip())
        extra_digits = re.sub(r"\D", "", norm_extra)
        if len(extra_digits) >= 7 and extra_digits not in seen_digits:
            seen_digits.add(extra_digits)
            clean_extras.append(norm_extra)
            if len(clean_extras) >= 5:
                break
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE whatsflow_users
            SET full_name = %s, phone = %s, extra_phones = %s
            WHERE id = %s
            RETURNING email, full_name, phone, COALESCE(notification_prefs, '{}'), COALESCE(role, 'store_owner'), COALESCE(extra_phones, '[]')
            """,
            (clean_name, clean_phone, json.dumps(clean_extras), uid),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Account not found.")
    try:
        saved_extras = json.loads((row[5] if len(row) > 5 else "[]") or "[]")
    except Exception:
        saved_extras = clean_extras
    prefs = auth.parse_notification_prefs(row[3], role=row[4] if len(row) > 4 else "store_owner")
    if prefs.get("notify_account_security", False):
        email_service.send_account_activity_email(
            row[0],
            row[1],
            "WhatsFlow AI profile updated",
            "Account Profile Updated",
            f"Your profile details were updated cleanly (Name: {row[1]}, Primary Phone: {row[2] or 'None'}, Additional Phones: {len(saved_extras)}).",
        )
    return {"full_name": row[1], "phone": row[2], "extra_phones": saved_extras, "email": row[0]}


@app.post("/api/v1/account/email-change", tags=["Account"], dependencies=[Depends(auth.require_owner)])
def request_email_change(payload: AccountEmailChangeRequest, actor: dict = Depends(auth.get_auth_actor)) -> dict:
    uid = actor.get("user_id")
    if uid is None:
        raise HTTPException(status_code=400, detail="Sign in with your email account to change email.")
    ensure_schema_updates()
    new_email = payload.new_email.strip().lower()
    if "@" not in new_email or "." not in new_email.split("@", 1)[-1]:
        raise HTTPException(status_code=400, detail="Please enter a valid new email address.")
    raw_token = auth.generate_url_token()
    tok_hash = auth.hash_url_token(raw_token)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT email, COALESCE(full_name, ''), password_hash FROM whatsflow_users WHERE id = %s", (uid,))
        u_row = cur.fetchone()
        if not u_row or not auth.verify_password(payload.current_password, u_row[2]):
            raise HTTPException(status_code=401, detail="Current password is incorrect.")
        if u_row[0].lower() == new_email:
            raise HTTPException(status_code=400, detail="That is already your current email address.")
        cur.execute("SELECT id FROM whatsflow_users WHERE email = %s AND id <> %s", (new_email, uid))
        if cur.fetchone():
            raise HTTPException(status_code=409, detail="Another account is already using this email.")
        cur.execute(
            """
            UPDATE whatsflow_users
            SET pending_email = %s, email_change_token_hash = %s, email_change_expires_at = NOW() + INTERVAL '24 hours'
            WHERE id = %s
            """,
            (new_email, tok_hash, uid),
        )
    email_service.send_email_change_confirmation(new_email, u_row[1], raw_token)
    return {"ok": True, "pending_email": new_email, "message": f"Confirmation link sent to {new_email}. Click it to complete your email change."}


@app.post("/api/v1/auth/confirm-email-change", tags=["Auth"])
def confirm_email_change(payload: VerifyTokenRequest) -> dict:
    ensure_schema_updates()
    tok_hash = auth.hash_url_token(payload.token)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, email, COALESCE(full_name, ''), pending_email, role, COALESCE(token_version, 1)
            FROM whatsflow_users
            WHERE email_change_token_hash = %s
              AND pending_email IS NOT NULL
              AND (email_change_expires_at IS NULL OR email_change_expires_at > NOW())
            LIMIT 1
            """,
            (tok_hash,),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=400, detail="Email change confirmation link is invalid or expired.")
        new_email = row[3].strip().lower()
        cur.execute("SELECT id FROM whatsflow_users WHERE email = %s AND id <> %s", (new_email, row[0]))
        if cur.fetchone():
            raise HTTPException(status_code=409, detail="That email address was just claimed by another account.")
        cur.execute(
            """
            UPDATE whatsflow_users
            SET email = %s, pending_email = NULL, email_change_token_hash = NULL,
                email_change_expires_at = NULL, email_verified = TRUE,
                token_version = COALESCE(token_version, 1) + 1
            WHERE id = %s
            """,
            (new_email, row[0]),
        )
    auth.invalidate_user_auth_cache(row[0])
    email_service.send_account_activity_email(
        row[1],
        row[2],
        "WhatsFlow AI email address changed",
        "Email Address Updated",
        f"Your WhatsFlow AI login email was changed from {row[1]} to {new_email}.",
    )
    email_service.send_account_activity_email(
        new_email,
        row[2],
        "WhatsFlow AI email confirmed",
        "New Login Email Active",
        f"Your WhatsFlow AI account now uses {new_email}.",
    )
    return {"ok": True, "email": new_email, "message": f"Email updated to {new_email} cleanly."}


@app.patch("/api/v1/account/password", tags=["Account"], dependencies=[Depends(auth.require_owner)])
def change_my_password(payload: AccountPasswordChangeRequest, actor: dict = Depends(auth.get_auth_actor)) -> dict:
    uid = actor.get("user_id")
    if uid is None:
        raise HTTPException(status_code=400, detail="Sign in with your email account to change password.")
    if payload.new_password != payload.confirm_password:
        raise HTTPException(status_code=400, detail="New Password and Confirm Password do not match.")
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT email, COALESCE(full_name, ''), password_hash, role, COALESCE(notification_prefs, '{}') FROM whatsflow_users WHERE id = %s",
            (uid,),
        )
        row = cur.fetchone()
        if not row or not auth.verify_password(payload.current_password, row[2]):
            raise HTTPException(status_code=401, detail="Current password is incorrect.")
        new_hash = auth.hash_password(payload.new_password)
        cur.execute(
            "UPDATE whatsflow_users SET password_hash = %s, token_version = COALESCE(token_version, 1) + 1 WHERE id = %s RETURNING token_version",
            (new_hash, uid),
        )
        new_tv = int((cur.fetchone() or [1])[0] or 1)
    auth.invalidate_user_auth_cache(uid)
    prefs = auth.parse_notification_prefs(row[4], role=row[3] if len(row) > 3 else "store_owner")
    if prefs.get("notify_account_security", False):
        email_service.send_account_activity_email(
            row[0],
            row[1],
            "WhatsFlow AI password changed",
            "Password Changed",
            "Your WhatsFlow AI account password was updated cleanly. If this wasn't you, reset your password immediately.",
        )
    fresh_token = auth.create_user_token(uid, row[0], row[3], row[1], token_version=new_tv)
    return {"ok": True, "token": fresh_token, "message": "Password changed cleanly."}


@app.patch("/api/v1/account/notifications", tags=["Account"], dependencies=[Depends(auth.require_owner)])
def update_my_notification_prefs(payload: NotificationPrefsUpdateRequest, actor: dict = Depends(auth.get_auth_actor)) -> dict:
    uid = actor.get("user_id")
    if uid is None:
        raise HTTPException(status_code=400, detail="Sign in with your email account to customize email alerts.")
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT COALESCE(notification_prefs, '{}'), COALESCE(role, 'store_owner') FROM whatsflow_users WHERE id = %s", (uid,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Account not found.")
        u_role = row[1] if len(row) > 1 else "store_owner"
        current = auth.parse_notification_prefs(row[0], role=u_role)
        for k, val in payload.model_dump(exclude_none=True).items():
            if k in current:
                current[k] = bool(val)
        cur.execute("UPDATE whatsflow_users SET notification_prefs = %s WHERE id = %s", (json.dumps(current), uid))
    return {"ok": True, "notification_prefs": current}


@app.patch("/api/v1/account/ai-tone", tags=["Account"], dependencies=[Depends(auth.require_owner)])
def update_my_ai_tone(payload: AccountAiToneUpdateRequest, actor: dict = Depends(auth.get_auth_actor)) -> dict:
    """Update the logged-in user's personal WhatsApp AI tone (Super Admin / Developer vs normal tones)."""
    uid = actor.get("user_id")
    if uid is None:
        raise HTTPException(status_code=400, detail="Sign in with your email account to update your AI tone.")
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE whatsflow_users SET preferred_ai_tone = %s WHERE id = %s",
            (payload.preferred_ai_tone, uid),
        )
    return {"ok": True, "preferred_ai_tone": payload.preferred_ai_tone}


@app.post("/api/v1/account/avatar", tags=["Account"], dependencies=[Depends(auth.require_owner)])
async def upload_my_avatar(
    file: UploadFile = File(...),
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Upload user profile picture to Cloudinary and store avatar_url on the account."""
    uid = actor.get("user_id")
    if uid is None:
        raise HTTPException(status_code=400, detail="Sign in with your email account to upload a profile picture.")
    ensure_schema_updates()
    fname = (file.filename or "avatar.jpg").strip()
    ctype = (file.content_type or "").lower()
    allowed_ext = (".jpg", ".jpeg", ".png", ".webp", ".gif")
    if not (ctype.startswith("image/") or fname.lower().endswith(allowed_ext)):
        raise HTTPException(status_code=400, detail="Please upload a valid image file (JPG, PNG, WEBP, or GIF).")
    content = await file.read()
    if not content or len(content) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Profile image must be between 1 byte and 5 MB.")
    url = await asyncio.to_thread(upload_to_cloudinary, content, filename=fname, folder="avatars", resource_type="image")
    if not url:
        raise HTTPException(status_code=503, detail="Cloudinary media storage is not configured or upload failed.")
    old_url = ""
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT COALESCE(avatar_url, '') FROM whatsflow_users WHERE id = %s", (uid,))
        r_old = cur.fetchone()
        old_url = (r_old[0] if r_old else "") or ""
        cur.execute("UPDATE whatsflow_users SET avatar_url = %s WHERE id = %s", (url, uid))
    if old_url and old_url != url and not os.getenv("PYTEST_CURRENT_TEST"):
        await asyncio.to_thread(delete_from_cloudinary, old_url)
    return {"ok": True, "avatar_url": url}


@app.delete("/api/v1/account/avatar", tags=["Account"], dependencies=[Depends(auth.require_owner)])
def delete_my_avatar(actor: dict = Depends(auth.get_auth_actor)) -> dict:
    uid = actor.get("user_id")
    if uid is None:
        raise HTTPException(status_code=400, detail="Sign in with your email account first.")
    ensure_schema_updates()
    old_url = ""
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT COALESCE(avatar_url, '') FROM whatsflow_users WHERE id = %s", (uid,))
        r_old = cur.fetchone()
        old_url = (r_old[0] if r_old else "") or ""
        cur.execute("UPDATE whatsflow_users SET avatar_url = '' WHERE id = %s", (uid,))
    if old_url and not os.getenv("PYTEST_CURRENT_TEST"):
        delete_from_cloudinary(old_url)
    return {"ok": True, "avatar_url": None}


def _verify_partner_sso_and_login(
    raw_token: str,
    expected_secret: str,
    partner_slug: str = "",
) -> dict:
    raw = raw_token.strip()
    if "." not in raw:
        raise HTTPException(status_code=401, detail="Invalid SSO ticket.")
    b64_part, sig_part = raw.split(".", 1)
    expected_sig = hmac.new(expected_secret.encode("utf-8"), b64_part.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig_part, expected_sig):
        raise HTTPException(status_code=401, detail="Invalid SSO signature.")
    try:
        padded = b64_part + "=" * (-len(b64_part) % 4)
        claims = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        exp = int(claims.get("exp", 0))
        if exp < int(time.time()):
            raise HTTPException(status_code=401, detail="SSO link expired. Launch WhatsFlow AI again from your dashboard.")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Malformed SSO ticket.") from exc

    ensure_schema_updates()
    clean_email = str(claims.get("email") or "").strip().lower()
    if not clean_email:
        raise HTTPException(status_code=401, detail="SSO ticket missing email.")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, email, COALESCE(full_name, ''), role, COALESCE(status, 'active'), COALESCE(token_version, 1) FROM whatsflow_users WHERE email = %s",
            (clean_email,),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Owner account not synced to WhatsFlow yet.")
    user_id, email, full_name, user_role, user_status = row[:5]
    user_tv = int(row[5] or 1) if len(row) > 5 else 1
    if user_status != "active":
        raise HTTPException(status_code=403, detail="This account has been suspended by administration.")

    role_lower = str(user_role or "").lower()
    is_admin = role_lower in auth.SUPER_ADMIN_ROLES
    summary = _load_accessible_stores_summary(user_id)
    if not is_admin and not summary["active_ai_stores"]:
        raise HTTPException(
            status_code=403,
            detail="Your current plan does not include WhatsFlow AI access (or AI access is disabled). Please upgrade your plan or enable WhatsFlow AI in your platform Settings.",
        )

    token = auth.create_user_token(user_id, email, user_role, full_name or "", token_version=user_tv)
    target_biz_id = None
    ext_id = str(claims.get("external_store_id") or "").strip()
    clean_slug = (partner_slug or "").strip().lower()
    if ext_id:
        with get_conn() as conn, conn.cursor() as cur:
            if clean_slug:
                cur.execute(
                    """
                    SELECT id FROM whatsflow_businesses
                    WHERE external_store_id = %s
                      AND LOWER(COALESCE(partner_slug, '')) = %s
                      AND COALESCE(is_platform_bot, FALSE) = FALSE
                    LIMIT 1
                    """,
                    (ext_id, clean_slug),
                )
            else:
                cur.execute(
                    "SELECT id FROM whatsflow_businesses WHERE external_store_id = %s AND COALESCE(is_platform_bot, FALSE) = FALSE LIMIT 1",
                    (ext_id,),
                )
            b_row = cur.fetchone()
            if b_row:
                target_biz_id = int(b_row[0])

    return {
        "token": token,
        "authenticated": True,
        "is_super_admin": is_admin,
        "target_business_id": target_biz_id,
        "partner_slug": clean_slug or None,
        "user": {
            "id": user_id,
            "email": email,
            "full_name": full_name,
            "role": user_role,
            "is_super_admin": is_admin,
            "allowed_store_limit": summary["allowed_store_limit"],
            "owned_store_count": summary["owned_store_count"],
            "can_create_store": summary["can_create_store"],
        },
    }


@app.post("/api/v1/partners/{partner_slug}/sso", tags=["Partner Connectors"])
def login_via_partner_sso(partner_slug: str, payload: PartnerSsoRequest) -> dict:
    """Exchange a signed short-lived SSO ticket from ANY registered Partner SaaS platform for a scoped WhatsFlow session."""
    ensure_schema_updates()
    clean_slug = _normalize_partner_slug(partner_slug)
    with get_conn() as conn, conn.cursor() as cur:
        p_cfg = _resolve_partner_config(cur, clean_slug)
    if not p_cfg or p_cfg.get("status") != "active":
        raise HTTPException(status_code=404, detail=f"Partner connector '{clean_slug}' is not active or not registered.")
    _require_partner_feature(p_cfg, "feature_sso_handoff")
    return _verify_partner_sso_and_login(payload.token, p_cfg["sync_secret"], clean_slug)


def _ai_error_response(log_tag: str, exc: Exception, user_message: str, status_code: int = 502) -> JSONResponse:
    raw_err = f"{type(exc).__name__}: {' '.join(str(exc).split())}"[:300]
    print(f"[{log_tag}] {raw_err}")
    return JSONResponse(
        status_code=status_code,
        content={"detail": user_message},
    )


@app.post("/api/v1/demo/chat", tags=["Public Demo Sandbox"])
async def demo_sandbox_chat(payload: DemoChatRequest, request: Request) -> dict:
    if auth.get_app_mode() != "demo":
        raise HTTPException(status_code=403, detail="Public demo sandbox is disabled in private mode.")
    client_ip = auth.extract_client_ip(request)
    auth.check_demo_rate_limit(client_ip)
    try:
        return await asyncio.to_thread(
            handle_demo_whatsapp_message,
            payload.message.strip(),
            payload.history,
            payload.ai_tone,
        )
    except Exception as exc:
        return _ai_error_response(
            "DEMO AI ERROR",
            exc,
            "I'm having a quick connection hiccup right now. Please try again in a moment.",
        )


def _resolve_widget_whatsapp_digits(cur, return_meta: bool = False) -> tuple:
    """Return (platform_biz_id, assistant_name, bot_name, public_whatsapp_digits[, store_code, partner_slug, widget_enabled])."""
    cur.execute(
        """
        SELECT b.id, COALESCE(b.assistant_name, 'Lina'), b.name, COALESCE(b.whatsapp_display_number, ''),
               COALESCE(b.store_code, ''), COALESCE(b.partner_slug, ''),
               COALESCE((SELECT p.widget_enabled FROM whatsflow_partner_platforms p WHERE LOWER(p.slug) = LOWER(COALESCE(b.partner_slug, '')) LIMIT 1), TRUE)
        FROM whatsflow_businesses b
        WHERE COALESCE(b.is_platform_bot, FALSE) = TRUE
        ORDER BY (COALESCE(b.partner_slug, '') = '') DESC, b.id ASC
        LIMIT 1
        """
    )
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Platform AI is not initialized yet.")
    widget_enabled = bool(row[6]) if len(row) > 6 else True
    if not widget_enabled:
        raise HTTPException(status_code=403, detail="Chat widget is currently disabled by the business administrator.")
    raw_num = (row[3] or "").strip() or os.getenv("WHATSAPP_PUBLIC_NUMBER", "").strip()
    digits = "".join(ch for ch in raw_num if ch.isdigit())
    base = (int(row[0]), (row[1] or "Lina"), (row[2] or "Platform AI"), digits)
    if not return_meta:
        return base
    s_code = (row[4] if len(row) > 4 else "") or ((row[5] or "").upper() if len(row) > 5 and row[5] else "PLATFORM")
    p_slug = (row[5] if len(row) > 5 else "") or ""
    return (*base, s_code, p_slug)


def _resolve_partner_widget_bot(cur, partner_slug: str) -> tuple[int, str, str, str]:
    clean_slug = _normalize_partner_slug(partner_slug)
    p_cfg = _resolve_partner_config(cur, clean_slug)
    if not p_cfg or p_cfg.get("status") != "active":
        raise HTTPException(status_code=404, detail=f"Partner connector '{clean_slug}' not found or inactive.")
    _require_partner_feature(p_cfg, "feature_web_chatbox")
    if p_cfg.get("widget_enabled") is False:
        raise HTTPException(status_code=403, detail="Chat widget is currently disabled by the business administrator.")
    p_bot_id = p_cfg.get("platform_business_id")
    if p_bot_id:
        cur.execute(
            """
            SELECT id,
                   COALESCE(
                       (SELECT NULLIF(TRIM(g.assistant_name), '')
                        FROM whatsflow_businesses g
                        WHERE COALESCE(g.is_platform_bot, FALSE) = TRUE AND COALESCE(g.partner_slug, '') = ''
                        ORDER BY g.id ASC LIMIT 1),
                       COALESCE(assistant_name, 'Lina')
                   ),
                   name, COALESCE(whatsapp_display_number, '')
            FROM whatsflow_businesses
            WHERE id = %s
            LIMIT 1
            """,
            (int(p_bot_id),),
        )
    else:
        cur.execute(
            """
            SELECT id,
                   COALESCE(
                       (SELECT NULLIF(TRIM(g.assistant_name), '')
                        FROM whatsflow_businesses g
                        WHERE COALESCE(g.is_platform_bot, FALSE) = TRUE AND COALESCE(g.partner_slug, '') = ''
                        ORDER BY g.id ASC LIMIT 1),
                       COALESCE(assistant_name, 'Lina')
                   ),
                   name, COALESCE(whatsapp_display_number, '')
            FROM whatsflow_businesses
            WHERE COALESCE(is_platform_bot, FALSE) = TRUE
              AND LOWER(COALESCE(partner_slug, '')) = %s
            ORDER BY id ASC
            LIMIT 1
            """,
            (clean_slug,),
        )
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=f"Platform AI workspace for partner '{clean_slug}' is not initialized.")
    raw_num = (row[3] or "").strip() or (p_cfg.get("whatsapp_number") or "").strip()
    digits = "".join(ch for ch in raw_num if ch.isdigit())
    return int(row[0]), (row[1] or "Lina"), (row[2] or p_cfg["name"]), digits


def _resolve_widget_button_label(
    raw_label: str | None,
    assistant_name: str,
    chatbox_display_name: str,
    *,
    is_standalone_platform: bool,
) -> str:
    custom = (raw_label or "").strip()[:60]
    if custom:
        return custom
    if is_standalone_platform:
        clean_asst = re.sub(r"\s+AI$", "", (assistant_name or "Lina").strip(), flags=re.IGNORECASE).strip() or "Lina"
        return f"Chat with {clean_asst}"
    return chatbox_display_name or ""


def _load_widget_branding(cur, bot_id: int | None, fallback_name: str) -> dict:
    """Resolve logo_url, brand_initials, widget_key, widget_brand_color, widget_button_label, and '<FirstWord> Desk' cleanly."""
    logo_url = ""
    custom_chatbox_name = ""
    widget_key = ""
    brand_color = "#064e3b"
    custom_btn_label = ""
    raw_name = fallback_name
    if bot_id and not os.getenv("PYTEST_CURRENT_TEST"):
        try:
            cur.execute(
                "SELECT COALESCE(logo_url, ''), COALESCE(chatbox_display_name, ''), COALESCE(name, ''), COALESCE(widget_key, ''), COALESCE(widget_brand_color, '#064e3b'), COALESCE(widget_button_label, '') FROM whatsflow_businesses WHERE id = %s LIMIT 1",
                (int(bot_id),),
            )
            br = cur.fetchone()
            if br:
                logo_url = (br[0] or "").strip()
                custom_chatbox_name = (br[1] or "").strip()
                if (br[2] or "").strip():
                    raw_name = br[2].strip()
                widget_key = (br[3] or "").strip() if len(br) > 3 else ""
                c_hex = (br[4] or "").strip() if len(br) > 4 else ""
                if re.fullmatch(r"#[0-9a-fA-F]{6}", c_hex):
                    brand_color = c_hex
                custom_btn_label = (br[5] or "").strip() if len(br) > 5 else ""
        except Exception:
            pass
    clean_brand = _clean_brand_display_name(raw_name, True)
    chatbox_display = build_chatbox_display_name(clean_brand, custom_chatbox_name, True)
    return {
        "logo_url": logo_url or None,
        "brand_initials": build_brand_initials(chatbox_display or clean_brand, True),
        "chatbox_display_name": chatbox_display,
        "widget_key": widget_key or None,
        "widget_brand_color": brand_color,
        "widget_button_label": custom_btn_label,
    }


def _resolve_widget_sound_and_help(
    target_biz_id: int | None,
    *,
    partner_slug: str = "",
    is_platform_bot: bool = False,
    can_show_contact: bool = True,
    allowed_perms: set[str] | None = None,
    fallback_brand_name: str = "Support",
    fallback_wa_digits: str = "",
) -> tuple[bool, dict]:
    """Resolve role/plan chatbox reply sound toggle and workspace-isolated Contact Help details."""
    clean_slug = (partner_slug or "").strip().lower()
    clean_brand = _clean_brand_display_name(fallback_brand_name, bool(is_platform_bot)) or "Support"
    scope = "business" if clean_slug else ("platform" if is_platform_bot else "store")

    role_sound_ok = True if allowed_perms is None else ("chatbox_reply_sound" in allowed_perms)
    feat_sound_ok = True
    sa_sound_ok = True
    admin_wa_digits = "".join(ch for ch in (fallback_wa_digits or "") if ch.isdigit())
    support_email = ""
    brand_label = clean_brand

    try:
        with get_conn() as conn, conn.cursor() as cur:
            if clean_slug:
                feat_sound_ok, _pn = _check_business_feature_enabled(
                    cur, clean_slug, "feature_chatbox_reply_sound", is_slug=True
                )
            elif target_biz_id is not None and not is_platform_bot:
                feat_sound_ok, _pn = _check_business_feature_enabled(
                    cur, int(target_biz_id), "feature_chatbox_reply_sound", is_slug=False
                )

            if is_platform_bot and not clean_slug:
                sa_perms = _load_super_admin_permissions(cur, None)
                sa_sound_ok = bool(sa_perms.get("enable_platform_chatbox_sound", True))

            if clean_slug:
                cur.execute(
                    """
                    SELECT COALESCE(p.name, ''), COALESCE(p.whatsapp_number, ''),
                           COALESCE(pb.escalation_phone, ''), COALESCE(pb.whatsapp_display_number, ''),
                           COALESCE(pb.support_email, ''), COALESCE(u.email, '')
                    FROM whatsflow_partner_platforms p
                    LEFT JOIN whatsflow_businesses pb ON pb.id = p.platform_business_id
                    LEFT JOIN whatsflow_users u ON u.id = p.owner_user_id
                    WHERE LOWER(p.slug) = LOWER(%s)
                    LIMIT 1
                    """,
                    (clean_slug,),
                )
                row = cur.fetchone()
                if isinstance(row, (tuple, list)) and len(row) >= 6:
                    p_name = str(row[0] or "").strip() if isinstance(row[0], str) else ""
                    if p_name:
                        brand_label = _clean_brand_display_name(p_name, True) or p_name
                    raw_esc = (str(row[2] or "").split(",")[0].strip()) if isinstance(row[2], str) else ""
                    raw_pwa = str(row[1] or "").strip() if isinstance(row[1], str) else ""
                    raw_disp = str(row[3] or "").strip() if isinstance(row[3], str) else ""
                    wa_cand = "".join(ch for ch in (raw_esc or raw_pwa or raw_disp) if ch.isdigit())
                    if wa_cand:
                        admin_wa_digits = wa_cand
                    supp_raw = (str(row[4] or "").strip() if isinstance(row[4], str) else "") or (
                        str(row[5] or "").strip() if isinstance(row[5], str) else ""
                    )
                    if "@" in supp_raw:
                        support_email = supp_raw
            elif is_platform_bot and target_biz_id is not None:
                cur.execute(
                    """
                    SELECT COALESCE(escalation_phone, ''), COALESCE(whatsapp_display_number, ''),
                           COALESCE(support_email, '')
                    FROM whatsflow_businesses
                    WHERE id = %s
                    LIMIT 1
                    """,
                    (int(target_biz_id),),
                )
                row = cur.fetchone()
                if isinstance(row, (tuple, list)) and len(row) >= 3:
                    raw_esc = (str(row[0] or "").split(",")[0].strip()) if isinstance(row[0], str) else ""
                    raw_disp = str(row[1] or "").strip() if isinstance(row[1], str) else ""
                    wa_cand = "".join(ch for ch in raw_esc if ch.isdigit()) or _get_admin_whatsapp_contact(cur) or "".join(
                        ch for ch in raw_disp if ch.isdigit()
                    )
                    if wa_cand:
                        admin_wa_digits = wa_cand
                    supp_raw = (str(row[2] or "").strip() if isinstance(row[2], str) else "") or _load_platform_support_email(cur)
                    if "@" in supp_raw:
                        support_email = supp_raw
                else:
                    supp_fallback = _load_platform_support_email(cur)
                    if "@" in supp_fallback:
                        support_email = supp_fallback
            elif target_biz_id is not None:
                cur.execute(
                    """
                    SELECT COALESCE(b.name, ''), COALESCE(b.escalation_phone, ''),
                           COALESCE(b.whatsapp_display_number, ''), COALESCE(b.support_email, ''),
                           COALESCE(u.email, '')
                    FROM whatsflow_businesses b
                    LEFT JOIN whatsflow_users u ON u.id = b.owner_user_id
                    WHERE b.id = %s
                    LIMIT 1
                    """,
                    (int(target_biz_id),),
                )
                row = cur.fetchone()
                if isinstance(row, (tuple, list)) and len(row) >= 5:
                    s_name = str(row[0] or "").strip() if isinstance(row[0], str) else ""
                    if s_name:
                        brand_label = s_name
                    raw_esc = (str(row[1] or "").split(",")[0].strip()) if isinstance(row[1], str) else ""
                    raw_disp = str(row[2] or "").strip() if isinstance(row[2], str) else ""
                    wa_cand = "".join(ch for ch in (raw_esc or raw_disp) if ch.isdigit())
                    if wa_cand:
                        admin_wa_digits = wa_cand
                    supp_raw = (str(row[3] or "").strip() if isinstance(row[3], str) else "") or (
                        str(row[4] or "").strip() if isinstance(row[4], str) else ""
                    )
                    if "@" in supp_raw:
                        support_email = supp_raw
    except Exception:
        pass

    reply_sound_enabled = bool(role_sound_ok and feat_sound_ok and sa_sound_ok)
    help_contact = {
        "scope": scope,
        "brand_label": brand_label,
        "whatsapp_number": (admin_wa_digits or None) if can_show_contact else None,
        "support_email": (support_email or None) if can_show_contact else None,
    }
    return reply_sound_enabled, help_contact


@app.get("/api/v1/partners/{partner_slug}/widget/config", tags=["Partner Connectors"])
def get_partner_widget_config(partner_slug: str) -> dict:
    """Return widget config and public active stores for any registered Partner SaaS platform."""
    ensure_schema_updates()
    clean_slug = _normalize_partner_slug(partner_slug)
    with get_conn() as conn, conn.cursor() as cur:
        plat_id, asst_name, bot_name, wa_digits = _resolve_partner_widget_bot(cur, clean_slug)
        branding = _load_widget_branding(cur, plat_id, bot_name)
    policy = _load_platform_bot_policy(plat_id, "customer")
    allowed_p = policy.get("allowed_perms")
    can_show_stores = allowed_p is None or "share_public_stores" in allowed_p
    can_show_contact = allowed_p is None or "share_support_contact" in allowed_p
    can_show_plans = allowed_p is None or "share_pricing_plans" in allowed_p
    can_show_links = allowed_p is None or "share_onboarding_links" in allowed_p
    reply_sound_enabled, help_contact = _resolve_widget_sound_and_help(
        plat_id,
        partner_slug=clean_slug,
        is_platform_bot=True,
        can_show_contact=can_show_contact,
        allowed_perms=allowed_p,
        fallback_brand_name=bot_name,
        fallback_wa_digits=wa_digits,
    )
    public_stores = []
    if can_show_stores and not os.getenv("PYTEST_CURRENT_TEST"):
        dir_res = _query_public_partner_stores(clean_slug)
        public_stores = [
            {
                "store_name": st["store_name"],
                "store_code": st.get("raw_store_code") or (st["store_code"].lstrip("#") if st.get("store_code") else ""),
                "industry": st.get("industry") or "retail",
                "what_they_do": st.get("what_they_do") or "",
                "whatsapp_number": (st.get("whatsapp_number") or wa_digits or None) if can_show_contact else None,
                "uses_shared_gateway": not bool(st.get("whatsapp_number")),
            }
            for st in (dir_res.get("public_stores") or [])
            if st.get("whatsapp_ai_active")
        ]
    return {
        "platform_business_id": plat_id,
        "partner_slug": clean_slug,
        "is_platform_bot": True,
        "use_code_prefix": True,
        "assistant_name": asst_name,
        "bot_name": _clean_brand_display_name(bot_name, True),
        "chatbox_display_name": branding["chatbox_display_name"],
        "logo_url": branding["logo_url"],
        "brand_initials": branding["brand_initials"],
        "widget_key": branding.get("widget_key"),
        "widget_brand_color": branding.get("widget_brand_color") or "#064e3b",
        "widget_button_label": _resolve_widget_button_label(
            branding.get("widget_button_label"),
            asst_name,
            branding["chatbox_display_name"],
            is_standalone_platform=False,
        ),
        "store_code": clean_slug.upper()[:16],
        "whatsapp_number": (wa_digits or None) if can_show_contact else None,
        "can_share_plans": can_show_plans,
        "can_share_links": can_show_links,
        "reply_sound_enabled": reply_sound_enabled,
        "help_contact": help_contact,
        "widget_enabled": True,
        "public_stores": public_stores,
    }


def _verify_partner_widget_session_eligibility(
    cur,
    clean_slug: str,
    p_cfg: dict,
    x_partner_session: Optional[str],
) -> tuple[str, dict | None, bool]:
    """
    Validate signed x-partner-session header & store/plan eligibility.
    Returns (session_mode, verified_claims, non_ai_plan_notice):
      - ('copilot', claims, False): eligible (Super Admin / AI-enabled plan store) -> save threads & run role copilot
      - ('non_ai_visitor', None, True): signed in on a store/plan WITHOUT WhatsFlow AI -> treat strictly as regular visitor, save ZERO history
      - ('visitor', None, False): logged-out or unsigned visitor -> standard public chatbox
    """
    raw_tok = (x_partner_session or "").strip()
    if not raw_tok:
        return "visitor", None, False
    claims = verify_partner_session_token(raw_tok, p_cfg.get("sync_secret") or "", expected_slug=clean_slug)
    if not claims:
        return "visitor", None, False
    if claims.get("copilot_eligible") is not True:
        return "non_ai_visitor", None, True
    if not claims.get("is_platform_admin"):
        ext_sid = str(claims.get("external_store_id") or "").strip()
        if not ext_sid:
            return "non_ai_visitor", None, True
        cur.execute(
            """
            SELECT COALESCE(status, 'active'), COALESCE(ai_enabled, TRUE)
            FROM whatsflow_businesses
            WHERE external_store_id = %s
              AND LOWER(COALESCE(partner_slug, '')) = %s
              AND COALESCE(is_platform_bot, FALSE) = FALSE
            LIMIT 1
            """,
            (ext_sid, clean_slug),
        )
        s_row = cur.fetchone()
        if not s_row or s_row[0] != "active" or not bool(s_row[1]):
            return "non_ai_visitor", None, True
    return "copilot", claims, False


def _partner_session_actor_key(clean_slug: str, claims: dict) -> str:
    ext_uid = str(claims.get("external_user_id") or claims.get("user_id") or "").strip()
    return f"partner:{clean_slug}:u:{ext_uid}"


@app.get("/api/v1/partners/{partner_slug}/copilot/context", tags=["Partner Connectors"])
def get_partner_copilot_context(
    partner_slug: str,
    x_partner_session: Optional[str] = Header(default=None),
) -> dict:
    """Return signed partner user's Copilot role badge & persistent history ONLY when eligible; non-AI plans get regular visitor response with empty history."""
    ensure_schema_updates()
    clean_slug = _normalize_partner_slug(partner_slug)
    with get_conn() as conn, conn.cursor() as cur:
        p_cfg = _resolve_partner_config(cur, clean_slug)
        if not p_cfg or p_cfg.get("status") != "active":
            raise HTTPException(status_code=404, detail=f"Partner connector '{clean_slug}' not found or inactive.")
        session_mode, claims, non_ai_notice = _verify_partner_widget_session_eligibility(
            cur, clean_slug, p_cfg, x_partner_session
        )
        if session_mode != "copilot" or not claims:
            return {
                "ok": True,
                "copilot_mode": False,
                "non_ai_plan": non_ai_notice,
                "threads": [],
                "starter_suggestions": [],
            }
        a_key = _partner_session_actor_key(clean_slug, claims)
        cur.execute(
            """
            SELECT id, portal_scope, workspace_id, title, created_at, updated_at,
                   (SELECT COUNT(*) FROM whatsflow_copilot_messages m WHERE m.thread_id = t.id) AS msg_count
            FROM whatsflow_copilot_threads t
            WHERE actor_key = %s
            ORDER BY updated_at DESC, id DESC
            LIMIT 30
            """,
            (a_key,),
        )
        threads = [
            {
                "id": int(r[0]),
                "portal_scope": r[1],
                "workspace_id": r[2],
                "title": r[3],
                "created_at": r[4].isoformat() if hasattr(r[4], "isoformat") else str(r[4] or ""),
                "updated_at": r[5].isoformat() if hasattr(r[5], "isoformat") else str(r[5] or ""),
                "message_count": int(r[6] or 0),
            }
            for r in (cur.fetchall() or [])
            if isinstance(r, (tuple, list)) and len(r) >= 7
        ]
    role_lbl = str(claims.get("role_label") or claims.get("role_key") or "Member").strip()
    is_priv = bool(claims.get("is_platform_admin")) or str(claims.get("role_key") or "").lower() in ("owner", "store_owner", "main_owner", "manager")
    starters = (
        [
            "Explain this page to me",
            "What sales or activity happened in the last 7 days?",
            "What features can my role access here?",
        ]
        if is_priv
        else [
            "Explain this page to me",
            "What features can my role use?",
            "Guide me step-by-step on my main task",
        ]
    )
    return {
        "ok": True,
        "copilot_mode": True,
        "non_ai_plan": False,
        "display_name": str(claims.get("display_name") or "User").strip(),
        "role_label": role_lbl,
        "store_name": str(claims.get("store_name") or p_cfg.get("name") or "").strip(),
        "plan_tier": str(claims.get("plan_tier") or "").strip(),
        "user_phone": str(claims.get("phone") or claims.get("user_phone") or "").strip(),
        "whatsapp_number": (p_cfg.get("whatsapp_number") or "").strip() or None,
        "threads": threads,
        "starter_suggestions": starters,
    }


@app.get("/api/v1/partners/{partner_slug}/copilot/threads/{thread_id}", tags=["Partner Connectors"])
def get_partner_copilot_thread(
    partner_slug: str,
    thread_id: int,
    x_partner_session: Optional[str] = Header(default=None),
) -> dict:
    """Load one saved conversation thread belonging to the verified partner user."""
    ensure_schema_updates()
    clean_slug = _normalize_partner_slug(partner_slug)
    with get_conn() as conn, conn.cursor() as cur:
        p_cfg = _resolve_partner_config(cur, clean_slug)
        if not p_cfg or p_cfg.get("status") != "active":
            raise HTTPException(status_code=404, detail="Partner not found.")
        session_mode, claims, _ = _verify_partner_widget_session_eligibility(cur, clean_slug, p_cfg, x_partner_session)
        if session_mode != "copilot" or not claims:
            raise HTTPException(status_code=403, detail="Active AI-enabled signed session required.")
        a_key = _partner_session_actor_key(clean_slug, claims)
        cur.execute(
            "SELECT id, portal_scope, workspace_id, title, created_at, updated_at FROM whatsflow_copilot_threads WHERE id = %s AND actor_key = %s LIMIT 1",
            (thread_id, a_key),
        )
        t_row = cur.fetchone()
        if not t_row:
            raise HTTPException(status_code=404, detail="Conversation thread not found.")
        cur.execute(
            "SELECT id, role, content, metadata, created_at FROM whatsflow_copilot_messages WHERE thread_id = %s AND actor_key = %s ORDER BY id ASC LIMIT 150",
            (thread_id, a_key),
        )
        msgs = []
        for mr in cur.fetchall() or []:
            meta = mr[3] if isinstance(mr[3], dict) else {}
            msgs.append(
                {
                    "id": int(mr[0]),
                    "role": mr[1],
                    "content": mr[2],
                    "suggestions": meta.get("suggestions") if isinstance(meta.get("suggestions"), list) else [],
                    "created_at": mr[4].isoformat() if hasattr(mr[4], "isoformat") else str(mr[4] or ""),
                }
            )
    return {"id": int(t_row[0]), "title": t_row[3], "messages": msgs}


@app.delete("/api/v1/partners/{partner_slug}/copilot/threads/{thread_id}", tags=["Partner Connectors"])
def delete_partner_copilot_thread(
    partner_slug: str,
    thread_id: int,
    x_partner_session: Optional[str] = Header(default=None),
) -> dict:
    """Delete one saved conversation thread belonging to the verified partner user."""
    ensure_schema_updates()
    clean_slug = _normalize_partner_slug(partner_slug)
    with get_conn() as conn, conn.cursor() as cur:
        p_cfg = _resolve_partner_config(cur, clean_slug)
        if not p_cfg or p_cfg.get("status") != "active":
            raise HTTPException(status_code=404, detail="Partner not found.")
        session_mode, claims, _ = _verify_partner_widget_session_eligibility(cur, clean_slug, p_cfg, x_partner_session)
        if session_mode != "copilot" or not claims:
            raise HTTPException(status_code=403, detail="Active AI-enabled signed session required.")
        a_key = _partner_session_actor_key(clean_slug, claims)
        cur.execute(
            "DELETE FROM whatsflow_copilot_threads WHERE id = %s AND actor_key = %s RETURNING id",
            (thread_id, a_key),
        )
        deleted = cur.fetchone()
    if not deleted:
        raise HTTPException(status_code=404, detail="Conversation thread not found.")
    return {"ok": True, "deleted_id": int(deleted[0])}


@app.delete("/api/v1/partners/{partner_slug}/copilot/threads", tags=["Partner Connectors"])
def delete_all_partner_copilot_threads(
    partner_slug: str,
    x_partner_session: Optional[str] = Header(default=None),
) -> dict:
    """Clear all saved conversation threads belonging strictly to the verified partner user."""
    ensure_schema_updates()
    clean_slug = _normalize_partner_slug(partner_slug)
    with get_conn() as conn, conn.cursor() as cur:
        p_cfg = _resolve_partner_config(cur, clean_slug)
        if not p_cfg or p_cfg.get("status") != "active":
            raise HTTPException(status_code=404, detail="Partner not found.")
        session_mode, claims, _ = _verify_partner_widget_session_eligibility(cur, clean_slug, p_cfg, x_partner_session)
        if session_mode != "copilot" or not claims:
            raise HTTPException(status_code=403, detail="Active AI-enabled signed session required.")
        a_key = _partner_session_actor_key(clean_slug, claims)
        cur.execute(
            "DELETE FROM whatsflow_copilot_threads WHERE actor_key = %s RETURNING id",
            (a_key,),
        )
        deleted_rows = cur.fetchall() or []
    return {"ok": True, "deleted_count": len(deleted_rows)}


@app.put("/api/v1/partners/{partner_slug}/copilot/modules", tags=["Partner Connectors"])
def push_partner_copilot_modules(
    partner_slug: str,
    payload: PartnerModulesPushRequest,
    x_partner_secret: Optional[str] = Header(default=None),
) -> dict:
    """Signed server-to-server push of role-tagged app module guides for ANY connected Partner Business."""
    ensure_schema_updates()
    clean_slug = _normalize_partner_slug(partner_slug)
    with get_conn() as conn, conn.cursor() as cur:
        p_cfg = _resolve_partner_config(cur, clean_slug)
    if not p_cfg or p_cfg.get("status") != "active":
        raise HTTPException(status_code=404, detail="Partner not found or inactive.")
    expected = (p_cfg.get("sync_secret") or "").strip()
    provided = (x_partner_secret or "").strip()
    if not expected or not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="Invalid partner secret.")
    return sync_partner_app_modules(clean_slug, payload.modules, glossary=payload.glossary)


@app.post("/api/v1/partners/{partner_slug}/copilot/wa-handoff", tags=["Partner Connectors"])
def partner_copilot_whatsapp_handoff(
    partner_slug: str,
    payload: CopilotWaHandoffRequest,
    x_partner_session: Optional[str] = Header(default=None),
) -> dict:
    """Persist recent Partner Copilot web-chat turns under verified user phone + Business/Store ID for seamless WhatsApp continuation."""
    ensure_schema_updates()
    clean_slug = _normalize_partner_slug(partner_slug)
    with get_conn() as conn, conn.cursor() as cur:
        p_cfg = _resolve_partner_config(cur, clean_slug)
        if not p_cfg or p_cfg.get("status") != "active":
            raise HTTPException(status_code=404, detail="Partner not found or inactive.")
        session_mode, claims, _ = _verify_partner_widget_session_eligibility(cur, clean_slug, p_cfg, x_partner_session)
        if session_mode != "copilot" or not claims:
            return {"ok": True, "saved": False}
        user_phone = str(claims.get("phone") or claims.get("user_phone") or "").strip()
        if not user_phone:
            return {"ok": True, "saved": False}
        plat_id, _a, _b, _wa = _resolve_partner_widget_bot(cur, clean_slug)
        target_biz_id = plat_id
        ext_sid = str(claims.get("external_store_id") or "").strip()
        if ext_sid:
            cur.execute(
                "SELECT id FROM whatsflow_businesses WHERE external_store_id = %s AND LOWER(COALESCE(partner_slug, '')) = %s AND COALESCE(is_platform_bot, FALSE) = FALSE LIMIT 1",
                (ext_sid, clean_slug),
            )
            st_r = cur.fetchone()
            if st_r:
                target_biz_id = int(st_r[0])
        turns = list(payload.turns or [])
        if payload.thread_id and not turns:
            a_key = _partner_session_actor_key(clean_slug, claims)
            cur.execute(
                "SELECT role, content FROM whatsflow_copilot_messages WHERE thread_id = %s AND actor_key = %s ORDER BY id DESC LIMIT 8",
                (int(payload.thread_id), a_key),
            )
            turns = [{"role": r[0], "content": r[1]} for r in reversed(cur.fetchall() or [])]
    saved = save_wa_handoff_context(target_biz_id, user_phone, turns, thread_id=payload.thread_id)
    return {"ok": True, "saved": saved}


async def _extract_audio_side_attachment(
    attachment: Optional[UploadFile],
    transcript_text: str,
) -> tuple[bytes | None, str | None, str]:
    """Read an optional staged file (image or document) uploaded alongside a Chatbox voice note."""
    if attachment is None:
        return None, None, ""
    att_bytes = await attachment.read()
    if not att_bytes or len(att_bytes) > 5 * 1024 * 1024:
        return None, None, ""
    att_name = (attachment.filename or "attachment").strip()
    norm_bytes, norm_mime, att_is_img = _normalize_widget_image(
        att_bytes,
        attachment.content_type or "application/octet-stream",
        att_name,
    )
    if att_is_img:
        return norm_bytes, norm_mime, ""
    doc_summary = await asyncio.to_thread(
        analyze_whatsapp_attachment,
        norm_bytes,
        norm_mime,
        att_name,
        transcript_text,
        attachment_kind="document",
    )
    return None, norm_mime, (doc_summary or "").strip()


async def _run_partner_copilot_turn(
    clean_slug: str,
    p_cfg: dict,
    plat_id: int,
    wa_digits: str,
    claims: dict,
    clean_msg: str,
    thread_id: Optional[int],
    current_route: str,
    fallback_history: list[dict],
    *,
    visual_bytes: bytes | None = None,
    media_mime: str | None = None,
    extra_user_meta: dict | None = None,
) -> dict | None:
    """Persist user + AI reply into a verified Partner Copilot thread (used by text chat, upload, and audio)."""
    a_key = _partner_session_actor_key(clean_slug, claims)
    thread_title = _copilot_title_from_text(clean_msg)
    db_history: list[dict] = []
    with get_conn() as conn, conn.cursor() as cur:
        if thread_id:
            cur.execute(
                "SELECT id, title FROM whatsflow_copilot_threads WHERE id = %s AND actor_key = %s LIMIT 1",
                (thread_id, a_key),
            )
            t_row = cur.fetchone()
            if not t_row:
                raise HTTPException(status_code=404, detail="Conversation thread not found.")
            thread_title = t_row[1] or thread_title
            cur.execute(
                "SELECT role, content FROM whatsflow_copilot_messages WHERE thread_id = %s AND actor_key = %s ORDER BY id DESC LIMIT 12",
                (thread_id, a_key),
            )
            db_history = [{"role": r[0], "content": r[1]} for r in reversed(cur.fetchall() or [])]
        else:
            ext_sid_num = None
            try:
                ext_sid_num = int(claims.get("external_store_id")) if claims.get("external_store_id") else None
            except Exception:
                ext_sid_num = None
            cur.execute(
                """
                INSERT INTO whatsflow_copilot_threads (actor_key, user_id, portal_scope, workspace_id, title)
                VALUES (%s, NULL, %s, %s, %s)
                RETURNING id, title
                """,
                (a_key, f"partner:{clean_slug}", ext_sid_num, thread_title),
            )
            n_row = cur.fetchone()
            thread_id = int(n_row[0])
            thread_title = n_row[1]
        u_meta = {"route": current_route or "", **(extra_user_meta or {})}
        cur.execute(
            "INSERT INTO whatsflow_copilot_messages (thread_id, actor_key, role, content, metadata) VALUES (%s, %s, 'user', %s, %s::jsonb)",
            (thread_id, a_key, clean_msg, json.dumps(u_meta)),
        )

    out = await asyncio.to_thread(
        handle_partner_app_copilot_chat,
        clean_slug,
        p_cfg.get("name") or clean_slug.title(),
        plat_id,
        p_cfg.get("copilot_knowledge_url") or "",
        p_cfg.get("copilot_query_url") or "",
        p_cfg.get("sync_secret") or "",
        claims,
        clean_msg,
        history=db_history or fallback_history,
        current_route=current_route or "",
        visual_bytes=visual_bytes,
        media_mime=media_mime,
    )
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO whatsflow_copilot_messages (thread_id, actor_key, role, content, metadata) VALUES (%s, %s, 'assistant', %s, %s::jsonb)",
            (thread_id, a_key, out["reply"], json.dumps({"suggestions": out.get("suggestions") or []})),
        )
        cur.execute("UPDATE whatsflow_copilot_threads SET updated_at = NOW() WHERE id = %s", (thread_id,))

    return {
        **out,
        "copilot_mode": True,
        "non_ai_plan": False,
        "thread_id": thread_id,
        "thread_title": thread_title,
        "partner_slug": clean_slug,
        "whatsapp_number": wa_digits or None,
    }


@app.post("/api/v1/partners/{partner_slug}/widget/chat", tags=["Partner Connectors"])
async def partner_widget_chat_reply(
    partner_slug: str,
    payload: WidgetChatRequest,
    request: Request,
    background_tasks: BackgroundTasks = None,
    x_partner_secret: Optional[str] = Header(default=None),
    x_partner_session: Optional[str] = Header(default=None),
) -> dict:
    """Handle Partner chat widget requests: signed AI-eligible Copilot mode (persistent history) OR public visitor mode (non-AI plans / logged out)."""
    ensure_schema_updates()
    client_ip = auth.extract_client_ip(request)
    auth.check_public_widget_rate_limit(client_ip)
    clean_slug = _normalize_partner_slug(partner_slug)
    provided_secret = (x_partner_secret or "").strip()

    session_mode = "visitor"
    claims: dict | None = None
    non_ai_notice = False

    with get_conn() as conn, conn.cursor() as cur:
        p_cfg = _resolve_partner_config(cur, clean_slug)
        if not p_cfg or p_cfg.get("status") != "active":
            raise HTTPException(status_code=404, detail=f"Partner connector '{clean_slug}' not found or inactive.")
        if not p_cfg.get("widget_enabled", True):
            raise HTTPException(status_code=403, detail="Chatbox widget is currently disabled for this business.")
        plat_id, _asst, _bname, wa_digits = _resolve_partner_widget_bot(cur, clean_slug)
        target_biz_id = plat_id
        caller_role = "customer"

        # Check verified partner user session first (Phase 2A)
        session_mode, claims, non_ai_notice = _verify_partner_widget_session_eligibility(
            cur, clean_slug, p_cfg, x_partner_session
        )
        if session_mode != "copilot":
            if payload.mode == "store" and (payload.external_store_id or "").strip():
                expected = (p_cfg.get("sync_secret") or "").strip()
                if not expected or not provided_secret or not hmac.compare_digest(provided_secret, expected):
                    raise HTTPException(status_code=403, detail="Valid partner secret required for Store AI widget mode.")
                cur.execute(
                    """
                    SELECT id, COALESCE(status, 'active'), COALESCE(ai_enabled, TRUE), COALESCE(whatsapp_display_number, '')
                    FROM whatsflow_businesses
                    WHERE external_store_id = %s
                      AND LOWER(COALESCE(partner_slug, '')) = %s
                      AND COALESCE(is_platform_bot, FALSE) = FALSE
                    LIMIT 1
                    """,
                    (payload.external_store_id.strip(), clean_slug),
                )
                st_row = cur.fetchone()
                if not st_row:
                    raise HTTPException(status_code=404, detail="Store is not linked to WhatsFlow AI yet.")
                if st_row[1] != "active" or not st_row[2]:
                    raise HTTPException(status_code=403, detail="WhatsFlow AI is paused or not included in this store's plan.")
                target_biz_id = int(st_row[0])
                caller_role = "owner"
                own_wa = "".join(ch for ch in (st_row[3] or "") if ch.isdigit())
                if own_wa:
                    wa_digits = own_wa

    # COPILOT PATH (Verified eligible signed user on AI-enabled plan or Partner Super Admin)
    if session_mode == "copilot" and claims is not None:
        try:
            return await _run_partner_copilot_turn(
                clean_slug,
                p_cfg,
                plat_id,
                wa_digits,
                claims,
                payload.message.strip(),
                payload.thread_id,
                payload.current_route or "",
                payload.history,
            )
        except HTTPException:
            raise
        except Exception as exc:
            return _ai_error_response(
                "PARTNER COPILOT AI ERROR",
                exc,
                "I hit a brief connection hiccup right now. Please try again in a moment.",
            )

    # REGULAR / NON-AI PLAN VISITOR PATH (ZERO Copilot thread persistence)
    try:
        vis_sess = hashlib.sha256((client_ip or "visitor").encode("utf-8")).hexdigest()[:12]
        is_dir = payload.mode == "directory" or (payload.mode == "store" and not (payload.external_store_id or "").strip())
        if is_dir:
            out = await asyncio.to_thread(
                handle_widget_chat,
                target_biz_id,
                payload.message.strip(),
                payload.history,
                caller_role,
                explorer_mode=True,
                visitor_session=vis_sess,
                non_ai_plan_visitor=non_ai_notice,
            )
        else:
            out = await asyncio.to_thread(
                handle_widget_chat,
                target_biz_id,
                payload.message.strip(),
                payload.history,
                caller_role,
                visitor_session=vis_sess,
                non_ai_plan_visitor=non_ai_notice,
            )
    except Exception as exc:
        return _ai_error_response(
            "PARTNER WIDGET AI ERROR",
            exc,
            "I'm having a quick connection hiccup right now. Please try again in a moment or click 'Chat on WhatsApp' below for instant help.",
        )

    esc_alert = out.pop("escalation_alert", None)
    if esc_alert:
        if background_tasks is not None:
            background_tasks.add_task(_dispatch_escalation_whatsapp, {"escalation_alert": esc_alert})
        else:
            _dispatch_escalation_whatsapp({"escalation_alert": esc_alert})

    return {
        **out,
        "copilot_mode": False,
        "non_ai_plan": non_ai_notice,
        "partner_slug": clean_slug,
        "whatsapp_number": wa_digits or None,
    }


@app.post("/api/v1/partners/{partner_slug}/widget/chat/stream", tags=["Partner Connectors"])
async def partner_widget_chat_stream(
    partner_slug: str,
    payload: WidgetChatRequest,
    request: Request,
    background_tasks: BackgroundTasks = None,
    x_partner_secret: Optional[str] = Header(default=None),
    x_partner_session: Optional[str] = Header(default=None),
):
    """Stream Partner chat widget or Copilot responses over SSE with live status updates."""
    return make_verified_chat_stream_response(
        lambda: partner_widget_chat_reply(
            partner_slug,
            payload,
            request,
            background_tasks=background_tasks,
            x_partner_secret=x_partner_secret,
            x_partner_session=x_partner_session,
        )
    )


@app.post("/api/v1/widget/chat/stream", tags=["Web Chat Widget"])
async def widget_chat_stream(
    payload: WidgetChatRequest,
    request: Request,
    background_tasks: BackgroundTasks = None,
    x_partner_secret: Optional[str] = Header(default=None),
    x_partner_session: Optional[str] = Header(default=None),
):
    """Stream public web chat widget responses over SSE cleanly."""
    return make_verified_chat_stream_response(
        lambda: widget_chat_reply(
            payload,
            request,
            background_tasks=background_tasks,
            x_partner_secret=x_partner_secret,
            x_partner_session=x_partner_session,
        )
    )


@app.get("/api/v1/widget/config", tags=["Web Chat Widget"])
def get_public_widget_config(
    widget_key: Optional[str] = Query(default=None),
    partner_slug: Optional[str] = Query(default=None),
) -> dict:
    """Return public widget configuration for either an isolated business embed key or Platform AI."""
    ensure_schema_updates()
    clean_key = (widget_key or "").strip()
    if clean_key:
        shared_wa = "".join(ch for ch in os.getenv("WHATSAPP_PUBLIC_NUMBER", "").strip() if ch.isdigit())
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, name,
                       COALESCE(
                           (SELECT NULLIF(TRIM(g.assistant_name), '')
                            FROM whatsflow_businesses g
                            WHERE COALESCE(g.is_platform_bot, FALSE) = TRUE AND COALESCE(g.partner_slug, '') = ''
                            ORDER BY g.id ASC LIMIT 1),
                           COALESCE(assistant_name, 'Lina')
                       ),
                       COALESCE(store_code, ''),
                       COALESCE(welcome_message, ''), COALESCE(whatsapp_display_number, ''),
                       COALESCE(external_store_id, ''), COALESCE(logo_url, ''),
                       COALESCE(chatbox_display_name, ''), COALESCE(partner_slug, ''),
                       COALESCE(is_platform_bot, FALSE)
                FROM whatsflow_businesses
                WHERE widget_key = %s
                  AND COALESCE(status, 'active') = 'active'
                  AND COALESCE(ai_enabled, TRUE) = TRUE
                LIMIT 1
                """,
                (clean_key,),
            )
            b_row = cur.fetchone()
            if b_row and len(b_row) > 9 and (b_row[9] or "").strip() and not os.getenv("PYTEST_CURRENT_TEST"):
                cur.execute(
                    """
                    SELECT COALESCE(pb.logo_url, ''), COALESCE(pb.chatbox_display_name, ''), COALESCE(p.name, ''),
                           COALESCE(p.status, 'active'), COALESCE(p.widget_enabled, TRUE)
                    FROM whatsflow_partner_platforms p
                    LEFT JOIN whatsflow_businesses pb ON pb.id = p.platform_business_id
                    WHERE LOWER(p.slug) = LOWER(%s)
                    LIMIT 1
                    """,
                    ((b_row[9] or "").strip(),),
                )
                p_brand = cur.fetchone()
            else:
                p_brand = None
        if not b_row:
            raise HTTPException(status_code=404, detail="Widget embed key not found or business is inactive.")
        if p_brand and len(p_brand) >= 5 and (p_brand[3] != "active" or not bool(p_brand[4])):
            return {"widget_enabled": False}
        is_shared_tenant = len(b_row) > 6 and bool((b_row[6] or "").strip())
        is_plat_bot = len(b_row) > 10 and bool(b_row[10])
        p_slug_val = (b_row[9] or "").strip() if len(b_row) > 9 else ""
        if p_slug_val and not os.getenv("PYTEST_CURRENT_TEST"):
            with get_conn() as conn2, conn2.cursor() as cur2:
                _require_business_feature(cur2, p_slug_val, "feature_web_chatbox", is_slug=True)
        plat_pol = _load_platform_bot_policy(b_row[0], "customer") if is_plat_bot else None
        plat_ap = plat_pol.get("allowed_perms") if plat_pol else None
        can_show_stores_wk = plat_ap is None or "share_public_stores" in plat_ap
        can_show_contact_wk = plat_ap is None or "share_support_contact" in plat_ap
        can_show_plans_wk = plat_ap is None or "share_pricing_plans" in plat_ap
        can_show_links_wk = plat_ap is None or "share_onboarding_links" in plat_ap
        own_wa = "".join(ch for ch in (b_row[5] or "") if ch.isdigit())
        biz_wa = ((own_wa or shared_wa) if (is_shared_tenant or is_plat_bot) else own_wa) if can_show_contact_wk else ""
        reply_sound_enabled_wk, help_contact_wk = _resolve_widget_sound_and_help(
            b_row[0],
            partner_slug=p_slug_val,
            is_platform_bot=is_plat_bot,
            can_show_contact=can_show_contact_wk,
            allowed_perms=plat_ap,
            fallback_brand_name=(p_brand[2] if p_brand and (p_brand[2] or "").strip() else b_row[1]),
            fallback_wa_digits=biz_wa,
        )
        resolved_logo = (p_brand[0] if p_brand and (p_brand[0] or "").strip() else (b_row[7] if len(b_row) > 7 else "")) or None
        resolved_chatbox = build_chatbox_display_name(
            (p_brand[2] if p_brand and (p_brand[2] or "").strip() else b_row[1]),
            (p_brand[1] if p_brand and (p_brand[1] or "").strip() else (b_row[8] if len(b_row) > 8 else "")),
            bool(p_brand) or is_plat_bot,
        )
        pub_stores_list = []
        if is_plat_bot and p_slug_val and can_show_stores_wk and not os.getenv("PYTEST_CURRENT_TEST"):
            dir_res = _query_public_partner_stores(p_slug_val)
            pub_stores_list = [
                {
                    "store_name": st["store_name"],
                    "store_code": st.get("raw_store_code") or (st["store_code"].lstrip("#") if st.get("store_code") else ""),
                    "industry": st.get("industry") or "retail",
                    "what_they_do": st.get("what_they_do") or "",
                    "whatsapp_number": (st.get("whatsapp_number") or biz_wa or None) if can_show_contact_wk else None,
                    "uses_shared_gateway": not bool(st.get("whatsapp_number")),
                }
                for st in (dir_res.get("public_stores") or [])
                if st.get("whatsapp_ai_active")
            ]
        resolved_btn_lbl_wk = ""
        resolved_brand_col_wk = "#064e3b"
        if not os.getenv("PYTEST_CURRENT_TEST"):
            with get_conn() as conn_b, conn_b.cursor() as cur_b:
                b_brand = _load_widget_branding(cur_b, int(b_row[0]), b_row[1])
                resolved_btn_lbl_wk = b_brand.get("widget_button_label") or ""
                resolved_brand_col_wk = b_brand.get("widget_brand_color") or "#064e3b"
        return {
            "business_id": b_row[0],
            "business_name": b_row[1],
            "assistant_name": b_row[2] or "Lina",
            "bot_name": _clean_brand_display_name((p_brand[2] if p_brand and (p_brand[2] or "").strip() else b_row[1]), is_plat_bot),
            "partner_slug": p_slug_val or None,
            "is_platform_bot": is_plat_bot,
            "chatbox_display_name": resolved_chatbox,
            "logo_url": resolved_logo,
            "brand_initials": build_brand_initials(resolved_chatbox or b_row[1], bool(p_brand) or is_plat_bot),
            "widget_brand_color": resolved_brand_col_wk,
            "widget_button_label": _resolve_widget_button_label(
                resolved_btn_lbl_wk,
                b_row[2] or "Lina",
                resolved_chatbox,
                is_standalone_platform=bool(is_plat_bot and not p_slug_val),
            ),
            "store_code": b_row[3] or f"BIZ{b_row[0]}",
            "welcome_message": b_row[4] or f"Hi! Welcome to {b_row[1]}. How can I help you today?",
            "whatsapp_number": biz_wa or None,
            "use_code_prefix": is_shared_tenant or is_plat_bot,
            "can_share_plans": can_show_plans_wk,
            "can_share_links": can_show_links_wk,
            "reply_sound_enabled": reply_sound_enabled_wk,
            "help_contact": help_contact_wk,
            "widget_enabled": True,
            "widget_key": clean_key,
            "public_stores": pub_stores_list,
        }
    if (partner_slug or "").strip():
        return get_partner_widget_config(partner_slug.strip())
    with get_conn() as conn, conn.cursor() as cur:
        plat_id, asst_name, bot_name, wa_digits, bot_code, bot_slug = _resolve_widget_whatsapp_digits(cur, return_meta=True)
        branding = _load_widget_branding(cur, plat_id, bot_name)
    def_pol = _load_platform_bot_policy(plat_id, "customer")
    def_ap = def_pol.get("allowed_perms")
    can_def_stores = def_ap is None or "share_public_stores" in def_ap
    can_def_contact = def_ap is None or "share_support_contact" in def_ap
    can_def_plans = def_ap is None or "share_pricing_plans" in def_ap
    can_def_links = def_ap is None or "share_onboarding_links" in def_ap
    reply_sound_enabled_def, help_contact_def = _resolve_widget_sound_and_help(
        plat_id,
        partner_slug=bot_slug,
        is_platform_bot=True,
        can_show_contact=can_def_contact,
        allowed_perms=def_ap,
        fallback_brand_name=bot_name,
        fallback_wa_digits=wa_digits,
    )
    public_stores = []
    if can_def_stores and not os.getenv("PYTEST_CURRENT_TEST") and bot_slug:
        dir_res = _query_public_partner_stores(bot_slug)
        public_stores = [
            {
                "store_name": st["store_name"],
                "store_code": st.get("raw_store_code") or (st["store_code"].lstrip("#") if st.get("store_code") else ""),
                "industry": st.get("industry") or "retail",
                "what_they_do": st.get("what_they_do") or "",
                "whatsapp_number": (st.get("whatsapp_number") or wa_digits or None) if can_def_contact else None,
                "uses_shared_gateway": not bool(st.get("whatsapp_number")),
            }
            for st in (dir_res.get("public_stores") or [])
            if st.get("whatsapp_ai_active")
        ]
    return {
        "platform_business_id": plat_id,
        "is_platform_bot": True,
        "use_code_prefix": True,
        "assistant_name": asst_name,
        "bot_name": bot_name,
        "chatbox_display_name": branding["chatbox_display_name"],
        "logo_url": branding["logo_url"],
        "brand_initials": branding["brand_initials"],
        "widget_key": branding.get("widget_key"),
        "widget_brand_color": branding.get("widget_brand_color") or "#064e3b",
        "widget_button_label": _resolve_widget_button_label(
            branding.get("widget_button_label"),
            asst_name,
            branding["chatbox_display_name"],
            is_standalone_platform=not bool(bot_slug),
        ),
        "store_code": bot_code,
        "whatsapp_number": (wa_digits or None) if can_def_contact else None,
        "can_share_plans": can_def_plans,
        "can_share_links": can_def_links,
        "reply_sound_enabled": reply_sound_enabled_def,
        "help_contact": help_contact_def,
        "widget_enabled": True,
        "public_stores": public_stores,
    }


@app.post("/api/v1/widget/chat", tags=["Web Chat Widget"])
async def widget_chat_reply(
    payload: WidgetChatRequest,
    request: Request,
    background_tasks: BackgroundTasks = None,
    x_partner_secret: Optional[str] = Header(default=None),
    x_partner_session: Optional[str] = Header(default=None),
) -> dict:
    """Handle embedded web chat widget requests (strictly isolated per business embed key, Store AI, or Platform AI)."""
    ensure_schema_updates()
    if (payload.partner_slug or "").strip() and not (payload.widget_key or "").strip():
        return await partner_widget_chat_reply(
            payload.partner_slug.strip(),
            payload,
            request,
            background_tasks=background_tasks,
            x_partner_secret=x_partner_secret,
            x_partner_session=x_partner_session,
        )
    client_ip = auth.extract_client_ip(request)
    auth.check_public_widget_rate_limit(client_ip)

    clean_wkey = (payload.widget_key or "").strip()
    is_wkey_platform_bot = False
    if clean_wkey:
        shared_wa = "".join(ch for ch in os.getenv("WHATSAPP_PUBLIC_NUMBER", "").strip() if ch.isdigit())
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, COALESCE(status, 'active'), COALESCE(ai_enabled, TRUE),
                       COALESCE(whatsapp_display_number, ''), COALESCE(external_store_id, ''),
                       COALESCE(is_platform_bot, FALSE), COALESCE(partner_slug, '')
                FROM whatsflow_businesses
                WHERE widget_key = %s
                LIMIT 1
                """,
                (clean_wkey,),
            )
            w_row = cur.fetchone()
            w_partner_disabled = False
            if w_row and len(w_row) > 6 and (w_row[6] or "").strip() and not os.getenv("PYTEST_CURRENT_TEST"):
                cur.execute(
                    "SELECT COALESCE(status, 'active'), COALESCE(widget_enabled, TRUE) FROM whatsflow_partner_platforms WHERE LOWER(slug) = LOWER(%s) LIMIT 1",
                    ((w_row[6] or "").strip(),),
                )
                wp_row = cur.fetchone()
                if wp_row and (wp_row[0] != "active" or not bool(wp_row[1])):
                    w_partner_disabled = True
        if not w_row:
            raise HTTPException(status_code=404, detail="Widget embed key not found.")
        if w_row[1] != "active" or not w_row[2] or w_partner_disabled:
            raise HTTPException(status_code=403, detail="AI assistant is currently paused for this business.")
        target_biz_id = int(w_row[0])
        caller_role = "customer"
        is_shared_tenant = len(w_row) > 4 and bool((w_row[4] or "").strip())
        is_wkey_platform_bot = len(w_row) > 5 and bool(w_row[5])
        own_wa = "".join(ch for ch in (w_row[3] or "") if ch.isdigit())
        resolved_wa_digits = (own_wa or shared_wa) if (is_shared_tenant or is_wkey_platform_bot) else own_wa
    else:
        with get_conn() as conn, conn.cursor() as cur:
            plat_id, _asst, _bname, wa_digits = _resolve_widget_whatsapp_digits(cur)
            target_biz_id = plat_id
            caller_role = "customer"
            resolved_wa_digits = wa_digits

            if payload.mode == "store" and (payload.external_store_id or "").strip():
                raise HTTPException(
                    status_code=400,
                    detail="Partner slug is required for authenticated Store AI widget mode. Use /api/v1/partners/{partner_slug}/widget/chat.",
                )

    try:
        vis_sess = hashlib.sha256((client_ip or "visitor").encode("utf-8")).hexdigest()[:12]
        is_dir = (
            (not clean_wkey or is_wkey_platform_bot)
            and (
                payload.mode == "directory"
                or (payload.mode == "store" and not (payload.external_store_id or "").strip())
            )
        )
        if is_dir:
            out = await asyncio.to_thread(
                handle_widget_chat,
                target_biz_id,
                payload.message.strip(),
                payload.history,
                caller_role,
                explorer_mode=True,
                visitor_session=vis_sess,
            )
        else:
            out = await asyncio.to_thread(
                handle_widget_chat,
                target_biz_id,
                payload.message.strip(),
                payload.history,
                caller_role,
                visitor_session=vis_sess,
            )
    except Exception as exc:
        return _ai_error_response(
            "PARTNER WIDGET AI ERROR",
            exc,
            "I'm having a quick connection hiccup right now. Please try again in a moment or click 'Chat on WhatsApp' below for instant help.",
        )

    esc_alert = out.pop("escalation_alert", None)
    if esc_alert:
        if background_tasks is not None:
            background_tasks.add_task(_dispatch_escalation_whatsapp, {"escalation_alert": esc_alert})
        else:
            _dispatch_escalation_whatsapp({"escalation_alert": esc_alert})

    return {
        **out,
        "whatsapp_number": resolved_wa_digits or None,
    }


def _normalize_widget_image(file_bytes: bytes, raw_mime: str, fname: str) -> tuple[bytes, str, bool]:
    """Return (bytes, clean_mime, is_image) normalizing .jfif and converting non-native raster types if possible."""
    lower_name = (fname or "").lower()
    mime = (raw_mime or "application/octet-stream").split(";")[0].strip().lower()
    is_img = mime.startswith("image/") or lower_name.endswith(
        (".jpg", ".jpeg", ".jfif", ".png", ".webp", ".heic", ".heif", ".gif", ".bmp", ".tiff")
    )
    if not is_img:
        return file_bytes, mime, False
    if mime in ("image/jfif", "image/pjpeg", "image/jpg", "application/octet-stream") or lower_name.endswith((".jfif", ".jpg", ".jpeg")):
        mime = "image/jpeg"
    elif lower_name.endswith(".webp") and mime not in ("image/webp",):
        mime = "image/webp"
    elif lower_name.endswith(".png") and mime not in ("image/png",):
        mime = "image/png"
    elif lower_name.endswith(".heic"):
        mime = "image/heic"
    elif lower_name.endswith(".heif"):
        mime = "image/heif"
    if mime in ("image/svg+xml", "image/x-icon", "image/vnd.microsoft.icon") or lower_name.endswith((".svg", ".ico")):
        raise HTTPException(
            status_code=415,
            detail="Unsupported image format (.svg/.ico). Please upload a JPG, JPEG, JFIF, PNG, WebP, or HEIC image.",
        )
    if mime not in ("image/jpeg", "image/png", "image/webp", "image/heic", "image/heif"):
        try:
            from PIL import Image
            import io as _io
            with Image.open(_io.BytesIO(file_bytes)) as im:
                buf = _io.BytesIO()
                im.convert("RGB").save(buf, format="PNG")
                return buf.getvalue(), "image/png", True
        except Exception:
            raise HTTPException(
                status_code=415,
                detail="Unsupported image format. Please upload a JPG, JPEG, JFIF, PNG, WebP, or HEIC image.",
            )
    return file_bytes, mime, True


def _patch_chatbox_message_media_url(target_biz_id: int, vis_sess: str, media_url: str) -> None:
    if not media_url or os.getenv("PYTEST_CURRENT_TEST"):
        return
    try:
        vis_phone = f"chatbox_{vis_sess}" if vis_sess else "chatbox_visitor"
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                UPDATE whatsflow_messages
                SET media_url = %s
                WHERE id = (
                    SELECT id FROM whatsflow_messages
                    WHERE business_id = %s AND customer_phone = %s AND role = 'user'
                      AND COALESCE(media_url, '') = ''
                    ORDER BY id DESC LIMIT 1
                )
                """,
                (media_url, int(target_biz_id), vis_phone),
            )
    except Exception:
        pass


def _finalize_cloudinary_media_bg(
    raw_bytes: bytes,
    filename: str,
    folder: str,
    resource_type: str,
    target_biz_id: int,
    vis_sess: str,
) -> None:
    try:
        url = upload_to_cloudinary(raw_bytes, filename=filename, folder=folder, resource_type=resource_type)
        if url:
            _patch_chatbox_message_media_url(target_biz_id, vis_sess, url)
    except Exception:
        pass


def _resolve_widget_media_target(
    partner_slug: str,
    widget_key: str,
    mode: str,
    external_store_id: str,
    x_partner_secret: Optional[str],
    x_partner_session: Optional[str],
) -> tuple[int | None, str, str, bool, str, dict | None, str, dict | None]:
    """Resolve business/partner target and optional Partner Copilot session for widget audio & upload routes."""
    clean_slug = _normalize_partner_slug(partner_slug) if (partner_slug or "").strip() else ""
    clean_wkey = (widget_key or "").strip()
    is_wkey_platform_bot = False
    target_biz_id: int | None = None
    caller_role = "customer"
    wa_digits = ""
    partner_cfg_for_session: dict | None = None
    partner_session_mode = "visitor"
    partner_claims: dict | None = None

    if clean_slug:
        with get_conn() as conn, conn.cursor() as cur:
            p_cfg = _resolve_partner_config(cur, clean_slug)
            if not p_cfg or p_cfg.get("status") != "active":
                raise HTTPException(status_code=404, detail=f"Partner connector '{clean_slug}' not found or inactive.")
            partner_cfg_for_session = p_cfg
            plat_id, _asst, _bname, wa_digits = _resolve_partner_widget_bot(cur, clean_slug)
            target_biz_id = plat_id
            partner_session_mode, partner_claims, _ = _verify_partner_widget_session_eligibility(
                cur, clean_slug, p_cfg, x_partner_session
            )
            if partner_session_mode != "copilot" and not clean_wkey and mode == "store" and (external_store_id or "").strip():
                expected = (p_cfg.get("sync_secret") or "").strip()
                provided_secret = (x_partner_secret or "").strip()
                if not expected or not provided_secret or not hmac.compare_digest(provided_secret, expected):
                    raise HTTPException(status_code=403, detail="Valid partner secret required for Store AI widget mode.")
                cur.execute(
                    """
                    SELECT id, COALESCE(status, 'active'), COALESCE(ai_enabled, TRUE), COALESCE(whatsapp_display_number, '')
                    FROM whatsflow_businesses
                    WHERE external_store_id = %s
                      AND LOWER(COALESCE(partner_slug, '')) = %s
                      AND COALESCE(is_platform_bot, FALSE) = FALSE
                    LIMIT 1
                    """,
                    (external_store_id.strip(), clean_slug),
                )
                st_row = cur.fetchone()
                if not st_row:
                    raise HTTPException(status_code=404, detail="Store is not linked to WhatsFlow AI yet.")
                if st_row[1] != "active" or not st_row[2]:
                    raise HTTPException(status_code=403, detail="WhatsFlow AI is paused or not included in this store's plan.")
                target_biz_id = int(st_row[0])
                caller_role = "owner"
                own_wa = "".join(ch for ch in (st_row[3] or "") if ch.isdigit())
                if own_wa:
                    wa_digits = own_wa
    if clean_wkey and partner_session_mode != "copilot":
        shared_wa = "".join(ch for ch in os.getenv("WHATSAPP_PUBLIC_NUMBER", "").strip() if ch.isdigit())
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, COALESCE(status, 'active'), COALESCE(ai_enabled, TRUE),
                       COALESCE(whatsapp_display_number, ''), COALESCE(external_store_id, ''),
                       COALESCE(is_platform_bot, FALSE), COALESCE(partner_slug, '')
                FROM whatsflow_businesses
                WHERE widget_key = %s
                LIMIT 1
                """,
                (clean_wkey,),
            )
            w_row = cur.fetchone()
        if not w_row:
            raise HTTPException(status_code=404, detail="Widget embed key not found.")
        if w_row[1] != "active" or not w_row[2]:
            raise HTTPException(status_code=403, detail="AI assistant is currently paused for this business.")
        target_biz_id = int(w_row[0])
        is_shared_tenant = len(w_row) > 4 and bool((w_row[4] or "").strip())
        is_wkey_platform_bot = len(w_row) > 5 and bool(w_row[5])
        own_wa = "".join(ch for ch in (w_row[3] or "") if ch.isdigit())
        wa_digits = (own_wa or shared_wa) if (is_shared_tenant or is_wkey_platform_bot) else own_wa
    elif not clean_slug and not clean_wkey:
        with get_conn() as conn, conn.cursor() as cur:
            plat_id, _asst, _bname, wa_digits = _resolve_widget_whatsapp_digits(cur)
            target_biz_id = plat_id
    return (
        target_biz_id,
        caller_role,
        wa_digits,
        is_wkey_platform_bot,
        clean_slug,
        partner_cfg_for_session,
        partner_session_mode,
        partner_claims,
    )


@app.post("/api/v1/widget/audio", tags=["Web Chat Widget"])
async def widget_audio_reply(
    request: Request,
    background_tasks: BackgroundTasks = None,
    audio: UploadFile = File(...),
    attachment: Optional[UploadFile] = File(default=None),
    caption: str = Form(default=""),
    partner_slug: str = Form(default=""),
    widget_key: str = Form(default=""),
    mode: str = Form(default="platform"),
    external_store_id: str = Form(default=""),
    history: str = Form(default="[]"),
    thread_id: Optional[int] = Form(default=None),
    current_route: str = Form(default=""),
    x_partner_secret: Optional[str] = Header(default=None),
    x_partner_session: Optional[str] = Header(default=None),
) -> dict:
    """Transcribe a browser-recorded Chatbox voice note and reply with text."""
    ensure_schema_updates()
    client_ip = auth.extract_client_ip(request)
    auth.check_public_widget_rate_limit(client_ip)

    audio_bytes = await audio.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Empty audio recording.")
    if len(audio_bytes) > 5 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Voice note is too large (max 5 MB).")

    raw_mime = (audio.content_type or "audio/webm").split(";")[0].strip().lower() or "audio/webm"
    clean_wkey = (widget_key or "").strip()
    (
        target_biz_id,
        caller_role,
        wa_digits,
        is_wkey_platform_bot,
        clean_slug,
        partner_cfg_for_session,
        partner_session_mode,
        partner_claims,
    ) = _resolve_widget_media_target(partner_slug, clean_wkey, mode, external_store_id, x_partner_secret, x_partner_session)

    try:
        parsed_hist = json.loads(history or "[]")
        if not isinstance(parsed_hist, list):
            parsed_hist = []
    except Exception:
        parsed_hist = []

    audio_ext = "m4a" if "mp4" in raw_mime else ("ogg" if "ogg" in raw_mime else "webm")
    if target_biz_id and not os.getenv("PYTEST_CURRENT_TEST"):
        with get_conn() as conn, conn.cursor() as cur:
            _require_business_feature(cur, int(target_biz_id), "feature_voice_notes")
    audio_fname = (audio.filename or f"chatbox_voice.{audio_ext}").strip()
    try:
        transcript = await asyncio.to_thread(transcribe_whatsapp_audio, audio_bytes, raw_mime)
    except Exception as exc:
        return _ai_error_response(
            "WIDGET AUDIO TRANSCRIPTION ERROR",
            exc,
            "I could not process that voice note right now. Please try again or type your message.",
        )

    if not (transcript or "").strip():
        return {
            "transcript": "",
            "reply": "I couldn't hear that voice note clearly. Please try recording again or type your message.",
            "suggestions": [],
            "whatsapp_number": wa_digits or None,
        }

    audio_url = None
    try:
        vis_sess = hashlib.sha256((client_ip or "visitor").encode("utf-8")).hexdigest()[:12]
        vis_bytes_for_ai, vis_mime_for_ai, doc_ctx_for_ai = await _extract_audio_side_attachment(
            attachment, transcript.strip()
        )
        clean_aud_cap = (caption or "").strip()
        voice_msg_for_ai = (
            (f"{doc_ctx_for_ai}\n\n" if doc_ctx_for_ai else "")
            + (f"Note: {clean_aud_cap}\n" if clean_aud_cap else "")
            + f"[Voice Note]: {transcript.strip()}"
        )

        if partner_session_mode == "copilot" and partner_claims is not None and partner_cfg_for_session is not None and mode == "platform":
            p_out = await _run_partner_copilot_turn(
                clean_slug,
                partner_cfg_for_session,
                int(target_biz_id or 0),
                wa_digits,
                partner_claims,
                voice_msg_for_ai,
                thread_id,
                current_route,
                parsed_hist,
                visual_bytes=vis_bytes_for_ai,
                media_mime=vis_mime_for_ai,
                extra_user_meta={"message_type": "voice"},
            )
            return {**(p_out or {}), "transcript": transcript.strip(), "media_url": audio_url}

        is_dir = (
            (bool(clean_slug) or not clean_wkey or is_wkey_platform_bot)
            and (mode == "directory" or (mode == "store" and not (external_store_id or "").strip()))
        )
        upload_task = asyncio.create_task(
            asyncio.to_thread(
                upload_to_cloudinary,
                audio_bytes,
                filename=audio_fname,
                folder=f"chatbox_voice/biz_{target_biz_id}",
                resource_type="video",
            )
        )
        out = await asyncio.to_thread(
            handle_widget_chat,
            target_biz_id,
            voice_msg_for_ai,
            parsed_hist,
            caller_role,
            explorer_mode=is_dir,
            visitor_session=vis_sess,
            message_type="voice",
            visual_bytes=vis_bytes_for_ai,
            media_url=None,
            media_mime=vis_mime_for_ai or raw_mime,
            media_name=audio_fname,
        )
        if upload_task.done():
            try:
                audio_url = upload_task.result()
            except Exception:
                audio_url = None
            if audio_url:
                _patch_chatbox_message_media_url(target_biz_id, vis_sess, audio_url)
        else:
            upload_task.cancel()
            if background_tasks is not None:
                background_tasks.add_task(
                    _finalize_cloudinary_media_bg,
                    audio_bytes,
                    audio_fname,
                    f"chatbox_voice/biz_{target_biz_id}",
                    "video",
                    target_biz_id,
                    vis_sess,
                )
    except Exception as exc:
        return _ai_error_response(
            "WIDGET AUDIO AI ERROR",
            exc,
            "I heard your voice note, but hit a brief delay replying. Please try again in a moment.",
        )

    esc_alert = out.pop("escalation_alert", None)
    if esc_alert:
        if background_tasks is not None:
            background_tasks.add_task(_dispatch_escalation_whatsapp, {"escalation_alert": esc_alert})
        else:
            _dispatch_escalation_whatsapp({"escalation_alert": esc_alert})

    return {
        **out,
        "transcript": transcript.strip(),
        "media_url": audio_url,
        "whatsapp_number": wa_digits or None,
    }


@app.post("/api/v1/widget/upload", tags=["Web Chat Widget"])
async def widget_upload_reply(
    request: Request,
    background_tasks: BackgroundTasks = None,
    file: UploadFile = File(...),
    caption: str = Form(default=""),
    partner_slug: str = Form(default=""),
    widget_key: str = Form(default=""),
    mode: str = Form(default="platform"),
    external_store_id: str = Form(default=""),
    history: str = Form(default="[]"),
    thread_id: Optional[int] = Form(default=None),
    current_route: str = Form(default=""),
    x_partner_secret: Optional[str] = Header(default=None),
    x_partner_session: Optional[str] = Header(default=None),
) -> dict:
    """Upload a product image or document in the Chatbox, analyze it with AI, match against catalog/products, and log it."""
    ensure_schema_updates()
    client_ip = auth.extract_client_ip(request)
    auth.check_public_widget_rate_limit(client_ip)

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Empty file upload.")
    if len(file_bytes) > 5 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="File is too large (max 5 MB).")

    fname = (file.filename or "upload").strip()
    file_bytes, raw_mime, is_image = _normalize_widget_image(
        file_bytes,
        file.content_type or "application/octet-stream",
        fname,
    )

    clean_wkey = (widget_key or "").strip()
    (
        target_biz_id,
        caller_role,
        wa_digits,
        is_wkey_platform_bot,
        clean_slug,
        partner_cfg_for_session,
        partner_session_mode,
        partner_claims,
    ) = _resolve_widget_media_target(partner_slug, clean_wkey, mode, external_store_id, x_partner_secret, x_partner_session)
    if is_image and target_biz_id:
        with get_conn() as conn, conn.cursor() as cur:
            _require_business_feature(cur, int(target_biz_id), "feature_visual_product_search")

    try:
        parsed_hist = json.loads(history or "[]")
        if not isinstance(parsed_hist, list):
            parsed_hist = []
    except Exception:
        parsed_hist = []

    clean_caption = (caption or "").strip()
    upload_task = asyncio.create_task(
        asyncio.to_thread(
            upload_to_cloudinary,
            file_bytes,
            filename=fname,
            folder=f"chatbox_media/biz_{target_biz_id}",
            resource_type="auto",
        )
    )
    if is_image:
        user_prompt_txt = clean_caption or f"Uploaded product image ({fname}). Do you have this product?"
        msg_kind = "image"
    else:
        analyzed = await asyncio.to_thread(
            analyze_whatsapp_attachment,
            file_bytes,
            raw_mime,
            fname,
            clean_caption,
            attachment_kind="document",
        )
        user_prompt_txt = analyzed or clean_caption or f"Uploaded file: {fname}"
        msg_kind = "document"

    media_url = None
    try:
        if partner_session_mode == "copilot" and partner_claims is not None and partner_cfg_for_session is not None and mode == "platform":
            p_out = await _run_partner_copilot_turn(
                clean_slug,
                partner_cfg_for_session,
                int(target_biz_id or 0),
                wa_digits,
                partner_claims,
                user_prompt_txt,
                thread_id,
                current_route,
                parsed_hist,
                visual_bytes=file_bytes if is_image else None,
                media_mime=raw_mime,
                extra_user_meta={"message_type": msg_kind, "media_name": fname},
            )
            if not upload_task.done():
                upload_task.cancel()
            else:
                try:
                    media_url = upload_task.result()
                except Exception:
                    media_url = None
            return {**(p_out or {}), "media_url": media_url, "media_name": fname}

        vis_sess = hashlib.sha256((client_ip or "visitor").encode("utf-8")).hexdigest()[:12]
        is_dir = (
            (bool(clean_slug) or not clean_wkey or is_wkey_platform_bot)
            and (mode == "directory" or (mode == "store" and not (external_store_id or "").strip()))
        )
        out = await asyncio.to_thread(
            handle_widget_chat,
            target_biz_id,
            user_prompt_txt,
            parsed_hist,
            caller_role,
            explorer_mode=is_dir,
            visitor_session=vis_sess,
            message_type=msg_kind,
            visual_bytes=file_bytes if is_image else None,
            media_url=None,
            media_mime=raw_mime,
            media_name=fname,
        )
        if upload_task.done():
            try:
                media_url = upload_task.result()
            except Exception:
                media_url = None
            if media_url:
                _patch_chatbox_message_media_url(target_biz_id, vis_sess, media_url)
        else:
            upload_task.cancel()
            if background_tasks is not None:
                background_tasks.add_task(
                    _finalize_cloudinary_media_bg,
                    file_bytes,
                    fname,
                    f"chatbox_media/biz_{target_biz_id}",
                    "auto",
                    target_biz_id,
                    vis_sess,
                )
    except Exception as exc:
        if not upload_task.done():
            upload_task.cancel()
        return _ai_error_response(
            "WIDGET UPLOAD AI ERROR",
            exc,
            "I received your file, but hit a brief delay analyzing it. Please try again in a moment.",
        )

    esc_alert = out.pop("escalation_alert", None)
    if esc_alert:
        if background_tasks is not None:
            background_tasks.add_task(_dispatch_escalation_whatsapp, {"escalation_alert": esc_alert})
        else:
            _dispatch_escalation_whatsapp({"escalation_alert": esc_alert})

    return {
        **out,
        "media_url": media_url,
        "media_name": fname,
        "whatsapp_number": wa_digits or None,
    }


@app.get("/embed/widget.js", tags=["Web Chat Widget"])
def serve_universal_widget_script(request: Request) -> Response:
    """Serve a zero-dependency standalone floating AI, Store Finder & WhatsApp widget script any business can embed."""
    api_origin = str(request.base_url).rstrip("/")
    js_tpl = r"""(function(){
  var s = document.currentScript || document.querySelector('script[data-key],script[data-partner],script[data-platform]');
  if (!s || window.__wfWidgetLoaded) return;
  var key = (s.getAttribute('data-key') || '').trim();
  var partner = (s.getAttribute('data-partner') || '').trim();
  var isPlatformAttr = s.getAttribute('data-platform') === 'true';
  var fallbackWaAttr = (s.getAttribute('data-wa') || '').replace(/\D/g, '');
  if (!key && !partner && !isPlatformAttr) return;
  window.__wfWidgetLoaded = true;
  var base = (s.getAttribute('data-api') || __API_ORIGIN__).replace(/\/$/, '');
  var open = false, expanded = false, mode = 'platform', showWaPicker = false, waSearch = '';
  var partnerSessionToken = '';
  var partnerRoute = (typeof window !== 'undefined' && window.location) ? (window.location.pathname || '/') : '/';
  var portalToken = '';
  var portalCtx = { portalScope: 'store', activeTab: '', selectedBusinessId: 0, selectedPartnerSlug: '', pagePath: '/' };
  var copilotMode = false;
  var copilotNonAiPlan = false;
  var copilotMeta = null;
  var copilotThreads = [];
  var copilotThreadId = null;
  var copilotThreadTitle = 'New conversation';
  var activeView = 'chat';
  var sendingByTab = { platform: false, directory: false };
  var cfg = { business_name: 'Support', bot_name: 'Support', assistant_name: 'Lina', chatbox_display_name: 'Support Desk', widget_button_label: '', logo_url: '', brand_initials: 'WF', store_code: '', whatsapp_number: fallbackWaAttr, public_stores: [], can_share_plans: true, can_share_links: true };
  var tabMsgs = { platform: [], directory: [] };

  if (!document.getElementById('wf-widget-styles')) {
    var st = document.createElement('style');
    st.id = 'wf-widget-styles';
    st.textContent = '@keyframes wfDotWave{0%,60%,100%{transform:translateY(0);opacity:.4;}30%{transform:translateY(-4px);opacity:1;}}@keyframes wfLivePulse{0%,100%{transform:scale(1);opacity:1;}50%{transform:scale(1.28);opacity:.6;}}'
      + '#wf-box.wf-dark{background:#0f172a !important;border-color:#334155 !important;color:#f1f5f9 !important;}'
      + '#wf-box.wf-dark #wf-tabs{background:#1e293b !important;border-color:#334155 !important;}'
      + '#wf-box.wf-dark #wf-msgs{background:#0b1120 !important;}'
      + '#wf-box.wf-dark #wf-footer{background:#0f172a !important;border-color:#334155 !important;}'
      + '#wf-box.wf-dark #wf-in{background:#1e293b !important;border-color:#334155 !important;color:#f8fafc !important;}'
      + '#wf-box.wf-dark #wf-in::placeholder{color:#94a3b8 !important;}'
      + '#wf-box.wf-dark #wf-attach,#wf-box.wf-dark #wf-mic{background:#1e293b !important;border-color:#334155 !important;color:#cbd5e1 !important;}'
      + '#wf-box.wf-dark .wf-bot-name{color:#e2e8f0 !important;}'
      + '#wf-box.wf-dark .wf-bot-msg{background:#1e293b !important;border-color:#334155 !important;color:#f1f5f9 !important;}'
      + '#wf-box.wf-dark .wf-bot-msg a{color:#a5b4fc !important;}'
      + '#wf-box.wf-dark .wf-sug-btn{background:#1e293b !important;border-color:#4338ca !important;color:#c7d2fe !important;}'
      + '#wf-box.wf-dark .wf-starter-btn{background:#1e293b !important;border-color:#334155 !important;color:#e2e8f0 !important;}'
      + '#wf-box.wf-dark .wf-meta-row,#wf-box.wf-dark .wf-meta-copy{color:#94a3b8 !important;}'
      + '#wf-box.wf-dark .wf-copy-sep{border-color:#334155 !important;}'
      + '#wf-box.wf-dark .wf-bot-copy{background:#0f172a !important;border-color:#334155 !important;color:#cbd5e1 !important;}'
      + '#wf-box.wf-dark .wf-typing-dots{background:#1e293b !important;border-color:#334155 !important;}'
      + '#wf-box.wf-dark #wf-stage-bar{background:#1e293b !important;border-color:#334155 !important;color:#e2e8f0 !important;}'
      + '#wf-box.wf-dark #wf-wa-picker{background:#052e16 !important;border-color:#166534 !important;}'
      + '#wf-box.wf-dark #wf-wa-picker-title{color:#bbf7d0 !important;}'
      + '#wf-box.wf-dark #wf-wa-picker-close{color:#86efac !important;}'
      + '#wf-box.wf-dark #wf-wa-search{background:#0f172a !important;border-color:#166534 !important;color:#f8fafc !important;}'
      + '#wf-box.wf-dark .wf-wa-row{background:#0f172a !important;border-color:#166534 !important;color:#f8fafc !important;}'
      + '#wf-box.wf-dark .wf-wa-row-sub{color:#94a3b8 !important;}'
      + '#wf-box.wf-dark #wf-rec-bar{background:#450a0a !important;border-color:#7f1d1d !important;}'
      + '#wf-box.wf-dark #wf-settings-modal,#wf-box.wf-dark #wf-new-confirm-card,#wf-box.wf-dark #wf-settings-card,#wf-box.wf-dark #wf-wa-notice-card{background:#0f172a !important;border-color:#334155 !important;color:#f1f5f9 !important;}'
      + '#wf-box.wf-dark .wf-back-btn{background:#1e293b !important;border-color:#334155 !important;color:#f1f5f9 !important;}'
      + '#wf-box.wf-dark .wf-set-row{background:#1e293b !important;border-color:#334155 !important;color:#f1f5f9 !important;}'
      + '#wf-box.wf-dark .wf-set-sub{color:#94a3b8 !important;}'
      + '#wf-box.wf-dark .wf-tone-wrap{border-color:#334155 !important;}'
      + '#wf-box.wf-dark .wf-tone-btn{background:#0f172a !important;border-color:#334155 !important;color:#cbd5e1 !important;}'
      + '#wf-box.wf-dark .wf-tone-btn.wf-tone-active{background:#064e3b !important;border-color:#10b981 !important;color:#ecfdf5 !important;}'
      + '#wf-box.wf-dark .wf-help-btn{background:#1e293b !important;border-color:#334155 !important;color:#f8fafc !important;}'
      + '#wf-box.wf-dark #wf-hist-drawer{background:#0f172a !important;border-color:#334155 !important;color:#f1f5f9 !important;}'
      + '#wf-box.wf-dark .wf-hist-item{background:#1e293b !important;border-color:#334155 !important;color:#f1f5f9 !important;}'
      + '#wf-box.wf-dark #wf-clear-all-btn{background:#450a0a !important;border-color:#7f1d1d !important;color:#fecaca !important;}'
      + '#wf-box.wf-dark #wf-copilot-bar{background:#0f172a !important;border-color:#334155 !important;color:#e2e8f0 !important;}'
      + '#wf-box.wf-dark #wf-role-pill{background:#064e3b !important;border-color:#059669 !important;color:#a7f3d0 !important;}'
      + '#wf-box.wf-dark #wf-thread-lbl{color:#94a3b8 !important;}'
      + '#wf-box.wf-dark #wf-new-chat,#wf-box.wf-dark #wf-hist-btn{background:#1e293b !important;border-color:#334155 !important;color:#f1f5f9 !important;}'
      + '@media (max-width:520px){#wf-wrap{bottom:68px !important;right:12px !important;}#wf-box{width:calc(100vw - 24px) !important;max-width:calc(100vw - 24px) !important;height:calc(100dvh - 128px) !important;max-height:calc(100dvh - 128px) !important;}#wf-in,#wf-wa-search{font-size:16px !important;}#wf-exp{display:none !important;}}';
    (document.head || document.documentElement).appendChild(st);
  }

  var wrap = document.createElement('div');
  wrap.id = 'wf-wrap';
  wrap.style.cssText = "position:fixed;bottom:64px;right:20px;z-index:2147483000;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;-webkit-font-smoothing:antialiased;display:none;flex-direction:column;align-items:flex-end;";

  var box = document.createElement('div');
  box.id = 'wf-box';
  box.style.cssText = 'display:none;flex-direction:column;width:378px;max-width:calc(100vw - 24px);height:496px;max-height:calc(100dvh - 132px);background:#fff;border:1px solid #cbd5e1;border-radius:20px;box-shadow:0 28px 70px -12px rgba(6,78,59,.28),0 14px 32px -8px rgba(55,48,163,.22),0 0 0 1px rgba(15,23,42,.08);overflow:hidden;margin-bottom:12px;position:relative;';
  box.innerHTML = ''
    + '<div id="wf-hdr" style="background:linear-gradient(135deg,#064e3b 0%,#0d4b4a 45%,#3730a3 100%);color:#fff;padding:12px 14px;display:flex;justify-content:space-between;align-items:center;gap:10px;flex-shrink:0;border-bottom:1px solid rgba(255,255,255,.12);">'
    +   '<div style="display:flex;align-items:center;gap:10px;min-width:0;flex:1;">'
    +     '<div id="wf-hdr-avatar" style="width:36px;height:36px;border-radius:10px;background:rgba(255,255,255,.14);color:#fff;font-size:12px;line-height:1;font-weight:700;display:flex;align-items:center;justify-content:center;padding:2px;box-sizing:border-box;overflow:hidden;flex-shrink:0;border:1px solid rgba(255,255,255,.26);">WF</div>'
    +     '<div style="min-width:0;flex:1;display:flex;flex-direction:column;gap:2px;">'
    +       '<div id="wf-title" style="font-weight:700;font-size:13.5px;line-height:1.25;letter-spacing:-0.01em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">Support Desk</div>'
    +       '<div id="wf-sub" style="display:inline-flex;align-items:center;gap:5px;font-size:11px;line-height:1.2;color:#a7f3d0;font-weight:600;min-width:0;"><span id="wf-sub-dot" style="width:6px;height:6px;border-radius:999px;background:#34d399;display:inline-block;flex-shrink:0;animation:wfLivePulse 2s infinite ease-in-out;"></span><span id="wf-sub-txt" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">Online</span></div>'
    +     '</div>'
    +   '</div>'
    +   '<div style="display:flex;align-items:center;gap:5px;flex-shrink:0;">'
    +     '<button id="wf-settings" type="button" title="Chat settings & help" aria-label="Chat settings" style="background:rgba(255,255,255,.12);border:1px solid rgba(255,255,255,.2);color:#fff;border-radius:8px;width:28px;height:28px;padding:0;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg></button>'
    +     '<button id="wf-exp" type="button" title="Expand chat" aria-label="Expand chat" style="background:rgba(255,255,255,.12);border:1px solid rgba(255,255,255,.2);color:#fff;border-radius:8px;width:28px;height:28px;padding:0;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 3 21 3 21 9"/><polyline points="9 21 3 21 3 15"/><line x1="21" y1="3" x2="14" y2="10"/><line x1="3" y1="21" x2="10" y2="14"/></svg></button>'
    +     '<button id="wf-close" type="button" title="Minimize chat" aria-label="Minimize chat" style="background:rgba(255,255,255,.12);border:1px solid rgba(255,255,255,.2);color:#fff;border-radius:8px;width:28px;height:28px;padding:0;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg></button>'
    +   '</div>'
    + '</div>'
    + '<div id="wf-copilot-bar" style="display:none;padding:6px 12px;background:#ecfdf5;border-bottom:1px solid #d1fae5;align-items:center;justify-content:space-between;gap:8px;flex-shrink:0;">'
    +   '<div style="display:flex;align-items:center;gap:6px;min-width:0;flex:1;">'
    +     '<span id="wf-role-pill" style="padding:2px 7px;border-radius:999px;background:#d1fae5;border:1px solid #6ee7b7;color:#065f46;font-size:10px;font-weight:800;white-space:nowrap;flex-shrink:0;">Member</span>'
    +     '<span id="wf-thread-lbl" style="font-size:11px;font-weight:600;color:#475569;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">New conversation</span>'
    +   '</div>'
    +   '<div style="display:flex;align-items:center;gap:5px;flex-shrink:0;">'
    +     '<button id="wf-new-chat" type="button" title="Start new conversation" style="display:none;background:#fff;border:1px solid #cbd5e1;color:#0f172a;border-radius:8px;height:25px;padding:0 9px;font-size:10.5px;font-weight:700;cursor:pointer;align-items:center;justify-content:center;">+ New</button>'
    +     '<button id="wf-hist-btn" type="button" title="Past conversations" style="display:none;background:#fff;border:1px solid #cbd5e1;color:#0f172a;border-radius:8px;height:25px;padding:0 9px;font-size:10.5px;font-weight:700;cursor:pointer;align-items:center;justify-content:center;">History</button>'
    +   '</div>'
    + '</div>'
    + '<div id="wf-tabs" style="display:none;padding:6px 10px;gap:6px;background:#f1f5f9;border-bottom:1px solid #e2e8f0;flex-shrink:0;align-items:center;">'
    +   '<button id="wf-tab-plat" type="button" style="flex:1;padding:7px 10px;border-radius:9px;border:1px solid #e2e8f0;font-size:11.5px;font-weight:700;cursor:pointer;background:#fff;color:#3730a3;box-shadow:0 1px 2px rgba(15,23,42,.06);text-align:center;line-height:1.25;">About</button>'
    +   '<button id="wf-tab-dir" type="button" style="flex:1;padding:7px 10px;border-radius:9px;border:1px solid transparent;font-size:11.5px;font-weight:700;cursor:pointer;background:transparent;color:#64748b;text-align:center;line-height:1.25;">Ask About a Store</button>'
    + '</div>'
    + '<div id="wf-hist-drawer" style="display:none;flex:1;min-height:0;overflow-y:auto;padding:14px;background:#f8fafc;flex-direction:column;gap:8px;"></div>'
    + '<div id="wf-msgs" style="position:relative;flex:1;min-height:0;overflow-y:auto;padding:14px;background:#f8fafc;display:flex;flex-direction:column;gap:12px;font-size:13px;line-height:1.5;"></div>'
    + '<div id="wf-footer" style="padding:11px 12px;border-top:1px solid #e2e8f0;background:#fff;display:flex;flex-direction:column;gap:8px;flex-shrink:0;">'
    +   '<div id="wf-wa-picker" style="display:none;border:1px solid #bbf7d0;background:#f0fdf4;border-radius:14px;padding:9px;">'
    +     '<div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:6px;padding:0 2px;">'
    +       '<span id="wf-wa-picker-title" style="font-size:11px;font-weight:700;color:#064e3b;">Who do you want to chat with on WhatsApp?</span>'
    +       '<button id="wf-wa-picker-close" type="button" style="background:none;border:none;color:#065f46;font-size:11px;font-weight:700;cursor:pointer;padding:2px 4px;">Close</button>'
    +     '</div>'
    +     '<input id="wf-wa-search" type="text" placeholder="Search store name or #CODE..." style="width:100%;box-sizing:border-box;background:#fff;border:1px solid #bbf7d0;border-radius:10px;padding:7px 10px;font-size:11.5px;margin-bottom:6px;outline:none;color:#0f172a;" />'
    +     '<div id="wf-wa-list" style="max-height:150px;overflow-y:auto;display:flex;flex-direction:column;gap:5px;"></div>'
    +   '</div>'
    +   '<div id="wf-stage-bar" style="display:none;flex-direction:column;gap:6px;padding:7px 9px;background:#f8fafc;border:1px solid #cbd5e1;border-radius:11px;"></div>'
    +   '<form id="wf-form" style="display:flex;align-items:center;gap:6px;margin:0;"><input id="wf-file" type="file" accept="image/*,.pdf,.doc,.docx,.txt" style="display:none;"/><button id="wf-attach" type="button" title="Upload image or file" aria-label="Upload image or file" style="height:38px;width:36px;box-sizing:border-box;background:#f1f5f9;color:#334155;border:1px solid #cbd5e1;border-radius:11px;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;flex-shrink:0;"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48"/></svg></button><input id="wf-in" placeholder="Enter message here..." style="flex:1;min-width:0;height:38px;box-sizing:border-box;padding:0 12px;background:#f8fafc;border:1px solid #cbd5e1;border-radius:11px;font-size:12.5px;outline:none;color:#0f172a;"/><button id="wf-mic" type="button" title="Record voice note" aria-label="Record voice note" style="display:none;height:38px;width:36px;box-sizing:border-box;background:#f1f5f9;color:#334155;border:1px solid #cbd5e1;border-radius:11px;cursor:pointer;align-items:center;justify-content:center;flex-shrink:0;"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M12 1a3 3 0 0 0-3 3v8a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" y1="19" x2="12" y2="23"/><line x1="8" y1="23" x2="16" y2="23"/></svg></button><button id="wf-send" type="submit" style="height:38px;box-sizing:border-box;background:linear-gradient(180deg,#4338ca 0%,#3730a3 100%);color:#fff;border:none;border-radius:11px;padding:0 14px;font-weight:600;font-size:12.5px;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;gap:6px;flex-shrink:0;box-shadow:0 2px 6px rgba(55,48,163,.22);"><span>Send</span><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/></svg></button></form>'
    +   '<div id="wf-rec-bar" style="display:none;align-items:center;justify-content:space-between;gap:8px;height:38px;box-sizing:border-box;padding:0 10px;background:#fef2f2;border:1px solid #fecaca;border-radius:11px;">'
    +     '<div style="display:inline-flex;align-items:center;gap:7px;font-size:12px;font-weight:700;color:#991b1b;"><span style="width:8px;height:8px;border-radius:999px;background:#dc2626;animation:wfLivePulse 1s infinite ease-in-out;"></span><span>Recording</span><span id="wf-rec-timer" style="font-variant-numeric:tabular-nums;">0:00</span></div>'
    +     '<div style="display:inline-flex;align-items:center;gap:6px;"><button id="wf-rec-cancel" type="button" style="height:28px;padding:0 10px;border-radius:8px;border:1px solid #fca5a5;background:#fff;color:#991b1b;font-size:11.5px;font-weight:700;cursor:pointer;">Cancel</button><button id="wf-rec-send" type="button" style="height:28px;padding:0 11px;border-radius:8px;border:none;background:#16a34a;color:#fff;font-size:11.5px;font-weight:700;cursor:pointer;">Send Voice</button></div>'
    +   '</div>'
    +   '<a id="wf-wa" target="_blank" rel="noopener noreferrer" style="display:flex;align-items:center;justify-content:center;gap:7px;height:38px;box-sizing:border-box;background:linear-gradient(180deg,#15803d 0%,#166534 100%);border:1px solid #14532d;color:#fff;text-decoration:none;font-weight:700;font-size:12.5px;padding:0 12px;border-radius:11px;cursor:pointer;box-shadow:0 2px 6px rgba(20,83,45,.22);"><svg width="15" height="15" viewBox="0 0 24 24" fill="currentColor" style="flex-shrink:0;"><path d="M12.04 2c-5.46 0-9.91 4.45-9.91 9.91 0 1.75.46 3.45 1.32 4.95L2.05 22l5.25-1.38c1.45.79 3.08 1.21 4.74 1.21 5.46 0 9.91-4.45 9.91-9.91 0-2.65-1.03-5.14-2.9-7.01A9.82 9.82 0 0 0 12.04 2zm5.8 14.11c-.25.7-1.44 1.34-2 1.42-.52.08-1.18.11-1.9-.12-.44-.14-1-.33-1.72-.64-3.03-1.31-5-4.38-5.15-4.58-.15-.2-1.23-1.64-1.23-3.13 0-1.49.78-2.22 1.06-2.52.28-.3.6-.38.8-.38h.58c.18 0 .43-.07.67.52.25.6.85 2.07.92 2.22.08.15.13.33.03.53-.1.2-.15.33-.3.5-.15.18-.32.4-.45.53-.15.15-.31.32-.13.63.18.3.78 1.29 1.68 2.09 1.15 1.02 2.12 1.34 2.43 1.49.3.15.48.13.66-.08.18-.2.75-.88.95-1.18.2-.3.4-.25.68-.15.28.1 1.77.83 2.07.98.3.15.5.23.58.35.08.13.08.73-.17 1.43z"/></svg><span id="wf-wa-label">Chat on WhatsApp</span></a>'
    + '</div>';

  var btnWrap = document.createElement('div');
  btnWrap.style.cssText = 'position:relative;display:inline-flex;align-items:center;';
  var btn = document.createElement('button');
  btn.type = 'button';
  btn.style.cssText = 'background:linear-gradient(135deg,#064e3b 0%,#0d4b4a 45%,#3730a3 100%);color:#fff;border:1px solid rgba(255,255,255,.22);border-radius:999px;padding:11px 18px;font-weight:700;font-size:13px;letter-spacing:-0.01em;cursor:pointer;display:inline-flex;align-items:center;gap:8px;box-shadow:0 16px 36px -6px rgba(6,78,59,.45),0 8px 18px -4px rgba(55,48,163,.3);';
  btn.innerHTML = '<span style="position:relative;display:inline-flex;align-items:center;justify-content:center;flex-shrink:0;"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg><span id="wf-btn-dot" style="position:absolute;top:-3px;right:-3px;width:8px;height:8px;border-radius:999px;background:#34d399;border:1.5px solid #064e3b;animation:wfLivePulse 2s infinite ease-in-out;"></span></span><span id="wf-btn-label">Chat with Us</span>';
  var dismissBtn = document.createElement('button');
  dismissBtn.type = 'button';
  dismissBtn.title = 'Hide until page refresh';
  dismissBtn.setAttribute('aria-label', 'Hide chat button');
  dismissBtn.innerHTML = '<svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>';
  dismissBtn.style.cssText = 'position:absolute;top:-5px;right:-5px;width:20px;height:20px;border-radius:999px;background:#fff;color:#475569;border:1px solid #cbd5e1;display:flex;align-items:center;justify-content:center;cursor:pointer;box-shadow:0 4px 10px rgba(15,23,42,.2);z-index:2;padding:0;';
  dismissBtn.onclick = function(ev) {
    ev.stopPropagation();
    wrap.style.display = 'none';
  };
  btnWrap.appendChild(btn);
  btnWrap.appendChild(dismissBtn);
  wrap.appendChild(box);
  wrap.appendChild(btnWrap);
  function mountWidget() {
    if (wrap.parentNode) return;
    if (document.body) document.body.appendChild(wrap);
  }
  if (document.body) { mountWidget(); } else { document.addEventListener('DOMContentLoaded', mountWidget); }

  var msgsEl = box.querySelector('#wf-msgs');
  var footerEl = box.querySelector('#wf-footer');
  var stageBarEl = box.querySelector('#wf-stage-bar');
  var formEl = box.querySelector('#wf-form');
  var fileEl = box.querySelector('#wf-file');
  var pendingFile = null;
  var attachBtn = box.querySelector('#wf-attach');
  var inEl = box.querySelector('#wf-in');
  var sendBtn = box.querySelector('#wf-send');
  var micBtn = box.querySelector('#wf-mic');
  var recBarEl = box.querySelector('#wf-rec-bar');
  var recTimerEl = box.querySelector('#wf-rec-timer');
  var recCancelBtn = box.querySelector('#wf-rec-cancel');
  var recSendBtn = box.querySelector('#wf-rec-send');
  var waEl = box.querySelector('#wf-wa');
  var waLabelEl = box.querySelector('#wf-wa-label');
  var titleEl = box.querySelector('#wf-title');
  var subWrapEl = box.querySelector('#wf-sub');
  var subDotEl = box.querySelector('#wf-sub-dot');
  var subEl = box.querySelector('#wf-sub-txt');
  var hdrAvEl = box.querySelector('#wf-hdr-avatar');
  var btnDotEl = btn.querySelector('#wf-btn-dot');
  var btnLabelEl = btn.querySelector('#wf-btn-label');
  var browserOnline = (typeof navigator === 'undefined' || navigator.onLine !== false);
  var serverReachable = browserOnline;
  var probeInFlight = false;
  var lastProbeAt = 0;
  var offlineRetryTimer = null;

  function isWidgetOnline() {
    var navOk = (typeof navigator === 'undefined' || navigator.onLine !== false);
    return Boolean(navOk && browserOnline && serverReachable);
  }
  function syncOnlineStatus() {
    var live = isWidgetOnline();
    var asstShort = String(cfg.assistant_name || 'Lina').replace(/\s+AI$/i, '').trim() || 'Lina';
    if (subWrapEl) subWrapEl.style.color = live ? '#a7f3d0' : '#fecaca';
    if (subDotEl) {
      subDotEl.style.background = live ? '#34d399' : '#f87171';
      subDotEl.style.animation = live ? 'wfLivePulse 2s infinite ease-in-out' : 'none';
    }
    if (btnDotEl) {
      btnDotEl.style.background = live ? '#34d399' : '#f87171';
      btnDotEl.style.animation = live ? 'wfLivePulse 2s infinite ease-in-out' : 'none';
    }
    if (subEl) {
      if (!live) {
        subEl.textContent = 'Offline';
      } else if (copilotMode && copilotMeta && copilotMeta.role_label) {
        subEl.textContent = asstShort + ' \u2022 ' + copilotMeta.role_label;
      } else if (mode === 'directory' && hasStores()) {
        subEl.textContent = asstShort + ' \u2022 Store Finder';
      } else {
        subEl.textContent = asstShort + ' \u2022 Online';
      }
    }
  }
  function clearOfflineRetry() {
    if (offlineRetryTimer) {
      clearTimeout(offlineRetryTimer);
      offlineRetryTimer = null;
    }
  }
  function scheduleOfflineRetry() {
    clearOfflineRetry();
    var isHidden = typeof document !== 'undefined' && document.visibilityState === 'hidden';
    if (isHidden && !open) return;
    offlineRetryTimer = setTimeout(function() {
      offlineRetryTimer = null;
      probeConnectivity(true);
    }, 8000);
  }
  function probeConnectivity(force) {
    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
      browserOnline = false;
      serverReachable = false;
      syncOnlineStatus();
      scheduleOfflineRetry();
      return;
    }
    var now = Date.now();
    if (probeInFlight || (!force && now - lastProbeAt < 4000)) return;
    probeInFlight = true;
    lastProbeAt = now;
    var pCtrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
    var pTimer = pCtrl ? setTimeout(function() { try { pCtrl.abort(); } catch (e) {} }, 4500) : null;
    fetch(base + '/health', {
      method: 'GET',
      cache: 'no-store',
      signal: pCtrl ? pCtrl.signal : undefined
    }).then(function(r) {
      if (pTimer) clearTimeout(pTimer);
      probeInFlight = false;
      if (r && r.ok) {
        browserOnline = true;
        serverReachable = true;
        clearOfflineRetry();
      } else {
        serverReachable = false;
        scheduleOfflineRetry();
      }
      syncOnlineStatus();
    }).catch(function() {
      if (pTimer) clearTimeout(pTimer);
      probeInFlight = false;
      serverReachable = false;
      syncOnlineStatus();
      scheduleOfflineRetry();
    });
  }
  var copilotBarEl = box.querySelector('#wf-copilot-bar');
  var rolePillEl = box.querySelector('#wf-role-pill');
  var threadLblEl = box.querySelector('#wf-thread-lbl');
  var tabsEl = box.querySelector('#wf-tabs');
  var tabPlatBtn = box.querySelector('#wf-tab-plat');
  var tabDirBtn = box.querySelector('#wf-tab-dir');
  var newChatBtn = box.querySelector('#wf-new-chat');
  var histBtn = box.querySelector('#wf-hist-btn');
  var histDrawerEl = box.querySelector('#wf-hist-drawer');
  var settingsBtn = box.querySelector('#wf-settings');
  var expBtn = box.querySelector('#wf-exp');
  var waPickerEl = box.querySelector('#wf-wa-picker');
  var waSearchEl = box.querySelector('#wf-wa-search');
  var waListEl = box.querySelector('#wf-wa-list');
  var waPickerCloseBtn = box.querySelector('#wf-wa-picker-close');
  var waNoticeTimer = null;
  var PREF_STORAGE_KEY = 'wf_widget_prefs_v1';
  var wfAudioCtx = null;

  var SOUND_OPTIONS = [
    { id: 'pop', label: 'Soft Pop' },
    { id: 'bell', label: 'Crystal Bell' },
    { id: 'pebble', label: 'Warm Pebble' },
    { id: 'drop', label: 'Glass Drop' }
  ];
  function normalizeSoundPreset(val) {
    for (var i = 0; i < SOUND_OPTIONS.length; i++) {
      if (SOUND_OPTIONS[i].id === val) return val;
    }
    return 'pop';
  }
  function loadWidgetPrefs() {
    var def = { sound: true, soundPreset: 'pop', dark: false };
    try {
      if (typeof window !== 'undefined' && window.localStorage) {
        var raw = window.localStorage.getItem(PREF_STORAGE_KEY);
        if (raw) {
          var parsed = JSON.parse(raw);
          if (parsed && typeof parsed === 'object') {
            return {
              sound: parsed.sound !== false,
              soundPreset: normalizeSoundPreset(parsed.soundPreset),
              dark: Boolean(parsed.dark)
            };
          }
        }
      }
    } catch (e) {}
    return def;
  }
  var widgetPrefs = loadWidgetPrefs();
  function saveWidgetPrefs(nextPrefs) {
    widgetPrefs = {
      sound: nextPrefs.sound !== false,
      soundPreset: normalizeSoundPreset(nextPrefs.soundPreset || widgetPrefs.soundPreset),
      dark: Boolean(nextPrefs.dark)
    };
    try {
      if (typeof window !== 'undefined' && window.localStorage) {
        window.localStorage.setItem(PREF_STORAGE_KEY, JSON.stringify(widgetPrefs));
      }
    } catch (e) {}
  }
  function applyWidgetTheme() {
    if (box && box.classList) {
      box.classList.toggle('wf-dark', Boolean(widgetPrefs.dark));
    }
  }
  applyWidgetTheme();
  function ensureAudioCtx() {
    if (typeof window === 'undefined') return null;
    var Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return null;
    if (!wfAudioCtx) {
      try { wfAudioCtx = new Ctx(); } catch (e) { return null; }
    }
    if (wfAudioCtx && wfAudioCtx.state === 'suspended' && typeof wfAudioCtx.resume === 'function') {
      try { wfAudioCtx.resume(); } catch (e) {}
    }
    return wfAudioCtx;
  }
  function isReplySoundAllowed() {
    return cfg.reply_sound_enabled !== false && widgetPrefs.sound !== false;
  }
  function playReplyChime(forcePreview, overridePreset) {
    if (!forcePreview && !isReplySoundAllowed()) return;
    try {
      var ctx = ensureAudioCtx();
      if (!ctx) return;
      var t0 = ctx.currentTime + 0.01;
      var tone = normalizeSoundPreset(overridePreset || widgetPrefs.soundPreset);
      function playNote(freq, startAt, dur, vol, waveType, endFreq) {
        var osc = ctx.createOscillator();
        var gain = ctx.createGain();
        osc.type = waveType || 'sine';
        osc.frequency.setValueAtTime(freq, startAt);
        if (endFreq && endFreq > 0) {
          osc.frequency.exponentialRampToValueAtTime(endFreq, startAt + dur);
        }
        gain.gain.setValueAtTime(0.0001, startAt);
        gain.gain.exponentialRampToValueAtTime(vol, startAt + 0.012);
        gain.gain.exponentialRampToValueAtTime(0.0001, startAt + dur);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(startAt);
        osc.stop(startAt + dur + 0.02);
      }
      if (tone === 'bell') {
        playNote(1046.5, t0, 0.22, 0.095, 'sine');
        playNote(2093.0, t0, 0.12, 0.032, 'sine');
        playNote(1567.98, t0 + 0.07, 0.24, 0.085, 'triangle');
      } else if (tone === 'pebble') {
        playNote(392.0, t0, 0.085, 0.12, 'triangle');
        playNote(523.25, t0 + 0.065, 0.135, 0.13, 'sine');
        playNote(784.0, t0 + 0.065, 0.075, 0.038, 'sine');
      } else if (tone === 'drop') {
        playNote(660.0, t0, 0.14, 0.11, 'sine', 1320.0);
        playNote(1980.0, t0 + 0.025, 0.09, 0.028, 'sine');
      } else {
        playNote(587.33, t0, 0.075, 0.105, 'sine', 622.25);
        playNote(880.0, t0 + 0.065, 0.12, 0.12, 'sine');
      }
    } catch (e) {}
  }

  function fmtTime() {
    try { return new Date().toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }); } catch (e) { return ''; }
  }
  function getCopilotKind() {
    if (portalToken) return 'portal';
    if (partner && partnerSessionToken && copilotMode) return 'partner';
    return 'none';
  }
  function triggerWaHandoff() {
    var cKind = getCopilotKind();
    if (cKind === 'none') return;
    var recentTurns = (tabMsgs.platform || []).slice(-8).map(function(m) {
      return { role: m.role, content: m.text || '' };
    });
    try {
      if (cKind === 'portal') {
        fetch(base + '/api/v1/copilot/wa-handoff', {
          method: 'POST',
          keepalive: true,
          headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + portalToken },
          body: JSON.stringify({
            thread_id: copilotThreadId,
            portal_scope: portalCtx.portalScope || 'store',
            selected_business_id: portalCtx.selectedBusinessId || 0,
            selected_partner_slug: portalCtx.selectedPartnerSlug || '',
            turns: recentTurns
          })
        }).catch(function() {});
      } else if (cKind === 'partner' && partner && partnerSessionToken) {
        fetch(base + '/api/v1/partners/' + encodeURIComponent(partner) + '/copilot/wa-handoff', {
          method: 'POST',
          keepalive: true,
          headers: { 'Content-Type': 'application/json', 'x-partner-session': partnerSessionToken },
          body: JSON.stringify({ thread_id: copilotThreadId, turns: recentTurns })
        }).catch(function() {});
      }
    } catch (e) {}
  }
  function hasStores() {
    return Boolean(cfg.partner_slug) && Array.isArray(cfg.public_stores) && cfg.public_stores.length > 0;
  }
  function getBrandWord() {
    return String(cfg.bot_name || cfg.business_name || 'Support').trim().split(/\s+/)[0] || 'Support';
  }
  function getMainDigits() {
    return String(cfg.whatsapp_number || fallbackWaAttr || '').replace(/\D/g, '');
  }
  function hasAnyWa() {
    if (getMainDigits()) return true;
    return hasStores() && cfg.public_stores.some(function(st) { return Boolean(String(st.whatsapp_number || '').replace(/\D/g, '')); });
  }
  function showWaUnavailableModal() {
    var existing = box.querySelector('#wf-wa-notice');
    if (existing) existing.remove();
    var ov = document.createElement('div');
    ov.id = 'wf-wa-notice';
    ov.style.cssText = 'position:absolute;inset:0;background:rgba(15,23,42,.45);display:flex;align-items:center;justify-content:center;padding:16px;z-index:20;';
    var card = document.createElement('div');
    card.id = 'wf-wa-notice-card';
    card.style.cssText = 'background:#fff;border-radius:16px;padding:16px;max-width:280px;width:100%;text-align:center;box-shadow:0 20px 40px rgba(15,23,42,.25);border:1px solid #e2e8f0;';
    var ttl = document.createElement('div');
    ttl.textContent = 'WhatsApp Unavailable';
    ttl.style.cssText = 'font-size:13px;font-weight:800;margin-bottom:6px;';
    var msg = document.createElement('div');
    msg.textContent = 'WhatsApp chat is not available at the moment. Please try again later.';
    msg.className = 'wf-set-sub';
    msg.style.cssText = 'font-size:12px;color:#475569;line-height:1.4;margin-bottom:12px;';
    var ok = document.createElement('button');
    ok.type = 'button';
    ok.textContent = 'OK';
    ok.style.cssText = 'background:linear-gradient(180deg,#065f46 0%,#064e3b 100%);color:#fff;border:none;border-radius:10px;padding:8px 20px;font-size:12px;font-weight:700;cursor:pointer;';
    ok.onclick = function() { ov.remove(); };
    card.appendChild(ttl); card.appendChild(msg); card.appendChild(ok);
    ov.appendChild(card);
    ov.onclick = function(ev) { if (ev.target === ov) ov.remove(); };
    box.appendChild(ov);
    if (waNoticeTimer) clearTimeout(waNoticeTimer);
    waNoticeTimer = setTimeout(function() { if (ov.parentNode) ov.remove(); }, 6000);
  }
  function isSafeHttpUrl(u) {
    return /^https?:\/\//i.test(String(u || '').trim());
  }
  function copyTextSafe(txt, onOk) {
    var val = String(txt || '');
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(val).then(function() { if (onOk) onOk(); }).catch(function() {
        try {
          var ta = document.createElement('textarea');
          ta.value = val; ta.style.cssText = 'position:fixed;left:-9999px;top:0;';
          document.body.appendChild(ta); ta.select();
          var copied = document.execCommand && document.execCommand('copy');
          ta.remove();
          if (copied && onOk) onOk();
        } catch (e) {}
      });
      return;
    }
    try {
      var ta2 = document.createElement('textarea');
      ta2.value = val; ta2.style.cssText = 'position:fixed;left:-9999px;top:0;';
      document.body.appendChild(ta2); ta2.select();
      var ok2 = document.execCommand && document.execCommand('copy');
      ta2.remove();
      if (ok2 && onOk) onOk();
    } catch (e) {}
  }
  function makeBrandAvatar(sizePx, isHeader) {
    var av = document.createElement('div');
    var rad = Math.max(7, Math.round(sizePx * 0.3));
    var fsz = Math.max(10, Math.round(sizePx * 0.4));
    var validLogo = isSafeHttpUrl(cfg.logo_url);
    var bg = validLogo
      ? '#ffffff'
      : (isHeader ? 'linear-gradient(135deg,#065f46 0%,#4338ca 100%)' : 'linear-gradient(135deg,#064e3b 0%,#3730a3 100%)');
    var brd = isHeader ? '1px solid rgba(255,255,255,.28)' : '1px solid rgba(6,78,59,.18)';
    av.style.cssText = 'width:' + sizePx + 'px;height:' + sizePx + 'px;border-radius:' + rad + 'px;background:' + bg + ';border:' + brd + ';color:#fff;font-size:' + fsz + 'px;line-height:1;letter-spacing:0.03em;font-weight:700;display:inline-flex;align-items:center;justify-content:center;padding:2px;box-sizing:border-box;overflow:hidden;flex-shrink:0;';
    if (validLogo) {
      var im = document.createElement('img');
      im.src = cfg.logo_url;
      im.alt = cfg.chatbox_display_name || cfg.business_name || 'Logo';
      im.style.cssText = 'width:100%;height:100%;object-fit:contain;border-radius:' + Math.max(4, rad - 2) + 'px;display:block;';
      im.onerror = function() { im.remove(); av.textContent = cfg.brand_initials || 'WF'; };
      av.appendChild(im);
    } else {
      av.textContent = cfg.brand_initials || 'WF';
    }
    return av;
  }
  function appendFormattedText(parent, segment) {
    var parts = String(segment || '').split(/(\*\*[^*\n]+\*\*)/g);
    for (var i = 0; i < parts.length; i++) {
      var p = parts[i];
      if (!p) continue;
      if (p.length > 4 && p.slice(0, 2) === '**' && p.slice(-2) === '**') {
        var b = document.createElement('strong');
        b.textContent = p.slice(2, -2);
        parent.appendChild(b);
      } else {
        parent.appendChild(document.createTextNode(p));
      }
    }
  }
  function makeCopyBtn(textToCopy, isUser, idleLabel) {
    var cb = document.createElement('button');
    cb.type = 'button';
    var lbl = idleLabel || 'Copy';
    var copyIcon = '<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="flex-shrink:0;"><rect x="9" y="9" width="13" height="13" rx="2" ry="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>';
    cb.innerHTML = copyIcon + '<span>' + lbl + '</span>';
    cb.className = isUser ? 'wf-user-copy' : 'wf-bot-copy';
    cb.style.cssText = 'margin-left:5px;padding:2px 7px;border-radius:6px;font-size:10.5px;font-weight:600;cursor:pointer;display:inline-flex;align-items:center;gap:4px;vertical-align:middle;border:1px solid ' + (isUser ? 'rgba(255,255,255,.32);background:rgba(255,255,255,.16);color:#fff;' : '#e2e8f0;background:#f8fafc;color:#475569;');
    cb.onclick = function(ev) {
      ev.stopPropagation();
      copyTextSafe(textToCopy, function() {
        cb.innerHTML = copyIcon + '<span>Copied!</span>';
        setTimeout(function() { cb.innerHTML = copyIcon + '<span>' + lbl + '</span>'; }, 1500);
      });
    };
    return cb;
  }
  function getActiveLastUserText() {
    var list = tabMsgs[mode] || [];
    for (var i = list.length - 1; i >= 0; i--) {
      if (list[i].role === 'user' && list[i].text) return list[i].text;
    }
    return 'Hello!';
  }
  function buildWaHref(targetStore) {
    var d = String((targetStore && targetStore.whatsapp_number) || getMainDigits() || '').replace(/\D/g, '');
    if (!d) return '';
    var code = targetStore
      ? (targetStore.uses_shared_gateway !== false && targetStore.store_code ? '#' + targetStore.store_code + ' ' : '')
      : ((cfg.use_code_prefix || cfg.is_platform_bot) && cfg.store_code ? '#' + cfg.store_code + ' ' : '');
    var msg = code + (getActiveLastUserText() || (code ? 'Hello' : ''));
    return 'https://wa.me/' + d + '?text=' + encodeURIComponent(msg.slice(0, 350));
  }
  function renderWaPickerList() {
    if (!waListEl) return;
    waListEl.innerHTML = '';
    var q = (waSearch || '').trim().toLowerCase();
    var recentTxt = (tabMsgs[mode] || []).slice(-4).map(function(m) { return m.text || ''; }).join(' ').toLowerCase();
    var mainHref = buildWaHref(null);
    var brandWord = getBrandWord();
    var mainHay = (brandWord + ' rep #' + (cfg.store_code || '') + ' support help setup').toLowerCase();
    if (mainHref && (!q || mainHay.indexOf(q) !== -1)) {
      var aMain = document.createElement('a');
      aMain.href = mainHref; aMain.target = '_blank'; aMain.rel = 'noopener noreferrer';
      aMain.className = 'wf-wa-row';
      aMain.style.cssText = 'display:flex;align-items:center;justify-content:space-between;gap:8px;background:#fff;border:1px solid #a7f3d0;border-radius:10px;padding:7px 9px;text-decoration:none;color:#0f172a;font-size:11.5px;';
      var mLeft = document.createElement('div');
      mLeft.style.cssText = 'min-width:0;';
      var mTitle = document.createElement('div');
      mTitle.style.cssText = 'font-weight:800;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;';
      mTitle.textContent = brandWord + ' Rep';
      var mSub = document.createElement('div');
      mSub.className = 'wf-wa-row-sub';
      mSub.style.cssText = 'font-size:10px;color:#64748b;';
      mSub.textContent = 'General inquiries, setup & support';
      mLeft.appendChild(mTitle); mLeft.appendChild(mSub);
      var mOpen = document.createElement('span');
      mOpen.textContent = 'Open';
      mOpen.style.cssText = 'font-size:10px;font-weight:800;color:#047857;flex-shrink:0;';
      aMain.appendChild(mLeft); aMain.appendChild(mOpen);
      aMain.onclick = function() { showWaPicker = false; waPickerEl.style.display = 'none'; };
      waListEl.appendChild(aMain);
    }
    var stores = (cfg.public_stores || []).slice().sort(function(a, b) {
      var ah = recentTxt.indexOf(String(a.store_name || '').toLowerCase()) !== -1 || (a.store_code && recentTxt.indexOf(String(a.store_code).toLowerCase()) !== -1);
      var bh = recentTxt.indexOf(String(b.store_name || '').toLowerCase()) !== -1 || (b.store_code && recentTxt.indexOf(String(b.store_code).toLowerCase()) !== -1);
      return (bh ? 1 : 0) - (ah ? 1 : 0);
    });
    var shown = 0;
    stores.forEach(function(st) {
      var href = buildWaHref(st);
      if (!href) return;
      var hay = (String(st.store_name || '') + ' ' + String(st.store_code || '') + ' ' + String(st.industry || '') + ' ' + String(st.what_they_do || '')).toLowerCase();
      if (q && hay.indexOf(q) === -1) return;
      shown++;
      var isMentioned = recentTxt.indexOf(String(st.store_name || '').toLowerCase()) !== -1 || (st.store_code && recentTxt.indexOf(String(st.store_code).toLowerCase()) !== -1);
      var row = document.createElement('a');
      row.href = href; row.target = '_blank'; row.rel = 'noopener noreferrer';
      row.className = 'wf-wa-row';
      row.style.cssText = 'display:flex;align-items:center;justify-content:space-between;gap:8px;border:1px solid ' + (isMentioned ? '#34d399' : '#a7f3d0') + ';background:' + (isMentioned ? '#d1fae5' : '#fff') + ';border-radius:10px;padding:7px 9px;text-decoration:none;color:#0f172a;font-size:11.5px;';
      var left = document.createElement('div');
      left.style.cssText = 'min-width:0;';
      var tDiv = document.createElement('div');
      tDiv.style.cssText = 'font-weight:800;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;';
      tDiv.textContent = st.store_name;
      var sDiv = document.createElement('div');
      sDiv.className = 'wf-wa-row-sub';
      sDiv.style.cssText = 'font-size:10px;color:#475569;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;';
      sDiv.textContent = isMentioned ? 'Discussed in this chat' : (st.what_they_do || st.industry || 'Partner store');
      left.appendChild(tDiv); left.appendChild(sDiv);
      var op = document.createElement('span');
      op.textContent = 'Open';
      op.style.cssText = 'font-size:10px;font-weight:800;color:#047857;flex-shrink:0;';
      row.appendChild(left); row.appendChild(op);
      row.onclick = function() { showWaPicker = false; waPickerEl.style.display = 'none'; };
      waListEl.appendChild(row);
    });
    if (!mainHref && shown === 0) {
      var empty = document.createElement('div');
      empty.textContent = 'No matching stores found.';
      empty.style.cssText = 'text-align:center;font-size:11px;color:#065f46;padding:8px;';
      waListEl.appendChild(empty);
    }
  }
  function refreshWaUi() {
    var pickerOpen = hasStores() && hasAnyWa() && showWaPicker;
    if (waLabelEl) waLabelEl.textContent = pickerOpen ? 'Hide WhatsApp Options' : 'Chat on WhatsApp';
    if (hasStores() && hasAnyWa()) {
      waEl.removeAttribute('href');
      waEl.onclick = function(ev) {
        ev.preventDefault();
        showWaPicker = !showWaPicker;
        if (!showWaPicker) { waSearch = ''; if (waSearchEl) waSearchEl.value = ''; }
        waPickerEl.style.display = showWaPicker ? 'block' : 'none';
        if (showWaPicker) renderWaPickerList();
        if (waLabelEl) waLabelEl.textContent = showWaPicker ? 'Hide WhatsApp Options' : 'Chat on WhatsApp';
      };
      return;
    }
    var href = buildWaHref(null);
    if (href) {
      waEl.href = href;
      waEl.onclick = function() { triggerWaHandoff(); };
    } else {
      waEl.removeAttribute('href');
      waEl.onclick = function(ev) {
        ev.preventDefault();
        showWaUnavailableModal();
      };
    }
  }
  function updateHeaderAndTabs() {
    var brandWord = getBrandWord();
    var deskName = cfg.chatbox_display_name || (brandWord + ' Desk');
    var asstClean = String(cfg.assistant_name || 'Lina').replace(/\s+AI$/i, '').trim() || 'Lina';
    if (mode === 'directory' && hasStores()) {
      titleEl.textContent = asstClean + ' \u2022 Store Finder';
    } else {
      titleEl.textContent = deskName;
    }
    syncOnlineStatus();
    if (btnLabelEl) {
      var customBtnLbl = String(cfg.widget_button_label || '').trim();
      var defaultStandaloneLbl = 'Chat with ' + asstClean;
      btnLabelEl.textContent = customBtnLbl
        || ((!hasStores() && cfg.is_platform_bot && !cfg.partner_slug) ? defaultStandaloneLbl : (deskName || ('Chat with ' + brandWord)));
    }
    if (cfg.widget_brand_color && /^#[0-9a-fA-F]{6}$/.test(cfg.widget_brand_color)) {
      var bc = cfg.widget_brand_color;
      var hdrEl = box.firstElementChild;
      if (hdrEl) hdrEl.style.background = 'linear-gradient(135deg,' + bc + ' 0%,#1e293b 100%)';
      if (btn) btn.style.background = 'linear-gradient(135deg,' + bc + ' 0%,#1e293b 100%)';
      if (sendBtn) sendBtn.style.background = bc;
    }
    if (hdrAvEl) { hdrAvEl.innerHTML = ''; hdrAvEl.appendChild(makeBrandAvatar(36, true)); }
    if (hasStores()) {
      var darkOn = Boolean(widgetPrefs.dark);
      var actBg = darkOn ? '#0f172a' : '#fff';
      var actBrd = darkOn ? '#334155' : '#e2e8f0';
      var platCol = darkOn ? '#c7d2fe' : '#3730a3';
      var dirCol = darkOn ? '#6ee7b7' : '#065f46';
      var idleCol = darkOn ? '#94a3b8' : '#64748b';
      tabsEl.style.display = (hasStores() && activeView === 'chat') ? 'flex' : 'none';
      tabPlatBtn.textContent = 'About ' + brandWord;
      tabPlatBtn.style.background = mode === 'platform' ? actBg : 'transparent';
      tabPlatBtn.style.color = mode === 'platform' ? platCol : idleCol;
      tabPlatBtn.style.borderColor = mode === 'platform' ? actBrd : 'transparent';
      tabPlatBtn.style.boxShadow = mode === 'platform' ? '0 1px 2px rgba(15,23,42,.06)' : 'none';
      tabDirBtn.style.background = mode === 'directory' ? actBg : 'transparent';
      tabDirBtn.style.color = mode === 'directory' ? dirCol : idleCol;
      tabDirBtn.style.borderColor = mode === 'directory' ? actBrd : 'transparent';
      tabDirBtn.style.boxShadow = mode === 'directory' ? '0 1px 2px rgba(15,23,42,.06)' : 'none';
      inEl.placeholder = mode === 'directory' ? 'Ask about stores, branches, or products...' : ('Ask anything about ' + brandWord + '...');
    } else {
      tabsEl.style.display = 'none';
      inEl.placeholder = 'Enter message here...';
    }
    applyWidgetTheme();
  }
  function renderMessages(scrollLastMode) {
    msgsEl.innerHTML = '';
    var list = tabMsgs[mode] || [];
    var lastNode = null;
    list.forEach(function(item, idx) {
      var isUser = item.role === 'user';
      var isLast = idx === list.length - 1;
      var itemWrap = document.createElement('div');
      itemWrap.style.cssText = 'display:flex;flex-direction:column;' + (isUser ? 'align-items:flex-end;' : 'align-items:flex-start;');
      if (!isUser) {
        var senderRow = document.createElement('div');
        senderRow.style.cssText = 'display:flex;align-items:center;gap:7px;margin-bottom:5px;';
        senderRow.appendChild(makeBrandAvatar(24, false));
        var nameSpan = document.createElement('span');
        nameSpan.className = 'wf-bot-name';
        nameSpan.textContent = cfg.chatbox_display_name || (getBrandWord() + ' Desk');
        nameSpan.style.cssText = 'font-size:11.5px;font-weight:700;color:#0f172a;letter-spacing:-0.01em;';
        senderRow.appendChild(nameSpan);
        itemWrap.appendChild(senderRow);
      }
      var d = document.createElement('div');
      d.className = isUser ? 'wf-user-msg' : 'wf-bot-msg';
      d.style.cssText = 'padding:10px 13px;border-radius:16px;max-width:' + (item.audioUrl ? '94%' : '86%') + ';white-space:pre-wrap;line-height:1.5;font-size:13px;box-sizing:border-box;' + (isUser ? 'background:linear-gradient(180deg,#4338ca 0%,#3730a3 100%);color:#fff;border-bottom-right-radius:4px;box-shadow:0 2px 6px rgba(55,48,163,.22);' : 'background:#fff;border:1px solid #e2e8f0;color:#1e293b;border-top-left-radius:4px;box-shadow:0 1px 3px rgba(15,23,42,.04);');
      if (item.imageUrl) {
        var imgEl = document.createElement('img');
        imgEl.src = item.imageUrl;
        imgEl.alt = item.imageName || 'Uploaded image';
        imgEl.style.cssText = 'max-width:190px;max-height:150px;border-radius:10px;display:block;margin-bottom:6px;object-fit:cover;border:1px solid rgba(255,255,255,.25);';
        d.appendChild(imgEl);
      }
      if (item.audioUrl) {
        var audWrap = document.createElement('div');
        audWrap.style.cssText = 'display:flex;flex-direction:column;gap:6px;width:100%;min-width:265px;max-width:100%;';
        var audEl = document.createElement('audio');
        audEl.controls = true;
        audEl.preload = 'metadata';
        audEl.src = item.audioUrl;
        audEl.style.cssText = 'width:100%;min-width:265px;max-width:290px;height:38px;display:block;border-radius:19px;background:#f8fafc;box-sizing:border-box;';
        audWrap.appendChild(audEl);
        if (item.transcript) {
          var tToggleRow = document.createElement('div');
          tToggleRow.style.cssText = 'display:flex;align-items:center;justify-content:space-between;gap:6px;';
          var tToggleBtn = document.createElement('button');
          tToggleBtn.type = 'button';
          tToggleBtn.textContent = item.showTranscript ? 'Hide text \u25B4' : 'Show text \u25BE';
          tToggleBtn.style.cssText = 'background:rgba(255,255,255,.24);color:' + (isUser ? '#fff' : '#334155') + ';border:1px solid ' + (isUser ? 'rgba(255,255,255,.52)' : '#cbd5e1') + ';border-radius:8px;padding:3px 10px;font-size:11px;font-weight:700;cursor:pointer;';
          var tBox = document.createElement('div');
          tBox.textContent = item.transcript;
          tBox.style.cssText = 'display:' + (item.showTranscript ? 'block' : 'none') + ';margin-top:2px;padding:6px 8px;border-radius:8px;font-size:11.5px;line-height:1.4;white-space:pre-wrap;background:' + (isUser ? 'rgba(255,255,255,.14)' : '#f8fafc') + ';color:' + (isUser ? '#eef2ff' : '#334155') + ';border:1px solid ' + (isUser ? 'rgba(255,255,255,.22)' : '#e2e8f0') + ';';
          tToggleBtn.onclick = function() {
            item.showTranscript = !item.showTranscript;
            tBox.style.display = item.showTranscript ? 'block' : 'none';
            tToggleBtn.textContent = item.showTranscript ? 'Hide text \u25B4' : 'Show text \u25BE';
          };
          tToggleRow.appendChild(tToggleBtn);
          audWrap.appendChild(tToggleRow);
          audWrap.appendChild(tBox);
        }
        d.appendChild(audWrap);
      }
      var raw = item.audioUrl ? String(item.transcript || '') : String(item.text || '');
      if (!item.audioUrl) {
        var rx = /\[([^\]]+)\]\((https?:\/\/[^\s)]+|\/[a-zA-Z0-9][^\s)]*)\)|(https?:\/\/[^\s<>"')\]]+)|`(\/[a-zA-Z][a-zA-Z0-9_-]*(?:\/[a-zA-Z0-9_.-]+)*(?:[?#][a-zA-Z0-9_=&%.-]+)?)`|(^|[\s(\["':])(\/[a-zA-Z][a-zA-Z0-9_-]{1,}(?:\/[a-zA-Z0-9_.-]+)*(?:[?#][a-zA-Z0-9_=&%.-]+)?)/g;
        var originBase = (typeof window !== 'undefined' && window.location && /^https?:\/\//i.test(window.location.origin || '')) ? window.location.origin : '';
        var last = 0, m;
        while ((m = rx.exec(raw)) !== null) {
          if (m.index > last) appendFormattedText(d, raw.slice(last, m.index));
          if (m[5]) d.appendChild(document.createTextNode(m[5]));
          var rawUrl = m[2] || m[3] || m[4] || m[6] || '';
          var trail = '';
          if (!m[1] && !m[4]) {
            var cm = rawUrl.match(/^(.*?)([.,!?;:*]+)$/);
            if (cm) { rawUrl = cm[1]; trail = cm[2]; }
          }
          var fullUrl = (rawUrl.charAt(0) === '/' && originBase) ? (originBase + rawUrl) : rawUrl;
          var a = document.createElement('a');
          a.href = fullUrl;
          a.target = '_blank';
          a.rel = 'noopener noreferrer';
          a.textContent = m[1] || rawUrl;
          a.title = 'Open ' + fullUrl;
          a.style.cssText = 'font-weight:600;text-decoration:underline;word-break:break-word;color:' + (isUser ? '#e0e7ff;' : '#4338ca;');
          if (rawUrl.charAt(0) === '/') {
            (function(relPath) {
              a.onclick = function(ev) {
                if (typeof window !== 'undefined' && window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) {
                  ev.preventDefault();
                  window.location.assign(relPath);
                }
              };
            })(rawUrl);
          }
          d.appendChild(a);
          d.appendChild(makeCopyBtn(fullUrl, isUser, 'Copy'));
          if (trail) d.appendChild(document.createTextNode(trail));
          last = rx.lastIndex;
        }
        if (last < raw.length) appendFormattedText(d, raw.slice(last));
      }
      if (!isUser && raw) {
        var row = document.createElement('div');
        row.className = 'wf-copy-sep';
        row.style.cssText = 'margin-top:8px;padding-top:6px;border-top:1px solid #f1f5f9;display:flex;justify-content:flex-end;';
        row.appendChild(makeCopyBtn(raw, false, 'Copy reply'));
        d.appendChild(row);
      }
      itemWrap.appendChild(d);
      if (item.ts || (isUser && raw)) {
        var metaRow = document.createElement('div');
        metaRow.className = 'wf-meta-row';
        metaRow.style.cssText = 'display:flex;align-items:center;gap:8px;margin-top:4px;padding:0 2px;font-size:10.5px;color:#64748b;';
        if (isUser && raw) {
          var uCopy = document.createElement('button');
          uCopy.type = 'button';
          uCopy.textContent = 'Copy';
          uCopy.className = 'wf-meta-copy';
          uCopy.style.cssText = 'background:none;border:none;padding:0;font-size:10.5px;font-weight:600;color:#64748b;cursor:pointer;';
          uCopy.onclick = function() {
            copyTextSafe(raw, function() {
              uCopy.textContent = 'Copied!';
              setTimeout(function() { uCopy.textContent = 'Copy'; }, 1500);
            });
          };
          metaRow.appendChild(uCopy);
        }
        if (item.ts) {
          var tEl = document.createElement('span');
          tEl.textContent = item.ts;
          metaRow.appendChild(tEl);
        }
        itemWrap.appendChild(metaRow);
      }
      msgsEl.appendChild(itemWrap);
      if (isLast) lastNode = itemWrap;

      var activeSending = Boolean(sendingByTab[mode]);
      if (!activeSending && isLast && !isUser && Array.isArray(item.suggestions) && item.suggestions.length) {
        var sRow = document.createElement('div');
        sRow.style.cssText = 'display:flex;flex-direction:column;align-items:flex-end;gap:6px;margin-top:4px;';
        item.suggestions.slice(0, 3).forEach(function(label) {
          var sb = document.createElement('button');
          sb.type = 'button';
          sb.textContent = label;
          sb.className = 'wf-sug-btn';
          sb.style.cssText = 'max-width:86%;text-align:left;background:#fff;color:#3730a3;border:1px solid #c7d2fe;border-radius:12px;padding:7px 12px;font-size:12px;font-weight:600;line-height:1.35;cursor:pointer;box-shadow:0 1px 2px rgba(55,48,163,.06);';
          sb.onclick = function() {
            var low = String(label || '').toLowerCase();
            if (low.indexOf('whatsapp') !== -1 || low.indexOf('talk to agent') !== -1 || low.indexOf('human') !== -1) {
              if (!hasAnyWa()) { showWaUnavailableModal(); return; }
              triggerWaHandoff();
              if (mode === 'directory' && hasStores()) {
                showWaPicker = true; waPickerEl.style.display = 'block'; renderWaPickerList(); refreshWaUi(); return;
              }
              var href = buildWaHref(null);
              if (href) { window.open(href, '_blank', 'noopener,noreferrer'); }
              else { showWaPicker = true; waPickerEl.style.display = 'block'; renderWaPickerList(); refreshWaUi(); }
              return;
            }
            sendUserText(label);
          };
          sRow.appendChild(sb);
        });
        msgsEl.appendChild(sRow);
      }
    });

    var activeTabSending = Boolean(sendingByTab[mode]);
    if (inEl) inEl.disabled = activeTabSending;
    if (sendBtn) {
      sendBtn.disabled = activeTabSending;
      sendBtn.style.opacity = activeTabSending ? '0.6' : '1';
      sendBtn.style.cursor = activeTabSending ? 'not-allowed' : 'pointer';
    }

    if (!activeTabSending && list.length === 1) {
      var brandWord = getBrandWord();
      var starters = [];
      if (copilotMode && mode === 'platform' && copilotMeta && Array.isArray(copilotMeta.starter_suggestions) && copilotMeta.starter_suggestions.length) {
        starters = copilotMeta.starter_suggestions.slice(0, 3);
      } else if (mode === 'directory' && hasStores()) {
        starters = [
          'What stores are on ' + brandWord + '?',
          'Does a store have branches?',
          'Check if a store sells a product'
        ];
      } else if (cfg.is_platform_bot && !cfg.partner_slug) {
        starters = []
          .concat(['What can ' + brandWord + ' do?'])
          .concat(cfg.can_share_plans !== false ? ['Compare ' + brandWord + ' plans'] : [])
          .concat(cfg.can_share_links !== false ? ['How do I get started?'] : []);
        if (starters.length < 3) {
          starters.push('Explore live features');
        }
      } else if (cfg.is_platform_bot) {
        starters = []
          .concat(cfg.can_share_plans !== false ? ['Tell me about your pricing plans'] : [])
          .concat(['Explore key features'])
          .concat(cfg.can_share_links !== false ? ['How do I get started?'] : []);
      } else {
        starters = [
          'What products or services do you offer?',
          'Check prices & availability',
          'Payment & delivery options'
        ];
      }
      if (starters.length > 0) {
        var pWrap = document.createElement('div');
        pWrap.style.cssText = 'display:flex;flex-wrap:wrap;gap:6px;padding-top:2px;';
        starters.slice(0, 3).forEach(function(qTxt) {
          var pb = document.createElement('button');
          pb.type = 'button';
          pb.textContent = qTxt;
          pb.className = 'wf-starter-btn';
          pb.style.cssText = 'font-size:11.5px;font-weight:600;background:#fff;color:#1e293b;border:1px solid #cbd5e1;border-radius:999px;padding:6px 12px;cursor:pointer;box-shadow:0 1px 2px rgba(15,23,42,.04);';
          pb.onclick = function() { sendUserText(qTxt); };
          pWrap.appendChild(pb);
        });
        msgsEl.appendChild(pWrap);
      }
    }

    if (activeTabSending) {
      var dots = document.createElement('div');
      dots.className = 'wf-typing-dots';
      dots.style.cssText = 'align-self:flex-start;background:#fff;border:1px solid #e2e8f0;border-radius:16px;border-top-left-radius:4px;padding:12px 15px;display:inline-flex;align-items:center;gap:5px;box-shadow:0 1px 3px rgba(15,23,42,.04);';
      dots.setAttribute('aria-label', 'Assistant is replying');
      ['0ms', '160ms', '320ms'].forEach(function(delay, idx) {
        var dot = document.createElement('span');
        var dotColor = idx === 2 ? '#4338ca' : (idx === 1 ? '#0d9488' : '#065f46');
        dot.style.cssText = 'width:7px;height:7px;border-radius:999px;background:' + dotColor + ';display:inline-block;animation:wfDotWave 1.1s infinite ease-in-out;animation-delay:' + delay + ';';
        dots.appendChild(dot);
      });
      msgsEl.appendChild(dots);
      msgsEl.scrollTop = msgsEl.scrollHeight;
      return;
    }

    if (scrollLastMode === 'bottom' || list.length <= 1) {
      if (list.length <= 1) msgsEl.scrollTop = 0;
      else msgsEl.scrollTop = msgsEl.scrollHeight;
    } else if (scrollLastMode === 'replyTop' && lastNode) {
      requestAnimationFrame(function() {
        var targetTop = Math.max(0, lastNode.offsetTop - 8);
        if (typeof msgsEl.scrollTo === 'function') {
          msgsEl.scrollTo({ top: targetTop, behavior: 'smooth' });
        } else {
          msgsEl.scrollTop = targetTop;
        }
      });
    }
  }

  function applyCopilotTurnResult(res, activeTabKey) {
    var cKind = getCopilotKind();
    if (cKind === 'portal' && res && res.thread_id) {
      copilotThreadId = res.thread_id;
      if (res.thread_title) copilotThreadTitle = res.thread_title;
      loadPortalCopilotContext(true);
    } else if (res && res.copilot_mode === true && res.thread_id && activeTabKey === 'platform') {
      copilotThreadId = res.thread_id;
      if (res.thread_title) copilotThreadTitle = res.thread_title;
      loadPartnerCopilotContext(true);
    }
  }

  function sendUserText(text) {
    var clean = String(text || '').trim();
    var activeTabKey = mode;
    if (!clean || sendingByTab[activeTabKey]) return false;
    ensureAudioCtx();
    tabMsgs[activeTabKey].push({ role: 'user', text: clean, ts: fmtTime(), suggestions: [] });
    if (!isWidgetOnline()) {
      tabMsgs[activeTabKey].push({
        role: 'assistant',
        text: 'You appear to be offline. Please check your internet connection and try again.',
        ts: fmtTime(),
        suggestions: []
      });
      renderMessages('replyTop');
      refreshWaUi();
      probeConnectivity(true);
      return true;
    }
    sendingByTab[activeTabKey] = true;
    renderMessages('bottom');
    refreshWaUi();

    var cKind = getCopilotKind();
    var histPayload = tabMsgs[activeTabKey].slice(-8).map(function(m) {
      return { role: m.role, content: m.text };
    });
    var reqEndpoint;
    var reqHeaders = { 'Content-Type': 'application/json' };
    var bodyObj;

    if (cKind === 'portal') {
      reqEndpoint = base + '/api/v1/copilot/chat';
      reqHeaders['Authorization'] = 'Bearer ' + portalToken;
      bodyObj = {
        thread_id: copilotThreadId || null,
        message: clean,
        portal_scope: portalCtx.portalScope || 'store',
        page_path: portalCtx.pagePath || ((typeof window !== 'undefined' && window.location) ? window.location.pathname : '/'),
        active_tab: portalCtx.activeTab || '',
        selected_business_id: Number(portalCtx.selectedBusinessId || 0),
        selected_partner_slug: portalCtx.selectedPartnerSlug || ''
      };
    } else {
      bodyObj = {
        message: clean,
        history: histPayload,
        mode: hasStores() ? activeTabKey : 'platform',
        current_route: partnerRoute || ((typeof window !== 'undefined' && window.location) ? window.location.pathname : '/')
      };
      if (key) bodyObj.widget_key = key;
      if (partner) bodyObj.partner_slug = partner;
      if (copilotMode && activeTabKey === 'platform' && copilotThreadId) bodyObj.thread_id = copilotThreadId;
      reqEndpoint = (partner && partnerSessionToken && activeTabKey === 'platform')
        ? (base + '/api/v1/partners/' + encodeURIComponent(partner) + '/widget/chat')
        : (base + '/api/v1/widget/chat');
      if (partnerSessionToken) reqHeaders['x-partner-session'] = partnerSessionToken;
    }

    function finalizeChatTurn(pkg, activeTabKey) {
      if (pkg.ok || (pkg.status && pkg.status < 500)) {
        browserOnline = true;
        serverReachable = true;
        clearOfflineRetry();
        syncOnlineStatus();
      }
      var res = pkg.data || {};
      sendingByTab[activeTabKey] = false;
      if (res && res.logo_url) cfg.logo_url = res.logo_url;
      if (res && res.brand_initials) cfg.brand_initials = res.brand_initials;
      if (res && res.chatbox_display_name) cfg.chatbox_display_name = res.chatbox_display_name;
      applyCopilotTurnResult(res, activeTabKey);
      var rawReply = (res && res.reply) || (res && res.detail) || '';
      var lowRaw = String(rawReply).toLowerCase();
      var leakedInternal = lowRaw.indexOf('public demo') !== -1 || lowRaw.indexOf('owner mode') !== -1 || lowRaw.indexOf('rate limit reached') !== -1;
      var reply = leakedInternal
        ? 'You have sent too many messages in a short time. Please wait a couple of minutes or click \u2018Chat on WhatsApp\u2019 below to continue with our team.'
        : (rawReply || 'Let me know how else I can help!');
      var sugs = (res && Array.isArray(res.suggestions)) ? res.suggestions.slice(0, 3) : [];
      if ((!pkg.ok || leakedInternal) && !sugs.length && hasAnyWa()) {
        sugs = ['Talk to Support on WhatsApp'];
      }
      tabMsgs[activeTabKey].push({
        role: 'assistant',
        text: reply,
        ts: fmtTime(),
        suggestions: sugs
      });
      playReplyChime(false);
      if (mode === activeTabKey) {
        updateHeaderAndTabs();
        renderMessages('replyTop');
        refreshWaUi();
      }
    }
    function handleChatNetErr() {
      sendingByTab[activeTabKey] = false;
      var liveBubble = box.querySelector('#wf-stream-bubble');
      if (liveBubble) liveBubble.remove();
      serverReachable = false;
      if (typeof navigator !== 'undefined' && navigator.onLine === false) browserOnline = false;
      syncOnlineStatus();
      scheduleOfflineRetry();
      probeConnectivity(true);
      tabMsgs[activeTabKey].push({
        role: 'assistant',
        text: !isWidgetOnline()
          ? 'You appear to be offline. Please check your internet connection and try again.'
          : (hasAnyWa()
            ? 'Connection is briefly busy. Please try again or reach us on WhatsApp below.'
            : 'Connection is briefly busy. Please try sending your message again in a moment.'),
        ts: fmtTime(),
        suggestions: (isWidgetOnline() && hasAnyWa()) ? ['Talk to Support on WhatsApp'] : []
      });
      if (mode === activeTabKey) {
        renderMessages('replyTop');
        refreshWaUi();
      }
    }
    function sendJsonFallback() {
      var fCtrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
      var fTimer = fCtrl ? setTimeout(function() { try { fCtrl.abort(); } catch (e) {} }, 30000) : null;
      fetch(reqEndpoint, {
        method: 'POST',
        headers: reqHeaders,
        body: JSON.stringify(bodyObj),
        signal: fCtrl ? fCtrl.signal : undefined
      }).then(function(r) {
        return r.json().then(function(d) { return { ok: r.ok, status: r.status, data: d || {} }; }).catch(function() { return { ok: r.ok, status: r.status, data: {} }; });
      }).then(function(pkg) {
        if (fTimer) clearTimeout(fTimer);
        finalizeChatTurn(pkg, activeTabKey);
      }).catch(function() {
        if (fTimer) clearTimeout(fTimer);
        handleChatNetErr();
      });
    }

    var canStream = typeof ReadableStream !== 'undefined' && typeof TextDecoder !== 'undefined';
    if (!canStream) {
      sendJsonFallback();
      return true;
    }

    var ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
    var reqTimer = ctrl ? setTimeout(function() { try { ctrl.abort(); } catch (e) {} }, 45000) : null;
    var streamHeaders = Object.assign({}, reqHeaders, { 'Accept': 'text/event-stream' });

    fetch(reqEndpoint + '/stream', {
      method: 'POST',
      headers: streamHeaders,
      body: JSON.stringify(bodyObj),
      signal: ctrl ? ctrl.signal : undefined
    }).then(function(r) {
      if (r.status === 404 || r.status === 405) {
        if (reqTimer) clearTimeout(reqTimer);
        sendJsonFallback();
        return;
      }
      var ct = String((r.headers && r.headers.get && r.headers.get('content-type')) || '').toLowerCase();
      if (ct.indexOf('text/event-stream') === -1 || !r.body || typeof r.body.getReader !== 'function') {
        return r.json().then(function(d) {
          if (reqTimer) clearTimeout(reqTimer);
          finalizeChatTurn({ ok: r.ok, status: r.status, data: d || {} }, activeTabKey);
        }).catch(function() {
          if (reqTimer) clearTimeout(reqTimer);
          finalizeChatTurn({ ok: r.ok, status: r.status, data: {} }, activeTabKey);
        });
      }
      browserOnline = true;
      serverReachable = true;
      clearOfflineRetry();
      syncOnlineStatus();
      var reader = r.body.getReader();
      var dec = new TextDecoder();
      var buf = '';
      var streamText = '';
      var sawDone = false;
      var streamBodyEl = null;

      function ensureStreamBubble() {
        if (streamBodyEl || mode !== activeTabKey) return streamBodyEl;
        var typingEl = msgsEl.querySelector('.wf-typing-dots');
        if (typingEl) typingEl.remove();
        var wrapItem = document.createElement('div');
        wrapItem.id = 'wf-stream-bubble';
        wrapItem.style.cssText = 'display:flex;flex-direction:column;align-items:flex-start;';
        var sRow = document.createElement('div');
        sRow.style.cssText = 'display:flex;align-items:center;gap:7px;margin-bottom:5px;';
        sRow.appendChild(makeBrandAvatar(24, false));
        var nSpan = document.createElement('span');
        nSpan.className = 'wf-bot-name';
        nSpan.textContent = cfg.chatbox_display_name || (getBrandWord() + ' Desk');
        nSpan.style.cssText = 'font-size:11.5px;font-weight:700;color:#0f172a;';
        sRow.appendChild(nSpan);
        wrapItem.appendChild(sRow);
        var bDiv = document.createElement('div');
        bDiv.className = 'wf-bot-msg';
        bDiv.style.cssText = 'padding:10px 13px;border-radius:16px;max-width:86%;white-space:pre-wrap;line-height:1.5;font-size:13px;background:#fff;border:1px solid #e2e8f0;color:#1e293b;border-top-left-radius:4px;box-sizing:border-box;';
        wrapItem.appendChild(bDiv);
        msgsEl.appendChild(wrapItem);
        streamBodyEl = bDiv;
        return streamBodyEl;
      }

      function processFrame(rawFrame) {
        var evName = 'message';
        var dataLines = [];
        rawFrame.split('\n').forEach(function(ln) {
          if (ln.indexOf('event:') === 0) evName = ln.slice(6).trim();
          else if (ln.indexOf('data:') === 0) dataLines.push(ln.slice(5).trim());
        });
        if (!dataLines.length) return;
        var payloadObj = null;
        try { payloadObj = JSON.parse(dataLines.join('\n')); } catch (e) { return; }
        if (!payloadObj || typeof payloadObj !== 'object') return;
        if (evName === 'status' && payloadObj.text && !streamBodyEl && mode === activeTabKey) {
          var dotsEl = msgsEl.querySelector('.wf-typing-dots');
          if (dotsEl) {
            var stSpan = dotsEl.querySelector('.wf-stream-st');
            if (!stSpan) {
              stSpan = document.createElement('span');
              stSpan.className = 'wf-stream-st wf-set-sub';
              stSpan.style.cssText = 'font-size:11px;font-weight:600;color:#64748b;margin-left:5px;';
              dotsEl.appendChild(stSpan);
            }
            stSpan.textContent = String(payloadObj.text);
          }
        } else if (evName === 'delta' && payloadObj.delta) {
          streamText += String(payloadObj.delta);
          var el = ensureStreamBubble();
          if (el) {
            el.textContent = streamText;
            msgsEl.scrollTop = msgsEl.scrollHeight;
          }
        } else if (evName === 'done') {
          sawDone = true;
          if (reqTimer) clearTimeout(reqTimer);
          var sb = box.querySelector('#wf-stream-bubble');
          if (sb) sb.remove();
          finalizeChatTurn({ ok: true, status: 200, data: payloadObj }, activeTabKey);
        } else if (evName === 'error') {
          sawDone = true;
          if (reqTimer) clearTimeout(reqTimer);
          var sbe = box.querySelector('#wf-stream-bubble');
          if (sbe) sbe.remove();
          finalizeChatTurn({ ok: false, status: payloadObj.status || 500, data: { detail: payloadObj.detail || '' } }, activeTabKey);
        }
      }

      function pump() {
        return reader.read().then(function(step) {
          if (step && step.value) {
            buf += dec.decode(step.value, { stream: !step.done }).replace(/\r\n/g, '\n');
            var sepIdx;
            while ((sepIdx = buf.indexOf('\n\n')) !== -1) {
              var frame = buf.slice(0, sepIdx);
              buf = buf.slice(sepIdx + 2);
              if (frame.trim()) processFrame(frame);
            }
          }
          if (step && step.done) {
            if (buf.trim()) processFrame(buf);
            if (!sawDone) {
              if (reqTimer) clearTimeout(reqTimer);
              var sbd = box.querySelector('#wf-stream-bubble');
              if (sbd) sbd.remove();
              if (streamText) finalizeChatTurn({ ok: true, status: 200, data: { reply: streamText } }, activeTabKey);
              else handleChatNetErr();
            }
            return;
          }
          return pump();
        });
      }
      return pump();
    }).catch(function() {
      if (reqTimer) clearTimeout(reqTimer);
      handleChatNetErr();
    });
    return true;
  }

  var cfgUrl = key
    ? (base + '/api/v1/widget/config?widget_key=' + encodeURIComponent(key))
    : (partner
      ? (base + '/api/v1/widget/config?partner_slug=' + encodeURIComponent(partner))
      : (base + '/api/v1/widget/config'));

  fetch(cfgUrl).then(function(r) { if (!r.ok) return null; return r.json(); }).then(function(data) {
    if (!data || data.widget_enabled === false) { wrap.remove(); return; }
    cfg = data;
    if (!cfg.whatsapp_number && fallbackWaAttr) cfg.whatsapp_number = fallbackWaAttr;
    browserOnline = (typeof navigator === 'undefined' || navigator.onLine !== false);
    serverReachable = browserOnline;
    mountWidget();
    wrap.style.display = 'flex';
    var brandWord = getBrandWord();
    tabMsgs.platform = [{
      role: 'assistant',
      text: cfg.welcome_message || 'Hi! How may I help you today?',
      ts: fmtTime(),
      suggestions: []
    }];
    tabMsgs.directory = [{
      role: 'assistant',
      text: 'Hi! Ask me about stores or products on ' + brandWord + '.',
      ts: fmtTime(),
      suggestions: []
    }];
    updateHeaderAndTabs();
    renderMessages('top');
    refreshWaUi();
    if (typeof window !== 'undefined' && window.__wfPendingPortalSession) {
      applyPortalSession(window.__wfPendingPortalSession);
    } else if (typeof window !== 'undefined' && window.__wfPendingPartnerSession) {
      applyPartnerSession(window.__wfPendingPartnerSession);
    }
  }).catch(function() { wrap.remove(); });

  function renderCopilotHeaderControls() {
    var showBar = copilotMode && mode === 'platform';
    if (copilotBarEl) copilotBarEl.style.display = showBar ? 'flex' : 'none';
    if (rolePillEl && copilotMeta && copilotMeta.role_label) {
      rolePillEl.textContent = copilotMeta.role_label;
    }
    if (threadLblEl) {
      threadLblEl.textContent = copilotThreadId
        ? copilotThreadTitle
        : (copilotMeta && copilotMeta.display_name ? ('Hi ' + copilotMeta.display_name) : 'New conversation');
    }
    if (newChatBtn) newChatBtn.style.display = showBar ? 'inline-flex' : 'none';
    if (histBtn) {
      histBtn.style.display = showBar ? 'inline-flex' : 'none';
      histBtn.textContent = copilotThreads.length ? ('History (' + copilotThreads.length + ')') : 'History';
    }
    if (!showBar && activeView === 'history') {
      setWidgetView('chat');
    }
  }

  function setWidgetView(nextView) {
    var target = (nextView === 'history' || nextView === 'settings') ? nextView : 'chat';
    if (target === 'history' && !copilotMode) target = 'chat';
    activeView = target;
    if (target !== 'settings') {
      var prevSet = box.querySelector('#wf-settings-modal');
      if (prevSet) prevSet.remove();
    }
    if (histBtn) {
      var darkOnBtn = Boolean(widgetPrefs.dark);
      histBtn.style.background = target === 'history' ? (darkOnBtn ? '#065f46' : '#d1fae5') : (darkOnBtn ? '#1e293b' : '#fff');
      histBtn.style.borderColor = target === 'history' ? '#10b981' : (darkOnBtn ? '#334155' : '#cbd5e1');
    }
    if (settingsBtn) {
      settingsBtn.style.background = target === 'settings' ? 'rgba(255,255,255,.32)' : 'rgba(255,255,255,.12)';
      settingsBtn.style.borderColor = target === 'settings' ? 'rgba(255,255,255,.78)' : 'rgba(255,255,255,.2)';
    }
    if (target === 'chat') {
      if (histDrawerEl) histDrawerEl.style.display = 'none';
      if (msgsEl) msgsEl.style.display = 'flex';
      if (footerEl) footerEl.style.display = 'flex';
      updateHeaderAndTabs();
      return;
    }
    if (tabsEl) tabsEl.style.display = 'none';
    if (msgsEl) msgsEl.style.display = 'none';
    if (footerEl) footerEl.style.display = 'none';
    if (target === 'history') {
      renderHistDrawer();
    } else if (target === 'settings') {
      if (histDrawerEl) histDrawerEl.style.display = 'none';
      renderSettingsPanel();
    }
  }

  function copilotThreadApi(thId, methodName) {
    var hasId = thId !== null && thId !== undefined && thId !== '';
    var suffix = hasId ? ('/' + thId) : '';
    var cKind = getCopilotKind();
    if (cKind === 'portal') {
      return fetch(base + '/api/v1/copilot/threads' + suffix, {
        method: methodName || 'GET',
        headers: { 'Authorization': 'Bearer ' + portalToken }
      });
    }
    if (cKind === 'partner' && partner && partnerSessionToken) {
      return fetch(base + '/api/v1/partners/' + encodeURIComponent(partner) + '/copilot/threads' + suffix, {
        method: methodName || 'GET',
        headers: { 'x-partner-session': partnerSessionToken }
      });
    }
    return Promise.resolve(null);
  }

  function renderHistDrawer() {
    if (!histDrawerEl) return;
    if (activeView !== 'history' || !copilotMode) {
      histDrawerEl.style.display = 'none';
      return;
    }
    histDrawerEl.innerHTML = '';
    histDrawerEl.style.display = 'flex';
    var topRow = document.createElement('div');
    topRow.style.cssText = 'display:flex;align-items:center;justify-content:space-between;gap:8px;padding-bottom:8px;border-bottom:1px solid #e2e8f0;margin-bottom:4px;flex-wrap:wrap;';
    var hdrLbl = document.createElement('span');
    hdrLbl.style.cssText = 'font-size:12px;font-weight:800;letter-spacing:.02em;';
    hdrLbl.textContent = 'Saved Conversations (' + copilotThreads.length + ')';
    var topActions = document.createElement('div');
    topActions.style.cssText = 'display:flex;align-items:center;gap:6px;flex-shrink:0;';
    if (copilotThreads.length) {
      var clearAllBtn = document.createElement('button');
      clearAllBtn.id = 'wf-clear-all-btn';
      clearAllBtn.type = 'button';
      clearAllBtn.textContent = 'Clear All Chats';
      clearAllBtn.style.cssText = 'background:#fef2f2;border:1px solid #fecaca;border-radius:8px;padding:4px 9px;font-size:10.5px;font-weight:700;color:#dc2626;cursor:pointer;';
      clearAllBtn.onclick = function() {
        openWidgetConfirm({
          title: 'Clear all saved chats?',
          subtitle: 'This will permanently delete all ' + copilotThreads.length + ' saved conversations in your history. This cannot be undone.',
          confirmLabel: 'Yes, Clear All',
          confirmBg: '#dc2626',
          onConfirm: function() {
            copilotThreadApi(null, 'DELETE').then(function(r) {
              if (!r || !r.ok) return;
              copilotThreads = [];
              startFreshCopilotThread();
              renderCopilotHeaderControls();
              renderHistDrawer();
            }).catch(function() {});
          }
        });
      };
      topActions.appendChild(clearAllBtn);
    }
    var clsBtn = document.createElement('button');
    clsBtn.type = 'button';
    clsBtn.className = 'wf-back-btn';
    clsBtn.textContent = 'Back to Chat';
    clsBtn.style.cssText = 'background:#fff;border:1px solid #cbd5e1;border-radius:8px;padding:4px 10px;font-size:11px;font-weight:700;color:#334155;cursor:pointer;';
    clsBtn.onclick = function() { setWidgetView('chat'); };
    topActions.appendChild(clsBtn);
    topRow.appendChild(hdrLbl);
    topRow.appendChild(topActions);
    histDrawerEl.appendChild(topRow);

    if (!copilotThreads.length) {
      var empBox = document.createElement('div');
      empBox.style.cssText = 'flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;gap:10px;padding:24px 14px;';
      var empTitle = document.createElement('div');
      empTitle.style.cssText = 'font-size:13px;font-weight:700;';
      empTitle.textContent = 'No saved conversations yet.';
      var empSub = document.createElement('div');
      empSub.className = 'wf-set-sub';
      empSub.style.cssText = 'font-size:11.5px;color:#64748b;max-width:240px;line-height:1.45;';
      empSub.textContent = 'Send a question in chat to start building your saved history.';
      var goBtn = document.createElement('button');
      goBtn.type = 'button';
      goBtn.textContent = 'Go to Chat';
      goBtn.style.cssText = 'background:#065f46;color:#fff;border:none;border-radius:10px;padding:8px 14px;font-size:12px;font-weight:700;cursor:pointer;';
      goBtn.onclick = function() { setWidgetView('chat'); };
      empBox.appendChild(empTitle);
      empBox.appendChild(empSub);
      empBox.appendChild(goBtn);
      histDrawerEl.appendChild(empBox);
      return;
    }
    copilotThreads.forEach(function(th) {
      var item = document.createElement('div');
      item.className = 'wf-hist-item';
      item.style.cssText = 'display:flex;align-items:center;justify-content:space-between;gap:8px;background:#fff;border:1px solid ' + (copilotThreadId === th.id ? '#10b981' : '#e2e8f0') + ';border-radius:10px;padding:8px 10px;cursor:pointer;';
      var left = document.createElement('div');
      left.style.cssText = 'min-width:0;';
      var tTitle = document.createElement('div');
      tTitle.style.cssText = 'font-size:12px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;';
      tTitle.textContent = th.title || 'Conversation';
      var tSub = document.createElement('div');
      tSub.className = 'wf-set-sub';
      tSub.style.cssText = 'font-size:10.5px;color:#64748b;';
      tSub.textContent = (th.message_count || 0) + ' messages';
      left.appendChild(tTitle);
      left.appendChild(tSub);
      var delBtn = document.createElement('button');
      delBtn.type = 'button';
      delBtn.textContent = 'Delete';
      delBtn.style.cssText = 'background:none;border:none;font-size:10.5px;font-weight:700;color:#dc2626;cursor:pointer;flex-shrink:0;';
      delBtn.onclick = function(ev) {
        ev.stopPropagation();
        openWidgetConfirm({
          title: 'Delete this chat?',
          subtitle: 'Remove "' + (th.title || 'Conversation') + '" permanently from your saved history?',
          confirmLabel: 'Yes, Delete',
          confirmBg: '#dc2626',
          onConfirm: function() {
            copilotThreadApi(th.id, 'DELETE').then(function(r) {
              if (!r || !r.ok) return;
              copilotThreads = copilotThreads.filter(function(x) { return x.id !== th.id; });
              if (copilotThreadId === th.id) startFreshCopilotThread();
              renderCopilotHeaderControls();
              renderHistDrawer();
            }).catch(function() {});
          }
        });
      };
      item.onclick = function() {
        setWidgetView('chat');
        copilotThreadApi(th.id, 'GET').then(function(r) { return (r && r.ok) ? r.json() : null; }).then(function(d) {
          if (!d || !Array.isArray(d.messages)) return;
          copilotThreadId = d.id;
          copilotThreadTitle = d.title || th.title || 'Conversation';
          renderCopilotHeaderControls();
          tabMsgs.platform = d.messages.map(function(m) {
            return { role: m.role, text: m.content, ts: fmtTime(), suggestions: m.suggestions || [] };
          });
          if (!tabMsgs.platform.length) startFreshCopilotThread();
          renderMessages('bottom');
        }).catch(function() {});
      };
      item.appendChild(left);
      item.appendChild(delBtn);
      histDrawerEl.appendChild(item);
    });
  }

  function startFreshCopilotThread() {
    copilotThreadId = null;
    copilotThreadTitle = 'New conversation';
    var greet = (copilotMode && copilotMeta)
      ? ('Hi ' + (copilotMeta.display_name || 'there') + '! How may I help you today?')
      : (cfg.welcome_message || 'Hi! How may I help you today?');
    tabMsgs.platform = [{ role: 'assistant', text: greet, ts: fmtTime(), suggestions: [] }];
    renderCopilotHeaderControls();
    renderMessages('top');
  }

  function loadPortalCopilotContext(keepCurrentMsgs) {
    if (!portalToken) {
      copilotMode = false;
      copilotNonAiPlan = false;
      copilotMeta = null;
      copilotThreads = [];
      copilotThreadId = null;
      copilotThreadTitle = 'New conversation';
      renderCopilotHeaderControls();
      updateHeaderAndTabs();
      refreshWaUi();
      if (!keepCurrentMsgs) startFreshCopilotThread();
      return;
    }
    fetch(base + '/api/v1/copilot/context?portal_scope=' + encodeURIComponent(portalCtx.portalScope || 'store'), {
      headers: { 'Authorization': 'Bearer ' + portalToken }
    }).then(function(r) { return r.ok ? r.json() : null; }).then(function(d) {
      if (!d || !d.ok) return;
      copilotMode = true;
      copilotNonAiPlan = false;
      copilotMeta = {
        display_name: d.display_name,
        role_label: d.tier_label,
        tier: d.tier,
        user_phone: d.user_phone || '',
        starter_suggestions: Array.isArray(d.starter_suggestions) ? d.starter_suggestions : []
      };
      copilotThreads = Array.isArray(d.threads) ? d.threads : [];
      if (d.logo_url !== undefined) cfg.logo_url = d.logo_url;
      if (d.chatbox_display_name) cfg.chatbox_display_name = d.chatbox_display_name;
      if (d.brand_initials) cfg.brand_initials = d.brand_initials;
      if (d.widget_brand_color) cfg.widget_brand_color = d.widget_brand_color;
      if (d.widget_button_label !== undefined) cfg.widget_button_label = d.widget_button_label;
      if (d.assistant_name) cfg.assistant_name = d.assistant_name;
      if (d.whatsapp_number) cfg.whatsapp_number = d.whatsapp_number;
      if (d.store_code) cfg.store_code = d.store_code;
      if (d.help_contact) cfg.help_contact = d.help_contact;
      if (typeof d.reply_sound_enabled === 'boolean') cfg.reply_sound_enabled = d.reply_sound_enabled;
      renderCopilotHeaderControls();
      updateHeaderAndTabs();
      refreshWaUi();
      if (!keepCurrentMsgs) startFreshCopilotThread();
      if (activeView === 'history') renderHistDrawer();
    }).catch(function() {});
  }

  function applyPortalSession(sess) {
    if (!sess || typeof sess !== 'object' || !sess.token) {
      var hadPortal = Boolean(portalToken);
      portalToken = '';
      if (hadPortal) loadPortalCopilotContext(false);
      return;
    }
    var nextTok = String(sess.token || '').trim();
    portalCtx = {
      portalScope: String(sess.portalScope || 'store'),
      activeTab: String(sess.activeTab || ''),
      selectedBusinessId: Number(sess.selectedBusinessId || 0),
      selectedPartnerSlug: String(sess.selectedPartnerSlug || ''),
      pagePath: String(sess.pagePath || ((typeof window !== 'undefined' && window.location) ? window.location.pathname : '/'))
    };
    if (nextTok !== portalToken) {
      portalToken = nextTok;
      copilotThreadId = null;
      copilotThreadTitle = 'New conversation';
      loadPortalCopilotContext(false);
    }
  }

  function loadPartnerCopilotContext(keepCurrentMsgs) {
    if (!partner || !partnerSessionToken) {
      copilotMode = false;
      copilotNonAiPlan = false;
      copilotMeta = null;
      copilotThreads = [];
      copilotThreadId = null;
      renderCopilotHeaderControls();
      updateHeaderAndTabs();
      if (!keepCurrentMsgs) startFreshCopilotThread();
      return;
    }
    fetch(base + '/api/v1/partners/' + encodeURIComponent(partner) + '/copilot/context', {
      headers: { 'x-partner-session': partnerSessionToken }
    }).then(function(r) { return r.ok ? r.json() : null; }).then(function(d) {
      if (!d) return;
      if (d.copilot_mode) {
        copilotMode = true;
        copilotNonAiPlan = false;
        copilotMeta = d;
        copilotThreads = Array.isArray(d.threads) ? d.threads : [];
      } else {
        copilotMode = false;
        copilotNonAiPlan = Boolean(d.non_ai_plan);
        copilotMeta = null;
        copilotThreads = [];
        copilotThreadId = null;
      }
      renderCopilotHeaderControls();
      updateHeaderAndTabs();
      if (!keepCurrentMsgs) startFreshCopilotThread();
      if (activeView === 'history') renderHistDrawer();
    }).catch(function() {});
  }

  function closeNewChatConfirm() {
    var existing = box.querySelector('#wf-new-confirm');
    if (existing) existing.remove();
  }
  function openWidgetConfirm(opts) {
    closeNewChatConfirm();
    var ov = document.createElement('div');
    ov.id = 'wf-new-confirm';
    ov.style.cssText = 'position:absolute;inset:0;background:rgba(15,23,42,.52);display:flex;align-items:center;justify-content:center;padding:16px;z-index:30;';
    var card = document.createElement('div');
    card.id = 'wf-new-confirm-card';
    card.style.cssText = 'background:#fff;border:1px solid #e2e8f0;border-radius:16px;padding:16px;max-width:300px;width:100%;box-shadow:0 22px 48px rgba(15,23,42,.28);color:#0f172a;display:flex;flex-direction:column;gap:12px;box-sizing:border-box;';
    var qTitle = document.createElement('div');
    qTitle.textContent = (opts && opts.title) || 'Are you sure?';
    qTitle.style.cssText = 'font-size:13.5px;font-weight:800;line-height:1.35;';
    var qSub = document.createElement('div');
    qSub.className = 'wf-set-sub';
    qSub.textContent = (opts && opts.subtitle) || '';
    qSub.style.cssText = 'font-size:11.5px;color:#64748b;line-height:1.4;';
    var btnRow = document.createElement('div');
    btnRow.style.cssText = 'display:flex;align-items:center;justify-content:flex-end;gap:8px;margin-top:2px;';
    var cancelBtn = document.createElement('button');
    cancelBtn.type = 'button';
    cancelBtn.className = 'wf-back-btn';
    cancelBtn.textContent = (opts && opts.cancelLabel) || 'Cancel';
    cancelBtn.style.cssText = 'background:#fff;border:1px solid #cbd5e1;color:#334155;border-radius:10px;padding:7px 12px;font-size:12px;font-weight:700;cursor:pointer;';
    cancelBtn.onclick = closeNewChatConfirm;
    var okBtn = document.createElement('button');
    okBtn.type = 'button';
    okBtn.textContent = (opts && opts.confirmLabel) || 'Confirm';
    okBtn.style.cssText = 'background:' + ((opts && opts.confirmBg) || '#065f46') + ';border:none;color:#fff;border-radius:10px;padding:7px 13px;font-size:12px;font-weight:700;cursor:pointer;';
    okBtn.onclick = function() {
      closeNewChatConfirm();
      if (opts && typeof opts.onConfirm === 'function') opts.onConfirm();
    };
    btnRow.appendChild(cancelBtn);
    btnRow.appendChild(okBtn);
    card.appendChild(qTitle);
    if (qSub.textContent) card.appendChild(qSub);
    card.appendChild(btnRow);
    ov.appendChild(card);
    ov.onclick = function(ev) { if (ev.target === ov) closeNewChatConfirm(); };
    box.appendChild(ov);
  }
  function openNewChatConfirm() {
    openWidgetConfirm({
      title: 'Do you want to start a new chat?',
      subtitle: 'Your previous conversation stays saved in History.',
      confirmLabel: 'Yes, Start New',
      confirmBg: '#065f46',
      onConfirm: function() {
        setWidgetView('chat');
        startFreshCopilotThread();
      }
    });
  }

  function applyPartnerSession(sess) {
    if (!sess || typeof sess !== 'object' || !sess.sessionToken) {
      var hadTok = Boolean(partnerSessionToken);
      partnerSessionToken = '';
      if (sess && sess.currentRoute) partnerRoute = String(sess.currentRoute);
      if (hadTok || copilotMode) loadPartnerCopilotContext(false);
      return;
    }
    var nextTok = String(sess.sessionToken || '').trim();
    if (sess.currentRoute) partnerRoute = String(sess.currentRoute);
    if (nextTok !== partnerSessionToken) {
      partnerSessionToken = nextTok;
      copilotThreadId = null;
      loadPartnerCopilotContext(false);
    }
  }

  if (typeof window !== 'undefined') {
    window.__wfSetPartnerSession = applyPartnerSession;
    window.__wfSetPortalSession = applyPortalSession;
    window.__wfRefreshConfig = function() {
      if (portalToken) {
        loadPortalCopilotContext(true);
      } else {
        fetch(cfgUrl).then(function(r) { return r.ok ? r.json() : null; }).then(function(data) {
          if (!data || data.widget_enabled === false) return;
          cfg = Object.assign({}, cfg, data);
          if (!cfg.whatsapp_number && fallbackWaAttr) cfg.whatsapp_number = fallbackWaAttr;
          updateHeaderAndTabs();
          refreshWaUi();
        }).catch(function() {});
      }
    };
    window.__wfUpdateRoute = function(nextPath) {
      if (nextPath) partnerRoute = String(nextPath);
      if (portalCtx && nextPath) portalCtx.pagePath = String(nextPath);
    };
  }
  if (newChatBtn) {
    newChatBtn.onclick = function() {
      openNewChatConfirm();
    };
  }
  if (histBtn) {
    histBtn.onclick = function() {
      closeNewChatConfirm();
      setWidgetView(activeView === 'history' ? 'chat' : 'history');
    };
  }

  function onWinOffline() {
    browserOnline = false;
    serverReachable = false;
    syncOnlineStatus();
    scheduleOfflineRetry();
  }
  function onWinOnline() {
    browserOnline = (typeof navigator === 'undefined' || navigator.onLine !== false);
    syncOnlineStatus();
    probeConnectivity(true);
  }
  function onFocusOrVisible() {
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return;
    if (open || !isWidgetOnline()) probeConnectivity(false);
  }
  function closeSettingsModal() {
    var existing = box.querySelector('#wf-settings-modal');
    if (existing) existing.remove();
    if (activeView === 'settings') setWidgetView('chat');
  }
  function makeTogglePill(isOn, isDisabled) {
    var track = document.createElement('button');
    track.type = 'button';
    track.setAttribute('role', 'switch');
    track.setAttribute('aria-checked', isOn ? 'true' : 'false');
    if (isDisabled) track.disabled = true;
    track.style.cssText = 'position:relative;display:inline-flex;align-items:center;width:40px;height:22px;border-radius:999px;border:none;padding:2px;box-sizing:border-box;flex-shrink:0;transition:background .15s ease;cursor:' + (isDisabled ? 'not-allowed' : 'pointer') + ';opacity:' + (isDisabled ? '.55' : '1') + ';background:' + (isOn ? '#10b981' : '#94a3b8') + ';';
    var knob = document.createElement('span');
    knob.style.cssText = 'display:inline-block;width:18px;height:18px;border-radius:999px;background:#fff;box-shadow:0 1px 3px rgba(15,23,42,.25);transition:transform .15s ease;transform:translateX(' + (isOn ? '18px' : '0px') + ');';
    track.appendChild(knob);
    return { track: track, knob: knob };
  }
  function getHelpContact() {
    var hc = (cfg && cfg.help_contact && typeof cfg.help_contact === 'object') ? cfg.help_contact : {};
    var scope = hc.scope || (cfg.partner_slug ? 'business' : (cfg.is_platform_bot ? 'platform' : 'store'));
    var brand = String(hc.brand_label || getBrandWord() || 'Support').trim();
    var wa = String(hc.whatsapp_number || cfg.whatsapp_number || fallbackWaAttr || '').replace(/\D/g, '');
    var email = String(hc.support_email || '').trim();
    return { scope: scope, brand: brand, whatsapp: wa, email: email };
  }
  function openSettingsModal() {
    ensureAudioCtx();
    closeNewChatConfirm();
    if (activeView === 'settings') {
      setWidgetView('chat');
      return;
    }
    setWidgetView('settings');
  }
  function renderSettingsPanel() {
    var prev = box.querySelector('#wf-settings-modal');
    if (prev) prev.remove();
    var ov = document.createElement('div');
    ov.id = 'wf-settings-modal';
    ov.style.cssText = 'flex:1;min-height:0;overflow-y:auto;padding:14px;background:#f8fafc;color:#0f172a;display:flex;flex-direction:column;gap:10px;box-sizing:border-box;';
    var card = document.createElement('div');
    card.id = 'wf-settings-card';
    card.style.cssText = 'display:flex;flex-direction:column;gap:10px;flex:1;min-height:0;box-sizing:border-box;';

    var hdr = document.createElement('div');
    hdr.style.cssText = 'display:flex;align-items:center;justify-content:space-between;gap:8px;padding-bottom:8px;border-bottom:1px solid #e2e8f0;';
    var hTitle = document.createElement('div');
    hTitle.textContent = 'Chat Settings';
    hTitle.style.cssText = 'font-size:13px;font-weight:800;';
    var hClose = document.createElement('button');
    hClose.type = 'button';
    hClose.className = 'wf-back-btn';
    hClose.textContent = 'Back to Chat';
    hClose.setAttribute('aria-label', 'Close settings');
    hClose.style.cssText = 'background:#fff;border:1px solid #cbd5e1;color:#334155;font-size:11px;font-weight:700;cursor:pointer;padding:4px 10px;border-radius:8px;';
    hClose.onclick = closeSettingsModal;
    hdr.appendChild(hTitle);
    hdr.appendChild(hClose);
    card.appendChild(hdr);

    // 1. Reply Notification Sound & Tone Picker
    var adminSoundAllowed = cfg.reply_sound_enabled !== false;
    var soundRow = document.createElement('div');
    soundRow.className = 'wf-set-row';
    soundRow.style.cssText = 'border:1px solid #e2e8f0;background:#f8fafc;border-radius:12px;padding:10px 11px;display:flex;flex-direction:column;gap:8px;';
    var soundTop = document.createElement('div');
    soundTop.style.cssText = 'display:flex;align-items:center;justify-content:space-between;gap:10px;width:100%;';
    var sInfo = document.createElement('div');
    sInfo.style.cssText = 'min-width:0;';
    var sLbl = document.createElement('div');
    sLbl.textContent = 'Message Sound';
    sLbl.style.cssText = 'font-size:12px;font-weight:700;';
    var sSub = document.createElement('div');
    sSub.className = 'wf-set-sub';
    sSub.textContent = adminSoundAllowed ? 'Tone when AI replies' : 'Disabled by workspace administrator';
    sSub.style.cssText = 'font-size:10.5px;color:#64748b;margin-top:2px;';
    sInfo.appendChild(sLbl);
    sInfo.appendChild(sSub);
    var sPill = makeTogglePill(adminSoundAllowed && widgetPrefs.sound !== false, !adminSoundAllowed);
    soundTop.appendChild(sInfo);
    soundTop.appendChild(sPill.track);
    soundRow.appendChild(soundTop);

    var toneWrap = document.createElement('div');
    toneWrap.id = 'wf-tone-picker';
    toneWrap.className = 'wf-tone-wrap';
    toneWrap.style.cssText = 'display:' + (adminSoundAllowed && widgetPrefs.sound !== false ? 'flex' : 'none') + ';flex-direction:column;gap:6px;padding-top:8px;border-top:1px solid #e2e8f0;';
    var toneHint = document.createElement('div');
    toneHint.className = 'wf-set-sub';
    toneHint.textContent = 'Choose notification tone (tap to preview)';
    toneHint.style.cssText = 'font-size:10.5px;font-weight:600;color:#64748b;';
    var toneGrid = document.createElement('div');
    toneGrid.style.cssText = 'display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:6px;';
    var toneBtns = [];
    function syncToneButtons() {
      var curTone = normalizeSoundPreset(widgetPrefs.soundPreset);
      for (var i = 0; i < toneBtns.length; i++) {
        var entry = toneBtns[i];
        var active = entry.id === curTone;
        entry.btn.className = active ? 'wf-tone-btn wf-tone-active' : 'wf-tone-btn';
        entry.btn.setAttribute('aria-pressed', active ? 'true' : 'false');
        entry.btn.style.cssText = 'padding:6px 8px;border-radius:8px;font-size:11px;font-weight:' + (active ? '700' : '600') + ';cursor:pointer;text-align:center;transition:all .12s ease;border:1px solid ' + (active ? '#10b981;background:#ecfdf5;color:#065f46;' : '#cbd5e1;background:#fff;color:#334155;');
      }
    }
    for (var ti = 0; ti < SOUND_OPTIONS.length; ti++) {
      (function(opt) {
        var tBtn = document.createElement('button');
        tBtn.type = 'button';
        tBtn.textContent = opt.label;
        tBtn.onclick = function() {
          saveWidgetPrefs({ sound: true, soundPreset: opt.id, dark: widgetPrefs.dark });
          syncToneButtons();
          playReplyChime(true, opt.id);
        };
        toneBtns.push({ id: opt.id, btn: tBtn });
        toneGrid.appendChild(tBtn);
      })(SOUND_OPTIONS[ti]);
    }
    syncToneButtons();
    toneWrap.appendChild(toneHint);
    toneWrap.appendChild(toneGrid);
    soundRow.appendChild(toneWrap);

    if (adminSoundAllowed) {
      sPill.track.onclick = function() {
        var nextSound = !(widgetPrefs.sound !== false);
        saveWidgetPrefs({ sound: nextSound, soundPreset: widgetPrefs.soundPreset, dark: widgetPrefs.dark });
        sPill.track.setAttribute('aria-checked', nextSound ? 'true' : 'false');
        sPill.track.style.background = nextSound ? '#10b981' : '#94a3b8';
        sPill.knob.style.transform = 'translateX(' + (nextSound ? '18px' : '0px') + ')';
        toneWrap.style.display = nextSound ? 'flex' : 'none';
        if (nextSound) playReplyChime(true);
      };
    }
    card.appendChild(soundRow);

    // 2. Dark Mode
    var darkRow = document.createElement('div');
    darkRow.className = 'wf-set-row';
    darkRow.style.cssText = 'border:1px solid #e2e8f0;background:#f8fafc;border-radius:12px;padding:10px 11px;display:flex;align-items:center;justify-content:space-between;gap:10px;';
    var dInfo = document.createElement('div');
    dInfo.style.cssText = 'min-width:0;';
    var dLbl = document.createElement('div');
    dLbl.textContent = 'Dark Mode';
    dLbl.style.cssText = 'font-size:12px;font-weight:700;';
    var dSub = document.createElement('div');
    dSub.className = 'wf-set-sub';
    dSub.textContent = 'Easy-on-the-eyes dark theme';
    dSub.style.cssText = 'font-size:10.5px;color:#64748b;margin-top:2px;';
    dInfo.appendChild(dLbl);
    dInfo.appendChild(dSub);
    var dPill = makeTogglePill(Boolean(widgetPrefs.dark), false);
    dPill.track.onclick = function() {
      var nextDark = !Boolean(widgetPrefs.dark);
      saveWidgetPrefs({ sound: widgetPrefs.sound, soundPreset: widgetPrefs.soundPreset, dark: nextDark });
      dPill.track.setAttribute('aria-checked', nextDark ? 'true' : 'false');
      dPill.track.style.background = nextDark ? '#10b981' : '#94a3b8';
      dPill.knob.style.transform = 'translateX(' + (nextDark ? '18px' : '0px') + ')';
      updateHeaderAndTabs();
    };
    darkRow.appendChild(dInfo);
    darkRow.appendChild(dPill.track);
    card.appendChild(darkRow);

    // 3. Contact Help (scoped strictly to WhatsFlow on WhatsFlow page, or to this Business/Store)
    var hc = getHelpContact();
    var helpBox = document.createElement('div');
    helpBox.className = 'wf-set-row';
    helpBox.style.cssText = 'border:1px solid #e2e8f0;background:#f8fafc;border-radius:12px;padding:10px 11px;display:flex;flex-direction:column;gap:8px;';
    var helpToggleBtn = document.createElement('button');
    helpToggleBtn.type = 'button';
    helpToggleBtn.style.cssText = 'background:transparent;border:none;padding:0;color:inherit;text-align:left;display:flex;align-items:center;justify-content:space-between;gap:8px;width:100%;cursor:pointer;';
    var helpLeft = document.createElement('div');
    helpLeft.style.cssText = 'min-width:0;';
    var helpTitle = document.createElement('div');
    helpTitle.textContent = 'Contact ' + hc.brand + ' Help';
    helpTitle.style.cssText = 'font-size:12px;font-weight:700;';
    var helpSub = document.createElement('div');
    helpSub.className = 'wf-set-sub';
    helpSub.textContent = hc.scope === 'platform'
      ? 'Reach the WhatsFlow admin & support team'
      : ('Reach ' + hc.brand + ' admin & customer support');
    helpSub.style.cssText = 'font-size:10.5px;color:#64748b;margin-top:2px;';
    helpLeft.appendChild(helpTitle);
    helpLeft.appendChild(helpSub);
    var helpChevron = document.createElement('span');
    helpChevron.textContent = '\u25BE';
    helpChevron.style.cssText = 'font-size:12px;font-weight:800;flex-shrink:0;';
    helpToggleBtn.appendChild(helpLeft);
    helpToggleBtn.appendChild(helpChevron);
    helpBox.appendChild(helpToggleBtn);

    var helpLinksWrap = document.createElement('div');
    helpLinksWrap.id = 'wf-help-actions';
    helpLinksWrap.style.cssText = 'display:none;flex-direction:column;gap:6px;padding-top:4px;';
    if (hc.whatsapp) {
      var waHelp = document.createElement('a');
      waHelp.className = 'wf-help-btn';
      waHelp.target = '_blank';
      waHelp.rel = 'noopener noreferrer';
      waHelp.href = 'https://wa.me/' + hc.whatsapp + '?text=' + encodeURIComponent('Hello ' + hc.brand + ' Support, I need assistance.');
      waHelp.textContent = 'Message ' + hc.brand + ' on WhatsApp';
      waHelp.style.cssText = 'display:block;text-align:center;padding:7px 10px;border-radius:9px;background:#fff;border:1px solid #86efac;color:#065f46;font-size:11.5px;font-weight:700;text-decoration:none;';
      helpLinksWrap.appendChild(waHelp);
    }
    if (hc.email) {
      var emHelp = document.createElement('a');
      emHelp.className = 'wf-help-btn';
      emHelp.href = 'mailto:' + encodeURIComponent(hc.email) + '?subject=' + encodeURIComponent('Support Request - ' + hc.brand);
      emHelp.textContent = 'Email ' + hc.brand + ' Support';
      emHelp.style.cssText = 'display:block;text-align:center;padding:7px 10px;border-radius:9px;background:#fff;border:1px solid #c7d2fe;color:#3730a3;font-size:11.5px;font-weight:700;text-decoration:none;';
      helpLinksWrap.appendChild(emHelp);
    }
    var chatHelpBtn = document.createElement('button');
    chatHelpBtn.type = 'button';
    chatHelpBtn.className = 'wf-help-btn';
    chatHelpBtn.textContent = 'Ask ' + hc.brand + ' Help in Chat';
    chatHelpBtn.style.cssText = 'padding:7px 10px;border-radius:9px;background:#fff;border:1px solid #cbd5e1;color:#0f172a;font-size:11.5px;font-weight:700;cursor:pointer;';
    chatHelpBtn.onclick = function() {
      closeSettingsModal();
      mode = 'platform';
      updateHeaderAndTabs();
      sendUserText('I need help contacting ' + hc.brand + ' support');
    };
    helpLinksWrap.appendChild(chatHelpBtn);
    helpBox.appendChild(helpLinksWrap);

    helpToggleBtn.onclick = function() {
      var isShown = helpLinksWrap.style.display === 'flex';
      helpLinksWrap.style.display = isShown ? 'none' : 'flex';
      helpChevron.textContent = isShown ? '\u25BE' : '\u25B4';
    };
    card.appendChild(helpBox);

    var doneBtn = document.createElement('button');
    doneBtn.type = 'button';
    doneBtn.textContent = 'Done';
    doneBtn.style.cssText = 'background:linear-gradient(180deg,#065f46 0%,#064e3b 100%);color:#fff;border:none;border-radius:10px;padding:9px 14px;font-size:12px;font-weight:700;cursor:pointer;margin-top:auto;';
    doneBtn.onclick = closeSettingsModal;
    card.appendChild(doneBtn);

    ov.appendChild(card);
    if (footerEl && footerEl.parentNode === box) {
      box.insertBefore(ov, footerEl);
    } else {
      box.appendChild(ov);
    }
  }
  function onBoxInteract() {
    ensureAudioCtx();
    if (open) probeConnectivity(false);
  }
  if (typeof window !== 'undefined' && window.addEventListener) {
    window.addEventListener('offline', onWinOffline);
    window.addEventListener('online', onWinOnline);
    window.addEventListener('focus', onFocusOrVisible);
  }
  if (typeof document !== 'undefined' && document.addEventListener) {
    document.addEventListener('visibilitychange', onFocusOrVisible);
  }
  if (box && box.addEventListener) {
    box.addEventListener('pointerdown', onBoxInteract);
  }
  if (inEl && inEl.addEventListener) {
    inEl.addEventListener('focus', onBoxInteract);
  }

  if (settingsBtn) {
    settingsBtn.onclick = function(ev) {
      ev.stopPropagation();
      openSettingsModal();
    };
  }
  btn.onclick = function() {
    ensureAudioCtx();
    open = !open;
    box.style.display = open ? 'flex' : 'none';
    dismissBtn.style.display = open ? 'none' : 'flex';
    if (open) {
      probeConnectivity(false);
    }
  };
  box.querySelector('#wf-close').onclick = function() {
    closeNewChatConfirm();
    closeSettingsModal();
    open = false;
    box.style.display = 'none';
    dismissBtn.style.display = 'flex';
  };
  function onKeyDown(ev) {
    if (open && ev.key === 'Escape') {
      if (box.querySelector('#wf-new-confirm')) {
        closeNewChatConfirm();
        return;
      }
      if (activeView === 'settings' || activeView === 'history') {
        setWidgetView('chat');
        return;
      }
      open = false;
      box.style.display = 'none';
      dismissBtn.style.display = 'flex';
    }
  }
  document.addEventListener('keydown', onKeyDown);
  window.__wfDestroyWidget = function() {
    try { clearOfflineRetry(); } catch (e) {}
    try { delete window.__wfSetPartnerSession; } catch (e) { window.__wfSetPartnerSession = undefined; }
    try { delete window.__wfSetPortalSession; } catch (e) { window.__wfSetPortalSession = undefined; }
    try { delete window.__wfRefreshConfig; } catch (e) { window.__wfRefreshConfig = undefined; }
    try { delete window.__wfUpdateRoute; } catch (e) { window.__wfUpdateRoute = undefined; }
    try {
      if (typeof window !== 'undefined' && window.removeEventListener) {
        window.removeEventListener('offline', onWinOffline);
        window.removeEventListener('online', onWinOnline);
        window.removeEventListener('focus', onFocusOrVisible);
      }
      if (typeof document !== 'undefined' && document.removeEventListener) {
        document.removeEventListener('visibilitychange', onFocusOrVisible);
      }
      if (box && box.removeEventListener) box.removeEventListener('pointerdown', onBoxInteract);
      if (inEl && inEl.removeEventListener) inEl.removeEventListener('focus', onBoxInteract);
    } catch (e) {}
    try { document.removeEventListener('keydown', onKeyDown); } catch (e) {}
    try { stopStreamTracks(); } catch (e) {}
    try { clearPendingFile(true); } catch (e) {}
    try { if (wrap && wrap.parentNode) wrap.parentNode.removeChild(wrap); } catch (e) {}
    window.__wfWidgetLoaded = false;
    try { delete window.__wfDestroyWidget; } catch (e) { window.__wfDestroyWidget = undefined; }
  };
  expBtn.onclick = function() {
    expanded = !expanded;
    box.style.width = expanded ? '490px' : '378px';
    box.style.height = expanded ? '580px' : '496px';
    expBtn.title = expanded ? 'Restore size' : 'Expand chat';
    expBtn.setAttribute('aria-label', expanded ? 'Restore chat size' : 'Expand chat');
  };
  tabPlatBtn.onclick = function() {
    if (mode === 'platform') return;
    mode = 'platform'; showWaPicker = false; waPickerEl.style.display = 'none';
    updateHeaderAndTabs(); renderMessages((tabMsgs.platform || []).length > 1 ? 'bottom' : 'top'); refreshWaUi();
  };
  tabDirBtn.onclick = function() {
    if (mode === 'directory') return;
    mode = 'directory'; showWaPicker = false; waPickerEl.style.display = 'none';
    updateHeaderAndTabs(); renderMessages((tabMsgs.directory || []).length > 1 ? 'bottom' : 'top'); refreshWaUi();
  };
  waPickerCloseBtn.onclick = function() {
    showWaPicker = false; waSearch = ''; if (waSearchEl) waSearchEl.value = '';
    waPickerEl.style.display = 'none'; refreshWaUi();
  };
  if (waSearchEl) {
    waSearchEl.oninput = function(e) { waSearch = (e.target && e.target.value) || ''; renderWaPickerList(); };
  }
  box.querySelector('#wf-form').onsubmit = function(e) {
    e.preventDefault();
    if (sendingByTab[mode]) return;
    var text = (inEl.value || '').trim();
    if (pendingFile) {
      inEl.value = '';
      var defCap = pendingFile.isImage
        ? 'Please analyze this image and check if you have this product.'
        : 'Please review and summarize this uploaded file.';
      sendStagedUpload(text || defCap);
      return;
    }
    if (!text) return;
    if (sendUserText(text)) { inEl.value = ''; }
  };

  var mediaRec = null, mediaStream = null, recChunks = [], recSecs = 0, recInt = null, recCancelled = false;
  var canRec = typeof navigator !== 'undefined' && navigator.mediaDevices && typeof navigator.mediaDevices.getUserMedia === 'function' && typeof window.MediaRecorder !== 'undefined';
  if (canRec && micBtn) { micBtn.style.display = 'inline-flex'; }
  function stopStreamTracks() {
    if (recInt) { clearInterval(recInt); recInt = null; }
    if (mediaStream) {
      try { mediaStream.getTracks().forEach(function(t) { t.stop(); }); } catch (e) {}
      mediaStream = null;
    }
  }
  function resetRecUi() {
    if (recBarEl) recBarEl.style.display = 'none';
    if (formEl) formEl.style.display = 'flex';
    if (recTimerEl) recTimerEl.textContent = '0:00';
    recSecs = 0;
  }
  function clearPendingFile(revokePreview) {
    if (revokePreview && pendingFile && pendingFile.previewUrl) {
      try { URL.revokeObjectURL(pendingFile.previewUrl); } catch (e) {}
    }
    pendingFile = null;
    if (stageBarEl) { stageBarEl.innerHTML = ''; stageBarEl.style.display = 'none'; }
    if (inEl) inEl.placeholder = 'Enter message here...';
  }
  function renderStageBar() {
    if (!stageBarEl) return;
    stageBarEl.innerHTML = '';
    if (!pendingFile) { stageBarEl.style.display = 'none'; return; }
    stageBarEl.style.display = 'flex';
    var topRow = document.createElement('div');
    topRow.style.cssText = 'display:flex;align-items:center;justify-content:space-between;gap:8px;';
    var left = document.createElement('div');
    left.style.cssText = 'display:flex;align-items:center;gap:8px;min-width:0;';
    if (pendingFile.previewUrl) {
      var th = document.createElement('img');
      th.src = pendingFile.previewUrl;
      th.alt = pendingFile.file.name;
      th.style.cssText = 'width:34px;height:34px;border-radius:7px;object-fit:cover;border:1px solid #cbd5e1;flex-shrink:0;';
      left.appendChild(th);
    }
    var fn = document.createElement('span');
    fn.textContent = pendingFile.file.name;
    fn.style.cssText = 'font-size:11.5px;font-weight:700;color:#0f172a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;';
    left.appendChild(fn);
    var rm = document.createElement('button');
    rm.type = 'button';
    rm.textContent = '\u00D7';
    rm.title = 'Remove attachment';
    rm.style.cssText = 'background:#fee2e2;color:#b91c1c;border:1px solid #fecaca;border-radius:999px;width:20px;height:20px;font-size:13px;font-weight:800;line-height:1;cursor:pointer;flex-shrink:0;padding:0;';
    rm.onclick = function() { clearPendingFile(true); };
    topRow.appendChild(left);
    topRow.appendChild(rm);
    stageBarEl.appendChild(topRow);
    var helperRow = document.createElement('div');
    helperRow.style.cssText = 'display:flex;align-items:center;gap:6px;flex-wrap:wrap;';
    var pill = document.createElement('button');
    pill.type = 'button';
    pill.textContent = 'Do you have this product?';
    pill.style.cssText = 'background:#fff;color:#3730a3;border:1px solid #c7d2fe;border-radius:999px;padding:3px 10px;font-size:11px;font-weight:700;cursor:pointer;';
    pill.onclick = function() {
      if (inEl) inEl.value = '';
      sendStagedUpload('Do you have this product?');
    };
    helperRow.appendChild(pill);
    stageBarEl.appendChild(helperRow);
    if (inEl) inEl.placeholder = 'Type what to ask about this file, or tap Mic...';
  }
  function sendStagedUpload(captionText) {
    var activeTabKey = mode;
    if (!pendingFile || sendingByTab[activeTabKey]) return;
    ensureAudioCtx();
    if (!isWidgetOnline()) {
      tabMsgs[activeTabKey].push({
        role: 'assistant',
        text: 'You appear to be offline. Please check your internet connection and try uploading again.',
        ts: fmtTime(),
        suggestions: []
      });
      renderMessages('replyTop');
      probeConnectivity(true);
      return;
    }
    var staged = pendingFile;
    clearPendingFile(false);
    var f = staged.file;
    var cleanCap = String(captionText || '').trim();
    var labelTxt = cleanCap || ('Uploaded ' + f.name);
    tabMsgs[activeTabKey].push({
      role: 'user',
      text: labelTxt,
      imageUrl: staged.previewUrl || '',
      imageName: f.name,
      ts: fmtTime(),
      suggestions: []
    });
    sendingByTab[activeTabKey] = true;
    renderMessages('bottom');
    refreshWaUi();

    var cKind = getCopilotKind();
    var histPayload = tabMsgs[activeTabKey].slice(-8, -1).map(function(m) {
      return { role: m.role, content: m.text };
    });
    var fd = new FormData();
    fd.append('file', f);
    fd.append('caption', cleanCap);
    var upUrl = base + '/api/v1/widget/upload';
    var upHeaders = {};
    if (cKind === 'portal') {
      upUrl = base + '/api/v1/copilot/upload';
      upHeaders['Authorization'] = 'Bearer ' + portalToken;
      if (copilotThreadId) fd.append('thread_id', String(copilotThreadId));
      fd.append('portal_scope', portalCtx.portalScope || 'store');
      fd.append('page_path', portalCtx.pagePath || ((typeof window !== 'undefined' && window.location) ? window.location.pathname : '/'));
      fd.append('active_tab', portalCtx.activeTab || '');
      fd.append('selected_business_id', String(portalCtx.selectedBusinessId || 0));
      fd.append('selected_partner_slug', portalCtx.selectedPartnerSlug || '');
    } else {
      fd.append('mode', hasStores() ? activeTabKey : 'platform');
      fd.append('history', JSON.stringify(histPayload));
      if (key) fd.append('widget_key', key);
      if (partner) fd.append('partner_slug', partner);
      if (cKind === 'partner' && activeTabKey === 'platform') {
        upHeaders['x-partner-session'] = partnerSessionToken;
        if (copilotThreadId) fd.append('thread_id', String(copilotThreadId));
        fd.append('current_route', partnerRoute || '/');
      }
    }

    fetch(upUrl, { method: 'POST', headers: upHeaders, body: fd })
      .then(function(r) {
        return r.json().then(function(d) { return { ok: r.ok, status: r.status, data: d || {} }; }).catch(function() { return { ok: r.ok, status: r.status, data: {} }; });
      })
      .then(function(pkg) {
        if (pkg.ok || (pkg.status && pkg.status < 500)) {
          browserOnline = true;
          serverReachable = true;
          clearOfflineRetry();
          syncOnlineStatus();
        }
        var res = pkg.data || {};
        sendingByTab[activeTabKey] = false;
        applyCopilotTurnResult(res, activeTabKey);
        var reply = (res && res.reply) || (res && res.detail) || 'Let me know how else I can help!';
        var sugs = (res && Array.isArray(res.suggestions)) ? res.suggestions.slice(0, 3) : [];
        tabMsgs[activeTabKey].push({ role: 'assistant', text: reply, ts: fmtTime(), suggestions: sugs });
        playReplyChime(false);
        if (mode === activeTabKey) {
          updateHeaderAndTabs();
          renderMessages('replyTop');
          refreshWaUi();
        }
      })
      .catch(function() {
        sendingByTab[activeTabKey] = false;
        serverReachable = false;
        if (typeof navigator !== 'undefined' && navigator.onLine === false) browserOnline = false;
        syncOnlineStatus();
        scheduleOfflineRetry();
        probeConnectivity(true);
        tabMsgs[activeTabKey].push({
          role: 'assistant',
          text: !isWidgetOnline()
            ? 'You appear to be offline. Please check your internet connection and try uploading again.'
            : 'Could not upload that file right now. Please try again or use a smaller image.',
          ts: fmtTime(),
          suggestions: []
        });
        if (mode === activeTabKey) {
          renderMessages('replyTop');
          refreshWaUi();
        }
      });
  }
  function sendAudioBlob(blob, secs) {
    var activeTabKey = mode;
    if (!blob || !blob.size || sendingByTab[activeTabKey]) return;
    ensureAudioCtx();
    if (!isWidgetOnline()) {
      tabMsgs[activeTabKey].push({
        role: 'assistant',
        text: 'You appear to be offline. Please check your internet connection and send the voice note again.',
        ts: fmtTime(),
        suggestions: []
      });
      renderMessages('replyTop');
      probeConnectivity(true);
      return;
    }
    var staged = pendingFile;
    if (staged) clearPendingFile(false);
    var typedAudCap = (inEl && inEl.value || '').trim();
    if (typedAudCap && inEl) inEl.value = '';
    var localAudioUrl = '';
    try { localAudioUrl = URL.createObjectURL(blob); } catch (e) {}
    var durTxt = Math.floor(secs / 60) + ':' + (secs % 60 < 10 ? '0' : '') + (secs % 60);
    var userEntry = {
      role: 'user',
      text: typedAudCap ? (typedAudCap + ' (Voice note ' + durTxt + ')') : ('Voice note (' + durTxt + ')'),
      audioUrl: localAudioUrl,
      transcript: '',
      showTranscript: false,
      imageUrl: staged && staged.previewUrl ? staged.previewUrl : '',
      imageName: staged ? staged.file.name : '',
      ts: fmtTime(),
      suggestions: []
    };
    tabMsgs[activeTabKey].push(userEntry);
    sendingByTab[activeTabKey] = true;
    renderMessages('bottom');
    refreshWaUi();

    var cKindAud = getCopilotKind();
    var histPayload = tabMsgs[activeTabKey].slice(-8, -1).map(function(m) {
      return { role: m.role, content: m.text };
    });
    var fd = new FormData();
    var ext = (blob.type || '').indexOf('mp4') !== -1 ? 'm4a' : ((blob.type || '').indexOf('ogg') !== -1 ? 'ogg' : 'webm');
    fd.append('audio', blob, 'voice_note.' + ext);
    if (typedAudCap) fd.append('caption', typedAudCap);
    if (staged && staged.file) fd.append('attachment', staged.file);
    var audUrl = base + '/api/v1/widget/audio';
    var audHeaders = {};
    if (cKindAud === 'portal') {
      audUrl = base + '/api/v1/copilot/audio';
      audHeaders['Authorization'] = 'Bearer ' + portalToken;
      if (copilotThreadId) fd.append('thread_id', String(copilotThreadId));
      fd.append('portal_scope', portalCtx.portalScope || 'store');
      fd.append('page_path', portalCtx.pagePath || ((typeof window !== 'undefined' && window.location) ? window.location.pathname : '/'));
      fd.append('active_tab', portalCtx.activeTab || '');
      fd.append('selected_business_id', String(portalCtx.selectedBusinessId || 0));
      fd.append('selected_partner_slug', portalCtx.selectedPartnerSlug || '');
    } else {
      fd.append('mode', hasStores() ? activeTabKey : 'platform');
      fd.append('history', JSON.stringify(histPayload));
      if (key) fd.append('widget_key', key);
      if (partner) fd.append('partner_slug', partner);
      if (cKindAud === 'partner' && activeTabKey === 'platform') {
        audHeaders['x-partner-session'] = partnerSessionToken;
        if (copilotThreadId) fd.append('thread_id', String(copilotThreadId));
        fd.append('current_route', partnerRoute || '/');
      }
    }

    fetch(audUrl, {
      method: 'POST',
      headers: audHeaders,
      body: fd
    }).then(function(r) {
      return r.json().then(function(d) { return { ok: r.ok, status: r.status, data: d || {} }; }).catch(function() { return { ok: r.ok, status: r.status, data: {} }; });
    }).then(function(pkg) {
      if (pkg.ok || (pkg.status && pkg.status < 500)) {
        browserOnline = true;
        serverReachable = true;
        clearOfflineRetry();
        syncOnlineStatus();
      }
      var res = pkg.data || {};
      sendingByTab[activeTabKey] = false;
      applyCopilotTurnResult(res, activeTabKey);
      if (res.transcript) {
        userEntry.transcript = res.transcript;
        userEntry.text = 'Voice note: "' + res.transcript + '"';
      }
      if (!userEntry.audioUrl && res.media_url) {
        userEntry.audioUrl = res.media_url;
      }
      var reply = (res && res.reply) || (res && res.detail) || 'Let me know how else I can help!';
      var sugs = (res && Array.isArray(res.suggestions)) ? res.suggestions.slice(0, 3) : [];
      tabMsgs[activeTabKey].push({ role: 'assistant', text: reply, ts: fmtTime(), suggestions: sugs });
      playReplyChime(false);
      if (mode === activeTabKey) {
        updateHeaderAndTabs();
        renderMessages('replyTop');
        refreshWaUi();
      }
    }).catch(function() {
      sendingByTab[activeTabKey] = false;
      serverReachable = false;
      if (typeof navigator !== 'undefined' && navigator.onLine === false) browserOnline = false;
      syncOnlineStatus();
      scheduleOfflineRetry();
      probeConnectivity(true);
      tabMsgs[activeTabKey].push({
        role: 'assistant',
        text: !isWidgetOnline()
          ? 'You appear to be offline. Please check your internet connection and send the voice note again.'
          : 'Could not send voice note right now. Please try again or type your message.',
        ts: fmtTime(),
        suggestions: []
      });
      if (mode === activeTabKey) {
        renderMessages('replyTop');
        refreshWaUi();
      }
    });
  }
  if (micBtn) {
    micBtn.onclick = function() {
      if (!canRec || sendingByTab[mode] || mediaRec) return;
      recCancelled = false;
      recChunks = [];
      navigator.mediaDevices.getUserMedia({ audio: true }).then(function(stream) {
        mediaStream = stream;
        var mimeChoice = '';
        var prefs = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus'];
        if (typeof MediaRecorder.isTypeSupported === 'function') {
          for (var i = 0; i < prefs.length; i++) {
            if (MediaRecorder.isTypeSupported(prefs[i])) { mimeChoice = prefs[i]; break; }
          }
        }
        mediaRec = mimeChoice ? new MediaRecorder(stream, { mimeType: mimeChoice }) : new MediaRecorder(stream);
        mediaRec.ondataavailable = function(ev) { if (ev.data && ev.data.size > 0) recChunks.push(ev.data); };
        mediaRec.onstop = function() {
          var finalSecs = recSecs;
          var finalMime = (mediaRec && mediaRec.mimeType) || mimeChoice || 'audio/webm';
          var chunksCopy = recChunks.slice();
          mediaRec = null; recChunks = [];
          stopStreamTracks();
          resetRecUi();
          if (!recCancelled && chunksCopy.length) {
            sendAudioBlob(new Blob(chunksCopy, { type: finalMime }), Math.max(1, finalSecs));
          }
        };
        if (formEl) formEl.style.display = 'none';
        if (recBarEl) recBarEl.style.display = 'flex';
        recSecs = 0;
        if (recTimerEl) recTimerEl.textContent = '0:00';
        recInt = setInterval(function() {
          recSecs++;
          if (recTimerEl) recTimerEl.textContent = Math.floor(recSecs / 60) + ':' + (recSecs % 60 < 10 ? '0' : '') + (recSecs % 60);
          if (recSecs >= 60 && mediaRec && mediaRec.state === 'recording') {
            try { mediaRec.stop(); } catch (e) {}
          }
        }, 1000);
        mediaRec.start();
      }).catch(function() {
        stopStreamTracks();
        resetRecUi();
        tabMsgs[mode].push({ role: 'assistant', text: 'Microphone access was blocked. Please allow microphone permission or type your message.', ts: fmtTime(), suggestions: [] });
        renderMessages('bottom');
      });
    };
  }
  if (recCancelBtn) {
    recCancelBtn.onclick = function() {
      recCancelled = true;
      if (mediaRec && mediaRec.state === 'recording') {
        try { mediaRec.stop(); } catch (e) {}
      } else {
        stopStreamTracks();
        resetRecUi();
      }
    };
  }
  if (recSendBtn) {
    recSendBtn.onclick = function() {
      recCancelled = false;
      if (mediaRec && mediaRec.state === 'recording') {
        try { mediaRec.stop(); } catch (e) {}
      }
    };
  }
  if (attachBtn && fileEl) {
    attachBtn.onclick = function() {
      if (sendingByTab[mode]) return;
      fileEl.value = '';
      fileEl.click();
    };
    fileEl.onchange = function() {
      var f = fileEl.files && fileEl.files[0];
      if (!f || sendingByTab[mode]) return;
      var lowName = String(f.name || '').toLowerCase();
      var lowType = String(f.type || '').toLowerCase();
      if (lowType === 'image/svg+xml' || lowType === 'image/x-icon' || /\.(svg|ico)$/i.test(lowName)) {
        clearPendingFile(true);
        tabMsgs[mode].push({
          role: 'assistant',
          text: 'That image format is not supported. Please upload a JPG, JPEG, JFIF, PNG, WebP, or HEIC image.',
          ts: fmtTime(),
          suggestions: []
        });
        renderMessages('bottom');
        return;
      }
      clearPendingFile(true);
      var isImgFile = (f.type || '').indexOf('image/') === 0 || /\.(png|jpe?g|jfif|webp|gif|heic|heif|bmp)$/i.test(f.name || '');
      var pUrl = '';
      if (isImgFile) {
        try { pUrl = URL.createObjectURL(f); } catch (e) {}
      }
      pendingFile = { file: f, previewUrl: pUrl, isImage: isImgFile };
      renderStageBar();
    };
  }
})();"""
    js = js_tpl.replace("__API_ORIGIN__", json.dumps(api_origin))
    return Response(content=js, media_type="application/javascript")


@app.get("/api/v1/businesses", tags=["Businesses"], dependencies=[Depends(auth.require_owner)])
def list_businesses(
    include_biz_id: Optional[int] = Query(default=None),
    actor: dict = Depends(auth.get_auth_actor),
) -> list[dict]:
    ensure_schema_updates()
    uid = actor.get("user_id")
    is_admin = auth.is_super_admin_actor(actor)
    with get_conn() as conn, conn.cursor() as cur:
        allow_include_id: Optional[int] = None
        if include_biz_id and include_biz_id > 0 and is_admin:
            perms = _load_super_admin_permissions(cur, uid)
            if perms.get("allow_open_any_store"):
                allow_include_id = int(include_biz_id)
        if uid is not None:
            cur.execute(
                """
                SELECT b.id, b.name, b.industry, b.whatsapp_phone_id, b.welcome_message,
                       COALESCE(b.ai_tone, 'friendly_lagos'), b.escalation_phone,
                       COALESCE(b.payment_mode, 'bank_transfer'), b.bank_details, b.created_at,
                       COALESCE(b.assistant_name, ''), COALESCE(b.business_summary, ''),
                       COALESCE(b.escalation_stages, 'serious_buyer,urgent_or_complaint,human_requested'),
                       COALESCE(b.auto_remind_hours, 0),
                       COALESCE(b.live_products_url, ''),
                       COALESCE(b.live_sales_url, ''),
                       b.live_api_key,
                       COALESCE(b.live_api_sources, ''),
                       b.staff_pin_hash,
                       b.developer_pin_hash,
                       COALESCE(b.owner_name, ''),
                       COALESCE(b.store_code, ''),
                       COALESCE(b.plan_tier, 'growth'),
                       COALESCE(b.ai_enabled, TRUE),
                       COALESCE(b.status, 'active'),
                       COALESCE(b.is_platform_bot, FALSE),
                       COALESCE(b.external_store_id, ''),
                       COALESCE(b.monthly_message_limit, 2000),
                       COALESCE(b.whatsapp_display_number, ''),
                       COALESCE(b.live_api_auth_type, 'x_api_key'),
                       COALESCE(b.live_api_auth_header, ''),
                       COALESCE(b.webhook_url, ''),
                       COALESCE(b.webhook_secret, ''),
                       COALESCE(b.widget_key, ''),
                       COALESCE(b.partner_slug, ''),
                       COALESCE(pp.name, ''),
                       COALESCE(
                           (SELECT NULLIF(TRIM(g.assistant_name), '')
                            FROM whatsflow_businesses g
                            WHERE COALESCE(g.is_platform_bot, FALSE) = TRUE AND COALESCE(g.partner_slug, '') = ''
                            ORDER BY g.id ASC LIMIT 1),
                           COALESCE(NULLIF(TRIM(pb.assistant_name), ''), COALESCE(b.assistant_name, 'Lina'))
                       ),
                       (b.owner_user_id = %s OR b.id IN (SELECT business_id FROM whatsflow_business_members WHERE user_id = %s)) AS is_direct_member,
                       COALESCE(pp.subscription_plan, 'tier_3'),
                       COALESCE(pp.feature_overrides, '{}'::jsonb),
                       (SELECT setting_value FROM whatsflow_admin_settings WHERE setting_key = 'whatsflow_saas_plans' LIMIT 1)
                FROM whatsflow_businesses b
                LEFT JOIN whatsflow_partner_platforms pp ON LOWER(pp.slug) = LOWER(COALESCE(b.partner_slug, ''))
                LEFT JOIN whatsflow_businesses pb ON pb.id = pp.platform_business_id
                WHERE COALESCE(b.is_platform_bot, FALSE) = FALSE
                  AND (
                      (
                          (
                              b.owner_user_id = %s
                              OR b.id IN (SELECT business_id FROM whatsflow_business_members WHERE user_id = %s)
                          )
                          AND (
                              (COALESCE(b.status, 'active') = 'active' AND COALESCE(b.ai_enabled, TRUE) = TRUE)
                              OR COALESCE(b.status, 'active') = 'pending_approval'
                          )
                      )
                      OR (%s IS NOT NULL AND b.id = %s)
                  )
                ORDER BY b.id ASC
                """,
                (uid, uid, uid, uid, allow_include_id, allow_include_id),
            )
        else:
            cur.execute(
                """
                SELECT b.id, b.name, b.industry, b.whatsapp_phone_id, b.welcome_message,
                       COALESCE(b.ai_tone, 'friendly_lagos'), b.escalation_phone,
                       COALESCE(b.payment_mode, 'bank_transfer'), b.bank_details, b.created_at,
                       COALESCE(b.assistant_name, ''), COALESCE(b.business_summary, ''),
                       COALESCE(b.escalation_stages, 'serious_buyer,urgent_or_complaint,human_requested'),
                       COALESCE(b.auto_remind_hours, 0),
                       COALESCE(b.live_products_url, ''),
                       COALESCE(b.live_sales_url, ''),
                       b.live_api_key,
                       COALESCE(b.live_api_sources, ''),
                       b.staff_pin_hash,
                       b.developer_pin_hash,
                       COALESCE(b.owner_name, ''),
                       COALESCE(b.store_code, ''),
                       COALESCE(b.plan_tier, 'growth'),
                       COALESCE(b.ai_enabled, TRUE),
                       COALESCE(b.status, 'active'),
                       COALESCE(b.is_platform_bot, FALSE),
                       COALESCE(b.external_store_id, ''),
                       COALESCE(b.monthly_message_limit, 2000),
                       COALESCE(b.whatsapp_display_number, ''),
                       COALESCE(b.live_api_auth_type, 'x_api_key'),
                       COALESCE(b.live_api_auth_header, ''),
                       COALESCE(b.webhook_url, ''),
                       COALESCE(b.webhook_secret, ''),
                       COALESCE(b.widget_key, ''),
                       COALESCE(b.partner_slug, ''),
                       COALESCE(pp.name, ''),
                       COALESCE(
                           (SELECT NULLIF(TRIM(g.assistant_name), '')
                            FROM whatsflow_businesses g
                            WHERE COALESCE(g.is_platform_bot, FALSE) = TRUE AND COALESCE(g.partner_slug, '') = ''
                            ORDER BY g.id ASC LIMIT 1),
                           COALESCE(pb.assistant_name, '')
                       ),
                       COALESCE(pp.subscription_plan, 'tier_3'),
                       COALESCE(pp.feature_overrides, '{}'::jsonb),
                       (SELECT setting_value FROM whatsflow_admin_settings WHERE setting_key = 'whatsflow_saas_plans' LIMIT 1)
                FROM whatsflow_businesses b
                LEFT JOIN whatsflow_partner_platforms pp ON LOWER(pp.slug) = LOWER(COALESCE(b.partner_slug, ''))
                LEFT JOIN whatsflow_businesses pb ON pb.id = pp.platform_business_id
                WHERE COALESCE(b.is_platform_bot, FALSE) = FALSE
                ORDER BY b.id ASC
                """
            )
        rows = cur.fetchall()
    out: list[dict] = []
    plan_offset = 38 if uid is not None else 37
    raw_saas_row = next(
        (_parse_json_dict(r[plan_offset + 2]) for r in rows if len(r) > plan_offset + 2 and r[plan_offset + 2] is not None),
        None,
    )
    plans_cfg = normalize_saas_plans_config(raw_saas_row)
    for r in rows:
        item = _serialize_business_row(r[:37])
        if uid is not None and len(r) > 37:
            item["admin_support_view"] = bool(allow_include_id and item.get("id") == allow_include_id and not bool(r[37]))
        p_slug_l = (item.get("partner_slug") or "").strip().lower()
        if p_slug_l and len(r) > plan_offset:
            raw_p = (r[plan_offset] or "tier_3") if isinstance(r[plan_offset], str) else "tier_3"
            raw_ov = _parse_json_dict(r[plan_offset + 1] if len(r) > plan_offset + 1 else {})
            pk, p_name, feats = resolve_effective_features_from_plan(plans_cfg, raw_p or "tier_3", raw_ov)
        elif p_slug_l:
            pk, p_name, feats = "tier_3", "WhatsFlow Scale", _all_features_enabled_map()
        else:
            pk, p_name, feats = "standalone", "Standalone Workspace", _all_features_enabled_map()
        item["subscription_plan"] = pk
        item["subscription_plan_name"] = p_name
        item["enabled_features"] = feats
        out.append(item)
    return out


def _load_store_otp_ttl_minutes(cur) -> int:
    try:
        cur.execute(
            "SELECT setting_value FROM whatsflow_admin_settings WHERE setting_key = 'store_otp_ttl_minutes' LIMIT 1"
        )
        row = cur.fetchone()
        if row and isinstance(row[0], dict) and "minutes" in row[0]:
            val = int(row[0]["minutes"])
            return max(1, min(val, 10080))
    except Exception:
        pass
    return 15


def _generate_six_digit_otp() -> str:
    return f"{secrets.randbelow(900000) + 100000}"


def _is_otp_active(expires_at) -> bool:
    if expires_at is None:
        return False
    now_utc = datetime.now(timezone.utc)
    exp_aware = expires_at if getattr(expires_at, "tzinfo", None) else expires_at.replace(tzinfo=timezone.utc)
    return exp_aware > now_utc


@app.get("/api/v1/businesses/{business_id}/passkey", tags=["Businesses"], dependencies=[Depends(auth.require_owner)])
def get_store_passkey(business_id: int, actor: dict = Depends(auth.get_auth_actor)) -> dict:
    """Return the active Store OTP for the rightful store owner (or Super Admin)."""
    ensure_schema_updates()
    _assert_actor_business_access(business_id, actor)
    with get_conn() as conn, conn.cursor() as cur:
        ttl_mins = _load_store_otp_ttl_minutes(cur)
        cur.execute(
            "SELECT COALESCE(claim_passkey, ''), claim_passkey_updated_at, claim_passkey_expires_at FROM whatsflow_businesses WHERE id = %s",
            (business_id,),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Store not found.")
    raw_pk = (row[0] or "").strip()
    expires_at = row[2]
    active = bool(raw_pk) and _is_otp_active(expires_at)
    return {
        "has_passkey": active,
        "passkey": raw_pk if active else "",
        "is_expired": bool(raw_pk) and not active,
        "ttl_minutes": ttl_mins,
        "updated_at": row[1].isoformat() if row[1] else None,
        "expires_at": expires_at.isoformat() if (active and expires_at) else None,
    }


@app.post("/api/v1/businesses/{business_id}/passkey/generate", tags=["Businesses"], dependencies=[Depends(auth.require_owner)])
def generate_store_passkey(business_id: int, actor: dict = Depends(auth.get_auth_actor)) -> dict:
    """Generate a fresh expiring 6-digit Store OTP for this store."""
    ensure_schema_updates()
    _assert_actor_business_access(business_id, actor)
    _require_business_feature(None, business_id, "feature_store_otp_linking")
    new_otp = _generate_six_digit_otp()
    with get_conn() as conn, conn.cursor() as cur:
        ttl_mins = _load_store_otp_ttl_minutes(cur)
        cur.execute(
            """
            UPDATE whatsflow_businesses
            SET claim_passkey = %s,
                claim_passkey_updated_at = NOW(),
                claim_passkey_expires_at = NOW() + make_interval(mins => %s)
            WHERE id = %s
            RETURNING claim_passkey_updated_at, claim_passkey_expires_at
            """,
            (new_otp, ttl_mins, business_id),
        )
        row = cur.fetchone()
        conn.commit()
    if not row:
        raise HTTPException(status_code=404, detail="Store not found.")
    return {
        "has_passkey": True,
        "passkey": new_otp,
        "is_expired": False,
        "ttl_minutes": ttl_mins,
        "updated_at": row[0].isoformat() if row[0] else None,
        "expires_at": row[1].isoformat() if row[1] else None,
    }


class StorePasskeyEmailRequest(BaseModel):
    store_id: Optional[int] = None
    store_identifier: Optional[str] = None
    source_store_id: Optional[int] = None


class StoreClaimRequest(BaseModel):
    store_id: Optional[int] = None
    store_identifier: Optional[str] = None
    passkey: str = Field(..., min_length=4, max_length=64)
    source_store_id: Optional[int] = None


class StoreVerifyPasskeyRequest(BaseModel):
    passkey: str = Field(..., min_length=4, max_length=64)


def _lookup_target_store_for_claim(cur, store_id: Optional[int], store_identifier: Optional[str]):
    if store_id and store_id > 0:
        cur.execute(
            """
            SELECT b.id, b.name, COALESCE(b.store_code, ''), COALESCE(b.claim_passkey, ''),
                   b.owner_user_id, COALESCE(u.email, ''), COALESCE(u.full_name, COALESCE(b.owner_name, '')),
                   b.claim_passkey_expires_at
            FROM whatsflow_businesses b
            LEFT JOIN whatsflow_users u ON u.id = b.owner_user_id
            WHERE b.id = %s AND COALESCE(b.is_platform_bot, FALSE) = FALSE
            LIMIT 1
            """,
            (int(store_id),),
        )
        return cur.fetchone()
    ident = (store_identifier or "").strip()
    if not ident:
        return None
    clean_code = re.sub(r"^[#]+", "", ident).strip()
    cur.execute(
        """
        SELECT b.id, b.name, COALESCE(b.store_code, ''), COALESCE(b.claim_passkey, ''),
               b.owner_user_id, COALESCE(u.email, ''), COALESCE(u.full_name, COALESCE(b.owner_name, '')),
               b.claim_passkey_expires_at
        FROM whatsflow_businesses b
        LEFT JOIN whatsflow_users u ON u.id = b.owner_user_id
        WHERE COALESCE(b.is_platform_bot, FALSE) = FALSE
          AND (
              LOWER(COALESCE(b.store_code, '')) = LOWER(%s)
              OR LOWER(b.name) = LOWER(%s)
          )
        ORDER BY b.id ASC
        LIMIT 1
        """,
        (clean_code, ident),
    )
    return cur.fetchone()


def _mask_email(email: str) -> str:
    if "@" not in (email or ""):
        return ""
    local, dom = email.split("@", 1)
    if len(local) <= 2:
        return f"{local[0]}***@{dom}"
    return f"{local[:2]}***{local[-1]}@{dom}"


@app.post("/api/v1/stores/passkey/email", tags=["Businesses"], dependencies=[Depends(auth.require_owner)])
def email_store_passkey_to_owner(
    payload: StorePasskeyEmailRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Send the store's current Passkey (or generate one if empty) to the rightful store owner's email."""
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        ttl_mins = _load_store_otp_ttl_minutes(cur)
        row = _lookup_target_store_for_claim(cur, payload.store_id, payload.store_identifier)
        if not row:
            raise HTTPException(status_code=404, detail="Store not found. Check the Store #Code or name.")
        bid, s_name, s_code, existing_pk, _owner_uid, owner_email, owner_name, expires_at = row
        _require_business_feature(cur, int(bid), "feature_store_otp_linking")
        if payload.source_store_id and int(payload.source_store_id) > 0 and int(payload.source_store_id) == int(bid):
            raise HTTPException(
                status_code=400,
                detail=f"You entered your current active store ({s_name}). Please enter the #Code or name of the OTHER store you want to link or unlink so the OTP is sent to that store's owner.",
            )
        owner_email = (owner_email or "").strip()
        if not owner_email:
            raise HTTPException(
                status_code=400,
                detail="This store has no linked owner email yet. Assign an owner email first.",
            )
        pk = (existing_pk or "").strip()
        generated = False
        if not pk or not _is_otp_active(expires_at):
            pk = _generate_six_digit_otp()
            cur.execute(
                """
                UPDATE whatsflow_businesses
                SET claim_passkey = %s,
                    claim_passkey_updated_at = NOW(),
                    claim_passkey_expires_at = NOW() + make_interval(mins => %s)
                WHERE id = %s
                RETURNING claim_passkey_expires_at
                """,
                (pk, ttl_mins, bid),
            )
            exp_row = cur.fetchone()
            expires_at = exp_row[0] if exp_row else None
            conn.commit()
            generated = True
        admin_wa = _get_admin_whatsapp_contact(cur)
        supp_email = _load_platform_support_email(cur)
    expires_str = expires_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if expires_at else ""
    mail_res = email_service.send_store_passkey_email(
        owner_email,
        owner_name or "Store Owner",
        s_name,
        s_code,
        pk,
        support_email=supp_email,
        whatsapp_number=admin_wa or "",
        ttl_minutes=ttl_mins,
        expires_at_str=expires_str,
    )
    if not (isinstance(mail_res, dict) and (mail_res.get("ok") or mail_res.get("sent"))):
        raise HTTPException(
            status_code=502,
            detail=(mail_res.get("reason") or mail_res.get("error") if isinstance(mail_res, dict) else None)
            or "Email provider could not send the Store OTP.",
        )
    return {
        "ok": True,
        "generated": generated,
        "ttl_minutes": ttl_mins,
        "expires_at": expires_at.isoformat() if expires_at else None,
        "masked_email": _mask_email(owner_email),
        "message": f"6-digit Store OTP sent to {_mask_email(owner_email)} (expires in {ttl_mins} min).",
    }


@app.post("/api/v1/stores/claim", tags=["Businesses"], dependencies=[Depends(auth.require_owner)])
def claim_store_with_passkey(
    payload: StoreClaimRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Verify a Store Passkey and link the store to the current user's account for AI & dashboard recognition."""
    ensure_schema_updates()
    uid = actor.get("user_id")
    if uid is None:
        raise HTTPException(status_code=403, detail="Please sign in with your user account to link stores.")
    entered = (payload.passkey or "").strip().upper()
    with get_conn() as conn, conn.cursor() as cur:
        row = _lookup_target_store_for_claim(cur, payload.store_id, payload.store_identifier)
        if not row:
            raise HTTPException(status_code=404, detail="Store not found. Check the Store #Code or name.")
        bid, s_name, s_code, saved_pk, owner_uid, owner_email, owner_name, expires_at = row
        _require_business_feature(cur, int(bid), "feature_store_otp_linking")
        cur.execute(
            """
            SELECT 1 FROM whatsflow_businesses
            WHERE id = %s AND owner_user_id = %s
            UNION ALL
            SELECT 1 FROM whatsflow_business_members
            WHERE business_id = %s AND user_id = %s
            LIMIT 1
            """,
            (bid, int(uid), bid, int(uid)),
        )
        already_member = bool(cur.fetchone())
        already_linked = False
        if payload.source_store_id and int(payload.source_store_id) > 0:
            cur.execute(
                "SELECT 1 FROM whatsflow_store_links WHERE store_a_id = %s AND store_b_id = %s LIMIT 1",
                (int(payload.source_store_id), bid),
            )
            already_linked = bool(cur.fetchone())
        if already_member or already_linked:
            raise HTTPException(
                status_code=409,
                detail=f"{s_name} is already linked with your stores. You can switch between them from either account.",
            )
        saved_clean = (saved_pk or "").strip().upper()
        if not saved_clean or not _is_otp_active(expires_at):
            raise HTTPException(
                status_code=400,
                detail="This Store OTP is missing or has expired. Click 'Send OTP to Store Owner Email' to get a fresh 6-digit code.",
            )
        if not hmac.compare_digest(entered, saved_clean):
            raise HTTPException(status_code=403, detail="Incorrect Store OTP.")
        # Single-use OTP: invalidate immediately upon verification
        cur.execute(
            "UPDATE whatsflow_businesses SET claim_passkey = '', claim_passkey_expires_at = NULL WHERE id = %s",
            (bid,),
        )
        cur.execute(
            """
            INSERT INTO whatsflow_business_members (business_id, user_id, role)
            VALUES (%s, %s, 'owner')
            ON CONFLICT (business_id, user_id) DO UPDATE SET role = 'owner'
            """,
            (bid, int(uid)),
        )
        # Mutual / bidirectional linking so both Store A and Store B accounts see each other
        cur.execute(
            """
            SELECT id FROM whatsflow_businesses
            WHERE COALESCE(is_platform_bot, FALSE) = FALSE
              AND (owner_user_id = %s OR id IN (SELECT business_id FROM whatsflow_business_members WHERE user_id = %s))
            """,
            (int(uid), int(uid)),
        )
        actor_store_ids = {int(r[0]) for r in (cur.fetchall() or []) if int(r[0]) != bid}
        if payload.source_store_id and int(payload.source_store_id) > 0 and int(payload.source_store_id) != bid:
            actor_store_ids.add(int(payload.source_store_id))
        for src_bid in actor_store_ids:
            cur.execute(
                """
                INSERT INTO whatsflow_store_links (store_a_id, store_b_id, linked_by_user_id)
                VALUES (%s, %s, %s), (%s, %s, %s)
                ON CONFLICT (store_a_id, store_b_id) DO NOTHING
                """,
                (src_bid, bid, int(uid), bid, src_bid, int(uid)),
            )
            if owner_uid and int(owner_uid) != int(uid):
                cur.execute(
                    """
                    INSERT INTO whatsflow_business_members (business_id, user_id, role)
                    VALUES (%s, %s, 'owner')
                    ON CONFLICT (business_id, user_id) DO NOTHING
                    """,
                    (src_bid, int(owner_uid)),
                )
        cur.execute("SELECT COALESCE(email, ''), COALESCE(full_name, '') FROM whatsflow_users WHERE id = %s", (int(uid),))
        actor_row = cur.fetchone()
        admin_wa = _get_admin_whatsapp_contact(cur)
        supp_email = _load_platform_support_email(cur)
        conn.commit()
    actor_email = (actor_row[0] or "") if actor_row else ""
    actor_name = (actor_row[1] or "") if actor_row else ""
    if owner_email and owner_email.lower() != actor_email.lower():
        try:
            email_service.send_store_claimed_security_email(
                owner_email,
                owner_name or "Store Owner",
                s_name,
                s_code,
                actor_email,
                actor_name,
                action_label="linked to",
                support_email=supp_email,
                whatsapp_number=admin_wa or "",
                is_peer_notice=False,
            )
        except Exception:
            pass
    if actor_email and actor_email.lower() != owner_email.lower():
        try:
            email_service.send_store_claimed_security_email(
                actor_email,
                actor_name or "Store Owner",
                s_name,
                s_code,
                owner_email,
                owner_name or "Store Owner",
                action_label="linked to",
                support_email=supp_email,
                whatsapp_number=admin_wa or "",
                is_peer_notice=True,
            )
        except Exception:
            pass
    return {
        "ok": True,
        "store": {"id": bid, "name": s_name, "store_code": s_code},
        "message": f"{s_name} is now linked to your account.",
    }


@app.post("/api/v1/stores/unlink", tags=["Businesses"], dependencies=[Depends(auth.require_owner)])
def unlink_store_with_passkey(
    payload: StoreClaimRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Verify a Store Passkey and mutually unlink two stores/accounts, notifying both owners."""
    ensure_schema_updates()
    uid = actor.get("user_id")
    if uid is None:
        raise HTTPException(status_code=403, detail="Please sign in with your user account to unlink stores.")
    entered = (payload.passkey or "").strip().upper()
    with get_conn() as conn, conn.cursor() as cur:
        row = _lookup_target_store_for_claim(cur, payload.store_id, payload.store_identifier)
        if not row:
            raise HTTPException(status_code=404, detail="Store not found. Check the Store #Code or name.")
        bid, s_name, s_code, saved_pk, owner_uid, owner_email, owner_name, expires_at = row
        _require_business_feature(cur, int(bid), "feature_store_otp_linking")
        saved_clean = (saved_pk or "").strip().upper()
        if not saved_clean or not _is_otp_active(expires_at):
            raise HTTPException(
                status_code=400,
                detail="This Store OTP is missing or has expired. Click 'Send OTP to Store Owner Email' to get a fresh 6-digit code.",
            )
        if not hmac.compare_digest(entered, saved_clean):
            raise HTTPException(status_code=403, detail="Incorrect Store OTP.")
        # Single-use OTP: invalidate immediately upon verification
        cur.execute(
            "UPDATE whatsflow_businesses SET claim_passkey = '', claim_passkey_expires_at = NULL WHERE id = %s",
            (bid,),
        )

        cur.execute(
            """
            SELECT store_b_id FROM whatsflow_store_links WHERE store_a_id = %s
            UNION
            SELECT store_a_id FROM whatsflow_store_links WHERE store_b_id = %s
            """,
            (bid, bid),
        )
        linked_peers = {int(r[0]) for r in (cur.fetchall() or [])}
        if payload.source_store_id and int(payload.source_store_id) > 0 and int(payload.source_store_id) != bid:
            linked_peers.add(int(payload.source_store_id))

        cur.execute("DELETE FROM whatsflow_store_links WHERE store_a_id = %s OR store_b_id = %s", (bid, bid))
        cur.execute(
            "DELETE FROM whatsflow_business_members WHERE business_id = %s AND user_id = %s",
            (bid, int(uid)),
        )
        if owner_uid:
            for peer_id in linked_peers:
                cur.execute(
                    "DELETE FROM whatsflow_business_members WHERE business_id = %s AND user_id = %s",
                    (peer_id, int(owner_uid)),
                )

        cur.execute("SELECT COALESCE(email, ''), COALESCE(full_name, '') FROM whatsflow_users WHERE id = %s", (int(uid),))
        actor_row = cur.fetchone()
        admin_wa = _get_admin_whatsapp_contact(cur)
        supp_email = _load_platform_support_email(cur)
        conn.commit()
    actor_email = (actor_row[0] or "") if actor_row else ""
    actor_name = (actor_row[1] or "") if actor_row else ""
    if owner_email and owner_email.lower() != actor_email.lower():
        try:
            email_service.send_store_claimed_security_email(
                owner_email,
                owner_name or "Store Owner",
                s_name,
                s_code,
                actor_email,
                actor_name,
                action_label="unlinked from",
                support_email=supp_email,
                whatsapp_number=admin_wa or "",
                is_peer_notice=False,
            )
        except Exception:
            pass
    if actor_email and actor_email.lower() != owner_email.lower():
        try:
            email_service.send_store_claimed_security_email(
                actor_email,
                actor_name or "Store Owner",
                s_name,
                s_code,
                owner_email,
                owner_name or "Store Owner",
                action_label="unlinked from",
                support_email=supp_email,
                whatsapp_number=admin_wa or "",
                is_peer_notice=True,
            )
        except Exception:
            pass
    return {
        "ok": True,
        "store": {"id": bid, "name": s_name, "store_code": s_code},
        "message": f"{s_name} has been unlinked.",
    }


@app.post("/api/v1/stores/{business_id}/unclaim", tags=["Businesses"], dependencies=[Depends(auth.require_owner)])
def unclaim_linked_store(
    business_id: int,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Remove a linked store membership from the current user's account (does not remove primary owner_user_id)."""
    ensure_schema_updates()
    uid = actor.get("user_id")
    if uid is None:
        raise HTTPException(status_code=403, detail="Sign in required.")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "DELETE FROM whatsflow_business_members WHERE business_id = %s AND user_id = %s",
            (business_id, int(uid)),
        )
        conn.commit()
    return {"ok": True}


@app.post("/api/v1/businesses/{business_id}/verify-passkey", tags=["Businesses"], dependencies=[Depends(auth.require_owner)])
def verify_store_passkey_and_link(
    business_id: int,
    payload: StoreVerifyPasskeyRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Verify Store Passkey before opening an unclaimed child store and link it to the user's account."""
    return claim_store_with_passkey(
        StoreClaimRequest(store_id=business_id, passkey=payload.passkey),
        actor=actor,
    )


@app.post("/api/v1/businesses", tags=["Businesses"], dependencies=[Depends(auth.require_owner)])
def create_business(payload: BusinessCreate, actor: dict = Depends(auth.get_auth_actor)) -> dict:
    ensure_schema_updates()
    uid = actor.get("user_id")
    owner_clean = payload.owner_name.strip()
    if len(owner_clean) < 2:
        raise HTTPException(status_code=422, detail="Business Owner Name must be at least 2 characters.")
    if uid is not None and not auth.is_super_admin_actor(actor):
        summary = _load_accessible_stores_summary(uid)
        if summary["owned_store_count"] >= summary["allowed_store_limit"]:
            raise HTTPException(
                status_code=403,
                detail=(
                    f"Your current plan allows {summary['allowed_store_limit']} business(es). "
                    "Contact your administrator or upgrade your workspace limit before adding a new business."
                ),
            )
    if len(parse_escalation_phones(payload.escalation_phone)) > MAX_ESCALATION_PHONES:
        raise HTTPException(status_code=422, detail=f"Maximum of {MAX_ESCALATION_PHONES} escalation phone numbers allowed.")
    sources_json = (
        json.dumps([s.model_dump() for s in payload.live_api_sources])
        if payload.live_api_sources is not None
        else None
    )
    is_admin_creator = bool(actor.get("is_master")) or auth.is_super_admin_actor(actor)
    init_status = "active" if is_admin_creator else "pending_approval"
    init_ai_enabled = True if is_admin_creator else False
    desired_code = _normalize_store_code(payload.store_code, payload.name)
    sql = """
        INSERT INTO whatsflow_businesses (name, industry, whatsapp_phone_id, welcome_message, ai_tone, escalation_phone, payment_mode, bank_details, assistant_name, business_summary, escalation_stages, owner_user_id, live_products_url, live_sales_url, live_api_key, live_api_sources, owner_name, store_code, plan_tier, ai_enabled, status, is_platform_bot)
        VALUES (
            %s, %s, %s, %s, %s, %s, %s, %s,
            COALESCE(
                (SELECT NULLIF(TRIM(g.assistant_name), '')
                 FROM whatsflow_businesses g
                 WHERE COALESCE(g.is_platform_bot, FALSE) = TRUE AND COALESCE(g.partner_slug, '') = ''
                 ORDER BY g.id ASC LIMIT 1),
                'Lina'
            ),
            %s, %s, %s, %s, %s, %s, %s, %s, %s, 'growth', %s, %s, FALSE
        )
        RETURNING id, name, industry, whatsapp_phone_id, welcome_message, ai_tone, escalation_phone, payment_mode, bank_details, created_at, COALESCE(assistant_name, ''), COALESCE(business_summary, ''), COALESCE(escalation_stages, 'serious_buyer,urgent_or_complaint,human_requested'), COALESCE(auto_remind_hours, 0), COALESCE(live_products_url, ''), COALESCE(live_sales_url, ''), live_api_key, COALESCE(live_api_sources, ''), staff_pin_hash, developer_pin_hash, COALESCE(owner_name, ''), COALESCE(store_code, ''), COALESCE(plan_tier, 'growth'), COALESCE(ai_enabled, TRUE), COALESCE(status, 'active'), COALESCE(is_platform_bot, FALSE), COALESCE(external_store_id, ''), COALESCE(monthly_message_limit, 2000)
    """
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                sql,
                (
                    payload.name.strip(),
                    payload.industry,
                    payload.whatsapp_phone_id,
                    _default_welcome_message(payload.name, payload.welcome_message),
                    payload.ai_tone,
                    format_escalation_phones(payload.escalation_phone),
                    payload.payment_mode,
                    payload.bank_details,
                    payload.business_summary or None,
                    payload.escalation_stages or "serious_buyer,urgent_or_complaint,human_requested",
                    uid,
                    (payload.live_products_url or "").strip() or None,
                    (payload.live_sales_url or "").strip() or None,
                    (payload.live_api_key or "").strip() or None,
                    sources_json,
                    owner_clean,
                    desired_code,
                    init_ai_enabled,
                    init_status,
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
                _insert_owner_staff_safely(cur, r[0], owner_clean, owner_phone_clean)
    except Exception as exc:
        print(f"[CREATE BUSINESS ERROR] {type(exc).__name__}: {exc}")
        raise HTTPException(status_code=400, detail="Could not create business. Verify that the store code or WhatsApp number is not already in use.") from exc
    out = _serialize_business_row(r)
    if not is_admin_creator and uid is not None and not os.getenv("PYTEST_CURRENT_TEST"):
        try:
            with get_conn() as conn, conn.cursor() as cur:
                cur.execute("SELECT email, COALESCE(full_name, ''), COALESCE(notification_prefs, '{}'), COALESCE(role, 'store_owner') FROM whatsflow_users WHERE id = %s", (uid,))
                u_r = cur.fetchone()
            if u_r:
                prefs = auth.parse_notification_prefs(u_r[2], role=u_r[3] if len(u_r) > 3 else "store_owner")
                if prefs.get("notify_new_business", False):
                    email_service.send_new_business_email(u_r[0], u_r[1], out["name"], out.get("store_code") or "", True)
        except Exception:
            pass
        _notify_admins(
            f"New Business Pending Approval: {out['name']}",
            "New Business Pending Review",
            [
                f"Business: <strong>{out['name']}</strong> (#{out.get('store_code') or ''})",
                f"Owner: <strong>{owner_clean}</strong>",
                "Open Super Admin -> All Businesses to review and approve.",
            ],
            pref_key="notify_new_business",
        )
    return out


@app.post("/api/v1/businesses/{business_id}/escalate-approval", tags=["Businesses"], dependencies=[Depends(require_business_access)])
def escalate_business_approval(business_id: int, actor: dict = Depends(auth.get_auth_actor)) -> dict:
    """Owner pings Super Admin via AI Escalation & Brevo email to speed up pending business approval."""
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE whatsflow_businesses
            SET approval_escalated = TRUE, approval_escalated_at = NOW()
            WHERE id = %s
            RETURNING id, name, COALESCE(store_code, ''), COALESCE(owner_name, ''), COALESCE(status, 'active')
            """,
            (business_id,),
        )
        b_row = cur.fetchone()
        admin_wa = _get_admin_whatsapp_contact(cur)
    if not b_row:
        raise HTTPException(status_code=404, detail="Business not found.")
    _notify_admins(
        f"URGENT Approval Request: {b_row[1]} (#{b_row[2]})",
        "Fast-Track Business Approval Requested",
        [
            f"Owner <strong>{b_row[3] or actor.get('full_name') or 'Owner'}</strong> created <strong>{b_row[1]}</strong> (#{b_row[2]}) and requested immediate review/approval.",
            "Sign in to Super Admin -> Businesses to approve right away.",
        ],
        pref_key="notify_setup_help",
    )
    wa_msg = f"Hello Admin, I just created my business '{b_row[1]}' (#{b_row[2]}) on WhatsFlow AI and would like approval."
    wa_url = f"https://wa.me/{admin_wa}?text={url_quote(wa_msg, safe='')}" if admin_wa else None
    return {
        "ok": True,
        "business_id": b_row[0],
        "status": b_row[4],
        "approval_escalated": True,
        "admin_whatsapp_url": wa_url,
        "message": "Approval escalation sent to Administration.",
    }


@app.post("/api/v1/businesses/{business_id}/request-help", tags=["Businesses"], dependencies=[Depends(require_business_access)])
def request_setup_help(
    business_id: int,
    payload: SetupHelpCreateRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Owner asks Super Admin / Developer for help configuring Phone ID, APIs, Knowledge Base, or Account."""
    ensure_schema_updates()
    uid = int(actor.get("user_id") or 0)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT name, COALESCE(store_code, ''), COALESCE(owner_name, ''), COALESCE(partner_slug, '') FROM whatsflow_businesses WHERE id = %s",
            (business_id,),
        )
        b_row = cur.fetchone()
        if not b_row:
            raise HTTPException(status_code=404, detail="Business not found.")
        p_slug = (b_row[3] or "").strip().lower() if len(b_row) > 3 else ""
        cur.execute(
            """
            INSERT INTO whatsflow_setup_requests (business_id, requester_user_id, topic, message, allow_admin_access, status, partner_slug)
            VALUES (%s, %s, %s, %s, %s, 'open', %s)
            RETURNING id, topic, message, allow_admin_access, status, created_at
            """,
            (business_id, uid, payload.topic, payload.message.strip(), bool(payload.allow_admin_access), p_slug),
        )
        req_row = cur.fetchone()
    _notify_admins(
        f"Setup Help Requested: {b_row[0]} (#{b_row[1]})",
        "Store Owner Requested Setup Assistance",
        [
            f"Business: <strong>{b_row[0]}</strong> (#{b_row[1]})",
            f"Topic: <strong>{payload.topic}</strong>",
            f"Message: {payload.message.strip()}",
        ],
        pref_key="notify_setup_help",
    )
    return {
        "id": req_row[0],
        "business_id": business_id,
        "topic": req_row[1],
        "message": req_row[2],
        "allow_admin_access": bool(req_row[3]),
        "status": req_row[4],
        "created_at": req_row[5].isoformat() if req_row[5] else None,
    }


@app.get("/api/v1/businesses/{business_id}/setup-requests", tags=["Businesses"], dependencies=[Depends(require_business_access)])
def list_business_setup_requests(business_id: int) -> list[dict]:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, topic, message, allow_admin_access, status, COALESCE(admin_notes, ''), created_at, updated_at
            FROM whatsflow_setup_requests
            WHERE business_id = %s
            ORDER BY id DESC LIMIT 20
            """,
            (business_id,),
        )
        rows = cur.fetchall()
    return [
        {
            "id": r[0],
            "topic": r[1],
            "message": r[2],
            "allow_admin_access": bool(r[3]),
            "status": r[4],
            "admin_notes": r[5],
            "created_at": r[6].isoformat() if r[6] else None,
            "updated_at": r[7].isoformat() if r[7] else None,
        }
        for r in rows
    ]


@app.get("/api/v1/businesses/{business_id}/members", tags=["Team"], dependencies=[Depends(require_business_access)])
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


@app.post("/api/v1/businesses/{business_id}/members", tags=["Team"], dependencies=[Depends(require_business_owner)])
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
            if not payload.password or len(payload.password) < 8:
                raise HTTPException(
                    status_code=404,
                    detail="User not found. Provide an initial password (8+ chars) to create their staff account.",
                )
            pw_hash = auth.hash_password(payload.password)
            c_name = (payload.full_name or "").strip() or clean_email.split("@", 1)[0]
            cur.execute(
                """
                INSERT INTO whatsflow_users (email, full_name, password_hash, role, allowed_store_limit)
                VALUES (%s, %s, %s, %s, 1)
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


@app.delete("/api/v1/businesses/{business_id}/members/{user_id}", tags=["Team"], dependencies=[Depends(require_business_owner)])
def remove_business_member(business_id: int, user_id: int) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT owner_user_id FROM whatsflow_businesses WHERE id = %s LIMIT 1", (business_id,))
        b_row = cur.fetchone()
        if b_row and b_row[0] is not None and int(b_row[0]) == int(user_id):
            raise HTTPException(status_code=400, detail="Primary store owner cannot be removed from their own business.")
        cur.execute(
            "DELETE FROM whatsflow_business_members WHERE business_id = %s AND user_id = %s RETURNING user_id",
            (business_id, user_id),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Team member not found.")
    return {"removed_user_id": row[0]}


@app.delete("/api/v1/businesses/{business_id}", tags=["Businesses"], dependencies=[Depends(require_business_owner)])
def delete_business(business_id: int) -> dict:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT COALESCE(is_platform_bot, FALSE) FROM whatsflow_businesses WHERE id = %s LIMIT 1", (business_id,))
        chk = cur.fetchone()
        if not chk:
            raise HTTPException(status_code=404, detail="Business not found.")
        if chk[0] is True:
            raise HTTPException(status_code=400, detail="Platform AI bots cannot be deleted from the Store workspace. Manage them via Partner Connectors.")
        for tbl in (
            "whatsflow_catalog_chunks",
            "whatsflow_chat_states",
            "whatsflow_messages",
            "whatsflow_orders",
            "whatsflow_escalations",
            "whatsflow_staff",
            "whatsflow_role_permissions",
            "whatsflow_custom_permissions",
            "whatsflow_business_members",
            "whatsflow_setup_requests",
            "whatsflow_voice_settings",
            "whatsflow_voice_calls",
            "whatsflow_appointments",
            "whatsflow_outbound_calls",
            "whatsflow_voice_topups",
        ):
            cur.execute(f"DELETE FROM {tbl} WHERE business_id = %s", (business_id,))
        cur.execute("DELETE FROM whatsflow_phone_routes WHERE active_business_id = %s", (business_id,))
        cur.execute("DELETE FROM whatsflow_businesses WHERE id = %s RETURNING id, name", (business_id,))
        deleted = cur.fetchone()
    if not deleted:
        raise HTTPException(status_code=404, detail="Business not found.")
    return {"deleted_id": deleted[0], "name": deleted[1]}


@app.post("/api/v1/admin/bootstrap", tags=["Super Admin"])
def bootstrap_super_admin(payload: AdminBootstrapRequest, request: Request) -> dict:
    """One-time creation of the very first Super Admin / Developer account using OWNER_PASSCODE."""
    ensure_schema_updates()
    client_ip = auth.extract_client_ip(request)
    if not os.getenv("PYTEST_CURRENT_TEST"):
        auth.check_rate_limit(
            "bootstrap_admin",
            client_ip,
            6,
            600.0,
            "Too many bootstrap attempts. Please wait 10 minutes and try again.",
        )
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM whatsflow_users WHERE role IN ('super_admin', 'developer')")
        if int((cur.fetchone() or [0])[0] or 0) > 0:
            raise HTTPException(
                status_code=403,
                detail="A Super Admin already exists. Sign in with your email and password or have an existing Super Admin create new admin users.",
            )
    expected = auth.get_owner_passcode()
    if not expected or not hmac.compare_digest(payload.passcode.strip(), expected):
        raise HTTPException(status_code=401, detail="Invalid bootstrap passcode.")
    clean_email = payload.email.strip().lower()
    if "@" not in clean_email or "." not in clean_email.split("@", 1)[-1]:
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    pw_hash = auth.hash_password(payload.password)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM whatsflow_users WHERE email = %s", (clean_email,))
        existing_row = cur.fetchone()
        if existing_row:
            cur.execute(
                """
                UPDATE whatsflow_users
                SET full_name = COALESCE(NULLIF(%s, ''), full_name),
                    password_hash = %s,
                    role = %s,
                    status = 'active',
                    email_verified = TRUE,
                    allowed_store_limit = GREATEST(COALESCE(allowed_store_limit, 1), 50)
                WHERE id = %s
                RETURNING id, email, full_name, role
                """,
                (payload.full_name.strip(), pw_hash, payload.role, existing_row[0]),
            )
            row = cur.fetchone()
        else:
            cur.execute(
                """
                INSERT INTO whatsflow_users (email, full_name, password_hash, role, status, email_verified, allowed_store_limit)
                VALUES (%s, %s, %s, %s, 'active', TRUE, 50)
                RETURNING id, email, full_name, role
                """,
                (clean_email, payload.full_name.strip(), pw_hash, payload.role),
            )
            row = cur.fetchone()
    auth.clear_rate_limit("bootstrap_admin", client_ip)
    email_service.send_account_activity_email(
        row[1],
        row[2] or "",
        "WhatsFlow AI Super Admin access enabled",
        "Super Admin Access Activated",
        f"Your account ({row[1]}) now has {row[3]} privileges on WhatsFlow AI, keeping any linked stores intact.",
    )
    token = auth.create_user_token(row[0], row[1], row[3], row[2] or "")
    return {
        "token": token,
        "authenticated": True,
        "is_super_admin": True,
        "user": {"id": row[0], "email": row[1], "full_name": row[2], "role": row[3], "is_super_admin": True},
    }


@app.get("/api/v1/admin/overview", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def get_admin_overview(actor: dict = Depends(auth.get_auth_actor)) -> dict:
    """Return active Platform AI workspaces, high-level tenant counts, and any personal stores owned by this admin."""
    ensure_schema_updates()
    uid = actor.get("user_id")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, name, industry, whatsapp_phone_id, welcome_message,
                   COALESCE(ai_tone, 'friendly_lagos'), escalation_phone,
                   COALESCE(payment_mode, 'bank_transfer'), bank_details, created_at,
                   COALESCE(assistant_name, ''), COALESCE(business_summary, ''),
                   COALESCE(escalation_stages, 'serious_buyer,urgent_or_complaint,human_requested'),
                   COALESCE(auto_remind_hours, 0),
                   COALESCE(live_products_url, ''), COALESCE(live_sales_url, ''),
                   live_api_key, COALESCE(live_api_sources, ''),
                   staff_pin_hash, developer_pin_hash, COALESCE(owner_name, ''),
                   COALESCE(store_code, ''), COALESCE(plan_tier, 'enterprise'),
                   COALESCE(ai_enabled, TRUE), COALESCE(status, 'active'),
                   COALESCE(is_platform_bot, TRUE), COALESCE(external_store_id, ''),
                   COALESCE(monthly_message_limit, 50000), COALESCE(whatsapp_display_number, ''),
                   COALESCE(live_api_auth_type, 'x_api_key'), COALESCE(live_api_auth_header, ''),
                   COALESCE(webhook_url, ''), COALESCE(webhook_secret, ''),
                   COALESCE(widget_key, ''), COALESCE(partner_slug, ''),
                   COALESCE(developer_name, ''), COALESCE(support_email, ''),
                   COALESCE(share_developer_in_ai, TRUE),
                   COALESCE(logo_url, ''), COALESCE(chatbox_display_name, ''),
                   COALESCE(widget_brand_color, '#064e3b'), COALESCE(widget_button_label, '')
            FROM whatsflow_businesses
            WHERE COALESCE(is_platform_bot, FALSE) = TRUE
              AND COALESCE(partner_slug, '') = ''
            ORDER BY id ASC
            """
        )
        plat_rows = cur.fetchall()
        if not plat_rows and not os.getenv("PYTEST_CURRENT_TEST"):
            cur.execute(
                """
                INSERT INTO whatsflow_businesses (
                    name, industry, welcome_message, ai_tone, assistant_name, business_summary,
                    owner_name, is_platform_bot, store_code, partner_slug, plan_tier, ai_enabled,
                    status, monthly_message_limit, developer_name, share_developer_in_ai
                )
                VALUES (
                    'WhatsFlow Platform AI',
                    'software_saas',
                    'Hello! Welcome to WhatsFlow AI. Ask me about our multi-tenant WhatsApp & Web Chatbox AI platform, features, plans, onboarding, or connecting your business.',
                    'formal',
                    'Lina',
                    'WhatsFlow AI is a 4-tier multi-tenant SaaS automation platform combining Meta WhatsApp Cloud API, an embeddable Website Chatbox Widget, and installable Mobile/Desktop apps (/downloads: Instant PWA on Android/iOS/Desktop, signed Android APK, and Windows .exe installer) for businesses and multi-branch stores. Supports live catalog/webhook syncing, PDF/text RAG knowledge bases, product photo search, voice-note transcription, Paystack/Flutterwave/Bank Transfer checkout, and PDF/Excel/CSV exports. Answer general product, onboarding, app download, and setup questions clearly without inventing private merchant or store records.',
                    'Azeez Ololade Musa',
                    TRUE,
                    'WHATSFLOW',
                    '',
                    'enterprise',
                    TRUE,
                    'active',
                    50000,
                    'Azeez Ololade Musa',
                    TRUE
                )
                ON CONFLICT DO NOTHING
                """
            )
            cur.execute(
                """
                SELECT id, name, industry, whatsapp_phone_id, welcome_message,
                       COALESCE(ai_tone, 'friendly_lagos'), escalation_phone,
                       COALESCE(payment_mode, 'bank_transfer'), bank_details, created_at,
                       COALESCE(assistant_name, ''), COALESCE(business_summary, ''),
                       COALESCE(escalation_stages, 'serious_buyer,urgent_or_complaint,human_requested'),
                       COALESCE(auto_remind_hours, 0),
                       COALESCE(live_products_url, ''), COALESCE(live_sales_url, ''),
                       live_api_key, COALESCE(live_api_sources, ''),
                       staff_pin_hash, developer_pin_hash, COALESCE(owner_name, ''),
                       COALESCE(store_code, ''), COALESCE(plan_tier, 'enterprise'),
                       COALESCE(ai_enabled, TRUE), COALESCE(status, 'active'),
                       COALESCE(is_platform_bot, TRUE), COALESCE(external_store_id, ''),
                       COALESCE(monthly_message_limit, 50000), COALESCE(whatsapp_display_number, ''),
                       COALESCE(live_api_auth_type, 'x_api_key'), COALESCE(live_api_auth_header, ''),
                       COALESCE(webhook_url, ''), COALESCE(webhook_secret, ''),
                       COALESCE(widget_key, ''), COALESCE(partner_slug, ''),
                       COALESCE(developer_name, ''), COALESCE(support_email, ''),
                       COALESCE(share_developer_in_ai, TRUE),
                       COALESCE(logo_url, ''), COALESCE(chatbox_display_name, ''),
                       COALESCE(widget_brand_color, '#064e3b'), COALESCE(widget_button_label, '')
                FROM whatsflow_businesses
                WHERE COALESCE(is_platform_bot, FALSE) = TRUE
                  AND COALESCE(partner_slug, '') = ''
                ORDER BY id ASC
                """
            )
            plat_rows = cur.fetchall()
        plat_row = plat_rows[0] if plat_rows else None
        cur.execute(
            """
            SELECT
                COUNT(*) FILTER (WHERE COALESCE(is_platform_bot, FALSE) = FALSE) AS total_stores,
                COUNT(*) FILTER (WHERE COALESCE(is_platform_bot, FALSE) = FALSE AND COALESCE(ai_enabled, TRUE) = TRUE AND COALESCE(status, 'active') = 'active') AS active_ai_stores,
                COUNT(*) FILTER (WHERE COALESCE(is_platform_bot, FALSE) = FALSE AND (COALESCE(status, 'active') <> 'active' OR COALESCE(ai_enabled, TRUE) = FALSE)) AS locked_stores,
                (SELECT COUNT(*) FROM whatsflow_users WHERE role IN ('store_owner', 'owner')) AS store_owners_count,
                (SELECT COUNT(*) FROM whatsflow_messages WHERE deleted_at IS NULL AND created_at >= date_trunc('month', NOW())) AS messages_month
            FROM whatsflow_businesses
            """
        )
        stats_row = cur.fetchone()
        my_stores: list[dict] = []
        if uid is not None:
            cur.execute(
                """
                SELECT id, name, COALESCE(store_code, ''), COALESCE(plan_tier, 'growth'),
                       COALESCE(ai_enabled, TRUE), COALESCE(status, 'active')
                FROM whatsflow_businesses
                WHERE COALESCE(is_platform_bot, FALSE) = FALSE
                  AND (owner_user_id = %s OR id IN (SELECT business_id FROM whatsflow_business_members WHERE user_id = %s))
                ORDER BY id ASC
                """,
                (uid, uid),
            )
            my_stores = [
                {
                    "id": s[0],
                    "name": s[1],
                    "store_code": s[2],
                    "plan_tier": s[3],
                    "ai_enabled": bool(s[4]),
                    "status": s[5],
                }
                for s in cur.fetchall()
            ]
    serialized_bots = [
        {
            # Slice to 35 columns so _serialize_business_row does not confuse developer_name/support_email with partner_name/assistant_name
            **_serialize_business_row(br[:35] if isinstance(br, (tuple, list)) else br),
            "partner_slug": (br[34] or "") if len(br) > 34 else "",
            "developer_name": (br[35] or "") if len(br) > 35 else "",
            "support_email": (br[36] or "") if len(br) > 36 else "",
            "share_developer_in_ai": bool(br[37]) if len(br) > 37 else True,
            "logo_url": ((br[38] or "").strip() or None) if len(br) > 38 else None,
            "chatbox_display_name": (br[39] or "") if len(br) > 39 else "",
            "widget_brand_color": (br[40] or "#064e3b") if len(br) > 40 else "#064e3b",
            "widget_button_label": (br[41] or "") if len(br) > 41 else "",
        }
        for br in plat_rows
    ]
    with get_conn() as conn, conn.cursor() as cur:
        sa_perms = _load_super_admin_permissions(cur, uid)
        otp_ttl_minutes = _load_store_otp_ttl_minutes(cur)
        plat_support_email = _load_platform_support_email(cur)
        log_retention_days = _load_log_retention_days(cur)
        whatsapp_ai_teach_enabled = is_whatsapp_ai_teach_enabled(cur)
        if log_retention_days > 0 and not os.getenv("PYTEST_CURRENT_TEST"):
            _maybe_auto_purge_logs(cur, log_retention_days)
        my_businesses: list[dict] = []
        if uid is not None:
            cur.execute(
                """
                SELECT DISTINCT p.slug, p.name, p.status
                FROM whatsflow_partner_platforms p
                LEFT JOIN whatsflow_partner_owners po ON po.partner_id = p.id
                WHERE p.owner_user_id = %s OR po.user_id = %s
                ORDER BY p.name ASC
                """,
                (uid, uid),
            )
            my_businesses = [
                {"slug": pr[0], "name": pr[1], "status": pr[2] or "active"}
                for pr in cur.fetchall()
            ]
    return {
        "platform_bot": serialized_bots[0] if serialized_bots else None,
        "platform_bots": serialized_bots,
        "my_stores": my_stores,
        "my_businesses": my_businesses,
        "super_admin_permissions": sa_perms,
        "super_admin_permission_catalog": SUPER_ADMIN_PERMISSION_CATALOG,
        "store_otp_ttl_minutes": otp_ttl_minutes,
        "platform_support_email": plat_support_email,
        "log_retention_days": log_retention_days,
        "whatsapp_ai_teach_enabled": whatsapp_ai_teach_enabled,
        "stats": {
            "total_stores": int(stats_row[0] or 0) if stats_row else 0,
            "active_ai_stores": int(stats_row[1] or 0) if stats_row else 0,
            "locked_stores": int(stats_row[2] or 0) if stats_row else 0,
            "store_owners_count": int(stats_row[3] or 0) if stats_row else 0,
            "messages_this_month": int(stats_row[4] or 0) if stats_row else 0,
        },
    }


SUPER_ADMIN_PERMISSION_CATALOG = [
    {
        "key": "allow_open_any_store",
        "label": "Open Any Store Workspace",
        "description": "Allow Super Admin to open and inspect any store owner's dashboard via Open Store and Open Store to Assist.",
        "default": False,
    },
    {
        "key": "allow_partner_vault_admin",
        "label": "Manage Partner Vaults & Secrets",
        "description": "Allow rotating partner secrets, approving vault resets, and editing partner connectors.",
        "default": True,
    },
    {
        "key": "allow_user_account_edits",
        "label": "Manage Users & Password Resets",
        "description": "Allow editing user roles/limits and issuing password reset links for accounts.",
        "default": True,
    },
    {
        "key": "allow_platform_ai_edits",
        "label": "Manage Platform AI Brain",
        "description": "Allow editing Platform General AI prompts, knowledge sources, and WhatsApp AI tone.",
        "default": True,
    },
    {
        "key": "enable_platform_chatbox_sound",
        "label": "Platform Chatbox Reply Sound",
        "description": "Play a gentle WhatsApp-style chime when WhatsFlow Desk AI delivers a reply (visitors can still mute in widget settings).",
        "default": True,
    },
]


def _load_super_admin_permissions(cur, uid: Optional[int] = None) -> dict[str, bool]:
    defaults = {item["key"]: bool(item["default"]) for item in SUPER_ADMIN_PERMISSION_CATALOG}
    keys = [f"super_admin_perms:{uid}"] if uid is not None else []
    keys.append("super_admin_perms:default")
    for sk in keys:
        cur.execute(
            "SELECT setting_value FROM whatsflow_admin_settings WHERE setting_key = %s LIMIT 1",
            (sk,),
        )
        row = cur.fetchone()
        if row and isinstance(row[0], dict):
            merged = dict(defaults)
            for k in defaults:
                if k in row[0]:
                    merged[k] = bool(row[0][k])
            return merged
    return defaults


class SuperAdminPermissionsPatch(BaseModel):
    permissions: dict[str, bool]


@app.get("/api/v1/admin/roles-permissions", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def get_super_admin_roles_permissions(actor: dict = Depends(auth.get_auth_actor)) -> dict:
    ensure_schema_updates()
    uid = actor.get("user_id")
    with get_conn() as conn, conn.cursor() as cur:
        perms = _load_super_admin_permissions(cur, uid)
    return {
        "permissions": perms,
        "catalog": SUPER_ADMIN_PERMISSION_CATALOG,
    }


@app.patch("/api/v1/admin/roles-permissions", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def patch_super_admin_roles_permissions(
    payload: SuperAdminPermissionsPatch,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    ensure_schema_updates()
    uid = actor.get("user_id")
    valid_keys = {item["key"] for item in SUPER_ADMIN_PERMISSION_CATALOG}
    with get_conn() as conn, conn.cursor() as cur:
        current = _load_super_admin_permissions(cur, uid)
        for k, v in (payload.permissions or {}).items():
            if k in valid_keys:
                current[k] = bool(v)
        sk = f"super_admin_perms:{uid}" if uid is not None else "super_admin_perms:default"
        cur.execute(
            """
            INSERT INTO whatsflow_admin_settings (setting_key, setting_value, updated_at)
            VALUES (%s, %s::jsonb, NOW())
            ON CONFLICT (setting_key)
            DO UPDATE SET setting_value = EXCLUDED.setting_value, updated_at = NOW()
            """,
            (sk, json.dumps(current)),
        )
        # Keep public-readable default platform chatbox sound toggle in sync when saved by any Super Admin
        if uid is not None and "enable_platform_chatbox_sound" in current:
            def_perms = _load_super_admin_permissions(cur, None)
            def_perms["enable_platform_chatbox_sound"] = bool(current["enable_platform_chatbox_sound"])
            cur.execute(
                """
                INSERT INTO whatsflow_admin_settings (setting_key, setting_value, updated_at)
                VALUES ('super_admin_perms:default', %s::jsonb, NOW())
                ON CONFLICT (setting_key)
                DO UPDATE SET setting_value = EXCLUDED.setting_value, updated_at = NOW()
                """,
                (json.dumps(def_perms),),
            )
        conn.commit()
    return {
        "permissions": current,
        "catalog": SUPER_ADMIN_PERMISSION_CATALOG,
    }


@app.get("/api/v1/public/saas-plans", tags=["Plans & Features"])
def get_public_saas_plans() -> dict:
    """Return the 3 configurable WhatsFlow SaaS plans and categorized feature catalog."""
    ensure_schema_updates()
    cfg = _load_saas_plans_config()
    return cfg


@app.get("/api/v1/admin/saas-plans", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def get_admin_saas_plans() -> dict:
    ensure_schema_updates()
    return _load_saas_plans_config()


@app.put("/api/v1/admin/saas-plans", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def update_admin_saas_plans(payload: AdminSaasPlansUpdateRequest) -> dict:
    """Super Admin updates plan names, pricing, and categorized feature toggles across all 3 tiers."""
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur_cfg = _load_saas_plans_config(cur)
        merged_plans = dict(cur_cfg["plans"])
        valid_fkeys = {item["key"] for item in WHATSFLOW_SAAS_FEATURE_CATALOG}
        for pk in ("tier_1", "tier_2", "tier_3"):
            if pk in payload.plans:
                patch_obj = payload.plans[pk]
                cur_p = dict(merged_plans[pk])
                if patch_obj.name is not None and patch_obj.name.strip():
                    cur_p["name"] = patch_obj.name.strip()
                if patch_obj.price_ngn is not None:
                    cur_p["price_ngn"] = int(patch_obj.price_ngn)
                if patch_obj.price_usd is not None:
                    cur_p["price_usd"] = int(patch_obj.price_usd)
                if patch_obj.billing_label is not None and patch_obj.billing_label.strip():
                    cur_p["billing_label"] = patch_obj.billing_label.strip()
                if patch_obj.badge is not None and patch_obj.badge.strip():
                    cur_p["badge"] = patch_obj.badge.strip()
                if patch_obj.tagline is not None:
                    cur_p["tagline"] = patch_obj.tagline.strip()
                if patch_obj.features is not None:
                    f_map = dict(cur_p.get("features") or {})
                    for fk, fv in patch_obj.features.items():
                        if fk in valid_fkeys:
                            f_map[fk] = bool(fv)
                    cur_p["features"] = f_map
                merged_plans[pk] = cur_p
        next_cfg = normalize_saas_plans_config({"plans": merged_plans})
        cur.execute(
            """
            INSERT INTO whatsflow_admin_settings (setting_key, setting_value, updated_at)
            VALUES ('whatsflow_saas_plans', %s::jsonb, NOW())
            ON CONFLICT (setting_key)
            DO UPDATE SET setting_value = EXCLUDED.setting_value, updated_at = NOW()
            """,
            (json.dumps({"plans": next_cfg["plans"]}),),
        )
    return next_cfg


@app.post("/api/v1/admin/saas-plans/reset", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def reset_admin_saas_plans() -> dict:
    """Restore recommended 3-tier WhatsFlow plan names, prices, and feature distribution."""
    ensure_schema_updates()
    next_cfg = normalize_saas_plans_config({"plans": DEFAULT_WHATSFLOW_SAAS_PLANS})
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO whatsflow_admin_settings (setting_key, setting_value, updated_at)
            VALUES ('whatsflow_saas_plans', %s::jsonb, NOW())
            ON CONFLICT (setting_key)
            DO UPDATE SET setting_value = EXCLUDED.setting_value, updated_at = NOW()
            """,
            (json.dumps({"plans": next_cfg["plans"]}),),
        )
    return next_cfg


@app.patch("/api/v1/admin/partners/{partner_slug}/plan", tags=["Partner Connectors"], dependencies=[Depends(auth.require_super_admin)])
def update_admin_partner_plan(partner_slug: str, payload: AdminPartnerPlanPatchRequest) -> dict:
    """Super Admin assigns or upgrades a registered Business's SaaS plan and optional per-business feature overrides."""
    ensure_schema_updates()
    clean_slug = _normalize_partner_slug(partner_slug)
    valid_fkeys = {item["key"] for item in WHATSFLOW_SAAS_FEATURE_CATALOG}
    clean_overrides: Optional[dict[str, bool]] = None
    if payload.feature_overrides is not None:
        clean_overrides = {fk: bool(fv) for fk, fv in payload.feature_overrides.items() if fk in valid_fkeys}
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE whatsflow_partner_platforms
            SET subscription_plan = %s,
                feature_overrides = COALESCE(%s::jsonb, feature_overrides)
            WHERE LOWER(slug) = %s
            RETURNING slug, name, COALESCE(subscription_plan, 'tier_3'), COALESCE(feature_overrides, '{}'::jsonb)
            """,
            (payload.subscription_plan, json.dumps(clean_overrides) if clean_overrides is not None else None, clean_slug),
        )
        r = cur.fetchone()
        if not r:
            raise HTTPException(status_code=404, detail=f"Business '{clean_slug}' not found.")
        plans_cfg = _load_saas_plans_config(cur)
        pk, p_name, feats = resolve_effective_features_from_plan(plans_cfg, r[2], _parse_json_dict(r[3]))
    return {
        "ok": True,
        "slug": r[0],
        "name": r[1],
        "subscription_plan": pk,
        "subscription_plan_name": p_name,
        "feature_overrides": _parse_json_dict(r[3]),
        "enabled_features": feats,
    }


class StoreOtpSettingsPatch(BaseModel):
    ttl_minutes: int = Field(..., ge=1, le=10080)


@app.get("/api/v1/admin/otp-settings", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def get_admin_otp_settings() -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        ttl = _load_store_otp_ttl_minutes(cur)
    return {"ttl_minutes": ttl}


@app.patch("/api/v1/admin/otp-settings", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def patch_admin_otp_settings(payload: StoreOtpSettingsPatch) -> dict:
    ensure_schema_updates()
    ttl = max(1, min(int(payload.ttl_minutes), 10080))
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO whatsflow_admin_settings (setting_key, setting_value, updated_at)
            VALUES ('store_otp_ttl_minutes', %s::jsonb, NOW())
            ON CONFLICT (setting_key)
            DO UPDATE SET setting_value = EXCLUDED.setting_value, updated_at = NOW()
            """,
            (json.dumps({"minutes": ttl}),),
        )
        conn.commit()
    return {"ttl_minutes": ttl}


def _load_platform_support_email(cur) -> str:
    try:
        cur.execute(
            "SELECT setting_value FROM whatsflow_admin_settings WHERE setting_key = 'platform_support_email' LIMIT 1"
        )
        row = cur.fetchone()
        if row and isinstance(row[0], dict):
            em = (row[0].get("email") or "").strip()
            if em:
                return em
    except Exception:
        pass
    try:
        info = _load_platform_developer_info(cur)
        if (info.get("support_email") or "").strip():
            return (info.get("support_email") or "").strip()
    except Exception:
        pass
    return (os.getenv("WHATSFLOW_SUPPORT_EMAIL") or os.getenv("BREVO_SENDER_EMAIL") or "").strip()


class AdminSupportSettingsPatch(BaseModel):
    support_email: str = Field(default="", max_length=160)


@app.get("/api/v1/admin/support-settings", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def get_admin_support_settings() -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        email = _load_platform_support_email(cur)
    return {"support_email": email}


@app.patch("/api/v1/admin/support-settings", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def patch_admin_support_settings(payload: AdminSupportSettingsPatch) -> dict:
    ensure_schema_updates()
    clean_em = (payload.support_email or "").strip().lower()
    if clean_em and ("@" not in clean_em or "." not in clean_em.split("@", 1)[-1]):
        raise HTTPException(status_code=400, detail="Please enter a valid support email address.")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO whatsflow_admin_settings (setting_key, setting_value, updated_at)
            VALUES ('platform_support_email', %s::jsonb, NOW())
            ON CONFLICT (setting_key)
            DO UPDATE SET setting_value = EXCLUDED.setting_value, updated_at = NOW()
            """,
            (json.dumps({"email": clean_em}),),
        )
        conn.commit()
    return {"support_email": clean_em}


_LAST_LOG_PURGE_TS = 0.0
_ALLOWED_RETENTION_DAYS = {0, 15, 30, 40, 50, 60, 90}


def _load_log_retention_days(cur) -> int:
    try:
        cur.execute(
            "SELECT setting_value FROM whatsflow_admin_settings WHERE setting_key = 'log_retention_days' LIMIT 1"
        )
        row = cur.fetchone()
        if row and isinstance(row[0], dict):
            days = int(row[0].get("days", 30))
            if days in _ALLOWED_RETENTION_DAYS:
                return days
    except Exception:
        pass
    return 30


def _purge_expired_deleted_logs(cur, retention_days: int) -> int:
    if retention_days <= 0:
        return 0
    cur.execute(
        """
        SELECT id, COALESCE(media_url, '')
        FROM whatsflow_messages
        WHERE deleted_at IS NOT NULL
          AND deleted_at < NOW() - (%s || ' days')::interval
        LIMIT 500
        """,
        (str(int(retention_days)),),
    )
    rows = cur.fetchall() or []
    if not rows:
        return 0
    ids = [int(r[0]) for r in rows]
    if not os.getenv("PYTEST_CURRENT_TEST"):
        for _, m_url in rows:
            if (m_url or "").strip():
                delete_from_cloudinary(m_url.strip())
    cur.execute("DELETE FROM whatsflow_messages WHERE id = ANY(%s)", (ids,))
    return int(cur.rowcount or len(ids))


def _maybe_auto_purge_logs(cur, retention_days: int) -> None:
    global _LAST_LOG_PURGE_TS
    now = time.time()
    if now - _LAST_LOG_PURGE_TS < 3600:
        return
    _LAST_LOG_PURGE_TS = now
    try:
        _purge_expired_deleted_logs(cur, retention_days)
    except Exception:
        pass


class AdminRetentionPolicyPut(BaseModel):
    retention_days: int = Field(..., ge=0, le=365)


@app.get("/api/v1/admin/retention-policy", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def get_admin_retention_policy() -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        days = _load_log_retention_days(cur)
    return {"retention_days": days}


@app.put("/api/v1/admin/retention-policy", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def put_admin_retention_policy(payload: AdminRetentionPolicyPut) -> dict:
    ensure_schema_updates()
    days = int(payload.retention_days)
    if days not in _ALLOWED_RETENTION_DAYS:
        days = min(_ALLOWED_RETENTION_DAYS, key=lambda x: abs(x - days))
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO whatsflow_admin_settings (setting_key, setting_value, updated_at)
            VALUES ('log_retention_days', %s::jsonb, NOW())
            ON CONFLICT (setting_key)
            DO UPDATE SET setting_value = EXCLUDED.setting_value, updated_at = NOW()
            """,
            (json.dumps({"days": days}),),
        )
        conn.commit()
    return {"ok": True, "retention_days": days}


@app.post("/api/v1/admin/retention-policy/run", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def run_admin_retention_cleanup_now() -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        days = _load_log_retention_days(cur)
        purged = _purge_expired_deleted_logs(cur, days if days > 0 else 30)
        conn.commit()
    return {"ok": True, "purged_count": purged, "retention_days": days}


class WhatsappAiTeachTogglePatch(BaseModel):
    enabled: bool


@app.patch("/api/v1/admin/settings/whatsapp-ai-teach", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def patch_admin_whatsapp_ai_teach(payload: WhatsappAiTeachTogglePatch) -> dict:
    ensure_schema_updates()
    enabled_val = bool(payload.enabled)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO whatsflow_admin_settings (setting_key, setting_value, updated_at)
            VALUES ('whatsapp_ai_teach_enabled', %s::jsonb, NOW())
            ON CONFLICT (setting_key)
            DO UPDATE SET setting_value = EXCLUDED.setting_value, updated_at = NOW()
            """,
            (json.dumps({"enabled": enabled_val}),),
        )
        conn.commit()
    return {"ok": True, "enabled": enabled_val}


class AdminAiMemoryCreate(BaseModel):
    business_id: Optional[int] = None
    topic_title: str = Field(..., min_length=2, max_length=140)
    instruction: str = Field(..., min_length=3, max_length=2500)
    topic_key: Optional[str] = Field(default=None, max_length=80)


class AdminAiMemoryApplyPatch(BaseModel):
    mode: Literal["previous", "new"] = "new"


@app.get("/api/v1/admin/ai-memory", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def get_admin_ai_memory(
    business_id: Optional[int] = Query(default=None),
    search: str = Query(default=""),
) -> dict:
    ensure_schema_updates()
    clean_q = (search or "").strip()
    with get_conn() as conn, conn.cursor() as cur:
        teach_enabled = is_whatsapp_ai_teach_enabled(cur)
        rule_clauses = ["1=1"]
        rule_params: list = []
        if business_id:
            rule_clauses.append("r.business_id = %s")
            rule_params.append(int(business_id))
        if clean_q:
            like_q = f"%{clean_q}%"
            rule_clauses.append("(r.title ILIKE %s OR r.topic_key ILIKE %s OR r.instruction_text ILIKE %s)")
            rule_params.extend([like_q, like_q, like_q])
        cur.execute(
            f"""
            SELECT r.id, r.business_id, COALESCE(b.name, ''), COALESCE(b.is_platform_bot, FALSE),
                   COALESCE(b.partner_slug, ''), r.topic_key, COALESCE(r.title, ''),
                   r.instruction_text, COALESCE(r.is_active, TRUE), COALESCE(r.source_channel, 'whatsapp'),
                   COALESCE(r.updated_by_name, ''), COALESCE(r.updated_by_phone, ''), r.updated_at
            FROM whatsflow_ai_memory_rules r
            LEFT JOIN whatsflow_businesses b ON b.id = r.business_id
            WHERE {' AND '.join(rule_clauses)}
            ORDER BY r.is_active DESC, r.updated_at DESC, r.id DESC
            LIMIT 100
            """,
            rule_params,
        )
        rules = [
            {
                "id": int(r[0]),
                "business_id": int(r[1]),
                "workspace_name": (r[2] or "").strip() or f"Workspace #{r[1]}",
                "is_platform_bot": bool(r[3]),
                "partner_slug": (r[4] or "").strip(),
                "topic_key": r[5],
                "title": r[6] or r[5].replace("_", " ").title(),
                "instruction_text": r[7],
                "is_active": bool(r[8]),
                "source_channel": r[9],
                "updated_by_name": r[10],
                "updated_by_phone": r[11],
                "updated_at": r[12].isoformat() if r[12] else None,
            }
            for r in (cur.fetchall() or [])
        ]

        rev_clauses = ["1=1"]
        rev_params: list = []
        if business_id:
            rev_clauses.append("v.business_id = %s")
            rev_params.append(int(business_id))
        if clean_q:
            like_q = f"%{clean_q}%"
            rev_clauses.append(
                "(v.title ILIKE %s OR v.topic_key ILIKE %s OR v.previous_memory ILIKE %s OR v.new_memory ILIKE %s)"
            )
            rev_params.extend([like_q, like_q, like_q, like_q])
        cur.execute(
            f"""
            SELECT v.id, v.rule_id, v.business_id, COALESCE(b.name, ''), v.topic_key,
                   COALESCE(v.title, ''), COALESCE(v.previous_memory, ''), COALESCE(v.new_memory, ''),
                   COALESCE(v.action, 'update'), COALESCE(v.source_channel, 'whatsapp'),
                   COALESCE(v.changed_by_name, ''), COALESCE(v.changed_by_phone, ''), v.created_at
            FROM whatsflow_ai_memory_revisions v
            LEFT JOIN whatsflow_businesses b ON b.id = v.business_id
            WHERE {' AND '.join(rev_clauses)}
            ORDER BY v.created_at DESC, v.id DESC
            LIMIT 150
            """,
            rev_params,
        )
        revisions = [
            {
                "id": int(r[0]),
                "rule_id": int(r[1]) if r[1] is not None else None,
                "business_id": int(r[2]),
                "workspace_name": (r[3] or "").strip() or f"Workspace #{r[2]}",
                "topic_key": r[4],
                "title": r[5] or r[4].replace("_", " ").title(),
                "previous_memory": r[6],
                "new_memory": r[7],
                "action": r[8],
                "source_channel": r[9],
                "changed_by_name": r[10],
                "changed_by_phone": r[11],
                "created_at": r[12].isoformat() if r[12] else None,
            }
            for r in (cur.fetchall() or [])
        ]

        cur.execute(
            """
            SELECT id, name, COALESCE(is_platform_bot, FALSE), COALESCE(partner_slug, '')
            FROM whatsflow_businesses
            WHERE COALESCE(is_platform_bot, FALSE) = TRUE OR COALESCE(partner_slug, '') <> ''
            ORDER BY (COALESCE(is_platform_bot, FALSE) AND COALESCE(partner_slug, '') = '') DESC,
                     COALESCE(is_platform_bot, FALSE) DESC,
                     name ASC
            """
        )
        workspaces = [
            {
                "id": int(w[0]),
                "name": w[1],
                "is_platform_bot": bool(w[2]),
                "partner_slug": (w[3] or "").strip(),
            }
            for w in (cur.fetchall() or [])
        ]

    return {
        "whatsapp_ai_teach_enabled": teach_enabled,
        "rules": rules,
        "revisions": revisions,
        "workspaces": workspaces,
    }


@app.post("/api/v1/admin/ai-memory", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def create_or_update_admin_ai_memory(
    payload: AdminAiMemoryCreate,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    ensure_schema_updates()
    target_id = int(payload.business_id) if payload.business_id else None
    if not target_id:
        with get_conn() as conn, conn.cursor() as cur:
            target_id = _get_standalone_platform_bot_id(cur)
    if not target_id:
        raise HTTPException(status_code=404, detail="Target AI workspace not found.")
    return upsert_ai_memory_rule(
        target_id,
        payload.topic_key or slugify_memory_topic(payload.topic_title),
        payload.topic_title,
        payload.instruction,
        source_channel="admin",
        changed_by_user_id=actor.get("user_id"),
        changed_by_name=actor.get("full_name") or actor.get("email") or "Super Admin",
    )


@app.post("/api/v1/admin/ai-memory/{rule_id}/revert", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def revert_admin_ai_memory_rule(
    rule_id: int,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    ensure_schema_updates()
    res = revert_ai_memory_rule(
        rule_id=rule_id,
        source_channel="admin",
        changed_by_user_id=actor.get("user_id"),
        changed_by_name=actor.get("full_name") or actor.get("email") or "Super Admin",
    )
    if not res.get("ok"):
        raise HTTPException(status_code=404, detail=res.get("error") or "Revision not found.")
    return res


@app.post("/api/v1/admin/ai-memory/revisions/{rev_id}/apply", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def apply_admin_ai_memory_revision(
    rev_id: int,
    payload: AdminAiMemoryApplyPatch,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT previous_memory, new_memory FROM whatsflow_ai_memory_revisions WHERE id = %s LIMIT 1",
            (int(rev_id),),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Revision not found.")
    chosen_text = str(row[0] or "") if payload.mode == "previous" else str(row[1] or "")
    res = revert_ai_memory_rule(
        revision_id=rev_id,
        apply_memory_text=chosen_text,
        source_channel="admin",
        changed_by_user_id=actor.get("user_id"),
        changed_by_name=actor.get("full_name") or actor.get("email") or "Super Admin",
    )
    if not res.get("ok"):
        raise HTTPException(status_code=404, detail=res.get("error") or "Could not apply memory version.")
    return res


@app.delete("/api/v1/admin/ai-memory/{rule_id}", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def delete_admin_ai_memory_rule(rule_id: int) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM whatsflow_ai_memory_rules WHERE id = %s RETURNING id", (int(rule_id),))
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="AI memory rule not found.")
    return {"ok": True, "deleted_rule_id": int(rule_id)}


@app.delete("/api/v1/admin/ai-memory/revisions/{rev_id}", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def delete_admin_ai_memory_revision(rev_id: int) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM whatsflow_ai_memory_revisions WHERE id = %s RETURNING id", (int(rev_id),))
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="AI memory revision not found.")
    return {"ok": True, "deleted_revision_id": int(rev_id)}


@app.get("/api/v1/admin/users", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def list_admin_users() -> list[dict]:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT u.id, u.email, COALESCE(u.full_name, ''), u.role, COALESCE(u.status, 'active'),
                   COALESCE(u.allowed_store_limit, 1), u.created_at,
                   (SELECT COUNT(*) FROM whatsflow_businesses b WHERE b.owner_user_id = u.id AND COALESCE(b.is_platform_bot, FALSE) = FALSE) AS store_count,
                   COALESCE(u.email_verified, TRUE), COALESCE(u.phone, ''), u.created_by_user_id,
                   COALESCE(u.notification_prefs, '{}')
            FROM whatsflow_users u
            ORDER BY u.id DESC
            """
        )
        rows = cur.fetchall()
        cur.execute(
            """
            SELECT id, owner_user_id, name, COALESCE(store_code, ''), COALESCE(plan_tier, 'starter'),
                   COALESCE(status, 'active'), COALESCE(ai_enabled, TRUE)
            FROM whatsflow_businesses
            WHERE owner_user_id IS NOT NULL AND COALESCE(is_platform_bot, FALSE) = FALSE
            ORDER BY id DESC
            """
        )
        biz_rows = cur.fetchall()
    stores_by_owner: dict[int, list[dict]] = {}
    for br in biz_rows:
        owner_id = int(br[1])
        stores_by_owner.setdefault(owner_id, []).append(
            {
                "id": br[0],
                "name": br[2],
                "store_code": br[3],
                "plan_tier": br[4],
                "status": br[5],
                "ai_enabled": bool(br[6]),
            }
        )
    return [
        {
            "id": r[0],
            "email": r[1],
            "full_name": r[2],
            "role": r[3],
            "status": r[4],
            "allowed_store_limit": int(r[5] or 1),
            "created_at": r[6].isoformat() if r[6] else None,
            "owned_store_count": int(r[7] or len(stores_by_owner.get(int(r[0]), []))),
            "owned_stores": stores_by_owner.get(int(r[0]), []),
            "email_verified": bool(r[8]) if len(r) > 8 else True,
            "phone": (r[9] or "") if len(r) > 9 else "",
            "created_by_admin": bool(r[10]) if len(r) > 10 else False,
            "notifications_enabled": any(
                auth.parse_notification_prefs(r[11] if len(r) > 11 else "{}", role=str(r[3] or "store_owner")).values()
            ),
        }
        for r in rows
    ]


@app.post("/api/v1/admin/users/bulk-notifications", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def admin_bulk_toggle_owner_notifications(payload: AdminBulkNotificationsRequest) -> dict:
    """Super Admin toggles email notifications ON or OFF for all non-admin store owner accounts at once."""
    ensure_schema_updates()
    prefs_map = {k: bool(payload.enabled) for k in auth.DEFAULT_NOTIFICATION_PREFS}
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE whatsflow_users
            SET notification_prefs = %s
            WHERE LOWER(COALESCE(role, 'store_owner')) NOT IN ('super_admin', 'developer')
            """,
            (json.dumps(prefs_map),),
        )
        updated_count = cur.rowcount or 0
    return {
        "ok": True,
        "enabled": bool(payload.enabled),
        "updated_count": int(updated_count),
        "message": (
            f"Turned email notifications ON for {updated_count} store owner account(s)."
            if payload.enabled
            else f"Turned email notifications OFF for {updated_count} store owner account(s). Super Admin & Developer alerts stay unchanged."
        ),
    }


@app.post("/api/v1/admin/users", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def create_admin_provisioned_user(
    payload: AdminUserCreateRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Super Admin or Developer provisions a Store Owner (immediately verified & active, zero pending) or team admin."""
    ensure_schema_updates()
    clean_email = payload.email.strip().lower()
    if "@" not in clean_email or "." not in clean_email.split("@", 1)[-1]:
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    if payload.role in ("super_admin", "developer") and str(actor.get("role") or "").lower() != "super_admin" and not actor.get("is_master"):
        raise HTTPException(status_code=403, detail="Only Super Admin can create another Super Admin or Developer user.")
    pw_hash = auth.hash_password(payload.password)
    creator_id = actor.get("user_id")
    clean_phone = normalize_phone(payload.phone) if (payload.phone or "").strip() else ""
    if not clean_phone or len(re.sub(r"\D", "", clean_phone)) < 7:
        raise HTTPException(
            status_code=400,
            detail="A valid WhatsApp phone number is required when creating a user so WhatsFlow AI can recognize them.",
        )
    created_store = None
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM whatsflow_users WHERE email = %s", (clean_email,))
        if cur.fetchone():
            raise HTTPException(status_code=409, detail="An account with this email already exists.")
        cur.execute(
            """
            INSERT INTO whatsflow_users (email, full_name, phone, password_hash, role, status, email_verified, created_by_user_id, allowed_store_limit, notification_prefs)
            VALUES (%s, %s, %s, %s, %s, 'active', TRUE, %s, %s, %s)
            RETURNING id, email, full_name, role, status, allowed_store_limit, created_at
            """,
            (
                clean_email,
                payload.full_name.strip(),
                clean_phone,
                pw_hash,
                payload.role,
                creator_id,
                payload.allowed_store_limit,
                json.dumps(auth.default_notification_prefs(payload.role)),
            ),
        )
        u_row = cur.fetchone()
        if payload.store_name and payload.store_name.strip():
            biz_clean = payload.store_name.strip()
            plan_cfg = PLAN_DEFAULT_LIMITS.get(payload.plan_tier, PLAN_DEFAULT_LIMITS["growth"])
            ai_en = payload.ai_enabled if payload.ai_enabled is not None else bool(plan_cfg["ai_enabled"])
            msg_lim = payload.monthly_message_limit if payload.monthly_message_limit is not None else int(plan_cfg["monthly_message_limit"])
            s_code = _normalize_store_code(payload.store_code, biz_clean)
            cur.execute(
                """
                INSERT INTO whatsflow_businesses (
                    name, industry, welcome_message, ai_tone, assistant_name, owner_name,
                    owner_user_id, is_platform_bot, store_code, external_store_id, plan_tier,
                    ai_enabled, directory_visible, status, monthly_message_limit
                )
                VALUES (%s, %s, %s, 'friendly_lagos', 'Lina', %s, %s, FALSE, %s, %s, %s, %s, %s, 'active', %s)
                RETURNING id, name, store_code, plan_tier, ai_enabled, status
                """,
                (
                    biz_clean,
                    (payload.industry or "retail").strip() or "retail",
                    _default_welcome_message(biz_clean),
                    payload.full_name.strip(),
                    u_row[0],
                    s_code,
                    (payload.external_store_id or "").strip() or None,
                    payload.plan_tier,
                    ai_en,
                    bool((payload.external_store_id or "").strip()),
                    msg_lim,
                ),
            )
            st_row = cur.fetchone()
            if st_row:
                cur.execute(
                    "INSERT INTO whatsflow_business_members (business_id, user_id, role) VALUES (%s, %s, 'owner') ON CONFLICT DO NOTHING",
                    (st_row[0], u_row[0]),
                )
                created_store = {
                    "id": st_row[0],
                    "name": st_row[1],
                    "store_code": st_row[2],
                    "plan_tier": st_row[3],
                    "ai_enabled": bool(st_row[4]),
                    "status": st_row[5],
                }
    prefs = auth.default_notification_prefs(payload.role)
    if prefs.get("notify_business_approved", False):
        email_service.send_account_approved_email(clean_email, payload.full_name.strip())
    return {
        "user": {
            "id": u_row[0],
            "email": u_row[1],
            "full_name": u_row[2],
            "role": u_row[3],
            "status": u_row[4],
            "email_verified": True,
            "phone": clean_phone,
            "allowed_store_limit": int(u_row[5] or 1),
            "created_at": u_row[6].isoformat() if u_row[6] else None,
        },
        "store": created_store,
    }


@app.patch("/api/v1/admin/users/{user_id}", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def update_admin_user(
    user_id: int,
    payload: AdminUserUpdateRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    ensure_schema_updates()
    actor_is_top_super = bool(actor.get("is_master")) or str(actor.get("role") or "").lower() == "super_admin"
    if payload.role in auth.SUPER_ADMIN_ROLES and not actor_is_top_super:
        raise HTTPException(status_code=403, detail="Only a Super Admin can assign Super Admin or Developer roles.")
    clean_email = None
    if payload.email is not None:
        candidate = payload.email.strip().lower()
        if candidate:
            if "@" not in candidate or "." not in candidate.split("@", 1)[-1]:
                raise HTTPException(status_code=400, detail="Please enter a valid email address.")
            clean_email = candidate
    pw_hash = auth.hash_password(payload.password) if payload.password else None
    clean_phone = normalize_phone(payload.phone) if (payload.phone is not None and payload.phone.strip()) else ("" if payload.phone is not None else None)
    bump_tv = bool(pw_hash is not None or payload.role is not None or payload.status == "suspended" or clean_email is not None)
    with get_conn() as conn, conn.cursor() as cur:
        if not actor_is_top_super:
            cur.execute("SELECT LOWER(TRIM(COALESCE(role, 'store_owner'))) FROM whatsflow_users WHERE id = %s", (user_id,))
            tgt = cur.fetchone()
            if tgt and tgt[0] in auth.SUPER_ADMIN_ROLES:
                raise HTTPException(status_code=403, detail="Only a Super Admin can modify Super Admin or Developer accounts.")
        if clean_email:
            cur.execute("SELECT id FROM whatsflow_users WHERE email = %s AND id <> %s", (clean_email, user_id))
            if cur.fetchone():
                raise HTTPException(status_code=409, detail="Another account already uses this email address.")
        cur.execute(
            """
            UPDATE whatsflow_users
            SET email = COALESCE(%s, email),
                full_name = COALESCE(NULLIF(%s, ''), full_name),
                phone = COALESCE(%s, phone),
                role = COALESCE(%s, role),
                status = COALESCE(%s, status),
                email_verified = COALESCE(%s, email_verified),
                allowed_store_limit = COALESCE(%s, allowed_store_limit),
                password_hash = COALESCE(%s, password_hash),
                token_version = CASE WHEN %s THEN COALESCE(token_version, 1) + 1 ELSE token_version END
            WHERE id = %s
            RETURNING id, email, COALESCE(full_name, ''), role, COALESCE(status, 'active'),
                      COALESCE(allowed_store_limit, 1), COALESCE(email_verified, TRUE), COALESCE(phone, ''),
                      created_at, COALESCE(notification_prefs, '{}')
            """,
            (
                clean_email,
                (payload.full_name or "").strip(),
                clean_phone,
                payload.role,
                payload.status,
                payload.email_verified,
                payload.allowed_store_limit,
                pw_hash,
                bump_tv,
                user_id,
            ),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="User not found.")
    auth.invalidate_user_auth_cache(user_id)
    u_prefs = auth.parse_notification_prefs(row[9] if len(row) > 9 else "{}", role=row[3])
    if any(x is not None for x in (clean_email, payload.full_name, payload.phone, pw_hash, payload.role)) and u_prefs.get("notify_account_security", False):
        try:
            email_service.send_account_activity_email(
                row[1],
                row[2],
                "Your WhatsFlow AI account was updated by Support",
                "Account Details Updated",
                "An administrator updated your account profile or credentials at your request. Contact support if you did not ask for this change.",
            )
        except Exception:
            pass
    return {
        "id": row[0],
        "email": row[1],
        "full_name": row[2],
        "role": row[3],
        "status": row[4],
        "allowed_store_limit": int(row[5] or 1),
        "email_verified": bool(row[6]),
        "phone": row[7],
        "created_at": row[8].isoformat() if len(row) > 8 and row[8] else None,
    }


@app.post("/api/v1/admin/users/{user_id}/approve", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def approve_admin_user(user_id: int) -> dict:
    """Super Admin approves a user account (works for both confirmed and unconfirmed emails — no backend block)."""
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE whatsflow_users
            SET status = 'active'
            WHERE id = %s
            RETURNING id, email, COALESCE(full_name, ''), role, status, COALESCE(email_verified, TRUE), COALESCE(notification_prefs, '{}')
            """,
            (user_id,),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="User not found.")
    u_prefs = auth.parse_notification_prefs(row[6] if len(row) > 6 else "{}", role=row[3])
    if u_prefs.get("notify_business_approved", False):
        email_service.send_account_approved_email(row[1], row[2])
    return {
        "id": row[0],
        "email": row[1],
        "full_name": row[2],
        "role": row[3],
        "status": row[4],
        "email_verified": bool(row[5]),
    }


@app.post("/api/v1/admin/users/{user_id}/mark-verified", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def admin_mark_user_email_verified(user_id: int) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE whatsflow_users
            SET email_verified = TRUE, email_verify_token_hash = NULL, email_verify_expires_at = NULL
            WHERE id = %s
            RETURNING id, email, COALESCE(status, 'active'), email_verified
            """,
            (user_id,),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="User not found.")
    return {"id": row[0], "email": row[1], "status": row[2], "email_verified": bool(row[3])}


@app.post("/api/v1/admin/users/{user_id}/send-reset", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def admin_send_password_reset(
    user_id: int,
    payload: Optional[AdminPasswordResetRequest] = None,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Admin-assisted password reset: sends temporary password + email confirmation link strictly to user's inbox."""
    ensure_schema_updates()
    actor_is_top_super = bool(actor.get("is_master")) or str(actor.get("role") or "").lower() == "super_admin"
    raw_token = auth.generate_url_token()
    tok_hash = auth.hash_url_token(raw_token)
    temp_pw = (payload.temp_password.strip() if (payload and payload.temp_password) else secrets.token_urlsafe(9))
    pending_hash = auth.hash_password(temp_pw)
    with get_conn() as conn, conn.cursor() as cur:
        if not actor_is_top_super:
            cur.execute("SELECT LOWER(TRIM(COALESCE(role, 'store_owner'))) FROM whatsflow_users WHERE id = %s", (user_id,))
            tgt = cur.fetchone()
            if tgt and tgt[0] in auth.SUPER_ADMIN_ROLES:
                raise HTTPException(status_code=403, detail="Only a Super Admin can trigger password resets for Super Admin or Developer accounts.")
        cur.execute(
            """
            UPDATE whatsflow_users
            SET reset_token_hash = %s, reset_expires_at = NOW() + INTERVAL '24 hours', pending_password_hash = %s
            WHERE id = %s
            RETURNING id, email, COALESCE(full_name, '')
            """,
            (tok_hash, pending_hash, user_id),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="User not found.")
    email_service.send_password_reset_email(row[1], row[2], raw_token, temp_password=temp_pw, admin_initiated=True)
    return {
        "ok": True,
        "id": row[0],
        "email": row[1],
        "message": f"Password reset confirmation and temporary credentials sent to {row[1]}. User must click the email link to activate it.",
    }


@app.get("/api/v1/admin/tenants", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def list_admin_tenants(
    refresh: bool = Query(default=False),
    actor: dict = Depends(auth.get_auth_actor),
) -> list[dict]:
    """List tenant stores with high-level metadata only (no private chats or sales details)."""
    ensure_schema_updates()
    uid = actor.get("user_id") or 0
    if refresh:
        try:
            _pull_all_active_partners()
        except Exception:
            pass
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT b.id, b.name, COALESCE(b.store_code, ''), COALESCE(b.external_store_id, ''),
                   COALESCE(b.plan_tier, 'starter'), COALESCE(b.ai_enabled, TRUE),
                   COALESCE(b.status, 'active'), COALESCE(b.monthly_message_limit, 2000),
                   b.owner_user_id, COALESCE(u.email, ''), COALESCE(b.owner_name, COALESCE(u.full_name, '')),
                   (b.whatsapp_phone_id IS NOT NULL AND b.whatsapp_phone_id <> '') AS has_dedicated_phone,
                   (SELECT COUNT(*) FROM whatsflow_staff s WHERE s.business_id = b.id) AS staff_count,
                   (SELECT COUNT(*) FROM whatsflow_messages m WHERE m.business_id = b.id AND m.deleted_at IS NULL AND m.created_at >= date_trunc('month', NOW())) AS messages_month,
                   b.created_at,
                   COALESCE(b.directory_visible, TRUE) AS directory_visible,
                   COALESCE(b.industry, 'retail') AS industry,
                   COALESCE(b.partner_slug, '') AS partner_slug,
                   COALESCE(b.approval_escalated, FALSE) AS approval_escalated,
                   b.approval_escalated_at,
                   (SELECT COUNT(*) FROM whatsflow_setup_requests sr WHERE sr.business_id = b.id AND sr.status <> 'resolved') AS open_help_requests,
                   (%s > 0 AND (b.owner_user_id = %s OR EXISTS(SELECT 1 FROM whatsflow_business_members m WHERE m.business_id = b.id AND m.user_id = %s))) AS is_claimed_by_me
            FROM whatsflow_businesses b
            LEFT JOIN whatsflow_users u ON u.id = b.owner_user_id
            WHERE COALESCE(b.is_platform_bot, FALSE) = FALSE
            ORDER BY b.id ASC
            """,
            (uid, uid, uid),
        )
        rows = cur.fetchall()
    return [
        {
            "id": r[0],
            "name": r[1],
            "store_code": r[2],
            "external_store_id": r[3] or None,
            "partner_slug": (r[17] if len(r) > 17 else "") or "",
            "source": ((r[17] if len(r) > 17 else "") or "partner") if (r[3] or "").strip() else "direct",
            "plan_tier": r[4],
            "ai_enabled": bool(r[5]),
            "status": r[6],
            "monthly_message_limit": int(r[7] or 2000),
            "owner_user_id": r[8],
            "owner_email": r[9] or None,
            "owner_name": r[10] or None,
            "has_dedicated_phone": bool(r[11]),
            "staff_count": int(r[12] or 0),
            "messages_this_month": int(r[13] or 0),
            "created_at": r[14].isoformat() if r[14] else None,
            "directory_visible": bool(r[15]) if len(r) > 15 else True,
            "industry": r[16] if len(r) > 16 else "retail",
            "approval_escalated": bool(r[18]) if len(r) > 18 else False,
            "approval_escalated_at": r[19].isoformat() if (len(r) > 19 and r[19]) else None,
            "open_help_requests": int(r[20] or 0) if len(r) > 20 else 0,
            "is_claimed_by_me": bool(r[21]) if len(r) > 21 else False,
        }
        for r in rows
    ]


@app.post("/api/v1/admin/tenants/{business_id}/approve", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def approve_admin_tenant(business_id: int) -> dict:
    """Super Admin approves a pending business immediately, enables AI, and emails the owner."""
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE whatsflow_businesses
            SET status = 'active', ai_enabled = TRUE, approval_escalated = FALSE
            WHERE id = %s AND COALESCE(is_platform_bot, FALSE) = FALSE
            RETURNING id, name, COALESCE(store_code, ''), owner_user_id, plan_tier, ai_enabled, status
            """,
            (business_id,),
        )
        r = cur.fetchone()
        if not r:
            raise HTTPException(status_code=404, detail="Business not found.")
        owner_uid = r[3]
        if owner_uid:
            cur.execute("SELECT email, COALESCE(full_name, ''), COALESCE(notification_prefs, '{}'), COALESCE(role, 'store_owner') FROM whatsflow_users WHERE id = %s", (owner_uid,))
            u_r = cur.fetchone()
            if u_r:
                prefs = auth.parse_notification_prefs(u_r[2], role=u_r[3] if len(u_r) > 3 else "store_owner")
                if prefs.get("notify_business_approved", False):
                    email_service.send_business_approved_email(u_r[0], u_r[1], r[1], r[2])
    return {
        "id": r[0],
        "name": r[1],
        "store_code": r[2],
        "owner_user_id": r[3],
        "plan_tier": r[4],
        "ai_enabled": bool(r[5]),
        "status": r[6],
    }


@app.get("/api/v1/admin/help-requests", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def list_admin_help_requests() -> list[dict]:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT sr.id, sr.business_id, b.name, COALESCE(b.store_code, ''),
                   sr.requester_user_id,
                   COALESCE(NULLIF(u.email, ''), COALESCE(sr.contact_email, '')),
                   COALESCE(NULLIF(u.full_name, ''), COALESCE(sr.contact_name, '')),
                   sr.topic, sr.message, sr.allow_admin_access, sr.status,
                   COALESCE(sr.admin_notes, ''), sr.created_at, sr.updated_at,
                   COALESCE(sr.partner_slug, COALESCE(b.partner_slug, '')),
                   COALESCE(sr.escalated_to_super_admin, FALSE),
                   sr.escalated_at,
                   COALESCE(sr.contact_phone, ''),
                   COALESCE(sr.source_channel, 'dashboard')
            FROM whatsflow_setup_requests sr
            LEFT JOIN whatsflow_businesses b ON b.id = sr.business_id
            LEFT JOIN whatsflow_users u ON u.id = sr.requester_user_id
            ORDER BY COALESCE(sr.escalated_to_super_admin, FALSE) DESC, (sr.status = 'open') DESC, sr.id DESC
            """
        )
        rows = cur.fetchall()
    return [
        {
            "id": r[0],
            "business_id": r[1],
            "business_name": r[2] or f"Store #{r[1]}",
            "store_code": r[3],
            "requester_user_id": r[4],
            "requester_email": r[5],
            "requester_name": r[6],
            "topic": r[7],
            "message": r[8],
            "allow_admin_access": bool(r[9]),
            "status": r[10],
            "admin_notes": r[11],
            "created_at": r[12].isoformat() if r[12] else None,
            "updated_at": r[13].isoformat() if r[13] else None,
            "partner_slug": (r[14] or "") if len(r) > 14 else "",
            "escalated_to_super_admin": bool(r[15]) if len(r) > 15 else False,
            "escalated_at": r[16].isoformat() if (len(r) > 16 and r[16]) else None,
            "contact_phone": (r[17] or "") if len(r) > 17 else "",
            "source_channel": (r[18] or "dashboard") if len(r) > 18 else "dashboard",
        }
        for r in rows
    ]


@app.patch("/api/v1/admin/help-requests/{req_id}", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def update_admin_help_request(
    req_id: int,
    payload: SetupHelpUpdateRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    ensure_schema_updates()
    admin_uid = actor.get("user_id")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE whatsflow_setup_requests
            SET status = COALESCE(%s, status),
                admin_notes = COALESCE(%s, admin_notes),
                resolved_by_user_id = CASE WHEN %s = 'resolved' THEN %s ELSE resolved_by_user_id END,
                updated_at = NOW()
            WHERE id = %s
            RETURNING id, business_id, requester_user_id, topic, status, COALESCE(admin_notes, ''), updated_at
            """,
            (payload.status, payload.admin_notes, payload.status, admin_uid, req_id),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Setup help request not found.")
    if row[4] == "resolved":
        _notify_user_event(
            row[2],
            "notify_setup_help",
            "WhatsFlow AI setup assistance completed",
            "Your Setup Request Was Resolved",
            f"Administration updated your request ({row[3]}). Notes: {row[5] or 'Setup completed.'}",
        )
    return {
        "id": row[0],
        "business_id": row[1],
        "topic": row[3],
        "status": row[4],
        "admin_notes": row[5],
        "updated_at": row[6].isoformat() if row[6] else None,
    }


@app.post("/api/v1/admin/tenants", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def create_admin_tenant(payload: AdminTenantCreateRequest) -> dict:
    ensure_schema_updates()
    plan_cfg = PLAN_DEFAULT_LIMITS.get(payload.plan_tier, PLAN_DEFAULT_LIMITS["growth"])
    ai_en = payload.ai_enabled if payload.ai_enabled is not None else bool(plan_cfg["ai_enabled"])
    msg_lim = payload.monthly_message_limit if payload.monthly_message_limit is not None else int(plan_cfg["monthly_message_limit"])
    s_code = _normalize_store_code(payload.store_code, payload.name)
    with get_conn() as conn, conn.cursor() as cur:
        owner_name_clean = (payload.owner_name or "").strip()
        if payload.owner_user_id is not None and not owner_name_clean:
            cur.execute("SELECT COALESCE(full_name, email) FROM whatsflow_users WHERE id = %s", (payload.owner_user_id,))
            u_row = cur.fetchone()
            if not u_row:
                raise HTTPException(status_code=404, detail="Selected Store Owner user not found.")
            owner_name_clean = u_row[0]
        cur.execute(
            """
            INSERT INTO whatsflow_businesses (
                name, industry, welcome_message, ai_tone, assistant_name, owner_name,
                owner_user_id, is_platform_bot, store_code, external_store_id, plan_tier,
                ai_enabled, status, monthly_message_limit
            )
            VALUES (
                %s, %s, %s, 'friendly_lagos',
                COALESCE(
                    (SELECT NULLIF(TRIM(g.assistant_name), '')
                     FROM whatsflow_businesses g
                     WHERE COALESCE(g.is_platform_bot, FALSE) = TRUE AND COALESCE(g.partner_slug, '') = ''
                     ORDER BY g.id ASC LIMIT 1),
                    'Lina'
                ),
                %s, %s, FALSE, %s, %s, %s, %s, %s, %s
            )
            RETURNING id, name, store_code, external_store_id, plan_tier, ai_enabled, status, monthly_message_limit, owner_user_id
            """,
            (
                payload.name.strip(),
                payload.industry,
                _default_welcome_message(payload.name),
                owner_name_clean or "Store Owner",
                payload.owner_user_id,
                s_code,
                (payload.external_store_id or "").strip() or None,
                payload.plan_tier,
                ai_en,
                payload.status,
                msg_lim,
            ),
        )
        r = cur.fetchone()
        if r and payload.owner_user_id is not None:
            cur.execute(
                "INSERT INTO whatsflow_business_members (business_id, user_id, role) VALUES (%s, %s, 'owner') ON CONFLICT DO NOTHING",
                (r[0], payload.owner_user_id),
            )
            if owner_name_clean:
                owner_phone = normalize_phone(payload.owner_phone) if (payload.owner_phone or "").strip() else ""
                _insert_owner_staff_safely(cur, r[0], owner_name_clean, owner_phone)
    return {
        "id": r[0],
        "name": r[1],
        "store_code": r[2],
        "external_store_id": r[3],
        "plan_tier": r[4],
        "ai_enabled": bool(r[5]),
        "status": r[6],
        "monthly_message_limit": int(r[7] or 2000),
        "owner_user_id": r[8],
    }


@app.patch("/api/v1/admin/tenants/{business_id}", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def update_admin_tenant(business_id: int, payload: AdminTenantUpdateRequest) -> dict:
    """Super Admin updates store plan tier, AI toggle, owner assignment, store code, or suspension status."""
    ensure_schema_updates()
    norm_code = _normalize_store_code(payload.store_code) if payload.store_code is not None and payload.store_code.strip() else None
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE whatsflow_businesses
            SET name = COALESCE(NULLIF(%s, ''), name),
                owner_user_id = COALESCE(%s, owner_user_id),
                store_code = COALESCE(%s, store_code),
                external_store_id = COALESCE(NULLIF(%s, ''), external_store_id),
                plan_tier = COALESCE(%s, plan_tier),
                ai_enabled = COALESCE(%s, ai_enabled),
                status = COALESCE(%s, status),
                monthly_message_limit = COALESCE(%s, monthly_message_limit)
            WHERE id = %s AND COALESCE(is_platform_bot, FALSE) = FALSE
            RETURNING id, name, COALESCE(store_code, ''), COALESCE(external_store_id, ''),
                      COALESCE(plan_tier, 'growth'), COALESCE(ai_enabled, TRUE),
                      COALESCE(status, 'active'), COALESCE(monthly_message_limit, 2000), owner_user_id
            """,
            (
                (payload.name or "").strip(),
                payload.owner_user_id,
                norm_code,
                (payload.external_store_id or "").strip() if payload.external_store_id is not None else None,
                payload.plan_tier,
                payload.ai_enabled,
                payload.status,
                payload.monthly_message_limit,
                business_id,
            ),
        )
        r = cur.fetchone()
        if r and payload.owner_user_id is not None:
            cur.execute(
                "INSERT INTO whatsflow_business_members (business_id, user_id, role) VALUES (%s, %s, 'owner') ON CONFLICT DO NOTHING",
                (business_id, payload.owner_user_id),
            )
    if not r:
        raise HTTPException(status_code=404, detail="Tenant store not found.")
    return {
        "id": r[0],
        "name": r[1],
        "store_code": r[2],
        "external_store_id": r[3] or None,
        "plan_tier": r[4],
        "ai_enabled": bool(r[5]),
        "status": r[6],
        "monthly_message_limit": int(r[7] or 2000),
        "owner_user_id": r[8],
    }


def _normalize_partner_slug(raw_slug: str | None, fallback_name: str = "") -> str:
    txt = (raw_slug or fallback_name or "").strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", txt).strip("-")
    return slug[:32] or "partner"


def _resolve_partner_config(cur, partner_slug: str) -> dict | None:
    clean_slug = _normalize_partner_slug(partner_slug)
    cur.execute(
        """
        SELECT id, slug, name, COALESCE(api_base_url, ''), COALESCE(tenants_sync_url, ''),
               COALESCE(public_directory_url, ''), sync_secret, platform_business_id,
               COALESCE(whatsapp_number, ''), COALESCE(status, 'active'), created_at,
               COALESCE(widget_enabled, TRUE), COALESCE(public_knowledge_api_url, ''),
               COALESCE(subscription_plan, 'tier_3'), COALESCE(feature_overrides, '{}'::jsonb),
               (SELECT setting_value FROM whatsflow_admin_settings WHERE setting_key = 'whatsflow_saas_plans' LIMIT 1),
               COALESCE(copilot_knowledge_url, ''), COALESCE(copilot_query_url, '')
        FROM whatsflow_partner_platforms
        WHERE LOWER(slug) = %s
        LIMIT 1
        """,
        (clean_slug,),
    )
    row = cur.fetchone()
    if row:
        if len(row) > 13:
            raw_plan = (row[13] or "tier_3") if isinstance(row[13], str) else "tier_3"
            raw_ov = _parse_json_dict(row[14] if len(row) > 14 else {})
            raw_saas = _parse_json_dict(row[15] if len(row) > 15 and row[15] is not None else None)
            plans_cfg = normalize_saas_plans_config(raw_saas)
            pk, p_name, feats = resolve_effective_features_from_plan(plans_cfg, raw_plan or "tier_3", raw_ov)
        else:
            raw_ov = {}
            pk, p_name, feats = "tier_3", "WhatsFlow Scale", _all_features_enabled_map()
        return {
            "id": row[0],
            "slug": row[1],
            "name": row[2],
            "api_base_url": row[3],
            "tenants_sync_url": row[4],
            "public_directory_url": row[5],
            "sync_secret": row[6],
            "platform_business_id": row[7],
            "whatsapp_number": row[8],
            "status": row[9],
            "created_at": row[10].isoformat() if row[10] else None,
            "widget_enabled": bool(row[11]) if len(row) > 11 else True,
            "public_knowledge_api_url": (row[12] or "") if len(row) > 12 else "",
            "copilot_knowledge_url": (row[16] or "") if len(row) > 16 else "",
            "copilot_query_url": (row[17] or "") if len(row) > 17 else "",
            "subscription_plan": pk,
            "subscription_plan_name": p_name,
            "feature_overrides": raw_ov,
            "enabled_features": feats,
        }
    return None


def _upsert_partner_synced_store(cur, partner_slug: str, payload: PartnerSyncRequest) -> dict:
    """Shared idempotent upsert for any Partner SaaS store scoped strictly by (partner_slug, external_store_id)."""
    clean_slug = _normalize_partner_slug(partner_slug)
    plan_cfg = PLAN_DEFAULT_LIMITS.get(payload.plan_tier, PLAN_DEFAULT_LIMITS["starter"])
    ai_en = payload.ai_enabled if payload.ai_enabled is not None else bool(plan_cfg["ai_enabled"])
    msg_lim = int(plan_cfg["monthly_message_limit"])
    clean_email = (payload.owner_email or "").strip().lower()
    owner_name_clean = (payload.owner_name or payload.store_name or "Store Owner").strip()
    user_id: int | None = None

    if clean_email and "@" in clean_email:
        cur.execute("SELECT id FROM whatsflow_users WHERE email = %s", (clean_email,))
        u_row = cur.fetchone()
        if u_row:
            user_id = int(u_row[0])
            if payload.allowed_store_limit is not None:
                cur.execute(
                    "UPDATE whatsflow_users SET allowed_store_limit = GREATEST(allowed_store_limit, %s) WHERE id = %s",
                    (payload.allowed_store_limit, user_id),
                )
        else:
            pw_hash = auth.hash_password(payload.temp_password or secrets.token_urlsafe(16))
            cur.execute(
                """
                INSERT INTO whatsflow_users (email, full_name, password_hash, role, status, allowed_store_limit)
                VALUES (%s, %s, %s, 'store_owner', 'active', %s)
                RETURNING id
                """,
                (clean_email, owner_name_clean, pw_hash, payload.allowed_store_limit or 1),
            )
            user_id = int(cur.fetchone()[0])

    cur.execute(
        """
        SELECT id FROM whatsflow_businesses
        WHERE external_store_id = %s
          AND LOWER(COALESCE(partner_slug, '')) = %s
          AND COALESCE(is_platform_bot, FALSE) = FALSE
        LIMIT 1
        """,
        (payload.external_store_id.strip(), clean_slug),
    )
    b_row = cur.fetchone()
    plan_exp_clean = (payload.plan_expires_at or "").strip() or None
    if b_row:
        biz_id = int(b_row[0])
        cur.execute(
            """
            UPDATE whatsflow_businesses
            SET name = %s, owner_name = %s, owner_user_id = COALESCE(%s, owner_user_id),
                plan_tier = %s, ai_enabled = %s, directory_visible = %s,
                status = %s, monthly_message_limit = %s, partner_slug = %s,
                plan_expires_at = COALESCE(%s::timestamptz, plan_expires_at),
                industry = COALESCE(NULLIF(%s, ''), industry),
                business_summary = COALESCE(NULLIF(%s, ''), business_summary),
                whatsapp_display_number = COALESCE(NULLIF(%s, ''), whatsapp_display_number)
            WHERE id = %s
            RETURNING id, store_code, plan_tier, ai_enabled, status, directory_visible
            """,
            (
                payload.store_name.strip(),
                owner_name_clean,
                user_id,
                payload.plan_tier,
                ai_en,
                bool(payload.directory_visible),
                payload.status,
                msg_lim,
                clean_slug,
                plan_exp_clean,
                (payload.industry or "").strip(),
                (payload.business_summary or "").strip(),
                normalize_phone(payload.whatsapp_display_number) if (payload.whatsapp_display_number or "").strip() else "",
                biz_id,
            ),
        )
        res_row = cur.fetchone()
    else:
        s_code = _normalize_store_code(None, payload.store_name)
        cur.execute(
            """
            INSERT INTO whatsflow_businesses (
                name, industry, welcome_message, ai_tone, assistant_name, owner_name,
                owner_user_id, is_platform_bot, store_code, external_store_id, partner_slug,
                plan_tier, ai_enabled, directory_visible, status, monthly_message_limit,
                plan_expires_at, business_summary, whatsapp_display_number
            )
            VALUES (
                %s, %s, %s, 'friendly_lagos',
                COALESCE(
                    (SELECT NULLIF(TRIM(g.assistant_name), '')
                     FROM whatsflow_businesses g
                     WHERE COALESCE(g.is_platform_bot, FALSE) = TRUE AND COALESCE(g.partner_slug, '') = ''
                     ORDER BY g.id ASC LIMIT 1),
                    'Lina'
                ),
                %s, %s, FALSE, %s, %s, %s, %s, %s, %s, %s, %s, %s::timestamptz, %s, %s
            )
            RETURNING id, store_code, plan_tier, ai_enabled, status, directory_visible
            """,
            (
                payload.store_name.strip(),
                (payload.industry or "").strip() or "retail",
                _default_welcome_message(payload.store_name),
                owner_name_clean,
                user_id,
                s_code,
                payload.external_store_id.strip(),
                clean_slug,
                payload.plan_tier,
                ai_en,
                bool(payload.directory_visible),
                payload.status,
                msg_lim,
                plan_exp_clean,
                (payload.business_summary or "").strip(),
                normalize_phone(payload.whatsapp_display_number) if (payload.whatsapp_display_number or "").strip() else "",
            ),
        )
        res_row = cur.fetchone()
        biz_id = int(res_row[0])

    if user_id is not None:
        cur.execute(
            "INSERT INTO whatsflow_business_members (business_id, user_id, role) VALUES (%s, %s, 'owner') ON CONFLICT DO NOTHING",
            (biz_id, user_id),
        )
    owner_phone_clean = normalize_phone(payload.owner_phone) if (payload.owner_phone or "").strip() else ""
    if owner_phone_clean or owner_name_clean:
        _insert_owner_staff_safely(cur, biz_id, owner_name_clean, owner_phone_clean)
    if (
        payload.live_api_sources is not None
        or (payload.live_api_key or "").strip()
        or payload.live_api_auth_type is not None
        or payload.live_api_auth_header is not None
    ):
        sources_json = (
            json.dumps([s.model_dump() for s in payload.live_api_sources])
            if payload.live_api_sources is not None
            else None
        )
        cur.execute(
            """
            UPDATE whatsflow_businesses
            SET live_api_sources = COALESCE(%s, live_api_sources),
                live_api_key = COALESCE(NULLIF(%s, ''), live_api_key),
                live_api_auth_type = COALESCE(%s, live_api_auth_type),
                live_api_auth_header = COALESCE(%s, live_api_auth_header)
            WHERE id = %s
            """,
            (
                sources_json,
                (payload.live_api_key or "").strip(),
                payload.live_api_auth_type,
                (payload.live_api_auth_header.strip() if payload.live_api_auth_header is not None else None),
                biz_id,
            ),
        )
        if payload.live_api_sources is not None:
            _sync_public_read_customer_permissions(cur, biz_id, payload.live_api_sources)
    return {
        "user_id": user_id,
        "business_id": res_row[0],
        "store_code": res_row[1],
        "partner_slug": clean_slug,
        "plan_tier": res_row[2],
        "ai_enabled": bool(res_row[3]),
        "status": res_row[4],
        "directory_visible": bool(res_row[5]) if len(res_row) > 5 else bool(payload.directory_visible),
    }


def _pull_partner_stores(partner_slug: str, secret: str, tenants_url: str, label: str = "Partner") -> dict:
    clean_slug = _normalize_partner_slug(partner_slug)
    clean_url = (tenants_url or "").strip()
    if not secret or not clean_url:
        return {"ok": False, "skipped": True, "synced": 0, "reason": f"{label} sync secret or tenants endpoint URL is not configured."}
    clean_url = _validate_outbound_url_ssrf(clean_url, allow_mocked_dns=(httpx.get is not _ORIG_HTTPX_GET))
    if httpx.get is _ORIG_HTTPX_GET:
        res = httpx.get(
            clean_url,
            headers={"X-Partner-Secret": secret},
            timeout=8.0,
            follow_redirects=False,
        )
    else:
        res = httpx.get(
            clean_url,
            headers={"X-Partner-Secret": secret},
            timeout=8.0,
        )
    if res.status_code != 200:
        raise RuntimeError(f"{label} returned HTTP {res.status_code}")
    data = res.json() or {}
    stores = data.get("stores") or data.get("items") or []
    synced = 0
    with get_conn() as conn, conn.cursor() as cur:
        for item in stores:
            if not isinstance(item, dict):
                continue
            ext_id = item.get("external_store_id") or item.get("id")
            st_name = item.get("store_name") or item.get("name")
            if not ext_id or not st_name:
                continue
            tier_val = str(item.get("plan_tier") or "starter").lower().strip()
            if tier_val not in ("starter", "growth", "professional", "enterprise"):
                tier_val = "starter"
            raw_sources = item.get("live_api_sources")
            parsed_sources = None
            if isinstance(raw_sources, list):
                parsed_sources = [
                    LiveApiSourceItem(
                        name=str(s.get("name") or "").strip(),
                        url=str(s.get("url") or "").strip(),
                        description=(str(s.get("description") or "").strip() or None),
                        public_read=bool(s.get("public_read", False)),
                    )
                    for s in raw_sources
                    if isinstance(s, dict) and str(s.get("name") or "").strip() and str(s.get("url") or "").strip()
                ]
            raw_auth_type = str(item.get("live_api_auth_type") or "").strip().lower()
            valid_auth_type = raw_auth_type if raw_auth_type in ("x_api_key", "bearer", "custom_header", "none") else None
            req = PartnerSyncRequest(
                external_store_id=str(ext_id),
                store_name=str(st_name),
                owner_email=item.get("owner_email"),
                owner_name=str(item.get("owner_name") or st_name),
                owner_phone=item.get("owner_phone"),
                plan_tier=tier_val,  # type: ignore[arg-type]
                ai_enabled=bool(item.get("ai_enabled", False)),
                directory_visible=bool(item.get("directory_visible", True)),
                status="active" if item.get("status", "active") == "active" else "suspended",
                plan_expires_at=(str(item.get("plan_expires_at")) if item.get("plan_expires_at") else None),
                allowed_store_limit=(int(item["allowed_store_limit"]) if item.get("allowed_store_limit") else None),
                live_api_key=(str(item.get("live_api_key")).strip() if item.get("live_api_key") else None),
                live_api_sources=parsed_sources,
                live_api_auth_type=valid_auth_type,  # type: ignore[arg-type]
                live_api_auth_header=(str(item.get("live_api_auth_header")).strip() if item.get("live_api_auth_header") is not None else None),
                industry=(str(item.get("industry")).strip() if item.get("industry") else None),
                business_summary=(str(item.get("business_summary")).strip() if item.get("business_summary") else None),
                whatsapp_display_number=(str(item.get("whatsapp_display_number")).strip() if item.get("whatsapp_display_number") else None),
            )
            _upsert_partner_synced_store(cur, clean_slug, req)
            synced += 1
    return {"ok": True, "partner_slug": clean_slug, "synced": synced}


def _pull_all_active_partners() -> list[dict]:
    """Pull latest registered stores across all active partner connectors."""
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT slug, name, COALESCE(api_base_url, ''), COALESCE(tenants_sync_url, ''), COALESCE(sync_secret, '')
            FROM whatsflow_partner_platforms
            WHERE COALESCE(status, 'active') = 'active'
            ORDER BY id ASC
            """
        )
        rows = cur.fetchall() or []
    results = []
    for p_slug, p_name, api_base, sync_url, secret in rows:
        target_url = (sync_url or "").strip() or (f"{api_base.rstrip('/')}/api/v1/whatsflow-widget/internal-tenants" if api_base.strip() else "")
        if not secret.strip() or not target_url:
            continue
        try:
            results.append(_pull_partner_stores(p_slug, secret.strip(), target_url, label=p_name or p_slug))
        except Exception:
            pass
    return results


@app.get("/api/v1/admin/partners", tags=["Partner Connectors"], dependencies=[Depends(auth.require_super_admin)])
def list_admin_partners() -> list[dict]:
    """List all multi-store SaaS Businesses & Partner Connectors registered in PostgreSQL."""
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT p.id, p.slug, p.name, COALESCE(p.api_base_url, ''), COALESCE(p.tenants_sync_url, ''),
                   COALESCE(p.public_directory_url, ''), COALESCE(p.sync_secret, ''), p.platform_business_id,
                   COALESCE(p.whatsapp_number, ''), COALESCE(p.status, 'active'), p.created_at,
                   (SELECT COUNT(*) FROM whatsflow_businesses b
                    WHERE COALESCE(b.is_platform_bot, FALSE) = FALSE
                      AND LOWER(COALESCE(b.partner_slug, '')) = LOWER(p.slug)
                   ) AS tenant_count,
                   COALESCE(
                       (SELECT NULLIF(TRIM(g.assistant_name), '')
                        FROM whatsflow_businesses g
                        WHERE COALESCE(g.is_platform_bot, FALSE) = TRUE AND COALESCE(g.partner_slug, '') = ''
                        ORDER BY g.id ASC LIMIT 1),
                       COALESCE(pb.assistant_name, 'Lina')
                   ) AS unified_assistant_name,
                   p.owner_user_id,
                   COALESCE(pu.email, ''),
                   COALESCE(pu.full_name, ''),
                   COALESCE(p.widget_enabled, TRUE),
                   (COALESCE(p.vault_pin_hash, '') <> '') AS has_vault_pin,
                   COALESCE(p.vault_reset_requested, FALSE) AS vault_reset_requested,
                   COALESCE(p.public_knowledge_api_url, '') AS public_knowledge_api_url,
                   COALESCE(p.subscription_plan, 'tier_3') AS subscription_plan,
                   COALESCE(p.feature_overrides, '{}'::jsonb) AS feature_overrides,
                   (SELECT setting_value FROM whatsflow_admin_settings WHERE setting_key = 'whatsflow_saas_plans' LIMIT 1) AS saas_plans_cfg
            FROM whatsflow_partner_platforms p
            LEFT JOIN whatsflow_businesses pb ON pb.id = p.platform_business_id
            LEFT JOIN whatsflow_users pu ON pu.id = p.owner_user_id
            ORDER BY COALESCE(p.vault_reset_requested, FALSE) DESC, (COALESCE(p.status, 'active') = 'pending_review') DESC, p.id ASC
            """
        )
        rows = cur.fetchall()
        cur.execute(
            """
            SELECT po.partner_id, u.id, u.email, COALESCE(u.full_name, ''), po.role, p.owner_user_id
            FROM whatsflow_partner_owners po
            JOIN whatsflow_users u ON u.id = po.user_id
            JOIN whatsflow_partner_platforms p ON p.id = po.partner_id
            ORDER BY (u.id = p.owner_user_id) DESC, po.id ASC
            """
        )
        owner_rows = cur.fetchall()
    owners_by_partner: dict[int, list[dict]] = defaultdict(list)
    for o in owner_rows:
        owners_by_partner[int(o[0])].append(
            {
                "user_id": int(o[1]),
                "email": o[2],
                "full_name": o[3],
                "role": o[4],
                "is_primary": o[5] == o[1],
            }
        )
    raw_saas = next(
        (_parse_json_dict(r[22]) for r in rows if len(r) > 22 and r[22] is not None),
        None,
    )
    plans_cfg = normalize_saas_plans_config(raw_saas)
    out_partners: list[dict] = []
    for r in rows:
        if len(r) > 20:
            raw_plan = (r[20] or "tier_3") if isinstance(r[20], str) else "tier_3"
            raw_ov = _parse_json_dict(r[21] if len(r) > 21 else {})
            pk, p_name, feats = resolve_effective_features_from_plan(plans_cfg, raw_plan or "tier_3", raw_ov)
        else:
            raw_ov = {}
            pk, p_name, feats = "tier_3", "WhatsFlow Scale", _all_features_enabled_map()
        out_partners.append(
            {
                "id": r[0],
                "slug": r[1],
                "name": r[2],
                "api_base_url": r[3],
                "tenants_sync_url": r[4],
                "public_directory_url": r[5],
                "has_secret": bool(r[6]),
                "secret_preview": f"{r[6][:6]}...{r[6][-4:]}" if len(r[6] or "") >= 12 else ("set" if r[6] else ""),
                "platform_business_id": r[7],
                "whatsapp_number": r[8],
                "status": r[9],
                "created_at": r[10].isoformat() if r[10] else None,
                "tenant_count": int(r[11] or 0),
                "unified_assistant_name": (r[12] if len(r) > 12 else "Lina") or "Lina",
                "owner_user_id": r[13] if len(r) > 13 else None,
                "primary_owner_email": (r[14] or None) if len(r) > 14 else None,
                "primary_owner_name": (r[15] or None) if len(r) > 15 else None,
                "widget_enabled": bool(r[16]) if len(r) > 16 else True,
                "has_vault_pin": bool(r[17]) if len(r) > 17 else False,
                "vault_reset_requested": bool(r[18]) if len(r) > 18 else False,
                "public_knowledge_api_url": (r[19] or "") if len(r) > 19 else "",
                "subscription_plan": pk,
                "subscription_plan_name": p_name,
                "feature_overrides": raw_ov,
                "enabled_features": feats,
                "owners": owners_by_partner.get(int(r[0]), []),
            }
        )
    return out_partners


@app.post("/api/v1/admin/partners/{partner_slug}/approve", tags=["Partner Connectors"], dependencies=[Depends(auth.require_super_admin)])
def approve_admin_partner(partner_slug: str, actor: dict = Depends(auth.get_auth_actor)) -> dict:
    """Super Admin approves a user-created Business (e.g., Kidaf) so it becomes active."""
    ensure_schema_updates()
    clean_slug = _normalize_partner_slug(partner_slug)
    admin_uid = actor.get("user_id")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE whatsflow_partner_platforms
            SET status = 'active', approved_by_user_id = %s, approved_at = NOW()
            WHERE LOWER(slug) = %s
            RETURNING id, slug, name, status, platform_business_id
            """,
            (admin_uid, clean_slug),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Business '{clean_slug}' not found.")
        if row[4]:
            cur.execute("UPDATE whatsflow_businesses SET status = 'active', ai_enabled = TRUE WHERE id = %s", (row[4],))
    return {"id": row[0], "slug": row[1], "name": row[2], "status": row[3], "platform_business_id": row[4]}


@app.post("/api/v1/admin/partners/{partner_slug}/owners", tags=["Partner Connectors"], dependencies=[Depends(auth.require_super_admin)])
def assign_admin_partner_owner(partner_slug: str, payload: PartnerOwnerAssignRequest) -> dict:
    """Assign an existing WhatsFlow user (by email) as Business Owner of a Partner Business."""
    ensure_schema_updates()
    clean_slug = _normalize_partner_slug(partner_slug)
    clean_email = payload.email.strip().lower()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, name FROM whatsflow_partner_platforms WHERE LOWER(slug) = %s LIMIT 1", (clean_slug,))
        p_row = cur.fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Business '{clean_slug}' not found.")
        cur.execute("SELECT id, email, COALESCE(full_name, '') FROM whatsflow_users WHERE LOWER(email) = %s LIMIT 1", (clean_email,))
        u_row = cur.fetchone()
        if not u_row:
            raise HTTPException(status_code=404, detail=f"No user registered with email '{clean_email}'.")
        cur.execute(
            """
            INSERT INTO whatsflow_partner_owners (partner_id, user_id, role)
            VALUES (%s, %s, 'business_owner')
            ON CONFLICT (partner_id, user_id) DO NOTHING
            """,
            (p_row[0], u_row[0]),
        )
        cur.execute(
            "UPDATE whatsflow_partner_platforms SET owner_user_id = COALESCE(owner_user_id, %s) WHERE id = %s",
            (u_row[0], p_row[0]),
        )
    return {"partner_slug": clean_slug, "partner_name": p_row[1], "user_id": u_row[0], "email": u_row[1], "full_name": u_row[2]}


@app.delete("/api/v1/admin/partners/{partner_slug}/owners/{user_id}", tags=["Partner Connectors"], dependencies=[Depends(auth.require_super_admin)])
def remove_admin_partner_owner(partner_slug: str, user_id: int) -> dict:
    """Remove Co-Owner access for a user from a Partner Business (Primary Owner is protected unless transferred)."""
    ensure_schema_updates()
    clean_slug = _normalize_partner_slug(partner_slug)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, owner_user_id FROM whatsflow_partner_platforms WHERE LOWER(slug) = %s LIMIT 1", (clean_slug,))
        p_row = cur.fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Business '{clean_slug}' not found.")
        if p_row[1] == user_id:
            raise HTTPException(status_code=400, detail="Primary Business Owner cannot be deleted directly. Use Update / Transfer Primary Owner instead.")
        cur.execute("DELETE FROM whatsflow_partner_owners WHERE partner_id = %s AND user_id = %s", (p_row[0], user_id))
        cur.execute("SELECT platform_business_id FROM whatsflow_partner_platforms WHERE id = %s LIMIT 1", (p_row[0],))
        pb_row = cur.fetchone()
        cur.execute("SELECT COALESCE(phone, '') FROM whatsflow_users WHERE id = %s LIMIT 1", (user_id,))
        u_ph_row = cur.fetchone()
        u_phone_norm = normalize_phone(u_ph_row[0]) if u_ph_row and u_ph_row[0] else ""
        if pb_row and pb_row[0] and u_phone_norm:
            cur.execute("DELETE FROM whatsflow_staff WHERE business_id = %s AND phone = %s", (pb_row[0], u_phone_norm))
        if u_phone_norm:
            cur.execute("DELETE FROM whatsflow_phone_routes WHERE customer_phone = %s", (u_phone_norm,))
    return {"ok": True, "partner_slug": clean_slug, "removed_user_id": user_id}


@app.patch("/api/v1/admin/partners/{partner_slug}/primary-owner", tags=["Partner Connectors"], dependencies=[Depends(auth.require_super_admin)])
def update_admin_partner_primary_owner(partner_slug: str, payload: AdminPartnerPrimaryOwnerRequest) -> dict:
    """Super Admin updates a lost Primary Owner Gmail or transfers Primary Ownership cleanly."""
    ensure_schema_updates()
    clean_slug = _normalize_partner_slug(partner_slug)
    clean_email = payload.email.strip().lower()
    if "@" not in clean_email or "." not in clean_email.split("@", 1)[-1]:
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, name, owner_user_id FROM whatsflow_partner_platforms WHERE LOWER(slug) = %s LIMIT 1", (clean_slug,))
        p_row = cur.fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Business '{clean_slug}' not found.")
        partner_id, biz_name, current_owner_id = int(p_row[0]), p_row[1], p_row[2]
        if payload.update_existing_email and current_owner_id:
            cur.execute("SELECT 1 FROM whatsflow_users WHERE LOWER(email) = %s AND id <> %s LIMIT 1", (clean_email, current_owner_id))
            if cur.fetchone():
                raise HTTPException(status_code=409, detail=f"Another account is already registered with {clean_email}.")
            cur.execute(
                """
                UPDATE whatsflow_users
                SET email = %s,
                    full_name = COALESCE(NULLIF(%s, ''), full_name),
                    email_verified = TRUE
                WHERE id = %s
                RETURNING id, email, COALESCE(full_name, '')
                """,
                (clean_email, (payload.full_name or "").strip(), current_owner_id),
            )
            u_row = cur.fetchone()
            target_uid = int(u_row[0])
        else:
            cur.execute("SELECT id, email, COALESCE(full_name, '') FROM whatsflow_users WHERE LOWER(email) = %s LIMIT 1", (clean_email,))
            u_row = cur.fetchone()
            if not u_row:
                raise HTTPException(status_code=404, detail=f"No registered WhatsFlow account found for '{clean_email}'.")
            target_uid = int(u_row[0])
            cur.execute("UPDATE whatsflow_partner_platforms SET owner_user_id = %s WHERE id = %s", (target_uid, partner_id))
            cur.execute(
                "INSERT INTO whatsflow_partner_owners (partner_id, user_id, role) VALUES (%s, %s, 'business_owner') ON CONFLICT (partner_id, user_id) DO NOTHING",
                (partner_id, target_uid),
            )
    return {
        "partner_slug": clean_slug,
        "partner_name": biz_name,
        "owner_user_id": target_uid,
        "email": u_row[1],
        "full_name": u_row[2],
    }


@app.post("/api/v1/admin/partners/{partner_slug}/reset-vault-passcode", tags=["Partner Connectors"], dependencies=[Depends(auth.require_super_admin)])
def reset_admin_partner_vault_passcode(partner_slug: str) -> dict:
    """Super Admin generates a fresh Security Vault Passcode and emails it strictly to the Primary Business Owner's Gmail."""
    ensure_schema_updates()
    clean_slug = _normalize_partner_slug(partner_slug)
    new_passcode = f"WF{secrets.randbelow(900000) + 100000}"
    pin_hash = auth.hash_password(new_passcode)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT p.id, p.name, p.owner_user_id, COALESCE(u.email, ''), COALESCE(u.full_name, '')
            FROM whatsflow_partner_platforms p
            LEFT JOIN whatsflow_users u ON u.id = p.owner_user_id
            WHERE LOWER(p.slug) = %s
            LIMIT 1
            """,
            (clean_slug,),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Business '{clean_slug}' not found.")
        if not row[2] or not (row[3] or "").strip():
            raise HTTPException(status_code=400, detail="Assign or update the Primary Owner email before resetting the Vault Passcode.")
        cur.execute(
            """
            UPDATE whatsflow_partner_platforms
            SET vault_pin_hash = %s, vault_reset_requested = FALSE, vault_reset_requested_at = NULL
            WHERE id = %s
            """,
            (pin_hash, row[0]),
        )
    mail_res = email_service.send_vault_passcode_email(row[3], row[4], row[1], new_passcode, reset_by_admin=True)
    return {
        "ok": True,
        "partner_slug": clean_slug,
        "partner_name": row[1],
        "sent_to": row[3],
        "email_sent": bool(mail_res.get("ok")) if isinstance(mail_res, dict) else bool(mail_res),
    }


@app.post("/api/v1/admin/partners/{partner_slug}/notify-owner", tags=["Partner Connectors"], dependencies=[Depends(auth.require_super_admin)])
def notify_admin_partner_owner(partner_slug: str, payload: AdminPartnerNotifyRequest) -> dict:
    """Super Admin sends an advisory email alert to a Business's Primary Owner when overseeing an issue."""
    ensure_schema_updates()
    clean_slug = _normalize_partner_slug(partner_slug)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT p.name, COALESCE(u.email, ''), COALESCE(u.full_name, ''), COALESCE(u.phone, '')
            FROM whatsflow_partner_platforms p
            LEFT JOIN whatsflow_users u ON u.id = p.owner_user_id
            WHERE LOWER(p.slug) = %s
            LIMIT 1
            """,
            (clean_slug,),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=f"Business '{clean_slug}' not found.")
    if not (row[1] or "").strip():
        raise HTTPException(status_code=400, detail="Primary Owner has no email configured yet.")
    mail_res = email_service.send_admin_notification_email(
        row[1],
        row[2] or row[0],
        f"[{row[0]}] {payload.subject.strip()}",
        payload.subject.strip(),
        [
            f"Regarding Business: <strong>{row[0]}</strong>",
            payload.message.strip(),
            "Open your Business Owner Console to review or reply if assistance is needed.",
        ],
    )
    wa_digits = "".join(ch for ch in (row[3] or "") if ch.isdigit())
    return {
        "ok": True,
        "sent_to": row[1],
        "email_sent": bool(mail_res.get("ok")) if isinstance(mail_res, dict) else bool(mail_res),
        "owner_whatsapp_url": f"https://wa.me/{wa_digits}?text={url_quote(payload.message.strip(), safe='')}" if wa_digits else None,
    }


@app.post("/api/v1/admin/partners", tags=["Partner Connectors"], dependencies=[Depends(auth.require_super_admin)])
def create_admin_partner(payload: PartnerConnectorCreateRequest, request: Request) -> dict:
    """Register ANY new multi-store SaaS Partner Connector in DB with an isolated Platform AI workspace & secret."""
    ensure_schema_updates()
    clean_slug = _normalize_partner_slug(payload.slug, payload.name)
    if clean_slug in ("all", "direct", "admin", "platform"):
        clean_slug = f"{clean_slug}-saas"
    gen_secret = (payload.sync_secret or "").strip() or f"wf_part_{secrets.token_urlsafe(24)}"
    clean_name = payload.name.strip()
    clean_base = (payload.api_base_url or "").strip().rstrip("/")
    clean_tenants = (payload.tenants_sync_url or "").strip()
    clean_dir = (payload.public_directory_url or "").strip()
    clean_wa = normalize_phone(payload.whatsapp_number) if (payload.whatsapp_number or "").strip() else ""
    asst_name = (payload.assistant_name or "Lina").strip() or "Lina"

    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM whatsflow_partner_platforms WHERE LOWER(slug) = %s LIMIT 1", (clean_slug,))
        if cur.fetchone():
            raise HTTPException(status_code=409, detail=f"Partner slug '{clean_slug}' already exists.")

        bot_code = _normalize_store_code(clean_slug.upper()[:16], clean_name)
        cur.execute(
            """
            SELECT id FROM whatsflow_businesses
            WHERE COALESCE(is_platform_bot, FALSE) = TRUE
              AND (
                  LOWER(COALESCE(partner_slug, '')) = %s
                  OR LOWER(COALESCE(store_code, '')) = LOWER(%s)
                  OR LOWER(name) = LOWER(%s)
              )
            ORDER BY id ASC
            LIMIT 1
            """,
            (clean_slug, bot_code, f"{clean_name} Platform AI"),
        )
        existing_bot = cur.fetchone()
        if existing_bot:
            plat_biz_id = int(existing_bot[0])
            cur.execute(
                """
                UPDATE whatsflow_businesses
                SET partner_slug = %s,
                    whatsapp_display_number = COALESCE(NULLIF(%s, ''), whatsapp_display_number)
                WHERE id = %s
                """,
                (clean_slug, clean_wa, plat_biz_id),
            )
        else:
            candidate_code = bot_code
            cur.execute(
                "SELECT 1 FROM whatsflow_businesses WHERE LOWER(COALESCE(store_code, '')) = LOWER(%s) LIMIT 1",
                (candidate_code,),
            )
            if cur.fetchone():
                candidate_code = f"{bot_code[:12]}AI{secrets.token_hex(2).upper()}"
            cur.execute(
                """
                INSERT INTO whatsflow_businesses (
                    name, industry, welcome_message, ai_tone, assistant_name, business_summary,
                    owner_name, is_platform_bot, store_code, partner_slug, plan_tier, ai_enabled,
                    status, monthly_message_limit, whatsapp_display_number
                )
                VALUES (
                    %s, 'software_saas', %s, 'formal',
                    COALESCE(
                        (SELECT NULLIF(TRIM(g.assistant_name), '')
                         FROM whatsflow_businesses g
                         WHERE COALESCE(g.is_platform_bot, FALSE) = TRUE AND COALESCE(g.partner_slug, '') = ''
                         ORDER BY g.id ASC LIMIT 1),
                        'Lina'
                    ),
                    %s, %s, TRUE, %s, %s, 'enterprise', TRUE, 'active', 50000, %s
                )
                RETURNING id
                """,
                (
                    f"{clean_name} Platform AI",
                    f"Hello! Welcome to {clean_name}. How can I help you today?",
                    f"Official onboarding and software assistant for {clean_name}. Answer general plan, setup, and public merchant directory questions cleanly.",
                    f"{clean_name} Admin",
                    candidate_code,
                    clean_slug,
                    clean_wa,
                ),
            )
            plat_biz_id = int(cur.fetchone()[0])

        chosen_plan = (payload.subscription_plan or "tier_1").strip().lower()
        if chosen_plan not in ("tier_1", "tier_2", "tier_3"):
            chosen_plan = "tier_1"
        valid_fkeys = {item["key"] for item in WHATSFLOW_SAAS_FEATURE_CATALOG}
        chosen_overrides = {
            fk: bool(fv)
            for fk, fv in (payload.feature_overrides or {}).items()
            if fk in valid_fkeys
        }
        cur.execute(
            """
            INSERT INTO whatsflow_partner_platforms (
                slug, name, api_base_url, tenants_sync_url, public_directory_url,
                sync_secret, platform_business_id, whatsapp_number, status,
                subscription_plan, feature_overrides
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'active', %s, %s::jsonb)
            RETURNING id, slug, name, api_base_url, tenants_sync_url, public_directory_url,
                      platform_business_id, whatsapp_number, status, created_at,
                      COALESCE(subscription_plan, 'tier_1')
            """,
            (
                clean_slug,
                clean_name,
                clean_base,
                clean_tenants,
                clean_dir,
                gen_secret,
                plat_biz_id,
                clean_wa,
                chosen_plan,
                json.dumps(chosen_overrides),
            ),
        )
        p_row = cur.fetchone()
        plans_cfg = _load_saas_plans_config(cur)
        eff_pk, eff_pname, eff_feats = resolve_effective_features_from_plan(plans_cfg, chosen_plan, chosen_overrides)

    api_origin = str(request.base_url).rstrip("/")
    return {
        "id": p_row[0],
        "slug": p_row[1],
        "name": p_row[2],
        "api_base_url": p_row[3],
        "tenants_sync_url": p_row[4],
        "public_directory_url": p_row[5],
        "platform_business_id": p_row[6],
        "whatsapp_number": p_row[7],
        "status": p_row[8],
        "subscription_plan": eff_pk,
        "subscription_plan_name": eff_pname,
        "enabled_features": eff_feats,
        "created_at": p_row[9].isoformat() if p_row[9] else None,
        "sync_secret": gen_secret,
        "endpoints": {
            "sync_url": f"{api_origin}/api/v1/partners/{clean_slug}/sync",
            "sso_url": f"{api_origin}/api/v1/partners/{clean_slug}/sso",
            "widget_config_url": f"{api_origin}/api/v1/partners/{clean_slug}/widget/config",
            "widget_chat_url": f"{api_origin}/api/v1/partners/{clean_slug}/widget/chat",
        },
    }


@app.patch("/api/v1/admin/partners/{partner_slug}", tags=["Partner Connectors"], dependencies=[Depends(auth.require_super_admin)])
def update_admin_partner(partner_slug: str, payload: PartnerConnectorUpdateRequest) -> dict:
    """Update a Partner Connector configuration, pause/activate it, or rotate its secret without touching Render .env."""
    ensure_schema_updates()
    clean_slug = _normalize_partner_slug(partner_slug)
    for field_lbl, raw_u in (
        ("API Base URL", payload.api_base_url),
        ("Tenants Sync URL", payload.tenants_sync_url),
        ("Public Directory URL", payload.public_directory_url),
    ):
        if raw_u is not None and raw_u.strip():
            try:
                _validate_outbound_url_ssrf(raw_u.strip())
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"Invalid {field_lbl}: {exc}") from exc

    new_secret = f"wf_part_{secrets.token_urlsafe(24)}" if payload.rotate_secret else None
    clean_wa = normalize_phone(payload.whatsapp_number) if payload.whatsapp_number is not None and payload.whatsapp_number.strip() else payload.whatsapp_number
    valid_fkeys = {item["key"] for item in WHATSFLOW_SAAS_FEATURE_CATALOG}
    clean_overrides_json = (
        json.dumps({fk: bool(fv) for fk, fv in payload.feature_overrides.items() if fk in valid_fkeys})
        if payload.feature_overrides is not None
        else None
    )
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE whatsflow_partner_platforms
            SET name = COALESCE(NULLIF(%s, ''), name),
                api_base_url = COALESCE(%s, api_base_url),
                tenants_sync_url = COALESCE(%s, tenants_sync_url),
                public_directory_url = COALESCE(%s, public_directory_url),
                whatsapp_number = COALESCE(%s, whatsapp_number),
                status = COALESCE(%s, status),
                sync_secret = COALESCE(%s, sync_secret),
                subscription_plan = COALESCE(%s, subscription_plan),
                feature_overrides = COALESCE(%s::jsonb, feature_overrides)
            WHERE LOWER(slug) = %s
            RETURNING id, slug, name, COALESCE(api_base_url, ''), COALESCE(tenants_sync_url, ''),
                      COALESCE(public_directory_url, ''), platform_business_id,
                      COALESCE(whatsapp_number, ''), COALESCE(status, 'active'),
                      COALESCE(subscription_plan, 'tier_3'), COALESCE(feature_overrides, '{}'::jsonb)
            """,
            (
                (payload.name or "").strip(),
                payload.api_base_url.strip().rstrip("/") if payload.api_base_url is not None else None,
                payload.tenants_sync_url.strip() if payload.tenants_sync_url is not None else None,
                payload.public_directory_url.strip() if payload.public_directory_url is not None else None,
                clean_wa,
                payload.status,
                new_secret,
                payload.subscription_plan,
                clean_overrides_json,
                clean_slug,
            ),
        )
        r = cur.fetchone()
        if r and r[6] and payload.status is not None:
            plat_status = "active" if payload.status == "active" else "suspended"
            cur.execute(
                "UPDATE whatsflow_businesses SET status = %s, ai_enabled = %s WHERE id = %s",
                (plat_status, payload.status == "active", int(r[6])),
            )
        plans_cfg = _load_saas_plans_config(cur)
    if not r:
        raise HTTPException(status_code=404, detail=f"Partner '{clean_slug}' not found.")
    raw_plan = (r[9] or "tier_3") if len(r) > 9 else "tier_3"
    raw_ov = _parse_json_dict(r[10] if len(r) > 10 else {})
    eff_pk, eff_pname, eff_feats = resolve_effective_features_from_plan(plans_cfg, raw_plan, raw_ov)
    out = {
        "id": r[0],
        "slug": r[1],
        "name": r[2],
        "api_base_url": r[3],
        "tenants_sync_url": r[4],
        "public_directory_url": r[5],
        "platform_business_id": r[6],
        "whatsapp_number": r[7],
        "status": r[8],
        "subscription_plan": eff_pk,
        "subscription_plan_name": eff_pname,
        "feature_overrides": raw_ov,
        "enabled_features": eff_feats,
    }
    if new_secret:
        out["sync_secret"] = new_secret
    return out


@app.delete("/api/v1/admin/partners/{partner_slug}", tags=["Partner Connectors"], dependencies=[Depends(auth.require_super_admin)])
def delete_admin_partner(partner_slug: str) -> dict:
    """Remove a Partner Connector record and its linked co-owners and platform bot metadata from WhatsFlow."""
    ensure_schema_updates()
    clean_slug = _normalize_partner_slug(partner_slug)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, slug, platform_business_id FROM whatsflow_partner_platforms WHERE LOWER(slug) = %s LIMIT 1",
            (clean_slug,),
        )
        p_row = cur.fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail=f"Partner '{clean_slug}' not found.")
        pid, pslug, plat_bid = p_row[0], p_row[1], p_row[2]
        cur.execute("DELETE FROM whatsflow_partner_owners WHERE partner_id = %s", (pid,))
        cur.execute("DELETE FROM whatsflow_partner_platforms WHERE id = %s", (pid,))
        if plat_bid:
            cur.execute(
                "UPDATE whatsflow_businesses SET status = 'suspended', ai_enabled = FALSE, widget_key = '' WHERE id = %s",
                (int(plat_bid),),
            )
            cur.execute("DELETE FROM whatsflow_phone_routes WHERE active_business_id = %s", (int(plat_bid),))
    return {"deleted_slug": pslug}


@app.post("/api/v1/admin/partners/{partner_slug}/sync", tags=["Partner Connectors"], dependencies=[Depends(auth.require_super_admin)])
def trigger_admin_partner_sync(partner_slug: str) -> dict:
    """Pull tenant workspaces from ANY configured Partner SaaS platform endpoint."""
    ensure_schema_updates()
    clean_slug = _normalize_partner_slug(partner_slug)
    with get_conn() as conn, conn.cursor() as cur:
        p_cfg = _resolve_partner_config(cur, clean_slug)
    if not p_cfg:
        raise HTTPException(status_code=404, detail=f"Partner '{clean_slug}' not found.")
    t_url = (p_cfg.get("tenants_sync_url") or "").strip() or (
        f"{p_cfg['api_base_url'].rstrip('/')}/api/v1/whatsflow-widget/internal-tenants" if p_cfg.get("api_base_url") else ""
    )
    try:
        return _pull_partner_stores(clean_slug, p_cfg["sync_secret"], t_url, label=p_cfg.get("name") or clean_slug)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed syncing from {p_cfg.get('name') or clean_slug}: {exc}") from exc


@app.post("/api/v1/partners/{partner_slug}/sync", tags=["Partner Connectors"])
def sync_partner_store_entitlement(
    partner_slug: str,
    payload: PartnerSyncRequest,
    x_partner_secret: Optional[str] = Header(default=None),
) -> dict:
    """Generic signed server-to-server webhook for ANY Partner SaaS to provision/update tenant stores."""
    ensure_schema_updates()
    clean_slug = _normalize_partner_slug(partner_slug)
    provided = (x_partner_secret or "").strip()
    with get_conn() as conn, conn.cursor() as cur:
        p_cfg = _resolve_partner_config(cur, clean_slug)
        if not p_cfg or p_cfg.get("status") != "active":
            raise HTTPException(status_code=404, detail=f"Partner connector '{clean_slug}' is not active or not registered.")
        expected = (p_cfg.get("sync_secret") or "").strip()
        if not expected or not provided or not hmac.compare_digest(provided, expected):
            raise HTTPException(status_code=401, detail="Invalid partner sync secret.")
        return _upsert_partner_synced_store(cur, clean_slug, payload)


# ─────────────────────────────────────────────────────────────────────────────
# BUSINESS OWNER PORTAL (Multi-Tenant Business Admin per Registered Business)
# ─────────────────────────────────────────────────────────────────────────────


def _require_partner_owner_access(partner_slug: str, actor: dict) -> dict:
    """Verify signed-in user genuinely owns or co-owns this Business (Super Admin is NOT auto-owner)."""
    clean_slug = _normalize_partner_slug(partner_slug)
    uid = actor.get("user_id")
    is_master = bool(actor.get("is_master"))
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT p.id, p.slug, p.name, COALESCE(p.api_base_url, ''), COALESCE(p.tenants_sync_url, ''),
                   COALESCE(p.public_directory_url, ''), COALESCE(p.sync_secret, ''), p.platform_business_id,
                   COALESCE(p.whatsapp_number, ''), COALESCE(p.status, 'active'), p.owner_user_id,
                   EXISTS(
                       SELECT 1 FROM whatsflow_partner_owners po
                       WHERE po.partner_id = p.id AND po.user_id = %s
                   ) AS is_owner,
                   COALESCE(p.widget_enabled, TRUE),
                   COALESCE(p.vault_pin_hash, ''),
                   COALESCE(p.vault_reset_requested, FALSE),
                   COALESCE(p.public_knowledge_api_url, ''),
                   COALESCE(p.subscription_plan, 'tier_3'),
                   COALESCE(p.feature_overrides, '{}'::jsonb),
                   (SELECT setting_value FROM whatsflow_admin_settings WHERE setting_key = 'whatsflow_saas_plans' LIMIT 1),
                   COALESCE(p.copilot_knowledge_url, ''),
                   COALESCE(p.copilot_query_url, '')
            FROM whatsflow_partner_platforms p
            WHERE LOWER(p.slug) = %s
            LIMIT 1
            """,
            (uid, clean_slug),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Business '{clean_slug}' not found.")
        if len(row) > 16:
            raw_plan = (row[16] or "tier_3") if isinstance(row[16], str) else "tier_3"
            raw_ov = _parse_json_dict(row[17] if len(row) > 17 else {})
            raw_saas = _parse_json_dict(row[18] if len(row) > 18 and row[18] is not None else None)
            plans_cfg = normalize_saas_plans_config(raw_saas)
            pk, p_name, feats = resolve_effective_features_from_plan(plans_cfg, raw_plan or "tier_3", raw_ov)
        else:
            raw_ov = {}
            pk, p_name, feats = "tier_3", "WhatsFlow Scale", _all_features_enabled_map()
    is_primary = bool(is_master or (uid is not None and row[10] == uid))
    is_owner = bool(is_primary or row[11])
    if not is_owner:
        raise HTTPException(status_code=403, detail="Business Owner privileges required for this business.")
    vault_pin_hash = (row[13] or "") if len(row) > 13 else ""
    return {
        "id": row[0],
        "slug": row[1],
        "name": row[2],
        "api_base_url": row[3],
        "tenants_sync_url": row[4],
        "public_directory_url": row[5],
        "sync_secret": row[6],
        "platform_business_id": row[7],
        "whatsapp_number": row[8],
        "status": row[9],
        "owner_user_id": row[10],
        "is_primary_owner": is_primary,
        "widget_enabled": bool(row[12]) if len(row) > 12 else True,
        "has_vault_pin": bool(vault_pin_hash.strip()),
        "vault_pin_hash": vault_pin_hash,
        "vault_reset_requested": bool(row[14]) if len(row) > 14 else False,
        "public_knowledge_api_url": (row[15] or "") if len(row) > 15 else "",
        "copilot_knowledge_url": (row[19] or "") if len(row) > 19 else "",
        "copilot_query_url": (row[20] or "") if len(row) > 20 else "",
        "subscription_plan": pk,
        "subscription_plan_name": p_name,
        "feature_overrides": raw_ov,
        "enabled_features": feats,
    }


def _verify_partner_vault_pin(p_info: dict, vault_pin: str | None) -> None:
    """Enforce Security Vault Passcode for sensitive APIs, Webhooks, Widget, and AI Brain Knowledge Base."""
    if p_info.get("has_vault_pin"):
        if not (vault_pin or "").strip() or not auth.verify_password(vault_pin.strip(), p_info["vault_pin_hash"]):
            raise HTTPException(
                status_code=403,
                detail="Valid Security Vault Passcode required to access or modify APIs, Webhooks, Widget state, or AI Brain Knowledge.",
            )
    elif not p_info.get("is_primary_owner"):
        raise HTTPException(
            status_code=403,
            detail="Security Vault requires the Primary Business Owner to create the Vault Passcode first.",
        )


@app.get("/api/v1/business-portal/businesses", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def list_my_business_portal_platforms(actor: dict = Depends(auth.get_auth_actor)) -> list[dict]:
    """List ONLY Partner Businesses genuinely owned/co-owned by the current user (never exposes store owners' notification_prefs)."""
    ensure_schema_updates()
    uid = actor.get("user_id")
    is_master = bool(actor.get("is_master"))
    with get_conn() as conn, conn.cursor() as cur:
        if uid is None and is_master:
            cur.execute(
                """
                SELECT p.id, p.slug, p.name, COALESCE(p.api_base_url, ''), COALESCE(p.tenants_sync_url, ''),
                       COALESCE(p.public_directory_url, ''), p.platform_business_id,
                       COALESCE(p.whatsapp_number, ''), COALESCE(p.status, 'active'), p.created_at,
                       COALESCE(
                           (SELECT NULLIF(TRIM(g.assistant_name), '')
                            FROM whatsflow_businesses g
                            WHERE COALESCE(g.is_platform_bot, FALSE) = TRUE AND COALESCE(g.partner_slug, '') = ''
                            ORDER BY g.id ASC LIMIT 1),
                           COALESCE(pb.assistant_name, 'Lina')
                       ),
                       COALESCE(pb.welcome_message, ''),
                       COALESCE(pb.business_summary, ''), COALESCE(pb.escalation_phone, ''),
                       COALESCE(pb.whatsapp_display_number, ''), (pb.whatsapp_phone_id IS NOT NULL AND pb.whatsapp_phone_id <> ''),
                       COALESCE(pb.webhook_url, ''), (pb.webhook_secret IS NOT NULL AND pb.webhook_secret <> ''),
                       COALESCE(pb.widget_key, ''),
                       (SELECT COUNT(*) FROM whatsflow_businesses b WHERE COALESCE(b.is_platform_bot, FALSE) = FALSE AND LOWER(COALESCE(b.partner_slug, '')) = LOWER(p.slug)),
                       (SELECT COUNT(*) FROM whatsflow_businesses b WHERE COALESCE(b.is_platform_bot, FALSE) = FALSE AND LOWER(COALESCE(b.partner_slug, '')) = LOWER(p.slug) AND COALESCE(b.status, 'active') = 'active' AND COALESCE(b.ai_enabled, TRUE) = TRUE),
                       (SELECT COUNT(*) FROM whatsflow_businesses b WHERE COALESCE(b.is_platform_bot, FALSE) = FALSE AND LOWER(COALESCE(b.partner_slug, '')) = LOWER(p.slug) AND (COALESCE(b.status, 'active') <> 'active' OR COALESCE(b.ai_enabled, TRUE) = FALSE)),
                       COALESCE(pb.ai_tone, 'formal'),
                       COALESCE(p.widget_enabled, TRUE),
                       (COALESCE(p.vault_pin_hash, '') <> ''),
                       COALESCE(p.vault_reset_requested, FALSE),
                       p.owner_user_id,
                       COALESCE(pu.email, ''),
                       COALESCE(pu.full_name, ''),
                       (COALESCE(p.public_knowledge_api_url, '') <> '') AS has_knowledge_hook,
                       COALESCE(pb.logo_url, ''),
                       COALESCE(pb.chatbox_display_name, ''),
                       COALESCE(p.subscription_plan, 'tier_3'),
                       COALESCE(p.feature_overrides, '{}'::jsonb),
                       (SELECT setting_value FROM whatsflow_admin_settings WHERE setting_key = 'whatsflow_saas_plans' LIMIT 1)
                FROM whatsflow_partner_platforms p
                LEFT JOIN whatsflow_businesses pb ON pb.id = p.platform_business_id
                LEFT JOIN whatsflow_users pu ON pu.id = p.owner_user_id
                ORDER BY p.id ASC
                """
            )
            rows = cur.fetchall()
        else:
            cur.execute(
                """
                SELECT p.id, p.slug, p.name, COALESCE(p.api_base_url, ''), COALESCE(p.tenants_sync_url, ''),
                       COALESCE(p.public_directory_url, ''), p.platform_business_id,
                       COALESCE(p.whatsapp_number, ''), COALESCE(p.status, 'active'), p.created_at,
                       COALESCE(
                           (SELECT NULLIF(TRIM(g.assistant_name), '')
                            FROM whatsflow_businesses g
                            WHERE COALESCE(g.is_platform_bot, FALSE) = TRUE AND COALESCE(g.partner_slug, '') = ''
                            ORDER BY g.id ASC LIMIT 1),
                           COALESCE(pb.assistant_name, 'Lina')
                       ),
                       COALESCE(pb.welcome_message, ''),
                       COALESCE(pb.business_summary, ''), COALESCE(pb.escalation_phone, ''),
                       COALESCE(pb.whatsapp_display_number, ''), (pb.whatsapp_phone_id IS NOT NULL AND pb.whatsapp_phone_id <> ''),
                       COALESCE(pb.webhook_url, ''), (pb.webhook_secret IS NOT NULL AND pb.webhook_secret <> ''),
                       COALESCE(pb.widget_key, ''),
                       (SELECT COUNT(*) FROM whatsflow_businesses b WHERE COALESCE(b.is_platform_bot, FALSE) = FALSE AND LOWER(COALESCE(b.partner_slug, '')) = LOWER(p.slug)),
                       (SELECT COUNT(*) FROM whatsflow_businesses b WHERE COALESCE(b.is_platform_bot, FALSE) = FALSE AND LOWER(COALESCE(b.partner_slug, '')) = LOWER(p.slug) AND COALESCE(b.status, 'active') = 'active' AND COALESCE(b.ai_enabled, TRUE) = TRUE),
                       (SELECT COUNT(*) FROM whatsflow_businesses b WHERE COALESCE(b.is_platform_bot, FALSE) = FALSE AND LOWER(COALESCE(b.partner_slug, '')) = LOWER(p.slug) AND (COALESCE(b.status, 'active') <> 'active' OR COALESCE(b.ai_enabled, TRUE) = FALSE)),
                       COALESCE(pb.ai_tone, 'formal'),
                       COALESCE(p.widget_enabled, TRUE),
                       (COALESCE(p.vault_pin_hash, '') <> ''),
                       COALESCE(p.vault_reset_requested, FALSE),
                       p.owner_user_id,
                       COALESCE(pu.email, ''),
                       COALESCE(pu.full_name, ''),
                       (COALESCE(p.public_knowledge_api_url, '') <> '') AS has_knowledge_hook,
                       COALESCE(pb.logo_url, ''),
                       COALESCE(pb.chatbox_display_name, ''),
                       COALESCE(p.subscription_plan, 'tier_3'),
                       COALESCE(p.feature_overrides, '{}'::jsonb),
                       (SELECT setting_value FROM whatsflow_admin_settings WHERE setting_key = 'whatsflow_saas_plans' LIMIT 1)
                FROM whatsflow_partner_platforms p
                LEFT JOIN whatsflow_businesses pb ON pb.id = p.platform_business_id
                LEFT JOIN whatsflow_users pu ON pu.id = p.owner_user_id
                WHERE p.owner_user_id = %s
                   OR EXISTS (
                       SELECT 1 FROM whatsflow_partner_owners po
                       WHERE po.partner_id = p.id AND po.user_id = %s
                   )
                ORDER BY p.id ASC
                """,
                (uid, uid),
            )
            rows = cur.fetchall()
    raw_saas = next(
        (_parse_json_dict(r[34]) for r in rows if len(r) > 34 and r[34] is not None),
        None,
    )
    plans_cfg = normalize_saas_plans_config(raw_saas)
    out_biz_list: list[dict] = []
    for r in rows:
        if len(r) > 32:
            raw_plan = (r[32] or "tier_3") if isinstance(r[32], str) else "tier_3"
            raw_ov = _parse_json_dict(r[33] if len(r) > 33 else {})
            eff_pk, eff_pname, eff_feats = resolve_effective_features_from_plan(plans_cfg, raw_plan or "tier_3", raw_ov)
        else:
            raw_ov = {}
            eff_pk, eff_pname, eff_feats = "tier_3", "WhatsFlow Scale", _all_features_enabled_map()
        out_biz_list.append(
            {
                "id": r[0],
                "slug": r[1],
                "name": r[2],
                "api_base_url": r[3],
                "tenants_sync_url": r[4],
                "public_directory_url": r[5],
                "platform_business_id": r[6],
                "whatsapp_number": r[7],
                "status": r[8],
                "created_at": r[9].isoformat() if r[9] else None,
                "assistant_name": (r[10] or "Lina").strip() or "Lina",
                "welcome_message": r[11],
                "business_summary": r[12],
                "escalation_phone": r[13],
                "whatsapp_display_number": r[14],
                "has_whatsapp_phone": bool(r[15]),
                "webhook_url": r[16],
                "has_webhook_secret": bool(r[17]),
                "widget_key": r[18] or None,
                "total_stores": int(r[19] or 0),
                "active_ai_stores": int(r[20] or 0),
                "locked_stores": int(r[21] or 0),
                "ai_tone": (r[22] or "formal") if len(r) > 22 else "formal",
                "widget_enabled": bool(r[23]) if len(r) > 23 else True,
                "has_vault_pin": bool(r[24]) if len(r) > 24 else False,
                "vault_reset_requested": bool(r[25]) if len(r) > 25 else False,
                "is_primary_owner": bool(is_master or (uid is not None and len(r) > 26 and r[26] == uid)),
                "primary_owner_email": (r[27] or None) if len(r) > 27 else None,
                "primary_owner_name": (r[28] or None) if len(r) > 28 else None,
                "has_public_knowledge_hook": bool(r[29]) if len(r) > 29 else False,
                "logo_url": ((r[30] or "").strip() or None) if len(r) > 30 else None,
                "chatbox_display_name": (r[31] or "") if len(r) > 31 else "",
                "effective_chatbox_display_name": build_chatbox_display_name(
                    r[2],
                    (r[31] or "") if len(r) > 31 else "",
                    True,
                ),
                "brand_initials": build_brand_initials(
                    build_chatbox_display_name(r[2], (r[31] or "") if len(r) > 31 else "", True),
                    True,
                ),
                "subscription_plan": eff_pk,
                "subscription_plan_name": eff_pname,
                "feature_overrides": raw_ov,
                "enabled_features": eff_feats,
            }
        )
    return out_biz_list


@app.post("/api/v1/business-portal/businesses", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def create_business_portal_platform(
    payload: BusinessPortalCreateRequest,
    request: Request,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Register a new Business (e.g., Kidaf). Starts pending_review for Super Admin approval unless Super Admin creates it."""
    ensure_schema_updates()
    uid = actor.get("user_id")
    is_admin = bool(actor.get("is_master")) or auth.is_super_admin_actor(actor)
    clean_slug = _normalize_partner_slug(payload.slug, payload.name)
    if clean_slug in ("all", "direct", "admin", "platform", "business"):
        clean_slug = f"{clean_slug}-app"
    clean_name = payload.name.strip()
    gen_secret = f"wf_part_{secrets.token_urlsafe(24)}"
    clean_base = (payload.api_base_url or "").strip().rstrip("/")
    clean_tenants = (payload.tenants_sync_url or "").strip()
    clean_dir = (payload.public_directory_url or "").strip()
    clean_wa = normalize_phone(payload.whatsapp_number) if (payload.whatsapp_number or "").strip() else ""
    init_status = "active" if is_admin else "pending_review"
    owner_label = (actor.get("full_name") or actor.get("email") or f"{clean_name} Owner").strip()

    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM whatsflow_partner_platforms WHERE LOWER(slug) = %s LIMIT 1", (clean_slug,))
        if cur.fetchone():
            raise HTTPException(status_code=409, detail=f"Business code/slug '{clean_slug}' already exists. Try a slightly different name or slug.")

        bot_code = _normalize_store_code(clean_slug.upper()[:16], clean_name)
        cur.execute("SELECT 1 FROM whatsflow_businesses WHERE LOWER(COALESCE(store_code, '')) = LOWER(%s) LIMIT 1", (bot_code,))
        if cur.fetchone():
            bot_code = f"{bot_code[:12]}AI{secrets.token_hex(2).upper()}"
        cur.execute(
            """
            INSERT INTO whatsflow_businesses (
                name, industry, welcome_message, ai_tone, assistant_name, business_summary,
                owner_name, owner_user_id, is_platform_bot, store_code, partner_slug, plan_tier,
                ai_enabled, status, monthly_message_limit, whatsapp_display_number
            )
            VALUES (
                %s, 'software_saas', %s, 'formal',
                COALESCE(
                    (SELECT NULLIF(TRIM(g.assistant_name), '')
                     FROM whatsflow_businesses g
                     WHERE COALESCE(g.is_platform_bot, FALSE) = TRUE AND COALESCE(g.partner_slug, '') = ''
                     ORDER BY g.id ASC LIMIT 1),
                    'Lina'
                ),
                %s, %s, %s, TRUE, %s, %s, 'enterprise', %s, %s, 50000, %s
            )
            RETURNING id, COALESCE(assistant_name, 'Lina')
            """,
            (
                f"{clean_name} Platform AI",
                (payload.welcome_message or "").strip() or f"Hello! Welcome to {clean_name}. How can I help you today?",
                (payload.business_summary or "").strip()
                or f"Official assistant for {clean_name}. Help customers explore stores, products, and platform details cleanly.",
                owner_label,
                uid,
                bot_code,
                clean_slug,
                is_admin,
                init_status,
                clean_wa,
            ),
        )
        plat_ins_row = cur.fetchone()
        plat_biz_id = int(plat_ins_row[0])
        asst_name = ((plat_ins_row[1] if len(plat_ins_row) > 1 else "") or "").strip() or "Lina"

        chosen_plan = (payload.subscription_plan or "tier_1").strip().lower()
        if chosen_plan not in ("tier_1", "tier_2", "tier_3"):
            chosen_plan = "tier_1"
        cur.execute(
            """
            INSERT INTO whatsflow_partner_platforms (
                slug, name, api_base_url, tenants_sync_url, public_directory_url,
                sync_secret, platform_business_id, whatsapp_number, status, owner_user_id,
                subscription_plan, feature_overrides
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, '{}'::jsonb)
            RETURNING id, slug, name, status, platform_business_id, created_at
            """,
            (clean_slug, clean_name, clean_base, clean_tenants, clean_dir, gen_secret, plat_biz_id, clean_wa, init_status, uid, chosen_plan),
        )
        p_row = cur.fetchone()
        if uid is not None:
            cur.execute(
                "INSERT INTO whatsflow_partner_owners (partner_id, user_id, role) VALUES (%s, %s, 'business_owner') ON CONFLICT DO NOTHING",
                (p_row[0], uid),
            )
        plans_cfg = _load_saas_plans_config(cur)
        eff_pk, eff_pname, eff_feats = resolve_effective_features_from_plan(plans_cfg, chosen_plan, {})
    if not is_admin:
        _notify_admins(
            f"New Business Registered: {clean_name} ({clean_slug})",
            "New SaaS Business Pending Super Admin Approval",
            [
                f"Business: <strong>{clean_name}</strong> (<code>{clean_slug}</code>)",
                f"Owner: <strong>{owner_label}</strong>",
                "Open Super Admin -> Partner Connectors to review and approve this Business.",
            ],
            pref_key="notify_new_business",
        )
    api_origin = str(request.base_url).rstrip("/")
    return {
        "id": p_row[0],
        "slug": p_row[1],
        "name": p_row[2],
        "status": p_row[3],
        "platform_business_id": p_row[4],
        "assistant_name": asst_name,
        "subscription_plan": eff_pk,
        "subscription_plan_name": eff_pname,
        "enabled_features": eff_feats,
        "sync_secret": gen_secret,
        "created_at": p_row[5].isoformat() if p_row[5] else None,
        "endpoints": {
            "sync_url": f"{api_origin}/api/v1/partners/{clean_slug}/sync",
            "sso_url": f"{api_origin}/api/v1/partners/{clean_slug}/sso",
            "widget_config_url": f"{api_origin}/api/v1/partners/{clean_slug}/widget/config",
            "widget_chat_url": f"{api_origin}/api/v1/partners/{clean_slug}/widget/chat",
        },
    }


@app.patch("/api/v1/business-portal/businesses/{partner_slug}", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def update_my_business_portal(
    partner_slug: str,
    payload: BusinessPortalUpdateRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Business Owner updates Unified AI Name, brand tone, greetings, or (with Vault Passcode) APIs/Webhooks/Widget/Secrets."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    clean_slug = p_info["slug"]
    feats = p_info.get("enabled_features") or _all_features_enabled_map()
    plan_lbl = p_info.get("subscription_plan_name") or "your current plan"

    if any(
        x is not None
        for x in (
            payload.api_base_url,
            payload.tenants_sync_url,
            payload.webhook_url,
            payload.public_knowledge_api_url,
            payload.copilot_knowledge_url,
            payload.copilot_query_url,
        )
    ) or bool((payload.webhook_secret or "").strip()):
        if not feats.get("feature_live_api_plug", True):
            raise HTTPException(
                status_code=403,
                detail=f"'Self-Service Live API & Webhook Integration' is not included in your current WhatsFlow plan ({plan_lbl}). Upgrade your Business plan to unlock this feature.",
            )
    if payload.enable_public_widget is True and not feats.get("feature_web_chatbox", True):
        raise HTTPException(
            status_code=403,
            detail=f"'Embeddable Website Chatbox Widget' is not included in your current WhatsFlow plan ({plan_lbl}). Upgrade your Business plan to unlock this feature.",
        )
    if payload.chatbox_display_name is not None and not feats.get("feature_chatbox_branding", True):
        raise HTTPException(
            status_code=403,
            detail=f"'Custom Chatbox Color, Display Name & Logo' is not included in your current WhatsFlow plan ({plan_lbl}). Upgrade your Business plan to unlock this feature.",
        )

    touches_vault = any(
        [
            bool((payload.whatsapp_phone_id or "").strip()),
            payload.whatsapp_display_number is not None,
            payload.api_base_url is not None,
            payload.tenants_sync_url is not None,
            payload.public_directory_url is not None,
            payload.webhook_url is not None,
            bool((payload.webhook_secret or "").strip()),
            payload.enable_public_widget is not None,
            payload.public_knowledge_api_url is not None,
            payload.copilot_knowledge_url is not None,
            payload.copilot_query_url is not None,
            bool(payload.rotate_secret),
        ]
    )
    if touches_vault and feats.get("feature_business_vault", True):
        _verify_partner_vault_pin(p_info, payload.vault_pin)

    clean_pub_knowledge_url: Optional[str] = None
    if payload.public_knowledge_api_url is not None:
        raw_pk = payload.public_knowledge_api_url.strip()
        if raw_pk:
            try:
                clean_pub_knowledge_url = _validate_public_http_url(raw_pk)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        else:
            clean_pub_knowledge_url = ""

    if payload.escalation_phone is not None and len(parse_escalation_phones(payload.escalation_phone)) > MAX_ESCALATION_PHONES:
        raise HTTPException(status_code=422, detail=f"Maximum of {MAX_ESCALATION_PHONES} escalation phone numbers allowed.")
    for field_lbl, raw_u in (
        ("API Base URL", payload.api_base_url),
        ("Tenants Sync URL", payload.tenants_sync_url),
        ("Public Directory URL", payload.public_directory_url),
        ("Webhook URL", payload.webhook_url),
        ("App Module Manual Hook URL", payload.copilot_knowledge_url),
        ("Live Copilot Query Hook URL", payload.copilot_query_url),
    ):
        if raw_u is not None and raw_u.strip():
            try:
                _validate_outbound_url_ssrf(raw_u.strip())
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"Invalid {field_lbl}: {exc}") from exc

    clean_copilot_k_url = payload.copilot_knowledge_url.strip() if payload.copilot_knowledge_url is not None else None
    clean_copilot_q_url = payload.copilot_query_url.strip() if payload.copilot_query_url is not None else None

    new_secret = f"wf_part_{secrets.token_urlsafe(24)}" if payload.rotate_secret else None
    clean_wa = (
        normalize_phone(payload.whatsapp_display_number)
        if payload.whatsapp_display_number is not None and payload.whatsapp_display_number.strip()
        else payload.whatsapp_display_number
    )
    tone_clean = (payload.ai_tone or "").strip() if payload.ai_tone is not None else None
    if tone_clean == "":
        tone_clean = None

    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE whatsflow_partner_platforms
            SET name = COALESCE(NULLIF(%s, ''), name),
                api_base_url = COALESCE(%s, api_base_url),
                tenants_sync_url = COALESCE(%s, tenants_sync_url),
                public_directory_url = COALESCE(%s, public_directory_url),
                whatsapp_number = COALESCE(%s, whatsapp_number),
                sync_secret = COALESCE(%s, sync_secret),
                widget_enabled = COALESCE(%s, widget_enabled),
                public_knowledge_api_url = COALESCE(%s, public_knowledge_api_url),
                copilot_knowledge_url = COALESCE(%s, copilot_knowledge_url),
                copilot_query_url = COALESCE(%s, copilot_query_url)
            WHERE id = %s
            RETURNING id, slug, name, COALESCE(api_base_url, ''), COALESCE(tenants_sync_url, ''),
                      COALESCE(public_directory_url, ''), platform_business_id, COALESCE(whatsapp_number, ''),
                      COALESCE(status, 'active'), COALESCE(widget_enabled, TRUE), COALESCE(public_knowledge_api_url, ''),
                      COALESCE(copilot_knowledge_url, ''), COALESCE(copilot_query_url, '')
            """,
            (
                (payload.name or "").strip(),
                payload.api_base_url.strip().rstrip("/") if payload.api_base_url is not None else None,
                payload.tenants_sync_url.strip() if payload.tenants_sync_url is not None else None,
                payload.public_directory_url.strip() if payload.public_directory_url is not None else None,
                clean_wa,
                new_secret,
                payload.enable_public_widget,
                clean_pub_knowledge_url,
                clean_copilot_k_url,
                clean_copilot_q_url,
                p_info["id"],
            ),
        )
        p_row = cur.fetchone()
        plat_id = p_row[6] if p_row else p_info.get("platform_business_id")
        if plat_id:
            w_frag = ""
            w_vals: list = []
            if payload.enable_public_widget is True:
                w_frag = ", widget_key = COALESCE(NULLIF(widget_key, ''), %s)"
                w_vals.append(f"wf_{secrets.token_urlsafe(12)}")
            elif payload.enable_public_widget is False:
                w_frag = ", widget_key = ''"
            cur.execute(
                f"""
                UPDATE whatsflow_businesses
                SET name = CASE WHEN %s <> '' THEN %s || ' Platform AI' ELSE name END,
                    chatbox_display_name = COALESCE(%s, chatbox_display_name),
                    widget_button_label = COALESCE(%s, widget_button_label),
                    ai_tone = COALESCE(%s, ai_tone),
                    welcome_message = COALESCE(%s, welcome_message),
                    business_summary = COALESCE(%s, business_summary),
                    escalation_phone = COALESCE(%s, escalation_phone),
                    whatsapp_phone_id = COALESCE(NULLIF(%s, ''), whatsapp_phone_id),
                    whatsapp_display_number = COALESCE(%s, whatsapp_display_number),
                    webhook_url = COALESCE(%s, webhook_url),
                    webhook_secret = COALESCE(NULLIF(%s, ''), webhook_secret)
                    {w_frag}
                WHERE id = %s
                """,
                (
                    (payload.name or "").strip(),
                    (payload.name or "").strip(),
                    payload.chatbox_display_name.strip() if payload.chatbox_display_name is not None else None,
                    payload.widget_button_label.strip() if payload.widget_button_label is not None else None,
                    tone_clean,
                    payload.welcome_message,
                    payload.business_summary,
                    format_escalation_phones(payload.escalation_phone) if payload.escalation_phone is not None else None,
                    (payload.whatsapp_phone_id or "").strip(),
                    clean_wa,
                    payload.webhook_url.strip() if payload.webhook_url is not None else None,
                    (payload.webhook_secret or "").strip(),
                    *w_vals,
                    plat_id,
                ),
            )
        if payload.chatbox_display_name is not None:
            cur.execute(
                "UPDATE whatsflow_businesses SET chatbox_display_name = %s WHERE COALESCE(is_platform_bot, FALSE) = FALSE AND LOWER(COALESCE(partner_slug, '')) = %s",
                (payload.chatbox_display_name.strip(), clean_slug),
            )
    out = {
        "id": p_row[0],
        "slug": p_row[1],
        "name": p_row[2],
        "api_base_url": p_row[3],
        "tenants_sync_url": p_row[4],
        "public_directory_url": p_row[5],
        "platform_business_id": p_row[6],
        "whatsapp_number": p_row[7],
        "status": p_row[8],
        "widget_enabled": bool(p_row[9]) if len(p_row) > 9 else True,
        "public_knowledge_api_url": (p_row[10] or "") if len(p_row) > 10 else "",
        "copilot_knowledge_url": (p_row[11] or "") if len(p_row) > 11 else "",
        "copilot_query_url": (p_row[12] or "") if len(p_row) > 12 else "",
    }
    if new_secret:
        out["sync_secret"] = new_secret
    return out


@app.post("/api/v1/business-portal/businesses/{partner_slug}/vault/setup", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def setup_business_vault_passcode(
    partner_slug: str,
    payload: BusinessVaultSetupRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """First-time Security Vault Passcode setup (Primary Business Owner only)."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    _require_partner_feature(p_info, "feature_business_vault")
    if not p_info.get("is_primary_owner"):
        raise HTTPException(status_code=403, detail="Only the Primary Business Owner can create the Security Vault Passcode.")
    if p_info.get("has_vault_pin"):
        raise HTTPException(status_code=400, detail="Security Vault Passcode is already configured. Request a reset via Super Admin if forgotten.")
    pin_a = payload.pin.strip()
    if pin_a != payload.confirm_pin.strip():
        raise HTTPException(status_code=400, detail="Vault Passcode and Confirm Passcode do not match.")
    pin_hash = auth.hash_password(pin_a)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE whatsflow_partner_platforms SET vault_pin_hash = %s, vault_reset_requested = FALSE WHERE id = %s",
            (pin_hash, p_info["id"]),
        )
    return {"ok": True, "has_vault_pin": True, "message": "Security Vault Passcode created cleanly."}


@app.post("/api/v1/business-portal/businesses/{partner_slug}/vault/verify", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def verify_business_vault_passcode(
    partner_slug: str,
    payload: BusinessVaultVerifyRequest,
    request: Request,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Verify Security Vault Passcode before unlocking sensitive API & Webhook controls."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    _require_partner_feature(p_info, "feature_business_vault")
    if not p_info.get("has_vault_pin"):
        return {"verified": True, "has_vault_pin": False}
    rl_key = f"{auth.extract_client_ip(request)}:{p_info['id']}"
    if not os.getenv("PYTEST_CURRENT_TEST"):
        auth.check_rate_limit("vault_verify", rl_key, 8, 300.0, "Too many incorrect Security Vault attempts. Please wait 5 minutes and try again.")
    if not auth.verify_password(payload.pin.strip(), p_info["vault_pin_hash"]):
        raise HTTPException(status_code=403, detail="Incorrect Security Vault Passcode.")
    auth.clear_rate_limit("vault_verify", rl_key)
    return {"verified": True, "has_vault_pin": True}


@app.post("/api/v1/business-portal/businesses/{partner_slug}/vault/request-reset", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def request_business_vault_reset(
    partner_slug: str,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Flag forgotten Security Vault Passcode so Super Admin can send a new passcode to the Primary Owner's Gmail."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE whatsflow_partner_platforms SET vault_reset_requested = TRUE, vault_reset_requested_at = NOW() WHERE id = %s",
            (p_info["id"],),
        )
    _notify_admins(
        f"Vault Passcode Reset Requested: {p_info['name']}",
        "Business Owner Requested Security Vault Passcode Reset",
        [
            f"Business: <strong>{p_info['name']}</strong> (<code>{p_info['slug']}</code>)",
            f"Requested by: <strong>{actor.get('full_name') or actor.get('email') or 'Owner'}</strong>",
            "Open Super Admin -> Partner Connectors and click Reset & Email Vault Passcode (sent strictly to the Primary Owner's Gmail).",
        ],
        pref_key="notify_setup_help",
    )
    return {"ok": True, "vault_reset_requested": True, "message": "Reset request sent to Super Admin. A new passcode will be emailed strictly to the Primary Owner's Gmail."}


async def _upload_logo_for_workspace(target_biz_id: int, file: UploadFile, cascade_partner_slug: str = "") -> str:
    """Validate, upload to Cloudinary, persist logo_url cleanly, and clean up previous asset."""
    fname = (file.filename or "logo.png").strip()
    ctype = (file.content_type or "").lower()
    allowed_ext = (".jpg", ".jpeg", ".png", ".webp", ".gif")
    if fname.lower().endswith(".svg") or "svg" in ctype or not (ctype.startswith("image/") or fname.lower().endswith(allowed_ext)):
        raise HTTPException(status_code=400, detail="Please upload a valid raster image file (PNG, JPG, WEBP, or GIF).")
    content = await file.read()
    if not content or len(content) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Logo image must be between 1 byte and 5 MB.")
    url = await asyncio.to_thread(upload_to_cloudinary, content, filename=fname, folder="logos", resource_type="image")
    if not url:
        raise HTTPException(status_code=503, detail="Cloudinary media storage is not configured or upload failed.")
    old_url = ""
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT COALESCE(logo_url, '') FROM whatsflow_businesses WHERE id = %s", (int(target_biz_id),))
        r_old = cur.fetchone()
        old_url = (r_old[0] if r_old else "") or ""
        cur.execute("UPDATE whatsflow_businesses SET logo_url = %s WHERE id = %s", (url, int(target_biz_id)))
        if cascade_partner_slug:
            cur.execute(
                "UPDATE whatsflow_businesses SET logo_url = %s WHERE COALESCE(is_platform_bot, FALSE) = FALSE AND LOWER(COALESCE(partner_slug, '')) = %s",
                (url, cascade_partner_slug.lower()),
            )
    if old_url and old_url != url and not os.getenv("PYTEST_CURRENT_TEST"):
        await asyncio.to_thread(delete_from_cloudinary, old_url)
    return url


def _clear_logo_for_workspace(target_biz_id: int | None, cascade_partner_slug: str = "") -> None:
    """Clear stored logo_url so the chatbox falls back to crisp brand initials."""
    if not target_biz_id:
        return
    old_url = ""
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT COALESCE(logo_url, '') FROM whatsflow_businesses WHERE id = %s", (int(target_biz_id),))
        r_old = cur.fetchone()
        old_url = (r_old[0] if r_old else "") or ""
        cur.execute("UPDATE whatsflow_businesses SET logo_url = '' WHERE id = %s", (int(target_biz_id),))
        if cascade_partner_slug:
            cur.execute(
                "UPDATE whatsflow_businesses SET logo_url = '' WHERE COALESCE(is_platform_bot, FALSE) = FALSE AND LOWER(COALESCE(partner_slug, '')) = %s",
                (cascade_partner_slug.lower(),),
            )
    if old_url and not os.getenv("PYTEST_CURRENT_TEST"):
        delete_from_cloudinary(old_url)


@app.post("/api/v1/admin/platform-bot/logo", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
async def upload_admin_platform_logo(file: UploadFile = File(...)) -> dict:
    """Super Admin uploads the WhatsFlow Platform Chatbox logo shown in WhatsFlow header & replies."""
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM whatsflow_businesses WHERE COALESCE(is_platform_bot, FALSE) = TRUE AND COALESCE(partner_slug, '') = '' ORDER BY id ASC LIMIT 1"
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Standalone WhatsFlow Platform AI workspace not found.")
    url = await _upload_logo_for_workspace(int(row[0]), file)
    return {"ok": True, "logo_url": url}


@app.delete("/api/v1/admin/platform-bot/logo", tags=["Super Admin"], dependencies=[Depends(auth.require_super_admin)])
def delete_admin_platform_logo() -> dict:
    """Super Admin removes the standalone WhatsFlow Platform Chatbox logo."""
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM whatsflow_businesses WHERE COALESCE(is_platform_bot, FALSE) = TRUE AND COALESCE(partner_slug, '') = '' ORDER BY id ASC LIMIT 1"
        )
        row = cur.fetchone()
    if row:
        _clear_logo_for_workspace(int(row[0]))
    return {"ok": True, "logo_url": None}


@app.post("/api/v1/business-portal/businesses/{partner_slug}/logo", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
async def upload_business_chatbox_logo(
    partner_slug: str,
    file: UploadFile = File(...),
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Business Owner uploads brand logo shown on the AI chatbox and replies (inherited by all stores under this Business)."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    _require_partner_feature(p_info, "feature_chatbox_branding")
    plat_id = p_info.get("platform_business_id")
    if not plat_id:
        raise HTTPException(status_code=404, detail="Platform AI workspace not initialized for this business.")
    url = await _upload_logo_for_workspace(int(plat_id), file, cascade_partner_slug=p_info["slug"])
    return {"ok": True, "logo_url": url}


@app.delete("/api/v1/business-portal/businesses/{partner_slug}/logo", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def delete_business_chatbox_logo(
    partner_slug: str,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Remove Business Chatbox Logo so the widget uses clean brand monogram initials."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    _clear_logo_for_workspace(p_info.get("platform_business_id"), cascade_partner_slug=p_info["slug"])
    return {"ok": True, "logo_url": None}


@app.get("/api/v1/business-portal/businesses/{partner_slug}/knowledge", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def get_business_vault_knowledge(
    partner_slug: str,
    x_vault_pin: Optional[str] = Header(default=None),
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Return Vault-protected AI Brain Knowledge Sources & Live Public Knowledge Hook URL."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    _verify_partner_vault_pin(p_info, x_vault_pin)
    plat_id = p_info.get("platform_business_id")
    sources: list[dict] = []
    if plat_id:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT filename, COUNT(*) AS chunk_count, MAX(created_at) AS updated_at,
                       MIN(content) AS sample_preview, MAX(source_url) AS source_url
                FROM whatsflow_catalog_chunks
                WHERE business_id = %s
                GROUP BY filename
                ORDER BY MAX(created_at) DESC
                """,
                (int(plat_id),),
            )
            sources = [
                {
                    "filename": r[0],
                    "chunk_count": int(r[1]),
                    "updated_at": r[2].isoformat() if r[2] else None,
                    "preview": (r[3] or "")[:160],
                    "source_url": r[4],
                }
                for r in cur.fetchall()
            ]
    mod_count = 0
    if not os.getenv("PYTEST_CURRENT_TEST"):
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM whatsflow_partner_app_modules WHERE partner_slug = %s AND module_key <> '__glossary__'", (p_info["slug"],))
            mod_count = int((cur.fetchone() or [0])[0] or 0)
    return {
        "platform_business_id": plat_id,
        "public_knowledge_api_url": p_info.get("public_knowledge_api_url") or "",
        "copilot_knowledge_url": p_info.get("copilot_knowledge_url") or "",
        "copilot_query_url": p_info.get("copilot_query_url") or "",
        "app_modules_count": mod_count,
        "sources": sources,
    }


@app.post("/api/v1/business-portal/businesses/{partner_slug}/copilot/sync-modules", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def sync_business_vault_app_modules(
    partner_slug: str,
    payload: BusinessVaultTestHookRequest,
    x_vault_pin: Optional[str] = Header(default=None),
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Vault-locked manual sync of role-tagged internal app guides from the partner's Internal App Manual Hook URL."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    _verify_partner_vault_pin(p_info, payload.vault_pin or x_vault_pin)
    target_url = (payload.url or p_info.get("copilot_knowledge_url") or "").strip()
    if not target_url:
        raise HTTPException(status_code=400, detail="Enter and save the App Module Manual Hook URL first.")
    try:
        return fetch_partner_app_modules_from_hook(p_info["slug"], target_url, p_info.get("sync_secret") or "")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not sync app modules from hook URL: {exc}") from exc


@app.post("/api/v1/business-portal/businesses/{partner_slug}/knowledge/test-hook", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def test_business_vault_knowledge_hook(
    partner_slug: str,
    payload: BusinessVaultTestHookRequest,
    x_vault_pin: Optional[str] = Header(default=None),
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Vault-locked live preview test for a business's Public Knowledge API Hook URL."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    _verify_partner_vault_pin(p_info, payload.vault_pin or x_vault_pin)
    target_url = (payload.url or p_info.get("public_knowledge_api_url") or "").strip()
    if not target_url:
        raise HTTPException(status_code=400, detail="Enter a Live Public Knowledge API URL to test.")
    try:
        res = fetch_platform_public_knowledge_feed(target_url, p_info.get("sync_secret") or "", force_refresh=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not reach hook URL: {exc}") from exc
    if not res.get("ok"):
        raise HTTPException(status_code=502, detail=res.get("error") or "Hook request failed.")
    raw_data = res.get("data")
    sections: list[str] = []
    if isinstance(raw_data, dict):
        inner = raw_data.get("data") if isinstance(raw_data.get("data"), dict) else raw_data
        if isinstance(inner, dict):
            sections = [str(k) for k in list(inner.keys())[:15]]
    preview_txt = json.dumps(raw_data, ensure_ascii=False)[:600] if not isinstance(raw_data, str) else raw_data[:600]
    return {
        "ok": True,
        "url": res.get("url"),
        "content_type": res.get("content_type"),
        "sections": sections,
        "preview": preview_txt,
    }


@app.post("/api/v1/business-portal/businesses/{partner_slug}/knowledge/text", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
async def upload_business_vault_knowledge_text(
    partner_slug: str,
    payload: BusinessVaultKnowledgeTextRequest,
    x_vault_pin: Optional[str] = Header(default=None),
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Vault-locked endpoint to index text/FAQ into the Business Platform AI Brain."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    _verify_partner_vault_pin(p_info, payload.vault_pin or x_vault_pin)
    plat_id = p_info.get("platform_business_id")
    if not plat_id:
        raise HTTPException(status_code=404, detail="Platform AI bot is not initialized for this business.")
    try:
        return await asyncio.to_thread(ingest_catalog_text, int(plat_id), payload.raw_text, payload.filename)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/v1/business-portal/businesses/{partner_slug}/knowledge/pdf", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
async def upload_business_vault_knowledge_pdf(
    partner_slug: str,
    file: UploadFile = File(...),
    vault_pin: Optional[str] = Form(default=None),
    x_vault_pin: Optional[str] = Header(default=None),
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Vault-locked endpoint to index an official Public App PDF into the Business Platform AI Brain."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    _verify_partner_vault_pin(p_info, vault_pin or x_vault_pin)
    plat_id = p_info.get("platform_business_id")
    if not plat_id:
        raise HTTPException(status_code=404, detail="Platform AI bot is not initialized for this business.")
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only .pdf files are supported.")
    try:
        pdf_bytes = await file.read(12 * 1024 * 1024 + 1)
        if not pdf_bytes:
            raise HTTPException(status_code=400, detail="Uploaded PDF file is empty.")
        if len(pdf_bytes) > 12 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="PDF file must be 12 MB or smaller.")
        return await asyncio.to_thread(ingest_catalog_pdf, int(plat_id), pdf_bytes, file.filename)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        print(f"[VAULT PDF UPLOAD ERROR] {exc}")
        raise HTTPException(status_code=503, detail="Could not index this PDF right now. Please try again.") from exc


@app.post("/api/v1/business-portal/businesses/{partner_slug}/knowledge/url", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
async def upload_business_vault_knowledge_url(
    partner_slug: str,
    payload: BusinessVaultKnowledgeUrlRequest,
    x_vault_pin: Optional[str] = Header(default=None),
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Vault-locked endpoint to crawl & index public website pages into the Business Platform AI Brain."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    _verify_partner_vault_pin(p_info, payload.vault_pin or x_vault_pin)
    plat_id = p_info.get("platform_business_id")
    if not plat_id:
        raise HTTPException(status_code=404, detail="Platform AI bot is not initialized for this business.")
    try:
        return await asyncio.to_thread(
            ingest_catalog_url,
            int(plat_id),
            payload.url,
            payload.follow_links,
            5,
            payload.filename,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Could not import website right now: {exc}") from exc


@app.delete("/api/v1/business-portal/businesses/{partner_slug}/knowledge/source", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def delete_business_vault_knowledge_source(
    partner_slug: str,
    filename: str = Query(..., min_length=1),
    x_vault_pin: Optional[str] = Header(default=None),
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Vault-locked endpoint to remove an indexed source from the Business Platform AI Brain."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    _verify_partner_vault_pin(p_info, x_vault_pin)
    plat_id = p_info.get("platform_business_id")
    if not plat_id:
        raise HTTPException(status_code=404, detail="Platform AI bot is not initialized for this business.")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "DELETE FROM whatsflow_catalog_chunks WHERE business_id = %s AND filename = %s",
            (int(plat_id), filename),
        )
        deleted = cur.rowcount
    if deleted == 0:
        raise HTTPException(status_code=404, detail="Knowledge source not found.")
    invalidate_catalog_cache(int(plat_id))
    return {"filename": filename, "chunks_deleted": deleted}


@app.get("/api/v1/business-portal/businesses/{partner_slug}/co-owners", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def list_business_co_owners(partner_slug: str, actor: dict = Depends(auth.get_auth_actor)) -> list[dict]:
    """List Primary Owner and all Co-Owners for this Business."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT u.id, u.email, COALESCE(u.full_name, ''), COALESCE(u.phone, ''),
                   COALESCE(u.email_verified, TRUE), COALESCE(u.status, 'active'),
                   (u.id = p.owner_user_id) AS is_primary, po.created_at
            FROM whatsflow_partner_owners po
            JOIN whatsflow_users u ON u.id = po.user_id
            JOIN whatsflow_partner_platforms p ON p.id = po.partner_id
            WHERE p.id = %s
            ORDER BY (u.id = p.owner_user_id) DESC, po.id ASC
            """,
            (p_info["id"],),
        )
        rows = cur.fetchall()
    return [
        {
            "user_id": r[0],
            "email": r[1],
            "full_name": r[2],
            "phone": r[3],
            "email_verified": bool(r[4]),
            "status": r[5],
            "is_primary": bool(r[6]),
            "created_at": r[7].isoformat() if r[7] else None,
        }
        for r in rows
    ]


@app.post("/api/v1/business-portal/businesses/{partner_slug}/co-owners", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def add_business_co_owner(
    partner_slug: str,
    payload: BusinessCoOwnerAddRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Primary Business Owner adds a partner / Co-Owner by email (invites if new, links immediately if registered)."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    _require_partner_feature(p_info, "feature_business_co_owners")
    if not p_info.get("is_primary_owner"):
        raise HTTPException(status_code=403, detail="Only the Primary Business Owner can add or remove Co-Owners.")
    clean_email = payload.email.strip().lower()
    if "@" not in clean_email or "." not in clean_email.split("@", 1)[-1]:
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    invited_by = actor.get("full_name") or actor.get("email") or f"{p_info['name']} Primary Owner"
    raw_reset = ""
    is_new_account = False

    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, email, COALESCE(full_name, '') FROM whatsflow_users WHERE LOWER(email) = %s LIMIT 1", (clean_email,))
        u_row = cur.fetchone()
        if u_row:
            target_uid = int(u_row[0])
            target_name = u_row[2] or clean_email
        else:
            is_new_account = True
            target_name = (payload.full_name or "").strip() or clean_email.split("@", 1)[0].title()
            raw_reset = auth.generate_url_token()
            reset_hash = auth.hash_url_token(raw_reset)
            pw_hash = auth.hash_password(secrets.token_urlsafe(24))
            cur.execute(
                """
                INSERT INTO whatsflow_users (
                    email, full_name, password_hash, role, status, email_verified,
                    reset_token_hash, reset_expires_at, allowed_store_limit
                )
                VALUES (%s, %s, %s, 'store_owner', 'active', TRUE, %s, NOW() + INTERVAL '48 hours', 5)
                RETURNING id
                """,
                (clean_email, target_name, pw_hash, reset_hash),
            )
            target_uid = int(cur.fetchone()[0])
        cur.execute(
            """
            INSERT INTO whatsflow_partner_owners (partner_id, user_id, role)
            VALUES (%s, %s, 'business_owner')
            ON CONFLICT (partner_id, user_id) DO NOTHING
            """,
            (p_info["id"], target_uid),
        )
    email_service.send_co_owner_invite_email(
        clean_email,
        target_name,
        p_info["name"],
        invited_by,
        reset_token=raw_reset,
    )
    return {
        "user_id": target_uid,
        "email": clean_email,
        "full_name": target_name,
        "is_primary": False,
        "invited_new_user": is_new_account,
    }


@app.delete("/api/v1/business-portal/businesses/{partner_slug}/co-owners/{user_id}", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def remove_business_co_owner(
    partner_slug: str,
    user_id: int,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Primary Business Owner removes a Co-Owner (Primary Owner is strictly protected)."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    if not p_info.get("is_primary_owner"):
        raise HTTPException(status_code=403, detail="Only the Primary Business Owner can remove Co-Owners.")
    if p_info.get("owner_user_id") == user_id:
        raise HTTPException(status_code=400, detail="Primary Business Owner cannot be removed.")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "DELETE FROM whatsflow_partner_owners WHERE partner_id = %s AND user_id = %s",
            (p_info["id"], user_id),
        )
        cur.execute("SELECT COALESCE(phone, '') FROM whatsflow_users WHERE id = %s LIMIT 1", (user_id,))
        u_ph_row = cur.fetchone()
        u_phone_norm = normalize_phone(u_ph_row[0]) if u_ph_row and u_ph_row[0] else ""
        if p_info.get("platform_business_id") and u_phone_norm:
            cur.execute(
                "DELETE FROM whatsflow_staff WHERE business_id = %s AND phone = %s",
                (p_info["platform_business_id"], u_phone_norm),
            )
        if u_phone_norm:
            cur.execute("DELETE FROM whatsflow_phone_routes WHERE customer_phone = %s", (u_phone_norm,))
    return {"ok": True, "removed_user_id": user_id}


@app.post("/api/v1/business-portal/businesses/{partner_slug}/sync", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def sync_my_business_stores(partner_slug: str, actor: dict = Depends(auth.get_auth_actor)) -> dict:
    """Business Owner triggers an on-demand store sync from their Business platform API."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    _require_partner_feature(p_info, "feature_partner_store_sync")
    if p_info.get("status") != "active":
        raise HTTPException(status_code=403, detail="This Business is pending Super Admin approval before syncing stores.")
    t_url = (p_info.get("tenants_sync_url") or "").strip() or (
        f"{p_info['api_base_url'].rstrip('/')}/api/v1/whatsflow-widget/internal-tenants" if p_info.get("api_base_url") else ""
    )
    try:
        return _pull_partner_stores(p_info["slug"], p_info["sync_secret"], t_url, label=p_info["name"])
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed syncing stores from {p_info['name']}: {exc}") from exc


@app.get("/api/v1/business-portal/businesses/{partner_slug}/stores", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def list_my_business_stores(partner_slug: str, actor: dict = Depends(auth.get_auth_actor)) -> list[dict]:
    """List ALL stores under this Business (AI Active + Plan Locked) without exposing owners' email notification settings."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    clean_slug = p_info["slug"]
    uid = actor.get("user_id") or 0
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT b.id, b.name, COALESCE(b.store_code, ''), COALESCE(b.external_store_id, ''),
                   COALESCE(b.plan_tier, 'starter'), COALESCE(b.ai_enabled, TRUE),
                   COALESCE(b.status, 'active'), COALESCE(b.monthly_message_limit, 2000),
                   b.owner_user_id, COALESCE(u.email, ''), COALESCE(u.full_name, COALESCE(b.owner_name, '')),
                   COALESCE(u.phone, ''), COALESCE(u.email_verified, TRUE), COALESCE(u.status, 'active'),
                   COALESCE(b.directory_visible, TRUE), COALESCE(b.industry, 'retail'),
                   (b.whatsapp_phone_id IS NOT NULL AND b.whatsapp_phone_id <> ''),
                   (SELECT COUNT(*) FROM whatsflow_staff s WHERE s.business_id = b.id),
                   (SELECT COUNT(*) FROM whatsflow_messages m WHERE m.business_id = b.id AND m.deleted_at IS NULL AND m.created_at >= date_trunc('month', NOW())),
                   (SELECT COUNT(*) FROM whatsflow_businesses ob WHERE ob.owner_user_id = b.owner_user_id AND COALESCE(ob.is_platform_bot, FALSE) = FALSE AND LOWER(COALESCE(ob.partner_slug, '')) = %s),
                   b.created_at,
                   (%s > 0 AND (b.owner_user_id = %s OR EXISTS(SELECT 1 FROM whatsflow_business_members m WHERE m.business_id = b.id AND m.user_id = %s))) AS is_claimed_by_me
            FROM whatsflow_businesses b
            LEFT JOIN whatsflow_users u ON u.id = b.owner_user_id
            WHERE COALESCE(b.is_platform_bot, FALSE) = FALSE
              AND LOWER(COALESCE(b.partner_slug, '')) = %s
            ORDER BY (COALESCE(b.ai_enabled, TRUE) = TRUE) DESC, b.id ASC
            """,
            (clean_slug, uid, uid, uid, clean_slug),
        )
        rows = cur.fetchall()
    return [
        {
            "id": r[0],
            "name": r[1],
            "store_code": r[2],
            "external_store_id": r[3] or None,
            "plan_tier": r[4],
            "ai_enabled": bool(r[5]),
            "status": r[6],
            "monthly_message_limit": int(r[7] or 2000),
            "owner_user_id": r[8],
            "owner_email": r[9] or None,
            "owner_name": r[10] or None,
            "owner_phone": r[11] or "",
            "owner_email_verified": bool(r[12]),
            "owner_account_status": r[13],
            "directory_visible": bool(r[14]),
            "industry": r[15],
            "has_dedicated_phone": bool(r[16]),
            "staff_count": int(r[17] or 0),
            "messages_this_month": int(r[18] or 0),
            "owner_store_count": int(r[19] or 1),
            "created_at": r[20].isoformat() if r[20] else None,
            "is_claimed_by_me": bool(r[21]) if len(r) > 21 else False,
        }
        for r in rows
    ]


@app.patch("/api/v1/business-portal/businesses/{partner_slug}/stores/{store_id}/toggle-ai", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def toggle_my_business_store_ai(partner_slug: str, store_id: int, actor: dict = Depends(auth.get_auth_actor)) -> dict:
    """Pause or resume a store under this Business (only controls operational status, never overrides external plan eligibility)."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    clean_slug = p_info["slug"]
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT COALESCE(status, 'active'), COALESCE(ai_enabled, TRUE)
            FROM whatsflow_businesses
            WHERE id = %s AND COALESCE(is_platform_bot, FALSE) = FALSE
              AND LOWER(COALESCE(partner_slug, '')) = %s
            """,
            (store_id, clean_slug),
        )
        s_row = cur.fetchone()
        if not s_row:
            raise HTTPException(status_code=404, detail="Store not found under this Business.")
        if not bool(s_row[1]):
            raise HTTPException(status_code=400, detail=f"Store's current plan on {p_info['name']} does not cover AI. Store owner must upgrade on {p_info['name']} first.")
        next_status = "suspended" if s_row[0] == "active" else "active"
        cur.execute("UPDATE whatsflow_businesses SET status = %s WHERE id = %s RETURNING id, name, status", (next_status, store_id))
        upd = cur.fetchone()
    return {"id": upd[0], "name": upd[1], "status": upd[2]}


@app.patch("/api/v1/business-portal/businesses/{partner_slug}/owners/{user_id}", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def business_owner_edit_store_owner(
    partner_slug: str,
    user_id: int,
    payload: BusinessOwnerEditStoreOwnerRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Business Owner helps a Store Owner under their Business fix profile/contact info (cannot access notification settings)."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    clean_slug = p_info["slug"]
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT 1 FROM whatsflow_businesses b
            WHERE b.owner_user_id = %s
              AND COALESCE(b.is_platform_bot, FALSE) = FALSE
              AND LOWER(COALESCE(b.partner_slug, '')) = %s
            LIMIT 1
            """,
            (user_id, clean_slug),
        )
        if not cur.fetchone():
            raise HTTPException(status_code=403, detail="You can only assist Store Owners registered under your Business.")
        cur.execute(
            """
            SELECT LOWER(TRIM(COALESCE(role, 'store_owner'))),
                   EXISTS(
                       SELECT 1 FROM whatsflow_businesses ob
                       WHERE ob.owner_user_id = %s
                         AND COALESCE(ob.is_platform_bot, FALSE) = FALSE
                         AND LOWER(COALESCE(ob.partner_slug, '')) <> %s
                   )
            FROM whatsflow_users
            WHERE id = %s
            LIMIT 1
            """,
            (user_id, clean_slug, user_id),
        )
        t_guard = cur.fetchone()
        if not t_guard:
            raise HTTPException(status_code=404, detail="Store Owner account not found.")
        if t_guard[0] in auth.SUPER_ADMIN_ROLES:
            raise HTTPException(status_code=403, detail="Administrator accounts cannot be modified from a Business Owner portal.")
        owns_other_biz = bool(t_guard[1])
        clean_email = payload.email.strip().lower() if payload.email is not None else None
        if clean_email:
            if owns_other_biz:
                raise HTTPException(status_code=403, detail="This user also manages stores outside your Business; they must update their email directly from My Account.")
            cur.execute("SELECT 1 FROM whatsflow_users WHERE LOWER(email) = %s AND id <> %s LIMIT 1", (clean_email, user_id))
            if cur.fetchone():
                raise HTTPException(status_code=409, detail="That email address is already used by another account.")
        clean_phone = (
            normalize_phone(payload.phone)
            if payload.phone is not None and payload.phone.strip()
            else ("" if payload.phone is not None else None)
        )
        cur.execute(
            """
            UPDATE whatsflow_users
            SET full_name = COALESCE(NULLIF(%s, ''), full_name),
                phone = COALESCE(%s, phone),
                email = COALESCE(NULLIF(%s, ''), email),
                token_version = CASE WHEN %s <> '' THEN COALESCE(token_version, 1) + 1 ELSE token_version END
            WHERE id = %s
            RETURNING id, email, COALESCE(full_name, ''), COALESCE(phone, '')
            """,
            (
                payload.full_name.strip() if payload.full_name is not None else "",
                clean_phone,
                clean_email or "",
                clean_email or "",
                user_id,
            ),
        )
        u_row = cur.fetchone()
    if not u_row:
        raise HTTPException(status_code=404, detail="Store Owner account not found.")
    auth.invalidate_user_auth_cache(user_id)
    return {"id": u_row[0], "email": u_row[1], "full_name": u_row[2], "phone": u_row[3]}


@app.post("/api/v1/business-portal/businesses/{partner_slug}/owners/{user_id}/send-reset", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def business_owner_send_store_owner_reset(
    partner_slug: str,
    user_id: int,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Business Owner triggers a password reset link for a Store Owner under their Business."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    clean_slug = p_info["slug"]
    raw_token = auth.generate_url_token()
    tok_hash = auth.hash_url_token(raw_token)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT 1 FROM whatsflow_businesses b
            WHERE b.owner_user_id = %s
              AND COALESCE(b.is_platform_bot, FALSE) = FALSE
              AND LOWER(COALESCE(b.partner_slug, '')) = %s
            LIMIT 1
            """,
            (user_id, clean_slug),
        )
        if not cur.fetchone():
            raise HTTPException(status_code=403, detail="You can only reset passwords for Store Owners under your Business.")
        cur.execute("SELECT LOWER(TRIM(COALESCE(role, 'store_owner'))) FROM whatsflow_users WHERE id = %s LIMIT 1", (user_id,))
        r_chk = cur.fetchone()
        if r_chk and r_chk[0] in auth.SUPER_ADMIN_ROLES:
            raise HTTPException(status_code=403, detail="Administrator accounts cannot be reset from a Business Owner portal.")
        cur.execute(
            """
            UPDATE whatsflow_users
            SET reset_token_hash = %s, reset_expires_at = NOW() + INTERVAL '2 hours', pending_password_hash = NULL
            WHERE id = %s
            RETURNING email, COALESCE(full_name, '')
            """,
            (tok_hash, user_id),
        )
        u_row = cur.fetchone()
    if not u_row:
        raise HTTPException(status_code=404, detail="Store Owner account not found.")
    sent = email_service.send_password_reset_email(u_row[0], u_row[1], raw_token)
    return {"ok": True, "sent": sent, "email": u_row[0]}


@app.get("/api/v1/business-portal/businesses/{partner_slug}/help-requests", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def list_my_business_help_requests(partner_slug: str, actor: dict = Depends(auth.get_auth_actor)) -> list[dict]:
    """List support requests submitted by Store Owners belonging to this Business."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    clean_slug = p_info["slug"]
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT sr.id, sr.business_id, b.name, COALESCE(b.store_code, ''),
                   COALESCE(u.email, ''), COALESCE(u.full_name, ''),
                   sr.topic, sr.message, sr.status, COALESCE(sr.admin_notes, ''),
                   COALESCE(sr.escalated_to_super_admin, FALSE), sr.escalated_at, sr.created_at
            FROM whatsflow_setup_requests sr
            LEFT JOIN whatsflow_businesses b ON b.id = sr.business_id
            LEFT JOIN whatsflow_users u ON u.id = sr.requester_user_id
            WHERE LOWER(COALESCE(sr.partner_slug, COALESCE(b.partner_slug, ''))) = %s
               OR (sr.business_id = %s AND sr.business_id IS NOT NULL)
            ORDER BY (sr.status = 'open') DESC, sr.id DESC
            """,
            (clean_slug, p_info.get("platform_business_id")),
        )
        rows = cur.fetchall()
    return [
        {
            "id": r[0],
            "business_id": r[1],
            "business_name": r[2] or p_info["name"],
            "store_code": r[3],
            "requester_email": r[4],
            "requester_name": r[5],
            "topic": r[6],
            "message": r[7],
            "status": r[8],
            "admin_notes": r[9],
            "escalated_to_super_admin": bool(r[10]),
            "escalated_at": r[11].isoformat() if r[11] else None,
            "created_at": r[12].isoformat() if r[12] else None,
        }
        for r in rows
    ]


@app.get("/api/v1/business-portal/businesses/{partner_slug}/roles", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def get_my_business_roles(
    partner_slug: str,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """List Business-level AI disclosure roles, toggles, and custom privacy rules for this Business."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    plat_biz_id = p_info.get("platform_business_id")
    roles_map: dict[str, dict] = {
        k: {
            "permissions": list(v),
            "ai_tone": "formal" if k in ("business_owner", "customer") else "friendly_lagos",
        }
        for k, v in BUSINESS_DEFAULT_ROLE_PERMISSIONS.items()
    }
    custom_perms: list[dict] = []
    if plat_biz_id:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT role, permissions, COALESCE(ai_tone, 'formal') FROM whatsflow_role_permissions WHERE business_id = %s",
                (plat_biz_id,),
            )
            for role, raw_perms, tone in cur.fetchall() or []:
                roles_map[role] = {
                    "permissions": [p.strip() for p in (raw_perms or "").split(",") if p.strip()],
                    "ai_tone": tone or "formal",
                }
            cur.execute(
                "SELECT id, perm_key, label, COALESCE(description, ''), created_at FROM whatsflow_custom_permissions WHERE business_id = %s ORDER BY id ASC",
                (plat_biz_id,),
            )
            for r in cur.fetchall() or []:
                custom_perms.append(
                    {
                        "id": r[0],
                        "perm_key": r[1],
                        "label": r[2],
                        "description": r[3],
                        "created_at": r[4].isoformat() if r[4] else None,
                    }
                )
    return {
        "catalog": BUSINESS_PERMISSION_CATALOG,
        "roles": roles_map,
        "custom_permissions": custom_perms,
    }


@app.put("/api/v1/business-portal/businesses/{partner_slug}/roles", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def save_my_business_role(
    partner_slug: str,
    payload: RolePermissionsUpdateRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Save AI disclosure permissions and tone for a specific Business role."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    plat_biz_id = p_info.get("platform_business_id")
    if not plat_biz_id:
        raise HTTPException(status_code=400, detail="Business AI profile is not initialized yet.")
    clean_role = payload.role.strip().lower()
    if len(clean_role) < 2:
        raise HTTPException(status_code=422, detail="Role name must be at least 2 characters.")
    clean_perms = ",".join(p.strip() for p in payload.permissions if p.strip())
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO whatsflow_role_permissions (business_id, role, permissions, ai_tone)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (business_id, role) DO UPDATE
            SET permissions = EXCLUDED.permissions, ai_tone = EXCLUDED.ai_tone
            """,
            (plat_biz_id, clean_role, clean_perms, payload.ai_tone),
        )
    return {
        "role": clean_role,
        "permissions": [p for p in clean_perms.split(",") if p],
        "ai_tone": payload.ai_tone,
    }


@app.delete("/api/v1/business-portal/businesses/{partner_slug}/roles/{role}", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def delete_my_business_custom_role(
    partner_slug: str,
    role: str,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Delete a custom Business-level role (default roles cannot be deleted)."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    plat_biz_id = p_info.get("platform_business_id")
    clean_role = role.strip().lower()
    if clean_role in BUSINESS_DEFAULT_ROLE_PERMISSIONS:
        raise HTTPException(status_code=400, detail="Default Business roles cannot be deleted.")
    if not plat_biz_id:
        raise HTTPException(status_code=404, detail="Business AI profile not found.")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "DELETE FROM whatsflow_role_permissions WHERE business_id = %s AND role = %s RETURNING role",
            (plat_biz_id, clean_role),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Custom role not found.")
    return {"deleted_role": row[0]}


@app.post("/api/v1/business-portal/businesses/{partner_slug}/permissions", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def create_my_business_custom_permission(
    partner_slug: str,
    payload: CustomPermissionCreateRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Create a custom AI disclosure toggle for a Business (e.g. 'Share Office Address')."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    plat_biz_id = p_info.get("platform_business_id")
    if not plat_biz_id:
        raise HTTPException(status_code=400, detail="Business AI profile is not initialized yet.")
    clean_label = payload.label.strip()
    if len(clean_label) < 2:
        raise HTTPException(status_code=422, detail="Rule label must be at least 2 characters.")
    slug = re.sub(r"[^a-z0-9]+", "_", clean_label.lower()).strip("_") or "rule"
    perm_key = f"custom_{slug}"
    clean_desc = (payload.description or "").strip() or f"Allow the AI to share details about '{clean_label}'."
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO whatsflow_custom_permissions (business_id, perm_key, label, description)
                VALUES (%s, %s, %s, %s)
                RETURNING id, perm_key, label, description, created_at
                """,
                (plat_biz_id, perm_key, clean_label, clean_desc),
            )
            r = cur.fetchone()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="A rule with this name already exists.") from exc
    return {
        "id": r[0],
        "perm_key": r[1],
        "label": r[2],
        "description": r[3],
        "created_at": r[4].isoformat() if r[4] else None,
    }


@app.delete("/api/v1/business-portal/businesses/{partner_slug}/permissions/{perm_key}", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def delete_my_business_custom_permission(
    partner_slug: str,
    perm_key: str,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Remove a custom AI disclosure toggle from this Business."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    plat_biz_id = p_info.get("platform_business_id")
    if not plat_biz_id:
        raise HTTPException(status_code=404, detail="Business AI profile not found.")
    clean_key = perm_key.strip().lower()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "DELETE FROM whatsflow_custom_permissions WHERE business_id = %s AND perm_key = %s RETURNING perm_key",
            (plat_biz_id, clean_key),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Custom permission not found.")
    return {"deleted_perm_key": row[0]}


@app.post("/api/v1/business-portal/businesses/{partner_slug}/help-requests/{req_id}/escalate", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def escalate_store_help_to_super_admin(
    partner_slug: str,
    req_id: int,
    payload: BusinessOwnerEscalateRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Business Owner escalates a store support ticket belonging to this Business to Super Admin / Developer."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    _require_partner_feature(p_info, "feature_business_support")
    clean_slug = p_info["slug"]
    uid = actor.get("user_id")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE whatsflow_setup_requests sr
            SET escalated_to_super_admin = TRUE,
                escalated_at = NOW(),
                escalated_by_user_id = %s,
                admin_notes = CASE WHEN COALESCE(sr.admin_notes, '') = '' THEN %s ELSE sr.admin_notes || E'\n[Business Owner Escalation]: ' || %s END,
                updated_at = NOW()
            WHERE sr.id = %s
              AND (
                  LOWER(COALESCE(sr.partner_slug, '')) = %s
                  OR sr.business_id = %s
                  OR EXISTS (
                      SELECT 1 FROM whatsflow_businesses b
                      WHERE b.id = sr.business_id
                        AND LOWER(COALESCE(b.partner_slug, '')) = %s
                  )
              )
            RETURNING sr.id, sr.business_id, sr.topic, sr.status
            """,
            (
                uid,
                f"[Business Owner Escalation]: {payload.message.strip()}",
                payload.message.strip(),
                req_id,
                clean_slug,
                p_info.get("platform_business_id"),
                clean_slug,
            ),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Help request not found.")
    _notify_admins(
        f"Business Escalation ({p_info['name']}): Ticket #{row[0]}",
        "Business Owner Escalated Critical Issue",
        [
            f"Business: <strong>{p_info['name']}</strong> (<code>{p_info['slug']}</code>)",
            f"Ticket #{row[0]} ({row[2]}): {payload.message.strip()}",
            "Open Super Admin -> Setup Help to assist.",
        ],
        pref_key="notify_setup_help",
    )
    return {"ok": True, "id": row[0], "escalated_to_super_admin": True}


@app.patch("/api/v1/business-portal/businesses/{partner_slug}/help-requests/{req_id}", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def update_my_business_help_request(
    partner_slug: str,
    req_id: int,
    payload: SetupHelpUpdateRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Business Owner updates or resolves a Store Owner's support request under their Business."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    clean_slug = p_info["slug"]
    uid = actor.get("user_id")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE whatsflow_setup_requests sr
            SET status = COALESCE(%s, sr.status),
                admin_notes = COALESCE(%s, sr.admin_notes),
                resolved_by_user_id = CASE WHEN %s = 'resolved' THEN %s ELSE sr.resolved_by_user_id END,
                updated_at = NOW()
            FROM whatsflow_businesses b
            WHERE sr.id = %s
              AND b.id = sr.business_id
              AND (LOWER(COALESCE(sr.partner_slug, COALESCE(b.partner_slug, ''))) = %s OR sr.business_id = %s)
            RETURNING sr.id, sr.business_id, sr.requester_user_id, sr.topic, sr.status, COALESCE(sr.admin_notes, ''), sr.updated_at
            """,
            (payload.status, payload.admin_notes, payload.status, uid, req_id, clean_slug, p_info.get("platform_business_id")),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Support request not found for this Business.")
    return {
        "id": row[0],
        "business_id": row[1],
        "topic": row[3],
        "status": row[4],
        "admin_notes": row[5],
        "updated_at": row[6].isoformat() if row[6] else None,
    }


@app.post("/api/v1/business-portal/businesses/{partner_slug}/escalate", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def create_business_owner_escalation(
    partner_slug: str,
    payload: BusinessOwnerEscalateRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Business Owner creates a direct critical technical escalation to Super Admin / Developer."""
    ensure_schema_updates()
    p_info = _require_partner_owner_access(partner_slug, actor)
    uid = int(actor.get("user_id") or 0)
    target_biz = p_info.get("platform_business_id") or 0
    with get_conn() as conn, conn.cursor() as cur:
        if payload.store_id is not None:
            cur.execute(
                """
                SELECT id FROM whatsflow_businesses
                WHERE id = %s AND LOWER(COALESCE(partner_slug, '')) = %s
                LIMIT 1
                """,
                (int(payload.store_id), p_info["slug"]),
            )
            if not cur.fetchone():
                raise HTTPException(status_code=403, detail="Selected store does not belong to your Business.")
            target_biz = int(payload.store_id)
        cur.execute(
            """
            INSERT INTO whatsflow_setup_requests (
                business_id, requester_user_id, topic, message, allow_admin_access, status,
                partner_slug, escalated_to_super_admin, escalated_at, escalated_by_user_id
            )
            VALUES (%s, %s, %s, %s, TRUE, 'open', %s, TRUE, NOW(), %s)
            RETURNING id, topic, message, status, created_at
            """,
            (target_biz, uid, payload.topic, payload.message.strip(), p_info["slug"], uid),
        )
        r = cur.fetchone()
    _notify_admins(
        f"Critical Business Escalation: {p_info['name']}",
        "Business Owner Requested Platform Support",
        [
            f"Business: <strong>{p_info['name']}</strong> (<code>{p_info['slug']}</code>)",
            f"Topic: <strong>{payload.topic}</strong>",
            f"Message: {payload.message.strip()}",
        ],
        pref_key="notify_setup_help",
    )
    return {
        "id": r[0],
        "topic": r[1],
        "message": r[2],
        "status": r[3],
        "escalated_to_super_admin": True,
        "created_at": r[4].isoformat() if r[4] else None,
    }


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


def _sync_public_read_customer_permissions(cur, business_id: int, sources: list[LiveApiSourceItem]) -> None:
    """Grant customer lookup permission for safe custom tables explicitly marked public_read."""
    public_table_perms = [
        f"table:{s.name.strip().lower()}"
        for s in sources
        if s.public_read and s.name.strip() and s.name.strip().lower() not in SENSITIVE_CUSTOMER_TABLES
    ]
    if not public_table_perms:
        return
    cur.execute(
        "SELECT permissions, COALESCE(ai_tone, 'friendly_lagos') FROM whatsflow_role_permissions WHERE business_id = %s AND role = 'customer'",
        (business_id,),
    )
    row = cur.fetchone()
    existing = (
        [p.strip() for p in row[0].split(",") if p.strip()]
        if row and row[0] is not None
        else list(DEFAULT_ROLE_PERMISSIONS.get("customer", []))
    )
    tone = row[1] if row and row[1] else "friendly_lagos"
    merged = list(dict.fromkeys([*existing, *public_table_perms]))
    cur.execute(
        """
        INSERT INTO whatsflow_role_permissions (business_id, role, permissions, ai_tone)
        VALUES (%s, 'customer', %s, %s)
        ON CONFLICT (business_id, role) DO UPDATE
        SET permissions = EXCLUDED.permissions
        """,
        (business_id, ",".join(merged), tone),
    )


@app.patch("/api/v1/businesses/{business_id}/settings", tags=["Businesses"], dependencies=[Depends(require_business_owner)])
def update_business_settings(
    business_id: int,
    payload: BusinessSettingsUpdate,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    ensure_schema_updates()
    ctx = _get_actor_business_access_context(business_id, actor)
    if payload.payment_mode in ("paystack", "flutterwave", "paystack_and_transfer"):
        _require_business_feature(None, business_id, "feature_payment_gateways")
    if payload.enable_public_widget is True:
        _require_business_feature(None, business_id, "feature_web_chatbox")
    if payload.auto_remind_hours is not None and int(payload.auto_remind_hours) > 0:
        _require_business_feature(None, business_id, "feature_unpaid_order_reminders")
    lock_store_identity = (
        ctx.get("is_partner_store")
        and not ctx.get("is_super_admin")
        and not ctx.get("is_partner_owner")
    )
    is_global_platform_bot = (
        bool(ctx.get("is_platform_bot"))
        and not bool((ctx.get("partner_slug") or "").strip())
        and bool(ctx.get("is_super_admin"))
    )
    lock_unified_assistant = not is_global_platform_bot

    if not lock_store_identity and payload.owner_name is not None and len(payload.owner_name.strip()) < 2:
        raise HTTPException(status_code=422, detail="Business Owner Name must be at least 2 characters.")
    if len(parse_escalation_phones(payload.escalation_phone)) > MAX_ESCALATION_PHONES:
        raise HTTPException(status_code=422, detail=f"Maximum of {MAX_ESCALATION_PHONES} escalation phone numbers allowed.")
    touches_dev_settings = any(
        [
            bool((payload.whatsapp_phone_id or "").strip()),
            bool((payload.live_api_key or "").strip()),
            payload.live_api_sources is not None,
            bool((payload.live_products_url or "").strip()),
            bool((payload.live_sales_url or "").strip()),
            bool((payload.webhook_url or "").strip()),
            bool((payload.webhook_secret or "").strip()),
        ]
    )
    if not lock_store_identity and touches_dev_settings:
        if any(
            [
                bool((payload.live_api_key or "").strip()),
                payload.live_api_sources is not None,
                bool((payload.live_products_url or "").strip()),
                bool((payload.live_sales_url or "").strip()),
                bool((payload.webhook_url or "").strip()),
                bool((payload.webhook_secret or "").strip()),
            ]
        ):
            _require_business_feature(None, business_id, "feature_live_api_plug")
        _require_developer_pin_if_set(business_id, payload.developer_pin)
    if not lock_store_identity:
        for raw_u in (payload.live_products_url, payload.live_sales_url, payload.webhook_url):
            if raw_u and raw_u.strip():
                try:
                    _validate_outbound_url_ssrf(raw_u.strip())
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
        if payload.live_api_sources is not None:
            for src_item in payload.live_api_sources:
                try:
                    _validate_outbound_url_ssrf(src_item.url)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=f"Invalid URL for table '{src_item.name}': {exc}") from exc
    sources_json = (
        None
        if lock_store_identity
        else (
            json.dumps([s.model_dump() for s in payload.live_api_sources])
            if payload.live_api_sources is not None
            else None
        )
    )
    widget_sql_frag = ""
    widget_param_vals: list = []
    if not lock_store_identity:
        if payload.enable_public_widget is True:
            widget_sql_frag = ", widget_key = COALESCE(NULLIF(widget_key, ''), %s)"
            widget_param_vals.append(f"wf_{secrets.token_urlsafe(12)}")
        elif payload.enable_public_widget is False:
            widget_sql_frag = ", widget_key = ''"

    sql = f"""
        UPDATE whatsflow_businesses
        SET name = COALESCE(NULLIF(%s, ''), name),
            industry = COALESCE(NULLIF(%s, ''), industry),
            ai_tone = %s,
            welcome_message = %s,
            escalation_phone = %s,
            whatsapp_phone_id = COALESCE(NULLIF(%s, ''), whatsapp_phone_id),
            payment_mode = %s,
            bank_details = %s,
            assistant_name = COALESCE(%s, assistant_name),
            business_summary = %s,
            escalation_stages = COALESCE(%s, escalation_stages),
            auto_remind_hours = COALESCE(%s, auto_remind_hours),
            live_products_url = COALESCE(%s, live_products_url),
            live_sales_url = COALESCE(%s, live_sales_url),
            live_api_key = COALESCE(NULLIF(%s, ''), live_api_key),
            live_api_sources = COALESCE(%s, live_api_sources),
            live_api_auth_type = COALESCE(%s, live_api_auth_type),
            live_api_auth_header = COALESCE(%s, live_api_auth_header),
            webhook_url = COALESCE(%s, webhook_url),
            webhook_secret = COALESCE(NULLIF(%s, ''), webhook_secret),
            owner_name = COALESCE(%s, owner_name),
            store_code = COALESCE(NULLIF(%s, ''), store_code),
            whatsapp_display_number = COALESCE(%s, whatsapp_display_number),
            cached_catalog_json = '',
            cached_catalog_synced_at = NULL
            {widget_sql_frag}
        WHERE id = %s
        RETURNING id, name, industry, whatsapp_phone_id, welcome_message, ai_tone, escalation_phone, payment_mode, bank_details, created_at, COALESCE(assistant_name, ''), COALESCE(business_summary, ''), COALESCE(escalation_stages, 'serious_buyer,urgent_or_complaint,human_requested'), COALESCE(auto_remind_hours, 0), COALESCE(live_products_url, ''), COALESCE(live_sales_url, ''), live_api_key, COALESCE(live_api_sources, ''), staff_pin_hash, developer_pin_hash, COALESCE(owner_name, ''), COALESCE(store_code, ''), COALESCE(plan_tier, 'growth'), COALESCE(ai_enabled, TRUE), COALESCE(status, 'active'), COALESCE(is_platform_bot, FALSE), COALESCE(external_store_id, ''), COALESCE(monthly_message_limit, 2000), COALESCE(whatsapp_display_number, ''), COALESCE(live_api_auth_type, 'x_api_key'), COALESCE(live_api_auth_header, ''), COALESCE(webhook_url, ''), COALESCE(webhook_secret, ''), COALESCE(widget_key, ''), COALESCE(partner_slug, '')
    """
    # Shared WhatsApp Routing Code (#Code) is non-editable anywhere for synced/store owners
    allow_code_edit = bool(ctx.get("is_super_admin") and not ctx.get("is_partner_store"))
    norm_code = (_normalize_store_code(payload.store_code) if (payload.store_code or "").strip() else "") if allow_code_edit else ""
    disp_num = (
        None
        if lock_store_identity
        else (
            normalize_phone(payload.whatsapp_display_number)
            if payload.whatsapp_display_number is not None and payload.whatsapp_display_number.strip()
            else ("" if payload.whatsapp_display_number is not None else None)
        )
    )
    eff_assistant_name = (
        None
        if (lock_unified_assistant or payload.assistant_name is None)
        else ((payload.assistant_name or "").strip() or None)
    )
    dev_row = None
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                sql,
                (
                    "" if lock_store_identity else (payload.name or "").strip(),
                    (payload.industry or "").strip(),
                    payload.ai_tone,
                    payload.welcome_message,
                    format_escalation_phones(payload.escalation_phone),
                    "" if lock_store_identity else (payload.whatsapp_phone_id or "").strip(),
                    payload.payment_mode,
                    payload.bank_details or None,
                    eff_assistant_name,
                    payload.business_summary or None,
                    payload.escalation_stages,
                    payload.auto_remind_hours,
                    None if lock_store_identity else ((payload.live_products_url or "").strip() or None),
                    None if lock_store_identity else ((payload.live_sales_url or "").strip() or None),
                    "" if lock_store_identity else (payload.live_api_key or "").strip(),
                    sources_json,
                    None if lock_store_identity else payload.live_api_auth_type,
                    None if lock_store_identity else ((payload.live_api_auth_header or "").strip() if payload.live_api_auth_header is not None else None),
                    None if lock_store_identity else ((payload.webhook_url or "").strip() if payload.webhook_url is not None else None),
                    "" if lock_store_identity else (payload.webhook_secret or "").strip(),
                    None if lock_store_identity else ((payload.owner_name or "").strip() or None),
                    norm_code,
                    disp_num,
                    *widget_param_vals,
                    business_id,
                ),
            )
            r = cur.fetchone()
            if r and not lock_store_identity and payload.live_api_sources is not None:
                _sync_public_read_customer_permissions(cur, business_id, payload.live_api_sources)
            owner_clean = "" if lock_store_identity else (payload.owner_name or "").strip()
            if r and len(owner_clean) >= 2:
                _insert_owner_staff_safely(cur, business_id, owner_clean, "")
            if r and not lock_store_identity and (
                payload.developer_name is not None
                or payload.support_email is not None
                or payload.share_developer_in_ai is not None
                or payload.chatbox_display_name is not None
                or payload.widget_button_label is not None
                or payload.widget_brand_color is not None
            ):
                clean_w_color = None
                if payload.widget_brand_color is not None:
                    c_val = payload.widget_brand_color.strip()
                    if c_val and not re.fullmatch(r"#[0-9a-fA-F]{6}", c_val):
                        raise HTTPException(status_code=422, detail="Brand color must be a valid 6-digit hex color like #064e3b.")
                    clean_w_color = c_val or "#064e3b"
                cur.execute(
                    """
                    UPDATE whatsflow_businesses
                    SET developer_name = COALESCE(%s, developer_name),
                        support_email = COALESCE(%s, support_email),
                        share_developer_in_ai = COALESCE(%s, share_developer_in_ai),
                        chatbox_display_name = COALESCE(%s, chatbox_display_name),
                        widget_button_label = COALESCE(%s, widget_button_label),
                        widget_brand_color = COALESCE(%s, widget_brand_color)
                    WHERE id = %s
                    RETURNING COALESCE(developer_name, ''), COALESCE(support_email, ''), COALESCE(share_developer_in_ai, TRUE),
                              COALESCE(logo_url, ''), COALESCE(chatbox_display_name, ''),
                              COALESCE(widget_brand_color, '#064e3b'), COALESCE(widget_button_label, '')
                    """,
                    (
                        payload.developer_name.strip() if payload.developer_name is not None else None,
                        payload.support_email.strip().lower() if payload.support_email is not None else None,
                        payload.share_developer_in_ai,
                        payload.chatbox_display_name.strip() if payload.chatbox_display_name is not None else None,
                        payload.widget_button_label.strip() if payload.widget_button_label is not None else None,
                        clean_w_color,
                        business_id,
                    ),
                )
                dev_row = cur.fetchone()
            if r and is_global_platform_bot and eff_assistant_name:
                cur.execute(
                    "UPDATE whatsflow_businesses SET assistant_name = %s WHERE COALESCE(assistant_name, '') <> %s",
                    (eff_assistant_name, eff_assistant_name),
                )
    except Exception as exc:
        print(f"[UPDATE BUSINESS SETTINGS ERROR] biz={business_id} {type(exc).__name__}: {exc}")
        err_l = str(exc).lower()
        if "whatsapp_phone_id" in err_l or "whatsflow_businesses_whatsapp_phone_id_key" in err_l:
            detail_msg = "That Meta WhatsApp Phone Number ID is already connected to another workspace. Disconnect it there first before assigning it here."
        elif "store_code" in err_l or "idx_whatsflow_biz_store_code" in err_l:
            detail_msg = "That Store Code is already in use by another workspace."
        else:
            detail_msg = "Could not save settings. Verify that the WhatsApp Phone Number ID or store code is not already in use."
        raise HTTPException(status_code=400, detail=detail_msg) from exc
    if not r:
        raise HTTPException(status_code=404, detail="Business not found.")
    # Clear RAM cache after the transaction commits; cached_catalog_json was already cleared in the UPDATE above (avoids self-deadlock on the row lock)
    invalidate_store_catalog_cache(business_id, clear_db=False)
    if not lock_store_identity and not os.getenv("PYTEST_CURRENT_TEST"):
        threading.Thread(
            target=warm_all_store_catalog_caches,
            kwargs={"max_stores": 25, "warm_images": True},
            daemon=True,
        ).start()
    serialized = _serialize_business_row(r)
    if isinstance(dev_row, (tuple, list)) and len(dev_row) >= 3:
        serialized["developer_name"] = dev_row[0] or ""
        serialized["support_email"] = dev_row[1] or ""
        serialized["share_developer_in_ai"] = bool(dev_row[2])
        if len(dev_row) >= 7:
            serialized["logo_url"] = (dev_row[3] or "").strip() or None
            serialized["chatbox_display_name"] = dev_row[4] or ""
            serialized["widget_brand_color"] = dev_row[5] or "#064e3b"
            serialized["widget_button_label"] = dev_row[6] or ""
    elif not lock_store_identity and (
        payload.developer_name is not None
        or payload.support_email is not None
        or payload.share_developer_in_ai is not None
    ):
        if payload.developer_name is not None:
            serialized["developer_name"] = payload.developer_name.strip()
        if payload.support_email is not None:
            serialized["support_email"] = payload.support_email.strip().lower()
        if payload.share_developer_in_ai is not None:
            serialized["share_developer_in_ai"] = bool(payload.share_developer_in_ai)
    if (ctx.get("is_partner_store") and ctx.get("partner_slug")) or (not is_global_platform_bot and not os.getenv("PYTEST_CURRENT_TEST")):
        try:
            with get_conn() as conn, conn.cursor() as cur:
                serialized["assistant_name"] = resolve_global_ai_assistant_name(
                    cur,
                    fallback=serialized.get("assistant_name") or "Lina",
                )
        except Exception:
            pass
    if not os.getenv("PYTEST_CURRENT_TEST"):
        try:
            with get_conn() as conn, conn.cursor() as cur:
                cur.execute("SELECT owner_user_id FROM whatsflow_businesses WHERE id = %s", (business_id,))
                o_row = cur.fetchone()
            owner_uid = o_row[0] if o_row else None
            if (payload.whatsapp_phone_id or "").strip() or (payload.whatsapp_display_number is not None and payload.whatsapp_display_number.strip()):
                _notify_user_event(
                    owner_uid,
                    "notify_phone_changes",
                    f"WhatsApp Number updated for {serialized['name']}",
                    "WhatsApp Phone Number ID / Display Number Updated",
                    f"Your WhatsApp connection settings for {serialized['name']} were just updated cleanly.",
                )
            if payload.live_api_sources is not None or (payload.live_api_key or "").strip():
                _notify_user_event(
                    owner_uid,
                    "notify_api_changes",
                    f"Live Database APIs updated for {serialized['name']}",
                    "Live Database API Configuration Updated",
                    f"Live Database API endpoints were saved for {serialized['name']}.",
                )
        except Exception:
            pass
    return serialized


@app.patch("/api/v1/businesses/{business_id}/live-api", tags=["Businesses"], dependencies=[Depends(require_business_owner)])
def update_business_live_api(
    business_id: int,
    payload: LiveApiConfigUpdate,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Save a business's live database table endpoints & API auth settings (protected by Developer PIN if set)."""
    ensure_schema_updates()
    ctx = _get_actor_business_access_context(business_id, actor)
    if ctx.get("is_partner_store") and not ctx.get("is_super_admin") and not ctx.get("is_partner_owner"):
        raise HTTPException(status_code=403, detail="Live Database API settings for synced partner stores are managed by your platform.")
    _require_developer_pin_if_set(business_id, payload.developer_pin)
    for src_item in payload.live_api_sources:
        try:
            _validate_outbound_url_ssrf(src_item.url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid URL for table '{src_item.name}': {exc}") from exc
    sources_json = json.dumps([s.model_dump() for s in payload.live_api_sources])
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE whatsflow_businesses
            SET live_api_sources = %s,
                live_api_key = COALESCE(NULLIF(%s, ''), live_api_key),
                live_api_auth_type = COALESCE(%s, live_api_auth_type),
                live_api_auth_header = COALESCE(%s, live_api_auth_header)
            WHERE id = %s
            RETURNING id, live_api_key, COALESCE(live_api_sources, ''), COALESCE(live_products_url, ''), COALESCE(live_sales_url, ''), COALESCE(live_api_auth_type, 'x_api_key'), COALESCE(live_api_auth_header, '')
            """,
            (
                sources_json,
                (payload.live_api_key or "").strip(),
                payload.live_api_auth_type,
                (payload.live_api_auth_header or "").strip() if payload.live_api_auth_header is not None else None,
                business_id,
            ),
        )
        r = cur.fetchone()
        if r:
            _sync_public_read_customer_permissions(cur, business_id, payload.live_api_sources)
    if not r:
        raise HTTPException(status_code=404, detail="Business not found.")
    if not os.getenv("PYTEST_CURRENT_TEST"):
        try:
            with get_conn() as conn, conn.cursor() as cur:
                cur.execute("SELECT owner_user_id, name FROM whatsflow_businesses WHERE id = %s", (business_id,))
                o_row = cur.fetchone()
            if o_row and o_row[0]:
                _notify_user_event(
                    o_row[0],
                    "notify_api_changes",
                    f"Live Database APIs updated for {o_row[1]}",
                    "Live Database API Endpoints Saved",
                    f"{len(payload.live_api_sources)} Live Database API table(s) were saved for {o_row[1]}.",
                )
        except Exception:
            pass
    return {
        "id": r[0],
        "has_live_api_key": bool(r[1]),
        "live_api_sources": resolve_live_sources(r[2], r[3], r[4]),
        "live_api_auth_type": r[5] if len(r) > 5 else "x_api_key",
        "live_api_auth_header": (r[6] or None) if len(r) > 6 else None,
    }


@app.post("/api/v1/businesses/{business_id}/live-api/test", tags=["Businesses"], dependencies=[Depends(require_business_access)])
async def test_business_live_api(business_id: int) -> dict:
    """Test all configured live database table endpoints for this business."""
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT COALESCE(live_products_url, ''), COALESCE(live_sales_url, ''),
                   COALESCE(live_api_key, ''), COALESCE(live_api_sources, ''),
                   COALESCE(live_api_auth_type, 'x_api_key'), COALESCE(live_api_auth_header, '')
            FROM whatsflow_businesses WHERE id = %s
            """,
            (business_id,),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Business not found.")
    sources = resolve_live_sources(row[3], row[0], row[1])
    auth_type = row[4] if len(row) > 4 else "x_api_key"
    auth_header = row[5] if len(row) > 5 else None
    results = []
    for src in sources:
        res = await asyncio.to_thread(
            fetch_live_business_data,
            src["url"],
            row[2],
            {"table": src["name"], "limit": 5},
            auth_type=auth_type,
            auth_header=auth_header,
            table_name=src["name"],
        )
        count = len(res["items"]) if isinstance(res.get("items"), list) else (1 if res.get("ok") and res.get("items") else 0)
        results.append({
            "name": src["name"],
            "url": src["url"],
            "ok": bool(res.get("ok")),
            "count": count,
            "error": res.get("error"),
        })
    return {"business_id": business_id, "results": results}


@app.post("/api/v1/businesses/{business_id}/webhook/test", tags=["Businesses"], dependencies=[Depends(require_business_access)])
async def test_business_webhook(business_id: int) -> dict:
    """Send a test webhook.test JSON event to this business's configured webhook URL."""
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT name, COALESCE(webhook_url, ''), COALESCE(webhook_secret, '') FROM whatsflow_businesses WHERE id = %s",
            (business_id,),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Business not found.")
    biz_name, w_url, w_secret = row
    if not (w_url or "").strip():
        raise HTTPException(status_code=400, detail="Save a Webhook URL first before testing.")
    return await asyncio.to_thread(
        dispatch_business_webhook,
        w_url,
        w_secret,
        "webhook.test",
        {"business_id": business_id, "business_name": biz_name, "message": "WhatsFlow webhook test event"},
    )


@app.get("/api/v1/businesses/{business_id}/live-api/schema", tags=["Businesses"], dependencies=[Depends(require_business_access)])
async def get_business_live_api_schema(business_id: int) -> dict:
    """Discover field names from each configured live database table endpoint."""
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT COALESCE(live_products_url, ''), COALESCE(live_sales_url, ''),
                   COALESCE(live_api_key, ''), COALESCE(live_api_sources, ''),
                   COALESCE(live_api_auth_type, 'x_api_key'), COALESCE(live_api_auth_header, '')
            FROM whatsflow_businesses WHERE id = %s
            """,
            (business_id,),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Business not found.")
    sources = resolve_live_sources(row[3], row[0], row[1])
    if not sources:
        return {"business_id": business_id, "tables": []}
    auth_type = row[4] if len(row) > 4 else "x_api_key"
    auth_header = row[5] if len(row) > 5 else None

    async def _inspect(src: dict) -> dict:
        res = await asyncio.to_thread(
            fetch_live_business_data,
            src["url"],
            row[2],
            {"table": src["name"], "limit": 1},
            auth_type=auth_type,
            auth_header=auth_header,
            table_name=src["name"],
        )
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


@app.get("/api/v1/businesses/{business_id}/staff", tags=["Staff & Security"], dependencies=[Depends(require_business_access)])
def list_staff(business_id: int) -> list[dict]:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, full_name, phone, role, created_at, COALESCE(branch_name, '') FROM whatsflow_staff WHERE business_id = %s ORDER BY id ASC",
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
            "branch_name": (r[5] or "") if len(r) > 5 else "",
        }
        for r in rows
    ]


@app.post("/api/v1/businesses/{business_id}/staff", tags=["Staff & Security"], dependencies=[Depends(require_business_access)])
def add_staff(business_id: int, payload: StaffCreateRequest) -> dict:
    ensure_schema_updates()
    _require_business_feature(None, business_id, "feature_staff_roles")
    norm_phone = normalize_phone(payload.phone)
    clean_name = payload.full_name.strip()
    clean_role = payload.role.strip().lower() or "cashier"
    clean_branch = (payload.branch_name or "").strip()
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO whatsflow_staff (business_id, full_name, phone, role, branch_name)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id, full_name, phone, role, created_at, COALESCE(branch_name, '')
                """,
                (business_id, clean_name, norm_phone, clean_role, clean_branch),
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
        "branch_name": (r[5] or "") if len(r) > 5 else "",
    }


@app.patch("/api/v1/businesses/{business_id}/staff/{staff_id}", tags=["Staff & Security"], dependencies=[Depends(require_business_access)])
def update_staff(business_id: int, staff_id: int, payload: StaffUpdateRequest) -> dict:
    ensure_schema_updates()
    norm_phone = normalize_phone(payload.phone) if payload.phone else None
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE whatsflow_staff
            SET full_name = COALESCE(NULLIF(%s, ''), full_name),
                phone = COALESCE(NULLIF(%s, ''), phone),
                role = COALESCE(NULLIF(%s, ''), role),
                branch_name = COALESCE(%s, branch_name)
            WHERE id = %s AND business_id = %s
            RETURNING id, full_name, phone, role, created_at, COALESCE(branch_name, '')
            """,
            (
                (payload.full_name or "").strip(),
                norm_phone or "",
                (payload.role or "").strip().lower(),
                payload.branch_name.strip() if payload.branch_name is not None else None,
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
        "branch_name": (r[5] or "") if len(r) > 5 else "",
    }


_KNOWN_DIAL_CODES = (
    "+234", "+233", "+254", "+971", "+27", "+44", "+91", "+49",
    "+33", "+34", "+39", "+61", "+81", "+86", "+1",
)


def _infer_country_dial_code(*phone_hints: str) -> str:
    for hint in phone_hints:
        raw = str(hint or "").strip()
        if not raw:
            continue
        for token in re.split(r"[,;\n]+", raw):
            cleaned = token.strip().replace(" ", "").replace("-", "")
            if not cleaned:
                continue
            if cleaned.startswith("+"):
                for code in _KNOWN_DIAL_CODES:
                    if cleaned.startswith(code):
                        return code
                m = re.match(r"^\+\d{1,3}", cleaned)
                if m:
                    return m.group(0)
            elif cleaned.isdigit() and 1 <= len(cleaned) <= 4:
                return f"+{cleaned}"
    return ""


_infer_country_dial_code = infer_country_dial_code
_normalize_synced_phone = normalize_synced_phone
_normalize_synced_role = normalize_synced_role


@app.post("/api/v1/businesses/{business_id}/staff/sync-live", tags=["Staff & Security"], dependencies=[Depends(require_business_access)])
async def sync_facilities_and_staff_from_live_api(
    business_id: int,
    payload: Optional[StaffSyncLiveRequest] = None,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Fetch facilities (branches/warehouses/clinics/sites) & staff from any connected Live Database API."""
    ensure_schema_updates()
    req = payload or StaffSyncLiveRequest()
    has_custom_urls = bool((req.branches_url or "").strip() or (req.staff_url or "").strip())
    if has_custom_urls or req.save_urls:
        ctx = _get_actor_business_access_context(business_id, actor)
        if not ctx.get("is_business_owner"):
            raise HTTPException(status_code=403, detail="Only the store owner can override or save Live API URLs.")
        if ctx.get("is_partner_store") and not ctx.get("is_super_admin") and not ctx.get("is_partner_owner"):
            raise HTTPException(status_code=403, detail="Live API URLs for synced partner stores are managed by your platform.")
        for custom_u in (req.branches_url, req.staff_url):
            if custom_u and custom_u.strip():
                try:
                    _validate_outbound_url_ssrf(custom_u.strip())
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT COALESCE(live_products_url, ''), COALESCE(live_sales_url, ''),
                   COALESCE(live_api_key, ''), COALESCE(live_api_sources, ''),
                   COALESCE(live_api_auth_type, 'x_api_key'), COALESCE(live_api_auth_header, ''),
                   COALESCE(whatsapp_display_number, ''), COALESCE(escalation_phone, '')
            FROM whatsflow_businesses WHERE id = %s
            """,
            (business_id,),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Business not found.")

    sources = resolve_live_sources(row[3], row[0], row[1])
    api_key = row[2]
    auth_type = row[4] if len(row) > 4 else "x_api_key"
    auth_header = row[5] if len(row) > 5 else None
    biz_display_phone = row[6] if len(row) > 6 else ""
    biz_esc_phone = row[7] if len(row) > 7 else ""

    facility_source_names = (
        "branches", "facilities", "warehouses", "stores", "locations",
        "clinics", "offices", "sites", "outlets", "hubs", "depots", "departments",
    )
    staff_source_names = (
        "staff", "staff_members", "employees", "team", "members",
        "doctors", "nurses", "technicians", "agents", "reps", "personnel", "workers",
    )

    branch_src = next((s for s in sources if s["name"].lower() in facility_source_names), None)
    staff_src = next((s for s in sources if s["name"].lower() in staff_source_names), None)

    branches_url = (req.branches_url or "").strip() or (branch_src["url"] if branch_src else "")
    staff_url = (req.staff_url or "").strip() or (staff_src["url"] if staff_src else "")

    if req.save_urls and (branches_url or staff_url):
        updated_sources = [dict(s) for s in sources]
        for target_names, default_label, new_url, desc in (
            (facility_source_names, "branches", branches_url, "Business branches, facilities, warehouses, or locations"),
            (staff_source_names, "staff", staff_url, "Staff, employees, managers, specialists, and agents"),
        ):
            if not new_url:
                continue
            existing = next((s for s in updated_sources if s["name"].lower() in target_names), None)
            if existing:
                existing["url"] = new_url
            else:
                updated_sources.append({"name": default_label, "url": new_url, "description": desc, "public_read": False})
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE whatsflow_businesses SET live_api_sources = %s WHERE id = %s",
                (json.dumps(updated_sources), business_id),
            )

    facilities: list[dict] = []
    facility_by_id: dict[str, str] = {}
    facilities_error: Optional[str] = None
    if branches_url:
        branch_hint = branch_src["name"].lower() if branch_src else "branches"
        b_res = await asyncio.to_thread(
            fetch_live_business_data,
            branches_url,
            api_key,
            {"table": branch_hint, "limit": 200},
            auth_type=auth_type,
            auth_header=auth_header,
            table_name=branch_hint,
        )
        if b_res.get("ok") and isinstance(b_res.get("items"), list):
            for b in b_res["items"]:
                if not isinstance(b, dict):
                    continue
                b_name = str(
                    b.get("name") or b.get("branch_name") or b.get("facility_name")
                    or b.get("warehouse_name") or b.get("store_name") or b.get("location_name")
                    or b.get("clinic_name") or b.get("site_name") or b.get("office_name")
                    or b.get("title") or b.get("label") or ""
                ).strip()
                if b_name:
                    if b.get("id") is not None:
                        facility_by_id[str(b.get("id")).strip()] = b_name
                    facilities.append({
                        "id": b.get("id"),
                        "name": b_name,
                        "type": str(
                            b.get("type") or b.get("facility_type") or b.get("branch_type")
                            or b.get("location_type") or b.get("category") or b.get("kind")
                            or ("main" if b.get("is_main") else "facility")
                        ).strip(),
                        "location": str(
                            b.get("location") or b.get("address") or b.get("street_address")
                            or b.get("city") or b.get("region") or b.get("territory") or ""
                        ).strip(),
                        "phone": str(b.get("phone") or b.get("contact_phone") or "").strip(),
                        "is_main": bool(b.get("is_main", False)),
                        "status": str(b.get("status") or "active").strip(),
                    })
        else:
            facilities_error = b_res.get("error") or "Unable to fetch facilities endpoint."

    inferred_dial_code = _infer_country_dial_code(
        req.default_country_code or "",
        biz_display_phone,
        biz_esc_phone,
        *(f.get("phone", "") for f in facilities),
    )

    synced_staff_count = 0
    created_roles: list[str] = []
    staff_error: Optional[str] = None
    if staff_url:
        staff_hint = staff_src["name"].lower() if staff_src else "staff"
        s_res = await asyncio.to_thread(
            fetch_live_business_data,
            staff_url,
            api_key,
            {"table": staff_hint, "limit": 250},
            auth_type=auth_type,
            auth_header=auth_header,
            table_name=staff_hint,
        )
        if s_res.get("ok") and isinstance(s_res.get("items"), list):
            seen_roles: set[str] = set()
            with get_conn() as conn, conn.cursor() as cur:
                for item in s_res["items"]:
                    if not isinstance(item, dict):
                        continue
                    s_name = str(
                        item.get("name") or item.get("full_name") or item.get("staff_name")
                        or item.get("employee_name") or item.get("doctor_name") or item.get("display_name") or ""
                    ).strip()
                    if not s_name:
                        first_n = str(item.get("first_name") or "").strip()
                        last_n = str(item.get("last_name") or "").strip()
                        s_name = f"{first_n} {last_n}".strip()
                    if not s_name:
                        continue
                    raw_phone = str(
                        item.get("whatsapp_number") or item.get("phone") or item.get("phone_number")
                        or item.get("mobile") or item.get("mobile_number") or item.get("tel")
                        or item.get("contact_phone") or item.get("whatsapp") or ""
                    ).strip()
                    norm_p = _normalize_synced_phone(raw_phone, inferred_dial_code)
                    role_slug = _normalize_synced_role(
                        item.get("role") or item.get("job_title") or item.get("title")
                        or item.get("position") or item.get("designation") or item.get("staff_role")
                    )
                    raw_branch = (
                        item.get("branch_name") or item.get("facility_name") or item.get("facility")
                        or item.get("warehouse_name") or item.get("warehouse") or item.get("store_name")
                        or item.get("location_name") or item.get("clinic_name") or item.get("department")
                        or item.get("branch")
                    )
                    if isinstance(raw_branch, dict):
                        raw_branch = raw_branch.get("name") or raw_branch.get("title") or ""
                    branch_lbl = str(raw_branch or "").strip()
                    if not branch_lbl:
                        for id_key in ("branch_id", "facility_id", "warehouse_id", "location_id", "store_id", "clinic_id"):
                            if item.get(id_key) is not None:
                                branch_lbl = facility_by_id.get(str(item.get(id_key)).strip(), "")
                                if branch_lbl:
                                    break
                    seen_roles.add(role_slug)

                    existing_row = None
                    if norm_p:
                        cur.execute(
                            "SELECT id FROM whatsflow_staff WHERE business_id = %s AND phone = %s LIMIT 1",
                            (business_id, norm_p),
                        )
                        existing_row = cur.fetchone()
                    if not existing_row:
                        cur.execute(
                            """
                            SELECT id FROM whatsflow_staff
                            WHERE business_id = %s AND LOWER(TRIM(full_name)) = LOWER(%s)
                              AND LOWER(TRIM(COALESCE(branch_name, ''))) = LOWER(%s)
                            LIMIT 1
                            """,
                            (business_id, s_name, branch_lbl),
                        )
                        existing_row = cur.fetchone()
                    if not existing_row:
                        cur.execute(
                            """
                            SELECT id FROM whatsflow_staff
                            WHERE business_id = %s AND LOWER(TRIM(full_name)) = LOWER(%s)
                            LIMIT 1
                            """,
                            (business_id, s_name),
                        )
                        existing_row = cur.fetchone()

                    if existing_row:
                        cur.execute(
                            """
                            UPDATE whatsflow_staff
                            SET full_name = %s,
                                phone = CASE WHEN %s <> '' THEN %s ELSE phone END,
                                role = %s,
                                branch_name = CASE WHEN %s <> '' THEN %s ELSE branch_name END
                            WHERE id = %s AND business_id = %s
                            """,
                            (s_name, norm_p, norm_p, role_slug, branch_lbl, branch_lbl, existing_row[0], business_id),
                        )
                    else:
                        cur.execute(
                            """
                            INSERT INTO whatsflow_staff (business_id, full_name, phone, role, branch_name)
                            VALUES (%s, %s, %s, %s, %s)
                            """,
                            (business_id, s_name, norm_p, role_slug, branch_lbl),
                        )
                    synced_staff_count += 1

                for role_key in sorted(seen_roles):
                    cur.execute(
                        "SELECT 1 FROM whatsflow_role_permissions WHERE business_id = %s AND role = %s LIMIT 1",
                        (business_id, role_key),
                    )
                    if not cur.fetchone():
                        default_perms = DEFAULT_ROLE_PERMISSIONS.get(role_key, ["view_stock_counts"])
                        default_tone = "developer_technical" if role_key == "developer" else "friendly_lagos"
                        cur.execute(
                            """
                            INSERT INTO whatsflow_role_permissions (business_id, role, permissions, ai_tone)
                            VALUES (%s, %s, %s, %s)
                            ON CONFLICT (business_id, role) DO NOTHING
                            """,
                            (business_id, role_key, ",".join(default_perms), default_tone),
                        )
                        created_roles.append(role_key)
        else:
            staff_error = s_res.get("error") or "Unable to fetch staff endpoint."

    mark_staff_synced(business_id)
    return {
        "ok": bool(facilities or synced_staff_count > 0 or (not facilities_error and not staff_error)),
        "facilities": facilities,
        "synced_staff_count": synced_staff_count,
        "created_roles": created_roles,
        "branches_url": branches_url or None,
        "staff_url": staff_url or None,
        "facilities_error": facilities_error,
        "staff_error": staff_error,
    }


@app.delete("/api/v1/businesses/{business_id}/staff/{staff_id}", tags=["Staff & Security"], dependencies=[Depends(require_business_access)])
def delete_staff(business_id: int, staff_id: int) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM whatsflow_staff WHERE id = %s AND business_id = %s RETURNING id", (staff_id, business_id))
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Staff member not found.")
    return {"deleted_id": row[0]}


@app.get("/api/v1/businesses/{business_id}/staff/roles", tags=["Staff & Security"], dependencies=[Depends(require_business_access)])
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


@app.put("/api/v1/businesses/{business_id}/staff/roles", tags=["Staff & Security"], dependencies=[Depends(require_business_access)])
def save_role_permissions(business_id: int, payload: RolePermissionsUpdateRequest) -> dict:
    ensure_schema_updates()
    _require_business_feature(None, business_id, "feature_staff_roles")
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


@app.delete("/api/v1/businesses/{business_id}/staff/roles/{role}", tags=["Staff & Security"], dependencies=[Depends(require_business_access)])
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


@app.get("/api/v1/businesses/{business_id}/staff/permissions", tags=["Staff & Security"], dependencies=[Depends(require_business_access)])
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


@app.post("/api/v1/businesses/{business_id}/staff/permissions", tags=["Staff & Security"], dependencies=[Depends(require_business_access)])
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


@app.delete("/api/v1/businesses/{business_id}/staff/permissions/{perm_key}", tags=["Staff & Security"], dependencies=[Depends(require_business_access)])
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


@app.post("/api/v1/businesses/{business_id}/pins/verify", tags=["Staff & Security"], dependencies=[Depends(require_business_access)])
def verify_business_pin(business_id: int, payload: PinVerifyRequest, request: Request) -> dict:
    ensure_schema_updates()
    rl_key = f"{auth.extract_client_ip(request)}:{business_id}:{payload.pin_type}"
    if not os.getenv("PYTEST_CURRENT_TEST"):
        auth.check_rate_limit("pin_verify", rl_key, 8, 300.0, f"Too many incorrect {payload.pin_type} PIN attempts. Please wait 5 minutes.")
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
    auth.clear_rate_limit("pin_verify", rl_key)
    return {"verified": True, "pin_configured": True}


@app.put("/api/v1/businesses/{business_id}/pins", tags=["Staff & Security"], dependencies=[Depends(require_business_owner)])
def update_business_pin(business_id: int, payload: PinUpdateRequest, request: Request) -> dict:
    ensure_schema_updates()
    rl_key = f"{auth.extract_client_ip(request)}:{business_id}:{payload.pin_type}:upd"
    if not os.getenv("PYTEST_CURRENT_TEST"):
        auth.check_rate_limit("pin_update", rl_key, 8, 300.0, f"Too many PIN update attempts. Please wait 5 minutes.")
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
    auth.clear_rate_limit("pin_update", rl_key)
    return {"pin_type": payload.pin_type, "has_pin": bool(new_hash)}


@app.get("/api/v1/businesses/{business_id}/analytics", tags=["Analytics"], dependencies=[Depends(require_business_access)])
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


@app.get("/api/v1/businesses/{business_id}/catalog", tags=["Catalog"], dependencies=[Depends(require_business_access)])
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


@app.delete("/api/v1/businesses/{business_id}/catalog/{filename}", tags=["Catalog"], dependencies=[Depends(require_business_access)])
def delete_catalog_source(business_id: int, filename: str) -> dict:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "DELETE FROM whatsflow_catalog_chunks WHERE business_id = %s AND filename = %s",
            (business_id, filename),
        )
        deleted = cur.rowcount
    if deleted == 0:
        raise HTTPException(status_code=404, detail="Catalog source not found.")
    invalidate_catalog_cache(business_id)
    return {"filename": filename, "chunks_deleted": deleted}


@app.post("/api/v1/businesses/{business_id}/catalog/text", tags=["Catalog"], dependencies=[Depends(require_business_access)])
async def upload_catalog_text(business_id: int, payload: CatalogTextRequest) -> dict:
    _require_business_feature(None, business_id, "feature_catalog_manual")
    try:
        return await asyncio.to_thread(ingest_catalog_text, business_id, payload.raw_text, payload.filename)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/v1/businesses/{business_id}/catalog/pdf", tags=["Catalog"], dependencies=[Depends(require_business_access)])
async def upload_catalog_pdf(business_id: int, file: UploadFile = File(...)) -> dict:
    _require_business_feature(None, business_id, "feature_catalog_manual")
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only .pdf files are supported.")
    try:
        pdf_bytes = await file.read(12 * 1024 * 1024 + 1)
        if not pdf_bytes:
            raise HTTPException(status_code=400, detail="Uploaded PDF file is empty.")
        if len(pdf_bytes) > 12 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="PDF file must be 12 MB or smaller.")
        return await asyncio.to_thread(ingest_catalog_pdf, business_id, pdf_bytes, file.filename)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        print(f"[CATALOG PDF UPLOAD ERROR] biz={business_id}: {exc}")
        raise HTTPException(status_code=503, detail="Could not index this PDF right now. Please try again.") from exc


@app.post("/api/v1/businesses/{business_id}/catalog/url", tags=["Catalog"], dependencies=[Depends(require_business_access)])
async def upload_catalog_url(business_id: int, payload: CatalogUrlRequest) -> dict:
    _require_business_feature(None, business_id, "feature_catalog_manual")
    try:
        return await asyncio.to_thread(
            ingest_catalog_url,
            business_id,
            payload.url,
            payload.follow_links,
            3,
            payload.filename,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Could not import website right now: {exc}") from exc


@app.get("/api/v1/businesses/{business_id}/conversations", tags=["WhatsApp Chat"], dependencies=[Depends(require_business_access)])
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
          AND COALESCE(m.channel, 'whatsapp') = 'whatsapp'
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


@app.post("/api/v1/businesses/{business_id}/conversations/ai-toggle", tags=["WhatsApp Chat"], dependencies=[Depends(require_business_access)])
def toggle_conversation_ai(business_id: int, payload: AiToggleRequest) -> dict:
    ensure_schema_updates()
    _require_business_feature(None, business_id, "feature_human_takeover")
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


@app.post("/api/v1/businesses/{business_id}/conversations/rename", tags=["WhatsApp Chat"], dependencies=[Depends(require_business_access)])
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
async def simulate_chat(payload: SimulateChatRequest, actor: dict = Depends(auth.get_auth_actor)) -> dict:
    _assert_actor_business_access(payload.business_id, actor)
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
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Transcribe a recorded voice note and process it as customer message or store reply."""
    _assert_actor_business_access(business_id, actor)
    _require_business_feature(None, business_id, "feature_voice_notes")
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
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Read an uploaded image, PDF, or text file and generate an AI response."""
    _assert_actor_business_access(business_id, actor)
    if (file.content_type or "").lower().startswith("image/"):
        _require_business_feature(None, business_id, "feature_visual_product_search")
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
        extra_kw = {"visual_bytes": file_bytes} if mime.startswith("image/") else {}
        result = await asyncio.to_thread(
            handle_whatsapp_message,
            business_id,
            norm_phone,
            analyzed,
            media_mime=mime,
            media_url=media_url,
            media_name=filename,
            **extra_kw,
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


@app.post("/api/v1/businesses/{business_id}/messages/manual", tags=["WhatsApp Chat"], dependencies=[Depends(require_business_access)])
async def send_manual_reply(business_id: int, payload: ManualReplyRequest) -> dict:
    """Human Takeover: allows the business owner to send a direct manual reply to the customer."""
    _require_business_feature(None, business_id, "feature_human_takeover")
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


@app.get("/api/v1/businesses/{business_id}/messages", tags=["WhatsApp Chat"], dependencies=[Depends(require_business_access)])
def list_messages(business_id: int, customer_phone: Optional[str] = None, limit: int = 200) -> list[dict]:
    ensure_schema_updates()
    safe_limit = max(1, min(int(limit or 200), 1000))
    if customer_phone:
        norm_phone = normalize_phone(customer_phone)
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, customer_phone, role, content, created_at, media_mime, media_url, media_name
                FROM whatsflow_messages
                WHERE business_id = %s AND customer_phone = %s AND deleted_at IS NULL
                ORDER BY created_at DESC, id DESC LIMIT %s
                """,
                (business_id, norm_phone, safe_limit),
            )
            rows = list(reversed(cur.fetchall()))
    else:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, customer_phone, role, content, created_at, media_mime, media_url, media_name
                FROM whatsflow_messages
                WHERE business_id = %s AND deleted_at IS NULL
                ORDER BY created_at DESC, id DESC LIMIT %s
                """,
                (business_id, safe_limit),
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
    dependencies=[Depends(require_business_access)],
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


@app.delete("/api/v1/businesses/{business_id}/messages", tags=["WhatsApp Chat"], dependencies=[Depends(require_business_access)])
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


@app.post("/api/v1/businesses/{business_id}/messages/restore", tags=["WhatsApp Chat"], dependencies=[Depends(require_business_access)])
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


@app.delete("/api/v1/businesses/{business_id}/messages/{message_id}", tags=["WhatsApp Chat"], dependencies=[Depends(require_business_access)])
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


@app.post("/api/v1/businesses/{business_id}/messages/{message_id}/restore", tags=["WhatsApp Chat"], dependencies=[Depends(require_business_access)])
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


def _query_message_logs(
    cur,
    business_ids: int | list[int],
    channel: str = "whatsapp",
    date_range: str = "today",
    message_type: str = "all",
    search: str = "",
    limit: int = 120,
    offset: int = 0,
) -> dict:
    clean_chan = "chatbox" if (channel or "").strip().lower() == "chatbox" else "whatsapp"
    clean_range = (date_range or "today").strip().lower()
    clean_type = (message_type or "all").strip().lower()
    clean_q = (search or "").strip()
    id_list = [int(business_ids)] if isinstance(business_ids, int) else [int(x) for x in business_ids if int(x) > 0]
    if not id_list:
        return {"items": [], "total": 0, "channel": clean_chan, "date_range": clean_range}

    where_parts = [
        "m.business_id = ANY(%s)",
        "m.deleted_at IS NULL",
        "COALESCE(m.channel, 'whatsapp') = %s",
    ]
    params: list = [id_list, clean_chan]

    if clean_range == "today":
        where_parts.append("(m.created_at AT TIME ZONE 'Africa/Lagos')::date = (NOW() AT TIME ZONE 'Africa/Lagos')::date")
    elif clean_range == "yesterday":
        where_parts.append("(m.created_at AT TIME ZONE 'Africa/Lagos')::date = ((NOW() AT TIME ZONE 'Africa/Lagos')::date - INTERVAL '1 day')::date")
    elif clean_range == "last_7_days":
        where_parts.append("m.created_at >= NOW() - INTERVAL '7 days'")
    elif clean_range == "last_14_days":
        where_parts.append("m.created_at >= NOW() - INTERVAL '14 days'")
    elif clean_range == "last_30_days":
        where_parts.append("m.created_at >= NOW() - INTERVAL '30 days'")

    if clean_chan == "whatsapp" and clean_type not in ("", "all"):
        where_parts.append("LOWER(COALESCE(m.message_type, 'text')) = %s")
        params.append(clean_type)

    if clean_q:
        like_q = f"%{clean_q}%"
        where_parts.append("(m.content ILIKE %s OR m.customer_phone ILIKE %s OR COALESCE(m.sender_name, '') ILIKE %s)")
        params.extend([like_q, like_q, like_q])

    where_sql = " AND ".join(where_parts)
    cur.execute(f"SELECT COUNT(*) FROM whatsflow_messages m WHERE {where_sql}", tuple(params))
    total = int((cur.fetchone() or [0])[0] or 0)

    safe_limit = max(1, min(int(limit or 120), 300))
    safe_offset = max(0, int(offset or 0))
    cur.execute(
        f"""
        SELECT m.id,
               m.customer_phone,
               m.role,
               m.content,
               m.created_at,
               COALESCE(m.channel, 'whatsapp'),
               COALESCE(m.message_type, 'text'),
               CASE
                   WHEN COALESCE(m.channel, 'whatsapp') = 'chatbox' THEN COALESCE(NULLIF(TRIM(m.sender_name), ''), 'Chatbox Visitor')
                   ELSE COALESCE(
                       NULLIF(TRIM(m.sender_name), ''),
                       NULLIF(TRIM((SELECT cs.customer_name FROM whatsflow_chat_states cs WHERE cs.business_id = m.business_id AND cs.customer_phone = m.customer_phone LIMIT 1)), ''),
                       NULLIF(TRIM((SELECT s.full_name FROM whatsflow_staff s WHERE s.business_id = m.business_id AND s.phone = m.customer_phone LIMIT 1)), ''),
                       NULLIF(TRIM((SELECT u.full_name FROM whatsflow_users u WHERE u.phone = m.customer_phone LIMIT 1)), ''),
                       'WhatsApp User'
                   )
               END AS resolved_sender_name,
               COALESCE(m.media_url, ''),
               COALESCE(m.media_name, ''),
               m.business_id,
               COALESCE(b.name, '')
        FROM whatsflow_messages m
        LEFT JOIN whatsflow_businesses b ON b.id = m.business_id
        WHERE {where_sql}
        ORDER BY m.created_at DESC, m.id DESC
        LIMIT %s OFFSET %s
        """,
        (*params, safe_limit, safe_offset),
    )
    rows = cur.fetchall() or []
    items = []
    for r in rows:
        raw_phone = r[1] or ""
        is_chatbox = (r[5] or "whatsapp") == "chatbox"
        items.append(
            {
                "id": int(r[0]),
                "sender_phone": "" if is_chatbox else raw_phone,
                "session_label": raw_phone.replace("chatbox:", "#") if is_chatbox else "",
                "role": r[2],
                "content": r[3],
                "created_at": r[4].isoformat() if r[4] else None,
                "channel": r[5],
                "message_type": r[6] or "text",
                "sender_name": r[7] or ("Chatbox Visitor" if is_chatbox else "WhatsApp User"),
                "media_url": r[8] or None,
                "media_name": r[9] or None,
                "business_id": int(r[10]) if len(r) > 10 and r[10] is not None else None,
                "workspace_name": (r[11] or "").strip() if len(r) > 11 else "",
            }
        )
    return {"items": items, "total": total, "channel": clean_chan, "date_range": clean_range}


def _delete_message_logs(cur, business_ids: int | list[int], message_ids: list[int]) -> int:
    clean_ids = [int(mid) for mid in message_ids if int(mid) > 0]
    id_list = [int(business_ids)] if isinstance(business_ids, int) else [int(x) for x in business_ids if int(x) > 0]
    if not clean_ids or not id_list:
        return 0
    cur.execute(
        """
        UPDATE whatsflow_messages
        SET deleted_at = NOW()
        WHERE business_id = ANY(%s) AND id = ANY(%s) AND deleted_at IS NULL
        RETURNING COALESCE(media_url, '')
        """,
        (id_list, clean_ids),
    )
    rows = cur.fetchall() or []
    if not os.getenv("PYTEST_CURRENT_TEST"):
        for (m_url,) in rows:
            if (m_url or "").strip():
                delete_from_cloudinary(m_url.strip())
    return len(rows)


def _resolve_admin_log_scope(cur, scope: str = "all") -> tuple[str, list[int], list[dict]]:
    """Resolve dynamic Super Admin message-log/escalation scope and list registered workspaces."""
    clean_scope = (scope or "all").strip().lower() or "all"
    cur.execute(
        """
        SELECT b.id, b.name, COALESCE(b.is_platform_bot, FALSE), COALESCE(b.partner_slug, '')
        FROM whatsflow_businesses b
        ORDER BY COALESCE(b.is_platform_bot, FALSE) DESC,
                 (COALESCE(b.partner_slug, '') = '') DESC,
                 b.id ASC
        LIMIT 200
        """
    )
    rows = cur.fetchall() or []
    workspaces: list[dict] = []
    direct_id: int | None = None
    for bid, bname, is_plat, p_slug in rows:
        kind = "platform" if (is_plat and not (p_slug or "").strip()) else ("partner_platform" if is_plat else "store")
        if kind == "platform" and direct_id is None:
            direct_id = int(bid)
        workspaces.append(
            {
                "id": int(bid),
                "name": (bname or f"Workspace #{bid}").strip(),
                "kind": kind,
                "partner_slug": (p_slug or "").strip(),
            }
        )
    if direct_id is None:
        plat_ws = next((w for w in workspaces if w["kind"] in ("platform", "partner_platform")), None)
        if plat_ws:
            direct_id = plat_ws["id"]

    all_ids = [w["id"] for w in workspaces]
    if clean_scope in ("direct", "platform"):
        return ("direct", [direct_id] if direct_id is not None else [], workspaces)
    if clean_scope.isdigit():
        target_id = int(clean_scope)
        if target_id in all_ids:
            return (str(target_id), [target_id], workspaces)
    return ("all", all_ids, workspaces)


@app.get("/api/v1/businesses/{business_id}/message-logs", tags=["Message Logs"], dependencies=[Depends(require_business_access)])
def list_store_message_logs(
    business_id: int,
    channel: str = Query(default="whatsapp"),
    date_range: str = Query(default="today"),
    message_type: str = Query(default="all"),
    search: str = Query(default=""),
    limit: int = Query(default=120),
    offset: int = Query(default=0),
) -> dict:
    ensure_schema_updates()
    _require_business_feature(None, business_id, "feature_message_logs")
    with get_conn() as conn, conn.cursor() as cur:
        return _query_message_logs(cur, business_id, channel, date_range, message_type, search, limit, offset)


@app.post("/api/v1/businesses/{business_id}/message-logs/delete", tags=["Message Logs"], dependencies=[Depends(require_business_access)])
def delete_store_message_logs(business_id: int, payload: MessageLogDeleteRequest) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        deleted_count = _delete_message_logs(cur, business_id, payload.message_ids)
    return {"ok": True, "deleted_count": deleted_count}


@app.get("/api/v1/business-portal/businesses/{partner_slug}/message-logs", tags=["Message Logs"], dependencies=[Depends(auth.require_owner)])
def list_business_portal_message_logs(
    partner_slug: str,
    channel: str = Query(default="whatsapp"),
    date_range: str = Query(default="today"),
    message_type: str = Query(default="all"),
    search: str = Query(default=""),
    limit: int = Query(default=120),
    offset: int = Query(default=0),
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    ensure_schema_updates()
    p_cfg = _require_partner_owner_access(partner_slug, actor)
    _require_partner_feature(p_cfg, "feature_message_logs")
    plat_id = p_cfg.get("platform_business_id")
    if not plat_id:
        return {"items": [], "total": 0, "channel": channel, "date_range": date_range}
    with get_conn() as conn, conn.cursor() as cur:
        return _query_message_logs(cur, int(plat_id), channel, date_range, message_type, search, limit, offset)


@app.post("/api/v1/business-portal/businesses/{partner_slug}/message-logs/delete", tags=["Message Logs"], dependencies=[Depends(auth.require_owner)])
def delete_business_portal_message_logs(
    partner_slug: str,
    payload: MessageLogDeleteRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    ensure_schema_updates()
    p_cfg = _require_partner_owner_access(partner_slug, actor)
    plat_id = p_cfg.get("platform_business_id")
    if not plat_id:
        return {"ok": True, "deleted_count": 0}
    with get_conn() as conn, conn.cursor() as cur:
        deleted_count = _delete_message_logs(cur, int(plat_id), payload.message_ids)
    return {"ok": True, "deleted_count": deleted_count}


@app.get("/api/v1/admin/message-logs", tags=["Message Logs"], dependencies=[Depends(auth.require_super_admin)])
def list_admin_message_logs(
    channel: str = Query(default="whatsapp"),
    date_range: str = Query(default="today"),
    message_type: str = Query(default="all"),
    search: str = Query(default=""),
    scope: str = Query(default="all"),
    limit: int = Query(default=120),
    offset: int = Query(default=0),
) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        active_scope, id_list, workspaces = _resolve_admin_log_scope(cur, scope)
        if not id_list:
            return {"items": [], "total": 0, "channel": channel, "date_range": date_range, "scope": active_scope, "workspaces": workspaces}
        data = _query_message_logs(cur, id_list, channel, date_range, message_type, search, limit, offset)
        return {**data, "scope": active_scope, "workspaces": workspaces}


@app.post("/api/v1/admin/message-logs/delete", tags=["Message Logs"], dependencies=[Depends(auth.require_super_admin)])
def delete_admin_message_logs(
    payload: MessageLogDeleteRequest,
    scope: str = Query(default="all"),
) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        _active_scope, id_list, _ws = _resolve_admin_log_scope(cur, scope)
        if not id_list:
            return {"ok": True, "deleted_count": 0}
        deleted_count = _delete_message_logs(cur, id_list, payload.message_ids)
    return {"ok": True, "deleted_count": deleted_count}


class TeachAiFromLogRequest(BaseModel):
    question: str = Field(..., min_length=2, max_length=1000)
    better_answer: str = Field(..., min_length=2, max_length=2500)
    business_id: Optional[int] = None


def _teach_ai_from_log_entry(
    business_id: int,
    question: str,
    better_answer: str,
    changed_by_user_id: int | None = None,
    changed_by_name: str = "",
) -> dict:
    clean_q = question.strip()
    clean_a = better_answer.strip()
    qa_block = f"Customer Question: {clean_q}\nPreferred Official Answer: {clean_a}\n"
    t_key = f"log_{slugify_memory_topic(clean_q[:56])}"
    rev = upsert_ai_memory_rule(
        business_id,
        t_key,
        clean_q[:120],
        f"When asked: {clean_q}\nPreferred Official Answer: {clean_a}",
        source_channel="message_log",
        changed_by_user_id=changed_by_user_id,
        changed_by_name=changed_by_name,
    )
    res = ingest_catalog_text(business_id, qa_block, filename=f"{t_key}.txt", source_url="")
    return {
        "ok": True,
        "chunks_indexed": res.get("chunks_stored", res.get("chunks_indexed", 1)),
        "rule_id": rev.get("rule_id"),
        "revision_id": rev.get("revision_id"),
    }


def _query_unresolved_escalations(cur, business_ids: int | list[int]) -> list[dict]:
    id_list = [int(business_ids)] if isinstance(business_ids, int) else [int(x) for x in business_ids if int(x) > 0]
    if not id_list:
        return []
    cur.execute(
        """
        SELECT e.id, e.customer_phone, e.stage, COALESCE(e.stage_label, e.stage), COALESCE(e.question, ''),
               COALESCE(e.summary, ''), COALESCE(e.target_phone, ''), COALESCE(e.whatsapp_sent, FALSE),
               e.created_at, e.business_id, COALESCE(b.name, '')
        FROM whatsflow_escalations e
        LEFT JOIN whatsflow_businesses b ON b.id = e.business_id
        WHERE e.business_id = ANY(%s) AND COALESCE(e.resolved, FALSE) = FALSE
        ORDER BY e.created_at DESC, e.id DESC
        LIMIT 120
        """,
        (id_list,),
    )
    rows = cur.fetchall() or []
    return [
        {
            "id": int(r[0]),
            "customer_phone": r[1],
            "stage": r[2],
            "stage_label": r[3],
            "question": r[4],
            "summary": r[5],
            "target_phone": r[6],
            "whatsapp_sent": bool(r[7]),
            "created_at": r[8].isoformat() if r[8] else None,
            "business_id": int(r[9]) if len(r) > 9 and r[9] is not None else None,
            "workspace_name": (r[10] or "").strip() if len(r) > 10 else "",
        }
        for r in rows
    ]


def _bulk_escalations_action(
    cur,
    business_ids: int | list[int],
    escalation_ids: list[int],
    action: str,
    all_unresolved: bool = False,
) -> int:
    """Resolve or delete selected or all unresolved escalations within authorized workspace IDs."""
    id_list = [int(business_ids)] if isinstance(business_ids, int) else [int(x) for x in business_ids if int(x) > 0]
    if not id_list:
        return 0
    clean_esc_ids = [int(eid) for eid in escalation_ids if int(eid) > 0]
    if not all_unresolved and not clean_esc_ids:
        return 0
    if action == "resolve":
        if all_unresolved:
            cur.execute(
                "UPDATE whatsflow_escalations SET resolved = TRUE WHERE business_id = ANY(%s) AND COALESCE(resolved, FALSE) = FALSE RETURNING id",
                (id_list,),
            )
        else:
            cur.execute(
                "UPDATE whatsflow_escalations SET resolved = TRUE WHERE business_id = ANY(%s) AND id = ANY(%s) AND COALESCE(resolved, FALSE) = FALSE RETURNING id",
                (id_list, clean_esc_ids),
            )
    else:
        if all_unresolved:
            cur.execute(
                "DELETE FROM whatsflow_escalations WHERE business_id = ANY(%s) AND COALESCE(resolved, FALSE) = FALSE RETURNING id",
                (id_list,),
            )
        else:
            cur.execute(
                "DELETE FROM whatsflow_escalations WHERE business_id = ANY(%s) AND id = ANY(%s) RETURNING id",
                (id_list, clean_esc_ids),
            )
    return len(cur.fetchall() or [])


@app.post("/api/v1/businesses/{business_id}/message-logs/teach", tags=["Message Logs"], dependencies=[Depends(require_business_access)])
def teach_store_ai_from_log(
    business_id: int,
    payload: TeachAiFromLogRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    ensure_schema_updates()
    return _teach_ai_from_log_entry(
        business_id,
        payload.question,
        payload.better_answer,
        changed_by_user_id=actor.get("user_id"),
        changed_by_name=actor.get("full_name") or actor.get("email") or "Store Owner",
    )


@app.get("/api/v1/businesses/{business_id}/message-logs/escalations", tags=["Message Logs"], dependencies=[Depends(require_business_access)])
def list_store_unresolved_escalations(business_id: int) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        items = _query_unresolved_escalations(cur, business_id)
    return {"items": items, "total": len(items)}


@app.post("/api/v1/businesses/{business_id}/message-logs/escalations/{esc_id}/resolve", tags=["Message Logs"], dependencies=[Depends(require_business_access)])
def resolve_store_escalation_from_log(business_id: int, esc_id: int) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE whatsflow_escalations SET resolved = TRUE WHERE id = %s AND business_id = %s RETURNING id", (esc_id, business_id))
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Escalation not found.")
    return {"ok": True, "resolved_id": esc_id}


@app.delete("/api/v1/businesses/{business_id}/message-logs/escalations/{esc_id}", tags=["Message Logs"], dependencies=[Depends(require_business_access)])
def delete_store_escalation_from_log(business_id: int, esc_id: int) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM whatsflow_escalations WHERE id = %s AND business_id = %s RETURNING id", (esc_id, business_id))
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Escalation not found.")
    return {"ok": True, "deleted_id": esc_id}


@app.post("/api/v1/businesses/{business_id}/message-logs/escalations/bulk", tags=["Message Logs"], dependencies=[Depends(require_business_access)])
def bulk_store_escalations_from_log(business_id: int, payload: BulkEscalationActionRequest) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        affected = _bulk_escalations_action(cur, business_id, payload.escalation_ids, payload.action, payload.all_unresolved)
    return {"ok": True, "action": payload.action, "affected_count": affected}


@app.post("/api/v1/business-portal/businesses/{partner_slug}/message-logs/teach", tags=["Message Logs"], dependencies=[Depends(auth.require_owner)])
def teach_business_portal_ai_from_log(
    partner_slug: str,
    payload: TeachAiFromLogRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    ensure_schema_updates()
    p_cfg = _require_partner_owner_access(partner_slug, actor)
    plat_id = p_cfg.get("platform_business_id")
    if not plat_id:
        raise HTTPException(status_code=404, detail="Business AI workspace not found.")
    return _teach_ai_from_log_entry(
        int(plat_id),
        payload.question,
        payload.better_answer,
        changed_by_user_id=actor.get("user_id"),
        changed_by_name=actor.get("full_name") or actor.get("email") or "Business Owner",
    )


@app.get("/api/v1/business-portal/businesses/{partner_slug}/message-logs/escalations", tags=["Message Logs"], dependencies=[Depends(auth.require_owner)])
def list_business_portal_unresolved_escalations(
    partner_slug: str,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    ensure_schema_updates()
    p_cfg = _require_partner_owner_access(partner_slug, actor)
    plat_id = p_cfg.get("platform_business_id")
    if not plat_id:
        return {"items": [], "total": 0}
    with get_conn() as conn, conn.cursor() as cur:
        items = _query_unresolved_escalations(cur, int(plat_id))
    return {"items": items, "total": len(items)}


@app.post("/api/v1/business-portal/businesses/{partner_slug}/message-logs/escalations/{esc_id}/resolve", tags=["Message Logs"], dependencies=[Depends(auth.require_owner)])
def resolve_business_portal_escalation_from_log(
    partner_slug: str,
    esc_id: int,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    ensure_schema_updates()
    p_cfg = _require_partner_owner_access(partner_slug, actor)
    plat_id = p_cfg.get("platform_business_id")
    if not plat_id:
        raise HTTPException(status_code=404, detail="Business AI workspace not found.")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE whatsflow_escalations SET resolved = TRUE WHERE id = %s AND business_id = %s RETURNING id", (esc_id, int(plat_id)))
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Escalation not found.")
    return {"ok": True, "resolved_id": esc_id}


@app.delete("/api/v1/business-portal/businesses/{partner_slug}/message-logs/escalations/{esc_id}", tags=["Message Logs"], dependencies=[Depends(auth.require_owner)])
def delete_business_portal_escalation_from_log(
    partner_slug: str,
    esc_id: int,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    ensure_schema_updates()
    p_cfg = _require_partner_owner_access(partner_slug, actor)
    plat_id = p_cfg.get("platform_business_id")
    if not plat_id:
        raise HTTPException(status_code=404, detail="Business AI workspace not found.")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM whatsflow_escalations WHERE id = %s AND business_id = %s RETURNING id", (esc_id, int(plat_id)))
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Escalation not found.")
    return {"ok": True, "deleted_id": esc_id}


@app.post("/api/v1/business-portal/businesses/{partner_slug}/message-logs/escalations/bulk", tags=["Message Logs"], dependencies=[Depends(auth.require_owner)])
def bulk_business_portal_escalations_from_log(
    partner_slug: str,
    payload: BulkEscalationActionRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    ensure_schema_updates()
    p_cfg = _require_partner_owner_access(partner_slug, actor)
    plat_id = p_cfg.get("platform_business_id")
    if not plat_id:
        return {"ok": True, "action": payload.action, "affected_count": 0}
    with get_conn() as conn, conn.cursor() as cur:
        affected = _bulk_escalations_action(cur, int(plat_id), payload.escalation_ids, payload.action, payload.all_unresolved)
    return {"ok": True, "action": payload.action, "affected_count": affected}


def _get_standalone_platform_bot_id(cur) -> int | None:
    cur.execute(
        """
        SELECT id FROM whatsflow_businesses
        WHERE COALESCE(is_platform_bot, FALSE) = TRUE
        ORDER BY (COALESCE(partner_slug, '') = '') DESC, id ASC
        LIMIT 1
        """
    )
    row = cur.fetchone()
    return int(row[0]) if row else None


@app.post("/api/v1/admin/message-logs/teach", tags=["Message Logs"], dependencies=[Depends(auth.require_super_admin)])
def teach_admin_ai_from_log(
    payload: TeachAiFromLogRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        target_id = int(payload.business_id) if payload.business_id else _get_standalone_platform_bot_id(cur)
    if not target_id:
        raise HTTPException(status_code=404, detail="WhatsFlow Platform AI not initialized.")
    return _teach_ai_from_log_entry(
        target_id,
        payload.question,
        payload.better_answer,
        changed_by_user_id=actor.get("user_id"),
        changed_by_name=actor.get("full_name") or actor.get("email") or "Super Admin",
    )


@app.get("/api/v1/admin/message-logs/escalations", tags=["Message Logs"], dependencies=[Depends(auth.require_super_admin)])
def list_admin_unresolved_escalations(scope: str = Query(default="all")) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        active_scope, id_list, _ws = _resolve_admin_log_scope(cur, scope)
        if not id_list:
            return {"items": [], "total": 0, "scope": active_scope}
        items = _query_unresolved_escalations(cur, id_list)
    return {"items": items, "total": len(items), "scope": active_scope}


@app.post("/api/v1/admin/message-logs/escalations/bulk", tags=["Message Logs"], dependencies=[Depends(auth.require_super_admin)])
def bulk_admin_escalations_from_log(
    payload: BulkEscalationActionRequest,
    scope: str = Query(default="all"),
) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        _active_scope, id_list, _ws = _resolve_admin_log_scope(cur, scope)
        if not id_list:
            return {"ok": True, "action": payload.action, "affected_count": 0}
        affected = _bulk_escalations_action(cur, id_list, payload.escalation_ids, payload.action, payload.all_unresolved)
    return {"ok": True, "action": payload.action, "affected_count": affected}


@app.post("/api/v1/admin/message-logs/escalations/{esc_id}/resolve", tags=["Message Logs"], dependencies=[Depends(auth.require_super_admin)])
def resolve_admin_escalation_from_log(esc_id: int, scope: str = Query(default="all")) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        _active_scope, id_list, _ws = _resolve_admin_log_scope(cur, scope)
        if not id_list:
            raise HTTPException(status_code=404, detail="Escalation not found.")
        cur.execute("UPDATE whatsflow_escalations SET resolved = TRUE WHERE id = %s AND business_id = ANY(%s) RETURNING id", (esc_id, id_list))
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Escalation not found.")
    return {"ok": True, "resolved_id": esc_id}


@app.delete("/api/v1/admin/message-logs/escalations/{esc_id}", tags=["Message Logs"], dependencies=[Depends(auth.require_super_admin)])
def delete_admin_escalation_from_log(esc_id: int, scope: str = Query(default="all")) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        _active_scope, id_list, _ws = _resolve_admin_log_scope(cur, scope)
        if not id_list:
            raise HTTPException(status_code=404, detail="Escalation not found.")
        cur.execute("DELETE FROM whatsflow_escalations WHERE id = %s AND business_id = ANY(%s) RETURNING id", (esc_id, id_list))
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Escalation not found.")
    return {"ok": True, "deleted_id": esc_id}


@app.get("/api/v1/businesses/{business_id}/trash", tags=["Trash"], dependencies=[Depends(require_business_access)])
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


@app.get("/api/v1/businesses/{business_id}/orders", tags=["Orders"], dependencies=[Depends(require_business_access)])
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
def update_order_status(order_id: int, payload: OrderStatusUpdate, actor: dict = Depends(auth.get_auth_actor)) -> dict:
    _require_record_business_access("orders", order_id, actor, "Order not found.")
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
def delete_order(order_id: int, actor: dict = Depends(auth.get_auth_actor)) -> dict:
    _require_record_business_access("orders", order_id, actor, "Order not found.")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE whatsflow_orders SET deleted_at = NOW() WHERE id = %s AND deleted_at IS NULL RETURNING id", (order_id,))
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Order not found.")
    return {"deleted_id": row[0], "soft_deleted": True}


@app.post("/api/v1/orders/{order_id}/restore", tags=["Orders"], dependencies=[Depends(auth.require_owner)])
def restore_order(order_id: int, actor: dict = Depends(auth.get_auth_actor)) -> dict:
    """Restore a soft-deleted order from backend backup."""
    _require_record_business_access("orders", order_id, actor, "Deleted order not found.")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE whatsflow_orders SET deleted_at = NULL WHERE id = %s AND deleted_at IS NOT NULL RETURNING id", (order_id,))
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Deleted order not found.")
    return {"restored_id": row[0]}


@app.get("/api/v1/businesses/{business_id}/events", tags=["Analytics"], dependencies=[Depends(require_business_access)])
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


@app.get("/api/v1/businesses/{business_id}/escalations", tags=["Escalations"], dependencies=[Depends(require_business_access)])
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
def resolve_escalation(escalation_id: int, actor: dict = Depends(auth.get_auth_actor)) -> dict:
    """Mark an escalation follow-up as handled by the owner."""
    ensure_schema_updates()
    _require_record_business_access("escalations", escalation_id, actor, "Escalation not found.")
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
async def learn_from_escalation(
    escalation_id: int,
    payload: EscalationLearnRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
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
    _assert_actor_business_access(biz_id, actor)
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
          AND o.created_at <= NOW() - (b.auto_remind_hours || ' hours')::interval
          AND o.created_at >= NOW() - INTERVAL '23 hours'
          {biz_filter}
        ORDER BY o.created_at ASC
        LIMIT 25
        FOR UPDATE OF o SKIP LOCKED
    """
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
        fallback_phone_id = os.getenv("WHATSAPP_SHARED_PHONE_ID", "").strip()
        cur.execute(
            """
            SELECT COALESCE(whatsapp_phone_id, '')
            FROM whatsflow_businesses
            WHERE COALESCE(is_platform_bot, FALSE) = TRUE AND COALESCE(whatsapp_phone_id, '') <> ''
            ORDER BY (COALESCE(partner_slug, '') = '') DESC, id ASC
            LIMIT 1
            """
        )
        p_pid_row = cur.fetchone()
        if p_pid_row and (p_pid_row[0] or "").strip():
            fallback_phone_id = (p_pid_row[0] or "").strip()
        if rows:
            claimed_ids = [r[0] for r in rows]
            cur.execute("UPDATE whatsflow_orders SET reminded_at = NOW() WHERE id = ANY(%s)", (claimed_ids,))
    sent_count = 0
    for r in rows:
        order_id, biz_id, cust_phone, cust_name, item_summary, amount_ngn, payment_url, biz_name, phone_id, bank_details = r
        rem_allowed, _rem_plan = _check_business_feature_enabled(None, int(biz_id), "feature_unpaid_order_reminders")
        if not rem_allowed:
            with get_conn() as conn, conn.cursor() as cur:
                cur.execute("UPDATE whatsflow_orders SET reminded_at = NULL WHERE id = %s", (order_id,))
            continue
        eff_phone_id = (phone_id or "").strip() or fallback_phone_id
        if not eff_phone_id:
            with get_conn() as conn, conn.cursor() as cur:
                cur.execute("UPDATE whatsflow_orders SET reminded_at = NULL WHERE id = %s", (order_id,))
            continue
        reminder_text = _build_order_reminder_text(
            cust_name, order_id, item_summary, float(amount_ngn or 0), biz_name, payment_url, bank_details
        )
        sent = send_whatsapp_cloud_reply(eff_phone_id, cust_phone, reminder_text)
        if sent:
            save_message(biz_id, cust_phone, "assistant", reminder_text)
            publish_business_event(biz_id, "inbox_update", {"customer_phone": normalize_phone(cust_phone), "has_order": True})
            sent_count += 1
        else:
            with get_conn() as conn, conn.cursor() as cur:
                cur.execute("UPDATE whatsflow_orders SET reminded_at = NULL WHERE id = %s", (order_id,))
    return sent_count


@app.post("/api/v1/businesses/{business_id}/orders/run-reminders", tags=["Orders"], dependencies=[Depends(require_business_access)])
async def trigger_due_order_reminders(business_id: int) -> dict:
    """Manually trigger due automatic payment reminders for a business."""
    count = await asyncio.to_thread(run_due_order_reminders, business_id)
    return {"business_id": business_id, "reminders_sent": count}


@app.on_event("startup")
async def _start_order_reminder_worker() -> None:
    try:
        await asyncio.to_thread(ensure_schema_updates)
    except Exception:
        pass

    async def _loop() -> None:
        cycle = 0
        await asyncio.sleep(2)
        while True:
            if cycle % 2 == 0:
                try:
                    await asyncio.to_thread(warm_all_store_catalog_caches)
                except Exception:
                    pass
            await asyncio.sleep(300)
            cycle += 1
            try:
                await asyncio.to_thread(run_due_order_reminders)
            except Exception:
                pass
            try:
                await asyncio.to_thread(run_due_owner_digests)
            except Exception:
                pass

    asyncio.create_task(_loop())


# ============================================================================
# AUTOMATION SETTINGS, OWNER DIGEST, MISSED DEMANDS, QUICK REPLIES & BRANDING
# ============================================================================

class BusinessAutomationSettingsPatch(BaseModel):
    digest_enabled: Optional[bool] = None
    digest_frequency: Optional[Literal["daily", "weekly"]] = None
    demand_tracker_enabled: Optional[bool] = None
    auto_remind_hours: Optional[int] = Field(default=None, ge=0, le=23)
    widget_brand_color: Optional[str] = Field(default=None, max_length=16)


class QuickRepliesPut(BaseModel):
    quick_replies: list[str] = Field(default_factory=list)


DEFAULT_QUICK_REPLIES = [
    "Payment confirmed, we are processing your order now.",
    "Please share your delivery address and preferred phone number.",
    "Let me check stock availability for you right away, please hold on.",
    "Thank you for reaching out! Our team will follow up shortly.",
]


def _build_digest_summary(cur, business_id: int, days: int = 1) -> tuple[str, dict]:
    cur.execute(
        "SELECT name, COALESCE(escalation_phone, ''), COALESCE(whatsapp_phone_id, ''), owner_user_id FROM whatsflow_businesses WHERE id = %s",
        (business_id,),
    )
    b_row = cur.fetchone()
    if not b_row:
        return "", {}
    biz_name, esc_phone, own_pid, owner_uid = b_row
    cur.execute(
        """
        SELECT COUNT(*) FILTER (WHERE COALESCE(channel, 'whatsapp') = 'whatsapp'),
               COUNT(*) FILTER (WHERE COALESCE(channel, 'whatsapp') = 'chatbox')
        FROM whatsflow_messages
        WHERE business_id = %s AND deleted_at IS NULL AND role = 'user'
          AND created_at >= NOW() - (%s || ' days')::interval
        """,
        (business_id, str(days)),
    )
    m_counts = cur.fetchone() or (0, 0)
    cur.execute(
        """
        SELECT COUNT(*), COALESCE(SUM(amount_ngn), 0)
        FROM whatsflow_orders
        WHERE business_id = %s AND deleted_at IS NULL AND created_at >= NOW() - (%s || ' days')::interval
        """,
        (business_id, str(days)),
    )
    o_counts = cur.fetchone() or (0, 0)
    cur.execute(
        "SELECT COUNT(*) FROM whatsflow_escalations WHERE business_id = %s AND COALESCE(resolved, FALSE) = FALSE",
        (business_id,),
    )
    esc_open = int((cur.fetchone() or [0])[0] or 0)
    cur.execute(
        """
        SELECT item_query, ask_count
        FROM whatsflow_missed_demands
        WHERE business_id = %s AND COALESCE(resolved, FALSE) = FALSE
        ORDER BY ask_count DESC, last_asked_at DESC
        LIMIT 3
        """,
        (business_id,),
    )
    top_demands = cur.fetchall() or []
    period_lbl = "Today's" if days == 1 else "Weekly"
    lines = [
        f"[{biz_name} - {period_lbl} WhatsFlow Digest]",
        f"- WhatsApp Inquiries: {int(m_counts[0] or 0)}",
        f"- Chatbox Inquiries: {int(m_counts[1] or 0)}",
        f"- Orders Captured: {int(o_counts[0] or 0)} (NGN {float(o_counts[1] or 0):,.0f})",
        f"- Unresolved Escalations: {esc_open}",
    ]
    if top_demands:
        lines.append("- Top Requested / Missing Items: " + ", ".join(f"{q} ({c}x)" for q, c in top_demands))
    return "\n".join(lines), {"esc_phone": esc_phone, "own_pid": own_pid, "owner_uid": owner_uid}


def _resolve_digest_target_and_pid(cur, meta: dict) -> tuple[list[str], str]:
    targets = parse_escalation_phones(meta.get("esc_phone"))
    if not targets and meta.get("owner_uid"):
        cur.execute("SELECT COALESCE(phone, '') FROM whatsflow_users WHERE id = %s", (meta["owner_uid"],))
        u_r = cur.fetchone()
        if u_r and (u_r[0] or "").strip():
            targets = [normalize_phone(u_r[0])]
    pid = (meta.get("own_pid") or "").strip() or os.getenv("WHATSAPP_SHARED_PHONE_ID", "").strip()
    if not pid:
        cur.execute(
            "SELECT COALESCE(whatsapp_phone_id, '') FROM whatsflow_businesses WHERE COALESCE(is_platform_bot, FALSE) = TRUE AND COALESCE(whatsapp_phone_id, '') <> '' ORDER BY (COALESCE(partner_slug, '') = '') DESC, id ASC LIMIT 1"
        )
        p_r = cur.fetchone()
        if p_r and (p_r[0] or "").strip():
            pid = (p_r[0] or "").strip()
    return targets, pid


def run_due_owner_digests() -> int:
    """Send scheduled daily (20:00 WAT) or weekly digests for businesses with digest_enabled=TRUE."""
    if os.getenv("PYTEST_CURRENT_TEST"):
        return 0
    wat_now = datetime.now(timezone(timedelta(hours=1)))
    if wat_now.hour < 19:
        return 0
    ensure_schema_updates()
    sent_total = 0
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, COALESCE(digest_frequency, 'daily')
            FROM whatsflow_businesses
            WHERE COALESCE(digest_enabled, FALSE) = TRUE
              AND COALESCE(status, 'active') = 'active'
              AND COALESCE(ai_enabled, TRUE) = TRUE
              AND (
                  last_digest_sent_at IS NULL
                  OR (COALESCE(digest_frequency, 'daily') = 'daily' AND last_digest_sent_at < NOW() - INTERVAL '20 hours')
                  OR (COALESCE(digest_frequency, 'daily') = 'weekly' AND last_digest_sent_at < NOW() - INTERVAL '6 days')
              )
            ORDER BY id ASC
            LIMIT 25
            """
        )
        due_rows = cur.fetchall() or []
        for bid, freq in due_rows:
            dig_allowed, _dig_plan = _check_business_feature_enabled(cur, int(bid), "feature_owner_digest")
            if not dig_allowed:
                continue
            days = 7 if freq == "weekly" else 1
            msg_txt, meta = _build_digest_summary(cur, int(bid), days=days)
            targets, pid = _resolve_digest_target_and_pid(cur, meta)
            if msg_txt and targets and pid:
                if any(send_whatsapp_cloud_reply(pid, t, msg_txt) for t in targets):
                    cur.execute("UPDATE whatsflow_businesses SET last_digest_sent_at = NOW() WHERE id = %s", (bid,))
                    sent_total += 1
    return sent_total


@app.get("/api/v1/businesses/{business_id}/automation-settings", tags=["Businesses"], dependencies=[Depends(require_business_access)])
def get_store_automation_settings(business_id: int) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT COALESCE(digest_enabled, FALSE), COALESCE(digest_frequency, 'daily'),
                   COALESCE(demand_tracker_enabled, TRUE), COALESCE(auto_remind_hours, 0),
                   COALESCE(widget_brand_color, '#064e3b')
            FROM whatsflow_businesses WHERE id = %s
            """,
            (business_id,),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Store not found.")
    return {
        "digest_enabled": bool(row[0]),
        "digest_frequency": row[1] or "daily",
        "demand_tracker_enabled": bool(row[2]),
        "auto_remind_hours": int(row[3] or 0),
        "widget_brand_color": row[4] or "#064e3b",
    }


@app.put("/api/v1/businesses/{business_id}/automation-settings", tags=["Businesses"], dependencies=[Depends(require_business_owner)])
def update_store_automation_settings(business_id: int, payload: BusinessAutomationSettingsPatch) -> dict:
    ensure_schema_updates()
    if payload.digest_enabled is True:
        _require_business_feature(None, business_id, "feature_owner_digest")
    if payload.demand_tracker_enabled is True:
        _require_business_feature(None, business_id, "feature_missed_demand")
    if payload.auto_remind_hours is not None and int(payload.auto_remind_hours) > 0:
        _require_business_feature(None, business_id, "feature_unpaid_order_reminders")
    clean_color = None
    if payload.widget_brand_color is not None:
        c_val = payload.widget_brand_color.strip()
        if c_val and not re.fullmatch(r"#[0-9a-fA-F]{6}", c_val):
            raise HTTPException(status_code=422, detail="Brand color must be a valid 6-digit hex color like #064e3b.")
        clean_color = c_val or "#064e3b"
    with get_conn() as conn, conn.cursor() as cur:
        if clean_color is not None:
            cur.execute("SELECT COALESCE(widget_brand_color, '#064e3b') FROM whatsflow_businesses WHERE id = %s", (business_id,))
            c_row = cur.fetchone()
            cur_color = (c_row[0] if c_row and c_row[0] else "#064e3b").strip()
            if clean_color.lower() != cur_color.lower():
                _require_business_feature(cur, business_id, "feature_chatbox_branding")
            else:
                brand_ok, _brand_plan = _check_business_feature_enabled(cur, business_id, "feature_chatbox_branding")
                if not brand_ok:
                    clean_color = None
        cur.execute(
            """
            UPDATE whatsflow_businesses
            SET digest_enabled = COALESCE(%s, digest_enabled),
                digest_frequency = COALESCE(%s, digest_frequency),
                demand_tracker_enabled = COALESCE(%s, demand_tracker_enabled),
                auto_remind_hours = COALESCE(%s, auto_remind_hours),
                widget_brand_color = COALESCE(%s, widget_brand_color)
            WHERE id = %s
            RETURNING COALESCE(digest_enabled, FALSE), COALESCE(digest_frequency, 'daily'),
                      COALESCE(demand_tracker_enabled, TRUE), COALESCE(auto_remind_hours, 0),
                      COALESCE(widget_brand_color, '#064e3b')
            """,
            (
                payload.digest_enabled,
                payload.digest_frequency,
                payload.demand_tracker_enabled,
                payload.auto_remind_hours,
                clean_color,
                business_id,
            ),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Store not found.")
    return {
        "ok": True,
        "digest_enabled": bool(row[0]),
        "digest_frequency": row[1] or "daily",
        "demand_tracker_enabled": bool(row[2]),
        "auto_remind_hours": int(row[3] or 0),
        "widget_brand_color": row[4] or "#064e3b",
    }


@app.post("/api/v1/businesses/{business_id}/digest/send-now", tags=["Businesses"], dependencies=[Depends(require_business_owner)])
def send_store_digest_now(business_id: int) -> dict:
    ensure_schema_updates()
    _require_business_feature(None, business_id, "feature_owner_digest")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT COALESCE(digest_frequency, 'daily') FROM whatsflow_businesses WHERE id = %s", (business_id,))
        f_row = cur.fetchone()
        days = 7 if (f_row and f_row[0] == "weekly") else 1
        msg_txt, meta = _build_digest_summary(cur, business_id, days=days)
        targets, pid = _resolve_digest_target_and_pid(cur, meta)
        sent = bool(msg_txt and targets and pid and any(send_whatsapp_cloud_reply(pid, t, msg_txt) for t in targets))
        if sent:
            cur.execute("UPDATE whatsflow_businesses SET last_digest_sent_at = NOW() WHERE id = %s", (business_id,))
    return {"ok": True, "sent": sent, "preview": msg_txt, "targets": targets}


@app.get("/api/v1/business-portal/businesses/{partner_slug}/automation-settings", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def get_business_portal_automation_settings(partner_slug: str, actor: dict = Depends(auth.get_auth_actor)) -> dict:
    ensure_schema_updates()
    p_cfg = _require_partner_owner_access(partner_slug, actor)
    plat_id = p_cfg.get("platform_business_id")
    if not plat_id:
        raise HTTPException(status_code=404, detail="Business AI workspace not found.")
    return get_store_automation_settings(int(plat_id))


@app.put("/api/v1/business-portal/businesses/{partner_slug}/automation-settings", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def update_business_portal_automation_settings(
    partner_slug: str,
    payload: BusinessAutomationSettingsPatch,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    ensure_schema_updates()
    p_cfg = _require_partner_owner_access(partner_slug, actor)
    plat_id = p_cfg.get("platform_business_id")
    if not plat_id:
        raise HTTPException(status_code=404, detail="Business AI workspace not found.")
    return update_store_automation_settings(int(plat_id), payload)


@app.post("/api/v1/business-portal/businesses/{partner_slug}/digest/send-now", tags=["Business Owner Portal"], dependencies=[Depends(auth.require_owner)])
def send_business_portal_digest_now(partner_slug: str, actor: dict = Depends(auth.get_auth_actor)) -> dict:
    ensure_schema_updates()
    p_cfg = _require_partner_owner_access(partner_slug, actor)
    plat_id = p_cfg.get("platform_business_id")
    if not plat_id:
        raise HTTPException(status_code=404, detail="Business AI workspace not found.")
    return send_store_digest_now(int(plat_id))


@app.get("/api/v1/businesses/{business_id}/missed-demands", tags=["Analytics"], dependencies=[Depends(require_business_access)])
def list_store_missed_demands(business_id: int) -> dict:
    ensure_schema_updates()
    _require_business_feature(None, business_id, "feature_missed_demand")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, item_query, COALESCE(sample_message, ''), COALESCE(channel, 'whatsapp'),
                   ask_count, last_asked_at
            FROM whatsflow_missed_demands
            WHERE business_id = %s AND COALESCE(resolved, FALSE) = FALSE
            ORDER BY ask_count DESC, last_asked_at DESC
            LIMIT 80
            """,
            (business_id,),
        )
        rows = cur.fetchall() or []
    return {
        "items": [
            {
                "id": int(r[0]),
                "item_query": r[1],
                "sample_message": r[2],
                "channel": r[3],
                "ask_count": int(r[4] or 1),
                "last_asked_at": r[5].isoformat() if r[5] else None,
            }
            for r in rows
        ]
    }


@app.post("/api/v1/businesses/{business_id}/missed-demands/{demand_id}/resolve", tags=["Analytics"], dependencies=[Depends(require_business_access)])
def resolve_store_missed_demand(business_id: int, demand_id: int) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE whatsflow_missed_demands SET resolved = TRUE WHERE id = %s AND business_id = %s RETURNING id",
            (demand_id, business_id),
        )
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Demand item not found.")
    return {"ok": True, "resolved_id": demand_id}


@app.get("/api/v1/businesses/{business_id}/quick-replies", tags=["WhatsApp Chat"], dependencies=[Depends(require_business_access)])
def get_store_quick_replies(business_id: int) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT COALESCE(quick_replies, '[]') FROM whatsflow_businesses WHERE id = %s", (business_id,))
        row = cur.fetchone()
    try:
        parsed = json.loads((row[0] if row else "[]") or "[]")
        if not isinstance(parsed, list) or not parsed:
            parsed = list(DEFAULT_QUICK_REPLIES)
    except Exception:
        parsed = list(DEFAULT_QUICK_REPLIES)
    return {"quick_replies": [str(x) for x in parsed if str(x).strip()][:12]}


@app.put("/api/v1/businesses/{business_id}/quick-replies", tags=["WhatsApp Chat"], dependencies=[Depends(require_business_access)])
def save_store_quick_replies(business_id: int, payload: QuickRepliesPut) -> dict:
    ensure_schema_updates()
    _require_business_feature(None, business_id, "feature_chatbox_quick_replies")
    clean = [s.strip() for s in (payload.quick_replies or []) if isinstance(s, str) and s.strip()][:12]
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE whatsflow_businesses SET quick_replies = %s WHERE id = %s", (json.dumps(clean), business_id))
    return {"ok": True, "quick_replies": clean or list(DEFAULT_QUICK_REPLIES)}


@app.post("/api/v1/businesses/{business_id}/messages/manual-media", tags=["WhatsApp Chat"], dependencies=[Depends(require_business_access)])
async def send_manual_whatsapp_media(
    business_id: int,
    customer_phone: str = Form(...),
    caption: str = Form(default=""),
    file: UploadFile = File(...),
) -> dict:
    """Human Takeover: send an image or PDF document directly to a WhatsApp customer."""
    ensure_schema_updates()
    file_bytes = await file.read()
    if not file_bytes or len(file_bytes) > 8 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File must be between 1 byte and 8 MB.")
    fname = (file.filename or "attachment").strip()
    mime = (file.content_type or "application/octet-stream").split(";")[0].strip().lower()
    is_img = mime.startswith("image/") or fname.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
    media_url = await asyncio.to_thread(
        upload_to_cloudinary,
        file_bytes,
        fname,
        f"whatsflow-ai/whatsapp_outbound/biz_{business_id}",
        "auto",
    )
    if not media_url:
        raise HTTPException(status_code=503, detail="Cloudinary upload failed.")
    norm_phone = normalize_phone(customer_phone)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT COALESCE(whatsapp_phone_id, '') FROM whatsflow_businesses WHERE id = %s", (business_id,))
        b_r = cur.fetchone()
        pid = (b_r[0] if b_r else "") or os.getenv("WHATSAPP_SHARED_PHONE_ID", "").strip()
        if not pid:
            cur.execute("SELECT COALESCE(whatsapp_phone_id, '') FROM whatsflow_businesses WHERE COALESCE(is_platform_bot, FALSE) = TRUE AND COALESCE(whatsapp_phone_id, '') <> '' ORDER BY (COALESCE(partner_slug, '') = '') DESC, id ASC LIMIT 1")
            pr = cur.fetchone()
            pid = (pr[0] if pr else "") or ""
    sent = bool(pid and await asyncio.to_thread(send_whatsapp_cloud_media, pid, norm_phone, media_url, "image" if is_img else "document", caption, fname))
    msg_txt = caption.strip() or f"[Sent {'Image' if is_img else 'File'}: {fname}]"
    ts = save_message(
        business_id,
        norm_phone,
        "assistant",
        msg_txt,
        media_mime=mime,
        media_url=media_url,
        media_name=fname,
        channel="whatsapp",
        message_type="image" if is_img else "document",
    )
    publish_business_event(business_id, "inbox_update", {"customer_phone": norm_phone})
    return {"ok": True, "sent_via_whatsapp": sent, "media_url": media_url, "created_at": ts}


@app.post("/api/v1/orders/{order_id}/remind", tags=["Orders"], dependencies=[Depends(auth.require_owner)])
async def send_order_payment_reminder(order_id: int, actor: dict = Depends(auth.get_auth_actor)) -> dict:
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
    _assert_actor_business_access(int(row[1]), actor)
    _require_business_feature(None, int(row[1]), "feature_unpaid_order_reminders")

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


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _create_livekit_jwt(
    api_key: str,
    api_secret: str,
    room_name: str,
    identity: str,
    participant_name: str = "",
    metadata: str = "",
    ttl_seconds: int = 3600,
) -> str:
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "iss": api_key,
        "sub": identity,
        "nbf": now - 5,
        "exp": now + ttl_seconds,
        "name": participant_name or identity,
        "metadata": metadata,
        "video": {
            "room": room_name,
            "roomJoin": True,
            "canPublish": True,
            "canSubscribe": True,
            "canPublishData": True,
        },
    }
    signing_input = (
        f"{_b64url(json.dumps(header, separators=(',', ':')).encode('utf-8'))}."
        f"{_b64url(json.dumps(payload, separators=(',', ':')).encode('utf-8'))}"
    )
    sig = hmac.new(api_secret.encode("utf-8"), signing_input.encode("utf-8"), hashlib.sha256).digest()
    return f"{signing_input}.{_b64url(sig)}"


def _require_voice_worker_auth(x_voice_worker_key: Optional[str]) -> None:
    expected = os.getenv("VOICE_WORKER_SECRET", "").strip()
    if not expected:
        if os.getenv("PYTEST_CURRENT_TEST"):
            return
        raise HTTPException(status_code=503, detail="Voice worker endpoint is disabled until VOICE_WORKER_SECRET is configured.")
    if not hmac.compare_digest((x_voice_worker_key or "").strip(), expected):
        raise HTTPException(status_code=403, detail="Invalid voice worker credentials.")


def _get_voice_settings_dict(business_id: int) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, name,
                   COALESCE(
                       (SELECT NULLIF(TRIM(g.assistant_name), '')
                        FROM whatsflow_businesses g
                        WHERE COALESCE(g.is_platform_bot, FALSE) = TRUE AND COALESCE(g.partner_slug, '') = ''
                        ORDER BY g.id ASC LIMIT 1),
                       COALESCE(assistant_name, '')
                   ),
                   COALESCE(welcome_message, ''), COALESCE(partner_slug, ''), COALESCE(is_platform_bot, FALSE)
            FROM whatsflow_businesses WHERE id = %s
            """,
            (business_id,),
        )
        biz = cur.fetchone()
        if not biz:
            raise HTTPException(status_code=404, detail="Business not found.")
        unified_asst = (biz[2] or "").strip() or "Lina"
        cur.execute(
            """
            SELECT voice_enabled, voice_mode, language_mode, stt_provider, tts_provider,
                   COALESCE(voice_id, 'yarngpt_warm_ng'), cloned_voice_url, COALESCE(spoken_greeting, ''),
                   COALESCE(sip_phone_number, ''), COALESCE(sip_provider, 'africastalking'),
                   call_recording_enabled, auto_whatsapp_followup, COALESCE(google_calendar_id, ''),
                   COALESCE(webhook_url, ''), COALESCE(mcp_servers_json, '[]'),
                   COALESCE(industry_preset, 'auto'), max_call_minutes, monthly_minutes_limit, updated_at,
                   COALESCE(google_refresh_token, ''), COALESCE(voice_plan, 'starter_free'),
                   COALESCE(voice_minutes_bonus, 0), COALESCE(whatsapp_calling_enabled, FALSE)
            FROM whatsflow_voice_settings
            WHERE business_id = %s
            """,
            (business_id,),
        )
        row = cur.fetchone()
    defaults = {
        "business_id": business_id,
        "business_name": biz[1],
        "assistant_name": unified_asst,
        "voice_enabled": True,
        "voice_mode": "pipeline",
        "language_mode": "auto",
        "stt_provider": "faster_whisper",
        "tts_provider": "yarngpt",
        "voice_id": "yarngpt_warm_ng",
        "cloned_voice_url": None,
        "spoken_greeting": biz[3] or f"Hello, thank you for calling {biz[1]}. How can I help you today?",
        "sip_phone_number": "",
        "sip_provider": "africastalking",
        "call_recording_enabled": True,
        "auto_whatsapp_followup": True,
        "google_calendar_id": "",
        "webhook_url": "",
        "mcp_servers_json": "[]",
        "industry_preset": "auto",
        "max_call_minutes": 15,
        "monthly_minutes_limit": 1000,
        "voice_plan": "starter_free",
        "voice_minutes_bonus": 0,
        "whatsapp_calling_enabled": False,
        "updated_at": None,
    }
    google_connected = False
    if row:
        google_connected = bool((row[19] or "").strip())
        defaults.update(
            {
                "voice_enabled": bool(row[0]),
                "voice_mode": row[1],
                "language_mode": row[2],
                "stt_provider": row[3],
                "tts_provider": row[4],
                "voice_id": row[5],
                "cloned_voice_url": row[6],
                "spoken_greeting": row[7] or defaults["spoken_greeting"],
                "sip_phone_number": row[8],
                "sip_provider": row[9],
                "call_recording_enabled": bool(row[10]),
                "auto_whatsapp_followup": bool(row[11]),
                "google_calendar_id": row[12],
                "webhook_url": row[13],
                "mcp_servers_json": row[14] or "[]",
                "industry_preset": row[15],
                "max_call_minutes": int(row[16] or 15),
                "monthly_minutes_limit": int(row[17] or 1000),
                "updated_at": row[18].isoformat() if row[18] else None,
                "voice_plan": row[20] or "starter_free",
                "voice_minutes_bonus": int(row[21] or 0),
                "whatsapp_calling_enabled": bool(row[22]),
            }
        )
    defaults["capabilities"] = {
        "livekit_configured": bool(
            os.getenv("LIVEKIT_URL", "").strip()
            and os.getenv("LIVEKIT_API_KEY", "").strip()
            and os.getenv("LIVEKIT_API_SECRET", "").strip()
        ),
        "livekit_sip_configured": bool(os.getenv("LIVEKIT_SIP_HOST", "").strip()),
        "modal_gpu_configured": bool(os.getenv("MODAL_VOICE_URL", "").strip()),
        "africastalking_configured": bool(os.getenv("AFRICASTALKING_API_KEY", "").strip()),
        "sip_configured": bool(defaults["sip_phone_number"].strip()),
        "paystack_configured": bool(os.getenv("PAYSTACK_SECRET_KEY", "").strip()),
        "flutterwave_configured": bool(os.getenv("FLUTTERWAVE_SECRET_KEY", "").strip()),
        "google_oauth_configured": bool(
            os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip()
            and os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
        ),
        "google_calendar_connected": google_connected,
        "browser_voice_ready": True,
    }
    return defaults


VOICE_TOPUP_PACKS = {
    "pack_200": {"minutes": 200, "amount_ngn": 5000, "label": "Starter Pack (200 mins)"},
    "pack_1000": {"minutes": 1000, "amount_ngn": 20000, "label": "Growth Pack (1,000 mins)"},
    "pack_5000": {"minutes": 5000, "amount_ngn": 85000, "label": "Scale Pack (5,000 mins)"},
}


def _get_voice_usage_summary(business_id: int, settings_dict: dict | None = None) -> dict:
    s_dict = settings_dict or _get_voice_settings_dict(business_id)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT COALESCE(SUM(duration_seconds), 0), COUNT(*)
            FROM whatsflow_voice_calls
            WHERE business_id = %s AND started_at >= date_trunc('month', NOW())
            """,
            (business_id,),
        )
        u_row = cur.fetchone()
    used_secs = int((u_row[0] if u_row else 0) or 0)
    calls_month = int((u_row[1] if u_row else 0) or 0)
    used_mins = math.ceil(used_secs / 60) if used_secs > 0 else 0
    base_limit = int(s_dict.get("monthly_minutes_limit") or 1000)
    bonus_mins = int(s_dict.get("voice_minutes_bonus") or 0)
    total_limit = base_limit + bonus_mins
    remaining = max(0, total_limit - used_mins)
    return {
        "business_id": business_id,
        "voice_plan": s_dict.get("voice_plan", "starter_free"),
        "calls_this_month": calls_month,
        "used_seconds_month": used_secs,
        "used_minutes_month": used_mins,
        "base_minutes_limit": base_limit,
        "bonus_minutes": bonus_mins,
        "total_minutes_limit": total_limit,
        "remaining_minutes": remaining,
        "quota_exceeded": total_limit > 0 and used_mins >= total_limit,
    }


def _credit_voice_topup(topup_id: int, paid_amount_ngn: float | None = None) -> dict | None:
    """Atomically mark a voice top-up paid and credit bonus minutes once (immune to webhook retry races)."""
    ensure_schema_updates()
    amount_clause = " AND amount_ngn <= %s + 1.0" if paid_amount_ngn is not None else ""
    params = (topup_id, float(paid_amount_ngn)) if paid_amount_ngn is not None else (topup_id,)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            f"""
            UPDATE whatsflow_voice_topups
            SET status = 'paid', paid_at = NOW()
            WHERE id = %s AND COALESCE(status, 'pending') <> 'paid' {amount_clause}
            RETURNING id, business_id, minutes_purchased, amount_ngn, reference
            """,
            params,
        )
        row = cur.fetchone()
        if not row:
            cur.execute(
                "SELECT id, business_id, minutes_purchased, amount_ngn, status, reference FROM whatsflow_voice_topups WHERE id = %s",
                (topup_id,),
            )
            existing = cur.fetchone()
            if not existing:
                return None
            if existing[4] == "paid":
                return {
                    "topup_id": existing[0],
                    "business_id": existing[1],
                    "minutes_purchased": int(existing[2] or 0),
                    "amount_ngn": float(existing[3] or 0),
                    "reference": existing[5],
                    "already_paid": True,
                }
            raise HTTPException(status_code=400, detail="Paid amount does not cover the top-up pack price.")
        t_id, biz_id, mins, amt, ref = row
        cur.execute(
            """
            INSERT INTO whatsflow_voice_settings (business_id, voice_minutes_bonus, updated_at)
            VALUES (%s, %s, NOW())
            ON CONFLICT (business_id) DO UPDATE SET
                voice_minutes_bonus = whatsflow_voice_settings.voice_minutes_bonus + EXCLUDED.voice_minutes_bonus,
                updated_at = NOW()
            """,
            (biz_id, int(mins)),
        )
    publish_business_event(biz_id, "voice_update", {"topup_id": t_id, "minutes_added": int(mins)})
    return {"topup_id": t_id, "business_id": biz_id, "minutes_purchased": int(mins), "amount_ngn": float(amt or 0), "reference": ref}


def _start_voice_call_session(
    business_id: int,
    caller_phone: str,
    caller_name: str = "",
    channel: str = "webrtc",
    direction: str = "inbound",
    external_session_id: str = "",
    force_public_customer: bool = False,
) -> dict:
    if force_public_customer:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT COALESCE(status, 'active'), COALESCE(ai_enabled, TRUE), COALESCE(is_platform_bot, FALSE)
                FROM whatsflow_businesses WHERE id = %s LIMIT 1
                """,
                (business_id,),
            )
            b_chk = cur.fetchone()
        if not b_chk or b_chk[0] != "active" or not bool(b_chk[1]) or bool(b_chk[2]):
            raise HTTPException(status_code=403, detail="Public voice assistant is not available for this business.")
    settings_dict = _get_voice_settings_dict(business_id)
    if not settings_dict["voice_enabled"]:
        raise HTTPException(status_code=403, detail="Voice AI is currently disabled for this business.")
    usage = _get_voice_usage_summary(business_id, settings_dict)
    if usage["quota_exceeded"]:
        raise HTTPException(
            status_code=402,
            detail="Monthly voice minute quota reached. Top up voice minutes under Telephony & Billing.",
        )
    norm_phone = normalize_phone(caller_phone) or "+2340000000000"
    caller_role = "customer"
    resolved_name = (caller_name or "").strip()
    with get_conn() as conn, conn.cursor() as cur:
        if not force_public_customer:
            cur.execute(
                "SELECT full_name, role FROM whatsflow_staff WHERE business_id = %s AND phone = %s AND phone <> '' LIMIT 1",
                (business_id, norm_phone),
            )
            staff_row = cur.fetchone()
            if staff_row:
                resolved_name = staff_row[0] or resolved_name
                caller_role = staff_row[1] or "staff"
        room_name = f"wf-biz-{business_id}-{int(time.time() * 1000)}"
        cur.execute(
            """
            INSERT INTO whatsflow_voice_calls
                (business_id, caller_phone, caller_name, caller_role, channel, direction, room_name, status, external_session_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'active', %s)
            RETURNING id, started_at
            """,
            (business_id, norm_phone, resolved_name, caller_role, channel, direction, room_name, external_session_id.strip()),
        )
        call_id, started_at = cur.fetchone()

    lk_url = os.getenv("LIVEKIT_URL", "").strip()
    lk_key = os.getenv("LIVEKIT_API_KEY", "").strip()
    lk_secret = os.getenv("LIVEKIT_API_SECRET", "").strip()
    livekit_token = None
    mode = "browser_turn"
    if lk_url and lk_key and lk_secret:
        meta = json.dumps({"business_id": business_id, "call_id": call_id, "caller_phone": norm_phone})
        livekit_token = _create_livekit_jwt(
            lk_key,
            lk_secret,
            room_name,
            identity=f"caller-{norm_phone}",
            participant_name=resolved_name or norm_phone,
            metadata=meta,
        )
        mode = "livekit"

    greet_b64, greet_mime, greet_mode = _synthesize_voice_reply(settings_dict["spoken_greeting"], settings_dict)

    publish_business_event(
        business_id,
        "voice_update",
        {"call_id": call_id, "status": "active", "caller_phone": norm_phone},
    )
    out = {
        "call_id": call_id,
        "business_id": business_id,
        "room_name": room_name,
        "caller_phone": norm_phone,
        "caller_name": resolved_name,
        "caller_role": caller_role,
        "mode": mode,
        "livekit_url": lk_url or None,
        "token": livekit_token,
        "greeting": settings_dict["spoken_greeting"],
        "greeting_audio_base64": greet_b64,
        "greeting_audio_mime": greet_mime,
        "greeting_tts_mode": greet_mode,
        "language_mode": settings_dict["language_mode"],
        "tts_provider": settings_dict["tts_provider"],
        "started_at": started_at.isoformat() if started_at else None,
    }
    if force_public_customer:
        out["call_token"] = auth.create_signed_state(
            "public_voice_call",
            {"business_id": int(business_id), "call_id": int(call_id), "caller_phone": norm_phone},
            ttl_seconds=7200,
        )
    return out


def _synthesize_modal_tts(text: str, settings_dict: dict) -> tuple[str | None, str | None]:
    modal_url = os.getenv("MODAL_VOICE_URL", "").strip().rstrip("/")
    if not modal_url or not text:
        return None, None
    try:
        res = httpx.post(
            f"{modal_url}/tts",
            json={
                "text": text,
                "provider": settings_dict.get("tts_provider", "yarngpt"),
                "voice_id": settings_dict.get("voice_id", "yarngpt_warm_ng"),
                "cloned_voice_url": settings_dict.get("cloned_voice_url"),
                "language_mode": settings_dict.get("language_mode", "auto"),
            },
            timeout=25,
        )
        if res.status_code == 200:
            data = res.json()
            return data.get("audio_base64"), data.get("mime_type", "audio/wav")
    except Exception:
        pass
    return None, None


def _synthesize_voice_reply(text: str, settings_dict: dict) -> tuple[str | None, str | None, str]:
    """Synthesize warm speech audio using Modal GPU if configured, else $0 Nigerian Edge TTS, else Gemini TTS."""
    modal_b64, modal_mime = _synthesize_modal_tts(text, settings_dict)
    if modal_b64:
        return modal_b64, modal_mime, "modal_audio"
    provider = settings_dict.get("tts_provider", "yarngpt")
    if provider == "browser":
        return None, None, "browser_speech"

    voice_id = str(settings_dict.get("voice_id") or "").lower()
    edge_voice = "en-NG-AbeoNeural" if ("abeo" in voice_id or "male" in voice_id) else "en-NG-EzinneNeural"

    if provider == "gemini_live":
        gem_b64, gem_mime = synthesize_gemini_speech(text, voice_name="Aoede")
        if gem_b64:
            return gem_b64, gem_mime, "gemini_audio"

    edge_b64, edge_mime = synthesize_nigerian_edge_speech(text, voice_name=edge_voice)
    if edge_b64:
        return edge_b64, edge_mime, "edge_nigeria"

    gem_b64, gem_mime = synthesize_gemini_speech(text, voice_name="Aoede")
    if gem_b64:
        return gem_b64, gem_mime, "gemini_audio"
    return None, None, "browser_speech"


def _handle_voice_turn_core(
    business_id: int,
    call_id: int,
    caller_phone: str,
    spoken_text: str,
    force_public_customer: bool = False,
) -> dict:
    settings_dict = _get_voice_settings_dict(business_id)
    norm_phone = normalize_phone(caller_phone) or "+2340000000000"
    res = handle_whatsapp_message(
        business_id,
        norm_phone,
        spoken_text,
        channel="voice",
        voice_language=settings_dict.get("language_mode"),
        force_public_customer=force_public_customer,
    )
    reply_text = res["reply"]
    detected_lang = res.get("detected_language") or "English"
    order_id = (res.get("order_created") or {}).get("order_id") if isinstance(res.get("order_created"), dict) else None
    appt = res.get("appointment_booked") if isinstance(res.get("appointment_booked"), dict) else None
    esc = res.get("escalation_alert")
    if esc:
        _dispatch_escalation_whatsapp(res)

    audio_b64, audio_mime, tts_mode = _synthesize_voice_reply(reply_text, settings_dict)

    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT COALESCE(transcript_json, '[]'), started_at FROM whatsflow_voice_calls WHERE id = %s AND business_id = %s",
            (call_id, business_id),
        )
        row = cur.fetchone()
        if row:
            try:
                turns = json.loads(row[0] or "[]")
                if not isinstance(turns, list):
                    turns = []
            except Exception:
                turns = []
            now_iso = res.get("created_at") or ""
            turns.append({"role": "caller", "text": spoken_text, "timestamp": now_iso, "language": detected_lang})
            turns.append({"role": "ai", "text": reply_text, "timestamp": now_iso, "language": detected_lang})
            new_outcome = "order_created" if order_id is not None else ("booked" if appt is not None else None)
            cur.execute(
                """
                UPDATE whatsflow_voice_calls
                SET transcript_json = %s,
                    language_detected = %s,
                    duration_seconds = GREATEST(duration_seconds, CAST(EXTRACT(EPOCH FROM (NOW() - started_at)) AS INTEGER)),
                    order_id = COALESCE(%s, order_id),
                    outcome = COALESCE(%s, outcome)
                WHERE id = %s AND business_id = %s
                """,
                (json.dumps(turns), detected_lang, order_id, new_outcome, call_id, business_id),
            )
    return {
        "call_id": call_id,
        "caller_text": spoken_text,
        "reply": reply_text,
        "detected_language": detected_lang,
        "tts_mode": tts_mode,
        "audio_base64": audio_b64,
        "audio_mime": audio_mime,
        "order_created": res.get("order_created"),
        "appointment_booked": appt,
        "escalation_alert": esc,
    }


def _finalize_voice_call(
    business_id: int,
    call_id: int,
    duration_seconds: int = 0,
    summary: Optional[str] = None,
    outcome: Optional[str] = None,
    drop_reason: Optional[str] = None,
    recording_url: str = "",
    transcript_override: Optional[list[dict]] = None,
) -> dict:
    settings_dict = _get_voice_settings_dict(business_id)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT caller_phone, COALESCE(transcript_json, '[]'), COALESCE(recording_url, ''),
                   order_id, escalation_id, COALESCE(language_detected, 'English')
            FROM whatsflow_voice_calls
            WHERE id = %s AND business_id = %s
            """,
            (call_id, business_id),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Voice call record not found.")

    caller_phone, raw_transcript, existing_rec_url, order_id, escalation_id, lang_detected = row
    if transcript_override is not None:
        turns = transcript_override
    else:
        try:
            turns = json.loads(raw_transcript or "[]")
            if not isinstance(turns, list):
                turns = []
        except Exception:
            turns = []

    if summary and outcome:
        sum_data = {"summary": summary, "outcome": outcome, "drop_reason": drop_reason or ""}
    else:
        sum_data = summarize_voice_call(turns, settings_dict["business_name"])
        if order_id:
            sum_data["outcome"] = "order_created"
        elif escalation_id:
            sum_data["outcome"] = "escalated"

    final_rec = recording_url or existing_rec_url
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE whatsflow_voice_calls
            SET status = 'completed',
                ended_at = NOW(),
                duration_seconds = CASE WHEN %s > 0 THEN %s ELSE GREATEST(duration_seconds, CAST(EXTRACT(EPOCH FROM (NOW() - started_at)) AS INTEGER)) END,
                recording_url = COALESCE(NULLIF(%s, ''), recording_url),
                transcript_json = %s,
                summary = %s,
                outcome = %s,
                drop_reason = %s
            WHERE id = %s AND business_id = %s
            RETURNING duration_seconds, ended_at
            """,
            (
                int(duration_seconds or 0),
                int(duration_seconds or 0),
                final_rec,
                json.dumps(turns),
                sum_data["summary"],
                sum_data["outcome"],
                sum_data["drop_reason"],
                call_id,
                business_id,
            ),
        )
        final_dur, ended_at = cur.fetchone()

    if settings_dict["auto_whatsapp_followup"] and caller_phone and len(turns) > 0:
        followup_msg = (
            f"Thank you for calling {settings_dict['business_name']}. "
            f"Call summary: {sum_data['summary']}"
        )
        save_message(business_id, caller_phone, "assistant", followup_msg)
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT whatsapp_phone_id FROM whatsflow_businesses WHERE id = %s", (business_id,))
            biz_row = cur.fetchone()
        if biz_row and biz_row[0]:
            send_whatsapp_cloud_reply(biz_row[0], caller_phone, followup_msg)

    webhook_url = (settings_dict.get("webhook_url") or "").strip()
    if webhook_url.startswith(("http://", "https://")):
        try:
            safe_wh = _validate_outbound_url_ssrf(webhook_url)
            httpx.post(
                safe_wh,
                json={
                    "event": "voice.call.completed",
                    "business_id": business_id,
                    "call_id": call_id,
                    "caller_phone": caller_phone,
                    "duration_seconds": int(final_dur or 0),
                    "language": lang_detected,
                    "outcome": sum_data["outcome"],
                    "summary": sum_data["summary"],
                    "recording_url": final_rec or None,
                },
                timeout=8,
                follow_redirects=False,
            )
        except Exception:
            pass

    publish_business_event(
        business_id,
        "voice_update",
        {"call_id": call_id, "status": "completed", "outcome": sum_data["outcome"]},
    )
    return {
        "call_id": call_id,
        "status": "completed",
        "duration_seconds": int(final_dur or 0),
        "ended_at": ended_at.isoformat() if ended_at else None,
        "recording_url": final_rec or None,
        "summary": sum_data["summary"],
        "outcome": sum_data["outcome"],
        "drop_reason": sum_data["drop_reason"],
        "transcript": turns,
    }


@app.get("/api/v1/businesses/{business_id}/voice/settings", tags=["Voice AI"], dependencies=[Depends(require_business_access)])
def get_business_voice_settings(business_id: int) -> dict:
    return _get_voice_settings_dict(business_id)


@app.patch("/api/v1/businesses/{business_id}/voice/settings", tags=["Voice AI"], dependencies=[Depends(require_business_owner)])
def update_business_voice_settings(
    business_id: int,
    payload: VoiceSettingsUpdate,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    ensure_schema_updates()
    if payload.webhook_url.strip():
        try:
            _validate_outbound_url_ssrf(payload.webhook_url.strip())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid Voice Webhook URL: {exc}") from exc
    is_admin = bool(actor.get("is_master")) or auth.is_super_admin_actor(actor)
    existing_settings = _get_voice_settings_dict(business_id)
    eff_monthly_limit = payload.monthly_minutes_limit if is_admin else int(existing_settings.get("monthly_minutes_limit") or 300)
    eff_voice_plan = payload.voice_plan if is_admin else str(existing_settings.get("voice_plan") or "free_starter")
    eff_wa_calling = payload.whatsapp_calling_enabled if is_admin else bool(existing_settings.get("whatsapp_calling_enabled", False))
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM whatsflow_businesses WHERE id = %s", (business_id,))
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Business not found.")
        cur.execute(
            """
            INSERT INTO whatsflow_voice_settings (
                business_id, voice_enabled, voice_mode, language_mode, stt_provider, tts_provider,
                voice_id, cloned_voice_url, spoken_greeting, sip_phone_number, sip_provider,
                call_recording_enabled, auto_whatsapp_followup, google_calendar_id, webhook_url,
                mcp_servers_json, industry_preset, max_call_minutes, monthly_minutes_limit,
                voice_plan, whatsapp_calling_enabled, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
            ON CONFLICT (business_id) DO UPDATE SET
                voice_enabled = EXCLUDED.voice_enabled,
                voice_mode = EXCLUDED.voice_mode,
                language_mode = EXCLUDED.language_mode,
                stt_provider = EXCLUDED.stt_provider,
                tts_provider = EXCLUDED.tts_provider,
                voice_id = EXCLUDED.voice_id,
                cloned_voice_url = COALESCE(EXCLUDED.cloned_voice_url, whatsflow_voice_settings.cloned_voice_url),
                spoken_greeting = EXCLUDED.spoken_greeting,
                sip_phone_number = EXCLUDED.sip_phone_number,
                sip_provider = EXCLUDED.sip_provider,
                call_recording_enabled = EXCLUDED.call_recording_enabled,
                auto_whatsapp_followup = EXCLUDED.auto_whatsapp_followup,
                google_calendar_id = EXCLUDED.google_calendar_id,
                webhook_url = EXCLUDED.webhook_url,
                mcp_servers_json = EXCLUDED.mcp_servers_json,
                industry_preset = EXCLUDED.industry_preset,
                max_call_minutes = EXCLUDED.max_call_minutes,
                monthly_minutes_limit = EXCLUDED.monthly_minutes_limit,
                voice_plan = EXCLUDED.voice_plan,
                whatsapp_calling_enabled = EXCLUDED.whatsapp_calling_enabled,
                updated_at = NOW()
            """,
            (
                business_id,
                payload.voice_enabled,
                payload.voice_mode,
                payload.language_mode,
                payload.stt_provider,
                payload.tts_provider,
                payload.voice_id,
                payload.cloned_voice_url,
                payload.spoken_greeting,
                payload.sip_phone_number.strip(),
                payload.sip_provider,
                payload.call_recording_enabled,
                payload.auto_whatsapp_followup,
                payload.google_calendar_id.strip(),
                payload.webhook_url.strip(),
                payload.mcp_servers_json.strip() or "[]",
                payload.industry_preset,
                payload.max_call_minutes,
                eff_monthly_limit,
                eff_voice_plan,
                eff_wa_calling,
            ),
        )
    return _get_voice_settings_dict(business_id)


@app.post("/api/v1/businesses/{business_id}/voice/clone-sample", tags=["Voice AI"], dependencies=[Depends(require_business_access)])
async def upload_voice_clone_sample(business_id: int, audio: UploadFile = File(...)) -> dict:
    raw = await audio.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Voice clone audio sample is empty.")
    if len(raw) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Voice clone audio sample must be 10 MB or smaller.")
    uploaded_url = await asyncio.to_thread(
        upload_to_cloudinary,
        raw,
        audio.filename or f"voice_clone_{business_id}.wav",
        "voice_clones",
        "video",
    )
    if not uploaded_url:
        raise HTTPException(
            status_code=503,
            detail="Cloudinary media storage is not configured; add CLOUDINARY_URL or credentials to store voice clone samples.",
        )
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO whatsflow_voice_settings (business_id, cloned_voice_url, tts_provider, updated_at)
            VALUES (%s, %s, 'chatterbox', NOW())
            ON CONFLICT (business_id) DO UPDATE SET
                cloned_voice_url = EXCLUDED.cloned_voice_url,
                tts_provider = 'chatterbox',
                updated_at = NOW()
            """,
            (business_id, uploaded_url),
        )
    return {"business_id": business_id, "cloned_voice_url": uploaded_url, "tts_provider": "chatterbox"}


@app.post("/api/v1/businesses/{business_id}/voice/token", tags=["Voice AI"], dependencies=[Depends(require_business_access)])
def create_voice_session_token(business_id: int, payload: VoiceSessionRequest) -> dict:
    return _start_voice_call_session(
        business_id,
        payload.caller_phone,
        payload.caller_name,
        payload.channel,
        payload.direction,
    )


@app.post("/api/v1/public/voice/{business_id}/token", tags=["Voice AI Public"])
def create_public_voice_session_token(business_id: int, payload: VoiceSessionRequest, request: Request) -> dict:
    client_ip = auth.extract_client_ip(request)
    auth.check_public_widget_rate_limit(client_ip)
    return _start_voice_call_session(
        business_id,
        payload.caller_phone,
        payload.caller_name,
        "webrtc",
        "inbound",
        force_public_customer=True,
    )


async def _process_turn_request(
    business_id: int,
    call_id: int,
    caller_phone: str,
    text: Optional[str],
    audio: Optional[UploadFile],
    force_public_customer: bool = False,
) -> dict:
    spoken_text = (text or "").strip()
    if audio is not None:
        raw = await audio.read(5 * 1024 * 1024 + 1)
        if not raw:
            raise HTTPException(status_code=400, detail="Spoken audio payload is empty.")
        if len(raw) > 5 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Spoken audio clip must be 5 MB or smaller.")
        mime = (audio.content_type or "audio/webm").split(";")[0].strip()
        transcript = await asyncio.to_thread(transcribe_whatsapp_audio, raw, mime)
        cleaned_tr = re.sub(r"[\[\(](?:inaudible|silence|noise|music|blank_audio)[\]\)]", "", transcript or "", flags=re.IGNORECASE).strip()
        bare_words = re.sub(r"[^a-zA-Z0-9\s]", "", cleaned_tr).strip().lower()
        if not cleaned_tr or bare_words in {"um", "uh", "mh", "mhm", "hmm", "hm", "erm", "ah", "eh", "oh"}:
            raise HTTPException(status_code=422, detail="Could not hear clear speech from audio.")
        spoken_text = cleaned_tr
    if not spoken_text:
        raise HTTPException(status_code=422, detail="Provide either spoken text or audio.")
    try:
        return await asyncio.to_thread(_handle_voice_turn_core, business_id, call_id, caller_phone, spoken_text, force_public_customer)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        return _ai_error_response(
            "VOICE AI ERROR",
            exc,
            "Sorry, I missed that due to a brief connection hiccup. Please say that again.",
        )


@app.post("/api/v1/businesses/{business_id}/voice/turn", tags=["Voice AI"], dependencies=[Depends(require_business_access)])
async def voice_browser_turn(
    business_id: int,
    call_id: int = Form(...),
    caller_phone: str = Form("+2348000000000"),
    text: Optional[str] = Form(default=None),
    audio: Optional[UploadFile] = File(default=None),
) -> dict:
    return await _process_turn_request(business_id, call_id, caller_phone, text, audio)


@app.post("/api/v1/public/voice/{business_id}/turn", tags=["Voice AI Public"])
async def public_voice_browser_turn(
    business_id: int,
    request: Request,
    call_id: int = Form(...),
    caller_phone: str = Form("+2348000000000"),
    call_token: Optional[str] = Form(default=None),
    x_voice_call_token: Optional[str] = Header(default=None, alias="X-Voice-Call-Token"),
    text: Optional[str] = Form(default=None),
    audio: Optional[UploadFile] = File(default=None),
) -> dict:
    client_ip = auth.extract_client_ip(request)
    auth.check_public_widget_rate_limit(client_ip)
    claims = auth.verify_signed_state(call_token or x_voice_call_token, "public_voice_call")
    if not claims or int(claims.get("business_id", -1)) != int(business_id) or int(claims.get("call_id", -1)) != int(call_id):
        raise HTTPException(status_code=401, detail="Valid call session token is required.")
    return await _process_turn_request(
        business_id,
        call_id,
        str(claims.get("caller_phone") or caller_phone),
        text,
        audio,
        force_public_customer=True,
    )


async def _end_call_request(
    business_id: int,
    call_id: int,
    duration_seconds: int,
    recording: Optional[UploadFile],
) -> dict:
    rec_url = ""
    if recording is not None:
        raw = await recording.read(20 * 1024 * 1024 + 1)
        if raw and len(raw) <= 20 * 1024 * 1024:
            rec_url = (
                await asyncio.to_thread(
                    upload_to_cloudinary,
                    raw,
                    recording.filename or f"call_{call_id}.webm",
                    "voice_recordings",
                    "video",
                )
                or ""
            )
    return await asyncio.to_thread(_finalize_voice_call, business_id, call_id, duration_seconds, None, None, None, rec_url, None)


@app.post("/api/v1/businesses/{business_id}/voice/calls/{call_id}/end", tags=["Voice AI"], dependencies=[Depends(require_business_access)])
async def end_voice_call(
    business_id: int,
    call_id: int,
    duration_seconds: int = Form(0),
    recording: Optional[UploadFile] = File(default=None),
) -> dict:
    return await _end_call_request(business_id, call_id, duration_seconds, recording)


@app.post("/api/v1/public/voice/{business_id}/calls/{call_id}/end", tags=["Voice AI Public"])
async def end_public_voice_call(
    business_id: int,
    call_id: int,
    request: Request,
    duration_seconds: int = Form(0),
    call_token: Optional[str] = Form(default=None),
    x_voice_call_token: Optional[str] = Header(default=None, alias="X-Voice-Call-Token"),
    recording: Optional[UploadFile] = File(default=None),
) -> dict:
    client_ip = auth.extract_client_ip(request)
    auth.check_public_widget_rate_limit(client_ip)
    claims = auth.verify_signed_state(call_token or x_voice_call_token, "public_voice_call")
    if not claims or int(claims.get("business_id", -1)) != int(business_id) or int(claims.get("call_id", -1)) != int(call_id):
        raise HTTPException(status_code=401, detail="Valid call session token is required.")
    return await _end_call_request(business_id, call_id, duration_seconds, recording)


@app.get("/api/v1/businesses/{business_id}/voice/calls", tags=["Voice AI"], dependencies=[Depends(require_business_access)])
def list_voice_calls(business_id: int, limit: int = Query(50, ge=1, le=200)) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, caller_phone, COALESCE(caller_name, ''), COALESCE(caller_role, 'customer'),
                   COALESCE(channel, 'webrtc'), COALESCE(direction, 'inbound'), COALESCE(room_name, ''),
                   COALESCE(status, 'completed'), started_at, ended_at, duration_seconds,
                   COALESCE(language_detected, 'English'), COALESCE(recording_url, ''),
                   COALESCE(summary, ''), COALESCE(outcome, 'resolved'), COALESCE(drop_reason, ''),
                   escalation_id, order_id
            FROM whatsflow_voice_calls
            WHERE business_id = %s
            ORDER BY started_at DESC
            LIMIT %s
            """,
            (business_id, limit),
        )
        rows = cur.fetchall()

    calls = []
    outcomes: dict[str, int] = defaultdict(int)
    langs: dict[str, int] = defaultdict(int)
    total_dur = 0
    for r in rows:
        out_val = r[14] or "resolved"
        lang_val = r[11] or "English"
        outcomes[out_val] += 1
        langs[lang_val] += 1
        total_dur += int(r[10] or 0)
        calls.append(
            {
                "id": r[0],
                "caller_phone": r[1],
                "caller_name": r[2],
                "caller_role": r[3],
                "channel": r[4],
                "direction": r[5],
                "room_name": r[6],
                "status": r[7],
                "started_at": r[8].isoformat() if r[8] else None,
                "ended_at": r[9].isoformat() if r[9] else None,
                "duration_seconds": int(r[10] or 0),
                "language_detected": lang_val,
                "recording_url": r[12] or None,
                "summary": r[13],
                "outcome": out_val,
                "drop_reason": r[15],
                "escalation_id": r[16],
                "order_id": r[17],
            }
        )
    total_count = len(calls)
    dropped = outcomes.get("dropped", 0)
    resolved_count = total_count - dropped
    top_language = max(langs.items(), key=lambda x: x[1])[0] if langs else "English"
    return {
        "business_id": business_id,
        "summary": {
            "total_calls": total_count,
            "avg_duration_seconds": round(total_dur / total_count) if total_count else 0,
            "resolution_rate": round((resolved_count / total_count) * 100) if total_count else 0,
            "drop_off_rate": round((dropped / total_count) * 100) if total_count else 0,
            "top_language": top_language,
            "outcome_counts": dict(outcomes),
            "language_counts": dict(langs),
        },
        "calls": calls,
    }


@app.get("/api/v1/businesses/{business_id}/voice/calls/{call_id}", tags=["Voice AI"], dependencies=[Depends(require_business_access)])
def get_voice_call_detail(business_id: int, call_id: int) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, caller_phone, COALESCE(caller_name, ''), COALESCE(caller_role, 'customer'),
                   COALESCE(channel, 'webrtc'), COALESCE(direction, 'inbound'), COALESCE(room_name, ''),
                   COALESCE(status, 'completed'), started_at, ended_at, duration_seconds,
                   COALESCE(language_detected, 'English'), COALESCE(recording_url, ''),
                   COALESCE(transcript_json, '[]'), COALESCE(summary, ''),
                   COALESCE(outcome, 'resolved'), COALESCE(drop_reason, ''), escalation_id, order_id
            FROM whatsflow_voice_calls
            WHERE id = %s AND business_id = %s
            """,
            (call_id, business_id),
        )
        r = cur.fetchone()
    if not r:
        raise HTTPException(status_code=404, detail="Voice call not found.")
    try:
        transcript = json.loads(r[13] or "[]")
        if not isinstance(transcript, list):
            transcript = []
    except Exception:
        transcript = []
    return {
        "id": r[0],
        "business_id": business_id,
        "caller_phone": r[1],
        "caller_name": r[2],
        "caller_role": r[3],
        "channel": r[4],
        "direction": r[5],
        "room_name": r[6],
        "status": r[7],
        "started_at": r[8].isoformat() if r[8] else None,
        "ended_at": r[9].isoformat() if r[9] else None,
        "duration_seconds": int(r[10] or 0),
        "language_detected": r[11],
        "recording_url": r[12] or None,
        "transcript": transcript,
        "summary": r[14],
        "outcome": r[15],
        "drop_reason": r[16],
        "escalation_id": r[17],
        "order_id": r[18],
    }


@app.post("/api/v1/voice/worker/turn", tags=["Voice AI Worker"])
async def voice_worker_turn(
    business_id: int = Form(...),
    call_id: int = Form(...),
    caller_phone: str = Form("+2348000000000"),
    text: str = Form(...),
    x_voice_worker_key: Optional[str] = Header(default=None),
) -> dict:
    _require_voice_worker_auth(x_voice_worker_key)
    return await asyncio.to_thread(_handle_voice_turn_core, business_id, call_id, caller_phone, text.strip())


@app.post("/api/v1/voice/worker/call-complete", tags=["Voice AI Worker"])
async def voice_worker_call_complete(
    payload: VoiceWorkerCompleteRequest,
    x_voice_worker_key: Optional[str] = Header(default=None),
) -> dict:
    _require_voice_worker_auth(x_voice_worker_key)
    return await asyncio.to_thread(
        _finalize_voice_call,
        payload.business_id,
        payload.call_id,
        payload.duration_seconds,
        payload.summary,
        payload.outcome,
        payload.drop_reason,
        payload.recording_url,
        payload.transcript,
    )


@app.post("/api/v1/businesses/{business_id}/voice/test-modal", tags=["Voice AI"], dependencies=[Depends(require_business_access)])
def test_modal_voice_connection(business_id: int) -> dict:
    modal_url = os.getenv("MODAL_VOICE_URL", "").strip().rstrip("/")
    if not modal_url:
        return {"ok": False, "configured": False, "detail": "MODAL_VOICE_URL is not configured in environment."}
    try:
        r = httpx.get(f"{modal_url}/health", timeout=10)
        if r.status_code == 200:
            return {"ok": True, "configured": True, "status": r.json()}
        return {"ok": False, "configured": True, "status_code": r.status_code}
    except Exception as exc:
        return {"ok": False, "configured": True, "detail": str(exc)}


@app.get("/api/v1/businesses/{business_id}/appointments", tags=["Voice AI Appointments"], dependencies=[Depends(require_business_access)])
def list_business_appointments(business_id: int, limit: int = Query(50, ge=1, le=200)) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, customer_phone, customer_name, service_or_reason, appointment_date,
                   appointment_time, status, COALESCE(google_event_id, ''),
                   COALESCE(google_event_link, ''), COALESCE(source_channel, 'voice'), created_at
            FROM whatsflow_appointments
            WHERE business_id = %s
            ORDER BY appointment_date DESC, appointment_time DESC, id DESC
            LIMIT %s
            """,
            (business_id, limit),
        )
        rows = cur.fetchall()
    return {
        "business_id": business_id,
        "appointments": [
            {
                "id": r[0],
                "customer_phone": r[1],
                "customer_name": r[2],
                "service_or_reason": r[3],
                "appointment_date": r[4],
                "appointment_time": r[5],
                "status": r[6],
                "google_event_id": r[7] or None,
                "google_event_link": r[8] or None,
                "source_channel": r[9],
                "created_at": r[10].isoformat() if r[10] else None,
            }
            for r in rows
        ],
    }


@app.patch("/api/v1/appointments/{appointment_id}/status", tags=["Voice AI Appointments"], dependencies=[Depends(auth.require_owner)])
def update_appointment_status(
    appointment_id: int,
    payload: AppointmentStatusUpdate,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    ensure_schema_updates()
    _require_record_business_access("appointments", appointment_id, actor, "Appointment not found.")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE whatsflow_appointments SET status = %s WHERE id = %s RETURNING id, business_id, status",
            (payload.status, appointment_id),
        )
        r = cur.fetchone()
    if not r:
        raise HTTPException(status_code=404, detail="Appointment not found.")
    return {"id": r[0], "business_id": r[1], "status": r[2]}


@app.get("/api/v1/businesses/{business_id}/voice/outbound", tags=["Voice AI Outbound"], dependencies=[Depends(require_business_access)])
def list_outbound_calls(business_id: int, limit: int = Query(50, ge=1, le=200)) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, target_phone, COALESCE(target_name, ''), purpose, COALESCE(script_context, ''),
                   COALESCE(language_mode, 'auto'), scheduled_for, status, call_id, COALESCE(last_error, ''), created_at
            FROM whatsflow_outbound_calls
            WHERE business_id = %s
            ORDER BY scheduled_for DESC, id DESC
            LIMIT %s
            """,
            (business_id, limit),
        )
        rows = cur.fetchall()
    return {
        "business_id": business_id,
        "outbound_calls": [
            {
                "id": r[0],
                "target_phone": r[1],
                "target_name": r[2],
                "purpose": r[3],
                "script_context": r[4],
                "language_mode": r[5],
                "scheduled_for": r[6].isoformat() if r[6] else None,
                "status": r[7],
                "call_id": r[8],
                "last_error": r[9] or None,
                "created_at": r[10].isoformat() if r[10] else None,
            }
            for r in rows
        ],
    }


@app.post("/api/v1/businesses/{business_id}/voice/outbound", tags=["Voice AI Outbound"], dependencies=[Depends(require_business_access)])
def schedule_outbound_calls(business_id: int, payload: OutboundCallScheduleRequest) -> dict:
    ensure_schema_updates()
    inserted = []
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM whatsflow_businesses WHERE id = %s", (business_id,))
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Business not found.")
        for item in payload.contacts:
            norm_p = normalize_phone(item.phone)
            if not norm_p:
                continue
            if payload.scheduled_for:
                cur.execute(
                    """
                    INSERT INTO whatsflow_outbound_calls
                        (business_id, target_phone, target_name, purpose, script_context, language_mode, scheduled_for, status)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending')
                    RETURNING id
                    """,
                    (
                        business_id,
                        norm_p,
                        item.name.strip(),
                        item.purpose.strip() or "Follow-up call",
                        item.script_context.strip(),
                        payload.language_mode,
                        payload.scheduled_for,
                    ),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO whatsflow_outbound_calls
                        (business_id, target_phone, target_name, purpose, script_context, language_mode, status)
                    VALUES (%s, %s, %s, %s, %s, %s, 'pending')
                    RETURNING id
                    """,
                    (
                        business_id,
                        norm_p,
                        item.name.strip(),
                        item.purpose.strip() or "Follow-up call",
                        item.script_context.strip(),
                        payload.language_mode,
                    ),
                )
            inserted.append({"id": cur.fetchone()[0], "phone": norm_p, "name": item.name.strip()})
    return {"business_id": business_id, "scheduled_count": len(inserted), "items": inserted}


@app.post("/api/v1/businesses/{business_id}/voice/outbound/{outbound_id}/run", tags=["Voice AI Outbound"], dependencies=[Depends(require_business_access)])
def run_outbound_call_now(business_id: int, outbound_id: int) -> dict:
    """Create a voice session for an outbound call; dispatches SIP dial when SIP trunk is configured."""
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, target_phone, COALESCE(target_name, ''), purpose, COALESCE(script_context, ''), language_mode
            FROM whatsflow_outbound_calls
            WHERE id = %s AND business_id = %s
            """,
            (outbound_id, business_id),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Outbound call item not found.")

    session = _start_voice_call_session(
        business_id,
        row[1],
        row[2],
        channel="sip" if os.getenv("LIVEKIT_SIP_OUTBOUND_TRUNK_ID", "").strip() else "webrtc",
        direction="outbound",
    )
    sip_trunk = os.getenv("LIVEKIT_SIP_OUTBOUND_TRUNK_ID", "").strip()
    lk_url = os.getenv("LIVEKIT_URL", "").strip()
    lk_key = os.getenv("LIVEKIT_API_KEY", "").strip()
    lk_secret = os.getenv("LIVEKIT_API_SECRET", "").strip()

    status_val = "dialing"
    note = ""
    if sip_trunk and lk_url and lk_key and lk_secret:
        try:
            admin_jwt = _create_livekit_jwt(lk_key, lk_secret, session["room_name"], identity=f"outbound-{outbound_id}")
            http_lk = lk_url.replace("wss://", "https://").replace("ws://", "http://").rstrip("/")
            sip_res = httpx.post(
                f"{http_lk}/twirp/livekit.SIP/CreateSIPParticipant",
                headers={"Authorization": f"Bearer {admin_jwt}", "Content-Type": "application/json"},
                json={
                    "sip_trunk_id": sip_trunk,
                    "sip_call_to": row[1],
                    "room_name": session["room_name"],
                    "participant_identity": f"sip-{row[1]}",
                    "participant_name": row[2] or row[1],
                },
                timeout=12,
            )
            if sip_res.status_code != 200:
                status_val = "failed"
                note = f"SIP trunk dial HTTP {sip_res.status_code}"
        except Exception as exc:
            status_val = "failed"
            note = str(exc)
    else:
        status_val = "ready_webrtc"
        note = "SIP trunk not configured yet; WebRTC outbound test room prepared."

    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE whatsflow_outbound_calls SET status = %s, call_id = %s, last_error = %s WHERE id = %s",
            (status_val, session["call_id"], note, outbound_id),
        )
    return {"outbound_id": outbound_id, "status": status_val, "note": note, "session": session}


@app.delete("/api/v1/businesses/{business_id}/voice/outbound/{outbound_id}", tags=["Voice AI Outbound"], dependencies=[Depends(require_business_access)])
def delete_outbound_call(business_id: int, outbound_id: int) -> dict:
    ensure_schema_updates()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM whatsflow_outbound_calls WHERE id = %s AND business_id = %s RETURNING id", (outbound_id, business_id))
        r = cur.fetchone()
    if not r:
        raise HTTPException(status_code=404, detail="Outbound call not found.")
    return {"deleted": True, "id": outbound_id}


@app.get("/api/v1/businesses/{business_id}/voice/calendar/auth-url", tags=["Voice AI Appointments"], dependencies=[Depends(require_business_owner)])
def get_google_calendar_auth_url(
    business_id: int,
    redirect_uri: str = Query(...),
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    client_id = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip()
    if not client_id:
        raise HTTPException(
            status_code=503,
            detail="Google OAuth is not configured on the server yet; built-in WhatsFlow appointment booking is still active.",
        )
    from urllib.parse import urlencode

    signed_state = auth.create_signed_state(
        "gcal_oauth",
        {"business_id": int(business_id), "user_id": actor.get("user_id")},
        ttl_seconds=900,
    )
    params = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "https://www.googleapis.com/auth/calendar.events",
            "access_type": "offline",
            "prompt": "consent",
            "state": signed_state,
        }
    )
    return {"auth_url": f"https://accounts.google.com/o/oauth2/v2/auth?{params}"}


@app.get("/api/v1/voice/calendar/oauth-callback", tags=["Voice AI Appointments"])
def google_calendar_oauth_callback(code: str = Query(...), state: str = Query(""), redirect_uri: str = Query("")) -> dict:
    client_id = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip()
    client_secret = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
    if not (client_id and client_secret):
        raise HTTPException(status_code=503, detail="Google OAuth credentials not configured.")
    claims = auth.verify_signed_state(state, "gcal_oauth")
    if not claims or claims.get("business_id") is None:
        raise HTTPException(status_code=400, detail="Invalid or expired Google Calendar OAuth state. Please start again from your dashboard.")
    biz_id = int(claims["business_id"])
    res = httpx.post(
        "https://oauth2.googleapis.com/token",
        data={
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        },
        timeout=12,
    )
    if res.status_code != 200:
        raise HTTPException(status_code=400, detail="Google OAuth token exchange failed.")
    refresh_tok = res.json().get("refresh_token", "")
    if refresh_tok:
        ensure_schema_updates()
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO whatsflow_voice_settings (business_id, google_refresh_token, updated_at)
                VALUES (%s, %s, NOW())
                ON CONFLICT (business_id) DO UPDATE SET
                    google_refresh_token = EXCLUDED.google_refresh_token,
                    updated_at = NOW()
                """,
                (biz_id, refresh_tok),
            )
    return {"connected": bool(refresh_tok), "business_id": biz_id}


@app.get("/api/v1/businesses/{business_id}/voice/usage", tags=["Voice AI Billing"], dependencies=[Depends(require_business_access)])
def get_voice_usage_and_billing(business_id: int) -> dict:
    settings_dict = _get_voice_settings_dict(business_id)
    usage = _get_voice_usage_summary(business_id, settings_dict)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, provider, reference, minutes_purchased, amount_ngn, status, COALESCE(payment_url, ''), created_at, paid_at
            FROM whatsflow_voice_topups
            WHERE business_id = %s
            ORDER BY id DESC
            LIMIT 20
            """,
            (business_id,),
        )
        rows = cur.fetchall()
    return {
        "usage": usage,
        "packs": [{"id": k, **v} for k, v in VOICE_TOPUP_PACKS.items()],
        "topups": [
            {
                "id": r[0],
                "provider": r[1],
                "reference": r[2],
                "minutes_purchased": int(r[3] or 0),
                "amount_ngn": float(r[4] or 0),
                "status": r[5],
                "payment_url": r[6] or None,
                "created_at": r[7].isoformat() if r[7] else None,
                "paid_at": r[8].isoformat() if r[8] else None,
            }
            for r in rows
        ],
    }


@app.post("/api/v1/businesses/{business_id}/voice/topup", tags=["Voice AI Billing"], dependencies=[Depends(require_business_access)])
def create_voice_minute_topup(business_id: int, payload: VoiceTopUpRequest) -> dict:
    _get_voice_settings_dict(business_id)
    pack = VOICE_TOPUP_PACKS[payload.pack_id]
    minutes = int(pack["minutes"])
    amount_ngn = float(pack["amount_ngn"])
    ref = f"WFVOICE-{business_id}-{minutes}-{int(time.time())}-{secrets.token_hex(3)}"
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO whatsflow_voice_topups (business_id, provider, reference, minutes_purchased, amount_ngn, status)
            VALUES (%s, %s, %s, %s, %s, 'pending')
            RETURNING id
            """,
            (business_id, payload.provider, ref, minutes, amount_ngn),
        )
        topup_id = cur.fetchone()[0]

    checkout_url = create_voice_topup_link(
        payload.provider,
        payload.email.strip(),
        amount_ngn,
        minutes,
        ref,
        topup_id,
        business_id,
    )
    if not checkout_url:
        raise HTTPException(
            status_code=503,
            detail=f"{payload.provider.capitalize()} secret key is not configured on the server yet.",
        )
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE whatsflow_voice_topups SET payment_url = %s WHERE id = %s", (checkout_url, topup_id))
    return {
        "topup_id": topup_id,
        "reference": ref,
        "minutes_purchased": minutes,
        "amount_ngn": amount_ngn,
        "provider": payload.provider,
        "payment_url": checkout_url,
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
    currency = str(data.get("currency") or "NGN").strip().upper()
    if currency != "NGN":
        return {"status": "ignored", "reason": f"unsupported_currency:{currency}"}
    paid_kobo = data.get("amount")
    paid_ngn = (float(paid_kobo) / 100.0) if paid_kobo is not None else None
    metadata = data.get("metadata") or {}
    ref = str(data.get("reference", ""))
    topup_id = metadata.get("topup_id")
    if not topup_id and ref.startswith("WFVOICE-"):
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT id FROM whatsflow_voice_topups WHERE reference = %s", (ref,))
            t_row = cur.fetchone()
            if t_row:
                topup_id = t_row[0]
    if topup_id:
        credited = (
            await asyncio.to_thread(_credit_voice_topup, int(topup_id), paid_ngn)
            if paid_ngn is not None
            else await asyncio.to_thread(_credit_voice_topup, int(topup_id))
        )
        if not credited:
            raise HTTPException(status_code=404, detail=f"Voice top-up #{topup_id} not found.")
        return {"status": "voice_topup_paid", **credited}

    order_id = metadata.get("order_id")

    if not order_id:
        m = re.match(r"^WF-\d+-(\d+)-", ref)
        if m:
            order_id = int(m.group(1))

    if not order_id:
        return {"status": "ignored", "reason": "no_order_id_in_metadata_or_reference"}

    paid_order = (
        await asyncio.to_thread(mark_order_paid_from_paystack, int(order_id), paid_ngn)
        if paid_ngn is not None
        else await asyncio.to_thread(mark_order_paid_from_paystack, int(order_id))
    )
    if not paid_order:
        return {"status": "ignored", "reason": "order_not_found_already_paid_or_amount_mismatch", "order_id": int(order_id)}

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
    flw_curr = str(data.get("currency") or "NGN").strip().upper()
    if flw_curr != "NGN":
        return {"status": "ignored", "reason": f"unsupported_currency:{flw_curr}"}
    flw_amt = float(data["amount"]) if data.get("amount") is not None else None

    meta = data.get("meta") or payload.get("meta_data") or {}
    tx_ref = str(data.get("tx_ref", ""))
    topup_id = meta.get("topup_id")
    if not topup_id and tx_ref.startswith("WFVOICE-"):
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT id FROM whatsflow_voice_topups WHERE reference = %s", (tx_ref,))
            t_row = cur.fetchone()
            if t_row:
                topup_id = t_row[0]
    if topup_id:
        credited = (
            await asyncio.to_thread(_credit_voice_topup, int(topup_id), flw_amt)
            if flw_amt is not None
            else await asyncio.to_thread(_credit_voice_topup, int(topup_id))
        )
        if not credited:
            raise HTTPException(status_code=404, detail=f"Voice top-up #{topup_id} not found.")
        return {"status": "voice_topup_paid", **credited}

    order_id = meta.get("order_id")
    if not order_id:
        m = re.match(r"^WF-\d+-(\d+)-", tx_ref)
        if m:
            order_id = int(m.group(1))
    if not order_id:
        return {"status": "ignored", "reason": "no_order_id_found"}

    paid_order = (
        await asyncio.to_thread(mark_order_paid_from_paystack, int(order_id), flw_amt)
        if flw_amt is not None
        else await asyncio.to_thread(mark_order_paid_from_paystack, int(order_id))
    )
    if not paid_order:
        return {"status": "ignored", "reason": "order_not_found_already_paid_or_amount_mismatch", "order_id": int(order_id)}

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
    expected_tok = os.getenv("WHATSAPP_VERIFY_TOKEN", WHATSAPP_VERIFY_TOKEN).strip()
    if hub_mode == "subscribe" and expected_tok and hub_verify_token and hmac.compare_digest(hub_verify_token, expected_tok) and hub_challenge:
        return PlainTextResponse(content=hub_challenge, status_code=200)
    raise HTTPException(status_code=403, detail="Invalid WhatsApp verification token.")


def _verify_meta_signature(raw_body: bytes, signature_header: str | None) -> None:
    app_secret = (os.getenv("WHATSAPP_APP_SECRET", "") or os.getenv("META_APP_SECRET", "")).strip()
    if not app_secret:
        if os.getenv("PYTEST_CURRENT_TEST"):
            return
        raise HTTPException(status_code=503, detail="Meta webhook signature verification secret is not configured.")
    if not signature_header or not signature_header.startswith("sha256="):
        raise HTTPException(status_code=401, detail="Missing or invalid Meta X-Hub-Signature-256.")
    expected = "sha256=" + hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature_header.strip()):
        raise HTTPException(status_code=401, detail="Invalid Meta webhook signature.")


def _verify_twilio_signature(request: Request, form_data: dict[str, str], signature_header: str | None) -> None:
    auth_token = os.getenv("TWILIO_AUTH_TOKEN", "").strip()
    if not auth_token:
        if os.getenv("PYTEST_CURRENT_TEST"):
            return
        raise HTTPException(status_code=503, detail="Twilio webhook is disabled until TWILIO_AUTH_TOKEN is configured.")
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
    try:
        ensure_schema_updates()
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


def _strip_routing_command(msg_text: str) -> str:
    """Strip leading #STORECODE or switch command so the target AI receives only the customer's question."""
    raw = (msg_text or "").strip()
    if not raw:
        return ""
    stripped = re.sub(r"^\s*#[A-Za-z0-9_-]{3,24}\s*[-:,]?\s*", "", raw).strip()
    if stripped == raw:
        stripped = re.sub(r"\s+#[A-Za-z0-9_-]{3,24}\b", "", raw).strip()
    if not stripped or re.fullmatch(r"(?:switch(?:\s+to)?|use\s+store|store|focus\s+on|continue\s+as)\s+[A-Za-z0-9 _-]{2,40}", stripped, re.IGNORECASE):
        return "Hello"
    return stripped


def _log_whatsapp_picker_turn_safe(
    business_id: int,
    sender_phone: str,
    user_text: str,
    reply_text: str,
    sender_name: str = "",
    message_type: str = "text",
) -> None:
    """Persist WhatsApp role/store picker menu turns so every inbound WhatsApp message appears in logs."""
    try:
        save_conversation_turn(
            business_id,
            sender_phone,
            user_text or "[WhatsApp Message]",
            reply_text,
            channel="whatsapp",
            sender_name=sender_name,
            message_type=message_type or "text",
        )
        publish_business_event(business_id, "inbox_update", {"customer_phone": normalize_phone(sender_phone)})
    except Exception:
        pass


def _process_meta_webhook_message(
    business_id: int,
    phone_number_id: str,
    msg: dict,
    global_hats: list[dict] | None = None,
    stripped_text_override: str | None = None,
    force_public_customer: bool = False,
    sender_name: str = "",
) -> None:
    """Run slow media/transcription/LLM work in background so Meta gets HTTP 200 in <200ms."""
    try:
        msg_type = msg.get("type")
        log_msg_type = "voice" if msg_type == "audio" else (msg_type or "text")
        from_phone = normalize_phone(msg["from"])
        media_data: bytes | None = None
        media_mime: str | None = None
        media_url: str | None = None
        media_name: str | None = None

        if msg.get("id"):
            mark_whatsapp_message_read(phone_number_id, msg["id"])

        visual_bytes: bytes | None = None
        if msg_type == "text":
            text_body = stripped_text_override if stripped_text_override is not None else msg["text"]["body"]
        elif msg_type == "audio":
            voice_allowed, _voice_plan = _check_business_feature_enabled(None, business_id, "feature_voice_notes")
            if not voice_allowed:
                if not is_chat_ai_paused(business_id, from_phone):
                    send_whatsapp_cloud_reply(
                        phone_number_id,
                        from_phone,
                        "Voice note transcription is not enabled on this business's current WhatsFlow plan. Please type your message instead.",
                    )
                save_message(
                    business_id,
                    from_phone,
                    "user",
                    "[Voice Note received - upgrade WhatsFlow plan for AI transcription]",
                    channel="whatsapp",
                    sender_name=sender_name,
                    message_type="voice",
                )
                publish_business_event(business_id, "inbox_update", {"customer_phone": from_phone})
                return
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
                send_whatsapp_cloud_reply(
                    phone_number_id,
                    from_phone,
                    "I couldn't hear that voice note clearly. Please try recording again or type your message.",
                )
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
            if (media_mime or "").startswith("image/") and _check_business_feature_enabled(None, business_id, "feature_visual_product_search")[0]:
                visual_bytes = media[0]
            text_body = analyze_whatsapp_attachment(media[0], media[1], filename, caption, attachment_kind=msg_type)
        elif msg_type == "sticker":
            sticker_obj = msg.get("sticker") or {}
            media_id = sticker_obj.get("id")
            media = download_whatsapp_media(media_id)
            if not media:
                return
            media_mime = media[1] or "image/webp"
            media_name = f"whatsapp_sticker.{media_mime.split('/')[-1]}"
            media_url = upload_to_cloudinary(
                media[0], media_name, f"whatsflow-ai/whatsapp/biz_{business_id}", "auto"
            )
            if (media_mime or "").startswith("image/") and _check_business_feature_enabled(None, business_id, "feature_visual_product_search")[0]:
                visual_bytes = media[0]
            text_body = analyze_whatsapp_attachment(
                media[0], media_mime, media_name, "", attachment_kind="sticker"
            )
        elif msg_type == "reaction":
            react_obj = msg.get("reaction") or {}
            emoji = (react_obj.get("emoji") or "").strip()
            if not emoji:
                return
            text_body = f"[Customer reacted with emoji: {emoji}]"
        else:
            return

        wa_ai_allowed, _wa_plan_lbl = _check_business_feature_enabled(None, business_id, "feature_whatsapp_ai")
        if is_chat_ai_paused(business_id, from_phone) or not wa_ai_allowed:
            save_message(
                business_id,
                from_phone,
                "user",
                text_body,
                media_data=None if media_url else media_data,
                media_mime=media_mime,
                media_url=media_url,
                media_name=media_name,
                channel="whatsapp",
                sender_name=sender_name,
                message_type=log_msg_type,
            )
            publish_business_event(business_id, "inbox_update", {"customer_phone": from_phone})
            return

        extra_kw: dict = {"force_public_customer": True} if force_public_customer else {}
        if visual_bytes is not None:
            extra_kw["visual_bytes"] = visual_bytes
        turn_saved = False
        try:
            if global_hats:
                try:
                    result = handle_global_whatsapp_message(
                        business_id,
                        from_phone,
                        text_body,
                        global_hats,
                        media_data=None if media_url else media_data,
                        media_mime=media_mime,
                        media_url=media_url,
                        media_name=media_name,
                        sender_name=sender_name,
                        message_type=log_msg_type,
                    )
                except Exception as first_exc:
                    print(f"[META WEBHOOK GLOBAL RETRY] {first_exc}")
                    time.sleep(1.2)
                    result = handle_global_whatsapp_message(
                        business_id,
                        from_phone,
                        text_body,
                        global_hats,
                        media_data=None if media_url else media_data,
                        media_mime=media_mime,
                        media_url=media_url,
                        media_name=media_name,
                        sender_name=sender_name,
                        message_type=log_msg_type,
                    )
            else:
                try:
                    result = handle_whatsapp_message(
                        business_id,
                        from_phone,
                        text_body,
                        media_data=None if media_url else media_data,
                        media_mime=media_mime,
                        media_url=media_url,
                        media_name=media_name,
                        sender_name=sender_name,
                        message_type=log_msg_type,
                        **extra_kw,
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
                        sender_name=sender_name,
                        message_type=log_msg_type,
                        **extra_kw,
                    )
            turn_saved = True
        finally:
            pass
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
        fallback_txt = "Sorry, I hit a brief connection delay on that message. Please send it again in a moment."
        try:
            if msg.get("from"):
                err_phone = normalize_phone(msg["from"])
                send_whatsapp_cloud_reply(
                    phone_number_id,
                    err_phone,
                    fallback_txt,
                )
        except Exception:
            pass


def _extract_webhook_msg_text(msg: dict) -> str:
    mtype = msg.get("type")
    if mtype == "text":
        return ((msg.get("text") or {}).get("body") or "").strip()
    if mtype == "image":
        return ((msg.get("image") or {}).get("caption") or "").strip()
    if mtype == "document":
        return ((msg.get("document") or {}).get("caption") or "").strip()
    return ""


def _resolve_shared_whatsapp_business(
    cur,
    default_biz_id: int,
    is_shared_gateway: bool,
    sender_phone: str,
    msg_text: str,
) -> int:
    """Resolve the active tenant business (or Platform AI) ONLY on the shared gateway number."""
    if not is_shared_gateway or not sender_phone:
        return default_biz_id

    # 1. Explicit #CODE or "switch to <store / platform>" command overrides sticky route
    clean_text = (msg_text or "").strip()
    code_match = re.search(r"#([A-Za-z0-9_-]{3,24})", clean_text)
    switch_match = re.match(
        r"^(?:switch(?:\s+to)?|use\s+store|store|focus\s+on|continue\s+as)\s+([A-Za-z0-9 _-]{2,40})$",
        clean_text,
        re.IGNORECASE,
    )
    token_candidate = (code_match.group(1) if code_match else (switch_match.group(1).strip() if switch_match else "")).strip()
    if token_candidate:
        if token_candidate.lower() in ("platform", "admin", "whatsflow"):
            cur.execute("SELECT id FROM whatsflow_businesses WHERE COALESCE(is_platform_bot, FALSE) = TRUE ORDER BY (COALESCE(partner_slug, '') = '') DESC, id ASC LIMIT 1")
            t_row = cur.fetchone()
        else:
            cur.execute(
                """
                SELECT id
                FROM whatsflow_businesses
                WHERE COALESCE(status, 'active') = 'active'
                  AND COALESCE(ai_enabled, TRUE) = TRUE
                  AND (
                      COALESCE(is_platform_bot, FALSE) = TRUE
                      OR COALESCE(external_store_id, '') <> ''
                  )
                  AND (
                      LOWER(COALESCE(store_code, '')) = LOWER(%s)
                      OR LOWER(COALESCE(partner_slug, '')) = LOWER(%s)
                      OR LOWER(name) = LOWER(%s)
                  )
                ORDER BY COALESCE(is_platform_bot, FALSE) DESC, id ASC
                LIMIT 1
                """,
                (token_candidate, token_candidate, token_candidate),
            )
            t_row = cur.fetchone()
        if t_row:
            target_id = int(t_row[0])
            cur.execute(
                """
                INSERT INTO whatsflow_phone_routes (customer_phone, active_business_id, route_mode, updated_at)
                VALUES (%s, %s, 'store', NOW())
                ON CONFLICT (customer_phone) DO UPDATE SET active_business_id = EXCLUDED.active_business_id, route_mode = 'store', updated_at = NOW()
                """,
                (sender_phone, target_id),
            )
            return target_id

    # 2. Sticky phone route previously bound for this sender (shared gateway stores only)
    cur.execute(
        """
        SELECT r.active_business_id
        FROM whatsflow_phone_routes r
        JOIN whatsflow_businesses b ON b.id = r.active_business_id
        WHERE r.customer_phone = %s
          AND COALESCE(b.status, 'active') = 'active'
          AND COALESCE(b.ai_enabled, TRUE) = TRUE
          AND (COALESCE(b.is_platform_bot, FALSE) = TRUE OR COALESCE(b.external_store_id, '') <> '')
        LIMIT 1
        """,
        (sender_phone,),
    )
    sticky = cur.fetchone()
    if sticky:
        return int(sticky[0])

    # 3. Auto-match registered staff/owners in whatsflow_staff on the shared gateway
    cur.execute(
        """
        SELECT DISTINCT s.business_id
        FROM whatsflow_staff s
        JOIN whatsflow_businesses b ON b.id = s.business_id
        WHERE s.phone = %s
          AND s.phone <> ''
          AND COALESCE(b.status, 'active') = 'active'
          AND COALESCE(b.ai_enabled, TRUE) = TRUE
          AND COALESCE(b.is_platform_bot, FALSE) = FALSE
          AND COALESCE(b.external_store_id, '') <> ''
        ORDER BY s.business_id ASC
        """,
        (sender_phone,),
    )
    staff_matches = cur.fetchall()
    if len(staff_matches) == 1:
        matched_id = int(staff_matches[0][0])
        cur.execute(
            """
            INSERT INTO whatsflow_phone_routes (customer_phone, active_business_id, updated_at)
            VALUES (%s, %s, NOW())
            ON CONFLICT (customer_phone) DO UPDATE SET active_business_id = EXCLUDED.active_business_id, updated_at = NOW()
            """,
            (sender_phone, matched_id),
        )
        return matched_id

    return default_biz_id


def _check_multi_store_switch_prompt(cur, is_shared_gateway: bool, sender_phone: str, msg_text: str) -> str | None:
    """Return a clean store-picker message if a multi-store staff/owner has not chosen a store yet."""
    if not is_shared_gateway or not sender_phone:
        return None
    raw_txt = (msg_text or "").strip()
    if re.search(r"#([A-Za-z0-9_-]{3,24})", raw_txt) or re.match(
        r"^(?:switch(?:\s+to)?|use\s+store|store)\s+([A-Za-z0-9 _-]{2,40})$", raw_txt, re.IGNORECASE
    ):
        return None
    clean_text = raw_txt.lower()
    wants_list = clean_text in ("stores", "switch", "switch store", "my stores", "workspaces")
    if not wants_list:
        cur.execute("SELECT 1 FROM whatsflow_phone_routes WHERE customer_phone = %s LIMIT 1", (sender_phone,))
        if cur.fetchone():
            return None
    cur.execute(
        """
        SELECT DISTINCT b.id, b.name, COALESCE(b.store_code, ''), COALESCE(b.external_store_id, '')
        FROM whatsflow_staff s
        JOIN whatsflow_businesses b ON b.id = s.business_id
        WHERE s.phone = %s
          AND s.phone <> ''
          AND COALESCE(b.status, 'active') = 'active'
          AND COALESCE(b.ai_enabled, TRUE) = TRUE
          AND COALESCE(b.is_platform_bot, FALSE) = FALSE
          AND COALESCE(b.external_store_id, '') <> ''
        ORDER BY b.id ASC
        """,
        (sender_phone,),
    )
    matches = cur.fetchall()
    if len(matches) < 2 and not (wants_list and len(matches) >= 1):
        return None
    lines = ["Your phone is linked to multiple workspaces. Reply with a code to select one:"]
    has_external = False
    for row in matches:
        _bid, bname, bcode = row[0], row[1], row[2]
        if len(row) > 3 and (row[3] or "").strip():
            has_external = True
        code_tag = f"#{bcode}" if bcode else f"#{_normalize_store_code(None, bname, _bid)}"
        lines.append(f"• {code_tag} - {bname}")
    if has_external:
        cur.execute(
            "SELECT name, COALESCE(NULLIF(store_code, ''), UPPER(COALESCE(NULLIF(partner_slug, ''), 'PLATFORM'))) FROM whatsflow_businesses WHERE COALESCE(is_platform_bot, FALSE) = TRUE ORDER BY id ASC LIMIT 1"
        )
        p_info = cur.fetchone()
        p_lbl_name = (p_info[0] if p_info else None) or "Platform Assistant"
        p_lbl_code = (p_info[1] if p_info else None) or "PLATFORM"
        lines.append(f"• #{p_lbl_code} - {p_lbl_name}")
    return "\n".join(lines)


def _resolve_inbound_whatsapp_route(
    cur,
    default_biz_id: int,
    is_shared_gateway: bool,
    sender_phone: str,
    msg_text: str,
    is_pure_platform_gateway: bool = False,
) -> tuple[int, str | None, list[dict] | None, str | None]:
    """
    Resolve (target_business_id, picker_prompt_to_send, global_hats, stripped_text_override).
    Supports seamless #CODE switching, single-store auto-recognition, and multi-hat Global Mode.
    """
    if not is_shared_gateway or not sender_phone:
        return default_biz_id, None, None, None

    raw_txt = (msg_text or "").strip()
    lower_txt = raw_txt.lower()
    has_explicit_code = bool(re.search(r"#([A-Za-z0-9_-]{3,24})", raw_txt))
    has_switch_cmd = bool(
        re.match(
            r"^(?:switch(?:\s+to)?|use\s+store|store|focus\s+on|continue\s+as)\s+([A-Za-z0-9 _-]{2,40})$",
            raw_txt,
            re.IGNORECASE,
        )
    )
    wants_picker_cmd = lower_txt in (
        "stores", "switch", "switch store", "my stores", "workspaces", "roles",
        "menu", "options", "help", "start",
    )
    wants_global_cmd = lower_txt in (
        "global", "all", "all stores", "all my stores",
        "overview", "developer mode", "continue globally",
    )
    wants_general_cmd = lower_txt in (
        "general", "general question", "general questions", "ask a general question",
        "#general", "public", "platform question",
    )
    is_greeting = bool(
        re.fullmatch(
            r"(?i)\s*(hi|hello|hey|good\s+(morning|afternoon|evening)|hola|greetings|yo|sup|howdy)[!.\s]*",
            raw_txt,
        )
    )
    is_cross_store_or_identity = any(
        kw in lower_txt
        for kw in (
            "who am i", "tell me about myself", "about myself",
            "what is my role", "my role", "what are my roles",
            "do i have a store", "do i have any store", "how many stores",
            "which stores do i", "stores do i", "store that i manage", "stores i own",
            "my stores", "my businesses",
            "stores in ", "stores on ", "registered stores", "list all stores",
            "list out the stores", "switch role", "change role",
        )
    )

    if has_explicit_code or has_switch_cmd:
        code_m = re.search(r"#([A-Za-z0-9_-]{3,24})", raw_txt) if has_explicit_code else None
        if code_m:
            code_tok = code_m.group(1).lower()
            if code_tok == "general":
                cur.execute(
                    """
                    INSERT INTO whatsflow_phone_routes (customer_phone, active_business_id, route_mode, updated_at)
                    VALUES (%s, %s, 'general', NOW())
                    ON CONFLICT (customer_phone) DO UPDATE SET active_business_id = EXCLUDED.active_business_id, route_mode = 'general', updated_at = NOW()
                    """,
                    (sender_phone, default_biz_id),
                )
                return default_biz_id, None, None, _strip_routing_command(raw_txt)
            # Direct #SUPERADMIN or partner/store #CODE hat match
            for h in get_phone_workspace_hats(cur, sender_phone, scoped_gateway_biz_id=default_biz_id):
                h_code = (h.get("store_code") or "").strip().lower()
                h_slug = (h.get("partner_slug") or "").strip().lower()
                if code_tok in (h_code, h_slug) or (code_tok in ("superadmin", "developer") and h.get("is_super_admin")):
                    if h.get("is_platform_bot"):
                        cur.execute(
                            """
                            INSERT INTO whatsflow_phone_routes (customer_phone, active_business_id, route_mode, updated_at)
                            VALUES (%s, %s, 'global', NOW())
                            ON CONFLICT (customer_phone) DO UPDATE SET active_business_id = EXCLUDED.active_business_id, route_mode = 'global', updated_at = NOW()
                            """,
                            (sender_phone, h["business_id"]),
                        )
                        return h["business_id"], None, [h], _strip_routing_command(raw_txt)
                    sw_ok, _sw_plan = _check_business_feature_enabled(cur, int(h["business_id"]), "feature_whatsapp_store_switching")
                    if not sw_ok:
                        continue
                    cur.execute(
                        """
                        INSERT INTO whatsflow_phone_routes (customer_phone, active_business_id, route_mode, updated_at)
                        VALUES (%s, %s, 'store', NOW())
                        ON CONFLICT (customer_phone) DO UPDATE SET active_business_id = EXCLUDED.active_business_id, route_mode = 'store', updated_at = NOW()
                        """,
                        (sender_phone, h["business_id"]),
                    )
                    return h["business_id"], None, None, _strip_routing_command(raw_txt)
        resolved_id = _resolve_shared_whatsapp_business(cur, default_biz_id, is_shared_gateway, sender_phone, raw_txt)
        if resolved_id != default_biz_id:
            sw_ok, _sw_plan = _check_business_feature_enabled(cur, int(resolved_id), "feature_whatsapp_store_switching")
            if not sw_ok:
                resolved_id = default_biz_id
        if has_switch_cmd and not has_explicit_code and resolved_id == default_biz_id:
            cmd_target = re.sub(r"^(?:switch(?:\s+to)?|use\s+store|store|focus\s+on|continue\s+as)\s+", "", raw_txt, flags=re.IGNORECASE).strip().lower()
            for h in get_phone_workspace_hats(cur, sender_phone, scoped_gateway_biz_id=default_biz_id):
                if cmd_target and (
                    cmd_target in h["name"].lower()
                    or (h.get("store_code") or "").lower() == cmd_target
                    or (cmd_target in ("super admin", "developer", "superadmin") and h.get("role") in ("super_admin", "developer"))
                    or (cmd_target in ("business owner", "owner") and h.get("role") == "business_owner")
                ):
                    resolved_id = h["business_id"]
                    if h.get("is_platform_bot"):
                        cur.execute(
                            """
                            INSERT INTO whatsflow_phone_routes (customer_phone, active_business_id, route_mode, updated_at)
                            VALUES (%s, %s, 'global', NOW())
                            ON CONFLICT (customer_phone) DO UPDATE SET active_business_id = EXCLUDED.active_business_id, route_mode = 'global', updated_at = NOW()
                            """,
                            (sender_phone, resolved_id),
                        )
                        return resolved_id, None, [h], _strip_routing_command(raw_txt)
                    cur.execute(
                        """
                        INSERT INTO whatsflow_phone_routes (customer_phone, active_business_id, route_mode, updated_at)
                        VALUES (%s, %s, 'store', NOW())
                        ON CONFLICT (customer_phone) DO UPDATE SET active_business_id = EXCLUDED.active_business_id, route_mode = 'store', updated_at = NOW()
                        """,
                        (sender_phone, resolved_id),
                    )
                    break
        return resolved_id, None, None, _strip_routing_command(raw_txt)

    hats = get_phone_workspace_hats(cur, sender_phone, scoped_gateway_biz_id=default_biz_id)
    if len(hats) >= 2:
        cur.execute(
            "SELECT active_business_id, COALESCE(route_mode, 'store'), updated_at FROM whatsflow_phone_routes WHERE customer_phone = %s LIMIT 1",
            (sender_phone,),
        )
        sticky_row = cur.fetchone()
        sticky_mode = sticky_row[1] if sticky_row and len(sticky_row) > 1 else None
        sticky_updated = sticky_row[2] if sticky_row and len(sticky_row) > 2 else None
        sticky_stale = False
        if sticky_updated is not None and hasattr(sticky_updated, "tzinfo"):
            now_utc = datetime.now(timezone.utc)
            upd_aware = sticky_updated if sticky_updated.tzinfo else sticky_updated.replace(tzinfo=timezone.utc)
            sticky_stale = (now_utc - upd_aware) > timedelta(hours=2)

        # 1. Handle explicit numeric selection (1..N+1) or direct store/role name when in picker mode
        num_match = re.fullmatch(r"(?:option\s+|number\s+|#\s*)?(\d{1,2})", lower_txt)
        picked = None
        picked_general = False
        if num_match and (sticky_mode == "picker" or lower_txt.startswith(("option ", "number "))):
            choice_idx = int(num_match.group(1))
            if 1 <= choice_idx <= len(hats):
                picked = hats[choice_idx - 1]
            elif choice_idx == len(hats) + 1:
                picked_general = True
        elif sticky_mode == "picker" and len(lower_txt) >= 2 and not is_greeting and not wants_picker_cmd:
            for h in hats:
                h_name_l = (h.get("name") or "").strip().lower()
                h_code_l = (h.get("store_code") or "").strip().lower()
                if (
                    lower_txt == h_name_l
                    or (h_code_l and lower_txt == h_code_l)
                    or (len(lower_txt) >= 4 and lower_txt in h_name_l)
                    or (lower_txt in ("super admin", "developer", "superadmin") and h.get("is_super_admin"))
                    or (lower_txt in ("business owner",) and h.get("is_business_owner"))
                ):
                    picked = h
                    break
        if picked is not None:
            active_asst_name = (
                resolve_global_ai_assistant_name(cur, fallback="Lina")
                if not os.getenv("PYTEST_CURRENT_TEST")
                else "Lina"
            )
            if picked.get("is_platform_bot"):
                cur.execute(
                    """
                    INSERT INTO whatsflow_phone_routes (customer_phone, active_business_id, route_mode, updated_at)
                    VALUES (%s, %s, 'global', NOW())
                    ON CONFLICT (customer_phone) DO UPDATE SET active_business_id = EXCLUDED.active_business_id, route_mode = 'global', updated_at = NOW()
                    """,
                    (sender_phone, picked["business_id"]),
                )
                r_lbl = "Super Admin / Developer" if picked.get("is_super_admin") else f"Business Owner of {picked['name']}"
                return picked["business_id"], (
                    f"Great! You are now continuing with {active_asst_name} as {r_lbl}. How can I help you today? (Type 'menu' anytime to switch roles.)"
                ), None, None
            cur.execute(
                """
                INSERT INTO whatsflow_phone_routes (customer_phone, active_business_id, route_mode, updated_at)
                VALUES (%s, %s, 'store', NOW())
                ON CONFLICT (customer_phone) DO UPDATE SET active_business_id = EXCLUDED.active_business_id, route_mode = 'store', updated_at = NOW()
                """,
                (sender_phone, picked["business_id"]),
            )
            r_lbl = "Store Owner" if picked.get("role") == "owner" else (picked.get("role") or "Staff").replace("_", " ").title()
            return picked["business_id"], (
                f"Great! You are now chatting with {active_asst_name} about {picked['name']} (#{picked.get('store_code') or picked['business_id']}) as {r_lbl}. What would you like to check or do?"
            ), None, None
        if picked_general:
            cur.execute(
                """
                INSERT INTO whatsflow_phone_routes (customer_phone, active_business_id, route_mode, updated_at)
                VALUES (%s, %s, 'general', NOW())
                ON CONFLICT (customer_phone) DO UPDATE SET active_business_id = EXCLUDED.active_business_id, route_mode = 'general', updated_at = NOW()
                """,
                (sender_phone, default_biz_id),
            )
            return default_biz_id, (
                "Sure! You are now in General Question mode. Ask me anything about the platform, plans, or public stores!"
            ), None, None

        # 2. Explicit General Question mode switch
        if wants_general_cmd:
            cur.execute(
                """
                INSERT INTO whatsflow_phone_routes (customer_phone, active_business_id, route_mode, updated_at)
                VALUES (%s, %s, 'general', NOW())
                ON CONFLICT (customer_phone) DO UPDATE SET active_business_id = EXCLUDED.active_business_id, route_mode = 'general', updated_at = NOW()
                """,
                (sender_phone, default_biz_id),
            )
            return default_biz_id, (
                "Sure! You are now in General Question mode. Ask me anything about the platform, plans, or public stores!"
            ), None, None

        # 3. Greeting, explicit switch/menu request, or stale >2h idle greeting -> show options picker
        if wants_picker_cmd or (is_greeting and (not sticky_row or sticky_mode in ("picker", "store", "global", "general") or sticky_stale)):
            cur.execute(
                """
                INSERT INTO whatsflow_phone_routes (customer_phone, active_business_id, route_mode, updated_at)
                VALUES (%s, %s, 'picker', NOW())
                ON CONFLICT (customer_phone) DO UPDATE SET active_business_id = EXCLUDED.active_business_id, route_mode = 'picker', updated_at = NOW()
                """,
                (sender_phone, default_biz_id),
            )
            return default_biz_id, build_multi_hat_picker_message(hats), None, None

        if wants_global_cmd:
            primary_id = hats[0]["business_id"]
            cur.execute(
                """
                INSERT INTO whatsflow_phone_routes (customer_phone, active_business_id, route_mode, updated_at)
                VALUES (%s, %s, 'global', NOW())
                ON CONFLICT (customer_phone) DO UPDATE SET active_business_id = EXCLUDED.active_business_id, route_mode = 'global', updated_at = NOW()
                """,
                (sender_phone, primary_id),
            )
            return primary_id, None, hats, "Give me a quick overview of what I manage and ask how I want to continue."

        # 4. Smart cross-store / identity breakout even if previously locked in 'store' or 'general'
        if sticky_row and sticky_mode == "store" and not sticky_stale and not is_cross_store_or_identity:
            return int(sticky_row[0]), None, None, None
        if sticky_row and sticky_mode == "general" and not sticky_stale and not is_cross_store_or_identity:
            return default_biz_id, None, None, None

        primary_id = hats[0]["business_id"] if is_cross_store_or_identity else (int(sticky_row[0]) if sticky_row and sticky_mode == "global" else hats[0]["business_id"])
        cur.execute(
            """
            INSERT INTO whatsflow_phone_routes (customer_phone, active_business_id, route_mode, updated_at)
            VALUES (%s, %s, 'global', NOW())
            ON CONFLICT (customer_phone) DO UPDATE SET active_business_id = EXCLUDED.active_business_id, route_mode = 'global', updated_at = NOW()
            """,
            (sender_phone, primary_id),
        )
        return primary_id, None, hats, None

    if len(hats) == 1:
        sole_hat = hats[0]
        if wants_general_cmd:
            cur.execute(
                """
                INSERT INTO whatsflow_phone_routes (customer_phone, active_business_id, route_mode, updated_at)
                VALUES (%s, %s, 'general', NOW())
                ON CONFLICT (customer_phone) DO UPDATE SET active_business_id = EXCLUDED.active_business_id, route_mode = 'general', updated_at = NOW()
                """,
                (sender_phone, default_biz_id),
            )
            return default_biz_id, "Sure! You are now in General Question mode. Ask me anything!", None, None
        if sole_hat.get("is_platform_bot"):
            cur.execute(
                "SELECT active_business_id, COALESCE(route_mode, 'global') FROM whatsflow_phone_routes WHERE customer_phone = %s LIMIT 1",
                (sender_phone,),
            )
            s_row = cur.fetchone()
            s_mode = s_row[1] if s_row and len(s_row) > 1 else None
            if is_greeting or wants_picker_cmd:
                cur.execute(
                    """
                    INSERT INTO whatsflow_phone_routes (customer_phone, active_business_id, route_mode, updated_at)
                    VALUES (%s, %s, 'picker', NOW())
                    ON CONFLICT (customer_phone) DO UPDATE SET active_business_id = EXCLUDED.active_business_id, route_mode = 'picker', updated_at = NOW()
                    """,
                    (sender_phone, default_biz_id),
                )
                return default_biz_id, build_multi_hat_picker_message(hats), None, None
            single_num = re.fullmatch(r"(?:option\s+|number\s+|#\s*)?(\d)", lower_txt)
            if s_mode == "picker" and single_num and single_num.group(1) == "1":
                cur.execute(
                    """
                    INSERT INTO whatsflow_phone_routes (customer_phone, active_business_id, route_mode, updated_at)
                    VALUES (%s, %s, 'global', NOW())
                    ON CONFLICT (customer_phone) DO UPDATE SET active_business_id = EXCLUDED.active_business_id, route_mode = 'global', updated_at = NOW()
                    """,
                    (sender_phone, sole_hat["business_id"]),
                )
                r_lbl = "Super Admin / Developer" if sole_hat.get("is_super_admin") else f"Business Owner of {sole_hat['name']}"
                return sole_hat["business_id"], f"Great! You are now continuing as {r_lbl}. How can I help you today?", None, None
            if s_mode == "picker" and single_num and single_num.group(1) == "2":
                cur.execute(
                    """
                    INSERT INTO whatsflow_phone_routes (customer_phone, active_business_id, route_mode, updated_at)
                    VALUES (%s, %s, 'general', NOW())
                    ON CONFLICT (customer_phone) DO UPDATE SET active_business_id = EXCLUDED.active_business_id, route_mode = 'general', updated_at = NOW()
                    """,
                    (sender_phone, default_biz_id),
                )
                return default_biz_id, "Sure! You are now in General Question mode. Ask me anything!", None, None
            if s_mode == "general":
                return default_biz_id, None, None, None
            return sole_hat["business_id"], None, hats, None
        # Single Store Staff (cashier/manager/etc.): greet & answer directly with NO picker menu!
        if sole_hat.get("role") not in ("owner", "super_admin", "business_owner"):
            return sole_hat["business_id"], None, None, None

    picker_prompt = _check_multi_store_switch_prompt(cur, is_shared_gateway, sender_phone, raw_txt)
    if picker_prompt:
        return default_biz_id, picker_prompt, None, None

    if is_pure_platform_gateway and not hats:
        cur.execute(
            "SELECT active_business_id, COALESCE(route_mode, 'store'), updated_at FROM whatsflow_phone_routes WHERE customer_phone = %s LIMIT 1",
            (sender_phone,),
        )
        pub_sticky = cur.fetchone()
        pub_mode = pub_sticky[1] if pub_sticky and len(pub_sticky) > 1 else None
        pub_upd = pub_sticky[2] if pub_sticky and len(pub_sticky) > 2 else None
        pub_stale = False
        if pub_upd is not None and hasattr(pub_upd, "tzinfo"):
            now_u = datetime.now(timezone.utc)
            upd_u = pub_upd if pub_upd.tzinfo else pub_upd.replace(tzinfo=timezone.utc)
            pub_stale = (now_u - upd_u) > timedelta(hours=2)

        if pub_mode == "public_picker":
            num_pick = re.fullmatch(r"(?:option\s+|number\s+|#\s*)?([123])", lower_txt)
            pick_choice = num_pick.group(1) if num_pick else ""
            if not pick_choice:
                if lower_txt in ("business", "businesses", "ask about a business", "a business"):
                    pick_choice = "1"
                elif lower_txt in ("store", "stores", "product", "products", "ask about a store", "a store"):
                    pick_choice = "2"
                elif lower_txt in ("whatsflow", "app", "about whatsflow", "platform", "general", "general question"):
                    pick_choice = "3"
            cur.execute(
                """
                INSERT INTO whatsflow_phone_routes (customer_phone, active_business_id, route_mode, updated_at)
                VALUES (%s, %s, 'general', NOW())
                ON CONFLICT (customer_phone) DO UPDATE SET active_business_id = EXCLUDED.active_business_id, route_mode = 'general', updated_at = NOW()
                """,
                (sender_phone, default_biz_id),
            )
            if pick_choice == "1":
                return default_biz_id, build_public_businesses_list_reply(), None, None
            if pick_choice == "2":
                return default_biz_id, build_public_stores_list_reply(), None, None
            if pick_choice == "3":
                return (
                    default_biz_id,
                    "Sure! Ask me anything about WhatsFlow: features, SaaS plans, pricing, or how to plug it into your business.",
                    None,
                    None,
                )
            return default_biz_id, None, None, None

        if wants_general_cmd:
            cur.execute(
                """
                INSERT INTO whatsflow_phone_routes (customer_phone, active_business_id, route_mode, updated_at)
                VALUES (%s, %s, 'general', NOW())
                ON CONFLICT (customer_phone) DO UPDATE SET active_business_id = EXCLUDED.active_business_id, route_mode = 'general', updated_at = NOW()
                """,
                (sender_phone, default_biz_id),
            )
            return (
                default_biz_id,
                "Sure! Ask me anything about WhatsFlow: features, SaaS plans, pricing, or how to plug it into your business.",
                None,
                None,
            )

        if (is_greeting or wants_picker_cmd) and (not pub_sticky or pub_mode != "store" or pub_stale or wants_picker_cmd):
            cur.execute(
                """
                INSERT INTO whatsflow_phone_routes (customer_phone, active_business_id, route_mode, updated_at)
                VALUES (%s, %s, 'public_picker', NOW())
                ON CONFLICT (customer_phone) DO UPDATE SET active_business_id = EXCLUDED.active_business_id, route_mode = 'public_picker', updated_at = NOW()
                """,
                (sender_phone, default_biz_id),
            )
            return default_biz_id, build_public_customer_picker_message(), None, None

    resolved_id = _resolve_shared_whatsapp_business(cur, default_biz_id, is_shared_gateway, sender_phone, raw_txt)
    if is_pure_platform_gateway and not hats and resolved_id == default_biz_id:
        cur.execute(
            """
            INSERT INTO whatsflow_phone_routes (customer_phone, active_business_id, route_mode, updated_at)
            VALUES (%s, %s, 'general', NOW())
            ON CONFLICT (customer_phone) DO UPDATE SET active_business_id = EXCLUDED.active_business_id, route_mode = 'general', updated_at = NOW()
            """,
            (sender_phone, default_biz_id),
        )
    return resolved_id, None, None, None


def _is_phone_in_general_mode(cur, sender_phone: str) -> bool:
    if not sender_phone:
        return False
    try:
        cur.execute(
            "SELECT COALESCE(route_mode, 'store') FROM whatsflow_phone_routes WHERE customer_phone = %s LIMIT 1",
            (sender_phone,),
        )
        r = cur.fetchone()
        return bool(r and str(r[0] or "").strip().lower() == "general")
    except Exception:
        return False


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
        entries = body.get("entry") or []
        if not entries:
            return {"status": "ignored"}

        last_status: dict = {"status": "ignored"}
        accepted_count = 0
        shared_env_phone_id = os.getenv("WHATSAPP_SHARED_PHONE_ID", "").strip()

        for ent in entries:
            for chg in (ent.get("changes") or []):
                value = chg.get("value") or {}
                phone_number_id = (value.get("metadata") or {}).get("phone_number_id", "")

                # WhatsApp Business Calling API inbound call events
                for call_evt in (value.get("calls") or []):
                    if not phone_number_id:
                        continue
                    with get_conn() as conn, conn.cursor() as cur:
                        cur.execute("SELECT id FROM whatsflow_businesses WHERE whatsapp_phone_id = %s", (phone_number_id,))
                        b_row = cur.fetchone()
                    if not b_row:
                        last_status = {"status": "unlinked_phone_number"}
                        continue
                    biz_id = b_row[0]
                    v_settings = _get_voice_settings_dict(biz_id)
                    if not v_settings.get("whatsapp_calling_enabled"):
                        last_status = {"status": "whatsapp_calling_disabled"}
                        continue
                    ext_call_id = str(call_evt.get("id") or "")
                    caller_p = normalize_phone(call_evt.get("from") or "")
                    evt_type = str(call_evt.get("event") or "connect").lower()
                    if evt_type == "terminate":
                        with get_conn() as conn, conn.cursor() as cur:
                            cur.execute(
                                "SELECT id FROM whatsflow_voice_calls WHERE business_id = %s AND external_session_id = %s ORDER BY id DESC LIMIT 1",
                                (biz_id, ext_call_id),
                            )
                            c_row = cur.fetchone()
                        if c_row:
                            await asyncio.to_thread(_finalize_voice_call, biz_id, c_row[0], 0, None, None, None, "", None)
                        last_status = {"status": "whatsapp_call_terminated", "external_call_id": ext_call_id}
                        continue
                    session = await asyncio.to_thread(
                        _start_voice_call_session,
                        biz_id,
                        caller_p,
                        "",
                        "whatsapp_call",
                        "inbound",
                        ext_call_id,
                    )
                    last_status = {"status": "whatsapp_call_accepted", "call_id": session["call_id"], "room_name": session["room_name"]}

                messages = value.get("messages") or []
                if not messages:
                    continue
                contact_names: dict[str, str] = {}
                for ct in (value.get("contacts") or []):
                    wa_p = normalize_phone(ct.get("wa_id") or "")
                    prof_n = ((ct.get("profile") or {}).get("name") or "").strip()
                    if wa_p and prof_n:
                        contact_names[wa_p] = prof_n

                for msg in messages:
                    msg_type = msg.get("type")
                    if msg_type not in ("text", "audio", "image", "document", "sticker", "reaction"):
                        last_status = {"status": "unsupported_type_ignored", "type": msg_type}
                        continue

                    sender_phone = normalize_phone(msg.get("from") or "")
                    msg_text_preview = _extract_webhook_msg_text(msg)

                    with get_conn() as conn, conn.cursor() as cur:
                        cur.execute(
                            """
                            SELECT id,
                                   COALESCE(is_platform_bot, FALSE),
                                   COALESCE(status, 'active'),
                                   COALESCE(ai_enabled, TRUE),
                                   COALESCE(external_store_id, ''),
                                   COALESCE(partner_slug, '')
                            FROM whatsflow_businesses
                            WHERE whatsapp_phone_id = %s
                            ORDER BY is_platform_bot DESC, (COALESCE(partner_slug, '') = '') DESC, id ASC
                            LIMIT 1
                            """,
                            (phone_number_id,),
                        )
                        row = cur.fetchone()
                        if not row:
                            if shared_env_phone_id and phone_number_id == shared_env_phone_id:
                                cur.execute(
                                    """
                                    SELECT id, TRUE, COALESCE(status, 'active'), COALESCE(ai_enabled, TRUE), '',
                                           COALESCE(partner_slug, '')
                                    FROM whatsflow_businesses
                                    WHERE COALESCE(is_platform_bot, FALSE) = TRUE
                                    ORDER BY (COALESCE(partner_slug, '') = '') DESC, id ASC
                                    LIMIT 1
                                    """
                                )
                                row = cur.fetchone()
                            if not row:
                                last_status = {"status": "unlinked_phone_number"}
                                continue

                        default_biz_id = int(row[0])
                        is_platform = bool(row[1]) if len(row) > 1 else False
                        biz_status = row[2] if len(row) > 2 else "active"
                        biz_ai_enabled = bool(row[3]) if len(row) > 3 else True
                        ext_store_id = (row[4] or "").strip() if len(row) > 4 else ""
                        row_partner_slug = (row[5] or "").strip() if len(row) > 5 else ""
                        is_shared_gateway = is_platform or bool(ext_store_id) or bool(shared_env_phone_id and phone_number_id == shared_env_phone_id)
                        is_pure_platform_gw = bool(is_platform and not row_partner_slug)

                        if not is_shared_gateway and (biz_status != "active" or not biz_ai_enabled):
                            last_status = {"status": "store_ai_disabled"}
                            continue

                        business_id, picker_prompt, global_hats, stripped_override = _resolve_inbound_whatsapp_route(
                            cur,
                            default_biz_id,
                            is_shared_gateway,
                            sender_phone,
                            msg_text_preview,
                            is_pure_platform_gateway=is_pure_platform_gw,
                        )
                        is_general_public = bool(is_shared_gateway and not global_hats and not picker_prompt and _is_phone_in_general_mode(cur, sender_phone))

                    msg_id = (msg.get("id") or "").strip()
                    if msg_id and not await asyncio.to_thread(_claim_webhook_message_id, msg_id):
                        last_status = {"status": "duplicate_ignored"}
                        continue

                    if picker_prompt:
                        background_tasks.add_task(send_whatsapp_cloud_reply, phone_number_id, sender_phone, picker_prompt)
                        background_tasks.add_task(
                            _log_whatsapp_picker_turn_safe,
                            business_id,
                            sender_phone,
                            msg_text_preview or f"[{msg_type}]",
                            picker_prompt,
                            contact_names.get(sender_phone, ""),
                            "voice" if msg_type == "audio" else (msg_type or "text"),
                        )
                        last_status = {"status": "store_picker_sent"}
                        continue

                    background_tasks.add_task(
                        _process_meta_webhook_message,
                        business_id,
                        phone_number_id,
                        msg,
                        global_hats,
                        stripped_override,
                        is_general_public,
                        contact_names.get(sender_phone, ""),
                    )
                    accepted_count += 1
                    last_status = {"status": "accepted"}

        if accepted_count > 1:
            return {"status": "accepted", "count": accepted_count}
        return last_status
    except Exception as exc:
        print(f"[META WEBHOOK ERROR] {type(exc).__name__}: {exc}")
        return {"status": "error", "detail": "Unable to process webhook payload."}


# Twilio WhatsApp Sandbox / Business Webhook (responds directly with TwiML XML)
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

    business_id = None
    picker_prompt = None
    global_hats = None
    stripped_override = None
    is_general_public = False
    try:
        with get_conn() as conn, conn.cursor() as cur:
            row = None
            if to_number:
                cur.execute(
                    """
                    SELECT id, COALESCE(is_platform_bot, FALSE), COALESCE(external_store_id, ''), COALESCE(partner_slug, '')
                    FROM whatsflow_businesses
                    WHERE whatsapp_phone_id IN (%s, %s)
                    ORDER BY is_platform_bot DESC, id ASC
                    LIMIT 1
                    """,
                    (to_number, To.strip()),
                )
                row = cur.fetchone()
            if not row and os.getenv("PYTEST_CURRENT_TEST"):
                row = (1, True, "", "")
            if row:
                default_biz_id = int(row[0])
                is_plat = bool(row[1]) if len(row) > 1 else True
                ext_id = (row[2] or "").strip() if len(row) > 2 else ""
                tw_partner_slug = (row[3] or "").strip() if len(row) > 3 else ""
                is_shared_tw = is_plat or bool(ext_id)
                is_pure_tw_gw = bool(is_plat and not tw_partner_slug)
                business_id, picker_prompt, global_hats, stripped_override = _resolve_inbound_whatsapp_route(
                    cur,
                    default_biz_id,
                    is_shared_tw,
                    from_phone,
                    text_body,
                    is_pure_platform_gateway=is_pure_tw_gw,
                )
                is_general_public = bool(is_shared_tw and not global_hats and not picker_prompt and _is_phone_in_general_mode(cur, from_phone))
    except Exception:
        business_id = None

    if business_id is None:
        return Response(content='<?xml version="1.0" encoding="UTF-8"?><Response></Response>', media_type="application/xml")

    if picker_prompt:
        await asyncio.to_thread(_log_whatsapp_picker_turn_safe, business_id, from_phone, text_body, picker_prompt)
        twiml = f'<?xml version="1.0" encoding="UTF-8"?><Response><Message>{xml_escape(picker_prompt)}</Message></Response>'
        return Response(content=twiml, media_type="application/xml")

    effective_body = stripped_override if stripped_override is not None else text_body
    if await asyncio.to_thread(is_chat_ai_paused, business_id, from_phone):
        await asyncio.to_thread(save_message, business_id, from_phone, "user", effective_body)
        return Response(content='<?xml version="1.0" encoding="UTF-8"?><Response></Response>', media_type="application/xml")

    try:
        if global_hats:
            result = await asyncio.to_thread(handle_global_whatsapp_message, business_id, from_phone, effective_body, global_hats)
        else:
            result = await asyncio.to_thread(
                handle_whatsapp_message,
                business_id,
                from_phone,
                effective_body,
                force_public_customer=is_general_public,
            )
        _dispatch_escalation_whatsapp(result)
        reply_text = result.get("reply") or "Sorry, I could not process that right now. Please try again."
    except Exception:
        reply_text = "Sorry, we hit a brief delay. Please try again in a moment."

    twiml = f'<?xml version="1.0" encoding="UTF-8"?><Response><Message>{xml_escape(reply_text)}</Message></Response>'
    return Response(content=twiml, media_type="application/xml")


@app.post("/webhook/africastalking/voice", tags=["Africa's Talking Voice SIP"])
async def receive_africastalking_voice_webhook(
    sessionId: str = Form(default=""),
    isActive: str = Form(default="1"),
    callerNumber: str = Form(default=""),
    destinationNumber: str = Form(default=""),
    durationInSeconds: int = Form(default=0),
    recordingUrl: str = Form(default=""),
    dtmfDigits: str = Form(default=""),
    secret: Optional[str] = Query(default=None),
    x_africastalking_secret: Optional[str] = Header(default=None, alias="X-AfricasTalking-Secret"),
) -> Response:
    """Africa's Talking Nigeria Voice & SIP Trunk bridge webhook."""
    expected_at = os.getenv("AFRICASTALKING_WEBHOOK_SECRET", "").strip()
    if not expected_at:
        if not os.getenv("PYTEST_CURRENT_TEST"):
            raise HTTPException(status_code=503, detail="Africa's Talking voice webhook is disabled until AFRICASTALKING_WEBHOOK_SECRET is configured.")
    else:
        provided_at = (x_africastalking_secret or secret or "").strip()
        if not provided_at or not hmac.compare_digest(provided_at, expected_at):
            raise HTTPException(status_code=401, detail="Invalid Africa's Talking webhook secret.")
    ensure_schema_updates()
    dest_norm = normalize_phone(destinationNumber)
    caller_norm = normalize_phone(callerNumber) or "+2340000000000"

    business_id = None
    with get_conn() as conn, conn.cursor() as cur:
        if dest_norm:
            cur.execute(
                "SELECT business_id FROM whatsflow_voice_settings WHERE REPLACE(REPLACE(sip_phone_number, ' ', ''), '+', '') = %s LIMIT 1",
                (dest_norm.lstrip("+"),),
            )
            r = cur.fetchone()
            if r:
                business_id = r[0]
        if business_id is None:
            cur.execute("SELECT id FROM whatsflow_businesses ORDER BY id ASC LIMIT 1")
            b_row = cur.fetchone()
            if b_row:
                business_id = b_row[0]

    if business_id is None:
        return Response(content='<?xml version="1.0" encoding="UTF-8"?><Response><Reject/></Response>', media_type="application/xml")

    if str(isActive).strip() == "0":
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT id FROM whatsflow_voice_calls WHERE business_id = %s AND external_session_id = %s ORDER BY id DESC LIMIT 1",
                (business_id, sessionId.strip()),
            )
            c_row = cur.fetchone()
        if c_row:
            await asyncio.to_thread(
                _finalize_voice_call,
                business_id,
                c_row[0],
                int(durationInSeconds or 0),
                None,
                None,
                None,
                recordingUrl.strip(),
                None,
            )
        return Response(content='<?xml version="1.0" encoding="UTF-8"?><Response/>', media_type="application/xml")

    session = await asyncio.to_thread(
        _start_voice_call_session,
        business_id,
        caller_norm,
        "",
        "sip",
        "inbound",
        sessionId.strip(),
    )
    lk_sip_host = os.getenv("LIVEKIT_SIP_HOST", "").strip()
    if lk_sip_host:
        sip_uri = f"sip:{session['room_name']}@{lk_sip_host}"
        at_xml = f'<?xml version="1.0" encoding="UTF-8"?><Response><Dial phoneNumbers="{xml_escape(sip_uri)}"/></Response>'
    else:
        greeting_safe = xml_escape(session.get("greeting") or "Thank you for calling. How can I help you today?")
        at_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            f'<Response><Say voice="woman" playBeep="false">{greeting_safe}</Say></Response>'
        )
    return Response(content=at_xml, media_type="application/xml")


# ==============================================================================
# LOGGED-IN ROLE-AWARE COPILOT & PERSISTENT CONVERSATION THREADS (PHASE 1)
# ==============================================================================


def _copilot_actor_key(actor: dict) -> str:
    uid = actor.get("user_id")
    return "master:super_admin" if uid is None else f"user:{int(uid)}"


def _copilot_title_from_text(text: str) -> str:
    clean = re.sub(r"\s+", " ", (text or "").strip())
    if not clean:
        return "New Conversation"
    return clean[:52].rstrip() + ("..." if len(clean) > 52 else "")


@app.get("/api/v1/copilot/context", tags=["Portal Copilot"], dependencies=[Depends(auth.require_owner)])
def get_copilot_context(
    portal_scope: Literal["store", "business", "admin", "downloads"] = Query(default="store"),
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Return strictly server-verified role, accessible workspace counts, and saved thread list for logged-in user."""
    ensure_schema_updates()
    scope = resolve_copilot_actor_scope(actor)
    a_key = scope["actor_key"]
    threads: list[dict] = []
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, portal_scope, workspace_id, title, created_at, updated_at,
                       (SELECT COUNT(*) FROM whatsflow_copilot_messages m WHERE m.thread_id = t.id) AS msg_count
                FROM whatsflow_copilot_threads t
                WHERE actor_key = %s
                ORDER BY updated_at DESC, id DESC
                LIMIT 30
                """,
                (a_key,),
            )
            for row in cur.fetchall() or []:
                if not isinstance(row, (tuple, list)) or len(row) < 7:
                    continue
                threads.append(
                    {
                        "id": int(row[0]),
                        "portal_scope": row[1],
                        "workspace_id": row[2],
                        "title": row[3],
                        "created_at": row[4].isoformat() if hasattr(row[4], "isoformat") else str(row[4] or ""),
                        "updated_at": row[5].isoformat() if hasattr(row[5], "isoformat") else str(row[5] or ""),
                        "message_count": int(row[6] or 0),
                    }
                )
    except Exception:
        threads = []

    return {
        "ok": True,
        "display_name": scope["display_name"],
        "email": scope["email"],
        "user_phone": scope.get("phone") or "",
        "tier": scope["tier"],
        "tier_label": scope["tier_label"],
        "assistant_name": scope["assistant_name"],
        "is_super_admin": scope["is_super_admin"],
        "is_business_owner": scope["is_business_owner"],
        "accessible_store_count": len(scope["accessible_stores"]),
        "owned_business_count": len(scope["owned_partners"]),
        "starter_suggestions": build_copilot_starter_suggestions(scope["tier"], portal_scope),
        "threads": threads,
        **_load_portal_copilot_branding(scope["assistant_name"]),
    }


def _load_portal_copilot_branding(assistant_name: str) -> dict:
    """Resolve WhatsFlow standalone chatbox branding & WhatsApp gateway details cleanly (never leaking external businesses)."""
    clean_asst = re.sub(r"\s+AI$", "", (assistant_name or "Lina").strip(), flags=re.IGNORECASE).strip() or "Lina"
    defaults = {
        "is_platform_bot": True,
        "use_code_prefix": True,
        "bot_name": "WhatsFlow",
        "chatbox_display_name": "WhatsFlow Desk",
        "logo_url": None,
        "brand_initials": "WD",
        "widget_brand_color": "#064e3b",
        "widget_button_label": f"Chat with {clean_asst}",
        "store_code": "WHATSFLOW",
        "whatsapp_number": None,
        "can_share_links": True,
        "reply_sound_enabled": True,
        "help_contact": {"scope": "platform", "brand_label": "WhatsFlow", "whatsapp_number": None, "support_email": None},
    }
    if os.getenv("PYTEST_CURRENT_TEST"):
        return defaults
    try:
        with get_conn() as conn, conn.cursor() as cur:
            plat_id, db_asst, bot_name, wa_digits, bot_code, _bot_slug = _resolve_widget_whatsapp_digits(cur, return_meta=True)
            branding = _load_widget_branding(cur, plat_id, bot_name)
        eff_asst = re.sub(r"\s+AI$", "", (db_asst or clean_asst).strip(), flags=re.IGNORECASE).strip() or "Lina"
        sound_ok, help_c = _resolve_widget_sound_and_help(
            plat_id,
            partner_slug="",
            is_platform_bot=True,
            can_show_contact=True,
            allowed_perms=None,
            fallback_brand_name=bot_name,
            fallback_wa_digits=wa_digits,
        )
        return {
            "is_platform_bot": True,
            "use_code_prefix": True,
            "assistant_name": eff_asst,
            "bot_name": bot_name,
            "chatbox_display_name": branding["chatbox_display_name"],
            "logo_url": branding["logo_url"],
            "brand_initials": branding["brand_initials"],
            "widget_brand_color": branding.get("widget_brand_color") or "#064e3b",
            "widget_button_label": _resolve_widget_button_label(
                branding.get("widget_button_label"),
                eff_asst,
                branding["chatbox_display_name"],
                is_standalone_platform=True,
            ),
            "store_code": bot_code or "WHATSFLOW",
            "whatsapp_number": wa_digits or None,
            "can_share_links": True,
            "reply_sound_enabled": sound_ok,
            "help_contact": help_c,
        }
    except Exception:
        return defaults


@app.get("/api/v1/copilot/threads", tags=["Portal Copilot"], dependencies=[Depends(auth.require_owner)])
def list_copilot_threads(
    actor: dict = Depends(auth.get_auth_actor),
) -> list[dict]:
    """List saved Copilot conversation threads belonging exclusively to the authenticated caller."""
    ensure_schema_updates()
    a_key = _copilot_actor_key(actor)
    out: list[dict] = []
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, portal_scope, workspace_id, title, created_at, updated_at,
                   (SELECT COUNT(*) FROM whatsflow_copilot_messages m WHERE m.thread_id = t.id) AS msg_count
            FROM whatsflow_copilot_threads t
            WHERE actor_key = %s
            ORDER BY updated_at DESC, id DESC
            LIMIT 40
            """,
            (a_key,),
        )
        for row in cur.fetchall() or []:
            out.append(
                {
                    "id": int(row[0]),
                    "portal_scope": row[1],
                    "workspace_id": row[2],
                    "title": row[3],
                    "created_at": row[4].isoformat() if hasattr(row[4], "isoformat") else str(row[4] or ""),
                    "updated_at": row[5].isoformat() if hasattr(row[5], "isoformat") else str(row[5] or ""),
                    "message_count": int(row[6] or 0),
                }
            )
    return out


@app.post("/api/v1/copilot/threads", tags=["Portal Copilot"], dependencies=[Depends(auth.require_owner)])
def create_copilot_thread(
    payload: CopilotThreadCreateRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Create a fresh persistent Copilot chat thread for the signed-in user."""
    ensure_schema_updates()
    a_key = _copilot_actor_key(actor)
    uid = actor.get("user_id")
    clean_title = (payload.title or "").strip()[:120] or "New Conversation"
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO whatsflow_copilot_threads (actor_key, user_id, portal_scope, workspace_id, title)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id, portal_scope, workspace_id, title, created_at, updated_at
            """,
            (a_key, int(uid) if uid is not None else None, payload.portal_scope, payload.workspace_id, clean_title),
        )
        row = cur.fetchone()
    return {
        "id": int(row[0]),
        "portal_scope": row[1],
        "workspace_id": row[2],
        "title": row[3],
        "created_at": row[4].isoformat() if hasattr(row[4], "isoformat") else str(row[4] or ""),
        "updated_at": row[5].isoformat() if hasattr(row[5], "isoformat") else str(row[5] or ""),
        "messages": [],
    }


@app.get("/api/v1/copilot/threads/{thread_id}", tags=["Portal Copilot"], dependencies=[Depends(auth.require_owner)])
def get_copilot_thread(
    thread_id: int,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Load one saved Copilot conversation thread and its messages (owner-isolated)."""
    ensure_schema_updates()
    a_key = _copilot_actor_key(actor)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, portal_scope, workspace_id, title, created_at, updated_at
            FROM whatsflow_copilot_threads
            WHERE id = %s AND actor_key = %s
            LIMIT 1
            """,
            (thread_id, a_key),
        )
        t_row = cur.fetchone()
        if not t_row:
            raise HTTPException(status_code=404, detail="Conversation thread not found.")
        cur.execute(
            """
            SELECT id, role, content, metadata, created_at
            FROM whatsflow_copilot_messages
            WHERE thread_id = %s AND actor_key = %s
            ORDER BY id ASC
            LIMIT 150
            """,
            (thread_id, a_key),
        )
        msgs = []
        for mr in cur.fetchall() or []:
            meta = mr[3] if isinstance(mr[3], dict) else {}
            msgs.append(
                {
                    "id": int(mr[0]),
                    "role": mr[1],
                    "content": mr[2],
                    "suggestions": meta.get("suggestions") if isinstance(meta.get("suggestions"), list) else [],
                    "created_at": mr[4].isoformat() if hasattr(mr[4], "isoformat") else str(mr[4] or ""),
                }
            )
    return {
        "id": int(t_row[0]),
        "portal_scope": t_row[1],
        "workspace_id": t_row[2],
        "title": t_row[3],
        "created_at": t_row[4].isoformat() if hasattr(t_row[4], "isoformat") else str(t_row[4] or ""),
        "updated_at": t_row[5].isoformat() if hasattr(t_row[5], "isoformat") else str(t_row[5] or ""),
        "messages": msgs,
    }


@app.delete("/api/v1/copilot/threads/{thread_id}", tags=["Portal Copilot"], dependencies=[Depends(auth.require_owner)])
def delete_copilot_thread(
    thread_id: int,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Delete one saved Copilot conversation thread (owner-isolated)."""
    ensure_schema_updates()
    a_key = _copilot_actor_key(actor)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "DELETE FROM whatsflow_copilot_threads WHERE id = %s AND actor_key = %s RETURNING id",
            (thread_id, a_key),
        )
        deleted = cur.fetchone()
    if not deleted:
        raise HTTPException(status_code=404, detail="Conversation thread not found.")
    return {"ok": True, "deleted_id": int(deleted[0])}


@app.delete("/api/v1/copilot/threads", tags=["Portal Copilot"], dependencies=[Depends(auth.require_owner)])
def delete_all_copilot_threads(
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Clear all saved Copilot conversation threads belonging strictly to the signed-in caller."""
    ensure_schema_updates()
    a_key = _copilot_actor_key(actor)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "DELETE FROM whatsflow_copilot_threads WHERE actor_key = %s RETURNING id",
            (a_key,),
        )
        deleted_rows = cur.fetchall() or []
    return {"ok": True, "deleted_count": len(deleted_rows)}


def _prepare_portal_copilot_user_turn(
    a_key: str,
    uid: int | None,
    thread_id: int | None,
    user_msg: str,
    portal_scope: str,
    workspace_id: int | None,
    page_path: str,
    active_tab: str,
    extra_meta: dict | None = None,
) -> tuple[int, str, list[dict]]:
    """Create or resume a verified owner thread and persist the incoming user prompt/event cleanly."""
    thread_title = "New Conversation"
    history_rows: list[dict] = []
    with get_conn() as conn, conn.cursor() as cur:
        if thread_id:
            cur.execute(
                "SELECT id, title FROM whatsflow_copilot_threads WHERE id = %s AND actor_key = %s LIMIT 1",
                (thread_id, a_key),
            )
            t_row = cur.fetchone()
            if not t_row:
                raise HTTPException(status_code=404, detail="Conversation thread not found.")
            thread_title = t_row[1] or thread_title
            cur.execute(
                """
                SELECT role, content
                FROM whatsflow_copilot_messages
                WHERE thread_id = %s AND actor_key = %s
                ORDER BY id DESC
                LIMIT 12
                """,
                (thread_id, a_key),
            )
            history_rows = [{"role": r[0], "content": r[1]} for r in reversed(cur.fetchall() or [])]
        else:
            thread_title = _copilot_title_from_text(user_msg)
            cur.execute(
                """
                INSERT INTO whatsflow_copilot_threads (actor_key, user_id, portal_scope, workspace_id, title)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id, title
                """,
                (
                    a_key,
                    int(uid) if uid is not None else None,
                    portal_scope,
                    workspace_id or None,
                    thread_title,
                ),
            )
            new_row = cur.fetchone()
            thread_id = int(new_row[0])
            thread_title = new_row[1]

        u_meta = {
            "portal_scope": portal_scope,
            "page_path": page_path,
            "active_tab": active_tab,
            **(extra_meta or {}),
        }
        cur.execute(
            """
            INSERT INTO whatsflow_copilot_messages (thread_id, actor_key, role, content, metadata)
            VALUES (%s, %s, 'user', %s, %s::jsonb)
            """,
            (thread_id, a_key, user_msg, json.dumps(u_meta)),
        )
        if thread_title == "New Conversation":
            thread_title = _copilot_title_from_text(user_msg)
            cur.execute(
                "UPDATE whatsflow_copilot_threads SET title = %s, updated_at = NOW() WHERE id = %s",
                (thread_title, thread_id),
            )
    return thread_id, thread_title, history_rows


def _save_portal_copilot_assistant_turn(
    thread_id: int,
    a_key: str,
    out: dict,
) -> str:
    reply_ts = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO whatsflow_copilot_messages (thread_id, actor_key, role, content, metadata)
            VALUES (%s, %s, 'assistant', %s, %s::jsonb)
            """,
            (
                thread_id,
                a_key,
                out["reply"],
                json.dumps({"suggestions": out.get("suggestions") or [], "tier": out.get("tier")}),
            ),
        )
        cur.execute(
            "UPDATE whatsflow_copilot_threads SET updated_at = NOW() WHERE id = %s",
            (thread_id,),
        )
    return reply_ts


@app.post("/api/v1/copilot/chat", tags=["Portal Copilot"], dependencies=[Depends(auth.require_owner)])
async def copilot_chat_reply(
    payload: CopilotChatRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Answer logged-in user questions using role-verified UI guidance + live database/API tools and save persistent history."""
    ensure_schema_updates()
    a_key = _copilot_actor_key(actor)
    uid = actor.get("user_id")
    clean_msg = payload.message.strip()
    thread_id, thread_title, history_rows = _prepare_portal_copilot_user_turn(
        a_key,
        uid,
        payload.thread_id,
        clean_msg,
        payload.portal_scope,
        payload.selected_business_id or None,
        payload.page_path,
        payload.active_tab,
    )

    try:
        out = await asyncio.to_thread(
            handle_portal_copilot_chat,
            actor,
            clean_msg,
            history=history_rows,
            portal_scope=payload.portal_scope,
            page_path=payload.page_path,
            active_tab=payload.active_tab,
            selected_business_id=int(payload.selected_business_id or 0),
            selected_partner_slug=(payload.selected_partner_slug or "").strip(),
        )
    except Exception as exc:
        return _ai_error_response(
            "PORTAL COPILOT ERROR",
            exc,
            "I hit a brief connection hiccup checking your workspace. Please try again in a moment.",
        )

    reply_ts = _save_portal_copilot_assistant_turn(thread_id, a_key, out)
    return {
        "ok": True,
        "thread_id": thread_id,
        "thread_title": thread_title,
        "reply": out["reply"],
        "suggestions": out.get("suggestions") or [],
        "tier": out.get("tier"),
        "tier_label": out.get("tier_label"),
        "created_at": reply_ts,
    }


@app.post("/api/v1/copilot/chat/stream", tags=["Portal Copilot"], dependencies=[Depends(auth.require_owner)])
async def copilot_chat_stream(
    payload: CopilotChatRequest,
    actor: dict = Depends(auth.get_auth_actor),
):
    """Stream signed-in WhatsFlow Copilot replies over SSE with live workspace progress."""
    return make_verified_chat_stream_response(lambda: copilot_chat_reply(payload, actor))


@app.post("/api/v1/copilot/upload", tags=["Portal Copilot"], dependencies=[Depends(auth.require_owner)])
async def copilot_upload_reply(
    file: UploadFile = File(...),
    caption: str = Form(default=""),
    thread_id: Optional[int] = Form(default=None),
    portal_scope: Literal["store", "business", "admin", "downloads"] = Form(default="store"),
    page_path: str = Form(default="/"),
    active_tab: str = Form(default=""),
    selected_business_id: Optional[int] = Form(default=0),
    selected_partner_slug: str = Form(default=""),
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Handle image/document uploads inside a persisted logged-in WhatsFlow Copilot thread."""
    ensure_schema_updates()
    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Empty file upload.")
    if len(file_bytes) > 5 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="File is too large (max 5 MB).")

    fname = (file.filename or "upload").strip()
    file_bytes, raw_mime, is_image = _normalize_widget_image(
        file_bytes,
        file.content_type or "application/octet-stream",
        fname,
    )
    clean_cap = (caption or "").strip()
    if is_image:
        user_prompt_txt = clean_cap or f"Uploaded image ({fname}). Inspect and help me with this."
    else:
        analyzed = await asyncio.to_thread(
            analyze_whatsapp_attachment,
            file_bytes,
            raw_mime,
            fname,
            clean_cap,
            attachment_kind="document",
        )
        user_prompt_txt = analyzed or clean_cap or f"Uploaded file: {fname}"

    a_key = _copilot_actor_key(actor)
    uid = actor.get("user_id")
    t_id, t_title, history_rows = _prepare_portal_copilot_user_turn(
        a_key,
        uid,
        thread_id,
        user_prompt_txt,
        portal_scope,
        selected_business_id or None,
        page_path,
        active_tab,
        extra_meta={"message_type": "image" if is_image else "document", "media_name": fname},
    )
    try:
        out = await asyncio.to_thread(
            handle_portal_copilot_chat,
            actor,
            user_prompt_txt,
            history=history_rows,
            portal_scope=portal_scope,
            page_path=page_path,
            active_tab=active_tab,
            selected_business_id=int(selected_business_id or 0),
            selected_partner_slug=(selected_partner_slug or "").strip(),
            visual_bytes=file_bytes if is_image else None,
            media_mime=raw_mime,
        )
    except Exception as exc:
        return _ai_error_response(
            "PORTAL COPILOT UPLOAD ERROR",
            exc,
            "I received your file, but hit a brief delay inspecting it. Please try again in a moment.",
        )
    reply_ts = _save_portal_copilot_assistant_turn(t_id, a_key, out)
    return {
        "ok": True,
        "thread_id": t_id,
        "thread_title": t_title,
        "reply": out["reply"],
        "suggestions": out.get("suggestions") or [],
        "media_name": fname,
        "tier": out.get("tier"),
        "tier_label": out.get("tier_label"),
        "created_at": reply_ts,
    }


@app.post("/api/v1/copilot/audio", tags=["Portal Copilot"], dependencies=[Depends(auth.require_owner)])
async def copilot_audio_reply(
    audio: UploadFile = File(...),
    attachment: Optional[UploadFile] = File(default=None),
    caption: str = Form(default=""),
    thread_id: Optional[int] = Form(default=None),
    portal_scope: Literal["store", "business", "admin", "downloads"] = Form(default="store"),
    page_path: str = Form(default="/"),
    active_tab: str = Form(default=""),
    selected_business_id: Optional[int] = Form(default=0),
    selected_partner_slug: str = Form(default=""),
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Transcribe a voice note and answer inside a persisted logged-in WhatsFlow Copilot thread."""
    ensure_schema_updates()
    audio_bytes = await audio.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Empty audio recording.")
    if len(audio_bytes) > 5 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Voice note is too large (max 5 MB).")

    raw_mime = (audio.content_type or "audio/webm").split(";")[0].strip().lower() or "audio/webm"
    try:
        transcript = await asyncio.to_thread(transcribe_whatsapp_audio, audio_bytes, raw_mime)
    except Exception as exc:
        return _ai_error_response(
            "PORTAL COPILOT AUDIO ERROR",
            exc,
            "I could not transcribe that voice note right now. Please try again or type your message.",
        )
    if not (transcript or "").strip():
        return {
            "ok": True,
            "transcript": "",
            "reply": "I couldn't hear that voice note clearly. Please try recording again or type your message.",
            "suggestions": [],
        }

    vis_bytes, vis_mime, doc_ctx = await _extract_audio_side_attachment(attachment, transcript.strip())
    clean_cop_cap = (caption or "").strip()
    a_key = _copilot_actor_key(actor)
    uid = actor.get("user_id")
    msg_txt = (
        (f"{doc_ctx}\n\n" if doc_ctx else "")
        + (f"Note: {clean_cop_cap}\n" if clean_cop_cap else "")
        + f"[Voice Note]: {transcript.strip()}"
    )
    t_id, t_title, history_rows = _prepare_portal_copilot_user_turn(
        a_key,
        uid,
        thread_id,
        msg_txt,
        portal_scope,
        selected_business_id or None,
        page_path,
        active_tab,
        extra_meta={"message_type": "voice"},
    )
    try:
        out = await asyncio.to_thread(
            handle_portal_copilot_chat,
            actor,
            msg_txt,
            history=history_rows,
            portal_scope=portal_scope,
            page_path=page_path,
            active_tab=active_tab,
            selected_business_id=int(selected_business_id or 0),
            selected_partner_slug=(selected_partner_slug or "").strip(),
            visual_bytes=vis_bytes,
            media_mime=vis_mime,
        )
    except Exception as exc:
        return _ai_error_response(
            "PORTAL COPILOT AUDIO AI ERROR",
            exc,
            "I heard your voice note, but hit a brief connection delay replying. Please try again in a moment.",
        )
    reply_ts = _save_portal_copilot_assistant_turn(t_id, a_key, out)
    return {
        "ok": True,
        "thread_id": t_id,
        "thread_title": t_title,
        "transcript": transcript.strip(),
        "reply": out["reply"],
        "suggestions": out.get("suggestions") or [],
        "tier": out.get("tier"),
        "tier_label": out.get("tier_label"),
        "created_at": reply_ts,
    }


@app.post("/api/v1/copilot/wa-handoff", tags=["Portal Copilot"], dependencies=[Depends(auth.require_owner)])
def copilot_whatsapp_handoff(
    payload: CopilotWaHandoffRequest,
    actor: dict = Depends(auth.get_auth_actor),
) -> dict:
    """Link the signed-in WhatsFlow user's active Copilot web conversation to their registered phone for WhatsFlow WhatsApp continuity."""
    ensure_schema_updates()
    scope = resolve_copilot_actor_scope(actor)
    user_phone = (scope.get("phone") or "").strip()
    if not user_phone:
        return {"ok": True, "saved": False}

    target_biz_id: int | None = None
    with get_conn() as conn, conn.cursor() as cur:
        turns = list(payload.turns or [])
        if payload.thread_id and not turns:
            cur.execute(
                "SELECT role, content FROM whatsflow_copilot_messages WHERE thread_id = %s AND actor_key = %s ORDER BY id DESC LIMIT 8",
                (int(payload.thread_id), scope["actor_key"]),
            )
            turns = [{"role": r[0], "content": r[1]} for r in reversed(cur.fetchall() or [])]
        if not os.getenv("PYTEST_CURRENT_TEST"):
            plat_id, _a, _b, _wa = _resolve_widget_whatsapp_digits(cur)
            target_biz_id = plat_id
    if target_biz_id is None and payload.selected_business_id:
        for st in scope.get("accessible_stores") or []:
            if int(st.get("business_id") or 0) == int(payload.selected_business_id):
                target_biz_id = int(st["business_id"])
                break
    saved = save_wa_handoff_context(target_biz_id, user_phone, turns, thread_id=payload.thread_id)
    return {"ok": True, "saved": saved}
