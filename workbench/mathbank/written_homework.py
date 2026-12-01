# -*- coding: utf-8 -*-
"""大题作业：按知识点选题 → 排版 PDF（每题预留答题区）→ 学生拍照上传 → 按答题区切题。

与「每日作业」（选择/填空、答题卡、AI 判分）完全独立：
这里不做对错判定，只保证「第 N 题的作答图」和「第 N 题的答案」能一一对上。
"""

from __future__ import annotations

import collections
import datetime as dt
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import uuid
from functools import wraps
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from mathbank import handout_text
from mathbank import latex_symbols
from mathbank import student_entry
from mathbank import written_photo_match as photo_match
from mathbank.student_visibility import is_student_hidden

BANK_ROOT = Path(__file__).resolve().parents[1]
DB_PATH = BANK_ROOT / "math_question_bank.db"
STATIC_DIR = BANK_ROOT / "static"
WRITTEN_ROOT = STATIC_DIR / "uploads" / "written"

PAGE_W, PAGE_H = 595.28, 841.89
PAGE_SCALE = 1240 / PAGE_W  # 切图用的工作分辨率（150dpi 左右）

# 答题框边框色，必须和 LaTeX 里的 ansline 完全一致；靠它从 PDF 里认出每个答题框
ANS_LINE_RGB = (185 / 255, 198 / 255, 220 / 255)
# 题目起点标记色：题目第一行左侧画一根白色短线，纸面看不见；切图时用它
# 找到「整道题」的上边界，而不是只从答题框开始切。
QMARK_RGB = (1.0, 1.0, 1.0)
# 第一题太长导致第 1 页只剩页眉时，自动压缩它的答题区，最低保留值（cm）
MIN_AUTOBOX_CM = 4.0
# 任何答题框的绝对下限：低于这个高度 PDF 里的框就认不出来（切图要 ≥20pt）
BOX_HEIGHT_MIN_CM = 1.6

DIFFICULTY_NAMES = {
    "level_1": "容易",
    "level_2": "较易",
    "level_3": "中等",
    "level_4": "较难",
    "level_5": "难",
}
LEVEL_NO = {name: index for index, name in enumerate(DIFFICULTY_NAMES, start=1)}
LEVEL_KEYS = tuple(DIFFICULTY_NAMES)


def _empty_level_counts() -> dict:
    """五档难度题量计数，key 与 DIFFICULTY_NAMES 一致。"""

    return {key: 0 for key in LEVEL_KEYS}


def _bump_level(counts: dict, level) -> None:
    key = str(level or "")
    if key in counts:
        counts[key] += 1

# 答题区高度（厘米），按难度给；答案越长、小问越多的题给得越多。
# 2026-11-20 老师反馈：「给学生写题的区域太多，浪费纸」，要回到标准解答题的
# 大小，尽量一页放下两道解答题。所以整套数值比 11-15 放大的版本收回来约 40%
# （原 7/8.5/10/12/13.5）。一页正文约 26.5cm：两道中等解答题「题干 3.5–4cm +
# 答题区 6.5cm + 题间留白」正好排得下。
BOX_HEIGHT_CM = {"level_1": 4.8, "level_2": 5.6, "level_3": 6.4, "level_4": 7.4, "level_5": 8.4}
# 单个答题区上限：最长的那种三问解答题也不该超过半页（原 19.5cm，一道题顶掉大半页）。
BOX_HEIGHT_MAX_CM = 12.0
# 选择题只需要写下所选的字母；填空题只要写最终答案（过程写在题包原稿上）。
# 旧版把填空题按解答题给了 7–13.5cm，一页只排得下一题，最费纸。
CHOICE_BOX_HEIGHT_CM = 2.2
FILL_BOX_HEIGHT_CM = 2.6
FILL_BOX_HEIGHT_MAX_CM = 4.0

# 分天出题（2026-11-28 老师要求）：一次卷面四五十道题，学生一天写不完。导出时
# 老师选「分几天」，按连续题号切成几段，卷子上每段前画分割线写明「第 N 天」，
# 学生每天写完拍当天那几张照片上传；作业还是同一份、批改还是同一个入口。
MAX_SPLIT_DAYS = 30
# 分天时总共可以传更多照片：一天 10 道题往往要 2–4 张，5 天就是十几二十张。
MAX_PHOTOS_SPLIT = 40

# 批改状态：老师逐题点的「对 / 半对 / 计算错误-半对 / 不会 / 没写/没拍到 / 错 /
# 计算错误-全错 / 忽略」，写在 written_submissions.grading_json。
# 错题本只收 half / calc_half / stuck / wrong / calc_wrong；
# correct / not_written / ignored 只留在批改记录里。
# 「计算错误」两个档位是老师 2026-11-22 要求的语义化判定：分数按半对/全错算，
# 报告里自动归到「计算失误」，不用再写备注。
# 「没写/没拍到」（2026-11-30）是灰色标记档：学生整题没写、或照片没拍到这道题，
# 老师标一下便于回头看，但**不计入正确率、不进错题本**（和「忽略」同一口径）。
GRADE_LABELS = {
    "correct": "对",
    "half": "半对",
    "calc_half": "计算错误-半对",
    "stuck": "不会",
    "not_written": "没写/没拍到",
    "wrong": "错",
    "calc_wrong": "计算错误-全错",
    "ignored": "忽略",
}
GRADE_VERDICTS = tuple(GRADE_LABELS)
# 会进入错题本的判定（「半对」「不会」「计算错误」也要重做，和「错」一起导出）
WRONG_GRADES = ("half", "calc_half", "stuck", "wrong", "calc_wrong")

SCHEMA = """
CREATE TABLE IF NOT EXISTS written_homeworks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  student_id INTEGER NOT NULL DEFAULT 0,
  student_name TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL DEFAULT '',
  assign_date TEXT NOT NULL DEFAULT '',
  estimated_minutes INTEGER NOT NULL DEFAULT 0,
  config_json TEXT NOT NULL DEFAULT '{}',
  question_ids_json TEXT NOT NULL DEFAULT '[]',
  layout_json TEXT NOT NULL DEFAULT '[]',
  pdf_path TEXT NOT NULL DEFAULT '',
  token TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'published',
  created_at TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_written_homework_token ON written_homeworks(token);

CREATE TABLE IF NOT EXISTS written_submissions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  homework_id INTEGER NOT NULL,
  pages_json TEXT NOT NULL DEFAULT '[]',
  crops_json TEXT NOT NULL DEFAULT '{}',
  note TEXT NOT NULL DEFAULT '',
  analysis_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'partial',
  created_at TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_written_submission_hw ON written_submissions(homework_id);
"""


# ---------------------------------------------------------------------------
# 基础
# ---------------------------------------------------------------------------


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=15000")
    return conn


def ensure_schema() -> None:
    conn = _conn()
    try:
        conn.executescript(SCHEMA)
        # 老库已经建过表，CREATE TABLE IF NOT EXISTS 不会补列，这里手动迁移一次
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(written_homeworks)")}
        if "estimated_minutes" not in columns:
            conn.execute(
                "ALTER TABLE written_homeworks ADD COLUMN estimated_minutes INTEGER NOT NULL DEFAULT 0"
            )
        submission_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(written_submissions)")
        }
        # 逐题批改结果：{"1": {"verdict": "wrong", "note": "..."} }。老库自愈加列，不升 schema 版本。
        if "grading_json" not in submission_columns:
            conn.execute(
                "ALTER TABLE written_submissions ADD COLUMN grading_json TEXT NOT NULL DEFAULT '{}'"
            )
        # 整批照片的 AI 识题状态：{"status": "pending|running|done|failed", "model": …, "error": …}。
        # 照片与题号的对应关系存在 pages_json 的每个条目里（questions），覆盖情况每次读时现算。
        if "analysis_json" not in submission_columns:
            conn.execute(
                "ALTER TABLE written_submissions ADD COLUMN analysis_json TEXT NOT NULL DEFAULT '{}'"
            )
        conn.commit()
    finally:
        conn.close()


def normalize_minutes(value) -> int:
    """预估时间统一成 0-600 的整数分钟，0 表示不显示。"""

    try:
        minutes = int(str(value).strip())
    except (TypeError, ValueError, AttributeError):
        return 0
    return max(0, min(600, minutes))


def _minutes_of(row) -> int:
    """老库可能还没迁移出这一列，读的时候兜个底。"""

    try:
        return normalize_minutes(row["estimated_minutes"])
    except (KeyError, IndexError, TypeError):
        return 0


def _now() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _json(raw, fallback):
    try:
        value = json.loads(raw or "")
    except (TypeError, ValueError):
        return fallback
    return value if isinstance(value, type(fallback)) else fallback


def homework_dir(homework_id: int) -> Path:
    path = WRITTEN_ROOT / str(int(homework_id))
    path.mkdir(parents=True, exist_ok=True)
    return path


def _static_url(path: Path) -> str:
    try:
        rel = path.relative_to(STATIC_DIR).as_posix()
    except ValueError:
        return ""
    # 同一份作业反复上传 / 旋转会覆盖同名文件，带 mtime 才能让浏览器拿到新图。
    # 用纳秒：老师连续点两次「向右转」可能落在同一秒里，秒级时间戳会让浏览器吃旧缓存。
    try:
        version = int(path.stat().st_mtime_ns)
    except OSError:
        version = 0
    return f"/static/{rel}?v={version}"


# ---------------------------------------------------------------------------
# 选题
# ---------------------------------------------------------------------------


OUTLINE_KINDS = ("k12", "legacy")
OUTLINE_LABELS = {"k12": "K12 大纲", "legacy": "学科网大纲"}

# 混合作业可出的题型：解答题（大留白）、填空题、选择题（只写字母，2.2cm 窄框）。
USABLE_TYPES = ("detailed_answer", "fill_in_blank", "single_choice", "multi_choice")
# 抽题 SQL 里用的题型白名单（选择题 2026-11-26 起进入混合作业：选择题只写字母，
# 排版按 2.2cm 窄答题区，见 _box_height_cm）
_USABLE_TYPES_SQL = ",".join("'%s'" % t for t in USABLE_TYPES)

# 学科网大纲 1689 个节点，每次请求都全量统计太浪费，按题库快照缓存一会儿
_LEGACY_TREE_CACHE: dict = {"at": 0.0, "index": None, "parent": None, "children": None, "supply": None}
_LEGACY_TTL = 120.0

# K12 知识点池同理：一题多标签要逐题汇总，按题库快照缓存一会儿
_K12_POOL_CACHE: dict = {"at": 0.0, "items": None}
_K12_POOL_TTL = 120.0


def _legacy_tree() -> tuple[dict, dict, dict, dict]:
    """学科网旧大纲：节点索引、父指向、子指向、每个节点（含下级）的可用题数与难度分布。

    「可用」与抽题引擎 ``_fetch_questions`` 完全同口径：有答案，且题型是解答题或填空题。
    父节点（章 / 节）把全部下级的题量冒泡上去，同一道题只算一次。
    """

    now = time.time()
    if _LEGACY_TREE_CACHE["index"] is not None and now - float(_LEGACY_TREE_CACHE["at"] or 0) < _LEGACY_TTL:
        return (
            _LEGACY_TREE_CACHE["index"],
            _LEGACY_TREE_CACHE["parent"],
            _LEGACY_TREE_CACHE["children"],
            _LEGACY_TREE_CACHE["supply"] or {},
        )

    from mathbank.knowledge_outline import ensure_outline_files, node_index

    index = node_index(ensure_outline_files())
    parent = {str(node_id): str(item.get("parent_id") or "") for node_id, item in index.items()}
    children: dict[str, list[str]] = {}
    for node_id, parent_id in parent.items():
        if parent_id:
            children.setdefault(parent_id, []).append(node_id)

    detail: dict[str, set[int]] = {}
    total: dict[str, set[int]] = {}
    level_ids: dict[str, dict[str, set[int]]] = {}
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT k.point_id, q.id AS qid, q.question_type, q.difficulty"
            " FROM question_knowledge_points k JOIN questions q ON q.id = k.question_id"
            " WHERE COALESCE(q.answer_markdown, '') <> ''"
            f"   AND q.question_type IN ({_USABLE_TYPES_SQL})"
        ).fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        conn.close()

    for row in rows:
        current = str(row["point_id"] or "")
        question_id = int(row["qid"])
        level = str(row["difficulty"] or "")
        if level not in DIFFICULTY_NAMES:
            level = ""
        visited: set[str] = set()
        # 一层层往上冒泡：选了「章」也能看到整章的题量
        while current and current in index and current not in visited:
            visited.add(current)
            total.setdefault(current, set()).add(question_id)
            if str(row["question_type"]) == "detailed_answer":
                detail.setdefault(current, set()).add(question_id)
            if level:
                level_ids.setdefault(current, {}).setdefault(level, set()).add(question_id)
            current = parent.get(current, "")

    supply = {}
    for node_id in index:
        counts = level_ids.get(node_id) or {}
        supply[node_id] = {
            # detail 是「解答题」数，usable 才是抽题引擎真正能用的（解答题 + 填空题）
            "detail": len(detail.get(node_id, ())),
            "usable": len(total.get(node_id, ())),
            "total": len(total.get(node_id, ())),
            "difficulty_counts": {key: len(counts.get(key, ())) for key in LEVEL_KEYS},
        }
    _LEGACY_TREE_CACHE.update({"at": now, "index": index, "parent": parent, "children": children, "supply": supply})
    return index, parent, children, supply


def _legacy_descendants(node_id: str, children: dict) -> list[str]:
    """节点自身 + 全部下级，用于「选一章就包含整章的题」。"""

    result: list[str] = []
    stack = [str(node_id)]
    seen: set[str] = set()
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        result.append(current)
        stack.extend(children.get(current, ()))
    return result


def _legacy_concept_pool() -> list[dict]:
    index, _parent, _children, supply = _legacy_tree()
    items = []
    for node_id, counts in supply.items():
        # 可抽题数 = 解答题 + 填空题（抽题引擎 _fetch_questions 的口径），不是单算解答题
        usable_count = int(counts.get("usable") or 0)
        if usable_count <= 0:
            continue
        node = index.get(node_id) or {}
        path_text = str(node.get("path_text") or "")
        parts = [part.strip() for part in path_text.split("/") if part.strip()]
        # path 形如「初中数学 / 数与式 / 有理数 / 数学常识」，去掉体系名和最末的知识点名就是章节路径
        chapter = " / ".join(parts[1:-1]) if len(parts) > 2 else ""
        difficulty_counts = {key: int((counts.get("difficulty_counts") or {}).get(key) or 0) for key in LEVEL_KEYS}
        items.append(
            {
                "id": node_id,
                "name": str(node.get("title") or ""),
                "grade": str(node.get("system") or ""),
                "chapter": chapter,
                "detail_count": usable_count,
                "total_count": usable_count,
                "difficulty_counts": difficulty_counts,
                "level": int(node.get("level") or 0),
                "path": path_text,
                "outline": "legacy",
            }
        )
    items.sort(key=lambda item: (item["grade"], item["path"]))
    return items


def _k12_concept_rows() -> list[dict]:
    """K12 Concept 池（有可用题的），带五档难度题量与可出题数。

    口径与 ``_fetch_questions`` 一致：``question_k12_labels`` 有标签、题型在
    ``USABLE_TYPES``（2026-11-26 起含选择题）、有答案。难度题量按题去重
    （一道题挂多个难度只可能是一档）。
    """

    conn = _conn()
    try:
        rows = conn.execute(
            f"""
            SELECT n.id, n.name, n.grade, q.difficulty, q.id AS qid
            FROM k12_nodes n
            JOIN question_k12_labels l ON l.node_id = n.id
            JOIN questions q ON q.id = l.question_id
            WHERE COALESCE(n.node_type, 'Concept') = 'Concept'
              AND l.status = 'confirmed'
              AND q.question_type IN ({_USABLE_TYPES_SQL})
              AND COALESCE(q.answer_markdown, '') <> ''
            GROUP BY n.id, q.id
            """
        ).fetchall()
        group_of: dict[str, str] = {}
        try:
            for row in conn.execute(
                "SELECT name, concept_ids_json FROM handout_groups ORDER BY id"
            ).fetchall():
                for concept_id in _json(row["concept_ids_json"], []):
                    group_of.setdefault(str(concept_id), str(row["name"] or ""))
        except sqlite3.Error:
            group_of = {}
    except sqlite3.Error:
        return []
    finally:
        conn.close()

    # 用题号集合而不是计数器：一道题可能同时挂同章多个知识点，
    # 年级 / 章这类父节点的题量必须按题去重，否则会double count。
    by_id: dict[str, dict] = {}
    for row in rows:
        concept_id = str(row["id"])
        entry = by_id.get(concept_id)
        if entry is None:
            entry = {
                "id": concept_id,
                "name": str(row["name"] or ""),
                "grade": str(row["grade"] or ""),
                "chapter": group_of.get(concept_id, ""),
                "detail_count": 0,
                "total_count": 0,
                "difficulty_counts": _empty_level_counts(),
                "outline": "k12",
                "qids": {},
            }
            by_id[concept_id] = entry
        entry["qids"][int(row["qid"])] = str(row["difficulty"] or "")
    for entry in by_id.values():
        # ``_qids`` 只给内部的父节点去重汇总用（``outline_tree`` 会 pop 掉），
        # 不进入 HTTP 响应：接口上只暴露计数。
        qids = entry.pop("qids")
        entry["_qids"] = qids
        entry["detail_count"] = len(qids)
        entry["total_count"] = len(qids)
        counts = _empty_level_counts()
        for level in qids.values():
            if level in counts:
                counts[level] += 1
        entry["difficulty_counts"] = counts
    items = list(by_id.values())
    items.sort(key=lambda item: (item["grade"], item["name"]))
    return items


def _k12_concepts_cached() -> list[dict]:
    now = time.time()
    cached = _K12_POOL_CACHE.get("items")
    if cached is not None and now - float(_K12_POOL_CACHE.get("at") or 0) < _K12_POOL_TTL:
        return cached
    items = _k12_concept_rows()
    _K12_POOL_CACHE.update({"at": now, "items": items})
    return items


def concept_pool(kind: str = "k12") -> list[dict]:
    """可选知识点，附带该节点可用解答题数量与五档难度题量。

    kind: k12（上海 K12 大纲）/ legacy（学科网旧大纲）。
    """

    if str(kind or "k12").lower() == "legacy":
        return _legacy_concept_pool()
    return [{key: value for key, value in item.items() if not key.startswith("_")}
            for item in _k12_concepts_cached()]


_K12_GRADE_ORDER = [
    "六年级上册", "六年级下册", "七年级上册", "七年级下册",
    "八年级上册", "八年级下册", "九年级上册", "九年级下册",
]


def _grade_rank(grade: str) -> int:
    text = str(grade or "")
    if text in _K12_GRADE_ORDER:
        return _K12_GRADE_ORDER.index(text)
    return len(_K12_GRADE_ORDER)


def _tree_counts(usable_count: int, difficulty_counts: dict) -> dict:
    """树节点上的题量：``detail_count`` 就是抽题引擎能用的题数（解答题 + 填空题）。"""

    return {
        "detail_count": int(usable_count),
        "total_count": int(usable_count),
        "difficulty_counts": {key: int(difficulty_counts.get(key) or 0) for key in LEVEL_KEYS},
    }


def _legacy_outline_tree() -> dict:
    """学科网旧大纲的逐级树：体系 → 章 → 节 → … → 末级知识点，带各级可用题量与难度分布。

    父节点包含全部下级的题量；层级不固定（最多 7 级），前端按「第 N 级」逐级下拉。
    """

    index, _parent, children, supply = _legacy_tree()

    def build(node_id: str, depth: int) -> dict:
        node = index.get(node_id) or {}
        counts = supply.get(node_id) or {}
        entry = {
            "id": node_id,
            "title": str(node.get("title") or ""),
            "level": depth,
            "is_leaf": not children.get(node_id),
            "path_text": str(node.get("path_text") or ""),
            **_tree_counts(counts.get("usable") or 0, counts.get("difficulty_counts") or {}),
            "children": [],
        }
        for child_id in children.get(node_id, ()):
            entry["children"].append(build(child_id, depth + 1))
        return entry

    roots = [
        build(str(node_id), 1)
        for node_id, item in index.items()
        if not str(item.get("parent_id") or "")
    ]
    return {"outline": "legacy", "label": OUTLINE_LABELS["legacy"], "tree": roots}


def _k12_outline_tree() -> dict:
    """K12 上海（沪教版）大纲：年级 → 章 → 知识点，只有知识点可勾选。

    年级 / 章 只是导航层（K12 抽题按 Concept 标签），题量按下级汇总。
    """

    concepts = _k12_concepts_cached()
    conn = _conn()
    try:
        group_order = {
            str(row["name"]): index
            for index, row in enumerate(
                conn.execute("SELECT name FROM handout_groups ORDER BY sort_order, id").fetchall()
            )
        }
    except sqlite3.Error:
        group_order = {}
    finally:
        conn.close()

    # 父节点（章 / 年级）的题量必须按题号并集算：一道题常同时挂同章多个知识点，
    # 直接把子节点计数相加会重复计数（实测七年级上册会从 1152 虚报成 1994）。
    grades: dict[str, dict] = {}
    for item in concepts:
        grade = item["grade"] or "未分年级"
        chapter = item["chapter"] or "待归类知识点"
        chapter_key = f"{grade}|{chapter}"
        grade_node = grades.setdefault(
            grade,
            {"id": f"k12grade::{grade}", "title": grade, "level": 1, "selectable": False,
             "chapters": {}, "qids": {}},
        )
        chapter_node = grade_node["chapters"].setdefault(
            chapter_key,
            {"id": f"k12chapter::{chapter_key}", "title": chapter, "level": 2, "selectable": False,
             "children": [], "qids": {}},
        )
        _leaves = item.get("_qids") or {}
        chapter_node["children"].append(
            {
                "id": item["id"],
                "title": item["name"],
                "level": 3,
                "selectable": True,
                "is_leaf": True,
                "path_text": " / ".join(part for part in (grade, chapter, item["name"]) if part),
                **_tree_counts(item["detail_count"], item["difficulty_counts"]),
                "children": [],
            }
        )
        chapter_node["qids"].update(_leaves)
        grade_node["qids"].update(_leaves)

    def counts_of(qids: dict) -> tuple[int, dict]:
        counts = _empty_level_counts()
        for level in qids.values():
            if level in counts:
                counts[level] += 1
        return len(qids), counts

    tree = []
    for grade in sorted(grades, key=lambda item: (_grade_rank(item), item)):
        grade_node = grades[grade]
        chapters = sorted(
            grade_node["chapters"].values(),
            key=lambda item: (group_order.get(item["title"], 9999), item["title"]),
        )
        for chapter in chapters:
            chapter["children"].sort(key=lambda item: item["title"])
        grade_count, grade_levels = counts_of(grade_node["qids"])
        tree.append(
            {
                "id": grade_node["id"],
                "title": grade_node["title"],
                "level": 1,
                "selectable": False,
                "is_leaf": False,
                "path_text": grade_node["title"],
                **_tree_counts(grade_count, grade_levels),
                "children": [
                    {
                        "id": chapter["id"],
                        "title": chapter["title"],
                        "level": 2,
                        "selectable": False,
                        "is_leaf": False,
                        "path_text": grade_node["title"] + " / " + chapter["title"],
                        **_tree_counts(*counts_of(chapter["qids"])),
                        "children": chapter["children"],
                    }
                    for chapter in chapters
                ],
            }
        )
    return {"outline": "k12", "label": OUTLINE_LABELS["k12"], "tree": tree}


