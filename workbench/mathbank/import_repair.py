"""录题导入后的确定性修复层。

本模块只做"可解释、可回滚、不猜数学内容"的修复，用来收拾 AI 拆卷阶段留下
的图片与来源问题：

1. ``shared``    同一张图被同批次多道题引用时，归属最早出现的那道题，
                 其余题目移除该图（并在报告里写明"来自第 N 题"）。
2. ``fragment``  单字大小的碎片图（默认 <= 24x20，明显是 OCR 切片噪声）
                 从题干、解析与 ``image_paths`` 中移除，并记录缺字位置。
3. ``table``     题干 ``tabular`` 里空白的配图单元格，在"图格数 == 待放图片数"
                 时按顺序填入；数量不符时只标记，不猜测。
4. ``anchor``    不再把所有图无条件追加到题干末尾：能按"图 N"引用定位的
                 就地插入，其余聚到第一个"如图"段落之后。
5. ``source``    来源统一为 ``2026年<区>一模`` / ``2026年<区>一模 · 解答N题``。
6. ``downscale`` 超大图不再只提示：按长边 <= 2600px、总像素 <= 6MP 等比降采样，
                 另存为同目录的新文件（原图保留，交由孤儿清理回收），并把题干、
                 解析与 ``image_paths`` 里的引用切到新文件；降采样失败才退回
                 ``oversize`` 提示。
7. ``blank`` / ``formula_pending`` 等诊断只提示，不改内容。

所有函数都是纯函数式修改传入的 dict 列表，并返回结构化修复报告，调用方可
直接把报告展示给人工复核。除 ``downscale`` 会在 ``static/uploads`` 里另存
一份降采样副本外，不写数据库、不改动既有图片文件。
"""

from __future__ import annotations

import hashlib
import io
import os
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

try:  # Pillow 是项目必需依赖，缺失时降级为"未知尺寸"
    from PIL import Image
except Exception:  # pragma: no cover - 仅在极端环境触发
    Image = None  # type: ignore[assignment]

from mathbank import paths as project_paths


FRAGMENT_MAX_WIDTH = 24
FRAGMENT_MAX_HEIGHT = 20
OVERSIZE_MAX_PIXELS = 6_000_000
OVERSIZE_MAX_SIDE = 2600

# 降采样目标：与"超大图"阈值一致，缩到阈值以内就停，不做二次压缩。
DOWNSCALE_MAX_SIDE = OVERSIZE_MAX_SIDE
DOWNSCALE_MAX_PIXELS = OVERSIZE_MAX_PIXELS

# Word/MathType 公式转换失败时，原图通常是"一行公式"的比例：矮而窄。
FORMULA_MAX_WIDTH = 480
FORMULA_MAX_HEIGHT = 64

# 近乎纯黑/纯白的图（墨水污染、整块涂黑、空白裁切）没有信息量。
BLANK_MEAN_LOW = 8.0
BLANK_MEAN_HIGH = 247.0
BLANK_STDDEV_MAX = 6.0

FORMULA_MARKER = "[公式待核对]"

# 导入器统一用 ``![插图](url)`` 的形式把图片追加到题干末尾，这个 alt 是
# 识别"末尾追加块"的可靠标记；模型自己写的锚点不会用这个 alt。
APPENDED_ALT = "插图"

MARKDOWN_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(\s*([^)\s]+)\s*\)")
TABULAR_RE = re.compile(
    r"\\begin\{(tabular\*?|longtable|tblr|longtblr|talltblr)\}"
    r"(?:\s*\{[^{}]*\})?(?:\s*\{[^{}]*\})?"
    r"(.*?)"
    r"\\end\{\1\}",
    re.DOTALL,
)
FIGURE_REF_RE = re.compile(r"图\s*(?:\d+(?:\s*[-－—–]\s*\d+)?|[①-⑳])")
FIGURE_CONTEXT_RE = re.compile(r"如\s*图|图\s*中|见\s*图|下\s*图|上\s*图|图\s*\d")
SOURCE_RE = re.compile(
    r"^(?:20)?26\s*年?\s*(?P<area>[^一模]{1,16}?)\s*一\s*模"
    r"\s*(?:[-—－·]\s*)?"
    r"(?P<extra>解答\s*第?\s*[一二三四五六七八九十\d]+\s*(?:道)?\s*题"
    r"|第\s*[一二三四五六七八九十\d]+\s*道?\s*解答题)?$"
)
_ORDINAL_CN = (
    "", "一", "二", "三", "四", "五", "六", "七", "八", "九", "十",
    "十一", "十二", "十三", "十四", "十五", "十六", "十七", "十八", "十九", "二十",
)
H_SPACE_BEFORE_PUNCT_RE = re.compile(r"[ \t]+([，。；：、？！）】》])")


