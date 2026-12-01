"""Word「每日作业（每日填选）」版式骨架。

每日作业题包（``homework_render``）的卷面语言是：DAILY 小标 + 大标题 + 姓名/日期行 +
紫色题型栏 + 悬挂题号 + 双列选项 + 过程作答线 + 页码页脚。错题本（闯关 / 作业批改 /
课中讲义）不再各自排版，统一复用这一套骨架，保证老师打印出来的纸长得一样。

本模块只负责排版，不读库：
* 调用方把每道题整理成 item 字典（见 ``build_worksheet_document`` 的 docstring）；
* 公式用 ``PandocOmmlConverter`` 转成 Word 原生 OMML；
* 图片既可以作为独立配图居中排，也可以锚在题干 Markdown 里跟着文字走。
"""

from __future__ import annotations

import html as html_lib
import io
import math
import re
import unicodedata
from pathlib import Path

from docx.enum.table import WD_ALIGN_VERTICAL, WD_ROW_HEIGHT_RULE
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from mathbank.word_export_helper import (
    IMAGE_PATTERN,
    MathToken,
    PandocOmmlConverter,
    WordExamBuilder,
    WordExportDiagnostics,
    _set_cell_margins,
    _set_table_borders,
    tokenize_mixed_content,
)

ACCENT = RGBColor(0x6D, 0x28, 0xD9)
INK = RGBColor(0x11, 0x18, 0x27)
MUTED = RGBColor(0x6B, 0x72, 0x80)
DANGER = RGBColor(0xB4, 0x23, 0x18)
SUCCESS = RGBColor(0x04, 0x78, 0x57)
BODY_FONT = "微软雅黑"
LATIN_FONT = "Cambria"
BODY_SIZE = 10.5
PAGE_WIDTH_CM = 16.8
QUESTION_INDENT_CM = 0.98
ANSWER_SOFT = "F8F7FC"
ANSWER_BORDER = "C4B5FD"
SECTION_FILL = "6D28D9"
RULE = "6D28D9"
WORK_LINE_COLOR = RGBColor(0xCB, 0xC2, 0xE8)
CN_NUMERALS = "一二三四五六七八九十"
# 教师版答案版式：inline = 答案跟在每道题后（默认），end = 统一排在卷末「参考答案与解析」。
ANSWER_LAYOUT_INLINE = "inline"
ANSWER_LAYOUT_END = "end"
ANSWER_LAYOUTS = (ANSWER_LAYOUT_INLINE, ANSWER_LAYOUT_END)
# 首页标题右侧的小二维码（学生入口 / 上传作业）：3cm 印在纸上手机能扫，
# 右列固定 3.4cm，标题栏拿剩下的版心宽，长标题仍然不用挤成两行。
HEADER_QR_WIDTH_CM = 3.0
HEADER_QR_BLOCK_CM = 3.4
HEADER_QR_WIDTH_IN = HEADER_QR_WIDTH_CM / 2.54
# 版心宽 16.8cm：配图单图 6.8cm 封顶、并排两图各 4.5cm；WordExamBuilder 的输入是英寸。
FIGURE_WIDTH_CM = 6.8
FIGURE_HEIGHT_CM = 5.2
FIGURE_WIDTH_IN = FIGURE_WIDTH_CM / 2.54
FIGURE_HEIGHT_IN = FIGURE_HEIGHT_CM / 2.54


def normalize_answer_layout(value) -> str:
    """Accept only the two documented layouts; anything else falls back to inline."""

    text = str(value or "").strip().lower()
    return text if text in ANSWER_LAYOUTS else ANSWER_LAYOUT_INLINE

# OOXML 属性有固定顺序：插错位置时 Word 会把整段属性判为无效。
_PPR_AFTER_SHD = (
    "w:tabs", "w:suppressAutoHyphens", "w:kinsoku", "w:wordWrap", "w:overflowPunct",
    "w:topLinePunct", "w:autoSpaceDE", "w:autoSpaceDN", "w:bidi", "w:adjustRightInd",
    "w:snapToGrid", "w:spacing", "w:ind", "w:contextualSpacing", "w:mirrorIndents",
    "w:suppressOverlap", "w:jc", "w:textDirection", "w:textAlignment",
    "w:textboxTightWrap", "w:outlineLvl", "w:divId", "w:cnfStyle", "w:rPr",
    "w:sectPr", "w:pPrChange",
)
_TBLPR_AFTER_BORDERS = (
    "w:shd", "w:tblLayout", "w:tblCellMar", "w:tblLook", "w:tblCaption",
    "w:tblDescription", "w:tblPrChange",
)


