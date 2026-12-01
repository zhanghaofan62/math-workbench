"""Local layout primitives: selected from handout/src/handout/compose.py.
Adapted for a small in-memory question, without filesystem or database access.
"""
import math
import re


CHOICES_RE = re.compile(r"\\begin\{choices\}(.*?)\\end\{choices\}", re.S)


WORK_LINE_BOUNDS = {
    "review": (4, 8),        # 前课复习：短推演
    "concept_check": (0, 0),  # 辨析只说结论，不留白
    "example": (5, 12),      # 例题：跟着老师写完整过程
    "variant": (4, 10),      # 变式：独立完成，略少于例题
    "homework": (4, 8),
}


CJK_RE = re.compile(r"[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]")


MATH_NOISE_RE = re.compile(r"\$|\\[a-zA-Z]+|!\[[^\]]*\]\([^)]*\)|\*\*|__|`|#+|\{:?\}")


SUB_QUESTION_RE = re.compile(r"[（(]\s*([1-9])\s*[）)]")


def _measure_units(text: str) -> float:
    """粗略排版宽度：全角字算 1，拉丁字母、数字与公式符号算 0.55。"""
    cleaned = MATH_NOISE_RE.sub("", text or "")
    units = 0.0
    for char in cleaned:
        if char.isspace():
            continue
        units += 1.0 if CJK_RE.match(char) else 0.55
    return units


def _wrapped_lines(text: str, per_line: float = 32.0) -> int:
    """按答案自带换行切段，每段按行宽再折行，得到真实占用的书写行数。"""
    total = 0
    for raw in (text or "").split("\n"):
        line = raw.strip()
        if not line:
            continue
        total += max(1, math.ceil(_measure_units(line) / per_line))
    return total


BLANK_RE = re.compile(r"\\fillin|＿{2,}|_{3,}")


def _has_blank(content: str) -> bool:
    return bool(BLANK_RE.search(content or ""))


def _blank_count(content: str) -> int:
    return max(1, len(BLANK_RE.findall(content or "")))


def _answer_text(question) -> str:
    return question.answer


def estimate_work_lines(question, step_key: str = "example") -> int:
    """估算学生版作答留白行数：选择题 0 行，填空题 2~6 行，解答题按答案长度给。"""
    low, high = WORK_LINE_BOUNDS.get(step_key, (4, 12))
    if high == 0:
        return 0
    question_type = (getattr(question, "question_type", "") or "").lower()
    content = question.content or ""
    if question_type == "single_choice" or "\\begin{choices}" in content:
        return 0
    lines = _wrapped_lines(question.explanation or question.answer)
    # 题型只是先验：标了「填空」但题干没有横线、答案又是一整段过程的，按解答题留白
    if question_type == "fill_in_blank" and _has_blank(content):
        # 填空题只需要把结果写到横线上：按【答案】长度给，一个空 2~3 行，多空逐空加行
        answer_lines = _wrapped_lines(_answer_text(question))
        return max(2, min(6, answer_lines + 1 + (_blank_count(content) - 1)))
    sub_questions = len(set(SUB_QUESTION_RE.findall(content)))
    space = lines + 2 + 2 * max(0, sub_questions - 1)
    return max(low, min(high, space))


def expand_choices(text: str) -> str:
    """题库排版约定 → 讲义可读文本：choices 环境展开成选项行，\\fillin 变成填空横线。"""
    if not text:
        return text
    if "\\fillin" in text:
        text = re.sub(r"\\fillin(\{[^}]*\})?", "＿＿＿＿", text)
    if "\\begin{choices}" not in text:
        return text

    def replace(match):
        items = [item.strip() for item in re.split(r"\\item\b", match.group(1)) if item.strip()]
        letters = "ABCDEFGH"
        lines = []
        for index, item in enumerate(items[:8]):
            item = re.sub(r"^[A-H][.．、]\s*", "", item)
            lines.append(f"{letters[index]}. {item}")
        return "\n".join(lines)

    return CHOICES_RE.sub(replace, text)


SUPERSCRIPTS = {"0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴", "5": "⁵",
                "6": "⁶", "7": "⁷", "8": "⁸", "9": "⁹", "n": "ⁿ"}


SUBSCRIPTS = {"0": "₀", "1": "₁", "2": "₂", "3": "₃", "4": "₄", "5": "₅",
              "6": "₆", "7": "₇", "8": "₈", "9": "₉"}


def plain_name(text: str) -> str:
    """知识点名里的裸 LaTeX（y = a(x - h)^{2} + k、a_{n}）转成可读文本。

    这些名字会出现在封面知识点行、导航表和标题里，不能直接当公式排版。
    """
    if not text:
        return ""
    out = re.sub(r"\^\{([^{}]{1,3})\}",
                 lambda m: "".join(SUPERSCRIPTS.get(ch, ch) for ch in m.group(1)), text)
    out = re.sub(r"\^([0-9n])\b", lambda m: SUPERSCRIPTS.get(m.group(1), m.group(1)), out)
    out = re.sub(r"_\{([^{}]{1,3})\}",
                 lambda m: "".join(SUBSCRIPTS.get(ch, ch) for ch in m.group(1)), out)
    out = out.replace("{", "").replace("}", "")
    return re.sub(r"\s{2,}", " ", out).strip()
