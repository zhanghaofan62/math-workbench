"""Detect common question-format problems for the question-bank filter.

The checker deliberately reports evidence instead of attempting to repair a
question.  It is used by the list API so the UI can offer one-click review of
questions whose rendered content needs a teacher's attention.
"""

from __future__ import annotations

import re
import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image

from mathbank.asset_security import AssetSecurityError, resolve_upload_asset
from mathbank.formula_repair import diagnose_question_formulas


FORMAT_ERROR_FILTERS = frozenset(
    {
        "any",
        "formula",
        "formula_review_marker",
        "consecutive_question_marks",
        "image",
        "figure_without_image",
        "diagram_instruction_review",
        "image_unreferenced",
        "choice",
    }
)
# Bump whenever a diagnosis changes, so question_format_index recomputes.
# 9: \left / \right matching is token-aware (no more \rightharpoonup false hits).
FORMAT_CHECKER_VERSION = 9
MANUAL_FORMAT_ISSUE_TAG = "格式有问题"

# Count \left and \right as whole commands.  `\rightharpoonup` (the vector arrow
# written by the 沪教 向量 imports) and `\leftarrow` / `\leftrightarrow` merely
# start with those letters, so a plain substring count reports a mismatch on
# formulas that are perfectly balanced.
_LEFT_COMMAND_RE = re.compile(r"\\left(?![A-Za-z])")
_RIGHT_COMMAND_RE = re.compile(r"\\right(?![A-Za-z])")

_MARKDOWN_IMAGE_RE = re.compile(
    r"!\[[^\]]*\]\(\s*(?:<([^>]+)>|([^\s)]+))", re.IGNORECASE
)
_HTML_IMAGE_RE = re.compile(
    r"<img\b[^>]*\bsrc\s*=\s*(?:\"([^\"]+)\"|'([^']+)'|([^\s>]+))",
    re.IGNORECASE,
)
_LATEX_IMAGE_RE = re.compile(
    r"\\includegraphics(?:\s*\[[^\]]*\])?\s*\{([^}]+)\}", re.IGNORECASE
)
_FIGURE_REFERENCE_PATTERNS = (
    re.compile(r"如\s*(?:上|下|左|右)?\s*图(?:\s*[0-9一二三四五六七八九十]+)?(?:\s*所示)?", re.I),
    re.compile(r"见\s*(?:上|下|左|右)?\s*图(?:\s*[0-9一二三四五六七八九十]+)?", re.I),
    re.compile(r"(?:上|下|左|右)图(?:\s*[0-9一二三四五六七八九十]+)?(?:\s*中|\s*所示)?", re.I),
    re.compile(r"图\s*(?:\d+|[一二三四五六七八九十]+)\s*(?:中|上|下|左|右|所示|如下|可知|给出)", re.I),
    re.compile(r"(?:根据|由|从|观察|结合)\s*图(?:中|可知|像|象|形)?", re.I),
    re.compile(r"在\s*图\s*几\s*中", re.I),
)
_DIAGRAM_INSTRUCTION_RE = re.compile(
    r"(?:在.{0,12}(?:数轴|坐标系|平面直角坐标系).{0,8}(?:画出|描出|标出|表示)|"
    r"(?:画出|描出|补全|作出|在.{0,8}作图).{0,18}(?:图像|图象|函数图|数轴|轨迹|示意图)|"
    r"作出.{0,12}(?:图形|图像|图象)|按要求作图)",
    re.I,
)
# A question that talks about a figure is expected to own a visible image, so
# its unreferenced images cannot be diagnosed as import leftovers.
_FIGURE_CONTEXT_RE = re.compile(
    r"如\s*(?:上|下|左|右)?\s*图|见\s*(?:上|下|左|右)?\s*图|看\s*图|"
    r"图\s*(?:中|内|外|上|下|左|右|所示)|"
    r"图\s*(?:\d+|[一二三四五六七八九十]+)|"
    r"图示|图片|图象|图像|图形|示意图|数轴|平面直角坐标系|坐标系|网格|阴影|曲线|"
    r"统计图|频数分布直方图|表格|下表|上表|如表|表中|如下",
    re.I,
)
_CHOICES_ENV_RE = re.compile(
    r"\\begin\s*\{\s*choices\s*\}([\s\S]*?)\\end\s*\{\s*choices\s*\}",
    re.I,
)
_CHOICE_ITEM_RE = re.compile(r"\\item(?:\s*\[[^\]]*\])?", re.I)
_LABELED_OPTION_RE = re.compile(r"(?<![A-Za-z\\])([A-D])\s*[.、．:：)）]\s*", re.I)
_EMPTY_OPTION_CONTENT_RE = re.compile(r"^[\s,，。！？；：、…·（）()【】\[\]{}]*$")
_INLINE_OPTION_MARKER_RE = re.compile(
    r"(?:^|[\s\r\n])(?:\(([A-D])\)|([A-D])\s*[.、．:：)])\s*",
    re.IGNORECASE,
)
_LATEX_OPTION_ONLY_RE = re.compile(
    r"(?:\\(?:quad|qquad|hspace|vspace|phantom|kern|hfill)\b(?:\s*\{[^{}]*\})?)+",
    re.IGNORECASE,
)
FORMAT_ERROR_MASKS = {
    "formula": 1 << 0,
    "image_missing": 1 << 1,
    "image_corrupt": 1 << 2,
    "figure_without_image": 1 << 3,
    "diagram_instruction_review": 1 << 4,
    "choice_empty_option": 1 << 5,
    "choice_duplicate_label": 1 << 6,
    "choice_repeated_labels": 1 << 7,
    "manual_format_issue": 1 << 8,
    "formula_review_marker": 1 << 9,
    "consecutive_question_marks": 1 << 10,
}
_REVIEW_MARKERS = (
    "[公式待核对]",
    "[公式结构待核对]",
    "公式无法安全提取",
    "公式结构待核对",
)
_FORMULA_REVIEW_MARKER_RE = re.compile(r"公式(?:结构)?待核对")
_CONSECUTIVE_QUESTION_MARKS_RE = re.compile(r"[?？]{2,}")


