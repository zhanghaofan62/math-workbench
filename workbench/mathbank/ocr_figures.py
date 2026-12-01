"""Locate and crop the illustration region(s) of an uploaded question image.

The OCR model transcribes the stem reliably but only emits a
``[插图待补: 图N]`` placeholder for drawings, so the teacher used to take a
second screenshot of the figure by hand.  This module asks the same
multimodal model for normalized bounding boxes and crops the *original*
raster, which gives an exact figure without a TikZ redraw and without a
second upload.

The bounding boxes are advisory: the front end lets the teacher re-frame the
figure on the uploaded image when the automatic box is off.
"""

from __future__ import annotations

import base64
import json
import math
import re
from typing import Any

from PIL import Image

from mathbank.ai_http import post_chat_completion
from mathbank.ai_providers import (
    apply_bailian_thinking_policy,
    inject_reasoning_effort,
)
from mathbank.prompts import FIGURE_DETECTION_PROMPT

# One question photo rarely contains more than a handful of independent
# drawings.  Capping keeps a noisy model answer from producing dozens of
# crops and keeps the saved-question image list small.
MAX_FIGURES = 6

# Boxes smaller than this fraction of the whole image are almost always
# letter labels, punctuation or model noise, not a usable illustration.
_MIN_BOX_PERCENT = 2.0

_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.DOTALL)
_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)
_ARRAY_RE = re.compile(r"\[.*\]", re.DOTALL)
_PLACEHOLDER_RE = re.compile(r"\[插图待补\s*[:：]\s*图\s*\d*\s*\]")


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _box_numbers(box: Any) -> list[float] | None:
    """Read the four coordinates out of a model/manual box, or ``None``."""

    values: list[Any]
    if isinstance(box, dict):
        keys = ("ymin", "xmin", "ymax", "xmax")
        if all(key in box for key in keys):
            values = [box[key] for key in keys]
        else:
            values = [
                box.get("y1", box.get("top")),
                box.get("x1", box.get("left")),
                box.get("y2", box.get("bottom")),
                box.get("x2", box.get("right")),
            ]
    elif isinstance(box, (list, tuple)) and len(box) == 4:
        values = list(box)
    else:
        return None

    numbers = [_finite(value) for value in values]
    if any(number is None for number in numbers):
        return None
    return numbers  # type: ignore[return-value]


def _validated_box(
    ymin: float,
    xmin: float,
    ymax: float,
    xmax: float,
) -> dict | None:
    ymin, ymax = sorted((ymin, ymax))
    xmin, xmax = sorted((xmin, xmax))
    if not (
        0 <= xmin < xmax <= 100
        and 0 <= ymin < ymax <= 100
    ):
        return None
    if (xmax - xmin) < _MIN_BOX_PERCENT or (ymax - ymin) < _MIN_BOX_PERCENT:
        return None
    return {
        "ymin": round(ymin, 2),
        "xmin": round(xmin, 2),
        "ymax": round(ymax, 2),
        "xmax": round(xmax, 2),
    }


def normalize_figure_box(box: Any) -> dict | None:
    """Return a validated ``{ymin,xmin,ymax,xmax}`` box in 0-100 percent.

    Accepts the model's dict form or ``[x1, y1, x2, y2]`` (the manual
    cropper's form).  Qwen-VL often grounds on a 0-1000 grid even when the
    prompt asks for 0-100; a per-box answer that only contains small numbers
    cannot be told apart from a genuine 0-100 box, so ``parse_figure_boxes``
    decides the scale for the whole answer and calls this helper after
    normalizing.  The single-box path keeps the historical 0-100 contract.
    """

    numbers = _box_numbers(box)
    if numbers is None:
        return None
    if isinstance(box, (list, tuple)):
        xmin, ymin, xmax, ymax = numbers
    else:
        ymin, xmin, ymax, xmax = numbers
    return _validated_box(ymin, xmin, ymax, xmax)


