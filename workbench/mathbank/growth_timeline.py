'Offline workbench.'

from __future__ import annotations

import datetime as dt
import json

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text

from mathbank.database import Base, Student, StudentLessonFeedback, _utcnow_naive

# 掌握度百分比（老师手填）。与课时规划的达成度不是同一个口径：
# 那个是「实际完成 ÷ 预估目标」，这个是老师对「本节实际掌握程度」的直接判断。
MIN_MASTERY = 0
MAX_MASTERY = 100

# 每个学生一节课的默认时长（分钟）。课堂反馈里没有时长字段，累计时长按
# 「课次 × 每节默认时长」算；老师可在教师页改，手动节点可单节覆盖。
DEFAULT_LESSON_MINUTES = 120
MIN_LESSON_MINUTES = 10
MAX_LESSON_MINUTES = 480
SETTING_DEFAULT_MINUTES = "growth_default_minutes"

MAX_TOPIC_LENGTH = 500
MAX_FEEDBACK_LENGTH = 1000
MAX_STAR = 5

# 热力色阶与课时规划一致（<50 红 / <70 橙 / <90 金 / <100 浅绿 / 100 绿）。
HEAT_LEVELS = ("none", "low", "warn", "mid", "good", "full")
HEAT_LABELS = {
    "none": "未录入",
    "low": "掌握 < 50%",
    "warn": "掌握 50–69%",
    "mid": "掌握 70–89%",
    "good": "掌握 90–99%",
    "full": "掌握 100%",
}
WEEKDAY_LABELS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


