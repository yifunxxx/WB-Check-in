from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request

from app import APP_VERSION
from app.models import (
    AccountUpdateRequest,
    CnSendSmsRequest,
    CnSmsLoginRequest,
    ImportAccountsRequest,
    IntlLoginStartRequest,
    RegionType,
)


def create_accounts_router(auth_dep: Any) -> APIRouter:
    router = APIRouter(prefix="/api", tags=["accounts"], dependencies=[Depends(auth_dep)])

    @router.get("/overview")
    async def get_overview(request: Request) -> Dict[str, Any]:
        st = request.app.state.ctx
        accounts = st.storage.list_accounts()
        cfg = st.storage.get_config()
        warn_days = cfg.task_options.expiry_warn_days

        pub_list = [st.storage.to_public(a, running=st.runner.is_running(a.id)) for a in accounts]
        cn_count = sum(1 for a in accounts if a.region == "cn")
        intl_count = sum(1 for a in accounts if a.region == "intl")
        ok_count = sum(1 for a in accounts if a.status == "ok")
        err_count = sum(1 for a in accounts if a.status in ("error", "restricted", "channel_blocked"))
        credits_remain = round(sum((a.credits_remain or 0.0) for a in accounts), 1)
        expiring_total = round(sum((a.expiring_soon or 0.0) for a in accounts), 1)

        expiring_alerts: List[Dict[str, Any]] = []
        for a in accounts:
            if a.expiring_soon and a.expiring_soon > 0:
                expiring_alerts.append(
                    {
                        "account_id": a.id,
                        "account_name": a.name,
                        "region": a.region,
                        "expiring_soon": round(a.expiring_soon, 1),
                        "next_expire_at": a.next_expire_at,
                        "next_expire_days": a.next_expire_days,
                        "monthly_remain": a.monthly_remain,
                        "gift_remain": a.gift_remain,
                    }
                )
        expiring_alerts.sort(key=lambda x: (x["next_expire_days"] if x["next_expire_days"] is not None else 999))

        return {
            "version": APP_VERSION,
            "stats": {
                "total": len(accounts),
                "cn": cn_count,
                "intl": intl_count,
                "ok": ok_count,
                "error": err_count,
                "credits_remain": credits_remain,
                "expiring_soon": expiring_total,
                "warn_days": warn_days,
            },
            "expiring_alerts": expiring_alerts,
            "accounts": [p.model_dump() for p in pub_list],
            "schedules": st.scheduler.status(),
            "queue_running": bool(st.runner.get_queue_state().get("running")),
        }

    @router.post("/accounts/import")
    async def import_accounts(req: ImportAccountsRequest, request: Request) -> Dict[str, Any]:
        st = request.app.state.ctx
        res = st.storage.import_text(req.text, default_region=req.default_region)
        st.logs.append(
            f"批量导入完成：新增 {res['added']} 个，更新 {res['updated']} 个，失败 {len(res['errors'])} 条",
            channel="sys",
            level="ok" if not res["errors"] else "warn",
        )
        return res

    @router.patch("/accounts/{account_id}")
    async def update_account(account_id: str, req: AccountUpdateRequest, request: Request) -> Dict[str, Any]:
        st = request.app.state.ctx
        updated = st.storage.update_account(
            account_id,
            remark=req.remark,
            enabled=req.enabled,
            access_token=req.access_token,
            refresh_token=req.refresh_token,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="账号不存在")
        return {"ok": True, "account": st.storage.to_public(updated, running=st.runner.is_running(updated.id)).model_dump()}

    @router.delete("/accounts/{account_id}")
    async def delete_account(account_id: str, request: Request) -> Dict[str, Any]:
        st = request.app.state.ctx
        if st.runner.is_running(account_id):
            raise HTTPException(status_code=409, detail="该账号正在执行任务，无法删除")
        if not st.storage.delete_account(account_id):
            raise HTTPException(status_code=404, detail="账号不存在")
        st.logs.append(f"已删除账号 {account_id}", channel="sys", level="warn")
        return {"ok": True}

    @router.post("/accounts/{account_id}/checkin")
    async def checkin_one(account_id: str, request: Request, bg: BackgroundTasks) -> Dict[str, Any]:
        st = request.app.state.ctx
        acc = st.storage.get_account(account_id)
        if not acc:
            raise HTTPException(status_code=404, detail="账号不存在")
        if st.runner.is_running(account_id):
            raise HTTPException(status_code=409, detail="该账号已有任务正在执行中")
        bg.add_task(st.runner.run_account, account_id, channel="checkin")
        return {"ok": True, "message": f"已开始为 {acc.name} 执行签到与任务"}

    @router.post("/accounts/{account_id}/credits")
    async def query_credits_one(account_id: str, request: Request) -> Dict[str, Any]:
        st = request.app.state.ctx
        ok, msg, acc = await asyncio.to_thread(st.credits.query_account_credits, account_id, "query")
        if not ok and not acc:
            raise HTTPException(status_code=404, detail=msg)
        return {
            "ok": ok,
            "message": msg,
            "account": st.storage.to_public(acc, running=st.runner.is_running(acc.id)).model_dump() if acc else None,
        }

    @router.post("/accounts/{account_id}/refresh")
    async def refresh_token_one(account_id: str, request: Request) -> Dict[str, Any]:
        st = request.app.state.ctx
        ok, msg = await asyncio.to_thread(st.credits.refresh_account_token, account_id)
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        return {"ok": True, "message": msg}

    @router.post("/accounts/checkin-all")
    async def checkin_all(request: Request, region: Optional[RegionType] = None) -> Dict[str, Any]:
        st = request.app.state.ctx
        ok, msg = await st.runner.start_batch_queue(region=region, channel="checkin")
        if not ok:
            raise HTTPException(status_code=409, detail=msg)
        return {"ok": True, "message": msg}

    @router.post("/accounts/sign-retry-all")
    async def sign_retry_all(request: Request) -> Dict[str, Any]:
        st = request.app.state.ctx
        ok, msg = await st.runner.start_batch_queue(region="cn", sign_retry_only=True, channel="checkin")
        if not ok:
            raise HTTPException(status_code=409, detail=msg)
        return {"ok": True, "message": msg}

    @router.post("/accounts/credits-all")
    async def credits_all(request: Request, bg: BackgroundTasks) -> Dict[str, Any]:
        st = request.app.state.ctx
        accounts = st.storage.list_accounts()

        async def _run() -> None:
            for a in accounts:
                await asyncio.to_thread(st.credits.query_account_credits, a.id, "query")

        bg.add_task(_run)
        return {"ok": True, "message": f"已触发全部 {len(accounts)} 个账号的积分刷新"}

    @router.post("/accounts/refresh-all")
    async def refresh_all(request: Request, bg: BackgroundTasks) -> Dict[str, Any]:
        st = request.app.state.ctx
        accounts = [a for a in st.storage.list_accounts() if a.refresh_token]

        async def _run() -> None:
            for a in accounts:
                await asyncio.to_thread(st.credits.refresh_account_token, a.id)

        bg.add_task(_run)
        return {"ok": True, "message": f"已触发 {len(accounts)} 个账号的 Token 续期"}

    # ---- Online Login (CN OAuth / CN SMS / INTL OAuth) ----
    @router.post("/login/cn/oauth/start")
    async def cn_oauth_start(req: IntlLoginStartRequest, request: Request) -> Dict[str, Any]:
        st = request.app.state.ctx
        try:
            data = await asyncio.to_thread(st.login.cn_oauth_start, req.remark)
            return {"ok": True, **data}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @router.get("/login/cn/oauth/poll")
    async def cn_oauth_poll(state: str, request: Request, bg: BackgroundTasks) -> Dict[str, Any]:
        st = request.app.state.ctx
        res = await asyncio.to_thread(st.login.cn_oauth_poll, state)
        if res.get("status") == "done" and res.get("account_id"):
            bg.add_task(st.credits.query_account_credits, res["account_id"], "login")
        return res

    @router.post("/login/cn/send-sms")
    async def cn_send_sms(req: CnSendSmsRequest, request: Request) -> Dict[str, Any]:
        st = request.app.state.ctx
        ok, msg = await asyncio.to_thread(st.login.cn_send_sms, req.phone)
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        return {"ok": True, "message": msg}

    @router.post("/login/cn/verify")
    async def cn_verify_sms(req: CnSmsLoginRequest, request: Request, bg: BackgroundTasks) -> Dict[str, Any]:
        st = request.app.state.ctx
        ok, msg, acc_id = await asyncio.to_thread(st.login.cn_verify_sms, req.phone, req.sms_code, req.remark)
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        if acc_id:
            bg.add_task(st.credits.query_account_credits, acc_id, "login")
        return {"ok": True, "message": msg, "account_id": acc_id}

    @router.post("/login/intl/start")
    async def intl_start(req: IntlLoginStartRequest, request: Request) -> Dict[str, Any]:
        st = request.app.state.ctx
        try:
            data = await asyncio.to_thread(st.login.intl_start_login, req.remark)
            return {"ok": True, **data}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @router.get("/login/intl/poll")
    async def intl_poll(state: str, request: Request, bg: BackgroundTasks) -> Dict[str, Any]:
        st = request.app.state.ctx
        res = await asyncio.to_thread(st.login.intl_poll_login, state)
        if res.get("status") == "done" and res.get("account_id"):
            bg.add_task(st.credits.query_account_credits, res["account_id"], "login")
        return res

    return router
