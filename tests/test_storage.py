from __future__ import annotations

import base64
import json
from pathlib import Path

from app.storage import Storage


def _fake_jwt(payload: dict) -> str:
    hdr = base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()).decode().rstrip("=")
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"{hdr}.{body}.sig"


def test_import_cn_intl_and_reject_encrypted_envelope(tmp_path: Path) -> None:
    st = Storage(data_dir=str(tmp_path))
    cn_at = _fake_jwt({"sub": "uid_cn_1", "phone": "13800138000"})
    cn_rt = _fake_jwt({"sub": "uid_cn_1", "typ": "Refresh"})
    intl_at = _fake_jwt({"sub": "uid_intl_1", "iss": "https://www.workbuddy.ai"})
    intl_rt = _fake_jwt({"sub": "uid_intl_1", "typ": "Refresh"})

    raw = "\n".join([
        f"13800138000:{cn_at}:{cn_rt}",
        f"Google号|{intl_at}|uid_intl_1|{intl_rt}",
        '{"$wbEncrypted": 1, "envelope": "abc"}',
    ])
    res = st.import_text(raw)
    assert res["added"] == 2
    assert res["updated"] == 0
    assert len(res["errors"]) == 1
    assert "$wbEncrypted" in res["errors"][0]

    accs = st.list_accounts()
    assert len(accs) == 2
    cn = [a for a in accs if a.region == "cn"][0]
    intl = [a for a in accs if a.region == "intl"][0]
    assert cn.phone == "13800138000"
    assert intl.remark == "Google号"
    assert intl.uid == "uid_intl_1"


def test_token_store_sync_roundtrip(tmp_path: Path) -> None:
    st = Storage(data_dir=str(tmp_path))
    old_at = _fake_jwt({"sub": "u1"})
    old_rt = _fake_jwt({"sub": "u1", "v": 1})
    new_at = _fake_jwt({"sub": "u1", "v": 2})
    new_rt = _fake_jwt({"sub": "u1", "v": 3})

    acc, created = st.upsert_account(region="cn", access_token=old_at, refresh_token=old_rt, phone="13900001111")
    assert created

    cn_store = st.state_dir / "wb_refresh_tokens.json"
    cn_store.write_text(
        json.dumps({"13900001111": {"accessToken": new_at, "refreshToken": new_rt, "uid": "u1"}}),
        encoding="utf-8",
    )
    synced = st.sync_from_cn_store()
    assert synced == 1

    reloaded = Storage(data_dir=str(tmp_path)).get_account(acc.id)
    assert reloaded is not None
    assert reloaded.access_token == new_at
    assert reloaded.refresh_token == new_rt
