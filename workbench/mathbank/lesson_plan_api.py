"""学生课时规划管理页面与接口（按周课表，时间由老师自由填）。

页面：``/lesson-plan``（周一到周五 × 本周实际时间段，数学 / 物理同表不同色）。
接口：``/api/lesson-plan*``。

每节课三个数字：预估目标 ``goal_percent``、实际完成 ``actual_percent``、
目标达成度 = 实际 ÷ 预估 × 100。

课表位置 = ``(week_no, weekday, start_time)``：weekday 1–5 = 周一…周五，
start_time / end_time 是老师自己填的起止时间（HH:MM）。课表的行由本周实际课次
推导，没有课的时间不显示；改时间就是改星期 / 起止时间 / 周次。
"""

from __future__ import annotations

import datetime as dt
import json as _json
import re
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from mathbank.database import _utcnow_naive, get_db
from mathbank.homework_api import _require_teacher
from mathbank.lesson_plan import (
    MAX_LESSON_MINUTES,
    MAX_PERCENT,
    MAX_TEXT_LENGTH,
    MAX_TOPIC_LENGTH,
    MAX_WEEKS,
    MIN_LESSON_MINUTES,
    MIN_PERCENT,
    SUBJECTS,
    SUBJECT_LABELS,
    STATUSES,
    STATUS_DONE,
    STATUS_PLANNED,
    WEEKDAY_LABELS,
    LessonPlan,
    LessonPlanItem,
    _clock_text,
    ensure_default_plan,
    item_order_key,
    lesson_date_for,
    lesson_minutes,
    new_share_token,
    normalize_periods,
    plan_by_share_token,
    plan_payload,
    plan_public_payload,
    reflow_lesson_dates,
    seed_plan_items,
)

from mathbank.paths import STATIC_DIR

router = APIRouter()

MAX_STUDENT_NAME = 100
MAX_TITLE = 200
MAX_PHASE = 100
MAX_NOTE = 2000
MAX_HOURS_PER_WEEK = 20


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------
def _text(payload: dict, key: str, limit: int) -> str:
    value = payload.get(key)
    if value is None:
        return ""
    if not isinstance(value, (str, int, float)):
        raise HTTPException(status_code=400, detail=f"字段 {key} 必须是文字")
    return str(value).strip()[:limit]


def _int(payload: dict, key: str, *, low: int, high: int, label: str) -> int:
    raw = payload.get(key)
    if isinstance(raw, bool) or raw is None:
        raise HTTPException(status_code=400, detail=f"{label}必须是 {low}–{high} 的整数")
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"{label}必须是 {low}–{high} 的整数") from exc
    if value < low or value > high:
        raise HTTPException(status_code=400, detail=f"{label}必须在 {low}–{high} 之间")
    return value


def _optional_percent(payload: dict, key: str, label: str) -> int | None:
    raw = payload.get(key)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    return _int(payload, key, low=0, high=MAX_PERCENT, label=label)


def _date_value(payload: dict, key: str = "start_date") -> dt.date | None:
    raw = payload.get(key)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    text = str(raw).strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise HTTPException(status_code=400, detail="日期格式必须是 YYYY-MM-DD")
    try:
        return dt.date.fromisoformat(text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="日期不是合法日期") from exc


def _time_value(payload: dict, key: str, label: str) -> str:
    raw = payload.get(key)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raise HTTPException(status_code=400, detail=f"{label}不能为空，格式 HH:MM")
    try:
        return _clock_text(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"{label}：{exc}") from exc