def _is_escaped(value: str, index: int) -> bool:
    backslashes = 0
    cursor = index - 1
    while cursor >= 0 and value[cursor] == "\\":
        backslashes += 1
        cursor -= 1
    return backslashes % 2 == 1


def _read_group(value: str, start: int) -> int | None:
    """Return the index after a balanced `{...}` group, if present."""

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


def _formula_blocks(value: str) -> tuple[list[str], bool]:
    """Extract supported math-delimited blocks and report unclosed delimiters."""

    blocks: list[str] = []
    unmatched = False
    index = 0
    length = len(value)
    while index < length:
        if value.startswith("$$", index) and not _is_escaped(value, index):
            end = value.find("$$", index + 2)
            if end < 0:
                unmatched = True
                break
            blocks.append(value[index + 2 : end])
            index = end + 2
            continue
        if value.startswith("\\(", index) and not _is_escaped(value, index):
            end = value.find("\\)", index + 2)
            if end < 0:
                unmatched = True
                break
            blocks.append(value[index + 2 : end])
            index = end + 2
            continue
        if value.startswith("\\[", index) and not _is_escaped(value, index):
            end = value.find("\\]", index + 2)
            if end < 0:
                unmatched = True
                break
            blocks.append(value[index + 2 : end])
            index = end + 2
            continue
        if value[index] == "$" and not _is_escaped(value, index):
            end = index + 1
            while end < length:
                if value[end] == "$" and not _is_escaped(value, end):
                    break
                end += 1
            if end >= length:
                unmatched = True
                break
            blocks.append(value[index + 1 : end])
            index = end + 1
            continue
        index += 1
    return blocks, unmatched


