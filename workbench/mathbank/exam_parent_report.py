"""Parent-facing exam diagnostic report.

The report borrows the useful structure of a professional learning diagnosis:
a one-sentence conclusion, a strength -> focus -> action learning profile,
evidence-backed data boards, typical wrong questions, a concrete five-lesson
plan, family support suggestions and a stage goal.  Charts are rendered with
Pillow and embedded as PNG so the same report can be previewed in HTML and
exported to Word/PDF without a browser or charting dependency.
"""

from __future__ import annotations

import base64
import io
import json
import math
import os
import re
from datetime import datetime
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

from mathbank.ai_http import post_chat_completion
from mathbank.ai_json import parse_ai_json
from mathbank.ai_providers import (
    apply_bailian_thinking_policy,
    inject_reasoning_effort,
    resolve_text_provider,
)

PURPLE = (115, 80, 168)
DEEP = (75, 52, 117)
PALE = (247, 242, 251)
INK = (66, 53, 83)
MUTED = (128, 110, 150)
GOLD = (227, 169, 27)
ROSE = (215, 123, 145)
GREEN = (61, 118, 90)

ABILITY_RULES = [
    ("concept", "概念理解", ("概念", "定义", "性质", "定理", "公式", "法则", "意义")),
    ("reading", "审题转译", ("审题", "条件", "读题", "应用", "实际", "情境", "图像")),
    ("calculation", "运算执行", ("计算", "运算", "化简", "方程", "不等式", "根式", "分式", "函数")),
    ("method", "方法选择", ("方法", "策略", "分类", "数形", "综合", "几何", "证明", "建模")),
    ("expression", "逻辑表达", ("表达", "书写", "逻辑", "步骤", "规范", "推理", "排序")),
    ("check", "检查纠错", ("检查", "验算", "纠错", "检验", "单位", "审题")),
]

# Charts and the PDF export must not depend on Windows fonts: on the Linux
# deployment msyh.ttc is absent, and Pillow / PyMuPDF then fall back to faces
# without CJK coverage (every Chinese label turns into a tofu box, and the
# ``china-s`` builtin draws ASCII at full width).  Windows keeps the original
# face so the desktop build renders exactly as before.
_CHART_FONT_CANDIDATES = (
    os.getenv("MATHBANK_CJK_FONT", ""),
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
)

_CHART_BOLD_FONT_CANDIDATES = (
    os.getenv("MATHBANK_CJK_FONT_BOLD", ""),
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\msyh.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
)

# The PDF writer embeds through fontTools subsetting + PyMuPDF.  CFF-based
# OpenType (Noto Sans/Serif CJK) loses its outlines in that pipeline, so the
# PDF path is restricted to TrueType (glyf) faces; charts are plain PNG and
# can use any face.
_PDF_FONT_CANDIDATES = (
    os.getenv("MATHBANK_CJK_PDF_FONT", ""),
    r"C:\Windows\Fonts\msyh.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/arphic-gbsn00lp/gbsn00lp.ttf",
)

_PDF_BOLD_FONT_CANDIDATES = (
    os.getenv("MATHBANK_CJK_PDF_FONT_BOLD", ""),
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\msyh.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/arphic-gbsn00lp/gbsn00lp.ttf",
)


@lru_cache(maxsize=8)
def _face_index(path: str) -> int:
    """Pick the Simplified-Chinese face inside a ``.ttc`` collection."""

    if not path.lower().endswith(".ttc"):
        return 0
    try:
        from fontTools.ttLib import TTCollection

        for index, font in enumerate(TTCollection(path).fonts):
            full_name = str(font["name"].getDebugName(4) or "")
            if "CJK SC" in full_name:
                return index
    except Exception:
        return 0
    return 0


def _first_existing(candidates) -> str:
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate
    return ""


def font_face(bold: bool = False) -> tuple[str, int]:
    """Return the ``(font_file, face_index)`` the PDF exporter should embed."""

    path = _first_existing(_PDF_BOLD_FONT_CANDIDATES if bold else _PDF_FONT_CANDIDATES)
    return (path, _face_index(path)) if path else ("", 0)


def font_file(bold: bool = False) -> str:
    """Return the first installed CJK font file ("" when none is found)."""

    return font_face(bold)[0]


@lru_cache(maxsize=32)
def _font(size: int, bold: bool = False):
    path = _first_existing(_CHART_BOLD_FONT_CANDIDATES if bold else _CHART_FONT_CANDIDATES)
    if path:
        try:
            return ImageFont.truetype(path, size=size, index=_face_index(path))
        except OSError:
            pass
    return ImageFont.load_default()


def _safe_float(value, default=0.0):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return default if number != number else number


def _text(value, limit=1200):
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    return str(value or "").strip()[:limit]


def _latex_group(text: str, start: int) -> tuple[str, int]:
    if start >= len(text) or text[start] != "{":
        return "", start
    depth = 0
    for index in range(start, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1:index], index + 1
    return text[start + 1:], len(text)