def _box_iou(left: dict, right: dict) -> float:
    x1 = max(left["xmin"], right["xmin"])
    y1 = max(left["ymin"], right["ymin"])
    x2 = min(left["xmax"], right["xmax"])
    y2 = min(left["ymax"], right["ymax"])
    if x2 <= x1 or y2 <= y1:
        return 0.0
    intersection = (x2 - x1) * (y2 - y1)
    left_area = (left["xmax"] - left["xmin"]) * (left["ymax"] - left["ymin"])
    right_area = (right["xmax"] - right["xmin"]) * (right["ymax"] - right["ymin"])
    union = left_area + right_area - intersection
    return intersection / union if union > 0 else 0.0


def _reading_order(box: dict) -> tuple[float, float]:
    # Group figures that sit on the same visual row (side-by-side subfigures)
    # before ordering left to right.
    return (round(box["ymin"] / 12) * 12, box["xmin"])


def parse_figure_boxes(raw: str) -> list[dict]:
    """Parse one model answer into de-duplicated boxes in reading order."""

    text = str(raw or "").strip()
    if not text:
        return []
    fence = _FENCE_RE.search(text)
    if fence:
        text = fence.group(1).strip()

    payload: Any = None
    for pattern in (_OBJECT_RE, _ARRAY_RE):
        match = pattern.search(text)
        if not match:
            continue
        try:
            payload = json.loads(match.group(0))
            break
        except ValueError:
            continue
    if payload is None:
        return []

    if isinstance(payload, dict):
        items = payload.get("figures") or payload.get("boxes") or []
    elif isinstance(payload, list):
        items = payload
    else:
        return []
    if not isinstance(items, list):
        return []

    raw_boxes = []
    for item in items:
        numbers = _box_numbers(item)
        if numbers is not None:
            raw_boxes.append((item, numbers))

    # Qwen-VL grounds on a 0-1000 grid even when the prompt asks for 0-100.
    # Decide the scale once for the whole answer: a single 0-100 box whose
    # numbers all happen to be small would otherwise be misread as 0-1000.
    divide_by_ten = any(
        abs(value) > 100
        for _item, numbers in raw_boxes
        for value in numbers
    )

    boxes: list[dict] = []
    for item, numbers in raw_boxes:
        if divide_by_ten:
            numbers = [value / 10.0 for value in numbers]
        if isinstance(item, (list, tuple)):
            xmin, ymin, xmax, ymax = numbers
        else:
            ymin, xmin, ymax, xmax = numbers
        box = _validated_box(ymin, xmin, ymax, xmax)
        if box is None:
            continue
        if any(_box_iou(box, existing) >= 0.9 for existing in boxes):
            continue
        boxes.append(box)

    boxes.sort(key=_reading_order)
    return boxes[:MAX_FIGURES]


def detect_figure_boxes(
    image_path: str,
    provider,
    *,
    timeout: float = 60,
    model_name: str | None = None,
) -> list[dict]:
    """Ask the multimodal provider where the drawings are.

    Any provider/transport failure is logged and treated as "no figure
    detected": figure extraction is an enhancement, it must never fail the
    OCR request itself.
    """

    try:
        with open(image_path, "rb") as image_file:
            encoded = base64.b64encode(image_file.read()).decode("utf-8")
    except Exception as exc:  # pragma: no cover - defensive
        print(f"[OCR Figures] 读取图片失败，跳过自动配图: {exc}")
        return []

    resolved_model = str(model_name or provider.model_name or "").strip()
    print(
        f"[OCR Figures] 正在向 {provider.provider_label} 请求配图定位: "
        f"{image_path} (模型: {resolved_model})..."
    )
    payload = {
        "model": resolved_model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": FIGURE_DETECTION_PROMPT},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/png;base64,{encoded}"
                        },
                    },
                ],
            }
        ],
        "stream": False,
    }

    try:
        payload = inject_reasoning_effort(
            payload,
            getattr(provider, "reasoning_effort", None),
        )
        payload = apply_bailian_thinking_policy(
            payload,
            provider_code=getattr(provider, "provider_code", ""),
            model_name=resolved_model,
            task="ocr",
        )
        # Chat POSTs are not idempotent and a read timeout may happen after
        # the provider billed the request; never retry the same image.
        response = post_chat_completion(
            provider,
            payload,
            timeout=timeout,
            check_status=False,
        )
        if response.status_code != 200:
            print(
                f"[OCR Figures] {provider.provider_label} 配图定位失败: "
                f"HTTP {response.status_code}"
            )
            return []
        data = response.json()
        choices = data.get("choices") or []
        if not choices:
            return []
        content = choices[0].get("message", {}).get("content", "")
        boxes = parse_figure_boxes(content)
        print(f"[OCR Figures] 配图定位完成: 命中 {len(boxes)} 个区域")
        return boxes
    except Exception as exc:
        print(f"[OCR Figures] 配图定位异常，按未检测到处理: {exc}")
        return []


