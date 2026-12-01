# -*- coding: utf-8 -*-
"""大题作业的 HTTP 接口：老师出作业 / 学生拍照上传 / 批改页取数。"""

from __future__ import annotations

import json
import secrets
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from sqlalchemy.orm import Session

from mathbank import written_homework as wh
from mathbank.database import get_db
from mathbank.homework_api import _require_game_student
from mathbank.paths import STATIC_DIR

router = APIRouter()

MAX_PAGE_BYTES = 12 * 1024 * 1024
# 15 张照片合计上限：浏览器已压到 2000px（一张几百 KB），这里防的是异常客户端把内存打满
MAX_BATCH_BYTES = 60 * 1024 * 1024


def _require_teacher(request: Request) -> None:
    """管理员用本地令牌；教师会话由认证门注入身份，另由白名单与作业归属护栏把关。"""
    from mathbank import teacher_portal

    if teacher_portal.get_current_teacher() is not None:
        return
    from main import LOCAL_TOKEN

    supplied = str(request.headers.get("X-Local-Token") or request.cookies.get("local_token") or "")
    if not supplied or not secrets.compare_digest(supplied, LOCAL_TOKEN):
        raise HTTPException(status_code=403, detail="Forbidden: 请从题库首页进入作业批改")


def _page(name: str, request: Request, inject_token: bool = False, teacher_head: str = "") -> HTMLResponse:
    path: Path = STATIC_DIR / name
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"页面不存在：{name}")
    html = path.read_text(encoding="utf-8")
    if inject_token:
        from main import LOCAL_TOKEN

        script = f"<script>window.__localToken = {json.dumps(LOCAL_TOKEN)};</script>"
        html = html.replace("<head>", "<head>" + script, 1)
    elif teacher_head:
        html = html.replace("<head>", "<head>" + teacher_head, 1)
    response = HTMLResponse(html, headers={"Cache-Control": "no-store"})
    if inject_token:
        from main import LOCAL_TOKEN

        response.set_cookie("local_token", LOCAL_TOKEN, httponly=False, samesite="lax")
    return response


@router.get("/written-homework", include_in_schema=False)
def written_homework_page(request: Request):
    _require_teacher(request)
    from mathbank import teacher_portal

    teacher = teacher_portal.get_current_teacher()
    if teacher is not None:
        return _page("written-homework.html", request, inject_token=False, teacher_head=teacher_portal.teacher_head_script(teacher))
    return _page("written-homework.html", request, inject_token=True)


@router.get("/coin-admin", include_in_schema=False)
def coin_admin_page(request: Request):
    """老师端「奖励总览」：每个学生的硬币余额、来源、奖品进度与兑换情况。"""

    _require_teacher(request)
    from mathbank import teacher_portal

    teacher = teacher_portal.get_current_teacher()
    if teacher is not None:
        return _page(
            "coin-admin.html",
            request,
            inject_token=False,
            teacher_head=teacher_portal.teacher_head_script(teacher),
        )
    return _page("coin-admin.html", request, inject_token=True)


@router.get("/api/written/coin-overview")
def written_coin_overview(request: Request):
    """奖励总览数据：教师只返回自己名下学生。"""

    _require_teacher(request)
    from mathbank import coin_rewards, teacher_portal

    teacher = teacher_portal.get_current_teacher()
    ids = teacher_portal.teacher_student_ids() if teacher is not None else None
    return coin_rewards.overview(student_ids=ids)


@router.get("/written-upload", include_in_schema=False)
def written_upload_page(request: Request):
    return _page("written-upload.html", request)


@router.get("/offline-papers", include_in_schema=False)
def offline_papers_page(request: Request):
    _require_teacher(request)
    from mathbank import teacher_portal

    teacher = teacher_portal.get_current_teacher()
    if teacher is not None:
        return _page("offline-papers.html", request, inject_token=False, teacher_head=teacher_portal.teacher_head_script(teacher))
    return _page("offline-papers.html", request, inject_token=True)


