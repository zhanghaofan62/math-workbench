"""统一错题本：闯关游戏错题、图片批改错题与课中讲义错题。

三个来源各自独立：
- ``game``：模块五闯关答题产生的错题快照（``analytics_for_student``）；
- ``homework``：模块七图片批改留档判错的题目（``HomeworkWrongEntry``）；
- ``handout``：模块六备课台点「标错题」写进学生档案的错题（``handout_wrong_questions``）。

本模块只负责数据整形与 Word 导出载荷，HTTP 路由见 ``wrong_book_api``。
"""

from __future__ import annotations

import datetime as dt
import re
from urllib.parse import quote

from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from mathbank import handout_api
from mathbank.database import Student
from mathbank.handout_text import prepare_content
from mathbank.homework_service import dismiss_wrong_entries as dismiss_homework_wrong_entries
from mathbank.homework_service import wrong_book_for_student
from mathbank.homework_service import wrong_book_students as homework_wrong_book_students
from mathbank.student_workflow import (
    BEIJING,
    analytics_for_student,
    beijing_today,
    exclude_wrong_question,
)
from mathbank.student_visibility import visible_students

SOURCE_GAME = "game"
SOURCE_HOMEWORK = "homework"
SOURCE_HANDOUT = "handout"
SOURCE_LABELS = {
    SOURCE_GAME: "闯关游戏",
    SOURCE_HOMEWORK: "作业批改",
    SOURCE_HANDOUT: "课中讲义",
}
VERSION_LABELS = {"student": "学生版", "teacher": "教师版"}
# 错题本页面顶部的「时间」下拉：按最近错误日期筛选，已掌握按掌握日期、作业错题按提交日期。
RANGE_LABELS = {
    "all": "全部时间",
    "today": "今天",
    "yesterday": "昨天",
    "week": "本周",
    "two_weeks": "近两周",
    "month": "近一月",
}
# 学生版导出时给解答题预留下笔空间（厘米）。
STUDENT_SOLUTION_SPACE_CM = 4.0


def range_start_date(range_key: str, today: str | None = None) -> str:
    """Return the inclusive Beijing-date lower bound for a wrong-book range.

    An empty string means no lower bound (all time). "本周" starts on Monday.
    """

    key = str(range_key or "all").strip().lower()
    if key not in RANGE_LABELS or key == "all":
        return ""
    anchor = dt.date.fromisoformat(today) if today else dt.date.fromisoformat(beijing_today())
    if key == "today":
        start = anchor
    elif key == "yesterday":
        start = anchor - dt.timedelta(days=1)
    elif key == "week":
        start = anchor - dt.timedelta(days=anchor.weekday())
    elif key == "two_weeks":
        start = anchor - dt.timedelta(days=13)
    else:  # month
        start = anchor - dt.timedelta(days=29)
    return start.isoformat()


def _beijing_date(value: str) -> str:
    """Normalize a date or UTC/aware timestamp to a Beijing calendar date."""

    text = str(value or "").strip()
    if not text:
        return ""
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        moment = dt.datetime.fromisoformat(text)
    except ValueError:
        return text[:10]
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=dt.timezone.utc)
    return moment.astimezone(BEIJING).date().isoformat()


def filter_game_items(items: list[dict], start_date: str) -> list[dict]:
    """Keep game wrong items whose latest wrong date falls in the range."""

    if not start_date:
        return list(items)
    return [
        item for item in items
        if _beijing_date(item.get("last_wrong_date")) >= start_date
    ]


def filter_homework_items(items: list[dict], start_date: str) -> list[dict]:
    """Keep homework wrong items submitted inside the range (Beijing date)."""

    if not start_date:
        return list(items)
    return [
        item for item in items
        if _beijing_date(item.get("submitted_at")) >= start_date
    ]


def filter_handout_items(items: list[dict], start_date: str) -> list[dict]:
    """Keep handout wrong items marked inside the range.

    ``marked_at`` is stored as the server's local clock text (``YYYY-MM-DD
    HH:MM:SS``) by :func:`handout_api.mark_wrong_question`, so it must not be
    re-interpreted as UTC.
    """

    if not start_date:
        return list(items)
    return [
        item for item in items
        if str(item.get("marked_at") or "")[:10] >= start_date
    ]


# 错题本「稳定打印序号」：号绑在错题条目上，不随列表位置变化。
# 表用自愈 DDL 建，不升 schema 版本（与 homework_wrong_dismissals 同款做法）。
PRINT_NUMBER_TABLE = "wrong_book_print_numbers"
PRINT_NUMBER_TABLE_DDL = f"""
CREATE TABLE IF NOT EXISTS {PRINT_NUMBER_TABLE} (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    source VARCHAR(20) NOT NULL,
    entry_key VARCHAR(180) NOT NULL,
    print_no INTEGER NOT NULL,
    created_at DATETIME NOT NULL DEFAULT (datetime('now')),
    updated_at DATETIME NOT NULL DEFAULT (datetime('now')),
    UNIQUE(student_id, source, entry_key)
)
"""
# 老师手动标「已掌握」的闯关错题，与「连续三次首答全对」的自动掌握并存。
MANUAL_MASTERED_FIELD = "game_wrong_manual_mastered"
MAX_MANUAL_MASTERED = 5000


def manual_mastered_map(student: Student) -> dict[str, str]:
    """``wrong_key -> marked_at``；坏 JSON 或者旧格式一律按“没标过”处理。"""

    try:
        from mathbank.student_workflow import _student_extra

        extra = _student_extra(student)
    except Exception:  # noqa: BLE001 - 学生扩展字段损坏不能拖垮错题本
        return {}
    stored = extra.get(MANUAL_MASTERED_FIELD)
    if not isinstance(stored, list):
        return {}
    mapped: dict[str, str] = {}
    for item in stored:
        if isinstance(item, dict):
            key = str(item.get("wrong_key") or "").strip()
            at = str(item.get("marked_at") or "").strip()
        else:
            key = str(item or "").strip()
            at = ""
        if key:
            mapped[key] = at
    return mapped


