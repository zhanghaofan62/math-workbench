"""Recent exam paper archive and homework-grader integration.

The teacher uploads a student's recent exam paper from module five.  Pages are
stored under the student's own archive directory, then a background thread
sends them to the standalone multimodal homework-grader service.  The returned
per-question grading and narrative report are saved back onto the archive row.
"""

from __future__ import annotations

import datetime
import io
import json
import logging
import os
import re
import threading
from pathlib import Path

import requests
from PIL import Image

from mathbank.asset_security import normalize_raster_image
from mathbank.database import SessionLocal, Student, StudentExamPaper
from mathbank.homework_grader_runtime import (
    GraderStartError,
    check_health,
    ensure_grader_running,
    grader_status,
)
from mathbank.paths import EXAM_PAPERS_DIR, STATIC_DIR

logger = logging.getLogger(__name__)

BEIJING_TZ = datetime.timezone(datetime.timedelta(hours=8))
MAX_EXAM_PAGES = 20
MAX_PAGE_BYTES = 40 * 1024 * 1024
MAX_TOTAL_BYTES = 140 * 1024 * 1024
MAX_PDF_BYTES = 60 * 1024 * 1024
STALE_AFTER = datetime.timedelta(minutes=45)
try:
    ANALYSIS_TIMEOUT = max(60, int(os.getenv("HOMEWORK_GRADER_TIMEOUT", "1800")))
except (TypeError, ValueError):
    ANALYSIS_TIMEOUT = 1800

_ACTIVE_LOCK = threading.Lock()
_ACTIVE_PAPERS: set[int] = set()


class ExamPaperError(ValueError):
    """Raised when an uploaded exam paper cannot be archived safely."""


def beijing_now() -> datetime.datetime:
    """Return the current Beijing wall-clock time as a naive datetime."""

    return datetime.datetime.now(BEIJING_TZ).replace(tzinfo=None)


def utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def parse_exam_moment(date_text: str, time_text: str) -> tuple[str, str, datetime.datetime]:
    """Validate a teacher-entered Beijing exam date/time."""

    now = beijing_now()
    date_value = str(date_text or "").strip() or now.strftime("%Y-%m-%d")
    time_value = str(time_text or "").strip() or now.strftime("%H:%M")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_value):
        raise ExamPaperError("考试日期必须使用 YYYY-MM-DD 格式。")
    try:
        exam_date = datetime.date.fromisoformat(date_value)
    except ValueError as exc:
        raise ExamPaperError("考试日期不是有效日期。") from exc

    time_match = re.fullmatch(r"(\d{2}):(\d{2})(?::\d{2})?", time_value)
    if not time_match:
        raise ExamPaperError("考试时间必须使用 HH:MM 格式。")
    hour, minute = int(time_match.group(1)), int(time_match.group(2))
    if hour > 23 or minute > 59:
        raise ExamPaperError("考试时间不是有效时间。")
    normalized_time = f"{hour:02d}:{minute:02d}"
    exam_at = datetime.datetime.combine(
        exam_date, datetime.time(hour=hour, minute=minute)
    )
    return date_value, normalized_time, exam_at


