import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import threading
import zipfile
from collections import OrderedDict
from io import BytesIO
from sqlalchemy.orm import Session
from mathbank.database import Question, Paper, PaperQuestion, QuestionCurriculum
from mathbank.paths import TEMPLATES_DIR
from mathbank.question_types import PAPER_TYPE_ORDER, custom_type_labels, is_written_question_type, paper_type_order
from mathbank.latex_diagnostics import build_local_latex_diagnostic
from mathbank import handout_text
from mathbank import latex_symbols
from mathbank.asset_security import AssetSecurityError, resolve_upload_asset

# In-memory LRU cache for compiled PDF bytes
_PDF_CACHE_LOCK = threading.Lock()
_PDF_CACHE = OrderedDict()  # key -> (pdf_bytes, log_or_err)
_MAX_PDF_CACHE_SIZE = 20

# Only these known, offline TeX Live packages may be inserted automatically.
# A model response can never add a package to this allowlist at runtime.
_AUTO_LATEX_PACKAGES = frozenset({
    "amsmath",
    "cancel",
    "extarrows",
    "graphicx",
    "mathtools",
    "mhchem",
    "siunitx",
    "yhmath",
})
_MAX_AUTO_PACKAGE_REPAIRS = 3

_FIGURE_SIZE_LIMITS = {
    "small": ("5.0cm", "4.0cm"),
    "medium": ("8.0cm", "6.0cm"),
    "large": ("11.0cm", "8.0cm"),
}
_DEFAULT_FIGURE_MAX_HEIGHT = "6.0cm"


from mathbank import teacher_portal

def _normalize_figure_size(value: object) -> str:
    figure_size = str(value or "auto").strip().lower()
    return figure_size if figure_size in {"auto", *_FIGURE_SIZE_LIMITS} else "auto"


def _figure_height_limit_cm(figure_size: str) -> float:
    height = (
        _DEFAULT_FIGURE_MAX_HEIGHT
        if figure_size == "auto"
        else _FIGURE_SIZE_LIMITS[figure_size][1]
    )
    return float(height.removesuffix("cm"))


def _bounded_includegraphics(filename: str, width: str, height: str) -> str:
    """Render an image within both its requested cap and the current line box."""

    image = (
        rf"\includegraphics[max width={width},max height={height},keepaspectratio]"
        rf"{{{filename}}}"
    )
    return rf"\adjustbox{{max width=\linewidth}}{{{image}}}"


def _bounded_tikz(
    tikz_code: str,
    *,
    figure_size: str,
    figure_align: str,
) -> str:
    """Keep right-side TikZ safe while allowing explicit larger lower figures."""

    if figure_size == "auto":
        # Preserve the historical automatic TikZ width while still respecting
        # the active line/minipage box and a finite vertical budget.
        resized = rf"\resizebox{{4.5cm}}{{!}}{{{tikz_code}}}"
        return (
            rf"\adjustbox{{max width=\linewidth,max height={_DEFAULT_FIGURE_MAX_HEIGHT},"
            rf"keepaspectratio}}{{{resized}}}"
        )

    width, height = _FIGURE_SIZE_LIMITS[figure_size]
    if figure_align == "right":
        width = "5.0cm"
    bounded = (
        rf"\adjustbox{{max width={width},max height={height},keepaspectratio}}"
        rf"{{{tikz_code}}}"
    )
    return rf"\adjustbox{{max width=\linewidth}}{{{bounded}}}"


def build_restricted_tex_environment(output_dir: str) -> dict[str, str]:
    """Build a minimal kpathsea policy for compiling untrusted question TeX."""

    env = os.environ.copy()
    # ``p`` forbids absolute and parent-directory input/output while keeping
    # normal TeX tree package lookup available.  TEXMFOUTPUT pins generated
    # artifacts to the per-request temporary directory.
    env["openin_any"] = "p"
    env["openout_any"] = "p"
    env["TEXMFOUTPUT"] = os.path.abspath(output_dir)
    # XeLaTeX runs with a temporary working directory, so it cannot find the
    # bundled exam-zh class unless the project template directory is part of
    # its search path. Keep the empty trailing component so Kpathsea/MiKTeX
    # still searches its normal installed TeX trees for standard packages.
    template_dir = str((TEMPLATES_DIR / "exam-zh").resolve())
    configured_texinputs = env.get("TEXINPUTS", "")
    env["TEXINPUTS"] = f"{template_dir}{os.pathsep}{configured_texinputs}"
    return env

# Constants for question type labels
TYPE_LABELS = {
    "single_choice": "单项选择题",
    "multi_choice": "多项选择题",
    "fill_in_blank": "填空题",
    "detailed_answer": "解答题"
}

TYPE_ORDER = PAPER_TYPE_ORDER

def clean_choice_stem_parentheses(text: str) -> str:
    """清洗选择题末尾的空括号，并保持数学定界符平衡。

    OCR 可能会把空括号识别为 ``$(\\quad)$`` 或 ``（$\\quad$）``。
    这些定界符必须和括号一起移除，否则会遗留孤立的 ``$$``
    并让 XeLaTeX 后续一直处于数学模式。
    """
    if not text:
        return ""
    text = text.strip()

    blank = r'(?:\\quad|\\qquad|\\hspace\{[^{}]*\}|[\s\xa0\u3000_])*'
    plain_parens = rf'[\(（]\s*{blank}\s*[\)）]'
    math_wrapped_parens = rf'\$\s*{plain_parens}\s*\$'
    math_inside_parens = rf'[\(（]\s*\$\s*{blank}\s*\$\s*[\)）]'
    pattern = (
        rf'(?:[\s\xa0\u3000]*(?:{math_wrapped_parens}|'
        rf'{math_inside_parens}|{plain_parens}))+[\s\xa0\u3000]*$'
    )
    cleaned = re.sub(pattern, '', text).strip()
    cleaned = re.sub(r'\\paren\b', '', cleaned).strip()

    # 仅在未闭合的数学内容后补 "$"。若末尾本身就是孤立 "$"，
    # 直接移除；追加另一个 "$" 会把它变成未闭合的行间数学定界符 "$$"。
    dollars = list(re.finditer(r'(?<!\\)\$', cleaned))
    if len(dollars) % 2 != 0:
        last_dollar = dollars[-1]
        if cleaned[last_dollar.end():].strip():
            cleaned += "$"
        else:
            cleaned = cleaned[:last_dollar.start()].rstrip()

    return cleaned

def format_stem_paragraphs(stem_text: str) -> str:
    r"""
    Safely assemble question stem lines into coherent LaTeX paragraphs.
    1. Preserves explicit double line breaks (empty lines) intended by the user.
    2. Identifies sub-question & note starts ONLY at line start (e.g. (1), (2), (a), (b), ①, ②, 注：, 提示：),
       placing each into a separate LaTeX paragraph with standard 2em indentation.
    3. Keeps block LaTeX environments (e.g. \begin{...}, \end{...}, $$) intact without inline space merging.
    4. Recombines single line breaks inside the same paragraph into a space for continuous TeX wrapping.
    """
    if not stem_text:
        return ""
        
    lines_list = stem_text.split('\n')
    paragraphs = []
    current_para = []

    for line in lines_list:
        line_str = line.strip()
        
        # 遇到显式空行，代表原作者故意留下的独立段落，直接收尾当前段落
        if not line_str:
            if current_para:
                paragraphs.append(" ".join(current_para))
                current_para = []
            continue
            
        # 判定是否为小问或独立提示/注记开头
        is_sub_start = bool(re.match(r'^([（(]?[0-9a-zA-Z一二三四五六七八九十]+[）\.\)]|①|②|③|④|⑤|【|注[:：]|提示[:：])', line_str))
        # 判定是否为独立块级 TeX 环境
        is_block_env = bool(re.match(r'^(\$\||\\begin\{|\\end\{)', line_str))
        
        if (is_sub_start or is_block_env) and current_para:
            paragraphs.append(" ".join(current_para))
            current_para = [line_str]
        else:
            current_para.append(line_str)

    if current_para:
        paragraphs.append(" ".join(current_para))

    return "\n\n".join(paragraphs)

_MARKDOWN_IMAGE_RE = re.compile(
    r'!\[.*?\]\((?:/static/uploads/|static/uploads/|/uploads/|uploads/)?([^)]+)\)'
)


