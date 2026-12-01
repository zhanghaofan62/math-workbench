"""报错题处理模块：把三个来源的题目报错集中到一个页面处理。

来源（老师口径，2026-11-29）：
- **课中讲义**：备课台 / 错题本里点「报错」产生的记录（``question_issue_reports``
  的 ``handout_prep`` / ``wrong_book``）。这类只是提醒老师修题，和线上题包无关。
- **闯关游戏**：学生在每日闯关 / 副本里点「题目报错」产生的记录
  （``game_question_reports``）。
- **知识漫游**：学生在知识漫游（大富翁）里点「题目报错」产生的记录；写入本表
  的 ``knowledge_roaming`` 模块，由 ``/api/public/monopoly/question-reports`` 接收。

闯关游戏和知识漫游的报错要能**直接改到线上题包**：
- 删题 → ``reported_question_sync.sync_deleted_questions`` 从每日题包、副本题包和
  知识漫游静态题包里一起删掉；
- 改题 → ``sync_updated_question`` 把题包里的题目快照换成题库最新内容。

本模块只负责「列表 / 标记 / 删题 / 同步」这几步，不复制题库编辑器的能力：编辑
入口就是模块一（``/?question=<id>`` 会直接载入那道题）。
"""

from __future__ import annotations

import datetime
import json
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from sqlalchemy import func, or_, text
from sqlalchemy.orm import Session

from mathbank.database import (
    GameQuestionReport,
    Question,
    QuestionIssueReport,
    Student,
    get_db,
)
from mathbank.homework_api import _require_teacher
from mathbank.question_issue_reports import (
    ISSUE_REPORT_TYPES,
    ISSUE_REPORT_MODULES,
    serialize_issue_report,
)
from mathbank.reported_question_sync import (
    normalize_question_id,
    package_targets,
    report_lines,
    sync_deleted_questions,
    sync_updated_question,
)

SUMMONER_REPORT_TYPES = {
    "image_missing": "多图 / 缺图",
    "garbled": "乱码",
    "option_wrong": "选项不对",
    "other": "其他",
}
SUMMONER_STATUS_LABELS = {
    "open": "待处理",
    "fixed": "已修复",
    "dismissed": "已忽略",
    "resolved": "已修复",
}

router = APIRouter()

SOURCE_HANDOUT = "handout"
SOURCE_DUNGEON = "dungeon"
SOURCE_ROAMING = "roaming"

SOURCE_LABELS = {
    SOURCE_HANDOUT: "课中讲义",
    SOURCE_DUNGEON: "闯关游戏",
    SOURCE_ROAMING: "知识漫游",
}
SOURCE_DESCRIPTIONS = {
    SOURCE_HANDOUT: "备课台 / 错题本里点「报错」的题目（改题只修题库；删题仍会从线上题包里一起删掉）",
    SOURCE_DUNGEON: "学生在每日闯关 / 副本里点「题目报错」的题目（删题会同步线上题包）",
    SOURCE_ROAMING: "学生在知识漫游里点「题目报错」的题目（删题会同步线上题包）",
}

GAME_REPORT_TYPE_LABELS = {
    "format_error": "显示 / 格式异常",
    "image_error": "配图问题",
    "answer_error": "答案有误",
    "other": "其他问题",
}
GAME_STATUS_LABELS = {
    "open": "待处理",
    "reviewing": "处理中",
    "fixed": "已修复",
    "dismissed": "已忽略",
}

MAX_REPORTER_LENGTH = 80
MONOPOLY_REPORT_MODULE = "knowledge_roaming"


def _iso(value) -> str:
    if value is None:
        return ""
    text = value.isoformat() if hasattr(value, "isoformat") else str(value)
    if getattr(value, "tzinfo", None) is None:
        text += "Z"
    return text


def _parse_question_id(value) -> int:
    question_id = normalize_question_id(value)
    if question_id is None:
        raise HTTPException(status_code=400, detail="question_id 必须是题库里的题目编号")
    return question_id


def _question_payload(row: Question | None) -> dict | None:
    if row is None:
        return None
    try:
        data = row.to_dict()
    except Exception:
        data = {
            "id": row.id,
            "content": row.content or "",
            "answer_markdown": row.answer_markdown or "",
            "question_type": row.question_type or "",
            "difficulty": row.difficulty or "",
            "image_paths": list(row.image_paths or []),
            "source": row.source or "",
            "category_knowledge": row.category_knowledge or "",
        }
    return {
        "id": data.get("id"),
        "content": data.get("content") or "",
        "question_type": data.get("question_type") or "",
        "difficulty": data.get("difficulty") or "",
        "source": data.get("source") or "",
        "category_knowledge": data.get("category_knowledge") or "",
        "answer_markdown": data.get("answer_markdown") or "",
        "has_answer": bool((data.get("answer_markdown") or "").strip()),
        "image_paths": data.get("image_paths") or [],
        "knowledge_points": data.get("knowledge_points") or [],
    }