def set_game_manual_mastered(student: Student, keys, *, mastered: bool) -> dict:
    """老师手动标已掌握 / 撤回。只写学生扩展字段，不动答题历史与题库。"""

    from mathbank.student_workflow import _student_extra

    wanted: list[str] = []
    seen: set[str] = set()
    for value in keys if isinstance(keys, list) else []:
        key = str(value or "").strip()[:180]
        if key and key not in seen:
            seen.add(key)
            wanted.append(key)
    if not wanted:
        return {"mastered": [], "restored": [], "unchanged": []}
    extra = _student_extra(student)
    current = manual_mastered_map(student)
    marked_at = beijing_today()
    if mastered:
        if not isinstance(extra.get(MANUAL_MASTERED_FIELD), list):
            extra[MANUAL_MASTERED_FIELD] = []
        changed = [key for key in wanted if key not in current]
        for key in changed:
            extra[MANUAL_MASTERED_FIELD].append({"wrong_key": key, "marked_at": marked_at})
        del extra[MANUAL_MASTERED_FIELD][:-MAX_MANUAL_MASTERED]
        extra[MANUAL_MASTERED_FIELD] = [
            item for item in extra[MANUAL_MASTERED_FIELD]
            if isinstance(item, dict) and str(item.get("wrong_key") or "").strip()
        ]
    else:
        removal = set(wanted)
        kept = [
            item for item in (extra.get(MANUAL_MASTERED_FIELD) or [])
            if isinstance(item, dict) and str(item.get("wrong_key") or "").strip() not in removal
        ]
        changed = [key for key in wanted if key in current]
        extra[MANUAL_MASTERED_FIELD] = kept
    import json

    student.extra_json = json.dumps(extra, ensure_ascii=False)
    unchanged = [key for key in wanted if key not in changed]
    return {
        "mastered": changed if mastered else [],
        "restored": [] if mastered else changed,
        "unchanged": unchanged,
    }


def _print_number_table_exists(db: Session) -> bool:
    try:
        row = db.execute(
            text("SELECT 1 FROM sqlite_master WHERE type='table' AND name=:name"),
            {"name": PRINT_NUMBER_TABLE},
        ).first()
    except OperationalError:
        return False
    return row is not None


def _ensure_print_number_table(db: Session) -> bool:
    """建表；没有权限/旧测试库时返回 False，调用方退化为按位置编号。

    表已存在时只做一次只读查询，不开写事务——错题本读接口里还嵌套着
    ``homework_service`` 自己的会话，抢不到写锁就会 ``database is locked``。
    """

    if _print_number_table_exists(db):
        return True
    try:
        db.execute(text(PRINT_NUMBER_TABLE_DDL))
        return True
    except OperationalError:
        return False


def _existing_print_numbers(db: Session, student_id: int, source: str) -> dict[str, int]:
    try:
        rows = db.execute(
            text(
                f"SELECT entry_key, print_no FROM {PRINT_NUMBER_TABLE}"
                " WHERE student_id = :student_id AND source = :source"
            ),
            {"student_id": int(student_id), "source": str(source)},
        ).mappings().all()
    except OperationalError as exc:
        if "no such table" in str(exc).lower():
            return {}
        raise
    return {str(row["entry_key"]): int(row["print_no"]) for row in rows}


def sync_print_numbers(
    db: Session, student_id: int, source: str, ordered_keys: list[str],
) -> dict[str, int]:
    """给条目分配稳定打印序号：老号不动，新条目取 ``max+1``，删除留空洞。

    返回 ``entry_key -> print_no``。找不到表时返回空字典，调用方按顺序编号。
    """

    if not _ensure_print_number_table(db):
        return {}
    numbers = _existing_print_numbers(db, student_id, source)
    keys = [str(key).strip() for key in ordered_keys if str(key or "").strip()]
    if not keys:
        return numbers
    next_no = max(numbers.values(), default=0) + 1
    inserted = False
    for key in keys:
        if key in numbers:
            continue
        db.execute(
            text(
                f"INSERT OR IGNORE INTO {PRINT_NUMBER_TABLE}"
                " (student_id, source, entry_key, print_no)"
                " VALUES (:student_id, :source, :entry_key, :print_no)"
            ),
            {
                "student_id": int(student_id),
                "source": str(source),
                "entry_key": key[:180],
                "print_no": next_no,
            },
        )
        numbers[key] = next_no
        next_no += 1
        inserted = True
    if inserted:
        # 并发插入被 IGNORE 掉了就重读，避免两条条目被发到同一个号。
        numbers = _existing_print_numbers(db, student_id, source) or numbers
    return numbers


def renumber_print_numbers(
    db: Session, student_id: int, source: str, ordered_keys: list[str],
) -> dict:
    """把指定条目压回 1..N（印新一轮时手动触发），墓碑号顺延在其后。"""

    if not _ensure_print_number_table(db):
        return {"renumbered": 0, "numbers": {}}
    keys: list[str] = []
    seen: set[str] = set()
    for value in ordered_keys if isinstance(ordered_keys, list) else []:
        key = str(value or "").strip()[:180]
        if key and key not in seen:
            seen.add(key)
            keys.append(key)
    numbers = _existing_print_numbers(db, student_id, source)
    tail = sorted(
        (number, key) for key, number in numbers.items() if key not in seen
    )
    assigned: dict[str, int] = {}
    position = 1
    for key in keys:
        assigned[key] = position
        position += 1
    for _number, key in tail:
        assigned[key] = position
        position += 1
    for key, number in assigned.items():
        db.execute(
            text(
                f"UPDATE {PRINT_NUMBER_TABLE}"
                " SET print_no = :print_no, updated_at = datetime('now')"
                " WHERE student_id = :student_id AND source = :source AND entry_key = :entry_key"
            ),
            {
                "print_no": number,
                "student_id": int(student_id),
                "source": str(source),
                "entry_key": key,
            },
        )
    return {"renumbered": len(keys), "numbers": assigned}


