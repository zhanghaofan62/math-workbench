"""教师端统一错题本页面与接口。

页面：``/homework-wrong-book``（闯关游戏错题 + 图片批改错题 + 课中讲义错题，分开展示）。
接口：``/api/wrong-book/*``，导出学生版与教师版 Word。
"""

from __future__ import annotations

import json as _json
import secrets

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy.orm import Session

from mathbank.database import Student, get_db
from mathbank.homework_api import _require_teacher
from mathbank.homework_service import wrong_book_for_student
from mathbank.paths import STATIC_DIR
from mathbank import finished_handout_wrong_book_adapter as finished_adapter
from mathbank.finished_handout_mark_service import Rejected as FinishedRejected
from mathbank.wrong_book import (
    EXPORT_KEY_FIELDS,
    MAX_BATCH_DELETE_KEYS,
    renumber_print_numbers,
    set_game_manual_mastered,
    RANGE_LABELS,
    SOURCE_GAME,
    SOURCE_HANDOUT,
    SOURCE_LABELS,
    VERSION_LABELS,
    build_game_wrong_docx,
    build_handout_wrong_docx,
    build_homework_wrong_docx,
    content_disposition,
    delete_wrong_book_items,
    parse_export_keys,
    select_items_by_keys,
    filter_game_items,
    filter_handout_items,
    filter_homework_items,
    game_wrong_snapshot,
    handout_wrong_snapshot,
    range_start_date,
    wrong_book_filename,
    wrong_book_overview,
    wrong_book_payload,
)

DOCX_MEDIA = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

router = APIRouter()


@router.get("/api/wrong-book/students")
def wrong_book_student_list(request: Request, db: Session = Depends(get_db)):
    """All three wrong-question counts for every student."""
    _require_teacher(request)
    return {"items": wrong_book_overview(db)}


@router.get("/api/wrong-book/{student_id}")
def wrong_book_detail(student_id: int, request: Request, db: Session = Depends(get_db)):
    """One student's wrong book, keeping every source apart."""
    _require_teacher(request)
    student = db.query(Student).filter(Student.id == student_id).first()
    if student is None:
        raise HTTPException(status_code=404, detail="未找到学生档案")
    payload = wrong_book_payload(db, student)
    # 首次看到的老错题会在这里懒分配稳定打印序号，必须落库，否则下次又重排。
    db.commit()
    return payload


@router.post("/api/wrong-book/{student_id}/batch-delete")
def wrong_book_batch_delete(
    student_id: int,
    request: Request,
    payload: dict | None = None,
    db: Session = Depends(get_db),
):
    """Delete selected wrong-book records for one source in a single request.

    只删错题本里的记录：闯关答题历史、作业批改结果、讲义内容和题库题目都不动。
    """

    _require_teacher(request)
    body = payload if isinstance(payload, dict) else {}
    source = str(body.get("source") or "").strip().lower()
    keys = body.get("keys")
    if source not in SOURCE_LABELS:
        raise HTTPException(status_code=400, detail="仅支持删除闯关游戏、作业批改或课中讲义错题")
    if not isinstance(keys, list) or not keys:
        raise HTTPException(status_code=400, detail="请先勾选要删除的错题")
    if len(keys) > MAX_BATCH_DELETE_KEYS:
        raise HTTPException(status_code=400, detail=f"一次最多删除 {MAX_BATCH_DELETE_KEYS} 道错题")
    student = db.query(Student).filter(Student.id == student_id).first()
    if student is None:
        raise HTTPException(status_code=404, detail="未找到学生档案")
    result = delete_wrong_book_items(db, student, source, keys)
    db.commit()
    return result


@router.post("/api/wrong-book/{student_id}/game/mastered")
def wrong_book_game_mastered(
    student_id: int,
    request: Request,
    payload: dict | None = None,
    db: Session = Depends(get_db),
):
    """老师手动标「已掌握」/ 撤回。

    标已掌握：条目从待处理移到「已掌握」组，原位灰显，**稳定题号一个都不变**。
    撤回：回到待处理，仍然沿用原来的题号。只写学生扩展字段，不动答题历史与题库。
    """

    _require_teacher(request)
    body = payload if isinstance(payload, dict) else {}
    keys = body.get("keys")
    if not isinstance(keys, list) or not keys:
        raise HTTPException(status_code=400, detail="请先勾选要标记的错题")
    if len(keys) > MAX_BATCH_DELETE_KEYS:
        raise HTTPException(status_code=400, detail=f"一次最多处理 {MAX_BATCH_DELETE_KEYS} 道错题")
    mastered = body.get("mastered", True)
    if not isinstance(mastered, bool):
        raise HTTPException(status_code=400, detail="mastered 只接受 true / false")
    student = db.query(Student).filter(Student.id == student_id).first()
    if student is None:
        raise HTTPException(status_code=404, detail="未找到学生档案")
    result = set_game_manual_mastered(student, keys, mastered=mastered)
    db.commit()
    return {
        "student_id": student.id,
        "mastered": mastered,
        **result,
        "mastered_count": len(result["mastered"]),
        "restored_count": len(result["restored"]),
    }


