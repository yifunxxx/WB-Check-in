from __future__ import annotations

import datetime
import threading
from collections import deque
from pathlib import Path
from typing import Deque, List, Literal, Optional

from app.models import LogEntry

ChannelType = Literal["checkin", "task", "notify", "sys"]
LevelType = Literal["info", "warn", "error", "ok"]


class LogBuffer:
    def __init__(self, logs_dir: Path, capacity: int = 2500) -> None:
        self._buf: Deque[LogEntry] = deque(maxlen=capacity)
        self._lock = threading.Lock()
        self._seq = 0
        self._logs_dir = logs_dir
        self._logs_dir.mkdir(parents=True, exist_ok=True)

    def append(
        self,
        message: str,
        *,
        channel: ChannelType = "sys",
        level: LevelType = "info",
        account_id: str = "",
    ) -> LogEntry:
        text = (message or "").rstrip("\r\n")
        if not text:
            text = " "
        now = datetime.datetime.now().astimezone()
        ts = now.strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            self._seq += 1
            entry = LogEntry(
                id=self._seq,
                ts=ts,
                channel=channel,
                level=level,
                account_id=account_id,
                message=text,
            )
            self._buf.append(entry)
            try:
                day_file = self._logs_dir / f"{now.strftime('%Y-%m-%d')}.log"
                with open(day_file, "a", encoding="utf-8") as f:
                    tag = f"[{account_id}] " if account_id else ""
                    f.write(f"{ts} [{channel.upper()}] [{level.upper()}] {tag}{text}\n")
            except Exception:
                pass
            return entry

    def query(
        self,
        *,
        channel: Optional[str] = None,
        search: Optional[str] = None,
        since_id: int = 0,
        limit: int = 400,
    ) -> List[LogEntry]:
        q = (search or "").strip().lower()
        ch = (channel or "").strip().lower()
        with self._lock:
            items = list(self._buf)
        result: List[LogEntry] = []
        for entry in items:
            if entry.id <= since_id:
                continue
            if ch and ch != "all" and entry.channel != ch:
                continue
            if q and q not in entry.message.lower() and q not in entry.account_id.lower():
                continue
            result.append(entry)
        return result[-limit:]

    def clear(self) -> None:
        with self._lock:
            self._buf.clear()
