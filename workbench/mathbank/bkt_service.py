"""Daily K12 Bayesian Knowledge Tracing and review-first practice drafts."""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
import threading
from collections import defaultdict

from sqlalchemy import and_, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from mathbank.question_payload import sanitize_question
from mathbank.database import (
    BKTAttemptEvent,
    BKTInferredState,
    BKTJobRun,
    BKTMasteryState,
    BKTParameter,
    BKTStudentSkillSetting,
    FixedDungeonAttempt,
    GameAttempt,
    K12Node,
    K12Edge,
    LabelCatalogVersion,
    PracticeDraft,
    PracticeDraftItem,
    Question,
    QuestionK12Label,
    Student,
    StudentK12PracticeConfig,
    StudentWeakPoint,
)
from mathbank.k12_shanghai_mapping import mapping_for_k12_node
from mathbank.bkt_chapter_ceiling import (
    ceiling_label,
    node_above_ceiling,
    read_ceiling_for_student,
    read_ceiling_from_extra,
)
from mathbank.bkt_question_scope import (
    build_scope_filter,
    k12_node_in_scope,
    read_scope_for_student,
    scope_label,
)
from mathbank.student_workflow import prune_student_practice_drafts
from mathbank.student_visibility import is_student_hidden


BEIJING = dt.timezone(dt.timedelta(hours=8), name="Asia/Shanghai")
DEFAULT_MODEL_VERSION = "pybkt-default-v1"
DEFAULT_PRIOR = 0.30
DEFAULT_LEARNS = 0.12
DEFAULT_GUESSES = 0.20
DEFAULT_SLIPS = 0.10
DEFAULT_FORGETS = 0.0
MIN_WEAK_ATTEMPTS = 3
WEAK_MASTERY_THRESHOLD = 0.40
INFERENCE_VERSION = "prerequisite-v1"
INFERENCE_MAX_DEPTH = 3
INFERENCE_DECAY = 0.60
INFERENCE_MIN_WEIGHT = 0.35
_JOB_LOCK = threading.Lock()
_HOMEWORK_WRONG_TABLE_READY = False
_HOMEWORK_WRONG_TABLE_WARNED = False


def beijing_now() -> dt.datetime:
    return dt.datetime.now(BEIJING)


def beijing_date() -> str:
    return beijing_now().date().isoformat()


def active_graph_version(db: Session) -> str:
    row = (
        db.query(LabelCatalogVersion)
        .filter_by(catalog_kind="k12_math")
        .order_by(LabelCatalogVersion.imported_at.desc(), LabelCatalogVersion.id.desc())
        .first()
    )
    return str(row.version if row else "")


def _confirmed_primary_labels(db: Session, graph_version: str) -> dict[int, str]:
    rows = (
        db.query(QuestionK12Label.question_id, QuestionK12Label.node_id)
        .join(K12Node, K12Node.id == QuestionK12Label.node_id)
        .filter(
            QuestionK12Label.status == "confirmed",
            QuestionK12Label.label_role == "primary_concept",
            K12Node.graph_version == graph_version,
            K12Node.node_type == "Concept",
        )
        .order_by(QuestionK12Label.question_id, QuestionK12Label.id.desc())
        .all()
    )
    return {int(question_id): str(node_id) for question_id, node_id in reversed(rows)}


def _attempt_rows(db: Session, *, student_ids: list[int] | None = None):
    game_query = db.query(GameAttempt).filter(
        GameAttempt.phase == "initial",
        GameAttempt.student_id.isnot(None),
        GameAttempt.question_id.isnot(None),
    )
    dungeon_query = db.query(FixedDungeonAttempt).filter(
        FixedDungeonAttempt.phase == "initial",
        FixedDungeonAttempt.student_id.isnot(None),
    )
    if student_ids is not None:
        game_query = game_query.filter(
            GameAttempt.student_id.in_(student_ids or [-1])
        )
        dungeon_query = dungeon_query.filter(
            FixedDungeonAttempt.student_id.in_(student_ids or [-1])
        )
    for row in game_query.order_by(GameAttempt.answered_at_ms, GameAttempt.id).yield_per(500):
        yield "game_attempts", str(row.id), row.student_id, row.question_id, bool(row.correct), int(row.answered_at_ms or 0)
    for row in dungeon_query.order_by(FixedDungeonAttempt.answered_at_ms, FixedDungeonAttempt.id).yield_per(500):
        yield "fixed_dungeon_attempts", str(row.id), row.student_id, row.question_id, bool(row.correct), int(row.answered_at_ms or 0)
    # 圣谱召唤师（2026-11-28）：召唤师里按学情出的题也计入 BKT 证据，来源独立成
    # 一类（summoner_attempts），错题复活（phase='review'）不重复计数。
    # 表由 mathbank.summoner_bkt 自愈创建；旧库/未部署该模块时按空处理。
    wanted_summoner = {int(value) for value in student_ids} if student_ids is not None else None
    try:
        summoner_rows = db.execute(text(
            "SELECT id, student_id, question_id, correct, answered_at_ms "
            "FROM summoner_practice_attempts "
            "WHERE phase='initial' AND question_id IS NOT NULL AND student_id IS NOT NULL "
            "ORDER BY answered_at_ms, id"
        ))
    except Exception:  # noqa: BLE001 - 表不存在时保持既有口径
        summoner_rows = []
    for row in summoner_rows:
        if wanted_summoner is not None and int(row[1]) not in wanted_summoner:
            continue
        yield "summoner_attempts", str(row[0]), int(row[1]), int(row[2]), bool(row[3]), int(row[4] or 0)


def _import_events(
    db: Session, graph_version: str, *, student_ids: list[int] | None = None
) -> int:
    labels = _confirmed_primary_labels(db, graph_version)
    wanted = {int(value) for value in student_ids} if student_ids is not None else None
    excluded = {
        (int(row.student_id), str(row.skill_id))
        for row in db.query(BKTStudentSkillSetting).filter_by(
            graph_version=graph_version, out_of_scope=True
        ).all()
    }
    added = 0
    for source, source_id, student_id, question_id, correct, answered_at_ms in _attempt_rows(
        db, student_ids=student_ids
    ):
        if wanted is not None and int(student_id) not in wanted:
            continue
        skill_id = labels.get(int(question_id))
        if not skill_id or (int(student_id), skill_id) in excluded:
            continue
        exists = db.query(BKTAttemptEvent.id).filter_by(
            source_table=source, source_attempt_id=source_id
        ).first()
        if exists:
            continue
        db.add(BKTAttemptEvent(
            source_table=source,
            source_attempt_id=source_id,
            student_id=int(student_id),
            question_id=int(question_id),
            skill_id=skill_id,
            graph_version=graph_version,
            correct=correct,
            answered_at_ms=answered_at_ms,
        ))
        added += 1
        if added % 300 == 0:
            db.flush()
    db.flush()
    return added


def record_homework_attempts(
    db: Session,
    *,
    submission_id: int,
    student_id: int,
    records: list[tuple[int, int, bool]],
    graph_version: str = "",
    answered_at_ms: int = 0,
) -> int:
    """Replace one homework submission's BKT evidence and rebuild the student state.

    The teacher corrects homework verdicts by hand, so the events are rebuilt from
    the current result instead of being appended once.  ``records`` holds
    ``(question_number, question_id, correct)`` tuples.
    """

    graph_version = graph_version or active_graph_version(db)
    if not graph_version or not records:
        return 0
    labels = _confirmed_primary_labels(db, graph_version)
    prefix = f"{int(submission_id)}:"
    db.query(BKTAttemptEvent).filter(
        BKTAttemptEvent.source_table == "homework_submissions",
        BKTAttemptEvent.source_attempt_id.like(prefix + "%"),
    ).delete(synchronize_session=False)
    added = 0
    for number, question_id, correct in records:
        skill_id = labels.get(int(question_id))
        if not skill_id:
            continue
        db.add(BKTAttemptEvent(
            source_table="homework_submissions",
            source_attempt_id=f"{prefix}{int(number)}",
            student_id=int(student_id),
            question_id=int(question_id),
            skill_id=skill_id,
            graph_version=graph_version,
            correct=bool(correct),
            answered_at_ms=int(answered_at_ms or 0),
        ))
        added += 1
    db.flush()
    # Pull any game attempts that have not been imported yet, so rebuilding the
    # student's states does not temporarily drop today's game evidence.
    _import_events(db, graph_version, student_ids=[int(student_id)])
    _rebuild_states(db, graph_version, student_ids=[int(student_id)])
    db.commit()
    return added


def remove_homework_attempts(db: Session, *, submission_id: int, student_id: int) -> None:
    """Withdraw only this submission's evidence, within the caller's transaction."""
    events = db.query(BKTAttemptEvent).filter(
        BKTAttemptEvent.source_table == "homework_submissions",
        BKTAttemptEvent.source_attempt_id.like(f"{int(submission_id)}:%"),
        BKTAttemptEvent.student_id == int(student_id),
    )
    versions = {version for version, in events.with_entities(BKTAttemptEvent.graph_version).distinct()}
    if not versions:
        return
    events.delete(synchronize_session=False)
    for version in sorted(versions):
        _rebuild_states(db, version, student_ids=[int(student_id)])


def _params_for(db: Session, skill_id: str, graph_version: str) -> BKTParameter:
    row = db.query(BKTParameter).filter_by(
        skill_id=skill_id, graph_version=graph_version
    ).order_by(BKTParameter.id.desc()).first()
    if row:
        return row
    row = BKTParameter(
        skill_id=skill_id,
        graph_version=graph_version,
        model_version=DEFAULT_MODEL_VERSION,
        prior=DEFAULT_PRIOR,
        learns=DEFAULT_LEARNS,
        guesses=DEFAULT_GUESSES,
        slips=DEFAULT_SLIPS,
        forgets=DEFAULT_FORGETS,
        training_source="shared_default",
    )
    db.add(row)
    db.flush()
    return row


def _update_mastery(prior: float, correct: bool, params: BKTParameter) -> float:
    guess = min(0.999, max(0.001, float(params.guesses)))
    slip = min(0.999, max(0.001, float(params.slips)))
    learn = min(1.0, max(0.0, float(params.learns)))
    forget = min(1.0, max(0.0, float(params.forgets)))
    prior = min(1.0, max(0.0, prior))
    if correct:
        numerator = prior * (1.0 - slip)
        denominator = numerator + (1.0 - prior) * guess
    else:
        numerator = prior * slip
        denominator = numerator + (1.0 - prior) * (1.0 - guess)
    posterior = numerator / denominator if denominator else prior
    after_learning = posterior + (1.0 - posterior) * learn
    return min(1.0, max(0.0, after_learning * (1.0 - forget)))


def _load_graph_relations(db: Session, graph_version: str) -> dict[str, list[str]]:
    """Return prerequisite Concept IDs keyed by each downstream Concept."""
    concept_ids = {
        str(row.id) for row in db.query(K12Node.id).filter_by(
            graph_version=graph_version, node_type="Concept"
        ).all()
    }
    adjacency: dict[str, list[str]] = defaultdict(list)
    for source_id, target_id in db.query(K12Edge.source_id, K12Edge.target_id).filter_by(
        graph_version=graph_version, relation="prerequisites_for"
    ).all():
        source_id, target_id = str(source_id), str(target_id)
        if source_id in concept_ids and target_id in concept_ids:
            adjacency[target_id].append(source_id)
    return adjacency


