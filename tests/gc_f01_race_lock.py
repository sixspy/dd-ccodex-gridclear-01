"""并发：两路抢「快照结算互斥」，败方只记出清锁争用痕，正式结算位禁写。

双成即失败：正式区电量/行数至多由一路推进，另一路必须被锁拒。
"""
from __future__ import annotations

import threading

from gc_f01_support import (
    audit_rows,
    close_gate,
    formal_mwh,
    formal_rows,
    post_formal,
    run_formal,
    seal,
)

LOCK_KEY = "快照结算互斥"


def _two_way_race(client, headers, period_id: int) -> list:
    barrier = threading.Barrier(2)
    responses: list = [None, None]

    def worker(idx: int) -> None:
        barrier.wait(timeout=30)
        responses[idx] = post_formal(client, headers, period_id)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    return responses


def test_race_lock_allows_single_winner(client, dispatcher, p0830):
    close_gate(client, dispatcher, p0830)
    snap = run_formal(client, dispatcher, p0830)["snapshot_id"]
    seal(client, dispatcher, snap)
    before_rows = len(formal_rows(client, dispatcher, p0830))
    before_mwh = formal_mwh(client, dispatcher, p0830)

    responses = _two_way_race(client, dispatcher, p0830)
    statuses = sorted(r.status_code for r in responses if r is not None)
    assert len(statuses) == 2
    assert statuses.count(200) == 1, f"无锁双成：{statuses}"
    assert statuses.count(409) == 1, f"败方应以锁争用拒绝：{statuses}"

    after_rows = len(formal_rows(client, dispatcher, p0830))
    after_mwh = formal_mwh(client, dispatcher, p0830)
    winners = [r for r in responses if r is not None and r.status_code == 200]
    one_pass = winners[0].json()["inserted"]
    assert after_rows - before_rows == one_pass, "推进行数须恰为单路一次"
    assert round(after_mwh - before_mwh, 2) == round(
        float(winners[0].json()["formal_mwh_after"])
        - float(winners[0].json()["formal_mwh_before"]),
        2,
    ), "正式区电量须恰为单路一次"

    traces = [
        a
        for a in audit_rows(client, dispatcher)
        if a["action"] == "争用失败" and a["target"] == LOCK_KEY
    ]
    assert traces, "败方须只记出清锁争用痕"
    assert all(f"period:{p0830}" not in str(a["detail_json"]) or "lock_key" in str(a["detail_json"]) for a in traces)


def test_loser_writes_nothing_to_formal(client, dispatcher, p0830):
    close_gate(client, dispatcher, p0830)
    snap = run_formal(client, dispatcher, p0830)["snapshot_id"]
    seal(client, dispatcher, snap)

    winner = post_formal(client, dispatcher, p0830)
    assert winner.status_code == 200, winner.text
    after_win_mwh = formal_mwh(client, dispatcher, p0830)
    after_win_rows = formal_rows(client, dispatcher, p0830)

    second = post_formal(client, dispatcher, p0830)
    assert second.status_code == 409, "同一封存窗口二路须拒写"
    assert formal_mwh(client, dispatcher, p0830) == after_win_mwh, "败方正式位禁写"
    assert formal_rows(client, dispatcher, p0830) == after_win_rows

    lock_rows = client.get("/api/locks", headers=dispatcher).json()["items"]
    assert all(r["lock_key"] != LOCK_KEY or r["holder"] == "dispatcher" for r in lock_rows)
