from __future__ import annotations

import asyncio
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from app.credits_service import CreditsService
from app.logbuf import ChannelType, LevelType, LogBuffer
from app.login_service import _load_script_module
from app.models import Account, AccountTaskScan, AppConfig, RegionType, TaskItemState
from app.storage import Storage, utc_now_iso


SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"

# Known task catalog matching WorkBuddy-Daily v59
TASK_CATALOG: List[Dict[str, str]] = [
    # 互动玩法 / 每日流程别名
    {"code": "checkin", "name": "每日签到", "category": "game", "desc": "每日成长中心签到与连签"},
    {"code": "travel", "name": "派猫猫旅行", "category": "game", "desc": "自动领取旅行奖励并派出新旅行"},
    {"code": "lottery", "name": "每日抽奖", "category": "game", "desc": "自动消耗抽奖次数"},
    {"code": "redeem", "name": "连登兑换", "category": "game", "desc": "兑换已解锁连签档位"},
    {"code": "makeup", "name": "补签卡补签", "category": "game", "desc": "自动使用补签卡补签漏签日"},
    {"code": "gift", "name": "礼包补偿", "category": "game", "desc": "领取官方限时补偿与礼包"},
    {"code": "blindbox", "name": "盲盒互动", "category": "game", "desc": "打开可用盲盒"},
    {"code": "badges", "name": "徽章领取", "category": "game", "desc": "扫描并领取已解锁徽章"},
    {"code": "buddy_info", "name": "Buddy 互动", "category": "game", "desc": "查询与领养 Buddy 状态"},
    {"code": "desktop", "name": "桌面端任务", "category": "growth", "desc": "桌面端对话与指纹事件链"},
    # 成长任务代表项（使用类任务可点亮今日热力墙）
    {"code": "chat_5", "name": "和 AI 聊天 5 次", "category": "growth", "desc": "使用类任务（可点亮热力墙）"},
    {"code": "Model_chat_GLM5.2", "name": "GLM-5.2 模型对话", "category": "growth", "desc": "使用类任务（可点亮热力墙）"},
    {"code": "create_canvas", "name": "设计创意画布", "category": "growth", "desc": "设计创意模式任务"},
    {"code": "expert_5", "name": "召唤 5 次专家", "category": "growth", "desc": "专家市场召唤与使用链"},
    {"code": "Expert_team_use_3", "name": "召唤 3 次专家团", "category": "growth", "desc": "专家团召唤与使用链"},
    {"code": "template_5", "name": "使用 5 个模板", "category": "growth", "desc": "模板使用事件组"},
    {"code": "skill_1", "name": "尝鲜热门技能", "category": "growth", "desc": "技能加载与体验"},
    {"code": "automation_1", "name": "设置自动化任务", "category": "growth", "desc": "定时自动化任务创建"},
    {"code": "Library_read", "name": "体验资料库", "category": "growth", "desc": "资料库阅读点击"},
    {"code": "playbook_prompt", "name": "探索优秀灵感", "category": "growth", "desc": "灵感案例做同款"},
    # 小程序链式任务
    {"code": "Sequential_Tasks_1", "name": "小程序链式任务 1~6", "category": "mp_chain", "desc": "小程序每日零点解锁一环 + PC 灵感 Task_7"},
]

USAGE_TASK_HINTS = {
    "chat_5", "desktop", "model_chat_glm5.2", "richmeow_chat", "expert_5",
    "expert_team_use_3", "skill_1", "create_canvas", "template_5", "library_read",
}


