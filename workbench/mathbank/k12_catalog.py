"""K12 数学图谱和上海新教材目录的本地索引。

本模块只负责读取、筛选和解析资源，不负责给题目做 AI 判断。图谱中的
人教版 Chapter/Section 保留为参考数据；上海教材位置由本地目录单独生成。
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Iterable

from mathbank.paths import PROJECT_ROOT


K12_GRAPH_FILE = PROJECT_ROOT / "mathbank" / "resources" / "k12" / "math.json"
SHANGHAI_SOURCE_FILE = (
    PROJECT_ROOT / "mathbank" / "resources" / "curriculums" / "shanghai_math_6_9_source.md"
)
K12_GRAPH_VERSION = "sha256:" + hashlib.sha256(K12_GRAPH_FILE.read_bytes()).hexdigest() if K12_GRAPH_FILE.is_file() else ""
SHANGHAI_CURRICULUM_VERSION = "sha256:" + hashlib.sha256(SHANGHAI_SOURCE_FILE.read_bytes()).hexdigest() if SHANGHAI_SOURCE_FILE.is_file() else ""

_BOOK_RE = re.compile(r"^math_([6-9])([ab])_")
_GRADE_NAMES = {
    "6a": "六年级上册",
    "6b": "六年级下册",
    "7a": "七年级上册",
    "7b": "七年级下册",
    "8a": "八年级上册",
    "8b": "八年级下册",
    "9a": "九年级上册",
    "9b": "九年级下册",
}


def _stable_id(prefix: str, *parts: str) -> str:
    canonical = "\x1f".join(str(item or "").strip() for item in parts)
    return f"{prefix}-{hashlib.sha1(canonical.encode('utf-8')).hexdigest()[:20]}"


def load_k12_graph(path: Path = K12_GRAPH_FILE) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("nodes"), list) or not isinstance(data.get("edges"), list):
        raise ValueError("K12 图谱必须包含 nodes 和 edges 数组")
    return data


def k12_grade_for_node_id(node_id: str) -> str:
    match = _BOOK_RE.match(str(node_id or ""))
    return _GRADE_NAMES.get(f"{match.group(1)}{match.group(2)}", "") if match else ""


def relevant_k12_nodes(graph: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    data = graph or load_k12_graph()
    result: list[dict[str, Any]] = []
    for raw in data.get("nodes", []):
        if not isinstance(raw, dict):
            continue
        node_id = str(raw.get("id") or "")
        grade = k12_grade_for_node_id(node_id)
        if not grade:
            continue
        properties = raw.get("properties") if isinstance(raw.get("properties"), dict) else {}
        result.append(
            {
                "id": f"{node_id}@{K12_GRAPH_VERSION.removeprefix('sha256:')[:12]}",
                "source_id": node_id,
                "node_type": str(raw.get("label") or "").strip(),
                "name": str(raw.get("name") or "").strip(),
                "grade": grade,
                "properties": properties,
                "graph_version": K12_GRAPH_VERSION,
            }
        )
    return result


def relevant_k12_edges(graph: dict[str, Any] | None = None, node_ids: set[str] | None = None) -> list[dict[str, Any]]:
    data = graph or load_k12_graph()
    selected = node_ids or {item["source_id"] for item in relevant_k12_nodes(data)}
    result: list[dict[str, Any]] = []
    for raw in data.get("edges", []):
        if not isinstance(raw, dict) or str(raw.get("source") or "") not in selected or str(raw.get("target") or "") not in selected:
            continue
        result.append(
            {
                "source_id": f"{raw.get('source') or ''}@{K12_GRAPH_VERSION.removeprefix('sha256:')[:12]}",
                "target_id": f"{raw.get('target') or ''}@{K12_GRAPH_VERSION.removeprefix('sha256:')[:12]}",
                "relation": str(raw.get("type") or "").strip(),
                "properties": raw.get("properties") if isinstance(raw.get("properties"), dict) else {},
                "graph_version": K12_GRAPH_VERSION,
            }
        )
    return result


def _clean_cell(value: str) -> str:
    return re.sub(r"[*`]+", "", str(value or "")).strip()


def _split_sections(value: str) -> list[str]:
    value = _clean_cell(value)
    if not value:
        return []
    return [item.strip() for item in re.split(r"[；;]", value) if item.strip()]


def parse_shanghai_curriculum(text: str) -> list[dict[str, Any]]:
    """解析用户提供的三列表格，生成稳定的章/节节点。"""

    result: list[dict[str, Any]] = []
    current_grade = ""
    ordinal = 0
    for raw_line in text.replace("\r\n", "\n").split("\n"):
        if not raw_line.strip().startswith("|") or raw_line.count("|") < 3:
            continue
        cells = [cell.strip() for cell in raw_line.strip().strip("|").split("|")]
        if len(cells) < 3 or _clean_cell(cells[0]) in {"年级", "---------"}:
            continue
        grade = _clean_cell(cells[0])
        if grade:
            current_grade = grade
        chapter = _clean_cell(cells[1])
        section_text = cells[2]
        chapter_match = re.match(r"(第\s*[^\s]+\s*章\s+.+)$", chapter)
        is_five_four_bridge_chapter = (
            current_grade == "\u4e94\u56db\u8854\u63a5"
            and chapter == "\u4e94\u56db\u8854\u63a5\u7ae0\u8282"
        )
        if not current_grade or not (
            chapter_match or chapter in {"综合与实践", "附录"} or is_five_four_bridge_chapter
        ):
            continue
        chapter_title = (chapter_match.group(1) if chapter_match else chapter).strip()
        chapter_id = _stable_id("shanghai-chapter", SHANGHAI_CURRICULUM_VERSION, current_grade, chapter_title)
        ordinal += 1
        result.append(
            {
                "id": chapter_id,
                "grade": current_grade,
                "volume": (
                    "五四衔接"
                    if current_grade == "五四衔接"
                    else "上册" if current_grade.endswith("上册") else "下册"
                ),
                "node_type": "chapter",
                "title": chapter_title,
                "parent_id": "",
                "ordinal": ordinal,
                "source_version": SHANGHAI_CURRICULUM_VERSION,
            }
        )
        for section_index, section_title in enumerate(_split_sections(section_text), start=1):
            result.append(
                {
                    "id": _stable_id("shanghai-section", SHANGHAI_CURRICULUM_VERSION, current_grade, chapter_title, section_title),
                    "grade": current_grade,
                    "volume": (
                        "五四衔接"
                        if current_grade == "五四衔接"
                        else "上册" if current_grade.endswith("上册") else "下册"
                    ),
                    "node_type": "section",
                    "title": section_title,
                    "parent_id": chapter_id,
                    "ordinal": section_index,
                    "source_version": SHANGHAI_CURRICULUM_VERSION,
                }
            )
    if not result:
        raise ValueError("上海教材目录中没有解析出章节")
    return result


def load_shanghai_curriculum(path: Path = SHANGHAI_SOURCE_FILE) -> list[dict[str, Any]]:
    return parse_shanghai_curriculum(path.read_text(encoding="utf-8"))


def resource_summary() -> dict[str, Any]:
    graph = load_k12_graph()
    nodes = relevant_k12_nodes(graph)
    node_ids = {item["source_id"] for item in nodes}
    edges = relevant_k12_edges(graph, node_ids)
    curriculum = load_shanghai_curriculum()
    return {
        "k12_graph_version": K12_GRAPH_VERSION,
        "k12_node_count": len(nodes),
        "k12_edge_count": len(edges),
        "k12_node_types": {label: sum(1 for item in nodes if item["node_type"] == label) for label in sorted({item["node_type"] for item in nodes})},
        "shanghai_curriculum_version": SHANGHAI_CURRICULUM_VERSION,
        "shanghai_node_count": len(curriculum),
        "shanghai_chapter_count": sum(1 for item in curriculum if item["node_type"] == "chapter"),
        "shanghai_section_count": sum(1 for item in curriculum if item["node_type"] == "section"),
    }
