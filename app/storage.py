from __future__ import annotations

import base64
import datetime
import json
import os
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.models import Account, AccountPublic, AppConfig, CreditHistoryPoint, RegionType


def utc_now_iso() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def decode_jwt_claims(token: str) -> Dict[str, Any]:
    token = (token or "").strip()
    if not token or token.count(".") != 2:
        return {}
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload))
    except Exception:
        return {}


def is_valid_jwt(token: str) -> bool:
    token = (token or "").strip()
    return bool(token.startswith("eyJ") and token.count(".") == 2)


def is_encrypted_envelope(raw: str) -> bool:
    s = (raw or "").strip()
    return '"$wbEncrypted"' in s or "$wbEncrypted" in s or ('"envelope"' in s and "eyJ" not in s)


def mask_phone(phone: str) -> str:
    s = (phone or "").strip()
    if len(s) >= 7 and s.isdigit():
        return s[:3] + "****" + s[-4:]
    return s


def mask_token(tok: str) -> str:
    s = (tok or "").strip()
    if not s:
        return ""
    if len(s) <= 14:
        return s[:4] + "..."
    return s[:8] + "..." + s[-6:]


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}.{uuid.uuid4().hex[:6]}")
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


class Storage:
    def __init__(self, data_dir: Optional[str] = None) -> None:
        base = data_dir or os.environ.get("DATA_DIR") or str(Path(__file__).resolve().parent.parent / "data")
        self.data_dir = Path(base)
        self.state_dir = self.data_dir / "state"
        self.logs_dir = self.data_dir / "logs"
        self.accounts_file = self.data_dir / "accounts.json"
        self.config_file = self.data_dir / "config.json"
        self.history_file = self.data_dir / "credits_history.json"
        self._lock = threading.RLock()

        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)

        self._accounts: Dict[str, Account] = {}
        self._config: AppConfig = AppConfig()
        self._history: List[CreditHistoryPoint] = []
        self._load_all()

    def _load_all(self) -> None:
        with self._lock:
            if self.config_file.exists():
                try:
                    raw = json.loads(self.config_file.read_text(encoding="utf-8"))
                    self._config = AppConfig.model_validate(raw)
                except Exception:
                    self._config = AppConfig()
            else:
                env_pwd = os.environ.get("PANEL_PASSWORD", "").strip()
                if env_pwd:
                    self._config.panel_password = env_pwd
                env_tz = os.environ.get("TZ", "").strip()
                if env_tz:
                    self._config.timezone = env_tz
                atomic_write_json(self.config_file, self._config.model_dump())

            if self.accounts_file.exists():
                try:
                    raw_list = json.loads(self.accounts_file.read_text(encoding="utf-8"))
                    if isinstance(raw_list, list):
                        for item in raw_list:
                            acc = Account.model_validate(item)
                            self._accounts[acc.id] = acc
                except Exception:
                    self._accounts = {}

            if self.history_file.exists():
                try:
                    raw_hist = json.loads(self.history_file.read_text(encoding="utf-8"))
                    if isinstance(raw_hist, list):
                        self._history = [CreditHistoryPoint.model_validate(x) for x in raw_hist[-2000:]]
                except Exception:
                    self._history = []

    def _save_accounts_locked(self) -> None:
        ordered = sorted(self._accounts.values(), key=lambda a: (a.region, a.created_at, a.id))
        atomic_write_json(self.accounts_file, [a.model_dump() for a in ordered])

    def _save_config_locked(self) -> None:
        atomic_write_json(self.config_file, self._config.model_dump())

    def _save_history_locked(self) -> None:
        atomic_write_json(self.history_file, [p.model_dump() for p in self._history[-2000:]])

    # ---- Config ----
    def get_config(self) -> AppConfig:
        with self._lock:
            return self._config.model_copy(deep=True)

    def effective_password(self) -> str:
        with self._lock:
            pwd = (self._config.panel_password or "").strip()
            if pwd:
                return pwd
            return os.environ.get("PANEL_PASSWORD", "").strip()

    def save_config(self, cfg: AppConfig) -> AppConfig:
        with self._lock:
            self._config = cfg.model_copy(deep=True)
            self._save_config_locked()
            return self._config.model_copy(deep=True)

    # ---- Accounts ----
    def list_accounts(self, region: Optional[RegionType] = None) -> List[Account]:
        with self._lock:
            items = list(self._accounts.values())
            if region:
                items = [a for a in items if a.region == region]
            items.sort(key=lambda a: (0 if a.region == "cn" else 1, a.created_at, a.id))
            return [a.model_copy(deep=True) for a in items]

    def get_account(self, account_id: str) -> Optional[Account]:
        with self._lock:
            acc = self._accounts.get(account_id)
            return acc.model_copy(deep=True) if acc else None

    def to_public(self, acc: Account, running: bool = False) -> AccountPublic:
        tok_src = acc.refresh_token or acc.access_token
        return AccountPublic(
            id=acc.id,
            region=acc.region,
            name=acc.name or acc.remark or mask_phone(acc.phone) or acc.uid[:10] or acc.id,
            remark=acc.remark,
            phone=mask_phone(acc.phone) if acc.phone else "",
            phone_raw=acc.phone or "",
            uid=acc.uid,
            has_access_token=bool(acc.access_token),
            has_refresh_token=bool(acc.refresh_token),
            token_preview=mask_token(tok_src),
            enabled=acc.enabled,
            created_at=acc.created_at,
            updated_at=acc.updated_at,
            status=acc.status,
            status_detail=acc.status_detail,
            credits_remain=acc.credits_remain,
            credits_total=acc.credits_total,
            monthly_remain=acc.monthly_remain,
            gift_remain=acc.gift_remain,
            expiring_soon=acc.expiring_soon,
            next_expire_at=acc.next_expire_at,
            next_expire_days=acc.next_expire_days,
            packages=acc.packages,
            streak_days=acc.streak_days,
            last_checkin_at=acc.last_checkin_at,
            last_checkin_ok=acc.last_checkin_ok,
            last_credits_at=acc.last_credits_at,
            last_error=acc.last_error,
            running=running,
        )

    def upsert_account(
        self,
        *,
        region: RegionType,
        access_token: str,
        refresh_token: str = "",
        phone: str = "",
        uid: str = "",
        remark: str = "",
        name: str = "",
    ) -> Tuple[Account, bool]:
        """Insert or update existing account matched by (region, phone/uid). Returns (account, created)."""
        now = utc_now_iso()
        at = (access_token or "").strip()
        rt = (refresh_token or "").strip()
        claims = decode_jwt_claims(at) or decode_jwt_claims(rt)
        resolved_uid = (uid or str(claims.get("sub") or "")).strip()
        resolved_phone = (phone or "").strip()
        if not resolved_phone and region == "cn":
            for k in ("phone", "phone_number", "preferred_username", "username"):
                val = str(claims.get(k) or "").strip()
                if val:
                    resolved_phone = val
                    break

        with self._lock:
            existing: Optional[Account] = None
            for acc in self._accounts.values():
                if acc.region != region:
                    continue
                if resolved_uid and acc.uid and acc.uid == resolved_uid:
                    existing = acc
                    break
                if resolved_phone and acc.phone and acc.phone == resolved_phone:
                    existing = acc
                    break

            if existing:
                if at:
                    existing.access_token = at
                if rt:
                    existing.refresh_token = rt
                if resolved_uid:
                    existing.uid = resolved_uid
                if resolved_phone:
                    existing.phone = resolved_phone
                if remark:
                    existing.remark = remark
                if name:
                    existing.name = name
                elif not existing.name:
                    existing.name = remark or mask_phone(resolved_phone) or resolved_uid[:10]
                existing.updated_at = now
                existing.last_error = ""
                if existing.status == "error":
                    existing.status = "unknown"
                self._save_accounts_locked()
                return existing.model_copy(deep=True), False

            acc_id = f"{region}_{uuid.uuid4().hex[:10]}"
            display_name = name or remark or mask_phone(resolved_phone) or (resolved_uid[:12] if resolved_uid else acc_id)
            acc = Account(
                id=acc_id,
                region=region,
                name=display_name,
                remark=remark,
                phone=resolved_phone,
                uid=resolved_uid,
                access_token=at,
                refresh_token=rt,
                enabled=True,
                created_at=now,
                updated_at=now,
            )
            self._accounts[acc.id] = acc
            self._save_accounts_locked()
            return acc.model_copy(deep=True), True

    def update_account(self, account_id: str, **fields: Any) -> Optional[Account]:
        with self._lock:
            acc = self._accounts.get(account_id)
            if not acc:
                return None
            for key, value in fields.items():
                if value is not None and hasattr(acc, key):
                    setattr(acc, key, value)
            if "remark" in fields and fields["remark"] is not None:
                acc.name = fields["remark"] or mask_phone(acc.phone) or acc.uid[:12] or acc.id
            acc.updated_at = utc_now_iso()
            self._save_accounts_locked()
            return acc.model_copy(deep=True)

    def delete_account(self, account_id: str) -> bool:
        with self._lock:
            if account_id not in self._accounts:
                return False
            del self._accounts[account_id]
            self._save_accounts_locked()
            return True

    def import_text(self, text: str, default_region: RegionType = "cn") -> Dict[str, Any]:
        """Parse multi-line CN (phone:AT:RT) and INTL (remark|AT|uid|RT) tokens."""
        lines = [ln.strip() for ln in re.split(r"[\r\n&]+", text or "") if ln.strip() and not ln.strip().startswith("#")]
        added = 0
        updated = 0
        errors: List[str] = []

        for idx, line in enumerate(lines, start=1):
            if is_encrypted_envelope(line):
                errors.append(f"第 {idx} 行检测到 5.6.2+ 加密信封 ($wbEncrypted)，无法直接使用，请改用「国内短信登录」或「国际 OAuth 授权」。")
                continue

            # Detect INTL pipe format: remark|AT|uid|RT or remark|AT|uid or remark|AT
            if "|" in line:
                parts = [p.strip() for p in line.split("|")]
                remark = parts[0] if len(parts) >= 2 else ""
                at = parts[1] if len(parts) >= 2 else parts[0]
                uid = parts[2] if len(parts) >= 3 else ""
                rt = parts[3] if len(parts) >= 4 else ""
                if not is_valid_jwt(at) and not is_valid_jwt(rt):
                    errors.append(f"第 {idx} 行国际版格式缺少合法 JWT Token")
                    continue
                _, created = self.upsert_account(
                    region="intl",
                    access_token=at,
                    refresh_token=rt,
                    uid=uid,
                    remark=remark,
                )
                if created:
                    added += 1
                else:
                    updated += 1
                continue

            # Detect CN colon format: phone:AT:RT (AT may be empty)
            if ":" in line:
                parts = line.split(":", 2)
                if len(parts) == 3:
                    phone, at, rt = (p.strip() for p in parts)
                    if not is_valid_jwt(rt) and not is_valid_jwt(at):
                        errors.append(f"第 {idx} 行国内版格式缺少合法 JWT (AT/RT)")
                        continue
                    _, created = self.upsert_account(
                        region="cn",
                        access_token=at,
                        refresh_token=rt,
                        phone=phone,
                    )
                    if created:
                        added += 1
                    else:
                        updated += 1
                    continue

            # Bare JWT token fallback
            if is_valid_jwt(line):
                claims = decode_jwt_claims(line)
                iss = str(claims.get("iss") or "").lower()
                region: RegionType = "intl" if "workbuddy.ai" in iss else default_region
                _, created = self.upsert_account(region=region, access_token=line)
                if created:
                    added += 1
                else:
                    updated += 1
                continue

            errors.append(f"第 {idx} 行无法识别格式（国内请用 手机号:AT:RT，国际请用 备注|AT|uid|RT）")

        return {"added": added, "updated": updated, "errors": errors}

    # ---- Token Store Sync (Token 永续闭环) ----
    def sync_from_cn_store(self, store_path: Optional[Path] = None) -> int:
        """Sync refreshed AT/RT from workbuddy_daily.py's wb_refresh_tokens.json back to accounts.json."""
        path = store_path or (self.state_dir / "wb_refresh_tokens.json")
        if not path.exists():
            return 0
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return 0
        if not isinstance(data, dict):
            return 0

        synced = 0
        with self._lock:
            for user_key, entry in data.items():
                if not isinstance(entry, dict):
                    continue
                new_at = str(entry.get("accessToken") or entry.get("access_token") or "").strip()
                new_rt = str(entry.get("refreshToken") or entry.get("refresh_token") or "").strip()
                claims = decode_jwt_claims(new_at) or decode_jwt_claims(new_rt)
                entry_uid = str(entry.get("uid") or claims.get("sub") or "").strip()
                for acc in self._accounts.values():
                    if acc.region != "cn":
                        continue
                    if (
                        (acc.phone and acc.phone == user_key)
                        or (entry_uid and acc.uid and acc.uid == entry_uid)
                        or (acc.name and acc.name == user_key)
                    ):
                        changed = False
                        if new_at and is_valid_jwt(new_at) and new_at != acc.access_token:
                            acc.access_token = new_at
                            changed = True
                        if new_rt and is_valid_jwt(new_rt) and new_rt != acc.refresh_token:
                            acc.refresh_token = new_rt
                            changed = True
                        if entry_uid and not acc.uid:
                            acc.uid = entry_uid
                            changed = True
                        if changed:
                            acc.updated_at = utc_now_iso()
                            synced += 1
                        break
            if synced:
                self._save_accounts_locked()
        return synced

    def sync_from_intl_store(self, paths: Optional[List[Path]] = None) -> int:
        """Sync refreshed AT/RT from workbuddy_intl_daily.py's wb_intl_tokens.json."""
        candidates = paths or [
            self.state_dir / "wb_intl_tokens.json",
            Path(__file__).resolve().parent.parent / "scripts" / "wb_intl_tokens.json",
        ]
        synced = 0
        for path in candidates:
            if not path.exists():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(data, dict):
                continue
            with self._lock:
                for key, entry in data.items():
                    if not isinstance(entry, dict):
                        continue
                    new_at = str(entry.get("access_token") or entry.get("accessToken") or "").strip()
                    new_rt = str(entry.get("refresh_token") or entry.get("refreshToken") or "").strip()
                    entry_uid = str(entry.get("uid") or decode_jwt_claims(new_at).get("sub") or "").strip()
                    for acc in self._accounts.values():
                        if acc.region != "intl":
                            continue
                        if (entry_uid and acc.uid and acc.uid == entry_uid) or (acc.remark and acc.remark == key) or (acc.name == key):
                            changed = False
                            if new_at and is_valid_jwt(new_at) and new_at != acc.access_token:
                                acc.access_token = new_at
                                changed = True
                            if new_rt and is_valid_jwt(new_rt) and new_rt != acc.refresh_token:
                                acc.refresh_token = new_rt
                                changed = True
                            if changed:
                                acc.updated_at = utc_now_iso()
                                synced += 1
                            break
                if synced:
                    self._save_accounts_locked()
        return synced

    # ---- Credit History ----
    def record_credit_point(self, acc: Account, remain: float, source: str = "query") -> CreditHistoryPoint:
        with self._lock:
            prev_remain = None
            for pt in reversed(self._history):
                if pt.account_id == acc.id:
                    prev_remain = pt.remain
                    break
            delta = round(remain - prev_remain, 2) if prev_remain is not None else 0.0
            point = CreditHistoryPoint(
                ts=utc_now_iso(),
                account_id=acc.id,
                account_name=acc.name or acc.remark or mask_phone(acc.phone) or acc.id,
                region=acc.region,
                remain=round(remain, 2),
                delta=delta,
                source=source,
            )
            self._history.append(point)
            if len(self._history) > 2000:
                self._history = self._history[-2000:]
            self._save_history_locked()
            return point

    def list_credit_history(self, account_id: Optional[str] = None, limit: int = 200) -> List[CreditHistoryPoint]:
        with self._lock:
            items = self._history
            if account_id:
                items = [p for p in items if p.account_id == account_id]
            return [p.model_copy() for p in items[-limit:]][::-1]
