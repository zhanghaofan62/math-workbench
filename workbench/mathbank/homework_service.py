"""2026 Shanghai Yimo choice/fill homework submission and grading service.

The module owns the small homework domain: district catalog, one-page answer
sheet submissions, the grader call and teacher-side overrides.  The answer key
is pre-rendered as one 18-row PNG per district so the grader only has to compare
two same-layout images; no Youdao cutting or model self-solving is involved.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import secrets
import shutil
import threading
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests
from sqlalchemy import Column, DateTime, Index, Integer, String, Text, UniqueConstraint, text

from mathbank.asset_security import InvalidImageError, normalize_raster_image
from mathbank.database import Base, GameSession, PracticeDraft, Question, SessionLocal, Student, engine
from mathbank.homework_pack import (
    answer_markdown as homework_answer_markdown,
    answer_text as homework_answer_text,
    find_pack as find_homework_pack,
    is_homework_pack,
    key_image_file as homework_key_image_file,
    key_image_url as homework_key_image_url,
    pack_context,
    pack_question_ids,
    plain_text as homework_plain_text,
    question_markdown as homework_question_markdown,
    question_plain as homework_question_plain,
)
from mathbank.paths import STATIC_DIR, SYSTEM_GENERATED_DIR

RESOURCE_DIR = Path(__file__).resolve().parent / "resources" / "homework" / "2026_yimo"
CATALOG_FILE = RESOURCE_DIR / "question_bank_2026.json"
KEY_DIR = RESOURCE_DIR / "keys"
UPLOAD_ROOT = STATIC_DIR / "uploads" / "homework"
CLOUD_SYNC_CONFIG = SYSTEM_GENERATED_DIR / "homework_cloud.json"
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_ORIGINAL_IMAGES = 9
MAX_ORIGINAL_TOTAL_BYTES = 40 * 1024 * 1024
GRADER_URL = os.getenv("HOMEWORK_GRADER_URL", "").rstrip("/")
GRADER_TIMEOUT = 180
_GRADE_SEMAPHORE = threading.BoundedSemaphore(4)
_CATALOG_LOCK = threading.Lock()
_CATALOG: dict | None = None
DELETED_STATUS = "deleted"
_GRADING_STATUSES = {"queued", "validating", "grading"}


class SubmissionBusyError(Exception):
    """A submission is still being graded."""


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class HomeworkSubmission(Base):
    __tablename__ = "homework_submissions"
    __table_args__ = (
        Index("idx_homework_submissions_student_created", "student_id", "created_at"),
        Index("idx_homework_submissions_district_created", "district_slug", "created_at"),
        Index("idx_homework_submissions_status_updated", "status", "updated_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, nullable=False, index=True)
    student_uuid = Column(String(64), default="", nullable=False, index=True)
    district_slug = Column(String(64), nullable=False, index=True)
    district_name = Column(String(64), nullable=False)
    # 0 = 2026 一模区卷；>0 = 每日作业题包（student_practice_drafts.id）
    pack_id = Column(Integer, default=0, nullable=False, index=True)
    image_path = Column(String(500), nullable=False)
    image_sha256 = Column(String(64), default="", nullable=False, index=True)
    # 学生拍照上传的试卷原稿（可多张）；JSON 列表只保存静态路径与摘要，不参与 AI 判分。
    original_images_json = Column(Text, default="[]", nullable=False)
    status = Column(String(20), default="queued", nullable=False, index=True)
    stage = Column(String(50), default="queued", nullable=False)
    total_count = Column(Integer, default=0, nullable=False)
    correct_count = Column(Integer, default=0, nullable=False)
    wrong_count = Column(Integer, default=0, nullable=False)
    unreadable_count = Column(Integer, default=0, nullable=False)
    result_json = Column(Text, default="[]", nullable=False)
    overrides_json = Column(Text, default="{}", nullable=False)
    error_message = Column(Text, default="", nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)
    reviewed_at = Column(DateTime, nullable=True)
    reviewed_by = Column(String(100), default="", nullable=False)


def _live_submissions(db):
    return db.query(HomeworkSubmission).filter(HomeworkSubmission.status != DELETED_STATUS)


class HomeworkWrongEntry(Base):
    __tablename__ = "homework_wrong_entries"
    __table_args__ = (
        UniqueConstraint("student_id", "submission_id", "question_number", name="uq_homework_wrong_entry"),
        Index("idx_homework_wrong_student_created", "student_id", "created_at"),
        Index("idx_homework_wrong_submission", "submission_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, nullable=False, index=True)
    student_uuid = Column(String(64), default="", nullable=False, index=True)
    submission_id = Column(Integer, nullable=False, index=True)
    district_slug = Column(String(64), nullable=False, index=True)
    district_name = Column(String(64), nullable=False)
    question_number = Column(Integer, nullable=False)
    question_type = Column(String(30), default="", nullable=False)
    # 每日作业题包（pack_id > 0）保留题库原始 Markdown，Word 导出据此排版原生公式。
    question_id = Column(Integer, default=0, nullable=False, index=True)
    stem_markdown = Column(Text, default="", nullable=False)
    options_markdown = Column(Text, default="", nullable=False)
    answer_markdown = Column(Text, default="", nullable=False)
    explanation_markdown = Column(Text, default="", nullable=False)
    # 大题作业（written_homeworks）判错/半对写进来的条目：submission_id 用负数避开
    # 普通作业提交的 id 空间；written_homework_id 让错题本「查看原卷」跳回批改页。
    written_homework_id = Column(Integer, default=0, nullable=False, server_default="0")
    teacher_note = Column(Text, default="", nullable=False)
    stem_html = Column(Text, default="", nullable=False)
    options_html = Column(Text, default="", nullable=False)
    answer_html = Column(Text, default="", nullable=False)
    explanation_html = Column(Text, default="", nullable=False)
    answer_text = Column(Text, default="", nullable=False)
    student_answer = Column(Text, default="", nullable=False)
    submitted_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class HomeworkWrongDismissal(Base):
    """教师从错题本删掉的作业错题：记住它，重新同步时不能复活。

    ``homework_wrong_entries`` 是 ``homework_submissions.result_json`` 的派生
    视图：批改结果变化、进程重启回填都会整批重建。因此删除一道作业错题不能只
    删派生行，还要落一条墓碑；``_sync_wrong_entries`` 与
    ``_backfill_wrong_entries`` 都据此跳过。
    """

    __tablename__ = "homework_wrong_dismissals"
    __table_args__ = (
        UniqueConstraint(
            "student_id", "submission_id", "question_number",
            name="uq_homework_wrong_dismissal",
        ),
        Index("idx_homework_wrong_dismissal_student", "student_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, nullable=False, index=True)
    submission_id = Column(Integer, nullable=False, index=True)
    question_number = Column(Integer, nullable=False)
    reason = Column(String(50), default="wrong_book_batch", nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)


# 每日作业错题新增的原始 Markdown 列（旧库启动时自愈补齐，不升 schema 版本）。
_HOMEWORK_WRONG_MARKDOWN_COLUMNS = {
    "question_id": "INTEGER NOT NULL DEFAULT 0",
    "stem_markdown": "TEXT NOT NULL DEFAULT ''",
    "options_markdown": "TEXT NOT NULL DEFAULT ''",
    "answer_markdown": "TEXT NOT NULL DEFAULT ''",
    "explanation_markdown": "TEXT NOT NULL DEFAULT ''",
    "written_homework_id": "INTEGER NOT NULL DEFAULT 0",
    "teacher_note": "TEXT NOT NULL DEFAULT ''",
}


def ensure_table() -> None:
    """Create the homework tables without touching the versioned core schema."""

    HomeworkSubmission.__table__.create(bind=engine, checkfirst=True)
    HomeworkWrongEntry.__table__.create(bind=engine, checkfirst=True)
    HomeworkWrongDismissal.__table__.create(bind=engine, checkfirst=True)
    with engine.begin() as connection:
        columns = {
            str(row[1])
            for row in connection.exec_driver_sql('PRAGMA table_info("homework_submissions")').fetchall()
        }
        for name, ddl in {
            "pack_id": "INTEGER NOT NULL DEFAULT 0",
            "original_images_json": "TEXT NOT NULL DEFAULT '[]'",
        }.items():
            if name not in columns:
                connection.exec_driver_sql(
                    f'ALTER TABLE homework_submissions ADD COLUMN "{name}" {ddl}'
                )
        wrong_columns = {
            str(row[1])
            for row in connection.exec_driver_sql('PRAGMA table_info("homework_wrong_entries")').fetchall()
        }
        for name, ddl in _HOMEWORK_WRONG_MARKDOWN_COLUMNS.items():
            if name not in wrong_columns:
                connection.exec_driver_sql(
                    f'ALTER TABLE homework_wrong_entries ADD COLUMN "{name}" {ddl}'
                )


def load_catalog() -> dict:
    global _CATALOG
    with _CATALOG_LOCK:
        if _CATALOG is not None:
            return _CATALOG
        if not CATALOG_FILE.is_file():
            raise RuntimeError(f"找不到作业答案数据：{CATALOG_FILE}")
        raw = json.loads(CATALOG_FILE.read_text(encoding="utf-8"))
        districts = []
        for item in raw.get("districts", []):
            questions = item.get("questions") or []
            numbers = [int(q["number"]) for q in questions if str(q.get("number", "")).isdigit()]
            count = int(item.get("question_count") or (max(numbers) if numbers else 0))
            districts.append({
                "slug": str(item["slug"]),
                "name": str(item["name"]),
                "count": count,
                "choice_count": int(item.get("choice_count") or 0),
                "fill_count": int(item.get("fill_count") or 0),
                "questions": questions,
            })
        if not districts:
            raise RuntimeError("作业答案数据没有区列表")
        _CATALOG = {
            "title": raw.get("meta", {}).get("title") or "2026 上海一模选择填空",
            "version": "2026-v1",
            "districts": districts,
            "by_slug": {item["slug"]: item for item in districts},
        }
        return _CATALOG


def district_list() -> list[dict]:
    catalog = load_catalog()
    return [
        {
            "slug": item["slug"],
            "name": item["name"],
            "question_count": item["count"],
            "choice_count": item["choice_count"],
            "fill_count": item["fill_count"],
        }
        for item in catalog["districts"]
    ]


def get_district(slug: str) -> dict | None:
    return load_catalog()["by_slug"].get(str(slug or "").strip())


def key_image_path(slug: str) -> Path:
    if str(slug).startswith("hw:"):
        try:
            return homework_key_image_file(int(str(slug).split(":", 1)[1]))
        except (TypeError, ValueError):
            return KEY_DIR / f"{slug}.png"
    return KEY_DIR / f"{slug}.png"


def _context_for(db, row: HomeworkSubmission) -> dict | None:
    """Return the district catalog shape for either 一模 or a daily homework pack."""

    if int(row.pack_id or 0) > 0:
        draft = db.query(PracticeDraft).filter_by(id=int(row.pack_id)).first()
        if draft is None or not is_homework_pack(draft):
            return None
        return pack_context(db, draft)
    district = get_district(row.district_slug)
    if district is None:
        return None
    return {
        **district,
        "pack_id": 0,
        "key_path": KEY_DIR / f"{district['slug']}.png",
        "questions": {
            int(q["number"]): {
                # 判分只用 number/type/answer_text；但同一份 context 还被错题本归档与
                # Word 导出复用，一模的题干/选项/答案/解析是图片式 HTML，必须原样
                # 保留，否则导出的错题本只剩题号（2026-11-02 每日作业改造曾漏掉）。
                **q,
                "number": int(q["number"]),
                "type": "choice" if str(q.get("type") or "") == "choice" else "fill",
                "answer_text": str(q.get("answer_text") or ""),
                "stem_html": str(q.get("stem_html") or q.get("stem_plain") or ""),
                "options_html": str(q.get("options_html") or ""),
                "answer_html": str(q.get("answer_html") or ""),
                "explanation_html": str(q.get("explanation_html") or ""),
                "question_id": 0,
            }
            for q in district.get("questions", [])
            if str(q.get("number", "")).isdigit()
        },
    }


def _resolve_image_file(image_path: str) -> Path:
    prefix = "/static/"
    if not str(image_path).startswith(prefix):
        raise ValueError("图片路径不是静态上传路径")
    candidate = (STATIC_DIR / str(image_path)[len(prefix):]).resolve()
    root = UPLOAD_ROOT.resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise ValueError("图片路径越界") from exc
    return candidate


BEIJING = timezone(timedelta(hours=8))


def beijing_local(moment: datetime | None) -> datetime | None:
    """库里的 ``created_at`` 是 UTC naive；换成北京时间 naive，列表显示与「今天」判断都用它。"""

    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(BEIJING).replace(tzinfo=None)


def _new_submission_dict(row: HomeworkSubmission, *, today: date | None = None) -> dict:
    """一条选填提交的列表字段。

    ``created_at_local`` / ``uploaded_today`` / ``today_uploaded_at`` 供老师端左栏
    「今日已上传」置顶分区使用（2026-12-01 老师要求）：按北京自然日判断，
    「今天」由 ``today`` 注入，方便测试；线上不传则取当前北京时间。
    """

    local_created = beijing_local(row.created_at)
    target = today or datetime.now(BEIJING).date()
    uploaded_today = bool(local_created is not None and local_created.date() == target)
    return {
        "id": row.id,
        "student_id": int(row.student_id or 0),
        "status": row.status,
        "stage": row.stage,
        "district_slug": row.district_slug,
        "district_name": row.district_name,
        "total_count": row.total_count,
        "correct_count": row.correct_count,
        "wrong_count": row.wrong_count,
        "unreadable_count": row.unreadable_count,
        "image_url": row.image_path,
        "original_image_count": len(_parse_original_images(row.original_images_json)),
        "created_at": row.created_at.isoformat() + "Z" if row.created_at else None,
        "created_at_local": local_created.isoformat(timespec="seconds") if local_created else None,
        "uploaded_today": uploaded_today,
        "today_uploaded_at": local_created.strftime("%H:%M") if uploaded_today else "",
        "error_message": row.error_message or "",
    }


def _parse_items(raw: str) -> list[dict]:
    try:
        value = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def _parse_overrides(raw: str) -> dict:
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _teacher_note_for(number: int, overrides: dict, previous_entries: dict) -> str:
    """一题的老师备注：以当前批改记录为准，没有记录时才沿用上一次归档。

    「有改判记录但备注被清空」= 老师确实删掉了备注，必须跟着清空；
    只有这道题从没被改判过（AI 判完直接归档的旧数据）才回退到上次归档的备注。
    """

    override = overrides.get(str(number))
    if isinstance(override, dict):
        return str(override.get("note") or "").strip()[:1000]
    previous = previous_entries.get(number)
    return str(getattr(previous, "teacher_note", "") or "").strip()[:1000]


def _parse_original_images(raw: str) -> list[dict]:
    """Read the original-paper image list, keeping only safe static paths."""

    try:
        value = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    if not isinstance(value, list):
        return []
    result: list[dict] = []
    for item in value:
        if isinstance(item, str):
            item = {"url": item}
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url.startswith("/static/uploads/homework/"):
            continue
        result.append({
            "url": url,
            "sha256": str(item.get("sha256") or ""),
            "bytes": int(item.get("bytes") or 0),
            "width": int(item.get("width") or 0),
            "height": int(item.get("height") or 0),
        })
    return result


def _normalize_originals(raw_values: list[bytes]) -> list:
    """Validate all original-paper photos before any file is written."""

    if len(raw_values) > MAX_ORIGINAL_IMAGES:
        raise ValueError(f"试卷原稿最多上传 {MAX_ORIGINAL_IMAGES} 张")
    total = sum(len(value or b"") for value in raw_values)
    if total > MAX_ORIGINAL_TOTAL_BYTES:
        raise ValueError("试卷原稿图片总大小超过 40MB 限制")
    normalized = []
    for index, raw in enumerate(raw_values, start=1):
        if not raw:
            continue
        if len(raw) > MAX_IMAGE_BYTES:
            raise ValueError(f"第 {index} 张原稿超过 10MB 限制")
        try:
            normalized.append(normalize_raster_image(raw))
        except InvalidImageError as exc:
            raise ValueError(f"第 {index} 张原稿不是有效图片：{exc}") from exc
    return normalized


def _write_original_files(directory: Path, url_prefix: str, normalized: list, *, start_index: int = 1) -> list[dict]:
    rows: list[dict] = []
    for offset, item in enumerate(normalized, start=start_index):
        filename = f"original-{offset}{item.extension}"
        target = directory / filename
        target.write_bytes(item.data)
        rows.append({
            "url": f"{url_prefix}/{filename}",
            "sha256": hashlib.sha256(item.data).hexdigest(),
            "bytes": len(item.data),
            "width": int(item.width),
            "height": int(item.height),
        })
    return rows


def _attach_originals(existing: HomeworkSubmission, normalized: list) -> bool:
    """Attach originals to a submission created before this feature existed."""

    if not normalized or _parse_original_images(existing.original_images_json):
        return False
    path = _resolve_image_file(existing.image_path)
    directory = path.parent
    directory.mkdir(parents=True, exist_ok=True)
    relative = path.parent.relative_to(UPLOAD_ROOT.resolve()).as_posix()
    url_prefix = f"/static/uploads/homework/{relative}"
    existing.original_images_json = json.dumps(
        _write_original_files(directory, url_prefix, normalized),
        ensure_ascii=False,
    )
    existing.updated_at = utcnow()
    return True


def submission_detail(row: HomeworkSubmission) -> dict:
    payload = _new_submission_dict(row)
    items = _parse_items(row.result_json)
    ignored_numbers = [
        int(item.get("number"))
        for item in items
        if isinstance(item, dict) and item.get("verdict") == "ignored"
    ]
    is_daily = int(row.pack_id or 0) > 0
    payload.update({
        "student_id": row.student_id,
        "student_uuid": row.student_uuid,
        "image_sha256": row.image_sha256,
        "original_images": _parse_original_images(row.original_images_json),
        "original_image_count": len(_parse_original_images(row.original_images_json)),
        "result": items,
        "overrides": _parse_overrides(row.overrides_json),
        "key_image_url": homework_key_image_url(row.pack_id) if is_daily else f"/api/homework/keys/{row.district_slug}.png",
        "key_image_exists": bool(is_daily and homework_key_image_file(row.pack_id).is_file()),
        "question_count": row.total_count,
        "is_daily": is_daily,
        "ignored_count": len(ignored_numbers),
        "ignored_numbers": ignored_numbers,
        "exportable_wrong_count": max(0, int(row.wrong_count or 0) - int(row.unreadable_count or 0)),
        "reviewed_at": row.reviewed_at.isoformat() + "Z" if row.reviewed_at else None,
        "reviewed_by": row.reviewed_by or "",
    })
    return payload


def _find_existing(db, student_id: int, district_slug: str, *, pack_id: int = 0) -> HomeworkSubmission | None:
    query = db.query(HomeworkSubmission).filter(
        HomeworkSubmission.student_id == student_id,
        HomeworkSubmission.status.in_(["queued", "validating", "grading", "completed"]),
    )
    if pack_id:
        query = query.filter(HomeworkSubmission.pack_id == int(pack_id))
    else:
        query = query.filter(HomeworkSubmission.district_slug == district_slug, HomeworkSubmission.pack_id == 0)
    return query.order_by(HomeworkSubmission.id.desc()).first()


def create_submission(
    student: Student,
    district_slug: str,
    raw: bytes,
    originals: list[bytes] | None = None,
) -> tuple[HomeworkSubmission, bool]:
    """Create one submission or return the existing active one.

    Returns ``(row, created)``; ``created=False`` means the student already has
    an active/completed submission for this district and the caller should just
    poll it.  ``originals`` are the photographed worksheet pages with the
    student's steps; they are archived for the teacher and never graded by AI.
    """
    ensure_table()

    requested = str(district_slug or "").strip()
    is_daily = requested in {"", "daily"} or requested.startswith("hw:")
    pack_id = 0
    if is_daily:
        db_probe = SessionLocal()
        try:
            pack = find_homework_pack(db_probe, student.id)
            if pack is None:
                raise ValueError("今天还没有每日作业题包，请老师先在模块三生成")
            pack_id = int(pack.id)
            total_count = len(pack_question_ids(pack))
            slug = f"hw:{pack_id}"
            name = pack.title or f"每日作业 · {pack.practice_date}"
        finally:
            db_probe.close()
        if total_count <= 0:
            raise ValueError("今日作业题包没有题目")
    else:
        district = get_district(requested)
        if district is None:
            raise ValueError("本次做的区不存在")
        total_count = int(district["count"])
        slug = district["slug"]
        name = district["name"]
    if not raw:
        raise ValueError("上传图片为空")
    if len(raw) > MAX_IMAGE_BYTES:
        raise ValueError("图片超过 10MB 限制")
    try:
        normalized = normalize_raster_image(raw)
    except InvalidImageError as exc:
        raise ValueError(str(exc)) from exc
    normalized_originals = _normalize_originals(list(originals or []))

    db = SessionLocal()
    directory = None
    try:
        existing = _find_existing(db, student.id, slug, pack_id=pack_id)
        if existing is not None:
            # A submission created today before this feature shipped (or a
            # student who filled the answer card first) can still attach the
            # original worksheets without opening a second grading record.
            if normalized_originals and _attach_originals(existing, normalized_originals):
                db.commit()
                db.refresh(existing)
            return existing, False

        student_part = str(student.student_uuid or f"student-{student.id}")
        batch = uuid.uuid4().hex
        directory = UPLOAD_ROOT / student_part / batch
        directory.mkdir(parents=True, exist_ok=True)
        filename = f"sheet{normalized.extension}"
        target = directory / filename
        target.write_bytes(normalized.data)
        url_prefix = f"/static/uploads/homework/{student_part}/{batch}"
        image_path = f"{url_prefix}/{filename}"
        original_rows = _write_original_files(directory, url_prefix, normalized_originals)

        row = HomeworkSubmission(
            student_id=student.id,
            student_uuid=student_part,
            district_slug=slug,
            district_name=name,
            pack_id=pack_id,
            image_path=image_path,
            image_sha256=hashlib.sha256(raw).hexdigest(),
            original_images_json=json.dumps(original_rows, ensure_ascii=False),
            status="queued",
            stage="queued",
            total_count=total_count,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row, True
    except Exception:
        db.rollback()
        if directory is not None:
            shutil.rmtree(directory, ignore_errors=True)
        raise
    finally:
        db.close()


def _normalize_verdict(value: object) -> str:
    text = str(value or "").strip().lower()
    if text in {"correct", "right", "true", "对", "正确"}:
        return "correct"
    if text in {"wrong", "incorrect", "false", "错", "错误"}:
        return "wrong"
    if text in {"ignored", "ignore", "exempt", "忽略", "免做"}:
        return "ignored"
    return "unreadable"


def _normalize_answer_text(value: object) -> str:
    text = str(value or "").strip().upper()
    return (
        text.replace(" ", "")
        .replace("\u3000", "")
        .replace("，", ",")
        .replace("．", ".")
        .replace("（", "(")
        .replace("）", ")")
    )


def _choice_letter(value: object) -> str | None:
    text = str(value or "").strip().upper()
    if not text or len(text) > 40:
        return None
    letters = re.findall(r"(?<![A-Z])[A-D](?![A-Z])", text)
    if len(set(letters)) != 1:
        return None
    return letters[0]


def _count_items(
    items: list[dict],
    total: int,
    key_questions: dict[int, dict] | None = None,
) -> tuple[list[dict], int, int, int]:
    by_number: dict[int, dict] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            number = int(item.get("number"))
        except (TypeError, ValueError):
            continue
        if number < 1 or number > total or number in by_number:
            continue
        by_number[number] = {
            "number": number,
            "student_answer": str(item.get("student_answer") or "")[:1000],
            "verdict": _normalize_verdict(item.get("verdict")),
        }
    result: list[dict] = []
    correct = 0
    unreadable = 0
    for number in range(1, total + 1):
        item = by_number.get(number)
        if item is None:
            item = {"number": number, "student_answer": "", "verdict": "unreadable"}
        # Deterministic safety net for choice letters: the model can misread the
        # key image (e.g. see D as C), so an unambiguous key letter overrides
        # the model verdict in both directions.
        if key_questions:
            key = key_questions.get(number) or {}
            if key.get("type") == "choice":
                key_letter = _choice_letter(key.get("answer_text"))
                student_letter = _choice_letter(item.get("student_answer"))
                if key_letter and student_letter:
                    item["verdict"] = "correct" if key_letter == student_letter else "wrong"
            elif item["verdict"] != "correct":
                key_text = _normalize_answer_text(key.get("answer_text"))
                student_text = _normalize_answer_text(item.get("student_answer"))
                if key_text and student_text and key_text == student_text:
                    item["verdict"] = "correct"
        result.append(item)
        if item["verdict"] == "correct":
            correct += 1
        elif item["verdict"] == "unreadable":
            unreadable += 1
    wrong = total - correct
    return result, correct, wrong, unreadable


def _call_grader(row: HomeworkSubmission, context: dict) -> dict:
    image_path = _resolve_image_file(row.image_path)
    key_path = Path(context.get("key_path") or key_image_path(row.district_slug))
    if not image_path.is_file():
        raise RuntimeError("学生答题卡图片不存在")
    if not key_path.is_file():
        raise RuntimeError("找不到本次作业的教师答案卡")

    def post_once():
        with image_path.open("rb") as student_file, key_path.open("rb") as key_file:
            return requests.post(
                f"{GRADER_URL}/api/answer-sheet/grade",
                data={
                    "district": context["name"],
                    "question_count": str(context["count"]),
                },
                files={
                    "student_image": (image_path.name, student_file, "image/png"),
                    "key_image": (key_path.name, key_file, "image/png"),
                },
                timeout=GRADER_TIMEOUT,
            )

    with _GRADE_SEMAPHORE:
        try:
            response = post_once()
        except requests.RequestException:
            # The grader may not have been started yet on this machine.
            from mathbank.homework_grader_runtime import ensure_grader_running

            runtime = ensure_grader_running()
            if not runtime.get("available"):
                raise RuntimeError(
                    "批改模块未能启动或无法访问；请检查 .system_generated/homework_grader.log"
                )
            response = post_once()
    if response.status_code != 200:
        try:
            detail = response.json().get("error") or response.text[:500]
        except Exception:
            detail = response.text[:500]
        raise RuntimeError(f"批改模块返回 HTTP {response.status_code}：{detail}")
    payload = response.json()
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise RuntimeError("批改模块没有返回逐题结果")
    return payload


def grade_submission(submission_id: int) -> None:
    """Synchronously grade one submission; callers run it in a daemon thread."""
    ensure_table()

    db = SessionLocal()
    try:
        db.execute(text("BEGIN IMMEDIATE"))
        row = _live_submissions(db).filter_by(id=submission_id).first()
        if row is None or row.status != "queued":
            return
        context = _context_for(db, row)
        if context is None:
            row.status = "failed"
            row.stage = "failed"
            row.error_message = "本次作业配置已不存在" if int(row.pack_id or 0) == 0 else "今日作业题包已不存在"
            row.updated_at = utcnow()
            db.commit()
            return

        row.status = "validating"
        row.stage = "validating"
        row.error_message = ""
        row.updated_at = utcnow()
        db.commit()

        row.status = "grading"
        row.stage = "grading"
        row.updated_at = utcnow()
        db.commit()

        payload = _call_grader(row, context)
        key_questions = context.get("questions") or {}
        items, correct, wrong, unreadable = _count_items(
            payload.get("items") or [], int(context["count"]), key_questions
        )

        row.result_json = json.dumps(items, ensure_ascii=False)
        row.total_count = int(context["count"])
        row.correct_count = correct
        row.wrong_count = wrong
        row.unreadable_count = unreadable
        row.status = "completed"
        row.stage = "completed"
        row.error_message = ""
        row.updated_at = utcnow()
        db.commit()
        # 选填作业批改完成也发 1 枚硬币（2026-12-01 老师要求「选填也可能发硬币」）。
        # 同一份提交靠 student_coin_ledger 的唯一键幂等，老师改判/重交不会重复发；
        # 发币失败只打日志，绝不能影响批改结果。
        try:
            from mathbank import coin_rewards

            coin_rewards.award_selection_homework(int(row.id))
        except Exception as exc:  # noqa: BLE001
            print(
                f"[硬币] 选填提交 {row.id} 发币失败：{type(exc).__name__}: {exc}",
                flush=True,
            )
        try:
            _sync_wrong_entries(db, row)
        except Exception:
            db.rollback()
        try:
            _sync_homework_bkt(db, row, context)
        except Exception:
            db.rollback()
    except Exception as exc:
        db.rollback()
        try:
            db.execute(text("BEGIN IMMEDIATE"))
            row = _live_submissions(db).filter_by(id=submission_id).first()
            if row is not None:
                row.status = "failed"
                row.stage = "failed"
                row.error_message = str(exc)[:2000]
                row.updated_at = utcnow()
                db.commit()
        except Exception:
            db.rollback()
    finally:
        db.close()


def start_grading(submission_id: int) -> None:
    thread = threading.Thread(
        target=grade_submission,
        args=(submission_id,),
        name=f"homework-grade-{submission_id}",
        daemon=True,
    )
    thread.start()


def list_submissions(
    *,
    district_slug: str = "",
    student_id: int | None = None,
    status: str = "",
    limit: int = 200,
) -> list[dict]:
    ensure_table()
    db = SessionLocal()
    try:
        query = _live_submissions(db)
        if district_slug:
            query = query.filter(HomeworkSubmission.district_slug == district_slug)
        if student_id:
            query = query.filter(HomeworkSubmission.student_id == student_id)
        if status:
            query = query.filter(HomeworkSubmission.status == status)
        rows = query.order_by(HomeworkSubmission.id.desc()).limit(max(1, min(limit, 500))).all()
        result = []
        for row in rows:
            item = _new_submission_dict(row)
            student = db.query(Student).filter_by(id=row.student_id).first()
            item["student_name"] = student.name if student else f"学生 {row.student_id}"
            result.append(item)
        return result
    finally:
        db.close()


def get_submission_for_student(submission_id: int, student_id: int) -> dict | None:
    ensure_table()
    db = SessionLocal()
    try:
        row = _live_submissions(db).filter_by(id=submission_id).first()
        if row is None or row.student_id != student_id:
            return None
        return submission_detail(row)
    finally:
        db.close()


def get_submission(submission_id: int) -> dict | None:
    ensure_table()
    db = SessionLocal()
    try:
        row = _live_submissions(db).filter_by(id=submission_id).first()
        if row is None:
            return None
        payload = submission_detail(row)
        student = db.query(Student).filter_by(id=row.student_id).first()
        payload["student_name"] = student.name if student else f"学生 {row.student_id}"
        return payload
    finally:
        db.close()


def student_history(student_id: int, limit: int = 50) -> list[dict]:
    ensure_table()
    db = SessionLocal()
    try:
        rows = (
            _live_submissions(db)
            .filter(HomeworkSubmission.student_id == student_id)
            .order_by(HomeworkSubmission.id.desc())
            .limit(max(1, min(limit, 100)))
            .all()
        )
        return [_new_submission_dict(row) for row in rows]
    finally:
        db.close()


def override_item(submission_id: int, number: int, verdict: str, note: str = "") -> dict | None:
    ensure_table()
    normalized = _normalize_verdict(verdict)
    db = SessionLocal()
    try:
        db.execute(text("BEGIN IMMEDIATE"))
        row = _live_submissions(db).filter_by(id=submission_id).first()
        if row is None:
            return None
        context = _context_for(db, row) or {"count": row.total_count}
        total = int(context.get("count") or row.total_count or 0)
        if number < 1 or number > total:
            raise ValueError("题号超出本次作业范围")
        items = _parse_items(row.result_json)
        by_number = {int(item.get("number")): item for item in items if isinstance(item, dict) and str(item.get("number", "")).isdigit()}
        item = by_number.get(number)
        if item is None:
            item = {"number": number, "student_answer": "", "verdict": normalized}
            items.append(item)
        else:
            item["verdict"] = normalized
        items.sort(key=lambda item: int(item.get("number") or 0))
        ignored_numbers = {
            int(item.get("number"))
            for item in items
            if isinstance(item, dict) and item.get("verdict") == "ignored"
        }
        valid_total = max(0, total - len(ignored_numbers))
        correct = sum(
            1 for item in items
            if item.get("verdict") == "correct" and int(item.get("number") or 0) not in ignored_numbers
        )
        unreadable = sum(
            1 for item in items
            if item.get("verdict") == "unreadable" and int(item.get("number") or 0) not in ignored_numbers
        )
        row.result_json = json.dumps(items, ensure_ascii=False)
        row.total_count = valid_total
        row.correct_count = correct
        row.wrong_count = valid_total - correct
        row.unreadable_count = unreadable
        overrides = _parse_overrides(row.overrides_json)
        overrides[str(number)] = {
            "verdict": normalized,
            "note": str(note or "")[:500],
            "at": utcnow().isoformat() + "Z",
        }
        row.overrides_json = json.dumps(overrides, ensure_ascii=False)
        row.reviewed_at = utcnow()
        row.reviewed_by = "teacher"
        row.updated_at = utcnow()
        db.commit()
        try:
            _sync_wrong_entries(db, row)
        except Exception:
            db.rollback()
        try:
            _sync_homework_bkt(db, row, context)
        except Exception:
            db.rollback()
        return submission_detail(row)
    finally:
        db.close()


def reopen_submission(submission_id: int) -> dict | None:
    ensure_table()
    db = SessionLocal()
    try:
        db.execute(text("BEGIN IMMEDIATE"))
        row = _live_submissions(db).filter_by(id=submission_id).first()
        if row is None:
            return None
        if row.status in _GRADING_STATUSES:
            raise SubmissionBusyError("正在批改，请等批改结束后再允许重交")
        row.status = "reopened"
        row.stage = "reopened"
        row.updated_at = utcnow()
        db.commit()
        return submission_detail(row)
    finally:
        db.close()




def delete_submission(submission_id: int) -> bool:
    """Remove one submission from active use without recycling its ID.

    Keep the original record and photos for administrative recovery. The ID
    must not be reused by SQLite: notifications, rewards and old links use it.
    """
    from mathbank.bkt_service import remove_homework_attempts

    ensure_table()
    with SessionLocal() as db:
        db.execute(text("BEGIN IMMEDIATE"))
        row = _live_submissions(db).filter_by(id=submission_id).first()
        if row is None:
            return False
        if row.status in _GRADING_STATUSES:
            raise SubmissionBusyError("正在批改，请等批改结束后再删除")
        row.status = row.stage = DELETED_STATUS
        row.updated_at = utcnow()
        db.query(HomeworkWrongEntry).filter_by(submission_id=row.id, student_id=row.student_id).delete()
        remove_homework_attempts(db, submission_id=int(row.id), student_id=int(row.student_id))
        db.commit()
        return True


def _cloud_config() -> tuple[str, str]:
    if not CLOUD_SYNC_CONFIG.is_file():
        raise ValueError("未配置生产题库地址；请先创建 .system_generated/homework_cloud.json")
    try:
        data = json.loads(CLOUD_SYNC_CONFIG.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError("生产题库配置格式错误") from exc
    base = str(data.get("base_url") or "").rstrip("/")
    token = str(data.get("local_token") or "").strip()
    if not base or not token:
        raise ValueError("生产题库配置缺少 base_url 或 local_token")
    return base, token


def _parse_remote_time(value: object) -> datetime:
    text = str(value or "").strip()
    if not text:
        return utcnow()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return utcnow()


def sync_from_cloud() -> dict:
    """Pull production homework submissions into the local teacher archive.

    This is a one-way convenience copy for local review: the local database and
    static image store are separate from production.  Rows are de-duplicated by
    the production image SHA-256, so pressing the button repeatedly is safe.
    """

    ensure_table()
    base, token = _cloud_config()
    headers = {"X-Local-Token": token}
    imported = 0
    skipped = 0
    errors: list[str] = []

    try:
        listing = requests.get(
            f"{base}/api/homework/submissions?limit=500",
            headers=headers,
            timeout=30,
        )
        if listing.status_code != 200:
            raise ValueError(f"生产题库返回 HTTP {listing.status_code}")
        items = listing.json().get("items") or []
    except Exception as exc:
        raise ValueError(f"无法读取生产题库列表：{exc}") from exc

    db = SessionLocal()
    try:
        for item in items:
            remote_id = item.get("id")
            if remote_id is None:
                continue
            try:
                detail_response = requests.get(
                    f"{base}/api/homework/submissions/{remote_id}",
                    headers=headers,
                    timeout=30,
                )
                if detail_response.status_code != 200:
                    errors.append(f"#{remote_id} HTTP {detail_response.status_code}")
                    continue
                detail = detail_response.json()
                sha = str(detail.get("image_sha256") or "").strip()
                if sha and db.query(HomeworkSubmission).filter_by(image_sha256=sha).first():
                    skipped += 1
                    continue

                student_name = str(detail.get("student_name") or "").strip() or "未知学生"
                student = db.query(Student).filter(Student.name == student_name).first()
                if student is None:
                    student = Student(
                        name=student_name,
                        student_uuid=str(detail.get("student_uuid") or uuid.uuid4().hex),
                    )
                    db.add(student)
                    db.commit()
                    db.refresh(student)

                image_url = str(detail.get("image_url") or "")
                if not image_url:
                    errors.append(f"#{remote_id} 没有图片地址")
                    continue
                if image_url.startswith("http://") or image_url.startswith("https://"):
                    remote_image_url = image_url
                else:
                    remote_image_url = f"{base}{image_url}"
                image_response = requests.get(remote_image_url, timeout=60)
                if image_response.status_code != 200 or not image_response.content:
                    errors.append(f"#{remote_id} 图片下载失败 HTTP {image_response.status_code}")
                    continue
                try:
                    normalized = normalize_raster_image(image_response.content)
                except InvalidImageError as exc:
                    errors.append(f"#{remote_id} 图片无效：{exc}")
                    continue

                student_part = str(student.student_uuid or f"student-{student.id}")
                batch = uuid.uuid4().hex
                directory = UPLOAD_ROOT / student_part / batch
                directory.mkdir(parents=True, exist_ok=True)
                filename = f"sheet{normalized.extension}"
                local_path = directory / filename
                local_path.write_bytes(normalized.data)
                image_path = f"/static/uploads/homework/{student_part}/{batch}/{filename}"

                original_rows: list[dict] = []
                for index, original in enumerate(detail.get("original_images") or [], start=1):
                    original_url = (
                        str(original.get("url") or "") if isinstance(original, dict) else str(original or "")
                    )
                    if not original_url:
                        continue
                    if original_url.startswith(("http://", "https://")):
                        remote_original_url = original_url
                    else:
                        remote_original_url = f"{base}{original_url}"
                    try:
                        original_response = requests.get(remote_original_url, timeout=60)
                        if original_response.status_code != 200 or not original_response.content:
                            errors.append(f"#{remote_id} 原稿 {index} 下载失败 HTTP {original_response.status_code}")
                            continue
                        normalized_original = normalize_raster_image(original_response.content)
                    except (requests.RequestException, InvalidImageError) as exc:
                        errors.append(f"#{remote_id} 原稿 {index} 无效：{exc}")
                        continue
                    original_name = f"original-{index}{normalized_original.extension}"
                    (directory / original_name).write_bytes(normalized_original.data)
                    original_rows.append({
                        "url": f"/static/uploads/homework/{student_part}/{batch}/{original_name}",
                        "sha256": hashlib.sha256(normalized_original.data).hexdigest(),
                        "bytes": len(normalized_original.data),
                        "width": int(normalized_original.width),
                        "height": int(normalized_original.height),
                    })

                row = HomeworkSubmission(
                    student_id=student.id,
                    student_uuid=student_part,
                    district_slug=str(detail.get("district_slug") or item.get("district_slug") or ""),
                    district_name=str(detail.get("district_name") or item.get("district_name") or ""),
                    image_path=image_path,
                    image_sha256=sha or hashlib.sha256(image_response.content).hexdigest(),
                    original_images_json=json.dumps(original_rows, ensure_ascii=False),
                    status=str(detail.get("status") or "completed"),
                    stage=str(detail.get("stage") or "completed"),
                    total_count=int(detail.get("total_count") or 0),
                    correct_count=int(detail.get("correct_count") or 0),
                    wrong_count=int(detail.get("wrong_count") or 0),
                    unreadable_count=int(detail.get("unreadable_count") or 0),
                    result_json=json.dumps(detail.get("result") or [], ensure_ascii=False),
                    overrides_json=json.dumps(detail.get("overrides") or {}, ensure_ascii=False),
                    error_message=str(detail.get("error_message") or ""),
                    created_at=_parse_remote_time(detail.get("created_at") or item.get("created_at")),
                    updated_at=utcnow(),
                )
                db.add(row)
                db.commit()
                try:
                    _sync_wrong_entries(db, row)
                except Exception:
                    db.rollback()
                imported += 1
            except Exception as exc:
                db.rollback()
                errors.append(f"#{remote_id} {exc}")
        return {"imported": imported, "skipped": skipped, "errors": errors[:20]}
    finally:
        db.close()




def _dismissed_wrong_numbers(db, row: HomeworkSubmission) -> set[int]:
    """Return the teacher-deleted question numbers of one submission.

    错题本先于作业模块部署、或旧库尚未自愈建表时，按“没有墓碑”处理，不能拖垮
    正常批改同步。
    """

    try:
        rows = db.query(HomeworkWrongDismissal.question_number).filter_by(
            submission_id=int(row.id)
        ).all()
    except Exception as exc:  # noqa: BLE001 - 表不存在时同步照常进行
        if "no such table" in str(exc).lower():
            return set()
        raise
    return {int(value or 0) for value, in rows}


def dismiss_wrong_entries(
    db, student_id: int, entry_ids: list[int], *, reason: str = "wrong_book_batch",
) -> dict:
    """Remove wrong-book entries for one student and remember the dismissal.

    The caller owns the transaction.  Only the wrong-book archive changes: the
    graded submission, its result and the bank question stay untouched.
    """

    wanted = {int(value) for value in entry_ids if str(value).strip().isdigit()}
    entries = []
    if wanted:
        entries = (
            db.query(HomeworkWrongEntry)
            .filter(
                HomeworkWrongEntry.student_id == int(student_id),
                HomeworkWrongEntry.id.in_(sorted(wanted)),
            )
            .all()
        )
    found = {int(entry.id) for entry in entries}
    for entry in entries:
        existing = (
            db.query(HomeworkWrongDismissal)
            .filter_by(
                student_id=int(entry.student_id),
                submission_id=int(entry.submission_id),
                question_number=int(entry.question_number),
            )
            .first()
        )
        if existing is None:
            db.add(HomeworkWrongDismissal(
                student_id=int(entry.student_id),
                submission_id=int(entry.submission_id),
                question_number=int(entry.question_number),
                reason=str(reason or "wrong_book_batch")[:50],
            ))
        db.delete(entry)
    return {
        "deleted": [str(entry.id) for entry in entries],
        "failed": [str(value) for value in sorted(wanted - found)],
    }




def _sync_wrong_entries(db, row: HomeworkSubmission, *, commit: bool = True) -> None:
    """Rebuild the student wrong-question archive for one submission.

    Entries are the current ``wrong`` items only; correcting or ignoring a
    question removes it.  The original submission/result remains untouched.
    """

    # 已归档的 Markdown 是历史快照：题库原题被删除或暂时取不到时，不能把整条错题
    # 从错题本里抹掉，必须沿用上次归档内容。
    previous_entries = {
        int(entry.question_number): entry
        for entry in db.query(HomeworkWrongEntry).filter_by(submission_id=row.id).all()
    }
    db.query(HomeworkWrongEntry).filter_by(submission_id=row.id).delete(synchronize_session=False)
    # Check after taking the SQLite writer lock so a late export or grader
    # cannot recreate wrong-book entries for a deleted submission.
    if db.query(HomeworkSubmission.status).filter_by(id=row.id).scalar() == DELETED_STATUS:
        if commit:
            db.commit()
        return
    dismissed_numbers = _dismissed_wrong_numbers(db, row)
    # 老师逐题备注写在批改记录 overrides_json 里（改判时那条 prompt）。错题本条目必须
    # 跟着带上，否则模块七「导出本次错题」/ 错题本 Word 里看不到老师写的批注。
    overrides = _parse_overrides(row.overrides_json)
    context = _context_for(db, row) or {}
    questions = context.get("questions") or {}
    is_daily = int(row.pack_id or 0) > 0
    for item in _parse_items(row.result_json):
        if not isinstance(item, dict) or item.get("verdict") != "wrong":
            continue
        try:
            number = int(item.get("number"))
        except (TypeError, ValueError):
            continue
        if number in dismissed_numbers:
            # 教师已在错题本里手动删除这一道：重新同步不能把它加回来。
            continue
        question = questions.get(number) or {}
        fields = {
            "question_id": 0,
            "stem_markdown": "",
            "options_markdown": "",
            "answer_markdown": "",
            "explanation_markdown": "",
        }
        if is_daily:
            bank_question = None
            question_id = int(question.get("question_id") or 0)
            if question_id:
                bank_question = db.query(Question).filter_by(id=question_id).first()
            if bank_question is None:
                previous = previous_entries.get(number)
                if previous is None or not str(previous.stem_markdown or "").strip():
                    # 没有历史快照可复用：宁可少一条错题，也不能写一条空壳。
                    continue
                fields = {
                    "question_type": previous.question_type,
                    "stem_html": previous.stem_html,
                    "options_html": previous.options_html,
                    "answer_html": previous.answer_html,
                    "explanation_html": previous.explanation_html,
                    "answer_text": previous.answer_text,
                    "question_id": int(previous.question_id or 0),
                    "stem_markdown": previous.stem_markdown,
                    "options_markdown": previous.options_markdown,
                    "answer_markdown": previous.answer_markdown,
                    "explanation_markdown": previous.explanation_markdown,
                }
            else:
                stem_text, options_text = homework_question_plain(bank_question)
                answer_plain = homework_answer_text(bank_question)
                explanation_plain = homework_plain_text(bank_question.answer_markdown or "")
                stem_markdown, option_markdown = homework_question_markdown(bank_question)
                fields = {
                    "question_type": "choice" if bank_question.question_type == "single_choice" else "fill",
                    "stem_html": stem_text.replace("\n", "<br>"),
                    "options_html": options_text,
                    "answer_html": answer_plain,
                    "explanation_html": explanation_plain,
                    "answer_text": answer_plain,
                    # 原始 Markdown：Word 导出用 Pandoc 转原生公式，网页用 KaTeX 渲染。
                    "question_id": int(bank_question.id),
                    "stem_markdown": stem_markdown,
                    "options_markdown": "\n".join(option_markdown),
                    "answer_markdown": homework_answer_markdown(bank_question),
                    "explanation_markdown": str(bank_question.answer_markdown or "").strip(),
                }
        else:
            fields = {
                "question_id": 0,
                "stem_markdown": "",
                "options_markdown": "",
                "answer_markdown": "",
                "explanation_markdown": "",
                "question_type": str(question.get("type") or ""),
                "stem_html": str(question.get("stem_html") or question.get("stem_plain") or ""),
                "options_html": str(question.get("options_html") or ""),
                "answer_html": str(question.get("answer_html") or ""),
                "explanation_html": str(question.get("explanation_html") or ""),
                "answer_text": str(question.get("answer_text") or ""),
            }
        db.add(HomeworkWrongEntry(
            student_id=row.student_id,
            student_uuid=row.student_uuid or "",
            submission_id=row.id,
            district_slug=row.district_slug,
            district_name=row.district_name,
            question_number=number,
            question_type=fields["question_type"],
            question_id=fields["question_id"],
            teacher_note=_teacher_note_for(number, overrides, previous_entries),
            stem_markdown=fields["stem_markdown"],
            options_markdown=fields["options_markdown"],
            answer_markdown=fields["answer_markdown"],
            explanation_markdown=fields["explanation_markdown"],
            stem_html=fields["stem_html"],
            options_html=fields["options_html"],
            answer_html=fields["answer_html"],
            explanation_html=fields["explanation_html"],
            answer_text=fields["answer_text"],
            student_answer=str(item.get("student_answer") or ""),
            submitted_at=row.created_at,
        ))
    if commit:
        db.commit()


_WRONG_BACKFILLED = False


def _sync_homework_bkt(db, row: HomeworkSubmission, context: dict) -> None:
    """Feed the graded homework into BKT after the teacher's edits settle."""

    from mathbank.bkt_service import active_graph_version, record_homework_attempts

    # The caller has committed its grading update. Start a new writer
    # transaction and re-read the submission before recording derived evidence.
    db.execute(text("BEGIN IMMEDIATE"))
    if db.query(HomeworkSubmission.status).filter_by(id=row.id).scalar() == DELETED_STATUS:
        db.rollback()
        return
    graph_version = active_graph_version(db)
    if not graph_version:
        db.rollback()
        return
    questions = context.get("questions") or {}
    records: list[tuple[int, int, bool]] = []
    for item in _parse_items(row.result_json):
        if not isinstance(item, dict) or item.get("verdict") not in {"correct", "wrong"}:
            continue
        try:
            number = int(item.get("number"))
        except (TypeError, ValueError):
            continue
        question = questions.get(number) or {}
        question_id = int(question.get("question_id") or 0)
        if not question_id:
            continue
        records.append((number, question_id, item.get("verdict") == "correct"))
    if not records:
        db.rollback()
        return
    answered_at_ms = int((row.created_at or utcnow()).replace(tzinfo=timezone.utc).timestamp() * 1000)
    record_homework_attempts(
        db,
        submission_id=int(row.id),
        student_id=int(row.student_id),
        records=records,
        graph_version=graph_version,
        answered_at_ms=answered_at_ms,
    )


