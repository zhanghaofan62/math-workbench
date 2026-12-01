# -*- coding: utf-8 -*-
"""自定义大纲：老师手工搭建、可关联 K12 / 学科网知识点的第三套大纲。

三套大纲的关系：

* ``k12``    上海 K12 结构（题目标签在 ``question_k12_labels``）
* ``outline`` 学科网旧大纲（题目标签在 ``question_knowledge_points``）
* ``custom`` 本模块，节点由老师手动新增；每个节点可以关联一个或多个
  K12 / 学科网节点，选中自定义节点时按这些关联节点（学科网节点自动展开
  全部下级）去筛题。

数据只落在两张新表里，不改写既有题目、标签或讲义单元：

``custom_outline_nodes``
    自定义节点树（id / parent_id / title / sort_order）。
``custom_outline_links``
    自定义节点 → 现有知识点（source_scope + source_node_id）。

本模块同时被题库侧（``mathbank.handout_api``、``main.py``）和讲义引擎
（``handout/src/handout/db.py``）使用，因此只用标准库 + sqlite3，不依赖
SQLAlchemy 或 FastAPI。
"""

from __future__ import annotations

import hashlib
import sqlite3
import uuid
from typing import Any, Iterable

SCOPE_CUSTOM = "custom"
SCOPE_K12 = "k12"
SCOPE_LEGACY = "outline"

CUSTOM_ID_PREFIX = "cu-"
# 星图里「年级 / 章」不是 k12_nodes 的行，而是由上海目录映射出来的聚合节点。
# 允许自建节点挂在它们下面，解析时再展开成该章 / 该年级的全部 K12 知识点。
TREE_BASE_PREFIXES = ("chapter::", "grade::")
MAX_TITLE_LENGTH = 60
MAX_NODES = 2000
MAX_LINKS_PER_NODE = 50

_LEGACY_ALIASES = {"outline", "legacy", "old", "xkw", "xueke", "学科网", "旧大纲", "学科网大纲", "学科网旧大纲"}
_CUSTOM_ALIASES = {"custom", "customized", "自定义", "自定义大纲", "我的大纲"}


def is_custom_id(value) -> bool:
    return str(value or "").strip().startswith(CUSTOM_ID_PREFIX)


def is_legacy_id(value) -> bool:
    return str(value or "").strip().startswith("kp-")


def is_tree_base_id(value) -> bool:
    """星图聚合节点（``chapter::年级::章名`` / ``grade::年级``）。"""

    return str(value or "").strip().startswith(TREE_BASE_PREFIXES)


def normalize_scope(value) -> str:
    """把前端/卡片里的 scope 归一成 k12 / outline / custom。"""
    text = str(value or "").strip()
    lowered = text.lower()
    if lowered in _CUSTOM_ALIASES or text in _CUSTOM_ALIASES:
        return SCOPE_CUSTOM
    if lowered in _LEGACY_ALIASES or text in _LEGACY_ALIASES:
        return SCOPE_LEGACY
    return SCOPE_K12


def scope_for_id(value) -> str:
    return SCOPE_CUSTOM if is_custom_id(value) else (
        SCOPE_LEGACY if is_legacy_id(value) else SCOPE_K12
    )


def _row_dict(row) -> dict:
    if isinstance(row, sqlite3.Row):
        return dict(row)
    if isinstance(row, dict):
        return dict(row)
    return {}


def _rows(cursor) -> list[dict]:
    return [_row_dict(row) for row in cursor.fetchall()]


def _new_id() -> str:
    return CUSTOM_ID_PREFIX + uuid.uuid4().hex[:12]


def _clean_title(value) -> str:
    text = " ".join(str(value or "").split()).strip()
    if not text:
        raise ValueError("节点名称不能为空")
    if len(text) > MAX_TITLE_LENGTH:
        raise ValueError(f"节点名称最多 {MAX_TITLE_LENGTH} 个字符")
    return text


def tables_ready(conn: sqlite3.Connection) -> bool:
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
            " AND name IN ('custom_outline_nodes', 'custom_outline_links')"
        ).fetchall()
    except sqlite3.OperationalError:
        return False
    return len(rows) >= 2


# ---------------------------------------------------------------------------
# 读
# ---------------------------------------------------------------------------
def load_nodes(conn: sqlite3.Connection) -> list[dict]:
    if not tables_ready(conn):
        return []
    rows = _rows(conn.execute(
        "SELECT id, parent_id, title, sort_order, created_at, updated_at"
        " FROM custom_outline_nodes ORDER BY sort_order, title, id"
    ))
    return rows


