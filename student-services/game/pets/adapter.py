"""Pet projection and command-boundary helpers.

The functions in this module never debit coins or grant an asset.  They
validate a command against a cloud snapshot and return the projection that a
cloud transaction response may be applied to.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime


PET_ITEM_ID = "schrodinger"
PET_NAME = "薛定谔"
BAJIE_ITEM_ID = "bajie"
BAJIE_NAME = "八戒"
PET_PRICE = 1000
UPGRADE_PRICE = 500
FEED_HUNGER_BONUS = 40
BAJIE_FEED_HUNGER_BONUS = 20
MAX_LEVEL = 4
BAJIE_MAX_LEVEL = 3
MAX_HUNGER = 100
BAJIE_MAX_HUNGER = 100
HUNGER_DECAY_PER_DAY = 0
BAJIE_HUNGER_DECAY_PER_DAY = 0
HUNGER_LOSS_ON_DUNGEON_CLEAR = 20
LOW_HUNGER_THRESHOLD = 50
UPGRADE_REQUIREMENT = 7
FOOD_RESOURCE_KEYS = ("mithril_ore", "salary_card", "cat_food", "phantom_fruit", "fairy_dew", "undead_residue")
PET_RARITIES = ("ordinary", "advanced", "rare", "legendary")


def _is_bajie(pet: Mapping | None) -> bool:
    value = pet if isinstance(pet, Mapping) else {}
    return str(value.get("assetId") or value.get("asset_id") or "") == BAJIE_ITEM_ID


def _pet_config(pet: Mapping | None) -> dict:
    if _is_bajie(pet):
        return {
            "name": BAJIE_NAME,
            "rarity": "rare",
            "basePower": 4,
            "powerPerLevel": 1,
            "activeSkill": "",
            "passiveSkill": "饱食度满时战力翻倍",
            "maxLevel": BAJIE_MAX_LEVEL,
            "maxHunger": BAJIE_MAX_HUNGER,
            "hungerGain": BAJIE_FEED_HUNGER_BONUS,
            "foodItemId": "mithril_ore",
            "foodItemName": "秘银矿",
            "hungerDecayPerDay": BAJIE_HUNGER_DECAY_PER_DAY,
            "upgradeable": True,
        }
    legacy_cat = str((pet or {}).get("assetId") or (pet or {}).get("asset_id") or "") == PET_ITEM_ID
    return {
        "name": PET_NAME,
        "rarity": "ordinary",
        "basePower": 3,
        "powerPerLevel": 0,
        "activeSkill": "",
        "passiveSkill": "",
        "maxLevel": 1,
        "maxHunger": MAX_HUNGER,
        "hungerGain": FEED_HUNGER_BONUS if legacy_cat else None,
        "foodItemId": "cat_food" if legacy_cat else None,
        "foodItemName": "猫粮" if legacy_cat else "",
        "hungerDecayPerDay": HUNGER_DECAY_PER_DAY,
        "upgradeable": False,
    }


def normalize_pet_snapshot(raw: Mapping | None) -> dict:
    value = raw if isinstance(raw, Mapping) else {}
    pets = value.get("ownedPets") if isinstance(value.get("ownedPets"), list) else value.get("owned_pets")
    if not isinstance(pets, list):
        # Some account snapshots expose the same confirmed assets in a shared
        # inventory list instead of the pet-specific projection.
        for key in ("assets", "ownedItems", "owned_items"):
            assets = value.get(key)
            if not isinstance(assets, list):
                continue
            pets = [item for item in assets if isinstance(item, Mapping) and _is_pet_asset(item)]
            if pets:
                break
    if not isinstance(pets, list) and isinstance(value.get("ownedPetIds", value.get("owned_pet_ids")), list):
        pets = [{"assetId": item} for item in value.get("ownedPetIds", value.get("owned_pet_ids"))]
    pets = pets if isinstance(pets, list) else []
    normalized = [normalize_pet(item) for item in pets if isinstance(item, Mapping)]
    active_id = value.get("activePetId") or value.get("active_pet_id")
    active = next((item for item in normalized if item["assetId"] == active_id), None)
    hunger = active["hunger"] if active is not None else value.get("hunger")
    low_hunger = (hunger is not None and _integer(hunger) < LOW_HUNGER_THRESHOLD)
    if active is None and hunger is None:
        low_hunger = bool(value.get("lowHunger", value.get("low_hunger", False)))
    food_balances = value.get("foodBalances", value.get("food_balances"))
    if not isinstance(food_balances, Mapping):
        food_balances = {}
    fragments = value.get("petFragmentsByRarity", value.get("pet_fragments_by_rarity"))
    normalized_balances = {}
    legacy_roast_balance = 0
    # Keep all cloud-provided food IDs, including IDs added in later releases.
    # If an alias and its canonical key coexist, prefer the canonical key.
    for key, amount in food_balances.items():
        if str(key) in {"roast-meat", "roast_meat"}:
            legacy_roast_balance += max(0, _integer(amount))
            continue
        canonical = _canonical_food_id(key)
        if canonical is not None and (canonical not in normalized_balances or str(key) == canonical):
            normalized_balances[canonical] = amount
    if "cat_food" not in normalized_balances:
        normalized_balances["cat_food"] = value.get("catFoodCount", value.get("cat_food_count", 0))
    legacy_roast = legacy_roast_balance + max(0, _integer(value.get("roastMeatCount", value.get("roast_meat_count", 0))))
    balance_source = {key: 0 for key in FOOD_RESOURCE_KEYS}
    balance_source.update(normalized_balances)
    # Old roast inventory remains usable as mithril ore, one unit for one.
    balance_source["mithril_ore"] = max(0, _integer(balance_source.get("mithril_ore"))) + legacy_roast
    food_balances = {key: max(0, _integer(amount)) for key, amount in balance_source.items()}
    fragments = _normalize_pet_fragments(fragments)
    return {
        "ownedPets": normalized,
        "ownedPetIds": [item["assetId"] for item in normalized],
        "activePetId": active_id,
        "hunger": min(active["maxHunger"] if active is not None else MAX_HUNGER, max(0, _integer(hunger))) if hunger is not None else None,
        "lowHunger": bool(low_hunger),
        "catFoodCount": food_balances["cat_food"],
        "roastMeatCount": 0,
        "foodBalances": food_balances,
        "petFragmentsByRarity": fragments,
        "petExchangeCatalog": _normalize_pet_exchange_catalog(value.get("petExchangeCatalog", value.get("pet_exchange_catalog"))),
        "race": str(active["race"] if active is not None else value.get("race") or ""),
        "skillId": str(active["skillId"] if active is not None else value.get("skillId", value.get("skill_id")) or ""),
        "skillState": dict(active["skillState"] if active is not None else value.get("skillState", value.get("skill_state", {})))
        if isinstance(active["skillState"] if active is not None else value.get("skillState", value.get("skill_state", {})), Mapping) else {},
        "hungerLossOnDungeonClear": max(0, _integer(
            active["hungerLossOnDungeonClear"] if active is not None else value.get("hungerLossOnDungeonClear", value.get("hunger_loss_on_dungeon_clear")),
            HUNGER_LOSS_ON_DUNGEON_CLEAR,
        )),
        "hungerDecayPerDay": 0,
        "revision": max(0, _integer(value.get("revision"))),
    }


def _is_pet_asset(raw: Mapping) -> bool:
    kind = str(raw.get("kind") or raw.get("assetKind") or raw.get("asset_kind") or "").lower()
    category = str(raw.get("category") or "").lower()
    return "pet" in kind or category == "pet"


def active_pet(snapshot: Mapping | None) -> dict | None:
    value = normalize_pet_snapshot(snapshot)
    active_id = value.get("activePetId")
    return next((item for item in value["ownedPets"] if item["assetId"] == active_id), None)


def normalize_pet(raw: Mapping) -> dict:
    asset_id = str(raw.get("assetId") or raw.get("asset_id") or "")
    config = _pet_config({"assetId": asset_id})
    max_level = max(1, _integer(raw.get("maxLevel", raw.get("max_level")), config["maxLevel"]))
    max_hunger = (BAJIE_MAX_HUNGER if asset_id == BAJIE_ITEM_ID else
                  max(1, _integer(raw.get("maxHunger", raw.get("max_hunger")), config["maxHunger"])))
    level = min(max_level, max(1, _integer(raw.get("level"), 1)))
    hunger = min(max_hunger, max(0, _integer(raw.get("hunger", raw.get("hunger_value")), max_hunger)))
    explicit_base = _number(raw.get("basePower", raw.get("base_power")))
    explicit_power = _number(raw.get("powerBonus", raw.get("power_bonus")))
    base_power = explicit_base if explicit_base is not None else (
        explicit_power if asset_id == PET_ITEM_ID and explicit_power is not None
        else float(config["basePower"]) + (level - 1) * float(config["powerPerLevel"])
        if asset_id in {PET_ITEM_ID, BAJIE_ITEM_ID}
        else explicit_power if explicit_power is not None else 3.0
    )
    stored_effective = _number(raw.get("effectivePower", raw.get("effective_power")))
    current_power = stored_effective if stored_effective is not None else (
        explicit_power if explicit_power is not None else _effective_pet_power(base_power, hunger, max_hunger, asset_id)
    )
    progress = max(0, _integer(raw.get("upgradeProgress", raw.get("upgrade_progress"))))
    upgradeable = bool(raw.get("upgradeable", config["upgradeable"]))
    requirement = max(0, _integer(raw.get("upgradeRequirement", raw.get("upgrade_requirement")),
                                  UPGRADE_REQUIREMENT if upgradeable else 0))
    remaining = max(0, max_level - level)
    raw_hunger_gain = raw.get("hungerGain", raw.get("hunger_gain"))
    hunger_gain = (max(0, _integer(raw_hunger_gain)) if raw_hunger_gain is not None
                   else config["hungerGain"])
    raw_food_item_id = raw.get("foodItemId", raw.get("food_item_id"))
    food_item_id = (_canonical_food_id(raw_food_item_id) if raw_food_item_id is not None
                    else config["foodItemId"])
    raw_food_item_name = raw.get("foodItemName", raw.get("food_item_name"))
    food_item_name = str(raw_food_item_name if raw_food_item_name is not None
                         else config["foodItemName"] or "")
    hunger_decay = 0
    return {
        "assetId": asset_id,
        "name": str(raw.get("name") or config["name"] if asset_id in {PET_ITEM_ID, BAJIE_ITEM_ID} else raw.get("name") or ""),
        "kind": str(raw.get("kind") or "pet"),
        "slot": str(raw.get("slot") or "pet"),
        "powerBonus": max(0, current_power),
        "effectivePower": max(0, current_power),
        "basePower": max(0, base_power),
        "equipped": bool(raw.get("equipped")),
        "level": level,
        "maxLevel": max_level,
        "rarity": str(raw.get("rarity") or config["rarity"]),
        "activeSkill": str(raw.get("activeSkill", raw.get("active_skill", config["activeSkill"])) or ""),
        "passiveSkill": str(raw.get("passiveSkill", raw.get("passive_skill", config["passiveSkill"])) or ""),
        "maxHunger": max_hunger,
        "hunger": hunger,
        "hungerGain": hunger_gain,
        "hungerDecayPerDay": hunger_decay,
        "hungerLossOnDungeonClear": max(0, _integer(raw.get("hungerLossOnDungeonClear", raw.get("hunger_loss_on_dungeon_clear")), HUNGER_LOSS_ON_DUNGEON_CLEAR)),
        "race": str(raw.get("race") or ""),
        "skillId": str(raw.get("skillId", raw.get("skill_id")) or ""),
        "skillState": dict(raw.get("skillState", raw.get("skill_state"))) if isinstance(raw.get("skillState", raw.get("skill_state")), Mapping) else {},
        "foodItemId": food_item_id,
        "foodItemName": food_item_name,
        "upgradeable": upgradeable,
        "upgradeProgress": progress,
        "upgradeRequirement": requirement,
        "upgradeRemaining": 0 if not upgradeable or level >= max_level else max(0, requirement - progress),
        "upgradeRunsRemaining": 0 if not upgradeable or level >= max_level else max(0, requirement - progress),
        "hungerDate": raw.get("hungerDate") or raw.get("hunger_date"),
    }


def _effective_pet_power(base_power: float, hunger: int, max_hunger: int, asset_id: str) -> float:
    if hunger <= 0:
        return 0.0
    if hunger < LOW_HUNGER_THRESHOLD:
        return base_power * 0.5
    if asset_id == BAJIE_ITEM_ID and hunger >= max_hunger:
        return base_power * 2
    return base_power


def pet_power(pet: Mapping | None) -> float:
    """Return configured base power while preserving legacy pet snapshots."""

    value = pet if isinstance(pet, Mapping) else {}
    level = min(BAJIE_MAX_LEVEL if _is_bajie(value) else MAX_LEVEL, max(1, _integer(value.get("level"), 1)))
    if _is_bajie(value):
        return float(3 + level)
    stored = _number(value.get("basePower", value.get("base_power", value.get("powerBonus", value.get("power_bonus")))))
    if stored is not None and stored > 0:
        return stored
    if level <= 1:
        return 3.0
    return (1.5, 2.0, 3.0)[min(level, MAX_LEVEL) - 2]


def effective_power(base_power: object, pet: Mapping | None, *, as_of: date | datetime | None = None) -> float:
    """Apply the pet's low-hunger battle modifier to a frozen base power."""

    try:
        base = max(0.0, float(base_power))
    except (TypeError, ValueError, OverflowError):
        base = 0.0
    if not isinstance(pet, Mapping) or not str(pet.get("assetId") or pet.get("asset_id") or ""):
        return base
    current = apply_hunger_decay(pet, as_of=as_of)
    power = pet_power(current)
    if current["hunger"] <= 0:
        return base
    modifier = 0.5 if current["hunger"] < LOW_HUNGER_THRESHOLD else 1.0
    return base + power * modifier


