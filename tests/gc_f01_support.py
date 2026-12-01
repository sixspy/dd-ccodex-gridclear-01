"""gridclear-01 测试支撑：事故序列复现与正式区账实读数。"""
from __future__ import annotations

from fastapi.testclient import TestClient


def close_gate(client: TestClient, headers: dict, period_id: int) -> None:
    resp = client.post(f"/api/gates/{period_id}/close", headers=headers)
    assert resp.status_code == 200, resp.text


def run_formal(client: TestClient, headers: dict, period_id: int) -> dict:
    resp = client.post(
        "/api/clearings/run",
        headers=headers,
        json={"period_id": period_id, "run_mode": "formal"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def seal(client: TestClient, headers: dict, snapshot_id: int) -> None:
    resp = client.post(f"/api/snapshots/{snapshot_id}/seal", headers=headers)
    assert resp.status_code == 200, resp.text


def post_formal(client: TestClient, headers: dict, period_id: int):
    return client.post(
        "/api/settlements/post_formal", headers=headers, json={"period_id": period_id}
    )


def formal_rows(client: TestClient, headers: dict, period_id: int) -> list[dict]:
    items = client.get("/api/settlements/ledger", headers=headers).json()["items"]
    return [
        r
        for r in items
        if r["period_id"] == period_id and r["entry_kind"] == "formal"
    ]


def formal_mwh(client: TestClient, headers: dict, period_id: int) -> float:
    rows = formal_rows(client, headers, period_id)
    return round(sum(float(r["energy_mwh"]) for r in rows), 2)


def snapshots(client: TestClient, headers: dict, period_id: int) -> list[dict]:
    items = client.get("/api/snapshots", headers=headers).json()["items"]
    return sorted(
        [s for s in items if s["period_id"] == period_id],
        key=lambda s: s["id"],
    )


def latest_snapshot(client: TestClient, headers: dict, period_id: int) -> dict:
    snaps = snapshots(client, headers, period_id)
    assert snaps, "时段无出清快照"
    return snaps[-1]


def dashboard(client: TestClient, headers: dict, period_id: int) -> dict:
    resp = client.get(f"/api/market/dashboard/{period_id}", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def audit_rows(client: TestClient, headers: dict) -> list[dict]:
    return client.get("/api/audit/logs?limit=300", headers=headers).json()["items"]


def reproduce_incident(client: TestClient, headers: dict, period_id: int) -> dict:
    """时段P-0830：封存 A 并回写后，再跑正式出清产生未封存的 B。"""
    close_gate(client, headers, period_id)
    snap_a = run_formal(client, headers, period_id)["snapshot_id"]
    seal(client, headers, snap_a)
    first = post_formal(client, headers, period_id)
    assert first.status_code == 200, first.text
    snap_b = run_formal(client, headers, period_id)["snapshot_id"]
    return {
        "snapshot_a": snap_a,
        "snapshot_b": snap_b,
        "first_post_formal": first.json(),
    }