def load_links(conn: sqlite3.Connection) -> dict[str, list[dict]]:
    if not tables_ready(conn):
        return {}
    rows = _rows(conn.execute(
        "SELECT node_id, source_scope, source_node_id, sort_order"
        " FROM custom_outline_links ORDER BY sort_order, id"
    ))
    result: dict[str, list[dict]] = {}
    for row in rows:
        result.setdefault(str(row["node_id"]), []).append({
            "scope": str(row["source_scope"]),
            "node_id": str(row["source_node_id"]),
        })
    return result


def _legacy_nodes() -> dict[str, dict]:
    try:
        from mathbank.knowledge_outline import node_index

        return node_index()
    except Exception:  # noqa: BLE001 - 大纲文件缺失时自定义树仍可读
        return {}


def _k12_nodes(conn: sqlite3.Connection, node_ids: Iterable[str]) -> dict[str, dict]:
    ids = [str(item) for item in node_ids if str(item)]
    if not ids:
        return {}
    result: dict[str, dict] = {}
    for start in range(0, len(ids), 400):
        chunk = ids[start:start + 400]
        placeholders = ",".join("?" for _ in chunk)
        try:
            rows = _rows(conn.execute(
                f"SELECT id, name, grade, node_type FROM k12_nodes WHERE id IN ({placeholders})",
                tuple(chunk),
            ))
        except sqlite3.OperationalError:
            return {}
        for row in rows:
            result[str(row["id"])] = row
    return result


def source_metadata(conn: sqlite3.Connection, links: list[dict]) -> list[dict]:
    """补全关联知识点的名称/路径/年级，供前端展示。"""
    k12_ids = [str(item["node_id"]) for item in links if item.get("scope") == SCOPE_K12]
    k12 = _k12_nodes(conn, k12_ids)
    legacy = _legacy_nodes()
    result = []
    for item in links:
        scope = str(item.get("scope") or "")
        node_id = str(item.get("node_id") or "")
        if scope == SCOPE_K12:
            row = k12.get(node_id) or {}
            result.append({
                "scope": SCOPE_K12,
                "node_id": node_id,
                "name": str(row.get("name") or node_id),
                "path_text": str(row.get("name") or node_id),
                "grade": str(row.get("grade") or ""),
                "node_type": str(row.get("node_type") or ""),
            })
        else:
            row = legacy.get(node_id) or {}
            result.append({
                "scope": SCOPE_LEGACY,
                "node_id": node_id,
                "name": str(row.get("title") or node_id),
                "path_text": str(row.get("path_text") or node_id),
                "grade": str(row.get("system") or ""),
                "node_type": "知识点",
            })
    return result


def _supply(conn: sqlite3.Connection, custom_id: str) -> dict:
    """返回该自定义节点（含下级与关联节点）的五档供给。"""
    resolved = resolve_sources(conn, [custom_id])
    return _supply_for_sources(conn, resolved)


def _supply_for_sources(conn: sqlite3.Connection, resolved: dict) -> dict:
    levels = ["level_1", "level_2", "level_3", "level_4", "level_5"]
    empty = {level: {"total": 0, "non_choice": 0} for level in levels}
    k12_ids = list(resolved.get("k12_ids") or [])
    legacy_ids = list(resolved.get("legacy_ids") or [])
    buckets: dict[str, set[int]] = {level: set() for level in levels}
    non_choice: dict[str, set[int]] = {level: set() for level in levels}
    if k12_ids:
        placeholders = ",".join("?" for _ in k12_ids)
        try:
            rows = _rows(conn.execute(
                f"SELECT q.id, q.difficulty, q.question_type FROM questions q"
                f" JOIN question_k12_labels l ON l.question_id = q.id"
                f" WHERE l.status='confirmed'"
                f" AND l.label_role = 'primary_concept'"
                f" AND l.node_id IN ({placeholders})",
                tuple(k12_ids),
            ))
        except sqlite3.OperationalError:
            rows = []
        for row in rows:
            difficulty = str(row.get("difficulty") or "")
            if difficulty not in buckets:
                continue
            buckets[difficulty].add(int(row["id"]))
            if str(row.get("question_type") or "") != "single_choice":
                non_choice[difficulty].add(int(row["id"]))
    if legacy_ids:
        placeholders = ",".join("?" for _ in legacy_ids)
        try:
            rows = _rows(conn.execute(
                f"SELECT q.id, q.difficulty, q.question_type FROM questions q"
                f" JOIN question_knowledge_points k ON k.question_id = q.id"
                f" WHERE k.point_id IN ({placeholders}) AND k.is_primary = 1",
                tuple(legacy_ids),
            ))
        except sqlite3.OperationalError:
            rows = []
        for row in rows:
            difficulty = str(row.get("difficulty") or "")
            if difficulty not in buckets:
                continue
            buckets[difficulty].add(int(row["id"]))
            if str(row.get("question_type") or "") != "single_choice":
                non_choice[difficulty].add(int(row["id"]))
    if not k12_ids and not legacy_ids:
        return empty
    return {
        level: {"total": len(buckets[level]), "non_choice": len(non_choice[level])}
        for level in levels
    }