def _point_labels(question: dict) -> list[str]:
    points = question.get("knowledge_points")
    if not isinstance(points, list):
        return []
    labels = []
    for point in points:
        if isinstance(point, dict):
            text = str(point.get("path_text") or point.get("path") or point.get("title") or "").strip()
        else:
            text = str(point).strip()
        if text:
            labels.append(text)
    return labels


def wrong_question_export_questions(
    items: list[dict],
    *,
    include_answers: bool = True,
    solution_space: float = 0.0,
) -> list[dict]:
    """Convert wrong-book snapshots to the shared Word/PDF export shape."""
    questions = []
    seen = set()
    for item in items:
        question = dict(item.get("question") or {}) if isinstance(item, dict) else {}
        # 课中讲义错题：网页用清洗后的题干，导出用原始 LaTeX 题干，避免选项被拆坏。
        content = str(question.get("export_content") or question.get("content") or "").strip()
        if not content:
            continue
        question_id = question.get("source_question_id") or question.get("question_id")
        dedupe_key = str(question_id) if question_id not in (None, "") else content
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        options = question.get("options") if isinstance(question.get("options"), list) else []
        options = [str(option).strip() for option in options if str(option).strip()]
        has_option_lines = bool(re.search(r"^\s*(?:[-*]\s*)?[A-D][\.、)\s]", content, re.MULTILINE))
        if options and r"\begin{choices}" not in content and not has_option_lines:
            choices = "\\begin{choices}\n" + "\n".join(
                f"\\item {option}" for option in options
            ) + "\n\\end{choices}"
            content = f"{content}\n{choices}"
        points = question.get("knowledge_points") if isinstance(question.get("knowledge_points"), list) else []
        tags = ", ".join(
            str(point.get("path_text") or point.get("path") or point.get("title") or "").strip()
            if isinstance(point, dict) else str(point).strip()
            for point in points if (isinstance(point, dict) and (point.get("path_text") or point.get("path") or point.get("title"))) or (not isinstance(point, dict) and str(point).strip())
        )
        answer = str(question.get("answer") or "") if include_answers else ""
        explanation = str(question.get("explanation") or "") if include_answers else ""
        export_answer = str(question.get("export_answer_markdown") or "") if include_answers else ""
        answer_markdown = export_answer or (
            f"答案：{answer}\n{explanation}".strip() if include_answers else ""
        )
        entry = {
            "id": question_id or len(questions) + 1,
            "score": 5,
            "question": {
                "id": question_id,
                "content": content,
                "question_type": question.get("question_type") or ("single_choice" if options else "detailed_answer"),
                "difficulty": question.get("difficulty") or "medium",
                "answer_markdown": answer_markdown,
                "tags": tags,
                "knowledge_points": points,
                "image_paths": question.get("image_paths") if isinstance(question.get("image_paths"), list) else [],
                # 每日作业版错题本要分开印「答案」和「解析」（讲义来源则是整段答案与解析），
                # 所以把原始字段一并带出去，避免再从拼接好的 answer_markdown 里猜。
                "answer_plain": answer,
                "explanation_plain": explanation,
                "export_answer_markdown": export_answer,
                "answer_label": str(question.get("answer_label") or ""),
            },
        }
        # 稳定打印序号（纸上的题号）与题库题号小码：屏幕和导出共用同一份。
        print_no = int(item.get("print_no") or question.get("print_number") or 0) if isinstance(item, dict) else 0
        if print_no:
            entry["question"]["print_number"] = print_no
        if question_id not in (None, ""):
            entry["question"]["print_code"] = f"#{question_id}"
        if solution_space:
            entry["solution_space"] = float(solution_space)
        questions.append(entry)
    return questions


def _game_item(item: dict, group: str) -> dict:
    question = item.get("question") if isinstance(item.get("question"), dict) else {}
    options = question.get("options") if isinstance(question.get("options"), list) else []
    image_paths = question.get("image_paths") if isinstance(question.get("image_paths"), list) else []
    return {
        "wrong_key": str(item.get("wrong_key") or ""),
        "group": group,
        # 稳定打印序号：纸上的题号，删除/掌握/新增都不会改动它。
        "print_no": int(item.get("print_no") or 0),
        "manual_mastered": bool(item.get("manual_mastered")),
        "wrong_count": int(item.get("wrong_count") or 0),
        "first_wrong_date": str(item.get("first_wrong_date") or ""),
        "last_wrong_date": str(item.get("last_wrong_date") or ""),
        # 精确到毫秒的最近一次错误时间：同一天有多道题时按真实作答顺序排。
        "last_wrong_at": int(item.get("last_wrong_at") or 0),
        "mastered_at": str(item.get("mastered_at") or ""),
        "question": {
            "source_question_id": question.get("source_question_id") or question.get("question_id"),
            "content": str(question.get("content") or ""),
            "options": [str(option) for option in options if str(option).strip()],
            "image_paths": [str(path) for path in image_paths if str(path).strip()],
            "answer": str(question.get("answer") or ""),
            "explanation": str(question.get("explanation") or ""),
            "knowledge_points": _point_labels(question),
            "difficulty": str(question.get("difficulty") or ""),
        },
    }


