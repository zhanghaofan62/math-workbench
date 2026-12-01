"""教师测试版一期：身份、路由白名单、数据归属、AI key 覆盖层、导出并发闸。

保留的教师会话能力（本版回环入口不启用代理身份认证）：
- 受信身份由经过独立验证的代理提供，不能信任浏览器自报的身份头。
  本机模式明确拒绝外部声明的教师身份头。
- 教师请求按白名单与数据归属过滤；教师页面不注入本机令牌。
- 归属只加两张表：papers、handout_lessons（owner_teacher_id TEXT，NULL=管理员）。
- 老师 AI key 存 teacher_ai_settings 表；教师会话的 AI 调用只用老师自己的 key，
  绝不回退管理员 key。
"""
from __future__ import annotations

import contextvars
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

from mathbank.paths import DATABASE_FILE

TEACHERS_FILE = Path(os.getenv("MB_TEACHERS_FILE") or (DATABASE_FILE.parent / ".system_generated" / "teachers.json"))
# 裸 sqlite3 连接用的库文件；测试里 monkeypatch 到临时库。
DB_FILE = DATABASE_FILE
PASSWORD_ITERATIONS = 260_000
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,31}$")


# ---------------------------------------------------------------------------
# 老师账号登记（teachers.json 是唯一事实源，认证门与本模块共同读写）
# ---------------------------------------------------------------------------

def load_teachers() -> dict:
    try:
        data = json.loads(TEACHERS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_teachers(data: dict) -> None:
    TEACHERS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = TEACHERS_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(TEACHERS_FILE)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS)
    return f"pbkdf2_sha256${PASSWORD_ITERATIONS}${salt.hex()}${digest.hex()}"


