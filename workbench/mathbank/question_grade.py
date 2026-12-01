# -*- coding: utf-8 -*-
"""年级上限：按题目确认的 K12 主/辅概念与沪教章节映射判断是否超纲。

讲义（新建讲义 / 备课台选题 / 知识点打磨）和题库检索共用这一份口径：

- 只看 ``status='confirmed'`` 且 ``label_role`` 为 ``primary_concept`` /
  ``supporting_concept`` 的标签。skill 与未确认标签不参与，避免把「解题
  技巧」当成年级，也避免模型草稿把整片题误判成超纲。
- 节点年级以 ``shanghai_chapter_mapping.json``（沪教版/上海新教改章节）为准，
  映射缺失时才退回 ``math_8a_`` / ``math_9b_`` 这类节点 id 前缀。
- 来源卷名明确写着更高年级（``23-24九年级下·吉林长春``）时同样剔除：综合探究
  题的概念标签常只落到七下/八上，只看标签会把九下卷子里的题漏进来。
- 没有 K12 标签、来源也没写年级的题目无法判断年级，保持不剔除；讲义侧会在
  warning 里说明。

``八年级`` 这类不写学期的写法按整学年处理（8.5），与讲义
``handout.db.grade_level`` 保持一致。
"""

from __future__ import annotations

import re

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from mathbank.database import Question, QuestionK12Label
from mathbank.k12_shanghai_mapping import mapping_for_k12_node


def grade_book_text(grade, semester) -> str:
    """(6, "上") → 「六年级上册」，与 K12 章节映射的 ``grade`` 字段同一写法。

    读不出年级时返回空串（调用方据此判断「没有年级证据」）。
    """

    try:
        number = int(grade)
    except (TypeError, ValueError):
        return ""
    numeral = _NUMERAL_BY_NUMBER.get(number)
    if not numeral:
        return ""
    return f"{numeral}年级{'下册' if str(semester) == '下' else '上册'}"


GRADE_NUMERALS = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
                  "六": 6, "七": 7, "八": 8, "九": 9}
_NUMERAL_BY_NUMBER = {value: key for key, value in GRADE_NUMERALS.items()}
GRADE_ROLES = ("primary_concept", "supporting_concept")
UNLIMITED_WORDS = {"不限", "不限年级", "全部", "全年级", "any", "all"}

# 题目来源卷名里明确写出的年级：23-24九年级下·吉林长春、24-25八年级上·上海浦东新。
# 只认这一种「几年级 + 上/下」的写法；「2024·上海徐汇·三模」「专题22.4 勾股定理」
# 这类没有年级的来源不参与判断。
_SOURCE_GRADE_RE = re.compile(
    r"(?:预初|预备年级|初中预备年级)"
    r"|初(?:中)?(?P<middle>[一二三123])"
    r"|(?P<num>[一二三四五六七八九1-9])\s*年级"
)

def grade_level(text: str) -> float | None:
    """把「八年级上册 / 初二上 / 预初」换算成可比较的数值：x.0=上，x.5=下。"""

    value = str(text or "").strip()
    if not value or value.lower() in UNLIMITED_WORDS:
        return None
    if "预初" in value or "预备年级" in value:
        return 6.0 if "上" in value and "下" not in value else 6.5
    match = re.search(r"初(?:中)?([一二三1-3])", value)
    if match:
        token = match.group(1)
        grade = int(token) if token.isdigit() else GRADE_NUMERALS[token]
        grade += 6
    else:
        match = re.search(r"([一二三四五六七八九1-9])\s*年级", value)
        if not match:
            shorthand = re.fullmatch(r"([一二三四五六七八九1-9])\s*([上下])", value)
            if not shorthand:
                return None
            token, term = shorthand.group(1), shorthand.group(2)
            level = int(token) if token.isdigit() else GRADE_NUMERALS[token]
            return float(level) if term == "上" else level + 0.5
        token = match.group(1)
        grade = int(token) if token.isdigit() else GRADE_NUMERALS[token]
    if "下册" in value or "下学期" in value:
        return grade + 0.5
    if "上册" in value or "上学期" in value or value.endswith("上"):
        return float(grade)
    return grade + 0.5


