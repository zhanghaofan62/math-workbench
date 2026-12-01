"""Normalized student practice workflow helpers.

The legacy game UI still stores a recovery snapshot in ``progress_json``.  This
module turns that snapshot into idempotent attempt rows and exposes stable
analytics payloads for teacher-facing visualizations.
"""

from __future__ import annotations

import datetime as dt
import json

from sqlalchemy.orm import Session

from mathbank.database import (
    BKTDailyAutomationStudent,
    GameAttempt,
    GamePackage,
    GamePackageAssignment,
    GameRun,
    GameSession,
    FixedDungeonRun,
    PracticeDraft,
    PracticeDraftItem,
    Student,
)
from mathbank.game_economy import canonicalize_attempts, summarize_run


# Mainland China uses a fixed UTC+8 offset and has no daylight-saving changes.
# A fixed offset keeps the portable Windows bundle independent of tzdata.
BEIJING = dt.timezone(dt.timedelta(hours=8), name="Asia/Shanghai")

# Module three keeps a small rolling history per student.  Answer history stays
# in the module-five session/attempt tables and is not touched by this cleanup.
PRACTICE_DRAFT_RETENTION = 5


def _practice_draft_recency_key(draft: PracticeDraft) -> tuple[str, dt.datetime, int]:
    """Order drafts by practice date, falling back to their creation date."""
    date_text = str(draft.practice_date or "").strip()
    created_at = draft.created_at or dt.datetime.min
    if not date_text:
        date_text = created_at.date().isoformat()
    return (date_text, created_at, int(draft.id or 0))


def prune_student_practice_drafts(
    db: Session, student_id: int, keep: int = PRACTICE_DRAFT_RETENTION,
) -> list[int]:
    """Delete a student's oldest practice drafts beyond ``keep``.

    Only module-three practice snapshots are removed.  Module-five answer
    history (``game_sessions`` / ``game_attempts``) is independent and is never
    deleted here.
    """
    limit = max(1, int(keep or PRACTICE_DRAFT_RETENTION))
    drafts = db.query(PracticeDraft).filter(PracticeDraft.student_id == student_id).all()
    if len(drafts) <= limit:
        return []
    drafts.sort(key=_practice_draft_recency_key, reverse=True)
    removed_ids = [int(draft.id) for draft in drafts[limit:]]
    if not removed_ids:
        return []
    # Clear nullable references before the rows disappear so cleanup also works
    # on databases that do not enforce SQLite foreign keys.
    db.query(BKTDailyAutomationStudent).filter(
        BKTDailyAutomationStudent.draft_id.in_(removed_ids)
    ).update({"draft_id": None}, synchronize_session=False)
    db.query(GamePackageAssignment).filter(
        GamePackageAssignment.draft_id.in_(removed_ids)
    ).update({"draft_id": None}, synchronize_session=False)
    db.query(PracticeDraftItem).filter(
        PracticeDraftItem.draft_id.in_(removed_ids)
    ).delete(synchronize_session="fetch")
    db.query(PracticeDraft).filter(
        PracticeDraft.id.in_(removed_ids)
    ).delete(synchronize_session="fetch")
    db.flush()
    return removed_ids


def beijing_today() -> str:
    return dt.datetime.now(BEIJING).date().isoformat()


