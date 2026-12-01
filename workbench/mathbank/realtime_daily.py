"""Per-question session BKT for the daily practice run (pilot, read-only pool).

The daily game run asks this module for its next question after every answer,
so the question sequence adapts to the student immediately instead of being
frozen into a package the night before. Mastery is session-level: it is derived
by deterministically replaying the student's own answer history through the
same closed-form BKT update used by the real-time diagnosis engine. The main
BKT ledger (``xkw_bkt_events`` / ``xkw_bkt_mastery``) is never written here.

Nothing in this module performs I/O. The caller (``main.py``) supplies the
frozen XKW catalog, the student's past answers and the run's own answers, so
identical input always yields the same next question.
"""
from __future__ import annotations

import json
import re
from collections import Counter

from mathbank.bkt_chapter_ceiling import location_above_ceiling
from mathbank.bkt_question_scope import build_scope_filter, node_in_scope
from mathbank.xkw_diagnosis import (
    Catalog,
    QuestionRef,
    _hash_rank,
    _pick_question,
    _preferred_levels,
    replay_states,
)

CONFIG_KEY = "realtime_daily"
# Scope of the pool a daily run may draw from:
#   current_book - only the student's own 年级+册次 (八年级上册 student => 八上 only).
#   through      - everything at or below that book (prerequisite review), the
#                  original pilot behaviour.
SCOPE_CURRENT_BOOK = "current_book"
SCOPE_THROUGH = "through"
SCOPE_CHOICES = (SCOPE_CURRENT_BOOK, SCOPE_THROUGH)
DEFAULT_SCOPE = SCOPE_CURRENT_BOOK
DEFAULT_TARGET = 30
DEFAULT_MAX_PER_NODE = 2
DEFAULT_WEAK_MAX_PER_NODE = 3
DEFAULT_HISTORY_DAYS = 21
DEFAULT_RECENT_DAYS = 21

_GRADE_TEXT = {"六": 6, "七": 7, "八": 8, "九": 9}
_INITIAL_GRADE = {"一": 7, "二": 8, "三": 9}


def grade_cap(grade_text: object) -> tuple[int, str]:
    """Map a free-form student grade label to the XKW ``(grade, semester)`` cap.

    ``初三上`` -> ``(9, '上')``; ``九年级上册`` -> ``(9, '上')``; ``预初上`` -> ``(6, '上')``.
    Unknown labels fall back to the highest supported grade so a missing profile
    never hides questions the student could otherwise see.
    """
    text = str(grade_text or "")
    semester = "下" if "下" in text else "上"
    if "预初" in text:
        return (6, semester)
    match = re.search(r"初([一二三])", text)
    if match:
        return (_INITIAL_GRADE[match.group(1)], semester)
    for ch, value in _GRADE_TEXT.items():
        if ch in text:
            return (value, semester)
    return (9, semester)


def normalize_scope(value: object) -> str:
    """Unknown/missing scope falls back to the current book (not prerequisite review)."""
    text = str(value or "").strip()
    return text if text in SCOPE_CHOICES else DEFAULT_SCOPE


def node_allowed(
    node, cap: tuple[int, str], *, scope: str = DEFAULT_SCOPE, ceiling: dict | None = None,
) -> bool:
    """A node is in scope when its confirmed Shanghai location matches the cap.

    ``current_book`` keeps only the student's own 年级+册次, so an 八年级上册
    student never gets 六年级/七年级 questions. ``through`` is the original
    pilot behaviour: any grade at or below the cap, for prerequisite review.
    The 「五四衔接」 fallback nodes carry grade 6 / term 上, so they only enter a
    current-book run for 六年级上册 students.

    ``ceiling`` 是老师在该生档案里设的 BKT 出题上限（可以高于档案年级：好学校
    的学生档案写八年级上册、实际已经在学八年级下册）。设了上限时，上界换成
    上限册 + 章号；下界不变——``current_book`` 仍从学生自己的册次起，``through``
    仍允许更低册次的前置复习。
    """
    if node is None or not node.grade:
        return False
    if isinstance(ceiling, dict):
        if location_above_ceiling(node.grade, node.semester, node.chapter, ceiling):
            return False
        if normalize_scope(scope) == SCOPE_THROUGH:
            return True
        cap_grade, cap_semester = cap
        floor = float(cap_grade) + (0.5 if cap_semester == "下" else 0.0)
        level = float(node.grade) + (0.5 if node.semester == "下" else 0.0)
        return level >= floor - 1e-9
    scope = normalize_scope(scope)
    cap_grade, cap_semester = cap
    if scope == SCOPE_THROUGH and node.grade < cap_grade:
        return True
    return node.grade == cap_grade and node.semester == cap_semester


