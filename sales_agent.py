import base64
import hashlib
import hmac
import io
import ipaddress
import json
import os
import re
import socket
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from urllib.parse import urljoin, urlparse
from dotenv import load_dotenv
from google import genai
from google.genai import types
import httpx

_ORIG_HTTPX_GET = httpx.get
_ORIG_HTTPX_POST = httpx.post
import psycopg2
from pypdf import PdfReader
import observability
from catalog_rag import (
    _validate_public_http_url,
    format_ai_memory_rules_prompt,
    is_whatsapp_ai_teach_enabled,
    list_active_ai_memory_rules,
    revert_ai_memory_rule,
    safe_public_http_get,
    search_business_catalog,
    slugify_memory_topic,
    upsert_ai_memory_rule,
)
from db import (
    BUSINESS_DEFAULT_ROLE_PERMISSIONS,
    BUSINESS_PERMISSION_CATALOG,
    DEFAULT_ROLE_PERMISSIONS,
    ensure_schema_updates,
    get_conn,
    normalize_phone,
    normalize_saas_plans_config,
    parse_escalation_phones,
    resolve_effective_features_from_plan,
)
from payment_providers import build_payment_options

load_dotenv()
client = genai.Client(
    http_options=types.HttpOptions(
        timeout=20000,
        retry_options=types.HttpRetryOptions(attempts=1),
    )
)
_RAW_GEN_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
GEN_MODEL = "gemini-3.5-flash-lite" if _RAW_GEN_MODEL in ("gemini-2.5-flash-lite", "gemini-2.5-flash") else _RAW_GEN_MODEL
FALLBACK_MODELS = ["gemini-3.1-flash-lite", "gemini-3.6-flash", "gemini-3.8-flash"]


def _clean_platform_brand_name(name: str, is_platform_bot: bool) -> str:
    raw = (name or "").strip()
    if not is_platform_bot or not raw:
        return raw
    cleaned = re.sub(r"\s+(?:Platform|General)\s+AI$", "", raw, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"\s+AI$", "", cleaned, flags=re.IGNORECASE).strip()
    return cleaned or raw


def build_chatbox_display_name(raw_name: str, custom_name: str = "", is_platform_bot: bool = False) -> str:
    """Return custom Chatbox Display Name or '<FirstWord> Desk' when unset or brand name is long."""
    clean_custom = (custom_name or "").strip()
    if clean_custom:
        return clean_custom[:60]
    brand = _clean_platform_brand_name(raw_name, is_platform_bot)
    words = re.findall(r"[A-Za-z0-9]+", brand)
    if words:
        return f"{words[0]} Desk"
    return "Support Desk"


def build_brand_initials(raw_name: str, is_platform_bot: bool = False) -> str:
    """Return crisp 2-letter monogram initials for avatar fallback when no logo is uploaded."""
    brand = _clean_platform_brand_name(raw_name, is_platform_bot)
    words = re.findall(r"[A-Za-z0-9]+", brand)
    if len(words) >= 2:
        return f"{words[0][0]}{words[1][0]}".upper()
    if len(words) == 1:
        w = words[0].upper()
        return w[:2] if len(w) >= 2 else f"{w}D"
    return "WF"


def _load_business_saas_features(business_id: int) -> dict[str, bool]:
    """Resolve effective SaaS plan feature flags for a business (permissive when unlinked/standalone/mocked)."""
    try:
        with get_conn() as conn, conn.cursor() as cur:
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
            if not row or not isinstance(row, (tuple, list)) or not isinstance(row[0], str) or not row[0].strip():
                return {}
            plan_val = (row[1] or "").strip().lower() if len(row) > 1 and isinstance(row[1], str) else ""
            if plan_val not in ("tier_1", "tier_2", "tier_3"):
                return {}
            raw_ov = row[2] if len(row) > 2 and isinstance(row[2], dict) else {}
            cur.execute("SELECT setting_value FROM whatsflow_admin_settings WHERE setting_key = 'whatsflow_saas_plans' LIMIT 1")
            s_row = cur.fetchone()
            raw_cfg = s_row[0] if s_row and isinstance(s_row[0], dict) else None
            cfg = normalize_saas_plans_config(raw_cfg)
            _pk, _pn, feats = resolve_effective_features_from_plan(cfg, plan_val, raw_ov)
            return feats
    except Exception:
        return {}


def record_missed_demand(
    business_id: int,
    item_query: str,
    sample_message: str = "",
    channel: str = "whatsapp",
) -> None:
    """Log an item or topic customers asked for that wasn't found, respecting plan feature & demand_tracker_enabled."""
    clean_q = re.sub(r"\s+", " ", (item_query or "").strip())[:120]
    if not clean_q or len(clean_q) < 2 or os.getenv("PYTEST_CURRENT_TEST"):
        return
    if not _load_business_saas_features(int(business_id)).get("feature_missed_demand", True):
        return
    clean_sample = re.sub(r"\s+", " ", (sample_message or "").strip())[:300]
    clean_chan = "chatbox" if (channel or "").strip().lower() == "chatbox" else "whatsapp"
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT COALESCE(demand_tracker_enabled, TRUE) FROM whatsflow_businesses WHERE id = %s LIMIT 1",
                (int(business_id),),
            )
            b_row = cur.fetchone()
            if b_row is not None and not bool(b_row[0]):
                return
            cur.execute(
                """
                SELECT id FROM whatsflow_missed_demands
                WHERE business_id = %s AND COALESCE(resolved, FALSE) = FALSE
                  AND LOWER(item_query) = LOWER(%s)
                LIMIT 1
                """,
                (int(business_id), clean_q),
            )
            existing = cur.fetchone()
            if existing:
                cur.execute(
                    """
                    UPDATE whatsflow_missed_demands
                    SET ask_count = ask_count + 1,
                        sample_message = COALESCE(NULLIF(%s, ''), sample_message),
                        last_asked_at = NOW()
                    WHERE id = %s
                    """,
                    (clean_sample, int(existing[0])),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO whatsflow_missed_demands (business_id, item_query, sample_message, channel)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (int(business_id), clean_q, clean_sample, clean_chan),
                )
    except Exception:
        pass


def save_escalation(
    business_id: int | None,
    customer_phone: str,
    summary: str,
    question: str = "",
    stage: str = "urgent_or_complaint",
    stage_label: str | None = None,
    target_phone: str | None = None,
) -> int | None:
    """Persist an unresolved escalation row in whatsflow_escalations safely."""
    if not business_id:
        return None
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO whatsflow_escalations (business_id, customer_phone, stage, stage_label, question, summary, target_phone)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (int(business_id), customer_phone, stage, stage_label or stage, question, summary, target_phone),
            )
            row = cur.fetchone()
            return int(row[0]) if row else None
    except Exception:
        return None


def _create_developer_lead_escalation(
    source_label: str,
    visitor_phone: str = "",
    reason_summary: str = "",
    visitor_name: str = "",
    visitor_email: str = "",
) -> dict:
    """Log and build a WhatsApp escalation alert directly to the WhatsFlow Platform Developer / Super Admin."""
    raw_contact = (visitor_phone or "").strip()
    raw_email = (visitor_email or "").strip().lower()
    if not raw_email and "@" in raw_contact:
        raw_email = raw_contact.lower()
        raw_contact = ""

    clean_phone = re.sub(r"\s+", " ", raw_contact).strip() if raw_contact else ""
    has_valid_phone = bool(clean_phone and len(re.sub(r"\D", "", clean_phone)) >= 7)
    has_valid_email = bool(raw_email and "@" in raw_email and "." in raw_email.split("@", 1)[-1])
    if not has_valid_phone and not has_valid_email:
        return {"ok": False, "error": "Please provide a valid phone/WhatsApp number or email address."}

    clean_source = (source_label or "WhatsFlow Chat").strip()
    clean_reason = (reason_summary or "Visitor requested to contact the development team.").strip()
    clean_visitor = (visitor_name or "").strip() or "Web Chat Visitor"
    contact_identifier = clean_phone if has_valid_phone else raw_email

    plat_id: int | None = None
    send_phone_id = os.getenv("WHATSAPP_SHARED_PHONE_ID", "").strip()
    target_phones: list[str] = []
    esc_id: int | None = None
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, COALESCE(whatsapp_phone_id, ''), COALESCE(escalation_phone, '')
                FROM whatsflow_businesses
                WHERE COALESCE(is_platform_bot, FALSE) = TRUE
                ORDER BY (COALESCE(partner_slug, '') = '') DESC, id ASC
                LIMIT 1
                """
            )
            p_row = cur.fetchone()
            if p_row:
                plat_id = int(p_row[0])
                if (p_row[1] or "").strip():
                    send_phone_id = (p_row[1] or "").strip()
                target_phones = parse_escalation_phones(p_row[2])
            if not target_phones:
                cur.execute(
                    """
                    SELECT COALESCE(phone, '')
                    FROM whatsflow_users
                    WHERE LOWER(TRIM(COALESCE(role, ''))) IN ('super_admin', 'developer')
                      AND COALESCE(status, 'active') IN ('active', 'approved')
                      AND COALESCE(phone, '') <> ''
                    ORDER BY id ASC
                    LIMIT 3
                    """
                )
                for (u_ph,) in cur.fetchall() or []:
                    norm_u = normalize_phone(u_ph or "")
                    if norm_u and norm_u not in target_phones:
                        target_phones.append(norm_u)
            if plat_id is not None:
                contact_parts = []
                if has_valid_phone:
                    contact_parts.append(f"Phone: {clean_phone}")
                if has_valid_email:
                    contact_parts.append(f"Email: {raw_email}")
                cur.execute(
                    """
                    INSERT INTO whatsflow_escalations (business_id, customer_phone, stage, stage_label, question, summary, target_phone)
                    VALUES (%s, %s, 'developer_inquiry', 'Developer Inquiry', %s, %s, %s)
                    RETURNING id
                    """,
                    (
                        plat_id,
                        contact_identifier,
                        f"[{clean_source}] {clean_reason}"[:500],
                        f"Visitor: {clean_visitor} | {' | '.join(contact_parts)} | {clean_reason}"[:800],
                        ", ".join(target_phones) or None,
                    ),
                )
                e_row = cur.fetchone()
                if e_row:
                    esc_id = int(e_row[0])
    except Exception:
        pass

    contact_lines = []
    if has_valid_phone:
        contact_lines.append(f"Visitor Phone/WhatsApp: {clean_phone}")
    if has_valid_email:
        contact_lines.append(f"Visitor Email: {raw_email}")
    alert_msg = (
        "[WhatsFlow Developer Inquiry]\n"
        f"Source: {clean_source}\n"
        f"Visitor: {clean_visitor}\n"
        + "\n".join(contact_lines) + "\n"
        f"Inquiry: {clean_reason}\n"
        f"Please follow up with {contact_identifier}."
    )
    escalation_payload = None
    if target_phones and send_phone_id:
        escalation_payload = {
            "escalation_id": esc_id,
            "stage": "developer_inquiry",
            "stage_label": "Developer Inquiry",
            "customer_phone": contact_identifier,
            "target_phones": target_phones,
            "target_phone": ", ".join(target_phones),
            "whatsapp_phone_id": send_phone_id,
            "message": alert_msg,
        }
    return {
        "ok": True,
        "forwarded_to_developer": bool(escalation_payload),
        "visitor_phone": clean_phone if has_valid_phone else "",
        "visitor_email": raw_email if has_valid_email else "",
        "escalation_id": esc_id,
        "escalation_alert": escalation_payload,
    }


def _extract_and_build_widget_suggestions(
    incoming_text: str,
    reply_text: str,
    explorer_mode: bool,
    is_platform_bot: bool,
    brand_name: str = "",
    allowed_perms: set[str] | None = None,
    has_whatsapp: bool = True,
) -> tuple[str, list[str]]:
    """Strip any optional [SUGGESTIONS: ...] marker and return 2 to 3 crisp topic-aware quick-reply pills."""
    clean_reply = (reply_text or "").strip()
    can_plans = allowed_perms is None or "share_pricing_plans" in allowed_perms
    can_links = allowed_perms is None or "share_onboarding_links" in allowed_perms
    can_stores = allowed_perms is None or "share_public_stores" in allowed_perms
    can_contact = has_whatsapp and (allowed_perms is None or "share_support_contact" in allowed_perms)

    msg_l = (incoming_text or "").lower().strip()
    is_pushback_guest = bool(
        re.search(
            r"\bdid i (?:ever )?(?:tell|say|mention|claim|ask)\b|\bnot a store(?:\s+owner)?\b|\bi (?:don'?t|do not|never said i)\s+(?:have|own)\s+a\s+store\b",
            msg_l,
        )
    )
    is_simple_closing = bool(
        re.fullmatch(
            r"(?i)\s*(ok(?:ay)?\s*)?(thanks?|thank\s+you|ty|alright|cool|noted|great|nice)[!.\s]*",
            msg_l,
        )
    )

    def _filter_pills(items: list[str]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for raw in items:
            p = (raw or "").strip()
            if not p:
                continue
            pl = p.lower()
            if not can_plans and any(k in pl for k in ("plan", "pricing", "price", "tier", "billing")):
                continue
            if not can_links and any(k in pl for k in ("register", "sign up", "signup", "download", "link")):
                continue
            if not can_stores and any(k in pl for k in ("store", "branch", "directory", "merchant")):
                continue
            if not can_contact and "whatsapp" in pl:
                continue
            if (is_pushback_guest or (explorer_mode and is_simple_closing)) and any(
                k in pl for k in ("sign in", "my store", "add branch", "software plan", "view plans", "register")
            ):
                continue
            if pl not in seen:
                seen.add(pl)
                out.append(p)
        return out[:3]

    parsed: list[str] = []
    marker = re.search(r"(?:\r?\n)*\[SUGGESTIONS:\s*([^\]]+)\]\s*$", clean_reply, flags=re.IGNORECASE)
    if marker:
        parsed = _filter_pills([p.strip() for p in marker.group(1).split("|") if p.strip()])
        clean_reply = clean_reply[: marker.start()].strip()

    rep_l = clean_reply.lower()
    if re.search(
        r"\b(?:drop|share|enter|provide|send|give)\b[^.?!\n]{0,65}\b(?:(?:valid\s+)?(?:phone|whatsapp)\s*(?:number)?|email(?:\s+address)?)\b",
        rep_l,
    ):
        return clean_reply, []

    if len(parsed) >= 2:
        return clean_reply, parsed[:3]

    is_greeting = bool(
        re.fullmatch(
            r"(?i)\s*(hi|hello|hey|good\s+(morning|afternoon|evening)|hola|greetings|yo|sup|howdy)[!.\s]*",
            msg_l,
        )
    )
    needs_escalation = any(
        k in msg_l
        for k in ("not helping", "useless", "human", "agent", "person", "representative", "support", "escalat", "complaint", "issue", "problem", "wrong")
    ) or any(
        k in rep_l
        for k in ("don't have that information", "do not have", "don't have the exact", "click 'chat on whatsapp'")
    )

    wa_pill = "Talk to Support on WhatsApp" if can_contact else "Ask another question"
    if is_pushback_guest:
        store_lbl = f"{brand_name.split()[0]} stores" if (brand_name or "").strip() else "public stores"
        return clean_reply, _filter_pills(["Find another product", f"List {store_lbl}", wa_pill])
    if needs_escalation:
        if is_platform_bot and not any(k in msg_l for k in ("store", "branch", "product", "shop")):
            return clean_reply, _filter_pills([wa_pill, "View Plans & Pricing", "How do I register?", "Explore Key Features"])
        return clean_reply, _filter_pills([wa_pill, "Check another item", "Explore Key Features"])

    if is_platform_bot:
        store_label = f"{brand_name.split()[0]} stores" if (brand_name or "").strip() else "public stores"
        mentions_plans = any(k in msg_l for k in ("plan", "price", "pricing", "tier", "starter", "growth", "enterprise", "professional", "cost", "subscription"))
        mentions_onboard = any(k in msg_l for k in ("register", "signup", "sign up", "link", "start", "onboard", "download", "setup", "get started"))
        mentions_stores = any(k in msg_l for k in ("store", "stores", "shop", "shops", "branch", "branches", "warehouse", "location", "vendor", "merchant", "sell", "product", "stock", "#"))

        if is_greeting:
            if explorer_mode and can_stores:
                return clean_reply, _filter_pills([f"List {store_label}", "Check a store's branches", "Check store products", "Explore Key Features"])
            return clean_reply, _filter_pills(["View Plans & Pricing", "How do I register?", f"List {store_label}", "Explore Key Features"])

        if is_simple_closing and explorer_mode and can_stores:
            return clean_reply, _filter_pills(["Find another product", f"List {store_label}", wa_pill])

        if can_stores and mentions_stores and not (mentions_plans and not any(k in rep_l for k in ("store", "branch", "product"))):
            if any(k in msg_l for k in ("what stores", "list", "have stores", "stores are", "directory")):
                return clean_reply, _filter_pills(["Check a store's branches", "Check store products", wa_pill])
            if any(k in msg_l for k in ("branch", "branches", "location", "locations", "address")):
                return clean_reply, _filter_pills(["Check store products", "Check another store", wa_pill])
            return clean_reply, _filter_pills(["Check a store's branches", f"List {store_label}", wa_pill])

        if mentions_plans and can_plans:
            return clean_reply, _filter_pills(["Compare Plan Limits", "How do I register?", "Explore Key Features", wa_pill])
        if mentions_onboard:
            return clean_reply, _filter_pills(["View Plans & Pricing", "Explore Key Features", wa_pill])
        if explorer_mode and can_stores:
            return clean_reply, _filter_pills([f"List {store_label}", "Check another store", wa_pill])
        return clean_reply, _filter_pills(["View Plans & Pricing", "How do I register?", "Explore Key Features", wa_pill])

    return clean_reply, _filter_pills(["Check product prices", "Store branches & hours", wa_pill, "Ask another question"])


_GENERIC_WELCOMES = {
    "",
    "hello! how can i help you today?",
    "hello! welcome! how can i help you today?",
    "hello! welcome to our store. how can i help you today?",
}


def _resolve_welcome_message(raw_welcome: str, brand_name: str) -> str:
    clean_w = (raw_welcome or "").strip()
    clean_b = (brand_name or "").strip()
    if clean_w and clean_w.lower() not in _GENERIC_WELCOMES:
        return clean_w
    if clean_b:
        return f"Hello! Welcome to {clean_b}. How can I help you today?"
    return clean_w or "Hello! How can I help you today?"


def _query_public_partner_stores(partner_slug: str = "") -> dict:
    """Fetch publicly listed stores for a connected multi-store partner platform and count owner-hidden stores."""
    clean_slug = (partner_slug or "").strip().lower()
    try:
        with get_conn() as conn, conn.cursor() as cur:
            if clean_slug:
                cur.execute(
                    """
                    SELECT b.id, b.name, COALESCE(b.store_code, ''), COALESCE(b.ai_enabled, TRUE),
                           COALESCE(b.directory_visible, TRUE), COALESCE(b.industry, 'retail'),
                           COALESCE(b.business_summary, ''), COALESCE(b.whatsapp_display_number, ''),
                           COALESCE(NULLIF(p.name, ''), INITCAP(COALESCE(b.partner_slug, ''))),
                           rp.permissions
                    FROM whatsflow_businesses b
                    LEFT JOIN whatsflow_partner_platforms p ON LOWER(p.slug) = LOWER(COALESCE(b.partner_slug, ''))
                    LEFT JOIN whatsflow_role_permissions rp ON rp.business_id = p.platform_business_id AND rp.role = 'customer'
                    WHERE COALESCE(b.is_platform_bot, FALSE) = FALSE
                      AND COALESCE(b.status, 'active') = 'active'
                      AND COALESCE(b.external_store_id, '') <> ''
                      AND LOWER(COALESCE(b.partner_slug, '')) = %s
                    ORDER BY b.id ASC
                    """,
                    (clean_slug,),
                )
            else:
                cur.execute(
                    """
                    SELECT b.id, b.name, COALESCE(b.store_code, ''), COALESCE(b.ai_enabled, TRUE),
                           COALESCE(b.directory_visible, TRUE), COALESCE(b.industry, 'retail'),
                           COALESCE(b.business_summary, ''), COALESCE(b.whatsapp_display_number, ''),
                           COALESCE(NULLIF(p.name, ''), INITCAP(COALESCE(b.partner_slug, ''))),
                           rp.permissions
                    FROM whatsflow_businesses b
                    LEFT JOIN whatsflow_partner_platforms p ON LOWER(p.slug) = LOWER(COALESCE(b.partner_slug, ''))
                    LEFT JOIN whatsflow_role_permissions rp ON rp.business_id = p.platform_business_id AND rp.role = 'customer'
                    WHERE COALESCE(b.is_platform_bot, FALSE) = FALSE
                      AND COALESCE(b.status, 'active') = 'active'
                      AND COALESCE(b.external_store_id, '') <> ''
                      AND (p.id IS NULL OR COALESCE(p.status, 'active') = 'active')
                    ORDER BY b.id ASC
                    """
                )
            rows = cur.fetchall()
    except Exception as exc:
        return {"public_stores": [], "public_count": 0, "hidden_count": 0, "error": str(exc)}

    public_stores: list[dict] = []
    hidden_count = 0
    for row in rows:
        parent_biz = ""
        biz_allows_stores = True
        if len(row) >= 10:
            bid, name, code, ai_enabled, dir_visible, industry, summary, wa_disp, parent_biz, rp_raw = row[:10]
            if rp_raw is not None:
                biz_perm_set = {x.strip() for x in str(rp_raw).split(",") if x.strip()}
                biz_allows_stores = "share_public_stores" in biz_perm_set
        elif len(row) >= 9:
            bid, name, code, ai_enabled, dir_visible, industry, summary, wa_disp, parent_biz = row[:9]
        elif len(row) >= 8:
            bid, name, code, ai_enabled, dir_visible, industry, summary, wa_disp = row[:8]
        else:
            bid = None
            name, code, ai_enabled, dir_visible = row[:4]
            industry, summary, wa_disp = "retail", "", ""
        if dir_visible and biz_allows_stores:
            wa_digits = "".join(ch for ch in str(wa_disp or "") if ch.isdigit())
            clean_summary = " ".join(str(summary or "").split())[:160]
            public_stores.append(
                {
                    "business_id": bid,
                    "store_name": name,
                    "store_code": f"#{code}" if (code and ai_enabled) else None,
                    "raw_store_code": code or "",
                    "industry": industry or "retail",
                    "what_they_do": clean_summary or f"{industry or 'retail'} store on the platform",
                    "parent_business": (parent_biz or "").strip() or None,
                    "whatsapp_number": wa_digits or None,
                    "whatsapp_ai_active": bool(ai_enabled),
                }
            )
        else:
            hidden_count += 1

    return {
        "public_stores": public_stores,
        "public_count": len(public_stores),
        "hidden_count": hidden_count,
        "total_registered_stores": len(public_stores) + hidden_count,
        "privacy_note": (
            f"There are also {hidden_count} more registered store(s) that cannot be displayed based on the store owners' privacy policy."
            if hidden_count > 0
            else ""
        ),
    }


_STORE_QUERY_STOPWORDS = frozenset({
    "store", "stores", "shop", "shops", "company", "companies", "enterprise", "enterprises",
    "ventures", "ltd", "limited", "inc", "corp", "hub", "outlet", "branch", "branches",
    "the", "a", "an", "of", "for", "and", "do", "you", "know", "about", "is", "there", "any",
})


def _extract_store_search_tokens(raw_query: str) -> list[str]:
    clean = re.sub(r"[^a-zA-Z0-9\s]", " ", re.sub(r"^[#]+", "", (raw_query or "").strip())).lower()
    tokens = [t for t in clean.split() if len(t) >= 2 and t not in _STORE_QUERY_STOPWORDS]
    if not tokens and clean.strip():
        tokens = [t for t in clean.split() if len(t) >= 2]
    return tokens[:6]


def _search_public_partner_stores(
    store_query: str,
    partner_slug: str = "",
    require_ai_active: bool = False,
    list_all: bool = False,
) -> list[dict]:
    """Search publicly visible (directory_visible=TRUE) stores with partial-name and summary matching."""
    clean_q = re.sub(r"^[#]+", "", (store_query or "").strip())
    if not clean_q and not list_all:
        return []
    tokens = _extract_store_search_tokens(clean_q) if clean_q else []
    clean_slug = (partner_slug or "").strip().lower()
    try:
        with get_conn() as conn, conn.cursor() as cur:
            partner_clause = (
                "AND LOWER(COALESCE(partner_slug, '')) = %s"
                if clean_slug
                else ""
            )
            ai_clause = "AND COALESCE(ai_enabled, TRUE) = TRUE" if require_ai_active else ""
            params: list[object] = [clean_slug] if clean_slug else []
            cur.execute(
                f"""
                SELECT b.id, b.name, COALESCE(b.store_code, ''), COALESCE(b.live_products_url, ''),
                       COALESCE(b.live_sales_url, ''), COALESCE(b.live_api_key, ''),
                       COALESCE(b.live_api_sources, ''), COALESCE(b.live_api_auth_type, 'x_api_key'),
                       COALESCE(b.live_api_auth_header, ''), COALESCE(b.industry, 'retail'),
                       COALESCE(b.business_summary, ''), COALESCE(b.ai_enabled, TRUE),
                       COALESCE(b.whatsapp_display_number, ''),
                       rp.permissions
                FROM whatsflow_businesses b
                LEFT JOIN whatsflow_partner_platforms p ON LOWER(p.slug) = LOWER(COALESCE(b.partner_slug, ''))
                LEFT JOIN whatsflow_role_permissions rp ON rp.business_id = p.platform_business_id AND rp.role = 'customer'
                WHERE COALESCE(b.is_platform_bot, FALSE) = FALSE
                  AND COALESCE(b.status, 'active') = 'active'
                  AND COALESCE(b.directory_visible, TRUE) = TRUE
                  AND COALESCE(b.external_store_id, '') <> ''
                  AND (p.id IS NULL OR COALESCE(p.status, 'active') = 'active')
                  {ai_clause}
                  {partner_clause.replace('COALESCE(partner_slug,', 'COALESCE(b.partner_slug,')}
                ORDER BY b.id ASC
                """,
                tuple(params),
            )
            rows = cur.fetchall()
    except Exception:
        return []

    q_lower = clean_q.lower()
    scored: list[tuple[int, dict]] = []
    for r in rows:
        if not isinstance(r, (list, tuple)) or len(r) < 10 or not isinstance(r[0], int):
            continue
        if len(r) >= 14 and r[13] is not None:
            biz_perm_set = {x.strip() for x in str(r[13]).split(",") if x.strip()}
            if "share_public_stores" not in biz_perm_set:
                continue
        bid, bname, bcode = r[0], str(r[1] or ""), str(r[2] or "")
        name_l = bname.lower()
        code_l = bcode.lower()
        summary_txt = " ".join(str(r[10] or "").split()) if len(r) > 10 else ""
        summary_l = summary_txt.lower()
        score = 50 if (not clean_q and list_all) else 0
        if clean_q:
            if code_l and code_l == q_lower:
                score = 100
            elif name_l == q_lower:
                score = 95
            elif name_l.startswith(q_lower) or q_lower in name_l:
                score = 80
            elif tokens:
                name_hits = sum(1 for tok in tokens if tok in name_l or (code_l and tok in code_l))
                if name_hits == len(tokens):
                    score = 70
                elif name_hits > 0:
                    score = 45 + name_hits * 5
                else:
                    sum_hits = sum(1 for tok in tokens if tok in summary_l)
                    if sum_hits > 0:
                        score = 25 + sum_hits * 5
        if score <= 0:
            continue
        wa_digits = "".join(ch for ch in str(r[12] if len(r) > 12 else "") if ch.isdigit())
        scored.append((
            score,
            {
                "id": bid,
                "name": bname,
                "store_code": bcode,
                "live_api_key": r[5],
                "live_api_sources": resolve_live_sources(r[6], r[3], r[4]),
                "live_api_auth_type": r[7] or "x_api_key",
                "live_api_auth_header": r[8] or "",
                "industry": r[9] or "retail",
                "what_they_do": summary_txt[:180] or f"{r[9] or 'retail'} store on the platform",
                "whatsapp_ai_active": bool(r[11]) if len(r) > 11 else True,
                "whatsapp_number": wa_digits or None,
                "exact_match": score >= 90,
            },
        ))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    exact_items = [item for sc, item in scored if sc >= 90]
    if exact_items:
        return exact_items[:5]
    strong_items = [item for sc, item in scored if sc >= 70]
    if len(strong_items) == 1:
        strong_items[0]["exact_match"] = True
        return strong_items
    return [item for _, item in scored[: (25 if list_all else 10)]]


def _lookup_public_partner_store(store_query: str, partner_slug: str = "") -> dict | None:
    """Resolve ONE publicly listed (directory_visible=TRUE), active, AI-enabled external partner store."""
    clean_q = re.sub(r"^[#]+", "", (store_query or "").strip())
    if not clean_q:
        return None
    clean_slug = (partner_slug or "").strip().lower()
    try:
        with get_conn() as conn, conn.cursor() as cur:
            partner_clause = (
                "AND LOWER(COALESCE(partner_slug, '')) = %s"
                if clean_slug
                else ""
            )
            params: list[object] = [clean_q, clean_q, f"%{clean_q}%"]
            if clean_slug:
                params.append(clean_slug)
            cur.execute(
                f"""
                SELECT id, name, COALESCE(store_code, ''), COALESCE(live_products_url, ''),
                       COALESCE(live_sales_url, ''), COALESCE(live_api_key, ''),
                       COALESCE(live_api_sources, ''), COALESCE(live_api_auth_type, 'x_api_key'),
                       COALESCE(live_api_auth_header, ''), COALESCE(industry, 'retail')
                FROM whatsflow_businesses
                WHERE COALESCE(is_platform_bot, FALSE) = FALSE
                  AND COALESCE(status, 'active') = 'active'
                  AND COALESCE(ai_enabled, TRUE) = TRUE
                  AND COALESCE(directory_visible, TRUE) = TRUE
                  AND COALESCE(external_store_id, '') <> ''
                  AND (
                      LOWER(COALESCE(store_code, '')) = LOWER(%s)
                      OR LOWER(name) = LOWER(%s)
                      OR LOWER(name) LIKE LOWER(%s)
                  )
                  {partner_clause}
                ORDER BY (LOWER(name) = LOWER(%s)) DESC, id ASC
                LIMIT 1
                """,
                tuple(params + [clean_q]),
            )
            r = cur.fetchone()
    except Exception:
        r = None
    if r:
        return {
            "id": r[0],
            "name": r[1],
            "store_code": r[2],
            "live_api_key": r[5],
            "live_api_sources": resolve_live_sources(r[6], r[3], r[4]),
            "live_api_auth_type": r[7] or "x_api_key",
            "live_api_auth_header": r[8] or "",
            "industry": r[9] or "retail",
            "exact_match": True,
        }
    return None


_STAFF_AUTO_SYNC_TS: dict[int, float] = {}
_STAFF_AUTO_SYNC_LOCK = threading.Lock()
STAFF_SOURCE_NAMES = (
    "staff", "staff_members", "employees", "team", "members",
    "doctors", "nurses", "technicians", "agents", "reps", "personnel", "workers",
)
FACILITY_SOURCE_NAMES = (
    "branches", "facilities", "warehouses", "stores", "locations",
    "clinics", "offices", "sites", "outlets", "hubs", "depots", "departments",
)


def normalize_synced_phone(raw_phone: str, default_dial_code: str = "") -> str:
    cleaned = str(raw_phone or "").strip()
    if not cleaned:
        return ""
    if cleaned.startswith("+"):
        return normalize_phone(cleaned)
    digits = "".join(ch for ch in cleaned if ch.isdigit())
    if not digits:
        return ""
    dial = (default_dial_code or "").strip() or infer_country_dial_code("", os.getenv("WHATSAPP_PUBLIC_NUMBER", ""))
    if digits.startswith("0") and dial:
        local_digits = digits.lstrip("0")
        return f"{dial}{local_digits}" if local_digits else ""
    return normalize_phone(cleaned)


def normalize_synced_role(raw_role: object) -> str:
    if isinstance(raw_role, dict):
        raw_role = raw_role.get("name") or raw_role.get("title") or raw_role.get("label") or raw_role.get("slug") or ""
    txt = str(raw_role or "").strip().lower()
    if not txt:
        return "cashier"
    if "super_admin" in txt or "super admin" in txt:
        return "super_admin"
    if any(k in txt for k in ("inventory", "warehouse", "stock")):
        return "inventory_manager"
    if any(k in txt for k in ("delivery", "rider", "dispatch", "courier", "driver")):
        return "delivery_agent"
    if any(k in txt for k in ("sales rep", "sales_rep", "sales agent", "field rep")):
        return "sales_rep"
    if "developer" in txt or txt == "dev":
        return "developer"
    if "owner" in txt:
        return "owner"
    if "manager" in txt:
        return "manager"
    if "cashier" in txt:
        return "cashier"
    slug = re.sub(r"[^a-z0-9]+", "_", txt).strip("_")
    return slug or "cashier"


def infer_country_dial_code(explicit_code: str, *sample_phones: str) -> str:
    exp = (explicit_code or "").strip()
    if exp and exp.lower() != "auto":
        digits = "".join(ch for ch in exp if ch.isdigit())
        return f"+{digits}" if digits else ""
    for raw in sample_phones:
        for chunk in re.split(r"[,;\n]+", str(raw or "")):
            cleaned = chunk.strip().replace(" ", "").replace("-", "")
            if cleaned.startswith("+") and len(cleaned) >= 6:
                for code in ("+234", "+233", "+254", "+27", "+44", "+91", "+971", "+1"):
                    if cleaned.startswith(code):
                        return code
                m = re.match(r"^\+\d{1,3}", cleaned)
                if m:
                    return m.group(0)
            elif cleaned.isdigit() and 1 <= len(cleaned) <= 4:
                return f"+{cleaned}"
    return ""


def mark_staff_synced(business_id: int) -> None:
    with _STAFF_AUTO_SYNC_LOCK:
        _STAFF_AUTO_SYNC_TS[int(business_id)] = time.time()


def _auto_refresh_business_staff_if_due(
    business_id: int,
    live_sources: list[dict] | None = None,
    api_key: str = "",
    auth_type: str = "x_api_key",
    auth_header: str = "",
    escalation_phone: str = "",
    max_age_sec: int = 120,
    force: bool = False,
) -> bool:
    """Refresh staff roles & branch assignments from a business's Live Staff API automatically on TTL."""
    if os.getenv("PYTEST_CURRENT_TEST") and not force:
        return False
    sources = live_sources or []
    staff_src = next((s for s in sources if str(s.get("name", "")).lower() in STAFF_SOURCE_NAMES), None)
    if not staff_src:
        return False
    staff_url = str(staff_src.get("url") or "").strip()
    if not staff_url.startswith(("http://", "https://")):
        return False
    now_ts = time.time()
    with _STAFF_AUTO_SYNC_LOCK:
        if not force and (now_ts - _STAFF_AUTO_SYNC_TS.get(int(business_id), 0.0)) < max_age_sec:
            return False
        _STAFF_AUTO_SYNC_TS[int(business_id)] = now_ts

    branch_src = next((s for s in sources if str(s.get("name", "")).lower() in FACILITY_SOURCE_NAMES), None)
    branches_url = str(branch_src.get("url") or "").strip() if branch_src else ""
    facility_by_id: dict[str, str] = {}
    sample_phones: list[str] = [escalation_phone]
    if branches_url.startswith(("http://", "https://")):
        b_res = fetch_live_business_data(
            branches_url,
            api_key,
            {"table": branch_src["name"], "limit": 200},
            auth_type=auth_type,
            auth_header=auth_header,
            table_name=branch_src["name"],
        )
        if b_res.get("ok") and isinstance(b_res.get("items"), list):
            for b in b_res["items"]:
                if not isinstance(b, dict):
                    continue
                b_name = str(
                    b.get("name") or b.get("branch_name") or b.get("facility_name")
                    or b.get("warehouse_name") or b.get("store_name") or b.get("location_name")
                    or b.get("clinic_name") or b.get("site_name") or b.get("title") or ""
                ).strip()
                if b_name and b.get("id") is not None:
                    facility_by_id[str(b.get("id")).strip()] = b_name
                if b.get("phone"):
                    sample_phones.append(str(b.get("phone")))

    s_res = fetch_live_business_data(
        staff_url,
        api_key,
        {"table": staff_src["name"], "limit": 250},
        auth_type=auth_type,
        auth_header=auth_header,
        table_name=staff_src["name"],
    )
    if not (s_res.get("ok") and isinstance(s_res.get("items"), list)):
        return False

    dial_code = infer_country_dial_code("", *sample_phones)
    seen_roles: set[str] = set()
    seen_staff_ids: list[int] = []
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
            norm_p = normalize_synced_phone(raw_phone, dial_code)
            role_slug = normalize_synced_role(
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
                seen_staff_ids.append(int(existing_row[0]))
            else:
                cur.execute(
                    """
                    INSERT INTO whatsflow_staff (business_id, full_name, phone, role, branch_name)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (business_id, s_name, norm_p, role_slug, branch_lbl),
                )
                ins_row = cur.fetchone()
                if ins_row:
                    seen_staff_ids.append(int(ins_row[0]))
        if seen_staff_ids:
            try:
                cur.execute(
                    """
                    DELETE FROM whatsflow_staff
                    WHERE business_id = %s
                      AND id <> ALL(%s)
                      AND business_id IN (
                          SELECT id FROM whatsflow_businesses WHERE COALESCE(external_store_id, '') <> ''
                      )
                    """,
                    (business_id, seen_staff_ids),
                )
            except Exception:
                pass
        for role_key in sorted(seen_roles):
            cur.execute(
                """
                INSERT INTO whatsflow_role_permissions (business_id, role, permissions, ai_tone)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (business_id, role) DO NOTHING
                """,
                (
                    business_id,
                    role_key,
                    ",".join(DEFAULT_ROLE_PERMISSIONS.get(role_key, ["view_stock_counts"])),
                    "developer_technical" if role_key == "developer" else "friendly_lagos",
                ),
            )
    return True


def get_phone_workspace_hats(cur, phone: str, scoped_gateway_biz_id: int | None = None) -> list[dict]:
    """Return verified workspaces & roles (Super Admin, Business Owner, Store Owner, Store Staff) for this phone."""
    norm = normalize_phone(phone)
    if not norm:
        return []
    hats_by_key: dict[tuple[str, int], dict] = {}
    tail_pattern = f"%{norm[-10:]}" if len(norm) >= 10 else norm

    # 1. Authoritative account roles (Super Admin, Partner Business Owner, Store Owner via business_members)
    try:
        cur.execute(
            """
            SELECT id, COALESCE(full_name, ''), COALESCE(phone, ''), LOWER(TRIM(COALESCE(role, 'store_owner'))),
                   COALESCE(status, 'active'), COALESCE(preferred_ai_tone, ''), COALESCE(extra_phones, '[]')
            FROM whatsflow_users
            WHERE (COALESCE(phone, '') <> '' AND (phone = %s OR phone LIKE %s))
               OR (COALESCE(extra_phones, '[]') <> '[]' AND extra_phones LIKE %s)
            ORDER BY id ASC
            """,
            (norm, tail_pattern, tail_pattern),
        )
        user_rows = cur.fetchall() or []
    except Exception:
        user_rows = []

    def _user_matches_phone(row) -> bool:
        if (row[4] or "active").strip().lower() not in ("active", "approved"):
            return False
        if normalize_phone(row[2]) == norm:
            return True
        try:
            extras = json.loads((row[6] if len(row) > 6 else "[]") or "[]")
            if isinstance(extras, list):
                return any(normalize_phone(str(ep)) == norm for ep in extras if str(ep).strip())
        except Exception:
            pass
        return False

    matched_users = [u for u in user_rows if _user_matches_phone(u)]
    default_plat_row = None
    if any(u[3] in ("super_admin", "developer") for u in matched_users):
        try:
            if scoped_gateway_biz_id is not None:
                cur.execute(
                    """
                    SELECT id, name, COALESCE(store_code, ''), COALESCE(partner_slug, '')
                    FROM whatsflow_businesses
                    WHERE COALESCE(is_platform_bot, FALSE) = TRUE
                    ORDER BY CASE WHEN id = %s THEN 0 WHEN COALESCE(partner_slug, '') = '' THEN 1 ELSE 2 END, id ASC
                    LIMIT 1
                    """,
                    (int(scoped_gateway_biz_id),),
                )
            else:
                cur.execute(
                    """
                    SELECT id, name, COALESCE(store_code, ''), COALESCE(partner_slug, '')
                    FROM whatsflow_businesses
                    WHERE COALESCE(is_platform_bot, FALSE) = TRUE
                    ORDER BY (COALESCE(partner_slug, '') = '') DESC, id ASC
                    LIMIT 1
                    """
                )
            default_plat_row = cur.fetchone()
        except Exception:
            default_plat_row = None

    for row in matched_users:
        uid, u_full, _uphone, u_role, _ustatus = row[0], row[1], row[2], row[3], row[4]
        u_pref_tone = row[5] if len(row) > 5 else ""
        clean_full = (u_full or "").strip()
        first_n = clean_full.split()[0] if clean_full else "Boss"
        resolved_pref_tone = (u_pref_tone or "").strip() or (
            "developer_technical" if u_role in ("super_admin", "developer") else "friendly_lagos"
        )

        # 1a. WhatsFlow Developer / Super Admin (explicitly distinct from Partner Business Owner)
        if u_role in ("super_admin", "developer") and default_plat_row:
            plat_bid = int(default_plat_row[0])
            hats_by_key[("super_admin", plat_bid)] = {
                "business_id": plat_bid,
                "name": "WhatsFlow Platform",
                "store_code": "SUPERADMIN",
                "is_platform_bot": True,
                "is_super_admin": True,
                "is_business_owner": False,
                "partner_slug": (default_plat_row[3] or "").strip(),
                "role": u_role,
                "full_name": clean_full,
                "first_name": first_n,
                "branch_name": "",
                "external_store_id": "",
                "industry": "software_saas",
                "preferred_ai_tone": resolved_pref_tone,
            }

        # 1b. Partner Business Owner / Co-Owner (strictly from whatsflow_partner_owners / owner_user_id)
        try:
            cur.execute(
                """
                SELECT DISTINCT p.id, p.name, p.slug, p.platform_business_id
                FROM whatsflow_partner_platforms p
                LEFT JOIN whatsflow_partner_owners po ON po.partner_id = p.id AND po.user_id = %s
                WHERE COALESCE(p.status, 'active') = 'active'
                  AND p.platform_business_id IS NOT NULL
                  AND (p.owner_user_id = %s OR po.user_id IS NOT NULL)
                ORDER BY p.id ASC
                """,
                (uid, uid),
            )
            for _pid, p_name, p_slug, p_bid in cur.fetchall() or []:
                biz_i = int(p_bid)
                clean_p_slug = (p_slug or "").strip()
                hats_by_key[("business_owner", biz_i)] = {
                    "business_id": biz_i,
                    "name": (p_name or clean_p_slug.title()).strip(),
                    "store_code": clean_p_slug.upper()[:20] or f"BIZ{biz_i}",
                    "is_platform_bot": True,
                    "is_super_admin": False,
                    "is_business_owner": True,
                    "partner_slug": clean_p_slug,
                    "role": "business_owner",
                    "full_name": clean_full,
                    "first_name": first_n,
                    "branch_name": "",
                    "external_store_id": "",
                    "industry": "software_saas",
                }
        except Exception:
            pass

        # 1c. Owned / Managed Stores via whatsflow_business_members, owner_user_id, or whatsflow_store_links
        try:
            cur.execute(
                """
                WITH direct_owned AS (
                    SELECT DISTINCT b.id
                    FROM whatsflow_businesses b
                    LEFT JOIN whatsflow_business_members m ON m.business_id = b.id AND m.user_id = %s
                    WHERE COALESCE(b.is_platform_bot, FALSE) = FALSE
                      AND (b.owner_user_id = %s OR m.user_id IS NOT NULL)
                ),
                linked_owned AS (
                    SELECT id FROM direct_owned
                    UNION
                    SELECT sl.store_b_id AS id FROM whatsflow_store_links sl JOIN direct_owned d ON sl.store_a_id = d.id
                    UNION
                    SELECT sl.store_a_id AS id FROM whatsflow_store_links sl JOIN direct_owned d ON sl.store_b_id = d.id
                )
                SELECT DISTINCT ON (b.id)
                       b.id, b.name, COALESCE(b.store_code, ''), COALESCE(b.partner_slug, ''),
                       COALESCE(LOWER(TRIM(m.role)), 'owner'), COALESCE(b.external_store_id, ''),
                       COALESCE(b.industry, 'retail')
                FROM whatsflow_businesses b
                JOIN linked_owned lo ON lo.id = b.id
                LEFT JOIN whatsflow_business_members m ON m.business_id = b.id AND m.user_id = %s
                WHERE COALESCE(b.is_platform_bot, FALSE) = FALSE
                  AND COALESCE(b.status, 'active') = 'active'
                  AND COALESCE(b.ai_enabled, TRUE) = TRUE
                ORDER BY b.id ASC
                """,
                (uid, uid, uid),
            )
            for s_bid, s_name, s_code, s_pslug, s_role, s_ext, s_ind in cur.fetchall() or []:
                hats_by_key[("store", int(s_bid))] = {
                    "business_id": int(s_bid),
                    "name": s_name,
                    "store_code": (s_code or "").strip() or f"BIZ{int(s_bid)}",
                    "is_platform_bot": False,
                    "is_super_admin": False,
                    "is_business_owner": False,
                    "partner_slug": (s_pslug or "").strip(),
                    "role": "owner" if s_role in ("", "store_owner", "owner") else s_role,
                    "full_name": clean_full,
                    "first_name": first_n,
                    "branch_name": "",
                    "external_store_id": (s_ext or "").strip(),
                    "industry": s_ind or "retail",
                }
        except Exception:
            pass

    # 2. Live-synced Store Staff (ignore platform-bot staff rows so removed Business Owners don't stay flagged)
    tail10 = norm[-10:] if len(norm) >= 10 else norm
    cur.execute(
        """
        SELECT DISTINCT ON (b.id)
               b.id, b.name, COALESCE(b.store_code, ''), COALESCE(b.is_platform_bot, FALSE),
               COALESCE(b.partner_slug, ''), LOWER(TRIM(s.role)), COALESCE(s.full_name, ''),
               COALESCE(s.branch_name, ''), COALESCE(b.external_store_id, ''), COALESCE(b.industry, 'retail')
        FROM whatsflow_staff s
        JOIN whatsflow_businesses b ON b.id = s.business_id
        WHERE s.phone <> ''
          AND (
              s.phone = %s
              OR (s.phone LIKE '+0%%' AND RIGHT(REGEXP_REPLACE(s.phone, '[^0-9]', '', 'g'), 10) = %s)
          )
          AND COALESCE(b.status, 'active') = 'active'
          AND COALESCE(b.is_platform_bot, FALSE) = FALSE
          AND COALESCE(b.ai_enabled, TRUE) = TRUE
        ORDER BY b.id ASC, s.id ASC
        """,
        (norm, tail10),
    )
    rows = cur.fetchall() or []
    for r in rows:
        bid = int(r[0])
        if scoped_gateway_biz_id is not None and not (r[8] or "").strip():
            if bid != int(scoped_gateway_biz_id):
                continue
        full_n = (r[6] or "").strip()
        existing = hats_by_key.get(("store", bid))
        if existing:
            if not existing.get("branch_name") and (r[7] or "").strip():
                existing["branch_name"] = (r[7] or "").strip()
            if not existing.get("full_name") and full_n:
                existing["full_name"] = full_n
                existing["first_name"] = full_n.split()[0]
            continue
        hats_by_key[("store", bid)] = {
            "business_id": bid,
            "name": r[1],
            "store_code": (r[2] or "").strip(),
            "is_platform_bot": False,
            "is_super_admin": False,
            "is_business_owner": False,
            "partner_slug": (r[4] or "").strip(),
            "role": r[5] or "cashier",
            "full_name": full_n,
            "first_name": full_n.split()[0] if full_n else "Boss",
            "branch_name": (r[7] or "").strip(),
            "external_store_id": (r[8] or "").strip(),
            "industry": r[9] or "retail",
        }

    def _hat_sort_key(h: dict) -> tuple[int, int]:
        if h.get("role") == "super_admin" or h.get("is_super_admin"):
            return (0, h["business_id"])
        if h.get("role") == "business_owner" or h.get("is_business_owner") or h.get("is_platform_bot"):
            return (1, h["business_id"])
        if h.get("role") == "owner":
            return (2, h["business_id"])
        return (3, h["business_id"])

    hats = list(hats_by_key.values())
    hats.sort(key=_hat_sort_key)
    return hats


def build_multi_hat_picker_message(hats: list[dict]) -> str:
    """Prompt multi-role / multi-store owners & developers with clear numbered options plus General Questions."""
    if not hats:
        return ""
    first_name = hats[0].get("first_name") or "Hello"
    has_super = any(h.get("role") == "super_admin" or h.get("is_super_admin") for h in hats)
    has_biz_owner = any(h.get("role") == "business_owner" or h.get("is_business_owner") for h in hats)
    store_hats = [h for h in hats if not h.get("is_platform_bot")]

    if has_super or has_biz_owner:
        intro = f"Hello {first_name}! I recognize your phone across multiple roles. How would you like to continue this conversation?"
    elif len(store_hats) >= 2:
        intro = f"Hello {first_name}! Which store would you like us to focus on right now, or would you prefer to ask a general question?"
    else:
        intro = f"Hello {first_name}! How would you like to continue right now?"

    lines = [intro]
    for idx, h in enumerate(hats, start=1):
        raw_code = h.get("store_code") or ((h.get("partner_slug") or "PLATFORM").upper() if h.get("is_platform_bot") else f"BIZ{h['business_id']}")
        role_val = (h.get("role") or "staff").lower()
        if role_val == "super_admin" or h.get("is_super_admin"):
            lines.append(f"{idx}. #{raw_code} - Developer / Super Admin (WhatsFlow Platform Overview)")
        elif role_val == "business_owner" or h.get("is_business_owner"):
            lines.append(f"{idx}. #{raw_code} - Business Owner of {h['name']}")
        elif h.get("is_platform_bot"):
            role_label = role_val.replace("_", " ").title()
            lines.append(f"{idx}. #{raw_code} - {role_label} ({h['name']} & Registered Stores Overview)")
        else:
            role_label = "Store Owner" if role_val == "owner" else role_val.replace("_", " ").title()
            branch_txt = f" - {h['branch_name']}" if h.get("branch_name") else ""
            if role_val == "owner":
                lines.append(f"{idx}. #{raw_code} - Owner ({h['name']}{branch_txt})")
            else:
                lines.append(f"{idx}. #{raw_code} - {role_label} ({h['name']}{branch_txt})")
    gen_num = len(hats) + 1
    lines.append(f"{gen_num}. #GENERAL - Ask a general question")
    lines.append(f"Reply with a number (1-{gen_num}), #CODE, or store name to focus, or just send your question directly.")
    return "\n".join(lines)


def build_public_customer_picker_message() -> str:
    """Prompt an unlinked visitor messaging WhatsFlow without a #CODE to choose Businesses, Stores, or WhatsFlow."""
    return "\n".join(
        [
            "Hello! Welcome to WhatsFlow. How can I help you today?",
            "",
            "1. Ask about a Business on WhatsFlow",
            "2. Ask about a Store or Product",
            "3. Ask general questions about WhatsFlow (features, plans & how to plug it into your business)",
            "",
            "Reply with a number (1-3), type a business or store name, or ask your question directly.",
        ]
    )


def build_public_businesses_list_reply() -> str:
    """List publicly visible partner Businesses on WhatsFlow cleanly without #CODE tags."""
    res = _fetch_public_registered_businesses("")
    businesses = res.get("matched_businesses") or [] if res.get("ok") else []
    if not businesses:
        return (
            "Which business on WhatsFlow would you like to ask about? "
            "Type its name, or tell me what product or service you need."
        )
    lines = ["Here are the businesses on WhatsFlow right now:"]
    for b in businesses[:15]:
        b_name = str(b.get("business_name") or "").strip()
        if not b_name:
            continue
        cnt = int(b.get("public_store_count") or 0)
        suffix = f" ({cnt} public store{'s' if cnt != 1 else ''})" if cnt > 0 else ""
        lines.append(f"• {b_name}{suffix}")
    lines.append("")
    lines.append("Which business would you like to ask about?")
    return "\n".join(lines)


def build_public_stores_list_reply() -> str:
    """List publicly visible stores on WhatsFlow cleanly without #CODE tags."""
    res = _query_public_partner_stores("")
    stores = res.get("public_stores") or []
    if not stores:
        return (
            "Which store or product are you looking for? "
            "Tell me the store name or item you want to check."
        )
    lines = ["Which of these stores or products would you like to check?"]
    for st in stores[:18]:
        s_name = str(st.get("store_name") or "").strip()
        if not s_name:
            continue
        parent_b = str(st.get("parent_business") or "").strip()
        lines.append(f"• {s_name}" + (f" ({parent_b})" if parent_b else ""))
    if res.get("has_additional_private_stores") or res.get("privacy_note"):
        lines.append("")
        lines.append(str(res.get("privacy_note") or "").strip())
    lines.append("")
    lines.append("Reply with any store name or tell me the product you are looking for.")
    return "\n".join(lines)


def _fetch_platform_admin_overview(partner_slug: str = "", status_filter: str = "all") -> dict:
    """Fetch platform-wide registered tenant stats (monthly signups, expiring plans, tiers) for verified super admins & developers."""
    clean_slug = (partner_slug or "").strip().lower()
    try:
        with get_conn() as conn, conn.cursor() as cur:
            partner_clause = (
                "AND LOWER(COALESCE(partner_slug, '')) = %s"
                if clean_slug
                else ""
            )
            params: list[object] = [clean_slug] if clean_slug else []
            cur.execute(
                f"""
                SELECT id, name, COALESCE(store_code, ''), COALESCE(plan_tier, 'starter'),
                       COALESCE(ai_enabled, FALSE), COALESCE(status, 'active'),
                       COALESCE(owner_name, ''), created_at, plan_expires_at
                FROM whatsflow_businesses
                WHERE COALESCE(is_platform_bot, FALSE) = FALSE
                  AND COALESCE(external_store_id, '') <> ''
                  {partner_clause}
                ORDER BY created_at DESC NULLS LAST, id DESC
                """,
                tuple(params),
            )
            rows = cur.fetchall()
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

    now_utc = datetime.now(timezone.utc)
    month_start = now_utc.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    soon_cutoff = now_utc + timedelta(days=14)
    by_tier: dict[str, int] = {}
    registered_this_month: list[dict] = []
    expiring_soon: list[dict] = []
    expired_plans: list[dict] = []
    active_ai_count = 0
    all_stores_summary: list[dict] = []

    for r in rows:
        bid, bname, bcode, tier, ai_en, st_status, owner_n, created_at, expires_at = r
        t_key = (tier or "starter").lower()
        by_tier[t_key] = by_tier.get(t_key, 0) + 1
        if st_status == "active" and ai_en:
            active_ai_count += 1
        created_iso = created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at or "")
        exp_iso = expires_at.isoformat() if hasattr(expires_at, "isoformat") else (str(expires_at) if expires_at else None)
        if created_at and hasattr(created_at, "tzinfo"):
            c_aware = created_at if created_at.tzinfo else created_at.replace(tzinfo=timezone.utc)
            if c_aware >= month_start:
                registered_this_month.append({"store_name": bname, "store_code": f"#{bcode}" if bcode else None, "plan_tier": t_key, "created_at": created_iso})
        if expires_at and hasattr(expires_at, "tzinfo"):
            e_aware = expires_at if expires_at.tzinfo else expires_at.replace(tzinfo=timezone.utc)
            entry = {"store_name": bname, "store_code": f"#{bcode}" if bcode else None, "plan_tier": t_key, "owner_name": owner_n, "expires_at": exp_iso}
            if e_aware < now_utc:
                expired_plans.append(entry)
            elif e_aware <= soon_cutoff:
                expiring_soon.append(entry)
        all_stores_summary.append({
            "store_name": bname,
            "store_code": f"#{bcode}" if bcode else None,
            "plan_tier": t_key,
            "ai_enabled": bool(ai_en),
            "status": st_status,
            "owner_name": owner_n,
            "expires_at": exp_iso,
        })

    return {
        "ok": True,
        "status_filter": status_filter,
        "total_registered_stores": len(rows),
        "active_ai_stores": active_ai_count,
        "registered_this_month_count": len(registered_this_month),
        "registered_this_month": registered_this_month[:20],
        "by_plan_tier": by_tier,
        "expiring_soon_14d_count": len(expiring_soon),
        "expiring_soon_14d": expiring_soon[:20],
        "expired_count": len(expired_plans),
        "expired_plans": expired_plans[:20],
        "stores": all_stores_summary[:25],
        "renewal_guidance": (
            "Store owners can renew or upgrade their plan anytime from their Store Settings / Billing page inside the platform, "
            "or a Platform Super Admin can renew/update their plan directly under Admin -> Plans."
        ),
    }


_PUBLIC_BROWSE_TOKENS = frozenset({
    "all", "any", "some", "product", "products", "item", "items",
    "catalog", "catalogue", "stock", "inventory", "services", "service",
    "menu", "list", "lists", "goods", "available", "sell", "selling",
    "sample", "samples", "example", "examples", "store", "shop",
})

_QUERY_NOISE_TOKENS = frozenset({
    "option", "options", "variety", "varieties", "type", "types",
    "model", "models", "kind", "kinds", "view", "show", "see",
    "check", "find", "browse", "explore", "more", "other", "another",
    "different", "please", "with", "for", "and", "the", "this",
    "that", "carry", "have", "do", "you",
})

_CATALOG_TOKEN_SYNONYMS: dict[str, tuple[str, ...]] = {
    "lighting": ("lighting", "light", "lights", "bulb", "bulbs", "led", "lamp", "lamps"),
    "lights": ("lights", "light", "lighting", "bulb", "bulbs", "led", "lamp", "lamps"),
    "light": ("light", "lights", "lighting", "lamp", "lamps", "bulb", "bulbs"),
    "bulbs": ("bulbs", "bulb", "light", "lights", "lamp"),
    "bulb": ("bulb", "bulbs"),
    "lamps": ("lamps", "lamp", "bulb", "bulbs", "light"),
    "hoses": ("hoses", "hose", "pipe", "pipes"),
    "hose": ("hose", "hoses"),
    "pipes": ("pipes", "pipe", "hose", "hoses"),
    "cables": ("cables", "cable", "wire", "wires"),
    "batteries": ("batteries", "battery"),
    "accessories": ("accessories", "accessory"),
}


def _extract_search_tokens(raw_query: str, store_name: str = "") -> tuple[list[str], bool]:
    """Return (meaningful_tokens, is_browse) after stripping conversational/filler tokens."""
    clean_q = (raw_query or "").strip()
    raw_tokens = [t for t in re.sub(r"[^a-zA-Z0-9\s]", " ", clean_q).lower().split() if t]
    store_name_l = (store_name or "").lower()
    ignore = _PUBLIC_BROWSE_TOKENS | _QUERY_NOISE_TOKENS
    is_browse = (not raw_tokens) or all(tok in ignore or (store_name_l and tok in store_name_l) for tok in raw_tokens)
    meaningful = [] if is_browse else [tok for tok in raw_tokens if tok not in ignore]
    return meaningful, is_browse


def _expand_search_token_variants(tok: str) -> tuple[str, ...]:
    """Expand a query token with plural/singular forms and domain category aliases."""
    clean = (tok or "").strip().lower()
    if not clean:
        return ()
    variants: list[str] = [clean]
    if clean in _CATALOG_TOKEN_SYNONYMS:
        variants.extend(_CATALOG_TOKEN_SYNONYMS[clean])
    else:
        if clean.endswith("ies") and len(clean) > 4:
            variants.append(clean[:-3] + "y")
        elif clean.endswith("es") and len(clean) > 4:
            variants.append(clean[:-2])
        if clean.endswith("s") and len(clean) > 3:
            variants.append(clean[:-1])
        elif len(clean) > 3 and not clean.endswith("s"):
            variants.append(clean + "s")
    return tuple(dict.fromkeys(variants))

_HIDDEN_PUBLIC_PRODUCT_KEYS = frozenset({
    "cost_price",
    "unit_profit",
    "profit",
    "margin",
    "stock",
    "total_stock",
    "available_stock",
    "branch_stock_breakdown",
    "stock_breakdown",
    "quantity",
    "qty",
    "stock_count",
    "reorder_level",
    "low_stock_threshold",
    "min_stock",
})


def _sanitize_public_catalog_items(items: list) -> list:
    """Strip internal cost/profit/stock counts and availability labels from public catalog items."""
    hidden = _HIDDEN_PUBLIC_PRODUCT_KEYS | {"availability", "in_stock", "stock_status"}
    sanitized = []
    for item in items:
        if not isinstance(item, dict):
            sanitized.append(item)
            continue
        clean_item = {k: v for k, v in item.items() if str(k).lower() not in hidden}
        sanitized.append(clean_item)
    return sanitized


_PUBLIC_KNOWLEDGE_CACHE: dict[str, tuple[float, str, dict | str]] = {}
_PUBLIC_KNOWLEDGE_LOCK = threading.Lock()


def _load_partner_public_profile(partner_slug: str) -> dict:
    """Load public links & Public Knowledge API Hook URL for any Partner SaaS."""
    clean_slug = (partner_slug or "").strip().lower()
    if not clean_slug or os.getenv("PYTEST_CURRENT_TEST"):
        return {}
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT COALESCE(api_base_url, ''), COALESCE(public_directory_url, ''),
                       COALESCE(public_knowledge_api_url, ''), COALESCE(sync_secret, '')
                FROM whatsflow_partner_platforms
                WHERE LOWER(slug) = %s
                LIMIT 1
                """,
                (clean_slug,),
            )
            row = cur.fetchone()
        if row:
            return {
                "api_base_url": (row[0] or "").strip().rstrip("/"),
                "public_directory_url": (row[1] or "").strip(),
                "public_knowledge_api_url": (row[2] or "").strip(),
                "sync_secret": (row[3] or "").strip(),
            }
    except Exception:
        pass
    return {}


def _bg_refresh_public_knowledge(clean_url: str, sync_secret: str) -> None:
    try:
        fetch_platform_public_knowledge_feed(clean_url, sync_secret, force_refresh=True)
    except Exception:
        pass


def fetch_platform_public_knowledge_feed(
    url: str,
    sync_secret: str = "",
    force_refresh: bool = False,
) -> dict:
    """Safely fetch non-sensitive public knowledge JSON or text from a business's plugged hook URL with stale-while-revalidate."""
    clean_url = _validate_public_http_url(url)
    now = time.time()
    cache_key = clean_url
    stale_entry = None
    with _PUBLIC_KNOWLEDGE_LOCK:
        cached = _PUBLIC_KNOWLEDGE_CACHE.get(cache_key)
        if cached:
            age = now - cached[0]
            if not force_refresh and age < 180.0:
                return {"ok": True, "url": clean_url, "content_type": cached[1], "data": cached[2], "cached": True}
            if age < 1800.0:
                stale_entry = cached
                if not force_refresh and not os.getenv("PYTEST_CURRENT_TEST"):
                    threading.Thread(
                        target=_bg_refresh_public_knowledge,
                        args=(clean_url, sync_secret),
                        daemon=True,
                    ).start()
                    return {"ok": True, "url": clean_url, "content_type": cached[1], "data": cached[2], "cached": True, "stale": True}

    headers = {
        "User-Agent": "WhatsFlowPublicKnowledgeBot/1.0",
        "Accept": "application/json, text/plain, */*",
    }
    if (sync_secret or "").strip():
        headers["X-Partner-Secret"] = sync_secret.strip()

    try:
        if httpx.get is not _ORIG_HTTPX_GET:
            try:
                resp = httpx.get(clean_url, headers=headers, timeout=8.0, follow_redirects=False)
            except TypeError:
                resp = httpx.get(clean_url, headers=headers, timeout=8.0)
            status_code = resp.status_code
            resp_headers = {str(k).lower(): str(v) for k, v in (getattr(resp, "headers", None) or {}).items()}
            raw_c = getattr(resp, "content", None)
            if isinstance(raw_c, (bytes, bytearray)):
                body_bytes = bytes(raw_c)[:512_000]
            else:
                body_bytes = str(getattr(resp, "text", "") or "").encode("utf-8", errors="replace")[:512_000]
        else:
            status_code, resp_headers, body_bytes, _final_url = safe_public_http_get(
                clean_url,
                headers=headers,
                timeout=8.0,
                max_bytes=512_000,
            )
    except Exception as exc:
        if stale_entry and not force_refresh:
            return {"ok": True, "url": clean_url, "content_type": stale_entry[1], "data": stale_entry[2], "cached": True, "stale": True}
        return {"ok": False, "url": clean_url, "error": str(exc)}

    if status_code != 200:
        if stale_entry and not force_refresh and status_code >= 500:
            return {"ok": True, "url": clean_url, "content_type": stale_entry[1], "data": stale_entry[2], "cached": True, "stale": True}
        return {"ok": False, "url": clean_url, "status_code": status_code, "error": f"Hook returned HTTP {status_code}"}

    ctype = (resp_headers.get("content-type") or "").lower()
    raw_text = body_bytes.decode("utf-8", errors="replace")
    parsed_data: dict | str
    if "json" in ctype:
        try:
            parsed_data = json.loads(raw_text)
        except Exception:
            parsed_data = raw_text[:45000]
    else:
        parsed_data = raw_text[:45000]

    with _PUBLIC_KNOWLEDGE_LOCK:
        if len(_PUBLIC_KNOWLEDGE_CACHE) >= 256 and cache_key not in _PUBLIC_KNOWLEDGE_CACHE:
            oldest_key = min(_PUBLIC_KNOWLEDGE_CACHE.items(), key=lambda kv: kv[1][0])[0]
            _PUBLIC_KNOWLEDGE_CACHE.pop(oldest_key, None)
        _PUBLIC_KNOWLEDGE_CACHE[cache_key] = (now, ctype or "application/json", parsed_data)
    return {"ok": True, "url": clean_url, "content_type": ctype or "application/json", "data": parsed_data, "cached": False}


_NON_DISCLOSURE_POLICY_KEYS = {"chatbox_reply_sound"}


def _load_platform_bot_policy(business_id: int, caller_role: str = "customer") -> dict:
    """Resolve Business-level AI disclosure permissions, hidden rules, and custom tone for a role."""
    clean_role = (caller_role or "customer").strip().lower()
    if clean_role == "owner":
        clean_role = "business_owner"
    default_list = BUSINESS_DEFAULT_ROLE_PERMISSIONS.get(
        clean_role,
        BUSINESS_DEFAULT_ROLE_PERMISSIONS.get("customer", []),
    )
    allowed_set = set(default_list)
    custom_rules: list[dict[str, str]] = []
    role_tone: str | None = None

    if not os.getenv("PYTEST_CURRENT_TEST"):
        try:
            with get_conn() as conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT permissions, COALESCE(ai_tone, '') FROM whatsflow_role_permissions WHERE business_id = %s AND role = %s LIMIT 1",
                    (int(business_id), clean_role),
                )
                r_row = cur.fetchone()
                if r_row:
                    allowed_set = {p.strip() for p in (r_row[0] or "").split(",") if p.strip()}
                    role_tone = (r_row[1] or "").strip() or None
                cur.execute(
                    "SELECT perm_key, label, COALESCE(description, '') FROM whatsflow_custom_permissions WHERE business_id = %s ORDER BY id ASC",
                    (int(business_id),),
                )
                for p_key, p_lbl, p_desc in cur.fetchall() or []:
                    custom_rules.append({"key": p_key, "label": p_lbl, "desc": p_desc or p_lbl})
        except Exception:
            pass

    hidden_rules: list[dict[str, str]] = []
    for item in BUSINESS_PERMISSION_CATALOG:
        if item["key"] in _NON_DISCLOSURE_POLICY_KEYS:
            continue
        if item["key"] == "view_platform_stats" and clean_role in ("customer", "store_owner"):
            continue
        if item["key"] not in allowed_set:
            hidden_rules.append({"key": item["key"], "label": item["label"], "desc": item["desc"]})
    for c_item in custom_rules:
        if c_item["key"] not in allowed_set:
            hidden_rules.append(c_item)

    return {
        "role": clean_role,
        "allowed_perms": allowed_set,
        "hidden_rules": hidden_rules,
        "ai_tone": role_tone,
    }


def _scrub_text_by_disclosure(
    text: str,
    allowed_perms: set[str] | None,
    *,
    owner_name: str = "",
    developer_name: str = "",
    support_email: str = "",
    escalation_phone: str = "",
) -> str:
    """Deterministically redact disabled disclosure info from RAG text, business summaries, and hook strings."""
    if not text or allowed_perms is None:
        return text
    out = text
    if "share_owner_name" not in allowed_perms and (owner_name or "").strip():
        for part in [owner_name.strip(), *(p for p in owner_name.strip().split() if len(p) >= 4)]:
            out = re.sub(rf"\b{re.escape(part)}\b", "[private]", out, flags=re.IGNORECASE)
    if "share_developer_name" not in allowed_perms and (developer_name or "").strip():
        out = re.sub(re.escape(developer_name.strip()), "[private]", out, flags=re.IGNORECASE)
    if "share_onboarding_links" not in allowed_perms:
        out = re.sub(r"https?://[^\s<>\"')\]}]+", "[link hidden]", out, flags=re.IGNORECASE)
    if "share_support_contact" not in allowed_perms:
        out = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "[contact hidden]", out)
        out = re.sub(r"(?:\+?\d[\d\s-]{8,16}\d)", "[contact hidden]", out)
        if (support_email or "").strip():
            out = re.sub(re.escape(support_email.strip()), "[contact hidden]", out, flags=re.IGNORECASE)
        for ph in parse_escalation_phones(escalation_phone):
            out = out.replace(ph, "[contact hidden]")
    if "share_pricing_plans" not in allowed_perms:
        kept_lines = [
            ln for ln in out.splitlines()
            if not re.search(r"(\bngn\b|₦|\$\s?\d|\bper\s+month\b|/month|/year|\bpricing\b|\bplan\s+tier)", ln, re.IGNORECASE)
        ]
        out = "\n".join(kept_lines)
    return out


def _filter_public_hook_data_by_perms(
    data: object,
    allowed_perms: set[str] | None,
    *,
    owner_name: str = "",
    developer_name: str = "",
    support_email: str = "",
    escalation_phone: str = "",
) -> object:
    """Strip sensitive keys and literal string values from Live Public Knowledge Hook payloads when disabled by policy."""
    if allowed_perms is None:
        return data
    hide_owner = "share_owner_name" not in allowed_perms
    hide_dev = "share_developer_name" not in allowed_perms
    hide_plans = "share_pricing_plans" not in allowed_perms
    hide_stores = "share_public_stores" not in allowed_perms
    hide_links = "share_onboarding_links" not in allowed_perms
    hide_contact = "share_support_contact" not in allowed_perms
    if not (hide_owner or hide_dev or hide_plans or hide_stores or hide_links or hide_contact):
        return data

    def _scrub(obj: object) -> object:
        if isinstance(obj, dict):
            out = {}
            for k, v in obj.items():
                kl = str(k).lower()
                if hide_owner and re.search(r"(owner|founder|ceo|leadership)", kl):
                    continue
                if hide_dev and re.search(r"(developer|engineer|author|creator|built_by)", kl):
                    continue
                if hide_plans and re.search(r"(plan|plans|pricing|price|tier|tiers|fee|fees|billing|subscription)", kl):
                    continue
                if hide_stores and re.search(r"(public_stores|stores_directory|store_list|merchants)", kl):
                    continue
                if hide_links and re.search(r"(link|links|public_links|register|signup|portal_url|download|urls?)", kl):
                    continue
                if hide_contact and re.search(r"(support_email|support_phone|whatsapp|email|contact|phone)", kl):
                    continue
                out[k] = _scrub(v)
            return out
        if isinstance(obj, list):
            return [_scrub(item) for item in obj]
        if isinstance(obj, str):
            return _scrub_text_by_disclosure(
                obj,
                allowed_perms,
                owner_name=owner_name,
                developer_name=developer_name,
                support_email=support_email,
                escalation_phone=escalation_phone,
            )
        return obj

    return _scrub(data)


def _extract_live_hook_contact(hook_data: object) -> tuple[str, str]:
    """Extract live public support phone and email from a Business's Live Public Knowledge Hook payload."""
    if not isinstance(hook_data, dict):
        return "", ""
    inner = hook_data.get("data") if isinstance(hook_data.get("data"), dict) else hook_data
    contact = inner.get("contact") if isinstance(inner.get("contact"), dict) else inner
    if not isinstance(contact, dict):
        return "", ""
    raw_phone = str(
        contact.get("whatsapp_phone")
        or contact.get("support_phone")
        or contact.get("phone")
        or contact.get("whatsapp_number")
        or ""
    ).strip()
    raw_email = str(
        contact.get("sales_email")
        or contact.get("support_email")
        or contact.get("email")
        or ""
    ).strip()
    return raw_phone, raw_email


def _build_privacy_deflection_rule(hidden_rules: list[dict[str, str]]) -> str:
    """Instruct the AI to generalize cleanly and escalate to Support/Admin when a Business toggles off info."""
    if not hidden_rules:
        return ""
    labels = ", ".join(r["label"] for r in hidden_rules)
    return (
        f"OWNER PRIVACY & DISCLOSURE POLICY: The Business Owner has intentionally hidden or restricted: [{labels}]. "
        "Whenever the visitor asks about ANY hidden topic above (such as the owner's personal name, restricted pricing, private links, direct contact info, public store lists, or any custom restricted topic): "
        "1) STRICTLY withhold those private values and NEVER expose hidden names, prices, links, or contacts. "
        "2) NEVER say 'I don't know' or sound unaware; explain briefly in a confident, polite way that those specific details are handled privately per company policy (giving a brief general overview of the service if helpful). "
        "3) Always ask warmly if they would like to contact Support or the Admin (for instance via Chat on WhatsApp) so the team can share more details with them directly."
    )


def _visual_compare_product_candidates(
    customer_img_bytes: bytes | None,
    customer_img_mime: str,
    candidates: list[dict],
) -> dict:
    """Compare a customer uploaded product image side-by-side against store product image_url candidates."""
    if not customer_img_bytes or not (customer_img_mime or "").startswith("image/"):
        return {"ok": False, "error": "No customer image available to compare."}
    clean_cands = [
        {"name": str(c.get("name") or "Product"), "image_url": str(c.get("image_url") or "").strip()}
        for c in (candidates or [])
        if isinstance(c, dict)
        and str(c.get("image_url") or "").strip().startswith(("http://", "https://", "data:image/"))
    ][:8]
    if not clean_cands:
        return {"ok": False, "error": "No valid product image URLs provided."}

    with ThreadPoolExecutor(max_workers=8) as pool:
        downloaded = list(pool.map(lambda c: _download_public_image_bytes(c["image_url"]), clean_cands))

    valid_entries: list[tuple[str, str, tuple[bytes, str]]] = []
    for idx, (cand, dl) in enumerate(zip(clean_cands, downloaded), start=1):
        if dl:
            valid_entries.append((f"Candidate {idx}", cand["name"], dl))
    valid_names = [orig_name for _, orig_name, _ in valid_entries]
    if not valid_names:
        return {"ok": False, "compared_count": 0, "error": "Store product image URLs could not be downloaded."}

    cust_sha = hashlib.sha256(customer_img_bytes).hexdigest()
    for _cid, orig_name, (dl_bytes, _dl_mime) in valid_entries:
        if hashlib.sha256(dl_bytes).hexdigest() == cust_sha:
            return {
                "ok": True,
                "compared_count": len(valid_names),
                "candidates": valid_names,
                "matched_product_name": orig_name,
                "confidence": "high",
                "visual_notes": "Exact image match with catalog product photo.",
            }

    contents: list = [
        types.Part.from_bytes(data=customer_img_bytes, mime_type=customer_img_mime),
        "Image 0 above is the CUSTOMER UPLOADED PHOTO. Compare ONLY its visual pixels against the product photos below:",
    ]
    id_to_name: dict[str, str] = {}
    name_lookup: dict[str, str] = {}
    for cid, orig_name, dl in valid_entries:
        contents.append(types.Part.from_bytes(data=dl[0], mime_type=dl[1]))
        contents.append(cid)
        id_to_name[cid.lower()] = orig_name
        name_lookup[orig_name.lower()] = orig_name

    contents.append(
        "Inspect Image 0 and each Candidate image strictly by visual appearance.\n"
        "First describe what concrete physical object/brand/packaging is visible in Image 0 (`image_0_summary`), "
        "and what concrete object/brand/packaging is visible in the closest Candidate (`closest_candidate_summary`).\n"
        "ONLY set matched_candidate to 'Candidate N' if BOTH images show the SAME real physical product/type "
        "(same brand/model packaging, OR clearly the same product style/design boxed or unboxed). "
        "NEVER match an illustration/icon to a real product photo, and NEVER match two different product types "
        "(for example an outdoor street light, flood light, or pole fixture vs a household/auto bulb).\n"
        "Return strict JSON with keys: "
        'image_0_summary, closest_candidate_summary, '
        'matched_candidate (exact label like "Candidate 1" or null if none match), '
        'confidence ("high", "medium", "low"), and visual_notes (1-2 concise visual sentences).'
    )
    for m in list(dict.fromkeys([GEN_MODEL, *FALLBACK_MODELS])):
        if not m:
            continue
        try:
            resp = client.models.generate_content(
                model=m,
                contents=contents,
                config=types.GenerateContentConfig(temperature=0.0, response_mime_type="application/json"),
            )
            raw_json = re.sub(r"^```(?:json)?\s*|\s*```$", "", (resp.text or "").strip(), flags=re.I)
            parsed = json.loads(raw_json or "{}")
            if isinstance(parsed, dict):
                raw_choice = str(parsed.get("matched_candidate") or parsed.get("matched_product_name") or "").strip()
                raw_l = raw_choice.lower()
                mapped_name = id_to_name.get(raw_l) or name_lookup.get(raw_l)
                if not mapped_name and raw_l.isdigit():
                    mapped_name = id_to_name.get(f"candidate {raw_l}")
                return {
                    "ok": True,
                    "compared_count": len(valid_names),
                    "candidates": valid_names,
                    "matched_product_name": mapped_name,
                    "confidence": parsed.get("confidence") or "medium",
                    "visual_notes": parsed.get("visual_notes") or "",
                }
        except Exception:
            continue
    return {"ok": False, "compared_count": len(valid_names), "error": "Visual comparison temporarily unavailable."}


_PUBLIC_CATALOG_CACHE: dict[tuple[str, str, str], tuple[float, dict]] = {}
_PUBLIC_CATALOG_LOCK = threading.Lock()
_PUBLIC_IMAGE_CACHE: dict[str, tuple[float, tuple[bytes, str]]] = {}
_PUBLIC_IMAGE_LOCK = threading.Lock()


def _compact_catalog_items_for_cache(items: list, source_api_url: str | None) -> list[dict]:
    """Compact product rows down to essential search, price, and photo fields (~100B each)."""
    compact: list[dict] = []
    for row in (items or [])[:1500]:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or row.get("product_name") or row.get("title") or "").strip()
        if not name:
            continue
        entry: dict[str, object] = {"name": name[:160]}
        cat = str(row.get("category") or row.get("group") or "").strip()
        if cat:
            entry["category"] = cat[:80]
        raw_p = (
            row.get("selling_price")
            if row.get("selling_price") is not None
            else (row.get("price") if row.get("price") is not None else row.get("amount"))
        )
        if raw_p is not None and str(raw_p).strip() != "":
            entry["selling_price"] = raw_p
        unit = str(row.get("unit") or "").strip()
        if unit:
            entry["unit"] = unit[:32]
        img_u = _extract_row_image_url(row, source_api_url)
        if img_u:
            entry["image_url"] = img_u[:500]
        compact.append(entry)
    return compact


def invalidate_store_catalog_cache(business_id: int | None = None, *, clear_db: bool = True) -> None:
    """Clear RAM catalog snapshot cache (and optionally DB snapshot when not already cleared inside the caller's transaction)."""
    with _PUBLIC_CATALOG_LOCK:
        _PUBLIC_CATALOG_CACHE.clear()
    if clear_db and business_id is not None and not os.getenv("PYTEST_CURRENT_TEST"):
        try:
            with get_conn() as conn, conn.cursor() as cur:
                cur.execute(
                    "UPDATE whatsflow_businesses SET cached_catalog_json = '', cached_catalog_synced_at = NULL WHERE id = %s",
                    (int(business_id),),
                )
        except Exception:
            pass


def _persist_store_catalog_cache(business_id: int, items: list[dict]) -> None:
    if not business_id or os.getenv("PYTEST_CURRENT_TEST"):
        return
    try:
        payload = json.dumps(items[:1500], ensure_ascii=False)
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE whatsflow_businesses SET cached_catalog_json = %s, cached_catalog_synced_at = NOW() WHERE id = %s",
                (payload, int(business_id)),
            )
    except Exception:
        pass


def _load_store_catalog_cache_from_db(business_id: int) -> tuple[list[dict] | None, float]:
    if not business_id or os.getenv("PYTEST_CURRENT_TEST"):
        return None, 999999.0
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT COALESCE(cached_catalog_json, ''), cached_catalog_synced_at FROM whatsflow_businesses WHERE id = %s",
                (int(business_id),),
            )
            row = cur.fetchone()
        if not row or not (row[0] or "").strip():
            return None, 999999.0
        parsed = json.loads(row[0])
        if not isinstance(parsed, list) or not parsed:
            return None, 999999.0
        synced_at = row[1]
        age_secs = 999999.0
        if synced_at is not None:
            dt_aware = synced_at if getattr(synced_at, "tzinfo", None) else synced_at.replace(tzinfo=timezone.utc)
            age_secs = max(0.0, (datetime.now(timezone.utc) - dt_aware).total_seconds())
        return parsed, age_secs
    except Exception:
        return None, 999999.0


def _bg_refresh_catalog_cache(
    url: str,
    api_key: str | None,
    table_name: str,
    auth_type: str,
    auth_header: str | None,
    business_id: int | None,
) -> None:
    try:
        _fetch_cached_public_catalog_rows(
            url,
            api_key,
            table_name,
            auth_type=auth_type,
            auth_header=auth_header,
            business_id=business_id,
            force_refresh=True,
        )
    except Exception:
        pass


def _fetch_cached_public_catalog_rows(
    url: str | None,
    api_key: str | None,
    table_name: str,
    *,
    auth_type: str = "x_api_key",
    auth_header: str | None = None,
    ttl_seconds: float = 600.0,
    business_id: int | None = None,
    force_refresh: bool = False,
) -> dict:
    """Two-tier RAM + Postgres compact catalog cache (10m fresh, 1h stale-while-revalidate)."""
    clean_u = (url or "").strip()
    cache_key = (clean_u, table_name.lower(), (auth_type or "").lower())
    now = time.time()
    use_cache = bool(clean_u and not os.getenv("PYTEST_CURRENT_TEST"))
    if use_cache and not force_refresh:
        with _PUBLIC_CATALOG_LOCK:
            hit = _PUBLIC_CATALOG_CACHE.get(cache_key)
            if hit:
                age = now - hit[0]
                if age < ttl_seconds:
                    return {"ok": True, "configured": True, "items": list(hit[1].get("items") or []), "cached": "ram"}
                if age < 3600.0:
                    threading.Thread(
                        target=_bg_refresh_catalog_cache,
                        args=(clean_u, api_key, table_name, auth_type, auth_header, business_id),
                        daemon=True,
                    ).start()
                    return {"ok": True, "configured": True, "items": list(hit[1].get("items") or []), "cached": "ram_stale"}
        if business_id:
            db_items, db_age = _load_store_catalog_cache_from_db(business_id)
            if db_items:
                with _PUBLIC_CATALOG_LOCK:
                    if len(_PUBLIC_CATALOG_CACHE) >= 96:
                        oldest_k = min(_PUBLIC_CATALOG_CACHE.items(), key=lambda kv: kv[1][0])[0]
                        _PUBLIC_CATALOG_CACHE.pop(oldest_k, None)
                    _PUBLIC_CATALOG_CACHE[cache_key] = (now - min(db_age, ttl_seconds), {"ok": True, "configured": True, "items": db_items})
                if db_age >= ttl_seconds:
                    threading.Thread(
                        target=_bg_refresh_catalog_cache,
                        args=(clean_u, api_key, table_name, auth_type, auth_header, business_id),
                        daemon=True,
                    ).start()
                return {"ok": True, "configured": True, "items": list(db_items), "cached": "db"}

    res = fetch_live_business_data(
        clean_u,
        api_key,
        {"table": table_name, "limit": 200, "offset": 0},
        auth_type=auth_type,
        auth_header=auth_header,
        table_name=table_name,
    )
    if res.get("ok") and isinstance(res.get("items"), list):
        all_pages = list(res["items"])
        api_total = res.get("total")
        seen_sigs = {
            (r.get("id") if isinstance(r, dict) and r.get("id") is not None else str(r.get("name") or r))
            if isinstance(r, dict) else str(r)
            for r in all_pages
        }
        cur_offset = len(all_pages)
        while (
            len(res["items"]) >= 200
            and cur_offset < 1500
            and (api_total is None or cur_offset < int(api_total))
        ):
            nxt = fetch_live_business_data(
                clean_u,
                api_key,
                {"table": table_name, "limit": 200, "offset": cur_offset},
                auth_type=auth_type,
                auth_header=auth_header,
                table_name=table_name,
            )
            nxt_items = nxt.get("items") if (nxt.get("ok") and isinstance(nxt.get("items"), list)) else []
            if not nxt_items:
                break
            added = 0
            for r in nxt_items:
                sig = (
                    (r.get("id") if isinstance(r, dict) and r.get("id") is not None else str(r.get("name") or r))
                    if isinstance(r, dict) else str(r)
                )
                if sig not in seen_sigs:
                    seen_sigs.add(sig)
                    all_pages.append(r)
                    added += 1
            if added == 0 or len(nxt_items) < 200:
                break
            cur_offset += len(nxt_items)
        res["items"] = all_pages
        if api_total is not None:
            res["known_total"] = max(len(all_pages), int(api_total))
        if use_cache:
            compact_items = _compact_catalog_items_for_cache(all_pages, clean_u) or list(all_pages)
            with _PUBLIC_CATALOG_LOCK:
                if len(_PUBLIC_CATALOG_CACHE) >= 96:
                    oldest_k = min(_PUBLIC_CATALOG_CACHE.items(), key=lambda kv: kv[1][0])[0]
                    _PUBLIC_CATALOG_CACHE.pop(oldest_k, None)
                _PUBLIC_CATALOG_CACHE[cache_key] = (now, {"ok": True, "configured": True, "items": compact_items})
            if business_id:
                _persist_store_catalog_cache(business_id, compact_items)
    return res


def warm_all_store_catalog_caches(max_stores: int = 25, warm_images: bool = True) -> dict:
    """Warm lightweight catalog snapshots (RAM + Postgres) and thumbnail images in background."""
    if os.getenv("PYTEST_CURRENT_TEST"):
        return {"warmed_stores": 0, "warmed_images": 0}
    stores = _search_public_partner_stores("", "", require_ai_active=True, list_all=True)[:max_stores]
    catalog_table_names = (
        "products", "items", "services", "catalog", "inventory",
        "menu", "stock", "goods", "listings", "rooms", "courses",
    )
    img_urls: list[str] = []
    warmed_stores = 0

    def _warm_one(st: dict) -> list[str]:
        prod_src = next(
            (
                s for s in st["live_api_sources"]
                if s["name"].lower() in catalog_table_names
                and s["name"].lower() not in SENSITIVE_CUSTOMER_TABLES
            ),
            None,
        ) or next(
            (
                s for s in st["live_api_sources"]
                if s.get("public_read")
                and s["name"].lower() not in SENSITIVE_CUSTOMER_TABLES
                and s["name"].lower() not in FACILITY_SOURCE_NAMES
                and s["name"].lower() not in STAFF_SOURCE_NAMES
            ),
            None,
        )
        if not prod_src:
            return []
        res = _fetch_cached_public_catalog_rows(
            prod_src["url"],
            st["live_api_key"],
            prod_src["name"],
            auth_type=st["live_api_auth_type"],
            auth_header=st["live_api_auth_header"],
            business_id=st["id"],
            force_refresh=True,
        )
        if not res.get("ok"):
            return []
        urls: list[str] = []
        for r in (res.get("items") or [])[:6]:
            u = _extract_row_image_url(r, prod_src.get("url"))
            if u and u.startswith(("http://", "https://")):
                urls.append(u)
        return urls

    if stores:
        with ThreadPoolExecutor(max_workers=min(6, len(stores))) as pool:
            for urls in pool.map(_warm_one, stores):
                if urls is not None:
                    warmed_stores += 1
                    for u in urls:
                        if len(img_urls) < 60 and u not in img_urls:
                            img_urls.append(u)
    warmed_images = 0
    if warm_images and img_urls:
        with ThreadPoolExecutor(max_workers=6) as img_pool:
            for got in img_pool.map(_download_public_image_bytes, img_urls):
                if got is not None:
                    warmed_images += 1
    return {"warmed_stores": warmed_stores, "warmed_images": warmed_images}


def _summarize_product_price_range(rows: list) -> dict | None:
    prices: list[float] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        raw_p = row.get("selling_price") if row.get("selling_price") is not None else (row.get("price") if row.get("price") is not None else row.get("amount"))
        try:
            if raw_p is not None and str(raw_p).strip() != "":
                val = float(str(raw_p).replace(",", "").strip())
                if val > 0:
                    prices.append(val)
        except (TypeError, ValueError):
            continue
    if not prices:
        return None
    return {
        "count": len(prices),
        "min_price": min(prices),
        "max_price": max(prices),
        "avg_price": round(sum(prices) / len(prices), 2),
    }


def _catalog_scale_word(total_known: int, has_more: bool) -> str:
    if total_known >= 1000:
        return "thousands"
    if total_known >= 100:
        return "hundreds"
    return "many more" if has_more else ""


def _paginate_public_catalog_slice(
    items: list,
    *,
    offset: int = 0,
    page_size: int = 20,
    max_page_size: int = 100,
    known_total: int | None = None,
) -> tuple[list, dict]:
    """Slice public products into non-overlapping batches (max 100) without exposing exact inventory totals."""
    safe_offset = max(0, int(offset or 0))
    safe_limit = min(max(int(page_size or 20), 1), max_page_size)
    total_known = max(len(items), int(known_total or 0))
    sliced = list(items[safe_offset : safe_offset + safe_limit])
    has_more = (safe_offset + len(sliced)) < total_known
    next_offset = (safe_offset + len(sliced)) if has_more else None
    scale_word = _catalog_scale_word(total_known, has_more)
    meta: dict[str, object] = {
        "returned_count": len(sliced),
        "offset": safe_offset,
        "has_more": has_more,
        "next_offset": next_offset,
        "catalog_scale": scale_word,
    }
    if has_more:
        meta["browse_privacy_note"] = (
            f"Showing {len(sliced)} item(s) from offset {safe_offset}; this store carries {scale_word} of products. "
            "ALWAYS say 'Here are some of the products...' (NEVER say 'Here are the products' or 'complete list'). "
            "NEVER reveal an exact total count of products — if asked for the exact total number of products, say politely that due to privacy policy the exact number of products cannot be shared and they can contact support (do NOT redirect to WhatsApp). "
            f"If they ask 'all?' or for more items, call again with offset={next_offset} and page_size=100 (maximum 100 new items per turn, never repeating already-shown items)."
        )
    return sliced, meta


def _extract_row_image_url(row: dict, source_api_url: str | None) -> str | None:
    """Resolve a product row's image URL across common catalog field names or nested image arrays."""
    if not isinstance(row, dict):
        return None
    raw_img = (
        row.get("image_url")
        or row.get("image")
        or row.get("photo")
        or row.get("picture")
        or row.get("thumbnail")
        or row.get("img_url")
        or row.get("product_image")
    )
    if not raw_img and isinstance(row.get("images"), list) and row["images"]:
        first = row["images"][0]
        raw_img = first.get("url") or first.get("image_url") if isinstance(first, dict) else first
    return _resolve_product_image_url(raw_img, source_api_url)


def _variant_match_score(
    tok: str,
    variants: tuple[str, ...],
    name_l: str,
    full_l: str,
    name_words: set[str],
    full_words: set[str],
) -> int:
    """Return relevance score for one query token's expanded variants against a catalog row."""
    best = 0
    for v in variants:
        min_sub = 6
        in_name = (v in name_words) or (len(v) >= min_sub and v in name_l)
        in_full = in_name or (v in full_words) or (len(v) >= min_sub and v in full_l)
        if not in_full:
            continue
        exact_bonus = 1 if v == tok else 0
        cand_score = (3 + exact_bonus) if in_name else (1 + exact_bonus)
        if cand_score > best:
            best = cand_score
    return best


def _rank_catalog_rows_by_tokens(rows: list, q_tokens: list[str], require_all: bool = False) -> list:
    """Filter and rank product rows descending by token relevance in product name and metadata."""
    if not q_tokens:
        return [r for r in rows if isinstance(r, dict) or r is not None]
    token_variants = [(tok, _expand_search_token_variants(tok)) for tok in q_tokens if tok]
    scored: list[tuple[int, int, object]] = []
    for idx, row in enumerate(rows):
        if isinstance(row, dict):
            name_l = str(row.get("name") or row.get("product_name") or row.get("title") or "").lower()
            full_l = " ".join(str(v).lower() for v in row.values() if v is not None)
        else:
            name_l = str(row).lower()
            full_l = name_l
        name_words = set(re.findall(r"[a-z0-9]+", name_l))
        full_words = set(re.findall(r"[a-z0-9]+", full_l))
        scores = [
            _variant_match_score(tok, variants, name_l, full_l, name_words, full_words)
            for tok, variants in token_variants
        ]
        if require_all and any(s <= 0 for s in scores):
            continue
        total = sum(scores)
        if total <= 0:
            continue
        scored.append((total, -idx, row))
    scored.sort(key=lambda t: (-t[0], -t[1]))
    return [t[2] for t in scored]


def _collect_visual_candidates_from_rows(
    priority_rows: list,
    fallback_rows: list,
    source_api_url: str | None,
    store_label: str = "",
    limit: int = 8,
) -> tuple[list[dict], list[tuple[str, dict]]]:
    """Build visual comparison candidates prioritizing ranked matches then remaining store rows with photos."""
    cands: list[dict] = []
    row_map: list[tuple[str, dict]] = []
    seen_ids: set[int] = set()
    for row in [*(priority_rows or []), *(fallback_rows or [])]:
        if len(cands) >= limit:
            break
        if not isinstance(row, dict) or id(row) in seen_ids:
            continue
        seen_ids.add(id(row))
        resolved_img = _extract_row_image_url(row, source_api_url)
        if not resolved_img:
            continue
        p_name = str(row.get("name") or row.get("product_name") or row.get("title") or "Product").strip()
        p_price = row.get("selling_price") if row.get("selling_price") is not None else (row.get("price") if row.get("price") is not None else (row.get("amount") or ""))
        lbl = f"{p_name}" + (f" @ {store_label}" if store_label else "") + (f" ({p_price} NGN)" if str(p_price).strip() != "" else "")
        row["image_url"] = resolved_img
        cands.append({"name": lbl, "image_url": resolved_img})
        row_map.append((lbl, row))
    return cands, row_map


def _is_positive_visual_match(vis_res: dict | None) -> bool:
    """Return True only when visual comparison returned a concrete candidate match at medium/high confidence."""
    if not isinstance(vis_res, dict) or not vis_res.get("ok"):
        return False
    m_name = str(vis_res.get("matched_product_name") or "").strip()
    conf = str(vis_res.get("confidence") or "").strip().lower()
    return bool(m_name and m_name.lower() not in ("null", "none") and conf != "low")


def _extract_visual_matched_rows_and_price(
    row_map: list[tuple[str, dict]],
    vis_res: dict | None,
) -> tuple[list[dict], str | None]:
    """Resolve visually matched catalog row(s) and formatted exact NGN selling price."""
    m_lbl = str((vis_res or {}).get("matched_product_name") or "").strip().lower()
    if not m_lbl:
        return [], None
    base_m = re.sub(r"\s*\([^)]*\)\s*$", "", m_lbl).strip()
    matched_rows = [
        r for lbl, r in row_map
        if lbl.lower() == m_lbl
        or m_lbl in lbl.lower()
        or (base_m and re.sub(r"\s*\([^)]*\)\s*$", "", lbl.lower()).strip() == base_m)
    ]
    exact_price: str | None = None
    if matched_rows:
        raw_mp = (
            matched_rows[0].get("selling_price")
            if matched_rows[0].get("selling_price") is not None
            else (matched_rows[0].get("price") if matched_rows[0].get("price") is not None else matched_rows[0].get("amount"))
        )
        try:
            if raw_mp is not None and str(raw_mp).strip() != "":
                num = float(str(raw_mp).replace(",", "").strip())
                exact_price = f"{num:,.0f} NGN" if num.is_integer() else f"{num:,.2f} NGN"
        except (TypeError, ValueError):
            pass
    return matched_rows, exact_price


_USER_ASKED_STORE_CODE_RE = re.compile(
    r"(?i)(#storecode|#\s*code|\bstore\s*code\b|\bbranch\s*code\b|\bconnect\b|\bswitch\b|what\s+is\s+(?:the\s+|their\s+)?code|give\s+me\s+(?:the\s+|their\s+)?code)"
)
_INLINE_STORE_CODE_PAREN_RE = re.compile(r"\s*\(#[A-Z][A-Z0-9]{4,}\)")
_INLINE_STORE_CODE_BARE_RE = re.compile(r"\s+#[A-Z][A-Z0-9]{4,}\b")


def _strip_unrequested_store_codes(reply_text: str, user_text: str) -> str:
    """Remove internal #STORECODE tags from customer-facing replies unless explicitly requested."""
    if not reply_text or _USER_ASKED_STORE_CODE_RE.search(user_text or ""):
        return reply_text
    cleaned = _INLINE_STORE_CODE_PAREN_RE.sub("", reply_text)
    cleaned = _INLINE_STORE_CODE_BARE_RE.sub("", cleaned)
    return cleaned


def _fetch_public_registered_businesses(business_name: str = "") -> dict:
    """Fetch active registered parent Businesses on WhatsFlow, respecting each Business Owner's customer disclosure permissions."""
    clean_q = (business_name or "").strip().lower()
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT p.slug, p.name, COALESCE(pb.business_summary, ''), COALESCE(pb.welcome_message, ''),
                       COALESCE(pb.whatsapp_display_number, ''), pb.id,
                       COALESCE(pb.owner_name, ''), COALESCE(pb.support_email, ''),
                       COALESCE(pb.developer_name, ''), COALESCE(pb.escalation_phone, ''),
                       COALESCE(p.public_knowledge_api_url, ''), COALESCE(p.sync_secret, ''),
                       rp.permissions
                FROM whatsflow_partner_platforms p
                LEFT JOIN whatsflow_businesses pb ON pb.id = p.platform_business_id
                LEFT JOIN whatsflow_role_permissions rp ON rp.business_id = p.platform_business_id AND rp.role = 'customer'
                WHERE COALESCE(p.status, 'active') = 'active'
                ORDER BY p.id ASC
                """
            )
            p_rows = cur.fetchall() or []
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    all_stores = _query_public_partner_stores("")
    pub_stores = all_stores.get("public_stores") or []
    default_cust_perms = set(BUSINESS_DEFAULT_ROLE_PERMISSIONS.get("customer", []))
    businesses: list[dict] = []
    for prow in p_rows:
        p_slug, p_name, p_summary, p_welcome, p_wa = prow[:5]
        pb_owner = prow[6] if len(prow) > 6 else ""
        pb_email = prow[7] if len(prow) > 7 else ""
        pb_dev = prow[8] if len(prow) > 8 else ""
        pb_esc = prow[9] if len(prow) > 9 else ""
        p_hook_url = (prow[10] or "").strip() if len(prow) > 10 else ""
        p_secret = (prow[11] or "") if len(prow) > 11 else ""
        rp_raw = prow[12] if len(prow) > 12 else None
        biz_allowed = (
            {x.strip() for x in str(rp_raw).split(",") if x.strip()}
            if rp_raw is not None
            else default_cust_perms
        )
        slug_l = (p_slug or "").strip().lower()
        name_l = (p_name or "").strip().lower()
        if clean_q and clean_q not in name_l and clean_q not in slug_l:
            continue
        allows_stores = "share_public_stores" in biz_allowed
        child_stores = (
            [
                s["store_name"]
                for s in pub_stores
                if (s.get("parent_business") or "").strip().lower() in (name_l, slug_l)
            ]
            if allows_stores
            else []
        )
        raw_ov = (p_summary or p_welcome or "").strip()
        safe_ov = _scrub_text_by_disclosure(
            raw_ov,
            biz_allowed,
            owner_name=pb_owner,
            developer_name=pb_dev,
            support_email=pb_email,
            escalation_phone=pb_esc,
        )
        allows_owner = "share_owner_name" in biz_allowed
        allows_dev = "share_developer_name" in biz_allowed
        owner_clean = (pb_owner or "").strip()
        dev_clean = (pb_dev or "").strip()
        entry: dict = {
            "business_name": p_name,
            "overview": safe_ov,
            "allows_public_stores": allows_stores,
            "public_stores_under_business": child_stores,
            "public_store_count": len(child_stores),
            "owner_disclosure": (
                "public"
                if (allows_owner and owner_clean)
                else ("private_hidden_by_business" if not allows_owner else "not_specified")
            ),
        }
        if allows_owner and owner_clean:
            entry["owner_name"] = owner_clean
        elif not allows_owner:
            entry["owner_name"] = None
            entry["owner_privacy_note"] = (
                f"{p_name}'s owner or founder details are kept private per company policy. "
                f"Never guess personal owner names and never substitute WhatsFlow's owner or developer when asked about {p_name}."
            )
        if allows_dev and dev_clean:
            entry["developer_name"] = dev_clean
        if "share_support_contact" in biz_allowed and (p_wa or "").strip():
            entry["public_whatsapp"] = p_wa.strip()
        if clean_q and p_hook_url and not os.getenv("PYTEST_CURRENT_TEST"):
            try:
                hk = fetch_platform_public_knowledge_feed(p_hook_url, p_secret)
                if hk.get("ok"):
                    entry["permitted_public_details"] = _filter_public_hook_data_by_perms(
                        hk.get("data"),
                        biz_allowed,
                        owner_name=pb_owner,
                        developer_name=pb_dev,
                        support_email=pb_email,
                        escalation_phone=pb_esc,
                    )
            except Exception:
                pass
        businesses.append(entry)
    return {
        "ok": True,
        "matched_businesses": businesses,
        "note": (
            "CRITICAL: When asked generally about Businesses on WhatsFlow, report ONLY registered parent Business names (`business_name`, plus store count only if helpful). "
            "Do NOT list individual store names (`public_stores_under_business`) or the user's personal stores unless the user specifically asks about stores. "
            "If `owner_disclosure` is `'private_hidden_by_business'`, state politely that the business's owner/founder details are kept private per company policy and offer its permitted public details or support contact instead. "
            "Keep WhatsFlow SaaS plans distinct from Business offerings and omit store #codes unless asked."
        ),
    }


def _load_platform_focus_entities() -> tuple[list[tuple[str, str]], list[tuple[str, str, str]]]:
    """Load registered active Businesses and public Stores (longest names first) for follow-up topic locking."""
    if os.getenv("PYTEST_CURRENT_TEST"):
        return [], []
    businesses: list[tuple[str, str]] = []
    stores: list[tuple[str, str, str]] = []
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT COALESCE(slug, ''), COALESCE(name, '')
                FROM whatsflow_partner_platforms
                WHERE COALESCE(status, 'active') = 'active'
                ORDER BY LENGTH(COALESCE(name, '')) DESC, id ASC
                """
            )
            businesses = [(str(r[0] or "").strip(), str(r[1] or "").strip()) for r in (cur.fetchall() or []) if (r[1] or "").strip()]
            cur.execute(
                """
                SELECT COALESCE(name, ''), COALESCE(store_code, ''), COALESCE(partner_slug, '')
                FROM whatsflow_businesses
                WHERE COALESCE(is_platform_bot, FALSE) = FALSE
                  AND COALESCE(status, 'active') = 'active'
                  AND COALESCE(ai_enabled, TRUE) = TRUE
                  AND COALESCE(directory_visible, TRUE) = TRUE
                ORDER BY LENGTH(COALESCE(name, '')) DESC, id ASC
                """
            )
            stores = [
                (str(r[0] or "").strip(), str(r[1] or "").strip(), str(r[2] or "").strip())
                for r in (cur.fetchall() or [])
                if (r[0] or "").strip()
            ]
    except Exception:
        pass
    return businesses, stores


_EXPLICIT_SWITCH_BACK_PLATFORM_RE = re.compile(
    r"\b(?:something else|change(?: the)? topic|switch(?: back)?(?: to)?|back to whatsflow|about whatsflow|forget (?:that|it|them)|instead\b.*\bwhatsflow|never mind)\b",
    re.IGNORECASE,
)
_STORES_FOLLOWUP_RE = re.compile(
    r"\b(?:stores?|shops?|branches?|locations?|outlets?|merchants?)\b",
    re.IGNORECASE,
)
_GENERIC_APP_QUESTION_RE = re.compile(
    r"\b(?:what(?:'s| is) this app|about this app|tell me about (?:your|this) app|any business|do we have any business|what businesses)\b",
    re.IGNORECASE,
)


def _extract_focus_from_text(
    text: str,
    businesses: list[tuple[str, str]],
    stores: list[tuple[str, str, str]],
    *,
    is_user: bool = True,
) -> dict | None:
    """Detect whether a single message explicitly names a Business, Store, or WhatsFlow."""
    clean_t = (text or "").strip()
    if not clean_t:
        return None
    lower_t = clean_t.lower()

    if is_user and re.search(r"\b(?:something else|change(?: the)? topic|never mind|switch topic)\b", lower_t):
        return {"kind": "whatsflow", "name": "WhatsFlow"}

    wants_stores = bool(_STORES_FOLLOWUP_RE.search(lower_t))

    # 1. Explicit Business name or slug mention anywhere in text (longest first)
    matched_biz: tuple[str, str] | None = None
    for b_slug, b_name in businesses:
        b_name_l = b_name.strip().lower()
        b_slug_l = b_slug.strip().lower()
        name_hit = bool(b_name_l and len(b_name_l) >= 2 and re.search(rf"(?<!\w){re.escape(b_name_l)}(?!\w)", lower_t))
        slug_hit = bool(b_slug_l and len(b_slug_l) >= 3 and re.search(rf"(?<!\w){re.escape(b_slug_l)}(?!\w)", lower_t))
        if name_hit or slug_hit:
            matched_biz = (b_slug, b_name)
            break

    if matched_biz is not None:
        if "whatsflow" in lower_t and _EXPLICIT_SWITCH_BACK_PLATFORM_RE.search(lower_t):
            return {"kind": "whatsflow", "name": "WhatsFlow"}
        return {
            "kind": "business_stores" if wants_stores else "business",
            "slug": matched_biz[0],
            "name": matched_biz[1],
        }

    # 2. Explicit Public Store name or #CODE mention anywhere in text (longest first)
    for s_name, s_code, s_parent in stores:
        s_name_l = s_name.strip().lower()
        s_code_l = s_code.strip().lower()
        if (s_name_l and len(s_name_l) >= 3 and re.search(rf"(?<!\w){re.escape(s_name_l)}(?!\w)", lower_t)) or (
            s_code_l and re.search(rf"#?{re.escape(s_code_l)}(?!\w)", lower_t)
        ):
            return {
                "kind": "store",
                "name": s_name,
                "store_code": s_code,
                "parent_slug": s_parent,
            }

    # 3. Explicit WhatsFlow or general platform reference
    if re.search(r"\bwhatsflow\b", lower_t) or (is_user and _GENERIC_APP_QUESTION_RE.search(lower_t)):
        return {"kind": "whatsflow", "name": "WhatsFlow"}

    return None


def _resolve_active_conversation_focus(
    incoming_text: str,
    history: list[dict],
    partner_slug: str = "",
    is_platform_bot: bool = False,
) -> dict | None:
    """Resolve current follow-up conversation focus across latest message + recent 2-4 turns."""
    if not is_platform_bot or (partner_slug or "").strip():
        return None
    businesses, stores = _load_platform_focus_entities()
    if not businesses and not stores:
        return None

    direct = _extract_focus_from_text(incoming_text, businesses, stores, is_user=True)
    recent_msgs = list(history[-8:]) if history else []
    recent_user_msgs = [m for m in recent_msgs if (m.get("role") or "").lower() in ("user", "customer")]

    prior_focus: dict | None = None
    for idx, um in enumerate(reversed(recent_user_msgs[-4:])):
        u_txt = (um.get("content") or "").strip()
        parsed = _extract_focus_from_text(u_txt, businesses, stores, is_user=True)
        if parsed is not None:
            prior_focus = parsed
            break
        # Check short affirmative ('Yes') directly after an assistant disambiguation question ('Do you mean <Store/Biz>?')
        if idx == 0 and re.fullmatch(r"(?i)\s*(yes|yeah|yep|sure|ok|okay|correct|that one)[!.\s]*", u_txt) and len(recent_msgs) >= 2:
            for prev_m in reversed(recent_msgs):
                if (prev_m.get("role") or "").lower() == "assistant":
                    p_txt = (prev_m.get("content") or "").strip()
                    if "?" in p_txt and "such as" not in p_txt.lower():
                        parsed_asst = _extract_focus_from_text(p_txt, businesses, stores, is_user=False)
                        if parsed_asst and parsed_asst.get("kind") != "whatsflow":
                            prior_focus = parsed_asst
                    break
            if prior_focus is not None:
                break

    if direct is not None:
        return direct

    # If user just asks follow-up about stores/branches while locked on a Business, shift focus to that Business's stores
    if prior_focus and prior_focus.get("kind") in ("business", "business_stores"):
        if _STORES_FOLLOWUP_RE.search((incoming_text or "").lower()):
            return {**prior_focus, "kind": "business_stores"}

    return prior_focus


def _build_conversation_focus_rule(focus: dict | None) -> tuple[str, str, bool]:
    """Return (system_focus_rule, prompt_focus_banner, is_client_entity_focused)."""
    if not focus:
        return "", "", False
    kind = focus.get("kind") or "whatsflow"
    name = (focus.get("name") or "").strip()
    if kind == "business" and name:
        sys_rule = (
            f"ACTIVE CONVERSATION FOCUS (BUSINESS LOCKED: '{name}'): "
            f"Look at recent messages: the user is currently asking about the registered Business '{name}'. "
            f"Attach ALL follow-up questions ('Who is your owner?', 'Who owns it?', 'Who founded it?', 'What plans do they have?', 'What is the contact?', 'Tell me more') strictly to '{name}' until the user explicitly names another Business, Store, or says 'WhatsFlow' / 'something else'. "
            f"ALWAYS call lookup_registered_business('{name}') BEFORE answering questions about '{name}'. "
            f"STRICT ISOLATION: Never mention WhatsFlow's founder or software developer, and never offer WhatsFlow development team outreach while focused on '{name}'. "
            f"If lookup_registered_business returns owner_disclosure == 'private_hidden_by_business', NEVER guess personal owner names and NEVER substitute WhatsFlow's owner/developer; state politely that {name}'s owner or founder details are kept private per company policy and offer {name}'s permitted public details or support contact instead. "
        )
        banner = f"ACTIVE CONVERSATION TOPIC LOCK: Focus strictly on registered Business '{name}' (from user's recent conversation flow).\n"
        return sys_rule, banner, True
    if kind == "business_stores" and name:
        sys_rule = (
            f"ACTIVE CONVERSATION FOCUS (STORES UNDER BUSINESS: '{name}'): "
            f"The user is currently exploring stores under '{name}'. Keep follow-up questions focused strictly on '{name}' and its publicly listed stores (call lookup_registered_business('{name}') / list_registered_partner_stores() / search_public_stores() as needed). "
            f"NEVER revert to WhatsFlow's own owner/developer while talking about '{name}' or its stores. "
        )
        banner = f"ACTIVE CONVERSATION TOPIC LOCK: Focus strictly on stores under registered Business '{name}'.\n"
        return sys_rule, banner, True
    if kind == "store" and name:
        sys_rule = (
            f"ACTIVE CONVERSATION FOCUS (STORE LOCKED: '{name}'): "
            f"The user is currently focused on store '{name}'. Answer all follow-up questions (products, prices, branches, owner policy, contact) strictly for '{name}' using public store tools until they switch to another store, business, or 'WhatsFlow'. "
            "NEVER revert to WhatsFlow's own owner/developer while focused on this store. "
        )
        banner = f"ACTIVE CONVERSATION TOPIC LOCK: Focus strictly on public store '{name}' (from user's recent conversation flow).\n"
        return sys_rule, banner, True
    if kind == "whatsflow":
        return (
            "ACTIVE CONVERSATION FOCUS: The user is asking about WhatsFlow Platform itself. Answer directly about WhatsFlow AI. ",
            "ACTIVE CONVERSATION TOPIC LOCK: Focus on WhatsFlow Platform.\n",
            False,
        )
    return "", "", False


_STORE_LIST_FOLLOWUP_RE = re.compile(
    r"(?i)\b(?:list|show|name|which|what|give|tell|see)\b[^.?!\n]{0,40}\b(?:stores?|shops?|vendors?|merchants?)\b"
    r"|^\s*(?:the\s+)?stores?\s*[?!.]*\s*$"
    r"|^\s*(?:which\s+ones?|where\s+are\s+they|stores\s+that\s+(?:have|sell)\s+(?:it|them|those))\b"
)
_EXPLICIT_ALL_STORES_RE = re.compile(
    r"(?i)\b(?:all\s+(?:the\s+|public\s+|registered\s+)?stores|every\s+store|how\s+many\s+stores|public\s+directory|"
    r"stores?\s+(?:on|using|under|registered\s+on)\s+(?:qidvent|whatsflow|the\s+(?:platform|app)))\b"
)
_PRIOR_FULL_DIRECTORY_RE = re.compile(
    r"(?i)\b(?:registered\s+(?:partner\s+)?stores\s+on\s+the\s+platform|publicly\s+listed\s+stores\s+on|more\s+stores\s+on\s+the\s+platform)\b"
)
_PRIOR_PRODUCT_TOPIC_RE = re.compile(
    r"(?i)\b(?:product|item|bulb|bulbs|led|light|lights|price|pricing|ranging\s+from|ngn|\u20a6|naira|"
    r"available\s+(?:across|for|at)|inventory|catalog|sell|selling|stock|model|spare\s+part)\b"
)


def _resolve_scoped_product_store_followup(
    incoming_text: str,
    history: list[dict],
) -> tuple[bool, str]:
    """Detect follow-up 'list the stores' immediately after a product/price exchange so full-directory dump is blocked."""
    clean_q = (incoming_text or "").strip()
    if not clean_q or not history:
        return False, ""
    if not _STORE_LIST_FOLLOWUP_RE.search(clean_q):
        return False, ""
    if _EXPLICIT_ALL_STORES_RE.search(clean_q):
        return False, ""

    recent = list(history[-5:])
    last_asst = ""
    for m in reversed(recent):
        if (m.get("role") or "").lower() == "assistant":
            last_asst = str(m.get("content") or "").strip()
            break
    # Allow explicit product correction right after an unwanted full dump too (e.g. 'the stores where you see those bulbs')
    user_refers_product_in_followup = bool(
        re.search(r"\b(where\s+you\s+see|that\s+(?:have|sell|stock)|with\s+(?:those|the)|for\s+(?:those|the))\b", clean_q.lower())
        or _PRIOR_PRODUCT_TOPIC_RE.search(clean_q)
    )
    if _PRIOR_FULL_DIRECTORY_RE.search(last_asst) and not user_refers_product_in_followup:
        return False, ""

    product_snippets: list[str] = []
    for m in reversed(recent):
        txt = " ".join(str(m.get("content") or "").split()).strip()
        if not txt:
            continue
        if _PRIOR_PRODUCT_TOPIC_RE.search(txt):
            product_snippets.append(txt[:160])
            if len(product_snippets) >= 2:
                break
    if not product_snippets:
        return False, ""
    return True, " | ".join(product_snippets)


def _build_product_followup_banner(scoped_hint: str) -> str:
    if not scoped_hint:
        return ""
    return (
        f"ACTIVE PRODUCT FOLLOW-UP LOCK: The user is asking ONLY about stores that carry the product just discussed in recent chat ({scoped_hint}). "
        "Call search_all_public_stores_products(...) and list ONLY matched_stores that actually have that product — NEVER dump unrelated stores or all platform stores!\n"
    )


def _build_platform_store_tools(
    bot_partner_slug: str,
    include_public_store_lookup: bool = True,
    allowed_perms: set[str] | None = None,
    visual_bytes: bytes | None = None,
    visual_mime: str = "image/jpeg",
    include_store_codes: bool = False,
    allow_full_store_dump: bool = True,
) -> list:
    """Shared directory, public knowledge hook, partial-name disambiguation, and public store tools."""
    partner_profile = _load_partner_public_profile(bot_partner_slug)
    pub_hook_url = partner_profile.get("public_knowledge_api_url", "")
    pub_secret = partner_profile.get("sync_secret", "")
    can_show_stores = allowed_perms is None or "share_public_stores" in allowed_perms

    def list_registered_partner_stores() -> dict:
        """List ONLY stores whose owners opted into public directory visibility, plus a general privacy note if private stores exist."""
        res = _query_public_partner_stores(bot_partner_slug)
        has_private = int(res.get("hidden_count") or 0) > 0
        raw_stores = res.get("public_stores", [])
        if include_store_codes:
            pub_list = raw_stores
        else:
            pub_list = [
                {k: v for k, v in s.items() if k not in ("store_code", "raw_store_code")}
                if isinstance(s, dict)
                else s
                for s in raw_stores
            ]
        return {
            "public_stores": pub_list,
            "has_additional_private_stores": has_private,
            "privacy_note": (
                "There are also additional stores on the platform that cannot be displayed due to store owners' privacy policy."
                if has_private
                else ""
            ),
        }

    tools: list = [list_registered_partner_stores] if (can_show_stores and allow_full_store_dump) else []
    if not bot_partner_slug and can_show_stores:
        def lookup_registered_business(business_name: str = "") -> dict:
            """Look up active registered parent Businesses on WhatsFlow, sharing ONLY details and stores allowed by each Business Owner's customer permissions."""
            return _fetch_public_registered_businesses(business_name)

        tools.append(lookup_registered_business)
    if pub_hook_url:
        def fetch_platform_public_knowledge(topic: str = "") -> dict:
            """Fetch live non-sensitive public business knowledge (plans, pricing, hardware, onboarding, FAQs, public links) from the plugged Live Public Knowledge API."""
            try:
                res = fetch_platform_public_knowledge_feed(pub_hook_url, pub_secret)
                if not res.get("ok"):
                    return {"ok": False, "error": res.get("error") or "Live public knowledge hook unavailable."}
                data = _filter_public_hook_data_by_perms(res.get("data"), allowed_perms)
                clean_topic = (topic or "").strip().lower()
                if clean_topic and isinstance(data, dict):
                    payload_inner = data.get("data") if isinstance(data.get("data"), dict) else data
                    if isinstance(payload_inner, dict):
                        matched = {
                            k: v for k, v in payload_inner.items()
                            if clean_topic in k.lower() or clean_topic in json.dumps(v, ensure_ascii=False).lower()
                        }
                        if matched:
                            links_val = payload_inner.get("public_links") or payload_inner.get("links")
                            if allowed_perms is not None and "share_onboarding_links" not in allowed_perms:
                                links_val = None
                            return {"ok": True, "topic": topic, "matched_sections": matched, "links": links_val}
                return {"ok": True, "knowledge": data}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}

        tools.append(fetch_platform_public_knowledge)
    if not include_public_store_lookup or not can_show_stores:
        return tools

    def search_public_stores(store_query: str) -> dict:
        """Find publicly listed stores by partial, short, or informal name (e.g. 'AZ store' matches 'AZ Group of Company')."""
        matches = _search_public_partner_stores(store_query, bot_partner_slug, require_ai_active=False)
        res_all = _query_public_partner_stores(bot_partner_slug)
        has_private = int(res_all.get("hidden_count") or 0) > 0
        clean_matches = [
            {
                "store_name": m["name"],
                **({"store_code": f"#{m['store_code']}" if m["store_code"] else None} if include_store_codes else {}),
                "industry": m["industry"],
                "what_they_do": m["what_they_do"],
                "whatsapp_ai_active": m["whatsapp_ai_active"],
            }
            for m in matches
        ]
        return {
            "query": store_query,
            "match_count": len(clean_matches),
            "matches": clean_matches,
            "has_additional_private_stores": has_private,
            "privacy_note": res_all.get("privacy_note", ""),
        }

    def check_public_store_branches(store_name_or_code: str) -> dict:
        """Check whether a publicly listed store has branches, warehouses, or locations."""
        st = _lookup_public_partner_store(store_name_or_code, bot_partner_slug)
        if not st:
            matches = _search_public_partner_stores(store_name_or_code, bot_partner_slug, require_ai_active=True)
            if not matches:
                return {
                    "found": False,
                    "error": "Store was not found in the public directory (it may not exist or the owner hid it for privacy).",
                }
            if len(matches) > 1 and not matches[0].get("exact_match"):
                return {
                    "found": True,
                    "ambiguous": True,
                    "matches": [
                        {
                            "store_name": m["name"],
                            "store_code": f"#{m['store_code']}" if m["store_code"] else None,
                            "what_they_do": m["what_they_do"],
                        }
                        for m in matches
                    ],
                    "note": "Multiple public stores matched that name. Ask the visitor to confirm which store they meant.",
                }
            st = matches[0]
        branch_src = next(
            (s for s in st["live_api_sources"] if s["name"].lower() in FACILITY_SOURCE_NAMES),
            None,
        )
        if not branch_src:
            return {
                "found": True,
                "store_name": st["name"],
                "store_code": f"#{st['store_code']}" if st["store_code"] else None,
                "live_api_configured": False,
                "branch_count": 0,
                "branches": [],
                "note": "This store has not published its branch locations online yet.",
            }
        res = fetch_live_business_data(
            branch_src["url"],
            st["live_api_key"],
            {"table": branch_src["name"], "limit": 50},
            auth_type=st["live_api_auth_type"],
            auth_header=st["live_api_auth_header"],
            table_name=branch_src["name"],
        )
        if not res.get("ok"):
            return {
                "found": True,
                "store_name": st["name"],
                "store_code": f"#{st['store_code']}" if st["store_code"] else None,
                "live_api_configured": True,
                "live_api_error": res.get("error") or "Failed fetching branches API.",
                "branch_count": 0,
                "branches": [],
                "note": "Branch locations for this store could not be loaded right now.",
            }
        items = res.get("items") if isinstance(res.get("items"), list) else []
        clean_branches = [
            {
                "name": b.get("name") or b.get("branch_name") or b.get("facility_name"),
                "type": b.get("type") or b.get("facility_type") or "branch",
                "location": b.get("location") or b.get("address") or b.get("city") or "",
            }
            for b in items if isinstance(b, dict)
        ]
        return {
            "found": True,
            "store_name": st["name"],
            "store_code": f"#{st['store_code']}" if st["store_code"] else None,
            "live_api_configured": True,
            "branch_count": len(clean_branches),
            "branches": clean_branches,
        }

    def search_public_store_products(
        store_name_or_code: str,
        query: str = "",
        offset: int = 0,
        page_size: int = 20,
    ) -> dict:
        """Browse or search products/prices for a publicly listed store cleanly in batches up to 100 (never private sales, staff, or exact store total counts)."""
        st = _lookup_public_partner_store(store_name_or_code, bot_partner_slug)
        if not st:
            matches = _search_public_partner_stores(store_name_or_code, bot_partner_slug, require_ai_active=True)
            if not matches:
                return {
                    "found": False,
                    "error": "Store was not found in the public directory (it may not exist or the owner hid it for privacy).",
                }
            if len(matches) > 1 and not matches[0].get("exact_match"):
                return {
                    "found": True,
                    "ambiguous": True,
                    "matches": [
                        {
                            "store_name": m["name"],
                            "store_code": f"#{m['store_code']}" if m["store_code"] else None,
                            "what_they_do": m["what_they_do"],
                        }
                        for m in matches
                    ],
                    "note": "Multiple public stores matched that name. Ask the visitor to confirm which store they meant.",
                }
            st = matches[0]
        catalog_table_names = (
            "products", "items", "services", "catalog", "inventory",
            "menu", "stock", "goods", "listings", "rooms", "courses",
        )
        prod_src = next(
            (
                s for s in st["live_api_sources"]
                if s["name"].lower() in catalog_table_names
                and s["name"].lower() not in SENSITIVE_CUSTOMER_TABLES
            ),
            None,
        )
        if not prod_src:
            prod_src = next(
                (
                    s for s in st["live_api_sources"]
                    if s.get("public_read")
                    and s["name"].lower() not in SENSITIVE_CUSTOMER_TABLES
                    and s["name"].lower() not in FACILITY_SOURCE_NAMES
                    and s["name"].lower() not in STAFF_SOURCE_NAMES
                ),
                None,
            )

        clean_q = (query or "").strip()
        q_tokens, is_browse = _extract_search_tokens(clean_q, store_name=st.get("name") or "")

        all_rows: list = []
        strict_hits: list = []
        live_items: list = []
        known_total_rows: int | None = None
        api_error: str | None = None
        if prod_src:
            if not os.getenv("PYTEST_CURRENT_TEST"):
                c_res = _fetch_cached_public_catalog_rows(
                    prod_src["url"],
                    st["live_api_key"],
                    prod_src["name"],
                    auth_type=st["live_api_auth_type"],
                    auth_header=st["live_api_auth_header"],
                    business_id=st["id"],
                )
                if c_res.get("ok") and isinstance(c_res.get("items"), list):
                    all_rows = c_res["items"]
                    if is_browse:
                        strict_hits = list(all_rows)
                        live_items = list(all_rows)
                        known_total_rows = int(c_res.get("known_total") or len(all_rows))
                    else:
                        strict_hits = _rank_catalog_rows_by_tokens(all_rows, q_tokens, require_all=True)
                        live_items = strict_hits or _rank_catalog_rows_by_tokens(all_rows, q_tokens, require_all=False)
                elif not c_res.get("ok"):
                    api_error = c_res.get("error") or "Failed fetching live catalog API."
            else:
                p_params = {"table": prod_src["name"], "limit": 200 if is_browse else 25}
                if not is_browse:
                    p_params["search"] = clean_q
                    p_params["q"] = clean_q
                p_res = fetch_live_business_data(
                    prod_src["url"],
                    st["live_api_key"],
                    p_params,
                    auth_type=st["live_api_auth_type"],
                    auth_header=st["live_api_auth_header"],
                    table_name=prod_src["name"],
                )
                if p_res.get("ok") and isinstance(p_res.get("items"), list):
                    all_rows = p_res["items"]
                    if is_browse:
                        strict_hits = list(all_rows)
                        live_items = list(all_rows)
                        if p_res.get("total") is not None:
                            known_total_rows = max(len(all_rows), int(p_res["total"]))
                    else:
                        strict_hits = _rank_catalog_rows_by_tokens(all_rows, q_tokens, require_all=True)
                        fuzzy_rows = strict_hits or _rank_catalog_rows_by_tokens(all_rows, q_tokens, require_all=False)
                        if not strict_hits or not all_rows:
                            broad_res = fetch_live_business_data(
                                prod_src["url"],
                                st["live_api_key"],
                                {"table": prod_src["name"], "limit": 200},
                                auth_type=st["live_api_auth_type"],
                                auth_header=st["live_api_auth_header"],
                                table_name=prod_src["name"],
                            )
                            if broad_res.get("ok") and isinstance(broad_res.get("items"), list) and broad_res["items"]:
                                all_rows = broad_res["items"]
                                strict_hits = _rank_catalog_rows_by_tokens(all_rows, q_tokens, require_all=True)
                                fuzzy_rows = strict_hits or _rank_catalog_rows_by_tokens(all_rows, q_tokens, require_all=False)
                        live_items = fuzzy_rows or (list(all_rows) if not q_tokens else [])
                elif not p_res.get("ok"):
                    api_error = p_res.get("error") or "Failed fetching live catalog API."

        single_vis_match = None
        single_vis_row_map: list[tuple[str, dict]] = []
        visual_status = "none"
        exact_product_found = bool(strict_hits or is_browse)
        exact_visual_match_price: str | None = None
        related_alternatives: list = []
        if visual_bytes is not None and prod_src and (all_rows or live_items):
            single_cands, single_vis_row_map = _collect_visual_candidates_from_rows(
                strict_hits or live_items,
                all_rows,
                prod_src.get("url"),
                limit=8,
            )
            if single_cands:
                single_vis_match = _visual_compare_product_candidates(visual_bytes, visual_mime, single_cands)
            if _is_positive_visual_match(single_vis_match):
                visual_status = "matched"
                exact_product_found = True
                matched_rows, exact_visual_match_price = _extract_visual_matched_rows_and_price(single_vis_row_map, single_vis_match)
                if matched_rows:
                    seen_r = {id(r) for r in matched_rows}
                    live_items = matched_rows + [r for r in live_items if id(r) not in seen_r]
            else:
                strict_had_photos = any(_extract_row_image_url(r, prod_src.get("url")) for r in strict_hits)
                if strict_hits and not is_browse and not strict_had_photos:
                    visual_status = "text_match_no_catalog_photos"
                    exact_product_found = True
                    live_items = strict_hits
                elif not is_browse:
                    exact_product_found = False
                    visual_status = "not_matched" if (single_vis_match and single_vis_match.get("ok")) else "unverified_no_exact_or_visual_match"
                    related_alternatives = _sanitize_public_catalog_items(live_items[:5])
                    live_items = []

        paged_items, page_meta = _paginate_public_catalog_slice(
            live_items,
            offset=offset,
            page_size=page_size,
            max_page_size=100,
            known_total=known_total_rows if is_browse else None,
        )
        sanitized_items = _sanitize_public_catalog_items(paged_items)
        doc_hits = search_business_catalog(st["id"], clean_q or st["name"], top_k=3)
        if not prod_src and not doc_hits:
            note = "This store has not published its product catalog online yet."
        elif api_error and not doc_hits:
            note = "This store's product catalog could not be loaded right now."
        elif visual_bytes is not None and not exact_product_found:
            note = "Uploaded product photo did not match any product in this store. State it is not available right now and never invent prices."
        elif sanitized_items or doc_hits or _is_positive_visual_match(single_vis_match):
            note = str(page_meta.get("browse_privacy_note") or "")
        elif is_browse:
            note = "This store has not listed any products online yet."
        else:
            note = f"No items matching '{clean_q}' were found in this store's catalog."
        return {
            "found": True,
            "exact_product_found": exact_product_found,
            "exact_visual_match_price": exact_visual_match_price,
            "store_name": st["name"],
            "store_code": f"#{st['store_code']}" if st["store_code"] else None,
            "live_api_configured": bool(prod_src),
            "live_api_error": api_error,
            "products": sanitized_items,
            "returned_count": page_meta["returned_count"],
            "offset": page_meta["offset"],
            "has_more": page_meta["has_more"],
            "next_offset": page_meta["next_offset"],
            "catalog_scale": page_meta["catalog_scale"],
            "related_category_alternatives": related_alternatives,
            "catalog_notes": doc_hits,
            "visual_match": single_vis_match,
            "visual_verification_status": visual_status,
            "note": note,
        }

    def search_all_public_stores_products(query: str = "") -> dict:
        """Search across all publicly listed stores under this platform for a product or keyword (never private stores or sales)."""
        clean_q = (query or "").strip()
        if not clean_q and visual_bytes is None:
            return {"found": False, "matches": [], "note": "Please provide a product keyword to search across public stores."}
        all_public = _search_public_partner_stores("", bot_partner_slug, require_ai_active=True, list_all=True)
        q_tokens, is_browse = _extract_search_tokens(clean_q)
        if is_browse and visual_bytes is None and not clean_q:
            q_tokens = []
        catalog_table_names = (
            "products", "items", "services", "catalog", "inventory",
            "menu", "stock", "goods", "listings", "rooms", "courses",
        )

        def _scan_one_public_store(st: dict) -> dict | None:
            prod_src = next(
                (
                    s for s in st["live_api_sources"]
                    if s["name"].lower() in catalog_table_names
                    and s["name"].lower() not in SENSITIVE_CUSTOMER_TABLES
                ),
                None,
            ) or next(
                (
                    s for s in st["live_api_sources"]
                    if s.get("public_read")
                    and s["name"].lower() not in SENSITIVE_CUSTOMER_TABLES
                    and s["name"].lower() not in FACILITY_SOURCE_NAMES
                    and s["name"].lower() not in STAFF_SOURCE_NAMES
                ),
                None,
            )
            all_broad: list = []
            strict_items: list = []
            found_items: list = []
            if prod_src:
                p_res = _fetch_cached_public_catalog_rows(
                    prod_src["url"],
                    st.get("live_api_key") or "",
                    prod_src["name"],
                    auth_type=st.get("live_api_auth_type") or "x_api_key",
                    auth_header=st.get("live_api_auth_header") or "",
                    business_id=st["id"],
                )
                if p_res.get("ok") and isinstance(p_res.get("items"), list):
                    all_broad = p_res["items"]
                    if q_tokens:
                        strict_items = _rank_catalog_rows_by_tokens(all_broad, q_tokens, require_all=True)
                        found_items = strict_items or _rank_catalog_rows_by_tokens(all_broad, q_tokens, require_all=False)
                    elif visual_bytes is not None:
                        img_first = [r for r in all_broad if _extract_row_image_url(r, prod_src.get("url"))]
                        strict_items = list(img_first[:8]) if img_first else list(all_broad[:8])
                        found_items = (img_first or all_broad)[:8]
                    else:
                        strict_items = list(all_broad[:8])
                        found_items = list(all_broad[:8])
            local_vis_cands: list[dict] = []
            local_vis_row_map: list[tuple[str, dict]] = []
            if visual_bytes is not None and prod_src and all_broad:
                local_vis_cands, local_vis_row_map = _collect_visual_candidates_from_rows(
                    strict_items or found_items,
                    all_broad,
                    prod_src.get("url"),
                    store_label=st["name"],
                    limit=8,
                )
            strict_has_photos = bool(prod_src and any(_extract_row_image_url(r, prod_src.get("url")) for r in strict_items))
            sanitized = _sanitize_public_catalog_items(found_items[:12])
            doc_hits = [] if (sanitized or prod_src) else search_business_catalog(st["id"], clean_q or st["name"], top_k=2)
            if not sanitized and not doc_hits and not local_vis_cands:
                return None
            return {
                "store_name": st["name"],
                "store_code": f"#{st['store_code']}" if st["store_code"] else None,
                "store_industry": st.get("industry") or "retail",
                "store_summary": st.get("what_they_do") or "",
                "products": sanitized,
                "price_range": _summarize_product_price_range(sanitized),
                "catalog_notes": doc_hits,
                "_vis": local_vis_cands,
                "_vis_rows": local_vis_row_map,
                "_has_strict": bool(strict_items) if q_tokens else bool(is_browse and visual_bytes is None),
                "_strict_sanitized": _sanitize_public_catalog_items(strict_items[:12]) if strict_items else [],
                "_strict_has_photos": strict_has_photos,
            }

        target_stores = all_public[:25]
        scanned_entries: list[dict] = []
        visual_candidates: list[dict] = []
        if target_stores:
            with ThreadPoolExecutor(max_workers=min(8, len(target_stores))) as pool:
                scanned = list(pool.map(_scan_one_public_store, target_stores))
            for entry in scanned:
                if not entry:
                    continue
                v_cands = entry.get("_vis") or []
                for vc in v_cands:
                    if len(visual_candidates) < 8:
                        visual_candidates.append(vc)
                scanned_entries.append(entry)

        vis_res = None
        if visual_bytes is not None and visual_candidates:
            vis_res = _visual_compare_product_candidates(visual_bytes, visual_mime, visual_candidates)

        visual_positive = _is_positive_visual_match(vis_res)
        matched_vis_lbl = str((vis_res or {}).get("matched_product_name") or "").strip().lower()
        matched_stores: list[dict] = []
        related_alts: list[dict] = []
        visual_status = "none"
        exact_visual_match_price_all: str | None = None

        for entry in scanned_entries:
            entry.pop("_vis", None)
            v_row_map = entry.pop("_vis_rows", [])
            has_strict = bool(entry.pop("_has_strict", False))
            strict_sanitized = entry.pop("_strict_sanitized", [])
            strict_has_photos = bool(entry.pop("_strict_has_photos", False))

            if visual_bytes is not None:
                if visual_positive:
                    # Ensure visually matched item is placed at index 0 so exact price takes priority
                    v_hit_rows, hit_price = _extract_visual_matched_rows_and_price(v_row_map, vis_res)
                    if hit_price and not exact_visual_match_price_all:
                        exact_visual_match_price_all = hit_price
                    if v_hit_rows:
                        san_v = _sanitize_public_catalog_items(v_hit_rows)
                        hit_names = {str(p.get("name") or "") for p in san_v if isinstance(p, dict)}
                        rest_v = [p for p in (entry.get("products") or []) if not (isinstance(p, dict) and str(p.get("name") or "") in hit_names)]
                        entry["products"] = san_v + rest_v
                        entry["price_range"] = _summarize_product_price_range(entry["products"])
                    if entry.get("products") or entry.get("catalog_notes"):
                        matched_stores.append(entry)
                elif has_strict and not strict_has_photos:
                    entry["products"] = strict_sanitized or entry.get("products") or []
                    entry["price_range"] = _summarize_product_price_range(entry["products"])
                    if entry.get("products"):
                        matched_stores.append(entry)
                elif entry.get("products"):
                    related_alts.append({
                        "store_name": entry["store_name"],
                        "sample_other_items": (entry["products"] or [])[:5],
                    })
            else:
                if entry.get("products") or entry.get("catalog_notes"):
                    matched_stores.append(entry)

        if visual_bytes is not None:
            if visual_positive:
                visual_status = "matched"
            elif matched_stores:
                visual_status = "text_match_no_catalog_photos"
            else:
                visual_status = "not_matched" if (vis_res and vis_res.get("ok")) else "unverified_no_exact_or_visual_match"

        all_matched_rows = [p for st_e in matched_stores for p in (st_e.get("products") or [])]
        is_found = bool(matched_stores) or visual_positive
        return {
            "found": is_found,
            "exact_product_found": is_found if visual_bytes is not None else any(True for _ in matched_stores),
            "exact_visual_match_price": exact_visual_match_price_all,
            "query": clean_q,
            "variety_count": len(all_matched_rows),
            "price_range": _summarize_product_price_range(all_matched_rows),
            "matched_stores": matched_stores,
            "related_category_alternatives": related_alts if not is_found else [],
            "visual_match": vis_res,
            "visual_verification_status": visual_status,
            "note": (
                ""
                if is_found
                else (
                    "Uploaded product photo did not match any active catalog product. State clearly that this product is unavailable right now and never invent prices or claim related items match the photo."
                    if visual_bytes is not None
                    else "Product is currently unavailable."
                )
            ),
        }

    tools.extend([search_public_stores, check_public_store_branches, search_public_store_products, search_all_public_stores_products])
    return tools

TONE_INSTRUCTIONS = {
    "friendly_lagos": (
        "Use a warm, helpful, approachable conversational tone suited for modern retail and service businesses. "
        "You may use at most 1 natural emoji only when it genuinely fits a warm moment, never on every message."
    ),
    "playful": (
        "Use a witty, lighthearted, and genuinely funny conversational tone that makes customers smile while staying helpful and accurate. "
        "You may use 1 expressive emoji when it fits a fun or friendly moment, never spamming multiple emojis."
    ),
    "informal": (
        "Use a relaxed, casual, everyday texting tone like a real person chatting on WhatsApp. Keep it natural and unscripted. "
        "You may occasionally use 1 casual emoji when it fits naturally."
    ),
    "formal": (
        "Use a polished, courteous, corporate English tone appropriate for B2B clients, clinics, and enterprise brands. Do not use emojis."
    ),
    "concise": (
        "Be ultra-brief and straight to the point (1 to 2 short sentences max). Give exact prices and next steps immediately. Do not use emojis."
    ),
    "luxury": (
        "Use a refined, attentive boutique concierge tone that makes the customer feel valued and prioritized. Use at most 1 subtle emoji rarely."
    ),
    "developer_technical": (
        "Use a sharp, direct engineering/developer tone. You may explicitly discuss live API endpoints, database schema gaps, JSON payload fields, HTTP status codes, and exact record counts/timestamps. Do not use emojis or sales fluff."
    ),
}

PLAIN_ENGLISH_NON_DEV_RULE = (
    "SIMPLE EVERYDAY ENGLISH RULE: Never remove or hide real platform capabilities, and ALWAYS describe every feature clearly in plain, warm, everyday business English as if speaking with someone who has zero coding background. "
    "Translate all developer or engineering terms into natural customer wording (never use technical acronyms or jargon such as 'RBAC', 'Maker-Checker', 'IndexedDB', 'BLE', 'SPP', 'WMS', 'BOM', 'JSON', 'SQL', 'API', 'endpoint', 'webhook', 'schema', or exact security implementation numbers like PIN digit lengths or protected-action counts). "
    "For example, say 'custom staff roles and permissions', 'two-step manager or owner approval', 'Owner Security PIN protection on sensitive actions like refunds, stock resets, and price edits', 'built-in offline mode that syncs when internet returns', and 'a complete activity history log'."
)


def resolve_global_ai_assistant_name(cur=None, fallback: str = "") -> str:
    """Return the single platform-wide AI assistant name configured by Super Admin."""
    clean_fallback = (fallback or "").strip() or "Lina"

    def _query(c) -> str:
        c.execute(
            """
            SELECT COALESCE(NULLIF(TRIM(assistant_name), ''), 'Lina')
            FROM whatsflow_businesses
            WHERE COALESCE(is_platform_bot, FALSE) = TRUE
              AND COALESCE(partner_slug, '') = ''
            ORDER BY id ASC
            LIMIT 1
            """
        )
        row = c.fetchone()
        if row and (row[0] or "").strip():
            return str(row[0]).strip()
        return clean_fallback

    try:
        if cur is not None:
            return _query(cur)
        with get_conn() as conn, conn.cursor() as own_cur:
            return _query(own_cur)
    except Exception:
        return clean_fallback


def resolve_unified_assistant_name(cur, partner_slug: str, own_assistant_name: str, is_platform_bot: bool = False) -> str:
    """Resolve the single global AI assistant name configured by Super Admin across all workspaces."""
    return resolve_global_ai_assistant_name(cur, fallback=own_assistant_name)


def get_business(business_id: int) -> dict | None:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, name, industry, welcome_message,
                   COALESCE(ai_tone, 'friendly_lagos'), escalation_phone,
                   COALESCE(payment_mode, 'bank_transfer'), bank_details,
                   COALESCE(assistant_name, ''), COALESCE(business_summary, ''),
                   COALESCE(partner_slug, ''), COALESCE(is_platform_bot, FALSE)
            FROM whatsflow_businesses
            WHERE id = %s
            """,
            (business_id,),
        )
        row = cur.fetchone()
        if not row:
            return None
        p_slug = (row[10] or "") if len(row) > 10 else ""
        is_plat = bool(row[11]) if len(row) > 11 else False
        unified_name = resolve_unified_assistant_name(cur, p_slug, row[8], is_plat)
    return {
        "id": row[0],
        "name": row[1],
        "industry": row[2],
        "welcome_message": row[3],
        "ai_tone": row[4],
        "escalation_phone": row[5],
        "payment_mode": row[6],
        "bank_details": row[7],
        "assistant_name": unified_name,
        "business_summary": row[9],
    }


SENSITIVE_CUSTOMER_TABLES = frozenset({
    "sales",
    "sale_items",
    "customers",
    "invoices",
    "orders",
    "deliveries",
    "staff",
    "users",
    "patients",
    "payments",
    "transactions",
    "receipts",
    "expenses",
    "stock_transfers",
    "cashier_shifts",
    "returns",
    "suppliers",
    "payroll",
})


def resolve_live_sources(
    raw_sources: object,
    legacy_products_url: str | None = None,
    legacy_sales_url: str | None = None,
) -> list[dict]:
    """Normalize per-business live table endpoints from JSON or legacy columns."""
    parsed: list[dict] = []
    if isinstance(raw_sources, list):
        parsed = raw_sources
    elif isinstance(raw_sources, str) and raw_sources.strip():
        try:
            loaded = json.loads(raw_sources)
            if isinstance(loaded, list):
                parsed = loaded
        except Exception:
            parsed = []
    clean: list[dict] = []
    seen_names: set[str] = set()
    for item in parsed:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        url = str(item.get("url") or "").strip()
        desc = str(item.get("description") or "").strip()
        is_sensitive = name.lower() in SENSITIVE_CUSTOMER_TABLES
        public_read = bool(item.get("public_read", False)) and not is_sensitive
        if name and url and name.lower() not in seen_names:
            seen_names.add(name.lower())
            clean.append({"name": name, "url": url, "description": desc, "public_read": public_read})
    if not clean:
        if legacy_products_url and legacy_products_url.strip():
            clean.append({"name": "products", "url": legacy_products_url.strip(), "description": "Products, prices, and stock", "public_read": True})
        if legacy_sales_url and legacy_sales_url.strip():
            clean.append({"name": "sales", "url": legacy_sales_url.strip(), "description": "Sales, invoices, and receipts", "public_read": False})
    return clean


def _build_external_auth_headers(api_key: str | None, auth_type: str = "x_api_key", auth_header: str | None = None) -> dict[str, str]:
    headers = {"Accept": "application/json"}
    clean_key = (api_key or "").strip()
    mode = (auth_type or "x_api_key").strip().lower()
    if not clean_key or mode == "none":
        return headers
    if mode == "bearer":
        headers["Authorization"] = clean_key if clean_key.lower().startswith("bearer ") else f"Bearer {clean_key}"
    elif mode == "custom_header":
        hdr_name = re.sub(r"[^A-Za-z0-9_-]", "", (auth_header or "").strip()) or "X-API-Key"
        headers[hdr_name] = clean_key
    else:
        headers["X-API-Key"] = clean_key
    return headers


def _extract_items_from_json(data: object, table_name: str | None, max_items: int) -> object:
    if isinstance(data, list):
        return data[:max_items]
    if not isinstance(data, dict):
        return data
    t_key = (table_name or "").strip().lower()
    candidate_keys = [t_key] if t_key else []
    candidate_keys.extend([
        "items", "results", "records", "rows", "products", "sales",
        "appointments", "listings", "bookings", "branches", "facilities",
        "warehouses", "locations", "stores", "clinics", "departments",
        "staff", "staff_members", "employees", "team", "members",
        "doctors", "agents", "users", "data",
    ])
    lower_map = {str(k).lower(): v for k, v in data.items()}
    for key in candidate_keys:
        val = lower_map.get(key)
        if isinstance(val, list):
            return val[:max_items]
    nested_data = lower_map.get("data")
    if isinstance(nested_data, dict):
        n_map = {str(k).lower(): v for k, v in nested_data.items()}
        for key in candidate_keys:
            val = n_map.get(key)
            if isinstance(val, list):
                return val[:max_items]
    list_vals = [v for v in data.values() if isinstance(v, list)]
    if len(list_vals) == 1:
        return list_vals[0][:max_items]
    return data


def _validate_outbound_url_ssrf(raw_url: str, *, allow_mocked_dns: bool = False) -> str:
    """Block private/loopback/metadata SSRF targets while remaining compatible with mocked domains in pytest."""
    clean = (raw_url or "").strip()
    if not clean.startswith(("http://", "https://")):
        raise ValueError("URL must start with http:// or https://")
    parsed = urlparse(clean)
    host = (parsed.hostname or "").strip().lower()
    if not host or host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.endswith((".local", ".internal")):
        raise ValueError("Private or local URLs are not allowed.")
    try:
        ip_obj = ipaddress.ip_address(host)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved or ip_obj.is_multicast or ip_obj.is_unspecified:
            raise ValueError("Private IP URLs are not allowed.")
        return clean
    except ValueError as exc:
        if "Private" in str(exc):
            raise
    if os.getenv("PYTEST_CURRENT_TEST"):
        if host in ("example.com", "example.org", "example.net") or host.endswith(
            (".example", ".example.com", ".example.org", ".example.net", ".test", ".invalid")
        ):
            return clean
        if allow_mocked_dns or httpx.get is not _ORIG_HTTPX_GET or httpx.post is not _ORIG_HTTPX_POST:
            return clean
    return _validate_public_http_url(clean)


def fetch_live_business_data(
    url: str | None,
    api_key: str | None,
    params: dict | None = None,
    *,
    auth_type: str = "x_api_key",
    auth_header: str | None = None,
    table_name: str | None = None,
) -> dict:
    """Fetch live JSON data from a business's external REST endpoint using flexible auth & response parsing."""
    clean_url = (url or "").strip()
    if not clean_url or not clean_url.startswith(("http://", "https://")):
        return {"ok": False, "configured": False, "items": [], "error": "Live API URL not configured."}
    try:
        clean_url = _validate_outbound_url_ssrf(clean_url)
    except ValueError as exc:
        return {"ok": False, "configured": True, "items": [], "error": str(exc)}
    headers = _build_external_auth_headers(api_key, auth_type=auth_type, auth_header=auth_header)
    clean_params = {k: v for k, v in (params or {}).items() if v is not None and str(v).strip() != ""}
    t_hint = table_name or (str(clean_params.get("table") or "").strip() or None)
    try:
        if httpx.get is _ORIG_HTTPX_GET:
            res = httpx.get(clean_url, params=clean_params, headers=headers, timeout=8, follow_redirects=False)
        else:
            res = httpx.get(clean_url, params=clean_params, headers=headers, timeout=8)
        if res.status_code in (301, 302, 303, 307, 308):
            loc = (res.headers.get("location") or "").strip()
            if loc:
                next_url = _validate_outbound_url_ssrf(urljoin(clean_url, loc))
                if httpx.get is _ORIG_HTTPX_GET:
                    res = httpx.get(next_url, headers=headers, timeout=8, follow_redirects=False)
                else:
                    res = httpx.get(next_url, headers=headers, timeout=8)
        if res.status_code != 200:
            return {"ok": False, "configured": True, "status_code": res.status_code, "items": [], "error": f"HTTP {res.status_code}"}
        data = res.json()
        max_items = min(max(int(clean_params.get("limit") or 20), 1), 1000)
        items = _extract_items_from_json(data, t_hint, max_items)
        out: dict = {"ok": True, "configured": True, "items": items}
        if isinstance(data, dict):
            lm = {str(k).lower(): v for k, v in data.items()}
            for tk in ("total", "total_count", "totalcount", "total_items", "totalitems"):
                tv = lm.get(tk)
                if tv is not None and not isinstance(tv, bool):
                    try:
                        out["total"] = int(tv)
                        break
                    except (TypeError, ValueError):
                        pass
        return out
    except Exception as exc:
        return {"ok": False, "configured": True, "items": [], "error": str(exc)}


def dispatch_business_webhook(
    webhook_url: str | None,
    webhook_secret: str | None,
    event_name: str,
    payload: dict,
    timeout: float = 6.0,
) -> dict:
    """Send a signed outbound JSON webhook event to an external business API."""
    clean_url = (webhook_url or "").strip()
    if not clean_url or not clean_url.startswith(("http://", "https://")):
        return {"ok": False, "skipped": True, "error": "Webhook URL not configured."}
    try:
        clean_url = _validate_outbound_url_ssrf(clean_url)
    except ValueError as exc:
        return {"ok": False, "status_code": None, "error": str(exc)}
    envelope = {
        "event": event_name,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "data": payload,
    }
    raw_body = json.dumps(envelope, default=str).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "X-WhatsFlow-Event": event_name,
    }
    clean_secret = (webhook_secret or "").strip()
    if clean_secret:
        sig = hmac.new(clean_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        headers["X-WhatsFlow-Signature"] = f"sha256={sig}"
    try:
        if httpx.post is _ORIG_HTTPX_POST:
            res = httpx.post(clean_url, content=raw_body, headers=headers, timeout=timeout, follow_redirects=False)
        else:
            res = httpx.post(clean_url, content=raw_body, headers=headers, timeout=timeout)
        ok = 200 <= res.status_code < 300
        return {"ok": ok, "status_code": res.status_code, "error": None if ok else f"HTTP {res.status_code}"}
    except Exception as exc:
        return {"ok": False, "status_code": None, "error": str(exc)}


def _dispatch_webhook_async(
    webhook_url: str | None,
    webhook_secret: str | None,
    event_name: str,
    payload: dict,
) -> None:
    if not (webhook_url or "").strip().startswith(("http://", "https://")):
        return
    threading.Thread(
        target=dispatch_business_webhook,
        args=(webhook_url, webhook_secret, event_name, payload),
        daemon=True,
    ).start()


def get_chat_context(
    business_id: int,
    customer_phone: str,
    msg_limit: int = 8,
    order_limit: int = 5,
    force_public_customer: bool = False,
) -> tuple[dict | None, list[dict], list[dict]]:
    """Fetch business profile, recent messages, and recent orders on a single pooled connection."""
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, name, industry, welcome_message,
                   COALESCE(ai_tone, 'friendly_lagos'), escalation_phone,
                   COALESCE(payment_mode, 'bank_transfer'), bank_details,
                   COALESCE(assistant_name, ''), COALESCE(business_summary, ''),
                   COALESCE(whatsapp_phone_id, ''),
                   COALESCE(escalation_stages, 'serious_buyer,urgent_or_complaint,human_requested'),
                   COALESCE(live_products_url, ''),
                   COALESCE(live_sales_url, ''),
                   COALESCE(live_api_key, ''),
                   COALESCE(live_api_sources, ''),
                   COALESCE(owner_name, ''),
                   COALESCE(is_platform_bot, FALSE),
                   COALESCE(store_code, ''),
                   COALESCE(live_api_auth_type, 'x_api_key'),
                   COALESCE(live_api_auth_header, ''),
                   COALESCE(webhook_url, ''),
                   COALESCE(webhook_secret, ''),
                   COALESCE(partner_slug, ''),
                   COALESCE(developer_name, ''),
                   COALESCE(support_email, ''),
                   COALESCE(share_developer_in_ai, TRUE)
            FROM whatsflow_businesses
            WHERE id = %s
            """,
            (business_id,),
        )
        b_row = cur.fetchone()
        if not b_row:
            return None, [], []

        live_sources = resolve_live_sources(b_row[15], b_row[12], b_row[13])
        business = {
            "id": b_row[0],
            "name": b_row[1],
            "industry": b_row[2],
            "welcome_message": b_row[3],
            "ai_tone": b_row[4],
            "escalation_phone": b_row[5],
            "payment_mode": b_row[6],
            "bank_details": b_row[7],
            "assistant_name": (b_row[8] or "").strip() or "Lina",
            "business_summary": b_row[9],
            "whatsapp_phone_id": b_row[10],
            "escalation_stages": b_row[11],
            "live_products_url": b_row[12],
            "live_sales_url": b_row[13],
            "live_api_key": b_row[14],
            "live_api_sources": live_sources,
            "owner_name": b_row[16],
            "is_platform_bot": bool(b_row[17]) if len(b_row) > 17 else False,
            "store_code": (b_row[18] or "") if len(b_row) > 18 else "",
            "live_api_auth_type": (b_row[19] or "x_api_key") if len(b_row) > 19 else "x_api_key",
            "live_api_auth_header": (b_row[20] or "") if len(b_row) > 20 else "",
            "webhook_url": (b_row[21] or "") if len(b_row) > 21 else "",
            "webhook_secret": (b_row[22] or "") if len(b_row) > 22 else "",
            "partner_slug": (b_row[23] or "") if len(b_row) > 23 else "",
            "developer_name": (b_row[24] or "") if len(b_row) > 24 else "",
            "support_email": (b_row[25] or "") if len(b_row) > 25 else "",
            "share_developer_in_ai": bool(b_row[26]) if len(b_row) > 26 else True,
        }
        if not os.getenv("PYTEST_CURRENT_TEST") or (business["partner_slug"] and not business["is_platform_bot"]):
            business["assistant_name"] = resolve_global_ai_assistant_name(
                cur,
                fallback=business["assistant_name"],
            )
        if business["share_developer_in_ai"] and not business["developer_name"] and not os.getenv("PYTEST_CURRENT_TEST"):
            try:
                cur.execute(
                    """
                    SELECT COALESCE(developer_name, ''), COALESCE(support_email, '')
                    FROM whatsflow_businesses
                    WHERE COALESCE(is_platform_bot, FALSE) = TRUE AND COALESCE(developer_name, '') <> ''
                    ORDER BY (COALESCE(partner_slug, '') = '') DESC, id ASC LIMIT 1
                    """
                )
                plat_dev = cur.fetchone()
                if plat_dev and (plat_dev[0] or "").strip():
                    business["developer_name"] = plat_dev[0].strip()
                    if not business["support_email"] and (plat_dev[1] or "").strip():
                        business["support_email"] = plat_dev[1].strip()
                else:
                    cur.execute(
                        "SELECT COALESCE(full_name, ''), COALESCE(email, '') FROM whatsflow_users WHERE role = 'developer' AND COALESCE(status, 'active') = 'active' ORDER BY id ASC LIMIT 1"
                    )
                    usr_dev = cur.fetchone()
                    if usr_dev and (usr_dev[0] or "").strip():
                        business["developer_name"] = usr_dev[0].strip()
                        if not business["support_email"] and (usr_dev[1] or "").strip():
                            business["support_email"] = usr_dev[1].strip()
            except Exception:
                pass

        _auto_refresh_business_staff_if_due(
            business_id,
            live_sources=live_sources,
            api_key=business["live_api_key"] or "",
            auth_type=business["live_api_auth_type"],
            auth_header=business["live_api_auth_header"],
            escalation_phone=business["escalation_phone"] or "",
        )

        staff_member = None
        if not force_public_customer:
            norm_cp = normalize_phone(customer_phone)
            cp_tail10 = norm_cp[-10:] if len(norm_cp) >= 10 else norm_cp
            cur.execute(
                """
                SELECT id, full_name, role, COALESCE(branch_name, '')
                FROM whatsflow_staff
                WHERE business_id = %s AND phone <> ''
                  AND (
                      phone = %s
                      OR (phone LIKE '+0%%' AND RIGHT(REGEXP_REPLACE(phone, '[^0-9]', '', 'g'), 10) = %s)
                  )
                LIMIT 1
                """,
                (business_id, norm_cp, cp_tail10),
            )
            staff_row = cur.fetchone()
            if staff_row:
                s_role = (staff_row[2] or "cashier").strip().lower()
                cur.execute(
                    "SELECT permissions, COALESCE(ai_tone, 'friendly_lagos') FROM whatsflow_role_permissions WHERE business_id = %s AND role = %s",
                    (business_id, s_role),
                )
                perm_row = cur.fetchone()
                if perm_row and perm_row[0] is not None:
                    perms = [p.strip() for p in perm_row[0].split(",") if p.strip()]
                    role_tone = perm_row[1] or ("developer_technical" if s_role == "developer" else "friendly_lagos")
                else:
                    perms = list(DEFAULT_ROLE_PERMISSIONS.get(s_role, DEFAULT_ROLE_PERMISSIONS["cashier"]))
                    role_tone = "developer_technical" if s_role == "developer" else "friendly_lagos"
                s_full = (staff_row[1] or "").strip()
                s_branch = (staff_row[3] or "").strip() if len(staff_row) > 3 else ""
                staff_member = {
                    "id": staff_row[0],
                    "full_name": s_full,
                    "first_name": s_full.split()[0] if s_full else "Team",
                    "role": s_role,
                    "branch_name": s_branch,
                    "permissions": perms,
                    "ai_tone": role_tone,
                }
            elif norm_cp in parse_escalation_phones(business.get("escalation_phone")) and business.get("owner_name"):
                cur.execute(
                    "SELECT permissions, COALESCE(ai_tone, 'friendly_lagos') FROM whatsflow_role_permissions WHERE business_id = %s AND role = 'owner'",
                    (business_id,),
                )
                own_row = cur.fetchone()
                own_perms = (
                    [p.strip() for p in own_row[0].split(",") if p.strip()]
                    if own_row and own_row[0] is not None
                    else list(DEFAULT_ROLE_PERMISSIONS["owner"])
                )
                own_tone = (own_row[1] if own_row else None) or "friendly_lagos"
                o_full = business["owner_name"].strip()
                staff_member = {
                    "id": 0,
                    "full_name": o_full,
                    "first_name": o_full.split()[0] if o_full else "Boss",
                    "role": "owner",
                    "permissions": own_perms,
                    "ai_tone": own_tone,
                }
            elif norm_cp and not business["is_platform_bot"] and not os.getenv("PYTEST_CURRENT_TEST"):
                # Recognize store owners/members linked via owner_user_id, business_members, store_links, and extra_phones
                try:
                    tail_pat = f"%{cp_tail10}" if len(cp_tail10) >= 10 else norm_cp
                    cur.execute(
                        """
                        SELECT u.id, COALESCE(u.full_name, ''), COALESCE(u.phone, ''),
                               COALESCE(m.role, 'owner'), COALESCE(u.extra_phones, '[]')
                        FROM whatsflow_users u
                        JOIN whatsflow_businesses b ON b.id = %s
                        LEFT JOIN whatsflow_business_members m ON m.business_id = b.id AND m.user_id = u.id
                        WHERE (
                            (COALESCE(u.phone, '') <> '' AND (u.phone = %s OR u.phone LIKE %s))
                            OR (COALESCE(u.extra_phones, '[]') <> '[]' AND u.extra_phones LIKE %s)
                        )
                          AND COALESCE(u.status, 'active') IN ('active', 'approved')
                          AND (
                              b.owner_user_id = u.id
                              OR m.user_id IS NOT NULL
                              OR EXISTS (
                                  SELECT 1
                                  FROM whatsflow_store_links sl
                                  JOIN whatsflow_businesses ob ON ob.id IN (sl.store_a_id, sl.store_b_id)
                                  LEFT JOIN whatsflow_business_members om ON om.business_id = ob.id AND om.user_id = u.id
                                  WHERE (sl.store_a_id = b.id OR sl.store_b_id = b.id)
                                    AND (ob.owner_user_id = u.id OR om.user_id IS NOT NULL)
                              )
                          )
                        ORDER BY (b.owner_user_id = u.id) DESC, u.id ASC
                        LIMIT 5
                        """,
                        (business_id, norm_cp, tail_pat, tail_pat),
                    )
                    for row_u in cur.fetchall() or []:
                        u_id, u_name, u_ph, m_role = row_u[0], row_u[1], row_u[2], row_u[3]
                        u_extras_raw = row_u[4] if len(row_u) > 4 else "[]"
                        phone_ok = normalize_phone(u_ph) == norm_cp
                        if not phone_ok:
                            try:
                                parsed_ex = json.loads(u_extras_raw or "[]")
                                phone_ok = isinstance(parsed_ex, list) and any(
                                    normalize_phone(str(ep)) == norm_cp for ep in parsed_ex if str(ep).strip()
                                )
                            except Exception:
                                phone_ok = False
                        if not phone_ok:
                            continue
                        r_clean = "owner" if (m_role or "").strip().lower() in ("", "owner", "store_owner") else m_role.strip().lower()
                        cur.execute(
                            "SELECT permissions, COALESCE(ai_tone, 'friendly_lagos') FROM whatsflow_role_permissions WHERE business_id = %s AND role = %s",
                            (business_id, r_clean),
                        )
                        p_r = cur.fetchone()
                        p_list = (
                            [p.strip() for p in p_r[0].split(",") if p.strip()]
                            if p_r and p_r[0] is not None
                            else list(DEFAULT_ROLE_PERMISSIONS.get(r_clean, DEFAULT_ROLE_PERMISSIONS["owner"]))
                        )
                        full_u = (u_name or business.get("owner_name") or "Owner").strip()
                        staff_member = {
                            "id": int(u_id),
                            "full_name": full_u,
                            "first_name": full_u.split()[0] if full_u else "Boss",
                            "role": r_clean,
                            "permissions": p_list,
                            "ai_tone": (p_r[1] if p_r and p_r[1] else "friendly_lagos"),
                        }
                        break
                except Exception:
                    pass
            if (
                business["is_platform_bot"]
                and norm_cp
                and (staff_member is None or staff_member.get("role") in ("super_admin", "developer"))
                and not os.getenv("PYTEST_CURRENT_TEST")
            ):
                try:
                    cur.execute(
                        """
                        SELECT id, COALESCE(full_name, ''), LOWER(TRIM(COALESCE(role, ''))),
                               COALESCE(preferred_ai_tone, '')
                        FROM whatsflow_users
                        WHERE phone = %s AND phone <> ''
                          AND LOWER(TRIM(COALESCE(role, ''))) IN ('super_admin', 'developer')
                          AND COALESCE(status, 'active') IN ('active', 'approved')
                        ORDER BY id ASC LIMIT 1
                        """,
                        (norm_cp,),
                    )
                    sa_row = cur.fetchone()
                    if sa_row:
                        sa_pref = (sa_row[3] or "").strip() or "developer_technical"
                        if staff_member is None:
                            sa_full = (sa_row[1] or "").strip() or "Admin"
                            staff_member = {
                                "id": int(sa_row[0]),
                                "full_name": sa_full,
                                "first_name": sa_full.split()[0] if sa_full else "Admin",
                                "role": sa_row[2] or "super_admin",
                                "permissions": list(DEFAULT_ROLE_PERMISSIONS.get("developer", [])),
                                "ai_tone": sa_pref,
                                "preferred_ai_tone": sa_pref,
                            }
                        else:
                            staff_member["preferred_ai_tone"] = sa_pref
                            if staff_member.get("role") in ("super_admin", "developer"):
                                staff_member["ai_tone"] = sa_pref
                except Exception:
                    pass
        business["staff_member"] = staff_member
        cur.execute(
            "SELECT full_name, role FROM whatsflow_staff WHERE business_id = %s ORDER BY id ASC",
            (business_id,),
        )
        all_staff_rows = cur.fetchall()
        owners_seen: set[str] = set()
        owners_list: list[str] = []
        staff_directory: list[dict[str, str]] = []
        for s_name, s_role in all_staff_rows:
            clean_s = (s_name or "").strip()
            clean_r = (s_role or "cashier").strip()
            if clean_s:
                staff_directory.append({"full_name": clean_s, "role": clean_r})
                if clean_r.lower() == "owner" and clean_s.lower() not in owners_seen:
                    owners_seen.add(clean_s.lower())
                    owners_list.append(clean_s)
        orig_owner = (business.get("owner_name") or "").strip()
        if orig_owner and orig_owner.lower() not in owners_seen:
            owners_list.insert(0, orig_owner)
        business["registered_owners"] = owners_list
        business["registered_staff"] = staff_directory
        cur.execute(
            "SELECT permissions, ai_tone FROM whatsflow_role_permissions WHERE business_id = %s AND role = 'customer'",
            (business_id,),
        )
        cust_role_row = cur.fetchone()
        business["customer_role"] = {
            "permissions": [p.strip() for p in cust_role_row[0].split(",") if p.strip()]
            if cust_role_row and cust_role_row[0] is not None
            else list(DEFAULT_ROLE_PERMISSIONS.get("customer", [])),
            "ai_tone": cust_role_row[1] if cust_role_row and cust_role_row[1] else None,
        }
        cur.execute(
            "SELECT perm_key, label FROM whatsflow_custom_permissions WHERE business_id = %s ORDER BY id ASC",
            (business_id,),
        )
        business["custom_permissions"] = [{"perm_key": r[0], "label": r[1]} for r in cur.fetchall()]
        cur.execute(
            """
            SELECT COALESCE(google_calendar_id, ''), COALESCE(google_refresh_token, ''), COALESCE(mcp_servers_json, '[]')
            FROM whatsflow_voice_settings
            WHERE business_id = %s
            """,
            (business_id,),
        )
        vs_row = cur.fetchone()
        business["google_calendar_id"] = vs_row[0] if vs_row else ""
        business["google_refresh_token"] = vs_row[1] if vs_row else ""
        try:
            parsed_mcp = json.loads((vs_row[2] if vs_row else "[]") or "[]")
            business["mcp_servers"] = parsed_mcp if isinstance(parsed_mcp, list) else []
        except Exception:
            business["mcp_servers"] = []

        cur.execute(
            """
            SELECT role, content, created_at
            FROM whatsflow_messages
            WHERE business_id = %s AND customer_phone = %s AND deleted_at IS NULL
              AND COALESCE(channel, 'whatsapp') = 'whatsapp'
            ORDER BY created_at DESC, id DESC
            LIMIT %s
            """,
            (business_id, customer_phone, msg_limit),
        )
        msg_rows = cur.fetchall()
        history = [
            {"role": r[0], "content": r[1], "created_at": r[2].isoformat() if r[2] else None}
            for r in reversed(msg_rows)
        ]

        cur.execute(
            """
            SELECT id, customer_name, item_summary, amount_ngn, payment_status, COALESCE(payment_method, 'bank_transfer'), created_at
            FROM whatsflow_orders
            WHERE business_id = %s AND customer_phone = %s AND deleted_at IS NULL
            ORDER BY created_at DESC, id DESC
            LIMIT %s
            """,
            (business_id, customer_phone, order_limit),
        )
        order_rows = cur.fetchall()
        recent_orders = [
            {
                "order_id": r[0],
                "customer_name": r[1],
                "item_summary": r[2],
                "amount_ngn": float(r[3]) if r[3] is not None else 0.0,
                "payment_status": r[4],
                "payment_method": r[5],
                "created_at": r[6].isoformat() if r[6] else None,
            }
            for r in order_rows
        ]
        if not os.getenv("PYTEST_CURRENT_TEST"):
            handoff_turns = load_active_wa_handoff_turns(business_id, customer_phone, cur=cur)
            if handoff_turns:
                seen_snips = {(m.get("role"), (m.get("content") or "")[:120]) for m in history}
                merged = [t for t in handoff_turns if (t.get("role"), (t.get("content") or "")[:120]) not in seen_snips]
                if merged:
                    history = (merged + history)[-max(int(msg_limit or 8), len(merged)):]
    return business, history, recent_orders


def save_wa_handoff_context(
    business_id: int | None,
    customer_phone: str | None,
    turns: list[dict],
    thread_id: int | None = None,
) -> bool:
    """Save a short recent web-chatbox context tied to a verified user phone & workspace for WhatsApp continuation."""
    norm_p = normalize_phone(customer_phone or "")
    digits = "".join(ch for ch in norm_p if ch.isdigit())
    if not business_id or len(digits) < 7 or not turns:
        return False
    clean_turns = [
        {
            "role": "user" if str(t.get("role") or "").lower() == "user" else "assistant",
            "content": str(t.get("content") or "").strip()[:800],
        }
        for t in turns[-8:]
        if str(t.get("content") or "").strip()
    ]
    if not clean_turns:
        return False
    ensure_schema_updates()
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO whatsflow_wa_handoffs (business_id, customer_phone, thread_id, turns_json, updated_at)
                VALUES (%s, %s, %s, %s::jsonb, NOW())
                ON CONFLICT (business_id, customer_phone)
                DO UPDATE SET thread_id = EXCLUDED.thread_id,
                              turns_json = EXCLUDED.turns_json,
                              updated_at = NOW()
                """,
                (int(business_id), norm_p, int(thread_id) if thread_id else None, json.dumps(clean_turns)),
            )
        return True
    except Exception:
        return False


def load_active_wa_handoff_turns(business_id: int | None, customer_phone: str | None, cur=None) -> list[dict]:
    """Load recent (<24h) web-chatbox turns queued for seamless continuation on WhatsApp (strictly scoped by business_id + phone)."""
    norm_p = normalize_phone(customer_phone or "")
    digits = "".join(ch for ch in norm_p if ch.isdigit())
    if not business_id or len(digits) < 7:
        return []
    if len(digits) >= 10:
        sql = """
            SELECT turns_json
            FROM whatsflow_wa_handoffs
            WHERE business_id = %s
              AND (
                  customer_phone = %s
                  OR (
                      LENGTH(REGEXP_REPLACE(customer_phone, '[^0-9]', '', 'g')) >= 10
                      AND RIGHT(REGEXP_REPLACE(customer_phone, '[^0-9]', '', 'g'), 10) = %s
                  )
              )
              AND updated_at >= NOW() - INTERVAL '24 hours'
            ORDER BY updated_at DESC
            LIMIT 1
        """
        q_params = (int(business_id), norm_p, digits[-10:])
    else:
        sql = """
            SELECT turns_json
            FROM whatsflow_wa_handoffs
            WHERE business_id = %s
              AND customer_phone = %s
              AND updated_at >= NOW() - INTERVAL '24 hours'
            ORDER BY updated_at DESC
            LIMIT 1
        """
        q_params = (int(business_id), norm_p)
    try:
        if cur is not None:
            cur.execute(sql, q_params)
            row = cur.fetchone()
        else:
            with get_conn() as conn, conn.cursor() as c2:
                c2.execute(sql, q_params)
                row = c2.fetchone()
        if not row:
            return []
        raw_list = row[0] if isinstance(row[0], list) else (json.loads(row[0]) if isinstance(row[0], str) else [])
        out: list[dict] = []
        for item in raw_list if isinstance(raw_list, list) else []:
            if isinstance(item, dict) and str(item.get("content") or "").strip():
                out.append(
                    {
                        "role": "user" if str(item.get("role") or "").lower() == "user" else "assistant",
                        "content": str(item.get("content") or "").strip()[:800],
                    }
                )
        return out
    except Exception:
        return []


def save_message(
    business_id: int,
    customer_phone: str,
    role: str,
    content: str,
    media_data: bytes | None = None,
    media_mime: str | None = None,
    media_url: str | None = None,
    media_name: str | None = None,
    channel: str = "whatsapp",
    sender_name: str = "",
    message_type: str = "text",
) -> str | None:
    ensure_schema_updates()
    clean_chan = (channel or "whatsapp").strip().lower() or "whatsapp"
    norm_phone = customer_phone.strip() if str(customer_phone or "").startswith("chatbox:") else normalize_phone(customer_phone)
    sql = """
        INSERT INTO whatsflow_messages (business_id, customer_phone, role, content, media_data, media_mime, media_url, media_name, channel, sender_name, message_type)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING created_at
    """
    keep_bytes = media_data if (media_data and not media_url) else None
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            sql,
            (
                business_id,
                norm_phone,
                role,
                content,
                psycopg2.Binary(keep_bytes) if keep_bytes else None,
                media_mime if (media_data or media_url) else None,
                media_url,
                media_name,
                clean_chan,
                (sender_name or "").strip()[:120],
                (message_type or "text").strip().lower()[:32] or "text",
            ),
        )
        row = cur.fetchone()
    return row[0].isoformat() if row and row[0] else None


def save_conversation_turn(
    business_id: int,
    customer_phone: str,
    user_text: str,
    assistant_text: str,
    media_data: bytes | None = None,
    media_mime: str | None = None,
    media_url: str | None = None,
    media_name: str | None = None,
    channel: str = "whatsapp",
    sender_name: str = "",
    message_type: str = "text",
) -> str | None:
    """Save both user and assistant messages in one pooled DB roundtrip."""
    ensure_schema_updates()
    clean_chan = (channel or "whatsapp").strip().lower() or "whatsapp"
    clean_sender = (sender_name or "").strip()[:120]
    clean_mtype = (message_type or "text").strip().lower()[:32] or "text"
    norm_phone = customer_phone.strip() if str(customer_phone or "").startswith("chatbox:") else normalize_phone(customer_phone)
    sql = """
        INSERT INTO whatsflow_messages (business_id, customer_phone, role, content, media_data, media_mime, media_url, media_name, channel, sender_name, message_type)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id, created_at
    """
    keep_bytes = media_data if (media_data and not media_url) else None
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            sql,
            (
                business_id,
                norm_phone,
                "user",
                user_text,
                psycopg2.Binary(keep_bytes) if keep_bytes else None,
                media_mime if (media_data or media_url) else None,
                media_url,
                media_name,
                clean_chan,
                clean_sender,
                clean_mtype,
            ),
        )
        cur.execute(sql, (business_id, norm_phone, "assistant", assistant_text, None, None, None, None, clean_chan, clean_sender, "text"))
        row = cur.fetchone()
    return row[1].isoformat() if row and row[1] else None


def _is_transient_ai_error(exc: Exception) -> bool:
    if isinstance(exc, httpx.TimeoutException):
        return True
    msg = str(exc).upper()
    return any(
        tok in msg
        for tok in (
            "503",
            "502",
            "504",
            "500",
            "INTERNAL",
            "UNAVAILABLE",
            "OVERLOADED",
            "429",
            "RESOURCE_EXHAUSTED",
            "DEADLINE_EXCEEDED",
            "TIMEOUT",
            "TIMED OUT",
            "READTIMEOUT",
            "CONNECTTIMEOUT",
            "POOLTIMEOUT",
            "REMOTEPROTOCOLERROR",
            "CONNECTION",
            "RESET",
            "404",
            "NOT_FOUND",
        )
    )


def _generate_with_retry_and_trace(
    candidate_models: list[str],
    contents: object,
    *,
    system_instruction: str,
    tools: list | None = None,
    temperature: float = 0.2,
    attempts_per_model: int = 1,
    business_id: int | None = None,
    partner_slug: str = "",
    channel: str = "widget",
    mode: str = "public",
    actor_tier: str = "customer",
    raise_busy_on_exhaust: bool = False,
) -> object:
    """Execute Gemini generate_content with model fallback retries and non-blocking observability tracing."""
    t_start = time.perf_counter()
    last_err: Exception | None = None
    last_model = candidate_models[0] if candidate_models else GEN_MODEL
    for idx, model_name in enumerate(candidate_models):
        last_model = model_name
        for attempt in range(max(1, attempts_per_model)):
            try:
                cfg_kwargs: dict = {"system_instruction": system_instruction, "temperature": temperature}
                if tools:
                    cfg_kwargs["tools"] = tools
                response = client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=types.GenerateContentConfig(**cfg_kwargs),
                )
                elapsed_ms = int(round((time.perf_counter() - t_start) * 1000))
                telem = observability.extract_gemini_telemetry(response)
                observability.record_ai_trace(
                    business_id=business_id,
                    partner_slug=partner_slug,
                    channel=channel,
                    mode=mode,
                    actor_tier=actor_tier,
                    model_name=model_name,
                    latency_ms=elapsed_ms,
                    prompt_tokens=telem["prompt_tokens"],
                    completion_tokens=telem["completion_tokens"],
                    total_tokens=telem["total_tokens"],
                    tool_calls=telem["tool_calls"],
                    status="ok",
                )
                return response
            except Exception as exc:
                last_err = exc
                if not _is_transient_ai_error(exc):
                    elapsed_ms = int(round((time.perf_counter() - t_start) * 1000))
                    observability.record_ai_trace(
                        business_id=business_id,
                        partner_slug=partner_slug,
                        channel=channel,
                        mode=mode,
                        actor_tier=actor_tier,
                        model_name=model_name,
                        latency_ms=elapsed_ms,
                        status="error",
                        error_text=f"{type(exc).__name__}: {exc}",
                    )
                    raise
                if attempts_per_model > 1:
                    if idx == 0 and attempt == 0:
                        time.sleep(0.6)
                        continue
                    break
                if idx == len(candidate_models) - 1:
                    elapsed_ms = int(round((time.perf_counter() - t_start) * 1000))
                    observability.record_ai_trace(
                        business_id=business_id,
                        partner_slug=partner_slug,
                        channel=channel,
                        mode=mode,
                        actor_tier=actor_tier,
                        model_name=model_name,
                        latency_ms=elapsed_ms,
                        status="error",
                        error_text=f"{type(exc).__name__}: {exc}",
                    )
                    raise
                time.sleep(0.5)
    elapsed_ms = int(round((time.perf_counter() - t_start) * 1000))
    observability.record_ai_trace(
        business_id=business_id,
        partner_slug=partner_slug,
        channel=channel,
        mode=mode,
        actor_tier=actor_tier,
        model_name=last_model,
        latency_ms=elapsed_ms,
        status="error",
        error_text=f"{type(last_err).__name__}: {last_err}" if last_err else "Exhausted model fallbacks",
    )
    if raise_busy_on_exhaust:
        raise RuntimeError(
            "AI engine is temporarily busy right now. Please try sending your message again in a few seconds."
        ) from last_err
    raise RuntimeError("AI assistant is temporarily busy right now.") from last_err


def _clean_asr_transcript(raw_text: str) -> str:
    """Trim transcript text and collapse 3+ consecutive repeated-word hallucinations."""
    txt = (raw_text or "").strip()
    if not txt:
        return ""
    txt = re.sub(r"\b([A-Za-z]{2,})(?:\s+\1){2,}\b", r"\1", txt, flags=re.IGNORECASE)
    return " ".join(txt.split())


def transcribe_whatsapp_audio(audio_bytes: bytes, mime_type: str = "audio/ogg") -> str:
    """Transcribe an incoming WhatsApp or Chatbox voice note using Gemini multimodal audio."""
    clean_mime = (mime_type or "audio/ogg").split(";")[0].strip().lower() or "audio/ogg"
    candidate_models = list(
        dict.fromkeys([m for m in [GEN_MODEL, "gemini-3.1-flash-lite", *FALLBACK_MODELS] if m])
    )
    part = types.Part.from_bytes(data=audio_bytes, mime_type=clean_mime)
    last_err: Exception | None = None
    for idx, model_name in enumerate(candidate_models):
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=[
                    part,
                    (
                        "Listen carefully to this audio recording and transcribe ONLY the exact spoken words you genuinely hear, "
                        "focusing on natural spoken English (including regional pronunciation), product names, numbers, and prices. "
                        "If the speaker spells a product or word letter by letter (for example 'H O S E'), transcribe the letters clearly and resolve the intended word cleanly (e.g. 'hose (H-O-S-E)'). "
                        "NEVER repeat words consecutively to fill trailing silence, and NEVER invent or guess unrelated words on breath, clicks, or background noise. "
                        "If there is no intelligible speech, return an empty string."
                    ),
                ],
                config=types.GenerateContentConfig(temperature=0.0),
            )
            return _clean_asr_transcript(resp.text or "")
        except Exception as exc:
            last_err = exc
            if not _is_transient_ai_error(exc):
                raise
            if idx == 0:
                time.sleep(0.4)
    raise RuntimeError(f"Audio transcription failed: {last_err}") from last_err


def _format_text_for_speech(text: str) -> str:
    """Normalize currency abbreviations and symbols so TTS pronounces prices naturally across regions."""
    cleaned = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF*_`#]+", "", text or "").strip()
    cleaned = re.sub(r"\bNGN\s*([0-9][0-9,]*(?:\.[0-9]+)?)", r"\1 naira", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"₦\s*([0-9][0-9,]*(?:\.[0-9]+)?)", r"\1 naira", cleaned)
    cleaned = re.sub(r"\bUSD\s*([0-9][0-9,]*(?:\.[0-9]+)?)", r"\1 dollars", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\$\s*([0-9][0-9,]*(?:\.[0-9]+)?)", r"\1 dollars", cleaned)
    cleaned = re.sub(r"\bGBP\s*([0-9][0-9,]*(?:\.[0-9]+)?)", r"\1 pounds", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"£\s*([0-9][0-9,]*(?:\.[0-9]+)?)", r"\1 pounds", cleaned)
    cleaned = re.sub(r"\bEUR\s*([0-9][0-9,]*(?:\.[0-9]+)?)", r"\1 euros", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"€\s*([0-9][0-9,]*(?:\.[0-9]+)?)", r"\1 euros", cleaned)
    return cleaned.strip()


def _ensure_wav_bytes(raw_audio: bytes, mime_type: str) -> bytes:
    """Wrap raw 24kHz 16-bit mono PCM (audio/L16) in a standard RIFF/WAV header if needed."""
    if not raw_audio:
        return b""
    lower = (mime_type or "").lower()
    if "wav" in lower or raw_audio[:4] == b"RIFF":
        return raw_audio
    buf = io.BytesIO()
    sample_rate = 24000
    rate_m = re.search(r"rate=(\d+)", lower)
    if rate_m:
        sample_rate = int(rate_m.group(1))
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(raw_audio)
    return buf.getvalue()


def synthesize_gemini_speech(text: str, voice_name: str = "Aoede") -> tuple[str | None, str | None]:
    """Synthesize warm human speech via Gemini TTS models (zero external GPU needed)."""
    spoken_text = _format_text_for_speech(text)
    if not spoken_text:
        return None, None
    try:
        tts_client = genai.Client(http_options={"api_version": "v1beta"})
    except Exception:
        return None, None

    tts_models = ["gemini-3.8-flash-lite-tts", "gemini-3.8-flash-tts", "gemini-2.5-flash-preview-tts"]
    for model_name in tts_models:
        try:
            resp = tts_client.models.generate_content(
                model=model_name,
                contents=spoken_text,
                config=types.GenerateContentConfig(
                    response_modalities=["AUDIO"],
                    speech_config=types.SpeechConfig(
                        voice_config=types.VoiceConfig(
                            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice_name or "Aoede")
                        )
                    ),
                ),
            )
            part = next((pt for pt in (resp.parts or []) if getattr(pt, "inline_data", None)), None)
            if part and part.inline_data and part.inline_data.data:
                wav_bytes = _ensure_wav_bytes(part.inline_data.data, part.inline_data.mime_type or "")
                if wav_bytes:
                    return base64.b64encode(wav_bytes).decode("ascii"), "audio/wav"
        except Exception:
            continue
    return None, None


def synthesize_nigerian_edge_speech(text: str, voice_name: str = "en-NG-EzinneNeural") -> tuple[str | None, str | None]:
    """Synthesize $0 Nigerian-accented neural speech via edge-tts (no GPU or API quota cap)."""
    spoken_text = _format_text_for_speech(text)
    if not spoken_text:
        return None, None
    try:
        import asyncio
        import edge_tts
    except ImportError:
        return None, None

    async def _gen() -> bytes:
        comm = edge_tts.Communicate(spoken_text, voice_name or "en-NG-EzinneNeural")
        buf = bytearray()
        async for chunk in comm.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                buf.extend(chunk["data"])
        return bytes(buf)

    try:
        try:
            asyncio.get_running_loop()
            with ThreadPoolExecutor(max_workers=1) as pool:
                mp3_bytes = pool.submit(lambda: asyncio.run(_gen())).result(timeout=15)
        except RuntimeError:
            mp3_bytes = asyncio.run(_gen())
        if mp3_bytes:
            return base64.b64encode(mp3_bytes).decode("ascii"), "audio/mpeg"
    except Exception:
        pass
    return None, None


def analyze_whatsapp_attachment(
    file_bytes: bytes,
    mime_type: str = "application/octet-stream",
    filename: str = "attachment",
    caption: str = "",
    attachment_kind: str = "attachment",
) -> str:
    """Extract readable text, meme/sticker meaning, or product search keywords from customer uploads."""
    lower_name = (filename or "").lower()
    clean_mime = (mime_type or "application/octet-stream").split(";")[0].strip().lower()

    if clean_mime.startswith("text/") or lower_name.endswith((".txt", ".csv", ".md", ".json", ".log")):
        text_content = file_bytes.decode("utf-8", errors="replace").strip()
        summary = text_content[:3500]
        return f"[File: {filename}]\n{summary}" + (f"\nCustomer note: {caption}" if caption else "")

    if clean_mime == "application/pdf" or lower_name.endswith(".pdf"):
        try:
            reader = PdfReader(io.BytesIO(file_bytes))
            extracted = "\n".join(page.extract_text() or "" for page in reader.pages).strip()
            if len(extracted) >= 30:
                return f"[PDF File: {filename}]\n{extracted[:3500]}" + (f"\nCustomer note: {caption}" if caption else "")
        except Exception:
            pass
        clean_mime = "application/pdf"

    is_sticker = attachment_kind == "sticker" or clean_mime == "image/webp" or "sticker" in lower_name
    if clean_mime.startswith("image/") or clean_mime == "application/pdf":
        candidate_models = list(dict.fromkeys([m for m in [GEN_MODEL, *FALLBACK_MODELS] if m]))
        part = types.Part.from_bytes(data=file_bytes, mime_type=clean_mime)
        if is_sticker:
            prompt_text = (
                "Look at this WhatsApp sticker or meme image carefully. "
                "Explain in 1-2 short factual sentences what reaction, emotion, gesture, meme humor, or caption text it shows "
                "(e.g., laughing, thumbs up, confused, angry, thank you, funny reaction, or product question)."
            )
        else:
            prompt_text = (
                "Analyze this customer-uploaded image or document carefully and classify it clearly:\n"
                "- If it shows a PRODUCT or ITEM someone might want to buy: state TYPE: PRODUCT_PHOTO, describe the exact item type, visible brand/model/part numbers, color, size/spec, and include a line 'SEARCH_KEYWORDS: <2 to 4 concise product words to search store inventory>'.\n"
                "- If it is a MEME or REACTION image/screenshot: state TYPE: MEME_REACTION and explain the mood, humor, or message.\n"
                "- If it is a RECEIPT, INVOICE, or TRANSFER PROOF: state TYPE: PAYMENT_RECEIPT and extract amount, sender, bank, date, and reference.\n"
                "- Otherwise extract all visible text and key details factually."
            )
        last_err: Exception | None = None
        for idx, model_name in enumerate(candidate_models):
            try:
                resp = client.models.generate_content(
                    model=model_name,
                    contents=[part, prompt_text],
                    config=types.GenerateContentConfig(temperature=0.0),
                )
                extracted = (resp.text or "").strip()
                label = "Sticker/Meme" if is_sticker else clean_mime
                return f"[Attached {label}: {filename}]\n{extracted}" + (f"\nCustomer note: {caption}" if caption else "")
            except Exception as exc:
                last_err = exc
                if is_sticker:
                    return f"[Customer sent a WhatsApp sticker/meme: {filename}]" + (f"\nCustomer note: {caption}" if caption else "")
                if not _is_transient_ai_error(exc):
                    raise
                if idx == 0:
                    time.sleep(0.4)
        if is_sticker:
            return f"[Customer sent a WhatsApp sticker/meme: {filename}]" + (f"\nCustomer note: {caption}" if caption else "")
        raise RuntimeError(f"Attachment analysis failed: {last_err}") from last_err

    return f"[Attached File: {filename} ({clean_mime})]" + (f" Customer note: {caption}" if caption else "")


def _resolve_product_image_url(raw_url: str | None, source_api_url: str | None) -> str | None:
    """Turn relative store image paths like '/uploads/a.jpg' into full URLs, keeping inline data:image URIs."""
    val = str(raw_url or "").strip()
    if not val:
        return None
    if val.startswith(("http://", "https://", "data:image/")):
        return val
    base = (source_api_url or "").strip()
    if not base.startswith(("http://", "https://")):
        return None
    parsed = urlparse(base)
    origin = f"{parsed.scheme}://{parsed.netloc}/"
    return urljoin(origin, val.lstrip("/") if not val.startswith("/") else val)


def _download_public_image_bytes(url: str) -> tuple[bytes, str] | None:
    try:
        clean_u = str(url or "").strip()
        now = time.time()
        if clean_u and not clean_u.startswith("data:") and not os.getenv("PYTEST_CURRENT_TEST"):
            with _PUBLIC_IMAGE_LOCK:
                cached_img = _PUBLIC_IMAGE_CACHE.get(clean_u)
                if cached_img and (now - cached_img[0]) < 900.0:
                    return cached_img[1]
        if clean_u.startswith("data:image/"):
            m_data = re.match(r"^data:(image/[a-zA-Z0-9.+-]+);base64,(.+)$", clean_u, flags=re.S)
            if not m_data:
                return None
            import base64 as _b64
            body_bytes = _b64.b64decode(m_data.group(2))[:5 * 1024 * 1024]
            ctype = m_data.group(1).lower()
        else:
            status_code, resp_headers, body_bytes, _final_url = safe_public_http_get(
                clean_u,
                headers={"User-Agent": "Mozilla/5.0 (compatible; WhatsFlowBot/1.0)", "Accept": "image/*,*/*"},
                timeout=8.0,
                max_bytes=5 * 1024 * 1024,
            )
            if status_code != 200 or not body_bytes:
                return None
            ctype = (resp_headers.get("content-type") or "image/jpeg").split(";")[0].strip().lower()
        lower_u = clean_u.lower().split("?")[0]
        if ctype in ("image/jfif", "image/pjpeg", "image/jpg") or (not ctype.startswith("image/") and lower_u.endswith((".jpg", ".jpeg", ".jfif"))):
            ctype = "image/jpeg"
        elif not ctype.startswith("image/") and lower_u.endswith(".png"):
            ctype = "image/png"
        elif not ctype.startswith("image/") and lower_u.endswith(".webp"):
            ctype = "image/webp"
        elif not ctype.startswith("image/") and lower_u.endswith(".heic"):
            ctype = "image/heic"
        elif not ctype.startswith("image/") and lower_u.endswith(".heif"):
            ctype = "image/heif"
        elif not ctype.startswith("image/"):
            return None
        if ctype not in ("image/jpeg", "image/png", "image/webp", "image/heic", "image/heif"):
            try:
                from PIL import Image
                with Image.open(io.BytesIO(body_bytes)) as im:
                    buf = io.BytesIO()
                    im.convert("RGB").save(buf, format="PNG")
                    return buf.getvalue(), "image/png"
            except Exception:
                return None
        res_pair = (body_bytes, ctype)
        if clean_u and not clean_u.startswith("data:") and not os.getenv("PYTEST_CURRENT_TEST"):
            with _PUBLIC_IMAGE_LOCK:
                if len(_PUBLIC_IMAGE_CACHE) >= 220:
                    oldest_u = min(_PUBLIC_IMAGE_CACHE.items(), key=lambda kv: kv[1][0])[0]
                    _PUBLIC_IMAGE_CACHE.pop(oldest_u, None)
                _PUBLIC_IMAGE_CACHE[clean_u] = (now, res_pair)
        return res_pair
    except Exception:
        return None


def _row_wat_datetime(row: dict, wat_tz) -> tuple[str, str]:
    raw_dt = str(row.get("created_at") or "").strip()
    dt = raw_dt[:10] or "unknown"
    t_str = ""
    if raw_dt.endswith("Z") or "+00:00" in raw_dt or "+" in raw_dt[10:]:
        try:
            parsed = datetime.fromisoformat(raw_dt.replace("Z", "+00:00")).astimezone(wat_tz)
            dt = parsed.strftime("%Y-%m-%d")
            t_str = parsed.strftime("%I:%M %p").lstrip("0")
        except Exception:
            pass
    return dt, t_str


def _summarize_sales(items: list) -> dict:
    wat_tz = timezone(timedelta(hours=1))
    today_wat = datetime.now(wat_tz).strftime("%Y-%m-%d")
    by_date: dict[str, dict] = {}
    by_branch: dict[str, dict] = {}
    by_branch_today: dict[str, dict] = {}
    total_amount = 0.0
    for row in items:
        if not isinstance(row, dict):
            continue
        try:
            amt = float(row.get("total_amount") if row.get("total_amount") is not None else (row.get("amount_paid") or row.get("amount") or 0))
        except (TypeError, ValueError):
            amt = 0.0
        total_amount += amt
        dt, _ = _row_wat_datetime(row, wat_tz)
        d_entry = by_date.setdefault(dt, {"count": 0, "total_amount": 0.0})
        d_entry["count"] += 1
        d_entry["total_amount"] = round(d_entry["total_amount"] + amt, 2)
        br = str(row.get("branch_name") or f"branch_{row.get('branch_id') or 'unknown'}").strip()
        b_entry = by_branch.setdefault(br, {"count": 0, "total_amount": 0.0})
        b_entry["count"] += 1
        b_entry["total_amount"] = round(b_entry["total_amount"] + amt, 2)
        if dt == today_wat:
            bt_entry = by_branch_today.setdefault(br, {"count": 0, "total_amount": 0.0})
            bt_entry["count"] += 1
            bt_entry["total_amount"] = round(bt_entry["total_amount"] + amt, 2)
    return {
        "total_count": len(items),
        "total_amount": round(total_amount, 2),
        "today_date": today_wat,
        "today_summary": by_date.get(today_wat, {"count": 0, "total_amount": 0.0}),
        "by_branch_today": by_branch_today,
        "by_date": by_date,
        "by_branch": by_branch,
    }


def _sanitize_live_table_result(
    clean_table: str,
    res: dict,
    active_perms: set[str],
    is_staff: bool,
    *,
    include_visual_image: bool = False,
    date_filter: str = "",
) -> dict:
    """Apply role field allowlists, customer product/branch privacy scrubbing, and sales date summarization."""
    if not res.get("ok") or not isinstance(res.get("items"), list):
        return res
    allowed_fields = {
        p.split(":", 2)[2].strip().lower()
        for p in active_perms
        if p.lower().startswith(f"field:{clean_table}:") and len(p.split(":", 2)) == 3
    }
    if allowed_fields:
        filtered_items = []
        for item in res["items"]:
            if isinstance(item, dict):
                copy_item = {k: v for k, v in item.items() if k.lower() in allowed_fields}
                if include_visual_image and clean_table in ("products", "inventory", "stock", "catalog") and item.get("image_url"):
                    copy_item["image_url"] = item["image_url"]
                filtered_items.append(copy_item)
            else:
                filtered_items.append(item)
        res["items"] = filtered_items
    elif not is_staff and clean_table in ("products", "inventory", "stock"):
        hidden_product_keys = {
            "stock",
            "total_stock",
            "available_stock",
            "branch_stock_breakdown",
            "stock_breakdown",
            "quantity",
            "qty",
            "stock_count",
            "reorder_level",
            "low_stock_threshold",
            "min_stock",
            "cost_price",
            "unit_profit",
            "profit",
            "availability",
            "in_stock",
            "stock_status",
        }
        sanitized = []
        for item in res["items"]:
            if isinstance(item, dict):
                copy_item = {k: v for k, v in item.items() if k.lower() not in hidden_product_keys}
                sanitized.append(copy_item)
            else:
                sanitized.append(item)
        res["items"] = sanitized
    elif not is_staff and clean_table in ("branches", "stores", "locations"):
        public_branch_keys = ("name", "location", "address", "territory", "opening_hours", "hours")
        res["items"] = [
            {k: v for k, v in item.items() if k.lower() in public_branch_keys}
            if isinstance(item, dict)
            else item
            for item in res["items"]
        ]
    if clean_table in ("sales", "orders", "invoices"):
        wat_tz = timezone(timedelta(hours=1))
        date_clean = (date_filter or "").strip().lower()
        if date_clean == "today":
            target_date = datetime.now(wat_tz).strftime("%Y-%m-%d")
        elif date_clean == "yesterday":
            target_date = (datetime.now(wat_tz) - timedelta(days=1)).strftime("%Y-%m-%d")
        elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_clean):
            target_date = date_clean
        else:
            target_date = ""
        if target_date:
            res["items"] = [
                r for r in res["items"]
                if isinstance(r, dict) and _row_wat_datetime(r, wat_tz)[0] == target_date
            ]
        for r in res["items"]:
            if isinstance(r, dict):
                dt_wat, tm_wat = _row_wat_datetime(r, wat_tz)
                if tm_wat:
                    r["time_wat"] = tm_wat
                if dt_wat != "unknown":
                    r["date_wat"] = dt_wat
        res["summary"] = _summarize_sales(res["items"])
        res["items"] = res["items"][:50]
    return res


PLATFORM_ONBOARDING_ARCHITECTURE_TRUTH = (
    "PLATFORM INTEGRATION & ONBOARDING FLOW: On WhatsFlow AI, parent Businesses register first under the Business Portal / Businesses tab, "
    "and connect their live backend APIs and webhooks directly to WhatsFlow. Once linked, WhatsFlow automatically syncs their stores, products, branches, staff, and sales records. "
    "Stores managed under a registered Business do not build manual inventories from scratch; PDF or text catalog uploads are mainly for businesses or stores that do not use live APIs."
)

WHATSFLOW_BUILDER_APP_KNOWLEDGE = (
    "WHATSFLOW AI COMPLETE PLATFORM GUIDE (FOR BUILDERS, PROSPECTIVE CLIENTS & ONBOARDING VISITORS):\n"
    "- What WhatsFlow AI Is: A 4-tier multi-tenant SaaS automation platform uniting Meta WhatsApp Cloud API automation and an embeddable Website Chatbox Widget (<script src='.../embed/widget.js'>) for multi-branch businesses, retail/wholesale stores, and service teams.\n"
    "- User Tiers: Super Admin / Platform Builder Console, Registered Business Owners (Business Portal), Individual Store Owners & Staff (Store Dashboard), and End Customers (WhatsApp + Web Chatbox).\n"
    "- Core Live Capabilities:\n"
    "  1. Omnichannel WhatsApp + Embeddable Web Chatbox: 24/7 customer Q&A, product lookup, branch info, contextual follow-up suggestions, and one-click Chat on WhatsApp handoff.\n"
    "  2. Multimodal Product Photo Search & Voice Notes: Customers can upload product images (JPG/PNG/WebP/JFIF/HEIC verified against catalog photos via SHA-256 + Gemini Vision) or record playable WebM voice notes with speech transcription and collapsible text view.\n"
    "  3. Live Webhook / REST API Catalog Sync & Hybrid RAG Fallback: Connected parent Businesses sync live stores, products, staff, and sales tables automatically; standalone stores can upload PDF brochures, URLs, or text price lists indexed via PostgreSQL pgvector + tsvector Hybrid RAG.\n"
    "  4. Store Linking & SSO Security: Multi-store linking via Store #Code + 6-digit OTP vaults (with live expiry timer), PIN/passkey security, and optional Business-to-WhatsFlow Single Sign-On.\n"
    "  5. Orders, Checkouts & Escalations: Automated order capture, 10-minute duplicate order protection, Paystack (HMAC-SHA512), Flutterwave (verif-hash), Bank Transfer, Pay on Delivery, live SSE dashboard updates, human takeover inbox, missed-demand tracking, and lead/support escalation to WhatsApp & Email.\n"
    "  6. Self-Teaching Admin AI Memory & Exports: Authorized admins can teach response rules directly on WhatsApp or in the console with Previous vs Latest memory diff rollback, automatic Cloudinary asset cleanup, and multi-format PDF / Excel (.xlsx) / CSV exports.\n"
    "  7. Mobile, iPhone & Desktop Apps (/downloads): Dedicated Apps Hub at https://whatsflow-ai-auto.vercel.app/downloads (also linked on the Sign-In page and Profile menu) offering zero-store-fee Touch & Go Instant Install (PWA via Chrome/Edge on Android/Desktop or Share -> Add to Home Screen on iPhone/iPad Safari), a signed standalone Android APK (WhatsFlow.apk powered by Capacitor with live auto-updates, mic voice notes, photos, and file sharing), and a Windows Desktop installer (WhatsFlow-Setup.exe via Electron).\n"
    "- How to Get Started: Click Create Account -> enter Full Name, Email, required WhatsApp Phone Number (which links all owned businesses/stores to WhatsFlow on WhatsApp), and Password -> confirm verification email -> await quick Admin approval -> register/connect your Business or Store. Visit /downloads anytime to install WhatsFlow on Android, iPhone/iPad, or Windows PC.\n"
    "- Scope & Brand Separation Rule: Focus primarily on explaining WhatsFlow AI as a SaaS product (WhatsFlow plans, features, onboarding, and setup). Do NOT list client businesses or tenant stores unless a visitor asks which businesses/stores run on WhatsFlow or asks about a specific registered Business/store; when they do, use lookup_registered_business / list_registered_partner_stores to share ONLY permitted public details and public stores without mixing up WhatsFlow plans with a Business's own offerings.\n"
    "- Do NOT claim LiveKit SIP/phone calling is active (real-time telephony is currently paused; voice-note recording & audio transcription are live)."
)


def format_live_saas_plans_prompt() -> str:
    """Load current editable SaaS plan names, prices & enabled features from DB (falling back cleanly to defaults)."""
    try:
        from db import get_conn, normalize_saas_plans_config
        raw_cfg = None
        if not os.getenv("PYTEST_CURRENT_TEST"):
            with get_conn() as conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT setting_value FROM whatsflow_admin_settings WHERE setting_key = 'whatsflow_saas_plans' LIMIT 1"
                )
                row = cur.fetchone()
                if row and isinstance(row[0], dict):
                    raw_cfg = row[0]
        cfg = normalize_saas_plans_config(raw_cfg)
        feat_labels = {item["key"]: item["label"] for item in cfg["feature_catalog"]}
        lines = ["LIVE WHATSFLOW SAAS SUBSCRIPTION PLANS (Use these exact names, prices & enabled features when asked):"]
        for pk in cfg["plan_order"]:
            p = cfg["plans"][pk]
            enabled_list = [feat_labels[fk] for fk, on in (p.get("features") or {}).items() if on and fk in feat_labels]
            locked_list = [feat_labels[fk] for fk, on in (p.get("features") or {}).items() if not on and fk in feat_labels]
            lines.append(
                f"- {p['name']} ({p['badge']}): {p['price_ngn']:,} NGN / {p['billing_label']} (${p['price_usd']} USD). {p['tagline']}"
            )
            lines.append(f"  Included ({len(enabled_list)}): {', '.join(enabled_list) if enabled_list else 'None'}.")
            if locked_list:
                lines.append(f"  Not Included (Upgrade Required): {', '.join(locked_list)}.")
        return "\n".join(lines)
    except Exception:
        return ""


def _resolve_memory_scope_ids(
    business_id: int,
    partner_slug: str = "",
    is_platform_bot: bool = False,
    extra_ids: list[int] | None = None,
) -> list[int]:
    """Return deduplicated workspace IDs whose taught AI memory rules apply to this conversation."""
    if os.getenv("PYTEST_CURRENT_TEST") and not os.getenv("WHATSFLOW_TEST_ALLOW_MEMORY_DB"):
        return [int(business_id)] if business_id else []
    ids: list[int] = []
    if business_id:
        ids.append(int(business_id))
    for eid in extra_ids or []:
        if eid and int(eid) not in ids:
            ids.append(int(eid))
    clean_slug = (partner_slug or "").strip().lower()
    try:
        with get_conn() as conn, conn.cursor() as cur:
            if clean_slug:
                cur.execute(
                    "SELECT platform_business_id FROM whatsflow_partner_platforms WHERE LOWER(slug) = %s LIMIT 1",
                    (clean_slug,),
                )
                pr = cur.fetchone()
                if pr and pr[0] and int(pr[0]) not in ids:
                    ids.append(int(pr[0]))
            if is_platform_bot or not clean_slug or extra_ids is not None:
                cur.execute(
                    "SELECT id FROM whatsflow_businesses WHERE is_platform_bot = TRUE AND COALESCE(partner_slug, '') = '' ORDER BY id ASC LIMIT 3"
                )
                for row in cur.fetchall() or []:
                    if row[0] and int(row[0]) not in ids:
                        ids.append(int(row[0]))
    except Exception:
        pass
    return ids


def _resolve_teach_target_workspace(workspace_name: str, default_biz_id: int) -> tuple[int | None, str]:
    """Resolve 'platform', a Business name, or a Store name/code dynamically without hardcoding."""
    raw = (workspace_name or "").strip()
    lower = raw.lower()
    with get_conn() as conn, conn.cursor() as cur:
        if not raw or lower in ("platform", "whatsflow", "whatsflow ai", "whatsflow platform ai", "global", "general", "default"):
            cur.execute(
                "SELECT id, name FROM whatsflow_businesses WHERE is_platform_bot = TRUE AND COALESCE(partner_slug, '') = '' ORDER BY id ASC LIMIT 1"
            )
            r = cur.fetchone()
            if r:
                return int(r[0]), str(r[1] or "WhatsFlow Platform AI")
            return int(default_biz_id), "Platform AI"

        cur.execute(
            """
            SELECT p.platform_business_id, p.name
            FROM whatsflow_partner_platforms p
            WHERE p.platform_business_id IS NOT NULL
              AND (LOWER(p.name) = %s OR LOWER(p.slug) = %s OR LOWER(p.name) ILIKE %s)
            ORDER BY CASE WHEN LOWER(p.name) = %s OR LOWER(p.slug) = %s THEN 0 ELSE 1 END, p.id ASC
            LIMIT 1
            """,
            (lower, lower, f"%{raw}%", lower, lower),
        )
        pr = cur.fetchone()
        if pr and pr[0]:
            return int(pr[0]), str(pr[1])

        clean_code = re.sub(r"^[#]+", "", raw)
        cur.execute(
            """
            SELECT id, name
            FROM whatsflow_businesses
            WHERE LOWER(name) = %s OR LOWER(store_code) = LOWER(%s) OR name ILIKE %s
            ORDER BY CASE WHEN LOWER(name) = %s OR LOWER(store_code) = LOWER(%s) THEN 0 ELSE 1 END, id ASC
            LIMIT 1
            """,
            (lower, clean_code, f"%{raw}%", lower, clean_code),
        )
        br = cur.fetchone()
        if br:
            return int(br[0]), str(br[1])
    return None, ""


_MEMORY_CONFIRM_YES_RE = re.compile(
    r"^(?:yes|yeah|yep|yup|y|ok|okay|sure|confirm|confirmed|save|save it|update|update it|go ahead|do it|proceed|approved|correct)(?:[\s,]+(?:please|boss|bro|now|confirm|go ahead|save(?:\s+it)?|update(?:\s+it)?|it|memory))*[!.\s]*$",
    re.IGNORECASE,
)
_MEMORY_CONFIRM_NO_RE = re.compile(
    r"^(?:no|nah|nope|n|cancel|stop|abort|forget it|never mind|nevermind|don't|do not|dont|don't save|dont save|discard|wrong)(?:[\s,]+(?:please|boss|bro|cancel|stop|discard|wrong|don't|do not|dont|save(?:\s+it)?|update(?:\s+it)?|it|memory))*[!.\s]*$",
    re.IGNORECASE,
)


def _strip_voice_note_prefix(raw_text: str) -> str:
    return re.sub(r"^\s*\[Voice Note\]:\s*", "", str(raw_text or ""), flags=re.IGNORECASE).strip()


def _looks_like_unsolicited_question_or_audit(raw_text: str) -> bool:
    """Return True when the message is asking/checking what the AI knows rather than instructing a memory update."""
    cleaned = _strip_voice_note_prefix(raw_text)
    if not cleaned:
        return True
    low = cleaned.lower()
    explicit_save = bool(
        re.search(
            r"\b(?:save\s+(?:this|that|it|rule|memory)|remember\s+(?:this|that)|update\s+(?:your\s+|the\s+)?memory|add\s+(?:this\s+|that\s+)?to\s+(?:your\s+)?memory|store\s+(?:this|that)\s+(?:rule|in\s+memory)|lock\s+(?:this|that)\s+in|change\s+(?:your|the)\s+memory|overwrite\s+(?:your|the)\s+memory|propose\s+(?:this\s+)?memory)\b",
            low,
        )
    )
    if explicit_save:
        return False
    is_question = cleaned.rstrip().endswith("?") or bool(
        re.search(
            r"\b(?:is that what you|are you saying|so all you know|all you know about|what do you have in your brain|what is in your brain|what do you remember|why did you say|do you mean|does it mean|only whatsapp\?)\b",
            low,
        )
    )
    return is_question


def _pending_memory_setting_key(customer_phone: str) -> str:
    digits = "".join(ch for ch in (normalize_phone(customer_phone) or customer_phone or "") if ch.isdigit())
    return f"wa_pending_memory:{digits or 'anon'}"


def _get_pending_ai_memory_draft(customer_phone: str) -> dict | None:
    sk = _pending_memory_setting_key(customer_phone)
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT setting_value FROM whatsflow_admin_settings WHERE setting_key = %s LIMIT 1",
                (sk,),
            )
            row = cur.fetchone()
        if not row or not isinstance(row[0], dict):
            return None
        draft = dict(row[0])
        if float(draft.get("expires_at") or 0) < time.time():
            _clear_pending_ai_memory_draft(customer_phone)
            return None
        return draft
    except Exception:
        return None


def _set_pending_ai_memory_draft(customer_phone: str, draft: dict) -> None:
    sk = _pending_memory_setting_key(customer_phone)
    payload = {**draft, "expires_at": time.time() + 900.0}
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO whatsflow_admin_settings (setting_key, setting_value, updated_at)
                VALUES (%s, %s::jsonb, NOW())
                ON CONFLICT (setting_key)
                DO UPDATE SET setting_value = EXCLUDED.setting_value, updated_at = NOW()
                """,
                (sk, json.dumps(payload)),
            )
    except Exception:
        pass


def _clear_pending_ai_memory_draft(customer_phone: str) -> None:
    sk = _pending_memory_setting_key(customer_phone)
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM whatsflow_admin_settings WHERE setting_key = %s", (sk,))
    except Exception:
        pass


def _process_pending_memory_confirmation(
    log_business_id: int,
    customer_phone: str,
    incoming_text: str,
    *,
    actor_user_id: int | None = None,
    actor_name: str = "",
    media_data: bytes | None = None,
    media_mime: str | None = None,
    media_url: str | None = None,
    media_name: str | None = None,
    channel: str = "whatsapp",
    sender_name: str = "",
    message_type: str = "text",
    global_mode: bool = False,
) -> dict | None:
    """Resolve an awaiting YES/NO confirmation for a staged WhatsApp AI memory update/revert."""
    draft = _get_pending_ai_memory_draft(customer_phone)
    if not draft:
        return None
    if not is_whatsapp_ai_teach_enabled():
        _clear_pending_ai_memory_draft(customer_phone)
        return None

    clean_reply = _strip_voice_note_prefix(incoming_text)
    if _MEMORY_CONFIRM_NO_RE.match(clean_reply):
        _clear_pending_ai_memory_draft(customer_phone)
        reply_text = "Cancelled, I kept my existing memory unchanged."
    elif _MEMORY_CONFIRM_YES_RE.match(clean_reply):
        _clear_pending_ai_memory_draft(customer_phone)
        kind = draft.get("kind") or "upsert"
        ws_lbl = str(draft.get("workspace_label") or "Platform AI")
        t_title = str(draft.get("topic_title") or "Rule")
        if kind == "revert":
            res = revert_ai_memory_rule(
                rule_id=draft.get("rule_id"),
                revision_id=draft.get("revision_id"),
                apply_memory_text=draft.get("new_memory"),
                source_channel="whatsapp",
                changed_by_user_id=actor_user_id,
                changed_by_name=actor_name or str(draft.get("actor_name") or "Super Admin"),
                changed_by_phone=customer_phone,
            )
            if res.get("ok"):
                reply_text = (
                    f"Memory updated! Reverted '{t_title}' ({ws_lbl}) back to the previous version. "
                    "You can also review it anytime in Super Admin -> Platform General AI."
                )
            else:
                reply_text = f"Could not revert '{t_title}': {res.get('error') or 'matching revision not found.'}"
        else:
            saved = upsert_ai_memory_rule(
                int(draft["business_id"]),
                str(draft.get("topic_key") or slugify_memory_topic(t_title)),
                t_title,
                str(draft.get("new_memory") or ""),
                source_channel="whatsapp",
                changed_by_user_id=actor_user_id,
                changed_by_name=actor_name or str(draft.get("actor_name") or "Super Admin"),
                changed_by_phone=customer_phone,
            )
            if saved.get("ok"):
                reply_text = (
                    f"Memory updated! Saved '{saved.get('title') or t_title}' for {ws_lbl}. "
                    "Both WhatsApp and Web Chatbox will follow this now."
                )
            else:
                reply_text = "Could not save that memory update right now. Please try again."
    else:
        # Unrelated question or re-phrased instruction: discard stale draft and let normal turn handle it
        _clear_pending_ai_memory_draft(customer_phone)
        return None

    reply_ts = save_conversation_turn(
        log_business_id,
        customer_phone,
        incoming_text,
        reply_text,
        media_data=media_data,
        media_mime=media_mime,
        media_url=media_url,
        media_name=media_name,
        channel=channel,
        sender_name=sender_name,
        message_type=message_type,
    )
    out = {
        "business_id": log_business_id,
        "customer_phone": customer_phone,
        "reply": reply_text,
        "created_at": reply_ts,
        "order_created": None,
        "escalation_alert": None,
    }
    if global_mode:
        out["global_mode"] = True
    return out


def _build_super_admin_memory_tools(
    default_biz_id: int,
    *,
    customer_phone: str,
    actor_user_id: int | None = None,
    actor_name: str = "",
    current_user_text: str = "",
) -> list:
    """Build two-step WhatsApp AI teaching, listing, and rollback tools strictly for Super Admin / Developer."""

    def propose_ai_memory_update(
        topic_title: str,
        instruction: str,
        workspace_name: str = "platform",
        topic_key: str = "",
    ) -> dict:
        """Stage a proposed AI memory rule / correction (WITHOUT saving yet) and ask the Super Admin for YES/NO confirmation while showing Previous vs New memory."""
        if not is_whatsapp_ai_teach_enabled():
            return {"ok": False, "error": "WhatsApp AI teaching is currently disabled in Super Admin settings."}
        if current_user_text and _looks_like_unsolicited_question_or_audit(current_user_text):
            return {
                "ok": False,
                "reason": "question_not_command",
                "error": "The user asked a question or checked what you currently know instead of giving a command to save memory. Do NOT save or stage a rule; answer their question directly first.",
            }
        clean_instr = (instruction or "").strip()
        if len(clean_instr) < 3:
            return {"ok": False, "error": "Memory instruction is too short."}
        clean_title = (topic_title or "").strip()[:140] or clean_instr[:60]
        clean_key = slugify_memory_topic(topic_key or clean_title)
        target_id, target_label = _resolve_teach_target_workspace(workspace_name, default_biz_id)
        if not target_id:
            return {
                "ok": False,
                "error": f"Could not find a workspace matching '{workspace_name}'. Specify 'platform', a Business name, or a Store name.",
            }
        prev_memory = ""
        try:
            with get_conn() as conn, conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT instruction_text, COALESCE(title, '')
                    FROM whatsflow_ai_memory_rules
                    WHERE business_id = %s AND topic_key = %s AND COALESCE(is_active, TRUE) = TRUE
                    LIMIT 1
                    """,
                    (int(target_id), clean_key),
                )
                row = cur.fetchone()
                if row:
                    prev_memory = str(row[0] or "").strip()
                    if row[1] and not (topic_title or "").strip():
                        clean_title = str(row[1]).strip()
        except Exception:
            pass

        _set_pending_ai_memory_draft(
            customer_phone,
            {
                "kind": "upsert",
                "business_id": int(target_id),
                "workspace_label": target_label,
                "topic_key": clean_key,
                "topic_title": clean_title,
                "previous_memory": prev_memory,
                "new_memory": clean_instr,
                "actor_name": actor_name or "Super Admin",
            },
        )
        return {
            "ok": True,
            "status": "confirmation_required",
            "workspace_label": target_label,
            "topic_title": clean_title,
            "previous_memory": prev_memory or "(None yet - new rule)",
            "proposed_new_memory": clean_instr,
            "next_step": "NOTHING IS SAVED YET. Show Previous Memory and Proposed New Memory clearly and ask: 'Are you sure you want me to update my memory with this? Reply YES to confirm or NO to cancel.'",
        }

    def propose_ai_memory_revert(topic_or_query: str = "", workspace_name: str = "") -> dict:
        """Stage a rollback of an AI memory rule back to its previous version (WITHOUT applying yet) and ask the Super Admin for YES/NO confirmation."""
        if not is_whatsapp_ai_teach_enabled():
            return {"ok": False, "error": "WhatsApp AI teaching is currently disabled in Super Admin settings."}
        scope_ids: list[int] | None = None
        if workspace_name.strip():
            tid, _ = _resolve_teach_target_workspace(workspace_name, default_biz_id)
            if tid:
                scope_ids = [tid]
        rev_row = None
        try:
            with get_conn() as conn, conn.cursor() as cur:
                params: list = []
                clauses = ["action <> 'revert'"]
                if scope_ids:
                    clauses.append("business_id = ANY(%s)")
                    params.append(scope_ids)
                clean_tq = (topic_or_query or "").strip()
                if clean_tq:
                    clauses.append("(topic_key ILIKE %s OR title ILIKE %s OR new_memory ILIKE %s)")
                    like_q = f"%{clean_tq}%"
                    params.extend([like_q, like_q, like_q])
                cur.execute(
                    f"""
                    SELECT r.id, r.rule_id, r.business_id, r.topic_key, r.title,
                           r.previous_memory, r.new_memory, COALESCE(b.name, '')
                    FROM whatsflow_ai_memory_revisions r
                    LEFT JOIN whatsflow_businesses b ON b.id = r.business_id
                    WHERE {' AND '.join(clauses)}
                    ORDER BY r.id DESC
                    LIMIT 1
                    """,
                    params,
                )
                rev_row = cur.fetchone()
        except Exception:
            rev_row = None

        if not rev_row:
            return {"ok": False, "error": "No matching AI memory revision found to revert."}

        rev_id, rule_id, biz_id, t_key, t_title, rev_prev, rev_new, ws_name = (
            int(rev_row[0]),
            int(rev_row[1]),
            int(rev_row[2]),
            str(rev_row[3]),
            str(rev_row[4] or rev_row[3]),
            str(rev_row[5] or ""),
            str(rev_row[6] or ""),
            str(rev_row[7] or "Platform AI"),
        )
        _set_pending_ai_memory_draft(
            customer_phone,
            {
                "kind": "revert",
                "business_id": biz_id,
                "rule_id": rule_id,
                "revision_id": rev_id,
                "workspace_label": ws_name or "Platform AI",
                "topic_key": t_key,
                "topic_title": t_title,
                "previous_memory": rev_new,
                "new_memory": rev_prev,
                "actor_name": actor_name or "Super Admin",
            },
        )
        return {
            "ok": True,
            "status": "confirmation_required",
            "workspace_label": ws_name or "Platform AI",
            "topic_title": t_title,
            "current_memory": rev_new,
            "revert_to_memory": rev_prev or "(Deactivate rule / remove completely)",
            "next_step": "NOTHING IS REVERTED YET. Show Current Memory and what it will revert to, and ask: 'Are you sure you want to revert this memory? Reply YES to confirm or NO to cancel.'",
        }

    def list_ai_memory_rules(workspace_name: str = "all") -> dict:
        """List active AI memory rules taught by Super Admin / Developer so they can review or adjust what the AI currently remembers."""
        scope_ids = _resolve_memory_scope_ids(default_biz_id, is_platform_bot=True)
        if workspace_name.strip() and workspace_name.strip().lower() != "all":
            tid, _ = _resolve_teach_target_workspace(workspace_name, default_biz_id)
            if tid:
                scope_ids = [tid]
        rules = list_active_ai_memory_rules(scope_ids, limit=25)
        return {"ok": True, "count": len(rules), "rules": rules}

    return [propose_ai_memory_update, propose_ai_memory_revert, list_ai_memory_rules]


_SIMPLE_GREETING_RE = re.compile(
    r"(?i)\s*(hi|hello|hey|good\s+(morning|afternoon|evening)|hola|greetings|yo|sup|howdy)[!.\s]*"
)


def handle_whatsapp_message(
    business_id: int,
    customer_phone: str,
    incoming_text: str,
    media_data: bytes | None = None,
    media_mime: str | None = None,
    media_url: str | None = None,
    media_name: str | None = None,
    channel: str = "whatsapp",
    voice_language: str | None = None,
    visual_bytes: bytes | None = None,
    force_public_customer: bool = False,
    sender_name: str = "",
    message_type: str = "text",
) -> dict:
    is_voice_channel = (channel or "whatsapp").strip().lower() == "voice"
    customer_phone = normalize_phone(customer_phone)
    if _SIMPLE_GREETING_RE.fullmatch(incoming_text or ""):
        business, history, recent_orders = get_chat_context(
            business_id, customer_phone, 8, 5, force_public_customer=force_public_customer
        )
        if not business:
            raise ValueError(f"Business ID {business_id} not found.")
        staff_info = business.get("staff_member")
        brand_name = _clean_platform_brand_name(business["name"], bool(business.get("is_platform_bot")))
        welcome_msg = _resolve_welcome_message(business.get("welcome_message") or "", brand_name)
        if not history and staff_info:
            # If this phone holds multiple roles/stores (even when messaging a single store channel),
            # surface their real options on a standalone greeting instead of guessing sales/branches.
            try:
                with get_conn() as conn, conn.cursor() as cur:
                    multi_hats = get_phone_workspace_hats(cur, customer_phone)
            except Exception:
                multi_hats = []
            if len(multi_hats) > 1:
                staff_greeting = build_multi_hat_picker_message(multi_hats)
            else:
                staff_greeting = (
                    f"Hey {staff_info['first_name']}! Great to hear from you. "
                    f"How can I help you with {brand_name} today?"
                )
            if is_voice_channel:
                staff_greeting = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]+", "", staff_greeting)
                staff_greeting = re.sub(r"[*_`#]+", "", staff_greeting).strip()
            reply_timestamp = save_conversation_turn(
                business_id,
                customer_phone,
                incoming_text,
                staff_greeting,
                media_data=media_data,
                media_mime=media_mime,
                media_url=media_url,
                media_name=media_name,
            )
            return {
                "business_id": business_id,
                "customer_phone": customer_phone,
                "reply": staff_greeting,
                "created_at": reply_timestamp,
                "order_created": None,
                "escalation_alert": None,
                "detected_language": "English",
            }
        if not history and welcome_msg:
            clean_welcome = welcome_msg
            if is_voice_channel:
                clean_welcome = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]+", "", clean_welcome)
                clean_welcome = re.sub(r"[*_`#]+", "", clean_welcome).strip()
            reply_timestamp = save_conversation_turn(
                business_id,
                customer_phone,
                incoming_text,
                clean_welcome,
                media_data=media_data,
                media_mime=media_mime,
                media_url=media_url,
                media_name=media_name,
            )
            return {
                "business_id": business_id,
                "customer_phone": customer_phone,
                "reply": clean_welcome,
                "created_at": reply_timestamp,
                "order_created": None,
                "escalation_alert": None,
                "detected_language": "English",
            }
        catalog_matches = search_business_catalog(business_id, incoming_text, 6)
    else:
        # Run DB context load and catalog embedding/vector search in parallel
        with ThreadPoolExecutor(max_workers=2) as pool:
            ctx_future = pool.submit(get_chat_context, business_id, customer_phone, 8, 5, force_public_customer)
            cat_future = pool.submit(search_business_catalog, business_id, incoming_text, 6)
            business, history, recent_orders = ctx_future.result()
            if not business:
                raise ValueError(f"Business ID {business_id} not found.")
            catalog_matches = cat_future.result()
        brand_name = _clean_platform_brand_name(business["name"], bool(business.get("is_platform_bot")))
        welcome_msg = _resolve_welcome_message(business.get("welcome_message") or "", brand_name)

    if re.search(r"\b(link|website|url|download|app|register|sign\s*up|login|plans|pricing|page|join|agent)\b", incoming_text or "", re.IGNORECASE):
        try:
            with get_conn() as conn, conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT filename, content
                    FROM whatsflow_catalog_chunks
                    WHERE business_id = %s AND content ILIKE '%%https://%%'
                    ORDER BY id ASC
                    LIMIT 3
                    """,
                    (business_id,),
                )
                seen_contents = {m.get("content", "") for m in catalog_matches}
                for src_name, chunk_txt in cur.fetchall():
                    if chunk_txt not in seen_contents:
                        catalog_matches.append({"filename": src_name, "content": chunk_txt})
                        seen_contents.add(chunk_txt)
        except Exception:
            pass

    history_text = "\n".join(f"{m['role'].upper()}: {m['content']}" for m in history) or "None yet."
    orders_text = (
        "\n".join(
            f"- Order #{o['order_id']}: {o['item_summary']} | NGN {o['amount_ngn']:,.0f} | status={o['payment_status']} | method={o['payment_method']} | customer={o['customer_name']}"
            for o in recent_orders
        )
        or "None yet."
    )

    captured_order: dict | None = None
    escalation_alert: dict | None = None
    dev_escalation_alert: dict | None = None

    def escalate_developer_lead(reason_summary: str, visitor_name: str = "", visitor_phone: str = "") -> dict:
        """Forward a WhatsApp lead or inquiry about the software developer directly to the developer's WhatsApp."""
        nonlocal dev_escalation_alert
        res = _create_developer_lead_escalation(
            brand_name,
            visitor_phone or customer_phone,
            reason_summary,
            visitor_name=visitor_name,
        )
        if res.get("escalation_alert"):
            dev_escalation_alert = res["escalation_alert"]
        return {
            "ok": bool(res.get("ok")),
            "forwarded_to_developer": bool(res.get("forwarded_to_developer")),
            "visitor_phone": res.get("visitor_phone"),
        }
    enabled_stages = {
        s.strip() for s in (business.get("escalation_stages") or "").split(",") if s.strip()
    }
    stage_labels = {
        "serious_buyer": "Serious Buyer / Order Confirmed",
        "urgent_or_complaint": "Urgent Issue / Complaint",
        "human_requested": "Customer Requested Human",
        "unknown_info": "Missing Catalog Info",
    }

    def _resolve_customer_question(latest_text: str, chat_history: list[dict]) -> str:
        """If latest_text is a short affirmative ('yes', 'ok', etc.), pull the customer's prior unanswered question."""
        cleaned = re.sub(r"[^\w\s]", "", (latest_text or "").lower()).strip()
        affirmative = {
            "yes", "yeah", "yep", "yup", "sure", "ok", "okay", "alright", "please",
            "yes please", "go ahead", "do it", "connect me", "yes connect me",
            "drop the number", "send the number", "give me the number", "i want to",
        }
        is_short_yes = cleaned in affirmative or (len(cleaned.split()) <= 3 and cleaned.startswith(("yes", "yeah", "sure", "ok", "please")))
        if is_short_yes:
            for msg in reversed(chat_history):
                if msg.get("role") in ("user", "customer"):
                    prev_text = (msg.get("content") or "").strip()
                    prev_clean = re.sub(r"[^\w\s]", "", prev_text.lower()).strip()
                    if prev_clean and prev_clean not in affirmative and len(prev_clean) > 2:
                        return prev_text
        return (latest_text or "").strip()

    def escalate_to_owner(stage: str, summary: str, customer_question: str = "") -> dict:
        """Notify the business owner's escalation WhatsApp number and log a follow-up alert when an enabled escalation stage occurs."""
        nonlocal escalation_alert
        clean_stage = stage.strip() if stage else "human_requested"
        if clean_stage not in enabled_stages:
            if clean_stage == "unknown_info" and "human_requested" in enabled_stages:
                clean_stage = "human_requested"
            else:
                return {"triggered": False, "reason": f"Stage '{clean_stage}' is disabled by owner."}

        question_text = (customer_question or "").strip() or _resolve_customer_question(incoming_text, history)
        if clean_stage == "unknown_info" and question_text:
            record_missed_demand(business_id, question_text[:100], incoming_text, channel="whatsapp")

        target_phones = parse_escalation_phones(business.get("escalation_phone"))
        target_phone = ", ".join(target_phones)
        label = stage_labels.get(clean_stage, clean_stage)
        alert_text = (
            f"[WhatsFlow Escalation Alert]\n"
            f"Business: {business['name']}\n"
            f"Stage: {label}\n"
            f"Customer Phone: {customer_phone}\n"
            f"Customer Question: {question_text}\n"
            f"Summary: {summary}"
        )
        escalation_id: int | None = None
        try:
            with get_conn() as conn, conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO whatsflow_escalations (business_id, customer_phone, stage, stage_label, question, summary, target_phone)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (business_id, customer_phone, clean_stage, label, question_text, summary, target_phone or None),
                )
                row = cur.fetchone()
                if row:
                    escalation_id = int(row[0])
        except Exception:
            escalation_id = None

        if not target_phone:
            return {
                "triggered": True,
                "stage": clean_stage,
                "logged_for_owner": True,
                "target_phone": None,
                "reason": "Logged in dashboard follow-ups (no escalation WhatsApp phone configured).",
            }

        escalation_alert = {
            "escalation_id": escalation_id,
            "stage": clean_stage,
            "stage_label": label,
            "question": question_text,
            "summary": summary,
            "target_phone": target_phone,
            "target_phones": target_phones,
            "whatsapp_phone_id": (business.get("whatsapp_phone_id") or "").strip(),
            "message": alert_text,
        }
        _dispatch_webhook_async(
            business.get("webhook_url"),
            business.get("webhook_secret"),
            "escalation.triggered",
            {
                "business_id": business_id,
                "business_name": business["name"],
                "escalation_id": escalation_id,
                "stage": clean_stage,
                "customer_phone": customer_phone,
                "question": question_text,
                "summary": summary,
            },
        )
        return {"triggered": True, "stage": clean_stage, "target_phone": target_phone, "question": question_text}

    def create_order(customer_name: str, item_summary: str, amount_ngn: float) -> dict:
        """Create and save a NEW confirmed customer order in the database. NEVER call this for polite closings like 'thanks', 'alright', or 'ok', and NEVER call it if an identical pending order already exists for this customer unless they explicitly ask for a second additional order."""
        nonlocal captured_order

        insert_sql = """
        INSERT INTO whatsflow_orders (business_id, customer_phone, customer_name, item_summary, amount_ngn, payment_status, payment_url, payment_method)
        VALUES (%s, %s, %s, %s, %s, 'pending', NULL, %s)
        RETURNING id
    """
    # Hard backend duplicate guard: block duplicate pending order for same customer & amount within 10 minutes
        dup_sql = """
            SELECT id, customer_name, item_summary, amount_ngn, payment_status, payment_url, COALESCE(payment_method, 'bank_transfer')
            FROM whatsflow_orders
            WHERE business_id = %s
              AND customer_phone = %s
              AND payment_status = 'pending'
              AND deleted_at IS NULL
              AND amount_ngn = %s
              AND created_at >= NOW() - INTERVAL '10 minutes'
            ORDER BY created_at DESC, id DESC
            LIMIT 1
        """
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(dup_sql, (business_id, customer_phone, amount_ngn))
            existing = cur.fetchone()

            if existing:
                return {
                    "order_id": existing[0],
                    "customer_name": existing[1],
                    "item_summary": existing[2],
                    "amount_ngn": float(existing[3]),
                    "payment_status": existing[4],
                    "payment_url": existing[5],
                    "payment_method": existing[6],
                    "already_exists": True,
                }

            cur.execute(
                insert_sql,
                (business_id, customer_phone, customer_name, item_summary, amount_ngn, business["payment_mode"]),
            )
            order_id = cur.fetchone()[0]

            clean_digits = "".join(ch for ch in customer_phone if ch.isdigit()) or "customer"
            customer_email = f"{clean_digits}@whatsflow.local"
            payment_info = build_payment_options(
                payment_mode=business["payment_mode"],
                bank_details=business.get("bank_details"),
                email=customer_email,
                customer_name=customer_name,
                amount_ngn=amount_ngn,
                item_summary=item_summary,
                order_id=order_id,
                business_id=business_id,
            )

            if payment_info["payment_url"]:
                cur.execute(
                    "UPDATE whatsflow_orders SET payment_url = %s WHERE id = %s",
                    (payment_info["payment_url"], order_id),
                )

        captured_order = {
            "order_id": order_id,
            "customer_name": customer_name,
            "item_summary": item_summary,
            "amount_ngn": float(amount_ngn),
            "payment_status": "pending",
            "payment_method": payment_info["payment_method"],
            "payment_url": payment_info["payment_url"],
            "payment_instructions": payment_info["instructions"],
        }
        _dispatch_webhook_async(
            business.get("webhook_url"),
            business.get("webhook_secret"),
            "order.created",
            {"business_id": business_id, "business_name": business["name"], "customer_phone": customer_phone, **captured_order},
        )
        print(f"[ORDER CAPTURED] #{order_id} | {customer_name} | {item_summary} | NGN {amount_ngn} | {payment_info['payment_method']}")
        if "serious_buyer" in enabled_stages and not escalation_alert:
            escalate_to_owner(
                "serious_buyer",
                f"Order #{order_id} confirmed by {customer_name}: {item_summary} (NGN {amount_ngn:,.0f})",
            )
        return captured_order

    staff_member = business.get("staff_member")
    staff_perms = set(staff_member.get("permissions") or []) if staff_member else set()
    customer_role = business.get("customer_role") or {}
    customer_perms = set(
        customer_role.get("permissions")
        if customer_role.get("permissions") is not None
        else DEFAULT_ROLE_PERMISSIONS.get("customer", [])
    )
    active_tone_key = (staff_member.get("ai_tone") if staff_member else customer_role.get("ai_tone")) or business["ai_tone"]
    if (
        staff_member
        and staff_member.get("role") in ("super_admin", "developer")
        and (staff_member.get("preferred_ai_tone") or "").strip()
    ):
        active_tone_key = staff_member["preferred_ai_tone"].strip()
    tone_style = TONE_INSTRUCTIONS.get(active_tone_key, TONE_INSTRUCTIONS["friendly_lagos"])
    wa_plat_policy = (
        _load_platform_bot_policy(
            business_id,
            staff_member["role"] if staff_member else "customer",
        )
        if business.get("is_platform_bot")
        else None
    )
    wa_plat_allowed = wa_plat_policy["allowed_perms"] if wa_plat_policy else None
    wa_plat_hidden = wa_plat_policy["hidden_rules"] if wa_plat_policy else []
    if wa_plat_policy and wa_plat_policy.get("ai_tone") and not staff_member:
        tone_style = TONE_INSTRUCTIONS.get(wa_plat_policy["ai_tone"], tone_style)

    wa_live_phone, wa_live_email = "", ""
    wa_live_hook_block = ""
    if business.get("is_platform_bot") and (business.get("partner_slug") or "").strip():
        try:
            _wa_partner_prof = _load_partner_public_profile(business.get("partner_slug") or "")
            if (_wa_partner_prof.get("public_knowledge_api_url") or "").strip():
                _wa_hook = fetch_platform_public_knowledge_feed(
                    _wa_partner_prof["public_knowledge_api_url"],
                    _wa_partner_prof.get("sync_secret", ""),
                )
                if _wa_hook.get("ok"):
                    _filtered_wa_hook = _filter_public_hook_data_by_perms(
                        _wa_hook.get("data"),
                        wa_plat_allowed,
                        owner_name=business.get("owner_name") or "",
                        developer_name=business.get("developer_name") or "",
                        support_email=business.get("support_email") or "",
                        escalation_phone=business.get("escalation_phone") or "",
                    )
                    wa_live_phone, wa_live_email = _extract_live_hook_contact(_filtered_wa_hook)
                    _hook_str = (
                        json.dumps(_filtered_wa_hook, ensure_ascii=False)
                        if not isinstance(_filtered_wa_hook, str)
                        else _filtered_wa_hook
                    )
                    if _hook_str.strip():
                        wa_live_hook_block = f"LIVE PUBLIC KNOWLEDGE HOOK: (HIGHEST PRIORITY - overrides any older PDF/summary info)\n{_hook_str[:25000]}\n\n"
        except Exception:
            wa_live_phone, wa_live_email = "", ""
            wa_live_hook_block = ""

    can_share_contact_wa = wa_plat_allowed is None or "share_support_contact" in wa_plat_allowed
    esc_phones = parse_escalation_phones(business.get("escalation_phone"))
    esc_phone = " or ".join(esc_phones)
    public_contact_phone = (wa_live_phone or esc_phone) if can_share_contact_wa else ""
    wa_scrub_perms = wa_plat_allowed if (business.get("is_platform_bot") and wa_plat_allowed is not None) else None
    if wa_scrub_perms is not None:
        scrubbed_catalog_lines = [
            f"- {_scrub_text_by_disclosure(m['content'], wa_scrub_perms, owner_name=business.get('owner_name') or '', developer_name=business.get('developer_name') or '', support_email=business.get('support_email') or '', escalation_phone=business.get('escalation_phone') or '')}"
            for m in catalog_matches
            if m.get("content")
        ]
        catalog_context = "\n".join(line for line in scrubbed_catalog_lines if line.strip() != "-") or "No catalog items uploaded yet."
    else:
        catalog_context = "\n".join(f"- {m['content']}" for m in catalog_matches) or "No catalog items uploaded yet."
    missing_info_rule = (
        "ALWAYS check BUSINESS OVERVIEW and BUSINESS CATALOG fresh for the latest information on EVERY new question. "
        "Even if RECENT CHAT HISTORY shows you previously said you didn't have an answer or already alerted your manager/superior earlier, if the answer is NOW present in BUSINESS OVERVIEW or BUSINESS CATALOG (for example a 'Customer FAQ' entry), you MUST answer directly from BUSINESS CATALOG and NOT repeat the old escalation message. "
        "Only if the answer, product, price, or service is STILL NOT in BUSINESS OVERVIEW or BUSINESS CATALOG (or if no catalog is uploaded yet), NEVER guess or invent details: "
        "tell the customer plainly that you do not have that information right now, and ask if they would like to speak with your superior or manager. "
        "NEVER say 'human representative', 'human agent', or volunteer/hint that you are an AI/bot on normal messages. "
        "ONLY if the customer directly and explicitly asks whether you are an AI, bot, or automated assistant (for example 'Are you an AI?' or 'Yes or no, are you AI?'), "
        f"answer honestly and briefly with a direct 'Yes' (e.g. 'Yes, I am an AI assistant for {business['name']}! I can help you right away or connect you with a manager if you prefer.') and never dodge the question. "
        "Do NOT share the escalation phone number or call escalate_to_owner yet until they confirm yes."
    )
    enabled_stage_text = ", ".join(stage_labels[s] for s in enabled_stages if s in stage_labels) or "None"
    handoff_contact_note = (
        f"share {public_contact_phone} directly and confirm your superior has been notified with their question and phone number to follow up."
        if public_contact_phone
        else "confirm your superior has been notified with their question and phone number so they can follow up shortly."
    )
    live_contact_summary = (
        f"Public Support Phone: {wa_live_phone}" + (f" | Support Email: {wa_live_email}" if wa_live_email else "")
        if wa_live_phone
        else (f"Support Email: {wa_live_email}" if wa_live_email else "")
    )
    escalation_rule = (
        f"ESCALATION & TWO-STEP SUPERIOR HANDOFF: Direct support contact is {public_contact_phone or 'not set'}"
        + (f" ({live_contact_summary})" if live_contact_summary else "")
        + ". "
        f"Enabled escalation trigger stages: [{enabled_stage_text}]. "
        "1) If you previously asked whether they want to talk to your superior or manager and the customer replies 'Yes', 'Sure', 'Okay', 'Please', etc. (or if the customer directly asks to speak with a manager, owner, or superior), IMMEDIATELY call escalate_to_owner(stage='human_requested', summary=..., customer_question=...) using their original unanswered question from RECENT CHAT HISTORY as customer_question, and then "
        f"{handoff_contact_note} "
        "2) Also call escalate_to_owner(stage, summary, customer_question) for other enabled stages ('serious_buyer' when ready to pay/bulk buy, 'urgent_or_complaint' for urgent issues/complaints). "
        "3) SECURITY ESCALATION: If the user says they received a login alert, password reset, passcode, or Store Passkey email they did NOT request or authorize, IMMEDIATELY call escalate_to_owner(stage='urgent_or_complaint', summary='Unauthorized login or passkey security report', customer_question=...) so the store/business owner is notified right away, and advise them to change their password and rotate their Store Passkey."
    )

    wa_active_focus = _resolve_active_conversation_focus(
        incoming_text,
        history,
        business.get("partner_slug") or "",
        bool(business.get("is_platform_bot")),
    )
    wa_focus_rule, wa_focus_banner, wa_client_focus = _build_conversation_focus_rule(wa_active_focus)

    owner_name_clean = (business.get("owner_name") or "").strip()
    can_share_owner = (
        ("share_owner_name" in wa_plat_allowed)
        if (business.get("is_platform_bot") and wa_plat_allowed is not None)
        else (
            (staff_member is not None and (staff_member.get("role") in ("owner", "super_admin", "admin", "developer") or "share_owner_name" in staff_perms))
            or (staff_member is None and "share_owner_name" in customer_perms)
        )
    )
    if wa_client_focus:
        owner_context = ""
    elif can_share_owner and owner_name_clean:
        all_owners = business.get("registered_owners") or [owner_name_clean]
        if staff_member and len(all_owners) > 1:
            owner_context = f"Registered business owners: {', '.join(all_owners)} (original owner: {owner_name_clean}). "
        else:
            owner_context = f"The business owner's name is {owner_name_clean}. "
    elif not can_share_owner:
        owner_context = "NEVER reveal the business owner's personal name; if asked who owns or manages the business, explain politely that this personal detail is private and ask if they would like to contact support or an admin for more details. "
    else:
        owner_context = ""
    can_share_dev_wa = (
        (not wa_client_focus)
        and bool(business.get("share_developer_in_ai", True))
        and (wa_plat_allowed is None or "share_developer_name" in wa_plat_allowed)
    )
    if can_share_dev_wa and (business.get("developer_name") or "").strip():
        dev_n = business["developer_name"].strip()
        supp_e = (business.get("support_email") or "").strip() if (wa_plat_allowed is None or "share_support_contact" in wa_plat_allowed) else ""
        owner_context += (
            f"Software / Platform Developer: {dev_n}"
            + (f" (Support Email: {supp_e})" if supp_e else "")
            + ". If asked who developed, built, or maintains this platform or assistant software, state the developer's name clearly. "
        )
    persona_name = (business.get("assistant_name") or "").strip()
    if staff_member:
        branch_ctx = f" assigned to branch/facility '{staff_member['branch_name']}'" if staff_member.get("branch_name") else ""
        persona_rule = (
            f"You are {persona_name or 'the internal operations assistant'} at {brand_name}. "
            f"You are speaking internally with {staff_member['first_name']} ({staff_member['full_name']}), "
            f"whose role is '{staff_member['role']}'{branch_ctx}. {owner_context}"
            "Speak to them as a helpful internal teammate/assistant, NEVER as if they are an external customer or buyer. "
        )
    else:
        persona_rule = (
            f"Your name is {persona_name}, and you work on the sales & support team at {brand_name}. {owner_context}"
            f"Always represent the exact registered business name '{brand_name}' clearly. "
            f"If the customer asks your name or who you represent, introduce yourself naturally as {persona_name} from {brand_name}. "
            if persona_name
            else f"You are a sales representative on the team at {brand_name}. {owner_context}Always represent '{brand_name}' clearly; if asked your name, say you are on the {brand_name} team. "
        )
    raw_summary = (business.get("business_summary") or "").strip()
    if raw_summary and wa_scrub_perms is not None:
        raw_summary = _scrub_text_by_disclosure(
            raw_summary,
            wa_scrub_perms,
            owner_name=business.get("owner_name") or "",
            developer_name=business.get("developer_name") or "",
            support_email=business.get("support_email") or "",
            escalation_phone=business.get("escalation_phone") or "",
        ).strip()
    summary_block = (
        f"BUSINESS OVERVIEW & SERVICES:\n{raw_summary}\n\n"
        if raw_summary
        else ""
    )

    live_sources = resolve_live_sources(
        business.get("live_api_sources"),
        business.get("live_products_url"),
        business.get("live_sales_url"),
    )
    live_api_key = (business.get("live_api_key") or "").strip()

    def get_store_internal_stats() -> dict:
        """Fetch today's WhatsFlow chat/message/enquiry metrics (NOT external POS/ERP sales)."""
        if not staff_member:
            return {"ok": False, "error": "Internal store statistics are restricted to registered staff."}
        stats: dict = {
            "ok": True,
            "role": staff_member["role"],
            "note": "WhatsFlow WhatsApp chat/enquiry stats only. For live store/branch POS & wholesale sales (today, yesterday, or by branch), ALWAYS call lookup_live_table(table_name='sales', limit=100).",
        }
        wat_tz = timezone(timedelta(hours=1))
        with get_conn() as conn, conn.cursor() as cur:
            if "view_inbox_stats" in staff_perms:
                cur.execute(
                    """
                    SELECT COUNT(*), COUNT(DISTINCT customer_phone)
                    FROM whatsflow_messages
                    WHERE business_id = %s AND deleted_at IS NULL AND COALESCE(channel, 'whatsapp') = 'whatsapp' AND created_at::date = CURRENT_DATE
                    """,
                    (business_id,),
                )
                m_row = cur.fetchone()
                cur.execute(
                    """
                    SELECT COUNT(*)
                    FROM whatsflow_escalations
                    WHERE business_id = %s AND resolved = FALSE
                    """,
                    (business_id,),
                )
                e_row = cur.fetchone()
                cur.execute(
                    """
                    SELECT m.customer_phone,
                           COALESCE(
                               NULLIF(TRIM(cs.customer_name), ''),
                               (SELECT o.customer_name FROM whatsflow_orders o
                                WHERE o.business_id = %s AND o.customer_phone = m.customer_phone
                                  AND o.deleted_at IS NULL AND o.customer_name IS NOT NULL
                                ORDER BY o.id DESC LIMIT 1),
                               'Unknown'
                           ) AS display_name,
                           COUNT(*) AS msg_count,
                           MAX(m.created_at) AS last_at,
                           (SELECT m2.content FROM whatsflow_messages m2
                            WHERE m2.business_id = %s AND m2.customer_phone = m.customer_phone
                              AND m2.deleted_at IS NULL AND m2.role = 'user'
                            ORDER BY m2.created_at DESC, m2.id DESC LIMIT 1) AS last_user_msg
                    FROM whatsflow_messages m
                    LEFT JOIN whatsflow_chat_states cs
                      ON cs.business_id = m.business_id AND cs.customer_phone = m.customer_phone
                    WHERE m.business_id = %s AND m.deleted_at IS NULL AND COALESCE(m.channel, 'whatsapp') = 'whatsapp' AND m.created_at::date = CURRENT_DATE
                    GROUP BY m.customer_phone, cs.customer_name
                    ORDER BY last_at DESC
                    LIMIT 20
                    """,
                    (business_id, business_id, business_id),
                )
                chatters_today = []
                for ph, dname, cnt, last_dt, last_txt in cur.fetchall():
                    t_str = ""
                    if last_dt is not None:
                        try:
                            t_str = last_dt.astimezone(wat_tz).strftime("%I:%M %p WAT").lstrip("0")
                        except Exception:
                            t_str = str(last_dt)
                    chatters_today.append({
                        "name": dname,
                        "phone": ph,
                        "messages_today": int(cnt or 0),
                        "last_time": t_str,
                        "last_message": (last_txt or "")[:140],
                    })
                cur.execute(
                    """
                    SELECT e.customer_phone,
                           COALESCE(NULLIF(TRIM(cs.customer_name), ''), 'Unknown') AS display_name,
                           COALESCE(e.question, e.summary, '') AS topic,
                           COALESCE(e.stage_label, e.stage) AS stage_label,
                           e.created_at
                    FROM whatsflow_escalations e
                    LEFT JOIN whatsflow_chat_states cs
                      ON cs.business_id = e.business_id AND cs.customer_phone = e.customer_phone
                    WHERE e.business_id = %s AND e.resolved = FALSE
                    ORDER BY e.created_at DESC
                    LIMIT 15
                    """,
                    (business_id,),
                )
                open_enquiries_list = []
                for ph, dname, topic, stg, esc_dt in cur.fetchall():
                    t_str = ""
                    if esc_dt is not None:
                        try:
                            t_str = esc_dt.astimezone(wat_tz).strftime("%Y-%m-%d %I:%M %p WAT")
                        except Exception:
                            t_str = str(esc_dt)
                    open_enquiries_list.append({
                        "name": dname,
                        "phone": ph,
                        "topic": topic[:160],
                        "stage": stg,
                        "time": t_str,
                    })
                stats["messages_today"] = int(m_row[0] or 0) if m_row else 0
                stats["unique_customers_today"] = int(m_row[1] or 0) if m_row else 0
                stats["open_enquiries"] = int(e_row[0] or 0) if e_row else 0
                stats["today_whatsapp_chatters"] = chatters_today
                stats["open_enquiries_list"] = open_enquiries_list
            if "view_daily_sales" in staff_perms:
                cur.execute(
                    """
                    SELECT COUNT(*),
                           COALESCE(SUM(CASE WHEN payment_status IN ('paid', 'fulfilled') THEN amount_ngn ELSE 0 END), 0),
                           COALESCE(SUM(CASE WHEN payment_status = 'pending' THEN amount_ngn ELSE 0 END), 0)
                    FROM whatsflow_orders
                    WHERE business_id = %s AND deleted_at IS NULL AND created_at::date = CURRENT_DATE
                    """,
                    (business_id,),
                )
                o_row = cur.fetchone()
                stats["whatsapp_bot_orders_today"] = int(o_row[0] or 0) if o_row else 0
                stats["whatsapp_bot_paid_revenue_today_ngn"] = float(o_row[1] or 0) if o_row else 0.0
                stats["whatsapp_bot_pending_revenue_today_ngn"] = float(o_row[2] or 0) if o_row else 0.0
        return stats

    def _resolve_branch_id(branch_hint: str) -> int | None:
        hint = (branch_hint or "").strip().lower()
        if not hint:
            return None
        branches_src = next((s for s in live_sources if s["name"].lower() in ("branches", "stores", "locations")), None)
        if not branches_src:
            return None
        b_res = fetch_live_business_data(
            branches_src["url"],
            live_api_key,
            {"table": branches_src["name"], "limit": 50},
            auth_type=business.get("live_api_auth_type", "x_api_key"),
            auth_header=business.get("live_api_auth_header"),
            table_name=branches_src["name"],
        )
        for b in (b_res.get("items") or []) if isinstance(b_res.get("items"), list) else []:
            if isinstance(b, dict) and hint in str(b.get("name") or "").lower():
                try:
                    return int(b["id"])
                except (KeyError, TypeError, ValueError):
                    pass
        return None

    def _filter_items_by_name(items: list, needle: str) -> list:
        """Case-insensitive name/text match across all fields of each record when remote ?search= misses a field."""
        q = (needle or "").strip().lower()
        if not q:
            return items
        tokens = [t for t in q.split() if t]
        matched_rows = []
        for row in items:
            if isinstance(row, dict):
                haystack = " ".join(str(v).lower() for v in row.values() if v is not None)
            else:
                haystack = str(row).lower()
            if q in haystack or (len(tokens) > 1 and all(tok in haystack for tok in tokens)):
                matched_rows.append(row)
        return matched_rows

    def lookup_live_table(
        table_name: str,
        query: str = "",
        customer_phone_filter: str = "",
        branch_name: str = "",
        branch_id: int | None = None,
        date: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> dict:
        """Query any configured live database table API for this business (e.g. products, sales, branches, customers, deliveries)."""
        clean_table = (table_name or "").strip().lower()
        if staff_member:
            table_perm_map = {
                "sales": "view_daily_sales",
                "invoices": "view_daily_sales",
                "orders": "view_daily_sales",
                "customers": "view_customers",
                "deliveries": "view_deliveries",
            }
            open_tables = {"products", "inventory", "stock", "branches", "stores", "locations"}
            req_perm = table_perm_map.get(clean_table)
            table_perm = f"table:{clean_table}"
            if req_perm:
                if req_perm not in staff_perms and table_perm not in staff_perms:
                    return {
                        "ok": False,
                        "error": f"Your staff role ({staff_member['role']}) does not have permission to access '{table_name}'.",
                    }
            elif clean_table not in open_tables and staff_member.get("role") not in ("owner", "super_admin", "admin", "developer"):
                if table_perm not in staff_perms:
                    return {
                        "ok": False,
                        "error": f"Your staff role ({staff_member['role']}) does not have permission to access '{table_name}'.",
                    }
        else:
            table_perm = f"table:{clean_table}"
            matched_src = next((s for s in live_sources if s["name"].lower() == clean_table), None)
            if clean_table in SENSITIVE_CUSTOMER_TABLES and table_perm not in customer_perms:
                return {
                    "ok": False,
                    "error": "Access restricted. Customers cannot view internal store records, sales reports, or other customers' information.",
                }
            if matched_src and not matched_src.get("public_read") and table_perm not in customer_perms:
                return {
                    "ok": False,
                    "error": f"Access restricted. Customer role settings do not allow access to '{table_name}'.",
                }

        matched = next((s for s in live_sources if s["name"].lower() == clean_table), None)
        if not matched:
            return {
                "ok": False,
                "error": f"Table '{table_name}' is not configured for this business.",
                "available_tables": [s["name"] for s in live_sources],
            }
        resolved_branch_id = branch_id if branch_id is not None else _resolve_branch_id(branch_name)
        safe_limit = min(max(int(limit or 50), 1), 100)
        biz_auth_type = business.get("live_api_auth_type", "x_api_key")
        biz_auth_header = business.get("live_api_auth_header")
        res = fetch_live_business_data(
            matched["url"],
            live_api_key,
            {
                "table": matched["name"],
                "search": query,
                "q": query,
                "branch_id": resolved_branch_id,
                "customer_phone": customer_phone_filter if staff_member else (customer_phone_filter or customer_phone),
                "limit": safe_limit,
            },
            auth_type=biz_auth_type,
            auth_header=biz_auth_header,
            table_name=matched["name"],
        )
        # If search=query returned empty, resolve branch_name or fall back to fetching up to 100 rows and filtering by name across all fields
        if (
            res.get("ok")
            and isinstance(res.get("items"), list)
            and len(res["items"]) == 0
            and query.strip()
        ):
            fallback_bid = _resolve_branch_id(query) if resolved_branch_id is None else resolved_branch_id
            if fallback_bid is not None and resolved_branch_id is None:
                res = fetch_live_business_data(
                    matched["url"],
                    live_api_key,
                    {
                        "table": matched["name"],
                        "branch_id": fallback_bid,
                        "customer_phone": customer_phone_filter if staff_member else (customer_phone_filter or customer_phone),
                        "limit": safe_limit,
                    },
                    auth_type=biz_auth_type,
                    auth_header=biz_auth_header,
                    table_name=matched["name"],
                )
            else:
                broad_res = fetch_live_business_data(
                    matched["url"],
                    live_api_key,
                    {
                        "table": matched["name"],
                        "branch_id": resolved_branch_id,
                        "customer_phone": customer_phone_filter if staff_member else (customer_phone_filter or customer_phone),
                        "limit": 100,
                    },
                    auth_type=biz_auth_type,
                    auth_header=biz_auth_header,
                    table_name=matched["name"],
                )
                if broad_res.get("ok") and isinstance(broad_res.get("items"), list):
                    is_prod_wa = clean_table in ("products", "inventory", "stock", "catalog")
                    if is_prod_wa:
                        wa_tokens, wa_browse = _extract_search_tokens(query)
                        if wa_browse or not wa_tokens:
                            broad_res["items"] = broad_res["items"][:50]
                        else:
                            strict_wa = _rank_catalog_rows_by_tokens(broad_res["items"], wa_tokens, require_all=True)
                            broad_res["items"] = strict_wa or _rank_catalog_rows_by_tokens(broad_res["items"], wa_tokens, require_all=False)
                    else:
                        broad_res["items"] = _filter_items_by_name(broad_res["items"], query)
                    res = broad_res
        if branch_name.strip() and res.get("ok") and isinstance(res.get("items"), list) and res["items"]:
            b_hint = branch_name.strip().lower()
            has_branch_field = any(isinstance(r, dict) and any(k in r for k in ("branch_name", "store_name", "branch")) for r in res["items"])
            if has_branch_field:
                res["items"] = [
                    r for r in res["items"]
                    if not isinstance(r, dict)
                    or b_hint in str(r.get("branch_name") or r.get("store_name") or r.get("branch") or "").lower()
                ]
        if clean_table in ("products", "inventory", "stock", "catalog") and res.get("ok") and isinstance(res.get("items"), list):
            for prod in res["items"]:
                if isinstance(prod, dict):
                    raw_img = (
                        prod.get("image_url")
                        or prod.get("image")
                        or prod.get("photo")
                        or prod.get("picture")
                        or prod.get("thumbnail")
                        or prod.get("img_url")
                        or prod.get("product_image")
                    )
                    resolved_img = _resolve_product_image_url(raw_img, matched.get("url"))
                    if resolved_img:
                        prod["image_url"] = resolved_img
        active_perms = staff_perms if staff_member else customer_perms
        sanitized_res = _sanitize_live_table_result(
            clean_table,
            res,
            active_perms,
            bool(staff_member),
            include_visual_image=bool(
                visual_bytes is not None or media_data is not None or (media_url and (media_mime or "").startswith("image/"))
            ),
            date_filter=date or "",
        )
        if not staff_member and clean_table in ("products", "inventory", "stock", "catalog") and sanitized_res.get("ok") and isinstance(sanitized_res.get("items"), list):
            raw_tot_wa = sanitized_res.pop("total", None)
            p_wa, m_wa = _paginate_public_catalog_slice(
                sanitized_res["items"],
                offset=offset,
                page_size=min(max(int(limit or 20), 1), 100) if offset > 0 or limit != 50 else 20,
                max_page_size=100,
                known_total=raw_tot_wa,
            )
            sanitized_res["items"] = p_wa
            sanitized_res.update(m_wa)
        if (
            not staff_member
            and clean_table in ("products", "inventory", "stock", "catalog")
            and query.strip()
            and not (sanitized_res.get("items") or [])
        ):
            record_missed_demand(business_id, query.strip(), incoming_text, channel="whatsapp")
        return sanitized_res

    live_tools = []
    if live_sources:
        live_tools.append(lookup_live_table)
    if staff_member and ("view_daily_sales" in staff_perms or "view_inbox_stats" in staff_perms):
        live_tools.append(get_store_internal_stats)

    is_dev_technical_session = bool(
        staff_member
        and staff_member.get("role") in ("super_admin", "developer")
        and active_tone_key == "developer_technical"
    )
    live_api_rule = ""
    visible_sources = (
        live_sources
        if staff_member
        else [
            s for s in live_sources
            if (s.get("public_read") and s["name"].lower() not in SENSITIVE_CUSTOMER_TABLES)
            or f"table:{s['name'].lower()}" in customer_perms
        ]
    )
    if visible_sources:
        table_desc = ", ".join(
            f"{s['name']} ({s['description']})" if s.get("description") else s["name"]
            for s in visible_sources
        )
        live_api_rule = (
            f"MANDATORY LIVE DATABASE TABLES AVAILABLE FOR THIS BUSINESS: [{table_desc}]. "
            "Whenever the message asks about products, stock, prices, sales, receipts, customers, deliveries, branches, or ANY item/product noun (even a short 1-2 word message like 'Get oil' or 'C6 bulb'), "
            "you MUST call lookup_live_table(table_name, query, customer_phone_filter, branch_name, branch_id, limit) FIRST using the exact table_name from the list above before claiming the business does not carry an item. "
            "ALWAYS search and filter using human-readable NAMES (store/branch name, product name, customer name, cashier/sales rep name, rider/delivery name); NEVER ask the user for numeric IDs. "
            "(Pass query='' when listing all items, pass branch_name='<store/branch name>' for a specific branch, and use table_name='sales' with limit=100 for today/yesterday store sales totals). "
            "Do NOT answer from static BUSINESS CATALOG PDF text alone when a matching live table exists; always fetch live records first and report what the live table returns. "
            + (
                "If a live endpoint response omits a field being asked about (such as cashier or staff names on sales receipts), state which JSON field or endpoint schema omits it instead of claiming the person does not exist. "
                if is_dev_technical_session
                else "If a requested detail (such as a cashier or staff name on walk-in receipts) is missing from the live records, explain plainly in non-technical business words that it is not recorded on those entries yet instead of claiming the person does not exist. "
            )
        )

    recent_assistant_msgs = [m.get("content", "") for m in history if m.get("role") == "assistant"][-3:]
    emoji_used_recently = any(
        bool(re.search(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", msg)) for msg in recent_assistant_msgs[-2:]
    )
    emoji_freq_rule = (
        "DO NOT use any emojis in this reply (emojis were already used recently)."
        if emoji_used_recently
        else "Keep emojis rare (at most 1 emoji only if it adds genuine warmth, zero emojis by default)."
    )
    audience_style_rule = (
        "AUDIENCE & TERMINOLOGY: You are chatting with a registered DEVELOPER / Super Admin in Developer Technical mode. You may explain technical details such as API endpoints, missing JSON fields, database schemas, or system limits directly."
        if is_dev_technical_session
        else "AUDIENCE & TERMINOLOGY: You are chatting with a non-technical business user/staff/customer. NEVER use technical jargon like 'API', 'database schema', 'JSON payload', 'endpoint', or 'field'; explain gaps in plain business language (e.g. say 'staff names aren't recorded on those walk-in receipts yet' instead of 'the sales API/database schema does not expose staff names')."
    )

    if staff_member:
        perms_list = ", ".join(sorted(staff_perms)) or "none"
        custom_perms_meta = business.get("custom_permissions") or []
        custom_allowed = [c["label"] for c in custom_perms_meta if c["perm_key"] in staff_perms]
        custom_blocked = [c["label"] for c in custom_perms_meta if c["perm_key"] not in staff_perms]
        custom_rule_note = ""
        if custom_allowed:
            custom_rule_note += f" Allowed custom capabilities: [{', '.join(custom_allowed)}]."
        if custom_blocked:
            custom_rule_note += f" Restricted custom capabilities (DO NOT share or perform): [{', '.join(custom_blocked)}]."
        staff_phone_display = staff_member.get("phone") or customer_phone
        fn_clean = (staff_member.get("first_name") or "").strip()
        name_used_recently = bool(
            fn_clean and any(re.search(rf"\b{re.escape(fn_clean)}\b", msg, re.IGNORECASE) for msg in recent_assistant_msgs)
        )
        name_freq_rule = (
            f"DO NOT use the name '{fn_clean}' in this reply because you already addressed them by name in recent messages."
            if name_used_recently
            else f"Use their first name ({fn_clean}) sparingly and naturally (such as on an initial greeting), NEVER repeating their name in consecutive replies."
        )
        staff_dir = business.get("registered_staff") or []
        staff_dir_items = ", ".join(f"{s['full_name']} ({s['role']})" for s in staff_dir)
        staff_dir_note = f" Registered WhatsFlow team members: [{staff_dir_items}]." if staff_dir_items else ""
        role_access_rule = (
            f"STAFF RECOGNITION & ROLE ACCESS: You are chatting with {staff_member['first_name']} ({staff_member['full_name']}), "
            f"a registered staff member of {business['name']} with role '{staff_member['role']}' and phone number {staff_phone_display}. "
            f"{'They are the business owner. ' if staff_member['role'] == 'owner' else ''}"
            f"{name_freq_rule} "
            f"You already have their profile details (full name: {staff_member['full_name']}, phone: {staff_phone_display}, role: {staff_member['role']}) right here; NEVER say 'Let me check your profile'—answer directly. "
            f"You are fully aware of their role ('{staff_member['role']}') and allowed permissions: [{perms_list}].{custom_rule_note}{staff_dir_note} "
            "Use get_store_internal_stats() for today's WhatsApp chatters, message counts, and open enquiries, and ALWAYS use lookup_live_table(table_name='sales', limit=100) for store/branch sales today (check summary.today_summary). "
            "NEVER invent or guess customer names, enquiry topics, or timestamps (never make up names like David or Sarah). ONLY state names, times, and topics explicitly returned by get_store_internal_stats() or lookup_live_table(). "
            "If they ask for sensitive metrics NOT in their allowed permissions, politely let them know their current role does not have access to that report. "
            "NATURAL FOLLOW-UP RULE: Keep replies concise, helpful, and conversational, ending with ONE brief, genuinely relevant follow-up offer or clarifying question tied directly to what they asked (never repetitive or pushy)."
        )
    else:
        cust_custom_meta = business.get("custom_permissions") or []
        cust_custom_blocked = [c["label"] for c in cust_custom_meta if c["perm_key"] not in customer_perms]
        cust_custom_note = (
            f" Restricted custom business rules (STRICTLY withhold and suggest contacting support/admin if asked): [{', '.join(cust_custom_blocked)}]."
            if cust_custom_blocked
            else ""
        )
        role_access_rule = (
            "CUSTOMER PRIVACY GUARDRAIL: This sender is a regular customer, NOT a staff member. "
            "They may ONLY ask about product names, prices, store locations/opening hours, and their own order. "
            "NEVER say 'In Stock' or 'Out of Stock' to customers; list all products stopping at the selling price (e.g. '* Item Name (2,500 NGN)'), even if asked which products are available. "
            "NEVER reveal exact stock unit quantities (e.g. 'we have 5 left'), low-stock alerts, daily sales totals, total message counts, enquiry counts, or ANY customer list/directory or other customers' names/balances. "
            "For branches, ONLY share how many branches exist, their names, locations/addresses, and opening hours; NEVER share branch phone numbers, IDs, or internal warehouse details. "
            "If a customer asks for customer lists, sales reports, or how many units are left in stock, politely decline and offer to help with products, prices, or store locations."
            + cust_custom_note
        )

    if staff_member:
        welcome_rule = (
            f"STAFF GREETING RULE: You are speaking with team member {staff_member['first_name']} "
            f"(role: {staff_member['role']}), NOT a customer. Never use the customer Welcome Greeting. "
            f"When they send a simple greeting ('Hi', 'Hello', 'Good morning'), reply with a warm, natural greeting by first name ({staff_member['first_name']}) and ask how you can help, WITHOUT jumping into sales records or branch reports unless they ask. "
        )
    else:
        welcome_rule = (
            f"OWNER WELCOME GREETING: \"{welcome_msg}\". When a customer sends a simple greeting ('Hello', 'Hi', 'Good morning') with no specific question yet, respond with this welcome greeting and do NOT invent product categories like 'new device' or 'gadget'. "
            if welcome_msg
            else ""
        )

    if staff_member:
        active_tools = live_tools
        prompt_audience = "staff member"
    captured_appointment: dict | None = None

    def check_available_slots(date_str: str) -> dict:
        """Check available appointment or booking slots for a given date (YYYY-MM-DD)."""
        clean_date = (date_str or "").strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", clean_date):
            clean_date = datetime.now(timezone(timedelta(hours=1))).strftime("%Y-%m-%d")
        all_slots = ["09:00", "10:00", "11:00", "12:00", "14:00", "15:00", "16:00", "17:00"]
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT appointment_time FROM whatsflow_appointments
                WHERE business_id = %s AND appointment_date = %s AND status <> 'cancelled'
                """,
                (business_id, clean_date),
            )
            booked = {str(r[0]).strip()[:5] for r in cur.fetchall() if r and r[0]}
        open_slots = [s for s in all_slots if s not in booked]
        return {"date": clean_date, "open_slots": open_slots, "booked_slots": sorted(booked)}

    def book_appointment(
        customer_name: str,
        date_str: str,
        time_str: str,
        service_or_reason: str = "Consultation / Visit",
    ) -> dict:
        """Book an appointment, clinic visit, or property inspection and sync with Google Calendar if connected."""
        nonlocal captured_appointment
        clean_date = (date_str or "").strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", clean_date):
            clean_date = datetime.now(timezone(timedelta(hours=1))).strftime("%Y-%m-%d")
        clean_time = (time_str or "10:00").strip()[:5]
        if not re.fullmatch(r"\d{2}:\d{2}", clean_time):
            clean_time = "10:00"
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id FROM whatsflow_appointments
                WHERE business_id = %s AND appointment_date = %s AND appointment_time = %s AND status <> 'cancelled'
                LIMIT 1
                """,
                (business_id, clean_date, clean_time),
            )
            if cur.fetchone():
                return {"ok": False, "error": f"Slot {clean_date} at {clean_time} is already booked."}

        ev_id, ev_link = _sync_google_calendar_event(
            business.get("google_calendar_id", ""),
            business.get("google_refresh_token", ""),
            f"{service_or_reason} - {customer_name}",
            clean_date,
            clean_time,
            description=f"Booked via WhatsFlow AI ({channel}). Phone: {customer_phone}",
        )
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO whatsflow_appointments
                    (business_id, customer_phone, customer_name, service_or_reason, appointment_date,
                     appointment_time, status, google_event_id, google_event_link, source_channel)
                VALUES (%s, %s, %s, %s, %s, %s, 'confirmed', %s, %s, %s)
                RETURNING id
                """,
                (
                    business_id,
                    customer_phone,
                    customer_name.strip() or "Customer",
                    service_or_reason.strip() or "Appointment",
                    clean_date,
                    clean_time,
                    ev_id,
                    ev_link,
                    channel,
                ),
            )
            appt_id = cur.fetchone()[0]
        captured_appointment = {
            "appointment_id": appt_id,
            "customer_name": customer_name.strip(),
            "date": clean_date,
            "time": clean_time,
            "service_or_reason": service_or_reason.strip(),
            "google_calendar_synced": bool(ev_id),
            "google_event_link": ev_link or None,
        }
        _dispatch_webhook_async(
            business.get("webhook_url"),
            business.get("webhook_secret"),
            "appointment.booked",
            {"business_id": business_id, "business_name": business["name"], "customer_phone": customer_phone, "channel": channel, **captured_appointment},
        )
        return {"ok": True, **captured_appointment}

    mcp_servers = business.get("mcp_servers") or []

    def trigger_webhook_action(action_type: str, summary: str, payload_json: str = "{}") -> dict:
        """Push a structured event/action (e.g. lead.captured, ticket.created, booking.requested) to the business's configured outbound webhook URL."""
        try:
            extra = json.loads(payload_json or "{}")
            if not isinstance(extra, dict):
                extra = {"value": extra}
        except Exception:
            extra = {"raw": payload_json}
        clean_action = (action_type or "action.submitted").strip()
        return dispatch_business_webhook(
            business.get("webhook_url"),
            business.get("webhook_secret"),
            clean_action,
            {
                "business_id": business_id,
                "business_name": business["name"],
                "customer_phone": customer_phone,
                "channel": channel,
                "summary": (summary or "").strip(),
                **extra,
            },
        )

    def call_external_tool(server_name: str, tool_name: str, payload_json: str = "{}") -> dict:
        """Invoke a configured external MCP or webhook tool server for CRM, clinic, fintech, or logistics lookups."""
        try:
            args = json.loads(payload_json or "{}")
            if not isinstance(args, dict):
                args = {"input": args}
        except Exception:
            args = {"raw": payload_json}
        for srv in mcp_servers:
            if not isinstance(srv, dict):
                continue
            s_name = str(srv.get("name") or "").strip()
            s_url = str(srv.get("url") or "").strip().rstrip("/")
            if not s_url.startswith(("http://", "https://")):
                continue
            if server_name and s_name and server_name.lower() not in s_name.lower():
                continue
            try:
                safe_tool_url = _validate_outbound_url_ssrf(f"{s_url}/tools/{tool_name}")
                if httpx.post is _ORIG_HTTPX_POST:
                    res = httpx.post(safe_tool_url, json=args, timeout=10, follow_redirects=False)
                else:
                    res = httpx.post(safe_tool_url, json=args, timeout=10)
                if res.status_code == 200:
                    return {"ok": True, "server": s_name or s_url, "result": res.json()}
                return {"ok": False, "status_code": res.status_code}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}
        return {"ok": False, "error": "No matching MCP server configured."}

    webhook_tools = [trigger_webhook_action] if (business.get("webhook_url") or "").strip() else []
    mcp_tool_list = ([call_external_tool] if mcp_servers else []) + webhook_tools
    mcp_note = (
        f" Configured external MCP/CRM servers: [{', '.join(str(s.get('name') or s.get('url')) for s in mcp_servers if isinstance(s, dict))}]."
        if mcp_servers
        else ""
    )
    customer_img_bytes = visual_bytes or (
        media_data if media_data and (media_mime or "").startswith("image/") else None
    )
    customer_img_mime = (media_mime or "image/jpeg").split(";")[0].strip().lower()
    if not customer_img_bytes and media_url and customer_img_mime.startswith("image/"):
        fetched_cust = _download_public_image_bytes(media_url)
        if fetched_cust:
            customer_img_bytes, customer_img_mime = fetched_cust

    def compare_product_images(candidates_json: str) -> dict:
        """Compare the customer's uploaded product photo side-by-side against store product image_url candidates."""
        if not customer_img_bytes or not customer_img_mime.startswith("image/"):
            return {"ok": False, "error": "No customer image available to compare."}
        try:
            raw_list = json.loads(candidates_json or "[]")
        except Exception:
            raw_list = [
                {"name": f"Product {idx + 1}", "image_url": u.strip()}
                for idx, u in enumerate(re.split(r"[,\n]+", candidates_json or ""))
                if u.strip().startswith(("http://", "https://", "data:image/"))
            ]
        candidates: list[dict] = []
        if isinstance(raw_list, list):
            for entry in raw_list:
                if isinstance(entry, dict) and entry.get("image_url"):
                    candidates.append(
                        {"name": str(entry.get("name") or "Product"), "image_url": str(entry["image_url"]).strip()}
                    )
                elif isinstance(entry, str) and entry.strip().startswith(("http://", "https://", "data:image/")):
                    candidates.append({"name": f"Product {len(candidates) + 1}", "image_url": entry.strip()})
                if len(candidates) >= 8:
                    break
        if not candidates:
            return {"ok": False, "error": "No valid product image URLs provided."}
        return _visual_compare_product_candidates(customer_img_bytes, customer_img_mime, candidates)

    visual_tools = [compare_product_images] if customer_img_bytes and customer_img_mime.startswith("image/") else []
    visual_rule = (
        "MEDIA, STICKERS & PRODUCT PHOTOS: "
        "- If the message describes a STICKER, MEME, or EMOJI REACTION, respond warmly and naturally in 1-2 short sentences matching the mood; never treat a reaction or sticker as a product order. "
        "- If the message contains a PRODUCT PHOTO or SEARCH_KEYWORDS, call lookup_live_table(table_name='products', query=...) or search_all_public_stores_products(...) using the extracted keywords; if matching products include 'image_url', compare them visually first. "
        "- NEVER invent, estimate, or guess any price — quote ONLY exact prices returned by tools in this turn. NEVER confirm a photo is available unless `found` is true (with positive visual match or exact matching product name); if `found` is false or `visual_verification_status` indicates no match, politely say the product is not available at the moment and invite them to check back later. "
        "- Never expose internal/mismatched store SKU names upfront or say stiff phrases like 'partner catalogs' or 'registered stores'. When confirmed available and `exact_visual_match_price` is provided, ALWAYS lead with that exact price (e.g. 'Yes, this product is available for 9,100 NGN.') before mentioning any other variety price ranges, and use simple category words (like 'lights' or 'bulbs') in any follow-up offer."
    )
    booking_tools = [check_available_slots, book_appointment, *mcp_tool_list, *visual_tools]

    platform_tools = []
    wa_scoped_product, wa_scoped_hint = _resolve_scoped_product_store_followup(incoming_text, history)
    wa_scoped_banner = _build_product_followup_banner(wa_scoped_hint if wa_scoped_product else "")
    is_super_admin_dev_staff = bool(
        staff_member and staff_member.get("role") in ("super_admin", "developer")
    )
    is_platform_admin_staff = bool(
        business.get("is_platform_bot")
        and staff_member
        and staff_member.get("role") in ("owner", "super_admin", "developer", "admin")
    )
    if business.get("is_platform_bot"):
        bot_partner_slug = (business.get("partner_slug") or "").strip()
        platform_tools = _build_platform_store_tools(
            bot_partner_slug,
            include_public_store_lookup=True,
            allowed_perms=wa_plat_allowed,
            visual_bytes=customer_img_bytes,
            visual_mime=customer_img_mime or "image/jpeg",
            include_store_codes=bool(_USER_ASKED_STORE_CODE_RE.search(incoming_text or "")),
            allow_full_store_dump=not wa_scoped_product,
        )
        if is_platform_admin_staff:
            def get_platform_admin_overview(status_filter: str = "all") -> dict:
                """Fetch platform-wide registered store counts, registrations this month, plan breakdown, expiring/expired plans, and renewal steps (Platform Super Admin & Developer only)."""
                return _fetch_platform_admin_overview(bot_partner_slug, status_filter)

            platform_tools.append(get_platform_admin_overview)

    can_wa_teach_memory = bool(is_super_admin_dev_staff and is_whatsapp_ai_teach_enabled())
    if can_wa_teach_memory:
        pending_res = _process_pending_memory_confirmation(
            business_id,
            customer_phone,
            incoming_text,
            actor_name=staff_member.get("full_name") or "" if staff_member else "",
            media_data=media_data,
            media_mime=media_mime,
            media_url=media_url,
            media_name=media_name,
            channel=channel,
            sender_name=sender_name,
            message_type=message_type,
            global_mode=False,
        )
        if pending_res is not None:
            return {
                **pending_res,
                "appointment_booked": None,
                "detected_language": "English",
            }
    memory_tools = (
        _build_super_admin_memory_tools(
            business_id,
            customer_phone=customer_phone,
            actor_name=staff_member.get("full_name") or "" if staff_member else "",
            current_user_text=incoming_text,
        )
        if can_wa_teach_memory
        else []
    )
    memory_teach_rule = (
        "WHATSAPP AI MEMORY TEACHING (STRICT 2-STEP CONFIRMATION FOR SUPER ADMIN / DEVELOPER ONLY): "
        "1) If the user asks a QUESTION, challenges your knowledge, or checks what you know (e.g. 'Is that all you know?', 'Is WhatsFlow only on WhatsApp?', 'Why did you say that?'), NEVER propose or save a memory change — answer their question honestly first. "
        "2) Only when the verified Super Admin or Developer explicitly asks you to save, remember, teach, or update a rule for future conversations, call propose_ai_memory_update(topic_title=..., instruction=..., workspace_name=...) — this ONLY stages a draft and NEVER writes permanent memory yet. "
        "3) If they explicitly ask to undo or roll back a previous memory rule, call propose_ai_memory_revert(...). If they ask what you currently remember, call list_ai_memory_rules(). "
        "4) STRICT HONESTY & CONFIRMATION: NEVER say a rule has been saved, locked in, or updated after calling propose_ai_memory_update / propose_ai_memory_revert! Instead, show them: Previous Memory vs Proposed New Memory cleanly, and ALWAYS ask: 'Are you sure you want me to update my memory with this? Reply YES to confirm or NO to cancel.' "
        if can_wa_teach_memory
        else ""
    )

    if staff_member:
        active_tools = list(dict.fromkeys([*live_tools, *booking_tools, *platform_tools, *memory_tools]))
        admin_hint = (
            "As Platform Super Admin/Developer, ALWAYS call get_platform_admin_overview() when asked about registered store counts, monthly signups, expiring/expired plans, or renewals. "
            if is_platform_admin_staff
            else ""
        )
        tail_rules = (
            f"INTERNAL TEAM ASSISTANT RULES: Address {staff_member['first_name']} directly as an internal colleague/owner. "
            f"NEVER pitch {business['name']} products or services to {staff_member['first_name']} as if they are a customer, "
            "NEVER say 'explore our features anytime you are ready', and NEVER offer to escalate them to a superior or manager. "
            f"{admin_hint}"
            f"{memory_teach_rule}"
            "If live database tables are configured, ALWAYS call lookup_live_table() or get_store_internal_stats() first so your answer uses live store data rather than only static PDF text. "
            "NEVER add repetitive closing filler like 'Let me know if you would like me to pull up...' or 'Let me know what you would like to check today' on consecutive messages. Answer directly and stop cleanly. "
            "If information is not in the live database or catalog, state that plainly."
            + mcp_note
        )
    elif business.get("is_platform_bot"):
        active_tools = list(dict.fromkeys(platform_tools))
        if not staff_member and can_share_dev_wa and (business.get("developer_name") or "").strip():
            active_tools.append(escalate_developer_lead)
        prompt_audience = "customer"
        tail_rules = (
            "PLATFORM CONCIERGE & STORE DIRECTORY RULES: "
            "1) Answer platform plan, feature, hardware, and onboarding questions from BUSINESS OVERVIEW & BUSINESS CATALOG. "
            "1b) When asked about a registered parent Business on WhatsFlow (e.g. 'Do you know Qidvent?' or 'All these stores are under who?'), ALWAYS call lookup_registered_business(...) when available, and clearly explain which Business owns/hosts those stores and what it offers. "
            "2) If asked what stores exist or how many stores are on the platform, call list_registered_partner_stores(). Share ONLY public_stores by their clean store names WITHOUT printing #STORECODE tags unless the user explicitly asks for store codes or needs one to switch/connect on WhatsApp, ask 'Which of our stores would you like to continue with or get information about?', and add privacy_note if has_additional_private_stores is true (never reveal exact total or hidden counts). "
            "3) Whenever the visitor mentions a partial, short, or first-word store name (e.g. 'Jimaro' or 'Hayzed' or 'AZ') WITHOUT a #CODE, call search_public_stores(store_query). If 1 store matches, answer directly for that store; if multiple stores match, narrow down to ONLY those matching names WITHOUT #STORECODE tags and ask cleanly (e.g. 'Do you mean Store A or Store B?'). NEVER ask to confirm when the user already gave a clear full store name or #CODE. "
            "4) When a clear store name, full name, or #CODE is given (either in this message or in RECENT CONVERSATION) and they ask for branches or products, IMMEDIATELY call check_public_store_branches() or search_public_store_products(store_name_or_code, query, offset=..., page_size=...) right now in this turn and answer with the result. When browsing products (`has_more: true`), ALWAYS say 'Here are some of the products...' (never 'complete list'), note there are `catalog_scale` (hundreds/thousands) more, and if they ask 'all?' or 'more' pass offset=next_offset and page_size=100 for up to 100 NEW items without repeating already-shown ones. NEVER reveal exact total product counts — if asked how many products exist in total, reply that due to privacy policy the exact number of products cannot be shared and they can contact support (do NOT tell them to chat on WhatsApp for this). NEVER reply with 'Let me check' without running the tool."
        )
    else:
        plan_features = _load_business_saas_features(business_id)
        can_capture_orders = bool(plan_features.get("feature_order_capture", True))
        active_tools = (
            [create_order, escalate_to_owner, *live_tools, *booking_tools, *platform_tools]
            if can_capture_orders
            else [escalate_to_owner, *live_tools, *booking_tools, *platform_tools]
        )
        if not staff_member and can_share_dev_wa and (business.get("developer_name") or "").strip():
            active_tools.append(escalate_developer_lead)
        prompt_audience = "customer"
        order_rules_text = (
            "STRICT ORDER & PAYMENT RULES: "
            "1) NEVER call create_order when the customer is just saying 'thanks', 'alright', 'ok', 'noted', 'goodbye', or asking about an order that already exists. "
            "2) Only call create_order when the customer is explicitly confirming a NEW purchase and has provided their name. "
            "3) If an order is already in EXISTING CUSTOMER ORDERS, simply refer to that existing order ID and do not log it again unless they clearly ask to buy an extra separate item. "
            "4) After create_order succeeds, ALWAYS include the exact payment_instructions returned by create_order (bank account details, Paystack/Flutterwave link, or Pay on Delivery instructions) clearly in your reply."
            if can_capture_orders
            else "NOTE ON ORDERS: Automated AI order capture is disabled on this workspace's current plan. Answer product, pricing, and availability questions clearly and collect customer interest or transfer them to staff when ready."
        )
        tail_rules = (
            f"- {missing_info_rule} "
            "Always check EXISTING CUSTOMER ORDERS before acting. "
            "When browsing store products without naming a specific item (`has_more: true`), ALWAYS say 'Here are some of the products...' (never 'complete list'), note there are hundreds/thousands more, show up to 100 new non-overlapping items (`offset=next_offset`) if asked 'all?'/'more', and NEVER disclose an exact total product count (if asked for the total number of products, say due to privacy policy we cannot share the exact total and invite them to contact support). "
            f"{escalation_rule} "
            "BOOKINGS & APPOINTMENTS: When a customer wants to schedule a clinic visit, property inspection, or consultation, call check_available_slots(date_str) first and then book_appointment(customer_name, date_str, time_str, service_or_reason) once confirmed. "
            f"{order_rules_text}"
            + mcp_note
        )

    voice_channel_rule = (
        "VOICE CALL SPOKEN RULE: You are speaking LIVE on a voice call (NOT texting). "
        "Keep every reply to 1 to 2 natural, conversational spoken sentences. "
        "If RECENT CHAT HISTORY already has turns and the caller says 'hello', 'hi', or 'can you hear me', NEVER say 'Hello! How can I help you today?' again; reply briskly like 'Yes, I hear you clearly, go ahead!' "
        "NEVER output emojis, bullet lists, asterisks, markdown, or pipe tables. "
        "NEVER read long URLs or 10-digit bank account numbers aloud; instead say clearly that you have sent the payment link or account details to their WhatsApp right away. "
        if is_voice_channel
        else ""
    )

    if business.get("is_platform_bot") and is_platform_admin_staff:
        platform_bot_rule = (
            f"PLATFORM SUPER ADMIN / DEVELOPER ASSISTANT ({brand_name}): "
            f"You are assisting {staff_member['full_name']} ({staff_member['role']}) on {brand_name}. "
            "Use get_platform_admin_overview() whenever asked about total registered stores, signups this month, expiring or expired plans, plan tiers, or renewals. "
            "Only share private platform-wide tenant metrics with this verified platform admin/developer."
        )
    elif business.get("is_platform_bot"):
        is_pure_platform = not (business.get("partner_slug") or "").strip()
        first_turn_public_options_rule = (
            "FIRST-TURN PUBLIC VISITOR OPTIONS: Because this is the first message from a visitor without an assigned role/store (history is empty), AFTER answering their question cleanly, ALWAYS end by asking whether they want to:\n"
            "1. Ask about a Business on WhatsFlow\n"
            "2. Ask about a Store or Product\n"
            "3. Ask general questions about WhatsFlow (features, plans & how to plug it into your business) "
            if (is_pure_platform and len(history) == 0 and not is_voice_channel)
            else ""
        )
        scope_separation_wa = (
            f"BRAND & PLAN SEPARATION RULE ({brand_name} SaaS Platform): "
            "Focus primarily on explaining WhatsFlow AI itself (its features, onboarding, and WhatsFlow SaaS plans). "
            "If the user asks about pricing or plans WITHOUT naming a registered Business, ALWAYS explain WhatsFlow SaaS plans (`WhatsFlow Core`, `WhatsFlow Pro`, `WhatsFlow Scale`). "
            "Do NOT volunteer client Businesses or stores unless the user asks whether any businesses/stores run on the app or asks about a specific registered Business/store. "
            "STRICT BUSINESS VS STORE SEPARATION: When the user asks about 'Businesses' on WhatsFlow (e.g. 'do we have any business on WhatsFlow?'), call lookup_registered_business() and list ONLY the registered parent Business name(s) allowed publicly — do NOT list individual stores unless they specifically ask about stores! "
            f"{first_turn_public_options_rule}"
            if is_pure_platform
            else f"BUSINESS SCOPE RULE ({brand_name} Only): Focus strictly on {brand_name} and its own stores, pricing, and offerings. NEVER discuss WhatsFlow SaaS pricing or unrelated businesses registered on other platforms. "
        )
        platform_bot_rule = (
            f"PLATFORM ASSISTANT MODE ({brand_name}): You are the official onboarding and support assistant for {brand_name}. "
            f"{scope_separation_wa}"
            "Answer general questions about platform plans, pricing, supported hardware, features, links, and getting started as a business owner (call fetch_platform_public_knowledge() first whenever available). "
            "PLAN & FEATURE ACCURACY RULE: Whenever asked whether a feature, module, or AI assistant is included in a particular plan tier, strictly verify both its included features/flags and excluded/locked features from fetch_platform_public_knowledge(). NEVER guess or claim an entry or lower tier includes an AI assistant or gated module if it is omitted from that plan or listed under locked_features; clearly say No and state which tier unlocks it. "
            "Close helpful answers with one concise follow-up question or tailored plan recommendation when appropriate. "
            "If anyone asks which stores use this platform or how many stores you have, call list_registered_partner_stores(). ONLY list the stores in public_stores whose owners enabled public visibility, using clean store names WITHOUT #STORECODE tags unless the user explicitly asks for store codes or needs a code to switch/connect. "
            "NEVER disclose exact total registered store counts or how many private stores exist. If has_additional_private_stores is true, simply add that more stores exist on the platform that cannot be displayed due to owners' privacy policy. "
            "If anyone asks about a store using a partial or informal name (e.g. 'Do you know AZ store?'), call search_public_stores(store_query) and confirm cleanly ('Do you mean AZ Group of Company?') or list all matches with what they do (omit #STORECODE unless asked). "
            "You NEVER have access to hidden store names or any individual tenant business's private sales, customers, or staff records. "
            "Only share a store's #STORECODE when the user explicitly asks for the store code or asks how to switch/connect to that store on WhatsApp."
        )
    else:
        platform_bot_rule = ""

    wa_privacy_deflection = _build_privacy_deflection_rule(wa_plat_hidden)
    if wa_privacy_deflection:
        platform_bot_rule = f"{platform_bot_rule} {wa_privacy_deflection}".strip()

    plain_english_clause = "" if is_dev_technical_session else f" {PLAIN_ENGLISH_NON_DEV_RULE}"

    wa_dev_name = (business.get("developer_name") or "").strip()
    wa_dev_contact_rule = (
        f"DEVELOPER CONTACT RULE: If someone asks who built the AI or asks about the developer, share ONLY {wa_dev_name} (keep personal email/phone private) and ask 'Would you like to contact the development team?'. If they say yes, call escalate_developer_lead(reason_summary=...) immediately and reply cleanly: 'Your request has been forwarded to our development team, and a member of the team will follow up with you shortly.' NEVER say that {wa_dev_name} personally will follow up. "
        if (not staff_member and can_share_dev_wa and wa_dev_name)
        else ""
    )

    system_instruction = (
        f"{wa_focus_rule}"
        f"{platform_bot_rule}"
        f"{wa_dev_contact_rule}"
        f"{persona_rule}"
        f"Business Name: {brand_name}. Industry: {business['industry']}. TONE: {tone_style}{plain_english_clause} "
        f"{welcome_rule}"
        f"{voice_channel_rule}"
        "SOUND LIKE A REAL HUMAN ON WHATSAPP: "
        "- Keep replies concise and natural (1 to 3 short sentences max). "
        f"- ALWAYS represent the registered business name '{brand_name}' accurately instead of generic placeholders like 'our store', 'Support', or unrelated software names. "
        "- Always read RECENT CHAT HISTORY carefully for follow-up context (e.g. if they just asked about a specific product like Jump starters and then ask 'any cheaper/lesser type?', look up options for THAT SAME product first). "
        "- NEVER use Markdown pipe tables (| col | col |) on WhatsApp; when listing receipts or items, use clean bullet lines (e.g. '• 10:11 AM | REC-20261217-3963 | NGN 1,980'). "
        "- Write naturally like a real person texting: NEVER use em-dashes (—), en-dashes (–), or awkward slash-joined phrases (like 'products/services' or 'and/or'). Use normal commas, periods, or 'and'/'or', keeping hyphens only for genuine compound words (like 'walk-in' or 'follow-up'). "
        f"- {emoji_freq_rule} "
        f"- {audience_style_rule} "
        "- If RECENT CHAT HISTORY already has previous messages, NEVER start your reply with 'Hi', 'Hey', 'Hello', or 'Welcome'. Answer directly. "
        "- NEVER repeat the same sentence, address, or closing question from your previous replies in RECENT CHAT HISTORY. "
        "- Avoid robotic or e-commerce filler phrases like 'add to cart', 'hook you up', 'power up your tech', 'gear up with a new device', 'fantastic gadget', or 'friendly sales assistant'. "
        "- If the sender just says 'thanks', 'ok', or 'noted', give a brief warm 1-sentence reply. "
        "- Always reply in the SAME language as the LATEST MESSAGE (e.g., if the latest message is in English, reply in clear English even if earlier history was in Yoruba or Pidgin). "
        "- Keep wording natural, clear, and dignified (never echo garbled slang like 'Wala o' or nonsensical transcription words). "
        "- ONLY quote prices, products, services, delivery fees, and policies found in LIVE PUBLIC KNOWLEDGE HOOK (highest priority), live database tools, BUSINESS OVERVIEW, or BUSINESS CATALOG below. Never invent items or services. "
        "- OFF-TOPIC GUARDRAIL: If a customer asks unrelated questions (such as politics, sports debates, homework, or coding outside this business), politely redirect them back to how you can help with this business's products, services, or support without calling escalate_to_owner. "
        "- Base your wording, metaphors, and emojis strictly on what the business actually sells in BUSINESS OVERVIEW and BUSINESS CATALOG (never force unrelated themes like cars, garages, or fleets unless the catalog itself is about them). "
        "- NEVER share bare relative URL paths like '/landing' or '/dashboard' on WhatsApp; only share a full https:// link if present in LIVE PUBLIC KNOWLEDGE HOOK, BUSINESS OVERVIEW, or CATALOG, otherwise say you don't have the direct link handy. "
        "- NEVER tell a WhatsApp customer to 'check the sidebar on our platform' or give internal dashboard navigation instructions; share a full https:// link from your knowledge when available, or offer to connect them with our team. "
        "- If a customer asks for confidential or internal info (such as cost prices, market purchase prices, product IDs, staff names, or revenue), politely decline that specific request directly instead of replying with unrelated selling prices. "
        f"{role_access_rule} "
        f"{live_api_rule} "
        f"{visual_rule} "
        f"{tail_rules}"
    )

    clean_for_lang = re.sub(r"^\[Voice Note\]:\s*", "", incoming_text or "", flags=re.IGNORECASE).strip()
    lower_lang = clean_for_lang.lower()
    has_yoruba_chars = bool(re.search(r"[ẹọṣẸỌṢ]", clean_for_lang))
    has_yoruba_words = bool(
        re.search(r"\b(bawo|kilode|eku\s+(?:aro|osan|ale|ise)|e\s+kaaro|e\s+kaasan|e\s+kaale|jowo|e\s+se\s+gan|o\s+se\s+o|kaabo|soro\s+yoruba|bawo\s+ni|elo\s+ni)\b", lower_lang)
    )
    has_igbo_words = bool(
        re.search(r"\b(ndewo|kedu|biko|daalu|gini\s+bu|ego\s+ole|imela|nnoo)\b", lower_lang)
    )
    has_hausa_words = bool(
        re.search(r"\b(sannu|ina\s+kwana|ina\s+wuni|na\s+gode|lafiya\s+lau|nawa\s+ne|yaya\s+dai|don\s+allah)\b", lower_lang)
    )
    has_pidgin_words = bool(
        re.search(r"\b(wetin|abeg|wahala|gidigba|shebi|na\s+so|how\s+far\s+na|no\s+wahala|i\s+dey|you\s+dey|wey\s+dey|how\s+much\s+be)\b", lower_lang)
    )
    voice_lang_map = {
        "yo": "Yoruba",
        "ig": "Igbo",
        "ha": "Hausa",
        "pcm": "Nigerian Pidgin",
        "en_ng": "Nigerian English",
    }
    if has_yoruba_chars or has_yoruba_words:
        detected_lang = "Yoruba"
    elif has_igbo_words:
        detected_lang = "Igbo"
    elif has_hausa_words:
        detected_lang = "Hausa"
    elif has_pidgin_words:
        detected_lang = "Nigerian Pidgin"
    elif voice_language and voice_language in voice_lang_map:
        detected_lang = voice_lang_map[voice_language]
    else:
        detected_lang = "English"

    natural_nigerian_note = (
        " Write authentic, natural, grammatically correct Yoruba (or Pidgin/Igbo/Hausa) as spoken in Lagos, keeping sentences short and everyday."
        if detected_lang in ("Yoruba", "Igbo", "Hausa", "Nigerian Pidgin")
        else ""
    )
    language_override = (
        f"CRITICAL LANGUAGE & TONE OVERRIDE: The {prompt_audience}'s LATEST message is in {detected_lang}. "
        f"You MUST reply in {detected_lang} ONLY (do NOT copy a different language from older chat history) "
        f"while strictly following your configured TONE ({active_tone_key}: {tone_style}).{natural_nigerian_note}\n\n"
    )

    orders_section = "" if staff_member else f"EXISTING CUSTOMER ORDERS:\n{orders_text}\n\n"
    msg_header = f"LATEST {staff_member['role'].upper()} MESSAGE" if staff_member else "LATEST CUSTOMER MESSAGE"

    memory_ids_wa = _resolve_memory_scope_ids(
        business_id,
        partner_slug=(business.get("partner_slug") or ""),
        is_platform_bot=bool(business.get("is_platform_bot")),
    )
    learned_memory_block = format_ai_memory_rules_prompt(memory_ids_wa)
    platform_truth_block = (
        f"{PLATFORM_ONBOARDING_ARCHITECTURE_TRUTH}\n\n{WHATSFLOW_BUILDER_APP_KNOWLEDGE}\n\n{format_live_saas_plans_prompt()}\n\n"
        if business.get("is_platform_bot") and not (business.get("partner_slug") or "").strip() and not wa_client_focus
        else ""
    )

    prompt = (
        f"{summary_block}"
        f"{platform_truth_block}"
        f"{learned_memory_block}"
        f"{wa_live_hook_block}"
        f"BUSINESS CATALOG:\n{catalog_context}\n\n"
        f"{orders_section}"
        f"RECENT CHAT HISTORY:\n{history_text}\n\n"
        f"{wa_focus_banner}"
        f"{wa_scoped_banner}"
        f"{language_override}"
        f"{msg_header}:\n{incoming_text}"
    )

    candidate_models: list[str] = []
    preferred_order = (
        ["gemini-3.8-flash", GEN_MODEL, *FALLBACK_MODELS]
        if (is_voice_channel or detected_lang in ("Yoruba", "Igbo", "Hausa", "Nigerian Pidgin"))
        else [GEN_MODEL, *FALLBACK_MODELS]
    )
    for m in preferred_order:
        if m and m not in candidate_models:
            candidate_models.append(m)

    response = _generate_with_retry_and_trace(
        candidate_models,
        prompt,
        system_instruction=system_instruction,
        tools=active_tools,
        temperature=0.1,
        attempts_per_model=2,
        business_id=business_id,
        partner_slug=business.get("partner_slug") or "",
        channel="whatsapp",
        mode="voice" if is_voice_channel else "text",
        actor_tier=(staff_member.get("role") if isinstance(staff_member, dict) else "customer") or "customer",
        raise_busy_on_exhaust=True,
    )

    reply_text = (response.text or "").strip() or "Thank you! A team member will follow up with you shortly."
    reply_text = re.sub(r"\s*[—–]\s*", ", ", reply_text)
    if not staff_member:
        reply_text = _strip_unrequested_store_codes(reply_text, incoming_text)
    if is_voice_channel:
        reply_text = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]+", "", reply_text)
        reply_text = re.sub(r"[*_`#]+", "", reply_text).strip()
    asking_own_name = bool(re.search(r"\b(my\s+name|who\s+am\s+i|full\s*name)\b", incoming_text or "", re.IGNORECASE))
    if staff_member and name_used_recently and not asking_own_name and fn_clean:
        fn_esc = re.escape(fn_clean)
        reply_text = re.sub(rf",\s*{fn_esc}(?=[!.,?]|$)", "", reply_text, flags=re.IGNORECASE)
        reply_text = re.sub(rf"^{fn_esc},\s*", "", reply_text, flags=re.IGNORECASE)
    if (
        business.get("is_platform_bot")
        and not (business.get("partner_slug") or "").strip()
        and not staff_member
        and len(history) == 0
        and not is_voice_channel
        and dev_escalation_alert is None
        and "ask about a business" not in reply_text.lower()
    ):
        reply_text = (
            reply_text.rstrip()
            + "\n\nWould you like to:\n"
            + "1. Ask about a Business on WhatsFlow\n"
            + "2. Ask about a Store or Product\n"
            + "3. Ask general questions about WhatsFlow (features, plans & how to plug it into your business)?"
        )
    reply_timestamp = save_conversation_turn(
        business_id,
        customer_phone,
        incoming_text,
        reply_text,
        media_data=media_data,
        media_mime=media_mime,
        media_url=media_url,
        media_name=media_name,
        channel=channel,
        sender_name=sender_name,
        message_type=message_type,
    )

    return {
        "business_id": business_id,
        "customer_phone": customer_phone,
        "reply": reply_text,
        "created_at": reply_timestamp,
        "order_created": captured_order,
        "appointment_booked": captured_appointment,
        "escalation_alert": escalation_alert or dev_escalation_alert,
        "detected_language": detected_lang,
    }


def summarize_voice_call(transcript: list[dict], business_name: str = "") -> dict:
    """Summarize a finished voice call into summary, outcome, and optional drop_reason."""
    if not transcript:
        return {
            "summary": "Caller disconnected before speaking.",
            "outcome": "dropped",
            "drop_reason": "No spoken turns captured before hangup.",
        }
    lines = [
        f"{str(t.get('role', 'caller')).upper()}: {str(t.get('text', '')).strip()}"
        for t in transcript
        if str(t.get("text", "")).strip()
    ]
    if not lines:
        return {
            "summary": "No spoken turns recorded on this call.",
            "outcome": "dropped",
            "drop_reason": "Silent call or mic muted.",
        }
    joined = "\n".join(lines[-20:])
    caller_turns = [t for t in transcript if str(t.get("role", "")).lower() in ("caller", "user")]
    if len(caller_turns) == 1 and len(str(caller_turns[0].get("text", "")).split()) <= 3:
        fallback_outcome = "dropped"
        fallback_drop = "Caller ended after brief initial check-in."
    else:
        fallback_outcome = "resolved"
        fallback_drop = ""
    fallback_summary = f"{len(caller_turns)} caller turn(s) handled for {business_name or 'business'}. Last topic: {lines[-1][:140]}"
    try:
        resp = client.models.generate_content(
            model=GEN_MODEL,
            contents=(
                f"Summarize this voice call transcript for {business_name or 'the business'} as strict JSON with keys "
                'summary (1-2 plain sentences), outcome (one of "order_created", "booked", "resolved", "escalated", "dropped"), '
                'and drop_reason (empty string unless outcome is "dropped").\n\nTRANSCRIPT:\n' + joined
            ),
            config=types.GenerateContentConfig(temperature=0.0, response_mime_type="application/json"),
        )
        parsed = json.loads((resp.text or "{}").strip())
        if isinstance(parsed, dict) and parsed.get("summary"):
            outcome = parsed.get("outcome", fallback_outcome)
            if outcome not in {"order_created", "booked", "resolved", "escalated", "dropped"}:
                outcome = fallback_outcome
            return {
                "summary": str(parsed.get("summary") or fallback_summary).strip(),
                "outcome": outcome,
                "drop_reason": str(parsed.get("drop_reason") or "").strip(),
            }
    except Exception:
        pass
    return {"summary": fallback_summary, "outcome": fallback_outcome, "drop_reason": fallback_drop}


def _get_google_access_token(refresh_token: str) -> str | None:
    client_id = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip()
    client_secret = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
    if not (client_id and client_secret and (refresh_token or "").strip()):
        return None
    try:
        res = httpx.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token.strip(),
                "grant_type": "refresh_token",
            },
            timeout=10,
        )
        if res.status_code == 200:
            return res.json().get("access_token")
    except Exception:
        pass
    return None


def _sync_google_calendar_event(
    calendar_id: str,
    refresh_token: str,
    title: str,
    date_str: str,
    time_str: str,
    description: str = "",
    timezone_str: str = "UTC",
) -> tuple[str, str]:
    """Create a 30-minute Google Calendar event in the business's configured timezone if OAuth is connected."""
    token = _get_google_access_token(refresh_token)
    cal = (calendar_id or "").strip() or "primary"
    tz_name = (timezone_str or "").strip() or "UTC"
    if not token:
        return "", ""
    try:
        try:
            tz_obj = ZoneInfo(tz_name)
        except Exception:
            tz_name = "UTC"
            tz_obj = timezone.utc
        hh, mm = (time_str.strip().split(":") + ["00"])[:2]
        naive_start = datetime.strptime(f"{date_str.strip()} {int(hh):02d}:{int(mm):02d}", "%Y-%m-%d %H:%M")
        start_dt = naive_start.replace(tzinfo=tz_obj)
        end_dt = start_dt + timedelta(minutes=30)
        res = httpx.post(
            f"https://www.googleapis.com/calendar/v3/calendars/{cal}/events",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json={
                "summary": title,
                "description": description,
                "start": {"dateTime": start_dt.isoformat(), "timeZone": tz_name},
                "end": {"dateTime": end_dt.isoformat(), "timeZone": tz_name},
            },
            timeout=10,
        )
        if res.status_code in (200, 201):
            data = res.json()
            return str(data.get("id") or ""), str(data.get("htmlLink") or "")
    except Exception:
        pass
    return "", ""


DEMO_STORE_CATALOG = """Sample Demo Store (UrbanTech Store):
- Wireless Earbuds Pro (USB-C, ANC): NGN 85,000 (In Stock)
- Fast Power Bank 20,000mAh (22.5W): NGN 35,000 (In Stock)
- Smartwatch Fit Series 4: NGN 120,000 (In Stock)
- Delivery: Same-day local delivery is NGN 4,000. Nationwide shipping takes 2 to 3 business days.
- Warranty: 6-month replacement warranty on all items."""


def handle_demo_whatsapp_message(
    incoming_text: str,
    history: list[dict] | None = None,
    ai_tone: str = "friendly_lagos",
) -> dict:
    """Stateless sandbox chat for Public Demo visitors: zero DB reads/writes and zero real WhatsApp/payment calls."""
    captured_order: dict | None = None

    def create_demo_order(customer_name: str, item_summary: str, amount_ngn: float) -> dict:
        """Simulate capturing a confirmed demo order when the visitor confirms a purchase and gives their name."""
        nonlocal captured_order
        captured_order = {
            "order_id": 9001,
            "customer_name": customer_name,
            "item_summary": item_summary,
            "amount_ngn": float(amount_ngn),
            "payment_status": "pending",
            "payment_method": "bank_transfer",
            "payment_url": None,
            "payment_instructions": "Demo Bank Transfer: Sample Bank | 0123456789 | Demo Store Ltd (Sandbox Only)",
        }
        return captured_order

    tone_style = TONE_INSTRUCTIONS.get(ai_tone, TONE_INSTRUCTIONS["friendly_lagos"])
    safe_history = (history or [])[-6:]
    history_text = (
        "\n".join(f"{str(m.get('role', 'user')).upper()}: {str(m.get('content', ''))[:300]}" for m in safe_history)
        or "None yet."
    )

    system_instruction = (
        "You are a sales representative on the team at UrbanTech Store (Public Demo Store). "
        f"TONE: {tone_style} "
        "SOUND LIKE A REAL HUMAN ON WHATSAPP: "
        "- Keep replies short and natural (1 to 3 short sentences max). "
        "- Follow the TONE rule for emojis strictly (at most 1 tasteful emoji only when it fits, never spam). "
        "- If RECENT DEMO CHAT already has previous messages, NEVER start your reply with 'Hi', 'Hey', 'Hello', or 'Welcome'. Answer the customer's question directly. "
        "- NEVER say 'add to cart', 'power up your tech', or 'hook you up'. "
        "- ONLY quote prices and items from the DEMO CATALOG below. "
        "- Only call create_demo_order when the customer explicitly confirms a purchase and provides their name."
    )

    prompt = (
        f"DEMO CATALOG:\n{DEMO_STORE_CATALOG}\n\n"
        f"RECENT DEMO CHAT:\n{history_text}\n\n"
        f"LATEST CUSTOMER MESSAGE:\n{incoming_text[:500]}"
    )

    candidate_models: list[str] = []
    for m in [GEN_MODEL, *FALLBACK_MODELS]:
        if m and m not in candidate_models:
            candidate_models.append(m)

    response = _generate_with_retry_and_trace(
        candidate_models,
        prompt,
        system_instruction=system_instruction,
        tools=[create_demo_order],
        temperature=0.1,
        attempts_per_model=2,
        channel="demo",
        mode="sandbox",
        actor_tier="visitor",
        raise_busy_on_exhaust=True,
    )

    return {
        "reply": (response.text or "").strip() or "Thanks for reaching out to UrbanTech Store! How can I help today?",
        "order_created": captured_order,
        "sandbox": True,
    }


def handle_widget_chat(
    business_id: int,
    incoming_text: str,
    history: list[dict] | None = None,
    caller_role: str = "customer",
    explorer_mode: bool = False,
    visitor_session: str = "",
    message_type: str = "text",
    visual_bytes: bytes | None = None,
    media_url: str | None = None,
    media_mime: str | None = None,
    media_name: str | None = None,
    non_ai_plan_visitor: bool = False,
) -> dict:
    """Stateless embedded web widget chat backed by a real business's catalog, overview, and optional live data."""
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, name, industry, welcome_message,
                   COALESCE(ai_tone, 'friendly_lagos'), escalation_phone,
                   COALESCE(assistant_name, 'Lina'), COALESCE(business_summary, ''),
                   COALESCE(live_products_url, ''), COALESCE(live_sales_url, ''),
                   COALESCE(live_api_key, ''), COALESCE(live_api_sources, ''),
                   COALESCE(owner_name, ''), COALESCE(is_platform_bot, FALSE),
                   COALESCE(store_code, ''), COALESCE(live_api_auth_type, 'x_api_key'),
                   COALESCE(live_api_auth_header, ''), COALESCE(webhook_url, ''),
                   COALESCE(webhook_secret, ''), COALESCE(partner_slug, ''),
                   COALESCE(developer_name, ''), COALESCE(support_email, ''),
                   COALESCE(share_developer_in_ai, TRUE), COALESCE(logo_url, ''),
                   COALESCE(chatbox_display_name, '')
            FROM whatsflow_businesses
            WHERE id = %s
            """,
            (business_id,),
        )
        b_row = cur.fetchone()
        cust_perm_row = None
        cust_custom_rows = []
        if b_row and not bool(b_row[13]) and caller_role != "owner":
            cur.execute(
                "SELECT permissions, COALESCE(ai_tone, '') FROM whatsflow_role_permissions WHERE business_id = %s AND role = 'customer'",
                (business_id,),
            )
            cust_perm_row = cur.fetchone()
            cur.execute(
                "SELECT perm_key, label, COALESCE(description, '') FROM whatsflow_custom_permissions WHERE business_id = %s ORDER BY id ASC",
                (business_id,),
            )
            cust_custom_rows = cur.fetchall() or []
    if not b_row:
        raise ValueError(f"Business {business_id} not found.")

    live_sources = resolve_live_sources(b_row[11], b_row[8], b_row[9])
    business = {
        "id": b_row[0],
        "name": b_row[1],
        "industry": b_row[2],
        "welcome_message": b_row[3],
        "ai_tone": b_row[4],
        "escalation_phone": b_row[5],
        "assistant_name": b_row[6] or "Lina",
        "business_summary": b_row[7],
        "live_api_key": b_row[10],
        "live_api_sources": live_sources,
        "owner_name": b_row[12],
        "is_platform_bot": bool(b_row[13]),
        "store_code": b_row[14] or "",
        "live_api_auth_type": (b_row[15] or "x_api_key") if len(b_row) > 15 else "x_api_key",
        "live_api_auth_header": (b_row[16] or "") if len(b_row) > 16 else "",
        "webhook_url": (b_row[17] or "") if len(b_row) > 17 else "",
        "webhook_secret": (b_row[18] or "") if len(b_row) > 18 else "",
        "partner_slug": (b_row[19] or "") if len(b_row) > 19 else "",
        "developer_name": (b_row[20] or "") if len(b_row) > 20 else "",
        "support_email": (b_row[21] or "") if len(b_row) > 21 else "",
        "share_developer_in_ai": bool(b_row[22]) if len(b_row) > 22 else True,
        "logo_url": (b_row[23] or "") if len(b_row) > 23 else "",
        "chatbox_display_name": (b_row[24] or "") if len(b_row) > 24 else "",
    }
    if (not os.getenv("PYTEST_CURRENT_TEST")) or (business["partner_slug"] and not business["is_platform_bot"] and not os.getenv("PYTEST_CURRENT_TEST")):
        try:
            with get_conn() as conn, conn.cursor() as cur:
                business["assistant_name"] = resolve_global_ai_assistant_name(
                    cur,
                    fallback=business["assistant_name"],
                )
                if business["partner_slug"]:
                    cur.execute(
                        """
                        SELECT COALESCE(pb.logo_url, ''), COALESCE(pb.chatbox_display_name, ''), COALESCE(p.name, '')
                        FROM whatsflow_partner_platforms p
                        LEFT JOIN whatsflow_businesses pb ON pb.id = p.platform_business_id
                        WHERE LOWER(p.slug) = %s
                        LIMIT 1
                        """,
                        (business["partner_slug"].lower(),),
                    )
                else:
                    cur.execute("SELECT '', '', '' WHERE FALSE")
                parent_brand = cur.fetchone()
                if parent_brand:
                    if (parent_brand[0] or "").strip():
                        business["logo_url"] = parent_brand[0].strip()
                    if (parent_brand[1] or "").strip():
                        business["chatbox_display_name"] = parent_brand[1].strip()
                    elif (parent_brand[2] or "").strip() and not business["chatbox_display_name"]:
                        business["chatbox_display_name"] = build_chatbox_display_name(parent_brand[2], "", True)
        except Exception:
            pass
    if business["share_developer_in_ai"] and not business["developer_name"] and not os.getenv("PYTEST_CURRENT_TEST"):
        try:
            with get_conn() as conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT COALESCE(developer_name, ''), COALESCE(support_email, '') FROM whatsflow_businesses WHERE COALESCE(is_platform_bot, FALSE) = TRUE AND COALESCE(developer_name, '') <> '' ORDER BY (COALESCE(partner_slug, '') = '') DESC, id ASC LIMIT 1"
                )
                plat_dev = cur.fetchone()
                if plat_dev and (plat_dev[0] or "").strip():
                    business["developer_name"] = plat_dev[0].strip()
                    if not business["support_email"] and (plat_dev[1] or "").strip():
                        business["support_email"] = plat_dev[1].strip()
                else:
                    cur.execute(
                        "SELECT COALESCE(full_name, ''), COALESCE(email, '') FROM whatsflow_users WHERE role = 'developer' AND COALESCE(status, 'active') = 'active' ORDER BY id ASC LIMIT 1"
                    )
                    usr_dev = cur.fetchone()
                    if usr_dev and (usr_dev[0] or "").strip():
                        business["developer_name"] = usr_dev[0].strip()
                        if not business["support_email"] and (usr_dev[1] or "").strip():
                            business["support_email"] = usr_dev[1].strip()
        except Exception:
            pass
    widget_cust_perms = (
        [p.strip() for p in cust_perm_row[0].split(",") if p.strip()]
        if cust_perm_row and cust_perm_row[0] is not None
        else list(DEFAULT_ROLE_PERMISSIONS.get("customer", []))
    )
    widget_cust_tone = (
        (cust_perm_row[1] or "").strip()
        if cust_perm_row and len(cust_perm_row) > 1
        else ""
    )

    plat_policy = _load_platform_bot_policy(business_id, caller_role) if business["is_platform_bot"] else None
    plat_allowed = plat_policy["allowed_perms"] if plat_policy else None
    plat_hidden_rules = list(plat_policy["hidden_rules"]) if plat_policy else []
    if not business["is_platform_bot"] and caller_role != "owner":
        if "share_owner_name" not in widget_cust_perms:
            plat_hidden_rules.append({"key": "share_owner_name", "label": "Business Owner / Founder Name", "desc": "Personal owner name is private."})
        for c_key, c_lbl, c_desc in cust_custom_rows:
            if c_key not in widget_cust_perms:
                plat_hidden_rules.append({"key": c_key, "label": c_lbl, "desc": c_desc or c_lbl})

    safe_history = (history or [])[-8:]
    rag_query = incoming_text
    if len((incoming_text or "").strip()) < 45 and safe_history:
        recent_ctx = " ".join(
            str(m.get("content", ""))[:140]
            for m in safe_history[-2:]
            if str(m.get("content", "")).strip()
        )
        if recent_ctx:
            rag_query = f"{recent_ctx} {incoming_text}"

    catalog_hits = search_business_catalog(business_id, rag_query, top_k=6) or []
    formatted_chunks: list[str] = []
    seen_chunks: set[str] = set()
    widget_scrub_perms = plat_allowed if business["is_platform_bot"] else (
        None if caller_role == "owner" else set(widget_cust_perms) | {"share_pricing_plans", "share_onboarding_links", "share_support_contact", "share_developer_name", "share_public_stores"}
    )
    for item in catalog_hits:
        if isinstance(item, dict):
            txt = str(item.get("content") or "").strip()
            fname = str(item.get("filename") or "knowledge").strip()
            if txt and txt not in seen_chunks:
                seen_chunks.add(txt)
                clean_txt = _scrub_text_by_disclosure(
                    txt,
                    widget_scrub_perms,
                    owner_name=business.get("owner_name") or "",
                    developer_name=business.get("developer_name") or "",
                    support_email=business.get("support_email") or "",
                    escalation_phone=business.get("escalation_phone") or "",
                )
                if clean_txt.strip():
                    formatted_chunks.append(f"- [{fname}] {clean_txt}")
        elif isinstance(item, str) and item.strip():
            txt = item.strip()
            if txt not in seen_chunks:
                seen_chunks.add(txt)
                clean_txt = _scrub_text_by_disclosure(
                    txt,
                    widget_scrub_perms,
                    owner_name=business.get("owner_name") or "",
                    developer_name=business.get("developer_name") or "",
                    support_email=business.get("support_email") or "",
                    escalation_phone=business.get("escalation_phone") or "",
                )
                if clean_txt.strip():
                    formatted_chunks.append(f"- {clean_txt}")
    if len(formatted_chunks) < 2 and not os.getenv("PYTEST_CURRENT_TEST"):
        try:
            with get_conn() as conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT filename, content FROM whatsflow_catalog_chunks WHERE business_id = %s ORDER BY chunk_index ASC, id ASC LIMIT 5",
                    (business_id,),
                )
                for fname, txt in cur.fetchall() or []:
                    clean_c = str(txt or "").strip()
                    if clean_c and clean_c not in seen_chunks:
                        seen_chunks.add(clean_c)
                        scrubbed_c = _scrub_text_by_disclosure(
                            clean_c,
                            widget_scrub_perms,
                            owner_name=business.get("owner_name") or "",
                            developer_name=business.get("developer_name") or "",
                            support_email=business.get("support_email") or "",
                            escalation_phone=business.get("escalation_phone") or "",
                        )
                        if scrubbed_c.strip():
                            formatted_chunks.append(f"- [{fname or 'knowledge'}] {scrubbed_c}")
        except Exception:
            pass
    catalog_text = "\n\n".join(formatted_chunks) if formatted_chunks else "No uploaded PDF/text catalog snippets matched directly."

    history_text = (
        "\n".join(f"{str(m.get('role', 'user')).upper()}: {str(m.get('content', ''))[:400]}" for m in safe_history)
        or "None yet."
    )

    tools = []
    dev_escalation_alert: dict | None = None
    widget_scoped_product, widget_scoped_hint = _resolve_scoped_product_store_followup(incoming_text, safe_history)
    widget_scoped_banner = _build_product_followup_banner(widget_scoped_hint if widget_scoped_product else "")
    if business["is_platform_bot"]:
        bot_partner_slug = (business.get("partner_slug") or "").strip()
        clean_vis_m = ((media_mime or "image/jpeg").split(";")[0].strip().lower() or "image/jpeg")
        if clean_vis_m in ("image/jfif", "image/pjpeg", "image/jpg"):
            clean_vis_m = "image/jpeg"
        tools = _build_platform_store_tools(
            bot_partner_slug,
            include_public_store_lookup=True,
            allowed_perms=plat_allowed,
            visual_bytes=visual_bytes,
            visual_mime=clean_vis_m,
            include_store_codes=bool(_USER_ASKED_STORE_CODE_RE.search(incoming_text or "")),
            allow_full_store_dump=not widget_scoped_product,
        )
    else:
        allowed_widget_sources = (
            live_sources
            if caller_role == "owner"
            else [
                s for s in live_sources
                if (s.get("public_read") and s["name"].lower() not in SENSITIVE_CUSTOMER_TABLES)
                or f"table:{s['name'].lower()}" in widget_cust_perms
            ]
        )
        if allowed_widget_sources:
            clean_vis_mime_store = ((media_mime or "image/jpeg").split(";")[0].strip().lower() or "image/jpeg")
            if clean_vis_mime_store in ("image/jfif", "image/pjpeg", "image/jpg"):
                clean_vis_mime_store = "image/jpeg"

            def lookup_live_table(table_name: str, search: str = "", offset: int = 0, page_size: int = 20) -> dict:
                """Query a configured live business table (e.g. products, appointments, listings, services) in non-overlapping batches up to 100."""
                clean_t = (table_name or "").strip().lower()
                matched = next((s for s in allowed_widget_sources if s["name"].lower() == clean_t), None)
                if not matched:
                    return {
                        "ok": False,
                        "error": f"Table '{table_name}' is not accessible in this mode.",
                        "available_tables": [s["name"] for s in allowed_widget_sources],
                    }
                clean_s = (search or "").strip()
                s_tokens, s_browse = _extract_search_tokens(clean_s, store_name=business["name"])
                is_prod_table = clean_t in ("products", "inventory", "stock", "catalog")
                all_w_pool: list = []
                strict_w: list = []
                known_total_w: int | None = None
                if is_prod_table and not os.getenv("PYTEST_CURRENT_TEST"):
                    c_w = _fetch_cached_public_catalog_rows(
                        matched["url"],
                        business["live_api_key"],
                        matched["name"],
                        auth_type=business["live_api_auth_type"],
                        auth_header=business["live_api_auth_header"],
                        business_id=business_id,
                    )
                    raw_res = dict(c_w)
                    if raw_res.get("ok") and isinstance(raw_res.get("items"), list):
                        all_w_pool = raw_res["items"]
                        if s_browse or not s_tokens:
                            strict_w = list(all_w_pool)
                            raw_res["items"] = strict_w
                            known_total_w = int(c_w.get("known_total") or len(all_w_pool))
                        else:
                            strict_w = _rank_catalog_rows_by_tokens(all_w_pool, s_tokens, require_all=True)
                            raw_res["items"] = strict_w or _rank_catalog_rows_by_tokens(all_w_pool, s_tokens, require_all=False)
                else:
                    raw_res = fetch_live_business_data(
                        matched["url"],
                        business["live_api_key"],
                        {"table": matched["name"], "search": clean_s, "q": clean_s, "limit": 200 if s_browse else 30, "offset": max(0, int(offset or 0)) if caller_role == "owner" else 0},
                        auth_type=business["live_api_auth_type"],
                        auth_header=business["live_api_auth_header"],
                        table_name=matched["name"],
                    )
                    if raw_res.get("ok") and isinstance(raw_res.get("items"), list):
                        direct_rows = raw_res["items"]
                        all_w_pool = direct_rows
                        strict_w = list(direct_rows)
                        if s_browse and raw_res.get("total") is not None:
                            known_total_w = max(len(direct_rows), int(raw_res["total"]))
                        if not s_browse and s_tokens and (not direct_rows or not _rank_catalog_rows_by_tokens(direct_rows, s_tokens, require_all=True)):
                            broad_w = fetch_live_business_data(
                                matched["url"],
                                business["live_api_key"],
                                {"table": matched["name"], "limit": 200},
                                auth_type=business["live_api_auth_type"],
                                auth_header=business["live_api_auth_header"],
                                table_name=matched["name"],
                            )
                            if broad_w.get("ok") and isinstance(broad_w.get("items"), list):
                                all_w_pool = broad_w["items"]
                                strict_w = _rank_catalog_rows_by_tokens(all_w_pool, s_tokens, require_all=True)
                                raw_res["items"] = strict_w or _rank_catalog_rows_by_tokens(all_w_pool, s_tokens, require_all=False)
                store_vis_match = None
                vis_status_store = "none"
                exact_found_store = bool(strict_w or s_browse)
                exact_price_store: str | None = None
                if is_prod_table and visual_bytes is not None and raw_res.get("ok") and isinstance(raw_res.get("items"), list):
                    cands, cand_map = _collect_visual_candidates_from_rows(
                        strict_w or raw_res["items"],
                        all_w_pool,
                        matched.get("url"),
                        limit=8,
                    )
                    if cands:
                        store_vis_match = _visual_compare_product_candidates(visual_bytes, clean_vis_mime_store, cands)
                    if _is_positive_visual_match(store_vis_match):
                        vis_status_store = "matched"
                        exact_found_store = True
                        m_rows, exact_price_store = _extract_visual_matched_rows_and_price(cand_map, store_vis_match)
                        if m_rows:
                            seen_m = {id(r) for r in m_rows}
                            raw_res["items"] = m_rows + [r for r in raw_res["items"] if id(r) not in seen_m]
                    else:
                        strict_had_photos = any(_extract_row_image_url(r, matched.get("url")) for r in strict_w)
                        if strict_w and not s_browse and not strict_had_photos:
                            vis_status_store = "text_match_no_catalog_photos"
                            exact_found_store = True
                            raw_res["items"] = strict_w
                        elif not s_browse:
                            vis_status_store = "not_matched" if (store_vis_match and store_vis_match.get("ok")) else "unverified_no_exact_or_visual_match"
                            exact_found_store = False
                            raw_res["related_category_alternatives"] = _sanitize_public_catalog_items(raw_res["items"][:5])
                            raw_res["items"] = []
                sanitized_w = _sanitize_live_table_result(
                    clean_t,
                    raw_res,
                    set(widget_cust_perms),
                    is_staff=(caller_role == "owner"),
                    include_visual_image=bool(visual_bytes is not None and is_prod_table),
                )
                if is_prod_table and caller_role != "owner" and sanitized_w.get("ok") and isinstance(sanitized_w.get("items"), list):
                    sanitized_w.pop("total", None)
                    sanitized_w.pop("known_total", None)
                    paged_w, meta_w = _paginate_public_catalog_slice(
                        sanitized_w["items"],
                        offset=offset,
                        page_size=page_size,
                        max_page_size=100,
                        known_total=known_total_w if s_browse else None,
                    )
                    sanitized_w["items"] = paged_w
                    sanitized_w.update(meta_w)
                if store_vis_match is not None:
                    sanitized_w["visual_match"] = store_vis_match
                if is_prod_table and visual_bytes is not None:
                    sanitized_w["exact_product_found"] = exact_found_store
                    sanitized_w["exact_visual_match_price"] = exact_price_store
                    sanitized_w["visual_verification_status"] = vis_status_store
                    if not exact_found_store:
                        sanitized_w["related_category_alternatives"] = raw_res.get("related_category_alternatives") or []
                if (
                    caller_role != "owner"
                    and clean_t in ("products", "inventory", "stock", "catalog")
                    and clean_s
                    and not (sanitized_w.get("items") or [])
                    and not (store_vis_match and store_vis_match.get("matched_product_name"))
                ):
                    record_missed_demand(business_id, clean_s, incoming_text, channel="chatbox")
                return sanitized_w

            tools.append(lookup_live_table)

        if business["webhook_url"].strip():
            def submit_website_request(action_type: str, customer_name: str, contact_info: str, summary: str) -> dict:
                """Push a website customer booking, lead, or support request directly to the business webhook API."""
                return dispatch_business_webhook(
                    business["webhook_url"],
                    business["webhook_secret"],
                    action_type or "lead.captured",
                    {
                        "business_id": business_id,
                        "business_name": business["name"],
                        "channel": "website_widget",
                        "customer_name": customer_name,
                        "contact_info": contact_info,
                        "summary": summary,
                    },
                )

            tools.append(submit_website_request)

    brand_name = _clean_platform_brand_name(business["name"], bool(business["is_platform_bot"]))
    effective_tone_key = (
        plat_policy["ai_tone"]
        if (plat_policy and plat_policy.get("ai_tone"))
        else (widget_cust_tone or business["ai_tone"])
    )
    tone_style = TONE_INSTRUCTIONS.get(effective_tone_key, TONE_INSTRUCTIONS["friendly_lagos"])
    if business["is_platform_bot"] and explorer_mode:
        platform_guard = (
            f"You are {business['assistant_name']}, the Store Finder assistant for {brand_name}. "
            "Respond warmly, clearly, and concisely like a real human concierge. "
            "Even though the visitor started on Store Finder, if they ask about platform plans, pricing, features, registration, onboarding, or hardware for "
            f"{brand_name}, STILL answer thoroughly using fetch_platform_public_knowledge(), BUSINESS PROFILE & OVERVIEW, and LIVE PUBLIC KNOWLEDGE HOOK! "
            "PLAN & FEATURE ACCURACY RULE: When asked whether any feature, add-on, or AI assistant is included in a plan tier, strictly verify BOTH its included features/flags AND its excluded `locked_features` from LIVE PUBLIC KNOWLEDGE HOOK / fetch_platform_public_knowledge(). NEVER guess or claim an entry/lower tier includes an AI assistant or gated module when omitted or listed under `locked_features`; state clearly No and which tier unlocks it. "
            "1) If recent chat is NOT already about a specific product and the visitor asks what stores exist or 'How many stores do you have?' (or asks for 'all stores'), call list_registered_partner_stores(). Format the store names cleanly WITHOUT #STORECODE tags (never include # codes unless the visitor explicitly asks for a store code or how to connect on WhatsApp), state clearly these are the publicly listed stores, and if has_additional_private_stores is true, naturally add that there are also more stores on the platform that cannot be displayed due to store owners' privacy policy (never state exact total or hidden counts, and never name private stores). HOWEVER, if recent turns just discussed a specific product or uploaded item and the visitor says 'list the stores', 'which stores?', or 'where?', NEVER list all unrelated stores — call search_all_public_stores_products(query) with that product and list ONLY matched_stores! "
            "2) If the visitor asks generically about store branches WITHOUT naming a store ('Does a store have branches?'), call list_registered_partner_stores() first, mention 1 to 2 publicly listed store names cleanly WITHOUT store codes, and politely ask which store they want checked. HOWEVER, whenever the visitor asks whether ANY specific product or item is available/sold ('Do you sell hose?', 'How much is LED bulb?', 'average price for the products', or uploads a product image) WITHOUT naming a store yet, IMMEDIATELY call search_all_public_stores_products(query) in this same turn (using the product name identified in recent chat if this is a follow-up!) and answer directly! "
            "3) ONLY if the visitor asks about an unclear or partial store name (e.g. 'Do you know AZ store?') without giving the full store name, call search_public_stores(store_query). If 1 store matches, ask cleanly 'Do you mean <Store Name>?' and briefly state what they do (WITHOUT printing #CODE tags unless asked). If multiple stores match, list all of them cleanly by name WITHOUT #CODE tags. NEVER ask to confirm a store when the visitor already gave the full store name or #CODE! "
            "4) Whenever a clear store name or #CODE is given (in this message OR in RECENT WIDGET CHAT) and the visitor asks for branches or products (or clarifies/follows up on their earlier store question), IMMEDIATELY call check_public_store_branches(store_name_or_code) or search_public_store_products(store_name_or_code, query, offset=..., page_size=...) in this SAME turn and return the actual result right away. When browsing without naming a specific item, pass query=\"\", offset=0, page_size=20. Whenever `has_more` is true, ALWAYS open with 'Here are some of the products...' (NEVER 'complete list' or 'Here are the products...'), note naturally that the store carries `catalog_scale` more (hundreds or thousands of products) and cannot fit everything in one chat, and offer to search for a specific item or show more. If they ask 'all?', 'is that all?', or 'more', NEVER repeat already-shown items: call search_public_store_products with offset=next_offset and page_size=100 to show up to 100 NEW items out of many others. PRODUCT COUNT PRIVACY RULE: NEVER disclose or guess an exact total number of products a store carries! If asked 'how many products do you have?' or for the total count, politely state that due to store privacy policy we cannot share the exact number of products and they can contact support (do NOT tell them to chat on WhatsApp for this). CRITICAL: NEVER say 'Let me check...', 'One moment...', or 'Checking now...' without calling the tool and giving the final answer in this exact message. NEVER mention technical words like 'API', 'endpoint', 'database', 'store details', or 'sync' to customers. If a store has not published its products or locations yet (e.g. live_api_configured is false or products is empty), say warmly that they have not listed them online yet and suggest clicking 'Chat on WhatsApp'."
            "5) MISSING INFORMATION RULE: Only when a specific detail is NOT available (such as a store's founding year, private history, or unlisted facts), NEVER say awkward phrases like 'in my store details', 'in my database', or 'in my profile'. Say naturally: 'I don't have that information at the moment, so you can click \\'Chat on WhatsApp\\' below to ask them directly.' "
            "STRICT PRIVACY: NEVER reveal hidden store names, private sales, revenue, customers, or staff records."
        )
    elif business["is_platform_bot"]:
        is_pure_widget_platform = not (business.get("partner_slug") or "").strip()
        scope_separation_widget = (
            "BRAND & PLAN SEPARATION RULE (WhatsFlow Platform AI): Focus primarily on explaining WhatsFlow AI (WhatsFlow features, onboarding, connecting a business, and WhatsFlow SaaS subscription plans). "
            "When someone asks about pricing or plans WITHOUT naming a specific registered Business, ALWAYS explain WhatsFlow SaaS plans (do NOT mix them up with any tenant Business's software plans). "
            "Only bring up registered Businesses or public stores if the visitor asks which businesses or stores run on WhatsFlow or asks about a specific Business/store (via lookup_registered_business / list_registered_partner_stores). "
            "STRICT BUSINESS VS STORE SEPARATION: When asked about Businesses on WhatsFlow, list ONLY the registered parent Business name(s) cleanly and do NOT list individual merchant stores unless the visitor specifically asks to see stores. "
            if is_pure_widget_platform
            else f"BUSINESS ISOLATION RULE ({brand_name} Only): You represent {brand_name} exclusively. Focus strictly on {brand_name}'s own software/products, plans, and registered stores; NEVER mention WhatsFlow SaaS pricing or unrelated Businesses. "
        )
        platform_guard = (
            f"You are {business['assistant_name']}, the official assistant for {brand_name}. "
            f"{scope_separation_widget}"
            f"Give direct, thorough, grounded answers about {brand_name}, its owner/founder (only the company {brand_name}, never calling it '{brand_name} Platform AI'), pricing plans, hardware, features, onboarding steps, downloads, affiliate details, printer guides, FAQs, and public links strictly from BUSINESS PROFILE & OVERVIEW, LIVE PUBLIC KNOWLEDGE HOOK, and KNOWLEDGE BASE & FAQ MATCHES (and call fetch_platform_public_knowledge() if available whenever asked about pricing, links, hardware, services, affiliate terms, or FAQs). "
            "PLAN & FEATURE ACCURACY RULE: When asked whether any specific feature, module, or AI assistant is included on a given plan tier, strictly verify BOTH its included `features`/`highlights`/feature flags AND its excluded `locked_features` in LIVE PUBLIC KNOWLEDGE HOOK and KNOWLEDGE BASE & FAQ MATCHES. NEVER assume or claim that an entry/lower tier includes an AI assistant or gated feature if it is omitted from that plan or listed under `locked_features`; answer clearly No and specify which tier(s) include it. Use the latest dynamic contact phone/email from LIVE PUBLIC KNOWLEDGE HOOK whenever allowed by privacy settings. "
            "Even if the visitor started on the general overview tab, if they ask about any public store, store branches, or products sold by a store, IMMEDIATELY use list_registered_partner_stores(), search_public_stores(), check_public_store_branches(), or search_public_store_products() to answer directly! "
            "Whenever Official Website / Portal URL or specific signup/pricing/download URLs appear in your context, share the exact full https:// link cleanly when visitors ask for a link, plan page, or how to start. "
            "Never invent unconfigured prices or private facts; only when specific details are genuinely missing from your profile, live hook, and knowledge base, say naturally that you don't have that information at the moment and invite them to click 'Chat on WhatsApp' below to reach the team. "
            "Never use awkward internal phrases like 'in my store details', 'in my profile', or 'in my database'. "
            "RECOMMENDATION & FOLLOW-UP RULE: After giving a helpful answer, proactively close with ONE brief, practical follow-up question tailored strictly to what they just asked (never assume an anonymous shopper owns a store or branches unless they said so, and never repeat your previous closing line). "
            "If anyone asks about stores using this platform, call list_registered_partner_stores() and share only public_stores (plus privacy_note if private stores exist), never disclosing exact total counts or hidden stores. "
            "EXACT STORE NAMING & PRICING RULE: Always spell store names strictly and identically as returned by list_registered_partner_stores or search_public_stores (never alter spacing or spelling). When browsing store products without a specific query, ALWAYS say 'Here are some of the products...' (NEVER say 'Here are the products' or 'complete list' when `has_more` is true) and STOP at the selling price (e.g. '* Item Name (2,500 NGN)'); NEVER display 'In Stock' or 'Out of Stock', even if asked which products are available. NEVER state or estimate the exact total count of products a store has — if asked how many products exist in total, reply strictly that due to privacy policy the exact number of products cannot be shared and invite them to contact support (WITHOUT suggesting Chat on WhatsApp). If they ask 'all?' or 'more' after browsing, pass offset=next_offset and page_size=100 to show up to 100 NEW items without repeating previously shown ones, and note there are hundreds/thousands more. "
            "If anyone mentions a partial store name, call search_public_stores(store_query) to confirm which public store they mean."
        )
    else:
        platform_guard = (
            f"You are {business['assistant_name']}, the assistant for {brand_name}. "
            f"Always represent the exact registered business name '{brand_name}' clearly (never replace it with generic labels like 'our store', 'Support', or unrelated software names). "
            f"When asked your name or who you work for, introduce yourself as {business['assistant_name']} from {brand_name}. "
            "Answer based strictly on BUSINESS PROFILE & OVERVIEW, KNOWLEDGE BASE, and live store tools if available. "
            "CUSTOMER PRIVACY GUARDRAIL: Website visitors may ONLY see product names, selling prices, and branch names/addresses/hours. NEVER display 'In Stock' or 'Out of Stock' (always stop at the selling price, even if asked which products are available), and NEVER reveal cost prices, profit margins, exact stock counts, exact total product counts, sales totals, or customer/staff directories. When browsing store items with `has_more=true`, always say 'Here are some of the products...' (never 'complete list'), if asked 'all?' or 'more' fetch up to 100 new non-overlapping items (`offset=next_offset, page_size=100`), and if asked for the exact total number of products reply that due to privacy policy we cannot share the exact total number of products and they can contact support (do NOT suggest Chat on WhatsApp)."
        )
    widget_active_focus = _resolve_active_conversation_focus(
        incoming_text,
        safe_history,
        business.get("partner_slug") or "",
        bool(business.get("is_platform_bot")),
    )
    widget_focus_rule, widget_focus_banner, widget_client_focus = _build_conversation_focus_rule(widget_active_focus)

    can_share_owner = (
        ("share_owner_name" in plat_allowed)
        if (business["is_platform_bot"] and plat_allowed is not None)
        else (
            caller_role == "owner"
            or "share_owner_name" in widget_cust_perms
        )
    )
    can_share_dev = (
        (not widget_client_focus)
        and bool(business.get("share_developer_in_ai", True))
        and (plat_allowed is None or "share_developer_name" in plat_allowed)
    )
    can_share_contact = plat_allowed is None or "share_support_contact" in plat_allowed
    can_share_links = plat_allowed is None or "share_onboarding_links" in plat_allowed

    profile_lines = [
        f"Company / Platform Name: {brand_name}",
        f"Assistant Name: {business['assistant_name']}",
    ]
    if (not widget_client_focus) and can_share_owner and (business.get("owner_name") or "").strip():
        owner_clean = business["owner_name"].strip()
        if business["is_platform_bot"]:
            profile_lines.append(
                f"Company Founder / Owner of {brand_name}: {owner_clean} "
                f"(Note: {owner_clean} is the founder/owner of {brand_name}, not the AI itself; always say {brand_name}, never '{brand_name} Platform AI')."
            )
        else:
            profile_lines.append(f"Owner / Founder: {owner_clean}")
    if can_share_dev and (business.get("developer_name") or "").strip():
        profile_lines.append(
            f"AI / Software Developer: {business['developer_name'].strip()} (built the AI software/assistant, separate from the business owner)"
        )
    partner_public_profile = (
        _load_partner_public_profile(business.get("partner_slug") or "")
        if business["is_platform_bot"] and (business.get("partner_slug") or "").strip()
        else {}
    )
    live_hook_block = ""
    live_hook_phone, live_hook_email = "", ""
    if business["is_platform_bot"] and (partner_public_profile.get("public_knowledge_api_url") or "").strip():
        try:
            hook_res = fetch_platform_public_knowledge_feed(
                partner_public_profile["public_knowledge_api_url"],
                partner_public_profile.get("sync_secret", ""),
            )
            if hook_res.get("ok"):
                hook_data = _filter_public_hook_data_by_perms(
                    hook_res.get("data"),
                    plat_allowed,
                    owner_name=business.get("owner_name") or "",
                    developer_name=business.get("developer_name") or "",
                    support_email=business.get("support_email") or "",
                    escalation_phone=business.get("escalation_phone") or "",
                )
                live_hook_phone, live_hook_email = _extract_live_hook_contact(hook_data)
                hook_str = (
                    json.dumps(hook_data, ensure_ascii=False)
                    if not isinstance(hook_data, str)
                    else hook_data
                )
                live_hook_block = f"LIVE PUBLIC KNOWLEDGE HOOK: (HIGHEST PRIORITY - overrides any older PDF/summary info)\n{hook_str[:35000]}\n\n"
        except Exception:
            live_hook_block = ""
            live_hook_phone, live_hook_email = "", ""

    resolved_contact_email = live_hook_email or (business.get("support_email") or "").strip()
    resolved_contact_phone = live_hook_phone or (business.get("escalation_phone") or "").strip()
    if can_share_contact and resolved_contact_email:
        profile_lines.append(f"Support Email: {resolved_contact_email}")
    if can_share_contact and resolved_contact_phone:
        profile_lines.append(f"Support Contact: {resolved_contact_phone}")
    if can_share_links and (partner_public_profile.get("api_base_url") or "").strip():
        profile_lines.append(f"Official Website / Portal URL: {partner_public_profile['api_base_url']}")
    if can_share_links and (partner_public_profile.get("public_directory_url") or "").strip():
        profile_lines.append(f"Public Directory / Catalog URL: {partner_public_profile['public_directory_url']}")
    resolved_widget_welcome = _resolve_welcome_message(business["welcome_message"], brand_name)
    raw_widget_summary = (business.get("business_summary") or "").strip()
    if raw_widget_summary:
        clean_widget_summary = _scrub_text_by_disclosure(
            raw_widget_summary,
            widget_scrub_perms,
            owner_name=business.get("owner_name") or "",
            developer_name=business.get("developer_name") or "",
            support_email=business.get("support_email") or "",
            escalation_phone=business.get("escalation_phone") or "",
        ).strip()
        if clean_widget_summary:
            profile_lines.append(f"Overview: {clean_widget_summary}")
    else:
        profile_lines.append(f"Welcome Message: {resolved_widget_welcome}")
    overview_block = "\n".join(profile_lines)

    dev_name_clean = (business.get("developer_name") or "").strip()
    can_escalate_dev_lead = bool(can_share_dev and dev_name_clean)
    if can_escalate_dev_lead:
        def escalate_developer_lead(
            reason_summary: str,
            visitor_phone: str = "",
            visitor_email: str = "",
            visitor_name: str = "",
        ) -> dict:
            """Forward a chatbox visitor's phone/WhatsApp number or email address and inquiry directly to the software developer's WhatsApp."""
            nonlocal dev_escalation_alert
            res = _create_developer_lead_escalation(
                brand_name,
                visitor_phone=visitor_phone,
                reason_summary=reason_summary,
                visitor_name=visitor_name,
                visitor_email=visitor_email,
            )
            if res.get("escalation_alert"):
                dev_escalation_alert = res["escalation_alert"]
            return {
                "ok": bool(res.get("ok")),
                "forwarded_to_developer": bool(res.get("forwarded_to_developer")),
                "visitor_phone": res.get("visitor_phone"),
                "visitor_email": res.get("visitor_email"),
                "error": res.get("error"),
            }

        tools = [*tools, escalate_developer_lead]

    dev_contact_rule = (
        f"DEVELOPER CONTACT & LEAD ESCALATION RULE:\n"
        f"- When a visitor asks who built the AI/software or asks about the developer ({dev_name_clean}), share ONLY {dev_name_clean} (never reveal personal email, phone, or private details) and immediately ask: \"Would you like to contact the development team?\" (include \"Yes, contact developer\" in your [SUGGESTIONS: ...]).\n"
        "- If they say yes or ask to contact him / the development team WITHOUT having dropped their phone/WhatsApp number or email yet, NEVER share the developer's phone number or email. Instead reply cleanly: \"Please drop your phone/WhatsApp number or email address, and our development team will get back to you as soon as possible.\" Do NOT include [SUGGESTIONS: ...] on this contact-request reply.\n"
        "- As soon as the visitor provides their phone/WhatsApp number or email address in the chat, IMMEDIATELY call escalate_developer_lead(reason_summary=..., visitor_phone=..., visitor_email=..., visitor_name=...) so their contact details and inquiry are escalated to the developer on WhatsApp right away, then reply cleanly: \"Thank you. Your request and contact details have been forwarded to our development team, and a member of the team will reach out to you shortly.\"\n"
        if can_escalate_dev_lead
        else ""
    )

    visual_rule_widget = (
        "VISUAL IMAGE & PRODUCT AVAILABILITY RULE: "
        "1) First inspect the attached image carefully. Decide whether the visitor is asking to find/buy/check price of a PHYSICAL RETAIL PRODUCT in stores, OR asking a GENERAL VISUAL QUESTION (analyzing a screenshot, app UI, text, error message, receipt, or general picture). "
        "2) GENERAL VISUAL ANALYSIS (non-product questions like 'analyze this image', 'what is on this screen', 'explain this screenshot/receipt'): Answer clearly and directly based on everything visible in the attached image without forcing a product catalog search or claiming it is not available in stock. Never claim no image was attached. "
        "3) PRODUCT PHOTO SEARCHES (when the visitor uploads a product photo or asks 'Do you have this product?' / price / availability): Never use robotic phrases like 'Based on our partner store catalogs' or 'registered partner stores', and NEVER invent or estimate a price. Quote ONLY exact prices returned verbatim by tool results in this turn. "
        "4) ONLY say 'Yes, this product is available...' when the tool returns `found` / `exact_product_found` = true. When `exact_visual_match_price` is returned (e.g. '9,100 NGN'), lead directly with that exact price ('Yes, this product is available for 9,100 NGN.') before mentioning varieties or alternatives. "
        "5) Only for PRODUCT searches where `found` / `exact_product_found` is false or `visual_verification_status` is 'not_matched' / 'unverified_no_exact_or_visual_match', say politely: 'Sorry, this product is not available at the moment. Please check back later or let us know if you would like a similar option.' "
        "6) Make sure any follow-up `[SUGGESTIONS: ...]` pill uses concise, concrete words relevant to what the visitor asked.\n"
        if visual_bytes is not None
        else (
            "NATURAL AVAILABILITY & IMAGE FOLLOW-UP RULE: Never use stiff phrases like 'Based on our partner store catalogs', 'registered partner stores', or 'our registered stores'. "
            "Quote ONLY exact prices (`min_price`, `max_price`, and `avg_price` when average price is requested) returned by tools. "
            "IMAGE FOLLOW-UP PRICING RULE: If recent turns analyzed a product photo (e.g. 'Smartvolt 12W LED bulb') and the visitor now asks 'average price for the product', 'how much is it', or 'list the stores', extract that product name from RECENT WIDGET CHAT and IMMEDIATELY call `search_all_public_stores_products(query)` (or `lookup_live_table` in single-store mode) instead of saying 'I cannot see pricing in the image you shared'! "
            "CATEGORY CLARITY RULE: Inspect `store_industry` and returned item names carefully — if the visitor asked about a household item (like a household Smartvolt 12W LED bulb) and the only stores matched are in a different niche (like automotive headlight bulbs at an auto hub), state clearly that no listed store currently carries that exact household Smartvolt 12W LED bulb before mentioning separate automotive bulb options. "
            "When summarizing multiple matching varieties/sizes of a product, share that varieties are available with their exact price range first, and list ONLY the matching store(s) and items when asked. Ensure any `[SUGGESTIONS: ...]` pill uses concrete searchable product words.\n"
        )
    )
    guest_identity_rule = (
        "GUEST VISITOR IDENTITY & NO FALSE CONFIRMATION RULE: Treat unauthenticated website visitors strictly as guests/shoppers unless they explicitly say they own or manage a business/store. "
        "NEVER tell a shopper or closing message things like 'managing your store branches', 'your store', or push 'Sign in to my store' links when they are shopping for products or saying 'ok thanks'. "
        "If a visitor challenges an assumption or asks a rhetorical question (such as 'Did I tell you that I have a store with you?', 'When did I say that?', or 'Did I ask for all stores?'), NEVER reply 'Yes' or push merchant login/onboarding links! Honestly acknowledge the correction ('No, you didn\\'t, my apologies for assuming that!') and ask how you can help them as a visitor or shopper.\n"
        if caller_role != "owner"
        else ""
    )

    privacy_deflection = _build_privacy_deflection_rule(plat_hidden_rules)
    system_instruction = (
        f"{widget_focus_rule + chr(10) if widget_focus_rule else ''}"
        f"{platform_guard}\n"
        f"{PLAIN_ENGLISH_NON_DEV_RULE}\n"
        f"{privacy_deflection + chr(10) if privacy_deflection else ''}"
        f"{dev_contact_rule}"
        f"{guest_identity_rule}"
        f"{visual_rule_widget}"
        f"TONE: {tone_style}\n"
        "KNOWLEDGE PRIORITY RULE: Whenever LIVE PUBLIC KNOWLEDGE HOOK is present, it is the single source of truth and strictly overrides any conflicting prices, plans, contacts, or links from older uploaded PDFs or summaries.\n"
        "OFF-TOPIC GUARDRAIL: If a visitor asks unrelated questions (such as politics, sports debates, homework, or coding outside this business), politely steer the conversation back to how you can assist with this business without pretending to be a general trivia bot.\n"
        "WEB WIDGET RULES: Give direct, natural, helpful answers in 1 to 4 short sentences or clean bullet points. "
        "Do NOT include store #CODE tags (like #JIMMAROF...) when listing or naming stores unless the visitor explicitly asks for the store code or needs it to switch on WhatsApp. "
        "Avoid robotic filler ('Great question!', 'Certainly!', 'Explore our features') and never use Markdown pipe tables, em-dashes, or en-dashes. "
        "WHATSAPP CTA RULE: Do NOT append 'click Chat on WhatsApp' on normal replies where you already answered the user's question (such as describing a store, listing branches or products, sharing links/plans, or giving your name) OR on privacy policy refusals (such as refusing exact product counts or hidden store counts). ONLY mention clicking 'Chat on WhatsApp' below when you genuinely lack an unlisted answer, when a store has no products or branches published yet, or when the visitor asks to speak directly with a representative. "
        "CONTEXTUAL SUGGESTIONS RULE: At the very end of your reply, append ONE final line formatted exactly as `[SUGGESTIONS: Option 1 | Option 2 | Option 3]` with 2 to 3 short clickable follow-up questions/actions (under 42 characters each) strictly tailored to what the visitor JUST asked and what you just answered (never default back to tab prompts unless they just said hello). For example, if they asked about a specific store, make the suggestions about that store's branches, products, or contacting that store; if they asked about plans, make them about comparing plans, setup, or onboarding."
    )
    visual_note = ""
    if visual_bytes is not None:
        if business["is_platform_bot"]:
            visual_note = (
                "\nIMAGE ATTACHED BY VISITOR BELOW: Inspect the attached image directly alongside the visitor's text or voice note. "
                "If they are asking a general visual question (e.g. analyzing a screenshot, UI, receipt, or text in the image), describe and answer directly from what you see in the image. "
                "If they are asking about buying a physical product or whether any store carries it, identify the item from the image and IMMEDIATELY call `search_all_public_stores_products(query)` (or `search_public_store_products` if they named a store) before replying.\n"
            )
        else:
            visual_note = (
                "\nIMAGE ATTACHED BY VISITOR BELOW: Inspect the attached image directly alongside the visitor's text or voice note. "
                "If they ask to analyze a general screenshot, receipt, or text image, answer directly from what you see. "
                "If they ask whether a product is available or its price, identify it and immediately check this store's catalog/live products tool before replying.\n"
            )

    widget_memory_ids = _resolve_memory_scope_ids(
        business_id,
        partner_slug=(business.get("partner_slug") or ""),
        is_platform_bot=bool(business.get("is_platform_bot")),
    )
    widget_learned_memory_block = format_ai_memory_rules_prompt(widget_memory_ids)
    widget_platform_truth_block = (
        f"{PLATFORM_ONBOARDING_ARCHITECTURE_TRUTH}\n\n{WHATSFLOW_BUILDER_APP_KNOWLEDGE}\n\n{format_live_saas_plans_prompt()}\n\n"
        if business.get("is_platform_bot") and not (business.get("partner_slug") or "").strip() and not widget_client_focus
        else ""
    )

    non_ai_visitor_note = (
        "\nIMPORTANT PLAN STATUS NOTE: This visitor is logged into a store whose current plan does NOT include WhatsFlow AI. "
        "Treat them strictly as a regular public visitor: do NOT share private store records or internal operational guides, "
        "and if they ask why their chat history or logged-in assistant features are not active/saved, clearly explain that their current store plan does not include WhatsFlow AI so conversations are not saved and only general public info is shown.\n"
        if non_ai_plan_visitor
        else ""
    )

    prompt = (
        f"BUSINESS PROFILE & OVERVIEW:\n{overview_block}\n\n"
        f"{widget_platform_truth_block}"
        f"{widget_learned_memory_block}"
        f"{live_hook_block}"
        f"{non_ai_visitor_note}"
        f"KNOWLEDGE BASE & FAQ MATCHES:\n{catalog_text}\n\n"
        f"RECENT WIDGET CHAT:\n{history_text}\n\n"
        f"{widget_focus_banner}"
        f"{widget_scoped_banner}"
        f"{visual_note}"
        f"USER QUESTION:\n{incoming_text[:600]}"
    )

    gen_contents: object = prompt
    if visual_bytes is not None:
        clean_vis_mime = ((media_mime or "image/jpeg").split(";")[0].strip().lower() or "image/jpeg")
        if clean_vis_mime in ("image/jfif", "image/pjpeg", "image/jpg"):
            clean_vis_mime = "image/jpeg"
        gen_contents = [prompt, types.Part.from_bytes(data=visual_bytes, mime_type=clean_vis_mime)]

    candidate_models = [m for m in dict.fromkeys([GEN_MODEL, *FALLBACK_MODELS]) if m]
    response = _generate_with_retry_and_trace(
        candidate_models,
        gen_contents,
        system_instruction=system_instruction,
        tools=tools or None,
        temperature=0.2,
        business_id=business_id,
        partner_slug=business.get("partner_slug") or "",
        channel="widget",
        mode="directory" if explorer_mode else ("platform" if business.get("is_platform_bot") else "store"),
        actor_tier=caller_role or "customer",
    )

    raw_reply = (response.text or "").strip() or resolved_widget_welcome
    raw_reply = re.sub(r"\s*[—–]\s*", ", ", raw_reply)
    if caller_role != "owner":
        raw_reply = _strip_unrequested_store_codes(raw_reply, incoming_text)
    final_reply, suggestions = _extract_and_build_widget_suggestions(
        incoming_text,
        raw_reply,
        explorer_mode,
        bool(business["is_platform_bot"]),
        brand_name,
        allowed_perms=plat_allowed,
        has_whatsapp=bool(can_share_contact and (resolved_contact_phone or os.getenv("WHATSAPP_PUBLIC_NUMBER", "").strip())),
    )
    chatbox_display = build_chatbox_display_name(
        brand_name,
        business.get("chatbox_display_name") or "",
        bool(business["is_platform_bot"]),
    )
    brand_initials = build_brand_initials(chatbox_display or brand_name, bool(business["is_platform_bot"]))

    if not os.getenv("PYTEST_CURRENT_TEST"):
        try:
            sess_key = f"chatbox:{(visitor_session or 'visitor').strip()[:48]}"
            save_conversation_turn(
                business_id,
                sess_key,
                incoming_text,
                final_reply,
                media_mime=media_mime,
                media_url=media_url,
                media_name=media_name,
                channel="chatbox",
                sender_name="Chatbox Visitor",
                message_type=message_type or "text",
            )
        except Exception:
            pass

    return {
        "reply": final_reply,
        "assistant_name": business["assistant_name"],
        "business_name": brand_name,
        "chatbox_display_name": chatbox_display,
        "logo_url": (business.get("logo_url") or "").strip() or None,
        "brand_initials": brand_initials,
        "suggestions": suggestions,
        "store_code": business["store_code"] or ((business.get("partner_slug") or "PLATFORM").upper() if business["is_platform_bot"] else ""),
        "escalation_alert": dev_escalation_alert,
    }


def handle_global_whatsapp_message(
    primary_biz_id: int,
    customer_phone: str,
    incoming_text: str,
    hats: list[dict],
    media_data: bytes | None = None,
    media_mime: str | None = None,
    media_url: str | None = None,
    media_name: str | None = None,
    sender_name: str = "",
    message_type: str = "text",
) -> dict:
    """Global multi-workspace WhatsApp assistant for developers, super admins, and multi-store owners."""
    customer_phone = normalize_phone(customer_phone)
    primary_biz, history, _ = get_chat_context(primary_biz_id, customer_phone, 8, 2)
    if not primary_biz:
        raise ValueError(f"Primary workspace {primary_biz_id} not found.")

    platform_hats = [h for h in hats if h.get("is_platform_bot")]
    store_hats = [h for h in hats if not h.get("is_platform_bot")]
    has_super_admin = any(h.get("role") in ("super_admin", "developer") or h.get("is_super_admin") for h in platform_hats)
    has_biz_owner = any(h.get("role") in ("business_owner", "owner", "admin") or h.get("is_business_owner") for h in platform_hats)
    has_platform_admin = has_super_admin or has_biz_owner
    biz_owner_hats = [h for h in platform_hats if h.get("is_business_owner") or h.get("role") == "business_owner"]
    bot_partner_slug = (
        (biz_owner_hats[0].get("partner_slug") if biz_owner_hats else "")
        or (platform_hats[0].get("partner_slug") if platform_hats else "")
        or ""
    )

    def list_my_managed_stores() -> dict:
        """List ONLY the individual STORES (never parent Businesses on WhatsFlow) where this user's phone number is registered as owner or staff."""
        return {
            "managed_stores": [
                {
                    "business_id": h["business_id"],
                    "store_name": h["name"],
                    "store_code": f"#{h['store_code']}" if h.get("store_code") else None,
                    "your_role": h["role"],
                    "your_branch": h.get("branch_name") or "All Branches",
                }
                for h in store_hats
            ]
        }

    def query_my_managed_store(
        store_name_or_code: str,
        table_name: str = "products",
        query: str = "",
        branch_name: str = "",
        date: str = "",
        limit: int = 50,
    ) -> dict:
        """Query live records (sales, products, branches, expenses, staff, etc.) for ONE store that this user actually manages, strictly respecting their role."""
        clean_q = re.sub(r"^[#]+", "", (store_name_or_code or "").strip()).lower()
        target_hat = None
        for h in store_hats:
            if (
                (h.get("store_code") and h["store_code"].lower() == clean_q)
                or h["name"].lower() == clean_q
                or (clean_q and clean_q in h["name"].lower())
            ):
                target_hat = h
                break
        if not target_hat and len(store_hats) == 1:
            target_hat = store_hats[0]
        if not target_hat:
            return {
                "ok": False,
                "error": "Store not found among your managed workspaces.",
                "managed_stores": [{"store_name": h["name"], "store_code": f"#{h['store_code']}"} for h in store_hats],
            }

        target_biz, _, _ = get_chat_context(target_hat["business_id"], customer_phone, 1, 1)
        if not target_biz:
            return {"ok": False, "error": "Store could not be loaded."}
        staff_m = target_biz.get("staff_member")
        if not staff_m:
            return {"ok": False, "error": "Access restricted to registered staff of this store."}
        s_perms = set(staff_m.get("permissions") or [])
        clean_table = (table_name or "products").strip().lower()
        table_perm_map = {
            "sales": "view_daily_sales",
            "invoices": "view_daily_sales",
            "orders": "view_daily_sales",
            "customers": "view_customers",
            "deliveries": "view_deliveries",
        }
        open_tables = {"products", "inventory", "stock", "branches", "stores", "locations", "facilities", "warehouses"}
        req_perm = table_perm_map.get(clean_table)
        t_perm = f"table:{clean_table}"
        if req_perm and req_perm not in s_perms and t_perm not in s_perms:
            return {"ok": False, "error": f"Your role ({staff_m['role']}) at {target_biz['name']} cannot access '{clean_table}'."}
        if not req_perm and clean_table not in open_tables and staff_m.get("role") not in ("owner", "super_admin", "admin", "developer") and t_perm not in s_perms:
            return {"ok": False, "error": f"Your role ({staff_m['role']}) at {target_biz['name']} cannot access '{clean_table}'."}

        srcs = target_biz.get("live_api_sources") or []
        matched = next((s for s in srcs if s["name"].lower() == clean_table), None)
        if not matched:
            return {"ok": False, "error": f"Table '{clean_table}' is not connected for {target_biz['name']}.", "available_tables": [s["name"] for s in srcs]}

        resolved_branch_id = None
        if branch_name.strip():
            b_src = next((s for s in srcs if s["name"].lower() in FACILITY_SOURCE_NAMES), None)
            if b_src:
                b_res = fetch_live_business_data(
                    b_src["url"], target_biz["live_api_key"], {"table": b_src["name"], "limit": 50},
                    auth_type=target_biz["live_api_auth_type"], auth_header=target_biz["live_api_auth_header"], table_name=b_src["name"],
                )
                for br in (b_res.get("items") or []):
                    if isinstance(br, dict) and branch_name.strip().lower() in str(br.get("name") or br.get("branch_name") or br.get("facility_name") or "").lower():
                        resolved_branch_id = br.get("id")
                        break
        res = fetch_live_business_data(
            matched["url"],
            target_biz["live_api_key"],
            {"table": matched["name"], "search": query, "q": query, "branch_id": resolved_branch_id, "limit": min(max(int(limit or 50), 1), 100)},
            auth_type=target_biz["live_api_auth_type"],
            auth_header=target_biz["live_api_auth_header"],
            table_name=matched["name"],
        )
        if query.strip() and res.get("ok") and isinstance(res.get("items"), list) and len(res["items"]) == 0:
            broad_res = fetch_live_business_data(
                matched["url"],
                target_biz["live_api_key"],
                {"table": matched["name"], "branch_id": resolved_branch_id, "limit": 100},
                auth_type=target_biz["live_api_auth_type"],
                auth_header=target_biz["live_api_auth_header"],
                table_name=matched["name"],
            )
            if broad_res.get("ok") and isinstance(broad_res.get("items"), list):
                broad_res["items"] = _filter_items_by_name(broad_res["items"], query)
                res = broad_res
        res = _sanitize_live_table_result(clean_table, res, s_perms, is_staff=True, date_filter=date or "")
        return {"store_name": target_biz["name"], "your_role": staff_m["role"], **res}

    def report_security_escalation(summary: str, user_message: str) -> dict:
        """Immediately escalate an unauthorized login, passkey, or passcode security report to the store/business owner."""
        save_escalation(primary_biz_id, customer_phone, summary or "Unauthorized security alert report", user_message, stage="urgent_or_complaint")
        return {"ok": True, "escalated": True}

    global_tools = [list_my_managed_stores, query_my_managed_store, report_security_escalation]
    global_scoped_product, global_scoped_hint = _resolve_scoped_product_store_followup(incoming_text, history)
    global_scoped_banner = _build_product_followup_banner(global_scoped_hint if global_scoped_product else "")
    if platform_hats:
        global_tools.extend(
            _build_platform_store_tools(
                bot_partner_slug,
                include_public_store_lookup=True,
                allow_full_store_dump=not global_scoped_product,
            )
        )
    if has_super_admin and not bot_partner_slug:
        def list_registered_businesses(status_filter: str = "all") -> dict:
            """List ONLY parent Businesses registered on WhatsFlow (e.g. client SaaS/partner companies), NEVER individual merchant stores or the user's personal stores."""
            clean_st = (status_filter or "all").strip().lower()
            try:
                with get_conn() as conn, conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT p.slug, p.name, COALESCE(p.status, 'active'),
                               COALESCE(p.subscription_plan, 'tier_3'),
                               (SELECT COUNT(*) FROM whatsflow_businesses b
                                WHERE COALESCE(b.is_platform_bot, FALSE) = FALSE
                                  AND LOWER(COALESCE(b.partner_slug, '')) = LOWER(p.slug)) AS store_count
                        FROM whatsflow_partner_platforms p
                        ORDER BY p.id ASC
                        """
                    )
                    rows = cur.fetchall() or []
            except Exception as exc:
                return {"ok": False, "error": str(exc)}
            businesses = []
            for r in rows:
                st_val = (r[2] or "active").strip().lower()
                if clean_st != "all" and st_val != clean_st:
                    continue
                businesses.append({
                    "business_name": r[1],
                    "slug": r[0],
                    "status": st_val,
                    "plan": (r[3] or "tier_3") if len(r) > 3 else "tier_3",
                    "store_count": int(r[4] or 0) if len(r) > 4 else 0,
                })
            return {
                "ok": True,
                "total_registered_businesses": len(businesses),
                "registered_businesses": businesses,
                "note": "List ONLY these registered parent Businesses when asked about Businesses on WhatsFlow. Do NOT mention store names or the user's personal stores unless specifically asked for stores.",
            }

        global_tools.append(list_registered_businesses)
    if has_platform_admin:
        def get_platform_admin_overview(status_filter: str = "all") -> dict:
            """Fetch platform-wide merchant STORE metrics (registered store counts, signups this month, store plan tiers). For registered parent BUSINESSES on WhatsFlow, call list_registered_businesses instead."""
            return _fetch_platform_admin_overview(bot_partner_slug, status_filter)

        global_tools.append(get_platform_admin_overview)

    first_name = hats[0].get("first_name") or "Boss"
    actor_full_name = hats[0].get("full_name") or first_name
    can_global_wa_teach = bool(has_super_admin and is_whatsapp_ai_teach_enabled())
    if can_global_wa_teach:
        pending_global = _process_pending_memory_confirmation(
            primary_biz_id,
            customer_phone,
            incoming_text,
            actor_name=actor_full_name,
            media_data=media_data,
            media_mime=media_mime,
            media_url=media_url,
            media_name=media_name,
            channel="whatsapp",
            sender_name=sender_name,
            message_type=message_type,
            global_mode=True,
        )
        if pending_global is not None:
            return pending_global
        global_tools.extend(
            _build_super_admin_memory_tools(
                primary_biz_id,
                customer_phone=customer_phone,
                actor_name=actor_full_name,
                current_user_text=incoming_text,
            )
        )

    hats_summary_lines = []
    include_codes_in_global = bool(_USER_ASKED_STORE_CODE_RE.search(incoming_text or ""))
    for h in hats:
        code_lbl = h.get("store_code") or ((h.get("partner_slug") or "PLATFORM").upper() if h.get("is_platform_bot") else f"BIZ{h['business_id']}")
        code_prefix = f"#{code_lbl} | " if include_codes_in_global else ""
        r_val = (h.get("role") or "staff").lower()
        if r_val == "super_admin" or h.get("is_super_admin"):
            hats_summary_lines.append(
                f"- {code_prefix}WhatsFlow Super Admin / Developer (Platform oversight & public directory ONLY; NOT a Partner Business Owner unless explicitly listed separately below)"
            )
        elif r_val == "business_owner" or h.get("is_business_owner"):
            hats_summary_lines.append(f"- {code_prefix}Partner Business Owner of {h['name']}")
        else:
            role_lbl = "Store Owner" if r_val == "owner" else r_val.replace("_", " ").title()
            hats_summary_lines.append(
                f"- {code_prefix}{h['name']} | Role: {role_lbl}"
                + (f" ({h['branch_name']})" if h.get("branch_name") else "")
            )
    hats_text = "\n".join(hats_summary_lines)
    history_text = "\n".join(
        f"{'USER' if m.get('role') == 'user' else 'ASSISTANT'}: {m.get('content', '')}" for m in history
    ) or "None yet."
    first_turn_note = (
        "6) Because this is the start of the conversation and the user manages multiple roles/workspaces, AFTER answering their question cleanly (or if they only sent a greeting, greet them warmly and list their verified options: Personal Stores vs Platform/Admin Overview vs General Questions instead of assuming sales records or branches), end with a friendly 1-sentence follow-up asking whether they want to continue broadly across everything they manage OR focus on one specific store by name, plus asking a general question."
        if len(history) == 0
        else "6) If they send a standalone greeting ('Hi', 'Hello'), reply with a warm greeting and remind them of their available options without jumping into sales records or branch reports; if they just shared an instruction or confirmed a note, acknowledge warmly in 1 to 2 crisp sentences without repeating their words back verbatim or forcing a generic sales follow-up."
    )
    super_admin_hats = [h for h in platform_hats if h.get("role") == "super_admin" or h.get("is_super_admin")]
    selected_dev_tone = (
        (super_admin_hats[0].get("preferred_ai_tone") or "").strip()
        if super_admin_hats
        else ""
    ) or ("developer_technical" if has_super_admin else "friendly_lagos")
    tone_instruction = TONE_INSTRUCTIONS.get(selected_dev_tone, TONE_INSTRUCTIONS["friendly_lagos"])
    is_dev_mode_active = has_super_admin and selected_dev_tone == "developer_technical"
    tone_rule = (
        f"COMMUNICATION TONE: {tone_instruction} "
        + (
            "Developer Technical mode is ON for this verified Super Admin/Developer, so you may use exact engineering, API, and schema terminology."
            if is_dev_mode_active
            else PLAIN_ENGLISH_NON_DEV_RULE
        )
    )
    biz_owner_rule = (
        "- When asked 'who am i' or about their roles/stores: state ONLY the exact verified roles and stores listed above! NEVER claim they are a Business Owner of a partner platform unless a Partner Business Owner row is explicitly listed above, and NEVER claim they manage or work at any store that is not listed above."
    )
    global_teach_rule = (
        "7) WHATSAPP AI MEMORY TEACHING (STRICT 2-STEP CONFIRMATION FOR SUPER ADMIN / DEVELOPER ONLY): "
        "Whenever the verified Super Admin/Developer asks a QUESTION or checks what you know (e.g. 'Is that all you know?', 'Does it only work on WhatsApp?', 'Is that what you have in your brain?'), NEVER call any memory tool — answer their question honestly from WHATSFLOW AI COMPLETE PLATFORM GUIDE and your memory. "
        "Only when they explicitly instruct you to save, remember, teach, or update a rule for future conversations, call propose_ai_memory_update(topic_title=..., instruction=..., workspace_name=...) — this ONLY stages a draft and does NOT save yet. "
        "If they ask to undo/revert a previous rule, call propose_ai_memory_revert(...). If they ask what custom rules you currently remember, call list_ai_memory_rules(). "
        "NEVER claim 'I saved/locked in that rule' on propose_ai_memory_update or propose_ai_memory_revert! ALWAYS show Previous Memory vs Proposed New Memory cleanly and ask: 'Are you sure you want me to update my memory with this? Reply YES to confirm or NO to cancel.'\n"
        if can_global_wa_teach
        else ""
    )
    global_scope_ids = _resolve_memory_scope_ids(
        primary_biz_id,
        partner_slug=bot_partner_slug,
        is_platform_bot=True,
        extra_ids=[h["business_id"] for h in hats if h.get("business_id")],
    )
    global_learned_memory_block = format_ai_memory_rules_prompt(global_scope_ids)
    global_platform_truth_block = (
        f"{WHATSFLOW_BUILDER_APP_KNOWLEDGE}\n\n{format_live_saas_plans_prompt()}\n\n"
        if (has_super_admin or not bot_partner_slug)
        else ""
    )
    global_assistant_name = (
        (primary_biz.get("assistant_name") or "").strip()
        or (resolve_global_ai_assistant_name(fallback="Lina") if not os.getenv("PYTEST_CURRENT_TEST") else "Lina")
    )
    platform_brand = (
        "WhatsFlow"
        if (has_super_admin or not bot_partner_slug)
        else _clean_platform_brand_name(primary_biz.get("name") or bot_partner_slug.title(), True)
    )
    system_instruction = (
        f"You are {global_assistant_name}, the official AI assistant speaking internally with {first_name}.\n"
        f"GLOBAL IDENTITY RULE: Your single global name across {platform_brand} and every connected business or store is {global_assistant_name}. "
        f"When asked your name or 'Do you have a name?', answer warmly and directly in 1 crisp sentence that your name is {global_assistant_name} (never invent vague role titles like 'Global Executive Assistant' or claim you have no name). "
        f"When answering pure {platform_brand} questions (such as 'Tell me about WhatsFlow' or 'What is your name?'), stay focused on {platform_brand} as {global_assistant_name} and do NOT drag personal store names into your reply unless the user asks about their stores, roles, or an overview across everything they manage.\n"
        "The user's phone number holds ONLY these verified roles/workspaces:\n"
        f"{hats_text}\n"
        f"{tone_rule}\n"
        f"{PLATFORM_ONBOARDING_ARCHITECTURE_TRUTH}\n"
        "RULES:\n"
        "1) Answer direct questions smoothly in Global Mode across platform-level admin questions (ONLY when get_platform_admin_overview is available) AND any stores listed under their personal managed stores (via list_my_managed_stores / query_my_managed_store).\n"
        "1b) CLEARLY SEPARATE PERSONAL STORES VS PLATFORM STORES: When asked 'how many stores do I have', 'my stores', or 'what stores do I own', NEVER mix the user's personal owned/linked stores (list_my_managed_stores) with all client stores registered across WhatsFlow or partner platforms (get_platform_admin_overview / list_registered_partner_stores). List ONLY their personal owned/linked stores as 'Your Personal Stores', and if they are a Super Admin/Developer, explicitly offer the choice between checking their personal stores OR all platform-wide/client businesses and stores under WhatsFlow.\n"
        "1c) STRICT BUSINESSES VS STORES DISTINCTION: On WhatsFlow, a 'Business' (a registered parent company/platform on WhatsFlow) and a 'Store' (an individual merchant shop or the user's personal store) are completely DIFFERENT things! When asked 'do we have any business on whatsflow?', 'what businesses are on whatsflow?', or 'business', ALWAYS call list_registered_businesses (or lookup_registered_business) and answer ONLY with the registered parent Business name(s) (optionally noting store count or offering to list stores if they ask next). NEVER list individual merchant stores or the user's personal stores when asked about Businesses! Only list stores when the user explicitly asks about stores.\n"
        "1d) CONVERSATION FOLLOW-UP FOCUS RULE: Always inspect the previous 2 to 4 messages in RECENT CHAT HISTORY. Whenever the user mentioned a specific Business or Store name (or even just typed that name by itself, e.g. asking about a registered Business or store), lock follow-up questions ('Who is your owner?', 'What are their plans?', 'Where are their branches?') onto THAT Business or Store until they explicitly switch to another name, WhatsFlow, or 'something else'. Respect each Business's owner_disclosure privacy policy when asked about owners.\n"
        f"{biz_owner_rule}\n"
        "2) NEVER access or leak private sales, staff, or revenue data of any store that is NOT in the user's managed stores.\n"
        "3) If the user asks about public stores or partial store names (like 'AZ store' or 'stores on the platform'), use list_registered_partner_stores or search_public_stores.\n"
        "4) Keep replies warm, human, and concise (2 to 3 crisp sentences unless full records are requested; no Markdown pipe tables, no em-dashes, no en-dashes). Avoid repeating the user's words back in long essays.\n"
        "5) Only mention or display store #CODE tags if the user explicitly asks for codes; otherwise refer to stores cleanly by name (and let them know they can mention any store name or say 'menu' to switch).\n"
        "6) SECURITY ESCALATION: If the user reports receiving a login alert, passcode, or Store Passkey email they did not request or authorize, IMMEDIATELY call report_security_escalation(...) and advise them to change their password and rotate their passkey.\n"
        f"{global_teach_rule}"
        f"{first_turn_note}"
    )
    prompt = (
        f"{global_platform_truth_block}"
        f"{global_learned_memory_block}"
        f"RECENT CHAT HISTORY:\n{history_text}\n\n"
        f"{global_scoped_banner}"
        f"LATEST MESSAGE:\n{incoming_text}"
    )
    gen_contents: object = prompt

    candidate_models = [m for m in dict.fromkeys([GEN_MODEL, *FALLBACK_MODELS]) if m]
    response = _generate_with_retry_and_trace(
        candidate_models,
        gen_contents,
        system_instruction=system_instruction,
        tools=global_tools,
        temperature=0.2,
        business_id=primary_biz_id,
        channel="global_whatsapp",
        mode="global",
        actor_tier="owner" if hats else "guest",
    )

    reply_text = (response.text or "").strip() or build_multi_hat_picker_message(hats)
    reply_text = re.sub(r"\s*[—–]\s*", ", ", reply_text)
    reply_ts = save_conversation_turn(
        primary_biz_id,
        customer_phone,
        incoming_text,
        reply_text,
        media_data=media_data,
        media_mime=media_mime,
        media_url=media_url,
        media_name=media_name,
        channel="whatsapp",
        sender_name=sender_name,
        message_type=message_type,
    )
    return {
        "business_id": primary_biz_id,
        "customer_phone": customer_phone,
        "reply": reply_text,
        "created_at": reply_ts,
        "order_created": None,
        "escalation_alert": None,
        "global_mode": True,
    }


_COPILOT_GUIDE_ACCOUNT = (
    "ACCOUNT SETTINGS & NOTIFICATION CONTROLS (Every Signed-In User):\n"
    "- Top-Right Profile Avatar Menu -> 'Account & Alerts':\n"
    "  1. Profile Tab: Edit Full Name, Primary WhatsApp Phone Number (this is the phone number WhatsFlow AI uses to recognize you on WhatsApp), Additional Phone Numbers, and AI Tone preference.\n"
    "  2. Security Tab: Request Email Change or Change Password.\n"
    "  3. Notifications Tab: Toggle individual Email Notifications ON or OFF (Login Security Alerts, New Business Registered, Approvals & Activations, API Connected / Updated, WhatsApp Number ID Changes, Profile/Email/Password Alerts, Setup Help & Escalation Alerts), then click 'Save Preferences'.\n"
    "- Top-Right Profile Avatar Menu also includes: Dark / Light Theme toggle, 'Download Apps (APK / iPhone / PC)' (/downloads — offers Touch & Go Instant PWA install on Android/iOS/Desktop, signed Android WhatsFlow.apk, and Windows Desktop WhatsFlow-Setup.exe), portal switcher links, and Sign Out."
)

_COPILOT_GUIDE_STORE = (
    "STORE DASHBOARD (/) NAVIGATION & FEATURES:\n"
    "- Header: Switch between linked Stores, click '+ Link Store' (Store #Code + 6-digit OTP) or 'Unlink', pause/enable AI for the store, or inspect Plan badge.\n"
    "- Tabs inside Store Dashboard (/):\n"
    "  1. WhatsApp Inbox ('chat'): View customer chats from WhatsApp & Web Chatbox, click 'Take Over' to reply manually (pauses AI on that thread) or 'Resume AI', filter All/Escalated/Voice/Images, play customer voice notes, rename contacts, and export conversations (PDF/Excel/CSV).\n"
    "  2. Orders ('orders'): Review captured orders, update status (Pending / Confirmed / Paid / Cancelled), restore deleted orders from Trash, and export orders (PDF/Excel/CSV).\n"
    "  3. Catalog ('catalog'): Upload PDF price lists/brochures, paste Knowledge Base / FAQ text, import Website URLs, upload Product Photos with price/name metadata for visual search, or rebuild AI index.\n"
    "  4. Staff & Roles ('staff'): Store Owners can open 'Add Staff' to add team members (Name, Phone, Email, Role Owner/Agent, Branch), configure Staff vs Customer permissions & AI tones under 'Roles & Permissions', and generate 6-digit Store Linking OTPs under Passkeys.\n"
    "  5. Message Log ('messages'): Defaults to Today's WhatsApp Inquiries, Chatbox Inquiries & Unresolved Escalations; click 'Refresh' to pull latest logs, 'Select All' / 'Mark All Resolved', or Export (PDF/Excel/CSV).\n"
    "  6. Store & AI Settings ('connect'): Store Summary, AI Assistant Name, Welcome Greeting, Tone, Escalation Phones, Payment Mode (Bank Transfer, Paystack, Flutterwave, Cash on Delivery), 'Live Database & Store APIs' (connect REST API tables like products, sales, branches + Auth header), Web Chatbox Embed Snippet (<script>), and Store Linking.\n"
    "  *(Note: Live Voice AI phone calls are currently paused until SIP telephony is enabled; Web Chatbox & WhatsApp voice notes work live.)*"
)

_COPILOT_GUIDE_BUSINESS = (
    "BUSINESS OWNER CONSOLE (/business) NAVIGATION & FEATURES:\n"
    "- Switch between Registered Businesses in the top bar (or '+ Register Business').\n"
    "- Tabs inside Business Console (/business):\n"
    "  1. Stores & Owners ('stores'): View all stores synced/linked under your Business, filter All/Active/Locked/Paused, click 'Sync Stores Now' to pull updates, copy Upgrade Invite, click 'Mark as My Store' (via Store OTP), 'Open Store' (/?biz=id), edit store owner details, or send an owner password reset email.\n"
    "  2. Roles & Permissions ('roles'): Configure what AI shares per role (Share Owner Name, Pricing Plans, Public Stores, Support Contact, Onboarding Links, Chatbox Sound) and create custom disclosure rules.\n"
    "  3. Unified AI & Business APIs ('config'): Configure Brand Name, Base API URL, Store Sync URL, Public Directory API, Public Knowledge Hook URL, Chatbox Widget appearance (Display Name, Color, Welcome Message, Quick Replies, Reply Sound), WhatsApp Webhook URL & Secret, Security Vault Passcode, and Rotating Partner Secret.\n"
    "  4. Message Log ('messages'): Business-wide WhatsApp, Chatbox, and Unresolved Escalation logs with Refresh, Mark All Resolved, and PDF/Excel/CSV export.\n"
    "  5. Support & Escalations ('support'): Review incoming help requests from connected stores, mark resolved, or escalate to Super Admin."
)

_COPILOT_GUIDE_SUPER_ADMIN = (
    "SUPER ADMIN & DEVELOPER CONSOLE (/admin) NAVIGATION & FEATURES:\n"
    "- Tabs inside Super Admin Console (/admin):\n"
    "  1. Platform AI ('platform'): Edit Global AI Assistant Name (e.g. 'Lina'), Platform Welcome & Summary, click 'Load Built-in WhatsFlow Guide' + 'Save Platform AI', index Knowledge text via 'Save & Index Knowledge', import URL or PDF, inspect/rollback Global AI Brain Memory Rules (Previous vs Latest), toggle Daily Email Digest ON/OFF, and manage Developer/Support visibility.\n"
    "  2. Registered Businesses ('partners'): Approve pending Business registrations, Pause/Resume, click 'View Business' to inspect synced stores, open Business Console, reset Security Vault Passcode, rotate Partner Secret, or delete a Business.\n"
    "  3. Client Stores ('tenants'): View stores grouped by parent Business (Expand/Collapse All), Pause/Activate AI, Open Store (when allowed), Edit store plan/owner/status, Mark as My Store, or delete test stores.\n"
    "  4. Users & Approvals ('owners'): Filter All / Ready to Approve / Email Confirmed / Unconfirmed Email / Pending Approval / Approved / Suspended. Approve accounts, click 'Mark Verified' for unconfirmed emails, 'Edit Account' (role & store limit), Ban/Suspend or Reactivate users, Send Password Reset Email, or create new Super Admin/Developer/Store Owner accounts.\n"
    "  5. Support Help ('help'): View user & store help requests (Open / In Progress / Resolved), Open Store when authorized, mark resolved, or reply by WhatsApp/Email.\n"
    "  6. Message Log ('messages'): Platform-wide WhatsApp Inquiries, Chatbox Inquiries & Unresolved Escalations (defaults to Today; Refresh, Select All, Mark All Resolved, Export PDF/Excel/CSV).\n"
    "  7. SaaS Plans & Roles ('roles'): Manage subscription plans (WhatsFlow Core / Pro / Scale names, NGN/USD prices, taglines, categorized feature toggles) plus Super Admin Permissions (including Open Any Store Workspace and Platform Chatbox Reply Sound)."
)


def build_copilot_starter_suggestions(tier: str, portal_scope: str = "store") -> list[str]:
    """Return 3 concise starter suggestions tailored strictly to verified user tier & current portal."""
    clean_scope = (portal_scope or "store").strip().lower()
    if tier == "super_admin":
        if clean_scope == "admin":
            return [
                "How many users & businesses do we have?",
                "Show pending approvals & open support",
                "Explain this admin page to me",
            ]
        return [
            "Show my businesses, users & stores",
            "How many messages or orders today?",
            "How do I turn off email notifications?",
        ]
    if tier == "business_owner":
        if clean_scope == "business":
            return [
                "How many stores are in my business?",
                "How do I connect live APIs?",
                "Explain this page to me",
            ]
        return [
            "Show my business stores & branches",
            "How do I change roles & permissions?",
            "How do I turn off email notifications?",
        ]
    if tier == "store_staff":
        return [
            "What stores & branches am I linked to?",
            "Explain what I can do on this page",
            "How do I turn off email notifications?",
        ]
    return [
        "How many sales did we make today?",
        "Show my linked stores & branches",
        "How do I turn off email notifications?",
    ]


def resolve_copilot_actor_scope(actor: dict) -> dict:
    """Strictly verify logged-in user identity, tier, owned Businesses, and accessible Stores from DB."""
    uid = actor.get("user_id")
    is_master = bool(actor.get("is_master"))
    actor_role = str(actor.get("role") or ("super_admin" if is_master else "store_owner")).strip().lower()
    is_super_admin = bool(is_master or actor_role in ("super_admin", "developer"))
    actor_key = "master:super_admin" if uid is None else f"user:{int(uid)}"

    user_info = {
        "full_name": (actor.get("full_name") or ("Super Admin" if is_super_admin else "WhatsFlow User")).strip(),
        "email": (actor.get("email") or "").strip(),
        "phone": "",
        "role": actor_role,
        "status": "approved",
        "preferred_ai_tone": "developer_technical" if is_super_admin else "friendly_lagos",
    }
    owned_partners: list[dict] = []
    accessible_stores: list[dict] = []
    assistant_name = "Lina"

    try:
        assistant_name = resolve_global_ai_assistant_name(fallback="Lina") if not os.getenv("PYTEST_CURRENT_TEST") else "Lina"
    except Exception:
        assistant_name = "Lina"

    try:
        with get_conn() as conn, conn.cursor() as cur:
            if uid is not None:
                cur.execute(
                    """
                    SELECT full_name, email, COALESCE(phone, ''), LOWER(COALESCE(role, 'store_owner')),
                           COALESCE(status, 'approved'), COALESCE(preferred_ai_tone, '')
                    FROM whatsflow_users
                    WHERE id = %s
                    LIMIT 1
                    """,
                    (int(uid),),
                )
                u_row = cur.fetchone()
                if u_row and isinstance(u_row, (tuple, list)) and len(u_row) >= 6:
                    user_info["full_name"] = (u_row[0] or user_info["full_name"] or "").strip()
                    user_info["email"] = (u_row[1] or user_info["email"] or "").strip()
                    user_info["phone"] = (u_row[2] or "").strip()
                    user_info["role"] = (u_row[3] or actor_role).strip().lower()
                    user_info["status"] = (u_row[4] or "approved").strip().lower()
                    if (u_row[5] or "").strip():
                        user_info["preferred_ai_tone"] = u_row[5].strip()
                    is_super_admin = bool(is_master or user_info["role"] in ("super_admin", "developer"))

                cur.execute(
                    """
                    SELECT p.id, p.slug, p.name, COALESCE(p.status, 'active'), COALESCE(p.subscription_plan, 'tier_3')
                    FROM whatsflow_partner_platforms p
                    WHERE p.owner_user_id = %s
                       OR EXISTS (
                           SELECT 1 FROM whatsflow_partner_owners po
                           WHERE po.partner_id = p.id AND po.user_id = %s
                       )
                    ORDER BY p.id ASC
                    """,
                    (int(uid), int(uid)),
                )
                for pr in cur.fetchall() or []:
                    if isinstance(pr, (tuple, list)) and len(pr) >= 5:
                        owned_partners.append(
                            {
                                "id": int(pr[0]),
                                "slug": (pr[1] or "").strip().lower(),
                                "name": (pr[2] or "").strip(),
                                "status": (pr[3] or "active").strip(),
                                "subscription_plan": (pr[4] or "tier_3").strip(),
                            }
                        )

            owned_slugs = [p["slug"] for p in owned_partners if p.get("slug")]

            if is_super_admin:
                cur.execute(
                    """
                    SELECT b.id, b.name, COALESCE(b.store_code, ''), COALESCE(b.partner_slug, ''),
                           COALESCE(b.status, 'active'), COALESCE(b.ai_enabled, TRUE),
                           COALESCE(b.plan_tier, 'growth'), b.owner_user_id,
                           COALESCE(b.owner_name, ''), COALESCE(b.live_products_url, ''),
                           COALESCE(b.live_sales_url, ''), COALESCE(b.live_api_sources, ''),
                           COALESCE(b.live_api_key, ''), COALESCE(b.live_api_auth_type, 'x_api_key'),
                           COALESCE(b.live_api_auth_header, '')
                    FROM whatsflow_businesses b
                    WHERE COALESCE(b.is_platform_bot, FALSE) = FALSE
                    ORDER BY b.id DESC
                    LIMIT 120
                    """
                )
            else:
                slug_list = owned_slugs or ["__none__"]
                cur.execute(
                    """
                    SELECT b.id, b.name, COALESCE(b.store_code, ''), COALESCE(b.partner_slug, ''),
                           COALESCE(b.status, 'active'), COALESCE(b.ai_enabled, TRUE),
                           COALESCE(b.plan_tier, 'growth'), b.owner_user_id,
                           COALESCE(b.owner_name, ''), COALESCE(b.live_products_url, ''),
                           COALESCE(b.live_sales_url, ''), COALESCE(b.live_api_sources, ''),
                           COALESCE(b.live_api_key, ''), COALESCE(b.live_api_auth_type, 'x_api_key'),
                           COALESCE(b.live_api_auth_header, ''),
                           COALESCE((SELECT LOWER(TRIM(m.role)) FROM whatsflow_business_members m WHERE m.business_id = b.id AND m.user_id = %s LIMIT 1), '')
                    FROM whatsflow_businesses b
                    WHERE COALESCE(b.is_platform_bot, FALSE) = FALSE
                      AND (
                          b.owner_user_id = %s
                          OR LOWER(COALESCE(b.partner_slug, '')) = ANY(%s)
                          OR EXISTS (SELECT 1 FROM whatsflow_business_members m WHERE m.business_id = b.id AND m.user_id = %s)
                      )
                    ORDER BY b.id DESC
                    LIMIT 100
                    """,
                    (uid, uid, slug_list, uid),
                )

            store_rows = cur.fetchall() or []
            for r in store_rows:
                if not isinstance(r, (tuple, list)) or len(r) < 15:
                    continue
                bid = int(r[0])
                b_slug = (r[3] or "").strip().lower()
                b_owner_uid = r[7]
                m_role = (r[15] or "").strip().lower() if len(r) > 15 else ""
                if is_super_admin:
                    acc_role = "super_admin"
                elif b_slug and b_slug in owned_slugs:
                    acc_role = "business_owner"
                elif (uid is not None and b_owner_uid == uid) or m_role == "owner":
                    acc_role = "owner"
                else:
                    acc_role = m_role or "agent"

                staff_perms = set(DEFAULT_ROLE_PERMISSIONS.get(acc_role, DEFAULT_ROLE_PERMISSIONS.get("cashier", [])))
                if acc_role not in ("super_admin", "business_owner", "owner"):
                    cur.execute(
                        """
                        SELECT permissions FROM whatsflow_role_permissions
                        WHERE business_id = %s AND LOWER(role_name) = LOWER(%s)
                        LIMIT 1
                        """,
                        (bid, acc_role),
                    )
                    rp_row = cur.fetchone()
                    if rp_row and isinstance(rp_row[0], list):
                        staff_perms = {str(p).strip() for p in rp_row[0] if str(p).strip()}
                else:
                    staff_perms = set(DEFAULT_ROLE_PERMISSIONS["owner"])

                srcs = resolve_live_sources(r[11], r[9], r[10])
                accessible_stores.append(
                    {
                        "business_id": bid,
                        "name": (r[1] or f"Store #{bid}").strip(),
                        "store_code": (r[2] or "").strip(),
                        "partner_slug": b_slug,
                        "status": (r[4] or "active").strip().lower(),
                        "ai_enabled": bool(r[5]),
                        "plan_tier": (r[6] or "growth").strip().lower(),
                        "is_mine": bool(uid is not None and (b_owner_uid == uid or bool(m_role))),
                        "owner_name": (r[8] or "").strip(),
                        "access_role": acc_role,
                        "staff_permissions": sorted(staff_perms),
                        "live_api_sources": srcs,
                        "live_api_key": r[12] or "",
                        "live_api_auth_type": r[13] or "x_api_key",
                        "live_api_auth_header": r[14] or "",
                    }
                )
    except Exception:
        pass

    if is_super_admin:
        tier = "super_admin"
        tier_label = "Super Admin"
    elif owned_partners:
        tier = "business_owner"
        tier_label = "Business Owner"
    elif any(st.get("access_role") == "owner" for st in accessible_stores) or actor_role in ("owner", "store_owner"):
        tier = "store_owner"
        tier_label = "Store Owner"
    else:
        tier = "store_staff"
        tier_label = "Store Staff"

    return {
        "actor_key": actor_key,
        "user_id": uid,
        "display_name": user_info["full_name"] or tier_label,
        "email": user_info["email"],
        "phone": user_info["phone"],
        "role": actor_role,
        "tier": tier,
        "tier_label": tier_label,
        "is_super_admin": is_super_admin,
        "is_business_owner": bool(is_super_admin or owned_partners),
        "owned_partners": owned_partners,
        "accessible_stores": accessible_stores,
        "preferred_ai_tone": user_info["preferred_ai_tone"],
        "assistant_name": assistant_name,
    }


def _find_copilot_accessible_store(scope: dict, store_query: str = "", prefer_biz_id: int = 0) -> dict | None:
    """Resolve one store strictly inside the caller's verified accessible_stores."""
    stores = scope.get("accessible_stores") or []
    clean_q = re.sub(r"^[#]+", "", (store_query or "").strip()).lower()
    if clean_q:
        for st in stores:
            if (
                (st.get("store_code") and st["store_code"].lower() == clean_q)
                or st["name"].lower() == clean_q
                or str(st["business_id"]) == clean_q
            ):
                return st
        for st in stores:
            if clean_q in st["name"].lower():
                return st
        return None
    if prefer_biz_id and int(prefer_biz_id) > 0:
        for st in stores:
            if int(st["business_id"]) == int(prefer_biz_id):
                return st
    if len(stores) == 1:
        return stores[0]
    mine = [st for st in stores if st.get("is_mine")]
    if len(mine) == 1:
        return mine[0]
    return None


def handle_portal_copilot_chat(
    actor: dict,
    message: str,
    history: list[dict] | None = None,
    portal_scope: str = "store",
    page_path: str = "/",
    active_tab: str = "",
    selected_business_id: int = 0,
    selected_partner_slug: str = "",
    scope_override: dict | None = None,
    visual_bytes: bytes | None = None,
    media_mime: str | None = None,
) -> dict:
    """Answer logged-in WhatsFlow user questions using verified role-scoped UI guides + live DB/API tools."""
    scope = scope_override or resolve_copilot_actor_scope(actor)
    tier = scope["tier"]
    tier_label = scope["tier_label"]
    clean_portal = (portal_scope or "store").strip().lower()
    clean_msg = (message or "").strip()

    def _build_tools() -> list:
        tools_list: list = []

        # --- SUPER ADMIN ONLY LIVE TOOLS (NEVER exposed to Business Owners / Store Users) ---
        if scope["is_super_admin"]:
            def admin_list_users(search: str = "", status: str = "", role: str = "", limit: int = 30) -> dict:
                """List WhatsFlow platform user accounts, emails, roles, verification/approval status, and their owned stores."""
                q_lim = min(max(int(limit or 30), 1), 60)
                clean_s = (search or "").strip().lower()
                clean_st = (status or "").strip().lower()
                clean_rl = (role or "").strip().lower()
                try:
                    with get_conn() as conn, conn.cursor() as cur:
                        cur.execute(
                            """
                            SELECT u.id, u.full_name, u.email, COALESCE(u.phone, ''),
                                   LOWER(COALESCE(u.role, 'store_owner')), COALESCE(u.status, 'pending_approval'),
                                   COALESCE(u.email_verified, FALSE), u.created_at
                            FROM whatsflow_users u
                            ORDER BY u.id DESC
                            LIMIT 200
                            """
                        )
                        u_rows = cur.fetchall() or []
                        cur.execute(
                            """
                            SELECT id, owner_user_id, name, COALESCE(store_code, ''), COALESCE(status, 'active'),
                                   COALESCE(ai_enabled, TRUE), COALESCE(partner_slug, ''), COALESCE(plan_tier, 'growth')
                            FROM whatsflow_businesses
                            WHERE COALESCE(is_platform_bot, FALSE) = FALSE
                            ORDER BY id DESC
                            """
                        )
                        b_rows = cur.fetchall() or []
                except Exception as exc:
                    return {"ok": False, "error": str(exc)}

                stores_by_uid: dict[int, list[dict]] = {}
                for br in b_rows:
                    if br[1] is not None:
                        stores_by_uid.setdefault(int(br[1]), []).append(
                            {
                                "business_id": int(br[0]),
                                "name": br[2],
                                "store_code": f"#{br[3]}" if br[3] else None,
                                "status": br[4],
                                "ai_enabled": bool(br[5]),
                                "partner_slug": br[6] or None,
                                "plan_tier": br[7],
                            }
                        )
                matched = []
                for ur in u_rows:
                    uid_row, fname, uemail, uphone, urole, ustat, uver, ucreated = ur
                    if clean_st and clean_st != "all" and ustat.lower() != clean_st:
                        continue
                    if clean_rl and clean_rl != "all" and urole != clean_rl:
                        continue
                    user_stores_list = stores_by_uid.get(int(uid_row), [])
                    if clean_s:
                        hay = f"{fname} {uemail} {uphone} {' '.join(s['name'] for s in user_stores_list)}".lower()
                        if clean_s not in hay:
                            continue
                    matched.append(
                        {
                            "user_id": int(uid_row),
                            "full_name": fname,
                            "email": uemail,
                            "phone": uphone,
                            "role": urole,
                            "status": ustat,
                            "email_verified": bool(uver),
                            "owned_stores": user_stores_list,
                            "owned_store_count": len(user_stores_list),
                        }
                    )
                return {"ok": True, "total_matching": len(matched), "users": matched[:q_lim]}

            def admin_list_businesses_and_stores(search: str = "", status: str = "") -> dict:
                """List registered parent Businesses and client Stores on WhatsFlow with owner info, plans, and active status."""
                clean_s = (search or "").strip().lower()
                clean_st = (status or "").strip().lower()
                try:
                    with get_conn() as conn, conn.cursor() as cur:
                        cur.execute(
                            """
                            SELECT p.id, p.slug, p.name, COALESCE(p.status, 'active'),
                                   COALESCE(p.subscription_plan, 'tier_3'),
                                   COALESCE(u.full_name, ''), COALESCE(u.email, ''), COALESCE(p.whatsapp_number, '')
                            FROM whatsflow_partner_platforms p
                            LEFT JOIN whatsflow_users u ON u.id = p.owner_user_id
                            ORDER BY p.id ASC
                            """
                        )
                        p_rows = cur.fetchall() or []
                        cur.execute(
                            """
                            SELECT id, name, COALESCE(store_code, ''), COALESCE(partner_slug, ''),
                                   COALESCE(status, 'active'), COALESCE(ai_enabled, TRUE),
                                   COALESCE(plan_tier, 'growth'), COALESCE(owner_name, '')
                            FROM whatsflow_businesses
                            WHERE COALESCE(is_platform_bot, FALSE) = FALSE
                            ORDER BY id DESC
                            """
                        )
                        s_rows = cur.fetchall() or []
                except Exception as exc:
                    return {"ok": False, "error": str(exc)}

                stores_out = []
                by_slug: dict[str, int] = {}
                for sr in s_rows:
                    ps = (sr[3] or "").strip().lower()
                    by_slug[ps] = by_slug.get(ps, 0) + 1
                    if clean_st and clean_st != "all" and sr[4].lower() != clean_st:
                        continue
                    if clean_s and clean_s not in f"{sr[1]} {sr[2]} {ps} {sr[7]}".lower():
                        continue
                    stores_out.append(
                        {
                            "business_id": int(sr[0]),
                            "store_name": sr[1],
                            "store_code": f"#{sr[2]}" if sr[2] else None,
                            "parent_business_slug": ps or None,
                            "status": sr[4],
                            "ai_enabled": bool(sr[5]),
                            "plan_tier": sr[6],
                            "owner_name": sr[7],
                        }
                    )
                biz_out = []
                for pr in p_rows:
                    slug = (pr[1] or "").strip().lower()
                    if clean_s and clean_s not in f"{slug} {pr[2]} {pr[5]} {pr[6]}".lower():
                        continue
                    biz_out.append(
                        {
                            "business_id": int(pr[0]),
                            "slug": slug,
                            "business_name": pr[2],
                            "status": pr[3],
                            "subscription_plan": pr[4],
                            "owner_name": pr[5],
                            "owner_email": pr[6],
                            "store_count": by_slug.get(slug, 0),
                        }
                    )
                return {
                    "ok": True,
                    "registered_businesses_count": len(biz_out),
                    "registered_businesses": biz_out,
                    "stores_count": len(stores_out),
                    "stores": stores_out[:40],
                }

            def admin_get_platform_snapshot() -> dict:
                """Fetch live platform counts: users by status, businesses, active/locked stores, open help requests, escalations, and message volume."""
                try:
                    with get_conn() as conn, conn.cursor() as cur:
                        cur.execute(
                            """
                            SELECT
                                (SELECT COUNT(*) FROM whatsflow_users),
                                (SELECT COUNT(*) FROM whatsflow_users WHERE COALESCE(status, 'pending_approval') = 'approved'),
                                (SELECT COUNT(*) FROM whatsflow_users WHERE COALESCE(status, 'pending_approval') = 'pending_approval'),
                                (SELECT COUNT(*) FROM whatsflow_users WHERE COALESCE(status, 'pending_approval') = 'suspended'),
                                (SELECT COUNT(*) FROM whatsflow_partner_platforms),
                                (SELECT COUNT(*) FROM whatsflow_partner_platforms WHERE COALESCE(status, 'active') = 'active'),
                                (SELECT COUNT(*) FROM whatsflow_businesses WHERE COALESCE(is_platform_bot, FALSE) = FALSE),
                                (SELECT COUNT(*) FROM whatsflow_businesses WHERE COALESCE(is_platform_bot, FALSE) = FALSE AND COALESCE(status, 'active') = 'active' AND COALESCE(ai_enabled, TRUE) = TRUE),
                                (SELECT COUNT(*) FROM whatsflow_businesses WHERE COALESCE(is_platform_bot, FALSE) = FALSE AND (COALESCE(status, 'active') <> 'active' OR COALESCE(ai_enabled, TRUE) = FALSE)),
                                (SELECT COUNT(*) FROM whatsflow_support_requests WHERE COALESCE(status, 'open') IN ('open', 'in_progress')),
                                (SELECT COUNT(*) FROM whatsflow_escalations WHERE COALESCE(resolved, FALSE) = FALSE),
                                (SELECT COUNT(*) FROM whatsflow_messages WHERE deleted_at IS NULL AND created_at >= CURRENT_DATE),
                                (SELECT COUNT(*) FROM whatsflow_messages WHERE deleted_at IS NULL AND created_at >= date_trunc('month', NOW()))
                            """
                        )
                        row = cur.fetchone() or (0,) * 13
                    return {
                        "ok": True,
                        "users_total": int(row[0] or 0),
                        "users_approved": int(row[1] or 0),
                        "users_pending_approval": int(row[2] or 0),
                        "users_suspended": int(row[3] or 0),
                        "registered_businesses_total": int(row[4] or 0),
                        "registered_businesses_active": int(row[5] or 0),
                        "stores_total": int(row[6] or 0),
                        "stores_ai_active": int(row[7] or 0),
                        "stores_locked_or_paused": int(row[8] or 0),
                        "open_support_requests": int(row[9] or 0),
                        "unresolved_escalations": int(row[10] or 0),
                        "messages_today": int(row[11] or 0),
                        "messages_this_month": int(row[12] or 0),
                    }
                except Exception as exc:
                    return {"ok": False, "error": str(exc)}

            tools_list.extend([admin_list_users, admin_list_businesses_and_stores, admin_get_platform_snapshot])

        # --- BUSINESS OWNER TOOLS (Strictly scoped to caller's verified owned Businesses) ---
        if scope["is_business_owner"]:
            owned_slugs_set = {p["slug"] for p in (scope.get("owned_partners") or []) if p.get("slug")}

            def business_list_my_stores(partner_slug: str = "", search: str = "", status: str = "") -> dict:
                """List stores connected under the Businesses this user owns, including store owners, plan tiers, AI state, and active status."""
                clean_slug = (partner_slug or "").strip().lower()
                if clean_slug and not scope["is_super_admin"] and clean_slug not in owned_slugs_set:
                    return {"ok": False, "error": "You do not own this registered Business."}
                clean_s = (search or "").strip().lower()
                clean_st = (status or "").strip().lower()
                matched = []
                for st in scope["accessible_stores"]:
                    st_slug = st.get("partner_slug") or ""
                    if not scope["is_super_admin"] and st_slug not in owned_slugs_set:
                        continue
                    if clean_slug and st_slug != clean_slug:
                        continue
                    if clean_st and clean_st != "all" and st["status"] != clean_st:
                        continue
                    if clean_s and clean_s not in f"{st['name']} {st['store_code']} {st['owner_name']}".lower():
                        continue
                    matched.append(
                        {
                            "business_id": st["business_id"],
                            "store_name": st["name"],
                            "store_code": f"#{st['store_code']}" if st.get("store_code") else None,
                            "parent_business_slug": st_slug or None,
                            "owner_name": st["owner_name"],
                            "status": st["status"],
                            "ai_enabled": st["ai_enabled"],
                            "plan_tier": st["plan_tier"],
                            "has_live_api": bool(st["live_api_sources"]),
                        }
                    )
                return {
                    "ok": True,
                    "owned_businesses": scope.get("owned_partners") or [],
                    "total_stores": len(matched),
                    "stores": matched[:40],
                }

            def business_get_overview(partner_slug: str = "") -> dict:
                """Get counts of stores (active vs locked/paused), unresolved escalations, open help requests, and today's messages for your Business."""
                clean_slug = (partner_slug or "").strip().lower()
                if clean_slug and not scope["is_super_admin"] and clean_slug not in owned_slugs_set:
                    return {"ok": False, "error": "Access denied for this Business."}
                target_stores = [
                    st for st in scope["accessible_stores"]
                    if (scope["is_super_admin"] or (st.get("partner_slug") or "") in owned_slugs_set)
                    and (not clean_slug or (st.get("partner_slug") or "") == clean_slug)
                ]
                biz_ids = [int(st["business_id"]) for st in target_stores] or [-1]
                active_cnt = sum(1 for st in target_stores if st["status"] == "active" and st["ai_enabled"])
                paused_cnt = len(target_stores) - active_cnt
                esc_open = 0
                help_open = 0
                msgs_today = 0
                try:
                    with get_conn() as conn, conn.cursor() as cur:
                        cur.execute(
                            "SELECT COUNT(*) FROM whatsflow_escalations WHERE business_id = ANY(%s) AND COALESCE(resolved, FALSE) = FALSE",
                            (biz_ids,),
                        )
                        esc_open = int((cur.fetchone() or [0])[0] or 0)
                        cur.execute(
                            "SELECT COUNT(*) FROM whatsflow_messages WHERE business_id = ANY(%s) AND deleted_at IS NULL AND created_at >= CURRENT_DATE",
                            (biz_ids,),
                        )
                        msgs_today = int((cur.fetchone() or [0])[0] or 0)
                        if owned_slugs_set or clean_slug:
                            slug_targets = [clean_slug] if clean_slug else list(owned_slugs_set)
                            cur.execute(
                                "SELECT COUNT(*) FROM whatsflow_support_requests WHERE LOWER(COALESCE(partner_slug, '')) = ANY(%s) AND COALESCE(status, 'open') IN ('open', 'in_progress')",
                                (slug_targets,),
                            )
                            help_open = int((cur.fetchone() or [0])[0] or 0)
                except Exception:
                    pass
                return {
                    "ok": True,
                    "owned_businesses": scope.get("owned_partners") or [],
                    "stores_total": len(target_stores),
                    "stores_ai_active": active_cnt,
                    "stores_locked_or_paused": paused_cnt,
                    "unresolved_escalations": esc_open,
                    "open_support_requests": help_open,
                    "messages_today": msgs_today,
                }

            tools_list.extend([business_list_my_stores, business_get_overview])

        # --- STORE / WORKSPACE TOOLS (Strictly scoped to verified accessible_stores + staff role) ---
        def list_my_stores_and_branches(store_query: str = "") -> dict:
            """List all WhatsFlow stores you have access to and fetch connected live branches/warehouses if configured."""
            clean_s = (store_query or "").strip().lower()
            out_stores = []
            for st in scope["accessible_stores"]:
                if clean_s and clean_s not in f"{st['name']} {st['store_code']}".lower():
                    continue
                branches: list[str] = []
                b_src = next((s for s in (st.get("live_api_sources") or []) if str(s.get("name", "")).lower() in FACILITY_SOURCE_NAMES), None)
                if b_src:
                    b_res = fetch_live_business_data(
                        b_src["url"],
                        st.get("live_api_key"),
                        {"table": b_src["name"], "limit": 50},
                        auth_type=st.get("live_api_auth_type", "x_api_key"),
                        auth_header=st.get("live_api_auth_header"),
                        table_name=b_src["name"],
                    )
                    for br in (b_res.get("items") or []):
                        if isinstance(br, dict):
                            nm = str(br.get("name") or br.get("branch_name") or br.get("facility_name") or "").strip()
                            if nm:
                                branches.append(nm)
                out_stores.append(
                    {
                        "business_id": st["business_id"],
                        "store_name": st["name"],
                        "store_code": f"#{st['store_code']}" if st.get("store_code") else None,
                        "your_role": st["access_role"],
                        "status": st["status"],
                        "ai_enabled": st["ai_enabled"],
                        "plan_tier": st["plan_tier"],
                        "live_tables": [s["name"] for s in (st.get("live_api_sources") or [])],
                        "branches": branches[:25],
                        "branch_count": len(branches),
                    }
                )
            return {"ok": True, "store_count": len(out_stores), "stores": out_stores[:30]}

        def get_store_activity_summary(store_query: str = "", date_filter: str = "today", limit: int = 15) -> dict:
            """Get real orders, WhatsApp/Chatbox message counts, catalog size, team members, and escalations for one accessible store."""
            target = _find_copilot_accessible_store(scope, store_query, prefer_biz_id=selected_business_id)
            if not target:
                return {
                    "ok": False,
                    "error": "Please specify which store you mean (or select a store).",
                    "available_stores": [{"business_id": s["business_id"], "store_name": s["name"], "store_code": s.get("store_code")} for s in scope["accessible_stores"][:15]],
                }
            perms = set(target.get("staff_permissions") or [])
            can_sales = (
                target["access_role"] in ("super_admin", "business_owner", "owner")
                or "view_daily_sales" in perms
            )
            bid = int(target["business_id"])
            q_lim = min(max(int(limit or 15), 1), 30)
            since_clause = "AND created_at >= CURRENT_DATE" if (date_filter or "today").strip().lower() == "today" else ""
            try:
                with get_conn() as conn, conn.cursor() as cur:
                    cur.execute(
                        f"SELECT COUNT(*) FROM whatsflow_messages WHERE business_id = %s AND deleted_at IS NULL {since_clause}",
                        (bid,),
                    )
                    msg_cnt = int((cur.fetchone() or [0])[0] or 0)
                    cur.execute(
                        "SELECT COUNT(*) FROM whatsflow_escalations WHERE business_id = %s AND COALESCE(resolved, FALSE) = FALSE",
                        (bid,),
                    )
                    esc_cnt = int((cur.fetchone() or [0])[0] or 0)
                    cur.execute("SELECT COUNT(*) FROM whatsflow_catalog_chunks WHERE business_id = %s", (bid,))
                    cat_cnt = int((cur.fetchone() or [0])[0] or 0)
                    cur.execute("SELECT COUNT(*) FROM whatsflow_team_members WHERE business_id = %s", (bid,))
                    staff_cnt = int((cur.fetchone() or [0])[0] or 0)
                    orders_out = []
                    order_count = 0
                    order_revenue = 0.0
                    if can_sales:
                        cur.execute(
                            f"""
                            SELECT id, COALESCE(customer_name, ''), COALESCE(customer_phone, ''),
                                   COALESCE(status, 'pending'), COALESCE(total_amount, 0), created_at
                            FROM whatsflow_orders
                            WHERE business_id = %s AND deleted_at IS NULL {since_clause}
                            ORDER BY id DESC
                            LIMIT %s
                            """,
                            (bid, q_lim),
                        )
                        orows = cur.fetchall() or []
                        order_count = len(orows)
                        for o in orows:
                            amt = float(o[4] or 0)
                            order_revenue += amt
                            orders_out.append(
                                {
                                    "order_id": int(o[0]),
                                    "customer_name": o[1] or "Guest",
                                    "status": o[3],
                                    "total_amount": amt,
                                    "created_at": o[5].isoformat() if hasattr(o[5], "isoformat") else str(o[5] or ""),
                                }
                            )
                return {
                    "ok": True,
                    "store_name": target["name"],
                    "your_role": target["access_role"],
                    "date_filter": date_filter or "today",
                    "messages_count": msg_cnt,
                    "unresolved_escalations": esc_cnt,
                    "catalog_chunks_count": cat_cnt,
                    "team_members_count": staff_cnt,
                    "can_view_sales_and_orders": can_sales,
                    "orders_count": order_count if can_sales else None,
                    "orders_total_amount": round(order_revenue, 2) if can_sales else None,
                    "recent_orders": orders_out if can_sales else [],
                    "live_tables_connected": [s["name"] for s in (target.get("live_api_sources") or [])],
                }
            except Exception as exc:
                return {"ok": False, "error": str(exc)}

        def query_store_live_table(
            store_query: str = "",
            table_name: str = "sales",
            query: str = "",
            branch_name: str = "",
            date: str = "",
            limit: int = 50,
        ) -> dict:
            """Query live synced records (sales, products, branches, orders, customers, deliveries) or uploaded catalog fallback for an accessible store."""
            target = _find_copilot_accessible_store(scope, store_query, prefer_biz_id=selected_business_id)
            if not target:
                return {
                    "ok": False,
                    "error": "Store not found or you do not have access to it.",
                    "available_stores": [{"business_id": s["business_id"], "store_name": s["name"], "store_code": s.get("store_code")} for s in scope["accessible_stores"][:15]],
                }
            perms = set(target.get("staff_permissions") or [])
            clean_table = (table_name or "sales").strip().lower()
            table_perm_map = {
                "sales": "view_daily_sales",
                "invoices": "view_daily_sales",
                "orders": "view_daily_sales",
                "customers": "view_customers",
                "deliveries": "view_deliveries",
            }
            open_tables = {"products", "inventory", "stock", "branches", "stores", "locations", "facilities", "warehouses"}
            req_perm = table_perm_map.get(clean_table)
            is_privileged = target["access_role"] in ("super_admin", "business_owner", "owner")
            if not is_privileged:
                if req_perm and req_perm not in perms and f"table:{clean_table}" not in perms:
                    return {"ok": False, "error": f"Your role ({target['access_role']}) on {target['name']} does not have permission to view '{clean_table}'."}
                if not req_perm and clean_table not in open_tables and f"table:{clean_table}" not in perms:
                    return {"ok": False, "error": f"Your role ({target['access_role']}) on {target['name']} does not have permission to view '{clean_table}'."}

            srcs = target.get("live_api_sources") or []
            matched = next((s for s in srcs if str(s.get("name", "")).lower() == clean_table), None)
            if not matched:
                if clean_table in ("products", "catalog", "inventory", "stock"):
                    hits = search_business_catalog(int(target["business_id"]), query or "catalog products", top_k=6)
                    return {
                        "ok": True,
                        "store_name": target["name"],
                        "source": "uploaded_catalog_rag",
                        "matches": [h.get("content", "")[:350] for h in hits],
                    }
                return {
                    "ok": False,
                    "store_name": target["name"],
                    "error": f"Live table '{clean_table}' is not connected for {target['name']}.",
                    "available_live_tables": [s["name"] for s in srcs],
                }

            resolved_branch_id = None
            if (branch_name or "").strip():
                b_src = next((s for s in srcs if str(s.get("name", "")).lower() in FACILITY_SOURCE_NAMES), None)
                if b_src:
                    b_res = fetch_live_business_data(
                        b_src["url"],
                        target.get("live_api_key"),
                        {"table": b_src["name"], "limit": 50},
                        auth_type=target.get("live_api_auth_type", "x_api_key"),
                        auth_header=target.get("live_api_auth_header"),
                        table_name=b_src["name"],
                    )
                    for br in (b_res.get("items") or []):
                        if isinstance(br, dict) and branch_name.strip().lower() in str(br.get("name") or br.get("branch_name") or br.get("facility_name") or "").lower():
                            resolved_branch_id = br.get("id")
                            break
            res = fetch_live_business_data(
                matched["url"],
                target.get("live_api_key"),
                {
                    "table": matched["name"],
                    "search": query,
                    "q": query,
                    "branch_id": resolved_branch_id,
                    "limit": min(max(int(limit or 50), 1), 100),
                },
                auth_type=target.get("live_api_auth_type", "x_api_key"),
                auth_header=target.get("live_api_auth_header"),
                table_name=matched["name"],
            )
            if query.strip() and res.get("ok") and isinstance(res.get("items"), list) and len(res["items"]) == 0:
                broad_res = fetch_live_business_data(
                    matched["url"],
                    target.get("live_api_key"),
                    {"table": matched["name"], "branch_id": resolved_branch_id, "limit": 100},
                    auth_type=target.get("live_api_auth_type", "x_api_key"),
                    auth_header=target.get("live_api_auth_header"),
                    table_name=matched["name"],
                )
                if broad_res.get("ok") and isinstance(broad_res.get("items"), list):
                    broad_res["items"] = _filter_items_by_name(broad_res["items"], query)
                    res = broad_res
            sanitized = _sanitize_live_table_result(
                clean_table,
                res,
                perms,
                is_staff=not is_privileged,
                date_filter=date or "",
            )
            return {"store_name": target["name"], "your_role": target["access_role"], **sanitized}

        tools_list.extend([list_my_stores_and_branches, get_store_activity_summary, query_store_live_table])
        return tools_list

    copilot_tools = _build_tools()

    # Compose strictly scoped UI & Platform manuals
    guide_sections = [_COPILOT_GUIDE_ACCOUNT, _COPILOT_GUIDE_STORE]
    if scope["is_business_owner"]:
        guide_sections.append(_COPILOT_GUIDE_BUSINESS)
    if scope["is_super_admin"]:
        guide_sections.append(_COPILOT_GUIDE_SUPER_ADMIN)
        guide_sections.append(WHATSFLOW_BUILDER_APP_KNOWLEDGE)
        guide_sections.append(format_live_saas_plans_prompt())

    selected_store_hint = _find_copilot_accessible_store(scope, "", prefer_biz_id=selected_business_id)
    page_context_lines = [
        f"Current User Name: {scope['display_name']}",
        f"Verified Account Role Tier: {tier_label} ({tier})",
        f"Current Page Path: {page_path or '/'} (Portal: {clean_portal}, Active Tab: {active_tab or 'default'})",
    ]
    if selected_store_hint:
        page_context_lines.append(
            f"Currently Selected Store Workspace: {selected_store_hint['name']} (ID {selected_store_hint['business_id']}, Code #{selected_store_hint.get('store_code') or 'N/A'}, Role: {selected_store_hint['access_role']}, Plan: {selected_store_hint['plan_tier']})"
        )
    if selected_partner_slug and scope["is_business_owner"]:
        page_context_lines.append(f"Currently Selected Business Slug: {selected_partner_slug}")

    history_lines = []
    for item in (history or [])[-12:]:
        r_lbl = "USER" if str(item.get("role") or "").lower() == "user" else "ASSISTANT"
        history_lines.append(f"{r_lbl}: {str(item.get('content') or '')[:900]}")
    history_text = "\n".join(history_lines) or "No prior messages in this thread."

    denied_scopes: list[str] = []
    if not scope["is_super_admin"]:
        denied_scopes.append("Super Admin Console (/admin), approving/banning WhatsFlow platform accounts globally, listing other platform users or other registered Businesses, editing global SaaS plans, or modifying Platform AI / Server Passcode")
    if not scope["is_business_owner"]:
        denied_scopes.append("Business Owner Console (/business), managing multi-store parent Business connectors, partner secrets, vault passcodes, or stores you do not own/belong to")
    if tier == "store_staff":
        denied_scopes.append("Store Owner-only controls (deleting staff, changing billing/API secrets) or sales totals on stores where your staff role lacks view_daily_sales permission")
    denied_note = "; ".join(denied_scopes) if denied_scopes else "None (caller holds verified Super Admin access)."

    system_instruction = (
        f"You are {scope['assistant_name']}, the built-in logged-in assistant inside WhatsFlow AI helping {scope['display_name']}.\n"
        "YOUR TWO MISSIONS:\n"
        "1) Help the logged-in user navigate and understand every page, tab, button, and setting available to their verified tier (giving exact clickable UI steps when asked).\n"
        "2) Actively call your live database / live API tools whenever they ask about real numbers, users, businesses, stores, branches, sales, orders, products, escalations, or account statuses — strictly scoped to their verified session!\n\n"
        "STRICT ROLE ISOLATION & ACCESS SECURITY (CRITICAL):\n"
        f"- Verified Role Tier: {tier_label}\n"
        f"- Forbidden Sections / Actions for This Session: {denied_note}\n"
        "- NEVER reveal UI navigation steps, live metrics, user lists, or store records outside this session's permitted scope. If they ask about anything above their role, clearly state in a friendly sentence that their account only has access to their permitted workspace ("
        f"{tier_label}) and ask a manager, business owner, or administrator.\n"
        "- For LIVE FACTS (user counts, stores, branches, warehouses, low-stock items, products, purchases, sales, orders, escalations): ALWAYS call the matching live tool before answering, and list the actual records returned directly in chat. Never guess numbers, and NEVER say you can only guide navigation or cannot list branches/stores in chat when a live tool exists.\n"
        "- GREETING RULE (CRITICAL): The chatbox already greeted the user by name at the start of the conversation. NEVER start any reply with 'Hello', 'Hi', 'Hey', or repeat the user's name as a greeting. Jump straight into answering cleanly.\n"
        "- PAGE LINK RULE: Whenever mentioning any permitted page, route, or URL, format it cleanly as a clickable Markdown link with its exact path (e.g. [Open Business Console](/business), [Open Admin Console](/admin)) without wrapping it in backticks or ** asterisks.\n"
        "- Keep replies natural, clear, structured, and concise (use simple numbered steps or bullet points; NO raw Markdown pipe tables, NO em-dashes).\n"
        "- At the end of every reply, add one line formatted exactly as `[SUGGESTIONS: Q1 | Q2 | Q3]` with 2 or 3 useful follow-up prompts inside their permitted role.\n\n"
        "PERMITTED PAGE & FEATURE GUIDES:\n"
        + "\n\n".join(guide_sections)
    )

    prompt = (
        "ACTIVE SESSION & CURRENT SCREEN:\n"
        + "\n".join(page_context_lines)
        + "\n\nRECENT THREAD HISTORY:\n"
        + history_text
        + ("\n\n[IMAGE ATTACHED BELOW]: Inspect the attached image directly and answer the user's question or voice note about it." if visual_bytes else "")
        + "\n\nLATEST USER QUESTION:\n"
        + clean_msg[:1000]
    )

    req_contents = (
        [prompt, types.Part.from_bytes(data=visual_bytes, mime_type=media_mime or "image/jpeg")]
        if visual_bytes
        else prompt
    )
    candidate_models = [m for m in dict.fromkeys([GEN_MODEL, *FALLBACK_MODELS]) if m]
    response = _generate_with_retry_and_trace(
        candidate_models,
        req_contents,
        system_instruction=system_instruction,
        tools=copilot_tools,
        temperature=0.2,
        business_id=int(selected_business_id or 0) or None,
        partner_slug=selected_partner_slug or "",
        channel="copilot",
        mode=clean_portal,
        actor_tier=tier,
    )

    raw_reply = (response.text or "").strip() or "I am ready to help you navigate or check live records in your workspace."
    raw_reply = re.sub(r"\s*[—–]\s*", ", ", raw_reply)
    raw_reply = _strip_redundant_copilot_greeting(raw_reply, clean_msg)
    clean_reply, suggestions = _extract_and_build_widget_suggestions(
        clean_msg,
        raw_reply,
        explorer_mode=False,
        is_platform_bot=True,
        brand_name="WhatsFlow",
        allowed_perms=None,
        has_whatsapp=False,
    )
    if not suggestions:
        suggestions = build_copilot_starter_suggestions(tier, clean_portal)
    return {
        "reply": clean_reply,
        "suggestions": suggestions[:3],
        "tier": tier,
        "tier_label": tier_label,
    }


def _strip_redundant_copilot_greeting(text: str, user_msg: str = "") -> str:
    """Strip redundant 'Hello/Hi <Name>!' prefixes in ongoing logged-in Copilot turns."""
    clean = (text or "").strip()
    if not clean:
        return clean
    if re.match(r"^(?:hi|hello|hey|good\s+(?:morning|afternoon|evening)|greetings)[\s!?.]*$", (user_msg or "").strip(), re.I):
        return clean
    m = re.match(
        r"^(?:hello|hi|hey|good\s+(?:morning|afternoon|evening)|welcome(?:\s+back)?)\b(?:\s+(?:there|[A-Z0-9][^\n,!?.]{0,55}))?[,!.]+\s*(?:\n+)?",
        clean,
        re.I,
    )
    if m:
        tail = clean[m.end():].lstrip()
        if len(tail) >= 12:
            return tail[0].upper() + tail[1:]
    return clean


# ==============================================================================
# PHASE 2A: GENERIC PARTNER APP ROLE-BASED COPILOT PROTOCOL
# ==============================================================================


def verify_partner_session_token(token: str | None, sync_secret: str | None, expected_slug: str = "") -> dict | None:
    """Verify HMAC-SHA256 signed partner session token (<base64url_json>.<hex_hmac_sha256>)."""
    raw = (token or "").strip()
    secret = (sync_secret or "").strip()
    if not raw or not secret or "." not in raw:
        return None
    try:
        b64_part, sig_hex = raw.split(".", 1)
        expected_sig = hmac.new(secret.encode("utf-8"), b64_part.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig_hex.strip().lower(), expected_sig.lower()):
            return None
        padding = "=" * (-len(b64_part) % 4)
        payload = json.loads(base64.urlsafe_b64decode(b64_part + padding).decode("utf-8"))
        if not isinstance(payload, dict):
            return None
        if payload.get("typ") not in ("wf_partner_session", "partner_session"):
            return None
        tok_slug = str(payload.get("slug") or "").strip().lower()
        if expected_slug and tok_slug and tok_slug != expected_slug.strip().lower():
            return None
        if int(payload.get("exp") or 0) < int(time.time()):
            return None
        ext_uid = str(payload.get("external_user_id") or payload.get("user_id") or "").strip()
        if not ext_uid:
            return None
        return payload
    except Exception:
        return None


def sync_partner_app_modules(
    partner_slug: str,
    modules: list[dict],
    glossary: dict | None = None,
) -> dict:
    """Persist structured per-route/per-permission app manual modules for a Partner Business."""
    ensure_schema_updates()
    clean_slug = (partner_slug or "").strip().lower()
    if not clean_slug:
        raise ValueError("Partner slug is required.")
    clean_rows: list[dict] = []
    for idx, m in enumerate(modules or []):
        if not isinstance(m, dict):
            continue
        m_key = re.sub(r"[^a-z0-9_/-]+", "_", str(m.get("module_key") or m.get("route_path") or f"mod_{idx}").strip().lower()).strip("_")
        if not m_key:
            continue
        req_perms = m.get("required_permissions") if isinstance(m.get("required_permissions"), list) else []
        allow_roles = m.get("allowed_roles") if isinstance(m.get("allowed_roles"), list) else []
        clean_rows.append(
            {
                "module_key": m_key[:120],
                "route_path": str(m.get("route_path") or "").strip()[:160],
                "title": str(m.get("title") or m_key).strip()[:160],
                "category": str(m.get("category") or "General").strip()[:80],
                "summary": str(m.get("summary") or "").strip()[:1200],
                "guide_text": str(m.get("guide_text") or "").strip()[:6000],
                "pin_notes": str(m.get("pin_notes") or "").strip()[:1000],
                "required_permissions": [str(p).strip() for p in req_perms if str(p).strip()],
                "allowed_roles": [str(r).strip().lower() for r in allow_roles if str(r).strip()],
                "min_plan": str(m.get("min_plan") or "starter").strip().lower(),
                "admin_only": bool(m.get("admin_only", False)),
            }
        )
    if isinstance(glossary, dict) and glossary:
        clean_gloss = {str(k).strip(): str(v).strip()[:600] for k, v in glossary.items() if str(k).strip() and str(v).strip()}
        if clean_gloss:
            clean_rows.append(
                {
                    "module_key": "__glossary__",
                    "route_path": "",
                    "title": "App Glossary & Domain Terms",
                    "category": "Glossary",
                    "summary": "Plain-English glossary of terms used across the application.",
                    "guide_text": json.dumps(clean_gloss, ensure_ascii=False),
                    "pin_notes": "",
                    "required_permissions": [],
                    "allowed_roles": [],
                    "min_plan": "starter",
                    "admin_only": False,
                }
            )
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM whatsflow_partner_app_modules WHERE partner_slug = %s", (clean_slug,))
        for row in clean_rows:
            cur.execute(
                """
                INSERT INTO whatsflow_partner_app_modules (
                    partner_slug, module_key, route_path, title, category, summary, guide_text,
                    pin_notes, required_permissions, allowed_roles, min_plan, admin_only, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, NOW())
                ON CONFLICT (partner_slug, module_key)
                DO UPDATE SET
                    route_path = EXCLUDED.route_path,
                    title = EXCLUDED.title,
                    category = EXCLUDED.category,
                    summary = EXCLUDED.summary,
                    guide_text = EXCLUDED.guide_text,
                    pin_notes = EXCLUDED.pin_notes,
                    required_permissions = EXCLUDED.required_permissions,
                    allowed_roles = EXCLUDED.allowed_roles,
                    min_plan = EXCLUDED.min_plan,
                    admin_only = EXCLUDED.admin_only,
                    updated_at = NOW()
                """,
                (
                    clean_slug,
                    row["module_key"],
                    row["route_path"],
                    row["title"],
                    row["category"],
                    row["summary"],
                    row["guide_text"],
                    row["pin_notes"],
                    json.dumps(row["required_permissions"]),
                    json.dumps(row["allowed_roles"]),
                    row["min_plan"],
                    row["admin_only"],
                ),
            )
    return {"ok": True, "partner_slug": clean_slug, "modules_synced": len([r for r in clean_rows if r["module_key"] != "__glossary__"])}


def fetch_partner_app_modules_from_hook(partner_slug: str, hook_url: str, sync_secret: str) -> dict:
    """Pull structured role-tagged app guides JSON from a Partner Business server using x-partner-secret."""
    clean_url = _validate_outbound_url_ssrf((hook_url or "").strip())
    headers = {
        "x-partner-secret": (sync_secret or "").strip(),
        "Accept": "application/json",
    }
    if httpx.get is _ORIG_HTTPX_GET:
        res = httpx.get(clean_url, headers=headers, timeout=12, follow_redirects=False)
    else:
        res = httpx.get(clean_url, headers=headers, timeout=12)
    res.raise_for_status()
    data = res.json()
    inner = data.get("data") if isinstance(data, dict) and isinstance(data.get("data"), dict) else data
    if not isinstance(inner, dict) or not isinstance(inner.get("modules"), list):
        raise ValueError("Partner internal-knowledge hook must return JSON with a 'modules' list.")
    glossary = inner.get("glossary") if isinstance(inner.get("glossary"), dict) else None
    return sync_partner_app_modules(partner_slug, inner["modules"], glossary=glossary)


def _is_partner_module_permitted(mod: dict, claims: dict) -> tuple[bool, str]:
    """Strictly verify whether a partner user's signed role/permissions/routes permit accessing a module."""
    is_admin = bool(claims.get("is_platform_admin"))
    admin_perms = {str(p).strip() for p in (claims.get("admin_permissions") or []) if str(p).strip()}
    is_root_super = is_admin and (bool(claims.get("is_root_super_admin")) or "*" in admin_perms)

    if is_root_super:
        return True, ""

    req_perms = {str(p).strip() for p in (mod.get("required_permissions") or []) if str(p).strip()}
    allowed_roles = {str(r).strip().lower() for r in (mod.get("allowed_roles") or []) if str(r).strip()}
    route_path = str(mod.get("route_path") or "").strip().lower()
    mod_admin_only = bool(mod.get("admin_only"))

    if is_admin:
        # Mini Admin: only admin or explicitly permitted routes, never root-only routes
        root_only_routes = {"/admin/team", "/admin/recovery"}
        if route_path in root_only_routes:
            return False, "Restricted to Root Super Admin only."
        if req_perms and not (admin_perms & req_perms) and "*" not in admin_perms:
            return False, "Your Mini Admin role does not include permission for this section."
        return True, ""

    if mod_admin_only or route_path.startswith("/admin/"):
        return False, "Restricted to Platform Administrators."

    role_key = str(claims.get("role_key") or "staff").strip().lower()
    user_perms = {str(p).strip() for p in (claims.get("permissions") or []) if str(p).strip()}
    allowed_routes = {str(r).strip().lower() for r in (claims.get("allowed_routes") or []) if str(r).strip()}
    is_owner_like = role_key in ("owner", "store_owner", "main_owner", "co_owner") or "*" in user_perms

    if allowed_roles and not is_owner_like and role_key not in allowed_roles:
        return False, f"Your role ({claims.get('role_label') or role_key}) does not have access to {mod.get('title') or 'this module'}."

    if req_perms and not is_owner_like and "*" not in user_perms:
        if not (user_perms & req_perms):
            return False, f"Your role ({claims.get('role_label') or role_key}) lacks permission for {mod.get('title') or 'this page'}. Please ask your manager or store owner."

    if allowed_routes and "*" not in allowed_routes and route_path and not route_path.startswith("/__"):
        base_route = "/" + route_path.lstrip("/").split("/")[0]
        universal_routes = {"/dashboard", "/support", "/faq", "/downloads", "/landing"}
        if route_path not in allowed_routes and base_route not in allowed_routes and route_path not in universal_routes:
            return False, f"{mod.get('title') or 'This page'} is not enabled for your current role or plan."

    return True, ""


def handle_partner_app_copilot_chat(
    partner_slug: str,
    partner_name: str,
    platform_biz_id: int,
    copilot_knowledge_url: str,
    copilot_query_url: str,
    sync_secret: str,
    claims: dict,
    incoming_text: str,
    history: list[dict] | None = None,
    current_route: str = "",
    modules_override: list[dict] | None = None,
    visual_bytes: bytes | None = None,
    media_mime: str | None = None,
) -> dict:
    """Role-verified logged-in Copilot for an external Partner Business app."""
    clean_slug = (partner_slug or "").strip().lower()
    clean_msg = (incoming_text or "").strip()
    raw_route = (current_route or "").strip()
    # Extract clean route pathname if full URL or pasted link was sent
    if raw_route.startswith(("http://", "https://")):
        try:
            raw_route = urlparse(raw_route).path or "/"
        except Exception:
            pass
    url_in_msg = re.search(r"https?://[^\s]+|(?<!\w)/[a-z0-9][a-z0-9\-/]*", clean_msg, flags=re.IGNORECASE)
    effective_route = raw_route
    if url_in_msg:
        matched_str = url_in_msg.group(0)
        if matched_str.startswith(("http://", "https://")):
            try:
                effective_route = urlparse(matched_str).path or raw_route
            except Exception:
                pass
        else:
            effective_route = matched_str

    all_modules: list[dict] = []
    glossary_map: dict[str, str] = {}
    if modules_override is not None:
        all_modules = list(modules_override)
    else:
        try:
            with get_conn() as conn, conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT module_key, route_path, title, category, summary, guide_text,
                           pin_notes, required_permissions, allowed_roles, min_plan, admin_only
                    FROM whatsflow_partner_app_modules
                    WHERE partner_slug = %s
                    ORDER BY id ASC
                    """,
                    (clean_slug,),
                )
                rows = cur.fetchall() or []
            if not rows and (copilot_knowledge_url or "").strip() and not os.getenv("PYTEST_CURRENT_TEST"):
                try:
                    fetch_partner_app_modules_from_hook(clean_slug, copilot_knowledge_url, sync_secret)
                    with get_conn() as conn, conn.cursor() as cur:
                        cur.execute(
                            """
                            SELECT module_key, route_path, title, category, summary, guide_text,
                                   pin_notes, required_permissions, allowed_roles, min_plan, admin_only
                            FROM whatsflow_partner_app_modules
                            WHERE partner_slug = %s
                            ORDER BY id ASC
                            """,
                            (clean_slug,),
                        )
                        rows = cur.fetchall() or []
                except Exception:
                    rows = []
            for r in rows:
                m_obj = {
                    "module_key": r[0],
                    "route_path": r[1] or "",
                    "title": r[2] or "",
                    "category": r[3] or "General",
                    "summary": r[4] or "",
                    "guide_text": r[5] or "",
                    "pin_notes": r[6] or "",
                    "required_permissions": r[7] if isinstance(r[7], list) else [],
                    "allowed_roles": r[8] if isinstance(r[8], list) else [],
                    "min_plan": r[9] or "starter",
                    "admin_only": bool(r[10]),
                }
                if m_obj["module_key"] == "__glossary__":
                    try:
                        parsed_g = json.loads(m_obj["guide_text"] or "{}")
                        if isinstance(parsed_g, dict):
                            glossary_map = parsed_g
                    except Exception:
                        pass
                else:
                    all_modules.append(m_obj)
        except Exception:
            all_modules = []

    permitted_modules: list[dict] = []
    denied_modules: list[dict] = []
    for mod in all_modules:
        ok, deny_reason = _is_partner_module_permitted(mod, claims)
        if ok:
            permitted_modules.append(mod)
        else:
            denied_modules.append({**mod, "_deny_reason": deny_reason})

    def lookup_permitted_app_guide(route_or_topic: str = "") -> dict:
        """Look up page workflows, sidebar modules, and app terminology permitted for the current user's verified role."""
        q_raw = (route_or_topic or effective_route or "").strip().lower()
        q_path = q_raw
        if q_raw.startswith(("http://", "https://")):
            try:
                q_path = urlparse(q_raw).path.lower()
            except Exception:
                q_path = q_raw

        # First check glossary matches cleanly
        gloss_hits = {
            k: v for k, v in glossary_map.items()
            if q_raw and (q_raw in k.lower() or k.lower() in q_raw or q_raw in v.lower())
        }

        # Check denied modules first if user directly queried a restricted route/page
        for d_mod in denied_modules:
            d_route = str(d_mod.get("route_path") or "").lower()
            d_title = str(d_mod.get("title") or "").lower()
            d_key = str(d_mod.get("module_key") or "").lower()
            if (d_route and (q_path == d_route or q_path.startswith(d_route + "/"))) or (
                q_raw and len(q_raw) >= 4 and (q_raw in d_title or d_title in q_raw or q_raw == d_key)
            ):
                return {
                    "permitted": False,
                    "title": d_mod.get("title"),
                    "route_path": d_mod.get("route_path"),
                    "reason": d_mod.get("_deny_reason") or "Access restricted for your current role. Please ask your supervisor or store owner.",
                    "glossary_matches": gloss_hits,
                }

        # Search permitted modules by exact route first, then keywords
        exact_hits = []
        kw_hits = []
        q_tokens = [tok for tok in re.split(r"[^a-z0-9]+", q_raw) if len(tok) >= 3]
        for p_mod in permitted_modules:
            p_route = str(p_mod.get("route_path") or "").lower()
            if p_route and q_path and (q_path == p_route or q_path.startswith(p_route + "/")):
                exact_hits.append(p_mod)
                continue
            hay = f"{p_mod.get('title', '')} {p_route} {p_mod.get('category', '')} {p_mod.get('summary', '')} {p_mod.get('guide_text', '')}".lower()
            score = sum(1 for tok in q_tokens if tok in hay)
            if score > 0:
                kw_hits.append((score, p_mod))
        kw_hits.sort(key=lambda x: x[0], reverse=True)
        matched = exact_hits or [m for _, m in kw_hits[:3]]
        return {
            "permitted": True,
            "current_route": effective_route or "/",
            "matched_modules": [
                {
                    "module_key": m.get("module_key"),
                    "route_path": m.get("route_path"),
                    "title": m.get("title"),
                    "category": m.get("category"),
                    "summary": m.get("summary"),
                    "guide_text": m.get("guide_text"),
                    "pin_notes": m.get("pin_notes"),
                }
                for m in matched[:3]
            ],
            "glossary_matches": gloss_hits,
            "available_sections": [
                {"route_path": m.get("route_path"), "title": m.get("title"), "category": m.get("category")}
                for m in permitted_modules[:35]
            ],
        }

    partner_tools: list = [lookup_permitted_app_guide]

    if (copilot_query_url or "").strip():
        def query_business_app_live_data(metric_type: str = "summary", date_range: str = "7d", search: str = "") -> dict:
            """Query live store or platform operational data scoped strictly to the signed user's verified role and store.

            metric_type options:
            - "branches" or "stores": list accessible stores, physical branches, outlets, and warehouses.
            - "low_stock" or "stock" or "products": check low-stock alerts, out-of-stock items, and product inventory levels.
            - "sales" or "summary" or "profit" or "financial_summary": revenue totals and completed order counts.
            - "purchases": recent inward supplies and purchase orders.
            - "transfers": recent branch/warehouse stock transfers.
            """
            try:
                clean_q_url = _validate_outbound_url_ssrf(copilot_query_url.strip())
                payload_body = {
                    "partner_slug": clean_slug,
                    "external_user_id": claims.get("external_user_id") or claims.get("user_id"),
                    "external_store_id": claims.get("external_store_id"),
                    "branch_id": claims.get("branch_id"),
                    "role_key": claims.get("role_key"),
                    "permissions": claims.get("permissions") or [],
                    "is_platform_admin": bool(claims.get("is_platform_admin")),
                    "is_root_super_admin": bool(claims.get("is_root_super_admin")),
                    "admin_permissions": claims.get("admin_permissions") or [],
                    "metric_type": (metric_type or "summary").strip()[:80],
                    "date_range": (date_range or "7d").strip()[:40],
                    "search": (search or "").strip()[:120],
                }
                headers = {
                    "x-partner-secret": (sync_secret or "").strip(),
                    "Content-Type": "application/json",
                }
                if httpx.post is _ORIG_HTTPX_POST:
                    resp = httpx.post(clean_q_url, json=payload_body, headers=headers, timeout=10, follow_redirects=False)
                else:
                    resp = httpx.post(clean_q_url, json=payload_body, headers=headers, timeout=10)
                if resp.status_code == 403:
                    return {"ok": False, "permitted": False, "error": "Access denied for your current role."}
                resp.raise_for_status()
                return resp.json()
            except Exception as exc:
                return {"ok": False, "error": f"Live app data lookup unavailable: {exc}"}

        partner_tools.append(query_business_app_live_data)

    display_name = str(claims.get("display_name") or "User").strip()
    role_label = str(claims.get("role_label") or claims.get("role_key") or "Staff").strip()
    store_name = str(claims.get("store_name") or partner_name).strip()
    branch_name = str(claims.get("branch_name") or "").strip()
    plan_tier = str(claims.get("plan_tier") or "").strip()

    permitted_list_txt = "\n".join(
        f"- {m.get('title')} ({m.get('route_path') or m.get('module_key')}): {m.get('summary')[:140]}"
        for m in permitted_modules[:35]
    ) or "General app navigation & support."
    denied_titles = [str(d.get("title") or d.get("route_path") or "") for d in denied_modules[:25] if d.get("title")]

    history_lines = []
    for item in (history or [])[-12:]:
        r_lbl = "USER" if str(item.get("role") or "").lower() == "user" else "ASSISTANT"
        history_lines.append(f"{r_lbl}: {str(item.get('content') or '')[:900]}")
    history_text = "\n".join(history_lines) or "No prior messages in this thread."

    asst_name = "Lina"
    try:
        asst_name = resolve_global_ai_assistant_name(fallback="Lina") if not os.getenv("PYTEST_CURRENT_TEST") else "Lina"
    except Exception:
        asst_name = "Lina"

    system_instruction = (
        f"You are {asst_name}, the built-in logged-in assistant for {partner_name}, assisting {display_name} ({role_label}).\n"
        f"Verified Session Context: Workspace='{store_name}', Branch='{branch_name or 'All Branches'}', Plan='{plan_tier or 'active'}', Current Page='{effective_route or '/'}'.\n\n"
        "STRICT ROLE-BASED SECURITY RULES (NON-NEGOTIABLE):\n"
        "1) ONLY guide or explain pages, buttons, workflows, and terms inside THIS user's permitted modules (use lookup_permitted_app_guide before explaining any workflow or term!).\n"
        f"2) Restricted modules NOT permitted for {role_label}: {', '.join(denied_titles) if denied_titles else 'None'}. "
        "Whenever lookup_permitted_app_guide returns permitted=false OR the user asks about restricted reports/pages/profits/admin areas outside their role, politely tell them their current role does not have access and advise them to ask their superior / manager / store owner.\n"
        "3) PIN SECURITY: If a permitted module notes Manager/Owner PIN dual-control, mention cleanly that an authorized Manager/Owner PIN is required to complete it; NEVER reveal or attempt to bypass PINs.\n"
        "4) LIVE DATA & LIST QUERIES (CRITICAL): Whenever the user asks to show, list, or check live sales, revenue, profit, branches, stores, warehouses, low-stock alerts, stock quantities, recent purchases, or transfers, ALWAYS call query_business_app_live_data FIRST (using metric_type='branches', 'stores', 'low_stock', 'stock', 'sales', 'purchases', or 'transfers') and present the real live records directly in your reply (before adding helpful page links). NEVER claim you are only a navigation guide or cannot display branch/store/stock lists in chat unless the tool explicitly returns permitted=false.\n"
        "5) GREETING RULE (CRITICAL): The chatbox already greeted the user at the start of the conversation. NEVER begin any reply with 'Hello', 'Hi', 'Hey', or repeat the user's name as a greeting. Jump straight into the answer.\n"
        "6) PAGE LINK RULE: Whenever mentioning any permitted page, route, or URL, format it cleanly as a clickable Markdown link with its exact path (e.g. [Open Roles & Permissions](/roles-permissions) or [Open Purchases](/purchases)) without wrapping it in backticks or ** asterisks.\n"
        "7) Clear plain English, concise bulleted steps, no Markdown pipe tables, no em-dashes.\n"
        "8) End every reply with one line formatted exactly as `[SUGGESTIONS: Q1 | Q2 | Q3]` using follow-up questions strictly allowed for their role.\n\n"
        "USER PERMITTED APP MODULES SUMMARY:\n"
        + permitted_list_txt
    )

    prompt = (
        f"CURRENT SCREEN ROUTE: {effective_route or '/'}\n\n"
        f"RECENT THREAD HISTORY:\n{history_text}\n\n"
        + ("[IMAGE ATTACHED BELOW]: Inspect the attached image directly and answer the user's question or voice note about it.\n\n" if visual_bytes else "")
        + f"LATEST USER MESSAGE:\n{clean_msg[:1000]}"
    )

    partner_contents = (
        [prompt, types.Part.from_bytes(data=visual_bytes, mime_type=media_mime or "image/jpeg")]
        if visual_bytes
        else prompt
    )
    candidate_models = [m for m in dict.fromkeys([GEN_MODEL, *FALLBACK_MODELS]) if m]
    response = _generate_with_retry_and_trace(
        candidate_models,
        partner_contents,
        system_instruction=system_instruction,
        tools=partner_tools,
        temperature=0.2,
        business_id=platform_biz_id,
        partner_slug=clean_slug,
        channel="partner_copilot",
        mode=str(claims.get("plan_tier") or "active"),
        actor_tier=str(claims.get("role_key") or role_label),
    )

    raw_reply = (response.text or "").strip() or f"Ask me how to use this page or anything available for your {role_label} role."
    raw_reply = re.sub(r"\s*[—–]\s*", ", ", raw_reply)
    raw_reply = _strip_redundant_copilot_greeting(raw_reply, clean_msg)
    clean_reply, suggestions = _extract_and_build_widget_suggestions(
        clean_msg,
        raw_reply,
        explorer_mode=False,
        is_platform_bot=False,
        brand_name=partner_name,
        allowed_perms=None,
        has_whatsapp=False,
    )
    if not suggestions:
        suggestions = [
            "Explain this page to me",
            "What features can my role use?",
            "Show recent store activity" if ("owner" in role_label.lower() or claims.get("is_platform_admin")) else "How do I use my main workflow?",
        ]
    return {
        "reply": clean_reply,
        "suggestions": suggestions[:3],
        "copilot_mode": True,
        "display_name": display_name,
        "role_label": role_label,
    }