def _grade_number(value: str | None) -> int | None:
    text = str(value or "").strip()
    if "五四衔接" in text:
        return 6
    # Shanghai's "预初" is the sixth school year, immediately before 初一.
    if "预初" in text or "预备年级" in text:
        return 6

    numerals = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
                "六": 6, "七": 7, "八": 8, "九": 9}
    # 初一/初中一年级 are years 7–9; ordinary 一年级…九年级 (including
    # 小学五年级) already use the absolute school-year number.
    middle_match = re.search(r"初(?:中)?([一二三1-3])(?:年级)?", text)
    if middle_match:
        token = middle_match.group(1)
        level = int(token) if token.isdigit() else numerals[token]
        return level + 6

    match = re.search(r"([一二三四五六七八九1-9])年级", text)
    if not match:
        return None
    token = match.group(1)
    return int(token) if token.isdigit() else numerals[token]


def _school_date(value: str | dt.date | dt.datetime | None = None) -> dt.date:
    """Resolve a Beijing calendar date for semester-aware grade checks."""
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return dt.date.fromisoformat(value.strip()[:10])
        except ValueError:
            pass
    return dt.date.fromisoformat(beijing_date())


def _semester_for_date(value: str | dt.date | dt.datetime | None = None) -> str:
    """Return the Chinese school semester for a date.

    Autumn term (September–January) is 上册; spring/summer (February–August)
    is 下册.  The volume matters for BKT scope because a 八年级上册 student
    must not receive 八年级下册 content even though both are grade eight.
    """
    return "上册" if _school_date(value).month in {1, 9, 10, 11, 12} else "下册"


def _grade_level(value: str | None, *, as_of: str | dt.date | dt.datetime | None = None) -> float | None:
    """Return a comparable grade level where x.0 is 上册 and x.5 is 下册.

    A grade without an explicit volume is interpreted as the student's current
    semester when ``as_of`` is supplied.  Without a date it covers the whole
    school year (x.5), preserving the historical grade-only comparison.
    """
    text = str(value or "").strip()
    if not text:
        return None
    # The Shanghai five-four bridging nodes are managed as a whole grade-six
    # band, not as a specific semester.
    if "五四衔接" in text:
        return 6.0
    # 预初/预备年级：六上=6.0，六下=6.5，未标学期按整年
    if "预初" in text or "预备年级" in text:
        if "下" in text:
            return 6.5
        if "上" in text:
            return 6.0
        if as_of is not None and _semester_for_date(as_of) == "下册":
            return 6.5
        return 6.0
    level = _grade_number(text)
    if level is None:
        short = re.search(r"([一二三四五六七八九1-9])\s*([上下])(?:册|学期)?", text)
        if not short:
            return None
        token, volume = short.groups()
        level = int(token) if token.isdigit() else {
            "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
            "六": 6, "七": 7, "八": 8, "九": 9,
        }[token]
    else:
        volume = ""
        if "下册" in text or "下学期" in text:
            volume = "下"
        elif "上册" in text or "上学期" in text:
            volume = "上"
        else:
            short_volume = re.search(
                r"(?:年级|初[一二三1-3]|[一二三四五六七八九1-9])\s*([上下])\s*$",
                text,
            )
            if short_volume:
                volume = short_volume.group(1)
    if volume == "下":
        return float(level) + 0.5
    if volume == "上":
        return float(level)
    if as_of is not None:
        return float(level) + (0.5 if _semester_for_date(as_of) == "下册" else 0.0)
    return float(level) + 0.5


NODE_GRADE_RE = re.compile(r"^math_(\d)([ab])_")


def _grade_level_from_node_id(node_id: str) -> float | None:
    """从节点 id 推年级（math_9b_ → 9.5），映射表缺年级时的兜底。"""
    match = NODE_GRADE_RE.match(str(node_id or ""))
    if not match:
        return None
    grade = int(match.group(1))
    return grade + (0.5 if match.group(2).lower() == "b" else 0.0)


def _above_student_grade(
    student_grade: str | None,
    skill_id: str,
    *,
    as_of: str | dt.date | dt.datetime | None = None,
) -> bool:
    student_level = _grade_level(student_grade, as_of=as_of)
    mapping = mapping_for_k12_node(skill_id) or {}
    # Only the Shanghai chapter mapping decides the grade ceiling.  The K12
    # graph keeps the 人教 grade as its own metadata, but that grade must not
    # block a Shanghai student in front of the 上海 teaching order.
    chapter_level = _grade_level(str(mapping.get("grade") or ""), as_of=as_of)
    return (
        student_level is not None
        and chapter_level is not None
        and chapter_level > student_level + 1e-9
    )


def _mapped_grade_level(
    skill_id: str,
    *,
    as_of: str | dt.date | dt.datetime | None = None,
) -> float | None:
    """Return a node's Shanghai chapter level (x.0 上册, x.5 下册)."""

    mapping = mapping_for_k12_node(skill_id) or {}
    return _grade_level(str(mapping.get("grade") or ""), as_of=as_of)


QUESTION_SCOPE_LABEL_ROLES = ("primary_concept", "supporting_concept", "skill")
QUESTION_SCOPE_CHUNK = 400


def _question_label_scope(
    db: Session,
    question_ids,
    *,
    as_of: str | dt.date | dt.datetime | None = None,
    cache: dict[int, list[dict]] | None = None,
) -> dict[int, list[dict]]:
    """Return every confirmed K12 label that contributes to a question's scope.

    BKT previously checked only the selected primary Concept.  A question can
    carry a supporting Concept or Skill from a later grade, so the whole
    confirmed label set must be considered before a question is shown.
    """
    requested = []
    for value in question_ids or []:
        try:
            question_id = int(value)
        except (TypeError, ValueError):
            continue
        if question_id > 0:
            requested.append(question_id)
    ids = sorted(set(requested))
    labels_by_question: dict[int, list[dict]] = {}
    pending: list[int] = []
    for question_id in ids:
        if cache is not None and question_id in cache:
            labels_by_question[question_id] = cache[question_id]
        else:
            pending.append(question_id)
    for start in range(0, len(pending), QUESTION_SCOPE_CHUNK):
        chunk = pending[start:start + QUESTION_SCOPE_CHUNK]
        rows = db.query(
            QuestionK12Label.question_id,
            QuestionK12Label.label_role,
            K12Node.id,
            K12Node.name,
            K12Node.grade,
            K12Node.node_type,
        ).join(
            K12Node, K12Node.id == QuestionK12Label.node_id,
        ).filter(
            QuestionK12Label.question_id.in_(chunk),
            QuestionK12Label.status == "confirmed",
            K12Node.node_type.in_(["Concept", "Skill"]),
        ).all()
        chunk_labels: dict[int, list[dict]] = defaultdict(list)
        seen: set[tuple[int, str, str]] = set()
        for question_id, role, node_id, node_name, node_grade, node_type in rows:
            role_text = str(role or "")
            node_key = str(node_id or "")
            if role_text not in QUESTION_SCOPE_LABEL_ROLES:
                continue
            key = (int(question_id), role_text, node_key)
            if key in seen:
                continue
            seen.add(key)
            mapping = mapping_for_k12_node(node_key) or {}
            grade = str(mapping.get("grade") or "")
            chunk_labels[int(question_id)].append({
                "node_id": node_key,
                "name": str(node_name or ""),
                "role": role_text,
                "node_type": str(node_type or ""),
                "grade": grade,
                "chapter": str(mapping.get("chapter_title") or ""),
                "level": _grade_level(grade, as_of=as_of),
            })
        for question_id in chunk:
            row_labels = chunk_labels.get(question_id, [])
            labels_by_question[question_id] = row_labels
            if cache is not None:
                cache[question_id] = row_labels
    return labels_by_question


def _question_grade_scope(
    db: Session,
    question_ids,
    student_grade: str | None,
    *,
    as_of: str | dt.date | dt.datetime | None = None,
    label_cache: dict[int, list[dict]] | None = None,
    ceiling: dict | None = None,
    scope: dict | None = None,
) -> dict[int, dict]:
    """Audit candidate questions against the student's whole-grade ceiling.

    ``above_grade`` is true when *any* confirmed primary Concept, supporting
    Concept, or Skill is mapped above the student's current grade/volume.

    ``ceiling`` 是老师在学生档案里设的 BKT 章节上限（``bkt_chapter_ceiling``）。
    设了上限就以它为准：同一册比较章号，高于上限册或高于上限章都算超限。

    ``scope`` 是老师指定的「BKT 出题范围」（``bkt_question_scope``）。设了范围
    就以范围为准（不再看年级与上限）：任一已确认标签不在范围章节内即整题排除。
    """
    ids = []
    for value in question_ids or []:
        try:
            question_id = int(value)
        except (TypeError, ValueError):
            continue
        if question_id > 0:
            ids.append(question_id)
    ids = sorted(set(ids))
    if not ids:
        return {}
    labels_by_question = _question_label_scope(
        db, ids, as_of=as_of, cache=label_cache
    )
    student_level = _grade_level(student_grade, as_of=as_of)
    ceiling_active = isinstance(ceiling, dict)
    scope_filter = build_scope_filter(scope)
    scope_active = scope_filter is not None
    result: dict[int, dict] = {}
    for question_id in ids:
        labels = labels_by_question.get(question_id) or []
        if scope_active:
            above = [
                label for label in labels
                if not k12_node_in_scope(label.get("node_id"), scope_filter)
            ]
        elif ceiling_active:
            above = [
                label for label in labels
                if node_above_ceiling(label.get("node_id"), ceiling)
            ]
        else:
            above = [
                label for label in labels
                if label.get("level") is not None
                and student_level is not None
                and float(label["level"]) > student_level + 1e-9
            ]
        levels = [
            float(label["level"]) for label in labels
            if label.get("level") is not None
        ]
        result[question_id] = {
            "question_id": question_id,
            "student_level": student_level,
            "ceiling": ceiling if ceiling_active else None,
            "bkt_scope": scope if scope_active else None,
            "auditable": bool(labels) and (
                student_level is not None or ceiling_active or scope_active
            ),
            "max_label_level": max(levels) if levels else None,
            "above_grade": bool(above),
            "labels": labels,
            "above_labels": above,
        }
    return result


def _question_ids_above_student_grade(
    db: Session,
    question_ids,
    student_grade: str | None,
    *,
    as_of: str | dt.date | dt.datetime | None = None,
    label_cache: dict[int, list[dict]] | None = None,
    ceiling: dict | None = None,
    scope: dict | None = None,
) -> set[int]:
    audit = _question_grade_scope(
        db, question_ids, student_grade, as_of=as_of, label_cache=label_cache,
        ceiling=ceiling, scope=scope,
    )
    return {
        question_id for question_id, item in audit.items()
        if item.get("above_grade")
    }


def _label_scope_text(label: dict) -> str:
    """「九年级上册 · 第27章 二次函数」这类可读的册次/章节说明。"""

    grade = str(label.get("grade") or "")
    chapter = str(label.get("chapter") or "")
    if grade and chapter and chapter not in grade:
        return f"{grade} · {chapter}"
    return grade or chapter


def _grade_scope_violation_detail(scope: dict[int, dict], *, limit: int = 5) -> str:
    """Build a compact, teacher-readable description of filtered questions."""
    parts = []
    for question_id in sorted(scope):
        item = scope[question_id]
        if not item.get("above_grade"):
            continue
        labels = "、".join(
            f"{label['name']}（{_label_scope_text(label)}）"
            for label in item.get("above_labels") or []
        )
        parts.append(f"#{question_id} {labels}".strip())
        if len(parts) >= limit:
            break
    return "；".join(parts)


