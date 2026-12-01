# -*- coding: utf-8 -*-
"""作业作答照片 → 题号：多模态识别 + 覆盖核对（纯逻辑，不写库）。

老师 2026-11-19 的要求：模块七学生端不再一页一页上传，而是一次把最多 15 张
照片一起传上来。照片顺序可能是乱的（第 1 张拍第 1 题、第 2 张拍第 4、5 题、
第 3 张又回到第 2、3 题），也可能漏拍（第 7、8 题整页没拍）。因此上传后必须
先用多模态模型逐张认「这张照片里出现了哪几道题」，再用**确定性规则**核对覆盖：

* ``covered``  —— 拍到的题号；
* ``missing``  —— 一张照片里都没出现的题号（漏题）；
* ``duplicates`` —— 同一道题出现在多张照片里；
* ``unmatched`` —— 一张都没认出题号的照片（标给老师人工核对）。

多模态调用刻意一张照片一次请求：实测（Qwen3-VL-8B，见
docs/specs 与 PROJECT.md 记录）把多张照片塞进同一次请求时，模型会把照片编号
和张数搞混（4 张照片里第 3、4 张的题号被互相挪位），而单张请求连续 4 张全对、
单张约 1.3–2 秒。15 张按 4 路并发约 8 秒，比一次请求更准也更容易兜底。

本模块只做纯逻辑（提示词、解析、覆盖核对）和一次多模态 HTTP 调用；落盘、写库与
状态机在 ``mathbank/written_homework.py``。
"""

from __future__ import annotations

import base64
import dataclasses
import os
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Iterable, Sequence

from PIL import Image

from mathbank.ai_http import post_chat_completion
from mathbank.ai_json import parse_ai_json

# 老师明确要求：一次最多 15 张
MAX_PHOTOS = 15
# 交给识别用的副本：最长边 1400（整页作业纸在这个尺寸下题号和题干都清楚），
# 单张约 40–100KB，15 张也不会把请求撑爆。
MATCH_IMAGE_MAX_SIDE = 1400
MATCH_IMAGE_QUALITY = 82
# 并发识别路数：再多会被 SiliconFlow 限速，收益也不大
MATCH_WORKERS = 4
MATCH_TIMEOUT = 120

PROMPT_TEMPLATE = (
    "这是一位学生拍照上传的数学作业照片。作业纸上每道题左上角印有题号。\n"
    "本次核对 {total} 道题，只使用下列原卷题号，不要重新编号。"
    "下面是这些题的开头文字：\n"
    "{reference}\n\n"
    "请判断：这张照片里出现了哪几道题。\n"
    "- 优先看题号；题号被裁掉或看不清时用题干文字匹配，拿不准就不要写。\n"
    "- 照片里能看到该题题干或作答区的任何一部分，就算这道题出现了。\n"
    "- 一张照片可能包含多道题（例如把两页拍在一起）。\n"
    "- 不要凭空猜测；一道题都认不出来就返回空数组。\n"
    "- 只输出 JSON，不要解释，格式：{{\"questions\":[2,3]}}"
)

_IMAGE_MARKDOWN_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MATH_RE = re.compile(r"\$[^$]*\$")
_COMMAND_RE = re.compile(r"\\[a-zA-Z]+\*?")
_BRACES_RE = re.compile(r"[{}\\]")
_SPACE_RE = re.compile(r"\s+")


def plain_hint(content: str, limit: int = 60) -> str:
    """把题干压成一小段纯文字，供模型比对。

    只去 markdown 图片、``$…$`` 公式和 LaTeX 命令；保留数字和中文，这两样才是
    模型用来判断「这是第几题」的关键。宁可粗糙，也不能把数字抹掉。
    """

    text = str(content or "")
    text = _IMAGE_MARKDOWN_RE.sub(" ", text)
    text = _MATH_RE.sub(" ", text)
    text = _COMMAND_RE.sub(" ", text)
    text = _BRACES_RE.sub(" ", text)
    text = _SPACE_RE.sub(" ", text).strip()
    return text[: max(0, int(limit))]


def build_question_reference(questions: Iterable[dict]) -> list[dict]:
    """题目清单 → [{"number": 1, "hint": "…"}]（按题号升序去重）。"""

    by_number: dict[int, str] = {}
    for item in questions or []:
        try:
            number = int(item.get("number"))
        except (TypeError, ValueError, AttributeError):
            continue
        if number < 1 or number in by_number:
            continue
        by_number[number] = plain_hint(item.get("content"))
    return [{"number": number, "hint": by_number[number]} for number in sorted(by_number)]


