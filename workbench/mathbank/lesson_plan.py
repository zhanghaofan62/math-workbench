"""本地课时规划：由用户填入内容。"""

from __future__ import annotations

import datetime as dt
import json

from sqlalchemy import (
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from mathbank.database import Base, _utcnow_naive

SUBJECT_MATH = "math"
SUBJECT_PHYSICS = "physics"
SUBJECTS = (SUBJECT_MATH, SUBJECT_PHYSICS)
SUBJECT_LABELS = {SUBJECT_MATH: "数学", SUBJECT_PHYSICS: "物理"}
# 课表里两科的颜色：数学紫、物理蓝。前端只用后端下发的颜色，不再自己写一份。
SUBJECT_THEME = {
    SUBJECT_MATH: {"color": "#6d28d9", "soft": "#f3ecff", "border": "#c4b5fd"},
    SUBJECT_PHYSICS: {"color": "#1d6fb8", "soft": "#eef7ff", "border": "#93c5fd"},
}

STATUS_PLANNED = "planned"
STATUS_DONE = "done"
STATUS_SKIPPED = "skipped"
STATUSES = (STATUS_PLANNED, STATUS_DONE, STATUS_SKIPPED)
STATUS_LABELS = {
    STATUS_PLANNED: "未上课",
    STATUS_DONE: "已完成",
    STATUS_SKIPPED: "顺延 / 取消",
}

# 课表的列：周一到周五。
WEEKDAYS = (1, 2, 3, 4, 5)
WEEKDAY_LABELS = {1: "周一", 2: "周二", 3: "周三", 4: "周四", 5: "周五"}

# 「默认时间段」只在两处用：新建课次的初始起止时间、seed 的初始排期。
# 课表行完全由本周实际课次的时间决定，老师改时间不会被这几个默认值限制。
MAX_PERIOD = 6
DEFAULT_PERIODS = (
    {"period": 1, "start": "15:30", "end": "16:30"},
    {"period": 2, "start": "16:30", "end": "17:30"},
    {"period": 3, "start": "18:30", "end": "19:30"},
    {"period": 4, "start": "19:30", "end": "20:30"},
)
DEFAULT_PERIOD_MINUTES = 60
DEFAULT_LESSON_START = "15:30"
DEFAULT_LESSON_END = "16:30"
MIN_LESSON_MINUTES = 5
MAX_LESSON_MINUTES = 1439
# 每科 seed 的默认格子（weekday, 默认时间段序号），顺序即 seed 的上课顺序。
SUBJECT_TIMETABLE = {
    SUBJECT_MATH: ((1, 1), (1, 2), (2, 1), (4, 1)),
    SUBJECT_PHYSICS: ((1, 3), (1, 4)),
}

HEAT_LEVELS = ("none", "low", "warn", "mid", "good", "full")
HEAT_LABELS = {
    "none": "未评估",
    "low": "达成 < 50%",
    "warn": "达成 50–69%",
    "mid": "达成 70–89%",
    "good": "达成 90–99%",
    "full": "达成 ≥ 100%",
}

MAX_TOPIC_LENGTH = 200
MAX_TEXT_LENGTH = 600
MAX_WEEKS = 40
MIN_DURATION = 10
MAX_DURATION = 240
MIN_PERCENT = 1
MAX_PERCENT = 150

DEFAULT_TITLE = "课时规划"
DEFAULT_PHASE = ""
DEFAULT_WEEKS = 10
DEFAULT_HOURS_PER_WEEK = 6
DEFAULT_NOTE = ""


def hours_text(minutes: int | float) -> str:
    """120 → 「2 小时」，90 → 「1.5 小时」，210 → 「3.5 小时」。"""

    hours = round(float(minutes or 0) / 60, 1)
    text = f"{hours:g}"
    return f"{text} 小时"


def _clock_text(raw) -> str:
    """校验 HH:MM 并统一成两位；非法时抛 ValueError。"""

    text = str(raw or "").strip()
    parts = text.split(":")
    if len(parts) != 2:
        raise ValueError("时间必须是 HH:MM 格式")
    try:
        hour = int(parts[0])
        minute = int(parts[1])
    except (TypeError, ValueError) as exc:
        raise ValueError("时间必须是 HH:MM 格式") from exc
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError("时间必须是 00:00–23:59 之间的 HH:MM")
    return f"{hour:02d}:{minute:02d}"


def _clock_minutes(text: str) -> int:
    hour, minute = text.split(":")
    return int(hour) * 60 + int(minute)


def _safe_clock(raw, fallback: str) -> str:
    try:
        return _clock_text(raw)
    except (TypeError, ValueError):
        return fallback


def lesson_minutes(start: str, end: str) -> int:
    return _clock_minutes(end) - _clock_minutes(start)


def time_text(start: str, end: str) -> str:
    return f"{start}–{end}"


def end_time_for(start: str, minutes: int | float) -> str:
    """从开始时间加一段时长，最多到 23:59（不改跨天）。"""

    total = _clock_minutes(start) + max(MIN_LESSON_MINUTES, int(minutes or DEFAULT_PERIOD_MINUTES))
    total = min(total, 23 * 60 + 59)
    return f"{total // 60:02d}:{total % 60:02d}"


def default_periods() -> list[dict]:
    return [dict(entry) for entry in DEFAULT_PERIODS]


def normalize_periods(raw) -> list[dict]:
    """校验并规范化默认时间段：1–``MAX_PERIOD`` 段、按顺序连续、起止合法。"""

    if not isinstance(raw, list) or not raw:
        raise ValueError("默认时间段至少要有一段")
    if len(raw) > MAX_PERIOD:
        raise ValueError(f"最多 {MAX_PERIOD} 个默认时间段")
    cleaned: list[dict] = []
    for index, entry in enumerate(raw, start=1):
        if not isinstance(entry, dict):
            raise ValueError("时间段格式不正确")
        start = _clock_text(entry.get("start"))
        end = _clock_text(entry.get("end"))
        if _clock_minutes(end) <= _clock_minutes(start):
            raise ValueError(f"第 {index} 段的结束时间必须晚于开始时间")
        cleaned.append({"period": index, "start": start, "end": end})
    return cleaned


def periods_from_json(text: str | None) -> list[dict]:
    """读规划表里存的默认时间段；缺失或损坏时退回默认 4 段，不让页面挂掉。"""

    try:
        raw = json.loads(text or "[]")
    except (TypeError, ValueError):
        raw = None
    if isinstance(raw, list) and raw:
        try:
            return normalize_periods(raw)
        except ValueError:
            return default_periods()
    return default_periods()


def periods_view(periods: list[dict]) -> list[dict]:
    rows = []
    for entry in periods:
        minutes = _clock_minutes(entry["end"]) - _clock_minutes(entry["start"])
        rows.append(
            {
                "period": int(entry["period"]),
                "label": f"第{int(entry['period'])}段",
                "start": entry["start"],
                "end": entry["end"],
                "time_text": time_text(entry["start"], entry["end"]),
                "minutes": minutes,
                "hours_text": hours_text(minutes),
            }
        )
    return rows


def period_entry(periods: list[dict], period: int) -> dict | None:
    for entry in periods:
        if int(entry["period"]) == int(period):
            return entry
    return None


def period_minutes(periods: list[dict], period: int) -> int:
    entry = period_entry(periods, period)
    if entry is None:
        return DEFAULT_PERIOD_MINUTES
    return _clock_minutes(entry["end"]) - _clock_minutes(entry["start"])


class LessonPlan(Base):
    """一个学生的阶段课时规划表头。"""

    __tablename__ = "lesson_plans"

    id = Column(Integer, primary_key=True, index=True)
    student_name = Column(String(100), default="", nullable=False)
    title = Column(String(200), default=DEFAULT_TITLE, nullable=False)
    phase = Column(String(100), default=DEFAULT_PHASE, nullable=False)
    start_date = Column(Date, nullable=True)
    weeks = Column(Integer, default=DEFAULT_WEEKS, nullable=False)
    hours_per_week = Column(Integer, default=DEFAULT_HOURS_PER_WEEK, nullable=False)
    note = Column(Text, default="", nullable=False)
    # 默认时间段（只影响新建课次的初始起止时间，不决定课表有哪几行）。
    periods_json = Column(Text, default="", nullable=False)
    version = Column(Integer, default=1, nullable=False)
    # 家长专属只读二维码：一条分享令牌只打通这一张规划的 /p/{token} 页面。
    # 令牌为空或 share_enabled=0 时，家长链接一律 404，与教师令牌完全隔离。
    share_token = Column(String(64), default="", nullable=False)
    share_enabled = Column(Integer, default=0, nullable=False)
    share_created_at = Column(DateTime, nullable=True)
    share_expires_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)

    items = relationship(
        "LessonPlanItem",
        back_populates="plan",
        cascade="all, delete-orphan",
        order_by="LessonPlanItem.week_no, LessonPlanItem.weekday, LessonPlanItem.start_time, LessonPlanItem.id",
    )

    @property
    def periods(self) -> list[dict]:
        return periods_from_json(self.periods_json)

    def default_times(self) -> tuple[str, str]:
        entries = self.periods
        entry = entries[0] if entries else DEFAULT_PERIODS[0]
        return str(entry["start"]), str(entry["end"])

    def to_dict(self) -> dict:
        start, end = self.default_times()
        return {
            "id": self.id,
            "student_name": self.student_name or "",
            "title": self.title or DEFAULT_TITLE,
            "phase": self.phase or DEFAULT_PHASE,
            "start_date": self.start_date.isoformat() if self.start_date else None,
            "weeks": int(self.weeks or DEFAULT_WEEKS),
            "hours_per_week": int(self.hours_per_week or DEFAULT_HOURS_PER_WEEK),
            "note": self.note or "",
            "default_times": {
                "start": start,
                "end": end,
                "time_text": time_text(start, end),
                "minutes": lesson_minutes(start, end),
            },
            "version": int(self.version or 0),
            "updated_at": self.updated_at.isoformat() + "Z" if self.updated_at else None,
        }

    # ---- 家长分享（教师口径；家长载荷见 plan_public_payload）---------------------------
    @property
    def share_active(self) -> bool:
        """令牌可用：已生成、已启用、未过期。"""

        if not (self.share_token or "").strip():
            return False
        if not int(self.share_enabled or 0):
            return False
        expires = self.share_expires_at
        if expires is not None and expires < _utcnow_naive():
            return False
        return True

    def to_share_dict(self) -> dict:
        """只给教师看的分享状态，不含令牌本身以外的任何学生数据。"""

        return {
            "enabled": bool(int(self.share_enabled or 0)),
            "active": self.share_active,
            "token": (self.share_token or "") if self.share_active else "",
            "created_at": self.share_created_at.isoformat() + "Z" if self.share_created_at else None,
            "expires_at": self.share_expires_at.isoformat() + "Z" if self.share_expires_at else None,
        }


