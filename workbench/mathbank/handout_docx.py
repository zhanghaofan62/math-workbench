# -*- coding: utf-8 -*-
"""外部机构的 Word 讲义 → 结构化「节 + 题」。

老师手上常能拿到别的机构做好的 Word 讲义，直接复用它最快。这个模块只做
一件事：把 .docx 按阅读顺序还原成带公式、带配图的 markdown 行，再按题号
（例1 / 变式2 / 练习3 / 1. …）切题，并把紧随其后的「【答案】【解析】」并进
同一道题。**不调用任何模型**：切错的地方老师可以在导入预览里直接改。

约定（2026-11-06）：
- 题干与「答案 / 解析 / 分析 / 详解 / 点睛」段落用标记词分开；
- 页眉页脚、空段、纯页码行丢弃；
- 图片按阅读顺序落盘并写进题干 ``![](/static/uploads/xxx.png)``；
- OMML 公式转成 LaTeX（``m:oMath`` → ``$...$``，独立成段时 ``$$...$$``）。
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import zipfile
from dataclasses import dataclass, field
from typing import Iterable

# ---------------------------------------------------------------------------
# 题号锚点
# ---------------------------------------------------------------------------
# 「例1」「例题 1」「例 1-2」这类例题标题，是最可靠的切题锚点
EXAMPLE_RE = re.compile(
    r"^\s*(?:【\s*(?:例题?|典例|典型例题)\s*[^】]*】\s*[：:]?|(?:例题?|典例)\s*[0-9一二三四五六七八九十]{1,3}"
    r"(?:\s*[-－—.]\s*[0-9]{1,2})?\s*[．.、，,:：]?)\s*(.*)$"
)
# 「变式1」「变式训练 1」「练习1」「巩固1」「拓展1」「训练1」「跟踪训练1」
VARIANT_RE = re.compile(
    r"^\s*((?:变式训练|变式|巩固练习|课后练习|跟踪训练|练习|巩固|拓展|训练)"
    r"\s*[0-9一二三四五六七八九十]{1,3}(?:\s*[-－—.]\s*[0-9]{1,2})?\s*[．.、，,:：]?)\s*(.*)$"
)
# 「1．」「1、」「(1)」开头的普通编号题：只在没有例题锚点时启用
NUMBERED_RE = re.compile(
    r"^\s*(?:[(（]\s*(\d{1,3})\s*[)）]|(\d{1,3})\s*[．、)）])\s*(\S.*)$"
)
# 「一、」「二、」「(一)」这类大标题：同时切开各节
HEADING_ORDINAL_RE = re.compile(r"^\s*(?:[一二三四五六七八九十]{1,3}\s*[、．.]|[(（][一二三四五六七八九十]{1,3}[)）])")
# 题目里的「小问」不能当新题：「(1)若…（2）求…」跟在题干中间
QUESTION_MARKERS = ("【答案】", "【解析】", "【分析】", "【详解】", "【点睛】", "【解答】",
                    "【点评】", "【思路】", "【变式训练】", "【拓展】", "【巩固练习】")
ANSWER_LABEL = "答案"
ANALYSIS_LABELS = ("解析", "分析", "详解", "解答", "点睛", "点评", "思路")

# 章节正文里出现这些词，说明这一行是讲稿而不是题目
TEACHING_HINTS = ("【知识点】", "【方法】", "【点拨】", "【易错】", "【归纳】", "【总结】", "【思考】")

UPLOAD_PREFIX = "/static/uploads/"
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".emf", ".wmf"}


@dataclass
class DocxQuestion:
    label: str = ""
    stem: str = ""
    answer: str = ""
    analysis: str = ""
    images: list = field(default_factory=list)
    difficulty_hint: str = ""

    def to_dict(self) -> dict:
        return {
            "label": self.label, "stem": self.stem, "answer": self.answer,
            "analysis": self.analysis, "images": list(self.images),
            "difficulty_hint": self.difficulty_hint,
        }


@dataclass
class DocxSection:
    title: str = ""
    preamble: str = ""
    questions: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "title": self.title,
            "preamble": self.preamble,
            "question_count": len(self.questions),
            "questions": [question.to_dict() for question in self.questions],
        }


@dataclass
class ParsedDocx:
    title: str = ""
    paragraphs: int = 0
    images: int = 0
    sections: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "title": self.title,
            "paragraphs": self.paragraphs,
            "images": self.images,
            "sections": [section.to_dict() for section in self.sections],
            "warnings": list(self.warnings),
        }


# ---------------------------------------------------------------------------
# OMML（Word 公式）→ LaTeX
# ---------------------------------------------------------------------------
M_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

_SYMBOLS = {
    "×": r"\times", "÷": r"\div", "±": r"\pm", "∓": r"\mp", "·": r"\cdot",
    "≤": r"\le", "≥": r"\ge", "≠": r"\neq", "≈": r"\approx", "≡": r"\equiv",
    "∞": r"\infty", "∈": r"\in", "∉": r"\notin", "⊂": r"\subset", "⊆": r"\subseteq",
    "∪": r"\cup", "∩": r"\cap", "∠": r"\angle", "△": r"\triangle", "⊥": r"\perp",
    "∥": r"\parallel", "°": r"^{\circ}", "℃": r"^{\circ}C", "→": r"\to",
    "⇒": r"\Rightarrow", "⇔": r"\Leftrightarrow", "∵": r"\because", "∴": r"\therefore",
    "√": r"\sqrt{}", "∑": r"\sum", "∫": r"\int", "∅": r"\varnothing",
    "α": r"\alpha", "β": r"\beta", "γ": r"\gamma", "δ": r"\delta", "θ": r"\theta",
    "λ": r"\lambda", "μ": r"\mu", "π": r"\pi", "ρ": r"\rho", "σ": r"\sigma",
    "φ": r"\varphi", "ω": r"\omega", "Δ": r"\Delta", "Ω": r"\Omega",
    "宋体": "", "–": "-", "—": "-", "−": "-", "，": ",", "；": ";",
}
_GREEK = {name: value for name, value in _SYMBOLS.items() if value.startswith("\\") and len(name) == 1}
_TEXT_ESCAPES = {"\\": r"\backslash", "{": r"\{", "}": r"\}", "$": r"\$", "%": r"\%",
                 "&": r"\&", "#": r"\#", "_": r"\_"}


def _m_text(node) -> str:
    """收集一个公式片段里的全部 ``m:t`` 文本（按文档顺序）。"""
    parts = []
    for item in node.iter():
        if item.tag == M_NS + "t":
            parts.append(item.text or "")
    return "".join(parts)


def _omml_children(node) -> str:
    out = []
    for child in node:
        out.append(_omml_node(child))
    return "".join(out)


def _wrap(text: str) -> str:
    text = text.strip()
    return text if len(text) <= 1 else "{" + text + "}"


def _omml_node(node) -> str:
    tag = node.tag
    if not isinstance(tag, str) or not tag.startswith(M_NS):
        # 公式里偶尔混着普通 run（w:r）
        if tag == W_NS + "r":
            return _omml_children(node)
        return _omml_children(node) if len(node) else ""
    name = tag[len(M_NS):]
    if name == "t":
        return _escape_math(node.text or "")
    if name in ("rPr", "ctrlPr", "sSupPr", "sSubPr", "sSubSupPr", "fPr", "radPr",
                "dPr", "naryPr", "funcPr", "limLowPr", "limUppPr", "accPr",
                "eqArrPr", "mPr", "argPr", "boxPr", "borderBoxPr", "barPr", "groupChrPr"):
        return ""
    if name == "r":
        return _omml_children(node)
    if name in ("sSup", "sSub", "sSubSup"):
        base = sup = sub = ""
        for child in node:
            key = child.tag[len(M_NS):]
            if key == "e":
                base = _omml_children(child)
            elif key == "sup":
                sup = _omml_children(child)
            elif key == "sub":
                sub = _omml_children(child)
        if name == "sSup":
            return f"{base}^{_wrap(sup)}" if sup else base
        if name == "sSub":
            return f"{base}_{_wrap(sub)}" if sub else base
        out = base
        if sub:
            out += f"_{_wrap(sub)}"
        if sup:
            out += f"^{_wrap(sup)}"
        return out
    if name == "f":
        num = den = typ = ""
        for child in node:
            key = child.tag[len(M_NS):]
            if key == "num":
                num = _omml_children(child)
            elif key == "den":
                den = _omml_children(child)
            elif key == "fPr":
                for prop in child:
                    if prop.tag == M_NS + "type":
                        typ = prop.get(M_NS + "val") or ""
        if typ == "noBar":
            return f"\\binom{_wrap(num)}{_wrap(den)}"
        return f"\\frac{_wrap(num)}{_wrap(den)}"
    if name == "rad":
        deg = body = ""
        for child in node:
            key = child.tag[len(M_NS):]
            if key == "deg":
                deg = _omml_children(child)
            elif key == "e":
                body = _omml_children(child)
        if deg and deg.strip():
            return f"\\sqrt[{deg.strip()}]{{{body}}}"
        return f"\\sqrt{{{body}}}"
    if name == "d":
        left, right, parts = "(", ")", []
        for child in node:
            key = child.tag[len(M_NS):]
            if key == "dPr":
                for prop in child:
                    if prop.tag == M_NS + "begChr":
                        left = prop.get(M_NS + "val") or ""
                    elif prop.tag == M_NS + "endChr":
                        right = prop.get(M_NS + "val") or ""
            elif key == "e":
                parts.append(_omml_children(child))
        body = ",".join(parts)
        latex_left = {"{": r"\{", "|": "|", "‖": r"\|", "〈": r"\langle", "⟨": r"\langle"}.get(left, left)
        latex_right = {"}": r"\}", "|": "|", "‖": r"\|", "〉": r"\rangle", "⟩": r"\rangle"}.get(right, right)
        if not latex_left and not latex_right:
            return body
        if latex_left in "([|" and latex_right in ")]|":
            return f"{latex_left}{body}{latex_right}"
        return f"\\left{latex_left or '.'}{body}\\right{latex_right or '.'}"
    if name in ("nary",):
        chr_ = ""
        sub = sup = body = ""
        for child in node:
            key = child.tag[len(M_NS):]
            if key == "naryPr":
                for prop in child:
                    if prop.tag == M_NS + "chr":
                        chr_ = prop.get(M_NS + "val") or ""
            elif key == "sub":
                sub = _omml_children(child)
            elif key == "sup":
                sup = _omml_children(child)
            elif key == "e":
                body = _omml_children(child)
        command = {"∑": r"\sum", "∏": r"\prod", "∫": r"\int", "∬": r"\iint",
                   "∭": r"\iiint", "∮": r"\oint", "⋃": r"\bigcup", "⋂": r"\bigcap"}.get(chr_, r"\sum")
        out = command
        if sub:
            out += f"_{_wrap(sub)}"
        if sup:
            out += f"^{_wrap(sup)}"
        return f"{out} {body}".strip()
    if name in ("func",):
        fname = body = ""
        for child in node:
            key = child.tag[len(M_NS):]
            if key == "fName":
                fname = _omml_children(child)
            elif key == "e":
                body = _omml_children(child)
        known = {"sin", "cos", "tan", "cot", "sec", "csc", "log", "ln", "lg", "exp", "arg",
                 "lim", "max", "min", "det", "gcd", "arcsin", "arccos", "arctan"}
        fname = fname.strip()
        if fname in known:
            return f"\\{fname} {body}".strip()
        if fname and fname[0] in "\\":
            return f"{fname} {body}".strip()
        return f"{fname}{_wrap(body)}"
    if name in ("limLow", "limUpp"):
        base = lim = ""
        for child in node:
            key = child.tag[len(M_NS):]
            if key == "e":
                base = _omml_children(child)
            elif key in ("lim", "sub"):
                lim = _omml_children(child)
        if name == "limLow":
            return f"{base}_{_wrap(lim)}"
        return f"{base}^{_wrap(lim)}"
    if name == "acc":
        chr_ = "^"
        body = ""
        for child in node:
            key = child.tag[len(M_NS):]
            if key == "accPr":
                for prop in child:
                    if prop.tag == M_NS + "chr":
                        chr_ = prop.get(M_NS + "val") or "^"
            elif key == "e":
                body = _omml_children(child)
        accent = {"^": r"\hat", "¯": r"\bar", "→": r"\vec", "~": r"\tilde", "˙": r"\dot",
                  "¨": r"\ddot", "'": r"\acute", "`": r"\grave"}.get(chr_, r"\hat")
        return f"{accent}{{{body}}}"
    if name in ("bar",):
        body = _omml_children(node)
        return f"\\overline{{{body}}}"
    if name in ("box",):
        return _omml_children(node)
    if name == "eqArr":
        rows = [_omml_children(child) for child in node if child.tag == M_NS + "e"]
        return r" \begin{aligned} " + r" \\ ".join(rows) + r" \end{aligned} " if rows else ""
    if name == "m":
        rows = []
        for row in node:
            if row.tag != M_NS + "mr":
                continue
            cells = [_omml_children(cell) for cell in row if cell.tag == M_NS + "e"]
            rows.append(r" & ".join(cells))
        return r" \begin{matrix} " + r" \\ ".join(rows) + r" \end{matrix} " if rows else ""
    # oMath / oMathPara / 未知容器
    return _omml_children(node)


def _escape_math(text: str) -> str:
    if not text:
        return ""
    out = []
    for char in text:
        if char in _SYMBOLS:
            out.append(_SYMBOLS[char])
        elif char in _TEXT_ESCAPES and char != "\\":
            out.append(_TEXT_ESCAPES[char])
        elif char == ".":
            out.append(char)
        else:
            out.append(char)
    return "".join(out)


def omml_to_latex(node) -> str:
    """把一个 ``m:oMath`` 元素转成去掉定界符的 LaTeX 片段。"""
    text = _omml_node(node)
    return re.sub(r"\s+", " ", text).strip()


def _clean_paragraph_markdown(text: str) -> str:
    text = text.replace("\u00a0", " ").replace("\u3000", " ")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


# ---------------------------------------------------------------------------
# docx 读取
# ---------------------------------------------------------------------------
_W_IMAGE_RE = re.compile(r"\{[^}]*\}blip$")
_W_TEXT = W_NS + "t"
_W_TAB = W_NS + "tab"
_W_BR = W_NS + "br"
_W_CR = W_NS + "cr"


def _numbering_formats(document) -> dict:
    """读取 numbering.xml：``(numId, ilvl) -> (is_bullet, start_value)``。"""
    try:
        numbering = document.part.numbering_part.element
    except (AttributeError, KeyError, NotImplementedError):
        return {}
    abstracts = {}
    for abstract in numbering.iter(W_NS + "abstractNum"):
        abstract_id = abstract.get(W_NS + "abstractNumId")
        level_starts = {}
        for level in abstract.iter(W_NS + "lvl"):
            ilvl = int(level.get(W_NS + "ilvl") or 0)
            fmt = level.find(W_NS + "numFmt")
            start = level.find(W_NS + "start")
            level_starts[ilvl] = (
                (fmt.get(W_NS + "val") if fmt is not None else "decimal"),
                int(start.get(W_NS + "val") or 1) if start is not None else 1,
            )
        abstracts[abstract_id] = level_starts
    result = {}
    for num in numbering.iter(W_NS + "num"):
        num_id = num.get(W_NS + "numId")
        abstract_ref = num.find(W_NS + "abstractNumId")
        if abstract_ref is None:
            continue
        for ilvl, (fmt, start) in abstracts.get(abstract_ref.get(W_NS + "val"), {}).items():
            result[(num_id, str(ilvl))] = (fmt in ("bullet", "none"), start)
    return result


def _paragraph_numbering(paragraph, numbering) -> tuple[bool, int]:
    try:
        properties = paragraph.pPr.numPr
    except AttributeError:
        return False, 1
    if properties is None:
        return False, 1
    num_id = properties.numId.val if properties.numId is not None else None
    ilvl = properties.ilvl.val if properties.ilvl is not None else 0
    return numbering.get((str(num_id), str(ilvl)), (False, 1))


class _ImageSink:
    """把 docx 内嵌图片落盘，按内容哈希命名（同一张图只存一份）。"""

    def __init__(self, uploads_dir: str, subdir: str = "handout_doc"):
        self.uploads_dir = uploads_dir
        self.subdir = subdir
        self.saved = 0
        self._cache: dict[str, str] = {}

    def save(self, part, ext_hint: str = "") -> str:
        try:
            blob = part.blob
        except Exception:  # noqa: BLE001 - 坏图不能挡住整份讲义
            return ""
        digest = hashlib.sha256(blob).hexdigest()[:32]
        ext = os.path.splitext(str(getattr(part, "partname", "") or ""))[1].lower()
        if ext not in IMAGE_EXTS:
            ext = ext_hint.lower() if ext_hint.lower() in IMAGE_EXTS else ".png"
        if digest in self._cache:
            return self._cache[digest]
        # emf/wmf 浏览器与 KaTeX 都显示不了，统一转 PNG
        if ext in (".emf", ".wmf"):
            name = f"{digest}.png"
            target = os.path.join(self.uploads_dir, name)
            if not os.path.exists(target) and _convert_emf(blob, target) is False:
                return ""
            self._cache[digest] = UPLOAD_PREFIX + name
            self.saved += 1
            return self._cache[digest]
        name = f"{digest}{ext}"
        target = os.path.join(self.uploads_dir, name)
        if not os.path.exists(target):
            os.makedirs(self.uploads_dir, exist_ok=True)
            with open(target, "wb") as handle:
                handle.write(blob)
            self.saved += 1
        self._cache[digest] = UPLOAD_PREFIX + name
        return self._cache[digest]


def _convert_emf(blob: bytes, target: str) -> bool:
    """EMF/WMF 在 Linux 上需要 LibreOffice；转不了就跳过这张图并记警告。"""
    import shutil
    import subprocess
    import tempfile

    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        return False
    try:
        with tempfile.TemporaryDirectory() as work:
            source = os.path.join(work, "figure.emf")
            with open(source, "wb") as handle:
                handle.write(blob)
            subprocess.run([soffice, "--headless", "--convert-to", "png", "--outdir", work, source],
                           check=True, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            produced = os.path.join(work, "figure.png")
            if not os.path.isfile(produced):
                return False
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(produced, "rb") as src, open(target, "wb") as dst:
                dst.write(src.read())
        return True
    except Exception:  # noqa: BLE001
        return False


def _is_image_holder(element) -> bool:
    tag = element.tag
    return isinstance(tag, str) and (
        tag == "{http://schemas.openxmlformats.org/drawingml/2006/main}blip"
        or tag.endswith("}imagedata")
    )


def _image_relationship_ids(paragraph) -> list:
    ids = []
    for element in paragraph._p.iter():
        if _is_image_holder(element):
            rel_id = (element.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed")
                      or element.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"))
            if rel_id:
                ids.append(rel_id)
    return ids


def _paragraph_text(paragraph, sink: _ImageSink) -> str:
    """一段 → markdown 文本；公式、图片、上标 / 下标按出现顺序内联。

    Word 里的 eˣ、x²、a₁ 常是普通 run + ``w:vertAlign``（不是公式），这里转成
    ``$...$``，否则讲义里会出现「ex」「x2」这种丢上下标的错误写法。
    紧贴字母的上标要并进同一段公式（``e$^x$`` → ``$e^{x}$``）。
    """
    pieces: list[tuple[str, str]] = []
    image_index = 0
    image_ids = _image_relationship_ids(paragraph)
    for child in paragraph._p.iter():
        tag = child.tag
        vert = _run_vert_align(child)
        if not vert and tag == _W_TEXT:
            vert = _text_vert_align(child)
        if tag == _W_TEXT:
            text = child.text or ""
            if vert and text:
                pieces.append(("math", _script_markup(text, vert)))
            elif text:
                pieces.append(("text", text))
        elif tag == M_NS + "oMath":
            body = omml_to_latex(child)
            if body:
                pieces.append(("math", body))
        elif tag in (_W_TAB, _W_BR, _W_CR):
            pieces.append(("text", " "))
        elif _is_image_holder(child):
            if image_index < len(image_ids):
                rel_id = image_ids[image_index]
                image_index += 1
                markdown = _embed_image(paragraph, rel_id, sink)
                if markdown:
                    pieces.append(("image", markdown))
    if image_index < len(image_ids):
        for rel_id in image_ids[image_index:]:
            markdown = _embed_image(paragraph, rel_id, sink)
            if markdown:
                pieces.append(("image", markdown))
    return _clean_paragraph_markdown(_join_pieces(pieces))


def _join_pieces(pieces: list[tuple[str, str]]) -> str:
    """把「文字 / 公式 / 图片」拼成一段，公式前后该贴紧的贴紧、该断开的断开。"""
    out: list[str] = []

    def current() -> str:
        return out[-1] if out else ""

    def append(text: str) -> None:
        if text:
            out.append(text)

    for kind, value in pieces:
        if not value:
            continue
        if kind == "text":
            append(value)
            continue
        if kind == "image":
            if current() and not current().endswith((" ", "\n", "\u3000")):
                append(" ")
            append(value)
            append(" ")
            continue
        # 公式片段
        head = current()
        prefix = ""
        if value.startswith(("^", "_")):
            # 上标紧贴前一个字母：e + ^x → $e^{x}$
            if head and head[-1].isascii() and head[-1].isalpha():
                prefix = head[-1]
                out[-1] = head[:-1]
            elif out:
                # 前面是一段已经收尾的公式（$…$）时续写上去
                pass
        tail = head[:-1] if prefix and head else head
        if tail.endswith("$"):
            # 已经有公式正在结尾：$a$ + 新公式 → $a …$（中间用空格隔开）
            append(" " + value)
        else:
            append((" " if tail and not tail.endswith((" ", "\n")) else "") + "$" + prefix + value + "$")
    return "".join(out)


def _run_vert_align(element) -> str:
    """读 run 的 ``w:vertAlign``：superscript / subscript 才返回。"""
    if not isinstance(element.tag, str) or element.tag != W_NS + "r":
        return ""
    for child in element:
        if child.tag == W_NS + "rPr":
            for prop in child:
                if prop.tag == W_NS + "vertAlign":
                    value = prop.get(W_NS + "val") or ""
                    return value if value in ("superscript", "subscript") else ""
    return ""


def _text_vert_align(element) -> str:
    """``w:t`` 自己不带样式：看它在同一个 run 里的 ``w:rPr/w:vertAlign``。"""
    parent = element.getparent()
    if parent is None or parent.tag != W_NS + "r":
        return ""
    return _run_vert_align(parent)


def _script_markup(text: str, vert: str) -> str:
    """x² → ``$x^{2}$``；上下标里的中文（如「n次」）原样留在文字里。"""
    body = re.sub(r"[{}$\\]", "", text).strip()
    if not body:
        return ""
    marker = "^" if vert == "superscript" else "_"
    if len(body) == 1:
        return f"{marker}{body}"
    return f"{marker}{{{body}}}"


def _embed_image(paragraph, rel_id: str, sink: _ImageSink) -> str:
    try:
        part = paragraph.part.related_parts[rel_id]
    except (KeyError, AttributeError):
        return ""
    path = sink.save(part)
    if not path:
        return ""
    return f"![]({path})"


def read_docx_paragraphs(data: bytes, uploads_dir: str,
                         subdir: str = "handout_doc") -> tuple[list, list, int]:
    """返回 ``(段落文本列表, 警告, 图片数)``；页眉页脚与空段丢弃。"""
    try:
        import docx  # python-docx
    except ImportError as error:  # pragma: no cover - 依赖缺失时给可读错误
        raise RuntimeError("服务端缺少 python-docx，无法解析 Word 讲义") from error
    try:
        document = docx.Document(io.BytesIO(data))
    except (zipfile.BadZipFile, KeyError, ValueError) as error:
        raise ValueError("这不是有效的 .docx 文件（旧版 .doc 请先在 Word 里另存为 .docx）") from error
    sink = _ImageSink(uploads_dir, subdir)
    warnings: list[str] = []
    numbering = _numbering_formats(document)
    texts: list[str] = []
    body_paragraphs = list(document.paragraphs)
    # 表格里的内容也可能有题（选项排版表），按文档顺序追加
    table_paragraphs = []
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                table_paragraphs.extend(cell.paragraphs)
    seen = set()
    ordered = []
    for paragraph in body_paragraphs + table_paragraphs:
        key = id(paragraph._p)
        if key in seen:
            continue
        seen.add(key)
        ordered.append(paragraph)
    for paragraph in ordered:
        text = _paragraph_text(paragraph, sink)
        if not text:
            continue
        level = _heading_level(paragraph)
        if level <= 1:
            text = "# " + text
        is_bullet, start = _paragraph_numbering(paragraph, numbering)
        if is_bullet and not re.match(r"^[（(]?\s*\d", text):
            text = "· " + text
        texts.append(text)
    if not texts:
        warnings.append("这份 Word 里没有读到任何文字")
    return texts, warnings, sink.saved


# ---------------------------------------------------------------------------
# 切题
# ---------------------------------------------------------------------------
_PAGE_NO_RE = re.compile(r"^(?:第\s*)?[-—–\s]*\d{1,3}[-—–\s]*(?:页)?(?:\s*/\s*\d{1,3})?$|^\d{1,3}\s*/\s*\d{1,3}$")
_DIFFICULTY_HINT_RE = re.compile(r"^(?:难|中|易|中等|较难|较易|容易|基础|提高|拔高|拓展)[度档级]?\s*[:：]?\s*")


def _heading_level(paragraph) -> int:
    """段落样式里的标题级别；不是标题返回 9。"""
    try:
        name = str(paragraph.style.name or "")
    except AttributeError:
        return 9
    matched = re.match(r"^Heading (\d+)$", name)
    if matched:
        return int(matched.group(1))
    if name == "Title":
        return 0
    return 9


def _is_page_number(text: str) -> bool:
    stripped = text.strip()
    return bool(stripped) and bool(_PAGE_NO_RE.match(stripped)) and any(ch.isdigit() for ch in stripped)


def _is_heading(text: str) -> bool:
    stripped = text.strip()
    if not stripped or len(stripped) > 40:
        return False
    if stripped.startswith("#"):
        return True
    if stripped.startswith(QUESTION_MARKERS):
        return False
    if EXAMPLE_RE.match(stripped) or VARIANT_RE.match(stripped):
        return False
    if HEADING_ORDINAL_RE.match(stripped):
        return True
    if re.match(r"^(?:第[一二三四五六七八九十0-9]{1,3}[讲章节]|\d{1,2}\s*[、．.]\s*\S{2,20}$)", stripped):
        return True
    if stripped.startswith("【") and stripped.endswith("】"):
        return True
    return False


def _split_answer_markers(text: str) -> tuple[str, str, str]:
    """把「【答案】…【解析】…」拆成 (题干尾部, 答案, 解析)；没有标记原样返回。"""
    if "【" not in text:
        return text, "", ""
    first = len(text)
    for marker in QUESTION_MARKERS:
        pos = text.find(marker)
        if pos != -1:
            first = min(first, pos)
    if first >= len(text):
        return text, "", ""
    head = text[:first].strip()
    tail = text[first:]
    answer_parts, analysis_parts = [], []
    buffer_kind = "analysis"
    for chunk in re.split(r"(【[^】]{1,6}】)", tail):
        if not chunk:
            continue
        matched = re.match(r"【([^】]{1,6})】", chunk)
        if matched:
            label = matched.group(1)
            buffer_kind = "answer" if label.startswith("答案") else \
                "analysis" if label.strip() in ANALYSIS_LABELS or label.startswith("知识点") else "other"
            chunk = chunk[matched.end():]
        if buffer_kind == "answer":
            answer_parts.append(chunk.strip())
        elif buffer_kind == "analysis":
            analysis_parts.append(chunk.strip())
        else:
            analysis_parts.append(chunk.strip())
    return head, "\n\n".join(part for part in answer_parts if part), \
        "\n\n".join(part for part in analysis_parts if part)


def _has_answer_marker(text: str) -> bool:
    return any(marker in text for marker in ("【答案】", "【解析】", "【分析】", "【详解】", "【点睛】",
                                             "【解答】", "【点评】"))


def _looks_like_question_start(line: str, use_numbered: bool) -> tuple[bool, str, bool]:
    """返回 ``(是否新题, 题型标签, 是否例题锚点)``。"""
    text = line.strip()
    if not text:
        return False, "", False
    if EXAMPLE_RE.match(text):
        return True, "例题", True
    if VARIANT_RE.match(text):
        return True, "变式", True
    if use_numbered:
        matched = NUMBERED_RE.match(text)
        if matched and _is_numbered_question(text):
            return True, "题", False
    return False, "", False


def _is_numbered_question(text: str) -> bool:
    """「1. 已知…」是真题，「1. 两个三角形全等」这种短行更可能是讲义正文。"""
    matched = NUMBERED_RE.match(text)
    if not matched:
        return False
    body = matched.group(3) or ""
    if len(body) < 12:
        return False
    if body.startswith(("。", "，", ",", "：", ":")):
        return False
    return True


def _strip_anchor(text: str) -> tuple[str, str]:
    """去掉行首题号，返回 ``(标签, 去掉题号后的正文)``。"""
    text = text.strip()
    matched = EXAMPLE_RE.match(text)
    if matched:
        label = text[: len(text) - len(matched.group(1))].strip(" ：:．.、")
        return label or "例题", (matched.group(1) or "").strip()
    matched = VARIANT_RE.match(text)
    if matched:
        label = text[: len(text) - len(matched.group(2))].strip(" ：:．.、")
        return label or "变式", (matched.group(2) or "").strip()
    return "", text


def _markdown_level(line: str) -> int | None:
    """``# 标题`` 的级别；不是标题返回 None（read_docx_paragraphs 用样式标出来的）。"""
    matched = re.match(r"^(#{1,6})\s+(\S.*)$", line.strip())
    return len(matched.group(1)) if matched else None


