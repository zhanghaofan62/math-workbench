"""Teacher-facing management for student game settings and the card pool."""

from __future__ import annotations

import copy
import datetime as dt
import json
import math
import secrets
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from mathbank.database import get_db
from mathbank.paths import STATIC_DIR


router = APIRouter()
RESOURCE_SYNC_CONTRACT_VERSION = 1
RARITIES = ("ordinary", "advanced", "rare", "legendary")
RARITY_WEIGHTS = {"ordinary": Decimal("60"), "advanced": Decimal("28"),
                  "rare": Decimal("10"), "legendary": Decimal("2")}
ARMOR_EFFECT_KEYS = (
    "damageReductionRate", "maxHpBonusRate", "shieldOnRunStart", "counterChance",
    "counterDamage", "dodgeChance", "healEveryCorrectCount", "healMaxHpRate",
)
ARMOR_EFFECT_RATES = {"ordinary": 0.2, "advanced": 0.3, "rare": 0.4, "legendary": 0.5}
ARMOR_EFFECT_SHIELD = {"ordinary": 20, "advanced": 30, "rare": 40, "legendary": 50}
ARMOR_EFFECT_COUNTER_DAMAGE = {"ordinary": 5, "advanced": 8, "rare": 12, "legendary": 15}


def _armor_effect_defaults(rarity: str, slot: str) -> dict[str, int | float]:
    """Defaults are written into each catalog row; runtime never derives from rarity."""
    effects: dict[str, int | float] = {
        "damageReductionRate": 0, "maxHpBonusRate": 0, "shieldOnRunStart": 0,
        "counterChance": 0, "counterDamage": 0, "dodgeChance": 0,
        "healEveryCorrectCount": 5, "healMaxHpRate": 0,
    }
    rate = ARMOR_EFFECT_RATES[rarity]
    if slot == "head":
        effects["damageReductionRate"] = rate
    elif slot == "chest":
        effects["maxHpBonusRate"] = rate
    elif slot == "leftHand":
        effects["shieldOnRunStart"] = ARMOR_EFFECT_SHIELD[rarity]
    elif slot == "rightHand":
        effects["counterChance"] = rate
        effects["counterDamage"] = ARMOR_EFFECT_COUNTER_DAMAGE[rarity]
    elif slot == "leftLeg":
        effects["dodgeChance"] = rate
    elif slot == "rightLeg":
        effects["healEveryCorrectCount"] = 5
        effects["healMaxHpRate"] = rate
    return effects


def _legacy_armor_effect_defaults(rarity: str, slot: str) -> dict[str, int | float]:
    """Recognize the previous generated slot mapping for safe default refreshes."""
    effects: dict[str, int | float] = {
        "damageReductionRate": 0, "maxHpBonusRate": 0, "shieldOnRunStart": 0,
        "counterChance": 0, "counterDamage": 0, "dodgeChance": 0,
        "healEveryCorrectCount": 0, "healMaxHpRate": 0,
    }
    rate = ARMOR_EFFECT_RATES[rarity]
    if slot == "head":
        effects["shieldOnRunStart"] = ARMOR_EFFECT_SHIELD[rarity]
    elif slot == "chest":
        effects["damageReductionRate"] = rate
        effects["maxHpBonusRate"] = rate
    elif slot == "leftHand":
        effects["dodgeChance"] = rate
    elif slot == "rightHand":
        effects["counterChance"] = rate
        effects["counterDamage"] = ARMOR_EFFECT_COUNTER_DAMAGE[rarity]
    elif slot == "leftLeg":
        effects["healEveryCorrectCount"] = 5
    elif slot == "rightLeg":
        effects["healMaxHpRate"] = rate
    return effects

DEFAULT_COMBAT = {
    "basePower": 10.0,
    "checkInPowerCap": 20.0,
    "maxLives": 5,
    "damageCaps": {"basic": 15.0, "medium": 30.0, "advanced": 45.0},
    "weaponPower": {},
}
DEFAULT_RESOURCES = {
    "drawCost": 10,
    "tenDrawCost": 100,
    "armorFragmentExchangeCost": 3,
    "clearRewardCoins": {"basic": 100, "medium": 200, "advanced": 100},
    "shopPrices": {
        "best-sword-blueprint": 500,
        "no-injury-blade-blueprint": 200,
        "abandoned-cat": 1000,
        "cat-food": 30,
        "roast-meat": 30,
    },
    "weaponCraftCosts": {
        "ordinary": {"weaponFragments": 2, "completionCertificates": 0},
        "advanced": {"weaponFragments": 3, "completionCertificates": 1},
        "rare": {"weaponFragments": 4, "completionCertificates": 2},
        "legendary": {"weaponFragments": 5, "completionCertificates": 3},
    },
}
DEFAULT_GACHA = {"rarePityInterval": 10, "itemProbabilities": []}
DEFAULT_CATALOG = {"items": [{
    "itemId": "bajie", "name": "八戒", "kind": "pet", "category": "pet",
    "rarity": "rare", "slot": "pet", "powerBonus": 4,
    "effect": "满饱食度时有效战力翻倍；最多升至 3 级。",
    "description": "八戒宠物", "listedInShop": False, "listedInGacha": True,
    "shopPrice": 0, "purchaseLimit": 1, "unique": True,
}]}
DEFAULT_CONFIG = {
    "combat": DEFAULT_COMBAT,
    "resources": DEFAULT_RESOURCES,
    "gacha": DEFAULT_GACHA,
    "catalog": DEFAULT_CATALOG,
}


def _pool_catalog() -> list[dict[str, Any]]:
    """Return every designed game asset, whether or not it is in the live pool."""
    return [item for item in _implemented_asset_catalog() if item.get("listedInGacha")]


def _implemented_asset_catalog() -> list[dict[str, Any]]:
    """Build all code-defined assets, independent of player inventory or drops."""
    items = (_designed_weapon_catalog() + _designed_armor_catalog()
             + _designed_pet_catalog())
    by_id = {str(item["itemId"]): item for item in items}
    from mathbank import game_portal

    # Keep implemented pool blueprints visible even before a crafted-weapon
    # definition exists. A pool listing is a design source, never an ownership source.
    known_blueprints = {
        item_id for item_id, item in by_id.items() if item.get("kind") == "blueprint"
    }
    for rarity, pool_items in game_portal.GACHA_WEAPON_POOL.items():
        for source in pool_items:
            item_id = str(source.get("itemId") or "")
            if not item_id or item_id in known_blueprints:
                continue
            name = str(source.get("name") or item_id)
            by_id[item_id] = {
                "itemId": item_id, "name": name, "kind": "blueprint",
                "category": "weapon", "rarity": str(rarity), "slot": "weapon",
                "powerBonus": 0, "effect": "", "description": "",
                "armorEffects": None, "listedInShop": False,
                "listedInGacha": True, "shopPrice": 0, "purchaseLimit": 1,
                "unique": True,
            }
    return list(by_id.values())