def _should_preserve_inline_image_positions(content: str) -> bool:
    """Keep images anchored when authored content continues after the first one.

    A trailing image or trailing cluster remains eligible for the historical
    ``figure_align`` layout.  Images inside tables, between sub-questions, or
    before later explanatory text must stay where the author inserted them.
    """

    text = str(content or "")
    matches = list(_MARKDOWN_IMAGE_RE.finditer(text))
    if not matches:
        return False
    trailing = _MARKDOWN_IMAGE_RE.sub("", text[matches[0].start():]).strip()
    return bool(trailing)


def _tikz_image_key(path: str) -> str:
    """Match upload URL aliases without conflating files in different folders."""
    return re.sub(r"^/?(?:static/)?uploads/", "", str(path or "").strip())


def _inline_tikz_sources(content: str, assets: list, legacy_code: str) -> dict[str, str]:
    sources = {}
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        key = _tikz_image_key(asset.get("image_path"))
        code = str(asset.get("tikz_code") or "").strip()
        if key and code:
            sources[key] = code

    # Old records have one source but no explicit image/source association.
    # Only infer it when there is exactly one distinct rendered TikZ image.
    if not assets and legacy_code:
        candidates = {
            _tikz_image_key(path)
            for path in _MARKDOWN_IMAGE_RE.findall(content)
            if os.path.basename(path).startswith("tikz_")
        }
        if len(candidates) == 1:
            sources[candidates.pop()] = legacy_code
    return sources


def _image_is_inside_table_environment(content: str, position: int) -> bool:
    prefix = content[:position]
    table_environments = (
        "tabular",
        "tabular*",
        "tabularx",
        "longtable",
        "tblr",
        "longtblr",
        "talltblr",
    )
    return any(
        prefix.rfind(rf"\begin{{{environment}}}")
        > prefix.rfind(rf"\end{{{environment}}}")
        for environment in table_environments
    )


def _read_balanced_latex_group(source: str, start: int) -> tuple[str, int] | None:
    if start >= len(source) or source[start] != "{":
        return None
    depth = 0
    index = start
    while index < len(source):
        if source[index] == "\\" and index + 1 < len(source):
            index += 2
            continue
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[start + 1:index], index + 1
        index += 1
    return None


def _bound_full_width_multicolumns(body: str) -> str:
    source = str(body or "")
    command = r"\multicolumn"
    output: list[str] = []
    cursor = 0
    while True:
        start = source.find(command, cursor)
        if start < 0:
            output.append(source[cursor:])
            break
        output.append(source[cursor:start])
        group_cursor = start + len(command)
        groups: list[tuple[str, int]] = []
        valid = True
        for _ in range(3):
            while group_cursor < len(source) and source[group_cursor].isspace():
                group_cursor += 1
            group = _read_balanced_latex_group(source, group_cursor)
            if group is None:
                valid = False
                break
            groups.append(group)
            group_cursor = group[1]
        if not valid or groups[0][0].strip() != "3":
            output.append(command)
            cursor = start + len(command)
            continue

        original_spec = groups[1][0].strip()
        alignment = (
            r"\raggedright\arraybackslash"
            if "l" in original_spec.lower()
            else r"\raggedleft\arraybackslash"
            if "r" in original_spec.lower()
            else r"\centering\arraybackslash"
        )
        left_rule = "|" if original_spec.startswith("|") else ""
        right_rule = "|" if original_spec.endswith("|") else ""
        bounded_spec = (
            left_rule
            + rf">{{{alignment}}}p{{\dimexpr\linewidth-2\tabcolsep-2\arrayrulewidth\relax}}"
            + right_rule
        )
        output.append(
            rf"\multicolumn{{3}}{{{bounded_spec}}}{{{groups[2][0]}}}"
        )
        cursor = groups[2][1]
    return "".join(output)


_MATH_SPAN_FOR_PERCENT_RE = re.compile(
    r"(?<!\\)\$\$[\s\S]*?(?<!\\)\$\$"
    r"|(?<!\\)\$(?:[^$\\]|\\.)*?(?<!\\)\$"
)


def _escape_unescaped_percent(text: str) -> str:
    """Normalize imported text before typesetting."""

    if not text or "%" not in text:
        return text
    parts: list[str] = []
    cursor = 0
    for match in _MATH_SPAN_FOR_PERCENT_RE.finditer(text):
        parts.append(_escape_percent_outside_math(text[cursor:match.start()]))
        parts.append(re.sub(r"(?<!\\)%", r"\\%", match.group(0)))
        cursor = match.end()
    parts.append(_escape_percent_outside_math(text[cursor:]))
    return "".join(parts)


_FILLIN_KEYWORD_RE = re.compile(r"\\fillin(?![A-Za-z@])(?=\s*[^\s\{\[\*])")


def _terminate_fillin_macros(text: str) -> str:
    """Normalize imported text before typesetting."""

    if not text or "\\fillin" not in text:
        return text
    return _FILLIN_KEYWORD_RE.sub(lambda _match: "\\fillin{}", text)


def _escape_percent_outside_math(chunk: str) -> str:
    if not chunk:
        return chunk
    # A line that already starts with a comment marker is documentation we emit
    # ourselves (for example the disabled \notice block); escaping would turn
    # the whole block into typeset text.
    lines = chunk.split("\n")
    escaped = []
    for line in lines:
        if line.lstrip().startswith("%"):
            escaped.append(line)
        else:
            escaped.append(re.sub(r"(?<!\\)%", r"\\%", line))
    return "\n".join(escaped)


_BARE_UNDERSCORE_RUN_RE = re.compile(r"(?<!\\)_{1,}")
# Arguments of these commands are file names or labels, never prose, so their
# underscores must stay exactly as they are (``handout_teacher_<hash>.png``).
_UNDERSCORE_PROTECTED_RE = re.compile(
    r"\\(?:includegraphics|label|ref|eqref|cite|url|href|input|include"
    r"|begin|end|graphicspath|tikzset|pgfplotsset)(?:\[[^\]]*\])?\{[^{}]*\}"
)


def _escape_prose_underscores(text: str) -> str:
    """Normalize imported text before typesetting."""

    if not text or "_" not in text:
        return text
    protected: list[str] = []

    def mask(match: re.Match) -> str:
        protected.append(match.group(0))
        return f"MATHBANKPROTECTED{len(protected) - 1}X"

    masked = _UNDERSCORE_PROTECTED_RE.sub(mask, text)
    parts: list[str] = []
    cursor = 0
    for match in _MATH_SPAN_FOR_PERCENT_RE.finditer(masked):
        parts.append(_convert_prose_underscores(masked[cursor:match.start()]))
        parts.append(match.group(0))
        cursor = match.end()
    parts.append(_convert_prose_underscores(masked[cursor:]))
    restored = "".join(parts)
    for index, value in enumerate(protected):
        restored = restored.replace(f"MATHBANKPROTECTED{index}X", value)
    return restored


def _convert_prose_underscores(chunk: str) -> str:
    if not chunk or "_" not in chunk:
        return chunk

    def replace(match: re.Match) -> str:
        width = min(3.5, max(1.0, len(match.group(0)) * 0.3))
        return r"\underline{\hspace{%.1fcm}}" % width

    return _BARE_UNDERSCORE_RUN_RE.sub(replace, chunk)


def _normalize_simple_three_column_tables(content: str) -> str:
    """Give OCR-style three-column comparison tables bounded wrapping columns."""

    pattern = re.compile(
        r"\\begin\{tabular\}\s*\{(?P<spec>[^{}]*)\}"
        r"(?P<body>[\s\S]*?)\\end\{tabular\}",
        re.IGNORECASE,
    )

    def replace(match: re.Match) -> str:
        normalized_spec = re.sub(r"\s+", "", match.group("spec"))
        if normalized_spec != "|c|c|c|":
            return match.group(0)
        column_spec = (
            r"|>{\centering\arraybackslash}m{4em}"
            r"|>{\centering\arraybackslash}X"
            r"|>{\centering\arraybackslash}X|"
        )
        body = _bound_full_width_multicolumns(match.group("body"))
        return (
            rf"\noindent\begin{{tabularx}}{{\linewidth}}{{{column_spec}}}"
            f"{body}"
            r"\end{tabularx}"
        )

    return pattern.sub(replace, content)


