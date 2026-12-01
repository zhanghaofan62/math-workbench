"""Isolated, pre-production finished-handout marks; NOT wired to any API.

Caller owns an open SQLite transaction and its final commit/rollback. On an
SQLite-wide rollback, the original exception has transaction_rolled_back=True;
the caller must discard/restart the entire unit of work. Install the SQL
explicitly only in an isolated test DB, never at import/startup. All writers
of link versions, bank data and student identities must use that same SQLite DB.
The trusted policy is server-side code, not request data: it must authenticate
and authorize, maintain the student UUID issuance lifecycle, validate the current
original/teacher document and all image bytes against the link evidence, and hold
an actual cross-process immutable-asset/version fence until *caller commit*.
Neither SQLite nor this module provides that fence. No production policy exists;
the default rejects everything. A boolean, hash check alone, or an actor string
is not such a policy. Never expose policy construction to a client.

The latest decision for (handout, block), including review/revocation, wins; a
stale or revoked latest decision never falls back to an older safe link. This
requires stable block identities and an authoritative monotonic link ledger,
including document changes/revocations; the existing link store does not enforce
all these invariants. Deployment also requires permissions against bypassing the
ledger, transaction-lifecycle/fence integration and legacy identity review.
The store's recorded teacher-version helper supplies negative evidence only; it
cannot detect file replacement without a recorded link, deleted history, or
unauthorized SQL rewrites. Block identifiers across teacher documents are not
proven stable: a production adapter needs authenticated document-bound block
selection and a verified cross-document mapping, never equality-by-name alone.
Our mock schema is not a production link-store migration or compatibility claim.
Legacy items passed to union_view are caller-validated snapshots, not made safe
by this module. The existing wrong-book endpoints do not see these new rows.
"""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager, suppress
from types import MappingProxyType

from mathbank.finished_handout_link_store import (
    StaleLinkError, verify_recorded_teacher_version,
)


class Rejected(ValueError):
    pass


class Superseded(Rejected):
    """Recorded teacher revision has been superseded or replayed."""


def _check_teacher_history(conn, handout_id, teacher_sha):
    """Negative history check, not proof that the current file is this version.

    Also reject a visible A→B→A history, including direct-SQL replays. This
    cannot detect deleted/rewritten history or a document revision with no link
    record; exclusive write permissions and a real document fence remain required.
    """
    try:
        verify_recorded_teacher_version(conn, handout_id=handout_id, teacher_sha=teacher_sha)
    except StaleLinkError as exc:
        raise Superseded('teacher revision superseded') from exc
    seen, previous = set(), None
    for (sha,) in conn.execute('''SELECT teacher_sha FROM finished_handout_link_versions
                                  WHERE finished_handout_id=? ORDER BY id''', (handout_id,)):
        if sha != previous:
            if sha in seen:
                raise Superseded('teacher revision replay in link history')
            seen.add(sha)
            previous = sha


class DenyPolicy:
    """Fail closed until a real trusted adapter is implemented."""
    def authenticate(self, conn, credential, operation):
        raise Rejected('trusted authentication unavailable')

    def authorize_student(self, conn, actor, student_id, student_uuid, operation):
        raise Rejected('trusted student authorization unavailable')

    def validate_link(self, conn, link):
        raise Rejected('immutable evidence fence unavailable')


# Independent test schema, no migration number, no implicit installation.
SCHEMA = (
    'CREATE TABLE fh_mark_lock (id INTEGER PRIMARY KEY CHECK(id=1), value INTEGER NOT NULL)',
    'INSERT INTO fh_mark_lock VALUES (1,0)',
    '''CREATE TABLE fh_marks (id INTEGER PRIMARY KEY AUTOINCREMENT,
       student_id INTEGER NOT NULL, student_uuid TEXT NOT NULL, question_id INTEGER NOT NULL,
       link_version INTEGER NOT NULL, handout_id INTEGER NOT NULL, block_id TEXT NOT NULL,
       link_baseline TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
       UNIQUE(student_id,student_uuid,question_id,link_version,handout_id,block_id))''',
    '''CREATE TABLE fh_mark_requests (actor TEXT NOT NULL, request_key TEXT NOT NULL,
       payload TEXT NOT NULL, baseline TEXT NOT NULL, receipt TEXT NOT NULL,
       PRIMARY KEY(actor,request_key))''',
    '''CREATE TABLE fh_mark_audit (id INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT NOT NULL,
       action TEXT NOT NULL, request_key TEXT, mark_id INTEGER NOT NULL, student_id INTEGER NOT NULL,
       student_uuid TEXT NOT NULL, question_id INTEGER NOT NULL, link_version INTEGER NOT NULL,
       handout_id INTEGER NOT NULL, block_id TEXT NOT NULL,
       at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''',
)


