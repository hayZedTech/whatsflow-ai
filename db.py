import json
import os
import re
import secrets
import threading
from contextlib import contextmanager
from dotenv import load_dotenv
from psycopg2.pool import ThreadedConnectionPool

load_dotenv()

DB_URL = os.environ["DATABASE_URL"]

DEFAULT_ROLE_PERMISSIONS: dict[str, list[str]] = {
    "owner": ["view_stock_counts", "view_daily_sales", "view_inbox_stats", "view_customers", "view_deliveries", "share_owner_name"],
    "admin": ["view_stock_counts", "view_daily_sales", "view_inbox_stats", "view_customers", "view_deliveries", "share_owner_name"],
    "super_admin": ["view_stock_counts", "view_daily_sales", "view_inbox_stats", "view_customers", "view_deliveries", "share_owner_name"],
    "developer": ["view_stock_counts", "view_daily_sales", "view_inbox_stats", "view_customers", "view_deliveries", "share_owner_name"],
    "manager": ["view_stock_counts", "view_daily_sales", "view_inbox_stats", "view_customers", "view_deliveries", "share_owner_name"],
    "inventory_manager": ["view_stock_counts", "view_deliveries"],
    "cashier": ["view_stock_counts", "view_deliveries"],
    "customer": ["table:products", "table:branches", "table:services", "table:catalog"],
}

BUSINESS_PERMISSION_CATALOG: list[dict[str, str]] = [
    {
        "key": "share_owner_name",
        "label": "Business Owner / Founder Name",
        "desc": "Allow the AI to reveal the personal name of the business owner or founder when asked.",
    },
    {
        "key": "share_developer_name",
        "label": "Platform / Software Developer Name",
        "desc": "Allow the AI to share the developer or engineering credit when asked.",
    },
    {
        "key": "share_pricing_plans",
        "label": "Subscription Plans & Pricing",
        "desc": "Allow the AI to share exact plan tiers, prices, and billing details.",
    },
    {
        "key": "share_public_stores",
        "label": "Public Partner Stores Directory",
        "desc": "Allow the AI to list publicly opted-in stores, branches, and store catalogs.",
    },
    {
        "key": "share_support_contact",
        "label": "Direct Support Phone / Email",
        "desc": "Allow the AI to share direct support phone numbers and support email addresses.",
    },
    {
        "key": "share_onboarding_links",
        "label": "Registration & Portal Links",
        "desc": "Allow the AI to share direct website, signup, pricing page, or app download links.",
    },
    {
        "key": "chatbox_reply_sound",
        "label": "Chatbox Reply Sound Notification",
        "desc": "Play a subtle WhatsApp-style chime when the AI delivers a new reply in the web chatbox.",
    },
    {
        "key": "view_platform_stats",
        "label": "Platform Store Counts & Admin Stats",
        "desc": "Allow internal roles to inspect platform-wide store counts and subscription analytics.",
    },
]

BUSINESS_DEFAULT_ROLE_PERMISSIONS: dict[str, list[str]] = {
    "business_owner": [
        "share_owner_name",
        "share_developer_name",
        "share_pricing_plans",
        "share_public_stores",
        "share_support_contact",
        "share_onboarding_links",
        "chatbox_reply_sound",
        "view_platform_stats",
    ],
    "store_owner": [
        "share_owner_name",
        "share_developer_name",
        "share_pricing_plans",
        "share_public_stores",
        "share_support_contact",
        "share_onboarding_links",
        "chatbox_reply_sound",
    ],
    "customer": [
        "share_owner_name",
        "share_developer_name",
        "share_pricing_plans",
        "share_public_stores",
        "share_support_contact",
        "share_onboarding_links",
        "chatbox_reply_sound",
    ],
}

