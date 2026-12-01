"""Normalize cloud-owned monster catalog and daily assignment snapshots."""

from __future__ import annotations

from collections.abc import Mapping


ARMOR_PRESENTATION = {
    "heavy": {"name": "重甲", "color": "#5B6573", "damageType": "blunt"},
    "magic_shield": {"name": "魔法盾", "color": "#7547B8", "damageType": "magic"},
    "light": {"name": "轻甲", "color": "#F4F6F8", "damageType": "blade"},
}
MONSTER_PRESENTATION = {
    "guardian": {"name": "守路人", "spriteId": "guardian", "armorType": "heavy"},
    "slime-king": {"name": "史莱姆之王", "spriteId": "slime", "armorType": "magic_shield"},
    "bat-monster": {"name": "蝙蝠怪", "spriteId": "bat", "armorType": "light"},
}
RACES = frozenset({"dragon", "human", "beast", "slime", "elf", "undead"})
TIERS = frozenset({"normal", "elite", "boss"})
TIER_DURABILITY = {
    "normal": (50, 50),
    "elite": (75, 75),
    "boss": (100, 100),
}
ARMOR_TYPES = frozenset(ARMOR_PRESENTATION)
RACE_MATCHUPS = {
    "dragon": {"strongAgainst": "human", "weakAgainst": "undead", "strongMultiplier": 1.5, "weakMultiplier": 0.5},
    "human": {"strongAgainst": "beast", "weakAgainst": "dragon", "strongMultiplier": 1.5, "weakMultiplier": 0.5},
    "beast": {"strongAgainst": "slime", "weakAgainst": "human", "strongMultiplier": 1.5, "weakMultiplier": 0.5},
    "slime": {"strongAgainst": "elf", "weakAgainst": "beast", "strongMultiplier": 1.5, "weakMultiplier": 0.5},
    "elf": {"strongAgainst": "undead", "weakAgainst": "slime", "strongMultiplier": 1.5, "weakMultiplier": 0.5},
    "undead": {"strongAgainst": "dragon", "weakAgainst": "elf", "strongMultiplier": 1.5, "weakMultiplier": 0.5},
}

DUNGEON_MONSTER_IDS = {
    "irrational-one": "guardian",
    "irrational-two": "guardian",
    "irrational-three": "guardian",
    "real-numbers": "guardian",
    "youlishujiajian": "slime-king",
    "youlishuchengchu": "slime-king",
    "youlishuchengfang": "bat-monster",
    "youlishuhunhe": "bat-monster",
    "u76f4-u63a5-u5f00-u5e73-fang-u6cd5-yu-u914d-fang-u6cd5": "slime-king",
    "u56e0-u5f0f-u5206-u89e3-u6cd5-u89e3-one-u5143-two-u6b21-fang-u7a0b": "slime-king",
    "one-u5143-two-u6b21-fang-u7a0b-u6839-de-u5224-u522b-u5f0f": "bat-monster",
    "u516c-u5f0f-u6cd5-yu-u6362-u5143-u6cd5-u89e3-one-u5143-two-u6b21-fang-u7a0b": "bat-monster",
    "one-u5143-two-u6b21-fang-u7a0b-u6839-yu-u7cf-shu-de-guan-u7cf": "bat-monster",
    "one-u5143-two-u6b21-fang-u7a0b-u6839-yu-u7cf-shu-de-guan-u7cf-xi": "bat-monster",
    "two-u6b21-u6839-u5f0f-de-u5316-u7b80": "guardian",
    "two-u6b21-u6839-u5f0f-u6982-u5ff5": "guardian",
    "two-u6b21-u6839-u5f0f-de-u6027-zhi-one": "slime-king",
    "two-u6b21-u6839-u5f0f-de-jia-jian-v2": "slime-king",
    "two-u6b21-u6839-u5f0f-de-jia-jian-v1": "bat-monster",
    "u6700-u7b80-two-u6b21-u6839-u5f0f": "bat-monster",
    "two-u6b21-u6839-u5f0f-de-cheng-chu": "bat-monster",
    "yiyuanercifangchenggainian-jiandan": "guardian",
    "yiyuanercifangchenggainian-zhongdeng": "guardian",
    "u76f4-u63a5-u5f00-u5e73-fang-u6cd5-yu-u914d-fang-u6cd5": "slime-king",
    "u56e0-u5f0f-u5206-u89e3-u6cd5-u89e3-one-u5143-two-u6b21-fang-u7a0b": "slime-king",
    "one-u5143-two-u6b21-fang-u7a0b-u6839-de-u5224-u522b-u5f0f": "bat-monster",
    "u516c-u5f0f-u6cd5-yu-u6362-u5143-u6cd5-u89e3-one-u5143-two-u6b21-fang-u7a0b": "bat-monster",
    "one-u5143-two-u6b21-fang-u7a0b-u6839-yu-u7cfb-shu-de-guan-u系": "bat-monster",
    "two-u次-u根-u式-de-u化-u简": "guardian",
    "two-u次-u根-u式-u概-u念": "guardian",
    "two-u次-u根-u式-de-u性-zhi-one": "slime-king",
    "two-u次-u根-u式-de-jia-jian-v2": "slime-king",
    "two-u次-u根-u式-de-jia-jian-v1": "bat-monster",
    "u最-u简-two-u次-u根-u式": "bat-monster",
    "two-u次-u根-u式-de-cheng-chu": "bat-monster",
}


