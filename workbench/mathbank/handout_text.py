# -*- coding: utf-8 -*-
"""题库文本 → 可读文本的统一转换（讲义、备课台共用）。

题库内容来自试卷 OCR/导入，混着 LaTeX 环境与命令：
  \\begin{choices} … \\item … \\end{choices}      选项
  \\begin{tabular}{cc} A & B \\\\ \\hline …       表格
  \\textit{D}、\\textbf{A}、\\fillin              行内命令
这些在网页/Word 里都会原样露出来，所以统一在这里清洗。
数学模式（$…$、$$…$$）内部一律不动。
"""

from __future__ import annotations

import re

CHOICES_RE = re.compile(r"\\begin\{choices\}(.*?)\\end\{choices\}", re.S)
TABULAR_RE = re.compile(r"\\begin\{tabular\}\s*\{[^{}]*\}(.*?)\\end\{tabular\}", re.S)
MATH_SPLIT_RE = re.compile(r"(\$\$.*?\$\$|\$[^$]*\$)", re.S)
TEXT_CMD_RE = re.compile(
    r"\\(?:textit|textbf|textrm|textsf|texttt|text|mathrm|mathit|mathbf|mathsf|underline|emph)"
    r"\s*\{([^{}]*)\}"
)
MULTI_CELL_RE = re.compile(r"\\(?:multicolumn|multirow)\s*\{[^{}]*\}\s*\{[^{}]*\}\s*\{([^{}]*)\}")
FLOAT_RE = re.compile(r"\\begin\{(?:table|figure)\}\[?[^\]]*\]?(.*?)\\end\{(?:table|figure)\}", re.S)
LONE_ENV_RE = re.compile(r"\\(?:begin|end)\{[^{}]*\}")
# $_{1}$ / $^{2}$ 这种空底数上下标：把前面那个字母数字拉进数学模式，
# 否则 Word 会排成孤立的上下标，看起来像错位乱码。
# 「log$_{2}$」这种以 o 开头的单词下标（g 会被拉成斜体）保持原样。
EMPTY_SCRIPT_RE = re.compile(r"(?<![oO])([A-Za-z0-9])\$([_^])\{")
# 上一步会造出 $A_{1}$$B_{1}$ 这种相邻公式，pandoc 会把「$$」当行间公式，合并回一个公式
ADJACENT_MATH_RE = re.compile(r"\}\$\$(?=[A-Za-z0-9])")

SYMBOLS = {
    "\\because": "∵",
    "\\therefore": "∴",
    "\\angle": "∠",
    "\\triangle": "△",
    "\\perp": "⊥",
    "\\parallel": "∥",
    "\\circ": "°",
    "\\times": "×",
    "\\div": "÷",
    "\\cdot": "·",
    "\\neq": "≠",
    "\\leq": "≤",
    "\\le": "≤",
    "\\geq": "≥",
    "\\ge": "≥",
    "\\approx": "≈",
    "\\pm": "±",
    "\\infty": "∞",
    "\\degree": "°",
}