def apply_hunger_decay(pet: Mapping | None, *, as_of: date | datetime | None = None) -> dict:
    """Legacy compatibility alias; v7 never changes hunger based on date."""

    return normalize_pet(pet if isinstance(pet, Mapping) else {})


def set_active(snapshot: Mapping | None, pet_id: object, *, client_request_id: str = "", expected_revision: object = None,
              battle_status: str | None = None) -> dict:
    """Validate selecting an owned pet; the caller must submit the command upstream."""

    value = normalize_pet_snapshot(snapshot)
    error = _guard(value, client_request_id, expected_revision, battle_status)
    if error:
        return error
    selected = None if pet_id is None else str(pet_id)
    if selected is not None:
        pet = next((item for item in value["ownedPets"] if item["assetId"] == selected), None)
        if pet is None:
            return _failure("NOT_FOUND", "pet is not owned", client_request_id)
        pet = apply_hunger_decay(pet)
        if pet["hunger"] <= 0:
            return _failure("INVALID_STATE", "pet hunger is zero; feed it before battle", client_request_id)
    value["activePetId"] = selected
    value["revision"] += 1
    return _success(value, client_request_id)


def upgrade(snapshot: Mapping | None, pet_id: object, *, client_request_id: str = "", expected_revision: object = None,
            battle_status: str | None = None) -> dict:
    value = normalize_pet_snapshot(snapshot)
    error = _guard(value, client_request_id, expected_revision, battle_status)
    if error:
        return error
    pet = next((item for item in value["ownedPets"] if item["assetId"] == str(pet_id)), None)
    if pet is None:
        return _failure("NOT_FOUND", "pet is not owned", client_request_id)
    if not pet["upgradeable"]:
        return _failure("INVALID_STATE", "该宠物不提供升级", client_request_id)
    if pet["level"] >= pet["maxLevel"]:
        return _failure("INVALID_STATE", "该宠物已达到最高等级", client_request_id)
    if pet["upgradeProgress"] < UPGRADE_REQUIREMENT:
        return _failure("INVALID_STATE", "成功次数不足，暂不能升级", client_request_id)
    pet["upgradeProgress"] -= UPGRADE_REQUIREMENT
    pet["level"] += 1
    pet["basePower"] = pet_power(pet)
    pet["powerBonus"] = pet["basePower"]
    pet.update(normalize_pet(pet))
    value["revision"] += 1
    return _success(value, client_request_id, price=0)