def _apply_plan_fields(plan: LessonPlan, payload: dict) -> bool:
    """写入表头字段，返回开始日期是否发生变化。"""

    date_changed = False
    if "student_name" in payload:
        plan.student_name = _text(payload, "student_name", MAX_STUDENT_NAME)
    if "title" in payload:
        plan.title = _text(payload, "title", MAX_TITLE) or plan.title
    if "phase" in payload:
        plan.phase = _text(payload, "phase", MAX_PHASE)
    if "note" in payload:
        plan.note = _text(payload, "note", MAX_NOTE)
    if "weeks" in payload:
        plan.weeks = _int(payload, "weeks", low=1, high=MAX_WEEKS, label="规划周数")
    if "hours_per_week" in payload:
        plan.hours_per_week = _int(
            payload, "hours_per_week", low=1, high=MAX_HOURS_PER_WEEK, label="每周课时"
        )
    if "periods" in payload:
        try:
            periods = normalize_periods(payload.get("periods"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        plan.periods_json = _json.dumps(periods, ensure_ascii=False)
    if "start_date" in payload:
        new_date = _date_value(payload, "start_date")
        if new_date != plan.start_date:
            plan.start_date = new_date
            date_changed = True
    return date_changed


def _item_payload(item: LessonPlanItem, payload: dict) -> None:
    """把请求字段写入课次；未出现的字段保持原值。"""

    if "topic" in payload:
        item.topic = _text(payload, "topic", MAX_TOPIC_LENGTH)
    if "goal_text" in payload:
        item.goal_text = _text(payload, "goal_text", MAX_TEXT_LENGTH)
    if "actual_note" in payload:
        item.actual_note = _text(payload, "actual_note", MAX_TEXT_LENGTH)
    if "goal_percent" in payload:
        item.goal_percent = _int(
            payload, "goal_percent", low=MIN_PERCENT, high=MAX_PERCENT, label="预估目标"
        )
    if "actual_percent" in payload:
        item.actual_percent = _optional_percent(payload, "actual_percent", "实际完成")
        if (
            item.actual_percent is not None
            and "status" not in payload
            and (item.status or STATUS_PLANNED) == STATUS_PLANNED
        ):
            item.status = STATUS_DONE
    if "status" in payload:
        status = _text(payload, "status", 16)
        if status not in STATUSES:
            raise HTTPException(status_code=400, detail="课次状态无效")
        item.status = status


def _cell_occupant(
    db: Session,
    plan: LessonPlan,
    week_no: int,
    weekday: int,
    start_time: str,
    exclude_id: int | None = None,
) -> LessonPlanItem | None:
    query = db.query(LessonPlanItem).filter_by(
        plan_id=plan.id, week_no=week_no, weekday=weekday, start_time=start_time
    )
    if exclude_id is not None:
        query = query.filter(LessonPlanItem.id != exclude_id)
    return query.first()


def _validate_span(start_time: str, end_time: str) -> int:
    minutes = lesson_minutes(start_time, end_time)
    if minutes < MIN_LESSON_MINUTES:
        raise HTTPException(
            status_code=400, detail=f"结束时间必须晚于开始时间，且至少 {MIN_LESSON_MINUTES} 分钟"
        )
    if minutes > MAX_LESSON_MINUTES:
        raise HTTPException(status_code=400, detail="一节课不能超过 24 小时")
    return minutes


def _apply_schedule(item: LessonPlanItem, plan: LessonPlan, payload: dict) -> None:
    """写入课表位置与起止时间（周次 / 星期 / 开始 / 结束），并重算日期与时长。"""

    if "week_no" in payload:
        item.week_no = _int(payload, "week_no", low=1, high=MAX_WEEKS, label="周次")
    if "weekday" in payload:
        item.weekday = _int(payload, "weekday", low=1, high=5, label="星期")
    if "subject" in payload:
        subject = _text(payload, "subject", 16)
        if subject not in SUBJECTS:
            raise HTTPException(status_code=400, detail="科目只能是数学或物理")
        item.subject = subject
    current_start, current_end = item.times()
    start_time = (
        _time_value(payload, "start_time", "开始时间") if "start_time" in payload else current_start
    )
    end_time = (
        _time_value(payload, "end_time", "结束时间") if "end_time" in payload else current_end
    )
    item.duration_minutes = _validate_span(start_time, end_time)
    item.start_time = start_time
    item.end_time = end_time
    item.lesson_date = lesson_date_for(plan.start_date, item.week_no, item.weekday)


# ---------------------------------------------------------------------------
# 接口
# ---------------------------------------------------------------------------
@router.get("/api/lesson-plan")
def get_lesson_plan(db: Session = Depends(get_db)):
    """读取规划表；第一次访问会按默认方案初始化课表。"""

    plan = ensure_default_plan(db)
    return plan_payload(db, plan)


@router.patch("/api/lesson-plan")
def update_lesson_plan(payload: dict, request: Request, db: Session = Depends(get_db)):
    """修改表头（学生、开始日期、周数、默认时间）；改开始日期时自动重排课次日期。"""

    _require_teacher(request)
    plan = ensure_default_plan(db)
    payload = payload if isinstance(payload, dict) else {}
    date_changed = _apply_plan_fields(plan, payload)
    if date_changed and payload.get("reflow", True):
        reflow_lesson_dates(db, plan)
    plan.version = int(plan.version or 0) + 1
    db.commit()
    db.refresh(plan)
    return plan_payload(db, plan)


@router.post("/api/lesson-plan/reflow")
def reflow_plan(request: Request, db: Session = Depends(get_db)):
    """按当前开始日期重排所有课次日期。"""

    _require_teacher(request)
    plan = ensure_default_plan(db)
    changed = reflow_lesson_dates(db, plan)
    plan.version = int(plan.version or 0) + 1
    db.commit()
    db.refresh(plan)
    return {"status": "success", "changed": changed, **plan_payload(db, plan)}


@router.post("/api/lesson-plan/items")
def create_lesson_item(payload: dict, request: Request, db: Session = Depends(get_db)):
    """在某一天、某个开始时间新增一节课；同一天同一开始时间已有课次返回 409。"""

    _require_teacher(request)
    payload = payload if isinstance(payload, dict) else {}
    plan = ensure_default_plan(db)
    subject = _text(payload, "subject", 16) or ""
    if subject not in SUBJECTS:
        raise HTTPException(status_code=400, detail="科目只能是数学或物理")
    week_no = _int(payload, "week_no", low=1, high=MAX_WEEKS, label="周次")
    weekday = _int(payload, "weekday", low=1, high=5, label="星期")
    default_start, default_end = plan.default_times()
    start_time = (
        _time_value(payload, "start_time", "开始时间") if "start_time" in payload else default_start
    )
    end_time = (
        _time_value(payload, "end_time", "结束时间") if "end_time" in payload else default_end
    )
    minutes = _validate_span(start_time, end_time)
    if _cell_occupant(db, plan, week_no, weekday, start_time) is not None:
        raise HTTPException(
            status_code=409,
            detail=f"{WEEKDAY_LABELS.get(weekday, '')} {start_time} 已经有课了，可以点那节课直接改时间",
        )
    item = LessonPlanItem(
        plan_id=plan.id,
        subject=subject,
        week_no=week_no,
        weekday=weekday,
        start_time=start_time,
        end_time=end_time,
        lesson_date=lesson_date_for(plan.start_date, week_no, weekday),
        duration_minutes=minutes,
        topic="",
        goal_text="",
        goal_percent=100,
        actual_percent=None,
        actual_note="",
        status=STATUS_PLANNED,
    )
    _item_payload(item, payload)
    db.add(item)
    plan.version = int(plan.version or 0) + 1
    try:
        db.commit()
    except IntegrityError as exc:  # 并发下唯一约束兜底
        db.rollback()
        raise HTTPException(status_code=409, detail="这个时间已经有课了，未做任何改动") from exc
    db.refresh(item)
    return {"status": "success", "item": item.to_dict(), **plan_payload(db, plan)}


@router.patch("/api/lesson-plan/items/{item_id}")
def update_lesson_item(
    item_id: int, payload: dict, request: Request, db: Session = Depends(get_db)
):
    """修改一节课：内容、目标、实际完成、状态，以及星期 / 起止时间 / 周次。"""

    _require_teacher(request)
    item = db.get(LessonPlanItem, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="课次不存在")
    plan = db.get(LessonPlan, item.plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="课次所属规划不存在")
    payload = payload if isinstance(payload, dict) else {}
    current_start, _ = item.times()
    target_week = _int(
        {"week_no": payload.get("week_no", item.week_no)},
        "week_no",
        low=1,
        high=MAX_WEEKS,
        label="周次",
    )
    target_weekday = _int(
        {"weekday": payload.get("weekday", item.weekday)},
        "weekday",
        low=1,
        high=5,
        label="星期",
    )
    target_start = (
        _time_value(payload, "start_time", "开始时间") if "start_time" in payload else current_start
    )
    moved = (target_week, target_weekday, target_start) != (
        int(item.week_no or 1),
        int(item.weekday or 1),
        current_start,
    )
    if moved:
        occupant = _cell_occupant(
            db, plan, target_week, target_weekday, target_start, exclude_id=int(item.id)
        )
        if occupant is not None:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"{WEEKDAY_LABELS.get(target_weekday, '')} {target_start} 已经有课了，"
                    "先把它挪到别的时间"
                ),
            )
    _apply_schedule(item, plan, payload)
    _item_payload(item, payload)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="这个时间已经有课了，请换一个时间"
        ) from exc
    db.refresh(item)
    return {"status": "success", "item": item.to_dict(), **plan_payload(db, plan)}