def split_sections(lines: Iterable[str]) -> tuple[list, str]:
    """把段落行切成「节 + 题」，返回 ``(sections, 文档标题)``。

    先按例题 / 变式锚点切题；一整份都没有锚点时退回普通编号；都没有就把正文
    收成一节，提示老师这份 Word 可能不是题目讲义（仍可在导入页手动补）。
    一级标题（Heading 1 / Title）当文档标题（如「第二讲 …」），不占章节。
    """
    lines = [line.strip() for line in lines if line and line.strip() and not _is_page_number(line)]
    example_hits = sum(1 for line in lines if _looks_like_question_start(line, False)[0])
    numbered_hits = sum(1 for line in lines if _is_numbered_question(line))
    use_numbered = numbered_hits >= 3 and numbered_hits > example_hits

    sections: list[DocxSection] = []
    current = DocxSection(title="")
    current_question: DocxQuestion | None = None
    doc_title = ""
    preamble: list[str] = []

    def close_question() -> None:
        nonlocal current_question
        if current_question is None:
            return
        current_question.stem = current_question.stem.strip()
        current_question.answer = current_question.answer.strip()
        current_question.analysis = current_question.analysis.strip()
        if current_question.stem or current_question.images:
            current.questions.append(current_question)
        current_question = None

    def close_section() -> None:
        nonlocal current
        close_question()
        if current.questions or current.preamble.strip() or current.title:
            sections.append(current)
        current = DocxSection(title="")

    def add_to_question(line: str) -> None:
        """把一行内容并进当前题：题干 / 答案 / 解析各归各位。"""
        nonlocal current_question
        if current_question is None:
            return
        hint = ""
        if "【难度】" in line:
            hint = re.split(r"【难度】", line, 1)[1]
            hint = re.split(r"【", hint, 1)[0].strip(" ：:。")[:20]
            line = re.sub(r"【难度】[^【]*", "", line).strip()
        head, answer, analysis = _split_answer_markers(line)
        if head:
            current_question.stem += ("\n\n" if current_question.stem else "") + head
        if answer:
            current_question.answer += ("\n\n" if current_question.answer else "") + answer
        if analysis:
            current_question.analysis += ("\n\n" if current_question.analysis else "") + analysis
        if hint:
            current_question.difficulty_hint = hint

    for line in lines:
        level = _markdown_level(line)
        is_new, _kind, _anchor = _looks_like_question_start(line, use_numbered)
        if is_new:
            close_question()
            label, body = _strip_anchor(line)
            if not label:
                matched = NUMBERED_RE.match(line)
                number = (matched.group(1) or matched.group(2)) if matched else ""
                label = f"第{number}题" if number else "题"
            current_question = DocxQuestion(label=str(label or "").strip())
            add_to_question(body)
            continue
        if level is not None:
            title = re.sub(r"^#+\s*", "", line).strip()
            if level <= 1 and not doc_title and not current.questions:
                # 一级标题是文档标题（「第二讲 …」），当讲义标题，不占章节
                doc_title = title
                continue
            close_section()
            current = DocxSection(title=title)
            continue
        if _is_heading(line) and current_question is None:
            close_section()
            current = DocxSection(title=re.sub(r"^#+\s*", "", line).strip())
            continue
        if current_question is None:
            if _has_answer_marker(line) and current.questions:
                previous = current.questions[-1]
                head, answer, analysis = _split_answer_markers(line)
                if head:
                    previous.analysis = (previous.analysis + "\n\n" + head).strip()
                previous.answer = (previous.answer + "\n\n" + answer).strip()
                previous.analysis = (previous.analysis + "\n\n" + analysis).strip()
                continue
            preamble.append(line)
            continue
        add_to_question(line)

    close_section()
    if preamble and sections and not sections[0].preamble:
        sections[0].preamble = "\n".join(preamble).strip()
    elif preamble and not sections:
        sections.append(DocxSection(title="", preamble="\n".join(preamble)))
    return sections, doc_title


def parse_docx(data: bytes, uploads_dir: str, subdir: str = "handout_doc") -> ParsedDocx:
    """整条链路：docx 字节 → 节 + 题。"""
    lines, warnings, images = read_docx_paragraphs(data, uploads_dir, subdir)
    sections, doc_title = split_sections(lines)
    if not sections:
        warnings.append("没有切出任何题目：这份 Word 可能不是讲义，或题号格式不在识别范围内")
    for section in sections:
        for question in section.questions:
            for match in re.finditer(r"!\[[^\]]*\]\((/static/uploads/[^)]+)\)", question.stem):
                if match.group(1) not in question.images:
                    question.images.append(match.group(1))
    return ParsedDocx(paragraphs=len(lines), images=images, sections=sections,
                      warnings=warnings, title=doc_title)