def _convert_latex(text: str) -> str:
    """Recursively convert nested ``\\frac`` / ``\\sqrt`` into readable text."""
    output: list[str] = []
    index = 0
    while index < len(text):
        if text.startswith(r"\frac", index):
            numerator, after_num = _latex_group(text, index + 5)
            denominator, after_den = _latex_group(text, after_num)
            if after_den > after_num:
                output.append(
                    f"({_convert_latex(numerator)})/({_convert_latex(denominator)})"
                )
                index = after_den
                continue
        if text.startswith(r"\sqrt", index):
            cursor = index + 5
            root_index = ""
            if cursor < len(text) and text[cursor] == "[":
                end = text.find("]", cursor)
                if end != -1:
                    root_index = text[cursor + 1:end].strip()
                    cursor = end + 1
            radicand, after = _latex_group(text, cursor)
            if after > cursor:
                converted = _convert_latex(radicand)
                prefix = "∛(" if root_index == "3" else (root_index + "√(" if root_index else "√(")
                output.append(prefix + converted + ")")
                index = after
                continue
        output.append(text[index])
        index += 1
    return "".join(output)


def _plain_math(value, limit=1600):
    """Turn the common LaTeX fragments in grading output into parent-readable text."""
    text = _text(value, limit)
    if not text:
        return ""
    text = _convert_latex(text)
    text = re.sub(r"\\text\{([^{}]*)\}", r"\1", text)
    replacements = {
        r"\pi": "π",
        r"\pm": "±",
        r"\times": "×",
        r"\cdot": "·",
        r"\div": "÷",
        r"\leq": "≤",
        r"\geq": "≥",
        r"\neq": "≠",
        r"\approx": "≈",
        r"\le": "≤",
        r"\ge": "≥",
        r"\infty": "∞",
        r"\alpha": "α",
        r"\beta": "β",
        r"\theta": "θ",
        r"\angle": "∠",
        r"\triangle": "△",
        r"\because": "因为",
        r"\therefore": "所以",
        r"\left": "",
        r"\right": "",
        r"\,": " ",
        r"\;": " ",
        r"\quad": " ",
        r"\qquad": " ",
    }
    for source, target in replacements.items():
        text = text.replace(source, target)
    text = text.replace("$", "")
    text = re.sub(r"\\begin\{[^{}]*\}|\\end\{[^{}]*\}", "", text)
    text = re.sub(r"\\[a-zA-Z]+", "", text)
    text = text.replace("{", "").replace("}", "")
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def _answer_for_parent(value, limit=300):
    """Keep answer cells readable; fall back to a pointer for unsupported TeX."""
    raw = _text(value, limit)
    cleaned = _plain_math(raw, limit)
    # Nested fractions/± expressions do not survive a line-oriented parent
    # table; pointing to the worked solution is clearer than garbled TeX.
    if re.search(r"\\(?:frac|pm|geq|leq|neq)", raw):
        return "见题目解析"
    if re.search(r"[\\{}]", cleaned):
        return "见题目解析"
    return cleaned


def _base64_png(image: Image.Image) -> str:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def _canvas(width: int, height: int):
    scale = 2
    image = Image.new("RGB", (width * scale, height * scale), "white")
    draw = ImageDraw.Draw(image)

    def s(value):
        return int(round(value * scale))

    return image, draw, s


def _finish(image: Image.Image, width: int, height: int) -> str:
    return _base64_png(image.resize((width, height), Image.Resampling.LANCZOS))


def _chart_score(value, maximum) -> str:
    width, height = 620, 300
    image, draw, s = _canvas(width, height)
    value = max(0.0, _safe_float(value))
    maximum = max(0.0, _safe_float(maximum))
    ratio = min(1.0, value / maximum) if maximum > 0 else 0.0
    box = (s(82), s(35), s(82 + 230), s(35 + 230))
    draw.ellipse(box, outline=(235, 227, 244), width=s(28))
    if ratio > 0:
        draw.arc(
            box,
            start=-90,
            end=-90 + max(1, int(360 * ratio)),
            fill=PURPLE,
            width=s(28),
        )
    draw.text((s(197), s(126)), f"{value:g}", font=_font(s(54), True), fill=DEEP, anchor="mm")
    draw.text((s(197), s(174)), f"/ {maximum:g}", font=_font(s(24)), fill=MUTED, anchor="mm")
    labels = [("本次得分", f"{value:g}/{maximum:g}"), ("得分率", f"{ratio * 100:.1f}%")]
    for index, (label, text) in enumerate(labels):
        x = s(365)
        y = s(92 + index * 72)
        draw.text((x, y), label, font=_font(s(18)), fill=MUTED, anchor="lm")
        draw.text((x, y + s(30)), text, font=_font(s(26), True), fill=DEEP, anchor="lm")
    return _finish(image, width, height)