def create_teacher(username: str, name: str, password: str) -> dict:
    username = str(username or "").strip().lower()
    name = str(name or "").strip()
    if not USERNAME_RE.match(username):
        raise ValueError("用户名需为 2–32 位小写字母 / 数字 / 下划线 / 连字符，且以字母或数字开头。")
    if not name or len(name) > 40:
        raise ValueError("请填写老师姓名（40 字以内）。")
    if len(password or "") < 8:
        raise ValueError("初始密码至少 8 位。")
    data = load_teachers()
    if username in data:
        raise ValueError(f"用户名 {username} 已存在。")
    record = {
        "name": name,
        "password_hash": hash_password(password),
        "disabled": False,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    data[username] = record
    save_teachers(data)
    return {"username": username, "name": name, "disabled": False}


def set_teacher_password(username: str, password: str) -> None:
    if len(password or "") < 8:
        raise ValueError("新密码至少 8 位。")
    data = load_teachers()
    if username not in data:
        raise ValueError(f"老师 {username} 不存在。")
    data[username]["password_hash"] = hash_password(password)
    save_teachers(data)


def set_teacher_disabled(username: str, disabled: bool) -> None:
    data = load_teachers()
    if username not in data:
        raise ValueError(f"老师 {username} 不存在。")
    data[username]["disabled"] = bool(disabled)
    save_teachers(data)


def teacher_display_name(teacher_id: str) -> str:
    record = load_teachers().get(teacher_id) or {}
    return str(record.get("name") or teacher_id)


def list_teachers_public() -> list:
    return [
        {"username": uid, "name": rec.get("name") or uid,
         "disabled": bool(rec.get("disabled")), "created_at": rec.get("created_at") or ""}
        for uid, rec in sorted(load_teachers().items())
    ]


# ---------------------------------------------------------------------------
# 请求身份（contextvar 贯穿中间件 → 路由 → AI 调用）
# ---------------------------------------------------------------------------

_current_teacher: contextvars.ContextVar = contextvars.ContextVar("mb_current_teacher", default=None)


def teacher_from_headers(headers) -> Optional[dict]:
    # Starlette Headers 大小写不敏感；普通 dict（测试）补一次大写回退。
    role = str(headers.get("x-mb-role") or headers.get("X-MB-Role") or "").strip().lower()
    teacher_id = str(
        headers.get("x-mb-teacher-id") or headers.get("X-MB-Teacher-Id") or ""
    ).strip()
    if role != "teacher" or not teacher_id:
        return None
    record = load_teachers().get(teacher_id)
    if not isinstance(record, dict) or record.get("disabled"):
        return None
    return {"id": teacher_id, "name": str(record.get("name") or teacher_id)}


def get_current_teacher() -> Optional[dict]:
    return _current_teacher.get()


def set_current_teacher(teacher: Optional[dict]):
    return _current_teacher.set(teacher)


def reset_current_teacher(token) -> None:
    _current_teacher.reset(token)


def teacher_head_script(teacher: dict) -> str:
    payload = json.dumps({"id": teacher["id"], "name": teacher["name"]}, ensure_ascii=False)
    return (
        f"<script>window.__teacherMode = {payload};</script>\n"
        '<script src="/static/js/teacher.js" defer></script>'
    )


# ---------------------------------------------------------------------------
# 路由白名单（教师只放行这些；其余一律 403）
# ---------------------------------------------------------------------------

def _pattern(text: str) -> re.Pattern:
    escaped = re.escape(text)
    # 路径参数可能是 {id}，也可能是 {job_id} 这类多段名，统一放成「单段任意值」。
    escaped = re.sub(r"\\\{[A-Za-z_][A-Za-z0-9_]*\\\}", r"[^/]+", escaped)
    return re.compile(f"^{escaped}$")


_ALLOWED_EXACT = {
    ("GET", "/"),
    ("GET", "/teacher"),
    ("GET", "/guide"),
    ("GET", "/manual"),
    ("GET", "/knowledge-map"),
    ("GET", "/handout-intake"),
    ("GET", "/handout-home"),
    ("GET", "/handout-lessons"),
    ("GET", "/handout-prep"),
    ("GET", "/handout-polish"),
    ("GET", "/handout-library"),
    ("GET", "/handout-slot"),
    ("GET", "/favicon.ico"),
    ("GET", "/favicon.svg"),
    ("GET", "/healthz"),
    ("GET", "/api/questions"),
    ("GET", "/api/questions/options"),
    ("GET", "/api/sources"),
    ("GET", "/api/categories"),
    ("GET", "/api/config/metadata"),
    ("GET", "/api/knowledge-outline"),
    ("GET", "/api/settings"),
    ("GET", "/api/knowledge-outline/stats"),
    ("GET", "/api/knowledge-tree/k12"),
    ("GET", "/api/handout/assets"),
    ("GET", "/api/handout/custom-outline"),
    ("GET", "/api/handout/custom-outline/source-tree"),
    ("GET", "/api/handout/custom-outline/sources"),
    ("GET", "/api/handout/lessons"),
    ("GET", "/api/handout/notes"),
    ("GET", "/api/handout/students"),
    ("GET", "/api/handout/wrong-review/students"),
    ("GET", "/api/handout/wrong-review/candidates"),
    ("GET", "/api/papers"),
    ("GET", "/api/paper/question-ids"),
    ("GET", "/api/teacher/me"),
    # 模块三（学生出题）：学生名单/建档/薄弱点/练习；学生维度统一护栏在中间件里
    ("GET", "/api/students"),
    ("POST", "/api/students"),
    ("GET", "/game-admin"),
    ("GET", "/written-homework"),
    ("GET", "/coin-admin"),
    ("GET", "/api/written/coin-overview"),
    ("GET", "/growth-timeline"),
    ("GET", "/api/written/students"),
    ("GET", "/api/written/concepts"),
    ("GET", "/api/written/concept-tree"),
    ("GET", "/api/written/outlines"),
    ("GET", "/api/written/homeworks"),
    ("POST", "/api/written/preview"),
    ("POST", "/api/written/homeworks"),
    # 学生硬币 / 奖品兑换记录（2026-11-30）：老师只看到自己名下学生的兑换申请。
    ("GET", "/api/written/prize-redemptions"),
    # 模块七 · 选填批改（/written-homework 第二个选项卡）：选填提交的列表、详情、
    # 改判、重交与题包/答题卡下载。学生归属由 _teacher_allowed_student_ids 与
    # _assert_student_in_scope 在产品层校验（这些路由不在 /api/students 前缀下）。
    ("GET", "/api/homework/config"),
    ("GET", "/api/homework/selection-concepts"),
    ("GET", "/api/homework/submissions"),
    ("GET", "/api/homework/answer-sheet.docx"),
    ("GET", "/api/homework/answer-sheet.pdf"),
    ("POST", "/api/homework/selection-packs"),
    ("GET", "/api/growth-timeline/students"),
    ("GET", "/api/game/admin"),
    ("GET", "/api/game/qr"),
    ("GET", "/api/student-progress"),
    ("GET", "/api/student-learning-table"),
    ("GET", "/api/game/mail/recipients"),
    ("GET", "/api/module5-feedback/students"),
    ("GET", "/api/wrong-book/students"),
    ("GET", "/api/wrong-book/history"),
    ("GET", "/api/students/weak-points/options"),
    ("GET", "/api/bkt/chapter-options"),
    ("GET", "/api/knowledge-outline"),
    ("GET", "/api/teacher/ai-settings"),
    ("GET", "/api/export-queue/status"),
    # 报错题处理模块：课中讲义 / 闯关游戏 / 知识漫游三种来源的报告与线上题包同步。
    ("GET", "/question-reports"),
    ("GET", "/api/question-reports/inbox"),
    ("GET", "/api/question-reports/inbox/counts"),
    ("POST", "/api/question-reports/inbox/status"),
    ("POST", "/api/question-reports/inbox/delete-question"),
    ("POST", "/api/question-reports/inbox/sync-question"),
    # 知识漫游静态页用公开接口报错（也允许教师会话直接访问该路径）。
    ("POST", "/api/public/monopoly/question-reports"),
    ("POST", "/api/heartbeat"),
    ("POST", "/api/paper/save"),
    ("POST", "/api/paper/ai-select"),
    ("POST", "/api/paper/export/tex"),
    ("POST", "/api/paper/export/bundle"),
    ("POST", "/api/paper/export/pdf"),
    ("POST", "/api/paper/export/word"),
    ("POST", "/api/handout/intake/normalize"),
    ("POST", "/api/handout/intake/parse"),
    ("POST", "/api/handout/intake/transcribe"),
    ("POST", "/api/handout/lessons/generate"),
    ("POST", "/api/handout/notes"),
    ("POST", "/api/handout/class-record"),
    ("POST", "/api/teacher/ai-settings"),
}

_ALLOWED_PATTERNS = [
    (method, _pattern(path))
    for method, path in [
        ("GET", "/static/{id}"),
        ("GET", "/api/questions/{id}"),
        ("GET", "/api/papers/{id}"),
        ("DELETE", "/api/papers/{id}"),
        ("GET", "/api/handout/units/{id}"),
        ("POST", "/api/handout/units/{id}/lesson"),
        ("GET", "/api/handout/supply/{id}"),
        ("GET", "/api/handout/lessons/{id}"),
        ("GET", "/api/handout/lessons/{id}/render-status"),
        ("GET", "/api/handout/lessons/{id}/export-manifest"),
        ("GET", "/api/handout/lessons/{id}/export"),
        ("POST", "/api/handout/lessons/{id}/student"),
        ("POST", "/api/handout/lessons/{id}/batch-export"),
        ("GET", "/api/handout/lessons/{id}/batch-export/{job_id}"),
        ("GET", "/api/handout/lessons/{id}/batch-export/{job_id}/files"),
        ("GET", "/api/handout/lessons/{id}/batch-export/{job_id}/file/{index}"),
        ("GET", "/api/handout/lessons/{id}/batch-export/{job_id}/download"),
        ("GET", "/api/handout/lessons/{id}/package"),
        ("POST", "/api/handout/lessons/{id}/render"),
        ("POST", "/api/handout/lessons/{id}/items/add"),
        ("POST", "/api/handout/lessons/{id}/items/remove"),
        ("POST", "/api/handout/lessons/{id}/items/replace"),
        ("DELETE", "/api/handout/lessons/{id}"),
        ("POST", "/api/handout/notes/{id}/sync"),
        # 模块三：BKT 出题上限 / 出题范围的下拉选项（公共目录，无学生数据）
        ("GET", "/api/bkt/chapter-options"),
        ("GET", "/api/bkt/scope-options"),
        # 模块三：全部学生维度路由（归属由中间件 /api/students/<id> 护栏统一校验）
        ("GET", "/api/students/{id}"),
        ("PUT", "/api/students/{id}"),
        ("DELETE", "/api/students/{id}"),
        ("GET", "/api/students/{id}/weak-points"),
        ("POST", "/api/students/{id}/weak-points"),
        ("PATCH", "/api/students/{id}/weak-points/{id}"),
        ("DELETE", "/api/students/{id}/weak-points/{id}"),
        ("POST", "/api/students/{id}/k12-weak-points"),
        ("PATCH", "/api/students/{id}/k12-weak-points/{id}"),
        ("DELETE", "/api/students/{id}/k12-weak-points/{id}"),
        ("GET", "/api/students/{id}/practice-candidates"),
        ("POST", "/api/students/{id}/practice-candidates"),
        ("GET", "/api/students/{id}/k12-practice-candidates"),
        ("POST", "/api/students/{id}/k12-practice-candidates"),
        ("GET", "/api/students/{id}/practice-config"),
        ("POST", "/api/students/{id}/practice-config"),
        ("GET", "/api/students/{id}/k12-practice-config"),
        ("POST", "/api/students/{id}/k12-practice-config"),
        ("GET", "/api/students/{id}/practice"),
        ("POST", "/api/students/{id}/practice"),
        ("GET", "/api/students/{id}/practice/{id}"),
        ("PUT", "/api/students/{id}/practice/{id}"),
        ("DELETE", "/api/students/{id}/practice/{id}"),
        ("POST", "/api/students/{id}/practice/{id}/publish"),
        ("POST", "/api/students/{id}/practice/{id}/export"),
        ("GET", "/api/students/{id}/practice/{id}/export"),
        ("GET", "/api/students/{id}/k12-nodes"),
        ("GET", "/api/students/{id}/detailed-progress"),
        ("POST", "/api/students/{id}/detailed-progress"),
        ("GET", "/api/students/{id}/stage-test-context"),
        ("GET", "/api/students/{id}/analytics"),
        ("GET", "/api/students/{id}/diagnosis"),
        ("POST", "/api/students/{id}/diagnosis"),
        ("GET", "/api/students/{id}/diagnosis/history"),
        ("GET", "/api/students/{id}/exam-papers"),
        ("POST", "/api/students/{id}/exam-papers"),
        ("GET", "/api/students/{id}/bkt-mastery"),
        ("GET", "/api/students/{id}/bkt-diagnostics"),
        ("POST", "/api/students/{id}/export-game-package"),
        ("POST", "/api/students/{id}/publish-paper-package"),
        ("GET", "/api/module5-feedback/students/{id}"),
        ("POST", "/api/module5-feedback/students/{id}/feedback"),
        ("POST", "/api/module5-feedback/students/{id}/feedback/{id}/retry"),
        ("PATCH", "/api/module5-feedback/students/{id}/feedback/{id}"),
        ("GET", "/api/wrong-book/{id}"),
        # 模块七：作业批改（作业级归属由中间件 assert_homework_access 校验）
        ("GET", "/api/written/homeworks/{id}"),
        ("DELETE", "/api/written/homeworks/{id}"),
        ("PATCH", "/api/written/homeworks/{id}/estimate"),
        ("PATCH", "/api/written/homeworks/{id}/grading/{id}"),
        ("POST", "/api/written/homeworks/{id}/analyze"),
        ("POST", "/api/written/homeworks/{id}/photos/{id}/rotate"),
        ("POST", "/api/written/homeworks/{id}/questions/add"),
        ("POST", "/api/written/homeworks/{id}/questions/remove"),
        ("POST", "/api/written/homeworks/{id}/questions/replace"),
        ("GET", "/api/written/homeworks/{id}/paper.pdf"),
        ("GET", "/api/written/homeworks/{id}/wrong-export.docx"),
        ("POST", "/api/written/homeworks/{id}/wrong-redo"),
        ("GET", "/api/written/preview/question"),
        # 模块七 · 选填批改（同上）
        ("GET", "/api/homework/submissions/{id}"),
        ("DELETE", "/api/homework/submissions/{id}"),
        ("PATCH", "/api/homework/submissions/{id}/items/{id}"),
        ("POST", "/api/homework/submissions/{id}/reopen"),
        ("GET", "/api/homework/submissions/{id}/wrong-export.docx"),
        ("GET", "/api/homework/keys/{id}.png"),
        ("GET", "/api/homework/packs/{id}/key.png"),
        ("GET", "/api/students/{id}/homework-packs/today"),
        ("GET", "/api/students/{id}/homework-packs/{id}/export.docx"),
        ("GET", "/api/students/{id}/homework-packs/{id}/export.pdf"),
        # 成长时间线（学生维度归属由中间件护栏校验）
        ("GET", "/api/growth-timeline/students/{id}"),
        ("PATCH", "/api/growth-timeline/students/{id}/settings"),
        ("POST", "/api/growth-timeline/students/{id}/nodes"),
        ("PATCH", "/api/growth-timeline/students/{id}/nodes/{id}"),
        ("DELETE", "/api/growth-timeline/students/{id}/nodes/{id}"),
        ("PATCH", "/api/growth-timeline/students/{id}/feedback/{id}/mastery"),
        ("POST", "/api/growth-timeline/students/{id}/share"),
        ("GET", "/api/growth-timeline/students/{id}/share"),
        ("DELETE", "/api/growth-timeline/students/{id}/share"),
        ("GET", "/api/growth-timeline/students/{id}/share/qrcode"),
    ]
]


def is_allowed(method: str, path: str) -> bool:
    method = method.upper()
    if (method, path) in _ALLOWED_EXACT:
        return True
    if method == "GET" and path.startswith("/static/"):
        return True
    # 物理睡前默写：页面与接口（学生上传走 token，不含教师数据）
    if path.startswith("/physics-dictation"):
        return True
    if path.startswith("/api/physics-dictation/"):
        return True
    return any(m == method and regex.match(path) for m, regex in _ALLOWED_PATTERNS)


# ---------------------------------------------------------------------------
# Schema 自愈（可空列 + 新表，不升 schema 版本，沿用项目既有约定）
# ---------------------------------------------------------------------------

def ensure_teacher_schema() -> None:
    conn = sqlite3.connect(str(DB_FILE), timeout=30)
    try:
        existing = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        for table in ("papers", "handout_lessons", "handout_notes", "students"):
            if table not in existing:
                continue
            cols = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            if "owner_teacher_id" not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN owner_teacher_id TEXT")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS teacher_bkt_runs ("
            " teacher_id TEXT NOT NULL,"
            " job_date TEXT NOT NULL,"
            " status TEXT NOT NULL DEFAULT '',"
            " summary_json TEXT NOT NULL DEFAULT '{}',"
            " updated_at TEXT NOT NULL DEFAULT '',"
            " PRIMARY KEY (teacher_id, job_date))"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS teacher_ai_settings ("
            " teacher_id TEXT PRIMARY KEY,"
            " deepseek_key TEXT NOT NULL DEFAULT '',"
            " siliconflow_key TEXT NOT NULL DEFAULT '',"
            " text_model TEXT NOT NULL DEFAULT '',"
            " updated_at TEXT NOT NULL DEFAULT '')"
        )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 老师 AI 设置与 environ 覆盖层
# ---------------------------------------------------------------------------

def _ai_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_FILE), timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def get_ai_settings(teacher_id: str) -> dict:
    conn = _ai_conn()
    try:
        row = conn.execute(
            "SELECT * FROM teacher_ai_settings WHERE teacher_id = ?", (teacher_id,)
        ).fetchone()
    finally:
        conn.close()
    deepseek = str(row["deepseek_key"]) if row else ""
    siliconflow = str(row["siliconflow_key"]) if row else ""
    return {
        "deepseek_key": _mask(deepseek),
        "siliconflow_key": _mask(siliconflow),
        "deepseek_ready": bool(deepseek),
        "siliconflow_ready": bool(siliconflow),
        "text_model": (str(row["text_model"]) if row else "") or "deepseek-chat",
    }