def _first(value: Mapping, *keys: str, default=None):
    for key in keys:
        item = value.get(key)
        if item is not None and item != "":
            return item
    return default


def _nonnegative_number(value, default: int = 0):
    if isinstance(value, bool):
        return default
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    if result < 0 or result != result or result in (float("inf"), float("-inf")):
        return default
    return int(result) if result.is_integer() else result


def _safe_text(value, default: str, limit: int = 160) -> str:
    if not isinstance(value, str):
        return default
    cleaned = "".join(char for char in value if char.isprintable()).strip()
    return cleaned[:limit] or default


def _optional_text(value, limit: int = 160) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = "".join(char for char in value if char.isprintable()).strip()
    return cleaned[:limit] or None


def _optional_version(value):
    """Keep numeric assignment versions numeric and legacy string versions intact."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return _optional_text(value, 120)


def _safe_json_value(value):
    """Copy server-owned JSON data without interpreting combat semantics."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if value == value and value not in (float("inf"), float("-inf")) else None
    if isinstance(value, Mapping):
        return {key: _safe_json_value(item) for key, item in value.items() if isinstance(key, str)}
    if isinstance(value, (list, tuple)):
        return [_safe_json_value(item) for item in value]
    else:
        return None


def _normalize_skill_events(raw) -> list[dict]:
    if not isinstance(raw, (list, tuple)):
        return []
    events = []
    for event in raw:
        if not isinstance(event, Mapping):
            continue
        skill_id = _safe_text(_first(event, "skillId", "skill_id"), "", 80)
        display_name = _safe_text(_first(event, "displayName", "display_name"), "", 80)
        effect_text = _safe_text(_first(event, "effectText", "effect_text"), "", 240)
        if not (skill_id and display_name and effect_text):
            continue
        events.append({
            "skillId": skill_id,
            "displayName": display_name,
            "effectText": effect_text,
            "actualValue": _safe_json_value(event.get("actualValue")),
        })
    return events


def normalize_monster_snapshot(raw: Mapping | None) -> dict:
    value = raw if isinstance(raw, Mapping) else {}
    requested_id = _safe_text(_first(value, "monsterId", "monster_id", default="guardian"), "guardian", 100)
    known_monster = requested_id in MONSTER_PRESENTATION
    # The server owns the monster directory. Keep IDs introduced by a newer
    # server version so other adapters can still correlate the frozen run
    # snapshot; use the legacy guardian only as a presentation fallback.
    monster_id = requested_id
    config = MONSTER_PRESENTATION.get(monster_id, MONSTER_PRESENTATION["guardian"])

    requested_armor = str(_first(value, "armorType", "armor_type", default=config["armorType"]))
    armor_type = requested_armor if requested_armor in ARMOR_PRESENTATION else config["armorType"]
    armor = ARMOR_PRESENTATION[armor_type]
    tier_value = str(_first(value, "tier", "monsterTier", "monster_tier", "difficultyTier", "difficulty_tier", default="normal")).lower()
    tier = tier_value if tier_value in TIERS else "normal"
    default_hp, default_armor = TIER_DURABILITY[tier]

    raw_armor_types = _first(value, "armorTypes", "armor_types", default=[])
    if isinstance(raw_armor_types, str):
        raw_armor_types = [raw_armor_types]
    armor_types = []
    if isinstance(raw_armor_types, (list, tuple)):
        armor_types = list(dict.fromkeys(
            str(item) for item in raw_armor_types if str(item) in ARMOR_TYPES
        ))
    if not armor_types and armor_type in ARMOR_TYPES:
        armor_types = [armor_type]

    raw_skills = _first(value, "skills", default=[])
    skills = _safe_json_value(raw_skills) if isinstance(raw_skills, (list, Mapping)) else []
    raw_skill_state = _first(value, "skillState", "skill_state", default={})
    skill_state = _safe_json_value(raw_skill_state) if isinstance(raw_skill_state, Mapping) else {}

    hp = _nonnegative_number(_first(value, "enemyMaxHp", "enemy_max_hp", "maxHp", "max_hp"), default_hp)
    armor_hp = _nonnegative_number(
        _first(value, "enemyMaxArmor", "enemy_max_armor", "maxArmor", "max_armor"), default_armor
    )
    presentation = MONSTER_PRESENTATION[requested_id] if known_monster else config
    nested_armor = value.get("armor")
    armor_name = _first(nested_armor, "name", default=armor["name"]) if isinstance(nested_armor, Mapping) else armor["name"]
    race_value = str(_first(value, "race", "monsterRace", "monster_race", default="human"))
    return {
        "monsterId": monster_id,
        "name": _safe_text(_first(value, "name", "enemyName", "enemy_name", default=presentation["name"]), presentation["name"]),
        "armorType": armor_type,
        "armorTypes": armor_types,
        "armorColor": armor["color"],
        "spriteId": _safe_text(_first(value, "spriteId", "sprite_id", "monsterSpriteId", "monster_sprite_id", default=presentation["spriteId"]), presentation["spriteId"], 80),
        "armor": {"name": _safe_text(armor_name, armor["name"], 40), "color": armor["color"], "damageType": armor["damageType"]},
        "race": race_value if race_value in RACES else "human",
        "tier": tier,
        "attackPower": _nonnegative_number(_first(value, "attackPower", "attack_power"), 20),
        "skills": skills,
        "skillEvents": _normalize_skill_events(_first(value, "skillEvents", "skill_events", default=[])),
        "shieldOnStart": _nonnegative_number(_first(value, "shieldOnStart", "shield_on_start"), 0),
        "reviveCount": _nonnegative_number(_first(value, "reviveCount", "revive_count"), 0),
        "skillState": skill_state,
        "enemyHp": _nonnegative_number(_first(value, "enemyHp", "enemy_hp", "hp"), hp),
        "enemyMaxHp": hp,
        "enemyArmor": _nonnegative_number(
            _first(
                value,
                "enemyArmor",
                "enemy_armor",
                "armorValue",
                "armor_value",
                *(('shieldRemaining', 'shield_remaining') if armor_type == "magic_shield" else ()),
            ),
            armor_hp,
        ),
        "enemyMaxArmor": armor_hp,
        "dailyDate": _optional_text(_first(value, "dailyDate", "daily_date", "beijingDate", "beijing_date"), 40),
    }