def _backfill_wrong_entries(db) -> None:
    global _WRONG_BACKFILLED
    if _WRONG_BACKFILLED:
        return
    rows = db.query(HomeworkSubmission).filter(HomeworkSubmission.status == "completed").all()
    for row in rows:
        _sync_wrong_entries(db, row, commit=False)
    db.commit()
    _WRONG_BACKFILLED = True


def wrong_book_students() -> list[dict]:
    ensure_table()
    db = SessionLocal()
    try:
        _backfill_wrong_entries(db)
        rows = (
            db.query(HomeworkWrongEntry.student_id, Student.name)
            .join(Student, Student.id == HomeworkWrongEntry.student_id)
            .group_by(HomeworkWrongEntry.student_id, Student.name)
            .all()
        )
        result = []
        for student_id, name in rows:
            count = db.query(HomeworkWrongEntry).filter_by(student_id=student_id).count()
            last = (
                db.query(HomeworkWrongEntry)
                .filter_by(student_id=student_id)
                .order_by(HomeworkWrongEntry.submitted_at.desc(), HomeworkWrongEntry.id.desc())
                .first()
            )
            result.append({
                "student_id": student_id,
                "student_name": name,
                "wrong_count": count,
                "last_submitted_at": last.submitted_at.isoformat() + "Z" if last and last.submitted_at else None,
            })
        result.sort(key=lambda item: item["last_submitted_at"] or "", reverse=True)
        return result
    finally:
        db.close()


