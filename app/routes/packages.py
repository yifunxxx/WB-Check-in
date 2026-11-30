from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Request


def create_packages_router(auth_dep: Any) -> APIRouter:
    router = APIRouter(prefix="/api/packages", tags=["packages"], dependencies=[Depends(auth_dep)])

    @router.get("")
    async def get_packages(request: Request) -> Dict[str, Any]:
        st = request.app.state.ctx
        cfg = st.storage.get_config()
        warn_days = cfg.task_options.expiry_warn_days
        accounts = st.storage.list_accounts()

        rows: List[Dict[str, Any]] = []
        total_monthly = 0.0
        total_gift = 0.0
        total_expiring = 0.0
        for a in accounts:
            total_monthly += a.monthly_remain or 0.0
            total_gift += a.gift_remain or 0.0
            total_expiring += a.expiring_soon or 0.0
            rows.append(
                {
                    "account_id": a.id,
                    "account_name": a.name,
                    "region": a.region,
                    "credits_remain": a.credits_remain,
                    "monthly_remain": a.monthly_remain,
                    "gift_remain": a.gift_remain,
                    "expiring_soon": a.expiring_soon,
                    "next_expire_at": a.next_expire_at,
                    "next_expire_days": a.next_expire_days,
                    "last_credits_at": a.last_credits_at,
                    "packages": [p.model_dump() for p in a.packages],
                }
            )

        return {
            "warn_days": warn_days,
            "summary": {
                "monthly_remain": round(total_monthly, 1),
                "gift_remain": round(total_gift, 1),
                "expiring_soon": round(total_expiring, 1),
            },
            "accounts": rows,
        }

    @router.get("/history")
    async def get_history(request: Request, account_id: Optional[str] = None, limit: int = 120) -> Dict[str, Any]:
        st = request.app.state.ctx
        pts = st.storage.list_credit_history(account_id=account_id, limit=min(500, max(1, limit)))
        return {"history": [p.model_dump() for p in pts]}

    return router