def _ancestor_paths(skill_id: str, prerequisites: dict[str, list[str]]) -> list[list[str]]:
    """Walk prerequisite edges backward from a downstream Concept, bounded and cycle-safe."""
    paths: list[list[str]] = []
    queue = [(skill_id, [skill_id])]
    found_cycle = False
    while queue:
        current, path = queue.pop(0)
        depth = len(path) - 1
        if depth >= INFERENCE_MAX_DEPTH:
            continue
        for prerequisite in prerequisites.get(current, []):
            if prerequisite in path:
                found_cycle = True
                continue
            next_path = [prerequisite, *path]
            paths.append(next_path)
            queue.append((prerequisite, next_path))
    if found_cycle:
        logging.getLogger(__name__).warning("BKT prerequisite cycle truncated for %s", skill_id)
    return paths


def _build_inferred_states(
    db: Session, graph_version: str, direct_states: list[dict], settings: list[BKTStudentSkillSetting],
    *, as_of: str | dt.date | dt.datetime | None = None,
    student_ids: list[int] | None = None,
) -> list[dict]:
    excluded = {
        (int(row.student_id), str(row.skill_id))
        for row in settings if row.out_of_scope
    }
    prerequisites = _load_graph_relations(db, graph_version)
    node_ids = set(prerequisites)
    node_ids.update(node_id for parents in prerequisites.values() for node_id in parents)
    node_names = {
        str(row.id): str(row.name)
        for row in db.query(K12Node.id, K12Node.name).filter(
            K12Node.graph_version == graph_version, K12Node.id.in_(node_ids or {"__none__"})
        ).all()
    }
    candidates: dict[tuple[int, str, str], dict[str, dict]] = defaultdict(dict)
    student_profiles = {
        int(row.id): (str(row.grade or ""), read_ceiling_from_extra(row.extra_json))
        for row in db.query(Student.id, Student.grade, Student.extra_json).filter(
            Student.id.in_({int(state["student_id"]) for state in direct_states} or {-1})
        ).all()
    }

    def above_scope(student_id: int, node_id: str) -> bool:
        grade_text, ceiling = student_profiles.get(student_id, ("", None))
        if ceiling is not None:
            return node_above_ceiling(node_id, ceiling)
        return _above_student_grade(grade_text, node_id, as_of=as_of)

    for direct in direct_states:
        if direct.get("actual_attempt_count", direct["attempt_count"]) < MIN_WEAK_ATTEMPTS:
            continue
        student_id = int(direct["student_id"])
        source_id = str(direct["skill_id"])
        if (student_id, source_id) in excluded or above_scope(student_id, source_id):
            continue
        for path in _ancestor_paths(source_id, prerequisites):
            target_id = path[0]
            if (student_id, target_id) in excluded or above_scope(student_id, target_id):
                continue
            depth = len(path) - 1
            weight = INFERENCE_DECAY ** max(0, depth - 1)
            if weight < INFERENCE_MIN_WEIGHT:
                continue
            params = _params_for(db, target_id, graph_version)
            actual_mastery = float(direct.get("inference_mastery_probability", direct["mastery_probability"]))
            inferred = float(params.prior) + (
                actual_mastery - float(params.prior)
            ) * weight
            key = (student_id, target_id, params.model_version)
            candidate = {
                "student_id": student_id,
                "skill_id": target_id,
                "graph_version": graph_version,
                "model_version": params.model_version,
                "inference_version": INFERENCE_VERSION,
                "inferred_mastery_probability": inferred,
                "evidence_weight": weight,
                "evidence_source": "prerequisite_path",
                "relation_path": path,
                "source_skill_ids": [source_id],
                "name": node_names.get(target_id, target_id),
                "state_kind": "inferred",
                "mastery_probability": inferred,
                "attempt_count": 0,
                "correct_count": 0,
                "last_answered_at_ms": int(direct["last_answered_at_ms"] or 0),
            }
            previous = candidates[key].get(source_id)
            if previous is None or weight > previous["evidence_weight"] or (
                weight == previous["evidence_weight"]
                and inferred < previous["inferred_mastery_probability"]
            ):
                candidates[key][source_id] = candidate

    rows = []
    for evidence in candidates.values():
        evidence_rows = list(evidence.values())
        ordered = sorted(evidence_rows, key=lambda row: row["inferred_mastery_probability"])
        total_weight = sum(row["evidence_weight"] for row in ordered)
        midpoint = total_weight / 2
        cumulative = 0.0
        inferred_value = ordered[-1]["inferred_mastery_probability"]
        for row in ordered:
            cumulative += row["evidence_weight"]
            if cumulative >= midpoint:
                inferred_value = row["inferred_mastery_probability"]
                break
        representative = max(evidence_rows, key=lambda row: (row["evidence_weight"], -row["inferred_mastery_probability"]))
        rows.append({
            **representative,
            "inferred_mastery_probability": inferred_value,
            "mastery_probability": inferred_value,
            "evidence_count": len(evidence_rows),
            "evidence_weight": min(1.0, total_weight),
            "source_skill_ids": sorted(row["source_skill_ids"][0] for row in evidence_rows),
        })
    inferred_query = db.query(BKTInferredState).filter_by(
        graph_version=graph_version, inference_version=INFERENCE_VERSION
    )
    if student_ids is not None:
        inferred_query = inferred_query.filter(
            BKTInferredState.student_id.in_([int(value) for value in student_ids] or [-1])
        )
    inferred_query.delete(synchronize_session=False)
    db.flush()
    if rows:
        db.bulk_insert_mappings(BKTInferredState, [{
            "student_id": row["student_id"],
            "skill_id": row["skill_id"],
            "graph_version": graph_version,
            "model_version": row["model_version"],
            "inference_version": INFERENCE_VERSION,
            "inferred_mastery_probability": row["inferred_mastery_probability"],
            "evidence_count": row["evidence_count"],
            "evidence_weight": row["evidence_weight"],
            "evidence_source": row["evidence_source"],
            "relation_path_json": json.dumps(row["relation_path"], ensure_ascii=False),
            "source_skill_ids_json": json.dumps(row["source_skill_ids"], ensure_ascii=False),
        } for row in rows])
    db.flush()
    return rows


def _rebuild_states(
    db: Session, graph_version: str,
    *, as_of: str | dt.date | dt.datetime | None = None,
    student_ids: list[int] | None = None,
) -> list[dict]:
    wanted = [int(value) for value in student_ids] if student_ids is not None else None
    settings_query = db.query(BKTStudentSkillSetting).filter_by(graph_version=graph_version)
    if wanted is not None:
        settings_query = settings_query.filter(
            BKTStudentSkillSetting.student_id.in_(wanted or [-1])
        )
    settings = settings_query.all()
    now_ms = int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000) + 1
    for setting in settings:
        if setting.confirmed_weak and not setting.out_of_scope and setting.calibration_started_at_ms is None:
            setting.calibration_prior = 0.15
            setting.calibration_started_at_ms = now_ms
            setting.calibration_attempt_count = 0
            setting.calibration_active = True
            setting.calibration_source = "legacy_conversion"
    db.flush()
    settings_by_key = {(int(row.student_id), str(row.skill_id)): row for row in settings}
    excluded = {
        (int(row.student_id), str(row.skill_id))
        for row in settings if row.out_of_scope
    }
    events_query = db.query(BKTAttemptEvent).filter(
        BKTAttemptEvent.graph_version == graph_version,
        BKTAttemptEvent.student_id.isnot(None),
    )
    if wanted is not None:
        events_query = events_query.filter(
            BKTAttemptEvent.student_id.in_(wanted or [-1])
        )
    events = events_query.order_by(
        BKTAttemptEvent.student_id,
        BKTAttemptEvent.skill_id,
        BKTAttemptEvent.answered_at_ms,
        BKTAttemptEvent.id,
    ).all()
    groups: dict[tuple[int, str], list[BKTAttemptEvent]] = defaultdict(list)
    for event in events:
        key = (int(event.student_id), event.skill_id)
        if key not in excluded:
            groups[key].append(event)
    states = []
    for (student_id, skill_id), history in groups.items():
        params = _params_for(db, skill_id, graph_version)
        setting = settings_by_key.get((student_id, skill_id))
        calibration_started = int(setting.calibration_started_at_ms or 0) if setting else 0
        calibrated = bool(setting and calibration_started and setting.calibration_prior is not None)
        calibration_history = [event for event in history if int(event.answered_at_ms or 0) > calibration_started] if calibrated else history
        mastery = float(setting.calibration_prior if calibrated else params.prior)
        inference_mastery = float(params.prior)
        correct_count = 0
        for event in history:
            inference_mastery = _update_mastery(inference_mastery, bool(event.correct), params)
        for event in calibration_history:
            mastery = _update_mastery(mastery, bool(event.correct), params)
            correct_count += int(bool(event.correct))
        if calibrated:
            setting.calibration_attempt_count = len(calibration_history)
            if setting.calibration_active and len(calibration_history) >= MIN_WEAK_ATTEMPTS and mastery >= WEAK_MASTERY_THRESHOLD:
                setting.calibration_active = False
                setting.confirmed_weak = False
        states.append({
            "student_id": student_id,
            "skill_id": skill_id,
            "graph_version": graph_version,
            "model_version": params.model_version,
            "mastery_probability": mastery,
            "direct_mastery_probability": mastery,
            "inference_mastery_probability": inference_mastery,
            "actual_attempt_count": len(history),
            "calibration_active": bool(setting and setting.calibration_active),
            "calibration_attempt_count": len(calibration_history) if calibrated else len(history),
            "calibration_started_at_ms": calibration_started or None,
            "calibration_source": setting.calibration_source if calibrated else "",
            "direct_attempt_count": len(history),
            "direct_correct_count": correct_count,
            "state_kind": "direct",
            "attempt_count": len(calibration_history) if calibrated else len(history),
            "correct_count": correct_count,
            "last_answered_at_ms": int(history[-1].answered_at_ms or 0),
        })
    for setting in settings:
        if setting.out_of_scope:
            continue
        key = (int(setting.student_id), str(setting.skill_id))
        if key in groups and not setting.calibration_started_at_ms:
            continue
        if key in groups:
            continue
        params = _params_for(db, setting.skill_id, graph_version)
        if setting.calibration_started_at_ms and setting.calibration_prior is not None:
            prior = float(setting.calibration_prior)
            active = bool(setting.calibration_active)
        else:
            prior = float(params.prior)
            active = False
        states.append({
            "student_id": key[0],
            "skill_id": key[1],
            "graph_version": graph_version,
            "model_version": params.model_version,
            "mastery_probability": prior,
            "direct_mastery_probability": prior,
            "inference_mastery_probability": float(params.prior),
            "actual_attempt_count": 0,
            "calibration_active": active,
            "calibration_attempt_count": 0,
            "calibration_started_at_ms": setting.calibration_started_at_ms,
            "calibration_source": setting.calibration_source or "",
            "direct_attempt_count": 0,
            "direct_correct_count": 0,
            "state_kind": "direct",
            "attempt_count": 0,
            "correct_count": 0,
            "last_answered_at_ms": 0,
        })
    mastery_query = db.query(BKTMasteryState).filter_by(graph_version=graph_version)
    if wanted is not None:
        mastery_query = mastery_query.filter(
            BKTMasteryState.student_id.in_(wanted or [-1])
        )
    mastery_query.delete(synchronize_session=False)
    db.flush()
    if states:
        db.bulk_insert_mappings(BKTMasteryState, states)
    db.flush()
    inferred_states = _build_inferred_states(
        db, graph_version, states, settings, as_of=as_of, student_ids=wanted
    )
    return [*states, *inferred_states]


