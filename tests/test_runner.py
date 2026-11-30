from __future__ import annotations

from pathlib import Path

from app.credits_service import CreditsService
from app.logbuf import LogBuffer
from app.models import AppConfig
from app.runner import TaskRunner
from app.storage import Storage


def test_runner_env_and_log_classification(tmp_path: Path) -> None:
    st = Storage(data_dir=str(tmp_path))
    logs = LogBuffer(st.logs_dir)
    credits = CreditsService(st, logs)
    runner = TaskRunner(st, logs, credits)

    acc, _ = st.upsert_account(region="cn", access_token="at1", refresh_token="rt1", phone="13800009999")
    cfg = AppConfig()
    cfg.task_options.tasks_whitelist = "checkin,travel"
    cfg.task_options.makeup_max = 3
    cfg.notify.pushplus_token = "pp_tok"

    env = runner._build_env(acc, cfg)
    assert env["WORKBUDDY_REFRESH_TOKEN"] == "13800009999:at1:rt1"
    assert env["WORKBUDDY_TASKS"] == "checkin,travel"
    assert env["WORKBUDDY_MAKEUP_MAX_PER_RUN"] == "3"
    assert env["PUSHPLUS_TOKEN"] == "pp_tok"
    assert env["WORKBUDDY_STATE_DIR"] == str(st.state_dir)

    ch1, lv1 = runner._classify_line("✅ 每日签到成功，连签 5 天", "task")
    assert ch1 == "checkin" and lv1 == "ok"

    ch2, lv2 = runner._classify_line("❌ 11140 request illegal 账号受限", "task")
    assert lv2 == "error"

    ch3, lv3 = runner._classify_line("📢 PushPlus 推送成功", "task")
    assert ch3 == "notify" and lv3 == "ok"
