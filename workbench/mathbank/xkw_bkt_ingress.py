"""Isolated XKW ingress; NOT connected to the game or an HTTP endpoint.

TODO real adapters must read unforgeable evidence from authoritative server DB
rows (including an epoch stamped when the run was created), authorize the
student UUID against the real students row (never infer from numeric ID/name),
verify source session ownership, and call these functions in the *same* BEGIN IMMEDIATE transaction
as publication/answer persistence. Never construct evidence from request JSON.
A new-epoch package must freeze epoch, student, run, assignment and question
label at package publication/run start, before any question is shown. Where a
presentation instance appears later it must be bound to that already-frozen,
authorized version, never re-read mutable questions to promote an old package.
The future adapter must prove run creation and package/version binding from
server rows; if it cannot, it must not call this prototype. This schema alone
does not persist those proofs or prove package content matches today's question.
The API cannot prove caller trust or distinguish DEFERRED from IMMEDIATE via
sqlite3; it verifies a real transaction and FK enforcement, but the caller must
own the write lock and commit/rollback. No legacy game tables are written here.
`game` means native daily, `fixed_dungeon` native fixed dungeon; no K12 labels.
A future fixed-game adapter must normalize server-validated genuine answer
branches (possibly weapon_switch) to student_answer; never trust client action,
and exclude reported_question, timeout and system answers.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from contextlib import contextmanager

from mathbank.xkw_bkt_policy import Epoch, FrozenQuestion, Response, evaluate_response
from mathbank.xkw_bkt_store import RecordResult, record_response, rebuild_mastery
from mathbank.xkw_schema import require_sqlite_transaction
from mathbank.xkw_student_identity import canonical_uuid


@dataclass(frozen=True)
class RunQuestionEvidence:
    """Trusted run and published assignment facts, not a request DTO."""
    epoch_id: str  # stamped at run creation, never backfilled for old runs
    source: str  # game (daily) or fixed_dungeon
    mode: str  # daily or fixed_dungeon; no derived/practice modes
    run_id: str
    run_started_at_ms: int
    assignment_id: str
    student_uuid: str
    question_instance_id: str
    question_id: int
    catalog_revision: str
    label_policy: str
    label_revision: str  # already frozen by the new package publisher


@dataclass(frozen=True)
class ServerAnswerEvidence:
    """Trusted persisted answer row facts; response_id is the source row ID."""
    run_question: RunQuestionEvidence
    response_id: str
    answered_at_ms: int
    phase: str
    correct: bool
    action: str
    timed_out: bool
    system_answered: bool
    reported: bool
    label_revision: str  # version frozen into authoritative assignment
    point_id: str


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def _check(connection, e):
    if not isinstance(connection, sqlite3.Connection):
        raise TypeError('sqlite3.Connection required')
    require_sqlite_transaction(connection)
    if not isinstance(e, RunQuestionEvidence):
        raise ValueError('trusted run evidence required')
    if any(not _text(v) for v in (e.epoch_id, e.run_id, e.assignment_id, e.student_uuid,
                                    e.question_instance_id, e.catalog_revision, e.label_policy, e.label_revision)):
        raise ValueError('missing run identity')
    if (e.source, e.mode) not in {('game', 'daily'), ('fixed_dungeon', 'fixed_dungeon')}:
        raise ValueError('unsupported source or mode')
    if type(e.question_id) is not int or e.question_id <= 0 or type(e.run_started_at_ms) is not int:
        raise ValueError('invalid run facts')
    row = connection.execute(
        'SELECT status,starts_at_ms,catalog_revision,label_revision,model_version,projection_version '
        'FROM xkw_bkt_epochs WHERE epoch_id=?', (e.epoch_id,)).fetchone()
    # Sealed old packages can still start or finish after a later epoch becomes
    # active.  Drafts and unbound legacy runs remain ineligible; a trusted live
    # handler must prove the source run, not merely present a historical seal.
    if row is None or row[0] not in ('active', 'archived'):
        raise ValueError('active or archived sealed epoch required')
    if e.run_started_at_ms < row[1]:
        raise ValueError('old run cannot join epoch')
    if (e.catalog_revision, e.label_policy) != (row[2], row[3]):
        raise ValueError('epoch catalog or label policy mismatch')
    catalog = connection.execute('SELECT status FROM xkw_catalog_revisions WHERE revision=?', (row[2],)).fetchone()
    if catalog is None or catalog[0] != 'published':
        raise ValueError('published catalog required')
    bound = connection.execute(
        'SELECT epoch_id,student_uuid,assignment_id,started_at_ms FROM xkw_run_bindings WHERE source_kind=? AND run_id=?',
        (e.source, e.run_id),
    ).fetchone()
    if bound is None or tuple(bound) != (e.epoch_id, e.student_uuid, e.assignment_id, e.run_started_at_ms):
        raise ValueError('missing or mismatched new-epoch run binding')
    return Epoch(e.epoch_id, row[1], row[4]), row[5]


class _DuplicateQuestion(Exception):
    """Roll back unneeded provenance for a later same-question attempt."""


@contextmanager
def _atomic(connection):
    # Unique names permit safe nesting; rollback removes label/provenance on any
    # exception, while preserving unrelated work in the caller's transaction.
    import uuid
    name = 'xkw_ingress_' + uuid.uuid4().hex
    connection.execute('SAVEPOINT ' + name)
    try:
        yield
    except _DuplicateQuestion:
        connection.execute('ROLLBACK TO ' + name)
        connection.execute('RELEASE ' + name)
    except BaseException:
        connection.execute('ROLLBACK TO ' + name)
        connection.execute('RELEASE ' + name)
        raise
    else:
        connection.execute('RELEASE ' + name)


def freeze_run_question(connection: sqlite3.Connection, evidence: RunQuestionEvidence, *, created_at: str) -> FrozenQuestion:
    """Freeze a trusted published run member; caller owns the outer transaction."""
    evidence = replace(evidence, student_uuid=canonical_uuid(evidence.student_uuid))
    _check(connection, evidence)
    if not _text(created_at):
        raise ValueError('created_at required')
    with _atomic(connection):
        label = connection.execute(
            'SELECT label_policy,catalog_revision,question_id,node_id FROM xkw_question_label_revisions WHERE label_revision=?',
            (evidence.label_revision,),
        ).fetchone()
        if label is None or tuple(label[:3]) != (evidence.label_policy, evidence.catalog_revision, evidence.question_id):
            raise ValueError('published package label revision is missing or mismatched')
        f = FrozenQuestion(evidence.epoch_id, evidence.assignment_id, evidence.question_id,
                           label[3], evidence.label_revision, evidence.student_uuid,
                           evidence.question_instance_id)
        row = (f.epoch_id, evidence.source, evidence.run_id, f.question_instance_id,
               f.assignment_id, f.student_uuid, f.question_id, f.point_id, f.label_revision)
        existing = connection.execute(
            'SELECT epoch_id,source_kind,run_id,question_instance_id,assignment_id,student_uuid,question_id,node_id,label_revision '
            'FROM xkw_run_question_snapshots WHERE source_kind=? AND run_id=? AND question_instance_id=?',
            (evidence.source, evidence.run_id, evidence.question_instance_id)).fetchone()
        if existing is not None:
            if tuple(existing) != row:
                raise ValueError('conflicting run question snapshot')
        else:
            connection.execute('INSERT INTO xkw_run_question_snapshots VALUES (?,?,?,?,?,?,?,?,?)', row)
        return f


def record_server_response(connection: sqlite3.Connection, evidence: ServerAnswerEvidence):
    """Record trusted answer evidence atomically; this is not a source adapter.

    Caller must verify the real server-owned attempt and origin in the same
    business transaction. ``duplicate_question_in_run`` is an expected no-op
    for a later answer, not a game failure; ineligible/forged source evidence
    must never be silently promoted into a BKT event. A newly inserted event
    and its replayed mastery share one savepoint; an exact retry is a no-op and
    does not repair an independently corrupted or missing projection.
    """
    if not isinstance(evidence, ServerAnswerEvidence):
        raise ValueError('trusted answer evidence required')
    e = replace(evidence.run_question, student_uuid=canonical_uuid(evidence.run_question.student_uuid))
    epoch, projection = _check(connection, e)
    if (not _text(evidence.response_id) or not _text(evidence.point_id) or not _text(evidence.label_revision)
            or evidence.label_revision != e.label_revision
            or type(evidence.answered_at_ms) is not int or evidence.answered_at_ms < e.run_started_at_ms):
        raise ValueError('invalid answer identity or time')
    f = FrozenQuestion(e.epoch_id, e.assignment_id, e.question_id, evidence.point_id,
                       evidence.label_revision, e.student_uuid, e.question_instance_id)
    r = Response(e.source, e.run_id, evidence.response_id, e.student_uuid, e.question_id,
                 evidence.answered_at_ms, evidence.phase, evidence.correct, evidence.action,
                 evidence.timed_out, evidence.system_answered, evidence.reported, e.question_instance_id)
    decision = evaluate_response(epoch, f, r)
    if not decision.eligible:
        raise ValueError('ineligible response: ' + decision.reason)
    wanted = (e.epoch_id, e.source, e.run_id, e.question_instance_id, e.assignment_id,
              e.student_uuid, e.question_id, evidence.point_id, evidence.label_revision)
    snapshot = connection.execute(
        'SELECT epoch_id,source_kind,run_id,question_instance_id,assignment_id,student_uuid,question_id,node_id,label_revision '
        'FROM xkw_run_question_snapshots WHERE source_kind=? AND run_id=? AND question_instance_id=?',
        (e.source, e.run_id, e.question_instance_id)).fetchone()
    if snapshot is None or tuple(snapshot) != wanted:
        raise ValueError('missing or mismatched frozen snapshot')
    provenance = (e.epoch_id, e.source, e.run_id, evidence.response_id, e.question_instance_id,
                  e.student_uuid, e.question_id, evidence.answered_at_ms, evidence.phase, int(evidence.correct),
                  evidence.action, 0, 0, 0)
    with _atomic(connection):
        old = connection.execute(
            'SELECT epoch_id,source_kind,run_id,response_id,question_instance_id,student_uuid,question_id,answered_at_ms,phase,correct,action,timed_out,system_answered,reported '
            'FROM xkw_response_provenance WHERE source_kind=? AND run_id=? AND response_id=?',
            (e.source, e.run_id, evidence.response_id)).fetchone()
        if old is not None:
            if tuple(old) != provenance:
                raise ValueError('conflicting response provenance')
            event = connection.execute(
                'SELECT 1 FROM xkw_bkt_events WHERE epoch_id=? AND projection_version=? '
                'AND source_kind=? AND run_id=? AND response_id=?',
                (e.epoch_id, projection, e.source, e.run_id, evidence.response_id)).fetchone()
            if event is None:
                raise ValueError('orphan provenance cannot be promoted')
        else:
            connection.execute('INSERT INTO xkw_response_provenance VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)', provenance)
        result = record_response(connection, epoch, f, r, projection_version=projection)
        if result.reason == 'duplicate_question_in_run':
            raise _DuplicateQuestion()
        if not result.accepted:
            raise ValueError('response rejected: ' + result.reason)
        if result.inserted:
            # Replay in event order: a late-arriving observation must not be
            # applied after newer answers. The same savepoint rolls back event,
            # provenance and projection together on any replay failure.
            rebuild_mastery(connection, epoch, e.student_uuid, evidence.point_id)
        return result
    return RecordResult(False, False, 'duplicate_question_in_run')
