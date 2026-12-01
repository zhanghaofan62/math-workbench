"""Pure helpers for confirmed answer submissions and v3 feedback."""

from __future__ import annotations

from collections.abc import Mapping


FEEDBACK_NUMBERS = (
    "currentHp",
    "maxHp",
    "rawDamage",
    "damage",
    "armorDamage",
    "healthDamage",
    "armorOverflowWasted",
    "chestEnergyGained",
    "chestEnergy",
    "counterDamageDealt",
    "healingAmount",
    "shieldRemaining",
    "correctAnswersTowardHealing",
    "answerCombo",
    "soulDamage",
    "soulLayersRemaining",
)


def normalize_answer_feedback(raw: Mapping | None, *, contract_version: int | None = None) -> dict | None:
    """Normalize cloud-confirmed feedback without deriving game outcomes."""
    if not isinstance(raw, Mapping):
        return None
    feedback = dict(raw)
    version = _contract_version(raw, contract_version)
    for field in ("questionId", "correctAnswer", "answeredAt"):
        snake = _snake_case(field)
        if field not in raw and snake in raw:
            feedback[field] = raw[snake]
    for field in FEEDBACK_NUMBERS:
        if field in {"shieldRemaining", "counterDamageDealt", "healingAmount", "correctAnswersTowardHealing"} and version < 5:
            continue
        snake = _snake_case(field)
        if field in raw or snake in raw:
            feedback[field] = _nonnegative_number(raw.get(field, raw.get(snake)))
    critical = raw.get("criticalHit", raw.get("critical_hit"))
    feedback["criticalHit"] = critical if type(critical) is bool else False
    if version >= 7:
        events = raw.get("skillEvents", raw.get("skill_events"))
        feedback["skillEvents"] = _normalize_skill_events(events)
        switch = raw.get("weaponSwitch", raw.get("weapon_switch"))
        feedback["weaponSwitch"] = dict(switch) if isinstance(switch, Mapping) else None
        for field in ("answerCombo", "soulDamage", "soulLayersRemaining"):
            snake = _snake_case(field)
            feedback[field] = _nonnegative_integer(raw.get(field, raw.get(snake)))
        for field in ("currentWeaponId",):
            snake = _snake_case(field)
            value = raw.get(field, raw.get(snake))
            feedback[field] = value if isinstance(value, str) and value else None
        feedback["questionPoolExhaustedReport"] = raw.get(
            "questionPoolExhaustedReport", raw.get("question_pool_exhausted_report")
        )
    for field in ("correctAnswersTowardHealing",):
        snake = _snake_case(field)
        if version >= 5:
            feedback[field] = _nonnegative_integer(raw.get(field, raw.get(snake)))
    for field in ("assetConfigRevision", "runStartAssetConfigRevision"):
        snake = _snake_case(field)
        if version >= 5:
            feedback[field] = _nonnegative_integer(raw.get(field, raw.get(snake)))
    for field in ("currentHp", "maxHp", "shieldRemaining", "counterDamageDealt", "healingAmount"):
        snake = _snake_case(field)
        if version >= 5 and field not in feedback and snake not in raw:
            feedback[field] = 0
    player_hit = raw.get("playerHit", raw.get("player_hit"))
    if version >= 5:
        if isinstance(player_hit, Mapping):
            hit = dict(player_hit)
            for field in ("baseDamage", "shieldDamage", "shieldRemaining", "damageReductionRate", "damageReductionAmount", "healthDamage", "currentHp", "maxHp"):
                snake = _snake_case(field)
                if field in hit or snake in hit:
                    hit[field] = _nonnegative_number(hit.get(field, hit.get(snake)))
            dodge = hit.get("dodgeTriggered", hit.get("dodge_triggered"))
            hit["dodgeTriggered"] = dodge if type(dodge) is bool else False
            feedback["playerHit"] = hit
        else:
            feedback["playerHit"] = None
    counter = raw.get("counterTriggered", raw.get("counter_triggered"))
    if version >= 5 and type(counter) is bool:
        feedback["counterTriggered"] = counter
    return feedback


def normalize_submission_result(raw: Mapping | None) -> dict | None:
    """Enforce the contract distinction between pending and confirmed answers."""
    if not isinstance(raw, Mapping):
        return None
    status = raw.get("syncStatus", raw.get("sync_status"))
    if status not in ("pending", "confirmed"):
        return None
    check_in = raw.get("checkIn", raw.get("check_in"))
    battle = raw.get("battle")
    contract_version = _snapshot_contract_version(check_in)
    if contract_version is None:
        contract_version = _snapshot_contract_version(battle)
    feedback_raw = raw.get("feedback")
    result = {
        "runId": str(raw.get("runId") or raw.get("run_id") or ""),
        "attemptId": raw.get("attemptId", raw.get("attempt_id")),
        "clientRequestId": str(raw.get("clientRequestId") or raw.get("client_request_id") or ""),
        "feedback": normalize_answer_feedback(feedback_raw, contract_version=contract_version),
        "syncStatus": status,
        "nextQuestion": raw.get("nextQuestion", raw.get("next_question")),
        "checkIn": check_in,
        "battle": battle,
        "resources": raw.get("resources"),
    }
    if status == "pending":
        result.update({
            "attemptId": None,
            "feedback": None,
            "nextQuestion": None,
            "checkIn": None,
            "battle": None,
            "resources": None,
        })
        return result
    if not result["attemptId"] or result["feedback"] is None:
        return None
    return result


