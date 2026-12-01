"""Word export for the homework wrong-question archive.

Two archives share this writer:

* 每日作业 (``pack_id > 0``)：题干、选项、答案与解析来自题库原始 Markdown，
  公式经 Pandoc 转成 Word 原生 OMML，可继续在 Word 里编辑；
* 2026 一模历史存档：只有图片式公式 HTML，继续走 ``<img>`` 兼容路径。

版式与每日作业题包（每日填选）一致：紫色题型栏 + 悬挂题号 + 双列选项 +
过程作答线（学生版）/ 答案与解析（教师版），不再使用旧的三格信息条 +
「第N题」标签式版式。卷面骨架在 ``mathbank.worksheet_docx``。
"""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote

from mathbank.paths import TEST_UPLOADS_DIR, UPLOADS_DIR

RESOURCE_DIR = Path(__file__).resolve().parent / "resources" / "homework" / "2026_yimo"
ASSET_DIR = RESOURCE_DIR / "assets"
MARKDOWN_IMAGE_PATTERN = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")

TYPE_ORDER = {"选择题": 0, "填空题": 1, "解答题": 2}
TYPE_LABELS = {
    "choice": "选择题",
    "single_choice": "选择题",
    "multi_choice": "选择题",
    "fill": "填空题",
    "fill_in_blank": "填空题",
    "blank": "填空题",
    "detailed_answer": "解答题",
    "written": "解答题",
}


def _upload_file(url: str, uploads_dir=None) -> Path | None:
    """Resolve a Markdown image URL to a local file inside known asset roots."""

    value = unquote(str(url or "").strip().strip("\"'"))
    if not value:
        return None
    upload_root = Path(uploads_dir) if uploads_dir else UPLOADS_DIR
    if value.startswith("/static/uploads/"):
        path = upload_root / value[len("/static/uploads/"):]
    elif value.startswith("/static/test_uploads/"):
        path = TEST_UPLOADS_DIR / value[len("/static/test_uploads/"):]
    elif value.startswith("uploads/"):
        path = upload_root / value[len("uploads/"):]
    else:
        path = RESOURCE_DIR / value
    try:
        resolved = path.resolve()
    except OSError:
        return None
    allowed_roots = (
        UPLOADS_DIR.resolve(),
        TEST_UPLOADS_DIR.resolve(),
        RESOURCE_DIR.resolve(),
    )
    if uploads_dir is not None:
        allowed_roots = allowed_roots + (upload_root.resolve(),)
    if not any(resolved.is_relative_to(root) for root in allowed_roots):
        return None
    return resolved if resolved.is_file() else None


def _markdown_images(text: str, uploads_dir=None) -> list[Path]:
    images: list[Path] = []
    for match in MARKDOWN_IMAGE_PATTERN.finditer(str(text or "")):
        path = _upload_file(match.group(1), uploads_dir)
        if path is not None and path not in images:
            images.append(path)
    return images


def _registered_images(paths, uploads_dir=None) -> list[Path]:
    """题库登记在 ``image_paths`` 的配图（题干 Markdown 里不一定会写 ``![]()``）。

    每天作业 / 大题作业错题原本只从 Markdown 抓图，题干写「如图」而配图登记在
    ``questions.image_paths`` 的题（导入时图片单独存、不写进题干）导出后就没有图。
    """

    root = Path(uploads_dir) if uploads_dir else UPLOADS_DIR
    images: list[Path] = []
    values = paths if isinstance(paths, (list, tuple)) else [paths] if paths else []
    for raw in values:
        text = str(raw or "").strip()
        if not text:
            continue
        path = _upload_file(text, uploads_dir)
        if path is None:
            # 少数历史记录只存文件名（没有 /static/uploads/ 前缀），按上传目录兜底。
            name = Path(text.replace("\\", "/")).name
            try:
                candidate = (root / name).resolve()
            except OSError:
                candidate = None
            if candidate is not None and candidate.is_file():
                path = candidate
        if path is not None and path.name not in {item.name for item in images}:
            images.append(path)
    return images


def _strip_tags(raw: str) -> str:
    return re.sub(r"<[^>]+>", "", str(raw or "")).strip()


def _date_range_label(dates: list[str]) -> str:
    """信息条里的日期：同年省略重复年份，避免单元格内换行。"""

    if not dates:
        return "未标注日期"
    if len(dates) == 1:
        return dates[0]
    first, last = dates[0], dates[-1]
    if first[:4] == last[:4]:
        return f"{first} ~ {last[5:]}"
    return f"{first} ~ {last}"