def _mask(key: str) -> str:
    if not key:
        return ""
    return key[:4] + "••••" + key[-4:] if len(key) > 8 else "••••••••"


def save_ai_settings(teacher_id: str, deepseek_key: str, siliconflow_key: str, text_model: str) -> dict:
    deepseek_key = str(deepseek_key or "").strip()
    siliconflow_key = str(siliconflow_key or "").strip()
    text_model = str(text_model or "").strip() or "deepseek-chat"
    if any(ch in deepseek_key + siliconflow_key + text_model for ch in "\r\n"):
        raise ValueError("配置值不能包含换行符。")
    conn = _ai_conn()
    try:
        row = conn.execute(
            "SELECT * FROM teacher_ai_settings WHERE teacher_id = ?", (teacher_id,)
        ).fetchone()
        # 掩码回传 = 保留原值
        if "••••" in deepseek_key:
            deepseek_key = str(row["deepseek_key"]) if row else ""
        if "••••" in siliconflow_key:
            siliconflow_key = str(row["siliconflow_key"]) if row else ""
        conn.execute(
            "INSERT INTO teacher_ai_settings (teacher_id, deepseek_key, siliconflow_key, text_model, updated_at)"
            " VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT(teacher_id) DO UPDATE SET deepseek_key=excluded.deepseek_key,"
            " siliconflow_key=excluded.siliconflow_key, text_model=excluded.text_model,"
            " updated_at=excluded.updated_at",
            (teacher_id, deepseek_key, siliconflow_key, text_model,
             time.strftime("%Y-%m-%dT%H:%M:%S")),
        )
        conn.commit()
    finally:
        conn.close()
    return get_ai_settings(teacher_id)


