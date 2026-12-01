#!/usr/bin/env python3
"""gridclear-01 并发双请求脚本：抢「快照结算互斥」后回写正式结算。

用法：
    # 内存夹具（默认，自动造一窗已封存未入账的时段）
    python scripts/race_gc_f01_snap_settle.py --workers 2
    python scripts/race_gc_f01_snap_settle.py --pressure 120

    # 现网栈（需先自行把关闸/出清/封存跑到待入账态）
    python scripts/race_gc_f01_snap_settle.py --base-url http://127.0.0.1:8000 \
        --period-id 1 --workers 2

裁决：同一时段同一封存窗口，正式结算回写只允许一个获胜者。
退出码 0 = 单胜，1 = 双成或多成/异常。
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
from typing import Any, Callable

LOCK_KEY = "快照结算互斥"
DEFAULT_DB = "/tmp/gc_f01_race.db"


class ClientLike:
    """最小客户端协议：post/get(path, headers=..., json=...)。"""

    def post(self, path: str, headers: dict | None = None, json: Any = None):  # pragma: no cover
        raise NotImplementedError

    def get(self, path: str, headers: dict | None = None):  # pragma: no cover
        raise NotImplementedError


def _login(client: ClientLike) -> dict:
    resp = client.post(
        "/api/login", json={"username": "dispatcher", "password": "grid123"}
    )
    token = resp.json()["token"]
    return {"Authorization": "Bearer " + token}


def _snapshot_state(client: ClientLike, headers: dict, period_id: int) -> dict:
    items = client.get("/api/snapshots", headers=headers).json()["items"]
    snaps = [s for s in items if s["period_id"] == period_id]
    latest = max(snaps, key=lambda s: s["id"]) if snaps else None
    win = client.get(f"/api/market/dashboard/{period_id}", headers=headers).json().get(
        "settlement_window", {}
    )
    return {
        "latest_snapshot_id": latest["id"] if latest else None,
        "latest_snapshot_status": latest["snapshot_status"] if latest else None,
        "settlement_window": win,
    }


def window_is_contendable(state: dict) -> bool:
    """可争用 = 治权快照已封存、本窗口未入账、且无陈旧窗口电量。"""
    win = state.get("settlement_window") or {}
    return bool(
        win.get("governing_status") == "sealed"
        and float(win.get("formal_mwh_this_window") or 0) == 0
        and float(win.get("stale_formal_mwh") or 0) == 0
    )


def run_race(
    client_factory: Callable[[], ClientLike],
    period_id: int,
    workers: int = 2,
) -> dict:
    """同时发 workers 个正式结算回写请求，返回状态与胜者数量。"""
    barrier = threading.Barrier(workers)
    results: list[dict] = [{} for _ in range(workers)]
    lock = threading.Lock()

    def worker(idx: int) -> None:
        try:
            client = client_factory()
            headers = _login(client)
            barrier.wait(timeout=30)
            resp = client.post(
                "/api/settlements/post_formal",
                headers=headers,
                json={"period_id": period_id},
            )
            body = resp.json() if resp.content else {}
            payload = {"status": resp.status_code, "body": body}
        except Exception as exc:  # 脚本须覆盖异常路
            payload = {"status": -1, "error": repr(exc)}
        with lock:
            results[idx] = payload

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    successes = [r for r in results if r.get("status") == 200]
    return {
        "workers": workers,
        "successes": len(successes),
        "statuses": [r.get("status") for r in results],
        "results": results,
    }


def _httpx_factory(base_url: str) -> Callable[[], ClientLike]:
    import httpx

    def factory() -> ClientLike:
        return httpx.Client(base_url=base_url, timeout=60.0)

    return factory


def _fixture_factory(db_path: str) -> Callable[[], ClientLike]:
    """内存夹具：造 P-0830 一窗已封存未入账，返回共享 TestClient 工厂。"""
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "backend"))
    import db as dbmod

    dbmod.DB_PATH = Path(db_path)
    if dbmod.DB_PATH.exists():
        dbmod.DB_PATH.unlink()
    dbmod.init_db()
    from fastapi.testclient import TestClient
    from app import app

    shared = TestClient(app)
    headers = _login(shared)
    items = shared.get("/api/market/periods", headers=headers).json()["items"]
    pid = next(p["id"] for p in items if p["period_code"] == "P-0830")
    shared.post(f"/api/gates/{pid}/close", headers=headers)
    run = shared.post(
        "/api/clearings/run",
        headers=headers,
        json={"period_id": pid, "run_mode": "formal"},
    ).json()
    shared.post(f"/api/snapshots/{run['snapshot_id']}/seal", headers=headers)

    captured = {"period_id": pid}

    def factory() -> ClientLike:
        return shared

    factory.period_id = captured["period_id"]  # type: ignore[attr-defined]
    return factory


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="", help="现网栈地址；留空走内存夹具")
    parser.add_argument("--period-id", type=int, default=0)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--db", default=DEFAULT_DB, help="内存夹具的库文件")
    parser.add_argument(
        "--pressure", type=int, default=0, help="P6 压迫模式并发数（>110）"
    )
    args = parser.parse_args(argv)
    workers = args.pressure or args.workers

    if args.base_url:
        if not args.period_id:
            parser.error("--base-url 模式须给 --period-id")
        factory = _httpx_factory(args.base_url)
        period_id = args.period_id
    else:
        factory = _fixture_factory(args.db)
        period_id = args.period_id or factory.period_id  # type: ignore[attr-defined]

    probe = factory()
    headers = _login(probe)
    snap = _snapshot_state(probe, headers, period_id)
    print("snapshot_state=" + json.dumps(snap, ensure_ascii=False))
    if not window_is_contendable(snap):
        print(
            "NOT_CONTENDABLE：治权快照未封存/已入账/存在陈旧窗口电量，"
            "不构成「快照结算互斥」争用场景",
            file=sys.stderr,
        )
        return 2

    outcome = run_race(factory, period_id, workers)
    print("successes=" + str(outcome["successes"]))
    print("statuses=" + json.dumps(outcome["statuses"]))
    print("lock_key=" + LOCK_KEY)
    return 0 if outcome["successes"] == 1 else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
