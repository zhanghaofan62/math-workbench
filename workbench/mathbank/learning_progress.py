# -*- coding: utf-8 -*-
"""学生数学学习进度（学到哪一章）的读写与章节坐标工具。

进度落在 ``students.extra_json["learning_progress"]``，不新建表、不升 schema：

    {"grade": 6, "semester": "上", "chapter_no": 3,
     "chapter": "第3章 一元一次方程",
     "updated_at": "2026-11-17T12:00:00Z", "source": "stage_task"}

两个用处：

- 阶段测试建码时由老师选定「学到第几章」，作为本次测试的选题上限；
- 模块七出题（``grade_ceiling``）在年级上限之上再收一道章节上限，避免出到没学过的章。

两条硬规则（不要放宽）：

1. **章号只在本册内比较**。六上第 1–4 章、六下第 5–9 章，章名由
   ``xkw_node_locations`` 的 confirmed 行给出，直接读「第N章」里的 N；
   不做跨册连续性假设（教材换版时跨册编号可能不连续）。
2. **没有章号的节点在设了上限时一律排除**（fail-closed）。「五四衔接章节」
   这类兜底节点不参与，也不猜它属于哪一章。

写入必须能对上 confirmed 章节位置：老师从下拉里选的章号一定来自
:func:`available_chapters`，所以校验失败说明请求被篡改或大纲刚变过，
此时拒绝写入（400），不静默接受。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.orm import Session

from mathbank.database import get_db
from mathbank.question_grade import grade_book_text
from mathbank.xkw_diagnosis import parse_chapter_no
from mathbank.xkw_diagnosis_api import _auth

PROGRESS_KEY = "learning_progress"
GRADE_NUMERALS = {1: "一", 2: "二", 3: "三", 4: "四", 5: "五",
                  6: "六", 7: "七", 8: "八", 9: "九"}

def teacher_grade_text(student_grade: Any) -> tuple[int, str]:
    """学生档案里的「初二上 / 七年级下册」→ (7, "上")；读不出返回 (0, "")。"""

    from mathbank.question_grade import grade_level

    level = grade_level(str(student_grade or ""))
    if level is None:
        return 0, ""
    base = int(level)
    return base, ("下" if level > base else "上")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_progress_from_json(extra_json: Any) -> Optional[dict]:
    """从 ``students.extra_json`` 原文里取进度；坏 JSON 或空值都返回 None。"""

    try:
        payload = json.loads(extra_json or "{}")
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    value = payload.get(PROGRESS_KEY)
    if not isinstance(value, dict):
        return None
    chapter_no = parse_chapter_no(value.get("chapter")) if value.get("chapter") else value.get("chapter_no")
    try:
        grade = int(value.get("grade") or 0)
        chapter_no = int(chapter_no or 0)
    except (TypeError, ValueError):
        return None
    if grade <= 0 or chapter_no <= 0:
        return None
    return {
        "grade": grade,
        "semester": "下" if str(value.get("semester")) == "下" else "上",
        "chapter_no": chapter_no,
        "chapter": str(value.get("chapter") or f"第{chapter_no}章"),
        "updated_at": str(value.get("updated_at") or ""),
        "source": str(value.get("source") or ""),
    }


def read_progress(db: Session, student_id: int) -> Optional[dict]:
    """按学生 id 读进度（Session 版，供题库内部调用）。"""

    try:
        sid = int(student_id or 0)
    except (TypeError, ValueError):
        return None
    if sid <= 0:
        return None
    row = db.execute(text("SELECT extra_json FROM students WHERE id=:sid"), {"sid": sid}).fetchone()
    if not row:
        return None
    return read_progress_from_json(row[0])


def available_chapters(db: Session, grade: int, semester: str) -> list[dict]:
    """某一册的 confirmed 章节（章号、章名、知识点数、题数），按章号排序。

    数据源与 BKT 选题完全相同（``xkw_node_locations`` 最新修订 + ``xkw_question_label_revisions``），
    所以「下拉里能选的章」就是「题池里能出的章」。
    """

    try:
        number = int(grade)
    except (TypeError, ValueError):
        return []
    numeral = GRADE_NUMERALS.get(number)
    if not numeral:
        return []
    term = "下册" if str(semester) == "下" else "上册"
    revision_row = db.execute(
        text("SELECT revision FROM xkw_node_locations ORDER BY revision DESC LIMIT 1")
    ).fetchone()
    if not revision_row:
        return []
    rows = db.execute(
        text(
            "SELECT l.chapter, COUNT(DISTINCT l.node_id) AS node_count,"
            "       COUNT(DISTINCT q.question_id) AS question_count"
            "  FROM xkw_node_locations l"
            "  LEFT JOIN xkw_question_label_revisions q ON q.node_id = l.node_id"
            " WHERE l.revision = :revision AND l.status = 'confirmed'"
            "   AND l.grade = :grade AND l.term = :term"
            " GROUP BY l.chapter"
        ),
        {"revision": revision_row[0], "grade": f"{numeral}年级", "term": term},
    ).fetchall()
    deliver: list[dict] = []
    for chapter, node_count, question_count in rows:
        chapter_no = parse_chapter_no(chapter)
        if chapter_no is None:
            continue
        deliver.append({
            "chapter_no": chapter_no,
            "chapter": str(chapter),
            "node_count": int(node_count or 0),
            "question_count": int(question_count or 0),
        })
    deliver.sort(key=lambda item: item["chapter_no"])
    return deliver


def normalize_progress_payload(payload: Any) -> dict:
    """校验并规范化写入载荷；任何一项对不上都抛 ValueError（调用方转 400）。"""

    value = payload if isinstance(payload, dict) else {}
    try:
        grade = int(value.get("grade"))
    except (TypeError, ValueError):
        raise ValueError("缺少年级（grade）") from None
    if grade not in GRADE_NUMERALS:
        raise ValueError(f"年级不合法：{value.get('grade')}")
    semester = "下" if str(value.get("semester")) == "下" else "上"
    chapter_no = parse_chapter_no(value.get("chapter")) if value.get("chapter") else None
    if chapter_no is None:
        try:
            chapter_no = int(value.get("chapter_no"))
        except (TypeError, ValueError):
            raise ValueError("缺少章节（chapter_no / chapter）") from None
    if chapter_no < 1:
        raise ValueError("章节号不合法")
    return {
        "grade": grade,
        "semester": semester,
        "chapter_no": chapter_no,
        "chapter": str(value.get("chapter") or "").strip(),
        "source": str(value.get("source") or "stage_task").strip() or "stage_task",
    }


def write_progress(db: Session, student_id: int, payload: Any) -> dict:
    """写入进度：先校验章号在该册 confirmed 章节里，再合并进 extra_json 并提交。"""

    try:
        sid = int(student_id or 0)
    except (TypeError, ValueError):
        raise ValueError("学生 id 不合法") from None
    if sid <= 0:
        raise ValueError("学生 id 不合法")
    progress = normalize_progress_payload(payload)
    chapters = available_chapters(db, progress["grade"], progress["semester"])
    match = next((item for item in chapters if item["chapter_no"] == progress["chapter_no"]), None)
    if match is None:
        raise ValueError(
            f"{grade_book_text(progress['grade'], progress['semester'])}没有第 {progress['chapter_no']} 章"
        )
    progress["chapter"] = match["chapter"]
    progress["updated_at"] = _now_iso()
    row = db.execute(text("SELECT extra_json FROM students WHERE id=:sid"), {"sid": sid}).fetchone()
    if not row:
        raise ValueError("学生不存在")
    try:
        extra = json.loads(row[0] or "{}")
    except (TypeError, ValueError):
        extra = {}
    if not isinstance(extra, dict):
        extra = {}
    extra[PROGRESS_KEY] = progress
    db.execute(
        text("UPDATE students SET extra_json=:extra WHERE id=:sid"),
        {"extra": json.dumps(extra, ensure_ascii=False), "sid": sid},
    )
    db.commit()
    return progress


# ---------------------------------------------------------------- 读写端点


class ProgressPayload(BaseModel):
    student_id: int
    grade: int
    semester: str = "上"
    chapter: str = ""
    chapter_no: Optional[int] = None
    source: str = "stage_task"

    model_config = ConfigDict(extra="forbid")


def create_router() -> APIRouter:
    """进度读写端点，挂在与诊断 API 相同的前缀下（复用同一把本地令牌）。"""

    router = APIRouter(prefix="/api/xkw-diagnosis", dependencies=[Depends(_auth)])

    @router.get("/learning-progress")
    def get_learning_progress(student_id: int = Query(ge=1), db: Session = Depends(get_db)):
        progress = read_progress(db, student_id)
        return {"student_id": student_id, "progress": progress}

    @router.post("/learning-progress")
    def set_learning_progress(body: ProgressPayload, db: Session = Depends(get_db)):
        try:
            progress = write_progress(db, body.student_id, body.model_dump())
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"student_id": body.student_id, "progress": progress}

    @router.get("/chapters")
    def list_chapters(
        grade: int = Query(ge=1, le=9),
        semester: str = Query("上"),
        db: Session = Depends(get_db),
    ):
        return {
            "grade": grade,
            "semester": "下" if semester == "下" else "上",
            "book": grade_book_text(grade, semester),
            "chapters": available_chapters(db, grade, semester),
        }

    return router