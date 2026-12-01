"""Server-only, opt-in bridge to the existing wrong book; no routes or schema install.

The policy and credential must come from trusted server authentication, never from
request JSON. No production policy/fence is provided. Caller owns the transaction
and must hold the policy's external resource fence through commit. Legacy entries
are deliberately not inferred to have a UUID or the same question identity.
"""
from dataclasses import dataclass
import re

from mathbank import finished_handout_mark_service as marks
from mathbank.database import Question

SOURCE = 'finished_handout'
_TABLES = {'fh_marks', 'fh_mark_lock', 'fh_mark_requests', 'fh_mark_audit',
           'finished_handout_link_versions'}
_KEY = re.compile(r'finished_handout:([1-9][0-9]*)\Z')
_MAX_SQLITE_ID = 2**63 - 1
_COLUMNS = {
    'fh_marks': {'id', 'student_id', 'student_uuid', 'question_id', 'link_version', 'handout_id', 'block_id', 'link_baseline', 'created_at'},
    'fh_mark_lock': {'id', 'value'},
    'fh_mark_requests': {'actor', 'request_key', 'payload', 'baseline', 'receipt'},
    'fh_mark_audit': {'id', 'actor', 'action', 'request_key', 'mark_id', 'student_id', 'student_uuid', 'question_id', 'link_version', 'handout_id', 'block_id', 'at'},
    'finished_handout_link_versions': {'id', 'finished_handout_id', 'block_id', 'question_id', 'source_sha', 'teacher_sha', 'bank_sha', 'status', 'evidence', 'origin', 'actor', 'created_at'},
}


@dataclass(frozen=True)
class ServerContext:
    credential: object
    policy: object


def _connection(db):
    # SQLAlchemy's logical transaction does not always BEGIN SQLite for SELECT.
    conn = db.connection().connection.driver_connection
    if not conn.in_transaction:
        conn.execute('BEGIN')
    return conn


def _ready(conn):
    present = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    found = present & _TABLES
    if 'fh_marks' not in found:
        if found - {'finished_handout_link_versions'}:
            raise marks.Rejected('incomplete finished-handout schema')
        return False
    if found != _TABLES:
        raise marks.Rejected('incomplete finished-handout schema')
    for table, required in _COLUMNS.items():
        columns = {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}
        if not required <= columns:
            raise marks.Rejected('incomplete finished-handout schema')
    return True


def _identity(conn, student_id):
    marks._id(student_id)
    if student_id > _MAX_SQLITE_ID:
        raise marks.Rejected('student id out of range')
    row = conn.execute('SELECT student_uuid FROM students WHERE id=?', (student_id,)).fetchone()
    if not row:
        raise marks.Rejected('student missing')
    student_uuid = marks._uuid(row[0])
    if conn.execute('SELECT count(*) FROM students WHERE student_uuid=?', (student_uuid,)).fetchone()[0] != 1:
        raise marks.Rejected('ambiguous student UUID')
    return student_uuid


def _authorized_identity(conn, student_id, context, operation):
    policy = context.policy if context.policy is not None else marks.DenyPolicy()
    with marks._atomic(conn):
        actor = marks._actor(policy, conn, context.credential, operation)
        student_uuid = _identity(conn, student_id)
        marks._authorize(policy, conn, actor, student_id, student_uuid, operation)
        return student_uuid


