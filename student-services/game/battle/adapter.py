"""Pure helpers for the dungeon and battle projection.

The authoritative service still decides power, stamina, damage, lives and
settlement.  These helpers only normalize public snapshots and construct the
static display metadata used by the game adapter.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy

from game.monsters import normalize_monster_snapshot


DIFFICULTIES = (
    ("basic", "初阶", 20, 15, 100),
    ("medium", "中阶", 25, 30, 150),
    ("advanced", "高阶", 30, 45, 200),
)

INACTIVE_CRITICAL_STRIKE = {
    "active": False,
    "weaponItemId": None,
    "weaponLevel": None,
    "comboCorrectCount": 0,
    "comboRequired": None,
    "ready": False,
}


def difficulty_options() -> list[dict]:
    """Return immutable display metadata in the catalog's public shape."""

    options = []
    for key, title, recommended, cap, total_durability in DIFFICULTIES:
        health = round(total_durability / 2, 2)
        armor = round(total_durability - health, 2)
        options.append({
            "difficulty": key,
            "difficultyTitle": title,
            "recommendedPower": recommended,
            "powerCap": cap,
            "enemyMaxHp": health,
            "enemyMaxArmor": armor,
        })
    return options


def power_warning(effective_power: object, recommended_power: object) -> dict:
    """Describe the low-power warning without blocking entry."""

    try:
        current = max(0, int(effective_power or 0))
    except (TypeError, ValueError, OverflowError):
        current = 0
    try:
        recommended = max(0, int(recommended_power or 0))
    except (TypeError, ValueError, OverflowError):
        recommended = 0
    return {
        "currentPower": current,
        "recommendedPower": recommended,
        "belowRecommended": current < recommended,
    }


