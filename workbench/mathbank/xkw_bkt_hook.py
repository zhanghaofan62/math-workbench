"""Opt-in hooks that connect the real daily-practice path to BKT capture.

Disabled unless ``XKW_BKT_CAPTURE`` is one of ``1/true/yes``. When enabled:

* a newly created daily run publishes its pool and binds the run;
* every first answer persisted for that run is captured as a BKT event.

Both calls run inside the caller's existing SQLAlchemy transaction on the raw
sqlite3 connection, so the attempt row, the run binding and the event commit or
roll back together. Failures are recorded to a bounded audit file and never
raised into the student's answer path: a capture problem must not break the
game. That also means a silent capture gap is possible, so the audit file must
be watched, and the gates stay closed until real runs show zero failures.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

CAPTURE_FLAG = "XKW_BKT_CAPTURE"
AUDIT_RELATIVE = Path("data_backup") / "xkw_bkt_capture" / "capture-log.jsonl"
MAX_LOG_BYTES = 8 * 1024 * 1024


def enabled() -> bool:
    return os.environ.get(CAPTURE_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


def _audit(payload: dict) -> None:
    try:
        root = Path(__file__).resolve().parent.parent
        path = root / AUDIT_RELATIVE
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file() and path.stat().st_size > MAX_LOG_BYTES:
            return
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _raw(db):
    """Return the live sqlite3 connection, starting a real IMMEDIATE if needed."""
    raw = db.connection().connection.driver_connection
    if not raw.in_transaction:
        raw.execute("BEGIN IMMEDIATE")
    return raw


def _active_epoch(raw):
    row = raw.execute(
        "SELECT epoch_id,starts_at_ms FROM xkw_bkt_epochs WHERE status='active' "
        "ORDER BY starts_at_ms DESC LIMIT 1").fetchone()
    return (row[0], row[1]) if row else (None, None)


def _package_questions(package_json: str, student_id) -> list[int]:
    """Return this student's assigned question pool from a v2 game package."""
    try:
        payload = json.loads(package_json or "{}")
    except (TypeError, ValueError):
        return []
    if not isinstance(payload, dict):
        return []
    out = []
    for item in payload.get("students") or []:
        if not isinstance(item, dict):
            continue
        try:
            if student_id is None or int(item.get("student_id")) != int(student_id):
                continue
        except (TypeError, ValueError):
            continue
        for value in item.get("question_ids") or []:
            try:
                qid = int(value)
            except (TypeError, ValueError):
                continue
            if qid > 0:
                out.append(qid)
        break
    if out:
        return sorted(set(out))
    # Fallback: flat question list (older packages / tests).
    for item in payload.get("questions") or []:
        value = item.get("question_id", item.get("id")) if isinstance(item, dict) else item
        try:
            qid = int(value)
        except (TypeError, ValueError):
            continue
        if qid > 0:
            out.append(qid)
    return sorted(set(out))


def _labelled(*, raw_pool, db) -> list[int]:
    """Keep only questions whose labels are frozen for this catalog (BKT scope)."""
    raw = db.connection().connection.driver_connection
    epoch = raw.execute("SELECT catalog_revision,label_revision FROM xkw_bkt_epochs "
                        "WHERE status='active' ORDER BY starts_at_ms DESC LIMIT 1").fetchone()
    if epoch is None:
        return []
    catalog, policy = epoch[0], epoch[1]
    out = []
    for qid in raw_pool:
        row = raw.execute("SELECT 1 FROM xkw_question_label_revisions WHERE catalog_revision=? "
                          "AND label_policy=? AND question_id=?", (catalog, policy, qid)).fetchone()
        if row is not None:
            out.append(qid)
    return out


def _now_ms() -> int:
    return int(time.time() * 1000)


