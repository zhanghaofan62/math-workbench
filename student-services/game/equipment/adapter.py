"""Equipment domain adapter.

The browser only owns a normalized projection.  Asset ownership, prices,
currency movement and revisions are confirmed by the injected cloud port.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from fractions import Fraction
from typing import Any

SWORD_ITEM_ID = "best-sword"
SWORD_BLUEPRINT_ID = "best-sword-blueprint"
NO_INJURY_BLADE_ID = "no-injury-blade"
NO_INJURY_BLADE_BLUEPRINT_ID = "no-injury-blade-blueprint"
SWORD_DURABILITY = 4
SWORD_POWER = 4
WEAPON_FRAGMENT_COST = 2
WEAPON_CRAFT_COST_BY_RARITY = {
    "ordinary": {"weaponFragments": 2, "completionCertificates": 0},
    "advanced": {"weaponFragments": 3, "completionCertificates": 1},
    "rare": {"weaponFragments": 4, "completionCertificates": 2},
    "legendary": {"weaponFragments": 5, "completionCertificates": 3},
}
ARMOR_FRAGMENT_COST = 3
ARMOR_RARITIES = ("ordinary", "advanced", "rare", "legendary")
ARMOR_EFFECT_DEFAULTS = {
    "damageReductionRate": 0,
    "maxHpBonusRate": 0,
    "shieldOnRunStart": 0,
    "counterChance": 0,
    "counterDamage": 0,
    "dodgeChance": 0,
    "healEveryCorrectCount": 5,
    "healMaxHpRate": 0,
}
WEAPON_DEFINITIONS = {
    "best-sword": {"blueprintId": "best-sword-blueprint", "name": "全村最好的剑", "damageType": "blade", "damageTypeName": "利刃伤害", "rarity": "ordinary"},
    "best-magic-wand": {"blueprintId": "best-magic-wand-blueprint", "name": "全村最好的魔法杖", "damageType": "magic", "damageTypeName": "魔法伤害", "rarity": "ordinary"},
    "best-hammer": {"blueprintId": "best-hammer-blueprint", "name": "全村最好的锤", "damageType": "blunt", "damageTypeName": "钝器伤害", "rarity": "ordinary"},
    "best-bow": {"blueprintId": "best-bow-blueprint", "name": "全村最好的弓", "damageType": "ranged", "damageTypeName": "远程伤害", "rarity": "ordinary"},
    "road-warden-sword": {"blueprintId": "road-warden-sword-blueprint", "name": "守路人之剑", "damageType": "blade", "damageTypeName": "利刃伤害", "rarity": "advanced"},
    "wrong-answer-staff": {"blueprintId": "wrong-answer-staff-blueprint", "name": "错题法杖", "damageType": "magic", "damageTypeName": "魔法伤害", "rarity": "advanced"},
    "combo-dagger": {"blueprintId": "combo-dagger-blueprint", "name": "连击短剑", "damageType": "blade", "damageTypeName": "利刃伤害", "rarity": "advanced"},
    "precision-pistol": {"blueprintId": "precision-pistol-blueprint", "name": "精准手枪", "damageType": "ranged", "damageTypeName": "远程伤害", "rarity": "advanced"},
    "speed-staff": {"blueprintId": "speed-staff-blueprint", "name": "极速法杖", "damageType": "magic", "damageTypeName": "魔法伤害", "rarity": "advanced"},
    "fortune-sword": {"blueprintId": "fortune-sword-blueprint", "name": "招财剑", "damageType": "blade", "damageTypeName": "利刃伤害", "rarity": "advanced"},
    "armor-piercing-gun": {"blueprintId": "armor-piercing-gun-blueprint", "name": "穿甲弹枪", "damageType": "ranged", "damageTypeName": "远程伤害", "rarity": "advanced", "damageFormula": "weapon_only"},
    "counter-hammer": {"blueprintId": "counter-hammer-blueprint", "name": "反伤锤", "damageType": "blunt", "damageTypeName": "钝器伤害", "rarity": "advanced"},
    "fortune-staff": {"blueprintId": "fortune-staff-blueprint", "name": "招财法杖", "damageType": "magic", "damageTypeName": "魔法伤害", "rarity": "advanced"},
    "no-injury-blade": {"blueprintId": NO_INJURY_BLADE_BLUEPRINT_ID, "name": "无伤之刃1", "damageType": "blade", "damageTypeName": "利刃伤害", "rarity": "rare"},
    "no-injury-blade-2": {"blueprintId": "no-injury-blade-2-blueprint", "name": "无伤之刃2", "damageType": "blade", "damageTypeName": "利刃伤害", "rarity": "rare"},
    "cloud-piercing-bow": {"blueprintId": "cloud-piercing-bow-blueprint", "name": "穿云弓", "damageType": "ranged", "damageTypeName": "远程伤害", "rarity": "rare"},
    "time-blade": {"blueprintId": "time-blade-blueprint", "name": "时之刃", "damageType": "blade", "damageTypeName": "利刃伤害", "rarity": "rare"},
    "laser-gun": {"blueprintId": "laser-gun-blueprint", "name": "激光枪", "damageType": "ranged", "damageTypeName": "远程伤害", "rarity": "legendary"},
}
WEAPON_BLUEPRINTS = {item["blueprintId"]: (weapon_id, item) for weapon_id, item in WEAPON_DEFINITIONS.items()}
WEAPON_ITEM_ALIASES = {
    "guardian-sword": "road-warden-sword",
    "combo-short-sword": "combo-dagger",
    "swift-staff": "speed-staff",
    "piercing-rifle": "armor-piercing-gun",
}
WEAPON_BLUEPRINT_ALIASES = {
    f"{alias}-blueprint": f"{canonical}-blueprint"
    for alias, canonical in WEAPON_ITEM_ALIASES.items()
}
FIXED_WEAPON_IDS = frozenset({"best-sword", "best-magic-wand", "best-hammer", "best-bow"})
# Kept as an import compatibility alias for callers that used the retired
# level-based sword model.
MAX_SWORD_LEVEL = 4
ARMOR_SLOTS = ("head", "chest", "leftHand", "rightHand", "leftLeg", "rightLeg")
ARMOR_SLOT_ALIASES = {
    "left_hand": "leftHand", "right_hand": "rightHand",
    "left_leg": "leftLeg", "right_leg": "rightLeg",
    "left-hand": "leftHand", "right-hand": "rightHand",
    "left-leg": "leftLeg", "right-leg": "rightLeg",
}
BUSY_BATTLE_STATES = frozenset({"in_progress", "sync_pending"})


def _is_best_sword_asset(item_id: object) -> bool:
    value = str(item_id or "")
    return value == SWORD_ITEM_ID or value.startswith(f"{SWORD_ITEM_ID}-copy-")


def _weapon_definition_for_asset(item_id: object) -> tuple[str, dict] | None:
    value = str(item_id or "")
    base_id, separator, copy_suffix = value.partition("-copy-")
    canonical_id = WEAPON_ITEM_ALIASES.get(base_id, base_id)
    if canonical_id in WEAPON_DEFINITIONS:
        return canonical_id, WEAPON_DEFINITIONS[canonical_id]
    blueprint_id = WEAPON_BLUEPRINT_ALIASES.get(value, value)
    if blueprint_id in WEAPON_BLUEPRINTS:
        return WEAPON_BLUEPRINTS[blueprint_id]
    return None


def _is_no_injury_blade(item_id: object) -> bool:
    return str(item_id or "") == NO_INJURY_BLADE_ID


def _is_fixed_weapon(item_id: object) -> bool:
    value = str(item_id or "")
    return value in FIXED_WEAPON_IDS or any(value.startswith(f"{weapon_id}-copy-") for weapon_id in FIXED_WEAPON_IDS)


def _progress_snapshot(raw: object, *, default_max_level: int = 2, default_runs_required: int = 5) -> dict:
    value = raw if isinstance(raw, Mapping) else {}
    max_level = max(0, _integer(value.get("maxLevel", value.get("max_level", default_max_level))))
    level = max(0, _integer(value.get("level")))
    if max_level:
        level = min(max_level, level)
    required = max(0, _integer(value.get("runsRequired", value.get("runs_required", value.get("upgradeRequirement", value.get("upgrade_requirement", default_runs_required))))))
    runs = max(0, _integer(value.get("successfulRuns", value.get("successful_runs", value.get("upgradeProgress", value.get("upgrade_progress", 0))))))
    if required:
        runs = min(required, runs)
    remaining = max(0, required - runs)
    ready = (not max_level or level < max_level) and (bool(value.get("upgradeReady", value.get("upgrade_ready", False))) or (required > 0 and remaining == 0))
    return {"level": level, "maxLevel": max_level, "successfulRuns": runs, "runsRequired": required,
            "runsRemaining": remaining, "upgradeReady": ready}


def _balance(balances: object, resource_key: str, aliases: tuple[str, ...], fallback: object = 0) -> int:
    """Prefer keyed cloud balances; compatibility fields are fallback only."""
    if isinstance(balances, Mapping):
        for key in (resource_key, *aliases):
            if key in balances:
                return max(0, _integer(balances[key]))
    return max(0, _integer(fallback))


def fixed(value: object, default: float = 0.0) -> float:
    """Return a non-negative number rounded to the service's two decimals."""
    try:
        number = Decimal(str(value))
        if not number.is_finite():
            raise InvalidOperation
        number = max(Decimal("0"), number).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return int(number) if number == number.to_integral() else float(number)
    except (InvalidOperation, TypeError, ValueError, OverflowError):
        return default