def wrong_book_for_student(student_id: int) -> dict | None:
    ensure_table()
    db = SessionLocal()
    try:
        student = db.query(Student).filter_by(id=student_id).first()
        if student is None:
            return None
        _backfill_wrong_entries(db)
        entries = (
            db.query(HomeworkWrongEntry)
            .filter_by(student_id=student_id)
            .order_by(HomeworkWrongEntry.submitted_at.desc(), HomeworkWrongEntry.question_number.asc())
            .all()
        )
        images = _entry_image_map(db, entries)
        items = [
            _wrong_entry_dict(entry, image_paths=images.get(int(entry.question_id or 0), []))
            for entry in entries
        ]
        return {
            "student_id": student.id,
            "student_name": student.name,
            "wrong_count": len(items),
            "items": items,
        }
    finally:
        db.close()



_ANSWER_CONNECTORS = {"或", "、", ",", "，", "/", "和", "与", "及"}


def _answer_label(value: object) -> str:
    text = re.sub(r"<[^>]+>", "", str(value or "")).strip()
    if text in _ANSWER_CONNECTORS:
        return ""
    return text

def _entry_image_map(db, entries) -> dict[int, list[str]]:
    """把错题条目的题库题号 → 登记配图（``questions.image_paths``）一次查出来。"""

    ids = sorted({int(entry.question_id or 0) for entry in entries if int(entry.question_id or 0) > 0})
    if not ids:
        return {}
    # image_paths 是 ORM 属性（底层列名 image_paths，映射在 _image_paths），按列取再解析。
    rows = db.query(Question.id, Question._image_paths).filter(Question.id.in_(ids)).all()
    result: dict[int, list[str]] = {}
    for question_id, raw in rows:
        try:
            value = json.loads(raw or "[]")
        except (TypeError, ValueError):
            value = []
        result[int(question_id)] = [str(path) for path in value] if isinstance(value, list) else []
    return result


