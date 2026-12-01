# -*- coding: utf-8 -*-
"""按 config/theme_v1.json 生成 pandoc 使用的参考文档（题库紫主题）。

设计要点：所有装饰都做进「样式」，pandoc 输出的 #/##/### 会自动套 Heading 1/2/3，
正文套 Body Text / First Paragraph，因此改一次主题，全文风格统一。

版式取向（v3）：
- 主色改用紫罗兰 #8B5CF6（题库 violet-500），H1 是「贴合文字的圆角药丸」而不是
  通栏硬色块；药丸由 postprocess.add_heading_pills 用锚定圆角矩形画在文字背后，
  样式里只负责文字本身（居中、白字、固定行距），所以这里不再画底纹与边框；
- 封面主标题改用普通 Word 段落（Title 样式），不再用 WordArt；
- 层级只靠「药丸 → 左侧竖线 → 细线」三级区分，不再层层叠底纹；
- 表格改为横向细线，去掉蓝色表头与竖线；
- 答案 / 点拨框做成浅紫卡片（左侧 3pt 强调条 + 四周发丝线），不再整块铺色。
"""

from __future__ import annotations

import os

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor



# pPr 子元素顺序（OOXML schema），插入时必须遵守，否则 Word 可能忽略样式
PPR_AFTER_SHD = (
    "w:tabs", "w:suppressAutoHyphens", "w:kinsoku", "w:wordWrap", "w:overflowPunct",
    "w:topLinePunct", "w:autoSpaceDE", "w:autoSpaceDN", "w:bidi", "w:adjustRightInd",
    "w:snapToGrid", "w:spacing", "w:ind", "w:contextualSpacing", "w:mirrorIndents",
    "w:suppressOverlap", "w:jc", "w:textDirection", "w:textAlignment", "w:textboxTightWrap",
    "w:outlineLvl", "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr", "w:pPrChange",
)
PPR_AFTER_PBDR = ("w:shd",) + PPR_AFTER_SHD

RPR_AFTER_SPACING = (
    "w:w", "w:kern", "w:position", "w:sz", "w:szCs", "w:highlight", "w:u", "w:effect",
    "w:bdr", "w:shd", "w:fitText", "w:vertAlign", "w:rtl", "w:cs", "w:em", "w:lang",
    "w:eastAsianLayout", "w:specVanish", "w:oMath",
)


def hex_of(value: str) -> str:
    return value.lstrip("#").upper()


def rgb_of(value: str) -> RGBColor:
    return RGBColor.from_string(hex_of(value))


def set_fonts(style, cn: str, latin: str, size=None, bold=None, color=None) -> None:
    style.font.name = latin
    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:  # 兜底，正常情况 style.font.name 已创建
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    rfonts.set(qn("w:ascii"), latin)
    rfonts.set(qn("w:hAnsi"), latin)
    rfonts.set(qn("w:eastAsia"), cn)
    rfonts.set(qn("w:cs"), latin)
    if size is not None:
        style.font.size = Pt(size)
    if bold is not None:
        style.font.bold = bold
    if color is not None:
        style.font.color.rgb = rgb_of(color)


def shade(style, fill: str) -> None:
    ppr = style.element.get_or_add_pPr()
    for old in ppr.findall(qn("w:shd")):
        ppr.remove(old)
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_of(fill))
    ppr.insert_element_before(shd, *PPR_AFTER_SHD)


def borders(style, edges: dict) -> None:
    """edges: {"top": (sz, color, space), "left": (...), ...}，sz 以 1/8 磅为单位。"""
    ppr = style.element.get_or_add_pPr()
    for old in ppr.findall(qn("w:pBdr")):
        ppr.remove(old)
    pbdr = OxmlElement("w:pBdr")
    for edge in ("top", "left", "bottom", "right"):
        if edge not in edges:
            continue
        sz, color, space = edges[edge]
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), str(sz))
        el.set(qn("w:space"), str(space))
        el.set(qn("w:color"), hex_of(color))
        pbdr.append(el)
    ppr.insert_element_before(pbdr, *PPR_AFTER_PBDR)