def _designed_weapon_catalog() -> list[dict[str, Any]]:
    from mathbank import game_portal

    rarity_by_blueprint = game_portal.WEAPON_RARITY_BY_BLUEPRINT
    gacha_ids = set(rarity_by_blueprint)
    shop_by_id = {str(item["itemId"]): item for item in game_portal.SHOP_ITEMS}
    rows = []
    for weapon_id, definition in game_portal.WEAPON_DEFINITIONS.items():
        blueprint_id = str(definition["blueprintId"])
        rarity = rarity_by_blueprint.get(blueprint_id, "ordinary")
        base_power, _per_level = game_portal.WEAPON_POWER_BY_ID.get(weapon_id, (game_portal.SWORD_POWER, 0))
        effect = str(game_portal.WEAPON_SKILLS.get(weapon_id) or "")
        shop_item = shop_by_id.get(blueprint_id, {})
        common = {"category": "weapon", "rarity": rarity, "slot": "weapon",
                  "powerBonus": base_power, "unique": rarity == "legendary"}
        rows.append({
            "itemId": weapon_id, "name": str(definition["name"]), "kind": "equipment",
            **common, "effect": effect, "description": effect,
            "armorEffects": None,
            "listedInShop": False, "listedInGacha": False, "shopPrice": 0, "purchaseLimit": 1,
        })
        rows.append({
            "itemId": blueprint_id, "name": str(definition["blueprintName"]), "kind": "blueprint",
            **common, "effect": effect, "description": effect,
            "armorEffects": None,
            "listedInShop": bool(shop_item),
            "listedInGacha": blueprint_id in gacha_ids and blueprint_id not in game_portal.SHOP_BY_ID,
            "shopPrice": int(shop_item.get("priceAmount") or shop_item.get("price") or 0),
            "purchaseLimit": int(shop_item.get("purchaseLimit") or 1),
        })
    known_blueprints = {str(row["itemId"]) for row in rows if row["kind"] == "blueprint"}
    for rarity, pool_items in game_portal.GACHA_WEAPON_POOL.items():
        for source in pool_items:
            blueprint_id = str(source.get("itemId") or "")
            if not blueprint_id or blueprint_id in known_blueprints:
                continue
            name = str(source.get("name") or blueprint_id)
            rows.append({
                "itemId": blueprint_id, "name": name, "kind": "blueprint",
                "category": "weapon", "rarity": str(rarity), "slot": "weapon",
                "powerBonus": 0, "effect": "", "description": "",
                "armorEffects": None, "listedInShop": False,
                "listedInGacha": True, "shopPrice": 0, "purchaseLimit": 1,
                "unique": True,
            })
    return rows


def _designed_armor_catalog() -> list[dict[str, Any]]:
    from mathbank import game_portal

    items = []
    for source in game_portal.GACHA_ARMOR_POOL:
        items.append({
            "itemId": str(source["itemId"]), "name": str(source["name"]),
            "kind": "armor", "category": "armor", "rarity": "ordinary",
            "slot": str(source["slot"]), "powerBonus": 33, "armorHpBonus": 33,
            "armorEffects": _armor_effect_defaults("ordinary", str(source["slot"])),
            "effect": "", "description": "", "listedInShop": False,
            "listedInGacha": True, "shopPrice": 0, "purchaseLimit": 1, "unique": False,
        })
    rarity_prefixes = game_portal.ARMOR_RARITY_PREFIXES
    for rarity, prefix in rarity_prefixes.items():
        for slot, slot_id in game_portal.ARMOR_SLOT_IDS.items():
            items.append({
                "itemId": f"armor-{slot_id}-{rarity}",
                "name": f"{prefix}{game_portal.ARMOR_NAMES[slot]}",
                "kind": "armor", "category": "armor", "rarity": rarity,
                "slot": slot, "powerBonus": 0, "armorHpBonus": 0,
                "armorEffects": _armor_effect_defaults(rarity, slot),
                "effect": "", "description": "", "listedInShop": False,
                "listedInGacha": True, "shopPrice": 0, "purchaseLimit": 1, "unique": False,
            })
    return items


def _designed_pet_catalog() -> list[dict[str, Any]]:
    from mathbank import game_portal

    shop_by_id = {str(item["itemId"]): item for item in game_portal.SHOP_ITEMS}
    labels = {
        "young-dragon": "幼龙", "fire-dragon": "火龙", "frost-dragon": "冰霜龙", "dragon-king": "龙王",
        "apprentice": "学徒", "swordsman": "剑士", "knight": "骑士", "king": "国王",
        "stray-cat": "流浪猫", "shadow-cat": "影猫", "spirit-cat": "灵猫", "nine-tail-fox": "九尾狐",
        "small-slime": "小史莱姆", "venom-slime": "毒液史莱姆", "clone-slime": "分身史莱姆",
        "slime-king-pet": "史莱姆之王", "young-elf": "小精灵", "healing-elf": "治愈精灵",
        "wisdom-elf": "智慧精灵", "life-elf": "生命精灵", "skeleton": "骷髅兵", "ghost": "幽灵",
        "necromancer": "死灵法师", "undead-dragon-king": "亡灵龙王",
        "bajie": "八戒", "abandoned-cat": "薛定谔", "rare-cat": "稀有猫",
    }
    rows = []
    identities = game_portal.v7_pet_profile
    from mathbank.game_monsters import PET_ASSET_IDENTITIES
    pet_ids = set(PET_ASSET_IDENTITIES) | set(game_portal.PET_MODEL_DEFAULTS)
    for item_id in sorted(pet_ids):
        profile = dict(game_portal.PET_MODEL_DEFAULTS.get(item_id) or {})
        race, rarity = PET_ASSET_IDENTITIES.get(item_id, (profile.get("race", ""), profile.get("rarity", "ordinary")))
        profile.setdefault("rarity", rarity)
        profile.setdefault("basePower", 6 if rarity == "legendary" else 4 if rarity == "rare" else 3)
        v7_profile = identities(item_id, race=race, rarity=rarity)
        profile["race"] = race
        profile.setdefault("foodItemId", game_portal.PET_RACE_FOOD.get(race))
        profile.setdefault("foodItemName", {
            "dragon": "秘银矿", "human": "工资卡", "beast": "猫粮",
            "slime": "幻兽果", "elf": "精灵露", "undead": "亡灵残渣",
        }.get(race, ""))
        profile.setdefault("passiveSkill", v7_profile.get("skillId") or "")
        shop_item = shop_by_id.get(item_id, {})
        listed_in_gacha = item_id in PET_ASSET_IDENTITIES
        if item_id == game_portal.BAJIE_ASSET_ID:
            listed_in_gacha = False
        effect = str(profile.get("passiveSkill") or profile.get("activeSkill") or "")
        rows.append({
            "itemId": item_id, "name": str(shop_item.get("name") or labels.get(item_id, item_id)),
            "kind": "pet", "category": "pet", "rarity": str(profile["rarity"]),
            "slot": "pet", "powerBonus": float(profile["basePower"]),
            "effect": effect, "description": str(shop_item.get("description") or effect),
            "armorEffects": None,
            "listedInShop": bool(shop_item), "listedInGacha": listed_in_gacha,
            "shopPrice": int(shop_item.get("priceAmount") or 0),
            "purchaseLimit": int(shop_item.get("purchaseLimit") or 1), "unique": True,
            "petFragmentExchangeCost": 3 if listed_in_gacha else None,
        })
    return rows


