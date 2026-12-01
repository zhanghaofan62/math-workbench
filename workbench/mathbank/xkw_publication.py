"""Isolated publication and assignment seals; NOT a production adapter.

Only trusted server-side code may call these helpers. The caller MUST hold a
real BEGIN IMMEDIATE, with foreign_keys=ON, and own commit/rollback. Publication
must occur in the same transaction as creation of a genuinely NEW source package;
run sealing must occur in the same transaction as creation of its server run and
actual student-assigned list. Read those facts and times from authoritative server
rows, never client JSON. The adapter must validate the real students row and
its session/run ownership in the same transaction; numeric IDs or names alone
are not identity proof. These helpers cannot prove that provenance, that the
provided digest hashes the actual source payload, or that a timestamp wasn't
backdated. Old packages and runs must never be backfilled, even if they happen to
have matching contents. Publication IDs and source/package keys identify immutable
source publications, not reusable mutable package names.

Children are inserted first with deferred foreign keys, followed by an immutable
parent seal whose trigger validates count and versions. No child can be added
once sealed; incomplete children cannot commit. An internal savepoint rolls back
all helper writes on any exception, even if the caller catches it and commits.
SQLite serializes concurrent writers; identical retries return False, conflicts
raise. This protocol does not freeze question rendering content: the source
package must independently retain its exact immutable payload matching the digest.
"""
from __future__ import annotations

import re
import sqlite3
import uuid
from contextlib import contextmanager

from mathbank.xkw_schema import require_sqlite_transaction
from mathbank.xkw_student_identity import canonical_uuid


def _text(value):
    return isinstance(value, str) and bool(value) and value == value.strip()


def _identity(*values):
    if not all(_text(v) for v in values):
        raise ValueError('nonempty canonical identities required')


def _time(value):
    if type(value) is not int or value <= 0:
        raise ValueError('positive integer server timestamp required')


def _members(members):
    # Materialize before writing so iteration failures cannot leave partial data.
    rows = list(members)
    if not rows:
        raise ValueError('empty question set')
    result = []
    for row in rows:
        if len(row) != 3:
            raise ValueError('expected (question_id,label_revision,node_id)')
        q, label, node = row
        if type(q) is not int or q <= 0:
            raise ValueError('invalid question id')
        _identity(label, node)
        result.append((q, label, node))
    if len({r[0] for r in result}) != len(result):
        raise ValueError('duplicate question id')
    return sorted(result)


@contextmanager
def _atomic(db):
    name = 'xkw_publication_' + uuid.uuid4().hex
    db.execute('SAVEPOINT ' + name)
    try:
        yield
    except BaseException:
        db.execute('ROLLBACK TO ' + name)
        db.execute('RELEASE ' + name)
        raise
    else:
        db.execute('RELEASE ' + name)


def publish_package(db: sqlite3.Connection, *, publication_id: str, epoch_id: str,
                    source_kind: str, package_key: str, package_content_sha256: str,
                    published_at_ms: int, questions) -> bool:
    """Seal all (qid, label revision, node) for a newly created source package."""
    require_sqlite_transaction(db)
    _identity(publication_id, epoch_id, source_kind, package_key)
    if source_kind not in ('game', 'fixed_dungeon') or not isinstance(package_content_sha256, str) or not re.fullmatch('[0-9a-f]{64}', package_content_sha256):
        raise ValueError('invalid source or package digest')
    _time(published_at_ms)
    members = _members(questions)
    wanted = (publication_id, epoch_id, source_kind, package_key, package_content_sha256, published_at_ms, len(members))
    with _atomic(db):
        old = db.execute('SELECT publication_id,epoch_id,source_kind,package_key,package_content_sha256,published_at_ms,question_count FROM xkw_package_publications WHERE publication_id=? OR (source_kind=? AND package_key=?)', (publication_id, source_kind, package_key)).fetchone()
        if old is not None:
            existing = db.execute('SELECT question_id,label_revision,node_id FROM xkw_package_question_snapshots WHERE publication_id=? ORDER BY question_id', (publication_id,)).fetchall()
            if tuple(old) != wanted or [tuple(r) for r in existing] != members:
                raise ValueError('conflicting publication')
            return False
        for q, label, node in members:
            db.execute('INSERT INTO xkw_package_question_snapshots VALUES (?,?,?,?)', (publication_id, q, label, node))
        db.execute('INSERT INTO xkw_package_publications VALUES (?,?,?,?,?,?,?)', wanted)
    return True


def bind_run(db: sqlite3.Connection, *, epoch_id: str, source_kind: str, run_id: str,
             student_uuid: str, assignment_id: str, publication_id: str,
             started_at_ms: int, questions) -> bool:
    """Seal the actual legally selectable pool, already in the publication.

    For fixed dungeons this must include both initially assigned and unused
    backup questions. This helper cannot itself prove pool completeness; the
    future server transaction owns that verification. Historical packages must
    never be backfilled.
    """
    require_sqlite_transaction(db)
    student_uuid = canonical_uuid(student_uuid)
    _identity(epoch_id, source_kind, run_id, student_uuid, assignment_id, publication_id)
    if source_kind not in ('game', 'fixed_dungeon'):
        raise ValueError('invalid source')
    _time(started_at_ms)
    members = _members(questions)
    wanted = (epoch_id, source_kind, run_id, student_uuid, assignment_id, publication_id, started_at_ms, len(members))
    with _atomic(db):
        old = db.execute('SELECT epoch_id,source_kind,run_id,student_uuid,assignment_id,publication_id,started_at_ms,question_count FROM xkw_run_bindings WHERE source_kind=? AND run_id=?', (source_kind, run_id)).fetchone()
        if old is not None:
            existing = db.execute('SELECT question_id,label_revision,node_id FROM xkw_run_question_assignments WHERE source_kind=? AND run_id=? ORDER BY question_id', (source_kind, run_id)).fetchall()
            if tuple(old) != wanted or [tuple(r) for r in existing] != members:
                raise ValueError('conflicting run assignment')
            return False
        for q, label, node in members:
            db.execute('INSERT INTO xkw_run_question_assignments VALUES (?,?,?,?,?,?,?,?,?)', (epoch_id, source_kind, run_id, student_uuid, assignment_id, publication_id, q, label, node))
        db.execute('INSERT INTO xkw_run_bindings VALUES (?,?,?,?,?,?,?,?)', wanted)
    return True
