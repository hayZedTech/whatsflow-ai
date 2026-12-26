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
        "view_platform_stats",
    ],
    "store_owner": [
        "share_owner_name",
        "share_developer_name",
        "share_pricing_plans",
        "share_public_stores",
        "share_support_contact",
        "share_onboarding_links",
    ],
    "customer": [
        "share_owner_name",
        "share_developer_name",
        "share_pricing_plans",
        "share_public_stores",
        "share_support_contact",
        "share_onboarding_links",
    ],
}

_pool: ThreadedConnectionPool | None = None


def _get_pool() -> ThreadedConnectionPool:
    global _pool
    if _pool is None:
        _pool = ThreadedConnectionPool(
            minconn=1,
            maxconn=20,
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
    """Borrow a warm PostgreSQL connection from the pool, commit on success, and return it safely."""
    pool = _get_pool()
    conn = pool.getconn()
    # Discard stale or closed SSL connections transparently
    if conn.closed:
        pool.putconn(conn, close=True)
        conn = pool.getconn()
    try:
        yield conn
        if not conn.closed:
            conn.commit()
    except Exception:
        if not conn.closed:
            conn.rollback()
        raise
    finally:
        if conn.closed:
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
        cur.execute(
            """
            UPDATE whatsflow_businesses
            SET partner_slug = 'qidvent'
            WHERE COALESCE(partner_slug, '') = ''
              AND COALESCE(external_store_id, '') <> ''
            """
        )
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
                'professional',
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
        # Merge legacy un-prefixed numeric phones (e.g. '23480...') with '+23480...'
        cur.execute(
            "UPDATE whatsflow_messages SET customer_phone = '+' || customer_phone WHERE customer_phone ~ '^[0-9]{7,}$'"
        )
        cur.execute(
            "UPDATE whatsflow_orders SET customer_phone = '+' || customer_phone WHERE customer_phone ~ '^[0-9]{7,}$'"
        )
        # Auto-materialize Qidvent partner row if QIDVENT_SYNC_SECRET or Qidvent stores exist,
        # and ensure existing owners + Super Admin test access are linked cleanly.
        qid_secret = os.getenv("QIDVENT_SYNC_SECRET", "").strip()
        qid_base = (
            os.getenv("QIDVENT_API_URL")
            or os.getenv("QIDVENT_PUBLIC_URL")
            or "https://qidvent.com"
        ).strip().rstrip("/")
        qid_wa = os.getenv("WHATSAPP_PUBLIC_NUMBER", "").strip()
        cur.execute("SELECT id, platform_business_id FROM whatsflow_partner_platforms WHERE LOWER(slug) = 'qidvent' LIMIT 1")
        qid_row = cur.fetchone()
        if not qid_row:
            cur.execute("SELECT 1 FROM whatsflow_businesses WHERE LOWER(COALESCE(partner_slug, '')) = 'qidvent' LIMIT 1")
            has_qid_stores = bool(cur.fetchone())
            if qid_secret or has_qid_stores:
                cur.execute(
                    """
                    SELECT id FROM whatsflow_businesses
                    WHERE COALESCE(is_platform_bot, FALSE) = TRUE
                    ORDER BY (LOWER(COALESCE(partner_slug, '')) = 'qidvent') DESC, id ASC
                    LIMIT 1
                    """
                )
                bot_row = cur.fetchone()
                bot_id = int(bot_row[0]) if bot_row else None
                if bot_id:
                    cur.execute(
                        "UPDATE whatsflow_businesses SET partner_slug = COALESCE(NULLIF(partner_slug, ''), 'qidvent') WHERE id = %s",
                        (bot_id,),
                    )
                cur.execute(
                    """
                    INSERT INTO whatsflow_partner_platforms (
                        slug, name, api_base_url, tenants_sync_url, sync_secret,
                        platform_business_id, whatsapp_number, status
                    )
                    VALUES ('qidvent', 'Qidvent', %s, %s, %s, %s, %s, 'active')
                    ON CONFLICT (slug) DO NOTHING
                    RETURNING id
                    """,
                    (
                        qid_base,
                        f"{qid_base}/api/v1/whatsflow-widget/internal-tenants",
                        qid_secret or f"wf_part_{secrets.token_urlsafe(24)}",
                        bot_id,
                        qid_wa,
                    ),
                )
        # Set Qidvent primary owner_user_id to Jimoh Abdulquadri if currently unassigned
        cur.execute(
            """
            UPDATE whatsflow_partner_platforms p
            SET owner_user_id = u.id
            FROM whatsflow_users u
            WHERE LOWER(p.slug) = 'qidvent'
              AND p.owner_user_id IS NULL
              AND LOWER(u.email) = 'jimohabdulquadri1960@gmail.com'
            """
        )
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
        # Migrate legacy Qidvent knowledge chunks (if stored on non-platform 'Qidvent' slot) onto Qidvent Platform AI bot
        cur.execute(
            """
            SELECT p.platform_business_id
            FROM whatsflow_partner_platforms p
            WHERE LOWER(p.slug) = 'qidvent' AND p.platform_business_id IS NOT NULL
            LIMIT 1
            """
        )
        qid_plat_row = cur.fetchone()
        if qid_plat_row and qid_plat_row[0]:
            qid_plat_id = int(qid_plat_row[0])
            cur.execute("SELECT 1 FROM whatsflow_catalog_chunks WHERE business_id = %s LIMIT 1", (qid_plat_id,))
            if not cur.fetchone():
                cur.execute(
                    """
                    SELECT b.id
                    FROM whatsflow_businesses b
                    WHERE COALESCE(b.is_platform_bot, FALSE) = FALSE
                      AND COALESCE(b.external_store_id, '') = ''
                      AND LOWER(TRIM(b.name)) = 'qidvent'
                      AND EXISTS (SELECT 1 FROM whatsflow_catalog_chunks c WHERE c.business_id = b.id)
                    ORDER BY b.id ASC
                    LIMIT 1
                    """
                )
                legacy_biz = cur.fetchone()
                if legacy_biz and legacy_biz[0] and int(legacy_biz[0]) != qid_plat_id:
                    cur.execute(
                        """
                        INSERT INTO whatsflow_catalog_chunks (business_id, filename, chunk_index, content, embedding, source_url)
                        SELECT %s, filename, chunk_index, content, embedding, source_url
                        FROM whatsflow_catalog_chunks
                        WHERE business_id = %s
                        """,
                        (qid_plat_id, int(legacy_biz[0])),
                    )


def ensure_schema_updates() -> None:
    """Run idempotent schema migration once per server process."""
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
                _run_schema_ddl(conn)
            finally:
                conn.autocommit = prev_autocommit
        _schema_updated = True
