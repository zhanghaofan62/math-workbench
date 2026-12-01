"""Map stable K12 Concept/Skill IDs to the user's Shanghai chapter choices."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from mathbank.database import (
    AnnotationBatch,
    AnnotationReviewEvent,
    QuestionShanghaiPlacement,
    ShanghaiCurriculumNode,
)


MAPPING_FILE = Path(__file__).resolve().parent / "resources" / "k12" / "shanghai_chapter_mapping.json"
AUTO_MAPPING_MARKER = "auto_mapped_from_primary_concept"
AUTO_MAPPING_EVIDENCE = "依据 K12 Concept/Skill 上海章节映射自动对应"


@lru_cache(maxsize=1)
def load_shanghai_chapter_mapping() -> dict[str, dict]:
    """Load an operator-supplied catalog; an offline install starts empty."""

    if not MAPPING_FILE.is_file():
        return {}
    payload = json.loads(MAPPING_FILE.read_text(encoding="utf-8"))
    mappings = payload.get("mappings")
    if not isinstance(mappings, dict):
        raise ValueError("上海章节映射文件缺少 mappings 对象")
    return mappings


def mapping_for_k12_node(node_id: str | None) -> dict | None:
    """Return the explicit mapping for a versioned or stable K12 node ID."""

    stable_id = str(node_id or "").split("@", 1)[0]
    value = load_shanghai_chapter_mapping().get(stable_id)
    return dict(value) if isinstance(value, dict) else None


def resolve_shanghai_chapter(
    db: Session,
    node_id: str | None,
    curriculum_version: str,
) -> tuple[dict, ShanghaiCurriculumNode] | None:
    """Resolve a mapped K12 node to a chapter in the batch's pinned directory."""

    mapping = mapping_for_k12_node(node_id)
    if not mapping:
        return None
    chapter = db.query(ShanghaiCurriculumNode).filter_by(
        source_version=curriculum_version,
        node_type="chapter",
        grade=mapping["grade"],
        title=mapping["chapter_title"],
    ).first()
    if not chapter:
        return None
    return mapping, chapter


def set_automatic_chapter_placement(
    db: Session,
    *,
    question_id: int,
    primary_node_id: str,
    batch_id: str,
    curriculum_version: str,
) -> ShanghaiCurriculumNode | None:
    """Write the deterministic chapter placement and retire other active choices."""

    resolved = resolve_shanghai_chapter(db, primary_node_id, curriculum_version)
    if not resolved:
        return None
    mapping, chapter = resolved

    # Manual review may already have staged this same chapter placement in
    # the Session.  SessionLocal disables autoflush, so flush before querying
    # to make that pending row visible and avoid adding a duplicate unique key.
    db.flush()

    active_batch_ids = select(AnnotationBatch.id).where(
        AnnotationBatch.curriculum_version == curriculum_version,
        AnnotationBatch.status != "rolled_back",
    )
    placements = db.query(QuestionShanghaiPlacement).filter(
        QuestionShanghaiPlacement.question_id == question_id,
        QuestionShanghaiPlacement.batch_id.in_(active_batch_ids),
        QuestionShanghaiPlacement.status != "rolled_back",
    ).all()
    for placement in placements:
        if placement.curriculum_node_id != chapter.id or placement.batch_id != batch_id:
            placement.status = "rejected"

    record = db.query(QuestionShanghaiPlacement).filter_by(
        question_id=question_id,
        curriculum_node_id=chapter.id,
        batch_id=batch_id,
    ).first()
    if not record:
        record = QuestionShanghaiPlacement(
            question_id=question_id,
            curriculum_node_id=chapter.id,
            batch_id=batch_id,
        )
    record.is_primary = True
    record.status = "confirmed"
    record.confidence = 1.0
    record.evidence_json = json.dumps([AUTO_MAPPING_EVIDENCE], ensure_ascii=False)
    record.model_votes_json = json.dumps(
        {
            AUTO_MAPPING_MARKER: str(primary_node_id or "").split("@", 1)[0],
            "mapping_source_sha256": _mapping_source_sha256(),
        },
        ensure_ascii=False,
    )
    record.reviewed_at = None
    db.add(record)
    return chapter


def resolve_auto_mapped_review_events(
    db: Session,
    *,
    question_id: int,
    primary_node_id: str,
    curriculum_version: str,
) -> int:
    """Close old Shanghai-only review events while keeping their audit payloads."""

    batch_ids = select(AnnotationBatch.id).where(
        AnnotationBatch.curriculum_version == curriculum_version,
        AnnotationBatch.status != "rolled_back",
    )
    events = db.query(AnnotationReviewEvent).filter(
        AnnotationReviewEvent.question_id == question_id,
        AnnotationReviewEvent.batch_id.in_(batch_ids),
        AnnotationReviewEvent.action.in_(
            ["low_confidence", "curriculum_needs_supplement", "curriculum_out_of_scope"]
        ),
    ).all()
    changed = 0
    stable_id = str(primary_node_id or "").split("@", 1)[0]
    for event in events:
        try:
            payload = json.loads(event.payload_json or "{}")
        except (TypeError, ValueError):
            payload = {}
        if event.action == "low_confidence":
            reasons = payload.get("field_reasons")
            shanghai_only = isinstance(reasons, dict) and bool(reasons) and set(reasons).issubset({"shanghai"})
            if not shanghai_only:
                raw_reason = str(payload.get("reason") or "")
                reason_parts = [part.strip() for part in raw_reason.split(";") if part.strip()]
                shanghai_only = bool(reason_parts) and all(
                    part.lower().startswith(("shanghai:", "shanghai_", "curriculum:"))
                    for part in reason_parts
                )
            if not shanghai_only:
                continue
            event.action = "low_confidence_shanghai_auto_mapped"
        else:
            event.action = "curriculum_auto_mapped"
        payload["auto_mapped_from_primary_concept"] = stable_id
        payload["auto_mapping_source_sha256"] = _mapping_source_sha256()
        event.payload_json = json.dumps(payload, ensure_ascii=False)
        changed += 1
    return changed


@lru_cache(maxsize=1)
def _mapping_source_sha256() -> str:
    payload = json.loads(MAPPING_FILE.read_text(encoding="utf-8"))
    return str(payload.get("source_sha256") or "")