def _summoner_report_rows(db: Session, status_mode: str) -> list[dict]:
    """读圣谱召唤师（知识漫游里的第二个选项卡）的题目报错表。

    这张表由 ``mathbank/summoner_bkt.py`` 自愈创建；老库/教师本地可能还没有，
    缺表按空处理，不能让整个报错页 500。
    """
    try:
        clauses = ""
        if status_mode == "open":
            clauses = " WHERE status = 'open'"
        elif status_mode in {"fixed", "reviewing"}:
            clauses = " WHERE status IS NOT NULL AND status != 'open' AND status != 'dismissed'"
        elif status_mode == "dismissed":
            clauses = " WHERE status = 'dismissed'"
        rows = db.execute(text(
            "SELECT report_id, practice_id, student_id, student_name, source, bank_id,"
            " question_id, context_text, stem, options_json, images_json, report_type,"
            " description, status, created_at FROM summoner_question_reports"
            + clauses
            + " ORDER BY id DESC LIMIT 500"
        )).mappings().all()
    except Exception:
        return []
    items: list[dict] = []
    for row in rows:
        question_id = normalize_question_id(row["question_id"])
        if question_id is None:
            continue
        try:
            options = json.loads(row["options_json"] or "[]")
        except (TypeError, ValueError):
            options = []
        try:
            images = json.loads(row["images_json"] or "[]")
        except (TypeError, ValueError):
            images = []
        source = str(row["source"] or "bank")
        bank_id = str(row["bank_id"] or "")
        items.append(
            {
                "report_id": row["report_id"],
                "report_kind": "summoner",
                "question_id": question_id,
                "module": MONOPOLY_REPORT_MODULE,
                "source": SOURCE_ROAMING,
                "source_detail": "圣谱召唤师 · 按学情" if source == "bkt" else "圣谱召唤师 · 题包",
                "context_id": bank_id,
                "context_label": str(row["context_text"] or "") or bank_id,
                "report_type": row["report_type"] or "",
                "report_type_label": SUMMONER_REPORT_TYPES.get(
                    row["report_type"] or "", row["report_type"] or "其他"
                ),
                "description": row["description"] or "",
                "reporter": row["student_name"] or "",
                "status": row["status"] or "open",
                "status_label": SUMMONER_STATUS_LABELS.get(row["status"] or "open", row["status"] or "待处理"),
                "created_at": str(row["created_at"] or ""),
                "updated_at": "",
                "snapshot": {
                    "content": str(row["stem"] or ""),
                    "options": [str(value) for value in options if str(value).strip()],
                    "image_paths": [str(value) for value in images if str(value).strip()],
                },
                "question_source": source,
            }
        )
    return items


def _summoner_open_question_rows(db: Session) -> list[tuple[int, int]]:
    """圣谱召唤师待处理报错 → [(行 id, 题库题号)]；缺表按空处理。"""
    try:
        rows = db.execute(text(
            "SELECT id, question_id FROM summoner_question_reports WHERE status = 'open'"
        )).all()
    except Exception:
        return []
    result: list[tuple[int, int]] = []
    for row_id, raw_question_id in rows:
        question_id = normalize_question_id(raw_question_id)
        if question_id is not None:
            result.append((int(row_id), question_id))
    return result