def bind_daily_run(db, session, game_run) -> bool:
    """Publish and bind one freshly created daily run. Never raises."""
    if not enabled():
        return False
    try:
        from mathbank.database import GamePackage, Student
        from mathbank.xkw_bkt_capture import ensure_run_bound

        package = db.query(GamePackage).filter(GamePackage.id == session.package_id).first()
        if package is None:
            _audit({"hook": "bind", "ok": False, "reason": "package_missing", "run_id": game_run.run_id})
            return False
        question_ids = _package_questions(package.package_json, session.student_id)
        question_ids = _labelled(raw_pool=question_ids, db=db) if question_ids else []
        if not question_ids:
            _audit({"hook": "bind", "ok": False, "reason": "empty_pool", "run_id": game_run.run_id})
            return False
        student = None
        if session.student_id:
            student = db.query(Student).filter(Student.id == session.student_id).first()
        if student is None or not (student.student_uuid or "").strip():
            _audit({"hook": "bind", "ok": False, "reason": "student_identity_missing",
                    "run_id": game_run.run_id})
            return False
        raw = _raw(db)
        epoch_id, epoch_start = _active_epoch(raw)
        if epoch_id is None:
            _audit({"hook": "bind", "ok": False, "reason": "no_active_epoch", "run_id": game_run.run_id})
            return False
        started_ms = _now_ms()
        if started_ms < epoch_start:
            started_ms = epoch_start
        out = ensure_run_bound(
            raw, epoch_id=epoch_id, source_kind="game", run_id=game_run.run_id,
            student_uuid=student.student_uuid, assignment_id=package.assignment_id,
            question_ids=question_ids, package_key=f"daily-{package.id}-{package.package_version}",
            published_at_ms=started_ms, started_at_ms=started_ms)
        _audit({"hook": "bind", "ok": True, "run_id": game_run.run_id,
                "publication_id": out["publication_id"], "questions": out["question_count"]})
        return True
    except Exception as exc:  # never break the game for a capture problem
        _audit({"hook": "bind", "ok": False, "run_id": getattr(game_run, "run_id", ""),
                "error": type(exc).__name__, "detail": str(exc)[:200]})
        return False


def capture_daily_attempt(db, session, attempt) -> bool:
    """Capture one persisted daily first answer as a BKT event. Never raises."""
    if not enabled():
        return False
    try:
        from mathbank.database import GamePackage, Student
        from mathbank.xkw_bkt_capture import capture_first_answer

        run_id = (attempt.run_id or "").strip()
        instance = (attempt.question_instance_id or "").strip()
        if not run_id or not instance or not attempt.question_id:
            return False
        if (attempt.phase or "initial") != "initial":
            return False
        package = db.query(GamePackage).filter(GamePackage.id == attempt.package_id).first()
        if package is None:
            return False
        student = None
        if attempt.student_id:
            student = db.query(Student).filter(Student.id == attempt.student_id).first()
        if student is None or not (student.student_uuid or "").strip():
            return False
        raw = _raw(db)
        epoch_id, _ = _active_epoch(raw)
        if epoch_id is None:
            return False
        if raw.execute("SELECT 1 FROM xkw_run_question_assignments WHERE source_kind='game' "
                       "AND run_id=? AND question_id=?", (run_id, int(attempt.question_id))).fetchone() is None:
            return False  # question not part of the BKT-labelled pool; nothing to capture
        answered_ms = int(attempt.answered_at_ms or 0) or _now_ms()
        out = capture_first_answer(
            raw, epoch_id=epoch_id, source_kind="game", run_id=run_id,
            student_uuid=student.student_uuid, assignment_id=package.assignment_id,
            question_instance_id=instance, question_id=int(attempt.question_id),
            response_id=f"game-attempt-{attempt.id}", answered_at_ms=answered_ms,
            correct=bool(attempt.correct), phase="initial", action="student_answer")
        _audit({"hook": "capture", "ok": bool(out.get("accepted")), "run_id": run_id,
                "attempt_id": attempt.id, "reason": out.get("reason"),
                "inserted": out.get("inserted")})
        return bool(out.get("accepted"))
    except Exception as exc:
        _audit({"hook": "capture", "ok": False, "attempt_id": getattr(attempt, "id", None),
                "error": type(exc).__name__, "detail": str(exc)[:200]})
        return False