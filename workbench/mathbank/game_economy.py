"""Server-owned challenge settlement and the student's game-only wallet."""

from __future__ import annotations

import json
import re

from sqlalchemy.orm import Session

from mathbank.database import (
    GameDiamondTransaction,
    GameRun,
    GameSession,
    GameWallet,
    GamePackage,
    Student,
)
from mathbank.game_monsters import daily_monster_for_date, monster_by_id, resolve_damage, split_durability


MAX_LIVES = 5
MAX_REVIEW_WRONG_ANSWERS = 3
DAILY_CHECKIN_ENEMY_DURABILITY = 100
DAILY_CHECKIN_ATTACK_POWER = 10


def _question_index(value) -> int | None:
    try:
        index = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return index if index >= 0 else None


def _choice_letter(value) -> str:
    if isinstance(value, bool):
        return ""
    if isinstance(value, int) or (isinstance(value, str) and value.strip().isdigit()):
        index = int(value)
        return chr(65 + index) if 0 <= index < 26 else ""
    match = re.match(r"\s*([A-F])(?:\b|[.、)）])", str(value or "").upper())
    return match.group(1) if match else ""


def _answer_letter(value) -> str:
    match = re.search(r"(?:^|[^A-Z])([A-F])(?:$|[^A-Z])", str(value or "").upper())
    return match.group(1) if match else ""


def canonicalize_attempts(attempts: list, questions: list[dict], active_run_id: str) -> list[dict]:
    """Validate attempts against the assigned snapshot using stable question IDs."""

    normalized = []
    seen = set()
    run_states = {}
    question_indexes_by_id = {}
    for index, question in enumerate(questions):
        if not isinstance(question, dict):
            continue
        for identifier in (question.get("source_question_id"), question.get("id")):
            if identifier not in (None, ""):
                question_indexes_by_id.setdefault(str(identifier), index)
    for item in attempts:
        if not isinstance(item, dict):
            continue
        question_index = _question_index(item.get("question_index", item.get("index")))
        raw_question_id = str(item.get("question_id") or "").strip()
        if raw_question_id:
            question_index = question_indexes_by_id.get(raw_question_id)
            if question_index is None:
                continue
        elif question_index is None or question_index >= len(questions):
            continue
        phase = str(item.get("phase") or "initial").strip().lower()
        if phase not in {"initial", "review"}:
            continue
        run_id = str(item.get("run_id") or active_run_id).strip()[:120]
        client_id = str(item.get("client_id") or "").strip()[:120]
        if not client_id:
            continue
        dedupe_key = (run_id, client_id)
        if dedupe_key in seen:
            continue
        choice = _choice_letter(item.get("choice"))
        answer = _answer_letter(questions[question_index].get("answer"))
        if not choice or not answer:
            continue
        state = run_states.setdefault(run_id, {
            "initial_answered": set(),
            "initial_wrong": set(),
            "review_wrong_counts": {},
            "mastered": set(),
        })
        if phase == "initial":
            if question_index in state["initial_answered"]:
                continue
            state["initial_answered"].add(question_index)
            if choice != answer:
                state["initial_wrong"].add(question_index)
        else:
            if question_index not in state["initial_wrong"] or question_index in state["mastered"]:
                continue
            if state["review_wrong_counts"].get(question_index, 0) >= MAX_REVIEW_WRONG_ANSWERS:
                continue
            if choice == answer:
                state["mastered"].add(question_index)
            else:
                counts = state["review_wrong_counts"]
                counts[question_index] = counts.get(question_index, 0) + 1
        seen.add(dedupe_key)
        clean = dict(item)
        clean.update({
            "question_index": question_index,
            "question_id": questions[question_index].get("source_question_id", item.get("question_id")),
            "phase": phase,
            "run_id": run_id,
            "choice": choice,
            "correct": choice == answer,
        })
        normalized.append(clean)
    return normalized


