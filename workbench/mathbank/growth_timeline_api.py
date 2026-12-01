"""成长时间线页面与接口（机构学生家长只读成长记录）。

教师端页面 ``/growth-timeline``，家长只读页 ``/g/{token}``。

两套入口的权限面**完全隔离**，与 ``lesson_plan_api`` 的家长二维码同一套模式：

* 教师端 ``/api/growth-timeline/*``：必须带教师本地令牌（``_require_teacher``）。
* 家长端 ``GET /api/public/growth-timeline/{token}`` 与 ``GET /g/{token}``：
  只认分享令牌，中间件只对这两个前缀放行 GET，写请求一律 403。
"""

from __future__ import annotations

import datetime as dt
import json as _json
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy.orm import Session

from mathbank.database import Student, StudentLessonFeedback, _utcnow_naive, get_db
from mathbank.growth_timeline import (
    MAX_FEEDBACK_LENGTH,
    MAX_LESSON_MINUTES,
    MAX_STAR,
    MAX_TOPIC_LENGTH,
    MIN_LESSON_MINUTES,
    SETTING_DEFAULT_MINUTES,
    GrowthManualNode,
    GrowthShare,
    default_minutes_for,
    hours_text,
    normalize_mastery,
    timeline_payload,
)
from mathbank.homework_api import _require_teacher
from mathbank.paths import STATIC_DIR
from mathbank.student_visibility import visible_students

router = APIRouter()

PUBLIC_PATH_PREFIX = "/api/public/growth-timeline/"
PAGE_PATH_PREFIX = "/g/"
SHARE_TOKEN_BYTES = 32


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def _student_or_404(db: Session, student_id: int) -> Student:
    student = db.query(Student).filter_by(id=student_id).first()
    if student is None:
        raise HTTPException(status_code=404, detail="未找到学生档案")
    return student


def _node_or_404(db: Session, student_id: int, node_id: int) -> GrowthManualNode:
    node = (
        db.query(GrowthManualNode)
        .filter_by(id=node_id, student_id=student_id)
        .first()
    )
    if node is None:
        raise HTTPException(status_code=404, detail="未找到这条课程记录")
    return node


def _clean_text(value, limit: int, *, field: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, (str, int, float)):
        raise HTTPException(status_code=400, detail=f"{field}必须是文字")
    return str(value).strip()[:limit]


def _clean_stars(value, *, field: str) -> int:
    if value is None or value == "":
        return 0
    try:
        stars = int(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"{field}必须是 0-{MAX_STAR} 的整数") from exc
    if not 0 <= stars <= MAX_STAR:
        raise HTTPException(status_code=400, detail=f"{field}必须是 0-{MAX_STAR} 的整数")
    return stars


def _clean_date(value, *, required: bool = True) -> str:
    text = str(value or "").strip()
    if not text:
        if required:
            raise HTTPException(status_code=400, detail="请填写上课日期")
        return ""
    try:
        parsed = dt.date.fromisoformat(text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="上课日期格式应为 YYYY-MM-DD") from exc
    return parsed.isoformat()


