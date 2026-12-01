"""Normalize cloud-confirmed daily check-in snapshots."""

from __future__ import annotations

from collections.abc import Mapping

from game.monsters import normalize_daily_monster, normalize_monster_snapshot

INACTIVE_CRITICAL_STRIKE = {
    "active": False,
    "weaponItemId": None,
    "weaponLevel": None,
    "comboCorrectCount": 0,
    "comboRequired": None,
    "ready": False,
}
LEGACY_RESOURCE_KEYS = {"cat_food", "roast_meat"}
CONTRACT_RESOURCE_KEYS = {
    "completion_certificates",
    "weapon_fragments",
    "no_injury_certificates",
    "salary_card",
    "mithril_ore",
    "cat_food",
    "phantom_fruit",
    "fairy_dew",
    "undead_residue",
    "roast_meat",
}


def normalize_checkin_snapshot(raw: Mapping | None) -> dict:
    """Return the fixed public shape; all combat and rewards remain cloud-owned."""
    value = raw if isinstance(raw, Mapping) else {}
    attack_power_raw = value.get("attackPower", value.get("attack_power"))
    actual_power_raw = value.get("actualPower", value.get("actual_power", attack_power_raw))
    question = value.get("currentQuestion", value.get("current_question"))
    monster = normalize_monster_snapshot(value)
    version = _nonnegative_integer(value.get("contractVersion", value.get("contract_version")), 2)
    snapshot = {
        "assignmentId": str(value.get("assignmentId") or value.get("assignment_id") or ""),
        "runId": str(value.get("runId") or value.get("run_id") or ""),
        "status": _choice(value.get("status"), {"in_progress", "completed"}, "in_progress"),
        "phase": _choice(value.get("phase"), {"initial", "review", "finished"}, "initial"),
        "outcome": _choice(value.get("outcome"), {"success", "failure"}, None),
        "failureReason": value.get("failureReason") or value.get("failure_reason"),
        "monsterId": monster["monsterId"],
        "enemyName": monster["name"],
        "armorType": monster["armorType"],
        "armor": monster["armor"],
        "enemyHp": _nonnegative_number(value.get("enemyHp", value.get("enemy_hp", 50))),
        "enemyMaxHp": _nonnegative_number(value.get("enemyMaxHp", value.get("enemy_max_hp", 50))),
        "enemyArmor": _nonnegative_number(value.get("enemyArmor", value.get("enemy_armor", 50))),
        "enemyMaxArmor": _nonnegative_number(value.get("enemyMaxArmor", value.get("enemy_max_armor", 50))),
        "actualPower": _nonnegative_number(actual_power_raw),
        "attackPower": _nonnegative_number(attack_power_raw),
        "powerCap": max(0, _number(value.get("powerCap", value.get("power_cap")), 20)),
        "criticalStrike": normalize_critical_strike(value.get("criticalStrike", value.get("critical_strike"))),
        "livesRemaining": max(0, _number(value.get("livesRemaining", value.get("lives_remaining")), 5)),
        "initialAnsweredCount": max(0, _number(value.get("initialAnsweredCount", value.get("initial_answered_count")))),
        "initialQuestionCount": max(0, _number(value.get("initialQuestionCount", value.get("initial_question_count")))),
        "pendingReviewCount": max(0, _number(value.get("pendingReviewCount", value.get("pending_review_count")))),
        "remainingSeconds": _nullable_number(value.get("remainingSeconds", value.get("remaining_seconds"))),
        "currentQuestion": dict(question) if isinstance(question, Mapping) else None,
        "settlement": normalize_settlement(value.get("settlement"), contract_version=version),
    }
    if version >= 3:
        snapshot["contractVersion"] = version
        for field in (
            "currentHp", "maxHp", "damageCap", "rawDamage", "lastDamage",
            "armorDamage", "healthDamage", "armorOverflowWasted", "chestEnergy",
            "chestEnergyCap", "questionBatchSize", "questionBatchIndex",
        ):
            snake = "".join(f"_{char.lower()}" if char.isupper() else char for char in field)
            snapshot[field] = _nonnegative_number(value.get(field, value.get(snake)))
        snapshot["chestTier"] = value.get("chestTier", value.get("chest_tier", "none"))
        snapshot.pop("livesRemaining", None)
        snapshot.pop("powerCap", None)
    if version >= 5:
        for field in (
            "currentHp", "maxHp", "maxHpBonusRate", "shieldOnRunStart",
            "shieldRemaining", "damageReductionRate", "dodgeChance", "counterChance",
            "counterDamage", "healEveryCorrectCount", "healMaxHpRate",
            "correctAnswersTowardHealing", "assetConfigRevision", "runStartAssetConfigRevision",
        ):
            snake = "".join(f"_{char.lower()}" if char.isupper() else char for char in field)
            raw_field = value.get(field, value.get(snake))
            if field in ("healEveryCorrectCount", "correctAnswersTowardHealing", "assetConfigRevision", "runStartAssetConfigRevision"):
                snapshot[field] = _nonnegative_integer(raw_field)
            else:
                snapshot[field] = _nonnegative_number(raw_field)
        weapon_damage_type = value.get("weaponDamageType", value.get("weapon_damage_type"))
        snapshot["weaponDamageType"] = weapon_damage_type if isinstance(weapon_damage_type, str) and weapon_damage_type else None
        snapshot["contractVersion"] = version
    if version >= 7:
        daily_monster = _normalize_daily_monster(value)
        snapshot["monsterId"] = daily_monster["monsterId"]
        snapshot["enemyName"] = daily_monster["name"]
        snapshot["armorType"] = daily_monster["armorType"]
        snapshot["armor"] = daily_monster["armor"]
        snapshot["assignmentId"] = _optional_string(_v(value, "assignmentId", "assignment_id")) or snapshot["assignmentId"]
        snapshot["seriesId"] = daily_monster["seriesId"]
        snapshot["monsterAssignmentVersion"] = daily_monster["monsterAssignmentVersion"]
        snapshot["dailyDate"] = daily_monster["dailyDate"]
        snapshot["series"] = daily_monster["series"]
        snapshot.update({
            "dailyMode": _choice(_v(value, "dailyMode", "daily_mode"), {"normal", "elite", "boss"}, "normal"),
            "rewardMultiplier": _reward_multiplier(_v(value, "rewardMultiplier", "reward_multiplier")),
            "dailySelectionStatus": _choice(
                _v(value, "dailySelectionStatus", "daily_selection_status"),
                {"available", "in_progress", "abandoned", "failed", "completed"},
                "available",
            ),
            "answerCombo": _nonnegative_integer(_v(value, "answerCombo", "answer_combo")),
            "currentWeaponId": _optional_string(_v(value, "currentWeaponId", "current_weapon_id")),
            "weaponLoadout": normalize_weapon_loadout(_v(value, "weaponLoadout", "weapon_loadout")),
            "weaponSwitch": normalize_weapon_switch(_v(value, "weaponSwitch", "weapon_switch")),
            "soulLayersRemaining": _nonnegative_integer(_v(value, "soulLayersRemaining", "soul_layers_remaining")),
            "soulDamage": _nonnegative_number(_v(value, "soulDamage", "soul_damage")),
            "monster": daily_monster,
            "skillEvents": normalize_skill_events(_v(value, "skillEvents", "skill_events")),
            "timePressure": normalize_time_pressure(_v(value, "timePressure", "time_pressure")),
        })
    return snapshot


