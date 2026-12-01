"""Polished worksheet rendering for the daily homework pack (DOCX + PDF)."""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from docx import Document
from docx.enum.table import WD_ALIGN_VERTICAL
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from sqlalchemy.orm import Session

from mathbank.homework_pack import _pack_questions, _config
from mathbank.word_export_helper import (
    PandocOmmlConverter,
    WordExamBuilder,
    WordExportDiagnostics,
    _extract_formulas,
    _prepare_question,
)

ACCENT = RGBColor(0x6D, 0x28, 0xD9)
INK = RGBColor(0x11, 0x18, 0x27)
MUTED = RGBColor(0x6B, 0x72, 0x80)
BODY_FONT = "微软雅黑"
LATIN_FONT = "Cambria"


def _topic_label(db: Session, draft) -> str:
    names: list[str] = []
    for node_id in _config(draft).get("k12_node_ids") or []:
        from mathbank.database import K12Node

        node = db.query(K12Node).filter_by(id=node_id).first()
        if node is not None:
            names.append(node.name)
    joined = " ".join(names)
    factor = any(word in joined for word in ("因式分解", "十字", "提公因式", "平方差", "完全平方"))
    fraction = "分式" in joined
    if factor and fraction:
        return "因式分解与分式"
    if factor:
        return "因式分解"
    if fraction:
        return "分式"
    return "每日作业"


def _normalize_inline_choices(content: str) -> str:
    """Turn one-line ``A． … B． … C． … D． …`` options into a choices block.

    The generic Word exporter only splits options that start on their own line,
    so several bank questions would otherwise leak their options into the stem
    and be classified as fill-in questions.
    """

    text = str(content or "")
    if "\\begin{choices}" in text:
        return text
    marks = list(re.finditer(r"(?<![A-Za-z])([A-D])\s*[．.、]\s*", text))
    best = None
    for index, mark in enumerate(marks):
        if mark.group(1) != "A":
            continue
        sequence = [mark]
        expected = "BCD"
        for candidate in marks[index + 1 :]:
            if candidate.group(1) == expected[0]:
                sequence.append(candidate)
                expected = expected[1:]
                if not expected:
                    break
        if len(sequence) == 4:
            best = sequence
    if best is None:
        return text
    starts = [mark.start() for mark in best]
    ends = starts[1:] + [len(text)]
    parts = [text[best[index].end() : ends[index]].strip() for index in range(4)]
    if not all(parts):
        return text
    stem = text[: starts[0]].strip()
    return stem + "\n\\begin{choices}\n" + "\n".join(f"\\item {part}" for part in parts) + "\n\\end{choices}"


def _prepare_content(question) -> str:
    content = _normalize_inline_choices(question.content)
    if question.question_type == "fill_in_blank" and "\\fillin" not in content:
        match = re.search(r"([．.。])\s*$", content)
        if match:
            content = content[: match.start()] + " \\fillin" + match.group(1)
        else:
            content = content + " \\fillin"
    return content


_CJK_RE = re.compile(r"[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]")
_ANSWER_NOISE_RE = re.compile(
    r"\$|\\[a-zA-Z]+|!\[[^\]]*\]\([^)]*\)|\*\*|__|`|#+|\{|\}"
)


def _answer_units(text: str) -> float:
    """Approximate printable width: CJK counts 1, Latin/digits count 0.55."""

    cleaned = _ANSWER_NOISE_RE.sub("", str(text or ""))
    units = 0.0
    for char in cleaned:
        if char.isspace():
            continue
        units += 1.0 if _CJK_RE.match(char) else 0.55
    return units


def _answer_work_lines(question) -> int:
    """Reserve writing space from the full answer/explanation length.

    The daily pack is printed before the student writes steps, so the blank area
    has to be proportional to the reference answer.  Two lines are the hard
    floor (the teacher's explicit requirement); long solutions stop at six so
    the worksheet does not explode into empty pages.
    """

    raw = str(getattr(question, "answer_markdown", "") or "").strip()
    if not raw:
        return 2
    lines = 0
    for part in raw.splitlines():
        if part.strip():
            lines += max(1, math.ceil(_answer_units(part) / 34.0))
    if lines <= 0:
        return 2
    return max(2, min(6, lines))


