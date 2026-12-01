"""gridclear-01 公共夹具：临时库 + 调度令牌 + 事故时段。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
INCIDENT_PATH = ROOT / "fixtures" / "incident_gc_f01_snapshot_draft_formal.json"


@pytest.fixture()
def incident() -> dict:
    return json.loads(INCIDENT_PATH.read_text(encoding="utf-8"))


@pytest.fixture()
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setattr("db.DB_PATH", tmp_path / "t.db")
    from db import init_db

    init_db()
    from app import app

    return TestClient(app)


@pytest.fixture()
def dispatcher(client: TestClient) -> dict:
    token = client.post(
        "/api/login", json={"username": "dispatcher", "password": "grid123"}
    ).json()["token"]
    return {"Authorization": "Bearer " + token}


@pytest.fixture()
def p0830(client: TestClient, dispatcher: dict, incident: dict) -> int:
    items = client.get("/api/market/periods", headers=dispatcher).json()["items"]
    code = incident["period_code"]
    return next(p["id"] for p in items if p["period_code"] == code)