def apply_confirmed_submission(answering_state: dict, raw: Mapping | None) -> bool:
    """Update only answering-owned projection fields from a valid confirmation."""
    result = normalize_submission_result(raw)
    if result is None:
        return False
    answering_state["submitting"] = False
    if result["syncStatus"] == "pending":
        answering_state["submitting"] = True
        return True
    answering_state["lastFeedback"] = result["feedback"]
    snapshot = result["checkIn"] or result["battle"]
    if isinstance(snapshot, Mapping) and snapshot.get("phase") in ("initial", "review", "finished"):
        phase = snapshot["phase"]
        if phase == "review" and not _review_phase_is_unlocked(snapshot):
            # Review starts only after the enemy is defeated. currentHp is the
            # player's HP and must never decide this transition.
            phase = "initial"
        answering_state["phase"] = phase
    if result["feedback"].get("correct") is False:
        question_id = result["feedback"].get("questionId")
        if isinstance(question_id, str) and question_id:
            wrong = answering_state.setdefault("wrongQuestionIds", [])
            if question_id not in wrong:
                wrong.append(question_id)
    elif result["feedback"].get("correct") is True:
        question_id = result["feedback"].get("questionId")
        if isinstance(question_id, str) and question_id:
            answering_state["wrongQuestionIds"] = [
                item for item in answering_state.get("wrongQuestionIds", []) if item != question_id
            ]
    return True


def _nonnegative_number(value: object) -> int | float:
    if isinstance(value, bool):
        return 0
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0
    if number < 0 or number != number or number in (float("inf"), float("-inf")):
        return 0
    return int(number) if number.is_integer() else round(number, 2)


def _review_phase_is_unlocked(snapshot: Mapping) -> bool:
    """Allow v3 review only when the confirmed enemy HP reaches zero."""
    version = snapshot.get("contractVersion", snapshot.get("contract_version", 2))
    try:
        is_v3 = int(version) >= 3
    except (TypeError, ValueError, OverflowError):
        is_v3 = False
    if not is_v3:
        return True
    enemy_hp = snapshot.get("enemyHp", snapshot.get("enemy_hp"))
    if enemy_hp is not None:
        try:
            hp = float(enemy_hp)
        except (TypeError, ValueError, OverflowError):
            return False
        return hp == 0 and hp == hp and hp not in (float("inf"), float("-inf"))
    return False


def _snake_case(value: str) -> str:
    return "".join(f"_{char.lower()}" if char.isupper() else char for char in value)


def _contract_version(raw: Mapping, fallback: int | None = None) -> int:
    explicit = raw.get("contractVersion")
    if explicit is None:
        explicit = raw.get("contract_version")
    if explicit is None:
        explicit = fallback
    if explicit is not None:
        return _nonnegative_integer(explicit, 2)
    v5_fields = {
        "playerHit", "player_hit", "shieldRemaining", "shield_remaining",
        "counterDamageDealt", "counter_damage_dealt", "healingAmount", "healing_amount",
        "correctAnswersTowardHealing", "correct_answers_toward_healing",
        "assetConfigRevision", "asset_config_revision",
        "runStartAssetConfigRevision", "run_start_asset_config_revision",
    }
    v7_fields = {"skillEvents", "skill_events", "soulDamage", "soul_damage", "answerCombo", "answer_combo"}
    if any(field in raw for field in v7_fields):
        return 7
    return 5 if any(field in raw for field in v5_fields) else 2


def _normalize_skill_events(raw: object) -> list[dict]:
    if not isinstance(raw, list):
        return []
    events = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        actual = item.get("actualValue", item.get("actual_value"))
        events.append({
            "skillId": str(item.get("skillId", item.get("skill_id")) or ""),
            "displayName": str(item.get("displayName", item.get("display_name")) or ""),
            "effectText": str(item.get("effectText", item.get("effect_text")) or ""),
            "actualValue": _nonnegative_number(actual),
        })
    return events


def _snapshot_contract_version(raw: object) -> int | None:
    if not isinstance(raw, Mapping):
        return None
    run = raw.get("activeRun", raw.get("active_run"))
    source = run if isinstance(run, Mapping) else raw
    value = source.get("contractVersion", source.get("contract_version"))
    return _nonnegative_integer(value, 2) if value is not None else None


def _nonnegative_integer(value: object, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if number < 0 or not number.is_integer() or number != number or number in (float("inf"), float("-inf")):
        return default
    return int(number)