@router.post("/api/wrong-book/{student_id}/renumber")
def wrong_book_renumber(
    student_id: int,
    request: Request,
    payload: dict | None = None,
    db: Session = Depends(get_db),
):
    """把指定来源的稳定题号压回 1..N（老师确认要印新一轮时手动触发）。

    已掌握 / 已删除的条目号顺延在其后，保证号不重复、之后新增的题仍能拿到更大的号。
    """

    _require_teacher(request)
    body = payload if isinstance(payload, dict) else {}
    source = str(body.get("source") or SOURCE_GAME).strip().lower()
    if source not in SOURCE_LABELS:
        raise HTTPException(status_code=400, detail="仅支持闯关游戏、作业批改或课中讲义错题")
    student = db.query(Student).filter(Student.id == student_id).first()
    if student is None:
        raise HTTPException(status_code=404, detail="未找到学生档案")
    if source != SOURCE_GAME:
        raise HTTPException(status_code=400, detail="重新编号目前只支持闯关游戏错题")
    snapshot = game_wrong_snapshot(db, student)
    ordered = [
        str(item.get("wrong_key") or "")
        for item in (*snapshot["raw_active"], *snapshot["raw_mastered"])
        if str(item.get("wrong_key") or "").strip()
    ]
    result = renumber_print_numbers(db, student.id, SOURCE_GAME, ordered)
    db.commit()
    return {"student_id": student.id, "source": SOURCE_GAME, **result,
            "renumbered_count": int(result.get("renumbered") or 0)}