def _provenance(entry: dict) -> str:
    """只给短区名（一模「宝山」等）保留出处；每日作业题包名太长不重复。"""

    district = str(entry.get("district_name") or "").strip()
    if not district or len(district) > 8:
        return ""
    date_text = str(entry.get("submitted_at") or "")[:10]
    return "" if (date_text and date_text in district) else district


OPTION_MARKER = re.compile(r"^\s*[A-D]\s*[.．、]\s*")


def _options_html_fragments(raw: str) -> list[dict]:
    """把一模的「A．…\tB．…」单串选项拆成四格，方便按每日作业版式双列排。"""

    text = str(raw or "").strip()
    if not text:
        return []
    chunks = [part for part in re.split(r"\t+|\s{2,}", text) if part.strip()]
    if len(chunks) < 2:
        chunks = [part for part in re.split(r"(?=(?<![A-Za-z])[A-D]\s*[.．、])", text) if part.strip()]
    fragments: list[dict] = []
    for chunk in chunks:
        body = OPTION_MARKER.sub("", chunk).strip()
        if body:
            fragments.append({"markdown": "", "html": body})
    return fragments


def _type_label(entry: dict, *, has_choices: bool) -> str:
    if has_choices:
        return "选择题"
    kind = str(entry.get("question_type") or "").strip().lower()
    if kind in TYPE_LABELS:
        return TYPE_LABELS[kind]
    return "填空题" if "fill" in kind else "解答题"


def _worksheet_item(entry: dict, *, include_answers: bool, uploads_dir=None,
                    student_spacing: bool = False) -> dict:
    """Homepage wrong-book entry → 每日作业版式 item。"""

    from mathbank.worksheet_docx import estimate_work_lines

    stem_markdown = str(entry.get("stem_markdown") or "").strip()
    stem_html = "" if stem_markdown else str(entry.get("stem_html") or "").strip()
    options_markdown = [
        line.strip()
        for line in str(entry.get("options_markdown") or "").splitlines()
        if line.strip()
    ]
    options_html = str(entry.get("options_html") or "").strip()
    choices: list = list(options_markdown) if options_markdown else _options_html_fragments(options_html)
    options_html = "" if options_markdown else options_html

    answer_markdown = str(entry.get("answer_markdown") or "").strip()
    answer_html = str(entry.get("answer_html") or "").strip()
    explanation_markdown = str(entry.get("explanation_markdown") or "").strip()
    explanation_html = str(entry.get("explanation_html") or "").strip()

    # 题干/选项的图跟着题目走；答案与解析里的图只在教师版出现。
    images = _markdown_images("\n".join([stem_markdown, *options_markdown]), uploads_dir)
    seen_names = {path.name for path in images}
    if include_answers:
        for path in _markdown_images("\n".join([answer_markdown, explanation_markdown]), uploads_dir):
            if path.name not in seen_names:
                images.append(path)
                seen_names.add(path.name)
    # 题干写「如图」但配图登记在题库 image_paths（没写进 Markdown）的题也要带图。
    # 答案里引用过的图是答案配图（如加了辅助线的版本），学生版不能画出来。
    answer_text = "\n".join([answer_markdown, explanation_markdown])
    for path in _registered_images(entry.get("image_paths"), uploads_dir):
        if path.name in seen_names or path.name in answer_text:
            continue
        images.append(path)
        seen_names.add(path.name)
    has_choices = bool(choices)
    if include_answers and not student_spacing:
        work_text = " ".join([answer_markdown, _strip_tags(answer_html), explanation_markdown])
        work_lines = estimate_work_lines(work_text, minimum=2 if has_choices else 3, maximum=6)
    else:
        # 学生版、以及教师版「答案集中卷末」的前半部分都按学生卷面留作答线。
        work_lines = 2 if has_choices else 3

    return {
        "number": int(entry.get("question_number") or 0) or None,
        "type_label": _type_label(entry, has_choices=has_choices),
        "stem_markdown": stem_markdown,
        "stem_html": stem_html,
        "choices": choices,
        "choices_html": "" if choices else options_html,
        "images": images,
        "provenance": _provenance(entry),
        "answer_label": "正确答案：",
        "answer_markdown": answer_markdown if include_answers else "",
        "answer_html": answer_html if include_answers else "",
        "explain_label": "解析：",
        "explain_markdown": explanation_markdown if include_answers else "",
        "explain_html": explanation_html if include_answers else "",
        "student_answer": str(entry.get("student_answer") or "").strip() if include_answers else "",
        # 老师逐题写的批注：只在教师版（含答案）出现，学生版是空白卷，不能印批注。
        "teacher_note": str(entry.get("teacher_note") or "").strip() if include_answers else "",
        "work_lines": work_lines,
    }