def _safe_component(value: str, label: str) -> str:
    text = str(value or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", text):
        raise ExamPaperError(f"{label}不合法。")
    return text


def _paper_directory(student_uuid: str, paper_uuid: str) -> Path:
    student_part = _safe_component(student_uuid, "学生标识")
    paper_part = _safe_component(paper_uuid, "试卷标识")
    root = EXAM_PAPERS_DIR.resolve()
    directory = (root / student_part / paper_part).resolve()
    try:
        directory.relative_to(root)
    except ValueError as exc:
        raise ExamPaperError("试卷保存路径越出了学生档案目录。") from exc
    return directory


def _save_page_image(data: bytes, target: Path, *, max_pixels: int = 40_000_000) -> str:
    normalized = normalize_raster_image(data, max_pixels=max_pixels)
    target = target.with_suffix(normalized.extension)
    target.write_bytes(normalized.data)
    return target.name


def _pdf_pages(raw: bytes) -> list[bytes]:
    """Render every PDF page to a bounded JPEG without external poppler."""
    try:
        import pymupdf
    except ImportError as exc:  # pragma: no cover - deployment guard
        raise ExamPaperError("服务器缺少 PDF 处理组件，请上传图片格式的试卷。") from exc

    if len(raw) > MAX_PDF_BYTES:
        raise ExamPaperError("PDF 文件超过 60MB 限制。")
    try:
        document = pymupdf.open(stream=raw, filetype="pdf")
    except Exception as exc:
        raise ExamPaperError("PDF 文件无法打开，请确认文件没有损坏。") from exc

    try:
        if document.page_count <= 0:
            raise ExamPaperError("PDF 中没有可读取的页面。")
        if document.page_count > MAX_EXAM_PAGES:
            raise ExamPaperError(f"PDF 共 {document.page_count} 页，超过 {MAX_EXAM_PAGES} 页限制。")

        rendered: list[bytes] = []
        for page in document:
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(2.0, 2.0), alpha=False)
            if pixmap.width <= 0 or pixmap.height <= 0:
                continue
            image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
            if max(image.size) > 2400:
                image.thumbnail((2400, 2400), Image.Resampling.LANCZOS)
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=88, optimize=True)
            rendered.append(buffer.getvalue())
        if not rendered:
            raise ExamPaperError("PDF 没有渲染出有效页面。")
        return rendered
    finally:
        document.close()


def archive_exam_files(
    *,
    student_uuid: str,
    paper_uuid: str,
    files: list[tuple[str, bytes]],
) -> dict:
    """Validate and store uploaded pages under one student's archive folder."""

    if not files:
        raise ExamPaperError("请至少选择一份试卷文件。")
    total_bytes = sum(len(data) for _, data in files)
    if total_bytes > MAX_TOTAL_BYTES:
        raise ExamPaperError("试卷总大小超过 140MB 限制。")

    directory = _paper_directory(student_uuid, paper_uuid)
    directory.mkdir(parents=True, exist_ok=True)
    pages: list[str] = []
    source_names: list[str] = []
    original_url = ""
    page_index = 0

    try:
        for filename, raw in files:
            source_name = Path(str(filename or "")).name[:255] or "试卷"
            source_names.append(source_name)
            if not raw:
                continue
            is_pdf = raw.startswith(b"%PDF") or source_name.lower().endswith(".pdf")
            if is_pdf:
                if original_url:
                    raise ExamPaperError("一次只能上传一份 PDF 试卷。")
                (directory / "original.pdf").write_bytes(raw)
                original_url = f"/static/uploads/exam_papers/{student_uuid}/{paper_uuid}/original.pdf"
                rendered_pages = _pdf_pages(raw)
                for data in rendered_pages:
                    page_index += 1
                    if page_index > MAX_EXAM_PAGES:
                        raise ExamPaperError(f"试卷超过 {MAX_EXAM_PAGES} 页限制。")
                    target = directory / f"page_{page_index:02d}.jpg"
                    target.write_bytes(data)
                    pages.append(
                        f"/static/uploads/exam_papers/{student_uuid}/{paper_uuid}/{target.name}"
                    )
                continue

            if len(raw) > MAX_PAGE_BYTES:
                raise ExamPaperError(f"{source_name} 超过 40MB 限制。")
            page_index += 1
            if page_index > MAX_EXAM_PAGES:
                raise ExamPaperError(f"试卷超过 {MAX_EXAM_PAGES} 页限制。")
            target = directory / f"page_{page_index:02d}"
            saved_name = _save_page_image(raw, target)
            pages.append(
                f"/static/uploads/exam_papers/{student_uuid}/{paper_uuid}/{saved_name}"
            )
            if not original_url:
                original_url = pages[-1]

        if not pages:
            raise ExamPaperError("试卷中没有可用的页面。")

        if len(source_names) == 1:
            source_filename = source_names[0]
        else:
            source_filename = f"{source_names[0]} 等 {len(source_names)} 个文件"

        return {
            "pages": pages,
            "page_count": len(pages),
            "file_size": total_bytes,
            "source_filename": source_filename,
            "original_path": original_url,
        }
    except Exception:
        # A failed upload must not leave a half-written archive directory.
        import shutil

        shutil.rmtree(directory, ignore_errors=True)
        raise