def grade_text(level: float | None) -> str:
    """8.0 → 八年级上册；8.5 → 八年级下册。"""

    if level is None:
        return ""
    base = int(level)
    numeral = {value: key for key, value in GRADE_NUMERALS.items()}.get(base, str(base))
    return f"{numeral}年级{'下册' if level > base else '上册'}"


def node_grade(node_id: str) -> float | None:
    """知识点节点年级：沪教章节映射优先，映射缺失才退回节点 id 前缀。"""

    mapping = mapping_for_k12_node(node_id) or {}
    level = grade_level(str(mapping.get("grade") or ""))
    if level is not None:
        return level
    match = re.match(r"math_(\d)([ab])_", str(node_id or ""))
    if not match:
        return None
    return int(match.group(1)) + (0.5 if match.group(2).lower() == "b" else 0.0)


def label_node_ids(db: Session) -> tuple[str, ...]:
    """题库里出现过的 K12 标签节点 id（带版本哈希后缀）。

    生产库只有几百个不同节点，这个去重查询在毫秒级；不做进程内缓存，
    K12 复核刚确认的标签下一次检索就能生效。
    """

    return tuple(
        row[0]
        for row in db.query(QuestionK12Label.node_id)
        .filter(QuestionK12Label.status == "confirmed")
        .distinct()
        .all()
        if row and row[0]
    )


def above_grade_node_ids(db: Session, grade: str) -> list[str]:
    """高于该年级上限的标签节点 id（版本化 id 原样返回，可直接进 SQL IN）。"""

    level = grade_level(grade)
    if level is None:
        return []
    return [
        node_id for node_id in label_node_ids(db)
        if (node_grade(node_id) or 0.0) > level + 1e-9
    ]


def source_grade_level(text: str) -> float | None:
    """从题目来源的卷名里读出它出自哪一册；读不出返回 None。

    与讲义侧 ``handout.db.source_grade_level`` 同一口径：只认明确写了年级的来源，
    同一来源有多个年级取最高的一册（宁可多剔除）。
    """

    value = str(text or "")
    if not value:
        return None
    level: float | None = None
    for match in _SOURCE_GRADE_RE.finditer(value):
        if match.group("middle"):
            token = match.group("middle")
            grade = (int(token) if token.isdigit() else GRADE_NUMERALS[token]) + 6
        elif match.group("num"):
            token = match.group("num")
            grade = int(token) if token.isdigit() else GRADE_NUMERALS[token]
        else:
            grade = 6
        tail = value[match.end():match.end() + 6]
        candidate = grade + 0.5 if re.match(r"\s*下", tail) else float(grade)
        if level is None or candidate > level:
            level = candidate
    return level


def above_grade_source_keywords(grade: str) -> list[str]:
    """来源里出现这些词就说明卷子年级高于上限（用于 SQL LIKE 粗筛）。

    只生成中文数字写法：来源里的数字多半是学年（2023下、24-25），
    用「3下」「9下」这类纯数字词会把学年误伤。
    """

    level = grade_level(grade)
    if level is None:
        return []
    numerals = {value: key for key, value in GRADE_NUMERALS.items()}
    keywords: list[str] = []
    for grade_no in range(1, 10):
        numeral = numerals.get(grade_no, str(grade_no))
        above_upper = grade_no + 0.0 > level + 1e-9
        above_lower = grade_no + 0.5 > level + 1e-9
        if not above_upper and not above_lower:
            continue
        if above_upper and above_lower:
            # 整年都在上限之上（八上看九年级）：只写「九年级」也要剔除，顺便覆盖上/下册
            keywords.append(f"{numeral}年级")
            if 7 <= grade_no <= 9:
                keywords.append(f"初{numerals[grade_no - 6]}")
            continue
        term = "上" if above_upper else "下"
        keywords.append(f"{numeral}年级{term}")
        keywords.append(f"{numeral}{term}")
        if 7 <= grade_no <= 9:
            keywords.append(f"初{numerals[grade_no - 6]}{term}")
    seen: set[str] = set()
    ordered: list[str] = []
    for keyword in keywords:
        if keyword in seen:
            continue
        seen.add(keyword)
        ordered.append(keyword)
    return ordered