def _insert_bkt_suggestion(db: Session, state: dict, node_name: str) -> bool:
    existing = db.query(StudentWeakPoint.id).filter(
        StudentWeakPoint.student_id == state["student_id"],
        StudentWeakPoint.source_system == "k12",
        StudentWeakPoint.k12_node_id == state["skill_id"],
        StudentWeakPoint.source == "bkt",
    ).first()
    if existing:
        return False
    db.add(StudentWeakPoint(
        student_id=state["student_id"],
        original_tag=node_name,
        point_id=state["skill_id"],
        point_path=node_name,
        source_system="k12",
        k12_node_id=state["skill_id"],
        source="bkt",
        status="pending",
        confidence=0,
        notes=(
            f"BKT 自动建议，待教师确认。掌握概率 {state['mastery_probability']:.1%}；"
            + (
                f"图谱前置推断，证据权重 {state['evidence_weight']:.2f}，"
                f"路径 {' → '.join(state.get('relation_path') or [])}；"
                if state.get("state_kind") == "inferred" else
                f"有效首次作答 {state['attempt_count']} 次，正确 {state['correct_count']} 次；"
            )
            + f"图谱 {state['graph_version']}，模型 {state['model_version']}。"
        ),
    ))
    return True


def _practice_config(db: Session, student_id: int) -> dict:
    row = db.query(StudentK12PracticeConfig).filter_by(student_id=student_id).first()
    try:
        saved = json.loads(row.config_json or "{}") if row else {}
    except (TypeError, ValueError):
        saved = {}
    config = {
        "count": 30,
        # 每日题包默认 25 分钟限时；学生明确保存 0 时才表示不限时。
        # 缺少此默认值时 BKT 自动草稿会把每日轮次误发成不限时，学生页因此不显示倒计时。
        "time_limit_minutes": 25,
        "question_types": ["single_choice"],
        "difficulties": ["level_1", "level_2", "level_3", "level_4", "level_5"],
        "difficulty_counts": {},
        "difficulty_ratios": {},
        "allow_repeat": False,
    }
    config.update(saved if isinstance(saved, dict) else {})
    try:
        config["count"] = min(100, max(1, int(config.get("count", 30))))
    except (TypeError, ValueError):
        config["count"] = 30
    try:
        config["time_limit_minutes"] = max(0, min(1440, int(config.get("time_limit_minutes", 25))))
    except (TypeError, ValueError):
        config["time_limit_minutes"] = 25
    config["question_types"] = [str(x) for x in config.get("question_types", ["single_choice"]) if str(x)] or ["single_choice"]
    config["difficulties"] = [str(x) for x in config.get("difficulties", []) if str(x)]
    return config


RECENT_ATTEMPT_CHUNK = 400


def _recent_question_ids_legacy(db: Session, student_id: int, date_from: str) -> set[int]:
    """旧口径（仅保留用于对照/回退）：草稿里出现过就算。"""
    drafts = db.query(PracticeDraft).filter(
        PracticeDraft.student_id == student_id,
        PracticeDraft.practice_date >= date_from,
    ).all()
    excluded = set()
    for draft in drafts:
        try:
            conf = json.loads(draft.config_json or "{}")
        except (TypeError, ValueError):
            conf = {}
        if conf.get("scope_system") == "k12":
            try:
                excluded.update(int(value) for value in json.loads(draft.question_ids_json or "[]"))
            except (TypeError, ValueError):
                pass
    return excluded


def _recent_question_ids(db: Session, student_id: int, date_from: str) -> set[int]:
    """近窗口内“既生成过、又真的作答过”的题，才需要避让。

    只出题不作答的草稿不占用题位：学生没做，理应可以再出一次。
    昨日错题由 `_yesterday_wrong_question_ids` 单独注入，不经过本函数，
    因此“错题自动进入第二天的 BKT 包”不受影响。
    """
    drafts = db.query(PracticeDraft).filter(
        PracticeDraft.student_id == student_id,
        PracticeDraft.practice_date >= date_from,
    ).all()
    drafted: set[int] = set()
    for draft in drafts:
        try:
            conf = json.loads(draft.config_json or "{}")
        except (TypeError, ValueError):
            conf = {}
        if conf.get("scope_system") != "k12":
            continue
        try:
            drafted.update(int(value) for value in json.loads(draft.question_ids_json or "[]"))
        except (TypeError, ValueError):
            continue
    if not drafted:
        return set()

    try:
        cutoff_ms = int(
            dt.datetime.combine(dt.date.fromisoformat(date_from), dt.time.min).timestamp() * 1000
        )
    except (TypeError, ValueError):
        return set()

    answered: set[int] = set()
    ordered = sorted(drafted)
    for start in range(0, len(ordered), RECENT_ATTEMPT_CHUNK):
        chunk = ordered[start:start + RECENT_ATTEMPT_CHUNK]
        rows = db.query(BKTAttemptEvent.question_id).filter(
            BKTAttemptEvent.student_id == student_id,
            BKTAttemptEvent.question_id.in_(chunk),
            BKTAttemptEvent.answered_at_ms >= cutoff_ms,
        ).distinct().all()
        answered.update(int(row[0]) for row in rows if row[0] is not None)
    return drafted & answered


def _yesterday_homework_wrong_question_ids(
    db: Session, student_id: int, date_text: str
) -> list[int]:
    """Return bank questions the teacher marked wrong on yesterday's homework.

    The teacher grades the image homework sheet in the evening, so the wrong
    answers only become available after the package had already been frozen.
    The next 10:00 preview replays them first, before any other candidate.
    ``HomeworkWrongEntry.submitted_at`` stores the upload time, so the Beijing
    calendar day is the day the sheet was submitted.
    """
    try:
        target = dt.date.fromisoformat(str(date_text))
    except (TypeError, ValueError):
        return []
    yesterday = target - dt.timedelta(days=1)
    start = dt.datetime.combine(
        yesterday, dt.time.min, tzinfo=BEIJING
    ).astimezone(dt.timezone.utc).replace(tzinfo=None)
    end = start + dt.timedelta(days=1)
    # Imported lazily: homework_service calls back into this module when the
    # teacher finishes grading, so a module-level import would be circular.
    from mathbank.homework_service import HomeworkWrongEntry, ensure_table

    global _HOMEWORK_WRONG_TABLE_READY, _HOMEWORK_WRONG_TABLE_WARNED
    if not _HOMEWORK_WRONG_TABLE_READY:
        try:
            ensure_table()
            _HOMEWORK_WRONG_TABLE_READY = True
        except Exception:
            if not _HOMEWORK_WRONG_TABLE_WARNED:
                _HOMEWORK_WRONG_TABLE_WARNED = True
                logging.getLogger(__name__).exception(
                    "作业错题表不可用，昨日的图片批改错题暂不进入 BKT 题包"
                )
            return []

    rows = (
        db.query(HomeworkWrongEntry.question_id)
        .filter(
            HomeworkWrongEntry.student_id == int(student_id),
            HomeworkWrongEntry.question_id > 0,
            HomeworkWrongEntry.submitted_at >= start,
            HomeworkWrongEntry.submitted_at < end,
        )
        .order_by(
            HomeworkWrongEntry.submitted_at.asc(), HomeworkWrongEntry.id.asc()
        )
        .all()
    )
    result: list[int] = []
    seen: set[int] = set()
    for (raw_id,) in rows:
        try:
            question_id = int(raw_id)
        except (TypeError, ValueError):
            continue
        if question_id > 0 and question_id not in seen:
            seen.add(question_id)
            result.append(question_id)
    return result


def _yesterday_wrong_question_ids(db: Session, student_id: int, date_text: str) -> list[int]:
    """Return yesterday's mistakes: image-graded homework first, then game wrongs."""
    from mathbank.student_workflow import analytics_for_student

    student = db.query(Student).filter_by(id=student_id).first()
    if student is None:
        return []
    result = _yesterday_homework_wrong_question_ids(db, student_id, date_text)
    seen = set(result)
    analytics = analytics_for_student(db, student, practice_date=date_text)
    groups = analytics.get("wrong_question_groups")
    yesterday = groups.get("yesterday", []) if isinstance(groups, dict) else []
    for item in yesterday:
        question = item.get("question") if isinstance(item, dict) else None
        raw_id = question.get("source_question_id") if isinstance(question, dict) else None
        try:
            question_id = int(raw_id)
        except (TypeError, ValueError):
            continue
        if question_id not in seen:
            seen.add(question_id)
            result.append(question_id)
    return result


SHANGHAI_SOURCE_KEYWORD = "上海"


def is_shanghai_question(question) -> bool:
    """上海真题判定：题目来源写明「上海」即为上海题。

    与讲义侧 `handout/src/handout/db.py` 的 `is_shanghai` 口径一致，只看
    `Question.source`。不能用 `question_shanghai_placements`：那是「题目落位到
    上海教材哪一节」，绝大多数题都有落位，用它等于没有区分。
    """
    return SHANGHAI_SOURCE_KEYWORD in str(getattr(question, "source", "") or "")


