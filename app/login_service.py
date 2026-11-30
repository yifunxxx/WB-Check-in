from __future__ import annotations

import importlib.util
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import requests

from app.logbuf import LogBuffer
from app.storage import Storage, decode_jwt_claims, is_valid_jwt


SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"


def _load_script_module(name: str, filename: str) -> Any:
    mod_name = f"wb_script_{name}"
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    path = SCRIPTS_DIR / filename
    spec = importlib.util.spec_from_file_location(mod_name, str(path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载脚本模块: {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


class LoginService:
    """Manages CN SMS login and INTL OAuth device-authorization sessions."""

    SESSION_TTL = 600  # 10 minutes

    def __init__(self, storage: Storage, logs: LogBuffer) -> None:
        self.storage = storage
        self.logs = logs
        self._lock = threading.Lock()
        self._intl_sessions: Dict[str, Dict[str, Any]] = {}
        self._cn_oauth_sessions: Dict[str, Dict[str, Any]] = {}

    def _cleanup_sessions_locked(self) -> None:
        now = time.time()
        expired_intl = [k for k, v in self._intl_sessions.items() if now - v.get("created_at", 0) > self.SESSION_TTL]
        for k in expired_intl:
            del self._intl_sessions[k]
        expired_cn = [k for k, v in self._cn_oauth_sessions.items() if now - v.get("created_at", 0) > self.SESSION_TTL]
        for k in expired_cn:
            del self._cn_oauth_sessions[k]

    # ---- CN OAuth Device Auth (微信/QQ 扫码 & 浏览器授权) ----
    def _cn_oauth_headers(self, bearer: str = "") -> Dict[str, str]:
        h = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/plain, */*",
            "X-Requested-With": "XMLHttpRequest",
            "Origin": "https://www.codebuddy.cn",
            "Referer": "https://www.codebuddy.cn/",
            "User-Agent": "CLI/2.63.2 CodeBuddy/2.63.2",
        }
        if bearer:
            h["Authorization"] = f"Bearer {bearer}"
        return h

    def cn_oauth_start(self, remark: str = "") -> Dict[str, Any]:
        url = "https://copilot.tencent.com/v2/plugin/auth/state?platform=CLI"
        r = requests.post(url, headers=self._cn_oauth_headers(), json={}, timeout=20, verify=False)
        d = r.json()
        if d.get("code") != 0:
            raise RuntimeError(f"获取国内授权链接失败: {d.get('msg') or d}")
        data = d.get("data") or {}
        state = str(data.get("state") or "")
        auth_url = str(data.get("authUrl") or "")
        if not state or not auth_url:
            raise RuntimeError("国内授权接口未返回 state / authUrl")
        with self._lock:
            self._cleanup_sessions_locked()
            self._cn_oauth_sessions[state] = {
                "state": state,
                "auth_url": auth_url,
                "remark": (remark or "").strip(),
                "created_at": time.time(),
            }
        self.logs.append("已创建国内版扫码/浏览器 OAuth 授权会话，等待授权完成", channel="sys", level="info")
        return {"state": state, "auth_url": auth_url, "expires_in": self.SESSION_TTL}

    def cn_oauth_poll(self, state: str) -> Dict[str, Any]:
        state = (state or "").strip()
        with self._lock:
            self._cleanup_sessions_locked()
            sess = self._cn_oauth_sessions.get(state)
        if not sess:
            return {"status": "expired", "message": "授权会话不存在或已过期，请重新生成"}

        tok_url = f"https://copilot.tencent.com/v2/plugin/auth/token?state={state}"
        try:
            r = requests.get(tok_url, headers=self._cn_oauth_headers(), timeout=15, verify=False)
            d = r.json()
        except Exception as e:
            return {"status": "pending", "message": f"等待扫码授权中 ({str(e)[:60]})"}

        if d.get("code") != 0:
            return {"status": "pending", "message": "等待微信/QQ 扫码并确认授权..."}

        data = d.get("data") or {}
        at = str(data.get("accessToken") or "").strip()
        rt = str(data.get("refreshToken") or "").strip()
        if not at:
            return {"status": "pending", "message": "等待授权完成..."}

        # Fetch uid / nickname (best-effort)
        uid = str(decode_jwt_claims(at).get("sub") or "").strip()
        nickname = ""
        try:
            acct_url = f"https://copilot.tencent.com/v2/plugin/login/account?state={state}"
            ar = requests.get(acct_url, headers=self._cn_oauth_headers(at), timeout=15, verify=False)
            ad = ar.json()
            if ad.get("code") == 0 and isinstance(ad.get("data"), dict):
                uid = str(ad["data"].get("uid") or uid).strip()
                nickname = str(ad["data"].get("nickname") or "").strip()
        except Exception:
            pass

        remark = sess.get("remark") or nickname
        acc, created = self.storage.upsert_account(
            region="cn",
            access_token=at,
            refresh_token=rt,
            uid=uid,
            remark=remark,
            name=remark or nickname or uid[:12],
        )
        with self._lock:
            self._cn_oauth_sessions.pop(state, None)
        action = "新增" if created else "更新"
        self.logs.append(f"国内版扫码 OAuth 登录成功，已{action}账号 {acc.name}", channel="sys", level="ok", account_id=acc.id)
        return {"status": "done", "message": f"授权成功，已{action}国内版账号 {acc.name}", "account_id": acc.id}

    # ---- CN SMS Login ----
    def cn_send_sms(self, phone: str) -> Tuple[bool, str]:
        phone = (phone or "").strip()
        if not phone:
            return False, "请输入手机号"
        mod = _load_script_module("workbuddy_login", "workbuddy_login.py")
        ok, msg = mod.send_sms(phone)
        if ok:
            self.logs.append(f"国内短信验证码已发送至 {phone[:3]}****{phone[-4:]}", channel="sys", level="ok")
            return True, "验证码已发送，请注意查收短信（有效期约 5 分钟）"
        self.logs.append(f"国内短信验证码发送失败: {msg}", channel="sys", level="error")
        return False, msg or "发送失败"

    def cn_verify_sms(self, phone: str, sms_code: str, remark: str = "") -> Tuple[bool, str, Optional[str]]:
        phone = (phone or "").strip()
        sms_code = (sms_code or "").strip()
        if not phone or not sms_code:
            return False, "手机号和验证码均不能为空", None
        mod = _load_script_module("workbuddy_login", "workbuddy_login.py")
        res = mod.login(phone, sms_code)
        if not res:
            self.logs.append(f"国内短信登录失败 ({phone[:3]}****{phone[-4:]})", channel="sys", level="error")
            return False, "登录失败，请检查验证码是否正确或已过期", None

        at = str(res.get("accessToken") or "").strip()
        rt = str(res.get("refreshToken") or "").strip()
        if not is_valid_jwt(rt):
            return False, "服务端返回的 RefreshToken 结构异常，请重试登录", None

        acc, created = self.storage.upsert_account(
            region="cn",
            access_token=at,
            refresh_token=rt,
            phone=phone,
            remark=remark.strip(),
        )
        action = "新增" if created else "更新"
        self.logs.append(f"国内短信登录成功，已{action}账号 {acc.name}", channel="sys", level="ok", account_id=acc.id)
        return True, f"登录成功，已{action}账号", acc.id

    # ---- INTL OAuth Device Auth ----
    def intl_start_login(self, remark: str = "") -> Dict[str, Any]:
        mod = _load_script_module("workbuddy_intl_login", "workbuddy_intl_login.py")
        data = mod.start_login()
        state = str(data.get("state") or "")
        auth_url = str(data.get("authUrl") or "")
        if not state or not auth_url:
            raise RuntimeError("国际版授权会话创建失败，未返回 state/authUrl")
        with self._lock:
            self._cleanup_sessions_locked()
            self._intl_sessions[state] = {
                "state": state,
                "auth_url": auth_url,
                "remark": (remark or "").strip(),
                "created_at": time.time(),
            }
        self.logs.append("已创建国际版 OAuth 授权会话，等待浏览器完成授权", channel="sys", level="info")
        return {"state": state, "auth_url": auth_url, "expires_in": self.SESSION_TTL}

    def intl_poll_login(self, state: str) -> Dict[str, Any]:
        state = (state or "").strip()
        with self._lock:
            self._cleanup_sessions_locked()
            sess = self._intl_sessions.get(state)
        if not sess:
            return {"status": "expired", "message": "授权会话不存在或已过期，请重新发起"}

        mod = _load_script_module("workbuddy_intl_login", "workbuddy_intl_login.py")
        url = mod.ENDPOINT + mod.TOKEN_PATH + "?state=" + state
        try:
            r = requests.get(url, headers=mod.anon_headers(), timeout=15, verify=False)
            d = r.json()
        except Exception as e:
            return {"status": "pending", "message": f"等待授权中 ({str(e)[:60]})"}

        data = d.get("data") if isinstance(d, dict) else None
        if isinstance(data, dict) and data.get("accessToken"):
            at = str(data.get("accessToken") or "").strip()
            rt = str(data.get("refreshToken") or "").strip()
            claims = decode_jwt_claims(at)
            uid = str(claims.get("sub") or data.get("userId") or "").strip()
            remark = sess.get("remark") or str(claims.get("email") or claims.get("name") or "").strip()
            acc, created = self.storage.upsert_account(
                region="intl",
                access_token=at,
                refresh_token=rt,
                uid=uid,
                remark=remark,
            )
            with self._lock:
                self._intl_sessions.pop(state, None)
            action = "新增" if created else "更新"
            self.logs.append(f"国际版 OAuth 登录成功，已{action}账号 {acc.name}", channel="sys", level="ok", account_id=acc.id)
            return {"status": "done", "message": f"授权成功，已{action}国际版账号", "account_id": acc.id}

        code = d.get("code") if isinstance(d, dict) else None
        if code not in (mod.RETRY_TOKEN, 0, None):
            msg = str(d.get("msg") or "授权失败")[:120]
            with self._lock:
                self._intl_sessions.pop(state, None)
            self.logs.append(f"国际版 OAuth 授权失败: {msg}", channel="sys", level="error")
            return {"status": "error", "message": msg}

        return {"status": "pending", "message": "等待浏览器完成授权..."}