def outline_tree(kind: str = "k12") -> dict:
    """新建作业用的逐级大纲树（体系 → 章 → 节 → 知识点），带各级题量与五档难度题量。"""

    if str(kind or "k12").lower() == "legacy":
        return _legacy_outline_tree()
    return _k12_outline_tree()


def preview_item(question_id: int) -> dict | None:
    """预览步换题用：按题号取一条预览条目（题干 / 答案摘要 / 答题区高度）。

    只有抽题引擎认的题型（``USABLE_TYPES``：解答 / 填空 / 选择）且带答案的题
    才可换进来。选择题按 2.2cm 窄答题区排版（学生只写字母）。
    """

    questions = questions_by_ids([int(question_id)])
    if not questions:
        return None
    question = questions[0]
    if str(question.get("type") or "") not in USABLE_TYPES:
        return None
    sections = _answer_sections(question.get("answer") or "")
    brief = re.sub(r"\s+", " ", sections.get("answer") or "").strip()
    return {
        "order": 0,
        "question_id": int(question["id"]),
        "concept_id": "",
        "concept_name": "",
        "type": str(question.get("type") or ""),
        "difficulty": str(question.get("difficulty") or ""),
        "difficulty_name": DIFFICULTY_NAMES.get(str(question.get("difficulty")), ""),
        "content": str(question.get("content") or ""),
        "images": question.get("images") or [],
        "answer_brief": brief[:120],
        "box_height_cm": _box_height_cm(question),
    }


def student_options() -> list[dict]:
    conn = _conn()
    try:
        rows = [dict(row) for row in conn.execute(
            "SELECT id, name, grade, extra_json FROM students ORDER BY CASE WHEN grade LIKE '初三%' THEN 0 ELSE 1 END, grade, id"
        ).fetchall()]
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    return [
        {"id": int(row["id"]), "name": str(row["name"] or ""), "grade": str(row["grade"] or "")}
        for row in rows if not is_student_hidden(row)
    ]


QUESTION_SQL_COLUMNS = """
        SELECT DISTINCT q.id, q.question_type, q.difficulty, q.content, q.answer_markdown,
               q.image_paths, q.usage_count, q.source, {node_column} AS node_id
        FROM questions q
        JOIN {label_table} l ON l.question_id = q.id
        WHERE l.{node_column} IN ({marks})
          {extra_filter}
          AND q.question_type IN ({types_sql})
          AND COALESCE(q.answer_markdown, '') <> ''
"""
# K12 标签必须与 /api/questions?k12_node_ids= 同口径（只认 confirmed），
# 否则页面上的「可出 N 题」会比实际抽到的多。
K12_CONFIRMED_FILTER = "AND l.status = 'confirmed'"


def _row_to_pool_item(row) -> dict:
    return {
        "id": int(row["id"]),
        "type": str(row["question_type"]),
        "difficulty": str(row["difficulty"] or "level_3"),
        "content": str(row["content"] or ""),
        "answer": str(row["answer_markdown"] or ""),
        "images": _json(row["image_paths"], []),
        "usage": int(row["usage_count"] or 0),
        "source": str(row["source"] or ""),
    }


def questions_by_ids(ids: list[int]) -> list[dict]:
    """按给定顺序取题（老师预览时删过题，最终就按剩下的顺序编号）。"""

    clean: list[int] = []
    for raw in ids or []:
        try:
            value = int(raw)
        except (TypeError, ValueError):
            continue
        if value > 0 and value not in clean:
            clean.append(value)
    if not clean:
        return []

    conn = _conn()
    try:
        marks = ",".join("?" for _ in clean)
        rows = conn.execute(
            "SELECT id, question_type, difficulty, content, answer_markdown, image_paths, usage_count, source"
            f" FROM questions WHERE id IN ({marks}) AND COALESCE(answer_markdown, '') <> ''",
            clean,
        ).fetchall()
    finally:
        conn.close()
    by_id = {int(row["id"]): _row_to_pool_item(row) for row in rows}
    return [by_id[qid] for qid in clean if qid in by_id]


def preview_questions(
    concepts: list[dict],
    outline: str = "k12",
    *,
    filters: dict | None = None,
) -> dict:
    """出题前的预览：把抽到的题列出来，让老师先删掉不想要的，再生成 PDF。"""

    questions, warnings, shortages, filter_stats = select_questions(
        concepts, outline=outline, filters=filters
    )
    items = []
    for index, question in enumerate(questions, start=1):
        sections = _answer_sections(question.get("answer") or "")
        brief = re.sub(r"\s+", " ", sections.get("answer") or "").strip()
        items.append(
            {
                "order": index,
                "question_id": int(question["id"]),
                "concept_id": str(question.get("concept_id") or ""),
                "concept_name": str(question.get("concept_name") or ""),
                "type": str(question.get("type") or ""),
                "difficulty": str(question.get("difficulty") or ""),
                "difficulty_name": DIFFICULTY_NAMES.get(str(question.get("difficulty")), ""),
                "content": str(question.get("content") or ""),
                "images": question.get("images") or [],
                "answer_brief": brief[:120],
                "box_height_cm": _box_height_cm(question),
            }
        )
    return {
        "items": items,
        "warnings": warnings,
        "shortages": shortages,
        "filters": filter_stats,
        "total": len(items),
    }


def _fetch_questions(conn, concept_ids: list[str], kind: str = "k12") -> dict[str, list[dict]]:
    """知识点 → 题目池（只取有答案的题）。两套大纲走不同的关联表。"""

    result: dict[str, list[dict]] = {cid: [] for cid in concept_ids}
    if not concept_ids:
        return result

    if str(kind or "k12").lower() == "legacy":
        _index, _parent, children, _supply = _legacy_tree()
        owner: dict[str, set[str]] = {}
        for concept_id in concept_ids:
            for node_id in _legacy_descendants(concept_id, children):
                owner.setdefault(node_id, set()).add(concept_id)
        nodes = list(owner)
        marks = ",".join("?" for _ in nodes)
        rows = conn.execute(
            QUESTION_SQL_COLUMNS.format(
                node_column="point_id", label_table="question_knowledge_points",
                marks=marks, extra_filter="", types_sql=_USABLE_TYPES_SQL,
            ),
            nodes,
        ).fetchall()
        seen_pairs: set[tuple[str, int]] = set()
        for row in rows:
            item = _row_to_pool_item(row)
            for concept_id in owner.get(str(row["node_id"]), ()):
                if (concept_id, item["id"]) in seen_pairs:
                    continue
                seen_pairs.add((concept_id, item["id"]))
                result[concept_id].append(item)
        return result

    marks = ",".join("?" for _ in concept_ids)
    rows = conn.execute(
        QUESTION_SQL_COLUMNS.format(
            node_column="node_id", label_table="question_k12_labels",
            marks=marks, extra_filter=K12_CONFIRMED_FILTER,
            types_sql=_USABLE_TYPES_SQL,
        ),
        concept_ids,
    ).fetchall()
    for row in rows:
        result.setdefault(str(row["node_id"]), []).append(_row_to_pool_item(row))
    return result


def _level_bounds(spec: str) -> tuple[int, int, int | None]:
    """把难度要求解析成 (下限, 上限, 目标档)。

    支持：
      any / all / 空        不限
      max:level_3           中等及以下（优先出贴近上限的中等题）
      eq:level_2 / level_2  只要这一档（旧数据就是这种写法）
    """

    raw = str(spec or "").strip().lower()
    if raw in ("", "any", "all", "不限"):
        return 1, 5, None
    if raw.startswith("max:"):
        limit = LEVEL_NO.get(raw[4:], 3)
        return 1, limit, limit
    if raw.startswith("min:"):
        start = LEVEL_NO.get(raw[4:], 3)
        return start, 5, start
    if raw.startswith("eq:"):
        exact = LEVEL_NO.get(raw[3:], 3)
        return exact, exact, exact
    exact = LEVEL_NO.get(raw, 3)
    return exact, exact, exact


def _normalize_level_spec(spec: str) -> str:
    raw = str(spec or "").strip().lower()
    if raw in ("", "any", "all"):
        return "any"
    if raw.startswith(("max:", "eq:", "min:")):
        return raw
    if raw in LEVEL_NO:
        return f"eq:{raw}"
    return "eq:level_3"


# 混合作业的题型轮转顺序：解答题优先，其次填空，最后选择。
# 2026-11-26 老师要求第一个选项卡出「选择 + 填空 + 解答」的混合卷，
# 所以按题型轮流取，而不是把解答题全部排在前面（那样选择题永远轮不到）。
_TYPE_ROTATION = ("detailed_answer", "fill_in_blank", "single_choice", "multi_choice")


def _pick_for_concept(pool: list[dict], count: int, level: str, used: set[int], seen_content: set[str]) -> list[dict]:
    """同一知识点内按难度要求取题，多种题型轮流取，保证混合作业真的有混合题型。

    每类题内部仍然按「难度贴近要求的优先、用得少的优先、题号小的优先」排序；
    外层一轮从每类各取一道，所以一个有 20 道解答题 + 2 道填空题 + 1 道选择题的
    知识点要出 6 题时，会拿到 解答 / 填空 / 选择 / 解答 / 解答 / 解答。
    """

    low, high, target = _level_bounds(level)
    groups: dict[str, list[dict]] = {}
    for item in pool:
        if not (low <= LEVEL_NO.get(item["difficulty"], 3) <= high):
            continue
        groups.setdefault(str(item.get("type") or ""), []).append(item)

    def rank(item: dict) -> tuple:
        if target is None:
            return (item["usage"], item["id"])
        return (abs(LEVEL_NO.get(item["difficulty"], 3) - target), item["usage"], item["id"])

    order = [key for key in _TYPE_ROTATION if key in groups]
    order.extend(key for key in groups if key not in order)
    cursors = {key: 0 for key in order}
    for key in order:
        groups[key].sort(key=rank)

    picked: list[dict] = []
    while len(picked) < count:
        progressed = False
        for key in order:
            if len(picked) >= count:
                break
            bucket = groups[key]
            while cursors[key] < len(bucket):
                item = bucket[cursors[key]]
                cursors[key] += 1
                if item["id"] in used:
                    continue
                fingerprint = _fingerprint(item["content"])
                if fingerprint in seen_content:
                    continue
                picked.append(item)
                used.add(item["id"])
                seen_content.add(fingerprint)
                progressed = True
                break
        if not progressed:
            break
    return picked


def _fingerprint(content: str) -> str:
    text = re.sub(r"[\s$\\{}]+", "", str(content or ""))[:120]
    return text


# ---------------------------------------------------------------------------
# 抽题过滤：这个学生出过的题 / 高于学生年级的题
# ---------------------------------------------------------------------------

# 与 ``mathbank.question_grade`` 同一口径：只看已确认的主/辅概念（skill 不参与），
# 节点年级以沪教章节映射为准，来源卷名明确写了更高年级时同样剔除。
GRADE_LABEL_ROLES = ("primary_concept", "supporting_concept")
_ID_CHUNK = 400


def _id_chunks(values) -> list[list[int]]:
    ordered = sorted({int(value) for value in values or [] if str(value).strip().isdigit()})
    return [ordered[start:start + _ID_CHUNK] for start in range(0, len(ordered), _ID_CHUNK)]


def student_grade_text(student_id: int) -> str:
    """学生档案里的年级（``初二上`` / ``七年级下册``），没填返回空串。"""

    try:
        sid = int(student_id or 0)
    except (TypeError, ValueError):
        return ""
    if sid <= 0:
        return ""
    conn = _conn()
    try:
        row = conn.execute("SELECT grade FROM students WHERE id=?", (sid,)).fetchone()
    except sqlite3.Error:
        return ""
    finally:
        conn.close()
    return str(row["grade"] or "") if row else ""


def student_history_question_ids(student_id: int, days: int = 0) -> set[int]:
    """这个学生**已经出过**的题库题号（来自他的大题作业）。

    ``days`` 为 0 表示全部历史；大于 0 时只算日期在最近 N 天内的作业。
    只看「出过」这件事本身，不区分学生是否已作答——作业已经印出去给这个学生了。
    """

    try:
        sid = int(student_id or 0)
        window = max(0, int(days or 0))
    except (TypeError, ValueError):
        return set()
    if sid <= 0:
        return set()
    sql = "SELECT question_ids_json FROM written_homeworks WHERE student_id=?"
    params: list = [sid]
    if window:
        cutoff = (dt.date.today() - dt.timedelta(days=window)).isoformat()
        sql += " AND assign_date >= ?"
        params.append(cutoff)
    conn = _conn()
    try:
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.Error:
        return set()
    finally:
        conn.close()
    ids: set[int] = set()
    for row in rows:
        for value in _json(row["question_ids_json"], []):
            try:
                question_id = int(value)
            except (TypeError, ValueError):
                continue
            if question_id > 0:
                ids.add(question_id)
    return ids


def student_learning_progress(student_id: int) -> dict | None:
    """学生数学学习进度（``students.extra_json["learning_progress"]``）。

    与阶段测试写进同一份字段（见 ``mathbank.learning_progress``）：老师建阶段测试时
    选定「学到第几章」，模块七出题就把它当更细的上限用。
    """

    try:
        sid = int(student_id or 0)
    except (TypeError, ValueError):
        return None
    if sid <= 0:
        return None
    from mathbank.learning_progress import read_progress_from_json

    conn = _conn()
    try:
        row = conn.execute("SELECT extra_json FROM students WHERE id=?", (sid,)).fetchone()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    return read_progress_from_json(row["extra_json"]) if row else None


def effective_progress_ceiling(progress: dict | None, student_level: float | None) -> dict | None:
    """把学习进度折算成生效的章节上限；不生效（无进度 / 陈旧 / 学生无年级）返回 None。

    「陈旧」= 进度册高于学生档案年级：多半是老师换了学生没更新进度，
    这时宁可退回只看年级上限，也不要把整册题都挡掉。判定只此一处，
    ``grade_blocked_question_ids`` 与预览统计都调它。
    """

    if not isinstance(progress, dict) or student_level is None:
        return None
    from mathbank.question_grade import grade_book_text, grade_level

    try:
        grade_number = int(progress.get("grade") or 0)
        chapter_no = int(progress.get("chapter_no") or 0)
    except (TypeError, ValueError):
        return None
    if grade_number <= 0 or chapter_no <= 0:
        return None
    semester = "下" if str(progress.get("semester")) == "下" else "上"
    book = grade_book_text(grade_number, semester)
    level = grade_level(book)
    if not book or level is None or level > student_level + 1e-9:
        return None
    return {"book": book, "chapter_no": chapter_no, "level": level, "semester": semester}


def grade_blocked_question_ids(question_ids, student_grade: str, progress: dict | None = None) -> set[int]:
    """高于学生年级的题：任一已确认主/辅知识点超纲，或来源卷名写着更高年级。

    与 ``mathbank.question_grade.apply_grade_ceiling`` 同口径（BKT 也用它），
    区别只在这里直接走 written 库的 sqlite 连接。没有任何年级证据的题
    （无标签、来源没写年级）无法判断年级，保持可选。

    ``progress``（``learning_progress``）存在且不高于学生年级时收紧成章节上限：

    - 知识点所在册**低于**进度册 → 视为已学，不剔除；
    - 知识点所在册**等于**进度册 → 章号 > 上限的剔除（无章号的兜底节点也剔除）；
    - 知识点所在册**高于**进度册 → 剔除（进度就是「学到哪」的权威口径）。

    进度册高于学生档案年级时视为陈旧数据，整体忽略，退回只看年级上限。
    """

    from mathbank.question_grade import grade_level, node_grade, source_grade_level

    level = grade_level(student_grade)
    chunks = _id_chunks(question_ids)
    if level is None or not chunks:
        return set()
    ceiling = effective_progress_ceiling(progress, level)
    ceiling_book = ceiling["book"] if ceiling else ""
    ceiling_no = ceiling["chapter_no"] if ceiling else 0
    ceiling_level = ceiling["level"] if ceiling else None
    blocked: set[int] = set()
    node_levels: dict[str, float | None] = {}
    node_chapters: dict[str, tuple[str, int | None]] = {}
    conn = _conn()
    try:
        for chunk in chunks:
            marks = ",".join("?" for _ in chunk)
            try:
                rows = conn.execute(
                    "SELECT question_id, node_id FROM question_k12_labels"
                    " WHERE status='confirmed'"
                    " AND label_role IN ('primary_concept','supporting_concept')"
                    f" AND question_id IN ({marks})",
                    chunk,
                ).fetchall()
            except sqlite3.Error:
                rows = []
            for row in rows:
                node_id = str(row["node_id"] or "")
                if node_id not in node_levels:
                    node_levels[node_id] = node_grade(node_id)
                node_level = node_levels[node_id]
                if node_level is not None and node_level > level + 1e-9:
                    blocked.add(int(row["question_id"]))
                    continue
                if not ceiling_book:
                    continue
                if node_id not in node_chapters:
                    from mathbank.k12_shanghai_mapping import mapping_for_k12_node

                    mapping = mapping_for_k12_node(node_id) or {}
                    try:
                        chapter_no = int(mapping.get("chapter_number"))
                    except (TypeError, ValueError):
                        chapter_no = None
                    node_chapters[node_id] = (str(mapping.get("grade") or ""), chapter_no)
                book, chapter_no = node_chapters[node_id]
                if not book:
                    continue
                if node_level is not None and ceiling_level is not None and node_level > ceiling_level + 1e-9:
                    blocked.add(int(row["question_id"]))
                    continue
                if book == ceiling_book and (chapter_no is None or chapter_no > ceiling_no):
                    blocked.add(int(row["question_id"]))
            try:
                source_rows = conn.execute(
                    f"SELECT id, source FROM questions WHERE id IN ({marks})", chunk
                ).fetchall()
            except sqlite3.Error:
                source_rows = []
            for row in source_rows:
                source_level = source_grade_level(str(row["source"] or ""))
                if source_level is not None and source_level > level + 1e-9:
                    blocked.add(int(row["id"]))
    finally:
        conn.close()
    return blocked


def selection_filters(
    *,
    student_id: int = 0,
    skip_history: bool = True,
    history_days: int = 0,
    grade_ceiling: bool = True,
) -> dict:
    """归一化抽题过滤设置（``/api/written/preview`` 与创建接口共用）。"""

    def as_bool(value, default: bool) -> bool:
        if value is None:
            return default
        if isinstance(value, str):
            return value.strip().lower() not in {"", "0", "false", "no", "off"}
        return bool(value)

    try:
        sid = int(student_id or 0)
    except (TypeError, ValueError):
        sid = 0
    try:
        window = max(0, min(int(history_days or 0), 3650))
    except (TypeError, ValueError):
        window = 0
    return {
        "student_id": sid,
        "skip_history": as_bool(skip_history, True) and sid > 0,
        "history_days": window,
        "grade_ceiling": as_bool(grade_ceiling, True),
    }


def _blocked_for_selection(pool_ids: set[int], filters: dict) -> tuple[set[int], set[int], dict]:
    """返回 (年级/进度剔除的题号, 出过的题号, 给前端看的统计)。"""

    wanted = [value for value in pool_ids or [] if value]
    grade_blocked: set[int] = set()
    history_blocked: set[int] = set()
    grade_text = student_grade_text(filters.get("student_id") or 0)
    progress = student_learning_progress(filters.get("student_id") or 0)
    if bool(filters.get("grade_ceiling")):
        grade_blocked = grade_blocked_question_ids(wanted, grade_text, progress=progress)
    else:
        # 关掉年级上限时进度也不生效：老师要的是「不过滤」。
        progress = None
    if bool(filters.get("skip_history")):
        history_blocked = student_history_question_ids(
            filters.get("student_id") or 0, filters.get("history_days") or 0
        )
    progress_note = ""
    if isinstance(progress, dict):
        from mathbank.question_grade import grade_level

        effective = effective_progress_ceiling(progress, grade_level(grade_text))
        if effective is not None:
            progress_note = f"{effective['book']}·{progress.get('chapter')}"
    stats = {
        "grade_ceiling": bool(filters.get("grade_ceiling")),
        "student_grade": grade_text,
        "grade_known": bool(grade_text),
        "skip_history": bool(filters.get("skip_history")),
        "history_days": int(filters.get("history_days") or 0),
        "skipped_grade": len(grade_blocked & pool_ids),
        "skipped_history": len(history_blocked & pool_ids),
        "progress_label": progress_note,
    }
    return grade_blocked, history_blocked, stats


