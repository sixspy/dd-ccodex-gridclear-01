"""结算流水：正式须已封存的治权快照；支持草案与升正。

架构取舍（未封存结算写口）：本链路钉死甲路径——治权快照未封存时正式结算
写口整笔拒写并回滚，正式区电量零增、零落库；不启用影子结算草案旁路，也
不混用乙路径。并发段以「快照结算互斥」窗口令牌单胜，败方只留争用痕。
"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from auth import AuthHeader, require_dispatcher
from db import (
    SNAPSHOT_SETTLE_LOCK,
    connect,
    latest_snapshot_for_period,
    now_iso,
    write_audit,
)

router = APIRouter(tags=["settlements"])

SETTLE_LOCK_TTL = 3600


class FormalPostIn(BaseModel):
    period_id: int


class DraftIn(BaseModel):
    period_id: int
    unit_code: str
    energy_mwh: float
    price_yuan_mwh: float


class PromoteIn(BaseModel):
    period_id: int


def _amount(energy: float, price: float) -> float:
    return round(energy * price, 2)


def _window_key(period_id: int, snapshot_id: int) -> str:
    return f"{SNAPSHOT_SETTLE_LOCK}:{period_id}:{snapshot_id}"


def _refuse(
    conn,
    user: str,
    target: str,
    action: str,
    reason: str,
    detail: dict,
    status_code: int = 409,
) -> None:
    """同事务落拒写痕迹后整笔中止，正式区不保留任何半写。"""
    write_audit(conn, user, action, target, {"reason": reason, **detail})
    conn.commit()
    raise HTTPException(status_code, reason)


def _governing_sealed_snapshot(conn, user: str, period_id: int):
    """治权快照 = 该时段最新快照；未封存即整笔拒写（甲路径）。"""
    snap = latest_snapshot_for_period(conn, period_id)
    if not snap:
        _refuse(
            conn,
            user,
            f"period:{period_id}",
            "正式结算拒写",
            "无可对照出清快照，禁止正式结算回写",
            {"governing_snapshot_id": None},
        )
    if snap["snapshot_status"] != "sealed":
        _refuse(
            conn,
            user,
            f"period:{period_id}",
            "正式结算拒写",
            "未封存出清快照，禁止正式结算回写",
            {
                "governing_snapshot_id": snap["id"],
                "snapshot_status": snap["snapshot_status"],
                "sealed_at": snap["sealed_at"],
            },
        )
    return snap


def _claim_settle_window(conn, user: str, period_id: int, snapshot) -> str:
    """抢占「快照结算互斥」窗口令牌；败方只记争用痕，正式区禁写。"""
    key = _window_key(period_id, snapshot["id"])
    holder = conn.execute(
        "SELECT holder, acquired_at, ttl_seconds FROM row_locks WHERE lock_key=?",
        (key,),
    ).fetchone()
    if holder is not None and _lock_expired(holder):
        conn.execute("DELETE FROM row_locks WHERE lock_key=?", (key,))
        write_audit(conn, user, "锁超时接管", key, {"expired_holder": holder["holder"]})
        holder = None
    settled = conn.execute(
        """SELECT COUNT(*) c FROM settlement_entries
           WHERE period_id=? AND snapshot_id=? AND entry_kind='formal'""",
        (period_id, snapshot["id"]),
    ).fetchone()["c"]
    if holder is not None or settled:
        _refuse(
            conn,
            user,
            SNAPSHOT_SETTLE_LOCK,
            "争用失败",
            "快照结算互斥被占用，正式结算位禁写",
            {
                "lock_key": key,
                "holder": holder["holder"] if holder else None,
                "snapshot_id": snapshot["id"],
                "settled_rows": settled,
            },
        )
    conn.execute(
        """INSERT INTO row_locks(lock_key,holder,acquired_at,ttl_seconds)
           VALUES (?,?,?,?)""",
        (key, user, now_iso(), SETTLE_LOCK_TTL),
    )
    write_audit(
        conn,
        user,
        "获取锁",
        key,
        {"purpose": "正式结算回写", "snapshot_id": snapshot["id"]},
    )
    return key


def _lock_expired(row) -> bool:
    from datetime import datetime

    try:
        acquired = datetime.fromisoformat(row["acquired_at"])
    except (TypeError, ValueError):
        return False
    return (datetime.now() - acquired).total_seconds() > int(row["ttl_seconds"] or 0)


def _refuse_stale_windows(conn, user: str, period_id: int, snapshot) -> None:
    """同一时段正式区只容一个封存窗口；陈旧窗口须先冲正，禁止叠加入账。"""
    stale = conn.execute(
        """SELECT COUNT(*) c, COALESCE(SUM(energy_mwh),0) e
           FROM settlement_entries
           WHERE period_id=? AND entry_kind='formal' AND snapshot_id IS NOT ?
           AND snapshot_id IS NOT NULL""",
        (period_id, snapshot["id"]),
    ).fetchone()
    if stale["c"]:
        _refuse(
            conn,
            user,
            f"period:{period_id}",
            "正式结算拒写",
            "正式区已有陈旧封存窗口电量，须先冲正再入账",
            {
                "governing_snapshot_id": snapshot["id"],
                "stale_rows": stale["c"],
                "stale_mwh": stale["e"],
            },
        )


@router.get("/api/settlements/ledger")
def ledger(authorization: AuthHeader):
    from auth import require_user

    require_user(authorization)
    with connect() as conn:
        rows = conn.execute(
            """SELECT se.*, dp.period_code, md.trade_date,
                      cs.snapshot_status, cs.sealed_at, cs.sealed_by
               FROM settlement_entries se
               JOIN delivery_periods dp ON dp.id=se.period_id
               JOIN market_days md ON md.id=dp.market_day_id
               LEFT JOIN clearing_snapshots cs ON cs.id=se.snapshot_id
               ORDER BY se.id DESC LIMIT 200"""
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.post("/api/settlements/draft")
def draft_settlement(body: DraftIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    amt = _amount(body.energy_mwh, body.price_yuan_mwh)
    with connect() as conn:
        if not conn.execute(
            "SELECT id FROM delivery_periods WHERE id=?", (body.period_id,)
        ).fetchone():
            raise HTTPException(404, "交割时段不存在")
        cur = conn.execute(
            """INSERT INTO settlement_entries(period_id,unit_code,energy_mwh,price_yuan_mwh,
               amount_yuan,entry_kind,snapshot_id,created_at,created_by)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                body.period_id,
                body.unit_code,
                body.energy_mwh,
                body.price_yuan_mwh,
                amt,
                "draft",
                None,
                now_iso(),
                user,
            ),
        )
        write_audit(conn, user, "结算草案", f"period:{body.period_id}", {"id": cur.lastrowid})
        conn.commit()
    return {"id": cur.lastrowid, "entry_kind": "draft", "amount_yuan": amt}