def build_prompt(reference: Sequence[dict]) -> str:
    total = len(reference)
    lines = [
        f"第{int(item['number'])}题：{item.get('hint') or '（题干未提取）'}"
        for item in reference
    ]
    return PROMPT_TEMPLATE.format(total=total, reference="\n".join(lines))


def _coerce_numbers(value) -> list[int]:
    if isinstance(value, dict):
        # 模型偶尔给 {"1": true} / {"questions": {...}}
        value = list(value.keys()) if all(str(k).lstrip("-").isdigit() for k in value) else []
    if not isinstance(value, (list, tuple, set)):
        return []
    numbers: list[int] = []
    for item in value:
        if isinstance(item, bool):
            continue
        try:
            number = int(item)
        except (TypeError, ValueError):
            continue
        numbers.append(number)
    return numbers


def parse_questions(
    text: str, *, total: int = 0, allowed_numbers: Iterable[int] | None = None,
) -> list[int]:
    """解析模型题号；优先按原卷题号白名单，旧调用可传 1..total 的上限。"""

    raw = str(text or "")
    payload = None
    try:
        payload = parse_ai_json(raw)
    except Exception:  # noqa: BLE001 - 解析失败就退回空结果，由上层标人工核对
        payload = None
    if payload is None:
        # parse_ai_json 在极端情况下会抛错；再试一次最朴素的围栏剥离
        stripped = raw.strip()
        stripped = re.sub(r"^```[a-zA-Z]*\s*", "", stripped)
        stripped = re.sub(r"\s*```$", "", stripped)
        try:
            payload = parse_ai_json(stripped)
        except Exception:  # noqa: BLE001
            return []

    if isinstance(payload, dict):
        payload = (
            payload.get("questions")
            if "questions" in payload
            else payload.get("question_numbers")
            if "question_numbers" in payload
            else payload.get("numbers")
        )
    allowed = range(1, int(total) + 1) if allowed_numbers is None else set(allowed_numbers)
    return sorted({number for number in _coerce_numbers(payload) if number in allowed})


def resolve_provider(engine: str = "", model: str = ""):
    """识别用的多模态 provider。

    ``WRITTEN_MATCH_ENGINE`` / ``WRITTEN_MATCH_MODEL`` 可以覆盖默认的 OCR 引擎
    与模型（默认跟随 ``OCR_PREFER_ENGINE``，服务器上是 SiliconFlow Qwen3-VL）。
    """

    from mathbank.ai_providers import resolve_ocr_provider

    chosen_engine = (
        str(engine or "").strip()
        or str(os.getenv("WRITTEN_MATCH_ENGINE") or "").strip()
        or str(os.getenv("OCR_PREFER_ENGINE") or "").strip()
        or "siliconflow"
    )
    provider = resolve_ocr_provider(chosen_engine)
    wanted_model = str(model or "").strip() or str(os.getenv("WRITTEN_MATCH_MODEL") or "").strip()
    if wanted_model and wanted_model != provider.model_name:
        provider = dataclasses.replace(provider, model_name=wanted_model)
    return provider


def encode_match_image(path) -> str:
    """读一张已摆正的照片，压到识别尺寸并转 base64（JPEG）。"""

    with Image.open(path) as raw:
        image = raw.convert("RGB")
        scale = min(1.0, MATCH_IMAGE_MAX_SIDE / float(max(image.size) or 1))
        if scale < 1.0:
            image = image.resize(
                (max(1, int(image.width * scale)), max(1, int(image.height * scale))),
                Image.LANCZOS,
            )
        import io

        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=MATCH_IMAGE_QUALITY)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def build_answer_card_prompt(reference: Sequence[dict]) -> str:
    """答题卡扫描件专用：页面上每个作答框左上角印着「第 N 题」。"""

    total = len(reference)
    numbers = "、".join(str(int(item["number"])) for item in reference)
    return (
        "这是一位学生作答后的数学答题卡扫描件/照片。答题卡上每个作答框的左上角印有题号"
        f"（「第 1 题」「第 2 题」…），本份答题卡共 {total} 道题，题号是：{numbers}。\n\n"
        "请判断：这张照片里出现了哪些题号的作答框。\n"
        "- 只认框左上角印出来的题号；题号被裁掉或模糊时不要猜。\n"
        "- 一张照片可能只拍到答题卡的一页，也可能把两页拍在一起。\n"
        "- 不要凭空猜测；一道题都认不出来就返回空数组。\n"
        "- 只输出 JSON，不要解释，格式：{\"questions\":[2,3]}"
    )