def char_spacing(style, twentieths: int) -> None:
    rpr = style.element.get_or_add_rPr()
    for old in rpr.findall(qn("w:spacing")):
        rpr.remove(old)
    el = OxmlElement("w:spacing")
    el.set(qn("w:val"), str(twentieths))
    rpr.insert_element_before(el, *RPR_AFTER_SPACING)


def line_spacing_twips(style, twips: int) -> None:
    """固定行距（twips）：标题色带靠它做出高度，不再靠空段落撑。"""
    pf = style.paragraph_format
    pf.line_spacing = Pt(twips / 20.0)


def ensure_style(doc, name: str, base: str = "Normal", style_type: int = 1):
    """style_type: 1=段落, 2=字符, 3=表格。"""
    try:
        return doc.styles[name]
    except KeyError:
        style = doc.styles.add_style(name, style_type)
        if style_type == 1 and base:
            style.base_style = doc.styles[base]
        return style


def set_default_fonts(doc, cn: str, latin: str) -> None:
    """docDefaults 里的中文字体：没显式写 rFonts 的 run 也走中文字体。"""
    defaults = doc.styles.element.find(qn("w:docDefaults"))
    if defaults is None:
        return
    rpr = defaults.find(qn("w:rPrDefault"))
    rpr = rpr.find(qn("w:rPr")) if rpr is not None else None
    if rpr is None:
        return
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    rfonts.set(qn("w:ascii"), latin)
    rfonts.set(qn("w:hAnsi"), latin)
    rfonts.set(qn("w:eastAsia"), cn)
    rfonts.set(qn("w:cs"), latin)


def set_language(doc) -> None:
    """界面/校对语言设为简体中文，避免 Word 把中文标成拼写错误。"""
    settings = doc.settings.element
    lang = settings.find(qn("w:themeFontLang"))
    if lang is None:
        lang = OxmlElement("w:themeFontLang")
        settings.append(lang)
    lang.set(qn("w:val"), "zh-CN")
    lang.set(qn("w:eastAsia"), "zh-CN")