def normalize_time_pressure(raw: object) -> dict | None:
    """Return the visible per-question limit for monsters with the time-pressure skill."""

    if not isinstance(raw, Mapping):
        return None
    if raw.get("enabled") is False:
        return None
    limit = _nonnegative_integer(_v(raw, "limitSeconds", "limit_seconds"), 0)
    if limit <= 0:
        return None
    remaining_raw = _v(raw, "remainingSeconds", "remaining_seconds")
    remaining = None
    if remaining_raw is not None:
        remaining = min(limit, _nonnegative_integer(remaining_raw, limit))
    return {"enabled": True, "limitSeconds": limit, "remainingSeconds": remaining}


def normalize_weapon_loadout(raw: object) -> dict:
    if not isinstance(raw, Mapping):
        raw = {}
    secondary = _string_list(_v(raw, "secondaryWeaponIds", "secondary_weapon_ids"))[:2]
    carried = _string_list(_v(raw, "carriedWeaponIds", "carried_weapon_ids"))[:3]
    weapons_raw = raw.get("weapons")
    weapons = []
    if isinstance(weapons_raw, list):
        for item in weapons_raw[:3]:
            if not isinstance(item, Mapping):
                continue
            skills = item.get("skills")
            skill_state = _v(item, "skillState", "skill_state")
            weapons.append({
                "itemId": str(_v(item, "itemId", "item_id") or ""),
                "damageType": _optional_string(_v(item, "damageType", "damage_type")),
                "power": _nonnegative_number(item.get("power")),
                "durabilityAtStart": _nonnegative_integer(_v(item, "durabilityAtStart", "durability_at_start")),
                "durabilityAfterStart": _nonnegative_integer(_v(item, "durabilityAfterStart", "durability_after_start")),
                "skills": list(skills) if isinstance(skills, list) else [],
                "skillState": dict(skill_state) if isinstance(skill_state, Mapping) else {},
            })
    return {
        "mainWeaponId": _optional_string(_v(raw, "mainWeaponId", "main_weapon_id")),
        "secondaryWeaponIds": secondary,
        "carriedWeaponIds": carried,
        "currentWeaponId": _optional_string(_v(raw, "currentWeaponId", "current_weapon_id")),
        "weapons": weapons,
    }