def _formula_error(text: str) -> str:
    if not text:
        return ""
    for marker in _REVIEW_MARKERS:
        if marker in text:
            return marker

    blocks, unmatched = _formula_blocks(text)
    if unmatched:
        return "数学定界符未闭合"
    if not blocks:
        return ""

    for block in blocks:
        if not block.strip():
            return "公式内容为空"
        if len(_LEFT_COMMAND_RE.findall(block)) != len(_RIGHT_COMMAND_RE.findall(block)):
            return "\\left 与 \\right 不匹配"

        stack: list[str] = []
        for match in re.finditer(r"\\(begin|end)\s*\{([^{}]+)\}", block):
            kind, name = match.groups()
            if kind == "begin":
                stack.append(name.strip())
            elif not stack or stack.pop() != name.strip():
                return "LaTeX 环境未正确闭合"
        if stack:
            return "LaTeX 环境未正确闭合"

        depth = 0
        for index, char in enumerate(block):
            if char == "{" and not _is_escaped(block, index):
                depth += 1
            elif char == "}" and not _is_escaped(block, index):
                depth -= 1
                if depth < 0:
                    return "大括号未正确配对"
        if depth:
            return "大括号未正确配对"

        # These commands are the most frequent import/OCR failures and all
        # require two balanced braced arguments in KaTeX.
        for command in re.finditer(
            r"\\(?:frac|dfrac|tfrac|binom|dbinom|tbinom|overset|underset)\b",
            block,
        ):
            cursor = command.end()
            groups = 0
            while groups < 2:
                while cursor < len(block) and block[cursor].isspace():
                    cursor += 1
                next_cursor = _read_group(block, cursor)
                if next_cursor is None:
                    return f"{command.group(0)} 缺少参数"
                cursor = next_cursor
                groups += 1

    return ""


def _image_references(text: str) -> list[str]:
    references: list[str] = []
    for match in _MARKDOWN_IMAGE_RE.finditer(text or ""):
        references.append(match.group(1) or match.group(2) or "")
    for match in _HTML_IMAGE_RE.finditer(text or ""):
        references.append(match.group(1) or match.group(2) or match.group(3) or "")
    references.extend(match.group(1) for match in _LATEX_IMAGE_RE.finditer(text or ""))
    return [value.strip() for value in references if value and value.strip()]


def _visible_image_paths(question: Any) -> list[str]:
    if hasattr(question, "display_image_paths"):
        return [str(value).strip() for value in question.display_image_paths if str(value).strip()]
    raw_paths = question.get("image_paths", []) if isinstance(question, dict) else []
    hidden: set[str] = set()
    if isinstance(question, dict):
        hidden.add(str(question.get("tikz_reference_image_path") or "").strip())
        for key in ("content_tikz_assets", "answer_tikz_assets"):
            for asset in question.get(key) or []:
                if isinstance(asset, dict):
                    hidden.add(str(asset.get("reference_image_path") or "").strip())
    return [str(value).strip() for value in raw_paths if str(value).strip() and str(value).strip() not in hidden]


def _value(question: Any, name: str) -> str:
    if isinstance(question, dict):
        return str(question.get(name) or "")
    return str(getattr(question, name, "") or "")


def _has_editor_drawing(question: Any) -> bool:
    """TikZ questions carry their own figure source, so they are never strays."""

    if isinstance(question, dict):
        assets = question.get("content_tikz_assets") or []
        tikz_code = question.get("tikz_code") or ""
    else:
        assets = getattr(question, "content_tikz_assets", []) or []
        tikz_code = getattr(question, "tikz_code", "") or ""
    if isinstance(assets, str):
        try:
            assets = json.loads(assets)
        except (TypeError, ValueError):
            assets = []
    return bool(assets) or bool(str(tikz_code).strip())


def unreferenced_image_paths(question: Any) -> list[str]:
    """Return visible images that neither the stem nor the answer references.

    Parsed papers sometimes attach a whole page of crops to one question even
    though nothing in the question uses them.  Those leftovers are what the
    list filter exposes for review; a question that references its figures in
    either field is never reported.
    """

    content = _value(question, "content")
    answer = _value(question, "answer_markdown")
    references = set(_image_references(content)) | set(_image_references(answer))
    reference_names = {reference.rsplit("/", 1)[-1] for reference in references}
    leftovers: list[str] = []
    for raw_path in _visible_image_paths(question):
        path = str(raw_path or "").strip()
        if not path:
            continue
        name = path.rsplit("/", 1)[-1]
        if path in content or path in answer:
            continue
        if name and (
            name in reference_names
            or f"/{name}" in content
            or f"/{name}" in answer
        ):
            continue
        leftovers.append(path)
    return leftovers