def normalize_battle_snapshot(raw: Mapping | None) -> dict:
    """Normalize a cloud battle snapshot while preserving explicit nulls."""

    value = raw if isinstance(raw, Mapping) else {}
    run = value.get("activeRun") if isinstance(value.get("activeRun"), Mapping) else value.get("active_run")
    if not isinstance(run, Mapping):
        run = value.get("run")
    run = run if isinstance(run, Mapping) else None
    if run is None:
        return {"activeRun": None}
    raw_monster = run.get("monster") if isinstance(run.get("monster"), Mapping) else run
    monster = normalize_monster_snapshot(raw_monster)
    contract_version = _nonnegative_integer(run.get("contractVersion", run.get("contract_version")), 2)
    remaining_seconds = run.get("remainingSeconds", run.get("remaining_seconds"))
    snapshot = {
        "activeRun": {
            "contractVersion": contract_version,
            "runId": str(run.get("runId") or run.get("run_id") or ""),
            "dungeonId": str(run.get("dungeonId") or run.get("dungeon_id") or ""),
            "status": str(run.get("status") or "in_progress"),
            "phase": str(run.get("phase") or "initial"),
            "outcome": run.get("outcome"),
            "failureReason": run.get("failureReason") or run.get("failure_reason"),
            "monsterId": monster["monsterId"],
            "enemyName": monster["name"],
            "armorType": monster["armorType"],
            "armor": monster["armor"],
            "enemyHp": max(0, _number(run.get("enemyHp", run.get("enemy_hp")))),
            "enemyMaxHp": max(0, _number(run.get("enemyMaxHp", run.get("enemy_max_hp")))),
            "enemyArmor": max(0, _number(run.get("enemyArmor", run.get("enemy_armor")))),
            "enemyMaxArmor": max(0, _number(run.get("enemyMaxArmor", run.get("enemy_max_armor")))),
            "livesRemaining": max(0, _integer(run.get("livesRemaining", run.get("lives_remaining")), 5)),
            "effectivePower": max(0, _integer(run.get("effectivePower", run.get("effective_power")))),
            "powerCap": max(0, _integer(run.get("powerCap", run.get("power_cap")))),
            "criticalStrike": normalize_critical_strike(run.get("criticalStrike", run.get("critical_strike"))),
            "pendingReviewCount": max(0, _integer(run.get("pendingReviewCount", run.get("pending_review_count")))),
            "remainingSeconds": (None if remaining_seconds is None else max(0, _integer(remaining_seconds))),
            "question": run.get("question") if isinstance(run.get("question"), Mapping) else None,
            "settlement": normalize_settlement(run.get("settlement")),
        }
    }
    active = snapshot["activeRun"]
    if contract_version >= 3:
        for field in (
            "currentHp", "maxHp", "damageCap", "rawDamage", "lastDamage",
            "armorDamage", "healthDamage", "armorOverflowWasted", "chestEnergy",
            "chestEnergyCap", "chestTier", "questionBatchSize", "questionBatchIndex",
        ):
            snake = _snake_case(field)
            if field.endswith("Tier"):
                active[field] = run.get(field, run.get(snake, "none"))
            elif field.endswith("Size") or field.endswith("Index") or field == "chestEnergyCap":
                active[field] = max(0, _integer(run.get(field, run.get(snake))))
            else:
                active[field] = max(0, _number(run.get(field, run.get(snake))))
        # V3 HP is authoritative; legacy hearts may remain in the response only for compatibility.
        active.pop("livesRemaining", None)
        active.pop("powerCap", None)
    if contract_version >= 5:
        for field in (
            "currentHp", "maxHp", "maxHpBonusRate", "shieldOnRunStart",
            "shieldRemaining", "damageReductionRate", "dodgeChance", "counterChance",
            "counterDamage", "healEveryCorrectCount", "healMaxHpRate",
            "correctAnswersTowardHealing", "assetConfigRevision", "runStartAssetConfigRevision",
        ):
            snake = _snake_case(field)
            value = run.get(field, run.get(snake))
            if field in ("healEveryCorrectCount", "correctAnswersTowardHealing", "assetConfigRevision", "runStartAssetConfigRevision"):
                active[field] = _nonnegative_integer(value)
            else:
                active[field] = _number(value)
        weapon_damage_type = run.get("weaponDamageType", run.get("weapon_damage_type"))
        active["weaponDamageType"] = weapon_damage_type if isinstance(weapon_damage_type, str) and weapon_damage_type else None
        active["contractVersion"] = contract_version
    if contract_version >= 7:
        active["answerCombo"] = _nonnegative_integer(_value(run, "answerCombo"))
        active["currentWeaponId"] = _optional_string(_value(run, "currentWeaponId"))
        active["weaponLoadout"] = normalize_weapon_loadout(_value(run, "weaponLoadout"))
        active["weaponSwitch"] = normalize_weapon_switch(_value(run, "weaponSwitch"))
        active["soulLayersRemaining"] = _nonnegative_integer(_value(run, "soulLayersRemaining"))
        active["soulDamage"] = _number(_value(run, "soulDamage"))
        active["monster"] = monster
        active["skillState"] = _copy_json(_value(run, "skillState"), {})
        active["skillEvents"] = normalize_skill_events(_value(run, "skillEvents"))
        # These cloud-owned fields are used by the integration layer to submit a
        # question-pool exhaustion report without reconstructing run metadata.
        for field in (
            "assignmentId", "majorDungeonId", "stageId", "difficulty", "dailyMode",
            "packageName", "contentVersion", "clientRequestId",
        ):
            value = _value(run, field)
            if value is not None:
                active[field] = str(value) if isinstance(value, str) else value
        package_version = _value(run, "packageVersion")
        if package_version is not None:
            active["packageVersion"] = _nonnegative_integer(package_version)
        report = _value(run, "questionPoolExhaustedReport")
        if isinstance(report, Mapping):
            active["questionPoolExhaustedReport"] = normalize_question_pool_report(report)
        report_status = _value(run, "questionPoolExhaustedReportStatus")
        if report_status is not None:
            active["questionPoolExhaustedReportStatus"] = report_status
    return snapshot


def normalize_settlement(raw: Mapping | None) -> dict | None:
    """Preserve cloud settlement fields and normalize durability awards.

    A missing ``weaponDurabilityAwards`` array is an empty array for legacy
    snapshots.  Failure settlements never report a deduction, because only a
    successful run may consume durability under the 2026-11-03 work order.
    """
    if not isinstance(raw, Mapping):
        return None
    settlement = dict(raw)
    if raw.get("outcome") == "failure":
        settlement["weaponDurabilityAwards"] = []
    else:
        settlement["weaponDurabilityAwards"] = normalize_weapon_durability_awards(
            raw.get("weaponDurabilityAwards", raw.get("weapon_durability_awards"))
        )
    return settlement