def summarize_run(progress: dict, questions: list[dict], run_id: str) -> dict:
    attempts = [item for item in progress.get("attempts", []) if item.get("run_id") == run_id]
    initial = {}
    review_wrong = {}
    mastered = set()
    wrong_counts = {}
    for item in attempts:
        index = _question_index(item.get("question_index"))
        if index is None or index >= len(questions):
            continue
        wrong_counts[index] = wrong_counts.get(index, 0) + (0 if item.get("correct") else 1)
        if item.get("phase") == "initial":
            initial.setdefault(index, item)
        elif item.get("phase") == "review":
            if item.get("correct"):
                mastered.add(index)
            else:
                review_wrong[index] = review_wrong.get(index, 0) + 1

    initial_wrong = {index for index, item in initial.items() if not item.get("correct")}
    initial_complete = len(initial) == len(questions)
    review_complete = all(
        index in mastered or review_wrong.get(index, 0) >= MAX_REVIEW_WRONG_ANSWERS
        for index in initial_wrong
    )
    all_sealed = bool(initial_wrong) and initial_wrong.issubset(mastered)
    all_initial_correct = initial_complete and len(initial_wrong) == 0
    wrong_attempts = sum(1 for item in attempts if not item.get("correct"))
    lives = max(0, MAX_LIVES - wrong_attempts)
    unanswered = {
        index for index in range(len(questions))
        if index not in initial or (index in initial_wrong and index not in mastered)
    }
    return {
        "attempts": attempts,
        "initial_complete": initial_complete,
        "review_complete": review_complete,
        "ready_to_finish": initial_complete and review_complete,
        "all_initial_correct": all_initial_correct,
        "all_sealed": all_sealed,
        "initial_wrong": sorted(initial_wrong),
        "wrong_counts": {str(index): count for index, count in sorted(wrong_counts.items()) if count},
        "review_counts": {str(index): count for index, count in sorted(review_wrong.items()) if count},
        "mastered": {str(index): True for index in sorted(mastered)},
        "unanswered": {str(index): True for index in sorted(unanswered)},
        "lives_remaining": lives,
        "wrong_attempt_count": wrong_attempts,
    }