def _wrong_entry_dict(entry: HomeworkWrongEntry, *, image_paths=None) -> dict:
    question_id = int(entry.question_id or 0)
    # 「勾进讲义」用的题号：有题库题号就用题库题号；图片批改（一模留档）没有题号，
    # 用负的错题条目 id 代表「按答案册内容排版」的题，见 handout_api 的错题复习。
    pick_id = question_id
    if pick_id <= 0:
        pick_id = -int(entry.id) if (entry.stem_html or entry.stem_markdown) else 0
    return {
        "id": entry.id,
        "submission_id": entry.submission_id,
        "district_slug": entry.district_slug,
        "district_name": entry.district_name,
        "question_number": entry.question_number,
        "question_type": entry.question_type,
        "question_id": question_id,
        "pick_id": pick_id,
        "content_only": pick_id < 0,
        # 每日作业保留题库原始 Markdown：网页用 KaTeX 渲染，Word 转原生公式。
        "stem_markdown": entry.stem_markdown or "",
        "options_markdown": entry.options_markdown or "",
        "answer_markdown": entry.answer_markdown or "",
        "explanation_markdown": entry.explanation_markdown or "",
        # 题库登记的配图（题干只写「如图」、图片单独存 image_paths 时 Markdown 里没有）。
        "image_paths": list(image_paths or []),
        "written_homework_id": int(entry.written_homework_id or 0),
        "teacher_note": entry.teacher_note or "",
        "stem_html": entry.stem_html,
        "options_html": entry.options_html,
        "answer_html": entry.answer_html,
        "explanation_html": entry.explanation_html,
        "answer_text": entry.answer_text,
        "answer_label": _answer_label(entry.answer_text or entry.answer_html),
        "student_answer": entry.student_answer,
        "submitted_at": entry.submitted_at.isoformat() + "Z" if entry.submitted_at else None,
    }


