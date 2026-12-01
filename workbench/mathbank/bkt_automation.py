"""Daily pull, BKT generation, and per-student package publication orchestration."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import re
import threading
from collections.abc import Callable

from sqlalchemy.orm import Session

from mathbank.database import (
    BKTDailyAutomationRun,
    BKTDailyAutomationStudent,
    GamePackage,
    PracticeDraft,
    PracticeDraftItem,
    Question,
    Student,
)
from mathbank.bkt_service import run_daily_bkt
from mathbank.paths import BKT_AUTOMATION_CONFIG_FILE
from mathbank.student_visibility import is_student_hidden


MINIMUM_PACKAGE_QUESTIONS = 15
TARGET_PACKAGE_QUESTIONS = 30
MAX_PULL_ATTEMPTS = 3
MAX_STUDENT_PUBLISH_ATTEMPTS = 3
RETRY_INTERVAL = dt.timedelta(minutes=15)
BEIJING_TZ = dt.timezone(dt.timedelta(hours=8))

# 每日题包调度（北京时间）：凌晨 01:00 生成当天题包，01:30 自动发布。
# 教师白天 09:00 收到的是一条把这一轮题包知识点摊开成表格的早报（见
# ``mathbank.bkt_target_digest``），所以发布本身放在凌晨完成。
PREVIEW_HOUR = 1
PUBLISH_HOUR = 1
PUBLISH_MINUTE = 30
# 本机是否启用每日定时预演/发布调度。默认开启（服务器生产库依赖它）；
# 题库整体搬到服务器后，本机在 .env 里设 MATHBANK_BKT_AUTOMATION=0 即可只保留
# 手动预演，不再定时出题、不再往桌面写预演报告。
AUTOMATION_ENV_FLAG = "MATHBANK_BKT_AUTOMATION"
_DISABLED_VALUES = {"0", "false", "no", "off"}


def automation_enabled() -> bool:
    return False  # No scheduled preview or publication in the offline profile.


def preview_time_label() -> str:
    """Return the Beijing-time preview label, e.g. ``01:00``."""


    return f"{PREVIEW_HOUR:02d}:00"


def publish_time_label() -> str:
    """Return the Beijing-time publish label, e.g. ``01:30``."""


    return f"{PUBLISH_HOUR:02d}:{PUBLISH_MINUTE:02d}"
_AUTOMATION_LOCK = threading.Lock()
_LOGGER = logging.getLogger(__name__)

# 自动预演开关：默认开启；不需要每日自动出题的机器（例如只为本机录题服务
# 常驻题库服务的笔记本）可以用环境变量或配置文件单独关掉，而不影响手动预演。
AUTOMATION_ENV_VAR = "MATHBANK_BKT_AUTOMATION"
_AUTOMATION_OFF_VALUES = {"0", "false", "off", "no", "disabled", "disable", "none"}


def automation_enabled() -> bool:
    return False  # No scheduled preview or publication in the offline profile.


def _now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def _age_seconds(value: dt.datetime | None, now: dt.datetime) -> float:
    if value is None:
        return float("inf")
    return max(0.0, (now - value).total_seconds())


def _parse_json(raw: str | None, fallback):
    try:
        value = json.loads(raw or "")
    except (TypeError, ValueError):
        return fallback
    return value if isinstance(value, type(fallback)) else fallback


def _profile_error(student: Student) -> str:
    missing = []
    if not str(student.grade or "").strip():
        missing.append("年级")
    if student.practice_level not in (1, 2, 3, 4, 5):
        missing.append("出题水平 1–5 档")
    if not str(student.game_code or "").strip():
        missing.append("闯关码")
    return "学生档案缺少：" + "、".join(missing) if missing else ""


def _ensure_student_rows(
    db: Session, run: BKTDailyAutomationRun
) -> tuple[list[Student], list[BKTDailyAutomationStudent]]:
    students = db.query(Student).order_by(Student.id.asc()).all()
    eligible: list[Student] = []
    rows: list[BKTDailyAutomationStudent] = []
    for student in students:
        student_uuid = str(student.student_uuid or f"local-{student.id}").strip()
        row = db.query(BKTDailyAutomationStudent).filter_by(
            run_id=run.id, student_uuid=student_uuid
        ).first()
        if row is None:
            row = BKTDailyAutomationStudent(
                run_id=run.id,
                student_id=student.id,
                student_uuid=student_uuid,
                student_name=student.name or "",
                status="pending",
                stage="profile",
            )
            db.add(row)
            db.flush()
        row.student_id = student.id
        row.student_name = student.name or ""
        if bool(getattr(student, "bkt_excluded", False)):
            # The teacher explicitly opted this student out of the daily BKT
            # package. Keep any already published result, but never generate,
            # publish or count the student as pending.
            if row.status != "published":
                row.status = "skipped"
                row.stage = "excluded"
                row.error = "教师已设置不参与 BKT 每日出题"
            rows.append(row)
            continue
        if is_student_hidden(student):
            # A hidden student keeps the profile and all history but receives
            # no new daily package. Unhiding resumes the normal schedule.
            if row.status != "published":
                row.status = "skipped"
                row.stage = "hidden"
                row.error = "已在学生档案中隐藏，不生成每日题包"
            rows.append(row)
            continue
        error = _profile_error(student)
        if error:
            if row.status != "published":
                row.status = "pending"
                row.stage = "profile"
                row.error = error
        else:
            eligible.append(student)
            if row.status != "published" and row.stage == "profile":
                row.stage = "generation"
                row.error = ""
        rows.append(row)
    return eligible, rows


def _find_daily_draft(
    db: Session, student_id: int, job_date: str
) -> PracticeDraft | None:
    drafts = db.query(PracticeDraft).filter_by(
        student_id=student_id, practice_date=job_date
    ).order_by(PracticeDraft.updated_at.desc(), PracticeDraft.id.desc()).all()
    for draft in drafts:
        config = _parse_json(draft.config_json, {})
        if config.get("selection_source") == "bkt_manual":
            # A module-three manual K12 practice uses the same item source
            # labels for display, but it is not the automatic daily draft.
            continue
        if config.get("selection_source") == "bkt_daily":
            return draft
        sources = {
            item.selection_source
            for item in db.query(PracticeDraftItem.selection_source).filter_by(
                draft_id=draft.id
            ).all()
        }
        if any(source.startswith("bkt_") or source == "wrong_book_today" for source in sources):
            return draft
    return None


def _draft_digest(db: Session, draft: PracticeDraft) -> str:
    items = db.query(PracticeDraftItem).filter_by(draft_id=draft.id).order_by(
        PracticeDraftItem.order_index.asc(), PracticeDraftItem.id.asc()
    ).all()
    payload = {
        "question_ids": _parse_json(draft.question_ids_json, []),
        "config": _parse_json(draft.config_json, {}),
        "items": [
            [item.question_id, item.order_index, item.selection_source, item.snapshot_json]
            for item in items
        ],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _student_rows(db: Session, run_id: int) -> list[BKTDailyAutomationStudent]:
    return db.query(BKTDailyAutomationStudent).filter_by(run_id=run_id).order_by(
        BKTDailyAutomationStudent.student_name.asc(),
        BKTDailyAutomationStudent.student_id.asc(),
    ).all()


def _skipped_package_has_deleted_question(
    db: Session, spec: dict, row: BKTDailyAutomationStudent
) -> bool:
    """Return whether a persisted skip decision now points at a stale package."""
    assignment_id = str(spec.get("assignment_id") or "").strip()
    if not assignment_id:
        return False
    package = db.query(GamePackage).filter_by(assignment_id=assignment_id).first()
    if package is None:
        return False
    try:
        payload = json.loads(package.package_json or "{}")
    except (TypeError, ValueError):
        return False
    assignments = payload.get("students") if isinstance(payload.get("students"), list) else []
    target = next((item for item in assignments if isinstance(item, dict) and (
        str(item.get("student_uuid") or "") == str(row.student_uuid or "")
        or str(item.get("student_name") or "") == str(row.student_name or "")
        or str(item.get("student_id") or "") == str(row.student_id or "")
    )), None)
    if target is None:
        return False
    raw_ids = target.get("question_ids") if isinstance(target.get("question_ids"), list) else []
    question_ids = {int(value) for value in raw_ids if str(value).isdigit()}
    if not question_ids:
        return False
    existing = db.query(Question.id).filter(Question.id.in_(question_ids)).count()
    return existing < len(question_ids)


def _current_package_student_uuids(db: Session, job_date: str) -> set[str]:
    """Return stable student IDs present in the current package for a date."""
    package = db.query(GamePackage).filter_by(
        practice_date=job_date, is_current=True
    ).order_by(GamePackage.package_version.desc(), GamePackage.id.desc()).first()
    if package is None:
        return set()
    try:
        payload = json.loads(package.package_json or "{}")
    except (TypeError, ValueError):
        return set()
    assignments = payload.get("students")
    if not isinstance(assignments, list):
        return set()
    return {
        str(item.get("student_uuid") or "").strip()
        for item in assignments
        if isinstance(item, dict) and str(item.get("student_uuid") or "").strip()
    }


def _validate_daily_package_coverage(
    db: Session, run: BKTDailyAutomationRun, rows: list[BKTDailyAutomationStudent]
) -> list[dict]:
    """Report coverage gaps without rewriting the publication outcome."""
    package_student_uuids = _current_package_student_uuids(db, run.job_date)
    missing = []
    for row in rows:
        if row.status not in {"published", "skipped"}:
            continue
        if row.stage in {"excluded", "hidden"}:
            # The teacher opted this student out (or hid the profile); an absent
            # assignment is the expected outcome, not a coverage gap.
            continue
        student_uuid = str(row.student_uuid or "").strip()
        if student_uuid and student_uuid in package_student_uuids:
            continue
        missing.append({
            "student_id": row.student_id,
            "student_uuid": student_uuid,
            "student_name": row.student_name,
            "status": row.status,
            "reason": "student_not_in_current_package",
        })
    return missing

def _finish_run(db: Session, run: BKTDailyAutomationRun) -> dict:
    rows = _student_rows(db, run.id)
    missing_coverage = _validate_daily_package_coverage(db, run, rows)
    published = sum(row.status == "published" for row in rows)
    skipped = sum(row.status == "skipped" for row in rows)
    excluded = sum(row.status == "skipped" and row.stage == "excluded" for row in rows)
    hidden = sum(row.status == "skipped" and row.stage == "hidden" for row in rows)
    pending = [row for row in rows if row.status not in {"published", "skipped"}]
    retryable = any(
        row.stage in {"publish", "conflict"}
        and row.upload_attempts < MAX_STUDENT_PUBLISH_ATTEMPTS
        for row in pending
    )
    run.summary_json = json.dumps({
        **_parse_json(run.summary_json, {}),
        "target_question_count": TARGET_PACKAGE_QUESTIONS,
        "minimum_question_count": MINIMUM_PACKAGE_QUESTIONS,
        "students_total": len(rows),
        "students_published": published,
        "students_skipped": skipped,
        "students_excluded": excluded,
        "students_hidden": hidden,
        "preserved_previous_packages": max(0, skipped - excluded - hidden),
        "students_pending": len(pending),
        "students_below_target": [
            {"student_id": row.student_id, "student_name": row.student_name, "question_count": row.question_count}
            for row in rows if row.status == "published" and row.question_count < TARGET_PACKAGE_QUESTIONS
        ],
        "coverage_verified": not missing_coverage,
        "missing_today_assignments": missing_coverage,
        "pending_students": [
            {
                "student_id": row.student_id,
                "student_name": row.student_name,
                "status": row.status,
                "stage": row.stage,
                "error": row.error,
            }
            for row in pending
        ],
    }, ensure_ascii=False)
    run.error = "" if not pending else f"{len(pending)} 名学生待处理"
    if retryable:
        run.status = "retry_wait"
        run.completed_at = None
    else:
        run.status = "completed" if not pending else "completed_with_pending"
        run.completed_at = _now_utc()
    run.updated_at = _now_utc()
    db.commit()
    return run.to_dict(rows)


def run_daily_automation(
    db: Session,
    *,
    job_date: str,
    pull_callback: Callable[[Session], dict],
    publish_callback: Callable[[Session, Student, PracticeDraft], dict],
    preview_callback: Callable[[Session, Student, PracticeDraft], dict] | None = None,
    preserve_callback: Callable[[Session, Student, dict, str], dict] | None = None,
    consolidate_callback: Callable[[Session, str], dict] | None = None,
    force_retry: bool = False,
    force_rebuild: bool = False,
    preview_only: bool = False,
    require_preview: bool = False,
) -> dict:
    """Run/resume one dated run.

    ``force_rebuild`` is an explicit operator action that creates new drafts.
    A normal retry keeps the frozen preview and never selects new questions.
    """

    if not _AUTOMATION_LOCK.acquire(blocking=False):
        return {"status": "already_running", "job_date": job_date}
    try:
        run = db.query(BKTDailyAutomationRun).filter_by(job_date=job_date).first()
        has_preview = bool(run and _parse_json(run.summary_json, {}).get("preview_at"))
        if require_preview and not preview_only and not has_preview:
            if run is None:
                run = BKTDailyAutomationRun(job_date=job_date, status="pending", stage="preview_missing")
                db.add(run)
            run.status = "pending"
            run.stage = "preview_missing"
            run.error = "没有完成当天上午的出题预演，自动发布已停止"
            run.updated_at = _now_utc()
            db.commit()
            return run.to_dict(_student_rows(db, run.id))
        if run is None:
            run = BKTDailyAutomationRun(
                job_date=job_date, status="running", stage="pulling"
            )
            db.add(run)
            db.commit()
            db.refresh(run)
        elif run.stage == "preview_ready" and preview_only and not force_rebuild:
            return run.to_dict(_student_rows(db, run.id))
        elif run.status == "completed" and not force_retry and not force_rebuild:
            return run.to_dict(_student_rows(db, run.id))
        elif run.status == "completed_with_pending" and not force_retry and not force_rebuild:
            return run.to_dict(_student_rows(db, run.id))
        if force_rebuild:
            run.started_at = _now_utc()
            summary = _parse_json(run.summary_json, {})
            if summary.get("preview_at"):
                history = summary.get("preview_round_history")
                history = history if isinstance(history, list) else []
                history.append({
                    "round": len(history) + 1,
                    "preview_at": summary.get("preview_at"),
                    "preview_base_draft_ids": summary.get("preview_base_draft_ids", {}),
                    "review_draft_ids": summary.get("review_draft_ids", {}),
                    "approved_drafts": summary.get("approved_drafts", {}),
                    "preview_draft_digest": summary.get("preview_draft_digest", {}),
                })
                summary["preview_round_history"] = history[-30:]
            for key in ("preview_at", "preview_question_count", "preview_draft_digest", "preview_signatures"):
                summary.pop(key, None)
            for key in ("preview_base_draft_ids", "review_draft_ids", "approved_drafts"):
                summary.pop(key, None)
            run.summary_json = json.dumps(summary, ensure_ascii=False)
            run.stage = "pulling"
            run.status = "running"
            run.pull_attempts = 0
            run.error = ""
            run.completed_at = None
            for existing_row in _student_rows(db, run.id):
                existing_row.status = "pending"
                existing_row.stage = "generation"
                existing_row.draft_id = None
                existing_row.question_count = 0
                existing_row.cloud_assignment_id = ""
                existing_row.error = ""
                existing_row.upload_attempts = 0
            db.commit()
        if preview_only and not has_preview and run.stage == "preview_missing":
            run.stage = "pulling"
            run.status = "running"
            run.error = ""
            run.completed_at = None
            db.commit()
        preview_frozen = bool(_parse_json(run.summary_json, {}).get("preview_at"))
        retry_existing_students = force_retry and run.stage == "students" and not force_rebuild and not preview_frozen
        run.status = "running"
        run.error = ""
        run.updated_at = _now_utc()
        db.commit()

        if run.stage == "pulling":
            if run.pull_attempts >= MAX_PULL_ATTEMPTS:
                run.status = "pending"
                run.error = run.error or "云端拉取已重试 3 次，等待处理"
                run.completed_at = _now_utc()
                db.commit()
                return run.to_dict(_student_rows(db, run.id))
            try:
                pull_result = pull_callback(db)
                pull_ok = bool(pull_result.get("ok"))
                run.pull_attempts += 1
                run.summary_json = json.dumps({
                    **_parse_json(run.summary_json, {}),
                    "pull": pull_result,
                }, ensure_ascii=False)
                if not pull_ok:
                    run.status = "retry_wait" if run.pull_attempts < MAX_PULL_ATTEMPTS else "pending"
                    run.error = str(pull_result.get("error") or "云端答题仍有未解决记录")[:4000]
                    run.completed_at = None if run.pull_attempts < MAX_PULL_ATTEMPTS else _now_utc()
                    run.updated_at = _now_utc()
                    db.commit()
                    return run.to_dict(_student_rows(db, run.id))
                run.stage = "training"
                run.error = ""
                run.updated_at = _now_utc()
                db.commit()
            except Exception as exc:
                db.rollback()
                run = db.query(BKTDailyAutomationRun).filter_by(job_date=job_date).first()
                run.pull_attempts = int(run.pull_attempts or 0) + 1
                run.status = "retry_wait" if run.pull_attempts < MAX_PULL_ATTEMPTS else "pending"
                run.error = f"云端拉取失败：{type(exc).__name__}: {exc}"[:4000]
                run.completed_at = None if run.pull_attempts < MAX_PULL_ATTEMPTS else _now_utc()
                run.updated_at = _now_utc()
                db.commit()
                return run.to_dict(_student_rows(db, run.id))

        eligible_students, rows = _ensure_student_rows(db, run)
        db.commit()
        if run.stage == "training":
            try:
                bkt_result = run_daily_bkt(
                    db,
                    job_date=job_date,
                    force=True,
                    include_student_ids=[student.id for student in eligible_students],
                    target_question_count=TARGET_PACKAGE_QUESTIONS,
                )
                if bkt_result.get("status") == "already_running":
                    run.status = "retry_wait"
                    run.error = "另一项 BKT 任务正在运行，稍后自动重试"
                    run.updated_at = _now_utc()
                    run.completed_at = None
                    db.commit()
                    return run.to_dict(_student_rows(db, run.id))
                if eligible_students and bkt_result.get("status") not in {"completed", "already_completed"}:
                    raise RuntimeError(
                        bkt_result.get("reason") or f"BKT 返回状态 {bkt_result.get('status')}"
                    )
                run = db.query(BKTDailyAutomationRun).filter_by(job_date=job_date).first()
                run.summary_json = json.dumps({
                    **_parse_json(run.summary_json, {}),
                    "bkt": bkt_result,
                }, ensure_ascii=False)
            except Exception as exc:
                db.rollback()
                run = db.query(BKTDailyAutomationRun).filter_by(job_date=job_date).first()
                run.status = "retry_wait"
                run.error = f"BKT 更新或出题失败：{type(exc).__name__}: {exc}"[:4000]
                run.updated_at = _now_utc()
                run.completed_at = None
                db.commit()
                return run.to_dict(_student_rows(db, run.id))
            run.stage = "students"
            run.updated_at = _now_utc()
            db.commit()

        if preview_only:
            if run.stage == "students":
                preview_signatures = {}
                for row in _student_rows(db, run.id):
                    if row.stage == "profile":
                        continue
                    draft = _find_daily_draft(db, row.student_id, job_date)
                    row.draft_id = draft.id if draft else None
                    student = next((item for item in eligible_students if item.id == row.student_id), None)
                    try:
                        if draft and student and preview_callback:
                            preview = preview_callback(db, student, draft)
                            row.question_count = int(preview["question_count"])
                            preview_signatures[row.student_uuid] = str(preview["signature"])
                        else:
                            row.question_count = 0
                    except Exception as exc:
                        row.status = "pending"
                        row.stage = "preview_error"
                        row.error = f"预演导出失败：{type(exc).__name__}: {exc}"[:4000]
                        continue
                    if row.question_count >= MINIMUM_PACKAGE_QUESTIONS:
                        row.stage = "preview_ready"
                        row.error = (
                            f"预演题量不足目标 {TARGET_PACKAGE_QUESTIONS} 道，实际 {row.question_count} 道"
                            if row.question_count < TARGET_PACKAGE_QUESTIONS else ""
                        )
                    else:
                        row.stage = "quality_gate"
                        row.error = f"预演仅 {row.question_count} 道，低于 {MINIMUM_PACKAGE_QUESTIONS} 道发布线"
                run.summary_json = json.dumps({
                    **_parse_json(run.summary_json, {}),
                    "preview_at": _now_utc().isoformat() + "Z",
                    "preview_base_draft_ids": {
                        row.student_uuid: row.draft_id
                        for row in _student_rows(db, run.id) if row.draft_id
                    },
                    "review_draft_ids": {},
                    "preview_question_count": {
                        row.student_uuid: row.question_count for row in _student_rows(db, run.id)
                    },
                    "preview_draft_digest": {
                        row.student_uuid: _draft_digest(db, db.query(PracticeDraft).filter_by(id=row.draft_id).one())
                        for row in _student_rows(db, run.id) if row.draft_id
                    },
                    "preview_signatures": preview_signatures,
                }, ensure_ascii=False)
                run.stage = "preview_ready"
                run.status = "preview_ready"
                run.updated_at = _now_utc()
                run.completed_at = run.updated_at
                db.commit()
            return run.to_dict(_student_rows(db, run.id))

        if run.stage == "preview_ready":
            run.stage = "students"
            db.commit()

        if retry_existing_students and run.stage == "students":
            retry_draft_ids = [
                row.student_id
                for row in _student_rows(db, run.id)
                if row.status != "published"
                and row.stage in {"profile", "generation", "quality_gate"}
                and row.student_id in {student.id for student in eligible_students}
            ]
            if retry_draft_ids:
                for row in _student_rows(db, run.id):
                    if row.student_id in retry_draft_ids and row.status != "published":
                        row.draft_id = None
                        row.question_count = 0
                        row.stage = "generation"
                        row.error = ""
                try:
                    retry_bkt = run_daily_bkt(
                        db,
                        job_date=job_date,
                        force=True,
                        include_student_ids=retry_draft_ids,
                        target_question_count=TARGET_PACKAGE_QUESTIONS,
                    )
                    if retry_bkt.get("status") not in {"completed", "already_completed"}:
                        raise RuntimeError(retry_bkt.get("reason") or "BKT 重试未完成")
                except Exception as exc:
                    db.rollback()
                    run = db.query(BKTDailyAutomationRun).filter_by(job_date=job_date).first()
                    run.status = "pending"
                    run.error = f"待处理学生重新生成失败：{type(exc).__name__}: {exc}"[:4000]
                    run.updated_at = _now_utc()
                    run.completed_at = _now_utc()
                    db.commit()
                    return run.to_dict(_student_rows(db, run.id))

        eligible_by_id = {int(student.id): student for student in eligible_students}
        rows = _student_rows(db, run.id)
        for row in rows:
            if row.status in {"published", "skipped"} or row.stage in {"profile", "coverage"}:
                continue
            if preview_frozen and row.stage in {"quality_gate", "preview_error", "preview_stale"}:
                continue
            if row.stage in {"quality_gate", "conflict"} and not force_retry:
                # A conflict used to be terminal, which left students stuck for
                # good once the underlying bug was fixed.  Retry it under the same
                # bounded attempt budget as an ordinary publish failure so the
                # repair can actually reach the affected students.
                if row.stage == "conflict" and int(row.upload_attempts or 0) < MAX_STUDENT_PUBLISH_ATTEMPTS:
                    pass
                else:
                    continue
            if row.stage == "publish" and row.upload_attempts >= MAX_STUDENT_PUBLISH_ATTEMPTS and not force_retry:
                continue
            student = eligible_by_id.get(int(row.student_id or 0))
            if student is None:
                continue
            draft = db.query(PracticeDraft).filter_by(id=row.draft_id).first() if row.draft_id else None
            if draft is None and not preview_frozen:
                draft = _find_daily_draft(db, student.id, job_date)
            if draft is None:
                row.status = "pending"
                row.stage = "generation"
                row.error = "预演草稿不存在，禁止临时重新出题" if preview_frozen else "没有生成当天的 BKT 练习草稿"
                continue
            if preview_frozen:
                expected_digest = _parse_json(run.summary_json, {}).get("preview_draft_digest", {}).get(row.student_uuid)
                if draft.id != row.draft_id or not expected_digest or _draft_digest(db, draft) != expected_digest:
                    row.status = "pending"
                    row.stage = "preview_stale"
                    row.error = "预演草稿已变更，停止自动发布，等待人工处理"
                    continue
                try:
                    preview = preview_callback(db, student, draft) if preview_callback else None
                    expected_signature = _parse_json(run.summary_json, {}).get("preview_signatures", {}).get(row.student_uuid)
                    if not preview or preview.get("signature") != expected_signature or int(preview.get("question_count") or 0) != row.question_count:
                        raise ValueError("可发布题目快照与预演不一致")
                except Exception as exc:
                    row.status = "pending"
                    row.stage = "preview_stale"
                    row.error = f"预演内容已失效：{type(exc).__name__}: {exc}"[:4000]
                    continue
            question_ids = _parse_json(draft.question_ids_json, [])
            row.draft_id = draft.id
            if not preview_frozen:
                row.question_count = len(set(question_ids))
            if row.question_count < MINIMUM_PACKAGE_QUESTIONS:
                row.status = "pending"
                row.stage = "quality_gate"
                row.error = (
                    f"只有 {row.question_count} 道题，低于自动发布最低数量 "
                    f"{MINIMUM_PACKAGE_QUESTIONS} 道"
                )
                continue
            try:
                published = publish_callback(db, student, draft)
                if draft.status in {"draft", "reviewed"}:
                    draft.status = "published"
                summary = _parse_json(run.summary_json, {})
                review_draft_ids = summary.get("review_draft_ids") if isinstance(summary.get("review_draft_ids"), dict) else {}
                approved_drafts = summary.get("approved_drafts") if isinstance(summary.get("approved_drafts"), dict) else {}
                review_draft_id = review_draft_ids.get(row.student_uuid)
                approval = approved_drafts.get(row.student_uuid) if isinstance(approved_drafts.get(row.student_uuid), dict) else {}
                if review_draft_id and int(review_draft_id) != int(draft.id) and not approval:
                    unapproved = db.query(PracticeDraft).filter_by(
                        id=review_draft_id, student_id=row.student_id,
                    ).first()
                    if unapproved and unapproved.status in {"draft", "reviewed"}:
                        unapproved.status = "superseded"
                row.status = "published"
                row.stage = "published"
                row.cloud_assignment_id = str(published.get("assignment_id") or "")[:64]
                row.error = (
                    f"已按实际 {row.question_count} 道发布，低于 {TARGET_PACKAGE_QUESTIONS} 道目标"
                    if row.question_count < TARGET_PACKAGE_QUESTIONS else ""
                )
            except Exception as exc:
                row.status = "pending"
                message = str(getattr(exc, "detail", None) or exc)
                actual_count = re.search(r"实际可发布\s+(\d+)\s+道", message)
                if "题量门槛" in message:
                    row.stage = "quality_gate"
                    if actual_count:
                        row.question_count = int(actual_count.group(1))
                elif (("同日" in message and "题包" in message)
                      or "无法安全合并" in message
                      or "快照冲突" in message):
                    row.upload_attempts = int(row.upload_attempts or 0) + 1
                    row.stage = "conflict"
                else:
                    row.upload_attempts = int(row.upload_attempts or 0) + 1
                    row.stage = "publish"
                row.error = f"{type(exc).__name__}: {message}"[:4000]
            row.updated_at = _now_utc()
            db.commit()
        run = db.query(BKTDailyAutomationRun).filter_by(job_date=job_date).first()
        run.stage = "students"
        if consolidate_callback is not None:
            try:
                consolidation = consolidate_callback(db, job_date)
            except Exception as exc:  # noqa: BLE001 - never fail the batch here
                db.rollback()
                consolidation = {
                    "status": "failed",
                    "practice_date": job_date,
                    "error": f"{type(exc).__name__}: {exc}"[:400],
                }
            summary = _parse_json(run.summary_json, {})
            summary["consolidation"] = consolidation
            run.summary_json = json.dumps(summary, ensure_ascii=False)
            run.updated_at = _now_utc()
            db.commit()
            if consolidation.get("status") == "failed":
                _LOGGER.warning("每日题包收尾合并失败 %s: %s", job_date, consolidation.get("error"))
        return _finish_run(db, run)
    finally:
        _AUTOMATION_LOCK.release()


def scheduled_run_is_due(
    db: Session, *, job_date: str, now: dt.datetime
) -> bool:
    """Publish a frozen package at 10:30 on its own calendar day."""
    deadline = publication_deadline(job_date)
    local_now = now.replace(tzinfo=BEIJING_TZ) if now.tzinfo is None else now.astimezone(BEIJING_TZ)
    if local_now < deadline:
        return False
    run = db.query(BKTDailyAutomationRun).filter_by(job_date=job_date).first()
    if run is None:
        return True
    if run.stage == "preview_ready":
        return True
    age = _age_seconds(run.updated_at, _now_utc())
    if run.stage == "pulling" and run.pull_attempts < MAX_PULL_ATTEMPTS:
        return age >= RETRY_INTERVAL.total_seconds()
    if run.stage == "training" and run.status in {"running", "retry_wait"}:
        return age >= RETRY_INTERVAL.total_seconds()
    if run.stage == "students":
        rows = _student_rows(db, run.id)
        retryable = any(
            row.status != "published"
            and (
                run.status == "running"
                and row.stage == "generation"
                or row.stage in {"publish", "conflict"}
                and row.upload_attempts < MAX_STUDENT_PUBLISH_ATTEMPTS
            )
            for row in rows
        )
        return retryable and age >= RETRY_INTERVAL.total_seconds()
    return False


def scheduled_preview_is_due(db: Session, *, job_date: str, now: dt.datetime) -> bool:
    """Prepare today's frozen packages at 10:00 Beijing time."""
    local_now = now.replace(tzinfo=BEIJING_TZ) if now.tzinfo is None else now.astimezone(BEIJING_TZ)
    if local_now.date().isoformat() != str(job_date) or local_now.hour < PREVIEW_HOUR:
        return False
    run = db.query(BKTDailyAutomationRun).filter_by(job_date=job_date).first()
    if run is None:
        return True
    if _parse_json(run.summary_json, {}).get("manual_takeover_at"):
        return False
    if _parse_json(run.summary_json, {}).get("preview_at"):
        return False
    if run.stage == "preview_ready" or run.status in {"completed", "completed_with_pending", "pending"}:
        return False
    return _age_seconds(run.updated_at, _now_utc()) >= RETRY_INTERVAL.total_seconds()