def _include_default_catalog_items(config: dict[str, Any]) -> None:
    items = config.get("catalog", {}).get("items", [])
    defaults = _implemented_asset_catalog()
    from mathbank import game_portal

    fixed_shop_ids = {str(item["itemId"]) for item in game_portal.SHOP_ITEMS}
    by_id = {str(item.get("itemId")): item for item in items if isinstance(item, dict)}
    for item in items:
        if not isinstance(item, dict):
            continue
        if ((item.get("kind") == "pet" or item.get("category") == "pet")
                and item.get("rarity") == "legendary"):
            item["powerBonus"] = 6
        if item.get("category") == "armor" and not isinstance(item.get("armorEffects"), dict):
            rarity = str(item.get("rarity") or "ordinary")
            slot = str(item.get("slot") or "")
            if rarity in RARITIES and slot in {"head", "chest", "leftHand", "rightHand", "leftLeg", "rightLeg"}:
                item["armorEffects"] = _armor_effect_defaults(rarity, slot)
        elif item.get("category") != "armor":
            item["armorEffects"] = None
        if str(item.get("itemId") or "") == "bajie":
            item["listedInGacha"] = False
    for default in defaults:
        item_id = str(default["itemId"])
        existing = by_id.get(item_id)
        if existing is None:
            items.append(copy.deepcopy(default))
            by_id[item_id] = items[-1]
            continue
        if default.get("category") == "armor":
            existing["name"] = str(default["name"])
        if (default.get("category") == "armor"
                and existing.get("armorEffects") == _legacy_armor_effect_defaults(
                    str(default["rarity"]), str(default["slot"])
                )):
            existing["armorEffects"] = copy.deepcopy(default["armorEffects"])
        # Default armor tiers are part of the shared gacha design. Older saved
        # catalogs may have stored these rows as unlisted before they were supported.
        if (default.get("category") == "armor"
                and str(default.get("itemId", "")).startswith("armor-")
                and default.get("listedInGacha") is True):
            existing["listedInGacha"] = True
        # Old saved catalogs predate explicit v5 effects. Add only missing shape
        # fields so teacher-authored balance values remain authoritative.
        for key, value in default.items():
            if key not in existing or (key == "armorEffects" and existing.get(key) is None):
                existing[key] = copy.deepcopy(value)

    # Old catalogs may have been saved before fixed shop products were excluded
    # from the pool. Normalize them on read so the editor and validator agree.
    for item in items:
        if isinstance(item, dict) and str(item.get("itemId") or "") in fixed_shop_ids:
            item["listedInGacha"] = False


def _catalog_with_managed_items(managed_items: object) -> list[dict[str, Any]]:
    catalog = []
    from mathbank import game_portal
    fixed_shop_ids = {str(item["itemId"]) for item in game_portal.SHOP_ITEMS}
    for item in managed_items if isinstance(managed_items, list) else []:
        if not isinstance(item, dict) or not item.get("listedInGacha"):
            continue
        item_id = str(item.get("itemId") or "")
        if item_id in fixed_shop_ids:
            continue
        catalog.append({"itemId": item_id, "name": str(item.get("name") or item_id),
                        "rarity": str(item.get("rarity") or "ordinary"),
                        "kind": str(item.get("kind") or "equipment"),
                        "slot": str(item.get("slot") or ""),
                        "category": str(item.get("category") or ""),
                        "powerBonus": float(item.get("powerBonus") or 0),
                        "armorHpBonus": item.get("armorHpBonus"),
                        "armorEffects": item.get("armorEffects") if item.get("category") == "armor" else None,
                        "effect": str(item.get("effect") or ""),
                        "unique": bool(item.get("unique"))})
    return catalog


def _balanced_probabilities(items: list[dict[str, Any]]) -> dict[str, Decimal]:
    by_rarity: dict[str, list[dict[str, Any]]] = {rarity: [] for rarity in RARITIES}
    for item in items:
        by_rarity[item["rarity"]].append(item)
    result: dict[str, Decimal] = {}
    precision = Decimal("0.000001")
    for rarity, peers in by_rarity.items():
        if not peers:
            continue
        total_units = int(RARITY_WEIGHTS[rarity] / precision)
        each_units, remainder_units = divmod(total_units, len(peers))
        ordered = sorted(peers, key=lambda item: str(item["itemId"]))
        for index, item in enumerate(ordered):
            result[item["itemId"]] = Decimal(each_units + int(index < remainder_units)) * precision
    return result


def _registered_weapon_ids() -> set[str]:
    from mathbank import game_portal

    return (set(game_portal.WEAPON_DEFINITIONS)
            | {item["blueprintId"] for item in game_portal.WEAPON_DEFINITIONS.values()})


def default_config() -> dict[str, Any]:
    from mathbank import game_portal

    config = copy.deepcopy(DEFAULT_CONFIG)
    config["catalog"]["items"] = _implemented_asset_catalog()
    config["resources"]["shopPrices"] = {
        str(item["itemId"]): int(item.get("priceAmount") or item.get("price") or 0)
        for item in game_portal.SHOP_ITEMS
    }
    config["combat"]["basePower"] = float(game_portal.BASE_POWER)
    config["combat"]["checkInPowerCap"] = float(game_portal.CHECK_IN_POWER_CAP)
    config["combat"]["maxLives"] = int(game_portal.MAX_LIVES)
    config["combat"]["damageCaps"] = {
        difficulty: float(defaults["powerCap"])
        for difficulty, defaults in game_portal.DIFFICULTY_DEFAULTS.items()
    }
    config["combat"]["weaponPower"] = {
        item_id: {"base": values[0], "perLevel": values[1]}
        for item_id, values in game_portal.WEAPON_POWER_BY_ID.items()
    }
    config["resources"]["clearRewardCoins"] = {
        difficulty: int(defaults["clearRewardCoins"])
        for difficulty, defaults in game_portal.DIFFICULTY_DEFAULTS.items()
    }
    config["resources"]["drawCost"] = int(game_portal.GACHA_DRAW_COST)
    config["resources"]["tenDrawCost"] = int(game_portal.GACHA_TEN_COST)
    config["resources"]["weaponCraftCosts"] = copy.deepcopy(
        game_portal.WEAPON_CRAFT_COSTS_BY_RARITY
    )
    config["gacha"]["rarePityInterval"] = int(game_portal.GACHA_RARE_PITY_INTERVAL)

    pool = _catalog_with_managed_items(config["catalog"]["items"])
    balanced = _balanced_probabilities(pool)
    config["gacha"]["itemProbabilities"] = [
        {**item, "probability": float(balanced[item["itemId"]])} for item in pool
    ]
    config["gacha"] = _merge_saved_gacha(config["gacha"], config, config["catalog"]["items"])
    return config