def resolve_sources(conn: sqlite3.Connection, custom_ids: Iterable[str]) -> dict:
    """把自定义节点（含全部下级）展开成 K12 / 学科网节点 ID。"""
    nodes = load_nodes(conn)
    links = load_links(conn)
    return resolve_from_rows(
        nodes, links, custom_ids,
        expand_base=lambda base_id: tree_base_k12_ids(conn, base_id),
    )


def tree_base_k12_ids(conn: sqlite3.Connection, base_id: str) -> list[str]:
    """把星图的年级 / 章节点展开成它下面全部 K12 知识点 id（带图谱版本）。"""

    base_id = str(base_id or "").strip()
    if not base_id.startswith(TREE_BASE_PREFIXES):
        return []
    grade = ""
    chapter_title = ""
    if base_id.startswith("chapter::"):
        parts = base_id.split("::")
        if len(parts) < 3:
            return []
        grade, chapter_title = parts[1].strip(), "::".join(parts[2:]).strip()
    else:
        grade = base_id.split("::", 1)[1].strip()
    if not grade:
        return []
    try:
        from mathbank.k12_shanghai_mapping import load_shanghai_chapter_mapping

        mapping = load_shanghai_chapter_mapping()
    except Exception:  # noqa: BLE001 - 映射缺失时退化为按年级展开
        mapping = {}
    source_ids = [
        stable_id for stable_id, value in mapping.items()
        if str(value.get("grade") or "") == grade
        and (not chapter_title or str(value.get("chapter_title") or "") == chapter_title)
    ]
    try:
        if source_ids:
            placeholders = ",".join("?" for _ in source_ids)
            rows = _rows(conn.execute(
                f"SELECT id FROM k12_nodes WHERE source_id IN ({placeholders})",
                tuple(source_ids),
            ))
        else:
            rows = _rows(conn.execute(
                "SELECT id FROM k12_nodes WHERE grade = ?", (grade,)
            ))
    except sqlite3.OperationalError:
        return []
    return [str(row["id"]) for row in rows if row.get("id")]


def resolve_from_rows(
    nodes: Iterable[dict],
    links_by_node: dict[str, list[dict]],
    custom_ids: Iterable[str],
    expand_base=None,
) -> dict:
    """不依赖连接的核心展开逻辑，供 SQLAlchemy 侧复用。

    自定义节点可以挂在旧大纲节点下面（``parent_id = kp-...``）：被选中的
    自定义节点除了自己的关联，还要把所在的旧大纲节点连同它的全部下级
    一起纳入题池。这样老师在「锐角三角函数」下面新增的节点，天然就是
    那一节的一部分，不需要再手工关联一次。
    """
    nodes = list(nodes or [])
    by_id = {str(item["id"]): item for item in nodes}
    children: dict[str, list[str]] = {}
    for item in nodes:
        children.setdefault(str(item.get("parent_id") or ""), []).append(str(item["id"]))

    expanded_nodes: list[str] = []
    seen_nodes: set[str] = set()

    def walk(node_id: str) -> None:
        node_id = str(node_id or "").strip()
        if not node_id or node_id in seen_nodes or node_id not in by_id:
            return
        seen_nodes.add(node_id)
        expanded_nodes.append(node_id)
        for child in children.get(node_id, []):
            walk(child)

    for custom_id in custom_ids or []:
        walk(str(custom_id))

    def base_ancestor(node_id: str) -> str:
        """沿着自定义节点的 parent_id 往上找，返回第一个不是自定义节点的上级。"""
        current = str(node_id or "")
        seen: set[str] = set()
        while current and current not in seen:
            seen.add(current)
            row = by_id.get(current)
            if row is None:
                return ""
            parent = str(row.get("parent_id") or "")
            if not parent:
                return ""
            if parent not in by_id:
                return parent
            current = parent
        return ""

    base_ids: list[str] = []
    for node_id in expanded_nodes:
        base = base_ancestor(node_id)
        if base and base not in base_ids:
            base_ids.append(base)

    k12_ids: list[str] = []
    legacy_seed: list[str] = []
    link_rows: list[dict] = []
    for base_id in base_ids:
        if is_legacy_id(base_id):
            if base_id not in legacy_seed:
                legacy_seed.append(base_id)
        elif is_tree_base_id(base_id):
            # 挂在星图的「年级 / 章」下面：展开成该分支的全部 K12 知识点。
            if expand_base:
                for node_id in expand_base(base_id) or []:
                    if node_id not in k12_ids:
                        k12_ids.append(node_id)
        elif base_id not in k12_ids:
            k12_ids.append(base_id)
    for node_id in expanded_nodes:
        for link in links_by_node.get(node_id, []):
            scope = str(link.get("scope") or link.get("source_scope") or "")
            source_id = str(link.get("node_id") or link.get("source_node_id") or "")
            if not source_id:
                continue
            link_rows.append({"custom_id": node_id, "scope": scope, "node_id": source_id})
            if scope == SCOPE_K12:
                if source_id not in k12_ids:
                    k12_ids.append(source_id)
            elif scope == SCOPE_LEGACY and source_id not in legacy_seed:
                legacy_seed.append(source_id)

    legacy_ids: list[str] = []
    if legacy_seed:
        try:
            from mathbank.knowledge_outline import descendant_ids

            for source_id in legacy_seed:
                for item_id in descendant_ids(source_id) or [source_id]:
                    if item_id not in legacy_ids:
                        legacy_ids.append(item_id)
        except Exception:  # noqa: BLE001
            legacy_ids = legacy_seed
    return {
        "custom_ids": expanded_nodes,
        "base_ids": base_ids,
        "k12_ids": k12_ids,
        "legacy_ids": legacy_ids,
        "legacy_roots": legacy_seed,
        "links": link_rows,
    }