def normalize_weapon_durability_awards(raw: object) -> list[dict]:
    """Normalize the cloud-confirmed per-weapon success deductions."""
    if not isinstance(raw, list):
        return []
    awards = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        asset_id = item.get("assetId", item.get("asset_id"))
        before = _nonnegative_integer(item.get("durabilityBefore", item.get("durability_before")))
        after = _nonnegative_integer(item.get("durabilityAfter", item.get("durability_after")))
        if not isinstance(asset_id, str) or not asset_id:
            continue
        depleted = item.get("depleted")
        already_applied = item.get("alreadyApplied", item.get("already_applied"))
        awards.append({
            "assetId": asset_id,
            "durabilityBefore": before,
            "durabilityAfter": after,
            "depleted": depleted if type(depleted) is bool else after <= 0,
            "alreadyApplied": already_applied if type(already_applied) is bool else False,
        })
    return awards


def normalize_weapon_loadout(raw: Mapping | None) -> dict:
    """Normalize the server-frozen v7 run weapons without applying game rules."""

    value = raw if isinstance(raw, Mapping) else {}
    weapon_rows = _value(value, "weapons")
    weapons = []
    if isinstance(weapon_rows, list):
        for row in weapon_rows:
            if not isinstance(row, Mapping):
                continue
            weapon = dict(row)
            item_id = _value(row, "itemId")
            weapon["itemId"] = str(item_id) if item_id is not None else ""
            damage_type = _value(row, "damageType")
            weapon["damageType"] = _optional_string(damage_type)
            weapon["power"] = _number(_value(row, "power"))
            weapon["durabilityAtStart"] = _nonnegative_integer(_value(row, "durabilityAtStart"))
            weapon["durabilityAfterStart"] = _nonnegative_integer(_value(row, "durabilityAfterStart"))
            weapon["skills"] = _copy_json(_value(row, "skills"), [])
            weapon["skillState"] = _copy_json(_value(row, "skillState"), {})
            weapons.append(weapon)
    return {
        "mainWeaponId": _optional_string(_value(value, "mainWeaponId")),
        "secondaryWeaponIds": _string_list(_value(value, "secondaryWeaponIds")),
        "carriedWeaponIds": _string_list(_value(value, "carriedWeaponIds")),
        "currentWeaponId": _optional_string(_value(value, "currentWeaponId")),
        "weapons": weapons,
    }


def normalize_weapon_switch(raw: Mapping | None) -> dict | None:
    """Return the server's pending/completed switch state, or explicit null."""

    if not isinstance(raw, Mapping):
        return None
    confirmed_at = _value(raw, "confirmedAt")
    status = _value(raw, "status")
    return {
        "sourceWeaponId": _optional_string(_value(raw, "sourceWeaponId")),
        "targetWeaponId": _optional_string(_value(raw, "targetWeaponId")),
        "questionId": _optional_string(_value(raw, "questionId")),
        "status": str(status) if status is not None else "pending",
        "confirmedAt": confirmed_at,
    }


def normalize_question_pool_report(raw: Mapping) -> dict:
    """Normalize the server-owned report record, including identity and time."""

    report = _copy_json(raw, {})
    text_fields = (
        "reportId", "reportType", "studentUuid", "studentName", "occurredAt", "runId",
        "runType", "assignmentId", "dungeonId", "majorDungeonId", "stageId",
        "difficulty", "dailyMode", "packageName", "contentVersion", "clientRequestId",
    )
    for field in text_fields:
        value = _value(raw, field)
        report[field] = value if isinstance(value, str) else None
    for field in ("packageVersion",):
        report[field] = _optional_nonnegative_integer(_value(raw, field))
    for field in ("enemyHp", "enemyArmor"):
        report[field] = _number(_value(raw, field))
    return report


