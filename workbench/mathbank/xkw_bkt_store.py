"""Transaction-owned storage helpers for the new XKW BKT projection.

Not connected to production. A trusted server-side adapter must create the
immutable snapshot and provenance within its authoritative answer transaction;
client-supplied flags must never be trusted. The caller owns BEGIN IMMEDIATE
and COMMIT/ROLLBACK.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from itertools import chain

from mathbank.xkw_bkt_policy import Epoch, FrozenQuestion, Parameters, Response, evaluate_response, update_probability
from mathbank.xkw_schema import require_sqlite_transaction
from mathbank.xkw_student_identity import canonical_uuid


@dataclass(frozen=True)
class RecordResult:
    accepted: bool
    inserted: bool
    reason: str


def record_response(connection: sqlite3.Connection, epoch: Epoch, frozen: FrozenQuestion,
                    response: Response, *, projection_version: str) -> RecordResult:
    """Record exactly once. Conflicting reuse of an identity fails closed."""
    require_sqlite_transaction(connection)
    frozen = replace(frozen, student_uuid=canonical_uuid(frozen.student_uuid))
    response = replace(response, student_uuid=canonical_uuid(response.student_uuid))
    persisted = connection.execute(
        "SELECT status,starts_at_ms,model_version,projection_version,label_revision,catalog_revision "
        "FROM xkw_bkt_epochs WHERE epoch_id=?",
        (epoch.epoch_id,),
    ).fetchone()
    if persisted is None or persisted[0] not in ("active", "archived"):
        raise ValueError("unknown or unactivated epoch")
    if tuple(persisted[1:4]) != (epoch.starts_at_ms, epoch.model_version, projection_version):
        raise ValueError("epoch version mismatch")
    decision = evaluate_response(epoch, frozen, response)
    if not decision.eligible:
        return RecordResult(False, False, decision.reason)
    # epoch.label_revision is the label *policy*, not a single question's
    # content revision. New reviewed questions may join without resetting epoch.
    label = connection.execute(
        "SELECT label_policy,catalog_revision,question_id,node_id FROM xkw_question_label_revisions WHERE label_revision=?",
        (frozen.label_revision,),
    ).fetchone()
    if label is None or tuple(label) != (persisted[4], persisted[5], frozen.question_id, frozen.point_id):
        return RecordResult(False, False, "label_revision_mismatch")
    current_leaf = connection.execute(
        "SELECT is_leaf FROM xkw_node_revisions WHERE revision=? AND node_id=?", (persisted[5], frozen.point_id)
    ).fetchone()
    if current_leaf is None or current_leaf[0] != 1:
        return RecordResult(False, False, "node_not_epoch_leaf")
    snapshot = connection.execute(
        "SELECT assignment_id,student_uuid,question_id,node_id,label_revision FROM xkw_run_question_snapshots "
        "WHERE epoch_id=? AND source_kind=? AND run_id=? AND question_instance_id=?",
        (epoch.epoch_id, response.source, response.run_id, response.question_instance_id),
    ).fetchone()
    wanted_snapshot = (frozen.assignment_id, frozen.student_uuid, frozen.question_id, frozen.point_id, frozen.label_revision)
    if snapshot is None or tuple(snapshot) != wanted_snapshot:
        return RecordResult(False, False, "missing_or_mismatched_snapshot")
    provenance = connection.execute(
        "SELECT epoch_id,question_instance_id,student_uuid,question_id,answered_at_ms,phase,correct,action,"
        "timed_out,system_answered,reported FROM xkw_response_provenance "
        "WHERE source_kind=? AND run_id=? AND response_id=?",
        (response.source, response.run_id, response.response_id),
    ).fetchone()
    wanted_provenance = (epoch.epoch_id, response.question_instance_id, response.student_uuid,
                         response.question_id, response.answered_at_ms, response.phase, int(response.correct),
                         response.action, 0, 0, 0)
    if provenance is None or tuple(provenance) != wanted_provenance:
        return RecordResult(False, False, "missing_or_mismatched_provenance")
    row = (epoch.epoch_id, projection_version, response.source, response.run_id, response.response_id,
           response.student_uuid, frozen.assignment_id, response.question_instance_id, response.question_id,
           frozen.point_id, frozen.label_revision, response.answered_at_ms, int(response.correct), "student_answer")
    existing = connection.execute(
        "SELECT epoch_id,projection_version,source_kind,run_id,response_id,student_uuid,assignment_id,"
        "question_instance_id,question_id,node_id,label_revision,answered_at_ms,correct,evidence_kind "
        "FROM xkw_bkt_events WHERE epoch_id=? AND projection_version=? AND source_kind=? AND run_id=? AND response_id=?",
        row[:5],
    ).fetchone()
    if existing is not None:
        if tuple(existing) != row:
            raise ValueError("response identity reused with different immutable evidence")
        return RecordResult(True, False, "duplicate")
    # Only an eligible, snapshot-bound answer with matching provenance reaches
    # this point. A later legitimate attempt at the same run question is not a
    # second BKT observation; preserve the first without failing the source flow.
    prior = connection.execute(
        "SELECT response_id FROM xkw_bkt_events WHERE epoch_id=? AND projection_version=? "
        "AND source_kind=? AND run_id=? AND (question_instance_id=? OR question_id=?)",
        (epoch.epoch_id, projection_version, response.source, response.run_id,
         response.question_instance_id, response.question_id),
    ).fetchone()
    if prior is not None:
        return RecordResult(False, False, "duplicate_question_in_run")
    connection.execute(
        "INSERT INTO xkw_bkt_events(epoch_id,projection_version,source_kind,run_id,response_id,student_uuid,"
        "assignment_id,question_instance_id,question_id,node_id,label_revision,answered_at_ms,correct,evidence_kind) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", row,
    )
    return RecordResult(True, True, "inserted")


def replay_mastery(connection: sqlite3.Connection, epoch: Epoch, student_uuid: str, node_id: str) -> dict | None:
    """Compute a local projection without writing, authenticating or publishing.

    No state is manufactured for an unobserved point. Parameters are loaded
    from the model pinned by the epoch. Rows are streamed in deterministic event
    order; ties are not proof of actual chronology. This calculation alone does
    not authenticate source rows, establish remote coverage, or approve use.
    """
    require_sqlite_transaction(connection)
    student_uuid = canonical_uuid(student_uuid)
    if not isinstance(node_id, str) or not node_id.startswith("kp-"):
        raise ValueError("missing identity")
    persisted = connection.execute(
        "SELECT starts_at_ms,model_version,projection_version FROM xkw_bkt_epochs WHERE epoch_id=?",
        (epoch.epoch_id,),
    ).fetchone()
    if persisted is None or tuple(persisted[:2]) != (epoch.starts_at_ms, epoch.model_version):
        raise ValueError("epoch version mismatch")
    events = connection.execute(
        "SELECT answered_at_ms,correct FROM xkw_bkt_events "
        "WHERE epoch_id=? AND projection_version=? AND student_uuid=? AND node_id=? "
        "ORDER BY answered_at_ms,source_kind,run_id,response_id",
        (epoch.epoch_id, persisted[2], student_uuid, node_id),
    )
    first = events.fetchone()
    if first is None:
        return None
    model = connection.execute(
        "SELECT prior,learns,guesses,slips,forgets FROM xkw_bkt_models WHERE model_version=?",
        (epoch.model_version,),
    ).fetchone()
    if model is None:
        raise ValueError("missing immutable model parameters")
    params = Parameters(*model)
    mastery = params.prior
    successes = attempts = 0
    last_answered_at_ms = 0
    for answered_at_ms, correct in chain((first,), events):
        mastery = update_probability(mastery, bool(correct), params)
        successes += int(correct)
        attempts += 1
        last_answered_at_ms = answered_at_ms
    return {"mastery": mastery, "attempts": attempts, "correct": successes,
            "last_answered_at_ms": last_answered_at_ms}


def rebuild_mastery(connection: sqlite3.Connection, epoch: Epoch, student_uuid: str, node_id: str) -> dict | None:
    """Recompute and persist one local projection in the caller's transaction.

    Replaying all events costs O(n) per insert. Neither replay nor persistence
    proves source authority or chronological order among equal timestamps.
    """
    require_sqlite_transaction(connection)
    student_uuid = canonical_uuid(student_uuid)
    result = replay_mastery(connection, epoch, student_uuid, node_id)
    if result is None:
        return None
    connection.execute(
        "INSERT INTO xkw_bkt_mastery(epoch_id,model_version,student_uuid,node_id,mastery,attempts,correct,last_answered_at_ms) "
        "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(epoch_id,model_version,student_uuid,node_id) DO UPDATE SET "
        "mastery=excluded.mastery,attempts=excluded.attempts,correct=excluded.correct,last_answered_at_ms=excluded.last_answered_at_ms",
        (epoch.epoch_id, epoch.model_version, student_uuid, node_id, result['mastery'], result['attempts'],
         result['correct'], result['last_answered_at_ms']),
    )
    return result