def grade_summary(conn: sqlite3.Connection, links: list[dict]) -> str:
    """从关联的 K12 知识点推导展示用年级；旧大纲没有年级字段。"""
    meta = source_metadata(conn, [item for item in links if item.get("scope") == SCOPE_K12])
    grades = []
    for item in meta:
        grade = str(item.get("grade") or "").strip()
        if grade and grade not in grades:
            grades.append(grade)
    if not grades:
        return ""
    if len(grades) == 1:
        return grades[0]
    return "跨年级"


def build_tree(conn: sqlite3.Connection, *, include_supply: bool = True) -> list[dict]:
    nodes = load_nodes(conn)
    links = load_links(conn)
    by_id = {str(item["id"]): item for item in nodes}
    children: dict[str, list[str]] = {}
    for item in nodes:
        children.setdefault(str(item.get("parent_id") or ""), []).append(str(item["id"]))

    source_cache: dict[str, list[dict]] = {}
    supply_cache: dict[str, dict] = {}

    def node_sources(node_id: str) -> list[dict]:
        if node_id not in source_cache:
            source_cache[node_id] = source_metadata(conn, links.get(node_id, []))
        return source_cache[node_id]

    def node_supply(node_id: str) -> dict:
        if node_id not in supply_cache:
            supply_cache[node_id] = _supply(conn, node_id) if include_supply else {}
        return supply_cache[node_id]

    def decorate(node_id: str, path: list[str], depth: int) -> dict:
        row = by_id[node_id]
        title = str(row.get("title") or "")
        child_nodes = [decorate(child, [*path, title], depth + 1)
                       for child in children.get(node_id, [])]
        sources = node_sources(node_id)
        supply = node_supply(node_id)
        question_count = sum(bucket.get("total", 0) for bucket in supply.values()) if supply else 0
        concept_count = len(sources) + sum(child.get("concept_count", 0) for child in child_nodes)
        return {
            "id": node_id,
            "parent_id": str(row.get("parent_id") or ""),
            "title": title,
            "name": title,
            "sort_order": int(row.get("sort_order") or 0),
            "grade": grade_summary(conn, links.get(node_id, [])),
            "path": [*path, title],
            "path_text": " / ".join([*path, title]),
            "is_leaf": not child_nodes,
            "links": sources,
            "source_count": len(sources),
            "concept_count": concept_count,
            "question_count": question_count,
            "supply": supply,
            "children": child_nodes,
        }

    return [decorate(node_id, [], 0) for node_id in children.get("", [])]


