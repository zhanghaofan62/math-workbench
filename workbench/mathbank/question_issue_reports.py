"""教师端题目报错：错题本与备课台发现打印乱码时，把题目送回模块一处理。

页面入口：
- 错题本 ``/homework-wrong-book``：闯关游戏错题、课中讲义错题卡片上的「报错」。
- 备课台 ``/handout-prep``：每道题工具组里的「报错」。

报告落到 ``question_issue_reports``，模块一通过 ``GET /api/questions?issue_report=open``
筛出待处理题目，可标记「已修复」或「忽略」。报告不建立题目外键，删除题目不会
连带抹掉审计记录；题目列表按 ``Question.id`` 关联时会自然忽略孤儿报告。
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func
from sqlalchemy.orm import Session

from mathbank.database import Question, QuestionIssueReport, get_db
from mathbank.homework_api import _require_teacher

router = APIRouter()

ISSUE_REPORT_TYPES = {
    "print_garbled": "打印乱码",
    "print_missing": "打印缺字/缺图",
    "formula_error": "公式显示异常",
    "content_error": "题目内容错误",
    "other": "其他问题",
}
ISSUE_REPORT_TYPE_ORDER = tuple(ISSUE_REPORT_TYPES)
ISSUE_REPORT_STATUSES = {
    "open": "待处理",
    "fixed": "已修复",
    "dismissed": "已忽略",
}
ISSUE_REPORT_MODULES = {
    "wrong_book": "错题本",
    "handout_prep": "备课台",
    # 知识漫游（大富翁）学生点「题目报错」写进来的记录；不建外键，题目删了记录还在。
    "knowledge_roaming": "知识漫游",
}
MAX_DESCRIPTION_LENGTH = 2000


def _iso(value) -> str:
    if value is None:
        return ""
    text = value.isoformat() if hasattr(value, "isoformat") else str(value)
    if getattr(value, "tzinfo", None) is None:
        text += "Z"
    return text


def serialize_issue_report(row: QuestionIssueReport) -> dict:
    """Serialize one report for both the module pages and the module-one list."""
    report_type = str(row.report_type or "")
    status = str(row.status or "open")
    module = str(row.module or "")
    return {
        "report_id": row.report_id,
        "reportId": row.report_id,
        "question_id": int(row.question_id),
        "module": module,
        "module_label": ISSUE_REPORT_MODULES.get(module, module or "其他模块"),
        "context_id": row.context_id or "",
        "context_label": row.context_label or "",
        "report_type": report_type,
        "report_type_label": ISSUE_REPORT_TYPES.get(report_type, "其他问题"),
        "description": row.description or "",
        "reporter": getattr(row, "reporter", "") or "",
        "status": status,
        "status_label": ISSUE_REPORT_STATUSES.get(status, status or "待处理"),
        "revision": int(row.revision or 1),
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def issue_report_map(
    db: Session,
    *,
    statuses: tuple[str, ...] | None = ("open",),
) -> dict[int, list[dict]]:
    """Group reports by question id; ``statuses=None`` keeps every status."""
    query = db.query(QuestionIssueReport)
    if statuses:
        query = query.filter(QuestionIssueReport.status.in_(statuses))
    rows = query.order_by(
        QuestionIssueReport.created_at.desc(), QuestionIssueReport.id.desc()
    ).all()
    grouped: dict[int, list[dict]] = {}
    for row in rows:
        grouped.setdefault(int(row.question_id), []).append(
            serialize_issue_report(row)
        )
    return grouped


def _payload_text(payload: dict, key: str, *, limit: int) -> str:
    value = payload.get(key)
    if value is None:
        return ""
    return str(value).strip()[:limit]


@router.post("/api/question-issue-reports")
def create_question_issue_report(
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
):
    """Create one teacher report; duplicate open reports are idempotent."""
    _require_teacher(request)

    try:
        question_id = int(payload.get("question_id"))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="question_id 必须是正整数") from exc
    if question_id <= 0:
        raise HTTPException(status_code=400, detail="question_id 必须是正整数")

    module = _payload_text(payload, "module", limit=30).lower()
    if module not in ISSUE_REPORT_MODULES:
        raise HTTPException(
            status_code=400,
            detail="module 仅支持 wrong_book（错题本）、handout_prep（备课台）或 knowledge_roaming（知识漫游）",
        )

    report_type = _payload_text(payload, "report_type", limit=30).lower() or "print_garbled"
    if report_type not in ISSUE_REPORT_TYPES:
        raise HTTPException(
            status_code=400,
            detail="report_type 仅支持 " + "、".join(ISSUE_REPORT_TYPE_ORDER),
        )

    description = _payload_text(payload, "description", limit=MAX_DESCRIPTION_LENGTH)
    context_id = _payload_text(payload, "context_id", limit=120)
    context_label = _payload_text(payload, "context_label", limit=255)
    reporter = _payload_text(payload, "reporter", limit=80)

    exists = db.query(Question.id).filter(Question.id == question_id).first()
    if exists is None:
        raise HTTPException(status_code=404, detail="未找到要报错的题目")

    duplicate = (
        db.query(QuestionIssueReport)
        .filter(
            QuestionIssueReport.question_id == question_id,
            QuestionIssueReport.module == module,
            QuestionIssueReport.report_type == report_type,
            QuestionIssueReport.status == "open",
        )
        .order_by(QuestionIssueReport.id.desc())
        .first()
    )
    if duplicate is not None:
        return {
            "created": False,
            "idempotent": True,
            "item": serialize_issue_report(duplicate),
        }

    report = QuestionIssueReport(
        report_id=f"issue-{uuid.uuid4().hex}",
        question_id=question_id,
        module=module,
        context_id=context_id,
        context_label=context_label,
        report_type=report_type,
        description=description,
        reporter=reporter,
        status="open",
        revision=1,
    )
    db.add(report)
    db.commit()
    db.refresh(report)
    return {"created": True, "idempotent": False, "item": serialize_issue_report(report)}


@router.get("/api/question-issue-reports")
def list_question_issue_reports(
    request: Request,
    status: str = Query("open"),
    module: str = Query(""),
    question_id: int | None = Query(None),
    limit: int = Query(200, ge=1, le=500),
    db: Session = Depends(get_db),
):
    """List teacher reports, newest first. ``status=any`` keeps every status."""
    _require_teacher(request)

    status_key = str(status or "open").strip().lower() or "open"
    if status_key not in {*ISSUE_REPORT_STATUSES, "any"}:
        raise HTTPException(
            status_code=400,
            detail="status 仅支持 open、fixed、dismissed 或 any",
        )
    module_key = str(module or "").strip().lower()
    if module_key and module_key not in ISSUE_REPORT_MODULES:
        raise HTTPException(
            status_code=400,
            detail="module 仅支持 wrong_book、handout_prep 或 knowledge_roaming",
        )

    query = db.query(QuestionIssueReport)
    count_query = db.query(QuestionIssueReport.status, func.count(QuestionIssueReport.id))
    if status_key != "any":
        query = query.filter(QuestionIssueReport.status == status_key)
        count_query = count_query.filter(QuestionIssueReport.status == status_key)
    if module_key:
        query = query.filter(QuestionIssueReport.module == module_key)
        count_query = count_query.filter(QuestionIssueReport.module == module_key)
    if question_id is not None:
        query = query.filter(QuestionIssueReport.question_id == question_id)
        count_query = count_query.filter(QuestionIssueReport.question_id == question_id)

    rows = query.order_by(
        QuestionIssueReport.created_at.desc(), QuestionIssueReport.id.desc()
    ).limit(limit).all()
    counts = {key: 0 for key in ISSUE_REPORT_STATUSES}
    for key, value in count_query.group_by(QuestionIssueReport.status).all():
        counts[str(key)] = int(value)

    return {
        "items": [serialize_issue_report(row) for row in rows],
        "counts": counts,
        "type_labels": ISSUE_REPORT_TYPES,
        "status_labels": ISSUE_REPORT_STATUSES,
        "module_labels": ISSUE_REPORT_MODULES,
    }


@router.patch("/api/question-issue-reports/{report_id}")
def update_question_issue_report(
    report_id: str,
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
):
    """Mark a report fixed/dismissed (or reopen it) with optimistic revision."""
    _require_teacher(request)

    row = (
        db.query(QuestionIssueReport)
        .filter(QuestionIssueReport.report_id == str(report_id or "").strip())
        .first()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="报错记录不存在")

    status = str(payload.get("status") or "").strip().lower()
    if status not in ISSUE_REPORT_STATUSES:
        raise HTTPException(status_code=400, detail="status 仅支持 open、fixed 或 dismissed")

    try:
        expected_revision = int(payload.get("expectedRevision"))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="expectedRevision 必须提供") from exc
    if expected_revision != int(row.revision):
        raise HTTPException(status_code=409, detail="报错记录已被更新，请刷新后重试")

    row.status = status
    row.revision = int(row.revision) + 1
    db.commit()
    db.refresh(row)
    return {"item": serialize_issue_report(row)}
