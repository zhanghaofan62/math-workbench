from __future__ import annotations

import hashlib
import secrets
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from mathbank.database import GameSession, PracticeDraft, Question, Student, get_db
from mathbank.homework_export import build_wrong_docx
from mathbank.homework_pack import (
    HOMEWORK_COUNT,
    build_blank_answer_sheet_docx,
    create_pack as create_homework_pack,
    export_docx as export_homework_docx,
    export_pdf as export_homework_pdf,
    find_pack as find_homework_pack,
    is_homework_pack,
    key_image_file as homework_key_image_file,
    pack_question_ids,
    render_key_image as render_homework_key_image,
    select_question_ids,
)
from mathbank.homework_service import (
    MAX_IMAGE_BYTES,
    MAX_ORIGINAL_IMAGES,
    SubmissionBusyError,
    create_submission,
    delete_submission,
    district_list,
    get_district,
    get_submission,
    get_submission_for_student,
    RESOURCE_DIR,
    key_image_path,
    list_submissions,
    override_item,
    reopen_submission,
    start_grading,
    student_history,
    sync_from_cloud,
    submission_detail,
    wrong_book_for_student,
    wrong_book_for_submission,
    wrong_book_students,
)
from mathbank.paths import STATIC_DIR

router = APIRouter()

# 18 行通用答题卡（学生打印用）：A4 一页，页眉带学生入口二维码（2026-11-28 起只有这一枚，
# 学生入口里自己选「每日闯关」或「圣谱召唤师」；原来直连游戏页的那枚小码已撤掉）。
# 源文件就是 2026 一模那份排版产物（homework-workspace/tools/26yimo 生成），换域名/改版式时
# 重跑 build_universal_sheet.py 后覆盖这一个 PDF，接口与按钮都不用动。
UNIVERSAL_ANSWER_SHEET = RESOURCE_DIR / "universal-answer-sheet.pdf"


def _require_game_student(request: Request, session_id: int, db: Session) -> tuple[GameSession, Student]:
    session = db.query(GameSession).filter_by(id=session_id).first()
    if session is None or session.source != "cloud":
        raise HTTPException(status_code=403, detail={"code": "UNAUTHENTICATED", "message": "请先登录学生账号"})
    token = str(request.headers.get("X-MathBank-Game-Token") or "").strip()
    expected = str(session.cloud_session_token_hash or "").strip()
    if not token or not expected:
        raise HTTPException(status_code=403, detail={"code": "UNAUTHENTICATED", "message": "请先登录学生账号"})
    actual = hashlib.sha256(token.encode("utf-8")).hexdigest()
    if not secrets.compare_digest(actual, expected):
        raise HTTPException(status_code=403, detail={"code": "UNAUTHENTICATED", "message": "登录状态已失效，请重新进入"})
    student = db.query(Student).filter_by(id=session.student_id).first()
    if student is None:
        raise HTTPException(status_code=403, detail={"code": "UNAUTHENTICATED", "message": "学生档案已失效"})
    return session, student


def _public_payload(detail: dict) -> dict:
    items = detail.get("result") or []
    ignored = [int(item["number"]) for item in items if item.get("verdict") == "ignored"]
    return {
        "id": detail["id"],
        "status": detail["status"],
        "stage": detail["stage"],
        "district_slug": detail["district_slug"],
        "district_name": detail["district_name"],
        "total_count": detail["total_count"],
        "correct_count": detail["correct_count"],
        "wrong_count": detail["wrong_count"],
        "unreadable_count": detail["unreadable_count"],
        "ignored_count": len(ignored),
        "ignored_numbers": ignored,
        "wrong_numbers": [
            int(item["number"]) for item in items
            if item.get("verdict") not in {"correct", "ignored"}
        ],
        "unreadable_numbers": [
            int(item["number"]) for item in items
            if item.get("verdict") == "unreadable"
        ],
        "error_message": detail.get("error_message") or "",
        "created_at": detail.get("created_at"),
    }


