"""Read-only session-BKT diagnosis API over the frozen XKW catalog.

The route never writes the main BKT ledger, never publishes a package and never
authenticates a teacher. It is deterministic: the same scope + history + seed
always yields the same next question, which is what makes "one question at a
time" resumable. Answers are only echoed back for a question that was already
answered, so the next question payload never carries a solution.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from typing import Callable, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mathbank.xkw_diagnosis import (
    DEFAULT_PARAMS,
    _verdict,
    build_catalog,
    public_question,
    quick_targets,
    scope_nodes,
    select_next,
    summary_states,
)

MODE_LIMITS = {"quick": 18, "screen": 40, "topic": 16}
CACHE_TTL_SECONDS = 300
_MAX_HISTORY = 60

_CATALOG_LOCK = threading.Lock()
_CATALOG_CACHE: dict[str, tuple[float, object]] = {}


def _auth(request: Request, response: Response, x_local_token: Optional[str] = Header(None)):
    response.headers["Cache-Control"] = "no-store"
    expected = getattr(request.app.state, "local_token", None)
    if not isinstance(expected, str) or not expected.strip() or not isinstance(x_local_token, str):
        raise HTTPException(403, "无效或缺失本地令牌")
    if not secrets.compare_digest(expected.encode("utf-8"), x_local_token.encode("utf-8")):
        raise HTTPException(403, "无效或缺失本地令牌")


def _failure(reason: str) -> dict:
    """Bounded audit log so a broken pool is visible instead of silently empty."""
    try:
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent
        path = root / "data_backup" / "xkw_diagnosis" / "api-log.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file() and path.stat().st_size > 2 * 1024 * 1024:
            return {"logged": False}
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "reason": reason},
                                    ensure_ascii=False) + "\n")
        return {"logged": True}
    except OSError:
        return {"logged": False}


class Scope(BaseModel):
    mode: str = "quick"
    grade: int = 8
    semester: str = "上"
    topic_id: Optional[str] = None
    target_ids: list[str] = Field(default_factory=list)
    # 册内章号上限（「学到第几章」）：None 表示整册，与历史行为一致。
    # 只加字段不改契约，旧调用方不传时行为不变；见 mathbank.xkw_diagnosis.scope_nodes。
    chapter_ceiling: Optional[int] = Field(default=None, ge=1)

    model_config = ConfigDict(extra="forbid")


class HistoryItem(BaseModel):
    question_id: int
    answer: Optional[str] = None
    assisted: bool = False
    override: Optional[str] = None

    model_config = ConfigDict(extra="forbid")


class StepRequest(BaseModel):
    scope: Scope
    history: list[HistoryItem] = Field(default_factory=list)
    exclude_ids: list[int] = Field(default_factory=list)
    limit: Optional[int] = None
    seed: str = ""
    final: bool = False

    model_config = ConfigDict(extra="forbid")


def _read_rows(connection):
    revision = connection.execute(
        "SELECT revision FROM xkw_catalog_revisions WHERE status='published' ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    if revision is None:
        raise HTTPException(503, "学科网目录尚未发布")
    revision = str(revision[0])
    node_rows = connection.execute(
        "SELECT node_id,title,path_text FROM xkw_node_revisions WHERE revision=? ORDER BY path_text",
        (revision,),
    ).fetchall()
    location_revision = connection.execute(
        "SELECT revision FROM xkw_node_locations ORDER BY revision DESC LIMIT 1"
    ).fetchone()
    location_rows = []
    if location_revision is not None:
        location_rows = connection.execute(
            "SELECT node_id,grade,term,chapter FROM xkw_node_locations WHERE revision=? AND status='confirmed'",
            (location_revision[0],),
        ).fetchall()
    relation_revision = connection.execute(
        "SELECT revision FROM xkw_relation_revisions ORDER BY revision DESC LIMIT 1"
    ).fetchone()
    edge_rows = []
    if relation_revision is not None:
        edge_rows = connection.execute(
            "SELECT prerequisite_id,successor_id FROM xkw_relations WHERE revision=? AND status='confirmed'",
            (relation_revision[0],),
        ).fetchall()
    labels = connection.execute(
        "SELECT question_id,node_id,question_baseline_sha256 FROM xkw_question_label_revisions"
    ).fetchall()
    return revision, node_rows, location_rows, edge_rows, labels


def _build(connection_factory: Callable, fetch_payloads: Callable, *, force: bool = False):
    with _CATALOG_LOCK:
        cached = _CATALOG_CACHE.get("default")
        if cached and not force and time.time() - cached[0] < CACHE_TTL_SECONDS:
            return cached[1]
        connection = connection_factory()
        try:
            revision, node_rows, location_rows, edge_rows, labels = _read_rows(connection)
        finally:
            connection.close()
        ids = [int(row[0]) for row in labels]
        payloads = fetch_payloads(ids)
        question_rows = []
        for question_id, node_id, _baseline in labels:
            payload = payloads.get(int(question_id))
            if not payload:
                continue
            question_rows.append((
                int(question_id),
                str(node_id),
                str(payload.get("question_bank_difficulty") or payload.get("difficulty") or ""),
                str(payload.get("answer") or ""),
            ))
        catalog = build_catalog(
            revision=revision,
            node_rows=node_rows,
            location_rows=location_rows,
            edge_rows=edge_rows,
            question_rows=question_rows,
        )
        digest = hashlib.sha256(
            "|".join(f"{ref.question_id}:{ref.node_id}" for refs in catalog.questions_by_node.values() for ref in refs)
            .encode("utf-8")
        ).hexdigest()
        catalog.pool_hash = digest[:16]  # type: ignore[attr-defined]
        catalog.payloads = payloads  # type: ignore[attr-defined]
        _CATALOG_CACHE["default"] = (time.time(), catalog)
        return catalog


def load_catalog(connection_factory: Callable, fetch_payloads: Callable, *, force: bool = False):
    """Shared read-only catalog (cached) for the diagnosis API and daily pilot.

    Both callers must see the same frozen pool revision; sharing the cache also
    keeps the per-answer daily selection from re-reading ~9.5k labels.
    """
    return _build(connection_factory, fetch_payloads, force=force)


def _node_payload(catalog, node_id: str) -> dict:
    node = catalog.nodes[node_id]
    return {
        "node_id": node.node_id,
        "title": node.title,
        "path": node.path_text,
        "domain": node.domain,
        "grade": node.grade,
        "semester": node.semester,
        "chapter": node.chapter,
        "type": node.node_type,
        "question_count": len(catalog.questions_by_node.get(node_id, ())),
    }


def create_router(connection_factory: Callable[[], object],
                  fetch_payloads: Callable[[list[int]], dict]) -> APIRouter:
    router = APIRouter(prefix="/api/xkw-diagnosis", dependencies=[Depends(_auth)])

    def catalog_or_503(force: bool = False):
        try:
            return _build(connection_factory, fetch_payloads, force=force)
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001 - log and fail closed with a reason
            _failure(f"catalog_build_failed: {type(exc).__name__}: {exc}")
            raise HTTPException(503, "诊断题池暂时不可用") from exc

    @router.get("/catalog")
    def get_catalog(refresh: bool = Query(False)):
        catalog = catalog_or_503(force=bool(refresh))
        nodes = [
            _node_payload(catalog, node_id)
            for node_id in catalog.nodes
            if catalog.questions_by_node.get(node_id)
        ]
        nodes.sort(key=lambda item: (item["grade"], item["semester"], item["path"]))
        edges = [
            {"prerequisite": prerequisite, "successor": successor}
            for successor, prerequisites in catalog.prerequisite_of.items()
            for prerequisite in prerequisites
        ]
        return {
            "revision": catalog.revision,
            "pool_hash": getattr(catalog, "pool_hash", ""),
            "params": {
                "prior": DEFAULT_PARAMS.prior,
                "learns": DEFAULT_PARAMS.learns,
                "guesses": DEFAULT_PARAMS.guesses,
                "slips": DEFAULT_PARAMS.slips,
                "forgets": DEFAULT_PARAMS.forgets,
            },
            "node_count": len(nodes),
            "question_count": sum(item["question_count"] for item in nodes),
            "nodes": nodes,
            "edges": edges,
        }

    @router.post("/step")
    def step(request: StepRequest):
        catalog = catalog_or_503()
        mode = request.scope.mode if request.scope.mode in MODE_LIMITS else "quick"
        limit = request.limit or MODE_LIMITS[mode]
        try:
            limit = max(1, min(int(limit), 60))
        except (TypeError, ValueError):
            limit = MODE_LIMITS[mode]
        history = [item.model_dump() for item in request.history][:_MAX_HISTORY]
        exclude = {int(item) for item in request.exclude_ids if int(item) > 0}
        declared = [str(item) for item in request.scope.target_ids]
        if declared:
            node_ids = [item for item in declared if item in catalog.nodes and catalog.questions_by_node.get(item)]
        else:
            node_ids = scope_nodes(
                catalog,
                mode=mode,
                grade=int(request.scope.grade),
                semester="下" if request.scope.semester == "下" else "上",
                topic_id=request.scope.topic_id,
                chapter_ceiling=request.scope.chapter_ceiling,
            )
            if mode == "quick":
                node_ids = quick_targets(catalog, node_ids, seed=request.seed or "seed", wanted=7)
        if not node_ids:
            return {
                "finished": True, "reason": "scope_empty", "progress": {"asked": len(history), "limit": limit, "tested": 0},
                "target_count": 0, "states": [], "next": None,
            }
        if request.final:
            states = summary_states(catalog, history=history)
            return {
                "finished": True,
                "reason": "submitted",
                "progress": {"asked": len(history), "limit": limit, "tested": len(states)},
                "target_count": len(node_ids),
                "states": states,
                "next": None,
            }
        ref, states, reason = select_next(
            catalog,
            node_ids=node_ids,
            history=history,
            params=DEFAULT_PARAMS,
            seed=request.seed or "seed",
            excluded_ids=exclude,
            limit=limit,
        )
        state_view = []
        for node_id, state in states.items():
            node = catalog.nodes.get(node_id)
            if node is None:
                continue
            state_view.append({
                "node_id": node_id,
                "title": node.title,
                "status": state["status"],
                "attempts": state["attempts"],
                "correct": state["correct"],
                "mastery": round(float(state["mastery"]), 4),
            })
        if ref is None:
            return {
                "finished": True,
                "reason": reason,
                "progress": {"asked": len(history), "limit": limit, "tested": len(state_view)},
                "target_count": len(node_ids),
                "states": state_view,
                "feedback": _feedback_for_last(catalog, history, getattr(catalog, "payloads", {})),
                "next": None,
            }
        payload = getattr(catalog, "payloads", {}).get(ref.question_id) or {}
        node = catalog.nodes[ref.node_id]
        feedback = _feedback_for_last(catalog, history, getattr(catalog, "payloads", {}))
        next_question = public_question(payload, ref, node)
        return {
            "finished": False,
            "reason": reason,
            "progress": {"asked": len(history), "limit": limit, "tested": len(state_view)},
            "target_count": len(node_ids),
            "states": state_view,
            "feedback": feedback,
            "next": next_question,
        }

    return router


def _feedback_for_last(catalog, history, payloads) -> dict | None:
    """Reveal the answer only for a question the student already answered."""
    if not history:
        return None
    by_question = {ref.question_id: ref for refs in catalog.questions_by_node.values() for ref in refs}
    for item in reversed(history):
        try:
            question_id = int(item.get("question_id"))
        except (TypeError, ValueError):
            continue
        ref = by_question.get(question_id)
        if ref is None:
            continue
        verdict = _verdict(item, ref)
        payload = payloads.get(question_id) or {}
        return {
            "question_id": question_id,
            "verdict": verdict,
            "correct_letter": ref.correct_letter,
            "answer_markdown": payload.get("explanation") or "",
            "explanation": payload.get("explanation") or "",
            "assisted": bool(item.get("assisted")),
            "override": item.get("override"),
        }
    return None