def _mastery_or_400(value) -> int | None:
    try:
        return normalize_mastery(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _student_extra(student: Student) -> dict:
    try:
        extra = _json.loads(student.extra_json or "{}")
    except (TypeError, ValueError):
        extra = {}
    return extra if isinstance(extra, dict) else {}


def _share_url(request: Request, token: str) -> str:
    """家长扫码要打开的完整地址（公网域名优先，反代下取转发头）。"""

    import os

    configured = (os.environ.get("MATHBANK_PUBLIC_BASE_URL") or "").strip()
    if not configured:
        try:
            from mathbank.daily_export import public_base_url

            candidate = (public_base_url() or "").strip()
            if candidate and "127.0.0.1" not in candidate and "localhost" not in candidate:
                configured = candidate
        except Exception:  # noqa: BLE001 - 配置缺失不该阻断分享
            configured = ""
    if configured:
        base = configured.rstrip("/")
    else:
        scheme = (request.headers.get("X-Forwarded-Proto") or request.url.scheme or "http").split(",")[0].strip()
        host = (request.headers.get("X-Forwarded-Host") or request.headers.get("Host") or request.url.netloc).split(",")[0].strip()
        base = f"{scheme}://{host}".rstrip("/")
    return f"{base}{PAGE_PATH_PREFIX}{token}"


def _share_state(db: Session, student: Student, request: Request | None = None) -> dict:
    share = db.query(GrowthShare).filter_by(student_id=student.id).first()
    active = bool(share and share.enabled)
    if active and share.expires_at is not None and share.expires_at <= _utcnow():
        active = False
    token = (share.token or "") if active else ""
    state = {
        "enabled": 1 if active else 0,
        "created_at": share.created_at.isoformat() + "Z" if share and share.created_at else None,
        "expires_at": share.expires_at.isoformat() + "Z" if share and share.expires_at else None,
        "url": "",
        "qr_url": "",
    }
    if request is not None and token:
        state["url"] = _share_url(request, token)
        state["qr_url"] = f"/api/growth-timeline/students/{student.id}/share/qrcode?t={token}"
    return state


# ---------------------------------------------------------------------------
# 教师端接口
# ---------------------------------------------------------------------------


@router.get("/api/growth-timeline/students")
def growth_students(request: Request, db: Session = Depends(get_db)):
    """学生下拉：只给 id / 姓名 / 年级 / 班级 + 课次计数，不带任何档案细节。"""

    _require_teacher(request)
    from mathbank import teacher_portal

    students = visible_students(
        teacher_portal.filter_owned_students(
            db.query(Student).order_by(Student.name.asc(), Student.id.asc()).all()
        )
    )
    counts: dict[int, int] = {}
    for row in db.query(StudentLessonFeedback.student_id).filter(
        StudentLessonFeedback.status == "completed"
    ):
        counts[row[0]] = counts.get(row[0], 0) + 1
    manual_counts: dict[int, int] = {}
    for row in db.query(GrowthManualNode.student_id):
        manual_counts[row[0]] = manual_counts.get(row[0], 0) + 1
    return {
        "items": [
            {
                "id": student.id,
                "name": student.name or "",
                "grade": student.grade or "",
                "class_name": student.class_name or "",
                "lesson_count": counts.get(student.id, 0) + manual_counts.get(student.id, 0),
                "default_lesson_minutes": default_minutes_for(student),
            }
            for student in students
        ]
    }


@router.get("/api/growth-timeline/students/{student_id}")
def growth_timeline(
    student_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    _require_teacher(request)
    student = _student_or_404(db, student_id)
    payload = timeline_payload(db, student, include_internal=True)
    payload["settings"] = {
        "default_lesson_minutes": default_minutes_for(student),
        "min_lesson_minutes": MIN_LESSON_MINUTES,
        "max_lesson_minutes": MAX_LESSON_MINUTES,
    }
    payload["share"] = _share_state(db, student, request)
    return payload


@router.patch("/api/growth-timeline/students/{student_id}/settings")
def update_growth_settings(
    student_id: int,
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
):
    """每节默认时长：只影响累计时长口径，不动任何课次记录。"""

    _require_teacher(request)
    student = _student_or_404(db, student_id)
    if not isinstance(payload, dict) or "default_lesson_minutes" not in payload:
        raise HTTPException(status_code=400, detail="缺少 default_lesson_minutes")
    try:
        minutes = int(payload.get("default_lesson_minutes"))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="每节默认时长必须是整数分钟") from exc
    if not MIN_LESSON_MINUTES <= minutes <= MAX_LESSON_MINUTES:
        raise HTTPException(
            status_code=400,
            detail=f"每节默认时长必须在 {MIN_LESSON_MINUTES}-{MAX_LESSON_MINUTES} 分钟之间",
        )
    extra = _student_extra(student)
    extra[SETTING_DEFAULT_MINUTES] = minutes
    student.extra_json = _json.dumps(extra, ensure_ascii=False)
    db.commit()
    return {
        "status": "success",
        "settings": {
            "default_lesson_minutes": minutes,
            "default_lesson_hours_text": hours_text(minutes),
        },
    }


# ---------------------------------------------------------------------------
# 手动课次节点（没有走 AI 反馈的课）
# ---------------------------------------------------------------------------


def _apply_node_payload(node: GrowthManualNode, payload: dict, *, creating: bool) -> None:
    if not isinstance(payload, dict) or not payload:
        raise HTTPException(status_code=400, detail="没有需要保存的内容")

    if creating or "lesson_date" in payload:
        node.lesson_date = _clean_date(payload.get("lesson_date"))
    if creating or "topic" in payload:
        topic = _clean_text(payload.get("topic"), MAX_TOPIC_LENGTH, field="本节内容")
        if creating and not topic:
            raise HTTPException(status_code=400, detail="请填写本节内容")
        if not topic and not creating:
            raise HTTPException(status_code=400, detail="本节内容不能为空")
        node.topic = topic
    if creating or "mastery_percent" in payload:
        node.mastery_percent = _mastery_or_400(payload.get("mastery_percent"))
    if "parent_feedback" in payload:
        node.parent_feedback = _clean_text(
            payload.get("parent_feedback"), MAX_FEEDBACK_LENGTH, field="学习反馈"
        )
    if "calculation_ability_stars" in payload:
        node.calculation_ability_stars = _clean_stars(
            payload.get("calculation_ability_stars"), field="计算能力星级"
        )
    if "classroom_performance_stars" in payload:
        node.classroom_performance_stars = _clean_stars(
            payload.get("classroom_performance_stars"), field="课堂表现星级"
        )
    if "duration_minutes" in payload:
        raw = payload.get("duration_minutes")
        if raw in (None, ""):
            node.duration_minutes = None
        else:
            try:
                minutes = int(raw)
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail="本课时长必须是整数分钟") from exc
            if not MIN_LESSON_MINUTES <= minutes <= MAX_LESSON_MINUTES:
                raise HTTPException(
                    status_code=400,
                    detail=f"本课时长必须在 {MIN_LESSON_MINUTES}-{MAX_LESSON_MINUTES} 分钟之间",
                )
            node.duration_minutes = minutes