def yesterday_activity_for_student(db: Session, student: Student) -> dict:
    """Summarize yesterday's daily and fixed-dungeon starts in Beijing time."""
    yesterday = dt.datetime.now(BEIJING).date() - dt.timedelta(days=1)
    day_start = dt.datetime.combine(yesterday, dt.time.min, tzinfo=BEIJING)
    start_utc = day_start.astimezone(dt.timezone.utc).replace(tzinfo=None)
    end_utc = (day_start + dt.timedelta(days=1)).astimezone(dt.timezone.utc).replace(tzinfo=None)

    daily_runs = db.query(GameRun).join(GameSession, GameRun.session_id == GameSession.id).filter(
        ((GameSession.student_id == student.id) | (GameSession.student_name == student.name)),
        GameRun.started_at >= start_utc,
        GameRun.started_at < end_utc,
    ).all()
    failed_daily_runs = sum(1 for run in daily_runs if run.outcome == "failure")
    legacy_daily_runs = []
    legacy_sessions = db.query(GameSession).filter(
        ((GameSession.student_id == student.id) | (GameSession.student_name == student.name)),
        GameSession.updated_at >= start_utc,
        GameSession.updated_at < end_utc,
    ).all()
    legacy_run_session_ids = {
        session_id for (session_id,) in db.query(GameRun.session_id).filter(
            GameRun.session_id.in_([session.id for session in legacy_sessions] or [-1])
        ).all()
    }
    for session in legacy_sessions:
        if session.id in legacy_run_session_ids:
            continue
        legacy_daily_runs.append(session)
    legacy_failed = sum(1 for session in legacy_daily_runs if session_progress(session).get("outcome") == "failure")

    dungeon_runs = db.query(FixedDungeonRun).filter(
        ((FixedDungeonRun.student_id == student.id)
         | ((FixedDungeonRun.student_id.is_(None)) & (FixedDungeonRun.student_name == student.name))),
        FixedDungeonRun.created_at >= start_utc,
        FixedDungeonRun.created_at < end_utc,
    ).all()
    dungeon_groups: dict[str, dict] = {}
    for run in dungeon_runs:
        label = str(run.package_name or run.dungeon_id or "副本挑战").strip()
        group = dungeon_groups.setdefault(label, {"activity": label, "count": 0, "completed": 0, "failed": 0, "in_progress": 0})
        group["count"] += 1
        if run.status == "failed" or run.outcome == "failure":
            group["failed"] += 1
        elif run.outcome in {"success", "normal_clear", "perfect_clear"} or (run.status == "completed" and run.outcome != "abandoned"):
            group["completed"] += 1
        else:
            group["in_progress"] += 1

    daily_completed = sum(1 for run in daily_runs if run.status == "completed" and run.outcome != "failure")
    daily_completed += sum(1 for session in legacy_daily_runs if session.status == "completed" and session_progress(session).get("outcome") != "failure")
    daily_in_progress = sum(1 for run in daily_runs if run.status != "completed")
    daily_in_progress += sum(1 for session in legacy_daily_runs if session.status != "completed")
    rows = [{
        "activity": "每日闯关",
        "count": len(daily_runs) + len(legacy_daily_runs),
        "completed": daily_completed,
        "failed": failed_daily_runs + legacy_failed,
        "in_progress": daily_in_progress,
    }]
    rows.extend(sorted(dungeon_groups.values(), key=lambda item: item["activity"]))
    rows.append({"activity": "副本挑战合计", "count": len(dungeon_runs), "completed": sum(item["completed"] for item in dungeon_groups.values()),
                 "failed": sum(item["failed"] for item in dungeon_groups.values()), "in_progress": sum(item["in_progress"] for item in dungeon_groups.values())})
    return {"date": yesterday.isoformat(), "rows": rows}


def parse_json_object(raw: str | None) -> dict:
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        value = {}
    return value if isinstance(value, dict) else {}


def session_progress(session: GameSession) -> dict:
    return parse_json_object(session.progress_json)


def package_payload(package: GamePackage) -> dict:
    return parse_json_object(package.package_json)


def questions_for_session(package: dict, session: GameSession) -> list[dict]:
    raw_questions = package.get("questions")
    questions = [item for item in raw_questions if isinstance(item, dict)] if isinstance(raw_questions, list) else []
    question_map = {
        str(item.get("source_question_id", item.get("id"))): item
        for item in questions
        if item.get("source_question_id", item.get("id")) not in (None, "")
    }
    assignments = package.get("students") if isinstance(package.get("students"), list) else []
    student_uuid = str(session.student_uuid_snapshot or "")
    assignment = next((item for item in assignments if isinstance(item, dict) and (
        (student_uuid and str(item.get("student_uuid") or "") == student_uuid)
        or (session.student_id is not None and str(item.get("student_id") or "") == str(session.student_id))
        or str(item.get("student_name") or "") == session.student_name
    )), None)
    if assignment and isinstance(assignment.get("question_ids"), list):
        return [question_map[str(question_id)] for question_id in assignment["question_ids"]
                if str(question_id) in question_map]
    legacy_assignments = package.get("assignments") if isinstance(package.get("assignments"), dict) else {}
    question_ids = legacy_assignments.get(session.student_name)
    if isinstance(question_ids, list):
        return [question_map[str(question_id)] for question_id in question_ids if str(question_id) in question_map]
    return questions


def ensure_student(db: Session, name: str, student_id: int | None = None) -> Student:
    clean_name = str(name or "").strip()
    student = db.query(Student).filter(Student.id == student_id).first() if student_id else None
    # IDs are local to the exporting database.  Do not attach a package for
    # one student to an unrelated local student with the same integer ID.
    if student is not None and student.name != clean_name:
        student = None
    if student is None:
        student = db.query(Student).filter(Student.name == clean_name).first()
    if student is None:
        student = Student(name=clean_name)
        db.add(student)
        db.flush()
    return student