@router.get("/api/cloud/game/homework/config")
def cloud_homework_config(request: Request, session_id: int, db: Session = Depends(get_db)):
    _session, student = _require_game_student(request, session_id, db)
    grade = str(student.grade or "")
    is_junior3 = grade.startswith("初三") or grade.startswith("九年级")
    pack = find_homework_pack(db, student.id)
    daily = {
        "available": pack is not None,
        "pack_id": int(pack.id) if pack else 0,
        "title": (pack.title if pack else ""),
        "count": len(pack_question_ids(pack)) if pack else 0,
        "date": pack.practice_date if pack else "",
    }
    return {
        "version": "2026-v2",
        "title": "每日作业" if not is_junior3 else "2026 上海一模选择填空",
        # 一模分区始终回传：学生端上传前会先选「一模选填 / 每日选填」，
        # 非初三学生也可能拿一模当练习，入口不该因为年级被藏掉。
        "districts": district_list(),
        "show_districts": is_junior3,
        "daily": daily,
    }


@router.post("/api/cloud/game/homework/submissions")
async def cloud_homework_submit(
    request: Request,
    session_id: int,
    district_slug: str = Form(""),
    image: UploadFile = File(...),
    originals: list[UploadFile] = File(default=[]),
    db: Session = Depends(get_db),
):
    _session, student = _require_game_student(request, session_id, db)
    raw = await image.read(MAX_IMAGE_BYTES + 1)
    if len(raw) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail={"code": "TOO_LARGE", "message": "图片超过 10MB 限制"})
    if len(originals or []) > MAX_ORIGINAL_IMAGES:
        raise HTTPException(
            status_code=400,
            detail={"code": "TOO_MANY_ORIGINALS", "message": f"试卷原稿最多上传 {MAX_ORIGINAL_IMAGES} 张"},
        )
    original_blobs: list[bytes] = []
    for index, upload in enumerate(originals or [], start=1):
        data = await upload.read(MAX_IMAGE_BYTES + 1)
        if len(data) > MAX_IMAGE_BYTES:
            raise HTTPException(
                status_code=413,
                detail={"code": "TOO_LARGE", "message": f"第 {index} 张试卷原稿超过 10MB 限制"},
            )
        if data:
            original_blobs.append(data)
    try:
        row, created = create_submission(student, district_slug or "daily", raw, originals=original_blobs)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": "INVALID_IMAGE", "message": str(exc)}) from exc
    if created:
        start_grading(row.id)
    return {
        "id": row.id,
        "status": row.status,
        "stage": row.stage,
        "district_slug": row.district_slug,
        "district_name": row.district_name,
        "total_count": row.total_count,
        "duplicate": not created,
    }


@router.get("/api/cloud/game/homework/submissions/{submission_id}")
def cloud_homework_status(
    request: Request,
    submission_id: int,
    session_id: int,
    db: Session = Depends(get_db),
):
    _session, student = _require_game_student(request, session_id, db)
    detail = get_submission_for_student(submission_id, student.id)
    if detail is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "没有找到这次提交"})
    return _public_payload(detail)


@router.get("/api/cloud/game/homework/history")
def cloud_homework_history(request: Request, session_id: int, db: Session = Depends(get_db)):
    _session, student = _require_game_student(request, session_id, db)
    return {"items": student_history(student.id)}


def _require_teacher(request: Request) -> None:
    """管理员用本地令牌；教师会话由认证门注入身份，另由白名单与归属护栏把关。"""
    from mathbank import teacher_portal

    if teacher_portal.get_current_teacher() is not None:
        return
    from main import LOCAL_TOKEN

    supplied = str(request.headers.get("X-Local-Token") or request.cookies.get("local_token") or "")
    if not supplied or not secrets.compare_digest(supplied, LOCAL_TOKEN):
        raise HTTPException(status_code=403, detail="Forbidden: 请从题库首页进入该页面")


def teacher_homework_config():
    return {
        "version": "2026-v1",
        "title": "2026 上海一模选择填空",
        "districts": district_list(),
    }


def _teacher_allowed_student_ids() -> set[int] | None:
    """教师会话只应看到自己学生的选填提交；管理员返回 None（不限制）。"""

    from mathbank import teacher_portal

    if teacher_portal.get_current_teacher() is None:
        return None
    try:
        return set(teacher_portal.teacher_student_ids())
    except Exception:  # noqa: BLE001 - 拿不到归属就当没有学生，宁可少给数据
        return set()


def _assert_student_in_scope(student_id: int) -> None:
    from mathbank import teacher_portal

    if teacher_portal.get_current_teacher() is None:
        return
    try:
        teacher_portal.assert_student_access(int(student_id))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get("/api/homework/selection-concepts")