def publication_deadline(job_date: str) -> dt.datetime:
    """Return the Beijing-time publication cutoff on the package's day."""
    target_day = dt.date.fromisoformat(job_date)
    return dt.datetime.combine(
        target_day, dt.time(PUBLISH_HOUR, PUBLISH_MINUTE), tzinfo=BEIJING_TZ,
    )


def startup_preview_is_due(db: Session, *, job_date: str) -> bool:
    """Catch up today's preview on service startup when no package was published."""
    run = db.query(BKTDailyAutomationRun).filter_by(job_date=job_date).first()
    if run is None:
        return True
    summary = _parse_json(run.summary_json, {})
    if summary.get("manual_takeover_at"):
        return False
    if summary.get("preview_at") or run.stage == "preview_ready":
        return False
    if run.status in {"completed", "completed_with_pending"} or run.stage in {"published", "completed"}:
        return False
    return True


def startup_preview_retry_is_due(db: Session, *, job_date: str) -> bool:
    """Retry an incomplete startup catch-up after its normal backoff."""
    run = db.query(BKTDailyAutomationRun).filter_by(job_date=job_date).first()
    if run is None:
        return False
    summary = _parse_json(run.summary_json, {})
    if summary.get("manual_takeover_at"):
        return False
    if summary.get("preview_at") or run.stage == "preview_ready":
        return False
    if run.status in {"completed", "completed_with_pending"} or run.stage in {"published", "completed"}:
        return False
    age_due = _age_seconds(run.updated_at, _now_utc()) >= RETRY_INTERVAL.total_seconds()
    if run.stage == "pulling":
        return int(run.pull_attempts or 0) < MAX_PULL_ATTEMPTS and age_due
    if run.stage == "preview_missing":
        return age_due
    if run.stage == "training":
        return run.status in {"running", "retry_wait"} and age_due
    return False