def build_overlay_tree(
    conn: sqlite3.Connection, *, include_supply: bool = True
) -> dict[str, list[dict]]:
    """返回挂在旧大纲节点下面的自定义节点：``{旧大纲节点ID: [自定义子树]}``。

    旧大纲本身是只读资源；老师在某一节下面新增的节点存在
    ``custom_outline_nodes.parent_id = kp-...``。这里把它们装饰成和
    `build_tree` 一样的节点结构，前端直接插到旧大纲树的对应位置。
    """
    nodes = load_nodes(conn)
    links = load_links(conn)
    by_id = {str(item["id"]): item for item in nodes}
    children: dict[str, list[str]] = {}
    for item in nodes:
        children.setdefault(str(item.get("parent_id") or ""), []).append(str(item["id"]))
    legacy = _legacy_nodes()
    supply_cache: dict[str, dict] = {}

    def node_supply(node_id: str) -> dict:
        if not include_supply:
            return {}
        if node_id not in supply_cache:
            supply_cache[node_id] = _supply(conn, node_id)
        return supply_cache[node_id]

    def decorate(node_id: str, base_id: str, base_path: str, base_grade: str,
                 path: list[str], depth: int) -> dict:
        row = by_id[node_id]
        title = str(row.get("title") or "")
        child_nodes = [
            decorate(child, base_id, base_path, base_grade, [*path, title], depth + 1)
            for child in children.get(node_id, [])
        ]
        sources = source_metadata(conn, links.get(node_id, []))
        supply = node_supply(node_id)
        question_count = sum(bucket.get("total", 0) for bucket in supply.values()) if supply else 0
        concept_count = len(sources) + sum(child.get("concept_count", 0) for child in child_nodes)
        full_path = [*path, title]
        return {
            "id": node_id,
            "parent_id": base_id if depth == 0 else str(row.get("parent_id") or ""),
            "title": title,
            "name": title,
            "sort_order": int(row.get("sort_order") or 0),
            "grade": grade_summary(conn, links.get(node_id, [])) or base_grade,
            "path": full_path,
            "base_id": base_id,
            "base_path_text": base_path,
            "path_text": base_path + " / " + " / ".join(full_path),
            "is_leaf": not child_nodes,
            "is_overlay": True,
            "links": sources,
            "source_count": len(sources),
            "concept_count": concept_count,
            "question_count": question_count,
            "supply": supply,
            "children": child_nodes,
        }

    result: dict[str, list[dict]] = {}
    k12_cache: dict[str, dict] = {}
    for row in nodes:
        parent_id = str(row.get("parent_id") or "")
        if not parent_id or parent_id in by_id:
            continue
        base = legacy.get(parent_id) or {}
        if base:
            base_path = str(base.get("path_text") or base.get("title") or parent_id)
            base_grade = str(base.get("system") or "")
        elif is_tree_base_id(parent_id):
            # 星图的「年级 / 章」聚合节点：同样允许挂载，路径直接由 id 还原。
            parts = parent_id.split("::")
            base_grade = parts[1].strip() if len(parts) > 1 else ""
            base_path = " / ".join(item for item in (base_grade, "::".join(parts[2:]).strip()) if item)
        else:
            # 也允许挂在 K12 节点下面（parent_id = math_*@<graph_version>），
            # 这样老师在上海教材的知识点上补的点同样能出现在图里并参与筛题。
            if parent_id not in k12_cache:
                k12_cache[parent_id] = _k12_nodes(conn, [parent_id]).get(parent_id) or {}
            k12 = k12_cache[parent_id]
            if not k12:
                continue
            base_grade = str(k12.get("grade") or "")
            base_path = " / ".join(item for item in (base_grade, str(k12.get("name") or "")) if item)
        result.setdefault(parent_id, []).append(
            decorate(str(row["id"]), parent_id, base_path, base_grade, [], 0)
        )
    return result


def flat_tree(conn: sqlite3.Connection) -> list[dict]:
    tree = build_tree(conn, include_supply=False)
    overlays = build_overlay_tree(conn, include_supply=False)
    result: list[dict] = []

    def walk(nodes: list[dict], depth: int) -> None:
        for node in nodes:
            result.append({
                "id": node["id"],
                "parent_id": node["parent_id"],
                "title": node["title"],
                "path_text": node["path_text"],
                "grade": node["grade"],
                "depth": depth,
                "is_leaf": node["is_leaf"],
                "links": node["links"],
                "base_id": node.get("base_id") or "",
                "base_path_text": node.get("base_path_text") or "",
            })
            walk(node.get("children") or [], depth + 1)

    walk(tree, 0)
    for roots in overlays.values():
        walk(roots, 0)
    return result


