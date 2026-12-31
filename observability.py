import json
import os
from db import ensure_schema_updates, get_conn

_ORIG_GET_CONN = get_conn

# Approximate reference rates per 1M tokens (USD) for internal capacity estimation
_MODEL_RATES_USD_PER_1M: tuple[tuple[str, tuple[float, float]], ...] = (
    ("flash-lite", (0.10, 0.40)),
    ("flash", (0.30, 2.50)),
    ("pro", (1.25, 10.00)),
)


def _safe_int(val) -> int:
    try:
        if isinstance(val, bool) or val is None:
            return 0
        if isinstance(val, (int, float)):
            return max(0, int(val))
        return max(0, int(str(val).strip()))
    except Exception:
        return 0


def estimate_gemini_cost_usd(model_name: str, prompt_tokens: int, completion_tokens: int) -> float:
    """Estimate approximate USD API cost from token counts for admin telemetry."""
    low = (model_name or "").lower()
    in_rate, out_rate = 0.15, 0.60
    for needle, rates in _MODEL_RATES_USD_PER_1M:
        if needle in low:
            in_rate, out_rate = rates
            break
    usd = (max(0, prompt_tokens) * in_rate + max(0, completion_tokens) * out_rate) / 1_000_000.0
    return round(usd, 6)


def extract_gemini_telemetry(response: object) -> dict:
    """Safely extract token usage and invoked AFC tool names from any Gemini SDK response."""
    prompt_toks = 0
    completion_toks = 0
    total_toks = 0
    tools_used: list[str] = []

    if response is None:
        return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "tool_calls": []}

    usage = getattr(response, "usage_metadata", None)
    if usage is not None:
        prompt_toks = _safe_int(getattr(usage, "prompt_token_count", 0))
        completion_toks = _safe_int(getattr(usage, "candidates_token_count", 0))
        total_toks = _safe_int(getattr(usage, "total_token_count", 0)) or (prompt_toks + completion_toks)

    afc_hist = getattr(response, "automatic_function_calling_history", None)
    if isinstance(afc_hist, (list, tuple)):
        seen: set[str] = set()
        for entry in afc_hist:
            for part in getattr(entry, "parts", None) or []:
                fc = getattr(part, "function_call", None)
                fname = str(getattr(fc, "name", "") or "").strip() if fc is not None else ""
                if fname and fname not in seen:
                    seen.add(fname)
                    tools_used.append(fname[:80])

    return {
        "prompt_tokens": prompt_toks,
        "completion_tokens": completion_toks,
        "total_tokens": total_toks,
        "tool_calls": tools_used[:20],
    }


