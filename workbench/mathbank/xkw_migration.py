"""Transactional schema-v62 -> v63 step; not registered for production yet.

The migration coordinator must verify and retain a pre-migration online SQLite
backup and invoke this function inside its own BEGIN IMMEDIATE transaction.
The caller commits or rolls back; this module never creates a backup or commits.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json

from mathbank.xkw_schema import install_schema, require_sqlite_transaction

FROM_VERSION = 62
TO_VERSION = 63


def _known_legacy_sessions(connection, violations):
    """Recognize only historical deleted-student session FKs, never repair them."""
    execute = getattr(connection, 'exec_driver_sql', None) or connection.execute
    foreign_keys = execute('PRAGMA foreign_key_list(game_sessions)').fetchall()
    student_fk = {row[0] for row in foreign_keys if row[2] == 'students' and row[3] == 'student_id' and row[4] == 'id'}
    result = []
    for table, row_id, parent, fk_id in violations:
        if table != 'game_sessions' or parent != 'students' or fk_id not in student_fk or type(row_id) is not int:
            raise RuntimeError('existing foreign key violations prevent XKW migration')
        row = execute('SELECT student_id,student_uuid_snapshot FROM game_sessions WHERE id=?', (row_id,)).fetchone()
        if (row is None or type(row[0]) is not int or row[0] <= 0 or row[1] != f'legacy-session-{row_id}'
                or execute('SELECT 1 FROM students WHERE id=?', (row[0],)).fetchone() is not None):
            raise RuntimeError('existing foreign key violations prevent XKW migration')
        result.append((row_id, row[0], row[1]))
    return result


def _legacy_exception_digest(connection):
    execute = getattr(connection, 'exec_driver_sql', None) or connection.execute
    rows = [tuple(row) for row in execute(
        'SELECT session_id,student_id,legacy_uuid,source_version,recorded_at '
        'FROM xkw_legacy_session_fk_exceptions ORDER BY session_id'
    ).fetchall()]
    raw = json.dumps(rows, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return len(rows), hashlib.sha256(raw).hexdigest()


def seal_legacy_fk_exceptions(connection) -> None:
    """Seal exactly the historical exceptions recorded by the migration."""
    require_sqlite_transaction(connection)
    execute = getattr(connection, 'exec_driver_sql', None) or connection.execute
    count, digest = _legacy_exception_digest(connection)
    execute('INSERT INTO xkw_legacy_fk_seal VALUES (1,?,?)', (count, digest))


def validate_xkw_foreign_keys(connection) -> int:
    """Reject new FK violations, preserving only recorded legacy session orphans.

    A resolved historical exception remains as immutable audit. This validator
    does not modify either the historical session or its missing student.
    """
    execute = getattr(connection, 'exec_driver_sql', None) or connection.execute
    seal = execute('SELECT exception_count,records_sha256 FROM xkw_legacy_fk_seal WHERE singleton=1').fetchone()
    if seal is None or tuple(seal) != _legacy_exception_digest(connection):
        raise RuntimeError('legacy foreign key exception seal is missing or invalid')
    violations = [tuple(row) for row in execute('PRAGMA foreign_key_check').fetchall()]
    if not violations:
        return 0
    records = _known_legacy_sessions(connection, violations)
    for session_id, student_id, legacy_uuid in records:
        row = execute('SELECT student_id,legacy_uuid FROM xkw_legacy_session_fk_exceptions WHERE session_id=?',
                      (session_id,)).fetchone()
        if row is None or tuple(row) != (student_id, legacy_uuid):
            raise RuntimeError('unrecorded foreign key violations prevent XKW startup')
    return len(records)


def upgrade_v62(connection, *, legacy_source_version: int | None = None) -> dict[str, int]:
    """Add empty XKW schema and set user_version last; no production activation."""
    require_sqlite_transaction(connection)
    execute = getattr(connection, "exec_driver_sql", None) or connection.execute
    if int(execute("PRAGMA user_version").fetchone()[0]) != FROM_VERSION:
        raise ValueError("XKW migration requires schema v62")
    if int(execute("PRAGMA foreign_keys").fetchone()[0]) != 1:
        raise RuntimeError("foreign_keys must be enabled")
    existing = [tuple(row) for row in execute("PRAGMA foreign_key_check").fetchall()]
    if existing and (type(legacy_source_version) is not int or not 0 <= legacy_source_version <= 60):
        raise RuntimeError("existing foreign key violations prevent XKW migration")
    legacy = _known_legacy_sessions(connection, existing) if existing else []
    install_schema(connection)
    recorded_at = datetime.now(timezone.utc).isoformat()
    for session_id, student_id, legacy_uuid in legacy:
        execute('INSERT INTO xkw_legacy_session_fk_exceptions VALUES (?,?,?,?,?)',
                (session_id, student_id, legacy_uuid, legacy_source_version, recorded_at))
    seal_legacy_fk_exceptions(connection)
    invalid = [tuple(row) for row in execute("PRAGMA foreign_key_check").fetchall()]
    if sorted(invalid) != sorted(existing) or validate_xkw_foreign_keys(connection) != len(legacy):
        raise RuntimeError("foreign key violations changed during XKW migration")
    execute(f"PRAGMA user_version={TO_VERSION}")
    return {"from_version": FROM_VERSION, "to_version": TO_VERSION, "preserved_legacy_orphans": len(legacy)}