def _chart_knowledge(items) -> str:
    width, height = 900, 390
    image, draw, s = _canvas(width, height)
    draw.text((s(30), s(24)), "知识点得分率", font=_font(s(24), True), fill=DEEP, anchor="lm")
    rows = [item for item in items if isinstance(item, dict)][:6]
    if not rows:
        draw.text((s(30), s(150)), "暂无知识点统计", font=_font(s(20)), fill=MUTED, anchor="lm")
        return _finish(image, width, height)
    top = 78
    row_height = 44
    label_width = 250
    bar_left, bar_right = 290, 790
    for index, item in enumerate(rows):
        y = top + index * row_height
        name = _plain_math(item.get("name"), 26) or "未标注知识点"
        lines = [name[index:index + 11] for index in range(0, len(name), 11)][:2]
        if len(name) > 22 and lines:
            lines[-1] = lines[-1][:10] + "…"
        rate = max(0.0, min(100.0, _safe_float(item.get("rate"))))
        if len(lines) == 1:
            draw.text((s(30), s(y + 12)), lines[0], font=_font(s(16)), fill=INK, anchor="lm")
        else:
            draw.text((s(30), s(y + 5)), lines[0], font=_font(s(14)), fill=INK, anchor="lm")
            draw.text((s(30), s(y + 20)), lines[1], font=_font(s(14)), fill=INK, anchor="lm")
        draw.rounded_rectangle(
            (s(bar_left), s(y + 2), s(bar_right), s(y + 22)),
            radius=s(9),
            fill=(238, 231, 245),
        )
        fill_width = max(2, int((bar_right - bar_left) * rate / 100))
        draw.rounded_rectangle(
            (s(bar_left), s(y + 2), s(bar_left + fill_width), s(y + 22)),
            radius=s(9),
            fill=PURPLE if rate >= 60 else ROSE,
        )
        draw.text((s(bar_right + 18), s(y + 12)), f"{rate:.1f}%", font=_font(s(17), True), fill=DEEP, anchor="lm")
    return _finish(image, width, height)


def _chart_errors(items) -> str:
    width, height = 700, 340
    image, draw, s = _canvas(width, height)
    draw.text((s(30), s(24)), "失分类型分布", font=_font(s(24), True), fill=DEEP, anchor="lm")
    rows = [item for item in items if isinstance(item, dict) and _safe_float(item.get("count")) > 0][:6]
    total = sum(_safe_float(item.get("count")) for item in rows)
    if total <= 0:
        draw.text((s(30), s(150)), "本次没有识别到明确错误类型", font=_font(s(20)), fill=MUTED, anchor="lm")
        return _finish(image, width, height)
    colors = [PURPLE, ROSE, GOLD, (111, 143, 178), (120, 169, 156), (167, 125, 204)]
    box = (s(45), s(83), s(285), s(323))
    angle = -90
    for index, item in enumerate(rows):
        count = _safe_float(item.get("count"))
        next_angle = angle + count / total * 360
        draw.pieslice(box, start=angle, end=next_angle, fill=colors[index % len(colors)], outline="white", width=s(3))
        angle = next_angle
    inner = (s(95), s(133), s(235), s(273))
    draw.ellipse(inner, fill="white")
    draw.text((s(165), s(188)), f"{int(total)}", font=_font(s(34), True), fill=DEEP, anchor="mm")
    draw.text((s(165), s(224)), "失分题次", font=_font(s(14)), fill=MUTED, anchor="mm")
    for index, item in enumerate(rows):
        # ``y`` must stay in unscaled layout units: the neighbouring calls
        # already run it through ``s()`` once (double-scaling pushed rows 3-6
        # past the canvas edge, so legends overlapped or were cut off).
        y = 92 + index * 36
        draw.rounded_rectangle((s(340), s(y), s(360), s(y + 20)), radius=s(4), fill=colors[index % len(colors)])
        draw.text((s(370), s(y + 10)), _text(item.get("type"), 18) or "其他", font=_font(s(17)), fill=INK, anchor="lm")
        draw.text((s(620), s(y + 10)), f"{int(_safe_float(item.get('count')))}", font=_font(s(17), True), fill=DEEP, anchor="rm")
    return _finish(image, width, height)


def _chart_abilities(items) -> str:
    width, height = 620, 430
    image, draw, s = _canvas(width, height)
    draw.text((s(30), s(24)), "六项能力表现", font=_font(s(24), True), fill=DEEP, anchor="lm")
    rows = [item for item in items if isinstance(item, dict)][:6]
    if len(rows) != 6:
        return _finish(image, width, height)
    center = (s(310), s(242))
    radius = s(135)
    def point(index, scale):
        angle = -math.pi / 2 + 2 * math.pi * index / 6
        return (center[0] + math.cos(angle) * radius * scale, center[1] + math.sin(angle) * radius * scale)
    for scale in (0.25, 0.5, 0.75, 1.0):
        ring = [point(index, scale) for index in range(6)]
        for start, end in zip(ring, ring[1:] + ring[:1]):
            draw.line([start, end], fill=(233, 225, 241), width=s(1))
    for index in range(6):
        draw.line([center, point(index, 1.0)], fill=(233, 225, 241), width=s(1))
    plotted = []
    for index, item in enumerate(rows):
        rate = max(0.0, min(100.0, _safe_float(item.get("rate"))))
        plotted.append(point(index, rate / 100))
    for start, end in zip(plotted, plotted[1:] + plotted[:1]):
        draw.line([start, end], fill=PURPLE, width=s(3))
    for point_ in plotted:
        draw.ellipse(
            (point_[0] - s(5), point_[1] - s(5), point_[0] + s(5), point_[1] + s(5)),
            fill=PURPLE,
        )
    for index, item in enumerate(rows):
        x, y = point(index, 1.25)
        label = str(item.get("label") or "")
        rate = _safe_float(item.get("rate"))
        draw.text((x, y - s(6)), label, font=_font(s(15), True), fill=DEEP, anchor="mm")
        draw.text(
            (x, y + s(13)),
            f"{rate:.0f}%" if item.get("sample") else "样本不足",
            font=_font(s(12)),
            fill=MUTED,
            anchor="mm",
        )
    return _finish(image, width, height)


