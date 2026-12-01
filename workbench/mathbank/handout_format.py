"""昂立讲义 PDF 版式规则：确定性识别、清洗与星级映射（纯函数，不写库）。

讲义（昂立机构讲义）每份文档都带同一套固定版式，这些元素可以让识别结果
从"靠模型猜"变成"按规则算"：

* 讲次标题：``第 N 讲 <标题>``
* 学习目标 / 课堂引入 / 知识梳理 / 知识概括 / 知识点一、 / 例题分析 等小节横幅
* 题目边界：``【例 N】``、``【变式 N】``、``【练习 N】``、``【习题 N】``
* 难度：``【难度】★``——讲义只有三档（★容易 / ★★中等 / ★★★较难）
* 教师版答案：``【答案】`` / ``【解析】``（红字），归属紧邻的上一题
* 页脚 ``第 N 页 共 M 页`` 与斜向水印 ``zhanghaofan2026-11-18 09:53:54``

本模块只做字符串层面的确定性处理：星级→难度、题号剥离、噪声清理、
按题边界切块（避免长文档单次调用被截断）、以及"标题数 vs 拆出题数"自检。
它不访问数据库、不调用模型，方便单测。
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Sequence


# 讲义只有三档难度：1★容易、2★中等、3★较难。
# 映射直接写题库五档 difficulty（level_1 容易 / level_3 中等 / level_4 较难）。
STAR_TO_DIFFICULTY = {1: "level_1", 2: "level_3", 3: "level_4"}
STAR_LABELS = {1: "容易", 2: "中等", 3: "较难"}
MAX_HANDOUT_STARS = 3

QUESTION_KINDS = ("例", "变式", "练习", "习题")

# 题目边界标题：【例 1】/【例1】/[例 1]/【变式】【练习 3】等。
QUESTION_HEADING_RE = re.compile(
    r"[【\[]\s*(例|变式|练习|习题)\s*([0-9]{1,3})?\s*[】\]]"
)

# 题干开头的题号前缀，拆题后要剥离（题号只作为审核页上的序列信息）。
SERIAL_PREFIX_RE = re.compile(
    r"^\s*(?:[【\[]\s*(例|变式|练习|习题)\s*([0-9]{1,3})?\s*[】\]]"
    r"|(例|变式|练习|习题)\s*([0-9]{1,3})[．.、]?)\s*"
)

# 难度行：【难度】★★ / [难度] ★ / 【难度】三颗星。整行不进题干。
DIFFICULTY_LINE_RE = re.compile(
    r"[【\[]\s*难度\s*[】\]]\s*([★☆✦✧♦]+|[一二三四五]\s*颗?\s*星|无)?"
)

# 斜向水印：拼音/英文 + 完整日期 + 时间，可能被 OCR 黏进正文。
WATERMARK_RE = re.compile(
    r"[A-Za-z][A-Za-z0-9_.\-]{2,}\s*20\d{2}[-/.年]\s*\d{1,2}[-/.月]\s*\d{1,2}\s*日?"
    r"\s*\d{1,2}[:：]\d{2}(?:[:：]\d{2})?"
)
# 页脚「第 N 页 共 M 页」；单独成行的裸页码会另判。
FOOTER_RE = re.compile(r"第\s*[0-9]{1,4}\s*页\s*共\s*[0-9]{1,4}\s*页")
BARE_PAGE_NUMBER_RE = re.compile(r"^\s*[-—–]?\s*[0-9]{1,4}\s*[-—–]?\s*$", re.MULTILINE)

# 讲义小节横幅：这些不是题目边界。
SECTION_TITLES = (
    "学习目标", "课堂引入", "知识梳理", "知识概括", "例题分析", "变式训练",
    "能力提升", "课堂小结", "课后作业", "巩固练习", "方法总结", "知识精讲",
)
SECTION_TITLE_RE = re.compile(
    r"^[\s\-–—【\[]*(?:" + "|".join(SECTION_TITLES) + r")[\s\-–—】\]]*$"
)
KNOWLEDGE_POINT_RE = re.compile(r"知\s*识\s*点\s*[一二三四五六七八九十0-9]+")


def parse_handout_stars(value: Any) -> int | None:
    """把 ``★``/``★★``/``三颗星`` 解析成星数；无法确认时返回 None（不猜）。"""

    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 1 <= value <= MAX_HANDOUT_STARS else value
    text = str(value or "").strip()
    if not text:
        return None
    filled = text.count("★")
    if filled:
        return filled
    match = re.search(r"([一二三四五])\s*颗?\s*星", text)
    if match:
        table = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5}
        return table[match.group(1)]
    if text.isdigit():
        return int(text)
    return None


def stars_to_difficulty(stars: int | None) -> str | None:
    """星级 → 题库五档难度；超过讲义三档的返回 None（留人工核对，不硬猜）。"""

    if not isinstance(stars, int):
        return None
    return STAR_TO_DIFFICULTY.get(stars)


def clean_page_noise(text: str) -> str:
    """清除水印、页脚与裸页码，保留正文与公式。"""

    if not text:
        return ""
    cleaned = WATERMARK_RE.sub("", text)
    cleaned = FOOTER_RE.sub("", cleaned)
    lines = []
    for line in cleaned.splitlines():
        if BARE_PAGE_NUMBER_RE.fullmatch(line):
            continue
        if SECTION_TITLE_RE.fullmatch(line):
            continue
        lines.append(line)
    cleaned = "\n".join(lines)
    # 清理删除后留下的多余空格与空行（不触碰数学定界符）。
    cleaned = re.sub(r"[ \t]+\n", "\n", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def extract_serial(text: str) -> tuple[str | None, str]:
    """剥离题干开头的题号标题，返回 ``(序列标签, 余下题干)``。"""

    if not text:
        return None, text or ""
    match = SERIAL_PREFIX_RE.match(text)
    if not match:
        return None, text
    kind = match.group(1) or match.group(3) or ""
    number = match.group(2) or match.group(4) or ""
    label = f"{kind}{number}" if number else kind
    return label, text[match.end():]


def extract_difficulty_line(text: str) -> tuple[int | None, str]:
    """从正文中取出 ``【难度】★★`` 行并移除，返回 ``(星数, 余下正文)``。"""

    if not text:
        return None, text or ""
    stars: int | None = None
    match = DIFFICULTY_LINE_RE.search(text)
    if match:
        stars = parse_handout_stars(match.group(1) or "")
        # 整行移除：包括同一行的前后空白。
        text = DIFFICULTY_LINE_RE.sub("", text, count=1)
        text = re.sub(r"[ \t]{2,}", " ", text)
    return stars, text.strip()


def count_question_headings(text: str) -> list[dict[str, Any]]:
    """按出现顺序列出题号标题（同一 ``例1`` 只计一次，防止页眉页脚重复）。"""

    seen: set[str] = set()
    headings: list[dict[str, Any]] = []
    for match in QUESTION_HEADING_RE.finditer(str(text or "")):
        kind = match.group(1)
        number = match.group(2) or ""
        key = f"{kind}{number}"
        if key in seen:
            continue
        seen.add(key)
        headings.append({"kind": kind, "number": number, "label": key})
    return headings


def handout_signals(text: str) -> dict[str, Any]:
    """判断这是不是昂立讲义，并给出可解释的证据。"""

    source = str(text or "")
    headings = count_question_headings(source)
    markers = {
        "lecture_title": bool(re.search(r"第\s*[0-9一二三四五六七八九十]{1,4}\s*讲", source)),
        "learning_goals": "学习目标" in source,
        "section_banner": any(title in source for title in ("课堂引入", "知识梳理", "例题分析")),
        "difficulty_star": bool(DIFFICULTY_LINE_RE.search(source)),
        "answer_blocks": "【答案】" in source or "[答案]" in source,
    }
    score = sum(1 for value in markers.values() if value)
    is_handout = score >= 3 and len(headings) >= 2
    kind_counts: dict[str, int] = {}
    for heading in headings:
        kind_counts[heading["kind"]] = kind_counts.get(heading["kind"], 0) + 1
    return {
        "is_handout": is_handout,
        "score": score,
        "markers": markers,
        "headings": headings,
        "heading_count": len(headings),
        "heading_kinds": kind_counts,
        "notes": sorted(name for name, value in markers.items() if value),
    }


def unwrap_choices_delimiters(text: str) -> str:
    """去掉包在 choices 环境外面的 ``$$``。

    OCR/模型有时输出 ``$$\n\begin{choices}...\end{choices}\n$$``，整块被当成
    数学公式，KaTeX 不认识 ``choices`` 环境，于是整段选项以红字解析错误的形式
    印在审核页上（实测两份讲义各有 5–6 处）。choices 是排版环境不是公式，剥掉
    紧贴它的美元符号即可，正文数学不受影响。
    """

    if not text or "choices" not in text:
        return text
    cleaned = re.sub(r"\$\$\s*(\\begin\{choices\})", r"\1", text)
    cleaned = re.sub(r"(\\end\{choices\})\s*\$\$", r"\1", cleaned)
    return cleaned


def normalize_question(question: dict) -> dict[str, Any]:
    """清洗一道题：噪声、题号、难度星级 → 难度；返回该题的改动记录。"""

    changes: list[str] = []
    content = str(question.get("content") or "")
    answer = str(question.get("answer_markdown") or "")

    cleaned_content = unwrap_choices_delimiters(clean_page_noise(content))
    if cleaned_content != content:
        changes.append("noise_removed")
    cleaned_answer = unwrap_choices_delimiters(FOOTER_RE.sub("", WATERMARK_RE.sub("", answer)))
    if cleaned_answer != answer:
        changes.append("answer_noise_removed")

    stars = parse_handout_stars(question.get("handout_stars"))
    if stars is None:
        line_stars, cleaned_content = extract_difficulty_line(cleaned_content)
        stars = line_stars
        if line_stars:
            changes.append("difficulty_line_removed")
    else:
        _, cleaned_content = extract_difficulty_line(cleaned_content)
    # 模型偶尔会把【难度】写进解析里，一并清掉。
    if DIFFICULTY_LINE_RE.search(cleaned_answer):
        cleaned_answer = DIFFICULTY_LINE_RE.sub("", cleaned_answer, count=1).strip()
        changes.append("answer_difficulty_line_removed")

    serial, body = extract_serial(cleaned_content)
    if serial:
        cleaned_content = body
        question["handout_serial"] = serial
        changes.append("serial_stripped")

    question["content"] = cleaned_content.strip()
    question["answer_markdown"] = cleaned_answer.strip()

    if stars is not None:
        question["handout_stars"] = stars
        difficulty = stars_to_difficulty(stars)
        if difficulty:
            previous = question.get("difficulty")
            question["difficulty"] = difficulty
            question["difficulty_source"] = "handout_stars"
            if previous and previous != difficulty:
                changes.append("difficulty_overridden")
        else:
            question["handout_stars_over_limit"] = True
            changes.append("difficulty_stars_over_limit")
    return {"changes": changes, "stars": stars, "serial": serial}


def normalize_questions(questions: Iterable[dict]) -> dict[str, Any]:
    """批量清洗拆分结果，返回审核页/任务日志都要的统计。"""

    items = list(questions or [])
    stars_applied = 0
    stars_missing = 0
    stars_over_limit = 0
    serials = 0
    noise_removed = 0
    for question in items:
        if not isinstance(question, dict):
            continue
        report = normalize_question(question)
        changes = report["changes"]
        if "noise_removed" in changes or "answer_noise_removed" in changes:
            noise_removed += 1
        if "serial_stripped" in changes:
            serials += 1
        if report["stars"] is None:
            stars_missing += 1
        elif question.get("handout_stars_over_limit"):
            stars_over_limit += 1
        else:
            stars_applied += 1
    return {
        "question_count": len(items),
        "stars_applied": stars_applied,
        "stars_missing": stars_missing,
        "stars_over_limit": stars_over_limit,
        "serials_stripped": serials,
        "noise_removed": noise_removed,
    }


def count_difficulty_markers(text: str) -> int:
    """统计 ``【难度】`` 出现次数。

    教师版讲义**每道题恰好一条**【难度】行（例 N、敏学思途 1.、变式……都一样），
    所以它比「题号标题」更可靠：份内题号体系常混用，只有这一条是全文档统一的
    题目分隔标记。
    """

    return len(re.findall(r"[【\[]\s*难度\s*[】\]]", str(text or "")))


def verify_question_count(text: str, questions: Sequence[dict]) -> dict[str, Any]:
    """自检：原文可数的题目标记 vs 实际拆出题数，供审核页提示漏题/多题。

    优先用【难度】标记数（全文档每題一条）；没有该标记时退回题号标题数，并把
    依据写进 ``basis``，审核页据此说明这个对比可不可信。
    """

    items = [item for item in (questions or []) if isinstance(item, dict)]
    actual = len(items)
    difficulty_markers = count_difficulty_markers(text)
    headings = count_question_headings(text)
    if difficulty_markers:
        basis = "difficulty_markers"
        expected = difficulty_markers
    elif headings:
        basis = "question_headings"
        expected = len(headings)
    else:
        basis = "unavailable"
        expected = None

    serials = [
        str(item.get("handout_serial") or "")
        for item in items
        if str(item.get("handout_serial") or "")
    ]
    # 同一前缀（例N / 练习N）的序号缺号 ⇒ 明确漏题。
    gaps: list[str] = []
    grouped: dict[str, list[int]] = {}
    for serial in serials:
        match = re.fullmatch(r"(例|练习|习题|变式)\s*([0-9]{1,3})", serial)
        if match:
            grouped.setdefault(match.group(1), []).append(int(match.group(2)))
    for kind, numbers in grouped.items():
        numbers = sorted(set(numbers))
        if not numbers:
            continue
        for expected_number in range(numbers[0], numbers[-1] + 1):
            if expected_number not in numbers:
                gaps.append(f"{kind}{expected_number}")

    return {
        "basis": basis,
        "expected_questions": expected,
        "parsed_questions": actual,
        "difference": (actual - expected) if expected is not None else None,
        "difficulty_markers": difficulty_markers,
        "example_headings": len(headings),
        "serial_count": len(serials),
        "missing_serials": gaps[:50],
        "matched_labels": len(serials),
    }


def plan_page_chunks(
    page_texts: Sequence[str],
    *,
    max_chars: int = 16000,
    min_chars: int = 9000,
) -> list[list[int]]:
    """把按页的 OCR 文本切成长度可控的块，优先在某道题的标题前断开。

    长讲义（40 页以上）整篇一次调用容易被截断。按页累积，超过上限时：
    当前页以题号标题开头，或当前块已经足够大，就在该页之前断开；否则把
    这一页纳入后再断，避免把一道题切成两半。
    """

    pages = [str(text or "") for text in page_texts]
    if not pages:
        return []
    if sum(len(page) for page in pages) <= max_chars:
        return [list(range(len(pages)))]

    chunks: list[list[int]] = []
    current: list[int] = []
    current_chars = 0
    for index, page in enumerate(pages):
        page_chars = len(page)
        if current and current_chars + page_chars > max_chars:
            starts_with_heading = bool(QUESTION_HEADING_RE.search(page[:300]))
            if starts_with_heading or current_chars >= min_chars:
                chunks.append(current)
                current, current_chars = [], 0
        current.append(index)
        current_chars += page_chars
    if current:
        chunks.append(current)
    return chunks