# ---------------------------------------------------------------------------
# 低层样式工具（与每日作业题包保持一致）
# ---------------------------------------------------------------------------


def _insert_ordered(parent, element, successors) -> None:
    for tag in successors:
        node = parent.find(qn(tag))
        if node is not None:
            node.addprevious(element)
            return
    parent.append(element)


def _set_run_font(run, size: float = BODY_SIZE, *, color: RGBColor | None = None, bold: bool = False) -> None:
    run.font.name = LATIN_FONT
    run.font.size = Pt(size)
    run.bold = bold
    if color is not None:
        run.font.color.rgb = color
    r_pr = run._element.get_or_add_rPr()
    r_fonts = r_pr.find(qn("w:rFonts"))
    if r_fonts is None:
        r_fonts = OxmlElement("w:rFonts")
        r_pr.append(r_fonts)
    r_fonts.set(qn("w:eastAsia"), BODY_FONT)
    r_fonts.set(qn("w:ascii"), LATIN_FONT)
    r_fonts.set(qn("w:hAnsi"), LATIN_FONT)


def _paragraph_border(paragraph, edge: str, color: str, size: int, space: int = 4) -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    borders = p_pr.find(qn("w:pBdr"))
    if borders is None:
        borders = OxmlElement("w:pBdr")
        _insert_ordered(p_pr, borders, ("w:shd",) + _PPR_AFTER_SHD)
    element = OxmlElement(f"w:{edge}")
    element.set(qn("w:val"), "single")
    element.set(qn("w:sz"), str(size))
    element.set(qn("w:space"), str(space))
    element.set(qn("w:color"), color)
    borders.append(element)


def _shade_cell(cell, fill: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), fill)
    _insert_ordered(tc_pr, shading, ("w:noWrap", "w:tcMar", "w:textDirection", "w:tcFitText", "w:vAlign", "w:hideMark"))


def _clean_text(raw: str) -> str:
    text = re.sub(r"<[^>]+>", "", raw)
    text = html_lib.unescape(text).replace("\u00a0", " ")
    return re.sub(r"[ \t]+", " ", text).strip()


def _plain_preview(text: str) -> str:
    """Estimate printable width from Markdown/LaTeX: never written to Word."""

    value = str(text or "").replace("$", "")
    value = re.sub(r"\\[a-zA-Z]+\s*", "", value)
    return value.replace("{", "").replace("}", "").strip()


def _east_asian_width(char: str) -> str:
    return unicodedata.east_asian_width(char)


def _display_units(text: str) -> int:
    units = 0
    for char in str(text or ""):
        units += 2 if _east_asian_width(char) in {"W", "F"} else 1
    return units


def _title_size(title: str, *, narrow: bool = False) -> float:
    """标题字号：带首页二维码时标题栏只剩 13cm 左右，字号要收一档才不会折行。"""

    units = _display_units(title)
    if narrow:
        if units <= 18:
            return 21
        if units <= 30:
            return 16
        return 14
    if units <= 16:
        return 26
    if units <= 30:
        return 21
    return 17


# ---------------------------------------------------------------------------
# 2026 一模图片式公式 HTML
# ---------------------------------------------------------------------------


def _image_width(style: str) -> float:
    match = re.search(r"width\s*:\s*([0-9.]+)\s*pt", style or "", re.IGNORECASE)
    if match:
        try:
            return max(8.0, min(160.0, float(match.group(1))))
        except ValueError:
            pass
    return 14.0


def _image_height(style: str) -> float | None:
    match = re.search(r"height\s*:\s*([0-9.]+)\s*pt", style or "", re.IGNORECASE)
    if match:
        try:
            return max(8.0, min(80.0, float(match.group(1))))
        except ValueError:
            return None
    return None