def clean_content_for_latex(
    content: str,
    q_type: str = "",
    is_answer: bool = False,
    preserve_image_positions: bool = False,
    tikz_sources: dict[str, str] | None = None,
) -> str:
    r"""
    Clean markdown/LaTeX question content for exam-zh LaTeX document export based on 试卷类模板.tex.
    Preserves math delimiters $...$ and $$...$$, tikz code, and handles choices & \paren environments.
    """
    if not content:
        return ""
    
    text = content.strip()
    text = handout_text.repair_stray_math_brace(text)
    # Restore rendered TikZ only after all prose/table/choice transformations.
    # Otherwise paragraph joining can make a '%' comment swallow drawing code.
    tikz_blocks = {}
    token_prefix = "MATHBANKTIKZ" + hashlib.sha256(text.encode()).hexdigest()
    while token_prefix in text or any(token_prefix in code for code in (tikz_sources or {}).values()):
        token_prefix += "X"
    
    # 如果是选择题，先清洗题干末尾残留的全角/半角供填答空括号，避免与右侧 \paren 生成括号重叠
    if q_type in ["single_choice", "multi_choice"] or r"\begin{choices}" in text or re.search(r'^\s*[-*]?\s*[A-D][\.、\s]', text, re.MULTILINE):
        text = clean_choice_stem_parentheses(text)
    
    # If TikZ code is present in text, remove ANY markdown image tags ![](...) to avoid duplicate image rendering
    if r"\begin{tikzpicture}" in text and not preserve_image_positions:
        text = re.sub(r'!\[.*?\]\([^)]+\)', '', text)

    # Convert Markdown images ![](/static/uploads/xxx.png) or ![](uploads/xxx.png) to \includegraphics{...}
    def replace_img(match):
        img_path = match.group(1)
        base_name = os.path.basename(img_path)
        inside_table = _image_is_inside_table_environment(text, match.start())
        code = (tikz_sources or {}).get(_tikz_image_key(img_path))
        if code:
            if r"\begin{tikzpicture}" not in code:
                code = "\\begin{tikzpicture}\n" + code + "\n\\end{tikzpicture}"
            if inside_table:
                rendered = (
                    r"\adjustbox{valign=m,margin=0pt 3pt}{"
                    r"\adjustbox{max width=\linewidth,max height=4.0cm,keepaspectratio}{"
                    + code + "\n}}"
                )
            else:
                rendered = (
                    "\\begin{center}\n"
                    r"\adjustbox{max width=\linewidth}{"
                    r"\adjustbox{max width=9.0cm,max height=6.0cm,keepaspectratio}{"
                    + code + "\n}}\n\\end{center}"
                )
            token = f"{token_prefix}N{len(tikz_blocks)}END"
            tikz_blocks[token] = rendered
            return token if inside_table else "\n" + token + "\n"
        if inside_table:
            return (
                r"\adjustbox{valign=m,margin=0pt 3pt}{"
                rf"\includegraphics[max width=\linewidth,max height=4.0cm,keepaspectratio]{{{base_name}}}"
                r"}"
            )
        if preserve_image_positions:
            return (
                "\n\\begin{center}\n"
                rf"\includegraphics[max width=9.0cm,max height=6.0cm,keepaspectratio]{{{base_name}}}"
                "\n\\end{center}\n"
            )
        return f"\n\\begin{{center}}\n\\includegraphics[max width=0.85\\linewidth]{{{base_name}}}\n\\end{{center}}\n"
    
    text = _MARKDOWN_IMAGE_RE.sub(replace_img, text)
    text = _normalize_simple_three_column_tables(text)
    
    # Check choices formatting: if markdown list like - A. xx - B. xx, convert to \begin{choices}
    if r"\begin{choices}" not in text and re.search(r'^\s*[-*]?\s*[A-D][\.、\s]', text, re.MULTILINE):
        lines = text.split('\n')
        stem_lines = []
        choices_items = []
        for line in lines:
            m = re.match(r'^\s*[-*]?\s*([A-D])[\.、\s]+(.*)', line)
            if m:
                choices_items.append(f"    \\item {m.group(2).strip()}")
            else:
                if not choices_items:
                    stem_lines.append(line)
                else:
                    stem_lines.append(line)
        if choices_items:
            choices_block = "  \\begin{choices}\n" + "\n".join(choices_items) + "\n  \\end{choices}"
            text = "\n".join(stem_lines).strip() + "\n" + choices_block

    # Normalize imported one-line choices: exam-zh's choices environment
    # captures and splits on \item, but it is safest when each \item starts a
    # fresh line (some imported Markdown produces \begin{choices} \item ...).
    def _normalize_choices_block(match):
        body = match.group(1)
        body = re.sub(r"\s*(\\item\*?)\s*", lambda item: "\n" + item.group(1) + " ", body).strip()
        return "\\begin{choices}\n" + body + "\n\\end{choices}"

    text = re.sub(
        r"\\begin\{choices\}(.*?)\\end\{choices\}",
        _normalize_choices_block,
        text,
        flags=re.S,
    )

    # For choice questions (single_choice, multi_choice), ensure \paren is present before \begin{choices} if not already present
    if q_type in ["single_choice", "multi_choice"]:
        if r"\begin{choices}" in text:
            parts = text.split(r"\begin{choices}", 1)
            stem = clean_choice_stem_parentheses(parts[0])
            rest = r"\begin{choices}" + parts[1]
            stem += r" \paren"
            text = stem + "\n  " + rest
        else:
            stem = clean_choice_stem_parentheses(text)
            text = stem + r" \paren"

    if is_answer:
        # 解答/解析步骤（is_answer=True）：在带小问/解答步骤前自动补全空行
        text = re.sub(r'([^\n])\n(?=[（(]?[0-9一二三四五六七八九十]+[）\.\)]|解[:：]|证明[:：]|因为|所以|故|又因为|由|综上|因此|得|【)', r'\1\n\n', text)
    else:
        # 题干文本处理：安全地按行首拆分与段落重组
        text = format_stem_paragraphs(text)

    # `\fillin千克` is one undefined control word under xeCJK, so close the
    # macro before the CJK text that follows it.
    text = _terminate_fillin_macros(text)

    # Prose `_` is TeX's subscript operator; filler blanks must become rules.
    text = _escape_prose_underscores(text)

    # `%` is a comment character in TeX math mode too, so `$97%$` comments out
    # the closing `$` and the paper fails with `Missing $ inserted`. Escape bare
    # percents before TikZ is restored so drawing sources stay untouched.
    text = _escape_unescaped_percent(text)

    # Unicode 数学符号（∠ ⊥ △ ≌ ∵ ∴ ≤ …）在 XeLaTeX 里没有字形，正文会印成
    # U+FFFF 豆腐块（2026-11-17「垂直符号打印后消失」）。换成等价的 LaTeX 命令；
    # 放在 TikZ 还原之前之后都安全，因为 TikZ 源码里不会出现这些字符。
    text = latex_symbols.normalize(text)

    for token, rendered in tikz_blocks.items():
        text = text.replace(token, rendered)

    # format_stem_paragraphs() may rejoin lines; re-apply the choices newline
    # normalization as the final step before emitting the question.
    def _normalize_choices_block_final(match):
        body = match.group(1)
        body = re.sub(r"\s*(\\item\*?)\s*", lambda item: "\n" + item.group(1) + " ", body).strip()
        return "\\begin{choices}\n" + body + "\n\\end{choices}"

    text = re.sub(
        r"\\begin\{choices\}(.*?)\\end\{choices\}",
        _normalize_choices_block_final,
        text,
        flags=re.S,
    )
    return text

def _escape_paper_type_label(value: str) -> str:
    replacements = {
        "\\": r"\textbackslash{}", "{": r"\{", "}": r"\}",
        "&": r"\&", "%": r"\%", "#": r"\#", "_": r"\_",
        "$": r"\textdollar{}", "^": r"\textasciicircum{}", "~": r"\textasciitilde{}",
    }
    return "".join(replacements.get(char, char) for char in value)


def _escape_mixed_latex_content(value: str) -> str:
    """Escape prose while preserving explicitly delimited math in handout text."""
    source = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    output: list[str] = []
    plain: list[str] = []

    def flush_plain() -> None:
        if plain:
            escaped = _escape_paper_type_label("".join(plain))
            output.append(escaped.replace("\n", r"\\"))
            plain.clear()

    index = 0
    while index < len(source):
        opener = closer = ""
        display = False
        if source.startswith("$$", index):
            opener = closer = "$$"
            display = True
        elif source.startswith(r"\[", index):
            opener, closer, display = r"\[", r"\]", True
        elif source.startswith(r"\(", index):
            opener, closer = r"\(", r"\)"
        elif source[index] == "$" and (index == 0 or source[index - 1] != "\\"):
            opener = closer = "$"
        if opener:
            end = source.find(closer, index + len(opener))
            while end >= 0 and end > index and source[end - 1] == "\\":
                end = source.find(closer, end + len(closer))
            if end >= 0:
                flush_plain()
                formula = source[index + len(opener):end]
                math_body = (r"\displaystyle " if display else "") + formula
                output.append(r"\(" + math_body + r"\)")
                index = end + len(closer)
                continue
        plain.append(source[index])
        index += 1
    flush_plain()
    return "".join(output)