def select_questions(
    concepts: list[dict],
    outline: str = "k12",
    *,
    filters: dict | None = None,
) -> tuple[list[dict], list[str], list[dict], dict]:
    """concepts: [{id, count, level}]；返回排好的题目、错误提示、缺题提示、过滤统计。

    「缺题」只作提示（``shortages``），不是错误：老师会在预览里手工删题、换题，
    某个知识点少出几道是常态，不该因此拦住出题或标成红色报错。
    ``warnings`` 只留给真正需要老师处理的问题（目前为空，保留字段兼容旧调用）。

    ``filters`` 见 :func:`selection_filters`：默认开启「不出这个学生出过的题」
    与「不高于学生年级」。两道过滤都在抽题池上做，不动题库数据。
    """

    settings = selection_filters(**(filters or {}))
    warnings: list[str] = []
    shortages: list[dict] = []
    conn = _conn()
    try:
        pools = _fetch_questions(conn, [item["id"] for item in concepts], kind=outline)
    finally:
        conn.close()

    pool_ids = {int(question["id"]) for pool in pools.values() for question in pool}
    grade_blocked, history_blocked, stats = _blocked_for_selection(pool_ids, settings)
    excluded = grade_blocked | history_blocked

    used: set[int] = set()
    seen: set[str] = set()
    picked: list[dict] = []
    for item in concepts:
        want = max(0, int(item.get("count") or 0))
        if want <= 0:
            continue
        raw_pool = pools.get(item["id"]) or []
        skipped_here = len([question for question in raw_pool if question["id"] in excluded])
        pool = [question for question in raw_pool if question["id"] not in excluded]
        level_spec = _normalize_level_spec(item.get("level") or "any")
        got = _pick_for_concept(pool, want, level_spec, used, seen)
        if len(got) < want:
            low, high, _target = _level_bounds(level_spec)
            scope_levels = {f"level_{n}" for n in range(low, high + 1)}
            available = len([q for q in pool if q["difficulty"] in scope_levels]) if level_spec != "any" else len(pool)
            low_name = DIFFICULTY_NAMES.get("level_%d" % low, "")
            high_name = DIFFICULTY_NAMES.get("level_%d" % high, "")
            if level_spec == "any":
                scope = ""
            elif low == high:
                scope = f"（限 {low_name}）"
            else:
                scope = f"（限 {low_name}～{high_name}）"
            skipped_note = ""
            if skipped_here:
                reasons = []
                if stats["grade_ceiling"]:
                    reasons.append("超纲")
                if stats["skip_history"]:
                    reasons.append("这个学生出过")
                skipped_note = (
                    f"（另有 {skipped_here} 道未计入：{'/'.join(reasons)}，"
                    "可在抽题过滤里关掉）"
                )
            shortages.append(
                {
                    "concept_id": str(item["id"]),
                    "concept_name": str(item.get("name") or ""),
                    "want": want,
                    "got": len(got),
                    "available": available,
                    "skipped": skipped_here,
                    "level": level_spec,
                    "scope": scope,
                    # 措辞刻意保持中性：这是提示，不是错误，更不影响生成作业。
                    "message": (
                        f"「{item.get('name') or item['id']}」题库里只找到 {available} 道"
                        f"{scope}，这次按 {len(got)} 道出（本来要 {want} 道）{skipped_note}"
                    ),
                }
            )
        for question in got:
            picked.append({**question, "concept_id": item["id"], "concept_name": item.get("name") or ""})
    return picked, warnings, shortages, stats


# ---------------------------------------------------------------------------
# LaTeX 排版
# ---------------------------------------------------------------------------


def _latex_escape(text: str) -> str:
    table = {
        "\\": r"\textbackslash{}",
        "&": r"\&",
        "%": r"\%",
        "$": r"\$",
        "#": r"\#",
        "_": r"\_",
        "{": r"\{",
        "}": r"\}",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
    }
    return "".join(table.get(char, char) for char in str(text or ""))


_MATH_SPAN = re.compile(r"\$\$[\s\S]{0,600}?\$\$|\$[^$\n]{0,400}?\$")
_TABULAR_SPAN = re.compile(
    r"\\begin\{(tabular\*?|tabularx|longtable)\}(\{(?:[^{}]|\{[^{}]*\})*\})?([\s\S]*?)\\end\{\1\}"
)
_TABULAR_ALIGN = re.compile(r"[lcrpXmb]")
# cases 环境本来就不吃 `&`：题库里 OCR 出来的 `\begin{cases} &&\begin{cases}` 会让
# TeX 报 Extra alignment tab。这里只清 cases 里的裸 `&`，matrix/array 照旧保留列分隔。
_CASES_SPAN = re.compile(r"\\begin\{cases\}[\s\S]*?\\end\{cases\}")
_EMPTY_ARRAY_SPEC = re.compile(r"(\\begin\{array\})\s*\{\s*\}")


def _table_column_count(spec: str) -> int:
    """从列格式里数声明了几列（`|c|c|` → 2，`{m{4em}X}` → 2）。"""

    core = str(spec or "").strip()
    if core.startswith("{") and core.endswith("}"):
        core = core[1:-1]
    # `m{4em}` / `p{3cm}` 这类列宽参数先去掉，再看还剩几个对齐符
    core = re.sub(r"\{[^{}]*\}", "", core)
    return len(_TABULAR_ALIGN.findall(core))


def _table_row_width(line: str) -> int:
    """这一行实际占了几列；`\\multicolumn{3}` 记成 3 列。"""

    width = 0
    spans = []
    for match in re.finditer(r"\\multicolumn\s*\{\s*(\d+)\s*\}", line):
        spans.append((match.start(), int(match.group(1))))
    if not spans:
        return line.count("&") + 1 if line.strip() else 0
    # 用「& 数量 + 1」为基线，再按 multicolumn 与 1 的差额修正
    plain_amp = line.count("&")
    for _pos, span in spans:
        plain_amp -= span - 1
    width = plain_amp + 1
    return max(width, max(span for _pos, span in spans))


def _widen_table(match: re.Match) -> str:
    """题库里有表格声明的列数少于实际写的列（例：#207 声明 7 列写了 8 列）。

    `&` 不再被转义之后这类表会直接报 `Extra alignment tab`，整份作业编不出来。
    这里把列格式补齐到实际需要的列数（全部 `c`，只是兜底，不改表内容）。
    """

    env, spec, body = match.group(1), match.group(2), match.group(3)
    if spec is None:
        return match.group(0)
    declared = _table_column_count(spec)
    needed = 0
    for line in re.split(r"\\\\", body):
        line = re.sub(r"\\(?:hline|cline\s*\{[^}]*\}|toprule|midrule|bottomrule)", "", line)
        needed = max(needed, _table_row_width(line))
    if needed <= declared:
        return match.group(0)
    core = spec.strip()
    inner = core[1:-1] if core.startswith("{") and core.endswith("}") else core
    missing = needed - declared
    # 保留原有格式，只补末尾缺的列；原格式带竖线时补出来的列也带竖线，
    # 否则 `|c|c|` 会变成 `|c|cc|`（列之间少了分隔线）。
    if inner.endswith("|"):
        extra = "|c" * missing
        new_inner = inner[: -1] + extra + "|"
    else:
        new_inner = inner + "c" * missing
    return "\\begin{%s}{%s}%s\\end{%s}" % (env, new_inner, body, env)


def _escape_plain_text(chunk: str, in_table: bool = False) -> str:
    """题干里 $...$ 之外是普通文字，这类字符不转义会直接编译失败：
    `_` 报 Missing $（填空题的空白线全是下划线）、`%` 把整行变成注释。

    `in_table` 为真时正在 tabular 环境里：``&`` 是列分隔符，转义成 ``\\&``
    会让整张表塌成一列，后面的 ``\\multicolumn`` 就直接报 Misplaced \\omit，
    所以表格内不碰 ``&``。
    """

    if not chunk:
        return ""
    # 连续的填空下划线画成一条线，比一串 \_ 好看
    chunk = re.sub(
        r"_{2,}",
        lambda m: r"\underline{\hspace{%.1fcm}}" % min(3.5, max(1.0, len(m.group(0)) * 0.3)),
        chunk,
    )
    chunk = re.sub(r"(?<!\\)_", r"\\_", chunk)
    if in_table:
        chunk = re.sub(r"(?<!\\)([%#])", r"\\\1", chunk)
    else:
        chunk = re.sub(r"(?<!\\)([%&#])", r"\\\1", chunk)
    chunk = re.sub(r"(?<!\\)\^", r"\\textasciicircum{}", chunk)
    return chunk


def _escape_non_math(text: str, in_table: bool = False) -> str:
    """只转义数学公式以外的部分，公式里的 _ 和 ^ 是下标上标，不能碰。"""

    parts: list[str] = []
    last = 0
    for match in _MATH_SPAN.finditer(text):
        parts.append(_escape_plain_text(text[last : match.start()], in_table))
        # 公式里也不能有裸 `%`：它是 TeX 的注释符，会把这一行剩下的内容（包括
        # 表格行尾的 `\\`）全吃掉，然后报 Misplaced \noalign。题库里确实有
        # `$(%)$`、`$250%$` 这种写法。
        span = re.sub(r"(?<!\\)%", r"\\%", match.group(0))
        # 数学环境里的连续下划线是 OCR 出来的空行（`$\angle AOD+\angle______$`），
        # TeX 会把 `_` 当下标起始符，报 Missing { inserted。画成填空线。
        span = re.sub(r"_{3,}", r"\\underline{\\hspace{2cm}}", span)
        # `\begin{array}{}` 这种空列格式会报 Missing # in alignment preamble，
        # 补成单列即可（题库里的这种嵌套数组都只放一行）。
        span = _EMPTY_ARRAY_SPEC.sub(r"\1{c}", span)
        # cases 不吃 `&`，清掉（matrix/array 里的 `&` 是真正的列分隔，必须留）
        span = _CASES_SPAN.sub(lambda m: m.group(0).replace("&", ""), span)
        parts.append(span)
        last = match.end()
    parts.append(_escape_plain_text(text[last:], in_table))
    return "".join(parts)


_CHOICES_ENV = re.compile(r"\\begin\{choices\}([\s\S]*?)\\end\{choices\}")
_CHOICE_LABELS = "ABCDEFGH"


def _choices_latex(body: str) -> str:
    r"""把选择题的 ``\begin{choices}…\end{choices}`` 排成 A/B/C/D 独立段落。

    模块二「导出为学生今日作业」会把卷面里的选择题也一起生成，原来的
    ``\item`` → ``\par`` 只留下选项文字，A/B/C/D 全丢了，老师在作业里对不上
    选项。这里按顺序补回标号；题目文字仍走 ``_stem_latex`` 的转义链路。
    """

    chunks: list[str] = []
    for index, raw in enumerate(re.split(r"\\item\b", str(body or ""))[1:]):
        text = raw.strip()
        if not text:
            continue
        label = _CHOICE_LABELS[index] if index < len(_CHOICE_LABELS) else ""
        prefix = rf"\par\noindent\textbf{{{label}.}}~" if label else r"\par\noindent"
        chunks.append(prefix + _stem_latex(text))
    return "".join(chunks)


def _split_choices(content: str) -> tuple[str, str]:
    """把题干里的第一个 choices 环境拆出来，返回 ``(题干, 选项体)``。

    选择题的配图应该出现在题干后面、选项前面；如果整段交给 ``_stem_latex``
    再在题末追加插图，图片会掉到四个选项后面。
    """

    text = str(content or "")
    match = _CHOICES_ENV.search(text)
    if match is None:
        return text, ""
    rest = text[: match.start()] + "\n" + text[match.end() :]
    return rest, match.group(1)