def build_wrong_docx(
    student_name: str,
    items: list[dict],
    *,
    include_answers: bool = True,
    title_label: str = "2026 上海一模",
    archive_label: str = "",
    uploads_dir=None,
    diagnostics: dict | None = None,
    answer_layout: str = "inline",
    student_qr: bool = False,
) -> bytes:
    """Build the wrong-book Word document in the 每日作业 worksheet layout.

    ``answer_layout`` 只对教师版生效：``inline`` 每题后印答案（默认），
    ``end`` 把答案与解析集中到卷末，卷面前半部分按学生版留作答线。

    ``student_qr=True`` 在**学生版**首页标题右侧印学生入口二维码（作业卷子首页
    那张小码的 Word 版）：老师把这份空白卷打印给学生的同时就能扫码上传重做。
    """

    from mathbank.worksheet_docx import ANSWER_LAYOUT_END, build_worksheet_document, normalize_answer_layout

    if not items:
        raise ValueError("当前没有可导出的作业错题")

    is_daily = any(str(entry.get("stem_markdown") or "").strip() for entry in items)
    # 大题作业复用同一套错题本排版，但标题要写「作业批改」，不能被当成每日作业。
    if not archive_label:
        archive_label = "每日作业" if is_daily else title_label

    layout = normalize_answer_layout(answer_layout) if include_answers else "inline"
    answers_at_end = include_answers and layout == ANSWER_LAYOUT_END
    worksheet_items = [
        _worksheet_item(
            entry,
            include_answers=include_answers,
            uploads_dir=uploads_dir,
            student_spacing=answers_at_end,
        )
        for entry in items
    ]
    # 一模存档的题号就是卷面题号（16、18…），必须原样保留；每日作业本身就是 1..N。
    for index, item in enumerate(worksheet_items, start=1):
        if not item.get("number"):
            item["number"] = index
    # 同一次导出的错题可能来自多份卷子：按「选择 → 填空 → 解答」再按题号排，
    # 题型栏才不会在纸上反复出现，也与原卷的题目顺序一致。
    worksheet_items.sort(key=lambda item: (TYPE_ORDER.get(item.get("type_label"), 9), item.get("number") or 0))

    if not include_answers:
        suffix = "（学生版）"
        detail = "学生版 · 供重做"
    elif answers_at_end:
        suffix = "（答案卷末）"
        detail = "教师版 · 答案与解析集中在卷末"
    else:
        suffix = ""
        detail = "教师版 · 含答案与解析"
    date_text = _date_range_label(
        sorted({str(entry.get("submitted_at") or "")[:10] for entry in items} - {""})
    )
    header_qr, header_qr_caption = None, ""
    if student_qr and not include_answers:
        from mathbank import student_entry

        try:
            # 与作业 PDF 共用同一份按地址缓存的码（uploads/written/_assets），
            # 换地址才会多一张图；UPLOADS_DIR 在函数内取，测试里 monkeypatch 也生效。
            header_qr, _url = student_entry.cached_qr(Path(UPLOADS_DIR) / "written" / "_assets")
        except Exception:  # noqa: BLE001 - 少一个码不拦导出
            header_qr = None
        if header_qr is not None:
            header_qr_caption = "扫码上传作业"
    document, _diagnostics = build_worksheet_document(
        kicker="WRONG BOOK",
        title=f"{student_name} · {archive_label}错题本{suffix}",
        subtitle=f"{detail} · 共 {len(worksheet_items)} 题",
        meta=[
            ("姓名：", student_name),
            ("日期：", date_text),
            ("错题：", f"{len(worksheet_items)} 道"),
        ],
        items=worksheet_items,
        include_answers=include_answers,
        footer_label=f"{archive_label}错题本",
        html_root=RESOURCE_DIR,
        diagnostics=diagnostics,
        answer_layout=layout,
        header_qr=header_qr,
        header_qr_caption=header_qr_caption,
    )
    return document