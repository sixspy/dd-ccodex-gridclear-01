"""甲路径：未封存快照闯入结算写口须整笔拒写、零落正式区。

事故夹具：时段P-0830 快照 A 已封存并已回写；随后再跑正式出清产生快照 B
（pending_seal）。此时时段的最新/治权快照是未封存的 B，正式结算写口不得
再借 A 的封存状态放行——正式区电量与行数必须零增，且拒写痕迹可复核。
"""
from __future__ import annotations

import pytest

from gc_f01_support import (
    audit_rows,
    dashboard,
    formal_mwh,
    formal_rows,
    latest_snapshot,
    post_formal,
    reproduce_incident,
)


def test_incident_fixture_reproduced(client, dispatcher, p0830, incident):
    """按夹具 incident_gc_f01_snapshot_draft_formal.json 逐步复现事故。"""
    from gc_f01_support import close_gate, dashboard, formal_mwh, formal_rows, run_formal, seal

    assert incident["period_code"] == "P-0830"
    snaps: dict[str, int] = {}
    for step in incident["sequence"]:
        action = step["step"]
        if action == "close_gate":
            close_gate(client, dispatcher, p0830)
        elif action == "run_formal":
            snaps[step["snapshot"]] = run_formal(client, dispatcher, p0830)["snapshot_id"]
        elif action == "seal":
            seal(client, dispatcher, snaps[step["snapshot"]])
        elif action == "post_formal":
            resp = post_formal(client, dispatcher, p0830)
            assert resp.status_code == 200, resp.text
        elif action == "run_formal_again":
            snaps[step["snapshot"]] = run_formal(client, dispatcher, p0830)["snapshot_id"]
        else:  # pragma: no cover
            raise AssertionError(f"夹具含未知步骤 {action}")

    expected = incident["expected"]
    b = latest_snapshot(client, dispatcher, p0830)
    assert b["id"] == snaps["B"], "治权快照须为后跑的 B"

    before_mwh = formal_mwh(client, dispatcher, p0830)
    before_rows = formal_rows(client, dispatcher, p0830)
    resp = post_formal(client, dispatcher, p0830)
    assert resp.status_code == expected["post_formal_again_status"], resp.text
    assert formal_mwh(client, dispatcher, p0830) == before_mwh + expected["formal_mwh_increase"]
    assert len(formal_rows(client, dispatcher, p0830)) == len(before_rows) + expected["formal_rows_increase"]
    if expected["board_must_not_report_sealed"]:
        assert dashboard(client, dispatcher, p0830)["latest_snapshot"]["snapshot_status"] != "sealed"


def test_unsealed_snapshot_cannot_back_fill_formal_settlement(
    client, dispatcher, p0830, incident
):
    ctx = reproduce_incident(client, dispatcher, p0830)
    b = latest_snapshot(client, dispatcher, p0830)
    assert b["id"] == ctx["snapshot_b"]
    assert b["snapshot_status"] == "pending_seal", "事故前提：B 未封存"

    rows_before = formal_rows(client, dispatcher, p0830)
    mwh_before = formal_mwh(client, dispatcher, p0830)
    assert mwh_before > 0, "事故前提：A 的正式电量已落"

    resp = post_formal(client, dispatcher, p0830)
    assert resp.status_code == 409, (
        "甲路径：治权快照未封存时正式结算写口须整笔拒写，实际 "
        f"{resp.status_code} {resp.text}"
    )

    assert formal_mwh(client, dispatcher, p0830) == mwh_before, "正式区电量须零增"
    assert formal_rows(client, dispatcher, p0830) == rows_before, "正式区零落库"

    board = dashboard(client, dispatcher, p0830)
    assert board["formal_settlement_mwh"] == mwh_before
    assert board["latest_snapshot"]["snapshot_status"] != "sealed", (
        "看板不得把草稿快照映成已封存"
    )


def test_rejected_write_leaves_reviewable_trace(client, dispatcher, p0830):
    reproduce_incident(client, dispatcher, p0830)
    resp = post_formal(client, dispatcher, p0830)
    assert resp.status_code == 409

    traces = [
        a
        for a in audit_rows(client, dispatcher)
        if a["action"] in {"正式结算拒写", "结算拒写"}
        and a["target"] == f"period:{p0830}"
    ]
    assert traces, "同事务拒写痕迹须落审计，值班可复核"
    detail = traces[0]["detail_json"] or ""
    assert "snapshot" in detail or "快照" in detail


def test_sealed_window_allows_one_formal_write(client, dispatcher, p0830):
    """对照：封存齐套后仍可正常回写且电量随封存快照走。"""
    from gc_f01_support import close_gate, run_formal, seal, snapshots

    close_gate(client, dispatcher, p0830)
    snap = run_formal(client, dispatcher, p0830)["snapshot_id"]
    seal(client, dispatcher, snap)
    before = formal_mwh(client, dispatcher, p0830)
    resp = post_formal(client, dispatcher, p0830)
    assert resp.status_code == 200, resp.text
    assert formal_mwh(client, dispatcher, p0830) > before
    sealed_ids = {s["id"] for s in snapshots(client, dispatcher, p0830) if s["snapshot_status"] == "sealed"}
    assert all(r["snapshot_id"] in sealed_ids for r in formal_rows(client, dispatcher, p0830))


def test_empty_promote_does_not_poison_settle_window(client, dispatcher, p0830):
    """无草案的升正失败不得占走「快照结算互斥」，随后正式回写仍可成。"""
    from gc_f01_support import close_gate, run_formal, seal

    close_gate(client, dispatcher, p0830)
    snap = run_formal(client, dispatcher, p0830)["snapshot_id"]
    seal(client, dispatcher, snap)
    empty = client.post(
        "/api/settlements/promote", headers=dispatcher, json={"period_id": p0830}
    )
    assert empty.status_code == 404
    ok = post_formal(client, dispatcher, p0830)
    assert ok.status_code == 200, "空升正不得毒化互斥窗口: " + ok.text