def is_valid_published_gacha(gacha: object) -> bool:
    """Accept only a complete v5 publication; drafts and legacy pools never run."""
    if not isinstance(gacha, dict) or gacha.get("contractVersion") != 5:
        return False
    rows = gacha.get("itemProbabilities")
    if not isinstance(rows, list) or not rows:
        return False
    by_rarity = {rarity: [] for rarity in RARITIES}
    seen_ids: set[str] = set()
    for item in rows:
        if not isinstance(item, dict) or "probability" not in item:
            return False
        item_id = str(item.get("itemId") or "").strip()
        rarity = str(item.get("rarity") or "")
        if not item_id or item_id in seen_ids or rarity not in by_rarity:
            return False
        try:
            probability = Decimal(str(item.get("probability")))
        except (InvalidOperation, TypeError, ValueError, OverflowError):
            return False
        if (not probability.is_finite() or probability <= 0
                or probability != probability.quantize(Decimal("0.000001"))):
            return False
        seen_ids.add(item_id)
        by_rarity[rarity].append(probability)
    return (
        sum((sum(values, Decimal("0")) for values in by_rarity.values()), Decimal("0")) == Decimal("100")
        and all(
            values
            and sum(values, Decimal("0")) == RARITY_WEIGHTS[rarity]
            and max(values) - min(values) <= Decimal("0.000001")
            for rarity, values in by_rarity.items()
        )
    )


def _merge_saved_gacha(saved: object, defaults: dict[str, Any], managed_items: object = None) -> dict[str, Any]:
    result = copy.deepcopy(defaults["gacha"])
    by_id: dict[str, Decimal] = {}
    if isinstance(saved, dict):
        result["rarePityInterval"] = saved.get("rarePityInterval", result["rarePityInterval"])
        saved_items = saved.get("itemProbabilities")
        if isinstance(saved_items, list):
            for item in saved_items:
                if not isinstance(item, dict) or not item.get("itemId"):
                    continue
                try:
                    probability = Decimal(str(item.get("probability")))
                except (InvalidOperation, TypeError, ValueError, OverflowError):
                    continue
                if not probability.is_finite() or probability < 0:
                    continue
                item_id = str(item["itemId"])
                # Earlier builds listed ordinary weapon blueprints twice. Sum the
                # duplicate entries so their effective drop weight survives the fix.
                by_id[item_id] = by_id.get(item_id, Decimal("0")) + probability
    current = result["itemProbabilities"]
    current_by_id = {item["itemId"]: item for item in current}
    has_saved_probability_list = isinstance(saved, dict) and isinstance(saved.get("itemProbabilities"), list)
    for item in _catalog_with_managed_items(managed_items):
        if item["itemId"] not in current_by_id:
            current.append({**item, "probability": None})
            current_by_id[item["itemId"]] = current[-1]
    for item in current:
        if item["itemId"] in by_id:
            item["probability"] = float(by_id[item["itemId"]])
        elif has_saved_probability_list:
            item["probability"] = None
    result["itemProbabilities"] = current
    return result


