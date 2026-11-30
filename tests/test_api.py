from __future__ import annotations

import base64
import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app


def _fake_jwt(payload: dict) -> str:
    hdr = base64.urlsafe_b64encode(json.dumps({"alg": "HS256"}).encode()).decode().rstrip("=")
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"{hdr}.{body}.sig"


def test_healthz_and_panel_html(tmp_path: Path) -> None:
    app = create_app(data_dir=str(tmp_path), start_scheduler=False)
    with TestClient(app) as client:
        r = client.get("/healthz")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"

        idx = client.get("/")
        assert idx.status_code == 200
        assert "WB-Check-in" in idx.text


def test_auth_and_config_hot_reload(tmp_path: Path) -> None:
    app = create_app(data_dir=str(tmp_path), start_scheduler=True)
    with TestClient(app) as client:
        # Initially open
        r = client.get("/api/overview")
        assert r.status_code == 200

        # Save password and custom schedules
        cfg_resp = client.get("/api/config").json()["config"]
        cfg_resp["panel_password"] = "secret123"
        cfg_resp["task_options"]["makeup_max"] = 5
        cfg_resp["task_options"]["tasks_whitelist"] = "checkin,travel,chat_5"

        put_r = client.put("/api/config", json=cfg_resp)
        assert put_r.status_code == 200
        assert put_r.json()["ok"] is True

        # Unauthenticated request now blocked
        assert client.get("/api/overview").status_code == 401

        # Authenticated request succeeds
        auth_headers = {"Authorization": "Bearer secret123"}
        ov = client.get("/api/overview", headers=auth_headers)
        assert ov.status_code == 200

        # Import account & verify packages/tasks endpoints
        at = _fake_jwt({"sub": "u_test"})
        rt = _fake_jwt({"sub": "u_test", "typ": "Refresh"})
        imp = client.post("/api/accounts/import", json={"text": f"13811112222:{at}:{rt}"}, headers=auth_headers)
        assert imp.status_code == 200
        assert imp.json()["added"] == 1

        pkg = client.get("/api/packages", headers=auth_headers)
        assert pkg.status_code == 200
        assert len(pkg.json()["accounts"]) == 1

        cat = client.get("/api/tasks/catalog", headers=auth_headers)
        assert cat.status_code == 200
        assert len(cat.json()["presets"]) >= 3