def teacher_selection_concepts(request: Request, db: Session = Depends(get_db)):
    """选填出题用：列出 K12 Concept 节点以及其中「能上答题卡」的选择/填空数量。

    口径尽量贴近 ``homework_pack.select_question_ids``：confirmed 标签、有答案、
    无配图、容易/较易。答题卡一行只写一个答案，所以多选题与多空填空不计入。
    """

    _require_teacher(request)
    rows = db.execute(
        text(
            """
            SELECT n.id AS id, n.name AS name, COALESCE(n.grade, '') AS grade,
                   COUNT(DISTINCT CASE WHEN q.question_type = 'single_choice' THEN q.id END) AS choice_count,
                   COUNT(DISTINCT CASE WHEN q.question_type = 'fill_in_blank' THEN q.id END) AS fill_count
            FROM k12_nodes n
            JOIN question_k12_labels l ON l.node_id = n.id AND l.status = 'confirmed'
            JOIN questions q ON q.id = l.question_id
            WHERE COALESCE(n.node_type, 'Concept') = 'Concept'
              AND q.question_type IN ('single_choice', 'fill_in_blank')
              AND q.difficulty IN ('level_1', 'level_2')
              AND COALESCE(q.answer_markdown, '') <> ''
              AND (q.image_paths IS NULL OR q.image_paths IN ('', '[]'))
            GROUP BY n.id, n.name, n.grade
            ORDER BY COALESCE(n.grade, ''), n.name
            """
        )
    ).all()
    excluded = ("分式方程", "分式方程的检验", "解分式方程")
    items = []
    for row in rows:
        name = str(row.name or "").strip()
        if not name or name.isdigit() or any(word in name for word in excluded):
            continue
        choice = int(row.choice_count or 0)
        fill = int(row.fill_count or 0)
        if choice + fill <= 0:
            continue
        items.append(
            {
                "id": str(row.id),
                "name": name,
                "grade": str(row.grade or ""),
                "choice_count": choice,
                "fill_count": fill,
                "total": choice + fill,
            }
        )
    return {"items": items}


@router.get("/api/homework/config")
def teacher_homework_config_route(request: Request):
    """选填批改页初始化：区目录 + 标题。

    这个路由 2026-11-16 之前只有 ``teacher_homework_config()`` 函数体、没有挂
    ``@router.get``，``/homework-admin`` 一进来就 ``GET /api/homework/config``
    404，页面停在「初始化失败：Not Found / 正在加载…」。
    """

    _require_teacher(request)
    return teacher_homework_config()