WHATSFLOW_SAAS_FEATURE_CATALOG: list[dict[str, str]] = [
    # 1. WhatsApp Inbox & Conversations
    {
        "key": "feature_whatsapp_ai",
        "category": "tab_inbox",
        "category_label": "WhatsApp Inbox & Messaging",
        "label": "24/7 Automated WhatsApp AI Replies",
        "description": "Automatically reply to customer questions on WhatsApp using connected catalogs and knowledge.",
    },
    {
        "key": "feature_human_takeover",
        "category": "tab_inbox",
        "category_label": "WhatsApp Inbox & Messaging",
        "label": "Live Human Takeover & Manual Reply",
        "description": "Pause AI per thread and send manual agent text or media replies straight from Inbox.",
    },
    {
        "key": "feature_voice_notes",
        "category": "tab_inbox",
        "category_label": "WhatsApp Inbox & Messaging",
        "label": "Voice Note Recording & Audio Transcription",
        "description": "Transcribe incoming WhatsApp/chatbox voice notes and record playable audio responses.",
    },
    {
        "key": "feature_visual_product_search",
        "category": "tab_inbox",
        "category_label": "WhatsApp Inbox & Messaging",
        "label": "Multimodal Product Photo Search",
        "description": "Match customer product photos against store catalogs using visual + pixel comparison.",
    },
    {
        "key": "feature_whatsapp_store_switching",
        "category": "tab_inbox",
        "category_label": "WhatsApp Inbox & Messaging",
        "label": "WhatsApp #Code & Store Switching",
        "description": "Let owners and visitors target or switch between connected stores on WhatsApp.",
    },
    # 2. Embeddable Web Chatbox
    {
        "key": "feature_web_chatbox",
        "category": "tab_chatbox",
        "category_label": "Embeddable Web Chatbox",
        "label": "Embeddable Website Chatbox Widget",
        "description": "Embed the floating AI chatbox widget onto external business websites.",
    },
    {
        "key": "feature_chatbox_branding",
        "category": "tab_chatbox",
        "category_label": "Embeddable Web Chatbox",
        "label": "Custom Chatbox Color, Display Name & Logo",
        "description": "Customize website widget header name, uploaded business logo, and accent color.",
    },
    {
        "key": "feature_chatbox_quick_replies",
        "category": "tab_chatbox",
        "category_label": "Embeddable Web Chatbox",
        "label": "Custom Quick-Reply Chips & Prompts",
        "description": "Configure clickable customer quick replies and guided onboarding prompts.",
    },
    {
        "key": "feature_chatbox_reply_sound",
        "category": "tab_chatbox",
        "category_label": "Embeddable Web Chatbox",
        "label": "Chatbox Reply Sound Notification",
        "description": "Play a subtle WhatsApp-style chime when the web chatbox AI delivers a reply.",
    },
    # 3. Orders & Checkouts
    {
        "key": "feature_order_capture",
        "category": "tab_orders",
        "category_label": "Orders & Checkouts",
        "label": "Conversational Order Capture & Duplicate Guard",
        "description": "Automatically extract confirmed orders into the Orders tab with duplicate protection.",
    },
    {
        "key": "feature_payment_gateways",
        "category": "tab_orders",
        "category_label": "Orders & Checkouts",
        "label": "Online Payment Gateways (Paystack & Flutterwave)",
        "description": "Generate instant Paystack/Flutterwave checkout links with auto-paid webhooks & receipts.",
    },
    {
        "key": "feature_unpaid_order_reminders",
        "category": "tab_orders",
        "category_label": "Orders & Checkouts",
        "label": "Smart Unpaid Order Auto-Reminders",
        "description": "Automatically follow up on pending/unpaid customer orders on WhatsApp.",
    },
    # 4. Catalog & Live API Sync
    {
        "key": "feature_catalog_manual",
        "category": "tab_catalog",
        "category_label": "Catalog, Knowledge & Live API Sync",
        "label": "PDF, Text & Website URL Knowledge Uploads",
        "description": "Upload PDF price lists, text sheets, or website links into Hybrid RAG search.",
    },
    {
        "key": "feature_live_api_plug",
        "category": "tab_catalog",
        "category_label": "Catalog, Knowledge & Live API Sync",
        "label": "Self-Service Live API & Webhook Integration",
        "description": "Connect custom REST endpoints, auth headers, tenants sync URLs, and webhooks directly.",
    },
    {
        "key": "feature_partner_store_sync",
        "category": "tab_catalog",
        "category_label": "Catalog, Knowledge & Live API Sync",
        "label": "Automated Parent-to-Store Sync",
        "description": "Sync stores, catalogs, and staff in bulk from an integrated parent business backend.",
    },
    {
        "key": "feature_missed_demand",
        "category": "tab_catalog",
        "category_label": "Catalog, Knowledge & Live API Sync",
        "label": "Missed-Demand Analytics Tracker",
        "description": "Track requested products not yet stocked so owners can restock and resolve demand.",
    },
    # 5. Staff, Roles & Linking Security
    {
        "key": "feature_staff_roles",
        "category": "tab_staff",
        "category_label": "Staff, Roles & Store Linking",
        "label": "Staff Directory & Custom Role Permissions",
        "description": "Manage store staff members and configure role-based AI data access controls.",
    },
    {
        "key": "feature_store_otp_linking",
        "category": "tab_staff",
        "category_label": "Staff, Roles & Store Linking",
        "label": "Multi-Store #Code & 6-Digit OTP Linking",
        "description": "Generate and verify expiring 6-digit OTPs to link multiple stores under one owner.",
    },
    {
        "key": "feature_sso_handoff",
        "category": "tab_staff",
        "category_label": "Staff, Roles & Store Linking",
        "label": "Partner-to-WhatsFlow Single Sign-On (SSO)",
        "description": "Allow signed one-click SSO launch from external ERP/POS portals into WhatsFlow.",
    },
    # 6. Message Logs & Data Exports
    {
        "key": "feature_message_logs",
        "category": "tab_logs",
        "category_label": "Message Logs & Data Exports",
        "label": "WhatsApp & Chatbox Message Logs Viewer",
        "description": "Filter daily/weekly inquiries across channels, inspect details, and manage escalations.",
    },
    {
        "key": "feature_data_exports",
        "category": "tab_logs",
        "category_label": "Message Logs & Data Exports",
        "label": "Multi-Format Exports (PDF, Excel & CSV)",
        "description": "Export message logs, orders, missed demands, and help queues to PDF, Excel, and CSV.",
    },
    # 7. Store & AI Settings
    {
        "key": "feature_ai_tone_controls",
        "category": "tab_settings",
        "category_label": "Store & AI Settings",
        "label": "AI Persona, Tone & Escalation Phones",
        "description": "Customize assistant name, tone presets, welcome greetings, and multi-number escalations.",
    },
    {
        "key": "feature_owner_digest",
        "category": "tab_settings",
        "category_label": "Store & AI Settings",
        "label": "Automated Daily / Weekly WhatsApp Owner Digest",
        "description": "Send scheduled KPI summaries (inquiries, orders, escalations) to owners on WhatsApp.",
    },
    {
        "key": "feature_email_alerts",
        "category": "tab_settings",
        "category_label": "Store & AI Settings",
        "label": "Security, OTP & Admin Email Alerts",
        "description": "Deliver transactional login, verification, OTP, and security alert emails.",
    },
    # 8. Business Owner Portal Controls
    {
        "key": "feature_business_co_owners",
        "category": "tab_business_portal",
        "category_label": "Business Owner Portal Controls",
        "label": "Business Co-Owners Management",
        "description": "Invite and manage additional co-owners for a registered Business workspace.",
    },
    {
        "key": "feature_business_vault",
        "category": "tab_business_portal",
        "category_label": "Business Owner Portal Controls",
        "label": "Partner Secret Vault & Passcode Security",
        "description": "PIN-protected API secrets, webhook key rotation, and reset workflow.",
    },
    {
        "key": "feature_business_support",
        "category": "tab_business_portal",
        "category_label": "Business Owner Portal Controls",
        "label": "Business Support & Super Admin Escalation",
        "description": "In-portal support queue and direct escalation of store issues to platform admin.",
    },
]

_ALL_SAAS_FEATURE_KEYS: list[str] = [item["key"] for item in WHATSFLOW_SAAS_FEATURE_CATALOG]

_CORE_ENABLED = {
    "feature_whatsapp_ai",
    "feature_chatbox_reply_sound",
    "feature_order_capture",
    "feature_catalog_manual",
    "feature_staff_roles",
    "feature_message_logs",
    "feature_ai_tone_controls",
    "feature_email_alerts",
    "feature_business_support",
}

_PRO_ENABLED = _CORE_ENABLED | {
    "feature_human_takeover",
    "feature_voice_notes",
    "feature_visual_product_search",
    "feature_whatsapp_store_switching",
    "feature_web_chatbox",
    "feature_chatbox_quick_replies",
    "feature_payment_gateways",
    "feature_unpaid_order_reminders",
    "feature_missed_demand",
    "feature_store_otp_linking",
    "feature_data_exports",
}

DEFAULT_WHATSFLOW_SAAS_PLANS: dict[str, dict] = {
    "tier_1": {
        "key": "tier_1",
        "name": "WhatsFlow Core",
        "price_ngn": 15000,
        "price_usd": 12,
        "billing_label": "per month",
        "badge": "Starter",
        "tagline": "Essential WhatsApp AI replies, PDF/text catalog uploads, manual Transfer/POD orders & basic logs.",
        "features": {k: (k in _CORE_ENABLED) for k in _ALL_SAAS_FEATURE_KEYS},
    },
    "tier_2": {
        "key": "tier_2",
        "name": "WhatsFlow Pro",
        "price_ngn": 45000,
        "price_usd": 35,
        "billing_label": "per month",
        "badge": "Most Popular",
        "tagline": "Omnichannel WhatsApp + Embeddable Web Chatbox, photo & voice search, online payments & exports.",
        "features": {k: (k in _PRO_ENABLED) for k in _ALL_SAAS_FEATURE_KEYS},
    },
    "tier_3": {
        "key": "tier_3",
        "name": "WhatsFlow Scale",
        "price_ngn": 95000,
        "price_usd": 75,
        "billing_label": "per month",
        "badge": "All Features",
        "tagline": "Full enterprise platform: Live APIs & webhooks, store auto-sync, SSO, branding, Co-Owners, Vault & daily digest.",
        "features": {k: True for k in _ALL_SAAS_FEATURE_KEYS},
    },
}