def _append_html(paragraph, raw: str, size: float, html_root: Path | None) -> None:
    """Append a small HTML fragment (text, <br>, formula <img>) to a paragraph."""

    if not raw:
        return
    tokens = re.split(r"(<img\b[^>]*>|<br\s*/?>)", raw, flags=re.IGNORECASE)
    for token in tokens:
        if not token:
            continue
        if re.match(r"^<br\s*/?>$", token, re.IGNORECASE):
            paragraph.add_run().add_break()
            continue
        if re.match(r"^<img\b", token, re.IGNORECASE):
            src_match = re.search(r'src\s*=\s*["\']([^"\']+)["\']', token, re.IGNORECASE)
            style_match = re.search(r'style\s*=\s*["\']([^"\']*)["\']', token, re.IGNORECASE)
            class_match = re.search(r'class\s*=\s*["\']([^"\']*)["\']', token, re.IGNORECASE)
            src = src_match.group(1) if src_match else ""
            image_path = _html_image_path(src, html_root)
            if image_path is not None:
                try:
                    style_text = style_match.group(1) if style_match else ""
                    height_pt = _image_height(style_text)
                    if height_pt and "fig" not in (class_match.group(1) if class_match else "").lower():
                        # 公式截图按正文行高归一，个别高分数式不该压过整段文字。
                        height_pt = min(height_pt, 21.0)
                    width_pt = _image_width(style_text)
                    run = paragraph.add_run()
                    if height_pt:
                        run.add_picture(str(image_path), height=Pt(height_pt))
                    else:
                        run.add_picture(str(image_path), width=Pt(width_pt))
                    continue
                except Exception:
                    pass
            run = paragraph.add_run("[公式]")
            _set_run_font(run, 9, color=MUTED)
            continue
        text = _clean_text(token)
        if text:
            _set_run_font(paragraph.add_run(text), size)


def _html_image_path(src: str, html_root: Path | None) -> Path | None:
    value = str(src or "").strip()
    if not value:
        return None
    if value.startswith("/static/uploads/"):
        from mathbank.paths import UPLOADS_DIR

        candidate = UPLOADS_DIR / value[len("/static/uploads/"):]
    elif value.startswith("uploads/"):
        from mathbank.paths import UPLOADS_DIR

        candidate = UPLOADS_DIR / value[len("uploads/"):]
    elif html_root is not None:
        candidate = Path(html_root) / value
    else:
        candidate = Path(value)
    try:
        candidate = candidate.resolve()
    except OSError:
        return None
    return candidate if candidate.is_file() else None


# ---------------------------------------------------------------------------
# 版面构件
# ---------------------------------------------------------------------------


def _add_section_head(doc, text: str) -> None:
    table = doc.add_table(rows=1, cols=1)
    table.autofit = False
    cell = table.rows[0].cells[0]
    cell.width = Cm(PAGE_WIDTH_CM)
    _shade_cell(cell, SECTION_FILL)
    cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
    paragraph = cell.paragraphs[0]
    paragraph.paragraph_format.space_before = Pt(4)
    paragraph.paragraph_format.space_after = Pt(4)
    _set_run_font(paragraph.add_run(text), 11, color=RGBColor(0xFF, 0xFF, 0xFF), bold=True)
    spacer = doc.add_paragraph()
    spacer.paragraph_format.space_after = Pt(4)


def _add_work_lines(doc, lines: int) -> None:
    """Process lines under a question: 20pt rhythm, first line labelled 过程：."""

    lines = max(1, int(lines or 1))
    for index in range(lines):
        paragraph = doc.add_paragraph()
        paragraph.paragraph_format.left_indent = Cm(QUESTION_INDENT_CM)
        paragraph.paragraph_format.space_before = Pt(2 if index == 0 else 0)
        paragraph.paragraph_format.space_after = Pt(0)
        paragraph.paragraph_format.line_spacing = Pt(20)
        paragraph.paragraph_format.keep_with_next = index < lines - 1
        # 连续段落用 pBdr 画同类边框时 Word 会合并成一条，只能靠制表位前导符画线。
        paragraph.paragraph_format.tab_stops.add_tab_stop(
            Cm(PAGE_WIDTH_CM), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.LINES
        )
        if index == 0:
            _set_run_font(paragraph.add_run("过程："), 8.5, color=MUTED)
        _set_run_font(paragraph.add_run("\t"), 8.5, color=WORK_LINE_COLOR)


def _choice_parts(choice) -> tuple[str, str]:
    """选项可以是 Markdown 字符串，也可以是 {"markdown":…, "html":…}（图片式公式）."""

    if isinstance(choice, dict):
        return str(choice.get("markdown") or ""), str(choice.get("html") or "")
    return str(choice or ""), ""


