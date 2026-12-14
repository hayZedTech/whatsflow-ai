import os
from contextlib import contextmanager
from dotenv import load_dotenv
from psycopg2.pool import ThreadedConnectionPool

load_dotenv()

DB_URL = os.environ["DATABASE_URL"]

_pool: ThreadedConnectionPool | None = None


def _get_pool() -> ThreadedConnectionPool:
    global _pool
    if _pool is None:
        _pool = ThreadedConnectionPool(
            minconn=1,
            maxconn=10,
            dsn=DB_URL,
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


def ensure_schema_updates() -> None:
    """Run idempotent schema migration once per server process."""
    global _schema_updated
    if _schema_updated:
        return
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS assistant_name TEXT")
        cur.execute("ALTER TABLE whatsflow_businesses ADD COLUMN IF NOT EXISTS business_summary TEXT")
    _schema_updated = True
