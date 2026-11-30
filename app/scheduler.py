from __future__ import annotations

import asyncio
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from app.credits_service import CreditsService
from app.logbuf import LogBuffer
from app.models import AppConfig
from app.runner import TaskRunner
from app.storage import Storage


class ScheduleManager:
    """Manages hot-reloadable Cron schedules for CN daily, CN night owl, INTL daily, and credits refresh."""

    JOB_META = {
        "cn_daily": "国内版日常全流程",
        "cn_night": "国内版夜猫子窗口",
        "intl_daily": "国际版每日活跃",
        "credits_refresh": "积分快照定时刷新",
    }

    def __init__(self, storage: Storage, logs: LogBuffer, runner: TaskRunner, credits: CreditsService) -> None:
        self.storage = storage
        self.logs = logs
        self.runner = runner
        self.credits = credits
        self.scheduler = AsyncIOScheduler()
        self._started = False

    def start(self) -> None:
        if not self._started:
            self.scheduler.start()
            self._started = True
        self.reload(self.storage.get_config())

    def shutdown(self) -> None:
        if self._started:
            self.scheduler.shutdown(wait=False)
            self._started = False

    def _get_tz(self, tz_name: str) -> Any:
        try:
            return ZoneInfo(tz_name or "Asia/Shanghai")
        except Exception:
            return ZoneInfo("Asia/Shanghai")

    def reload(self, cfg: AppConfig) -> List[str]:
        """Reload all 4 cron jobs from config. Returns list of cron parse warnings if any."""
        warnings: List[str] = []
        if not self._started:
            return warnings

        for job_id in list(self.JOB_META.keys()):
            if self.scheduler.get_job(job_id):
                self.scheduler.remove_job(job_id)

        tz = self._get_tz(cfg.timezone)
        sched = cfg.schedules

        job_specs = [
            ("cn_daily", sched.cn_daily, self._run_cn_daily),
            ("cn_night", sched.cn_night, self._run_cn_night),
            ("intl_daily", sched.intl_daily, self._run_intl_daily),
            ("credits_refresh", sched.credits_refresh, self._run_credits_refresh),
        ]

        for job_id, item, func in job_specs:
            if not item.enabled or not item.cron.strip():
                continue
            try:
                trigger = CronTrigger.from_crontab(item.cron.strip(), timezone=tz)
                self.scheduler.add_job(func, trigger=trigger, id=job_id, replace_existing=True, coalesce=True, max_instances=1)
            except Exception as e:
                msg = f"排程 {self.JOB_META[job_id]} Cron 表达式无效 ({item.cron}): {e}"
                warnings.append(msg)
                self.logs.append(msg, channel="sys", level="warn")

        self.logs.append("定时排程已重载", channel="sys", level="info")
        return warnings

    def status(self) -> Dict[str, Dict[str, Any]]:
        cfg = self.storage.get_config()
        sched = cfg.schedules
        result: Dict[str, Dict[str, Any]] = {}
        for job_id, label in self.JOB_META.items():
            item = getattr(sched, job_id)
            job = self.scheduler.get_job(job_id) if self._started else None
            next_run = job.next_run_time.isoformat(timespec="seconds") if (job and job.next_run_time) else ""
            result[job_id] = {
                "id": job_id,
                "label": label,
                "enabled": item.enabled,
                "cron": item.cron,
                "next_run": next_run,
            }
        return result

    async def _run_cn_daily(self) -> None:
        self.logs.append("⏰ 触发定时任务：国内版日常全流程", channel="checkin", level="info")
        await self.runner.start_batch_queue(region="cn", channel="checkin")

    async def _run_cn_night(self) -> None:
        self.logs.append("🌙 触发定时任务：国内版夜猫子窗口", channel="checkin", level="info")
        await self.runner.start_batch_queue(region="cn", channel="checkin")

    async def _run_intl_daily(self) -> None:
        self.logs.append("🌍 触发定时任务：国际版每日活跃", channel="checkin", level="info")
        await self.runner.start_batch_queue(region="intl", channel="checkin")

    async def _run_credits_refresh(self) -> None:
        self.logs.append("💰 触发定时任务：积分快照刷新", channel="sys", level="info")
        accounts = [a for a in self.storage.list_accounts() if a.enabled]
        for acc in accounts:
            await asyncio.to_thread(self.credits.query_account_credits, acc.id, "schedule")