def teacher_ai_keys(teacher_id: str) -> dict:
    conn = _ai_conn()
    try:
        row = conn.execute(
            "SELECT * FROM teacher_ai_settings WHERE teacher_id = ?", (teacher_id,)
        ).fetchone()
    finally:
        conn.close()
    return {
        "deepseek": str(row["deepseek_key"]) if row else "",
        "siliconflow": str(row["siliconflow_key"]) if row else "",
        "text_model": (str(row["text_model"]) if row else "") or "deepseek-chat",
    }


def ai_environ_overlay() -> Optional[dict]:
    """教师会话返回 environ 覆盖层；管理员/本地返回 None（调用方用 os.environ）。

    覆盖层只含老师自己的 key 与模型偏好；老师未填 key 时对应键为空串，
    调用方必须据此报错，绝不回退管理员 key。
    """
    teacher = get_current_teacher()
    if teacher is None:
        return None
    keys = teacher_ai_keys(teacher["id"])
    model = keys["text_model"] or "deepseek-chat"
    return {
        "DEEPSEEK_API_KEY": keys["deepseek"],
        "SILICONFLOW_API_KEY": keys["siliconflow"],
        "PREFER_SOLVE_MODEL": model,
        "PREFER_PARSE_MODEL": model,
        "PREFER_CLASSIFY_MODEL": model,
        "HANDOUT_AI_MODEL": model,
    }


