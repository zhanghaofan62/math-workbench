"""Lossless source-fragment locks for AI-assisted document splitting.

The model still sees each formula in its original sentence.  It returns only a
stable reference, and the server restores the exact source bytes afterwards.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from collections import Counter
from typing import Any


_LOCK_TAG = "mathbank-math"


class ContentLockIntegrityError(ValueError):
    """Raised when a splitting response loses or duplicates protected content."""


@dataclass(frozen=True)
class ContentLock:
    lock_id: str
    original: str
    required: bool = True


def _is_escaped(value: str, index: int) -> bool:
    backslashes = 0
    cursor = index - 1
    while cursor >= 0 and value[cursor] == "\\":
        backslashes += 1
        cursor -= 1
    return backslashes % 2 == 1


def _find_math_end(value: str, start: int, delimiter: str) -> int:
    cursor = start + len(delimiter)
    while cursor < len(value):
        end = value.find(delimiter, cursor)
        if end < 0:
            return -1
        if not _is_escaped(value, end):
            return end + len(delimiter)
        cursor = end + len(delimiter)
    return -1


_MATH_ENVIRONMENTS = (
    "equation", "equation*", "align", "align*", "gather", "gather*",
    "aligned", "alignedat", "gathered", "split", "multline", "multline*",
    "eqnarray", "eqnarray*", "displaymath", "math", "array", "cases",
    "matrix", "pmatrix", "bmatrix", "Bmatrix", "vmatrix", "Vmatrix",
    "smallmatrix",
)


def _next_math_span(source: str, cursor: int) -> tuple[int, int] | None:
    candidates: list[tuple[int, str, str]] = []
    for opening, closing in (("$$", "$$"), ("$", "$"), (r"\(", r"\)"), (r"\[", r"\]")):
        start = source.find(opening, cursor)
        while start >= 0 and _is_escaped(source, start):
            start = source.find(opening, start + len(opening))
        if start >= 0:
            candidates.append((start, opening, closing))
    for environment in _MATH_ENVIRONMENTS:
        opening = rf"\begin{{{environment}}}"
        start = source.find(opening, cursor)
        while start >= 0 and _is_escaped(source, start):
            start = source.find(opening, start + len(opening))
        if start >= 0:
            candidates.append((start, opening, rf"\end{{{environment}}}"))
    if not candidates:
        return None
    start, opening, closing = min(candidates, key=lambda item: (item[0], -len(item[1])))
    end = _find_math_end(source, start, closing)
    if end < 0:
        return None
    return start, end


def lock_visible_math(value: str, scope: str) -> tuple[str, list[ContentLock]]:
    """Wrap common balanced TeX math forms while keeping formulas visible."""
    source = str(value or "")
    safe_scope = re.sub(r"[^A-Za-z0-9_-]", "", str(scope or "DOCX"))[:48] or "DOCX"
    parts: list[str] = []
    locks: list[ContentLock] = []
    cursor = 0
    formula_index = 0

    while cursor < len(source):
        span = _next_math_span(source, cursor)
        if span is None:
            parts.append(source[cursor:])
            break
        start, end = span
        original = source[start:end]
        if not original.strip():
            parts.append(source[cursor:end])
            cursor = end
            continue

        formula_index += 1
        lock_id = f"MBM_{safe_scope}_{formula_index:04d}"
        line_start = source.rfind("\n", 0, start) + 1
        line_prefix = source[line_start:start]
        line_prefix = re.sub(r"\\textbf\s*\{([^{}]*)\}", r"\1", line_prefix)
        heading_probe = re.sub(r"^[\s【\[（(]+", "", line_prefix)
        optional_heading = bool(re.match(
            r"(?:专题|章节|第[0-9一二三四五六七八九十百]+[章节讲]|题型\s*\d+|考点\s*\d+|知识点\s*\d*)",
            heading_probe,
        ))
        parts.append(source[cursor:start])
        optional_attribute = ' required="false"' if optional_heading else ""
        parts.append(
            f'<{_LOCK_TAG} id="{lock_id}"{optional_attribute}>{original}</{_LOCK_TAG}>'
        )
        locks.append(ContentLock(
            lock_id=lock_id,
            original=original,
            required=not optional_heading,
        ))
        cursor = end

    return "".join(parts), locks


def _restore_lock_in_text(value: str, lock: ContentLock) -> tuple[str, int, bool]:
    text = str(value or "")
    token_pattern = re.compile(r"\[\[\s*" + re.escape(lock.lock_id) + r"\s*\]\]")
    tag_pattern = re.compile(
        rf"<{_LOCK_TAG}\b[^>]*\bid\s*=\s*(['\"])"
        + re.escape(lock.lock_id)
        + rf"\1[^>]*>(.*?)</{_LOCK_TAG}\s*>",
        flags=re.DOTALL | re.IGNORECASE,
    )
    # Some models keep the identifier but omit the requested [[...]] wrapper.
    # Do not match IDs inside an HTML attribute or an already wrapped token.
    bare_pattern = re.compile(
        r"(?<![A-Za-z0-9_\-\[\]\"'<>])"
        + re.escape(lock.lock_id)
        + r"(?![A-Za-z0-9_\-\[\]\"'<>])"
    )
    token_matches = list(token_pattern.finditer(text))
    tag_matches = list(tag_pattern.finditer(text))
    bare_matches = list(bare_pattern.finditer(text))
    count = len(token_matches) + len(tag_matches) + len(bare_matches)
    modified = any(match.group(2) != lock.original for match in tag_matches)
    if count == 1:
        if token_matches:
            text = token_pattern.sub(lambda _match: lock.original, text, count=1)
        elif tag_matches:
            text = tag_pattern.sub(lambda _match: lock.original, text, count=1)
        else:
            text = bare_pattern.sub(lambda _match: lock.original, text, count=1)
    return text, count, modified


def _math_fingerprint(value: str) -> str:
    """Return a conservative fingerprint for equivalent displayed math.

    This is intentionally narrower than a LaTeX normalizer. It only ignores
    whitespace, visual sizing commands, ``\\dfrac``/``\\tfrac`` versus
    ``\\frac``, the optional space after common function commands, and
    equivalent degree spellings. Anything that changes mathematical content
    still fails closed below.
    """

    text = str(value or "").strip()
    for opening, closing in (("$$", "$$"), ("$", "$"), (r"\(", r"\)"), (r"\[", r"\]")):
        if text.startswith(opening) and text.endswith(closing):
            text = text[len(opening) : -len(closing)]
            break
    text = text.replace(r"\dfrac", r"\frac").replace(r"\tfrac", r"\frac")
    text = text.replace(r"\left", "").replace(r"\right", "")
    text = re.sub(r"\\(cos|sin|tan|cot|sec|csc)\s*", r"\1", text)
    text = re.sub(r"\\[,;:! ]", "", text)
    text = re.sub(r"\\([A-Za-z]+)\s+", r"\\\1", text)
    text = text.replace("°", r"^\circ").replace("∘", r"^\circ").replace("◦", r"^\circ")
    # OCR often writes degrees as `{35}^{0}` or `{90}^{∘}`; only strip braces
    # that wrap a base or exponent, never the arguments of \frac{..}{..}.
    text = re.sub(r"\{([0-9]+)\}(?=\^)", r"\1", text)
    text = re.sub(r"\^\{([^{}]+)\}", r"^\1", text)
    text = text.replace("^0", r"^\circ")
    text = text.replace("^^", "^")
    return re.sub(r"\s+", "", text)


def _math_candidates(value: str) -> list[tuple[int, int, str]]:
    """Return supported delimited math spans from one returned field."""

    text = str(value or "")
    candidates: list[tuple[int, int, str]] = []
    cursor = 0
    while cursor < len(text):
        span = _next_math_span(text, cursor)
        if span is None:
            break
        start, end = span
        candidates.append((start, end, text[start:end]))
        cursor = end
    return candidates


def _lock_inner_text(value: str) -> str:
    text = str(value or "").strip()
    for opening, closing in (("$$", "$$"), ("$", "$"), (r"\(", r"\)"), (r"\[", r"\]")):
        if text.startswith(opening) and text.endswith(closing):
            return text[len(opening) : -len(closing)]
    return text


def _lock_covered_in_merged_span(
    questions: list[dict[str, Any]],
    original: str,
) -> bool:
    """Return whether a dropped lock survives inside a larger returned formula.

    A model occasionally merges a short source formula (for example
    ``$\\triangle$``) into a neighbouring expression (``$Rt\\triangle ABC$``).
    The content is still present, but the original delimiters are gone.  Only
    accept this for a non-trivial inner formula inside a delimited math span;
    plain prose is deliberately ignored so a missing formula cannot be hidden
    by an ordinary digit or character elsewhere in the answer.
    """

    inner = re.sub(r"\s+", "", _lock_inner_text(original))
    if len(inner) < 3 or not re.search(r"[A-Za-z\\]", inner):
        return False
    variants = {inner}
    variants.add(inner.replace(r"\triangle", "△").replace(r"\angle", "∠"))
    variants.add(inner.replace(r"\cos", "cos").replace(r"\sin", "sin").replace(r"\tan", "tan"))
    for question in questions:
        for field in ("content", "answer_markdown"):
            field_value = question.get(field, "")
            if not isinstance(field_value, str):
                continue
            for _start, _end, candidate in _math_candidates(field_value):
                compact = re.sub(r"\s+", "", candidate)
                candidate_variants = {
                    compact,
                    compact.replace("△", r"\triangle").replace("∠", r"\angle"),
                }
                if any(value in other for value in variants for other in candidate_variants):
                    return True
    return False


def restore_visible_math(
    questions: list[dict[str, Any]],
    locks: list[ContentLock],
    *,
    strict: bool = True,
) -> dict[str, int]:
    """Restore every lock exactly once across question content and original answers.

    ``strict=False`` 用于 OCR 文本这类嘈杂来源：把能恢复的公式都恢复，
    丢失/重复的只记进 ``missing_ids`` / ``duplicated_ids``，不抛异常，
    让调用方带着「部分公式已锁定」的结果继续，而不是整份降级为无锁解析。
    """
    report = {
        "math_locks_created": len(locks),
        "math_locks_restored": 0,
        "math_locks_overwritten": 0,
        "math_locks_missing": 0,
        "math_locks_duplicated": 0,
        "math_locks_recovered_from_source": 0,
        "math_locks_recovered_from_equivalent_source": 0,
        "math_locks_recovered_in_merged_span": 0,
        "math_locks_optional_omitted": 0,
    }
    missing: list[str] = []
    duplicated: list[str] = []
    recovered_by_source: Counter[str] = Counter()
    recovered_by_fingerprint: Counter[str] = Counter()

    def exact_formula_occurrences(original: str) -> int:
        """Count unchanged source formulas returned without their lock token.

        Some models ignore the MBM protocol but still copy the formula text
        exactly.  This is usable evidence, unlike a fuzzy formula match.
        """

        return sum(
            str(question.get(field) or "").count(original)
            for question in questions
            for field in ("content", "answer_markdown")
        )

    for lock in locks:
        occurrences: list[tuple[dict[str, Any], str, str, int, bool]] = []
        total = 0
        for question in questions:
            for field in ("content", "answer_markdown"):
                field_value = question.get(field, "")
                if not isinstance(field_value, str):
                    continue
                restored, count, modified = _restore_lock_in_text(field_value, lock)
                if count:
                    occurrences.append((question, field, restored, count, modified))
                    total += count
        if total == 0:
            # A model may return the exact protected formula while dropping
            # the marker. Recover it only when the source text provides an
            # unambiguous occurrence budget for repeated formulas as well.
            if exact_formula_occurrences(lock.original) > recovered_by_source[lock.original]:
                recovered_by_source[lock.original] += 1
                recovered_by_fingerprint[_math_fingerprint(lock.original)] += 1
                report["math_locks_restored"] += 1
                report["math_locks_recovered_from_source"] += 1
                continue

            # A model may preserve the formula but make a harmless formatting
            # change such as ``\\sqrt {a}`` or remove visual sizing commands.
            # Recover the exact source only when one unused, delimited formula
            # has the same conservative fingerprint. Anything ambiguous still
            # fails closed below.
            expected_fingerprint = _math_fingerprint(lock.original)
            candidate_seen = 0
            recovered = False
            for question in questions:
                for field in ("content", "answer_markdown"):
                    field_value = question.get(field, "")
                    if not isinstance(field_value, str):
                        continue
                    for start, end, candidate in _math_candidates(field_value):
                        if _math_fingerprint(candidate) != expected_fingerprint:
                            continue
                        if candidate_seen < recovered_by_fingerprint[expected_fingerprint]:
                            candidate_seen += 1
                            continue
                        question[field] = field_value[:start] + lock.original + field_value[end:]
                        recovered_by_fingerprint[expected_fingerprint] += 1
                        recovered_by_source[lock.original] += 1
                        report["math_locks_restored"] += 1
                        report["math_locks_recovered_from_equivalent_source"] += 1
                        recovered = True
                        break
                    if recovered:
                        break
                if recovered:
                    break
            if recovered:
                continue
            if _lock_covered_in_merged_span(questions, lock.original):
                report["math_locks_recovered_in_merged_span"] += 1
                continue
            if not lock.required:
                report["math_locks_optional_omitted"] += 1
                continue
            missing.append(lock.lock_id)
            continue
        if total != 1:
            duplicated.append(lock.lock_id)
            continue
        question, field, restored, _count, modified = occurrences[0]
        question[field] = restored
        report["math_locks_restored"] += 1
        recovered_by_source[lock.original] += 1
        recovered_by_fingerprint[_math_fingerprint(lock.original)] += 1
        if modified:
            report["math_locks_overwritten"] += 1

    report["math_locks_missing"] = len(missing)
    report["math_locks_duplicated"] = len(duplicated)
    report["missing_ids"] = list(missing)
    report["duplicated_ids"] = list(duplicated)
    if (missing or duplicated) and strict:
        details = []
        if missing:
            details.append("丢失 " + ", ".join(missing[:6]))
        if duplicated:
            details.append("重复 " + ", ".join(duplicated[:6]))
        raise ContentLockIntegrityError(
            "AI 拆题时未完整保留公式定位标记（" + "；".join(details) + "），"
            "系统已停止本次结果，避免公式静默丢失或串题。"
        )
    return report
