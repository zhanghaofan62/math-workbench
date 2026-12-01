"""Cloud-owned option order for one answerable question occurrence."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import uuid

from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from mathbank.database import GameQuestionPresentation


QUESTION_PRESENTATION_VERSION = 1
LETTERS = "ABCD"
_ANSWER_REFERENCE = re.compile(
    r"(?P<prefix>(?:答案(?:是|为)?|故选|应选|选择|选)\s*(?:[:：=]\s*)?(?:\$|\\\(|\\\[)?\s*(?:\\(?:text|mathrm)\s*\{\s*)?)"
    r"(?P<letter>[A-D])(?![A-Z])(?P<suffix>\s*\}?(?:\$|\\\)|\\\])?)",
    re.IGNORECASE,
)
_LEADING_ANSWER = re.compile(
    r"^(?P<prefix>[ \t]*(?:\$|\\\(|\\\[)?[ \t]*)"
    r"(?P<letter>[A-D])(?P<suffix>[ \t]*(?:\$|\\\)|\\\])?[ \t]*(?:[.、:：)）][ \t]*)?(?:\r?\n|$))",
    re.IGNORECASE,
)
_ORDER_REFERENCES = re.compile(
    r"(?:以上(?:选项)?(?:都|均|全部)|(?:选项|答案(?:是|为)?|故选|应选|选择|选)\s*(?:[:：=]\s*)?(?:\$|\\\(|\\\[)?\s*(?:\\(?:text|mathrm)\s*\{\s*)?[A-D](?![A-Z])\s*\}?(?:\$|\\\)|\\\])?|"
    r"(?:answer|choice|option)\s*(?:is\s*)?[A-D]\b|"
    r"(?<![A-Z])[A-D]\s*(?:和|与|及|、|,|并|或)\s*[A-D](?:都|均)?\s*(?:正确|错误|不正确|符合题意)|"
    r"[A-D]\s*(?:项|选项))",
    re.IGNORECASE,
)


def _text(value: object) -> str:
    return str(value or "")


def _option_text(option: object) -> str:
    if isinstance(option, dict):
        return " ".join(_text(option.get(key)) for key in ("text", "content", "latex"))
    return _text(option)


def source_question_id(question: dict, fallback: object = "") -> str:
    return str(
        question.get("sourceQuestionId") or question.get("source_question_id")
        or question.get("questionId") or question.get("id") or fallback or ""
    ).strip()


def _question_material(question: dict) -> tuple[str, str]:
    options = question.get("options") if isinstance(question.get("options"), list) else []
    material = {
        "stem": question.get("stem", question.get("content", "")),
        "latex": question.get("latex"),
        "options": options,
        "explanation": question.get("explanation", ""),
    }
    canonical = json.dumps(material, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest(), canonical


def is_shuffle_eligible(question: dict) -> bool:
    question_type = str(question.get("question_type") or question.get("type") or "single_choice")
    options = question.get("options")
    if question_type != "single_choice" or not isinstance(options, list) or len(options) != 4:
        return False
    if question.get("image_paths") or question.get("imagePaths") or question.get("imageAssets"):
        return False
    explanation = _text(question.get("explanation"))
    source_answer = _text(question.get("answer")).strip().upper()[:1]
    if source_answer not in LETTERS:
        return False
    stem_and_options = " ".join([
        _text(question.get("content", question.get("stem", ""))),
        *(_option_text(option) for option in options),
    ])
    if "![" in stem_and_options or _ORDER_REFERENCES.search(stem_and_options):
        return False
    if "![" in explanation:
        return False

    # Answer-key labels in an explanation can be remapped for this presentation.
    # Other letter references remain order-dependent and keep the item fixed.
    answer_refs = list(_ANSWER_REFERENCE.finditer(explanation))
    leading = _LEADING_ANSWER.match(explanation)
    if any(match.group("letter").upper() != source_answer for match in answer_refs):
        return False
    if leading and leading.group("letter").upper() != source_answer:
        return False
    remainder = _ANSWER_REFERENCE.sub("", explanation)
    if leading:
        remainder = _LEADING_ANSWER.sub("", remainder, count=1)
    if _ORDER_REFERENCES.search(remainder):
        return False
    return all(_option_text(option).strip() for option in options)


def daily_shuffle_enabled() -> bool:
    """Daily check-in shuffle stays opt-in until the rollout is approved.

    The formal plan keeps the switch closed; only an explicit deployment
    environment value may turn it on for new daily runs.
    """
    value = str(os.environ.get("MATHBANK_QUESTION_PRESENTATION_DAILY", "")).strip().lower()
    return value in {"1", "true", "yes", "on"}


def rollout_enabled_for_dungeon(dungeon_id: object, configured_ids: object) -> bool:
    """Opt a local/test process into option shuffling for selected dungeons only."""
    target = str(dungeon_id or "").strip()
    if not target:
        return False
    if isinstance(configured_ids, str):
        allowed = {item.strip() for item in configured_ids.split(",") if item.strip()}
    elif isinstance(configured_ids, (list, tuple, set)):
        allowed = {str(item).strip() for item in configured_ids if str(item).strip()}
    else:
        allowed = set()
    return target in allowed


def get_or_create_presentation(
    db: Session,
    *,
    student_id: int,
    run_id: str,
    run_type: str,
    question: dict,
    phase: str,
    occurrence: int,
    question_id: str | None = None,
) -> GameQuestionPresentation | None:
    """Return the stable instance for this run occurrence, creating it once."""
    if not is_shuffle_eligible(question):
        return None
    stable_id = str(question_id or source_question_id(question)).strip()
    if not stable_id:
        return None
    content_version, _ = _question_material(question)
    occurrence = max(1, int(occurrence or 1))
    filters = {
        "run_id": str(run_id), "question_id": stable_id,
        "phase": str(phase), "occurrence": occurrence,
    }
    existing = db.query(GameQuestionPresentation).filter_by(**filters).first()
    if existing is not None:
        if existing.student_id != int(student_id) or existing.content_version != content_version:
            return None
        return existing

    last = db.query(GameQuestionPresentation).filter_by(
        student_id=int(student_id), source_key=stable_id, content_version=content_version,
    ).order_by(GameQuestionPresentation.created_at.desc(), GameQuestionPresentation.id.desc()).first()
    previous_order = None
    if last is not None:
        try:
            previous_order = json.loads(last.display_order_json)
        except (TypeError, ValueError):
            previous_order = None
    order = list(range(4))
    rng = secrets.SystemRandom()
    rng.shuffle(order)
    if isinstance(previous_order, list) and len(previous_order) == 4:
        while order == previous_order:
            rng.shuffle(order)
    instance_id = str(uuid.uuid4())
    statement = sqlite_insert(GameQuestionPresentation.__table__).values(
        question_instance_id=instance_id,
        student_id=int(student_id),
        run_id=str(run_id),
        run_type=str(run_type),
        question_id=stable_id,
        source_key=stable_id,
        content_version=content_version,
        phase=str(phase),
        occurrence=occurrence,
        display_order_json=json.dumps(order),
    ).on_conflict_do_nothing(index_elements=["run_id", "question_id", "phase", "occurrence"])
    db.execute(statement)
    db.flush()
    result = db.query(GameQuestionPresentation).filter_by(**filters).first()
    if result is None or result.student_id != int(student_id) or result.content_version != content_version:
        return None
    return result


def display_options(options: list, presentation: GameQuestionPresentation | None) -> list:
    if presentation is None:
        return [dict(item) if isinstance(item, dict) else item for item in options]
    try:
        order = json.loads(presentation.display_order_json)
    except (TypeError, ValueError):
        return [dict(item) if isinstance(item, dict) else item for item in options]
    if not isinstance(order, list) or sorted(order) != list(range(4)) or len(options) != 4:
        return [dict(item) if isinstance(item, dict) else item for item in options]
    displayed = []
    for display_index, source_index in enumerate(order):
        option = options[source_index]
        if isinstance(option, dict):
            value = dict(option)
            value["key"] = LETTERS[display_index]
        else:
            value = {"key": LETTERS[display_index], "text": _text(option)}
        displayed.append(value)
    return displayed


def canonical_choice(presentation: GameQuestionPresentation | None, displayed_letter: str) -> str:
    letter = str(displayed_letter or "").strip().upper()
    if presentation is None:
        return letter
    try:
        order = json.loads(presentation.display_order_json)
        display_index = LETTERS.index(letter)
        source_index = int(order[display_index])
    except (TypeError, ValueError, IndexError, KeyError):
        return ""
    return LETTERS[source_index] if 0 <= source_index < len(LETTERS) else ""


def displayed_correct_answer(presentation: GameQuestionPresentation | None, source_answer: object) -> str:
    answer = str(source_answer or "").strip().upper()[:1]
    if presentation is None:
        return answer
    try:
        source_index = LETTERS.index(answer)
        order = json.loads(presentation.display_order_json)
        return LETTERS[order.index(source_index)]
    except (ValueError, TypeError, IndexError):
        return answer


def displayed_explanation(
    presentation: GameQuestionPresentation | None,
    source_answer: object,
    explanation: object,
) -> str:
    text = _text(explanation)
    if presentation is None:
        return text
    display_answer = displayed_correct_answer(presentation, source_answer)
    source = str(source_answer or "").strip().upper()[:1]
    if source not in LETTERS or display_answer not in LETTERS:
        return text

    def replace_answer(match: re.Match) -> str:
        if match.group("letter").upper() != source:
            return match.group(0)
        return f"{match.group('prefix')}{display_answer}{match.group('suffix')}"

    text = _ANSWER_REFERENCE.sub(replace_answer, text)
    leading = _LEADING_ANSWER.match(text)
    if leading and leading.group("letter").upper() == source:
        start, end = leading.span("letter")
        text = f"{text[:start]}{display_answer}{text[end:]}"
    return text


def presentation_fields(presentation: GameQuestionPresentation | None) -> dict:
    if presentation is None:
        return {}
    return {
        "questionPresentationVersion": QUESTION_PRESENTATION_VERSION,
        "questionInstanceId": presentation.question_instance_id,
    }
