from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


RegionType = Literal["cn", "intl"]
AccountStatus = Literal["ok", "error", "restricted", "channel_blocked", "unknown"]
NotifyMode = Literal["always", "fail", "0"]


class CreditPackageItem(BaseModel):
    type: Literal["monthly", "gift"] = "gift"
    remain: float = 0.0
    total: float = 0.0
    expire_at: str = ""
    days_left: Optional[int] = None


class Account(BaseModel):
    id: str
    region: RegionType = "cn"
    name: str = ""
    remark: str = ""
    phone: str = ""
    uid: str = ""
    access_token: str = ""
    refresh_token: str = ""
    enabled: bool = True
    created_at: str = ""
    updated_at: str = ""

    # Runtime snapshots
    status: AccountStatus = "unknown"
    status_detail: str = ""
    credits_remain: Optional[float] = None
    credits_total: Optional[float] = None
    monthly_remain: Optional[float] = None
    gift_remain: Optional[float] = None
    expiring_soon: float = 0.0
    next_expire_at: str = ""
    next_expire_days: Optional[int] = None
    packages: List[CreditPackageItem] = Field(default_factory=list)
    streak_days: Optional[int] = None
    last_checkin_at: str = ""
    last_checkin_ok: Optional[bool] = None
    last_credits_at: str = ""
    last_error: str = ""


class AccountPublic(BaseModel):
    """Account representation sent to frontend (tokens masked)."""

    id: str
    region: RegionType
    name: str
    remark: str
    phone: str
    phone_raw: str = ""
    uid: str
    has_access_token: bool
    has_refresh_token: bool
    token_preview: str
    enabled: bool
    created_at: str
    updated_at: str
    status: AccountStatus
    status_detail: str
    credits_remain: Optional[float] = None
    credits_total: Optional[float] = None
    monthly_remain: Optional[float] = None
    gift_remain: Optional[float] = None
    expiring_soon: float = 0.0
    next_expire_at: str = ""
    next_expire_days: Optional[int] = None
    packages: List[CreditPackageItem] = Field(default_factory=list)
    streak_days: Optional[int] = None
    last_checkin_at: str = ""
    last_checkin_ok: Optional[bool] = None
    last_credits_at: str = ""
    last_error: str = ""
    running: bool = False


class ScheduleItem(BaseModel):
    enabled: bool = True
    cron: str = "0 7,12 * * *"


class SchedulesConfig(BaseModel):
    cn_daily: ScheduleItem = Field(default_factory=lambda: ScheduleItem(enabled=True, cron="0 7,12 * * *"))
    cn_night: ScheduleItem = Field(default_factory=lambda: ScheduleItem(enabled=True, cron="30 23 * * *"))
    intl_daily: ScheduleItem = Field(default_factory=lambda: ScheduleItem(enabled=True, cron="10 8 * * *"))
    credits_refresh: ScheduleItem = Field(default_factory=lambda: ScheduleItem(enabled=True, cron="0 */6 * * *"))


class TaskOptionsConfig(BaseModel):
    tasks_whitelist: str = ""
    tasks_blacklist: str = ""
    gap: float = 1.5
    mp_gap: float = 45.0
    makeup_max: int = 1
    no_desktop: bool = False
    activity_chat_fallback: bool = True
    intl_no_keepalive: bool = False
    intl_report_only: bool = False
    intl_models: str = ""
    expiry_warn_days: int = 7


class NotifyConfig(BaseModel):
    mode: NotifyMode = "always"
    pushplus_token: str = ""
    bark_url: str = ""
    wxpusher_app_token: str = ""
    wxpusher_uid: str = ""
    serverchan_sendkey: str = ""
    wecom_webhook: str = ""
    dingtalk_webhook: str = ""
    dingtalk_secret: str = ""


class AppConfig(BaseModel):
    panel_password: str = ""
    timezone: str = "Asia/Shanghai"
    schedules: SchedulesConfig = Field(default_factory=SchedulesConfig)
    task_options: TaskOptionsConfig = Field(default_factory=TaskOptionsConfig)
    notify: NotifyConfig = Field(default_factory=NotifyConfig)


class CreditHistoryPoint(BaseModel):
    ts: str
    account_id: str
    account_name: str
    region: RegionType
    remain: float
    delta: float = 0.0
    source: str = "query"


class LogEntry(BaseModel):
    id: int
    ts: str
    channel: Literal["checkin", "task", "notify", "sys"] = "sys"
    level: Literal["info", "warn", "error", "ok"] = "info"
    account_id: str = ""
    message: str


class TaskItemState(BaseModel):
    code: str
    name: str
    category: str = "growth"  # growth / mp_chain / game / intl
    progress: str = ""
    status: Literal["todo", "done", "claimed", "running", "error", "skipped", "readonly"] = "todo"
    message: str = ""


class AccountTaskScan(BaseModel):
    account_id: str
    account_name: str
    region: RegionType
    scanned_at: str = ""
    error: str = ""
    tasks: List[TaskItemState] = Field(default_factory=list)
    pending_count: int = 0
    done_count: int = 0


class ImportAccountsRequest(BaseModel):
    text: str
    default_region: RegionType = "cn"


class AccountUpdateRequest(BaseModel):
    remark: Optional[str] = None
    enabled: Optional[bool] = None
    access_token: Optional[str] = None
    refresh_token: Optional[str] = None


class CnSendSmsRequest(BaseModel):
    phone: str


class CnSmsLoginRequest(BaseModel):
    phone: str
    sms_code: str
    remark: str = ""


class IntlLoginStartRequest(BaseModel):
    remark: str = ""


class RunTasksRequest(BaseModel):
    account_ids: Optional[List[str]] = None
    tasks: str = ""
    skip_tasks: str = ""
    concurrency: int = 1
    sign_retry_only: bool = False
    region: Optional[RegionType] = None