_CN_SECTION_NUMBERS = "一二三四五六七八九十"


def _section_runs(questions: list[dict]) -> list[dict]:
    """Group consecutive choice/fill questions without changing their numbers."""

    runs: list[dict] = []
    for item in questions:
        label = "选择题" if item.get("choices") else "填空题"
        if not runs or runs[-1]["label"] != label:
            runs.append({"label": label, "items": []})
        runs[-1]["items"].append(item)
    return runs


def _section_title(index: int, label: str) -> str:
    numeral = (
        _CN_SECTION_NUMBERS[index - 1]
        if 1 <= index <= len(_CN_SECTION_NUMBERS)
        else str(index)
    )
    return f"{numeral}、{label}"


def _prepared(db: Session, draft) -> list[dict]:
    result = []
    for item in _pack_questions(db, draft):
        question = item["question"]
        prepared = _prepare_question(
            {"question": {
                "id": int(question.id),
                "content": _prepare_content(question),
                "answer_markdown": "",
                "question_type": question.question_type,
                "difficulty": question.difficulty,
                "source": question.source or "",
                "image_paths": [],
            }},
            None,
        )
        result.append({
            "number": item["number"],
            "type": item["type"],
            "stem": prepared.stem,
            "choices": prepared.choices,
            "work_lines": _answer_work_lines(question),
        })
    return result


def _set_run_font(run, size: float, *, color: RGBColor | None = None, bold: bool = False) -> None:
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


def _display_len(choice: str) -> int:
    text = re.sub(r"\\[a-zA-Z]+", "", str(choice or ""))
    text = re.sub(r"[{}$\\]", "", text)
    return len(text.strip())


def _shade(cell, color: str) -> None:
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), color)
    cell._tc.get_or_add_tcPr().append(shading)


def _bottom_rule(paragraph, color: str = "6D28D9", size: int = 12) -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    borders = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), str(size))
    bottom.set(qn("w:space"), "8")
    bottom.set(qn("w:color"), color)
    borders.append(bottom)
    p_pr.append(borders)


