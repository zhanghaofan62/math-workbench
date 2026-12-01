# -*- coding: utf-8 -*-
"""成品讲义模块（模块八）的数据层与归档规则。

与讲义库（``handout_units``，知识点 × 难度格子）完全独立：

* 不做知识点匹配、不分难度、不写 ``handout_units`` / ``handout_unit_items``；
* 每份成品只记录「册次（六上…九下） + 类型（讲义/试卷） + 标题 + 产物路径」；
* 产物是项目讲义引擎输出的学生版 / 教师版 Markdown 与 Word，以及 ``report.json``。

表结构由 ``db_migrations._ensure_finished_handouts_schema`` 建；这里再提供
``ensure_table()``，让离线批量转换脚本可以在不启动服务时独立建表。
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from mathbank import paths

TERMS: tuple[str, ...] = (
    "六上", "六下", "七上", "七下", "八上", "八下", "九上", "九下",
)
TERM_LABELS = {
    "六上": "六年级上册", "六下": "六年级下册",
    "七上": "七年级上册", "七下": "七年级下册",
    "八上": "八年级上册", "八下": "八年级下册",
    "九上": "九年级上册", "九下": "九年级下册",
}
BUCKETS: tuple[str, ...] = ("handout", "exam")
BUCKET_LABELS = {"handout": "讲义", "exam": "试卷"}
GRADE_NAMES = {"六": "六年级", "七": "七年级", "八": "八年级", "九": "九年级"}

# 试卷块：目录名里带这些词的都归为试卷，讲义块只留知识点/题型讲义。
EXAM_NAME_RE = re.compile(
    r"单元检测|综合检测|综合测试|单元提升卷|单元测试|单元卷|期中|期末|月考|"
    r"模拟卷|强化卷|提升卷|拔尖卷|培优卷|考试版|试卷|真题演练|全章专项复习"
)
NOISE_RE = re.compile(
    r"[（(][^）)]*(?:知识点|题型|强化训练|学年|沪[教科]版|五四制)[^）)]*[）)]|"
    r"20\d{2}(?:-20\d{2})?学年|20\d{2}|数学沪[教科]版|（[^）]*讲义）|"
    r"【[^】]*】|高效培优|举一反三|帮课堂|同步学与练|同步培优讲练"
)
LEADING_NUMBER_RE = re.compile(r"^\s*(\d{1,3})\s*[、.．\s]")

TABLE_DDL = """
CREATE TABLE IF NOT EXISTS finished_handouts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_key TEXT NOT NULL UNIQUE,
    grade_term TEXT NOT NULL,
    bucket TEXT NOT NULL,
    title TEXT NOT NULL,
    folder_name TEXT NOT NULL DEFAULT '',
    series TEXT NOT NULL DEFAULT '',
    source_dir TEXT NOT NULL DEFAULT '',
    source_docx TEXT NOT NULL DEFAULT '',
    source_sha TEXT NOT NULL DEFAULT '',
    out_dir TEXT NOT NULL DEFAULT '',
    slug TEXT NOT NULL DEFAULT '',
    question_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
)"""
INDEX_DDL = (
    "CREATE INDEX IF NOT EXISTS idx_finished_handouts_term "
    "ON finished_handouts(grade_term, bucket)"
)


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(paths.DATABASE_FILE), timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_table(conn: sqlite3.Connection | None = None) -> None:
    """离线脚本用：建表 + 索引，可重复执行。"""
    own = conn is None
    if own:
        conn = connect()
    try:
        conn.execute(TABLE_DDL)
        conn.execute(INDEX_DDL)
        conn.commit()
    finally:
        if own:
            conn.close()


def clean_title(folder_name: str) -> str:
    """把讲次目录名收敛成短标题，保留「第XX讲 / 专题XX.X」等可辨识前缀。"""
    text = re.sub(r"\s+", " ", folder_name or "").strip()
    text = NOISE_RE.sub("", text)
    text = re.sub(r"[-_—–]{2,}", "-", text).strip(" -_·.、-")
    return text[:80] or (folder_name or "未命名讲义")[:80]


def classify_source_dir(
    directory: Path,
    source_root: Path,
    exam_hint: str | None = None,
) -> dict:
    """由源目录路径判定册次与讲义/试卷归属。

    册次来自路径中的「X年级…上册/下册」系列目录名，全部 282 个讲次都能命中，
    不依赖 AI、不依赖知识点识别。``exam_hint`` 可传入 scan_plan 的 exam_skip
    判定作为补充证据。
    """
    rel = directory.relative_to(source_root)
    joined = "/".join(rel.parts)
    match = re.search(r"([六七八九])年级", joined)
    grade_char = match.group(1) if match else ""
    grade = GRADE_NAMES.get(grade_char, "未分年级")
    term_cn = "下册" if "下册" in joined else "上册"
    grade_term = (grade_char + ("上" if term_cn == "上册" else "下")) if grade_char else "未分册"
    # 优先采用扫描阶段的判定（它看过文档内部有没有知识点/题型块），
    # 只有没判定或「解析不出内容」时才退回目录名关键词，避免把
    # 「期中专项训练」这类讲义误塞进试卷块。
    if exam_hint == "exam_skip":
        bucket = "exam"
    elif exam_hint == "handout":
        bucket = "handout"
    else:
        bucket = "exam" if EXAM_NAME_RE.search(rel.parts[-1]) else "handout"
    parts = rel.parts
    return {
        "source_key": rel.as_posix(),
        "grade": grade,
        "term": term_cn,
        "grade_term": grade_term,
        "bucket": bucket,
        "title": clean_title(parts[-1]),
        "folder_name": parts[-1],
        "series": parts[1] if len(parts) > 1 else "",
        "source_dir": str(directory),
    }


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def upsert_item(payload: dict) -> int:
    """按 ``source_key`` 幂等写入一份成品讲义，返回行 id。"""
    fields = (
        "source_key", "grade_term", "bucket", "title", "folder_name", "series",
        "source_dir", "source_docx", "source_sha", "out_dir", "slug",
        "question_count", "status", "note",
    )
    columns = ", ".join(fields)
    placeholders = ", ".join(f":{name}" for name in fields)
    updates = ", ".join(
        f"{name}=excluded.{name}" for name in fields if name not in ("source_key", "status", "question_count")
    )
    # `skipped` 只表示「源文件没变、产物已在」，不能把上一次的 ok/empty 覆盖掉，
    # 否则页面上的成品会退化成 0 题。
    updates += (
        ", status=CASE WHEN excluded.status='skipped' THEN finished_handouts.status"
        " ELSE excluded.status END"
        ", question_count=CASE WHEN excluded.status='skipped' THEN finished_handouts.question_count"
        " ELSE excluded.question_count END"
    )
    sql = (
        f"INSERT INTO finished_handouts ({columns}) VALUES ({placeholders}) "
        f"ON CONFLICT(source_key) DO UPDATE SET {updates}, updated_at=datetime('now')"
    )
    params = {name: payload.get(name, "") for name in fields}
    # 批量跑的时候，桌面端/本地服务可能正在读同一个库，偶尔会撞上
    # 「attempt to write a readonly database」或「database is locked」。
    # 这里重开连接重试几次，别让一份讲次的失败把整批打断。
    last_error: Exception | None = None
    for attempt in range(4):
        try:
            with closing(connect()) as conn:
                ensure_table(conn)
                cursor = conn.execute(sql, params)
                row_id = cursor.lastrowid
                if not row_id:
                    row = conn.execute(
                        "SELECT id FROM finished_handouts WHERE source_key=?",
                        (payload["source_key"],),
                    ).fetchone()
                    row_id = row["id"]
                conn.commit()
            return int(row_id)
        except sqlite3.OperationalError as error:
            last_error = error
            time.sleep(0.4 * (attempt + 1))
    raise last_error  # type: ignore[misc]


def get_by_source_key(source_key: str) -> dict | None:
    with closing(connect()) as conn:
        ensure_table(conn)
        row = conn.execute(
            "SELECT * FROM finished_handouts WHERE source_key=?", (source_key,)
        ).fetchone()
    return _public_row(row) if row else None


def existing_signatures() -> dict[str, tuple[str, str]]:
    """一次性读出全部已登记讲次的 (源文件 sha256, 状态)，供批量脚本幂等判断。"""
    with closing(connect()) as conn:
        ensure_table(conn)
        rows = conn.execute("SELECT source_key, source_sha, status FROM finished_handouts").fetchall()
    return {row["source_key"]: (row["source_sha"], row["status"]) for row in rows}


def term_overview() -> list[dict]:
    """八个册次各自的讲义 / 试卷数量 + 总题量。"""
    with closing(connect()) as conn:
        ensure_table(conn)
        rows = conn.execute(
            "SELECT grade_term, bucket, COUNT(*) AS n, "
            "COALESCE(SUM(question_count), 0) AS questions, "
            "SUM(CASE WHEN status='ok' THEN 1 ELSE 0 END) AS ready "
            "FROM finished_handouts GROUP BY grade_term, bucket"
        ).fetchall()
    counts: dict[str, dict] = {
        term: {"term": term, "label": TERM_LABELS[term], "handout": 0, "exam": 0,
               "questions": 0, "ready": 0}
        for term in TERMS
    }
    for row in rows:
        item = counts.get(row["grade_term"])
        if not item or row["bucket"] not in BUCKETS:
            continue
        item[row["bucket"]] = row["n"]
        item["questions"] += row["questions"]
        item["ready"] += row["ready"]
    return [counts[term] for term in TERMS]


def _natural_key(row: sqlite3.Row) -> tuple:
    """按「讲义在前、试卷在后 → 讲次序号 → 目录名」排序。

    源目录按字符串枚举，slug 会是 1、10、11、2 这种字典序；这里取目录名的
    前导数字做数值排序，页面上才是 1、2、10、11 的正常讲次顺序。
    """
    folder = row["folder_name"] or row["title"] or ""
    match = LEADING_NUMBER_RE.match(folder)
    number = int(match.group(1)) if match else 9999
    bucket_rank = BUCKETS.index(row["bucket"]) if row["bucket"] in BUCKETS else len(BUCKETS)
    return (bucket_rank, number, folder)


def list_items(grade_term: str = "", bucket: str | None = None, query: str = "") -> list[dict]:
    sql = "SELECT * FROM finished_handouts WHERE 1=1"
    params: list = []
    if grade_term:
        sql += " AND grade_term=?"
        params.append(grade_term)
    if bucket in BUCKETS:
        sql += " AND bucket=?"
        params.append(bucket)
    if query:
        sql += " AND (title LIKE ? OR folder_name LIKE ?)"
        params.extend([f"%{query}%", f"%{query}%"])
    with closing(connect()) as conn:
        ensure_table(conn)
        rows = conn.execute(sql, params).fetchall()
    return [_public_row(row) for row in sorted(rows, key=_natural_key)]


def get_item(item_id: int) -> dict | None:
    with closing(connect()) as conn:
        ensure_table(conn)
        row = conn.execute(
            "SELECT * FROM finished_handouts WHERE id=?", (item_id,)
        ).fetchone()
    return _public_row(row) if row else None


def update_item(item_id: int, *, grade_term: str | None = None, bucket: str | None = None) -> dict | None:
    """人工修正归档错误（册次 / 讲义-试卷块），不影响讲义库。"""
    changes: dict[str, str] = {}
    if grade_term in TERMS:
        changes["grade_term"] = grade_term
    if bucket in BUCKETS:
        changes["bucket"] = bucket
    if not changes:
        return get_item(item_id)
    assignments = ", ".join(f"{key}=?" for key in changes)
    with closing(connect()) as conn:
        ensure_table(conn)
        conn.execute(
            f"UPDATE finished_handouts SET {assignments}, updated_at=datetime('now') WHERE id=?",
            (*changes.values(), item_id),
        )
        conn.commit()
    return get_item(item_id)


def item_dir(item: dict) -> Path:
    """解析产物目录：登记路径可用就用它，跨机器部署时回退到本机成品目录。

    批量转换在本机跑，``out_dir`` 于是是本机的绝对路径；把这些登记行同步到
    服务器后，服务器上并不存在 ``D:\\编程\\...``。产物目录本身有稳定约定
    ``finished/<册次>/<handout|exam>/<slug>``，因此回退即可，不必改写数据。
    """
    out_dir = Path(item.get("out_dir") or "")
    slug = item.get("slug") or ""
    if out_dir and slug and out_dir.is_dir():
        return out_dir
    term = item.get("grade_term") or ""
    bucket = item.get("bucket") or ""
    if slug and term and bucket:
        fallback = paths.FINISHED_HANDOUTS_DIR / term / bucket / slug
        if fallback.is_dir():
            return fallback
    return out_dir


def _public_row(row: sqlite3.Row) -> dict:
    item = dict(row)
    out_dir = item_dir(item)
    slug = item.get("slug") or ""
    item["bucket_label"] = BUCKET_LABELS.get(item.get("bucket", ""), "其它")
    item["term_label"] = TERM_LABELS.get(item.get("grade_term", ""), "未分册")
    item["has_student_md"] = bool(slug) and (out_dir / f"{slug}_学生版.md").is_file()
    item["has_teacher_md"] = bool(slug) and (out_dir / f"{slug}_教师版.md").is_file()
    item["has_student_docx"] = bool(slug) and (out_dir / "student.docx").is_file()
    item["has_teacher_docx"] = bool(slug) and (out_dir / "teacher.docx").is_file()
    item["originals"] = (
        [path.name for path in sorted(out_dir.glob("source_*.docx"))] if out_dir.is_dir() else []
    )
    return item


def resolve_product(item: dict, kind: str) -> Path | None:
    """按类型解析本地产物路径，并限制在成品讲义目录内。"""
    out_dir = item_dir(item)
    slug = item.get("slug") or ""
    if not out_dir or not slug:
        return None
    name_map = {
        "student_md": f"{slug}_学生版.md",
        "teacher_md": f"{slug}_教师版.md",
        "student_docx": "student.docx",
        "teacher_docx": "teacher.docx",
        "report": "report.json",
    }
    if kind not in name_map:
        return None
    candidate = (out_dir / name_map[kind]).resolve()
    root = paths.FINISHED_HANDOUTS_DIR.resolve()
    if root not in candidate.parents or not candidate.is_file():
        return None
    return candidate


def resolve_original(item: dict, name: str) -> Path | None:
    """解析保留下来的源 Word，文件名必须在登记列表里。"""
    if name not in item.get("originals", []):
        return None
    out_dir = item_dir(item)
    candidate = (out_dir / name).resolve()
    root = paths.FINISHED_HANDOUTS_DIR.resolve()
    if root not in candidate.parents or not candidate.is_file():
        return None
    return candidate


def resolve_figure(name: str) -> Path | None:
    """解析 ``assets/figs/xxx.png`` 这类讲义插图，阻止路径穿越。"""
    normalized = str(name or "").replace("\\", "/").lstrip("/")
    if not normalized.startswith("assets/figs/"):
        return None
    filename = Path(normalized).name
    if filename in ("", ".", "..") or "/" in filename or "\\" in filename:
        return None
    candidate = (paths.HANDOUT_FIGS_DIR / filename).resolve()
    root = paths.HANDOUT_FIGS_DIR.resolve()
    if candidate.parent != root or not candidate.is_file():
        return None
    return candidate


def read_report(item: dict) -> dict:
    path = resolve_product(item, "report")
    if not path:
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
