from typing import Optional
from fastapi import APIRouter, Depends, Query
import auth
from observability import fetch_ai_observability_summary, prune_ai_traces

router = APIRouter(prefix="/api/v1/admin", tags=["Super Admin"])


@router.get("/ai-observability", dependencies=[Depends(auth.require_super_admin)])
def get_admin_ai_observability(
    days: int = Query(default=7, ge=1, le=90),
    business_id: Optional[int] = Query(default=None),
    limit: int = Query(default=35, ge=5, le=100),
) -> dict:
    """Return Super Admin AI latency, token usage, estimated cost, and error traces."""
    return fetch_ai_observability_summary(days=days, business_id=business_id, limit=limit)


@router.delete("/ai-observability/prune", dependencies=[Depends(auth.require_super_admin)])
def prune_admin_ai_observability(
    older_than_days: int = Query(default=30, ge=1, le=365),
) -> dict:
    """Prune old AI trace records while keeping recent observability metrics intact."""
    deleted_count = prune_ai_traces(older_than_days=older_than_days)
    return {"ok": True, "deleted_count": deleted_count, "older_than_days": older_than_days}