def normalize_daily_monster(raw: Mapping | None) -> dict:
    value = raw if isinstance(raw, Mapping) else {}
    primary = normalize_monster_snapshot(value)
    series = _first(value, "series", "tiers", "monstersByTier", "monsters_by_tier", default={})
    tier_rows = {}
    if isinstance(series, Mapping):
        for tier_key, tier_value in series.items():
            normalized_tier = str(tier_key).lower()
            if normalized_tier not in TIERS or not isinstance(tier_value, Mapping):
                continue
            row = dict(tier_value)
            row.setdefault("tier", normalized_tier)
            row["race"] = primary["race"]
            tier_rows[normalized_tier] = normalize_monster_snapshot(row)
    elif isinstance(series, list):
        for row in series:
            if not isinstance(row, Mapping):
                continue
            normalized = normalize_monster_snapshot({**row, "race": primary["race"]})
            tier_rows[normalized["tier"]] = normalized
    for tier in ("normal", "elite", "boss"):
        if tier not in tier_rows:
            hp, armor = TIER_DURABILITY[tier]
            tier_rows[tier] = {
                **primary,
                "tier": tier,
                "enemyHp": hp,
                "enemyMaxHp": hp,
                "enemyArmor": armor,
                "enemyMaxArmor": armor,
            }
    return {
        **primary,
        "dailyDate": _optional_text(_first(value, "dailyDate", "daily_date", "beijingDate", "beijing_date"), 40),
        "assignmentId": _optional_text(_first(value, "assignmentId", "assignment_id"), 120),
        "monsterAssignmentVersion": _optional_version(_first(value, "monsterAssignmentVersion", "monster_assignment_version")),
        "seriesId": _optional_text(_first(value, "seriesId", "series_id", "familyId", "family_id"), 120),
        "series": tier_rows,
    }


def normalize_dungeon_monster(dungeon_id: object, raw: Mapping | None = None) -> dict:
    """Normalize one dungeon's monster using the shared public directory."""
    value = dict(raw) if isinstance(raw, Mapping) else {}
    value.setdefault("monsterId", DUNGEON_MONSTER_IDS.get(str(dungeon_id or ""), "guardian"))
    return normalize_monster_snapshot(value)


def normalize_monster_catalog(raw: Mapping | None) -> dict:
    value = raw if isinstance(raw, Mapping) else {}
    items = value.get("items") if isinstance(value.get("items"), list) else []
    return {
        "contractVersion": _first(value, "contractVersion", "contract_version"),
        "monsterAssignmentVersion": _first(value, "monsterAssignmentVersion", "monster_assignment_version"),
        "items": [normalize_monster_snapshot(item) for item in items if isinstance(item, Mapping)],
    }