def normalize_slot(value: object) -> str | None:
    if value is None:
        return None
    slot = ARMOR_SLOT_ALIASES.get(str(value), str(value))
    return slot if slot in ARMOR_SLOTS or slot in {"weapon", "card"} else None


def _normalize_armor_effects(raw: object) -> dict | None:
    """Normalize the contract v5 fixed-shape effect object for armor assets."""
    if not isinstance(raw, Mapping):
        raw = {}
    effects = {}
    for field, default in ARMOR_EFFECT_DEFAULTS.items():
        snake_field = _snake(field)
        value = raw.get(field, raw.get(snake_field, default))
        if field == "healEveryCorrectCount":
            effects[field] = _nonnegative_integer(value, default)
        else:
            effects[field] = fixed(value, default)
    return effects


def _normalize_armor_exchange_item(raw: Mapping) -> dict:
    item_id = raw.get("itemId", raw.get("item_id"))
    name = raw.get("name")
    rarity = raw.get("rarity")
    slot = normalize_slot(raw.get("slot"))
    armor_hp_bonus = raw.get("armorHpBonus", raw.get("armor_hp_bonus"))
    return {
        "itemId": str(item_id or ""),
        "name": str(name or item_id or ""),
        "rarity": str(rarity or "ordinary"),
        "category": "armor",
        "slot": slot or "",
        "armorHpBonus": None if armor_hp_bonus is None else fixed(armor_hp_bonus),
        "armorEffects": _normalize_armor_effects(raw.get("armorEffects", raw.get("armor_effects"))),
    }