# ---------------------------------------------------------------------------
# 图片批改错题 → 讲义可排的 Markdown
#
# 「2026 一模 选择填空」留档的题干 / 答案 / 解析是 Word 导出的 HTML：正文是文字，
# 公式与几何图各是一张 PNG（`assets/f_rId…png` / `i_rId…png`）。这些题没有录进
# 题库，作业错题本里 question_id = 0，以前因此排不进讲义。老师要求勾上就能带进
# 「错题复习」，所以这里把答案册 HTML 转成讲义引擎认的 Markdown：
#   · 公式图 → 行内图片；几何图 → 独立成段的图片
#   · 宽度按 HTML 里标的 pt 高度/宽度换算成 cm，交给讲义引擎限宽
# 图片用绝对路径（Word/PDF 由 pandoc 直接读取）；网页预览再用
# ``handout_url_markdown`` 换成 ``/api/homework/assets/…``。
# ---------------------------------------------------------------------------
YIMO_ASSET_DIR = RESOURCE_DIR / "assets"

_HTML_IMG_RE = re.compile(r"<img\b[^>]*>", re.I)
_HTML_SRC_RE = re.compile(r'src="([^"]+)"', re.I)
_HTML_CLASS_RE = re.compile(r'class="([^"]*)"', re.I)
_HTML_STYLE_RE = re.compile(r'style="([^"]*)"', re.I)
_HTML_HEIGHT_RE = re.compile(r"height:\s*([0-9.]+)pt", re.I)
_HTML_WIDTH_RE = re.compile(r"width:\s*([0-9.]+)pt", re.I)
# 版心宽度（讲义 A4 正文约 16cm），再宽就压到版心内
MAX_FIGURE_WIDTH_CM = 15.8