def build_docx(db: Session, draft) -> tuple[bytes, dict]:
    """Build the student worksheet with a clean, modern layout."""

    questions = _prepared(db, draft)
    formulas = _extract_formulas([item["stem"] for item in questions] + [c for item in questions for c in item["choices"]])
    converter = PandocOmmlConverter()
    omml_map = converter.convert_many(formulas)
    diagnostics = WordExportDiagnostics()
    builder = WordExamBuilder(omml_map, diagnostics)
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
    normal.font.size = Pt(10.5)
    normal.paragraph_format.line_spacing = 1.35
    normal.paragraph_format.space_after = Pt(0)

    # Header
    kicker = doc.add_paragraph()
    _set_run_font(kicker.add_run("DAILY PRACTICE"), 8.5, color=MUTED, bold=True)
    kicker.paragraph_format.space_after = Pt(2)

    title = doc.add_paragraph()
    _set_run_font(title.add_run("每日作业"), 26, color=INK, bold=True)
    title.paragraph_format.space_after = Pt(2)

    subtitle = doc.add_paragraph()
    _set_run_font(subtitle.add_run(f"{_topic_label(db, draft)} · 共 {len(questions)} 题"), 10.5, color=MUTED)
    subtitle.paragraph_format.space_after = Pt(8)

    meta = doc.add_paragraph()
    _set_run_font(meta.add_run("姓名：________________"), 9, color=MUTED)
    _set_run_font(meta.add_run("　　日期：________________"), 9, color=MUTED)
    meta.paragraph_format.space_after = Pt(10)
    _bottom_rule(meta, size=14)

    def section_head(text: str) -> None:
        table = doc.add_table(rows=1, cols=1)
        table.autofit = False
        cell = table.rows[0].cells[0]
        cell.width = Cm(16.8)
        _shade(cell, "6D28D9")
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        paragraph = cell.paragraphs[0]
        paragraph.paragraph_format.space_before = Pt(4)
        paragraph.paragraph_format.space_after = Pt(4)
        _set_run_font(paragraph.add_run(text), 11, color=RGBColor(0xFF, 0xFF, 0xFF), bold=True)
        spacer = doc.add_paragraph()
        spacer.paragraph_format.space_after = Pt(4)

    def add_work_space(item: dict) -> None:
        """Print ruled lines under each question for the student's steps.

        ``work_lines`` is estimated from the reference answer length and is at
        least two lines.  The first line carries a muted 过程 label so the blank
        area is obviously for working, not for the next question.
        """

        lines = max(2, int(item.get("work_lines") or 2))
        for index in range(lines):
            paragraph = doc.add_paragraph()
            paragraph.paragraph_format.left_indent = Cm(0.98)
            paragraph.paragraph_format.space_before = Pt(2 if index == 0 else 0)
            paragraph.paragraph_format.space_after = Pt(0)
            paragraph.paragraph_format.line_spacing = Pt(20)
            paragraph.paragraph_format.keep_with_next = index < lines - 1
            # Consecutive paragraphs with the same bottom border are merged by
            # Word/LibreOffice into one group border, so use a tab leader for
            # every writing line instead of pBdr.
            paragraph.paragraph_format.tab_stops.add_tab_stop(
                Cm(16.8), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.LINES
            )
            if index == 0:
                _set_run_font(paragraph.add_run("过程："), 8.5, color=MUTED)
            _set_run_font(
                paragraph.add_run("\t"),
                8.5,
                color=RGBColor(0xCB, 0xC2, 0xE8),
            )

    def add_question(item: dict) -> None:
        paragraph = doc.add_paragraph()
        paragraph.paragraph_format.left_indent = Cm(0.98)
        paragraph.paragraph_format.first_line_indent = Cm(-0.98)
        paragraph.paragraph_format.tab_stops.add_tab_stop(Cm(0.98))
        paragraph.paragraph_format.space_before = Pt(3)
        paragraph.paragraph_format.space_after = Pt(6)
        paragraph.paragraph_format.keep_together = True
        paragraph.paragraph_format.keep_with_next = True
        _set_run_font(paragraph.add_run(f"{item['number']}."), 10.5, color=ACCENT, bold=True)
        paragraph.add_run("\t")
        builder.add_mixed(paragraph, item["stem"], 10.5)
        if not item["choices"]:
            add_work_space(item)
            return
        long_options = any(_display_len(choice) > 16 for choice in item["choices"])
        rows = len(item["choices"]) if long_options else (len(item["choices"]) + 1) // 2
        cols = 1 if long_options else 2
        table = doc.add_table(rows=rows, cols=cols)
        table.autofit = False
        for index, choice in enumerate(item["choices"]):
            row_index = index if long_options else index // 2
            col_index = 0 if long_options else index % 2
            cell = table.rows[row_index].cells[col_index]
            cell.width = Cm(16.4 if long_options else 8.2)
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            cell_paragraph = cell.paragraphs[0]
            cell_paragraph.paragraph_format.space_before = Pt(0)
            cell_paragraph.paragraph_format.space_after = Pt(0)
            cell_paragraph.paragraph_format.line_spacing = 1.05
            _set_run_font(cell_paragraph.add_run(f"{'ABCD'[index]}. "), 10.5, color=ACCENT, bold=True)
            builder.add_mixed(cell_paragraph, choice, 10.5)
        for row_index, row in enumerate(table.rows):
            row.height = Cm(0.5)
            from docx.enum.table import WD_ROW_HEIGHT_RULE

            row.height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
            tr_pr = row._tr.get_or_add_trPr()
            cant_split = OxmlElement("w:cantSplit")
            tr_pr.append(cant_split)
            for cell in row.cells:
                for cell_paragraph in cell.paragraphs:
                    cell_paragraph.paragraph_format.keep_with_next = True
        add_work_space(item)

    for index, run in enumerate(_section_runs(questions), start=1):
        section_head(_section_title(index, run["label"]))
        for item in run["items"]:
            add_question(item)

    footer = section.footer.paragraphs[0]
    for child in list(footer._p):
        footer._p.remove(child)
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _set_run_font(footer.add_run("每日作业 · 第 "), 8, color=MUTED)
    builder._append_field(footer, "PAGE")
    _set_run_font(footer.add_run(" 页 / 共 "), 8, color=MUTED)
    builder._append_field(footer, "NUMPAGES")
    _set_run_font(footer.add_run(" 页"), 8, color=MUTED)

    import io

    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue(), diagnostics.to_dict()


