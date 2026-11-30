from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Request

from app.models import RunTasksRequest
from app.runner import TASK_CATALOG, USAGE_TASK_HINTS


def create_tasks_router(auth_dep: Any) -> APIRouter:
    router = APIRouter(prefix="/api/tasks", tags=["tasks"], dependencies=[Depends(auth_dep)])

    @router.get("/catalog")
    async def get_catalog() -> Dict[str, Any]:
        return {
            "catalog": TASK_CATALOG,
            "usage_hints": sorted(USAGE_TASK_HINTS),
            "presets": [
                {"name": "全量默认（清空黑白名单）", "tasks": "", "skip_tasks": ""},
                {"name": "仅每日型（防积分集中过期 + 点亮热力墙）", "tasks": "checkin,travel,chat_5", "skip_tasks": ""},
                {"name": "跳过大转盘与连登兑换", "tasks": "", "skip_tasks": "lottery,redeem"},
                {"name": "仅互动玩法（不含成长任务）", "tasks": "checkin,travel,lottery,redeem,gift,makeup,badges,blindbox", "skip_tasks": ""},
            ],
        }

    @router.get("/scan")
    async def get_cached_scan(request: Request) -> Dict[str, Any]:
        st = request.app.state.ctx
        scans = st.runner.get_scan_cache()
        return {"scans": [s.model_dump() for s in scans]}

    @router.post("/scan")
    async def scan_all(request: Request) -> Dict[str, Any]:
        st = request.app.state.ctx
        scans = await st.runner.scan_all_accounts()
        return {"scans": [s.model_dump() for s in scans]}

    @router.get("/queue")
    async def get_queue(request: Request) -> Dict[str, Any]:
        st = request.app.state.ctx
        return st.runner.get_queue_state()

    @router.post("/run")
    async def run_queue(req: RunTasksRequest, request: Request) -> Dict[str, Any]:
        st = request.app.state.ctx
        ok, msg = await st.runner.start_batch_queue(
            account_ids=req.account_ids,
            region=req.region,
            tasks=req.tasks,
            skip_tasks=req.skip_tasks,
            concurrency=req.concurrency,
            sign_retry_only=req.sign_retry_only,
            channel="task",
        )
        if not ok:
            raise HTTPException(status_code=409, detail=msg)
        return {"ok": True, "message": msg, "queue": st.runner.get_queue_state()}

    return router
