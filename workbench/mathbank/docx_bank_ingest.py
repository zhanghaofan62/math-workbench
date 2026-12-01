# -*- coding: utf-8 -*-
"""学科网 Word 题目 → 题库录入草稿（纯转换，不写库）。

老师为了给某个知识点补题，会去学科网按知识点搜题、导出 Word。这个模块把
``handout_docx`` 切出来的题转成**题库入库草稿**：题干、答案（题库认的
「【答案】/【分析】/【详解】」标记）、题型、五档难度、配图、以及它在
打磨单元里该落在哪一段（概念辨析 / 例题 / 变式）。

写库由 ``main`` 里的接口负责（它才有查重、知识点、指纹与导出的那套服务）；
这里只保证「这份 Word 的题长成题库要的样子」可单测。
"""

from __future__ import annotations

import re

from mathbank.choice_format import extract_four_inline_options

LEVELS = ("level_1", "level_2", "level_3", "level_4", "level_5")
LEVEL_NAMES = {"level_1": "容易", "level_2": "较易", "level_3": "中等",
               "level_4": "较难", "level_5": "难"}
DIFFICULTY_ALIASES = {
    "容易": "level_1", "易": "level_1", "基础": "level_1", "简单": "level_1",
    "较易": "level_2", "中易": "level_2",
    "中等": "level_3", "中": "level_3", "中档": "level_3",
    "较难": "level_4", "中难": "level_4", "提高": "level_4",
    "难": "level_5", "困难": "level_5", "拔高": "level_5", "压轴": "level_5",
}
# 填空只认真正的横线；「（　）」是选择题的答题括号，不算填空
BLANK_RE = re.compile(r"\\fillin|＿{2,}|_{3,}")
CHOICES_ENV_RE = re.compile(r"\\begin\{choices\}", re.S)
# 「（　）」这种答题空位：选择题靠它、填空题也常写
EMPTY_SLOT_RE = re.compile(r"（\s*）|\(\s*\)")


OPTION_PREFIX_RE = re.compile(r"^[A-DＡ-Ｄ][.．、]\s*")


def choices_env(options: list[str]) -> str:
    """四个选项 → 题库标准的 ``choices`` 环境（去掉原文的 A．B．前缀）。"""
    lines = []
    for item in options:
        cleaned = OPTION_PREFIX_RE.sub("", str(item)).strip()
        lines.append("\\item " + cleaned)
    return "\\begin{choices}\n" + "\n".join(lines) + "\n\\end{choices}"


def normalize_options(content: str) -> tuple[str, str, bool]:
    """把题干里的四个选项整理成 ``choices`` 环境。

    返回 ``(题干, 题型, 是否选项被重排)``。学科网的 Word 有两种写法：题干末尾
    一个「（　）」再跟四行 A．B．C．D，或者四个选项挤在同一行；两种都交给
    ``extract_four_inline_options`` 判断，判断不了就原样保留，让老师在预览里改。
    """
    text = str(content or "").strip()
    if not text:
        return "", "", False
    if CHOICES_ENV_RE.search(text):
        return text, "single_choice", False
    parsed = extract_four_inline_options(text)
    if parsed is None:
        return text, "", False
    stem, options = parsed
    if len(options) != 4:
        return text, "", False
    return f"{stem.strip()}\n\n{choices_env(options)}", "single_choice", True


def guess_question_type(content: str, question_type: str = "") -> str:
    """判题型：有选项 → 单选；有填空横线 → 填空；其余按解答题。"""
    if question_type in {"single_choice", "fill_in_blank", "detailed_answer"}:
        return question_type
    text = str(content or "")
    if CHOICES_ENV_RE.search(text):
        return "single_choice"
    if BLANK_RE.search(text) and len(EMPTY_SLOT_RE.findall(text)) <= 3:
        return "fill_in_blank"
    if EMPTY_SLOT_RE.search(text):
        # 「（　）」多半是选择题的答题括号，选项没被识别出来：仍按选择题，
        # 让老师在预览里补选项，比错误地当解答题好。
        return "single_choice"
    return "detailed_answer"


def difficulty_from_hint(hint: str) -> tuple[str, bool]:
    """原文【难度】提示 → 五档；没有提示就按中等（并标明是猜的）。"""
    text = re.sub(r"\s+", "", str(hint or ""))
    if text:
        for name, level in DIFFICULTY_ALIASES.items():
            if name in text:
                return level, False
    return "level_3", not bool(text)


def answer_markdown(answer: str, analysis: str) -> str:
    """题库的答案解析格式：``【答案】…【详解】…``（空的部分不写）。"""
    parts = []
    answer = str(answer or "").strip()
    analysis = str(analysis or "").strip()
    if answer:
        parts.append("【答案】" + answer)
    if analysis:
        parts.append("【详解】" + analysis)
    return "\n\n".join(parts)


def step_for_label(label: str, *, is_first: bool) -> str:
    """这份题在打磨单元里落在哪一段：概念辨析 / 例题 / 变式。"""
    text = str(label or "").strip()
    if any(word in text for word in ("辨析", "判断", "概念")):
        return "concept_check"
    if "例" in text:
        return "example"
    if any(word in text for word in ("变式", "练习", "巩固", "拓展", "训练", "作业")):
        return "variant"
    return "example" if is_first else "variant"


def draft_item(question: dict, *, index: int, first: bool) -> dict:
    """``handout_docx`` 的一题 → 题库入库草稿。"""
    raw_stem = str(question.get("stem") or "").strip()
    stem, normalized_type, options_moved = normalize_options(raw_stem)
    question_type = guess_question_type(stem, normalized_type)
    difficulty, guessed = difficulty_from_hint(question.get("difficulty_hint") or "")
    images = [path for path in (question.get("images") or [])
              if str(path).startswith("/static/uploads/")]
    if not images:
        images = re.findall(r"!\[[^\]]*\]\((/static/uploads/[^)]+)\)", stem)
    label = str(question.get("label") or "").strip() or f"第{index}题"
    warnings = []
    if not stem.strip():
        warnings.append("没有题干")
    if options_moved:
        warnings.append("四个选项已整理成选择题格式")
    if guessed:
        warnings.append("原文没有【难度】，暂按「中等」")
    return {
        "label": label,
        "content": stem,
        "answer_markdown": answer_markdown(question.get("answer"), question.get("analysis")),
        "question_type": question_type,
        "difficulty": difficulty,
        "difficulty_guessed": guessed,
        "images": list(dict.fromkeys(images)),
        "step": step_for_label(label, is_first=first),
        "warnings": warnings,
    }


def drafts_from_sections(sections: list) -> list:
    """把 ``parse_docx`` 的 sections 摊平成题库草稿列表（保留原顺序）。"""
    items = []
    for section in sections or []:
        for question in (section or {}).get("questions") or []:
            items.append(draft_item(question, index=len(items) + 1,
                                    first=not any(i["step"] != "concept_check" for i in items)))
    return items


def unit_steps(items: list) -> dict:
    """草稿列表 → 打磨单元的分段计数（概念辨析 / 例题 / 变式）。"""
    counts = {"concept_check": 0, "example": 0, "variant": 0}
    for item in items:
        step = item.get("step") or "variant"
        counts[step if step in counts else "variant"] += 1
    return counts