@router.post("/api/homework/selection-packs")
def teacher_create_selection_pack(
    request: Request,
    payload: dict | None = None,
    db: Session = Depends(get_db),
):
    """选填批改 → 出题：按老师勾选的 K12 知识点生成当天 18 题（9 选择 + 9 填空）。

    走的是「每日选填」同一条链路：``select_question_ids`` 只挑答题卡能判分的题
    （无配图、单个空、有答案、容易/较易），``create_pack`` 建题包并渲染教师答案卡；
    学生用 18 行通用答题卡作答、拍照上传，由 AI 对照答案卡自动批改。
    """

    _require_teacher(request)
    data = payload if isinstance(payload, dict) else {}
    try:
        student_id = int(data.get("student_id") or 0)
    except (TypeError, ValueError):
        student_id = 0
    student = db.query(Student).filter_by(id=student_id).first()
    if student is None:
        raise HTTPException(status_code=404, detail="未找到学生档案")
    _assert_student_in_scope(student.id)

    node_ids: list[str] = []
    for value in data.get("node_ids") or []:
        text = str(value or "").strip()
        if text and text not in node_ids:
            node_ids.append(text)
    if not node_ids:
        raise HTTPException(status_code=400, detail="请至少勾选一个知识点")

    question_ids = select_question_ids(db, student, node_ids)
    if len(question_ids) < HOMEWORK_COUNT:
        raise HTTPException(
            status_code=400,
            detail=(
                f"所选知识点的选择/填空题只够出 {len(question_ids)} 题，"
                f"答题卡是 {HOMEWORK_COUNT} 行，必须凑满 {HOMEWORK_COUNT} 题；"
                "请多勾几个知识点再试。"
            ),
        )
    type_rows = (
        db.query(Question.id, Question.question_type)
        .filter(Question.id.in_(question_ids))
        .all()
    )
    type_by_id = {int(row[0]): str(row[1]) for row in type_rows}
    choice_count = sum(1 for qid in question_ids if type_by_id.get(qid) == "single_choice")
    fill_count = sum(1 for qid in question_ids if type_by_id.get(qid) == "fill_in_blank")
    if min(choice_count, fill_count) < 6:
        raise HTTPException(
            status_code=400,
            detail=(
                f"选择/填空配比不足：选择 {choice_count} 题、填空 {fill_count} 题，"
                "两类各至少 6 题；请补选包含填空题的知识点。"
            ),
        )
    try:
        draft = create_homework_pack(db, student, question_ids=question_ids, replace=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    final_ids = pack_question_ids(draft)
    final_types = (
        {int(row[0]): str(row[1]) for row in db.query(Question.id, Question.question_type).filter(Question.id.in_(final_ids)).all()}
        if final_ids
        else {}
    )
    choice_count = sum(1 for qid in final_ids if final_types.get(qid) == "single_choice")
    fill_count = sum(1 for qid in final_ids if final_types.get(qid) == "fill_in_blank")
    portal_url = ""
    try:
        from main import _game_portal_url

        portal_url = _game_portal_url().rstrip("/")
    except Exception:  # noqa: BLE001 - 取不到入口只影响提示文字
        portal_url = ""
    return {
        "id": int(draft.id),
        "student_id": int(student.id),
        "student_name": student.name,
        "title": draft.title,
        "practice_date": draft.practice_date,
        "question_count": len(final_ids),
        "choice_count": choice_count,
        "fill_count": fill_count,
        "portal_url": portal_url,
        "downloads": {
            "pdf": f"/api/students/{student.id}/homework-packs/{draft.id}/export.pdf",
            "docx": f"/api/students/{student.id}/homework-packs/{draft.id}/export.docx",
            "answer_sheet": "/api/homework/answer-sheet.docx",
            "key_image": f"/api/homework/packs/{draft.id}/key.png",
        },
    }


@router.post("/api/homework/sync-from-cloud")
def teacher_homework_sync(request: Request):
    _require_teacher(request)
    try:
        return sync_from_cloud()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/homework/submissions")
def teacher_homework_list(
    request: Request,
    district: str = "",
    student_id: int | None = None,
    status: str = "",
    limit: int = 200,
):
    _require_teacher(request)
    items = list_submissions(
        district_slug=district,
        student_id=student_id,
        status=status,
        limit=limit,
    )
    allowed = _teacher_allowed_student_ids()
    if allowed is not None:
        items = [item for item in items if int(item.get("student_id") or 0) in allowed]
    return {"items": items}


@router.get("/api/homework/submissions/{submission_id}")
def teacher_homework_detail(request: Request, submission_id: int):
    _require_teacher(request)
    detail = get_submission(submission_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="没有找到这次提交")
    _assert_student_in_scope(detail["student_id"])
    return detail


@router.delete("/api/homework/submissions/{submission_id}")
def teacher_homework_delete(request: Request, submission_id: int):
    _require_teacher(request)
    existing = get_submission(submission_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="未找到提交")
    _assert_student_in_scope(existing["student_id"])
    try:
        deleted = delete_submission(submission_id)
    except SubmissionBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="未找到提交")
    return {"deleted": True}


@router.patch("/api/homework/submissions/{submission_id}/items/{number}")
def teacher_homework_override(request: Request, submission_id: int, number: int, payload: dict):
    _require_teacher(request)
    existing = get_submission(submission_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="没有找到这次提交")
    _assert_student_in_scope(existing["student_id"])
    verdict = str((payload or {}).get("verdict") or "").strip()
    note = str((payload or {}).get("note") or "").strip()
    if verdict not in {"correct", "wrong", "unreadable", "ignored"}:
        raise HTTPException(status_code=400, detail="verdict 必须是 correct / wrong / unreadable / ignored")
    try:
        detail = override_item(submission_id, number, verdict, note)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if detail is None:
        raise HTTPException(status_code=404, detail="没有找到这次提交")
    return detail


@router.post("/api/homework/submissions/{submission_id}/reopen")
def teacher_homework_reopen(request: Request, submission_id: int):
    _require_teacher(request)
    existing = get_submission(submission_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="没有找到这次提交")
    _assert_student_in_scope(existing["student_id"])
    try:
        detail = reopen_submission(submission_id)
    except SubmissionBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if detail is None:
        raise HTTPException(status_code=404, detail="没有找到这次提交")
    return detail