# --------------------------------------------------------------------------- #
# 图片尺寸与分类
# --------------------------------------------------------------------------- #

_SIZE_CACHE: Dict[Tuple[str, int, int], Optional[Tuple[int, int]]] = {}
_BRIGHTNESS_CACHE: Dict[Tuple[str, int, int], Optional[Tuple[float, float]]] = {}
_DIGEST_CACHE: Dict[Tuple[str, int, int], Optional[str]] = {}


def image_file(rel_path: str) -> Optional[Path]:
    """把 ``/static/uploads/x.png`` 之类的引用解析成磁盘路径。"""

    cleaned = str(rel_path or "").strip()
    if not cleaned:
        return None
    if cleaned.startswith("/static/"):
        return project_paths.STATIC_DIR / cleaned[len("/static/"):]
    if cleaned.startswith("static/"):
        return project_paths.STATIC_DIR / cleaned[len("static/"):]
    return project_paths.STATIC_DIR / cleaned


def image_size(rel_path: str) -> Optional[Tuple[int, int]]:
    """返回图片像素尺寸；文件缺失或无法解码时返回 ``None``。"""

    file_path = image_file(rel_path)
    if file_path is None or Image is None:
        return None
    try:
        stat = file_path.stat()
    except OSError:
        return None
    key = (str(file_path), int(stat.st_mtime_ns), int(stat.st_size))
    if key in _SIZE_CACHE:
        return _SIZE_CACHE[key]
    size: Optional[Tuple[int, int]]
    try:
        with Image.open(file_path) as handle:
            size = (int(handle.width), int(handle.height))
    except Exception:
        size = None
    _SIZE_CACHE[key] = size
    return size


def image_brightness(rel_path: str) -> Optional[Tuple[float, float]]:
    """返回图片 (平均亮度, 标准差)，用于识别几乎全黑/全白的裁切。"""

    file_path = image_file(rel_path)
    if file_path is None or Image is None:
        return None
    try:
        stat = file_path.stat()
    except OSError:
        return None
    key = (str(file_path), int(stat.st_mtime_ns), int(stat.st_size))
    if key in _BRIGHTNESS_CACHE:
        return _BRIGHTNESS_CACHE[key]
    value: Optional[Tuple[float, float]]
    try:
        with Image.open(file_path) as handle:
            picture = handle
            if picture.mode in {"RGBA", "LA"} or (
                picture.mode == "P" and "transparency" in picture.info
            ):
                # PDF 抽出的线条图常是"黑墨 + 透明背景"：直接转灰度会把透明像素
                # 当成黑色，误判成全黑。先合成到白底再算亮度。
                rgba = picture.convert("RGBA")
                canvas = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                canvas.alpha_composite(rgba)
                grey = canvas.convert("L")
            else:
                grey = picture.convert("L")
            grey.thumbnail((160, 160))
            pixels = grey.tobytes()
        mean = sum(pixels) / float(len(pixels))
        variance = sum((pixel - mean) ** 2 for pixel in pixels) / float(len(pixels))
        value = (mean, variance ** 0.5)
    except Exception:
        value = None
    _BRIGHTNESS_CACHE[key] = value
    return value


def image_digest(rel_path: str) -> Optional[str]:
    """返回图片文件内容的 SHA-1，用于识别"字节相同、文件名不同"的重复图。"""

    file_path = image_file(rel_path)
    if file_path is None:
        return None
    try:
        stat = file_path.stat()
    except OSError:
        return None
    key = (str(file_path), int(stat.st_mtime_ns), int(stat.st_size))
    if key in _DIGEST_CACHE:
        return _DIGEST_CACHE[key]
    digest: Optional[str]
    try:
        hasher = hashlib.sha1()
        with file_path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                hasher.update(chunk)
        digest = hasher.hexdigest()
    except OSError:
        digest = None
    _DIGEST_CACHE[key] = digest
    return digest