def game_wrong_snapshot(db: Session, student: Student, *, numbers: bool = True) -> dict:
    """Return the raw module-five wrong-book snapshots for one student.

    老师手动标「已掌握」的条目从活跃错题移到已掌握组（题号不变）；活跃错题的
    ``print_no`` 来自 ``wrong_book_print_numbers``，是按条目分配的稳定序号。
    """
    analytics = analytics_for_student(db, student) or {}
    groups = analytics.get("wrong_question_groups") if isinstance(analytics, dict) else {}
    groups = groups if isinstance(groups, dict) else {}
    active = analytics.get("wrong_questions") if isinstance(analytics, dict) else []
    active = active if isinstance(active, list) else []
    mastered = analytics.get("mastered_questions") if isinstance(analytics, dict) else []
    mastered = mastered if isinstance(mastered, list) else []

    manual = manual_mastered_map(student)
    active_items: list[dict] = []
    manual_items: list[dict] = []
    for item in active:
        if not isinstance(item, dict):
            continue
        key = str(item.get("wrong_key") or "")
        if key and key in manual:
            moved = dict(item)
            moved["mastered_at"] = manual.get(key) or ""
            moved["manual_mastered"] = True
            manual_items.append(moved)
        else:
            active_items.append(dict(item))
    mastered_items = [dict(item) for item in mastered if isinstance(item, dict)]
    mastered_items.extend(manual_items)

    ordered_keys = [
        str(item.get("wrong_key") or "")
        for item in (*active_items, *mastered_items)
        if str(item.get("wrong_key") or "").strip()
    ]
    numbers_map = sync_print_numbers(db, student.id, SOURCE_GAME, ordered_keys) if numbers else {}
    for item in (*active_items, *mastered_items):
        item["print_no"] = int(numbers_map.get(str(item.get("wrong_key") or "")) or 0)

    today = beijing_today()
    yesterday = (dt.date.fromisoformat(today) - dt.timedelta(days=1)).isoformat()
    buckets: dict[str, list[dict]] = {"today": [], "yesterday": [], "earlier": []}
    for item in active_items:
        last = str(item.get("last_wrong_date") or "")
        buckets["today" if last == today else "yesterday" if last == yesterday else "earlier"].append(item)
    # 按题号升序就是屏幕默认顺序，也是导出顺序；同一题永远同一个号。
    active_items.sort(key=lambda item: (int(item.get("print_no") or 0), str(item.get("wrong_key") or "")))
    mastered_items.sort(
        key=lambda item: (
            int(item.get("print_no") or 0), str(item.get("mastered_at") or ""),
            str(item.get("wrong_key") or ""),
        )
    )
    return {
        "raw_active": active_items,
        "raw_mastered": mastered_items,
        "wrong_count": len(active_items),
        "mastered_count": len(mastered_items),
        "groups": buckets,
        "print_numbers": numbers_map,
    }


def _handout_item(row: dict) -> dict:
    """Shape one handout wrong mark for both the web cards and Word export."""

    question_id = int(row.get("question_id") or 0)
    answer_markdown = str(row.get("answer_markdown") or "")
    raw_content = str(row.get("content") or "")
    raw_images = [
        str(path) for path in (row.get("image_paths") or []) if str(path).strip()
    ]
    return {
        "wrong_mark_id": row.get("mark_id"),
        "marked_at": str(row.get("marked_at") or ""),
        "lesson_id": row.get("lesson_id"),
        "unit_id": row.get("unit_id"),
        "lesson_title": str(row.get("lesson_title") or ""),
        "lesson_date": str(row.get("lesson_date") or ""),
        "note": str(row.get("note") or ""),
        "question": {
            "source_question_id": question_id,
            # 网页卡片用清洗后的题干（choices 展开成选项行），Word 用原始题干。
            "content": prepare_content(raw_content),
            "export_content": raw_content,
            "options": [],
            "image_paths": handout_api.usable_images(raw_images, answer_markdown),
            "answer": "",
            "explanation": answer_markdown,
            "export_answer_markdown": answer_markdown,
            "answer_label": "答案与解析",
            "knowledge_points": [],
            "difficulty": str(row.get("difficulty") or ""),
            "question_type": str(row.get("question_type") or ""),
            "source": handout_api.clean_source(str(row.get("source") or "")),
        },
    }


def _handout_rows(db: Session, student_id: int) -> list[dict]:
    """Read 课中讲义 wrong marks through the caller's session/transaction.

    ``handout_wrong_questions`` 由讲义迁移建表；测试库或尚未完成迁移的库没有
    这张表时，按“没有讲义错题”处理，不能拖垮整个错题本。
    """

    try:
        rows = db.execute(
            text(
                "SELECT w.id AS mark_id, w.question_id, w.lesson_id, w.unit_id, w.note,"
                " w.lesson_title, w.lesson_date, w.marked_at,"
                " q.content, q.question_type, q.difficulty, q.source, q.answer_markdown,"
                " q.image_paths, q.expected_solve_rate"
                " FROM handout_wrong_questions w"
                " JOIN questions q ON q.id = w.question_id"
                " WHERE w.student_id = :student_id"
                " ORDER BY w.marked_at ASC, w.id ASC"
            ),
            {"student_id": int(student_id)},
        ).mappings().all()
    except OperationalError as exc:
        if "no such table" in str(exc).lower():
            return []
        raise
    return [dict(row) for row in rows]


def handout_wrong_snapshot(db: Session, student_id: int) -> dict:
    """手写/课堂错题标记 → 错题本「课中讲义」来源。"""

    items = [_handout_item(row) for row in _handout_rows(db, student_id)]
    return {"wrong_count": len(items), "items": items}


def handout_wrong_counts(db: Session) -> dict:
    """每个学生的课中讲义错题数量，供总览与下拉框显示。"""

    try:
        rows = db.execute(
            text(
                "SELECT student_id, COUNT(*) AS total FROM handout_wrong_questions"
                " GROUP BY student_id"
            )
        ).mappings().all()
    except OperationalError as exc:
        if "no such table" in str(exc).lower():
            return {}
        raise
    return {int(row["student_id"]): int(row["total"]) for row in rows}


