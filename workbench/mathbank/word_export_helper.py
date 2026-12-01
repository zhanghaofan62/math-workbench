"""Editable Word exam export with native OMML equations.

The application owns the document structure and layout. Pandoc is used only as
an offline LaTeX-math-to-OMML adapter; it never receives the complete exam
document. Formulas that Pandoc cannot translate are rendered as visible PNG
fallbacks instead of being silently dropped.
"""

from __future__ import annotations

import base64
import copy
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
import zipfile
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Iterable

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_LINE_SPACING
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm, Inches, Pt, RGBColor

from mathbank.runtime_components import find_usable_pandoc
from mathbank.question_types import PAPER_TYPE_ORDER, custom_type_labels, is_written_question_type, paper_type_order


MATH_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
TYPE_LABELS = {
    "single_choice": "选择题",
    "multi_choice": "多选题",
    "fill_in_blank": "填空题",
    "detailed_answer": "解答题",
}
TYPE_ORDER = PAPER_TYPE_ORDER
EXAM_19_STARTS = {
    "single_choice": 1,
    "multi_choice": 9,
    "fill_in_blank": 12,
    "detailed_answer": 15,
}
IMAGE_PATTERN = re.compile(r"!\[.*?\]\(([^)]+)\)")
CHOICES_PATTERN = re.compile(
    r"\\begin\{choices\}([\s\S]*?)\\end\{choices\}", re.IGNORECASE
)
TABULAR_PATTERN = re.compile(
    r"\\begin\{tabular\}\s*\{([^}]*)\}([\s\S]*?)\\end\{tabular\}",
    re.IGNORECASE,
)
BARE_MATH_ENVS = ("cases", "aligned", "alignedat", "matrix", "pmatrix", "bmatrix", "vmatrix", "Vmatrix")
CJK_BODY_FONT = "SimSun"
CJK_HEADING_FONT = "SimHei"
CJK_TITLE_FONT = "STZhongsong"
LATIN_FONT = "Times New Roman"
WORD_FILLIN_BLANK_SPACES = 18
WORD_RIGHT_FIGURE_MAX_WIDTH_INCHES = 1.55
WORD_AUTO_SINGLE_FIGURE_WIDTH_INCHES = 2.35
WORD_AUTO_MULTI_FIGURE_WIDTH_INCHES = 1.85
WORD_FIGURE_SIZE_WIDTHS_INCHES = {
    "small": 1.97,
    "medium": 3.15,
    "large": 4.33,
}
WORD_FIGURE_SIZE_HEIGHTS_INCHES = {
    "small": 1.57,
    "medium": 2.36,
    "large": 3.15,
}
WORD_AUTO_FIGURE_MAX_HEIGHT_INCHES = 2.36
STIX_TWO_MATH_PATHS = (
    Path("/System/Library/Fonts/Supplemental/STIXTwoMath.otf"),
    Path("/Library/Fonts/STIXTwoMath.otf"),
    Path.home() / "Library/Fonts/STIXTwoMath.otf",
)


def _resolve_word_math_font() -> str:
    """Choose a complete OpenType math font that exists on this platform."""
    if any(path.is_file() for path in STIX_TWO_MATH_PATHS):
        return "STIX Two Math"
    return "Cambria Math"


MATH_FONT = _resolve_word_math_font()
BODY_FONT_SIZE = 10.5
SMALL_FONT_SIZE = 10.5
SECTION_FONT_SIZE = 11.0


class WordExportError(RuntimeError):
    """Raised when a DOCX cannot be generated safely."""


@dataclass
class WordExportDiagnostics:
    native_formulas: int = 0
    fallback_formulas: int = 0
    failed_formulas: int = 0
    missing_images: int = 0
    answer_card_omitted: bool = False
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "native_formulas": self.native_formulas,
            "fallback_formulas": self.fallback_formulas,
            "failed_formulas": self.failed_formulas,
            "missing_images": self.missing_images,
            "answer_card_omitted": self.answer_card_omitted,
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class MathToken:
    latex: str
    display: bool = False


@dataclass(frozen=True)
class BlankToken:
    """A Word-native underlined answer blank, kept outside OMML."""


@dataclass(frozen=True)
class TableCellSpec:
    text: str
    colspan: int = 1
    rowspan: int = 1
    alignment: str | None = None


@dataclass(frozen=True)
class TableCellPlacement:
    cell: TableCellSpec
    start_col: int


@dataclass
class PreparedQuestion:
    question: dict
    score: int
    stem: str
    choices: list[str]
    answer: str
    images: list[Path]
    solution_space: float
    source: str = ""
    show_source: bool = True


def _should_preserve_inline_image_positions(content: str) -> bool:
    text = str(content or "")
    matches = list(IMAGE_PATTERN.finditer(text))
    if not matches:
        return False
    trailing = IMAGE_PATTERN.sub("", text[matches[0].start():]).strip()
    return bool(trailing)


def _split_content_segments(content: str) -> list[tuple[str, str, str]]:
    """Split prose on blank lines without cutting complete tabular blocks."""

    source = str(content or "")
    segments: list[tuple[str, str, str]] = []

    def add_text(value: str) -> None:
        for paragraph in re.split(r"\n\s*\n", value):
            if paragraph.strip():
                segments.append(("text", paragraph.strip(), ""))

    cursor = 0
    for match in TABULAR_PATTERN.finditer(source):
        add_text(source[cursor:match.start()])
        segments.append(("table", match.group(1), match.group(2)))
        cursor = match.end()
    add_text(source[cursor:])
    return segments


def _read_latex_group(source: str, start: int) -> tuple[str, int] | None:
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


def _parse_leading_table_command(
    source: str,
    command: str,
    group_count: int,
) -> tuple[list[str], str] | None:
    value = source.strip()
    prefix = "\\" + command
    if not value.startswith(prefix):
        return None
    cursor = len(prefix)
    groups: list[str] = []
    for _ in range(group_count):
        while cursor < len(value) and value[cursor].isspace():
            cursor += 1
        group = _read_latex_group(value, cursor)
        if group is None:
            return None
        groups.append(group[0])
        cursor = group[1]
    return groups, value[cursor:].strip()


def _parse_table_cell(value: str) -> TableCellSpec:
    text = value.strip()
    colspan = 1
    rowspan = 1
    alignment = None
    for _ in range(2):
        multicolumn = _parse_leading_table_command(text, "multicolumn", 3)
        if multicolumn is not None:
            groups, remainder = multicolumn
            try:
                colspan = max(1, int(groups[0]))
            except ValueError:
                colspan = 1
            spec = groups[1].lower()
            alignment = "l" if "l" in spec else "r" if "r" in spec else "c"
            text = (groups[2] + remainder).strip()
            continue
        multirow = _parse_leading_table_command(text, "multirow", 3)
        if multirow is not None:
            groups, remainder = multirow
            try:
                parsed_rowspan = int(groups[0])
                rowspan = parsed_rowspan if parsed_rowspan > 0 else 1
            except ValueError:
                rowspan = 1
            text = (groups[2] + remainder).strip()
            continue
        break
    return TableCellSpec(
        text=text,
        colspan=colspan,
        rowspan=rowspan,
        alignment=alignment,
    )


def _find_pandoc() -> str | None:
    resolved = find_usable_pandoc()
    return os.fspath(resolved[0]) if resolved else None


def _normalize_formula(formula: str) -> str:
    value = (formula or "").strip()
    value = re.sub(r"^\$\$?|\$\$?$", "", value).strip()
    value = re.sub(r"\\lt\s*", "<", value)
    value = re.sub(r"\\gt\s*", ">", value)
    value = re.sub(r"\\(?:displaystyle|textstyle|scriptstyle|scriptscriptstyle)\b", "", value)
    return value.strip()


def _consume_math(text: str, start: int) -> tuple[MathToken | None, int]:
    if text.startswith("$$", start):
        end = text.find("$$", start + 2)
        if end >= 0:
            return MathToken(_normalize_formula(text[start + 2 : end]), True), end + 2
    if text.startswith(r"\[", start):
        end = text.find(r"\]", start + 2)
        if end >= 0:
            return MathToken(_normalize_formula(text[start + 2 : end]), True), end + 2
    if text.startswith(r"\(", start):
        end = text.find(r"\)", start + 2)
        if end >= 0:
            return MathToken(_normalize_formula(text[start + 2 : end]), False), end + 2
    if text[start : start + 1] == "$" and (start == 0 or text[start - 1] != "\\"):
        cursor = start + 1
        while cursor < len(text):
            if text[cursor] == "$" and text[cursor - 1] != "\\":
                return MathToken(_normalize_formula(text[start + 1 : cursor]), False), cursor + 1
            cursor += 1
    for env_name in BARE_MATH_ENVS:
        opener = rf"\begin{{{env_name}}}"
        if text.startswith(opener, start):
            closer = rf"\end{{{env_name}}}"
            end = text.find(closer, start + len(opener))
            if end >= 0:
                finish = end + len(closer)
                return MathToken(_normalize_formula(text[start:finish]), True), finish
    return None, start


def tokenize_mixed_content(text: str) -> list[str | MathToken | BlankToken]:
    """Split mixed Chinese/LaTeX text without relying on regex lookbehind."""
    source = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    tokens: list[str | MathToken | BlankToken] = []
    plain: list[str] = []
    index = 0
    while index < len(source):
        token, next_index = _consume_math(source, index)
        if token is not None:
            if plain:
                tokens.append("".join(plain))
                plain = []
            if token.latex:
                formula_parts = token.latex.split(r"\fillin")
                for part_index, formula_part in enumerate(formula_parts):
                    if formula_part.strip():
                        tokens.append(MathToken(formula_part.strip(), token.display))
                    if part_index < len(formula_parts) - 1:
                        tokens.append(BlankToken())
            index = next_index
            continue
        if source.startswith(r"\fillin", index):
            if plain:
                tokens.append("".join(plain))
                plain = []
            tokens.append(BlankToken())
            index += len(r"\fillin")
            # ``\fillin{}`` / ``\fillin{ }`` are common in the bank; the empty
            # group is part of the macro call, not text after the blank.
            if index < len(source) and source[index] == "{":
                close = source.find("}", index + 1)
                if close != -1 and not source[index + 1 : close].strip():
                    index = close + 1
            continue
        plain.append(source[index])
        index += 1
    if plain:
        tokens.append("".join(plain))
    return tokens


def _extract_formulas(texts: Iterable[str]) -> list[str]:
    values: list[str] = []
    seen: set[str] = set()
    for text in texts:
        for token in tokenize_mixed_content(text):
            if isinstance(token, MathToken) and token.latex and token.latex not in seen:
                values.append(token.latex)
                seen.add(token.latex)
    return values