def stats(conn: sqlite3.Connection) -> dict:
    nodes = load_nodes(conn)
    links = load_links(conn)
    link_count = sum(len(items) for items in links.values())
    custom_ids = {str(item["id"]) for item in nodes}
    return {
        "nodes": len(nodes),
        "roots": sum(1 for item in nodes if not str(item.get("parent_id") or "")),
        "overlays": sum(
            1 for item in nodes
            if str(item.get("parent_id") or "")
            and str(item.get("parent_id") or "") not in custom_ids
        ),
        "leaves": sum(
            1 for item in nodes
            if not any(str(other.get("parent_id") or "") == str(item["id"]) for other in nodes)
        ),
        "links": link_count,
        "linked_nodes": sum(1 for item in nodes if links.get(str(item["id"]))),
    }


def node_index(conn: sqlite3.Connection) -> dict[str, dict]:
    result: dict[str, dict] = {}
    for node in flat_tree(conn):
        result[str(node["id"])] = node
    return result


# ---------------------------------------------------------------------------
# 写
# ---------------------------------------------------------------------------
def _validate_links(conn: sqlite3.Connection, links) -> list[dict]:
    if links in (None, ""):
        return []
    if not isinstance(links, list):
        raise ValueError("关联知识点格式无效")
    if len(links) > MAX_LINKS_PER_NODE:
        raise ValueError(f"一个节点最多关联 {MAX_LINKS_PER_NODE} 个知识点")
    legacy = _legacy_nodes()
    k12_ids = []
    cleaned: list[dict] = []
    for item in links:
        if isinstance(item, str):
            item = {"scope": "", "node_id": item}
        if not isinstance(item, dict):
            continue
        raw_scope = item.get("scope") or item.get("source_scope") or ""
        node_id = str(item.get("node_id") or item.get("source_node_id") or "").strip()
        if not node_id:
            continue
        scope = normalize_scope(raw_scope) if raw_scope else scope_for_id(node_id)
        if scope == SCOPE_CUSTOM:
            raise ValueError("自定义大纲节点不能关联另一个自定义节点")
        if scope == SCOPE_LEGACY:
            if node_id not in legacy:
                raise ValueError(f"学科网大纲节点不存在：{node_id}")
        else:
            k12_ids.append(node_id)
        if not any(entry["scope"] == scope and entry["node_id"] == node_id for entry in cleaned):
            cleaned.append({"scope": scope, "node_id": node_id})
    if k12_ids:
        found = _k12_nodes(conn, k12_ids)
        missing = [node_id for node_id in k12_ids if node_id not in found]
        if missing:
            raise ValueError(f"K12 知识点不存在：{', '.join(missing[:3])}")
        not_concept = [
            node_id for node_id in k12_ids
            if str((found.get(node_id) or {}).get("node_type") or "") != "Concept"
        ]
        if not_concept:
            raise ValueError(f"自定义大纲只能关联 K12 概念（Concept）：{', '.join(not_concept[:3])}")
    return cleaned


def _replace_links(conn: sqlite3.Connection, node_id: str, links: list[dict]) -> None:
    conn.execute("DELETE FROM custom_outline_links WHERE node_id = ?", (node_id,))
    now = _now()
    for order, link in enumerate(links):
        conn.execute(
            "INSERT INTO custom_outline_links"
            " (node_id, source_scope, source_node_id, sort_order, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (node_id, link["scope"], link["node_id"], order, now),
        )


def _now() -> str:
    import datetime as dt

    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _ensure_parent(conn: sqlite3.Connection, parent_id: str) -> None:
    """自定义节点的上级可以是自定义节点、旧大纲节点，或 K12 知识点。

    老师最常见的用法是「在锐角三角函数下面加我自己的一节」或「在上海教材
    某个 Concept 下面补一个点」，所以三类父节点都允许；靠父节点把那一支
    的题目继承下来。
    """
    parent_id = str(parent_id or "").strip()
    if not parent_id:
        return
    if conn.execute(
        "SELECT 1 FROM custom_outline_nodes WHERE id = ?", (parent_id,)
    ).fetchone():
        return
    if parent_id in _legacy_nodes():
        return
    if _k12_nodes(conn, [parent_id]):
        return
    if is_tree_base_id(parent_id):
        # 星图上的年级 / 章节点：解析时展开成该分支全部知识点。
        if tree_base_k12_ids(conn, parent_id) or parent_id.startswith("grade::"):
            return
    raise ValueError("上级节点不存在（只能是自定义节点、学科网旧大纲节点、K12 知识点或星图的年级/章节点）")