def resolve_weak_nodes(catalog: Catalog, weak_nodes) -> list[str]:
    """Expand parent nodes to their testable descendants, keeping leaves as-is."""
    resolved: list[str] = []
    for raw in weak_nodes or []:
        node_id = str(raw or "").strip()
        if not node_id:
            continue
        node = catalog.nodes.get(node_id)
        if node is None:
            continue
        if catalog.questions_by_node.get(node_id):
            resolved.append(node_id)
            continue
        prefix = node.path_text.rstrip(" /")
        for candidate_id, candidate in catalog.nodes.items():
            if not catalog.questions_by_node.get(candidate_id):
                continue
            if candidate.path_text.startswith(prefix + " /"):
                resolved.append(candidate_id)
    return list(dict.fromkeys(resolved))


def history_from_attempts(attempts, *, run_id: str | None = None) -> list[dict]:
    """Turn recorded attempts into BKT replay items (initial attempts only).

    Review rounds re-answer a question the student already got wrong, so they
    would double-count the same evidence and are excluded.
    """
    items: list[dict] = []
    for attempt in attempts or []:
        if not isinstance(attempt, dict):
            continue
        if str(attempt.get("phase") or "initial") != "initial":
            continue
        if run_id is not None and str(attempt.get("run_id") or "") != str(run_id):
            continue
        try:
            question_id = int(attempt.get("question_id"))
        except (TypeError, ValueError):
            continue
        items.append({
            "question_id": question_id,
            "override": "correct" if attempt.get("correct") else "wrong",
        })
    return items


def _node_candidates(
    catalog: Catalog, cap: tuple[int, str], *, scope: str = DEFAULT_SCOPE,
    ceiling: dict | None = None,
) -> list[str]:
    return [
        node_id for node_id, node in catalog.nodes.items()
        if node_allowed(node, cap, scope=scope, ceiling=ceiling)
        and catalog.questions_by_node.get(node_id)
    ]