def wrong_book_overview(db: Session, *, finished_context=None, include_hidden: bool = False) -> list[dict]:
    """List every student with the wrong-question counts of all three sources."""

    students = visible_students(
        db.query(Student).order_by(Student.id).all(),
        include_hidden=include_hidden,
    )
    homework_counts = {}
    for row in homework_wrong_book_students():
        homework_counts[int(row["student_id"])] = row
    handout_counts = handout_wrong_counts(db)
    items = []
    for student in students:
        snapshot = game_wrong_snapshot(db, student, numbers=False)
        homework = homework_counts.get(int(student.id)) or {}
        game_count = int(snapshot["wrong_count"])
        homework_count = int(homework.get("wrong_count") or 0)
        handout_count = int(handout_counts.get(int(student.id)) or 0)
        item = {
            "student_id": student.id,
            "student_name": student.name,
            "game_wrong_count": game_count,
            "game_mastered_count": int(snapshot["mastered_count"]),
            "homework_wrong_count": homework_count,
            "handout_wrong_count": handout_count,
            "total_wrong_count": game_count + homework_count + handout_count,
            "last_activity": homework.get("last_submitted_at"),
        }
        if finished_context is not None:
            from mathbank.finished_handout_wrong_book_adapter import snapshot as finished_snapshot
            finished = finished_snapshot(db, int(student.id), context=finished_context)
            item["finished_handout_wrong_count"] = finished["wrong_count"]
            item["finished_handout_historical_count"] = finished["historical_count"]
            item["total_wrong_count"] += finished["wrong_count"]
        items.append(item)
    items.sort(key=lambda item: (-item["total_wrong_count"], item["student_name"]))
    return items


def wrong_book_payload(db: Session, student: Student, *, finished_context=None) -> dict:
    """Full wrong book for one student, keeping the three sources separate."""

    # 顺序有讲究：作业错题会用自己的会话回填写库，必须跑在「分配打印序号」
    # 那次写之前，否则两个写者抢 SQLite 写锁（database is locked）。
    homework = wrong_book_for_student(int(student.id)) or {
        "student_id": student.id,
        "student_name": student.name,
        "wrong_count": 0,
        "items": [],
    }
    handout = handout_wrong_snapshot(db, int(student.id))
    snapshot = game_wrong_snapshot(db, student)
    payload = {
        "student_id": student.id,
        "student_name": student.name,
        "game": {
            "wrong_count": int(snapshot["wrong_count"]),
            "mastered_count": int(snapshot["mastered_count"]),
            "groups": {
                key: [_game_item(item, key) for item in snapshot["groups"][key]]
                for key in ("today", "yesterday", "earlier")
            },
            "mastered": [_game_item(item, "mastered") for item in snapshot["raw_mastered"]],
        },
        "homework": {
            "wrong_count": int(homework.get("wrong_count") or 0),
            "items": homework.get("items") or [],
        },
        "handout": {
            "wrong_count": int(handout["wrong_count"]),
            "items": handout["items"],
        },
    }
    if finished_context is not None:
        from mathbank.finished_handout_wrong_book_adapter import snapshot
        payload["finished_handout"] = snapshot(db, int(student.id), context=finished_context)
    return payload


# 讲义「错题复习」：错题本三个来源里能排进讲义的错题（必须有题库题号）。
REVIEW_SOURCE_LABELS = {
    SOURCE_GAME: "闯关",
    SOURCE_HOMEWORK: "作业",
    SOURCE_HANDOUT: "讲义",
}


def _review_question_id(value) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _review_label(source: str, when: str, number=None) -> str:
    """出处标签：来源 + 日期 + （作业才有）第几题。"""

    bits = [REVIEW_SOURCE_LABELS.get(source, "")]
    day = str(when or "").strip()[:10]
    if day:
        bits.append(day)
    if number:
        bits.append(f"第 {number} 题")
    return " · ".join(bit for bit in bits if bit) or "错题本"


def review_students(db: Session) -> list[dict]:
    """「错题复习」学生下拉：错题本里有错题的学生，带三个来源各自的题数。

    以前这里只数作业批改错题（``homework_service.wrong_book_students``），所以只
    交过作业的那几个学生才会出现；2026-11-07 起与 ``/homework-wrong-book`` 同口径，
    闯关游戏、作业批改、课中讲义任一有错题就列出，并按总题数倒序。
    """

    items = []
    for row in wrong_book_overview(db):
        total = int(row.get("total_wrong_count") or 0)
        if total <= 0:
            continue
        items.append({
            "student_id": int(row["student_id"]),
            "student_name": str(row.get("student_name") or ""),
            "wrong_count": total,
            "game_wrong_count": int(row.get("game_wrong_count") or 0),
            "homework_wrong_count": int(row.get("homework_wrong_count") or 0),
            "handout_wrong_count": int(row.get("handout_wrong_count") or 0),
            "last_submitted_at": row.get("last_activity"),
        })
    return items


def review_entries(db: Session, student_id: int) -> dict:
    """某位学生错题本里能排进讲义的错题（闯关 + 作业批改 + 课中讲义）。

    闯关 / 课中讲义 / 每日作业题包的错题都带题库题号；``2026 一模`` 图片批改留档
    没有录进题库，但答案册里有题干、答案与解析，讲义可以按内容排版，这类题用
    **负的错题条目 id**（``-homework_wrong_entries.id``）表示，并带 ``content_only``。
    只有「既没有题库题号、又没有可排的内容」的旧条目才计入 ``untracked``。
    同一道题在多个来源或多份作业里错过只列一次，保留最近一次的来源与日期，
    整体按错误时间倒序。
    """

    student = db.query(Student).filter_by(id=int(student_id)).first()
    if student is None:
        raise LookupError("未找到学生档案")
    snapshot = game_wrong_snapshot(db, student, numbers=False)
    homework = wrong_book_for_student(int(student.id)) or {"wrong_count": 0, "items": []}
    handout = handout_wrong_snapshot(db, int(student.id))
    candidates: list[dict] = []
    untracked = 0
    for item in snapshot.get("raw_active") or []:
        question = item.get("question") if isinstance(item.get("question"), dict) else {}
        question_id = _review_question_id(
            question.get("source_question_id") or question.get("question_id"))
        if not question_id:
            untracked += 1
            continue
        when = str(item.get("last_wrong_date") or "")
        candidates.append({
            "question_id": question_id,
            "source": SOURCE_GAME,
            "happened_at": when,
            "label": _review_label(SOURCE_GAME, when),
        })
    for item in homework.get("items") or []:
        question_id = _review_question_id(item.get("question_id"))
        content_only = False
        if not question_id:
            # 图片批改（2026 一模留档）的错题没有题库题号，但答案册里有题干/答案/解析，
            # 讲义可以按内容排版：用负的错题条目 id 表示（-entry_id）。
            entry_id = _review_question_id(item.get("id"))
            if not entry_id or not (item.get("stem_html") or item.get("stem_markdown")):
                untracked += 1
                continue
            question_id = -entry_id
            content_only = True
        when = str(item.get("submitted_at") or "")
        candidates.append({
            "question_id": question_id,
            "content_only": content_only,
            "source": SOURCE_HOMEWORK,
            "happened_at": when,
            "label": _review_label(SOURCE_HOMEWORK, when, item.get("question_number")),
        })
    for item in handout.get("items") or []:
        question = item.get("question") if isinstance(item.get("question"), dict) else {}
        question_id = _review_question_id(question.get("source_question_id"))
        if not question_id:
            untracked += 1
            continue
        when = str(item.get("marked_at") or item.get("lesson_date") or "")
        candidates.append({
            "question_id": question_id,
            "source": SOURCE_HANDOUT,
            "happened_at": when,
            "label": _review_label(SOURCE_HANDOUT, when),
        })
    candidates.sort(key=lambda entry: entry["happened_at"], reverse=True)
    entries: list[dict] = []
    seen: set[int] = set()
    for entry in candidates:
        if entry["question_id"] in seen:
            continue
        seen.add(entry["question_id"])
        entries.append(entry)
    return {
        "student_id": int(student.id),
        "student_name": student.name,
        "wrong_count": (int(snapshot["wrong_count"])
                        + int(homework.get("wrong_count") or 0)
                        + int(handout["wrong_count"])),
        "entries": entries,
        "untracked": untracked,
    }