def create_node(
    conn: sqlite3.Connection,
    *,
    title,
    parent_id: str = "",
    links=None,
    sort_order: int | None = None,
) -> dict:
    if not tables_ready(conn):
        raise ValueError("自定义大纲表尚未创建")
    title = _clean_title(title)
    parent_id = str(parent_id or "").strip()
    if parent_id:
        _ensure_parent(conn, parent_id)
    total = int(conn.execute("SELECT COUNT(*) FROM custom_outline_nodes").fetchone()[0])
    if total >= MAX_NODES:
        raise ValueError(f"自定义大纲最多 {MAX_NODES} 个节点")
    cleaned_links = _validate_links(conn, links)
    node_id = _new_id()
    while conn.execute(
        "SELECT 1 FROM custom_outline_nodes WHERE id = ?", (node_id,)
    ).fetchone():
        node_id = _new_id()
    if sort_order is None:
        row = conn.execute(
            "SELECT COALESCE(MAX(sort_order), 0) AS value FROM custom_outline_nodes"
            " WHERE parent_id = ?",
            (parent_id,),
        ).fetchone()
        sort_order = int(row[0] if row else 0) + 1
    now = _now()
    conn.execute(
        "INSERT INTO custom_outline_nodes"
        " (id, parent_id, title, sort_order, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (node_id, parent_id, title, int(sort_order), now, now),
    )
    _replace_links(conn, node_id, cleaned_links)
    conn.commit()
    return {
        "id": node_id,
        "parent_id": parent_id,
        "title": title,
        "sort_order": int(sort_order),
        "links": cleaned_links,
    }


def update_node(
    conn: sqlite3.Connection,
    node_id: str,
    *,
    title=None,
    parent_id=None,
    links=None,
    sort_order=None,
) -> dict:
    if not tables_ready(conn):
        raise ValueError("自定义大纲表尚未创建")
    node_id = str(node_id or "").strip()
    row = conn.execute(
        "SELECT id, parent_id, title, sort_order FROM custom_outline_nodes WHERE id = ?",
        (node_id,),
    ).fetchone()
    if row is None:
        raise ValueError("节点不存在")
    current = _row_dict(row)
    next_title = _clean_title(title) if title is not None else current["title"]
    next_parent = current["parent_id"] if parent_id is None else str(parent_id or "").strip()
    if next_parent:
        if next_parent == node_id:
            raise ValueError("上级节点不能是自己")
        _ensure_parent(conn, next_parent)
        if conn.execute(
            "SELECT 1 FROM custom_outline_nodes WHERE id = ?", (next_parent,)
        ).fetchone():
            # 只有挂到自定义节点下面才可能成环；挂到旧大纲节点不会。
            descendant_ids = set()
            pending = [node_id]
            while pending:
                current_id = pending.pop()
                if current_id in descendant_ids:
                    continue
                descendant_ids.add(current_id)
                pending.extend(
                    str(item[0]) for item in conn.execute(
                        "SELECT id FROM custom_outline_nodes WHERE parent_id = ?", (current_id,)
                    ).fetchall()
                )
            if next_parent in descendant_ids:
                raise ValueError("不能把节点移动到自己的下级节点里")
    next_sort = current["sort_order"] if sort_order is None else int(sort_order)
    now = _now()
    conn.execute(
        "UPDATE custom_outline_nodes SET title=?, parent_id=?, sort_order=?, updated_at=?"
        " WHERE id=?",
        (next_title, next_parent, next_sort, now, node_id),
    )
    if links is not None:
        _replace_links(conn, node_id, _validate_links(conn, links))
    conn.commit()
    return {"id": node_id, "title": next_title, "parent_id": next_parent}


def delete_node(conn: sqlite3.Connection, node_id: str) -> dict:
    if not tables_ready(conn):
        raise ValueError("自定义大纲表尚未创建")
    node_id = str(node_id or "").strip()
    if not conn.execute(
        "SELECT 1 FROM custom_outline_nodes WHERE id = ?", (node_id,)
    ).fetchone():
        raise ValueError("节点不存在")
    pending = [node_id]
    removed: list[str] = []
    while pending:
        current = pending.pop()
        if current in removed:
            continue
        removed.append(current)
        pending.extend(
            str(item[0]) for item in conn.execute(
                "SELECT id FROM custom_outline_nodes WHERE parent_id = ?", (current,)
            ).fetchall()
        )
    placeholders = ",".join("?" for _ in removed)
    conn.execute(
        f"DELETE FROM custom_outline_links WHERE node_id IN ({placeholders})",
        tuple(removed),
    )
    conn.execute(
        f"DELETE FROM custom_outline_nodes WHERE id IN ({placeholders})",
        tuple(removed),
    )
    conn.commit()
    return {"deleted": removed}