def build_latex_document(
    title: str,
    subtitle: str,
    paper_type: str,
    questions_data: list,
    include_answers: bool = False,
    show_secret: bool = True,
    show_notice: bool = True,
    question_types: list | None = None,
    section_order: list | None = None,
    content_blocks: list | None = None,
) -> str:
    """
    Generate LaTeX source code based on exam-zh document class matching 试卷类模板.tex.
    questions_data: list of dicts with keys 'question' (Question dict) and 'score' (int).
    """
    paper_title = str(title or "").strip() or "2025 年普通高等学校招生全国统一考试(模拟卷)"
    sub_title = str(subtitle or "").strip()
    
    total_q_count = len(questions_data)
    total_score_sum = sum(q.get("score", 5) for q in questions_data)
    
    lines = []
    lines.append(r"\let\stop\empty")
    # Fandol ships with TeX Live and avoids platform-specific ctex font names
    # such as STHeiti, which XeLaTeX may fail to resolve on macOS.
    standard = os.getenv("MATHBANK_PAPER_CLASS", "ctexart") != "exam-zh"
    if standard:
        lines.extend([r"\documentclass[UTF8,fontset=fandol,a4paper]{ctexart}", r"\usepackage{amsmath,amssymb,bm,enumitem,geometry,tikz,etoolbox}", r"\geometry{margin=2.1cm}",
                      r"\newcounter{workbenchquestion}\setcounter{workbenchquestion}{1}",
                      r"\newenvironment{question}{\par\noindent\textbf{\arabic{workbenchquestion}. }\stepcounter{workbenchquestion}}{\par\medskip}",
                      r"\newenvironment{problem}[1][]{\begin{question}}{\end{question}}",
                      r"\newenvironment{choices}{\begin{enumerate}[label=\Alph*.]}{\end{enumerate}}",
                      r"\newenvironment{solution}{\par\noindent\textbf{解：}}{\par}",
                      r"\newenvironment{notice}{\begin{itemize}}{\end{itemize}}",
                      r"\providecommand{\paren}{（\quad）}", r"\NewDocumentCommand{\fillin}{s o g}{\underline{\hspace{1.5cm}}}",
                      r"\author{}\date{}"])
    else:
        lines.append(r"\documentclass[fontset=fandol,font=lm,math-font=lm]{exam-zh}")
    # Stable high-school mathematics baseline. Keep packages that alter core
    # math semantics (for example physics/unicode-math) out of this default.
    lines.append(r"\usepackage{amsmath,mathtools,cancel,cases,mhchem,siunitx,extarrows}")
    # exam-zh uses unicode-math, which rejects the legacy bm package. Preserve
    # imported \bm{...} formulas through the native unicode-math equivalent.
    lines.append(r"\providecommand{\bm}[1]{\symbf{#1}}")
    # Some imported Markdown uses \item inside exam-zh's choices environment.
    # The environment captures and splits on \item before typesetting, but TeX
    # still requires the control sequence to exist while scanning the body.
    lines.append(r"\providecommand{\item}{}")
    # exam-zh 0.3 uses \IfBlankTF from newer LaTeX3; Debian TeX Live 2022
    # lacks it. etoolbox's \ifblank is a compatible fallback.
    lines.append(r"\providecommand{\IfBlankTF}[3]{\ifblank{#1}{#2}{#3}}")
    # The browser protects raw angle brackets in math with \lt / \gt so HTML
    # parsing cannot treat them as tags. Restore their relation-operator
    # semantics in exported TeX, including older exam-zh installations.
    lines.append(r"\providecommand{\lt}{\mathrel{<}}")
    lines.append(r"\providecommand{\gt}{\mathrel{>}}")
    # ▱ / ◆ 这类符号在 TeX 自带字体里没有字形；见 mathbank.latex_symbols。
    lines.extend(latex_symbols.preamble().splitlines())
    # Tables: standard/aligned columns, three-line tables, adaptive width,
    # long tables, merged cells, diagonal headers, colored cells and tblr.
    lines.append(r"\usepackage{array,booktabs,tabularx,longtable,multirow,makecell,diagbox,colortbl,tabularray,threeparttable}")
    lines.append(r"\UseTblrLibrary{booktabs}")
    lines.append(r"\usepackage{tkz-euclide}")
    # Editable drawings were compiled in the workbench with these libraries.
    # Keep them available when exporting their source instead of the preview PNG.
    if any(
        q.get("content_tikz_assets") or q.get("tikz_code")
        or r"\begin{tikzpicture}" in str(q.get("content") or "")
        for q in (item.get("question", {}) for item in questions_data)
    ):
        lines.append(r"\usepackage{pgfplots}")
        lines.append(r"\pgfplotsset{compat=1.16}")
        lines.append(
            r"\usetikzlibrary{patterns,calc,positioning,intersections,arrows,"
            r"shapes.geometric,through,decorations.pathmorphing,arrows.meta,quotes,"
            r"mindmap,shapes.symbols,shapes.arrows,automata,angles,3d,trees,shadows,"
            r"shapes.callouts,decorations.pathreplacing,decorations.markings}"
        )
    lines.append(r"\usepackage{lastpage}")
    # Keep the first large detached figure away from the physical page edge
    # without adding another TeX package to the portable runtime contract.
    lines.append(
        r"\newcommand{\mathbankneedspace}[1]{\par\begingroup\dimen0=#1\relax"
        r"\ifdim\pagegoal<\maxdimen\ifdim\dimexpr\pagegoal-\pagetotal\relax<\dimen0"
        r"\newpage\fi\fi\endgroup}"
    )
    lines.append(r"\usepackage{caption}")
    lines.append(r"\usepackage{wrapfig}")
    lines.append(r"\usepackage{graphicx}")
    # Exported source packages keep figures in images/.  The ./ fallback keeps
    # the same source compatible with the in-app compiler's temporary layout.
    lines.append(r"\graphicspath{{images/}{./}}")
    # clean_content_for_latex emits the adjustbox-provided `max width` key for
    # Markdown images.  `export` makes that key available to \includegraphics.
    lines.append(r"\usepackage[export]{adjustbox}")
    if not standard:
        lines.append(r"\examsetup{")
        lines.append(r"  page/size=a4paper,")
        lines.append(r"  paren/show-paren=true,")
        if include_answers:
            lines.append(r"  paren/show-answer=true,")
            lines.append(r"  fillin/show-answer=true,")
            lines.append(r"  solution/show-solution=show-stay,")
        else:
            lines.append(r"  paren/show-answer=false,")
            lines.append(r"  fillin/show-answer=false,")
        lines.append(r"  font      = lm,")
        lines.append(r"  math-font = lm,")
        lines.append(r"  fillin/no-answer-type=none")
        lines.append(r"}")
    lines.append(r"\newcommand{\customcurve}[1][1]{%")
    lines.append(r"  \tikz[baseline,yshift=3,scale=0.05,thick,line width=0.8pt,")
    lines.append(r"        line cap=round, domain=-1:2.832, samples=300]{")
    lines.append(r"    \draw plot (\x,{sqrt(16/(\x+2)^2 - (\x-2)^2)});")
    lines.append(r"    \draw plot (\x,{-sqrt(16/(\x+2)^2 - (\x-2)^2)});")
    lines.append(r"    }")
    lines.append(r"}")
    lines.append(r"\everymath{\displaystyle}")
    lines.append("")
    lines.append(f"\\title{{{paper_title}}}")
    if not standard:
        lines.append(r"\subject{数学}")
    lines.append("")
    lines.append(r"\begin{document}")
    lines.append(r"\raggedbottom")
    lines.append("")
    
    is_exam_style = (paper_type == "exam" or paper_type == "exam_19")
    if is_exam_style:
        if show_secret and not standard:
            lines.append(r"\secret")
        else:
            lines.append(r"% \secret")
        lines.append("")

    if paper_type == "handout":
        lines.append(r"\maketitle")
        if sub_title:
            lines.append(rf"\begin{{center}}\large\bfseries {sub_title}\end{{center}}")
        lines.append("")

    if paper_type == "handout":
        latex_fonts = {"Microsoft YaHei": r"\sffamily", "SimSun": r"\rmfamily", "KaiTi": r"\kaishu", "SimHei": r"\heiti", "Times New Roman": r"\rmfamily"}
        handout_next_question_number = 1
        for block in content_blocks or []:
            if not isinstance(block, dict):
                continue
            block_type = block.get("type")
            if block.get("page_break") or block_type == "page_break":
                lines.append(r"\newpage")
            if block_type == "title":
                title_text = _escape_paper_type_label(str(block.get("title") or ""))
                try:
                    heading_level = max(1, min(4, int(block.get("heading_level", 1))))
                except (TypeError, ValueError):
                    heading_level = 1
                heading_sizes = {1: 22, 2: 18, 3: 15, 4: 13}
                heading_spacing = {1: (1.2, 0.8), 2: (1.0, 0.7), 3: (0.8, 0.6), 4: (0.6, 0.5)}
                heading_align = "flushleft" if block.get("align") == "left" else "center"
                font_size = heading_sizes[heading_level]
                before, after = heading_spacing[heading_level]
                lines.append(rf"\vspace{{{before}em}}\begin{{{heading_align}}}")
                font_command = rf"\fontsize{{{font_size}pt}}{{{font_size + 3}pt}}\selectfont\bfseries "
                if block.get("style") == "badge":
                    lines.append("{" + font_command + r"\fbox{\strut " + title_text + "}}")
                elif block.get("style") == "banner":
                    lines.append(r"\hrule\vspace{0.45em}{" + font_command + title_text + r"\par}\vspace{0.45em}\hrule")
                else:
                    lines.append("{" + font_command + title_text + r"\par}\vspace{0.4em}\rule{0.45\linewidth}{0.5pt}")
                lines.append(rf"\end{{{heading_align}}}\vspace{{{after}em}}")
            elif block_type == "text":
                font = latex_fonts.get(str(block.get("font_family") or "SimSun"), r"\rmfamily")
                size = max(8, min(48, int(block.get("font_size") or 12)))
                color = str(block.get("color") or "#222222").lstrip("#")
                if not re.fullmatch(r"[0-9a-fA-F]{6}", color):
                    color = "222222"
                text = _escape_mixed_latex_content(str(block.get("content") or ""))
                align = {"left": r"\raggedright", "center": r"\centering", "right": r"\raggedleft"}.get(block.get("align"), r"\raggedright")
                weight = r"\bfseries" if block.get("bold") else r"\mdseries"
                shape = r"\itshape" if block.get("italic") else r"\upshape"
                lines.append(r"{\par\noindent\color[HTML]{" + color + "}" + font + weight + shape + rf"\fontsize{{{size}pt}}{{{max(size+2, size*1.35)}pt}}\selectfont {align} " + text + r"\par}")
            elif block_type == "table":
                rows = block.get("rows") if isinstance(block.get("rows"), list) else []
                if rows:
                    width = max(1, min(10, max((len(row) for row in rows if isinstance(row, list)), default=1)))
                    lines.append(r"\begin{center}\begin{tabular}{|" + "c|" * width + r"}\hline")
                    for row in rows[:20]:
                        cells = row if isinstance(row, list) else []
                        values = [_escape_paper_type_label(str(cells[idx] if idx < len(cells) else "")) for idx in range(width)]
                        lines.append(" & ".join(values) + r" \\\hline")
                    lines.append(r"\end{tabular}\end{center}")
            elif block_type == "chart":
                values = []
                for item in block.get("values", []):
                    if not isinstance(item, dict):
                        continue
                    try:
                        rate = max(0.0, min(100.0, float(item.get("rate"))))
                    except (TypeError, ValueError):
                        continue
                    values.append((str(item.get("date") or ""), rate))
                if len(values) >= 2:
                    width, height = 400, 112
                    points = [(round(width * i / (len(values) - 1)), round(height * rate / 100)) for i, (_, rate) in enumerate(values)]
                    lines.append(r"\begin{center}\setlength{\unitlength}{1pt}\begin{picture}(420,142)")
                    for rate in (0, 50, 100):
                        y_axis = round(height * rate / 100)
                        lines.append(rf"\put(0,{y_axis}){{\line(1,0){{{width}}}}}")
                        lines.append(rf"\put(-38,{y_axis}){{\makebox(32,0)[r]{{\scriptsize {rate}\%}}}}")
                    for (x1, y1), (x2, y2) in zip(points, points[1:]):
                        mid_x, mid_y = (x1 + x2) / 2, (y1 + y2) / 2
                        lines.append(rf"\qbezier({x1},{y1})({mid_x:g},{mid_y:g})({x2},{y2})")
                    for x_axis, y_axis in points:
                        lines.append(rf"\put({x_axis},{y_axis}){{\circle*{{4}}}}")
                    first_date = _escape_paper_type_label(values[0][0])
                    last_date = _escape_paper_type_label(values[-1][0])
                    lines.append(rf"\put(0,-14){{\scriptsize {first_date}}}\put({width},-14){{\makebox(0,0)[r]{{\scriptsize {last_date}}}}}")
                    lines.append(r"\end{picture}\end{center}")
            elif block_type == "questions":
                question_ids = set(block.get("question_ids", []))
                module_questions = [item for item in questions_data if item.get("question", {}).get("id") in question_ids]
                if module_questions:
                    nested = build_latex_document(
                        "", "", "quiz", module_questions, include_answers=include_answers,
                        show_secret=False, show_notice=False, question_types=question_types,
                        section_order=section_order,
                    )
                    marker = r"\maketitle"
                    body_start = nested.find(marker)
                    body_end = nested.rfind(r"\end{document}")
                    if body_start >= 0 and body_end > body_start:
                        body_start += len(marker)
                        lines.append(r"\ExplSyntaxOn \int_gset:Nn \g__examzh_question_index_int {" + str(handout_next_question_number) + r"} \ExplSyntaxOff")
                        lines.extend(nested[body_start:body_end].strip().splitlines())
                    handout_next_question_number += len(module_questions)
            lines.append("")
        questions_data = []
    
    if paper_type != "handout":
        lines.append(r"\maketitle")
    
    if sub_title and paper_type != "handout":
        tex_sub_title = re.sub(r' {2,}', lambda m: r'\ ' * len(m.group(0)), sub_title)
        lines.append(rf"\begin{{center}}\large\bfseries {tex_sub_title}\end{{center}}")
        
    if is_exam_style:
        lines.append(r"\begin{center}")
        lines.append(f"    本试卷共 \\pageref{{LastPage}} 页，{total_q_count} 题。全卷满分 {total_score_sum} 分。考试用时 120 分钟。")
        lines.append(r"\end{center}")
        lines.append("")
        if show_notice:
            lines.append(r"\begin{notice}")
            lines.append(r"  \item 答卷前，考生务必将自己的姓名、考生号、考场号、座位号填写在答题卡上。")
            lines.append(r"  \item 回答选择题时，选出每小题答案后，用铅笔把答题卡上对应题目的答案标号涂黑，如需改动，用橡皮擦干净后，再选涂其他答案标号。回答非选择题时，将答案写在答题卡上。写在本试卷上无效。")
            lines.append(r"  \item 考试结束后，将本试卷和答题卡一并交回。")
            lines.append(r"\end{notice}")
        else:
            lines.append(r"% \begin{notice}")
            lines.append(r"%   \item 答卷前，考生务必将自己的姓名、考生号、考场号、座位号填写在答题卡上。")
            lines.append(r"%   \item 回答选择题时，选出每小题答案后，用铅笔把答题卡上对应题目的答案标号涂黑，如需改动，用橡皮擦干净后，再选涂其他答案标号。回答非选择题时，将答案写在答题卡上。写在本试卷上无效。")
            lines.append(r"%   \item 考试结束后，将本试卷和答题卡一并交回。")
            lines.append(r"% \end{notice}")
        lines.append("")

    # Group questions by question_type
    grouped = {}
    for item in questions_data:
        q = item.get("question", {})
        q_type = str(q.get("question_type") or "single_choice")
        if q_type not in grouped:
            grouped[q_type] = []
        grouped[q_type].append(item)
        
    labels = custom_type_labels(question_types)
    for q_type in paper_type_order(grouped, paper_type, question_types, section_order):
        if q_type not in grouped or not grouped[q_type]:
            continue
        items = grouped[q_type]
        written_type = is_written_question_type(q_type)
        type_label = _escape_paper_type_label(labels.get(q_type, q_type))
        count = len(items)
        sec_score = sum(it.get("score", 5) for it in items)
        unit_score = items[0].get("score", 5) if count > 0 else 5
        
        # For exam_19, set fixed starting question number according to Gaokao layout:
        # 单选: 1
        # 多选: 9
        # 填空: 12
        # 解答: 15
        if paper_type == "exam_19":
            if q_type == "single_choice":
                lines.append(r"\ExplSyntaxOn \int_gset:Nn \g__examzh_question_index_int {1} \ExplSyntaxOff")
            elif q_type == "multi_choice":
                lines.append(r"\ExplSyntaxOn \int_gset:Nn \g__examzh_question_index_int {9} \ExplSyntaxOff")
            elif q_type == "fill_in_blank":
                lines.append(r"\ExplSyntaxOn \int_gset:Nn \g__examzh_question_index_int {12} \ExplSyntaxOff")
            elif q_type == "detailed_answer":
                lines.append(r"\ExplSyntaxOn \int_gset:Nn \g__examzh_question_index_int {15} \ExplSyntaxOff")

        if paper_type == "quiz":
            if q_type == "single_choice":
                section_header = "单选题"
            elif q_type == "multi_choice":
                section_header = "多选题"
            elif q_type == "fill_in_blank":
                section_header = "填空题"
            else:
                section_header = "解答题" if q_type == "detailed_answer" else type_label
        else:
            if q_type == "single_choice":
                section_header = f"选择题：本题共 {count} 小题，每小题 {unit_score} 分，共 {sec_score} 分。\n  在每小题给出的四个选项中，只有一项是符合题目要求的。"
            elif q_type == "multi_choice":
                section_header = f"多选题：本题共 {count} 小题，每小题 {unit_score} 分，共 {sec_score} 分。\n  在每小题给出的四个选项中，有多项符合题目要求。\n  全部选对的得 {unit_score} 分，部分选对的得部分分，有选错的得 0 分。"
            elif q_type == "fill_in_blank":
                section_header = f"填空题：本题共 {count} 小题，每小题 {unit_score} 分，共 {sec_score} 分。"
            else:
                section_header = f"{'解答题' if q_type == 'detailed_answer' else type_label}：本题共 {count} 小题，共 {sec_score} 分。解答应写出文字说明、证明过程或演算步骤。"
            
        lines.append(f"\\section{{\n  {section_header}\n}}")
        lines.append("")
        
        for item in items:
            q = item.get("question", {})
            raw_content = str(q.get("content") or "")
            q_score = item.get("score", 5)
            preserve_inline_images = _should_preserve_inline_image_positions(
                raw_content
            )
            content_tikz_assets = q.get("content_tikz_assets", [])
            if not isinstance(content_tikz_assets, list):
                content_tikz_assets = []
            tikz_codes = [
                str(asset.get("tikz_code") or "").strip()
                for asset in content_tikz_assets
                if isinstance(asset, dict) and str(asset.get("tikz_code") or "").strip()
            ]
            if not tikz_codes:
                legacy_tikz = str(q.get("tikz_code") or "").strip()
                if legacy_tikz:
                    tikz_codes = [legacy_tikz]
            tikz_image_names = {
                os.path.basename(str(asset.get("image_path") or ""))
                for asset in content_tikz_assets
                if isinstance(asset, dict) and asset.get("image_path")
            }

            fig_body = ""
            cleaned_raw = raw_content
            figure_specs = []
            img_matches = []
            if not preserve_inline_images:
                if tikz_codes or r"\begin{tikzpicture}" in raw_content:
                    if not tikz_codes and r"\begin{tikzpicture}" in raw_content:
                        m = re.search(r'(\\begin\{tikzpicture\}[\s\S]*?\\end\{tikzpicture\})', raw_content)
                        if m:
                            tikz_codes = [m.group(1)]
                            cleaned_raw = cleaned_raw.replace(tikz_codes[0], '').strip()

                    cleaned_raw = re.sub(r'!\[.*?\]\([^)]+\)', '', cleaned_raw).strip()
                for tikz_code in tikz_codes:
                    if r"\begin{tikzpicture}" not in tikz_code:
                        tikz_code = f"\\begin{{tikzpicture}}\n{tikz_code}\n\\end{{tikzpicture}}"
                    figure_specs.append(("tikz", tikz_code))

                img_matches = _MARKDOWN_IMAGE_RE.findall(raw_content)
                if img_matches:
                    for img_path in img_matches:
                        img_filename = os.path.basename(img_path)
                        # 每幅已有可编辑源码的 TikZ 图输出矢量代码，跳过其对应 PNG。
                        if img_filename in tikz_image_names:
                            continue
                        if not content_tikz_assets and tikz_codes and img_filename.startswith("tikz_"):
                            continue
                        figure_specs.append(("image", img_filename))
                    cleaned_raw = re.sub(r'!\[.*?\]\([^)]+\)', '', cleaned_raw).strip()

            cleaned_content = clean_content_for_latex(
                cleaned_raw,
                q_type=q_type,
                preserve_image_positions=preserve_inline_images,
                tikz_sources=(
                    _inline_tikz_sources(
                        raw_content, content_tikz_assets, str(q.get("tikz_code") or "").strip()
                    ) if preserve_inline_images else None
                ),
            )
            source_text = str(q.get("source") or "").strip()
            if item.get("show_source") is not False and source_text:
                cleaned_content = (
                    r"{\small\sffamily 【"
                    + _escape_paper_type_label(source_text)
                    + r"】}\ "
                    + cleaned_content
                )
            env_name = "problem" if written_type else "question"
            points_arg = f"[points = {q_score}]" if written_type else ""

            default_fig_align = "bottom_right" if paper_type == "quiz" else "right"
            fig_align = q.get("figure_align")
            if not fig_align or (
                paper_type == "quiz"
                and fig_align == "right"
                and not q.get("figure_align_custom")
                and not q.get("custom_figure_align")
            ):
                fig_align = default_fig_align
            # 多张插图且原设定为右侧时，默认自动优化为下方居中 (center)
            if len(figure_specs) > 1 and fig_align == "right":
                fig_align = "center"

            figure_size = _normalize_figure_size(q.get("figure_size"))
            figure_height_reserve_cm = _figure_height_limit_cm(figure_size)
            fig_elements = []
            compact_auto_images = len(img_matches) > 1 or bool(tikz_codes)
            for figure_kind, figure_value in figure_specs:
                if figure_kind == "tikz":
                    fig_elements.append(
                        _bounded_tikz(
                            figure_value,
                            figure_size=figure_size,
                            figure_align=fig_align,
                        )
                    )
                    continue

                if figure_size == "auto":
                    image_width = "3.8cm" if compact_auto_images else "5.0cm"
                    image_height = _DEFAULT_FIGURE_MAX_HEIGHT
                else:
                    image_width, image_height = _FIGURE_SIZE_LIMITS[figure_size]
                    if fig_align == "right":
                        image_width = "5.0cm"
                fig_elements.append(
                    _bounded_includegraphics(
                        figure_value,
                        image_width,
                        image_height,
                    )
                )

            if fig_elements:
                figure_separator = (
                    "\n\\par\\vspace{2pt}\n"
                    if len(fig_elements) > 1 and figure_size in {"medium", "large"}
                    else "\n\\vspace{2pt}\n"
                )
                fig_body = figure_separator.join(fig_elements)

            question_id = q.get("id")
            if question_id is not None:
                lines.append(f"% MathBank-Question-ID: {question_id}")
            lines.append(f"\\begin{{{env_name}}}{points_arg}")
            if fig_body:
                choices_part = ""
                if r"\begin{choices}" in cleaned_content:
                    parts = cleaned_content.split(r"\begin{choices}", 1)
                    stem_text = parts[0].strip()
                    choices_part = r"\begin{choices}" + parts[1]
                else:
                    stem_text = cleaned_content

                sol_space = item.get("solution_space") or q.get("solution_space") or "0.0"
                try:
                    space_val = float(sol_space)
                except Exception:
                    space_val = 0.0
                is_sol_spaced = (written_type and not include_answers and space_val > 0)
                figure_solution_box_height = max(
                    space_val,
                    figure_height_reserve_cm,
                )
                figure_in_solution_box = bool(
                    is_sol_spaced
                    and fig_align in {"bottom_left", "center", "bottom_right"}
                    and len(fig_elements) == 1
                )

                if fig_align in {"bottom_left", "center", "bottom_right"}:
                    lines.append(stem_text)
                    if figure_in_solution_box:
                        lines.append(
                            rf"\par\noindent\begin{{minipage}}[t][{figure_solution_box_height:.1f}cm][t]{{\linewidth}}"
                        )
                    lower_environment = {
                        "bottom_left": "flushleft",
                        "center": "center",
                        "bottom_right": "flushright",
                    }[fig_align]
                    split_large_figures = (
                        len(fig_elements) > 1 and figure_size in {"medium", "large"}
                    )
                    if split_large_figures:
                        lines.append(
                            rf"\mathbankneedspace{{{figure_height_reserve_cm + 0.5:.1f}cm}}"
                        )
                        for figure_element in fig_elements:
                            lines.append(rf"\begin{{{lower_environment}}}")
                            lines.append(f"  {figure_element}")
                            lines.append(rf"\end{{{lower_environment}}}")
                    else:
                        lines.append(rf"\begin{{{lower_environment}}}")
                        lines.append(r"  \vspace*{-0.4em}")
                        lines.append(f"  {fig_body}")
                        lines.append(rf"\end{{{lower_environment}}}")
                    if figure_in_solution_box:
                        lines.append(r"\end{minipage}")
                else:  # default "right"
                    figure_in_solution_box = False
                    lines.append(r"\noindent\begin{minipage}[t]{\dimexpr\linewidth-5.8cm\relax}")
                    lines.append(r"  \setlength{\parindent}{2em}")
                    lines.append(r"  \hangindent=0pt")
                    lines.append(r"  \hangafter=0")
                    # The question environment already owns the item label.  A minipage
                    # starts a fresh paragraph, so suppress its first-line indent while
                    # preserving the configured indent for any later paragraphs.
                    lines.append(f"  \\noindent {stem_text}")
                    lines.append(r"\end{minipage}%")
                    lines.append(r"\hfill")
                    lines.append(r"\begin{minipage}[t]{5.2cm}")
                    lines.append(r"  \vspace{-2.0em}")
                    lines.append(r"  \raggedleft")
                    lines.append(f"  \\adjustbox{{valign=t}}{{{fig_body}}}")
                    lines.append(r"\end{minipage}")

                if choices_part:
                    lines.append(choices_part)
            else:
                lines.append(cleaned_content)
            
            # Inject solution space for detailed_answer questions on papers
            if written_type and not include_answers:
                sol_space = item.get("solution_space") or q.get("solution_space") or "0.0"
                try:
                    space_val = float(sol_space)
                except Exception:
                    space_val = 0.0
                if space_val > 0:
                    if not (fig_body and figure_in_solution_box):
                        lines.append(f"\\vspace*{{{space_val:.1f}cm}}")

            lines.append(f"\\end{{{env_name}}}")

            if include_answers:
                ans_text = str(q.get("answer_markdown") or "").strip()
                if ans_text:
                    lines.append(r"\begin{solution}")
                    lines.append(clean_content_for_latex(ans_text))
                    lines.append(r"\end{solution}")
            lines.append("")

    lines.append(r"\end{document}")
    if standard:
        lines = [re.sub(r"\\ExplSyntaxOn \\int_gset:Nn \\g__examzh_question_index_int \{(\d+)\} \\ExplSyntaxOff", lambda m: r"\setcounter{workbenchquestion}{" + m[1] + "}", line) for line in lines]
    return "\n".join(lines)