def normalize_saas_plans_config(raw_cfg: dict | None = None) -> dict:
    """Merge stored admin SaaS plan settings cleanly with default plan keys and catalog features."""
    raw_plans = (raw_cfg or {}).get("plans") if isinstance(raw_cfg, dict) else None
    ordered_keys = ("tier_1", "tier_2", "tier_3")
    normalized_plans: dict[str, dict] = {}
    for pk in ordered_keys:
        base = DEFAULT_WHATSFLOW_SAAS_PLANS[pk]
        inc = raw_plans.get(pk) if isinstance(raw_plans, dict) and isinstance(raw_plans.get(pk), dict) else {}
        inc_feats = inc.get("features") if isinstance(inc.get("features"), dict) else {}
        merged_feats = {
            fk: bool(inc_feats[fk]) if fk in inc_feats else bool(base["features"].get(fk, False))
            for fk in _ALL_SAAS_FEATURE_KEYS
        }
        try:
            p_ngn = max(0, int(inc.get("price_ngn", base["price_ngn"])))
        except (TypeError, ValueError):
            p_ngn = base["price_ngn"]
        try:
            p_usd = max(0, int(inc.get("price_usd", base["price_usd"])))
        except (TypeError, ValueError):
            p_usd = base["price_usd"]
        normalized_plans[pk] = {
            "key": pk,
            "name": (str(inc.get("name") or "").strip() or base["name"]),
            "price_ngn": p_ngn,
            "price_usd": p_usd,
            "billing_label": (str(inc.get("billing_label") or "").strip() or base["billing_label"]),
            "badge": (str(inc.get("badge") or "").strip() or base["badge"]),
            "tagline": (str(inc.get("tagline") or "").strip() or base["tagline"]),
            "features": merged_feats,
        }
    return {
        "plans": normalized_plans,
        "plan_order": list(ordered_keys),
        "feature_catalog": WHATSFLOW_SAAS_FEATURE_CATALOG,
    }


def resolve_effective_features_from_plan(
    plans_cfg: dict,
    subscription_plan: str | None,
    feature_overrides: dict | None = None,
) -> tuple[str, str, dict[str, bool]]:
    """Resolve (plan_key, plan_name, feature_flags) combining the plan tier with optional per-business overrides."""
    clean_pk = (subscription_plan or "").strip().lower()
    plans_map = plans_cfg.get("plans") or DEFAULT_WHATSFLOW_SAAS_PLANS
    if clean_pk not in plans_map:
        clean_pk = "tier_3"
    plan_obj = plans_map[clean_pk]
    feats = dict(plan_obj.get("features") or {})
    if isinstance(feature_overrides, dict):
        for fk, val in feature_overrides.items():
            if fk in _ALL_SAAS_FEATURE_KEYS and isinstance(val, bool):
                feats[fk] = val
    return clean_pk, str(plan_obj.get("name") or clean_pk), feats

_pool: ThreadedConnectionPool | None = None


def _get_pool() -> ThreadedConnectionPool:
    global _pool
    if _pool is None:
        _pool = ThreadedConnectionPool(
            minconn=3,
            maxconn=24,
            dsn=DB_URL,
            connect_timeout=10,
            keepalives=1,
            keepalives_idle=30,
            keepalives_interval=10,
            keepalives_count=3,
        )
    return _pool


@contextmanager
def get_conn():
    """Borrow a warm PostgreSQL connection from the pool, commit on success, and discard dead connections safely."""
    pool = _get_pool()
    conn = pool.getconn()
    if conn.closed:
        pool.putconn(conn, close=True)
        conn = pool.getconn()
    broken = False
    try:
        yield conn
        if not conn.closed:
            conn.commit()
    except Exception:
        if not conn.closed:
            try:
                conn.rollback()
            except Exception:
                broken = True
        raise
    finally:
        if broken or conn.closed:
            pool.putconn(conn, close=True)
        else:
            pool.putconn(conn)


_schema_updated = False
_schema_lock = threading.Lock()


def normalize_phone(raw: str | None) -> str:
    """Normalize phone numbers so '234807...' and '+234 807...' resolve to '+234807...'."""
    digits = "".join(ch for ch in (raw or "") if ch.isdigit())
    return f"+{digits}" if digits else (raw or "").strip()


def parse_escalation_phones(raw: str | None) -> list[str]:
    """Split a comma/semicolon/newline-separated escalation phone string into unique normalized phones."""
    if not raw:
        return []
    seen: set[str] = set()
    phones: list[str] = []
    for part in re.split(r"[,;\n]+", raw):
        cleaned = part.strip()
        if not cleaned:
            continue
        norm = normalize_phone(cleaned)
        if norm and norm not in seen:
            seen.add(norm)
            phones.append(norm)
    return phones


def format_escalation_phones(raw: str | None) -> str | None:
    """Normalize one or more escalation phone numbers into a canonical comma-separated string."""
    phones = parse_escalation_phones(raw)
    return ", ".join(phones) if phones else None


MAX_ESCALATION_PHONES = 5