def _build_groups(db: Session, status_mode: str) -> list[dict]:
    """按来源分组，组内按题目聚合报错。"""
    grouped: dict[str, dict[int, list[dict]]] = {
        SOURCE_HANDOUT: {},
        SOURCE_DUNGEON: {},
        SOURCE_ROAMING: {},
    }

    issue_query = db.query(QuestionIssueReport)
    if status_mode == "open":
        issue_query = issue_query.filter(QuestionIssueReport.status == "open")
    elif status_mode in {"fixed", "dismissed"}:
        issue_query = issue_query.filter(QuestionIssueReport.status == status_mode)
    elif status_mode == "reviewing":
        # 讲义报错没有「处理中」这一档，列表为空即可。
        issue_query = issue_query.filter(QuestionIssueReport.id < 0)
    issue_rows = issue_query.order_by(
        QuestionIssueReport.created_at.desc(), QuestionIssueReport.id.desc()
    ).all()
    for row in issue_rows:
        module = str(row.module or "")
        if module == MONOPOLY_REPORT_MODULE:
            source = SOURCE_ROAMING
        elif module in ISSUE_REPORT_MODULES:
            source = SOURCE_HANDOUT
        else:
            continue
        payload = serialize_issue_report(row)
        payload["source"] = source
        if module == "handout_prep":
            payload["source_detail"] = "备课台"
        elif module == "wrong_book":
            payload["source_detail"] = "错题本"
        else:
            payload["source_detail"] = "知识漫游"
        grouped[source].setdefault(int(row.question_id), []).append(payload)

    game_query = db.query(GameQuestionReport)
    if status_mode == "open":
        game_query = game_query.filter(GameQuestionReport.status == "open")
    elif status_mode in {"fixed", "dismissed"}:
        game_query = game_query.filter(GameQuestionReport.status == status_mode)
    elif status_mode == "reviewing":
        game_query = game_query.filter(GameQuestionReport.status == "reviewing")
    game_rows = game_query.order_by(
        GameQuestionReport.created_at.desc(), GameQuestionReport.id.desc()
    ).all()
    student_ids = {int(row.student_id) for row in game_rows if row.student_id is not None}
    students = (
        {int(student.id): student for student in db.query(Student).filter(Student.id.in_(student_ids)).all()}
        if student_ids
        else {}
    )
    for row in game_rows:
        question_id = normalize_question_id(row.question_id)
        if question_id is None:
            continue
        student = students.get(int(row.student_id)) if row.student_id is not None else None
        grouped[SOURCE_DUNGEON].setdefault(question_id, []).append(
            {
                "report_id": row.report_id,
                "report_kind": "game",
                "question_id": question_id,
                "module": "dungeon_game",
                "source": SOURCE_DUNGEON,
                "source_detail": "每日闯关" if row.dungeon_id == "daily-check-in" else "副本",
                "context_id": row.dungeon_id or "",
                "context_label": row.dungeon_id or "",
                "report_type": row.report_type or "",
                "report_type_label": GAME_REPORT_TYPE_LABELS.get(
                    row.report_type or "", row.report_type or "其他问题"
                ),
                "description": row.description or "",
                "reporter": student.name if student else "",
                "status": row.status,
                "status_label": GAME_STATUS_LABELS.get(row.status, row.status or "待处理"),
                "created_at": _iso(row.created_at),
                "updated_at": _iso(row.updated_at),
            }
        )

    # 知识漫游页面里的圣谱召唤师（第二个选项卡）的报错也归到「知识漫游」。
    for payload in _summoner_report_rows(db, status_mode):
        grouped[SOURCE_ROAMING].setdefault(payload["question_id"], []).append(payload)

    question_ids = {
        question_id
        for source in grouped
        for question_id in grouped[source]
        if question_id > 0
    }
    questions = (
        {int(row.id): row for row in db.query(Question).filter(Question.id.in_(question_ids)).all()}
        if question_ids
        else {}
    )
    targets = package_targets(db, sorted(question_ids)) if question_ids else {}

    groups: list[dict] = []
    for source in (SOURCE_HANDOUT, SOURCE_DUNGEON, SOURCE_ROAMING):
        items: list[dict] = []
        for question_id, reports in grouped[source].items():
            row = questions.get(question_id)
            reports.sort(key=lambda item: item.get("created_at") or "", reverse=True)
            latest = reports[0]["created_at"] if reports else ""
            display_question = _question_payload(row)
            if display_question is None:
                # 题库已删题：圣谱召唤师报错里带学生当时看到的题目快照，先拿来展示。
                display_question = _snapshot_question_payload(question_id, reports)
            package_entries = list(targets.get(question_id, []))
            for report in reports:
                if report.get("report_kind") != "summoner":
                    continue
                if report.get("question_source") == "bkt":
                    label = "圣谱召唤师 · 按学情（题库实时出题）"
                else:
                    label = "圣谱召唤师题包 · " + (report.get("context_id") or "题包")
                if not any(entry.get("label") == label for entry in package_entries):
                    package_entries.append({"kind": "summoner", "label": label})
            items.append(
                {
                    "source": source,
                    "source_label": SOURCE_LABELS[source],
                    "question_id": question_id,
                    "question": display_question,
                    "question_missing": row is None,
                    "reports": reports,
                    "report_count": len(reports),
                    "open_count": sum(1 for item in reports if item.get("status") == "open"),
                    "latest_at": latest,
                    "packages": package_entries,
                    "sync_supported": source in {SOURCE_DUNGEON, SOURCE_ROAMING},
                }
            )
        items.sort(key=lambda item: (item["latest_at"], item["question_id"]), reverse=True)
        groups.append(
            {
                "source": source,
                "label": SOURCE_LABELS[source],
                "description": SOURCE_DESCRIPTIONS[source],
                "items": items,
                "question_count": len(items),
                "report_count": sum(item["report_count"] for item in items),
            }
        )
    return groups