def collect_referenced_images(
    questions_data: list,
    uploads_dir: str,
    upload_url_prefix: str = "static/uploads",
) -> list:
    """
    Find all referenced image file paths in static/uploads directory.
    Returns list of absolute image file paths.
    """
    image_paths = []

    def add_reference(reference: str) -> None:
        try:
            path = resolve_upload_asset(
                reference,
                uploads_dir=uploads_dir,
                url_prefix=upload_url_prefix,
            )
        except (AssetSecurityError, TypeError):
            return
        absolute = str(path)
        if absolute not in image_paths:
            image_paths.append(absolute)

    for item in questions_data:
        q = item.get("question", {})
        imgs = q.get("image_paths", [])
        if isinstance(imgs, list):
            for img_rel in imgs:
                add_reference(img_rel)
        
        # Also parse content for Markdown image paths
        content = str(q.get("content") or "") + " " + str(q.get("answer_markdown") or "")
        found = re.findall(r'!\[.*?\]\((?:/static/uploads/|static/uploads/|/uploads/|uploads/)?([^)]+)\)', content)
        for fname in found:
            add_reference(fname)

    return image_paths


def _latex_failure_message(processes: list, temp_dir: str) -> str:
    """Collect the first actionable TeX error plus the final log summary."""
    log_parts = []
    for proc in processes:
        if proc is None:
            continue
        log_parts.extend((getattr(proc, "stdout", "") or "", getattr(proc, "stderr", "") or ""))
    log_path = os.path.join(temp_dir, "paper.log")
    if os.path.exists(log_path):
        with open(log_path, "r", encoding="utf-8", errors="ignore") as log_file:
            log_parts.append(log_file.read())
    log_txt = "\n".join(part for part in log_parts if part)
    first_error = log_txt.find("\n!")
    if len(log_txt) <= 8000:
        diagnostic = log_txt
    elif first_error >= 0:
        diagnostic = f"{log_txt[max(0, first_error - 1000):first_error + 3000]}\n...\n{log_txt[-4000:]}"
    else:
        diagnostic = f"{log_txt[:2000]}\n...\n{log_txt[-6000:]}"
    return f"编译失败，无法生成完整 PDF:\n{diagnostic}"


