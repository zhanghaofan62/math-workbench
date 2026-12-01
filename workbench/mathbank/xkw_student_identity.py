"""Strict student UUID encoding and authoritative adapter identity checks.

This is not an adapter: source run/session ownership and authorization must also
be verified from trusted server rows in the same transaction by the caller.
"""
import re
import uuid


_PATTERN = re.compile(r'(?:[0-9a-f]{32}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\Z')


def canonical_uuid(value):
    """Accept exactly the two lowercase UUID encodings, returning nonzero hex."""
    if not isinstance(value, str) or not _PATTERN.fullmatch(value):
        raise ValueError('invalid student_uuid')
    result = value.replace('-', '')
    if result == '0' * 32:
        raise ValueError('student_uuid must be nonzero')
    return result


def validate_student_identity(connection, student_id, student_uuid):
    """Require an unambiguous current students row; never infer identity by name.

    Permissively parse other rows solely to detect colliding malformed or
    uppercase representations, not to accept them as the target identity.
    """
    if type(student_id) is not int or student_id <= 0:
        raise ValueError('invalid student_id')
    wanted = canonical_uuid(student_uuid)
    matches = []
    target_valid = False
    for sid, raw in connection.execute('SELECT id,student_uuid FROM students'):
        try:
            if uuid.UUID(raw).hex == wanted:
                matches.append(sid)
                if sid == student_id:
                    target_valid = canonical_uuid(raw) == wanted
        except (ValueError, TypeError, AttributeError):
            continue
    if matches != [student_id] or not target_valid:
        raise ValueError('student UUID absent, duplicated, invalid, or not current for student id')
    return wanted
