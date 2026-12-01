# -*- coding: utf-8 -*-
"""讲义系统的服务层（题库侧）。

直接用 sqlite3 读写同一个库文件，绕开 ORM 模型注册；表结构由
`db_migrations._ensure_handout_schema` 负责创建。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

BANK_ROOT = Path(__file__).resolve().parents[1]
from mathbank import student_entry
from mathbank.handout_text import (detail_is_stub, looks_like_solution, prepare_content,
                                   prepare_web_content, strip_answer_duplicate_images,
                                   strip_stub_parts)
DB_PATH = BANK_ROOT / "math_question_bank.db"
WORKSPACE = Path(os.getenv("HANDOUT_WORKSPACE") or BANK_ROOT.parent / "handout")
PYTHON = Path(os.getenv("HANDOUT_PYTHON") or sys.executable)

LEVELS = ["level_1", "level_2", "level_3", "level_4", "level_5"]
LEVEL_NAMES = {"level_1": "容易", "level_2": "较易", "level_3": "中等",
               "level_4": "较难", "level_5": "难"}

ANSWER_MARKERS = ("【知识点】", "【分析】", "【详解】", "【点睛】", "【解答】",
                  "【难度】", "【答案】", "【解析】")
CHOICES_RE = re.compile(r"\\begin\{choices\}(.*?)\\end\{choices\}", re.S)
INLINE_IMAGE_RE = re.compile(r"!\[[^\]]*\]\((/static/uploads/[^)]+)\)")
FIGURE_REF_RE = re.compile(r"图\s*[①②③④⑤⑥⑦⑧⑨1-9]")
UPLOADS_DIR = BANK_ROOT / "static" / "uploads"


def figure_slots(text: str) -> int:
    refs = {match.group(0).strip() for match in FIGURE_REF_RE.finditer(text or "")}
    return max(1, len(refs))


_FIGURE_USABLE_CACHE: dict[tuple[str, int, int], bool] = {}
_FIGURE_USABLE_CACHE_LIMIT = 4096


def _figure_usable(path: str) -> bool:
    """过滤占位图/空白图（题库里混进过 29×25 的全白 png）。

    备课台每打开一次课次都会对每道题的插图调用：解码 + 直方图在 45 题的
    课次上要 0.3–0.5 秒，全部压在请求线程里。按「路径 + mtime + 大小」缓存
    结果，图片一换（mtime/size 变）自动失效。
    """
    try:
        stat = os.stat(path)
    except OSError:
        return False
    key = (path, int(stat.st_mtime_ns), int(stat.st_size))
    cached = _FIGURE_USABLE_CACHE.get(key)
    if cached is not None:
        return cached
    usable = _figure_usable_uncached(path, stat.st_size)
    if len(_FIGURE_USABLE_CACHE) >= _FIGURE_USABLE_CACHE_LIMIT:
        # 简单兜底：缓存到上限就整体丢弃，重建一次也就几百毫秒
        _FIGURE_USABLE_CACHE.clear()
    _FIGURE_USABLE_CACHE[key] = usable
    return usable


def _figure_usable_uncached(path: str, size: int) -> bool:
    try:
        from PIL import Image

        if size < 5 * 1024:
            return False
        with Image.open(path) as image:
            width, height = image.size
            if width < 100 or height < 100:
                return False
            histogram = image.convert("L").histogram()
            return histogram[255] / float(width * height) < 0.99
    except Exception:  # noqa: BLE001
        return False


def usable_images(image_paths: list, answer_text: str = "") -> list:
    """题干候选图：存在、不是空白图、且没有在解析里被用过。

    题库的 image_paths 常常把「解析配图」也混进来（例如解析里的坐标系图），
    那些图不该当成题干配图，否则会出现风马牛不相及的第三张图。
    """
    result = []
    for path in image_paths:
        name = os.path.basename(str(path))
        if answer_text and name in answer_text:
            continue
        if (UPLOADS_DIR / name).is_file() and _figure_usable(str(UPLOADS_DIR / name)):
            result.append(path)
    return result


def split_answer_images(text: str) -> tuple[str, list]:
    """把答案/解析里的图片摘出来，返回（去图文本, 图片路径列表）。"""
    images = re.findall(r"!\[[^\]]*\]\(([^)]+)\)", text or "")
    text = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", text or "")
    return text.strip(), [item for item in images if item]


def figure_pick_name(conn, question_id: int) -> str:
    row = conn.execute(
        "SELECT image_name FROM handout_figure_picks WHERE question_id = ?", (question_id,)
    ).fetchone()
    return row["image_name"] if row else ""


def set_figure_pick(question_id: int, image_name: str) -> dict:
    conn = _conn()
    try:
        conn.execute(
            "INSERT INTO handout_figure_picks (question_id, image_name, updated_at)"
            " VALUES (?, ?, datetime('now'))"
            " ON CONFLICT(question_id) DO UPDATE SET image_name=excluded.image_name,"
            " updated_at=datetime('now')",
            (question_id, image_name),
        )
        conn.commit()
        return {"ok": True, "question_id": question_id, "image_name": image_name}
    finally:
        conn.close()


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


def _rows(cursor) -> list:
    return [dict(row) for row in cursor.fetchall()]


def _json(raw, fallback):
    try:
        value = json.loads(raw or "")
        return value if isinstance(value, type(fallback)) else fallback
    except (TypeError, ValueError):
        return fallback


_GRADE_ORDER = {
    "六年级上册": 61,
    "六年级下册": 62,
    "七年级上册": 71,
    "七年级下册": 72,
    "八年级上册": 81,
    "八年级下册": 82,
    "九年级上册": 91,
    "九年级下册": 92,
}
def _grade_rank(grade: str) -> int:
    return _GRADE_ORDER.get(str(grade or "").strip(), 99)


def _course_key(value: str) -> tuple:
    """把 math_8a_rjb_ch11_s1 这类 id 排成课程顺序（ch2 在 ch11 前面）。"""
    return tuple(
        (0, int(token)) if token.isdigit() else (1, token.lower())
        for token in re.findall(r"\d+|[A-Za-z]+", str(value or ""))
    )


def _table_columns(conn, table: str) -> dict:
    try:
        return {row["name"]: row for row in conn.execute(f"PRAGMA table_info({table})")}
    except sqlite3.OperationalError:
        return {}


def _active_k12_version(conn) -> str:
    columns = _table_columns(conn, "k12_nodes")
    if "graph_version" not in columns:
        return ""
    row = conn.execute(
        "SELECT graph_version FROM k12_nodes"
        " WHERE graph_version IS NOT NULL AND graph_version <> ''"
        " GROUP BY graph_version"
        " ORDER BY COUNT(*) DESC, graph_version DESC LIMIT 1"
    ).fetchone()
    return str(row["graph_version"]) if row else ""


def shanghai_outline(conn) -> tuple[list, dict]:
    """把题库 Concept 按沪教版（上海）章节还原成「年级 -> 章 -> 知识点」的勾选树。

    章节归属只读随代码发布的 `shanghai_chapter_mapping.json`，不读人教版
    K12 图谱的 Book/Chapter 层级，也不依赖 `handout_groups`（部署库可能只有
    两个演示种子组）。映射只到「章」级，因此不伪造「节」；同一条 Concept
    只出现一次，未映射的收进「待归类知识点」。
    """
    from mathbank.k12_shanghai_mapping import load_shanghai_chapter_mapping

    columns = _table_columns(conn, "k12_nodes")
    if not columns or "node_type" not in columns:
        return [], {"books": 0, "chapters": 0, "sections": 0, "concepts": 0}
    version = _active_k12_version(conn)

    fields = ["id", "name", "grade"]
    if "source_id" in columns:
        fields.append("source_id")
    sql = "SELECT " + ", ".join(fields) + " FROM k12_nodes WHERE node_type = 'Concept'"
    params: tuple = ()
    if version and "graph_version" in columns:
        sql += " AND graph_version = ?"
        params = (version,)
    rows = conn.execute(sql, params).fetchall()
    if not rows:
        return [], {"books": 0, "chapters": 0, "sections": 0, "concepts": 0}

    mappings = load_shanghai_chapter_mapping()

    def _mapping_for(row) -> dict:
        keys = [row["id"]]
        if "source_id" in row.keys():
            keys.append(row["source_id"])
        for key in keys:
            info = mappings.get(str(key or "").split("@", 1)[0])
            if isinstance(info, dict):
                return info
        return {}

    buckets: dict[tuple[str, int, str], list[dict]] = {}
    for row in rows:
        info = _mapping_for(row)
        grade = str(info.get("grade") or row["grade"] or "").strip()
        title = str(info.get("chapter_title") or "").strip()
        try:
            number = int(info.get("chapter_number") or 0)
        except (TypeError, ValueError):
            number = 0
        if not title:
            title, number = "待归类知识点", 9999
        buckets.setdefault((grade, number, title), []).append({
            "concept_id": str(row["id"]),
            "name": str(row["name"] or "").strip(),
            "grade": grade,
        })

    grades: dict[str, list[tuple[int, str, list[dict]]]] = {}
    for (grade, number, title), items in buckets.items():
        grades.setdefault(grade, []).append((number, title, items))

    outline: list[dict] = []
    stats = {"books": 0, "chapters": 0, "sections": 0, "concepts": 0}
    for grade in sorted(grades, key=lambda item: (_grade_rank(item), item)):
        chapters = []
        for number, title, items in sorted(
            grades[grade], key=lambda item: (item[0], _course_key(item[1]))
        ):
            items.sort(key=lambda item: _course_key(item["concept_id"]))
            chapters.append({
                "id": f"shanghai:{grade}:{number}:{title}",
                "title": title,
                "grade": grade,
                "concept_count": len(items),
                "sections": [],
                "concepts": items,
            })
        total = sum(chapter["concept_count"] for chapter in chapters)
        outline.append({
            "id": f"shanghai-grade:{grade or 'unknown'}",
            "title": grade or "未归类",
            "grade": grade,
            "concept_count": total,
            "chapters": chapters,
        })
        stats["books"] += 1
        stats["chapters"] += len(chapters)
        stats["concepts"] += total
    return outline, stats


# ---------------------------------------------------------------------------
# 三套并行大纲：上海 K12 结构 / 学科网旧大纲 / 老师自建的自定义大纲
# ---------------------------------------------------------------------------
OUTLINE_SCOPE_K12 = "k12"
OUTLINE_SCOPE_LEGACY = "outline"
OUTLINE_SCOPE_CUSTOM = "custom"
_LEGACY_SCOPE_ALIASES = {"outline", "legacy", "old", "xkw", "xueke", "学科网", "旧大纲"}
_CUSTOM_SCOPE_ALIASES = {"custom", "customized", "自定义", "自定义大纲", "我的大纲"}


def normalize_outline_scope(value) -> str:
    text = str(value or "").strip()
    if text.lower() in _CUSTOM_SCOPE_ALIASES or text in _CUSTOM_SCOPE_ALIASES:
        return OUTLINE_SCOPE_CUSTOM
    return (OUTLINE_SCOPE_LEGACY if text.lower() in _LEGACY_SCOPE_ALIASES
            else OUTLINE_SCOPE_K12)


def is_legacy_concept_id(value) -> bool:
    return str(value or "").strip().startswith("kp-")


def is_custom_concept_id(value) -> bool:
    return str(value or "").strip().startswith("cu-")


def concept_scope(concept_id) -> str:
    if is_custom_concept_id(concept_id):
        return OUTLINE_SCOPE_CUSTOM
    return OUTLINE_SCOPE_LEGACY if is_legacy_concept_id(concept_id) else OUTLINE_SCOPE_K12


def _empty_supply() -> dict:
    return {level: {"total": 0, "non_choice": 0} for level in LEVELS}


def _legacy_outline_data() -> tuple[dict, dict, dict]:
    from mathbank.knowledge_outline import ensure_outline_files, node_index

    outline = ensure_outline_files()
    index = node_index(outline)
    parent_by_id = {
        str(node_id): str(item.get("parent_id") or "")
        for node_id, item in index.items()
    }
    return outline, index, parent_by_id


def _legacy_supply_map(conn, index=None, parent_by_id=None) -> dict:
    """学科网大纲节点 → 五档供给。父节点包含全部下级，同题只计一次。

    题目与旧大纲的关系存在 `question_knowledge_points`，与 K12 的
    `question_k12_labels` 完全独立；两套结构因此可以各自筛出同一批题。
    """
    if index is None or parent_by_id is None:
        _outline, index, parent_by_id = _legacy_outline_data()
    buckets: dict[str, dict] = {}
    try:
        rows = conn.execute(
            "SELECT k.point_id, k.question_id, q.difficulty, q.question_type"
            " FROM question_knowledge_points k JOIN questions q ON q.id = k.question_id"
            " WHERE k.is_primary = 1"
        ).fetchall()
    except sqlite3.OperationalError:
        return {}
    for row in rows:
        point_id = str(row["point_id"] or "")
        if not point_id:
            continue
        try:
            question_id = int(row["question_id"])
        except (TypeError, ValueError):
            continue
        difficulty = str(row["difficulty"] or "")
        question_type = str(row["question_type"] or "")
        current = point_id
        visited: set[str] = set()
        while current and current in index and current not in visited:
            visited.add(current)
            bucket = buckets.get(current)
            if bucket is None:
                bucket = {
                    **{level: set() for level in LEVELS},
                    "_non_choice": {level: set() for level in LEVELS},
                }
                buckets[current] = bucket
            if difficulty in LEVELS:
                bucket[difficulty].add(question_id)
                if question_type != "single_choice":
                    bucket["_non_choice"][difficulty].add(question_id)
            current = str(parent_by_id.get(current) or "")
    result = {}
    for concept_id, bucket in buckets.items():
        result[concept_id] = {
            level: {
                "total": len(bucket[level]),
                "non_choice": len(bucket["_non_choice"][level]),
            }
            for level in LEVELS
        }
    return result


def _decorate_legacy_node(node: dict, supply_map: dict, system_title: str) -> dict:
    children = [
        _decorate_legacy_node(child, supply_map, system_title)
        for child in (node.get("children") or [])
    ]
    node_id = str(node.get("id") or "")
    supply = supply_map.get(node_id) or _empty_supply()
    concept_count = 1 + sum(child["concept_count"] for child in children)
    return {
        "id": node_id,
        "title": str(node.get("title") or ""),
        "name": str(node.get("title") or ""),
        "path": node.get("path") or [],
        "path_text": node.get("path_text") or "",
        "system": system_title,
        "grade": system_title,
        "is_leaf": not children,
        "concept_count": concept_count,
        "question_count": sum(bucket["total"] for bucket in supply.values()),
        "children": children,
    }


def _legacy_outline_tree(conn) -> tuple[list, dict, dict, dict]:
    outline, index, parent_by_id = _legacy_outline_data()
    supply_map = _legacy_supply_map(conn, index, parent_by_id)
    tree = [
        _decorate_legacy_node(system, supply_map, str(system.get("title") or ""))
        for system in (outline.get("systems") or [])
    ]
    stats = {
        "systems": len(tree),
        "branches": sum(len(item.get("children") or []) for item in tree),
        "concepts": len(index),
        "leaves": sum(1 for item in index.values() if item.get("is_leaf")),
    }
    return tree, stats, supply_map, index


def _legacy_units_map(conn) -> dict:
    rows = _rows(conn.execute(
        "SELECT * FROM v_handout_assets WHERE outline_scope = ?", (OUTLINE_SCOPE_LEGACY,)
    ))
    units: dict[str, dict] = {}
    for unit in rows:
        units.setdefault(str(unit["concept_id"]), {}).setdefault(unit["level_band"], []).append(unit)
    return units


# ---------------------------------------------------------------------------
# 自定义大纲
# ---------------------------------------------------------------------------
def _custom_outline_data(conn) -> tuple[list, dict, dict, dict]:
    """返回 (树, 统计, 平铺索引, 供给表)。"""
    from mathbank import custom_outline

    tree = custom_outline.build_tree(conn)
    index: dict[str, dict] = {}
    supply_map: dict[str, dict] = {}

    def walk(nodes: list, parent_id: str) -> None:
        for node in nodes:
            node_id = str(node.get("id") or "")
            index[node_id] = {
                "id": node_id,
                "title": node.get("title") or "",
                "name": node.get("name") or node.get("title") or "",
                "path": node.get("path") or [],
                "path_text": node.get("path_text") or "",
                "grade": node.get("grade") or "",
                "system": node.get("grade") or "自定义大纲",
                "is_leaf": bool(node.get("is_leaf")),
                "parent_id": parent_id,
                "links": node.get("links") or [],
                "source_count": node.get("source_count") or 0,
            }
            supply_map[node_id] = node.get("supply") or _empty_supply()
            walk(node.get("children") or [], node_id)

    walk(tree, "")
    # 挂在旧大纲节点下面的自定义节点也要能按 cu- 选中/生成，索引和供给表都要收。
    overlays = custom_outline.build_overlay_tree(conn)
    for base_id, roots in overlays.items():
        walk(roots, base_id)
    stats = custom_outline.stats(conn)
    stats["concepts"] = stats.get("nodes", 0)
    stats["leaves"] = stats.get("leaves", 0)
    stats["systems"] = stats.get("roots", 0)
    return tree, stats, index, supply_map


def _custom_units_map(conn) -> dict:
    rows = _rows(conn.execute(
        "SELECT * FROM v_handout_assets WHERE outline_scope = ?", (OUTLINE_SCOPE_CUSTOM,)
    ))
    units: dict[str, dict] = {}
    for unit in rows:
        units.setdefault(str(unit["concept_id"]), {}).setdefault(unit["level_band"], []).append(unit)
    return units


def _custom_node_units(conn, concept_id: str) -> dict:
    units: dict[str, list] = {}
    for unit in conn.execute(
        "SELECT * FROM v_handout_assets WHERE concept_id = ? AND outline_scope = ?",
        (concept_id, OUTLINE_SCOPE_CUSTOM),
    ).fetchall():
        units.setdefault(unit["level_band"], []).append(dict(unit))
    return units


def _custom_library_groups(conn, tree: list, supply_map: dict, index: dict) -> tuple[list, list]:
    """讲义库按自定义大纲顶层节点分组；真正出过讲义的父级节点也要保留。"""
    units_map = _custom_units_map(conn)
    groups: list[dict] = []
    seen: set[str] = set()

    def make_row(node: dict) -> dict:
        concept_id = str(node.get("id") or "")
        seen.add(concept_id)
        return {
            "concept_id": concept_id,
            "name": str(node.get("title") or ""),
            "grade": str(node.get("grade") or ""),
            "supply": supply_map.get(concept_id) or _empty_supply(),
            "units": units_map.get(concept_id) or {},
        }

    def collect(node: dict, result: list) -> None:
        children = node.get("children") or []
        if not children:
            result.append(node)
            return
        if str(node.get("id") or "") in units_map:
            result.append(node)
        for child in children:
            collect(child, result)

    sequence = 0
    for root in tree:
        rows: list[dict] = []
        collect(root, rows)
        if not rows and not root.get("links"):
            continue
        if not rows:
            rows = [root]
        sequence += 1
        groups.append({
            "id": f"custom:{root.get('id')}",
            "name": str(root.get("title") or ""),
            "grade": str(root.get("grade") or ""),
            "sort_order": sequence,
            "concepts": [make_row(node) for node in rows],
        })

    orphans = []
    for unit in _rows(conn.execute(
        "SELECT * FROM v_handout_assets WHERE outline_scope = ?", (OUTLINE_SCOPE_CUSTOM,)
    )):
        concept_id = str(unit["concept_id"])
        if concept_id in seen:
            continue
        node = index.get(concept_id) or {}
        unit["concept_name"] = node.get("title") or concept_id
        unit["grade"] = node.get("grade") or ""
        orphans.append(unit)
    return groups, orphans


def _legacy_relative_name(node: dict) -> str:
    path = [str(item) for item in (node.get("path") or []) if str(item)]
    # path[0] 是体系（初中数学等），path[1] 是讲义库里的章；行名从章以下开始。
    tail = path[2:] if len(path) > 2 else path[-1:]
    return " / ".join(tail) or str(node.get("title") or "")


def _legacy_library_nodes(node: dict, units_map: dict) -> list[dict]:
    """末级知识点 + 真正生成过讲义的父级节点，避免父级单元在库里消失。"""
    children = node.get("children") or []
    if not children:
        return [node]
    result = [node] if str(node.get("id") or "") in units_map else []
    for child in children:
        result.extend(_legacy_library_nodes(child, units_map))
    return result


def _legacy_library_groups(conn, tree: list, supply_map: dict, index: dict) -> tuple[list, list]:
    units_map = _legacy_units_map(conn)
    groups: list[dict] = []
    seen_concept_ids: set[str] = set()

    def make_row(node: dict) -> dict:
        concept_id = str(node.get("id") or "")
        seen_concept_ids.add(concept_id)
        return {
            "concept_id": concept_id,
            "name": _legacy_relative_name(node),
            "grade": str(node.get("grade") or ""),
            "supply": supply_map.get(concept_id) or _empty_supply(),
            "units": units_map.get(concept_id) or {},
        }

    sequence = 0
    for system in tree:
        system_title = str(system.get("title") or "")
        branches = system.get("children") or []
        if not branches:
            sequence += 1
            groups.append({
                "id": f"outline:{system.get('id')}",
                "name": system_title,
                "grade": system_title,
                "sort_order": sequence,
                "concepts": [make_row(system)],
            })
            continue
        for branch in branches:
            # 有固化单元的父节点也要出现在讲义库里，不能只列末级知识点。
            rows = _legacy_library_nodes(branch, units_map)
            unique: dict[str, dict] = {}
            for node in rows:
                unique.setdefault(str(node.get("id") or ""), node)
            if not unique:
                continue
            sequence += 1
            groups.append({
                "id": f"outline:{system.get('id')}:{branch.get('id')}",
                "name": str(branch.get("title") or ""),
                "grade": system_title,
                "sort_order": sequence,
                "concepts": [make_row(node) for node in unique.values()],
            })

    orphans = []
    for unit in _rows(conn.execute(
        "SELECT * FROM v_handout_assets WHERE outline_scope = ?", (OUTLINE_SCOPE_LEGACY,)
    )):
        concept_id = str(unit["concept_id"])
        if concept_id in seen_concept_ids:
            continue
        node = index.get(concept_id) or {}
        unit["concept_name"] = node.get("title") or concept_id
        unit["grade"] = node.get("system") or ""
        orphans.append(unit)
    return groups, orphans


# ---------------------------------------------------------------------------
# 讲义库
# ---------------------------------------------------------------------------
def _concept_summary(conn, concept_id: str, scope: str | None = None) -> dict:
    scope = normalize_outline_scope(scope or concept_scope(concept_id))
    if scope == OUTLINE_SCOPE_CUSTOM:
        _tree, _stats, index, supply_map = _custom_outline_data(conn)
        node = index.get(str(concept_id)) or {}
        return {
            "concept_id": concept_id,
            "name": node.get("title") or concept_id,
            "grade": node.get("grade") or "",
            "supply": supply_map.get(str(concept_id)) or _empty_supply(),
            "units": _custom_node_units(conn, str(concept_id)),
        }
    if scope == OUTLINE_SCOPE_LEGACY:
        _outline, index, parent_by_id = _legacy_outline_data()
        node = index.get(str(concept_id)) or {}
        supply_map = _legacy_supply_map(conn, index, parent_by_id)
        units = {}
        for unit in conn.execute(
            "SELECT * FROM v_handout_assets WHERE concept_id = ? AND outline_scope = ?",
            (concept_id, OUTLINE_SCOPE_LEGACY),
        ).fetchall():
            units.setdefault(unit["level_band"], []).append(dict(unit))
        return {
            "concept_id": concept_id,
            "name": node.get("title") or concept_id,
            "grade": node.get("system") or "",
            "supply": supply_map.get(str(concept_id)) or _empty_supply(),
            "units": units,
        }

    row = conn.execute(
        "SELECT id, name, grade FROM k12_nodes WHERE id = ?", (concept_id,)
    ).fetchone()
    name = row["name"] if row else concept_id
    grade = row["grade"] if row else ""
    supply = _empty_supply()
    for item in conn.execute(
        "SELECT q.difficulty, q.question_type, COUNT(DISTINCT q.id) AS n "
        "FROM questions q JOIN question_k12_labels l ON l.question_id = q.id "
        "WHERE l.node_id = ? AND l.status='confirmed' "
        "AND l.label_role = 'primary_concept' "
        "GROUP BY q.difficulty, q.question_type",
        (concept_id,),
    ).fetchall():
        bucket = supply.setdefault(item["difficulty"], {"total": 0, "non_choice": 0})
        bucket["total"] += int(item["n"])
        if item["question_type"] != "single_choice":
            bucket["non_choice"] += int(item["n"])
    units = {}
    for unit in conn.execute(
        "SELECT * FROM v_handout_assets WHERE concept_id = ?"
        " AND (outline_scope IS NULL OR outline_scope = ?)",
        (concept_id, OUTLINE_SCOPE_K12),
    ).fetchall():
        units.setdefault(unit["level_band"], []).append(dict(unit))
    return {"concept_id": concept_id, "name": name, "grade": grade,
            "supply": supply, "units": units}


def list_assets(scope: str | None = None) -> dict:
    scope = normalize_outline_scope(scope)
    conn = _conn()
    try:
        if scope == OUTLINE_SCOPE_CUSTOM:
            tree, outline_stats, index, supply_map = _custom_outline_data(conn)
            groups, orphans = _custom_library_groups(conn, tree, supply_map, index)
            return {
                "scope": OUTLINE_SCOPE_CUSTOM,
                "groups": groups,
                "orphans": orphans,
                "outline": tree,
                "outline_stats": outline_stats,
                "levels": [{"key": level, "name": LEVEL_NAMES[level]} for level in LEVELS],
            }
        if scope == OUTLINE_SCOPE_LEGACY:
            from mathbank import custom_outline

            tree, outline_stats, supply_map, index = _legacy_outline_tree(conn)
            groups, orphans = _legacy_library_groups(conn, tree, supply_map, index)
            return {
                "scope": OUTLINE_SCOPE_LEGACY,
                "groups": groups,
                "orphans": orphans,
                "outline": tree,
                # 老师挂在旧大纲节点下面的自定义节点，前端插到对应位置。
                "custom_overlays": custom_outline.build_overlay_tree(conn),
                "outline_stats": outline_stats,
                "levels": [{"key": level, "name": LEVEL_NAMES[level]} for level in LEVELS],
            }

        # 演示种子组（sort_order=0）是建库时种下的，必须排在真实章节之后，
        # 否则手机上打开知识点列表永远先看到“角平分线 / 勾股定理”，像是沿用了上一次的选点。
        groups = _rows(conn.execute(
            "SELECT * FROM handout_groups"
            " ORDER BY CASE WHEN COALESCE(sort_order, 0) <= 0 THEN 1 ELSE 0 END,"
            " sort_order, id"
        ))
        result = []
        for group in groups:
            concept_ids = _json(group.pop("concept_ids_json", "[]"), [])
            concepts = [_concept_summary(conn, cid, OUTLINE_SCOPE_K12) for cid in concept_ids]
            result.append({**group, "concepts": concepts})
        orphans = _rows(conn.execute(
            "SELECT * FROM v_handout_assets WHERE group_id IS NULL"
            " AND (outline_scope IS NULL OR outline_scope = ?)",
            (OUTLINE_SCOPE_K12,),
        ))
        for unit in orphans:
            node = conn.execute(
                "SELECT name, grade FROM k12_nodes WHERE id = ?", (unit["concept_id"],)
            ).fetchone()
            unit["concept_name"] = node["name"] if node else unit["concept_id"]
            unit["grade"] = node["grade"] if node else ""
        outline, outline_stats = shanghai_outline(conn)
        return {"scope": OUTLINE_SCOPE_K12, "groups": result, "orphans": orphans,
                "outline": outline, "outline_stats": outline_stats,
                "levels": [{"key": level, "name": LEVEL_NAMES[level]} for level in LEVELS]}
    finally:
        conn.close()


def publish_unit(unit_id: int) -> dict:
    """把某个单元发布为「该知识点×难度」的权威版本，其余已发布版本退役。"""
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT id, title, version, concept_id, level_band, status FROM handout_units WHERE id = ?",
            (unit_id,),
        ).fetchone()
        if row is None:
            return {"ok": False, "error": "单元不存在"}
        now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "UPDATE handout_units SET status='retired', updated_at=?"
            " WHERE concept_id=? AND level_band=? AND status='published' AND id<>?",
            (now, row["concept_id"], row["level_band"], unit_id),
        )
        conn.execute(
            "UPDATE handout_units SET status='published', updated_at=? WHERE id=?",
            (now, unit_id),
        )
        conn.commit()
        return {"ok": True, "unit_id": unit_id, "title": row["title"], "version": row["version"]}
    finally:
        conn.close()


def _unit_content_dict(unit: dict) -> dict:
    try:
        content = json.loads(unit.get("content_json") or "{}")
    except (TypeError, ValueError):
        content = {}
    return content if isinstance(content, dict) else {}


def _unit_signature(unit: dict, content: dict, items: list) -> str:
    """草稿单元的内容指纹：概念讲解 + 题目编排。

    发布时把指纹写进权威版本快照，之后用它判断课次里的这一节有没有再改过。
    """
    payload = {
        "concept_id": str(unit.get("concept_id") or ""),
        "level_band": str(unit.get("level_band") or ""),
        "title": str(unit.get("title") or ""),
        "concept": str(content.get("concept") or ""),
        "definition": str(content.get("definition") or ""),
        "skills": content.get("skills") or [],
        "items": [
            [str(item.get("step") or ""), int(item.get("order_index") or 0),
             int(item.get("question_id") or 0), int(item.get("work_lines") or 0)]
            for item in items
        ],
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _module_publish_state(conn, unit: dict, content: dict, items: list) -> dict:
    """备课台每个知识点标题旁要显示的发布状态。"""
    concept_id = str(unit.get("concept_id") or "")
    band = str(unit.get("level_band") or "")
    state = {
        "published": False,
        "stale": False,
        "version": None,
        "published_unit_id": None,
        "published_title": "",
        # 该知识点×程度已有别的权威版本时，发布提示要写明会替换哪一版。
        "existing_version": None,
        "tier_word": str(content.get("tier_word") or ""),
        "item_count": len(items),
    }
    if str(unit.get("status") or "") == "published":
        # 知识点打磨 / 讲义库走的是“原地发布”，课次直接引用权威单元。
        state.update(
            published=True,
            version=int(unit.get("version") or 0) or None,
            published_unit_id=int(unit.get("id") or 0) or None,
            published_title=str(unit.get("title") or ""),
        )
        return state
    if not concept_id or not band:
        return state
    row = conn.execute(
        "SELECT * FROM handout_units WHERE concept_id = ? AND level_band = ?"
        " AND status = 'published' ORDER BY version DESC LIMIT 1",
        (concept_id, band),
    ).fetchone()
    if row is None:
        return state
    published = dict(row)
    published_content = _unit_content_dict(published)
    state["existing_version"] = int(published.get("version") or 0) or None
    if int(published_content.get("published_from_unit_id") or 0) == int(unit.get("id") or 0):
        # 这一节发布过：内容没变就是「已发布」，改过就提示可以再发一版。
        state.update(
            published=True,
            version=int(published.get("version") or 0) or None,
            published_unit_id=int(published.get("id") or 0) or None,
            published_title=str(published.get("title") or ""),
            stale=str(published_content.get("published_signature") or "")
            != _unit_signature(unit, content, items),
        )
    return state


def _lesson_mode(review: dict, intake: dict) -> str:
    if str(review.get("mode") or "") == "custom":
        return "custom"
    polish = intake.get("polish") or {}
    if str(intake.get("mode") or "") == "polish" or bool(polish):
        return "polish"
    return "standard"


def publish_lesson_unit(lesson_id: int, unit_id: int) -> dict:
    """新建讲义：把其中一个知识点发布成该知识点的权威版本。

    一份标准讲义由多个知识点的单元拼成，不能像知识点打磨那样原地发布：
    课次里只要出现已发布单元，改题接口就会拒绝整份讲义。这里发布的是单元
    内容的快照副本，课次自己的单元保持草稿、可继续改，改完再发就是 v+1。
    """
    conn = _conn()
    try:
        lesson_row = conn.execute(
            "SELECT * FROM handout_lessons WHERE id = ?", (lesson_id,)
        ).fetchone()
        if lesson_row is None:
            raise LookupError("这份讲义不存在")
        lesson = dict(lesson_row)
        unit_ids = [int(item) for item in _json(lesson.get("unit_ids_json"), [])]
        if int(unit_id) not in unit_ids:
            raise ValueError("这个单元不属于这份讲义")
        review = _json(lesson.get("review_json"), {})
        intake = _json(lesson.get("intake_json"), {})
        mode = _lesson_mode(review, intake)
        if mode == "polish":
            raise ValueError("知识点打磨请用页面顶部的「发布为权威版本」")
        if mode == "custom":
            raise ValueError("指定题目讲义没有知识点单元，不能发布权威版本")

        unit_row = conn.execute(
            "SELECT * FROM handout_units WHERE id = ?", (unit_id,)
        ).fetchone()
        if unit_row is None:
            raise LookupError("单元不存在")
        unit = dict(unit_row)
        concept_id = str(unit.get("concept_id") or "")
        band = str(unit.get("level_band") or "level_3")
        if not concept_id:
            raise ValueError("这个单元没有关联知识点，不能发布")

        content = _unit_content_dict(unit)
        items = _rows(conn.execute(
            "SELECT * FROM handout_unit_items WHERE unit_id = ?"
            " ORDER BY step, order_index, id",
            (unit_id,),
        ))
        signature = _unit_signature(unit, content, items)
        now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        if str(unit.get("status") or "") == "published":
            return {"ok": True, "already": True, "in_place": True,
                    "lesson_id": int(lesson_id), "unit_id": int(unit_id),
                    "version": int(unit.get("version") or 0) or None,
                    "lesson": lesson_detail(int(lesson_id))}

        published = conn.execute(
            "SELECT * FROM handout_units WHERE concept_id = ? AND level_band = ?"
            " AND status = 'published' ORDER BY version DESC LIMIT 1",
            (concept_id, band),
        ).fetchone()
        replaced_version = None
        if published is not None:
            published = dict(published)
            published_content = _unit_content_dict(published)
            if (int(published_content.get("published_from_unit_id") or 0) == int(unit_id)
                    and str(published_content.get("published_signature") or "") == signature):
                return {"ok": True, "already": True, "lesson_id": int(lesson_id),
                        "unit_id": int(unit_id),
                        "version": int(published.get("version") or 0) or None,
                        "published_unit_id": int(published.get("id") or 0) or None,
                        "lesson": lesson_detail(int(lesson_id))}
            replaced_version = int(published.get("version") or 0) or None

        # 同知识点×程度只留一个权威版本（DB 部分唯一索引兜底）。
        conn.execute(
            "UPDATE handout_units SET status='retired', updated_at=?"
            " WHERE concept_id=? AND level_band=? AND status='published'",
            (now, concept_id, band),
        )
        row = conn.execute(
            "SELECT MAX(version) AS version FROM handout_units"
            " WHERE concept_id=? AND level_band=?",
            (concept_id, band),
        ).fetchone()
        version = int((row["version"] if row else 0) or 0) + 1
        content = dict(content)
        content["published_from_unit_id"] = int(unit_id)
        content["published_signature"] = signature
        content["published_at"] = now
        if not str(content.get("tier_word") or ""):
            level_word = intake.get("level_word") or {}
            tier_word = (str(level_word.get("normalized") or "")
                         if isinstance(level_word, dict) else "")
            if tier_word:
                content["tier_word"] = tier_word

        columns = _table_columns(conn, "handout_units")
        title = str(unit.get("title") or concept_id)
        payload = json.dumps(content, ensure_ascii=False)
        template = str(unit.get("template_json") or "{}")
        if "outline_scope" in columns:
            cursor = conn.execute(
                "INSERT INTO handout_units (concept_id, outline_scope, group_id, level_band,"
                " title, version, status, est_minutes, template_json, content_json,"
                " created_at, updated_at) VALUES (?,?,?,?,?,?,'published',?,?,?,?,?)",
                (concept_id, str(unit.get("outline_scope") or "k12"), unit.get("group_id"),
                 band, title, version, int(unit.get("est_minutes") or 25),
                 template, payload, now, now),
            )
        else:
            cursor = conn.execute(
                "INSERT INTO handout_units (concept_id, group_id, level_band, title, version,"
                " status, est_minutes, template_json, content_json, created_at, updated_at)"
                " VALUES (?,?,?,?,?,'published',?,?,?,?,?)",
                (concept_id, unit.get("group_id"), band, title, version,
                 int(unit.get("est_minutes") or 25), template, payload, now, now),
            )
        published_unit_id = int(cursor.lastrowid)
        for item in items:
            conn.execute(
                "INSERT INTO handout_unit_items (unit_id, step, order_index, question_id,"
                " difficulty, role_note, work_lines, hint, probe, teach_note, source_note)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (published_unit_id, item.get("step") or "", item.get("order_index") or 0,
                 item.get("question_id"), item.get("difficulty") or "",
                 item.get("role_note") or "", item.get("work_lines") or 0,
                 item.get("hint") or "", item.get("probe") or "",
                 item.get("teach_note") or "", item.get("source_note") or ""),
            )
        conn.commit()
        return {
            "ok": True,
            "lesson_id": int(lesson_id),
            "unit_id": int(unit_id),
            "published_unit_id": published_unit_id,
            "version": version,
            "title": title,
            "concept_id": concept_id,
            "level_band": band,
            "replaced_version": replaced_version,
            "lesson": lesson_detail(int(lesson_id)),
        }
    except sqlite3.IntegrityError as error:
        conn.rollback()
        raise ValueError(f"发布失败：同一知识点×程度已有权威版本（{error}）") from error
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def unit_detail(unit_id: int) -> dict | None:
    conn = _conn()
    try:
        row = conn.execute("SELECT * FROM handout_units WHERE id = ?", (unit_id,)).fetchone()
        if row is None:
            return None
        unit = dict(row)
        unit["template"] = _json(unit.pop("template_json", "{}"), {})
        unit["content"] = _json(unit.pop("content_json", "{}"), {})
        items = _rows(conn.execute(
            "SELECT * FROM handout_unit_items WHERE unit_id = ? ORDER BY step, order_index",
            (unit_id,),
        ))
        for item in items:
            item["question"] = _question_payload(conn, item["question_id"])
        unit["items"] = items
        return unit
    finally:
        conn.close()


def _audit_deleted_unit(unit: dict, items: int, lessons: list, notes: int) -> None:
    """留一条不含正文的审计记录；写不进去也不影响删除结果。"""
    try:
        LESSON_DELETE_AUDIT_DIR.mkdir(parents=True, exist_ok=True)
        record = {
            "deleted_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "unit_id": unit.get("id"),
            "concept_id": unit.get("concept_id") or "",
            "group_id": unit.get("group_id"),
            "level_band": unit.get("level_band") or "",
            "title": unit.get("title") or "",
            "version": unit.get("version"),
            "status": unit.get("status") or "",
            "items_deleted": items,
            "lessons_updated": lessons,
            "notes_detached": notes,
        }
        audit_file = LESSON_DELETE_AUDIT_DIR / "deleted_handout_units.jsonl"
        with audit_file.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


def delete_unit(unit_id: int) -> dict:
    """删除一个讲义单元（含题目编排），并从讲义课次的 unit_ids_json 里摘掉。

    课堂笔记保留：只把 `unit_id` 置空，笔记仍可按题目和学生查到。
    """
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT * FROM handout_units WHERE id = ?", (unit_id,)
        ).fetchone()
        if row is None:
            raise LookupError("单元不存在")
        unit = dict(row)
        items = conn.execute(
            "SELECT COUNT(*) FROM handout_unit_items WHERE unit_id = ?", (unit_id,)
        ).fetchone()[0]
        notes = conn.execute(
            "SELECT COUNT(*) FROM handout_notes WHERE unit_id = ?", (unit_id,)
        ).fetchone()[0]
        lessons = []
        for lesson in conn.execute(
            "SELECT id, unit_ids_json FROM handout_lessons WHERE unit_ids_json LIKE ?",
            (f"%{int(unit_id)}%",),
        ).fetchall():
            ids = _json(lesson["unit_ids_json"], [])
            kept = [item for item in ids if item != int(unit_id)]
            if len(kept) == len(ids):
                continue
            conn.execute(
                "UPDATE handout_lessons SET unit_ids_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(kept, ensure_ascii=False), now, lesson["id"]),
            )
            lessons.append(lesson["id"])
        conn.execute("UPDATE handout_notes SET unit_id = NULL WHERE unit_id = ?", (unit_id,))
        conn.execute("DELETE FROM handout_unit_items WHERE unit_id = ?", (unit_id,))
        conn.execute("DELETE FROM handout_units WHERE id = ?", (unit_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    _audit_deleted_unit(unit, int(items), lessons, int(notes))
    return {"deleted": True, "unit_id": unit_id, "title": unit.get("title") or "",
            "version": unit.get("version"), "items_deleted": int(items),
            "lessons_updated": lessons, "notes_detached": int(notes)}


# ---------------------------------------------------------------------------
# 课次（备课台数据）
# ---------------------------------------------------------------------------
def clean_source(source: str) -> str:
    if not source:
        return ""
    text = re.sub(r"（源题号[^）]*）", "", source)
    text = text.replace("公共题库资源：", "")
    return re.sub(r"\s{2,}", " ", text).strip(" （）")


def _question_payload(conn, question_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM questions WHERE id = ?", (question_id,)).fetchone()
    if row is None:
        return None
    row_keys = set(row.keys())
    text = row["answer_markdown"] or ""
    positions = []
    for marker in ANSWER_MARKERS:
        pos = text.find(marker)
        if pos != -1:
            positions.append((pos, marker))
    positions.sort()
    sections = {}
    head = text[:positions[0][0]].strip() if positions else text.strip()
    for index, (pos, marker) in enumerate(positions):
        end = positions[index + 1][0] if index + 1 < len(positions) else len(text)
        sections[marker.strip("【】")] = text[pos + len(marker):end].strip()
    # 题干交给网页题卡渲染器（question-render.js）：必须保留 tabular / choices
    # 等 LaTeX 结构，否则表格会先被摊平成 Markdown 竖线、再被渲染器当普通文字。
    # 答案与详解仍走 prepare_content（它们用题卡里的纯文本渲染器）。
    content = prepare_web_content(row["content"] or "")
    # 题干里内嵌的“答案图”去掉：同一张图不该既出现在题干又在解析配图里
    content, _dup_images = strip_answer_duplicate_images(content, row["answer_markdown"] or "")
    image_paths = usable_images(_json(row["image_paths"], []), row["answer_markdown"] or "")
    picked = figure_pick_name(conn, row["id"])
    if picked:
        first = [path for path in image_paths if os.path.basename(path) == picked]
        if first:
            image_paths = first + [path for path in image_paths if os.path.basename(path) != picked]
    extra_images: list = []
    slots = figure_slots(content)
    inline_paths = INLINE_IMAGE_RE.findall(content)
    if inline_paths:
        # 内嵌图不折叠：多图题原样显示，老师能一眼发现并去题库删题
        pass
    else:
        primary, extra_images = image_paths[:slots], image_paths[slots:]
        if primary:
            content = content + "\n\n" + "\n\n".join(f"![]({path})" for path in primary)
    detail_text = (sections.get("详解") or sections.get("分析") or "").strip()
    if detail_text in ("略", "无", "见答案"):
        detail_text = ""
    answer_text, answer_images = split_answer_images(head)
    detail_text, detail_images = split_answer_images(detail_text)
    answer_images = answer_images + detail_images
    answer_text = prepare_content(answer_text)
    # 解答题的“答案”往往就是完整过程，此时【详解】只剩“略”，不该再占一块
    detail_stub = detail_is_stub(detail_text)
    answer_label = "答案"
    if looks_like_solution(answer_text):
        answer_label = "证明" if answer_text.startswith("证明") else "解答"
    show_detail = not detail_stub
    return {
        "id": row["id"],
        "content": content,
        "question_type": row["question_type"] or "",
        "difficulty": row["difficulty"] or "",
        "difficulty_name": LEVEL_NAMES.get(row["difficulty"], ""),
        "source": clean_source(row["source"] or ""),
        "answer": answer_text,
        "answer_label": answer_label,
        "show_detail": show_detail,
        "answer_images": answer_images,
        "detail": prepare_content(strip_stub_parts(detail_text)) if show_detail else "",
        "insight": prepare_content(sections.get("点睛") or ""),
        "images": image_paths,
        "extra_images": extra_images,
        # 网页端按模块二题卡渲染：题末配图沿用题目自己的位置与尺寸
        "figure_align": (row["figure_align"] if "figure_align" in row_keys else "") or "right",
        "figure_size": (row["figure_size"] if "figure_size" in row_keys else "") or "auto",
        # 与模块二共用同一个收藏字段，备课台星标据此显示
        "is_favorite": bool(row["is_favorite"]),
    }


def lesson_detail(lesson_id: int) -> dict | None:
    conn = _conn()
    try:
        row = conn.execute("SELECT * FROM handout_lessons WHERE id = ?", (lesson_id,)).fetchone()
        if row is None:
            return None
        lesson = dict(row)
        unit_ids = _json(lesson.pop("unit_ids_json", "[]"), [])
        lesson["review"] = _json(lesson.pop("review_json", "{}"), {})
        lesson["intake"] = _json(lesson.pop("intake_json", "{}"), {})
        lesson["outline_scope"] = normalize_outline_scope(
            ((lesson["intake"].get("topic") or {}).get("scope"))
            or (lesson["intake"].get("outline_scope"))
        )
        modules = []
        unit_status: dict[int, str] = {}
        module_band = ""
        for unit_id in unit_ids:
            unit_row = conn.execute("SELECT * FROM handout_units WHERE id = ?", (unit_id,)).fetchone()
            if unit_row is None:
                continue
            unit = dict(unit_row)
            if not module_band:
                module_band = str(unit["level_band"] or "")
            unit_status[int(unit_id)] = str(unit["status"] or "")
            items = _rows(conn.execute(
                "SELECT * FROM handout_unit_items WHERE unit_id = ? ORDER BY step, order_index",
                (unit_id,),
            ))
            steps: dict[str, list] = {}
            for item in items:
                payload = _question_payload(conn, item["question_id"])
                if payload is None:
                    continue
                payload.update({"step": item["step"], "work_lines": item["work_lines"],
                                "hint": item["hint"], "probe": item["probe"]})
                steps.setdefault(item["step"], []).append(payload)
            try:
                unit_content = json.loads(unit["content_json"] or "{}")
            except (TypeError, ValueError):
                unit_content = {}
            if not isinstance(unit_content, dict):
                unit_content = {}
            modules.append({"unit_id": unit_id, "title": unit["title"],
                            "concept_id": unit["concept_id"], "steps": steps,
                            "status": str(unit["status"] or ""),
                            "publish": _module_publish_state(conn, unit, unit_content, items),
                            "concept": unit_content.get("concept") or ""})
        lesson["modules"] = modules
        review = lesson.get("review") or {}
        # 兼容本次改动前的课次：没有题数设置时给空对象，已有设置原样返回，
        # 备课台重新打开不会因为字段缺失而把前课复习题数当成未知。
        review.setdefault("question_counts", {})
        review.setdefault("concepts", [])
        custom_mode = str(review.get("mode") or "") == "custom"
        intake = lesson.get("intake") or {}
        polish = intake.get("polish") or {}
        polish_mode = str(intake.get("mode") or "") == "polish" or bool(polish)
        lesson["mode"] = _lesson_mode(review, intake)
        lesson["polish"] = {}
        if polish_mode:
            concept_id = str(polish.get("concept_id") or "")
            band = str(polish.get("band") or "")
            published = None
            if concept_id:
                if not band and module_band:
                    band = module_band
                published = conn.execute(
                    "SELECT * FROM handout_units WHERE concept_id = ? AND level_band = ?"
                    " AND status = 'published' ORDER BY version DESC LIMIT 1",
                    (concept_id, band),
                ).fetchone()
            lesson["polish"] = {
                **polish,
                "unit_ids": [int(item) for item in unit_ids],
                "unit_status": {str(key): value for key, value in unit_status.items()},
                "published": bool(published is not None
                                  and int(published["id"]) in unit_ids),
                "published_unit_id": int(published["id"]) if published is not None else None,
                "published_version": (int(published["version"])
                                      if published is not None else None),
                "published_title": published["title"] if published is not None else "",
            }
            if published is not None and int(published["id"]) not in unit_ids:
                lesson["polish"]["published_hint"] = (
                    f"这个知识点×程度已有一个权威版本 v{published['version']}，"
                    "本次打磨是新的草稿，发布后会替换它"
                )
        lesson["custom_items"] = []
        lesson["custom_title"] = ""
        lesson["custom_requirement"] = ""
        lesson["custom_question_type"] = ""
        # 标准讲义末尾的「补充练习」：老师生成后再用「指定题目」搜题追加的题。
        lesson["extra_items"] = []
        if custom_mode:
            # 指定题目模式没有 unit，题目顺序完全由 review.question_ids 决定
            intake_custom = (lesson.get("intake") or {}).get("custom") or {}
            question_ids = review.get("question_ids") or intake_custom.get("question_ids") or []
            seen = set()
            for value in question_ids:
                try:
                    question_id = int(value)
                except (TypeError, ValueError):
                    continue
                if question_id in seen:
                    continue
                seen.add(question_id)
                payload = _question_payload(conn, question_id)
                if payload is None:
                    continue
                payload["custom_index"] = len(lesson["custom_items"]) + 1
                lesson["custom_items"].append(payload)
            lesson["custom_title"] = str(review.get("title") or intake_custom.get("title") or "").strip()
            lesson["custom_requirement"] = str(review.get("query") or intake_custom.get("requirement") or "").strip()
            question_type = str(review.get("question_type") or intake_custom.get("question_type") or "")
            lesson["custom_question_type"] = (
                question_type if question_type in CUSTOM_QUESTION_TYPES else "")
            review_items = []
        else:
            # 学生档案里的错题会排在前课复习，标记出来方便老师在备课台认出来
            wrong_review_ids = set(review.get("wrong_question_ids") or [])
            review_items = []
            for item in review.get("items", []):
                payload = _question_payload(conn, int(item.get("question_id") or 0))
                if payload:
                    payload["wrong_review"] = int(item.get("question_id") or 0) in wrong_review_ids
                    review_items.append(payload)
            # 追加在讲义末尾的补充练习：独立一节，顺序就是老师勾题的顺序
            for item in review.get("extra_items") or []:
                payload = _question_payload(conn, int((item or {}).get("question_id") or 0))
                if payload:
                    lesson["extra_items"].append(payload)
        lesson["review_items"] = review_items
        # 错题本勾的错题：单独一节，排在前课复习之前
        wrong_spec = (lesson.get("intake") or {}).get("wrong_review") or {}
        wrong_items = []
        for item in wrong_spec.get("items") or []:
            question_id = int(item.get("question_id") or 0)
            payload = (_content_only_wrong_payload(item) if question_id < 0
                       else _question_payload(conn, question_id))
            if payload:
                payload["wrong_review_label"] = str(item.get("label") or "")
                wrong_items.append(payload)
        lesson["wrong_review"] = {
            "enabled": bool(wrong_items),
            "student_id": wrong_spec.get("student_id"),
            "student_name": str(wrong_spec.get("student_name") or ""),
            "items": wrong_items,
        }
        # 授课讲义不归属某个学生档案：错题标记按“这道题被标给了哪些学生”返回，
        # 备课台据此显示“已标 N 人”，并允许一次标给多个学生。
        question_ids = set()
        for module in modules:
            for step_items in (module.get("steps") or {}).values():
                for payload in step_items or []:
                    question_ids.add(int(payload["id"]))
        wrong_payloads = (lesson.get("wrong_review") or {}).get("items") or []
        for payload in [*lesson["custom_items"], *review_items,
                        *lesson["extra_items"], *wrong_payloads]:
            question_id = int(payload["id"])
            if question_id > 0:  # 图片批改错题是负 id，不对应题库题目
                question_ids.add(question_id)
        lesson["wrong_marks"] = _lesson_wrong_marks(conn, question_ids)
        lesson["notes_count"] = conn.execute(
            "SELECT COUNT(*) FROM handout_notes WHERE lesson_id = ?", (lesson_id,)
        ).fetchone()[0]
        return lesson
    finally:
        conn.close()


def lessons_for_student(student_id: int) -> list:
    conn = _conn()
    try:
        return _rows(conn.execute(
            "SELECT * FROM handout_lessons WHERE student_id = ? ORDER BY lesson_date DESC, id DESC",
            (student_id,),
        ))
    finally:
        conn.close()


def lessons_recent(limit: int = 20) -> list:
    from mathbank import teacher_portal

    owner = teacher_portal.current_owner()
    conn = _conn()
    try:
        if owner is not None:
            return _rows(conn.execute(
                "SELECT id, student_id, student_name, grade, title, lesson_date, status, page_count "
                "FROM handout_lessons WHERE owner_teacher_id = ? ORDER BY id DESC LIMIT ?",
                (owner, limit),
            ))
        return _rows(conn.execute(
            "SELECT id, student_id, student_name, grade, title, lesson_date, status, page_count "
            "FROM handout_lessons ORDER BY id DESC LIMIT ?", (limit,),
        ))
    finally:
        conn.close()


LESSON_DELETE_AUDIT_DIR = BANK_ROOT / "data_backup" / "deleted_handouts"


def _deletable_out_dir(row: dict) -> Path | None:
    """只认讲义工作区 out/ 下的产物目录，避免误删工作区外的老师文件。"""
    root = (WORKSPACE / "out").resolve()
    for key in ("docx_path", "pdf_path"):
        raw = str(row.get(key) or "").strip()
        if not raw:
            continue
        candidate = Path(raw)
        out_dir = candidate if candidate.is_dir() else candidate.parent
        try:
            resolved = out_dir.resolve()
        except OSError:
            continue
        if resolved != root and root in resolved.parents:
            return resolved
    return None


def _audit_deleted_lesson(row: dict, out_dir: Path | None, files: int, notes: int) -> None:
    """留一条不含正文的审计记录；写不进去也不影响删除结果。"""
    try:
        LESSON_DELETE_AUDIT_DIR.mkdir(parents=True, exist_ok=True)
        record = {
            "deleted_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "lesson_id": row.get("id"),
            "student_id": row.get("student_id"),
            "student_name": row.get("student_name") or "",
            "title": row.get("title") or "",
            "lesson_date": row.get("lesson_date") or "",
            "status": row.get("status") or "",
            "page_count": row.get("page_count") or 0,
            "docx_path": row.get("docx_path") or "",
            "pdf_path": row.get("pdf_path") or "",
            "out_dir": str(out_dir) if out_dir else "",
            "files_removed": files,
            "notes_deleted": notes,
        }
        audit_file = LESSON_DELETE_AUDIT_DIR / "deleted_handouts.jsonl"
        with audit_file.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


def delete_lesson(lesson_id: int) -> dict:
    """彻底删除一份讲义：产物目录、课堂笔记与课次记录，不做软删除。"""
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT * FROM handout_lessons WHERE id = ?", (lesson_id,)
        ).fetchone()
        if row is None:
            raise LookupError("课次不存在")
        lesson = dict(row)
        notes = conn.execute(
            "SELECT COUNT(*) FROM handout_notes WHERE lesson_id = ?", (lesson_id,)
        ).fetchone()[0]
    finally:
        conn.close()

    out_dir = _deletable_out_dir(lesson)
    files_removed = 0
    if out_dir is not None and out_dir.exists():
        files_removed = sum(1 for item in out_dir.rglob("*") if item.is_file())
        shutil.rmtree(out_dir)

    conn = _conn()
    try:
        conn.execute("DELETE FROM handout_notes WHERE lesson_id = ?", (lesson_id,))
        conn.execute("DELETE FROM handout_lessons WHERE id = ?", (lesson_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    _audit_deleted_lesson(lesson, out_dir, files_removed, int(notes))
    return {"deleted": True, "lesson_id": lesson_id, "files_removed": files_removed,
            "notes_deleted": int(notes), "out_dir": str(out_dir) if out_dir else ""}


# ---------------------------------------------------------------------------
# 笔记
# ---------------------------------------------------------------------------
def notes_for_question(question_id: int) -> list:
    conn = _conn()
    try:
        rows = _rows(conn.execute(
            "SELECT n.*, l.title AS lesson_title, l.lesson_date, s.name AS student_name "
            "FROM handout_notes n "
            "LEFT JOIN handout_lessons l ON l.id = n.lesson_id "
            "LEFT JOIN students s ON s.id = n.student_id "
            "WHERE n.question_id = ? ORDER BY n.created_at DESC, n.id DESC",
            (question_id,),
        ))
        for row in rows:
            row["ink"] = _json(row.pop("ink_json", "{}"), {})
            row["tags"] = _json(row.pop("tags_json", "[]"), [])
            row["error_tags"] = _json(row.pop("error_tags_json", "[]"), [])
        return rows
    finally:
        conn.close()


def save_note(payload: dict) -> dict:
    question_id = int(payload.get("question_id") or 0)
    if not question_id:
        raise ValueError("question_id 必填")
    conn = _conn()
    try:
        now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        note_id = payload.get("id")
        values = (
            payload.get("kind") or "prep",
            payload.get("body_md") or "",
            json.dumps(payload.get("ink") or {}, ensure_ascii=False),
            json.dumps(payload.get("tags") or [], ensure_ascii=False),
            json.dumps(payload.get("error_tags") or [], ensure_ascii=False),
            payload.get("unit_id"),
            payload.get("lesson_id"),
            payload.get("student_id"),
            now,
        )
        if note_id:
            conn.execute(
                "UPDATE handout_notes SET kind=?, body_md=?, ink_json=?, tags_json=?,"
                " error_tags_json=?, unit_id=?, lesson_id=?, student_id=?, updated_at=?"
                " WHERE id=?",
                values + (note_id,),
            )
        else:
            cursor = conn.execute(
                "INSERT INTO handout_notes (kind, body_md, ink_json, tags_json, error_tags_json,"
                " unit_id, lesson_id, student_id, updated_at, created_at, question_id)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                values + (now, question_id),
            )
            note_id = cursor.lastrowid
        conn.commit()
        return {"id": note_id}
    finally:
        conn.close()


def sync_note(note_id: int) -> dict:
    """一键入库：把笔记的文字摘要追加进 questions.review。

    手写笔画不参与入库（入的是题目点评的文字），只有手写的笔记必须给出可读原因，
    不能笼统报“入库失败”。
    """
    conn = _conn()
    try:
        note = conn.execute("SELECT * FROM handout_notes WHERE id = ?", (note_id,)).fetchone()
        if note is None:
            return {"ok": False, "error": "笔记不存在"}
        body = (note["body_md"] or "").strip()
        if not body:
            ink = _json(note["ink_json"], {})
            has_ink = bool(isinstance(ink, dict) and (ink.get("strokes") or []))
            return {
                "ok": False,
                "error": (
                    "这条笔记只有手写、没有文字；入库只把文字写进题目点评，手写暂不入库"
                    if has_ink else "笔记为空"
                ),
            }
        stamp = dt.date.today().isoformat()
        header = f"[讲义笔记 {stamp}]"
        question = conn.execute(
            "SELECT review FROM questions WHERE id = ?", (note["question_id"],)
        ).fetchone()
        previous = (question["review"] or "").strip() if question else ""
        merged = f"{previous}\n{header} {body}".strip() if previous else f"{header} {body}"
        conn.execute("UPDATE questions SET review = ? WHERE id = ?",
                     (merged[:4000], note["question_id"]))
        conn.execute("UPDATE handout_notes SET synced_at = ? WHERE id = ?",
                     (dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), note_id))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


def class_record(payload: dict) -> dict:
    payload = dict(payload)
    payload["kind"] = "class"
    return save_note(payload)


# ---------------------------------------------------------------------------
# 学生错题：备课台标记 → 学生档案 → 下一份讲义的前课复习
# ---------------------------------------------------------------------------
WRONG_QUESTION_LIMIT = 120


def _wrong_marks(conn, student_id, newest_first: bool = False) -> list:
    """该生的错题标记，默认按标记时间正序；题目已删的记录自动隐藏。"""

    try:
        student_id = int(student_id or 0)
    except (TypeError, ValueError):
        return []
    if student_id <= 0:
        return []
    order = "w.marked_at DESC, w.id DESC" if newest_first else "w.marked_at ASC, w.id ASC"
    return _rows(conn.execute(
        "SELECT w.id, w.student_id, w.question_id, w.lesson_id, w.unit_id,"
        " w.lesson_title, w.lesson_date, w.note, w.marked_at"
        " FROM handout_wrong_questions w"
        " JOIN questions q ON q.id = w.question_id"
        " WHERE w.student_id = ? ORDER BY " + order,
        (student_id,),
    ))


def _lesson_wrong_marks(conn, question_ids) -> list:
    """备课台只需要知道“这些题被标给了哪些学生”，不重复取题目正文。

    返回每一份错题标记（一题对多生各一条），带学生姓名，供题目卡显示
    “已标 N 人”和打开学生选择弹窗时回显。
    """

    ids = sorted({int(value) for value in question_ids if value})
    if not ids:
        return []
    placeholders = ",".join("?" * len(ids))
    try:
        rows = _rows(conn.execute(
            "SELECT w.id, w.student_id, w.question_id, w.lesson_id, w.unit_id,"
            " w.lesson_title, w.lesson_date, w.marked_at, s.name AS student_name"
            " FROM handout_wrong_questions w"
            " JOIN students s ON s.id = w.student_id"
            " JOIN questions q ON q.id = w.question_id"
            f" WHERE w.question_id IN ({placeholders})"
            " ORDER BY w.marked_at ASC, w.id ASC",
            tuple(ids),
        ))
    except sqlite3.Error:
        # 老库尚未建错题表时备课台仍应正常显示。
        return []
    return rows


def _wrong_question_cards(conn, student_id, limit: int = WRONG_QUESTION_LIMIT) -> list:
    items = []
    for mark in _wrong_marks(conn, student_id)[:limit]:
        payload = _question_payload(conn, int(mark["question_id"]))
        if not payload:
            continue
        payload["wrong_mark_id"] = mark["id"]
        payload["marked_at"] = mark["marked_at"]
        payload["mark_lesson_id"] = mark["lesson_id"]
        payload["mark_lesson_title"] = mark["lesson_title"]
        payload["mark_lesson_date"] = mark["lesson_date"]
        payload["mark_unit_id"] = mark["unit_id"]
        payload["mark_note"] = mark["note"]
        items.append(payload)
    return items


def wrong_questions_for_student(student_id: int, limit: int = WRONG_QUESTION_LIMIT) -> list:
    """学生档案里的错题卡片：题目本身 + 哪份讲义、什么时间标的。"""

    conn = _conn()
    try:
        return _wrong_question_cards(conn, student_id, limit)
    finally:
        conn.close()


WRONG_REVIEW_MAX = 12


def _plain_preview(text: str, limit: int = 110) -> str:
    """题干预览：去掉图片 Markdown 与多余空白，够老师在勾选面板里认题即可。"""
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", str(text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit] + ("…" if len(text) > limit else "")


def wrong_review_students() -> list:
    """「错题复习」学生下拉：错题本里有错题的学生（闯关 + 作业批改 + 课中讲义）。

    2026-11-07 之前这里只数作业批改错题，只有交过作业的学生才出现（线上只有 3 人，
    其余学生的闯关 / 课中讲义错题看不到）；现在与 ``/homework-wrong-book`` 同口径。
    """
    from mathbank import wrong_book
    from mathbank.database import SessionLocal

    db = SessionLocal()
    try:
        return wrong_book.review_students(db)
    except Exception:  # noqa: BLE001 - 还没有错题数据时面板照常打开
        return []
    finally:
        db.close()


def _content_only_wrong_payload(item: dict) -> dict | None:
    """备课台/预览里展示「图片批改错题」：内容来自卡片里随附的答案册 Markdown。"""

    try:
        question_id = int(item.get("question_id") or 0)
    except (TypeError, ValueError):
        return None
    content = str(item.get("content_md") or "").strip()
    if question_id >= 0 or not content:
        return None
    try:
        from mathbank import homework_service

        content = homework_service.handout_url_markdown(content)
        answer_markdown = homework_service.handout_url_markdown(
            str(item.get("answer_md") or ""))
    except Exception:  # noqa: BLE001 - 路径替换失败就原样显示，不要让卡片消失
        answer_markdown = str(item.get("answer_md") or "")
    positions = []
    for marker in ANSWER_MARKERS:
        pos = answer_markdown.find(marker)
        if pos != -1:
            positions.append((pos, marker))
    positions.sort()
    sections: dict[str, str] = {}
    head = answer_markdown[:positions[0][0]].strip() if positions else answer_markdown.strip()
    for index, (pos, marker) in enumerate(positions):
        end = positions[index + 1][0] if index + 1 < len(positions) else len(answer_markdown)
        sections[marker.strip("【】")] = answer_markdown[pos + len(marker):end].strip()
    detail = (sections.get("详解") or sections.get("分析") or "").strip()
    try:
        from mathbank import homework_service

        image_heights = homework_service.image_heights_pt(
            str(item.get("content_md") or ""), item.get("figure_widths") or {})
    except Exception:  # noqa: BLE001 - 高度只是网页预览用
        image_heights = {}
    return {
        "id": question_id,
        "content": content,
        "inline_image_heights": image_heights,
        "question_type": str(item.get("question_type") or ""),
        "difficulty": "",
        "difficulty_name": "",
        "source": str(item.get("source") or ""),
        "answer": head,
        "answer_label": "答案",
        "show_detail": bool(detail),
        "answer_images": [],
        "detail": "" if detail_is_stub(detail) else detail,
        "insight": sections.get("点睛") or "",
        "images": [],
        "extra_images": [],
        "figure_align": "center",
        "figure_size": "auto",
        "is_favorite": False,
        "content_only": True,
    }


def _content_only_wrong_entry(entry_id: int) -> dict | None:
    """图片批改错题的讲义内容（答案册 HTML → Markdown）；取不到时返回 None。"""

    try:
        from mathbank import homework_service

        return homework_service.wrong_entry_content(int(entry_id))
    except Exception:  # noqa: BLE001 - 内容缺失只影响这道题
        return None


def wrong_review_candidates(student_id: int) -> dict:
    """某位学生错题本里可以排进讲义的错题（闯关 / 作业批改 / 课中讲义）。

    只有带题库题号的错题才能进讲义（图片批改的错题没有题号，讲义无从渲染）；
    同一道题在多个来源里错过只列一次，取最近一次的出处。
    """
    from mathbank import wrong_book
    from mathbank.database import SessionLocal

    db = SessionLocal()
    try:
        book = wrong_book.review_entries(db, int(student_id))
    finally:
        db.close()
    items: list[dict] = []
    conn = _conn()
    try:
        for entry in book["entries"]:
            question_id = int(entry["question_id"])
            if question_id < 0:
                # 图片批改（一模留档）：题库里没有这道题，内容来自答案册。
                content = _content_only_wrong_entry(-question_id)
                if content is None:
                    continue
                items.append({
                    "question_id": question_id,
                    "stem": _plain_preview(content["content"]),
                    "question_type": content["question_type"],
                    "difficulty": "",
                    "difficulty_name": "",
                    "source": content["source"],
                    "wrong_source": entry.get("source") or "",
                    "wrong_source_label": wrong_book.REVIEW_SOURCE_LABELS.get(
                        entry.get("source") or "", ""),
                    "label": entry.get("label") or "",
                    "content_only": True,
                })
                continue
            row = conn.execute(
                "SELECT id, content, question_type, difficulty, source"
                " FROM questions WHERE id = ?", (question_id,)
            ).fetchone()
            if row is None:
                # 题库里已删除的题排不进讲义，也不占用勾选名额。
                continue
            items.append({
                "question_id": question_id,
                "stem": _plain_preview(row["content"]),
                "question_type": row["question_type"] or "",
                "difficulty": row["difficulty"] or "",
                "difficulty_name": LEVEL_NAMES.get(row["difficulty"] or "", ""),
                "source": row["source"] or "",
                "wrong_source": entry.get("source") or "",
                "wrong_source_label": wrong_book.REVIEW_SOURCE_LABELS.get(
                    entry.get("source") or "", ""),
                "label": entry.get("label") or "",
                "content_only": False,
            })
    finally:
        conn.close()
    return {
        "student": {"student_id": book["student_id"],
                    "student_name": book["student_name"]},
        "items": items,
        "wrong_count": book.get("wrong_count") or 0,
        "untracked_count": book.get("untracked") or 0,
        "max_items": WRONG_REVIEW_MAX,
    }


def wrong_question_owners(question_id: int) -> list:
    """备课台「删除错题」：这道题出现在哪些学生的错题本里（闯关 / 作业 / 讲义）。

    只统计，不改数据；弹窗据此预选有这道题的学生，并显示来源分布。
    """
    from mathbank import wrong_book
    from mathbank.database import SessionLocal, Student

    db = SessionLocal()
    try:
        items = []
        for student in db.query(Student).order_by(Student.id).all():
            counts = wrong_book.question_wrong_counts(db, student, int(question_id))
            if int(counts["total"]) <= 0:
                continue
            items.append({"student_id": int(student.id),
                          "student_name": student.name,
                          **counts})
    finally:
        db.close()
    items.sort(key=lambda item: (-int(item["total"]), str(item["student_name"])))
    return items


def remove_wrong_question(payload: dict) -> dict:
    """备课台「删除错题」：把这道题从所选学生的错题本里删掉。

    三个来源（闯关游戏 / 作业批改 / 课中讲义）一起清；只删错题本记录——
    闯关答题历史、作业批改结果、讲义正文和题库题目都不动。
    """
    from mathbank import wrong_book
    from mathbank.database import SessionLocal, Student

    try:
        question_id = int(payload.get("question_id") or 0)
    except (TypeError, ValueError):
        question_id = 0
    if question_id <= 0:
        raise ValueError("question_id 必填")
    student_ids = _requested_student_ids(payload)
    if not student_ids:
        raise ValueError("先选择学生再删除错题")
    if len(student_ids) > WRONG_MARK_STUDENTS_MAX:
        raise ValueError(f"一次最多给 {WRONG_MARK_STUDENTS_MAX} 名学生删除错题")
    conn = _conn()
    try:
        if conn.execute("SELECT id FROM questions WHERE id = ?", (question_id,)).fetchone() is None:
            raise ValueError("题目不存在或已被删除")
    finally:
        conn.close()
    db = SessionLocal()
    try:
        students = {int(student.id): student
                    for student in db.query(Student).filter(Student.id.in_(student_ids)).all()}
        missing = [student_id for student_id in student_ids if student_id not in students]
        if missing:
            raise ValueError("学生档案不存在：" + "、".join(str(value) for value in missing))
        results = []
        for student_id in student_ids:
            student = students[student_id]
            counts = wrong_book.remove_question_from_wrong_book(db, student, question_id)
            results.append({"student_id": student_id,
                            "student_name": student.name,
                            **counts})
        db.commit()
    finally:
        db.close()
    return {"ok": True, "question_id": question_id, "students": results,
            "removed": sum(int(item["total"]) for item in results)}


def _dedupe_wrong_review_ids(values) -> list:
    """错题复习的题号：题库题号为正，图片批改错题用负的错题条目 id（-entry_id）。"""
    ids: list[int] = []
    for value in values or []:
        try:
            question_id = int(value)
        except (TypeError, ValueError):
            continue
        if question_id == 0 or question_id in ids:
            continue
        ids.append(question_id)
    return ids


def _sanitize_wrong_review(raw) -> dict | None:
    """把前端传来的错题复习选择收敛成卡片字段；没勾题就当作没启用。"""
    if not isinstance(raw, dict) or not raw.get("enabled"):
        return None
    ids = _dedupe_wrong_review_ids(raw.get("question_ids"))[:WRONG_REVIEW_MAX]
    if not ids:
        return None
    student_id = None
    try:
        student_id = int(raw.get("student_id") or 0) or None
    except (TypeError, ValueError):
        student_id = None
    return {"enabled": True, "student_id": student_id,
            "student_name": str(raw.get("student_name") or "").strip(),
            "question_ids": ids}


def _prepare_wrong_review(card: dict) -> list:
    """生成前确认错题复习：补上每道题的错题本出处，并让指定题目 / 打磨模式忽略它。"""
    if str(card.get("mode") or "") in ("custom", "polish"):
        card.pop("wrong_review", None)
        return []
    spec = _sanitize_wrong_review(card.get("wrong_review"))
    if spec is None:
        card.pop("wrong_review", None)
        return []
    labels: dict[int, str] = {}
    try:
        from mathbank import wrong_book
        from mathbank.database import SessionLocal

        db = SessionLocal()
        try:
            book = wrong_book.review_entries(db, int(spec["student_id"] or 0))
        finally:
            db.close()
        spec["student_name"] = spec["student_name"] or (book.get("student_name") or "")
        labels = {int(entry["question_id"]): str(entry.get("label") or "")
                  for entry in book.get("entries") or []}
    except Exception:  # noqa: BLE001 - 出处只是讲解备注，查不到也要能生成
        labels = labels or {}
    items: list[dict] = []
    for question_id in spec["question_ids"]:
        label = labels.get(question_id) or "错题本"
        if question_id > 0:
            items.append({"question_id": question_id, "label": label})
            continue
        # 图片批改（一模留档）的错题：题目不在题库里，把答案册内容随卡片一起带给讲义引擎，
        # 讲义按「错题复习」原样排版（学生版留白、教师版带答案）。
        content = None
        try:
            from mathbank import homework_service

            content = homework_service.wrong_entry_content(-question_id)
        except Exception:  # noqa: BLE001 - 单题内容取不到就跳过这道，不挡住整份讲义
            content = None
        if not content:
            continue
        items.append({
            "question_id": question_id,
            "label": label,
            "content_only": True,
            "content_md": content["content"],
            "answer_md": content["answer_markdown"],
            "source": content["source"],
            "question_type": content["question_type"],
            "figure_widths": content.get("figure_widths") or {},
        })
    spec["items"] = items
    # 内容取不到的图片批改错题不要留在名单里，否则讲义生成时会再报一次「跳过」
    spec["question_ids"] = [item["question_id"] for item in items]
    card["wrong_review"] = spec
    return list(spec["question_ids"])


def wrong_question_ids(student_id, newest_first: bool = False) -> list:
    """生成新讲义时注入前课复习的错题题号（默认按标记顺序）。"""

    conn = _conn()
    try:
        return [int(mark["question_id"])
                for mark in _wrong_marks(conn, student_id, newest_first=newest_first)]
    finally:
        conn.close()


WRONG_MARK_STUDENTS_MAX = 200


def _requested_student_ids(payload: dict) -> list:
    """兼容单学生与多学生两种写法：``student_id`` / ``student_ids`` 取并集。"""

    ids: list[int] = []

    def add(value) -> None:
        try:
            student_id = int(value)
        except (TypeError, ValueError):
            return
        if student_id > 0 and student_id not in ids:
            ids.append(student_id)

    raw_list = payload.get("student_ids")
    if isinstance(raw_list, list):
        for value in raw_list:
            add(value)
    elif raw_list not in (None, ""):
        raise ValueError("student_ids 必须是学生编号数组")
    add(payload.get("student_id"))
    return ids


def mark_wrong_question(payload: dict) -> dict:
    """备课台点「标记错题」：写进**显式选择**的学生档案。

    讲义文件本身不归属任何学生，讲义上的学生字段只用于生成参考，不能用来
    决定错题归到谁名下；``student_ids`` 允许同一份讲义一次标给多个学生。
    同一学生同一道题重复标记只刷新时间与来源讲义。
    """

    try:
        question_id = int(payload.get("question_id") or 0)
    except (TypeError, ValueError):
        question_id = 0
    if question_id <= 0:
        raise ValueError("question_id 必填")
    lesson_id = payload.get("lesson_id")
    conn = _conn()
    try:
        if conn.execute("SELECT id FROM questions WHERE id = ?", (question_id,)).fetchone() is None:
            raise ValueError("题目不存在或已被删除")
        student_ids = _requested_student_ids(payload)
        if not student_ids:
            raise ValueError("先选择学生再标记错题：这份讲义不自动归属任何学生档案")
        if len(student_ids) > WRONG_MARK_STUDENTS_MAX:
            raise ValueError(f"一次最多给 {WRONG_MARK_STUDENTS_MAX} 名学生标记错题")
        lesson_title = ""
        lesson_date = ""
        if lesson_id:
            lesson = conn.execute(
                "SELECT id, title, lesson_date FROM handout_lessons WHERE id = ?",
                (int(lesson_id),),
            ).fetchone()
            if lesson is not None:
                lesson_title = lesson["title"] or ""
                lesson_date = lesson["lesson_date"] or ""
        placeholders = ",".join("?" * len(student_ids))
        students = {
            int(row["id"]): row["name"]
            for row in conn.execute(
                f"SELECT id, name FROM students WHERE id IN ({placeholders})",
                tuple(student_ids),
            )
        }
        missing = [student_id for student_id in student_ids if student_id not in students]
        if missing:
            raise ValueError("学生档案不存在：" + "、".join(str(value) for value in missing))
        now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        saved = []
        for student_id in student_ids:
            conn.execute(
                "INSERT INTO handout_wrong_questions (student_id, question_id, lesson_id, unit_id,"
                " lesson_title, lesson_date, note, marked_at, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(student_id, question_id) DO UPDATE SET"
                " lesson_id=excluded.lesson_id, unit_id=excluded.unit_id,"
                " lesson_title=excluded.lesson_title, lesson_date=excluded.lesson_date,"
                " note=excluded.note, marked_at=excluded.marked_at, updated_at=excluded.updated_at",
                (student_id, question_id, lesson_id, payload.get("unit_id"),
                 lesson_title, lesson_date, str(payload.get("note") or "")[:500], now, now, now),
            )
            mark = conn.execute(
                "SELECT * FROM handout_wrong_questions WHERE student_id = ? AND question_id = ?",
                (student_id, question_id),
            ).fetchone()
            saved.append({"student_id": student_id, "student_name": students[student_id],
                          "mark": dict(mark)})
        conn.commit()
        first = saved[0]
        return {"ok": True, "students": saved, "marks": [item["mark"] for item in saved],
                "student_id": first["student_id"], "student_name": first["student_name"],
                "mark": first["mark"]}
    finally:
        conn.close()


def delete_wrong_question(mark_id: int) -> dict:
    """学生档案里手动删掉一道错题：只删标记，题目本身不动。"""

    conn = _conn()
    try:
        mark = conn.execute(
            "SELECT * FROM handout_wrong_questions WHERE id = ?", (int(mark_id),)
        ).fetchone()
        if mark is None:
            raise LookupError("错题标记不存在")
        conn.execute("DELETE FROM handout_wrong_questions WHERE id = ?", (int(mark_id),))
        conn.commit()
        return {"ok": True, "deleted": dict(mark), "student_id": mark["student_id"],
                "question_id": mark["question_id"]}
    finally:
        conn.close()


def student_profile(student_id: int) -> dict:
    conn = _conn()
    try:
        student = conn.execute(
            "SELECT id, name, grade, class_name, practice_level FROM students WHERE id = ?",
            (student_id,),
        ).fetchone()
        if student is None:
            return {}
        lessons = _rows(conn.execute(
            "SELECT id, title, lesson_date, status FROM handout_lessons"
            " WHERE student_id = ? ORDER BY lesson_date DESC", (student_id,),
        ))
        notes = _rows(conn.execute(
            "SELECT n.*, q.content AS question_content FROM handout_notes n"
            " LEFT JOIN questions q ON q.id = n.question_id"
            " WHERE n.student_id = ? ORDER BY n.created_at DESC LIMIT 50", (student_id,),
        ))
        for note in notes:
            note["error_tags"] = _json(note.pop("error_tags_json", "[]"), [])
        wrong_questions = _wrong_question_cards(conn, student_id)
        return {"student": dict(student), "lessons": lessons, "notes": notes,
                "wrong_questions": wrong_questions,
                "wrong_question_count": len(wrong_questions)}
    finally:
        conn.close()


def supply(concept_id: str) -> dict:
    conn = _conn()
    try:
        return _concept_summary(conn, concept_id, concept_scope(concept_id))
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 输入卡与生成
# ---------------------------------------------------------------------------
CN_NUMBERS = {"两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7,
              "八": 8, "九": 9, "十": 10, "十二": 12, "十三": 13, "十四": 14,
              "十五": 15, "十六": 16, "十八": 18}

LEVEL_ALIASES = (
    ("中等偏上", "中等偏上"), ("中上", "中等偏上"),
    ("拔高", "拔高"), ("压轴", "拔高"),
    ("最低", "很差"), ("最简单", "很差"), ("很容易", "很差"), ("很差", "很差"),
    ("薄弱", "基础"), ("别太难", "基础"), ("不要太难", "基础"), ("基础", "基础"),
    ("中等", "中等"),
)

TIER_TARGET = {"很差": "level_1", "基础": "level_2", "中等": "level_2",
               "中等偏上": "level_3", "拔高": "level_3"}
TIER_LEVELS = {
    "很差": ["level_1", "level_2", "level_3"],
    "基础": ["level_1", "level_2", "level_3"],
    "中等": ["level_2", "level_3"],
    "中等偏上": ["level_2", "level_3", "level_4"],
    "拔高": ["level_3", "level_4", "level_5"],
}
TIER_BAN = {"很差": ["level_4", "level_5"], "基础": ["level_5"],
            "中等": ["level_5"], "中等偏上": ["level_5"], "拔高": []}


def _student_name_score(candidate: str, name: str) -> float:
    """口述姓名与档案姓名的相似度（0~1）。

    只做保守近似：同姓、同长度、最多差一个字（语音转写常见的同音字误差），
    其余情况一律 0 分，宁可让老师手动选，也不把别的学生认成这一个。
    """
    candidate = (candidate or "").strip()
    name = (name or "").strip()
    if len(candidate) < 2 or len(name) < 2:
        return 0.0
    if candidate == name:
        return 1.0
    if name in candidate:
        return 0.95
    if len(candidate) != len(name):
        return 0.0
    if candidate[0] != name[0]:
        return 0.0
    same = sum(1 for left, right in zip(candidate, name) if left == right)
    if same == len(name) - 1:
        return 0.8
    return same / len(name)


def _match_student(conn, text: str) -> tuple[dict | None, dict]:
    """在口述文本里找学生：先精确包含，再按“同姓且只差一个字”做近似匹配。

    返回 (学生行, 匹配信息)。匹配信息里的 spoken 是文本中实际出现的名字，
    fuzzy=True 表示发生了近似匹配（调用方应提示老师核对）。
    """
    text = (text or "").strip()
    from mathbank.student_visibility import is_student_hidden

    rows = [dict(row) for row in conn.execute(
        "SELECT id, name, grade, practice_level, extra_json FROM students ORDER BY id").fetchall()]
    rows = [row for row in rows if len((row.get("name") or "").strip()) >= 2 and not is_student_hidden(row)]
    for row in rows:
        row.pop("extra_json", None)
    if not text or not rows:
        return None, {}

    # 精确包含保持原有行为：多个姓名同时出现时取最长的那个（按匹配长度排序）。
    exact = [row for row in rows if (row.get("name") or "").strip() in text]
    if exact:
        row = max(exact, key=lambda item: len(item["name"]))
        return row, {"spoken": row["name"], "score": 1.0, "fuzzy": False}

    scored = []
    for row in rows:
        name = (row.get("name") or "").strip()
        best_score, spoken = 0.0, ""
        for index in range(len(text) - len(name) + 1):
            window = text[index:index + len(name)]
            score = _student_name_score(window, name)
            if score > best_score:
                best_score, spoken = score, window
        if best_score > 0:
            scored.append((best_score, spoken, row))
    if not scored:
        return None, {}

    scored.sort(key=lambda item: item[0], reverse=True)
    if scored[0][0] < 0.75:
        return None, {}
    if len(scored) > 1 and scored[0][0] - scored[1][0] < 0.1:
        return None, {"ambiguous": [scored[0][2]["name"], scored[1][2]["name"]]}
    score, spoken, row = scored[0]
    return row, {"spoken": spoken, "score": score, "fuzzy": True}


def _rule_card(conn, raw: dict, scope: str | None = None) -> dict:
    """规则版转写（AI 不可用时的兜底）。"""
    scope = normalize_outline_scope(scope)
    assumptions: list[str] = []
    student = None
    text = (raw.get("student") or "").strip()
    matched, match_info = _match_student(conn, text)
    if matched:
        student = dict(matched)
        if match_info.get("fuzzy"):
            assumptions.append(
                f"口述学生「{match_info.get('spoken') or text[:6]}」按最接近档案匹配为"
                f"「{student['name']}」，请核对"
            )
    elif match_info.get("ambiguous"):
        assumptions.append(
            "有多个相近的学生姓名（" + " / ".join(match_info["ambiguous"])
            + "），本次生成不绑定学生，导出时再确认"
        )

    topic_text = (raw.get("topic") or "").strip() or (raw.get("focus") or "").strip()
    concept_ids: list[str] = []
    if scope == OUTLINE_SCOPE_LEGACY:
        from mathbank.knowledge_outline import ensure_outline_files

        scored = []
        for node in (ensure_outline_files().get("leaf_points") or []):
            name = str(node.get("title") or "").strip()
            if len(name) >= 2 and name in topic_text:
                scored.append((len(name), int(node.get("level") or 0), str(node.get("id")), name))
        scored.sort(reverse=True)
        picked: list[tuple] = []
        for length, _level, concept_id, name in scored:
            # 「函数」被「二次函数」包含时不要再占一个名额；老师提几个就收几个。
            if any(name in other for _length, _level, _id, other in picked):
                continue
            picked.append((length, _level, concept_id, name))
        concept_ids = [item[2] for item in picked]
        if concept_ids:
            assumptions.append(f"按学科网大纲匹配到 {len(concept_ids)} 个知识点")
    elif scope == OUTLINE_SCOPE_CUSTOM:
        from mathbank import custom_outline

        flat = custom_outline.flat_tree(conn)
        if not flat:
            assumptions.append(
                "自定义大纲还没有节点：先在「自定义大纲」里新增节点并关联知识点"
            )
        scored = []
        for node in flat:
            title = str(node.get("title") or "").strip()
            score = 0
            hit_name = ""
            if len(title) >= 2 and title in topic_text:
                score = 100 + len(title)
                hit_name = title
            else:
                for link in node.get("links") or []:
                    name = str(link.get("name") or "").strip()
                    if len(name) >= 2 and name in topic_text:
                        score = max(score, 10 + len(name))
                        hit_name = name
            if score:
                scored.append((score, str(node["id"]), title, hit_name))
        scored.sort(reverse=True)
        picked: list[tuple] = []
        for score, concept_id, title, hit_name in scored:
            if any(title in other or other in title
                   for _score, _id, other, _hit in picked):
                continue
            picked.append((score, concept_id, title, hit_name))
        concept_ids = [item[1] for item in picked]
        if concept_ids:
            assumptions.append(f"按自定义大纲匹配到 {len(concept_ids)} 个节点")
    else:
        for group in conn.execute("SELECT * FROM handout_groups ORDER BY sort_order, id").fetchall():
            if group["name"] and group["name"] in topic_text:
                concept_ids.extend(_json(group["concept_ids_json"], []))
                assumptions.append(f"「{group['name']}」展开为 {len(concept_ids)} 个 Concept")
        if not concept_ids:
            scored = []
            for row in conn.execute("SELECT id, name FROM k12_nodes WHERE node_type='Concept'"):
                name = (row["name"] or "").strip()
                if len(name) >= 2 and name in topic_text:
                    scored.append((len(name), row["id"], name))
            scored.sort(reverse=True)
            picked: list[tuple] = []
            for length, concept_id, name in scored:
                # 「函数」被「二次函数」包含时不要再占一个名额；老师提几个就收几个
                if any(name in other for _length, _id, other in picked):
                    continue
                picked.append((length, concept_id, name))
            concept_ids = [item[1] for item in picked]
    if not concept_ids:
        assumptions.append("未能映射知识点，请人工指定")


    # 难度和学情已经并进“学情与这次难度”一个空；没有旧 level_word 时从学生原文里找难度。
    level_text = (raw.get("level_word") or "").strip()
    level_source = level_text or text
    level = ""
    for alias, canonical in LEVEL_ALIASES:
        if alias in level_source:
            level = canonical
            break
    if not level:
        practice = (student or {}).get("practice_level")
        level = {1: "很差", 2: "基础", 3: "中等", 4: "中等偏上", 5: "拔高"}.get(practice or 0, "中等")
        assumptions.append(f"难度未填，按档位推断为「{level}」")

    scale_text = raw.get("scale") or ""
    minutes, count = 120, 0          # count=0 表示老师没指定，完全按分钟数配平
    hour = re.search(r"(\d+(?:\.\d+)?)\s*个?\s*小时", scale_text)
    if hour:
        minutes = int(float(hour.group(1)) * 60)
    elif "两小时" in scale_text or "二小时" in scale_text:
        minutes = 120
    else:
        minute = re.search(r"(\d+)\s*分钟", scale_text)
        if minute:
            minutes = int(minute.group(1))
    num = re.search(r"(\d+)\s*[道题]", scale_text)
    if num:
        count = int(num.group(1))
    else:
        # 必须带量词才算，避免“两个小时”“两次”被当成题量
        cn = re.search(r"([一二两三四五六七八九十]{1,3})\s*[道题]", scale_text)
        if cn and cn.group(1) in CN_NUMBERS:
            count = CN_NUMBERS[cn.group(1)]

    # “上次讲到哪”和“复习范围”已经合并为“前课复习内容”一个空：
    # review 是老师原文，last 保留同一段文字供选题目录解析前置概念。
    review_raw = raw.get("review")
    if isinstance(review_raw, dict):
        review_text = str(review_raw.get("raw") or "").strip()
        review_ids = review_raw.get("concept_ids") or []
    else:
        review_text = str(review_raw or "").strip()
        review_ids = raw.get("review_concept_ids") or []
    last_text = (raw.get("last") or "").strip() or review_text
    # 老师在输入卡上勾的“前课复习知识点”必须原样带回，重解析不能把它清空
    review_concept_ids = []
    review_counts_raw = raw.get("review_question_counts") or {}
    if isinstance(review_raw, dict) and not review_counts_raw:
        review_counts_raw = review_raw.get("question_counts") or {}
    if not isinstance(review_counts_raw, dict):
        review_counts_raw = {}
    legacy_index = None
    custom_index = None
    if scope == OUTLINE_SCOPE_LEGACY:
        _outline, legacy_index, _parent = _legacy_outline_data()
    elif scope == OUTLINE_SCOPE_CUSTOM:
        _tree, _stats, custom_index, _supply_map = _custom_outline_data(conn)
    for concept_id in review_ids or []:
        concept_id = str(concept_id or "").strip()
        if not concept_id or concept_id in review_concept_ids:
            continue
        if legacy_index is not None:
            exists = concept_id in legacy_index
        elif custom_index is not None:
            exists = concept_id in custom_index
        else:
            exists = bool(
                conn.execute("SELECT 1 FROM k12_nodes WHERE id = ?", (concept_id,)).fetchone()
            )
        if exists:
            review_concept_ids.append(concept_id)
    review_question_counts = {}
    for concept_id in review_concept_ids:
        value = review_counts_raw.get(concept_id)
        if value is None:
            value = review_counts_raw.get(str(concept_id))
        if isinstance(value, bool):
            continue
        if isinstance(value, float) and not value.is_integer():
            continue
        try:
            count = int(value)
        except (TypeError, ValueError):
            continue
        if 1 <= count <= REVIEW_QUESTION_MAX:
            review_question_counts[concept_id] = count
    if not review_text and not last_text and not review_concept_ids:
        assumptions.append("复习范围未指定，将按前置知识点自动生成")

    goals = []
    if (raw.get("focus") or "").strip():
        goals.append(raw["focus"].strip())
    for concept_id in concept_ids[:2]:
        if scope == OUTLINE_SCOPE_LEGACY:
            node = (legacy_index or {}).get(concept_id) or {}
            name = node.get("title")
        elif scope == OUTLINE_SCOPE_CUSTOM:
            node = (custom_index or {}).get(concept_id) or {}
            name = node.get("title")
        else:
            row = conn.execute("SELECT name FROM k12_nodes WHERE id = ?", (concept_id,)).fetchone()
            name = row["name"] if row else ""
        if name:
            goals.append(f"理解「{name}」的定义与关键条件，并能规范书写推理过程")
    if len(goals) < 3:
        goals.append("完成变式训练，能在新情境中识别同一结构")

    return {
        "student": {"raw": text, "student_id": (student or {}).get("id"),
                    "display_name": (student or {}).get("name") or "",
                    "grade": (student or {}).get("grade") or "",
                    "practice_level": (student or {}).get("practice_level"),
                    "match": ("fuzzy" if match_info.get("fuzzy")
                              else "exact" if student else ""),
                    "spoken_name": match_info.get("spoken") or ""},
        "topic": {"raw": topic_text, "concept_ids": concept_ids, "source": "rule",
                  "scope": scope},
        "last": {"raw": last_text},
        "review": {"raw": review_text,
                   "mode": "manual" if (review_text or last_text or review_concept_ids) else "auto",
                   "concept_ids": review_concept_ids, "question_ids": [],
                   "question_counts": review_question_counts},
        "state": {"raw": raw.get("state") or ""},
        "focus": {"raw": raw.get("focus") or "", "goals": goals},
        "scale": {"raw": scale_text, "minutes": minutes, "question_count": count},
        "level_word": {"raw": level_text, "normalized": level,
                       "target": TIER_TARGET[level], "levels": TIER_LEVELS[level],
                       "ban": TIER_BAN[level]},
        "must": {"raw": raw.get("must") or ""},
        "exclude": {"raw": raw.get("exclude") or ""},
        "extra": {"raw": raw.get("extra") or ""},
        "homework": {"raw": raw.get("homework") or "", "mode": "paper"},
        "goals": goals,
        "assumptions": assumptions,
    }


def _drop_assumptions(card: dict, prefixes: tuple[str, ...]) -> None:
    """AI 已经改掉的字段，把规则版留下的旧假设一并删掉，避免界面自相矛盾。"""
    notes = card.get("assumptions") or []
    card["assumptions"] = [
        item for item in notes
        if not any(prefix and prefix in item for prefix in prefixes)
    ]


def _apply_ai(card: dict, ai: dict, students: list, concepts: list) -> None:
    """用 AI 结果覆盖规则结果（只覆盖它给出的字段）。"""
    by_student = {item["id"]: item for item in students}
    by_concept = {item["id"]: item for item in concepts}

    student_id = ai.get("student_id")
    if isinstance(student_id, int) and student_id in by_student:
        item = by_student[student_id]
        card["student"].update({
            "student_id": item["id"], "display_name": item["name"],
            "grade": item.get("grade") or "", "practice_level": item.get("practice_level"),
        })

    concept_ids = [cid for cid in (ai.get("concept_ids") or []) if cid in by_concept]
    if concept_ids:
        # 老师说了几个知识点就勾几个（2026-11-20 取消原来的只留前 3 个）
        card["topic"]["concept_ids"] = concept_ids
        card["topic"]["source"] = "ai"
        _drop_assumptions(card, ("未能映射知识点", "未能把知识点"))
    else:
        card["topic"]["source"] = "rule"
        if card["topic"]["concept_ids"]:
            card["assumptions"] = list(card.get("assumptions") or []) + [
                "AI 没有给出可用知识点，沿用规则匹配结果，请重点核对知识点"
            ]

    level = ai.get("level")
    if level in TIER_TARGET:
        card["level_word"]["normalized"] = level
        card["level_word"]["target"] = TIER_TARGET[level]
        card["level_word"]["levels"] = TIER_LEVELS[level]
        card["level_word"]["ban"] = TIER_BAN[level]
        _drop_assumptions(card, ("难度未填",))

    minutes = ai.get("minutes")
    if isinstance(minutes, int) and 20 <= minutes <= 300:
        card["scale"]["minutes"] = minutes
    count = ai.get("question_count")
    if isinstance(count, int) and 1 <= count <= 40:
        card["scale"]["question_count"] = count
    if ai.get("review_mode") in ("auto", "manual"):
        card["review"]["mode"] = ai["review_mode"]

    goals = [item for item in (ai.get("goals") or []) if isinstance(item, str) and item.strip()]
    if goals:
        card["goals"] = goals[:3]

    notes = [item for item in (ai.get("assumptions") or []) if isinstance(item, str)]
    if notes:
        card["assumptions"] = card.get("assumptions", []) + notes


def _concept_items(concept_ids: list, scope: str | None = None) -> list:
    """把知识点 id 解析成名称/年级/所属知识组，界面直接显示“AI 到底选了哪几个”。"""
    if not concept_ids:
        return []
    scope = normalize_outline_scope(scope or concept_scope(concept_ids[0]))
    if scope == OUTLINE_SCOPE_CUSTOM:
        conn = _conn()
        try:
            _tree, _stats, index, _supply = _custom_outline_data(conn)
        finally:
            conn.close()
        items = []
        for concept_id in concept_ids:
            node = index.get(str(concept_id)) or {}
            path = [str(item) for item in (node.get("path") or []) if str(item)]
            items.append({
                "id": concept_id,
                "name": node.get("title") or concept_id,
                "grade": node.get("grade") or "",
                "group": path[0] if len(path) > 1 else "",
            })
        return items
    if scope == OUTLINE_SCOPE_LEGACY:
        _outline, index, _parent = _legacy_outline_data()
        items = []
        for concept_id in concept_ids:
            node = index.get(str(concept_id)) or {}
            path = [str(item) for item in (node.get("path") or []) if str(item)]
            items.append({
                "id": concept_id,
                "name": node.get("title") or concept_id,
                "grade": node.get("system") or "",
                "group": path[1] if len(path) > 1 else "",
            })
        return items

    conn = _conn()
    try:
        group_of: dict[str, str] = {}
        for row in conn.execute(
            "SELECT name, concept_ids_json FROM handout_groups"
            " ORDER BY CASE WHEN COALESCE(sort_order, 0) <= 0 THEN 1 ELSE 0 END, sort_order, id"
        ).fetchall():
            for concept_id in _json(row["concept_ids_json"], []):
                group_of.setdefault(str(concept_id), row["name"])
        items = []
        for concept_id in concept_ids:
            row = conn.execute(
                "SELECT id, name, grade FROM k12_nodes WHERE id = ?", (concept_id,)
            ).fetchone()
            items.append({
                "id": concept_id,
                "name": (row["name"] if row else concept_id),
                "grade": (row["grade"] if row else ""),
                "group": group_of.get(concept_id, ""),
            })
        return items
    finally:
        conn.close()


CARD_FIELDS = ("student", "topic", "review", "focus", "scale")
_LEGACY_INPUT_FIELDS = ("last", "state", "level_word", "must", "exclude", "extra", "homework")


def _intake_fields(raw: dict) -> dict:
    """老师这次填/说的 5 个空，原样回传前端，方便单独修改。"""
    return {key: str(raw.get(key) or "").strip() for key in CARD_FIELDS}


def _has_intake_input(raw: dict) -> bool:
    return any(str(raw.get(key) or "").strip()
               for key in CARD_FIELDS + _LEGACY_INPUT_FIELDS)


def normalize_card(raw: dict) -> dict:
    raw = dict(raw or {})
    transcript = str(raw.get("transcript") or "").strip()[:4000]
    scope = normalize_outline_scope(
        raw.get("outline_scope") or raw.get("scope") or raw.get("topic_scope")
    )
    raw["outline_scope"] = scope

    conn = _conn()
    try:
        students = [dict(row) for row in conn.execute(
            "SELECT id, name, grade, practice_level FROM students").fetchall()]
        if scope == OUTLINE_SCOPE_LEGACY:
            from mathbank.knowledge_outline import ensure_outline_files

            concepts = [
                {"id": item["id"], "name": item.get("title") or "", "grade": item.get("system") or ""}
                for item in (ensure_outline_files().get("leaf_points") or [])
            ]
            groups = []
        elif scope == OUTLINE_SCOPE_CUSTOM:
            from mathbank import custom_outline

            tree = custom_outline.build_tree(conn, include_supply=False)
            concepts = []

            def collect(nodes: list, bucket: list) -> None:
                for node in nodes:
                    bucket.append({
                        "id": node["id"],
                        "name": node["title"],
                        "grade": node.get("grade") or "",
                    })
                    collect(node.get("children") or [], bucket)
                return bucket

            concepts = collect(tree, [])
            groups = []
            for root in tree:
                ids = [str(item["id"]) for item in collect([root], [])]
                groups.append({
                    "name": root["title"],
                    "grade": root.get("grade") or "",
                    "concept_ids": ids,
                })
        else:
            concepts = [dict(row) for row in conn.execute(
                "SELECT id, name, grade FROM k12_nodes WHERE node_type='Concept'").fetchall()]
            groups = []
            for row in conn.execute(
                "SELECT name, grade, concept_ids_json FROM handout_groups"
                " ORDER BY CASE WHEN COALESCE(sort_order, 0) <= 0 THEN 1 ELSE 0 END, sort_order, id"
            ).fetchall():
                groups.append({"name": row["name"], "grade": row["grade"],
                               "concept_ids": _json(row["concept_ids_json"], [])})
    finally:
        conn.close()

    ai = None
    if transcript or _has_intake_input(raw):
        try:
            from mathbank import handout_ai

            ai = handout_ai.normalize(raw, students, concepts, groups)
        except Exception as exc:  # noqa: BLE001
            ai = {"__error__": f"{type(exc).__name__}: {exc}"}

    fields = _intake_fields(raw)
    effective = dict(raw)
    if ai and not ai.get("__error__") and transcript:
        # 整段口述：以模型拆分出的 5 个空为准，右侧卡片也从同一份文字生成，
        # 避免“卡片里一套、输入框里一套”。
        for key in CARD_FIELDS:
            if ai.get("fields", {}).get(key):
                fields[key] = ai["fields"][key]
        effective.update(fields)

    conn = _conn()
    try:
        card = _rule_card(conn, effective, scope)
    finally:
        conn.close()
    card["topic"]["scope"] = scope

    meta = {"source": "rule", "model": "", "elapsed_ms": 0, "error": "",
            "concept_source": "rule"}
    if ai and not ai.get("__error__"):
        _apply_ai(card, ai, students, concepts)
        meta.update({"source": "ai", "model": ai.get("__model__") or "",
                     "elapsed_ms": ai.get("__elapsed_ms__") or 0})
    elif ai:
        meta["error"] = ai.get("__error__") or ""
        card["assumptions"].append("AI 转写失败，已退回规则版；请核对难度与题量")
        if transcript:
            card["assumptions"].append("整段语音没有被 AI 拆开，请手动填 5 个空或重试")
    elif transcript:
        meta["error"] = "未配置 AI 密钥"
        card["assumptions"].append("没有配置 AI 密钥，整段语音无法自动拆分，请手动填 5 个空")

    meta["concept_source"] = card["topic"].get("source") or "rule"
    if fields.get("student") and not card["student"].get("student_id"):
        card["assumptions"].append(
            "没匹配到学生；本次生成不绑定学生，学生名字在备课台导出时再选"
        )
    card["topic"]["items"] = _concept_items(card["topic"]["concept_ids"], scope)
    card.setdefault("review", {})
    card["review"]["items"] = _concept_items(card["review"].get("concept_ids") or [], scope)
    # 重新转写时不丢老师已经在「错题本」里勾好的错题复习
    card["wrong_review"] = _sanitize_wrong_review(raw.get("wrong_review"))
    card["meta"] = meta
    card["intake_fields"] = fields
    card["transcript"] = transcript
    return card


CUSTOM_MAX_ITEMS = 300
CUSTOM_QUESTION_TYPES = ("single_choice", "fill_in_blank", "detailed_answer")


def _carry_qr(card: dict, raw: dict) -> dict:
    """把「末页上传作业二维码」开关带进重建出来的卡片。

    指定题目 / 知识点打磨会按白名单重新拼一份 card，排版选项不在白名单里就会
    被丢掉，老师勾了也不出那一页；这里显式带过去。旧卡片（2026-11-27 之前）
    这个开关叫 daily_qr，读出来统一落到 student_qr，重排时不会再印回每日答题。
    """
    spec = (raw or {}).get("student_qr") or (raw or {}).get("daily_qr")
    if isinstance(spec, dict):
        card["student_qr"] = dict(spec)
    return card


def _student_entry_url() -> str:
    """学生扫码要打开的「学生入口」（首页就是上传作业，全班共用一张码）。

    地址口径与作业卷子末尾那张码一致，统一走 ``mathbank.student_entry``：
    ``STUDENT_ENTRY_URL`` → ``MATHBANK_PUBLIC_BASE_URL + /student/``，本机地址
    （127.0.0.1 / localhost）手机扫了打不开，当作没配。
    """
    return student_entry.entry_url()


def custom_card(raw: dict) -> dict:
    """指定题目模式：老师勾了哪些题就出哪些题，不排知识点、不生成前课复习与正课标题。"""
    question_ids = []
    for value in raw.get("question_ids") or []:
        try:
            question_id = int(value)
        except (TypeError, ValueError):
            continue
        if question_id > 0 and question_id not in question_ids:
            question_ids.append(question_id)
    if not question_ids:
        raise ValueError("还没有勾选题目：先搜题，再把要出的题加入讲义")
    if len(question_ids) > CUSTOM_MAX_ITEMS:
        raise ValueError(f"一讲最多 {CUSTOM_MAX_ITEMS} 道题，请拆成两讲")

    title = str(raw.get("title") or "").strip()[:80]
    requirement = str(raw.get("query") or raw.get("requirement") or "").strip()[:500]
    question_type = str(raw.get("question_type") or "").strip()
    if question_type not in CUSTOM_QUESTION_TYPES:
        question_type = ""

    conn = _conn()
    try:
        card = _rule_card(conn, {
            "student": raw.get("student") or "",
            "topic": title or requirement,
            "scale": f"{len(question_ids)}道题",
        })
    finally:
        conn.close()

    card["mode"] = "custom"
    outline_scope = normalize_outline_scope(raw.get("outline_scope"))
    card["custom"] = {
        "title": title or requirement or "题目精选",
        "requirement": requirement,
        "question_type": question_type,
        "question_ids": question_ids,
        "outline_scope": outline_scope,
    }
    card["topic"] = {"raw": requirement, "concept_ids": [], "source": "custom",
                     "scope": outline_scope, "items": []}
    card["last"] = {"raw": ""}
    card["review"] = {"raw": "", "mode": "custom", "concept_ids": [],
                      "question_ids": [], "items": []}
    card["focus"] = {"raw": "", "goals": []}
    card["scale"] = {"raw": str(len(question_ids)), "minutes": 0,
                     "question_count": len(question_ids)}
    card["assumptions"].append(
        "指定题目模式：不生成学习目标、前课复习与正课环节，按勾选顺序逐题排版"
    )
    grade_ceiling = str(raw.get("grade_ceiling") or "").strip()
    if grade_ceiling:
        # 指定题目不自动剔除，但带着年级上限时按它提示「这些题超纲了」。
        card["grade_ceiling"] = grade_ceiling
    card["meta"] = {"source": "rule", "model": "", "elapsed_ms": 0, "error": "",
                    "concept_source": "custom"}
    card["intake_fields"] = {"custom": requirement}
    return _carry_qr(card, raw)


# 「知识点打磨」五档程度。band 与 handout/src/handout/select.py 的
# POLISH_TIER_BANDS 必须一致：五档各自占用一个单元难度带，发布时互不顶掉。
POLISH_TIERS = {
    "很差": ("level_1", ["level_1", "level_2", "level_3"], ["level_4", "level_5"], "level_1"),
    "基础": ("level_2", ["level_1", "level_2", "level_3"], ["level_5"], "level_2"),
    "中等": ("level_2", ["level_2", "level_3"], ["level_5"], "level_3"),
    "中等偏上": ("level_3", ["level_2", "level_3", "level_4"], ["level_5"], "level_4"),
    "拔高": ("level_3", ["level_3", "level_4", "level_5"], [], "level_5"),
}
POLISH_VARIANT_MAX = 16


def _polish_concept(scope: str, concept_id: str) -> dict:
    """校验知识点确实是可选的概念，并取回名称。"""
    if scope == OUTLINE_SCOPE_CUSTOM:
        conn = _conn()
        try:
            _tree, _stats, index, _supply = _custom_outline_data(conn)
        finally:
            conn.close()
        node = index.get(str(concept_id))
        if node is None:
            raise ValueError("这个自定义节点不存在，请重新选择")
        return {"id": concept_id, "name": str(node.get("title") or concept_id),
                "grade": str(node.get("grade") or "")}
    if scope == OUTLINE_SCOPE_LEGACY:
        from mathbank.knowledge_outline import ensure_outline_files

        leaves = {
            str(item["id"]): item
            for item in (ensure_outline_files().get("leaf_points") or [])
        }
        item = leaves.get(concept_id)
        if item is None:
            raise ValueError("这个知识点不是旧大纲的末级知识点，请重新选择")
        return {"id": concept_id, "name": str(item.get("title") or concept_id),
                "grade": str(item.get("system") or "")}
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT id, name, grade FROM k12_nodes WHERE id = ? AND node_type = 'Concept'",
            (concept_id,),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise ValueError("这个知识点不存在，请重新选择")
    return {"id": concept_id, "name": row["name"], "grade": row["grade"] or ""}


def _polish_created_dates(raw: dict) -> tuple[str, str]:
    """知识点打磨的录入日期范围（北京时间自然日），两端都可以留空。"""

    def parse(value, label):
        text = str(value or "").strip()
        if not text:
            return ""
        try:
            dt.date.fromisoformat(text)
        except ValueError as exc:
            raise ValueError(f"{label}必须是 YYYY-MM-DD 格式的日期") from exc
        return text

    created_from = parse(raw.get("created_from"), "起始录入日期")
    created_to = parse(raw.get("created_to"), "结束录入日期")
    if created_from and created_to and created_from > created_to:
        raise ValueError("起始录入日期不能晚于结束录入日期")
    return created_from, created_to


def polish_card(raw: dict) -> dict:
    """知识点打磨：一个知识点 × 五档程度 × 可指定变式数量。

    「不选学生」之后卡片没有 student.grade，选题会退化成全年级；这里单独
    接收老师选的年级上限，写进 student.grade，交给 build_polish_plan 剔除超纲题。
    """
    concept_id = str(raw.get("concept_id") or "").strip()
    if not concept_id:
        raise ValueError("先选一个要打磨的知识点")
    scope = normalize_outline_scope(
        raw.get("outline_scope") or raw.get("scope") or concept_scope(concept_id)
    )
    concept = _polish_concept(scope, concept_id)
    tier = str(raw.get("tier") or raw.get("level_word") or "中等").strip()
    if tier not in POLISH_TIERS:
        raise ValueError("程度只能是：" + " / ".join(POLISH_TIERS))
    target, levels, ban, band = POLISH_TIERS[tier]
    student_raw = raw.get("student")
    polish_raw = raw.get("polish")
    student_grade = (student_raw.get("grade") if isinstance(student_raw, dict)
                     else student_raw if isinstance(student_raw, str) else "")
    polish_grade = polish_raw.get("grade") if isinstance(polish_raw, dict) else ""
    grade = str(
        raw.get("grade")
        or raw.get("student_grade")
        or student_grade
        or polish_grade
        or ""
    ).strip()[:30]
    if grade in {"不限", "不限年级", "全部", "全年级"}:
        grade = ""
    if grade and not re.search(
        r"预初|预备年级|初[一二三1-3]|[一二三四五六七八九1-9]\s*年级", grade
    ):
        raise ValueError(f"年级格式无法识别：{grade}")
    try:
        variants = int(raw.get("variant_count", 4))
    except (TypeError, ValueError):
        variants = 4
    variants = max(0, min(POLISH_VARIANT_MAX, variants))
    created_from, created_to = _polish_created_dates(raw)
    name = concept["name"]
    card = {
        "mode": "polish",
        "polish": {
            "concept_id": concept_id,
            "concept_name": name,
            "tier": tier,
            "band": band,
            "variant_count": variants,
            "scope": scope,
            "grade": grade,
            "created_from": created_from,
            "created_to": created_to,
        },
        # 生成环节不再绑定学生；学生名字在备课台导出时再选。
        # grade 只是这次选题的年级上限，不是学生档案年级。
        "student": {"student_id": None, "display_name": "", "grade": grade,
                    "practice_level": None},
        "topic": {
            "raw": name, "concept_ids": [concept_id], "source": "manual",
            "scope": scope, "items": _concept_items([concept_id], scope),
            "question_counts": {concept_id: 2 + variants},
        },
        "last": {"raw": ""},
        "review": {"raw": "", "mode": "manual", "concept_ids": [],
                   "question_ids": [], "items": []},
        "focus": {"raw": "", "goals": []},
        "scale": {"raw": f"{2 + variants}道题", "minutes": 120, "question_count": 0},
        "level_word": {"normalized": tier, "target": target,
                       "levels": list(levels), "ban": list(ban), "band": band},
        "assumptions": [
            "知识点打磨：只排概念讲解、概念辨析、例题与变式，不出前课复习；"
            "变式数量按老师的选择。",
        ],
        "meta": {"source": "rule", "model": "", "elapsed_ms": 0, "error": "",
                 "concept_source": "manual"},
        "intake_fields": {"polish": name},
    }
    return _carry_qr(card, raw)


def parse_transcript(transcript: str, outline_scope: str | None = None) -> dict:
    """把一整段口语拆成 5 个空，并生成同一份转写卡片。"""
    text = str(transcript or "").strip()
    if not text:
        raise ValueError("没有识别到文字")
    if len(text) > 4000:
        text = text[:4000]
    card = normalize_card({"transcript": text, "outline_scope": outline_scope})
    return {"ok": True, "transcript": text,
            "fields": card.get("intake_fields") or {},
            "card": card}


REVIEW_WRONG_MAX = 6
REVIEW_QUESTION_MAX = 30


def _inject_wrong_questions(card: dict, limit: int = REVIEW_WRONG_MAX) -> list:
    """把学生档案里的错题排进前课复习（最近的先复习）；指定题目模式不注入。"""

    student_id = (card.get("student") or {}).get("student_id")
    if not student_id:
        return []
    if str(card.get("mode") or "") == "custom":
        return []
    try:
        wrong_ids = _dedupe_question_ids(wrong_question_ids(student_id, newest_first=True))
    except Exception:  # noqa: BLE001 - 错题注入失败不能挡住正常生成
        return []
    wrong_ids = wrong_ids[:limit]
    if not wrong_ids:
        return []
    review = card.get("review")
    if not isinstance(review, dict):
        review = {}
        card["review"] = review
    # 错题排最前，老师手动指定的复习题跟在后面
    review["question_ids"] = _dedupe_question_ids(list(wrong_ids) + list(review.get("question_ids") or []))
    review["wrong_question_ids"] = wrong_ids
    return wrong_ids


def generate_lesson(card: dict, timeout: int = 900) -> dict:
    """调用工作区 CLI 生成讲义，返回 lesson_id 与产物目录。"""
    card = dict(card or {})
    if not WORKSPACE.exists():
        return {"ok": False, "error": f"工作区不存在：{WORKSPACE}"}
    if str(card.get("mode") or "") == "custom" and not card.get("custom"):
        try:
            card = custom_card(card)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
    if str(card.get("mode") or "") == "polish" and not card.get("polish"):
        try:
            card = polish_card(card)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
    # 末页「上传作业」二维码：老师只勾了开关，入口地址按题库侧配置补齐
    student_qr = card.get("student_qr")
    if isinstance(student_qr, dict) and student_qr.get("enabled") and not str(student_qr.get("url") or "").strip():
        entry = _student_entry_url()
        if entry:
            card["student_qr"] = {**student_qr, "url": entry}
    # 老师从「错题本」勾的题：单独一节「错题复习」，排在前课复习之前。
    wrong_review_ids = _prepare_wrong_review(card)
    # 上课前先把学生档案里的错题拉进「前课复习」，老师也可在输入卡里再指定复习题。
    # 知识点打磨与学生无关，不注入错题。
    injected_wrong_ids = ([] if str(card.get("mode") or "") == "polish"
                          else _inject_wrong_questions(card))
    if wrong_review_ids and injected_wrong_ids:
        # 已经排在「错题复习」里的题不在前课复习里重复出现
        promoted = set(wrong_review_ids)
        review = card.get("review") or {}
        review["question_ids"] = [question_id for question_id in (review.get("question_ids") or [])
                                  if question_id not in promoted]
        review["wrong_question_ids"] = [
            question_id for question_id in (review.get("wrong_question_ids") or [])
            if question_id not in promoted]
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    card_path = WORKSPACE / "build" / f"card_{stamp}.json"
    card_path.parent.mkdir(parents=True, exist_ok=True)
    card_path.write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")

    name = (card.get("student") or {}).get("display_name") or "匿名"
    slug = f"{dt.date.today().isoformat()}_{name}_{stamp}"
    out_dir = WORKSPACE / "out" / slug

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        # 只排学生版、不排 PDF：老师打印用学生版，PDF 在第一次下载时按需生成
        from mathbank import teacher_portal

        with teacher_portal.export_slot():
            result = subprocess.run(
                [str(PYTHON), "-m", "src.handout.cli", "build",
                 "--card", str(card_path), "--out", str(out_dir), "--no-pdf"],
                cwd=str(WORKSPACE), capture_output=True, text=True,
                encoding="utf-8", errors="replace", env=env, timeout=timeout,
            )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "生成超时（>15 分钟）"}
    except teacher_portal.ExportBusyError as exc:
        return {"ok": False, "error": str(exc)}
    output = (result.stdout or "") + (result.stderr or "")
    match = re.search(r"lesson_id=(\d+)", output)
    if result.returncode != 0 or not match:
        return {"ok": False, "error": output[-2000:]}

    # 把这次到底排了几个知识点、几道题、有没有被裁/超预算，回传给界面
    summary = {}
    try:
        plan = json.loads((out_dir / "plan.json").read_text(encoding="utf-8"))
        summary = {
            "mode": plan.get("mode") or "standard",
            "custom": plan.get("custom") or {},
            "polish": plan.get("polish") or {},
            "modules": [item.get("concept_name") for item in (plan.get("modules") or [])],
            "paper_items": plan.get("paper_items"),
            "total_minutes": plan.get("total_minutes"),
            "minutes": (plan.get("scale") or {}).get("minutes"),
            "warnings": plan.get("warnings") or [],
            "reused_units": plan.get("reused_units") or [],
        }
        if wrong_review_ids:
            summary["wrong_review"] = len(wrong_review_ids)
        if injected_wrong_ids:
            summary["wrong_review_injected"] = len(injected_wrong_ids)
    except Exception:  # noqa: BLE001
        summary = {}

    return {"ok": True, "lesson_id": int(match.group(1)),
            "out_dir": str(out_dir), "log": output[-1500:], "summary": summary}


# ---------------------------------------------------------------------------
# 备课台改题：勾选后从讲义里删题 / 换成另一道题，并重排 Word
# ---------------------------------------------------------------------------
CHANGED_ITEMS_MAX = 200


def _dedupe_question_ids(values) -> list:
    ids = []
    for value in values or []:
        try:
            question_id = int(value)
        except (TypeError, ValueError):
            continue
        if question_id > 0 and question_id not in ids:
            ids.append(question_id)
    return ids


def _lesson_custom_ids(review: dict, intake: dict) -> list:
    ids = _dedupe_question_ids((review or {}).get("question_ids"))
    if not ids:
        ids = _dedupe_question_ids(((intake or {}).get("custom") or {}).get("question_ids"))
    return ids


def _rebuild_lesson_docs(lesson_id: int, timeout: int = 600) -> dict:
    from mathbank import teacher_portal

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        with teacher_portal.export_slot():
            result = subprocess.run(
                [str(PYTHON), "-m", "src.handout.cli", "rebuild", "--lesson", str(lesson_id),
                 "--no-pdf"],
                cwd=str(WORKSPACE), capture_output=True, text=True,
                encoding="utf-8", errors="replace", env=env, timeout=timeout,
            )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "重新排版超时（>10 分钟）"}
    except teacher_portal.ExportBusyError as exc:
        return {"ok": False, "error": str(exc)}
    output = (result.stdout or "") + (result.stderr or "")
    if result.returncode != 0:
        return {"ok": False, "error": output[-2000:]}
    return {"ok": True, "log": output[-1500:]}


# ---------------------------------------------------------------------------
# 后台重排：删题 / 换题只改库，Word/PDF 交给单线程队列慢慢重排
#
# 一次重排要跑 pandoc + LibreOffice，几十道题的讲义约 25 秒；如果卡在删题的
# 请求里，老师每删一道题都要干等。这里改成：改完库立即返回，重排进后台队列，
# 同讲义反复改只排队一次（去抖 + 合并），导出时再等这一份重排完成，保证下载到
# 的一定是改完之后生成的 Word/PDF。
# ---------------------------------------------------------------------------
REBUILD_DEBOUNCE_SECONDS = 0.8     # 连续点击删题时先攒一下，合并成一次重排
REBUILD_WAIT_TIMEOUT = 600         # 下载时最多等一次完整重排（含 LibreOffice）

_REBUILD_COND = threading.Condition()
_REBUILD_QUEUE: list[dict] = []            # [{"lesson_id": int, "queued_at": float}]
_REBUILD_ACTIVE: dict[int, dict] = {}       # lesson_id -> {"started_at", "gen"}
_REBUILD_PENDING: set[int] = set()          # 重排过程中又被改过的讲义，跑完再排一次
_REBUILD_LAST: dict[int, dict] = {}         # lesson_id -> 最近一次结果
_REBUILD_GEN: dict[int, int] = {}           # lesson_id -> 改题代次，防止旧任务回写状态
_REBUILD_WORKER: threading.Thread | None = None


def _set_lesson_status(lesson_id: int, status: str) -> None:
    """只改 status：渲染中 / 已生成 / 重排失败，供列表页与备课台显示。

    写不进去（库被重排子进程占着等）不能影响后台线程，直接忽略。
    """
    conn = None
    try:
        conn = sqlite3.connect(str(DB_PATH), timeout=5)
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("UPDATE handout_lessons SET status = ? WHERE id = ?",
                     (status, int(lesson_id)))
        conn.commit()
    except sqlite3.Error:
        pass
    finally:
        if conn is not None:
            conn.close()


def _enqueue_locked(lesson_id: int) -> None:
    _REBUILD_QUEUE.append({"lesson_id": int(lesson_id), "queued_at": time.time()})


def _ensure_worker_locked() -> None:
    global _REBUILD_WORKER
    if _REBUILD_WORKER is not None and _REBUILD_WORKER.is_alive():
        return
    _REBUILD_WORKER = threading.Thread(target=_rebuild_worker_loop,
                                       name="handout-rebuild", daemon=True)
    _REBUILD_WORKER.start()


def _run_rebuild_job(lesson_id: int) -> None:
    started = time.time()
    try:
        result = _rebuild_lesson_docs(lesson_id)
        ok = bool(result.get("ok"))
        error = "" if ok else str(result.get("error") or "")[-800:]
    except Exception as exc:  # noqa: BLE001 - 后台线程不能因为一次失败停摆
        ok, error = False, f"{type(exc).__name__}: {exc}"[-800:]
    with _REBUILD_COND:
        entry = _REBUILD_ACTIVE.pop(lesson_id, None) or {}
        generation = int(entry.get("gen") or 0)
        rerun = lesson_id in _REBUILD_PENDING
        _REBUILD_PENDING.discard(lesson_id)
        _REBUILD_LAST[lesson_id] = {
            "status": "done" if ok else "error",
            "error": error,
            "seconds": round(time.time() - started, 1),
            "finished_at": time.time(),
        }
        if rerun:
            _enqueue_locked(lesson_id)
            # 补排的任务还没开始，状态继续显示“重排中”（CLI 收尾会写 rendered）
            _set_lesson_status(lesson_id, "rendering")
        # 只有“最后一版”的任务能回写终态：重排途中又改过题时，由补排的那一次收尾，
        # 避免旧任务把新任务的结果覆盖成 failed / rendered。
        elif generation == _REBUILD_GEN.get(lesson_id, 0):
            _set_lesson_status(lesson_id, "rendered" if ok else "failed")
        _REBUILD_COND.notify_all()


def _rebuild_worker_loop() -> None:
    while True:
        with _REBUILD_COND:
            while not _REBUILD_QUEUE:
                _REBUILD_COND.wait()
            item = _REBUILD_QUEUE[0]
            wait = item["queued_at"] + REBUILD_DEBOUNCE_SECONDS - time.time()
            if wait > 0:
                _REBUILD_COND.wait(wait)
                continue
            _REBUILD_QUEUE.pop(0)
            lesson_id = int(item["lesson_id"])
            _REBUILD_ACTIVE[lesson_id] = {
                "started_at": time.time(),
                "gen": _REBUILD_GEN.get(lesson_id, 0),
            }
            _set_lesson_status(lesson_id, "rendering")
        _run_rebuild_job(lesson_id)


def schedule_lesson_rebuild(lesson_id: int) -> dict:
    """把一份讲义排进后台重排队列；已在排队或正在跑时不重复排队。"""
    lesson_id = int(lesson_id)
    with _REBUILD_COND:
        _ensure_worker_locked()
        _REBUILD_GEN[lesson_id] = _REBUILD_GEN.get(lesson_id, 0) + 1
        if lesson_id in _REBUILD_ACTIVE:
            _REBUILD_PENDING.add(lesson_id)
        elif not any(item["lesson_id"] == lesson_id for item in _REBUILD_QUEUE):
            _enqueue_locked(lesson_id)
        _set_lesson_status(lesson_id, "rendering")
        _REBUILD_COND.notify_all()
        return _render_state_locked(lesson_id)


def _render_state_locked(lesson_id: int) -> dict:
    queued = any(item["lesson_id"] == lesson_id for item in _REBUILD_QUEUE)
    active = lesson_id in _REBUILD_ACTIVE
    return {
        "rendering": bool(active or queued or lesson_id in _REBUILD_PENDING),
        "queued": queued,
        "started_at": (_REBUILD_ACTIVE.get(lesson_id) or {}).get("started_at") or 0,
        "last": dict(_REBUILD_LAST.get(lesson_id) or {}),
    }


def lesson_render_state(lesson_id: int) -> dict | None:
    """讲义重排状态：rendering / status / stale（服务重启导致卡在“重排中”）。"""
    row = _lesson_row(lesson_id)
    if row is None:
        return None
    with _REBUILD_COND:
        state = _render_state_locked(int(lesson_id))
    status = str(row.get("status") or "")
    last = state["last"]
    return {
        "ok": True,
        "lesson_id": int(lesson_id),
        "status": status,
        "rendering": state["rendering"],
        "queued": state["queued"],
        # status 停在 rendering 却没有任何后台任务：上次服务重启/异常中断了重排
        "stale": status == "rendering" and not state["rendering"],
        "error": str(last.get("error") or ""),
        "seconds": last.get("seconds") or 0,
        "started_at": state["started_at"],
        "finished_at": last.get("finished_at") or 0,
    }


def ensure_lesson_render(lesson_id: int) -> dict | None:
    """读取重排状态；发现被中断的“重排中”时自动补排一次。"""
    state = lesson_render_state(lesson_id)
    if state is not None and state.get("stale"):
        schedule_lesson_rebuild(lesson_id)
        state = lesson_render_state(lesson_id)
    return state


def request_lesson_render(lesson_id: int) -> dict | None:
    """手动触发重排（前端“重新生成”按钮 / 下载前兜底）。"""
    if _lesson_row(lesson_id) is None:
        return None
    schedule_lesson_rebuild(lesson_id)
    return lesson_render_state(lesson_id)


def wait_lesson_render(lesson_id: int, timeout: float = REBUILD_WAIT_TIMEOUT) -> bool:
    """等这份讲义当前的重排跑完；没有在跑时立即返回 True。"""
    lesson_id = int(lesson_id)
    deadline = time.time() + max(0.0, float(timeout))
    with _REBUILD_COND:
        while True:
            busy = (lesson_id in _REBUILD_ACTIVE or lesson_id in _REBUILD_PENDING
                    or any(item["lesson_id"] == lesson_id for item in _REBUILD_QUEUE))
            if not busy:
                return True
            remaining = deadline - time.time()
            if remaining <= 0:
                return False
            _REBUILD_COND.wait(remaining)


def _await_lesson_render(lesson_id: int) -> None:
    if ensure_lesson_render(lesson_id) is None:
        raise LookupError("课次不存在")
    if not wait_lesson_render(lesson_id):
        raise TimeoutError("讲义的 Word / PDF 还在重排，请稍后再下载")


# ---------------------------------------------------------------------------
# PDF 按需生成：重排只出学生版 Word，第一次点“学生版 PDF”时才跑 LibreOffice
# ---------------------------------------------------------------------------
PDF_BUILD_TIMEOUT = 300
_PDF_LOCKS: dict[int, threading.Lock] = {}
_PDF_LOCKS_GUARD = threading.Lock()


def _pdf_lock(lesson_id: int) -> threading.Lock:
    with _PDF_LOCKS_GUARD:
        lock = _PDF_LOCKS.get(int(lesson_id))
        if lock is None:
            lock = threading.Lock()
            _PDF_LOCKS[int(lesson_id)] = lock
        return lock


def _pdf_page_count(path: Path) -> int:
    try:
        import pymupdf

        with pymupdf.open(str(path)) as document:
            return int(document.page_count)
    except Exception:  # noqa: BLE001 - 页数只用于展示，读不到就当 0
        return 0


def _pdf_is_fresh(pdf_path: Path, docx_path: Path) -> bool:
    """PDF 比 docx 新才算有效：重排后 docx 更新，旧 PDF 自动作废。"""
    try:
        return pdf_path.is_file() and pdf_path.stat().st_mtime >= docx_path.stat().st_mtime
    except OSError:
        return False


def _generate_lesson_pdf(out_dir: Path, kind: str) -> None:
    from mathbank import teacher_portal

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        with teacher_portal.export_slot():
            result = subprocess.run(
                [str(PYTHON), "-m", "src.handout.cli", "pdf",
                 "--dir", str(out_dir), "--kind", kind],
                cwd=str(WORKSPACE), capture_output=True, text=True,
                encoding="utf-8", errors="replace", env=env, timeout=PDF_BUILD_TIMEOUT,
            )
    except subprocess.TimeoutExpired:
        raise TimeoutError("生成 PDF 超时（>5 分钟）") from None
    except teacher_portal.ExportBusyError as exc:
        raise TimeoutError(str(exc)) from None
    output = (result.stdout or "") + (result.stderr or "")
    if result.returncode != 0:
        raise RuntimeError(output[-1500:] or "生成 PDF 失败")


def _save_lesson_pdf_meta(lesson_id: int, kind: str, pdf_path: Path) -> None:
    if kind != "student":
        return
    pages = _pdf_page_count(pdf_path)
    conn = None
    try:
        conn = sqlite3.connect(str(DB_PATH), timeout=10)
        conn.execute("PRAGMA busy_timeout = 10000")
        conn.execute("UPDATE handout_lessons SET pdf_path = ?, page_count = ? WHERE id = ?",
                     (str(pdf_path), pages, int(lesson_id)))
        conn.commit()
    except sqlite3.Error:
        pass
    finally:
        if conn is not None:
            conn.close()


def ensure_lesson_pdf(lesson_id: int, kind: str = "student") -> dict:
    """按需生成某一版 PDF；同一份 docx 只生成一次，之后直接复用。

    第一次下载约 10 秒（LibreOffice），重排后 docx 变新会自动重生成。
    """
    row = _lesson_row(lesson_id)
    if row is None:
        raise LookupError("课次不存在")
    _await_lesson_render(lesson_id)
    out_dir = _export_out_dir(row)
    docx_path = out_dir / f"{kind}.docx"
    pdf_path = out_dir / f"{kind}.pdf"
    if not docx_path.is_file():
        raise FileNotFoundError(f"这份讲义还没有 {kind}.docx，无法生成 PDF")
    with _pdf_lock(lesson_id):
        if not _pdf_is_fresh(pdf_path, docx_path):
            _generate_lesson_pdf(out_dir, kind)
            if not pdf_path.is_file():
                raise RuntimeError("生成 PDF 失败：产物不存在")
            _save_lesson_pdf_meta(lesson_id, kind, pdf_path)
        return {"ok": True, "kind": kind, "path": str(pdf_path),
                "pages": _pdf_page_count(pdf_path)}


CUSTOM_ADD_INDEX_MAX = CHANGED_ITEMS_MAX


def _safe_int(value, fallback: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


def _question_brief(conn, question_id: int) -> dict | None:
    """加题只需要题型/难度/来源，不重复做配图解码。"""
    row = conn.execute(
        "SELECT id, question_type, difficulty, source FROM questions WHERE id = ?",
        (int(question_id),),
    ).fetchone()
    if row is None:
        return None
    return {
        "id": int(row["id"]),
        "question_type": row["question_type"] or "",
        "difficulty": row["difficulty"] or "",
        "source": clean_source(row["source"] or ""),
    }


def _question_work_lines(brief: dict) -> int:
    question_type = str((brief or {}).get("question_type") or "")
    if question_type == "detailed_answer":
        return 10
    if question_type in {"single_choice", "multi_choice"}:
        return 2
    return 4


def _question_minutes(brief: dict) -> float:
    question_type = str((brief or {}).get("question_type") or "")
    return {
        "single_choice": 2.0,
        "multi_choice": 3.0,
        "fill_in_blank": 3.0,
        "detailed_answer": 8.0,
    }.get(question_type, 4.0)


def _target_position(values: list, target: dict | None) -> int:
    """把前端插入指针解析成列表下标：after_question_id 优先，其次 index。"""
    target = target if isinstance(target, dict) else {}
    after = _safe_int(target.get("after_question_id"))
    if after:
        for index, value in enumerate(values):
            if _safe_int(value) == after:
                return index + 1
        raise ValueError("插入位置已失效，请重新选择插入点")
    if target.get("index") is not None:
        index = _safe_int(target.get("index"), len(values))
        return max(0, min(index, len(values)))
    return len(values)


def _target_item_position(items: list, target: dict | None) -> int:
    """题目项列表（review.items / unit_item rows）的插入下标。"""
    target = target if isinstance(target, dict) else {}
    after = _safe_int(target.get("after_question_id"))
    if after:
        for index, item in enumerate(items):
            if _safe_int((item or {}).get("question_id")) == after:
                return index + 1
        raise ValueError("插入位置已失效，请重新选择插入点")
    if target.get("index") is not None:
        index = _safe_int(target.get("index"), len(items))
        return max(0, min(index, len(items)))
    return len(items)


def _standard_lesson_question_ids(conn, unit_ids: list, review: dict) -> set:
    existing = set()
    for unit_id in unit_ids:
        for item in conn.execute(
            "SELECT question_id FROM handout_unit_items WHERE unit_id = ?", (unit_id,)
        ):
            existing.add(_safe_int(item["question_id"]))
    for item in review.get("items") or []:
        existing.add(_safe_int((item or {}).get("question_id")))
    # 追加在讲义末尾的「补充练习」也是这份讲义的题，重复加题必须拦住
    for item in review.get("extra_items") or []:
        existing.add(_safe_int((item or {}).get("question_id")))
    return {question_id for question_id in existing if question_id > 0}


def _manual_item(brief: dict, why: str) -> dict:
    return {
        "question_id": brief["id"],
        "difficulty": brief["difficulty"],
        "difficulty_name": LEVEL_NAMES.get(brief["difficulty"], ""),
        "type": brief["question_type"],
        "minutes": _question_minutes(brief),
        "why": why,
        "alternatives": [],
        "wrong_mark": False,
    }


def _append_standard_questions(conn, review: dict, unit_ids: list, ids: list,
                               target: dict | None) -> list:
    """把题目插进标准讲义的「前课复习」「补充练习」或某个知识单元的某个环节。"""
    briefs = []
    for question_id in ids:
        brief = _question_brief(conn, question_id)
        if brief is None:
            raise ValueError(f"题目 #{question_id} 不存在或已被删除")
        briefs.append(brief)

    target = target if isinstance(target, dict) else {}
    section = str(target.get("section") or "").strip()
    if not section:
        section = "unit" if unit_ids else "review"

    if section == "review":
        items = list(review.get("items") or [])
        at = _target_item_position(items, target)
        new_items = [_manual_item(brief, "备课台手动加入") for brief in briefs]
        items[at:at] = new_items
        review["items"] = items
        return ids

    # 补充练习：老师先用「按知识点」生成讲义，再用「指定题目」搜题追加到讲义末尾。
    # 它独立成一节，不混进某个知识单元的例题 / 变式，重排时由 compose 排在最后。
    if section == "extra":
        items = list(review.get("extra_items") or [])
        at = _target_item_position(items, target)
        new_items = [_manual_item(brief, "指定题目补充") for brief in briefs]
        items[at:at] = new_items
        review["extra_items"] = items
        review.setdefault("extra_title", "补充练习")
        return ids

    if section != "unit":
        raise ValueError("不支持的插入位置")

    unit_id = _safe_int(target.get("unit_id"))
    if not unit_id and unit_ids:
        unit_id = _safe_int(unit_ids[-1])
    if unit_id not in [_safe_int(value) for value in unit_ids]:
        raise ValueError("插入位置所属的模块不在这份讲义里")

    rows = [
        dict(item) for item in conn.execute(
            "SELECT id, question_id, order_index, step FROM handout_unit_items"
            " WHERE unit_id = ? ORDER BY step, order_index, id",
            (unit_id,),
        )
    ]
    step = str(target.get("step") or "").strip()
    if not step:
        known_steps = []
        for item in rows:
            if str(item["step"]) not in known_steps:
                known_steps.append(str(item["step"]))
        step = known_steps[-1] if known_steps else "variant"
    step_rows = [item for item in rows if str(item["step"]) == step]
    at = _target_item_position(step_rows, target)

    new_row_ids = []
    for offset, brief in enumerate(briefs):
        cursor = conn.execute(
            "INSERT INTO handout_unit_items"
            " (unit_id, step, order_index, question_id, difficulty, source_note, work_lines)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (unit_id, step, 1000000 + offset, brief["id"], brief["difficulty"],
             brief["source"], _question_work_lines(brief)),
        )
        new_row_ids.append(int(cursor.lastrowid))

    ordered_row_ids = [int(item["id"]) for item in step_rows]
    ordered_row_ids[at:at] = new_row_ids
    for position, row_id in enumerate(ordered_row_ids):
        conn.execute(
            "UPDATE handout_unit_items SET order_index = ? WHERE id = ?",
            (position, row_id),
        )
    return ids


def mutate_lesson_items(lesson_id: int, action: str, question_ids=None,
                         question_id=None, new_question_id=None,
                         target=None) -> dict:
    """备课台改题：remove 删题；replace 原位换题；add 在指针位置加题。"""
    action = str(action or "").strip()
    ids = _dedupe_question_ids(question_ids)
    if len(ids) > CHANGED_ITEMS_MAX:
        raise ValueError(f"一次最多改 {CHANGED_ITEMS_MAX} 道题")
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT * FROM handout_lessons WHERE id = ?", (lesson_id,)
        ).fetchone()
        if row is None:
            raise ValueError("这份讲义不存在")
        unit_ids = _json(row["unit_ids_json"], [])
        review = _json(row["review_json"], {})
        intake = _json(row["intake_json"], {})
        custom_mode = str(review.get("mode") or "") == "custom"
        result = {"ok": True, "lesson_id": lesson_id, "action": action}

        # 追加「补充练习」只动讲义末尾的独立小节，不碰任何已发布单元的内容，
        # 所以它不受下面这道权威版本闸门限制；删掉的若全是补充题也同理。
        target = target if isinstance(target, dict) else {}
        append_extra = (action == "add"
                        and str(target.get("section") or "").strip() == "extra")
        extra_ids = {
            _safe_int((item or {}).get("question_id"))
            for item in (review.get("extra_items") or [])
        }
        remove_extras_only = (action == "remove" and bool(ids)
                              and set(ids).issubset(extra_ids))

        # 已发布为权威版本的单元只能通过重新打磨再发布来改，备课台改题/改讲解
        # 直接改库会把权威版本悄悄改掉。
        if not (append_extra or remove_extras_only):
            for unit_id in unit_ids:
                status = conn.execute(
                    "SELECT status FROM handout_units WHERE id = ?", (unit_id,)
                ).fetchone()
                if status is not None and str(status["status"]) == "published":
                    raise ValueError(
                        "这份讲义用的是已发布为权威版本的单元，不能再直接改；"
                        "请重新生成一次知识点打磨，修改后再发布。"
                    )

        if action == "remove":
            if not ids:
                raise ValueError("先勾选要从讲义里移除的题")
            if custom_mode:
                remaining = [qid for qid in _lesson_custom_ids(review, intake) if qid not in ids]
                if not remaining:
                    raise ValueError("讲义至少要留一道题")
                review["question_ids"] = remaining
                result["removed"] = [qid for qid in ids]
            else:
                marks = ",".join("?" for _ in ids)
                for unit_id in unit_ids:
                    conn.execute(
                        "DELETE FROM handout_unit_items WHERE unit_id = ? AND question_id IN ("
                        + marks + ")", (unit_id, *ids),
                    )
                review["items"] = [item for item in (review.get("items") or [])
                                   if int((item or {}).get("question_id") or 0) not in ids]
                review["extra_items"] = [
                    item for item in (review.get("extra_items") or [])
                    if int((item or {}).get("question_id") or 0) not in ids]
                kept_units = []
                for unit_id in unit_ids:
                    total = conn.execute(
                        "SELECT COUNT(*) AS n FROM handout_unit_items WHERE unit_id = ?",
                        (unit_id,),
                    ).fetchone()["n"]
                    if total:
                        kept_units.append(unit_id)
                unit_ids = kept_units
                if not unit_ids and not review.get("items") and not review.get("extra_items"):
                    raise ValueError("讲义至少要留一道题")
                result["removed"] = ids

        elif action == "add":
            if not ids:
                raise ValueError("先选择要加入讲义的题")
            if custom_mode:
                order = _lesson_custom_ids(review, intake)
                existing = set(order)
                duplicate = [question_id for question_id in ids if question_id in existing]
                if duplicate:
                    raise ValueError(
                        "这些题已经在这份讲义里了：" + "、".join(f"#{qid}" for qid in duplicate))
                for question_id in ids:
                    if _question_brief(conn, question_id) is None:
                        raise ValueError(f"题目 #{question_id} 不存在或已被删除")
                at = _target_position(order, target)
                review["question_ids"] = order[:at] + ids + order[at:]
            else:
                existing = _standard_lesson_question_ids(conn, unit_ids, review)
                duplicate = [question_id for question_id in ids if question_id in existing]
                if duplicate:
                    raise ValueError(
                        "这些题已经在这份讲义里了：" + "、".join(f"#{qid}" for qid in duplicate))
                _append_standard_questions(conn, review, unit_ids, ids, target)
            result["added"] = ids

        elif action == "replace":
            try:
                old_id = int(question_id)
                new_id = int(new_question_id)
            except (TypeError, ValueError):
                raise ValueError("换题需要原题号和新题号") from None
            if old_id == new_id:
                raise ValueError("新题和原题是同一道")
            payload = _question_payload(conn, new_id)
            if payload is None:
                raise ValueError("换进来的题不存在或已被删除")
            if custom_mode:
                order = _lesson_custom_ids(review, intake)
                if old_id not in order:
                    raise ValueError("这道题不在这份讲义里")
                if new_id in order:
                    raise ValueError("换进来的题已经在这份讲义里了")
                review["question_ids"] = [new_id if qid == old_id else qid for qid in order]
            else:
                in_lesson = set()
                for unit_id in unit_ids:
                    for item in conn.execute(
                        "SELECT question_id FROM handout_unit_items WHERE unit_id = ?",
                        (unit_id,),
                    ):
                        in_lesson.add(int(item["question_id"]))
                for item in review.get("items") or []:
                    in_lesson.add(int((item or {}).get("question_id") or 0))
                for item in review.get("extra_items") or []:
                    in_lesson.add(int((item or {}).get("question_id") or 0))
                if new_id in in_lesson:
                    raise ValueError("换进来的题已经在这份讲义里了")
                marks = ",".join("?" for _ in unit_ids) or "NULL"
                row_item = conn.execute(
                    "SELECT id, unit_id FROM handout_unit_items WHERE question_id = ?"
                    " AND unit_id IN (" + marks + ") ORDER BY id LIMIT 1",
                    (old_id, *unit_ids),
                ).fetchone()
                if row_item is not None:
                    conn.execute(
                        "UPDATE handout_unit_items SET question_id=?, difficulty=?, source_note=?"
                        " WHERE id = ?",
                        (new_id, payload.get("difficulty") or "",
                         payload.get("source") or "", row_item["id"]),
                    )
                else:
                    replaced = False
                    for item in review.get("items") or []:
                        if int((item or {}).get("question_id") or 0) == old_id:
                            item["question_id"] = new_id
                            replaced = True
                            break
                    if not replaced:
                        for item in review.get("extra_items") or []:
                            if int((item or {}).get("question_id") or 0) == old_id:
                                item["question_id"] = new_id
                                item["difficulty"] = payload.get("difficulty") or ""
                                item["difficulty_name"] = LEVEL_NAMES.get(
                                    payload.get("difficulty") or "", "")
                                item["type"] = payload.get("question_type") or ""
                                replaced = True
                                break
                    if not replaced:
                        raise ValueError("这道题不在这份讲义里")
            result["replaced"] = {"from": old_id, "to": new_id}

        else:
            raise ValueError("不支持的操作")

        conn.execute(
            "UPDATE handout_lessons SET unit_ids_json=?, review_json=?, updated_at=?"
            " WHERE id = ?",
            (json.dumps(unit_ids), json.dumps(review, ensure_ascii=False),
             dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), lesson_id),
        )
        conn.commit()
    finally:
        conn.close()

    # 改库已经提交，Word/PDF 交给后台队列重排，请求立即返回，不再让老师干等
    result["render"] = schedule_lesson_rebuild(lesson_id)
    lesson = lesson_detail(lesson_id)
    if lesson is not None:
        result["lesson"] = lesson
    return result


CONCEPT_TEXT_MAX = 20000


def update_unit_concept(unit_id: int, text: str, lesson_id: int | None = None) -> dict:
    """改单元里固化的概念讲解（知识点打磨的手工修改入口）。

    只允许改本讲自己的草稿单元：已发布的权威版本必须重新打磨后发布，
    否则权威版本会被悄悄改掉。
    """
    text = str(text or "").strip()
    if len(text) > CONCEPT_TEXT_MAX:
        raise ValueError(f"概念讲解最多 {CONCEPT_TEXT_MAX} 个字符")
    conn = _conn()
    try:
        unit = conn.execute(
            "SELECT * FROM handout_units WHERE id = ?", (unit_id,)
        ).fetchone()
        if unit is None:
            raise LookupError("单元不存在")
        if str(unit["status"] or "") == "published":
            raise ValueError("这个单元已经发布为权威版本，不能再直接改讲解；"
                             "请重新生成一次知识点打磨。")
        if lesson_id:
            lesson_row = conn.execute(
                "SELECT unit_ids_json FROM handout_lessons WHERE id = ?", (lesson_id,)
            ).fetchone()
            if lesson_row is None:
                raise LookupError("课次不存在")
            owned = {int(item) for item in _json(lesson_row["unit_ids_json"], [])}
            if int(unit_id) not in owned:
                raise ValueError("这个单元不属于这份讲义")
        try:
            content = json.loads(unit["content_json"] or "{}")
        except (TypeError, ValueError):
            content = {}
        if not isinstance(content, dict):
            content = {}
        content["concept"] = text
        content["concept_source"] = "manual"
        conn.execute(
            "UPDATE handout_units SET content_json=?, updated_at=? WHERE id=?",
            (json.dumps(content, ensure_ascii=False),
             dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), unit_id),
        )
        conn.commit()
    finally:
        conn.close()
    result = {"ok": True, "unit_id": int(unit_id), "concept": text}
    if lesson_id:
        result["render"] = schedule_lesson_rebuild(lesson_id)
        lesson = lesson_detail(lesson_id)
        if lesson is not None:
            result["lesson"] = lesson
    return result


def _set_lesson_export_student(lesson_id: int, name: str, grade: str) -> None:
    """只改导出用的姓名/年级；不写 student_id（讲义仍不归属学生档案）。"""
    conn = sqlite3.connect(str(DB_PATH), timeout=15)
    try:
        conn.execute("PRAGMA busy_timeout = 15000")
        conn.execute(
            "UPDATE handout_lessons SET student_id=NULL, student_name=?, grade=?,"
            " updated_at=? WHERE id=?",
            (str(name or "")[:40], str(grade or "")[:30],
             dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), int(lesson_id)),
        )
        conn.commit()
    finally:
        conn.close()


def assign_lesson_student(lesson_id: int, payload: dict) -> dict:
    """导出前指定学生：只改课次的姓名/年级，用于封面与下载文件名。

    讲义仍然不归属学生档案；错题归属仍由备课台「标错题」显式选择。
    """
    payload = payload or {}
    with _BATCH_LOCK:
        if int(lesson_id) in _BATCH_BUSY_LESSONS:
            raise ValueError("这份讲义正在批量导出，等它跑完再导出")
    name = str(payload.get("name") or payload.get("student_name") or "").strip()[:40]
    grade = str(payload.get("grade") or "").strip()[:30]
    student_id = payload.get("student_id")
    try:
        student_id = int(student_id) if student_id not in (None, "", 0, "0") else None
    except (TypeError, ValueError):
        student_id = None
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT id FROM handout_lessons WHERE id = ?", (lesson_id,)
        ).fetchone()
        if row is None:
            raise LookupError("课次不存在")
        if student_id is not None:
            student = conn.execute(
                "SELECT id, name, grade FROM students WHERE id = ?", (student_id,)
            ).fetchone()
            if student is not None:
                name = str(student["name"] or name).strip()
                grade = str(student["grade"] or grade).strip()
        if not name:
            raise ValueError("先选择或填写学生名字，再导出")
    finally:
        conn.close()
    # 讲义仍不归属学生档案（见 AGENTS.md）：只改导出用的姓名/年级，
    # 不写 student_id，避免这份讲义悄悄出现在学生档案的课次列表里。
    _set_lesson_export_student(lesson_id, name, grade)
    result = {"ok": True, "student": {"student_id": student_id,
                                      "name": name, "grade": grade}}
    # 封面主标题是「学生名 + 数学讲义」，必须在导出前按新名字重排一次。
    result["render"] = schedule_lesson_rebuild(lesson_id)
    lesson = lesson_detail(lesson_id)
    if lesson is not None:
        result["lesson"] = lesson
    return result


# ---------------------------------------------------------------------------
# 导出：学生版 / 教师版 + 一键打包
# ---------------------------------------------------------------------------
_EXPORT_MODULE = None


def _export_module():
    """导出逻辑放在工作区 src/handout/export.py，CLI 与服务端共用一份。"""
    global _EXPORT_MODULE
    if _EXPORT_MODULE is not None:
        return _EXPORT_MODULE
    src = WORKSPACE / "src"
    if not src.is_dir():
        raise FileNotFoundError(f"讲义工作区缺少 src 目录：{src}")
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))
    from handout import export as export_mod

    _EXPORT_MODULE = export_mod
    return export_mod


def _lesson_row(lesson_id: int):
    conn = _conn()
    try:
        row = conn.execute("SELECT * FROM handout_lessons WHERE id = ?", (lesson_id,)).fetchone()
    finally:
        conn.close()
    return dict(row) if row else None


def _export_out_dir(row: dict) -> Path:
    raw = str(row.get("docx_path") or "").strip()
    if not raw:
        raise FileNotFoundError("这份讲义还没有记录产物路径，无法导出")
    out_dir = Path(raw).parent.resolve()
    root = WORKSPACE.resolve()
    if out_dir != root and root not in out_dir.parents:
        raise FileNotFoundError(f"产物目录不在讲义工作区内：{out_dir}")
    if not out_dir.is_dir():
        raise FileNotFoundError(f"产物目录不存在：{out_dir}")
    return out_dir


def lesson_export_manifest(lesson_id: int) -> dict | None:
    row = _lesson_row(lesson_id)
    if row is None:
        return None
    _await_lesson_render(lesson_id)
    export_mod = _export_module()
    meta = export_mod.describe(
        _export_out_dir(row), row.get("student_name") or "", row.get("grade") or "",
        row.get("title") or "", row.get("lesson_date") or "",
    )
    meta["lesson_id"] = lesson_id
    meta["kind_labels"] = dict(export_mod.KIND_LABELS)
    meta["format_labels"] = dict(export_mod.FORMAT_LABELS)
    return meta


def lesson_export_file(lesson_id: int, kind: str = "student", fmt: str = "pdf"):
    """返回 (文件路径, 下载文件名)。kind=student/teacher，fmt=docx/pdf。"""
    export_mod = _export_module()
    if kind not in export_mod.KIND_LABELS:
        raise ValueError("kind 只能是 student 或 teacher")
    if fmt not in export_mod.FORMAT_LABELS:
        raise ValueError("format 只能是 docx 或 pdf")
    row = _lesson_row(lesson_id)
    if row is None:
        raise LookupError("课次不存在")
    _await_lesson_render(lesson_id)
    if fmt == "pdf":
        # PDF 第一次下载时才生成：这里同步等 LibreOffice 跑完再回传文件
        ensure_lesson_pdf(lesson_id, kind)
    out_dir = _export_out_dir(row)
    meta = export_mod.describe(out_dir, row.get("student_name") or "",
                               row.get("grade") or "", row.get("title") or "",
                               row.get("lesson_date") or "")
    raw = meta["files"][kind].get(fmt)
    if not raw:
        label = export_mod.KIND_LABELS[kind] + export_mod.FORMAT_LABELS[fmt]
        raise FileNotFoundError(f"这份讲义没有导出{label}")
    return Path(raw), f"{meta['stem']}（{export_mod.KIND_LABELS[kind]}）.{fmt}"


def lesson_export_package(lesson_id: int):
    """把学生版打包成 zip；学生版 PDF 缺货时先按需生成一次。"""
    row = _lesson_row(lesson_id)
    if row is None:
        raise LookupError("课次不存在")
    _await_lesson_render(lesson_id)
    try:
        ensure_lesson_pdf(lesson_id, "student")
    except (FileNotFoundError, RuntimeError):
        # PDF 生成失败不应该让老师们连 Word 都拿不到：zip 里保留现有文件
        pass
    export_mod = _export_module()
    data, name, meta = export_mod.package(
        _export_out_dir(row), row.get("student_name") or "", row.get("grade") or "",
        row.get("title") or "", row.get("lesson_date") or "",
    )
    meta["lesson_id"] = lesson_id
    return data, name, meta


def create_lesson_from_unit(unit_id: int, student_name: str = "", grade: str = "",
                            lesson_date: str = "") -> dict:
    """把讲义库里的一个单元出成一份课次（可导出、可继续改）。

    讲义库 / 打磨页打开的是「单元」而不是「课次」：单元没有产物目录，导出接口只认
    ``handout_lessons``。从单元预览点导出时，先按这个单元建一份课次，再交给既有的
    后台重排 + 导出流程。学生名字只印在封面与文件名上，不归属学生档案。
    """
    unit_id = int(unit_id or 0)
    conn = _conn()
    try:
        unit = conn.execute("SELECT * FROM handout_units WHERE id = ?", (unit_id,)).fetchone()
        if unit is None:
            raise LookupError("这个单元不存在")
        count = conn.execute(
            "SELECT COUNT(*) FROM handout_unit_items WHERE unit_id = ?", (unit_id,)
        ).fetchone()[0]
        if not count:
            raise ValueError("这个单元还没有题目，无法出成讲义")
        title = str(unit["title"] or "讲义")
        name = str(student_name or "").strip()[:60] or "匿名"
        grade = str(grade or "").strip()[:30]
        day = str(lesson_date or "").strip()[:10] or dt.date.today().isoformat()
        now = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cursor = conn.execute(
            "INSERT INTO handout_lessons (student_id, student_name, grade, title, lesson_date,"
            " unit_ids_json, review_json, intake_json, overrides_json, status, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (None, name, grade, title, day,
             json.dumps([unit_id]),
             json.dumps({"mode": "standard", "items": []}, ensure_ascii=False),
             json.dumps({"mode": "standard", "from_unit": unit_id}, ensure_ascii=False),
             "{}", "draft", now, now),
        )
        lesson_id = int(cursor.lastrowid)
        conn.commit()
    finally:
        conn.close()
    schedule_lesson_rebuild(lesson_id)
    return {"ok": True, "lesson_id": lesson_id, "title": title,
            "prep_url": f"/handout-prep?lesson={lesson_id}"}


# ---------------------------------------------------------------------------
# 批量导出学生版：一份讲义发给多位学生（几个学生共用同一份讲义）
#
# 每位学生的封面标题、页眉和末页答题码都不一样，所以只能按学生各重排一次
# docx（一次约 25 秒）。多个学生不能卡在一个 HTTP 请求里，这里放后台线程：
#   POST …/lessons/{id}/batch-export              起任务，立刻返回 job_id
#   GET  …/lessons/{id}/batch-export/{job_id}     轮询 done / total / current
#   GET  …/lessons/{id}/batch-export/{job_id}/download   完成后整包下载 ZIP
# 任务结束（成功或失败）都把课次姓名/年级恢复原值，并后台重排一次，讲义本身
# 不会被这批导出改掉；下载用的文件在任务里已经抓成字节，恢复重排不影响 ZIP。
# ---------------------------------------------------------------------------
BATCH_EXPORT_MAX_STUDENTS = 20
BATCH_EXPORT_TTL_SECONDS = 6 * 3600

_BATCH_LOCK = threading.Lock()
_BATCH_JOBS: dict[str, dict] = {}
_BATCH_BUSY_LESSONS: set[int] = set()


def _purge_batch_jobs_locked(now: float | None = None) -> None:
    now = time.time() if now is None else now
    for job_id in [
        key for key, job in _BATCH_JOBS.items()
        if job.get("finished_at")
        and now - float(job["finished_at"]) > BATCH_EXPORT_TTL_SECONDS
    ]:
        _BATCH_JOBS.pop(job_id, None)


def _update_batch_job(job_id: str, **fields) -> None:
    with _BATCH_LOCK:
        job = _BATCH_JOBS.get(job_id)
        if job is not None:
            job.update(fields)


def resolve_export_students(payload: dict) -> list[dict]:
    """把前端多选整理成去重的学生清单：档案 id 优先，其余按手填姓名。

    入参兼容 ``students=[{student_id/name/grade}]``、``student_ids=[…]`` 与旧的
    ``student_id`` / ``name`` / ``grade`` 单学生写法；同名只保留第一个。
    """
    payload = payload if isinstance(payload, dict) else {}
    items: list[dict] = []
    raw_students = payload.get("students")
    if isinstance(raw_students, list):
        items.extend(item for item in raw_students if isinstance(item, dict))
    raw_ids = payload.get("student_ids")
    if isinstance(raw_ids, list):
        items.extend({"student_id": value} for value in raw_ids)
    legacy_id = payload.get("student_id")
    if legacy_id not in (None, "", 0, "0"):
        items.append({"student_id": legacy_id})

    result: list[dict] = []
    seen_ids: set[int] = set()
    seen_names: set[str] = set()
    conn = _conn()
    try:
        for item in items:
            raw_id = item.get("student_id")
            try:
                student_id = int(raw_id) if raw_id not in (None, "", 0, "0") else None
            except (TypeError, ValueError):
                student_id = None
            name = str(item.get("name") or item.get("student_name") or "").strip()[:40]
            grade = str(item.get("grade") or "").strip()[:30]
            if student_id is not None:
                row = conn.execute(
                    "SELECT id, name, grade FROM students WHERE id = ?", (student_id,)
                ).fetchone()
                if row is None:
                    continue
                name = str(row["name"] or name).strip()[:40]
                grade = str(row["grade"] or grade).strip()[:30]
                if not name or student_id in seen_ids or name in seen_names:
                    continue
                seen_ids.add(student_id)
                seen_names.add(name)
                result.append({"student_id": student_id, "name": name, "grade": grade})
            else:
                if not name or name in seen_names:
                    continue
                seen_names.add(name)
                result.append({"student_id": None, "name": name, "grade": grade})
    finally:
        conn.close()
    return result


def _batch_job_snapshot(job: dict) -> dict:
    return {
        "ok": True,
        "job_id": str(job.get("job_id") or ""),
        "lesson_id": int(job.get("lesson_id") or 0),
        "fmt": str(job.get("fmt") or ""),
        "status": str(job.get("status") or ""),
        "done": int(job.get("done") or 0),
        "total": int(job.get("total") or 0),
        "current": str(job.get("current") or ""),
        "stage": str(job.get("stage") or ""),
        "error": str(job.get("error") or ""),
        "zip_name": str(job.get("zip_name") or ""),
        "file_count": len(job.get("files") or []),
    }


def start_batch_lesson_export(lesson_id: int, payload: dict) -> dict:
    """给一份讲义批量导出多位学生的学生版。

    PDF / Word 模式完成后逐份下载（前端按 ``…/files`` 列出的清单一个个下），
    不再打包成压缩包；只有 fmt=zip（一键打包）才生成一个 ZIP。
    """
    row = _lesson_row(lesson_id)
    if row is None:
        raise LookupError("课次不存在")
    payload = payload if isinstance(payload, dict) else {}
    fmt = str(payload.get("fmt") or "pdf").strip().lower()
    if fmt not in {"pdf", "docx", "zip"}:
        raise ValueError("fmt 只能是 pdf、docx 或 zip")
    students = resolve_export_students(payload)
    if not students:
        raise ValueError("先勾选学生，或填写一个名字")
    if len(students) > BATCH_EXPORT_MAX_STUDENTS:
        raise ValueError(f"一次最多导出 {BATCH_EXPORT_MAX_STUDENTS} 位学生")
    lesson_id = int(lesson_id)
    with _BATCH_LOCK:
        _purge_batch_jobs_locked()
        if lesson_id in _BATCH_BUSY_LESSONS:
            raise ValueError("这份讲义正在批量导出，等它跑完再点一次")
        job_id = uuid.uuid4().hex[:12]
        _BATCH_JOBS[job_id] = {
            "job_id": job_id, "lesson_id": lesson_id, "fmt": fmt,
            "title": str(row.get("title") or "数学讲义"),
            "students": students, "total": len(students), "done": 0,
            "current": "", "stage": "render", "status": "running", "error": "",
            "files": [], "zip": b"", "zip_name": "",
            "created_at": time.time(), "finished_at": 0.0,
        }
        _BATCH_BUSY_LESSONS.add(lesson_id)
    threading.Thread(target=_batch_export_worker, args=(job_id,),
                     name="handout-batch-export", daemon=True).start()
    return {"ok": True, "job_id": job_id, "total": len(students), "fmt": fmt,
            "students": [{"name": item["name"], "grade": item["grade"]}
                         for item in students]}


def batch_export_status(job_id: str) -> dict:
    with _BATCH_LOCK:
        job = _BATCH_JOBS.get(str(job_id))
        if job is None:
            raise LookupError("导出任务不存在或已过期")
        return _batch_job_snapshot(job)


def batch_export_files(job_id: str) -> dict:
    """逐份下载用的清单：前端按 index 一个一个取文件。"""
    with _BATCH_LOCK:
        job = _BATCH_JOBS.get(str(job_id))
        if job is None:
            raise LookupError("导出任务不存在或已过期")
        if job.get("status") != "done":
            raise ValueError("还没有生成完，稍等一下")
        files = list(job.get("files") or [])
    return {
        "ok": True,
        "job_id": str(job_id),
        "count": len(files),
        "files": [
            {"index": index,
             "name": str(item.get("name") or ""),
             "fmt": str(item.get("fmt") or ""),
             "size": len(item.get("bytes") or b"")}
            for index, item in enumerate(files)
        ],
    }


def batch_export_single_file(job_id: str, index: int) -> tuple[bytes, str, str]:
    with _BATCH_LOCK:
        job = _BATCH_JOBS.get(str(job_id))
        if job is None:
            raise LookupError("导出任务不存在或已过期")
        if job.get("status") != "done":
            raise ValueError("还没有生成完，稍等一下")
        files = job.get("files") or []
        try:
            item = files[int(index)]
        except (IndexError, TypeError, ValueError):
            raise LookupError("这份学生版文件不存在") from None
        return (bytes(item.get("bytes") or b""), str(item.get("name") or ""),
                str(item.get("fmt") or ""))


def batch_export_file(job_id: str) -> tuple[bytes, str]:
    """ZIP 下载（一键打包模式）；PDF/Word 模式按需现打，保留旧入口兼容。"""
    with _BATCH_LOCK:
        job = _BATCH_JOBS.get(str(job_id))
        if job is None:
            raise LookupError("导出任务不存在或已过期")
        if job.get("status") != "done":
            raise ValueError("打包还没生成完，稍等一下再下载")
        if job.get("zip"):
            return bytes(job["zip"]), str(job.get("zip_name") or "学生版.zip")
        files = list(job.get("files") or [])
        title = str(job.get("title") or "数学讲义")
        count = int(job.get("total") or len(files))
    if not files:
        raise ValueError("没有可下载的文件")
    zip_bytes, zip_name = _batch_archive(
        [(item["name"], item["bytes"]) for item in files], title, count)
    with _BATCH_LOCK:
        saved = _BATCH_JOBS.get(str(job_id))
        if saved is not None:
            saved["zip"] = zip_bytes
            saved["zip_name"] = zip_name
    return zip_bytes, zip_name


def _unique_arcname(name: str, used: set[str]) -> str:
    """同名学生在同一个 ZIP 里不能互相覆盖。"""
    if name not in used:
        used.add(name)
        return name
    stem, dot, ext = name.rpartition(".")
    for index in range(2, 100):
        candidate = f"{stem}（{index}）.{ext}" if dot else f"{name}（{index}）"
        if candidate not in used:
            used.add(candidate)
            return candidate
    return name


def _batch_archive(files: list[tuple[str, bytes]], title: str, count: int) -> tuple[bytes, str]:
    import zipfile

    export_mod = _export_module()
    zip_name = (export_mod.safe_name(f"{title}（学生版 {count} 份）.zip", 100)
                or f"学生版-{count}份.zip")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
        for arcname, data in files:
            archive.writestr(arcname, data)
        note = [str(title or "数学讲义"), f"共 {count} 位学生，每位学生一份学生版。", ""]
        note.extend("· " + arcname for arcname, _data in files)
        archive.writestr("使用说明.txt", "\n".join(note) + "\n")
    return buffer.getvalue(), zip_name


def _batch_export_worker(job_id: str) -> None:
    with _BATCH_LOCK:
        job = _BATCH_JOBS.get(job_id)
    if job is None:
        return
    lesson_id = int(job["lesson_id"])
    fmt = str(job["fmt"])
    original = _lesson_row(lesson_id) or {}
    original_name = str(original.get("student_name") or "")
    original_grade = str(original.get("grade") or "")
    try:
        if not wait_lesson_render(lesson_id, timeout=REBUILD_WAIT_TIMEOUT):
            raise TimeoutError("这份讲义还在重排，请稍后再试")
        export_mod = _export_module()
        files: list[dict] = []
        used: set[str] = set()
        for index, target in enumerate(job["students"]):
            _update_batch_job(job_id, done=index, current=target["name"], stage="render")
            _set_lesson_export_student(lesson_id, target["name"], target["grade"])
            schedule_lesson_rebuild(lesson_id)
            if not wait_lesson_render(lesson_id, timeout=REBUILD_WAIT_TIMEOUT):
                raise TimeoutError(f"重排「{target['name']}」超时")
            state = lesson_render_state(lesson_id) or {}
            if state.get("status") == "failed" or state.get("error"):
                raise RuntimeError(
                    f"重排「{target['name']}」失败："
                    f"{str(state.get('error') or '未知原因')[-500:]}"
                )
            fresh = _lesson_row(lesson_id) or {}
            out_dir = _export_out_dir(fresh)
            stem = export_mod.lesson_stem(
                target["name"], target["grade"], str(fresh.get("title") or "")
            )
            formats = (["pdf"] if fmt == "pdf"
                       else ["docx"] if fmt == "docx" else ["pdf", "docx"])
            if "pdf" in formats:
                _update_batch_job(job_id, stage="pdf")
                ensure_lesson_pdf(lesson_id, "student")
            for ext in formats:
                path = out_dir / f"student.{ext}"
                if not path.is_file():
                    raise FileNotFoundError(f"「{target['name']}」没有生成学生版 {ext}")
                arcname = _unique_arcname(f"{stem}（学生版）.{ext}", used)
                files.append({"name": arcname, "fmt": ext, "bytes": path.read_bytes()})
            _update_batch_job(job_id, done=index + 1)
        fields = {"status": "done", "stage": "done", "current": "",
                  "files": files, "finished_at": time.time()}
        if fmt == "zip":
            # 只有「一键打包 ZIP」才真的生成压缩包；PDF / Word 逐份下载。
            zip_bytes, zip_name = _batch_archive(
                [(item["name"], item["bytes"]) for item in files],
                str(original.get("title") or "数学讲义"), len(job["students"]))
            fields["zip"] = zip_bytes
            fields["zip_name"] = zip_name
        _update_batch_job(job_id, **fields)
    except Exception as exc:  # noqa: BLE001 - 后台线程：失败写进任务状态给前端看
        _update_batch_job(job_id, status="failed", current="",
                          error=f"{type(exc).__name__}: {exc}"[:800],
                          finished_at=time.time())
    finally:
        try:
            _set_lesson_export_student(lesson_id, original_name, original_grade)
            schedule_lesson_rebuild(lesson_id)
        except Exception:  # noqa: BLE001 - 恢复失败也不能把任务永远挂在“运行中”
            pass
        with _BATCH_LOCK:
            _BATCH_BUSY_LESSONS.discard(lesson_id)


MULTIFIG_THRESHOLD = 3


def _multifig_rows(conn) -> list:
    """题干内嵌图与 image_paths 取较大值，明显多于题干提到图数的题。"""
    rows = []
    for row in conn.execute(
        "SELECT id, content, image_paths, answer_markdown, source, difficulty, question_type"
        " FROM questions"
    ).fetchall():
        content = row["content"] or ""
        inline = INLINE_IMAGE_RE.findall(content)
        try:
            paths = json.loads(row["image_paths"] or "[]")
        except (TypeError, ValueError):
            paths = []
        slots = figure_slots(content)
        total = max(len(inline), len(paths))
        if total >= MULTIFIG_THRESHOLD and total > slots + 1:
            rows.append({
                "id": int(row["id"]),
                "inline": len(inline),
                "paths": len(paths),
                "slots": slots,
                "source": clean_source(row["source"] or ""),
                "difficulty": row["difficulty"] or "",
                "question_type": row["question_type"] or "",
                "content": content,
                "images": [item for item in dict.fromkeys(list(inline) + list(paths)) if item],
            })
    rows.sort(key=lambda item: (-max(item["inline"], item["paths"]), item["id"]))
    return rows


def list_multifig_questions(offset: int = 0, limit: int = 24) -> dict:
    conn = _conn()
    try:
        rows = _multifig_rows(conn)
    finally:
        conn.close()
    total = len(rows)
    page = rows[max(0, offset): max(0, offset) + max(1, min(limit, 60))]
    for item in page:
        item["content"] = prepare_content(item["content"])
    return {"total": total, "offset": offset, "limit": limit,
            "threshold": MULTIFIG_THRESHOLD, "items": page}


def list_students() -> list:
    """所有学生档案；带上备课台错题数，供「标错题」选择学生时显示。"""

    from mathbank.student_visibility import is_student_hidden

    conn = _conn()
    try:
        try:
            rows = _rows(conn.execute(
                "SELECT s.id, s.name, s.grade, s.class_name, s.practice_level, s.extra_json,"
                " COUNT(w.id) AS wrong_count"
                " FROM students s"
                " LEFT JOIN handout_wrong_questions w ON w.student_id = s.id"
                " GROUP BY s.id ORDER BY s.id"
            ))
        except sqlite3.Error:
            # 讲义错题表还没建好时，至少保证学生选择器可用。
            rows = [
                {**row, "wrong_count": 0}
                for row in _rows(conn.execute(
                    "SELECT id, name, grade, class_name, practice_level, extra_json"
                    " FROM students ORDER BY id"
                ))
            ]
        items = [row for row in rows if not is_student_hidden(row)]
        for row in items:
            row.pop("extra_json", None)
        return items
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 自定义大纲管理
# ---------------------------------------------------------------------------
def custom_outline_payload() -> dict:
    """返回整棵自定义大纲树（供四个讲义页面和管理弹窗共用）。"""
    from mathbank import custom_outline

    conn = _conn()
    try:
        tree = custom_outline.build_tree(conn)
        overlays = custom_outline.build_overlay_tree(conn)
        flat = custom_outline.flat_tree(conn)
        stats = custom_outline.stats(conn)
        stats["fingerprint"] = custom_outline.fingerprint(conn)
    finally:
        conn.close()
    return {
        "scope": OUTLINE_SCOPE_CUSTOM,
        "outline": tree,
        "overlays": overlays,
        "flat": flat,
        "outline_stats": stats,
        "levels": [{"key": level, "name": LEVEL_NAMES[level]} for level in LEVELS],
    }


def create_custom_outline_node(payload: dict) -> dict:
    from mathbank import custom_outline

    payload = payload if isinstance(payload, dict) else {}
    conn = _conn()
    try:
        node = custom_outline.create_node(
            conn,
            title=payload.get("title"),
            parent_id=payload.get("parent_id") or "",
            links=payload.get("links"),
            sort_order=payload.get("sort_order"),
        )
    finally:
        conn.close()
    return {"ok": True, "node": node, **custom_outline_payload()}


def update_custom_outline_node(node_id: str, payload: dict) -> dict:
    from mathbank import custom_outline

    payload = payload if isinstance(payload, dict) else {}
    conn = _conn()
    try:
        node = custom_outline.update_node(
            conn,
            node_id,
            title=payload.get("title") if "title" in payload else None,
            parent_id=payload.get("parent_id") if "parent_id" in payload else None,
            links=payload.get("links") if "links" in payload else None,
            sort_order=payload.get("sort_order") if "sort_order" in payload else None,
        )
    finally:
        conn.close()
    return {"ok": True, "node": node, **custom_outline_payload()}


def delete_custom_outline_node(node_id: str) -> dict:
    from mathbank import custom_outline

    conn = _conn()
    try:
        result = custom_outline.delete_node(conn, node_id)
    finally:
        conn.close()
    return {"ok": True, **result, **custom_outline_payload()}


def _source_tree_legacy(nodes) -> list[dict]:
    result = []
    for node in nodes or []:
        result.append({
            "id": str(node.get("id") or ""),
            "title": str(node.get("title") or node.get("name") or ""),
            "selectable": True,
            "count": int(node.get("question_count") or 0),
            "children": _source_tree_legacy(node.get("children") or []),
        })
    return result


def _source_tree_k12(outline, counts: dict | None = None) -> list[dict]:
    counts = counts or {}
    result = []
    for grade in outline or []:
        chapters = []
        for chapter in grade.get("chapters") or []:
            concepts = [
                {
                    "id": str(item.get("concept_id") or ""),
                    "title": str(item.get("name") or ""),
                    "selectable": True,
                    "count": int(counts.get(str(item.get("concept_id") or ""), 0)),
                    "children": [],
                }
                for item in (chapter.get("concepts") or [])
            ]
            chapters.append({
                "id": str(chapter.get("id") or ""),
                "title": str(chapter.get("title") or ""),
                "selectable": False,
                "count": None,
                "children": concepts,
            })
        result.append({
            "id": str(grade.get("id") or ""),
            "title": str(grade.get("title") or ""),
            "selectable": False,
            "count": None,
            "children": chapters,
        })
    return result


def _k12_concept_question_counts(conn) -> dict:
    try:
        rows = conn.execute(
            "SELECT node_id, COUNT(DISTINCT question_id) AS total"
            " FROM question_k12_labels"
            " WHERE status = 'confirmed'"
            " AND label_role = 'primary_concept'"
            " GROUP BY node_id"
        ).fetchall()
    except sqlite3.OperationalError:
        return {}
    return {str(row[0]): int(row[1] or 0) for row in rows}


def custom_outline_source_tree(scope: str = "") -> dict:
    """给自定义大纲弹窗的关联知识点选择器返回一级一级的目录树。

    旧大纲（学科网）返回体系 → 章 → 节 → 末级知识点的完整树，K12 返回
    年级 → 章 → Concept。前端默认展示这棵树，搜索框只作为快捷筛选，
    不再逼老师先搜关键词。
    """
    scope = normalize_outline_scope(scope)
    conn = _conn()
    try:
        if scope == OUTLINE_SCOPE_LEGACY:
            tree, _stats, _supply, _index = _legacy_outline_tree(conn)
            return {"scope": OUTLINE_SCOPE_LEGACY, "tree": _source_tree_legacy(tree)}
        if scope == OUTLINE_SCOPE_CUSTOM:
            return {"scope": OUTLINE_SCOPE_CUSTOM, "tree": []}
        outline, _stats = shanghai_outline(conn)
        return {
            "scope": OUTLINE_SCOPE_K12,
            "tree": _source_tree_k12(outline, _k12_concept_question_counts(conn)),
        }
    finally:
        conn.close()


def search_custom_outline_sources(q: str = "", scope: str = "", limit: int = 40) -> dict:
    from mathbank import custom_outline

    conn = _conn()
    try:
        items = custom_outline.search_sources(conn, q=q, scope=scope, limit=limit)
        for item in items:
            item["question_count"] = custom_outline.source_question_count(
                conn, item["scope"], item["node_id"]
            )
    finally:
        conn.close()
    return {"items": items, "count": len(items)}