def _snapshot_question_payload(question_id: int, reports: list[dict]) -> dict | None:
    """用学生报错时带的题目快照拼一份只读题面（题库删了题也能看到当时的样子）。"""
    for report in reports:
        snapshot = report.get("snapshot") if isinstance(report.get("snapshot"), dict) else {}
        content = str((snapshot or {}).get("content") or "").strip()
        if not content:
            continue
        options = [
            str(option).strip()
            for option in (snapshot.get("options") or [])
            if str(option).strip()
        ]
        if options:
            content += "\n\n" + "\n".join(
                f"{chr(65 + index)}. {option}" for index, option in enumerate(options)
            )
        images = []
        for value in snapshot.get("image_paths") or []:
            text = str(value or "").strip()
            if not text:
                continue
            # 圣谱召唤师题图是相对它自己站点根目录的路径。
            if text.startswith("assets/"):
                text = "/summoner-game/" + text
            images.append(text)
        return {
            "id": question_id,
            "content": content,
            "question_type": "single_choice",
            "difficulty": "",
            "source": "圣谱召唤师报错快照",
            "category_knowledge": "",
            "answer_markdown": "",
            "has_answer": False,
            "image_paths": images,
            "knowledge_points": [],
        }
    return None


def _summary(groups: list[dict]) -> dict:
    return {
        "question_count": sum(group["question_count"] for group in groups),
        "report_count": sum(group["report_count"] for group in groups),
        "by_source": {
            group["source"]: {
                "label": group["label"],
                "question_count": group["question_count"],
                "report_count": group["report_count"],
            }
            for group in groups
        },
        "generated_at": _iso(datetime.datetime.now(datetime.timezone.utc)),
    }


@router.get("/api/question-reports/inbox")
def question_report_inbox(
    request: Request,
    status: str = Query("open"),
    db: Session = Depends(get_db),
):
    """报错题处理模块的列表：按「课中讲义 / 闯关游戏 / 知识漫游」分组。"""
    _require_teacher(request)
    status_mode = str(status or "open").strip().lower() or "open"
    if status_mode not in {"open", "all", "fixed", "dismissed", "reviewing"}:
        raise HTTPException(status_code=400, detail="status 仅支持 open、all、fixed、dismissed、reviewing")
    groups = _build_groups(db, status_mode)
    return {"status_mode": status_mode, "summary": _summary(groups), "groups": groups}


def _mark_question_reports(db: Session, question_id: int, status: str) -> int:
    """把这个题号的全部待处理报错一起改状态（跨来源）。"""
    changed = 0
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    rows = (
        db.query(QuestionIssueReport)
        .filter(QuestionIssueReport.question_id == question_id)
        .filter(QuestionIssueReport.status == "open")
        .all()
    )
    for row in rows:
        row.status = status
        row.revision = int(row.revision or 1) + 1
        row.updated_at = now
        changed += 1
    game_rows = (
        db.query(GameQuestionReport)
        .filter(
            or_(
                GameQuestionReport.question_id == str(question_id),
                GameQuestionReport.question_id == f"question-{question_id}",
            )
        )
        .filter(GameQuestionReport.status == "open")
        .all()
    )
    for row in game_rows:
        row.status = status
        row.revision = int(row.revision or 1) + 1
        row.updated_at = now
        changed += 1
    # 圣谱召唤师的报错表不在 ORM 里，用同一条数据库连接直接改状态。
    for row_id, row_question_id in _summoner_open_question_rows(db):
        if row_question_id != question_id:
            continue
        try:
            db.execute(
                text("UPDATE summoner_question_reports SET status = :status WHERE id = :row_id"),
                {"status": status, "row_id": row_id},
            )
        except Exception:
            continue
        changed += 1
    return changed


