from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Request


def create_logs_router(auth_dep: Any) -> APIRouter:
    router = APIRouter(prefix="/api/logs", tags=["logs"], dependencies=[Depends(auth_dep)])

    @router.get("")
    async def get_logs(
        request: Request,
        channel: Optional[str] = None,
        search: Optional[str] = None,
        since_id: int = 0,
        limit: int = 400,
    ) -> Dict[str, Any]:
        st = request.app.state.ctx
        entries = st.logs.query(channel=channel, search=search, since_id=since_id, limit=min(1000, max(1, limit)))
        return {"logs": [e.model_dump() for e in entries]}

    @router.delete("")
    async def clear_logs(request: Request) -> Dict[str, Any]:
        st = request.app.state.ctx
        st.logs.clear()
        st.logs.append("日志缓冲已清空", channel="sys", level="info")
        return {"ok": True}

    return router