class LessonPlanItem(Base):
    """一节课：起止时间 + 内容 + 预估目标 + 实际完成 + 目标达成度。"""

    __tablename__ = "lesson_plan_items"
    __table_args__ = (
        UniqueConstraint("plan_id", "week_no", "weekday", "start_time", name="uq_lesson_plan_cell"),
    )

    id = Column(Integer, primary_key=True, index=True)
    plan_id = Column(
        Integer,
        ForeignKey("lesson_plans.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    subject = Column(String(16), default=SUBJECT_MATH, nullable=False, index=True)
    week_no = Column(Integer, default=1, nullable=False)
    weekday = Column(Integer, default=1, nullable=False)
    # 老师自己填的起止时间（HH:MM）。课表的行 = 本周实际出现的时间范围。
    start_time = Column(String(5), default=DEFAULT_LESSON_START, nullable=False)
    end_time = Column(String(5), default=DEFAULT_LESSON_END, nullable=False)
    lesson_date = Column(Date, nullable=True)
    duration_minutes = Column(Integer, default=60, nullable=False)
    topic = Column(Text, default="", nullable=False)
    goal_text = Column(Text, default="", nullable=False)
    goal_percent = Column(Integer, default=100, nullable=False)
    actual_percent = Column(Integer, nullable=True)
    actual_note = Column(Text, default="", nullable=False)
    status = Column(String(16), default=STATUS_PLANNED, nullable=False)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)

    plan = relationship("LessonPlan", back_populates="items")

    @property
    def completion_percent(self) -> int | None:
        goal = int(self.goal_percent or 0)
        if self.actual_percent is None or goal <= 0:
            return None
        return int(round(int(self.actual_percent) / goal * 100))

    @property
    def heat_level(self) -> str:
        value = self.completion_percent
        if value is None:
            return "none"
        if value < 50:
            return "low"
        if value < 70:
            return "warn"
        if value < 90:
            return "mid"
        if value < 100:
            return "good"
        return "full"

    def times(self) -> tuple[str, str]:
        start = _safe_clock(self.start_time, DEFAULT_LESSON_START)
        end = _safe_clock(self.end_time, DEFAULT_LESSON_END)
        if _clock_minutes(end) <= _clock_minutes(start):
            end = end_time_for(start, DEFAULT_PERIOD_MINUTES)
        return start, end

    def to_dict(self) -> dict:
        weekday = int(self.weekday or 1)
        start, end = self.times()
        duration = lesson_minutes(start, end)
        return {
            "id": self.id,
            "plan_id": self.plan_id,
            "subject": self.subject or SUBJECT_MATH,
            "subject_label": SUBJECT_LABELS.get(self.subject or "", ""),
            "week_no": int(self.week_no or 1),
            "weekday": weekday,
            "weekday_label": WEEKDAY_LABELS.get(weekday, ""),
            "start_time": start,
            "end_time": end,
            "time_text": time_text(start, end),
            "lesson_date": self.lesson_date.isoformat() if self.lesson_date else None,
            "date_text": self.lesson_date.strftime("%m/%d") if self.lesson_date else "",
            "duration_minutes": duration,
            "duration_text": hours_text(duration),
            "topic": self.topic or "",
            "goal_text": self.goal_text or "",
            "goal_percent": int(self.goal_percent or 0),
            "actual_percent": None if self.actual_percent is None else int(self.actual_percent),
            "actual_note": self.actual_note or "",
            "status": self.status or STATUS_PLANNED,
            "status_label": STATUS_LABELS.get(self.status or "", ""),
            "completion_percent": self.completion_percent,
            "heat_level": self.heat_level,
            "updated_at": self.updated_at.isoformat() + "Z" if self.updated_at else None,
        }


# ---------------------------------------------------------------------------
# 默认排期：只写「顺序」，不写周次/星期/时间。
# (topic, goal_text, goal_percent)；第 i 节落在 seed_positions 推导出的格子里。
# 2026-11-07：数学 36 节 × 4 节/周 = 9 周，物理 35 节 × 2 节/周 = 18 周。
# ---------------------------------------------------------------------------
_SEED_MATH = []
_SEED_PHYSICS = []
SEED_LESSONS: dict[str, list[tuple[str, str, int]]] = {
    SUBJECT_MATH: _SEED_MATH,
    SUBJECT_PHYSICS: _SEED_PHYSICS,
}


# ---------------------------------------------------------------------------
# 日期与排期
# ---------------------------------------------------------------------------
def next_monday(today: dt.date | None = None) -> dt.date:
    """返回下一个周一（今天是周一时返回今天）。"""

    today = today or dt.date.today()
    ahead = (7 - today.weekday()) % 7
    return today + dt.timedelta(days=ahead)


def lesson_date_for(start_date: dt.date | None, week_no: int, weekday: int) -> dt.date | None:
    if start_date is None:
        return None
    week = max(1, int(week_no or 1))
    offset = max(0, min(4, int(weekday or 1) - 1))
    return start_date + dt.timedelta(days=(week - 1) * 7 + offset)


def week_span(start_date: dt.date | None, week_no: int) -> dict:
    if start_date is None:
        return {"week_no": int(week_no), "start": None, "end": None, "range_text": ""}
    start = start_date + dt.timedelta(days=(int(week_no) - 1) * 7)
    end = start + dt.timedelta(days=6)
    return {
        "week_no": int(week_no),
        "start": start.isoformat(),
        "end": end.isoformat(),
        "range_text": f"{start.strftime('%m/%d')}–{end.strftime('%m/%d')}",
    }


def current_week_no(plan: LessonPlan, today: dt.date | None = None) -> int:
    """当前第几周（按开始日期算；未开始算第 1 周，超过规划按最后一节所在周）。"""

    if plan.start_date is None:
        return 1
    today = today or dt.date.today()
    delta = (today - plan.start_date).days
    if delta < 0:
        return 1
    week = delta // 7 + 1
    max_week = max([int(plan.weeks or DEFAULT_WEEKS)] + [int(i.week_no or 1) for i in plan.items])
    return max(1, min(week, max_week))


# ---------------------------------------------------------------------------
# 规划表构造与查询
# ---------------------------------------------------------------------------
def ensure_default_plan(db) -> LessonPlan:
    """取当前规划表；第一次访问时建空规划。"""

    plan = db.query(LessonPlan).order_by(LessonPlan.id.asc()).first()
    if plan is not None:
        return plan
    plan = LessonPlan(
        student_name="",
        title=DEFAULT_TITLE,
        phase=DEFAULT_PHASE,
        start_date=next_monday(),
        weeks=DEFAULT_WEEKS,
        hours_per_week=DEFAULT_HOURS_PER_WEEK,
        note=DEFAULT_NOTE,
        periods_json=json.dumps(default_periods(), ensure_ascii=False),
        version=1,
    )
    db.add(plan)
    db.flush()
    seed_plan_items(db, plan)
    db.commit()
    db.refresh(plan)
    return plan


def seed_positions(subject: str, index: int) -> tuple[int, int, int]:
    """第 ``index`` 节（0 起）落在第几周、星期几、第几个默认时间段。"""

    grid = SUBJECT_TIMETABLE[subject]
    week_no = index // len(grid) + 1
    weekday, period = grid[index % len(grid)]
    return week_no, weekday, period


def seed_plan_items(db, plan: LessonPlan) -> int:
    """按默认方案写入课次（调用方负责 flush/commit）。"""

    created = 0
    periods = plan.periods
    for subject, rows in SEED_LESSONS.items():
        for index, (topic, goal_text, goal_percent) in enumerate(rows):
            week_no, weekday, period = seed_positions(subject, index)
            entry = periods[period - 1] if 0 < period <= len(periods) else periods[-1]
            start_time = entry["start"]
            end_time = entry["end"]
            exists = (
                db.query(LessonPlanItem.id)
                .filter_by(
                    plan_id=plan.id,
                    week_no=week_no,
                    weekday=weekday,
                    start_time=start_time,
                )
                .first()
            )
            if exists:
                continue
            db.add(
                LessonPlanItem(
                    plan_id=plan.id,
                    subject=subject,
                    week_no=week_no,
                    weekday=weekday,
                    start_time=start_time,
                    end_time=end_time,
                    lesson_date=lesson_date_for(plan.start_date, week_no, weekday),
                    duration_minutes=lesson_minutes(start_time, end_time),
                    topic=topic,
                    goal_text=goal_text,
                    goal_percent=goal_percent,
                    actual_percent=None,
                    actual_note="",
                    status=STATUS_PLANNED,
                )
            )
            created += 1
    return created


def reflow_lesson_dates(db, plan: LessonPlan) -> int:
    """按当前开始日期重排所有课次日期。"""

    changed = 0
    for item in plan.items:
        new_date = lesson_date_for(plan.start_date, item.week_no, item.weekday)
        if item.lesson_date != new_date:
            item.lesson_date = new_date
            changed += 1
    return changed


def item_order_key(item: LessonPlanItem) -> tuple[int, int, int, int]:
    """课表顺序：先周次、再星期、再开始时间。"""

    start, _ = item.times()
    return (
        int(item.week_no or 1),
        int(item.weekday or 1),
        _clock_minutes(start),
        int(item.id or 0),
    )


def week_time_rows(items: list[LessonPlanItem]) -> list[dict]:
    """这一周实际用到的「时间范围」行：同一 (start, end) 合并成一行。"""

    buckets: dict[tuple[str, str], dict] = {}
    for item in items:
        start, end = item.times()
        key = (start, end)
        row = buckets.get(key)
        if row is None:
            row = {
                "start": start,
                "end": end,
                "time_text": time_text(start, end),
                "minutes": lesson_minutes(start, end),
                "weekdays": set(),
            }
            buckets[key] = row
        row["weekdays"].add(int(item.weekday or 1))
    rows = sorted(
        buckets.values(),
        key=lambda row: (_clock_minutes(row["start"]), _clock_minutes(row["end"])),
    )
    for row in rows:
        row["weekdays"] = sorted(row["weekdays"])
        row["days"] = [WEEKDAY_LABELS[day] for day in row["weekdays"] if day in WEEKDAY_LABELS]
    return rows


def _subject_summary(items: list[LessonPlanItem]) -> dict:
    graded = [item for item in items if item.actual_percent is not None]
    goal_sum = sum(int(item.goal_percent or 0) for item in graded)
    actual_sum = sum(int(item.actual_percent or 0) for item in graded)
    completions = [item.completion_percent for item in graded if item.completion_percent is not None]
    return {
        "total": len(items),
        "finished": len(graded),
        "on_target": sum(1 for value in completions if value >= 100),
        "warning": sum(1 for value in completions if value < 70),
        "planned_hours": round(sum(int(item.duration_minutes or 0) for item in items) / 60, 1),
        "finished_hours": round(sum(int(item.duration_minutes or 0) for item in graded) / 60, 1),
        "weighted_completion": (
            int(round(actual_sum / goal_sum * 100)) if goal_sum > 0 else None
        ),
        "average_completion": (
            int(round(sum(completions) / len(completions))) if completions else None
        ),
        "goal_sum": goal_sum,
        "actual_sum": actual_sum,
    }


def subject_capacity(plan: LessonPlan, subject: str) -> int:
    """一模前这个科目还上得完多少节：规划周数 × 每周该科目的默认格子数。"""

    return max(0, int(plan.weeks or DEFAULT_WEEKS)) * len(SUBJECT_TIMETABLE[subject])


def plan_payload(db, plan: LessonPlan | None = None) -> dict:
    """完整载荷：表头 + 全部课次 + 双科统计 + 每周时间行与统计 + 一模前可达性。"""

    plan = plan or ensure_default_plan(db)
    items = sorted(list(plan.items), key=item_order_key)
    weeks = int(plan.weeks or DEFAULT_WEEKS)

    reachable: dict[int, bool] = {}
    summary_by_subject: dict[str, dict] = {}
    for subject in SUBJECTS:
        subject_items = [item for item in items if item.subject == subject]
        capacity = subject_capacity(plan, subject)
        for index, item in enumerate(subject_items):
            reachable[item.id] = index < capacity
        summary = _subject_summary(subject_items)
        reachable_items = [item for item in subject_items if reachable.get(item.id, True)]
        summary.update(
            {
                "capacity": capacity,
                "scheduled": len(subject_items),
                "beyond_exam": max(0, len(subject_items) - capacity),
                "reachable_planned_hours": round(
                    sum(int(item.duration_minutes or 0) for item in reachable_items) / 60, 1
                ),
            }
        )
        summary_by_subject[subject] = summary

    item_dicts = []
    for item in items:
        payload = item.to_dict()
        payload["reachable"] = reachable.get(item.id, True)
        item_dicts.append(payload)

    max_week = max([weeks] + [int(item.week_no or 1) for item in items])
    week_spans = [week_span(plan.start_date, week) for week in range(1, max_week + 1)]
    for span in week_spans:
        span["within_plan"] = int(span["week_no"]) <= weeks

    week_rows = []
    for week in range(1, max_week + 1):
        week_items = [item for item in items if int(item.week_no or 1) == week]
        week_rows.append(
            {
                "week_no": week,
                "span": week_spans[week - 1],
                "rows": week_time_rows(week_items),
                "summary": _subject_summary(week_items),
                "subjects": {
                    subject: _subject_summary(
                        [item for item in week_items if item.subject == subject]
                    )
                    for subject in SUBJECTS
                },
            }
        )

    return {
        "plan": plan.to_dict(),
        "items": item_dicts,
        "subjects": [
            {
                "key": subject,
                "label": SUBJECT_LABELS[subject],
                "color": SUBJECT_THEME[subject]["color"],
                "soft": SUBJECT_THEME[subject]["soft"],
                "border": SUBJECT_THEME[subject]["border"],
                "summary": summary_by_subject[subject],
            }
            for subject in SUBJECTS
        ],
        "weekdays": [{"key": key, "label": WEEKDAY_LABELS[key]} for key in WEEKDAYS],
        "week_spans": week_spans,
        "weeks": week_rows,
        "summary": _subject_summary(items),
        "current_week": current_week_no(plan),
        "statuses": [{"key": key, "label": STATUS_LABELS[key]} for key in STATUSES],
        "heat_levels": [{"key": key, "label": HEAT_LABELS[key]} for key in HEAT_LEVELS],
    }


# ---------------------------------------------------------------------------
# 家长分享：一条令牌只打通一张规划，载荷做脱敏
# ---------------------------------------------------------------------------
SHARE_TOKEN_BYTES = 24  # token_urlsafe(24) ≈ 32 字符，足以防止枚举


def new_share_token() -> str:
    import secrets

    return secrets.token_urlsafe(SHARE_TOKEN_BYTES)


def plan_by_share_token(db, token: str) -> LessonPlan | None:
    """按令牌取规划；令牌为空 / 未启用 / 已过期一律视为不存在。"""

    token = (token or "").strip()
    if not token or len(token) < 16:
        return None
    plan = db.query(LessonPlan).filter(LessonPlan.share_token == token).first()
    if plan is None or not plan.share_active:
        return None
    return plan


def plan_public_payload(db, plan: LessonPlan) -> dict:
    """家长只读载荷：只有这一张规划，且不含任何内部标识与学生档案字段。"""

    full = plan_payload(db, plan)
    public_items = []
    for index, item in enumerate(full["items"], start=1):
        public_items.append(
            {
                "seq": index,
                "subject": item["subject"],
                "subject_label": item["subject_label"],
                "week_no": item["week_no"],
                "weekday": item["weekday"],
                "weekday_label": item["weekday_label"],
                "start_time": item["start_time"],
                "end_time": item["end_time"],
                "time_text": item["time_text"],
                "lesson_date": item["lesson_date"],
                "date_text": item["date_text"],
                "duration_minutes": item["duration_minutes"],
                "duration_text": item["duration_text"],
                "topic": item["topic"],
                "goal_text": item["goal_text"],
                "goal_percent": item["goal_percent"],
                "actual_percent": item["actual_percent"],
                "actual_note": item["actual_note"],
                "status": item["status"],
                "status_label": item["status_label"],
                "completion_percent": item["completion_percent"],
                "heat_level": item["heat_level"],
                "reachable": item["reachable"],
            }
        )
    plan_info = full["plan"]
    return {
        "plan": {
            "student_name": plan_info["student_name"],
            "title": plan_info["title"],
            "phase": plan_info["phase"],
            "start_date": plan_info["start_date"],
            "weeks": plan_info["weeks"],
            "hours_per_week": plan_info["hours_per_week"],
            "note": plan_info["note"],
            "default_times": plan_info["default_times"],
            "updated_at": plan_info["updated_at"],
        },
        "items": public_items,
        "subjects": full["subjects"],
        "weekdays": full["weekdays"],
        "week_spans": full["week_spans"],
        "weeks": full["weeks"],
        "summary": full["summary"],
        "current_week": full["current_week"],
        "heat_levels": full["heat_levels"],
    }