def _ability_profile(results):
    buckets = {
        key: {"key": key, "label": label, "total": 0, "score": 0.0, "max_score": 0.0}
        for key, label, _ in ABILITY_RULES
    }
    for item in results:
        name = _text(item.get("knowledge_point"), 100) + " " + _text(item.get("error_type"), 30)
        dimension = "concept"
        for key, _label, keywords in ABILITY_RULES:
            if any(keyword in name for keyword in keywords):
                dimension = key
                break
        bucket = buckets[dimension]
        bucket["total"] += 1
        bucket["score"] += _safe_float(item.get("score"))
        bucket["max_score"] += _safe_float(item.get("max_score"))
    rows = []
    for bucket in buckets.values():
        rate = (
            round(bucket["score"] / bucket["max_score"] * 100, 1)
            if bucket["max_score"] > 0 else None
        )
        rows.append({
            "key": bucket["key"],
            "label": bucket["label"],
            "total": bucket["total"],
            "rate": rate if rate is not None else 0.0,
            "sample": bucket["total"] > 0,
        })
    return rows


def _question_type_stats(results):
    labels = {"single_choice": "选择题", "multi_choice": "多选题", "fill_in_blank": "填空题", "detailed_answer": "解答题"}
    buckets = {}
    for item in results:
        raw = _text(item.get("question_type"), 30) or "其他"
        label = labels.get(raw, raw)
        bucket = buckets.setdefault(label, {"type": label, "total": 0, "correct": 0})
        bucket["total"] += 1
        if item.get("is_correct"):
            bucket["correct"] += 1
    rows = []
    for bucket in buckets.values():
        bucket["rate"] = round(bucket["correct"] / bucket["total"] * 100, 1) if bucket["total"] else 0.0
        rows.append(bucket)
    rows.sort(key=lambda row: (-row["total"], row["type"]))
    return rows


def _normalise_score(paper):
    value = _safe_float(paper.total_score)
    maximum = _safe_float(paper.max_score)
    percentage = round(value / maximum * 100, 1) if maximum > 0 else 0.0
    return value, maximum, percentage


def _fallback_content(student_name, paper, report, results, value, maximum, percentage):
    knowledge = [item for item in report.get("knowledge_points") or [] if isinstance(item, dict)]
    weak = [item for item in knowledge if _safe_float(item.get("wrong")) > 0]
    strong = [item for item in knowledge if _safe_float(item.get("wrong")) == 0]
    weak_names = [str(item.get("name") or "") for item in weak[:3] if str(item.get("name") or "").strip()]
    strong_names = [str(item.get("name") or "") for item in strong[:3] if str(item.get("name") or "").strip()]
    headline = (
        f"{student_name}本次{ _text(paper.title, 30) or '试卷'}得分率 {percentage:g}%，"
        f"{'已具备' + '、'.join(strong_names) + '等稳定得分点' if strong_names else '基础得分点还在建立中'}；"
        f"当前优先关注{'、'.join(weak_names) if weak_names else '错题订正和答题规范'}。"
    )
    profile = (
        f"从本次试卷看，{student_name}在{('、'.join(strong_names) if strong_names else '部分基础题')}上表现稳定，"
        f"说明相关概念和方法已经能够调用。当前更需要把{'、'.join(weak_names) if weak_names else '错题'}的失分拆成"
        "“读题—列式—计算—检查”的具体动作，而不是单纯增加题量。"
        "建议先复盘本次典型错题，再用同类变式确认方法迁移，最后做一次限时复测。"
    )
    core = weak_names[0] if weak_names else "答题规范与检查习惯"
    lesson_focus = weak_names + ["基础计算与审题", "综合迁移", "阶段复测"]
    lesson_plan = []
    for index in range(5):
        topic = lesson_focus[index] if index < len(lesson_focus) else "阶段复测与错题回炉"
        lesson_plan.append({
            "lesson": index + 1,
            "topic": topic,
            "knowledge_points": [topic],
            "goal": f"围绕{topic}完成概念澄清、典型题复盘和独立变式。",
            "class_tasks": [
                f"复盘本次与{topic}相关的错题，说清错误发生在哪一步。",
                "完成 2 道同类基础题和 1 道变式题，当场核对。",
            ],
            "homework": f"整理{topic}的 3 道错题，写出正确步骤和一句检查提醒。",
            "acceptance": "能独立完成同类题，并用自己的话讲清关键步骤。",
        })
    return {
        "headline": headline,
        "learning_profile": profile,
        "core_bottleneck": core,
        "parent_advice": [
            "每周固定一次 20 分钟错题回看，让孩子先讲思路，家长只负责追问“这一步为什么”。",
            "关注孩子是否能说清条件和目标，不只看最后答案；完成订正后隔两天再独立做一遍。",
            "保持与老师的沟通，把学校最近一次测验或作业中的真实错题带到课堂。",
        ],
        "stage_goals": [
            f"下次同类试卷中，{core}相关题目的得分率提升到 60% 以上。",
            "形成“读题圈条件—列式—计算—检查”的固定四步习惯。",
            "完成 5 次课后，能用 3 分钟复述本阶段的核心方法。",
        ],
        "lesson_plan": lesson_plan,
        "risk_notes": [],
        "generated_by": "rules",
    }