def normalize_equipment_snapshot(raw: Mapping | None) -> dict:
    value = raw if isinstance(raw, Mapping) else {}
    owned = value.get("ownedItemIds", value.get("owned_item_ids", []))
    owned = owned if isinstance(owned, list) else []
    owned_ids = [str(item) for item in owned if item is not None]
    slots_raw = value.get("equippedSlots", value.get("equipped_slots", {}))
    slots_raw = slots_raw if isinstance(slots_raw, Mapping) else {}
    slots = {slot: None for slot in (*ARMOR_SLOTS, "weapon", "card")}
    for key, item_id in slots_raw.items():
        slot = normalize_slot(key)
        if slot in slots:
            slots[slot] = str(item_id) if item_id is not None else None
    secondary_raw = value.get("secondaryWeaponIds", value.get("secondary_weapon_ids", []))
    secondary_raw = secondary_raw if isinstance(secondary_raw, list) else []
    secondary_ids = [str(item_id) if item_id not in (None, "") else None for item_id in secondary_raw[:2]]
    secondary_ids.extend([None] * (2 - len(secondary_ids)))

    assets = []
    seen_asset_ids = set()
    exhausted_weapon_ids = set()
    for key in ("assets", "items", "ownedItems", "owned_items", "ownedArmor", "owned_armor", "ownedCards", "owned_cards"):
        group = value.get(key)
        if not isinstance(group, list):
            continue
        for item in group:
            if not isinstance(item, Mapping):
                continue
            asset_input = item
            if key in {"ownedArmor", "owned_armor"} and not item.get("kind"):
                asset_input = {**item, "kind": "armor"}
            elif key in {"ownedCards", "owned_cards"} and not item.get("kind"):
                asset_input = {**item, "kind": "card"}
            asset = normalize_asset(asset_input)
            if asset["itemId"] and asset["itemId"] in seen_asset_ids:
                continue
            if asset["itemId"]:
                seen_asset_ids.add(asset["itemId"])
            if (
                asset["kind"] == "weapon"
                and asset["durability"] == 0
                and any(key in item for key in ("durability", "durabilityRemaining", "durability_remaining"))
            ):
                exhausted_weapon_ids.add(asset["itemId"])
            assets.append(asset)
    if exhausted_weapon_ids:
        assets = [asset for asset in assets if asset["itemId"] not in exhausted_weapon_ids]
        owned_ids = [item_id for item_id in owned_ids if item_id not in exhausted_weapon_ids]
        for slot, item_id in slots.items():
            if item_id in exhausted_weapon_ids:
                slots[slot] = None
        secondary_ids = [None if item_id in exhausted_weapon_ids else item_id for item_id in secondary_ids]

    raw_progress_by_id = value.get("blueprintProgressById", value.get("blueprint_progress_by_id", {}))
    blueprint_progress = {
        str(blueprint_id): _progress_snapshot(progress)
        for blueprint_id, progress in raw_progress_by_id.items()
    } if isinstance(raw_progress_by_id, Mapping) else {}
    for asset in assets:
        blueprint_id = asset.get("blueprintId")
        if blueprint_id and blueprint_id not in blueprint_progress and asset.get("blueprintProgress", {}).get("runsRequired"):
            blueprint_progress[blueprint_id] = asset["blueprintProgress"]
    legacy_blade_progress = value.get("noInjuryBladeProgress", value.get("no_injury_blade_progress"))
    blade_progress = blueprint_progress.get(NO_INJURY_BLADE_BLUEPRINT_ID)
    if blade_progress is None:
        blade_progress = _progress_snapshot(legacy_blade_progress)
        blueprint_progress[NO_INJURY_BLADE_BLUEPRINT_ID] = blade_progress
    for asset in assets:
        blueprint_id = asset.get("blueprintId")
        progress = blueprint_progress.get(blueprint_id) if blueprint_id else None
        if progress is not None:
            asset["blueprintProgress"] = progress
            asset["level"] = progress["level"]
            asset["upgradeProgress"] = progress["successfulRuns"]
            asset["upgradeRunsRemaining"] = progress["runsRemaining"]
            asset["upgradeReady"] = progress["upgradeReady"]
    for asset in assets:
        if asset["itemId"] == NO_INJURY_BLADE_ID and not asset["blueprintProgress"]["runsRequired"]:
            asset["blueprintProgress"] = blade_progress
            asset["upgradeProgress"] = blade_progress["successfulRuns"]
            asset["upgradeRunsRemaining"] = blade_progress["runsRemaining"]
            asset["upgradeReady"] = blade_progress["upgradeReady"]

    has_equipment_state = any(key in value for key in (
        "equippedSlots", "equipped_slots", "equippedArmorIds", "equipped_armor_ids",
        "equippedWeaponId", "equipped_weapon_id", "equippedCardId", "equipped_card_id",
        "secondaryWeaponIds", "secondary_weapon_ids",
    ))
    equipped_ids = {str(item_id) for item_id in slots.values() if item_id is not None}
    equipped_ids.update(item_id for item_id in secondary_ids if item_id is not None)
    armor_ids = value.get("equippedArmorIds", value.get("equipped_armor_ids", []))
    if isinstance(armor_ids, list):
        equipped_ids.update(str(item_id) for item_id in armor_ids if item_id is not None)
    for key in ("equippedWeaponId", "equipped_weapon_id", "equippedCardId", "equipped_card_id"):
        item_id = value.get(key)
        if item_id is not None and str(item_id) not in exhausted_weapon_ids:
            equipped_ids.add(str(item_id))
    if has_equipment_state:
        for asset in assets:
            asset["equipped"] = asset["itemId"] in equipped_ids

    fragments = value.get("fragmentsBySlot", value.get("fragments_by_slot", value.get("fragments", {})))
    fragments = fragments if isinstance(fragments, Mapping) else {}
    normalized_fragments = {normalize_slot(key): max(0, _integer(val)) for key, val in fragments.items()
                            if normalize_slot(key) in ARMOR_SLOTS}
    resources = value.get("resources") if isinstance(value.get("resources"), Mapping) else {}
    raw_balances = value.get("balances")
    if not isinstance(raw_balances, Mapping):
        raw_balances = resources.get("balances")
    raw_rarity_fragments = value.get("armorFragmentsByRarity", value.get("armor_fragments_by_rarity", {}))
    if not isinstance(raw_rarity_fragments, Mapping) and isinstance(raw_balances, Mapping):
        raw_rarity_fragments = {str(key).split(":", 1)[1]: val for key, val in raw_balances.items()
                                if str(key).startswith("armor_fragments:")}
    raw_rarity_fragments = raw_rarity_fragments if isinstance(raw_rarity_fragments, Mapping) else {}
    armor_fragments_by_rarity = {rarity: max(0, _integer(raw_rarity_fragments.get(rarity)))
                                 for rarity in ("ordinary", "advanced", "rare", "legendary")}
    weapon_source = value.get("weaponFragments", value.get("weapon_fragments"))
    if weapon_source is None and isinstance(raw_balances, Mapping):
        weapon_source = raw_balances.get("weapon_fragments", raw_balances.get("weaponFragments", 0))
    weapon_fragments = max(0, _integer(weapon_source))
    blueprint_ids = value.get("ownedBlueprintIds", value.get("owned_blueprint_ids", []))
    blueprint_ids = blueprint_ids if isinstance(blueprint_ids, list) else []
    blueprint_ids = [WEAPON_BLUEPRINT_ALIASES.get(str(item), str(item))
                     for item in blueprint_ids if item is not None]
    # A blueprint is an unlock, not a consumable asset. Accept the explicit
    # boolean form used by cloud snapshots as well as an owned-id list.
    blueprint_set = {str(item) for item in blueprint_ids if item is not None}
    blueprint_unlocked = bool(value.get("bestSwordBlueprintUnlocked", value.get("best_sword_blueprint_unlocked", False)))
    blueprint_unlocked = blueprint_unlocked or SWORD_BLUEPRINT_ID in blueprint_set or SWORD_BLUEPRINT_ID in set(owned_ids)
    if blueprint_unlocked and SWORD_BLUEPRINT_ID not in blueprint_set:
        blueprint_ids = [*blueprint_ids, SWORD_BLUEPRINT_ID]
    no_injury_blueprint_unlocked = bool(value.get("noInjuryBladeBlueprintUnlocked", value.get("no_injury_blade_blueprint_unlocked", False)))
    no_injury_blueprint_unlocked = no_injury_blueprint_unlocked or NO_INJURY_BLADE_BLUEPRINT_ID in blueprint_set or NO_INJURY_BLADE_BLUEPRINT_ID in set(owned_ids)
    if no_injury_blueprint_unlocked and NO_INJURY_BLADE_BLUEPRINT_ID not in blueprint_set:
        blueprint_ids = [*blueprint_ids, NO_INJURY_BLADE_BLUEPRINT_ID]
    certificates = _balance(
        raw_balances,
        "no_injury_certificates",
        ("noInjuryCertificates",),
        value.get("noInjuryCertificates", value.get("no_injury_certificates", resources.get("noInjuryCertificates", resources.get("no_injury_certificates", 0)))),
    )
    completion_certificates = _balance(
        raw_balances,
        "completion_certificates",
        ("completionCertificates",),
        value.get("completionCertificates", value.get("completion_certificates", resources.get("completionCertificates", resources.get("completion_certificates", 0)))),
    )
    all_blueprint_ids = list(dict.fromkeys([
        *(str(item) for item in blueprint_ids if item is not None),
        *(asset["blueprintId"] for asset in assets if asset.get("blueprintId") and (asset["kind"] == "blueprint" or asset["itemId"] in WEAPON_BLUEPRINTS)),
    ]))
    max_hp_bonus = value.get("maxHpBonus", value.get("max_hp_bonus"))
    if max_hp_bonus is None:
        max_hp_bonus = sum(
            asset["maxHpBonus"] for asset in assets
            if asset["equipped"] and asset["kind"] == "armor"
        )
    armor_exchange_catalog = value.get("armorExchangeCatalog", value.get("armor_exchange_catalog", []))
    armor_exchange_catalog = armor_exchange_catalog if isinstance(armor_exchange_catalog, list) else []
    return {
        "ownedItemIds": owned_ids,
        "equippedSlots": slots,
        "secondaryWeaponIds": secondary_ids,
        "assets": assets,
        "fragments": normalized_fragments,
        "fragmentsBySlot": normalized_fragments,
        "armorFragmentsByRarity": armor_fragments_by_rarity,
        "armorExchangeCatalog": [_normalize_armor_exchange_item(item) for item in armor_exchange_catalog
                                 if isinstance(item, Mapping)],
        "assetConfigRevision": _nonnegative_integer(value.get("assetConfigRevision", value.get("asset_config_revision"))),
        "weaponFragments": weapon_fragments,
        "noInjuryCertificates": certificates,
        "completionCertificates": completion_certificates,
        "blueprintProgressById": blueprint_progress,
        "maxHpBonus": fixed(max_hp_bonus),
        "noInjuryBladeBlueprintUnlocked": no_injury_blueprint_unlocked,
        "noInjuryBladeProgress": blade_progress,
        "bestSwordBlueprintUnlocked": blueprint_unlocked,
        "ownedBlueprintIds": all_blueprint_ids,
        "revision": max(0, _integer(value.get("revision"))),
    }


