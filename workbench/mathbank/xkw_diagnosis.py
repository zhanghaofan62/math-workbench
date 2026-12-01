"""Pure session-level BKT diagnosis logic for the XKW catalog.

Nothing here writes the main BKT ledger: v1 keeps mastery inside one diagnosis
round (the caller's `history`), replays it deterministically and picks the next
question. All functions are side-effect free and take caller-supplied rows.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

from mathbank.xkw_bkt_policy import Parameters, update_probability

DEFAULT_PARAMS = Parameters()

GRADE_RANK = {"六年级": 6, "七年级": 7, "八年级": 8, "九年级": 9, "五四衔接": 6}
DOMAIN_OF_CHAPTER = {
    "数与式": "数与代数",
    "数的运算": "数与代数",
    "数的认识": "数与代数",
    "方程与不等式": "数与代数",
    "函数": "数与代数",
    "比和比例": "数与代数",
    "图形的性质": "图形与几何",
    "图形的变化": "图形与几何",
    "图形与几何": "图形与几何",
    "统计与概率": "统计与概率",
}
DOMAIN_ORDER = ("数与代数", "图形与几何", "统计与概率", "综合与实践")
STATUS_MASTERED = 0.80
STATUS_WEAK = 0.40

_LEVEL_LABEL = {1: "basic", 2: "basic", 3: "standard", 4: "advanced", 5: "advanced"}
MAX_ATTEMPTS_PER_NODE = 4
_CHAPTER_RE = re.compile(r"第\s*(\d+)\s*章")

_TYPE_RULES = (
    ("modeling", ("建模", "数学模型", "函数模型", "方案设计", "最优化")),
    ("application", ("实际", "应用", "销售", "利润", "方案", "调查", "测量", "统计图", "概率的意义")),
    ("reasoning", ("证明", "判定", "说明理由", "推理", "尺规作图", "作图", "反证")),
    ("procedural", ("计算", "运算", "解方程", "解不等式", "化简", "求值", "分解因式", "配方", "代入", "求根")),
    ("conceptual", ("概念", "定义", "认识", "意义", "表示", "读法", "判断", "分类", "性质", "法则")),
)


def node_type(title: str, domain: str) -> str:
    """Deterministic ability-type guess used when no reviewed override exists."""
    text = str(title or "")
    for name, keywords in _TYPE_RULES:
        if any(keyword in text for keyword in keywords):
            return name
    if domain == "图形与几何":
        return "reasoning"
    if domain == "统计与概率":
        return "application"
    return "conceptual"


def level_of(difficulty: str) -> int:
    text = str(difficulty or "").strip()
    if text.startswith("level_") and text[6:].isdigit():
        level = int(text[6:])
        if 1 <= level <= 5:
            return level
    return 3


def difficulty_label(level: int) -> str:
    return _LEVEL_LABEL.get(level, "standard")


@dataclass(frozen=True)
class Node:
    node_id: str
    title: str
    path_text: str
    domain: str
    grade: int
    semester: str
    chapter: str
    node_type: str
    order: int


@dataclass(frozen=True)
class QuestionRef:
    question_id: int
    node_id: str
    level: int
    correct_letter: str = ""


@dataclass
class Catalog:
    revision: str
    nodes: dict[str, Node]
    prerequisite_of: dict[str, tuple[str, ...]]
    questions_by_node: dict[str, list[QuestionRef]]
    nodes_by_grade: dict[tuple[int, str], list[str]] = field(default_factory=dict)


def _hash_rank(seed: str, *parts) -> int:
    material = "|".join([str(seed)] + [str(part) for part in parts]).encode("utf-8")
    return int.from_bytes(hashlib.sha256(material).digest()[:8], "big")


def grade_rank(grade: str) -> int:
    return GRADE_RANK.get(str(grade or "").strip(), 0)


def domain_of(chapter: str, path_text: str) -> str:
    chapter_text = str(chapter or "").strip()
    if chapter_text in DOMAIN_OF_CHAPTER:
        return DOMAIN_OF_CHAPTER[chapter_text]
    parts = [part.strip() for part in str(path_text or "").split("/") if part.strip()]
    if len(parts) >= 2 and parts[1] in DOMAIN_OF_CHAPTER:
        return DOMAIN_OF_CHAPTER[parts[1]]
    return "综合与实践"


def build_catalog(*, revision: str, node_rows, location_rows, edge_rows, question_rows) -> Catalog:
    """Assemble a Catalog from already-read rows (no I/O here).

    node_rows: (node_id, title, path_text)
    location_rows: (node_id, grade, term, chapter)
    edge_rows: (prerequisite_id, successor_id)
    question_rows: (question_id, node_id, difficulty)
    """
    locations = {}
    for node_id, grade, term, chapter in location_rows:
        semester = "下" if "下" in str(term or "") else "上"
        locations.setdefault(str(node_id), (grade_rank(grade), semester, str(chapter or "")))

    nodes: dict[str, Node] = {}
    for order, (node_id, title, path_text) in enumerate(node_rows):
        node_id = str(node_id)
        grade, semester, chapter = locations.get(node_id, (0, "", ""))
        domain = domain_of(chapter, path_text)
        nodes[node_id] = Node(
            node_id=node_id,
            title=str(title or ""),
            path_text=str(path_text or ""),
            domain=domain,
            grade=grade,
            semester=semester,
            chapter=chapter,
            node_type=node_type(title, domain),
            order=order,
        )

    prerequisite_of: dict[str, list[str]] = {}
    for prerequisite_id, successor_id in edge_rows:
        prerequisite_id, successor_id = str(prerequisite_id), str(successor_id)
        if prerequisite_id in nodes and successor_id in nodes:
            bucket = prerequisite_of.setdefault(successor_id, [])
            if prerequisite_id not in bucket:
                bucket.append(prerequisite_id)

    questions_by_node: dict[str, list[QuestionRef]] = {}
    for row in question_rows:
        question_id, node_id, difficulty = row[0], row[1], row[2]
        correct_letter = str(row[3] or "").strip().upper() if len(row) > 3 else ""
        node_id = str(node_id)
        if node_id not in nodes:
            continue
        questions_by_node.setdefault(node_id, []).append(
            QuestionRef(int(question_id), node_id, level_of(difficulty), correct_letter)
        )
    for refs in questions_by_node.values():
        refs.sort(key=lambda item: (item.level, item.question_id))

    nodes_by_grade: dict[tuple[int, str], list[str]] = {}
    for node in nodes.values():
        if node.grade and node.semester and questions_by_node.get(node.node_id):
            nodes_by_grade.setdefault((node.grade, node.semester), []).append(node.node_id)

    return Catalog(
        revision=str(revision),
        nodes=nodes,
        prerequisite_of={key: tuple(value) for key, value in prerequisite_of.items()},
        questions_by_node=questions_by_node,
        nodes_by_grade={key: sorted(value, key=lambda nid: nodes[nid].order) for key, value in nodes_by_grade.items()},
    )


def parse_chapter_no(chapter) -> int | None:
    """「第3章 一元一次方程」→ 3；读不出返回 None。

    章号只在**同一册内**比较：教材换版时跨册编号可能不连续，所以调用方
    一律按 (年级, 册次) 分组后再比章号，不做跨册推断。
    """
    match = _CHAPTER_RE.search(str(chapter or ""))
    if not match:
        return None
    try:
        value = int(match.group(1))
    except (TypeError, ValueError):
        return None
    return value if value >= 1 else None


def scope_nodes(catalog: Catalog, *, mode: str, grade: int, semester: str, topic_id: str | None,
                chapter_ceiling: int | None = None) -> list[str]:
    """Resolve the testable points for one round.

    ``topic`` never walks the successor direction (that would ask questions the
    student has not learned yet): it tests the point itself, else its nearest
    testable prerequisites, else its chapter siblings.

    ``chapter_ceiling``（册内章号）只在整册档生效：只保留「章号 ≤ 上限」的知识点。
    没有章名的节点在设了上限时**一律排除**（fail-closed）——「五四衔接章节」这类
    兜底节点不猜它属于哪一章，否则「只学到第3章」会被兜底节点绕过。
    """
    if mode == "topic":
        node = catalog.nodes.get(topic_id) if topic_id else None
        if node is None:
            return []
        if catalog.questions_by_node.get(node.node_id):
            return [node.node_id]
        found: list[str] = []
        seen: set[str] = set()
        queue = list(catalog.prerequisite_of.get(node.node_id, ()))
        while queue and len(found) < 4:
            current = queue.pop(0)
            if current in seen:
                continue
            seen.add(current)
            if catalog.questions_by_node.get(current):
                found.append(current)
            else:
                queue.extend(catalog.prerequisite_of.get(current, ()))
        if found:
            return found
        siblings = [
            nid for nid, candidate in catalog.nodes.items()
            if candidate.chapter and candidate.chapter == node.chapter and catalog.questions_by_node.get(nid)
        ]
        return sorted(siblings, key=lambda nid: catalog.nodes[nid].order)
    node_ids = list(catalog.nodes_by_grade.get((int(grade), str(semester)), ()))
    if chapter_ceiling is None:
        return node_ids
    try:
        ceiling = int(chapter_ceiling)
    except (TypeError, ValueError):
        return node_ids
    kept: list[str] = []
    for node_id in node_ids:
        number = parse_chapter_no(catalog.nodes[node_id].chapter)
        if number is None or number > ceiling:
            continue
        kept.append(node_id)
    return kept


def quick_targets(catalog: Catalog, node_ids: list[str], *, seed: str, wanted: int = 7) -> list[str]:
    """Pick 6-7 nodes spread across domains, deterministically by seed."""
    buckets: dict[str, list[str]] = {}
    for node_id in node_ids:
        node = catalog.nodes[node_id]
        buckets.setdefault(node.domain, []).append(node_id)
    for key, value in buckets.items():
        value.sort(key=lambda nid: (_hash_rank(seed, nid), catalog.nodes[nid].order))
    chosen: list[str] = []
    domain_order = [name for name in DOMAIN_ORDER if name in buckets]
    round_index = 0
    while len(chosen) < wanted and any(buckets[name] for name in domain_order):
        for name in domain_order:
            bucket = buckets[name]
            if not bucket:
                continue
            chosen.append(bucket.pop(0))
            if len(chosen) >= wanted:
                break
        round_index += 1
        if round_index > 64:
            break
    return chosen


def _question_pool(catalog: Catalog, node_ids, used: set[int], excluded: set[int], session_used: set[int]) -> list[QuestionRef]:
    refs: list[QuestionRef] = []
    for node_id in node_ids:
        for ref in catalog.questions_by_node.get(node_id, ()):
            if ref.question_id in excluded or ref.question_id in session_used:
                continue
            refs.append(ref)
    return refs


def _pick_question(catalog: Catalog, node_id: str, preferred_levels, *, used: set[int], excluded: set[int], seed: str) -> QuestionRef | None:
    fresh = [ref for ref in catalog.questions_by_node.get(node_id, ()) if ref.question_id not in excluded and ref.question_id not in used]
    # Never repeat a question inside one round; only relax the cross-round
    # exclusion (a student who saw this question in a previous diagnosis).
    refs = fresh or [ref for ref in catalog.questions_by_node.get(node_id, ()) if ref.question_id not in used]
    if not refs:
        return None
    for level in preferred_levels:
        tier = [ref for ref in refs if ref.level == level]
        if tier:
            tier.sort(key=lambda ref: (_hash_rank(seed, node_id, ref.question_id), ref.question_id))
            return tier[0]
    refs.sort(key=lambda ref: (abs(ref.level - 2), ref.question_id))
    return refs[0]


def replay_states(catalog: Catalog, history, params: Parameters = DEFAULT_PARAMS) -> dict[str, dict]:
    """Replay one round's answers into per-node BKT state.

    history items: {'question_id', 'answer' (A-D or None), 'assisted' (bool),
    'override' ('correct'|'wrong'|None)}. The node comes from the frozen label,
    never from the client.
    """
    by_question = {ref.question_id: ref for refs in catalog.questions_by_node.values() for ref in refs}
    states: dict[str, dict] = {}
    for item in history:
        try:
            question_id = int(item.get("question_id"))
        except (TypeError, ValueError):
            continue
        ref = by_question.get(question_id)
        if ref is None:
            continue
        verdict = _verdict(item, ref)
        if verdict is None:
            continue
        state = states.setdefault(ref.node_id, {
            "attempts": 0, "correct": 0, "mastery": params.prior, "trailing_correct": 0, "last_verdict": None,
        })
        state["attempts"] += 1
        if verdict == "correct":
            state["correct"] += 1
            state["trailing_correct"] += 1
        else:
            state["trailing_correct"] = 0
        state["mastery"] = update_probability(state["mastery"], verdict == "correct", params)
        state["last_verdict"] = verdict
    for state in states.values():
        state["status"] = status_of(state)
    return states


def _verdict(item, ref: QuestionRef) -> str | None:
    override = item.get("override")
    if override in ("correct", "wrong"):
        return override
    if item.get("assisted"):
        return "wrong"
    answer = str(item.get("answer") or "").strip().upper()
    expected = str(ref.correct_letter or "").strip().upper()
    if not answer or not expected:
        return None
    return "correct" if answer == expected else "wrong"


def status_of(state: dict) -> str:
    attempts = int(state.get("attempts") or 0)
    mastery = float(state.get("mastery") or 0.0)
    if attempts <= 0:
        return "unknown"
    if mastery >= STATUS_MASTERED and int(state.get("trailing_correct") or 0) >= 2:
        return "mastered"
    if mastery < STATUS_WEAK and attempts >= 2:
        return "weak"
    return "shaky"


def _preferred_levels(state: dict | None) -> tuple[int, ...]:
    if not state or not state.get("attempts"):
        return (2, 1, 3, 4, 5)
    if state.get("last_verdict") == "wrong":
        return (1, 2, 3, 4, 5)
    return (3, 2, 4, 1, 5)


def select_next(catalog: Catalog, *, node_ids, history, params: Parameters = DEFAULT_PARAMS,
                seed: str = "", excluded_ids: set[int] | None = None,
                limit: int = 18) -> tuple[QuestionRef | None, dict[str, dict], str]:
    """Return (next question, states, reason). Deterministic for identical input."""
    excluded = set(excluded_ids or ())
    states = replay_states(catalog, history, params)
    by_question = {ref.question_id: ref for refs in catalog.questions_by_node.values() for ref in refs}
    asked = sum(1 for item in history if item)
    if asked >= int(limit):
        return None, states, "limit_reached"
    session_used = set()
    for item in history:
        try:
            session_used.add(int(item.get("question_id")))
        except (TypeError, ValueError):
            pass

    targets = [nid for nid in node_ids if catalog.questions_by_node.get(nid)]
    if not targets:
        return None, states, "no_target"

    # 1) Confirm the point just answered before moving on (one probe question).
    last_node = None
    for item in reversed(history):
        try:
            question_id = int(item.get("question_id"))
        except (TypeError, ValueError):
            continue
        ref = by_question.get(question_id)
        if ref is not None:
            last_node = ref.node_id
            break
    if last_node:
        state = states.get(last_node)
        if state and state["status"] != "mastered" and state["attempts"] < min(3, MAX_ATTEMPTS_PER_NODE):
            ref = _pick_question(catalog, last_node, _preferred_levels(state), used=session_used, excluded=excluded, seed=seed)
            if ref:
                return ref, states, "probe_or_confirm"

    # 2) Untested target points (diagnose breadth before drilling).
    untested = [nid for nid in targets if states.get(nid, {}).get("attempts", 0) == 0]
    if untested:
        untested.sort(key=lambda nid: (_hash_rank(seed, nid), catalog.nodes[nid].order))
        for node_id in untested[:1]:
            ref = _pick_question(catalog, node_id, (2, 1, 3), used=session_used, excluded=excluded, seed=seed)
            if ref:
                return ref, states, "untested_target"

    # 2b) Any remaining point that still needs confirmation.
    for node_id in targets:
        state = states.get(node_id)
        if not state or state["status"] == "mastered":
            continue
        if state["attempts"] >= MAX_ATTEMPTS_PER_NODE:
            continue
        ref = _pick_question(catalog, node_id, _preferred_levels(state), used=session_used, excluded=excluded, seed=seed)
        if ref:
            return ref, states, "probe_or_confirm"

    # 3) One-hop prerequisite retest for measured weakness with an untested prerequisite.
    for node_id in targets:
        state = states.get(node_id)
        if not state or state["status"] != "weak":
            continue
        for prerequisite in catalog.prerequisite_of.get(node_id, ()):
            if not catalog.questions_by_node.get(prerequisite):
                continue
            if states.get(prerequisite, {}).get("attempts", 0):
                continue
            ref = _pick_question(catalog, prerequisite, (1, 2), used=session_used, excluded=excluded, seed=seed)
            if ref:
                return ref, states, "prerequisite_retest"

    # 4) Remaining untested targets (in case step 1 returned a used-up point).
    for node_id in untested:
        ref = _pick_question(catalog, node_id, (2, 1, 3), used=session_used, excluded=excluded, seed=seed)
        if ref:
            return ref, states, "untested_target"
    return None, states, "targets_done"


def summary_states(catalog: Catalog, *, node_ids=None, history, params: Parameters = DEFAULT_PARAMS) -> list[dict]:
    """Per-node final state. node_ids=None means every node actually answered
    (including prerequisite probes that are outside the declared targets)."""
    states = replay_states(catalog, history, params)
    if node_ids is None:
        node_ids = [node_id for node_id, state in states.items() if state["attempts"]]
    rows = []
    for node_id in node_ids:
        node = catalog.nodes.get(node_id)
        state = states.get(node_id)
        if node is None or not state:
            continue
        rows.append({
            "node_id": node_id,
            "title": node.title,
            "domain": node.domain,
            "chapter": node.chapter,
            "grade": node.grade,
            "semester": node.semester,
            "type": node.node_type,
            "attempts": state["attempts"],
            "correct": state["correct"],
            "mastery": round(float(state["mastery"]), 4),
            "status": state["status"],
        })
    return rows


def public_question(payload: dict, ref: QuestionRef, node: Node) -> dict:
    """Student-facing question payload: never carries the answer or explanation."""
    payload = payload or {}
    return {
        "question_id": ref.question_id,
        "node_id": ref.node_id,
        "node_title": node.title,
        "chapter": node.chapter,
        "domain": node.domain,
        "level": ref.level,
        "difficulty": payload.get("difficulty") or "standard",
        "content": payload.get("content") or "",
        "options": list(payload.get("options") or []),
        "images": list(payload.get("image_paths") or []),
    }


def pool_audit(catalog: Catalog) -> dict:
    nodes = [node for node in catalog.nodes.values() if catalog.questions_by_node.get(node.node_id)]
    counts = {node.node_id: len(catalog.questions_by_node[node.node_id]) for node in nodes}
    levels: dict[int, int] = {}
    for refs in catalog.questions_by_node.values():
        for ref in refs:
            levels[ref.level] = levels.get(ref.level, 0) + 1
    return {
        "revision": catalog.revision,
        "testable_nodes": len(nodes),
        "questions": sum(counts.values()),
        "nodes_with_1": sum(1 for value in counts.values() if value >= 1),
        "nodes_with_3": sum(1 for value in counts.values() if value >= 3),
        "nodes_with_5": sum(1 for value in counts.values() if value >= 5),
        "level_counts": {f"level_{key}": levels.get(key, 0) for key in range(1, 6)},
        "grades": {
            f"{grade}{semester}": len(ids)
            for (grade, semester), ids in sorted(catalog.nodes_by_grade.items())
        },
        "types": {
            name: sum(1 for node in nodes if node.node_type == name)
            for name in ("conceptual", "procedural", "reasoning", "application", "modeling")
        },
        "domains": {
            name: sum(1 for node in nodes if node.domain == name)
            for name in DOMAIN_ORDER
        },
    }