def normalize_weapon_switch(raw: object) -> dict | None:
    if not isinstance(raw, Mapping):
        return None
    status = _choice(raw.get("status"), {"pending", "confirmed", "failed"}, None)
    if status is None:
        return None
    return {
        "sourceWeaponId": _optional_string(_v(raw, "sourceWeaponId", "source_weapon_id")),
        "targetWeaponId": _optional_string(_v(raw, "targetWeaponId", "target_weapon_id")),
        "questionId": _optional_string(_v(raw, "questionId", "question_id")),
        "status": status,
        "confirmedAt": _v(raw, "confirmedAt", "confirmed_at") if isinstance(_v(raw, "confirmedAt", "confirmed_at"), str) else None,
    }


def normalize_skill_events(raw: object) -> list[dict]:
    if not isinstance(raw, list):
        return []
    events = []
    for event in raw:
        if not isinstance(event, Mapping):
            continue
        skill_id = _v(event, "skillId", "skill_id")
        display_name = _v(event, "displayName", "display_name")
        effect_text = _v(event, "effectText", "effect_text")
        actual_value = event.get("actualValue", event.get("actual_value"))
        if all(isinstance(item, str) and item for item in (skill_id, display_name, effect_text)) and _is_nonnegative_integer(actual_value):
            events.append({"skillId": skill_id, "displayName": display_name, "effectText": effect_text, "actualValue": actual_value})
    return events


def _normalize_daily_monster(value: Mapping) -> dict:
    raw_monster = value.get("monster") if isinstance(value.get("monster"), Mapping) else value
    daily_source = dict(value)
    if raw_monster is not value:
        daily_source.update(raw_monster)
    selected_tier = _choice(_v(value, "dailyMode", "daily_mode"), {"normal", "elite", "boss"}, "normal")
    daily_source.setdefault("tier", selected_tier)
    daily = normalize_daily_monster(daily_source)
    monster_source = dict(raw_monster)
    monster_source.setdefault("tier", selected_tier)
    monster = normalize_monster_snapshot(monster_source)
    raw_series = _v(daily_source, "series", "series")
    raw_tiers = {}
    if isinstance(raw_series, Mapping):
        raw_tiers = {str(tier).lower(): row for tier, row in raw_series.items() if isinstance(row, Mapping)}
    elif isinstance(raw_series, list):
        raw_tiers = {
            str(_v(row, "tier", "tier") or "normal").lower(): row
            for row in raw_series if isinstance(row, Mapping)
        }
    monster_id = _optional_string(_v(raw_monster, "monsterId", "monster_id")) or monster["monsterId"]
    return {
        "monsterId": monster_id,
        "name": monster["name"],
        "armorType": monster["armorType"],
        "armor": monster["armor"],
        "race": monster["race"],
        "tier": monster["tier"],
        "skills": monster["skills"] if isinstance(monster["skills"], list) else [],
        "attackPower": monster["attackPower"],
        "armorTypes": monster["armorTypes"],
        "shieldOnStart": monster["shieldOnStart"],
        "reviveCount": _nonnegative_integer(monster["reviveCount"]),
        "skillState": monster["skillState"],
        "dailyDate": daily["dailyDate"],
        "seriesId": daily["seriesId"],
        "monsterAssignmentVersion": daily["monsterAssignmentVersion"],
        "series": {
            tier: _normalize_daily_monster_row(raw_tiers.get(tier), row)
            for tier, row in daily["series"].items()
        },
    }


def _normalize_daily_monster_row(raw: Mapping | None, normalized: Mapping) -> dict:
    raw = raw if isinstance(raw, Mapping) else {}
    monster_id = _optional_string(_v(raw, "monsterId", "monster_id")) or normalized["monsterId"]
    name = _optional_string(raw.get("name", raw.get("enemyName", raw.get("enemy_name")))) or normalized["name"]
    return {
        "monsterId": monster_id,
        "name": name,
        "race": normalized["race"],
        "tier": normalized["tier"],
        "attackPower": normalized["attackPower"],
        "skills": normalized["skills"],
        "armorType": normalized["armorType"],
        "armorTypes": normalized["armorTypes"],
        "shieldOnStart": normalized["shieldOnStart"],
        "reviveCount": _nonnegative_integer(normalized["reviveCount"]),
        "skillState": normalized["skillState"],
    }