@router.get("/api/written/offline-papers")
def written_offline_papers(request: Request):
    _require_teacher(request)
    from mathbank import offline_papers

    return {"items": offline_papers.public_specs(), "version": offline_papers.CATALOG_VERSION}


@router.get("/api/written/offline-papers/{spec_key}/sheet.pdf")
def written_offline_paper_sheet(spec_key: str, request: Request, kind: str = "worksheet"):
    _require_teacher(request)
    from mathbank import offline_papers

    if kind not in ("worksheet", "answer_card", "answer_key"):
        raise HTTPException(status_code=400, detail="kind 只能是 worksheet / answer_card / answer_key")
    spec = next((item for item in offline_papers.catalog_specs() if item.get("key") == spec_key), None)
    if spec is None:
        raise HTTPException(status_code=404, detail="没有这套线下卷")
    try:
        result = offline_papers.render_spec_pdfs(spec)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    path = result[kind]
    name = {"worksheet": "试卷", "answer_card": "答题卡", "answer_key": "答案"}[kind]
    return FileResponse(
        str(path),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"inline; filename*=utf-8''{quote(name + '_' + spec_key + '.pdf')}",
            "Cache-Control": "no-store",
        },
    )


@router.post("/api/written/offline-papers/{spec_key}/assign")
async def written_offline_paper_assign(spec_key: str, request: Request, db: Session = Depends(get_db)):
    _require_teacher(request)
    from mathbank import offline_papers, teacher_portal
    from mathbank.database import Student

    payload = await request.json()
    try:
        student_id = int(payload.get("student_id") or 0)
    except (TypeError, ValueError):
        student_id = 0
    if student_id <= 0:
        raise HTTPException(status_code=400, detail="请选择学生")
    student = db.query(Student).filter(Student.id == student_id).first()
    if student is None:
        raise HTTPException(status_code=404, detail="未找到学生档案")
    teacher = teacher_portal.get_current_teacher()
    if teacher is not None and student_id not in teacher_portal.teacher_student_ids():
        raise HTTPException(status_code=403, detail="只能给本人名下的学生生成")
    try:
        created = offline_papers.create_offline_homework(
            spec_key=spec_key,
            student_id=student.id,
            student_name=student.name,
            assign_date=str(payload.get("assign_date") or "").strip(),
            title=str(payload.get("title") or "").strip(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return wh.homework_detail(int(created["id"]))


@router.get("/api/written/concepts")
def written_concepts(request: Request, outline: str = "k12"):
    _require_teacher(request)
    kind = str(outline or "k12").lower()
    if kind not in wh.OUTLINE_KINDS:
        raise HTTPException(status_code=400, detail="大纲类型不支持")
    return {"outline": kind, "items": wh.concept_pool(kind)}


@router.get("/api/written/concept-tree")
def written_concept_tree(request: Request, outline: str = "k12"):
    """新建作业的逐级大纲树：体系 → 章 → 节 → 知识点，每级带可用题量与五档难度题量。"""

    _require_teacher(request)
    kind = str(outline or "k12").lower()
    if kind not in wh.OUTLINE_KINDS:
        raise HTTPException(status_code=400, detail="大纲类型不支持")
    return wh.outline_tree(kind)


@router.get("/api/written/preview/question")
def written_preview_question(request: Request, question_id: int):
    """预览步换题：取单道题的预览条目（不抽题、不写库）。"""

    _require_teacher(request)
    item = wh.preview_item(int(question_id))
    if item is None:
        raise HTTPException(status_code=404, detail="这道题不可用（已删除或缺答案）")
    return item


@router.get("/api/written/outlines")
def written_outlines(request: Request):
    _require_teacher(request)
    return {"items": [{"id": key, "name": wh.OUTLINE_LABELS[key]} for key in wh.OUTLINE_KINDS]}


@router.get("/api/written/students")
def written_students(request: Request):
    _require_teacher(request)
    from mathbank import teacher_portal

    items = wh.student_options()
    if teacher_portal.get_current_teacher() is not None:
        owned = teacher_portal.teacher_student_ids()
        items = [row for row in items if int(row.get("id") or 0) in owned]
    return {"items": items}


@router.get("/api/written/homeworks")
def written_homework_list(request: Request):
    _require_teacher(request)
    from mathbank import teacher_portal

    if teacher_portal.get_current_teacher() is not None:
        owned = teacher_portal.teacher_student_ids()
        rows = wh.list_homeworks()
        return {"items": [row for row in rows if int(row.get("student_id") or 0) in owned]}
    return {"items": wh.list_homeworks()}


def _parse_concepts(payload: dict) -> list[dict]:
    concepts = []
    for item in payload.get("concepts") or []:
        if not isinstance(item, dict):
            continue
        try:
            count = int(item.get("count") or 0)
        except (TypeError, ValueError):
            count = 0
        if not item.get("id") or count <= 0:
            continue
        concepts.append(
            {
                "id": str(item["id"]),
                "name": str(item.get("name") or ""),
                "count": count,
                "level": str(item.get("level") or "level_3"),
            }
        )
    return concepts


def _parse_outline(payload: dict) -> str:
    outline = str(payload.get("outline") or "k12").lower()
    return outline if outline in wh.OUTLINE_KINDS else "k12"


def _parse_selection_filters(payload: dict) -> dict:
    """抽题过滤：不出这个学生出过的题、按学生年级设上限（默认都开）。"""

    return wh.selection_filters(
        student_id=payload.get("student_id") or 0,
        skip_history=payload.get("skip_history"),
        history_days=payload.get("history_days") or 0,
        grade_ceiling=payload.get("grade_ceiling"),
    )


@router.post("/api/written/preview")
async def written_preview(request: Request):
    """只抽题不排版：老师先看看抽到哪些题，删掉不满意的那几道再生成。"""

    _require_teacher(request)
    payload = await request.json()
    concepts = _parse_concepts(payload)
    if not concepts:
        raise HTTPException(status_code=400, detail="请至少勾选一个知识点并设置题数")
    return wh.preview_questions(
        concepts, outline=_parse_outline(payload), filters=_parse_selection_filters(payload)
    )


@router.post("/api/written/homeworks")
async def written_homework_create(request: Request):
    _require_teacher(request)
    payload = await request.json()
    student_name = str(payload.get("student_name") or "").strip()
    if not student_name:
        raise HTTPException(status_code=400, detail="请填写学生姓名")
    concepts = _parse_concepts(payload)
    question_ids = []
    for raw in payload.get("question_ids") or []:
        try:
            value = int(raw)
        except (TypeError, ValueError):
            continue
        if value > 0:
            question_ids.append(value)
    if not concepts and not question_ids:
        raise HTTPException(status_code=400, detail="请至少勾选一个知识点并设置题数")
    assign_date = str(payload.get("assign_date") or "").strip()
    title = str(payload.get("title") or "").strip()
    if not title:
        month_day = assign_date[5:].replace("-", "月").lstrip("0") + "日" if assign_date else ""
        title = f"{student_name} · {month_day}数学作业" if month_day else f"{student_name} · 数学作业"
    try:
        result = wh.create_homework(
            student_id=int(payload.get("student_id") or 0),
            student_name=student_name,
            assign_date=assign_date,
            title=title,
            concepts=concepts,
            outline=_parse_outline(payload),
            question_ids=question_ids or None,
            estimated_minutes=payload.get("estimated_minutes") or 0,
            origin="paper" if str(payload.get("origin") or "").strip().lower() == "paper" else "",
            filters=_parse_selection_filters(payload),
            # 分天产出：模块二导出时老师选「分几天」；0 = 不分天（一天写完）。
            split_days=payload.get("split_days") or 0,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return result


@router.post("/api/written/homeworks/{homework_id}/questions/remove")
async def written_homework_remove_questions(homework_id: int, request: Request):
    """删掉作业里的若干题（按题号），重新排版并更新答题区。"""

    _require_teacher(request)
    payload = await request.json()
    try:
        return wh.remove_questions(homework_id, payload.get("numbers") or [])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/written/homeworks/{homework_id}/questions/replace")
async def written_homework_replace_question(homework_id: int, request: Request):
    """换题：把某道题换成题库里的另一道，位置/题号不变（编辑作业模式）。"""

    _require_teacher(request)
    payload = await request.json()
    try:
        return wh.replace_question(
            homework_id,
            number=payload.get("number") or 0,
            question_id=payload.get("question_id") or 0,
            new_question_id=payload.get("new_question_id"),
        )
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/written/homeworks/{homework_id}/questions/add")
async def written_homework_add_questions(homework_id: int, request: Request):
    """加题：在指定题号之后插入若干道题（编辑作业模式）。"""

    _require_teacher(request)
    payload = await request.json()
    try:
        return wh.add_questions(
            homework_id,
            payload.get("question_ids") or [],
            after=payload.get("after") or 0,
        )
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/api/written/homeworks/{homework_id}/estimate")
async def written_homework_set_estimate(homework_id: int, request: Request):
    """打印前改预估时间：重新排版 PDF 首页（学生已上传的作答图不受影响）。"""

    _require_teacher(request)
    payload = await request.json()
    try:
        return wh.set_estimated_minutes(homework_id, payload.get("estimated_minutes"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _student_upload_url(token: str) -> str:
    """构造学生作业上传地址。

    默认返回本站相对路径；已配置学生服务时使用部署者提供的地址。
    链接包含当前作业令牌，不宜记录到公开日志或反馈中。
    """

    if not token:
        return ""
    try:
        from main import _game_portal_url

        base = _game_portal_url().rstrip("/")
    except Exception:  # noqa: BLE001 - 取不到就退回相对路径
        base = ""
    return f"{base}/written-upload?t={token}" if base else f"/written-upload?t={token}"


@router.get("/api/written/homeworks/{homework_id}")
def written_homework_detail(homework_id: int, request: Request):
    _require_teacher(request)
    detail = wh.homework_detail(homework_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="作业不存在")
    detail["student_url"] = _student_upload_url(str(detail.get("token") or ""))
    return detail


@router.delete("/api/written/homeworks/{homework_id}")
def written_homework_delete(homework_id: int, request: Request):
    _require_teacher(request)
    if wh.homework_row(homework_id) is None:
        raise HTTPException(status_code=404, detail="作业不存在")
    wh._delete_homework(homework_id)
    return {"ok": True}


@router.patch("/api/written/homeworks/{homework_id}/grading/{number}")
async def written_homework_set_grading(homework_id: int, number: int, request: Request):
    """逐题批改：对 / 半对 / 计算错误-半对 / 不会 / 错 / 计算错误-全错 / 忽略 + 备注 + 学生选答。

    「半对」「错」会同步写进学生的作业错题本（source=homework），
    「对」「忽略」只留在批改记录里。
    """

    _require_teacher(request)
    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="批改内容格式不正确")
    verdict = payload.get("verdict") if "verdict" in payload else None
    note = payload.get("note") if "note" in payload else None
    student_choice = payload.get("student_choice") if "student_choice" in payload else None
    if verdict is not None and not isinstance(verdict, str):
        raise HTTPException(status_code=400, detail="verdict 只接受字符串")
    if note is not None and not isinstance(note, str):
        raise HTTPException(status_code=400, detail="note 只接受字符串")
    if student_choice is not None and not isinstance(student_choice, str):
        raise HTTPException(status_code=400, detail="student_choice 只接受字符串（例如 A 或 AB）")
    try:
        return wh.set_grading(
            homework_id, number, verdict=verdict, note=note, student_choice=student_choice
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


DOCX_MEDIA = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@router.get("/api/written/homeworks/{homework_id}/wrong-export.docx")
def written_homework_wrong_export(homework_id: int, request: Request, version: str = "teacher"):
    """导出这份作业判为「半对 / 不会 / 错」的题。

    ``version=teacher``（默认）教师版：含答案、解析和老师批注；
    ``version=student`` 学生版：空白重做卷，只留题干与作答线，不印答案和批注。
    """

    _require_teacher(request)
    normalized_version = str(version or "teacher").strip().lower()
    if normalized_version not in {"student", "teacher"}:
        raise HTTPException(status_code=400, detail="仅支持导出学生版或教师版")
    include_answers = normalized_version == "teacher"
    detail = wh.homework_detail(homework_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="作业不存在")
    items = wh.written_wrong_items(homework_id)
    if not items:
        raise HTTPException(status_code=400, detail="这份作业还没有判为「半对 / 不会 / 错」的题")
    from mathbank.wrong_book import build_homework_wrong_docx, content_disposition

    try:
        data = build_homework_wrong_docx(
            str(detail.get("student_name") or "学生"),
            items,
            include_answers=include_answers,
            # 学生版是给学生重做的空白卷：首页印学生入口二维码，写完扫码上传。
            student_qr=True,
        )
    except Exception as exc:  # noqa: BLE001 - 导出失败要回传可读原因
        raise HTTPException(status_code=503, detail=f"Word 导出失败，请检查 Word 导出组件：{exc}") from exc
    version_label = "教师版" if include_answers else "学生版"
    filename = f"{detail.get('student_name') or '学生'}_大题作业错题_{version_label}.docx"
    return Response(
        content=data,
        media_type=DOCX_MEDIA,
        headers={"Content-Disposition": content_disposition(filename)},
    )


@router.post("/api/written/homeworks/{homework_id}/wrong-redo")
def written_homework_wrong_redo(homework_id: int, request: Request):
    """把这份作业判为「半对 / 不会 / 错」的题做成今天的一份「错题重现」作业。"""

    _require_teacher(request)
    try:
        return wh.create_wrong_redo_homework(homework_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/written/homeworks/{homework_id}/paper.pdf")
def written_homework_pdf(homework_id: int, request: Request):
    _require_teacher(request)
    row = wh.homework_row(homework_id)
    if row is None or not row.get("pdf_path"):
        raise HTTPException(status_code=404, detail="作业 PDF 不存在")
    path = Path(row["pdf_path"])
    if not path.is_file():
        raise HTTPException(status_code=404, detail="作业 PDF 已被移动或删除")
    filename = f"{row['title']}.pdf"
    return FileResponse(str(path), media_type="application/pdf", filename=filename)


@router.get("/api/written/homeworks/{homework_id}/answer-card.pdf")
def written_homework_answer_card(homework_id: int, request: Request):
    _require_teacher(request)
    detail = wh.homework_detail(homework_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="作业不存在")
    row = wh.homework_row(homework_id)
    config = json.loads(row["config_json"] or "{}") if row else {}
    target = Path(str(config.get("answer_card_path") or ""))
    if not target.is_file():
        raise HTTPException(status_code=404, detail="这份作业没有答题卡 PDF")
    return FileResponse(str(target), media_type="application/pdf", headers={"Cache-Control": "no-store"})


@router.get("/api/written/homeworks/{homework_id}/answer-key.pdf")
def written_homework_answer_key(homework_id: int, request: Request):
    _require_teacher(request)
    row = wh.homework_row(homework_id)
    if row is None:
        raise HTTPException(status_code=404, detail="作业不存在")
    config = json.loads(row["config_json"] or "{}") if row else {}
    target = Path(str(config.get("answer_key_path") or ""))
    if not target.is_file():
        raise HTTPException(status_code=404, detail="这份作业没有答案 PDF")
    return FileResponse(str(target), media_type="application/pdf", headers={"Cache-Control": "no-store"})


@router.get("/api/cloud/game/written/current")
def written_current_for_student(request: Request, session_id: int, db: Session = Depends(get_db)):
    """学生端「每日解答题」入口：返回这名学生最近一份解答题作业和上传进度。"""

    _session, student = _require_game_student(request, session_id, db)
    item = wh.current_homework_for_student(student.id)
    if item is None:
        return {"available": False}
    return {
        "available": True,
        **item,
        "upload_path": f"/written-upload?t={item['token']}",
    }


@router.get("/api/cloud/game/written/upload/{token}")
def written_upload_info(token: str):
    row = wh.homework_by_token(token)
    if row is None:
        raise HTTPException(status_code=404, detail="链接无效或作业已删除")
    detail = wh.homework_detail(int(row["id"]))
    layout = detail["layout"] if detail else []
    submission = detail["submission"] if detail else None
    page_map: dict[int, list[int]] = {}
    for box in layout:
        page_map.setdefault(int(box["page"]) + 1, []).append(int(box["number"]))
    uploaded = {int(item.get("index") or 0): item.get("url") for item in (submission or {}).get("pages", [])}
    page_count = int(layout[0].get("page_count") or 0) if layout else 0
    state = wh.photo_state(int(row["id"]))
    return {
        "title": row["title"],
        "student_name": row["student_name"],
        "assign_date": row["assign_date"],
        "estimated_minutes": detail["estimated_minutes"] if detail else 0,
        "page_count": page_count,
        "question_count": len(detail["questions"]) if detail else 0,
        # 整批照片上传：学生一次传 ≤15 张，AI 认出每张是哪几题，这里把结果一起下发
        "upload": state,
        "photos": state.get("photos") or [],
        "missing": state.get("missing") or [],
        "duplicates": state.get("duplicates") or {},
        "analysis": state.get("analysis") or {},
        "complete": bool(state.get("complete")),
        "photo_limit": state.get("photo_limit") or wh.MAX_PHOTOS,
        "pages": [
            {
                "index": index,
                "questions": page_map.get(index, []),
                "uploaded": index in uploaded,
                "url": uploaded.get(index, ""),
            }
            for index in range(1, page_count + 1)
        ],
    }


@router.post("/api/cloud/game/written/upload-batch")
async def written_upload_batch(
    token: str = Form(...),
    images: list[UploadFile] = File(...),
    day: int = Form(0),
):
    """学生一次上传多张作答照片（最多 15 张）。

    照片顺序可以乱、可以一张照片里有两道题、也可以漏拍：保存后立刻返回，
    AI 认题在后台线程里跑，学生页面轮询 ``GET /api/cloud/game/written/upload/{token}``
    拿结果（每张照片对应哪几题、漏了哪几题）。
    """

    row = wh.homework_by_token(token)
    if row is None:
        raise HTTPException(status_code=404, detail="链接无效或作业已删除")
    if not images:
        raise HTTPException(status_code=400, detail="没有收到图片")
    if len(images) > wh.MAX_PHOTOS:
        raise HTTPException(
            status_code=400,
            detail=f"一次最多上传 {wh.MAX_PHOTOS} 张照片，这次选了 {len(images)} 张",
        )

    blobs: list[bytes] = []
    total = 0
    for image in images:
        raw = await image.read(MAX_PAGE_BYTES + 1)
        if len(raw) > MAX_PAGE_BYTES:
            raise HTTPException(status_code=413, detail="有图片超过 12MB，请压缩后重试")
        if not raw:
            continue
        total += len(raw)
        if total > MAX_BATCH_BYTES:
            raise HTTPException(status_code=413, detail="这批照片太大了，请分两次上传或先压缩")
        blobs.append(raw)
    if not blobs:
        raise HTTPException(status_code=400, detail="没有收到可用的图片")

    try:
        state = wh.save_photos(int(row["id"]), blobs, day=day)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    wh.start_analysis(int(row["id"]))
    return {"ok": True, **state}


@router.post("/api/cloud/game/written/upload/{token}/analyze")
def written_upload_analyze(token: str):
    """重新识别（AI 失败 / 补拍之后手动触发）。"""

    row = wh.homework_by_token(token)
    if row is None:
        raise HTTPException(status_code=404, detail="链接无效或作业已删除")
    if not wh.photo_state(int(row["id"])).get("photos"):
        raise HTTPException(status_code=400, detail="还没有照片可以识别")
    started = wh.start_analysis(int(row["id"]))
    return {"ok": True, "started": started, "upload": wh.photo_state(int(row["id"]))}


@router.post("/api/written/homeworks/{homework_id}/analyze")
def written_homework_analyze(homework_id: int, request: Request):
    """老师端重跑照片识别（学生不在也没关系）。"""

    _require_teacher(request)
    if wh.homework_row(homework_id) is None:
        raise HTTPException(status_code=404, detail="作业不存在")
    if not wh.photo_state(homework_id).get("photos"):
        raise HTTPException(status_code=400, detail="这份作业还没有整批上传的照片")
    started = wh.start_analysis(int(homework_id))
    return {"ok": True, "started": started, "upload": wh.photo_state(int(homework_id))}


@router.post("/api/written/homeworks/{homework_id}/photos/{index}/rotate")
def written_photo_rotate(
    homework_id: int,
    index: int,
    request: Request,
    payload: dict | None = Body(None),
):
    """老师把拍歪的作答照片转正：每次 90°，写回归档，刷新后仍是转正后的样子。

    ``{"direction": "left"|"right"}`` 或 ``{"degrees": 90}``；原图不动，
    普通拍照作业重生成展示图，线下答题卡卷还会重切每道题的作答框。
    """

    _require_teacher(request)
    if wh.homework_row(int(homework_id)) is None:
        raise HTTPException(status_code=404, detail="作业不存在")
    body = payload if isinstance(payload, dict) else {}
    degrees = body.get("degrees")
    degrees_value: int | None = None
    if degrees is not None:
        try:
            degrees_value = int(degrees)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="degrees 必须是 90 的整数倍") from exc
    try:
        state = wh.rotate_photo(
            int(homework_id),
            int(index),
            direction=str(body.get("direction") or ""),
            degrees=degrees_value,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, **state}


@router.delete("/api/cloud/game/written/upload/{token}/photo/{index}")
def written_upload_photo_delete(token: str, index: int):
    """学生删掉一张照片（拍糊了 / 拍重复了）。"""

    row = wh.homework_by_token(token)
    if row is None:
        raise HTTPException(status_code=404, detail="链接无效或作业已删除")
    try:
        state = wh.delete_photo(int(row["id"]), int(index))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, **state}


@router.post("/api/cloud/game/written/upload")
async def written_upload(
    token: str = Form(...),
    page: int = Form(...),
    quad: str = Form(""),
    image: UploadFile = File(...),
):
    row = wh.homework_by_token(token)
    if row is None:
        raise HTTPException(status_code=404, detail="链接无效或作业已删除")
    raw = await image.read(MAX_PAGE_BYTES + 1)
    if len(raw) > MAX_PAGE_BYTES:
        raise HTTPException(status_code=413, detail="图片超过 12MB，请压缩后重试")
    if not raw:
        raise HTTPException(status_code=400, detail="没有收到图片")

    quad_value = None
    if quad:
        try:
            parsed = json.loads(quad)
            if isinstance(parsed, list) and len(parsed) == 4:
                quad_value = [[float(point[0]), float(point[1])] for point in parsed]
        except (TypeError, ValueError):
            quad_value = None

    try:
        result = wh.save_page(int(row["id"]), int(page), raw, quad_value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return result


# ---------------------------------------------------------------------------
# 学生硬币与奖品集齐兑换（2026-11-30）
#
# 学生端只认上传链接里的作业 token（与 /api/cloud/game/written/upload/{token}
# 同一把钥匙），所以这四条都不需要本地令牌；安全中间件对 /api/cloud/ 前缀的
# POST 本来就不校验 LOCAL_TOKEN，这里不要另加校验。
# ---------------------------------------------------------------------------


def _reward_student_id(row) -> int:
    return int(row["student_id"] or 0) if row else 0


@router.get("/api/cloud/game/written/upload/{token}/rewards")
def written_upload_rewards(token: str):
    """奖品面板要的全部状态：余额、两款奖品每格进度、未读提示。"""

    row = wh.homework_by_token(token)
    if row is None:
        raise HTTPException(status_code=404, detail="链接无效或作业已删除")
    from mathbank import coin_rewards

    return coin_rewards.rewards_payload(
        _reward_student_id(row), student_name=str(row["student_name"] or "")
    )


@router.post("/api/cloud/game/written/upload/{token}/rewards/invest")
def written_upload_rewards_invest(token: str, payload: dict = Body(default={})):
    """投 1 枚硬币到某一款奖品。"""

    row = wh.homework_by_token(token)
    if row is None:
        raise HTTPException(status_code=404, detail="链接无效或作业已删除")
    from mathbank import coin_rewards

    try:
        return coin_rewards.invest(
            _reward_student_id(row),
            str(payload.get("prize") or ""),
            str(payload.get("part") or ""),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/cloud/game/written/upload/{token}/rewards/redeem")
def written_upload_rewards_redeem(token: str, payload: dict = Body(default={})):
    """攒满后申请兑换：只把进度发给老师，实物由老师线下发。"""

    row = wh.homework_by_token(token)
    if row is None:
        raise HTTPException(status_code=404, detail="链接无效或作业已删除")
    from mathbank import coin_rewards

    try:
        return coin_rewards.redeem(
            _reward_student_id(row),
            str(payload.get("prize") or ""),
            str(payload.get("part") or ""),
            student_name=str(row["student_name"] or ""),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/cloud/game/written/upload/{token}/rewards/seen")
def written_upload_rewards_seen(token: str):
    """学生端提示框已经展示过这批硬币，别在下次打开时再弹。"""

    row = wh.homework_by_token(token)
    if row is None:
        raise HTTPException(status_code=404, detail="链接无效或作业已删除")
    from mathbank import coin_rewards

    marked = coin_rewards.mark_seen(_reward_student_id(row))
    return {"ok": True, "marked": int(marked or 0)}


@router.get("/api/cloud/game/portal/rewards")
def portal_rewards(request: Request, session_id: int, db: Session = Depends(get_db)):
    'portal rewards.'

    _session, student = _require_game_student(request, session_id, db)
    from mathbank import coin_rewards

    return coin_rewards.rewards_payload(int(student.id), student_name=str(student.name or ""))


@router.post("/api/cloud/game/portal/rewards/seen")
def portal_rewards_seen(request: Request, session_id: int, db: Session = Depends(get_db)):
    _session, student = _require_game_student(request, session_id, db)
    from mathbank import coin_rewards

    return {"ok": True, "marked": int(coin_rewards.mark_seen(int(student.id)) or 0)}


@router.post("/api/cloud/game/portal/rewards/invest")
def portal_rewards_invest(request: Request, payload: dict = Body(default={}), session_id: int = 0,
                          db: Session = Depends(get_db)):
    """学生入口面板里直接投 1 枚硬币（2026-12-01 老师要求：不用再跳去上传页）。"""

    _session, student = _require_game_student(request, session_id, db)
    from mathbank import coin_rewards

    try:
        return coin_rewards.invest(
            int(student.id),
            str(payload.get("prize") or ""),
            str(payload.get("part") or ""),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/cloud/game/portal/rewards/redeem")
def portal_rewards_redeem(request: Request, payload: dict = Body(default={}), session_id: int = 0,
                          db: Session = Depends(get_db)):
    """学生入口面板里直接兑换：攒满后点确认，进度推给老师。"""

    _session, student = _require_game_student(request, session_id, db)
    from mathbank import coin_rewards

    try:
        return coin_rewards.redeem(
            int(student.id),
            str(payload.get("prize") or ""),
            str(payload.get("part") or ""),
            student_name=str(student.name or ""),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/written/prize-redemptions")
def written_prize_redemptions(request: Request, limit: int = 200):
    """老师端「奖品兑换记录」：教师会话只看自己名下学生，管理员看全部。"""

    _require_teacher(request)
    from mathbank import coin_rewards, teacher_portal

    teacher = teacher_portal.get_current_teacher()
    ids = teacher_portal.teacher_student_ids() if teacher is not None else None
    return {"items": coin_rewards.redemptions(student_ids=ids, limit=int(limit or 200))}