# 批量删除一次最多处理多少道错题，与题库 delete-batch 的上限保持一致。
MAX_BATCH_DELETE_KEYS = 500

# 勾选导出：一次最多勾多少道题带走（与批量删除同一上限，避免超长 URL）。
MAX_EXPORT_KEYS = 500

# 勾选导出时，三类错题各自用哪个字段当「勾选 key」（与前端卡片的 checkbox value 一致）。
EXPORT_KEY_FIELDS = {
    SOURCE_GAME: "wrong_key",
    SOURCE_HOMEWORK: "id",
    SOURCE_HANDOUT: "wrong_mark_id",
}


def parse_export_keys(raw) -> list[str]:
    """把 ``keys=g:1,g:2`` 这类逗号串（或列表）解析成去重后的 key 列表。

    老师勾选的题号就是错题本卡片上的勾选框 value：闯关用 ``wrong_key``、
    作业批改用条目 ``id``、课中讲义用 ``wrong_mark_id``。空串表示「没勾选」，
    调用方据此导出全部。
    """

    if isinstance(raw, str):
        parts = raw.split(",")
    elif isinstance(raw, (list, tuple, set)):
        parts = list(raw)
    else:
        parts = []
    normalized: list[str] = []
    seen: set[str] = set()
    for value in parts:
        key = str(value or "").strip()
        if not key or key in seen:
            continue
        seen.add(key)
        normalized.append(key[:180])
        if len(normalized) >= MAX_EXPORT_KEYS:
            break
    return normalized


def select_items_by_keys(items: list[dict], keys: list[str], key_field: str) -> list[dict]:
    """只留下勾选的题；``keys`` 为空时原样返回（导出全部），并保持原有顺序。"""

    if not keys:
        return list(items)
    wanted = set(keys)
    return [item for item in items if str(item.get(key_field) or "").strip() in wanted]


def _normalize_batch_keys(keys) -> list[str]:
    """Deduplicate and bound the keys of one batch request."""

    normalized: list[str] = []
    seen: set[str] = set()
    for value in keys if isinstance(keys, list) else []:
        key = str(value or "").strip()
        if not key or key in seen:
            continue
        seen.add(key)
        normalized.append(key[:180])
        if len(normalized) >= MAX_BATCH_DELETE_KEYS:
            break
    return normalized


def _delete_game_wrong_items(db: Session, student: Student, keys: list[str]) -> dict:
    """Exclude selected active game wrong questions from the wrong book."""

    active = {
        str(item.get("wrong_key") or "")
        for item in game_wrong_snapshot(db, student)["raw_active"]
    }
    deleted: list[str] = []
    failed: list[str] = []
    for key in keys:
        if key not in active:
            failed.append(key)
            continue
        # 已排除过的 key 返回 False，但对调用方来说仍是“已不在错题本里”。
        exclude_wrong_question(student, key)
        deleted.append(key)
    return {"deleted": deleted, "failed": failed}


def _delete_homework_wrong_items(db: Session, student: Student, keys: list[str]) -> dict:
    """Delete homework wrong-book rows; the graded submission stays untouched."""

    wanted: list[tuple[str, int]] = []
    failed: list[str] = []
    for key in keys:
        if not key.isdigit():
            failed.append(key)
            continue
        wanted.append((key, int(key)))
    if not wanted:
        return {"deleted": [], "failed": failed}
    result = dismiss_homework_wrong_entries(
        db, int(student.id), [entry_id for _, entry_id in wanted],
    )
    deleted = list(result["deleted"])
    failed.extend(result["failed"])
    return {"deleted": deleted, "failed": failed}


def _delete_handout_wrong_items(db: Session, student: Student, keys: list[str]) -> dict:
    """Delete handout wrong marks belonging to this student only."""

    deleted: list[str] = []
    failed: list[str] = []
    try:
        for key in keys:
            if not key.isdigit():
                failed.append(key)
                continue
            mark_id = int(key)
            row = db.execute(
                text(
                    "SELECT id FROM handout_wrong_questions"
                    " WHERE id = :mark_id AND student_id = :student_id"
                ),
                {"mark_id": mark_id, "student_id": int(student.id)},
            ).first()
            if row is None:
                failed.append(key)
                continue
            db.execute(
                text("DELETE FROM handout_wrong_questions WHERE id = :mark_id"),
                {"mark_id": mark_id},
            )
            deleted.append(key)
    except OperationalError as exc:
        if "no such table" not in str(exc).lower():
            raise
        failed.extend(key for key in keys if key not in deleted)
    return {"deleted": deleted, "failed": failed}