def _has_latex_package(tex_content: str, package: str) -> bool:
    for match in re.finditer(r"\\(?:usepackage|RequirePackage)(?:\[[^\]]*\])?\{([^}]*)\}", tex_content):
        packages = {item.strip() for item in match.group(1).split(",")}
        if package in packages:
            return True
    return False


def _inject_latex_package(tex_content: str, package: str) -> str | None:
    """Insert an allowlisted package without changing generated source line numbers."""
    if package not in _AUTO_LATEX_PACKAGES or _has_latex_package(tex_content, package):
        return None
    document_class = re.search(r"\\documentclass(?:\[[^\]]*\])?\{[^}]+\}", tex_content)
    if not document_class:
        return None
    insertion = document_class.group(0) + rf"\usepackage{{{package}}}"
    return tex_content[:document_class.start()] + insertion + tex_content[document_class.end():]


def _clear_latex_intermediates(temp_dir: str) -> None:
    for suffix in ("aux", "log", "out", "toc", "xdv", "pdf"):
        path = os.path.join(temp_dir, f"paper.{suffix}")
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass


def compile_tex_to_pdf(tex_content: str, image_paths: list = None) -> tuple:
    """
    Compiles LaTeX string into PDF using system xelatex.
    Features an in-memory LRU cache based on TeX content and image mtime hashes.
    Returns (pdf_bytes, log_output_or_error).
    """
    if image_paths is None:
        image_paths = []

    # 1. Compute MD5 Cache Key from TeX content & image modification times
    img_signatures = []
    for img_p in image_paths:
        if os.path.exists(img_p):
            img_signatures.append(f"{img_p}:{os.path.getmtime(img_p)}")
    
    cache_raw_str = f"{tex_content}||{'|'.join(img_signatures)}"
    cache_key = hashlib.md5(cache_raw_str.encode("utf-8")).hexdigest()

    # 2. Check LRU Cache
    with _PDF_CACHE_LOCK:
        if cache_key in _PDF_CACHE:
            result = _PDF_CACHE.pop(cache_key)
            _PDF_CACHE[cache_key] = result
            if result[0] is not None:
                print(f"[PDF_CACHE_HIT] Reusing cached PDF. Key: {cache_key[:10]}... (Total Cached: {len(_PDF_CACHE)})", flush=True)
                return result

    # 3. Cache Miss: Perform xelatex compilation
    print(f"[PDF_CACHE_MISS] Compiling TeX via xelatex. Key: {cache_key[:10]}...", flush=True)
    # 重导出并发闸：xelatex 是 CPU 重任务，全局最多 2 个同时编译（教师测试版一期）。
    if not teacher_portal.acquire_export_slot():
        return (None, "导出排队繁忙，请稍后再试。")
    try:
        with tempfile.TemporaryDirectory() as temp_dir:
            tex_path = os.path.join(temp_dir, "paper.tex")
            # Copy images into temp_dir
            for img_p in image_paths:
                if os.path.exists(img_p):
                    try:
                        shutil.copy(img_p, temp_dir)
                    except Exception:
                        pass

            # Try compiling with xelatex (requires 2 passes to resolve \pageref{LastPage} and .aux references)
            try:
                cmd = [
                    "xelatex",
                    "-no-shell-escape",
                    "-interaction=nonstopmode",
                    "-halt-on-error",
                    "-file-line-error",
                    "paper.tex",
                ]
                current_tex = tex_content
                auto_loaded_packages = []
                failure_message = ""

                for repair_round in range(_MAX_AUTO_PACKAGE_REPAIRS + 1):
                    _clear_latex_intermediates(temp_dir)
                    with open(tex_path, "w", encoding="utf-8") as tex_file:
                        tex_file.write(current_tex)

                    # Pass 1: Generate .aux file and initial layout.
                    first_proc = subprocess.run(
                        cmd,
                        cwd=temp_dir,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=30,
                        env=build_restricted_tex_environment(temp_dir),
                    )
                    if first_proc.returncode != 0:
                        failure_message = _latex_failure_message([first_proc], temp_dir)
                        local = build_local_latex_diagnostic(failure_message, current_tex)
                        package = str(local.get("package") or "")
                        repaired_tex = _inject_latex_package(current_tex, package)
                        if repair_round < _MAX_AUTO_PACKAGE_REPAIRS and repaired_tex is not None:
                            current_tex = repaired_tex
                            auto_loaded_packages.append(package)
                            continue
                        if auto_loaded_packages:
                            failure_message = (
                                f"[MathBank 自动修复] 已尝试加载宏包：{', '.join(auto_loaded_packages)}。\n"
                                + failure_message
                            )
                        return (None, failure_message)

                    # Pass 2: Resolve \pageref{LastPage} and cross references from .aux.
                    proc = subprocess.run(
                        cmd,
                        cwd=temp_dir,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=30,
                        env=build_restricted_tex_environment(temp_dir),
                    )
                    pdf_path = os.path.join(temp_dir, "paper.pdf")
                    if proc.returncode == 0 and os.path.exists(pdf_path) and os.path.getsize(pdf_path) > 0:
                        with open(pdf_path, "rb") as pf:
                            pdf_bytes = pf.read()

                        # Save to LRU Cache on success, using the user's original source key.
                        with _PDF_CACHE_LOCK:
                            if cache_key in _PDF_CACHE:
                                _PDF_CACHE.pop(cache_key)
                            _PDF_CACHE[cache_key] = (pdf_bytes, proc.stdout)
                            while len(_PDF_CACHE) > _MAX_PDF_CACHE_SIZE:
                                _PDF_CACHE.popitem(last=False)

                        return (pdf_bytes, proc.stdout)

                    failure_message = _latex_failure_message([first_proc, proc], temp_dir)
                    local = build_local_latex_diagnostic(failure_message, current_tex)
                    package = str(local.get("package") or "")
                    repaired_tex = _inject_latex_package(current_tex, package)
                    if repair_round < _MAX_AUTO_PACKAGE_REPAIRS and repaired_tex is not None:
                        current_tex = repaired_tex
                        auto_loaded_packages.append(package)
                        continue
                    if auto_loaded_packages:
                        failure_message = (
                            f"[MathBank 自动修复] 已尝试加载宏包：{', '.join(auto_loaded_packages)}。\n"
                            + failure_message
                        )
                    return (None, failure_message)

                return (None, failure_message or "LaTeX 自动修复后仍未能生成 PDF。")
            except FileNotFoundError:
                return (None, "系统未检测到 xelatex 编译器，请确保已安装 TeX Live / MiKTeX / MacTeX 并加入 PATH。")
            except subprocess.TimeoutExpired:
                return (None, "LaTeX 编译超时（超过 30 秒）。")
            except Exception as e:
                return (None, f"编译过程异常: {str(e)}")
    finally:
        teacher_portal.release_export_slot()

