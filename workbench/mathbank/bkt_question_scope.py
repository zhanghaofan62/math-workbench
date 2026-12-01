# -*- coding: utf-8 -*-
"""BKT 出题范围（白名单）：老师指定某学生以后只出哪些章节 / 知识点的题目。

启用白名单后，可按具体章节或知识点选题，而不是只限制章节上界。




口径：

1. **白名单优先**：设了范围就以范围为准——学生档案里的年级册次、甚至
   「BKT 出题上限」都不再限制（老师可以给八上学生指定八下第 25 章）。
   没设范围时才沿用上限 / 档案年级那套旧口径。
2. **两条出题链路口径不同**：
   - 实时出题（每日闯关、圣谱召唤师，学科网知识点目录）**章节和知识点都
     精确生效**：选中知识点就只有这一个知识点（含它的子节点）。
   - 夜间自动题包（旧 K12 图谱，概念按上海教材章节映射）**按章节生效**：
     只选知识点时，用这些知识点所在的章节作为题包范围（同一册同一章里的
     兄弟知识点仍可能进题包，但学生做的是实时题单，不会看到这些题）。
3. **存储**沿用 ``students.extra_json`` 的既有约定（不建表、不升 schema）::

       {"bkt_scope": {
           "chapters": [{"grade": 8, "semester": "下", "chapter_no": 25,
                         "chapter": "第25章 一次函数", "book": "八年级下册"}],
           "nodes": [{"id": "kp-…", "title": "一次函数的图象", "path": "…",
                      "grade": 8, "semester": "下", "chapter_no": 25,
                      "chapter": "第25章 一次函数", "question_count": 23}],
           "node_chapters": [{"grade": 8, "semester": "下", "chapter_no": 25,
                              "chapter": "第25章 一次函数", "book": "八年级下册"}],
           "updated_at": "…", "source": "teacher_profile"}}

   ``nodes`` 里冻结了标题与路径，前端展示与实时选题都不必再读目录；目录改版后
   旧 id 失效时按「不匹配」处理，不会误放行。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from mathbank.bkt_chapter_ceiling import GRADE_NUMERALS, book_level, book_text
from mathbank.xkw_diagnosis import parse_chapter_no

SCOPE_KEY = "bkt_scope"
MAX_CHAPTERS = 100
MAX_NODES = 400
BOOK_ORDER = {
    (6, "上"): 0, (6, "下"): 1,
    (7, "上"): 2, (7, "下"): 3,
    (8, "上"): 4, (8, "下"): 5,
    (9, "上"): 6, (9, "下"): 7,
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _semester(value: object) -> str:
    return "下" if "下" in str(value or "") else "上"


def _int_or_none(value: object) -> Optional[int]:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def chapter_key(grade: object, semester: object, chapter_no: object) -> str:
    """``(8, '下', 25)`` → ``"8:下:25"``（前端下拉也用这个键）。"""

    return f"{int(grade)}:{_semester(semester)}:{int(chapter_no)}"


def _chapter_ref(
    *, grade: int, semester: str, chapter_no: int, chapter: str, book: str,
) -> dict:
    return {
        "grade": int(grade),
        "semester": _semester(semester),
        "chapter_no": int(chapter_no),
        "chapter": str(chapter or f"第{int(chapter_no)}章"),
        "book": str(book or book_text(grade, semester)),
    }


def _chapter_ref_from_node(node: dict) -> Optional[dict]:
    grade = _int_or_none(node.get("grade"))
    number = _int_or_none(node.get("chapter_no"))
    if grade is None or grade not in GRADE_NUMERALS or number is None:
        return None
    return _chapter_ref(
        grade=grade,
        semester=_semester(node.get("semester")),
        chapter_no=number,
        chapter=str(node.get("chapter") or ""),
        book=book_text(grade, _semester(node.get("semester"))),
    )


def _dedupe_chapters(items: Iterable[dict]) -> list[dict]:
    seen: dict[tuple[int, str, int], dict] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            key = (int(item["grade"]), _semester(item.get("semester")), int(item["chapter_no"]))
        except (KeyError, TypeError, ValueError):
            continue
        if key[0] not in GRADE_NUMERALS or key[2] <= 0:
            continue
        entry = seen.get(key) or _chapter_ref(
            grade=key[0], semester=key[1], chapter_no=key[2],
            chapter=str(item.get("chapter") or ""),
            book=str(item.get("book") or ""),
        )
        if not str(entry.get("chapter") or "").strip() and item.get("chapter"):
            entry["chapter"] = str(item["chapter"])
        seen[key] = entry
    return sorted(
        seen.values(),
        key=lambda item: (
            BOOK_ORDER.get((item["grade"], item["semester"]), 99),
            item["chapter_no"],
        ),
    )


def _dedupe_nodes(items: Iterable[dict]) -> list[dict]:
    seen: dict[str, dict] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        node_id = str(item.get("id") or "").strip()
        if not node_id:
            continue
        entry = {
            "id": node_id,
            "title": str(item.get("title") or node_id),
            "path": str(item.get("path") or ""),
            "grade": _int_or_none(item.get("grade")),
            "semester": _semester(item.get("semester")),
            "chapter_no": _int_or_none(item.get("chapter_no")),
            "chapter": str(item.get("chapter") or ""),
            "question_count": max(0, int(item.get("question_count") or 0)),
        }
        seen[node_id] = entry
    return sorted(
        seen.values(),
        key=lambda item: (
            BOOK_ORDER.get((item.get("grade"), item.get("semester")), 99),
            item.get("chapter_no") or 0,
            item.get("path") or "",
            item["id"],
        ),
    )


def _node_chapters(nodes: Iterable[dict], chapter_items: Iterable[dict] = ()) -> list[dict]:
    """知识点所在的章节（夜间题包按这个范围出题）。"""

    titles = {
        (int(item["grade"]), _semester(item.get("semester")), int(item["chapter_no"])): item
        for item in chapter_items
        if isinstance(item, dict) and item.get("chapter_no")
    }
    refs = []
    for node in nodes:
        ref = _chapter_ref_from_node(node)
        if ref is None:
            continue
        key = (ref["grade"], ref["semester"], ref["chapter_no"])
        known = titles.get(key)
        if known and known.get("chapter"):
            ref["chapter"] = str(known["chapter"])
            if known.get("book"):
                ref["book"] = str(known["book"])
        refs.append(ref)
    return _dedupe_chapters(refs)


def read_scope_from_extra(extra_json: Any) -> Optional[dict]:
    """从 ``students.extra_json`` 原文读取范围；坏数据与空范围都当作未设置。"""

    try:
        payload = json.loads(extra_json or "{}")
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    value = payload.get(SCOPE_KEY)
    if not isinstance(value, dict):
        return None
    chapters = _dedupe_chapters(value.get("chapters") or [])
    nodes = _dedupe_nodes(value.get("nodes") or [])
    if not chapters and not nodes:
        return None
    return {
        "chapters": chapters,
        "nodes": nodes,
        "node_chapters": _dedupe_chapters(value.get("node_chapters") or [])
        or _node_chapters(nodes),
        "updated_at": str(value.get("updated_at") or ""),
        "source": str(value.get("source") or "teacher_profile"),
    }


def read_scope_for_student(student: Any) -> Optional[dict]:
    """``Student`` ORM 对象（或带 extra_json 的 dict）→ 出题范围。"""

    if student is None:
        return None
    if isinstance(student, dict):
        return read_scope_from_extra(student.get("extra_json") or student.get("extra"))
    return read_scope_from_extra(getattr(student, "extra_json", None))


def normalize_scope_payload(
    payload: Any, *, chapter_items: Iterable[dict], node_index: dict[str, dict],
) -> Optional[dict]:
    """校验老师提交的范围；``None`` / 空列表表示清除。

    校验失败抛 ``ValueError``（调用方转 400）：章节与知识点都必须来自选项清单，
    对不上说明请求被篡改或目录刚变过，不静默接受。
    """

    if payload in (None, "", False, [], {}):
        return None
    if not isinstance(payload, dict):
        raise ValueError("BKT 出题范围格式不正确")
    raw_chapters = payload.get("chapters") or []
    raw_nodes = payload.get("nodes") or []
    if not isinstance(raw_chapters, list) or not isinstance(raw_nodes, list):
        raise ValueError("BKT 出题范围格式不正确")
    if len(raw_chapters) > MAX_CHAPTERS:
        raise ValueError(f"BKT 出题范围最多选 {MAX_CHAPTERS} 个章节")
    if len(raw_nodes) > MAX_NODES:
        raise ValueError(f"BKT 出题范围最多选 {MAX_NODES} 个知识点")

    known_chapters = {
        (int(item["grade"]), _semester(item.get("semester")), int(item["chapter_no"])): item
        for item in chapter_items
        if isinstance(item, dict) and item.get("chapter_no")
    }
    chapters: list[dict] = []
    for raw in raw_chapters:
        if isinstance(raw, str):
            parts = raw.split(":")
            if len(parts) != 3:
                raise ValueError(f"章节格式不正确：{raw}")
            grade, semester, number = parts[0], parts[1], parts[2]
        elif isinstance(raw, dict):
            grade = raw.get("grade")
            semester = raw.get("semester")
            number = raw.get("chapter_no")
        else:
            raise ValueError("BKT 出题范围格式不正确")
        grade_number = _int_or_none(grade)
        chapter_no = _int_or_none(number)
        if grade_number not in GRADE_NUMERALS or chapter_no is None:
            raise ValueError(f"BKT 出题范围章节不合法：{raw!r}")
        key = (grade_number, _semester(semester), chapter_no)
        known = known_chapters.get(key)
        if known_chapters and known is None:
            raise ValueError(
                f"{book_text(grade_number, _semester(semester))}没有第 {chapter_no} 章"
            )
        chapters.append(_chapter_ref(
            grade=grade_number,
            semester=_semester(semester),
            chapter_no=chapter_no,
            chapter=str((known or {}).get("chapter") or ""),
            book=str((known or {}).get("book") or ""),
        ))

    nodes: list[dict] = []
    for raw in raw_nodes:
        node_id = str(raw.get("id") if isinstance(raw, dict) else raw or "").strip()
        if not node_id:
            raise ValueError("BKT 出题范围里的知识点缺少 id")
        known_node = node_index.get(node_id) if isinstance(node_index, dict) else None
        if known_node is None:
            raise ValueError(f"知识点不存在或没有可用题目：{node_id}")
        nodes.append({
            "id": node_id,
            "title": str(known_node.get("title") or node_id),
            "path": str(known_node.get("path") or ""),
            "grade": _int_or_none(known_node.get("grade")),
            "semester": _semester(known_node.get("semester")),
            "chapter_no": _int_or_none(known_node.get("chapter_no")),
            "chapter": str(known_node.get("chapter") or ""),
            "question_count": max(0, int(known_node.get("question_count") or 0)),
        })

    chapters = _dedupe_chapters(chapters)
    nodes = _dedupe_nodes(nodes)
    if not chapters and not nodes:
        return None
    return {
        "chapters": chapters,
        "nodes": nodes,
        "node_chapters": _node_chapters(nodes, known_chapters.values()),
        "updated_at": _now_iso(),
        "source": "teacher_profile",
    }


def write_scope(
    db, student_id: int, payload: Any, *, chapter_items: Iterable[dict],
    node_index: dict[str, dict], commit: bool = True,
) -> Optional[dict]:
    """写入/清除范围，只合并 ``extra_json`` 的这一个键（其它扩展字段原样保留）。"""

    from mathbank.database import Student

    try:
        sid = int(student_id or 0)
    except (TypeError, ValueError):
        raise ValueError("学生 id 不合法") from None
    if sid <= 0:
        raise ValueError("学生 id 不合法")
    student = db.query(Student).filter(Student.id == sid).first()
    if student is None:
        raise ValueError("学生不存在")
    value = normalize_scope_payload(payload, chapter_items=chapter_items, node_index=node_index)
    try:
        extra = json.loads(student.extra_json or "{}")
    except (TypeError, ValueError):
        extra = {}
    if not isinstance(extra, dict):
        extra = {}
    if value is None:
        extra.pop(SCOPE_KEY, None)
    else:
        extra[SCOPE_KEY] = value
    student.extra_json = json.dumps(extra, ensure_ascii=False)
    if commit:
        db.commit()
    return value


@dataclass(frozen=True)
class ScopeFilter:
    """预计算好的白名单：实时选题按它逐个知识点判断。"""

    chapter_keys: frozenset
    all_chapter_keys: frozenset
    node_ids: frozenset
    node_paths: tuple


def build_scope_filter(scope: Any) -> Optional[ScopeFilter]:
    """把存储的范围（或设置时的原始 dict）变成可快速判断的过滤器。"""

    if isinstance(scope, ScopeFilter):
        return scope
    if not isinstance(scope, dict):
        return None
    raw_chapters = scope.get("chapters") or []
    raw_nodes = scope.get("nodes") or []
    if not isinstance(raw_chapters, list) or not isinstance(raw_nodes, list):
        return None
    chapter_keys = set()
    for item in raw_chapters:
        if not isinstance(item, dict):
            continue
        grade = _int_or_none(item.get("grade"))
        number = _int_or_none(item.get("chapter_no"))
        if grade is not None and grade in GRADE_NUMERALS and number is not None:
            chapter_keys.add((grade, _semester(item.get("semester")), number))
    node_ids = set()
    node_paths = set()
    node_chapter_keys = set()
    for item in raw_nodes:
        if not isinstance(item, dict):
            continue
        node_id = str(item.get("id") or "").strip()
        if not node_id:
            continue
        node_ids.add(node_id)
        path = str(item.get("path") or "").strip().rstrip("/")
        if path:
            node_paths.add(path)
        ref = _chapter_ref_from_node(item)
        if ref is not None:
            node_chapter_keys.add((ref["grade"], ref["semester"], ref["chapter_no"]))
    if not chapter_keys and not node_ids:
        return None
    return ScopeFilter(
        chapter_keys=frozenset(chapter_keys),
        all_chapter_keys=frozenset(chapter_keys | node_chapter_keys),
        node_ids=frozenset(node_ids),
        node_paths=tuple(sorted(node_paths)),
    )


def _node_chapter_key(node) -> Optional[tuple[int, str, int]]:
    try:
        grade = int(getattr(node, "grade", 0) or 0)
    except (TypeError, ValueError):
        return None
    if grade not in GRADE_NUMERALS:
        return None
    number = parse_chapter_no(getattr(node, "chapter", ""))
    if number is None:
        return None
    return (grade, _semester(getattr(node, "semester", "")), number)


def node_in_scope(node, scope_filter: Optional[ScopeFilter]) -> bool:
    """实时选题：学科网目录里的一个知识点是否在老师的出题范围内。

    ``None`` 表示没有设范围（不限制）。选中的知识点按目录路径包含它的子节点；
    选中的章节包含这一章里的所有知识点。
    """

    if scope_filter is None:
        return True
    if node is None:
        return False
    node_id = str(getattr(node, "node_id", "") or "")
    if node_id and node_id in scope_filter.node_ids:
        return True
    path = str(getattr(node, "path_text", "") or "").strip()
    if path and scope_filter.node_paths:
        for prefix in scope_filter.node_paths:
            if path == prefix or path.startswith(prefix + " / "):
                return True
    key = _node_chapter_key(node)
    return key is not None and key in scope_filter.chapter_keys


def k12_node_in_scope(node_id: Any, scope_filter: Optional[ScopeFilter]) -> bool:
    """夜间 BKT（旧 K12 图谱）：概念按上海教材章节映射判断是否在范围内。

    只选知识点时，用知识点所在章节参与判断；没有章节映射的节点无法判断，
    按「不在范围内」处理（白名单口径宁缺勿滥）。
    """

    if scope_filter is None:
        return True
    from mathbank.k12_shanghai_mapping import mapping_for_k12_node

    mapping = mapping_for_k12_node(str(node_id or "")) or {}
    grade = _mapping_grade(mapping.get("grade"))
    number = _int_or_none(mapping.get("chapter_number"))
    if grade is None or number is None:
        return False
    return (grade, _mapping_semester(mapping.get("grade")), number) in scope_filter.all_chapter_keys


def _mapping_grade(text: Any) -> Optional[int]:
    value = str(text or "")
    for grade, numeral in GRADE_NUMERALS.items():
        if f"{numeral}年级" in value:
            return grade
    return None


def _mapping_semester(text: Any) -> str:
    return "下" if "下" in str(text or "") else "上"


def scope_label(scope: Any) -> str:
    """「八下·第25章 一次函数；一次函数的图象」这类可读摘要；未设置返回空串。"""

    if not isinstance(scope, dict):
        return ""
    chapters = _dedupe_chapters(scope.get("chapters") or [])
    nodes = _dedupe_nodes(scope.get("nodes") or [])
    parts: list[str] = []
    if chapters:
        names = [f"{item['book']}·{item['chapter']}" for item in chapters[:2]]
        text = "、".join(names)
        if len(chapters) > 2:
            text += f" 等 {len(chapters)} 个章节"
        parts.append(text)
    if nodes:
        names = [str(item["title"]) for item in nodes[:3]]
        text = "、".join(names)
        if len(nodes) > 3:
            text += f" 等 {len(nodes)} 个知识点"
        parts.append(text)
    return "；".join(parts)


def scope_summary(scope: Any) -> dict:
    """前端摘要：章节数 / 知识点数 / 可读标签。"""

    if not isinstance(scope, dict):
        return {"active": False, "chapter_count": 0, "node_count": 0, "label": ""}
    chapters = _dedupe_chapters(scope.get("chapters") or [])
    nodes = _dedupe_nodes(scope.get("nodes") or [])
    return {
        "active": bool(chapters or nodes),
        "chapter_count": len(chapters),
        "node_count": len(nodes),
        "label": scope_label(scope),
    }


def build_scope_options(chapter_items: Iterable[dict], catalog) -> dict:
    """给前端选择器的选项：有题目的章节 + 学科网知识点。

    只列实时选题真正能出到的知识点（目录里挂了题、或它的子节点挂了题）。
    末级知识点按自己的册次/章号归章；中间层知识点用「它所有有题子节点所在
    的唯一章节」归章，跨章节的中间层不进选择器（老师可以分别选那几章）。
    """

    questions_by_node = getattr(catalog, "questions_by_node", {}) or {}
    nodes_by_id = getattr(catalog, "nodes", {}) or {}

    # 自底向上累计：每个知识点自己 + 子节点上的题目数量，以及子节点所在章节。
    path_to_id = {}
    for node_id, node in nodes_by_id.items():
        path = str(getattr(node, "path_text", "") or "").strip()
        if path:
            path_to_id[path] = node_id
    subtree_questions: dict[str, int] = {}
    subtree_chapters: dict[str, set] = {}
    for node_id, node in nodes_by_id.items():
        own = len(questions_by_node.get(node_id) or ())
        if not own:
            continue
        key = _node_chapter_key(node)
        parts = [part.strip() for part in str(getattr(node, "path_text", "") or "").split("/") if part.strip()]
        for index in range(1, len(parts) + 1):
            ancestor = path_to_id.get(" / ".join(parts[:index]))
            if ancestor is None:
                continue
            subtree_questions[ancestor] = subtree_questions.get(ancestor, 0) + own
            if key is not None:
                subtree_chapters.setdefault(ancestor, set()).add(key)

    chapters: dict[tuple[int, str, int], dict] = {}
    for item in chapter_items or []:
        if not isinstance(item, dict) or not item.get("chapter_no"):
            continue
        try:
            key = (int(item["grade"]), _semester(item.get("semester")), int(item["chapter_no"]))
        except (TypeError, ValueError):
            continue
        chapters[key] = {
            "key": chapter_key(*key),
            "grade": key[0],
            "semester": key[1],
            "chapter_no": key[2],
            "chapter": str(item.get("chapter") or f"第{key[2]}章"),
            "book": str(item.get("book") or book_text(key[0], key[1])),
            "node_count": 0,
            "question_count": 0,
        }

    nodes: list[dict] = []
    for node_id, node in nodes_by_id.items():
        own = len(questions_by_node.get(node_id) or ())
        total = subtree_questions.get(node_id, 0)
        if total <= 0:
            continue
        key = _node_chapter_key(node)
        if key is None:
            chapter_keys = subtree_chapters.get(node_id) or set()
            if len(chapter_keys) != 1:
                continue
            key = next(iter(chapter_keys))
        entry = chapters.get(key)
        if entry is None:
            entry = chapters[key] = {
                "key": chapter_key(*key),
                "grade": key[0],
                "semester": key[1],
                "chapter_no": key[2],
                "chapter": str(getattr(node, "chapter", "") or f"第{key[2]}章"),
                "book": book_text(key[0], key[1]),
                "node_count": 0,
                "question_count": 0,
            }
        if own:
            # 章节的题量按「直接挂在这一章末级知识点上的题」累加，不重复计数。
            entry["node_count"] += 1
            entry["question_count"] += own
        nodes.append({
            "id": node_id,
            "title": str(getattr(node, "title", "") or node_id),
            "path": str(getattr(node, "path_text", "") or ""),
            "grade": key[0],
            "semester": key[1],
            "chapter_no": key[2],
            "chapter": entry["chapter"],
            "book": entry["book"],
            "chapter_key": entry["key"],
            "question_count": total,
            "own_question_count": own,
            "is_group": total > own,
        })

    chapters_list = sorted(
        (item for item in chapters.values() if item["node_count"]),
        key=lambda item: (BOOK_ORDER.get((item["grade"], item["semester"]), 99), item["chapter_no"]),
    )
    nodes.sort(key=lambda item: (
        BOOK_ORDER.get((item["grade"], item["semester"]), 99),
        item["chapter_no"],
        item["path"],
    ))
    return {
        "chapters": chapters_list,
        "nodes": nodes,
        "count": len(nodes),
        "books": _books(chapters_list),
    }


def _books(chapters: Iterable[dict]) -> list[dict]:
    books: list[dict] = []
    for item in chapters:
        if not books or books[-1]["book"] != item["book"]:
            books.append({
                "book": item["book"],
                "grade": item["grade"],
                "semester": item["semester"],
                "level": book_level(item["grade"], item["semester"]),
            })
    return books


def node_index_from_options(options: dict) -> dict[str, dict]:
    """``build_scope_options`` 的节点清单 → id → 节点元数据（写入校验用）。"""

    index: dict[str, dict] = {}
    for item in (options or {}).get("nodes") or []:
        if isinstance(item, dict) and item.get("id"):
            index[str(item["id"])] = item
    return index