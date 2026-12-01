"""乙路径假绿：出清看板不得把草稿快照映成已封存/已结算假绿。

假绿分属不同服务：出清看板（market dashboard）与结算流水（settlement
ledger）各读各的账，必须都落到同封印窗口的账实，禁止在单点把角标改色
就收口。本测只认数据真值，不认颜色。
"""
from __future__ import annotations

from gc_f01_support import (
    dashboard,
    formal_mwh,
    latest_snapshot,
    reproduce_incident,
    snapshots,
)


def test_board_does_not_green_unsealed_window(client, dispatcher, p0830):
    """看板须把封存戳与结算电量同窗对照：治权快照未封存即标不同步。"""
    ctx = reproduce_incident(client, dispatcher, p0830)
    board = dashboard(client, dispatcher, p0830)
    snap = board["latest_snapshot"]
    assert snap is not None
    assert snap["id"] == ctx["snapshot_b"], "看板须映治权快照 B"
    assert snap["snapshot_status"] == "pending_seal", (
        "乙路径假绿：草稿快照被看板映成 " + str(snap["snapshot_status"])
    )
    assert snap["sealed_at"] is None
    assert snap["sealed_by"] is None

    window = board["settlement_window"]
    assert window["governing_snapshot_id"] == ctx["snapshot_b"]
    assert window["governing_status"] == "pending_seal"
    assert window["in_sync"] is False, "草稿窗口被看板映成已结算假绿"
    assert window["sealed_at"] is None
    # 正式区仍留 A 的电量；看板须把它标为陈旧窗口，而非并成当前窗口
    assert round(float(window["stale_formal_mwh"]), 2) == formal_mwh(
        client, dispatcher, p0830
    ), "看板须把陈旧正式电量与当前窗口分开对读"


def test_board_does_not_green_after_rejected_write(client, dispatcher, p0830):
    """拒写后看板与结算册仍须同窗对读一致。"""
    from gc_f01_support import post_formal

    ctx = reproduce_incident(client, dispatcher, p0830)
    assert post_formal(client, dispatcher, p0830).status_code == 409
    board = dashboard(client, dispatcher, p0830)
    window = board["settlement_window"]
    assert window["governing_snapshot_id"] == ctx["snapshot_b"]
    assert window["in_sync"] is False
    assert window["stale_formal_mwh"] == round(
        float(board["formal_settlement_mwh"]), 2
    ), "看板角标不得与正式区账实分叉"


def test_ledger_rows_carry_snapshot_window(client, dispatcher, p0830):
    """结算册正式行须带所落封存戳，草案/陈旧不一概映成已封存。"""
    ctx = reproduce_incident(client, dispatcher, p0830)
    items = client.get("/api/settlements/ledger", headers=dispatcher).json()["items"]
    formal = [
        r for r in items if r["period_id"] == p0830 and r["entry_kind"] == "formal"
    ]
    assert formal
    assert all(r["snapshot_id"] == ctx["snapshot_a"] for r in formal)
    assert all(r["snapshot_status"] == "sealed" for r in formal)
    assert all(r["sealed_at"] for r in formal), "结算册须带封存戳供同窗对照"

    snaps = {s["id"]: s for s in snapshots(client, dispatcher, p0830)}
    assert snaps[ctx["snapshot_b"]]["snapshot_status"] == "pending_seal"
    assert snaps[ctx["snapshot_b"]]["sealed_at"] is None


def test_window_reports_in_sync_after_clean_settlement(client, dispatcher, p0830):
    """封存窗口齐套且单窗入账后，看板须映同窗一致。"""
    from gc_f01_support import close_gate, post_formal, run_formal, seal

    close_gate(client, dispatcher, p0830)
    snap = run_formal(client, dispatcher, p0830)["snapshot_id"]
    seal(client, dispatcher, snap)
    assert post_formal(client, dispatcher, p0830).status_code == 200
    window = dashboard(client, dispatcher, p0830)["settlement_window"]
    assert window["governing_snapshot_id"] == snap
    assert window["governing_status"] == "sealed"
    assert window["in_sync"] is True
    assert window["stale_formal_mwh"] == 0
    assert window["formal_mwh_this_window"] > 0
