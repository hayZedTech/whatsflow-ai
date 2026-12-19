import os
import re
import threading
from contextlib import contextmanager
from dotenv import load_dotenv
from psycopg2.pool import ThreadedConnectionPool

load_dotenv()

DB_URL = os.environ["DATABASE_URL"]

DEFAULT_ROLE_PERMISSIONS: dict[str, list[str]] = {
    "owner": ["view_stock_counts", "view_daily_sales", "view_inbox_stats", "view_customers", "view_deliveries", "share_owner_name"],
    "developer": ["view_stock_counts", "view_daily_sales", "view_inbox_stats", "view_customers", "view_deliveries", "share_owner_name"],
    "manager": ["view_stock_counts", "view_daily_sales", "view_inbox_stats", "view_customers", "view_deliveries", "share_owner_name"],
    "inventory_manager": ["view_stock_counts", "view_deliveries"],
    "cashier": ["view_stock_counts", "view_deliveries"],
    "customer": ["table:products", "table:branches", "table:services", "table:catalog"],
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
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE (business_id, phone)
            )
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
            ON CONFLICT (business_id, phone) DO NOTHING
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
        # Merge legacy un-prefixed numeric phones (e.g. '23480...') with '+23480...'
        cur.execute(
            "UPDATE whatsflow_messages SET customer_phone = '+' || customer_phone WHERE customer_phone ~ '^[0-9]{7,}$'"
        )
        cur.execute(
            "UPDATE whatsflow_orders SET customer_phone = '+' || customer_phone WHERE customer_phone ~ '^[0-9]{7,}$'"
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