@router.delete("/api/lesson-plan/items/{item_id}")
def delete_lesson_item(item_id: int, request: Request, db: Session = Depends(get_db)):
    """删除一节课（只删这一节，不挪动其它课次；本周没有别的时间就整行消失）。"""

    _require_teacher(request)
    item = db.get(LessonPlanItem, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="课次不存在")
    plan = db.get(LessonPlan, item.plan_id)
    db.delete(item)
    if plan is not None:
        plan.version = int(plan.version or 0) + 1
    db.commit()
    db.expire_all()
    return {"status": "success", **plan_payload(db, plan)}


@router.post("/api/lesson-plan/reset")
def reset_lesson_plan(payload: dict, request: Request, db: Session = Depends(get_db)):
    """清空当前课次并按默认方案重新生成（文字确认，避免误触清掉实际进度）。"""

    _require_teacher(request)
    payload = payload if isinstance(payload, dict) else {}
    if str(payload.get("confirm") or "") != "reset":
        raise HTTPException(status_code=400, detail="请传入 confirm=reset 再执行恢复默认排期")
    plan = ensure_default_plan(db)
    db.query(LessonPlanItem).filter(LessonPlanItem.plan_id == plan.id).delete()
    db.flush()
    seed_plan_items(db, plan)
    reflow_lesson_dates(db, plan)
    plan.version = int(plan.version or 0) + 1
    db.commit()
    db.expire_all()
    return {"status": "success", **plan_payload(db, plan)}