def remove_exam_paper_directory(student_uuid: str, paper_uuid: str) -> None:
    """Delete one archive folder, refusing paths outside the archive root."""

    import shutil

    directory = _paper_directory(student_uuid, paper_uuid)
    if directory.exists():
        shutil.rmtree(directory, ignore_errors=True)


def _resolve_page_paths(pages: list[str]) -> list[Path]:
    root = EXAM_PAPERS_DIR.resolve()
    resolved: list[Path] = []
    for reference in pages:
        text = str(reference or "").strip()
        if not text.startswith("/static/"):
            continue
        candidate = (STATIC_DIR / text[len("/static/"):]).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            continue
        if candidate.is_file():
            resolved.append(candidate)
    return resolved


def _grader_base_url() -> str:
    return os.getenv("HOMEWORK_GRADER_URL", "").rstrip("/")


def grader_health() -> dict:
    """Compatibility wrapper around the managed-runtime health check."""
    return check_health(timeout=3)


def grader_runtime_status() -> dict:
    """Expose whether the managed grading service can be started."""
    return grader_status()


def _set_stage(paper: StudentExamPaper, stage: str, *, status: str | None = None) -> None:
    paper.stage = stage
    if status:
        paper.status = status
    paper.updated_at = utcnow()


def analyze_exam_paper(paper_id: int) -> None:
    """Synchronously analyse one archived paper and persist the result."""

    db = SessionLocal()
    try:
        paper = db.query(StudentExamPaper).filter(StudentExamPaper.id == paper_id).first()
        if paper is None:
            return

        try:
            page_paths = _resolve_page_paths(json.loads(paper.pages_json or "[]"))
            if not page_paths:
                raise ExamPaperError("试卷页面文件不存在，请重新上传。")

            _set_stage(paper, "preparing", status="analyzing")
            paper.error_message = ""
            db.commit()

            base_url = _grader_base_url()
            health = grader_health()
            if health.get("available"):
                _set_stage(paper, "connecting")
            else:
                # First upload of the day starts the local Flask backend.
                _set_stage(paper, "starting")
            db.commit()
            try:
                runtime = ensure_grader_running()
            except GraderStartError as exc:
                raise RuntimeError(str(exc)) from exc
            if not runtime.get("available"):
                raise RuntimeError(
                    "作业批改模块未能启动或无法访问（"
                    f"{base_url}）。请检查日志后点击“重新分析”。"
                )

            _set_stage(paper, "grading")
            db.commit()

            handles = []
            files = []
            try:
                for path in page_paths:
                    handle = open(path, "rb")
                    handles.append(handle)
                    mime = "image/jpeg" if path.suffix.lower() in {".jpg", ".jpeg"} else "image/png"
                    files.append(("files", (path.name, handle, mime)))
                student = db.query(Student).filter(Student.id == paper.student_id).first()
                payload = {
                    "student_name": student.name if student is not None else "学生",
                    "exam_title": paper.title,
                    "exam_date": paper.exam_date,
                    "exam_time": paper.exam_time,
                    "subject": paper.subject,
                    "notes": paper.notes or "",
                    "paper_total_score": (
                        f"{paper.declared_total_score:g}"
                        if paper.declared_total_score is not None else ""
                    ),
                    "student_score": (
                        f"{paper.declared_student_score:g}"
                        if paper.declared_student_score is not None else ""
                    ),
                }

                response = requests.post(
                    f"{base_url}/api/exam/analyze",
                    data=payload,
                    files=files,
                    timeout=(10, ANALYSIS_TIMEOUT),
                )
            finally:
                for handle in handles:
                    try:
                        handle.close()
                    except Exception:
                        pass

            if response.status_code != 200:
                try:
                    detail = response.json().get("error") or response.text[:500]
                except Exception:
                    detail = response.text[:500]
                raise RuntimeError(f"批改模块返回 HTTP {response.status_code}：{detail}")

            result = response.json()
            results = result.get("results") if isinstance(result.get("results"), list) else []
            report = result.get("report") if isinstance(result.get("report"), dict) else {}
            if not results or not report:
                raise RuntimeError("批改模块没有返回完整的逐题结果或分析报告。")

            _set_stage(paper, "reporting")
            db.commit()

            report = dict(report)
            warnings = result.get("warnings") or []
            if isinstance(warnings, list) and warnings:
                report["warnings"] = [str(item)[:500] for item in warnings[:20]]

            question_count = int(result.get("question_count") or len(results))
            correct_count = int(result.get("correct_count") or 0)
            paper.status = "completed"
            paper.stage = "completed"
            paper.error_message = ""
            paper.result_json = json.dumps(results, ensure_ascii=False)
            paper.report_json = json.dumps(report, ensure_ascii=False)
            paper.total_score = float(result.get("total_score") or 0)
            paper.max_score = float(result.get("max_score") or 0)
            paper.percentage = float(result.get("percentage") or 0)
            paper.ai_total_score = (
                float(result["ai_total_score"]) if result.get("ai_total_score") is not None else None
            )
            paper.ai_max_score = (
                float(result["ai_max_score"]) if result.get("ai_max_score") is not None else None
            )
            paper.question_count = max(0, question_count)
            paper.correct_count = max(0, correct_count)
            paper.remote_analysis_id = str(result.get("analysis_id") or "")[:64]
            paper.updated_at = utcnow()
            db.commit()
            logger.info("试卷分析完成 paper_id=%s questions=%s", paper.id, question_count)
        except Exception as exc:
            logger.exception("试卷分析失败 paper_id=%s", paper_id)
            try:
                paper = db.query(StudentExamPaper).filter(StudentExamPaper.id == paper_id).first()
                if paper is not None:
                    paper.status = "failed"
                    paper.stage = "failed"
                    paper.error_message = str(exc)[:2000]
                    paper.updated_at = utcnow()
                    db.commit()
            except Exception:
                db.rollback()
    finally:
        db.close()
        with _ACTIVE_LOCK:
            _ACTIVE_PAPERS.discard(paper_id)


def start_exam_analysis(paper_id: int) -> bool:
    """Start one background analysis; ignore duplicate starts for a paper."""

    with _ACTIVE_LOCK:
        if paper_id in _ACTIVE_PAPERS:
            return False
        _ACTIVE_PAPERS.add(paper_id)

    thread = threading.Thread(
        target=analyze_exam_paper,
        args=(paper_id,),
        name=f"exam-paper-{paper_id}",
        daemon=True,
    )
    thread.start()
    return True


def expire_stale_exam_papers(db, *, student_id: int | None = None) -> int:
    """Mark analyses interrupted by a restart or a hung worker as failed."""

    cutoff = utcnow() - STALE_AFTER
    query = db.query(StudentExamPaper).filter(
        StudentExamPaper.status == "analyzing",
        StudentExamPaper.updated_at < cutoff,
    )
    if student_id is not None:
        query = query.filter(StudentExamPaper.student_id == student_id)
    papers = query.all()
    for paper in papers:
        paper.status = "failed"
        paper.stage = "failed"
        paper.error_message = "分析超时或服务中断，请点击“重新分析”。"
        paper.updated_at = utcnow()
    if papers:
        db.commit()
    return len(papers)