@router.post("/api/growth-timeline/students/{student_id}/nodes")
def create_growth_node(
    student_id: int,
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
):
    """手动补一节没发反馈的课：同一天允许多节，不触发「后三节课」重算。"""

    _require_teacher(request)
    student = _student_or_404(db, student_id)
    node = GrowthManualNode(student_id=student.id)
    _apply_node_payload(node, payload, creating=True)
    db.add(node)
    try:
        db.commit()
    except Exception as exc:  # noqa: BLE001 - 失败要回滚，不能留半截
        db.rollback()
        raise HTTPException(status_code=500, detail=f"保存课程记录失败：{str(exc)[:200]}") from exc
    db.refresh(node)
    return {"status": "success", "node": {"key": f"manual:{node.id}", "id": node.id}}


@router.patch("/api/growth-timeline/students/{student_id}/nodes/{node_id}")
def update_growth_node(
    student_id: int,
    node_id: int,
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
):
    _require_teacher(request)
    _student_or_404(db, student_id)
    node = _node_or_404(db, student_id, node_id)
    _apply_node_payload(node, payload, creating=False)
    try:
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        raise HTTPException(status_code=500, detail=f"保存课程记录失败：{str(exc)[:200]}") from exc
    return {"status": "success"}


@router.delete("/api/growth-timeline/students/{student_id}/nodes/{node_id}")
def delete_growth_node(
    student_id: int,
    node_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    _require_teacher(request)
    _student_or_404(db, student_id)
    node = _node_or_404(db, student_id, node_id)
    db.delete(node)
    db.commit()
    return {"status": "success"}


@router.patch("/api/growth-timeline/students/{student_id}/feedback/{feedback_id}/mastery")
def update_feedback_mastery(
    student_id: int,
    feedback_id: int,
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
):
    """补填 / 修改某条 AI 反馈的掌握度（历史反馈没有这个数字）。"""

    _require_teacher(request)
    _student_or_404(db, student_id)
    record = (
        db.query(StudentLessonFeedback)
        .filter_by(id=feedback_id, student_id=student_id)
        .first()
    )
    if record is None:
        raise HTTPException(status_code=404, detail="未找到这条课后反馈")
    if not isinstance(payload, dict) or "mastery_percent" not in payload:
        raise HTTPException(status_code=400, detail="缺少 mastery_percent")
    record.mastery_percent = _mastery_or_400(payload.get("mastery_percent"))
    db.commit()
    return {"status": "success", "mastery_percent": record.mastery_percent}


# ---------------------------------------------------------------------------
# 分享（家长只读二维码）
# ---------------------------------------------------------------------------


@router.post("/api/growth-timeline/students/{student_id}/share")
def create_growth_share(
    student_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    """生成或重新生成二维码：旧链接立刻失效。"""

    _require_teacher(request)
    student = _student_or_404(db, student_id)
    share = db.query(GrowthShare).filter_by(student_id=student.id).first()
    if share is None:
        share = GrowthShare(student_id=student.id, token="")
        db.add(share)
    share.token = secrets.token_urlsafe(SHARE_TOKEN_BYTES)
    share.enabled = 1
    share.created_at = _utcnow_naive()
    share.expires_at = None
    db.commit()
    db.refresh(share)
    return {"status": "success", "share": _share_state(db, student, request)}


@router.get("/api/growth-timeline/students/{student_id}/share")
def get_growth_share(
    student_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    _require_teacher(request)
    student = _student_or_404(db, student_id)
    return {"status": "success", "share": _share_state(db, student, request)}


@router.delete("/api/growth-timeline/students/{student_id}/share")
def revoke_growth_share(
    student_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    """停用：旧二维码扫进来 404。"""

    _require_teacher(request)
    student = _student_or_404(db, student_id)
    share = db.query(GrowthShare).filter_by(student_id=student.id).first()
    if share is not None:
        share.enabled = 0
        db.commit()
    return {"status": "success", "share": _share_state(db, student, request)}


@router.get("/api/growth-timeline/students/{student_id}/share/qrcode")
def growth_share_qrcode(
    student_id: int,
    t: str,
    request: Request,
    db: Session = Depends(get_db),
):
    """本地渲染二维码 PNG，不依赖任何外部二维码服务。"""

    _require_teacher(request)
    student = _student_or_404(db, student_id)
    share = share_by_token(db, t)
    if share is None or share.student_id != student.id:
        raise HTTPException(status_code=404, detail="分享链接不存在或已失效")
    url = _share_url(request, share.token)
    try:
        import io

        import qrcode
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail="二维码组件不可用") from exc
    image = qrcode.make(url)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return Response(
        content=buffer.getvalue(),
        media_type="image/png",
        headers={"Cache-Control": "no-store"},
    )


# ---------------------------------------------------------------------------
# 家长只读通道
# ---------------------------------------------------------------------------


def share_by_token(db: Session, token: str) -> GrowthShare | None:
    """按令牌取分享；空 / 未启用 / 已过期一律视为不存在。"""

    token = (token or "").strip()
    if not token or len(token) < 16:
        return None
    share = db.query(GrowthShare).filter(GrowthShare.token == token).first()
    if share is None or not share.enabled:
        return None
    if share.expires_at is not None and share.expires_at <= _utcnow():
        return None
    return share


@router.get(PUBLIC_PATH_PREFIX + "{token}", include_in_schema=False)
def public_growth_timeline(token: str, db: Session = Depends(get_db)):
    """家长只读数据：一条令牌只能读到它自己那个学生，且不含任何内部标识。"""

    share = share_by_token(db, token)
    if share is None:
        raise HTTPException(status_code=404, detail="链接不存在或已失效")
    student = db.query(Student).filter_by(id=share.student_id).first()
    if student is None:
        raise HTTPException(status_code=404, detail="链接不存在或已失效")
    payload = timeline_payload(db, student, include_internal=False)
    payload["share"] = {"readonly": True}
    return payload


@router.get(PAGE_PATH_PREFIX + "{token}", include_in_schema=False)
def public_growth_timeline_page(token: str, db: Session = Depends(get_db)):
    """家长只读页面：不注入教师令牌、不写 local_token cookie、禁止索引与缓存。"""

    share = share_by_token(db, token)
    if share is None:
        raise HTTPException(status_code=404, detail="链接不存在或已失效")
    page = STATIC_DIR / "growth-timeline-view.html"
    if not page.is_file():
        raise HTTPException(status_code=404, detail="家长页面不存在")
    html_text = page.read_text(encoding="utf-8")
    html_text = html_text.replace(
        "<head>",
        "<head><script>window.__growthShareToken = " + _json.dumps(token) + ";</script>",
        1,
    )
    response = HTMLResponse(
        html_text,
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "X-Robots-Tag": "noindex, nofollow, noarchive",
            "X-Frame-Options": "SAMEORIGIN",
        },
    )
    return response


@router.get("/growth-timeline", include_in_schema=False)
def growth_timeline_page(request: Request):
    """教师端页面（需要本地令牌）：注入令牌供页面调用接口。"""

    _require_teacher(request)
    page = STATIC_DIR / "growth-timeline.html"
    if not page.is_file():
        raise HTTPException(status_code=404, detail="页面不存在")
    html_text = page.read_text(encoding="utf-8")
    from mathbank import teacher_portal

    teacher = teacher_portal.get_current_teacher()
    if teacher is not None:
        # 教师会话：注入教师模式，绝不下发管理员令牌
        html_text = html_text.replace(
            "<head>", "<head>" + teacher_portal.teacher_head_script(teacher), 1
        )
    else:
        from main import LOCAL_TOKEN

        html_text = html_text.replace(
            "<head>",
            "<head><script>window.__localToken = " + _json.dumps(LOCAL_TOKEN) + ";</script>",
            1,
        )
    script = STATIC_DIR / "js" / "growth-timeline.js"
    version = int(script.stat().st_mtime) if script.is_file() else 0
    html_text = html_text.replace(
        'src="/static/js/growth-timeline.js"',
        f'src="/static/js/growth-timeline.js?v={version}"',
    )
    response = HTMLResponse(html_text, headers={"Cache-Control": "no-store"})
    if teacher is None:
        from main import LOCAL_TOKEN

        response.set_cookie("local_token", LOCAL_TOKEN, httponly=False, samesite="lax")
    return response


__all__ = ["router", "PUBLIC_PATH_PREFIX", "PAGE_PATH_PREFIX", "share_by_token"]