def _add_choice_table(builder, doc, choices: list, images: list[Path], html_root: Path | None) -> None:
    plain_lengths = []
    for choice in choices:
        markdown, html = _choice_parts(choice)
        plain_lengths.append(_display_units(_plain_preview(markdown or _clean_text(html))))
    longest = max(plain_lengths, default=0)
    columns = 1 if longest > 32 else 2
    rows = (len(choices) + columns - 1) // columns
    table = doc.add_table(rows=rows, cols=columns)
    table.autofit = False
    for index, choice in enumerate(choices):
        row_index = index // columns
        col_index = index % columns
        cell = table.rows[row_index].cells[col_index]
        cell.width = Cm(16.4 if columns == 1 else 8.2)
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        paragraph = cell.paragraphs[0]
        paragraph.paragraph_format.space_before = Pt(0)
        paragraph.paragraph_format.space_after = Pt(0)
        paragraph.paragraph_format.line_spacing = 1.05
        _set_run_font(paragraph.add_run(f"{'ABCD'[index]}. "), BODY_SIZE, color=ACCENT, bold=True)
        markdown, html = _choice_parts(choice)
        if markdown:
            builder.add_mixed(
                paragraph, markdown, BODY_SIZE, images=images,
                max_image_width=FIGURE_WIDTH_IN, max_image_height=FIGURE_HEIGHT_IN,
            )
        elif html:
            _append_html(paragraph, html, BODY_SIZE, html_root)
    for row in table.rows:
        row.height = Cm(0.5)
        row.height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
        cant_split = OxmlElement("w:cantSplit")
        row._tr.get_or_add_trPr().append(cant_split)
        for cell in row.cells:
            for paragraph in cell.paragraphs:
                paragraph.paragraph_format.keep_with_next = True


def _add_answer_paragraph(builder, doc, label: str, color: RGBColor, *, markdown: str = "",
                          html: str = "", html_root: Path | None = None, size: float = 10.0,
                          keep_together: bool = False, images: list[Path] | None = None):
    paragraph = doc.add_paragraph()
    paragraph.paragraph_format.left_indent = Cm(QUESTION_INDENT_CM)
    paragraph.paragraph_format.space_before = Pt(2)
    paragraph.paragraph_format.space_after = Pt(3)
    paragraph.paragraph_format.keep_together = keep_together
    _set_run_font(paragraph.add_run(label), 9, color=color, bold=True)
    if markdown:
        builder.add_mixed(
            paragraph, markdown, size, images=images,
            max_image_width=FIGURE_WIDTH_IN, max_image_height=FIGURE_HEIGHT_IN,
        )
    elif html:
        _append_html(paragraph, html, size, html_root)
    return paragraph


