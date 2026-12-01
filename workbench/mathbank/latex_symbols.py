"""将 Unicode 数学符号转换为 XeLaTeX 可排版的 LaTeX 命令。

使用 ensuremath 兼容正文和公式场景。两条排版链路都需要 amssymb。
"""

from __future__ import annotations

import re

# 符号 → 替换文本。值是「纯 ASCII 文字」（`-`、`cm`、`I`…）时原样输出，
# 其余一律包进 `\ensuremath{}`：上标 `{}^{2}` 之类只有进数学模式才合法，
# 放错层会报 Missing $ inserted 让整份 PDF 编不出来。
_SYMBOLS: dict[str, str] = {
    # --- 几何关系 ---
    "⊥": r"\perp",
    "⟂": r"\perp",
    "∥": r"\parallel",
    "∠": r"\angle",
    "△": r"\triangle",
    "∆": r"\Delta",
    "⊿": r"\bigtriangleup",
    "≌": r"\cong",
    "≅": r"\cong",
    "∽": r"\backsim",
    "∼": r"\sim",
    "⊙": r"\odot",
    "☉": r"\odot",
    "□": r"\square",
    "▭": r"\square",
    "▱": r"\parallelogram",
    "●": r"\bullet",
    "○": r"\bigcirc",
    "☆": r"\bigstar",
    "★": r"\bigstar",
    "⋆": r"\star",
    # --- 推理 ---
    "∵": r"\because",
    "∴": r"\therefore",
    # --- 关系与运算 ---
    "≤": r"\leq",
    "≤": r"\leq",
    "≥": r"\geq",
    "⩽": r"\leqslant",
    "⩾": r"\geqslant",
    "≠": r"\neq",
    "≈": r"\approx",
    "≡": r"\equiv",
    "×": r"\times",
    "⨉": r"\times",
    "÷": r"\div",
    "±": r"\pm",
    "∓": r"\mp",
    "·": r"\cdot",
    "⋅": r"\cdot",
    "∙": r"\cdot",
    "・": r"\cdot",
    "∘": r"\circ",
    "−": "-",
    "﹣": "-",
    "―": "-",
    "√": r"\surd",
    "∞": r"\infty",
    "∅": r"\varnothing",
    "∈": r"\in",
    "∉": r"\notin",
    "∪": r"\cup",
    "∩": r"\cap",
    "⊂": r"\subset",
    "⊆": r"\subseteq",
    "⊕": r"\oplus",
    "♁": r"\oplus",
    "⊖": r"\ominus",
    "⊗": r"\otimes",
    "⨂": r"\bigotimes",
    "∶": ":",
    "∣": r"\mid",
    "→": r"\rightarrow",
    "←": r"\leftarrow",
    "↔": r"\leftrightarrow",
    "⇒": r"\Rightarrow",
    "⇔": r"\Leftrightarrow",
    "⋯": r"\cdots",
    "⏜": r"\frown",
    "⌢": r"\frown",
    "′": r"\prime",
    "″": r"\prime\prime",
    # --- 希腊字母（正文里写 α、β 很常见）---
    "α": r"\alpha",
    "β": r"\beta",
    "γ": r"\gamma",
    "δ": r"\delta",
    "ε": r"\varepsilon",
    "θ": r"\theta",
    "λ": r"\lambda",
    "μ": r"\mu",
    "π": r"\pi",
    "ρ": r"\rho",
    "σ": r"\sigma",
    "φ": r"\varphi",
    "ω": r"\omega",
    "Δ": r"\Delta",
    "Ω": r"\Omega",
    "ℎ": "h",
    "ℓ": r"\ell",
    # --- 上标 / 下标 / 度数 ---
    "°": r"{}^{\circ}",
    "゜": r"{}^{\circ}",
    "℃": r"{}^{\circ}\mathrm{C}",
    "²": r"{}^{2}",
    "³": r"{}^{3}",
    "¹": r"{}^{1}",
    "⁴": r"{}^{4}",
    "⁵": r"{}^{5}",
    "ⁿ": r"{}^{n}",
    "⁺": r"{}^{+}",
    "⁻": r"{}^{-}",
    "₀": r"{}_{0}",
    "₁": r"{}_{1}",
    "₂": r"{}_{2}",
    "₃": r"{}_{3}",
    "₄": r"{}_{4}",
    "₅": r"{}_{5}",
    "₊": "+",
    "₋": "-",
    # 组合向量箭头本身先删掉：它总是跟在 `^{…}` 里（`$AD^{⃑}$`），
    # 由 _VECTOR_ARROW_RE 统一改写成 \overrightarrow{AD}；单独出现时删掉即可，
    # 绝不能变成 \overrightarrow{}（空参数会让整份 PDF 编不出来）。
    "\u20d1": "",
    "⃑": "",
    # --- 单位 / 编号用的 Unicode 变体：换 ASCII 最稳 ---
    "﹤": "<",
    "﹥": ">",
    "﹒": ".",
    "﹔": ";",
    "﹕": ":",
    "㎝": "cm",
    "㎏": "kg",
    "Ⅰ": "I",
    "Ⅱ": "II",
    "Ⅲ": "III",
    "Ⅳ": "IV",
    "Ⅴ": "V",
    "Ⅵ": "VI",
    "ⅰ": "i",
    "ⅱ": "ii",
    "ⅲ": "iii",
    "½": r"\frac{1}{2}",
    "═": "=",
    "┈": "",
    "↵": "",
    # 与公式侧同一组全角标点：正文里这些字符 CJK 字体有字形，但混进数学段
    # 或 	extit{} 参数时仍会缺字，统一换成半角更稳。
    "＊": "*",
    "﹪": r"\%",
    "｡": ".",
    "､": "、",
    "－": "-",
    "～": r"\sim",
    "‍": "",
}