def sync_attempt_rows(db: Session, session: GameSession, *, student: Student | None = None) -> int:
    """Upsert the client-attempt snapshot without duplicating retries."""

    progress = session_progress(session)
    raw_attempts = progress.get("attempts")
    if not isinstance(raw_attempts, list):
        return 0
    package = db.query(GamePackage).filter(GamePackage.id == session.package_id).first()
    if package is None:
        return 0
    if student is None:
        student = ensure_student(db, session.student_name, session.student_id)
        session.student_id = student.id
    inserted = 0
    for index, raw in enumerate(raw_attempts):
        if not isinstance(raw, dict):
            continue
        client_id = str(raw.get("client_id") or f"legacy-{index}-{raw.get('at', '')}")[:120]
        if db.query(GameAttempt).filter_by(session_id=session.id, client_id=client_id).first():
            continue
        db.add(GameAttempt(
            session_id=session.id,
            package_id=session.package_id,
            student_id=student.id if student else None,
            question_id=int(raw.get("question_id")) if str(raw.get("question_id", "")).isdigit() else None,
            question_index=int(raw.get("question_index", raw.get("index", 0)) or 0),
            phase=str(raw.get("phase") or "initial")[:20],
            review_round=max(0, int(raw.get("review_round", 0) or 0)),
            run_id=str(raw.get("run_id") or "")[:120],
            choice=str(raw.get("choice", ""))[:20],
            display_choice=str(raw.get("display_choice") or "")[:20] or None,
            question_instance_id=str(raw.get("question_instance_id") or "")[:120] or None,
            correct=bool(raw.get("correct")),
            client_id=client_id,
            answered_at_ms=max(0, int(raw.get("at", raw.get("answered_at_ms", 0)) or 0)),
        ))
        inserted += 1
        try:
            from mathbank.xkw_bkt_hook import capture_daily_attempt
            db.flush()
            capture_daily_attempt(db, session, db.query(GameAttempt).filter_by(
                session_id=session.id, client_id=client_id).first())
        except Exception:
            pass
    return inserted


def completed_sessions_for_student(db: Session, student: Student, days: int | None = None) -> list[tuple[GameSession, GamePackage, dict]]:
    cutoff = (dt.datetime.now(BEIJING).date() - dt.timedelta(days=days - 1)).isoformat() if days else None
    sessions = db.query(GameSession).filter(
        (GameSession.student_id == student.id) | (GameSession.student_name == student.name),
    ).order_by(GameSession.updated_at.asc(), GameSession.id.asc()).all()
    rows = []
    for session in sessions:
        package = db.query(GamePackage).filter(GamePackage.id == session.package_id).first()
        if package is None:
            continue
        has_finished_run = db.query(GameRun.id).filter(
            GameRun.session_id == session.id, GameRun.status == "completed"
        ).first() is not None
        if session.status != "completed" and not has_finished_run:
            continue
        rows.append((session, package, package_payload(package)))
    return rows


def current_game_answer_status(db: Session, student: Student, practice_date: str | None = None) -> str:
    """Return today's answer state for the active package only.

    Historical sessions may contain attempts whose timestamps fall on the
    requested date. They must not make the daily charts look populated when
    the student has not started the active package for that date.
    """
    target_date = practice_date or beijing_today()
    sessions = db.query(GameSession).join(GamePackage, GameSession.package_id == GamePackage.id).filter(
        GamePackage.practice_date == target_date,
        GamePackage.is_current.is_(True),
        (GameSession.student_id == student.id) | (GameSession.student_name == student.name),
    ).all()
    if any(item.status == "completed" for item in sessions):
        return "completed"
    if any(item.status == "in_progress" for item in sessions):
        return "in_progress"
    return "not_started"


def first_attempts(progress: dict) -> list[dict]:
    attempts = progress.get("attempts")
    if not isinstance(attempts, list):
        return []
    seen: set[str] = set()
    first = []
    for item in attempts:
        if not isinstance(item, dict) or str(item.get("phase") or "initial") != "initial":
            continue
        key = str(item.get("question_id")) if item.get("question_id") not in (None, "") else f"index:{item.get('question_index', '')}"
        if key in seen:
            continue
        seen.add(key)
        first.append(item)
    return first


