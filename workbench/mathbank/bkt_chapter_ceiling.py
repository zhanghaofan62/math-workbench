# -*- coding: utf-8 -*-
"""BKT 出题章节上限：老师在学生档案里指定「BKT 最多出到哪一章」。

教师可按授课进度为每个学生设置章节上限，而不必只依据档案年级。




存储沿用 ``students.extra_json`` 的既有约定（不建表、不升 schema）：

    {"bkt_chapter_ceiling": {
        "grade": 8, "semester": "下", "chapter_no": 25,
        "chapter": "第25章 一次函数", "book": "八年级下册",
        "level": 8.5, "updated_at": "...", "source": "teacher_profile"}}

三条硬规则：

1. **章号只在同一册内比较**。册次按 (年级, 上/下) 判断：低于上限册的内容
   视为已学（通过）；高于上限册的一律超上限；同一册才比较章号，章号大于上限
   即超上限。教材换版时跨册编号可能不连续，不做跨册推断。
2. **同一册里读不出章号的节点一律算超上限**（fail-closed），与
   ``learning_progress`` / ``question_grade.apply_progress_ceiling`` 口径一致。
3. **没有上海章节映射的 K12 节点保持可见**：这些节点无法判断册次与章号，
   BKT 原有年级口径也是「无证据不剔除」，这里不额外收紧。

上限和原年级上限是「覆盖」关系而不是叠加：老师设了上限，就以它为准
（可以高于档案年级，也可以低于档案年级）；没设时才沿用档案年级 + 当前册次。
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from mathbank.database import Student
from mathbank.k12_shanghai_mapping import load_shanghai_chapter_mapping, mapping_for_k12_node
from mathbank.question_grade import grade_level
from mathbank.xkw_diagnosis import parse_chapter_no

CEILING_KEY = "bkt_chapter_ceiling"
GRADE_NUMERALS = {6: "六", 7: "七", 8: "八", 9: "九"}
_NUMERALS = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
             "六": 6, "七": 7, "八": 8, "九": 9}
_BOOK_ORDER = {
    (6, "上"): 0, (6, "下"): 1,
    (7, "上"): 2, (7, "下"): 3,
    (8, "上"): 4, (8, "下"): 5,
    (9, "上"): 6, (9, "下"): 7,
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def book_text(grade: int, semester: str) -> str:
    """(8, "下") → 「八年级下册」。"""

    numeral = GRADE_NUMERALS.get(int(grade))
    if not numeral:
        return ""
    return f"{numeral}年级{'下册' if str(semester) == '下' else '上册'}"


def book_level(grade: int, semester: str) -> float:
    """(8, "下") → 8.5；(8, "上") → 8.0。"""

    return float(int(grade)) + (0.5 if str(semester) == "下" else 0.0)


def _semester_of(term: Any) -> str:
    return "下" if "下" in str(term or "") else "上"


def _grade_number(text: Any) -> Optional[int]:
    """从「八年级 / 八年级下册 / 初二」里读年级号；读不出返回 None。"""

    value = str(text or "")
    if "五四衔接" in value:
        return None
    match = re.search(r"初(?:中)?([一二三1-3])", value)
    if match:
        token = match.group(1)
        return (int(token) if token.isdigit() else _NUMERALS[token]) + 6
    match = re.search(r"([一二三四五六七八九1-9])\s*年级", value)
    if not match:
        return None
    token = match.group(1)
    return int(token) if token.isdigit() else _NUMERALS[token]


def _mapping_book_level(grade_text: Any) -> Optional[float]:
    """K12 映射里的册次 → 可比较等级；「五四衔接」按六年级上册。

    与 ``bkt_service._grade_level`` 一致：五四衔接是独立的六年级兜底域，
    不参与具体册次的上限比较（章号读不出，同册时按 fail-closed 处理）。
    """

    value = str(grade_text or "")
    if not value:
        return None
    if "五四衔接" in value:
        return 6.0
    level = grade_level(value)
    if level is not None:
        return float(level)
    number = _grade_number(value)
    if number is None:
        return None
    return float(number) + (0.5 if "下" in value else 0.0)


def _xkw_chapter_rows(db: Session) -> list[tuple]:
    """学科网 confirmed 落位的章节（年级, 册次, 章名, 节点数, 题数）。

    与 BKT 候选池同源；表不存在（独立测试库）时返回空列表，不影响 K12 映射
    的章节清单。
    """

    try:
        revision_row = db.execute(
            text("SELECT revision FROM xkw_node_locations ORDER BY revision DESC LIMIT 1")
        ).fetchone()
        if not revision_row:
            return []
        rows = db.execute(
            text(
                "SELECT l.grade, l.term, l.chapter, COUNT(DISTINCT l.node_id),"
                "       COUNT(DISTINCT q.question_id)"
                "  FROM xkw_node_locations l"
                "  LEFT JOIN xkw_question_label_revisions q ON q.node_id = l.node_id"
                " WHERE l.revision = :revision AND l.status = 'confirmed'"
                " GROUP BY l.grade, l.term, l.chapter"
            ),
            {"revision": revision_row[0]},
        ).fetchall()
        return list(rows)
    except Exception:  # noqa: BLE001 - 章节下拉不能因为独立库缺表而失败
        return []


def chapter_options(db: Session | None = None) -> list[dict]:
    """可作为 BKT 上限的章节清单（按册次、章号排序）。

    K12 上海章节映射是 BKT 判断超纲的权威坐标系，学科网 confirmed 落位只用来
    补齐映射里缺的章（例如七上第 10 章）与题量。没有「第N章」编号的兜底章节
    （五四衔接章节）不进下拉，与阶段测试的 ``available_chapters`` 一致。
    """

    options: dict[tuple[int, str, int], dict] = {}
    for value in load_shanghai_chapter_mapping().values():
        grade = _grade_number(str(value.get("grade") or ""))
        number = value.get("chapter_number")
        try:
            number = int(number)
        except (TypeError, ValueError):
            continue
        if grade is None or number <= 0:
            continue
        semester = _semester_of(value.get("grade"))
        key = (grade, semester, number)
        entry = options.get(key)
        if entry is None:
            entry = {
                "grade": grade,
                "semester": semester,
                "book": book_text(grade, semester),
                "chapter_no": number,
                "chapter": str(value.get("chapter_title") or f"第{number}章"),
                "concept_count": 0,
                "question_count": 0,
            }
            options[key] = entry
        entry["concept_count"] += 1
        title = str(value.get("chapter_title") or "").strip()
        if title:
            entry["chapter"] = title

    if db is not None:
        for grade_text, term, chapter, node_count, question_count in _xkw_chapter_rows(db):
            grade = _grade_number(grade_text)
            number = parse_chapter_no(chapter)
            if grade is None or number is None:
                continue
            semester = _semester_of(term)
            key = (grade, semester, number)
            entry = options.get(key)
            if entry is None:
                entry = {
                    "grade": grade,
                    "semester": semester,
                    "book": book_text(grade, semester),
                    "chapter_no": number,
                    "chapter": str(chapter or f"第{number}章"),
                    "concept_count": 0,
                    "question_count": 0,
                }
                options[key] = entry
            entry["question_count"] = int(question_count or 0)
            if not entry.get("chapter"):
                entry["chapter"] = str(chapter or f"第{number}章")

    return sorted(
        options.values(),
        key=lambda item: (_BOOK_ORDER.get((item["grade"], item["semester"]), 99),
                          item["chapter_no"]),
    )


def normalize_ceiling_payload(db: Session, payload: Any) -> Optional[dict]:
    """校验老师提交的上限；``None`` / 空串表示清除。

    校验失败抛 ``ValueError``（调用方转 400）：老师从下拉里选的章一定来自
    ``chapter_options``，对不上说明请求被篡改或大纲刚变过，不静默接受。
    """

    if payload in (None, "", False):
        return None
    if not isinstance(payload, dict):
        raise ValueError("BKT 出题上限格式不正确")
    try:
        grade = int(payload.get("grade") or 0)
    except (TypeError, ValueError):
        raise ValueError("BKT 出题上限缺少年级") from None
    if grade not in GRADE_NUMERALS:
        raise ValueError(f"BKT 出题上限年级不合法：{payload.get('grade')}")
    semester = _semester_of(payload.get("semester"))
    number = None
    if payload.get("chapter"):
        number = parse_chapter_no(payload.get("chapter"))
    if number is None:
        try:
            number = int(payload.get("chapter_no"))
        except (TypeError, ValueError):
            raise ValueError("BKT 出题上限缺少章节") from None
    if number <= 0:
        raise ValueError("BKT 出题上限章节号不合法")
    options = chapter_options(db)
    match = next(
        (item for item in options
         if item["grade"] == grade and item["semester"] == semester
         and item["chapter_no"] == number),
        None,
    )
    if options and match is None:
        raise ValueError(f"{book_text(grade, semester)}没有第 {number} 章")
    return {
        "grade": grade,
        "semester": semester,
        "chapter_no": number,
        "chapter": (match or {}).get("chapter") or f"第{number}章",
        "book": book_text(grade, semester),
        "level": book_level(grade, semester),
        "updated_at": _now_iso(),
        "source": "teacher_profile",
    }


def read_ceiling_from_extra(extra_json: Any) -> Optional[dict]:
    """从 ``students.extra_json`` 原文里读取上限；坏数据一律当作未设置。"""

    try:
        payload = json.loads(extra_json or "{}")
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    value = payload.get(CEILING_KEY)
    if not isinstance(value, dict):
        return None
    try:
        grade = int(value.get("grade"))
        number = int(value.get("chapter_no"))
    except (TypeError, ValueError):
        return None
    if grade not in GRADE_NUMERALS or number <= 0:
        return None
    semester = _semester_of(value.get("semester"))
    return {
        "grade": grade,
        "semester": semester,
        "chapter_no": number,
        "chapter": str(value.get("chapter") or f"第{number}章"),
        "book": book_text(grade, semester),
        "level": book_level(grade, semester),
        "updated_at": str(value.get("updated_at") or ""),
        "source": str(value.get("source") or ""),
    }


def read_ceiling(db: Session, student_id: int) -> Optional[dict]:
    """按学生 id 读取上限（Session 版，供题库内部调用）。"""

    try:
        sid = int(student_id or 0)
    except (TypeError, ValueError):
        return None
    if sid <= 0:
        return None
    row = db.execute(
        text("SELECT extra_json FROM students WHERE id=:sid"), {"sid": sid}
    ).fetchone()
    if not row:
        return None
    return read_ceiling_from_extra(row[0])


def read_ceiling_for_student(student: Any) -> Optional[dict]:
    """``Student`` ORM 对象（或带 extra_json 的 dict）→ 上限。"""

    if student is None:
        return None
    if isinstance(student, dict):
        return read_ceiling_from_extra(student.get("extra_json") or student.get("extra"))
    return read_ceiling_from_extra(getattr(student, "extra_json", None))


def write_ceiling(
    db: Session, student_id: int, payload: Any, *, commit: bool = True,
) -> Optional[dict]:
    """写入/清除上限，只合并 ``extra_json`` 的这一个键（其它扩展字段原样保留）。"""

    try:
        sid = int(student_id or 0)
    except (TypeError, ValueError):
        raise ValueError("学生 id 不合法") from None
    if sid <= 0:
        raise ValueError("学生 id 不合法")
    student = db.query(Student).filter(Student.id == sid).first()
    if student is None:
        raise ValueError("学生不存在")
    value = normalize_ceiling_payload(db, payload)
    try:
        extra = json.loads(student.extra_json or "{}")
    except (TypeError, ValueError):
        extra = {}
    if not isinstance(extra, dict):
        extra = {}
    if value is None:
        extra.pop(CEILING_KEY, None)
    else:
        extra[CEILING_KEY] = value
    student.extra_json = json.dumps(extra, ensure_ascii=False)
    if commit:
        db.commit()
    return value


def ceiling_label(ceiling: Optional[dict]) -> str:
    """「八年级下册 · 第25章 一次函数」；未设置返回空串。"""

    if not isinstance(ceiling, dict):
        return ""
    return f"{ceiling.get('book') or ''} · {ceiling.get('chapter') or ''}".strip(" ·")


def node_above_ceiling(node_id: Any, ceiling: Optional[dict]) -> bool:
    """该 K12 节点是否超出老师的 BKT 上限。

    册次低于上限 → 已学，不超；高于上限 → 超；同一册比较章号。没有章节映射
    的节点无法判断，保持原有「无证据不剔除」口径。
    """

    if not isinstance(ceiling, dict):
        return False
    mapping = mapping_for_k12_node(str(node_id or "")) or {}
    level = _mapping_book_level(mapping.get("grade"))
    if level is None:
        return False
    limit = float(ceiling.get("level") or 0)
    if level > limit + 1e-9:
        return True
    if level < limit - 1e-9:
        return False
    number = mapping.get("chapter_number")
    try:
        number = int(number)
    except (TypeError, ValueError):
        return True
    return number > int(ceiling.get("chapter_no") or 0)


def location_above_ceiling(
    grade: Any, semester: Any, chapter: Any, ceiling: Optional[dict],
) -> bool:
    """学科网节点（年级号 + 册次 + 章名）是否超出上限，供实时 BKT 使用。"""

    if not isinstance(ceiling, dict):
        return False
    try:
        number = int(grade)
    except (TypeError, ValueError):
        return False
    if number < 1:
        return False
    level = float(number) + (0.5 if str(semester) == "下" else 0.0)
    limit = float(ceiling.get("level") or 0)
    if level > limit + 1e-9:
        return True
    if level < limit - 1e-9:
        return False
    chapter_no = parse_chapter_no(chapter)
    if chapter_no is None:
        return True
    return chapter_no > int(ceiling.get("chapter_no") or 0)