@router.post("/api/question-reports/inbox/status")
def update_question_report_status(
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
):
    """把某个题号在某一来源下的报错标记为已修复 / 已忽略。"""
    _require_teacher(request)
    question_id = _parse_question_id(payload.get("question_id"))
    status = str(payload.get("status") or "").strip().lower()
    if status not in {"fixed", "dismissed"}:
        raise HTTPException(status_code=400, detail="status 仅支持 fixed、dismissed")
    source = str(payload.get("source") or "").strip().lower()
    if source not in SOURCE_LABELS:
        raise HTTPException(status_code=400, detail="source 仅支持 handout、dungeon、roaming")
    changed = _mark_question_reports(db, question_id, status)
    db.commit()
    return {"status": "success", "question_id": question_id, "changed": changed, "status_set": status}


@router.post("/api/question-reports/inbox/delete-question")
def delete_reported_question(
    payload: dict,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """删掉报错的那道题，并把线上题包（闯关游戏 / 知识漫游）一起同步删掉。"""
    _require_teacher(request)
    question_id = _parse_question_id(payload.get("question_id"))
    reason = str(payload.get("reason") or "reported_question").strip().lower()
    if reason not in {"reported_question", "manual_delete", "format_review", "image_review"}:
        reason = "reported_question"
    question = db.query(Question).filter(Question.id == question_id).first()
    if question is None:
        raise HTTPException(status_code=404, detail="题库里已经没有这道题（可能已被删除）")

    import main as _main  # 删除题目 + 图片清理 + 导出都复用题库既有实现

    try:
        image_paths = _main._delete_question_row(db, question, reason=reason)
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"删除题目失败：{exc}") from exc
    try:
        _main.delete_unreferenced_question_assets(db, image_paths)
    except Exception as exc:  # 图片清理失败不影响删除结果
        print(f"[QuestionReports] 删除后图片清理失败：{type(exc).__name__}: {exc}")

    sync = sync_deleted_questions(db, [question_id])
    marked = _mark_question_reports(db, question_id, "fixed")
    db.commit()
    try:
        _main.schedule_database_export(background_tasks, operation="delete_question")
    except Exception:
        pass
    return {
        "status": "success",
        "deleted": True,
        "question_id": question_id,
        "marked_reports": marked,
        "sync": sync,
        "lines": report_lines(sync) or ["题包里没有这道题，无需同步"],
    }


@router.post("/api/question-reports/inbox/sync-question")
def sync_edited_question(
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
):
    """改完题目后，把题包里的题目快照换成题库最新内容。"""
    _require_teacher(request)
    question_id = _parse_question_id(payload.get("question_id"))
    question = db.query(Question).filter(Question.id == question_id).first()
    if question is None:
        raise HTTPException(status_code=404, detail="题库里已经没有这道题")

    import main as _main

    replacement = _main._game_question_payload(question)
    if not replacement:
        raise HTTPException(
            status_code=400,
            detail="这道题现在不是「四选一、含 A-D 答案」的可进游戏题，题包不会同步；请先补全选项与答案。",
        )
    sync = sync_updated_question(db, question_id, replacement)
    if sync.get("errors") and not sync.get("changed"):
        db.rollback()
        raise HTTPException(
            status_code=502,
            detail="同步到题包失败，报错记录仍保持待处理：" + "；".join(sync.get("errors") or []),
        )
    marked = _mark_question_reports(db, question_id, "fixed")
    db.commit()
    lines = report_lines(sync) or ["题包里没有这道题，无需同步"]
    return {
        "status": "success",
        "question_id": question_id,
        "marked_reports": marked,
        "sync": sync,
        "lines": lines,
    }