def _quiz_question_id(value) -> int:
    return _review_question_id(value)


def _game_question_id(item: dict) -> int:
    question = item.get("question") if isinstance(item.get("question"), dict) else {}
    return _review_question_id(question.get("source_question_id") or question.get("question_id"))


def _handout_question_id(item: dict) -> int:
    question = item.get("question") if isinstance(item.get("question"), dict) else {}
    return _review_question_id(question.get("source_question_id"))


def question_wrong_counts(db: Session, student: Student, question_id: int) -> dict:
    """这道题在该生错题本里的来源分布：闯关 / 作业批改 / 课中讲义各几条。

    备课台「删除错题」弹窗用它把有这道题的学生排在前面并显示来源；
    只统计，不改任何数据。
    """

    qid = int(question_id)
    game = sum(1 for item in game_wrong_snapshot(db, student, numbers=False)["raw_active"]
               if _game_question_id(item) == qid)
    homework = sum(1 for item in (wrong_book_for_student(int(student.id)) or {}).get("items") or []
                   if _quiz_question_id(item.get("question_id")) == qid)
    handout = sum(1 for item in handout_wrong_snapshot(db, int(student.id))["items"]
                  if _handout_question_id(item) == qid)
    return {"game": game, "homework": homework, "handout": handout,
            "total": game + homework + handout}


def remove_question_from_wrong_book(db: Session, student: Student, question_id: int) -> dict:
    """把一道题从某位学生的错题本里删掉：闯关 / 作业批改 / 课中讲义三个来源都清。

    只删错题本记录——闯关答题历史、作业批改结果、讲义正文和题库题目都不动。
    调用方负责 commit（``exclude_wrong_question`` 改的是 student.extra_json）。
    """

    qid = int(question_id)
    snapshot = game_wrong_snapshot(db, student)
    game_keys = [str(item.get("wrong_key") or "") for item in snapshot["raw_active"]
                 if item.get("wrong_key") and _game_question_id(item) == qid]
    game = len(_delete_game_wrong_items(db, student, game_keys)["deleted"]) if game_keys else 0
    homework_keys = [str(item.get("id")) for item in
                     (wrong_book_for_student(int(student.id)) or {}).get("items") or []
                     if _quiz_question_id(item.get("question_id")) == qid]
    homework = (len(_delete_homework_wrong_items(db, student, homework_keys)["deleted"])
                if homework_keys else 0)
    handout_keys = [str(item.get("wrong_mark_id")) for item in
                    handout_wrong_snapshot(db, int(student.id))["items"]
                    if _handout_question_id(item) == qid and item.get("wrong_mark_id")]
    handout = (len(_delete_handout_wrong_items(db, student, handout_keys)["deleted"])
               if handout_keys else 0)
    return {"game": game, "homework": homework, "handout": handout,
            "total": game + homework + handout}


def delete_wrong_book_items(
    db: Session, student: Student, source: str, keys: list, *, finished_context=None,
) -> dict:
    """Remove selected wrong-book records for one source.

    Only the wrong-book record is removed.  Game attempts, the graded homework
    submission and the bank question stay untouched.  The caller owns the
    transaction and must commit after this returns.
    """

    normalized_source = str(source or "").strip().lower()
    if normalized_source == "finished_handout":
        if finished_context is None:
            raise ValueError("成品讲义错题来源未启用")
        from mathbank.finished_handout_wrong_book_adapter import delete
        return delete(db, int(student.id), keys, context=finished_context)
    if normalized_source not in SOURCE_LABELS:
        raise ValueError("仅支持删除闯关游戏、作业批改或课中讲义错题")
    normalized_keys = _normalize_batch_keys(keys)
    if normalized_source == SOURCE_GAME:
        result = _delete_game_wrong_items(db, student, normalized_keys)
    elif normalized_source == SOURCE_HOMEWORK:
        result = _delete_homework_wrong_items(db, student, normalized_keys)
    else:
        result = _delete_handout_wrong_items(db, student, normalized_keys)
    return {
        "source": normalized_source,
        "deleted": result["deleted"],
        "deleted_count": len(result["deleted"]),
        "failed": result["failed"],
    }


def _worksheet_type_label(choices: list[str], stem: str, question_type) -> str:
    """题型栏分组：有选项就是选择题，带 fillin 宏或题库标了填空才算填空题。"""

    if choices:
        return "选择题"
    kind = str(question_type or "").strip().lower()
    if kind in {"fill", "fill_in_blank", "blank"} or "\\fillin" in str(stem or ""):
        return "填空题"
    return "解答题"


def _worksheet_items(questions: list[dict], *, uploads_dir=None) -> list[dict]:
    """错题快照 → 每日作业版错题本的 item 列表（题号按卷面顺序 1..N）。"""

    from mathbank.word_export_helper import _prepare_question
    from mathbank.worksheet_docx import estimate_work_lines

    items: list[dict] = []
    for index, entry in enumerate(questions, start=1):
        prepared = _prepare_question(entry, uploads_dir)
        question = dict(prepared.question or {})
        export_answer = str(question.get("export_answer_markdown") or "").strip()
        answer_plain = str(question.get("answer_plain") or "").strip()
        explanation = str(question.get("explanation_plain") or "").strip()
        if export_answer:
            answer_label, answer_markdown, explain_markdown = "答案与解析：", export_answer, ""
        else:
            answer_label, answer_markdown, explain_markdown = "答案：", answer_plain, explanation
        question_id = question.get("id")
        # 纸上的题号 = 屏幕上的稳定题号（删除/掌握后允许跳号），不能重新按 1..N 编号。
        try:
            print_number = int(question.get("print_number") or 0)
        except (TypeError, ValueError):
            print_number = 0
        items.append({
            "number": print_number or index,
            "code": f"#{question_id}" if question_id not in (None, "") else "",
            "type_label": _worksheet_type_label(prepared.choices, prepared.stem or "", question.get("question_type")),
            "stem_markdown": prepared.stem,
            "choices": prepared.choices,
            "images": prepared.images,
            "answer_label": answer_label,
            "answer_markdown": answer_markdown,
            "explain_markdown": explain_markdown,
            "work_lines": estimate_work_lines(f"{answer_plain}\n{explanation}", minimum=2, maximum=6),
        })
    return items


