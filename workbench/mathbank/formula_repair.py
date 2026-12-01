"""Formula diagnostics and conservative repair suggestions.

This module intentionally does not rewrite questions.  It identifies formula
blocks, reports structural problems, and only proposes repairs whose meaning
is not guessed (for example, closing one unclosed delimiter).  The browser
still performs the final KaTeX validation before a suggestion is applied.
"""

from __future__ import annotations

import re
from typing import Any


_MATH_DELIMITERS = (
    ("$$", "$$", True),
    (r"\[", r"\]", True),
    (r"\(", r"\)", False),
    ("$", "$", False),
)
_TWO_ARGUMENT_COMMANDS = frozenset(
    {"frac", "dfrac", "tfrac", "binom", "dbinom", "tbinom", "overset", "underset"}
)
# `\rightharpoonup` / `\leftarrow` / `\leftrightarrow` start with `\right` or
# `\left`; only whole commands may be counted as delimiters.
_LEFT_COMMAND_RE = re.compile(r"\\left(?![A-Za-z])")
_RIGHT_COMMAND_RE = re.compile(r"\\right(?![A-Za-z])")
_ONE_ARGUMENT_COMMANDS = frozenset(
    {
        "sqrt", "text", "mbox", "mathrm", "mathbf", "mathit", "mathsf",
        "mathtt", "mathcal", "mathbb", "boldsymbol", "operatorname",
        "overline", "underline", "widehat", "widetilde", "hat", "bar",
        "vec", "tilde", "overbrace", "underbrace", "phantom", "vphantom",
        "hphantom", "cancel", "bcancel", "xcancel",
    }
)
_COMMON_COMMANDS = frozenset(
    set(_TWO_ARGUMENT_COMMANDS)
    | set(_ONE_ARGUMENT_COMMANDS)
    | {
        "alpha", "beta", "gamma", "delta", "epsilon", "varepsilon", "theta",
        "lambda", "mu", "nu", "pi", "rho", "sigma", "tau", "phi", "varphi",
        "omega", "Gamma", "Delta", "Theta", "Lambda", "Xi", "Pi", "Sigma",
        "Upsilon", "Phi", "Psi", "Omega",
        # The editor rewrites literal angle brackets to these safe commands.
        "le", "leq", "lt", "ge", "geq", "gt", "neq", "ne", "cdot", "times",
        "pm", "mp", "div", "infty", "subset", "subseteq", "supset", "supseteq",
        "rightarrow", "leftarrow", "Rightarrow", "Leftarrow", "xrightarrow",
        "begin", "end", "rm",
        "left", "right", "log", "ln", "lg", "sin", "cos", "tan", "cot",
        "sec", "csc", "arcsin", "arccos", "arctan", "sinh", "cosh", "tanh",
        "coth", "lim", "limsup", "liminf", "max", "min", "det", "Pr", "gcd",
        "sup", "inf", "arg", "ker", "dim", "hom", "deg", "exp", "Re", "Im",
        "mod", "pmod", "circ", "degree", "notin", "approx", "equiv", "cong",
        "parallel", "perp", "angle", "triangle", "because", "therefore", "ell",
        "wp", "hbar", "nabla", "partial", "forall", "exists", "emptyset", "varnothing",
        "boxed", "overrightarrow", "overleftarrow", "widecheck", "textnormal", "mathop",
        "cdots", "ldots", "dots", "vdots", "ddots", "dot", "ddot", "dddot",
        "displaystyle", "textstyle", "scriptstyle", "scriptscriptstyle", "quad", "qquad",
        "hspace", "vspace", "hfill", "phantom", "notag", "nonumber", "label", "tag",
    }
)


def _is_escaped(value: str, index: int) -> bool:
    backslashes = 0
    cursor = index - 1
    while cursor >= 0 and value[cursor] == "\\":
        backslashes += 1
        cursor -= 1
    return backslashes % 2 == 1


def _read_balanced_group(value: str, start: int) -> int | None:
    if start >= len(value) or value[start] != "{":
        return None
    depth = 0
    for index in range(start, len(value)):
        char = value[index]
        if char == "{" and not _is_escaped(value, index):
            depth += 1
        elif char == "}" and not _is_escaped(value, index):
            depth -= 1
            if depth == 0:
                return index + 1
            if depth < 0:
                return None
    return None