def snapshot(db, student_id, *, context):
    """Independent source for the existing book, including unusable history.

    Returns only active rows with current question data; historical rows never
    expose an actionable current question id. Never guesses a legacy identity.
    """
    if not isinstance(context, ServerContext):
        raise marks.Rejected('server context required')
    conn = _connection(db)
    student_uuid = _authorized_identity(conn, student_id, context, 'read')
    if not _ready(conn):
        return {'wrong_count': 0, 'historical_count': 0, 'items': []}
    items = marks.list_marks(conn, credential=context.credential, student_id=student_id,
                             student_uuid=student_uuid, policy=context.policy)
    result = []
    for entry in items:
        item = dict(entry)
        item['source'] = SOURCE
        item['key'] = f"{SOURCE}:{entry['id']}"
        item['marked_at'] = conn.execute('SELECT created_at FROM fh_marks WHERE id=?', (entry['id'],)).fetchone()[0]
        if entry['usable']:
            question = db.query(Question).populate_existing().filter(Question.id == entry['question_id']).first()
            if question is not None:
                from mathbank.wrong_book import _handout_item
                shaped = _handout_item({'question_id': question.id, 'content': question.content,
                    'question_type': question.question_type, 'difficulty': question.difficulty,
                    'source': question.source, 'answer_markdown': question.answer_markdown,
                    'image_paths': question.image_paths})
                item['question'] = shaped['question']
            else:
                item.update(status='unverified', reason='bank question missing', usable=False)
        if not item['usable']:
            item['historical_question_id'] = item.pop('question_id')
            item['question_id'] = None
        result.append(item)
    active = sum(1 for item in result if item['usable'])
    return {'wrong_count': active, 'historical_count': len(result) - active, 'items': result}


def delete(db, student_id, keys, *, context):
    """Delete only namespaced new-source marks, never legacy records."""
    if not isinstance(context, ServerContext):
        raise marks.Rejected('server context required')
    if (not isinstance(keys, list) or not 1 <= len(keys) <= 500
            or any(not isinstance(key, str) for key in keys) or len(set(keys)) != len(keys)):
        raise marks.Rejected('invalid keys')
    parsed = []
    for key in keys:
        match = _KEY.fullmatch(key) if isinstance(key, str) else None
        if not match:
            raise marks.Rejected('invalid finished-handout key')
        digits = match.group(1)
        if len(digits) > 19 or (len(digits) == 19 and digits > str(_MAX_SQLITE_ID)):
            raise marks.Rejected('finished-handout key out of range')
        parsed.append(int(digits))
    conn = _connection(db)
    _authorized_identity(conn, student_id, context, 'delete')
    if not _ready(conn):
        raise marks.Rejected('finished-handout schema unavailable')
    deleted, failed = [], []
    with marks._atomic(conn, write=True):
        # Acquire writer reservation before identity/authorization and delete.
        student_uuid = _identity(conn, student_id)
        marks.list_marks(conn, credential=context.credential, student_id=student_id,
                         student_uuid=student_uuid, policy=context.policy)
        for key, mark_id in zip(keys, parsed):
            ok = marks.delete_mark(conn, credential=context.credential, student_id=student_id,
                                   student_uuid=student_uuid, mark_id=mark_id, policy=context.policy)
            (deleted if ok else failed).append(key)
    return {'source': SOURCE, 'deleted': deleted, 'deleted_count': len(deleted), 'failed': failed}


def export_questions(db, student_id, *, context, include_answers=True, solution_space=0.0):
    """Export every usable new-source item; no numeric-id or text deduplication."""
    from mathbank.wrong_book import wrong_question_export_questions
    book = snapshot(db, student_id, context=context)
    result = []
    for item in book['items']:
        if item['usable']:
            result.extend(wrong_question_export_questions([item], include_answers=include_answers,
                                                           solution_space=solution_space))
    return result


def build_docx(db, student_id, student_name, *, context, include_answers, uploads_dir=None, question_types=None):
    """Build a separate source export; stale/revoked marks are never exercises."""
    from mathbank.word_export_helper import build_word_document
    from mathbank.wrong_book import STUDENT_SOLUTION_SPACE_CM
    questions = export_questions(db, student_id, context=context, include_answers=include_answers,
                                 solution_space=0 if include_answers else STUDENT_SOLUTION_SPACE_CM)
    if not questions:
        raise ValueError('没有可导出的成品讲义错题')
    version = '教师版' if include_answers else '学生版'
    return build_word_document(f'{student_name} · 成品讲义错题本（{version}）',
                               f'共 {len(questions)} 道错题', 'quiz', questions,
                               include_answers=include_answers, show_secret=False, show_notice=False,
                               uploads_dir=uploads_dir, question_types=question_types)