def forge(snapshot: Mapping | None, item_id: object, *, client_request_id: str = "", expected_revision: object = None,
          battle_status: str | None = None) -> dict:
    """Validate a cloud-configured pet exchange; only cloud may debit or grant."""
    value = normalize_pet_snapshot(snapshot)
    error = _guard(value, client_request_id, expected_revision, battle_status)
    if error:
        return error
    target_id = str(item_id or "")
    target = next((item for item in value["petExchangeCatalog"] if item["itemId"] == target_id), None)
    if target is None:
        return _failure("NOT_FOUND", "pet is not currently exchangeable", client_request_id)
    if target_id in value["ownedPetIds"]:
        return _failure("INVALID_STATE", "pet is already owned", client_request_id)
    count = value["petFragmentsByRarity"].get(target["rarity"], 0)
    if count < target["fragmentCost"]:
        return _failure("INSUFFICIENT_FUNDS", "pet fragments are insufficient", client_request_id)
    return _success(value, client_request_id, pendingConfirmation=True, itemId=target_id,
                    rarity=target["rarity"], fragmentCost=target["fragmentCost"])


def feed(snapshot: Mapping | None, pet_id: object, *, client_request_id: str = "", expected_revision: object = None,
         battle_status: str | None = None, as_of: date | datetime | None = None,
         food_item_id: object = None) -> dict:
    value = normalize_pet_snapshot(snapshot)
    error = _guard(value, client_request_id, expected_revision, battle_status)
    if error:
        return error
    pet = next((item for item in value["ownedPets"] if item["assetId"] == str(pet_id)), None)
    if pet is None:
        return _failure("NOT_FOUND", "pet is not owned", client_request_id)
    pet.update(apply_hunger_decay(pet, as_of=as_of))
    configured_food = pet["foodItemId"]
    if configured_food is None:
        return _failure("INVALID_STATE", "pet food configuration is missing from cloud snapshot", client_request_id)
    food = _canonical_food_id(food_item_id or configured_food)
    if food != configured_food:
        return _failure("VALIDATION_ERROR", "selected food does not match the pet food configured by cloud", client_request_id)
    # This adapter validates the cloud-configured food choice only. Inventory
    # debit and hunger restoration are applied only after cloud confirmation.
    return _success(value, client_request_id, foodItemId=food,
                    configuredHungerGain=pet["hungerGain"], pendingConfirmation=True)