def normalize_weapon_loadout(raw: Mapping | None) -> dict:
    """Normalize a server-owned v7 run loadout without changing its contents.

    A run may retain weapons whose account durability reached zero at start;
    those frozen rows are deliberately not filtered here.
    """
    value = raw if isinstance(raw, Mapping) else {}
    main_id = value.get("mainWeaponId", value.get("main_weapon_id"))
    secondary = value.get("secondaryWeaponIds", value.get("secondary_weapon_ids", []))
    carried = value.get("carriedWeaponIds", value.get("carried_weapon_ids"))
    current = value.get("currentWeaponId", value.get("current_weapon_id"))
    rows = value.get("weapons", [])
    weapons = []
    if isinstance(rows, list):
        for raw_weapon in rows:
            if not isinstance(raw_weapon, Mapping):
                continue
            item_id = raw_weapon.get("itemId", raw_weapon.get("item_id"))
            weapons.append({
                "itemId": str(item_id or ""),
                "damageType": _optional_text(raw_weapon.get("damageType", raw_weapon.get("damage_type"))),
                "power": fixed(raw_weapon.get("power")),
                "durabilityAtStart": _nonnegative_integer(raw_weapon.get("durabilityAtStart", raw_weapon.get("durability_at_start"))),
                "durabilityAfterStart": _nonnegative_integer(raw_weapon.get("durabilityAfterStart", raw_weapon.get("durability_after_start"))),
                "skills": _copy_json_value(raw_weapon.get("skills", [])) if isinstance(raw_weapon.get("skills", []), list) else [],
                "skillState": _copy_json_value(raw_weapon.get("skillState", raw_weapon.get("skill_state", {}))),
            })
    return {
        "mainWeaponId": str(main_id) if main_id not in (None, "") else None,
        "secondaryWeaponIds": _string_ids(secondary),
        "carriedWeaponIds": _string_ids(carried) if carried is not None else _string_ids(
            ([main_id] if main_id not in (None, "") else []) + (secondary if isinstance(secondary, list) else [])
        ),
        "currentWeaponId": str(current) if current not in (None, "") else None,
        "weapons": weapons,
    }