def summarize_checkin_battle(progress: dict, questions: list[dict], run_id: str) -> dict:
    """Summarize the daily run's cloud-frozen monster battle and sealing."""
    summary = summarize_run(progress, questions, run_id)
    attempts = summary["attempts"]
    initial_attempts = {
        int(item["question_index"]): item
        for item in attempts
        if item.get("phase") == "initial" and str(item.get("question_index", "")).isdigit()
    }
    initial_wrong = set(summary["initial_wrong"])
    mastered = {int(key) for key in summary["mastered"]}
    review_counts = {int(key): int(value) for key, value in summary["review_counts"].items()}
    correct_initial_count = sum(1 for item in initial_attempts.values() if item.get("correct"))
    is_v3 = int(progress.get("contract_version") or 2) >= 3
    is_v5 = int(progress.get("contract_version") or 2) >= 5
    is_v7 = int(progress.get("contract_version") or 2) >= 7
    attack_power = max(0.0, float(progress.get("attack_power", DAILY_CHECKIN_ATTACK_POWER) or 0))
    if not is_v3:
        attack_power = min(20.0, attack_power)
    rules_version = max(1, int(progress.get("monster_combat_version") or 1))
    if rules_version >= 2:
        if is_v7:
            enemy_max_hp = max(0.0, float(progress.get("enemy_max_hp") or 0))
            enemy_max_armor = max(0.0, float(progress.get("enemy_max_armor") or 0))
        else:
            enemy_max_hp, enemy_max_armor = split_durability(DAILY_CHECKIN_ENEMY_DURABILITY)
        monster = (progress.get("monster_snapshot") if is_v7 and isinstance(progress.get("monster_snapshot"), dict)
                   else monster_by_id(progress.get("daily_monster_id")) if progress.get("daily_monster_id")
                   else daily_monster_for_date(progress.get("daily_monster_date")))
        armor_type = str(progress.get("daily_armor_type") or monster["armorType"])
    else:
        # Preserve the 100 HP rules of a daily run that was already active
        # before the monster combat snapshot was introduced.
        enemy_max_hp, enemy_max_armor = float(DAILY_CHECKIN_ENEMY_DURABILITY), 0.0
        armor_type = ""
    enemy_armor = enemy_max_armor
    enemy_hp = enemy_max_hp
    chest_energy = 0.0
    last_hit = {"rawDamage": 0.0, "damage": 0.0, "armorDamage": 0.0,
                "healthDamage": 0.0, "armorOverflowWasted": 0.0,
                "chestEnergyGained": 0.0}
    for item in sorted(initial_attempts.values(), key=lambda value: int(value.get("question_index", 0))):
        if not item.get("correct") and not item.get("raw_damage"):
            continue
        if is_v3 and "armor_damage" in item:
            hit = {
                "rawDamage": float(item.get("raw_damage") or 0),
                "damage": float(item.get("damage") or 0),
                "armorDamage": float(item.get("armor_damage") or 0),
                "healthDamage": float(item.get("health_damage") or 0),
                "armorOverflowWasted": float(item.get("armor_overflow_wasted") or 0),
                "chestEnergyGained": float(item.get("chest_energy_gained") or 0),
            }
        else:
            hit = checkin_attack_result(
                progress, enemy_armor, bool(item.get("critical_hit")), armor_type=armor_type,
                health_remaining=enemy_hp,
                damage_multiplier=float(item.get("damage_multiplier") or 1),
                attack_override=item.get("attack_override"),
            )
        enemy_armor = max(0.0, round(enemy_armor - hit["armorDamage"], 2))
        enemy_hp = max(0.0, round(enemy_hp - hit["healthDamage"], 2))
        if is_v3:
            chest_energy = min(60.0, round(chest_energy + hit.get("chestEnergyGained", 0), 2))
            last_hit = hit
    if is_v5:
        counter_damage = sum(
            max(0.0, float(item.get("counter_damage_dealt") or 0))
            for item in attempts if not item.get("correct")
        )
        enemy_hp = max(0.0, round(enemy_hp - counter_damage, 2))
    pending_review = sorted(initial_wrong - mastered)
    review_exhausted = any(
        index not in mastered and review_counts.get(index, 0) >= MAX_REVIEW_WRONG_ANSWERS
        for index in initial_wrong
    )
    question_pool_exhausted = len(initial_attempts) == len(questions) and (
        enemy_hp > 0 if is_v3 else (enemy_hp > 0 or enemy_armor > 0)
    )
    failure_reason = None
    wrong_attempt_count = int(summary.get("wrong_attempt_count") or 0)
    max_hp = max(0.0, float(progress.get("max_hp") or 100)) if is_v3 else 0.0
    current_hp = (max(0.0, round(float(progress.get("current_hp", max_hp)), 2))
                  if is_v5 else max(0.0, round(max_hp - 20.0 * wrong_attempt_count, 2)) if is_v3 else 0.0)
    if is_v3 and current_hp <= 0:
        failure_reason = "hp_exhausted"
    elif not is_v3 and summary["lives_remaining"] == 0:
        failure_reason = "lives_exhausted"
    elif not is_v3 and review_exhausted:
        failure_reason = "review_attempts_exhausted"
    elif question_pool_exhausted:
        failure_reason = "question_pool_exhausted"

    summary.update({
        "enemy_hp": enemy_hp,
        "enemy_max_hp": enemy_max_hp,
        "enemy_armor": enemy_armor,
        "enemy_max_armor": enemy_max_armor,
        "attack_power": attack_power,
        "initial_answered": sorted(initial_attempts),
        "pending_review": pending_review,
        "failure_reason": failure_reason,
        "ready_to_finish": (enemy_hp <= 0 if is_v3 else enemy_hp <= 0 and enemy_armor <= 0)
        and not pending_review and (is_v3 or not review_exhausted),
        "all_initial_correct": bool(initial_attempts) and not initial_wrong and enemy_hp <= 0
        and (is_v3 or enemy_armor <= 0),
        "all_sealed": bool(initial_wrong) and initial_wrong.issubset(mastered),
    })
    if is_v3:
        latest_attempt = attempts[-1] if attempts else {}
        summary.update({
            "current_hp": current_hp,
            "max_hp": max_hp,
            "damage_cap": max(0.0, float(progress.get("damage_cap") or 20)),
            "raw_damage": max(0.0, float(latest_attempt.get("raw_damage", last_hit["rawDamage"]) or 0)),
            "last_damage": max(0.0, float(latest_attempt.get("damage", last_hit["damage"]) or 0)),
            "last_armor_damage": max(0.0, float(latest_attempt.get("armor_damage", last_hit["armorDamage"]) or 0)),
            "last_health_damage": max(0.0, float(latest_attempt.get("health_damage", last_hit["healthDamage"]) or 0)),
            "armor_overflow_wasted": max(0.0, float(latest_attempt.get("armor_overflow_wasted", last_hit["armorOverflowWasted"]) or 0)),
            "chest_energy": chest_energy,
            "last_chest_energy_gained": max(0.0, float(latest_attempt.get("chest_energy_gained", last_hit["chestEnergyGained"]) or 0)),
            "chest_energy_cap": 60,
            "chest_tier": ("advanced" if chest_energy >= 60 else "medium" if chest_energy >= 40
                           else "basic" if chest_energy >= 20 else "none"),
            "max_lives": int(progress.get("max_lives") or MAX_LIVES),
            "lives_remaining": max(0, int(progress.get("max_lives") or MAX_LIVES) - wrong_attempt_count),
        })
    return summary


