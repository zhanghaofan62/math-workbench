"""圣谱召唤师 · 按学生学情（BKT）实时出题。

老师口径（2026-11-28）：圣谱召唤师要从「只能刷一套固定题包」升级成
「按这个学生的学情出题」，这样每日任务既可以走勇者闯关，也可以走召唤师；
同时题包切换必须保留（老师指定练某一套时仍然能切回去）。

实现方式与勇者闯关的实时 BKT 完全同源：

* 选题复用 :mod:`mathbank.realtime_daily` 的 ``select_next_question``，同一个
  会话级 BKT（学生历史首次作答 + 本局作答回放），同一个年级/册次上限、
  同一个老师指定薄弱点、同样的冻结算力；不另写一套选择器。
* 判题在服务端完成（下发的公开题不含正确答案），每次作答写
  ``summoner_practice_attempts``；夜间 BKT 主账本导入把它当作第三类作答来源
  （``bkt_service._attempt_rows``），因此召唤师里做的题同样计入学生学情。
* 迷雾卡（答错重做）按 ``phase='review'`` 记录，不重复计入 BKT 证据，
  与勇者闯关的错题复活同口径。

本模块只做 HTTP 与持久化；题目选择与 BKT 推导仍由 ``realtime_daily`` /
``xkw_diagnosis`` 负责。数据库只新增两张表，不改任何既有表结构。
"""
from __future__ import annotations

import datetime as dt
import json
import random
import re
import sqlite3
import time
import uuid
from collections import Counter
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from mathbank.asset_security import AssetSecurityError, resolve_upload_asset
from mathbank.database import Student, get_db


CONTRACT_VERSION = 1
ROUTER_PREFIX = "/api/public/summoner"
DB_PATH = Path(__file__).resolve().parent.parent / "math_question_bank.db"

# 一局最多出多少道 BKT 题：召唤师一局通常 30–60 题，80 足够且能兜住状态体量。
DEFAULT_TARGET = 80
DEFAULT_MAX_PER_NODE = 2
DEFAULT_WEAK_MAX_PER_NODE = 3
# 练习记录保留天数：题目 payload（含解析）体积不小，老练习只用于当天的迷雾卡复习，
# 30 天足够；作答行早已被夜间 BKT 导入成事件，删掉不影响学情。
PRACTICE_RETENTION_DAYS = 30
MAX_NAME_LENGTH = 40
MAX_CLIENT_ID_LENGTH = 120
MAX_PAYLOAD_IMAGE_BYTES = 12 * 1024 * 1024

# 题目报错（2026-11-30 老师口径）：答前答后都能报，类型固定四种。
REPORT_TYPES = {
    "image_missing": "多图/缺图",
    "garbled": "乱码",
    "option_wrong": "选项不对",
    "other": "其他",
}
REPORT_SOURCES = {"bkt": "按学情出题（BKT）", "bank": "题包"}
MAX_REPORT_DESCRIPTION = 2000
MAX_REPORT_STEM = 6000
MAX_REPORT_OPTIONS = 8
MAX_REPORT_OPTION_CHARS = 2000
MAX_REPORT_IMAGES = 20
MAX_REPORT_CONTEXT = 120

_DIFFICULTY_LEVEL = {"basic": 1, "medium": 2, "advanced": 3}

# 一局最多上报几名真人玩家（同一台设备最多 4 人，留点余量防止伪造请求刷屏）。
MAX_COMPLETION_PLAYERS = 8


def _bounded_int(value: object, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return low
    return max(low, min(high, number))

_IMAGE_MARKDOWN = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


def _beijing_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=8)))