def _normalise_ai_content(payload, fallback):
    payload = payload if isinstance(payload, dict) else {}

    def strings(value, limit=4, size=800):
        if not isinstance(value, list):
            return []
        rows = []
        for item in value:
            text = _text(item, size)
            if text:
                rows.append(text)
            if len(rows) >= limit:
                break
        return rows

    lessons = []
    raw_lessons = payload.get("lesson_plan")
    if isinstance(raw_lessons, list):
        for index, item in enumerate(raw_lessons[:5]):
            if not isinstance(item, dict):
                continue
            topic = _text(item.get("topic"), 160) or f"第 {index + 1} 节"
            lessons.append({
                "lesson": index + 1,
                "topic": topic,
                "knowledge_points": strings(item.get("knowledge_points"), limit=3, size=80),
                "goal": _text(item.get("goal"), 500) or f"围绕{topic}完成概念澄清和典型题训练。",
                "class_tasks": strings(item.get("class_tasks"), limit=3, size=300),
                "homework": _text(item.get("homework"), 500) or f"整理{topic}相关错题并完成 2 道同类题。",
                "acceptance": _text(item.get("acceptance"), 300) or "能独立完成同类题并讲清关键步骤。",
            })
    while len(lessons) < 5:
        fallback_lesson = fallback["lesson_plan"][len(lessons)]
        lessons.append(fallback_lesson)

    return {
        "headline": _text(payload.get("headline"), 300) or fallback["headline"],
        "learning_profile": _text(payload.get("learning_profile"), 1200) or fallback["learning_profile"],
        "core_bottleneck": _text(payload.get("core_bottleneck"), 200) or fallback["core_bottleneck"],
        "parent_advice": strings(payload.get("parent_advice"), limit=4, size=500) or fallback["parent_advice"],
        "stage_goals": strings(payload.get("stage_goals"), limit=3, size=400) or fallback["stage_goals"],
        "lesson_plan": lessons[:5],
        "risk_notes": strings(payload.get("risk_notes"), limit=3, size=300),
        "generated_by": "ai",
    }