def apply_grade_ceiling(query, db: Session, grade: str):
    """只保留「主/辅概念都不高于该年级」的题目。

    两条证据都高于上限才剔除：

    1. 已确认的主/辅概念标签经沪教章节映射后的年级高于上限；
    2. 题目来源卷名明确写着更高年级（如「23-24九年级下·…」）。

    第 2 条是给综合探究题兜底的：它们的标签常常只落到全等 / 勾股 / 等边
    （七下或八上），只看标签会把九下卷子里的题整题漏进来。没有任何年级线索
    的题（无标签、来源没写年级）无法判断年级，保持可见；覆盖这三处入口时
    界面提示要写清楚这一点。
    """

    above = above_grade_node_ids(db, grade)
    if above:
        blocked = (
            db.query(QuestionK12Label.question_id)
            .filter(
                QuestionK12Label.status == "confirmed",
                QuestionK12Label.label_role.in_(GRADE_ROLES),
                QuestionK12Label.node_id.in_(above),
            )
        )
        query = query.filter(~Question.id.in_(blocked))
    keywords = above_grade_source_keywords(grade)
    if keywords:
        source_text = func.coalesce(Question.source, "")
        query = query.filter(
            ~or_(*[source_text.like(f"%{keyword}%") for keyword in keywords])
        )
    return query


def apply_progress_ceiling(query, db: Session, progress: dict | None):
    """按「学到第几章」在年级上限之上再收一道章节上限。

    ``progress`` 是 ``mathbank.learning_progress`` 的进度对象；为 None 时原样返回
    （调用方不必判断）。口径与 ``written_homework.grade_blocked_question_ids``
    完全一致，两处任一处改动都必须同步：

    - 知识点所在册低于进度册 → 已学，不剔除；
    - 等于进度册 → 章号 > 上限的剔除（无章号的兜底节点也剔除）；
    - 高于进度册 → 剔除。
    """

    if not isinstance(progress, dict):
        return query
    try:
        grade_number = int(progress.get("grade") or 0)
        ceiling_no = int(progress.get("chapter_no") or 0)
    except (TypeError, ValueError):
        return query
    if grade_number <= 0 or ceiling_no <= 0:
        return query
    semester = "下" if str(progress.get("semester")) == "下" else "上"
    ceiling_level = grade_level(grade_book_text(grade_number, semester))
    if ceiling_level is None:
        return query
    blocked_nodes = [
        node_id for node_id in label_node_ids(db)
        if (node_grade(node_id) or 0.0) > ceiling_level + 1e-9
        or _chapter_blocked(node_id, grade_number, semester, ceiling_no)
    ]
    if not blocked_nodes:
        return query
    blocked = (
        db.query(QuestionK12Label.question_id)
        .filter(
            QuestionK12Label.status == "confirmed",
            QuestionK12Label.label_role.in_(GRADE_ROLES),
            QuestionK12Label.node_id.in_(blocked_nodes),
        )
    )
    return query.filter(~Question.id.in_(blocked))


def _chapter_blocked(node_id: str, grade_number: int, semester: str, ceiling_no: int) -> bool:
    """该知识点是否在「本册章号上限之后」；册次不一致时按更高/更低处理。"""

    mapping = mapping_for_k12_node(node_id) or {}
    try:
        chapter_no = int(mapping.get("chapter_number"))
    except (TypeError, ValueError):
        chapter_no = None
    book = str(mapping.get("grade") or "")
    if not book:
        return False
    if book != grade_book_text(grade_number, semester):
        # 册次不同时，上面 ``node_grade > ceiling_level`` 已处理「更高册」；
        # 同一册但章号缺失的兜底节点在这里剔除。
        return False
    return chapter_no is None or chapter_no > ceiling_no


def normalize_grade(value: str | None) -> str:
    """把请求里的年级规范成「八年级上册」这类写法；不限返回空串。"""

    text = str(value or "").strip()
    if not text or text.lower() in UNLIMITED_WORDS:
        return ""
    level = grade_level(text)
    if level is None:
        raise ValueError(f"年级格式无法识别：{text}")
    return grade_text(level)