class TaskRunner:
    """Executes WorkBuddy-Daily scripts asynchronously with per-account locking and live logging."""

    def __init__(self, storage: Storage, logs: LogBuffer, credits: CreditsService) -> None:
        self.storage = storage
        self.logs = logs
        self.credits = credits
        self._account_locks: Dict[str, asyncio.Lock] = {}
        self._running_ids: set[str] = set()
        self._queue_state: Dict[str, Any] = {
            "running": False,
            "total": 0,
            "done": 0,
            "failed": 0,
            "started_at": "",
            "finished_at": "",
            "items": [],
        }
        self._scan_cache: Dict[str, AccountTaskScan] = {}
        self._queue_task: Optional[asyncio.Task[Any]] = None

    def _get_lock(self, account_id: str) -> asyncio.Lock:
        lock = self._account_locks.get(account_id)
        if lock is None:
            lock = asyncio.Lock()
            self._account_locks[account_id] = lock
        return lock

    def is_running(self, account_id: str) -> bool:
        return account_id in self._running_ids

    def get_queue_state(self) -> Dict[str, Any]:
        return dict(self._queue_state)

    def get_scan_cache(self) -> List[AccountTaskScan]:
        return list(self._scan_cache.values())

    def _build_env(self, acc: Account, cfg: AppConfig, tasks: str = "", skip_tasks: str = "") -> Dict[str, str]:
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["WORKBUDDY_STATE_DIR"] = str(self.storage.state_dir)

        opts = cfg.task_options
        if acc.region == "cn":
            user_key = acc.phone or acc.uid or acc.name or acc.id
            env["WORKBUDDY_REFRESH_TOKEN"] = f"{user_key}:{acc.access_token}:{acc.refresh_token}"
            env["WORKBUDDY_MP_GAP"] = str(opts.mp_gap)
            env["WORKBUDDY_MAKEUP_MAX_PER_RUN"] = str(max(1, min(10, int(opts.makeup_max))))
            env["WORKBUDDY_ACTIVITY_CHAT_FALLBACK"] = "1" if opts.activity_chat_fallback else "0"
            wl = (tasks or opts.tasks_whitelist or "").strip()
            bl = (skip_tasks or opts.tasks_blacklist or "").strip()
            if wl:
                env["WORKBUDDY_TASKS"] = wl
            else:
                env.pop("WORKBUDDY_TASKS", None)
            if bl:
                env["WORKBUDDY_SKIP_TASKS"] = bl
            else:
                env.pop("WORKBUDDY_SKIP_TASKS", None)
        else:
            label = acc.remark or acc.name or acc.id
            parts = [label, acc.access_token, acc.uid]
            if acc.refresh_token:
                parts.append(acc.refresh_token)
            env["WORKBUDDY_INTL_TOKENS"] = "|".join(parts)
            if opts.intl_models.strip():
                env["WORKBUDDY_INTL_MODELS"] = opts.intl_models.strip()
            else:
                env.pop("WORKBUDDY_INTL_MODELS", None)

        # Notification channels
        n = cfg.notify
        env["WORKBUDDY_NOTIFY"] = n.mode
        notify_map = {
            "PUSHPLUS_TOKEN": n.pushplus_token,
            "BARK_URL": n.bark_url,
            "WXPUSHER_APP_TOKEN": n.wxpusher_app_token,
            "WXPUSHER_UID": n.wxpusher_uid,
            "SERVERCHAN_SENDKEY": n.serverchan_sendkey,
            "WECOM_WEBHOOK": n.wecom_webhook,
            "DINGTALK_WEBHOOK": n.dingtalk_webhook,
            "DINGTALK_SECRET": n.dingtalk_secret,
        }
        for k, v in notify_map.items():
            if v and v.strip():
                env[k] = v.strip()
            else:
                env.pop(k, None)
        return env

    def _classify_line(self, line: str, default_channel: ChannelType) -> Tuple[ChannelType, LevelType]:
        low = line.lower()
        ch: ChannelType = default_channel
        if any(k in line for k in ("推送", "PushPlus", "Bark", "WxPusher", "Server酱", "企业微信", "钉钉")):
            ch = "notify"
        elif any(k in line for k in ("签到", "补签", "连签", "每日奖励")):
            ch = "checkin"

        lvl: LevelType = "info"
        if any(k in line for k in ("❌", "失败", "异常", "受限", "11140", "11-128", "Error", "Traceback")):
            lvl = "error"
        elif any(k in line for k in ("⚠️", "警告", "跳过", "未开放", "过期")):
            lvl = "warn"
        elif any(k in line for k in ("✅", "成功", "已领取", "完成", "续期成功")):
            lvl = "ok"
        return ch, lvl

    async def run_account(
        self,
        account_id: str,
        *,
        tasks: str = "",
        skip_tasks: str = "",
        sign_retry_only: bool = False,
        channel: ChannelType = "task",
        extra_args: Optional[List[str]] = None,
    ) -> Tuple[bool, str]:
        acc = self.storage.get_account(account_id)
        if not acc:
            return False, "账号不存在"

        lock = self._get_lock(account_id)
        if lock.locked():
            return False, "该账号已有任务正在执行中"

        async with lock:
            self._running_ids.add(account_id)
            try:
                cfg = self.storage.get_config()
                opts = cfg.task_options
                env = self._build_env(acc, cfg, tasks=tasks, skip_tasks=skip_tasks)

                if acc.region == "cn":
                    script = SCRIPTS_DIR / "workbuddy_daily.py"
                    cmd = [sys.executable, str(script), "--gap", str(max(1.0, float(opts.gap)))]
                    if sign_retry_only:
                        cmd.append("--sign-retry-only")
                    if opts.no_desktop:
                        cmd.append("--no-desktop")
                    if tasks.strip():
                        cmd.extend(["--tasks", tasks.strip()])
                    if skip_tasks.strip():
                        cmd.extend(["--skip-tasks", skip_tasks.strip()])
                else:
                    script = SCRIPTS_DIR / "workbuddy_intl_daily.py"
                    cmd = [sys.executable, str(script)]
                    if opts.intl_no_keepalive:
                        cmd.append("--no-keepalive")
                    if opts.intl_report_only:
                        cmd.append("--report-only")

                if extra_args:
                    cmd.extend(extra_args)

                self.logs.append(
                    f"[{acc.name}] 开始执行 ({'国内版' if acc.region == 'cn' else '国际版'})",
                    channel=channel,
                    level="info",
                    account_id=acc.id,
                )

                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    env=env,
                    cwd=str(SCRIPTS_DIR),
                )

                restricted = False
                channel_blocked = False
                last_err_line = ""
                streak_found: Optional[int] = None

                assert proc.stdout is not None
                while True:
                    raw_line = await proc.stdout.readline()
                    if not raw_line:
                        break
                    text = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                    if not text.strip():
                        continue
                    ch, lvl = self._classify_line(text, channel)
                    self.logs.append(f"[{acc.name}] {text}", channel=ch, level=lvl, account_id=acc.id)

                    if "11140" in text or "账号受限" in text:
                        restricted = True
                        last_err_line = text[:160]
                    elif "11-128" in text or "unapproved channel" in text.lower():
                        channel_blocked = True
                        last_err_line = text[:160]
                    elif lvl == "error":
                        last_err_line = text[:160]

                    m_streak = re.search(r"连[签登][^\d]{0,6}(\d+)\s*天", text)
                    if m_streak:
                        try:
                            streak_found = int(m_streak.group(1))
                        except ValueError:
                            pass

                rc = await proc.wait()

                # Sync back rotated tokens (Token 永续闭环)
                if acc.region == "cn":
                    synced = self.storage.sync_from_cn_store()
                else:
                    synced = self.storage.sync_from_intl_store()
                if synced:
                    self.logs.append(
                        f"[{acc.name}] 已自动回写续期后的最新 Token",
                        channel="sys",
                        level="ok",
                        account_id=acc.id,
                    )

                now_iso = utc_now_iso()
                update_fields: Dict[str, Any] = {"last_checkin_at": now_iso}
                if streak_found is not None:
                    update_fields["streak_days"] = streak_found

                if restricted:
                    update_fields.update({"status": "restricted", "status_detail": "账号受限 (11140)", "last_checkin_ok": False, "last_error": last_err_line})
                elif channel_blocked:
                    update_fields.update({"status": "channel_blocked", "status_detail": "渠道拦截 (11-128)", "last_checkin_ok": False, "last_error": last_err_line})
                elif rc == 0:
                    update_fields.update({"status": "ok", "status_detail": "", "last_checkin_ok": True, "last_error": ""})
                else:
                    update_fields.update({"status": "error", "status_detail": f"退出码 {rc}", "last_checkin_ok": False, "last_error": last_err_line or f"脚本返回码 {rc}"})

                self.storage.update_account(acc.id, **update_fields)

                # Refresh credits snapshot after run (best-effort in thread)
                if not restricted and not channel_blocked:
                    await asyncio.to_thread(self.credits.query_account_credits, acc.id, "checkin")

                ok = (rc == 0) and not restricted and not channel_blocked
                msg = "执行完成" if ok else (last_err_line or f"执行异常 (rc={rc})")
                self.logs.append(
                    f"[{acc.name}] 本轮结束：{msg}",
                    channel=channel,
                    level="ok" if ok else "error",
                    account_id=acc.id,
                )
                return ok, msg
            finally:
                self._running_ids.discard(account_id)

    async def start_batch_queue(
        self,
        account_ids: Optional[List[str]] = None,
        *,
        region: Optional[RegionType] = None,
        tasks: str = "",
        skip_tasks: str = "",
        concurrency: int = 1,
        sign_retry_only: bool = False,
        channel: ChannelType = "task",
    ) -> Tuple[bool, str]:
        if self._queue_state.get("running"):
            return False, "当前已有批量队列正在执行中"

        accounts = self.storage.list_accounts(region=region)
        if account_ids:
            id_set = set(account_ids)
            accounts = [a for a in accounts if a.id in id_set]
        else:
            accounts = [a for a in accounts if a.enabled]

        if not accounts:
            return False, "没有可执行的已启用账号"

        conc = max(1, min(3, int(concurrency or 1)))
        items = [
            {
                "account_id": a.id,
                "account_name": a.name,
                "region": a.region,
                "status": "wait",
                "message": "排队中",
            }
            for a in accounts
        ]
        self._queue_state = {
            "running": True,
            "total": len(items),
            "done": 0,
            "failed": 0,
            "started_at": utc_now_iso(),
            "finished_at": "",
            "items": items,
        }

        async def _worker_flow() -> None:
            sem = asyncio.Semaphore(conc)

            async def _run_item(item: Dict[str, Any]) -> None:
                async with sem:
                    item["status"] = "run"
                    item["message"] = "执行中..."
                    ok, msg = await self.run_account(
                        item["account_id"],
                        tasks=tasks,
                        skip_tasks=skip_tasks,
                        sign_retry_only=sign_retry_only,
                        channel=channel,
                    )
                    if ok:
                        item["status"] = "done"
                        item["message"] = msg
                        self._queue_state["done"] += 1
                    else:
                        item["status"] = "err"
                        item["message"] = msg
                        self._queue_state["failed"] += 1

            try:
                await asyncio.gather(*[_run_item(it) for it in items])
            finally:
                self._queue_state["running"] = False
                self._queue_state["finished_at"] = utc_now_iso()

        self._queue_task = asyncio.create_task(_worker_flow())
        return True, f"已启动执行队列（共 {len(items)} 个账号，并发 {conc}）"

    # ---- Live Task Scan for Task Center ----
    def _scan_one_sync(self, acc: Account) -> AccountTaskScan:
        now = utc_now_iso()
        scan = AccountTaskScan(account_id=acc.id, account_name=acc.name, region=acc.region, scanned_at=now)
        if not acc.access_token and acc.refresh_token:
            self.credits.refresh_account_token(acc.id)
            acc = self.storage.get_account(acc.id) or acc
        if not acc.access_token:
            scan.error = "缺少可用 Token"
            return scan

        try:
            if acc.region == "cn":
                url = "https://copilot.tencent.com/v2/activity/growth/tasks"
                headers = {
                    "Authorization": f"Bearer {acc.access_token}",
                    "Accept": "application/json",
                    "User-Agent": "WorkBuddy/5.5.6",
                    "X-Domain": "www.workbuddy.cn",
                }
                if acc.uid:
                    headers["X-User-Id"] = acc.uid
                r = requests.get(url, headers=headers, timeout=18, verify=False)
                d = r.json()
                rows = []
                data = d.get("data")
                if isinstance(data, list):
                    rows = data
                elif isinstance(data, dict):
                    rows = data.get("tasks") or data.get("list") or data.get("items") or []
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    code = str(row.get("taskCode") or row.get("task_code") or row.get("code") or "")
                    name = str(row.get("taskName") or row.get("title") or row.get("name") or code)
                    cur = row.get("currentCount", row.get("progress", 0))
                    tgt = row.get("targetCount", row.get("target", 1))
                    raw_st = str(row.get("status") or "").lower()
                    if raw_st in ("claimed", "rewarded", "3"):
                        st = "claimed"
                    elif raw_st in ("completed", "done", "2"):
                        st = "done"
                    else:
                        st = "todo"
                    cat = "mp_chain" if code.startswith("Sequential_Tasks") or code.startswith("Task_") else "growth"
                    scan.tasks.append(
                        TaskItemState(
                            code=code or name,
                            name=name,
                            category=cat,
                            progress=f"{cur}/{tgt}",
                            status=st,
                        )
                    )
            else:
                mod = _load_script_module("workbuddy_intl_daily", "workbuddy_intl_daily.py")
                rows, err = mod.fetch_growth_tasks(acc.access_token, acc.uid)
                if err:
                    scan.error = str(err)[:120]
                for row in (rows or []):
                    code = mod.growth_task_code(row)
                    name = str(row.get("taskName") or row.get("title") or row.get("name") or code)
                    prog = mod.growth_task_progress_text(row)
                    if mod.growth_task_is_claimed(row):
                        st = "claimed"
                    elif mod.growth_task_is_ready(row):
                        st = "done"
                    else:
                        st = "readonly"
                    scan.tasks.append(
                        TaskItemState(
                            code=code,
                            name=name,
                            category="intl",
                            progress=prog,
                            status=st,
                            message="国际版等级任务（只读核对）",
                        )
                    )
        except Exception as e:
            scan.error = f"扫描失败: {str(e)[:120]}"

        scan.pending_count = sum(1 for t in scan.tasks if t.status in ("todo", "done"))
        scan.done_count = sum(1 for t in scan.tasks if t.status == "claimed")
        return scan

    async def scan_all_accounts(self) -> List[AccountTaskScan]:
        accounts = self.storage.list_accounts()
        results = await asyncio.gather(*[asyncio.to_thread(self._scan_one_sync, a) for a in accounts])
        for s in results:
            self._scan_cache[s.account_id] = s
        self.logs.append(f"任务中心扫描完成，共扫描 {len(results)} 个账号", channel="task", level="ok")
        return list(results)

    # ---- Test Notification ----
    def send_test_notification(self) -> Tuple[bool, str]:
        cfg = self.storage.get_config()
        n = cfg.notify
        configured = any(
            [
                n.pushplus_token.strip(),
                n.bark_url.strip(),
                (n.wxpusher_app_token.strip() and n.wxpusher_uid.strip()),
                n.serverchan_sendkey.strip(),
                n.wecom_webhook.strip(),
                n.dingtalk_webhook.strip(),
            ]
        )
        if not configured:
            return False, "尚未配置任何推送渠道，请先填写至少一个渠道参数并保存"

        # Temporarily inject env vars for workbuddy_daily.send_notify_all
        backup: Dict[str, Optional[str]] = {}
        mapping = {
            "PUSHPLUS_TOKEN": n.pushplus_token.strip(),
            "BARK_URL": n.bark_url.strip(),
            "WXPUSHER_APP_TOKEN": n.wxpusher_app_token.strip(),
            "WXPUSHER_UID": n.wxpusher_uid.strip(),
            "SERVERCHAN_SENDKEY": n.serverchan_sendkey.strip(),
            "WECOM_WEBHOOK": n.wecom_webhook.strip(),
            "DINGTALK_WEBHOOK": n.dingtalk_webhook.strip(),
            "DINGTALK_SECRET": n.dingtalk_secret.strip(),
            "WORKBUDDY_NOTIFY": "always",
        }
        for k, v in mapping.items():
            backup[k] = os.environ.get(k)
            if v:
                os.environ[k] = v
            else:
                os.environ.pop(k, None)
        try:
            mod = _load_script_module("workbuddy_daily", "workbuddy_daily.py")
            mod.send_notify_all("WB-Check-in 测试推送", f"这是一条来自 WB-Check-in 控制台的测试消息。\n时间：{utc_now_iso()}")
            self.logs.append("已触发多渠道测试推送", channel="notify", level="ok")
            return True, "测试推送已发送，请检查对应接收端"
        except Exception as e:
            err = f"测试推送异常: {str(e)[:120]}"
            self.logs.append(err, channel="notify", level="error")
            return False, err
        finally:
            for k, old in backup.items():
                if old is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = old