@router.post("/api/lesson-plan/items/{item_id}/postpone")
def postpone_lesson_item(item_id: int, request: Request, db: Session = Depends(get_db)):
    """顺延：把这节课移到下一节同类课的位置，后面的同类课依次后移一格。

    典型场景：某天的课没上。点「顺延」后，这一节的内容挪到下一节同类课的时间
    （例如周一第 1 节数学），原来那节被挤到第 2 节，第 2 节被挤到再下一节，依此类推；
    最后一节没有下一节可挤，就往后挪一周。课次内容、预估目标、实际完成、状态跟着
    课次走；起止时间取目标位置的时间。若链上已有已完成的课，或目标时间被别的科目
    占着，整笔拒绝、不做任何改动。
    """

    _require_teacher(request)
    item = db.get(LessonPlanItem, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="课次不存在")
    plan = db.get(LessonPlan, item.plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="课次所属规划不存在")
    subject_items = sorted(
        (row for row in plan.items if row.subject == item.subject), key=item_order_key
    )
    index = next((pos for pos, row in enumerate(subject_items) if row.id == item.id), None)
    if index is None:
        raise HTTPException(status_code=404, detail="课次不在当前规划里")
    chain = subject_items[index:]
    done = [
        row for row in chain
        if row.actual_percent is not None or (row.status or "") == STATUS_DONE
    ]
    if done:
        raise HTTPException(
            status_code=409,
            detail=(
                f"后面已经有已完成的课次（{WEEKDAY_LABELS.get(int(done[0].weekday or 1), '')}"
                f" {done[0].times()[0]}），不能整体顺延；请先取消这些课次的完成记录"
            ),
        )
    old_positions = [(int(row.week_no or 1), int(row.weekday or 1), *row.times()) for row in chain]
    new_positions: list[tuple[int, int, str, str]] = []
    for offset, row in enumerate(chain):
        if offset + 1 < len(chain):
            new_positions.append(old_positions[offset + 1])
            continue
        start, end = row.times()
        next_week = int(row.week_no or 1) + 1
        if next_week > MAX_WEEKS:
            raise HTTPException(
                status_code=409,
                detail=f"这是最后一节，再往后就超过 {MAX_WEEKS} 周的规划上限了",
            )
        new_positions.append((next_week, int(row.weekday or 1), start, end))
    moving_ids = {int(row.id) for row in chain}
    for week_no, weekday, start_time, end_time in new_positions:
        occupant = (
            db.query(LessonPlanItem)
            .filter_by(
                plan_id=plan.id, week_no=week_no, weekday=weekday, start_time=start_time
            )
            .first()
        )
        if occupant is not None and int(occupant.id) not in moving_ids:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"第 {week_no} 周 {WEEKDAY_LABELS.get(weekday, '')} {start_time} 已经被"
                    f"「{occupant.topic or '其它课次'}」占用，整笔没有改动"
                ),
            )
    moved = []
    # 从最后一节往前挪：目标位置先空出来，再挪前一节，避免唯一约束中途撞格。
    for offset in range(len(chain) - 1, -1, -1):
        row = chain[offset]
        week_no, weekday, start_time, end_time = new_positions[offset]
        from_week, from_weekday, from_start, from_end = old_positions[offset]
        row.week_no = week_no
        row.weekday = weekday
        row.start_time = start_time
        row.end_time = end_time
        row.duration_minutes = max(MIN_LESSON_MINUTES, lesson_minutes(start_time, end_time))
        row.lesson_date = lesson_date_for(plan.start_date, week_no, weekday)
        db.flush()
        moved.append(
            {
                "id": int(row.id),
                "topic": row.topic or "",
                "subject": row.subject,
                "subject_label": row.to_dict()["subject_label"],
                "from_week": from_week,
                "from_weekday": from_weekday,
                "from_time": f"{from_start}–{from_end}",
                "from_label": (
                    f"第{from_week}周 {WEEKDAY_LABELS.get(from_weekday, '')} "
                    f"{from_start}–{from_end}"
                ),
                "to_week": week_no,
                "to_weekday": weekday,
                "to_time": f"{start_time}–{end_time}",
                "to_label": (
                    f"第{week_no}周 {WEEKDAY_LABELS.get(weekday, '')} "
                    f"{start_time}–{end_time}"
                ),
            }
        )
    plan.version = int(plan.version or 0) + 1
    db.commit()
    db.expire_all()
    item = db.get(LessonPlanItem, item_id)
    return {
        "status": "success",
        "shifted": len(chain),
        "focus_week": int(item.week_no or 1) if item is not None else new_positions[0][0],
        "item": item.to_dict() if item is not None else None,
        "moved": moved,
        **plan_payload(db, plan),
    }


