"""Pure policy for an isolated, snapshot-bound XKW BKT epoch.

This module deliberately has no database or scheduler side effects. Adapters
must supply facts frozen at publication and response time; missing evidence is
rejected rather than reconstructed from today's mutable question labels.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class Epoch:
    epoch_id: str
    starts_at_ms: int
    model_version: str


@dataclass(frozen=True)
class FrozenQuestion:
    epoch_id: str
    assignment_id: str
    question_id: int
    point_id: str
    label_revision: str
    student_uuid: str
    question_instance_id: str


@dataclass(frozen=True)
class Response:
    source: str
    run_id: str
    response_id: str
    student_uuid: str
    question_id: int
    answered_at_ms: int
    phase: str
    correct: bool
    action: str
    timed_out: bool | None
    system_answered: bool | None
    reported: bool | None
    question_instance_id: str


@dataclass(frozen=True)
class Decision:
    eligible: bool
    reason: str
    event_key: tuple[str, str, str, str] | None = None


def evaluate_response(epoch: Epoch, frozen: FrozenQuestion, response: Response) -> Decision:
    """Accept only genuine initial online answers bound to a new-epoch snapshot.

    The caller is responsible for proving the snapshot originated in the run's
    immutable assignment, and for resolving the current student to a UUID. False
    flags must be explicitly known, not inferred from absent legacy fields.
    """
    if not isinstance(epoch, Epoch) or not isinstance(frozen, FrozenQuestion) or not isinstance(response, Response):
        return Decision(False, "invalid_evidence")
    def valid_text(value):
        return type(value) is str and bool(value) and value == value.strip()
    if (not valid_text(epoch.epoch_id) or not valid_text(epoch.model_version)
            or type(epoch.starts_at_ms) is not int or epoch.starts_at_ms <= 0):
        return Decision(False, "invalid_epoch")
    if type(response.source) is not str or response.source not in {"game", "fixed_dungeon"}:
        return Decision(False, "unsupported_source")
    if not all(valid_text(v) for v in (response.run_id, response.response_id, response.question_instance_id, frozen.assignment_id)):
        return Decision(False, "missing_stable_identity")
    if not valid_text(frozen.student_uuid) or not valid_text(response.student_uuid) or frozen.student_uuid != response.student_uuid:
        return Decision(False, "student_mismatch")
    if frozen.epoch_id != epoch.epoch_id:
        return Decision(False, "snapshot_epoch_mismatch")
    if (type(response.question_id) is not int or type(frozen.question_id) is not int
            or response.question_id <= 0 or frozen.question_id != response.question_id):
        return Decision(False, "question_mismatch")
    if not frozen.question_instance_id or frozen.question_instance_id != response.question_instance_id:
        return Decision(False, "instance_mismatch")
    if not valid_text(frozen.point_id) or not frozen.point_id.startswith("kp-") or len(frozen.point_id) <= 3 or not valid_text(frozen.label_revision):
        return Decision(False, "missing_point_snapshot")
    if type(response.answered_at_ms) is not int or response.answered_at_ms <= 0:
        return Decision(False, "invalid_answer_time")
    if response.answered_at_ms < epoch.starts_at_ms:
        return Decision(False, "before_epoch")
    if response.phase != "initial":
        return Decision(False, "non_initial")
    if response.action != "student_answer":
        return Decision(False, "non_student_action")
    if response.timed_out is not False or response.system_answered is not False or response.reported is not False:
        return Decision(False, "non_genuine_or_unknown")
    if type(response.correct) is not bool:
        return Decision(False, "invalid_result")
    return Decision(True, "eligible", (epoch.epoch_id, response.source, response.run_id, response.response_id))


@dataclass(frozen=True)
class Parameters:
    prior: float = 0.30
    learns: float = 0.12
    guesses: float = 0.20
    slips: float = 0.10
    forgets: float = 0.0


def update_probability(prior: float, correct: bool, params: Parameters = Parameters()) -> float:
    """Match existing BKT update while rejecting malformed evidence/parameters."""
    if not isinstance(params, Parameters):
        raise ValueError("BKT parameters required")
    values = (prior, params.prior, params.learns, params.guesses, params.slips, params.forgets)
    if any(type(v) not in (int, float) or not isfinite(v) or not 0 <= v <= 1 for v in values):
        raise ValueError("probabilities must be finite and between 0 and 1")
    if type(correct) is not bool:
        raise ValueError("correct must be bool")
    guess = min(0.999, max(0.001, params.guesses))
    slip = min(0.999, max(0.001, params.slips))
    numerator = prior * (1.0 - slip if correct else slip)
    denominator = numerator + (1.0 - prior) * (guess if correct else 1.0 - guess)
    posterior = numerator / denominator if denominator else prior
    return (posterior + (1.0 - posterior) * params.learns) * (1.0 - params.forgets)
