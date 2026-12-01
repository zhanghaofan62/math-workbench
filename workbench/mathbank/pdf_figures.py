"""讲义扫描页的「补图」：用版面分析找回 OCR 没有给出坐标的图形。

为什么需要它：8B 级别的视觉模型能照抄讲义文字和公式，但几乎不遵守
「在公式/图形位置输出 `[[MATHBANK_PDF_IMAGE:...]]` 坐标标记」这类复合指令，
结果是整份讲义只有 2–8 张图被绑定，大量「如图」题没有配图。

单独问「这页有哪几幅图形、框在哪」时，同一个模型是能给出可靠结果的——前提是
**明确告诉它图片的像素尺寸**，让它按像素输出，再由服务端确定性地换算成百分比。
本模块只做这一件事：定位 + 换算 + 校验，不写库、不猜题的归属（归属交给调用方，
按项目规则「归属不明一律保留待核」处理）。
"""

from __future__ import annotations

import json
import re
from typing import Any, Iterable

from PIL import Image


FIGURE_PROMPT_TEMPLATE = (
    "你是版面分析器。图片尺寸是 {width}x{height} 像素。"
    "请找出每一幅**独立的图形**：几何图、函数图象、统计图，以及由若干小图组成的选项图片组"
    "（A/B/C/D 每组各算一幅）。不要把文字、公式行、表格线、页眉页脚、Logo 当作图形。"
    "只输出 JSON 数组，每项为 {{\"label\": \"简短说明\", \"box\": [x0, y0, x1, y1]}}，"
    "坐标使用**本图片的像素坐标**（左上角为 0,0，x 向右、y 向下）。"
    "不要输出任何解释、不要用 Markdown 代码块；没有图形就输出 []。"
)

# OCR 文本里出现这些词，就说明这页「应该」有图。
FIGURE_REFERENCE_RE = re.compile(r"(如图|图中|上图|下图|如图所示|如右图|如左图|示的图)")


def image_size(path: str) -> tuple[int, int]:
    with Image.open(path) as handle:
        return int(handle.size[0]), int(handle.size[1])


def build_figure_prompt(width: int, height: int) -> str:
    return FIGURE_PROMPT_TEMPLATE.format(width=width, height=height)


def parse_figure_boxes(raw_text: str) -> list[dict[str, Any]]:
    """从模型输出里取出 JSON 数组；容忍代码块包裹与前后解释文字。"""

    text = str(raw_text or "").strip()
    if not text:
        return []
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    start = text.find("[")
    end = text.rfind("]")
    if start < 0 or end <= start:
        return []
    try:
        payload = json.loads(text[start:end + 1])
    except ValueError:
        return []
    if not isinstance(payload, list):
        return []
    boxes: list[dict[str, Any]] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        box = item.get("box")
        if not isinstance(box, (list, tuple)) or len(box) != 4:
            continue
        try:
            values = [float(value) for value in box]
        except (TypeError, ValueError):
            continue
        boxes.append({"label": str(item.get("label") or "")[:60], "box": values})
    return boxes


def pixel_box_to_percent(
    box: Iterable[float],
    width: int,
    height: int,
    *,
    min_side_ratio: float = 0.02,
    max_area_ratio: float = 0.4,
) -> tuple[float, float, float, float] | None:
    """像素框 → 0–100 百分比框（ymin, xmin, ymax, xmax）。

    越界、零面积、过小的框一律丢弃：宁可少一张图，也不要把整页或一条线
    当成配图塞给题目。
    """

    try:
        x0, y0, x1, y1 = [float(value) for value in box]
    except (TypeError, ValueError):
        return None
    if width <= 0 or height <= 0:
        return None
    x0, x1 = sorted((x0, x1))
    y0, y1 = sorted((y0, y1))
    x0 = max(0.0, min(float(width), x0))
    x1 = max(0.0, min(float(width), x1))
    y0 = max(0.0, min(float(height), y0))
    y1 = max(0.0, min(float(height), y1))
    if x1 - x0 < width * min_side_ratio or y1 - y0 < height * min_side_ratio:
        return None
    # 大片区域往往是把题干、答案、水印刷进了框里；只保留"像一张图"的框。
    if ((x1 - x0) * (y1 - y0)) / (width * height) >= max_area_ratio:
        return None
    return (
        y0 * 100.0 / height,
        x0 * 100.0 / width,
        y1 * 100.0 / height,
        x1 * 100.0 / width,
    )


def page_needs_figures(text: str, has_marker: bool = False) -> bool:
    """这页需不需要补图：提到图、且 OCR 没给坐标标记。"""

    if has_marker:
        return False
    return bool(FIGURE_REFERENCE_RE.search(str(text or "")))