def checkin_attack_result(progress: dict, armor_remaining: object, critical_hit: bool = False,
                          *, armor_type: str | None = None,
                          health_remaining: object | None = None,
                          damage_multiplier: object = 1.0,
                          attack_override: object | None = None) -> dict[str, float]:
    """Calculate one confirmed daily hit from the frozen server-side loadout."""
    try:
        attack_power = max(0.0, float(progress.get("attack_power", DAILY_CHECKIN_ATTACK_POWER) or 0))
        if int(progress.get("contract_version") or 2) < 3:
            attack_power = min(20.0, attack_power)
    except (TypeError, ValueError, OverflowError):
        attack_power = 0.0
    try:
        weapon_power = max(0.0, float(progress.get("weapon_power") or 0))
    except (TypeError, ValueError, OverflowError):
        weapon_power = 0.0
    multiplier = 2.0 if critical_hit else 1.0
    if armor_type is None:
        monster = monster_by_id(progress.get("daily_monster_id")) if progress.get("daily_monster_id") else daily_monster_for_date(progress.get("daily_monster_date"))
        armor_type = str(progress.get("daily_armor_type") or monster["armorType"])
    if int(progress.get("contract_version") or 2) >= 3:
        armor_remaining_value = max(0.0, float(armor_remaining or 0))
        try:
            damage_cap = max(0.0, float(progress.get("damage_cap") or 20))
        except (TypeError, ValueError, OverflowError):
            damage_cap = 20.0
        from mathbank.game_portal import resolve_v3_weapon_damage

        return resolve_v3_weapon_damage(
            weapon_asset_id=progress.get("weapon_asset_id"),
            weapon_level=progress.get("weapon_level"),
            weapon_power=weapon_power,
            effective_power=attack_power,
            weapon_damage_type=progress.get("weapon_damage_type"),
            armor_type=armor_type,
            armor_remaining=armor_remaining_value,
            health_remaining=(damage_cap if health_remaining is None
                              else max(0.0, float(health_remaining or 0))),
            damage_cap=damage_cap,
            critical_hit=critical_hit,
            damage_multiplier=max(0.0, float(damage_multiplier or 0)),
            attack_override=(None if attack_override is None else max(0.0, float(attack_override))),
        )
    return resolve_damage(
        attack_power * multiplier,
        weapon_power * multiplier,
        progress.get("weapon_damage_type"),
        armor_type,
        armor_remaining,
        matchup_formula_version=progress.get("matchup_formula_version", 1),
    )
def reward_breakdown(outcome: str, summary: dict) -> dict:
    if outcome == "failure":
        return {
            "base_clear": 0,
            "remaining_lives": 0,
            "perfect_bonus": 0,
            "sealed_bonus": 0,
            "failure_reward": 1,
            "total": 1,
        }
    base = 5
    hearts = max(0, min(MAX_LIVES, int(summary.get("lives_remaining") or 0)))
    perfect = 5 if summary.get("all_initial_correct") else 0
    sealed = 1 if summary.get("all_sealed") else 0
    return {
        "base_clear": base,
        "remaining_lives": hearts,
        "perfect_bonus": perfect,
        "sealed_bonus": sealed,
        "failure_reward": 0,
        "total": base + hearts + perfect + sealed,
    }


def wallet_balance(db: Session, student_id: int | None) -> int:
    if not student_id:
        return 0
    from mathbank.game_portal import get_resource_amount
    return get_resource_amount(db, student_id, "diamonds")


def credit_run_reward(
    db: Session,
    student: Student,
    session: GameSession,
    game_run: GameRun,
    package: GamePackage,
    reward: dict,
    practice_date: str,
    *,
    allow_cloud_credit: bool = False,
) -> dict:
    """Credit a completed run once; cloud runs wait for module-four pull."""

    amount = max(0, int(reward.get("total") or 0))
    result = dict(reward)
    result.update({"credited": False, "pending_sync": False, "failure_reward_limited": False})
    if amount <= 0:
        result["balance"] = wallet_balance(db, student.id)
        return result
    if session.source == "cloud" and not allow_cloud_credit:
        result["pending_sync"] = True
        result["balance"] = wallet_balance(db, student.id)
        return result

    student_key = str(student.student_uuid or student.id)
    if result.get("failure_reward"):
        idempotency_key = f"failure:{student_key}:{package.assignment_id}:{game_run.run_id}"
        reason = "failure"
    else:
        idempotency_key = f"success:{student_key}:{package.assignment_id}:{game_run.run_id}"
        reason = "completion"
    existing = db.query(GameDiamondTransaction).filter_by(idempotency_key=idempotency_key).first()
    if existing:
        same_run = existing.run_id == game_run.run_id
        result.update({"credited": same_run, "pending_sync": False,
                       "total": existing.amount if same_run else 0})
        result["balance"] = wallet_balance(db, student.id)
        return result

    db.add(GameDiamondTransaction(
        student_id=student.id,
        session_id=session.id,
        run_id=game_run.run_id,
        assignment_id=package.assignment_id or "",
        practice_date=practice_date,
        amount=amount,
        reason=reason,
        idempotency_key=idempotency_key,
        details_json=json.dumps(reward, ensure_ascii=False),
    ))
    from mathbank.game_portal import adjust_resource_amount, ensure_account, get_resource_amount

    adjust_resource_amount(db, student.id, "diamonds", amount)
    account = ensure_account(db, student.id)
    account.revision += 1
    account.cloud_synced_at = None
    db.flush()
    result.update({"credited": True, "pending_sync": False,
                   "balance": get_resource_amount(db, student.id, "diamonds")})
    return result