def unreferenced_image_report(
    question: Any,
    *,
    uploads_dir: str | Path | None = None,
    url_prefix: str = "/static/uploads",
    subset: str | None = None,
) -> dict[str, Any] | None:
    """Diagnose a question whose only images are attached but never used.

    This check is intentionally independent from ``check_question_format``: it
    only inspects text and registered paths, so the list endpoint can scan the
    whole image-bearing subset on demand without rebuilding the cached format
    index for every question in the bank.  ``subset`` narrows the result to
    ``fragments`` (every leftover is tiny), ``multi_mixed`` (at least two
    leftovers and at least one real figure) or ``single_large``.
    """

    content = _value(question, "content")
    if _image_references(content) or _has_editor_drawing(question):
        return None
    figure_context = _has_figure_context(content)
    leftovers = unreferenced_image_paths(question)
    if not leftovers:
        return None
    if subset == "figure_fragments":
        # A legitimate "如图" stem can still carry a pile of formula chips the
        # importer failed to place inline.  Keep this subset conservative: at
        # least two tiny images and either five of them or a visible blank
        # equation such as "①\n\n＝\n\n".
        if not figure_context:
            return None
        sides = [
            _reference_max_side(reference, uploads_dir, url_prefix)
            for reference in leftovers
        ]
        if any(side <= 0 for side in sides):
            return None
        tiny_count = sum(1 for side in sides if side < IMAGE_FRAGMENT_MAX_SIDE)
        if tiny_count < 2:
            return None
        if tiny_count < 5 and not _BLANK_EQUATION_RE.search(content):
            return None
    else:
        if figure_context:
            return None
        if subset:
            sides = [
                _reference_max_side(reference, uploads_dir, url_prefix)
                for reference in leftovers
            ]
            if any(side <= 0 for side in sides):
                return None
            tiny = [side < IMAGE_FRAGMENT_MAX_SIDE for side in sides]
            if subset == "fragments":
                if not all(tiny):
                    return None
            elif subset == "multi_mixed":
                if len(leftovers) < 2 or all(tiny):
                    return None
            elif subset == "single_large":
                if len(leftovers) != 1 or tiny[0]:
                    return None
            else:
                return None
    return {
        "errors": ["image_unreferenced"],
        "details": [
            f"配图未引用：题干和解析里都没有这 {len(leftovers)} 张已登记图片的位置；"
            "网页预览会把它们补画在题末，但导出 PDF/试卷时不会排进去。"
            "是题目配图就点「写进题干」，是录题残留就点「删掉这些图片」"
        ],
        "unreferenced_images": leftovers,
    }


_NON_FIGURE_TERM_RE = re.compile(r"地图|图书|图鉴|图腾")

# Formula/word crops are tiny; a real geometry or function figure is much
# larger.  Only questions whose every leftover image is below this bound form
# the high-confidence "pure fragment" subset.
IMAGE_FRAGMENT_MAX_SIDE = 160
IMAGE_SUBSET_VALUES = frozenset(
    {"fragments", "multi_mixed", "single_large", "figure_fragments"}
)
_BLANK_EQUATION_RE = re.compile(r"[①②③④⑤⑥⑦⑧⑨⑩]\s*\n+\s*[=＝]\s*\n")


def _has_figure_context(text: str) -> bool:
    return bool(_FIGURE_CONTEXT_RE.search(_NON_FIGURE_TERM_RE.sub("", str(text or ""))))


def mentions_figure(text: str) -> bool:
    """Public probe: does the text point at a figure by wording (如图/图中/数轴…)."""

    return _has_figure_context(text)


_CHOICE_OPTION_LABELS = "ABCDEFGH"
# The shared ``_CHOICE_ITEM_RE`` has no capture group, so splitting with it
# would drop the \item markers themselves.  Keep a capturing twin for that.
_CHOICE_ITEM_CAPTURE_RE = re.compile(r"(\\item(?:\s*\[[^\]]*\])?)", re.I)


def embed_unreferenced_images(content: str, paths: list[str]) -> str:
    """Write registered-but-unreferenced images into the stem text.

    A choice question whose ``choices`` environment holds exactly one empty
    option per leftover image receives those images as picture options (the
    same shape the editor's "按 A-D 分配图片" repair writes).  Every other
    question gets the image anchors appended after the stem, so the historical
    ``figure_align`` block keeps laying them out while the PDF export stops
    dropping the figure.
    """

    text = str(content or "")
    wanted = [str(path or "").strip() for path in paths]
    wanted = [path for path in wanted if path]
    if not wanted or not text.strip():
        return text
    filled = _fill_empty_choice_options(text, wanted)
    if filled is not None:
        return filled
    markdown = "\n".join(f"![]({path})" for path in wanted)
    return f"{text.rstrip()}\n\n{markdown}"