def build(theme: dict, out_path: str, *, doc) -> str:
    palette = theme["palette"]
    fonts = theme["fonts"]
    sizes = theme["sizes"]
    spacing = theme["spacing"]
    margins = theme.get("margins_cm", {})
    variant = theme.get("heading_style", "band")

    section = doc.sections[0]
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.top_margin = Cm(margins.get("top", 2.1))
    section.bottom_margin = Cm(margins.get("bottom", 2.1))
    section.left_margin = Cm(margins.get("left", 2.4))
    section.right_margin = Cm(margins.get("right", 2.4))
    section.header_distance = Cm(margins.get("header", 1.0))
    section.footer_distance = Cm(margins.get("footer", 0.9))

    set_default_fonts(doc, fonts["body"], fonts["body_latin"])
    set_language(doc)

    normal = doc.styles["Normal"]
    set_fonts(normal, fonts["body"], fonts["body_latin"], size=sizes["body"], color=palette["text"])
    pf = normal.paragraph_format
    pf.line_spacing = spacing["body_line"] / 240.0        # 396/240 = 1.65 倍
    pf.space_before = Pt(0)
    pf.space_after = Pt(spacing["body_after"] / 20.0)      # 110 twips = 5.5pt
    pf.widow_control = True

    # 封面主标题：普通 Word 段落（Title 样式），居中，不再做艺术字
    title = doc.styles["Title"]
    set_fonts(title, fonts["heading"], fonts["heading"], size=sizes["cover_title"],
              bold=True, color=palette["deep"])
    title.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title.paragraph_format.space_before = Pt(18)
    title.paragraph_format.space_after = Pt(4)
    char_spacing(title, 40)
    # pandoc 默认 reference 的 Title 自带一条 accent1 蓝色底边框；主标题改成普通段落后
    # 那条线会变成标题下的一道蓝线，必须清掉（副标题同理）。样式缺失时跳过。
    for style_name in ("Title", "Subtitle"):
        try:
            style = doc.styles[style_name]
        except KeyError:
            continue
        style_ppr = style.element.find(qn("w:pPr"))
        if style_ppr is None:
            continue
        for tag in ("w:pBdr", "w:shd"):
            for old in style_ppr.findall(qn(tag)):
                style_ppr.remove(old)

    # 封面副标题：学生名 + 版本（教师版 / 学生版）
    subtitle = doc.styles["Subtitle"]
    set_fonts(subtitle, fonts["heading"], fonts["heading"], size=sizes["cover_subtitle"],
              bold=False, color=palette["muted"])
    subtitle.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    subtitle.paragraph_format.space_before = Pt(2)
    subtitle.paragraph_format.space_after = Pt(2)
    subtitle.paragraph_format.line_spacing = 1.35

    # 封面知识点行：比副标题更轻，长知识点允许折行
    topics = ensure_style(doc, "Topics")
    set_fonts(topics, fonts["heading"], fonts["heading"], size=sizes.get("topics", 10.5),
              color=palette["muted"])
    topics.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    topics.paragraph_format.space_before = Pt(4)
    topics.paragraph_format.space_after = Pt(6)
    topics.paragraph_format.line_spacing = 1.5

    # 封面信息行：学生 / 年级 / 时长 / 日期
    meta = ensure_style(doc, "Meta")
    set_fonts(meta, fonts["body"], fonts["body_latin"], size=sizes.get("meta", 10.5),
              color=palette["text_soft"])
    meta.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    meta.paragraph_format.space_before = Pt(8)
    meta.paragraph_format.space_after = Pt(14)
    borders(meta, {"bottom": (6, palette["hairline"], 10)})

    # H1：环节标题。pill 模式下样式只管文字（居中白字 + 固定行距），
    # 圆角药丸底由 postprocess.add_heading_pills 按文字实际宽度画在文字背后。
    h1 = doc.styles["Heading 1"]
    set_fonts(h1, fonts["heading"], fonts["heading"], size=sizes["h1"], bold=True,
              color=palette["white"])
    h1.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    h1.paragraph_format.space_before = Pt(spacing["h1_before"] / 20.0)
    h1.paragraph_format.space_after = Pt(spacing["h1_after"] / 20.0)
    h1.paragraph_format.keep_with_next = True
    line_spacing_twips(h1, spacing.get("h1_line", 520))
    char_spacing(h1, spacing.get("h1_char_spacing", 40))
    if variant == "bar":
        shade(h1, palette["lighter"])
        borders(h1, {
            "left": (26, palette["primary"], 10),
            "bottom": (6, palette["line_soft"], 6),
        })
    elif variant == "band":
        shade(h1, palette["primary"])
        borders(h1, {
            "top": (6, palette["primary_dark"], 2),
            "bottom": (6, palette["accent"], 2),
        })
    else:  # pill：底纹与边框都留给药丸形状
        for ppr_tag in ("w:shd", "w:pBdr"):
            for old in h1.element.get_or_add_pPr().findall(qn(ppr_tag)):
                h1.element.get_or_add_pPr().remove(old)

    # H2：模块标题 —— 左侧 3.75pt 亮紫竖线 + 深紫字，不加底纹
    h2 = doc.styles["Heading 2"]
    set_fonts(h2, fonts["heading"], fonts["heading"], size=sizes["h2"], bold=True,
              color=palette["deep"])
    h2.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
    h2.paragraph_format.left_indent = Cm(0.34)
    h2.paragraph_format.space_before = Pt(spacing["h2_before"] / 20.0)
    h2.paragraph_format.space_after = Pt(spacing["h2_after"] / 20.0)
    h2.paragraph_format.keep_with_next = True
    char_spacing(h2, 20)
    borders(h2, {"left": (30, palette["primary"], 8)})

    # H3：小节标题 —— 主紫字 + 底部发丝线
    h3 = doc.styles["Heading 3"]
    set_fonts(h3, fonts["heading"], fonts["heading"], size=sizes["h3"], bold=True,
              color=palette["primary_dark"])
    h3.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
    h3.paragraph_format.left_indent = Cm(0.34)
    h3.paragraph_format.space_before = Pt(spacing["h3_before"] / 20.0)
    h3.paragraph_format.space_after = Pt(spacing["h3_after"] / 20.0)
    h3.paragraph_format.keep_with_next = True
    borders(h3, {"bottom": (6, palette["line_soft"], 3)})

    # 正文
    for name in ("Body Text", "First Paragraph"):
        style = ensure_style(doc, name)
        set_fonts(style, fonts["body"], fonts["body_latin"], size=sizes["body"],
                  color=palette["text"])
        style.paragraph_format.line_spacing = spacing["body_line"] / 240.0
        style.paragraph_format.space_before = Pt(spacing["body_before"] / 20.0)
        style.paragraph_format.space_after = Pt(spacing["body_after"] / 20.0)

    compact = ensure_style(doc, "Compact")
    set_fonts(compact, fonts["body"], fonts["body_latin"], size=sizes["body"],
              color=palette["text"])
    compact.paragraph_format.line_spacing = (spacing["body_line"] - 24) / 240.0
    compact.paragraph_format.space_before = Pt(0)
    compact.paragraph_format.space_after = Pt(1)

    block = ensure_style(doc, "Block Text")
    set_fonts(block, fonts["body"], fonts["body_latin"], size=sizes["body"],
              color=palette["text_soft"])
    block.paragraph_format.left_indent = Cm(0.4)
    block.paragraph_format.space_before = Pt(3)
    block.paragraph_format.space_after = Pt(3)

    # 答案框：浅紫卡片 + 左侧 3pt 亮紫条 + 四周发丝线
    answer = ensure_style(doc, "Answer")
    set_fonts(answer, fonts["body"], fonts["body_latin"], size=sizes["answer"],
              color=palette["deep"])
    answer.paragraph_format.left_indent = Cm(0.42)
    answer.paragraph_format.right_indent = Cm(0.1)
    answer.paragraph_format.space_before = Pt(4)
    answer.paragraph_format.space_after = Pt(7)
    answer.paragraph_format.line_spacing = (spacing["body_line"] - 12) / 240.0
    shade(answer, palette["lighter"])
    borders(answer, {
        "left": (24, palette["primary"], 10),
        "top": (6, palette["hairline"], 6),
        "bottom": (6, palette["hairline"], 6),
        "right": (6, palette["hairline"], 6),
    })

    # 点拨框：中性浅底 + 浅紫竖线，和答案框区分
    tip = ensure_style(doc, "Tip")
    set_fonts(tip, fonts["body"], fonts["body_latin"], size=sizes["tip"],
              color=palette["text_soft"])
    tip.paragraph_format.left_indent = Cm(0.42)
    tip.paragraph_format.right_indent = Cm(0.1)
    tip.paragraph_format.space_before = Pt(7)
    tip.paragraph_format.space_after = Pt(4)
    tip.paragraph_format.line_spacing = (spacing["body_line"] - 24) / 240.0
    shade(tip, "#F8F8FC")
    borders(tip, {
        "left": (20, palette["line"], 10),
        "top": (6, palette["hairline"], 6),
        "bottom": (6, palette["hairline"], 6),
        "right": (6, palette["hairline"], 6),
    })

    # 导航表下的合计说明
    note = ensure_style(doc, "Note")
    set_fonts(note, fonts["body"], fonts["body_latin"], size=sizes.get("note", 9.5),
              color=palette["muted"])
    note.paragraph_format.space_before = Pt(3)
    note.paragraph_format.space_after = Pt(6)
    note.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.RIGHT

    # 图片段落
    figure = ensure_style(doc, "Figure")
    figure.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    figure.paragraph_format.space_before = Pt(4)
    figure.paragraph_format.space_after = Pt(4)

    # 表格：pandoc 会把表格套到名为 Table 的样式上（横线为主，视觉上更干净）
    table_style = ensure_style(doc, "Table", style_type=3)
    tbl_pr = table_style.element.find(qn("w:tblPr"))
    if tbl_pr is None:
        tbl_pr = OxmlElement("w:tblPr")
        table_style.element.append(tbl_pr)
    for old in tbl_pr.findall(qn("w:tblBorders")):
        tbl_pr.remove(old)
    tbl_borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}")
        if edge in ("left", "right", "insideV"):
            el.set(qn("w:val"), "nil")
        else:
            el.set(qn("w:val"), "single")
            el.set(qn("w:sz"), "4")
            el.set(qn("w:color"), hex_of(palette["line_soft"]))
        el.set(qn("w:space"), "0")
        tbl_borders.append(el)
    tbl_pr.append(tbl_borders)

    target = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    doc.save(target)
    return target