def extract_figures_for_answer_sheet(content: str) -> str:
    """Extract TikZ code or images from question content for answer sheet embedding."""
    if not content:
        return ""
    figs = []
    # 1. TikZ blocks
    tikz_blocks = re.findall(r'(\\begin\{tikzpicture\}[\s\S]*?\\end\{tikzpicture\})', content)
    for t in tikz_blocks:
        figs.append(t)
    # 2. Markdown image ![...](path)
    img_matches = re.findall(r'!\[.*?\]\((?:/static/uploads/|static/uploads/|/uploads/|uploads/)?([^)]+)\)', content)
    for img_name in img_matches:
        base_n = os.path.basename(img_name)
        if tikz_blocks and base_n.startswith("tikz_"):
            continue
        img_tag = f"\\includegraphics[max width=3.4cm]{{{base_n}}}"
        if img_tag not in figs:
            figs.append(img_tag)
    # 3. Direct \includegraphics
    direct_imgs = re.findall(r'(\\includegraphics(?:\[.*?\])?\{.*?\})', content)
    for d in direct_imgs:
        if d not in figs:
            figs.append(d)
    return "\n".join(figs)

def clear_pdf_cache():
    """Clear all entries in PDF compilation LRU cache."""
    with _PDF_CACHE_LOCK:
        _PDF_CACHE.clear()
        print("[PDF_CACHE] PDF LRU memory cache cleared.", flush=True)