def _beijing_now_text() -> str:
    return _beijing_now().strftime("%Y-%m-%d %H:%M:%S")


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_schema() -> None:
    """自愈建表（不升 schema 版本，不动既有表）。"""

    conn = _conn()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS summoner_practice_runs (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              practice_id TEXT NOT NULL UNIQUE,
              student_id INTEGER NOT NULL,
              student_name TEXT NOT NULL DEFAULT '',
              practice_date TEXT NOT NULL DEFAULT '',
              status TEXT NOT NULL DEFAULT 'active',
              state_json TEXT NOT NULL DEFAULT '{}',
              created_at TEXT NOT NULL DEFAULT '',
              updated_at TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_summoner_practice_student
              ON summoner_practice_runs(student_id, practice_date);
            CREATE TABLE IF NOT EXISTS summoner_practice_attempts (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              practice_id TEXT NOT NULL,
              student_id INTEGER NOT NULL,
              question_id INTEGER NOT NULL,
              choice TEXT NOT NULL DEFAULT '',
              correct INTEGER NOT NULL DEFAULT 0,
              phase TEXT NOT NULL DEFAULT 'initial',
              client_id TEXT NOT NULL DEFAULT '',
              answered_at_ms INTEGER NOT NULL DEFAULT 0,
              result_json TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL DEFAULT '',
              UNIQUE(practice_id, client_id)
            );
            CREATE INDEX IF NOT EXISTS idx_summoner_attempt_student
              ON summoner_practice_attempts(student_id, answered_at_ms);
            CREATE TABLE IF NOT EXISTS summoner_question_reports (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              report_id TEXT NOT NULL UNIQUE,
              client_request_id TEXT NOT NULL UNIQUE,
              practice_id TEXT NOT NULL DEFAULT '',
              student_id INTEGER,
              student_name TEXT NOT NULL DEFAULT '',
              source TEXT NOT NULL DEFAULT 'bank',
              bank_id TEXT NOT NULL DEFAULT '',
              question_id TEXT NOT NULL DEFAULT '',
              context_text TEXT NOT NULL DEFAULT '',
              stem TEXT NOT NULL DEFAULT '',
              options_json TEXT NOT NULL DEFAULT '[]',
              images_json TEXT NOT NULL DEFAULT '[]',
              report_type TEXT NOT NULL DEFAULT 'other',
              description TEXT NOT NULL DEFAULT '',
              status TEXT NOT NULL DEFAULT 'open',
              created_at TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_summoner_report_created
              ON summoner_question_reports(created_at);
            CREATE INDEX IF NOT EXISTS idx_summoner_report_status
              ON summoner_question_reports(status, created_at);
            -- 一局玩完（远征结束 / 提前收工）的回执：老师靠它收到 Server酱 通知。
            -- 每人每天只留一条，同一天反复开局不会重复提醒。
            CREATE TABLE IF NOT EXISTS summoner_game_completions (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              student_id INTEGER NOT NULL,
              student_name TEXT NOT NULL DEFAULT '',
              practice_id TEXT NOT NULL DEFAULT '',
              practice_date TEXT NOT NULL DEFAULT '',
              answered INTEGER NOT NULL DEFAULT 0,
              correct INTEGER NOT NULL DEFAULT 0,
              reason TEXT NOT NULL DEFAULT '',
              duration_sec INTEGER NOT NULL DEFAULT 0,
              client_id TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL DEFAULT ''
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_summoner_completion_student_day
              ON summoner_game_completions(student_id, practice_date);
            """
        )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------- 学生与练习


def _normalize_name(value: object) -> str:
    return str(value or "").strip()[:MAX_NAME_LENGTH]


def resolve_student(db: Session, name: str) -> Student | None:
    """按姓名找学生；重名时优先带年级、且开了实时 BKT 的那一条。"""

    rows = db.query(Student).filter(Student.name == name).all()
    if not rows:
        return None
    if len(rows) == 1:
        return rows[0]

    def score(student: Student) -> tuple[int, int, int]:
        try:
            extra = json.loads(student.extra_json or "{}")
        except (TypeError, ValueError):
            extra = {}
        realtime = extra.get("realtime_daily") if isinstance(extra, dict) else None
        return (
            1 if isinstance(realtime, dict) and realtime.get("enabled") else 0,
            1 if (student.grade or "").strip() else 0,
            int(student.id or 0),
        )

    return sorted(rows, key=score, reverse=True)[0]


def _realtime_config(student: Student) -> dict:
    from mathbank.realtime_daily import parse_config

    config = parse_config(getattr(student, "extra_json", "{}"))
    return config if isinstance(config, dict) else {}


def _attempt_rows(db: Session, student_id: int, *, days: int):
    cutoff_ms = int(time.time() * 1000) - max(1, int(days)) * 86_400_000
    from mathbank.database import GameAttempt

    return (
        db.query(GameAttempt)
        .filter(
            GameAttempt.student_id == int(student_id),
            GameAttempt.phase == "initial",
            GameAttempt.answered_at_ms >= cutoff_ms,
        )
        .order_by(GameAttempt.answered_at_ms.asc(), GameAttempt.id.asc())
        .all()
    )


def _summoner_attempt_rows(student_id: int, *, days: int) -> list[dict]:
    cutoff_ms = int(time.time() * 1000) - max(1, int(days)) * 86_400_000
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT question_id, correct, answered_at_ms FROM summoner_practice_attempts "
            "WHERE student_id=? AND phase='initial' AND answered_at_ms>=? "
            "ORDER BY answered_at_ms ASC, id ASC",
            (int(student_id), cutoff_ms),
        ).fetchall()
    except sqlite3.OperationalError:
        rows = []
    finally:
        conn.close()
    return [dict(row) for row in rows]


def _seed_history(db: Session, student_id: int, *, days: int, limit: int = 400) -> list[dict]:
    """历史首次作答（闯关 + 召唤师）按时间回放成 BKT 证据。"""

    items: list[dict] = []
    for row in _attempt_rows(db, student_id, days=days):
        try:
            question_id = int(row.question_id)
        except (TypeError, ValueError):
            continue
        items.append({
            "question_id": question_id,
            "override": "correct" if row.correct else "wrong",
            "answered_at_ms": int(row.answered_at_ms or 0),
        })
    for row in _summoner_attempt_rows(student_id, days=days):
        items.append({
            "question_id": int(row["question_id"]),
            "override": "correct" if row["correct"] else "wrong",
            "answered_at_ms": int(row["answered_at_ms"] or 0),
        })
    items.sort(key=lambda item: item["answered_at_ms"])
    return [{"question_id": item["question_id"], "override": item["override"]} for item in items[-limit:]]


def _recent_ids(db: Session, student_id: int, *, days: int) -> list[int]:
    recent: set[int] = set()
    for row in _attempt_rows(db, student_id, days=days):
        try:
            recent.add(int(row.question_id))
        except (TypeError, ValueError):
            continue
    for row in _summoner_attempt_rows(student_id, days=days):
        recent.add(int(row["question_id"]))
    return sorted(recent)


def _new_state(db: Session, student: Student, *, practice_date: str) -> dict:
    from mathbank.bkt_chapter_ceiling import read_ceiling_for_student
    from mathbank.bkt_question_scope import read_scope_for_student
    from mathbank.realtime_daily import normalize_scope

    config = _realtime_config(student)
    days = int(config.get("history_days") or 21)
    try:
        target = int(config.get("target") or DEFAULT_TARGET)
    except (TypeError, ValueError):
        target = DEFAULT_TARGET
    # 召唤师一局题量由棋盘决定（可能多于也可能少于每日 30 题），不按每日题量截断。
    target = max(1, min(max(target, DEFAULT_TARGET), 120))
    return {
        "enabled": True,
        "target": target,
        "scope": normalize_scope(config.get("scope")),
        "ceiling": read_ceiling_for_student(student),
        # 老师指定的「BKT 出题范围」（只出某些章节 / 知识点）：设了就替代上限。
        "scope_include": read_scope_for_student(student),
        "asked": [],
        "nodes": {},
        "payloads": {},
        "states": {},
        "session_history": [],
        "weak_nodes": [str(item).strip() for item in (config.get("weak_nodes") or []) if str(item).strip()],
        "max_attempts_per_node": max(1, int(config.get("max_attempts_per_node") or DEFAULT_MAX_PER_NODE)),
        "weak_max_per_node": max(1, int(config.get("weak_max_per_node") or DEFAULT_WEAK_MAX_PER_NODE)),
        "base_history": _seed_history(db, student.id, days=days),
        "recent_ids": _recent_ids(db, student.id, days=days),
        "seed": f"summoner:{student.id}:{practice_date}:{random.randrange(1 << 30)}",
        "pending": None,
        "answered": 0,
        "correct": 0,
        "exhausted_reason": "",
        "started_at": _now_iso(),
    }


def _prune_old_runs() -> None:
    cutoff = (dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
              - dt.timedelta(days=PRACTICE_RETENTION_DAYS)).isoformat(timespec="seconds")
    conn = _conn()
    try:
        conn.execute(
            "DELETE FROM summoner_practice_attempts WHERE practice_id IN "
            "(SELECT practice_id FROM summoner_practice_runs WHERE created_at < ?)",
            (cutoff,),
        )
        conn.execute("DELETE FROM summoner_practice_runs WHERE created_at < ?", (cutoff,))
        conn.commit()
    except sqlite3.OperationalError:
        pass
    finally:
        conn.close()


def _insert_run(*, practice_id: str, student: Student, practice_date: str, state: dict) -> None:
    conn = _conn()
    now = _now_iso()
    try:
        conn.execute(
            "INSERT INTO summoner_practice_runs"
            "(practice_id, student_id, student_name, practice_date, status, state_json, created_at, updated_at)"
            " VALUES(?,?,?,?,'active',?,?,?)",
            (practice_id, int(student.id), student.name, practice_date,
             json.dumps(state, ensure_ascii=False), now, now),
        )
        conn.commit()
    finally:
        conn.close()


def _load_run(practice_id: str) -> dict | None:
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT * FROM summoner_practice_runs WHERE practice_id=?", (practice_id,),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    try:
        state = json.loads(row["state_json"] or "{}")
    except (TypeError, ValueError):
        state = {}
    return {"row": dict(row), "state": state}


def _save_run(practice_id: str, state: dict, *, status: str | None = None) -> None:
    conn = _conn()
    try:
        if status:
            conn.execute(
                "UPDATE summoner_practice_runs SET state_json=?, status=?, updated_at=? WHERE practice_id=?",
                (json.dumps(state, ensure_ascii=False), status, _now_iso(), practice_id),
            )
        else:
            conn.execute(
                "UPDATE summoner_practice_runs SET state_json=?, updated_at=? WHERE practice_id=?",
                (json.dumps(state, ensure_ascii=False), _now_iso(), practice_id),
            )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------- 选题与公开题


def _select_next(catalog, student: Student, state: dict):
    """按当前学情挑下一题；返回 (question_id, payload) 或 (None, None)。"""

    from mathbank.realtime_daily import grade_cap, normalize_scope, select_next_question

    asked = [int(value) for value in (state.get("asked") or [])]
    if len(asked) >= int(state.get("target") or DEFAULT_TARGET):
        state["exhausted_reason"] = "target_reached"
        return None, None
    history = [item for item in (state.get("base_history") or []) if isinstance(item, dict)]
    history.extend(item for item in (state.get("session_history") or []) if isinstance(item, dict))
    node_counts = Counter(str(value) for value in (state.get("nodes") or {}).values())
    ref, states, reason = select_next_question(
        catalog,
        history=history,
        weak_nodes=state.get("weak_nodes") or [],
        used_ids=asked,
        recent_ids=state.get("recent_ids") or [],
        node_counts=node_counts,
        cap=grade_cap(student.grade),
        seed=str(state.get("seed") or ""),
        max_per_node=int(state.get("max_attempts_per_node") or DEFAULT_MAX_PER_NODE),
        weak_max_per_node=int(state.get("weak_max_per_node") or DEFAULT_WEAK_MAX_PER_NODE),
        scope=normalize_scope(state.get("scope")),
        ceiling=state.get("ceiling") if isinstance(state.get("ceiling"), dict) else None,
        scope_include=state.get("scope_include") if isinstance(state.get("scope_include"), dict) else None,
    )
    if ref is None:
        state["exhausted_reason"] = reason
        return None, None
    payload = (getattr(catalog, "payloads", {}) or {}).get(int(ref.question_id))
    if not isinstance(payload, dict) or not payload:
        state["exhausted_reason"] = "payload_missing"
        return None, None
    state["asked"] = [*asked, int(ref.question_id)]
    state.setdefault("nodes", {})[str(ref.question_id)] = ref.node_id
    state.setdefault("payloads", {})[str(ref.question_id)] = payload
    state["states"] = {
        node_id: {
            "attempts": int(value.get("attempts") or 0),
            "correct": int(value.get("correct") or 0),
            "mastery": round(float(value.get("mastery") or 0.0), 4),
            "status": value.get("status") or "unknown",
        }
        for node_id, value in states.items()
    }
    state["last_reason"] = reason
    state["last_question_node"] = ref.node_id
    state["pending"] = int(ref.question_id)
    return int(ref.question_id), payload


def _image_references(payload: dict) -> list[str]:
    references: list[str] = []

    def collect(value: object) -> None:
        for match in _IMAGE_MARKDOWN.finditer(str(value or "")):
            references.append(match.group(2).strip())

    collect(payload.get("content"))
    for option in payload.get("options") or []:
        collect(option)
    for path in payload.get("image_paths") or []:
        if str(path or "").strip():
            references.append(str(path).strip())
    return list(dict.fromkeys(reference for reference in references if reference))


def _asset_url(practice_id: str, question_id: int, index: int) -> str:
    return f"{ROUTER_PREFIX}/asset/{practice_id}/{question_id}/{index}"


def _public_question(practice_id: str, question_id: int, payload: dict) -> dict:
    references = _image_references(payload)
    urls = {reference: _asset_url(practice_id, question_id, index)
            for index, reference in enumerate(references)}

    def rewrite(value: object) -> str:
        source = str(value or "")
        return _IMAGE_MARKDOWN.sub(
            lambda match: f"![{match.group(1)}]({urls.get(match.group(2).strip(), match.group(2))})",
            source,
        )

    points = payload.get("knowledge_points") if isinstance(payload.get("knowledge_points"), list) else []
    point = points[0] if points else None
    title = point.get("title") if isinstance(point, dict) else str(point or "")
    original_content = str(payload.get("content") or "")
    inline_references = {match.group(2).strip() for match in _IMAGE_MARKDOWN.finditer(original_content)}
    content = rewrite(original_content)
    extra_images = [urls[reference] for reference in references if reference not in inline_references]
    return {
        "id": str(question_id),
        "stem": content,
        "options": [rewrite(option) for option in (payload.get("options") or [])],
        "difficulty": _DIFFICULTY_LEVEL.get(str(payload.get("difficulty") or ""), 2),
        "kp": str(title or "")[:24],
        "images": extra_images,
    }


def _judge(payload: dict, choice: str) -> bool:
    answer = str(payload.get("answer") or "").strip().upper()
    return bool(choice) and choice == answer


def _normalize_choice(value: object) -> str:
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, (int, float)):
        index = int(value)
        return chr(65 + index) if 0 <= index <= 3 else ""
    text = str(value).strip().upper()
    if text in {"A", "B", "C", "D"}:
        return text
    if text.isdigit() and 0 <= int(text) <= 3:
        return chr(65 + int(text))
    return ""


# ---------------------------------------------------------------- 路由


def create_router(*, load_catalog: Callable, uploads_dir: str, url_prefix: str) -> APIRouter:
    ensure_schema()
    router = APIRouter(prefix=ROUTER_PREFIX)

    def _error(status: int, code: str, message: str) -> HTTPException:
        return HTTPException(status_code=status, detail={"code": code, "message": message})

    def _next_public(practice_id: str, student: Student, state: dict) -> dict | None:
        pending = state.get("pending")
        if pending is not None:
            payload = (state.get("payloads") or {}).get(str(pending))
            if isinstance(payload, dict) and payload:
                return _public_question(practice_id, int(pending), payload)
        catalog = load_catalog()
        question_id, payload = _select_next(catalog, student, state)
        if question_id is None:
            return None
        return _public_question(practice_id, question_id, payload)

    @router.post("/practice")
    def start_practice(payload: dict, db: Session = Depends(get_db)):
        name = _normalize_name(payload.get("studentName"))
        if not name:
            raise _error(400, "VALIDATION_ERROR", "请先填写姓名")
        student = resolve_student(db, name)
        if student is None:
            raise _error(404, "NOT_FOUND", f"找不到「{name}」这个名字，请和老师登记的姓名核对一下")
        if bool(getattr(student, "bkt_excluded", False)):
            raise _error(409, "INVALID_STATE", "老师没有给这个名字开 BKT 出题，先选题包练习吧")
        _prune_old_runs()
        practice_id = random.getrandbits(128).to_bytes(16, "big").hex()
        practice_date = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date().isoformat()
        state = _new_state(db, student, practice_date=practice_date)
        _insert_run(practice_id=practice_id, student=student, practice_date=practice_date, state=state)
        question = _next_public(practice_id, student, state)
        _save_run(practice_id, state, status="active" if question else "exhausted")
        return {
            "contractVersion": CONTRACT_VERSION,
            "practiceId": practice_id,
            "studentName": student.name,
            "question": question,
        }

    @router.post("/practice/{practice_id}/next")
    def next_question(practice_id: str, db: Session = Depends(get_db)):
        run = _load_run(practice_id)
        if run is None:
            raise _error(404, "NOT_FOUND", "这次练习已经结束，请重新开始一局")
        student = db.query(Student).filter(Student.id == int(run["row"]["student_id"])).first()
        if student is None:
            raise _error(409, "INVALID_STATE", "学生档案不存在了")
        state = run["state"]
        question = _next_public(practice_id, student, state)
        _save_run(practice_id, state, status="active" if question else "exhausted")
        return {"contractVersion": CONTRACT_VERSION, "question": question,
                "asked": len(state.get("asked") or []),
                "exhausted": question is None}

    @router.post("/practice/{practice_id}/answer")
    def answer(practice_id: str, payload: dict, db: Session = Depends(get_db)):
        client_id = str(payload.get("clientRequestId") or "").strip()
        if not client_id or len(client_id) > MAX_CLIENT_ID_LENGTH:
            raise _error(400, "VALIDATION_ERROR", "请求编号无效")
        run = _load_run(practice_id)
        if run is None:
            raise _error(404, "NOT_FOUND", "这次练习已经结束，请重新开始一局")
        student = db.query(Student).filter(Student.id == int(run["row"]["student_id"])).first()
        if student is None:
            raise _error(409, "INVALID_STATE", "学生档案不存在了")
        state = run["state"]
        try:
            question_id = int(payload.get("questionId"))
        except (TypeError, ValueError):
            raise _error(400, "VALIDATION_ERROR", "题目编号无效") from None
        question_payload = (state.get("payloads") or {}).get(str(question_id))
        if not isinstance(question_payload, dict) or not question_payload:
            raise _error(409, "INVALID_STATE", "这道题不属于本次练习")
        phase = str(payload.get("phase") or "initial")
        if phase not in {"initial", "review"}:
            raise _error(400, "VALIDATION_ERROR", "作答阶段无效")
        choice = _normalize_choice(payload.get("choice"))
        correct = _judge(question_payload, choice)
        answer_letter = str(question_payload.get("answer") or "").strip().upper()

        conn = _conn()
        try:
            existing = conn.execute(
                "SELECT result_json FROM summoner_practice_attempts WHERE practice_id=? AND client_id=?",
                (practice_id, client_id),
            ).fetchone()
        finally:
            conn.close()
        if existing is not None:
            try:
                return json.loads(existing["result_json"] or "{}")
            except (TypeError, ValueError):
                raise _error(409, "IDEMPOTENCY_CONFLICT", "同一条作答已记录，但结果无法回放") from None

        next_question = None
        if phase == "initial":
            conn = _conn()
            try:
                repeat = conn.execute(
                    "SELECT result_json FROM summoner_practice_attempts "
                    "WHERE practice_id=? AND question_id=? AND phase='initial' LIMIT 1",
                    (practice_id, question_id),
                ).fetchone()
            finally:
                conn.close()
            if repeat is not None:
                try:
                    return json.loads(repeat["result_json"] or "{}")
                except (TypeError, ValueError):
                    pass
            state["session_history"] = [
                *(state.get("session_history") or []),
                {"question_id": question_id, "override": "correct" if correct else "wrong"},
            ]
            state["answered"] = int(state.get("answered") or 0) + 1
            if correct:
                state["correct"] = int(state.get("correct") or 0) + 1
            if state.get("pending") == question_id:
                state["pending"] = None
            if state.get("pending") is None:
                catalog = load_catalog()
                selected_id, selected_payload = _select_next(catalog, student, state)
                if selected_id is not None:
                    next_question = _public_question(practice_id, selected_id, selected_payload)
        result = {
            "contractVersion": CONTRACT_VERSION,
            "feedback": {
                "questionId": question_id,
                "correct": bool(correct),
                "correctAnswer": answer_letter,
                "correctIndex": (ord(answer_letter) - 65) if answer_letter in {"A", "B", "C", "D"} else -1,
                "explanation": str(question_payload.get("explanation") or ""),
                "phase": phase,
            },
            "nextQuestion": next_question,
            "asked": len(state.get("asked") or []),
            "answered": int(state.get("answered") or 0),
            "correctCount": int(state.get("correct") or 0),
            "exhausted": phase == "initial" and next_question is None,
        }
        conn = _conn()
        try:
            conn.execute(
                "INSERT INTO summoner_practice_attempts"
                "(practice_id, student_id, question_id, choice, correct, phase, client_id,"
                " answered_at_ms, result_json, created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (practice_id, int(student.id), question_id, choice, 1 if correct else 0, phase,
                 client_id, int(time.time() * 1000), json.dumps(result, ensure_ascii=False), _now_iso()),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            pass
        finally:
            conn.close()
        _save_run(practice_id, state, status="active" if (next_question or state.get("pending")) else "exhausted")
        return result

    @router.post("/practice/{practice_id}/hint")
    def hint(practice_id: str, payload: dict):
        run = _load_run(practice_id)
        if run is None:
            raise _error(404, "NOT_FOUND", "这次练习已经结束，请重新开始一局")
        state = run["state"]
        try:
            question_id = int(payload.get("questionId"))
        except (TypeError, ValueError):
            raise _error(400, "VALIDATION_ERROR", "题目编号无效") from None
        question_payload = (state.get("payloads") or {}).get(str(question_id))
        if not isinstance(question_payload, dict) or not question_payload:
            raise _error(409, "INVALID_STATE", "这道题不属于本次练习")
        options = question_payload.get("options") or []
        answer = str(question_payload.get("answer") or "").strip().upper()
        answer_index = (ord(answer) - 65) if answer in {"A", "B", "C", "D"} else -1
        wrongs = [index for index in range(len(options)) if index != answer_index]
        if not wrongs:
            raise _error(409, "INVALID_STATE", "这道题没有可排除的选项")
        return {"contractVersion": CONTRACT_VERSION, "removeIndex": random.choice(wrongs)}

    @router.post("/practice/{practice_id}/verify")
    def verify_choice(practice_id: str, payload: dict):
        """启示（2026-11-30）：判断学生指定的这个选项对不对，不揭晓正确答案。

        答案不下发浏览器，所以只能由服务端回答「你指的这个选项正确吗」。
        只读、不写作答、不算一次作答；同一题可以反复调用（一张启示消耗一次）。
        """
        run = _load_run(practice_id)
        if run is None:
            raise _error(404, "NOT_FOUND", "这次练习已经结束，请重新开始一局")
        state = run["state"]
        try:
            question_id = int(payload.get("questionId"))
        except (TypeError, ValueError):
            raise _error(400, "VALIDATION_ERROR", "题目编号无效") from None
        question_payload = (state.get("payloads") or {}).get(str(question_id))
        if not isinstance(question_payload, dict) or not question_payload:
            raise _error(409, "INVALID_STATE", "这道题不属于本次练习")
        choice = _normalize_choice(payload.get("choice"))
        if not choice:
            raise _error(400, "VALIDATION_ERROR", "选项无效")
        return {
            "contractVersion": CONTRACT_VERSION,
            "questionId": question_id,
            "choice": choice,
            "correct": bool(_judge(question_payload, choice)),
        }

    @router.post("/game-completed")
    def game_completed(payload: dict, db: Session = Depends(get_db)):
        """Atomically persist each daily completion and its reward; local only."""

        raw_players = payload.get("players")
        if not isinstance(raw_players, list):
            raise _error(400, "VALIDATION_ERROR", "缺少玩家名单")
        reason = str(payload.get("reason") or "").strip()[:60]
        duration = _bounded_int(payload.get("durationSec"), 0, 24 * 3600)
        client_id = str(payload.get("clientRequestId") or "").strip()[:MAX_CLIENT_ID_LENGTH]
        practice_date = _beijing_now().date().isoformat()
        recorded: list[dict] = []
        skipped: list[str] = []
        from mathbank import coin_rewards
        coin_rewards.ensure_schema()  # executescript must run before the write transaction
        conn = _conn()
        try:
            for item in raw_players[:MAX_COMPLETION_PLAYERS]:
                if not isinstance(item, dict):
                    continue
                name = _normalize_name(item.get("studentName"))
                student = resolve_student(db, name) if name else None
                if student is None:
                    skipped.append(name or "未填姓名")
                    continue
                practice_id = str(item.get("practiceId") or "").strip()[:64]
                answered = _bounded_int(item.get("answered"), 0, 100000)
                correct = _bounded_int(item.get("correct"), 0, answered)
                cursor = conn.execute(
                    "INSERT OR IGNORE INTO summoner_game_completions"
                    "(student_id, student_name, practice_id, practice_date, answered, correct,"
                    " reason, duration_sec, client_id, created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (int(student.id), student.name, practice_id, practice_date, answered, correct,
                     reason, duration, client_id, _beijing_now_text()),
                )
                if cursor.rowcount:
                    recorded.append({"studentId": int(student.id), "studentName": student.name})
                # Always ensure the ledger row, even for receipts from earlier versions.
                # A uniqueness conflict on this exact daily key is the only ignored error.
                conn.execute(
                    "INSERT INTO student_coin_ledger(student_id, source, ref, amount, seen_at, created_at) "
                    "VALUES(?, 'summoner', ?, 1, '', ?) ON CONFLICT(student_id, source, ref) DO NOTHING",
                    (int(student.id), practice_date, coin_rewards.now_text()),
                )
            conn.commit()
        except sqlite3.Error:
            conn.rollback()
            raise _error(503, "RETRY_RECEIPT", "保存失败，可安全重试")
        finally:
            conn.close()
        return {
            "contractVersion": CONTRACT_VERSION,
            "practiceDate": practice_date,
            "recorded": recorded,
            "skipped": skipped,
        }

    @router.post("/question-reports")
    def create_question_report(payload: dict, db: Session = Depends(get_db)):
        """学生报错：答前答后都能提交，同一 ``clientRequestId`` 幂等。"""

        client_id = str(payload.get("clientRequestId") or "").strip()
        report_type = str(payload.get("type") or "").strip()
        source = str(payload.get("source") or "bank").strip()
        question_id = str(payload.get("questionId") or "").strip()[:160]
        if (not client_id or len(client_id) > MAX_CLIENT_ID_LENGTH
                or report_type not in REPORT_TYPES or source not in REPORT_SOURCES
                or not question_id):
            raise _error(400, "VALIDATION_ERROR", "报错参数无效")
        description = str(payload.get("description") or "")[:MAX_REPORT_DESCRIPTION]
        stem = str(payload.get("stem") or "")[:MAX_REPORT_STEM]
        raw_options = payload.get("options")
        options = ([str(item)[:MAX_REPORT_OPTION_CHARS] for item in raw_options[:MAX_REPORT_OPTIONS]]
                   if isinstance(raw_options, list) else [])
        raw_images = payload.get("images")
        images = ([str(item)[:500] for item in raw_images[:MAX_REPORT_IMAGES]]
                  if isinstance(raw_images, list) else [])
        context_text = str(payload.get("context") or "").strip()[:MAX_REPORT_CONTEXT]
        bank_id = str(payload.get("bankId") or "").strip()[:120]
        practice_id = str(payload.get("practiceId") or "").strip()[:64]
        student_name = _normalize_name(payload.get("studentName"))
        student_id = None
        if practice_id:
            run = _load_run(practice_id)
            if run is not None:
                student_id = int(run["row"].get("student_id") or 0) or None
                student_name = str(run["row"].get("student_name") or student_name)[:MAX_NAME_LENGTH]
        if student_id is None and student_name:
            student = resolve_student(db, student_name)
            if student is not None:
                student_id = int(student.id)
        conn = _conn()
        try:
            existing = conn.execute(
                "SELECT * FROM summoner_question_reports WHERE client_request_id = ?",
                (client_id,),
            ).fetchone()
            if existing is not None:
                if (str(existing["question_id"]) != question_id
                        or str(existing["report_type"]) != report_type
                        or str(existing["description"]) != description):
                    raise _error(409, "IDEMPOTENCY_CONFLICT", "同一请求编号的报错内容不一致")
                return {
                    "contractVersion": CONTRACT_VERSION,
                    "reportId": existing["report_id"],
                    "status": existing["status"],
                    "createdAt": existing["created_at"],
                    "idempotent": True,
                }
            report_id = "sqr-" + uuid.uuid4().hex
            created_at = _beijing_now_text()
            conn.execute(
                """INSERT INTO summoner_question_reports
                   (report_id, client_request_id, practice_id, student_id, student_name,
                    source, bank_id, question_id, context_text, stem, options_json,
                    images_json, report_type, description, status, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)""",
                (report_id, client_id, practice_id, student_id, student_name,
                 source, bank_id, question_id, context_text, stem,
                 json.dumps(options, ensure_ascii=False),
                 json.dumps(images, ensure_ascii=False),
                 report_type, description, created_at),
            )
            conn.commit()
        finally:
            conn.close()
        return {
            "contractVersion": CONTRACT_VERSION,
            "reportId": report_id,
            "status": "open",
            "createdAt": created_at,
            "idempotent": False,
        }

    @router.get("/question-reports/today.txt")
    def export_question_reports(request: Request, date: str = ""):
        """老师端下载某天的召唤师报错（带学生当时看到的题目快照）。"""

        from mathbank.homework_api import _require_teacher

        _require_teacher(request)
        target_date = str(date or "").strip() or _beijing_now().date().isoformat()
        try:
            dt.date.fromisoformat(target_date)
        except ValueError:
            raise _error(400, "VALIDATION_ERROR", "日期格式必须为 YYYY-MM-DD") from None
        conn = _conn()
        try:
            rows = conn.execute(
                """SELECT * FROM summoner_question_reports
                   WHERE substr(created_at, 1, 10) = ? ORDER BY id ASC""",
                (target_date,),
            ).fetchall()
        finally:
            conn.close()
        lines = [
            "圣谱召唤师 · 今日题目报错",
            f"日期：{target_date}（北京时间）",
            f"记录数：{len(rows)}",
            "=" * 72,
        ]
        for index, row in enumerate(rows, 1):
            try:
                options = json.loads(row["options_json"] or "[]")
            except (TypeError, ValueError):
                options = []
            try:
                images = json.loads(row["images_json"] or "[]")
            except (TypeError, ValueError):
                images = []
            option_lines = [f"  {chr(65 + i)}. {value}" for i, value in enumerate(options) if str(value).strip()]
            lines.extend([
                f"[{index}] 报错编号：{row['report_id']}",
                f"学生：{row['student_name'] or '未填姓名'}",
                f"题源：{REPORT_SOURCES.get(str(row['source']), row['source'] or '未知')}"
                + (f" · 题包 {row['bank_id']}" if row["bank_id"] else "")
                + (f" · 练习 {row['practice_id']}" if row["practice_id"] and row["source"] == "bkt" else ""),
                f"题目编号：{row['question_id'] or '未知'}",
                f"场景：{row['context_text'] or '未知'}",
                f"报错类型：{REPORT_TYPES.get(str(row['report_type']), '其他')}",
                f"提交时间：{row['created_at'] or '未知'}",
                f"处理状态：{row['status'] or 'open'}",
                f"学生填写：{row['description'] or '（未填写补充说明）'}",
                f"题目文字：{row['stem'] or '（未带题目快照）'}",
                *(["选项：" + "\n".join(option_lines)] if option_lines else []),
                f"图片：{len(images)} 张" + ("" if not images else " · " + "；".join(images)),
                "-" * 72,
            ])
        if not rows:
            lines.append("这一天没有圣谱召唤师的题目报错记录。")
        content = "\ufeff" + "\n".join(lines) + "\n"
        return Response(
            content=content.encode("utf-8"),
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition":
                     f'attachment; filename="summoner-question-reports-{target_date}.txt"'},
        )

    @router.get("/practice/{practice_id}")
    def practice_status(practice_id: str):
        run = _load_run(practice_id)
        if run is None:
            raise _error(404, "NOT_FOUND", "这次练习已经结束，请重新开始一局")
        state = run["state"]
        return {
            "contractVersion": CONTRACT_VERSION,
            "practiceId": practice_id,
            "studentName": run["row"].get("student_name") or "",
            "asked": len(state.get("asked") or []),
            "answered": int(state.get("answered") or 0),
            "correctCount": int(state.get("correct") or 0),
            "exhausted": bool(state.get("exhausted_reason")),
        }

    @router.get("/asset/{practice_id}/{question_id}/{asset_index}")
    def question_asset(practice_id: str, question_id: int, asset_index: int):
        run = _load_run(practice_id)
        if run is None:
            raise _error(404, "NOT_FOUND", "这次练习已经结束")
        question_payload = (run["state"].get("payloads") or {}).get(str(question_id))
        if not isinstance(question_payload, dict) or not question_payload:
            raise _error(404, "NOT_FOUND", "题目图片不存在")
        references = _image_references(question_payload)
        if asset_index < 0 or asset_index >= len(references):
            raise _error(404, "NOT_FOUND", "题目图片不存在")
        try:
            asset_path = resolve_upload_asset(
                references[asset_index], uploads_dir=uploads_dir, url_prefix=url_prefix,
            )
        except (AssetSecurityError, TypeError, OSError) as exc:
            raise _error(404, "NOT_FOUND", "题目图片不可用") from exc
        if asset_path.stat().st_size > MAX_PAYLOAD_IMAGE_BYTES:
            raise _error(413, "VALIDATION_ERROR", "题目图片超过大小限制")
        return FileResponse(asset_path, headers={"Cache-Control": "private, max-age=600"})

    return router