def record_successful_run(snapshot: Mapping | None, pet_id: object) -> dict:
    """Deprecated local shortcut; run progress must come from cloud snapshots."""

    return normalize_pet_snapshot(snapshot)


def apply_confirmed_run(snapshot: Mapping | None, result: Mapping | None) -> dict:
    """Apply only the pet snapshot supplied by a confirmed cloud response."""
    value = normalize_pet_snapshot(snapshot)
    response = result if isinstance(result, Mapping) else {}
    if response.get("ok") is False:
        return value
    data = response.get("data") if isinstance(response.get("data"), Mapping) else response
    confirmed = response.get("syncStatus", response.get("sync_status", data.get("syncStatus", data.get("sync_status")))) == "confirmed"
    if not confirmed:
        return value
    pet_snapshot = data.get("pets", data.get("petSnapshot", data.get("pet_snapshot")))
    return normalize_pet_snapshot(pet_snapshot) if isinstance(pet_snapshot, Mapping) else value


def normalize_confirmed_skill_events(result: Mapping | None) -> list[dict]:
    """Return display events only from an explicitly cloud-confirmed answer."""
    response = result if isinstance(result, Mapping) else {}
    if response.get("ok") is False:
        return []
    data = response.get("data") if isinstance(response.get("data"), Mapping) else response
    if response.get("syncStatus", response.get("sync_status", data.get("syncStatus", data.get("sync_status")))) != "confirmed":
        return []
    return _normalize_skill_events(data.get("skillEvents", data.get("skill_events")))