# 只在公式内部才需要替换的符号：① 这类带圈数字在 CJK 字体里有字形（正文正常），
# 但进了 `$…$` 就交给数学字体，会报 "There is no ① in font latinmodern-math"。
_MATH_ONLY_SYMBOLS: dict[str, str] = {}

# 全角标点与全角运算符：题库里 OCR 出来的公式常常写成 `$（x+1）$`、`$x，y$`、
# `$a＋b$`，数学字体里没有这些字形（报 Missing character → 豆腐块）。换成
# 半角等价字符，印刷结果几乎一样，也不会再缺字形。
_FULLWIDTH_IN_MATH: dict[str, str] = {
    "０": "0", "１": "1", "２": "2", "３": "3", "４": "4",
    "５": "5", "６": "6", "７": "7", "８": "8", "９": "9",
    "＋": "+", "－": "-", "＝": "=", "＜": "<", "＞": ">",
    "（": "(", "）": ")", "［": "[", "］": "]", "｛": r"\{", "｝": r"\}",
    "，": ",", "；": ";", "：": ":", "。": ".", "．": ".",
    "％": r"\%", "＿": r"\_", "～": r"\sim", "／": "/", "｜": "|",
    "※": "", "•": r"\cdot", "·": r"\cdot", "’": "'",
    "　": " ",
    # 中文标点写进了公式（`$x，y$`、`$A、B$`、`$（如图）$`）：数学字体没有，
    # 换半角。顿号、书名号没有半角对应，用空格/引号代替，至少不缺字形。
    "、": ",", "。": ".", "【": "[", "】": "]", "《": "\langle ",
    "》": "\rangle ", "！": "!", "？": "?", "；": ";", "：": ":",
    "〔": "[", "〕": "]", "､": ",",
    "“": "``", "”": "''", "…": r"\ldots", "—": "-", "–": "-",
    "∕": "/", "﹨": "\\backslash",
    "○": r"\bigcirc", "§": r"\S", "〓": "=",
    # Ａ－Ｚ ａ－ｚ 的全角形态（OCR 常见）
    **{chr(0xFF21 + index): chr(ord("A") + index) for index in range(26)},
    **{chr(0xFF41 + index): chr(ord("a") + index) for index in range(26)},
}

# 这些字符在**正文和公式里都**没有字形（西里尔字母冒充的 P/O、全角括号编号、
# 零宽字符、UTF-8 乱码残骸……），两条路径都要换掉/删掉。
_ALWAYS_SYMBOLS: dict[str, str] = {
    "\u2000": " ", "\u2001": " ", "\u2002": " ", "\u2003": " ",
    "\u2004": " ", "\u2005": " ", "\u2006": " ", "\u2009": " ",
    "\u200a": " ", "\u200b": "", "\u200c": "", "\u200d": "",
    "\u2061": "", "\ufeff": "", "\ufffd": "",
    "∗": r"\ast", "˙": r"\dot{}", "Θ": r"\Theta",
    "Р": "P", "О": "O", "º": r"{}^{\circ}", "ā": r"\bar{a}",
    "⑴": "(1)", "⑵": "(2)", "⑶": "(3)", "⑷": "(4)", "⑸": "(5)",
    "ⓝ": "n",
    # 中文排版里的双引号变体与其它罕见标点：Fandol / Noto 都没有字形
    "〞": "\"", "〝": "\"", "｠": "》", "｟": "《",
}