def build_weapon_switch_request(run: Mapping, target_weapon_id: str, client_request_id: str) -> dict:
    """Build the switch command shape; the cloud remains authoritative for it."""

    run_value = run.get("activeRun") if isinstance(run.get("activeRun"), Mapping) else run
    version = _nonnegative_integer(_value(run_value, "contractVersion"), 2)
    if version < 7:
        raise ValueError("weapon switching requires a v7 battle run")
    target = target_weapon_id.strip() if isinstance(target_weapon_id, str) else ""
    request_id = client_request_id.strip() if isinstance(client_request_id, str) else ""
    if not target or not request_id:
        raise ValueError("targetWeaponId and clientRequestId are required")
    loadout = normalize_weapon_loadout(_value(run_value, "weaponLoadout"))
    current = _optional_string(_value(run_value, "currentWeaponId"))
    if target == current or target not in loadout["secondaryWeaponIds"]:
        raise ValueError("targetWeaponId must be a different secondary weapon in this run")
    switch = normalize_weapon_switch(_value(run_value, "weaponSwitch"))
    if switch is not None and switch["status"] == "pending":
        raise ValueError("a weapon switch is already pending for this run")
    if target not in loadout["carriedWeaponIds"]:
        raise ValueError("targetWeaponId is not in this run's carried weapons")
    run_id = _value(run_value, "runId")
    if not isinstance(run_id, str) or not run_id:
        raise ValueError("runId is required")
    return {"runId": run_id, "targetWeaponId": target, "clientRequestId": request_id}


def normalize_critical_strike(raw: Mapping | None) -> dict:
    """Copy the server's critical-strike projection without deriving combat state.

    Missing or malformed v1/legacy fields use the fixed inactive shape. Combo
    progress, threshold, and readiness are always taken from the server.
    """

    if not isinstance(raw, Mapping) or raw.get("active") is not True:
        return dict(INACTIVE_CRITICAL_STRIKE)

    weapon_id = raw.get("weaponItemId")
    weapon_level = raw.get("weaponLevel")
    combo_count = raw.get("comboCorrectCount")
    combo_required = raw.get("comboRequired")
    ready = raw.get("ready")
    if (
        not isinstance(weapon_id, str)
        or not weapon_id
        or type(weapon_level) is not int
        or weapon_level not in (0, 1, 2)
        or type(combo_count) is not int
        or combo_count < 0
        or type(combo_required) is not int
        or combo_required not in (3, 4, 5)
        or combo_count > combo_required
        or type(ready) is not bool
    ):
        return dict(INACTIVE_CRITICAL_STRIKE)
    return {
        "active": True,
        "weaponItemId": weapon_id,
        "weaponLevel": weapon_level,
        "comboCorrectCount": combo_count,
        "comboRequired": combo_required,
        "ready": ready,
    }


def normalize_answer_feedback(raw: Mapping | None, *, contract_version: int | None = None) -> dict | None:
    """Normalize confirmed cloud feedback while preserving legacy versions."""

    if not isinstance(raw, Mapping):
        return None
    feedback = dict(raw)
    version_raw = raw.get("contractVersion")
    if version_raw is None:
        version_raw = raw.get("contract_version", contract_version)
    version = _feedback_contract_version(raw, version_raw)
    numeric_fields = (
        "currentHp", "maxHp", "rawDamage", "damage", "armorDamage", "healthDamage",
        "armorOverflowWasted", "chestEnergyGained", "chestEnergy",
        "counterDamageDealt", "healingAmount", "currentHp", "maxHp", "shieldRemaining",
        "correctAnswersTowardHealing",
    )
    for field in numeric_fields:
        if field in {"shieldRemaining", "counterDamageDealt", "healingAmount", "correctAnswersTowardHealing"} and version < 5:
            continue
        snake = _snake_case(field)
        if field in raw or snake in raw:
            feedback[field] = max(0, _number(raw.get(field, raw.get(snake))))
    critical_hit = raw.get("criticalHit", raw.get("critical_hit"))
    feedback["criticalHit"] = critical_hit if type(critical_hit) is bool else False
    v5_numbers = (
        "currentHp", "maxHp", "shieldRemaining", "counterDamageDealt", "healingAmount",
    )
    for field in (*v5_numbers, "correctAnswersTowardHealing"):
        snake = _snake_case(field)
        if version >= 5:
            value = raw.get(field, raw.get(snake))
            if field == "correctAnswersTowardHealing":
                feedback[field] = _nonnegative_integer(value)
            else:
                feedback[field] = _number(value)
    for field in ("assetConfigRevision", "runStartAssetConfigRevision"):
        snake = _snake_case(field)
        if version >= 5:
            feedback[field] = _nonnegative_integer(raw.get(field, raw.get(snake)))
    player_hit = raw.get("playerHit", raw.get("player_hit"))
    if version >= 5:
        if isinstance(player_hit, Mapping):
            hit = dict(player_hit)
            for field in ("baseDamage", "shieldDamage", "shieldRemaining", "damageReductionRate", "damageReductionAmount", "healthDamage", "currentHp", "maxHp"):
                snake = _snake_case(field)
                if field in hit or snake in hit:
                    hit[field] = _number(hit.get(field, hit.get(snake)))
            dodge = hit.get("dodgeTriggered", hit.get("dodge_triggered"))
            hit["dodgeTriggered"] = dodge if type(dodge) is bool else False
            feedback["playerHit"] = hit
        else:
            feedback["playerHit"] = None
    counter = raw.get("counterTriggered", raw.get("counter_triggered"))
    if version >= 5 and type(counter) is bool:
        feedback["counterTriggered"] = counter
    if version >= 7:
        feedback["answerCombo"] = _nonnegative_integer(_value(raw, "answerCombo"))
        feedback["soulDamage"] = _number(_value(raw, "soulDamage"))
        feedback["soulLayersRemaining"] = _nonnegative_integer(_value(raw, "soulLayersRemaining"))
        for field in ("damageType", "weaponDamageType", "currentWeaponId", "sourceWeaponId"):
            feedback[field] = _optional_string(_value(raw, field))
        switch = _value(raw, "weaponSwitch")
        feedback["weaponSwitch"] = normalize_weapon_switch(switch)
        feedback["skillEvents"] = normalize_skill_events(_value(raw, "skillEvents"))
        feedback["skillState"] = _copy_json(_value(raw, "skillState"), {})
        monster = _value(raw, "monster")
        if isinstance(monster, Mapping):
            feedback["monster"] = normalize_monster_snapshot(monster)
    return feedback


