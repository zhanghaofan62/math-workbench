"""Handout export API: inspect or package one explicitly selected local output directory."""
from __future__ import annotations

import datetime as dt
import io
import re
import zipfile
from pathlib import Path

KIND_LABELS = {"student": "学生版", "teacher": "教师版"}
FORMAT_LABELS = {"docx": "Word", "pdf": "PDF"}
FORMAT_MEDIA = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
}

INVALID_RE = re.compile(r'[\\/:*?"<>|\r\n\t]+')
LEVEL_RE = re.compile(r"[（(][^（）()]*[)）]\s*$")


def safe_name(text: str, limit: int = 0) -> str:
    """清掉 Windows 文件名禁用字符，压掉多余空白。"""
    name = INVALID_RE.sub("-", str(text or ""))
    name = re.sub(r"\s+", " ", name).strip(" .-_")
    if limit and len(name) > limit:
        name = name[:limit].rstrip(" .-_")
    return name


def short_topic(title: str, limit: int = 30) -> str:
    """取标题里的第一个主题；多于一个主题时加「等」，并去掉末尾难度。"""
    text = LEVEL_RE.sub("", str(title or "").strip())
    parts = [part.strip() for part in re.split(r"[、，,]", text) if part.strip()]
    if not parts:
        return "数学讲义"
    topic = parts[0]
    if len(parts) > 1:
        topic += "等"
    return safe_name(topic, limit) or "数学讲义"


def lesson_stem(student: str, grade: str, title: str) -> str:
    student_part = safe_name(student) or "学生"
    grade_part = f"{safe_name(grade)}数学讲义" if safe_name(grade) else "数学讲义"
    return f"{student_part}-{grade_part}-{short_topic(title)}"


def scan(out_dir) -> dict:
    """扫描目录里实际存在的学生版/教师版文件。"""
    out = Path(out_dir)
    files: dict[str, dict[str, Path]] = {}
    for kind in ("student", "teacher"):
        files[kind] = {}
        for fmt in ("docx", "pdf"):
            path = out / f"{kind}.{fmt}"
            if path.is_file() and not path.is_symlink():
                files[kind][fmt] = path
    return files


def page_count(out_dir, kind: str) -> int:
    """页数优先读 PDF 本身（PDF 改成首次下载时生成）；老产物退回预览图数量。"""
    pdf = Path(out_dir) / f"{kind}.pdf"
    if pdf.is_file() and not pdf.is_symlink():
        try:
            import pymupdf

            with pymupdf.open(pdf) as document:
                return int(document.page_count)
        except Exception:  # noqa: BLE001 - 页数只是展示信息，读不到就退回预览图
            pass
    folder = Path(out_dir) / f"preview_{kind}"
    if folder.is_dir() and not folder.is_symlink():
        return len(list(folder.glob("p*.png")))
    return 0


def describe(out_dir, student: str, grade: str, title: str,
             lesson_date: str = "") -> dict:
    """导出清单：文件名、每版每格式的绝对路径、页数。"""
    files = scan(out_dir)
    return {
        "ok": True,
        "out_dir": str(Path(out_dir)),
        "stem": lesson_stem(student, grade, title),
        "student": student or "",
        "grade": grade or "",
        "title": title or "",
        "lesson_date": lesson_date or "",
        "files": {kind: {fmt: str(path) for fmt, path in item.items()}
                  for kind, item in files.items()},
        "pages": {kind: page_count(out_dir, kind) for kind in ("student", "teacher")},
    }


def _build_note(meta: dict, entries: list) -> str:
    lines = [
        f"{meta.get('student') or '学生'} · {meta.get('grade') or ''}数学讲义",
        f"主题：{meta.get('title') or ''}",
    ]
    if meta.get("lesson_date"):
        lines.append(f"日期：{meta['lesson_date']}")
    lines.append("")
    for kind in ("student", "teacher"):
        prefix = meta["stem"] + f"（{KIND_LABELS[kind]}）"
        kind_entries = [arcname for _source, arcname in entries if arcname.startswith(prefix)]
        if not kind_entries:
            continue
        pages = meta["pages"].get(kind) or 0
        lines.append(f"{KIND_LABELS[kind]}：{pages} 页" if pages else f"{KIND_LABELS[kind]}：")
        for arcname in kind_entries:
            lines.append(f"  · {arcname}")
        lines.append("")
    lines.append(f"打包时间：{dt.datetime.now().strftime('%Y-%m-%d %H:%M')}")
    return "\n".join(lines) + "\n"


def package(out_dir, student: str, grade: str, title: str,
            lesson_date: str = "") -> tuple[bytes, str, dict]:
    """把学生版+教师版（Word/PDF）打成一个 zip，返回 (bytes, 文件名, 清单)。"""
    meta = describe(out_dir, student, grade, title, lesson_date)
    entries: list[tuple[Path, str]] = []
    for kind in ("student", "teacher"):
        for fmt in ("docx", "pdf"):
            raw = meta["files"][kind].get(fmt)
            if raw:
                entries.append((Path(raw), f"{meta['stem']}（{KIND_LABELS[kind]}）.{fmt}"))
    if not entries:
        raise FileNotFoundError(f"目录里没有可导出的学生版/教师版文件：{out_dir}")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, arcname in entries:
            archive.write(path, arcname)
        archive.writestr("使用说明.txt", _build_note(meta, entries).encode("utf-8-sig"))
    return buffer.getvalue(), f"{meta['stem']}.zip", meta


def write_package(out_dir, target: str, student: str, grade: str, title: str,
                  lesson_date: str = "") -> tuple[str, dict]:
    data, name, meta = package(out_dir, student, grade, title, lesson_date)
    target_path = Path(target)
    if target_path.is_dir():
        target_path = target_path / name
    target_path.parent.mkdir(parents=True, exist_ok=True)
    with target_path.open("xb") as file:
        file.write(data)
    return str(target_path), meta
