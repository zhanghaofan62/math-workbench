"""只读的「上海教材目录 × K12 知识点」树与前置关系数据。

本模块只组装页面所需的只读视图：年级 → 章 → 知识点（Concept/Skill），
外加 K12 图谱里 `prerequisites_for` 的前置边。不写库、不改题目标签，
也不参与 BKT 计算。

前置关系在有向图意义上不是树，因此这里不替前端决定布局，只负责把
节点、层级、题量和边（含跨章 / 倒挂标记）整理成稳定结构。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from mathbank.database import K12Edge, K12Node, QuestionK12Label
from mathbank.k12_catalog import K12_GRAPH_VERSION
from mathbank.k12_shanghai_mapping import mapping_for_k12_node


GRADE_ORDER = (
    "六年级上册",
    "六年级下册",
    "七年级上册",
    "七年级下册",
    "八年级上册",
    "八年级下册",
    "九年级上册",
    "九年级下册",
    "五四衔接",
)
FALLBACK_GRADE = "五四衔接"
# 重要度排序：越靠前越先出现，未知的排最后。
IMPORTANCE_RANK = {
    "掌握": 0,
    "重点": 1,
    "理解": 2,
    "重要": 2,
    "了解": 3,
    "知道": 3,
    "选学": 4,
}


def _grade_index(grade: str) -> int:
    try:
        return GRADE_ORDER.index(grade)
    except ValueError:
        return len(GRADE_ORDER)


def _chapter_id(grade: str, title: str) -> str:
    return f"chapter::{grade}::{title}"


def _importance_rank(value: str) -> int:
    text = str(value or "").strip()
    if not text:
        return 9
    for key, rank in IMPORTANCE_RANK.items():
        if key in text:
            return rank
    return 5


def _topological_order(node_ids: list[str], edges: list[tuple[str, str]]) -> list[str]:
    """章内按前置深度排序；同层按重要度、名称排序，保证布局稳定。"""

    members = set(node_ids)
    indegree = {nid: 0 for nid in node_ids}
    nexts: dict[str, list[str]] = defaultdict(list)
    for source, target in edges:
        if source in members and target in members and source != target:
            nexts[source].append(target)
            indegree[target] += 1
    depth = {nid: 0 for nid in node_ids}
    queue = sorted((nid for nid in node_ids if indegree[nid] == 0), key=str)
    visited: list[str] = []
    while queue:
        current = queue.pop(0)
        visited.append(current)
        for nxt in sorted(nexts.get(current, [])):
            depth[nxt] = max(depth[nxt], depth[current] + 1)
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
        queue.sort(key=str)
    # 理论上无环；若出现环，把剩下的节点按原顺序追加，避免丢点。
    remaining = [nid for nid in node_ids if nid not in set(visited)]
    return visited + sorted(remaining)


def build_k12_knowledge_tree(db: Session) -> dict:
    """组装教材树 + 前置边的只读视图。"""

    nodes = (
        db.query(K12Node)
        .filter(K12Node.node_type.in_(("Concept", "Skill")))
        .all()
    )
    node_ids = {row.id for row in nodes}

    question_pairs = (
        db.query(QuestionK12Label.node_id, QuestionK12Label.question_id)
        .filter(QuestionK12Label.status == "confirmed")
        .distinct()
        .all()
    )
    question_ids_by_node: dict[str, set[int]] = defaultdict(set)
    for node_id, question_id in question_pairs:
        if node_id in node_ids:
            question_ids_by_node[str(node_id)].add(int(question_id))

    raw_edges = (
        db.query(K12Edge.source_id, K12Edge.target_id)
        .filter(K12Edge.relation == "prerequisites_for")
        .all()
    )

    chapters: dict[str, dict] = {}
    unmapped: list[dict] = []
    for row in nodes:
        mapping = mapping_for_k12_node(row.source_id)
        grade = str(row.grade or "").strip()
        if not mapping:
            unmapped.append({"id": row.id, "name": row.name})
            continue
        chapter_grade = str(mapping.get("grade") or FALLBACK_GRADE).strip()
        chapter_title = str(mapping.get("chapter_title") or "").strip()
        if not chapter_title:
            unmapped.append({"id": row.id, "name": row.name})
            continue
        cid = _chapter_id(chapter_grade, chapter_title)
        chapter = chapters.setdefault(
            cid,
            {
                "id": cid,
                "grade": chapter_grade,
                "title": chapter_title,
                "order": _grade_index(chapter_grade) * 100 + int(mapping.get("chapter_number") or 0),
                "node_ids": [],
                "is_fallback": chapter_grade == FALLBACK_GRADE,
            },
        )
        chapter["node_ids"].append(row.id)
        chapters[cid].setdefault("_nodes", {})[row.id] = row

    chapter_of_node: dict[str, str] = {}
    for cid, chapter in chapters.items():
        for nid in chapter["node_ids"]:
            chapter_of_node[nid] = cid

    edges: list[dict] = []
    intra_by_chapter: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for source, target in raw_edges:
        source = str(source)
        target = str(target)
        if source not in chapter_of_node or target not in chapter_of_node:
            continue
        source_chapter = chapters[chapter_of_node[source]]
        target_chapter = chapters[chapter_of_node[target]]
        cross = source_chapter["id"] != target_chapter["id"]
        backward = target_chapter["order"] < source_chapter["order"]
        edges.append(
            {
                "source": source,
                "target": target,
                "cross_chapter": cross,
                "backward": backward,
            }
        )
        if not cross:
            intra_by_chapter[source_chapter["id"]].append((source, target))

    payload_nodes: list[dict] = []
    chapters_out: list[dict] = []
    for cid, chapter in chapters.items():
        rows = chapter.pop("_nodes")
        ordered = _topological_order(list(chapter["node_ids"]), intra_by_chapter.get(cid, []))
        question_ids: set[int] = set()
        for index, nid in enumerate(ordered):
            row = rows[nid]
            props = row.properties or {}
            node_questions = question_ids_by_node.get(nid, set())
            question_ids.update(node_questions)
            payload_nodes.append(
                {
                    "id": nid,
                    "source_id": row.source_id,
                    "name": row.name,
                    "type": row.node_type,
                    "grade": chapter["grade"],
                    "chapter_id": cid,
                    "importance": str(props.get("importance") or "").strip(),
                    "order": index,
                    "question_count": len(node_questions),
                }
            )
        chapters_out.append(
            {
                "id": cid,
                "grade": chapter["grade"],
                "title": chapter["title"],
                "order": chapter["order"],
                "is_fallback": chapter["is_fallback"],
                "node_count": len(ordered),
                "question_count": len(question_ids),
            }
        )

    chapters_out.sort(key=lambda item: (item["order"], item["title"]))
    chapter_order = {item["id"]: index for index, item in enumerate(chapters_out)}

    # 章级题量按题目去重（同一题挂本章多个知识点只算一次）。
    chapter_question_sets: dict[str, set[int]] = defaultdict(set)
    for node in payload_nodes:
        chapter_question_sets[node["chapter_id"]].update(question_ids_by_node.get(node["id"], set()))
    for chapter in chapters_out:
        chapter["question_count"] = len(chapter_question_sets.get(chapter["id"], set()))

    grades: list[dict] = []
    by_grade: dict[str, list[dict]] = defaultdict(list)
    for chapter in chapters_out:
        by_grade[chapter["grade"]].append(chapter)
    for grade in GRADE_ORDER:
        grade_chapters = by_grade.get(grade)
        if not grade_chapters:
            continue
        chapter_ids = [item["id"] for item in grade_chapters]
        grade_questions: set[int] = set()
        for cid in chapter_ids:
            grade_questions.update(chapter_question_sets.get(cid, set()))
        grades.append(
            {
                "id": f"grade::{grade}",
                "name": grade,
                "order": _grade_index(grade),
                "is_fallback": grade == FALLBACK_GRADE,
                "chapter_ids": chapter_ids,
                "chapter_count": len(chapter_ids),
                "node_count": sum(item["node_count"] for item in grade_chapters),
                "question_count": len(grade_questions),
            }
        )

    prerequisite_targets = {edge["target"] for edge in edges}
    ranked_nodes = sorted(payload_nodes, key=lambda item: (chapter_order.get(item["chapter_id"], 0), item["order"]))
    total_question_ids: set[int] = set()
    for values in chapter_question_sets.values():
        total_question_ids.update(values)

    return {
        "meta": {
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "graph_version": K12_GRAPH_VERSION,
            "grade_count": len(grades),
            "chapter_count": len(chapters_out),
            "node_count": len(ranked_nodes),
            "concept_count": sum(1 for item in ranked_nodes if item["type"] == "Concept"),
            "skill_count": sum(1 for item in ranked_nodes if item["type"] == "Skill"),
            "edge_count": len(edges),
            "cross_chapter_edge_count": sum(1 for item in edges if item["cross_chapter"]),
            "backward_edge_count": sum(1 for item in edges if item["backward"]),
            "nodes_without_questions": sum(1 for item in ranked_nodes if item["question_count"] == 0),
            "nodes_without_prerequisite": sum(
                1 for item in ranked_nodes if item["id"] not in prerequisite_targets
            ),
            "unmapped_count": len(unmapped),
            "question_count": len(total_question_ids),
        },
        "grades": grades,
        "chapters": chapters_out,
        "nodes": ranked_nodes,
        "edges": edges,
        "unmapped": unmapped[:50],
    }
