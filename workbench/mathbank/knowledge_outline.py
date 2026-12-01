"""Authoritative knowledge-point outline parsing and validation."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from mathbank.paths import PROJECT_ROOT


OUTLINE_SOURCE = PROJECT_ROOT / "mathbank" / "resources" / "knowledge_outline_source.txt"
OUTLINE_JSON = PROJECT_ROOT / "mathbank" / "resources" / "knowledge_outline.json"
OUTLINE_MARKDOWN = PROJECT_ROOT / "mathbank" / "resources" / "knowledge_outline.md"
OUTLINE_VERSION = 1
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_SYSTEM_ROOTS = {"五四制小学衔接": "五四制小学衔接", "竞赛": "竞赛数学"}


def _read_text(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "gb18030", "utf-16"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError(f"无法识别大纲文件编码: {path}")


def _node(title: str, level: int) -> dict[str, Any]:
    return {"title": title.strip(), "level": level, "children": []}


def _merge_children(target: dict[str, Any], source: dict[str, Any]) -> None:
    existing = {child["title"]: child for child in target["children"]}
    for child in source.get("children", []):
        previous = existing.get(child["title"])
        if previous is None:
            target["children"].append(child)
        else:
            _merge_children(previous, child)


def _find_node(nodes: list[dict[str, Any]], title: str) -> dict[str, Any] | None:
    for item in nodes:
        if item["title"] == title:
            return item
        found = _find_node(item.get("children", []), title)
        if found:
            return found
    return None


def _parse_forest(text: str) -> list[dict[str, Any]]:
    roots: list[dict[str, Any]] = []
    stack: list[dict[str, Any]] = []
    for raw_line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        match = _HEADING_RE.match(raw_line)
        if not match:
            continue
        level = len(match.group(1))
        title = match.group(2).strip()
        if not title:
            continue
        current = _node(title, level)
        while stack and stack[-1]["level"] >= level:
            stack.pop()
        if stack:
            stack[-1]["children"].append(current)
        else:
            roots.append(current)
        stack.append(current)
    return roots


def _normalize_roots(roots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    systems: dict[str, list[dict[str, Any]]] = {"初中数学": []}
    for root in roots:
        title = root["title"]
        if title in _SYSTEM_ROOTS:
            systems.setdefault(_SYSTEM_ROOTS[title], []).extend(root["children"])
            continue
        if title.removesuffix("（续）") == "投影与视图":
            target = _find_node(systems["初中数学"], "投影与视图")
            if target:
                _merge_children(target, {"children": root["children"]})
            else:
                systems["初中数学"].append(root)
            continue
        systems["初中数学"].append(root)

    output = []
    for title, children in systems.items():
        if children:
            output.append({"title": title, "children": children})
    return output


def _node_id(path: list[str]) -> str:
    canonical = " / ".join(path)
    return "kp-" + hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:16]


def _decorate_nodes(
    system: str,
    nodes: list[dict[str, Any]],
    parent_path: list[str],
    all_nodes: list[dict[str, Any]],
    leaves: list[dict[str, Any]],
) -> None:
    for item in nodes:
        path = [*parent_path, item["title"]]
        children = item.get("children", [])
        node_id = _node_id([system, *path])
        item["id"] = node_id
        item["path"] = [system, *path]
        item["path_text"] = " / ".join([system, *path])
        item["is_leaf"] = not bool(children)
        all_nodes.append(
            {
                "id": node_id,
                "system": system,
                "title": item["title"],
                "path": item["path"],
                "path_text": item["path_text"],
                "level": len(path) + 1,
                "is_leaf": item["is_leaf"],
                "parent_id": _node_id([system, *parent_path]) if parent_path else _node_id([system]),
            }
        )
        if children:
            _decorate_nodes(system, children, path, all_nodes, leaves)
        else:
            leaves.append(
                {
                    "id": node_id,
                    "system": system,
                    "title": item["title"],
                    "path": [system, *path],
                    "path_text": " / ".join([system, *path]),
                    "level": len(path) + 1,
                    "is_leaf": True,
                }
            )


def parse_outline_text(text: str, *, source_name: str = "数学精细大纲.txt") -> dict[str, Any]:
    roots = _normalize_roots(_parse_forest(text))
    systems = []
    leaves: list[dict[str, Any]] = []
    all_nodes: list[dict[str, Any]] = []
    for system in roots:
        system_title = system["title"]
        system_id = _node_id([system_title])
        _decorate_nodes(system_title, system["children"], [], all_nodes, leaves)
        all_nodes.insert(
            len(all_nodes) - len(system["children"]),
            {
                "id": system_id,
                "system": system_title,
                "title": system_title,
                "path": [system_title],
                "path_text": system_title,
                "level": 1,
                "is_leaf": False,
                "parent_id": "",
            },
        )
        systems.append({"id": system_id, "title": system_title, "children": system["children"]})
    if not leaves:
        raise ValueError("大纲中没有找到任何末级知识点")
    return {
        "version": OUTLINE_VERSION,
        "source_name": source_name,
        "systems": systems,
        "nodes": all_nodes,
        "leaf_points": leaves,
    }


def write_outline_files(outline: dict[str, Any], *, source_text: str | None = None) -> None:
    OUTLINE_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUTLINE_JSON.write_text(json.dumps(outline, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# 数学精细知识点目录", "", f"来源：{outline.get('source_name', '')}", ""]
    for system in outline.get("systems", []):
        lines.append(f"# {system['title']}")
        def emit(nodes: list[dict[str, Any]], depth: int) -> None:
            for item in nodes:
                lines.append(f"{'#' * min(depth, 6)} {item['title']}")
                emit(item.get("children", []), depth + 1)
        emit(system.get("children", []), 2)
        lines.append("")
    lines.append("## 末级知识点索引")
    for point in outline.get("leaf_points", []):
        lines.append(f"- `{point['id']}` {point['path_text']}")
    OUTLINE_MARKDOWN.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if source_text is not None:
        OUTLINE_SOURCE.write_text(source_text, encoding="utf-8")


_OUTLINE_CACHE: dict[str, Any] = {
    "stamp": None,
    "outline": None,
    "node_index": None,
    "node_index_stamp": None,
    "outline_index": None,
    "outline_index_stamp": None,
}


def _outline_stamp() -> tuple[str, int, int] | None:
    try:
        stat = OUTLINE_JSON.stat()
    except OSError:
        return None
    return (str(OUTLINE_JSON), int(stat.st_mtime_ns), int(stat.st_size))


def _cache_outline(outline: dict[str, Any]) -> dict[str, Any]:
    _OUTLINE_CACHE.update(
        {
            "stamp": _outline_stamp(),
            "outline": outline,
            "node_index": None,
            "node_index_stamp": None,
            "outline_index": None,
            "outline_index_stamp": None,
        }
    )
    return outline


def ensure_outline_files() -> dict[str, Any]:
    stamp = _outline_stamp()
    if (
        stamp is not None
        and _OUTLINE_CACHE.get("stamp") == stamp
        and _OUTLINE_CACHE.get("outline") is not None
    ):
        return _OUTLINE_CACHE["outline"]
    if OUTLINE_JSON.is_file():
        try:
            data = json.loads(OUTLINE_JSON.read_text(encoding="utf-8"))
            if data.get("leaf_points") and data.get("systems") and data.get("nodes"):
                return _cache_outline(data)
        except (OSError, ValueError, TypeError):
            pass
    if not OUTLINE_SOURCE.is_file():
        return _cache_outline({"version": OUTLINE_VERSION, "source_name": "", "systems": [], "nodes": [], "leaf_points": [], "configured": False})
    text = _read_text(OUTLINE_SOURCE)
    outline = parse_outline_text(text, source_name=OUTLINE_SOURCE.name)
    write_outline_files(outline)
    return _cache_outline(outline)


def outline_index(outline: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    if outline is None:
        data = ensure_outline_files()
        stamp = _OUTLINE_CACHE.get("stamp")
        if (
            stamp is not None
            and _OUTLINE_CACHE.get("outline_index_stamp") == stamp
            and _OUTLINE_CACHE.get("outline_index") is not None
        ):
            return _OUTLINE_CACHE["outline_index"]
        index = {str(item["id"]): item for item in data.get("leaf_points", [])}
        _OUTLINE_CACHE["outline_index"] = index
        _OUTLINE_CACHE["outline_index_stamp"] = stamp
        return index
    return {str(item["id"]): item for item in outline.get("leaf_points", [])}


def node_index(outline: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    if outline is None:
        data = ensure_outline_files()
        stamp = _OUTLINE_CACHE.get("stamp")
        if (
            stamp is not None
            and _OUTLINE_CACHE.get("node_index_stamp") == stamp
            and _OUTLINE_CACHE.get("node_index") is not None
        ):
            return _OUTLINE_CACHE["node_index"]
        index = {str(item["id"]): item for item in data.get("nodes", [])}
        _OUTLINE_CACHE["node_index"] = index
        _OUTLINE_CACHE["node_index_stamp"] = stamp
        return index
    return {str(item["id"]): item for item in outline.get("nodes", [])}


def category_fields(point_id: str) -> tuple[str, str]:
    """学科网末级点 → 题库旧分类字段 ``(学段, 章)``。

    模块二组卷、模块三候选题池在选中任何大纲节点时都会同时下发
    ``compulsory`` + ``chapter``（节点路径前两级），只写知识点关系会让题目
    在这些页面筛不出来；凡是按知识点写库的入口都必须同步这两个字段。
    找不到节点时返回两个空串，由调用方决定是否跳过。
    """
    node = node_index().get(str(point_id or "").strip()) or {}
    path = [str(part).strip() for part in (node.get("path") or []) if str(part).strip()]
    if not path:
        return ("", "")
    return (path[0], path[1] if len(path) > 1 else "")


def descendant_ids(point_id: str, outline: dict[str, Any] | None = None) -> list[str]:
    """返回该节点自身及全部下级节点（含中间层级），找不到时返回空列表。

    与 main.py 的 ``knowledge_descendant_ids`` 使用同一份 path_text 口径，
    讲义侧只依赖这里，避免两套大纲展开规则漂移。
    """

    index = node_index(outline)
    node = index.get(str(point_id or "").strip())
    if not node:
        return []
    prefix = str(node.get("path_text") or "")
    if not prefix:
        return []
    return [
        str(item_id)
        for item_id, item in index.items()
        if str(item.get("path_text") or "") == prefix
        or str(item.get("path_text") or "").startswith(prefix + " / ")
    ]


def leaf_descendant_ids(point_id: str, outline: dict[str, Any] | None = None) -> list[str]:
    """只返回下级末级知识点；选中父级出题时用这个范围落题。"""

    leaves = set(outline_index(outline))
    return [item_id for item_id in descendant_ids(point_id, outline) if item_id in leaves]


def validate_point_ids(point_ids: list[str] | None, outline: dict[str, Any] | None = None) -> list[str]:
    index = outline_index(outline)
    result: list[str] = []
    for value in point_ids or []:
        point_id = str(value or "").strip()
        if point_id and point_id in index and point_id not in result:
            result.append(point_id)
    return result