AUTO_RECOVERY_STAGES = (
    "profile",
    "generation",
    "quality_gate",
    "preview_error",
    "preview_stale",
    "conflict",
    "publish",
)
AUTO_RECOVERY_MAX_ATTEMPTS = 3
AUTO_RECOVERY_MIN_INTERVAL_SECONDS = 30 * 60
AUTO_RECOVERY_END_HOUR = 23


def recovery_candidates(rows, *, eligible_ids, attempts, max_attempts=AUTO_RECOVERY_MAX_ATTEMPTS,
                        stages=AUTO_RECOVERY_STAGES) -> list:
    'recovery candidates.'
    stage_set = set(stages)
    picked = []
    for row in rows:
        if str(getattr(row, "status", "")) in {"published", "skipped"}:
            continue
        if str(getattr(row, "stage", "")) not in stage_set:
            continue
        try:
            student_id = int(getattr(row, "student_id", 0) or 0)
        except (TypeError, ValueError):
            continue
        if student_id not in eligible_ids:
            continue
        key = str(getattr(row, "student_uuid", "") or "")
        if int((attempts or {}).get(key) or 0) >= int(max_attempts):
            continue
        picked.append(row)
    return picked


def latest_automation_status(db: Session) -> dict:
    run = db.query(BKTDailyAutomationRun).order_by(
        BKTDailyAutomationRun.job_date.desc(), BKTDailyAutomationRun.id.desc()
    ).first()
    if run is None:
        return {
            "status": "not_run",
            "automation_enabled": automation_enabled(),

            "preview_time": f"{preview_time_label()} Asia/Shanghai",
            "schedule_time": f"{publish_time_label()} Asia/Shanghai",
            "target_question_count": TARGET_PACKAGE_QUESTIONS,
            "minimum_question_count": MINIMUM_PACKAGE_QUESTIONS,
            "automation_enabled": automation_enabled(),
            "students": [],
        }
    students = _student_rows(db, run.id)
    hidden_ids = {
        int(student.id)
        for student in db.query(Student).all()
        if is_student_hidden(student)
    }
    hidden_rows = [row for row in students if row.student_id in hidden_ids]
    if hidden_rows:
        # A student hidden after the run started must disappear from module 5
        # immediately. Recompute the visible summary so counts and names agree.
        students = [row for row in students if row.student_id not in hidden_ids]
        payload = run.to_dict(students)
        summary = dict(payload.get("summary") or {})
        skipped = sum(row.status == "skipped" for row in students)
        excluded = sum(row.status == "skipped" and row.stage == "excluded" for row in students)
        hidden = sum(row.status == "skipped" and row.stage == "hidden" for row in students)
        summary.update({
            "students_total": len(students),
            "students_published": sum(row.status == "published" for row in students),
            "students_skipped": skipped,
            "students_excluded": excluded,
            "students_hidden": hidden,
            "preserved_previous_packages": max(0, skipped - excluded - hidden),
            "students_pending": len([row for row in students if row.status not in {"published", "skipped"}]),
            "students_below_target": [
                item for item in summary.get("students_below_target") or []
                if int(item.get("student_id") or 0) not in hidden_ids
            ],
            "pending_students": [
                item for item in summary.get("pending_students") or []
                if int(item.get("student_id") or 0) not in hidden_ids
            ],
        })
        payload["summary"] = summary
        return {
            **payload,
            "automation_enabled": automation_enabled(),

            "preview_time": f"{preview_time_label()} Asia/Shanghai",
            "schedule_time": f"{publish_time_label()} Asia/Shanghai",
            "target_question_count": TARGET_PACKAGE_QUESTIONS,
            "minimum_question_count": MINIMUM_PACKAGE_QUESTIONS,
            "automation_enabled": automation_enabled(),
        }
    return {
        **run.to_dict(students),
        "automation_enabled": automation_enabled(),

        "preview_time": f"{preview_time_label()} Asia/Shanghai",
        "schedule_time": f"{publish_time_label()} Asia/Shanghai",
        "target_question_count": TARGET_PACKAGE_QUESTIONS,
        "minimum_question_count": MINIMUM_PACKAGE_QUESTIONS,
        "automation_enabled": automation_enabled(),
    }