def identify_photo(path, reference: Sequence[dict], provider, *, timeout: float = MATCH_TIMEOUT, prompt: str | None = None) -> list[int]:
    """一次请求认一张照片：返回这张照片里出现的题号（已校验、已排序）。"""

    if not provider or not getattr(provider, "api_key", ""):
        raise RuntimeError(
            f"没有配置识别用的 API Key（{getattr(provider, 'credential_label', 'unknown')}）"
        )
    encoded = encode_match_image(path)
    payload = {
        "model": provider.model_name,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt or build_prompt(reference)},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{encoded}"},
                    },
                ],
            }
        ],
        "stream": False,
        "temperature": 0,
    }
    try:
        from mathbank.ai_providers import apply_bailian_thinking_policy

        payload = apply_bailian_thinking_policy(
            payload,
            provider_code=getattr(provider, "provider_code", ""),
            model_name=getattr(provider, "model_name", ""),
            task="ocr",
        )
    except Exception:  # noqa: BLE001 - 策略注入失败不影响主流程
        pass

    response = post_chat_completion(provider, payload, timeout=timeout, check_status=False)
    if response.status_code != 200:
        raise RuntimeError(f"{provider.provider_label} 识别失败：HTTP {response.status_code}")
    try:
        content = response.json()["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise RuntimeError(f"识别结果无法解析：{exc}") from exc
    return parse_questions(content, allowed_numbers=(int(item["number"]) for item in reference))


def identify_photos(
    paths: Sequence,
    reference: Sequence[dict],
    *,
    engine: str = "",
    model: str = "",
    workers: int = MATCH_WORKERS,
    timeout: float = MATCH_TIMEOUT,
    prompt_builder=None,
) -> dict:
    """并发识别一批照片。

    返回 ``{"photos": {序号: [题号…]}, "errors": {序号: "原因"}, "model": "…"}``；
    序号从 1 开始，与传入顺序一致。单张失败不影响其它照片——失败的交给人工核对。
    """

    result = {"photos": {}, "errors": {}, "model": ""}
    if not paths:
        return result
    provider = resolve_provider(engine, model)
    result["model"] = getattr(provider, "model_name", "") or ""
    prompt = prompt_builder(reference) if prompt_builder else ""

    def run(index: int, path):
        try:
            return index, identify_photo(path, reference, provider, timeout=timeout, prompt=prompt), ""
        except Exception as exc:  # noqa: BLE001 - 单张失败不拖垮整批
            return index, [], f"{type(exc).__name__}: {exc}"

    count = len(paths)
    with ThreadPoolExecutor(max_workers=max(1, min(int(workers or 1), count, 8))) as pool:
        futures = [pool.submit(run, index + 1, path) for index, path in enumerate(paths)]
        for future in futures:
            index, numbers, error = future.result()
            result["photos"][index] = numbers
            if error:
                result["errors"][index] = error
    return result


def reconcile(photos: Sequence[dict], expected_numbers: Iterable[int]) -> dict:
    """把「每张照片认出的题号」核对成覆盖情况（确定性，不猜）。

    ``photos``: ``[{"index": 1, "questions": [1,2]}, …]``（照片序号从 1 开始，
    按上传顺序）。同一道题出现在多张照片里时，``owners`` 记下每张照片，
    ``kept`` 保留最早那张（学生先传的通常是先拍的），其余算重复。
    """

    expected = sorted({int(n) for n in expected_numbers if int(n) > 0})
    owners: dict[int, list[int]] = {}
    unmatched: list[int] = []
    for item in photos or []:
        try:
            index = int(item.get("index"))
        except (TypeError, ValueError, AttributeError):
            continue
        numbers = [int(n) for n in (item.get("questions") or []) if isinstance(n, int) or str(n).isdigit()]
        numbers = [n for n in numbers if n in expected]
        if not numbers:
            unmatched.append(index)
            continue
        for number in numbers:
            owners.setdefault(number, [])
            if index not in owners[number]:
                owners[number].append(index)

    covered = [number for number in expected if number in owners]
    missing = [number for number in expected if number not in owners]
    duplicates = {
        str(number): sorted(indexes)
        for number, indexes in owners.items()
        if len(indexes) > 1
    }
    kept = {str(number): sorted(indexes)[0] for number, indexes in owners.items() if len(indexes) > 1}
    return {
        "covered": covered,
        "missing": missing,
        "duplicates": duplicates,
        "kept": kept,
        "unmatched": sorted(set(unmatched)),
        "owners": {str(number): sorted(indexes) for number, indexes in sorted(owners.items())},
        "total": len(expected),
    }


def describe_missing(numbers: Sequence[int], limit: int = 12) -> str:
    """漏题的中文描述（老师端与学生端共用同一口径）。"""

    values = [int(n) for n in numbers or []]
    if not values:
        return ""
    head = "、".join(str(n) for n in values[:limit])
    tail = "…" if len(values) > limit else ""
    return f"第 {head}{tail} 题"