def generate_parent_content(student_name, grade, paper, report, results, value, maximum, percentage):
    fallback = _fallback_content(
        student_name, paper, report, results, value, maximum, percentage
    )
    try:
        provider = resolve_text_provider("deepseek-v4-pro")
        if not provider.api_key or not provider.api_base:
            return fallback
        knowledge = [item for item in report.get("knowledge_points") or [] if isinstance(item, dict)][:10]
        evidence = []
        for index, item in enumerate(results[:12], 1):
            evidence.append({
                "index": index,
                "question": _text(item.get("question"), 500),
                "knowledge_point": _text(item.get("knowledge_point"), 80),
                "student_answer": _text(item.get("student_answer"), 200),
                "standard_answer": _text(item.get("standard_answer"), 200),
                "score": _safe_float(item.get("score")),
                "max_score": _safe_float(item.get("max_score")),
                "error_type": _text(item.get("error_type"), 40),
                "analysis": _text(item.get("analysis"), 300),
            })
        prompt = f"""你是一位有多年初中数学教学和学情诊断经验的老师。请根据下面这次试卷的真实批改证据，为家长写一份专业、温和、可执行的诊断报告。

【学生】{student_name}，{grade or '年级未填写'}
【试卷】{_text(paper.title, 50)}，{_text(paper.subject, 20)}
【归档日期】{paper.exam_date} {paper.exam_time}
【教师登记】{('学生得分 ' + format(value, 'g') + ' / ' + format(maximum, 'g')) if paper.declared_student_score is not None else ('仅登记总分 ' + format(maximum, 'g') + '，AI 按总分折算评分')}
【整体统计】得分率 {percentage:g}%；题目 {len(results)} 道；{report.get('score_level') or ''}
【总体分析】{report.get('overview') or ''}
【优势】{json.dumps(report.get('strengths') or [], ensure_ascii=False)}
【薄弱点】{json.dumps(report.get('weaknesses') or [], ensure_ascii=False)}
【知识点】{json.dumps(knowledge, ensure_ascii=False)}
【错误类型】{json.dumps(report.get('error_patterns') or [], ensure_ascii=False)}
【逐题证据】{json.dumps(evidence, ensure_ascii=False)}

【写作要求】
1. 只依据给出的证据，不虚构课堂表现、学习态度或学生没有表现出的问题；证据不足时写“需要进一步观察”。
2. 结构参考专业学情诊断：先一句核心结论，再写“优势 → 当前重点 → 可执行建议”的学习画像；语言专业、具体、安定，不贴标签。
3. 设计正好 5 节课程，呈递进关系：第 1—2 节修复最核心的失分点，第 3—4 节做同类变式和迁移，第 5 节阶段复测。每节必须具体到知识点、课堂任务、课后任务和验收标准，不能五节套同一模板。
4. 家长建议要轻量、可执行，不把责任推给家长；阶段目标要可观察、可达成。
5. 只返回 JSON，不要 Markdown 代码块。格式：
{{
  "headline": "一句核心诊断结论",
  "learning_profile": "120-180 字，按优势→当前重点→建议组织",
  "core_bottleneck": "当前最核心的一个瓶颈",
  "parent_advice": ["3-4 条家庭配合建议"],
  "stage_goals": ["2-3 条阶段目标"],
  "lesson_plan": [
    {{"lesson": 1, "topic": "主题", "knowledge_points": ["知识点"], "goal": "课堂目标", "class_tasks": ["任务1", "任务2"], "homework": "课后任务", "acceptance": "验收标准"}}
  ],
  "risk_notes": ["需要进一步观察的点，可为空"]
}}"""
        payload = {
            "model": provider.model_name,
            "messages": [
                {"role": "system", "content": "你是数学教研老师，只根据证据写报告，输出严格 JSON。"},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.35,
            "max_tokens": 3200,
            "response_format": {"type": "json_object"},
        }
        payload = inject_reasoning_effort(payload, provider.reasoning_effort)
        payload = apply_bailian_thinking_policy(
            payload, provider_code=provider.provider_code, model_name=provider.model_name, task="parse"
        )
        if provider.provider_code == "deepseek":
            payload["thinking"] = {"type": "disabled"}
        response = post_chat_completion(provider, payload, timeout=120, provider_name=provider.credential_label)
        choices = response.json().get("choices") or []
        message = choices[0].get("message") if choices and isinstance(choices[0], dict) else None
        raw = message.get("content") if isinstance(message, dict) else None
        if not isinstance(raw, str) or not raw.strip():
            return fallback
        parsed = parse_ai_json(raw)
        if not isinstance(parsed, dict):
            return fallback
        return _normalise_ai_content(parsed, fallback)
    except Exception:
        return fallback


def build_parent_report_view(student_name, grade, paper, report, results, content=None):
    report = report if isinstance(report, dict) else {}
    results = [item for item in results if isinstance(item, dict)]
    value, maximum, percentage = _normalise_score(paper)
    content = content or generate_parent_content(
        student_name, grade, paper, report, results, value, maximum, percentage
    )
    knowledge = [
        {
            **item,
            "name": _plain_math(item.get("name"), 100),
            "comment": _plain_math(item.get("comment"), 500),
        }
        for item in report.get("knowledge_points") or []
        if isinstance(item, dict)
    ]
    wrong = [item for item in knowledge if _safe_float(item.get("wrong")) > 0]
    abilities = _ability_profile(results)
    question_types = _question_type_stats(results)
    wrong_questions = []
    for item in results:
        score = _safe_float(item.get("score"))
        max_score = _safe_float(item.get("max_score"))
        if item.get("is_correct") or (max_score > 0 and score >= max_score - 0.01):
            continue
        wrong_questions.append({
            "question_number": item.get("question_number"),
            "question": _plain_math(item.get("question"), 900),
            "knowledge_point": _plain_math(item.get("knowledge_point"), 100),
            "student_answer": _answer_for_parent(item.get("student_answer"), 400),
            "standard_answer": _answer_for_parent(item.get("standard_answer"), 400),
            "score": round(score, 2),
            "max_score": round(max_score, 2),
            "error_type": _plain_math(item.get("error_type"), 40),
            "analysis": _plain_math(item.get("analysis"), 900),
            "feedback": _plain_math(item.get("feedback"), 400),
        })
    wrong_questions.sort(key=lambda item: (item["score"] / item["max_score"] if item["max_score"] else 1))
    wrong_total = len(wrong_questions)
    partial_total = sum(
        1 for item in wrong_questions
        if _safe_float(item.get("score")) > 0
    )
    wrong_questions = wrong_questions[:4]

    score_source = "teacher" if paper.declared_student_score is not None else "ai"
    ai_total = paper.ai_total_score
    charts = {
        "score": _chart_score(value, maximum),
        "knowledge": _chart_knowledge(knowledge),
        "errors": _chart_errors(report.get("error_patterns") or []),
        "abilities": _chart_abilities(abilities),
    }
    return {
        "meta": {
            "student_name": student_name,
            "grade": grade or "",
            "subject": _text(paper.subject, 30) or "数学",
            "title": _text(paper.title, 80) or "近期试卷",
            "archive_date": paper.exam_date or "",
            "archive_time": paper.exam_time or "",
            "report_id": paper.id,
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        },
        "score": {
            "value": round(value, 2),
            "max": round(maximum, 2),
            "percentage": percentage,
            "source": score_source,
            "ai_total": round(_safe_float(ai_total), 2) if ai_total is not None else None,
            "ai_max": round(_safe_float(paper.ai_max_score), 2) if paper.ai_max_score is not None else None,
            "difference": round(value - _safe_float(ai_total), 2) if ai_total is not None else 0.0,
            "level": report.get("score_level") or ("优秀" if percentage >= 85 else "良好" if percentage >= 70 else "合格" if percentage >= 60 else "待提升"),
        },
        "summary": {
            "question_count": len(results),
            "correct_count": sum(
                1 for item in results
                if item.get("is_correct")
                or (
                    _safe_float(item.get("max_score")) > 0
                    and _safe_float(item.get("score")) >= _safe_float(item.get("max_score")) - 0.01
                )
            ),
            "wrong_count": wrong_total,
            "partial_count": partial_total,
        },
        "headline": _plain_math(content.get("headline"), 400),
        "learning_profile": _plain_math(content.get("learning_profile"), 1600),
        "core_bottleneck": _plain_math(content.get("core_bottleneck"), 300),
        "strengths": [_plain_math(item, 500) for item in report.get("strengths") or []],
        "weaknesses": [
            {
                **item,
                "point": _plain_math(item.get("point"), 200),
                "evidence": _plain_math(item.get("evidence"), 700),
                "suggestion": _plain_math(item.get("suggestion"), 900),
            }
            for item in report.get("weaknesses") or []
            if isinstance(item, dict)
        ],
        "error_patterns": report.get("error_patterns") or [],
        "knowledge_points": knowledge,
        "question_types": question_types,
        "abilities": abilities,
        "typical_questions": wrong_questions,
        "lesson_plan": [
            {
                **item,
                "topic": _plain_math(item.get("topic"), 200),
                "goal": _plain_math(item.get("goal"), 600),
                "class_tasks": [_plain_math(task, 400) for task in item.get("class_tasks") or []],
                "homework": _plain_math(item.get("homework"), 600),
                "acceptance": _plain_math(item.get("acceptance"), 400),
            }
            for item in content.get("lesson_plan") or []
            if isinstance(item, dict)
        ],
        "parent_advice": [_plain_math(item, 600) for item in content.get("parent_advice") or []],
        "stage_goals": [_plain_math(item, 500) for item in content.get("stage_goals") or []],
        "parent_message": _plain_math(report.get("parent_message"), 1600),
        "risk_notes": [_plain_math(item, 500) for item in content.get("risk_notes") or []],
        "generated_by": content.get("generated_by") or "rules",
        "charts": charts,
    }


def parent_report_blocks(view: dict) -> list[dict]:
    meta = view.get("meta") or {}
    score = view.get("score") or {}
    summary = view.get("summary") or {}
    blocks: list[dict] = [
        {"type": "title", "title": "一、本次诊断结论", "style": "diagnosis"},
        {"type": "text", "style": "callout", "content": view.get("headline") or "本次试卷分析已完成。", "font_size": 11, "bold": True},
        {"type": "text", "content": "核心瓶颈：" + str(view.get("core_bottleneck") or "需要进一步观察"), "font_size": 10},
        {"type": "image", "data": (view.get("charts") or {}).get("score"), "width_inches": 4.6},
        {
            "type": "table",
            "style": "diagnosis",
            "widths": [0.25, 0.25, 0.25, 0.25],
            "rows": [
                ["得分", "得分率", "题目数", "完全正确"],
                [f"{score.get('value', 0):g}/{score.get('max', 0):g}", f"{score.get('percentage', 0):g}%", str(summary.get('question_count', 0)), str(summary.get('correct_count', 0))],
            ],
        },
        {"type": "text", "style": "meta", "content": f"归档：{meta.get('archive_date', '')} {meta.get('archive_time', '')} · 科目：{meta.get('subject', '')} · 报告编号：{meta.get('report_id', '')}", "font_size": 9},
        {"type": "title", "title": "二、学习画像", "style": "diagnosis"},
        {"type": "text", "content": view.get("learning_profile") or "", "font_size": 10},
        {"type": "title", "title": "三、数据看板", "style": "diagnosis"},
        {"type": "image", "data": (view.get("charts") or {}).get("knowledge"), "width_inches": 6.2},
        {"type": "image", "data": (view.get("charts") or {}).get("errors"), "width_inches": 5.8},
    ]
    sampled_abilities = [
        item for item in view.get("abilities") or []
        if isinstance(item, dict) and item.get("sample")
    ]
    if len(sampled_abilities) >= 4:
        blocks.append({"type": "image", "data": (view.get("charts") or {}).get("abilities"), "width_inches": 4.8})
    else:
        blocks.append({
            "type": "text",
            "style": "meta",
            "content": "本次试卷题型覆盖有限，六项能力暂不做雷达对比；以下用题型和知识点数据呈现。",
            "font_size": 9,
        })
    question_types = [item for item in view.get("question_types") or [] if isinstance(item, dict)]
    if question_types:
        rows = [["题型", "题数", "正确", "正确率"]]
        for item in question_types[:5]:
            rows.append([
                str(item.get("type") or "其他"),
                str(item.get("total") or 0),
                str(item.get("correct") or 0),
                f"{_safe_float(item.get('rate')):g}%",
            ])
        blocks.append({"type": "table", "style": "diagnosis", "widths": [0.36, 0.20, 0.20, 0.24], "rows": rows})

    strengths = [str(item) for item in view.get("strengths") or [] if str(item).strip()]
    if strengths:
        blocks.append({"type": "title", "title": "四、已经具备的优势", "style": "diagnosis"})
        blocks.append({"type": "text", "content": "\n".join(f"• {item}" for item in strengths[:4]), "font_size": 10})

    weaknesses = [item for item in view.get("weaknesses") or [] if isinstance(item, dict)]
    if weaknesses:
        blocks.append({"type": "title", "title": "五、当前需要关注", "style": "diagnosis"})
        rows = [["关注点", "证据", "建议"]]
        for item in weaknesses[:4]:
            rows.append([
                str(item.get("point") or ""),
                str(item.get("evidence") or "见逐题记录"),
                str(item.get("suggestion") or ""),
            ])
        blocks.append({"type": "table", "style": "diagnosis", "widths": [0.22, 0.38, 0.40], "rows": rows})

    typical = [item for item in view.get("typical_questions") or [] if isinstance(item, dict)]
    if typical:
        blocks.append({"type": "title", "title": "六、典型错题证据", "style": "diagnosis"})
        rows = [["题号", "知识点", "学生答案", "标准答案", "失分", "错因"]]
        for item in typical[:4]:
            rows.append([
                str(item.get("question_number") or ""),
                str(item.get("knowledge_point") or "未标注"),
                _answer_for_parent(item.get("student_answer") or "未作答", 80),
                _answer_for_parent(item.get("standard_answer") or "", 80),
                f"{item.get('score', 0):g}/{item.get('max_score', 0):g}",
                str(item.get("error_type") or "待复核"),
            ])
        blocks.append({"type": "table", "style": "diagnosis", "widths": [0.08, 0.22, 0.22, 0.22, 0.10, 0.16], "rows": rows})

    lesson_plan = [item for item in view.get("lesson_plan") or [] if isinstance(item, dict)]
    if lesson_plan:
        blocks.append({"type": "title", "title": "七、接下来 5 节课规划", "style": "diagnosis"})
        rows = [["节次", "主题", "课堂目标", "课堂任务", "课后任务", "验收标准"]]
        for item in lesson_plan[:5]:
            tasks = "；".join(str(task) for task in (item.get("class_tasks") or [])[:2])
            rows.append([
                f"第 {item.get('lesson')} 节",
                str(item.get("topic") or "待确定"),
                str(item.get("goal") or ""),
                tasks,
                str(item.get("homework") or ""),
                str(item.get("acceptance") or ""),
            ])
        blocks.append({
            "type": "table",
            "style": "diagnosis",
            "widths": [0.08, 0.16, 0.20, 0.24, 0.16, 0.16],
            "rows": rows,
        })
        blocks.append({"type": "text", "content": "每节课后按验收标准检查；未达标的内容在下一节开头用 10 分钟回炉。", "font_size": 9})

    advice = [str(item) for item in view.get("parent_advice") or [] if str(item).strip()]
    if advice:
        blocks.append({"type": "title", "title": "八、家庭配合建议", "style": "diagnosis"})
        blocks.append({"type": "text", "content": "\n".join(f"• {item}" for item in advice[:4]), "font_size": 10})
    goals = [str(item) for item in view.get("stage_goals") or [] if str(item).strip()]
    if goals:
        blocks.append({"type": "title", "title": "九、阶段目标", "style": "diagnosis"})
        blocks.append({"type": "text", "content": "\n".join(f"• {item}" for item in goals[:3]), "font_size": 10})
    if view.get("parent_message"):
        blocks.append({"type": "title", "title": "十、给家长的话", "style": "diagnosis"})
        blocks.append({"type": "text", "style": "callout", "content": str(view.get("parent_message")), "font_size": 10})
    risk_notes = [str(item).strip().lstrip("；;，,") for item in view.get("risk_notes") or [] if str(item).strip()]
    if risk_notes:
        blocks.append({"type": "text", "style": "meta", "content": "需要进一步观察：\n" + "\n".join(f"• {item}" for item in risk_notes[:3]), "font_size": 9})
    source_text = "教师登记得分 + AI 逐题批改" if (view.get("score") or {}).get("source") == "teacher" else "AI 逐题批改（按教师登记总分折算）"
    blocks.append({"type": "text", "style": "meta", "content": f"报告生成时间：{meta.get('generated_at', '')} · 数据来源：{source_text}", "font_size": 8})
    return blocks