@router.get("/api/wrong-book/{student_id}/export.docx")
def wrong_book_export(
    student_id: int,
    request: Request,
    source: str = SOURCE_GAME,
    version: str = "teacher",
    time_range: str = Query("all", alias="range"),
    answer_layout: str = Query("inline", alias="answers"),
    keys: str = Query("", description="只导出勾选的题，逗号分隔的错题 key；留空导出全部"),
    db: Session = Depends(get_db),
):
    """Export one wrong-book source as a Word document (student or teacher version).

    教师版可选答案版式：``answers=inline`` 答案跟在每题后（默认），
    ``answers=end`` 答案与解析集中印在卷末。

    ``keys`` 有值时只导出老师勾选的那几道题（顺序仍按页面/稳定题号），
    勾了但一道都对不上（换了时间范围或已经删除）返回 400，不静默导出全部。
    """
    _require_teacher(request)
    normalized_source = str(source or SOURCE_GAME).strip().lower()
    normalized_version = str(version or "teacher").strip().lower()
    normalized_range = str(time_range or "all").strip().lower()
    normalized_answers = str(answer_layout or "inline").strip().lower()
    if normalized_source not in SOURCE_LABELS:
        raise HTTPException(status_code=400, detail="仅支持导出闯关游戏错题、作业批改错题或课中讲义错题")
    if normalized_version not in VERSION_LABELS:
        raise HTTPException(status_code=400, detail="仅支持导出学生版或教师版")
    if normalized_answers not in {"inline", "end"}:
        raise HTTPException(status_code=400, detail="教师版答案只支持每题后（inline）或集中卷末（end）")
    if normalized_range not in RANGE_LABELS:
        raise HTTPException(status_code=400, detail="仅支持全部时间、今天、昨天、本周、近两周或近一月")
    student = db.query(Student).filter(Student.id == student_id).first()
    if student is None:
        raise HTTPException(status_code=404, detail="未找到学生档案")

    range_label = RANGE_LABELS[normalized_range]
    range_start = range_start_date(normalized_range)
    include_answers = normalized_version == "teacher"
    selected_keys = parse_export_keys(keys)
    key_field = EXPORT_KEY_FIELDS[normalized_source]
    diagnostics: dict = {}
    try:
        if normalized_source == SOURCE_GAME:
            snapshot = game_wrong_snapshot(db, student)
            db.commit()
            items = filter_game_items(snapshot["raw_active"], range_start)
            if not items:
                raise HTTPException(status_code=400, detail=f"{range_label}没有可导出的闯关错题")
            items = select_items_by_keys(items, selected_keys, key_field)
            if not items:
                raise HTTPException(status_code=400, detail="勾选的这几道题不在当前时间范围内，请重新勾选")
            from main import METADATA_CACHE, UPLOAD_DIR

            data, diagnostics = build_game_wrong_docx(
                student.name,
                items,
                include_answers=include_answers,
                uploads_dir=UPLOAD_DIR,
                question_types=METADATA_CACHE.get("question_types", []),
                answer_layout=normalized_answers,
            )
        elif normalized_source == SOURCE_HANDOUT:
            handout = handout_wrong_snapshot(db, int(student.id))
            items = filter_handout_items(handout["items"], range_start)
            if not items:
                raise HTTPException(status_code=400, detail=f"{range_label}没有可导出的课中讲义错题")
            items = select_items_by_keys(items, selected_keys, key_field)
            if not items:
                raise HTTPException(status_code=400, detail="勾选的这几道题不在当前时间范围内，请重新勾选")
            from main import METADATA_CACHE, UPLOAD_DIR

            data, diagnostics = build_handout_wrong_docx(
                student.name,
                items,
                include_answers=include_answers,
                uploads_dir=UPLOAD_DIR,
                question_types=METADATA_CACHE.get("question_types", []),
                answer_layout=normalized_answers,
            )
        else:
            book = wrong_book_for_student(int(student.id))
            items = filter_homework_items(book.get("items") or [], range_start) if book else []
            if not items:
                raise HTTPException(status_code=400, detail=f"{range_label}没有可导出的作业批改错题")
            items = select_items_by_keys(items, selected_keys, key_field)
            if not items:
                raise HTTPException(status_code=400, detail="勾选的这几道题不在当前时间范围内，请重新勾选")
            data = build_homework_wrong_docx(
                book.get("student_name") or student.name,
                items,
                include_answers=include_answers,
                diagnostics=diagnostics,
                answer_layout=normalized_answers,
                # 错题本页导出的学生版同样是「打印给学生重做」的空白卷，带学生入口二维码。
                student_qr=True,
            )
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - 导出失败需要回传可读原因
        raise HTTPException(status_code=503, detail=f"Word 导出失败，请检查 Word 导出组件：{exc}") from exc

    filename = wrong_book_filename(
        student.name, normalized_source, normalized_version, answer_layout=normalized_answers,
    )
    headers = {"Content-Disposition": content_disposition(filename)}
    if isinstance(diagnostics, dict):
        headers["X-Word-Native-Formulas"] = str(diagnostics.get("native_formulas", 0))
        headers["X-Word-Fallback-Formulas"] = str(diagnostics.get("fallback_formulas", 0))
    return Response(content=data, media_type=DOCX_MEDIA, headers=headers)


def finished_handout_context():
    """Server override only. A real yield dependency must hold its asset fence
    until after the handler's commit. Never construct this from request data.
    There is intentionally no production implementation or configuration switch.
    """
    return None


def _finished_context(context):
    if not isinstance(context, finished_adapter.ServerContext) or context.policy is None:
        raise HTTPException(status_code=503, detail="成品讲义错题来源不可用")
    return context


def _finished_error(exc):
    if isinstance(exc, FinishedRejected):
        return HTTPException(status_code=403, detail="成品讲义错题访问被拒绝或数据不可用")
    return HTTPException(status_code=503, detail="成品讲义错题来源暂不可用")


@router.get('/api/finished-handout-wrong-book/status')
def finished_wrong_status(request: Request, db: Session = Depends(get_db), context=Depends(finished_handout_context)):
    _require_teacher(request)
    if not isinstance(context, finished_adapter.ServerContext) or context.policy is None:
        return {'available': False, 'reason': '未配置可信认证和资源栅栏'}
    try:
        available = finished_adapter._ready(finished_adapter._connection(db))
    except Exception:
        available = False
    return {'available': available, 'reason': '' if available else '成品讲义错题结构不可用'}


@router.get('/api/finished-handout-wrong-book/students')
def finished_wrong_students(request: Request, db: Session = Depends(get_db), context=Depends(finished_handout_context)):
    _require_teacher(request)
    context = _finished_context(context)
    try:
        items = wrong_book_overview(db, finished_context=context)
        if not finished_adapter._ready(finished_adapter._connection(db)):
            raise HTTPException(status_code=503, detail='成品讲义错题结构不可用')
        return {'items': items}
    except HTTPException:
        raise
    except Exception as exc:
        raise _finished_error(exc) from exc