def _add_question(builder, doc, item: dict, *, include_answers: bool, html_root: Path | None) -> None:
    stem_markdown = str(item.get("stem_markdown") or "").strip()
    stem_html = str(item.get("stem_html") or "").strip()
    images = [Path(path) for path in item.get("images") or [] if Path(path).exists()]
    choices = [choice for choice in item.get("choices") or [] if _choice_parts(choice) != ("", "")]
    anchored_text = "\n".join([
        stem_markdown,
        *[_choice_parts(choice)[0] for choice in choices],
        str(item.get("answer_markdown") or ""),
        str(item.get("explain_markdown") or ""),
    ])
    anchored = {Path(match.group(1)).name for match in IMAGE_PATTERN.finditer(anchored_text)}
    inline_images = [path for path in images if path.name in anchored]
    detached_images = [path for path in images if path.name not in anchored]

    paragraph = doc.add_paragraph()
    paragraph.paragraph_format.left_indent = Cm(QUESTION_INDENT_CM)
    paragraph.paragraph_format.first_line_indent = Cm(-QUESTION_INDENT_CM)
    paragraph.paragraph_format.tab_stops.add_tab_stop(Cm(QUESTION_INDENT_CM))
    paragraph.paragraph_format.space_before = Pt(3)
    paragraph.paragraph_format.space_after = Pt(6)
    paragraph.paragraph_format.keep_together = True
    paragraph.paragraph_format.keep_with_next = True
    _set_run_font(paragraph.add_run(f"{item.get('number')}."), BODY_SIZE, color=ACCENT, bold=True)
    paragraph.add_run("\t")
    if stem_markdown:
        builder.add_mixed(
            paragraph, stem_markdown, BODY_SIZE, images=inline_images,
            max_image_width=FIGURE_WIDTH_IN, max_image_height=FIGURE_HEIGHT_IN,
        )
    elif stem_html:
        _append_html(paragraph, stem_html, BODY_SIZE, html_root)
    provenance = str(item.get("provenance") or "").strip()
    if provenance:
        _set_run_font(paragraph.add_run(f"　（{provenance}）"), 8.5, color=MUTED)
    code = str(item.get("code") or "").strip()
    if code and include_answers:
        # 教师版留一个浅灰题号小码，方便回题库核对；学生版保持卷面干净。
        _set_run_font(paragraph.add_run(f"　{code}"), 8.5, color=MUTED)

    if detached_images:
        figure = doc.add_paragraph()
        figure.alignment = WD_ALIGN_PARAGRAPH.CENTER
        figure.paragraph_format.space_before = Pt(2)
        figure.paragraph_format.space_after = Pt(4)
        # 版心宽 16.8cm：单图 6.8cm、并排两图各 4.5cm；WordExamBuilder 收的是英寸，
        # 这里的尺寸按厘米设计，直接当英寸传会让一张图占满整页并压出右边距。
        max_width = FIGURE_WIDTH_CM if len(detached_images) == 1 else 4.5
        max_height = FIGURE_HEIGHT_CM if len(detached_images) == 1 else 3.4
        for index, path in enumerate(detached_images):
            if index:
                figure.add_run("  ")
            builder._add_image(
                figure, path,
                max_width=max_width / 2.54,
                max_height=max_height / 2.54,
            )

    if choices:
        _add_choice_table(builder, doc, choices, inline_images, html_root)
    elif str(item.get("choices_html") or "").strip():
        paragraph = doc.add_paragraph()
        paragraph.paragraph_format.space_after = Pt(3)
        _append_html(paragraph, str(item["choices_html"]), BODY_SIZE, html_root)

    if include_answers:
        _add_answer_block(builder, doc, item, html_root=html_root, images=inline_images)
    else:
        _add_work_lines(doc, int(item.get("work_lines") or 2))


def _answer_texts(item: dict) -> tuple[str, str, str, str, str]:
    """Return the five answer-bearing fields of one worksheet item."""

    return (
        str(item.get("student_answer") or "").strip(),
        str(item.get("answer_markdown") or "").strip(),
        str(item.get("answer_html") or "").strip(),
        str(item.get("explain_markdown") or "").strip(),
        str(item.get("explain_html") or "").strip(),
    )


def _has_answer_block(item: dict) -> bool:
    # 只写了老师批注、没有答案与解析的题（例如照片批改的解答题）也要印出批注。
    return any(_answer_texts(item)) or bool(str(item.get("teacher_note") or "").strip())


def _add_answer_block(builder, doc, item: dict, *, html_root: Path | None,
                      images: list[Path] | None = None) -> None:
    """学生答案 + 答案 + 解析：题后与卷末两种版式共用同一段渲染。"""

    student_answer, answer_markdown, answer_html, explain_markdown, explain_html = _answer_texts(item)
    if student_answer:
        paragraph = doc.add_paragraph()
        paragraph.paragraph_format.left_indent = Cm(QUESTION_INDENT_CM)
        paragraph.paragraph_format.space_before = Pt(2)
        paragraph.paragraph_format.space_after = Pt(2)
        _set_run_font(paragraph.add_run("学生答案："), 9, color=MUTED)
        _set_run_font(paragraph.add_run(student_answer), 10, color=DANGER, bold=True)
    if answer_markdown or answer_html:
        _add_answer_paragraph(
            builder, doc, str(item.get("answer_label") or "答案："), SUCCESS,
            markdown=answer_markdown, html=answer_html, html_root=html_root,
            keep_together=True, images=images,
        )
    if explain_markdown or explain_html:
        _add_answer_paragraph(
            builder, doc, str(item.get("explain_label") or "解析："), ACCENT,
            markdown=explain_markdown, html=explain_html, html_root=html_root,
            images=images,
        )
    note = str(item.get("teacher_note") or "").strip()
    if note:
        # 老师逐题批注单独成段（不再混进「解析」里），导出后学生一眼能看到老师写了什么。
        paragraph = doc.add_paragraph()
        paragraph.paragraph_format.left_indent = Cm(QUESTION_INDENT_CM)
        paragraph.paragraph_format.space_before = Pt(2)
        paragraph.paragraph_format.space_after = Pt(3)
        _set_run_font(paragraph.add_run("教师批注："), 9, color=DANGER, bold=True)
        for index, line in enumerate(note.splitlines()):
            if index:
                paragraph.add_run().add_break()
            _set_run_font(paragraph.add_run(line), 10, color=INK)