def _read_unbraced_argument(value: str, start: int) -> int | None:
    cursor = start
    while cursor < len(value) and value[cursor].isspace():
        cursor += 1
    if cursor >= len(value) or value[cursor] in "{}$\\\\&^_":
        return None
    if value[cursor] == "\\":
        command = re.match(r"\\[A-Za-z]+|\\.", value[cursor:])
        return cursor + len(command.group(0)) if command else None
    return cursor + 1


def _edit_distance_one(first: str, second: str) -> bool:
    if first == second:
        return False
    if len(first) == len(second):
        mismatches = [index for index, (left, right) in enumerate(zip(first, second)) if left != right]
        if len(mismatches) == 1:
            return True
        if len(mismatches) == 2:
            left, right = mismatches
            return right == left + 1 and first[left] == second[right] and first[right] == second[left]
        return False
    if abs(len(first) - len(second)) != 1:
        return False
    shorter, longer = (first, second) if len(first) < len(second) else (second, first)
    index = 0
    skipped = False
    for char in longer:
        if index < len(shorter) and shorter[index] == char:
            index += 1
        elif skipped:
            return False
        else:
            skipped = True
    return True


# Commands truncated by OCR / MathType extraction.  `\ang` is not a LaTeX or
# KaTeX command at all, so every occurrence is a cut-off `\angle`; the generic
# edit-distance suggestion would otherwise propose `\arg`, which is valid but
# mathematically wrong.
_TRUNCATED_COMMANDS = {"ang": "angle"}


def _command_typo_suggestions(name: str) -> list[str]:
    if name == "ang":
        return [_TRUNCATED_COMMANDS["ang"]]
    lowered = name.lower()
    return sorted(
        command
        for command in _COMMON_COMMANDS
        if name[:1].isupper() == command[:1].isupper()
        and _edit_distance_one(lowered, command.lower())
    )


def formula_syntax_signature(value: str) -> list[str]:
    """Keep mathematical atoms and operators while ignoring grouping syntax."""

    tokens = re.findall(r"\\[A-Za-z]+|\\.|[0-9]|[^\s{}$]", value)
    syntax_tokens = {r"\left", r"\right", r"\(", r"\)", r"\[", r"\]"}
    return [token for token in tokens if token not in syntax_tokens]


def _looks_like_dim_multiplication(latex: str, start: int, end: int) -> bool:
    left = latex[:start].rstrip()
    right = latex[end:].lstrip()
    if not left or not right:
        return False
    left_is_operand = left[-1].isdigit() or left[-1] in ")}]"
    right_is_operand = (
        right[0].isdigit()
        or right[0] in "([{"
        or right.startswith((r"\sqrt", r"\frac", r"\dfrac", r"\tfrac"))
    )
    return left_is_operand and right_is_operand


def _formula_exterior_ranges(
    text: str,
    blocks: list[dict[str, Any]],
    unclosed: dict[str, Any] | None,
) -> list[tuple[int, int]]:
    end_limit = int(unclosed["start"]) if unclosed else len(text)
    ranges: list[tuple[int, int]] = []
    cursor = 0
    for block in blocks:
        start = int(block["start"])
        end = int(block["end"])
        if start >= end_limit:
            break
        if cursor < start:
            ranges.append((cursor, start))
        cursor = end
    if cursor < end_limit:
        ranges.append((cursor, end_limit))
    return ranges


_UNWRAPPED_FILLIN_RE = re.compile(
    r"\\underline\s*\{\s*\\hspace\s*\{\s*[^{}]*?\s*\}\s*\}"
)


