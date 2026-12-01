"""补钉：同一时段正式区只容一个封存窗口，陈旧窗口须先冲正。"""
from __future__ import annotations

from gc_f01_support import (
    close_gate,
    formal_mwh,
    formal_rows,
    post_formal,
    run_formal,
    seal,
)


def test_stale_window_cannot_stack_new_sealed_snapshot(client, dispatcher, p0830):
    close_gate(client, dispatcher, p0830)
    snap_a = run_formal(client, dispatcher, p0830)["snapshot_id"]
    seal(client, dispatcher, snap_a)
    assert post_formal(client, dispatcher, p0830).status_code == 200

    snap_b = run_formal(client, dispatcher, p0830)["snapshot_id"]
    seal(client, dispatcher, snap_b)
    mwh_before = formal_mwh(client, dispatcher, p0830)
    rows_before = formal_rows(client, dispatcher, p0830)

    resp = post_formal(client, dispatcher, p0830)
    assert resp.status_code == 409, "陈旧窗口叠加须拒写，实际 " + str(resp.status_code)
    assert formal_mwh(client, dispatcher, p0830) == mwh_before
    assert formal_rows(client, dispatcher, p0830) == rows_before
    assert all(r["snapshot_id"] == snap_a for r in rows_before), "正式区仍只挂 A 窗口"