def _section_numeral(index: int) -> str:
    return CN_NUMERALS[index - 1] if index <= len(CN_NUMERALS) else str(index)


def _answer_images(item: dict) -> list[Path]:
    """Answer paragraphs reuse the same anchored images as the question body."""

    images = [Path(path) for path in item.get("images") or [] if Path(path).exists()]
    choices = [choice for choice in item.get("choices") or [] if _choice_parts(choice) != ("", "")]
    text = "\n".join([
        str(item.get("stem_markdown") or ""),
        *[_choice_parts(choice)[0] for choice in choices],
        str(item.get("answer_markdown") or ""),
        str(item.get("explain_markdown") or ""),
    ])
    anchored = {Path(match.group(1)).name for match in IMAGE_PATTERN.finditer(text)}
    return [path for path in images if path.name in anchored]


def _add_end_answer_section(builder, doc, items: list[dict], *, html_root: Path | None,
                            numeral: str) -> None:
    """教师版「答案集中」版式：另起一页，按题号列出全部答案与解析。"""

    doc.add_page_break()
    _add_section_head(doc, f"{numeral}、参考答案与解析")
    for item in items:
        paragraph = doc.add_paragraph()
        paragraph.paragraph_format.left_indent = Cm(QUESTION_INDENT_CM)
        paragraph.paragraph_format.first_line_indent = Cm(-QUESTION_INDENT_CM)
        paragraph.paragraph_format.tab_stops.add_tab_stop(Cm(QUESTION_INDENT_CM))
        paragraph.paragraph_format.space_before = Pt(5)
        paragraph.paragraph_format.space_after = Pt(1)
        paragraph.paragraph_format.keep_with_next = True
        _set_run_font(paragraph.add_run(f"{item.get('number')}."), BODY_SIZE, color=ACCENT, bold=True)
        paragraph.add_run("\t")
        type_label = str(item.get("type_label") or "").strip()
        if type_label:
            _set_run_font(paragraph.add_run(f"{type_label}"), 8.5, color=MUTED)
        code = str(item.get("code") or "").strip()
        if code:
            _set_run_font(paragraph.add_run(f"　{code}"), 8.5, color=MUTED)
        if not _has_answer_block(item):
            _set_run_font(paragraph.add_run("　（本题未录入答案与解析）"), 9, color=MUTED)
            continue
        _add_answer_block(builder, doc, item, html_root=html_root, images=_answer_images(item))


def _collect_formulas(texts) -> list[str]:
    values: list[str] = []
    for text in texts:
        for token in tokenize_mixed_content(str(text or "")):
            if isinstance(token, MathToken) and token.latex and token.latex not in values:
                values.append(token.latex)
    return values


def _sections_from_items(items: list[dict]) -> list[dict]:
    """Group consecutive items by their 题型 label, keeping print order."""

    sections: list[dict] = []
    for item in items:
        label = str(item.get("type_label") or "选择题")
        if not sections or sections[-1]["label"] != label:
            sections.append({"label": label, "items": []})
        sections[-1]["items"].append(item)
    return sections


