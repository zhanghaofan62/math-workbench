"""Conservative normalization for Markdown display-math delimiters.

Some imported questions use ``$$...$$`` around a number or variable inside a
normal sentence. KaTeX correctly treats that syntax as display math, but the
result is an unwanted full-width line for every small expression. This module
only changes single-line display blocks that are embedded in surrounding text;
standalone and multi-line display blocks remain byte-for-byte unchanged.
"""

from __future__ import annotations


def _is_escaped(value: str, index: int) -> bool:
    """Return whether the character at *index* is preceded by odd backslashes."""

    backslashes = 0
    cursor = index - 1
    while cursor >= 0 and value[cursor] == "\\":
        backslashes += 1
        cursor -= 1
    return bool(backslashes % 2)


def _find_unescaped(value: str, needle: str, start: int) -> int:
    cursor = max(0, start)
    while True:
        found = value.find(needle, cursor)
        if found < 0:
            return found
        adjacent_dollar = needle == "$$" and (
            (found > 0 and value[found - 1] == "$")
            or (found + 2 < len(value) and value[found + 2] == "$")
        )
        if not _is_escaped(value, found) and not adjacent_dollar:
            return found
        cursor = found + len(needle)


def _line_start(value: str, index: int) -> int:
    return max(value.rfind("\n", 0, index), value.rfind("\r", 0, index)) + 1


def _line_end(value: str, index: int) -> int:
    candidates = [position for position in (value.find("\n", index), value.find("\r", index)) if position >= 0]
    return min(candidates) if candidates else len(value)


def normalize_inline_display_math(text: str) -> tuple[str, int]:
    """Convert embedded single-line ``$$...$$`` blocks to ``$...$``.

    The return value contains the normalized text and the number of converted
    blocks. Escaped dollar signs and unclosed blocks are left untouched.
    """

    if not isinstance(text, str) or not text:
        return text or "", 0

    pieces: list[str] = []
    last_char = ""

    def emit(value: str) -> None:
        nonlocal last_char
        if value:
            pieces.append(value)
            last_char = value[-1]

    cursor = 0
    replacements = 0
    while cursor < len(text):
        opening = _find_unescaped(text, "$$", cursor)
        if opening < 0:
            emit(text[cursor:])
            break

        closing = _find_unescaped(text, "$$", opening + 2)
        if closing < 0:
            emit(text[cursor:])
            break

        body = text[opening + 2 : closing]
        single_line = "\n" not in body and "\r" not in body
        contains_single_dollar = any(
            char == "$" and not _is_escaped(body, index)
            for index, char in enumerate(body)
        )
        line_start = _line_start(text, opening)
        line_end = _line_end(text, closing + 2)
        standalone = (
            not text[line_start:opening].strip()
            and not text[closing + 2 : line_end].strip()
        )

        emit(text[cursor:opening])
        if contains_single_dollar:
            emit(text[opening:])
            break
        if single_line and not standalone:
            if last_char == "$":
                emit(" ")
            emit("$")
            emit(body)
            emit("$")
            replacements += 1
        else:
            emit(text[opening : closing + 2])
        cursor = closing + 2

    return "".join(pieces), replacements


def normalize_question_math_fields(
    content: str, answer_markdown: str
) -> tuple[str, str, int]:
    """Normalize both persisted question text fields and report conversions."""

    normalized_content, content_count = normalize_inline_display_math(content)
    normalized_answer, answer_count = normalize_inline_display_math(answer_markdown)
    return normalized_content, normalized_answer, content_count + answer_count