def attempt_beijing_date(attempt: dict, fallback: str) -> str:
    """Return the answer's Beijing calendar date, with a legacy fallback."""

    raw_timestamp = attempt.get("at", attempt.get("answered_at_ms", 0))
    try:
        timestamp = int(raw_timestamp or 0)
    except (TypeError, ValueError):
        timestamp = 0
    if timestamp > 0:
        return dt.datetime.fromtimestamp(timestamp / 1000, BEIJING).date().isoformat()
    return fallback


def attempt_timestamp_ms(attempt: dict) -> int:
    """Return the answer's epoch milliseconds (0 when the snapshot lacks it)."""

    for key in ("at", "answered_at_ms"):
        try:
            value = int(attempt.get(key) or 0)
        except (TypeError, ValueError, OverflowError):
            value = 0
        if value > 0:
            return value
    return 0


def session_practice_date(package: GamePackage, first: list[dict]) -> str:
    """Use the actual first-answer date when available.

    Package dates describe when a teacher exported/imported a package and may
    be older than the day on which a student actually completes it.
    """

    for attempt in first:
        answer_date = attempt_beijing_date(attempt, "")
        if answer_date:
            return answer_date
    return package.practice_date


def first_attempts_on_date(progress: dict, package: GamePackage, target_date: str) -> list[dict]:
    """Return one initial attempt per question for a Beijing calendar date."""

    attempts = progress.get("attempts")
    if not isinstance(attempts, list):
        return []
    seen: set[str] = set()
    selected = []
    for item in attempts:
        if not isinstance(item, dict) or str(item.get("phase") or "initial") != "initial":
            continue
        if attempt_beijing_date(item, package.practice_date) != target_date:
            continue
        key = str(item.get("question_id") or f"index:{item.get('question_index', '')}")
        if key in seen:
            continue
        seen.add(key)
        selected.append(item)
    return selected


def _student_extra(student: Student) -> dict:
    """Read the extensible student metadata without allowing bad JSON to leak."""

    return parse_json_object(student.extra_json)


def exclude_wrong_question(student: Student, wrong_key: str) -> bool:
    """Persist a teacher's dismissal without changing the immutable attempts."""

    clean_key = str(wrong_key or "").strip()[:180]
    if not clean_key:
        return False
    extra = _student_extra(student)
    stored = extra.get("game_wrong_question_exclusions")
    exclusions = [str(item) for item in stored] if isinstance(stored, list) else []
    if clean_key in exclusions:
        return False
    exclusions.append(clean_key)
    extra["game_wrong_question_exclusions"] = exclusions[-1000:]
    student.extra_json = json.dumps(extra, ensure_ascii=False)
    return True


def _wrong_question_key(package_id: int, attempt: dict) -> str:
    question_id = attempt.get("question_id")
    if question_id not in (None, ""):
        return f"question:{question_id}"
    index = attempt.get("question_index", attempt.get("index", ""))
    return f"package:{package_id}:index:{index}"


def _question_labels(question: dict | None) -> list[str]:
    if not isinstance(question, dict):
        return ["待确认知识点"]
    points = question.get("knowledge_points")
    if not isinstance(points, list):
        points = question.get("knowledgePoints")
    labels = []
    for point in points if isinstance(points, list) else []:
        if isinstance(point, dict):
            label = point.get("path_text") or point.get("path") or point.get("title")
        else:
            label = point
        if label:
            labels.append(str(label))
    return labels or ["待确认知识点"]


def realtime_run_questions(progress: dict | None) -> list[dict]:
    'realtime run questions.'
    state = progress.get("realtime") if isinstance(progress, dict) else None
    if not isinstance(state, dict) or not state.get("enabled"):
        return []
    payloads = state.get("payloads") if isinstance(state.get("payloads"), dict) else {}
    questions: list[dict] = []
    seen: set[str] = set()
    # ``asked`` is the authoritative order.  Any payload that is not listed
    # there (a resumed run, an older snapshot, a partially written state) still
    # belongs to this run and must not disappear from the wrong book.
    ordered_ids = [str(value) for value in (state.get("asked") or [])]
    ordered_ids.extend(str(key) for key in payloads if str(key) not in ordered_ids)
    for question_id in ordered_ids:
        if question_id in seen:
            continue
        payload = payloads.get(str(question_id))
        if isinstance(payload, dict):
            questions.append(payload)
            seen.add(question_id)
    return questions


