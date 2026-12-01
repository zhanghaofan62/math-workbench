# -*- coding: utf-8 -*-
'Offline workbench.'

from __future__ import annotations

import datetime as dt
import os
import sqlite3
import threading
from pathlib import Path

BANK_ROOT = Path(__file__).resolve().parents[1]
DB_PATH = BANK_ROOT / "math_question_bank.db"

BEIJING = dt.timezone(dt.timedelta(hours=8))
ASSET_BASE = "/static/coin-rewards"
# 老师端兑换记录的默认链接（推送正文用）。取不到公网入口时退回线上地址。

SOURCE_LABELS = {
    "written_upload": "作业上传完成",
    "selection_homework": "选填作业完成",
    "daily_dungeon": "每日闯关完成",
    "summoner": "圣谱召唤师完成",
}

PRIZES = [
    {
        "key": "police",
        "name": "警车系列",
        "unit": "款",
        "need": 3,
        "total": 8,
        "hero": "mecha.jpg",
        "hero_title": "八款合一 · 巨型战车",
        "hero_note": "8 款警车全部兑换后，可以合成这一辆",
        "parts": [
            {"key": str(index), "name": f"警车 {index}", "image": f"police-{index}.jpg"}
            for index in range(1, 9)
        ],
    },
    {
        "key": "train",
        "name": "甜品火车",
        "unit": "节",
        "need": 4,
        "total": 6,
        "hero": "train.jpg",
        "hero_title": "六节连成 · 甜品小火车",
        "hero_note": "冰淇淋 → 鲜花 → 糖果 → 咖啡 → 汉堡 → 面包，一节一节连起来",
        "parts": [
            {"key": "icecream", "name": "冰淇淋店", "image": "shop-1.jpg"},
            {"key": "flowers", "name": "鲜花店", "image": "shop-2.jpg"},
            {"key": "candy", "name": "糖果店", "image": "shop-3.jpg"},
            {"key": "coffee", "name": "咖啡店", "image": "shop-4.jpg"},
            {"key": "burger", "name": "汉堡店", "image": "shop-5.jpg"},
            {"key": "bread", "name": "面包店", "image": "shop-6.jpg"},
        ],
    },
]
PRIZE_MAP = {prize["key"]: prize for prize in PRIZES}
PART_MAP = {
    (prize["key"], part["key"]): part for prize in PRIZES for part in prize["parts"]
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS student_coin_ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  student_id INTEGER NOT NULL,
  source TEXT NOT NULL,
  ref TEXT NOT NULL DEFAULT '',
  amount INTEGER NOT NULL DEFAULT 1,
  seen_at TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_coin_ledger_unique
  ON student_coin_ledger(student_id, source, ref);
CREATE INDEX IF NOT EXISTS idx_coin_ledger_student
  ON student_coin_ledger(student_id, id);

CREATE TABLE IF NOT EXISTS student_prize_progress (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  student_id INTEGER NOT NULL,
  prize TEXT NOT NULL,
  part TEXT NOT NULL,
  progress INTEGER NOT NULL DEFAULT 0,
  redeemed_at TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_prize_progress_unique
  ON student_prize_progress(student_id, prize, part);

CREATE TABLE IF NOT EXISTS student_prize_redemptions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  student_id INTEGER NOT NULL,
  prize TEXT NOT NULL,
  part TEXT NOT NULL,
  prize_name TEXT NOT NULL DEFAULT '',
  part_name TEXT NOT NULL DEFAULT '',
  pushed INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_prize_redemptions_time
  ON student_prize_redemptions(id);
CREATE INDEX IF NOT EXISTS idx_prize_redemptions_student
  ON student_prize_redemptions(student_id, id);
"""

_SCHEMA_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# 基础
# ---------------------------------------------------------------------------


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=15000")
    return conn


def now_text() -> str:
    return dt.datetime.now(BEIJING).strftime("%Y-%m-%d %H:%M:%S")


def ensure_schema() -> None:
    with _SCHEMA_LOCK:
        conn = _conn()
        try:
            conn.executescript(SCHEMA)
            conn.commit()
        finally:
            conn.close()


def _balance_conn(conn: sqlite3.Connection, student_id: int) -> int:
    earned = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM student_coin_ledger WHERE student_id=?",
        (int(student_id),),
    ).fetchone()[0]
    spent = conn.execute(
        "SELECT COALESCE(SUM(progress), 0) FROM student_prize_progress WHERE student_id=?",
        (int(student_id),),
    ).fetchone()[0]
    return int(earned or 0) - int(spent or 0)


def balance(student_id: int) -> int:
    if int(student_id or 0) <= 0:
        return 0
    ensure_schema()
    conn = _conn()
    try:
        return _balance_conn(conn, int(student_id))
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 发币
# ---------------------------------------------------------------------------


def award(student_id: int, source: str, ref: str = "", amount: int = 1) -> bool:
    """记一笔硬币。同一 ``(学生, 来源, 引用)`` 只记一次，重复调用返回 False。"""

    sid = int(student_id or 0)
    if sid <= 0:
        return False
    key = str(source or "").strip()
    if not key:
        raise ValueError("缺少硬币来源")
    count = int(amount or 1)
    if count <= 0:
        return False
    ensure_schema()
    conn = _conn()
    try:
        cursor = conn.execute(
            "INSERT OR IGNORE INTO student_coin_ledger"
            "(student_id, source, ref, amount, seen_at, created_at) VALUES(?,?,?,?,?,?)",
            (sid, key, str(ref or ""), count, "", now_text()),
        )
        conn.commit()
        return bool(cursor.rowcount)
    finally:
        conn.close()


def upload_coin_ref(homework_id: int, day: int = 0) -> str:
    """每次上传的幂等键：分天作业按天记，普通作业整份记一次。

    老师口径（2026-12-01）：「分天完成的作业学生一次传不完，只要他每天坚持传，
    就要给硬币；照片没认全（拍歪、阴影、漏拍）也照发。」所以发币不再看
    ``photo_state.complete``（那要求 AI 把每一题都认出来），只认「这一次上传」：

    - 普通作业 ``ref = "<作业 id>"``——放作业 1 枚，补拍 / 重传不再发；
    - 分天作业 ``ref = "<作业 id>-d<天>"``——每完成一天 1 枚。
    """

    hid = int(homework_id or 0)
    day_value = int(day or 0)
    return f"{hid}-d{day_value}" if day_value > 0 else str(hid)


def award_written_upload(homework_id: int, day: int = 0) -> bool:
    """学生传了一次作业照片：给它所属学生发 1 枚。未绑定学生直接跳过。

    不要求 AI 认全、不要求整份传完——只要这一次上传落了盘就发。同一份作业
    （分天作业的同一个「天」）靠唯一键幂等，补拍 / 重传 / 重新识别不会叠加。
    """

    hid = int(homework_id or 0)
    if hid <= 0:
        return False
    student_id = _homework_student_id(hid)
    if student_id <= 0:
        return False
    return award(student_id, "written_upload", upload_coin_ref(hid, day))


def award_selection_homework(submission_id: int) -> bool:
    """选填作业（模块七第二个选项卡 / 一模选填）批改完成：发 1 枚。

    老师口径（2026-12-01）：「选填也可能发硬币」。``homework_submissions.status``
    变成 ``completed`` 时调用；同一份提交靠唯一键幂等，老师改判/重交不会重复发。
    """

    sid = int(submission_id or 0)
    if sid <= 0:
        return False
    student_id = _selection_student_id(sid)
    if student_id <= 0:
        return False
    return award(student_id, "selection_homework", str(sid))


def _selection_student_id(submission_id: int) -> int:
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT student_id FROM homework_submissions WHERE id=?", (int(submission_id),)
        ).fetchone()
    except sqlite3.Error:
        return 0
    finally:
        conn.close()
    return int(row["student_id"] or 0) if row else 0


def award_daily(student_id: int, day: str) -> bool:
    return award(student_id, "daily_dungeon", str(day or "").strip())


def award_summoner(student_id: int, day: str) -> bool:
    return award(student_id, "summoner", str(day or "").strip())


def _homework_student_id(homework_id: int) -> int:
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT student_id FROM written_homeworks WHERE id=?", (int(homework_id),)
        ).fetchone()
    except sqlite3.Error:
        return 0
    finally:
        conn.close()
    return int(row["student_id"] or 0) if row else 0


def _student_name(student_id: int) -> str:
    """学生姓名：优先 students 表，退化作答作业里记的姓名。"""

    if int(student_id or 0) <= 0:
        return ""
    conn = _conn()
    try:
        try:
            row = conn.execute(
                "SELECT name FROM students WHERE id=?", (int(student_id),)
            ).fetchone()
            if row and str(row["name"] or "").strip():
                return str(row["name"]).strip()
        except sqlite3.Error:
            pass
        try:
            row = conn.execute(
                "SELECT student_name FROM written_homeworks"
                " WHERE student_id=? AND student_name<>'' ORDER BY id DESC LIMIT 1",
                (int(student_id),),
            ).fetchone()
            if row and str(row["student_name"] or "").strip():
                return str(row["student_name"]).strip()
        except sqlite3.Error:
            pass
    finally:
        conn.close()
    return ""


# ---------------------------------------------------------------------------
# 未读提示
# ---------------------------------------------------------------------------


def unseen(student_id: int, limit: int = 20) -> list[dict]:
    sid = int(student_id or 0)
    if sid <= 0:
        return []
    ensure_schema()
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT id, source, ref, amount, created_at FROM student_coin_ledger"
            " WHERE student_id=? AND seen_at='' ORDER BY id ASC LIMIT ?",
            (sid, max(1, int(limit))),
        ).fetchall()
    finally:
        conn.close()
    return [
        {
            "id": int(row["id"]),
            "source": str(row["source"] or ""),
            "ref": str(row["ref"] or ""),
            "label": SOURCE_LABELS.get(str(row["source"] or ""), "获得硬币"),
            "amount": int(row["amount"] or 1),
            "at": str(row["created_at"] or ""),
        }
        for row in rows
    ]


def mark_seen(student_id: int, ids: list | None = None) -> int:
    """把硬币流水标记成「已在学生端提示过」；不传 ids 就是全部。"""

    sid = int(student_id or 0)
    if sid <= 0:
        return 0
    ensure_schema()
    conn = _conn()
    try:
        if ids:
            values = [int(value) for value in ids]
            placeholders = ",".join("?" for _ in values)
            cursor = conn.execute(
                f"UPDATE student_coin_ledger SET seen_at=?"
                f" WHERE student_id=? AND seen_at='' AND id IN ({placeholders})",
                (now_text(), sid, *values),
            )
        else:
            cursor = conn.execute(
                "UPDATE student_coin_ledger SET seen_at=? WHERE student_id=? AND seen_at=''",
                (now_text(), sid),
            )
        conn.commit()
        return int(cursor.rowcount or 0)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 奖品状态
# ---------------------------------------------------------------------------


def _progress_rows(conn: sqlite3.Connection, student_id: int) -> dict[tuple[str, str], dict]:
    rows = conn.execute(
        "SELECT prize, part, progress, redeemed_at FROM student_prize_progress WHERE student_id=?",
        (int(student_id),),
    ).fetchall()
    return {
        (str(row["prize"]), str(row["part"])): {
            "progress": int(row["progress"] or 0),
            "redeemed_at": str(row["redeemed_at"] or ""),
        }
        for row in rows
    }


def _build_prizes(progress: dict, asset_base: str) -> list[dict]:
    result = []
    for prize in PRIZES:
        parts = []
        redeemed = 0
        lit = 0
        for part in prize["parts"]:
            state = progress.get((prize["key"], part["key"])) or {}
            done = int(state.get("progress") or 0)
            is_redeemed = bool(state.get("redeemed_at"))
            if is_redeemed:
                redeemed += 1
            if done >= int(prize["need"]):
                lit += 1
            parts.append(
                {
                    "key": part["key"],
                    "name": part["name"],
                    "image": part["image"],
                    "progress": min(done, int(prize["need"])),
                    "need": int(prize["need"]),
                    "redeemed": is_redeemed,
                    "redeemed_at": str(state.get("redeemed_at") or ""),
                }
            )
        result.append(
            {
                "key": prize["key"],
                "name": prize["name"],
                "unit": prize["unit"],
                "need": int(prize["need"]),
                "total": int(prize["total"]),
                "hero": prize["hero"],
                "hero_title": prize["hero_title"],
                "hero_note": prize["hero_note"],
                "redeemed": redeemed,
                "lit": lit,
                "unlocked": redeemed >= int(prize["total"]),
                "parts": parts,
            }
        )
    return result


def rewards_payload(
    student_id: int, student_name: str = "", asset_base: str = ASSET_BASE
) -> dict:
    """学生端奖品面板的完整状态；未绑定学生返回 ``available: false``。"""

    sid = int(student_id or 0)
    if sid <= 0:
        return {"available": False, "coins": 0, "prizes": [], "unseen": []}
    ensure_schema()
    conn = _conn()
    try:
        earned = conn.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM student_coin_ledger WHERE student_id=?",
            (sid,),
        ).fetchone()[0]
        coins = _balance_conn(conn, sid)
        progress = _progress_rows(conn, sid)
    finally:
        conn.close()
    prizes = _build_prizes(progress, asset_base)
    spent = int(earned or 0) - int(coins or 0)
    return {
        "available": True,
        "student": {"id": sid, "name": student_name or _student_name(sid)},
        "coins": int(coins),
        "earned": int(earned or 0),
        "spent": max(0, spent),
        "asset_base": asset_base,
        "prizes": prizes,
        "unseen": unseen(sid),
    }


# ---------------------------------------------------------------------------
# 投币 / 兑换
# ---------------------------------------------------------------------------


def _part_of(prize_key: str, part_key: str) -> tuple[dict, dict]:
    prize = PRIZE_MAP.get(str(prize_key or ""))
    if prize is None:
        raise ValueError("没有这个奖品")
    part = PART_MAP.get((prize["key"], str(part_key or "")))
    if part is None:
        raise ValueError(f"「{prize['name']}」里没有这一款")
    return prize, part


def invest(student_id: int, prize_key: str, part_key: str) -> dict:
    """投 1 枚硬币到某一款。余额不足 / 已攒满 / 已兑换都返回可读的 ValueError。"""

    sid = int(student_id or 0)
    if sid <= 0:
        raise ValueError("这份作业没有绑定学生，暂时不能攒奖品")
    prize, part = _part_of(prize_key, part_key)
    need = int(prize["need"])
    ensure_schema()
    conn = _conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT progress, redeemed_at FROM student_prize_progress"
            " WHERE student_id=? AND prize=? AND part=?",
            (sid, prize["key"], part["key"]),
        ).fetchone()
        progress = int(row["progress"] or 0) if row else 0
        if row and str(row["redeemed_at"] or ""):
            raise ValueError("这一款已经兑换过了")
        if progress >= need:
            raise ValueError("这一款已经攒满了，点「兑换」就行")
        if _balance_conn(conn, sid) <= 0:
            raise ValueError("还没有硬币，先完成今天的作业上传吧")
        stamp = now_text()
        if row is None:
            conn.execute(
                "INSERT INTO student_prize_progress"
                "(student_id, prize, part, progress, redeemed_at, updated_at)"
                " VALUES(?,?,?,?,?,?)",
                (sid, prize["key"], part["key"], 1, "", stamp),
            )
        else:
            conn.execute(
                "UPDATE student_prize_progress SET progress=progress+1, updated_at=?"
                " WHERE student_id=? AND prize=? AND part=?",
                (stamp, sid, prize["key"], part["key"]),
            )
        coins = _balance_conn(conn, sid)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {
        "ok": True,
        "coins": int(coins),
        "progress": progress + 1,
        "need": need,
        "prize": prize["key"],
        "part": part["key"],
        "full": progress + 1 >= need,
    }


def redeem(student_id: int, prize_key: str, part_key: str, student_name: str = "") -> dict:
    """申请兑换：只把进度通知给老师，实物线下发。"""

    sid = int(student_id or 0)
    if sid <= 0:
        raise ValueError("这份作业没有绑定学生，暂时不能兑换")
    prize, part = _part_of(prize_key, part_key)
    need = int(prize["need"])
    total = int(prize["total"])
    ensure_schema()
    conn = _conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT progress, redeemed_at FROM student_prize_progress"
            " WHERE student_id=? AND prize=? AND part=?",
            (sid, prize["key"], part["key"]),
        ).fetchone()
        progress = int(row["progress"] or 0) if row else 0
        if row and str(row["redeemed_at"] or ""):
            raise ValueError("这一款已经兑换过了，老师会安排发放")
        if progress < need:
            raise ValueError(f"还没攒满：{progress}/{need} 枚")
        stamp = now_text()
        conn.execute(
            "UPDATE student_prize_progress SET redeemed_at=?, updated_at=?"
            " WHERE student_id=? AND prize=? AND part=?",
            (stamp, stamp, sid, prize["key"], part["key"]),
        )
        cursor = conn.execute(
            "INSERT INTO student_prize_redemptions"
            "(student_id, prize, part, prize_name, part_name, pushed, created_at)"
            " VALUES(?,?,?,?,?,0,?)",
            (sid, prize["key"], part["key"], prize["name"], part["name"], stamp),
        )
        redemption_id = int(cursor.lastrowid or 0)
        redeemed_count = conn.execute(
            "SELECT COUNT(*) FROM student_prize_progress"
            " WHERE student_id=? AND prize=? AND redeemed_at<>''",
            (sid, prize["key"]),
        ).fetchone()[0]
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return {
        "ok": True,
        "message": "兑换已记录，老师可在本地查看",
        "prize": prize["key"],
        "part": part["key"],
        "redeemed": int(redeemed_count or 0),
        "total": total,
        "unlocked": int(redeemed_count or 0) >= total,
    }


def redemptions(student_ids: set | None = None, limit: int = 200) -> list[dict]:
    """兑换记录，按时间倒序。``student_ids`` 为 None 表示全部；空集合表示没有权限看。"""

    ensure_schema()
    conn = _conn()
    try:
        sql = (
            "SELECT id, student_id, prize, part, prize_name, part_name, pushed, created_at"
            " FROM student_prize_redemptions"
        )
        params: list = []
        if student_ids is not None:
            ids = sorted({int(value) for value in student_ids})
            if not ids:
                return []
            sql += f" WHERE student_id IN ({','.join('?' for _ in ids)})"
            params.extend(ids)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(int(limit or 200), 500)))
        rows = conn.execute(sql, params).fetchall()
        names = _names_for(conn, {int(row["student_id"] or 0) for row in rows})
    finally:
        conn.close()
    items = []
    for row in rows:
        sid = int(row["student_id"] or 0)
        part_key = str(row["part"] or "")
        prize = PRIZE_MAP.get(str(row["prize"] or "")) or {}
        part = PART_MAP.get((str(row["prize"] or ""), part_key)) or {}
        items.append(
            {
                "id": int(row["id"]),
                "student_id": sid,
                "student_name": names.get(sid, "") or f"学生{sid}",
                "prize": str(row["prize"] or ""),
                "part": part_key,
                "prize_name": str(row["prize_name"] or prize.get("name") or ""),
                "part_name": str(row["part_name"] or part.get("name") or ""),
                "pushed": int(row["pushed"] or 0),
                "created_at": str(row["created_at"] or ""),
            }
        )
    return items


def _names_for(conn: sqlite3.Connection, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    try:
        rows = conn.execute(
            f"SELECT id, name FROM students WHERE id IN ({placeholders})", tuple(ids)
        ).fetchall()
    except sqlite3.Error:
        return {}
    return {int(row["id"]): str(row["name"] or "") for row in rows}


# ---------------------------------------------------------------------------
# 老师端奖励总览
# ---------------------------------------------------------------------------


def overview(student_ids: set | None = None, *, limit: int = 500) -> dict:
    'overview.'

    ensure_schema()
    conn = _conn()
    try:
        # 只统计真正参与过（有硬币或有进度）的学生，避免把全班都列成 0
        ids = set()
        for row in conn.execute("SELECT DISTINCT student_id FROM student_coin_ledger"):
            ids.add(int(row["student_id"] or 0))
        for row in conn.execute("SELECT DISTINCT student_id FROM student_prize_progress"):
            ids.add(int(row["student_id"] or 0))
        if student_ids is not None:
            ids &= {int(value) for value in student_ids}
        ids.discard(0)
        ordered = sorted(ids)
        if not ordered:
            return {
                "students": [],
                "totals": {"students": 0, "coins": 0, "earned": 0, "spent": 0, "redeemed": 0},
                "asset_base": ASSET_BASE,
            }
        placeholders = ",".join("?" for _ in ordered)
        names = _names_for(conn, set(ordered))
        # 发币：总额 + 按来源拆开 + 最近一条
        earned: dict[int, int] = {}
        sources: dict[int, dict] = {}
        last: dict[int, dict] = {}
        for row in conn.execute(
            "SELECT student_id, source, amount, created_at FROM student_coin_ledger"
            f" WHERE student_id IN ({placeholders}) ORDER BY id ASC",
            tuple(ordered),
        ):
            sid = int(row["student_id"] or 0)
            amount = int(row["amount"] or 0)
            earned[sid] = earned.get(sid, 0) + amount
            bucket = sources.setdefault(
                sid, {key: 0 for key in SOURCE_LABELS}
            )
            key = str(row["source"] or "")
            bucket[key] = bucket.get(key, 0) + amount
            last[sid] = {
                "source": key,
                "label": SOURCE_LABELS.get(key, "获得硬币"),
                "at": str(row["created_at"] or ""),
            }
        # 进度：按学生聚合
        progress_by: dict[int, dict] = {}
        for row in conn.execute(
            "SELECT student_id, prize, part, progress, redeemed_at FROM student_prize_progress"
            f" WHERE student_id IN ({placeholders})",
            tuple(ordered),
        ):
            sid = int(row["student_id"] or 0)
            progress_by.setdefault(sid, {})[(str(row["prize"]), str(row["part"]))] = {
                "progress": int(row["progress"] or 0),
                "redeemed_at": str(row["redeemed_at"] or ""),
            }
    finally:
        conn.close()

    students = []
    total_coins = total_earned = total_spent = total_redeemed = 0
    for sid in ordered:
        progress = progress_by.get(sid, {})
        prizes = _build_prizes(progress, ASSET_BASE)
        spent = sum(int(item["progress"]) for item in progress.values())
        earned_value = int(earned.get(sid, 0))
        redeemed = sum(int(prize["redeemed"]) for prize in prizes)
        lit = sum(int(prize["lit"]) for prize in prizes)
        coins = earned_value - spent
        total_coins += coins
        total_earned += earned_value
        total_spent += spent
        total_redeemed += redeemed
        students.append(
            {
                "student_id": sid,
                "student_name": names.get(sid, "") or f"学生{sid}",
                "coins": coins,
                "earned": earned_value,
                "spent": spent,
                "lit": lit,
                "redeemed": redeemed,
                "sources": sources.get(sid, {key: 0 for key in SOURCE_LABELS}),
                "last_source": (last.get(sid) or {}).get("label", ""),
                "last_at": (last.get(sid) or {}).get("at", ""),
                "prizes": prizes,
            }
        )
    students.sort(key=lambda item: (item["coins"], item["redeemed"], item["student_id"]), reverse=True)
    return {
        "students": students[: max(1, int(limit or 500))],
        "totals": {
            "students": len(students),
            "coins": total_coins,
            "earned": total_earned,
            "spent": total_spent,
            "redeemed": total_redeemed,
        },
        "asset_base": ASSET_BASE,
    }
