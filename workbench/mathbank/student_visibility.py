"""学生档案的「隐藏」标记。

老师会先保留已经退费学生的数据（答题闯关、错题、学情都很有价值），但不想
在除模块三以外的任何名单里再看到他的名字。隐藏只影响「学生名单」的可见性：

* 模块三（学生档案）永远显示全部学生，并可以取消隐藏；
* 模块五、出卷 / 作业题包、作业批改、错题本、BKT 总览、讲义、成长时间线等
  所有需要选择学生姓名的入口，默认只返回未隐藏的学生；
* 学生的数据、历史题包、答题记录都不删除，也不改名。

标记存放在 ``students.extra_json["hidden"]``，所以不需要 schema 迁移；这也
和 ``learning_progress`` 等现有扩展字段保持一致。
"""

from __future__ import annotations

import datetime as _dt
import json
from typing import Any, Iterable

HIDDEN_EXTRA_KEY = "hidden"
HIDDEN_AT_EXTRA_KEY = "hidden_at"


def student_extra(student: Any) -> dict:
    """Return a student's extension dict, tolerating ORM objects and row dicts."""

    raw: Any = None
    if isinstance(student, dict):
        if isinstance(student.get("extra"), dict):
            return dict(student["extra"])
        raw = student.get("extra_json")
    else:
        raw = getattr(student, "extra_json", None)
    if isinstance(raw, dict):
        return dict(raw)
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def is_student_hidden(student: Any) -> bool:
    return bool(student_extra(student).get(HIDDEN_EXTRA_KEY))


def visible_students(students: Iterable[Any], *, include_hidden: bool = False) -> list:
    """Filter an in-memory student collection for name-selection screens."""

    items = list(students)
    if include_hidden:
        return items
    return [student for student in items if not is_student_hidden(student)]


def set_student_hidden(student: Any, hidden: bool, *, now: _dt.datetime | None = None) -> Any:
    """Persist the hidden flag into ``extra_json`` without touching other keys."""

    extra = student_extra(student)
    if hidden:
        extra[HIDDEN_EXTRA_KEY] = True
        extra.setdefault(HIDDEN_AT_EXTRA_KEY, (now or _dt.datetime.now(_dt.timezone.utc)).isoformat())
    else:
        extra.pop(HIDDEN_EXTRA_KEY, None)
        extra.pop(HIDDEN_AT_EXTRA_KEY, None)
    student.extra_json = json.dumps(extra, ensure_ascii=False)
    return student