def require_teacher_deepseek() -> dict:
    """教师 AI 调用前的取键入口：未填 key 直接给出可读错误。"""
    teacher = get_current_teacher()
    if teacher is None:
        return {}
    keys = teacher_ai_keys(teacher["id"])
    if not keys["deepseek"]:
        raise ValueError("请先在「我的 AI 设置」里填写你自己的 DeepSeek API Key，再使用 AI 功能。")
    return keys


# ---------------------------------------------------------------------------
# 数据归属
# ---------------------------------------------------------------------------

def current_owner() -> Optional[str]:
    teacher = get_current_teacher()
    return teacher["id"] if teacher else None


def lesson_owner(lesson_id: int) -> Optional[str]:
    conn = _ai_conn()
    try:
        row = conn.execute(
            "SELECT owner_teacher_id FROM handout_lessons WHERE id = ?", (lesson_id,)
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise ValueError("讲义不存在。")
    return row["owner_teacher_id"]


def assert_lesson_access(lesson_id: int) -> None:
    """教师只能碰自己的讲义；管理员不受限。不存在按 ValueError。

    管理员（没有教师上下文）直接放行、不去查归属：讲义存在与否交给业务代码自己
    判断，否则这条护栏会拿另一个库的查询结果把正常请求误判成 404。
    """
    teacher = get_current_teacher()
    if teacher is None:
        return
    owner = lesson_owner(lesson_id)
    if owner != teacher["id"]:
        raise PermissionError("这份讲义不属于当前老师。")


def stamp_lesson_owner(lesson_id: int) -> None:
    owner = current_owner()
    if owner is None:
        return
    conn = _ai_conn()
    try:
        conn.execute(
            "UPDATE handout_lessons SET owner_teacher_id = ? WHERE id = ? AND owner_teacher_id IS NULL",
            (owner, lesson_id),
        )
        conn.commit()
    finally:
        conn.close()


def assert_note_access(lesson_id) -> None:
    if lesson_id in (None, "", 0):
        return
    assert_lesson_access(int(lesson_id))


def teacher_lesson_ids() -> set:
    teacher = get_current_teacher()
    if teacher is None:
        return set()
    conn = _ai_conn()
    try:
        rows = conn.execute(
            "SELECT id FROM handout_lessons WHERE owner_teacher_id = ?", (teacher["id"],)
        ).fetchall()
    finally:
        conn.close()
    return {row["id"] for row in rows}


def note_lesson_id(note_id: int):
    conn = _ai_conn()
    try:
        row = conn.execute(
            "SELECT lesson_id FROM handout_notes WHERE id = ?", (note_id,)
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise ValueError("笔记不存在。")
    return row["lesson_id"]


def note_owner(note_id: int):
    conn = _ai_conn()
    try:
        row = conn.execute(
            "SELECT owner_teacher_id FROM handout_notes WHERE id = ?", (note_id,)
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise ValueError("笔记不存在。")
    return row["owner_teacher_id"]


def assert_note_id_access(note_id: int) -> None:
    """按笔记归属校验：备课台题级笔记（无讲义）也归老师，不再拒之门外。"""
    teacher = get_current_teacher()
    if teacher is None:
        return
    owner = note_owner(note_id)
    if owner != teacher["id"]:
        raise PermissionError("这条笔记不属于当前老师。")


def stamp_note_owner(note_id: int) -> None:
    owner = current_owner()
    if owner is None:
        return
    conn = _ai_conn()
    try:
        conn.execute(
            "UPDATE handout_notes SET owner_teacher_id = ? WHERE id = ? AND owner_teacher_id IS NULL",
            (owner, note_id),
        )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 学生归属（教师只可见/可管自己的学生；NULL = 管理员存量）
# ---------------------------------------------------------------------------

def _student_session():
    from mathbank.database import SessionLocal

    return SessionLocal()


def student_owner(student_id: int):
    from mathbank.database import Student

    session = _student_session()
    try:
        student = session.query(Student).filter(Student.id == int(student_id)).first()
        if student is None:
            raise ValueError("学生档案不存在。")
        return student.owner_teacher_id
    finally:
        session.close()


def assert_student_access(student_id: int) -> None:
    """教师只能碰自己的学生；管理员不受限。"""
    teacher = get_current_teacher()
    if teacher is None:
        return
    if student_owner(int(student_id)) != teacher["id"]:
        raise PermissionError("这名学生不属于当前老师。")


def stamp_student_owner(student_id: int) -> None:
    from mathbank.database import Student

    owner = current_owner()
    if owner is None:
        return
    session = _student_session()
    try:
        session.query(Student).filter(
            Student.id == int(student_id), Student.owner_teacher_id.is_(None)
        ).update({Student.owner_teacher_id: owner}, synchronize_session=False)
        session.commit()
    finally:
        session.close()


def assert_homework_access(homework_id: int) -> None:
    """模块七作业按 student_id 归属：教师只能碰自己学生的作业。"""
    teacher = get_current_teacher()
    if teacher is None:
        return
    conn = _ai_conn()
    try:
        row = conn.execute(
            "SELECT student_id FROM written_homeworks WHERE id = ?", (int(homework_id),)
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise ValueError("作业不存在。")
    if student_owner(int(row["student_id"] or 0)) != teacher["id"]:
        raise PermissionError("这份作业不属于当前老师。")


def teacher_student_ids() -> set:
    from mathbank.database import Student

    teacher = get_current_teacher()
    if teacher is None:
        return set()
    session = _student_session()
    try:
        return {
            row[0]
            for row in session.query(Student.id)
            .filter(Student.owner_teacher_id == teacher["id"]).all()
        }
    finally:
        session.close()


def filter_owned_students(rows: list) -> list:
    """教师会话下把已加载的学生行过滤成自己的；管理员原样返回。"""
    teacher = get_current_teacher()
    if teacher is None:
        return rows
    return [row for row in rows if getattr(row, "owner_teacher_id", None) == teacher["id"]]


# ---------------------------------------------------------------------------
# 重导出并发闸（PDF / Word / 讲义渲染共用，管理员与教师一起排队）
# ---------------------------------------------------------------------------

EXPORT_MAX_CONCURRENT = 2
_EXPORT_SLOTS = threading.BoundedSemaphore(EXPORT_MAX_CONCURRENT)
_EXPORT_WAIT_LOCK = threading.Lock()
_EXPORT_WAITING = 0
_EXPORT_RUNNING = 0


class ExportBusyError(RuntimeError):
    pass


def acquire_export_slot(timeout: float = 240.0) -> bool:
    global _EXPORT_WAITING, _EXPORT_RUNNING
    with _EXPORT_WAIT_LOCK:
        _EXPORT_WAITING += 1
    acquired = _EXPORT_SLOTS.acquire(timeout=timeout)
    with _EXPORT_WAIT_LOCK:
        _EXPORT_WAITING -= 1
        if acquired:
            _EXPORT_RUNNING += 1
    return acquired


def release_export_slot() -> None:
    global _EXPORT_RUNNING
    with _EXPORT_WAIT_LOCK:
        _EXPORT_RUNNING -= 1
    _EXPORT_SLOTS.release()


@contextmanager
def export_slot(timeout: float = 240.0):
    acquired = acquire_export_slot(timeout)
    if not acquired:
        raise ExportBusyError("导出排队繁忙，请稍后再试。")
    try:
        yield
    finally:
        release_export_slot()


def export_queue_status() -> dict:
    with _EXPORT_WAIT_LOCK:
        return {"running": _EXPORT_RUNNING, "waiting": _EXPORT_WAITING,
                "max_concurrent": EXPORT_MAX_CONCURRENT}