# 只换「上什么」：内容、目标、目标值；状态 / 实际完成 / 批注留在原来的日期上。
SHIFT_FIELDS = ("topic", "goal_text", "goal_percent")


def _lesson_has_record(item: LessonPlanItem) -> bool:
    """这节课是否已经有上课记录（填过实际完成，或标成已完成）。"""

    return item.actual_percent is not None or (item.status or "") == STATUS_DONE


@router.post("/api/lesson-plan/items/{item_id}/shift")
def shift_lesson_item(item_id: int, payload: dict, request: Request, db: Session = Depends(get_db)):
    """与上一节 / 下一节同类课互换「上什么」，用来动态调整教学顺序。

    只交换内容、目标、目标值；上课时间、日期、科目、状态与实际完成都留在原来的日期上，
    所以不会破坏周课表，也不会撞 (week_no, weekday, start_time) 唯一约束。
    任何一节已有上课记录（已完成 / 填过实际完成）时整笔拒绝，避免改到历史。
    """

    _require_teacher(request)
    item = db.get(LessonPlanItem, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="课次不存在")
    plan = db.get(LessonPlan, item.plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="课次所属规划不存在")
    payload = payload if isinstance(payload, dict) else {}
    direction = str(payload.get("direction") or "").strip()
    if direction not in ("up", "down"):
        raise HTTPException(status_code=400, detail="direction 只能是 up 或 down")

    subject_items = sorted(
        (row for row in plan.items if row.subject == item.subject), key=item_order_key
    )
    index = next((pos for pos, row in enumerate(subject_items) if row.id == item.id), None)
    if index is None:
        raise HTTPException(status_code=404, detail="课次不在当前规划里")
    subject_label = SUBJECT_LABELS.get(item.subject or "", "同类")
    target_index = index - 1 if direction == "up" else index + 1
    if target_index < 0:
        raise HTTPException(
            status_code=409, detail=f"这已经是第一节{subject_label}课了，没有上一节可以互换"
        )
    if target_index >= len(subject_items):
        raise HTTPException(
            status_code=409, detail=f"这已经是最后一节{subject_label}课了，没有下一节可以互换"
        )
    other = subject_items[target_index]
    if _lesson_has_record(item) or _lesson_has_record(other):
        raise HTTPException(
            status_code=409,
            detail=(
                "这两节里已经有上过课的记录（已完成或填过实际完成），不能直接换顺序；"
                "如果只是内容写错了，点那节课的内容直接改。"
            ),
        )

    clicked = {field: getattr(item, field) for field in SHIFT_FIELDS}
    neighbor = {field: getattr(other, field) for field in SHIFT_FIELDS}
    other_id = int(other.id)
    for field in SHIFT_FIELDS:
        setattr(item, field, neighbor[field])
        setattr(other, field, clicked[field])
    plan.version = int(plan.version or 0) + 1
    db.commit()
    db.expire_all()

    position = "上一节" if direction == "up" else "下一节"
    return {
        "status": "success",
        "direction": direction,
        "item_id": int(item_id),
        "other_id": other_id,
        "message": (
            f"已把「{clicked['topic'] or '未命名课次'}」和{position}"
            f"「{neighbor['topic'] or '未命名课次'}」的内容互换"
        ),
        **plan_payload(db, plan),
    }