def build_answer_sheet_latex(title: str, subtitle: str, questions_data: list) -> str:
    """Generate a plain handwritten answer sheet, not an optical-scan template."""
    out = [r'\documentclass[UTF8,fontset=fandol,a4paper]{ctexart}',
           r'\usepackage[margin=2cm]{geometry}', r'\begin{document}',
           r'\section*{' + _escape_paper_type_label(str(title or '练习')) + ' · 答题纸}',
           _escape_paper_type_label(str(subtitle or '')), r'\par 姓名：\rule{4cm}{0.4pt}\qquad 日期：\rule{3cm}{0.4pt}\par\medskip']
    for number, row in enumerate(questions_data, 1):
        question = row.get('question') or {}
        height = '4cm' if question.get('question_type') == 'detailed_answer' else '1.2cm'
        out.extend([rf'\noindent\begin{{minipage}}{{\linewidth}}\textbf{{第 {number} 题}}', rf'\par\vspace*{{{height}}}\hrule\end{{minipage}}\par\medskip'])
    out.append(r'\end{document}')
    return '\n'.join(out)

def create_tex_zip_package(title: str, tex_content: str, ans_tex_content: str, image_paths: list, answer_sheet_tex: str = None) -> bytes:
    """
    Creates an in-memory ZIP package containing paper.tex, answer.tex, answer_sheet.tex (if present), and referenced images.
    """
    zip_buffer = BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("试卷正文.tex", tex_content.encode("utf-8"))
        if ans_tex_content:
            zf.writestr("参考答案与解析.tex", ans_tex_content.encode("utf-8"))
        if answer_sheet_tex:
            zf.writestr("答题卡.tex", answer_sheet_tex.encode("utf-8"))
            
        for img_p in image_paths:
            if os.path.exists(img_p):
                fname = os.path.basename(img_p)
                zf.write(img_p, arcname=f"images/{fname}")

    return zip_buffer.getvalue()

def create_full_bundle_zip_package(
    title: str,
    tex_content: str,
    ans_tex_content: str,
    image_paths: list,
    answer_sheet_tex: str = None,
    main_pdf_bytes: bytes = None,
    ans_pdf_bytes: bytes = None,
    answer_sheet_pdf_bytes: bytes = None
) -> bytes:
    """
    Creates an in-memory ZIP package containing LaTeX TeX files, compiled PDF files, and referenced images.
    """
    zip_buffer = BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        # 1. TeX files
        zf.writestr("试卷正文.tex", tex_content.encode("utf-8"))
        if ans_tex_content:
            zf.writestr("参考答案与解析.tex", ans_tex_content.encode("utf-8"))
        if answer_sheet_tex:
            zf.writestr("答题卡.tex", answer_sheet_tex.encode("utf-8"))
            
        # 2. PDF files
        if main_pdf_bytes:
            zf.writestr("试卷正文.pdf", main_pdf_bytes)
        if ans_pdf_bytes:
            zf.writestr("参考答案与解析.pdf", ans_pdf_bytes)
        if answer_sheet_pdf_bytes:
            zf.writestr("答题卡.pdf", answer_sheet_pdf_bytes)
            
        # 3. Referenced images
        for img_p in image_paths:
            if os.path.exists(img_p):
                fname = os.path.basename(img_p)
                zf.write(img_p, arcname=f"images/{fname}")

    return zip_buffer.getvalue()