def _generate_daily_draft(
    db: Session, student: Student, states: list[dict], graph_version: str, date_text: str,
    *, replace_automatic_draft: bool = False, target_question_count: int | None = None,
    grade_label_cache: dict[int, list[dict]] | None = None,
    manual_scope_node_ids: list[str] | None = None,
    config_override: dict | None = None,
    selection_source: str = "bkt_daily",
    title_override: str | None = None,
    replace_manual_draft: bool = False,
    return_draft: bool = False,
) -> bool | PracticeDraft:
    manual_mode = manual_scope_node_ids is not None
    manual_scope = list(dict.fromkeys(
        str(value).strip() for value in (manual_scope_node_ids or [])
        if str(value).strip()
    ))
    title = title_override or f"{student.name}的 BKT K12 练习"
    todays_drafts = db.query(PracticeDraft).filter_by(
        student_id=student.id, practice_date=date_text
    ).filter(PracticeDraft.status.in_(["draft", "reviewed", "published"])).all()
    all_todays_drafts = db.query(PracticeDraft).filter_by(
        student_id=student.id, practice_date=date_text
    ).all()
    next_version = max((int(row.version or 0) for row in all_todays_drafts), default=0) + 1
    for existing in todays_drafts:
        try:
            existing_config = json.loads(existing.config_json or "{}")
        except (TypeError, ValueError):
            existing_config = {}
        if existing_config.get("scope_system") == "k12":
            # A published/reviewed automatic draft can become unusable when
            # one of its source questions is deleted.  Treat that draft as
            # stale so the daily run regenerates it for the student instead
            # of reusing a short package and failing the quality gate.
            try:
                existing_ids = json.loads(existing.question_ids_json or "[]")
            except (TypeError, ValueError):
                existing_ids = []
            try:
                existing_ids = [int(value) for value in existing_ids]
            except (TypeError, ValueError):
                existing_ids = []
            if existing_ids:
                existing_count = db.query(Question.id).filter(
                    Question.id.in_(set(existing_ids))
                ).count()
                if existing_count < len(set(existing_ids)):
                    existing.status = "superseded"
                    continue
            existing_source = str(existing_config.get("selection_source") or "").strip()
            is_automatic = existing_source == "bkt_daily" or (
                not existing_source and any(
                    item.selection_source.startswith("bkt_")
                    or item.selection_source == "wrong_book_today"
                    for item in db.query(PracticeDraftItem).filter_by(draft_id=existing.id).all()
                )
            )
            is_manual = existing_source == "bkt_manual" or (
                not existing_source and not is_automatic
            )
            if is_automatic:
                if replace_automatic_draft and existing.status == "draft":
                    existing.status = "superseded"
                    continue
                if manual_mode:
                    # A manual K12 practice can coexist with a previously
                    # generated automatic draft; it becomes today's teacher
                    # package without rewriting the automatic snapshot.
                    continue
                return False
            if is_manual:
                if replace_manual_draft and existing.status == "draft":
                    existing.status = "superseded"
                    continue
                if not replace_manual_draft:
                    return False
                # A reviewed/published manual draft is retained; the new
                # selection becomes a higher version beside it.
                continue
    config = _practice_config(db, student.id)
    if config_override:
        config.update({
            key: value for key, value in config_override.items()
            if key not in {"student_id", "scope_system", "k12_node_ids", "k12_graph_version"}
        })
    if target_question_count is not None:
        config["count"] = min(100, max(1, int(target_question_count)))
    grade_as_of = date_text
    # 老师可以在学生档案里给 BKT 单独设「出题上限章节」（可以高于档案年级：
    # 好学校的学生档案写八年级上册、实际已经在学八年级下册）。设了上限就以它
    # 为准，没设时才沿用档案年级 + 当前册次这套旧口径。
    # 老师指定的「BKT 出题范围」优先于章节上限：设了范围就只看范围（可以是
    # 比档案年级更高的册次，也可以是范围里的个别知识点所在章节）。手动指定
    # 知识点的练习不受它限制——那是老师本次的明确指令。
    bkt_scope = None if manual_mode else read_scope_for_student(student)
    bkt_scope_filter = build_scope_filter(bkt_scope)
    bkt_ceiling = None if bkt_scope_filter is not None else read_ceiling_for_student(student)
    student_grade_level = _grade_level(student.grade, as_of=grade_as_of)

    def above_scope(node_id: str) -> bool:
        if bkt_scope_filter is not None:
            return not k12_node_in_scope(node_id, bkt_scope_filter)
        if bkt_ceiling is not None:
            return node_above_ceiling(node_id, bkt_ceiling)
        return _above_student_grade(student.grade, node_id, as_of=grade_as_of)

    grade_label_cache = grade_label_cache if grade_label_cache is not None else {}
    grade_filtered_questions: dict[int, dict] = {}

    def grade_scope_of(question_ids) -> dict[int, dict]:
        """Audit and remember every question excluded by the grade ceiling."""
        audit = _question_grade_scope(
            db, question_ids, student.grade,
            as_of=grade_as_of, label_cache=grade_label_cache,
            ceiling=bkt_ceiling, scope=bkt_scope,
        )
        for question_id, item in audit.items():
            if item.get("above_grade"):
                grade_filtered_questions[question_id] = item
        return audit

    def grade_blocked_ids(question_ids) -> set[int]:
        return {
            question_id for question_id, item in grade_scope_of(question_ids).items()
            if item.get("above_grade")
        }

    yesterday_wrong_grade_blocked = set()
    # Manual K12 practice stays inside the teacher-marked weak points; it does
    # not inject unrelated yesterday mistakes outside that scope.
    yesterday_wrong_ids = _yesterday_wrong_question_ids(db, student.id, date_text) if not manual_mode else []
    yesterday_wrong_questions = []
    if yesterday_wrong_ids:
        by_id = {
            int(row.id): row for row in db.query(Question).filter(Question.id.in_(yesterday_wrong_ids)).all()
        }
        yesterday_wrong_questions = [by_id[qid] for qid in yesterday_wrong_ids if qid in by_id]
    settings = {
        str(row.skill_id): row
        for row in db.query(BKTStudentSkillSetting).filter_by(
            student_id=student.id, graph_version=graph_version
        ).all()
    }
    # Teacher-marked K12 weak points in module three are first-class BKT
    # targets.  They may have no answered event yet, so synthesise a direct
    # state instead of silently ignoring the mark until an attempt arrives.
    marked_weak_node_ids = {
        str(row.k12_node_id or "").strip()
        for row in db.query(StudentWeakPoint).filter_by(
            student_id=student.id, status="confirmed", source_system="k12"
        ).all()
        if str(row.k12_node_id or "").strip()
    }
    if manual_mode:
        marked_weak_node_ids.intersection_update(set(manual_scope))
    inspected_ids = set(marked_weak_node_ids) | (set(manual_scope) if manual_mode else set())
    node_meta: dict[str, str] = {}
    inspected_list = sorted(inspected_ids)
    for start in range(0, len(inspected_list), 400):
        chunk = inspected_list[start:start + 400]
        node_meta.update({
            str(row.id): str(row.node_type or "")
            for row in db.query(K12Node.id, K12Node.node_type).filter(
                K12Node.graph_version == graph_version,
                K12Node.id.in_(chunk),
            ).all()
        })
    manual_target_ids = [
        node_id for node_id in (manual_scope if manual_mode else [])
        if node_id in node_meta
        and not above_scope(node_id)
        and not (settings.get(node_id) and settings[node_id].out_of_scope)
    ]
    manual_weak_concepts = [
        node_id for node_id in marked_weak_node_ids
        if node_meta.get(node_id) == "Concept"
        and not above_scope(node_id)
        and not (settings.get(node_id) and settings[node_id].out_of_scope)
    ]
    state_by_skill = {
        str(row["skill_id"]): row for row in states
        if row.get("state_kind") == "direct"
    }
    for node_id in manual_weak_concepts:
        existing_state = state_by_skill.get(node_id)
        if existing_state is not None:
            existing_state["manual_weak"] = True
            continue
        params = _params_for(db, node_id, graph_version)
        states.append({
            "student_id": student.id,
            "skill_id": node_id,
            "graph_version": graph_version,
            "model_version": params.model_version,
            "mastery_probability": 0.15,
            "direct_mastery_probability": 0.15,
            "inference_mastery_probability": float(params.prior),
            "actual_attempt_count": 0,
            "calibration_active": True,
            "calibration_attempt_count": 0,
            "calibration_started_at_ms": 0,
            "calibration_source": "module3_manual_weak",
            "direct_attempt_count": 0,
            "direct_correct_count": 0,
            "state_kind": "direct",
            "attempt_count": 0,
            "correct_count": 0,
            "last_answered_at_ms": 0,
            "manual_weak": True,
        })
    eligible_states = [
        row for row in states
        if row.get("state_kind") in {"direct", "inferred"}
        and not above_scope(str(row["skill_id"]))
        and not (settings.get(row["skill_id"]) and settings[row["skill_id"]].out_of_scope)
    ]
    weak_states = [
        row for row in eligible_states
        if (
            row.get("manual_weak")
            or (settings.get(row["skill_id"]) and settings[row["skill_id"]].calibration_active)
            or (row["mastery_probability"] < WEAK_MASTERY_THRESHOLD and (
                (row.get("state_kind") == "direct" and row["attempt_count"] >= MIN_WEAK_ATTEMPTS)
                or (row.get("state_kind") == "inferred" and row.get("evidence_weight", 0) >= INFERENCE_MIN_WEIGHT)
            ))
        )
    ]
    probe_states = [
        row for row in eligible_states
        if row.get("state_kind") == "direct"
        and not row.get("manual_weak")
        and 0 < int(row.get("attempt_count", 0)) < MIN_WEAK_ATTEMPTS
        and int(row.get("correct_count", 0)) < int(row.get("attempt_count", 0))
    ]
    if manual_mode:
        manual_scope_set = set(manual_scope)
        weak_states = [
            row for row in weak_states if str(row["skill_id"]) in manual_scope_set
        ]
        probe_states = [
            row for row in probe_states if str(row["skill_id"]) in manual_scope_set
        ]
    weak_states.sort(key=lambda row: (
        -int(bool(row.get("manual_weak") or (
            settings.get(row["skill_id"]) and settings[row["skill_id"]].calibration_active
        ))),
        0 if row.get("state_kind") == "direct" else 1,
        row["mastery_probability"],
        -int(row.get("attempt_count", 0)),
    ))
    unique_targets = {}
    for row in weak_states:
        unique_targets.setdefault(row["skill_id"], row)
    weak_states = list(unique_targets.values())
    probe_by_id = {row["skill_id"]: row for row in probe_states}
    weak_by_id = {row["skill_id"]: row for row in weak_states}
    if manual_mode:
        manual_order = list(dict.fromkeys([*weak_by_id, *probe_by_id, *manual_target_ids]))
        priority_node_ids = [node_id for node_id in manual_order if node_id in set(manual_target_ids)]
    else:
        priority_node_ids = list(dict.fromkeys([*weak_by_id, *probe_by_id]))
    designated_node_ids = [
        str(row.skill_id) for row in settings.values()
        if row.calibration_active and not row.out_of_scope
        and not above_scope(str(row.skill_id))
    ]
    for node_id in manual_weak_concepts:
        if node_id not in designated_node_ids:
            designated_node_ids.append(node_id)
    scope_nodes: list[str] = []
    scope_level = student_grade_level
    scope_levels: set[float] = set()
    if manual_mode:
        manual_target_set = set(manual_target_ids)
        designated_node_ids = [
            node_id for node_id in designated_node_ids if node_id in manual_target_set
        ]
        all_nodes = list(manual_target_ids)
    else:
        all_nodes = [str(row.id) for row in db.query(K12Node.id).filter_by(
            graph_version=graph_version, node_type="Concept"
        ).all() if not above_scope(str(row.id))]
        all_nodes = [node_id for node_id in all_nodes
                     if not (settings.get(node_id) and settings[node_id].out_of_scope)]
        # 范围扩展（补题）只在本册内进行：低于本册的知识点仍可通过教师指定、
        # 薄弱/待探查点以及先修/相邻点进入题包，但不再作为“凑满目标题量”的
        # 填充来源，避免八年级上册学生被六年级、七年级的题占满题位。
        # 设了 BKT 出题上限时，补题范围是「档案册次」和「上限册次」两册：
        # 上限更高（八上学生已经在学八下第25章）时八下内容才可能进题包；
        # 上限更低（九上学生只学到八上第3章）时档案册次本来就全被挡住，
        # 补题落在上限册里。两边都不会把更早册次当作凑题来源。
        #
        # 设了「BKT 出题范围」时，补题就是范围里的全部知识点（above_scope 已经
        # 按范围筛过），不再按册次二次收窄。
        if bkt_scope_filter is not None:
            scope_nodes = list(all_nodes)
            scope_level = None
        else:
            scope_levels = {
                level for level in (
                    student_grade_level,
                    float(bkt_ceiling.get("level") or 0) if bkt_ceiling is not None else None,
                ) if level
            }
            scope_level = min(scope_levels) if scope_levels else None
            scope_nodes = [
                node_id for node_id in all_nodes
                if _mapped_grade_level(node_id, as_of=grade_as_of) in scope_levels
            ]
            if not scope_nodes:
                # 图谱里没有任何可判定册次的节点（例如测试用临时图谱）时，
                # 退回旧的年级上限口径，不能让学生一道题都选不出来。
                scope_nodes = list(all_nodes)
    # Yesterday's mistakes retain their first-place priority, but still pass
    # the same grade, type, difficulty, confirmed-Concept, and out-of-scope
    # constraints as every other candidate.
    wrong_label_roles = QUESTION_SCOPE_LABEL_ROLES if manual_mode else ("primary_concept",)
    wrong_node_types = ["Concept", "Skill"] if manual_mode else ["Concept"]
    wrong_node_rows = db.query(QuestionK12Label.question_id, QuestionK12Label.node_id).join(
        K12Node, K12Node.id == QuestionK12Label.node_id,
    ).filter(
        QuestionK12Label.question_id.in_([int(item.id) for item in yesterday_wrong_questions] or {-1}),
        QuestionK12Label.status == "confirmed",
        QuestionK12Label.label_role.in_(wrong_label_roles),
        K12Node.graph_version == graph_version,
        K12Node.node_type.in_(wrong_node_types),
    ).all()
    wrong_nodes_by_question: dict[int, list[str]] = defaultdict(list)
    for question_id, node_id in wrong_node_rows:
        if str(node_id) in all_nodes:
            wrong_nodes_by_question[int(question_id)].append(str(node_id))
    allowed_levels = None
    if student.practice_level in (1, 2, 3, 4, 5):
        allowed_levels = [f"level_{index}" for index in range(1, 7 - int(student.practice_level))]
    wrong_difficulties = list(config.get("difficulties") or [])
    if allowed_levels:
        wrong_difficulties = [item for item in wrong_difficulties if item in allowed_levels] if wrong_difficulties else allowed_levels
    allowed_question_types = set(config.get("question_types") or [])
    yesterday_wrong_questions = [
        question for question in yesterday_wrong_questions
        if question.question_type in allowed_question_types
        and (not wrong_difficulties or question.difficulty in wrong_difficulties)
        and wrong_nodes_by_question.get(int(question.id))
    ]
    yesterday_wrong_grade_blocked = grade_blocked_ids(
        [int(item.id) for item in yesterday_wrong_questions]
    )
    if yesterday_wrong_grade_blocked:
        yesterday_wrong_questions = [
            question for question in yesterday_wrong_questions
            if int(question.id) not in yesterday_wrong_grade_blocked
        ]
    if not priority_node_ids and not all_nodes and not yesterday_wrong_questions:
        return False
    node_names = {str(row.id): row.name for row in db.query(K12Node).filter(
        K12Node.id.in_(list(dict.fromkeys([*all_nodes, *priority_node_ids])) or {"__none__"}),
        K12Node.graph_version == graph_version,
    ).all()}
    for state in weak_states:
        if state.get("manual_weak"):
            # The teacher already confirmed this K12 weak point in module
            # three; a second pending BKT suggestion would only add noise.
            continue
        name = node_names.get(state["skill_id"])
        if name:
            _insert_bkt_suggestion(db, state, name)

    cutoff = (dt.date.fromisoformat(date_text) - dt.timedelta(days=7)).isoformat()
    recent_ids = set() if config.get("allow_repeat") else _recent_question_ids(db, student.id, cutoff)
    prerequisites = _load_graph_relations(db, graph_version)
    related_node_ids = set()
    if not manual_mode:
        related_node_ids = set(priority_node_ids)
        for downstream, upstreams in prerequisites.items():
            if downstream in priority_node_ids:
                related_node_ids.update(upstreams)
            if any(upstream in priority_node_ids for upstream in upstreams):
                related_node_ids.add(downstream)
        related_node_ids.intersection_update(all_nodes)
    designated_set = set(designated_node_ids)
    normal_target_node_ids = [node_id for node_id in priority_node_ids if node_id not in designated_set]
    if manual_mode:
        # Manual K12 practice never expands into unrelated graph nodes: the
        # marked weak points are the complete scope, filled by BKT priority.
        tiers = [
            ("teacher_designated", designated_node_ids, False),
            ("target", normal_target_node_ids, False),
        ]
    else:
        tiers = [
            ("teacher_designated", designated_node_ids, False),
            ("target", normal_target_node_ids, False),
            ("related", sorted(related_node_ids - set(priority_node_ids)), False),
            # 补题只在本册内展开（scope_nodes），不再回落到全年级上限口径。
            ("scope", scope_nodes, False),
        ]
    if not config.get("allow_repeat"):
        if manual_mode:
            tiers.extend([
                ("teacher_designated_recent", designated_node_ids, True),
                ("target_recent", normal_target_node_ids, True),
            ])
        else:
            tiers.extend([
                ("teacher_designated_recent", designated_node_ids, True),
                ("target_recent", normal_target_node_ids, True),
                ("related_recent", sorted(related_node_ids - set(priority_node_ids)), True),
                ("scope_recent", scope_nodes, True),
            ])
    selected = list({int(question.id): question for question in yesterday_wrong_questions}.values())
    wrong_question_count = len(selected)
    selected_ids = {int(question.id) for question in selected}
    selected_sources = {int(question.id): "wrong_book_today" for question in selected}
    selected_nodes: dict[int, str] = {}
    node_loads: dict[str, int] = defaultdict(int)
    if selected_ids:
        weak_mastery_order = {row["skill_id"]: float(row["mastery_probability"]) for row in weak_states}
        designated_set = {node_id for node_id in designated_node_ids}
        for question_id in selected_ids:
            candidates = wrong_nodes_by_question.get(question_id, [])
            if not candidates:
                continue
            owner_node = min(candidates, key=lambda node_id: (
                -int(node_id in designated_set),
                weak_mastery_order.get(node_id, 1.0),
                node_id,
            ))
            selected_nodes[question_id] = owner_node
            node_loads[owner_node] += 1
    shortage_stages = []
    # A teacher-assigned level is a ceiling on question difficulty: level 5
    # students receive only level_1, level 3 students receive level_1..level_3.
    student_level = getattr(student, "practice_level", None)
    allowed_levels = None
    if student_level in (1, 2, 3, 4, 5):
        allowed_levels = [f"level_{index}" for index in range(1, 7 - int(student_level))]
    configured_difficulties = list(config["difficulties"])
    if allowed_levels:
        configured_difficulties = [item for item in configured_difficulties if item in allowed_levels]
    if configured_difficulties:
        candidate_filter = Question.difficulty.in_(configured_difficulties)
    elif allowed_levels:
        candidate_filter = Question.difficulty.in_(allowed_levels)
    else:
        candidate_filter = None
    total_target = int(config["count"])
    additional_count = max(0, total_target - len(selected))
    per_node_cap = max(4, min(8, (additional_count + 4) // 5))
    designated_node_cap = max(1, (total_target * 2 + 4) // 5)
    quotas = config.get("difficulty_counts") if isinstance(config.get("difficulty_counts"), dict) else {}
    ratios = config.get("difficulty_ratios") if isinstance(config.get("difficulty_ratios"), dict) else {}
    if not quotas and ratios:
        raw = {str(key): additional_count * max(0, float(value or 0)) / 100 for key, value in ratios.items()}
        quotas = {key: int(value) for key, value in raw.items()}
        remainder = max(0, additional_count - sum(quotas.values()))
        for key, _ in sorted(raw.items(), key=lambda pair: pair[1] - int(pair[1]), reverse=True)[:remainder]:
            quotas[key] += 1
    if quotas and configured_difficulties:
        quotas = {key: int(value) for key, value in quotas.items() if key in configured_difficulties}
    used = defaultdict(int)
    for tier_name, tier_nodes, include_recent in tiers:
        if len(selected) >= total_target or not tier_nodes:
            continue
        excluded_ids = set() if include_recent else recent_ids
        labels = db.query(QuestionK12Label.question_id, QuestionK12Label.node_id).join(
            K12Node, K12Node.id == QuestionK12Label.node_id
        ).filter(
            QuestionK12Label.status == "confirmed",
            QuestionK12Label.label_role.in_(wrong_label_roles),
            QuestionK12Label.node_id.in_(tier_nodes),
            K12Node.graph_version == graph_version,
            K12Node.node_type.in_(wrong_node_types),
        ).all()
        question_nodes: dict[int, list[str]] = defaultdict(list)
        for question_id, node_id in labels:
            if int(question_id) not in excluded_ids and int(question_id) not in selected_ids:
                question_nodes[int(question_id)].append(str(node_id))
        query = db.query(Question).filter(Question.id.in_(question_nodes or {-1}))
        query = query.filter(Question.question_type.in_(config["question_types"]))
        query = query.filter(~Question.id.in_(selected_ids or {-1}))
        if candidate_filter is not None:
            query = query.filter(candidate_filter)
        questions = query.order_by(Question.usage_count.asc(), Question.id.desc()).all()
        tier_grade_blocked = grade_blocked_ids([int(item.id) for item in questions])
        if tier_grade_blocked:
            questions = [
                question for question in questions
                if int(question.id) not in tier_grade_blocked
            ]
            for blocked_id in tier_grade_blocked:
                question_nodes.pop(blocked_id, None)
        mastery_by_node = {row["skill_id"]: row["mastery_probability"] for row in weak_states}
        confirmed_weak_nodes = {
            row["skill_id"] for row in weak_states
            if row.get("manual_weak")
            or (settings.get(row["skill_id"]) and settings[row["skill_id"]].calibration_active)
        }
        if manual_mode:
            confirmed_weak_nodes.update(manual_target_ids)
        # 薄弱知识点优先，其次同一知识点内上海真题优先：
        # 掌握概率相同（即同一知识点）时先出 source 里写了「上海」的真题，
        # 掌握概率不同时仍然先补最薄弱的点，上海优先不会挤掉更薄弱的点。
        questions.sort(key=lambda q: (
            -int(bool(confirmed_weak_nodes.intersection(question_nodes.get(q.id, [])))),
            min((mastery_by_node.get(node, 1.0) for node in question_nodes.get(q.id, [])), default=1.0),
            -int(is_shanghai_question(q)),
            int(q.usage_count or 0),
            -int(q.id),
        ))
        shortage_stages.append({
            "stage": tier_name,
            "available": len(questions),
            "shanghai_available": sum(1 for question in questions if is_shanghai_question(question)),
            "grade_filtered": len(tier_grade_blocked),
        })
        if tier_name == "teacher_designated":
            # Give every designated point with an available item one slot
            # before filling further slots by BKT mastery probability.
            available_designated = {
                node_id for candidate_nodes in question_nodes.values() for node_id in candidate_nodes
            }
            uncovered = sorted(
                (node_id for node_id in available_designated if node_loads[node_id] == 0),
                key=lambda node_id: (mastery_by_node.get(node_id, 1.0), node_id),
            )
            for node_id in uncovered:
                if len(selected) >= total_target or node_loads[node_id] >= designated_node_cap:
                    break
                candidate = next((question for question in questions
                                  if int(question.id) not in selected_ids
                                  and node_id in question_nodes.get(int(question.id), [])
                                  and (not quotas or used[question.difficulty] < int(quotas.get(question.difficulty, 0)))), None)
                if candidate is None:
                    continue
                selected.append(candidate)
                selected_ids.add(int(candidate.id))
                selected_nodes[int(candidate.id)] = node_id
                node_loads[node_id] += 1
                selected_sources[int(candidate.id)] = "bkt_teacher_designated"
                used[candidate.difficulty] += 1
        for question in questions:
            if int(question.id) in selected_ids:
                continue
            if len(selected) >= total_target:
                break
            if quotas and used[question.difficulty] >= int(quotas.get(question.difficulty, 0)):
                continue
            candidate_nodes = [node for node in question_nodes.get(int(question.id), []) if node in tier_nodes]
            if not candidate_nodes:
                continue
            node_order = {str(node): index for index, node in enumerate(tier_nodes)}
            owner_node = min(candidate_nodes, key=lambda node: (node_loads[node], node_order.get(node, 10**9), node))
            node_cap = designated_node_cap if owner_node in designated_set else per_node_cap
            if node_loads[owner_node] >= node_cap:
                continue
            selected.append(question)
            selected_ids.add(int(question.id))
            selected_nodes[int(question.id)] = owner_node
            node_loads[owner_node] += 1
            if tier_name in {"target", "teacher_designated"}:
                source = "bkt_probe" if owner_node in probe_by_id else "bkt_auto"
                if tier_name == "teacher_designated":
                    source = "bkt_teacher_designated"
            elif tier_name.endswith("recent"):
                source = "bkt_recent"
            elif tier_name == "scope":
                # With no direct evidence this is a diagnostic probe; for a
                # student with evidence it is the grade-wide fallback.
                source = "bkt_probe" if not weak_states and not probe_states else "bkt_scope_expand"
            else:
                source = "bkt_related"
            selected_sources[int(question.id)] = source
            used[question.difficulty] += 1
    final_grade_blocked = grade_blocked_ids(selected_ids)
    if final_grade_blocked:
        selected = [
            question for question in selected
            if int(question.id) not in final_grade_blocked
        ]
        selected_ids = {int(question.id) for question in selected}
        selected_sources = {
            question_id: source for question_id, source in selected_sources.items()
            if question_id in selected_ids
        }
        selected_nodes = {
            question_id: node_id for question_id, node_id in selected_nodes.items()
            if question_id in selected_ids
        }
    wrong_question_count = sum(
        1 for question in selected
        if selected_sources.get(int(question.id)) == "wrong_book_today"
    )
    shortage = max(0, total_target - len(selected))
    if not selected:
        return False
    designated_counts: dict[str, int] = defaultdict(int)
    for selected_node_id in selected_nodes.values():
        if selected_node_id in designated_set:
            designated_counts[selected_node_id] += 1
    missing_designated_ids = [
        node_id for node_id in designated_node_ids
        if not designated_counts.get(node_id, 0)
    ]
    designated_names = {
        node_id: node_names.get(node_id, node_id) for node_id in designated_node_ids
    }
    shanghai_selected_ids = sorted(
        int(question.id) for question in selected if is_shanghai_question(question)
    )
    frozen_config = {
        **config,
        "scope_system": "k12",
        "scope_mode": "manual" if manual_mode else "bkt",
        "k12_node_ids": list(dict.fromkeys(
            manual_target_ids if manual_mode else [*priority_node_ids, *all_nodes]
        )),
        "manual_scope_node_ids": list(manual_target_ids) if manual_mode else [],
        "bkt_targets": [{
            "target_kind": (
                "manual_weak" if row.get("manual_weak")
                else "prerequisite_inferred" if row.get("state_kind") == "inferred"
                else "direct"
            ),
            "target_skill_id": row["skill_id"],
            "name": node_names.get(row["skill_id"], row["skill_id"]),
            "effective_mastery_probability": row["mastery_probability"],
            "selection_reason": (
                "教师在三模块手动标记的 K12 薄弱点"
                if row.get("manual_weak")
                else "前置知识图谱推断掌握度低于阈值"
                if row.get("state_kind") == "inferred"
                else "直接答题掌握度低于阈值"
            ),
            "manual_weak": bool(row.get("manual_weak")),
            "relation_path": row.get("relation_path", []),
            "evidence_weight": row.get("evidence_weight"),
        } for row in weak_states],
        "probe_targets": [{
            "target_skill_id": row["skill_id"],
            "name": node_names.get(row["skill_id"], row["skill_id"]),
            "mastery_probability": row["mastery_probability"],
            "attempt_count": row["attempt_count"],
            "correct_count": row["correct_count"],
            "selection_reason": "有效作答少于三次且出现错答，安排探查",
        } for row in probe_states],
        "confirmed_weak_node_ids": sorted(confirmed_weak_nodes),
        "teacher_designated_node_ids": designated_node_ids,
        "teacher_designated_counts": dict(designated_counts),
        "teacher_designated_question_count": sum(designated_counts.values()),
        "teacher_designated_question_ratio": round(
            sum(designated_counts.values()) / max(1, len(selected)), 4
        ),
        "teacher_designated_shortages": [
            {
                "node_id": node_id,
                "name": designated_names[node_id],
                "message": f"{designated_names[node_id]}知识点没有可用的题，需要补充",
            }
            for node_id in missing_designated_ids
        ],
        "k12_graph_version": graph_version,
        "selection_source": selection_source,
        "model_version": sorted({row["model_version"] for row in weak_states}),
        "mastery_threshold": WEAK_MASTERY_THRESHOLD,
        "minimum_attempts": MIN_WEAK_ATTEMPTS,
        "review_required": True,
        "yesterday_wrong_question_ids": [int(item.id) for item in yesterday_wrong_questions],
        "bkt_question_count": len(selected) - wrong_question_count,
        "target_question_count": total_target,
        "actual_question_count": len(selected),
        "question_shortage": shortage,
        "repeated_question_count": 0,
        "selection_stages": shortage_stages,
        "selection_policy": (
            "manual_weak_then_shanghai_then_grade_scope_then_recent"
            if manual_mode
            else "weak_then_shanghai_then_related_then_grade_scope_then_recent"
        ),
        "shanghai_priority": {
            "enabled": True,
            "rule": "同一个薄弱知识点有多个候选时，题目来源写明「上海」的上海真题优先",
            "keyword": SHANGHAI_SOURCE_KEYWORD,
            "sort_order": "confirmed_weak > mastery_probability > is_shanghai > usage_count > id",
            "selected_count": len(shanghai_selected_ids),
            "selected_question_ids": shanghai_selected_ids,
        },
        "grade_scope": {
            "student_grade": student.grade or "",
            "student_level": student_grade_level,
            "as_of": grade_as_of,
            "semester": _semester_for_date(grade_as_of),
            "label_roles": list(QUESTION_SCOPE_LABEL_ROLES),
            "yesterday_wrong_filtered_count": len(yesterday_wrong_grade_blocked),
            "candidate_filtered_count": len(grade_filtered_questions),
            "final_filtered_count": len(final_grade_blocked),
            "filtered_questions": [
                {
                    "question_id": question_id,
                    "labels": [
                        {
                            "name": label.get("name", ""),
                            "role": label.get("role", ""),
                            "grade": label.get("grade", ""),
                            **(
                                {"chapter": label.get("chapter", "")}
                                if bkt_ceiling is not None or bkt_scope is not None else {}
                            ),
                        }
                        for label in item.get("above_labels") or []
                    ],
                }
                for question_id, item in sorted(grade_filtered_questions.items())[:50]
            ],
            "bkt_chapter_ceiling": bkt_ceiling,
            "bkt_chapter_ceiling_label": ceiling_label(bkt_ceiling),
            "bkt_question_scope": bkt_scope,
            "bkt_question_scope_label": scope_label(bkt_scope),
            "policy": (
                f"题目全部已确认 K12 标签都必须在老师指定的 BKT 出题范围内（{scope_label(bkt_scope)}）"
                if bkt_scope is not None else
                f"题目全部已确认 K12 标签均不得高于老师设定的 BKT 出题上限（{ceiling_label(bkt_ceiling)}）"
                if bkt_ceiling is not None else
                "题目全部已确认 K12 标签均不得高于学生档案年级与当前册次"
            ),
            "scope_policy": (
                "设了 BKT 出题范围时只出范围内的章节：知识点按上海教材章节映射归到所属章节"
                if bkt_scope is not None else
                "设了 BKT 出题上限时按上限章节判断；范围扩展补题仍只在更低的那一册内进行"
                if bkt_ceiling is not None else
                "范围扩展只使用当前册次的知识点；低于本册的内容仅经教师指定、"
                "薄弱/待探查点与先修/相邻点进入"
            ),
            "scope_grade_level": scope_level,
            "scope_grade_levels": sorted(scope_levels) if not manual_mode else [],
            "scope_node_count": len(scope_nodes),
        },
        "per_knowledge_point_cap": per_node_cap,
        "teacher_designated_per_knowledge_point_cap": designated_node_cap,
        "manual_scope_excluded_node_ids": [
            node_id for node_id in (manual_scope if manual_mode else [])
            if node_id not in set(manual_target_ids)
        ],
        "selection_trace": {
            str(question_id): {
                "selection_source": selected_sources.get(question_id, "bkt_auto"),
                "knowledge_point_id": selected_nodes.get(question_id),
                "is_shanghai": int(question_id) in shanghai_selected_ids,
            }
            for question_id in selected_ids if question_id in selected_sources or question_id in selected_nodes
        },
    }
    draft = PracticeDraft(
        student_id=student.id,
        title=title,
        practice_date=date_text,
        version=next_version,
        status="draft",
        config_json=json.dumps(frozen_config, ensure_ascii=False),
        question_ids_json=json.dumps([item.id for item in selected]),
    )
    db.add(draft)
    db.flush()
    for index, item in enumerate(selected):
        db.add(PracticeDraftItem(
            draft_id=draft.id,
            question_id=item.id,
            order_index=index,
            selection_source=selected_sources.get(int(item.id), "bkt_auto"),
            snapshot_json=json.dumps(
                sanitize_question(item.to_dict()), ensure_ascii=False),
        ))
    db.flush()
    prune_student_practice_drafts(db, student.id)
    return draft if return_draft else True


class ManualDraftError(RuntimeError):
    """Raised when a teacher-triggered K12 practice cannot be generated."""


class ManualDraftEmptyError(ManualDraftError):
    pass


class ManualDraftShortageError(ManualDraftError):
    pass


def create_manual_k12_draft(
    db: Session,
    *,
    student: Student,
    node_ids: list[str],
    config: dict,
    graph_version: str,
    practice_date: str,
    replace_current: bool = True,
) -> PracticeDraft:
    """Build a module-three K12 practice with the daily BKT selection rules.

    The marked K12 weak points are the complete question scope, but ordering,
    difficulty ceilings, recent-item avoidance and the whole-question grade
    ceiling are the same ones used by the evening BKT preview.
    """
    if not _JOB_LOCK.acquire(blocking=False):
        raise ManualDraftError("BKT 出题任务正在运行，请稍后重试")
    try:
        _import_events(db, graph_version, student_ids=[student.id])
        states = _rebuild_states(
            db, graph_version, as_of=practice_date, student_ids=[student.id]
        )
        draft = _generate_daily_draft(
            db, student, states, graph_version, practice_date,
            target_question_count=int(config.get("count") or 0) or None,
            grade_label_cache={},
            manual_scope_node_ids=list(node_ids),
            config_override=config,
            selection_source="bkt_manual",
            title_override=f"{student.name}的 K12 练习",
            replace_manual_draft=replace_current,
            return_draft=True,
        )
        if not isinstance(draft, PracticeDraft):
            raise ManualDraftEmptyError(
                "当前 K12 薄弱知识点范围内没有符合 BKT 出题条件的已标注题目"
            )
        selected_ids = [
            int(value) for value in json.loads(draft.question_ids_json or "[]")
            if str(value).isdigit()
        ]
        target_count = int(config.get("count") or 0)
        if config.get("shortage_policy") == "fail" and len(selected_ids) < target_count:
            raise ManualDraftShortageError(
                f"K12 已确认标签题目不足，需要 {target_count} 道，当前找到 {len(selected_ids)} 道"
            )
        db.commit()
        db.refresh(draft)
        return draft
    except Exception:
        db.rollback()
        raise
    finally:
        _JOB_LOCK.release()


def run_daily_bkt(
    db: Session,
    *,
    job_date: str | None = None,
    force: bool = False,
    include_student_ids: list[int] | None = None,
    target_question_count: int | None = None,
) -> dict:
    """Import first attempts, rebuild BKT state and create reviewable K12 drafts."""

    date_text = job_date or beijing_date()
    if not _JOB_LOCK.acquire(blocking=False):
        return {"status": "already_running", "job_date": date_text}
    try:
        job = db.query(BKTJobRun).filter_by(job_date=date_text).first()
        if job and job.status == "completed" and not force:
            return {"status": "already_completed", "job_date": date_text, "summary": json.loads(job.summary_json or "{}")}
        if job is None:
            job = BKTJobRun(job_date=date_text, status="running")
            db.add(job)
        else:
            job.status = "running"
            job.error = ""
            job.started_at = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
            job.completed_at = None
        db.commit()
        graph_version = active_graph_version(db)
        if not graph_version:
            raise RuntimeError("题库尚未导入 K12 图谱版本")
        if not _confirmed_primary_labels(db, graph_version):
            job.status = "skipped"
            job.error = "当前本机数据库没有指向活动 K12 图谱的已确认主 Concept 标签；请在含题库标签的本机运行 BKT"
            job.completed_at = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
            db.commit()
            return {"status": "skipped", "job_date": date_text, "reason": job.error}
        imported = _import_events(db, graph_version)
        states = _rebuild_states(db, graph_version, as_of=date_text)
        db.flush()
        states_by_student: dict[int, list[dict]] = defaultdict(list)
        for state in states:
            states_by_student[state["student_id"]].append(state)
        # A student may have no BKT weak state yet still need yesterday's
        # mistakes placed into the upcoming package.
        for student in db.query(Student).all():
            if student.id not in states_by_student and _yesterday_wrong_question_ids(db, student.id, date_text):
                states_by_student[student.id] = []
        for student_id in include_student_ids or []:
            try:
                normalized_id = int(student_id)
            except (TypeError, ValueError):
                continue
            if normalized_id > 0:
                states_by_student.setdefault(normalized_id, [])
        node_names = {row.id: row.name for row in db.query(K12Node).filter_by(graph_version=graph_version).all()}
        students = {row.id: row for row in db.query(Student).filter(Student.id.in_(list(states_by_student) or [-1])).all()}
        student_ceilings = {
            student_id: read_ceiling_for_student(student)
            for student_id, student in students.items()
        }
        # 老师指定的「BKT 出题范围」比章节上限更精确：范围外的知识点不再提示为薄弱点。
        student_scope_filters = {
            student_id: build_scope_filter(read_scope_for_student(student))
            for student_id, student in students.items()
        }
        draft_student_ids = None
        if include_student_ids is not None:
            draft_student_ids = set()
            for value in include_student_ids:
                try:
                    draft_student_ids.add(int(value))
                except (TypeError, ValueError):
                    continue
        suggestions = 0
        drafts = 0
        weak_count = 0
        grade_label_cache: dict[int, list[dict]] = {}
        for student_id, student_states in states_by_student.items():
            student_ceiling = student_ceilings.get(student_id)
            student_scope_filter = student_scope_filters.get(student_id)
            for state in student_states:
                eligible_direct = state.get("state_kind") == "direct" and state["attempt_count"] >= MIN_WEAK_ATTEMPTS
                eligible_inferred = state.get("state_kind") == "inferred" and state.get("evidence_weight", 0) >= INFERENCE_MIN_WEIGHT
                if student_scope_filter is not None and not k12_node_in_scope(
                    str(state.get("skill_id") or ""), student_scope_filter,
                ):
                    # 超出老师指定的 BKT 出题范围的知识点不再提示为薄弱点。
                    continue
                if (
                    student_ceiling is not None
                    and node_above_ceiling(str(state.get("skill_id") or ""), student_ceiling)
                ):
                    # 超出老师设的 BKT 出题上限的知识点不再提示为薄弱点：
                    # 即便历史上有作答记录，后续 BKT 也不会再出到那里。
                    continue
                if (eligible_direct or eligible_inferred) and state["mastery_probability"] < WEAK_MASTERY_THRESHOLD:
                    weak_count += 1
                    if _insert_bkt_suggestion(db, state, node_names.get(state["skill_id"], state["skill_id"])):
                        suggestions += 1
            student = students.get(student_id)
            if (
                student
                and not bool(getattr(student, "bkt_excluded", False))
                and not is_student_hidden(student)
                and (draft_student_ids is None or student_id in draft_student_ids)
                and _generate_daily_draft(
                    db, student, student_states, graph_version, date_text,
                    replace_automatic_draft=force,
                    target_question_count=target_question_count,
                    grade_label_cache=grade_label_cache,
                )
            ):
                drafts += 1
        summary = {
            "graph_version": graph_version,
            "model_versions": sorted({row["model_version"] for row in states}) or [DEFAULT_MODEL_VERSION],
            "eligible_events_total": db.query(BKTAttemptEvent.id).filter_by(graph_version=graph_version).count(),
            "students_with_state": len(states_by_student),
            "student_skill_states": len(states),
            "direct_student_skill_states": sum(row.get("state_kind") == "direct" for row in states),
            "inferred_student_skill_states": sum(row.get("state_kind") == "inferred" for row in states),
            "weak_student_skill_states": weak_count,
            "pending_suggestions_created": suggestions,
            "practice_drafts_created": drafts,
            "mastery_threshold": WEAK_MASTERY_THRESHOLD,
            "minimum_attempts": MIN_WEAK_ATTEMPTS,
        }
        job.status = "completed"
        job.imported_events = imported
        job.states_updated = len(states)
        job.drafts_created = drafts
        job.summary_json = json.dumps(summary, ensure_ascii=False)
        job.error = ""
        job.completed_at = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
        db.commit()
        try:
            from mathbank.homework_pack import auto_generate_daily_packs

            homework = auto_generate_daily_packs(
                db, date_text, student_ids=include_student_ids
            )
            summary["homework_packs"] = homework
            job.summary_json = json.dumps(summary, ensure_ascii=False)
            db.commit()
        except Exception as homework_error:  # noqa: BLE001 - never fail the BKT job
            db.rollback()
            summary["homework_packs_error"] = f"{type(homework_error).__name__}: {homework_error}"[:500]
            job = db.query(BKTJobRun).filter_by(id=job.id).first()
            if job is not None:
                job.summary_json = json.dumps(summary, ensure_ascii=False)
                db.commit()
        return {"status": "completed", "job_date": date_text, **summary}
    except Exception as exc:
        db.rollback()
        failed = db.query(BKTJobRun).filter_by(job_date=date_text).first()
        if failed:
            failed.status = "error"
            failed.error = f"{type(exc).__name__}: {exc}"[:4000]
            failed.completed_at = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
            db.commit()
        raise
    finally:
        _JOB_LOCK.release()


def _apply_skill_setting_action(setting: BKTStudentSkillSetting, action: str, *, source: str = "module5") -> None:
    if action not in {"out_of_scope", "restore", "confirm_weak", "reset_weak", "unconfirm_weak"}:
        raise ValueError("不支持的 BKT 知识点操作")
    if action == "out_of_scope":
        setting.out_of_scope = True
        setting.confirmed_weak = False
        setting.calibration_active = False
    elif action == "restore":
        setting.out_of_scope = False
        setting.confirmed_weak = False
        setting.calibration_active = False
    elif action in {"confirm_weak", "reset_weak"}:
        setting.out_of_scope = False
        if action == "reset_weak" or not setting.calibration_active:
            setting.calibration_prior = 0.15
            setting.calibration_started_at_ms = int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000) + 1
            setting.calibration_attempt_count = 0
            setting.calibration_source = source
        setting.calibration_active = True
        setting.confirmed_weak = True
    else:
        setting.confirmed_weak = False
        setting.calibration_active = False


def apply_student_weakness_decisions(db: Session, *, decisions: list[dict], graph_version: str) -> dict:
    """Atomically apply a batch of idempotent teacher weak-point decisions."""
    if not _JOB_LOCK.acquire(blocking=False):
        raise RuntimeError("BKT 每日任务正在运行，请稍后重试")
    try:
        applied = []
        for item in decisions:
            student_id = int(item["student_id"])
            skill_id = str(item["skill_id"])
            setting = db.query(BKTStudentSkillSetting).filter_by(
                student_id=student_id, skill_id=skill_id, graph_version=graph_version
            ).first()
            if setting is None:
                setting = BKTStudentSkillSetting(
                    student_id=student_id, skill_id=skill_id, graph_version=graph_version
                )
                db.add(setting)
            action = str(item.get("action") or "confirm_weak")
            _apply_skill_setting_action(setting, action, source=str(item.get("source") or "module3"))
            applied.append({"student_id": student_id, "skill_id": skill_id, "action": action})
        _import_events(db, graph_version)
        _rebuild_states(db, graph_version, as_of=beijing_date())
        db.commit()
        return {"applied": applied}
    except Exception:
        db.rollback()
        raise
    finally:
        _JOB_LOCK.release()


def update_student_skill_setting(
    db: Session, *, student: Student, skill_id: str, graph_version: str, action: str,
) -> dict:
    """Apply one teacher decision, rebuild BKT and refresh only this student's draft."""
    if action not in {"out_of_scope", "restore", "confirm_weak", "reset_weak", "unconfirm_weak"}:
        raise ValueError("不支持的 BKT 知识点操作")
    if not _JOB_LOCK.acquire(blocking=False):
        raise RuntimeError("BKT 每日任务正在运行，请稍后重试")
    try:
        setting = db.query(BKTStudentSkillSetting).filter_by(
            student_id=student.id, skill_id=skill_id, graph_version=graph_version
        ).first()
        if setting is None:
            setting = BKTStudentSkillSetting(
                student_id=student.id, skill_id=skill_id, graph_version=graph_version
            )
            db.add(setting)
        _apply_skill_setting_action(setting, action)
        db.flush()

        _import_events(db, graph_version)
        states = _rebuild_states(db, graph_version, as_of=beijing_date())
        student_states = [row for row in states if int(row["student_id"]) == int(student.id)]
        draft_created = _generate_daily_draft(
            db, student, student_states, graph_version, beijing_date(), replace_automatic_draft=True
        )
        db.commit()
        return {
            "action": action,
            "out_of_scope": bool(setting.out_of_scope),
            "confirmed_weak": bool(setting.confirmed_weak),
            "calibration_active": bool(setting.calibration_active),
            "calibration_prior": setting.calibration_prior,
            "calibration_attempt_count": int(setting.calibration_attempt_count or 0),
            "practice_draft_created": draft_created,
        }
    except Exception:
        db.rollback()
        raise
    finally:
        _JOB_LOCK.release()


def _schedule_labels() -> tuple[str, str]:
    from mathbank.bkt_automation import preview_time_label, publish_time_label

    return (
        f"{preview_time_label()} Asia/Shanghai",
        f"{publish_time_label()} Asia/Shanghai",
    )


def latest_job_status(db: Session) -> dict:
    job = db.query(BKTJobRun).order_by(BKTJobRun.job_date.desc()).first()
    if not job:
        preview_time, schedule_time = _schedule_labels()
        return {"status": "not_run", "preview_time": preview_time, "schedule_time": schedule_time}
    try:
        summary = json.loads(job.summary_json or "{}")
    except (TypeError, ValueError):
        summary = {}
    return {
        "job_date": job.job_date,
        "status": job.status,
        "imported_events": job.imported_events,
        "states_updated": job.states_updated,
        "drafts_created": job.drafts_created,
        "summary": summary,
        "error": job.error,
        "started_at": job.started_at.isoformat() + "Z" if job.started_at else None,
        "completed_at": job.completed_at.isoformat() + "Z" if job.completed_at else None,
        "preview_time": _schedule_labels()[0],
        "schedule_time": _schedule_labels()[1],
    }