def validate_weapon_loadout(raw: Mapping | None, equipment_snapshot: Mapping | None = None) -> dict:
    """Validate a new-run weapon selection; this never spends durability."""
    value = raw if isinstance(raw, Mapping) else {}
    main_raw = value.get("mainWeaponId", value.get("main_weapon_id"))
    if main_raw is not None and (not isinstance(main_raw, str) or not main_raw.strip()):
        return _error("VALIDATION_ERROR", "mainWeaponId must be a non-empty string or null")
    main = main_raw.strip() if isinstance(main_raw, str) else None
    secondary_raw = value.get("secondaryWeaponIds", value.get("secondary_weapon_ids", []))
    if not isinstance(secondary_raw, list):
        return _error("VALIDATION_ERROR", "secondaryWeaponIds must be a list")
    if any(not isinstance(item, str) or not item.strip() for item in secondary_raw):
        return _error("VALIDATION_ERROR", "each secondary weapon id must be a non-empty string")
    secondary = [item.strip() for item in secondary_raw]
    selected = ([main] if main else []) + secondary
    if len(secondary) > 2 or len(selected) > 3 or any(not item for item in selected):
        return _error("VALIDATION_ERROR", "a loadout may contain at most one main and two secondary weapons")
    if len(set(selected)) != len(selected):
        return _error("VALIDATION_ERROR", "weapon loadout cannot contain duplicates")
    if equipment_snapshot is not None:
        snapshot = normalize_equipment_snapshot(equipment_snapshot)
        available = {asset["itemId"]: asset for asset in snapshot["assets"] if asset["kind"] == "weapon"}
        for item_id in selected:
            asset = available.get(item_id)
            if item_id not in snapshot["ownedItemIds"] or asset is None:
                return _error("VALIDATION_ERROR", "selected weapon is not owned")
            if asset["durability"] <= 0:
                return _error("VALIDATION_ERROR", "selected weapon has no durability")
    return {"ok": True, "data": {"mainWeaponId": main, "secondaryWeaponIds": secondary}, "error": None}