def _add_header_qr_row(builder, doc, *, title: str, subtitle: str, qr_path: Path, caption: str) -> None:
    """首页标题行：左边标题/副标题，右边一个小二维码（与作业 PDF 首页同一个位置口径）。

    二维码用无边框两列表格排：右列固定 ``HEADER_QR_BLOCK_CM``，左列吃掉剩下的版心宽。
    没有二维码图时调用方走旧版的两段段落，本函数不会被调用。
    """

    table = doc.add_table(rows=1, cols=2)
    table.autofit = False
    _set_table_borders(table, None)
    left_cm = PAGE_WIDTH_CM - HEADER_QR_BLOCK_CM
    left, right = table.rows[0].cells
    for cell, width in ((left, left_cm), (right, HEADER_QR_BLOCK_CM)):
        cell.width = Cm(width)
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        _set_cell_margins(cell, 0, 0, 0, 0)

    title_paragraph = left.paragraphs[0]
    title_paragraph.paragraph_format.space_after = Pt(2)
    _set_run_font(title_paragraph.add_run(title), _title_size(title, narrow=True), color=INK, bold=True)
    subtitle_paragraph = left.add_paragraph()
    subtitle_paragraph.paragraph_format.space_after = Pt(8)
    _set_run_font(subtitle_paragraph.add_run(subtitle), BODY_SIZE, color=MUTED)

    qr_paragraph = right.paragraphs[0]
    qr_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    qr_paragraph.paragraph_format.space_after = Pt(1)
    builder._add_image(
        qr_paragraph, qr_path,
        max_width=HEADER_QR_WIDTH_IN, max_height=HEADER_QR_WIDTH_IN,
    )
    if caption:
        caption_paragraph = right.add_paragraph()
        caption_paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        caption_paragraph.paragraph_format.space_after = Pt(0)
        _set_run_font(caption_paragraph.add_run(caption), 8, color=MUTED)