def _question_map(questions: list) -> tuple[dict[str, dict], dict[int, dict]]:
    by_id = {}
    by_index = {}
    for index, question in enumerate(questions):
        if not isinstance(question, dict):
            continue
        by_index[index] = question
        source_id = question.get("source_question_id")
        if source_id not in (None, ""):
            by_id[str(source_id)] = question
    return by_id, by_index


def _question_for_attempt(attempt: dict, by_id: dict[str, dict], by_index: dict[int, dict]) -> dict | None:
    question_id = attempt.get("question_id")
    if question_id not in (None, ""):
        question = by_id.get(str(question_id))
        if question is not None:
            return question
    try:
        index = int(attempt.get("question_index", attempt.get("index", -1)) or -1)
    except (TypeError, ValueError):
        index = -1
    return by_index.get(index)


def _normalize_wrong_question(question: dict | None, attempt: dict) -> dict:
    question = question if isinstance(question, dict) else {}
    content = (
        question.get("content")
        or question.get("question")
        or question.get("question_text")
        or question.get("text")
        or "题目快照不可用"
    )
    options = question.get("options")
    if not isinstance(options, list):
        options = []
    image_paths = question.get("image_paths")
    if not isinstance(image_paths, list):
        image_paths = []
    explanation = str(question.get("explanation") or "")
    return {
        "source_question_id": question.get("source_question_id") or attempt.get("question_id"),
        "question_index": attempt.get("question_index", attempt.get("index")),
        "content": str(content),
        "options": options,
        "image_paths": [
            str(path) for path in image_paths
            if str(path or "").strip() and str(path) not in explanation
        ],
        "answer": str(question.get("answer") or ""),
        "explanation": str(question.get("explanation") or ""),
        "knowledge_points": _question_labels(question),
        "original_tags": question.get("original_tags") if isinstance(question.get("original_tags"), list) else [],
        "difficulty": str(question.get("difficulty") or ""),
    }


def _add_knowledge_counts(target: dict[str, int], question: dict | None) -> None:
    for label in _question_labels(question):
        target[label] = target.get(label, 0) + 1


def _knowledge_items(values: dict[str, int]) -> list[dict]:
    items = []
    for label, value in sorted(values.items(), key=lambda item: (-item[1], item[0])):
        # Older snapshots could contain a mojibake fallback label. Normalize it
        # at the API boundary so both charts use the same readable bucket.
        if any(marker in str(label) for marker in ("ȷ", "֪", "��")):
            label = "待确认知识点"
        existing = next((item for item in items if item["label"] == label), None)
        if existing:
            existing["value"] += value
        else:
            items.append({"label": label, "value": value})
    return items


