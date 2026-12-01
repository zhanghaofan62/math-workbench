"""Explicit, append-only handout links; no database or filesystem is opened here.

Install only through an approved, backed-up schema migration, not at import or
application startup. The caller owns the connection and must supply a trusted
``teacher_bytes`` callback which re-reads the *current* original teacher document
for the requested handout. It must not return cached matching input. The callback
is called inside the SQLite transaction; filesystem mutations are not locked by
SQLite, so callers must also serialize document replacement with this operation
and with reads, or use an immutable content-addressed document snapshot.

Hashes are lowercase SHA-256 of exact bytes. Bank baseline is the SHA-256 of a
canonical JSON array of content, answer and the question type and registered
visual/TikZ fields encoded as UTF-8 (null preserved). Image file bytes are not
read or hashed: in-place changes to an image file cannot be detected here;
callers must ensure image assets are immutable/content-addressed or implement
independent content verification before treating a link as valid.
``get_current`` returns only currently valid rows; history is deliberately not
exposed as current. Source and bank changes invalidate, rather than delete, rows.
A later recorded teacher SHA is also a conservative history fence, not an
   authoritative current-version registry. Reverting to a previously recorded
   teacher SHA is refused; unseen file replacements, stale callbacks, ABA file
   changes and unsynchronized writers cannot be secured by this store alone.
No SQL identifiers or paths are accepted from callers.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Callable, Iterable, Mapping

_HASH = re.compile(r"[0-9a-f]{64}\Z")


class StaleLinkError(ValueError):
    """A supplied baseline no longer describes current data."""


class ManualConfirmationError(ValueError):
    """An automated result attempted to replace a manual decision."""


def sha256_bytes(value: bytes) -> str:
    if not isinstance(value, bytes):
        raise TypeError('document callback must return bytes')
    return hashlib.sha256(value).hexdigest()


def bank_hash(content: str | None, answer: str | None, question_type: str | None,
              image_paths: str | None, tikz_code: str | None,
              content_tikz_assets: str | None, answer_tikz_assets: str | None,
              tikz_reference_image_path: str | None) -> str:
    values = [content, answer, question_type, image_paths, tikz_code,
              content_tikz_assets, answer_tikz_assets, tikz_reference_image_path]
    if any(x is not None and not isinstance(x, str) for x in values):
        raise TypeError('bank fields must be text or NULL')
    return sha256_bytes(json.dumps(values, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))


def _hash(value: object) -> str:
    if not isinstance(value, str) or not _HASH.fullmatch(value):
        raise ValueError('expected lowercase SHA-256')
    return value


def _id(value: object) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError('expected positive integer ID')
    return value


def _text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 10000:
        raise ValueError(f'invalid {name}')
    return value


@contextmanager
def _transaction(conn: sqlite3.Connection, *, write: bool):
    # A nested savepoint cannot ensure a reserved write lock before validation,
    # and silently committing a caller's transaction is unacceptable.
    if conn.in_transaction:
        raise ValueError('connection must not already have a transaction')
    conn.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
    try:
        yield
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def install_schema(conn: sqlite3.Connection) -> None:
    """Explicit installation only; never changes PRAGMA user_version."""
    with _transaction(conn, write=True):
        conn.execute('''CREATE TABLE IF NOT EXISTS finished_handout_link_versions (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          finished_handout_id INTEGER NOT NULL, source_sha TEXT NOT NULL,
          teacher_sha TEXT NOT NULL, block_id TEXT NOT NULL,
          question_id INTEGER, bank_sha TEXT, status TEXT NOT NULL
            CHECK(status IN ('safe_link','review','unmatched')),
          evidence TEXT NOT NULL, origin TEXT NOT NULL CHECK(origin IN ('manual','automatic')),
          actor TEXT NOT NULL, created_at TEXT NOT NULL,
          CHECK((question_id IS NULL AND bank_sha IS NULL) OR
                (question_id IS NOT NULL AND bank_sha IS NOT NULL)),
          CHECK(status != 'safe_link' OR question_id IS NOT NULL),
          CHECK(status != 'unmatched' OR question_id IS NULL)
        )''')
        conn.execute('''CREATE INDEX IF NOT EXISTS finished_handout_link_lookup
          ON finished_handout_link_versions(finished_handout_id, teacher_sha, block_id, id DESC)''')


def _verify_source(conn, handout_id, source_sha, teacher_sha, teacher_bytes):
    row = conn.execute('SELECT source_sha FROM finished_handouts WHERE id = ?', (handout_id,)).fetchone()
    if row is None or row[0] != source_sha:
        raise StaleLinkError('handout missing or source_sha changed')
    try:
        current = teacher_bytes(handout_id)
    except OSError as exc:
        raise StaleLinkError('teacher document unavailable') from exc
    if sha256_bytes(current) != teacher_sha:
        raise StaleLinkError('teacher document changed')


def verify_recorded_teacher_version(conn: sqlite3.Connection, *, handout_id: int,
                                    teacher_sha: str, allow_new: bool = False) -> None:
    """Reject superseded history within the caller's existing SQLite transaction.

    With ``allow_new=False`` (the default), reject any SHA differing from the
    latest recorded SHA. Set it only when appending a genuinely new revision: an
    unseen SHA may be appended, but a previously recorded superseded SHA may not.
    This is *negative evidence only*, not proof of the current file version; it
    neither validates resources nor starts, commits, or rolls back a transaction.
    The caller must independently verify authoritative resources and serialize
    their replacement. For writes, acquire a SQLite write lock before checking;
    for reads, a snapshot can already be stale relative to concurrent commits.
    All writers must participate for this check to prevent history rollback.
    """
    handout_id, teacher_sha = _id(handout_id), _hash(teacher_sha)
    if type(allow_new) is not bool:
        raise TypeError('allow_new must be bool')
    if not conn.in_transaction:
        raise ValueError('an existing SQLite transaction is required')
    latest = conn.execute('''SELECT teacher_sha FROM finished_handout_link_versions
        WHERE finished_handout_id=? ORDER BY id DESC LIMIT 1''', (handout_id,)).fetchone()
    if latest and latest[0] != teacher_sha:
        if not allow_new or conn.execute('''SELECT 1 FROM finished_handout_link_versions
            WHERE finished_handout_id=? AND teacher_sha=? LIMIT 1''',
            (handout_id, teacher_sha)).fetchone():
            raise StaleLinkError('teacher revision superseded in link history')


def _verify_bank(conn, question_id, expected):
    row = conn.execute('''SELECT content, answer_markdown, question_type, image_paths,
        tikz_code, content_tikz_assets, answer_tikz_assets, tikz_reference_image_path
        FROM questions WHERE id = ?''', (question_id,)).fetchone()
    if row is None or bank_hash(*row) != expected:
        raise StaleLinkError('bank question missing or changed')


def save_batch(conn: sqlite3.Connection, *, handout_id: int, source_sha: str,
               teacher_sha: str, teacher_bytes: Callable[[int], bytes],
               links: Iterable[Mapping]) -> list[int]:
    """Append versions atomically, returning IDs. Identical retries reuse IDs.

    Each link has block_id, status, evidence, origin, actor, and optionally
    question_id and bank_sha. An automatic write cannot supersede any latest
    manual decision for the same handout/document/block, even if stale.
    Caller must authenticate the origin/actor; they are audit data, not auth.
    """
    handout_id, source_sha, teacher_sha = _id(handout_id), _hash(source_sha), _hash(teacher_sha)
    if not callable(teacher_bytes):
        raise TypeError('teacher_bytes must be callable')
    items = []
    seen = set()
    for item in links:
        if not isinstance(item, Mapping) or set(item) - {'block_id', 'status', 'evidence', 'origin', 'actor', 'question_id', 'bank_sha'}:
            raise ValueError('invalid link fields')
        block = _text(item.get('block_id'), 'block_id')
        if block in seen:
            raise ValueError('duplicate block_id in batch')
        seen.add(block)
        status, origin = item.get('status'), item.get('origin')
        if status not in ('safe_link', 'review', 'unmatched') or origin not in ('manual', 'automatic'):
            raise ValueError('invalid status or origin')
        evidence, actor = _text(item.get('evidence'), 'evidence'), _text(item.get('actor'), 'actor')
        qid, baseline = item.get('question_id'), item.get('bank_sha')
        if qid is None:
            if baseline is not None or status == 'safe_link':
                raise ValueError('missing candidate or baseline')
        else:
            _id(qid); _hash(baseline)
            if status == 'unmatched':
                raise ValueError('unmatched cannot have a candidate')
        items.append((block, qid, baseline, status, evidence, origin, actor))
    with _transaction(conn, write=True):
        _verify_source(conn, handout_id, source_sha, teacher_sha, teacher_bytes)
        verify_recorded_teacher_version(conn, handout_id=handout_id, teacher_sha=teacher_sha, allow_new=True)
        result = []
        for block, qid, baseline, status, evidence, origin, actor in items:
            if qid is not None:
                _verify_bank(conn, qid, baseline)
            old = conn.execute('''SELECT id, source_sha, question_id, bank_sha, status, evidence, origin, actor
                FROM finished_handout_link_versions WHERE finished_handout_id=? AND teacher_sha=? AND block_id=?
                ORDER BY id DESC LIMIT 1''', (handout_id, teacher_sha, block)).fetchone()
            payload = (source_sha, qid, baseline, status, evidence, origin, actor)
            if old and tuple(old[1:]) == payload:
                result.append(old[0]); continue
            if old and old[6] == 'manual' and origin == 'automatic':
                raise ManualConfirmationError('automatic result cannot replace manual decision')
            cur = conn.execute('''INSERT INTO finished_handout_link_versions
                (finished_handout_id, source_sha, teacher_sha, block_id, question_id, bank_sha,
                 status, evidence, origin, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                (handout_id, source_sha, teacher_sha, block, qid, baseline, status, evidence, origin, actor,
                 datetime.now(timezone.utc).isoformat()))
            result.append(cur.lastrowid)
        # Recheck external content after the work; callers must still synchronize replacements.
        _verify_source(conn, handout_id, source_sha, teacher_sha, teacher_bytes)
        return result


def get_current(conn: sqlite3.Connection, *, handout_id: int, source_sha: str,
                teacher_sha: str, teacher_bytes: Callable[[int], bytes]) -> list[dict]:
    """Return latest baseline-valid decisions; never fall back to older versions."""
    handout_id, source_sha, teacher_sha = _id(handout_id), _hash(source_sha), _hash(teacher_sha)
    with _transaction(conn, write=False):
        _verify_source(conn, handout_id, source_sha, teacher_sha, teacher_bytes)
        verify_recorded_teacher_version(conn, handout_id=handout_id, teacher_sha=teacher_sha)
        rows = conn.execute('''SELECT v.id, v.block_id, v.question_id, v.bank_sha, v.status,
                v.evidence, v.origin, v.actor, v.created_at, v.source_sha
            FROM finished_handout_link_versions v WHERE v.finished_handout_id=? AND v.teacher_sha=?
            AND v.id=(SELECT MAX(n.id) FROM finished_handout_link_versions n
              WHERE n.finished_handout_id=v.finished_handout_id AND n.teacher_sha=v.teacher_sha AND n.block_id=v.block_id)
            ORDER BY v.block_id''', (handout_id, teacher_sha)).fetchall()
        result = []
        for row in rows:
            if row[9] != source_sha:
                continue
            if row[2] is not None:
                try:
                    _verify_bank(conn, row[2], row[3])
                except StaleLinkError:
                    continue
            result.append(dict(zip(('id','block_id','question_id','bank_sha','status','evidence','origin','actor','created_at'), row[:9])))
        _verify_source(conn, handout_id, source_sha, teacher_sha, teacher_bytes)
        return result
