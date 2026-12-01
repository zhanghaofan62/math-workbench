# -*- coding: utf-8 -*-
"""模块八「成品讲义」接口：八册 × 讲义/试卷两块，纯只读为主。

不读写 ``handout_units``，也不接触知识点与难度；页面路由
``/finished-handouts`` 在 main.py 注册，这里只提供数据接口。
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse

from mathbank import finished_handouts as fh
from mathbank.finished_handout_teaching_view import build_teaching_view, TeachingViewError

DOCX_MEDIA = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

router = APIRouter(prefix="/api/finished-handouts", tags=["finished-handouts"])


def _require_local_token(request: Request) -> None:
    """归档修正属于写操作，沿用备课台的本地令牌校验。"""
    expected = str(getattr(request.app.state, "local_token", "") or "")
    supplied = str(request.headers.get("X-Local-Token") or "")
    if expected and supplied != expected:
        raise HTTPException(status_code=403, detail="本地令牌无效")


@router.get("/overview")
def overview():
    """八个册次的讲义/试卷数量，用于选项卡角标。"""
    return {"terms": fh.term_overview(), "buckets": fh.BUCKET_LABELS}


@router.get("")
def list_items(
    grade_term: str = Query("", description="六上…九下；留空跨全部册次检索"),
    bucket: str | None = Query(None, description="handout | exam，留空返回两块"),
    q: str = Query("", description="标题关键词"),
):
    if grade_term and grade_term not in fh.TERMS:
        raise HTTPException(status_code=400, detail="未知册次")
    return {"items": fh.list_items(grade_term, bucket, q), "grade_term": grade_term}


@router.get("/asset")
def asset(path: str = Query(..., description="assets/figs/xxx.png")):
    """讲义 Markdown 里的插图，严格限制在公共插图目录内。"""
    target = fh.resolve_figure(path)
    if not target:
        raise HTTPException(status_code=404, detail="插图不存在")
    return FileResponse(str(target))


@router.get("/{item_id}")
def detail(item_id: int):
    item = fh.get_item(item_id)
    if not item:
        raise HTTPException(status_code=404, detail="成品讲义不存在")
    item["report"] = {
        "question_count": item.get("question_count", 0),
        "step_titles": fh.read_report(item).get("step_titles", []),
    }
    return item


@router.patch("/{item_id}")
def reclassify(item_id: int, payload: dict, request: Request):
    """人工把某份成品挪到别的册次或另一块，不影响讲义库。"""
    _require_local_token(request)
    item = fh.update_item(item_id, grade_term=payload.get("grade_term"), bucket=payload.get("bucket"))
    if not item:
        raise HTTPException(status_code=404, detail="成品讲义不存在")
    return item


@router.get("/{item_id}/teaching-view")
def teaching_view(item_id: int, request: Request):
    """Teacher-only projection; association and wrong-question writes are disabled."""
    _require_local_token(request)
    item = fh.get_item(item_id)
    if not item:
        raise HTTPException(status_code=404, detail="成品讲义不存在")
    target = fh.resolve_product(item, "teacher_md")
    if not target:
        raise HTTPException(status_code=404, detail="该成品没有教师版正文，可下载原文件查看")
    try:
        # Bound the read even if the file changes after stat; no paths in errors.
        with target.open("rb") as stream:
            raw = stream.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="教师版正文过大，暂无法展示")
        view = build_teaching_view(raw, source_key=str(item_id))
    except (OSError, TeachingViewError):
        raise HTTPException(status_code=422, detail="教师版正文无法读取或解析") from None
    return JSONResponse({"id": item_id, "title": item["title"], **view},
                        headers={"Cache-Control": "no-store"})


@router.get("/{item_id}/content")
def content(item_id: int, version: str = Query("student", description="student | teacher")):
    item = fh.get_item(item_id)
    if not item:
        raise HTTPException(status_code=404, detail="成品讲义不存在")
    key = "teacher_md" if version == "teacher" else "student_md"
    target = fh.resolve_product(item, key)
    if not target:
        raise HTTPException(status_code=404, detail="该版本尚未生成（可下载源 Word）")
    return JSONResponse({
        "id": item_id,
        "version": version,
        "title": item["title"],
        "markdown": target.read_text(encoding="utf-8"),
    })


@router.get("/{item_id}/download")
def download(
    item_id: int,
    version: str = Query("student", description="student | teacher | original"),
    name: str = Query("", description="original 时的源文件名"),
):
    item = fh.get_item(item_id)
    if not item:
        raise HTTPException(status_code=404, detail="成品讲义不存在")
    if version == "original":
        target = fh.resolve_original(item, name)
        label = Path(name).name
    else:
        key = "teacher_docx" if version == "teacher" else "student_docx"
        target = fh.resolve_product(item, key)
        label = f"{item['title']}_{'教师版' if version == 'teacher' else '学生版'}.docx"
    if not target:
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(str(target), media_type=DOCX_MEDIA, filename=label)