def _reward_multiplier(value: object) -> int | float:
    number = _nonnegative_number(value)
    return number if number in (1, 1.5, 2) else None


def _v(value: Mapping, camel: str, snake: str) -> object:
    return value.get(camel, value.get(snake))


def _optional_string(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _string_list(value: object) -> list[str]:
    return [item for item in value if isinstance(item, str) and item] if isinstance(value, list) else []


def normalize_critical_strike(raw: Mapping | None) -> dict:
    """Copy server-owned combo progress; missing or malformed state is inactive."""
    if not isinstance(raw, Mapping) or raw.get("active") is not True:
        return dict(INACTIVE_CRITICAL_STRIKE)
    weapon_id = raw.get("weaponItemId", raw.get("weapon_item_id"))
    level = raw.get("weaponLevel", raw.get("weapon_level"))
    combo_count = raw.get("comboCorrectCount", raw.get("combo_correct_count"))
    combo_required = raw.get("comboRequired", raw.get("combo_required"))
    ready = raw.get("ready")
    if (
        not isinstance(weapon_id, str) or not weapon_id
        or type(level) is not int or level not in (0, 1, 2)
        or type(combo_count) is not int or combo_count < 0
        or type(combo_required) is not int or combo_required not in (3, 4, 5)
        or combo_count > combo_required or type(ready) is not bool
    ):
        return dict(INACTIVE_CRITICAL_STRIKE)
    return {
        "active": True,
        "weaponItemId": weapon_id,
        "weaponLevel": level,
        "comboCorrectCount": combo_count,
        "comboRequired": combo_required,
        "ready": ready,
    }


def normalize_settlement(raw: Mapping | None, contract_version: int = 2) -> dict | None:
    """Normalize service-confirmed settlement values; never infer an award."""
    if not isinstance(raw, Mapping):
        return None
    outcome = raw.get("outcome")
    currency = raw.get("currency")
    if outcome not in ("success", "failure") or currency not in ("diamonds", "coins"):
        return None
    components_raw = raw.get("components")
    components = {}
    if isinstance(components_raw, Mapping):
        components = {
            str(key): _number(amount)
            for key, amount in components_raw.items()
            if isinstance(key, str) and _is_nonnegative_integer(amount)
        }
    awards_raw = raw.get("resourceAwards", raw.get("resource_awards"))
    awards = []
    if isinstance(awards_raw, list):
        for award in awards_raw:
            if not isinstance(award, Mapping):
                continue
            key = award.get("resourceKey", award.get("resource_key"))
            amount = award.get("amount")
            transaction_id = award.get("transactionId", award.get("transaction_id"))
            if (
                isinstance(key, str)
                and key in CONTRACT_RESOURCE_KEYS
                and not (contract_version >= 7 and key in LEGACY_RESOURCE_KEYS)
                and _is_nonnegative_integer(amount)
                and isinstance(transaction_id, str)
            ):
                awards.append({"resourceKey": key, "amount": amount, "transactionId": transaction_id})
    if outcome == "failure":
        awards = []
    durability_awards = [] if outcome == "failure" else normalize_weapon_durability_awards(
        raw.get("weaponDurabilityAwards", raw.get("weapon_durability_awards"))
    )
    credited = raw.get("credited")
    transaction_id = raw.get("transactionId", raw.get("transaction_id"))
    if credited is not True:
        awards = []
    return {
        "resultId": str(raw.get("resultId") or raw.get("result_id") or ""),
        "outcome": outcome,
        "currency": currency,
        "amount": _nonnegative_integer(raw.get("amount")),
        "components": components,
        "resourceAwards": awards,
        "weaponDurabilityAwards": durability_awards,
        "credited": credited if type(credited) is bool else False,
        "transactionId": transaction_id if isinstance(transaction_id, str) else None,
    }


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


def _is_nonnegative_integer(value: object) -> bool:
    return type(value) is int and value >= 0


def _choice(value: object, allowed: set[str], default: str | None) -> str | None:
    return value if isinstance(value, str) and value in allowed else default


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


def _number(value: object, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _nonnegative_integer(value: object, default: int = 0) -> int:
    """Normalize integer counts and revisions without truncating fractions."""
    if isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if number < 0 or not number.is_integer() or number != number or number in (float("inf"), float("-inf")):
        return default
    return int(number)


def _nullable_number(value: object) -> int | None:
    return None if value is None else max(0, _number(value))