@router.get("/api/homework/keys/{slug}.png")
def homework_key_image(request: Request, slug: str):
    _require_teacher(request)
    if get_district(slug) is None:
        raise HTTPException(status_code=404, detail="区不存在")
    path = key_image_path(slug)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="答案图不存在")
    return FileResponse(str(path), media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


@router.get("/api/homework/assets/{filename}")
def teacher_homework_asset(filename: str, request: Request):
    _require_teacher(request)
    safe = Path(filename).name
    path = RESOURCE_DIR / "assets" / safe
    if not path.is_file():
        raise HTTPException(status_code=404, detail="图片不存在")
    return FileResponse(str(path), media_type="image/png", headers={"Cache-Control": "private, max-age=300"})

@router.get("/api/homework/wrong-book/students")
def teacher_wrong_book_students(request: Request):
    _require_teacher(request)
    return {"items": wrong_book_students()}


@router.get("/api/homework/wrong-book/{student_id}")
def teacher_wrong_book_student(student_id: int, request: Request):
    _require_teacher(request)
    book = wrong_book_for_student(student_id)
    if book is None:
        raise HTTPException(status_code=404, detail="未找到学生档案")
    return book


@router.get("/api/homework/wrong-book/{student_id}/export.docx")
def teacher_wrong_book_export(student_id: int, request: Request):
    _require_teacher(request)
    book = wrong_book_for_student(student_id)
    if book is None:
        raise HTTPException(status_code=404, detail="未找到学生档案")
    if not book["items"]:
        raise HTTPException(status_code=400, detail="该学生还没有错题")
    try:
        data = build_wrong_docx(book["student_name"], book["items"])
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Word 生成失败：{exc}") from exc
    from urllib.parse import quote
    filename = quote(f"{book['student_name']}_错题本.docx")
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename=wrong-book.docx; filename*=utf-8''{filename}"},
    )


@router.get("/api/homework/submissions/{submission_id}/wrong-export.docx")
def teacher_submission_wrong_export(submission_id: int, request: Request, version: str = "teacher"):
    """导出本次提交判为「错误」的题。

    ``version=teacher``（默认）教师版：含答案、解析和老师批注；
    ``version=student`` 学生版：空白重做卷，不印答案和批注。
    """
    _require_teacher(request)
    normalized_version = str(version or "teacher").strip().lower()
    if normalized_version not in {"student", "teacher"}:
        raise HTTPException(status_code=400, detail="仅支持导出学生版或教师版")
    include_answers = normalized_version == "teacher"
    book = wrong_book_for_submission(submission_id)
    if book is None:
        raise HTTPException(status_code=404, detail="未找到提交")
    if not book["items"]:
        raise HTTPException(status_code=400, detail="本次提交没有错题")
    try:
        data = build_wrong_docx(
            book["student_name"], book["items"],
            include_answers=include_answers,
            # 学生版（空白重做卷）首页印学生入口二维码，做完直接扫码上传。
            student_qr=True,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Word 生成失败：{exc}") from exc
    from urllib.parse import quote
    version_label = "教师版" if include_answers else "学生版"
    filename = quote(f"{book['student_name']}_{book['district_name']}_错题_{version_label}.docx")
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename=wrong-questions.docx; filename*=utf-8''{filename}"},
    )


@router.post("/api/students/{student_id}/homework-packs")
def teacher_create_homework_pack(
    student_id: int,
    request: Request,
    payload: dict | None = None,
    db: Session = Depends(get_db),
):
    _require_teacher(request)
    student = db.query(Student).filter_by(id=student_id).first()
    if student is None:
        raise HTTPException(status_code=404, detail="未找到学生档案")
    ids = []
    if isinstance(payload, dict):
        ids = [int(value) for value in (payload.get("question_ids") or []) if str(value).isdigit()]
    try:
        draft = create_homework_pack(db, student, question_ids=ids or None)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    data = draft.to_dict()
    data["key_image_url"] = f"/api/homework/packs/{draft.id}/key.png"
    return data


@router.get("/api/students/{student_id}/homework-packs/today")
def teacher_today_homework_pack(student_id: int, request: Request, db: Session = Depends(get_db)):
    _require_teacher(request)
    draft = find_homework_pack(db, student_id)
    if draft is None:
        return {"available": False, "id": 0}
    data = draft.to_dict()
    data["available"] = True
    data["key_image_url"] = f"/api/homework/packs/{draft.id}/key.png"
    return data