def select_next_question(
    catalog: Catalog,
    *,
    history,
    weak_nodes=(),
    used_ids=(),
    recent_ids=(),
    node_counts: Counter | dict | None = None,
    cap: tuple[int, str] = (9, "上"),
    seed: str = "",
    max_per_node: int = DEFAULT_MAX_PER_NODE,
    weak_max_per_node: int = DEFAULT_WEAK_MAX_PER_NODE,
    scope: str = DEFAULT_SCOPE,
    ceiling: dict | None = None,
    scope_include: dict | None = None,
) -> tuple[QuestionRef | None, dict[str, dict], str]:
    """Choose the next daily question: weak point first, then measured weakness.

    Priority: the teacher-marked weak point, other measured weak nodes, nodes
    whose last answer was wrong, untested nodes, shaky nodes, and finally any
    in-scope node under the per-node cap. ``used_ids`` (this run) is never
    relaxed; ``recent_ids`` (previous days) is relaxed only when the node would
    otherwise have no question left.

    ``scope`` decides the coverage pool: ``current_book`` (default) keeps the
    run inside the student's own 年级+册次, so an 八年级上册 student is never
    drilled on 六年级/七年级 questions; ``through`` restores the pilot's
    prerequisite review (any grade at or below the cap). A teacher-confirmed
    weak point from an earlier book is still served under ``current_book`` —
    the teacher explicitly asked for it — but only through the weak-point
    branch, never through coverage/retention picks.

    ``scope_include`` 是老师在学生档案里指定的「BKT 出题范围」（只出某几个
    章节 / 知识点）。设了范围就以范围为准：年级册次、章节上限都不再收窄它，
    连教师标记的薄弱点也必须在范围里；范围可选到比档案年级更高的册次。
    """
    scope = normalize_scope(scope)
    scope_filter = build_scope_filter(scope_include)
    states = replay_states(catalog, history)
    counts = Counter({str(key): int(value) for key, value in (node_counts or {}).items()})
    used = {int(value) for value in used_ids}
    recent = {int(value) for value in recent_ids}
    weak_set = set(resolve_weak_nodes(catalog, weak_nodes))
    if scope_filter is not None:
        # 白名单模式：范围就是全部约束，不再叠加档案年级/章节上限。
        candidates = [
            node_id for node_id, node in catalog.nodes.items()
            if catalog.questions_by_node.get(node_id)
            and node_in_scope(node, scope_filter)
        ]
        weak_candidates = sorted(
            node_id for node_id in weak_set
            if catalog.questions_by_node.get(node_id)
            and node_in_scope(catalog.nodes.get(node_id), scope_filter)
        )
    else:
        candidates = _node_candidates(catalog, cap, scope=scope, ceiling=ceiling)
        weak_candidates = sorted(
            node_id for node_id in weak_set
            if catalog.questions_by_node.get(node_id)
            and node_allowed(catalog.nodes.get(node_id), cap, scope=SCOPE_THROUGH, ceiling=ceiling)
        )
    if not candidates and not weak_candidates:
        return None, states, "scope_empty"
    candidate_set = set(candidates)
    weak_candidate_set = set(weak_candidates)

    def state_of(node_id: str) -> dict:
        return states.get(node_id) or {}

    def order(node_id: str) -> tuple[int, int]:
        return (_hash_rank(seed, node_id), catalog.nodes[node_id].order)

    def pick(node_id: str) -> QuestionRef | None:
        return _pick_question(
            catalog, node_id, _preferred_levels(state_of(node_id)),
            used=used, excluded=recent, seed=seed,
        )

    def try_pick(node_ids, *, limit_for, allowed=None) -> QuestionRef | None:
        allowed = candidate_set if allowed is None else allowed
        for node_id in node_ids:
            if node_id not in allowed:
                continue
            if counts[node_id] >= limit_for(node_id):
                continue
            ref = pick(node_id)
            if ref is not None:
                return ref
        return None

    def mastered(node_id: str) -> bool:
        return state_of(node_id).get("status") == "mastered"

    # 1) The teacher-confirmed weak point of this pilot. This branch may reach
    # an earlier book when the teacher marked it explicitly, but it is capped
    # by the same grade ceiling and never picks above it.
    marked = sorted(
        [node_id for node_id in weak_candidates if not mastered(node_id)],
        key=order,
    )
    ref = try_pick(marked, limit_for=lambda node_id: weak_max_per_node, allowed=weak_candidate_set)
    if ref is not None:
        return ref, states, "weak_point"

    # 2) Measured weakness from the student's own answers.
    measured_weak = sorted(
        [node_id for node_id in candidates
         if state_of(node_id).get("status") == "weak" and not mastered(node_id)],
        key=lambda node_id: (float(state_of(node_id).get("mastery") or 0.0), order(node_id)),
    )
    ref = try_pick(measured_weak, limit_for=lambda node_id: max_per_node)
    if ref is not None:
        return ref, states, "measured_weak"

    # 3) The node the student just got wrong (confirm before moving on).
    just_wrong = sorted(
        [node_id for node_id in candidates
         if state_of(node_id).get("last_verdict") == "wrong" and not mastered(node_id)],
        key=order,
    )
    ref = try_pick(just_wrong, limit_for=lambda node_id: max_per_node)
    if ref is not None:
        return ref, states, "retry_wrong_node"

    # 4) Untested nodes: daily practice still has to keep coverage broad.
    untested = sorted(
        [node_id for node_id in candidates if not state_of(node_id).get("attempts")],
        key=order,
    )
    ref = try_pick(untested, limit_for=lambda node_id: max_per_node)
    if ref is not None:
        return ref, states, "untested"

    # 5) Shaky nodes (some evidence, neither mastered nor measurably weak).
    shaky = sorted(
        [node_id for node_id in candidates
         if state_of(node_id).get("attempts") and not mastered(node_id)],
        key=order,
    )
    ref = try_pick(shaky, limit_for=lambda node_id: max_per_node)
    if ref is not None:
        return ref, states, "shaky"

    # 6) Spaced retention on mastered points, lowest mastery first.
    rest = sorted([node_id for node_id in candidates], key=order)
    ref = try_pick(rest, limit_for=lambda node_id: max_per_node)
    if ref is not None:
        return ref, states, "retention"
    return None, states, "pool_exhausted"


def state_snapshot(states: dict[str, dict], node_ids, catalog: Catalog) -> list[dict]:
    """Compact per-node BKT states for the run's audit trail."""
    rows = []
    for node_id in node_ids:
        node = catalog.nodes.get(node_id)
        state = states.get(node_id)
        if node is None or not state:
            continue
        rows.append({
            "node_id": node_id,
            "title": node.title,
            "chapter": node.chapter,
            "attempts": int(state.get("attempts") or 0),
            "correct": int(state.get("correct") or 0),
            "mastery": round(float(state.get("mastery") or 0.0), 4),
            "status": state.get("status") or "unknown",
        })
    return rows


def parse_config(extra_json: object) -> dict | None:
    """Return the enabled pilot config from ``students.extra_json``, else None."""
    try:
        extra = extra_json if isinstance(extra_json, dict) else json.loads(extra_json or "{}")
    except (TypeError, ValueError):
        return None
    if not isinstance(extra, dict):
        return None
    config = extra.get(CONFIG_KEY)
    if not isinstance(config, dict) or not config.get("enabled"):
        return None
    return config