def _normalize_skill_events(raw: object) -> list[dict]:
    if not isinstance(raw, list):
        return []
    events = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        events.append({
            "skillId": str(item.get("skillId", item.get("skill_id")) or ""),
            "displayName": str(item.get("displayName", item.get("display_name")) or ""),
            "effectText": str(item.get("effectText", item.get("effect_text")) or ""),
            "actualValue": item.get("actualValue", item.get("actual_value")),
        })
    return events


def _normalize_pet_fragments(raw: object) -> dict:
    values = raw if isinstance(raw, Mapping) else {}
    return {rarity: max(0, _integer(values.get(rarity))) for rarity in PET_RARITIES}


def _normalize_pet_exchange_catalog(raw: object) -> list[dict]:
    if not isinstance(raw, list):
        return []
    result = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        rarity = str(item.get("rarity") or "")
        cost = _integer(item.get("fragmentCost", item.get("fragment_cost")), -1)
        item_id = str(item.get("itemId", item.get("item_id")) or "")
        if item_id and rarity in PET_RARITIES and cost > 0:
            result.append({"itemId": item_id, "name": str(item.get("name") or item_id),
                           "rarity": rarity, "fragmentCost": cost})
    return result


def _canonical_food_id(value: object) -> str | None:
    if value is None or str(value) == "":
        return None
    item_id = str(value)
    aliases = {
        "mithril-ore": "mithril_ore",
        "salary-card": "salary_card",
        "salaryCard": "salary_card",
        "cat-food": "cat_food",
        "phantom-fruit": "phantom_fruit",
        "fairy-dew": "fairy_dew",
        "undead-residue": "undead_residue",
        "roast_meat": "mithril_ore",
        "roast-meat": "mithril_ore",
    }
    return aliases.get(item_id, item_id)