def classify_image(rel_path: str) -> Dict[str, Any]:
    """给出图片的碎片/超大/公式截图/空白/缺失判定。"""

    size = image_size(rel_path)
    info: Dict[str, Any] = {
        "path": rel_path,
        "size": size,
        "fragment": False,
        "oversize": False,
        "formula": False,
        "blank": False,
        "missing": size is None,
    }
    if size is None:
        return info
    width, height = size
    if width <= FRAGMENT_MAX_WIDTH and height <= FRAGMENT_MAX_HEIGHT:
        info["fragment"] = True
    if width * height > OVERSIZE_MAX_PIXELS or max(width, height) > OVERSIZE_MAX_SIDE:
        info["oversize"] = True
    if not info["fragment"] and width <= FORMULA_MAX_WIDTH and height <= FORMULA_MAX_HEIGHT:
        info["formula"] = True
    brightness = image_brightness(rel_path)
    if brightness is not None:
        mean, deviation = brightness
        if deviation <= BLANK_STDDEV_MAX and (mean <= BLANK_MEAN_LOW or mean >= BLANK_MEAN_HIGH):
            info["blank"] = True
    return info


def resized_target_size(width: int, height: int) -> Optional[Tuple[int, int]]:
    """按"长边 <= 2600px 且总像素 <= 6MP"等比缩放后的目标尺寸。"""

    if width <= 0 or height <= 0:
        return None
    scale = min(
        DOWNSCALE_MAX_SIDE / float(max(width, height)),
        (DOWNSCALE_MAX_PIXELS / float(width * height)) ** 0.5,
        1.0,
    )
    if scale >= 1.0:
        return None
    return max(1, int(round(width * scale))), max(1, int(round(height * scale)))


def _write_bytes_atomic(target: Path, data: bytes) -> None:
    temporary = target.with_name(target.name + ".tmp")
    try:
        temporary.write_bytes(data)
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            try:
                temporary.unlink()
            except OSError:
                pass


def downscale_image(rel_path: str) -> Optional[Dict[str, Any]]:
    """把超出尺寸阈值的图片等比缩小，另存为同目录的新文件。

    只在图片被判为 ``oversize`` 时动作；原文件保持不动（变成孤儿后由存储自愈
    回收），新文件名取缩放后字节的 SHA-256 前 32 位，与上传目录既有命名一致，
    因此重复执行是幂等的。
    """

    if Image is None:
        return None
    info = classify_image(rel_path)
    if info.get("missing") or not info.get("oversize"):
        return None
    source = image_file(rel_path)
    if source is None:
        return None
    try:
        bytes_before = int(source.stat().st_size)
    except OSError:
        return None
    try:
        with Image.open(source) as handle:
            handle.load()
            width, height = handle.size
            target_size = resized_target_size(width, height)
            if target_size is None:
                return None
            has_alpha = handle.mode in {"RGBA", "LA"} or (
                handle.mode == "P" and "transparency" in handle.info
            )
            picture = handle.convert("RGBA" if has_alpha else "RGB")
            resized = picture.resize(target_size, Image.LANCZOS)
            buffer = io.BytesIO()
            resized.save(buffer, format="PNG", optimize=True)
            data = buffer.getvalue()
    except Exception:
        return None
    if not data:
        return None
    digest = hashlib.sha256(data).hexdigest()[:32]
    directory = rel_path.rsplit("/", 1)[0] if "/" in rel_path else ""
    new_rel = f"{directory}/{digest}.png" if directory else f"/{digest}.png"
    target_file = image_file(new_rel)
    if target_file is None:
        return None
    if not target_file.exists():
        try:
            _write_bytes_atomic(target_file, data)
        except OSError:
            return None
    return {
        "path": rel_path,
        "new_path": new_rel,
        "before": (width, height),
        "after": target_size,
        "bytes_before": bytes_before,
        "bytes_after": len(data),
    }


def replace_asset_path(text: str, old_path: str, new_path: str) -> str:
    """把文本里对 old_path 的引用换成 new_path（只匹配完整文件名）。"""

    if not text or not old_path or old_path == new_path:
        return text
    return re.sub(re.escape(old_path) + r"(?![\w.\-])", lambda _match: new_path, text)


# --------------------------------------------------------------------------- #
# 文本层面的图片定位
# --------------------------------------------------------------------------- #

def markdown_images(text: str) -> List[Dict[str, Any]]:
    """列出文本里的全部 Markdown 图片及其片段位置。"""

    items: List[Dict[str, Any]] = []
    for match in MARKDOWN_IMAGE_RE.finditer(text or ""):
        items.append(
            {
                "alt": match.group(1) or "",
                "url": match.group(2),
                "start": match.start(),
                "end": match.end(),
            }
        )
    return items