_MATH_SPAN_RE = re.compile(
    r"(?<!\\)\$\$[\s\S]*?(?<!\\)\$\$" r"|(?<!\\)\$(?:[^$\\]|\\.)*?(?<!\\)\$"
)

_SYMBOL_PATTERN = re.compile("[" + "".join(re.escape(char) for char in _SYMBOLS) + "]")
_MATH_SYMBOL_PATTERN = re.compile(
    "[" + "".join(re.escape(char) for char in {**_SYMBOLS, **_MATH_ONLY_SYMBOLS}) + "]"
)
_CIRCLED_PATTERN = re.compile(
    "[" + "".join(re.escape(char) for char in _MATH_ONLY_SYMBOLS) + "]"
) if _MATH_ONLY_SYMBOLS else re.compile("(?!)")
_FULLWIDTH_IN_MATH_PATTERN = re.compile(
    "[" + "".join(re.escape(char) for char in _FULLWIDTH_IN_MATH) + "]"
)
_ALWAYS_PATTERN = re.compile("[" + "".join(re.escape(char) for char in _ALWAYS_SYMBOLS) + "]")

# Normalize combining vector arrows.
_VECTOR_ARROW_RE = re.compile(r"\{?([A-Za-z]{1,4})\}?\s*\^\{\s*[\u20d1\u20d3]\s*\}")


_CONTROL_WORD_ONLY_RE = re.compile(r"^\\[A-Za-z]+$")


_CONTROL_WORD_RE = re.compile(r"\\[A-Za-z]+")


def _terminate_commands(value: str) -> str:
    """命令后面紧跟字母会粘成一个未定义命令（`\\prime\\primeY`、`\\angleX`）。

    只在这些位置补空格；已经跟非字母（`}`、`\`、空格、数字）的地方不动。
    """

    if not value or "\\" not in value:
        return value
    out: list[str] = []
    cursor = 0
    for match in _CONTROL_WORD_RE.finditer(value):
        out.append(value[cursor : match.start()])
        command = match.group(0)
        out.append(command)
        following = value[match.end() : match.end() + 1]
        if following and following.isalpha():
            out.append(" ")
        cursor = match.end()
    out.append(value[cursor:])
    return "".join(out)


def _terminate(char: str, in_math: bool = True) -> str:
    """取替换文本，纯控制词补一个空格（`$a∗b$` → `a\\ast b`，不是 `\\astb`）。

    正文（`in_math=False`）里 `\\ast` 这类命令必须包进 `\\ensuremath`，否则
    TeX 会报 Missing $ inserted，整份 PDF 编不出来。
    """

    if char in _FULLWIDTH_IN_MATH:
        value = _FULLWIDTH_IN_MATH[char]
    elif char in _ALWAYS_SYMBOLS:
        # 空串是合法替换（零宽字符、乱码残骸要直接删掉），不能用 `or` 兜底。
        value = _ALWAYS_SYMBOLS[char]
    else:
        value = char
    value = _terminate_commands(value)
    # 结尾是控制词时也要断开：`\prime\prime` 后面接字母就粘成 `\prime\primeY`。
    if re.search(r"\\[A-Za-z]+$", value):
        value += " "
    # 正文里凡是「含命令 / 上下标」的替换都必须进数学模式（`{}^\circ`、`\ast`），
    # 否则 TeX 报 Missing $ inserted；纯 ASCII（`P`、`(1)`、空格）保持原样。
    if not in_math and ("\\" in value or "^" in value or "_" in value):
        return r"\ensuremath{" + value + "}"
    return value


def _replacement_for(char: str) -> str:
    value = _SYMBOLS[char]
    # 不含命令、也不含上下标的替换结果在正文里直接印（`-`、`cm`、`I`、`P`）。
    if "\\" not in value and "^" not in value and "_" not in value:
        return value
    # `\cdot` / `\sim` 这类纯控制词后面必须断开：`X·Y` 会变成 `X\cdotY`，
    # TeX 把 `\cdotY` 当成一个未定义命令，整份 PDF 编不出来。
    value = _terminate_commands(value)
    if re.search(r"\\[A-Za-z]+$", value):
        value += " "
    return r"\ensuremath{" + value + "}"


def _replacer(match: re.Match) -> str:
    return _replacement_for(match.group(0))