def normalize_skill_events(raw: object) -> list[dict]:
    """Copy cloud skill announcements for presentation without interpreting them."""

    if not isinstance(raw, list):
        return []
    normalized = []
    for event in raw:
        if not isinstance(event, Mapping):
            continue
        item = _copy_json(event, {})
        for field in ("skillId", "displayName", "effectText"):
            value = _value(event, field)
            item[field] = value if isinstance(value, str) else None
        item["actualValue"] = _value(event, "actualValue")
        normalized.append(item)
    return normalized


def _integer(value: object, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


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


def _optional_nonnegative_integer(value: object) -> int | None:
    if value is None:
        return None
    return _nonnegative_integer(value)


def _value(source: Mapping, field: str):
    return source.get(field, source.get(_snake_case(field)))


def _optional_string(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _string_list(value: object) -> list[str]:
    return list(dict.fromkeys(item for item in value if isinstance(item, str) and item)) if isinstance(value, list) else []


def _copy_json(value: object, default):
    try:
        return deepcopy(value) if isinstance(value, (Mapping, list, tuple)) else deepcopy(default)
    except Exception:
        return deepcopy(default)


def _feedback_contract_version(raw: Mapping, explicit: object = None) -> int:
    if explicit is not None:
        return _nonnegative_integer(explicit, 2)
    v5_fields = {
        "playerHit", "player_hit", "shieldRemaining", "shield_remaining",
        "counterDamageDealt", "counter_damage_dealt", "healingAmount", "healing_amount",
        "correctAnswersTowardHealing", "correct_answers_toward_healing",
        "assetConfigRevision", "asset_config_revision",
        "runStartAssetConfigRevision", "run_start_asset_config_revision",
    }
    if any(field in raw for field in {
        "answerCombo", "answer_combo", "soulDamage", "soul_damage",
        "soulLayersRemaining", "soul_layers_remaining", "skillEvents", "skill_events",
        "weaponSwitch", "weapon_switch", "currentWeaponId", "current_weapon_id",
    }):
        return 7
    return 5 if any(field in raw for field in v5_fields) else 2


def _number(value: object, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    try:
        number = float(value)
        return round(number, 2) if number >= 0 and number < float("inf") else default
    except (TypeError, ValueError, OverflowError):
        return default


def _snake_case(value: str) -> str:
    return "".join(f"_{char.lower()}" if char.isupper() else char for char in value)
