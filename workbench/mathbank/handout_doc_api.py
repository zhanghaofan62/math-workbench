# -*- coding: utf-8 -*-
"""文档讲义服务层：外部机构 Word → **我的讲义格式**（入库 + 转成 Word/PDF）。

和 ``handout_api`` 只差「题从哪来」：那边来自题库，这里来自老师上传的 Word，
落 ``handout_doc_units`` / ``handout_doc_items``，**不录题、不进题库**（没有
题库题号，不参与组卷与 BKT）。排版不另做一套：调 ``handout/src/handout`` 的
同一个 ``render.render``（pandoc + reference docx + 标题药丸 / 作答留白 / 导图）。

只从明确配置或同候选内的讲义引擎取资源。
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import sqlite3
import sys
import threading
import time
from pathlib import Path

BANK_ROOT = Path(__file__).resolve().parents[1]
FEATURE_DIR = BANK_ROOT / "handout"
UPLOADS_DIR = BANK_ROOT / "static" / "uploads"

LEVELS = ["level_1", "level_2", "level_3", "level_4", "level_5"]
LEVEL_NAMES = {"level_1": "容易", "level_2": "较易", "level_3": "中等",
               "level_4": "较难", "level_5": "难"}
STATUS_LABELS = {"draft": "草稿", "published": "权威版本", "retired": "已被新版取代"}

MAX_UPLOAD_BYTES = 40 * 1024 * 1024
MAX_SECTIONS = 60
MAX_ITEMS = 600

_ENGINE_LOCK = threading.Lock()
_ENGINE: dict = {}          # {"root": Path, "kind": "prod"|"dev", "module": docimport}


# ---------------------------------------------------------------------------
# 基础
# ---------------------------------------------------------------------------
def _db_path() -> Path:
    from mathbank import paths

    return Path(paths.PROJECT_ROOT) / "math_question_bank.db"


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_db_path()), timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _now() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _json(raw, fallback):
    try:
        value = json.loads(raw or "")
        return value if isinstance(value, type(fallback)) else fallback
    except (TypeError, ValueError):
        return fallback


def _runtime_dir() -> Path:
    return Path(os.getenv("HANDOUT_DOC_RUNTIME") or (BANK_ROOT / ".system_generated" / "handout_doc"))


def doc_out_dir(unit_id: int) -> Path:
    base = Path(os.getenv("HANDOUT_DOC_OUT") or (BANK_ROOT / "data_backup" / "handout_docs"))
    return base / f"doc_{int(unit_id)}"


# ---------------------------------------------------------------------------
# 讲义引擎定位
# ---------------------------------------------------------------------------
def _candidates() -> list[Path]:
    env = os.getenv("HANDOUT_WORKSPACE")
    roots = [Path(env)] if env else [BANK_ROOT.parent / "handout", FEATURE_DIR]
    result, seen = [], set()
    for root in roots:
        if str(root) in seen:
            continue
        seen.add(str(root))
        if (root / "src" / "handout" / "render.py").is_file():
            result.append(root)
    return result


def _ensure_engine() -> dict:
    """只初始化一次：把引擎的 src 放进 sys.path，并让 config.paths 指向对的库。"""
    with _ENGINE_LOCK:
        if _ENGINE.get("module") is not None:
            return _ENGINE
        candidates = _candidates()
        if not candidates:
            raise RuntimeError("找不到讲义引擎（HANDOUT_WORKSPACE / handout/），"
                               "无法转换成讲义格式")
        root = candidates[0]
        engine_config, docimport = _import_engine(root)
        if root.resolve() == FEATURE_DIR.resolve():
            data = _dev_engine_config(root)
            # 每个子模块都写过 `from . import config as cfg`，只改 config.paths
            # 不够：compose / docimport / textnorm 各持一份 cfg，要一起换掉。
            for module in _engine_modules():
                module.cfg.paths = lambda data=data: data  # type: ignore[assignment]
            _ENGINE.update({"root": root, "kind": "dev", "module": docimport})
        else:
            engine_config.paths.cache_clear()
            _ENGINE.update({"root": root, "kind": "prod", "module": docimport})
        return _ENGINE


def _import_engine(root: Path):
    """开发检出的 src/ 不是包，只能把它的父目录放进 sys.path 再按 src.handout 导入。"""
    import types

    # src/ 没有 __init__.py（不是常规包），项目平时直接把 src/ 放进 sys.path。
    # 这里有多个引擎工作区时，按绝对位置登记成命名空间包，免得 import 串到别处。
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    package = sys.modules.get("src")
    package_path = list(getattr(package, "__path__", []) or [])
    if str(root / "src") not in package_path:
        package_path.insert(0, str(root / "src"))
    if package is None:
        package = types.ModuleType("src")
        sys.modules["src"] = package
    package.__path__ = package_path  # type: ignore[attr-defined]
    sys.path.insert(0, str(root / "src"))
    from src.handout import config as engine_config  # noqa: WPS433 - 延迟导入
    from src.handout import docimport  # noqa: WPS433

    return engine_config, docimport


def _engine_modules() -> list:
    """引擎包里所有持有 ``cfg`` 的子模块（各自写过 from . import config as cfg）。"""
    return [module for name, module in list(sys.modules.items())
            if name.startswith("src.handout.")
            and hasattr(module, "cfg") and hasattr(module.cfg, "paths")]


def _engine():
    return _ensure_engine()["module"]


def _engine_info() -> dict:
    _ensure_engine()
    return {"root": str(_ENGINE.get("root") or ""), "kind": _ENGINE.get("kind") or ""}


def _dev_engine_config(root: Path) -> dict:
    """开发检出的 paths.json 写死了 Windows 路径：换成本机路径，但保留它的主题。"""
    try:
        config = json.loads((root / "config" / "paths.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        config = {}
    runtime = _runtime_dir()
    build_dir = runtime / "build"
    build_dir.mkdir(parents=True, exist_ok=True)
    pandoc = shutil.which("pandoc") or config.get("pandoc") or "pandoc"
    config.update({
        "root": str(root),
        "bank_root": str(BANK_ROOT),
        "db_path": str(_db_path()),
        "uploads": str(UPLOADS_DIR),
        "python": sys.executable,
        "pandoc": str(pandoc),
        "build_dir": str(build_dir),
        "out_dir": str(runtime / "out"),
        "assets_dir": str(root / "assets"),
        "figs_dir": str(root / "assets" / "figs"),
        "theme": "config/theme_v1.json",
        "reference_docx": str(build_dir / "reference_violet.docx"),
    })
    (runtime / "paths.json").write_text(json.dumps(config, ensure_ascii=False, indent=2),
                                        encoding="utf-8")
    return config


def engine_status() -> dict:
    try:
        info = _engine_info()
        return {"ok": True, **info}
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "error": f"{type(error).__name__}: {error}"}


# ---------------------------------------------------------------------------
# 入库数据
# ---------------------------------------------------------------------------
def _work_lines(item: dict) -> int:
    try:
        from src.handout import docimport  # noqa: WPS433
        lines = docimport.compose.estimate_work_lines(docimport.doc_question(item), "variant")
        return max(0, int(lines))
    except Exception:  # noqa: BLE001 - 留白估算失败用默认值
        return 6


def _unit_row(conn, unit_id: int):
    return conn.execute("SELECT * FROM handout_doc_units WHERE id = ?", (int(unit_id),)).fetchone()


def _items_of(conn, unit_id: int) -> list:
    items = []
    for item in conn.execute(
        "SELECT * FROM handout_doc_items WHERE unit_id = ? ORDER BY order_index, id",
        (int(unit_id),),
    ).fetchall():
        payload = dict(item)
        payload["images"] = _json(payload.pop("images_json", "[]"), [])
        items.append(payload)
    return items


def _unit_payload(row) -> dict:
    unit = dict(row)
    unit["materials"] = _json(unit.pop("concept_ids_json", "[]"), [])
    unit["concept_names"] = _json(unit.pop("concept_names_json", "[]"), [])
    unit["level_name"] = LEVEL_NAMES.get(unit.get("level_band") or "", "")
    unit["status_label"] = STATUS_LABELS.get(unit.get("status") or "", unit.get("status") or "")
    return unit


# ---------------------------------------------------------------------------
# 上传解析
# ---------------------------------------------------------------------------
def parse_upload(filename: str, data: bytes) -> dict:
    from mathbank import handout_docx

    lowered = (filename or "").lower()
    if lowered.endswith(".doc") and not lowered.endswith(".docx"):
        raise ValueError("旧版 .doc 不支持直接读取，请在 Word 里另存为 .docx 再上传")
    if not lowered.endswith(".docx"):
        raise ValueError("只支持 Word 文件（.docx）")
    if not data:
        raise ValueError("上传的是空文件")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError(f"文件太大（上限 {MAX_UPLOAD_BYTES // 1024 // 1024}MB）")
    folder = f"doc_{dt.datetime.now().strftime('%Y%m%d%H%M%S')}_{os.getpid()}"
    os.makedirs(UPLOADS_DIR, exist_ok=True)
    parsed = handout_docx.parse_docx(data, str(UPLOADS_DIR), subdir=folder)
    sections = [section.to_dict() for section in parsed.sections]
    return {
        "ok": True,
        "source_file": filename,
        "raw_dir": folder,
        "paragraphs": parsed.paragraphs,
        "images": parsed.images,
        "warnings": parsed.warnings,
        "sections": sections,
        "section_count": len(sections),
        "question_count": sum(len(section["questions"]) for section in sections),
        "doc_title": parsed.title,
        "suggested_title": parsed.title or _suggest_title(sections, filename),
        "markdown": _engine().doc_markdown(
            {"title": _suggest_title(sections, filename), "preamble": ""},
            [question for section in sections for question in section["questions"]],
            teacher=False),
    }


def _suggest_title(sections: list, filename: str) -> str:
    for section in sections:
        title = str(section.get("title") or "").strip()
        if title:
            return title
    return os.path.splitext(os.path.basename(filename or ""))[0] or "文档讲义"


# ---------------------------------------------------------------------------
# 保存 / 列表 / 详情
# ---------------------------------------------------------------------------
def _clean_items(raw_items) -> list:
    items = []
    for raw in raw_items or []:
        if not isinstance(raw, dict):
            continue
        stem = str(raw.get("stem") or "").strip()
        answer = str(raw.get("answer") or "").strip()
        analysis = str(raw.get("analysis") or "").strip()
        if not stem and not answer:
            continue
        # 题干里的图片就是真相：老师可能在导入页改过题干，前端带回的 images 不一定全
        found = re.findall(r"!\[[^\]]*\]\((/static/uploads/[^)]+)\)", stem)
        images = found + [str(path) for path in (raw.get("images") or [])
                          if str(path).startswith("/static/uploads/")]
        items.append({
            "label": str(raw.get("label") or "").strip(),
            "stem": stem,
            "answer": answer,
            "analysis": analysis,
            "images": list(dict.fromkeys(images)),
            "difficulty_hint": str(raw.get("difficulty_hint") or "").strip(),
        })
        if len(items) >= MAX_ITEMS:
            break
    return items


def _fingerprint(items: list) -> str:
    return _engine().content_fingerprint(items)


def save_unit(payload: dict) -> dict:
    """导入页校对后的「节 + 题」入库（草稿，或直接发布为权威版本）。"""
    title = str(payload.get("title") or "").strip()
    raw_sections = payload.get("sections") or []
    if not title:
        raise ValueError("讲义标题不能为空")
    if not isinstance(raw_sections, list) or not raw_sections:
        raise ValueError("没有可入库的章节")
    if len(raw_sections) > MAX_SECTIONS:
        raise ValueError(f"章节太多（上限 {MAX_SECTIONS}），请先拆分 Word 再导入")
    band = str(payload.get("level_band") or "level_3")
    if band not in LEVELS:
        raise ValueError("程度只能是「容易 / 较易 / 中等 / 较难 / 难」五档")
    publish = str(payload.get("status") or "") == "published"
    grade = str(payload.get("grade") or "").strip()
    org = str(payload.get("source_org") or "").strip()
    source_file = str(payload.get("source_file") or "").strip()
    raw_dir = str(payload.get("raw_dir") or "").strip()
    concept_names = [str(name).strip() for name in (payload.get("concept_names") or [])
                     if str(name).strip()]
    now = _now()
    conn = _conn()
    created = []
    try:
        for raw_section in raw_sections:
            section = raw_section if isinstance(raw_section, dict) else {}
            items = _clean_items(section.get("questions"))
            if not items:
                continue
            section_title = str(section.get("title") or "").strip() or title
            fingerprint = _fingerprint(items)
            row = conn.execute(
                "SELECT id, version FROM handout_doc_units WHERE fingerprint = ?"
                " ORDER BY version DESC LIMIT 1", (fingerprint,)).fetchone()
            if row is not None:
                unit_id = int(row["id"])
                conn.execute(
                    "UPDATE handout_doc_units SET title=?, grade=?, source_org=?, source_file=?,"
                    " level_band=?, question_count=?, raw_dir=?, updated_at=? WHERE id=?",
                    (section_title, grade, org, source_file, band, len(items), raw_dir, now, unit_id),
                )
                conn.execute("DELETE FROM handout_doc_items WHERE unit_id = ?", (unit_id,))
                version = int(row["version"] or 1)
            else:
                cursor = conn.execute(
                    "INSERT INTO handout_doc_units (title, grade, scope, kind, source_org,"
                    " source_file, outline_scope, concept_ids_json, concept_names_json, level_band,"
                    " question_count, status, version, fingerprint, raw_dir, created_at, updated_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (section_title, grade, "doc", str(section.get("kind") or "section"), org,
                     source_file, str(payload.get("outline_scope") or "k12"), "[]",
                     json.dumps(concept_names, ensure_ascii=False), band, len(items), "draft",
                     1, fingerprint, raw_dir, now, now),
                )
                unit_id = int(cursor.lastrowid)
                version = 1
            for index, item in enumerate(items, 1):
                conn.execute(
                    "INSERT INTO handout_doc_items (unit_id, order_index, label, stem, answer,"
                    " analysis, images_json, difficulty_hint, work_lines, created_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (unit_id, index, item["label"], item["stem"], item["answer"], item["analysis"],
                     json.dumps(item["images"], ensure_ascii=False), item["difficulty_hint"],
                     _work_lines(item), now),
                )
            created.append({"unit_id": unit_id, "title": section_title,
                            "question_count": len(items), "version": version})
        if not created:
            raise ValueError("所有章节都是空的：没有题干或答案可入库")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    result = {"ok": True, "units": created}
    if publish:
        result["published"] = [publish_unit(item["unit_id"]) for item in created]
    return result


def list_units(status: str = "", keyword: str = "", limit: int = 200) -> dict:
    conn = _conn()
    try:
        where, args = [], []
        if status in ("draft", "published", "retired"):
            where.append("status = ?")
            args.append(status)
        if keyword:
            where.append("(title LIKE ? OR source_org LIKE ? OR source_file LIKE ?"
                         " OR concept_names_json LIKE ?)")
            like = f"%{keyword}%"
            args.extend([like, like, like, like])
        sql = "SELECT * FROM handout_doc_units"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += (" ORDER BY CASE status WHEN 'published' THEN 0 WHEN 'draft' THEN 1 ELSE 2 END,"
                " updated_at DESC, id DESC LIMIT ?")
        args.append(max(1, min(500, int(limit))))
        items = [_unit_payload(row) for row in conn.execute(sql, args).fetchall()]
        stats = {row["status"]: row["count"] for row in conn.execute(
            "SELECT status, COUNT(*) AS count FROM handout_doc_units GROUP BY status").fetchall()}
        total = conn.execute("SELECT COUNT(*) FROM handout_doc_items").fetchone()[0]
        return {"items": items, "stats": stats, "total_questions": int(total),
                "levels": [{"key": key, "name": LEVEL_NAMES[key]} for key in LEVELS],
                "engine": _engine_info()}
    finally:
        conn.close()


def unit_detail(unit_id: int) -> dict | None:
    conn = _conn()
    try:
        row = _unit_row(conn, unit_id)
        if row is None:
            return None
        unit = _unit_payload(row)
        items = _items_of(conn, unit_id)
        unit["items"] = items
        engine = _engine()
        unit["markdown"] = engine.doc_markdown(unit, items, teacher=False)
        unit["markdown_teacher"] = engine.doc_markdown(unit, items, teacher=True)
        lesson = conn.execute(
            "SELECT id FROM handout_lessons WHERE intake_json LIKE ? ORDER BY id DESC LIMIT 1",
            (f'%"unit_id": {int(unit_id)},%',),
        ).fetchone()
        if lesson is None:
            lesson = conn.execute(
                "SELECT id FROM handout_lessons WHERE intake_json LIKE ? ORDER BY id DESC LIMIT 1",
                (f'%"unit_ids": [{int(unit_id)}]%',),
            ).fetchone()
        unit["lesson_id"] = int(lesson["id"]) if lesson is not None else None
        unit["render"] = render_state(unit_id)
        return unit
    finally:
        conn.close()


def update_unit(unit_id: int, payload: dict) -> dict:
    fields, args = [], []
    for key, column in (("title", "title"), ("grade", "grade"), ("source_org", "source_org"),
                        ("source_file", "source_file")):
        if key in payload:
            fields.append(f"{column} = ?")
            args.append(str(payload.get(key) or "").strip())
    if "level_band" in payload:
        band = str(payload.get("level_band") or "")
        if band not in LEVELS:
            raise ValueError("程度只能是五档之一")
        fields.append("level_band = ?")
        args.append(band)
    if "concept_names" in payload:
        names = [str(name).strip() for name in (payload.get("concept_names") or [])
                 if str(name).strip()]
        fields.append("concept_names_json = ?")
        args.append(json.dumps(names, ensure_ascii=False))
    if not fields:
        return {"ok": True, "changed": 0}
    fields.append("updated_at = ?")
    args.extend([_now(), int(unit_id)])
    conn = _conn()
    try:
        if _unit_row(conn, unit_id) is None:
            raise LookupError("讲义不存在")
        conn.execute(f"UPDATE handout_doc_units SET {', '.join(fields)} WHERE id = ?", args)
        conn.commit()
        return {"ok": True, "changed": 1}
    finally:
        conn.close()


def update_items(unit_id: int, items: list) -> dict:
    """导入页「保存修改」：整份题单重写（题干 / 答案 / 解析 / 标签 / 配图）。"""
    cleaned = _clean_items(items)
    if not cleaned:
        raise ValueError("题单不能为空")
    conn = _conn()
    try:
        if _unit_row(conn, unit_id) is None:
            raise LookupError("讲义不存在")
        conn.execute("DELETE FROM handout_doc_items WHERE unit_id = ?", (int(unit_id),))
        now = _now()
        for index, item in enumerate(cleaned, 1):
            conn.execute(
                "INSERT INTO handout_doc_items (unit_id, order_index, label, stem, answer,"
                " analysis, images_json, difficulty_hint, work_lines, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (int(unit_id), index, item["label"], item["stem"], item["answer"],
                 item["analysis"], json.dumps(item["images"], ensure_ascii=False),
                 item["difficulty_hint"], _work_lines(item), now),
            )
        conn.execute(
            "UPDATE handout_doc_units SET question_count=?, fingerprint=?, updated_at=? WHERE id=?",
            (len(cleaned), _fingerprint(cleaned), now, int(unit_id)),
        )
        conn.commit()
    finally:
        conn.close()
    render_in_background(int(unit_id))
    return {"ok": True, "question_count": len(cleaned)}


def publish_unit(unit_id: int) -> dict:
    """发布为权威版本：同一内容指纹只留一个 published。"""
    conn = _conn()
    try:
        row = _unit_row(conn, unit_id)
        if row is None:
            return {"ok": False, "error": "讲义不存在"}
        now = _now()
        conn.execute(
            "UPDATE handout_doc_units SET status='retired', updated_at=?"
            " WHERE fingerprint=? AND status='published' AND id<>?",
            (now, row["fingerprint"], int(unit_id)),
        )
        conn.execute("UPDATE handout_doc_units SET status='published', updated_at=? WHERE id=?",
                     (now, int(unit_id)))
        conn.commit()
        return {"ok": True, "unit_id": int(unit_id), "title": row["title"],
                "version": int(row["version"] or 1)}
    finally:
        conn.close()


def delete_unit(unit_id: int) -> dict:
    """删除文档讲义，并删掉由它生成的讲义记录（不删题库里的任何题）。"""
    conn = _conn()
    try:
        row = _unit_row(conn, unit_id)
        if row is None:
            raise LookupError("讲义不存在")
        lessons = []
        for lesson in conn.execute("SELECT id, intake_json FROM handout_lessons").fetchall():
            intake = _json(lesson["intake_json"], {})
            doc = intake.get("doc") if isinstance(intake, dict) else None
            if isinstance(doc, dict) and int(unit_id) in [
                    int(value) for value in (doc.get("unit_ids") or []) if str(value).isdigit()]:
                lessons.append(int(lesson["id"]))
        for lesson_id in lessons:
            conn.execute("DELETE FROM handout_notes WHERE lesson_id = ?", (lesson_id,))
            conn.execute("DELETE FROM handout_lessons WHERE id = ?", (lesson_id,))
        conn.execute("DELETE FROM handout_doc_items WHERE unit_id = ?", (int(unit_id),))
        conn.execute("DELETE FROM handout_doc_units WHERE id = ?", (int(unit_id),))
        conn.commit()
        return {"deleted": True, "unit_id": int(unit_id), "title": row["title"],
                "lessons_deleted": lessons}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 转换（我的讲义格式 → Word / PDF）
# ---------------------------------------------------------------------------
def render_doc_unit(unit_id: int, teacher: bool = False) -> dict:
    conn = _conn()
    try:
        row = _unit_row(conn, unit_id)
        if row is None:
            return {"ok": False, "error": "讲义不存在"}
        unit = _unit_payload(row)
        items = _items_of(conn, unit_id)
    finally:
        conn.close()
    if not items:
        return {"ok": False, "error": "这份讲义还没有题"}
    out_dir = doc_out_dir(unit_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = "teacher" if teacher else "student"
    try:
        engine = _engine()
        markdown = engine.doc_markdown(unit, items, teacher=teacher)
        info = engine.render_doc_markdown(markdown, str(out_dir), tag,
                                          f"文档讲义｜{unit['title']}", unit["title"])
    except Exception as error:  # noqa: BLE001 - 渲染失败要回给页面，不能 500 掉整页
        return {"ok": False, "error": f"{type(error).__name__}: {error}"}
    return {"ok": True, "docx": info.get("docx") or "", "pdf": info.get("pdf") or "",
            "pages": info.get("pages") or 0, "out_dir": str(out_dir), "tag": tag}


_REBUILD_LOCK = threading.Lock()
_REBUILD_PENDING: set = set()
_REBUILD_ACTIVE: set = set()
_REBUILD_RESULT: dict = {}


def render_in_background(unit_id: int, teacher: bool = False) -> None:
    """后台渲染（保存后自动调用）；同一份讲义连点合并成一次。"""
    key = (int(unit_id), bool(teacher))

    def worker() -> None:
        with _REBUILD_LOCK:
            if key in _REBUILD_ACTIVE:
                _REBUILD_PENDING.add(key)
                return
            _REBUILD_ACTIVE.add(key)
        while True:
            try:
                result = render_doc_unit(key[0], teacher=key[1])
            except Exception as error:  # noqa: BLE001
                result = {"ok": False, "error": str(error)}
            _REBUILD_RESULT[key] = {**result, "at": time.time()}
            with _REBUILD_LOCK:
                if key in _REBUILD_PENDING:
                    _REBUILD_PENDING.discard(key)
                    continue
                _REBUILD_ACTIVE.discard(key)
                return

    threading.Thread(target=worker, name=f"doc-render-{unit_id}", daemon=True).start()


def render_state(unit_id: int) -> dict:
    key = (int(unit_id), False)
    active = key in _REBUILD_ACTIVE
    out_dir = doc_out_dir(unit_id)
    files = sorted(path.name for path in out_dir.glob("*")) if out_dir.is_dir() else []
    result = _REBUILD_RESULT.get(key)
    return {"rendering": active, "student": result, "files": files,
            "out_dir": str(out_dir), "engine": engine_status()}


# ---------------------------------------------------------------------------
# 文档讲义 → 一份讲义记录（进备课台 / 讲义记录）
# ---------------------------------------------------------------------------
def generate_lesson(payload: dict) -> dict:
    unit_ids = [int(value) for value in (payload.get("unit_ids") or []) if str(value).isdigit()]
    if not unit_ids:
        raise ValueError("先选择要出成讲义的文档讲义")
    student = str(payload.get("student_name") or "").strip()
    grade = str(payload.get("grade") or "").strip()
    lesson_date = str(payload.get("lesson_date") or dt.date.today().isoformat())
    now = _now()
    conn = _conn()
    try:
        titles, units = [], []
        for unit_id in unit_ids:
            row = _unit_row(conn, unit_id)
            if row is None:
                raise LookupError(f"文档讲义 #{unit_id} 不存在")
            unit = _unit_payload(row)
            titles.append(str(unit["title"] or "文档讲义"))
            items = _items_of(conn, unit_id)
            units.append({"unit_id": int(unit_id), "title": unit["title"],
                          "level_band": unit["level_band"],
                          "items": [{"label": item["label"], "stem": item["stem"],
                                     "answer": item["answer"], "analysis": item["analysis"],
                                     "images": item["images"]} for item in items]})
        title = "、".join(titles)
        review = {"mode": "doc", "unit_ids": unit_ids, "units": units}
        intake = {"mode": "doc", "doc": {"unit_id": unit_ids[0], "unit_ids": unit_ids,
                                         "title": title}}
        cursor = conn.execute(
            "INSERT INTO handout_lessons (student_id, student_name, grade, title, lesson_date,"
            " unit_ids_json, review_json, intake_json, overrides_json, status, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (None, student or "匿名", grade, title, lesson_date, "[]",
             json.dumps(review, ensure_ascii=False), json.dumps(intake, ensure_ascii=False),
             "{}", "draft", now, now),
        )
        lesson_id = int(cursor.lastrowid)
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "lesson_id": lesson_id, "title": title,
            "prep_url": f"/handout-prep?lesson={lesson_id}"}


# ---------------------------------------------------------------------------
# 题库新录的题 → 该知识点的权威版本（补题后直接发布）
# ---------------------------------------------------------------------------
STEP_LABELS = {"concept_check": "概念辨析", "example": "例题详解", "variant": "变式训练"}


def normalize_scope(value) -> str:
    """把前端传来的大纲名收敛成 k12 / outline / custom。"""
    from mathbank import handout_api

    return handout_api.normalize_outline_scope(value)


def concept_meta(concept_id: str, scope: str) -> dict:
    """公开版：校验知识点并取名称（给 main 的补题接口用）。"""
    return _concept_meta(concept_id, scope)


def polish_band(tier: str) -> str:
    return _polish_tier(tier)[1]


def _concept_meta(concept_id: str, scope: str) -> dict:
    """校验知识点并取名称（复用打磨页那套校验，避免两处口径不一致）。"""
    from mathbank import handout_api

    return handout_api._polish_concept(scope, concept_id)


def _polish_tier(tier: str) -> tuple[str, str]:
    """程度 → (选题目标档, 权威版本的五档 band)，与打磨页完全一致。"""
    from mathbank import handout_api

    tier = str(tier or "中等").strip()
    if tier not in handout_api.POLISH_TIERS:
        raise ValueError("程度只能是：" + " / ".join(handout_api.POLISH_TIERS))
    _target, _levels, _ban, band = handout_api.POLISH_TIERS[tier]
    return tier, band


def _unit_group_id(conn, concept_id: str):
    """把单元挂到包含这个知识点的章组上（找不到就留空，讲义库会放进未分组）。"""
    for row in conn.execute("SELECT id, concept_ids_json FROM handout_groups").fetchall():
        try:
            ids = json.loads(row["concept_ids_json"] or "[]")
        except (TypeError, ValueError):
            continue
        if concept_id in ids:
            return int(row["id"])
    return None


def _previous_unit_content(conn, concept_id: str, band: str, scope: str) -> dict:
    """沿用现有权威版本的概念讲解，别因为补题把老师打磨好的讲稿弄丢。"""
    row = conn.execute(
        "SELECT content_json FROM handout_units WHERE concept_id = ? AND level_band = ?"
        " AND status = 'published' ORDER BY version DESC LIMIT 1",
        (concept_id, band),
    ).fetchone()
    if row is None:
        return {}
    try:
        content = json.loads(row["content_json"] or "{}")
    except (TypeError, ValueError):
        return {}
    return content if isinstance(content, dict) else {}


def _work_lines_for(question_row: dict) -> int:
    """按题型与答案长度估作答留白（与出卷同一套规则）。"""
    try:
        engine = _engine()
        question = engine.db.Question(
            id=int(question_row["id"]),
            content=question_row["content"] or "",
            question_type=question_row["question_type"] or "",
            difficulty=question_row["difficulty"] or "",
            source=question_row["source"] or "",
            answer_markdown=question_row["answer_markdown"] or "",
            image_paths=_json(question_row.get("image_paths") or "[]", []),
        )
        return max(0, int(engine.compose.estimate_work_lines(question, "variant")))
    except Exception:  # noqa: BLE001 - 估算失败不能挡住发布
        return 6


def publish_from_bank(concept_id: str, scope: str, tier: str, items: list,
                      *, title: str = "", concept_text: str = "") -> dict:
    """把一批题库题目直接做成该知识点的权威版本（替换同知识点的旧权威版本）。

    用法场景：老师发现题库里这个知识点的题不够，从学科网下载 Word 补录之后，
    不需要再走「知识点打磨 → 生成 → 发布」三步，这批题直接成为权威版本。
    步骤顺序与 ``cli._write_units`` 一致：概念辨析 → 例题 → 变式；题目在库里的
    难度直接写进单元项，作答留白按同一套规则估算。
    """
    # items 可以是 [{"question_id": 12, "step": "example"}, …]，也可以直接是题号数组
    ids: list[int] = []
    steps: dict[int, str] = {}
    for value in items or []:
        step = ""
        if isinstance(value, dict):
            step = str(value.get("step") or "").strip()
            value = value.get("question_id")
        try:
            question_id = int(value)
        except (TypeError, ValueError):
            continue
        if question_id <= 0:
            continue
        if step in STEP_LABELS:
            steps[question_id] = step
        if question_id not in ids:
            ids.append(question_id)
    if not ids:
        raise ValueError("这批 Word 里没有可以发布进权威版本的题")
    concept = _concept_meta(str(concept_id), scope)
    tier_word, band = _polish_tier(tier)
    unit_title = str(title or concept.get("name") or concept_id).strip()

    conn = _conn()
    try:
        rows = {}
        for row in conn.execute(
            "SELECT id, content, question_type, difficulty, source, answer_markdown, image_paths"
            " FROM questions WHERE id IN (" + ",".join("?" for _ in ids) + ")",
            ids,
        ).fetchall():
            rows[int(row["id"])] = dict(row)
        missing = [question_id for question_id in ids if question_id not in rows]
        if missing:
            raise ValueError("这些题已经不在题库里了：" + "、".join(str(i) for i in missing))

        previous = _previous_unit_content(conn, str(concept_id), band, scope)
        content = {
            "definition": previous.get("definition") or "",
            "skills": previous.get("skills") or [],
            "concept": str(concept_text or previous.get("concept") or "").strip(),
            "tier_word": tier_word,
            "polish": True,
            "published_from": "bank_ingest",
        }
        template = {
            "steps": [
                {"key": "concept", "title": "概念讲解", "work_lines": 0},
                {"key": "example", "title": "例题详解", "work_lines": 6},
                {"key": "variant", "title": "变式训练", "work_lines": 5},
                {"key": "method", "title": "方法归纳", "work_lines": 0},
            ]
        }
        version = int(conn.execute(
            "SELECT COALESCE(MAX(version), 0) FROM handout_units WHERE concept_id = ?"
            " AND level_band = ?", (str(concept_id), band)).fetchone()[0]) + 1
        now = _now()
        cursor = conn.execute(
            "INSERT INTO handout_units (concept_id, outline_scope, group_id, level_band, title,"
            " version, status, est_minutes, template_json, content_json, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (str(concept_id), scope, _unit_group_id(conn, str(concept_id)), band, unit_title,
             version, "draft", 25, json.dumps(template, ensure_ascii=False),
             json.dumps(content, ensure_ascii=False), now, now),
        )
        unit_id = int(cursor.lastrowid)
        for order, question_id in enumerate(ids):
            question = rows[question_id]
            # 没给分段时：第一道当例题，其余当变式（原文的题号已经分好段时以它为准）
            step = steps.get(question_id) or ("example" if order == 0 else "variant")
            conn.execute(
                "INSERT INTO handout_unit_items (unit_id, step, order_index, question_id,"
                " difficulty, role_note, work_lines, source_note)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (unit_id, step, order, question_id, question["difficulty"] or "",
                 STEP_LABELS[step], _work_lines_for(question), question["source"] or ""),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    published = _publish_unit(unit_id)
    return {"unit_id": unit_id, "version": version, "band": band, "tier": tier_word,
            "title": unit_title, "question_count": len(ids), "published": published}


def _publish_unit(unit_id: int) -> dict:
    """发布为权威版本：同知识点 × 同程度的其他已发布单元自动退役。

    与 ``handout_api.publish_unit`` 同语义，只是用本模块自己的连接，便于命令行
    与测试在同一份库上跑（那边连的是 ``handout_api.DB_PATH``）。
    """
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT id, title, version, concept_id, level_band FROM handout_units WHERE id = ?",
            (int(unit_id),)).fetchone()
        if row is None:
            return {"ok": False, "error": "单元不存在"}
        now = _now()
        conn.execute(
            "UPDATE handout_units SET status='retired', updated_at=?"
            " WHERE concept_id=? AND level_band=? AND status='published' AND id<>?",
            (now, row["concept_id"], row["level_band"], int(unit_id)),
        )
        conn.execute("UPDATE handout_units SET status='published', updated_at=? WHERE id=?",
                     (now, int(unit_id)))
        conn.commit()
        return {"ok": True, "unit_id": int(unit_id), "title": row["title"],
                "version": int(row["version"] or 1)}
    finally:
        conn.close()