@router.get("/lesson-plan", include_in_schema=False)
def lesson_plan_page(request: Request):
    page = STATIC_DIR / "lesson-plan.html"
    if not page.is_file():
        raise HTTPException(status_code=404, detail="课时规划页面不存在")
    from main import LOCAL_TOKEN

    supplied = str(request.headers.get("X-Local-Token") or request.cookies.get("local_token") or "")
    if not supplied or not secrets.compare_digest(supplied, LOCAL_TOKEN):
        raise HTTPException(status_code=403, detail="Forbidden: 请从题库首页进入学生课时规划管理")
    html_text = page.read_text(encoding="utf-8")
    html_text = html_text.replace(
        "<head>",
        "<head><script>window.__localToken = " + _json.dumps(LOCAL_TOKEN) + ";</script>",
        1,
    )
    script = STATIC_DIR / "js" / "lesson-plan.js"
    version = int(script.stat().st_mtime) if script.is_file() else 0
    html_text = html_text.replace(
        'src="/static/js/lesson-plan.js"', f'src="/static/js/lesson-plan.js?v={version}"'
    )
    response = HTMLResponse(html_text, headers={"Cache-Control": "no-store"})
    response.set_cookie("local_token", LOCAL_TOKEN, httponly=False, samesite="lax")
    return response


# ---------------------------------------------------------------------------
# 家长专属只读二维码
# ---------------------------------------------------------------------------
PUBLIC_PATH_PREFIX = "/api/public/lesson-plan/"
PAGE_PATH_PREFIX = "/p/"