@router.post("/api/settlements/promote")
def promote_drafts(body: PromoteIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        sealed = _governing_sealed_snapshot(conn, user, body.period_id)
        _refuse_stale_windows(conn, user, body.period_id, sealed)
        drafts = conn.execute(
            """SELECT id, unit_code, energy_mwh, price_yuan_mwh, amount_yuan
               FROM settlement_entries WHERE period_id=? AND entry_kind='draft'""",
            (body.period_id,),
        ).fetchall()
        if not drafts:
            _refuse(
                conn,
                user,
                f"period:{body.period_id}",
                "草案升正拒写",
                "无可升正草案",
                {"snapshot_id": sealed["id"]},
                status_code=404,
            )
        _claim_settle_window(conn, user, body.period_id, sealed)
        promoted = 0
        for d in drafts:
            conn.execute(
                """UPDATE settlement_entries SET entry_kind='formal', snapshot_id=?, created_by=?
                   WHERE id=?""",
                (sealed["id"], user, d["id"]),
            )
            promoted += 1
        write_audit(
            conn,
            user,
            "草案升正",
            f"period:{body.period_id}",
            {"count": promoted, "snapshot_id": sealed["id"]},
        )
        conn.commit()
    return {"promoted": promoted, "snapshot_id": sealed["id"]}


@router.post("/api/settlements/post_formal")
def post_formal(body: FormalPostIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute(
            "SELECT id FROM delivery_periods WHERE id=?", (body.period_id,)
        ).fetchone():
            raise HTTPException(404, "交割时段不存在")

        sealed = _governing_sealed_snapshot(conn, user, body.period_id)
        detail = json.loads(sealed["detail_json"])
        slices = detail.get("slices") or []
        if not slices:
            _refuse(
                conn,
                user,
                f"period:{body.period_id}",
                "正式结算拒写",
                "封存快照无出清段",
                {"snapshot_id": sealed["id"]},
                status_code=400,
            )

        _refuse_stale_windows(conn, user, body.period_id, sealed)
        _claim_settle_window(conn, user, body.period_id, sealed)

        before = conn.execute(
            """SELECT COUNT(*) c, COALESCE(SUM(energy_mwh),0) e
               FROM settlement_entries WHERE period_id=? AND entry_kind='formal'""",
            (body.period_id,),
        ).fetchone()

        inserted = 0
        for sl in slices:
            energy = float(sl["cleared_mwh"])
            price = float(sealed["marginal_price"])
            conn.execute(
                """INSERT INTO settlement_entries(period_id,unit_code,energy_mwh,price_yuan_mwh,
                   amount_yuan,entry_kind,snapshot_id,created_at,created_by)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    body.period_id,
                    sl["unit_code"],
                    energy,
                    price,
                    _amount(energy, price),
                    "formal",
                    sealed["id"],
                    now_iso(),
                    user,
                ),
            )
            inserted += 1

        after = conn.execute(
            """SELECT COUNT(*) c, COALESCE(SUM(energy_mwh),0) e
               FROM settlement_entries WHERE period_id=? AND entry_kind='formal'""",
            (body.period_id,),
        ).fetchone()

        write_audit(
            conn,
            user,
            "正式结算入账",
            f"period:{body.period_id}",
            {
                "inserted": inserted,
                "snapshot_id": sealed["id"],
                "sealed_at": sealed["sealed_at"],
            },
        )
        conn.commit()

    return {
        "inserted": inserted,
        "formal_rows_before": before["c"],
        "formal_rows_after": after["c"],
        "formal_mwh_before": before["e"],
        "formal_mwh_after": after["e"],
        "snapshot_id": sealed["id"],
        "sealed_at": sealed["sealed_at"],
    }