def _display_width(text: str) -> int:
    """粗略显示宽度：汉字算 2，其余算 1，公式按原字符数的一半估。"""
    stripped = MATH_SPLIT_RE.sub(lambda match: "x" * max(2, len(match.group(0)) // 2), text or "")
    return sum(2 if ord(char) > 0x2E80 else 1 for char in stripped)


OPTION_LINE_LIMIT = 70
OPTION_MARK_RE = re.compile(r"(?:^|\s)([A-D])\s*([．.、])\s*")


def layout_option_line(stem: str, segments: list) -> str:
    """选项排版：短选项压成一行，长选项一行一个（独立段落），避免挤在一起读不出。

    讲义正文是单栏 A4，四个长选项排在一行会跨行折断，学生找不到 B、C 的边界。
    """
    segments = [segment.strip() for segment in segments if segment and segment.strip()]
    if not segments:
        return stem.strip()
    total = _display_width(stem) + sum(_display_width(segment) + 2 for segment in segments)
    if total <= OPTION_LINE_LIMIT:
        joined = "  ".join(segments)
        return f"{stem.rstrip()}  {joined}".strip() if stem.strip() else joined
    head = f"{stem.rstrip()}\n\n" if stem.strip() else ""
    return head + "\n\n".join(segments)


def split_inline_options(text: str) -> str:
    """把「…（ ） A．… B．… C．… D．…」这种一整行的选项拆成选项行。"""
    if not text or not OPTION_MARK_RE.search(text):
        return text
    lines = []
    for line in text.split("\n"):
        marks = list(OPTION_MARK_RE.finditer(line))
        letters = [mark.group(1) for mark in marks]
        expected = [chr(ord("A") + index) for index in range(len(letters))]
        if len(marks) < 2 or letters != expected:
            lines.append(line)
            continue
        segments = []
        for index, mark in enumerate(marks):
            end = marks[index + 1].start() if index + 1 < len(marks) else len(line)
            segments.append(f"{mark.group(1)}{mark.group(2)}{line[mark.end():end].strip()}")
        lines.append(layout_option_line(line[:marks[0].start()], segments))
    return "\n".join(lines)


def expand_choices(text: str) -> str:
    """\\begin{choices}\\item A\\item B… → A. … / B. …"""
    if not text or "\\begin{choices}" not in text:
        return text

    def replace(match):
        items = [item.strip() for item in re.split(r"\\item\b", match.group(1)) if item.strip()]
        letters = "ABCDEFGH"
        lines = []
        for index, item in enumerate(items[:8]):
            item = re.sub(r"^[A-H][.．、]\s*", "", item)
            lines.append(f"{letters[index]}. {item}")
        return layout_option_line("", lines)

    return CHOICES_RE.sub(replace, text)


def convert_tabular(text: str) -> str:
    """简单 tabular → Markdown 表格；复杂表格退化成用 ｜ 分隔的纯文本。"""
    if not text or "\\begin{tabular}" not in text:
        return text

    def replace(match):
        body = match.group(1)
        rows = []
        for raw_row in re.split(r"\\\\", body):
            row = raw_row.replace("\\hline", "").strip()
            if not row:
                continue
            row = MULTI_CELL_RE.sub(r"\1", row)
            cells = [cell.strip() for cell in row.split("&")]
            if any(cells):
                rows.append(cells)
        if not rows:
            return ""
        width = max(len(row) for row in rows)
        rows = [row + [""] * (width - len(row)) for row in rows]
        lines = ["| " + " | ".join(rows[0]) + " |", "| " + " | ".join(["---"] * width) + " |"]
        for row in rows[1:]:
            lines.append("| " + " | ".join(row) + " |")
        return "\n" + "\n".join(lines) + "\n"

    return TABULAR_RE.sub(replace, text)


def _sanitize_plain(segment: str) -> str:
    if not segment:
        return segment
    segment = FLOAT_RE.sub(r"\1", segment)
    segment = MULTI_CELL_RE.sub(r"\1", segment)
    previous = None
    while previous != segment:          # 处理嵌套的 \textit{\textbf{X}}
        previous = segment
        segment = TEXT_CMD_RE.sub(r"\1", segment)
    for command, symbol in SYMBOLS.items():
        segment = segment.replace(command, symbol)
    segment = re.sub(r"\\q?quad\b", "　", segment)
    segment = re.sub(r"\\ldots|\\cdots|\\dots", "…", segment)
    segment = re.sub(r"\\hfill\b", "　", segment)
    segment = re.sub(r"\\cline\s*\{[^{}]*\}", "", segment)
    segment = LONE_ENV_RE.sub("", segment)
    segment = re.sub(r"\\item\b", "\n", segment)
    segment = segment.replace("\\hline", "")
    segment = segment.replace("\\\\", "\n")
    segment = re.sub(r"\\([%&_#])", r"\1", segment)
    return segment


def sanitize_plain_text(text: str) -> str:
    """数学模式之外的 LaTeX 命令统一降级成可读文本；$…$ 内部原样保留。"""
    if not text:
        return text
    parts = MATH_SPLIT_RE.split(text)
    for index in range(0, len(parts), 2):      # 偶数下标是数学模式之外
        parts[index] = _sanitize_plain(parts[index])
    return "".join(parts)


# 网页题卡（static/js/question-render.js）自己认识并会排版的 LaTeX 环境：
# tabular 排成表格、choices 排成选项栅格、itemize/enumerate 排成列表。
# 这些块在网页文本清洗时必须原样保留，否则 begin/end 会被当普通命令剥掉、
# 行分隔 \\ 会被换成换行，表格就退化成一行竖线（2026-11-27 老师反馈的备课台表格）。
# 只保护渲染器真正认识的环境；longtable / tblr 这类它排不了，仍旧剥成纯文字。
WEB_STRUCTURE_RE = re.compile(
    r"\\begin\{(tabular\*?|choices|itemize|enumerate|center)\}"
    r"[\s\S]*?\\end\{\1\}"
)


def sanitize_plain_text_keep_environments(text: str) -> str:
    """同 sanitize_plain_text，但先整体保护网页渲染器要用的 LaTeX 环境。"""
    if not text:
        return text
    blocks: list[str] = []

    def stash(match):
        blocks.append(match.group(0))
        return f"\u0000WEBENV{len(blocks) - 1}\u0000"

    stashed = WEB_STRUCTURE_RE.sub(stash, text)
    stashed = sanitize_plain_text(stashed)
    for index, block in enumerate(blocks):
        stashed = stashed.replace(f"\u0000WEBENV{index}\u0000", block)
    return stashed


def prepare_web_content(text: str) -> str:
    """备课台 / 讲义题卡（question-render.js）用的题干：只清洗命令，不破坏结构。

    与 ``prepare_content`` 的唯一区别：**不**把 tabular 摊平成 Markdown 表格、
    **不**把 choices 展开成「A. … B. …」文字。这两件事是给 pandoc/Word 用的；
    网页题卡由渲染器直接排 LaTeX 环境，提前摊平就等于把表格换成一行竖线。
    """
    if not text:
        return text
    text = _repair_math_delimiters(text)
    text = EMPTY_SCRIPT_RE.sub(r"$\1\2{", text)
    text = ADJACENT_MATH_RE.sub("}", text)
    text = re.sub(r"\\fillin(\{[^}]*\})?", "______", text)
    text = split_inline_options(text)
    text = sanitize_plain_text_keep_environments(text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def prepare_content(text: str) -> str:
    """讲义/备课台统一入口：选项、表格、行内命令、空白一起收拾。"""
    if not text:
        return text
    text = _repair_math_delimiters(text)
    text = EMPTY_SCRIPT_RE.sub(r"$\1\2{", text)
    text = ADJACENT_MATH_RE.sub("}", text)
    text = re.sub(r"\\fillin(\{[^}]*\})?", "______", text)
    text = split_inline_options(text)
    text = expand_choices(text)
    text = convert_tabular(text)
    text = sanitize_plain_text(text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _brace_balance(text: str) -> int:
    """数花括号净深度（`\\{` / `\\}` 是转义字符，不算分组）。"""
    depth = 0
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        index += 1
    return depth


def repair_stray_math_brace(text: str) -> str:
    """Normalize math delimiters without altering stored questions."""
    if not text or "$" not in text:
        return text
    parts = MATH_SPLIT_RE.split(text)
    changed = False
    for index in range(1, len(parts), 2):
        segment = parts[index]
        delimiter = "$$" if segment.startswith("$$") else "$"
        body = segment[len(delimiter):len(segment) - len(delimiter)]
        fixed = _drop_stray_math_brace(body)
        if fixed != body:
            parts[index] = delimiter + fixed + delimiter
            changed = True
    return "".join(parts) if changed else text


def _drop_stray_math_brace(body: str) -> str:
    """在一段公式内部找「多出来的 `{`」：只删到括号刚好配平为止，否则原样返回。"""
    if _brace_balance(body) == 0:
        return body
    if body.startswith("{") and _brace_balance(body[1:]) == 0:
        return body[1:]
    # 也有 `y={\\begin{cases}…`、`∴{\\begin{cases}…` 这种 `{` 贴在环境前面的写法。
    candidate = re.sub(r"\{(?=\s*\\begin\{)", "", body)
    if candidate != body and _brace_balance(candidate) == 0:
        return candidate
    return body


def _repair_math_delimiters(text: str) -> str:
    """\\( … \\) 统一成 $…$，并修掉导入时被写坏的几个命令。"""
    text = text.replace("\\(", "$").replace("\\)", "$")
    text = text.replace("\\[", "$$").replace("\\]", "$$")
    text = text.replace("≤ft", "\\left").replace("≥ight", "\\right")
    text = text.replace("\\dim", "\\div")
    text = text.replace("\\lt", "<").replace("\\gt", ">")
    return repair_stray_math_brace(text)


def detail_is_stub(text: str) -> bool:
    """【详解】是不是“（1）略（2）略”这种占位。"""
    if not (text or "").strip():
        return True
    cleaned = re.sub(r"[（(]\s*\d+\s*[)）]\s*略\s*", "", text)
    cleaned = cleaned.replace("略", "").strip(" \u3000\n:：")
    return len(cleaned) < 10


def looks_like_solution(text: str) -> bool:
    """答案框里放的到底是一串答案，还是一整段过程。"""
    body = (text or "").strip()
    if not body:
        return False
    if body.startswith(("证明", "解：", "解:", "证：", "证:")):
        return True
    return "∵" in body or "∴" in body


def strip_stub_parts(text: str) -> str:
    """把“（1）略”这类占位小问从详解里去掉，只留下真有内容的部分。"""
    if not (text or "").strip():
        return text or ""
    cleaned = re.sub(r"[（(]\s*\d+\s*[)）]\s*略[。．.；;，,]?\s*", "", text)
    return cleaned.strip()


INLINE_UPLOAD_RE = re.compile(r"!\[[^\]]*\]\((/static/uploads/[^)]+)\)")


def strip_answer_duplicate_images(content: str, answer_text: str):
    """题干内嵌图里，凡是答案里也用到的同一张图，从题干去掉（答案区会折叠显示）。

    返回 (新题干, 被移走的图片列表)。若去掉后一张图都不剩，则保留第一张，
    避免“如图”类题变成无图题。
    """
    content = content or ""
    answer_names = {
        url.rsplit("/", 1)[-1] for url in INLINE_UPLOAD_RE.findall(answer_text or "")
    }
    if not answer_names:
        return content, []

    removed = []

    def replace(match):
        name = match.group(1).rsplit("/", 1)[-1]
        if name in answer_names:
            removed.append(match.group(1))
            return ""
        return match.group(0)

    new_content = INLINE_UPLOAD_RE.sub(replace, content)
    if not removed:
        return content, []
    if not INLINE_UPLOAD_RE.search(new_content):
        first = INLINE_UPLOAD_RE.search(content).group(0)
        new_content = new_content.rstrip() + "\n\n" + first
        removed.pop(0)
    new_content = re.sub(r"\n{3,}", "\n\n", new_content).strip()
    return new_content, removed