def record_ai_trace(
    *,
    business_id: int | None = None,
    partner_slug: str = "",
    channel: str = "widget",
    mode: str = "public",
    actor_tier: str = "customer",
    model_name: str = "",
    latency_ms: int = 0,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    total_tokens: int = 0,
    tool_calls: list[str] | None = None,
    status: str = "ok",
    error_text: str = "",
) -> bool:
    """Persist one non-blocking AI inference trace row (fails silently if telemetry storage hiccups)."""
    if os.getenv("PYTEST_CURRENT_TEST") and get_conn is _ORIG_GET_CONN:
        return False
    try:
        ensure_schema_updates()
        clean_tools = [str(t)[:80] for t in (tool_calls or []) if str(t).strip()][:20]
        clean_status = "error" if (status or "").lower() == "error" else "ok"
        p_tok = max(0, int(prompt_tokens or 0))
        c_tok = max(0, int(completion_tokens or 0))
        t_tok = max(0, int(total_tokens or 0)) or (p_tok + c_tok)
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO whatsflow_ai_traces (
                    business_id, partner_slug, channel, mode, actor_tier,
                    model_name, latency_ms, prompt_tokens, completion_tokens,
                    total_tokens, tool_calls_json, status, error_text
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
                """,
                (
                    int(business_id) if business_id else None,
                    str(partner_slug or "").strip()[:80],
                    str(channel or "widget").strip()[:40],
                    str(mode or "public").strip()[:40],
                    str(actor_tier or "customer").strip()[:40],
                    str(model_name or "").strip()[:80],
                    max(0, int(latency_ms or 0)),
                    p_tok,
                    c_tok,
                    t_tok,
                    json.dumps(clean_tools),
                    clean_status,
                    str(error_text or "").strip()[:400],
                ),
            )
        return True
    except Exception:
        return False


def fetch_ai_observability_summary(
    *,
    days: int = 7,
    business_id: int | None = None,
    limit: int = 35,
) -> dict:
    """Aggregate AI latency, token consumption, error rates, and recent traces for Super Admin."""
    ensure_schema_updates()
    safe_days = max(1, min(90, int(days or 7)))
    safe_limit = max(5, min(100, int(limit or 35)))
    biz_filter_sql = "AND t.business_id = %s" if business_id else ""
    params_base: list = [f"{safe_days} days"]
    if business_id:
        params_base.append(int(business_id))

    summary = {
        "total_requests": 0,
        "error_count": 0,
        "error_rate_pct": 0.0,
        "avg_latency_ms": 0,
        "p95_latency_ms": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "estimated_cost_usd": 0.0,
    }
    by_channel: list[dict] = []
    by_business: list[dict] = []
    recent_traces: list[dict] = []

    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT
                COUNT(*)::INT,
                COALESCE(SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END), 0)::INT,
                COALESCE(ROUND(AVG(latency_ms)), 0)::INT,
                COALESCE(ROUND(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY latency_ms)), 0)::INT,
                COALESCE(SUM(prompt_tokens), 0)::BIGINT,
                COALESCE(SUM(completion_tokens), 0)::BIGINT,
                COALESCE(SUM(total_tokens), 0)::BIGINT
            FROM whatsflow_ai_traces t
            WHERE t.created_at >= NOW() - (%s)::INTERVAL
            {biz_filter_sql}
            """,
            tuple(params_base),
        )
        s_row = cur.fetchone()
        if s_row:
            tot_req = int(s_row[0] or 0)
            err_cnt = int(s_row[1] or 0)
            p_tok = int(s_row[4] or 0)
            c_tok = int(s_row[5] or 0)
            summary = {
                "total_requests": tot_req,
                "error_count": err_cnt,
                "error_rate_pct": round((err_cnt * 100.0 / tot_req), 2) if tot_req > 0 else 0.0,
                "avg_latency_ms": int(s_row[2] or 0),
                "p95_latency_ms": int(s_row[3] or 0),
                "prompt_tokens": p_tok,
                "completion_tokens": c_tok,
                "total_tokens": int(s_row[6] or 0),
                "estimated_cost_usd": estimate_gemini_cost_usd("flash-lite", p_tok, c_tok),
            }

        cur.execute(
            f"""
            SELECT
                t.channel,
                COUNT(*)::INT,
                COALESCE(SUM(CASE WHEN t.status = 'error' THEN 1 ELSE 0 END), 0)::INT,
                COALESCE(ROUND(AVG(t.latency_ms)), 0)::INT,
                COALESCE(SUM(t.total_tokens), 0)::BIGINT
            FROM whatsflow_ai_traces t
            WHERE t.created_at >= NOW() - (%s)::INTERVAL
            {biz_filter_sql}
            GROUP BY t.channel
            ORDER BY COUNT(*) DESC
            """,
            tuple(params_base),
        )
        for cr in cur.fetchall() or []:
            by_channel.append(
                {
                    "channel": cr[0],
                    "requests": int(cr[1] or 0),
                    "errors": int(cr[2] or 0),
                    "avg_latency_ms": int(cr[3] or 0),
                    "total_tokens": int(cr[4] or 0),
                }
            )

        cur.execute(
            f"""
            SELECT
                COALESCE(t.business_id, 0)::INT,
                COALESCE(NULLIF(MAX(b.name), ''), CASE WHEN NULLIF(MAX(t.partner_slug), '') IS NOT NULL THEN INITCAP(MAX(t.partner_slug)) ELSE 'Global / Platform' END),
                COUNT(*)::INT,
                COALESCE(SUM(CASE WHEN t.status = 'error' THEN 1 ELSE 0 END), 0)::INT,
                COALESCE(ROUND(AVG(t.latency_ms)), 0)::INT,
                COALESCE(SUM(t.prompt_tokens), 0)::BIGINT,
                COALESCE(SUM(t.completion_tokens), 0)::BIGINT,
                COALESCE(SUM(t.total_tokens), 0)::BIGINT
            FROM whatsflow_ai_traces t
            LEFT JOIN whatsflow_businesses b ON b.id = t.business_id
            WHERE t.created_at >= NOW() - (%s)::INTERVAL
            {biz_filter_sql}
            GROUP BY COALESCE(t.business_id, 0)
            ORDER BY SUM(t.total_tokens) DESC, COUNT(*) DESC
            LIMIT 20
            """,
            tuple(params_base),
        )
        total_est_cost = 0.0
        for br in cur.fetchall() or []:
            bp, bc = int(br[5] or 0), int(br[6] or 0)
            est_c = estimate_gemini_cost_usd("flash", bp, bc)
            total_est_cost += est_c
            by_business.append(
                {
                    "business_id": int(br[0] or 0) or None,
                    "workspace_name": br[1] or "Global / Platform",
                    "requests": int(br[2] or 0),
                    "errors": int(br[3] or 0),
                    "avg_latency_ms": int(br[4] or 0),
                    "total_tokens": int(br[7] or 0),
                    "estimated_cost_usd": est_c,
                }
            )
        if by_business:
            summary["estimated_cost_usd"] = round(total_est_cost, 6)

        cur.execute(
            f"""
            SELECT
                t.id,
                t.business_id,
                COALESCE(NULLIF(b.name, ''), NULLIF(t.partner_slug, ''), 'Platform'),
                t.channel,
                t.mode,
                t.actor_tier,
                t.model_name,
                t.latency_ms,
                t.total_tokens,
                t.tool_calls_json,
                t.status,
                t.error_text,
                t.created_at
            FROM whatsflow_ai_traces t
            LEFT JOIN whatsflow_businesses b ON b.id = t.business_id
            WHERE t.created_at >= NOW() - (%s)::INTERVAL
            {biz_filter_sql}
            ORDER BY t.created_at DESC, t.id DESC
            LIMIT %s
            """,
            (*params_base, safe_limit),
        )
        for tr in cur.fetchall() or []:
            tools_val = tr[9] if isinstance(tr[9], list) else []
            recent_traces.append(
                {
                    "id": int(tr[0]),
                    "business_id": int(tr[1]) if tr[1] is not None else None,
                    "workspace_name": tr[2] or "Platform",
                    "channel": tr[3],
                    "mode": tr[4],
                    "actor_tier": tr[5],
                    "model_name": tr[6],
                    "latency_ms": int(tr[7] or 0),
                    "total_tokens": int(tr[8] or 0),
                    "tool_calls": tools_val,
                    "status": tr[10],
                    "error_text": tr[11] or "",
                    "created_at": tr[12].isoformat() if hasattr(tr[12], "isoformat") else str(tr[12] or ""),
                }
            )

    return {
        "ok": True,
        "days": safe_days,
        "summary": summary,
        "by_channel": by_channel,
        "by_business": by_business,
        "recent_traces": recent_traces,
    }


def prune_ai_traces(older_than_days: int = 30) -> int:
    """Delete historical AI trace rows older than older_than_days."""
    ensure_schema_updates()
    safe_days = max(1, min(365, int(older_than_days or 30)))
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "DELETE FROM whatsflow_ai_traces WHERE created_at < NOW() - (%s)::INTERVAL RETURNING id",
            (f"{safe_days} days",),
        )
        rows = cur.fetchall() or []
    return len(rows)