def _fill_empty_choice_options(text: str, paths: list[str]) -> str | None:
    match = _CHOICES_ENV_RE.search(text)
    if not match:
        return None
    parts = _CHOICE_ITEM_CAPTURE_RE.split(match.group(1))
    if len(parts) < 3 or parts[0].strip():
        return None
    prefixes = parts[1::2]
    bodies = parts[2::2]
    if len(prefixes) != len(paths) or len(bodies) != len(paths):
        return None
    if any(part.strip() for part in bodies):
        return None
    options = []
    for index, (prefix, path) in enumerate(zip(prefixes, paths)):
        label = (
            _CHOICE_OPTION_LABELS[index]
            if index < len(_CHOICE_OPTION_LABELS)
            else str(index + 1)
        )
        options.append(f"{prefix} ![选项{label}]({path})")
    rebuilt = "\n" + "\n".join(options) + "\n"
    return text[: match.start(1)] + rebuilt + text[match.end(1):]


# 题库当前约有 7,300 张被引用的图片；缓存必须装得下整库，否则每次刷新
# 都会按 LRU 顺序反复淘汰再解码，一题一图 14ms 累计到近一分钟。
# 这两个缓存只存路径键与整数结果，装下整库仍是几 MB 级别。
@lru_cache(maxsize=20000)
def _image_max_side(path: str, modified_ns: int, size: int) -> int:
    del modified_ns, size
    try:
        with Image.open(path) as image:
            return max(image.size)
    except Exception:
        return 0


def _reference_max_side(
    reference: str,
    uploads_dir: str | Path | None,
    url_prefix: str,
) -> int:
    if not uploads_dir:
        return 0
    try:
        path = resolve_upload_asset(
            reference,
            uploads_dir=uploads_dir,
            url_prefix=url_prefix,
            require_file=True,
        )
        stat = path.stat()
        return _image_max_side(str(path), int(stat.st_mtime_ns), int(stat.st_size))
    except Exception:
        return 0


def has_manual_format_issue(question: Any) -> bool:
    tags = _value(question, "tags")
    return any(
        tag.strip() == MANUAL_FORMAT_ISSUE_TAG
        for tag in re.split(r"[,，]+", tags)
    )


def _formula_error_is_ignored(question: Any) -> bool:
    if isinstance(question, dict):
        return bool(question.get("formula_error_ignored"))
    return bool(getattr(question, "formula_error_ignored", False))