def strip_trailing_appended_images(content: str) -> Tuple[str, List[str]]:
    """剥离导入器追加在题干末尾的 ``![插图](...)`` 图片簇。

    只有 alt 恰好是 ``插图`` 且从该位置到正文末尾只剩图片与空白时才认定
    是追加块，避免误伤模型自己写在句末的正常锚点。
    """

    text = str(content or "")
    images = markdown_images(text)
    if not images:
        return text, []

    last = images[-1]
    if last["alt"] != APPENDED_ALT:
        return text, []
    if text[last["end"]:].strip():
        return text, []

    start = last["start"]
    for index in range(len(images) - 1, 0, -1):
        current = images[index]
        previous = images[index - 1]
        if previous["alt"] != APPENDED_ALT:
            break
        if text[previous["end"]:current["start"]].strip():
            break
        start = previous["start"]

    cluster = [item["url"] for item in images if item["start"] >= start]
    body = text[:start].rstrip()
    return body, cluster


def _remove_inline_image(text: str, url: str) -> str:
    """删掉指定 URL 的内联图片，并清理留下的孤立空格。"""

    if not text or not url:
        return text
    pattern = re.compile(r"!\[[^\]]*\]\(\s*" + re.escape(url) + r"\s*\)")
    cleaned = pattern.sub("", text)
    if cleaned == text:
        return text
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = H_SPACE_BEFORE_PUNCT_RE.sub(r"\1", cleaned)
    return cleaned


# --------------------------------------------------------------------------- #
# 表格配图单元格
# --------------------------------------------------------------------------- #

def _iter_cell_spans(body: str) -> Iterable[Tuple[int, int, str]]:
    """按 ``&`` / ``\\\\`` 切分表格正文，产出 (start, end, text)。"""

    position = 0
    chunk_start = 0
    index = 0
    length = len(body)
    while index < length:
        if body.startswith("\\\\", index):
            yield chunk_start, index, body[chunk_start:index]
            index += 2
            chunk_start = index
            continue
        if body[index] == "&":
            yield chunk_start, index, body[chunk_start:index]
            index += 1
            chunk_start = index
            continue
        index += 1
    if chunk_start < length:
        yield chunk_start, length, body[chunk_start:length]


def _is_empty_image_cell(text: str) -> bool:
    """判断单元格是否是“等着放图”的空格。

    只含 ``\\hline`` 的片段是行分隔符，不是单元格；表体里最后一行的尾片段
    同样是 ``\\\\`` 之后的残渣，两者都不得当作图格。
    """

    raw = text or ""
    if "\\hline" in raw:
        return False
    core = raw.strip()
    if not core:
        return True
    if re.fullmatch(r"\\multicolumn\{[^{}]*\}\{[^{}]*\}\{\s*\}", core):
        return True
    if re.fullmatch(r"\\multirow\{[^{}]*\}\{[^{}]*\}\{\s*\}", core):
        return True
    return False


def table_image_slots(content: str) -> List[Tuple[int, int]]:
    """返回表格里可放图格的绝对区间（按出现顺序）。"""

    slots: List[Tuple[int, int]] = []
    for table in TABULAR_RE.finditer(content or ""):
        body_start = table.start(2)
        cells = list(_iter_cell_spans(table.group(2)))
        # 最后一个片段是最后一行 `\\` 之后的残渣，不是单元格。
        for start, end, text in cells[:-1]:
            if _is_empty_image_cell(text):
                slots.append((body_start + start, body_start + end))
    return slots


def _table_ranges(content: str) -> List[Tuple[int, int]]:
    return [(match.start(), match.end()) for match in TABULAR_RE.finditer(content or "")]


def _inside_ranges(position: int, ranges: Sequence[Tuple[int, int]]) -> bool:
    return any(start <= position < end for start, end in ranges)


def _fill_slots(content: str, slots: Sequence[Tuple[int, int]], urls: Sequence[str]) -> str:
    """把 urls 依次写入给定的空图格，从后往前替换以保持偏移有效。"""

    text = content
    pairs = list(zip(slots, urls))
    for (start, end), url in reversed(pairs):
        text = text[:start] + f" ![]({url}) " + text[end:]
    return text


STRAY_ROW_RE = re.compile(r"^[}&\s]*$")
HLINE_RE = re.compile(r"\\hline\s*")
DOUBLE_HLINE_RE = re.compile(r"(?:\\hline\s*){2,}")