def _latex_escape(text: str) -> str:
    # Only escape characters that are unsafe outside math; content formulas stay intact.
    return text


def _latex_content(value: str, *, ensure_blank: bool = False) -> str:
    text = str(value or "")
    text = re.sub(r"\\fillin\s*\{?\s*\}?", r"\\underline{\\hspace{2.2cm}}", text)
    text = text.replace("\\begin{choices}", "").replace("\\end{choices}", "")
    text = re.sub(r"\\item\b", " ", text)
    text = text.strip()
    if ensure_blank and "\\underline" not in text:
        match = re.search(r"([．.。])\s*$", text)
        blank = r"\underline{\hspace{2.2cm}}"
        if match:
            text = text[: match.start()] + blank + match.group(1)
        else:
            text = text + " " + blank
    return text


def _latex_document(db: Session, draft, questions: list[dict]) -> str:
    topic = _topic_label(db, draft)
    body: list[str] = []

    def render_item(item: dict, with_choices: bool) -> str:
        stem = _latex_content(item["stem"], ensure_blank=not with_choices)
        lines = [
            r"\noindent\begin{minipage}{\linewidth}",
            r"\setlength{\parindent}{0pt}",
            rf"\hangindent=2.2em\hangafter=1 \makebox[2.2em][l]{{\qnum{{{item['number']}}}}}{stem}\par",
        ]
        if with_choices and item["choices"]:
            columns = [item["choices"][0:2], item["choices"][2:4]]
            letters = ("A", "B", "C", "D")
            lines.append(r"\vspace{4pt}")
            lines.append(r"\noindent\hspace*{2.2em}%")
            for column_index, column in enumerate(columns):
                if not column:
                    continue
                if column_index:
                    lines.append(r"\hfill")
                lines.append(r"\begin{minipage}[t]{0.45\linewidth}")
                lines.append(
                    r"\begin{enumerate}[label=\textbf{\color{accent}\Alph*.}, "
                    rf"start={1 if column_index == 0 else 3}, "
                    r"leftmargin=1.7em, itemsep=4pt, topsep=1pt, parsep=0pt, before=\small]"
                )
                start = column_index * 2
                for offset, choice in enumerate(column):
                    lines.append(rf"\item {_latex_content(choice)}")
                lines.append(r"\end{enumerate}")
                lines.append(r"\end{minipage}")
            lines.append(r"\par")
        else:
            lines.append(r"\vspace{6pt}")
        lines.append(r"\vspace{2pt}")
        lines.append(r"\noindent\hspace*{2.2em}{\small\color{muted}过程：}\par")
        for _ in range(max(2, int(item.get("work_lines") or 2))):
            lines.append(r"\workline")
        lines.append(r"\end{minipage}\par\vspace{10pt}")
        return "\n".join(lines)

    for index, run in enumerate(_section_runs(questions), start=1):
        body.append(rf"\sectionhead{{{_section_title(index, run['label'])}}}")
        body.extend(
            render_item(item, run["label"] == "选择题")
            for item in run["items"]
        )

    content = "\n".join(body)
    return rf"""\documentclass[11pt,a4paper]{{ctexart}}
\usepackage[margin=2.0cm,top=1.8cm,bottom=1.8cm]{{geometry}}
\usepackage{{amsmath,amssymb}}
\usepackage{{array}}
\usepackage{{xcolor}}
\usepackage{{enumitem}}
\usepackage{{multicol}}
\usepackage{{fancyhdr}}
\usepackage{{lastpage}}
\usepackage{{needspace}}
\IfFontExistsTF{{Noto Sans CJK SC}}{{\setCJKmainfont{{Noto Sans CJK SC}}}}{{\setCJKmainfont{{Microsoft YaHei}}}}
\definecolor{{accent}}{{HTML}}{{6D28D9}}
\definecolor{{ink}}{{HTML}}{{111827}}
\definecolor{{muted}}{{HTML}}{{6B7280}}
\pagestyle{{fancy}}\fancyhf{{}}
\renewcommand{{\headrulewidth}}{{0pt}}
\fancyfoot[C]{{\small\color{{muted}}每日作业 · 第 \thepage\ 页 / 共 \pageref{{LastPage}} 页}}
\setlength{{\parindent}}{{0pt}}
\newcommand{{\qnum}}[1]{{\bfseries\color{{accent}}#1.}}
\newcommand{{\workline}}{{\noindent\hspace*{{2.2em}}{{\color{{muted}}\rule{{\dimexpr\linewidth-2.2em\relax}}{{0.3pt}}}}\par\vspace{{10pt}}}}
\newcommand{{\sectionhead}}[1]{{\par\vspace{{10pt}}\needspace{{2\baselineskip}}\noindent{{\color{{accent}}\rule[-3pt]{{4pt}}{{15pt}}}}\hspace{{7pt}}{{\large\bfseries\color{{ink}}#1}}\par\vspace{{4pt}}{{\color{{accent}}\hrule height 0.8pt}}\vspace{{8pt}}}}
\begin{{document}}
{{\small\color{{muted}}\bfseries DAILY PRACTICE}}\par\vspace{{2pt}}
{{\fontsize{{26}}{{30}}\selectfont\bfseries\color{{ink}}每日作业}}\par\vspace{{2pt}}
{{\color{{muted}}{topic} · 共 {len(questions)} 题}}\par\vspace{{8pt}}
姓名：\underline{{\hspace{{3.2cm}}}}\hfill 日期：\underline{{\hspace{{2.4cm}}}}\par
{{\color{{accent}}\hrule height 1.2pt}}
{content}
\end{{document}}
"""