def _build_wrong_book_worksheet(
    student_name: str,
    questions: list[dict],
    *,
    label: str,
    include_answers: bool,
    uploads_dir=None,
    date_text: str = "",
    answer_layout: str = "inline",
) -> tuple[bytes, dict]:
    from mathbank.worksheet_docx import ANSWER_LAYOUT_END, build_worksheet_document, normalize_answer_layout

    items = _worksheet_items(questions, uploads_dir=uploads_dir)
    if not items:
        raise ValueError(f"当前没有可导出的{label}错题")
    layout = normalize_answer_layout(answer_layout) if include_answers else "inline"
    answers_at_end = include_answers and layout == ANSWER_LAYOUT_END
    suffix = "（教师版）" if include_answers else "（学生版）"
    if not include_answers:
        detail = "学生版 · 供重做"
    elif answers_at_end:
        detail = "教师版 · 答案与解析集中在卷末"
    else:
        detail = "教师版 · 含答案与解析"
    title = f"{student_name} · {label}错题本{suffix}"
    subtitle = f"{detail} · 共 {len(items)} 题"
    meta = [
        ("姓名：", student_name),
        ("日期：", date_text or beijing_today()),
        ("错题：", f"{len(items)} 道"),
    ]
    return build_worksheet_document(
        kicker="WRONG BOOK",
        title=title,
        subtitle=subtitle,
        meta=meta,
        items=items,
        include_answers=include_answers,
        footer_label=f"{label}错题本",
        html_root=None,
        answer_layout=layout,
    )


def build_game_wrong_docx(
    student_name: str,
    raw_items: list[dict],
    *,
    include_answers: bool,
    uploads_dir=None,
    question_types: list | None = None,
    answer_layout: str = "inline",
) -> tuple[bytes, dict]:
    """Build the module-five wrong-book Word document (student or teacher).

    版式与每日作业（每日填选）一致：紫色题型栏、悬挂题号、双列选项、过程作答线；
    教师版默认在每题下方印答案与解析，``answer_layout="end"`` 时统一印在卷末。
    """
    questions = wrong_question_export_questions(
        raw_items,
        include_answers=True,
    )
    if not questions:
        raise ValueError("当前没有可导出的闯关错题")
    # 纸上顺序 = 屏幕默认顺序 = 稳定题号升序；不按题型分节重排，题号才和屏幕对得上。
    questions.sort(key=lambda entry: int(entry["question"].get("print_number") or 0))
    return _build_wrong_book_worksheet(
        student_name,
        questions,
        label="闯关",
        include_answers=include_answers,
        uploads_dir=uploads_dir,
        answer_layout=answer_layout,
    )


def build_homework_wrong_docx(
    student_name: str,
    items: list[dict],
    *,
    include_answers: bool,
    diagnostics: dict | None = None,
    answer_layout: str = "inline",
    student_qr: bool = False,
) -> bytes:
    """Build the module-seven homework wrong-book Word document.

    每日作业错题带着题库原始 Markdown，由 ``homework_export`` 转成 Word 原生公式；
    2026 一模历史存档继续走图片式 HTML 兼容路径。版式与每日作业（每日填选）一致。

    ``student_qr=True`` 只作用于学生版：首页标题右侧印学生入口二维码，老师打印
    这份空白重做卷时，学生扫一下就能直接进「上传作业」把重做的题交回来。
    """
    from mathbank.homework_export import build_wrong_docx

    if not items:
        raise ValueError("当前没有可导出的作业错题")
    # 大题作业（written_homeworks）判为半对 / 不会 / 错的条目也走这份作业错题本：
    # 标题用「作业批改」，老师逐题批注由 homework_export 的 teacher_note 印在教师版里
    # （2026-11-29 起独立成「教师批注」段落，学生重做时能看到批注）。
    has_written = any(int(entry.get("written_homework_id") or 0) for entry in items)
    return build_wrong_docx(
        student_name,
        items,
        include_answers=include_answers,
        archive_label="作业批改" if has_written else "",
        diagnostics=diagnostics,
        answer_layout=answer_layout,
        student_qr=student_qr,
    )


def build_handout_wrong_docx(
    student_name: str,
    items: list[dict],
    *,
    include_answers: bool,
    uploads_dir=None,
    question_types: list | None = None,
    answer_layout: str = "inline",
) -> tuple[bytes, dict]:
    """Build the module-six handout (课中讲义) wrong-book Word document."""

    questions = wrong_question_export_questions(
        items,
        include_answers=True,
    )
    if not questions:
        raise ValueError("当前没有可导出的课中讲义错题")
    return _build_wrong_book_worksheet(
        student_name,
        questions,
        label="课中讲义",
        include_answers=include_answers,
        uploads_dir=uploads_dir,
        answer_layout=answer_layout,
    )


def wrong_book_filename(
    student_name: str,
    source: str,
    version: str,
    *,
    answer_layout: str = "inline",
) -> str:
    safe_name = re.sub(r'[/\\?%*:|"<>]', "_", str(student_name or "学生").strip()) or "学生"
    label = SOURCE_LABELS.get(source, "错题")
    version_label = VERSION_LABELS.get(version, "")
    parts = [safe_name, label, "错题本"]
    if version_label:
        parts.append(version_label)
    if version == "teacher" and str(answer_layout or "").strip().lower() == "end":
        parts.append("答案卷末")
    return "_".join(parts) + ".docx"


def content_disposition(filename: str) -> str:
    encoded = quote(filename)
    fallback = re.sub(r"[^0-9A-Za-z._-]", "_", filename) or "wrong-book.docx"
    return f"attachment; filename=\"{fallback}\"; filename*=utf-8''{encoded}"