def _share_url(request: Request, token: str) -> str:
    """家长扫码要打开的完整地址（优先 MATHBANK_PUBLIC_BASE_URL）。"""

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


@router.post("/api/lesson-plan/share")
def create_plan_share(request: Request, db: Session = Depends(get_db)):
    """生成（或重新生成）家长专属二维码。重新生成会让旧链接立刻失效。"""

    _require_teacher(request)
    plan = ensure_default_plan(db)
    plan.share_token = new_share_token()
    plan.share_enabled = 1
    plan.share_created_at = _utcnow_naive()
    plan.share_expires_at = None
    plan.version = int(plan.version or 0) + 1
    db.commit()
    db.refresh(plan)
    return {
        "status": "success",
        "share": plan.to_share_dict(),
        "url": _share_url(request, plan.share_token),
        "qr_url": f"/api/lesson-plan/share/qrcode?t={plan.share_token}",
    }


@router.get("/api/lesson-plan/share")
def get_plan_share(request: Request, db: Session = Depends(get_db)):
    """读取当前分享状态与链接（不改变令牌）。"""

    _require_teacher(request)
    plan = ensure_default_plan(db)
    token = plan.share_token if plan.share_active else ""
    return {
        "status": "success",
        "share": plan.to_share_dict(),
        "url": _share_url(request, token) if token else "",
        "qr_url": f"/api/lesson-plan/share/qrcode?t={token}" if token else "",
    }


@router.delete("/api/lesson-plan/share")
def revoke_plan_share(request: Request, db: Session = Depends(get_db)):
    """停用家长链接：立刻失效，二维码扫进来 404。"""

    _require_teacher(request)
    plan = ensure_default_plan(db)
    plan.share_enabled = 0
    plan.version = int(plan.version or 0) + 1
    db.commit()
    db.refresh(plan)
    return {"status": "success", "share": plan.to_share_dict(), "url": "", "qr_url": ""}


@router.get("/api/lesson-plan/share/qrcode")
def plan_share_qrcode(t: str, request: Request, db: Session = Depends(get_db)):
    """把二维码直接渲染成 PNG（本地生成，不依赖任何外部二维码服务）。"""

    _require_teacher(request)
    plan = ensure_default_plan(db)
    if not plan.share_active or (plan.share_token or "") != (t or "").strip():
        raise HTTPException(status_code=404, detail="分享链接不存在或已失效")
    url = _share_url(request, plan.share_token)
    try:
        import io

        import qrcode  # 本地依赖，缺失时给可读错误而不是 500 堆栈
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


@router.get("/api/public/lesson-plan/{token}", include_in_schema=False)
def public_lesson_plan(token: str, db: Session = Depends(get_db)):
    """家长只读数据：一条令牌只能读到它自己那一张规划。"""

    plan = plan_by_share_token(db, token)
    if plan is None:
        raise HTTPException(status_code=404, detail="链接不存在或已失效")
    payload = plan_public_payload(db, plan)
    return payload


@router.get("/p/{token}", include_in_schema=False)
def public_lesson_plan_page(token: str, db: Session = Depends(get_db)):
    """家长只读页面：不注入教师令牌、不写 local_token cookie、禁止索引与缓存。"""

    plan = plan_by_share_token(db, token)
    if plan is None:
        raise HTTPException(status_code=404, detail="链接不存在或已失效")
    page = STATIC_DIR / "lesson-plan-view.html"
    if not page.is_file():
        raise HTTPException(status_code=404, detail="家长页面不存在")
    html_text = page.read_text(encoding="utf-8")
    html_text = html_text.replace(
        "<head>",
        "<head><script>window.__shareToken = " + _json.dumps(token) + ";</script>",
        1,
    )
    script = STATIC_DIR / "js" / "lesson-plan-view.js"
    version = int(script.stat().st_mtime) if script.is_file() else 0
    html_text = html_text.replace(
        'src="/static/js/lesson-plan-view.js"',
        f'src="/static/js/lesson-plan-view.js?v={version}"',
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