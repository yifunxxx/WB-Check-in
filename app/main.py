from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, Dict, Optional

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import APP_VERSION
from app.auth import verify_panel_auth
from app.credits_service import CreditsService
from app.logbuf import LogBuffer
from app.login_service import LoginService
from app.routes.accounts import create_accounts_router
from app.routes.config import create_config_router
from app.routes.logs import create_logs_router
from app.routes.packages import create_packages_router
from app.routes.tasks import create_tasks_router
from app.runner import TaskRunner
from app.scheduler import ScheduleManager
from app.storage import Storage


WEB_DIR = Path(__file__).resolve().parent.parent / "web"


@dataclass
class AppContext:
    storage: Storage
    logs: LogBuffer
    login: LoginService
    credits: CreditsService
    runner: TaskRunner
    scheduler: ScheduleManager


def create_app(data_dir: Optional[str] = None, start_scheduler: bool = True) -> FastAPI:
    storage = Storage(data_dir=data_dir)
    logs = LogBuffer(storage.logs_dir)
    login = LoginService(storage, logs)
    credits = CreditsService(storage, logs)
    runner = TaskRunner(storage, logs, credits)
    scheduler = ScheduleManager(storage, logs, runner, credits)
    ctx = AppContext(
        storage=storage,
        logs=logs,
        login=login,
        credits=credits,
        runner=runner,
        scheduler=scheduler,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        logs.append(f"WB-Check-in v{APP_VERSION} 启动完成，数据目录：{storage.data_dir}", channel="sys", level="ok")
        if start_scheduler:
            scheduler.start()
        try:
            yield
        finally:
            if start_scheduler:
                scheduler.shutdown()

    app = FastAPI(title="WB-Check-in", version=APP_VERSION, lifespan=lifespan)
    app.state.ctx = ctx

    @app.middleware("http")
    async def no_cache_frontend(request: Request, call_next: Any) -> Any:
        response = await call_next(request)
        if request.url.path in ("/", "/panel", "/panel/") or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    async def auth_dep(request: Request) -> None:
        verify_panel_auth(request, ctx.storage)

    @app.get("/healthz")
    async def healthz() -> Dict[str, Any]:
        return {"status": "ok", "service": "wb-check-in", "version": APP_VERSION}

    @app.get("/api/auth/status")
    async def auth_status(request: Request) -> Dict[str, Any]:
        required = bool(ctx.storage.effective_password())
        authed = True
        if required:
            try:
                verify_panel_auth(request, ctx.storage)
            except Exception:
                authed = False
        return {"auth_required": required, "authenticated": authed, "version": APP_VERSION}

    app.include_router(create_accounts_router(auth_dep))
    app.include_router(create_tasks_router(auth_dep))
    app.include_router(create_packages_router(auth_dep))
    app.include_router(create_config_router(auth_dep))
    app.include_router(create_logs_router(auth_dep))

    if WEB_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    @app.get("/panel", include_in_schema=False)
    @app.get("/panel/", include_in_schema=False)
    async def serve_index() -> Any:
        index_path = WEB_DIR / "index.html"
        if index_path.exists():
            return FileResponse(str(index_path))
        return JSONResponse({"service": "wb-check-in", "message": "web/index.html not found"}, status_code=404)

    return app


app = create_app()
