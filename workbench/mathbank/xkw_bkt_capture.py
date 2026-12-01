"""Controlled BKT capture: publish a run, bind it, and record first answers.

This is the *only* intended bridge between the real answer path and BKT events.
It does not authenticate callers, prove origins, or open capture gates: the
caller must own the business transaction, pass server-observed facts it actually
verified, and the deployment must still enable capture deliberately.

Typical use inside one caller-owned transaction:

    ensure_run_bound(...)          # when the run is created / its pool is fixed
    ...
    capture_first_answer(...)      # when the server persists an answer row

Both helpers are idempotent for identical retries and fail closed on conflict.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3

from mathbank.xkw_bkt_ingress import (
    RunQuestionEvidence, ServerAnswerEvidence, freeze_run_question, record_server_response,
)
from mathbank.xkw_publication import bind_run, publish_package
from mathbank.xkw_schema import require_sqlite_transaction
from mathbank.xkw_student_identity import canonical_uuid

SOURCE_KINDS = ("game", "fixed_dungeon")
MODES = {"game": "daily", "fixed_dungeon": "fixed_dungeon"}


def _canonical(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _digest(value) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def _check_common(connection, epoch_id, source_kind, run_id):
    if not isinstance(connection, sqlite3.Connection):
        raise TypeError("sqlite3 connection required")
    require_sqlite_transaction(connection)
    if source_kind not in SOURCE_KINDS:
        raise ValueError("unsupported source kind")
    if not _text(epoch_id) or not _text(run_id):
        raise ValueError("epoch and run identity required")
    row = connection.execute(
        "SELECT status,catalog_revision,label_revision FROM xkw_bkt_epochs WHERE epoch_id=?", (epoch_id,)
    ).fetchone()
    if row is None or row[0] != "active":
        raise ValueError("active epoch required")
    catalog = connection.execute("SELECT status FROM xkw_catalog_revisions WHERE revision=?", (row[1],)).fetchone()
    if catalog is None or catalog[0] != "published":
        raise ValueError("published catalog required")
    return row[1], row[2]


def _members(connection, question_ids, catalog_revision, label_policy):
    """Resolve each question's frozen label revision inside this catalog."""
    if not isinstance(question_ids, (list, tuple)) or not question_ids:
        raise ValueError("non-empty question pool required")
    if len(set(question_ids)) != len(question_ids):
        raise ValueError("duplicate question in pool")
    members = []
    for qid in question_ids:
        if type(qid) is not int or qid <= 0:
            raise ValueError("invalid question id")
        row = connection.execute(
            "SELECT label_revision,node_id FROM xkw_question_label_revisions "
            "WHERE catalog_revision=? AND label_policy=? AND question_id=?",
            (catalog_revision, label_policy, qid)).fetchone()
        if row is None:
            raise ValueError("question has no frozen label revision in this catalog")
        members.append((qid, row[0], row[1]))
    members.sort(key=lambda m: m[0])
    return members


def ensure_run_bound(connection: sqlite3.Connection, *, epoch_id: str, source_kind: str,
                     run_id: str, student_uuid: str, assignment_id: str,
                     question_ids, package_key: str, published_at_ms: int,
                     started_at_ms: int) -> dict:
    """Publish the run's pool and bind the run; idempotent for identical retries."""
    catalog_revision, label_policy = _check_common(connection, epoch_id, source_kind, run_id)
    for name, value in (("student_uuid", student_uuid), ("assignment_id", assignment_id),
                        ("package_key", package_key)):
        if not _text(value):
            raise ValueError(f"{name} required")
    for name, value in (("published_at_ms", published_at_ms), ("started_at_ms", started_at_ms)):
        if type(value) is not int or value <= 0:
            raise ValueError(f"{name} required")
    student = canonical_uuid(student_uuid)
    members = _members(connection, question_ids, catalog_revision, label_policy)
    content = _digest([[q, l, n] for q, l, n in members])
    publication_id = "pub-" + content[:32]
    created = publish_package(connection, publication_id=publication_id, epoch_id=epoch_id,
                              source_kind=source_kind, package_key=package_key,
                              package_content_sha256=content, published_at_ms=published_at_ms,
                              questions=members)
    bound = bind_run(connection, epoch_id=epoch_id, source_kind=source_kind, run_id=run_id,
                     student_uuid=student, assignment_id=assignment_id,
                     publication_id=publication_id, started_at_ms=started_at_ms, questions=members)
    return {"publication_id": publication_id, "question_count": len(members),
            "package_created": created, "run_bound": bound, "student_uuid": student}


def capture_first_answer(connection: sqlite3.Connection, *, epoch_id: str, source_kind: str,
                         run_id: str, student_uuid: str, assignment_id: str,
                         question_instance_id: str, question_id: int, response_id: str,
                         answered_at_ms: int, correct: bool, phase: str = "initial",
                         action: str = "answer", timed_out: bool = False,
                         system_answered: bool = False, reported: bool = False):
    """Freeze then record one server-observed first answer; never invents facts."""
    catalog_revision, label_policy = _check_common(connection, epoch_id, source_kind, run_id)
    for name, value in (("student_uuid", student_uuid), ("assignment_id", assignment_id),
                        ("question_instance_id", question_instance_id), ("response_id", response_id)):
        if not _text(value):
            raise ValueError(f"{name} required")
    if type(question_id) is not int or question_id <= 0 or type(answered_at_ms) is not int or answered_at_ms <= 0:
        raise ValueError("invalid question id or answer time")
    if type(correct) is not bool or type(timed_out) is not bool or type(system_answered) is not bool or type(reported) is not bool:
        raise ValueError("answer facts must be explicit booleans")
    if not _text(phase) or not _text(action):
        raise ValueError("phase and action required")
    student = canonical_uuid(student_uuid)
    assignment = connection.execute(
        "SELECT label_revision,node_id FROM xkw_run_question_assignments "
        "WHERE source_kind=? AND run_id=? AND question_id=?", (source_kind, run_id, question_id)).fetchone()
    if assignment is None:
        raise ValueError("question is not assigned to this run")
    label_revision, node_id = assignment
    binding = connection.execute(
        "SELECT epoch_id,student_uuid,assignment_id,started_at_ms FROM xkw_run_bindings "
        "WHERE source_kind=? AND run_id=?", (source_kind, run_id)).fetchone()
    if binding is None or tuple(binding) != (epoch_id, student, assignment_id, binding[3]):
        raise ValueError("missing or mismatched run binding")
    run_evidence = RunQuestionEvidence(
        epoch_id=epoch_id, source=source_kind, mode=MODES[source_kind], run_id=run_id,
        run_started_at_ms=binding[3], assignment_id=assignment_id, student_uuid=student,
        question_instance_id=question_instance_id, question_id=question_id,
        catalog_revision=catalog_revision, label_policy=label_policy, label_revision=label_revision)
    freeze_run_question(connection, run_evidence, created_at=str(answered_at_ms))
    result = record_server_response(connection, ServerAnswerEvidence(
        run_question=run_evidence, response_id=response_id, answered_at_ms=answered_at_ms,
        phase=phase, correct=correct, action=action, timed_out=timed_out,
        system_answered=system_answered, reported=reported,
        label_revision=label_revision, point_id=node_id))
    return {"accepted": result.accepted, "inserted": result.inserted, "reason": result.reason,
            "node_id": node_id, "label_revision": label_revision}