def question_format_revision(question: Any) -> str:
    """Hash the fields that can change a format diagnosis."""

    if isinstance(question, dict):
        image_paths = question.get("image_paths") or []
        assets = [question.get("content_tikz_assets") or [], question.get("answer_tikz_assets") or []]
    else:
        image_paths = getattr(question, "image_paths", []) or []
        assets = [
            getattr(question, "content_tikz_assets", []) or [],
            getattr(question, "answer_tikz_assets", []) or [],
        ]
    payload = {
        "content": _value(question, "content"),
        "answer_markdown": _value(question, "answer_markdown"),
        "question_type": _value(question, "question_type"),
        "image_paths": image_paths,
        "content_tikz_assets": assets[0],
        "answer_tikz_assets": assets[1],
        "tikz_reference_image_path": _value(question, "tikz_reference_image_path"),
        "formula_error_ignored": _formula_error_is_ignored(question),
        "manual_format_issue": has_manual_format_issue(question),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def format_issue_mask(report: dict[str, Any]) -> int:
    mask = 0
    for code in report.get("errors") or []:
        mask |= FORMAT_ERROR_MASKS.get(str(code), 0)
    return mask


def format_asset_count(question: Any) -> int:
    references = _image_references(_value(question, "content"))
    references.extend(_image_references(_value(question, "answer_markdown")))
    references.extend(_visible_image_paths(question))
    return len(set(references))


def serialize_format_report(report: dict[str, Any]) -> str:
    return json.dumps(report, ensure_ascii=False, separators=(",", ":"))


def deserialize_format_report(value: str | None) -> dict[str, Any] | None:
    try:
        report = json.loads(value or "")
    except (TypeError, ValueError):
        return None
    return report if isinstance(report, dict) else None


def _nonempty_option(value: str) -> bool:
    normalized = _LATEX_OPTION_ONLY_RE.sub("", str(value or ""))
    normalized = re.sub(r"(?m)^\s*(?:[-*]|\\item)\s*", "", normalized)
    normalized = re.sub(r"\\(?:quad|qquad)\b|\\[,;:!]", "", normalized)
    return bool(normalized.strip(" \t\r\n,，。！？；：、…·（）()【】[]{}"))


def _choice_diagnostics(question_type: str, content: str) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    details: list[str] = []
    explicit_choice_type = question_type in {"single_choice", "multi_choice"}
    blocks = list(_CHOICES_ENV_RE.finditer(content))

    for block in blocks:
        body = block.group(1)
        items = list(_CHOICE_ITEM_RE.finditer(body))
        if len(items) < 2:
            continue
        for index, item in enumerate(items):
            end = items[index + 1].start() if index + 1 < len(items) else len(body)
            option = body[item.end():end].strip()
            if not _nonempty_option(option):
                errors.append("choice_empty_option")
                details.append(f"选项异常：第 {index + 1} 个 \\item 后没有内容")

    # Legacy imports often store one option per line without a choices block.
    if explicit_choice_type and not blocks:
        markers = list(_INLINE_OPTION_MARKER_RE.finditer(content))
        labels = [str(match.group(1) or match.group(2)).upper() for match in markers]
        if len(markers) >= 2:
            for index, marker in enumerate(markers):
                end = markers[index + 1].start() if index + 1 < len(markers) else len(content)
                option = content[marker.end():end]
                # A repeated label at the beginning of an option is a doubled
                # marker, not option content.
                repeated = re.match(
                    r"\s*(?:\(([A-D])\)|([A-D])\s*[.、．:：)])",
                    option,
                    re.IGNORECASE,
                )
                if repeated and str(repeated.group(1) or repeated.group(2)).upper() == labels[index]:
                    errors.append("choice_duplicate_label")
                    details.append(f"选项异常：{labels[index]} 选项标号重复")
                    option = option[repeated.end():]
                if not _nonempty_option(option):
                    errors.append("choice_empty_option")
                    details.append(f"选项异常：{labels[index]} 选项标号后没有内容")
            duplicates = sorted({label for label in labels if labels.count(label) > 1})
            if duplicates:
                errors.append("choice_duplicate_label")
                details.append("选项异常：重复的选项标号 " + ", ".join(duplicates))

    if explicit_choice_type and not blocks:
        repeated_sequence = re.search(
            r"(?im)^\s*A\s*[.、．]?\s+B\s*[.、．]?\s+C\s*[.、．]?\s+D\s*[.、．]?\s*$",
            content,
        )
        if repeated_sequence:
            errors.append("choice_repeated_labels")
            details.append("选项异常：题目中出现独立的 A、B、C、D 重复标号行")

    return list(dict.fromkeys(errors)), details


def _check_image(reference: str, uploads_dir: str | Path, url_prefix: str) -> str:
    try:
        path = resolve_upload_asset(
            reference,
            uploads_dir=uploads_dir,
            url_prefix=url_prefix,
            require_file=True,
        )
        stat = path.stat()
        return _decode_image_status(str(path), int(stat.st_mtime_ns), int(stat.st_size))
    except (AssetSecurityError, FileNotFoundError):
        return "image_missing"
    except Exception:
        return "image_corrupt"


@lru_cache(maxsize=20000)
def _decode_image_status(path: str, modified_ns: int, size: int) -> str:
    del modified_ns, size
    try:
        with Image.open(path) as image:
            image.verify()
        with Image.open(path) as image:
            image.load()
    except FileNotFoundError:
        return "image_missing"
    except Exception:
        return "image_corrupt"
    return ""


def _format_text_diagnostics(text: str) -> tuple[bool, str | None, str | None]:
    """Find visible OCR/review placeholders that need manual attention."""

    value = str(text or "")
    question_marks = _CONSECUTIVE_QUESTION_MARKS_RE.search(value)
    review_marker = _FORMULA_REVIEW_MARKER_RE.search(value)
    return (
        bool(question_marks),
        question_marks.group(0) if question_marks else None,
        review_marker.group(0) if review_marker else None,
    )


def check_question_format(
    question: Any,
    *,
    uploads_dir: str | Path,
    url_prefix: str = "/static/uploads",
) -> dict[str, Any]:
    """Return stable issue codes and human-readable evidence for one question."""

    content = _value(question, "content")
    answer = _value(question, "answer_markdown")
    errors: list[str] = []
    details: list[str] = []

    if has_manual_format_issue(question):
        errors.append("manual_format_issue")
        details.append("人工标记：格式有问题")

    formula_diagnostics = diagnose_question_formulas(content, answer)
    has_question_marks = False
    question_mark_evidence: str | None = None
    has_formula_review_marker = False
    formula_review_evidence: str | None = None
    for value in (content, answer):
        found_question_marks, question_marks, review_marker = _format_text_diagnostics(value)
        if found_question_marks and not has_question_marks:
            has_question_marks = True
            question_mark_evidence = question_marks
        if review_marker and not has_formula_review_marker:
            has_formula_review_marker = True
            formula_review_evidence = review_marker

    if has_question_marks:
        errors.append("consecutive_question_marks")
        details.append(f"文本待核对：检测到连续问号“{question_mark_evidence or '??'}”")
    if has_formula_review_marker:
        errors.append("formula_review_marker")
        details.append(f"公式待核对：检测到“{formula_review_evidence or '公式待核对'}”标记")

    formula_errors = [
        error
        for error in (_formula_error(content), _formula_error(answer))
        if error
    ]
    formula_errors.extend(
        str(issue.get("message") or "公式结构异常")
        for issue in formula_diagnostics.get("issues") or []
    )
    formula_errors = list(dict.fromkeys(formula_errors))
    if formula_errors and not _formula_error_is_ignored(question):
        errors.append("formula")
        details.append(f"公式：{formula_errors[0]}")

    choice_errors, choice_details = _choice_diagnostics(
        _value(question, "question_type"), content
    )
    errors.extend(choice_errors)
    details.extend(choice_details)

    references = _image_references(content) + _image_references(answer)
    references.extend(_visible_image_paths(question))
    unique_references = list(dict.fromkeys(references))
    image_errors: list[str] = []
    for reference in unique_references:
        issue = _check_image(reference, uploads_dir, url_prefix)
        if issue and issue not in image_errors:
            image_errors.append(issue)
    errors.extend(image_errors)
    details.extend(
        "图片：文件不存在或已丢失" if issue == "image_missing" else "图片：文件损坏或无法解码"
        for issue in image_errors
    )

    content_references = _image_references(content)
    visible_paths = _visible_image_paths(question)
    has_question_figure = bool(content_references or visible_paths)
    reference_match = next(
        (
            match
            for pattern in _FIGURE_REFERENCE_PATTERNS
            for match in pattern.finditer(content)
        ),
        None,
    )
    if reference_match and not has_question_figure:
        errors.append("figure_without_image")
        evidence = reference_match.group(0).strip()
        details.append(f"可能缺图：题干提到“{evidence}”，但题干没有可见图片")

    diagram_match = _DIAGRAM_INSTRUCTION_RE.search(content)
    if diagram_match and not has_question_figure:
        errors.append("diagram_instruction_review")
        evidence = diagram_match.group(0).strip()
        details.append(f"可能需要核对图示：检测到“{evidence}”，请确认这是作图要求还是漏图")

    return {
        "errors": list(dict.fromkeys(errors)),
        "details": details,
    }


def matches_format_filter(report: dict[str, Any], filter_name: str) -> bool:
    errors = set(report.get("errors") or [])
    if filter_name == "any":
        return bool(errors)
    if filter_name == "image":
        return bool(errors & {"image_missing", "image_corrupt", "figure_without_image", "diagram_instruction_review"})
    if filter_name == "choice":
        return bool(errors & {"choice_empty_option", "choice_duplicate_label", "choice_repeated_labels"})
    return filter_name in errors