def install_test_schema(conn):
    """Explicit test-only SQL; caller must use a disposable database/transaction."""
    if not conn.in_transaction:
        raise Rejected('caller transaction required')
    for sql in SCHEMA:
        conn.execute(sql)


def _id(value):
    if type(value) is not int or value <= 0:
        raise Rejected('positive integer required')
    return value


def _text(value):
    if not isinstance(value, str) or not value or value != value.strip() or len(value) > 200:
        raise Rejected('invalid text')
    return value


def _uuid(value):
    # Existing student identifiers are opaque; do not interpret version/variant
    # bits, normalize, or infer that an identifier can never be reused.
    if not isinstance(value, str) or re.fullmatch(r'[0-9a-f]{32}', value) is None:
        raise Rejected('expected 32 lowercase hexadecimal student identity')
    return value


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


@contextmanager
def _atomic(conn, write=False):
    if not conn.in_transaction:
        raise Rejected('caller transaction required')
    conn.execute('SAVEPOINT fh_mark_service')
    try:
        if write:
            # Acquire SQLite writer reservation before reading any security facts.
            # BUSY/BUSY_SNAPSHOT propagates; retry the entire outer transaction.
            if conn.execute('UPDATE fh_mark_lock SET value=value WHERE id=1').rowcount != 1:
                raise Rejected('missing transaction lock row')
        yield
        conn.execute('RELEASE SAVEPOINT fh_mark_service')
    except BaseException as exc:
        # RAISE(ROLLBACK) and some SQLite errors destroy the outer transaction
        # and savepoints. Preserve the original error, and flag full rollback.
        try:
            if conn.in_transaction:
                conn.execute('ROLLBACK TO SAVEPOINT fh_mark_service')
                conn.execute('RELEASE SAVEPOINT fh_mark_service')
            else:
                exc.transaction_rolled_back = True
        except sqlite3.Error:
            with suppress(sqlite3.Error):
                conn.rollback()
            exc.transaction_rolled_back = True
        raise


def _actor(policy, conn, credential, operation):
    actor = policy.authenticate(conn, credential, operation)
    return _text(actor)


def _authorize(policy, conn, actor, sid, suuid, operation):
    # Explicitly require an exception on failure and no boolean success flags.
    if policy.authorize_student(conn, actor, sid, suuid, operation) is not None:
        raise Rejected('authorization must succeed by returning None or raise')


def _link(conn, policy, hid, block):
    row = conn.execute('''SELECT id,finished_handout_id,block_id,question_id,source_sha,
        teacher_sha,bank_sha,status,evidence,origin,actor,created_at
        FROM finished_handout_link_versions WHERE finished_handout_id=? AND block_id=?
        ORDER BY id DESC LIMIT 1''', (hid, block)).fetchone()
    if row is None or row[7] != 'safe_link':
        raise Rejected('latest link missing or not safe')
    link = dict(zip(('id','handout_id','block_id','question_id','source_sha','teacher_sha',
                     'bank_sha','status','evidence','origin','actor','created_at'), row))
    _id(link['id']); _id(link['question_id'])
    _check_teacher_history(conn, hid, link['teacher_sha'])
    if policy.validate_link(conn, MappingProxyType(link)) is not None:
        raise Rejected('evidence validation must return None or raise')
    after = conn.execute('''SELECT id,finished_handout_id,block_id,question_id,source_sha,
        teacher_sha,bank_sha,status,evidence,origin,actor,created_at
        FROM finished_handout_link_versions WHERE finished_handout_id=? AND block_id=?
        ORDER BY id DESC LIMIT 1''', (hid, block)).fetchone()
    if after is None or tuple(after) != tuple(row):
        raise Rejected('link changed during validation')
    _check_teacher_history(conn, hid, link['teacher_sha'])
    return link