def build_worksheet_document(
    *,
    kicker: str,
    title: str,
    subtitle: str,
    meta: list[tuple[str, str]],
    items: list[dict],
    include_answers: bool,
    footer_label: str,
    html_root: Path | None = None,
    diagnostics: dict | None = None,
    answer_layout: str = ANSWER_LAYOUT_INLINE,
    header_qr: Path | None = None,
    header_qr_caption: str = "",
) -> tuple[bytes, dict]:
    """Render a 每日作业-style worksheet.

    ``answer_layout`` 只影响教师版（``include_answers=True``）：
    ``inline`` 答案跟在每道题后面（默认），``end`` 统一排在卷末「参考答案与解析」，
    卷面前半部分按学生版留过程作答线，方便单独打印给学生重做。

    ``header_qr`` 给标题右侧塞一个小二维码（作业卷子首页那张「上传作业」码的口径），
    ``header_qr_caption`` 是码下面的一行小字；不给图时版式与旧版完全一致。

    Each item is a dict with these keys (all optional unless noted):

    ``number`` (required) 题号，原样印在卷面上；
    ``type_label``        选择题 / 填空题 / 解答题，连续同型的题自动成一节；
    ``stem_markdown`` / ``stem_html`` 题干（Markdown 优先，HTML 用于图片式公式存档）；
    ``choices``           选项 Markdown 列表；``choices_html`` 为 HTML 兜底；
    ``images``            已解析成本地路径的配图（锚在 Markdown 里的跟文字走，其余居中排）；
    ``answer_label`` / ``answer_markdown`` / ``answer_html`` 答案；
    ``explain_label`` / ``explain_markdown`` / ``explain_html`` 解析；
    ``student_answer``    学生卷面答案（教师版显示）；
    ``provenance``        出处短名（如「宝山」），长题包名不要传；
    ``work_lines``        学生版每题预留的过程行数。
    """

    formula_sources: list[str] = []
    for item in items:
        formula_sources.append(str(item.get("stem_markdown") or ""))
        formula_sources.extend(str(choice) for choice in item.get("choices") or [])
        formula_sources.append(str(item.get("answer_markdown") or ""))
        formula_sources.append(str(item.get("explain_markdown") or ""))
    formulas = _collect_formulas(formula_sources)
    converter = PandocOmmlConverter()
    omml_map = converter.convert_many(formulas)
    export_diagnostics = WordExportDiagnostics()
    if formulas and not converter.pandoc_path:
        export_diagnostics.warnings.append("未检测到 Pandoc，公式将尝试转为清晰图片。")
    elif len(omml_map) < len(formulas):
        export_diagnostics.warnings.append("少数公式无法转为 Word 原生公式，已尝试清晰图片兜底。")

    builder = WordExamBuilder(omml_map, export_diagnostics)
    doc = builder.doc

    section = doc.sections[0]
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.top_margin = Cm(1.9)
    section.bottom_margin = Cm(1.8)
    section.left_margin = Cm(2.1)
    section.right_margin = Cm(2.1)

    normal = doc.styles["Normal"]
    normal.font.name = LATIN_FONT
    normal.font.size = Pt(BODY_SIZE)
    normal.paragraph_format.line_spacing = 1.35
    normal.paragraph_format.space_after = Pt(0)
    normal_rpr = normal._element.get_or_add_rPr()
    normal_fonts = normal_rpr.find(qn("w:rFonts"))
    if normal_fonts is None:
        normal_fonts = OxmlElement("w:rFonts")
        normal_rpr.append(normal_fonts)
    normal_fonts.set(qn("w:eastAsia"), BODY_FONT)
    normal_fonts.set(qn("w:ascii"), LATIN_FONT)
    normal_fonts.set(qn("w:hAnsi"), LATIN_FONT)

    kicker_paragraph = doc.add_paragraph()
    _set_run_font(kicker_paragraph.add_run(kicker), 8.5, color=MUTED, bold=True)
    kicker_paragraph.paragraph_format.space_after = Pt(2)

    qr_path = Path(header_qr) if header_qr is not None else None
    if qr_path is not None and not qr_path.is_file():
        qr_path = None
    if qr_path is not None:
        _add_header_qr_row(builder, doc, title=title, subtitle=subtitle,
                           qr_path=qr_path, caption=header_qr_caption)
    else:
        title_paragraph = doc.add_paragraph()
        _set_run_font(title_paragraph.add_run(title), _title_size(title), color=INK, bold=True)
        title_paragraph.paragraph_format.space_after = Pt(2)

        subtitle_paragraph = doc.add_paragraph()
        _set_run_font(subtitle_paragraph.add_run(subtitle), BODY_SIZE, color=MUTED)
        subtitle_paragraph.paragraph_format.space_after = Pt(8)

    meta_paragraph = doc.add_paragraph()
    for index, (label, value) in enumerate(meta):
        if index:
            _set_run_font(meta_paragraph.add_run("　　"), 9, color=MUTED)
        _set_run_font(meta_paragraph.add_run(label), 9, color=MUTED)
        _set_run_font(meta_paragraph.add_run(value), 9, color=INK, bold=True)
    meta_paragraph.paragraph_format.space_after = Pt(10)
    _paragraph_border(meta_paragraph, "bottom", RULE, 14, space=1)

    sections = _sections_from_items(items)
    answers_at_end = bool(include_answers) and normalize_answer_layout(answer_layout) == ANSWER_LAYOUT_END
    for index, run in enumerate(sections, start=1):
        _add_section_head(doc, f"{_section_numeral(index)}、{run['label']}")
        for item in run["items"]:
            _add_question(
                builder, doc, item,
                # 卷末版式下题目本体按学生版排（不印答案、留过程线），答案稍后集中输出。
                include_answers=bool(include_answers) and not answers_at_end,
                html_root=html_root,
            )
    if answers_at_end:
        _add_end_answer_section(
            builder, doc, items, html_root=html_root,
            numeral=_section_numeral(len(sections) + 1),
        )

    footer = section.footer.paragraphs[0]
    for child in list(footer._p):
        footer._p.remove(child)
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _set_run_font(footer.add_run(f"{footer_label} · 第 "), 8, color=MUTED)
    builder._append_field(footer, "PAGE")
    _set_run_font(footer.add_run(" 页 / 共 "), 8, color=MUTED)
    builder._append_field(footer, "NUMPAGES")
    _set_run_font(footer.add_run(" 页"), 8, color=MUTED)

    buffer = io.BytesIO()
    doc.save(buffer)
    result = export_diagnostics.to_dict()
    if diagnostics is not None:
        diagnostics.update(result)
    return buffer.getvalue(), result


def estimate_work_lines(answer_text: str, *, minimum: int = 2, maximum: int = 6) -> int:
    """Reserve writing space from the reference-answer length (每日作业同款口径)."""

    cleaned = re.sub(r"\$|\\[a-zA-Z]+|!\[[^\]]*\]\([^)]*\)|\*\*|__|`|#+|\{|\}", "", str(answer_text or ""))
    units = 0.0
    for char in cleaned:
        if char.isspace():
            continue
        units += 1.0 if _east_asian_width(char) in {"W", "F"} else 0.55
    if units <= 0:
        return minimum
    lines = max(1, math.ceil(units / 34.0))
    return max(minimum, min(maximum, lines))