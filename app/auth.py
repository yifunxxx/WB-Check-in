from __future__ import annotations

import hmac
from fastapi import HTTPException, Request, status

from app.storage import Storage


def verify_panel_auth(request: Request, storage: Storage) -> None:
    expected = storage.effective_password()
    if not expected:
        return

    token = ""
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
    if not token:
        token = request.headers.get("X-Panel-Key", "").strip()
    if not token:
        token = request.query_params.get("key", "").strip()

    if not token or not hmac.compare_digest(token, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="访问密钥无效或未提供",
        )