def mark(conn, *, credential, request_key, handout_id, block_id, selections, policy=None):
    """Create/reuse all marks or none. No client-supplied question ID accepted."""
    policy = policy if policy is not None else DenyPolicy()
    _text(request_key); _id(handout_id); _text(block_id)
    if not isinstance(selections, list) or not 1 <= len(selections) <= 200:
        raise Rejected('invalid selections')
    pairs = []
    for pair in selections:
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            raise Rejected('student id and selection UUID required')
        pairs.append((_id(pair[0]), _uuid(pair[1])))
    if len({x[0] for x in pairs}) != len(pairs) or len({x[1] for x in pairs}) != len(pairs):
        raise Rejected('duplicate student selection')
    pairs.sort()
    payload = _json([handout_id, block_id, pairs])
    with _atomic(conn, write=True):
        actor = _actor(policy, conn, credential, 'mark')
        for sid, suuid in pairs:
            _authorize(policy, conn, actor, sid, suuid, 'mark')
        link = _link(conn, policy, handout_id, block_id)
        version, qid = link['id'], link['question_id']
        link_baseline = _json(link)
        baseline = _json([link_baseline, pairs])
        old = conn.execute('SELECT payload,baseline,receipt FROM fh_mark_requests WHERE actor=? AND request_key=?', (actor,request_key)).fetchone()
        if old:
            if old[0] != payload or old[1] != baseline:
                raise Rejected('request key, link or identity changed')
            receipt = json.loads(old[2])
            for entry in receipt:
                if not conn.execute('''SELECT 1 FROM fh_marks WHERE id=? AND student_id=? AND student_uuid=?
                    AND question_id=? AND link_version=? AND handout_id=? AND block_id=? AND link_baseline=?''',
                    (entry['id'],entry['student_id'],entry['student_uuid'],qid,version,handout_id,block_id,link_baseline)).fetchone():
                    raise Rejected('receipt no longer current')
            return receipt
        result = []
        for sid, suuid in pairs:
            args = (sid,suuid,qid,version,handout_id,block_id)
            row = conn.execute('''SELECT id,link_baseline FROM fh_marks WHERE student_id=? AND student_uuid=? AND question_id=?
                AND link_version=? AND handout_id=? AND block_id=?''', args).fetchone()
            if row and row[1] != link_baseline:
                raise Rejected('link version baseline changed')
            created = row is None
            mid = row[0] if row else conn.execute('''INSERT INTO fh_marks
                (student_id,student_uuid,question_id,link_version,handout_id,block_id,link_baseline) VALUES (?,?,?,?,?,?,?)''', (*args,link_baseline)).lastrowid
            conn.execute('''INSERT INTO fh_mark_audit(actor,action,request_key,mark_id,student_id,student_uuid,
                question_id,link_version,handout_id,block_id) VALUES (?,?,?,?,?,?,?,?,?,?)''',
                (actor,'create' if created else 'reuse',request_key,mid,*args))
            result.append({'id':mid,'student_id':sid,'student_uuid':suuid,'created':created})
        conn.execute('INSERT INTO fh_mark_requests VALUES (?,?,?,?,?)', (actor,request_key,payload,baseline,_json(result)))
        return result