@router.get('/api/finished-handout-wrong-book/{student_id}')
def finished_wrong_detail(student_id: int, request: Request, db: Session = Depends(get_db), context=Depends(finished_handout_context)):
    _require_teacher(request)
    context = _finished_context(context)
    try:
        result = finished_adapter.snapshot(db, student_id, context=context)
        if not finished_adapter._ready(finished_adapter._connection(db)):
            raise HTTPException(status_code=503, detail='成品讲义错题结构不可用')
        return result
    except HTTPException:
        raise
    except Exception as exc:
        raise _finished_error(exc) from exc


@router.post('/api/finished-handout-wrong-book/{student_id}/batch-delete')
def finished_wrong_delete(student_id: int, request: Request, payload: dict | None = None,
                          db: Session = Depends(get_db), context=Depends(finished_handout_context)):
    _require_teacher(request)
    context = _finished_context(context)
    if not isinstance(payload, dict) or set(payload) != {'keys'}:
        raise HTTPException(status_code=400, detail='仅接受来源键列表')
    try:
        current = finished_adapter.snapshot(db, student_id, context=context)
        historical = {item['key'] for item in current['items'] if not item['usable']}
        if not isinstance(payload['keys'], list) or any(not isinstance(k, str) or k in historical for k in payload['keys']):
            raise FinishedRejected('historical source keys are read-only')
        result = finished_adapter.delete(db, student_id, payload['keys'], context=context)
        db.commit()
        return result
    except Exception as exc:
        # Request-scoped transaction: rollback only this request, never another session.
        db.rollback()
        raise _finished_error(exc) from exc


@router.get('/api/finished-handout-wrong-book/{student_id}/export.docx')
def finished_wrong_export(student_id: int, request: Request, version: str = 'teacher',
                          time_range: str = Query('all', alias='range'), db: Session = Depends(get_db),
                          context=Depends(finished_handout_context)):
    _require_teacher(request)
    context = _finished_context(context)
    if version not in VERSION_LABELS or time_range != 'all':
        raise HTTPException(status_code=400, detail='仅支持学生版或教师版的全部时间导出')
    try:
        # Authorize before looking up a name; source and identity never come from request JSON.
        finished_adapter.snapshot(db, student_id, context=context)
        if not finished_adapter._ready(finished_adapter._connection(db)):
            raise HTTPException(status_code=503, detail='成品讲义错题结构不可用')
        student = db.query(Student).filter(Student.id == student_id).first()
        if student is None:
            raise FinishedRejected('student missing')
        data, diagnostics = finished_adapter.build_docx(db, student_id, student.name, context=context,
                                                        include_answers=version == 'teacher')
    except ValueError as exc:
        if isinstance(exc, FinishedRejected):
            raise _finished_error(exc) from exc
        raise HTTPException(status_code=400, detail='没有可导出的成品讲义错题') from exc
    except Exception as exc:
        raise _finished_error(exc) from exc
    filename = wrong_book_filename(student.name, SOURCE_HANDOUT, version).replace('课中讲义', '成品讲义')
    return Response(content=data, media_type=DOCX_MEDIA, headers={
        'Content-Disposition': content_disposition(filename), 'Cache-Control': 'no-store'})


@router.get("/homework-wrong-book", include_in_schema=False)
def wrong_book_page(request: Request):
    page = STATIC_DIR / "homework-wrong-book.html"
    if not page.is_file():
        raise HTTPException(status_code=404, detail="错题本页面不存在")
    from main import LOCAL_TOKEN

    supplied = str(request.headers.get("X-Local-Token") or request.cookies.get("local_token") or "")
    if not supplied or not secrets.compare_digest(supplied, LOCAL_TOKEN):
        raise HTTPException(status_code=403, detail="Forbidden: 请从题库首页进入作业错题本")
    html_text = page.read_text(encoding="utf-8")
    inject = f"<script>window.__localToken = {_json.dumps(LOCAL_TOKEN)};</script>"
    html_text = html_text.replace("<head>", "<head>" + inject, 1)
    # 题目渲染管线、题下笔记组件与错题本脚本一并按文件修改时间击穿缓存。
    for script_name in ("question-render.js", "wrong-book.js", "question-note.js"):
        script_path = STATIC_DIR / "js" / script_name
        script_version = int(script_path.stat().st_mtime) if script_path.is_file() else 0
        html_text = html_text.replace(
            f'src="/static/js/{script_name}"',
            f'src="/static/js/{script_name}?v={script_version}"',
        )
    response = HTMLResponse(html_text, headers={"Cache-Control": "no-store"})
    response.set_cookie("local_token", LOCAL_TOKEN, httponly=False, samesite="lax")
    return response