def _stem_latex(content: str) -> str:
    text = str(content or "")
    # 极少见但确实存在的不可打印控制字符（0x7F 等，OCR/复制残留）：xelatex 会直接
    # 报「Text line contains an invalid character」并中止整份 PDF。
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text)
    text = handout_text.repair_stray_math_brace(text)

    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    # 选择题选项补回 A/B/C/D 标号（build_latex 会先拆出来排版；这里兜住其它调用方）
    text = _CHOICES_ENV.sub(lambda match: "\n" + _choices_latex(match.group(1)) + "\n", text)
    text = text.replace(r"\begin{choices}", "").replace(r"\end{choices}", "")
    text = re.sub(r"\\item\b", r"\\par", text)
    text = re.sub(r"\\fillin\s*\{?\s*\}?", r"\\underline{\\hspace{2cm}}", text)
    # 库里少量题干把换行存成了字面量 `\n`（不是换行符）。TeX 会把它当成
    # 未定义命令 `\n` 直接报错，所以先还原成真换行；`\neq`、`\ne` 这类正常
    # 命令后面跟字母，不会被这条规则吃掉。
    text = re.sub(r"\\n(?![a-zA-Z])", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = _TABULAR_SPAN.sub(_widen_table, text.strip())
    # 表格整块单独处理：表内 `&` 是列分隔符，不能被转义成 `\&`
    out: list[str] = []
    last = 0
    for match in _TABULAR_SPAN.finditer(text):
        out.append(_escape_non_math(text[last : match.start()]))
        out.append(_escape_non_math(match.group(0), in_table=True))
        last = match.end()
    out.append(_escape_non_math(text[last:]))
    # 题库里的 Unicode 数学符号在 XeLaTeX 里没有字形：正文里 CJK 字体没有
    # ∠⊥△ 这些数学符号，公式里 Latin Modern Math 也没被显式声明成数学字体，
    # 两边都会印成 U+FFFF 豆腐块（2026-11-17「垂直符号打印后消失」）。统一换成
    # 等价 LaTeX 命令，见 mathbank.latex_symbols。
    #
    # 必须放在 _escape_plain_text 之后：那里会把正文里的 `^` 转成
    # \textasciicircum{}，而符号替换出来的 `{}^{\circ}` 需要一个真的 `^`。
    return latex_symbols.normalize("".join(out))


_SUBPART_RE = re.compile(r"[（(]\s*([1-9])\s*[）)]")


def _subpart_count(content: str) -> int:
    """题干里有几个小问（(1)(2)(3) / （1）（2））。

    小问越多，学生要写的东西越多，所以每个小问额外加高。
    只认括号里的小整数，不会把 (2024) 这类年份误当成小问。
    """

    seen = set()
    for match in _SUBPART_RE.finditer(str(content or "")):
        seen.add(match.group(1))
    return len(seen)


def _box_height_cm(question: dict) -> float:
    """这道题该留多高的答题区（厘米）。

    解答题：难度基准 + 答案长度（步骤越多越费纸）+ 小问数量，最后夹到
    ``BOX_HEIGHT_MAX_CM``，避免单个框吃掉大半页。目标是一页能排两道标准
    解答题（老师 2026-11-20：纸浪费太多）。

    选择题只需要写下所选字母（A/B/C/D），填空题只要写最终答案，两者都按
    解答题的基准留地方会一页只排得下一题，所以各自单独收敛成小框。
    ``type`` 来自题目池条目，作业详情里也可能只有列名式 ``question_type``。
    """

    qtype = str(question.get("type") or question.get("question_type") or "")
    if qtype in ("single_choice", "multi_choice"):
        return CHOICE_BOX_HEIGHT_CM
    if qtype == "fill_in_blank":
        # 只看【答案】那一段：详解再长学生也只抄最终答案。
        final = re.sub(r"\s+", "", _answer_sections(question.get("answer") or "")["answer"])
        return min(
            FILL_BOX_HEIGHT_CM + (0.6 if len(final) > 60 else 0.0),
            FILL_BOX_HEIGHT_MAX_CM,
        )
    base = BOX_HEIGHT_CM.get(question["difficulty"], 6.4)
    answer_len = len(re.sub(r"\s+", "", question.get("answer") or ""))
    if answer_len > 900:
        base += 3.0
    elif answer_len > 500:
        base += 1.5
    # 第 2 个小问起每个 +1.0cm（第 1 个已经含在基准里）
    extra_parts = max(0, _subpart_count(question.get("content") or "") - 1)
    base += 1.0 * extra_parts
    return min(base, BOX_HEIGHT_MAX_CM)


def _effective_box_height(question: dict) -> float:
    """排版实际使用的答题区高度。

    ``box_height_cm`` 是 ``_render_homework`` 的临时覆盖值：第一题长到第 1 页
    只剩页眉时，会按溢出量把它压一点，让标题和第一题落在同一页。它只影响
    这次排版，不写回题目。

    覆盖值只能把答题区压小：选择题 / 填空题本来就只有 2cm 出头，不能被这个
    下限抬成解答题的高度（否则又回到一页一题）。
    """

    natural = _box_height_cm(question)
    override = question.get("box_height_cm")
    if override is not None:
        try:
            value = float(override)
        except (TypeError, ValueError):
            value = None
        if value is not None:
            return max(BOX_HEIGHT_MIN_CM, min(value, natural, BOX_HEIGHT_MAX_CM))
    return natural


# ---------------------------------------------------------------------------
# 卷子末页：学生入口（上传作业）二维码
#
# 老师把作业卷子打印出来发给学生，卷子最后补一页二维码：扫 ``/student/`` → 填名字
# → 首页「上传作业」→ 把写完的作业拍清楚传上来；顶部还能切到「每日闯关」。
# 这张码全班共用、不按学生区分，所以换学生、重新排版都不用重新生成。
#
# 这一页没有答题框，``extract_layout`` 会把总页数算多一页，因此用
# ``_trim_upload_page`` 把它排除在「学生要拍几页」之外。
# ---------------------------------------------------------------------------
UPLOAD_QR_WIDTH_CM = 4.6
# 首页标题旁边那张小码：只放码、不放文字（老师要求「学生的标题旁边放一个小的」）。
# 2cm 印在 A4 上手机仍能扫，又不会把标题行挤成两行。
FIRST_PAGE_QR_WIDTH_CM = 2.0
FIRST_PAGE_QR_BLOCK_CM = 2.6


def _title_header_latex(title: str, subtitle: str, estimate: str, qr_image: str) -> str:
    """首页标题区：左边标题 + 副标题/建议时间，右边一个小二维码（没有码时和旧版一致）。

    二维码只有图，没有「上传作业」之类的说明文字——说明和网址留在末页那一页。
    """

    title_line = "{\\fontsize{22}{26}\\selectfont\\bfseries\\color{ink}" + _latex_escape(title) + "}"
    sub_line = "{\\small\\color{muted}" + _latex_escape(subtitle) + estimate + "}"
    if not qr_image:
        return title_line + "\\par\\vspace{3pt}\n" + sub_line + "\\par\\vspace{6pt}\n"
    return (
        "\\noindent\n"
        "\\begin{minipage}[c]{\\dimexpr\\textwidth-" + f"{FIRST_PAGE_QR_BLOCK_CM}" + "cm\\relax}\n"
        + title_line
        + "\\par\\vspace{3pt}\n"
        + sub_line
        + "\\par\n"
        + "\\end{minipage}\\hfill\n"
        + "\\begin{minipage}[c]{" + f"{FIRST_PAGE_QR_BLOCK_CM}" + "cm}\\raggedleft\n"
        + "\\includegraphics[width=" + f"{FIRST_PAGE_QR_WIDTH_CM}" + "cm]{" + qr_image + "}\\par\n"
        + "\\end{minipage}\\par\\vspace{6pt}\n"
    )


def _upload_qr_latex(qr_image: str, url: str = "") -> str:
    """末页二维码的 LaTeX；没有可用二维码时返回空串（照样出卷，不因为少一页报错）。"""

    if not qr_image:
        return ""
    fallback = (f"\n{{\\footnotesize\\color{{muted}}扫不出码就在浏览器打开 {url}}}" if url else "")
    return rf"""
\par\ifdim\pagetotal>0pt\newpage\fi
\vspace*{{\fill}}
\begin{{center}}
{{\fontsize{{20}}{{26}}\selectfont\bfseries\color{{ink}}上传作业}}\par\vspace{{12pt}}
\includegraphics[width={UPLOAD_QR_WIDTH_CM}cm]{{{qr_image}}}\par\vspace{{12pt}}
\begin{{minipage}}{{0.88\textwidth}}\centering\small\color{{muted}}
用手机扫这个码，填上自己的名字就进「上传作业」：把写完的作业拍清楚传上来，老师批改时看的就是你拍的这几页。页面顶部还能切到「每日闯关」做题。
\end{{minipage}}\par\vspace{{12pt}}
{{\small\color{{ink}}名字：和这份卷子上写的一致（一个字都不能差）}}\par\vspace{{4pt}}
{{\small\color{{ink}}密码：不用密码，只填名字。}}{fallback}
\end{{center}}
\vspace*{{\fill}}
"""


def _entry_qr_path() -> Path | None:
    """卷子末页那张码：全班共用一张，按地址缓存在 uploads/written/_assets。"""

    path, _url = student_entry.cached_qr(WRITTEN_ROOT / "_assets")
    return path


def _trim_upload_page(layout: list[dict]) -> list[dict]:
    """末页二维码不用学生拍：页数以最后一个答题框所在页为准。

    ``extract_layout`` 拿 PDF 总页数当 ``page_count``，加了二维码页就会多一页，
    学生上传页会显示「共 N+1 页」。二维码页没有答题框，所以只要总页数比最后
    一个答题框的页码多，就按答题框收口；答题框本身一个都不动。
    """

    if not layout:
        return layout
    last_page = max(int(box.get("page") or 0) for box in layout)
    pages = int(layout[0].get("page_count") or 0)
    if pages > last_page + 1:
        layout[0]["page_count"] = last_page + 1
    return layout


def _day_divider_latex(day: int, start: int, end: int, count: int, first: bool) -> str:
    """每一天开头的分割线 + 「第 N 天」标题。

    第 2 天起另起一页：学生每天拍的是「这一天」的那几页，如果两天混在同一页，
    照片里必然同时出现两天的题，按天识别时就会被判成「漏拍」。另起一页既让
    分割线更清楚，也保证每一天的题只落在自己的页里。
    """

    label = f"第 {int(day)} 天 · 第 {int(start)} 至 {int(end)} 题（共 {int(count)} 题）"
    prefix = "" if first else "\\newpage\n"
    return (
        prefix
        + "\\par\\needspace{5\\baselineskip}\\noindent"
        + "{\\large\\bfseries\\color{accent}" + label + "}\\par\\vspace{2pt}\n"
        + "{\\color{accent}\\hrule height 1pt}\\par\\vspace{8pt}\n"
    )


def build_latex(title: str, subtitle: str, questions: list[dict], estimated_minutes: int = 0,
                qr_image: str = "", qr_url: str = "", split_days: int = 0) -> str:
    # 预估时间放在首页标题行的右端，不额外占一行，避免把第一题挤到下一页
    estimate = ""
    if int(estimated_minutes or 0) > 0:
        estimate = (
            "\\hfill{\\bfseries\\color{accent}建议完成时间："
            + str(int(estimated_minutes))
            + " 分钟}"
        )
    # 分天：题号仍然是 1..N 连续（照片认题、批改、报告都按题号走），
    # 只在每天第一题前插一条分割线；每天从新的一页开始（第 1 天除外）。
    day_plan = split_day_plan(len(questions), split_days)
    day_rows = {int(row["from"]): row for row in day_plan}
    blocks: list[str] = []
    for index, question in enumerate(questions, start=1):
        day_row = day_rows.get(index)
        if day_row:
            blocks.append(
                _day_divider_latex(
                    int(day_row["day"]),
                    int(day_row["from"]),
                    int(day_row["to"]),
                    int(day_row["count"]),
                    first=(index == 1),
                )
            )
        height = _effective_box_height(question)
        images = [item for item in (question.get("images") or []) if isinstance(item, str) and item]
        figure = ""
        if images:
            name = os.path.basename(images[0])
            # 用 height 约束，避免图片把答题区挤到下一页
            figure = (
                "\n\\par\\vspace{4pt}\\noindent\\includegraphics[height=5.2cm,width=0.5\\textwidth,"
                f"keepaspectratio]{{{name}}}\\par"
            )
        # 选择题：题干 → 配图 → A/B/C/D 选项。图片不能落到选项后面。
        stem_content, choices_body = _split_choices(question["content"])
        choices = ""
        if choices_body:
            choices = "\n" + _choices_latex(choices_body) + "\n"
        blocks.append(
            "\n".join(
                [
                    rf"\noindent\begin{{minipage}}{{\linewidth}}",
                    r"\setlength{\parindent}{0pt}",
                    # 白色短竖线是「整道题切图」的上边界：\smash 让它不占行高，
                    # 位置在题目第一行左侧 3pt 宽的空白里，纸面上完全看不见。
                    r"\noindent\llap{\smash{\color{white}\rule{3pt}{12pt}}}\qnum{" + str(index) + "}\hangindent=2.4em\hangafter=1 "
                    + _stem_latex(stem_content)
                    + figure
                    + choices,
                    r"\par\vspace{6pt}",
                    r"\answerbox{" + f"{height:.1f}" + "}",
                    r"\end{minipage}\par\vspace{12pt}",
                ]
            )
        )

    body = "\n".join(blocks)
    header = _title_header_latex(title, subtitle, estimate, qr_image)
    qr_page = _upload_qr_latex(qr_image, qr_url)
    symbol_preamble = latex_symbols.preamble()
    return rf"""\documentclass[11pt,a4paper]{{ctexart}}
\usepackage[margin=1.8cm,top=1.6cm,bottom=1.6cm]{{geometry}}
\usepackage{{amsmath,amssymb,graphicx}}
\usepackage{{xcolor}}
\usepackage{{needspace}}
\usepackage{{fancyhdr}}
\usepackage{{multirow}}
\usepackage{{tikz}}
%CJKcharclass setup 之后统一补齐题库题干里出现过的宏，缺一个就整份 PDF 编译失败
\xeCJKsetup{{CJKmath=true}}
\xeCJKDeclareCharClass{{CJK}}{{`①->`⑳}}
% 兜底：表里没收录的数学符号也让 xeCJK 走 CJK 字体（CJK 字体里有的就能印出来），
% 否则 XeLaTeX 直接给 U+FFFF 豆腐块。
\xeCJKDeclareCharClass{{CJK}}{{"00B0, "00B1, "00D7, "00F7, "2032->"2033, "203B,}}
\xeCJKDeclareCharClass{{CJK}}{{"2190->"21FF, "2200->"22FF, "2300->"23FF,}}
\xeCJKDeclareCharClass{{CJK}}{{"25A0->"25FF, "2600->"26FF, "2A00->"2AFF}}
% 浏览器预览把尖括号换成 \lt / \gt，题库里确实存着它们；exam-zh 那边也这么补。
\providecommand{{\lt}}{{\mathrel{{<}}}}
\providecommand{{\gt}}{{\mathrel{{>}}}}
% \fillincm / \fillinm / \fillindm / \fillinkm / \fillins / \fillint 是 OCR 带单位
% 的填空线（可能后面紧跟 . ． ， $ 或文字，所以不能只认裸 \fillin）。
\providecommand{{\fillincm}}{{\underline{{\hspace{{2cm}}}}cm}}
\providecommand{{\fillinm}}{{\underline{{\hspace{{2cm}}}}m}}
\providecommand{{\fillindm}}{{\underline{{\hspace{{2cm}}}}dm}}
\providecommand{{\fillinkm}}{{\underline{{\hspace{{2cm}}}}km}}
\providecommand{{\fillins}}{{\underline{{\hspace{{2cm}}}}s}}
\providecommand{{\fillint}}{{\underline{{\hspace{{2cm}}}}t}}
% 题库里的简写与少见的弧/角写法，缺定义会让整份 PDF 直接编译失败。
\providecommand{{\ang}}{{\angle}}
\providecommand{{\wideparen}}[1]{{\overset{{\frown}}{{#1}}}}
\providecommand{{\plusmn}}{{\pm}}
% ▱ / ◆ 这类符号 TeX 自带字体里没有字形，见 mathbank.latex_symbols
{symbol_preamble}
\IfFontExistsTF{{Microsoft YaHei}}{{\setCJKmainfont{{Microsoft YaHei}}}}{{%
  \IfFontExistsTF{{Noto Sans CJK SC}}{{\setCJKmainfont{{Noto Sans CJK SC}}}}{{%
    \IfFontExistsTF{{Noto Serif CJK SC}}{{\setCJKmainfont{{Noto Serif CJK SC}}}}{{}}}}}}%
\definecolor{{ansline}}{{HTML}}{{B9C6DC}}
\definecolor{{ink}}{{HTML}}{{111827}}
\definecolor{{muted}}{{HTML}}{{6B7280}}
\definecolor{{accent}}{{HTML}}{{6D28D9}}
\pagestyle{{fancy}}\fancyhf{{}}
\renewcommand{{\headrulewidth}}{{0pt}}
\fancyfoot[C]{{\small\color{{muted}}{_latex_escape(title)} · 第 \thepage\ 页}}
\setlength{{\parindent}}{{0pt}}
\newcommand{{\qnum}}[1]{{\bfseries\color{{accent}}#1.}}
\newcommand{{\answerbox}}[1]{{%
  \noindent{{\color{{ansline}}\framebox[\textwidth]{{%
    \parbox[t][#1cm][t]{{\dimexpr\textwidth-2\fboxsep-2\fboxrule\relax}}{{\vspace{{0pt}}}}}}}}\par}}
\begin{{document}}
{header}{{\color{{accent}}\hrule height 1pt}}
\vspace{{12pt}}
{body}
{qr_page}\end{{document}}
"""


def _tex_error_summary(log: str) -> str:
    """TeX 的日志关键信息在 `!` 行，直接给尾部 1500 字只会看到一堆宏包加载记录。"""

    lines = log.splitlines()
    for index, line in enumerate(lines):
        if line.startswith("!"):
            context = "\n".join(lines[index : index + 8])
            return context[:900]
    return log[-900:]


def _find_xelatex() -> str:
    """本地是 MiKTeX（PATH 里不一定有），服务器在 /usr/bin。两处都试一遍。"""

    found = shutil.which("xelatex")
    if found:
        return found
    candidates = [
        "/usr/bin/xelatex",
        "/usr/local/bin/xelatex",

    ]
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    return ""


def _compile_pdf(tex: str, out_pdf: Path, image_paths: list[Path]) -> tuple[bool, str]:
    xelatex = _find_xelatex()
    if not xelatex:
        return False, "系统未安装 xelatex，无法生成作业 PDF"
    with tempfile.TemporaryDirectory(prefix="written_hw_") as temp_dir:
        temp = Path(temp_dir)
        for path in image_paths:
            if path.is_file():
                shutil.copy2(path, temp / path.name)
        tex_path = temp / "written.tex"
        tex_path.write_text(tex, encoding="utf-8")
        log = ""
        for _ in range(2):
            try:
                completed = subprocess.run(
                    [xelatex, "-interaction=nonstopmode", "-halt-on-error", "-no-shell-escape", tex_path.name],
                    cwd=str(temp),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    timeout=100,
                )
            except subprocess.TimeoutExpired:
                # 复杂 TikZ / 大图可能编过 100 秒：当成可读的排版失败，别把 500 抛给页面
                return False, "排版超时（xelatex 超过 100 秒仍未结束），这道题的公式或图形太复杂，换一道或先精简题干"
            log = completed.stdout.decode("utf-8", "replace")
            if completed.returncode != 0:
                return False, _tex_error_summary(log)
        pdf = temp / "written.pdf"
        if not pdf.is_file():
            return False, _tex_error_summary(log)
        out_pdf.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(pdf, out_pdf)
    return True, ""


def extract_layout(pdf_path: Path) -> list[dict]:
    """从 PDF 里认出每个答题框，返回带页码和比例坐标的列表（按阅读顺序）。"""

    import pymupdf

    boxes: list[dict] = []
    doc = pymupdf.open(str(pdf_path))
    try:
        for page_index, page in enumerate(doc):
            drawings = page.get_drawings()
            # 每道题第一行左侧的白色竖线：全题切图的上边界（旧 PDF 没有）
            question_marks: list[float] = []
            for drawing in drawings:
                color = drawing.get("color")
                if not color:
                    continue
                rect = drawing["rect"]
                if (
                    rect.height >= 7
                    and rect.width < 5
                    and rect.x0 < 70
                    and all(abs(color[i] - QMARK_RGB[i]) <= 0.02 for i in range(3))
                ):
                    question_marks.append(round(rect.y0, 2))
            question_marks.sort()
            page_box_start = len(boxes)
            segments: list[tuple[float, float, float]] = []
            for drawing in drawings:
                color = drawing.get("color")
                if not color or drawing.get("type") not in ("s", "fs"):
                    continue
                if any(abs(color[i] - ANS_LINE_RGB[i]) > 0.02 for i in range(3)):
                    continue
                rect = drawing["rect"]
                if rect.height <= 0.6 and rect.width > 60:
                    segments.append((round(rect.y0, 2), rect.x0, rect.x1))
            segments.sort()
            if len(segments) % 2 != 0:
                raise ValueError(f"第 {page_index + 1} 页答题框线条数量异常（{len(segments)} 条），无法定位答题区")
            for index in range(0, len(segments), 2):
                top = segments[index]
                bottom = segments[index + 1]
                if bottom[0] - top[0] < 20:
                    raise ValueError(f"第 {page_index + 1} 页答题框高度异常，无法定位答题区")
                x0 = min(top[1], bottom[1])
                x1 = max(top[2], bottom[2])
                boxes.append(
                    {
                        "page": page_index,
                        "x0": round(x0, 2),
                        "y0": round(top[0], 2),
                        "x1": round(x1, 2),
                        "y1": round(bottom[0], 2),
                        "fx0": round(x0 / page.rect.width, 5),
                        "fy0": round(top[0] / page.rect.height, 5),
                        "fx1": round(x1 / page.rect.width, 5),
                        "fy1": round(bottom[0] / page.rect.height, 5),
                    }
                )
            # 把每道题的起点（最近的白色标记）写进 layout；上传切图时从题目
            # 开头切到答题框底部，学生把解答写在题干旁边也能一起切进来。
            for box in boxes[page_box_start:]:
                question_top = None
                for mark in question_marks:
                    if mark < box["y0"] - 0.5:
                        question_top = mark
                    else:
                        break
                if question_top is not None:
                    box["qy0"] = round(question_top, 2)
                    box["qfy0"] = round(question_top / page.rect.height, 5)
        page_count = doc.page_count
    finally:
        doc.close()
    for index, box in enumerate(boxes, start=1):
        box["number"] = index
    if boxes:
        boxes[0]["page_count"] = page_count
    return boxes


# ---------------------------------------------------------------------------
# 创建 / 读取
# ---------------------------------------------------------------------------


def _answer_sections(answer: str) -> dict:
    """把 answer_markdown 拆成 答案 / 分析 / 详解 / 点睛。"""

    text = str(answer or "").strip()
    markers = ["【答案】", "【分析】", "【详解】", "【点睛】", "【解答】", "【解析】", "【知识点】"]
    positions = []
    for marker in markers:
        start = text.find(marker)
        if start >= 0:
            positions.append((start, marker))
    positions.sort()
    if not positions:
        return {"answer": text, "analysis": "", "detail": "", "summary": ""}
    result = {"answer": "", "analysis": "", "detail": "", "summary": ""}
    head = text[: positions[0][0]].strip()
    if head:
        result["answer"] = head
    for index, (start, marker) in enumerate(positions):
        end = positions[index + 1][0] if index + 1 < len(positions) else len(text)
        body = text[start + len(marker) : end].strip()
        if marker in ("【答案】",):
            result["answer"] = (result["answer"] + "\n" + body).strip()
        elif marker in ("【分析】", "【解析】"):
            result["analysis"] = (result["analysis"] + "\n" + body).strip()
        elif marker in ("【详解】", "【解答】"):
            result["detail"] = (result["detail"] + "\n" + body).strip()
        else:
            result["summary"] = (result["summary"] + "\n" + body).strip()
    if not result["answer"]:
        result["answer"] = result["detail"][:200] or "（见解析）"
    return result


def split_day_plan(total: int, days: int) -> list[dict]:
    """把 ``total`` 道连续题号按 ``days`` 天切开（老师口径：51 题分 5 天 = 10/10/10/10/11）。

    前几天平均分，余数全部给最后一天，所以每天的题号是连续区间、不会留空。
    ``days`` 小于 2 或大于题数（包括 0 题）时返回空列表 = 不分天。
    """

    try:
        total = int(total)
        days = int(days)
    except (TypeError, ValueError):
        return []
    if total < 2 or days < 2:
        return []
    days = min(days, total)
    base, remainder = divmod(total, days)
    plan: list[dict] = []
    start = 1
    for day in range(1, days + 1):
        count = base + (remainder if day == days else 0)
        plan.append({"day": day, "from": start, "to": start + count - 1, "count": count})
        start += count
    return plan


def normalize_split_days(value, total: int = 0) -> int:
    """校验老师选的天数；0/1 = 不分天。超过题数或上限直接给出可读错误。"""

    try:
        days = int(value or 0)
    except (TypeError, ValueError):
        return 0
    if days < 2:
        return 0
    if days > MAX_SPLIT_DAYS:
        raise ValueError(f"最多分 {MAX_SPLIT_DAYS} 天；题再多也建议分成更少的几天")
    if total and days > int(total):
        raise ValueError(f"这份作业一共 {int(total)} 题，最多只能分 {int(total)} 天")
    return days


def split_day_for_number(plan: list[dict], number: int) -> int:
    """题号属于第几天；没有分天 / 越界返回 0。"""

    for row in plan or []:
        if int(row["from"]) <= int(number) <= int(row["to"]):
            return int(row["day"])
    return 0


def _split_config(homework_id: int) -> dict:
    """读这份作业的分天设置，返回 ``{split_days, plan, total}``（纯读，不建表）。"""

    row = homework_row(homework_id)
    if row is None:
        return {"split_days": 0, "plan": [], "total": 0}
    config = _json(row["config_json"], {}) or {}
    try:
        days = int(config.get("split_days") or 0)
    except (TypeError, ValueError):
        days = 0
    total = len(_json(row["question_ids_json"], []))
    plan = split_day_plan(total, days)
    return {"split_days": len(plan) if len(plan) > 1 else 0, "plan": plan, "total": total}


def photo_limit(homework_id: int) -> int:
    """分天作业一天一批，总共允许更多照片；不分天仍是 15 张。"""

    return MAX_PHOTOS_SPLIT if _split_config(homework_id)["split_days"] else MAX_PHOTOS


def split_days_of_row(row, total: int) -> int:
    """从作业行里读分天数；题数变了（删题/换题）时按新题数保留同样的天数。"""

    config = _json((row or {}).get("config_json"), {}) or {}
    try:
        days = int(config.get("split_days") or 0)
    except (TypeError, ValueError):
        days = 0
    plan = split_day_plan(total, days)
    # 题数被删到比天数还少时按题数收口（split_day_plan 会夹），保持一致。
    return len(plan) if len(plan) > 1 else 0


def _subtitle_for(count: int, split_days: int = 0) -> str:
    if int(split_days or 0) > 1:
        return (
            f"共 {count} 题 · 分 {int(split_days)} 天完成：每天写完先上传当天的照片 "
            f"· 可在题目上或下方答题区作答"
        )
    return f"共 {count} 题 · 可在题目上或下方答题区作答"


def _question_image_paths(questions: list[dict]) -> list[Path]:
    paths: list[Path] = []
    for question in questions:
        for item in question.get("images") or []:
            if not isinstance(item, str) or not item:
                continue
            if item.startswith("/static/"):
                rel = item[len("/static/") :]
            elif item.startswith("static/"):
                rel = item[len("static/") :]
            else:
                rel = item.lstrip("/")
            path = STATIC_DIR / rel
            if path.is_file():
                paths.append(path)
    return paths


def _isolate_tex_failure(
    questions: list[dict],
    title: str,
    subtitle: str,
    estimated_minutes: int,
    image_paths: list[Path],
    probe_dir: Path,
    budget: list[int] | None = None,
    split_days: int = 0,
) -> list[int]:
    """整份编不出来时，二分定位到具体是哪几道题，方便老师直接换掉。

    每次只重编一半，失败那半继续二分，所以 30 道题最多多编 log2(30)≈5 次。
    ``budget`` 限制总重编次数，避免极端情况下拖成几十秒（超了就返回已定位到的）。
    """

    budget = budget if budget is not None else [8]
    if not questions:
        return []
    if budget[0] <= 0:
        return []
    budget[0] -= 1

    probe = probe_dir / "probe.pdf"
    ok, _message = _compile_pdf(
        build_latex(title, subtitle, questions, estimated_minutes, split_days=split_days), probe, image_paths
    )
    if ok:
        return []
    if len(questions) == 1:
        return [int(questions[0]["id"])]
    middle = len(questions) // 2
    return _isolate_tex_failure(
        questions[:middle], title, subtitle, estimated_minutes, image_paths, probe_dir, budget, split_days
    ) + _isolate_tex_failure(
        questions[middle:], title, subtitle, estimated_minutes, image_paths, probe_dir, budget, split_days
    )


def _first_question_page1_reduction(pdf_path: Path, layout: list[dict]) -> float:
    """第 1 页只有页眉时，算出第一题要压缩多少厘米才能回到第 1 页。

    大题作业的每道题是一个不可拆分的 minipage。第一题太长时 TeX 会把整题
    推到第 2 页，第 1 页只剩标题，学生拿到就是一张白页。这里量出第 1 页
    页眉底部、第 2 页第一题的实际高度，返回需要从答题区拿掉的厘米数。
    """

    if not layout or int(layout[0].get("page") or 0) == 0:
        return 0.0
    import pymupdf

    doc = pymupdf.open(str(pdf_path))
    try:
        first_page = doc[0]
        page_height = first_page.rect.height
        bottom_margin = 1.6 * 72 / 2.54
        header_bottom = 0.0
        for block in first_page.get_text("blocks"):
            if float(block[3]) < page_height - 60:
                header_bottom = max(header_bottom, float(block[3]))
        for drawing in first_page.get_drawings():
            rect = drawing["rect"]
            if float(rect.y1) < page_height - 60:
                header_bottom = max(header_bottom, float(rect.y1))
        if header_bottom <= 0:
            return 0.0
        available = page_height - bottom_margin - header_bottom - 12.0
        top_margin = 1.6 * 72 / 2.54
        first_block_height = float(layout[0]["y1"]) - top_margin
        reduction_pt = first_block_height - available + 6.0
        if reduction_pt <= 0:
            return 0.0
        return reduction_pt / (72 / 2.54)
    finally:
        doc.close()


def _render_homework(
    homework_id: int,
    title: str,
    subtitle: str,
    questions: list[dict],
    estimated_minutes: int = 0,
    split_days: int = 0,
) -> tuple[list[dict], Path]:
    """排版 → 编译 → 定位答题框。失败抛 ValueError，此时磁盘上的旧 PDF 保持不动。

    第一题太长时先编一次，量出它被挤到第 2 页的原因，压缩答题区后再编一次，
    避免第 1 页只剩一个标题（老师截图反馈过整页空白）。
    """

    folder = homework_dir(homework_id)
    pdf_path = folder / "paper.pdf"
    pending_pdf = folder / "paper.next.pdf"
    working = [dict(question) for question in questions]
    image_paths = _question_image_paths(working)
    # 末页「上传作业」二维码：全班共用一张，跟着卷子一起编进 PDF
    qr_url = student_entry.entry_url_or_default()
    qr_path = _entry_qr_path()
    qr_image = qr_path.name if qr_path else ""
    if qr_path is not None:
        image_paths.append(qr_path)
    latex = ""
    layout: list[dict] = []
    try:
        for attempt in range(3):
            latex = build_latex(
                title, subtitle, working, estimated_minutes,
                qr_image=qr_image, qr_url=qr_url, split_days=split_days,
            )
            ok, message = _compile_pdf(latex, pending_pdf, image_paths)
            if not ok:
                # 整份编不出来时，二分找出是哪几道题：老师只看到一行 TeX 日志根本不知道该换哪题。
                bad_ids: list[int] = []
                try:
                    with tempfile.TemporaryDirectory(prefix="written_probe_") as probe_dir:
                        bad_ids = _isolate_tex_failure(
                            working, title, subtitle, estimated_minutes, image_paths, Path(probe_dir),
                            split_days=split_days,
                        )
                except Exception:  # noqa: BLE001
                    bad_ids = []
                if bad_ids:
                    listed = "、".join(f"#{qid}" for qid in bad_ids[:6])
                    raise ValueError(
                        f"作业 PDF 生成失败：{message}\n换掉这几道题再试：{listed}"
                        f"（题库里它们的公式/表格本身排版不了，和你的操作无关）"
                    )
                raise ValueError(f"作业 PDF 生成失败：{message}")
            try:
                layout = _trim_upload_page(extract_layout(pending_pdf))
            except Exception as exc:  # noqa: BLE001
                raise ValueError(f"答题区定位失败：{exc}") from exc
            if len(layout) != len(working):
                raise ValueError(
                    f"答题区数量（{len(layout)}）和题目数量（{len(working)}）不一致，已中止"
                )
            # 第一题已经落在第 1 页（page=0）就正常收工；否则量出溢出量再试一次。
            if not layout or int(layout[0].get("page") or 0) == 0:
                break
            if attempt >= 2:
                break
            reduction = _first_question_page1_reduction(pending_pdf, layout)
            if reduction <= 0.2:
                break
            current = _effective_box_height(working[0])
            # 下限不能超过这道题原本的高度：选择题 / 填空题只有 2cm 出头，
            # 这里若按 MIN_AUTOBOX_CM 兜底反而会把小框抬成大题，越压越占地方。
            next_height = max(min(MIN_AUTOBOX_CM, current), current - reduction)
            if next_height >= current - 0.2:
                break
            working[0]["box_height_cm"] = next_height
        (folder / "paper.tex").write_text(latex, encoding="utf-8")
        shutil.copy2(pending_pdf, pdf_path)
        return layout, pdf_path
    finally:
        pending_pdf.unlink(missing_ok=True)

def _config_payload(
    concepts: list[dict],
    outline: str,
    origin: str,
    filters: dict | None,
    manual: bool,
    split_days: int = 0,
    extra_config: dict | None = None,
) -> dict:
    """写进 ``written_homeworks.config_json`` 的抽题记录。

    ``manual`` 为真（老师预览后按题号直接生成）时不再记过滤条件——那批题是
    人手工删/换过的，过滤开关没有真的生效，记下来反而误导以后回看。
    """

    payload = {
        "concepts": concepts,
        "outline": outline,
        "origin": str(origin or ""),
    }
    if int(split_days or 0) > 1:
        payload["split_days"] = int(split_days)
    if not manual:
        payload["filters"] = selection_filters(**(filters or {}))
    if extra_config:
        payload.update(extra_config)
    return payload


def create_homework(
    *,
    student_id: int,
    student_name: str,
    assign_date: str,
    title: str,
    concepts: list[dict],
    subtitle: str = "",
    outline: str = "k12",
    question_ids: list[int] | None = None,
    estimated_minutes: int = 0,
    origin: str = "",
    filters: dict | None = None,
    split_days: int = 0,
    extra_config: dict | None = None,
) -> dict:
    """question_ids 非空时直接用这批题（老师预览时删过题），否则按知识点现抽。

    ``origin=paper`` 表示这份作业是从模块二「导出为学生今日作业」生成的：
    只记在 ``config_json`` 里用于列表标注，不影响抽题与排版。
    ``origin=wrong_redo`` 表示这份作业由「错题重现」生成，``extra_config``
    记来源作业 id / 标题 / 日期，方便老师回看这批题是从哪份作业挑出来的。

    ``filters`` 与预览共用：老师预览后手工删/换的题不再复查过滤（那是人的决定），
    没有传 question_ids 时按同一套「跳过出过的题 / 年级上限」现抽。
    """

    ensure_schema()
    outline = str(outline or "k12").lower()
    if outline not in OUTLINE_KINDS:
        outline = "k12"

    warnings: list[str] = []
    if question_ids:
        # 老师已经在预览里手工删过题：就按剩下的出，不再按知识点题数补足，
        # 也不再提示「少了 N 道」——删题本身就是老师的决定。
        questions = questions_by_ids(question_ids)
        if not questions:
            raise ValueError("选中的题目都不可用了（可能已被删除或缺少答案），请重新预览")
        if len(questions) != len(list(dict.fromkeys(int(x) for x in question_ids if str(x).strip().isdigit()))):
            warnings.append("有题目在题库里已不可用，已跳过")
    else:
        questions, warnings, _shortages, _filter_stats = select_questions(
            concepts, outline=outline, filters=filters
        )
    if not questions:
        raise ValueError("没有选到题目：请检查知识点是否有可用题目（或把难度放宽）")

    # 分天：按最终落到卷子上的题数校验（被跳过/删掉的题不占天数）。
    requested_days = normalize_split_days(split_days, len(questions))
    split_days = requested_days if requested_days > 1 else 0
    subtitle = subtitle or _subtitle_for(len(questions), split_days)
    minutes = normalize_minutes(estimated_minutes)
    now = _now()
    conn = _conn()
    try:
        cursor = conn.execute(
            """
            INSERT INTO written_homeworks
              (student_id, student_name, title, assign_date, estimated_minutes, config_json,
               question_ids_json, layout_json, pdf_path, token, status, created_at, updated_at)
            VALUES (?,?,?,?,?,?,'[]','[]','',?,'published',?,?)
            """,
            (
                int(student_id or 0),
                student_name,
                title,
                assign_date,
                minutes,
                json.dumps(
                    _config_payload(
                        concepts, outline, origin, filters, bool(question_ids), split_days, extra_config
                    ),
                    ensure_ascii=False,
                ),
                uuid.uuid4().hex[:16],
                now,
                now,
            ),
        )
        homework_id = int(cursor.lastrowid)
        conn.commit()
    finally:
        conn.close()

    try:
        layout, pdf_path = _render_homework(homework_id, title, subtitle, questions, minutes, split_days)
    except ValueError:
        _delete_homework(homework_id)
        raise

    conn = _conn()
    try:
        conn.execute(
            "UPDATE written_homeworks SET question_ids_json=?, layout_json=?, pdf_path=?, updated_at=? WHERE id=?",
            (
                json.dumps([item["id"] for item in questions]),
                json.dumps(layout, ensure_ascii=False),
                str(pdf_path),
                _now(),
                homework_id,
            ),
        )
        conn.commit()
    finally:
        conn.close()

    return {
        "id": homework_id,
        "warnings": warnings,
        "layout": layout,
        "question_count": len(questions),
        "split_days": split_days,
        "days": split_day_plan(len(questions), split_days),
    }


def _rewrite_questions(homework_id: int, row, ids: list[int], removed: int = 0, added: int = 0, replaced: int = 0) -> dict:
    """编辑作业的统一落库路径：校验题目 → 重排 PDF → 重新定位答题区 → 更新题目列表。

    复用 create_homework / remove_questions 的排版链路，保证题号连续、答题区与
    PDF 一致；编译或定位失败时抛 ValueError，磁盘上的旧 PDF 与数据库旧值都不动。
    """

    if submission_row(homework_id) is not None:
        raise ValueError("这份作业学生已经上传作答，改动题目会让答题区和已切好的图错位；请先删除这份作业再重新出题")
    questions = questions_by_ids(ids)
    if not questions or len(questions) != len(ids):
        raise ValueError("有题目在题库里已不可用（可能被删除或没有答案），请换一道题")
    layout, pdf_path = _render_homework(
        homework_id,
        row["title"],
        _subtitle_for(len(questions)),
        questions,
        _minutes_of(row),
    )
    conn = _conn()
    try:
        conn.execute(
            "UPDATE written_homeworks SET question_ids_json=?, layout_json=?, pdf_path=?, updated_at=? WHERE id=?",
            (
                json.dumps([item["id"] for item in questions]),
                json.dumps(layout, ensure_ascii=False),
                str(pdf_path),
                _now(),
                int(homework_id),
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return {
        "id": int(homework_id),
        "removed": removed,
        "added": added,
        "replaced": replaced,
        "question_count": len(questions),
        "page_count": int(layout[0].get("page_count") or 0) if layout else 0,
    }


def remove_questions(homework_id: int, numbers: list[int]) -> dict:
    """从已生成的作业里删掉若干题，重新排版 PDF 并重排答题区。

    学生已经上传过照片时不允许删：页码和答题框会整体变化，切出来的图会对不上。
    """

    row = homework_row(homework_id)
    if row is None:
        raise ValueError("作业不存在")
    ids = _json(row["question_ids_json"], [])
    drop: set[int] = set()
    for raw in numbers or []:
        try:
            drop.add(int(raw))
        except (TypeError, ValueError):
            continue
    if not drop:
        raise ValueError("没有指定要删除的题号")
    keep = [qid for index, qid in enumerate(ids, start=1) if index not in drop]
    if len(keep) == len(ids):
        raise ValueError("要删除的题号不在这次作业里")
    if not keep:
        raise ValueError("至少要保留一道题；想全部不要请直接删除这份作业")
    return _rewrite_questions(homework_id, row, keep, removed=len(ids) - len(keep))


def replace_question(homework_id: int, *, number: int = 0, question_id: int = 0, new_question_id: int) -> dict:
    """把某一道题换成题库里的另一道题，题号与位置保持不变（对标备课台「换题」）。"""

    row = homework_row(homework_id)
    if row is None:
        raise ValueError("作业不存在")
    ids = _json(row["question_ids_json"], [])
    target_index = -1
    if int(number or 0) > 0:
        target_index = int(number) - 1
    elif int(question_id or 0) > 0:
        for index, qid in enumerate(ids):
            if int(qid) == int(question_id):
                target_index = index
                break
    if target_index < 0 or target_index >= len(ids):
        raise ValueError("要替换的题号不在这次作业里")
    new_id = int(new_question_id or 0)
    if new_id <= 0:
        raise ValueError("请选择一道新题")
    if new_id in [int(qid) for qid in ids]:
        raise ValueError("这道题已经在作业里了，请换一道别的题")
    updated = list(ids)
    updated[target_index] = new_id
    return _rewrite_questions(homework_id, row, updated, replaced=1)


def add_questions(homework_id: int, question_ids: list[int], after: int = 0) -> dict:
    """在指定题号之后插入若干道题（after=0 插到最前，缺省插到末尾）。"""

    row = homework_row(homework_id)
    if row is None:
        raise ValueError("作业不存在")
    ids = _json(row["question_ids_json"], [])
    incoming: list[int] = []
    for raw in question_ids or []:
        try:
            value = int(raw)
        except (TypeError, ValueError):
            continue
        if value > 0 and value not in incoming:
            incoming.append(value)
    if not incoming:
        raise ValueError("请先选择要加入的题目")
    existing = {int(qid) for qid in ids}
    incoming = [value for value in incoming if value not in existing]
    if not incoming:
        raise ValueError("这些题都已经在作业里了")
    position = len(ids) if int(after or 0) <= 0 else min(len(ids), int(after))
    updated = ids[:position] + incoming + ids[position:]
    return _rewrite_questions(homework_id, row, updated, added=len(incoming))


def set_estimated_minutes(homework_id: int, minutes) -> dict:
    """打印前改预估时间：重新排版首页，题目和题号都不变。

    和删题不同，这里不需要拦「学生已上传」：已上传的作答图当时就切好了，
    改首页文字不会让已切好的图错位（时间就放在原标题行里，也不额外占高度）。
    """

    ensure_schema()
    row = homework_row(homework_id)
    if row is None:
        raise ValueError("作业不存在")
    value = normalize_minutes(minutes)
    old_layout = _json(row["layout_json"], [])
    page_count = int(old_layout[0].get("page_count") or 0) if old_layout else 0
    new_pdf_path = ""
    if value != _minutes_of(row):
        ids = _json(row["question_ids_json"], [])
        questions = questions_by_ids(ids)
        if not questions:
            raise ValueError("这份作业的题目已不可用了，无法重新排版")
        split_days = split_days_of_row(row, len(questions))
        layout, pdf_path = _render_homework(
            homework_id,
            row["title"],
            _subtitle_for(len(questions), split_days),
            questions,
            value,
            split_days,
        )
        conn = _conn()
        try:
            conn.execute(
                "UPDATE written_homeworks SET estimated_minutes=?, layout_json=?, pdf_path=?, updated_at=? WHERE id=?",
                (
                    value,
                    json.dumps(layout, ensure_ascii=False),
                    str(pdf_path),
                    _now(),
                    int(homework_id),
                ),
            )
            conn.commit()
        finally:
            conn.close()
        page_count = int(layout[0].get("page_count") or 0) if layout else 0
        new_pdf_path = str(pdf_path)
    detail_row = {**row, "pdf_path": new_pdf_path or row["pdf_path"]}
    return {
        "id": int(homework_id),
        "estimated_minutes": value,
        "question_count": len(_json(row["question_ids_json"], [])),
        "page_count": page_count,
        "pdf_url": _pdf_url(detail_row),
    }


def _purge_written_wrong_entries(homework_id: int) -> None:
    """删作业时一并清掉它写进错题本的派生条目（以及墓碑）。

    只删派生记录；学生其它作业题的错题不受影响。错题本数据异常不应阻止删除
    作业本身，所以这里吞掉异常。
    """

    submission = submission_row(homework_id)
    if submission is None:
        return
    submission_id = -int(submission["id"])
    try:
        from mathbank.database import SessionLocal
        from mathbank.homework_service import (
            HomeworkWrongDismissal,
            HomeworkWrongEntry,
            ensure_table as ensure_homework_tables,
        )

        ensure_homework_tables()
        db = SessionLocal()
        try:
            db.query(HomeworkWrongEntry).filter_by(submission_id=submission_id).delete(
                synchronize_session=False
            )
            db.query(HomeworkWrongDismissal).filter_by(submission_id=submission_id).delete(
                synchronize_session=False
            )
            db.commit()
        finally:
            db.close()
    except Exception:  # noqa: BLE001 - 清理失败不能阻止删除作业
        pass


def _delete_homework(homework_id: int) -> None:
    _purge_written_wrong_entries(homework_id)
    folder = WRITTEN_ROOT / str(int(homework_id))
    if folder.is_dir():
        shutil.rmtree(folder, ignore_errors=True)
    conn = _conn()
    try:
        conn.execute("DELETE FROM written_submissions WHERE homework_id=?", (int(homework_id),))
        conn.execute("DELETE FROM written_homeworks WHERE id=?", (int(homework_id),))
        conn.commit()
    finally:
        conn.close()


def homework_row(homework_id: int) -> dict | None:
    conn = _conn()
    try:
        row = conn.execute("SELECT * FROM written_homeworks WHERE id=?", (int(homework_id),)).fetchone()
    finally:
        conn.close()
    return dict(row) if row is not None else None


def homework_by_token(token: str) -> dict | None:
    conn = _conn()
    try:
        row = conn.execute("SELECT * FROM written_homeworks WHERE token=?", (str(token or ""),)).fetchone()
    finally:
        conn.close()
    return dict(row) if row is not None else None


def graded_count(question_count: int, grading_json) -> int:
    """已批题数：只数落在 1..N 题号范围内、判定有效的记录（「忽略」也算已批）。"""

    total = int(question_count or 0)
    if total <= 0:
        return 0
    data = _json(grading_json, {}) or {}
    if not isinstance(data, dict):
        return 0
    count = 0
    for key, value in data.items():
        try:
            number = int(key)
        except (TypeError, ValueError):
            continue
        if not 1 <= number <= total or not isinstance(value, dict):
            continue
        if str(value.get("verdict") or "") in GRADE_LABELS:
            count += 1
    return count


def uploaded_day_count(split_days: int, pages_json) -> int:
    """分天作业已经传了几天（列表里显示「已传 2/3 天」；不分天返回 0）。"""

    days_total = int(split_days or 0)
    if days_total <= 1:
        return 0
    days = set()
    for item in _photo_items(_json(pages_json, []) or []):
        day = int(item.get("day") or 0)
        if day > 0:
            days.add(day)
    return len(days)


BEIJING_TZ = dt.timezone(dt.timedelta(hours=8))


def today_upload_summary(
    pages_json, *, today: dt.date | None = None
) -> tuple[int, str]:
    """今天（北京自然日）这份作业被上传了多少张照片、最后一次几点（``HH:MM``）。

    老师 2026-11-30 要求：进模块七先看到「今日上传的作业都有谁的」，把他们置顶。
    ``uploaded_at`` 是上传时写的北京时间（旋转 / 重新识别不会改它，补拍会新加一条），
    所以这里只按日期过滤，不关心题目是否已认出来。旧版逐页上传的条目没有
    ``kind=photo`` 但有 ``uploaded_at``，同样算一次上传（与「每日作业监测」同口径）。
    """

    target = today or dt.datetime.now(BEIJING_TZ).date()
    count = 0
    latest: dt.datetime | None = None
    for item in _json(pages_json, []) or []:
        if not isinstance(item, dict):
            continue
        raw = str(item.get("uploaded_at") or "").strip()
        if not raw:
            continue
        try:
            moment = dt.datetime.fromisoformat(raw)
        except (TypeError, ValueError):
            continue
        if moment.date() != target:
            continue
        count += 1
        if latest is None or moment > latest:
            latest = moment
    return count, (latest.strftime("%H:%M") if latest is not None else "")


def list_homeworks(limit: int = 100) -> list[dict]:
    """作业列表（老师端左栏按学生分组用）。

    除了作业本身，还带上 ``submitted``（是否已上传）、``graded_count``（已批几题）
    和 ``uploaded_days``（分天作业已传几天），这样按学生折叠时也能在组头上写
    「3 份 · 待批 1 · 待传 1」，不用点开每一份才知道进度。

    另带 ``today_upload_count`` / ``today_uploaded_at``：「今日已上传」置顶分区用
    （只按上传日期判断，未绑定学生的作业也能算进对应姓名分组）。
    """

    ensure_schema()
    conn = _conn()
    try:
        rows = conn.execute(
            """
            SELECT h.*, (SELECT COUNT(*) FROM written_submissions s WHERE s.homework_id = h.id) AS submitted
            FROM written_homeworks h ORDER BY h.id DESC LIMIT ?
            """,
            (int(limit),),
        ).fetchall()
        ids = [int(row["id"]) for row in rows]
        submissions: dict[int, dict] = {}
        if ids:
            marks = ",".join("?" for _ in ids)
            for sub in conn.execute(
                f"SELECT homework_id, grading_json, pages_json FROM written_submissions"
                f" WHERE homework_id IN ({marks})",
                ids,
            ):
                submissions[int(sub["homework_id"])] = dict(sub)
    finally:
        conn.close()
    result = []
    for row in rows:
        item = dict(row)
        config = _json(item.get("config_json"), {}) or {}
        item["question_count"] = len(_json(item["question_ids_json"], []))
        layout = _json(item["layout_json"], [])
        item["page_count"] = int(layout[0].get("page_count") or 0) if layout else 0
        # 组卷导出的作业在列表里标一下，老师一眼能分清「知识点自动出题」和「模块二卷面」
        item["origin"] = str(config.get("origin") or "")
        item["paper_mode"] = str(config.get("paper_mode") or "")
        item["split_days"] = split_days_of_row(item, item["question_count"])
        item["offline_title"] = str((config.get("offline_spec") or {}).get("title") or "")
        submission = submissions.get(int(item["id"])) or {}
        item["graded_count"] = graded_count(item["question_count"], submission.get("grading_json"))
        item["uploaded_days"] = uploaded_day_count(item["split_days"], submission.get("pages_json"))
        item["today_upload_count"], item["today_uploaded_at"] = today_upload_summary(
            submission.get("pages_json")
        )
        item.pop("layout_json", None)
        item.pop("question_ids_json", None)
        item.pop("pdf_path", None)
        item.pop("config_json", None)
        result.append(item)
    return result


def homework_questions(homework_id: int) -> list[dict]:
    row = homework_row(homework_id)
    if row is None:
        return []
    ids = _json(row["question_ids_json"], [])
    if not ids:
        return []
    conn = _conn()
    try:
        marks = ",".join("?" for _ in ids)
        rows = conn.execute(
            f"SELECT id, question_type, difficulty, content, answer_markdown, image_paths, source "
            f"FROM questions WHERE id IN ({marks})",
            ids,
        ).fetchall()
    finally:
        conn.close()
    by_id = {int(item["id"]): item for item in rows}
    result = []
    for index, qid in enumerate(ids, start=1):
        raw = by_id.get(int(qid))
        if raw is None:
            continue
        sections = _answer_sections(raw["answer_markdown"])
        result.append(
            {
                "number": index,
                "question_id": int(qid),
                "type": str(raw["question_type"]),
                "difficulty": str(raw["difficulty"] or ""),
                "difficulty_name": DIFFICULTY_NAMES.get(str(raw["difficulty"]), ""),
                "content": str(raw["content"] or ""),
                # 原始答案：批改后写错题本 / 导出 Word 要用完整 Markdown，不能只拿拆好的段落。
                "answer_markdown": str(raw["answer_markdown"] or ""),
                "source": str(raw["source"] or ""),
                "images": _json(raw["image_paths"], []),
                "answer": sections,
            }
        )
    return result


def submission_row(homework_id: int) -> dict | None:
    conn = _conn()
    try:
        row = conn.execute("SELECT * FROM written_submissions WHERE homework_id=?", (int(homework_id),)).fetchone()
    finally:
        conn.close()
    return dict(row) if row is not None else None


# ---------------------------------------------------------------------------
# 逐题批改（对 / 半对 / 不会 / 错 / 忽略 + 备注）
# ---------------------------------------------------------------------------


def _normalize_student_choice(value) -> str:
    """学生选答只保留 A-F 字母（选择题），按字母顺序去重。"""

    text = str(value or "").strip().upper()
    letters = "".join(sorted({char for char in text if char in "ABCDEF"}))
    return letters[:4]


def _normalize_grade(value) -> dict:
    """把一条批改记录收敛成 ``{"verdict": ..., "note": ..., "student_choice": ...}``。

    ``student_choice`` 是选择题「学生实际选了哪几项」，老师点选后写进报告做错因分析；
    非选择题 / 没点选时不写这个键，保持旧的批改记录格式不变。
    """

    if not isinstance(value, dict):
        return {}
    verdict = str(value.get("verdict") or "").strip()
    if verdict not in GRADE_LABELS:
        verdict = ""
    note = str(value.get("note") or "").strip()[:1000]
    choice = _normalize_student_choice(value.get("student_choice"))
    if not verdict and not note and not choice:
        return {}
    item = {"verdict": verdict, "note": note}
    if choice:
        item["student_choice"] = choice
    return item


def grading_map(submission: dict | None) -> dict[str, dict]:
    """读取并清洗 ``written_submissions.grading_json``，key 是题号字符串。"""

    if not submission:
        return {}
    raw = _json(submission.get("grading_json"), {}) or {}
    result: dict[str, dict] = {}
    for key, value in raw.items():
        try:
            number = int(key)
        except (TypeError, ValueError):
            continue
        if number <= 0:
            continue
        item = _normalize_grade(value)
        if item:
            result[str(number)] = item
    return result


def grading_counts(grading: dict[str, dict], total: int) -> dict:
    counts = {key: 0 for key in GRADE_VERDICTS}
    for item in grading.values():
        verdict = str(item.get("verdict") or "")
        if verdict in counts:
            counts[verdict] += 1
    graded = sum(counts.values())
    counts["ungraded"] = max(0, int(total) - graded)
    # 对外口径：计算错误-半对并入 half，计算错误-全错并入 wrong；
    # 逐档位字段仍保留，报告和导出想知道「其中计算错误几题」时用得到。
    counts["half_total"] = counts["half"] + counts["calc_half"]
    counts["wrong_total"] = counts["wrong"] + counts["calc_wrong"]
    counts["wrong_book"] = counts["half_total"] + counts["stuck"] + counts["wrong_total"]
    return counts


def _grade_entry_fields(question: dict) -> dict:
    """把一道作业题整理成错题本条目字段（题干 / 选项 / 答案 / 解析）。"""

    content = str(question.get("content") or "")
    stem, choices_body = _split_choices(content)
    options = []
    if choices_body:
        options = [
            re.sub(r"^\s*", "", part).strip()
            for part in re.split(r"\\item\b", choices_body)[1:]
            if part.strip()
        ]
    sections = question.get("answer") if isinstance(question.get("answer"), dict) else {}
    answer_text = str(sections.get("answer") or "").strip()
    explanation = "\n\n".join(
        str(sections.get(key) or "").strip()
        for key in ("detail", "analysis", "summary")
        if str(sections.get(key) or "").strip()
    )
    return {
        "question_type": str(question.get("type") or ""),
        "stem_markdown": stem.strip(),
        "options_markdown": "\n".join(options),
        "answer_markdown": answer_text,
        "explanation_markdown": explanation,
        "answer_text": re.sub(r"\$+", "", answer_text)[:500],
        "image_paths": question.get("images") or [],
    }


def _utc_from_local_text(value: str) -> dt.datetime:
    """written_* 表里的时间按北京时间写入；错题本按 UTC 存储，换过来才不会跨天。"""

    try:
        moment = dt.datetime.fromisoformat(str(value or "").strip())
    except ValueError:
        moment = dt.datetime.now()
    return (moment - dt.timedelta(hours=8)).replace(microsecond=0)


def sync_written_wrong_entries(homework_id: int) -> dict:
    """把这份作业里判为「半对 / 不会 / 错」的题写进学生的作业错题本。

    复用 ``homework_wrong_entries``，用**负数 submission_id** 和普通作业错题隔开：
    两张表的 id 各自从 1 开始，若共用正数会撞唯一约束、甚至被重新批改误删。
    删除墓碑（``homework_wrong_dismissals``）照旧按 submission_id + 题号生效。
    """

    from mathbank.database import SessionLocal, Student
    from mathbank.homework_service import (
        HomeworkWrongDismissal,
        HomeworkWrongEntry,
        ensure_table as ensure_homework_tables,
    )

    ensure_schema()
    row = homework_row(homework_id)
    submission = submission_row(homework_id)
    if row is None or submission is None:
        return {"synced": 0, "linked": False, "reason": "学生还没上传作答"}

    submission_id = -int(submission["id"])
    grading = grading_map(submission)
    student_id = int(row.get("student_id") or 0)
    if student_id <= 0:
        return {"synced": 0, "linked": False, "reason": "这份作业没有绑定学生，错题不会进入错题本"}

    questions = {int(item["number"]): item for item in homework_questions(homework_id)}
    title = str(row.get("title") or "大题作业")
    submitted_at = _utc_from_local_text(str(submission.get("created_at") or ""))

    ensure_homework_tables()
    db = SessionLocal()
    try:
        student = db.query(Student).filter_by(id=student_id).first()
        student_uuid = str(getattr(student, "student_uuid", "") or "")
        dismissed = {
            int(number or 0)
            for number, in db.query(HomeworkWrongDismissal.question_number).filter_by(
                submission_id=submission_id
            ).all()
        }
        db.query(HomeworkWrongEntry).filter_by(submission_id=submission_id).delete(
            synchronize_session=False
        )
        synced = 0
        for number_text, grade in sorted(grading.items(), key=lambda pair: int(pair[0])):
            verdict = str(grade.get("verdict") or "")
            if verdict not in WRONG_GRADES:
                continue
            number = int(number_text)
            if number in dismissed:
                continue
            question = questions.get(number)
            if question is None:
                continue
            fields = _grade_entry_fields(question)
            choice = str(grade.get("student_choice") or "")
            student_answer = (
                f"学生选答：{choice}（见作答照片，第 {number} 题）"
                if choice
                else f"见作答照片（第 {number} 题）"
            )
            db.add(
                HomeworkWrongEntry(
                    student_id=student_id,
                    student_uuid=student_uuid,
                    submission_id=submission_id,
                    district_slug="written",
                    district_name=title,
                    question_number=number,
                    question_type=fields["question_type"],
                    question_id=int(question.get("question_id") or 0),
                    stem_markdown=fields["stem_markdown"],
                    options_markdown=fields["options_markdown"],
                    answer_markdown=fields["answer_markdown"],
                    explanation_markdown=fields["explanation_markdown"],
                    answer_text=fields["answer_text"],
                    student_answer=student_answer,
                    teacher_note=str(grade.get("note") or "")[:1000],
                    written_homework_id=int(homework_id),
                    submitted_at=submitted_at,
                )
            )
            synced += 1
        db.commit()
        return {"synced": synced, "linked": True, "submission_id": submission_id}
    except Exception as exc:  # noqa: BLE001 - 错题本写失败不能把批改结果一起丢掉
        db.rollback()
        return {"synced": 0, "linked": False, "reason": f"错题本写入失败：{exc}"}
    finally:
        db.close()


def set_grading(
    homework_id: int,
    number: int,
    *,
    verdict: str | None = None,
    note: str | None = None,
    student_choice: str | None = None,
) -> dict:
    """改一道题的批改状态 / 备注 / 学生选答，并同步学生作业错题本。

    ``verdict=None`` 表示只改备注或选答，``note=None`` 表示只改判定，
    ``student_choice=None`` 表示不动学生选答（选择题 A-F，可多选）。
    """

    ensure_schema()
    row = homework_row(homework_id)
    if row is None:
        raise ValueError("作业不存在")
    submission = submission_row(homework_id)
    if submission is None:
        raise ValueError("学生还没上传作答，不能批改")
    total = len(_json(row.get("question_ids_json"), []))
    if number < 1 or number > total:
        raise ValueError(f"题号超出范围（共 {total} 题）")
    if verdict is not None and verdict not in ("", *GRADE_VERDICTS):
        raise ValueError("判定只能是 " + " / ".join(GRADE_VERDICTS))
    if student_choice is not None and not isinstance(student_choice, str):
        raise ValueError("student_choice 只接受字符串（例如 A 或 AB）")

    grading = grading_map(submission)
    current = grading.get(str(number), {})
    next_verdict = str(current.get("verdict") or "") if verdict is None else str(verdict or "")
    next_note = str(current.get("note") or "") if note is None else str(note or "").strip()[:1000]
    next_choice = (
        str(current.get("student_choice") or "")
        if student_choice is None
        else _normalize_student_choice(student_choice)
    )
    if next_verdict or next_note or next_choice:
        entry = {"verdict": next_verdict, "note": next_note}
        if next_choice:
            entry["student_choice"] = next_choice
        grading[str(number)] = entry
    else:
        grading.pop(str(number), None)

    conn = _conn()
    try:
        conn.execute(
            "UPDATE written_submissions SET grading_json=?, updated_at=? WHERE homework_id=?",
            (json.dumps(grading, ensure_ascii=False), _now(), int(homework_id)),
        )
        conn.commit()
    finally:
        conn.close()

    sync_result = sync_written_wrong_entries(homework_id)
    return {
        "homework_id": int(homework_id),
        "number": int(number),
        "grading": grading,
        "counts": grading_counts(grading, total),
        "wrong_book": sync_result,
    }


def written_wrong_items(homework_id: int) -> list[dict]:
    """导出用：这份作业里判为「半对 / 不会 / 错」的题，字段与作业错题本一致。"""

    ensure_schema()
    row = homework_row(homework_id)
    submission = submission_row(homework_id)
    if row is None or submission is None:
        return []
    grading = grading_map(submission)
    title = str(row.get("title") or "大题作业")
    submitted_at = _utc_from_local_text(str(submission.get("created_at") or ""))
    items: list[dict] = []
    for question in homework_questions(homework_id):
        number = int(question["number"])
        grade = grading.get(str(number)) or {}
        verdict = str(grade.get("verdict") or "")
        if verdict not in WRONG_GRADES:
            continue
        fields = _grade_entry_fields(question)
        items.append(
            {
                "question_number": number,
                "question_type": fields["question_type"],
                "district_name": title,
                "written_homework_id": int(homework_id),
                "submitted_at": submitted_at.isoformat() + "Z",
                "verdict": verdict,
                "verdict_label": GRADE_LABELS[verdict],
                "stem_markdown": fields["stem_markdown"],
                "options_markdown": fields["options_markdown"],
                "answer_markdown": fields["answer_markdown"],
                "explanation_markdown": fields["explanation_markdown"],
                # 题干只写「如图」时配图登记在题库 image_paths，导出 Word 必须带上。
                "image_paths": list(fields.get("image_paths") or []),
                "student_answer": f"见作答照片（第 {number} 题）",
                "teacher_note": str(grade.get("note") or "").strip(),
            }
        )
    return items


def _wrong_redo_month_day(assign_date: str) -> str:
    """把来源作业的 ``2026-11-27`` 写成「11月27日」；坏值退回今天。"""

    text = str(assign_date or "").strip()
    try:
        day = dt.date.fromisoformat(text)
    except ValueError:
        day = dt.date.today()
    return f"{day.month}月{day.day}日"


def create_wrong_redo_homework(source_homework_id: int) -> dict:
    """把一份作业里判为「半对 / 不会 / 错」的题，做成今天的一份「错题重现」。

    老师导出学生版错题后，学生要再把这几道题写一遍，就得有一份新的作业
    才能重新拍照上传。新作业：

    * 学生、题库题目与原作业一致，题号按原作业顺序重排为 1..N；
    * 布置日期是今天，标题写「学生名 · 11月27日错题重现」（日期取**原作业**的
      日期，说明这是哪天的错题），副标题写明「来自 … 作业的 N 道错题」；
    * ``origin=wrong_redo``，``config_json`` 记来源作业 id / 标题 / 日期，
      列表里标「错题重现」，课件页头的 outline 也显示「错题重现」；
    * 不复制原作业的批改记录、照片和错题本条目，新的作业从零开始。
    """

    ensure_schema()
    row = homework_row(source_homework_id)
    if row is None:
        raise ValueError("作业不存在")
    if int(row["student_id"] or 0) <= 0:
        raise ValueError("这份作业没有绑定学生，不能生成错题重现作业")
    submission = submission_row(source_homework_id)
    if submission is None:
        raise ValueError("这份作业学生还没上传作答，没有错题可以重现")
    grading = grading_map(submission)
    question_ids: list[int] = []
    for question in homework_questions(source_homework_id):
        number = int(question["number"])
        grade = grading.get(str(number)) or {}
        if str(grade.get("verdict") or "") not in WRONG_GRADES:
            continue
        question_id = int(question.get("question_id") or 0)
        if question_id > 0:
            question_ids.append(question_id)
    if not question_ids:
        raise ValueError("这份作业还没有判为「半对 / 不会 / 错」的题，不能生成错题重现")

    student_name = str(row["student_name"] or "学生")
    source_date = str(row["assign_date"] or "")
    month_day = _wrong_redo_month_day(source_date)
    title = f"{student_name} · {month_day}错题重现"
    today = dt.date.today().isoformat()
    subtitle = f"错题重现 · 来自 {month_day} 作业的 {len(question_ids)} 道错题 · 重做后拍照上传"
    result = create_homework(
        student_id=int(row["student_id"] or 0),
        student_name=student_name,
        assign_date=today,
        title=title,
        subtitle=subtitle,
        concepts=[],
        outline="legacy",
        question_ids=question_ids,
        estimated_minutes=0,
        origin="wrong_redo",
        extra_config={
            "source_homework_id": int(source_homework_id),
            "source_homework_title": str(row["title"] or ""),
            "source_assign_date": source_date,
        },
    )
    result.update(
        {
            "title": title,
            "assign_date": today,
            "source_homework_id": int(source_homework_id),
            "source_homework_title": str(row["title"] or ""),
        }
    )
    return result


def current_homework_for_student(student_id: int) -> dict | None:
    """学生端「每日解答题」入口：取该生最近一次作业 + 上传进度。

    只按 (assign_date, id) 倒序取一条：老师补发新作业后自然顶掉旧的，
    不需要学生自己在一堆链接里挑。
    """

    ensure_schema()
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT * FROM written_homeworks WHERE student_id=? AND status='published' "
            "ORDER BY assign_date DESC, id DESC LIMIT 1",
            (int(student_id),),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return None

    item = dict(row)
    layout = _json(item["layout_json"], [])
    page_count = int(layout[0].get("page_count") or 0) if layout else 0
    submission = submission_row(int(item["id"]))
    pages = _json(submission["pages_json"], []) if submission else []
    uploaded = {
        int(page.get("index") or 0)
        for page in pages
        if isinstance(page, dict) and page.get("uploaded", True)
    }
    uploaded_count = len([index for index in range(1, page_count + 1) if index in uploaded])
    state = photo_state(int(item["id"]))
    complete = bool(state.get("complete")) if state.get("mode") == "photos" else (
        page_count > 0 and uploaded_count >= page_count
    )
    covered = len(state.get("covered") or []) if state.get("mode") == "photos" else uploaded_count
    photo_count = len(state.get("photos") or []) if state.get("mode") == "photos" else 0
    return {
        "homework_id": int(item["id"]),
        "title": item["title"],
        "student_name": item["student_name"],
        "assign_date": item["assign_date"],
        "estimated_minutes": _minutes_of(item),
        "is_today": item["assign_date"] == dt.date.today().isoformat(),
        "token": item["token"],
        "question_count": len(_json(item["question_ids_json"], [])),
        "page_count": page_count,
        # 照片模式下学生一次传多张，闯关站入口按「照片张数 / 覆盖题数 / 还差几题」显示
        "upload_mode": state.get("mode") or "none",
        "uploaded_pages": uploaded_count,
        "uploaded_photos": photo_count,
        "uploaded_count": covered,
        "uploaded_questions": covered if state.get("mode") == "photos" else 0,
        "missing_questions": state.get("missing") or [],
        "split_days": int(state.get("split_days") or 0),
        "days": state.get("days") or [],
        "next_day": int(state.get("next_day") or 0),
        "complete": complete,
    }


def _pdf_url(row: dict) -> str:
    """PDF 会被重新排版覆盖，带上 mtime 才能让浏览器拿到新版。"""

    if not row.get("pdf_path"):
        return ""
    try:
        version = int(Path(row["pdf_path"]).stat().st_mtime)
    except OSError:
        version = 0
    return f"/api/written/homeworks/{int(row['id'])}/paper.pdf?v={version}"


def homework_detail(homework_id: int) -> dict | None:
    ensure_schema()
    row = homework_row(homework_id)
    if row is None:
        return None
    layout = _json(row["layout_json"], [])
    config = _json(row["config_json"], {}) or {}
    submission = submission_row(homework_id)
    pages = _json(submission["pages_json"], []) if submission else []
    crops = _json(submission["crops_json"], {}) if submission else {}
    grading = grading_map(submission)
    question_total = len(_json(row["question_ids_json"], []))
    split_days = split_days_of_row(row, question_total)
    day_plan = split_day_plan(question_total, split_days)
    photo_status = photo_state(homework_id)
    questions = homework_questions(homework_id)
    if day_plan:
        # 每道题属于第几天：批改页按天分组、学生上传页按天提示都用这个字段。
        for question in questions:
            question["day"] = split_day_for_number(day_plan, question.get("number"))
    origin = str(config.get("origin") or "")
    paper_mode = str(config.get("paper_mode") or "")
    answer_card_path = str(config.get("answer_card_path") or "")
    answer_key_path = str(config.get("answer_key_path") or "")
    def _aux_url(path_value: str, suffix: str) -> str:
        if not path_value:
            return ""
        try:
            version = int(Path(path_value).stat().st_mtime)
        except OSError:
            version = 0
        return f"/api/written/homeworks/{int(row['id'])}/{suffix}?v={version}"
    if origin == "offline":
        outline_label = "线下诊断卷"
    elif origin == "paper":
        outline_label = "模块二组卷"
    elif origin == "wrong_redo":
        outline_label = "错题重现"
    else:
        outline_label = OUTLINE_LABELS.get(str(config.get("outline") or "k12"), "K12 大纲")
    return {
        "id": int(row["id"]),
        "student_id": int(row["student_id"] or 0),
        "student_name": row["student_name"],
        "title": row["title"],
        "assign_date": row["assign_date"],
        "estimated_minutes": _minutes_of(row),
        "created_at": row["created_at"],
        "token": row["token"],
        "origin": origin,
        "outline": str(config.get("outline") or "k12"),
        "outline_label": outline_label,
        "concepts": config.get("concepts") or [],
        "upload_url": f"/written-upload?t={row['token']}",
        "pdf_url": _pdf_url(row),
        "paper_mode": paper_mode,
        "offline_spec": config.get("offline_spec") or None,
        "worksheet_pages": int(config.get("worksheet_pages") or 0),
        "answer_card_pages": int(config.get("answer_card_pages") or (layout[0].get("page_count") if layout else 0)),
        "answer_card_pdf_url": _aux_url(answer_card_path, "answer-card.pdf"),
        "answer_key_pdf_url": _aux_url(answer_key_path, "answer-key.pdf"),
        "page_count": (layout[0].get("page_count") if layout else 0),
        "split_days": split_days,
        # 每天带「已传几张 / 还差哪几题」的进度（teacher 批改页按天分组要用）
        "days": photo_status.get("days") or day_plan,
        "questions": questions,
        "layout": layout,
        "grading": grading,
        "grading_counts": grading_counts(grading, question_total),
        "wrong_book_linked": int(row["student_id"] or 0) > 0,
        "submission": (
            {
                "id": int(submission["id"]),
                "status": submission["status"],
                "pages": pages,
                "crops": crops,
                "created_at": submission["created_at"],
                # 整批照片：学生一次传多张 → AI 认题 → 漏题 / 重复核对结果
                **photo_status,
            }
            if submission
            else None
        ),
    }


# ---------------------------------------------------------------------------
# 上传照片 → 透视校正 → 按答题框切题
# ---------------------------------------------------------------------------


def _otsu_threshold(gray: np.ndarray) -> int:
    hist = np.bincount(gray.ravel(), minlength=256).astype(np.float64)
    total = hist.sum()
    if total <= 0:
        return 128
    weights_bg = np.cumsum(hist)
    weights_fg = total - weights_bg
    sums = np.cumsum(hist * np.arange(256))
    sum_all = sums[-1]
    with np.errstate(divide="ignore", invalid="ignore"):
        mean_bg = sums / weights_bg
        mean_fg = (sum_all - sums) / weights_fg
    variance = weights_bg * weights_fg * (mean_bg - mean_fg) ** 2
    variance = np.nan_to_num(variance, nan=0.0, posinf=0.0, neginf=0.0)
    return int(np.argmax(variance))


def _order_quad(points: list[list[float]]) -> list[list[float]]:
    """按 左上→右上→右下→左下 排序。"""

    center_x = sum(point[0] for point in points) / 4
    center_y = sum(point[1] for point in points) / 4
    ordered = sorted(points, key=lambda point: np.arctan2(point[1] - center_y, point[0] - center_x))
    # 从左上角开始（atan2 最小的通常在最左，取 sum 最小的作为起点）
    start = min(range(4), key=lambda index: ordered[index][0] + ordered[index][1])
    return [ordered[(start + index) % 4] for index in range(4)]


def _best_quad(hull: np.ndarray) -> list[list[float]]:
    """从凸包顶点里挑面积最大的四边形。"""

    points = [(float(x), float(y)) for x, y in hull]
    if len(points) > 26:
        # 顶点太多时先按极角均匀抽稀，避免组合爆炸
        center_x = sum(p[0] for p in points) / len(points)
        center_y = sum(p[1] for p in points) / len(points)
        buckets: dict[int, tuple[float, float]] = {}
        for point in points:
            angle = np.arctan2(point[1] - center_y, point[0] - center_x)
            bucket = int((angle + np.pi) / (2 * np.pi) * 36) % 36
            radius = (point[0] - center_x) ** 2 + (point[1] - center_y) ** 2
            if bucket not in buckets or radius > (buckets[bucket][0] - center_x) ** 2 + (buckets[bucket][1] - center_y) ** 2:
                buckets[bucket] = point
        points = list(buckets.values())

    if len(points) < 4:
        return []
    if len(points) == 4:
        return _order_quad([list(p) for p in points])

    best_area = 0.0
    best: list[list[float]] = []
    from itertools import combinations

    for combination in combinations(points, 4):
        quad = [list(p) for p in combination]
        quad = _order_quad(quad)
        area = _quad_area(quad)
        if area > best_area:
            best_area = area
            best = quad
    return best


def _flatten_illumination(gray: np.ndarray) -> np.ndarray:
    'flatten illumination.'

    from scipy import ndimage

    sigma = max(8.0, min(gray.shape) / 8.0)
    background = ndimage.gaussian_filter(gray, sigma=sigma)
    flat = gray / np.maximum(background, 1.0) * 128.0
    return np.clip(flat, 0, 255).astype(np.uint8)


def _quad_from_gray(gray: np.ndarray, scale: float, image_size: tuple[int, int]) -> list[list[float]]:
    """从一张灰度小图里取纸张四角；取不到就返回空列表。"""

    width, height = image_size
    threshold = _otsu_threshold(gray)
    mask = gray > threshold
    if mask.mean() < 0.1 or mask.mean() > 0.98:
        return []

    try:
        from scipy import ndimage

        mask = ndimage.binary_closing(mask, iterations=3)
        mask = ndimage.binary_fill_holes(mask)
        labels, count = ndimage.label(mask)
        if count == 0:
            return []
        sizes = ndimage.sum(mask, labels, range(1, count + 1))
        biggest = int(np.argmax(sizes)) + 1
        ys, xs = np.where(labels == biggest)
    except Exception:  # noqa: BLE001
        ys, xs = np.where(mask)

    if xs.size < 0.1 * gray.size:
        return []

    step = max(1, xs.size // 4000)
    points = np.stack([xs[::step], ys[::step]], axis=1).astype(np.float64)
    try:
        from scipy.spatial import ConvexHull

        hull = ConvexHull(points)
        vertices = points[hull.vertices]
    except Exception:  # noqa: BLE001
        return []

    quad = _best_quad(vertices)
    if len(quad) != 4:
        return []
    quad = [[float(x) / scale, float(y) / scale] for x, y in quad]
    if _quad_area(quad) < 0.25 * width * height:
        return []
    return quad


def _page_like_quad(quad: list[list[float]]) -> bool:
    """这个四边形像不像一张 A4 纸：长宽比接近 1:√2、四个角都接近 90°。

    用来挡住「压平后把桌面亮处也吃进来」这种退化结果。学生横拍的照片长宽比会
    倒过来，所以比值取较小边 / 较大边，A4 两个方向都落在同一个区间里。
    """

    if not quad or len(quad) != 4:
        return False
    points = [np.array(point, dtype=np.float64) for point in quad]
    long_side = (
        np.linalg.norm(points[1] - points[0]) + np.linalg.norm(points[2] - points[3])
    ) / 2.0
    short_side = (
        np.linalg.norm(points[3] - points[0]) + np.linalg.norm(points[2] - points[1])
    ) / 2.0
    if long_side <= 0 or short_side <= 0:
        return False
    ratio = min(long_side, short_side) / max(long_side, short_side)
    # A4 = 0.707；允许纸张被手机广角拉变形一点，但排除细长条与方块
    if not 0.62 <= ratio <= 0.86:
        return False
    for index in range(4):
        left = points[(index - 1) % 4] - points[index]
        right = points[(index + 1) % 4] - points[index]
        norm = np.linalg.norm(left) * np.linalg.norm(right)
        if norm <= 0:
            return False
        cosine = float(np.dot(left, right) / norm)
        angle = math.degrees(math.acos(max(-1.0, min(1.0, cosine))))
        # 斜拍会有透视变形，90° 允许偏 12°
        if abs(angle - 90.0) > 12.0:
            return False
    return True


def _suggest_quad(image: Image.Image) -> list[list[float]]:
    'suggest quad.'

    width, height = image.size
    fallback = [[0.0, 0.0], [float(width), 0.0], [float(width), float(height)], [0.0, float(height)]]
    scale = 560 / max(width, height)
    small = image.convert("L").resize((max(1, int(width * scale)), max(1, int(height * scale))))
    array = np.asarray(small, dtype=np.uint8)
    if array.size == 0:
        return fallback

    raw_quad = _quad_from_gray(array, scale, (width, height))
    flat_quad: list[list[float]] = []
    try:
        flat = _flatten_illumination(array.astype(np.float32))
        flat_quad = _quad_from_gray(flat, scale, (width, height))
    except Exception:  # noqa: BLE001 - 没装 scipy 就只用原始灰度
        flat_quad = []

    if flat_quad and _page_like_quad(flat_quad):
        flat_area = _quad_area(flat_quad)
        raw_area = _quad_area(raw_quad) if raw_quad else 0.0
        # 只接受「补回被阴影吃掉的纸面」：面积明显变大，且没有盖满整帧
        if flat_area > raw_area * 1.02 and flat_area < 0.995 * width * height:
            return flat_quad

    if raw_quad:
        return raw_quad
    return fallback



def _quad_area(quad: list[list[float]]) -> float:
    total = 0.0
    for index in range(len(quad)):
        x0, y0 = quad[index]
        x1, y1 = quad[(index + 1) % len(quad)]
        total += x0 * y1 - x1 * y0
    return abs(total) / 2.0


def _perspective_coeffs(src: list[list[float]], dst_size: tuple[int, int]) -> list[float]:
    """PIL PERSPECTIVE 需要的 8 个系数：把 dst 矩形映射到 src 四边形。"""

    width, height = dst_size
    dst = [(0, 0), (width, 0), (width, height), (0, height)]
    matrix = []
    vector = []
    for (dx, dy), (sx, sy) in zip(dst, src):
        matrix.append([dx, dy, 1, 0, 0, 0, -sx * dx, -sx * dy])
        vector.append(sx)
        matrix.append([0, 0, 0, dx, dy, 1, -sy * dx, -sy * dy])
        vector.append(sy)
    solution = np.linalg.solve(np.array(matrix, dtype=float), np.array(vector, dtype=float))
    return solution.tolist()


def warp_page(image: Image.Image, quad: list[list[float]] | None) -> Image.Image:
    target = (int(round(PAGE_W * PAGE_SCALE)), int(round(PAGE_H * PAGE_SCALE)))
    source = image.convert("RGB")
    if not quad or len(quad) != 4:
        quad = [[0.0, 0.0], [float(source.width), 0.0], [float(source.width), float(source.height)], [0.0, float(source.height)]]
    coefficients = _perspective_coeffs(quad, target)
    return source.transform(target, Image.PERSPECTIVE, coefficients, Image.BICUBIC)


def crop_questions(page_image: Image.Image, layout: list[dict], page_index: int, margin: int = 10) -> dict[int, Image.Image]:
    width, height = page_image.size
    result: dict[int, Image.Image] = {}
    for box in layout:
        if int(box["page"]) != page_index:
            continue
        # 新版 PDF 带题目起点标记：从题干顶部切到答题框底部，整道题一起上传；
        # 旧版 layout 没有 qfy0 时退回只切答题框，保持旧作业可用。
        top_fraction = box.get("qfy0")
        if top_fraction is None:
            top_fraction = box["fy0"]
        x0 = max(0, int(box["fx0"] * width) - margin)
        y0 = max(0, int(float(top_fraction) * height) - margin)
        x1 = min(width, int(box["fx1"] * width) + margin)
        y1 = min(height, int(box["fy1"] * height) + margin)
        if x1 - x0 < 20 or y1 - y0 < 20:
            continue
        result[int(box["number"])] = page_image.crop((x0, y0, x1, y1))
    return result


def save_page(homework_id: int, page_index: int, raw: bytes, quad: list[list[float]] | None = None) -> dict:
    """保存一页照片（透视校正后整页保存，不再按答题框切题）。

    2026-11-16 老师确认：老师端直接看整页原图，答题区只是页面上的一块高亮框，
    切图反而会把写在框外的解答裁掉。``crop_questions`` 保留给旧作业/回归使用，
    新上传不再调用。
    """

    ensure_schema()
    row = homework_row(homework_id)
    if row is None:
        raise ValueError("作业不存在")
    layout = _json(row["layout_json"], [])
    pages_total = int(layout[0].get("page_count") or 0) if layout else 0
    if page_index < 1 or (pages_total and page_index > pages_total):
        raise ValueError(f"页码超出范围（共 {pages_total} 页）")

    folder = homework_dir(homework_id) / "submission"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = uuid.uuid4().hex[:8]
    original_path = folder / f"p{page_index}_{stamp}_orig.jpg"
    original_path.write_bytes(raw)

    try:
        image = Image.open(original_path)
        image.load()
    except Exception as exc:  # noqa: BLE001
        original_path.unlink(missing_ok=True)
        raise ValueError("图片无法识别，请重新拍照") from exc

    if not quad:
        quad = _suggest_quad(image)
    page_image = warp_page(image, quad)
    page_path = folder / f"p{page_index}.png"
    page_image.save(page_path, format="PNG")

    conn = _conn()
    try:
        existing = conn.execute("SELECT * FROM written_submissions WHERE homework_id=?", (int(homework_id),)).fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO written_submissions (homework_id, pages_json, crops_json, status, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?)",
                (int(homework_id), "[]", "{}", "partial", _now(), _now()),
            )
            existing = conn.execute("SELECT * FROM written_submissions WHERE homework_id=?", (int(homework_id),)).fetchone()

        pages = [item for item in _json(existing["pages_json"], []) if int(item.get("index") or 0) != page_index]
        pages.append(
            {
                "index": page_index,
                "url": _static_url(page_path),
                "original_url": _static_url(original_path),
                "quad": quad,
                "uploaded_at": _now(),
            }
        )
        pages.sort(key=lambda item: int(item.get("index") or 0))

        # 这一页重拍后，之前按答题框切出来的旧小图不再对应当前照片，清掉引用。
        stored_crops = _json(existing["crops_json"], {})
        for box in layout:
            if int(box["page"]) == page_index - 1:
                stored_crops.pop(str(box["number"]), None)

        status = "ready" if pages_total and len(pages) >= pages_total else "partial"
        conn.execute(
            "UPDATE written_submissions SET pages_json=?, crops_json=?, status=?, updated_at=? WHERE homework_id=?",
            (json.dumps(pages, ensure_ascii=False), json.dumps(stored_crops, ensure_ascii=False), status, _now(), int(homework_id)),
        )
        conn.execute("UPDATE written_homeworks SET updated_at=? WHERE id=?", (_now(), int(homework_id)))
        conn.commit()
    finally:
        conn.close()

    page_numbers = sorted(
        int(box["number"]) for box in layout if int(box.get("page", -1)) == page_index - 1
    )
    return {
        "page": page_index,
        "pages_total": pages_total,
        "crops": {},
        "question_numbers": page_numbers,
        "page_url": _static_url(page_path),
        "quad": quad,
    }


# ---------------------------------------------------------------------------
# 整批照片（学生一次上传最多 15 张）→ AI 认题 → 覆盖核对
#
# 2026-11-19 老师要求：学生不再一页一页上传，而是一次把所有照片传上来；
# 照片顺序可能是乱的、也可能漏拍，所以要 AI 认「每张照片里有哪几题」，
# 再按题号核对覆盖（漏了哪几题 / 哪题重复出现在两张照片里）。
# ---------------------------------------------------------------------------

# pages_json 条目上的类型标记：整批照片拍的是「题」，旧版逐页上传拍的是「页」
PHOTO_ITEM_KIND = "photo"
MAX_PHOTOS = photo_match.MAX_PHOTOS
# 「正在识别」超过这个时间还没结束，按中断处理（服务重启 / 进程被杀），提示重新识别
ANALYSIS_STALE_SECONDS = 15 * 60

_ANALYSIS_LOCK = threading.Lock()
_ANALYSIS_RUNNING: set[int] = set()
# 文件操作与提交快照短时互斥；模型请求期间不持锁，允许继续补拍或删图。
_PHOTO_LOCKS = tuple(threading.RLock() for _ in range(64))


def _photo_lock(homework_id: int):
    return _PHOTO_LOCKS[int(homework_id) % len(_PHOTO_LOCKS)]


def _serialize_photo_edit(method):
    @wraps(method)
    def wrapped(homework_id: int, *args, **kwargs):
        with _photo_lock(homework_id):
            return method(homework_id, *args, **kwargs)

    return wrapped


class _PhotoSetChanged(Exception):
    """识别期间照片已更换，不能提交旧快照。"""


def _photo_items(pages) -> list[dict]:
    return [item for item in (pages or []) if isinstance(item, dict) and item.get("kind") == PHOTO_ITEM_KIND]


def _page_items(pages) -> list[dict]:
    """旧版逐页上传的条目（没有 kind 标记），老师和学生端只读展示。"""

    return [item for item in (pages or []) if isinstance(item, dict) and item.get("kind") != PHOTO_ITEM_KIND]


def expected_question_numbers(homework_id: int) -> list[int]:
    """这份作业应有的题号（1..N，按 homework_questions 的实际题数为准）。"""

    return [int(question["number"]) for question in homework_questions(homework_id)]


def _match_copy_path(homework_id: int, index: int) -> Path:
    return homework_dir(homework_id) / "submission" / f"photo{int(index)}_match.jpg"


def _write_match_copy(image: Image.Image, path: Path) -> None:
    """写一份给模型识别用的小图（最长边 1400、JPEG）；展示仍用原尺寸 PNG。"""

    copy = image.convert("RGB")
    longest = max(copy.size) or 1
    scale = min(1.0, photo_match.MATCH_IMAGE_MAX_SIDE / float(longest))
    if scale < 1.0:
        copy = copy.resize(
            (max(1, int(copy.width * scale)), max(1, int(copy.height * scale))),
            Image.LANCZOS,
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    copy.save(path, format="JPEG", quality=photo_match.MATCH_IMAGE_QUALITY)


def _write_submission_state(
    homework_id: int,
    pages: list[dict],
    *,
    status: str,
    analysis: dict | None = None,
) -> None:
    conn = _conn()
    try:
        existing = conn.execute(
            "SELECT * FROM written_submissions WHERE homework_id=?", (int(homework_id),)
        ).fetchone()
        payload = json.dumps(pages, ensure_ascii=False)
        analysis_payload = json.dumps(analysis or {}, ensure_ascii=False)
        if existing is None:
            conn.execute(
                "INSERT INTO written_submissions (homework_id, pages_json, crops_json, analysis_json, status, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (int(homework_id), payload, "{}", analysis_payload, status, _now(), _now()),
            )
        else:
            conn.execute(
                "UPDATE written_submissions SET pages_json=?, analysis_json=?, status=?, updated_at=? WHERE homework_id=?",
                (payload, analysis_payload, status, _now(), int(homework_id)),
            )
        conn.execute("UPDATE written_homeworks SET updated_at=? WHERE id=?", (_now(), int(homework_id)))
        conn.commit()
    finally:
        conn.close()


def _analysis_meta(submission: dict | None) -> dict:
    raw = _json((submission or {}).get("analysis_json"), {})
    return raw if isinstance(raw, dict) else {}


def _analysis_state(submission: dict | None) -> dict:
    """识别状态：pending / running / done / failed + 模型与错误原因。

    「running」超时（服务重启、进程被杀）不再当成进行中，否则学生会一直等下去。
    """

    meta = _analysis_meta(submission)
    status = str(meta.get("status") or "").strip() or ("none" if not submission else "done")
    result = {
        "status": status,
        "model": str(meta.get("model") or ""),
        "error": str(meta.get("error") or ""),
        "requested_at": str(meta.get("requested_at") or ""),
        "finished_at": str(meta.get("finished_at") or ""),
    }
    if status in {"running", "pending"}:
        started = str(meta.get("started_at") or meta.get("requested_at") or "")
        try:
            elapsed = (dt.datetime.now() - dt.datetime.strptime(started, "%Y-%m-%d %H:%M:%S")).total_seconds()
        except (TypeError, ValueError):
            elapsed = 0
        if elapsed > ANALYSIS_STALE_SECONDS:
            result["status"] = "failed"
            result["error"] = "识别中断了（服务可能重启过），请点「重新识别」"
    return result


def _resolve_upload_day(plan: list[dict], photos: list[dict], day) -> int:
    """这次上传算第几天：老师/学生指定了就用它，没指定就落到第一个还没传的天。"""

    if not plan:
        return 0
    try:
        chosen = int(day or 0)
    except (TypeError, ValueError):
        chosen = 0
    valid = {int(row["day"]) for row in plan}
    if chosen in valid:
        return chosen
    if chosen:
        raise ValueError(f"这份作业只分了 {len(plan)} 天，没有第 {chosen} 天")
    next_day = _next_upload_day(_day_progress(plan, photos))
    if not next_day:
        raise ValueError(f"这 {len(plan)} 天的照片都已经传过了；要补拍请先删掉那一天拍错的照片再传")
    return next_day


@_serialize_photo_edit
def save_photos(
    homework_id: int, blobs: list[bytes], quads: list | None = None, day: int = 0
) -> dict:
    """学生一次上传多张作答照片：摆正、落盘、登记，等 AI 认题。

    - 每张照片存三份：原图、摆正后的展示图 PNG（老师端看这张）、识别用小图 JPEG；
    - ``index`` 只增不减（删掉中间一张不会让后面的照片串位）；
    - 旧版逐页上传的条目在同一份提交里被照片取代（``pages_json`` 只留照片）；
    - 分天作业：照片记在 ``day`` 上（没指定就落到第一个还没传的天），每次上传
      只认这一天的题，学生分几次传、老师仍在同一个入口批改；
    - 落盘完成后立刻发硬币（``_award_upload_coin``，分天作业按天各 1 枚），
      **不看 AI 有没有认全**——认题失败、阴影裁掉几题，都不影响学生拿硬币。
    """

    ensure_schema()
    row = homework_row(homework_id)
    if row is None:
        raise ValueError("作业不存在")
    raw_items = [item for item in (blobs or []) if item]
    if not raw_items:
        raise ValueError("没有收到图片")

    split = _split_config(homework_id)
    existing = submission_row(homework_id)
    pages = _json(existing["pages_json"], []) if existing else []
    photos = _photo_items(pages)
    day_number = _resolve_upload_day(split["plan"], photos, day)
    limit = MAX_PHOTOS_SPLIT if split["split_days"] else MAX_PHOTOS
    if len(photos) + len(raw_items) > limit:
        raise ValueError(
            f"这份作业最多上传 {limit} 张照片（已经传了 {len(photos)} 张，这次又选了 {len(raw_items)} 张）"
        )

    folder = homework_dir(homework_id) / "submission"
    folder.mkdir(parents=True, exist_ok=True)
    next_index = max([int(item.get("index") or 0) for item in photos] or [0]) + 1
    saved: list[dict] = []
    for offset, raw in enumerate(raw_items):
        index = next_index + offset
        stamp = uuid.uuid4().hex[:8]
        original_path = folder / f"photo{index}_{stamp}_orig.jpg"
        original_path.write_bytes(raw)
        try:
            image = Image.open(original_path)
            image.load()
            # 手机竖拍的照片常常只在 EXIF 里写方向标记，像素本身是横的；
            # 不先按 EXIF 转正，透视校正会把整页内容摆成横的（老师反馈「拍上来不是正的」）。
            image = ImageOps.exif_transpose(image)
        except Exception:  # noqa: BLE001
            original_path.unlink(missing_ok=True)
            raise ValueError(f"第 {offset + 1} 张图片无法识别，请重新拍照")
        quad = None
        if quads and offset < len(quads) and quads[offset]:
            quad = quads[offset]
        if not quad:
            quad = _suggest_quad(image)
        page_image = warp_page(image, quad)
        page_path = folder / f"photo{index}.png"
        page_image.save(page_path, format="PNG")
        _write_match_copy(page_image, _match_copy_path(homework_id, index))
        saved.append(
            {
                "kind": PHOTO_ITEM_KIND,
                "index": index,
                "url": _static_url(page_path),
                "original_url": _static_url(original_path),
                "quad": quad,
                # rotation 是「在原图（已按 EXIF 转正）之上再顺时针转多少度」，
                # 老师批改时点旋转会改它，原图永远不动。
                "rotation": 0,
                # exif_oriented 标记 quad 是否算在「按 EXIF 转正之后」的像素上。
                # 本版本起上传的照片都是 True；更早的照片没有这个键（quad 算在原始像素上），
                # 旋转时必须继续用原始像素，否则四角会错位、整页被裁成空白。
                "exif_oriented": True,
                # 0 = 不分天的普通作业；分天作业是这张照片属于第几天。
                "day": int(day_number),
                "questions": [],
                "match": {"status": "pending", "error": ""},
                "uploaded_at": _now(),
            }
        )

    pages = photos + saved
    analysis = {
        "status": "pending",
        "model": "",
        "error": "",
        "requested_at": _now(),
        "started_at": "",
        "finished_at": "",
    }
    _write_submission_state(homework_id, pages, status="partial", analysis=analysis)
    # 发币在落盘之后、不依赖 AI 认题结果（2026-12-01 老师口径）：学生传了就该有
    # 硬币，分天作业每传完一天各 1 枚。失败只打日志，不影响上传。
    _award_upload_coin(homework_id, int(day_number or 0))
    return photo_state(homework_id)


def _original_photo_path(homework_id: int, index: int) -> Path | None:
    """学生上传的原始照片（``photo<index>_<stamp>_orig.jpg``），旋转永远从它重来。"""

    folder = homework_dir(homework_id) / "submission"
    matches = sorted(folder.glob(f"photo{int(index)}_*_orig.jpg"))
    return matches[-1] if matches else None


def _rotate_image_cw(image: Image.Image, degrees: int) -> Image.Image:
    """顺时针转 90° 的整数倍。PIL 的 ``rotate`` 是逆时针，所以取负角。"""

    degrees = int(degrees) % 360
    if not degrees:
        return image
    # expand=True 会交换 90°/270° 的宽高（横图→竖图），不能用 expand=False 裁掉画面
    return image.rotate(-degrees, expand=True)


def _rotate_quad(quad, degrees: int, size: tuple[int, int]):
    """把原图坐标里的四角跟着图片一起顺时针转，保证透视校正仍对准纸张。"""

    degrees = int(degrees) % 360
    if not quad or len(quad) != 4 or not degrees:
        return quad
    width, height = size
    rotated: list[list[float]] = []
    for point in quad:
        x, y = float(point[0]), float(point[1])
        if degrees == 90:
            rotated.append([height - y, x])
        elif degrees == 180:
            rotated.append([width - x, height - y])
        else:  # 270
            rotated.append([y, width - x])
    # 旋转后角点顺序变了，重新按 左上→右上→右下→左下 排；warp_page 依赖这个顺序
    return _order_quad(rotated)


def _render_photo_page(homework_id: int, item: dict, rotation: int) -> dict:
    """用「原始照片 + 旋转角」重新生成展示图 / 识别小图，返回更新后的照片条目。

    原图不动：每次都从学生上传的原始字节重新透视校正，连续旋转不会累积压缩损失；
    ``quad`` 始终存原图坐标，所以下一次旋转可以再次叠加。
    """

    index = int(item.get("index") or 0)
    original = _original_photo_path(homework_id, index)
    if original is None:
        raise ValueError("找不到这张照片的原图，请重新上传")
    # 老照片（2026-11-27 之前上传）没有这个标记：它们的 quad 是算在原始像素上的，
    # 这里绝不能擅自按 EXIF 转正，否则四角对不上、整页会被裁成空白。
    apply_exif = bool(item.get("exif_oriented"))
    try:
        with Image.open(original) as handle:
            handle.load()
            base = ImageOps.exif_transpose(handle) if apply_exif else handle
            base = base.convert("RGB")
    except Exception as exc:  # noqa: BLE001
        raise ValueError("这张照片的原图打不开了，请重新上传") from exc

    rotation = int(rotation) % 360
    base_quad = item.get("quad") or _suggest_quad(base)
    source = _rotate_image_cw(base, rotation)
    quad = _rotate_quad(base_quad, rotation, base.size) if rotation else base_quad
    page_image = warp_page(source, quad)

    folder = homework_dir(homework_id) / "submission"
    page_path = folder / f"photo{index}.png"
    page_image.save(page_path, format="PNG")
    _write_match_copy(page_image, _match_copy_path(homework_id, index))

    item.update(
        {
            "quad": base_quad,
            "rotation": rotation,
            "exif_oriented": apply_exif,
            "url": _static_url(page_path),
            "rotated_at": _now(),
        }
    )
    return item


@_serialize_photo_edit
def rotate_photo(
    homework_id: int,
    index: int,
    *,
    direction: str = "",
    degrees: int | None = None,
) -> dict:
    """把学生上传的一张照片转正（90° 步进），并重切线下答题卡的作答框。

    老师批改时照片拍横 / 拍倒了，点一下就能转；旋转结果写回 ``pages_json``，
    刷新页面仍然有效。普通拍照作业只重生成照片，线下答题卡卷会按新的方向
    重新切出每道题的作答框（``crops_json``）。
    """

    ensure_schema()
    submission = submission_row(homework_id)
    if submission is None:
        raise ValueError("还没有上传照片")
    if analysis_running(homework_id):
        # 识别线程收尾时会整份写回 pages_json，它拿的是旋转前的快照；
        # 此时旋转会被盖回去，所以等识别结束再转。
        raise ValueError("照片还在识别中，等识别完成再旋转")
    pages = _json(submission["pages_json"], [])
    photos = _photo_items(pages)
    target = None
    for item in photos:
        if int(item.get("index") or 0) == int(index):
            target = item
            break
    if target is None:
        raise ValueError("这张照片已经不在了")

    current = int(target.get("rotation") or 0) % 360
    if degrees is not None:
        step = int(degrees)
        if step % 90 != 0:
            raise ValueError("每次只能旋转 90° 的整数倍")
        rotation = (current + step) % 360
    else:
        direction = str(direction or "").strip().lower()
        if direction not in {"left", "right"}:
            raise ValueError("旋转方向只能是 left（向左）或 right（向右）")
        rotation = (current + (90 if direction == "right" else -90)) % 360

    target = _render_photo_page(homework_id, target, rotation)
    status = str(submission["status"] or "partial")
    _write_submission_state(homework_id, pages, status=status, analysis=_analysis_meta(submission))

    row = homework_row(homework_id)
    layout = _json(row["layout_json"], []) if row is not None else []
    if layout and homework_paper_mode(homework_id) == "answer_card":
        # 答题卡按页切图依赖页面方向；转正后必须重切，否则老师看到的还是歪的作答框
        _assign_photo_pages(photos, layout)
        _refresh_answer_card_crops(homework_id, photos, layout)
        _write_submission_state(homework_id, pages, status=status, analysis=_analysis_meta(submission))
    return photo_state(homework_id)


def _ensure_match_copy(homework_id: int, index: int) -> Path | None:
    match_path = _match_copy_path(homework_id, index)
    if match_path.is_file():
        return match_path
    display_path = homework_dir(homework_id) / "submission" / f"photo{int(index)}.png"
    if not display_path.is_file():
        return None
    try:
        with Image.open(display_path) as image:
            _write_match_copy(image, match_path)
    except Exception:  # noqa: BLE001 - 生成失败就当这张识别不了
        return None
    return match_path if match_path.is_file() else None


def _answer_card_page_numbers(layout: list[dict], page_index: int) -> list[int]:
    return [int(box["number"]) for box in layout if int(box.get("page", -1)) == int(page_index)]


def _assign_photo_pages(photos: list[dict], layout: list[dict]) -> None:
    """按 AI 认出的题号反推这张照片拍的是答题卡第几页。"""

    box_page = {int(box["number"]): int(box.get("page", -1)) for box in layout}
    for item in photos:
        counts = collections.Counter(
            box_page[int(number)] for number in (item.get("questions") or []) if int(number) in box_page
        )
        if counts:
            page, _count = counts.most_common(1)[0]
            item["page"] = page + 1


def _refresh_answer_card_crops(homework_id: int, photos: list[dict], layout: list[dict]) -> dict:
    """按答题卡 layout 把每道题的作答框切出来，存成 crops_json[题号].url。

    老师批改时左栏直接看「第 N 题的作答框」，不用在整页答题卡里找。
    """

    submission = submission_row(homework_id)
    crops = _json(submission["crops_json"], {}) if submission else {}
    box_by_number = {int(box["number"]): box for box in layout}
    folder = homework_dir(homework_id) / "submission"
    folder.mkdir(parents=True, exist_ok=True)
    valid: set[int] = set()
    for item in photos:
        try:
            page = int(item.get("page") or 0)
            index = int(item.get("index") or 0)
        except (TypeError, ValueError):
            continue
        numbers = {int(n) for n in (item.get("questions") or [])}
        if page <= 0 or not numbers:
            continue
        page_path = folder / f"photo{index}.png"
        if not page_path.is_file():
            continue
        try:
            image = Image.open(page_path)
            image.load()
        except Exception:  # noqa: BLE001 - 单张坏图不影响其它照片
            continue
        width, height = image.size
        for number in sorted(numbers):
            box = box_by_number.get(number)
            if box is None or int(box.get("page", -1)) != page - 1:
                continue
            x0 = max(0, int(float(box["fx0"]) * width) - 8)
            y0 = max(0, int(float(box["fy0"]) * height) - 8)
            x1 = min(width, int(float(box["fx1"]) * width) + 8)
            y1 = min(height, int(float(box["fy1"]) * height) + 8)
            if x1 - x0 < 20 or y1 - y0 < 20:
                continue
            target = folder / f"crop_q{number}.png"
            image.crop((x0, y0, x1, y1)).save(target, format="PNG")
            valid.add(number)
            crops[str(number)] = {
                "url": _static_url(target),
                "page": page,
                "photo": index,
                "updated_at": _now(),
            }
        image.close()
    crops = {key: value for key, value in crops.items() if str(key).isdigit() and int(key) in valid}
    conn = _conn()
    try:
        conn.execute(
            "UPDATE written_submissions SET crops_json=?, updated_at=? WHERE homework_id=?",
            (json.dumps(crops, ensure_ascii=False), _now(), int(homework_id)),
        )
        conn.commit()
    finally:
        conn.close()
    return crops


def _award_upload_coin(homework_id: int, day: int = 0) -> bool:
    'award upload coin.'

    try:
        from mathbank import coin_rewards

        return bool(coin_rewards.award_written_upload(int(homework_id), int(day or 0)))
    except Exception as exc:  # noqa: BLE001 - 发币失败不影响上传
        print(
            f"[硬币] 作业 {homework_id} 发币失败：{type(exc).__name__}: {exc}",
            flush=True,
        )
        return False


def _award_coin_if_complete(homework_id: int, state: dict) -> dict:
    """识别收尾时兜底补币：老作业 / 老调用路径仍然走这里。

    正常发币已经前移到 ``save_photos``（不依赖识别结果）。这里保留是为了让
    「识别完成但当初没发成币」的作业能被补上。

    **必须按「有照片的那一天」补，不能一律用 ``day=0``**：分天作业的幂等键是
    ``<作业 id>-d<天>``，而 ``day=0`` 会写成 ``<作业 id>``——那是另一个键，等于凭空
    多算一枚（实测：6 题分 5 天全部传完 → 5 枚 + 这枚 = 6 枚）。所以这里遍历
    ``state["days"]``，只补真正有照片的天；不分天则退回 ``day=0`` 的整份键。
    """

    if not state.get("complete"):
        return state
    homework_id = int(homework_id)
    days = state.get("days") or []
    if days:
        for row in days:
            if int(row.get("photos") or 0) <= 0:
                continue
            _award_upload_coin(homework_id, int(row.get("day") or 0))
    else:
        _award_upload_coin(homework_id, 0)
    return state


def analyze_photos(homework_id: int, *, engine: str = "", model: str = "") -> dict:
    """同步执行整批照片的认题，并把结果写回每张照片（线程里调用）。

    普通大题作业继续走多模态认题；线下答题卡卷优先按**上传顺序 = 答题卡页序**
    切图（老师扫描时天然是有序的），页数对不上时才退回多模态认「第 N 题」。
    """

    while True:
        try:
            return _analyze_photos_once(homework_id, engine=engine, model=model)
        except _PhotoSetChanged:
            # 学生可以在识别时补传或删除，重新取最新照片，不写回旧快照。
            continue


def _analyze_photos_once(homework_id: int, *, engine: str, model: str) -> dict:
    ensure_schema()
    row = homework_row(homework_id)
    if row is None:
        raise ValueError("作业不存在")
    config = _json(row["config_json"], {}) or {}
    paper_mode = str(config.get("paper_mode") or "")
    layout = _json(row["layout_json"], [])
    page_count = int(layout[0].get("page_count") or 0) if layout else 0

    lock = _photo_lock(homework_id)
    with lock:
        submission = submission_row(homework_id)
        previous = _analysis_meta(submission)
        pages = _json(submission["pages_json"], []) if submission else []
        photos = _photo_items(pages)
        if not photos:
            _write_submission_state(
                homework_id,
                pages,
                status="partial",
                analysis={
                    **previous,
                    "status": "failed",
                    "error": "还没有照片可以识别",
                    "finished_at": _now(),
                },
            )
            return photo_state(homework_id)

        running = {
            **previous,
            "status": "running",
            "model": "",
            "error": "",
            "requested_at": str(previous.get("requested_at") or _now()),
            "started_at": _now(),
            "finished_at": "",
        }
        _write_submission_state(homework_id, pages, status="partial", analysis=running)

        snapshot = submission_row(homework_id)["pages_json"]

    def check_snapshot() -> None:
        latest = submission_row(homework_id)
        if latest is None or latest["pages_json"] != snapshot:
            raise _PhotoSetChanged

    def finish(status: str, analysis: dict, *, cut_cards: bool = False, assign_pages: bool = False) -> dict:
        with lock:
            check_snapshot()
            if cut_cards:
                if assign_pages:
                    _assign_photo_pages(photos, layout)
                _refresh_answer_card_crops(homework_id, photos, layout)
            _write_submission_state(homework_id, photos, status=status, analysis=analysis)
            return photo_state(homework_id)

    if paper_mode == "answer_card" and page_count and layout:
        ordered = sorted(photos, key=lambda item: int(item.get("index") or 0))
        if len(ordered) == page_count:
            for page_index, item in enumerate(ordered, start=1):
                item["page"] = page_index
                item["questions"] = _answer_card_page_numbers(layout, page_index - 1)
                item["match"] = {"status": "done", "error": ""}
            coverage = photo_match.reconcile(photos, expected_question_numbers(homework_id))
            status = "ready" if coverage["missing"] == [] else "partial"
            analysis = {
                **running,
                "status": "done",
                "model": "按页顺序切图",
                "error": "",
                "finished_at": _now(),
            }
            return _award_coin_if_complete(homework_id, finish(status, analysis, cut_cards=True))

    reference = photo_match.build_question_reference(homework_questions(homework_id))
    reference_numbers = {int(item["number"]) for item in reference}
    split = _split_config(homework_id)
    plan = split["plan"]
    prompt_builder = photo_match.build_answer_card_prompt if paper_mode == "answer_card" else None

    # 分天作业：每张照片只在「它属于的那一天」的题号范围里认题。不这样做的话，
    # 第 1 天第 9 题和 Day3 的某道题很像时会被认到别的天，而且学生只传了第 1 天
    # 的照片时，模型没有理由把题号限制在 1–10。
    groups: list[tuple[int, list[dict]]] = []
    if plan:
        by_day: dict[int, list[dict]] = {}
        loose: list[dict] = []
        valid_days = {int(row["day"]) for row in plan}
        for item in photos:
            day_value = int(item.get("day") or 0)
            if day_value in valid_days:
                by_day.setdefault(day_value, []).append(item)
            else:
                loose.append(item)
        for row in sorted(plan, key=lambda item: int(item["day"])):
            day_items = by_day.get(int(row["day"])) or []
            if day_items:
                groups.append((int(row["day"]), day_items))
        if loose:
            groups.append((0, loose))
    else:
        groups.append((0, list(photos)))

    failed_groups: list[str] = []
    model_name = ""
    for day_value, group in groups:
        group_reference = reference
        allowed_numbers: set[int] = set()
        if day_value:
            day_row = next(row for row in plan if int(row["day"]) == day_value)
            allowed_numbers = set(range(int(day_row["from"]), int(day_row["to"]) + 1)) & reference_numbers
            group_reference = [item for item in reference if int(item["number"]) in allowed_numbers]
        paths: list[Path] = []
        available: list[dict] = []
        with lock:
            check_snapshot()
            for item in group:
                path = _ensure_match_copy(homework_id, int(item.get("index") or 0))
                if path is None:
                    item["questions"] = []
                    item["match"] = {"status": "failed", "error": f"照片 {item.get('index')} 的文件无法读取"}
                    continue
                paths.append(path)
                available.append(item)
        if not available:
            failed_groups.append(f"第 {day_value} 天的照片文件无法读取" if day_value else "照片文件无法读取")
            continue
        try:
            identified = photo_match.identify_photos(
                paths,
                group_reference,
                engine=engine,
                model=model,
                prompt_builder=prompt_builder,
            )
        except Exception as exc:  # noqa: BLE001 - 单天失败不能把别天已认好的结果一起丢掉
            detail = f"{type(exc).__name__}: {exc}"[:240]
            failed_groups.append(f"第 {day_value} 天：{detail}" if day_value else detail)
            for item in available:
                item["questions"] = []
                item["match"] = {"status": "failed", "error": detail}
            continue
        model_name = model_name or str(identified.get("model") or "")
        errors = identified.get("errors") or {}
        for offset, item in enumerate(available, start=1):
            numbers = identified.get("photos", {}).get(offset) or []
            error = str(errors.get(offset) or "")
            # 模型偶尔会把题号认到别的天：这一天的照片只认这一天的题号，范围外的丢掉。
            if day_value:
                numbers = [n for n in numbers if int(n) in allowed_numbers]
            item["questions"] = sorted({int(n) for n in numbers})
            item["match"] = {"status": "failed" if error else "done", "error": error[:300]}

    if failed_groups and len(failed_groups) == len(groups):
        error = "；".join(failed_groups)[:300]
        if paper_mode == "answer_card" and page_count:
            error = (
                f"答题卡照片 {len(photos)} 张，答题卡共 {page_count} 页；页数不一致时才会调用 AI 认题，"
                f"这次 AI 也没成功（{error}）。请按答题卡页序重新上传整份答题卡。"
            )
        return finish("partial", {**running, "status": "failed", "error": error, "finished_at": _now()})

    coverage = photo_match.reconcile(photos, expected_question_numbers(homework_id))
    status = "ready" if coverage["missing"] == [] else "partial"
    failed_count = sum(1 for item in photos if (item.get("match") or {}).get("status") == "failed")
    analysis = {
        **running,
        "status": "done" if not failed_count else "partial",
        "model": model_name,
        "error": "" if not failed_count else f"有 {failed_count} 张照片没识别成功，老师会人工核对",
        "finished_at": _now(),
    }
    if failed_groups:
        extra = "；".join(failed_groups)[:200]
        analysis["error"] = (analysis["error"] + " · " + extra).strip(" ·")
    return _award_coin_if_complete(
        homework_id, finish(status, analysis, cut_cards=bool(paper_mode == "answer_card" and layout), assign_pages=True)
    )


def start_analysis(homework_id: int, *, engine: str = "", model: str = "") -> bool:
    """后台识别（不阻塞上传请求）；同一份作业同时只跑一个。"""

    homework_id = int(homework_id)
    with _ANALYSIS_LOCK:
        if homework_id in _ANALYSIS_RUNNING:
            return False
        _ANALYSIS_RUNNING.add(homework_id)

    def runner() -> None:
        try:
            while True:
                try:
                    analyze_photos(homework_id, engine=engine, model=model)
                except Exception as exc:  # noqa: BLE001 - 线程里不能把异常抛出去
                    print(f"[作业上传] 照片识别失败 homework={homework_id}: {type(exc).__name__}: {exc}", flush=True)
                    with _photo_lock(homework_id):
                        submission = submission_row(homework_id)
                        meta = _analysis_meta(submission)
                        if submission and meta.get("status") != "pending":
                            _write_submission_state(
                                homework_id, _json(submission["pages_json"], []), status="partial",
                                analysis={**meta, "status": "failed", "error": f"{type(exc).__name__}: {exc}"[:300], "finished_at": _now()},
                            )
                        else:
                            # 非预期错误不无限重试；保留刚上传的照片，并允许手动重跑。
                            break
                with _photo_lock(homework_id):
                    # 若刚提交结果就收到新照片，上传入口可能仍看到本线程在跑。
                    if _analysis_meta(submission_row(homework_id)).get("status") == "pending":
                        continue
                    with _ANALYSIS_LOCK:
                        _ANALYSIS_RUNNING.discard(homework_id)
                    return
        except Exception:  # noqa: BLE001 - 兜底写状态也失败就只能靠重试
            pass
        with _ANALYSIS_LOCK:
            _ANALYSIS_RUNNING.discard(homework_id)

    threading.Thread(target=runner, name=f"written-photos-{homework_id}", daemon=True).start()
    return True


def analysis_running(homework_id: int) -> bool:
    with _ANALYSIS_LOCK:
        return int(homework_id) in _ANALYSIS_RUNNING


@_serialize_photo_edit
def delete_photo(homework_id: int, index: int) -> dict:
    """学生删掉一张照片（拍重了 / 拍糊了）：只摘登记与文件，其余照片的认题结果保留。"""

    ensure_schema()
    submission = submission_row(homework_id)
    if submission is None:
        raise ValueError("还没有上传照片")
    pages = _json(submission["pages_json"], [])
    photos = _photo_items(pages)
    index = int(index)
    kept: list[dict] = []
    removed = None
    for item in photos:
        if int(item.get("index") or 0) == index and removed is None:
            removed = item
            continue
        kept.append(item)
    if removed is None:
        raise ValueError("这张照片已经不在了")
    _write_submission_state(homework_id, kept, status="partial", analysis=_analysis_meta(submission))
    folder = homework_dir(homework_id) / "submission"
    for path in folder.glob(f"photo{index}_*"):
        path.unlink(missing_ok=True)
    (folder / f"photo{index}.png").unlink(missing_ok=True)
    (folder / f"photo{index}_match.jpg").unlink(missing_ok=True)
    return photo_state(homework_id)


def homework_paper_mode(homework_id: int) -> str:
    row = homework_row(homework_id)
    if row is None:
        return ""
    return str((_json(row["config_json"], {}) or {}).get("paper_mode") or "")


def _public_crops(raw) -> dict[str, dict]:
    result: dict[str, dict] = {}
    for key, value in (raw or {}).items():
        if isinstance(value, str) and value:
            result[str(key)] = {"url": value}
        elif isinstance(value, dict) and value.get("url"):
            result[str(key)] = {
                "url": str(value.get("url") or ""),
                "page": int(value.get("page") or 0),
                "photo": int(value.get("photo") or 0),
            }
    return result


def _day_progress(plan: list[dict], photos: list[dict]) -> list[dict]:
    """每天的照片张数、已覆盖题号、漏题；学生上传页与老师批改页按天展示。"""

    rows: list[dict] = []
    for row in plan or []:
        numbers = set(range(int(row["from"]), int(row["to"]) + 1))
        day = int(row["day"])
        day_photos = [item for item in photos if int(item.get("day") or 0) == day]
        covered = {
            int(number)
            for item in day_photos
            for number in (item.get("questions") or [])
            if int(number) in numbers
        }
        rows.append(
            {
                "day": day,
                "from": int(row["from"]),
                "to": int(row["to"]),
                "count": int(row["count"]),
                "photos": len(day_photos),
                "covered": sorted(covered),
                "missing": sorted(numbers - covered),
                "uploaded": bool(day_photos),
                "complete": len(covered) == len(numbers),
            }
        )
    return rows


def _next_upload_day(day_rows: list[dict]) -> int:
    """学生默认要传第几天：先找一天照片都没传的，否则找还没传全的，全传完返回 0。"""

    for row in day_rows:
        if not row["uploaded"]:
            return int(row["day"])
    for row in day_rows:
        if not row["complete"]:
            return int(row["day"])
    return 0


def photo_state(homework_id: int) -> dict:
    """学生端与老师端共用的提交状态：照片 / 旧页、认题结果、漏题与重复。

    分天作业额外下发 ``split_days`` / ``days``（每天题号区间、已传几张、漏哪几题）
    与 ``next_day``（学生默认该传第几天），前端据此做「按天上传」。
    """

    paper_mode = homework_paper_mode(homework_id)
    split = _split_config(homework_id)
    plan = split["plan"]
    submission = submission_row(homework_id)
    if submission is None:
        days = _day_progress(plan, [])
        return {
            "mode": "none",
            "photos": [],
            "pages": [],
            "covered": [],
            "missing": [],
            "duplicates": {},
            "unmatched": [],
            "question_total": len(expected_question_numbers(homework_id)),
            "split_days": int(split["split_days"]),
            "days": days,
            "next_day": _next_upload_day(days),
            "all_uploaded": False,
            "complete": False,
            "analysis": {"status": "none", "model": "", "error": "", "requested_at": "", "finished_at": ""},
            "analysis_running": False,
            "paper_mode": paper_mode,
            "crops": {},
            "photo_limit": MAX_PHOTOS_SPLIT if split["split_days"] else MAX_PHOTOS,
        }

    pages = _json(submission["pages_json"], [])
    photos = _photo_items(pages)
    legacy = _page_items(pages)
    expected = expected_question_numbers(homework_id)
    if not photos:
        uploaded_pages = sorted({int(item.get("index") or 0) for item in legacy if item.get("uploaded", True)})
        days = _day_progress(plan, [])
        return {
            "mode": "pages" if legacy else "none",
            "photos": [],
            "pages": legacy,
            "covered": [],
            "missing": [],
            "duplicates": {},
            "unmatched": [],
            "question_total": len(expected),
            "uploaded_pages": uploaded_pages,
            "split_days": int(split["split_days"]),
            "days": days,
            "next_day": _next_upload_day(days),
            "all_uploaded": False,
            "complete": bool(legacy) and len(uploaded_pages) >= int(_page_count(homework_id) or 0),
            "analysis": {"status": "none", "model": "", "error": "", "requested_at": "", "finished_at": ""},
            "analysis_running": False,
            "paper_mode": paper_mode,
            "crops": _public_crops(_json(submission["crops_json"], {})),
            "photo_limit": MAX_PHOTOS_SPLIT if split["split_days"] else MAX_PHOTOS,
        }

    coverage = photo_match.reconcile(
        [{"index": int(item.get("index") or 0), "questions": item.get("questions") or []} for item in photos],
        expected,
    )
    public_photos = []
    for item in photos:
        public_photos.append(
            {
                "index": int(item.get("index") or 0),
                "day": int(item.get("day") or 0),
                "url": str(item.get("url") or ""),
                "questions": [int(n) for n in (item.get("questions") or [])],
                "match_status": str((item.get("match") or {}).get("status") or "pending"),
                "match_error": str((item.get("match") or {}).get("error") or ""),
                "rotation": int(item.get("rotation") or 0) % 360,
                "uploaded_at": str(item.get("uploaded_at") or ""),
            }
        )
    analysis = _analysis_state(submission)
    days = _day_progress(plan, photos)
    if plan:
        # 分天作业：每一天都拍全了才算传完（不是只看整份的题号覆盖）。
        complete = all(row["complete"] for row in days) and analysis["status"] in {"done", "partial"}
    else:
        complete = coverage["missing"] == [] and analysis["status"] in {"done", "partial"}
    return {
        "mode": "photos",
        "photos": public_photos,
        "pages": [],
        "covered": coverage["covered"],
        "missing": coverage["missing"],
        "duplicates": coverage["duplicates"],
        "kept": coverage["kept"],
        "unmatched": coverage["unmatched"],
        "owners": coverage["owners"],
        "question_total": coverage["total"],
        "missing_label": photo_match.describe_missing(coverage["missing"]),
        "photo_limit": MAX_PHOTOS_SPLIT if split["split_days"] else MAX_PHOTOS,
        "split_days": int(split["split_days"]),
        "days": days,
        "next_day": _next_upload_day(days),
        "all_uploaded": bool(days) and all(row["uploaded"] for row in days),
        "complete": complete,
        "analysis": analysis,
        "analysis_running": analysis_running(homework_id),
        "paper_mode": paper_mode,
        "crops": _public_crops(_json(submission["crops_json"], {})),
    }


def _page_count(homework_id: int) -> int:
    row = homework_row(homework_id)
    if row is None:
        return 0
    layout = _json(row["layout_json"], [])
    return int(layout[0].get("page_count") or 0) if layout else 0
