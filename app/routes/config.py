from __future__ import annotations

import asyncio
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Request

from app.models import AppConfig


def create_config_router(auth_dep: Any) -> APIRouter:
    router = APIRouter(prefix="/api/config", tags=["config"], dependencies=[Depends(auth_dep)])

    @router.get("")
    async def get_config(request: Request) -> Dict[str, Any]:
        st = request.app.state.ctx
        cfg = st.storage.get_config()
        return {
            "config": cfg.model_dump(),
            "schedules_status": st.scheduler.status(),
        }

    @router.put("")
    async def save_config(cfg: AppConfig, request: Request) -> Dict[str, Any]:
        st = request.app.state.ctx
        # Sanitize numeric bounds
        cfg.task_options.gap = max(1.0, float(cfg.task_options.gap))
        cfg.task_options.mp_gap = max(5.0, float(cfg.task_options.mp_gap))
        cfg.task_options.makeup_max = max(1, min(10, int(cfg.task_options.makeup_max)))
        cfg.task_options.expiry_warn_days = max(1, min(90, int(cfg.task_options.expiry_warn_days)))

        saved = st.storage.save_config(cfg)
        warnings = st.scheduler.reload(saved)
        st.logs.append("系统配置已保存并热生效", channel="sys", level="ok")
        return {
            "ok": True,
            "config": saved.model_dump(),
            "warnings": warnings,
            "schedules_status": st.scheduler.status(),
        }

    @router.post("/test-notify")
    async def test_notify(request: Request) -> Dict[str, Any]:
        st = request.app.state.ctx
        ok, msg = await asyncio.to_thread(st.runner.send_test_notification)
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        return {"ok": True, "message": msg}

    return router