def _string_ids(value: object) -> list[str]:
    return [str(item) for item in value if item not in (None, "")]


def _optional_text(value: object) -> str | None:
    return str(value) if value is not None and str(value) else None


def _copy_json_value(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _copy_json_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_copy_json_value(item) for item in value]
    return value


def normalize_asset(raw: Mapping) -> dict:
    item_id = str(raw.get("itemId") or raw.get("item_id") or raw.get("assetId") or raw.get("asset_id") or "")
    blade = _is_no_injury_blade(item_id)
    best_sword = _is_best_sword_asset(item_id)
    weapon_definition = _weapon_definition_for_asset(item_id)
    best_weapon = weapon_definition is not None and not item_id.endswith("-blueprint")
    blueprint_id = str(raw.get("blueprintId") or raw.get("blueprint_id") or (weapon_definition[1]["blueprintId"] if weapon_definition else ""))
    raw_progress = raw.get("blueprintProgress", raw.get("blueprint_progress"))
    if raw_progress is None:
        raw_progress = {"level": raw.get("level", 0), "successfulRuns": raw.get("upgradeProgress", raw.get("upgrade_progress", 0)), "upgradeReady": raw.get("upgradeReady", raw.get("upgrade_ready", False))}
    progress = _progress_snapshot(raw_progress)
    raw_kind = str(raw.get("kind") or raw.get("assetKind") or raw.get("asset_kind") or "").lower()
    category = str(raw.get("category") or "").lower()
    if raw_kind in {"equipment", "item"} and category in {"armor", "weapon", "card"}:
        raw_kind = category
    elif not raw_kind and category in {"armor", "weapon", "card", "blueprint"}:
        raw_kind = category
    kind = "blueprint" if raw_kind == "blueprint" or item_id.endswith("-blueprint") else "weapon" if blade or best_weapon else raw_kind or "armor"
    level = progress["level"] if weapon_definition else max(0, _integer(raw.get("level")))
    slot = normalize_slot(raw.get("slot"))
    definition = weapon_definition[1] if weapon_definition else None
    rarity = str(raw.get("rarity") or (definition.get("rarity") if definition else None) or ("advanced" if raw.get("advanced") else "ordinary"))
    hearts = fixed(raw.get("whiteHearts", raw.get("white_hearts", raw.get("whiteHeart", raw.get("white_heart", 0)))))
    raw_hearts_display = raw.get("whiteHeartsDisplay", raw.get("white_hearts_display"))
    display = str(raw_hearts_display) if str(raw_hearts_display or "") in {"1/2", "1/3"} else str(hearts)
    hp_bonus_raw = raw.get("armorHpBonus", raw.get("armor_hp_bonus"))
    if hp_bonus_raw is None:
        hp_bonus_raw = raw.get("maxHpBonus", raw.get("max_hp_bonus"))
    # Armor HP is a catalog attribute supplied by the cloud. Rarity and item
    # naming do not grant HP to newly managed assets.
    hp_bonus = fixed(hp_bonus_raw) if kind == "armor" and hp_bonus_raw is not None else 0
    raw_effects = raw.get("armorEffects", raw.get("armor_effects"))
    armor_effects = _normalize_armor_effects(raw_effects) if kind == "armor" else None
    fixed_weapon = _is_fixed_weapon(item_id) or best_sword
    if fixed_weapon:
        # Legacy swords had no durability field and receive the new four-use
        # allowance once. Future snapshots retain the server-confirmed value,
        # including zero after the weapon is exhausted.
        has_durability = any(key in raw for key in ("durability", "durabilityRemaining", "durability_remaining"))
        durability = max(0, _integer(raw.get("durability", raw.get("durabilityRemaining", raw.get("durability_remaining", SWORD_DURABILITY))))) if has_durability else SWORD_DURABILITY
    else:
        durability = max(0, _integer(raw.get("durability", raw.get("durabilityRemaining", 0))))
    power_bonus = SWORD_POWER if fixed_weapon else fixed(raw.get("powerBonus", raw.get("power_bonus", 0)))
    damage_type = raw.get("damageType", raw.get("damage_type", definition.get("damageType") if definition else None))
    damage_formula = raw.get("damageFormula", raw.get("damage_formula", definition.get("damageFormula", "combined") if definition else None))
    skill_parameters = raw.get("skillParameters", raw.get("skill_parameters", {}))
    if not isinstance(skill_parameters, Mapping):
        skill_parameters = {}
    max_level = progress["maxLevel"] if weapon_definition else max(0, _integer(raw.get("maxLevel", raw.get("max_level", 0))))
    upgradeable = raw.get("upgradeable")
    if upgradeable is None:
        upgradeable = bool(weapon_definition and item_id != SWORD_ITEM_ID and level < max_level)
    return {
        "itemId": item_id,
        "assetId": item_id,
        "name": str(raw.get("name") or raw.get("title") or (definition["name"] if definition else item_id)),
        "kind": kind,
        "slot": slot,
        "rarity": "rare" if blade else rarity if rarity in {"ordinary", "advanced", "rare", "legendary"} else "ordinary",
        "blueprintId": blueprint_id or None,
        "blueprintProgress": progress if weapon_definition else {"level": 0, "maxLevel": 0, "successfulRuns": 0, "runsRequired": 0, "runsRemaining": 0, "upgradeReady": False},
        "glowKey": str(raw.get("glowKey") or raw.get("glow_key") or rarity),
        "level": level,
        "powerBonus": power_bonus,
        "durability": durability,
        "durabilityRemaining": durability,
        "maxDurability": SWORD_DURABILITY if fixed_weapon else max(0, _integer(raw.get("maxDurability", raw.get("max_durability", durability)))),
        "damageType": str(damage_type or "") or None,
        "damageTypeName": definition["damageTypeName"] if definition else None,
        "damageFormula": str(damage_formula) if damage_formula is not None else None,
        "attackPower": fixed(raw.get("attackPower", raw.get("attack_power", raw.get("weaponAttackPower", raw.get("weapon_attack_power", power_bonus))))),
        "activeSkill": raw.get("activeSkill", raw.get("active_skill")),
        "passiveSkill": raw.get("passiveSkill", raw.get("passive_skill")),
        "skillParameters": dict(skill_parameters),
        "maxLevel": max_level,
        "upgradeable": bool(upgradeable),
        "upgradeProgress": progress["successfulRuns"] if weapon_definition else max(0, _integer(raw.get("upgradeProgress", raw.get("upgrade_progress", 0)))),
        "upgradeRequirement": progress["runsRequired"] if weapon_definition else max(0, _integer(raw.get("upgradeRequirement", raw.get("upgrade_requirement", 0)))),
        "upgradeRunsRemaining": progress["runsRemaining"] if weapon_definition else max(0, _integer(raw.get("upgradeRunsRemaining", raw.get("upgrade_runs_remaining", 0)))),
        "upgradeReady": progress["upgradeReady"] if weapon_definition else bool(raw.get("upgradeReady", raw.get("upgrade_ready", False))),
        "maxHpBonus": hp_bonus,
        "armorEffects": armor_effects,
        "whiteHearts": hearts,
        "whiteHeartsDisplay": display,
        "equipped": bool(raw.get("equipped")),
    }