def _run_schema_ddl(conn) -> None:
    with conn.cursor() as cur:
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS assistant_name TEXT")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS business_summary TEXT")
        cur.execute(
            "ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS escalation_stages TEXT DEFAULT 'serious_buyer,urgent_or_complaint,human_requested'"
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_chat_states (
                business_id INTEGER NOT NULL,
                customer_phone TEXT NOT NULL,
                ai_paused BOOLEAN NOT NULL DEFAULT FALSE,
                customer_name TEXT,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (business_id, customer_phone)
            )
            """
        )
        cur.execute("ALTER TABLE whatsflow_chat_states ADD COLUMN IF NOT EXISTS customer_name TEXT")
        cur.execute("ALTER TABLE whatsflow_messages ADD COLUMN IF NOT EXISTS media_data BYTEA")
        cur.execute("ALTER TABLE whatsflow_messages ADD COLUMN IF NOT EXISTS media_mime TEXT")
        cur.execute("ALTER TABLE whatsflow_messages ADD COLUMN IF NOT EXISTS media_url TEXT")
        cur.execute("ALTER TABLE whatsflow_messages ADD COLUMN IF NOT EXISTS media_name TEXT")
        cur.execute("ALTER TABLE whatsflow_messages ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_messages ADD COLUMN IF NOT EXISTS channel TEXT NOT NULL DEFAULT 'whatsapp'")
        cur.execute("ALTER TABLE whatsflow_messages ADD COLUMN IF NOT EXISTS sender_name TEXT DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_messages ADD COLUMN IF NOT EXISTS message_type TEXT NOT NULL DEFAULT 'text'")
        cur.execute("ALTER TABLE whatsflow_orders ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_orders ADD COLUMN IF NOT EXISTS reminded_at TIMESTAMPTZ DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS auto_remind_hours INTEGER NOT NULL DEFAULT 0")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS owner_user_id INTEGER DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS live_products_url TEXT DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS live_sales_url TEXT DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS live_api_key TEXT DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS live_api_sources TEXT DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS staff_pin_hash TEXT DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS developer_pin_hash TEXT DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS owner_name TEXT DEFAULT NULL")
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_staff (
                id SERIAL PRIMARY KEY,
                business_id INTEGER NOT NULL,
                full_name TEXT NOT NULL,
                phone TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'cashier',
                branch_name TEXT DEFAULT '',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cur.execute("ALTER TABLE whatsflow_staff ADD COLUMN IF NOT EXISTS branch_name TEXT DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_staff DROP CONSTRAINT IF EXISTS whatsflow_staff_business_id_phone_key")
        cur.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_whatsflow_staff_biz_phone
            ON whatsflow_staff (business_id, phone)
            WHERE phone IS NOT NULL AND phone <> ''
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_role_permissions (
                business_id INTEGER NOT NULL,
                role TEXT NOT NULL,
                permissions TEXT NOT NULL,
                ai_tone TEXT NOT NULL DEFAULT 'friendly_lagos',
                PRIMARY KEY (business_id, role)
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_custom_permissions (
                id SERIAL PRIMARY KEY,
                business_id INTEGER NOT NULL,
                perm_key TEXT NOT NULL,
                label TEXT NOT NULL,
                description TEXT DEFAULT '',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE (business_id, perm_key)
            )
            """
        )
        cur.execute("ALTER TABLE whatsflow_role_permissions ADD COLUMN IF NOT EXISTS ai_tone TEXT NOT NULL DEFAULT 'friendly_lagos'")
        cur.execute(
            """
            INSERT INTO whatsflow_staff (business_id, full_name, phone, role)
            SELECT b.id, TRIM(b.owner_name), '', 'owner'
            FROM whatsflow_businesses b
            WHERE b.owner_name IS NOT NULL
              AND TRIM(b.owner_name) <> ''
              AND NOT EXISTS (
                  SELECT 1 FROM whatsflow_staff s
                  WHERE s.business_id = b.id
                    AND LOWER(TRIM(s.full_name)) = LOWER(TRIM(b.owner_name))
              )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_users (
                id SERIAL PRIMARY KEY,
                email TEXT UNIQUE NOT NULL,
                full_name TEXT,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'owner',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_business_members (
                business_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                role TEXT NOT NULL DEFAULT 'agent',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (business_id, user_id)
            )
            """
        )
        cur.execute("ALTER TABLE whatsflow_catalog_chunks ADD COLUMN IF NOT EXISTS source_url TEXT")
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_processed_webhooks (
                message_id TEXT PRIMARY KEY,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_escalations (
                id SERIAL PRIMARY KEY,
                business_id INTEGER NOT NULL,
                customer_phone TEXT NOT NULL,
                stage TEXT NOT NULL,
                stage_label TEXT,
                question TEXT,
                summary TEXT,
                target_phone TEXT,
                whatsapp_sent BOOLEAN NOT NULL DEFAULT FALSE,
                resolved BOOLEAN NOT NULL DEFAULT FALSE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_voice_settings (
                business_id INTEGER PRIMARY KEY,
                voice_enabled BOOLEAN NOT NULL DEFAULT TRUE,
                voice_mode TEXT NOT NULL DEFAULT 'pipeline',
                language_mode TEXT NOT NULL DEFAULT 'auto',
                stt_provider TEXT NOT NULL DEFAULT 'faster_whisper',
                tts_provider TEXT NOT NULL DEFAULT 'yarngpt',
                voice_id TEXT DEFAULT 'yarngpt_warm_ng',
                cloned_voice_url TEXT DEFAULT NULL,
                spoken_greeting TEXT DEFAULT '',
                sip_phone_number TEXT DEFAULT '',
                sip_provider TEXT NOT NULL DEFAULT 'africastalking',
                call_recording_enabled BOOLEAN NOT NULL DEFAULT TRUE,
                auto_whatsapp_followup BOOLEAN NOT NULL DEFAULT TRUE,
                google_calendar_id TEXT DEFAULT '',
                webhook_url TEXT DEFAULT '',
                mcp_servers_json TEXT DEFAULT '[]',
                industry_preset TEXT DEFAULT 'auto',
                max_call_minutes INTEGER NOT NULL DEFAULT 15,
                monthly_minutes_limit INTEGER NOT NULL DEFAULT 1000,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_voice_calls (
                id SERIAL PRIMARY KEY,
                business_id INTEGER NOT NULL,
                caller_phone TEXT NOT NULL DEFAULT '',
                caller_name TEXT DEFAULT '',
                caller_role TEXT NOT NULL DEFAULT 'customer',
                channel TEXT NOT NULL DEFAULT 'webrtc',
                direction TEXT NOT NULL DEFAULT 'inbound',
                room_name TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active',
                started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                ended_at TIMESTAMPTZ DEFAULT NULL,
                duration_seconds INTEGER NOT NULL DEFAULT 0,
                language_detected TEXT DEFAULT 'English',
                recording_url TEXT DEFAULT '',
                transcript_json TEXT DEFAULT '[]',
                summary TEXT DEFAULT '',
                outcome TEXT DEFAULT 'resolved',
                drop_reason TEXT DEFAULT '',
                escalation_id INTEGER DEFAULT NULL,
                order_id INTEGER DEFAULT NULL
            )
            """
        )
        cur.execute("ALTER TABLE whatsflow_voice_settings ADD COLUMN IF NOT EXISTS google_refresh_token TEXT DEFAULT ''")
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_appointments (
                id SERIAL PRIMARY KEY,
                business_id INTEGER NOT NULL,
                customer_phone TEXT NOT NULL DEFAULT '',
                customer_name TEXT NOT NULL DEFAULT '',
                service_or_reason TEXT NOT NULL DEFAULT '',
                appointment_date TEXT NOT NULL,
                appointment_time TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'confirmed',
                google_event_id TEXT DEFAULT '',
                google_event_link TEXT DEFAULT '',
                source_channel TEXT NOT NULL DEFAULT 'voice',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_outbound_calls (
                id SERIAL PRIMARY KEY,
                business_id INTEGER NOT NULL,
                target_phone TEXT NOT NULL,
                target_name TEXT DEFAULT '',
                purpose TEXT NOT NULL DEFAULT 'Follow-up call',
                script_context TEXT DEFAULT '',
                language_mode TEXT DEFAULT 'auto',
                scheduled_for TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                status TEXT NOT NULL DEFAULT 'pending',
                call_id INTEGER DEFAULT NULL,
                last_error TEXT DEFAULT '',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cur.execute("ALTER TABLE whatsflow_voice_settings ADD COLUMN IF NOT EXISTS voice_plan TEXT NOT NULL DEFAULT 'starter_free'")
        cur.execute("ALTER TABLE whatsflow_voice_settings ADD COLUMN IF NOT EXISTS voice_minutes_bonus INTEGER NOT NULL DEFAULT 0")
        cur.execute("ALTER TABLE whatsflow_voice_settings ADD COLUMN IF NOT EXISTS whatsapp_calling_enabled BOOLEAN NOT NULL DEFAULT FALSE")
        cur.execute("ALTER TABLE whatsflow_voice_calls ADD COLUMN IF NOT EXISTS external_session_id TEXT DEFAULT ''")
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_voice_topups (
                id SERIAL PRIMARY KEY,
                business_id INTEGER NOT NULL,
                provider TEXT NOT NULL DEFAULT 'paystack',
                reference TEXT UNIQUE NOT NULL,
                minutes_purchased INTEGER NOT NULL,
                amount_ngn NUMERIC(12, 2) NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                payment_url TEXT DEFAULT '',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                paid_at TIMESTAMPTZ DEFAULT NULL
            )
            """
        )
        # Multi-tenant SaaS tenancy, plans, and shared-number routing
        cur.execute("ALTER TABLE whatsflow_users ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'active'")
        cur.execute("ALTER TABLE whatsflow_users ADD COLUMN IF NOT EXISTS created_by_user_id INTEGER DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_users ADD COLUMN IF NOT EXISTS allowed_store_limit INTEGER NOT NULL DEFAULT 1")
        cur.execute("ALTER TABLE whatsflow_users ADD COLUMN IF NOT EXISTS phone TEXT DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_users ADD COLUMN IF NOT EXISTS extra_phones TEXT DEFAULT '[]'")
        cur.execute("ALTER TABLE whatsflow_users ADD COLUMN IF NOT EXISTS email_verified BOOLEAN NOT NULL DEFAULT TRUE")
        cur.execute("ALTER TABLE whatsflow_users ADD COLUMN IF NOT EXISTS email_verify_token_hash TEXT DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_users ADD COLUMN IF NOT EXISTS email_verify_expires_at TIMESTAMPTZ DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_users ADD COLUMN IF NOT EXISTS pending_email TEXT DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_users ADD COLUMN IF NOT EXISTS email_change_token_hash TEXT DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_users ADD COLUMN IF NOT EXISTS email_change_expires_at TIMESTAMPTZ DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_users ADD COLUMN IF NOT EXISTS reset_token_hash TEXT DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_users ADD COLUMN IF NOT EXISTS reset_expires_at TIMESTAMPTZ DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_users ADD COLUMN IF NOT EXISTS pending_password_hash TEXT DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_users ADD COLUMN IF NOT EXISTS notification_prefs TEXT DEFAULT '{}'")
        cur.execute("ALTER TABLE whatsflow_users ADD COLUMN IF NOT EXISTS token_version INTEGER NOT NULL DEFAULT 1")
        cur.execute("ALTER TABLE whatsflow_users ADD COLUMN IF NOT EXISTS avatar_url TEXT DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_users ADD COLUMN IF NOT EXISTS preferred_ai_tone TEXT DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS approval_escalated BOOLEAN NOT NULL DEFAULT FALSE")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS approval_escalated_at TIMESTAMPTZ DEFAULT NULL")
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_setup_requests (
                id SERIAL PRIMARY KEY,
                business_id INTEGER NOT NULL,
                requester_user_id INTEGER NOT NULL,
                topic TEXT NOT NULL DEFAULT 'general',
                message TEXT NOT NULL DEFAULT '',
                allow_admin_access BOOLEAN NOT NULL DEFAULT TRUE,
                status TEXT NOT NULL DEFAULT 'open',
                admin_notes TEXT DEFAULT '',
                resolved_by_user_id INTEGER DEFAULT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS is_platform_bot BOOLEAN NOT NULL DEFAULT FALSE")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS external_store_id TEXT DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS partner_slug TEXT DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS developer_name TEXT DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS support_email TEXT DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS share_developer_in_ai BOOLEAN NOT NULL DEFAULT TRUE")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS widget_button_label TEXT DEFAULT ''")
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_partner_platforms (
                id SERIAL PRIMARY KEY,
                slug TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                api_base_url TEXT DEFAULT '',
                tenants_sync_url TEXT DEFAULT '',
                public_directory_url TEXT DEFAULT '',
                sync_secret TEXT NOT NULL,
                platform_business_id INTEGER DEFAULT NULL,
                whatsapp_number TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active',
                owner_user_id INTEGER DEFAULT NULL,
                approved_by_user_id INTEGER DEFAULT NULL,
                approved_at TIMESTAMPTZ DEFAULT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cur.execute("ALTER TABLE whatsflow_partner_platforms ADD COLUMN IF NOT EXISTS owner_user_id INTEGER DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_partner_platforms ADD COLUMN IF NOT EXISTS approved_by_user_id INTEGER DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_partner_platforms ADD COLUMN IF NOT EXISTS approved_at TIMESTAMPTZ DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_partner_platforms ADD COLUMN IF NOT EXISTS widget_enabled BOOLEAN NOT NULL DEFAULT TRUE")
        cur.execute("ALTER TABLE whatsflow_partner_platforms ADD COLUMN IF NOT EXISTS vault_pin_hash TEXT DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_partner_platforms ADD COLUMN IF NOT EXISTS vault_reset_requested BOOLEAN NOT NULL DEFAULT FALSE")
        cur.execute("ALTER TABLE whatsflow_partner_platforms ADD COLUMN IF NOT EXISTS vault_reset_requested_at TIMESTAMPTZ DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_partner_platforms ADD COLUMN IF NOT EXISTS public_knowledge_api_url TEXT DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_partner_platforms ADD COLUMN IF NOT EXISTS copilot_knowledge_url TEXT DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_partner_platforms ADD COLUMN IF NOT EXISTS copilot_query_url TEXT DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_partner_platforms ADD COLUMN IF NOT EXISTS subscription_plan TEXT NOT NULL DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_partner_platforms ADD COLUMN IF NOT EXISTS feature_overrides JSONB NOT NULL DEFAULT '{}'::jsonb")
        # Assign highest plan cleanly to any existing pre-plan registered businesses without hardcoding tenant names
        cur.execute("UPDATE whatsflow_partner_platforms SET subscription_plan = 'tier_3' WHERE COALESCE(subscription_plan, '') = ''")
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_partner_owners (
                id SERIAL PRIMARY KEY,
                partner_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                role TEXT NOT NULL DEFAULT 'business_owner',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE (partner_id, user_id)
            )
            """
        )
        cur.execute("ALTER TABLE whatsflow_setup_requests ADD COLUMN IF NOT EXISTS partner_slug TEXT DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_setup_requests ADD COLUMN IF NOT EXISTS escalated_to_super_admin BOOLEAN NOT NULL DEFAULT FALSE")
        cur.execute("ALTER TABLE whatsflow_setup_requests ADD COLUMN IF NOT EXISTS escalated_at TIMESTAMPTZ DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_setup_requests ADD COLUMN IF NOT EXISTS escalated_by_user_id INTEGER DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_setup_requests ADD COLUMN IF NOT EXISTS contact_name TEXT DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_setup_requests ADD COLUMN IF NOT EXISTS contact_email TEXT DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_setup_requests ADD COLUMN IF NOT EXISTS contact_phone TEXT DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_setup_requests ADD COLUMN IF NOT EXISTS source_channel TEXT DEFAULT 'dashboard'")
        cur.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_whatsflow_biz_partner_ext
            ON whatsflow_businesses (LOWER(COALESCE(partner_slug, '')), external_store_id)
            WHERE external_store_id IS NOT NULL AND external_store_id <> ''
            """
        )
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS store_code TEXT DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS plan_tier TEXT NOT NULL DEFAULT 'growth'")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS ai_enabled BOOLEAN NOT NULL DEFAULT TRUE")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'active'")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS monthly_message_limit INTEGER NOT NULL DEFAULT 2000")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS whatsapp_display_number TEXT DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS directory_visible BOOLEAN NOT NULL DEFAULT TRUE")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS live_api_auth_type TEXT NOT NULL DEFAULT 'x_api_key'")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS live_api_auth_header TEXT DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS webhook_url TEXT DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS webhook_secret TEXT DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS widget_key TEXT DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS plan_expires_at TIMESTAMPTZ DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS logo_url TEXT DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS chatbox_display_name TEXT DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS claim_passkey TEXT DEFAULT ''")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS claim_passkey_updated_at TIMESTAMPTZ DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS claim_passkey_expires_at TIMESTAMPTZ DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS digest_enabled BOOLEAN NOT NULL DEFAULT FALSE")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS digest_frequency TEXT NOT NULL DEFAULT 'daily'")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS last_digest_sent_at TIMESTAMPTZ DEFAULT NULL")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS demand_tracker_enabled BOOLEAN NOT NULL DEFAULT TRUE")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS widget_brand_color TEXT NOT NULL DEFAULT '#064e3b'")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS quick_replies TEXT DEFAULT '[]'")
        cur.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_whatsflow_biz_widget_key
            ON whatsflow_businesses (widget_key)
            WHERE widget_key IS NOT NULL AND widget_key <> ''
            """
        )
        cur.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_whatsflow_biz_store_code
            ON whatsflow_businesses (LOWER(store_code))
            WHERE store_code IS NOT NULL AND store_code <> ''
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_phone_routes (
                customer_phone TEXT PRIMARY KEY,
                active_business_id INTEGER NOT NULL,
                route_mode TEXT NOT NULL DEFAULT 'store',
                partner_slug TEXT DEFAULT '',
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cur.execute("ALTER TABLE whatsflow_phone_routes ADD COLUMN IF NOT EXISTS route_mode TEXT NOT NULL DEFAULT 'store'")
        cur.execute("ALTER TABLE whatsflow_phone_routes ADD COLUMN IF NOT EXISTS partner_slug TEXT DEFAULT ''")
        # Backfill store_code for existing businesses that lack one
        cur.execute(
            """
            UPDATE whatsflow_businesses
            SET store_code = UPPER(COALESCE(NULLIF(REGEXP_REPLACE(name, '[^a-zA-Z0-9]', '', 'g'), ''), 'STORE')) || id
            WHERE (store_code IS NULL OR TRIM(store_code) = '')
            """
        )
        # Ensure one neutral platform-level bot slot exists for general SaaS onboarding
        cur.execute(
            """
            INSERT INTO whatsflow_businesses (
                name, industry, welcome_message, ai_tone, assistant_name, business_summary,
                owner_name, is_platform_bot, store_code, plan_tier, ai_enabled, status, monthly_message_limit
            )
            SELECT
                'Platform General AI',
                'software_saas',
                'Hello! Welcome to our platform assistant. How can I help your business today?',
                'formal',
                'Lina',
                'Answer general platform questions, supported features, pricing tiers, and onboarding steps cleanly. Never invent or expose private tenant business records.',
                'Platform Admin',
                TRUE,
                'PLATFORM',
                'enterprise',
                TRUE,
                'active',
                50000
            WHERE NOT EXISTS (SELECT 1 FROM whatsflow_businesses WHERE is_platform_bot = TRUE)
            """
        )
        # Guard legacy phone backfill so cold starts skip table-locking UPDATEs once clean
        cur.execute(
            "SELECT 1 FROM whatsflow_messages WHERE customer_phone ~ '^[0-9]{7,}$' LIMIT 1"
        )
        if cur.fetchone():
            cur.execute(
                "UPDATE whatsflow_messages SET customer_phone = '+' || customer_phone WHERE customer_phone ~ '^[0-9]{7,}$'"
            )
        cur.execute(
            "SELECT 1 FROM whatsflow_orders WHERE customer_phone ~ '^[0-9]{7,}$' LIMIT 1"
        )
        if cur.fetchone():
            cur.execute(
                "UPDATE whatsflow_orders SET customer_phone = '+' || customer_phone WHERE customer_phone ~ '^[0-9]{7,}$'"
            )
        # Performance indexes on hot query paths (inbox, orders, tenants, staff, voice, auth tokens)
        for idx_sql in (
            "CREATE INDEX IF NOT EXISTS idx_wf_messages_biz_created ON whatsflow_messages (business_id, created_at DESC) WHERE deleted_at IS NULL",
            "CREATE INDEX IF NOT EXISTS idx_wf_messages_biz_phone_created ON whatsflow_messages (business_id, customer_phone, created_at DESC) WHERE deleted_at IS NULL",
            "CREATE INDEX IF NOT EXISTS idx_wf_messages_biz_channel_created ON whatsflow_messages (business_id, channel, created_at DESC) WHERE deleted_at IS NULL",
            "CREATE INDEX IF NOT EXISTS idx_wf_orders_biz_created ON whatsflow_orders (business_id, created_at DESC) WHERE deleted_at IS NULL",
            "CREATE INDEX IF NOT EXISTS idx_wf_orders_biz_phone ON whatsflow_orders (business_id, customer_phone) WHERE deleted_at IS NULL",
            "CREATE INDEX IF NOT EXISTS idx_wf_biz_owner_user ON whatsflow_businesses (owner_user_id)",
            "CREATE INDEX IF NOT EXISTS idx_wf_biz_partner_lower ON whatsflow_businesses (LOWER(COALESCE(partner_slug, '')))",
            "CREATE INDEX IF NOT EXISTS idx_wf_biz_members_user ON whatsflow_business_members (user_id)",
            "CREATE INDEX IF NOT EXISTS idx_wf_staff_phone ON whatsflow_staff (phone) WHERE phone <> ''",
            "CREATE INDEX IF NOT EXISTS idx_wf_escalations_biz_resolved ON whatsflow_escalations (business_id, resolved, created_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_wf_catalog_biz_file ON whatsflow_catalog_chunks (business_id, filename)",
            "CREATE INDEX IF NOT EXISTS idx_wf_catalog_fts ON whatsflow_catalog_chunks USING GIN (to_tsvector('english', content))",
            "CREATE INDEX IF NOT EXISTS idx_wf_setup_req_biz_status ON whatsflow_setup_requests (business_id, status)",
            "CREATE INDEX IF NOT EXISTS idx_wf_setup_req_partner ON whatsflow_setup_requests (LOWER(COALESCE(partner_slug, '')))",
            "CREATE INDEX IF NOT EXISTS idx_wf_voice_calls_biz_started ON whatsflow_voice_calls (business_id, started_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_wf_appointments_biz_date ON whatsflow_appointments (business_id, appointment_date DESC)",
            "CREATE INDEX IF NOT EXISTS idx_wf_outbound_biz_sched ON whatsflow_outbound_calls (business_id, scheduled_for DESC)",
            "CREATE INDEX IF NOT EXISTS idx_wf_voice_topups_biz ON whatsflow_voice_topups (business_id)",
            "CREATE INDEX IF NOT EXISTS idx_wf_partner_owners_user ON whatsflow_partner_owners (user_id)",
            "CREATE INDEX IF NOT EXISTS idx_wf_users_verify_hash ON whatsflow_users (email_verify_token_hash) WHERE email_verify_token_hash IS NOT NULL",
            "CREATE INDEX IF NOT EXISTS idx_wf_users_reset_hash ON whatsflow_users (reset_token_hash) WHERE reset_token_hash IS NOT NULL",
            "CREATE INDEX IF NOT EXISTS idx_wf_users_email_chg_hash ON whatsflow_users (email_change_token_hash) WHERE email_change_token_hash IS NOT NULL",
        ):
            cur.execute(idx_sql)
        # Backfill primary owner_user_id into whatsflow_partner_owners (Super Admin is NOT auto-linked)
        cur.execute(
            """
            INSERT INTO whatsflow_partner_owners (partner_id, user_id, role)
            SELECT id, owner_user_id, 'business_owner'
            FROM whatsflow_partner_platforms
            WHERE owner_user_id IS NOT NULL
            ON CONFLICT (partner_id, user_id) DO NOTHING
            """
        )
        cur.execute(
            """
            UPDATE whatsflow_businesses
            SET widget_key = 'wf_' || SUBSTRING(MD5(id::text || RANDOM()::text || NOW()::text), 1, 16)
            WHERE COALESCE(is_platform_bot, FALSE) = TRUE
              AND COALESCE(widget_key, '') = ''
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_admin_settings (
                setting_key TEXT PRIMARY KEY,
                setting_value JSONB NOT NULL DEFAULT '{}'::jsonb,
                updated_at TIMESTAMPTZ DEFAULT NOW()
            )
            """
        )
        cur.execute(
            """
            INSERT INTO whatsflow_admin_settings (setting_key, setting_value)
            VALUES ('whatsflow_saas_plans', %s::jsonb)
            ON CONFLICT (setting_key) DO NOTHING
            """,
            (json.dumps({"plans": DEFAULT_WHATSFLOW_SAAS_PLANS}),),
        )
        # One-time idempotent backfill so existing saved Business roles default chatbox_reply_sound ON until explicitly toggled OFF
        cur.execute(
            "SELECT 1 FROM whatsflow_admin_settings WHERE setting_key = 'backfill_chatbox_reply_sound_v1' LIMIT 1"
        )
        if not cur.fetchone():
            cur.execute(
                """
                UPDATE whatsflow_role_permissions
                SET permissions = CASE
                    WHEN COALESCE(TRIM(permissions), '') = '' THEN 'chatbox_reply_sound'
                    ELSE permissions || ',chatbox_reply_sound'
                END
                WHERE role IN ('business_owner', 'store_owner', 'customer')
                  AND (permissions IS NULL OR permissions NOT LIKE '%%chatbox_reply_sound%%')
                """
            )
            cur.execute(
                """
                INSERT INTO whatsflow_admin_settings (setting_key, setting_value, updated_at)
                VALUES ('backfill_chatbox_reply_sound_v1', '{"done": true}'::jsonb, NOW())
                ON CONFLICT (setting_key) DO NOTHING
                """
            )
        # One-time idempotent migration: unify all workspaces under Super Admin's single Global AI Name ('Lina')
        cur.execute(
            "SELECT 1 FROM whatsflow_admin_settings WHERE setting_key = 'unify_global_ai_name_lina_v1' LIMIT 1"
        )
        if not cur.fetchone():
            cur.execute("UPDATE whatsflow_businesses SET assistant_name = 'Lina'")
            cur.execute(
                """
                INSERT INTO whatsflow_admin_settings (setting_key, setting_value, updated_at)
                VALUES ('unify_global_ai_name_lina_v1', '{"done": true, "assistant_name": "Lina"}'::jsonb, NOW())
                ON CONFLICT (setting_key) DO NOTHING
                """
            )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_store_links (
                store_a_id INTEGER NOT NULL REFERENCES whatsflow_businesses(id) ON DELETE CASCADE,
                store_b_id INTEGER NOT NULL REFERENCES whatsflow_businesses(id) ON DELETE CASCADE,
                linked_by_user_id INTEGER REFERENCES whatsflow_users(id) ON DELETE SET NULL,
                created_at TIMESTAMPTZ DEFAULT NOW(),
                PRIMARY KEY (store_a_id, store_b_id)
            )
            """
        )
        # Expire any legacy static passkeys that have no expiration timestamp
        cur.execute(
            """
            UPDATE whatsflow_businesses
            SET claim_passkey = '', claim_passkey_updated_at = NULL
            WHERE COALESCE(claim_passkey, '') <> '' AND claim_passkey_expires_at IS NULL
            """
        )


        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_missed_demands (
                id SERIAL PRIMARY KEY,
                business_id INTEGER NOT NULL,
                item_query TEXT NOT NULL,
                sample_message TEXT DEFAULT '',
                channel TEXT NOT NULL DEFAULT 'whatsapp',
                ask_count INTEGER NOT NULL DEFAULT 1,
                resolved BOOLEAN NOT NULL DEFAULT FALSE,
                last_asked_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_wf_missed_demands_biz ON whatsflow_missed_demands (business_id, resolved, ask_count DESC)"
        )
        cur.execute(
            "ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS cached_catalog_json TEXT DEFAULT ''"
        )
        cur.execute(
            "ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS cached_catalog_synced_at TIMESTAMPTZ DEFAULT NULL"
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_ai_memory_rules (
                id SERIAL PRIMARY KEY,
                business_id INTEGER NOT NULL,
                topic_key TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                instruction_text TEXT NOT NULL,
                is_active BOOLEAN NOT NULL DEFAULT TRUE,
                source_channel TEXT NOT NULL DEFAULT 'whatsapp',
                updated_by_user_id INTEGER DEFAULT NULL,
                updated_by_name TEXT NOT NULL DEFAULT '',
                updated_by_phone TEXT NOT NULL DEFAULT '',
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cur.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_wf_ai_mem_rule_biz_topic ON whatsflow_ai_memory_rules (business_id, topic_key)"
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_ai_memory_revisions (
                id SERIAL PRIMARY KEY,
                rule_id INTEGER REFERENCES whatsflow_ai_memory_rules(id) ON DELETE CASCADE,
                business_id INTEGER NOT NULL,
                topic_key TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                previous_memory TEXT NOT NULL DEFAULT '',
                new_memory TEXT NOT NULL DEFAULT '',
                action TEXT NOT NULL DEFAULT 'create',
                source_channel TEXT NOT NULL DEFAULT 'whatsapp',
                changed_by_user_id INTEGER DEFAULT NULL,
                changed_by_name TEXT NOT NULL DEFAULT '',
                changed_by_phone TEXT NOT NULL DEFAULT '',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_wf_ai_mem_rev_biz_time ON whatsflow_ai_memory_revisions (business_id, created_at DESC, id DESC)"
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_copilot_threads (
                id SERIAL PRIMARY KEY,
                actor_key TEXT NOT NULL,
                user_id INTEGER DEFAULT NULL,
                portal_scope TEXT NOT NULL DEFAULT 'store',
                workspace_id INTEGER DEFAULT NULL,
                title TEXT NOT NULL DEFAULT 'New Conversation',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_wf_copilot_threads_actor ON whatsflow_copilot_threads (actor_key, updated_at DESC, id DESC)"
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_copilot_messages (
                id SERIAL PRIMARY KEY,
                thread_id INTEGER NOT NULL REFERENCES whatsflow_copilot_threads(id) ON DELETE CASCADE,
                actor_key TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_wf_copilot_msgs_thread ON whatsflow_copilot_messages (thread_id, id ASC)"
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_partner_app_modules (
                id SERIAL PRIMARY KEY,
                partner_slug TEXT NOT NULL,
                module_key TEXT NOT NULL,
                route_path TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'General',
                summary TEXT NOT NULL DEFAULT '',
                guide_text TEXT NOT NULL DEFAULT '',
                pin_notes TEXT NOT NULL DEFAULT '',
                required_permissions JSONB NOT NULL DEFAULT '[]'::jsonb,
                allowed_roles JSONB NOT NULL DEFAULT '[]'::jsonb,
                min_plan TEXT NOT NULL DEFAULT 'starter',
                admin_only BOOLEAN NOT NULL DEFAULT FALSE,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE (partner_slug, module_key)
            )
            """
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_wf_partner_modules_slug_route ON whatsflow_partner_app_modules (partner_slug, route_path)"
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_wa_handoffs (
                business_id INTEGER NOT NULL,
                customer_phone TEXT NOT NULL,
                thread_id INTEGER DEFAULT NULL,
                turns_json JSONB NOT NULL DEFAULT '[]'::jsonb,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (business_id, customer_phone)
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsflow_ai_traces (
                id SERIAL PRIMARY KEY,
                business_id INTEGER DEFAULT NULL,
                partner_slug TEXT NOT NULL DEFAULT '',
                channel TEXT NOT NULL DEFAULT 'widget',
                mode TEXT NOT NULL DEFAULT 'public',
                actor_tier TEXT NOT NULL DEFAULT 'customer',
                model_name TEXT NOT NULL DEFAULT '',
                latency_ms INTEGER NOT NULL DEFAULT 0,
                prompt_tokens INTEGER NOT NULL DEFAULT 0,
                completion_tokens INTEGER NOT NULL DEFAULT 0,
                total_tokens INTEGER NOT NULL DEFAULT 0,
                tool_calls_json JSONB NOT NULL DEFAULT '[]'::jsonb,
                status TEXT NOT NULL DEFAULT 'ok',
                error_text TEXT NOT NULL DEFAULT '',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_wf_ai_traces_created ON whatsflow_ai_traces (created_at DESC, id DESC)"
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_wf_ai_traces_biz_created ON whatsflow_ai_traces (business_id, created_at DESC)"
        )


CURRENT_SCHEMA_VERSION = "2026_12_31_d"


def ensure_schema_updates() -> None:
    """Run idempotent schema migration once per server process (fast-path skipped when version matches)."""
    global _schema_updated
    if _schema_updated:
        return
    with _schema_lock:
        if _schema_updated:
            return
        with get_conn() as conn:
            prev_autocommit = conn.autocommit
            conn.autocommit = True
            try:
                if not os.getenv("PYTEST_CURRENT_TEST"):
                    try:
                        with conn.cursor() as cur:
                            cur.execute(
                                "SELECT 1 FROM whatsflow_admin_settings WHERE setting_key = 'schema_version' AND setting_value->>'v' = %s LIMIT 1",
                                (CURRENT_SCHEMA_VERSION,),
                            )
                            if cur.fetchone():
                                _schema_updated = True
                                return
                    except Exception:
                        if not conn.autocommit and not conn.closed:
                            conn.rollback()
                _run_schema_ddl(conn)
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO whatsflow_admin_settings (setting_key, setting_value, updated_at)
                        VALUES ('schema_version', %s::jsonb, NOW())
                        ON CONFLICT (setting_key)
                        DO UPDATE SET setting_value = EXCLUDED.setting_value, updated_at = NOW()
                        """,
                        (f'{{"v": "{CURRENT_SCHEMA_VERSION}"}}',),
                    )
            finally:
                if not conn.closed:
                    conn.autocommit = prev_autocommit
        _schema_updated = True