def crop_figure(
    image: Image.Image,
    box: dict,
    *,
    padding_percent: float = 2.0,
    padding_x_percent: float | None = None,
    extra_bottom_percent: float = 0.0,
) -> Image.Image:
    """Crop one normalized box out of the uploaded image.

    ``padding_percent`` is added on the top/left/right sides (as a percentage
    of the whole image) so a slightly tight model box does not cut a vertex
    or a label.  ``padding_x_percent`` can widen the left/right margin — the
    model often leaves the far-left point label (A) outside its box.
    ``extra_bottom_percent`` adds more room below, where geometry point
    labels (A、B、C) and the small "图N" caption usually sit.
    """

    normalized = normalize_figure_box(box)
    if normalized is None:
        raise ValueError("配图区域太小或坐标不合法。")

    width, height = image.size
    if width <= 0 or height <= 0:
        raise ValueError("原图为空，无法截取配图。")

    padding = max(0.0, float(padding_percent))
    x_padding = padding if padding_x_percent is None else max(0.0, float(padding_x_percent))
    bottom_padding = padding + max(0.0, float(extra_bottom_percent))
    xmin = max(0.0, normalized["xmin"] - x_padding)
    ymin = max(0.0, normalized["ymin"] - padding)
    xmax = min(100.0, normalized["xmax"] + x_padding)
    ymax = min(100.0, normalized["ymax"] + bottom_padding)

    left = int(math.floor(xmin / 100.0 * width))
    top = int(math.floor(ymin / 100.0 * height))
    right = int(math.ceil(xmax / 100.0 * width))
    bottom = int(math.ceil(ymax / 100.0 * height))

    left = max(0, min(left, width - 1))
    top = max(0, min(top, height - 1))
    right = max(left + 1, min(right, width))
    bottom = max(top + 1, min(bottom, height))

    if right - left < 24 or bottom - top < 24:
        raise ValueError("配图区域太小，请重新框选。")

    return image.crop((left, top, right, bottom))


def count_figure_placeholders(text: str) -> int:
    return len(_PLACEHOLDER_RE.findall(str(text or "")))


def attach_figure_markdown(text: str, figure_paths: list[str]) -> tuple[str, int, int]:
    """Replace ``[插图待补: 图N]`` markers with cropped figure images.

    Returns ``(updated_text, inserted, leftover)``.  Crops without a marker
    are appended at the end, which is where a single "如图" drawing usually
    belongs.  Markers without a crop are preserved so the teacher can see
    that one figure still has to be framed by hand.
    """

    source = str(text or "")
    paths = [str(path) for path in (figure_paths or []) if str(path).strip()]
    inserted = 0

    def replace(match: re.Match) -> str:
        nonlocal inserted
        if inserted >= len(paths):
            return match.group(0)
        path = paths[inserted]
        inserted += 1
        return f"![题目配图]({path})"

    updated = _PLACEHOLDER_RE.sub(replace, source)
    remaining = paths[inserted:]
    if remaining:
        suffix = "".join(f"\n\n![题目配图]({path})\n" for path in remaining)
        updated = updated.rstrip() + suffix
        inserted += len(remaining)
    return updated, inserted, count_figure_placeholders(updated)