def clean_tabular_rows(content: str) -> Tuple[str, int]:
    """删掉表格里只由 ``}`` / 空单元格组成的游离行，返回 (新正文, 删除行数)。"""

    text = str(content or "")
    removed = 0
    for match in reversed(list(TABULAR_RE.finditer(text))):
        body_start = match.start(2)
        body = match.group(2)
        rows = re.split(r"(?<!\\)\\\\", body)
        keep: List[str] = []
        dropped = 0
        for index, row in enumerate(rows):
            if index == len(rows) - 1:
                keep.append(row)
                continue
            core = HLINE_RE.sub("", row).strip()
            if not core or STRAY_ROW_RE.match(core):
                dropped += 1
                continue
            keep.append(row)
        if not dropped:
            continue
        removed += dropped
        rebuilt = "\\\\".join(keep)
        rebuilt = DOUBLE_HLINE_RE.sub("\\\\hline\n", rebuilt)
        text = text[:body_start] + rebuilt + text[body_start + len(body):]
    return text, removed


# --------------------------------------------------------------------------- #
# 公式截图就位
# --------------------------------------------------------------------------- #

def _substitute_markers(text: str, urls: Sequence[str]) -> Tuple[str, int]:
    """按出现顺序把 ``[公式待核对]`` 替换成对应图片，避免替换产物被再次命中。"""

    pieces: List[str] = []
    position = 0
    used = 0
    for url in urls:
        found = text.find(FORMULA_MARKER, position)
        if found < 0:
            break
        pieces.append(text[position:found])
        pieces.append(f"![公式待核对]({url})")
        position = found + len(FORMULA_MARKER)
        used += 1
    pieces.append(text[position:])
    return "".join(pieces), used


def _anchor_formula_images(
    question: Dict[str, Any],
    body: str,
    images: List[str],
    log: List[Dict[str, str]],
) -> Tuple[str, List[str]]:
    """把 MathType 公式截图按 ``[公式待核对]`` 标记的原位放回正文。

    这类图只有一行公式大小（默认 <= 480x64），却既不是碎片也不是插图；留在
    ``image_paths`` 里会被排到题末，看起来就像"串图"。按标记顺序原位放回，
    至少让读者能在正确位置看到公式，同时保留待核对标记等待人工补录。
    """

    snippets = [path for path in images if classify_image(path).get("formula")]
    if not snippets:
        return body, images

    remaining = list(snippets)
    anchored: List[str] = []
    for field in ("content", "answer_markdown"):
        text = body if field == "content" else (question.get("answer_markdown") or "")
        if not isinstance(text, str) or FORMULA_MARKER not in text:
            continue
        updated, used = _substitute_markers(text, remaining)
        for url in remaining[:used]:
            size = classify_image(url).get("size") or (0, 0)
            anchored.append(url)
            log.append(
                {
                    "code": "formula",
                    "message": (
                        f"把 {size[0]}x{size[1]} 的公式截图按原位放回"
                        f"{'题干' if field == 'content' else '解析'}（原公式文本缺失，仍需人工补录）"
                    ),
                }
            )
        remaining = remaining[used:]
        if field == "content":
            body = updated
        else:
            question["answer_markdown"] = updated

    for url in remaining:
        size = classify_image(url).get("size") or (0, 0)
        log.append(
            {
                "code": "formula_pending",
                "message": f"{size[0]}x{size[1]} 的公式截图找不到对应标记，仍留在题末，请人工归位",
            }
        )
    if anchored:
        images = [path for path in images if path not in anchored]
    return body, images


# --------------------------------------------------------------------------- #
# 锚点插入
# --------------------------------------------------------------------------- #

def _paragraph_end(text: str, position: int) -> int:
    """返回 position 所在段落的结束位置（下一个空行之前）。"""

    match = re.search(r"\n\s*\n", text[position:])
    if match:
        return position + match.start()
    return len(text)


def _insert_after_paragraphs(content: str, anchors: Sequence[int], urls: Sequence[str]) -> str:
    """把图片按顺序插到各锚点所在段落之后；同段落共用一次插入。"""

    grouped: Dict[int, List[str]] = {}
    for anchor, url in zip(anchors, urls):
        grouped.setdefault(_paragraph_end(content, anchor), []).append(url)

    text = content
    for end_position in sorted(grouped, reverse=True):
        block = "\n\n" + "\n".join(f"![]({url})" for url in grouped[end_position]) + "\n\n"
        text = text[:end_position] + block + text[end_position:]
    return text


def _figure_ref_positions(content: str) -> List[int]:
    table_spans = _table_ranges(content)
    return [
        match.start()
        for match in FIGURE_REF_RE.finditer(content or "")
        if not _inside_ranges(match.start(), table_spans)
    ]


def _figure_context_position(content: str) -> Optional[int]:
    table_spans = _table_ranges(content)
    for match in FIGURE_CONTEXT_RE.finditer(content or ""):
        if not _inside_ranges(match.start(), table_spans):
            return match.start()
    return None