class PandocOmmlConverter:
    """Batch-convert unique LaTeX formulas and return serialized m:oMath nodes."""

    def __init__(self, pandoc_path: str | None = None):
        self.pandoc_path = pandoc_path or _find_pandoc()

    def convert_many(self, formulas: Iterable[str]) -> dict[str, bytes]:
        unique = list(dict.fromkeys(item for item in formulas if item))
        if not unique or not self.pandoc_path:
            return {}
        converted: dict[str, bytes] = {}
        self._convert_chunk(unique, converted)
        return converted

    def _convert_chunk(self, formulas: list[str], output: dict[str, bytes]) -> None:
        if not formulas:
            return
        result = self._run_pandoc(formulas)
        output.update(result)
        missing = [item for item in formulas if item not in result]
        if not missing or len(formulas) == 1:
            return
        midpoint = max(1, len(missing) // 2)
        self._convert_chunk(missing[:midpoint], output)
        self._convert_chunk(missing[midpoint:], output)

    def _run_pandoc(self, formulas: list[str]) -> dict[str, bytes]:
        markdown_parts: list[str] = []
        markers: dict[str, str] = {}
        for index, formula in enumerate(formulas):
            marker = f"MBFORMULA{index:06d}"
            markers[marker] = formula
            markdown_parts.extend((marker, "", f"$${formula}$$", ""))
        with tempfile.TemporaryDirectory(prefix="mathbank_word_math_") as temp_dir:
            temp_path = Path(temp_dir)
            source_path = temp_path / "formulas.md"
            docx_path = temp_path / "formulas.docx"
            source_path.write_text("\n".join(markdown_parts), encoding="utf-8")
            try:
                completed = subprocess.run(
                    [
                        str(self.pandoc_path),
                        "-f",
                        "markdown+tex_math_dollars",
                        "-t",
                        "docx",
                        str(source_path),
                        "-o",
                        str(docx_path),
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=45,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired):
                return {}
            if completed.returncode != 0 or not docx_path.exists():
                return {}
            with zipfile.ZipFile(docx_path, "r") as archive:
                xml_data = archive.read("word/document.xml")

        root = parse_xml(xml_data)
        paragraphs = root.xpath(".//w:body/w:p")
        result: dict[str, bytes] = {}
        pending_formula: str | None = None
        for paragraph in paragraphs:
            plain_text = "".join(paragraph.xpath(".//w:t/text()"))
            if plain_text in markers:
                pending_formula = markers[plain_text]
                continue
            if pending_formula:
                math_nodes = paragraph.xpath(".//m:oMath")
                if math_nodes:
                    from lxml import etree

                    result[pending_formula] = etree.tostring(math_nodes[0])
                    pending_formula = None
                elif plain_text.strip():
                    pending_formula = None
        return result


def _set_cell_margins(cell, top=70, start=70, bottom=70, end=70) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    tc_mar = tc_pr.first_child_found_in("w:tcMar")
    if tc_mar is None:
        tc_mar = OxmlElement("w:tcMar")
        tc_pr.append(tc_mar)
    for name, value in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = tc_mar.find(qn(f"w:{name}"))
        if node is None:
            node = OxmlElement(f"w:{name}")
            tc_mar.append(node)
        node.set(qn("w:w"), str(value))
        node.set(qn("w:type"), "dxa")


def _set_table_borders(table, color: str | None = None, size: int = 4) -> None:
    tbl_pr = table._tbl.tblPr
    borders = tbl_pr.first_child_found_in("w:tblBorders")
    if borders is None:
        borders = OxmlElement("w:tblBorders")
        tbl_pr.append(borders)
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        tag = borders.find(qn(f"w:{edge}"))
        if tag is None:
            tag = OxmlElement(f"w:{edge}")
            borders.append(tag)
        tag.set(qn("w:val"), "nil" if color is None else "single")
        if color:
            tag.set(qn("w:color"), color)
            tag.set(qn("w:sz"), str(size))


def _set_cell_width(cell, width_twips: int) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    tc_w = tc_pr.first_child_found_in("w:tcW")
    if tc_w is None:
        tc_w = OxmlElement("w:tcW")
        tc_pr.append(tc_w)
    tc_w.set(qn("w:w"), str(width_twips))
    tc_w.set(qn("w:type"), "dxa")


def _set_table_geometry(table, column_widths: list[int]) -> None:
    """Apply matching fixed DXA geometry to the table, grid, and cells."""

    total_width = sum(column_widths)
    tbl_pr = table._tbl.tblPr
    tbl_w = tbl_pr.first_child_found_in("w:tblW")
    if tbl_w is None:
        tbl_w = OxmlElement("w:tblW")
        tbl_pr.append(tbl_w)
    tbl_w.set(qn("w:w"), str(total_width))
    tbl_w.set(qn("w:type"), "dxa")

    layout = tbl_pr.first_child_found_in("w:tblLayout")
    if layout is None:
        layout = OxmlElement("w:tblLayout")
        tbl_pr.append(layout)
    layout.set(qn("w:type"), "fixed")

    grid = table._tbl.tblGrid
    for child in list(grid):
        grid.remove(child)
    for width in column_widths:
        grid_col = OxmlElement("w:gridCol")
        grid_col.set(qn("w:w"), str(width))
        grid.append(grid_col)

    for row in table.rows:
        for index, cell in enumerate(row.cells):
            _set_cell_width(cell, column_widths[min(index, len(column_widths) - 1)])


def _prevent_row_split(row) -> None:
    tr_pr = row._tr.get_or_add_trPr()
    if tr_pr.find(qn("w:cantSplit")) is None:
        tr_pr.append(OxmlElement("w:cantSplit"))


def _repeat_table_header(row) -> None:
    tr_pr = row._tr.get_or_add_trPr()
    header = tr_pr.find(qn("w:tblHeader"))
    if header is None:
        header = OxmlElement("w:tblHeader")
        tr_pr.append(header)
    header.set(qn("w:val"), "true")


def _set_rfonts(r_pr, cjk_font: str, latin_font: str) -> None:
    r_fonts = r_pr.rFonts
    if r_fonts is None:
        r_fonts = OxmlElement("w:rFonts")
        r_pr.insert(0, r_fonts)
    r_fonts.set(qn("w:ascii"), latin_font)
    r_fonts.set(qn("w:hAnsi"), latin_font)
    r_fonts.set(qn("w:cs"), latin_font)
    r_fonts.set(qn("w:eastAsia"), cjk_font)


def _set_run_font(
    run,
    size: float = BODY_FONT_SIZE,
    bold: bool = False,
    color: RGBColor | None = None,
    cjk_font: str = CJK_BODY_FONT,
    latin_font: str = LATIN_FONT,
) -> None:
    run.font.name = latin_font
    run.font.size = Pt(size)
    run.bold = bold
    if color is not None:
        run.font.color.rgb = color
    r_pr = run._element.get_or_add_rPr()
    _set_rfonts(r_pr, cjk_font, latin_font)


def _clean_plain_text(text: str) -> str:
    value = text or ""
    value = IMAGE_PATTERN.sub("", value)
    value = re.sub(r"\\begin\{tikzpicture\}[\s\S]*?\\end\{tikzpicture\}", "", value)
    value = re.sub(r"\\begin\{(?:center|table|figure)\}", "", value)
    value = re.sub(r"\\end\{(?:center|table|figure)\}", "", value)
    value = re.sub(r"\\centering\b", "", value)
    value = re.sub(r"\\(?:textbf|mathbf|mathrm|operatorname)\{([^{}]*)\}", r"\1", value)
    value = re.sub(r"\\(?:quad|qquad)\b|\\[,;!]", " ", value)
    value = value.replace(r"\%", "%").replace(r"\_", "_")
    value = value.replace("\\\\", "\n")
    return value


def _tokenize_plain_text_styles(text: str) -> list[tuple[str, bool]]:
    """Split simple LaTeX text styling into plain text and italic runs."""
    source = text or ""
    tokens: list[tuple[str, bool]] = []
    plain: list[str] = []
    index = 0
    style_commands = (r"\textit", r"\emph")

    while index < len(source):
        matched = False
        for command in style_commands:
            if not source.startswith(command, index):
                continue
            group_start = index + len(command)
            if group_start >= len(source) or source[group_start] != "{":
                continue
            group = _read_latex_group(source, group_start)
            if group is None:
                continue
            if plain:
                tokens.append(("".join(plain), False))
                plain = []
            nested_tokens = _tokenize_plain_text_styles(group[0])
            tokens.extend((value, True) for value, _italic in nested_tokens)
            index = group[1]
            matched = True
            break
        if not matched:
            plain.append(source[index])
            index += 1

    if plain:
        tokens.append(("".join(plain), False))
    return tokens


def _strip_choice_label(value: str) -> str:
    """Remove an option label already present in the source choice text."""
    return re.sub(r"^\s*[A-DＡ-Ｄ]\s*[.．。、]\s*", "", str(value or "")).strip()


def _omml_character_style(char: str, previous: str = "p") -> str:
    """Return Word's semantic math style for one visible character."""
    category = unicodedata.category(char)
    if category.startswith("M"):
        return previous
    if category.startswith("L"):
        name = unicodedata.name(char, "")
        if "LATIN" in name or "GREEK" in name or "MATHEMATICAL" in name:
            return "i"
    return "p"


def _set_omml_variable_font(math_run, style: str) -> None:
    """Apply the exam's Times New Roman variable face to one OMML run."""
    if style not in {"i", "bi"}:
        return
    math_r_pr = math_run.find(qn("m:rPr"))
    if math_r_pr is not None and math_r_pr.find(qn("m:scr")) is not None:
        return
    if math_r_pr is None:
        math_r_pr = OxmlElement("m:rPr")
        math_run.insert(0, math_r_pr)
    if math_r_pr.find(qn("m:nor")) is None:
        normal_text = OxmlElement("m:nor")
        style_node = math_r_pr.find(qn("m:sty"))
        if style_node is None:
            math_r_pr.append(normal_text)
        else:
            math_r_pr.insert(math_r_pr.index(style_node), normal_text)
    word_r_pr = math_run.find(qn("w:rPr"))
    if word_r_pr is None:
        word_r_pr = OxmlElement("w:rPr")
        insertion_index = math_run.index(math_r_pr) + 1
        math_run.insert(insertion_index, word_r_pr)
    run_fonts = word_r_pr.find(qn("w:rFonts"))
    if run_fonts is None:
        run_fonts = OxmlElement("w:rFonts")
        word_r_pr.insert(0, run_fonts)
    for attribute in ("w:ascii", "w:hAnsi", "w:cs"):
        run_fonts.set(qn(attribute), LATIN_FONT)
    if word_r_pr.find(qn("w:i")) is None:
        word_r_pr.append(OxmlElement("w:i"))
    if word_r_pr.find(qn("w:iCs")) is None:
        word_r_pr.append(OxmlElement("w:iCs"))
    if style == "bi" and word_r_pr.find(qn("w:b")) is None:
        word_r_pr.append(OxmlElement("w:b"))


def _set_native_omml_run_styles(omml) -> None:
    """Make Word's plain/italic math semantics explicit without setting fonts.

    Pandoc leaves letters and digits without ``m:sty`` because Microsoft Word
    infers their usual math style.  WPS for Mac instead treats every unmarked
    run as italic, so even numerals appear slanted.  Split mixed runs when
    necessary and mark Latin/Greek variables italic while keeping numerals,
    punctuation, operators and CJK text plain.  Existing Pandoc styles (for
    operators, ``\\mathrm``, functions and special alphabets) are preserved.
    """
    for math_run in list(omml.iter(qn("m:r"))):
        math_r_pr = math_run.find(qn("m:rPr"))
        if math_r_pr is not None and len(math_r_pr):
            style_node = math_r_pr.find(qn("m:sty"))
            if style_node is not None:
                _set_omml_variable_font(math_run, style_node.get(qn("m:val"), ""))
            continue
        text_node = math_run.find(qn("m:t"))
        if text_node is None or not text_node.text:
            continue

        groups: list[tuple[str, str]] = []
        previous_style = "p"
        for char in text_node.text:
            style = _omml_character_style(char, previous_style)
            previous_style = style
            if groups and groups[-1][0] == style:
                groups[-1] = (style, groups[-1][1] + char)
            else:
                groups.append((style, char))

        parent = math_run.getparent()
        if parent is None:
            continue
        insertion_index = parent.index(math_run)
        for offset, (style, value) in enumerate(groups):
            styled_run = copy.deepcopy(math_run)
            styled_r_pr = styled_run.find(qn("m:rPr"))
            if styled_r_pr is None:
                styled_r_pr = OxmlElement("m:rPr")
                styled_run.insert(0, styled_r_pr)
            style_node = OxmlElement("m:sty")
            style_node.set(qn("m:val"), style)
            styled_r_pr.append(style_node)
            if style == "i":
                # Traditional Chinese exam papers conventionally use Times
                # New Roman Italic for Latin/Greek variables.  Restrict the
                # direct font to variable runs only: applying it to numerals
                # caused WPS for Mac to hide choice contents until equations
                # were manually rebuilt as "Professional" format.
                _set_omml_variable_font(styled_run, style)
            styled_run.find(qn("m:t")).text = value
            parent.insert(insertion_index + offset, styled_run)
        parent.remove(math_run)


def _append_omml(paragraph, xml_bytes: bytes) -> None:
    """Append Pandoc's native OMML without rewriting individual math runs.

    Word for Mac can hide otherwise valid digits and symbols when a converter
    adds direct ``w:rPr`` formatting to every ``m:r``.  Keeping Pandoc's
    minimal OMML lets Word apply the document math font and paragraph size in
    the same way as an equation created through Word's own equation editor.
    """
    omml = copy.deepcopy(parse_xml(xml_bytes))
    _set_native_omml_run_styles(omml)
    paragraph._p.append(omml)


def _formula_fallback_png(formula: str) -> bytes | None:
    xelatex = shutil.which("xelatex")
    if not xelatex:
        return None
    tex = rf"""\documentclass[preview,border=2pt]{{standalone}}
\usepackage{{amsmath,amssymb,mathtools,cancel,extarrows,yhmath}}
\begin{{document}}
$\displaystyle {formula}$
\end{{document}}
"""
    with tempfile.TemporaryDirectory(prefix="mathbank_word_fallback_") as temp_dir:
        temp_path = Path(temp_dir)
        tex_path = temp_path / "formula.tex"
        tex_path.write_text(tex, encoding="utf-8")
        try:
            completed = subprocess.run(
                [xelatex, "-interaction=nonstopmode", "-halt-on-error", tex_path.name],
                cwd=temp_path,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=30,
                check=False,
            )
            pdf_path = temp_path / "formula.pdf"
            if completed.returncode != 0 or not pdf_path.exists():
                return None
            import pymupdf as fitz
            from PIL import Image, ImageChops

            with fitz.open(pdf_path) as pdf:
                pixmap = pdf[0].get_pixmap(matrix=fitz.Matrix(3, 3), alpha=False)
                image = Image.open(BytesIO(pixmap.tobytes("png"))).convert("RGB")
            background = Image.new("RGB", image.size, "white")
            bbox = ImageChops.difference(image, background).getbbox()
            if bbox:
                left, top, right, bottom = bbox
                image = image.crop((max(0, left - 8), max(0, top - 6), min(image.width, right + 8), min(image.height, bottom + 6)))
            output = BytesIO()
            image.save(output, format="PNG")
            return output.getvalue()
        except Exception:
            return None


class WordExamBuilder:
    def __init__(self, omml_map: dict[str, bytes], diagnostics: WordExportDiagnostics):
        self.omml_map = omml_map
        self.diagnostics = diagnostics
        self.math_font = MATH_FONT
        self.fallback_cache: dict[str, bytes | None] = {}
        self.doc = Document()
        self._configure_document()

    def _configure_document(self) -> None:
        section = self.doc.sections[0]
        section.page_width = Cm(21)
        section.page_height = Cm(29.7)
        # Match the 1-inch geometry used by the LaTeX exam template.
        section.top_margin = Cm(2.54)
        section.bottom_margin = Cm(2.54)
        section.left_margin = Cm(2.54)
        section.right_margin = Cm(2.54)
        section.header_distance = Cm(1.0)
        section.footer_distance = Cm(1.0)

        normal = self.doc.styles["Normal"]
        normal.font.name = LATIN_FONT
        normal.font.size = Pt(BODY_FONT_SIZE)
        _set_rfonts(normal._element.get_or_add_rPr(), CJK_BODY_FONT, LATIN_FONT)
        # Fractions and radicals may exceed a fixed line box. "At least" keeps
        # the normal rhythm while allowing Word to expand formula-heavy lines.
        normal.paragraph_format.line_spacing_rule = WD_LINE_SPACING.AT_LEAST
        normal.paragraph_format.line_spacing = Pt(18)
        normal.paragraph_format.space_after = Pt(0)

        for style_name in ("Title", "Subtitle", "Heading 1", "Heading 2"):
            style = self.doc.styles[style_name]
            style.font.name = LATIN_FONT
            _set_rfonts(style._element.get_or_add_rPr(), CJK_HEADING_FONT, LATIN_FONT)

        footer = section.footer.paragraphs[0]
        footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = footer.add_run("第 ")
        _set_run_font(run, 9)
        self._append_field(footer, "PAGE")
        run = footer.add_run(" 页")
        _set_run_font(run, 9)

        settings = self.doc.settings.element
        theme_font_lang = settings.find(qn("w:themeFontLang"))
        if theme_font_lang is None:
            theme_font_lang = OxmlElement("w:themeFontLang")
            settings.append(theme_font_lang)
        theme_font_lang.set(qn("w:val"), "zh-CN")
        theme_font_lang.set(qn("w:eastAsia"), "zh-CN")

        math_pr = settings.find(qn("m:mathPr"))
        if math_pr is None:
            math_pr = OxmlElement("m:mathPr")
            settings.insert(0, math_pr)
        math_font = math_pr.find(qn("m:mathFont"))
        if math_font is None:
            math_font = OxmlElement("m:mathFont")
            math_pr.insert(0, math_font)
        math_font.set(qn("m:val"), self.math_font)

        update_fields = OxmlElement("w:updateFields")
        update_fields.set(qn("w:val"), "true")
        settings.append(update_fields)

    @staticmethod
    def _append_field(paragraph, field_name: str) -> None:
        begin = OxmlElement("w:fldChar")
        begin.set(qn("w:fldCharType"), "begin")
        instruction = OxmlElement("w:instrText")
        instruction.set(qn("xml:space"), "preserve")
        instruction.text = f" {field_name} "
        separate = OxmlElement("w:fldChar")
        separate.set(qn("w:fldCharType"), "separate")
        text_node = OxmlElement("w:t")
        text_node.text = "1"
        end = OxmlElement("w:fldChar")
        end.set(qn("w:fldCharType"), "end")
        for node in (begin, instruction, separate, text_node, end):
            run = OxmlElement("w:r")
            run.append(node)
            paragraph._p.append(run)

    def add_mixed(
        self,
        paragraph,
        text: str,
        size: float = BODY_FONT_SIZE,
        *,
        images: list[Path] | None = None,
        max_image_width: float = 4.8,
        max_image_height: float = 2.8,
    ) -> None:
        image_by_name = {path.name: path for path in (images or []) if path.exists()}

        def add_text(value: str) -> None:
            for token in tokenize_mixed_content(value):
                if isinstance(token, BlankToken):
                    run = paragraph.add_run("_" * WORD_FILLIN_BLANK_SPACES)
                    _set_run_font(run, size)
                    continue
                if isinstance(token, str):
                    plain = _clean_plain_text(token)
                    # 只有当包含小问换行时才保留 \n 软换行，普通单 \n 替换为空格，保持文本紧贴插图流动 (禁用后行断言)
                    plain_clean = re.sub(r"\n(?!\s*(?:[\(\（][0-9a-zA-Z一二三四五六七八九十]+\s*[\)\）]|[①-⑩]))", " ", plain)
                    needs_break = False
                    for styled_text, italic in _tokenize_plain_text_styles(plain_clean):
                        chunks = styled_text.split("\n")
                        for index, chunk in enumerate(chunks):
                            if needs_break:
                                paragraph.add_run().add_break()
                                needs_break = False
                            if chunk:
                                run = paragraph.add_run(chunk)
                                _set_run_font(run, size)
                                run.italic = italic
                            if index < len(chunks) - 1:
                                needs_break = True
                    if needs_break:
                        paragraph.add_run().add_break()
                    continue
                formula = token.latex
                xml_bytes = self.omml_map.get(formula)
                if xml_bytes:
                    _append_omml(paragraph, xml_bytes)
                    self.diagnostics.native_formulas += 1
                    continue
                if formula not in self.fallback_cache:
                    self.fallback_cache[formula] = _formula_fallback_png(formula)
                image_bytes = self.fallback_cache[formula]
                if image_bytes:
                    run = paragraph.add_run()
                    try:
                        from PIL import Image

                        image = Image.open(BytesIO(image_bytes))
                        ratio = image.width / max(image.height, 1)
                        height = 0.24 if not token.display else 0.34
                        width = min(6.1, max(0.3, ratio * height))
                        run.add_picture(BytesIO(image_bytes), width=Inches(width), height=Inches(height))
                        self.diagnostics.fallback_formulas += 1
                        continue
                    except Exception:
                        pass
                run = paragraph.add_run(f"[公式待核对：{formula}]")
                _set_run_font(run, size, color=RGBColor(192, 0, 0))
                self.diagnostics.failed_formulas += 1

        cursor = 0
        for match in IMAGE_PATTERN.finditer(text or ""):
            add_text((text or "")[cursor:match.start()])
            image_path = image_by_name.get(Path(match.group(1)).name)
            if image_path is not None:
                self._add_image(
                    paragraph,
                    image_path,
                    max_width=max_image_width,
                    max_height=max_image_height,
                )
            else:
                self.diagnostics.missing_images += 1
                self.diagnostics.warnings.append(
                    f"插图无法写入：{Path(match.group(1)).name}"
                )
            cursor = match.end()
        add_text((text or "")[cursor:])

    def add_title_block(
        self,
        title: str,
        subtitle: str,
        total_count: int,
        total_score: int,
        paper_type: str,
        show_secret: bool,
        show_notice: bool,
    ) -> None:
        is_exam_style = paper_type in {"exam", "exam_19"}
        if show_secret and is_exam_style:
            p = self.doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(4)
            run = p.add_run("绝密★启用前")
            _set_run_font(run, 10.5, bold=True, cjk_font=CJK_HEADING_FONT)

        title_p = self.doc.add_paragraph()
        diagnosis_title = paper_type == "handout" and title.endswith("· 学情诊断报告")
        title_p.alignment = WD_ALIGN_PARAGRAPH.LEFT if diagnosis_title else WD_ALIGN_PARAGRAPH.CENTER
        title_p.paragraph_format.space_before = Pt(2)
        title_p.paragraph_format.space_after = Pt(8 if diagnosis_title else 3)
        run = title_p.add_run(title or "未命名试卷")
        _set_run_font(run, 23 if diagnosis_title else 18, bold=True, cjk_font="Microsoft YaHei" if diagnosis_title else CJK_TITLE_FONT)
        if diagnosis_title:
            run.font.color.rgb = RGBColor(38, 34, 69)

        if is_exam_style:
            subject_p = self.doc.add_paragraph()
            subject_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            subject_p.paragraph_format.space_before = Pt(2)
            subject_p.paragraph_format.space_after = Pt(4)
            run = subject_p.add_run("数  学")
            _set_run_font(run, 15, bold=True, cjk_font=CJK_TITLE_FONT)

        if subtitle:
            subtitle_p = self.doc.add_paragraph()
            subtitle_p.alignment = WD_ALIGN_PARAGRAPH.LEFT if diagnosis_title else WD_ALIGN_PARAGRAPH.CENTER
            subtitle_p.paragraph_format.space_before = Pt(2)
            subtitle_p.paragraph_format.space_after = Pt(4)
            run = subtitle_p.add_run(subtitle)
            _set_run_font(run, 10 if diagnosis_title else 12, bold=not diagnosis_title, cjk_font="Microsoft YaHei" if diagnosis_title else CJK_TITLE_FONT)

        if is_exam_style:
            meta = self.doc.add_paragraph()
            meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
            meta.paragraph_format.space_before = Pt(4)
            meta.paragraph_format.space_after = Pt(6)
            run = meta.add_run(f"本试卷共 {total_count} 题。全卷满分 {total_score} 分。考试用时 120 分钟。")
            _set_run_font(run, 10.5, cjk_font=CJK_BODY_FONT)

            if show_notice:
                notice_head = self.doc.add_paragraph()
                notice_head.alignment = WD_ALIGN_PARAGRAPH.LEFT
                notice_head.paragraph_format.space_before = Pt(6)
                notice_head.paragraph_format.space_after = Pt(2)
                notice_head.paragraph_format.keep_with_next = True
                run = notice_head.add_run("注意事项：")
                _set_run_font(run, 10.5, bold=True, cjk_font=CJK_HEADING_FONT)

                notices = [
                    "1. 答卷前，考生务必将自己的姓名、考生号、考场号、座位号填写在答题卡上。",
                    "2. 回答选择题时，选出每小题答案后，用铅笔把答题卡上对应题目的答案标号涂黑，如需改动，用橡皮擦干净后，再选涂其他答案标号。回答非选择题时，将答案写在答题卡上。写在本试卷上无效。",
                    "3. 考试结束后，将本试卷和答题卡一并交回。",
                ]
                for idx, line in enumerate(notices):
                    p = self.doc.add_paragraph()
                    p.paragraph_format.left_indent = Pt(18)
                    p.paragraph_format.first_line_indent = Pt(-18)
                    p.paragraph_format.space_before = Pt(0)
                    p.paragraph_format.space_after = Pt(2) if idx < len(notices) - 1 else Pt(6)
                    self.add_mixed(p, line, 10.0)

    def add_handout_content_block(self, block: dict) -> None:
        """Render one validated handout heading, plain text, table, or page break."""
        if block.get("page_break") or block.get("type") == "page_break":
            self.doc.add_page_break()
        if block.get("type") == "title":
            if block.get("style") == "diagnosis":
                paragraph = self.doc.add_paragraph()
                paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
                paragraph.paragraph_format.space_before = Pt(18)
                paragraph.paragraph_format.space_after = Pt(11)
                paragraph.paragraph_format.keep_with_next = True
                borders = OxmlElement("w:pBdr")
                for edge, size in (("left", "18"), ("bottom", "4")):
                    border = OxmlElement(f"w:{edge}")
                    border.set(qn("w:val"), "single")
                    border.set(qn("w:sz"), size)
                    border.set(qn("w:space"), "5")
                    border.set(qn("w:color"), "7350A8" if edge == "left" else "DDD0EB")
                    borders.append(border)
                paragraph._p.get_or_add_pPr().append(borders)
                run = paragraph.add_run("  " + str(block.get("title") or ""))
                run.font.name = "Microsoft YaHei"
                run._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
                run.font.size = Pt(15)
                run.bold = True
                run.font.color.rgb = RGBColor(75, 52, 117)
                return
            paragraph = self.doc.add_paragraph()
            try:
                heading_level = max(1, min(4, int(block.get("heading_level", 1))))
            except (TypeError, ValueError):
                heading_level = 1
            heading_sizes = {1: 22, 2: 19, 3: 16, 4: 14}
            heading_spacing = {1: (16, 11), 2: (12, 9), 3: (9, 7), 4: (7, 6)}
            paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT if block.get("align") == "left" else WD_ALIGN_PARAGRAPH.CENTER
            paragraph.paragraph_format.space_before = Pt(heading_spacing[heading_level][0])
            paragraph.paragraph_format.space_after = Pt(heading_spacing[heading_level][1])
            paragraph.paragraph_format.keep_with_next = True
            style = block.get("style") if block.get("style") in {"line", "badge", "banner"} else "line"
            style_colors = {
                "line": ("FFFFFF", "4F46E5"),
                "badge": ("EDE9FE", "5B21B6"),
                "banner": ("F5F3FF", "4C1D95"),
            }
            fill, text_color = style_colors[style]
            paragraph_properties = paragraph._p.get_or_add_pPr()
            if style != "line":
                shading = OxmlElement("w:shd")
                shading.set(qn("w:val"), "clear")
                shading.set(qn("w:fill"), fill)
                if style == "badge":
                    paragraph.paragraph_format.left_indent = Pt(42)
                    paragraph.paragraph_format.right_indent = Pt(42)
            borders = OxmlElement("w:pBdr")
            border_edges = ("bottom",) if style == "line" else (("top", "bottom", "left", "right") if style == "badge" else ("top", "bottom"))
            for edge in border_edges:
                border = OxmlElement(f"w:{edge}")
                border.set(qn("w:val"), "single")
                border.set(qn("w:sz"), "8" if style == "line" else "10")
                border.set(qn("w:space"), "5")
                border.set(qn("w:color"), "C4B5FD" if style == "line" else "A78BFA")
                borders.append(border)
            paragraph_properties.append(borders)
            if style != "line":
                paragraph_properties.append(shading)
            run = paragraph.add_run(str(block.get("title") or ""))
            run.font.name = "Microsoft YaHei"
            run._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
            run.font.size = Pt(heading_sizes[heading_level])
            run.bold = True
            run.font.color.rgb = RGBColor.from_string(text_color)
        elif block.get("type") == "image":
            data = str(block.get("data") or "").strip()
            if data.startswith("data:image") and "," in data:
                data = data.split(",", 1)[1]
            if not data:
                return
            try:
                raw = base64.b64decode(data)
                width = max(1.0, min(7.0, float(block.get("width_inches") or 6.2)))
                paragraph = self.doc.add_paragraph()
                paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
                paragraph.paragraph_format.space_before = Pt(4)
                paragraph.paragraph_format.space_after = Pt(6)
                paragraph.add_run().add_picture(BytesIO(raw), width=Inches(width))
            except Exception:
                return
        elif block.get("type") == "text":
            paragraph = self.doc.add_paragraph()
            paragraph.alignment = {"left": WD_ALIGN_PARAGRAPH.LEFT, "center": WD_ALIGN_PARAGRAPH.CENTER, "right": WD_ALIGN_PARAGRAPH.RIGHT}.get(block.get("align"), WD_ALIGN_PARAGRAPH.LEFT)
            font_name = str(block.get("font_family") or "SimSun")
            if font_name not in {"Microsoft YaHei", "SimSun", "KaiTi", "SimHei", "Times New Roman"}:
                font_name = "SimSun"
            font_size = max(8, min(48, int(block.get("font_size") or 12)))
            first_new_run = len(paragraph.runs)
            self.add_mixed(paragraph, str(block.get("content") or ""), size=font_size)
            for run in paragraph.runs[first_new_run:]:
                run.font.name = font_name
                run._element.rPr.rFonts.set(qn("w:eastAsia"), font_name)
                run.font.size = Pt(font_size)
                run.bold = bool(block.get("bold"))
                run.italic = bool(block.get("italic"))
            color = str(block.get("color") or "#222222").lstrip("#")
            if re.fullmatch(r"[0-9a-fA-F]{6}", color):
                for run in paragraph.runs[first_new_run:]:
                    run.font.color.rgb = RGBColor.from_string(color.upper())
            if block.get("style") in {"meta", "callout"}:
                paragraph.paragraph_format.space_before = Pt(5)
                paragraph.paragraph_format.space_after = Pt(8)
                paragraph.paragraph_format.left_indent = Pt(9)
                paragraph.paragraph_format.right_indent = Pt(9)
                shading = OxmlElement("w:shd")
                shading.set(qn("w:fill"), "F5F0FA")
                paragraph._p.get_or_add_pPr().append(shading)
                if block.get("style") == "meta":
                    for run in paragraph.runs[first_new_run:]:
                        run.font.color.rgb = RGBColor(75, 52, 117)
        elif block.get("type") == "game_summary":
            rewards = [str(value).strip() for value in block.get("rewards", []) if str(value).strip()]
            values = [
                ("闯关次数", block.get("completed_runs"), "次", "F0E8F9"),
                ("死亡重来", block.get("failed_runs"), "次", "FFF3DE"),
                ("攻克错题", block.get("mastered_count"), "道", "E9F5EF"),
                ("奖励徽章", len(rewards), "枚", "F2EAF9"),
            ]
            table = self.doc.add_table(rows=1, cols=4)
            table.alignment = WD_TABLE_ALIGNMENT.CENTER
            for index, (label, value, unit, fill) in enumerate(values):
                cell = table.cell(0, index)
                cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
                shading = OxmlElement("w:shd")
                shading.set(qn("w:fill"), fill)
                cell._tc.get_or_add_tcPr().append(shading)
                cell.text = ""
                heading = cell.paragraphs[0]
                heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
                run = heading.add_run(label)
                _set_run_font(run, 9, bold=True, cjk_font="Microsoft YaHei")
                run.font.color.rgb = RGBColor(75, 52, 117)
                number = cell.add_paragraph()
                number.alignment = WD_ALIGN_PARAGRAPH.CENTER
                run = number.add_run(f"{value if value is not None else '—'} {unit}")
                _set_run_font(run, 17, bold=True, cjk_font="Microsoft YaHei")
                run.font.color.rgb = RGBColor(96, 57, 153)
            rate = block.get("first_attempt_rate")
            latest = block.get("latest_first_attempt_rate")
            paragraph = self.doc.add_paragraph()
            paragraph.paragraph_format.space_before = Pt(7)
            self.add_mixed(paragraph, f"阶段首答：{rate if rate is not None else '—'}%    最近一次：{latest if latest is not None else '—'}%", size=10)
            best = str(block.get("best_performance") or "继续积累每一次认真作答")
            message = f"每次重来都在积累经验；你已经攻克了 {block.get('mastered_count') or 0} 道错题。最佳一关：{best}。\n已获得：{('、'.join(rewards[:4]) if rewards else '新的徽章正在路上')}"
            self.add_handout_content_block({"type": "text", "style": "callout", "content": message, "font_size": 10})
        elif block.get("type") == "table":
            rows = block.get("rows") if isinstance(block.get("rows"), list) else []
            row_count = min(20, len(rows))
            col_count = max(1, min(10, max((len(row) for row in rows[:20] if isinstance(row, list)), default=1)))
            if row_count:
                table = self.doc.add_table(rows=row_count, cols=col_count)
                table.style = "Table Grid"
                if block.get("style") == "diagnosis":
                    table.alignment = WD_TABLE_ALIGNMENT.CENTER
                    table.autofit = False
                    ratios = block.get("widths") if isinstance(block.get("widths"), list) else []
                    if len(ratios) != col_count or sum(ratios) <= 0:
                        ratios = [1] * col_count
                    total_width = self._usable_page_width_inches()
                    for col_index, ratio in enumerate(ratios):
                        table.columns[col_index].width = Inches(total_width * float(ratio) / sum(ratios))
                for row_index, values in enumerate(rows[:20]):
                    for col_index in range(col_count):
                        value = values[col_index] if isinstance(values, list) and col_index < len(values) else ""
                        cell = table.cell(row_index, col_index)
                        cell.text = str(value or "")
                        if block.get("style") == "diagnosis":
                            cell.width = table.columns[col_index].width
                            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
                            shading = OxmlElement("w:shd")
                            shading.set(qn("w:fill"), "7350A8" if row_index == 0 else ("F7F2FB" if row_index % 2 else "FFFFFF"))
                            cell._tc.get_or_add_tcPr().append(shading)
                            for paragraph in cell.paragraphs:
                                paragraph.paragraph_format.space_before = Pt(4)
                                paragraph.paragraph_format.space_after = Pt(4)
                                for run in paragraph.runs:
                                    _set_run_font(run, 9, bold=row_index == 0, cjk_font="Microsoft YaHei")
                                    run.font.color.rgb = RGBColor(255, 255, 255) if row_index == 0 else RGBColor(54, 48, 61)
                    if block.get("style") == "diagnosis" and row_index in (block.get("section_rows") or []):
                        merged = table.cell(row_index, 0).merge(table.cell(row_index, col_count - 1))
                        merged.text = str(values[0] if isinstance(values, list) and values else "")
                        shading = OxmlElement("w:shd")
                        shading.set(qn("w:fill"), "E9DDF4")
                        merged._tc.get_or_add_tcPr().append(shading)
                        for run in merged.paragraphs[0].runs:
                            _set_run_font(run, 9, bold=True, cjk_font="Microsoft YaHei")
                            run.font.color.rgb = RGBColor(75, 52, 117)
                if block.get("style") == "diagnosis":
                    repeat = OxmlElement("w:tblHeader")
                    repeat.set(qn("w:val"), "true")
                    table.rows[0]._tr.get_or_add_trPr().append(repeat)
                    self.doc.add_paragraph().paragraph_format.space_after = Pt(2)
        elif block.get("type") == "radar":
            import fitz
            import math

            abilities = [item for item in block.get("abilities", []) if isinstance(item, dict)][:6]
            evidence = [item for item in block.get("evidence_rows", []) if isinstance(item, dict)]
            if abilities:
                canvas = fitz.open()
                radar_page = canvas.new_page(width=480, height=240)
                font_path = r"C:\Windows\Fonts\msyh.ttc"
                if os.path.isfile(font_path):
                    radar_page.insert_font(fontname="diagnosis", fontfile=font_path)
                    font_name = "diagnosis"
                else:
                    font_name = "china-s"
                center = (210, 116)
                radius = 74
                def point(index, scale):
                    angle = -math.pi / 2 + index * math.pi / 3
                    return fitz.Point(center[0] + math.cos(angle) * radius * scale, center[1] + math.sin(angle) * radius * scale)
                for scale in (0.33, 0.66, 1):
                    ring = [point(index, scale) for index in range(6)]
                    for index in range(6):
                        radar_page.draw_line(ring[index], ring[(index + 1) % 6], color=(0.85, 0.81, 0.9), width=0.8)
                scales = {"优势": 0.9, "需关注": 0.42}
                plotted = []
                for index, item in enumerate(abilities):
                    radar_page.draw_line(fitz.Point(*center), point(index, 1), color=(0.85, 0.81, 0.9), width=0.8)
                    label = str(item.get("label") or "")
                    pos = point(index, 1.3)
                    width = fitz.get_text_length(label, fontname=font_name, fontsize=9) if font_name == "china-s" else len(label) * 9
                    radar_page.insert_text((pos.x - width / 2, pos.y + 3), label, fontname=font_name, fontsize=9, color=(0.64, 0.61, 0.67) if item.get("level") == "样本不足" else (0.34, 0.23, 0.51))
                    plotted.append(point(index, scales.get(item.get("level"), 0.65)) if item.get("level") != "样本不足" else None)
                if len(plotted) == 6:
                    for index, start in enumerate(plotted):
                        end = plotted[(index + 1) % 6]
                        if start is not None and end is not None:
                            radar_page.draw_line(start, end, color=(0.45, 0.3, 0.65), width=2)
                        if start is not None:
                            radar_page.draw_circle(start, radius=3, color=(0.45, 0.3, 0.65), fill=(0.45, 0.3, 0.65))
                picture = canvas[0].get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False).tobytes("png")
                paragraph = self.doc.add_paragraph()
                paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
                paragraph.add_run().add_picture(BytesIO(picture), width=Inches(5.7))
            if evidence:
                rows = [["需关注能力", "记录依据"]] + [[str(item.get("label") or ""), str(item.get("text") or "")] for item in evidence]
                self.add_handout_content_block({"type": "table", "style": "diagnosis", "widths": [0.26, 0.74], "rows": rows})
        elif block.get("type") == "lesson_grid":
            items = [item for item in block.get("items", []) if isinstance(item, dict)][:10]
            if items:
                table = self.doc.add_table(rows=(len(items) + 1) // 2, cols=2)
                table.alignment = WD_TABLE_ALIGNMENT.CENTER
                table.autofit = False
                for column in table.columns:
                    column.width = Inches(self._usable_page_width_inches() / 2)
                for index, item in enumerate(items):
                    cell = table.cell(index // 2, index % 2)
                    cell.text = ""
                    shading = OxmlElement("w:shd")
                    shading.set(qn("w:fill"), "F7F3FA")
                    cell._tc.get_or_add_tcPr().append(shading)
                    heading = cell.paragraphs[0]
                    heading.paragraph_format.space_before = Pt(5)
                    heading.paragraph_format.space_after = Pt(2)
                    run = heading.add_run(f"{item.get('lesson') or ''}    {item.get('topic') or ''}")
                    _set_run_font(run, 9, bold=True, cjk_font="Microsoft YaHei")
                    run.font.color.rgb = RGBColor(75, 52, 117)
                    detail = cell.add_paragraph()
                    detail.paragraph_format.space_after = Pt(6)
                    run = detail.add_run(str(item.get("focus") or ""))
                    _set_run_font(run, 8, cjk_font="Microsoft YaHei")
                    run.font.color.rgb = RGBColor(123, 108, 137)
                self.doc.add_paragraph().paragraph_format.space_after = Pt(2)
        elif block.get("type") == "chart":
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
                import fitz
                from xml.sax.saxutils import escape as xml_escape

                width, height = 900, 250
                left, right, top, bottom = 74, 878, 24, 194
                plot_width, plot_height = right - left, bottom - top
                points = [
                    (left + plot_width * index / (len(values) - 1), bottom - plot_height * rate / 100)
                    for index, (_, rate) in enumerate(values)
                ]
                fragments = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">']
                for rate in (0, 50, 100):
                    grid_y = bottom - plot_height * rate / 100
                    fragments.append(f'<line x1="{left}" y1="{grid_y}" x2="{right}" y2="{grid_y}" stroke="#e7deef"/>')
                    fragments.append(f'<text x="{left-12}" y="{grid_y+5}" text-anchor="end" fill="#786987" font-size="15">{rate}%</text>')
                fragments.append('<polyline points="' + ' '.join(f'{x:.1f},{y:.1f}' for x, y in points) + '" fill="none" stroke="#7350a8" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>')
                for (date, rate), (x, y) in zip(values, points):
                    fragments.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5" fill="#7350a8"><title>{xml_escape(date)} {rate:g}%</title></circle>')
                    fragments.append(f'<text x="{x:.1f}" y="{max(top+13,y-11):.1f}" text-anchor="middle" fill="#594078" font-size="15" font-weight="bold">{rate:g}%</text>')
                fragments.append(f'<text x="{left}" y="{height-12}" fill="#786987" font-size="13">{xml_escape(values[0][0])}</text>')
                fragments.append(f'<text x="{right}" y="{height-12}" text-anchor="end" fill="#786987" font-size="13">{xml_escape(values[-1][0])}</text></svg>')
                svg_doc = fitz.open(stream="".join(fragments).encode("utf-8"), filetype="svg")
                png_bytes = svg_doc[0].get_pixmap(matrix=fitz.Matrix(1.6, 1.6), alpha=False).tobytes("png")
                paragraph = self.doc.add_paragraph()
                paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
                paragraph.add_run().add_picture(BytesIO(png_bytes), width=Inches(6.2))

    def add_section_heading(self, q_type: str, items: list[PreparedQuestion], paper_type: str, chinese_index: int, custom_labels: dict[str, str] | None = None) -> None:
        count = len(items)
        section_score = sum(item.score for item in items)
        scores = {item.score for item in items}
        unit_text = f"每小题 {next(iter(scores))} 分，" if len(scores) == 1 else ""
        label = TYPE_LABELS.get(q_type, (custom_labels or {}).get(q_type, q_type))
        if paper_type == "quiz":
            heading = label
        else:
            numerals = "一二三四五六七八九十"
            prefix = numerals[chinese_index - 1] if 0 < chinese_index <= len(numerals) else str(chinese_index)
            heading = f"{prefix}、{label}：本题共 {count} 小题，{unit_text}共 {section_score} 分。"
        p = self.doc.add_paragraph()
        p.paragraph_format.keep_with_next = True
        details = {
            "single_choice": "在每小题给出的四个选项中，只有一项符合题目要求。",
            "multi_choice": "在每小题给出的四个选项中，有多项符合题目要求；有选错项不得分。",
            "detailed_answer": "解答应写出文字说明、证明过程或演算步骤。",
        }
        if paper_type != "quiz" and q_type in details:
            heading = f"{heading} {details[q_type]}"

        p.paragraph_format.space_before = Pt(6)
        p.paragraph_format.space_after = Pt(4)
        run = p.add_run(heading)
        _set_run_font(run, SECTION_FONT_SIZE, bold=True, cjk_font=CJK_BODY_FONT)

    def _usable_page_width_inches(self) -> float:
        section = self.doc.sections[0]
        usable_width = (
            section.page_width - section.left_margin - section.right_margin
        )
        return max(0.1, float(usable_width) / float(Inches(1)))

    def _usable_page_height_inches(self) -> float:
        section = self.doc.sections[0]
        usable_height = (
            section.page_height - section.top_margin - section.bottom_margin
        )
        return max(0.1, float(usable_height) / float(Inches(1)))

    def _detached_figure_width(
        self,
        question: dict,
        *,
        align: str,
        image_count: int,
    ) -> float:
        available_width = self._usable_page_width_inches()
        if align == "right":
            return min(WORD_RIGHT_FIGURE_MAX_WIDTH_INCHES, available_width)

        figure_size = str(question.get("figure_size") or "auto").strip()
        if figure_size == "auto":
            requested_width = (
                WORD_AUTO_SINGLE_FIGURE_WIDTH_INCHES
                if image_count == 1
                else WORD_AUTO_MULTI_FIGURE_WIDTH_INCHES
            )
        else:
            requested_width = WORD_FIGURE_SIZE_WIDTHS_INCHES.get(
                figure_size,
                WORD_AUTO_SINGLE_FIGURE_WIDTH_INCHES
                if image_count == 1
                else WORD_AUTO_MULTI_FIGURE_WIDTH_INCHES,
            )
        return min(requested_width, available_width)

    def _detached_figure_height(self, question: dict) -> float:
        figure_size = str(question.get("figure_size") or "auto").strip()
        requested_height = WORD_FIGURE_SIZE_HEIGHTS_INCHES.get(
            figure_size,
            WORD_AUTO_FIGURE_MAX_HEIGHT_INCHES,
        )
        return min(requested_height, self._usable_page_height_inches())

    @staticmethod
    def _fit_image_dimensions(
        path: Path,
        *,
        max_width: float,
        max_height: float,
    ) -> tuple[float, float]:
        from PIL import Image

        with Image.open(path) as image:
            ratio = image.width / max(image.height, 1)
        width = min(max_width, max_height * ratio)
        return width, width / max(ratio, 0.01)

    def _detached_figure_block_height(
        self,
        paths: list[Path],
        *,
        max_width: float,
        max_height: float,
    ) -> float:
        """Estimate the inline image rows added below a question, in inches."""

        available_width = self._usable_page_width_inches()
        total_height = 0.0
        row_width = 0.0
        row_height = 0.0
        for path in paths:
            width, height = self._fit_image_dimensions(
                path,
                max_width=max_width,
                max_height=max_height,
            )
            if row_width > 0 and row_width + width > available_width:
                total_height += row_height
                row_width = 0.0
                row_height = 0.0
            row_width += width
            row_height = max(row_height, height)
        return total_height + row_height

    def _add_floating_right_image(
        self,
        paragraph,
        path: Path,
        max_width: float = WORD_RIGHT_FIGURE_MAX_WIDTH_INCHES,
        max_height: float = WORD_AUTO_FIGURE_MAX_HEIGHT_INCHES,
    ) -> bool:
        """
        在 Word 题干段落首行插入原生【四周型右侧文字环绕】插图 (Square Text Wrap)。
        文字可享受 75%+ 的完整宽度空间并于插图左侧自然环绕下流，完全避免无边框表格容器截断。
        """
        try:
            width, height = self._fit_image_dimensions(
                path,
                max_width=max_width,
                max_height=max_height,
            )
            run = paragraph.add_run()
            shape = run.add_picture(
                str(path),
                width=Inches(width),
                height=Inches(height),
            )
            inline = shape._inline
            cx = inline.extent.cx
            cy = inline.extent.cy
            doc_pr = inline.docPr
            doc_id = doc_pr.id
            name = doc_pr.name
            graphic_xml = inline.graphic.xml

            anchor_xml = f'''<wp:anchor {nsdecls('wp', 'r', 'a', 'pic', 'c')}
                distT="36000" distB="36000" distL="144000" distR="36000" simplePos="0" relativeHeight="251658240"
                behindDoc="0" locked="0" layoutInCell="1" allowOverlap="1">
                <wp:simplePos x="0" y="0"/>
                <wp:positionH relativeFrom="margin">
                    <wp:align>right</wp:align>
                </wp:positionH>
                <wp:positionV relativeFrom="paragraph">
                    <wp:align>top</wp:align>
                </wp:positionV>
                <wp:extent cx="{cx}" cy="{cy}"/>
                <wp:effectExtent l="0" t="0" r="0" b="0"/>
                <wp:wrapSquare wrapText="both"/>
                <wp:docPr id="{doc_id}" name="{name}"/>
                <wp:cNvGraphicFramePr>
                    <a:graphicFrameLocks {nsdecls('a')} noChangeAspect="1"/>
                </wp:cNvGraphicFramePr>
                {graphic_xml}
            </wp:anchor>'''

            anchor_node = parse_xml(anchor_xml)
            inline.getparent().replace(inline, anchor_node)
            return True
        except Exception:
            return False

    def add_question(
        self,
        item: PreparedQuestion,
        number: int,
        *,
        include_answer: bool = False,
    ) -> None:
        align = item.question.get("figure_align") or "right"
        usable_images = [path for path in item.images if path.exists()]
        preserve_inline_images = _should_preserve_inline_image_positions(item.stem)
        anchored_names = {
            Path(match.group(1)).name
            for match in IMAGE_PATTERN.finditer(item.stem)
        } if preserve_inline_images else set()
        inline_images = [path for path in usable_images if path.name in anchored_names]
        detached_images = [path for path in usable_images if path.name not in anchored_names]
        if len(detached_images) > 1 and align == "right":
            align = "center"
        detached_width = self._detached_figure_width(
            item.question,
            align=align,
            image_count=len(detached_images),
        )
        detached_height = self._detached_figure_height(item.question)
        detached_block_height = 0.0
        if detached_images and align in {"bottom_left", "center", "bottom_right"}:
            try:
                detached_block_height = self._detached_figure_block_height(
                    detached_images,
                    max_width=detached_width,
                    max_height=detached_height,
                )
            except Exception:
                detached_block_height = detached_height
        if detached_images and align == "right" and len(detached_images) == 1:
            p = self.doc.add_paragraph()
            self._format_question_paragraph(p, number)
            self._append_question_code(p, item)
            self._append_question_source(p, item)
            # 在题干段落首行嵌入四周型右侧文字环绕插图，彻底取消表格容器
            self._add_floating_right_image(
                p,
                detached_images[0],
                max_width=detached_width,
                max_height=detached_height,
            )
            # single_paragraph=True 确保全文在同一个 Word 段落中，使文字平滑紧贴图片四周型环绕！
            self._add_content_blocks(p, item.stem, single_paragraph=True)
        else:
            p = self.doc.add_paragraph()
            self._format_question_paragraph(p, number)
            self._append_question_code(p, item)
            self._append_question_source(p, item)
            self._add_content_blocks(p, item.stem, images=inline_images)
            if detached_images:
                fig_p = self.doc.add_paragraph()
                fig_p.alignment = {
                    "bottom_left": WD_ALIGN_PARAGRAPH.LEFT,
                    "bottom_right": WD_ALIGN_PARAGRAPH.RIGHT,
                }.get(align, WD_ALIGN_PARAGRAPH.CENTER)
                for path in detached_images:
                    self._add_image(
                        fig_p,
                        path,
                        max_width=detached_width,
                        max_height=detached_height,
                    )

        if item.choices:
            self.add_choices(item.choices)

        if (
            not include_answer
            and is_written_question_type(item.question.get("question_type", "single_choice"))
            and item.solution_space > 0
        ):
            spacer = self.doc.add_paragraph()
            figure_height_cm = detached_block_height * 2.54
            spacer.paragraph_format.space_after = Cm(
                max(0.2, item.solution_space - figure_height_cm - 0.3)
            )

        if include_answer:
            self.add_answer(item)

    def add_answer(self, item: PreparedQuestion) -> None:
        """Render a question's answer immediately after its stem and choices."""
        paragraph = self.doc.add_paragraph()
        paragraph.paragraph_format.space_before = Pt(2)
        paragraph.paragraph_format.space_after = Pt(6)
        paragraph.paragraph_format.keep_with_next = False
        label = paragraph.add_run("\u7b54\u6848\u4e0e\u89e3\u6790\uff1a")
        _set_run_font(label, BODY_FONT_SIZE, bold=True, cjk_font=CJK_HEADING_FONT)
        if item.answer.strip():
            self._add_content_blocks(paragraph, item.answer)
        else:
            run = paragraph.add_run("\u6682\u65e0\u7b54\u6848\u4e0e\u89e3\u6790\u3002")
            _set_run_font(run, SMALL_FONT_SIZE, color=RGBColor(127, 127, 127))

    def add_answer_version_heading(self, title: str) -> None:
        """Mark a document as an answer version without moving answers to an appendix."""
        paragraph = self.doc.add_paragraph()
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.space_before = Pt(2)
        paragraph.paragraph_format.space_after = Pt(6)
        paragraph.paragraph_format.keep_with_next = True
        run = paragraph.add_run(f"{title} \u53c2\u8003\u7b54\u6848\u4e0e\u89e3\u6790")
        _set_run_font(run, 13, bold=True, cjk_font=CJK_HEADING_FONT)

    def _append_question_source(self, paragraph, item: PreparedQuestion) -> None:
        if not (item.show_source and item.source):
            return
        run = paragraph.add_run(f"\u3010{item.source}\u3011 ")
        _set_run_font(run, SMALL_FONT_SIZE - 1, color=RGBColor(0x64, 0x74, 0x8B))

    def _append_question_code(self, paragraph, item: PreparedQuestion) -> None:
        """题号旁印题库题号小灰码（``#1234``）：重排、跳号都不影响对题。"""

        code = str(item.question.get("print_code") or "").strip()
        if not code:
            return
        run = paragraph.add_run(f"{code} ")
        _set_run_font(run, SMALL_FONT_SIZE - 1.5, color=RGBColor(0x64, 0x74, 0x8B))

    def _format_question_paragraph(self, paragraph, number: int) -> None:
        paragraph.paragraph_format.left_indent = Cm(0)
        paragraph.paragraph_format.first_line_indent = Cm(0)
        paragraph.paragraph_format.space_before = Pt(3)
        paragraph.paragraph_format.space_after = Pt(4)
        paragraph.paragraph_format.keep_together = True
        run = paragraph.add_run(f"{number}. ")
        _set_run_font(run, BODY_FONT_SIZE, bold=True)

    def _add_content_blocks(
        self,
        first_paragraph,
        content: str,
        parent=None,
        single_paragraph: bool = False,
        images: list[Path] | None = None,
    ) -> None:
        segments = _split_content_segments(content)
        paragraph = first_paragraph
        has_output = False
        for kind, first_value, second_value in segments:
            if kind == "table":
                self.add_tabular(
                    first_value,
                    second_value,
                    parent=parent,
                    images=images,
                )
                has_output = True
                continue

            part = first_value
            if has_output:
                if single_paragraph:
                    paragraph.add_run().add_break()
                else:
                    paragraph = parent.add_paragraph() if parent is not None else self.doc.add_paragraph()
                    paragraph.paragraph_format.first_line_indent = Cm(0.74)
                    paragraph.paragraph_format.space_after = Pt(2)
            if IMAGE_PATTERN.fullmatch(part.strip()):
                paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            self.add_mixed(paragraph, part, images=images)
            has_output = True

    def _add_image(
        self,
        paragraph,
        path: Path,
        max_width: float,
        max_height: float | None = None,
    ) -> None:
        try:
            run = paragraph.add_run()
            width = max_width
            height = None
            if max_height is not None:
                width, height = self._fit_image_dimensions(
                    path,
                    max_width=max_width,
                    max_height=max_height,
                )
            if height is None:
                run.add_picture(str(path), width=Inches(width))
            else:
                run.add_picture(str(path), width=Inches(width), height=Inches(height))
        except Exception:
            self.diagnostics.missing_images += 1
            self.diagnostics.warnings.append(f"插图无法写入：{path.name}")

    def add_choices(self, choices: list[str]) -> None:
        plain_lengths = [len(re.sub(r"\\[A-Za-z]+|[{}$\\]", "", value)) for value in choices]
        max_length = max(plain_lengths, default=0)
        columns = 4 if len(choices) <= 4 and max_length <= 10 else 2 if max_length <= 24 else 1
        rows = (len(choices) + columns - 1) // columns
        table = self.doc.add_table(rows=rows, cols=columns)
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.autofit = False
        _set_table_borders(table)
        total_twips = 9000
        width = total_twips // columns
        for row_index, row in enumerate(table.rows):
            _prevent_row_split(row)
            for col_index, cell in enumerate(row.cells):
                _set_cell_width(cell, width)
                _set_cell_margins(cell, 80, 70, 80, 70)
                choice_index = row_index * columns + col_index
                p = cell.paragraphs[0]
                p.paragraph_format.space_after = Pt(0)
                if choice_index >= len(choices):
                    continue
                label = chr(ord("A") + choice_index)
                run = p.add_run(f"{label}. ")
                _set_run_font(run, BODY_FONT_SIZE, bold=True)
                self.add_mixed(p, choices[choice_index], BODY_FONT_SIZE)
        after = self.doc.add_paragraph()
        after.paragraph_format.space_after = Pt(1)

    def add_tabular(
        self,
        column_spec: str,
        body: str,
        parent=None,
        images: list[Path] | None = None,
    ) -> None:
        alignments = [char for char in column_spec if char in "lcr"] or ["c"]
        cleaned = re.sub(r"\\(?:toprule|midrule|bottomrule|hline)\b", "", body)
        cleaned = re.sub(
            r"\\(?:cline|cmidrule)(?:\([^)]*\))?\s*\{[^{}]*\}",
            "",
            cleaned,
        )
        raw_rows = [row.strip() for row in re.split(r"\\\\(?:\[[^]]*\])?", cleaned) if row.strip()]
        source_rows = [
            [_parse_table_cell(value) for value in _split_table_cells(row)]
            for row in raw_rows
        ]
        if not source_rows:
            return
        column_count = min(max(1, len(alignments)), 32)
        parsed_rows: list[list[TableCellPlacement]] = []
        for row_index, source_row in enumerate(source_rows):
            placements: list[TableCellPlacement] = []
            start_col = 0
            for source_cell in source_row:
                if start_col >= column_count:
                    if source_cell.text:
                        self.diagnostics.warnings.append(
                            f"表格第 {row_index + 1} 行超出声明列数，末尾内容未写入。"
                        )
                    continue
                colspan = min(source_cell.colspan, column_count - start_col)
                rowspan = min(source_cell.rowspan, len(source_rows) - row_index)
                if colspan != source_cell.colspan or rowspan != source_cell.rowspan:
                    self.diagnostics.warnings.append(
                        f"表格第 {row_index + 1} 行合并范围超界，已限制在表格内。"
                    )
                safe_cell = TableCellSpec(
                    text=source_cell.text,
                    colspan=max(1, colspan),
                    rowspan=max(1, rowspan),
                    alignment=source_cell.alignment,
                )
                placements.append(TableCellPlacement(safe_cell, start_col))
                start_col += safe_cell.colspan
            parsed_rows.append(placements)
        table = (
            parent.add_table(rows=len(parsed_rows), cols=column_count, width=Inches(4.5))
            if parent is not None
            else self.doc.add_table(rows=len(parsed_rows), cols=column_count)
        )
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.autofit = False
        _set_table_borders(table, "7F7F7F", 5)
        if column_count == 3:
            first_column_lengths = [
                len(_clean_plain_text(placement.cell.text))
                for row in parsed_rows
                for placement in row
                if placement.start_col == 0 and placement.cell.colspan == 1
            ]
            later_column_lengths = [
                len(_clean_plain_text(placement.cell.text))
                for row in parsed_rows
                for placement in row
                if placement.start_col > 0
            ]
            use_narrow_first = (
                max(first_column_lengths, default=0) <= 8
                and max(later_column_lengths, default=0) > 8
            )
        else:
            use_narrow_first = False
        column_widths = (
            [1080, 3960, 3960]
            if use_narrow_first
            else [9000 // column_count] * column_count
        )
        _set_table_geometry(table, column_widths)
        if all(placement.cell.rowspan == 1 for placement in parsed_rows[0]):
            _repeat_table_header(table.rows[0])
        covered: dict[tuple[int, int], tuple[int, int]] = {}
        for row_index, values in enumerate(parsed_rows):
            row = table.rows[row_index]
            _prevent_row_split(row)
            for cell in row.cells:
                cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
                _set_cell_margins(cell, 65, 85, 65, 85)

            for placement in values:
                value = placement.cell
                start_col = placement.start_col
                end_col = start_col + value.colspan - 1
                end_row = row_index + value.rowspan - 1
                rectangle = {
                    (target_row, target_col)
                    for target_row in range(row_index, end_row + 1)
                    for target_col in range(start_col, end_col + 1)
                }
                conflicts = rectangle.intersection(covered)
                if conflicts:
                    if not value.text and rectangle.issubset(covered):
                        continue
                    anchor = covered[next(iter(conflicts))]
                    conflict_cell = table.cell(*anchor)
                    conflict_paragraph = conflict_cell.paragraphs[0]
                    if value.text:
                        conflict_paragraph.add_run().add_break()
                        self.add_mixed(
                            conflict_paragraph,
                            value.text,
                            SMALL_FONT_SIZE,
                            images=images,
                            max_image_width=max(
                                0.5,
                                sum(column_widths[start_col:end_col + 1]) / 1440 - 0.2,
                            ),
                            max_image_height=1.65,
                        )
                        self.diagnostics.warnings.append(
                            f"表格第 {row_index + 1} 行合并区域冲突，内容已保留在相邻合并格。"
                        )
                    continue
                cell = table.cell(row_index, start_col)
                if end_col > start_col or end_row > row_index:
                    cell = cell.merge(table.cell(end_row, end_col))
                    for coordinate in rectangle:
                        if coordinate != (row_index, start_col):
                            covered[coordinate] = (row_index, start_col)

                cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
                _set_cell_margins(cell, 65, 85, 65, 85)
                p = cell.paragraphs[0]
                alignment = value.alignment or alignments[min(start_col, len(alignments) - 1)]
                p.alignment = {"l": WD_ALIGN_PARAGRAPH.LEFT, "c": WD_ALIGN_PARAGRAPH.CENTER, "r": WD_ALIGN_PARAGRAPH.RIGHT}[alignment]
                self.add_mixed(
                    p,
                    value.text,
                    SMALL_FONT_SIZE,
                    images=images,
                    max_image_width=max(
                        0.5,
                        sum(column_widths[start_col:end_col + 1]) / 1440 - 0.2,
                    ),
                    max_image_height=1.65,
                )
        spacer = parent.add_paragraph() if parent is not None else self.doc.add_paragraph()
        spacer.paragraph_format.space_after = Pt(1)

    def add_answers(self, questions: list[PreparedQuestion], numbers: list[int], title: str) -> None:
        p = self.doc.add_paragraph()
        p.paragraph_format.page_break_before = True
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_before = Pt(12)
        p.paragraph_format.space_after = Pt(14)
        p.paragraph_format.keep_with_next = True
        run = p.add_run(f"{title} 参考答案与解析")
        _set_run_font(run, 16, bold=True, cjk_font=CJK_HEADING_FONT)
        for item, number in zip(questions, numbers):
            p = self.doc.add_paragraph()
            p.paragraph_format.space_before = Pt(6)
            p.paragraph_format.space_after = Pt(2)
            p.paragraph_format.keep_with_next = True
            run = p.add_run(f"{number}. ")
            _set_run_font(run, BODY_FONT_SIZE, bold=True)
            if item.answer.strip():
                self._add_content_blocks(p, item.answer)
            else:
                run = p.add_run("暂无答案与解析。")
                _set_run_font(run, SMALL_FONT_SIZE, color=RGBColor(127, 127, 127))

    def save_bytes(self) -> bytes:
        properties = self.doc.core_properties
        properties.title = "本地题库 可编辑 Word 试卷"
        properties.subject = "高中数学试卷"
        properties.author = "本地题库"
        properties.keywords = "数学, 试卷, OMML, 可编辑公式"
        output = BytesIO()
        self.doc.save(output)
        return output.getvalue()


def create_word_bundle_zip(title: str, main_docx_bytes: bytes, ans_docx_bytes: bytes) -> bytes:
    """Create an in-memory ZIP package containing the clean exam DOCX and the answers DOCX."""
    safe_title = re.sub(r'[/\\?%*:|"<>]', "_", title.strip()) or "试卷"
    zip_buffer = BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{safe_title}.docx", main_docx_bytes)
        zf.writestr(f"{safe_title}_含答案与解析.docx", ans_docx_bytes)
    return zip_buffer.getvalue()


def _split_table_cells(row: str) -> list[str]:
    cells: list[str] = []
    current: list[str] = []
    depth = 0
    index = 0
    while index < len(row):
        char = row[index]
        if char == "{" and (index == 0 or row[index - 1] != "\\"):
            depth += 1
        elif char == "}" and (index == 0 or row[index - 1] != "\\"):
            depth = max(0, depth - 1)
        if char == "&" and depth == 0 and (index == 0 or row[index - 1] != "\\"):
            cells.append("".join(current).strip())
            current = []
        else:
            current.append(char)
        index += 1
    cells.append("".join(current).strip())
    return cells


def _resolve_image_paths(question: dict, uploads_dir: str | Path | None) -> list[Path]:
    root = Path(uploads_dir) if uploads_dir else None
    values: list[str] = []
    stored = question.get("image_paths", [])
    if isinstance(stored, list):
        values.extend(str(item) for item in stored)
    values.extend(IMAGE_PATTERN.findall(question.get("content", "") or ""))
    values.extend(IMAGE_PATTERN.findall(question.get("answer_markdown", "") or ""))
    paths: list[Path] = []
    seen: set[str] = set()
    for value in values:
        basename = Path(value).name
        if not basename or basename in seen:
            continue
        seen.add(basename)
        candidate = root / basename if root else Path(value)
        if candidate.exists():
            paths.append(candidate)
    return paths


def _prepare_question(item: dict, uploads_dir: str | Path | None) -> PreparedQuestion:
    question = dict(item.get("question", {}) or {})
    content = question.get("content", "") or ""
    choices: list[str] = []
    match = CHOICES_PATTERN.search(content)
    if match:
        stem = (content[: match.start()] + content[match.end() :]).strip()
        choices = [
            _strip_choice_label(part)
            for part in re.split(r"\\item\b", match.group(1))
            if part.strip()
        ]
    else:
        stem_lines: list[str] = []
        for line in content.splitlines():
            option = re.match(r"^\s*[-*]?\s*[A-D][\.、]\s*(.*)$", line)
            if option:
                choices.append(option.group(1).strip())
            else:
                stem_lines.append(line)
        stem = "\n".join(stem_lines).strip()
    if not _should_preserve_inline_image_positions(stem):
        stem = IMAGE_PATTERN.sub("", stem)
    stem = re.sub(r"\\begin\{tikzpicture\}[\s\S]*?\\end\{tikzpicture\}", "", stem).strip()
    answer = question.get("answer_markdown", "") or ""
    answer_clean = IMAGE_PATTERN.sub("", answer)
    answer_clean = re.sub(r"\\begin\{tikzpicture\}[\s\S]*?\\end\{tikzpicture\}", "", answer_clean).strip()
    try:
        solution_space = max(0.0, float(item.get("solution_space") or question.get("solution_space") or 0))
    except (TypeError, ValueError):
        solution_space = 0.0
    return PreparedQuestion(
        question=question,
        score=int(item.get("score", 5)),
        stem=stem,
        choices=choices,
        answer=answer_clean,
        images=_resolve_image_paths(question, uploads_dir),
        solution_space=solution_space,
        source=str(question.get("source") or "").strip(),
        show_source=item.get("show_source") is not False,
    )


def build_word_document(
    title: str,
    subtitle: str,
    paper_type: str,
    questions_data: list,
    *,
    include_answers: bool = False,
    show_secret: bool = True,
    show_notice: bool = True,
    uploads_dir: str | Path | None = None,
    question_types: list | None = None,
    section_order: list | None = None,
    content_blocks: list | None = None,
    preserve_order: bool = False,
) -> tuple[bytes, dict]:
    """重导出并发闸入口：Word 排版（pandoc/OMML）与 PDF 编译共用全局闸。"""
    from mathbank import teacher_portal

    with teacher_portal.export_slot():
        return _build_word_document_impl(
            title, subtitle, paper_type, questions_data,
            include_answers=include_answers, show_secret=show_secret,
            show_notice=show_notice, uploads_dir=uploads_dir,
            question_types=question_types, section_order=section_order,
            content_blocks=content_blocks, preserve_order=preserve_order,
        )


def _build_word_document_impl(
    title: str,
    subtitle: str,
    paper_type: str,
    questions_data: list,
    *,
    include_answers: bool = False,
    show_secret: bool = True,
    show_notice: bool = True,
    uploads_dir: str | Path | None = None,
    question_types: list | None = None,
    section_order: list | None = None,
    content_blocks: list | None = None,
    preserve_order: bool = False,
) -> tuple[bytes, dict]:
    """Build an A4 editable DOCX and return bytes plus conversion diagnostics."""
    prepared = [_prepare_question(item, uploads_dir) for item in questions_data]
    diagnostics = WordExportDiagnostics(answer_card_omitted=(paper_type == "exam_19"))
    if diagnostics.answer_card_omitted:
        diagnostics.warnings.append("Word 版本仅导出试卷正文，不包含答题卡。")

    formula_sources: list[str] = []
    for item in prepared:
        formula_sources.extend((item.stem, item.answer, *item.choices))
    formula_sources.extend(
        str(block.get("content") or "")
        for block in content_blocks or []
        if isinstance(block, dict) and block.get("type") == "text"
    )
    formulas = _extract_formulas(formula_sources)
    converter = PandocOmmlConverter()
    omml_map = converter.convert_many(formulas)
    if formulas and not converter.pandoc_path:
        diagnostics.warnings.append("未检测到 Pandoc，公式将尝试转为清晰图片。")
    elif len(omml_map) < len(formulas):
        diagnostics.warnings.append("少数公式无法转为 Word 原生公式，已尝试清晰图片兜底。")

    builder = WordExamBuilder(omml_map, diagnostics)
    total_score = sum(item.score for item in prepared)
    builder.add_title_block(
        title,
        subtitle,
        len(prepared),
        total_score,
        paper_type,
        show_secret,
        show_notice,
    )
    if include_answers:
        builder.add_answer_version_heading(title)

    grouped: dict[str, list[PreparedQuestion]] = {}
    for item in prepared:
        q_type = item.question.get("question_type", "single_choice")
        grouped.setdefault(q_type, []).append(item)

    number_by_object: dict[int, int] = {}
    ordered_items: list[PreparedQuestion] = []
    next_number = 1
    section_index = 0
    labels = custom_type_labels(question_types)
    if paper_type == "handout":
        prepared_by_id = {int(item.question.get("id")): item for item in prepared if item.question.get("id") is not None}
        next_number = 1
        for block in content_blocks or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") != "questions":
                builder.add_handout_content_block(block)
                continue
            module_items = [prepared_by_id[qid] for qid in block.get("question_ids", []) if qid in prepared_by_id]
            module_groups: dict[str, list[PreparedQuestion]] = {}
            for item in module_items:
                q_type = item.question.get("question_type", "single_choice")
                module_groups.setdefault(q_type, []).append(item)
            for q_type in paper_type_order(module_groups, "quiz", question_types, section_order):
                items = module_groups.get(q_type, [])
                if not items:
                    continue
                ordered_items.extend(items)
                section_index += 1
                builder.add_section_heading(q_type, items, "quiz", section_index, labels)
                for item in items:
                    number_by_object[id(item)] = next_number
                    builder.add_question(item, next_number, include_answer=include_answers)
                    next_number += 1
        for item in prepared:
            if item not in ordered_items:
                ordered_items.append(item)
                number_by_object[id(item)] = next_number
                builder.add_question(item, next_number, include_answer=include_answers)
                next_number += 1
    elif preserve_order:
        # 错题本等“稳打题号”文档：按传入顺序逐题排，不按题型分节、不重新编号，
        # 题干前的号就是纸上的稳定题号（删除/掌握后允许跳号）。
        for item in prepared:
            try:
                number = int(item.question.get("print_number") or 0)
            except (TypeError, ValueError):
                number = 0
            if number <= 0:
                number = next_number
            ordered_items.append(item)
            number_by_object[id(item)] = number
            builder.add_question(item, number, include_answer=include_answers)
            next_number = max(next_number, number) + 1
    else:
        for q_type in paper_type_order(grouped, paper_type, question_types, section_order):
            items = grouped.get(q_type, [])
            if not items:
                continue
            ordered_items.extend(items)
            section_index += 1
            builder.add_section_heading(q_type, items, paper_type, section_index, labels)
            current = EXAM_19_STARTS[q_type] if paper_type == "exam_19" else next_number
            for item in items:
                number_by_object[id(item)] = current
                builder.add_question(item, current, include_answer=include_answers)
                current += 1
            if paper_type != "exam_19":
                next_number = current

    output = builder.save_bytes()
    if diagnostics.fallback_formulas:
        diagnostics.warnings.append(f"{diagnostics.fallback_formulas} 处公式以图片保真，不能在 Word 中直接编辑。")
    if diagnostics.failed_formulas:
        diagnostics.warnings.append(f"{diagnostics.failed_formulas} 处公式未能转换，文档中已用红字标出。")
    return output, diagnostics.to_dict()