def _run(cmd: list[str], *, cwd: str | None = None, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=120,
    )


def build_pdf(db: Session, draft) -> bytes:
    """Compile the worksheet with XeLaTeX; fall back to LibreOffice on failure."""

    questions = _prepared(db, draft)
    source = _latex_document(db, draft, questions)
    with tempfile.TemporaryDirectory(prefix="mathbank_homework_pdf_") as temp_dir:
        temp = Path(temp_dir)
        tex_path = temp / "homework.tex"
        tex_path.write_text(source, encoding="utf-8")
        xelatex = shutil.which("xelatex")
        if xelatex:
            for _ in range(2):
                completed = _run(
                    [xelatex, "-interaction=nonstopmode", "-halt-on-error", "-no-shell-escape", tex_path.name],
                    cwd=str(temp),
                )
                if completed.returncode != 0:
                    break
            pdf_path = temp / "homework.pdf"
            if pdf_path.is_file() and pdf_path.stat().st_size > 1000:
                return pdf_path.read_bytes()
        # Fallback: render the polished DOCX and let LibreOffice convert it.
        docx_bytes, _ = build_docx(db, draft)
        docx_path = temp / "homework.docx"
        docx_path.write_bytes(docx_bytes)
        soffice = shutil.which("soffice") or shutil.which("libreoffice")
        if not soffice:
            raise RuntimeError("PDF 生成失败：服务器没有 XeLaTeX 或 LibreOffice")
        env = dict(os.environ)
        env["HOME"] = str(temp)
        completed = _run(
            [
                soffice,
                "--headless",
                "--norestore",
                f"-env:UserInstallation=file://{temp / 'lo_profile'}",
                "--convert-to",
                "pdf",
                "--outdir",
                str(temp),
                str(docx_path),
            ],
            env=env,
        )
        pdf_path = temp / "homework.pdf"
        if completed.returncode != 0 or not pdf_path.is_file():
            output = completed.stdout.decode("utf-8", "replace")[-800:]
            raise RuntimeError(f"PDF 生成失败：{output}")
        return pdf_path.read_bytes()
