# -*- coding: utf-8 -*-
"""档位录题：把粘贴来的题目识别后挂到讲义库「知识点 × 难度」格子上。

讲义库现在只是学科网大纲的供给视图：每个知识点一行、五档难度各一格，
格子里只统计题库里带该知识点且该难度的题。这个模块提供让格子长题的那条
链路：

1. 用户在格子里粘贴一份带答案的题目（网页编辑器），或直接上传 docx；
2. 后端调用题库既有的试卷拆解能力把整段文本拆成结构化题目；
3. 逐题强制写入「这个格子的知识点」与「这个格子的难度档」；
4. 用户在确认页看到 KaTeX 实时渲染的结果，确认后才写库；
5. 写库时做精确指纹查重，完全相同的题直接复用，不重复入库。

入库走 ORM 直写（与讲义系统一致），不经过 ``/api/questions/batch``：
批量接口要求每题都带 K12 图谱标签，而格子只关心学科网大纲与难度，
强制补 K12 会让这条链路多一次昂贵的模型调用，且与格子语义无关。
K12 标签可以之后用既有的批量打标脚本补齐。
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from mathbank.database import Question, QuestionKnowledgePoint, SessionLocal
from mathbank.handout_api import LEVELS, LEVEL_NAMES, UPLOADS_DIR
from mathbank.knowledge_outline import ensure_outline_files, node_index
from mathbank.question_duplicate_service import (
    exact_duplicate_ids,
    fingerprint_for_question,
    upsert_question_fingerprint,
)
from mathbank.task_manager import TaskManager, TaskQueueFull

IMAGE_RE = re.compile(r"!\[[^\]]*\]\((/static/uploads/[^)\s]+)\)")

TYPE_ALIASES = {
    "single_choice": "single_choice",
    "单选": "single_choice",
    "单项选择题": "single_choice",
    "choice": "single_choice",
    "multi_choice": "multi_choice",
    "多选": "multi_choice",
    "fill_in_blank": "fill_in_blank",
    "填空": "fill_in_blank",
    "填空题": "fill_in_blank",
    "blank": "fill_in_blank",
    "detailed_answer": "detailed_answer",
    "解答": "detailed_answer",
    "解答题": "detailed_answer",
    "计算题": "detailed_answer",
    "证明题": "detailed_answer",
}


def _outline_index() -> dict:
    return node_index(ensure_outline_files())


def resolve_slot(concept_id: str, level: str) -> dict[str, Any]:
    """校验格子并返回它的展示信息。"""

    point_id = str(concept_id or "").strip()
    level_key = str(level or "").strip()
    if level_key not in LEVELS:
        raise HTTPException(status_code=400, detail="难度档位无效")
    node = _outline_index().get(point_id)
    if not node:
        raise HTTPException(status_code=404, detail="知识点不在学科网大纲里")
    path = [str(item) for item in (node.get("path") or []) if str(item)]
    return {
        "concept_id": point_id,
        "level": level_key,
        "level_name": LEVEL_NAMES.get(level_key, level_key),
        "title": str(node.get("title") or point_id),
        "path": path,
        "path_text": str(node.get("path_text") or " / ".join(path)),
        "system": str(node.get("system") or (path[0] if path else "")),
        "chapter": path[1] if len(path) > 1 else "",
        "is_leaf": bool(node.get("is_leaf")),
    }


def _normalize_type(raw: object) -> str:
    text = str(raw or "").strip()
    if text in TYPE_ALIASES:
        return TYPE_ALIASES[text]
    lowered = text.lower()
    if "选择" in text or "单选" in text or lowered in {"choice", "single_choice"}:
        return "single_choice"
    if "填空" in text or lowered in {"blank", "fill_in_blank"}:
        return "fill_in_blank"
    return "detailed_answer"


def _clean_content(raw: object) -> str:
    text = str(raw or "").replace("\r\n", "\n").strip()
    return text.strip("\n")


def normalize_items(
    parsed: list[Any],
    slot: dict[str, Any],
    *,
    source: str = "",
    source_file: str = "",
) -> list[dict[str, Any]]:
    """把拆题结果变成确认页可渲染、可入库的草稿。"""

    items: list[dict[str, Any]] = []
    for raw in parsed:
        if not isinstance(raw, dict):
            continue
        content = _clean_content(raw.get("content"))
        if not content:
            continue
        answer = str(raw.get("answer_markdown") or raw.get("answer") or "").strip()
        images = list(raw.get("image_paths") or [])
        for match in IMAGE_RE.finditer(content):
            if match.group(1) not in images:
                images.append(match.group(1))
        for match in IMAGE_RE.finditer(answer):
            if match.group(1) not in images:
                images.append(match.group(1))
        items.append(
            {
                "client_key": uuid.uuid4().hex,
                "content": content,
                "answer_markdown": answer,
                "question_type": _normalize_type(raw.get("question_type")),
                "image_paths": images,
                "difficulty": slot["level"],
                "concept_id": slot["concept_id"],
                "source": source or str(raw.get("source") or ""),
                "source_file": source_file,
                "figure_align": str(raw.get("figure_align") or "right"),
                "review": str(raw.get("review") or ""),
            }
        )
    return items


def commit_items(
    items: list[dict[str, Any]],
    slot: dict[str, Any],
    *,
    source: str = "",
    source_file: str = "",
) -> dict[str, Any]:
    """把确认过的草稿写入题库，返回逐题结果。"""

    if not items:
        raise HTTPException(status_code=400, detail="没有可入库的题目")
    db: Session = SessionLocal()
    created: list[dict[str, Any]] = []
    duplicates: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    try:
        for index, item in enumerate(items):
            content = _clean_content(item.get("content"))
            if not content:
                failed.append({"index": index, "error": "题干为空"})
                continue
            answer = str(item.get("answer_markdown") or "").strip()
            question = Question(
                content=content,
                answer_markdown=answer,
                question_type=_normalize_type(item.get("question_type")),
                difficulty=slot["level"],
                source=(source or str(item.get("source") or ""))[:200],
                source_file=(source_file or str(item.get("source_file") or ""))[:255],
                review=str(item.get("review") or ""),
                figure_align=str(item.get("figure_align") or "right"),
                category_compulsory=slot["system"][:100],
                category_chapter=slot["chapter"][:100],
                category_knowledge=slot["path_text"][:100],
                primary_knowledge_point_id=slot["concept_id"],
                knowledge_confirmed=True,
            )
            question.image_paths = list(item.get("image_paths") or [])
            try:
                db.add(question)
                db.flush()
                fingerprint = fingerprint_for_question(
                    question, uploads_dir=UPLOADS_DIR, url_prefix="/static/uploads"
                )
                same = exact_duplicate_ids(db, fingerprint)
                if same:
                    db.rollback()
                    duplicates.append(
                        {
                            "index": index,
                            "question_id": same[0],
                            "content": content[:120],
                        }
                    )
                    continue
                db.add(
                    QuestionKnowledgePoint(
                        question_id=question.id,
                        point_id=slot["concept_id"],
                        is_primary=True,
                    )
                )
                upsert_question_fingerprint(db, question, fingerprint)
                db.commit()
                created.append(
                    {
                        "index": index,
                        "question_id": question.id,
                        "content": content[:120],
                    }
                )
            except Exception as exc:  # noqa: BLE001 - 单题失败不能拖垮整批
                db.rollback()
                failed.append({"index": index, "error": str(exc)})
    finally:
        db.close()
    return {"created": created, "duplicates": duplicates, "failed": failed}


class SlotQuery(BaseModel):
    concept_id: str
    level: str


def _count_slot_questions(concept_id: str, level: str) -> int:
    db = SessionLocal()
    try:
        return int(
            db.query(Question)
            .join(
                QuestionKnowledgePoint,
                QuestionKnowledgePoint.question_id == Question.id,
            )
            .filter(
                QuestionKnowledgePoint.point_id == concept_id,
                Question.difficulty == level,
            )
            .count()
        )
    finally:
        db.close()


class RecognizeRequest(BaseModel):
    concept_id: str
    level: str
    text: str
    title: str = ""
    source: str = ""
    source_file: str = ""


class CommitRequest(BaseModel):
    concept_id: str
    level: str
    items: list[dict[str, Any]]
    source: str = ""
    source_file: str = ""


def build_router(parse_fn: Callable[[str, bool], list]) -> APIRouter:
    """``parse_fn`` 是题库既有的试卷拆解函数（文本 → 结构化题目）。"""

    router = APIRouter(prefix="/api/handout/slot", tags=["handout-slot"])
    tasks = TaskManager(
        max_workers=2,
        max_queue=4,
        terminal_ttl_seconds=1800,
        max_records=64,
    )

    @router.get("/slot")
    def slot_info(concept_id: str = Query(...), level: str = Query(...)) -> dict:
        slot = resolve_slot(concept_id, level)
        slot["question_count"] = _count_slot_questions(concept_id, level)
        return slot

    @router.post("/recognize")
    def recognize(payload: RecognizeRequest) -> dict:
        slot = resolve_slot(payload.concept_id, payload.level)
        text = (payload.text or "").strip()
        if not text:
            raise HTTPException(status_code=400, detail="请先粘贴题目内容")
        task_id = uuid.uuid4().hex
        tasks.create(task_id, stage="排队中", progress=0, total=0, items=[], error="")
        try:
            tasks.submit(
                task_id,
                _run_recognize,
                tasks,
                task_id,
                payload,
                slot,
                parse_fn,
            )
        except TaskQueueFull as exc:
            tasks.remove(task_id)
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        return {"task_id": task_id, "slot": slot}

    @router.get("/tasks/{task_id}")
    def task_status(task_id: str) -> dict:
        snapshot = tasks.snapshot(task_id)
        if not snapshot:
            raise HTTPException(status_code=404, detail="任务不存在或已过期")
        return snapshot

    @router.post("/commit")
    def commit(payload: CommitRequest) -> dict:
        slot = resolve_slot(payload.concept_id, payload.level)
        return commit_items(
            payload.items,
            slot,
            source=payload.source,
            source_file=payload.source_file,
        )

    @router.get("/questions")
    def list_slot_questions(
        concept_id: str = Query(...),
        level: str = Query(...),
        limit: int = Query(60, ge=1, le=200),
    ) -> dict:
        """按知识点 + 难度取该格已录入的题目，供新建讲义抽题。"""

        slot = resolve_slot(concept_id, level)
        db = SessionLocal()
        try:
            rows = (
                db.query(Question)
                .join(
                    QuestionKnowledgePoint,
                    QuestionKnowledgePoint.question_id == Question.id,
                )
                .filter(
                    QuestionKnowledgePoint.point_id == concept_id,
                    Question.difficulty == level,
                )
                .order_by(Question.id.desc())
                .limit(limit)
                .all()
            )
            questions = [
                {
                    "id": row.id,
                    "content": row.content,
                    "answer_markdown": row.answer_markdown or "",
                    "question_type": row.question_type,
                    "difficulty": row.difficulty,
                    "source": row.source or "",
                    "image_paths": list(row.image_paths or []),
                }
                for row in rows
            ]
        finally:
            db.close()
        return {"slot": slot, "questions": questions, "total": len(questions)}

    return router


def _run_recognize(
    tasks: TaskManager,
    task_id: str,
    payload: RecognizeRequest,
    slot: dict[str, Any],
    parse_fn: Callable[[str, bool], list],
) -> None:
    tasks.update(task_id, stage="正在拆题…", progress=0)
    try:
        parsed = parse_fn(payload.text, False)
    except Exception as exc:  # noqa: BLE001 - 交给前端展示
        tasks.fail(task_id, str(exc))
        return
    if not isinstance(parsed, list) or not parsed:
        tasks.complete(task_id, stage="没有识别到题目", items=[], total=0)
        return
    tasks.update(task_id, stage="正在整理题目…", total=len(parsed))
    items = normalize_items(
        parsed,
        slot,
        source=payload.source,
        source_file=payload.source_file,
    )
    tasks.complete(
        task_id,
        stage="识别完成",
        total=len(items),
        items=items,
    )
