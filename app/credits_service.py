from __future__ import annotations

import datetime
import urllib.error
from typing import Any, Dict, List, Optional, Tuple

from app.logbuf import LogBuffer
from app.login_service import _load_script_module
from app.models import Account, CreditPackageItem
from app.storage import Storage, utc_now_iso


CN_BASE = "https://copilot.tencent.com"
INTL_BASE = "https://www.workbuddy.ai"


class CreditsService:
    """Queries credits balance and package expiry (monthly vs gift) via credits_report.py."""

    def __init__(self, storage: Storage, logs: LogBuffer) -> None:
        self.storage = storage
        self.logs = logs

    def _mod(self) -> Any:
        return _load_script_module("credits_report", "credits_report.py")

    def refresh_account_token(self, account_id: str) -> Tuple[bool, str]:
        acc = self.storage.get_account(account_id)
        if not acc:
            return False, "账号不存在"
        if not acc.refresh_token:
            return False, "该账号未保存 RefreshToken，无法自动续期"

        mod = self._mod()
        try:
            if acc.region == "cn":
                new_at, new_rt_or_err = mod.refresh_cn(acc.refresh_token, acc.access_token)
            else:
                new_at, new_rt_or_err = mod.refresh_intl(acc.refresh_token)
        except Exception as e:
            err = f"刷新 Token 异常: {str(e)[:120]}"
            self.storage.update_account(acc.id, status="error", last_error=err)
            self.logs.append(f"[{acc.name}] {err}", channel="sys", level="error", account_id=acc.id)
            return False, err

        if not new_at:
            err = f"刷新 Token 失败: {new_rt_or_err}"
            self.storage.update_account(acc.id, status="error", last_error=err)
            self.logs.append(f"[{acc.name}] {err}", channel="sys", level="error", account_id=acc.id)
            return False, err

        self.storage.update_account(
            acc.id,
            access_token=new_at,
            refresh_token=new_rt_or_err or acc.refresh_token,
            status="ok",
            last_error="",
        )
        self.logs.append(f"[{acc.name}] Token 续期成功", channel="sys", level="ok", account_id=acc.id)
        return True, "Token 续期成功"

    def query_account_credits(self, account_id: str, source: str = "query") -> Tuple[bool, str, Optional[Account]]:
        acc = self.storage.get_account(account_id)
        if not acc:
            return False, "账号不存在", None

        mod = self._mod()
        cfg = self.storage.get_config()
        warn_days = max(1, int(cfg.task_options.expiry_warn_days or 7))
        base = CN_BASE if acc.region == "cn" else INTL_BASE

        token = acc.access_token
        if not token and acc.refresh_token:
            ok, msg = self.refresh_account_token(acc.id)
            if not ok:
                return False, msg, self.storage.get_account(acc.id)
            acc = self.storage.get_account(acc.id) or acc
            token = acc.access_token

        if not token:
            return False, "账号缺少可用 Token", acc

        def _fetch(tok: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
            summary = mod.fetch_summary(base, tok)
            accounts_rows = mod.fetch_accounts(base, tok)
            return summary, accounts_rows

        try:
            summary, raw_accounts = _fetch(token)
        except urllib.error.HTTPError as e:
            if e.code == 401 and acc.refresh_token:
                ok, msg = self.refresh_account_token(acc.id)
                if not ok:
                    return False, f"Token 已过期且刷新失败: {msg}", self.storage.get_account(acc.id)
                acc = self.storage.get_account(acc.id) or acc
                try:
                    summary, raw_accounts = _fetch(acc.access_token)
                except Exception as e2:
                    err = f"刷新后查询积分仍失败: {str(e2)[:120]}"
                    self.storage.update_account(acc.id, status="error", last_error=err)
                    return False, err, self.storage.get_account(acc.id)
            else:
                err = f"查询积分 HTTP {e.code}"
                self.storage.update_account(acc.id, status="error", last_error=err)
                return False, err, self.storage.get_account(acc.id)
        except Exception as e:
            err = f"查询积分失败: {str(e)[:120]}"
            self.storage.update_account(acc.id, status="error", last_error=err)
            return False, err, self.storage.get_account(acc.id)

        # Parse summary totals
        pkgs = summary.get("Packages") or []
        remain_sum = 0.0
        total_sum = 0.0
        for p in pkgs:
            if not isinstance(p, dict):
                continue
            r_val = mod.f(p.get("CycleRemainCapacity") if "CycleRemainCapacity" in p else p.get("RemainCapacity"))
            t_val = mod.f(p.get("CycleTotalCapacity") if "CycleTotalCapacity" in p else p.get("TotalCapacity"))
            remain_sum += r_val
            total_sum += t_val

        # Parse per-package expiry (CapacityType=4 monthly vs CapacityType=1 gift)
        now = datetime.datetime.now()
        horizon = now + datetime.timedelta(days=warn_days)
        pkg_items: List[CreditPackageItem] = []
        monthly_remain = 0.0
        gift_remain = 0.0
        expiring_soon = 0.0
        nearest_dt: Optional[datetime.datetime] = None

        for row in raw_accounts:
            if not isinstance(row, dict):
                continue
            is_monthly = mod._is_monthly(row)
            rem = mod._account_remain(row, is_monthly)
            if rem is None or rem <= 0:
                continue
            tot = mod._precise_num(row, "CycleCapacityTotal") or mod._precise_num(row, "CapacityTotal") or rem
            end_dt = mod._account_end(row, is_monthly)
            if end_dt and not is_monthly and end_dt <= now:
                continue

            days_left: Optional[int] = None
            exp_str = ""
            if end_dt:
                days_left = max(0, (end_dt.date() - now.date()).days)
                exp_str = end_dt.strftime("%Y-%m-%d %H:%M")
                if end_dt <= horizon:
                    expiring_soon += rem
                if nearest_dt is None or end_dt < nearest_dt:
                    nearest_dt = end_dt

            if is_monthly:
                monthly_remain += rem
            else:
                gift_remain += rem

            pkg_items.append(
                CreditPackageItem(
                    type="monthly" if is_monthly else "gift",
                    remain=round(rem, 2),
                    total=round(tot, 2),
                    expire_at=exp_str,
                    days_left=days_left,
                )
            )

        pkg_items.sort(key=lambda x: (x.days_left if x.days_left is not None else 99999, x.expire_at))
        if remain_sum <= 0 and (monthly_remain + gift_remain) > 0:
            remain_sum = monthly_remain + gift_remain

        updated = self.storage.update_account(
            acc.id,
            status="ok",
            last_error="",
            credits_remain=round(remain_sum, 2),
            credits_total=round(total_sum, 2) if total_sum > 0 else round(remain_sum, 2),
            monthly_remain=round(monthly_remain, 2),
            gift_remain=round(gift_remain, 2),
            expiring_soon=round(expiring_soon, 2),
            next_expire_at=nearest_dt.strftime("%Y-%m-%d %H:%M") if nearest_dt else "",
            next_expire_days=max(0, (nearest_dt.date() - now.date()).days) if nearest_dt else None,
            packages=pkg_items,
            last_credits_at=utc_now_iso(),
        )
        if updated:
            self.storage.record_credit_point(updated, updated.credits_remain or 0.0, source=source)
            self.logs.append(
                f"[{updated.name}] 积分刷新完成：剩余 {updated.credits_remain:.1f}（月包 {updated.monthly_remain:.1f} / 赠送 {updated.gift_remain:.1f}，{warn_days}天内到期 {updated.expiring_soon:.1f}）",
                channel="sys",
                level="ok",
                account_id=updated.id,
            )
        return True, "查询成功", updated