def _guard(snapshot: Mapping, request_id: str, expected_revision: object, battle_status: str | None) -> dict | None:
    if not request_id:
        return _failure("VALIDATION_ERROR", "clientRequestId is required", request_id)
    if expected_revision is not None and _integer(expected_revision, -1) != snapshot["revision"]:
        return _failure("STALE_REVISION", "pet snapshot revision is stale", request_id)
    if battle_status in {"in_progress", "sync_pending"}:
        return _failure("INVALID_STATE", "pet cannot change during battle", request_id)
    return None


def _success(data: dict, request_id: str, **extra: object) -> dict:
    return {"ok": True, "data": {"snapshot": data, **extra}, "error": None}


def _failure(code: str, message: str, request_id: str) -> dict:
    return {"ok": False, "data": None, "error": {"code": code, "message": message, "retryable": code in {"STALE_REVISION"}, "requestId": request_id}}


# Contract names are retained as aliases for adapters that mirror the JSON
# command names; snake_case names remain the Python-facing API.
setActive = set_active
forge_pet = forge


def upgrade_pet(*args, **kwargs):
    return upgrade(*args, **kwargs)


def feed_pet(*args, **kwargs):
    return feed(*args, **kwargs)


def _integer(value: object, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _number(value: object) -> float | None:
    try:
        number = float(value)
        return number if number == number and number not in {float("inf"), float("-inf")} else None
    except (TypeError, ValueError, OverflowError):
        return None