@router.post("/api/public/monopoly/question-reports")
def create_monopoly_question_report(payload: dict, db: Session = Depends(get_db)):
    """知识漫游（大富翁）学生点「题目报错」时调用。

    静态页没有本地令牌，这里按公开接口处理：只接受题号、题包名、玩家名和一句
    说明，写入 ``question_issue_reports`` 的 ``knowledge_roaming`` 模块，同一道题
    的待处理报错只保留一条（后来的玩家名追加到 reporter）。
    """
    payload = payload if isinstance(payload, dict) else {}
    question_id = normalize_question_id(payload.get("question_id") or payload.get("sourceQuestionId"))
    if question_id is None or question_id > 10_000_000:
        raise HTTPException(status_code=400, detail="question_id 必须是题库题目编号")
    package_name = str(payload.get("package") or payload.get("package_name") or "").strip()[:255]
    reporter = str(payload.get("student_name") or payload.get("reporter") or "").strip()[:MAX_REPORTER_LENGTH]
    description = str(payload.get("description") or "").strip()[:2000]
    report_type = str(payload.get("report_type") or "content_error").strip().lower()
    if report_type not in ISSUE_REPORT_TYPES:
        report_type = "content_error"

    # 题目可能刚被老师删掉；报错照收，处理页会显示「题库已无此题」。

    duplicate = (
        db.query(QuestionIssueReport)
        .filter(
            QuestionIssueReport.question_id == question_id,
            QuestionIssueReport.module == MONOPOLY_REPORT_MODULE,
            QuestionIssueReport.status == "open",
        )
        .order_by(QuestionIssueReport.id.desc())
        .first()
    )
    if duplicate is not None:
        names = [name for name in str(duplicate.reporter or "").split("、") if name]
        if reporter and reporter not in names:
            names.append(reporter)
            duplicate.reporter = "、".join(names)[: MAX_REPORTER_LENGTH * 2]
        if package_name and not duplicate.context_label:
            duplicate.context_label = package_name
        if description and description not in str(duplicate.description or ""):
            merged = (str(duplicate.description or "").strip()
                      + ("\n" if str(duplicate.description or "").strip() else "")
                      + description)
            duplicate.description = merged[:2000]
        duplicate.revision = int(duplicate.revision or 1) + 1
        duplicate.updated_at = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        db.commit()
        return {"created": False, "idempotent": True, "item": serialize_issue_report(duplicate)}

    row = QuestionIssueReport(
        report_id=_new_report_id(),
        question_id=question_id,
        module=MONOPOLY_REPORT_MODULE,
        context_id=package_name[:120],
        context_label=package_name,
        report_type=report_type,
        description=description,
        reporter=reporter,
        status="open",
        revision=1,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"created": True, "idempotent": False, "item": serialize_issue_report(row)}


def _new_report_id() -> str:
    return f"issue-{uuid.uuid4().hex}"


@router.get("/api/question-reports/inbox/counts")
def question_report_counts(request: Request, db: Session = Depends(get_db)):
    """页头小徽标：三个来源各自还有多少道待处理报错题（按题号去重）。"""
    _require_teacher(request)
    handout_questions: set[int] = set()
    roaming_questions: set[int] = set()
    issue_rows = (
        db.query(QuestionIssueReport.module, QuestionIssueReport.question_id)
        .filter(QuestionIssueReport.status == "open")
        .all()
    )
    for module, question_id in issue_rows:
        if module == MONOPOLY_REPORT_MODULE:
            roaming_questions.add(int(question_id))
        else:
            handout_questions.add(int(question_id))
    # 圣谱召唤师（知识漫游第二个选项卡）的报错并进知识漫游。
    roaming_questions.update(question_id for _, question_id in _summoner_open_question_rows(db))
    game_questions = {
        normalize_question_id(value)
        for (value,) in db.query(GameQuestionReport.question_id)
        .filter(GameQuestionReport.status == "open")
        .all()
    }
    game_questions.discard(None)
    return {
        "handout": len(handout_questions),
        "dungeon": len(game_questions),
        "roaming": len(roaming_questions),
        "total": len(handout_questions) + len(game_questions) + len(roaming_questions),
    }


def has_open_package_reports(db: Session, question_id: int) -> bool:
    """题库改题时用：这道题有没有「能影响线上题包」的待处理报错。

    只有闯关游戏 / 知识漫游的报错才需要改完同步题包；课中讲义的报错与题包无关。
    """
    question_id = int(question_id or 0)
    if question_id <= 0:
        return False
    game = (
        db.query(GameQuestionReport.id)
        .filter(
            or_(
                GameQuestionReport.question_id == str(question_id),
                GameQuestionReport.question_id == f"question-{question_id}",
            )
        )
        .filter(GameQuestionReport.status == "open")
        .first()
    )
    if game is not None:
        return True
    roaming = (
        db.query(QuestionIssueReport.id)
        .filter(QuestionIssueReport.question_id == question_id)
        .filter(QuestionIssueReport.module == MONOPOLY_REPORT_MODULE)
        .filter(QuestionIssueReport.status == "open")
        .first()
    )
    if roaming is not None:
        return True
    # 圣谱召唤师（知识漫游第二个选项卡）的待处理报错同样算「被报过」。
    return any(qid == question_id for _, qid in _summoner_open_question_rows(db))