# --------------------------------------------------------------------------- #
# 单题修复
# --------------------------------------------------------------------------- #

def _dedupe_sequence(values: Iterable[str]) -> List[str]:
    seen = set()
    ordered: List[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        ordered.append(value)
    return ordered


def _as_image_list(value: Any) -> List[str]:
    """把 image_paths 统一成字符串列表；兼容 None、字符串、元组与其他可迭代对象。"""

    if value is None:
        return []
    if isinstance(value, str):
        raw = [chunk for chunk in re.split(r"[,;\s]+", value) if chunk]
    elif isinstance(value, (list, tuple, set)):
        raw = [str(item) for item in value]
    else:
        try:
            raw = [str(item) for item in value]
        except TypeError:
            raw = [str(value)]
    return [item.strip() for item in raw if item and item.strip()]


def _collect_images(question: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    """返回 (正文追加块图片, 登记图片)，均为去重后的有序列表。"""

    body, appended = strip_trailing_appended_images(question.get("content") or "")
    registered = [path for path in _as_image_list(question.get("image_paths")) if path]
    return appended, _dedupe_sequence(registered)


def _strip_fragments(question: Dict[str, Any], body: str, images: List[str], log: List[Dict[str, str]]) -> Tuple[str, List[str]]:
    """移除碎片图：正文、解析、image_paths 三处同步清理。"""

    kept: List[str] = []
    for path in images:
        info = classify_image(path)
        if info["fragment"]:
            size = info.get("size") or (0, 0)
            body = _remove_inline_image(body, path)
            answer = question.get("answer_markdown")
            if isinstance(answer, str):
                question["answer_markdown"] = _remove_inline_image(answer, path)
            log.append(
                {
                    "code": "fragment",
                    "message": f"移除 {size[0]}x{size[1]} 的单字碎片图（该位置原文缺 1~2 个字符，建议补录）",
                }
            )
            continue
        kept.append(path)
    return body, kept


def _place_images(
    body: str,
    images: List[str],
    log: List[Dict[str, str]],
    *,
    anchor_images: bool = False,
) -> str:
    """把图片放到题干里语义最接近的位置。

    默认只处理"数量能对上"的表格图格：题末图片仍交给 ``image_paths`` 与
    ``figure_align`` 排版，避免把图片塞进正文后破坏右侧窄栏等既有版式。
    ``anchor_images=True`` 时才启用按"图 N"引用就近插入的实验模式。
    """

    if not images:
        return body

    slots = table_image_slots(body)
    refs = _figure_ref_positions(body)

    if slots and len(images) == len(slots):
        filled = _fill_slots(body, slots, images)
        log.append({"code": "table", "message": f"表格 {len(slots)} 个空图格已按顺序填入图片"})
        return filled

    if slots and anchor_images and refs and len(images) == len(slots) + len(refs):
        inline_images = images[: len(refs)]
        table_images = images[len(refs):]
        filled = _fill_slots(body, slots, table_images)
        log.append({"code": "table", "message": f"表格 {len(slots)} 个空图格已按顺序填入图片"})
        refreshed_refs = _figure_ref_positions(filled)
        placed = _insert_after_paragraphs(filled, refreshed_refs, inline_images)
        log.append({"code": "anchor", "message": f"{len(inline_images)} 张图已插入到对应“图 N”说明段之后"})
        return placed

    if slots:
        log.append(
            {
                "code": "table_pending",
                "message": f"表格有 {len(slots)} 个空图格，但本题登记了 {len(images)} 张图，数量对不上，未自动填入",
            }
        )
        return body

    if anchor_images and refs:
        placed = _insert_after_paragraphs(body, refs[: len(images)], images)
        log.append({"code": "anchor", "message": f"{len(images)} 张图已插入到对应“图 N”说明段之后"})
        return placed

    return body


def _tidy(text: str) -> str:
    """清理删图后残留的空行与多余空格。"""

    cleaned = str(text or "").strip()
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = H_SPACE_BEFORE_PUNCT_RE.sub(r"\1", cleaned)
    return cleaned


def _chinese_ordinal(value: str) -> str:
    """把 1–20 的阿拉伯数字转成中文序号；中文原样返回。"""

    text = str(value or "").strip()
    if text.isdigit():
        number = int(text)
        if 1 <= number < len(_ORDINAL_CN):
            return _ORDINAL_CN[number]
    return re.sub(r"\s+", "", text)


def normalize_source_name(value: str) -> str:
    """把来源统一成 ``2026年<区>一模[ · 解答N题]``；无法识别时原样返回。

    「解答3题 / 解答第三题 / 第3道解答题」都归一成 ``解答三题``，这样搜题时
    输入任意写法都能命中同一条来源。
    """

    text = str(value or "").strip()
    if not text:
        return text
    match = SOURCE_RE.match(text)
    if not match:
        return text
    area = re.sub(r"\s+", "", match.group("area") or "")
    if not area:
        return text
    canonical = f"2026年{area}一模"
    extra = match.group("extra")
    if extra:
        numeral = re.search(r"[一二三四五六七八九十]+|\d+", extra)
        if numeral:
            canonical += " · 解答" + _chinese_ordinal(numeral.group(0)) + "题"
    return canonical


def repair_question(
    question: Dict[str, Any],
    *,
    normalize_sources: bool = True,
    anchor_images: bool = False,
) -> List[Dict[str, str]]:
    """修复单道题（不含跨题去重），返回变更日志。"""

    log: List[Dict[str, str]] = []
    appended, registered = _collect_images(question)
    images = _dedupe_sequence(list(registered) + list(appended))
    body, _ = strip_trailing_appended_images(question.get("content") or "")

    body, removed_rows = clean_tabular_rows(body)
    if removed_rows:
        log.append(
            {"code": "table", "message": f"清理表格里 {removed_rows} 行游离单元格（空行/多余花括号）"}
        )

    body, images = _strip_fragments(question, body, images, log)
    body, images = _anchor_formula_images(question, body, images, log)

    for index, path in enumerate(list(images)):
        info = classify_image(path)
        if info["oversize"]:
            shrunk = downscale_image(path)
            if shrunk is not None:
                images[index] = shrunk["new_path"]
                body = replace_asset_path(body, path, shrunk["new_path"])
                answer = str(question.get("answer_markdown") or "")
                if path in answer:
                    question["answer_markdown"] = replace_asset_path(
                        answer, path, shrunk["new_path"]
                    )
                before_w, before_h = shrunk["before"]
                after_w, after_h = shrunk["after"]
                log.append(
                    {
                        "code": "downscale",
                        "message": (
                            f"图片 {before_w}x{before_h} 超出 {OVERSIZE_MAX_SIDE}px/6MP，"
                            f"已等比缩到 {after_w}x{after_h}"
                            f"（{shrunk['bytes_before'] / 1024:.0f}KB → "
                            f"{shrunk['bytes_after'] / 1024:.0f}KB）"
                        ),
                    }
                )
                continue
            size = info.get("size") or (0, 0)
            log.append(
                {
                    "code": "oversize",
                    "message": f"图片 {size[0]}x{size[1]} 超过 {OVERSIZE_MAX_SIDE}px/6MP，导出 PDF 时可能压字",
                }
            )
        if info["blank"]:
            size = info.get("size") or (0, 0)
            log.append(
                {
                    "code": "blank",
                    "message": f"图片 {size[0]}x{size[1]} 几乎全黑或全白，可能没截到内容，建议重新截取",
                }
            )

    body = _place_images(body, images, log, anchor_images=anchor_images)
    question["content"] = _tidy(body)
    question["image_paths"] = images

    if normalize_sources:
        current = str(question.get("source") or "")
        canonical = normalize_source_name(current)
        if canonical != current:
            question["source"] = canonical
            log.append({"code": "source", "message": f"来源统一为 {canonical}（原为 {current}）"})

    return log


# --------------------------------------------------------------------------- #
# 批量修复
# --------------------------------------------------------------------------- #

def _question_figure_context(question: Dict[str, Any]) -> bool:
    body, _ = strip_trailing_appended_images(question.get("content") or "")
    return bool(FIGURE_CONTEXT_RE.search(body))


def _shared_image_report(
    questions: Sequence[Dict[str, Any]],
    images_by_index: Sequence[List[str]],
) -> Dict[str, List[int]]:
    holders: Dict[str, List[int]] = {}
    for index, images in enumerate(images_by_index):
        for path in images:
            holders.setdefault(path, []).append(index)
    return {path: indexes for path, indexes in holders.items() if len(indexes) > 1}


def repair_import_batch(
    questions: Sequence[Dict[str, Any]],
    *,
    normalize_sources: bool = True,
    dedupe_shared_images: bool = True,
) -> Dict[str, Any]:
    """修复同一批导入的题目，返回可直接 JSON 序列化的报告。"""

    items: List[Dict[str, Any]] = []
    working: List[Dict[str, Any]] = []
    counts: Dict[str, int] = {}

    for index, question in enumerate(questions):
        if not isinstance(question, dict):
            continue
        working.append(
            {
                "index": index,
                "id": question.get("id") or question.get("client_key"),
                "question": question,
                "before_content": question.get("content") or "",
                "before_images": _as_image_list(question.get("image_paths")),
                "before_source": question.get("source") or "",
                "before_answer": question.get("answer_markdown") or "",
                "log": [],
            }
        )

    # 1) 单题层面：清碎片、锚点、来源
    for entry in working:
        entry["log"].extend(repair_question(entry["question"], normalize_sources=normalize_sources))

    # 2) 跨题去重：同一张图归属最早出现的那道题
    if dedupe_shared_images:
        images_by_index = [
            _as_image_list(entry["question"].get("image_paths"))
            for entry in working
        ]
        shared = _shared_image_report([entry["question"] for entry in working], images_by_index)
        for path, indexes in shared.items():
            owner = min(indexes)
            owner_entry = working[owner]
            for other in indexes:
                if other == owner:
                    continue
                entry = working[other]
                question = entry["question"]
                images = _as_image_list(question.get("image_paths"))
                if path not in images:
                    continue
                question["image_paths"] = [item for item in images if item != path]
                question["content"] = _tidy(
                    _remove_inline_image(question.get("content") or "", path)
                )
                owner_label = owner_entry["id"] or f"第 {owner_entry['index'] + 1} 题"
                entry["log"].append(
                    {
                        "code": "shared",
                        "message": f"移除与 {owner_label} 完全相同的图片（同一张图被拆卷分给了两道题）",
                    }
                )
                if _question_figure_context(owner_entry["question"]) and _question_figure_context(question):
                    entry["log"].append(
                        {
                            "code": "shared_ambiguous",
                            "message": "两题都写了“如图”，跨题去重按“最早出现的题”归属，请人工确认",
                        }
                    )

    # 2b) 内容级去重：字节相同但文件名不同的重复上传，同样归属最早那题
    if dedupe_shared_images:
        by_digest: Dict[str, List[Tuple[int, str]]] = {}
        for entry in working:
            for path in _as_image_list(entry["question"].get("image_paths")):
                digest = image_digest(path)
                if digest:
                    by_digest.setdefault(digest, []).append((entry["index"], path))
        for pairs in by_digest.values():
            if len(pairs) < 2:
                continue
            pairs.sort()
            owner_index = pairs[0][0]
            owner_id = next(
                (entry["id"] for entry in working if entry["index"] == owner_index), owner_index
            )
            for index, path in pairs[1:]:
                entry = next(item for item in working if item["index"] == index)
                question = entry["question"]
                images = _as_image_list(question.get("image_paths"))
                if path not in images:
                    continue
                question["image_paths"] = [item for item in images if item != path]
                question["content"] = _tidy(
                    _remove_inline_image(question.get("content") or "", path)
                )
                if index == owner_index:
                    message = "移除本题内重复上传的同一张图（字节完全相同、文件名不同）"
                else:
                    message = (
                        f"移除与 {owner_id} 完全相同（字节一致、文件名不同）的图片，"
                        "判为重复上传"
                    )
                entry["log"].append({"code": "duplicate", "message": message})

    # 3) 汇总
    for entry in working:
        question = entry["question"]
        changes = entry["log"]
        for change in changes:
            counts[change["code"]] = counts.get(change["code"], 0) + 1
        if not changes:
            continue
        items.append(
            {
                "id": entry["id"],
                "index": entry["index"],
                "title": _short_title(entry["before_content"]),
                "changes": changes,
                "before": {
                    "content": entry["before_content"],
                    "images": entry["before_images"],
                    "source": entry["before_source"],
                    "answer": entry["before_answer"],
                },
                "after": {
                    "content": question.get("content") or "",
                    "images": _as_image_list(question.get("image_paths")),
                    "source": question.get("source") or "",
                    "answer": question.get("answer_markdown") or "",
                },
            }
        )

    def _material(item: dict) -> bool:
        before, after = item["before"], item["after"]
        return (
            before["content"] != after["content"]
            or before["answer"] != after["answer"]
            or list(before["images"]) != list(after["images"])
            or before["source"] != after["source"]
        )

    material_items = [item for item in items if _material(item)]
    return {
        "question_count": len(working),
        "changed_count": len(material_items),
        "note_count": len(items) - len(material_items),
        "counts": counts,
        "items": items,
    }


def _short_title(content: str, limit: int = 42) -> str:
    text = MARKDOWN_IMAGE_RE.sub("", str(content or ""))
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    return text[:limit] + "…"