@router.get("/api/students/{student_id}/homework-packs/{pack_id}/export.docx")
def teacher_export_homework_pack(
    student_id: int,
    pack_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    _require_teacher(request)
    draft = db.query(PracticeDraft).filter_by(id=pack_id, student_id=student_id).first()
    if draft is None or not is_homework_pack(draft):
        raise HTTPException(status_code=404, detail="未找到作业题包")
    try:
        data, diagnostics = export_homework_docx(db, draft)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Word 生成失败：{exc}") from exc
    from urllib.parse import quote
    filename = quote(f"{draft.title or '每日作业'}.docx")
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f"attachment; filename=homework.docx; filename*=utf-8''{filename}",
            "X-Word-Diagnostics": str(diagnostics.get("warnings") or ""),
        },
    )


@router.get("/api/students/{student_id}/homework-packs/{pack_id}/export.pdf")
def teacher_export_homework_pack_pdf(
    student_id: int,
    pack_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    _require_teacher(request)
    draft = db.query(PracticeDraft).filter_by(id=pack_id, student_id=student_id).first()
    if draft is None or not is_homework_pack(draft):
        raise HTTPException(status_code=404, detail="未找到作业题包")
    try:
        data = export_homework_pdf(db, draft)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"PDF 生成失败：{exc}") from exc
    from urllib.parse import quote
    filename = quote(f"{draft.title or '每日作业'}.pdf")
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename=homework.pdf; filename*=utf-8''{filename}"
        },
    )


@router.get("/api/homework/answer-sheet.docx")
def teacher_blank_answer_sheet(request: Request):
    _require_teacher(request)
    from urllib.parse import quote

    try:
        data = build_blank_answer_sheet_docx()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"答题卡生成失败：{exc}") from exc
    filename = quote("每日作业答题卡_通用版.docx")
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f"attachment; filename=homework-answer-sheet.docx; filename*=utf-8''{filename}"
        },
    )


@router.get("/api/homework/answer-sheet.pdf")
def teacher_universal_answer_sheet(request: Request):
    """打印给学生用的 18 行通用答题卡（A4 一页，页眉自带上传作业二维码）。

    与 ``answer-sheet.docx`` 的区别：Word 那份是程序按当天题包现生成的空白卡，
    这一份是老师一直在印的**排版定稿**（本次做的区 / 姓名 / 班级 / 日期 + 学生入口二维码），
    所以直接下发 PDF，不再二次生成。
    """

    _require_teacher(request)
    from urllib.parse import quote

    path = UNIVERSAL_ANSWER_SHEET
    if not path.is_file():
        raise HTTPException(status_code=404, detail="通用答题卡文件缺失，请重新部署 mathbank/resources/homework")
    filename = quote("通用答题卡_18行_带上传二维码.pdf")
    return Response(
        content=path.read_bytes(),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename=universal-answer-sheet.pdf; filename*=utf-8''{filename}"
        },
    )


@router.get("/api/homework/packs/{pack_id}/key.png")
def teacher_homework_pack_key(pack_id: int, request: Request, db: Session = Depends(get_db)):
    _require_teacher(request)
    draft = db.query(PracticeDraft).filter_by(id=pack_id).first()
    if draft is None or not is_homework_pack(draft):
        raise HTTPException(status_code=404, detail="未找到作业题包")
    path = homework_key_image_file(pack_id)
    if not path.is_file():
        try:
            path = render_homework_key_image(db, draft)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"答案卡生成失败：{exc}") from exc
    return FileResponse(str(path), media_type="image/png", headers={"Cache-Control": "private, max-age=60"})


@router.get("/homework-admin", include_in_schema=False)
def homework_admin_page(request: Request):
    page = STATIC_DIR / "homework-admin.html"
    if not page.is_file():
        raise HTTPException(status_code=404, detail="教师页面不存在")
    from main import LOCAL_TOKEN
    supplied = str(request.headers.get("X-Local-Token") or request.cookies.get("local_token") or "")
    if not supplied or not secrets.compare_digest(supplied, LOCAL_TOKEN):
        raise HTTPException(status_code=403, detail="Forbidden: 请从题库首页进入作业批改留档")
    import json as _json
    html_text = page.read_text(encoding="utf-8")
    inject = f"<script>window.__localToken = {_json.dumps(LOCAL_TOKEN)};</script>"
    html_text = html_text.replace("<head>", "<head>" + inject, 1)
    response = HTMLResponse(html_text, headers={"Cache-Control": "no-store"})
    response.set_cookie("local_token", LOCAL_TOKEN, httponly=False, samesite="lax")
    return response







