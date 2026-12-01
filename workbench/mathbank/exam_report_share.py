"""独立的试卷家长报告分享 router；公开读取使用 SQLite 只读连接。"""
from __future__ import annotations

import json
import logging
import ipaddress
import os
import re
import secrets
import sqlite3
from contextlib import closing
from types import SimpleNamespace
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from mathbank.paths import STATIC_DIR
from sqlalchemy import text
from sqlalchemy.orm import Session

from mathbank.database import Student, StudentExamPaper, engine, get_db
from mathbank.exam_parent_report import build_parent_report_view

router = APIRouter()
_HEADERS = {"Cache-Control": "no-store, max-age=0", "Pragma": "no-cache", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"}
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{43}$")


class _RedactShareAccess(logging.Filter):
    """Do not store bearer report tokens in Uvicorn's access log."""
    def filter(self, record):
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            path = args[2]
            if path.startswith(('/exam-report/', '/api/public/exam-report/')):
                parts = list(args)
                parts[2] = path.split('?', 1)[0].rsplit('/', 1)[0] + '/[redacted]'
                record.args = tuple(parts)
        return True


_access_logger = logging.getLogger('uvicorn.access')
if not any(isinstance(f, _RedactShareAccess) for f in _access_logger.filters):
    _access_logger.addFilter(_RedactShareAccess())


def _error(status, detail):
    raise HTTPException(status_code=status, detail=detail, headers=_HEADERS)


def _teacher(request: Request):
    expected = getattr(request.app.state, "local_token", None)
    supplied = request.headers.get("X-Local-Token", "")
    if not isinstance(expected, str) or not expected or not supplied or not secrets.compare_digest(supplied.encode(), expected.encode()):
        _error(403, "Forbidden")


def _ensure(db):
    # Only teacher operations create the isolated table; public GET never performs DDL.
    db.execute(text("""CREATE TABLE IF NOT EXISTS exam_report_shares (
        paper_id INTEGER PRIMARY KEY, student_uuid TEXT NOT NULL,
        paper_created_at TEXT NOT NULL, token TEXT NOT NULL UNIQUE,
        enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )"""))
    db.commit()


def _objects(db, student_id, paper_id):
    student = db.query(Student).filter(Student.id == student_id).first()
    paper = db.query(StudentExamPaper).filter(StudentExamPaper.id == paper_id, StudentExamPaper.student_id == student_id).first()
    if not student or not paper:
        _error(404, "未找到试卷")
    return student, paper


def _parse(raw, fallback):
    try:
        value = json.loads(raw or "")
        return value if isinstance(value, type(fallback)) else fallback
    except (ValueError, TypeError):
        return fallback


def _cached(paper):
    report = _parse(paper.report_json, {})
    results = _parse(paper.result_json, [])
    content = report.get("parent_report")
    if paper.status != "completed":
        _error(409, "试卷尚未完成分析，不能分享")
    if not isinstance(content, dict) or not content.get("lesson_plan") or not isinstance(content.get("lesson_plan"), list):
        _error(409, "请先生成家长报告后再分享")
    return report, results, content


def _identity(student, paper):
    if not student.student_uuid or not paper.created_at:
        _error(409, "学生或试卷缺少稳定身份，不能安全分享")
    return student.student_uuid, paper.created_at.strftime("%Y-%m-%d %H:%M:%S.%f")


def _share_payload(token):
    path = "/exam-report/" + token
    configured = os.environ.get("MATHBANK_PUBLIC_BASE_URL", "").strip()
    try:
        parts = urlsplit(configured)
        valid = (parts.scheme in ("http", "https") and parts.hostname and
                 not parts.username and not parts.password and not parts.query and
                 not parts.fragment and parts.path in ("", "/") and
                 not any(c.isspace() for c in configured))
        port = parts.port  # Validate malformed/out-of-range ports.
        host = parts.hostname or ""
        try:
            ipaddress.ip_address(host)
            host_ok = True
        except ValueError:
            labels = host.split('.')
            host_ok = len(host) <= 253 and all(re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', label) for label in labels)
        if valid and host_ok and (port is None or 0 < port <= 65535):
            path = parts.scheme + "://" + parts.netloc + path
    except ValueError:
        pass
    return {"enabled": True, "token": token, "url": path}


@router.post("/api/students/{student_id}/exam-papers/{paper_id}/share")
def create_share(student_id: int, paper_id: int, request: Request, db: Session = Depends(get_db)):
    _teacher(request)
    student, paper = _objects(db, student_id, paper_id)
    _cached(paper)
    uuid, created = _identity(student, paper)
    _ensure(db)
    # Serialize concurrent creators so retries cannot silently invalidate a link.
    db.execute(text("BEGIN IMMEDIATE"))
    existing = db.execute(text("SELECT token FROM exam_report_shares WHERE paper_id=:p AND student_uuid=:u AND paper_created_at=:c AND enabled=1"), {"p": paper_id, "u": uuid, "c": created}).first()
    if existing:
        db.commit()
        return JSONResponse(_share_payload(existing[0]), headers=_HEADERS)
    token = secrets.token_urlsafe(32)
    db.execute(text("""INSERT INTO exam_report_shares(paper_id,student_uuid,paper_created_at,token,enabled)
        VALUES (:paper,:uuid,:created,:token,1) ON CONFLICT(paper_id) DO UPDATE SET
        student_uuid=excluded.student_uuid,paper_created_at=excluded.paper_created_at,
        token=excluded.token,enabled=1,created_at=CURRENT_TIMESTAMP"""),
        {"paper": paper_id, "uuid": uuid, "created": created, "token": token})
    db.commit()
    return JSONResponse(_share_payload(token), headers=_HEADERS)


@router.get("/api/students/{student_id}/exam-papers/{paper_id}/share")
def get_share(student_id: int, paper_id: int, request: Request, db: Session = Depends(get_db)):
    _teacher(request)
    student, paper = _objects(db, student_id, paper_id)
    uuid, created = _identity(student, paper)
    _ensure(db)
    row = db.execute(text("SELECT token FROM exam_report_shares WHERE paper_id=:p AND student_uuid=:u AND paper_created_at=:c AND enabled=1"), {"p": paper_id, "u": uuid, "c": created}).first()
    return JSONResponse(_share_payload(row[0]) if row else {"enabled": False, "token": None, "url": None}, headers=_HEADERS)


@router.delete("/api/students/{student_id}/exam-papers/{paper_id}/share")
def disable_share(student_id: int, paper_id: int, request: Request, db: Session = Depends(get_db)):
    _teacher(request)
    student, paper = _objects(db, student_id, paper_id)
    uuid, created = _identity(student, paper)
    _ensure(db)
    db.execute(text("UPDATE exam_report_shares SET enabled=0 WHERE paper_id=:p AND student_uuid=:u AND paper_created_at=:c"), {"p": paper_id, "u": uuid, "c": created})
    db.commit()
    return JSONResponse({"enabled": False}, headers=_HEADERS)


# Each level is explicitly projected. Scalar values are never allowed to carry
# arbitrary nested JSON, including injected ids or credentials.
def _scalar(value):
    return value if value is None or isinstance(value, (str, int, float, bool)) else None


def _dict(value, keys):
    return {key: _scalar(value[key]) for key in keys if key in value} if isinstance(value, dict) else {}


def _rows(value, keys):
    return [_dict(item, keys) for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _strings(value):
    return [x for x in value if isinstance(x, str)] if isinstance(value, list) else []


def _project(view):
    out = {}
    for key, fields in {
        "meta": ("student_name", "grade", "subject", "title", "archive_date", "archive_time", "generated_at"),
        "score": ("value", "max", "percentage", "source", "ai_total", "ai_max", "difference", "level"),
        "summary": ("question_count", "correct_count", "wrong_count", "partial_count"),
        "charts": ("score", "knowledge", "errors", "abilities"),
    }.items():
        out[key] = _dict(view.get(key), fields)
    for key in ("headline", "learning_profile", "core_bottleneck", "parent_message", "generated_by"):
        out[key] = _scalar(view.get(key))
    for key in ("strengths", "parent_advice", "stage_goals", "risk_notes"):
        out[key] = _strings(view.get(key))
    for key, fields in {
        "weaknesses": ("point", "evidence", "suggestion"),
        "error_patterns": ("type", "count", "description", "suggestion"),
        "knowledge_points": ("name", "comment", "wrong", "total", "rate", "correct", "score", "max_score"),
        "question_types": ("type", "total", "correct", "rate"),
        "abilities": ("key", "label", "total", "rate", "sample"),
        "typical_questions": ("question_number", "question", "knowledge_point", "student_answer", "standard_answer", "score", "max_score", "error_type", "analysis", "feedback"),
    }.items():
        out[key] = _rows(view.get(key), fields)
    out["lesson_plan"] = []
    for item in view.get("lesson_plan", []):
        if isinstance(item, dict):
            row = _dict(item, ("lesson", "topic", "goal", "homework", "acceptance"))
            row["knowledge_points"] = _strings(item.get("knowledge_points"))
            row["class_tasks"] = _strings(item.get("class_tasks"))
            out["lesson_plan"].append(row)
    return out


def _readonly():
    path = engine.url.database
    if engine.url.get_backend_name() != "sqlite" or not path or path == ":memory:":
        _error(503, "报告暂不可用")
    connection = sqlite3.connect("file:" + quote(path, safe="/") + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    return connection


@router.get("/api/public/exam-report/{token}")
def public_report(token: str):
    if not _TOKEN.fullmatch(token):
        _error(404, "报告不存在")
    try:
        with closing(_readonly()) as db:
            row = db.execute("""SELECT p.*, s.name AS share_student_name, s.grade AS share_grade
                FROM exam_report_shares sh JOIN student_exam_papers p ON p.id=sh.paper_id
                JOIN students s ON s.id=p.student_id
                WHERE sh.token=? AND sh.enabled=1 AND s.student_uuid=sh.student_uuid
                AND p.created_at=sh.paper_created_at""", (token,)).fetchone()
    except sqlite3.OperationalError as exc:
        if "no such table: exam_report_shares" in str(exc):
            _error(404, "报告不存在")
        _error(503, "报告暂不可用")
    if not row:
        _error(404, "报告不存在")
    paper = SimpleNamespace(**dict(row))
    try:
        report, results, content = _cached(paper)
    except HTTPException:
        _error(404, "报告不存在")
    # This function calls the generator only for falsey content; the validated
    # nonempty cache above makes that branch unreachable, and it has no DB handle.
    view = _project(build_parent_report_view(row["share_student_name"], row["share_grade"], paper, report, results, content))
    warnings = ["识别和评分可能有误，分数及结论须由教师复核；请勿据此推断完整试卷成绩。"]
    if any(isinstance(item, dict) and item.get('error_type') == '识别失败' for item in results):
        warnings.append('部分题目识别失败，相关题目与统计不完整，须对照原卷复核。')
    if any(isinstance(item, dict) and item.get('is_correct') is False and '答案正确' in str(item.get('feedback') or '') for item in results):
        warnings.append('检测到至少一条评语与判分相矛盾，须人工复核，不应将本报告作为正式批改结果。')
    return JSONResponse({"view": view, "limitations": {"notes": ["报告仅基于已上传并识别的试卷内容，未上传或未识别部分不在分析范围。"], "warnings": warnings, "score_reliable": False}}, headers=_HEADERS)


@router.get("/exam-report/{token}")
def report_page(token: str):
    return FileResponse(STATIC_DIR / "exam-report.html", media_type="text/html", headers={**_HEADERS, "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'"})