def sword_power(level: object = 0) -> float:
    """Return the fixed power of the best sword (argument kept for compatibility)."""
    return SWORD_POWER


def armor_white_hearts(snapshot: Mapping | None) -> float:
    value = normalize_equipment_snapshot(snapshot)
    total = Decimal("0")
    for asset in value["assets"]:
        if asset["equipped"] and asset["kind"] == "armor":
            total += Decimal(str(asset["whiteHearts"]))
    return fixed(total)


def white_hearts_display(snapshot: Mapping | None) -> str:
    """Render equipped armor hearts exactly while numeric totals stay fixed-point."""
    value = normalize_equipment_snapshot(snapshot)
    total = Fraction(0, 1)
    for asset in value["assets"]:
        if not asset["equipped"] or asset["kind"] != "armor":
            continue
        if asset["whiteHeartsDisplay"] == "1/2":
            total += Fraction(1, 2)
        elif asset["whiteHeartsDisplay"] == "1/3":
            total += Fraction(1, 3)
        else:
            total += Fraction(str(asset["whiteHearts"]))
    return str(total.numerator) if total.denominator == 1 else f"{total.numerator}/{total.denominator}"


def can_modify(battle_status: object) -> bool:
    return str(battle_status or "") not in BUSY_BATTLE_STATES


def _snake(value: str) -> str:
    return "".join(f"_{char.lower()}" if char.isupper() else char for char in value)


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


def _error(code: str, message: str) -> dict:
    return {"ok": False, "data": None, "error": {"code": code, "message": message, "retryable": False, "requestId": "local-validation"}}


