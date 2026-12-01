"""Internal game report reference check, not proof of student BKT origin.

The trusted daily report handler alone passes a server-generated report id after
checking the active presentation. Public answer payloads never supply this value.
A matching persisted report is negative evidence for BKT, not positive evidence
of a student answer. This helper neither locks nor commits; its caller owns the
same answer transaction and must not infer that report+answer were atomic.
"""
from sqlalchemy.orm import Session

from mathbank.database import GameQuestionReport


def checked_daily_report(db: Session, *, report_id: str | None, session_id: int,
                         student_id: int, run_id: str, question_id: str, client_id: str) -> bool:
    if report_id is None:
        return False
    if (not isinstance(db,Session) or type(report_id) is not str or not report_id or len(report_id)>120
            or report_id!=report_id.strip() or '\x00' in report_id
            or any(type(v) is not int or v<=0 for v in (session_id,student_id))
            or any(type(v) is not str or not v or v!=v.strip() or '\x00' in v
                   for v in (run_id,question_id,client_id))
            or len(run_id)>120 or len(question_id)>160 or len(client_id)>120):
        raise ValueError('invalid daily report reference')
    rows=db.query(GameQuestionReport).filter_by(report_id=report_id,session_id=session_id,
        student_id=student_id,run_id=run_id,question_id=question_id,client_request_id=client_id,
        dungeon_id='daily-check-in').limit(2).all()
    if len(rows)!=1:
        raise ValueError('daily report reference does not match current answer')
    return True