def _scan_formula_blocks(text: str) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Return formula blocks and one unclosed delimiter, if present."""

    blocks: list[dict[str, Any]] = []
    index = 0
    length = len(text)
    while index < length:
        matched = None
        for opening, closing, display in _MATH_DELIMITERS:
            if text.startswith(opening, index) and not _is_escaped(text, index):
                matched = (opening, closing, display)
                break
        if matched is None:
            index += 1
            continue

        opening, closing, display = matched
        content_start = index + len(opening)
        cursor = content_start
        end = None
        while cursor < length:
            if text.startswith(closing, cursor) and not _is_escaped(text, cursor):
                end = cursor
                break
            cursor += 1
        if end is None:
            return blocks, {
                "start": index,
                "end": length,
                "opening": opening,
                "closing": closing,
                "display": display,
                "source": text[index:],
                "latex": text[content_start:],
            }

        blocks.append(
            {
                "start": index,
                "end": end + len(closing),
                "opening": opening,
                "closing": closing,
                "display": display,
                "source": text[index : end + len(closing)],
                "latex": text[content_start:end],
            }
        )
        index = end + len(closing)
    return blocks, None


def _issue(
    *,
    field: str,
    index: int,
    start: int,
    end: int,
    source: str,
    error_code: str,
    message: str,
    replacement: str | None = None,
    safe: bool = False,
    suggestions: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "field": field,
        "index": index,
        "start": start,
        "end": end,
        "source": source,
        "error_code": error_code,
        "message": message,
        "replacement": replacement,
        "safe": bool(safe and replacement is not None),
        "suggestions": list(suggestions or []),
    }


def _inspect_latex_block(
    *, field: str, index: int, block: dict[str, Any]
) -> dict[str, Any] | None:
    latex = str(block.get("latex") or "")
    source = str(block.get("source") or "")
    start = int(block["start"])
    end = int(block["end"])
    if not latex.strip():
        return _issue(
            field=field,
            index=index,
            start=start,
            end=end,
            source=source,
            error_code="empty_formula",
            message="公式内容为空",
        )

    if len(_LEFT_COMMAND_RE.findall(latex)) != len(_RIGHT_COMMAND_RE.findall(latex)):
        return _issue(
            field=field,
            index=index,
            start=start,
            end=end,
            source=source,
            error_code="left_right_mismatch",
            message=r"\left 与 \right 数量不匹配",
        )

    environment_stack: list[str] = []
    for match in re.finditer(r"\\(begin|end)\s*\{([^{}]+)\}", latex):
        kind, name = match.groups()
        normalized_name = name.strip()
        if kind == "begin":
            environment_stack.append(normalized_name)
        elif not environment_stack or environment_stack.pop() != normalized_name:
            return _issue(
                field=field,
                index=index,
                start=start,
                end=end,
                source=source,
                error_code="environment_mismatch",
                message="LaTeX 环境的 begin/end 不匹配",
            )
    if environment_stack:
        return _issue(
            field=field,
            index=index,
            start=start,
            end=end,
            source=source,
            error_code="environment_unclosed",
            message="LaTeX 环境未正确闭合",
        )

    depth = 0
    for position, char in enumerate(latex):
        if char == "{" and not _is_escaped(latex, position):
            depth += 1
        elif char == "}" and not _is_escaped(latex, position):
            depth -= 1
            if depth < 0:
                return _issue(
                    field=field,
                    index=index,
                    start=start,
                    end=end,
                    source=source,
                    error_code="brace_mismatch",
                    message="大括号未正确配对",
                )
    if depth:
        return _issue(
            field=field,
            index=index,
            start=start,
            end=end,
            source=source,
            error_code="brace_mismatch",
            message="大括号未正确配对",
        )

    has_unbraced_required_argument = False
    for command in re.finditer(r"\\([A-Za-z]+)", latex):
        name = command.group(1)
        if name in _TWO_ARGUMENT_COMMANDS:
            cursor = command.end()
            for _ in range(2):
                while cursor < len(latex) and latex[cursor].isspace():
                    cursor += 1
                if cursor < len(latex) and latex[cursor] == "{":
                    next_cursor = _read_balanced_group(latex, cursor)
                else:
                    next_cursor = _read_unbraced_argument(latex, cursor)
                    if next_cursor is not None:
                        has_unbraced_required_argument = True
                if next_cursor is None:
                    return _issue(
                        field=field,
                        index=index,
                        start=start,
                        end=end,
                        source=source,
                        error_code="command_argument_missing",
                        message=f"\\{name} 缺少现有数学内容对应的参数，不能安全补造",
                    )
                cursor = next_cursor
        elif name in _ONE_ARGUMENT_COMMANDS:
            cursor = command.end()
            while cursor < len(latex) and latex[cursor].isspace():
                cursor += 1
            if name == "sqrt" and cursor < len(latex) and latex[cursor] == "[":
                optional_end = latex.find("]", cursor + 1)
                if optional_end >= 0:
                    cursor = optional_end + 1
                    while cursor < len(latex) and latex[cursor].isspace():
                        cursor += 1
            next_cursor = (
                _read_balanced_group(latex, cursor)
                if cursor < len(latex) and latex[cursor] == "{"
                else _read_unbraced_argument(latex, cursor)
            )
            if next_cursor is None:
                return _issue(
                    field=field,
                    index=index,
                    start=start,
                    end=end,
                    source=source,
                    error_code="command_argument_missing",
                    message=f"\\{name} 缺少参数，不能安全补造",
                )
    if has_unbraced_required_argument:
        return _issue(
            field=field,
            index=index,
            start=start,
            end=end,
            source=source,
            error_code="command_argument_unbraced",
            message="分式或组合数参数没有用大括号分组",
        )

    latex_offset = start + len(str(block.get("opening") or ""))
    for command in re.finditer(r"\\([A-Za-z]+)", latex):
        name = command.group(1)
        if name in _COMMON_COMMANDS:
            continue
        suggestions = _command_typo_suggestions(name)
        if len(suggestions) == 1:
            return _issue(
                field=field,
                index=index,
                start=latex_offset + command.start(),
                end=latex_offset + command.end(),
                source=command.group(0),
                error_code="unknown_command_typo",
                message=f"检测到疑似命令拼写错误：{command.group(0)}",
                suggestions=["\\" + suggestions[0]],
            )
    return None


def diagnose_formula_text(text: str, *, field: str) -> dict[str, Any]:
    value = str(text or "")
    blocks, unclosed = _scan_formula_blocks(value)
    issues: list[dict[str, Any]] = []
    for index, block in enumerate(blocks, start=1):
        detected = _inspect_latex_block(field=field, index=index, block=block)
        if detected:
            issues.append(detected)
        latex = str(block.get("latex") or "")
        latex_offset = int(block["start"]) + len(str(block.get("opening") or ""))
        for command in re.finditer(r"\\dim\b", latex):
            if _is_escaped(latex, command.start()) or not _looks_like_dim_multiplication(
                latex, command.start(), command.end()
            ):
                continue
            issues.append(
                _issue(
                    field=field,
                    index=index,
                    start=latex_offset + command.start(),
                    end=latex_offset + command.end(),
                    source=command.group(0),
                    error_code="likely_multiplication_command",
                    message=r"算式中的 \dim 可能是误识别的乘号",
                    replacement=r"\times",
                    safe=True,
                    suggestions=[r"\times"],
                )
            )

    for range_start, range_end in _formula_exterior_ranges(value, blocks, unclosed):
        outside_text = value[range_start:range_end]
        for match in _UNWRAPPED_FILLIN_RE.finditer(outside_text):
            absolute_start = range_start + match.start()
            if _is_escaped(value, absolute_start):
                continue
            issues.append(
                _issue(
                    field=field,
                    index=len(issues) + 1,
                    start=absolute_start,
                    end=range_start + match.end(),
                    source=match.group(0),
                    error_code="unwrapped_fillin_blank",
                    message="填空横线命令位于数学定界符外，可能无法正常渲染",
                    replacement=r"\fillin",
                    safe=True,
                    suggestions=[r"\fillin"],
                )
            )

    if unclosed:
        closing = str(unclosed["closing"])
        source = str(unclosed["source"])
        # Appending the matching delimiter does not invent mathematical
        # content. It remains a suggestion because the original text may
        # contain prose after the opening delimiter.
        issues.append(
            _issue(
                field=field,
                index=len(blocks) + 1,
                start=int(unclosed["start"]),
                end=int(unclosed["end"]),
                source=source,
                error_code="delimiter_unclosed",
                message=f"数学定界符 {unclosed['opening']} 未闭合",
                replacement=source + closing,
                safe=True,
            )
        )

    return {
        "field": field,
        "text": value,
        "blocks": blocks,
        "issues": issues,
    }


def diagnose_question_formulas(content: str, answer_markdown: str) -> dict[str, Any]:
    content_result = diagnose_formula_text(content, field="content")
    answer_result = diagnose_formula_text(answer_markdown, field="answer_markdown")
    return {
        "fields": {
            "content": content_result,
            "answer_markdown": answer_result,
        },
        "blocks": content_result["blocks"] + answer_result["blocks"],
        "issues": content_result["issues"] + answer_result["issues"],
    }


def _brace_balance(value: str) -> tuple[int, bool]:
    """Return brace depth and whether a closing brace appears too early."""

    depth = 0
    for index, char in enumerate(value):
        if char == "{" and not _is_escaped(value, index):
            depth += 1
        elif char == "}" and not _is_escaped(value, index):
            depth -= 1
            if depth < 0:
                return depth, True
    return depth, False


def repair_single_missing_closing_brace(issue: dict[str, Any]) -> str | None:
    """Build a candidate only for one unambiguous missing right brace."""

    if issue.get("error_code") != "brace_mismatch":
        return None
    source = str(issue.get("source") or "")
    for opening, closing, _display in _MATH_DELIMITERS:
        if not source.startswith(opening) or not source.endswith(closing):
            continue
        latex = source[len(opening) : len(source) - len(closing)]
        depth, underflow = _brace_balance(latex)
        if not underflow and depth == 1:
            return opening + latex + "}" + closing
    return None


def repair_unclosed_left_delimiters(issue: dict[str, Any]) -> str | None:
    if issue.get("error_code") != "left_right_mismatch":
        return None
    source = str(issue.get("source") or "")
    blocks, unclosed = _scan_formula_blocks(source)
    if unclosed or len(blocks) != 1:
        return None
    block = blocks[0]
    latex = str(block.get("latex") or "")
    left_count = len(re.findall(r"\\left\b", latex))
    right_count = len(re.findall(r"\\right\b", latex))
    if left_count <= right_count:
        return None
    closing = str(block.get("closing") or "")
    closing_size = len(closing)
    insert_at = len(source) - closing_size if closing_size else len(source)
    return source[:insert_at] + (r"\right." * (left_count - right_count)) + source[insert_at:]


def repair_unclosed_environment(issue: dict[str, Any]) -> str | None:
    if issue.get("error_code") != "environment_unclosed":
        return None
    source = str(issue.get("source") or "")
    blocks, unclosed = _scan_formula_blocks(source)
    if unclosed or len(blocks) != 1:
        return None
    block = blocks[0]
    latex = str(block.get("latex") or "")
    stack: list[str] = []
    for match in re.finditer(r"\\(begin|end)\s*\{([^{}]+)\}", latex):
        kind, name = match.groups()
        name = name.strip()
        if kind == "begin":
            stack.append(name)
        elif not stack or stack.pop() != name:
            return None
    if len(stack) != 1:
        return None
    closing = str(block.get("closing") or "")
    insert_at = len(source) - len(closing) if closing else len(source)
    return source[:insert_at] + r"\end{" + stack[0] + "}" + source[insert_at:]


def repair_mismatched_environment(issue: dict[str, Any]) -> str | None:
    if issue.get("error_code") != "environment_mismatch":
        return None
    source = str(issue.get("source") or "")
    blocks, unclosed = _scan_formula_blocks(source)
    if unclosed or len(blocks) != 1:
        return None
    block = blocks[0]
    latex = str(block.get("latex") or "")
    stack: list[str] = []
    for match in re.finditer(r"\\(begin|end)\s*\{([^{}]+)\}", latex):
        kind, name = match.groups()
        name = name.strip()
        if kind == "begin":
            stack.append(name)
            continue
        if stack and stack[-1] == name:
            stack.pop()
            continue
        if len(stack) != 1 or name in stack or not _edit_distance_one(stack[-1], name):
            return None
        absolute_start = (
            len(str(block.get("opening") or "")) + int(match.start())
        )
        absolute_end = len(str(block.get("opening") or "")) + int(match.end())
        return (
            source[:absolute_start]
            + r"\end{" + stack.pop() + "}"
            + source[absolute_end:]
        )
    return None


def repair_unbraced_required_arguments(issue: dict[str, Any]) -> str | None:
    if issue.get("error_code") != "command_argument_unbraced":
        return None
    source = str(issue.get("source") or "")
    blocks, unclosed = _scan_formula_blocks(source)
    if unclosed or len(blocks) != 1:
        return None
    block = blocks[0]
    latex = str(block.get("latex") or "")
    latex_offset = len(str(block.get("opening") or ""))
    groups: list[tuple[int, int]] = []
    for command in re.finditer(
        r"\\(?:frac|dfrac|tfrac|binom|dbinom|tbinom|overset|underset)\b",
        latex,
    ):
        cursor = command.end()
        for _ in range(2):
            while cursor < len(latex) and latex[cursor].isspace():
                cursor += 1
            if cursor < len(latex) and latex[cursor] == "{":
                cursor = _read_balanced_group(latex, cursor) or cursor
                continue
            next_cursor = _read_unbraced_argument(latex, cursor)
            if next_cursor is None:
                return None
            groups.append((latex_offset + cursor, latex_offset + next_cursor))
            cursor = next_cursor
    if not groups:
        return None
    repaired = source
    for start, end in sorted(groups, reverse=True):
        repaired = repaired[:start] + "{" + repaired[start:end] + "}" + repaired[end:]
    return repaired


def _apply_repair(
    value: str,
    issue: dict[str, Any],
    start: int,
    end: int,
    replacement: str,
) -> str:
    """Apply one accepted edit to the whole field.

    A truncated command such as ``\\ang`` (``\\angle``) usually repeats inside
    the same formula, but the per-block scan only reports the first occurrence;
    splicing just that range would leave the rest and the issue count would not
    drop, so the repair would be rejected.  For command typos replace every
    whole-token occurrence; ``(?![A-Za-z])`` keeps ``\\angle`` itself intact.
    """

    if issue.get("error_code") == "unknown_command_typo":
        source = str(issue.get("source") or "")
        if source and replacement:
            pattern = re.compile(re.escape(source) + r"(?![A-Za-z])")
            return pattern.sub(lambda _match: replacement, value)
    return value[:start] + replacement + value[end:]


def auto_repair_formula_text(text: str, *, field: str) -> dict[str, Any]:
    """Apply only conservative formula repairs and report what remains.

    This helper deliberately never invents a missing argument such as a
    fraction denominator.  Every edit is checked again by the same parser
    before it is returned to the caller.
    """

    value = str(text or "")
    before = diagnose_formula_text(value, field=field)
    edits: list[dict[str, Any]] = []
    # Repair one issue at a time so multiple independent bad formulas in the
    # same field do not prevent each other from being fixed.
    for _ in range(max(1, len(before["issues"]) + 8)):
        current = diagnose_formula_text(value, field=field)
        if not current["issues"]:
            break
        changed = False
        for issue in current["issues"]:
            replacement = None
            if issue.get("safe") and issue.get("replacement") is not None:
                replacement = str(issue["replacement"])
            if replacement is None:
                replacement = repair_single_missing_closing_brace(issue)
            if replacement is None:
                replacement = repair_unclosed_left_delimiters(issue)
            if replacement is None:
                replacement = repair_unclosed_environment(issue)
            if replacement is None:
                replacement = repair_mismatched_environment(issue)
            if replacement is None and issue.get("error_code") in {
                "unknown_command_typo",
                "likely_multiplication_command",
                "unwrapped_fillin_blank",
            }:
                suggestions = issue.get("suggestions") or []
                if len(suggestions) == 1:
                    replacement = str(suggestions[0])
            if replacement is None:
                replacement = repair_unbraced_required_arguments(issue)
            if replacement is None:
                continue

            start = int(issue["start"])
            end = int(issue["end"])
            candidate = _apply_repair(value, issue, start, end, replacement)
            after_candidate = diagnose_formula_text(candidate, field=field)
            if len(after_candidate["issues"]) >= len(current["issues"]):
                continue
            edits.append(
                {
                    "field": field,
                    "start": start,
                    "end": end,
                    "source": str(issue.get("source") or ""),
                    "replacement": replacement,
                    "error_code": str(issue.get("error_code") or ""),
                }
            )
            value = candidate
            changed = True
            break
        if not changed:
            break

    return {
        "field": field,
        "text": value,
        "repairs": edits,
        "before": before,
        "after": diagnose_formula_text(value, field=field),
    }


def auto_repair_question_formulas(content: str, answer_markdown: str) -> dict[str, Any]:
    content_result = auto_repair_formula_text(content, field="content")
    answer_result = auto_repair_formula_text(
        answer_markdown,
        field="answer_markdown",
    )
    return {
        "content": content_result["text"],
        "answer_markdown": answer_result["text"],
        "repairs": content_result["repairs"] + answer_result["repairs"],
        "before": {
            "content": content_result["before"],
            "answer_markdown": answer_result["before"],
        },
        "after": {
            "content": content_result["after"],
            "answer_markdown": answer_result["after"],
        },
    }