class EquipmentAdapter:
    """Thin validation/normalization boundary around cloud equipment commands."""

    def __init__(self, cloud: Any, *, battle_status: str = "", snapshot: Mapping | None = None) -> None:
        self.cloud = cloud
        self.battle_status = battle_status
        self.snapshot = normalize_equipment_snapshot(snapshot) if snapshot is not None else None

    def _call(self, name: str, *args: object, **kwargs: object) -> dict:
        method = getattr(self.cloud, name, None)
        if method is None:
            return _error("UPSTREAM_UNAVAILABLE", f"equipment cloud command {name} is unavailable")
        result = method(*args, **kwargs)
        if isinstance(result, Mapping) and "ok" in result:
            if result.get("ok") and isinstance(result.get("data"), Mapping):
                return {**result, "data": normalize_equipment_snapshot(result["data"])}
            return dict(result)
        return {"ok": True, "data": normalize_equipment_snapshot(result), "error": None}

    def getSnapshot(self) -> dict:
        return self._call("get_equipment_snapshot")

    def equip(self, item_id: str, slot: str, clientRequestId: str, expectedRevision: int) -> dict:
        normalized = normalize_slot(slot)
        if normalized is None or not item_id or not clientRequestId or expectedRevision is None:
            return _error("VALIDATION_ERROR", "a valid item, slot, request id and revision are required")
        return self._mutate("equip_asset", item_id, normalized, clientRequestId, expectedRevision)

    def unequip(self, slot: str, clientRequestId: str, expectedRevision: int) -> dict:
        normalized = normalize_slot(slot)
        if normalized is None:
            return _error("VALIDATION_ERROR", "a valid slot is required")
        return self._mutate("unequip_asset", normalized, clientRequestId, expectedRevision)

    def setSecondaryWeapon(self, slotIndex: int, itemId: str | None, clientRequestId: str, expectedRevision: int) -> dict:
        if (not isinstance(slotIndex, int) or isinstance(slotIndex, bool) or slotIndex not in (0, 1)
                or (itemId is not None and (not isinstance(itemId, str) or not itemId.strip()))
                or not isinstance(clientRequestId, str) or not clientRequestId.strip()
                or not isinstance(expectedRevision, int) or isinstance(expectedRevision, bool) or expectedRevision < 0):
            return _error("VALIDATION_ERROR", "slotIndex, itemId, clientRequestId and revision are invalid")
        if not can_modify(self.battle_status):
            return _error("INVALID_STATE", "equipment cannot change during an active dungeon")
        method = getattr(self.cloud, "set_secondary_weapon", None)
        if method is None:
            return _error("UPSTREAM_UNAVAILABLE", "equipment cloud command set_secondary_weapon is unavailable")
        result = method(slotIndex, itemId, clientRequestId, expectedRevision)
        if isinstance(result, Mapping) and "ok" in result:
            if result.get("ok") and isinstance(result.get("data"), Mapping):
                return {**result, "data": normalize_equipment_snapshot(result["data"])}
            return dict(result)
        return {"ok": True, "data": normalize_equipment_snapshot(result), "error": None}

    def set_secondary_weapon(self, slot_index: int, item_id: str | None, client_request_id: str, expected_revision: int) -> dict:
        return self.setSecondaryWeapon(slot_index, item_id, client_request_id, expected_revision)

    def upgrade(self, item_id: str, clientRequestId: str, expectedRevision: int) -> dict:
        if not item_id or not clientRequestId:
            return _error("VALIDATION_ERROR", "item_id and clientRequestId are required")
        if str(item_id) == SWORD_ITEM_ID:
            return _error("VALIDATION_ERROR", "the best sword is no longer upgradeable")
        return self._mutate("upgrade_asset", item_id, clientRequestId, expectedRevision)

    def forge(self, item_id: str, rarity: str, clientRequestId: str, expectedRevision: int) -> dict:
        item_id, rarity = str(item_id or ""), str(rarity or "")
        if not item_id or rarity not in ARMOR_RARITIES or not clientRequestId or expectedRevision is None:
            return _error("VALIDATION_ERROR", "a target armor item, matching rarity, request id and revision are required")
        return self._mutate("forge_asset", item_id, rarity, clientRequestId, expectedRevision)

    def forgeArmor(self, item_id: str, rarity: str, clientRequestId: str, expectedRevision: int) -> dict:
        """Contract-named alias for the cloud-backed armor exchange command."""
        return self.forge(item_id, rarity, clientRequestId, expectedRevision)

    def disassemble(self, item_id: str, clientRequestId: str, expectedRevision: int) -> dict:
        item_id = str(item_id or "")
        if not item_id or not clientRequestId or expectedRevision is None:
            return _error("VALIDATION_ERROR", "itemId, clientRequestId and revision are required")
        return self._mutate("disassemble_asset", item_id, clientRequestId, expectedRevision)

    def dismantle(self, item_id: str, clientRequestId: str, expectedRevision: int) -> dict:
        return self.disassemble(item_id, clientRequestId, expectedRevision)

    def forgeWeapon(self, item_id: str, clientRequestId: str, expectedRevision: int) -> dict:
        """Request a weapon craft; cloud validates ownership and materials."""
        item_id = WEAPON_ITEM_ALIASES.get(str(item_id), str(item_id))
        weapon = WEAPON_DEFINITIONS.get(item_id)
        if weapon is None or not clientRequestId or expectedRevision is None:
            return _error("VALIDATION_ERROR", "itemId, clientRequestId and revision are required")
        return self._mutate("forge_weapon", item_id, clientRequestId, expectedRevision)

    def _mutate(self, command: str, *args: object) -> dict:
        if not can_modify(self.battle_status):
            return _error("INVALID_STATE", "equipment cannot change during an active dungeon")
        if (
            len(args) < 3
            or any(not isinstance(arg, str) or not arg.strip() for arg in args[:-2])
            or not isinstance(args[-2], str)
            or not args[-2].strip()
            or not isinstance(args[-1], int)
            or isinstance(args[-1], bool)
            or args[-1] < 0
        ):
            return _error("VALIDATION_ERROR", "equipment command requires a target, request id and revision")
        return self._call(command, *args)