def _image_width_cm(path: str, height_pt: str | None, width_pt: str | None) -> str:
    """答案册图片的 pt 尺寸 → 版心内的 cm 宽度；量不出来就不限宽。"""

    try:
        from PIL import Image

        with Image.open(path) as image:
            pixel_width, pixel_height = image.size
    except Exception:  # noqa: BLE001 - 图片坏了就让 pandoc 用默认尺寸
        return ""
    if pixel_height <= 0 or pixel_width <= 0:
        return ""
    if height_pt:
        try:
            width = float(height_pt) * pixel_width / pixel_height
        except (TypeError, ValueError):
            return ""
    elif width_pt:
        try:
            width = float(width_pt)
        except (TypeError, ValueError):
            return ""
    else:
        width = pixel_width * 0.75  # 96dpi 的像素 → pt
    return f"{min(width * 2.54 / 72.0, MAX_FIGURE_WIDTH_CM):.2f}"


def answer_html_to_markdown(text: str) -> tuple[str, dict]:
    """答案册 HTML → (Markdown, {绝对路径: 宽度cm})。"""

    widths: dict[str, str] = {}

    def replace_image(match: re.Match) -> str:
        tag = match.group(0)
        src = _HTML_SRC_RE.search(tag)
        if src is None:
            return ""
        name = Path(html.unescape(src.group(1))).name
        path = YIMO_ASSET_DIR / name
        if not name or not path.is_file():
            return ""
        style = _HTML_STYLE_RE.search(tag)
        style_text = style.group(1) if style else ""
        height = _HTML_HEIGHT_RE.search(style_text)
        width = _HTML_WIDTH_RE.search(style_text)
        width_cm = _image_width_cm(str(path), height.group(1) if height else None,
                                   width.group(1) if width else None)
        if width_cm:
            widths[str(path)] = width_cm
        classes = _HTML_CLASS_RE.search(tag)
        is_figure = bool(classes and "fig" in classes.group(1))
        markdown = f"![]({path})"
        return f"\n\n{markdown}\n\n" if is_figure else markdown

    text = _HTML_IMG_RE.sub(replace_image, text or "")
    text = re.sub(r"<br\s*/?>", "\n\n", text, flags=re.I)
    text = re.sub(r"</?p[^>]*>", "\n\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text).replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip(), widths


_MARKDOWN_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")


def image_heights_pt(markdown: str, widths: dict | None = None) -> dict[str, float]:
    """网页预览用：每张图按答案册原尺寸的 pt 高度（文件名 → pt）。

    讲义 Word/PDF 只限宽，网页预览要把图片按原大小插在文字中间，才知道该显示多高。
    """

    heights: dict[str, float] = {}
    for match in _MARKDOWN_IMAGE_RE.finditer(markdown or ""):
        path = match.group(1)
        width_cm = (widths or {}).get(path)
        if not width_cm:
            continue
        try:
            from PIL import Image

            with Image.open(path) as image:
                pixel_width, pixel_height = image.size
        except Exception:  # noqa: BLE001 - 读不到就不给高度，前端用默认 14pt
            continue
        if not pixel_width:
            continue
        height_pt = float(width_cm) * 28.3465 * pixel_height / pixel_width
        heights[os.path.basename(path)] = round(height_pt, 1)
    return heights


def handout_url_markdown(markdown: str) -> str:
    """讲义 Markdown 里的答案册绝对路径 → 网页可访问的静态接口地址。"""

    prefix = str(YIMO_ASSET_DIR)
    return str(markdown or "").replace(f"]({prefix}/", "](/api/homework/assets/")


def wrong_entry_content(entry_id: int) -> dict | None:
    """图片批改（无题库题号）错题的讲义内容；没有可排的内容时返回 None。"""

    try:
        entry_id = int(entry_id)
    except (TypeError, ValueError):
        return None
    if entry_id <= 0:
        return None
    db = SessionLocal()
    try:
        entry = db.query(HomeworkWrongEntry).filter_by(id=entry_id).first()
        if entry is None or int(entry.question_id or 0) > 0:
            return None
        widths: dict[str, str] = {}
        if (entry.stem_markdown or "").strip():
            content = entry.stem_markdown.strip()
            if (entry.options_markdown or "").strip():
                content = content + "\n\n" + entry.options_markdown.strip()
        else:
            content, widths = answer_html_to_markdown(entry.stem_html or "")
            options_md, options_widths = answer_html_to_markdown(entry.options_html or "")
            widths.update(options_widths)
            if options_md:
                content = (content + "\n\n" + options_md).strip()
        if not content:
            return None
        if (entry.answer_markdown or "").strip():
            answer = entry.answer_markdown.strip()
            if (entry.explanation_markdown or "").strip():
                answer = answer + "\n\n" + entry.explanation_markdown.strip()
        else:
            answer, answer_widths = answer_html_to_markdown(entry.answer_html or "")
            explanation, explanation_widths = answer_html_to_markdown(entry.explanation_html or "")
            widths.update(answer_widths)
            widths.update(explanation_widths)
            answer = "\n\n".join(part for part in (answer, explanation) if part)
        question_type = {"choice": "single_choice",
                         "fill": "fill_in_blank"}.get((entry.question_type or "").strip().lower(), "")
        return {
            "entry_id": int(entry.id),
            "content": content,
            "answer_markdown": answer,
            "question_type": question_type,
            "source": f"{entry.district_name or ''} · 第 {entry.question_number} 题".strip(" ·"),
            "figure_widths": widths,
            "district_name": entry.district_name or "",
            "question_number": int(entry.question_number or 0),
        }
    finally:
        db.close()


def wrong_book_for_submission(submission_id: int) -> dict | None:
    ensure_table()
    db = SessionLocal()
    try:
        row = _live_submissions(db).filter_by(id=submission_id).first()
        if row is None:
            return None
        _sync_wrong_entries(db, row)
        student = db.query(Student).filter_by(id=row.student_id).first()
        entries = (
            db.query(HomeworkWrongEntry)
            .filter_by(submission_id=submission_id)
            .order_by(HomeworkWrongEntry.question_number.asc())
            .all()
        )
        images = _entry_image_map(db, entries)
        return {
            "submission_id": row.id,
            "student_id": row.student_id,
            "student_name": student.name if student else f"学生 {row.student_id}",
            "district_name": row.district_name,
            "submitted_at": row.created_at.isoformat() + "Z" if row.created_at else None,
            "wrong_count": len(entries),
            "items": [
                _wrong_entry_dict(entry, image_paths=images.get(int(entry.question_id or 0), []))
                for entry in entries
            ],
        }
    finally:
        db.close()