class GrowthManualNode(Base):
    """老师手动补的一节课（没有走 AI 课堂反馈这条链路）。"""

    __tablename__ = "growth_manual_nodes"

    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(
        Integer,
        ForeignKey("students.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    lesson_date = Column(String(10), nullable=False, index=True)
    topic = Column(String(500), nullable=False, default="")
    mastery_percent = Column(Integer, nullable=True)
    parent_feedback = Column(Text, nullable=False, default="")
    calculation_ability_stars = Column(Integer, nullable=False, default=0)
    classroom_performance_stars = Column(Integer, nullable=False, default=0)
    # 空表示跟随学生的默认每节时长。
    duration_minutes = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)


class GrowthShare(Base):
    """每个学生一条家长只读分享令牌（``/g/{token}``）。"""

    __tablename__ = "growth_shares"

    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(
        Integer,
        ForeignKey("students.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    token = Column(String(64), nullable=False, unique=True, index=True)
    enabled = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    expires_at = Column(DateTime, nullable=True)


# ---------------------------------------------------------------------------
# 纯函数：口径与格式化
# ---------------------------------------------------------------------------


def normalize_mastery(value) -> int | None:
    """掌握度：None / 空串表示未录入；否则必须是 0–100 的整数。"""

    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("掌握度必须是 0-100 的整数")
    if isinstance(value, str):
        text = value.strip().rstrip("%").strip()
        if not text:
            return None
        value = text
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError) as exc:
        raise ValueError("掌握度必须是 0-100 的整数") from exc
    if not MIN_MASTERY <= number <= MAX_MASTERY:
        raise ValueError("掌握度必须在 0-100 之间")
    return number


def heat_level_for(mastery_percent: int | None) -> str:
    """掌握度 → 热力档位；未录入一律 ``none``（前端显示灰色「未录入」）。"""

    if mastery_percent is None:
        return "none"
    value = int(mastery_percent)
    if value < 50:
        return "low"
    if value < 70:
        return "warn"
    if value < 90:
        return "mid"
    if value < 100:
        return "good"
    return "full"


def hours_text(minutes: int | float) -> str:
    """120 → 「2 小时」，90 → 「1.5 小时」。"""

    hours = round(float(minutes or 0) / 60, 1)
    return f"{hours:g} 小时"


def weekday_text(lesson_date: str) -> str:
    try:
        day = dt.date.fromisoformat(str(lesson_date or ""))
    except (TypeError, ValueError):
        return ""
    return WEEKDAY_LABELS[day.weekday()]


def date_text(lesson_date: str) -> str:
    try:
        day = dt.date.fromisoformat(str(lesson_date or ""))
    except (TypeError, ValueError):
        return str(lesson_date or "")
    return day.strftime("%Y/%m/%d")


def default_minutes_for(student: Student) -> int:
    """学生档案里老师设定的每节默认时长，缺失或非法时回落 120 分钟。"""

    try:
        extra = json.loads(getattr(student, "extra_json", "") or "{}")
    except (TypeError, ValueError):
        extra = {}
    raw = extra.get(SETTING_DEFAULT_MINUTES) if isinstance(extra, dict) else None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_LESSON_MINUTES
    if not MIN_LESSON_MINUTES <= value <= MAX_LESSON_MINUTES:
        return DEFAULT_LESSON_MINUTES
    return value


def _structured(record: StudentLessonFeedback) -> dict:
    try:
        value = json.loads(record.structured_json or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _text_list(value, limit: int = 12) -> list[str]:
    if not isinstance(value, list):
        return []
    items = []
    for item in value:
        if isinstance(item, (str, int, float)):
            text = str(item).strip()
            if text:
                items.append(text[:200])
        if len(items) >= limit:
            break
    return items


def _weak_point_names(value, limit: int = 12) -> list[str]:
    """薄弱知识点只给家长看名字，不给内部 id / path / 置信度。"""

    if not isinstance(value, list):
        return []
    names = []
    for item in value:
        if isinstance(item, dict):
            text = str(item.get("name") or item.get("path") or "").strip()
        elif isinstance(item, (str, int, float)):
            text = str(item).strip()
        else:
            text = ""
        if text:
            names.append(text[:200])
        if len(names) >= limit:
            break
    return names


def _stars(value) -> int:
    try:
        number = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return max(0, min(MAX_STAR, number))


def _feedback_node(record: StudentLessonFeedback, minutes: int, seq: int) -> dict:
    data = _structured(record)
    mastery = record.mastery_percent
    return {
        "key": f"feedback:{record.id}",
        "kind": "feedback",
        "node_id": record.id,
        "lesson_date": record.lesson_date,
        "date_text": date_text(record.lesson_date),
        "weekday": weekday_text(record.lesson_date),
        "seq": seq,
        "topic": str(data.get("course_topic") or "").strip()[:MAX_TOPIC_LENGTH] or "本节课程",
        "mastery_percent": None if mastery is None else int(mastery),
        "heat_level": heat_level_for(mastery),
        "duration_minutes": minutes,
        "duration_text": hours_text(minutes),
        "parent_feedback": str(data.get("parent_feedback") or "").strip()[:MAX_FEEDBACK_LENGTH],
        "learning_status": str(data.get("learning_status") or "").strip()[:600],
        "classroom_performance": str(data.get("classroom_performance") or "").strip()[:600],
        "calculation_ability_stars": _stars(data.get("calculation_ability_stars")),
        "classroom_performance_stars": _stars(data.get("classroom_performance_stars")),
        "focus_points": _text_list(data.get("lesson_focus_knowledge_points")),
        "weak_points": _weak_point_names(data.get("weak_knowledge_points")),
        "weak_question_types": _text_list(data.get("weak_question_types")),
        "manual_edited": bool(data.get("manually_edited")),
    }


def _manual_node(node: GrowthManualNode, default_minutes: int, seq: int) -> dict:
    mastery = node.mastery_percent
    minutes = int(node.duration_minutes or default_minutes)
    return {
        "key": f"manual:{node.id}",
        "kind": "manual",
        "node_id": node.id,
        "lesson_date": node.lesson_date,
        "date_text": date_text(node.lesson_date),
        "weekday": weekday_text(node.lesson_date),
        "seq": seq,
        "topic": str(node.topic or "").strip()[:MAX_TOPIC_LENGTH] or "本节课程",
        "mastery_percent": None if mastery is None else int(mastery),
        "heat_level": heat_level_for(mastery),
        "duration_minutes": minutes,
        "duration_text": hours_text(minutes),
        "parent_feedback": str(node.parent_feedback or "").strip()[:MAX_FEEDBACK_LENGTH],
        "learning_status": "",
        "classroom_performance": "",
        "calculation_ability_stars": _stars(node.calculation_ability_stars),
        "classroom_performance_stars": _stars(node.classroom_performance_stars),
        "focus_points": [],
        "weak_points": [],
        "weak_question_types": [],
        "manual_edited": True,
    }


def _next_plan(feedbacks: list[StudentLessonFeedback]) -> dict:
    """轴尾「后三节课」：取最新一条有内容的反馈的 ``next_lesson_topics``。

    「新反馈整体顶掉旧预告」就是这条规则的自然结果——排序取最新，不做追加合并。
    """

    for record in sorted(feedbacks, key=_feedback_sort_key, reverse=True):
        topics = _text_list(_structured(record).get("next_lesson_topics"), limit=3)
        if topics:
            return {
                "topics": topics,
                "source_date": record.lesson_date,
                "source_date_text": date_text(record.lesson_date),
            }
    return {"topics": [], "source_date": "", "source_date_text": ""}


def _feedback_sort_key(record: StudentLessonFeedback):
    return (str(record.lesson_date or ""), int(record.id or 0))


def timeline_payload(
    db,
    student: Student,
    *,
    feedbacks: list[StudentLessonFeedback] | None = None,
    manual_nodes: list[GrowthManualNode] | None = None,
    include_internal: bool = True,
) -> dict:
    """组装时间线。

    ``include_internal=True`` 给教师端（带节点主键与编辑信息），
    ``False`` 是家长只读口径：主键换成展示用序号，去掉任何可写入口需要的东西。
    """

    if feedbacks is None:
        feedbacks = (
            db.query(StudentLessonFeedback)
            .filter_by(student_id=student.id, status="completed")
            .order_by(StudentLessonFeedback.lesson_date.asc(), StudentLessonFeedback.id.asc())
            .all()
        )
    else:
        feedbacks = [item for item in feedbacks if (item.status or "") == "completed"]
    if manual_nodes is None:
        manual_nodes = (
            db.query(GrowthManualNode)
            .filter_by(student_id=student.id)
            .order_by(GrowthManualNode.lesson_date.asc(), GrowthManualNode.id.asc())
            .all()
        )

    default_minutes = default_minutes_for(student)
    # 排序键统一是 (日期, 来源序, id)：同一天先 AI 反馈再手动节点，时间轴稳定可复现。
    rows: list[tuple[tuple[str, int, int], str, object]] = []
    for record in feedbacks:
        minutes = default_minutes
        key = (str(record.lesson_date or ""), 0, int(record.id or 0))
        rows.append((key, "feedback", (record, minutes)))
    for node in manual_nodes:
        key = (str(node.lesson_date or ""), 1, int(node.id or 0))
        rows.append((key, "manual", node))
    rows.sort(key=lambda item: item[0])

    nodes = []
    total_minutes = 0
    for index, (_key, kind, payload) in enumerate(rows, start=1):
        if kind == "feedback":
            record, minutes = payload
            node = _feedback_node(record, minutes, index)
        else:
            node = _manual_node(payload, default_minutes, index)
        total_minutes += int(node["duration_minutes"])
        nodes.append(node)

    mastered = [node["mastery_percent"] for node in nodes if node["mastery_percent"] is not None]
    trend = [
        {
            "date": node["lesson_date"],
            "date_text": node["date_text"],
            "mastery_percent": node["mastery_percent"],
            "calculation_ability_stars": node["calculation_ability_stars"],
            "classroom_performance_stars": node["classroom_performance_stars"],
            "seq": node["seq"],
        }
        for node in nodes
    ]

    if not include_internal:
        for node in nodes:
            node.pop("node_id", None)

    latest = sorted(feedbacks, key=_feedback_sort_key, reverse=True)[:1]
    return {
        "student": {
            "id": student.id if include_internal else None,
            "name": student.name or "",
            "grade": student.grade or "",
            "class_name": student.class_name or "",
        },
        "settings": {"default_lesson_minutes": default_minutes},
        "summary": {
            "lesson_count": len(nodes),
            "feedback_count": sum(1 for node in nodes if node["kind"] == "feedback"),
            "manual_count": sum(1 for node in nodes if node["kind"] == "manual"),
            "total_minutes": total_minutes,
            "total_hours_text": hours_text(total_minutes),
            "latest_mastery": mastered[-1] if mastered else None,
            "average_mastery": int(round(sum(mastered) / len(mastered))) if mastered else None,
            "missing_mastery_count": sum(1 for node in nodes if node["mastery_percent"] is None),
            "latest_lesson_date": latest[0].lesson_date if latest else "",
        },
        "nodes": nodes,
        "trend": trend,
        "next_plan": _next_plan(feedbacks),
        "heat_levels": [
            {"level": level, "label": HEAT_LABELS[level]} for level in HEAT_LEVELS
        ],
    }