def analytics_for_student(db: Session, student: Student, days: int | None = None, practice_date: str | None = None) -> dict:
    # Fetch all completed sessions first. Filtering by package.practice_date
    # would hide a session answered today when its imported package is older.
    sessions = completed_sessions_for_student(db, student)
    target_date = practice_date or beijing_today()
    today_answer_status = current_game_answer_status(db, student, target_date)
    cutoff = None
    if days:
        cutoff = (dt.datetime.now(BEIJING).date() - dt.timedelta(days=days - 1)).isoformat()
    # Keep the earliest initial answer for each question across every round
    # completed on the same Beijing date.
    trend_answers_by_date: dict[str, dict[tuple[int, str], bool]] = {}
    trend_totals_by_date: dict[str, dict[int, int]] = {}
    history_all: dict[str, int] = {}
    history_range: dict[str, int] = {}
    daily: dict[str, int] = {}
    wrong_questions: dict[str, dict] = {}
        # Keep every initial answer so the wrong-book view can distinguish active
        # errors from questions mastered after three consecutive correct first tries.
    initial_history: dict[str, list[dict]] = {}
    question_initial_history: dict[str, list[dict]] = {}
    attempt_sequence = 0
    successful_daily_runs: list[tuple[dt.datetime, int, dict, GamePackage, dict, dict]] = []
    daily_wrong_question_count = None
    excluded = _student_extra(student).get("game_wrong_question_exclusions")
    excluded = {str(item) for item in excluded} if isinstance(excluded, list) else set()
    daily_session_ids: set[int] = set()
    finished_run_count = failed_run_count = 0
    daily_run_count = daily_death_count = 0

    def record_daily_trend(
        attempts: list[dict],
        session_id: int,
        fallback_date: str,
        question_count: int,
    ) -> None:
        attempts_by_date: dict[str, dict[str, dict]] = {}
        if not isinstance(attempts, list):
            return
        for attempt in attempts:
            if not isinstance(attempt, dict) or str(attempt.get("phase") or "initial") != "initial":
                continue
            answered_date = attempt_beijing_date(attempt, fallback_date)
            if not answered_date or (cutoff and answered_date < cutoff):
                continue
            question_key = str(attempt.get("question_id")) if attempt.get("question_id") not in (None, "") else f"index:{attempt.get('question_index', '')}"
            attempts_by_date.setdefault(answered_date, {}).setdefault(question_key, attempt)
        for answered_date, first_by_question in attempts_by_date.items():
            date_answers = trend_answers_by_date.setdefault(answered_date, {})
            for question_key, attempt in first_by_question.items():
                date_answers.setdefault((session_id, question_key), bool(attempt.get("correct")))
            trend_totals_by_date.setdefault(answered_date, {})[session_id] = question_count or len(first_by_question)

    for session, package, payload in sessions:
        questions = questions_for_session(payload, session)
        game_runs = db.query(GameRun).filter_by(session_id=session.id, status="completed").order_by(
            GameRun.run_number.asc(), GameRun.id.asc()
        ).all()
        if game_runs:
            for game_run in game_runs:
                finished_run_count += 1
                progress = parse_json_object(game_run.progress_json)
                # Realtime (BKT) runs serve their own picked questions instead of
                # the package's frozen list, so validate against what was asked.
                run_questions = realtime_run_questions(progress) or questions
                run_by_id, run_by_index = _question_map(run_questions)
                raw_attempts = progress.get("attempts")
                can_reconcile = isinstance(raw_attempts, list) and all(
                    not isinstance(item, dict)
                    or (item.get("client_id") and item.get("choice") is not None)
                    for item in raw_attempts
                )
                if can_reconcile:
                    progress["attempts"] = canonicalize_attempts(raw_attempts, run_questions, game_run.run_id)
                    summary = summarize_run(progress, run_questions, game_run.run_id)
                    if progress.get("timed_out") or summary["lives_remaining"] == 0:
                        effective_outcome = "failure"
                    elif run_questions and summary["ready_to_finish"]:
                        effective_outcome = "success"
                    else:
                        effective_outcome = "unverified"
                else:
                    effective_outcome = game_run.outcome
                if effective_outcome == "failure":
                    failed_run_count += 1
                run_timestamp = game_run.completed_at or game_run.started_at
                run_date = (
                    run_timestamp.replace(tzinfo=dt.timezone.utc).astimezone(BEIJING).date().isoformat()
                    if run_timestamp else ""
                )
                if run_date == target_date:
                    daily_run_count += 1
                    if effective_outcome == "failure":
                        daily_death_count += 1
                first = first_attempts(progress)
                if game_run.completed_at:
                    answered_date = game_run.completed_at.replace(tzinfo=dt.timezone.utc).astimezone(BEIJING).date().isoformat()
                    completed_order = game_run.completed_at
                else:
                    answered_date = session_practice_date(package, first)
                    completed_order = dt.datetime.combine(dt.date.fromisoformat(answered_date), dt.time.min)
                record_daily_trend(progress.get("attempts"), session.id, answered_date, len(run_questions))
                if effective_outcome == "success" and answered_date == target_date:
                    successful_daily_runs.append((completed_order, session.id, progress, package, run_by_id, run_by_index))
                for attempt in first:
                    answer_date = attempt_beijing_date(attempt, answered_date)
                    question = _question_for_attempt(attempt, run_by_id, run_by_index)
                    wrong_key = _wrong_question_key(package.id, attempt)
                    initial_history.setdefault(wrong_key, []).append({
                        "correct": bool(attempt.get("correct")),
                        "date": answer_date,
                        "sequence": attempt_sequence,
                        "question": _normalize_wrong_question(question, attempt),
                    })
                    source_id = attempt.get("question_id") or (question or {}).get("source_question_id")
                    if source_id not in (None, ""):
                        question_initial_history.setdefault(str(source_id), []).append({
                            "correct": bool(attempt.get("correct")),
                            "date": answer_date,
                            "sequence": attempt_sequence,
                            "wrong_key": wrong_key,
                        })
                    attempt_sequence += 1
                    if bool(attempt.get("correct")):
                        continue
                    _add_knowledge_counts(history_all, question)
                    if not cutoff or answer_date >= cutoff:
                        _add_knowledge_counts(history_range, question)
                    if wrong_key in excluded:
                        continue
                    entry = wrong_questions.setdefault(wrong_key, {
                        "wrong_key": wrong_key,
                        "question": _normalize_wrong_question(question, attempt),
                        "wrong_count": 0,
                        "wrong_dates": [],
                        "last_wrong_at": 0,
                    })
                    entry["wrong_count"] += 1
                    # Keep the exact latest-answer instant so the wrong book can
                    # order same-day mistakes by time, not by question id.
                    entry["last_wrong_at"] = max(
                        int(entry.get("last_wrong_at") or 0), attempt_timestamp_ms(attempt),
                    )
                    if answer_date not in entry["wrong_dates"]:
                        entry["wrong_dates"].append(answer_date)
            continue

        # Preserve the historical view for sessions created before round rows existed.
        progress = session_progress(session)
        first = first_attempts(progress)
        answered_date = session_practice_date(package, first)
        # A realtime session can exist without round rows (imported from an older
        # export or synced before ``game_runs`` was introduced).  Its answers
        # still belong to the realtime picks, not to the package snapshot.
        run_questions = realtime_run_questions(progress) or questions
        run_by_id, run_by_index = _question_map(run_questions)
        record_daily_trend(progress.get("attempts"), session.id, answered_date, len(run_questions))
        finished_run_count += 1
        if str(progress.get("outcome") or "") == "failure":
            failed_run_count += 1
        legacy_run_date = (
            session.updated_at.replace(tzinfo=dt.timezone.utc).astimezone(BEIJING).date().isoformat()
            if session.updated_at else answered_date
        )
        if legacy_run_date == target_date:
            daily_run_count += 1
            if str(progress.get("outcome") or "") == "failure":
                daily_death_count += 1
        for attempt in first:
            answer_date = attempt_beijing_date(attempt, package.practice_date)
            question = _question_for_attempt(attempt, run_by_id, run_by_index)
            wrong_key = _wrong_question_key(package.id, attempt)
            initial_history.setdefault(wrong_key, []).append({
                "correct": bool(attempt.get("correct")),
                "date": answer_date,
                "sequence": attempt_sequence,
                "question": _normalize_wrong_question(question, attempt),
            })
            source_id = attempt.get("question_id") or (question or {}).get("source_question_id")
            if source_id not in (None, ""):
                question_initial_history.setdefault(str(source_id), []).append({
                    "correct": bool(attempt.get("correct")),
                    "date": answer_date,
                    "sequence": attempt_sequence,
                    "wrong_key": wrong_key,
                })
            attempt_sequence += 1
            if bool(attempt.get("correct")):
                continue
            if answer_date == target_date:
                _add_knowledge_counts(daily, question)
                daily_session_ids.add(session.id)
            _add_knowledge_counts(history_all, question)
            if not cutoff or answer_date >= cutoff:
                _add_knowledge_counts(history_range, question)
            if wrong_key in excluded:
                continue
            entry = wrong_questions.setdefault(wrong_key, {
                "wrong_key": wrong_key,
                "question": _normalize_wrong_question(question, attempt),
                "wrong_count": 0,
                "wrong_dates": [],
                "last_wrong_at": 0,
            })
            entry["wrong_count"] += 1
            entry["last_wrong_at"] = max(
                int(entry.get("last_wrong_at") or 0), attempt_timestamp_ms(attempt),
            )
            if answer_date not in entry["wrong_dates"]:
                entry["wrong_dates"].append(answer_date)

    if successful_daily_runs:
        daily.clear()
        daily_session_ids.clear()
        _, latest_session_id, latest_progress, latest_package, latest_by_id, latest_by_index = max(
            successful_daily_runs, key=lambda item: (item[0], item[1])
        )
        latest_attempts = first_attempts(latest_progress)
        daily_wrong_question_count = sum(1 for attempt in latest_attempts if not bool(attempt.get("correct")))
        for attempt in latest_attempts:
            if bool(attempt.get("correct")):
                continue
            _add_knowledge_counts(daily, _question_for_attempt(attempt, latest_by_id, latest_by_index))
        if daily:
            daily_session_ids.add(latest_session_id)
    elif finished_run_count:
        daily.clear()
        daily_session_ids.clear()

    trend = []
    for date, first_answers in sorted(trend_answers_by_date.items()):
        correct = sum(first_answers.values())
        total = sum(trend_totals_by_date.get(date, {}).values())
        if not total:
            continue
        trend.append({
            "date": date,
            "correct": correct,
            "total": total,
            "rate": round(correct / total * 100, 1),
        })
    wrong_items = []
    for item in wrong_questions.values():
        dates = sorted(item["wrong_dates"])
        item["first_wrong_date"] = dates[0] if dates else ""
        item["last_wrong_date"] = dates[-1] if dates else ""
        item.pop("wrong_dates", None)
        wrong_items.append(item)
    def wrong_recency_key(item: dict) -> tuple[int, str, str]:
        return (
            int(item.get("last_wrong_at") or 0),
            str(item.get("last_wrong_date") or ""),
            str(item.get("wrong_key") or ""),
        )

    # 最新错题在最前；同一天按真实作答毫秒时间，而不是按题号/题号字符串。
    wrong_items.sort(key=wrong_recency_key, reverse=True)
    mastered_items = []
    mastered_keys = set()
    for history in question_initial_history.values():
        ordered = sorted(history, key=lambda item: (item.get("date", ""), item.get("sequence", 0)))
        wrong_keys = {item["wrong_key"] for item in ordered if item.get("wrong_key") not in excluded}
        if len(ordered) < 3 or not wrong_keys or not any(not bool(item.get("correct")) for item in ordered):
            continue
        if not all(bool(item.get("correct")) for item in ordered[-3:]):
            continue
        for wrong_key in wrong_keys:
            source = wrong_questions.get(wrong_key)
            if not source:
                continue
            mastered = dict(source)
            mastered["mastered_at"] = ordered[-1].get("date", "")
            mastered["last_three_initial_correct"] = True
            mastered_items.append(mastered)
            mastered_keys.add(wrong_key)
    if mastered_keys:
        wrong_items = [item for item in wrong_items if item.get("wrong_key") not in mastered_keys]
    yesterday_date = (dt.date.fromisoformat(target_date) - dt.timedelta(days=1)).isoformat()
    wrong_today = [item for item in wrong_items if item.get("last_wrong_date") == target_date]
    wrong_yesterday = [item for item in wrong_items if item.get("last_wrong_date") == yesterday_date]
    wrong_earlier = [item for item in wrong_items if item.get("last_wrong_date") not in {target_date, yesterday_date}]
    for bucket in (wrong_today, wrong_yesterday, wrong_earlier):
        bucket.sort(key=wrong_recency_key, reverse=True)
    mastered_items.sort(
        key=lambda item: (str(item.get("mastered_at") or ""), str(item.get("wrong_key") or "")),
        reverse=True,
    )
    daily_items = _knowledge_items(daily)
    history_all_items = _knowledge_items(history_all)
    history_range_items = _knowledge_items(history_range)
    return {
        "student_id": student.id,
        "student_name": student.name,
        "days": days,
        "pie_date": target_date,
        "today_answer_status": today_answer_status,
        # ``pie`` and the other legacy fields remain the daily view for older
        # clients. New clients use the explicit history/daily fields below.
        "pie": daily_items,
        "knowledge_distribution": daily_items,
        "knowledge_error_counts": daily_items,
        "historical_knowledge_error_counts": history_all_items,
        "historical_knowledge_error_counts_range": history_range_items,
        "historical_knowledge_error_counts_all": history_all_items,
        "daily_knowledge_error_counts": daily_items,
        "historical_knowledge_distribution": history_all_items,
        "historical_knowledge_distribution_range": history_range_items,
        "historical_knowledge_distribution_all": history_all_items,
        "daily_knowledge_distribution": daily_items,
        "daily_wrong_question_count": daily_wrong_question_count,
        "trend": trend,
        "daily_sessions": len(daily_session_ids),
        "completed_sessions": len(sessions),
        "completed_runs": finished_run_count,
        "failed_runs": failed_run_count,
        "daily_completed_runs": daily_run_count,
        "daily_failed_runs": daily_death_count,
        "yesterday_activity": yesterday_activity_for_student(db, student),
        "wrong_questions": wrong_items,
        "wrong_question_count": len(wrong_items),
        "wrong_questions_today": wrong_today,
        "wrong_questions_yesterday": wrong_yesterday,
        "wrong_questions_earlier": wrong_earlier,
        "mastered_questions": mastered_items,
        "mastered_question_count": len(mastered_items),
        "wrong_question_groups": {
            "today": wrong_today,
            "yesterday": wrong_yesterday,
            "earlier": wrong_earlier,
            "mastered": mastered_items,
        },
    }