def _merge_config_section(defaults: dict[str, Any], saved: object) -> dict[str, Any]:
    """Keep newly introduced default keys when loading an older saved config."""

    result = copy.deepcopy(defaults)
    if not isinstance(saved, dict):
        return result
    for key, value in saved.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge_config_section(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def runtime_config(db: Session) -> dict[str, Any]:
    """Return persisted settings, falling back to the live game's defaults."""

    base = default_config()
    try:
        row = db.execute(text(
            "SELECT config_json, revision FROM game_resource_admin_config WHERE id = 1"
        )).first()
    except Exception:
        # Isolated domain tests can use a database that has not run migrations.
        base["gacha"] = {"contractVersion": 5, "rarePityInterval": int(base["gacha"]["rarePityInterval"]),
                         "itemProbabilities": []}
        base["_revision"] = 0
        base["_gachaVersion"] = 0
        return base
    if row is None:
        base["gacha"] = {"contractVersion": 5, "rarePityInterval": int(base["gacha"]["rarePityInterval"]),
                         "itemProbabilities": []}
        base["_revision"] = 0
        base["_gachaVersion"] = 0
        return base
    try:
        saved = json.loads(row[0] or "{}")
    except (TypeError, ValueError):
        base["gacha"] = {"contractVersion": 5, "rarePityInterval": int(base["gacha"]["rarePityInterval"]),
                         "itemProbabilities": []}
        base["_revision"] = 0
        base["_gachaVersion"] = 0
        return base
    if not isinstance(saved, dict):
        base["gacha"] = {"contractVersion": 5, "rarePityInterval": int(base["gacha"]["rarePityInterval"]),
                         "itemProbabilities": []}
        base["_revision"] = 0
        base["_gachaVersion"] = 0
        return base
    for section in ("combat", "resources", "catalog"):
        base[section] = _merge_config_section(base[section], saved.get(section))
    _include_default_catalog_items(base)
    published = saved.get("publishedGacha")
    versions = saved.get("gachaVersions") if isinstance(saved.get("gachaVersions"), list) else []
    desired_pool = _catalog_with_managed_items(base["catalog"].get("items"))
    desired_pet_ids = {str(item["itemId"]) for item in desired_pool if item.get("kind") == "pet"}
    default_armor_ids = {str(item["itemId"]) for item in _designed_armor_catalog()}
    latest_saved = max((item for item in versions if isinstance(item, dict)),
                       key=lambda item: int(item.get("version") or 0), default=None)
    latest_gacha = latest_saved.get("gacha") if isinstance(latest_saved, dict) else None
    published_ids = {str(item.get("itemId") or "") for item in (latest_gacha or {}).get("itemProbabilities", [])
                     if isinstance(item, dict)}
    published_armor_names = {
        str(item.get("itemId") or ""): str(item.get("name") or "")
        for item in (latest_gacha or {}).get("itemProbabilities", [])
        if isinstance(item, dict) and item.get("category") == "armor"
    }
    default_armor_by_id = {str(item["itemId"]): str(item["name"])
                           for item in _designed_armor_catalog()}
    armor_names_changed = any(
        item_id in published_armor_names and published_armor_names[item_id] != name
        for item_id, name in default_armor_by_id.items()
    )
    revision_bump = 0
    if is_valid_published_gacha(latest_gacha) and desired_pet_ids and desired_pet_ids.issubset({str(item["itemId"]) for item in desired_pool}) and (
        desired_pet_ids - published_ids or "bajie" in published_ids
        or default_armor_ids - published_ids or armor_names_changed
    ):
        balanced = _balanced_probabilities(desired_pool)
        new_pool = [{**item, "probability": float(balanced[item["itemId"]])} for item in desired_pool]
        upgraded_gacha = {"contractVersion": 5,
                          "rarePityInterval": int((latest_gacha or {}).get("rarePityInterval") or base["gacha"]["rarePityInterval"]),
                          "itemProbabilities": new_pool}
        next_version = max((int(item.get("version") or 0) for item in versions if isinstance(item, dict)), default=0) + 1
        versions = [*versions, {"version": next_version,
                                "publishedAt": dt.datetime.now(dt.timezone.utc).isoformat(),
                                "gacha": copy.deepcopy(upgraded_gacha)}]
        saved["publishedGacha"] = upgraded_gacha
        saved["gachaVersions"] = versions
        saved["catalog"] = base["catalog"]
        saved["gachaDraft"] = base["gacha"]
        db.execute(text(
            "UPDATE game_resource_admin_config SET config_json = :config, revision = revision + 1, "
            "updated_at = :updated_at WHERE id = 1 AND revision = :expected"
        ), {"config": json.dumps(saved, ensure_ascii=False, separators=(",", ":")),
            "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(), "expected": int(row[1] or 0)})
        published = upgraded_gacha
        revision_bump = 1
    latest_publication = max(
        (item for item in versions if isinstance(item, dict)),
        key=lambda item: int(item.get("version") or 0),
        default=None,
    )
    published_version = int(latest_publication.get("version") or 0) if latest_publication else 0
    immutable_publication = (latest_publication.get("gacha")
                             if isinstance(latest_publication, dict) else None)
    publication_is_current = (
        published_version > 0
        and is_valid_published_gacha(published)
        and is_valid_published_gacha(immutable_publication)
        and published == immutable_publication
    )
    if publication_is_current:
        base["gacha"] = copy.deepcopy(published)
    else:
        base["gacha"] = {"contractVersion": 5,
                         "rarePityInterval": int(base["gacha"]["rarePityInterval"]),
                         "itemProbabilities": []}
    base["_gachaVersion"] = published_version if publication_is_current else 0
    base["_revision"] = int(row[1] or 0) + revision_bump
    return base


def _authorized(request: Request) -> None:
    expected = str(getattr(request.app.state, "local_token", "") or "")
    supplied = str(request.headers.get("X-Local-Token") or request.cookies.get("local_token") or "")
    if not expected or not supplied or not secrets.compare_digest(expected, supplied):
        raise HTTPException(status_code=403, detail="Forbidden: Invalid or missing local token.")


def _number(value: object, label: str, *, minimum: float, maximum: float,
            integer: bool = False, decimal_places: int = 2) -> int | float:
    if isinstance(value, bool):
        raise HTTPException(status_code=400, detail=f"{label}必须是数值")
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise HTTPException(status_code=400, detail=f"{label}必须是数值") from exc
    if not math.isfinite(parsed) or parsed < minimum or parsed > maximum:
        raise HTTPException(status_code=400, detail=f"{label}必须在 {minimum:g}–{maximum:g} 之间")
    if integer:
        if not parsed.is_integer():
            raise HTTPException(status_code=400, detail=f"{label}必须是整数")
        return int(parsed)
    return round(parsed, decimal_places)


def _validate_catalog_items(raw_items: object) -> list[dict[str, Any]]:
    if not isinstance(raw_items, list):
        raise HTTPException(status_code=400, detail="资产目录必须是列表")
    clean_items = []
    seen_ids = set()
    from mathbank import game_portal
    fixed_shop_ids = {str(item["itemId"]) for item in game_portal.SHOP_ITEMS}
    for item in raw_items:
        if not isinstance(item, dict):
            raise HTTPException(status_code=400, detail="资产目录项结构无效")
        item_id = str(item.get("itemId") or "").strip()
        if not item_id or len(item_id) > 100 or item_id in seen_ids:
            raise HTTPException(status_code=400, detail="资产 ID 不能为空且不能重复")
        seen_ids.add(item_id)
        kind = str(item.get("kind") or "")
        category = str(item.get("category") or "")
        if kind not in {"equipment", "armor", "pet", "card", "blueprint"}:
            raise HTTPException(status_code=400, detail=f"{item_id} 资产类别无效")
        if category not in {"weapon", "armor", "pet", "tarot"}:
            raise HTTPException(status_code=400, detail=f"{item_id} 管理分类无效")
        expected_kind = {"weapon": {"equipment", "blueprint"}, "armor": {"armor"},
                         "pet": {"pet"}, "tarot": {"card"}}[category]
        if kind not in expected_kind:
            raise HTTPException(status_code=400, detail=f"{item_id} 资产类型与分类不一致")
        rarity = str(item.get("rarity") or "ordinary")
        if rarity not in RARITIES:
            raise HTTPException(status_code=400, detail=f"{item_id} 稀有度无效")
        slot = str(item.get("slot") or "")
        if category == "armor" and slot not in {"head", "chest", "leftHand", "rightHand", "leftLeg", "rightLeg"}:
            raise HTTPException(status_code=400, detail=f"{item_id} 防具位置无效")
        if not str(item.get("name") or "").strip():
            raise HTTPException(status_code=400, detail=f"{item_id} 名称不能为空")
        for flag in ("listedInShop", "listedInGacha"):
            if not isinstance(item.get(flag, False), bool):
                raise HTTPException(status_code=400, detail=f"{item_id} 的 {flag} 必须是布尔值")
        if item_id in fixed_shop_ids and item.get("listedInGacha"):
            raise HTTPException(status_code=400, detail=f"固定商店商品 {item_id} 不能加入卡池")
        armor_hp_bonus = item.get("armorHpBonus")
        if category == "armor" and armor_hp_bonus is None:
            raise HTTPException(status_code=400, detail=f"{item_id} 必须明确设置防具 HP 加成")
        raw_armor_effects = item.get("armorEffects")
        if category == "armor":
            if raw_armor_effects is None:
                raw_armor_effects = _armor_effect_defaults(rarity, slot)
            if not isinstance(raw_armor_effects, dict) or set(raw_armor_effects) != set(ARMOR_EFFECT_KEYS):
                raise HTTPException(status_code=400, detail=f"{item_id} armorEffects 字段结构无效")
            armor_effects = {}
            for key in ARMOR_EFFECT_KEYS:
                integer = key in {"shieldOnRunStart", "healEveryCorrectCount"}
                maximum = 1 if key in {"damageReductionRate", "maxHpBonusRate", "counterChance", "dodgeChance", "healMaxHpRate"} else 100000
                armor_effects[key] = _number(
                    raw_armor_effects[key], f"{item_id} {key}",
                    minimum=1 if key == "healEveryCorrectCount" else 0, maximum=maximum,
                    integer=integer, decimal_places=2,
                )
        else:
            if raw_armor_effects is not None:
                raise HTTPException(status_code=400, detail=f"非防具 {item_id} 的 armorEffects 必须为 null")
            armor_effects = None
        clean_items.append({
            "itemId": item_id, "name": str(item["name"]).strip()[:160],
            "kind": kind, "category": category, "rarity": rarity, "slot": slot,
            "powerBonus": _number(item.get("powerBonus", 0), f"{item_id} 战力", minimum=0, maximum=10000),
            "armorHpBonus": (_number(armor_hp_bonus, f"{item_id} 防具 HP 加成", minimum=0, maximum=100000, integer=True)
                             if category == "armor" else None),
            "armorEffects": armor_effects,
            "petFragmentExchangeCost": (_number(item.get("petFragmentExchangeCost"), f"{item_id} 宠物碎片兑换数量", minimum=1, maximum=1000000, integer=True)
                                         if category == "pet" and item.get("petFragmentExchangeCost") not in (None, "") else None),
            "effect": str(item.get("effect") or "")[:1000],
            "description": str(item.get("description") or item.get("effect") or "")[:1000],
            "listedInShop": item.get("listedInShop", False),
            "listedInGacha": item.get("listedInGacha", False),
            "shopPrice": _number(item.get("shopPrice", 0), f"{item_id} 商店价格", minimum=0, maximum=100000000, integer=True),
            "purchaseLimit": _number(item.get("purchaseLimit", 1), f"{item_id} 限购数量", minimum=0, maximum=1000000, integer=True),
            "unique": bool(item.get("unique", False)),
        })
    return clean_items


def _validate_config(raw: object, *, allow_incomplete_gacha: bool = False) -> dict[str, Any]:
    if not isinstance(raw, dict) or set(raw) != {"combat", "resources", "gacha", "catalog"}:
        raise HTTPException(status_code=400, detail="配置结构无效")
    defaults = default_config()
    result = copy.deepcopy(defaults)
    combat = raw.get("combat")
    resources = raw.get("resources")
    gacha = raw.get("gacha")
    catalog_section = raw.get("catalog")
    if not all(isinstance(item, dict) for item in (combat, resources, gacha, catalog_section)):
        raise HTTPException(status_code=400, detail="战力、资源和卡池配置必须是对象")
    clean_items = _validate_catalog_items(catalog_section.get("items"))
    result["catalog"] = {"items": clean_items}

    for key, label, lo, hi in (
        ("basePower", "基础战力", 0, 1000),
        ("checkInPowerCap", "打卡攻击上限", 0, 1000),
        ("maxLives", "初始生命", 1, 100),
    ):
        if key not in combat:
            raise HTTPException(status_code=400, detail=f"缺少战斗参数：{key}")
        result["combat"][key] = _number(combat[key], label, minimum=lo, maximum=hi,
                                         integer=key == "maxLives")
    caps = combat.get("damageCaps")
    if not isinstance(caps, dict) or set(caps) != {"basic", "medium", "advanced"}:
        raise HTTPException(status_code=400, detail="副本伤害上限必须包含初阶、中阶和高阶")
    result["combat"]["damageCaps"] = {
        key: _number(caps[key], f"{key} 伤害上限", minimum=0, maximum=100000)
        for key in ("basic", "medium", "advanced")
    }
    weapon_power = combat.get("weaponPower")
    known_weapons = set(defaults["combat"]["weaponPower"])
    if not isinstance(weapon_power, dict) or set(weapon_power) != known_weapons:
        raise HTTPException(status_code=400, detail="武器战力项目必须与当前武器目录一致")
    result["combat"]["weaponPower"] = {}
    for item_id in sorted(known_weapons):
        values = weapon_power[item_id]
        if not isinstance(values, dict) or set(values) != {"base", "perLevel"}:
            raise HTTPException(status_code=400, detail=f"{item_id} 战力配置结构无效")
        result["combat"]["weaponPower"][item_id] = {
            key: _number(values[key], f"{item_id} {key}", minimum=0, maximum=1000)
            for key in ("base", "perLevel")
        }

    for key, label, hi in (
        ("drawCost", "单抽钻石", 1000000),
        ("tenDrawCost", "十连钻石", 1000000),
        ("armorFragmentExchangeCost", "同品质防具兑换碎片消耗", 10000),
    ):
        if key not in resources:
            raise HTTPException(status_code=400, detail=f"缺少资源参数：{key}")
        result["resources"][key] = _number(resources[key], label, minimum=0, maximum=hi, integer=True)
    shop_prices = resources.get("shopPrices")
    known_prices = set(defaults["resources"]["shopPrices"])
    if not isinstance(shop_prices, dict) or set(shop_prices) != known_prices:
        raise HTTPException(status_code=400, detail="商店价格项目必须与当前商品目录一致")
    result["resources"]["shopPrices"] = {
        key: _number(shop_prices[key], f"{key} 价格", minimum=0, maximum=100000000, integer=True)
        for key in sorted(known_prices)
    }
    from mathbank import game_portal
    for item_id in game_portal.PET_FOOD_ITEM_IDS:
        if result["resources"]["shopPrices"].get(item_id) != 30:
            raise HTTPException(status_code=400, detail="所有宠物食物售价统一为 30 金币")
    craft_costs = resources.get("weaponCraftCosts")
    if not isinstance(craft_costs, dict) or set(craft_costs) != set(RARITIES):
        raise HTTPException(status_code=400, detail="武器制作消耗必须包含四种稀有度")
    clean_costs = {}
    for rarity in RARITIES:
        row = craft_costs.get(rarity)
        if not isinstance(row, dict) or set(row) != {"weaponFragments", "completionCertificates"}:
            raise HTTPException(status_code=400, detail=f"{rarity}制作消耗结构无效")
        clean_costs[rarity] = {
            key: _number(row[key], f"{rarity} {key}", minimum=0, maximum=10000, integer=True)
            for key in ("weaponFragments", "completionCertificates")
        }
    result["resources"]["weaponCraftCosts"] = clean_costs
    clear_rewards = resources.get("clearRewardCoins")
    if not isinstance(clear_rewards, dict) or set(clear_rewards) != {"basic", "medium", "advanced"}:
        raise HTTPException(status_code=400, detail="通关金币奖励必须包含初阶、中阶和高阶")
    result["resources"]["clearRewardCoins"] = {
        key: _number(clear_rewards[key], f"{key} 通关金币", minimum=0, maximum=1000000, integer=True)
        for key in ("basic", "medium", "advanced")
    }

    interval = _number(gacha.get("rarePityInterval"), "稀有保底间隔", minimum=1, maximum=1000, integer=True)
    supplied_items = gacha.get("itemProbabilities")
    catalog = {item["itemId"]: item for item in _catalog_with_managed_items(clean_items)}
    if not isinstance(supplied_items, list) or len(supplied_items) != len(catalog):
        raise HTTPException(status_code=400, detail="卡池概率必须覆盖当前全部物品")
    probabilities: dict[str, float] = {}
    exact_probabilities: dict[str, Decimal] = {}
    for item in supplied_items:
        if (not isinstance(item, dict)
                or not {"itemId", "probability"} <= set(item)
                or set(item) - {"itemId", "probability", "name", "rarity", "kind", "category", "slot", "powerBonus", "armorHpBonus", "armorEffects", "effect", "unique"}):
            raise HTTPException(status_code=400, detail="卡池概率项结构无效")
        item_id = str(item.get("itemId") or "")
        if item_id not in catalog or item_id in probabilities:
            raise HTTPException(status_code=400, detail="卡池包含未知或重复物品")
        label = f"{catalog[item_id]['name']} 概率"
        if item.get("probability") is None:
            if allow_incomplete_gacha:
                probabilities[item_id] = None
                continue
            raise HTTPException(status_code=400, detail=f"{label}尚未设置")
        try:
            probability = Decimal(str(item.get("probability")))
        except (InvalidOperation, TypeError, ValueError, OverflowError) as exc:
            raise HTTPException(status_code=400, detail=f"{label}必须是有效数字") from exc
        if not probability.is_finite() or probability < 0 or probability > 100:
            raise HTTPException(status_code=400, detail=f"{label}必须在 0–100 之间")
        if probability != probability.quantize(Decimal("0.000001")):
            raise HTTPException(status_code=400, detail=f"{label}最多保留六位小数")
        exact_probabilities[item_id] = probability
        probabilities[item_id] = float(probability)
    if not allow_incomplete_gacha:
        if (set(probabilities) != set(catalog)
                or sum(exact_probabilities.values(), Decimal("0")) != Decimal("100")):
            raise HTTPException(status_code=400, detail="全部物品概率之和必须正好为 100%")
        for rarity in RARITIES:
            peer_values = [exact_probabilities[item_id] for item_id, item in catalog.items()
                           if item["rarity"] == rarity]
            if not peer_values or sum(peer_values, Decimal("0")) != RARITY_WEIGHTS[rarity]:
                raise HTTPException(status_code=400, detail=f"{rarity} 品质概率总和必须为 {RARITY_WEIGHTS[rarity]}%")
            if max(peer_values) - min(peer_values) > Decimal("0.000001"):
                raise HTTPException(status_code=400, detail=f"{rarity} 品质上架物品必须等概率")
    result["gacha"] = {
        "rarePityInterval": interval,
        "itemProbabilities": [
            {"itemId": item_id, "name": catalog[item_id]["name"],
             "rarity": catalog[item_id]["rarity"], "kind": catalog[item_id]["kind"],
             "category": catalog[item_id].get("category", ""), "slot": catalog[item_id].get("slot", ""),
             "powerBonus": catalog[item_id].get("powerBonus", 0), "armorHpBonus": catalog[item_id].get("armorHpBonus"),
             "armorEffects": catalog[item_id].get("armorEffects") if catalog[item_id].get("category") == "armor" else None,
             "effect": catalog[item_id].get("effect", ""),
             "unique": bool(catalog[item_id].get("unique")),
             "probability": probabilities[item_id]}
            for item_id in catalog
        ],
    }
    return result


def _stored_snapshot(db: Session) -> tuple[dict[str, Any], int]:
    row = db.execute(text(
        "SELECT config_json, revision FROM game_resource_admin_config WHERE id = 1"
    )).first()
    if row is None:
        config = default_config()
        config["gacha"] = _merge_saved_gacha(None, config, config["catalog"].get("items"))
        config["_publishedGachaVersion"] = 0
        return config, 0
    try:
        saved = json.loads(row[0] or "{}")
    except (TypeError, ValueError):
        saved = {}
    config = default_config()
    if isinstance(saved, dict):
        for section in ("combat", "resources", "catalog"):
            config[section] = _merge_config_section(config[section], saved.get(section))
        _include_default_catalog_items(config)
        draft = saved.get("gachaDraft", saved.get("gacha"))
        config["gacha"] = _merge_saved_gacha(draft, default_config(), config["catalog"].get("items"))
        versions = saved.get("gachaVersions") if isinstance(saved.get("gachaVersions"), list) else []
        config["_publishedGachaVersion"] = max((int(item.get("version") or 0) for item in versions if isinstance(item, dict)), default=0)
    return config, int(row[1] or 0)


def _raw_saved_config(db: Session) -> dict[str, Any]:
    row = db.execute(text("SELECT config_json FROM game_resource_admin_config WHERE id = 1")).first()
    if row is None:
        return {}
    try:
        value = json.loads(row[0] or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _write_saved_config(db: Session, *, expected_revision: int, saved: dict[str, Any]) -> int:
    encoded = json.dumps(saved, ensure_ascii=False, separators=(",", ":"))
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    if expected_revision == 0:
        result = db.execute(text(
            "INSERT OR IGNORE INTO game_resource_admin_config "
            "(id, config_json, revision, updated_at) VALUES (1, :config, 1, :updated_at)"
        ), {"config": encoded, "updated_at": now})
        if result.rowcount != 1:
            db.rollback()
            raise HTTPException(status_code=409, detail="配置已被其他操作更新，请刷新后重试")
        revision = 1
    else:
        result = db.execute(text(
            "UPDATE game_resource_admin_config SET config_json = :config, revision = revision + 1, "
            "updated_at = :updated_at WHERE id = 1 AND revision = :expected"
        ), {"config": encoded, "updated_at": now, "expected": expected_revision})
        if result.rowcount != 1:
            db.rollback()
            raise HTTPException(status_code=409, detail="配置已被其他操作更新，请刷新后重试")
        revision = expected_revision + 1
    db.commit()
    return revision


def _catalog_save_config(config: dict[str, Any], saved: dict[str, Any]) -> dict[str, Any]:
    result = {key: copy.deepcopy(saved[key]) for key in ("publishedGacha", "gachaVersions") if key in saved}
    result.update({"combat": config["combat"], "resources": config["resources"],
                   "catalog": config["catalog"], "gachaDraft": config["gacha"]})
    if "publishedGacha" not in result:
        result["publishedGacha"] = copy.deepcopy(saved.get("gacha", default_config()["gacha"]))
    if "gachaVersions" not in result:
        result["gachaVersions"] = []
    return result


def save_synced_resource_config(
    db: Session,
    payload: object,
    *,
    expected_revision: int | None = None,
    preserve_gacha_membership: bool = False,
) -> dict[str, Any]:
    """Save only combat, resource, and asset settings; never write card-pool data."""

    if not isinstance(payload, dict) or set(payload) != {"contractVersion", "combat", "resources", "catalog"}:
        raise HTTPException(status_code=400, detail="云端资源同步数据结构无效")
    version = payload.get("contractVersion")
    if isinstance(version, bool) or version != RESOURCE_SYNC_CONTRACT_VERSION:
        raise HTTPException(status_code=400, detail="不支持的资源同步契约版本")
    if not isinstance(payload.get("catalog"), dict) or set(payload["catalog"]) != {"items"}:
        raise HTTPException(status_code=400, detail="资产目录同步数据结构无效")

    current, revision = _stored_snapshot(db)
    if expected_revision is not None and expected_revision != revision:
        raise HTTPException(status_code=409, detail="配置已被其他操作更新，请刷新后重试")

    incoming_items = _validate_catalog_items(payload["catalog"].get("items"))
    current_items = current.get("catalog", {}).get("items", [])
    current_ids = {str(item.get("itemId")) for item in current_items if isinstance(item, dict)}
    incoming_ids = {str(item["itemId"]) for item in incoming_items}
    if not current_ids.issubset(incoming_ids):
        raise HTTPException(status_code=400, detail="已登记资产不能通过云端同步删除")

    if preserve_gacha_membership:
        current_by_id = {
            str(item.get("itemId")): item
            for item in current_items if isinstance(item, dict)
        }
        for item in incoming_items:
            previous = current_by_id.get(str(item["itemId"]))
            item["listedInGacha"] = bool(previous.get("listedInGacha")) if previous else False

    # Reuse the canonical combat/resource/catalog validation without passing or
    # deriving any real probability values. These placeholders are discarded.
    managed_pool = _catalog_with_managed_items(incoming_items)
    validated = _validate_config({
        "combat": payload.get("combat"),
        "resources": payload.get("resources"),
        "catalog": {"items": incoming_items},
        "gacha": {
            "rarePityInterval": int(current.get("gacha", {}).get("rarePityInterval") or 10),
            "itemProbabilities": [
                {"itemId": item["itemId"], "probability": None} for item in managed_pool
            ],
        },
    }, allow_incomplete_gacha=True)

    saved = _raw_saved_config(db)
    saved.update({
        "combat": validated["combat"],
        "resources": validated["resources"],
        "catalog": validated["catalog"],
    })
    new_revision = _write_saved_config(db, expected_revision=revision, saved=saved)
    return {
        "revision": new_revision,
        "combat": validated["combat"],
        "resources": validated["resources"],
        "catalog": validated["catalog"],
    }


@router.get("/api/game/resource-management")
def get_game_resource_management(request: Request, db: Session = Depends(get_db)):
    _authorized(request)
    config, revision = _stored_snapshot(db)
    published_version = int(config.pop("_publishedGachaVersion", 0))
    return {"revision": revision, "publishedGachaVersion": published_version, "config": config}


@router.put("/api/game/resource-management")
def save_game_resource_management(payload: dict, request: Request, db: Session = Depends(get_db)):
    _authorized(request)
    expected_revision = payload.get("expectedRevision")
    if isinstance(expected_revision, bool) or not isinstance(expected_revision, int):
        raise HTTPException(status_code=400, detail="expectedRevision 必须是整数")
    if expected_revision < 0:
        raise HTTPException(status_code=400, detail="expectedRevision 不能小于 0")
    config = _validate_config(payload.get("config"), allow_incomplete_gacha=True)
    saved = _raw_saved_config(db)
    versions = saved.get("gachaVersions") if isinstance(saved.get("gachaVersions"), list) else []
    next_version = max((int(item.get("version") or 0) for item in versions if isinstance(item, dict)), default=0)
    stored = {"combat": config["combat"], "resources": config["resources"],
              "catalog": config["catalog"], "gachaDraft": config["gacha"],
              "publishedGacha": saved.get("publishedGacha", saved.get("gacha", {"rarePityInterval": 10, "itemProbabilities": []})),
              "gachaVersions": versions}
    revision = _write_saved_config(db, expected_revision=expected_revision, saved=stored)
    return {"revision": revision, "publishedGachaVersion": next_version, "config": config}


@router.post("/api/game/resource-management/publish-gacha")
def publish_game_resource_gacha(payload: dict, request: Request, db: Session = Depends(get_db)):
    _authorized(request)
    expected_revision = payload.get("expectedRevision")
    if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
        raise HTTPException(status_code=400, detail="expectedRevision 必须是非负整数")
    config, revision = _stored_snapshot(db)
    if expected_revision != revision:
        raise HTTPException(status_code=409, detail="配置已被其他操作更新，请刷新后重试")
    publish_input = copy.deepcopy(config)
    publish_input.pop("_publishedGachaVersion", None)
    publish_input["catalog"] = config["catalog"]
    published = _validate_config(publish_input)
    published["gacha"]["contractVersion"] = 5
    saved = _raw_saved_config(db)
    versions = saved.get("gachaVersions") if isinstance(saved.get("gachaVersions"), list) else []
    next_version = max((int(item.get("version") or 0) for item in versions if isinstance(item, dict)), default=0) + 1
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    versions = [*versions, {"version": next_version, "publishedAt": now,
                            "gacha": copy.deepcopy(published["gacha"])}]
    stored = {"combat": config["combat"], "resources": config["resources"],
              "catalog": config["catalog"], "gachaDraft": config["gacha"],
              "publishedGacha": published["gacha"], "gachaVersions": versions}
    new_revision = _write_saved_config(db, expected_revision=expected_revision, saved=stored)
    return {"revision": new_revision, "publishedGachaVersion": next_version,
            "publishedAt": now, "gacha": published["gacha"]}


@router.put("/api/game/resource-management/catalog")
def save_game_resource_catalog(payload: dict, request: Request, db: Session = Depends(get_db)):
    _authorized(request)
    expected_revision = payload.get("expectedRevision")
    if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
        raise HTTPException(status_code=400, detail="expectedRevision 必须是非负整数")
    config, revision = _stored_snapshot(db)
    if expected_revision != revision:
        raise HTTPException(status_code=409, detail="配置已被其他操作更新，请刷新后重试")
    items = _validate_catalog_items(payload.get("items"))
    current_ids = {str(item.get("itemId")) for item in config["catalog"].get("items", []) if isinstance(item, dict)}
    from mathbank import game_portal
    reserved_ids = {item["itemId"] for item in game_portal.SHOP_ITEMS}
    if any(item["itemId"] in reserved_ids and item["itemId"] not in current_ids
           for item in items):
        raise HTTPException(status_code=400, detail="资产 ID 与现有商店或卡池目录重复")
    submitted_ids = {item["itemId"] for item in items}
    if not current_ids.issubset(submitted_ids):
        raise HTTPException(status_code=400, detail="已登记资产不能删除；可取消商店或卡池上架")
    config["catalog"] = {"items": items}
    config["gacha"] = _merge_saved_gacha(config["gacha"], default_config(), items)
    saved = _catalog_save_config(config, _raw_saved_config(db))
    new_revision = _write_saved_config(db, expected_revision=expected_revision, saved=saved)
    return {"revision": new_revision, "config": config}


@router.get("/game-resources", include_in_schema=False)
def game_resources_page():
    return FileResponse(str(STATIC_DIR / "game-resources.html"), headers={
        "Cache-Control": "no-store, no-cache, must-revalidate",
        "Pragma": "no-cache",
    })