# ---------------------------------------------------------------------------
# 关联知识点搜索（新增节点弹窗用）
# ---------------------------------------------------------------------------
def search_sources(
    conn: sqlite3.Connection,
    *,
    q: str = "",
    scope: str = "",
    limit: int = 40,
) -> list[dict]:
    term = str(q or "").strip()
    target = normalize_scope(scope) if scope else ""
    limit = max(1, min(int(limit or 40), 100))
    # 没有关键词时 K12 与学科网各出一半，避免自定义大纲的关联选择器里
    # 永远只看得到排在前面的 K12 节点。
    k12_limit = limit if target == SCOPE_K12 else (limit // 2 if not target else 0)
    legacy_limit = limit if target == SCOPE_LEGACY else (limit // 2 if not target else 0)
    items: list[dict] = []
    if target in ("", SCOPE_K12):
        sql = (
            "SELECT id, name, grade, node_type FROM k12_nodes"
            " WHERE node_type = 'Concept'"
        )
        params: list[Any] = []
        if term:
            sql += " AND name LIKE ?"
            params.append(f"%{term}%")
        sql += " ORDER BY CASE WHEN node_type='Concept' THEN 0 ELSE 1 END, name LIMIT ?"
        params.append(max(1, k12_limit))
        try:
            rows = _rows(conn.execute(sql, tuple(params)))
        except sqlite3.OperationalError:
            rows = []
        for row in rows:
            items.append({
                "scope": SCOPE_K12,
                "node_id": str(row["id"]),
                "name": str(row["name"]),
                "path_text": str(row["name"]),
                "grade": str(row.get("grade") or ""),
                "node_type": str(row.get("node_type") or ""),
            })
    if target in ("", SCOPE_LEGACY) and legacy_limit:
        try:
            from mathbank.knowledge_outline import ensure_outline_files

            outline = ensure_outline_files()
            leaves = outline.get("leaf_points") or []
        except Exception:  # noqa: BLE001
            leaves = []
        for item in leaves:
            title = str(item.get("title") or "")
            if term and term not in title and term not in str(item.get("path_text") or ""):
                continue
            items.append({
                "scope": SCOPE_LEGACY,
                "node_id": str(item.get("id")),
                "name": title,
                "path_text": str(item.get("path_text") or title),
                "grade": str(item.get("system") or ""),
                "node_type": "知识点",
            })
            if len(items) >= max(1, legacy_limit) + (max(1, k12_limit) if target != SCOPE_LEGACY else 0):
                break
    # 相关度：名称精确 / 前缀 / 包含，再按学科网(K12)优先排序。
    if term:
        def score(item: dict) -> tuple:
            name = item["name"]
            exact = 0 if name == term else 1
            prefix = 0 if name.startswith(term) else 1
            contains = 0 if term in name else 1
            return (exact, prefix, contains, 0 if item["scope"] == SCOPE_K12 else 1, name)
        items.sort(key=score)
    return items[:limit]


def source_question_count(conn: sqlite3.Connection, scope: str, node_id: str) -> int:
    scope = normalize_scope(scope)
    if scope == SCOPE_CUSTOM:
        return 0
    if scope == SCOPE_LEGACY:
        try:
            from mathbank.knowledge_outline import descendant_ids

            ids = descendant_ids(node_id) or [node_id]
        except Exception:  # noqa: BLE001
            ids = [node_id]
        placeholders = ",".join("?" for _ in ids)
        try:
            row = conn.execute(
                f"SELECT COUNT(DISTINCT question_id) FROM question_knowledge_points"
                f" WHERE point_id IN ({placeholders}) AND is_primary = 1",
                tuple(ids),
            ).fetchone()
        except sqlite3.OperationalError:
            return 0
        return int(row[0] if row else 0)
    try:
        row = conn.execute(
            "SELECT COUNT(DISTINCT question_id) FROM question_k12_labels"
            " WHERE status='confirmed' AND label_role = 'primary_concept'"
            " AND node_id = ?",
            (node_id,),
        ).fetchone()
    except sqlite3.OperationalError:
        return 0
    return int(row[0] if row else 0)


def fingerprint(conn: sqlite3.Connection) -> str:
    """自定义大纲内容摘要，前端可用来判断是否需要重新拉树。"""
    try:
        rows = conn.execute(
            "SELECT id, parent_id, title, sort_order FROM custom_outline_nodes"
            " ORDER BY id"
        ).fetchall()
        links = conn.execute(
            "SELECT node_id, source_scope, source_node_id FROM custom_outline_links"
            " ORDER BY node_id, source_scope, source_node_id"
        ).fetchall()
    except sqlite3.OperationalError:
        return ""
    payload = "\x1f".join(
        [str(tuple(row)) for row in rows] + [str(tuple(row)) for row in links]
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]