def list_marks(conn, *, credential, student_id, student_uuid, policy=None):
    _id(student_id); _uuid(student_uuid)
    policy = policy if policy is not None else DenyPolicy()
    with _atomic(conn):
        actor = _actor(policy, conn, credential, 'read')
        _authorize(policy, conn, actor, student_id, student_uuid, 'read')
        rows = conn.execute('''SELECT id,question_id,link_version,handout_id,block_id,link_baseline FROM fh_marks
                WHERE student_id=? AND student_uuid=? ORDER BY id''', (student_id, student_uuid)).fetchall()
        result = []
        for row in rows:
            item = dict(zip(('id','question_id','link_version','handout_id','block_id'), row))
            latest = conn.execute('''SELECT id,status,question_id FROM finished_handout_link_versions
                WHERE finished_handout_id=? AND block_id=? ORDER BY id DESC LIMIT 1''',
                (item['handout_id'],item['block_id'])).fetchone()
            try:
                recorded = json.loads(row[5])
                _check_teacher_history(conn, item['handout_id'], recorded['teacher_sha'])
            except Superseded:
                status, reason = 'stale', 'teacher revision superseded or replayed'
            except (ValueError, KeyError, TypeError):
                status, reason = 'unverified', 'teacher revision baseline invalid'
            else:
                status = reason = None
            if status is not None:
                pass
            elif latest is None:
                status, reason = 'unverified', 'link history missing'
            elif latest[1] != 'safe_link':
                status, reason = 'revoked', 'latest decision is not a safe link'
            elif latest[0] != item['link_version'] or latest[2] != item['question_id']:
                status, reason = 'stale', 'superseded by a newer decision'
            else:
                try:
                    # An invalid validator must not leave its partial SQL writes behind.
                    with _atomic(conn):
                        current_link = _link(conn, policy, item['handout_id'], item['block_id'])
                        if _json(current_link) != row[5]:
                            raise Rejected('link version baseline changed')
                except sqlite3.Error:
                    raise
                except Exception:
                    status, reason = 'unverified', 'trusted evidence validation unavailable or failed'
                else:
                    status, reason = 'active', 'current decision and evidence validated by trusted policy'
            item.update(status=status, reason=reason, usable=(status == 'active'))
            result.append(item)
        return result


def delete_mark(conn, *, credential, student_id, student_uuid, mark_id, policy=None):
    _id(student_id); _uuid(student_uuid); _id(mark_id)
    policy = policy if policy is not None else DenyPolicy()
    with _atomic(conn, write=True):
        actor = _actor(policy, conn, credential, 'delete')
        _authorize(policy, conn, actor, student_id, student_uuid, 'delete')
        row = conn.execute('''SELECT question_id,link_version,handout_id,block_id FROM fh_marks
            WHERE id=? AND student_id=? AND student_uuid=?''', (mark_id,student_id,student_uuid)).fetchone()
        if row is None:
            return False
        conn.execute('DELETE FROM fh_marks WHERE id=? AND student_id=? AND student_uuid=?', (mark_id,student_id,student_uuid))
        conn.execute('''INSERT INTO fh_mark_audit(actor,action,mark_id,student_id,student_uuid,question_id,
            link_version,handout_id,block_id) VALUES (?,?,?,?,?,?,?,?,?)''', (actor,'delete',mark_id,student_id,student_uuid,*row))
        return True


def union_view(conn, *, credential, student_id, student_uuid, legacy_items, policy=None):
    """Group valid numeric qids, preserve every source key; untracked stay separate.

    Only the new-source deletion function is provided. An adapter must route each
    legacy source key to its own existing API; deleting one source leaves others.
    Numeric qid reuse and pre-existing legacy owner mistakes are not corrected.
    """
    marks = list_marks(conn, credential=credential, student_id=student_id, student_uuid=student_uuid, policy=policy)
    groups, untracked = {}, []
    for item in legacy_items:
        source = {'source': item['source'], 'key': item['key']}
        qid = item.get('question_id')
        if type(qid) is int and qid > 0:
            groups.setdefault(qid, []).append(source)
        else:
            untracked.append({'question_id':None,'sources':[source]})
    historical = []
    for item in marks:
        source = {'source':'finished_handout','key':item['id'], 'status':item['status'],
                  'reason':item['reason'], 'usable':item['usable'], 'link_version':item['link_version'],
                  'handout_id':item['handout_id'],'block_id':item['block_id']}
        if item['usable']:
            groups.setdefault(item['question_id'], []).append(source)
        else:
            # Historical qid is provenance only, never a current bank target.
            historical.append({'question_id':None, 'historical_question_id':item['question_id'],
                               'status':item['status'], 'reason':item['reason'],
                               'usable':False, 'sources':[source]})
    return [{'question_id':qid,'sources':sources} for qid,sources in sorted(groups.items())] + untracked + historical