def _convert(segment: str) -> str:
    """正文段：只换正文里有问题的符号。"""

    if not segment:
        return segment
    if "\u20d1" in segment or "⃑" in segment:
        segment = _VECTOR_ARROW_RE.sub(
            lambda match: r"\overrightarrow{" + match.group(1) + "}", segment
        )
    segment = _SYMBOL_PATTERN.sub(_replacer, segment)
    if _ALWAYS_PATTERN.search(segment):
        segment = _ALWAYS_PATTERN.sub(
            lambda match: _terminate(match.group(0), in_math=False), segment
        )
    return segment


def _convert_math(segment: str) -> str:
    """公式段：再多处理带圈数字与全角标点（数学字体里都没有字形）。"""

    if not segment:
        return segment
    converted = _convert(segment)
    if _FULLWIDTH_IN_MATH_PATTERN.search(converted):
        converted = _FULLWIDTH_IN_MATH_PATTERN.sub(
            lambda match: _terminate(match.group(0)), converted
        )
    if _CIRCLED_PATTERN.search(converted):
        converted = _CIRCLED_PATTERN.sub(
            lambda match: r"\textcircled{"
            + str(ord(match.group(0)) - 0x2460 + 1)
            + "}",
            converted,
        )
    return converted


def unicode_math_to_latex(text: str) -> str:
    """只换数学定界符之外的符号，`$…$` 原样保留。"""

    if not text:
        return text
    out: list[str] = []
    cursor = 0
    for match in _MATH_SPAN_RE.finditer(text):
        out.append(_convert(text[cursor : match.start()]))
        out.append(_convert_math(match.group(0)))
        cursor = match.end()
    out.append(_convert(text[cursor:]))
    return "".join(out)


def unicode_math_to_latex_in_math(text: str) -> str:
    """连公式内部也换，但 `\\text{…}` 这类「里面其实是正文」的分组保持原样。"""

    if not text:
        return text
    protected: list[str] = []

    def mask(match: re.Match) -> str:
        protected.append(match.group(0))
        return f"MATHBANKSYMTEXT{len(protected) - 1}X"

    masked = re.sub(
        r"\\(?:text|textrm|textnormal|textsf|texttt|mathrm|operatorname)\s*\{[^{}]*\}",
        mask,
        text,
    )
    # 这里不带「仅在公式内」的符号：`unicode_math_to_latex` 会把真正的
    # `$…$` 段单独交给 _convert_math 处理，而本函数处理的是公式以外的正文，
    # 正文里的 ① 交给 CJK 字体即可（数学字体才缺这个字形）。
    converted = _convert(masked)
    for index, value in enumerate(protected):
        converted = converted.replace(f"MATHBANKSYMTEXT{index}X", value)
    return converted


def normalize(text: str) -> str:
    """导出前的统一入口（公式内外都处理）。"""

    if not text:
        return text
    return unicode_math_to_latex(unicode_math_to_latex_in_math(text))


# ▱（平行四边形）在两套 TeX 里都没有现成字形，用 tikz 画一个斜方框。
PARALLELOGRAM_MACRO = (
    r"\providecommand{\parallelogram}{\ensuremath{\mathord{"
    r"\tikz[baseline=-0.6ex]{"
    r"\draw (0,0) -- (0.62em,0) -- (0.78em,0.5em) -- (0.16em,0.5em) -- cycle;"
    r"}}}}"
)


def preamble() -> str:
    r"""两条排版链路都要插进导言区的宏定义。

    exam-zh 没有 ``\blacklozenge``（只有 ``\mdlgblklozenge``），
    ``\parallelogram`` 两边都没有。统一用 ``\providecommand`` 兜底：
    已有的命令保持原样，只补缺的，不会覆盖 amssymb 的定义。
    """

    return "\n".join(
        [
            # 几何图形符号（▲ ◆ ▇ ▊ ■ ● ★ ○）保留原字符、交给 CJK 字体：
            # unicode-math（exam-zh）把 \blacktriangle 映射到 U+25B4、
            # \blacklozenge 映射到 U+29EB，而 Latin Modern Math 没有这两个字形。
            # CJKmath=true 让公式里的这些字符同样走 CJK 字体。
            '\\xeCJKDeclareCharClass{CJK}{"2460->"24FF, "25A0->"25FF, "2580->"259F, "2600->"26FF}',
            r"\xeCJKsetup{CJKmath=true}",
            PARALLELOGRAM_MACRO,
            r"\providecommand{\blacklozenge}{\ensuremath{\mdlgblklozenge}}",
            r"\providecommand{\lozenge}{\ensuremath{\mdlgwhtlozenge}}",
        ]
    )
