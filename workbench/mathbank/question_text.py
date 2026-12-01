"""Small, shared normalizers for question stems."""

from __future__ import annotations

import re


# A leading Arabic question number followed by a list separator is source
# metadata, not part of the problem.  The final check keeps decimal values
# such as ``3.14`` intact.
_QUESTION_SERIAL_PREFIX = re.compile(
    r"^[\s\u3000]*[0-9]{1,3}(?:\.|\uFF0E|\u3001)[ \t\u3000]*(?=\D|$)"
)


def strip_question_serial_prefix(content: str) -> str:
    """Remove one obvious numbered-question prefix from the start of a stem."""

    value = content if isinstance(content, str) else str(content or "")
    return _QUESTION_SERIAL_PREFIX.sub("", value, count=1)


# 2026-11-20 录题规则：四个选项全是图片的选择题不收。
# 学科网 Word 里这类题的选项是四张图（有的连题干也图），入库后题干里只剩空的
# ``\item``，老师看不到选项、组卷与打印也排不出来，因此按规则直接舍弃。
_CHOICE_ENV = re.compile(r"\\begin\{choices\}(.*?)\\end\{choices\}", re.S)
_OPTION_IMAGE = re.compile(
    r"!\[[^\]]*\]\([^)]+\)"            # Markdown 图片
    r"|\\includegraphics(?:\[[^\]]*\])?\s*\{[^}]*\}"  # LaTeX 图片
)
_OPTION_BLANK = re.compile(
    r"\\(?:quad|qquad|hfill|,|;|:|!| )"  # 只表示间距的命令
    r"|\\hspace\*?\s*\{[^}]*\}"
)


def has_image_only_choices(content: str, minimum: int = 4) -> bool:
    """四个（或更多）选项全部只有图片、没有任何文字时返回 True。"""

    match = _CHOICE_ENV.search(content if isinstance(content, str) else "")
    if not match:
        return False
    body = match.group(1)
    items = re.split(r"\\item\b", body)
    if items and not items[0].strip():
        items = items[1:]
    # 空选项恰恰是要识别的情况，不能在这里过滤掉空串。
    if len(items) < max(2, int(minimum)):
        return False
    for item in items:
        text = _OPTION_IMAGE.sub("", item)
        text = _OPTION_BLANK.sub("", text)
        text = re.sub(r"[\s\u3000\u00a0]+", "", text)
        if text:
            return False
    return True
