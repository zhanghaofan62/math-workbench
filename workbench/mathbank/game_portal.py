"""Authoritative student-facing economy and fixed-dungeon operations."""

from __future__ import annotations

import datetime as dt
import base64
import hashlib
import json
import os
import random
import re
import sqlite3
import uuid
from decimal import Decimal
from fractions import Fraction
from collections.abc import Callable
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from mathbank.database import (
    FixedDungeonAttempt,
    FixedDungeonReward,
    FixedDungeonRun,
    GameQuestionPresentation,
    GameQuestionReport,
    GameAsset,
    GameAchievement,
    GameAchievementState,
    GameChest,
    GameChestAttempt,
    GameCoinAccount,
    GameCoinTransaction,
    GameGachaDraw,
    GameGachaState,
    GameDiamondTransaction,
    GamePetState,
    GameRun,
    GameSession,
    GameResourceBalance,
    GameResourceDefinition,
    GameWallet,
    Student,
)
from mathbank.question_presentation import (
    QUESTION_PRESENTATION_VERSION,
    canonical_choice as canonical_presentation_choice,
    display_options as display_presentation_options,
    displayed_correct_answer,
    displayed_explanation,
    get_or_create_presentation,
    presentation_fields,
    rollout_enabled_for_dungeon,
    source_question_id,
)
from mathbank.game_dungeon_config import (
    DIFFICULTY_DEFAULTS,
    V6_DIFFICULTY_DEFAULTS,
    stage_config,
    stage_monster_profile,
)
from mathbank.game_resources_admin import runtime_config as game_runtime_config
from mathbank.game_monsters import (
    ARMOR_TYPES,
    MATCHUP_FORMULA_EFFECTIVE_POWER,
    PET_ASSET_IDENTITIES,
    daily_monster_for_date,
    daily_monster_series_for_date,
    monster_by_id,
    monster_for_dungeon,
    resolve_damage,
    resolve_v7_monster_answer,
    resolve_v7_monster_defeat,
    resolve_v7_pet_answer,
    resolve_v7_pet_defense,
    split_durability,
    v7_pet_profile,
    v7_pet_monster_multiplier,
)


BASE_POWER = 10
POWER_CAP = 15
CHECK_IN_POWER_CAP = 20
# Temporary test switch: keep configured dungeon caps and snapshots unchanged,
# but allow a dungeon run to use its full calculated power at runtime.
# Restore the normal cap behavior by setting this back to True.
DUNGEON_POWER_CAP_ENABLED = False
ENEMY_HP = 200
MAX_LIVES = 5
DAILY_STAMINA = 5
WIN_REWARD_COINS = 100
FIXED_RUN_TIME_LIMIT_SECONDS = 25 * 60
DIFFICULTY_PROFILE = {
    difficulty: (
        defaults["recommendedPower"],
        defaults["powerCap"],
        defaults["enemyHp"],
    )
    for difficulty, defaults in DIFFICULTY_DEFAULTS.items()
}
DEFAULT_DUNGEON_ENEMIES = {
    "irrational-one": "守路人",
    "irrational-two": "守路人",
    "irrational-three": "守路人",
    "youlishujiajian": "史莱姆之王",
    "youlishuchengchu": "史莱姆之王",
    "youlishuchengfang": "蝙蝠怪",
    "youlishuhunhe": "蝙蝠怪",
    "yiyuanercifangchenggainian-jiandan": "守路人",
    "yiyuanercifangchenggainian-zhongdeng": "守路人",
    "u76f4-u63a5-u5f00-u5e73-fang-u6cd5-yu-u914d-fang-u6cd5": "史莱姆之王",
    "u56e0-u5f0f-u5206-u89e3-u6cd5-u89e3-one-u5143-two-u6b21-fang-u7a0b": "史莱姆之王",
    "one-u5143-two-u6b21-fang-u7a0b-u6839-de-u5224-u522b-u5f0f": "蝙蝠怪",
    "u516c-u5f0f-u6cd5-yu-u6362-u5143-u6cd5-u89e3-one-u5143-two-u6b21-fang-u7a0b": "蝙蝠怪",
    "one-u5143-two-u6b21-fang-u7a0b-u6839-yu-u7cfb-shu-de-guan-u7cfb": "蝙蝠怪",
}

SHOP_ITEMS = (
    {
        "itemId": "best-sword-blueprint",
        "name": "全村最好的剑-蓝图",
        "kind": "consumable",
        "slot": "inventory",
        "price": 500,
        "priceCurrency": "coins",
        "priceAmount": 500,
        "powerBonus": 0,
        "purchaseLimit": 1,
        "description": "永久解锁全村最好的剑配方；每次制作消耗 2 个武器碎片",
    },
    {
        "itemId": "no-injury-blade-blueprint",
        "name": "无伤之刃1蓝图",
        "kind": "consumable",
        "slot": "inventory",
        "price": 200,
        "priceCurrency": "coins",
        "priceAmount": 200,
        "powerBonus": 0,
        "purchaseLimit": 1,
        "description": "永久解锁无伤之刃1配方；制作消耗 4 个武器碎片和 2 个通关之证",
    },
    {
        "itemId": "abandoned-cat",
        "name": "薛定谔",
        "kind": "pet",
        "slot": "pet",
        "price": 1000,
        "priceCurrency": "coins",
        "priceAmount": 1000,
        "powerBonus": 3,
        "purchaseLimit": 1,
        "description": "基础战力 3；不提供升级",
    },
    {
        "itemId": "cat-food",
        "name": "猫粮",
        "kind": "consumable",
        "slot": "inventory",
        "price": 30,
        "priceCurrency": "coins",
        "priceAmount": 30,
        "powerBonus": 0,
        "purchaseLimit": 0,
        "hungerBonus": 40,
        "foodItemId": "cat_food",
        "description": "购买后在宠物页面喂食，每个恢复 40 饱食度",
    },
    {
        "itemId": "mithril-ore",
        "name": "秘银矿",
        "kind": "consumable",
        "slot": "inventory",
        "price": 30,
        "priceCurrency": "coins",
        "priceAmount": 30,
        "powerBonus": 0,
        "purchaseLimit": 0,
        "hungerBonus": 40,
        "foodItemId": "mithril_ore",
        "description": "龙形宠物食物；每份恢复 40 饱食度",
    },
    {"itemId": "salary-card", "name": "工资卡", "kind": "consumable", "slot": "inventory",
     "price": 30, "priceCurrency": "coins", "priceAmount": 30, "powerBonus": 0,
     "purchaseLimit": 0, "hungerBonus": 40, "foodItemId": "salary_card",
     "description": "人形宠物食物；每份恢复 40 饱食度"},
    {"itemId": "phantom-fruit", "name": "幻兽果", "kind": "consumable", "slot": "inventory",
     "price": 30, "priceCurrency": "coins", "priceAmount": 30, "powerBonus": 0,
     "purchaseLimit": 0, "hungerBonus": 40, "foodItemId": "phantom_fruit",
     "description": "史莱姆形宠物食物；每份恢复 40 饱食度"},
    {"itemId": "fairy-dew", "name": "精灵露", "kind": "consumable", "slot": "inventory",
     "price": 30, "priceCurrency": "coins", "priceAmount": 30, "powerBonus": 0,
     "purchaseLimit": 0, "hungerBonus": 40, "foodItemId": "fairy_dew",
     "description": "精灵形宠物食物；每份恢复 40 饱食度"},
    {"itemId": "undead-residue", "name": "亡灵残渣", "kind": "consumable", "slot": "inventory",
     "price": 30, "priceCurrency": "coins", "priceAmount": 30, "powerBonus": 0,
     "purchaseLimit": 0, "hungerBonus": 40, "foodItemId": "undead_residue",
     "description": "亡灵形宠物食物；每份恢复 40 饱食度"},
)
SHOP_BY_ID = {item["itemId"]: item for item in SHOP_ITEMS}
SHOP_NAME_BY_ID = {item["itemId"]: item["name"] for item in SHOP_ITEMS}
SWORD_ASSET_ID = "best-sword"
SWORD_BLUEPRINT_ID = "best-sword-blueprint"
SWORD_POWER = 4
SWORD_DURABILITY = 4
WEAPON_FRAGMENT_COST = 2
ARMOR_FRAGMENT_COST = 5
WEAPON_DEFINITIONS = {
    "no-injury-blade": {
        "blueprintId": "no-injury-blade-blueprint", "name": "无伤之刃1",
        "damageType": "blade", "blueprintName": "无伤之刃1蓝图",
    },
    "best-sword": {
        "blueprintId": "best-sword-blueprint", "name": "全村最好的剑",
        "damageType": "blade", "blueprintName": "全村最好的剑-蓝图",
    },
    "best-magic-wand": {
        "blueprintId": "best-magic-wand-blueprint", "name": "全村最好的魔法杖",
        "damageType": "magic", "blueprintName": "全村最好的魔法杖",
    },
    "best-hammer": {
        "blueprintId": "best-hammer-blueprint", "name": "全村最好的锤",
        "damageType": "blunt", "blueprintName": "全村最好的锤",
    },
    "best-bow": {
        "blueprintId": "best-bow-blueprint", "name": "全村最好的弓",
        "damageType": "ranged", "blueprintName": "全村最好的弓",
    },
    "road-warden-sword": {
        "blueprintId": "road-warden-sword-blueprint", "name": "守路人之剑",
        "damageType": "blade", "blueprintName": "守路人之剑",
    },
    "wrong-answer-staff": {
        "blueprintId": "wrong-answer-staff-blueprint", "name": "错题法杖",
        "damageType": "magic", "blueprintName": "错题法杖",
    },
    "combo-dagger": {
        "blueprintId": "combo-dagger-blueprint", "name": "连击短剑",
        "damageType": "blade", "blueprintName": "连击短剑",
    },
    "precision-pistol": {
        "blueprintId": "precision-pistol-blueprint", "name": "精准手枪",
        "damageType": "ranged", "blueprintName": "精准手枪",
    },
    "speed-staff": {
        "blueprintId": "speed-staff-blueprint", "name": "极速法杖",
        "damageType": "magic", "blueprintName": "极速法杖",
    },
    "fortune-sword": {
        "blueprintId": "fortune-sword-blueprint", "name": "招财剑",
        "damageType": "blade", "blueprintName": "招财剑",
    },
    "armor-piercing-gun": {
        "blueprintId": "armor-piercing-gun-blueprint", "name": "穿甲弹枪",
        "damageType": "ranged", "blueprintName": "穿甲弹枪", "armorPiercing": True,
    },
    "counter-hammer": {
        "blueprintId": "counter-hammer-blueprint", "name": "反伤锤",
        "damageType": "blunt", "blueprintName": "反伤锤",
    },
    "fortune-staff": {
        "blueprintId": "fortune-staff-blueprint", "name": "招财法杖",
        "damageType": "magic", "blueprintName": "招财法杖",
    },
    "no-injury-blade-2": {
        "blueprintId": "no-injury-blade-2-blueprint", "name": "无伤之刃2",
        "damageType": "blade", "blueprintName": "无伤之刃2",
    },
    "cloud-piercing-bow": {
        "blueprintId": "cloud-piercing-bow-blueprint", "name": "穿云弓",
        "damageType": "ranged", "blueprintName": "穿云弓",
    },
    "time-blade": {
        "blueprintId": "time-blade-blueprint", "name": "时之刃",
        "damageType": "blade", "blueprintName": "时之刃",
    },
    "laser-gun": {
        "blueprintId": "laser-gun-blueprint", "name": "激光枪",
        "damageType": "ranged", "blueprintName": "激光枪",
    },
}
WEAPON_BY_BLUEPRINT_ID = {item["blueprintId"]: (item_id, item)
                          for item_id, item in WEAPON_DEFINITIONS.items()}
NO_INJURY_BLADE_ID = "no-injury-blade"
NO_INJURY_BLADE_BLUEPRINT_ID = "no-injury-blade-blueprint"
NO_INJURY_ACHIEVEMENT_ID = "youlishujiajian:basic:no_damage"
WEAPON_UPGRADE_RUNS_REQUIRED = 5
NO_INJURY_CERTIFICATE_COSTS = (1, 2)
NO_INJURY_COIN_COSTS = (500, 1000)


def _is_best_sword_asset(asset_id: object) -> bool:
    value = str(asset_id or "")
    return value == SWORD_ASSET_ID or value.startswith(f"{SWORD_ASSET_ID}-copy-")


def _weapon_definition(asset_id: object) -> tuple[str, dict] | tuple[None, None]:
    value = str(asset_id or "")
    for weapon_id, definition in WEAPON_DEFINITIONS.items():
        if value == weapon_id or value.startswith(f"{weapon_id}-copy-"):
            return weapon_id, definition
    return None, None


def _is_crafted_weapon_asset(asset_id: object) -> bool:
    return _weapon_definition(asset_id)[0] is not None


def canonical_game_asset_name(asset_id: str, fallback: str) -> str:
    weapon_id, definition = _weapon_definition(asset_id)
    if weapon_id:
        return definition["name"]
    blueprint = WEAPON_BY_BLUEPRINT_ID.get(str(asset_id))
    if blueprint:
        return blueprint[1]["name"]
    return SHOP_NAME_BY_ID.get(str(asset_id), fallback)

GACHA_BANNER_ID = "starter-banner"
GACHA_CONFIG_VERSION = 3
GACHA_DRAW_COST = 10
GACHA_TEN_COST = 100
GACHA_RARITY_WEIGHTS = {"ordinary": 60, "advanced": 28, "rare": 10, "legendary": 2}
GACHA_RARE_PITY_INTERVAL = 10
GACHA_PITY_CONFIG_VERSION = 3
GACHA_ARMOR_POOL = (
    {"itemId": "armor-head", "name": "皮革头盔", "slot": "head", "kind": "armor"},
    {"itemId": "armor-chest", "name": "皮革胸甲", "slot": "chest", "kind": "armor"},
    {"itemId": "armor-left-hand", "name": "皮革左护手", "slot": "leftHand", "kind": "armor"},
    {"itemId": "armor-right-hand", "name": "皮革右护手", "slot": "rightHand", "kind": "armor"},
    {"itemId": "armor-left-leg", "name": "皮革左护腿", "slot": "leftLeg", "kind": "armor"},
    {"itemId": "armor-right-leg", "name": "皮革右护腿", "slot": "rightLeg", "kind": "armor"},
)
GACHA_BLUEPRINT_POOL = (
    {"itemId": "best-magic-wand-blueprint", "name": "全村最好的魔法杖", "slot": "blueprint", "kind": "blueprint"},
    {"itemId": "best-hammer-blueprint", "name": "全村最好的锤", "slot": "blueprint", "kind": "blueprint"},
    {"itemId": "best-bow-blueprint", "name": "全村最好的弓", "slot": "blueprint", "kind": "blueprint"},
)
GACHA_NORMAL_POOL = GACHA_ARMOR_POOL + GACHA_BLUEPRINT_POOL
GACHA_WEAPON_POOL = {
    "ordinary": (
        {"itemId": "best-magic-wand-blueprint", "name": "全村最好的魔法杖", "slot": "blueprint", "kind": "blueprint"},
        {"itemId": "best-hammer-blueprint", "name": "全村最好的锤", "slot": "blueprint", "kind": "blueprint"},
        {"itemId": "best-bow-blueprint", "name": "全村最好的弓", "slot": "blueprint", "kind": "blueprint"},
    ),
    "advanced": (
        {"itemId": "road-warden-sword-blueprint", "name": "守路人之剑", "slot": "blueprint", "kind": "blueprint"},
        {"itemId": "wrong-answer-staff-blueprint", "name": "错题法杖", "slot": "blueprint", "kind": "blueprint"},
        {"itemId": "combo-dagger-blueprint", "name": "连击短剑", "slot": "blueprint", "kind": "blueprint"},
        {"itemId": "precision-pistol-blueprint", "name": "精准手枪", "slot": "blueprint", "kind": "blueprint"},
        {"itemId": "speed-staff-blueprint", "name": "极速法杖", "slot": "blueprint", "kind": "blueprint"},
        {"itemId": "fortune-sword-blueprint", "name": "招财剑", "slot": "blueprint", "kind": "blueprint"},
        {"itemId": "armor-piercing-gun-blueprint", "name": "穿甲弹枪", "slot": "blueprint", "kind": "blueprint"},
        {"itemId": "counter-hammer-blueprint", "name": "反伤锤", "slot": "blueprint", "kind": "blueprint"},
        {"itemId": "fortune-staff-blueprint", "name": "招财法杖", "slot": "blueprint", "kind": "blueprint"},
    ),
    "rare": (
        {"itemId": "no-injury-blade-blueprint", "name": "无伤之刃1", "slot": "blueprint", "kind": "blueprint"},
        {"itemId": "no-injury-blade-2-blueprint", "name": "无伤之刃2", "slot": "blueprint", "kind": "blueprint"},
        {"itemId": "cloud-piercing-bow-blueprint", "name": "穿云弓", "slot": "blueprint", "kind": "blueprint"},
        {"itemId": "time-blade-blueprint", "name": "时之刃", "slot": "blueprint", "kind": "blueprint"},
    ),
    "legendary": (
        {"itemId": "laser-gun-blueprint", "name": "激光枪", "slot": "blueprint", "kind": "blueprint"},
    ),
}
GACHA_RARITY_BY_BLUEPRINT = {
    item["itemId"]: rarity for rarity, items in GACHA_WEAPON_POOL.items() for item in items
}
V6_DIFFICULTY_PROFILE = {
    difficulty: (
        defaults["recommendedPower"],
        defaults["powerCap"],
        defaults["enemyHp"],
    )
    for difficulty, defaults in V6_DIFFICULTY_DEFAULTS.items()
}
WEAPON_RARITY_BY_BLUEPRINT = {
    **{item_id: "ordinary" for item_id in (
        "best-sword-blueprint", "best-magic-wand-blueprint", "best-hammer-blueprint", "best-bow-blueprint")},
    **{item_id: "advanced" for item_id in (
        "road-warden-sword-blueprint", "wrong-answer-staff-blueprint", "combo-dagger-blueprint",
        "precision-pistol-blueprint", "speed-staff-blueprint", "fortune-sword-blueprint",
        "armor-piercing-gun-blueprint", "counter-hammer-blueprint", "fortune-staff-blueprint")},
    **{item_id: "rare" for item_id in (
        "no-injury-blade-blueprint", "no-injury-blade-2-blueprint", "cloud-piercing-bow-blueprint",
        "time-blade-blueprint")},
    "laser-gun-blueprint": "legendary",
}
WEAPON_CRAFT_COSTS_BY_RARITY = {
    "ordinary": {"weaponFragments": 2, "completionCertificates": 0},
    "advanced": {"weaponFragments": 3, "completionCertificates": 1},
    "rare": {"weaponFragments": 4, "completionCertificates": 2},
    "legendary": {"weaponFragments": 5, "completionCertificates": 3},
}
WEAPON_POWER_BY_ID = {
    "best-sword": (4, 0), "best-magic-wand": (4, 0), "best-hammer": (4, 0), "best-bow": (4, 0),
    "road-warden-sword": (6, 1), "wrong-answer-staff": (6, 1), "combo-dagger": (6, 1),
    "precision-pistol": (6, 1), "speed-staff": (6, 1), "fortune-sword": (6, 1),
    "armor-piercing-gun": (6, 1), "counter-hammer": (6, 1), "fortune-staff": (6, 1),
    "no-injury-blade": (6, 0), "no-injury-blade-2": (6, 1), "cloud-piercing-bow": (8, 0),
    "time-blade": (8, 0), "laser-gun": (8, 5),
}
WEAPON_SKILLS = {
    "road-warden-sword": "每关首次答错损失 50 金币；升级后逐级免除前几次罚金。",
    "wrong-answer-staff": "错题复答正确时额外削减灵魂层数。",
    "combo-dagger": "连续答对 3 题后，下一题伤害提高 10%；每级再提高 10%。",
    "precision-pistol": "答对时有 10% 概率造成双倍伤害；每级提高 10%。",
    "speed-staff": "限时答对时伤害提高 50%；升级增加答题时限。",
    "fortune-sword": "造成伤害的指定比例转化为金币。",
    "armor-piercing-gun": "无视护甲，只按武器攻击力直接伤害怪物血量；升级提高攻击力。",
    "counter-hammer": "答错时反伤怪物；升级提高反伤数值。",
    "fortune-staff": "造成伤害的指定比例转化为钻石。",
    "no-injury-blade": "连续答对达到门槛后，下一题造成双倍伤害。",
    "no-injury-blade-2": "满血时伤害提高 25%；升级提高战力。",
    "cloud-piercing-bow": "对护甲造成伤害时，额外对血量造成护甲伤害的 25%。",
    "time-blade": "限时答对时伤害提高 50%。",
    "laser-gun": "答对初始题攻击有 100% 概率触发暴击，造成双倍伤害；传说武器。",
}


def _weapon_profile(weapon_id: str, level: int = 0, *, db: Session | None = None) -> dict:
    base_power, per_level = WEAPON_POWER_BY_ID.get(weapon_id, (SWORD_POWER, 0))
    if db is not None:
        configured = game_runtime_config(db)["combat"]["weaponPower"].get(weapon_id)
        if isinstance(configured, dict):
            base_power = float(configured.get("base", base_power))
            per_level = float(configured.get("perLevel", per_level))
    rarity = WEAPON_RARITY_BY_BLUEPRINT.get(
        WEAPON_DEFINITIONS.get(weapon_id, {}).get("blueprintId"), "ordinary"
    )
    max_level = 0 if rarity == "ordinary" else 2
    level = max(0, min(max_level, int(level or 0)))
    if weapon_id == "no-injury-blade":
        power = base_power
    elif weapon_id == "cloud-piercing-bow":
        power = base_power + (2 if level >= 1 else 0)
    elif weapon_id == "time-blade":
        power = base_power
    else:
        power = base_power + per_level * level
    return {"rarity": rarity, "basePower": base_power, "power": power,
            "level": level, "maxLevel": max_level,
            "skill": WEAPON_SKILLS.get(weapon_id, "")}
GACHA_BLUEPRINT_POOL = tuple(
    item for rarity in ("ordinary", "advanced", "rare", "legendary")
    for item in GACHA_WEAPON_POOL[rarity]
)
GACHA_NORMAL_POOL = GACHA_ARMOR_POOL + GACHA_BLUEPRINT_POOL
ARMOR_SLOT_IDS = {
    "head": "head", "chest": "chest", "leftHand": "left-hand",
    "rightHand": "right-hand", "leftLeg": "left-leg", "rightLeg": "right-leg",
}
ARMOR_NAMES = {
    "head": "头盔", "chest": "胸甲", "leftHand": "左护手",
    "rightHand": "右护手", "leftLeg": "左护腿", "rightLeg": "右护腿",
}
ARMOR_RARITY_PREFIXES = {"advanced": "精钢", "rare": "秘银", "legendary": "龙鳞"}
BAJIE_ASSET_ID = "bajie"
BAJIE_MAX_LEVEL = 3
BAJIE_MAX_HUNGER = 100
BAJIE_DAILY_HUNGER_DECAY = 0
BAJIE_FEED_GAIN = 20
PET_UPGRADE_RUNS_REQUIRED = 7
PET_FOOD_KEYS = (
    "mithril_ore", "salary_card", "cat_food",
    "phantom_fruit", "fairy_dew", "undead_residue",
)
PET_FOOD_ITEM_IDS = {
    "mithril-ore": "mithril_ore", "salary-card": "salary_card",
    "cat-food": "cat_food",
    "phantom-fruit": "phantom_fruit", "fairy-dew": "fairy_dew",
    "undead-residue": "undead_residue",
}
PET_FOOD_NAMES = {
    "mithril_ore": "秘银矿", "salary_card": "工资卡", "cat_food": "猫粮",
    "phantom_fruit": "幻兽果", "fairy_dew": "精灵露",
    "undead_residue": "亡灵残渣",
}
PET_RACE_FOOD = {
    "dragon": "mithril_ore", "human": "salary_card", "beast": "cat_food",
    "slime": "phantom_fruit", "elf": "fairy_dew", "undead": "undead_residue",
}
LEGACY_PET_FOOD_KEYS = {"roast_meat": "mithril_ore"}
PET_MODEL_DEFAULTS = {
    "abandoned-cat": {
        "rarity": "ordinary", "basePower": 3, "maxLevel": 1,
        "maxHunger": 100, "hungerDecayPerDay": 0, "hungerLossOnDungeonClear": 20, "hungerGain": 40,
        "race": "beast", "foodItemId": "cat_food", "foodItemName": "猫粮",
        "activeSkill": "", "passiveSkill": "", "upgradeable": False,
    },
    "rare-cat": {
        "rarity": "rare", "basePower": 4, "maxLevel": 1,
        "maxHunger": 100, "hungerDecayPerDay": 0, "hungerLossOnDungeonClear": 20, "hungerGain": 40,
        "race": "beast", "foodItemId": "cat_food", "foodItemName": "猫粮",
        "activeSkill": "", "passiveSkill": "", "upgradeable": False,
    },
    BAJIE_ASSET_ID: {
        "rarity": "rare", "basePower": 4, "maxLevel": BAJIE_MAX_LEVEL,
        "maxHunger": BAJIE_MAX_HUNGER, "hungerDecayPerDay": BAJIE_DAILY_HUNGER_DECAY,
        "hungerLossOnDungeonClear": 20, "hungerGain": BAJIE_FEED_GAIN,
        "race": "dragon", "foodItemId": "mithril_ore", "foodItemName": "秘银矿",
        "activeSkill": "", "passiveSkill": "满饱食度时战力翻倍",
        "upgradeable": True,
    },
}


class PortalError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 409):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def beijing_date() -> str:
    return dt.datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()


def _json_list(raw: str | None) -> list:
    try:
        value = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def _json_object(raw: str | None) -> dict:
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _integer(value: object, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


RESOURCE_DEFINITION_DEFAULTS = (
    ("coins", "金币", "个", "currency", 0, None, 10),
    ("diamonds", "钻石", "颗", "currency", 0, None, 20),
    ("stamina", "每日体力", "点", "daily", 0, 5, 30),
    ("mithril_ore", "秘银矿", "份", "consumable", 0, None, 39),
    ("salary_card", "工资卡", "张", "consumable", 0, None, 40),
    ("cat_food", "猫粮", "袋", "consumable", 0, None, 41),
    ("phantom_fruit", "幻兽果", "份", "consumable", 0, None, 43),
    ("fairy_dew", "精灵露", "份", "consumable", 0, None, 44),
    ("undead_residue", "亡灵残渣", "份", "consumable", 0, None, 45),
    ("armor_fragments", "防具碎片", "片", "material", 0, None, 50),
    ("weapon_fragments", "武器碎片", "片", "material", 0, None, 60),
    ("no_injury_certificates", "无伤之证", "个", "material", 0, None, 61),
    ("completion_certificates", "通关之证", "个", "material", 0, None, 62),
    ("rare_equipment_fragments", "稀有装备碎片", "片", "material", 0, None, 70),
    ("rare_pet_fragments", "稀有宠物碎片", "片", "material", 0, None, 80),
    ("pet_fragments:ordinary", "普通宠物碎片", "片", "material", 0, None, 81),
    ("pet_fragments:advanced", "高级宠物碎片", "片", "material", 0, None, 82),
    ("pet_fragments:legendary", "传说宠物碎片", "片", "material", 0, None, 84),
    ("armor_fragment:head", "头部碎片", "片", "material", 0, None, 101),
    ("armor_fragment:chest", "胸部碎片", "片", "material", 0, None, 102),
    ("armor_fragment:leftHand", "左手碎片", "片", "material", 0, None, 103),
    ("armor_fragment:rightHand", "右手碎片", "片", "material", 0, None, 104),
    ("armor_fragment:leftLeg", "左腿碎片", "片", "material", 0, None, 105),
    ("armor_fragment:rightLeg", "右腿碎片", "片", "material", 0, None, 106),
    ("armor_fragments:ordinary", "普通防具碎片", "片", "material", 0, None, 51),
    ("armor_fragments:advanced", "高级防具碎片", "片", "material", 0, None, 52),
    ("armor_fragments:rare", "稀有防具碎片", "片", "material", 0, None, 53),
    ("armor_fragments:legendary", "传说防具碎片", "片", "material", 0, None, 54),
)


def ensure_resource_definition(db: Session, resource_key: str, *, display_name: str | None = None,
                               unit: str = "个", resource_group: str = "general",
                               default_amount: int = 0, daily_limit: int | None = None,
                               sort_order: int = 9999) -> GameResourceDefinition:
    """Return a catalog row, creating a safe generic definition when needed."""
    key = str(resource_key or "").strip()[:100]
    if not key:
        raise PortalError("VALIDATION_ERROR", "资源键不能为空", 400)
    definition = db.query(GameResourceDefinition).filter_by(resource_key=key).first()
    if definition is not None:
        return definition
    definition = GameResourceDefinition(
        resource_key=key,
        display_name=str(display_name or key)[:160],
        unit=str(unit or "个")[:30],
        resource_group=str(resource_group or "general")[:40],
        editable=str(resource_group or "general") == "material",
        default_amount=max(0, int(default_amount)),
        daily_limit=(max(0, int(daily_limit)) if daily_limit is not None else None),
        sort_order=int(sort_order),
        metadata_json="{}",
        revision=1,
    )
    db.add(definition)
    db.flush()
    return definition


def ensure_builtin_resource_definitions(db: Session) -> None:
    for key, label, unit, group, default, daily_limit, order in RESOURCE_DEFINITION_DEFAULTS:
        definition = ensure_resource_definition(
            db, key, display_name=label, unit=unit, resource_group=group,
            default_amount=default, daily_limit=daily_limit, sort_order=order,
        )
        definition.display_name = label
        definition.unit = unit
        definition.resource_group = group
        definition.daily_limit = daily_limit
        definition.sort_order = order
        definition.editable = group == "material"
    legacy_meat = db.query(GameResourceDefinition).filter_by(resource_key="roast_meat").first()
    if legacy_meat is not None:
        legacy_meat.enabled = False
        legacy_meat.display_name = "已停用食物"


def _legacy_resource_value(db: Session, student_id: int, resource_key: str) -> int | None:
    if resource_key == "diamonds":
        wallet = db.query(GameWallet).filter_by(student_id=student_id).first()
        return max(0, int(wallet.balance)) if wallet else None
    if resource_key == "coins":
        account = db.query(GameCoinAccount).filter_by(student_id=student_id).first()
        return max(0, int(account.coins)) if account else None
    if resource_key == "stamina":
        account = db.query(GameCoinAccount).filter_by(student_id=student_id).first()
        if account is None:
            return None
        student = db.query(Student).filter_by(id=student_id).first()
        return max(0, daily_stamina_limit(student) - int(account.stamina_used))
    if resource_key == "cat_food":
        state = db.query(GamePetState).filter_by(student_id=student_id).first()
        return max(0, int(state.cat_food_count)) if state else None
    if resource_key == "roast_meat":
        return None
    state = db.query(GameGachaState).filter_by(student_id=student_id).first()
    if state is None:
        return None
    if resource_key == "armor_fragments":
        return max(0, int(state.armor_fragments))
    if resource_key == "weapon_fragments":
        return max(0, int(state.weapon_fragments))
    if resource_key == "rare_equipment_fragments":
        return max(0, int(state.rare_equipment_fragments))
    if resource_key == "rare_pet_fragments":
        return max(0, int(state.rare_pet_fragments))
    if resource_key.startswith("armor_fragment:"):
        slot = resource_key.split(":", 1)[1]
        return max(0, int(_json_object(state.armor_fragments_by_slot_json).get(slot) or 0))
    return None


def _default_resource_amount(db: Session, student_id: int, resource_key: str, definition: GameResourceDefinition) -> int:
    legacy = _legacy_resource_value(db, student_id, resource_key)
    if legacy is not None:
        return legacy
    return max(0, int(definition.default_amount or 0))


def _mirror_resource_legacy(db: Session, student_id: int, resource_key: str, amount: int) -> None:
    amount = max(0, int(amount))
    if resource_key == "diamonds":
        wallet = db.query(GameWallet).filter_by(student_id=student_id).first()
        if wallet is None:
            wallet = next((item for item in db.new
                           if isinstance(item, GameWallet) and item.student_id == student_id), None)
        if wallet is None:
            wallet = GameWallet(student_id=student_id, balance=amount)
            db.add(wallet)
        else:
            wallet.balance = amount
        return
    if resource_key == "coins":
        account = db.query(GameCoinAccount).filter_by(student_id=student_id).first()
        if account is not None:
            account.coins = amount
        return
    if resource_key == "stamina":
        account = db.query(GameCoinAccount).filter_by(student_id=student_id).first()
        if account is not None:
            student = db.query(Student).filter_by(id=student_id).first()
            account.stamina_used = max(0, daily_stamina_limit(student) - amount)
        return
    if resource_key == "cat_food":
        state = db.query(GamePetState).filter_by(student_id=student_id).first()
        if state is not None:
            state.cat_food_count = amount
        return
    if resource_key == "roast_meat":
        return
    state = db.query(GameGachaState).filter_by(student_id=student_id).first()
    if state is None:
        return
    if resource_key == "armor_fragments":
        state.armor_fragments = amount
    elif resource_key == "weapon_fragments":
        state.weapon_fragments = amount
    elif resource_key == "rare_equipment_fragments":
        state.rare_equipment_fragments = amount
    elif resource_key == "rare_pet_fragments":
        state.rare_pet_fragments = amount
    elif resource_key.startswith("armor_fragment:"):
        slot = resource_key.split(":", 1)[1]
        fragments = _json_object(state.armor_fragments_by_slot_json)
        fragments[slot] = amount
        state.armor_fragments_by_slot_json = json.dumps(fragments, ensure_ascii=False)


def ensure_resource_balance(db: Session, student_id: int, resource_key: str) -> GameResourceBalance:
    key = str(resource_key or "").strip()[:100]
    definition = db.query(GameResourceDefinition).filter_by(resource_key=key).first()
    if definition is None:
        ensure_builtin_resource_definitions(db)
        definition = ensure_resource_definition(db, key)
    balance = db.query(GameResourceBalance).filter_by(
        student_id=student_id, resource_key=definition.resource_key
    ).first()
    if balance is None:
        balance = GameResourceBalance(
            student_id=student_id,
            resource_key=definition.resource_key,
            amount=_default_resource_amount(db, student_id, definition.resource_key, definition),
            revision=1,
        )
        db.add(balance)
        db.flush()
        account = db.query(GameCoinAccount).filter_by(student_id=student_id).first()
        if account is not None:
            account.cloud_synced_at = None
    _mirror_resource_legacy(db, student_id, definition.resource_key, int(balance.amount))
    return balance


def get_resource_amount(db: Session, student_id: int, resource_key: str) -> int:
    return max(0, int(ensure_resource_balance(db, student_id, resource_key).amount))


def set_resource_amount(db: Session, student_id: int, resource_key: str, amount: int) -> int:
    balance = ensure_resource_balance(db, student_id, resource_key)
    balance.amount = max(0, int(amount))
    balance.revision = max(1, int(balance.revision or 0) + 1)
    balance.cloud_synced_at = None
    _mirror_resource_legacy(db, student_id, resource_key, balance.amount)
    account = db.query(GameCoinAccount).filter_by(student_id=student_id).first()
    if account is not None:
        account.cloud_synced_at = None
    return int(balance.amount)


def adjust_resource_amount(db: Session, student_id: int, resource_key: str, delta: int) -> int:
    return set_resource_amount(db, student_id, resource_key,
                               get_resource_amount(db, student_id, resource_key) + int(delta))


def resource_catalog(db: Session, student: Student, *, today: str | None = None) -> list[dict]:
    today = today or beijing_date()
    ensure_builtin_resource_definitions(db)
    query = db.query(GameResourceDefinition).filter_by(enabled=True)
    definitions = query.order_by(
        GameResourceDefinition.sort_order.asc(), GameResourceDefinition.resource_key.asc()
    ).all()
    items = []
    for definition in definitions:
        amount = get_resource_amount(db, student.id, definition.resource_key)
        maximum = int(definition.daily_limit) if definition.daily_limit is not None else None
        if definition.resource_key == "stamina":
            maximum = daily_stamina_limit(student)
        items.append({"target": definition.resource_key, "label": definition.display_name,
                      "value": amount, "unit": definition.unit, "maximum": maximum,
                      "group": definition.resource_group, "editable": True,
                      "revision": int(definition.revision or 1)})
    return items


def daily_stamina_limit(student: Student | None) -> int:
    return DAILY_STAMINA


def ensure_account(db: Session, student_id: int, today: str | None = None) -> GameCoinAccount:
    today = today or beijing_date()
    account = db.query(GameCoinAccount).filter_by(student_id=student_id).first()
    day_changed = account is None or account.stamina_date != today
    if account is None:
        account = GameCoinAccount(
            student_id=student_id,
            coins=0,
            stamina_date=today,
            stamina_used=0,
            revision=1,
        )
        db.add(account)
        db.flush()
    elif day_changed:
        account.stamina_date = today
        account.stamina_used = 0
        account.revision += 1
        account.cloud_synced_at = None

    ensure_builtin_resource_definitions(db)
    if day_changed:
        set_resource_amount(db, student_id, "stamina", daily_stamina_limit(
            db.query(Student).filter_by(id=student_id).first()
        ))
    else:
        ensure_resource_balance(db, student_id, "stamina")
    ensure_resource_balance(db, student_id, "coins")
    ensure_resource_balance(db, student_id, "diamonds")
    return account


def ensure_gacha_state(db: Session, student_id: int) -> GameGachaState:
    state = db.query(GameGachaState).filter_by(student_id=student_id).first()
    if state is None:
        state = GameGachaState(
            student_id=student_id,
            banner_id=GACHA_BANNER_ID,
            draw_count=0,
            armor_fragments=0,
            armor_fragments_by_slot_json="{}",
            rare_equipment_fragments=0,
            rare_pet_fragments=0,
            revision=1,
        )
        db.add(state)
        db.flush()
    elif int(state.draw_count or 0) > 0 and int(state.draws_since_rare or 0) == 0:
        has_current_pity_draw = db.query(GameGachaDraw.id).filter(
            GameGachaDraw.student_id == student_id,
            GameGachaDraw.config_version >= GACHA_PITY_CONFIG_VERSION,
        ).first()
        if not has_current_pity_draw:
            # Legacy draws did not record pity progress; preserve their count so
            # accounts that already passed nine draws receive the next rare.
            state.draws_since_rare = min(GACHA_RARE_PITY_INTERVAL - 1, int(state.draw_count))
    for key in ("armor_fragments", "weapon_fragments", "rare_equipment_fragments", "rare_pet_fragments"):
        ensure_resource_balance(db, student_id, key)
    for slot in ARMOR_SLOT_IDS:
        ensure_resource_balance(db, student_id, f"armor_fragment:{slot}")
    for rarity in RARITY_ORDER:
        ensure_resource_balance(db, student_id, f"armor_fragments:{rarity}")
    return state


def ensure_pet_state(db: Session, student_id: int) -> GamePetState:
    state = db.query(GamePetState).filter_by(student_id=student_id).first()
    if state is None:
        state = GamePetState(
            student_id=student_id,
            cat_food_count=0,
            revision=1,
        )
        db.add(state)
        db.flush()
    _migrate_legacy_pet_food_balance(db, student_id)
    for food_key in PET_FOOD_KEYS:
        ensure_resource_balance(db, student_id, food_key)
    return state


def _migrate_legacy_pet_food_balance(db: Session, student_id: int) -> None:
    """Move legacy roast-meat stock into its one-for-one mithril replacement."""
    legacy = db.query(GameResourceBalance).filter_by(
        student_id=student_id, resource_key="roast_meat",
    ).first()
    if legacy is None or int(legacy.amount or 0) <= 0:
        return
    mithril = db.query(GameResourceBalance).filter_by(
        student_id=student_id, resource_key="mithril_ore",
    ).first()
    if mithril is None:
        if db.query(GameResourceDefinition).filter_by(resource_key="mithril_ore").first() is None:
            ensure_builtin_resource_definitions(db)
        mithril = GameResourceBalance(student_id=student_id, resource_key="mithril_ore", amount=0)
        db.add(mithril)
        db.flush()
    mithril.amount = max(0, int(mithril.amount or 0)) + max(0, int(legacy.amount or 0))
    mithril.revision = max(0, int(mithril.revision or 0)) + 1
    legacy.amount = 0
    legacy.revision = max(0, int(legacy.revision or 0)) + 1


def ensure_achievement_state(db: Session, student_id: int) -> GameAchievementState:
    state = db.query(GameAchievementState).filter_by(student_id=student_id).first()
    if state is None:
        state = GameAchievementState(student_id=student_id, revision=1)
        db.add(state)
        db.flush()
    return state


def _wallet_diamonds(db: Session, student_id: int) -> int:
    return get_resource_amount(db, student_id, "diamonds")


def resource_balances_snapshot(db: Session, student: Student, *, today: str | None = None) -> dict:
    """Return the complete catalog keyed by resource key for every consumer."""
    today = today or beijing_date()
    ensure_account(db, student.id, today)
    ensure_builtin_resource_definitions(db)
    definitions = db.query(GameResourceDefinition).filter_by(enabled=True).order_by(
        GameResourceDefinition.sort_order.asc(), GameResourceDefinition.resource_key.asc()
    ).all()
    return {definition.resource_key: get_resource_amount(db, student.id, definition.resource_key)
            for definition in definitions}


def _mark_student_snapshot_pending(db: Session, student_id: int) -> None:
    account = db.query(GameCoinAccount).filter_by(student_id=student_id).first()
    if account is not None:
        account.cloud_synced_at = None
    for asset in _assets(db, student_id):
        asset.cloud_synced_at = None


def _assets(db: Session, student_id: int) -> list[GameAsset]:
    return db.query(GameAsset).filter_by(student_id=student_id).order_by(GameAsset.id.asc()).all()


def _migrate_legacy_swords(db: Session, student_id: int) -> None:
    """Normalize pre-blueprint swords for databases created before schema v29."""
    legacy = db.query(GameAsset).filter_by(student_id=student_id, asset_id="lost-sword").first()
    if legacy is None:
        return
    current = db.query(GameAsset).filter_by(student_id=student_id, asset_id=SWORD_ASSET_ID).first()
    if current is not None:
        db.delete(legacy)
        return
    legacy.asset_id = SWORD_ASSET_ID
    legacy.kind = "equipment"
    legacy.name = "全村最好的剑"
    legacy.slot = "weapon"
    legacy.power_bonus = SWORD_POWER
    legacy.level = 0
    legacy.durability = SWORD_DURABILITY
    legacy.max_durability = SWORD_DURABILITY


def consume_equipped_sword(db: Session, student: Student, *, today: str | None = None) -> dict | None:
    """Spend one durability only when a new daily or dungeon run is created."""
    today = today or beijing_date()
    _migrate_legacy_swords(db, student.id)
    account = ensure_account(db, student.id, today)
    weapon = next(
        (asset for asset in _assets(db, student.id)
         if asset.kind == "equipment" and asset.slot == "weapon"
         and asset.equipped and _is_crafted_weapon_asset(asset.asset_id)
         and int(getattr(asset, "durability", 0) or 0) > 0),
        None,
    )
    if weapon is None:
        return None
    weapon.durability = max(0, int(weapon.durability) - 1)
    weapon.revision = max(0, int(weapon.revision or 0)) + 1
    account.revision = max(0, int(account.revision or 0)) + 1
    depleted = int(weapon.durability) == 0
    asset_id = weapon.asset_id
    weapon_level = max(0, int(weapon.level or 0))
    if depleted:
        # Upgrade state lives on the permanent blueprint account row.
        weapon.equipped = False
        db.delete(weapon)
    _mark_student_snapshot_pending(db, student.id)
    return {"assetId": asset_id, "durability": int(weapon.durability),
            "depleted": depleted, "level": weapon_level}


def _weapon_progress_snapshot(db: Session, student_id: int,
                              blueprint_id: str = NO_INJURY_BLADE_BLUEPRINT_ID) -> dict:
    definition = WEAPON_BY_BLUEPRINT_ID.get(blueprint_id)
    weapon_id = definition[0] if definition else NO_INJURY_BLADE_ID
    max_level = _weapon_profile(weapon_id, db=db)["maxLevel"]
    blueprint = db.query(GameAsset).filter_by(
        student_id=student_id, asset_id=blueprint_id
    ).first()
    level = max(0, min(max_level, int(blueprint.level or 0))) if blueprint else 0
    runs = max(0, int(blueprint.upgrade_progress or 0)) if blueprint else 0
    remaining = max(0, WEAPON_UPGRADE_RUNS_REQUIRED - runs) if level < max_level else 0
    return {"level": level, "maxLevel": max_level, "successfulRuns": runs,
            "runsRequired": WEAPON_UPGRADE_RUNS_REQUIRED, "runsRemaining": remaining,
            "upgradeReady": bool(blueprint and level < max_level and runs >= WEAPON_UPGRADE_RUNS_REQUIRED)}


def _weapon_skill_descriptors(weapon_id: str) -> list[dict]:
    description = WEAPON_SKILLS.get(weapon_id, "")
    if not description:
        return []
    return [{"skillId": weapon_id, "displayName": WEAPON_DEFINITIONS[weapon_id]["name"],
             "effectText": description}]


def weapon_skill_events(weapon_asset_id: str | None, triggered: object,
                        actual_value: float | int | None = None) -> list[dict]:
    """Return display-ready skill events for cloud-confirmed answer feedback."""
    weapon_id, definition = _weapon_definition(weapon_asset_id)
    if not weapon_id or not isinstance(triggered, (list, tuple)):
        return []
    effect = WEAPON_SKILLS.get(weapon_id, "")
    display_name = str((definition or {}).get("name") or weapon_id)
    return [{
        "skillId": weapon_id,
        "displayName": display_name,
        "effectText": effect,
        "actualValue": actual_value,
    } for _ in triggered]


def freeze_v7_weapon_loadout(db: Session, student: Student, requested: object = None,
                             *, today: str | None = None) -> dict:
    """Validate, charge, and freeze up to three owned weapons for one v7 run."""
    today = today or beijing_date()
    assets = _assets(db, student.id)
    equipped = next((asset for asset in assets if asset.kind == "equipment" and asset.slot == "weapon"
                     and asset.equipped and _is_crafted_weapon_asset(asset.asset_id)
                     and int(asset.durability or 0) > 0), None)
    if isinstance(requested, dict):
        main_id = str(requested.get("mainWeaponId") or "").strip() or None
        raw_secondary = requested.get("secondaryWeaponIds", [])
        secondary_ids = raw_secondary if isinstance(raw_secondary, list) else []
        secondary_ids = [str(value).strip() for value in secondary_ids if str(value).strip()]
    else:
        main_id = str(equipped.asset_id) if equipped else None
        secondary_ids = []
    if len(secondary_ids) > 2 or len(secondary_ids) + (main_id is not None) > 3:
        raise PortalError("VALIDATION_ERROR", "一次最多携带三把武器", 400)
    if len(set(([main_id] if main_id else []) + secondary_ids)) != len(secondary_ids) + (main_id is not None):
        raise PortalError("VALIDATION_ERROR", "携带武器不能重复", 400)
    if main_id and (equipped is None or equipped.asset_id != main_id):
        raise PortalError("INVALID_STATE", "主武器必须来自当前主武器栏", 409)
    by_id = {asset.asset_id: asset for asset in assets if asset.kind == "equipment"
             and asset.slot == "weapon" and _is_crafted_weapon_asset(asset.asset_id)}
    chosen_ids = ([main_id] if main_id else []) + secondary_ids
    chosen = []
    for asset_id in chosen_ids:
        asset = by_id.get(asset_id)
        if asset is None or int(asset.durability or 0) <= 0:
            raise PortalError("INVALID_STATE", "携带的武器不存在或耐久度不足", 409)
        chosen.append(asset)

    carried_set = set(chosen_ids)
    configured_base = float(game_runtime_config(db)["combat"]["basePower"])
    base_power = round(configured_base + sum(
        _asset_power(asset, today, db=db) for asset in assets
        if asset.equipped and asset.kind != "armor" and asset.asset_id not in carried_set
    ), 2)
    frozen = []
    account = ensure_account(db, student.id, today)
    for asset in chosen:
        weapon_id, definition = _weapon_definition(asset.asset_id)
        profile = _weapon_profile(weapon_id, int(asset.level or 0), db=db)
        # Durability is only spent by a successful settlement, so a new run
        # freezes the starting value without charging it.
        before = max(0, int(asset.durability or 0))
        after = before
        frozen.append({
            "itemId": asset.asset_id, "damageType": definition["damageType"],
            "power": round(float(profile["power"]), 2), "durabilityAtStart": before,
            "durabilityAfterStart": after, "skills": _weapon_skill_descriptors(weapon_id),
            "skillState": _initial_weapon_skill_state(weapon_id), "level": int(profile["level"]),
        })
    if chosen:
        account.revision = max(0, int(account.revision or 0)) + 1
        _mark_student_snapshot_pending(db, student.id)
    main_asset = next((asset for asset in chosen if asset.asset_id == main_id), None)
    return {
        "mainWeaponId": main_id, "secondaryWeaponIds": secondary_ids,
        "carriedWeaponIds": chosen_ids, "currentWeaponId": main_id,
        "weapons": frozen, "basePower": base_power,
        "currentWeaponLevel": max(0, min(2, int(main_asset.level or 0))) if main_asset else 0,
        "actualPower": round(base_power + float(next(
            (item["power"] for item in frozen if item["itemId"] == main_id), 0
        )), 2),
    }


def freeze_v8_weapon_loadout(db: Session, student: Student, *, today: str | None = None) -> dict:
    """Freeze persistent weapon slots and charge only the main weapon at entry."""
    today = today or beijing_date()
    assets = _assets(db, student.id)
    main = next((asset for asset in assets if asset.kind == "equipment" and asset.slot == "weapon"
                 and asset.equipped and _is_crafted_weapon_asset(asset.asset_id)
                 and int(asset.durability or 0) > 0), None)
    secondary = [next((asset for asset in assets if asset.kind == "equipment"
                       and asset.slot == f"secondaryWeapon{index}" and asset.equipped
                       and _is_crafted_weapon_asset(asset.asset_id)
                       and int(asset.durability or 0) > 0), None) for index in range(2)]
    chosen = ([main] if main else []) + [asset for asset in secondary if asset]
    carried = [asset.asset_id for asset in chosen]
    base_power = round(float(game_runtime_config(db)["combat"]["basePower"]) + sum(
        _asset_power(asset, today, db=db) for asset in assets
        if asset.equipped and asset.kind != "armor" and asset.asset_id not in carried
        and not _is_crafted_weapon_asset(asset.asset_id)
    ), 2)
    frozen = []
    account = ensure_account(db, student.id, today)
    for asset in chosen:
        weapon_id, definition = _weapon_definition(asset.asset_id)
        profile = _weapon_profile(weapon_id, int(asset.level or 0), db=db)
        # The success settlement spends durability; entering or activating a
        # run only records which weapons were used.
        before = max(0, int(asset.durability or 0))
        activated = asset is main
        after = before
        frozen.append({
            "itemId": asset.asset_id, "damageType": definition["damageType"],
            "power": round(float(profile["power"]), 2), "level": int(profile["level"]),
            "skills": _weapon_skill_descriptors(weapon_id),
            "skillState": _initial_weapon_skill_state(weapon_id),
            "durabilityAtRunStart": before, "durabilityAfterActivation": after,
            "activatedInRun": activated,
        })
    if main:
        account.revision = int(account.revision or 0) + 1
        _mark_student_snapshot_pending(db, student.id)
    return {
        "mainWeaponId": main.asset_id if main else None,
        "secondaryWeaponIds": [asset.asset_id if asset else None for asset in secondary],
        "carriedWeaponIds": carried, "activatedWeaponIds": [main.asset_id] if main else [],
        "currentWeaponId": main.asset_id if main else None, "weapons": frozen,
        "basePower": base_power,
        "actualPower": round(base_power + float(next((item["power"] for item in frozen
                                                       if item["itemId"] == (main.asset_id if main else None)), 0)), 2),
        "currentWeaponLevel": int(main.level or 0) if main else 0,
    }


def activate_run_weapon(db: Session, student: Student, loadout: dict, target_id: str) -> dict:
    """Charge a carried weapon once on first use, then switch for free."""
    target = str(target_id or "").strip()
    if target not in {str(item or "") for item in loadout.get("carriedWeaponIds", [])}:
        raise PortalError("INVALID_STATE", "目标武器不在本轮携带栏")
    weapons = loadout.get("weapons") if isinstance(loadout.get("weapons"), list) else []
    frozen = next((item for item in weapons if isinstance(item, dict) and item.get("itemId") == target), None)
    if frozen is None:
        raise PortalError("INVALID_STATE", "本轮武器快照不存在")
    activated = loadout.get("activatedWeaponIds") if isinstance(loadout.get("activatedWeaponIds"), list) else []
    if target not in activated:
        asset = db.query(GameAsset).filter_by(student_id=student.id, asset_id=target, kind="equipment").first()
        if asset is None or int(asset.durability or 0) <= 0:
            raise PortalError("INVALID_STATE", "副武器耐久不足，无法启用")
        # Activating a carried weapon no longer spends durability; it only
        # records the weapon as used for this run's success settlement.
        frozen["durabilityAfterActivation"] = int(asset.durability)
        activated.append(target)
        loadout["activatedWeaponIds"] = activated
    loadout["currentWeaponId"] = target
    loadout["actualPower"] = round(float(loadout.get("basePower") or 0) + float(frozen.get("power") or 0), 2)
    return frozen


def freeze_checkin_loadout(db: Session, student: Student, *, today: str | None = None,
                           contract_version: int = 5, weapon_loadout: object = None,
                           daily_mode: str = "normal") -> dict:
    """Freeze daily attack stats before consuming one equipped weapon durability."""
    today = today or beijing_date()
    _migrate_legacy_swords(db, student.id)
    assets = _assets(db, student.id)
    rules = game_runtime_config(db)
    armor_effects = _armor_v5_effects(assets, db=db)
    armor_max_hp, max_hp_bonus_rate = _armor_v5_max_hp(assets, db=db)
    asset_config_revision = max(0, int(rules.get("_revision", 0)))
    weapon = next((asset for asset in assets
                   if asset.kind == "equipment" and asset.slot == "weapon" and asset.equipped
                   and _is_crafted_weapon_asset(asset.asset_id)
                   and int(getattr(asset, "durability", 0) or 0) > 0), None)
    actual_power = round(_run_power(assets, today, db=db), 2)
    effective_power = actual_power
    max_hp = armor_max_hp
    weapon_id, weapon_definition = _weapon_definition(weapon.asset_id) if weapon else (None, None)
    level = max(0, min(2, int(weapon.level or 0))) if weapon else None
    if int(contract_version or 5) >= 8:
        loadout = freeze_v8_weapon_loadout(db, student, today=today)
        series_data = daily_monster_series_for_date(today)
        monster = dict(series_data["series"][daily_mode])
        current_weapon = next((item for item in loadout["weapons"]
                               if item["itemId"] == loadout["currentWeaponId"]), None)
        weapon_asset_id = current_weapon["itemId"] if current_weapon else ""
        weapon_id, weapon_definition = _weapon_definition(weapon_asset_id)
        weapon_level = loadout["currentWeaponLevel"] if current_weapon else None
        loadout["actualPower"] = round(loadout["basePower"] + (float(current_weapon["power"]) if current_weapon else 0), 2)
        return {
            "actual_power": loadout["actualPower"], "attack_power": loadout["actualPower"],
            "power_cap": float(rules["combat"]["checkInPowerCap"]), "contract_version": int(contract_version),
            "current_hp": max_hp, "max_hp": max_hp, "max_hp_bonus_rate": max_hp_bonus_rate,
            "shield_on_run_start": float(armor_effects["shieldOnRunStart"]),
            "shield_remaining": float(armor_effects["shieldOnRunStart"]),
            "damage_reduction_rate": float(armor_effects["damageReductionRate"]),
            "dodge_chance": float(armor_effects["dodgeChance"]),
            "counter_chance": float(armor_effects["counterChance"]),
            "counter_damage": float(armor_effects["counterDamage"]),
            "heal_every_correct_count": int(armor_effects["healEveryCorrectCount"]),
            "heal_max_hp_rate": float(armor_effects["healMaxHpRate"]),
            "correct_answers_toward_healing": 0,
            "asset_config_revision": asset_config_revision,
            "run_start_asset_config_revision": asset_config_revision,
            "damage_cap": float(rules["combat"]["checkInPowerCap"]),
            "chest_energy": 0.0, "chest_tier": "none", "question_batch_size": 20,
            "question_batch_index": 0, "monster_combat_version": 7,
            "matchup_formula_version": MATCHUP_FORMULA_EFFECTIVE_POWER,
            "daily_monster_date": today, "daily_monster_id": monster["monsterId"],
            "daily_armor_type": monster["armorType"], "monster_snapshot": monster,
            "enemy_max_hp": float(monster["enemyMaxHp"]),
            "enemy_max_armor": float(monster["enemyMaxArmor"]),
            "monster_series": series_data["series"], "series_id": series_data["seriesId"],
            "monster_assignment_version": series_data["monsterAssignmentVersion"],
            "weapon_asset_id": weapon_asset_id, "weapon_power": current_weapon["power"] if current_weapon else 0.0,
            "weapon_damage_type": current_weapon["damageType"] if current_weapon else "",
            "weapon_level": weapon_level,
            "combo_required": (5 - weapon_level if weapon_id == NO_INJURY_BLADE_ID else None),
            "combo_correct_count": 0, "answer_combo": 0, "weapon_loadout": loadout,
            "current_weapon_id": loadout["currentWeaponId"], "weapon_switch": None,
            "daily_mode": daily_mode,
            "reward_multiplier": {"normal": 1, "elite": 1.5, "boss": 2}[daily_mode],
            "daily_selection_status": "in_progress",
        }
    if int(contract_version or 5) >= 7:
        if daily_mode not in {"normal", "elite", "boss"}:
            raise PortalError("VALIDATION_ERROR", "每日难度无效", 400)
        loadout = freeze_v7_weapon_loadout(db, student, weapon_loadout, today=today)
        series_data = daily_monster_series_for_date(today)
        mode_tier = {"normal": "normal", "elite": "elite", "boss": "boss"}[daily_mode]
        monster = dict(series_data["series"][mode_tier])
        current_weapon = next((item for item in loadout["weapons"]
                               if item["itemId"] == loadout["currentWeaponId"]), None)
        weapon_asset_id = current_weapon["itemId"] if current_weapon else ""
        weapon_id, weapon_definition = _weapon_definition(weapon_asset_id)
        weapon_level = loadout["currentWeaponLevel"] if current_weapon else None
        loadout["actualPower"] = round(loadout["basePower"] + (
            float(current_weapon["power"]) if current_weapon else 0
        ), 2)
        return {
            "actual_power": loadout["actualPower"], "attack_power": loadout["actualPower"],
            "power_cap": float(rules["combat"]["checkInPowerCap"]), "contract_version": 7,
            "current_hp": max_hp, "max_hp": max_hp, "max_hp_bonus_rate": max_hp_bonus_rate,
            "shield_on_run_start": float(armor_effects["shieldOnRunStart"]),
            "shield_remaining": float(armor_effects["shieldOnRunStart"]),
            "damage_reduction_rate": float(armor_effects["damageReductionRate"]),
            "dodge_chance": float(armor_effects["dodgeChance"]),
            "counter_chance": float(armor_effects["counterChance"]),
            "counter_damage": float(armor_effects["counterDamage"]),
            "heal_every_correct_count": int(armor_effects["healEveryCorrectCount"]),
            "heal_max_hp_rate": float(armor_effects["healMaxHpRate"]),
            "correct_answers_toward_healing": 0,
            "asset_config_revision": asset_config_revision,
            "run_start_asset_config_revision": asset_config_revision,
            "damage_cap": float(rules["combat"]["checkInPowerCap"]),
            "chest_energy": 0.0, "chest_tier": "none", "question_batch_size": 20,
            "question_batch_index": 0, "monster_combat_version": 7,
            "matchup_formula_version": MATCHUP_FORMULA_EFFECTIVE_POWER,
            "daily_monster_date": today, "daily_monster_id": monster["monsterId"],
            "daily_armor_type": monster["armorType"], "monster_snapshot": monster,
            "enemy_max_hp": float(monster["enemyMaxHp"]),
            "enemy_max_armor": float(monster["enemyMaxArmor"]),
            "monster_series": series_data["series"], "series_id": series_data["seriesId"],
            "monster_assignment_version": series_data["monsterAssignmentVersion"],
            "weapon_asset_id": weapon_asset_id,
            "weapon_power": current_weapon["power"] if current_weapon else 0.0,
            "weapon_damage_type": current_weapon["damageType"] if current_weapon else "",
            "weapon_level": weapon_level,
            "combo_required": (5 - weapon_level if weapon_id == NO_INJURY_BLADE_ID else None),
            "combo_correct_count": 0, "answer_combo": 0,
            "weapon_loadout": loadout, "current_weapon_id": loadout["currentWeaponId"],
            "weapon_switch": None, "daily_mode": daily_mode,
            "reward_multiplier": {"normal": 1, "elite": 1.5, "boss": 2}[daily_mode],
            "daily_selection_status": "in_progress",
        }
    consumption = consume_equipped_sword(db, student, today=today)
    monster = daily_monster_for_date(today)
    return {
        "actual_power": actual_power,
        "attack_power": effective_power,
        "power_cap": float(rules["combat"]["checkInPowerCap"]),
        "contract_version": 5,
        "current_hp": max_hp,
        "max_hp": max_hp,
        "max_hp_bonus_rate": max_hp_bonus_rate,
        "shield_on_run_start": float(armor_effects["shieldOnRunStart"]),
        "shield_remaining": float(armor_effects["shieldOnRunStart"]),
        "damage_reduction_rate": float(armor_effects["damageReductionRate"]),
        "dodge_chance": float(armor_effects["dodgeChance"]),
        "counter_chance": float(armor_effects["counterChance"]),
        "counter_damage": float(armor_effects["counterDamage"]),
        "heal_every_correct_count": int(armor_effects["healEveryCorrectCount"]),
        "heal_max_hp_rate": float(armor_effects["healMaxHpRate"]),
        "correct_answers_toward_healing": 0,
        "asset_config_revision": asset_config_revision,
        "run_start_asset_config_revision": asset_config_revision,
        "damage_cap": float(rules["combat"]["checkInPowerCap"]),
        "chest_energy": 0.0,
        "chest_tier": "none",
        "question_batch_size": 20,
        "question_batch_index": 0,
        "monster_combat_version": 3,
        "matchup_formula_version": MATCHUP_FORMULA_EFFECTIVE_POWER,
        "daily_monster_date": monster["dailyDate"],
        "daily_monster_id": monster["monsterId"],
        "daily_armor_type": monster["armorType"],
        "weapon_asset_id": weapon.asset_id if weapon else "",
        "weapon_power": round(_asset_power(weapon, today, db=db), 2) if weapon else 0.0,
        "weapon_damage_type": weapon_definition["damageType"] if weapon_definition else "",
        "weapon_level": level,
        "combo_required": 5 - level if weapon_id == NO_INJURY_BLADE_ID else None,
        "combo_correct_count": 0,
        "weapon_consumed": consumption,
    }


def _award_run_resource(db: Session, student: Student, *, run_id: str, resource_key: str,
                        amount: int, reason: str, today: str | None = None) -> dict | None:
    key = f"{reason}:{student.id}:{run_id}:{resource_key}"
    existing = db.query(GameCoinTransaction).filter_by(idempotency_key=key).first()
    if existing:
        return {"resourceKey": resource_key, "amount": amount, "transactionId": str(existing.id)}
    today = today or beijing_date()
    account = ensure_account(db, student.id, today)
    adjust_resource_amount(db, student.id, resource_key, amount)
    account.revision += 1
    transaction = _write_transaction(
        db, student, amount=amount, reason=reason, reference_id=run_id,
        idempotency_key=key, details={"runId": run_id, "resourceKey": resource_key, "amount": amount},
        currency=resource_key,
    )
    return {"resourceKey": resource_key, "amount": amount, "transactionId": str(transaction.id)}


def award_successful_run_resources(db: Session, student: Student, *, run_id: str,
                                   no_damage: bool, daily_checkin: bool = False,
                                   contract_version: int = 2,
                                   today: str | None = None,
                                   reward_multiplier: float = 1.0) -> list[dict]:
    awards = []
    import math

    factor = max(0.0, float(reward_multiplier))
    version = int(contract_version or 2)
    # Daily v9 changed only the base resource quantities. Dungeon rewards and
    # already-created daily runs keep their frozen one-and-one amounts.
    completion_base = 2 if daily_checkin and version >= 9 else 1
    weapon_base = 3 if daily_checkin and version >= 9 else 1
    scaled_completion = math.floor(factor * completion_base)
    scaled_weapon = math.floor(factor * weapon_base)
    scaled_one = math.floor(factor)
    # Award order is part of the settlement payload the student page renders:
    # daily runs list the weapon fragments first, then the completion
    # certificate(s); dungeon runs list the completion certificate first.
    if daily_checkin:
        award = _award_run_resource(db, student, run_id=run_id, resource_key="weapon_fragments",
                                    amount=scaled_weapon, reason="daily_checkin_weapon_fragment", today=today)
        if award:
            awards.append(award)
    if version >= 3:
        completion_award = _award_run_resource(
            db, student, run_id=run_id, resource_key="completion_certificates",
            amount=scaled_completion, reason="successful_run_completion_certificate", today=today,
        )
        if completion_award:
            awards.append(completion_award)
    if daily_checkin and version < 7:
        meat_award = _award_run_resource(db, student, run_id=run_id, resource_key="roast_meat",
                                         amount=1, reason="daily_checkin_roast_meat", today=today)
        if meat_award:
            awards.append(meat_award)
    if no_damage:
        award = _award_run_resource(db, student, run_id=run_id,
                                    resource_key="no_injury_certificates", amount=scaled_one,
                                    reason="no_damage_certificate", today=today)
        if award:
            awards.append(award)
    return awards


def scale_daily_success_reward(reward: dict, multiplier: object) -> dict:
    """Scale each successful daily diamond component independently using floor."""
    import math

    result = dict(reward)
    components = result.get("components")
    if result.get("failure_reward") or not isinstance(components, dict):
        return result
    try:
        factor = max(0.0, float(multiplier))
    except (TypeError, ValueError, OverflowError):
        factor = 1.0
    keys = ("base_clear", "remaining_lives", "perfect_bonus", "sealed_bonus")
    for key in keys:
        if key in components:
            components[key] = math.floor(max(0, int(components[key] or 0)) * factor)
    result["total"] = sum(max(0, int(components.get(key) or 0)) for key in keys)
    result["components"] = components
    result["rewardMultiplier"] = factor
    return result


def consume_pet_hunger_on_dungeon_clear(db: Session, student_id: int, pet_id: str | None,
                                        run_id: str, *, today: str | None = None) -> dict | None:
    """Apply the v7 successful-dungeon hunger cost once to the frozen pet."""
    pet_id = str(pet_id or "").strip()
    if not pet_id or not run_id:
        return None
    key = f"pet-dungeon-hunger:{student_id}:{run_id}"
    prior = db.query(GameCoinTransaction).filter_by(idempotency_key=key).first()
    pet = db.query(GameAsset).filter_by(student_id=student_id, asset_id=pet_id, kind="pet").first()
    if pet is None:
        return None
    current = _pet_hunger(pet, today or beijing_date())
    if prior is None:
        before = current
        pet.hunger_value = max(0, before - 20)
        pet.revision = max(0, int(pet.revision or 0)) + 1
        pet.cloud_synced_at = None
        db.add(GameCoinTransaction(
            student_id=student_id, amount=-min(20, before), currency="pet_hunger",
            reason="successful_dungeon_pet_hunger", reference_id=run_id,
            idempotency_key=key,
            details_json=json.dumps({"runId": run_id, "petId": pet_id,
                                     "hungerBefore": before, "hungerAfter": pet.hunger_value},
                                    ensure_ascii=False),
        ))
    return {"petId": pet_id, "hunger": max(0, int(pet.hunger_value or 0)),
            "hungerLossOnDungeonClear": 20}


def record_weapon_run_progress(db: Session, student_id: int, weapon_asset_id: str | None,
                               run_id: str) -> bool:
    weapon_id, _ = _weapon_definition(weapon_asset_id)
    if not weapon_id or not run_id:
        return False
    profile = _weapon_profile(weapon_id, db=db)
    if profile["maxLevel"] <= 0:
        return False
    blueprint_id = WEAPON_DEFINITIONS[weapon_id]["blueprintId"]
    key = f"weapon-run-progress:{student_id}:{run_id}:{blueprint_id}"
    if db.query(GameCoinTransaction).filter_by(idempotency_key=key).first():
        return False
    blueprint = db.query(GameAsset).filter_by(student_id=student_id, asset_id=blueprint_id).first()
    if blueprint is None or int(blueprint.level or 0) >= profile["maxLevel"]:
        return False
    blueprint.upgrade_progress = max(0, int(blueprint.upgrade_progress or 0)) + 1
    blueprint.revision = max(0, int(blueprint.revision or 0)) + 1
    account = ensure_account(db, student_id)
    account.revision = max(0, int(account.revision or 0)) + 1
    db.add(GameCoinTransaction(
        student_id=student_id, amount=0, currency="coins", reason="weapon_run_progress",
        reference_id=run_id, idempotency_key=key,
        details_json=json.dumps({"runId": run_id, "blueprintId": blueprint_id,
                                 "successfulRuns": int(blueprint.upgrade_progress)}, ensure_ascii=False),
    ))
    _mark_student_snapshot_pending(db, student_id)
    db.flush()
    return True


def _durability_charged_at_run_start(frozen: dict) -> bool:
    """Legacy v7/v8 runs already spent durability when the run was created."""
    before = frozen.get("durabilityAtRunStart", frozen.get("durabilityAtStart"))
    after = frozen.get("durabilityAfterActivation", frozen.get("durabilityAfterStart"))
    if before is None or after is None:
        return False
    try:
        return int(after) < int(before)
    except (TypeError, ValueError, OverflowError):
        return False


def apply_success_weapon_durability(db: Session, student_id: int, run_id: str,
                                    loadout: object, *, today: str | None = None) -> list[dict]:
    """Spend one durability per weapon used by a successfully cleared run."""
    run_id = str(run_id or "").strip()
    if not run_id or not isinstance(loadout, dict):
        return []
    weapons = [item for item in (loadout.get("weapons") or []) if isinstance(item, dict)]
    # An empty list is a real state (for example a run entered with only
    # secondary weapons and no main weapon): nothing counts as used yet.
    raw_activated = loadout.get("activatedWeaponIds")
    activated = ({str(value) for value in raw_activated if value}
                 if isinstance(raw_activated, list) else None)
    owner = db.query(Student).filter_by(id=student_id).first()
    awards: list[dict] = []
    for frozen in weapons:
        asset_id = str(frozen.get("itemId") or "").strip()
        if not asset_id:
            continue
        if activated is not None and asset_id not in activated:
            continue
        key = f"weapon-durability-success:{student_id}:{run_id}:{asset_id}"
        previous = db.query(GameCoinTransaction).filter_by(idempotency_key=key).first()
        if previous is not None:
            details = _json_object(previous.details_json)
            awards.append({"assetId": asset_id,
                           "durabilityBefore": _integer(details.get("durabilityBefore")),
                           "durabilityAfter": _integer(details.get("durabilityAfter")),
                           "depleted": bool(details.get("depleted")),
                           "alreadyApplied": True})
            continue
        if _durability_charged_at_run_start(frozen):
            # The run paid durability at entry before this rule changed.
            continue
        asset = db.query(GameAsset).filter_by(
            student_id=student_id, asset_id=asset_id, kind="equipment"
        ).first()
        if asset is None:
            continue
        before = max(0, int(asset.durability or 0))
        after = max(0, before - 1)
        depleted = after == 0
        asset.durability = after
        asset.revision = int(asset.revision or 0) + 1
        if depleted:
            asset.equipped = False
            asset.slot = "inventory"
            db.delete(asset)
        if owner is not None:
            _write_transaction(
                db, owner, amount=-1, currency="weapon_durability",
                reason="success_weapon_durability", reference_id=run_id,
                idempotency_key=key,
                details={"runId": run_id, "assetId": asset_id,
                         "durabilityBefore": before, "durabilityAfter": after,
                         "depleted": depleted},
            )
        awards.append({"assetId": asset_id, "durabilityBefore": before,
                       "durabilityAfter": after, "depleted": depleted,
                       "alreadyApplied": False})
    if awards:
        account = ensure_account(db, student_id, today or beijing_date())
        account.revision = int(account.revision or 0) + 1
        _mark_student_snapshot_pending(db, student_id)
        db.flush()
    return awards


def _equipment_revision(assets: list[GameAsset]) -> int:
    return max((int(item.revision or 0) for item in assets), default=0)


def _pet_hunger(asset: GameAsset, today: str) -> int:
    if asset.kind != "pet":
        return 0
    if asset.hunger_value is None:
        asset.hunger_value = BAJIE_MAX_HUNGER if asset.asset_id == BAJIE_ASSET_ID else 100
        asset.hunger_date = today
        asset.revision = max(0, int(asset.revision or 0)) + 1
        asset.cloud_synced_at = None
        return BAJIE_MAX_HUNGER if asset.asset_id == BAJIE_ASSET_ID else 100
    maximum = 100
    previous_value = int(asset.hunger_value)
    asset.hunger_value = max(0, min(maximum, previous_value))
    if asset.hunger_date is None or previous_value != int(asset.hunger_value):
        asset.hunger_date = today
        asset.revision = max(0, int(asset.revision or 0)) + 1
        asset.cloud_synced_at = None
    return int(asset.hunger_value)


def _asset_power(asset: GameAsset, today: str, *, db: Session | None = None) -> float:
    if asset.kind == "armor":
        return 0.0
    if _is_crafted_weapon_asset(asset.asset_id):
        weapon_id, _ = _weapon_definition(asset.asset_id)
        return (float(_weapon_profile(weapon_id, int(asset.level or 0), db=db)["power"])
                if int(getattr(asset, "durability", 0) or 0) > 0 else 0.0)
    if asset.kind == "pet":
        base = _pet_base_power(asset, db=db)
        hunger = _pet_hunger(asset, today)
        if hunger <= 0:
            return 0.0
        if hunger < 50:
            return base * 0.5
        if asset.asset_id == BAJIE_ASSET_ID and hunger >= BAJIE_MAX_HUNGER:
            return base * 2
        return base
    return float(asset.power_bonus or 0)


def _pet_base_power(asset: GameAsset, *, db: Session | None = None) -> float:
    if asset.asset_id == BAJIE_ASSET_ID:
        return float(4 + max(0, min(BAJIE_MAX_LEVEL - 1, int(asset.level or 1) - 1)))
    asset_id = str(asset.asset_id or "")
    catalog_id = asset_id.partition("-copy-")[0]
    rarity = PET_ASSET_IDENTITIES.get(catalog_id, (None, None))[1]
    if rarity is None and db is not None:
        rarity = _catalog_asset_meta(db, catalog_id).get("rarity")
    if rarity == "legendary":
        return 6.0
    if asset.asset_id == "abandoned-cat":
        # New pets store their fixed starting power directly. Legacy upgraded
        # pets keep the cloud-confirmed value instead of being recalculated.
        stored = float(asset.power_bonus or 0)
        if int(asset.level or 0) > 0 and stored > 0:
            return stored
        return 3.0
    if asset.asset_id == "rare-cat":
        stored = float(asset.power_bonus or 0)
        return stored if stored > 0 else 4.0
    return max(0.0, float(asset.power_bonus or 0))


def _initial_weapon_skill_state(weapon_id: str) -> dict:
    if weapon_id == "laser-gun":
        return {"criticalChance": 1.0}
    return {}


def active_pet_id(db: Session, student_id: int) -> str | None:
    asset = db.query(GameAsset).filter_by(student_id=student_id, kind="pet", equipped=True).first()
    return str(asset.asset_id) if asset is not None else None


def deployed_pet_id(db: Session, student_id: int, today: str | None = None) -> str | None:
    today = today or beijing_date()
    asset = db.query(GameAsset).filter_by(student_id=student_id, kind="pet", equipped=True).first()
    if asset is None or _pet_hunger(asset, today) <= 0:
        return None
    return str(asset.asset_id)


def record_pet_run_progress(db: Session, student_id: int, pet_id: str | None, run_id: str) -> bool:
    """Credit one successful, frozen pet participation once per run."""
    pet_id = str(pet_id or "")
    run_id = str(run_id or "")
    if pet_id != BAJIE_ASSET_ID or not run_id:
        return False
    key = f"pet-run-progress:{student_id}:{run_id}"
    if db.query(GameCoinTransaction).filter_by(idempotency_key=key).first():
        return False
    asset = db.query(GameAsset).filter_by(student_id=student_id, asset_id=pet_id, kind="pet").first()
    if asset is None or int(asset.level or 1) >= BAJIE_MAX_LEVEL:
        return False
    account = ensure_account(db, student_id)
    pet_state = ensure_pet_state(db, student_id)
    asset.upgrade_progress = max(0, int(asset.upgrade_progress or 0)) + 1
    asset.revision = max(0, int(asset.revision or 0)) + 1
    pet_state.revision = max(0, int(pet_state.revision or 0)) + 1
    account.revision = max(0, int(account.revision or 0)) + 1
    tx = GameCoinTransaction(
        student_id=student_id,
        amount=0,
        currency="coins",
        reason="pet_run_progress",
        reference_id=run_id,
        idempotency_key=key,
        details_json=json.dumps({"petId": pet_id, "runId": run_id,
                                 "upgradeProgress": asset.upgrade_progress,
                                 "upgradeRequirement": PET_UPGRADE_RUNS_REQUIRED}, ensure_ascii=False),
    )
    db.add(tx)
    _mark_student_snapshot_pending(db, student_id)
    db.flush()
    return True


def _asset_public(asset: GameAsset, today: str, *, db: Session | None = None) -> dict:
    hunger = _pet_hunger(asset, today) if asset.kind == "pet" else None
    bonus = _asset_power(asset, today, db=db)
    base_power = _pet_base_power(asset, db=db) if asset.kind == "pet" else bonus
    armor_meta = _catalog_asset_meta(db, asset.asset_id) if asset.kind == "armor" else {}
    armor_rarity = str(armor_meta.get("rarity") or "ordinary")
    armor_advanced = armor_rarity == "advanced"
    armor_is_legacy = asset.asset_id in {entry["itemId"] for entry in GACHA_ARMOR_POOL} or any(
        asset.asset_id == f"armor-{slot_id}-advanced" for slot_id in ARMOR_SLOT_IDS.values()
    )
    pet_profile = _pet_profile_for_asset(asset.asset_id, db=db) if asset.kind == "pet" else None
    weapon_id, weapon_definition = _weapon_definition(asset.asset_id)
    blueprint_definition = WEAPON_BY_BLUEPRINT_ID.get(asset.asset_id)
    blueprint_weapon_id = blueprint_definition[0] if blueprint_definition else None
    weapon_profile = (_weapon_profile(weapon_id or blueprint_weapon_id, int(asset.level or 0), db=db)
                      if weapon_id or blueprint_weapon_id else None)
    snapshot = {
        "assetId": asset.asset_id,
        "name": (str(armor_meta.get("name") or asset.name) if asset.kind == "armor"
                 else canonical_game_asset_name(asset.asset_id, asset.name)),
        "kind": asset.kind,
        "slot": asset.slot,
        "powerBonus": bonus,
        "armorHpBonus": armor_meta.get("armorHpBonus") if asset.kind == "armor" else None,
        "armorEffects": armor_meta.get("armorEffects") if asset.kind == "armor" else None,
        "effectivePower": bonus,
        "damageType": weapon_definition["damageType"] if weapon_definition else (
            blueprint_definition[1]["damageType"] if blueprint_definition else None
        ),
        "level": max(1, int(asset.level or 1)) if asset.kind == "pet" else int(asset.level or 0),
        "maxLevel": int(pet_profile["maxLevel"]) if pet_profile else 0,
        "basePower": base_power,
        "hunger": hunger,
        "maxHunger": int(pet_profile["maxHunger"]) if pet_profile else None,
        "hungerGain": int(pet_profile["hungerGain"]) if pet_profile else None,
        "hungerDecayPerDay": int(pet_profile["hungerDecayPerDay"]) if pet_profile else None,
        "hungerLossOnDungeonClear": int(pet_profile.get("hungerLossOnDungeonClear", 0)) if pet_profile else None,
        "hungerDate": asset.hunger_date if asset.kind == "pet" else None,
        "activeSkill": pet_profile["activeSkill"] if pet_profile else None,
        "passiveSkill": pet_profile["passiveSkill"] if pet_profile else None,
        "foodItemId": pet_profile["foodItemId"] if pet_profile else None,
        "foodItemName": pet_profile["foodItemName"] if pet_profile else None,
        "race": pet_profile.get("race") if pet_profile else None,
        "skillId": pet_profile.get("skillId") if pet_profile else None,
        "skillState": dict(pet_profile.get("skillState") or {}) if pet_profile else {},
        "upgradeable": bool(pet_profile["upgradeable"]) if pet_profile else False,
        "upgradeProgress": max(0, int(asset.upgrade_progress or 0)) if asset.kind == "pet" else 0,
        "upgradeRequirement": PET_UPGRADE_RUNS_REQUIRED if pet_profile and pet_profile["upgradeable"] else 0,
        "upgradeRunsRemaining": max(0, PET_UPGRADE_RUNS_REQUIRED - int(asset.upgrade_progress or 0)) if pet_profile and pet_profile["upgradeable"] and int(asset.level or 1) < int(pet_profile["maxLevel"]) else 0,
        "upgradeReady": bool(pet_profile and pet_profile["upgradeable"]
                              and int(asset.level or 1) < int(pet_profile["maxLevel"])
                              and int(asset.upgrade_progress or 0) >= PET_UPGRADE_RUNS_REQUIRED),
        "whiteHearts": ((0.5 if armor_advanced else 1 / 3) if armor_is_legacy else 0) if asset.kind == "armor" else 0,
        "whiteHeartsDisplay": ("1/2" if armor_advanced else "1/3" if armor_is_legacy else "0") if asset.kind == "armor" else "0",
        "rarity": str(pet_profile["rarity"]) if pet_profile else armor_rarity,
        "equipped": bool(asset.equipped),
    }
    if weapon_profile:
        snapshot.update({
            "powerBonus": weapon_profile["power"] if asset.kind == "blueprint" else bonus,
            "effectivePower": weapon_profile["power"] if asset.kind == "blueprint" else bonus,
            "basePower": weapon_profile["basePower"],
            "maxLevel": weapon_profile["maxLevel"],
            "rarity": weapon_profile["rarity"],
            "passiveSkill": weapon_profile["skill"],
            "upgradeable": weapon_profile["maxLevel"] > 0,
            "upgradeProgress": max(0, int(asset.upgrade_progress or 0)) if asset.kind == "blueprint" else 0,
            "upgradeRequirement": WEAPON_UPGRADE_RUNS_REQUIRED if weapon_profile["maxLevel"] > 0 else 0,
            "upgradeRunsRemaining": max(0, WEAPON_UPGRADE_RUNS_REQUIRED - int(asset.upgrade_progress or 0))
            if asset.kind == "blueprint" and int(asset.level or 0) < weapon_profile["maxLevel"] else 0,
            "upgradeReady": bool(asset.kind == "blueprint" and weapon_profile["maxLevel"] > 0
                                  and int(asset.level or 0) < weapon_profile["maxLevel"]
                                  and int(asset.upgrade_progress or 0) >= WEAPON_UPGRADE_RUNS_REQUIRED),
        })
    if _is_crafted_weapon_asset(asset.asset_id):
        weapon_id, _ = _weapon_definition(asset.asset_id)
        weapon_profile = _weapon_profile(weapon_id, int(asset.level or 0), db=db)
        snapshot.update({
            "powerBonus": bonus,
            "level": max(0, int(asset.level or 0)),
            "maxLevel": weapon_profile["maxLevel"],
            "basePower": weapon_profile["basePower"],
            "rarity": weapon_profile["rarity"],
            "passiveSkill": weapon_profile["skill"],
            "durability": max(0, int(getattr(asset, "durability", 0) or 0)),
            "durabilityRemaining": max(0, int(getattr(asset, "durability", 0) or 0)),
            "maxDurability": SWORD_DURABILITY,
            "upgradeProgress": 0,
            "upgradeRequirement": WEAPON_UPGRADE_RUNS_REQUIRED if weapon_profile["maxLevel"] > 0 else 0,
            "upgradeRunsRemaining": 0,
            "upgradeable": weapon_profile["maxLevel"] > 0,
            "upgradeReady": bool(weapon_profile["maxLevel"] > int(asset.level or 0)),
        })
    return snapshot


def _gacha_reward_public(reward: dict) -> dict:
    raw_fragment_amount = reward.get("fragmentAmount")
    try:
        fragment_amount = int(raw_fragment_amount) if raw_fragment_amount is not None else None
    except (TypeError, ValueError, OverflowError):
        fragment_amount = None
    return {
        "drawIndex": int(reward.get("drawIndex") or 0),
        "rewardKind": str(reward.get("rewardKind") or "asset"),
        "itemId": str(reward.get("itemId") or ""),
        "name": str(reward.get("name") or ""),
        "assetKind": str(reward.get("assetKind") or reward.get("kind") or ""),
        "slot": str(reward.get("slot") or ""),
        "powerBonus": float(reward.get("powerBonus") or 0),
        "armorHpBonus": reward.get("armorHpBonus"),
        "armorEffects": reward.get("armorEffects") if reward.get("category") == "armor" else None,
        "duplicate": bool(reward.get("duplicate")),
        "fragmentType": reward.get("fragmentType"),
        "fragmentSlot": reward.get("fragmentSlot"),
        "fragmentAmount": fragment_amount,
        "fragmentRarity": reward.get("fragmentRarity"),
        "category": str(reward.get("category") or ""),
        "effect": str(reward.get("effect") or ""),
        "rarity": str(reward.get("rarity") or "ordinary"),
        "lightColor": str(reward.get("lightColor") or "white"),
    }


def _gacha_public(db: Session, student_id: int) -> dict:
    state = ensure_gacha_state(db, student_id)
    rules = game_runtime_config(db)
    pity_interval = int(rules["gacha"]["rarePityInterval"])
    remaining_rare = max(0, pity_interval - int(state.draws_since_rare or 0))
    catalog = _active_gacha_catalog(db)
    item_probabilities = {str(item.get("itemId")): float(item.get("probability") or 0)
                          for item in catalog}
    display_pool = [dict(item, probability=item_probabilities[str(item["itemId"])]) for item in catalog]
    rarity_weights = {rarity: 0.0 for rarity in RARITY_ORDER}
    for item in display_pool:
        if item.get("rarity") in rarity_weights:
            rarity_weights[item["rarity"]] += float(item.get("probability") or 0)
    latest = db.query(GameGachaDraw).filter_by(student_id=student_id).order_by(GameGachaDraw.id.desc()).limit(10).all()
    published_version = max(0, int(rules.get("_gachaVersion") or 0)) if catalog else 0
    history = []
    for row in latest:
        results = [_gacha_reward_public(item) for item in _json_list(row.results_json)]
        history.append({
            "drawId": str(row.id),
            "bannerId": row.banner_id,
            "contractVersion": int(getattr(row, "contract_version", 2) or 2),
            "configVersion": int(row.config_version),
            "quantity": int(row.quantity),
            "cost": int(row.cost),
            "drawCountBefore": int(row.draw_count_before),
            "drawCountAfter": int(row.draw_count_after),
            "results": results,
            "createdAt": row.created_at.isoformat() + "Z" if row.created_at else None,
        })
    return {
        "contractVersion": 5,
        "bannerId": GACHA_BANNER_ID,
        "bannerName": "守路人补给卡池",
        "configVersion": published_version,
        "publishedGachaVersion": published_version,
        "drawCost": int(rules["resources"]["drawCost"]),
        "tenDrawCost": int(rules["resources"]["tenDrawCost"]),
        "drawCount": int(state.draw_count),
        "drawsSinceRare": int(state.draws_since_rare or 0),
        "rarePityInterval": pity_interval,
        "rarePityRemaining": remaining_rare,
        "rarityWeights": rarity_weights,
        "nextPityAt": int(state.draw_count) + remaining_rare if remaining_rare else 0,
        "nextPityReward": {"rarity": "rare"} if remaining_rare else None,
        "normalPool": display_pool,
        "armorPool": [item for item in display_pool if item.get("category") == "armor" or item.get("kind") == "armor"],
        "weaponPool": [item for item in display_pool if item.get("category") == "weapon"],
        "blueprintPool": [item for item in display_pool if item.get("kind") == "blueprint"],
        "petPool": [item for item in display_pool if item.get("kind") == "pet"],
        "cardPool": [item for item in display_pool if item.get("kind") == "card"],
        "fragments": {
            "armor": sum(get_resource_amount(db, student_id, f"armor_fragments:{rarity}") for rarity in RARITY_ORDER),
            "armorBySlot": {slot: get_resource_amount(db, student_id, f"armor_fragment:{slot}")
                            for slot in ARMOR_SLOT_IDS},
            "armorByRarity": {rarity: get_resource_amount(db, student_id, f"armor_fragments:{rarity}")
                              for rarity in RARITY_ORDER},
            "weapon": get_resource_amount(db, student_id, "weapon_fragments"),
            "rareEquipment": get_resource_amount(db, student_id, "rare_equipment_fragments"),
            "rarePet": get_resource_amount(db, student_id, "rare_pet_fragments"),
            "petByRarity": _pet_fragment_balances(db, student_id),
        },
        "history": history,
    }


RARITY_ORDER = ("ordinary", "advanced", "rare", "legendary")

# Each source fragment converts to this many weapon fragments.
FRAGMENT_EXCHANGE_RATES = {"ordinary": 1, "advanced": 2, "rare": 4, "legendary": 8}
FRAGMENT_EXCHANGE_SOURCES = ("armor", "pet")
FRAGMENT_EXCHANGE_MAX_PER_REQUEST = 500


def fragment_exchange_catalog() -> dict:
    """Public catalog for armor/pet fragment to weapon-fragment conversion."""
    return {
        "maxPerRequest": FRAGMENT_EXCHANGE_MAX_PER_REQUEST,
        "rates": {source: dict(FRAGMENT_EXCHANGE_RATES) for source in FRAGMENT_EXCHANGE_SOURCES},
    }


def _fragment_source_resource_key(source: str, rarity: str) -> str:
    if source == "armor":
        return f"armor_fragments:{rarity}"
    return _pet_fragment_resource_key(rarity)


def exchange_fragments_for_weapon(db: Session, student: Student, *, source: str, rarity: str,
                                  amount: int, request_id: str, expected_revision: int | None,
                                  today: str | None = None) -> dict:
    """Convert armor or pet fragments into weapon fragments in one transaction."""
    today = today or beijing_date()
    source = str(source or "").strip()
    rarity = str(rarity or "").strip()
    request_id = str(request_id or "").strip()
    if (source not in FRAGMENT_EXCHANGE_SOURCES or rarity not in FRAGMENT_EXCHANGE_RATES
            or not request_id or len(request_id) > 160):
        raise PortalError("VALIDATION_ERROR", "碎片来源、品质或请求编号无效", 400)
    try:
        amount = int(amount)
    except (TypeError, ValueError, OverflowError) as exc:
        raise PortalError("VALIDATION_ERROR", "兑换数量无效", 400) from exc
    if amount < 1 or amount > FRAGMENT_EXCHANGE_MAX_PER_REQUEST:
        raise PortalError("VALIDATION_ERROR",
                          f"单次兑换数量必须在 1 到 {FRAGMENT_EXCHANGE_MAX_PER_REQUEST} 之间", 400)
    rate = int(FRAGMENT_EXCHANGE_RATES[rarity])
    gained = amount * rate
    source_key = _fragment_source_resource_key(source, rarity)
    key = f"fragment-exchange:{student.id}:{request_id}"
    replay = db.query(GameCoinTransaction).filter_by(idempotency_key=key).first()
    if replay is not None:
        details = _json_object(replay.details_json)
        if (details.get("source") != source or details.get("rarity") != rarity
                or _integer(details.get("amountSpent")) != amount):
            raise PortalError("IDEMPOTENCY_CONFLICT", "相同请求编号已用于其他碎片兑换", 409)
        return {
            "contractVersion": 2,
            "transactionId": str(replay.id),
            "idempotent": True,
            "source": source,
            "rarity": rarity,
            "amountSpent": amount,
            "weaponFragmentsGained": _integer(details.get("weaponFragmentsGained"), gained),
            "exchangeRate": _integer(details.get("exchangeRate"), rate),
            "sourceResourceKey": source_key,
            "targetResourceKey": "weapon_fragments",
            "balance": {
                "sourceRemaining": get_resource_amount(db, student.id, source_key),
                "weaponFragments": get_resource_amount(db, student.id, "weapon_fragments"),
            },
            "snapshot": account_snapshot(db, student, today=today),
        }

    _ensure_write_allowed(db, student.id)
    account = ensure_account(db, student.id, today)
    if expected_revision is not None and int(expected_revision) != int(account.revision):
        raise PortalError("STALE_REVISION", "资源已在其他设备更新，请刷新后重试", 409)
    current = get_resource_amount(db, student.id, source_key)
    if current < amount:
        raise PortalError("INSUFFICIENT_FUNDS", f"碎片不足 {amount} 个", 409)

    adjust_resource_amount(db, student.id, source_key, -amount)
    adjust_resource_amount(db, student.id, "weapon_fragments", gained)
    account.revision += 1
    transaction = _write_transaction(
        db, student, amount=-amount, currency=source_key, reason="fragment_exchanged",
        reference_id=source_key, idempotency_key=key,
        details={"source": source, "rarity": rarity, "amountSpent": amount,
                 "exchangeRate": rate, "weaponFragmentsGained": gained,
                 "sourceResourceKey": source_key, "targetResourceKey": "weapon_fragments"},
    )
    db.commit()
    return {
        "contractVersion": 2,
        "transactionId": str(transaction.id),
        "idempotent": False,
        "source": source,
        "rarity": rarity,
        "amountSpent": amount,
        "weaponFragmentsGained": gained,
        "exchangeRate": rate,
        "sourceResourceKey": source_key,
        "targetResourceKey": "weapon_fragments",
        "balance": {
            "sourceRemaining": get_resource_amount(db, student.id, source_key),
            "weaponFragments": get_resource_amount(db, student.id, "weapon_fragments"),
        },
        "snapshot": account_snapshot(db, student, today=today),
    }


def _active_gacha_catalog(db: Session) -> list[dict]:
    rules = game_runtime_config(db)
    gacha = rules.get("gacha")
    from mathbank.game_resources_admin import is_valid_published_gacha
    if (not is_valid_published_gacha(gacha)
            or max(0, int(rules.get("_gachaVersion") or 0)) <= 0):
        return []
    configured = gacha.get("itemProbabilities", [])
    active = []
    for raw in configured:
        if not isinstance(raw, dict) or raw.get("probability") is None:
            continue
        item = dict(raw)
        active.append(item)
    return active


def _pet_fragment_resource_key(rarity: str) -> str:
    return "rare_pet_fragments" if rarity == "rare" else f"pet_fragments:{rarity}"


def _pet_fragment_balances(db: Session, student_id: int) -> dict[str, int]:
    return {rarity: get_resource_amount(db, student_id, _pet_fragment_resource_key(rarity))
            for rarity in RARITY_ORDER}


def _pet_exchange_catalog(db: Session) -> list[dict]:
    items = []
    for item in _managed_catalog_items(db):
        if item.get("kind") != "pet":
            continue
        try:
            cost = int(item.get("petFragmentExchangeCost"))
        except (TypeError, ValueError, OverflowError):
            continue
        if cost <= 0 or item.get("petFragmentExchangeCost") != cost:
            continue
        rarity = str(item.get("rarity") or "")
        if rarity not in RARITY_ORDER:
            continue
        items.append({"itemId": str(item.get("itemId") or ""), "name": str(item.get("name") or ""),
                      "rarity": rarity, "fragmentCost": cost})
    return items


def _catalog_asset_meta(db: Session | None, item_id: str) -> dict:
    if db is not None:
        for item in _managed_catalog_items(db):
            if str(item.get("itemId")) == str(item_id):
                return item
    for item in GACHA_ARMOR_POOL:
        if str(item.get("itemId")) == str(item_id):
            from mathbank.game_resources_admin import _armor_effect_defaults
            return {**item, "category": "armor", "rarity": "ordinary", "armorHpBonus": 33,
                    "armorEffects": _armor_effect_defaults("ordinary", str(item["slot"]))}
    rarity_prefixes = ARMOR_RARITY_PREFIXES
    for rarity, prefix in rarity_prefixes.items():
        for slot, slot_id in ARMOR_SLOT_IDS.items():
            if str(item_id) == f"armor-{slot_id}-{rarity}":
                from mathbank.game_resources_admin import _armor_effect_defaults
                return {"itemId": item_id, "name": f"{prefix}{ARMOR_NAMES[slot]}",
                        "category": "armor", "rarity": rarity, "armorHpBonus": 0,
                        "slot": slot, "armorEffects": _armor_effect_defaults(rarity, slot)}
    return {}


def _managed_catalog_items(db: Session) -> list[dict]:
    catalog = game_runtime_config(db).get("catalog", {}).get("items", [])
    return [dict(item) for item in catalog if isinstance(item, dict)]


def _shop_catalog(db: Session) -> list[dict]:
    catalog = [dict(item) for item in SHOP_ITEMS]
    for item in _managed_catalog_items(db):
        if not item.get("listedInShop"):
            continue
        catalog.append({
            "itemId": item["itemId"], "name": item["name"], "kind": item["kind"],
            "slot": item["slot"], "price": int(item.get("shopPrice") or 0),
            "priceCurrency": "coins", "priceAmount": int(item.get("shopPrice") or 0),
            "powerBonus": float(item.get("powerBonus") or 0),
            "purchaseLimit": int(item.get("purchaseLimit", 1)),
            "description": str(item.get("description") or item.get("effect") or ""),
            "category": item.get("category"), "rarity": item.get("rarity"),
            "effect": item.get("effect"),
            "armorHpBonus": item.get("armorHpBonus"),
            "armorEffects": item.get("armorEffects") if item.get("category") == "armor" else None,
        })
    return catalog


def _pet_profile_for_asset(asset_id: str, *, db: Session | None = None) -> dict | None:
    legacy = dict(PET_MODEL_DEFAULTS.get(str(asset_id)) or {})
    meta = _catalog_asset_meta(db, str(asset_id)) if db is not None else {}
    v7 = v7_pet_profile(asset_id, rarity=meta.get("rarity") or legacy.get("rarity"))
    race = str(v7.get("race") or legacy.get("race") or "")
    food_key = legacy.get("foodItemId") or PET_RACE_FOOD.get(race)
    if not food_key:
        return legacy or None
    return {
        "rarity": str(v7.get("rarity") or legacy.get("rarity") or "ordinary"),
        "race": race,
        "basePower": (6.0 if str(v7.get("rarity") or legacy.get("rarity") or meta.get("rarity")) == "legendary"
                      else float(legacy.get("basePower", meta.get("powerBonus", 0)) or 0)),
        "maxLevel": int(legacy.get("maxLevel", 1)),
        "maxHunger": 100,
        "hungerDecayPerDay": 0,
        "hungerLossOnDungeonClear": 20,
        "hungerGain": int(legacy.get("hungerGain", 40)),
        "foodItemId": food_key,
        "foodItemName": PET_FOOD_NAMES[food_key],
        "skillId": str(v7.get("skillId") or ""),
        "skillState": dict(v7.get("skillState") or {}),
        "activeSkill": str(legacy.get("activeSkill") or ""),
        "passiveSkill": str(meta.get("effect") or legacy.get("passiveSkill") or ""),
        "upgradeable": bool(legacy.get("upgradeable", False)),
    }


def _canonical_pet_food_key(value: object) -> str:
    raw = str(value or "").strip()
    if raw in PET_FOOD_ITEM_IDS:
        return PET_FOOD_ITEM_IDS[raw]
    key = raw.replace("-", "_")
    return LEGACY_PET_FOOD_KEYS.get(key, key)


def _armor_exchange_catalog(db: Session) -> list[dict]:
    from mathbank.game_resources_admin import _armor_effect_defaults

    catalog = [dict(item, rarity="ordinary", category="armor", powerBonus=33, armorHpBonus=33,
                    armorEffects=_armor_effect_defaults("ordinary", str(item["slot"])))
               for item in GACHA_ARMOR_POOL]
    rarity_prefixes = ARMOR_RARITY_PREFIXES
    for rarity, prefix in rarity_prefixes.items():
        for slot, slot_id in ARMOR_SLOT_IDS.items():
            catalog.append({"itemId": f"armor-{slot_id}-{rarity}",
                            "name": f"{prefix}{ARMOR_NAMES[slot]}",
                            "kind": "armor", "category": "armor", "rarity": rarity,
                            "slot": slot, "powerBonus": 0, "armorHpBonus": 0,
                            "armorEffects": _armor_effect_defaults(rarity, slot)})
    for item in _managed_catalog_items(db):
        if item.get("category") != "armor":
            continue
        catalog.append({**item, "kind": "armor"})
    unique_by_id: dict[str, dict] = {}
    for item in catalog:
        item_id = str(item["itemId"])
        if item_id in unique_by_id:
            unique_by_id[item_id].update(item)
        else:
            unique_by_id[item_id] = item
    return list(unique_by_id.values())


def _run_power(assets: list[GameAsset], today: str | None = None, *, db: Session | None = None) -> float:
    base_power = float(game_runtime_config(db)["combat"]["basePower"]) if db is not None else BASE_POWER
    return base_power + sum(
        _asset_power(item, today or beijing_date(), db=db)
        for item in assets if item.equipped and item.kind != "armor"
    )


def _armor_white_hearts(assets: list[GameAsset]) -> Fraction:
    total = Fraction(0, 1)
    for item in assets:
        if item.kind != "armor" or not item.equipped:
            continue
        if item.asset_id in {entry["itemId"] for entry in GACHA_ARMOR_POOL}:
            total += Fraction(1, 3)
        elif any(item.asset_id == f"armor-{slot_id}-advanced" for slot_id in ARMOR_SLOT_IDS.values()):
            total += Fraction(1, 2)
    return total


def _armor_hp_bonus_total(assets: list[GameAsset], db: Session | None = None) -> int:
    total = 0
    for asset in assets:
        if asset.kind != "armor" or not asset.equipped:
            continue
        meta = _catalog_asset_meta(db, asset.asset_id)
        explicit = meta.get("armorHpBonus")
        if explicit is not None:
            total += max(0, int(round(float(explicit))))
    return total


def _armor_v5_effects(assets: list[GameAsset], db: Session | None = None) -> dict[str, float | int]:
    """Resolve only the effect assigned to each equipped armor slot."""
    from mathbank.game_resources_admin import ARMOR_EFFECT_KEYS

    effects: dict[str, float | int] = {key: 0 for key in ARMOR_EFFECT_KEYS}
    effects["healEveryCorrectCount"] = 5
    slot_effects = {
        "head": ("damageReductionRate",),
        "chest": ("maxHpBonusRate",),
        "leftHand": ("shieldOnRunStart",),
        "rightHand": ("counterChance", "counterDamage"),
        "leftLeg": ("dodgeChance",),
        "rightLeg": ("healEveryCorrectCount", "healMaxHpRate"),
    }
    for asset in assets:
        if asset.kind != "armor" or not asset.equipped:
            continue
        keys = slot_effects.get(str(asset.slot), ())
        configured = _catalog_asset_meta(db, asset.asset_id).get("armorEffects")
        if not isinstance(configured, dict):
            continue
        for key in keys:
            value = configured.get(key)
            if value is None:
                continue
            if key == "healEveryCorrectCount":
                effects[key] = max(1, int(value))
            else:
                effects[key] = round(float(effects[key]) + float(value), 2)
    effects["damageReductionRate"] = min(0.75, float(effects["damageReductionRate"]))
    effects["counterChance"] = min(1.0, float(effects["counterChance"]))
    effects["dodgeChance"] = min(1.0, float(effects["dodgeChance"]))
    effects["healMaxHpRate"] = min(1.0, float(effects["healMaxHpRate"]))
    return effects


def _armor_v5_max_hp(assets: list[GameAsset], db: Session | None = None) -> tuple[float, float]:
    effects = _armor_v5_effects(assets, db=db)
    rate = float(effects["maxHpBonusRate"])
    return round(100.0 * (1.0 + rate), 2), rate


def current_armor_combat_snapshot(db: Session, student: Student) -> dict[str, float | int]:
    assets = _assets(db, student.id)
    rules = game_runtime_config(db)
    effects = _armor_v5_effects(assets, db=db)
    max_hp, max_hp_rate = _armor_v5_max_hp(assets, db=db)
    return {
        "maxHp": max_hp, "maxHpBonusRate": max_hp_rate,
        "shieldOnRunStart": float(effects["shieldOnRunStart"]),
        "damageReductionRate": float(effects["damageReductionRate"]),
        "dodgeChance": float(effects["dodgeChance"]),
        "counterChance": float(effects["counterChance"]),
        "counterDamage": float(effects["counterDamage"]),
        "healEveryCorrectCount": int(effects["healEveryCorrectCount"]),
        "healMaxHpRate": float(effects["healMaxHpRate"]),
        "assetConfigRevision": max(0, int(rules.get("_revision", 0))),
    }


def resolve_v5_player_hit_values(current_hp: float, max_hp: float, shield_remaining: float,
                                 effects: dict[str, float | int],
                                 base_damage: float = 20.0) -> dict:
    base_damage = max(0.0, float(base_damage))
    dodge_triggered = random.random() < float(effects.get("dodgeChance", 0))
    shield_damage = reduction_amount = health_damage = 0.0
    reduction_rate = min(0.75, max(0.0, float(effects.get("damageReductionRate", 0))))
    if not dodge_triggered:
        shield_damage = min(max(0.0, shield_remaining), base_damage)
        shield_remaining = round(max(0.0, shield_remaining - shield_damage), 2)
        after_shield = max(0.0, base_damage - shield_damage)
        reduction_amount = round(after_shield * reduction_rate, 2)
        health_damage = min(max(0.0, current_hp), round(after_shield - reduction_amount, 2))
        current_hp = round(max(0.0, current_hp - health_damage), 2)
    return {
        "baseDamage": base_damage, "dodgeTriggered": dodge_triggered,
        "shieldDamage": round(shield_damage, 2), "shieldRemaining": round(shield_remaining, 2),
        "damageReductionRate": reduction_rate, "damageReductionAmount": round(reduction_amount, 2),
        "healthDamage": round(health_damage, 2), "currentHp": round(current_hp, 2),
        "maxHp": round(max_hp, 2),
    }


def _apply_v5_player_hit(run: FixedDungeonRun, effects: dict[str, float | int]) -> dict:
    hit = resolve_v5_player_hit_values(float(run.current_hp or 0), float(run.max_hp or 0),
                                       float(run.shield_remaining or 0), effects)
    run.current_hp = float(hit["currentHp"])
    run.shield_remaining = float(hit["shieldRemaining"])
    return hit


def _achievement_snapshot(db: Session, student_id: int) -> dict:
    state = ensure_achievement_state(db, student_id)
    records = db.query(GameAchievement).filter_by(student_id=student_id).order_by(GameAchievement.id.asc()).all()
    diamond_reward_ids = {
        str(_json_object(transaction.details_json).get("achievementId") or "")
        for transaction in db.query(GameCoinTransaction).filter_by(
            student_id=student_id, currency="diamonds", reason="achievement_reward"
        ).all()
    }
    claimable = [row for row in records if row.status == "claimable"]
    unlocked = [row for row in records if row.status == "claimed"]
    return {
        "unlockedIds": [row.achievement_id for row in unlocked],
        "claimableIds": [row.achievement_id for row in claimable],
        "revision": int(state.revision),
        "items": [{"achievementId": row.achievement_id, "dungeonId": row.dungeon_id,
                   "difficulty": row.difficulty, "kind": row.kind, "status": row.status,
                   "rewardCoins": int(row.reward_coins),
                   "rewardDiamonds": 10 if row.status == "claimable" or row.achievement_id in diamond_reward_ids else 0,
                   "sourceRunId": row.source_run_id,
                   "bonusUnlocks": ([{"kind": "shop_purchase_access",
                                       "itemId": NO_INJURY_BLADE_BLUEPRINT_ID,
                                       "name": "无伤之刃1蓝图"}]
                                     if row.achievement_id == NO_INJURY_ACHIEVEMENT_ID else []),
                   "createdAt": row.created_at.isoformat() + "+08:00" if row.created_at else None}
                  for row in records],
    }


def _chest_public(row: GameChest) -> dict:
    lock_id = f"lock:{row.chest_id}"
    puzzle = _json_object(row.puzzle_json)
    v3 = int(getattr(row, "contract_version", 2) or 2) >= 3
    lock = (None if v3 else {
        "lockId": lock_id, "chestId": row.chest_id, "status": row.status,
        "attemptCount": int(row.attempt_count), "question": puzzle,
    })
    result = {
        "contractVersion": int(getattr(row, "contract_version", 2) or 2),
        "chestId": row.chest_id,
        "sourceRunId": row.source_run_id,
        "dungeonId": row.dungeon_id,
        "difficulty": row.difficulty,
        "status": row.status,
        "lock": lock,
        "deferredReward": {"coins": int(row.coin_reward), "diamonds": int(row.diamond_reward)},
        "settlement": (({"currency": "diamonds", "amount": int(row.diamond_reward),
                         "diamondAmount": int(row.diamond_reward), "credited": True,
                         "transactionId": f"chest-reward:{row.chest_id}:diamonds",
                         "diamondTransactionId": f"chest-reward:{row.chest_id}:diamonds"}
                        if v3 else
                        {"currency": "coins", "amount": int(row.coin_reward),
                         "diamondAmount": int(row.diamond_reward), "credited": True,
                         "transactionId": f"chest-reward:{row.chest_id}:coins",
                         "diamondTransactionId": f"chest-reward:{row.chest_id}:diamonds"})
                       if row.status == "opened" else None),
        "revision": int(row.revision),
    }
    if v3:
        result.update({"tier": row.tier, "energyThreshold": int(row.energy_threshold),
                       "diamondReward": int(row.diamond_reward)})
    return result


def _chest_snapshot(db: Session, student_id: int) -> dict:
    rows = db.query(GameChest).filter_by(student_id=student_id).order_by(GameChest.id.asc()).all()
    claimable_statuses = {"locked", "warning", "claimable"}
    return {"ownedChestIds": [row.chest_id for row in rows if row.status in claimable_statuses],
            "activeLockId": next((f"lock:{row.chest_id}" for row in reversed(rows)
                                  if row.status in {"locked", "warning"}), None),
            "revision": max((int(row.revision) for row in rows), default=0),
            "chests": [_chest_public(row) for row in rows]}


def _active_run(db: Session, student_id: int) -> FixedDungeonRun | None:
    latest = db.query(FixedDungeonRun).filter_by(student_id=student_id).order_by(
        FixedDungeonRun.id.desc()
    ).first()
    if latest is None or latest.status == "completed":
        return None
    return latest


def account_snapshot(db: Session, student: Student, *, today: str | None = None, commit: bool = True) -> dict:
    today = today or beijing_date()
    account = ensure_account(db, student.id, today)
    _migrate_legacy_swords(db, student.id)
    db.flush()
    assets = _assets(db, student.id)
    pet_state = ensure_pet_state(db, student.id)
    for asset in assets:
        if asset.kind == "pet":
            _pet_hunger(asset, today)
    owned = {item.asset_id for item in assets}
    rational_blueprint_unlocked = (NO_INJURY_BLADE_BLUEPRINT_ID in owned or
        db.query(GameAchievement).filter_by(student_id=student.id,
            achievement_id=NO_INJURY_ACHIEVEMENT_ID, status="claimed").first() is not None)
    rules = game_runtime_config(db)
    shop_items = []
    for item in _shop_catalog(db):
        food_key = str(item.get("foodItemId") or PET_FOOD_ITEM_IDS.get(item["itemId"]) or "")
        is_food = food_key in PET_FOOD_KEYS
        price = 30 if is_food else int(rules["resources"]["shopPrices"].get(item["itemId"], item["priceAmount"]))
        unlocked = rational_blueprint_unlocked if item["itemId"] == NO_INJURY_BLADE_BLUEPRINT_ID else True
        shop_items.append({
            **item, "price": price, "priceAmount": price,
            "unlocked": unlocked, "owned": item["itemId"] in owned,
            "available": ((item["itemId"] not in owned if item["purchaseLimit"] else True) and unlocked),
            "hungerBonus": 40 if is_food else item.get("hungerBonus"),
            "foodItemId": food_key if is_food else item.get("foodItemId"),
            "quantity": get_resource_amount(db, student.id, food_key) if is_food else None,
        })
    active = _active_run(db, student.id)
    gacha_state = ensure_gacha_state(db, student.id)
    db.flush()
    white_hearts = _armor_white_hearts(assets)
    armor_hp_bonus = _armor_hp_bonus_total(assets, db=db)
    db.flush()
    active_pet = next((item for item in assets if item.kind == "pet" and item.equipped), None)
    active_pet_profile = _pet_profile_for_asset(active_pet.asset_id, db=db) if active_pet else None
    pet_items = [_asset_public(item, today, db=db) for item in assets if item.kind == "pet"]
    pet_asset_revision = max((int(item.revision or 0) for item in assets if item.kind == "pet"), default=0)
    equipment_items = [_asset_public(item, today, db=db) for item in assets if item.kind in {"equipment", "blueprint"}]
    armor_items = [_asset_public(item, today, db=db) for item in assets if item.kind == "armor"]
    blueprint_progress = {
        item.asset_id: _weapon_progress_snapshot(db, student.id, item.asset_id)
        for item in assets
        if item.asset_id in WEAPON_BY_BLUEPRINT_ID
        and _weapon_profile(WEAPON_BY_BLUEPRINT_ID[item.asset_id][0], db=db)["maxLevel"] > 0
    }
    achievement_state = _achievement_snapshot(db, student.id)
    chest_state = _chest_snapshot(db, student.id)
    public_resource_balances = resource_balances_snapshot(db, student, today=today)
    for food_key in PET_FOOD_KEYS:
        public_resource_balances.pop(food_key, None)
    snapshot = {
        "contractVersion": 2,
        "student": {"studentUuid": student.student_uuid or "", "studentName": student.name},
        "resources": {
            "diamonds": _wallet_diamonds(db, student.id),
            "coins": get_resource_amount(db, student.id, "coins"),
            "staminaRemaining": get_resource_amount(db, student.id, "stamina"),
            "staminaDate": account.stamina_date,
            "revision": int(account.revision),
            "balances": public_resource_balances,
        },
        "character": {"basePower": float(rules["combat"]["basePower"]),
                       "effectivePower": _run_power(assets, today, db=db)},
            "equipment": {
            "ownedItems": equipment_items,
            "ownedArmor": armor_items,
            "ownedCards": [_asset_public(item, today, db=db) for item in assets if item.kind == "card"],
            "equippedWeaponId": next((item.asset_id for item in assets if item.kind == "equipment" and item.slot == "weapon" and item.equipped), None),
            "secondaryWeaponIds": [
                next((item.asset_id for item in assets if item.kind == "equipment"
                      and item.slot == f"secondaryWeapon{index}" and item.equipped), None)
                for index in range(2)
            ],
            "equippedArmorIds": [item.asset_id for item in assets if item.kind == "armor" and item.equipped],
            "armorFragments": get_resource_amount(db, student.id, "armor_fragments"),
            "armorFragmentsByRarity": {rarity: get_resource_amount(db, student.id, f"armor_fragments:{rarity}")
                                        for rarity in RARITY_ORDER},
            "armorExchangeCatalog": [{key: item.get(key) for key in
                                      ("itemId", "name", "rarity", "category", "slot", "armorHpBonus", "armorEffects")}
                                     for item in _armor_exchange_catalog(db)],
            "assetConfigRevision": int(rules.get("_revision", 0)),
            "fragmentsBySlot": {slot: get_resource_amount(db, student.id, f"armor_fragment:{slot}")
                                for slot in ARMOR_SLOT_IDS},
            "weaponFragments": get_resource_amount(db, student.id, "weapon_fragments"),
            "noInjuryCertificates": get_resource_amount(db, student.id, "no_injury_certificates"),
            "completionCertificates": get_resource_amount(db, student.id, "completion_certificates"),
            "noInjuryBladeBlueprintUnlocked": rational_blueprint_unlocked,
            "noInjuryBladeProgress": _weapon_progress_snapshot(db, student.id),
            "blueprintProgressById": blueprint_progress,
            "ownedBlueprintIds": [item.asset_id for item in assets if item.asset_id in WEAPON_BY_BLUEPRINT_ID],
            "bestSwordBlueprintUnlocked": SWORD_BLUEPRINT_ID in owned,
            "whiteHeartUnits": float(white_hearts),
            "whiteHeartsDisplay": str(white_hearts.numerator) if white_hearts.denominator == 1 else f"{white_hearts.numerator}/{white_hearts.denominator}",
            "extraLives": white_hearts.numerator // white_hearts.denominator,
            "maxHpBonus": armor_hp_bonus,
            "revision": _equipment_revision(assets),
        },
        "pets": {
            "ownedPets": pet_items,
            "activePetId": next((item.asset_id for item in assets if item.kind == "pet" and item.equipped), None),
            "catFoodCount": get_resource_amount(db, student.id, "cat_food"),
            "foodBalances": {key: get_resource_amount(db, student.id, key) for key in PET_FOOD_KEYS},
            "hunger": _pet_hunger(active_pet, today) if active_pet else None,
            "lowHunger": bool(active_pet and _pet_hunger(active_pet, today) < 50),
            "race": active_pet_profile.get("race") if active_pet_profile else None,
            "skillId": active_pet_profile.get("skillId") if active_pet_profile else None,
            "skillState": dict(active_pet_profile.get("skillState") or {}) if active_pet_profile else {},
            "petFragmentsByRarity": _pet_fragment_balances(db, student.id),
            "petExchangeCatalog": _pet_exchange_catalog(db),
            "revision": pet_asset_revision + int(pet_state.revision or 0),
        },
        "shop": {"items": shop_items, "gacha": _gacha_public(db, student.id),
                 "fragmentExchangeCatalog": fragment_exchange_catalog()},
        "achievements": achievement_state,
        "chests": chest_state,
        "battle": {"activeRun": fixed_run_snapshot(active, db=db) if active else None},
    }
    if commit:
        db.commit()
    return snapshot


def _manual_resource_items(db: Session, student: Student, *, today: str) -> tuple[GameCoinAccount, GameGachaState, GamePetState, list[dict]]:
    account = ensure_account(db, student.id, today)
    gacha_state = ensure_gacha_state(db, student.id)
    pet_state = ensure_pet_state(db, student.id)
    items = resource_catalog(db, student, today=today)
    return account, gacha_state, pet_state, items


def _editable_asset_snapshot(db: Session, student_id: int, *, today: str) -> dict:
    equipment, pets, inventory = [], [], []
    for asset in _assets(db, student_id):
        public_asset = _asset_public(asset, today, db=db)
        if asset.kind == "pet":
            pets.append(public_asset)
        elif asset.kind in {"equipment", "weapon", "armor", "card"}:
            equipment.append(public_asset)
        else:
            inventory.append(public_asset)

    chests = db.query(GameChest).filter(
        GameChest.student_id == student_id,
        GameChest.status.in_(("locked", "warning", "claimable")),
    ).order_by(GameChest.id.asc()).all()
    return {
        "equipment": equipment,
        "pets": pets,
        "items": inventory,
        "chests": [{
            "chestId": row.chest_id,
            "name": {
                "basic": "初阶宝箱",
                "medium": "中阶宝箱",
                "advanced": "高阶宝箱",
            }.get(row.difficulty, "宝箱"),
            "dungeonId": row.dungeon_id,
            "dungeonName": str(stage_config(row.dungeon_id, row.difficulty).get("title") or row.dungeon_id),
            "difficulty": row.difficulty,
            "status": row.status,
        } for row in chests],
    }


def editable_resource_snapshot(db: Session, student: Student, *, today: str | None = None,
                               commit: bool = True) -> dict:
    today = today or beijing_date()
    account, _, _, items = _manual_resource_items(db, student, today=today)
    catalog = resource_catalog(db, student, today=today)
    snapshot = {
        "contractVersion": 1,
        "student": {"studentUuid": student.student_uuid or "", "studentName": student.name},
        "staminaDate": account.stamina_date,
        "revision": int(account.revision),
        "items": catalog,
        "editableItems": items,
        "catalog": catalog,
        "balances": resource_balances_snapshot(db, student, today=today),
        "assets": _editable_asset_snapshot(db, student.id, today=today),
    }
    if commit:
        db.commit()
    else:
        db.flush()
    return snapshot


def push_manual_resource_correction(db: Session, student: Student, *, target: str,
                                    operation: str, value: int, reason: str,
                                    expected_revision: int, request_id: str,
                                    today: str | None = None) -> dict:
    today = today or beijing_date()
    target = str(target or "").strip()[:100]
    operation = str(operation or "").strip()
    reason = str(reason or "").strip()[:500]
    request_id = str(request_id or "").strip()[:160]
    try:
        requested_value = int(value)
        expected_revision = int(expected_revision)
    except (TypeError, ValueError, OverflowError) as exc:
        raise PortalError("VALIDATION_ERROR", "资源变动值或版本号无效", 400) from exc
    if (not target or operation not in {"delta", "set"}
            or (operation == "delta" and requested_value == 0)
            or requested_value < (0 if operation == "set" else -1_000_000)
            or requested_value > 1_000_000
            or not reason or not request_id or expected_revision < 1):
        raise PortalError("VALIDATION_ERROR", "资源调整参数无效", 400)

    fingerprint_payload = {
        "studentUuid": student.student_uuid or "",
        "target": target,
        "operation": operation,
        "value": requested_value,
        "reason": reason,
        "expectedRevision": expected_revision,
    }
    fingerprint = hashlib.sha256(json.dumps(
        fingerprint_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")).hexdigest()
    key = f"teacher-correction:{student.student_uuid or student.id}:{request_id}"

    existing = db.query(GameCoinTransaction).filter_by(idempotency_key=key).first()
    if existing:
        details = _json_object(existing.details_json)
        if details.get("requestFingerprint") != fingerprint:
            raise PortalError("IDEMPOTENCY_CONFLICT", "相同请求编号已用于不同资源调整", 409)
        return {
            "contractVersion": 1,
            "idempotent": True,
            "transaction": {"transactionId": f"portal:{key}", "idempotencyKey": key,
                            "target": target, "currency": existing.currency,
                            "amount": int(existing.amount), "reason": "teacher_manual_correction",
                            "details": details},
            "snapshot": editable_resource_snapshot(db, student, today=today, commit=False),
        }

    account, _gacha_state, _pet_state, items = _manual_resource_items(db, student, today=today)
    item = next((entry for entry in items if entry["target"] == target), None)
    if item is None:
        raise PortalError("VALIDATION_ERROR", "该资源当前不可调整", 400)
    previous = int(item["value"])
    updated = requested_value if operation == "set" else previous + requested_value
    if updated < 0 or (item["maximum"] is not None and updated > int(item["maximum"])):
        raise PortalError("VALIDATION_ERROR", "调整后的资源数量超出允许范围", 400)
    if int(account.revision) != expected_revision:
        raise PortalError("STALE_REVISION", "资源已在其他操作中更新，请刷新后重试", 409)

    bumped = db.query(GameCoinAccount).filter_by(
        student_id=student.id, revision=expected_revision
    ).update({
        GameCoinAccount.revision: GameCoinAccount.revision + 1,
        GameCoinAccount.cloud_synced_at: None,
    }, synchronize_session=False)
    if bumped != 1:
        replay = db.query(GameCoinTransaction).filter_by(idempotency_key=key).first()
        if replay:
            details = _json_object(replay.details_json)
            if details.get("requestFingerprint") == fingerprint:
                return {
                    "contractVersion": 1,
                    "idempotent": True,
                    "transaction": {"transactionId": f"portal:{key}", "idempotencyKey": key,
                                    "target": target, "currency": replay.currency,
                                    "amount": int(replay.amount), "reason": "teacher_manual_correction",
                                    "details": details},
                    "snapshot": editable_resource_snapshot(db, student, today=today, commit=False),
                }
            raise PortalError("IDEMPOTENCY_CONFLICT", "相同请求编号已用于不同资源调整", 409)
        raise PortalError("STALE_REVISION", "资源已在其他操作中更新，请刷新后重试", 409)
    db.refresh(account)

    set_resource_amount(db, student.id, target, updated)
    currency = target[:20]

    details = {
        "operator": "teacher-console",
        "target": target,
        "operation": operation,
        "value": requested_value,
        "previousValue": previous,
        "newValue": updated,
        "reason": reason,
        "expectedRevision": expected_revision,
        "clientRequestId": request_id,
        "requestFingerprint": fingerprint,
    }
    transaction = GameCoinTransaction(
        student_id=student.id,
        amount=updated - previous,
        currency=currency,
        reason="teacher_manual_correction",
        reference_id=target,
        idempotency_key=key,
        details_json=json.dumps(details, ensure_ascii=False),
    )
    db.add(transaction)
    _mark_student_snapshot_pending(db, student.id)
    db.flush()
    result = {
        "contractVersion": 1,
        "idempotent": False,
        "transaction": {"transactionId": f"portal:{key}", "idempotencyKey": key,
                        "target": target, "currency": currency,
                        "amount": updated - previous, "reason": "teacher_manual_correction", "details": details},
        "snapshot": editable_resource_snapshot(db, student, today=today, commit=False),
    }
    db.commit()
    return result


def purchase_item(
    db: Session,
    student: Student,
    *,
    item_id: str,
    request_id: str,
    expected_revision: int | None,
    quantity: int = 1,
    today: str | None = None,
) -> dict:
    normalized_item_id = str(item_id or "")
    item = SHOP_BY_ID.get(normalized_item_id)
    if item is None:
        item = next((entry for entry in _shop_catalog(db)
                     if entry["itemId"] == normalized_item_id), None)
    request_id = str(request_id or "").strip()
    try:
        quantity = int(quantity)
    except (TypeError, ValueError, OverflowError) as exc:
        raise PortalError("VALIDATION_ERROR", "购买数量无效", 400) from exc
    if not item or not request_id or len(request_id) > 160 or quantity < 1 or quantity > 99:
        raise PortalError("VALIDATION_ERROR", "商品或请求编号无效", 400)
    item = dict(item)
    food_key = _canonical_pet_food_key(item.get("foodItemId"))
    is_food = food_key in PET_FOOD_KEYS
    configured_price = game_runtime_config(db)["resources"]["shopPrices"].get(item["itemId"])
    if is_food:
        item["priceAmount"] = 30
        item["price"] = 30
    elif configured_price is not None:
        item["priceAmount"] = int(configured_price)
        item["price"] = int(configured_price)
    today = today or beijing_date()
    idempotency_key = f"shop:{student.id}:{request_id}"
    existing_tx = db.query(GameCoinTransaction).filter_by(idempotency_key=idempotency_key).first()
    if existing_tx:
        details = _json_object(existing_tx.details_json)
        if details.get("itemId") != item["itemId"] or int(details.get("quantity", 1)) != quantity:
            raise PortalError("IDEMPOTENCY_CONFLICT", "相同请求编号已用于其他商品")
        account = ensure_account(db, student.id, today)
        db.commit()
        return {"transactionId": str(existing_tx.id), "itemId": item["itemId"], "idempotent": True,
                "snapshot": account_snapshot(db, student, today=today)}

    if item_id == NO_INJURY_BLADE_BLUEPRINT_ID:
        access = db.query(GameAchievement).filter_by(
            student_id=student.id, achievement_id=NO_INJURY_ACHIEVEMENT_ID, status="claimed"
        ).first()
        already_owned = db.query(GameAsset).filter_by(
            student_id=student.id, asset_id=NO_INJURY_BLADE_BLUEPRINT_ID, kind="blueprint"
        ).first()
        if access is None and already_owned is None:
            raise PortalError("FORBIDDEN", "请先领取有理数的加减无伤通关成就", 403)

    if item.get("purchaseLimit", 1) and db.query(GameAsset).filter_by(student_id=student.id, asset_id=item["itemId"]).first():
        raise PortalError("ALREADY_OWNED", "该商品每人只能购买一次")
    active_dungeon = _active_run(db, student.id)
    if active_dungeon is not None and active_dungeon.status == "in_progress":
        raise PortalError("INVALID_STATE", "A dungeon challenge is in progress")
    if _active_checkin_run(db, student.id):
        raise PortalError("INVALID_STATE", "A daily check-in is in progress")

    account = ensure_account(db, student.id, today)
    if expected_revision is not None and int(expected_revision) != int(account.revision):
        raise PortalError("STALE_REVISION", "资源已在其他设备更新，请刷新后重试")
    price_currency = str(item.get("priceCurrency") or "coins")
    price_amount = int(item.get("priceAmount") or item.get("price") or 0) * quantity
    if price_currency not in {"coins", "diamonds"}:
        raise PortalError("VALIDATION_ERROR", "商品资源类型无效", 400)
    if get_resource_amount(db, student.id, price_currency) < price_amount:
        raise PortalError("INSUFFICIENT_FUNDS", "金币不足" if price_currency == "coins" else "钻石不足")
    adjust_resource_amount(db, student.id, price_currency, -price_amount)
    account.revision += 1
    if is_food:
        pet_state = ensure_pet_state(db, student.id)
        adjust_resource_amount(db, student.id, food_key, quantity)
        pet_state.revision += 1
    else:
        asset_kind = "blueprint" if item["itemId"] in WEAPON_BY_BLUEPRINT_ID else item["kind"]
        asset = GameAsset(
            student_id=student.id,
            asset_id=item["itemId"],
            kind=asset_kind,
            name=item["name"],
            power_bonus=float(item.get("powerBonus") or 0),
            equipped=False,
            slot=item["slot"],
            level=1 if item["kind"] == "pet" else 0,
            hunger_value=(BAJIE_MAX_HUNGER if item["itemId"] == BAJIE_ASSET_ID else 100) if item["kind"] == "pet" else None,
            hunger_date=today if item["kind"] == "pet" else None,
            upgrade_progress=0,
            revision=account.revision,
        )
        db.add(asset)
    tx = GameCoinTransaction(
        student_id=student.id,
        amount=-price_amount,
        currency=price_currency,
        reason="shop_purchase",
        reference_id=item["itemId"],
        idempotency_key=idempotency_key,
        details_json=json.dumps({"itemId": item["itemId"], "name": item["name"], "quantity": quantity,
                                 "priceCurrency": price_currency, "priceAmount": price_amount}, ensure_ascii=False),
    )
    db.add(tx)
    _mark_student_snapshot_pending(db, student.id)
    db.flush()
    result = {"transactionId": str(tx.id), "itemId": item["itemId"], "idempotent": False}
    db.commit()
    result["snapshot"] = account_snapshot(db, student, today=today)
    return result


def _gacha_draw_public(row: GameGachaDraw) -> dict:
    return {
        "drawId": str(row.id),
        "bannerId": row.banner_id,
        "contractVersion": int(getattr(row, "contract_version", 2) or 2),
        "configVersion": int(row.config_version),
        "quantity": int(row.quantity),
        "cost": int(row.cost),
        "drawCountBefore": int(row.draw_count_before),
        "drawCountAfter": int(row.draw_count_after),
        "results": [_gacha_reward_public(item) for item in _json_list(row.results_json)],
        "createdAt": row.created_at.isoformat() + "Z" if row.created_at else None,
    }


def _weighted_gacha_choice(items: list[dict], weights: dict[str, Decimal], rng) -> dict:
    candidates = []
    for item in items:
        weight = Decimal(str(weights.get(str(item["itemId"]), 0)))
        units = weight * Decimal("1000000")
        if not units.is_finite() or units != units.to_integral_value() or units < 0:
            raise PortalError("INVALID_STATE", "已发布卡池概率精度无效")
        candidates.append((item, int(units)))
    total = sum(weight for _, weight in candidates)
    if total <= 0:
        raise PortalError("INVALID_STATE", "已发布卡池没有有效概率")
    roll = rng.randrange(total)
    for item, weight in candidates:
        if roll < weight:
            return dict(item)
        roll -= weight
    return dict(candidates[-1][0])


def draw_gacha(
    db: Session,
    student: Student,
    *,
    banner_id: str,
    quantity: int,
    request_id: str,
    expected_revision: int | None,
    today: str | None = None,
) -> dict:
    """Atomically spend diamonds and grant one or ten server-generated results."""
    today = today or beijing_date()
    banner_id = str(banner_id or "").strip()
    request_id = str(request_id or "").strip()
    try:
        quantity = int(quantity)
    except (TypeError, ValueError, OverflowError) as exc:
        raise PortalError("VALIDATION_ERROR", "抽卡数量无效", 400) from exc
    if banner_id != GACHA_BANNER_ID or quantity not in {1, 10} or not request_id or len(request_id) > 160:
        raise PortalError("VALIDATION_ERROR", "卡池或抽卡请求无效", 400)

    idempotency_key = f"gacha:{student.id}:{request_id}"
    existing = db.query(GameGachaDraw).filter_by(idempotency_key=idempotency_key).first()
    if existing:
        if existing.banner_id != banner_id or int(existing.quantity) != quantity:
            raise PortalError("IDEMPOTENCY_CONFLICT", "相同请求编号已用于其他抽卡操作")
        existing_public = _gacha_draw_public(existing)
        transaction = db.query(GameCoinTransaction).filter_by(idempotency_key=idempotency_key).first()
        existing_public["transactionId"] = str(transaction.id) if transaction else None
        return {
            "contractVersion": int(getattr(existing, "contract_version", 2) or 2),
            "idempotent": True,
            "draw": existing_public,
            "snapshot": account_snapshot(db, student, today=today),
        }

    account = ensure_account(db, student.id, today)
    if expected_revision is not None and int(expected_revision) != int(account.revision):
        raise PortalError("STALE_REVISION", "资源已在其他设备更新，请刷新后重试")
    rules = game_runtime_config(db)
    published_pool = _active_gacha_catalog(db)
    if not published_pool:
        raise PortalError("INVALID_STATE", "当前没有有效的已发布卡池")
    cost = int(rules["resources"]["drawCost"] if quantity == 1 else rules["resources"]["tenDrawCost"])
    if get_resource_amount(db, student.id, "diamonds") < cost:
        raise PortalError("INSUFFICIENT_FUNDS", "钻石不足")

    state = ensure_gacha_state(db, student.id)
    start_count = int(state.draw_count)
    indexes = list(range(start_count + 1, start_count + quantity + 1))
    assets = _assets(db, student.id)
    owned = {asset.asset_id: asset for asset in assets}
    results: list[dict] = []
    rng = random.SystemRandom()
    draws_since_rare = max(0, int(state.draws_since_rare or 0))
    pity_interval = int(rules["gacha"]["rarePityInterval"])
    item_weights = {
        str(item["itemId"]): Decimal(str(item["probability"]))
        for item in published_pool
    }
    for draw_index in indexes:
        eligible_by_rarity = {rarity: [] for rarity in RARITY_ORDER}
        for pool_item in published_pool:
            item_id = str(pool_item.get("itemId") or "")
            rarity = str(pool_item.get("rarity") or "ordinary")
            if rarity not in eligible_by_rarity:
                continue
            if float(item_weights.get(item_id, 0)) <= 0:
                continue
            eligible_by_rarity[rarity].append(dict(pool_item, rarity=rarity))
        rare_items = eligible_by_rarity.get("rare", [])
        available_items = [item for items in eligible_by_rarity.values() for item in items]
        if not available_items:
            raise PortalError("INVALID_STATE", "当前已发布卡池没有可抽取的资产")
        if draws_since_rare >= pity_interval - 1 and rare_items:
            item = _weighted_gacha_choice(rare_items, item_weights, rng)
        else:
            item = _weighted_gacha_choice(available_items, item_weights, rng)
        rarity = str(item["rarity"])
        item = dict(item)
        item_id = str(item["itemId"])
        category = str(item.get("category") or ("armor" if item.get("kind") == "armor" else
                        "pet" if item.get("kind") == "pet" else "tarot" if item.get("kind") == "card" else "weapon"))
        fragment_type = {"armor": "armor", "weapon": "weapon", "pet": "rarePet", "tarot": "rareEquipment"}.get(category, "rareEquipment")
        duplicate = item_id in owned
        if duplicate and category == "weapon" and item.get("kind") == "blueprint":
            fragment_amount = 2
        elif duplicate and category == "armor":
            fragment_amount = 1
        elif duplicate and category in {"pet", "tarot"}:
            fragment_amount = 1
        else:
            fragment_amount = None
        colors = {"ordinary": "white", "advanced": "blue", "rare": "purple", "legendary": "orange"}
        result = {
            "drawIndex": draw_index,
            "rewardKind": "fragment" if duplicate else "blueprint" if item["kind"] == "blueprint" else "asset",
            "itemId": item_id,
            "name": item["name"],
            "assetKind": item["kind"],
            "slot": item["slot"],
            "powerBonus": int(item.get("powerBonus") or 0),
            "armorHpBonus": item.get("armorHpBonus"),
            "armorEffects": item.get("armorEffects") if category == "armor" else None,
            "duplicate": duplicate,
            "fragmentType": fragment_type if duplicate else None,
            "fragmentSlot": None,
            "fragmentAmount": fragment_amount,
            "fragmentRarity": rarity if duplicate and fragment_type in {"armor", "rarePet"} else None,
            "category": category,
            "effect": str(item.get("effect") or ""),
            "rarity": rarity,
            "lightColor": colors[rarity],
        }
        if duplicate:
            if fragment_type == "armor" and fragment_amount:
                adjust_resource_amount(db, student.id, f"armor_fragments:{rarity}", fragment_amount)
            elif fragment_type == "weapon" and fragment_amount:
                adjust_resource_amount(db, student.id, "weapon_fragments", fragment_amount)
            elif fragment_type == "rarePet" and fragment_amount:
                adjust_resource_amount(db, student.id, _pet_fragment_resource_key(rarity), fragment_amount)
            elif fragment_type == "rareEquipment" and fragment_amount:
                adjust_resource_amount(db, student.id, "rare_equipment_fragments", fragment_amount)
        else:
            asset = GameAsset(
                student_id=student.id,
                asset_id=item_id,
                kind=item["kind"],
                name=item["name"],
                power_bonus=float(item.get("powerBonus") or 0),
                equipped=False,
                slot=item["slot"],
                hunger_value=(BAJIE_MAX_HUNGER if item_id == BAJIE_ASSET_ID else 100) if item["kind"] == "pet" else None,
                hunger_date=today if item["kind"] == "pet" else None,
                level=1 if item["kind"] == "pet" else 0,
                upgrade_progress=0,
                revision=int(account.revision) + 1,
            )
            db.add(asset)
            owned[item_id] = asset
        draws_since_rare = 0 if rarity == "rare" else draws_since_rare + 1
        results.append(result)

    adjust_resource_amount(db, student.id, "diamonds", -cost)
    account.revision += 1
    state.draw_count = start_count + quantity
    state.draws_since_rare = draws_since_rare
    state.revision += 1
    draw = GameGachaDraw(
        student_id=student.id,
        banner_id=banner_id,
        contract_version=5,
        config_version=int(rules.get("_gachaVersion") or 0),
        idempotency_key=idempotency_key,
        quantity=quantity,
        cost=cost,
        draw_count_before=start_count,
        draw_count_after=state.draw_count,
        results_json=json.dumps(results, ensure_ascii=False),
    )
    db.add(draw)
    db.flush()
    db.add(GameCoinTransaction(
        student_id=student.id,
        amount=-cost,
        currency="diamonds",
        reason="gacha_draw",
        reference_id=f"gacha-draw:{draw.id}",
        idempotency_key=idempotency_key,
        details_json=json.dumps({
            "drawId": str(draw.id),
            "bannerId": banner_id,
            "configVersion": int(draw.config_version),
            "quantity": quantity,
            "drawCountBefore": start_count,
            "drawCountAfter": state.draw_count,
            "results": results,
        }, ensure_ascii=False),
    ))
    _mark_student_snapshot_pending(db, student.id)
    db.commit()
    draw_public = _gacha_draw_public(draw)
    transaction = db.query(GameCoinTransaction).filter_by(idempotency_key=idempotency_key).first()
    draw_public["transactionId"] = str(transaction.id) if transaction else None
    return {
        "contractVersion": 5,
        "idempotent": False,
        "draw": draw_public,
        "snapshot": account_snapshot(db, student, today=today),
    }


def equip_asset(
    db: Session,
    student: Student,
    *,
    item_id: str | None,
    slot: str,
    request_id: str,
    expected_revision: int | None,
    today: str | None = None,
) -> dict:
    today = today or beijing_date()
    slot = str(slot or "")
    request_id = str(request_id or "").strip()
    secondary_slots = {"secondaryWeapon0", "secondaryWeapon1"}
    allowed_slots = {"weapon", "pet", "head", "chest", "leftHand", "rightHand", "leftLeg", "rightLeg", *secondary_slots}
    if slot not in allowed_slots or not request_id or len(request_id) > 160:
        raise PortalError("VALIDATION_ERROR", "装备栏或请求编号无效", 400)
    idempotency_key = f"equip:{student.id}:{request_id}"
    existing_tx = db.query(GameCoinTransaction).filter_by(idempotency_key=idempotency_key).first()
    if existing_tx:
        details = _json_object(existing_tx.details_json)
        if details.get("slot") != slot or details.get("itemId") != item_id:
            raise PortalError("IDEMPOTENCY_CONFLICT", "相同请求编号已用于其他装备操作")
        db.commit()
        return account_snapshot(db, student, today=today)
    active_dungeon = _active_run(db, student.id)
    if active_dungeon is not None and active_dungeon.status == "in_progress":
        raise PortalError("INVALID_STATE", "A dungeon challenge is in progress")
    if _active_checkin_run(db, student.id):
        raise PortalError("INVALID_STATE", "A daily check-in is in progress")
    account = ensure_account(db, student.id, today)
    if expected_revision is not None and int(expected_revision) != int(account.revision):
        raise PortalError("STALE_REVISION", "装备已在其他设备更新，请刷新后重试")
    kind = "pet" if slot == "pet" else ("armor" if slot in {"head", "chest", "leftHand", "rightHand", "leftLeg", "rightLeg"} else "equipment")
    _migrate_legacy_swords(db, student.id)
    assets = _assets(db, student.id)
    target = None
    if item_id:
        target = next((asset for asset in assets if asset.asset_id == item_id and asset.kind == kind), None)
        if not target:
            raise PortalError("NOT_FOUND", "没有持有这件资产", 404)
        if slot not in secondary_slots and target.slot != slot and not (
            slot == "weapon" and _is_crafted_weapon_asset(target.asset_id)
        ):
            raise PortalError("VALIDATION_ERROR", "资产不能装备到此栏位", 400)
        if slot in secondary_slots and not _is_crafted_weapon_asset(target.asset_id):
            raise PortalError("VALIDATION_ERROR", "副武器栏只能装备已制作的武器", 400)
        if _is_crafted_weapon_asset(target.asset_id) and int(getattr(target, "durability", 0) or 0) <= 0:
            raise PortalError("INVALID_STATE", "weapon durability is exhausted", 409)
        if target.kind == "pet" and _pet_hunger(target, today) <= 0:
            raise PortalError("INVALID_STATE", "宠物饱食度为 0，喂食后才能出战")
    account.revision += 1
    if slot in secondary_slots:
        for asset in assets:
            if asset.slot == slot:
                asset.equipped = False
                asset.slot = "weapon"
                asset.revision = account.revision
        if target is not None:
            target.slot = slot
            target.equipped = True
            target.revision = account.revision
    else:
        for asset in assets:
            if asset.kind == kind and asset.slot == slot:
                asset.equipped = asset is target
                asset.revision = account.revision
            elif slot == "weapon" and asset is target and asset.slot in secondary_slots:
                asset.slot = "weapon"
                asset.equipped = True
                asset.revision = account.revision
    db.add(GameCoinTransaction(
        student_id=student.id,
        amount=0,
        reason="asset_equipped" if item_id else "asset_unequipped",
        reference_id=str(item_id or slot),
        idempotency_key=idempotency_key,
        details_json=json.dumps({"itemId": item_id, "slot": slot}, ensure_ascii=False),
    ))
    _mark_student_snapshot_pending(db, student.id)
    db.flush()
    db.commit()
    return account_snapshot(db, student, today=today)


def _ensure_write_allowed(db: Session, student_id: int) -> None:
    active_dungeon = _active_run(db, student_id)
    if active_dungeon is not None and active_dungeon.status == "in_progress":
        raise PortalError("INVALID_STATE", "A dungeon challenge is in progress")
    if _active_checkin_run(db, student_id):
        raise PortalError("INVALID_STATE", "A daily check-in is in progress")


def _active_checkin_run(db: Session, student_id: int) -> GameRun | None:
    session = db.query(GameSession).filter_by(
        student_id=student_id, source="cloud"
    ).order_by(GameSession.id.desc()).first()
    if session is None:
        return None
    latest = db.query(GameRun).filter_by(session_id=session.id).order_by(
        GameRun.run_number.desc(), GameRun.id.desc()
    ).first()
    return latest if latest is not None and latest.status == "in_progress" else None


def _write_transaction(db: Session, student: Student, *, amount: int, reason: str, reference_id: str,
                       idempotency_key: str, details: dict, currency: str = "coins") -> GameCoinTransaction:
    transaction = GameCoinTransaction(student_id=student.id, amount=amount, currency=currency,
                                      reason=reason, reference_id=reference_id,
                                      idempotency_key=idempotency_key,
                                      details_json=json.dumps(details, ensure_ascii=False))
    db.add(transaction)
    _mark_student_snapshot_pending(db, student.id)
    db.flush()
    return transaction


def upgrade_asset(db: Session, student: Student, *, item_id: str, request_id: str,
                  expected_revision: int | None, today: str | None = None) -> dict:
    item_id, request_id = str(item_id or "").strip(), str(request_id or "").strip()
    requested_weapon_id = item_id if item_id in WEAPON_DEFINITIONS else _weapon_definition(item_id)[0]
    blueprint_weapon = WEAPON_BY_BLUEPRINT_ID.get(item_id)
    if requested_weapon_id is None and blueprint_weapon:
        requested_weapon_id = blueprint_weapon[0]
    if (item_id != BAJIE_ASSET_ID and requested_weapon_id is None) or not request_id or len(request_id) > 160:
        raise PortalError("VALIDATION_ERROR", "升级资产或请求编号无效", 400)
    today = today or beijing_date()
    key = f"upgrade:{student.id}:{request_id}"
    replay = db.query(GameCoinTransaction).filter_by(idempotency_key=key).first()
    if replay:
        replay_item = _json_object(replay.details_json).get("itemId")
        if replay_item not in {item_id, requested_weapon_id}:
            raise PortalError("IDEMPOTENCY_CONFLICT", "相同请求编号已用于其他升级")
        return {"idempotent": True, "snapshot": account_snapshot(db, student, today=today)}
    _ensure_write_allowed(db, student.id)
    account = ensure_account(db, student.id, today)
    if expected_revision is not None and int(expected_revision) != int(account.revision):
        raise PortalError("STALE_REVISION", "资源已在其他设备更新，请刷新后重试")
    if item_id == NO_INJURY_BLADE_ID:
        blueprint = db.query(GameAsset).filter_by(
            student_id=student.id, asset_id=NO_INJURY_BLADE_BLUEPRINT_ID, kind="blueprint"
        ).first()
        if blueprint is None:
            raise PortalError("INVALID_STATE", "请先购买无伤之刃1蓝图", 409)
        level = max(0, min(2, int(blueprint.level or 0)))
        if level >= 2:
            raise PortalError("INVALID_STATE", "无伤之刃1已达到最高等级", 409)
        if int(blueprint.upgrade_progress or 0) < WEAPON_UPGRADE_RUNS_REQUIRED:
            raise PortalError("INVALID_STATE", "携带无伤之刃1成功通关次数不足", 409)
        equipped_or_owned_blade = db.query(GameAsset).filter(
            GameAsset.student_id == student.id, GameAsset.kind == "equipment",
            GameAsset.durability > 0,
        ).all()
        if not any(_weapon_definition(blade.asset_id)[0] == NO_INJURY_BLADE_ID
                   for blade in equipped_or_owned_blade):
            raise PortalError("INVALID_STATE", "请先重新制作无伤之刃1", 409)
        certificate_cost = NO_INJURY_CERTIFICATE_COSTS[level]
        completion_cost = (2, 4)[level]
        coin_cost = NO_INJURY_COIN_COSTS[level]
        if get_resource_amount(db, student.id, "no_injury_certificates") < certificate_cost:
            raise PortalError("INSUFFICIENT_FUNDS", "无伤之证不足", 409)
        if get_resource_amount(db, student.id, "completion_certificates") < completion_cost:
            raise PortalError("INSUFFICIENT_FUNDS", "通关之证不足", 409)
        if get_resource_amount(db, student.id, "coins") < coin_cost:
            raise PortalError("INSUFFICIENT_FUNDS", "金币不足", 409)
        adjust_resource_amount(db, student.id, "no_injury_certificates", -certificate_cost)
        adjust_resource_amount(db, student.id, "completion_certificates", -completion_cost)
        adjust_resource_amount(db, student.id, "coins", -coin_cost)
        blueprint.level = level + 1
        blueprint.upgrade_progress = 0
        blueprint.revision = max(0, int(blueprint.revision or 0)) + 1
        account.revision += 1
        transaction = _write_transaction(
            db, student, amount=-coin_cost, reason="no_injury_blade_upgraded", reference_id=item_id,
            idempotency_key=key,
            details={"itemId": item_id, "level": level + 1,
                     "certificatesSpent": certificate_cost, "coinsSpent": coin_cost},
        )
        _write_transaction(
            db, student, amount=-certificate_cost, reason="no_injury_certificates_spent",
            reference_id=item_id, idempotency_key=f"{key}:certificates",
            details={"itemId": item_id, "level": level + 1, "amount": certificate_cost},
            currency="no_injury_certificates",
        )
        _write_transaction(
            db, student, amount=-completion_cost, reason="completion_certificates_spent",
            reference_id=item_id, idempotency_key=f"{key}:completion-certificates",
            details={"itemId": item_id, "level": level + 1, "amount": completion_cost},
            currency="completion_certificates",
        )
        db.commit()
        return {"transactionId": str(transaction.id), "idempotent": False,
                "snapshot": account_snapshot(db, student, today=today)}

    if requested_weapon_id:
        definition = WEAPON_DEFINITIONS[requested_weapon_id]
        blueprint_id = definition["blueprintId"]
        profile = _weapon_profile(requested_weapon_id, db=db)
        blueprint = db.query(GameAsset).filter_by(student_id=student.id, asset_id=blueprint_id).first()
        if blueprint is None:
            raise PortalError("INVALID_STATE", "尚未拥有这把武器的蓝图", 409)
        level = max(0, min(profile["maxLevel"], int(blueprint.level or 0)))
        if level >= profile["maxLevel"]:
            raise PortalError("INVALID_STATE", "武器已达到最高等级", 409)
        if int(blueprint.upgrade_progress or 0) < WEAPON_UPGRADE_RUNS_REQUIRED:
            raise PortalError("INVALID_STATE", "成功通关次数不足，暂不能升级", 409)
        copies = [asset for asset in db.query(GameAsset).filter(
            GameAsset.student_id == student.id, GameAsset.kind == "equipment",
            GameAsset.durability > 0,
        ).all() if _weapon_definition(asset.asset_id)[0] == requested_weapon_id]
        if not copies:
            raise PortalError("INVALID_STATE", "请先制作一把耐久未耗尽的该武器", 409)
        rarity = profile["rarity"]
        completion_cost = (2, 4)[level]
        certificate_cost = (1, 2)[level] if rarity in {"rare", "legendary"} else 0
        coin_cost = (500, 1000)[level] if rarity in {"rare", "legendary"} else 0
        if get_resource_amount(db, student.id, "completion_certificates") < completion_cost:
            raise PortalError("INSUFFICIENT_FUNDS", "通关之证不足", 409)
        if certificate_cost and get_resource_amount(db, student.id, "no_injury_certificates") < certificate_cost:
            raise PortalError("INSUFFICIENT_FUNDS", "无伤之证不足", 409)
        if coin_cost and get_resource_amount(db, student.id, "coins") < coin_cost:
            raise PortalError("INSUFFICIENT_FUNDS", "金币不足", 409)
        adjust_resource_amount(db, student.id, "completion_certificates", -completion_cost)
        if certificate_cost:
            adjust_resource_amount(db, student.id, "no_injury_certificates", -certificate_cost)
        if coin_cost:
            adjust_resource_amount(db, student.id, "coins", -coin_cost)
        blueprint.level = level + 1
        blueprint.upgrade_progress = 0
        blueprint.revision = max(0, int(blueprint.revision or 0)) + 1
        account.revision += 1
        canonical_item_id = requested_weapon_id
        transaction = _write_transaction(
            db, student, amount=-coin_cost, reason="weapon_upgraded", reference_id=canonical_item_id,
            idempotency_key=key,
            details={"itemId": canonical_item_id, "level": level + 1,
                     "coinsSpent": coin_cost, "completionCertificatesSpent": completion_cost,
                     "noInjuryCertificatesSpent": certificate_cost},
        )
        _write_transaction(
            db, student, amount=-completion_cost, reason="completion_certificates_spent",
            reference_id=canonical_item_id, idempotency_key=f"{key}:completion-certificates",
            details={"itemId": canonical_item_id, "level": level + 1, "amount": completion_cost},
            currency="completion_certificates",
        )
        if certificate_cost:
            _write_transaction(
                db, student, amount=-certificate_cost, reason="no_injury_certificates_spent",
                reference_id=canonical_item_id, idempotency_key=f"{key}:no-injury-certificates",
                details={"itemId": canonical_item_id, "level": level + 1, "amount": certificate_cost},
                currency="no_injury_certificates",
            )
        db.commit()
        return {"transactionId": str(transaction.id), "idempotent": False,
                "snapshot": account_snapshot(db, student, today=today)}

    asset = db.query(GameAsset).filter_by(student_id=student.id, asset_id=item_id, kind="pet").first()
    if asset is None:
        raise PortalError("NOT_FOUND", "尚未拥有八戒", 404)
    if int(asset.level or 1) >= BAJIE_MAX_LEVEL:
        raise PortalError("INVALID_STATE", "八戒已达到最高等级")
    if int(asset.upgrade_progress or 0) < PET_UPGRADE_RUNS_REQUIRED:
        raise PortalError("INVALID_STATE", "成功出战次数不足，暂不能升级")
    asset.upgrade_progress -= PET_UPGRADE_RUNS_REQUIRED
    asset.level = max(1, int(asset.level or 1)) + 1
    asset.power_bonus = _pet_base_power(asset)
    asset.revision = max(0, int(asset.revision or 0)) + 1
    account.revision += 1
    transaction = _write_transaction(
        db, student, amount=0, reason="pet_upgraded", reference_id=item_id,
        idempotency_key=key, details={"itemId": item_id, "level": int(asset.level),
                                      "upgradeProgress": int(asset.upgrade_progress)},
    )
    db.commit()
    return {"transactionId": str(transaction.id), "idempotent": False,
            "snapshot": account_snapshot(db, student, today=today)}


def forge_armor(db: Session, student: Student, *, item_id: str | None = None, rarity: str | None = None,
                slot: str | None = None, request_id: str,
                expected_revision: int | None, today: str | None = None) -> dict:
    today = today or beijing_date()
    request_id = str(request_id or "").strip()
    item_id = str(item_id or "").strip()
    rarity = str(rarity or "").strip()
    if not item_id and slot in ARMOR_SLOT_IDS:
        item_id, rarity = f"armor-{ARMOR_SLOT_IDS[slot]}-advanced", "advanced"
    if not item_id or rarity not in RARITY_ORDER or not request_id or len(request_id) > 160:
        raise PortalError("VALIDATION_ERROR", "防具目标或请求编号无效", 400)
    catalog_item = next((item for item in _armor_exchange_catalog(db) if str(item.get("itemId")) == item_id), None)
    if not catalog_item or str(catalog_item.get("rarity") or "") != rarity:
        raise PortalError("VALIDATION_ERROR", "目标防具不存在或品质不匹配", 400)
    key = f"forge:{student.id}:{request_id}"
    replay = db.query(GameCoinTransaction).filter_by(idempotency_key=key).first()
    if replay:
        replay_details = _json_object(replay.details_json)
        if replay_details.get("itemId") != item_id or replay_details.get("rarity") != rarity:
            raise PortalError("IDEMPOTENCY_CONFLICT", "相同请求编号已用于其他合成")
        return {"idempotent": True, "snapshot": account_snapshot(db, student, today=today)}
    _ensure_write_allowed(db, student.id)
    account = ensure_account(db, student.id, today)
    if expected_revision is not None and int(expected_revision) != int(account.revision):
        raise PortalError("STALE_REVISION", "资源已在其他设备更新，请刷新后重试")
    state = ensure_gacha_state(db, student.id)
    armor_cost = int(game_runtime_config(db)["resources"].get("armorFragmentExchangeCost", 3))
    fragment_key = f"armor_fragments:{rarity}"
    if get_resource_amount(db, student.id, fragment_key) < armor_cost:
        raise PortalError("INSUFFICIENT_FUNDS", f"{rarity} 防具碎片不足 {armor_cost} 个")
    if db.query(GameAsset).filter_by(student_id=student.id, asset_id=item_id).first():
        raise PortalError("INVALID_STATE", "该防具已经拥有")
    adjust_resource_amount(db, student.id, fragment_key, -armor_cost)
    state.revision += 1
    account.revision += 1
    target_slot = str(catalog_item.get("slot") or "")
    asset = GameAsset(student_id=student.id, asset_id=item_id, kind="armor",
                      name=str(catalog_item.get("name") or item_id), power_bonus=float(catalog_item.get("powerBonus") or 0), equipped=False,
                      slot=target_slot, level=0, revision=account.revision)
    db.add(asset)
    transaction = _write_transaction(db, student, amount=0, reason="armor_exchanged", reference_id=item_id,
                                     idempotency_key=key, details={"slot": target_slot, "itemId": item_id,
                                                                   "rarity": rarity, "fragmentsSpent": armor_cost})
    db.commit()
    return {"transactionId": str(transaction.id), "itemId": item_id, "idempotent": False,
            "snapshot": account_snapshot(db, student, today=today)}


def forge_pet(db: Session, student: Student, *, item_id: str, request_id: str,
              expected_revision: int | None, today: str | None = None) -> dict:
    today = today or beijing_date()
    item_id = str(item_id or "").strip()
    request_id = str(request_id or "").strip()
    if not item_id or not request_id or len(request_id) > 160:
        raise PortalError("VALIDATION_ERROR", "宠物目标或请求编号无效", 400)
    key = f"forge_pet:{student.id}:{request_id}"
    replay = db.query(GameCoinTransaction).filter_by(idempotency_key=key).first()
    if replay:
        details = _json_object(replay.details_json)
        if details.get("itemId") != item_id:
            raise PortalError("IDEMPOTENCY_CONFLICT", "相同请求编号已用于其他宠物兑换", 409)
        return {"transactionId": str(replay.id), "itemId": item_id, "idempotent": True,
                "snapshot": account_snapshot(db, student, today=today)}
    _ensure_write_allowed(db, student.id)
    account = ensure_account(db, student.id, today)
    if expected_revision is not None and int(expected_revision) != int(account.revision):
        raise PortalError("STALE_REVISION", "账户已在其他设备更新，请刷新后重试")
    target = next((item for item in _pet_exchange_catalog(db) if item["itemId"] == item_id), None)
    if target is None:
        raise PortalError("NOT_FOUND", "该宠物当前未开放碎片兑换", 404)
    if db.query(GameAsset).filter_by(student_id=student.id, asset_id=item_id).first():
        raise PortalError("INVALID_STATE", "该宠物已经拥有")
    rarity = target["rarity"]
    resource_key = _pet_fragment_resource_key(rarity)
    cost = target["fragmentCost"]
    if get_resource_amount(db, student.id, resource_key) < cost:
        raise PortalError("INSUFFICIENT_FUNDS", f"{rarity} 宠物碎片不足 {cost} 个")
    adjust_resource_amount(db, student.id, resource_key, -cost)
    account.revision += 1
    pet_profile = _pet_profile_for_asset(item_id, db=db) or {}
    asset = GameAsset(student_id=student.id, asset_id=item_id, kind="pet", name=target["name"],
                      power_bonus=float(pet_profile.get("basePower") or 0), equipped=False, slot="pet",
                      hunger_value=100, hunger_date=today, level=1, upgrade_progress=0,
                      revision=account.revision)
    db.add(asset)
    transaction = _write_transaction(db, student, amount=0, reason="pet_exchanged", reference_id=item_id,
                                     idempotency_key=key, details={"itemId": item_id, "rarity": rarity,
                                                                   "fragmentResourceKey": resource_key,
                                                                   "fragmentsSpent": cost})
    db.commit()
    return {"transactionId": str(transaction.id), "itemId": item_id, "idempotent": False,
            "snapshot": account_snapshot(db, student, today=today)}


def disassemble_asset(db: Session, student: Student, *, item_id: str, request_id: str,
                      expected_revision: int | None, today: str | None = None) -> dict:
    today = today or beijing_date()
    item_id = str(item_id or "").strip()
    request_id = str(request_id or "").strip()
    if not item_id or not request_id or len(request_id) > 160:
        raise PortalError("VALIDATION_ERROR", "资产或请求编号无效", 400)
    key = f"disassemble:{student.id}:{request_id}"
    existing = db.query(GameCoinTransaction).filter_by(idempotency_key=key).first()
    if existing:
        details = _json_object(existing.details_json)
        if details.get("itemId") != item_id:
            raise PortalError("IDEMPOTENCY_CONFLICT", "相同请求编号已用于其他分解操作", 409)
        return {"transactionId": str(existing.id), "idempotent": True,
                "snapshot": account_snapshot(db, student, today=today)}
    _ensure_write_allowed(db, student.id)
    account = ensure_account(db, student.id, today)
    if expected_revision is not None and int(expected_revision) != int(account.revision):
        raise PortalError("STALE_REVISION", "装备已在其他设备更新，请刷新后重试")
    asset = db.query(GameAsset).filter_by(student_id=student.id, asset_id=item_id).first()
    if asset is None or asset.kind not in {"equipment", "weapon", "armor"}:
        raise PortalError("NOT_FOUND", "没有持有可分解的武器或防具", 404)
    if asset.equipped:
        raise PortalError("INVALID_STATE", "请先卸下装备再分解")
    if asset.kind == "armor":
        rarity = str(_catalog_asset_meta(db, item_id).get("rarity") or "ordinary")
        resource_key = f"armor_fragments:{rarity}"
    else:
        weapon_id, _ = _weapon_definition(item_id)
        if weapon_id is None:
            raise PortalError("INVALID_STATE", "该武器定义无法分解")
        resource_key = "weapon_fragments"
        rarity = WEAPON_RARITY_BY_BLUEPRINT.get(
            WEAPON_DEFINITIONS[weapon_id]["blueprintId"], "ordinary"
        )
    adjust_resource_amount(db, student.id, resource_key, 1)
    db.delete(asset)
    account.revision += 1
    transaction = _write_transaction(
        db, student, amount=1, reason="asset_disassembled", reference_id=item_id,
        idempotency_key=key,
        details={"itemId": item_id, "kind": asset.kind, "rarity": rarity,
                 "resourceKey": resource_key, "amount": 1},
        currency=resource_key,
    )
    db.commit()
    return {"transactionId": str(transaction.id), "itemId": item_id, "resourceKey": resource_key,
            "amount": 1, "idempotent": False,
            "snapshot": account_snapshot(db, student, today=today)}


def forge_weapon(db: Session, student: Student, *, item_id: str, request_id: str,
                 expected_revision: int | None, today: str | None = None) -> dict:
    """Craft a permanently unlocked weapon blueprint using its rarity materials."""
    today = today or beijing_date()
    item_id, request_id = str(item_id or "").strip(), str(request_id or "").strip()
    definition = WEAPON_DEFINITIONS.get(item_id)
    if definition is None or not request_id or len(request_id) > 160:
        raise PortalError("VALIDATION_ERROR", "武器或请求编号无效", 400)
    key = f"forge-weapon:{student.id}:{request_id}"
    replay = db.query(GameCoinTransaction).filter_by(idempotency_key=key).first()
    if replay:
        details = _json_object(replay.details_json)
        if details.get("itemId") != item_id:
            raise PortalError("IDEMPOTENCY_CONFLICT", "相同请求编号已用于其他武器制作", 409)
        return {"transactionId": str(replay.id), "idempotent": True,
                "snapshot": account_snapshot(db, student, today=today)}

    _ensure_write_allowed(db, student.id)
    account = ensure_account(db, student.id, today)
    if expected_revision is not None and int(expected_revision) != int(account.revision):
        raise PortalError("STALE_REVISION", "资源已在其他设备更新，请刷新后重试", 409)
    assets = _assets(db, student.id)
    # Blueprint identity is the stable asset id. Older draws may have persisted
    # the same owned id with a legacy kind, so don't reject an existing recipe
    # solely because its presentation type predates the blueprint kind.
    blueprint = next((asset for asset in assets if asset.asset_id == definition["blueprintId"]), None)
    if blueprint is None:
        raise PortalError("INVALID_STATE", f"尚未获得{definition['name']}蓝图", 409)
    state = ensure_gacha_state(db, student.id)
    rarity = WEAPON_RARITY_BY_BLUEPRINT.get(definition["blueprintId"], "ordinary")
    material_cost = game_runtime_config(db)["resources"]["weaponCraftCosts"][rarity]
    fragment_cost = material_cost["weaponFragments"]
    completion_cost = material_cost["completionCertificates"]
    if get_resource_amount(db, student.id, "weapon_fragments") < fragment_cost:
        raise PortalError("INSUFFICIENT_FUNDS", f"武器碎片不足 {fragment_cost} 个", 409)
    if get_resource_amount(db, student.id, "completion_certificates") < completion_cost:
        raise PortalError("INSUFFICIENT_FUNDS", f"通关之证不足 {completion_cost} 个", 409)

    adjust_resource_amount(db, student.id, "weapon_fragments", -fragment_cost)
    if completion_cost:
        adjust_resource_amount(db, student.id, "completion_certificates", -completion_cost)
    state.revision += 1
    account.revision += 1
    # GameAsset has a per-student asset id constraint, so each crafted copy
    # receives a stable unique id while retaining its weapon identity.
    crafted_id = f"{item_id}-copy-{uuid.uuid4().hex[:12]}"
    level = max(0, int(blueprint.level or 0))
    weapon_profile = _weapon_profile(item_id, level, db=db)
    asset = GameAsset(
        student_id=student.id,
        asset_id=crafted_id,
        kind="equipment",
        name=definition["name"],
        power_bonus=int(weapon_profile["power"]),
        equipped=False,
        slot="weapon",
        durability=SWORD_DURABILITY,
        max_durability=SWORD_DURABILITY,
        level=level,
        upgrade_progress=0,
        revision=account.revision,
    )
    db.add(asset)
    transaction = _write_transaction(
        db,
        student,
        amount=0,
        reason="weapon_forged",
        reference_id=crafted_id,
        idempotency_key=key,
        details={"itemId": item_id, "assetId": crafted_id,
                 "rarity": rarity, "fragmentsSpent": fragment_cost,
                 "completionCertificatesSpent": completion_cost,
                 "durability": SWORD_DURABILITY, "powerBonus": int(weapon_profile["power"]),
                 "damageType": definition["damageType"]},
    )
    _write_transaction(
        db, student, amount=-fragment_cost, reason="weapon_fragments_spent",
        reference_id=crafted_id, idempotency_key=f"{key}:weapon-fragments",
        details={"itemId": item_id, "rarity": rarity, "amount": fragment_cost},
        currency="weapon_fragments",
    )
    if completion_cost:
        _write_transaction(
            db, student, amount=-completion_cost, reason="completion_certificates_spent",
            reference_id=crafted_id, idempotency_key=f"{key}:completion-certificates",
            details={"itemId": item_id, "rarity": rarity, "amount": completion_cost},
            currency="completion_certificates",
        )
    db.commit()
    return {"transactionId": str(transaction.id), "itemId": crafted_id,
            "idempotent": False, "snapshot": account_snapshot(db, student, today=today)}


def feed_pet(db: Session, student: Student, *, item_id: str = "abandoned-cat", food_item_id: str | None = None,
             request_id: str, expected_revision: int | None, today: str | None = None) -> dict:
    today = today or beijing_date()
    request_id = str(request_id or "").strip()
    if not item_id or not request_id or len(request_id) > 160:
        raise PortalError("VALIDATION_ERROR", "宠物或请求编号无效", 400)
    key = f"feed:{student.id}:{request_id}"
    asset = db.query(GameAsset).filter_by(student_id=student.id, asset_id=item_id, kind="pet").first()
    if asset is None:
        raise PortalError("NOT_FOUND", "尚未拥有这只宠物", 404)
    pet_profile = _pet_profile_for_asset(asset.asset_id, db=db)
    expected_food_key = str((pet_profile or {}).get("foodItemId") or "")
    if expected_food_key not in PET_FOOD_KEYS:
        raise PortalError("INVALID_STATE", "该宠物没有配置可食用的宠物食物")
    replay = db.query(GameCoinTransaction).filter_by(idempotency_key=key).first()
    if replay:
        replay_details = _json_object(replay.details_json)
        replay_food_id = _canonical_pet_food_key(replay_details.get("foodItemId") or expected_food_key)
        requested_food_id = _canonical_pet_food_key(food_item_id or expected_food_key)
        if replay_details.get("itemId") != item_id or replay_food_id != requested_food_id:
            raise PortalError("IDEMPOTENCY_CONFLICT", "相同请求编号已用于其他喂食")
        return {"idempotent": True, "snapshot": account_snapshot(db, student, today=today)}
    _ensure_write_allowed(db, student.id)
    account = ensure_account(db, student.id, today)
    if expected_revision is not None and int(expected_revision) != int(account.revision):
        raise PortalError("STALE_REVISION", "资源已在其他设备更新，请刷新后重试")
    pet_state = ensure_pet_state(db, student.id)
    selected_food_id = _canonical_pet_food_key(food_item_id or expected_food_key)
    if selected_food_id != expected_food_key:
        raise PortalError("VALIDATION_ERROR", "该宠物不能食用此商品", 400)
    resource_key = selected_food_id
    if get_resource_amount(db, student.id, resource_key) < 1:
        raise PortalError("INSUFFICIENT_FUNDS", f"没有{PET_FOOD_NAMES[selected_food_id]}，请先去商店购买")
    hunger_before = _pet_hunger(asset, today)
    max_hunger = 100
    hunger_gain = int((pet_profile or {}).get("hungerGain", 40))
    if hunger_before >= max_hunger:
        raise PortalError("INVALID_STATE", "饥饿值已满，不需要喂食")
    adjust_resource_amount(db, student.id, resource_key, -1)
    pet_state.revision += 1
    asset.hunger_value = min(max_hunger, hunger_before + hunger_gain)
    asset.hunger_date = today
    account.revision += 1
    transaction = _write_transaction(db, student, amount=0, reason="pet_fed", reference_id=item_id,
                                     idempotency_key=key, details={"itemId": item_id, "foodItemId": selected_food_id, "foodCount": 1,
                                                                    "hungerBefore": hunger_before,
                                                                    "hungerAfter": asset.hunger_value,
                                                                    "hungerRestored": asset.hunger_value - hunger_before})
    db.commit()
    return {"transactionId": str(transaction.id), "idempotent": False,
            "snapshot": account_snapshot(db, student, today=today)}


def claim_achievement(db: Session, student: Student, *, achievement_id: str, request_id: str,
                      expected_revision: int | None, today: str | None = None) -> dict:
    today = today or beijing_date()
    achievement_id, request_id = str(achievement_id or "").strip(), str(request_id or "").strip()
    if not achievement_id or not request_id or len(request_id) > 160:
        raise PortalError("VALIDATION_ERROR", "成就或请求编号无效", 400)
    key = f"achievement:{student.id}:{request_id}"
    replay = db.query(GameCoinTransaction).filter_by(idempotency_key=key).first()
    if replay:
        replay_details = _json_object(replay.details_json)
        if replay_details.get("achievementId") != achievement_id:
            raise PortalError("IDEMPOTENCY_CONFLICT", "相同请求编号已用于其他成就")
        diamond_replay = db.query(GameCoinTransaction).filter_by(idempotency_key=f"{key}:diamonds").first()
        return {"transactionId": str(replay.id),
                "diamondTransactionId": str(diamond_replay.id) if diamond_replay else None,
                "idempotent": True, "snapshot": account_snapshot(db, student, today=today)}
    account = ensure_account(db, student.id, today)
    state = ensure_achievement_state(db, student.id)
    if expected_revision is not None and int(expected_revision) != int(state.revision):
        raise PortalError("STALE_REVISION", "成就状态已在其他设备更新，请刷新后重试")
    row = db.query(GameAchievement).filter_by(student_id=student.id, achievement_id=achievement_id,
                                               status="claimable").first()
    if row is None:
        raise PortalError("NOT_FOUND", "该成就当前不可领取", 404)
    row.status = "claimed"
    row.claimed_at = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    state.revision += 1
    adjust_resource_amount(db, student.id, "coins", int(row.reward_coins))
    adjust_resource_amount(db, student.id, "diamonds", 10)
    account.revision += 1
    transaction = _write_transaction(db, student, amount=int(row.reward_coins), reason="achievement_reward",
                                     reference_id=achievement_id, idempotency_key=key,
                                     details={"achievementId": achievement_id, "sourceRunId": row.source_run_id})
    diamond_transaction = _write_transaction(
        db, student, amount=10, currency="diamonds", reason="achievement_reward",
        reference_id=achievement_id, idempotency_key=f"{key}:diamonds",
        details={"achievementId": achievement_id, "sourceRunId": row.source_run_id},
    )
    db.commit()
    return {"transactionId": str(transaction.id), "diamondTransactionId": str(diamond_transaction.id), "idempotent": False,
            "snapshot": account_snapshot(db, student, today=today)}


def create_energy_chest(db: Session, student: Student, *, run_id: str,
                        dungeon_id: str, energy: float,
                        reward_source: str = "overflow") -> GameChest | None:
    value = max(0.0, float(energy or 0))
    tier = "advanced" if value >= 60 else "medium" if value >= 40 else "basic" if value >= 20 else "none"
    if tier == "none":
        return None
    stable_chest_id = f"chest-{uuid.uuid5(uuid.NAMESPACE_URL, f'{run_id}:{reward_source}').hex}"
    if reward_source == "overflow":
        existing = db.query(GameChest).filter_by(
            student_id=student.id, source_run_id=run_id, contract_version=3
        ).filter(GameChest.chest_id != f"chest-{uuid.uuid5(uuid.NAMESPACE_URL, f'{run_id}:advanced-clear').hex}") \
            .order_by(GameChest.id.asc()).first()
    else:
        existing = db.query(GameChest).filter_by(
            student_id=student.id, chest_id=stable_chest_id
        ).first()
    if existing is not None:
        return existing
    puzzle, solution = {}, {}
    threshold = {"basic": 20, "medium": 40, "advanced": 60}[tier]
    diamond_reward = {"basic": 10, "medium": 15, "advanced": 20}[tier]
    chest = GameChest(
        chest_id=(stable_chest_id if reward_source != "overflow" else f"chest-{uuid.uuid4().hex}"), student_id=int(student.id),
        source_run_id=run_id, dungeon_id=dungeon_id, difficulty=tier,
        contract_version=3, tier=tier, energy_threshold=threshold,
        status="claimable",
        puzzle_json=json.dumps(puzzle, ensure_ascii=False),
        solution_json=json.dumps(solution, ensure_ascii=False),
        coin_reward=0, diamond_reward=diamond_reward, revision=1,
    )
    db.add(chest)
    db.flush()
    return chest


def _make_chest_puzzle() -> tuple[dict, dict]:
    x, y, z = (random.SystemRandom().randint(0, 9) for _ in range(3))
    matrix = ((1, 1, 1), (1, 2, 3), (2, 3, 1))
    equations = []
    for a, b, c in matrix:
        terms = [(a, "x"), (b, "y"), (c, "z")]
        lhs = " + ".join((f"{coefficient}{variable}" if coefficient != 1 else variable)
                         for coefficient, variable in terms)
        equations.append(f"{lhs} = {a*x + b*y + c*z}")
    return ({"equations": equations, "ranges": {"x": [0, 9], "y": [0, 9], "z": [0, 9]}},
            {"x": x, "y": y, "z": z})


def unlock_chest(db: Session, student: Student, *, chest_id: str, values: dict,
                 request_id: str) -> dict:
    chest_id, request_id = str(chest_id or "").strip(), str(request_id or "").strip()
    if not chest_id or not request_id or len(request_id) > 160:
        raise PortalError("VALIDATION_ERROR", "宝箱或请求编号无效", 400)
    chest = db.query(GameChest).filter_by(chest_id=chest_id, student_id=student.id).first()
    if chest is None:
        raise PortalError("NOT_FOUND", "宝箱不存在", 404)
    v3 = int(getattr(chest, "contract_version", 2) or 2) >= 3
    claim_mode = v3
    if claim_mode:
        if values not in (None, {}):
            raise PortalError("VALIDATION_ERROR", "该宝箱无需输入答案", 400)
        clean = {}
        fingerprint_payload = {"claim": True, "chestId": chest_id}
    else:
        if not isinstance(values, dict):
            raise PortalError("VALIDATION_ERROR", "宝箱答案无效", 400)
        clean = {}
        for key in ("x", "y", "z"):
            raw = values.get(key)
            if isinstance(raw, bool) or not re.fullmatch(r"[0-9]", str(raw or "")):
                raise PortalError("VALIDATION_ERROR", f"{key.upper()} 必须是 0 到 9 的整数", 400)
            clean[key] = int(raw)
        fingerprint_payload = clean
    fingerprint = hashlib.sha256(json.dumps(fingerprint_payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    previous = db.query(GameChestAttempt).filter_by(chest_id=chest_id, client_request_id=request_id).first()
    reused = (db.query(GameChestAttempt).join(GameChest, GameChest.chest_id == GameChestAttempt.chest_id)
              .filter(GameChest.student_id == student.id, GameChestAttempt.client_request_id == request_id)
              .first())
    if reused is not None and reused.chest_id != chest_id:
        raise PortalError("IDEMPOTENCY_CONFLICT", "相同请求编号已用于另一只宝箱")
    if previous:
        if previous.request_fingerprint != fingerprint:
            raise PortalError("IDEMPOTENCY_CONFLICT", "相同请求编号的开锁答案不一致")
        replay = _json_object(previous.response_json)
        replay["snapshot"] = account_snapshot(db, student)
        replay["idempotent"] = True
        return replay
    allowed_statuses = {"claimable"} if claim_mode else {"locked", "warning"}
    if chest.status not in allowed_statuses:
        raise PortalError("INVALID_STATE", "宝箱已开启或已损毁")
    _ensure_write_allowed(db, student.id)
    solution = _json_object(chest.solution_json)
    if not claim_mode:
        chest.attempt_count += 1
    chest.revision += 1
    correct = claim_mode or all(clean[key] == int(solution.get(key, -1)) for key in ("x", "y", "z"))
    transaction = None
    settlement = None
    if correct:
        chest.status = "opened"
        chest.opened_at = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
        account = ensure_account(db, student.id)
        if int(chest.coin_reward) > 0 or not v3:
            adjust_resource_amount(db, student.id, "coins", int(chest.coin_reward))
            account.revision += 1
            coin_key = f"chest-reward:{chest.chest_id}:coins"
            transaction = _write_transaction(db, student, amount=int(chest.coin_reward), reason="chest_reward",
                                             reference_id=chest.chest_id, idempotency_key=coin_key,
                                             details={"chestId": chest.chest_id, "sourceRunId": chest.source_run_id})
        adjust_resource_amount(db, student.id, "diamonds", int(chest.diamond_reward))
        diamond_tx = _write_transaction(db, student, amount=int(chest.diamond_reward), currency="diamonds",
                                        reason="chest_reward", reference_id=chest.chest_id,
                                        idempotency_key=f"chest-reward:{chest.chest_id}:diamonds",
                                        details={"chestId": chest.chest_id, "sourceRunId": chest.source_run_id})
        account.revision += 1
        settlement = ({"currency": "diamonds", "amount": int(chest.diamond_reward),
                       "diamondAmount": int(chest.diamond_reward), "credited": True,
                       "transactionId": str(diamond_tx.id), "diamondTransactionId": str(diamond_tx.id)}
                      if v3 else
                      {"currency": "coins", "amount": int(chest.coin_reward), "diamondAmount": int(chest.diamond_reward),
                       "credited": True, "transactionId": str(transaction.id), "diamondTransactionId": str(diamond_tx.id)})
    elif chest.attempt_count == 1:
        chest.status = "warning"
    else:
        chest.status = "destroyed"
    response = {"contractVersion": 3 if v3 else 1, "correct": correct, "status": chest.status,
                "attemptCount": int(chest.attempt_count), "chestId": chest.chest_id,
                "lockId": f"lock:{chest.chest_id}", "revision": int(chest.revision),
                "warning": "疑似自爆，请检查方程后再试一次。" if chest.status == "warning" else None,
                "settlement": settlement, "snapshot": account_snapshot(db, student, commit=False)}
    db.add(GameChestAttempt(chest_id=chest_id, client_request_id=request_id,
                            request_fingerprint=fingerprint,
                            response_json=json.dumps(response, ensure_ascii=False)))
    db.commit()
    return response


def get_resource_transactions(db: Session, student: Student, *, cursor: str | None = None, limit: int = 30) -> dict:
    try:
        limit = max(1, min(100, int(limit)))
    except (TypeError, ValueError, OverflowError) as exc:
        raise PortalError("VALIDATION_ERROR", "流水分页参数无效", 400) from exc
    boundary = None
    if cursor:
        try:
            padded = str(cursor) + "=" * (-len(str(cursor)) % 4)
            boundary_raw = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
            boundary = (dt.datetime.fromisoformat(boundary_raw[0]), int(boundary_raw[1]), int(boundary_raw[2]))
        except (ValueError, TypeError, IndexError, UnicodeError) as exc:
            raise PortalError("VALIDATION_ERROR", "流水游标无效", 400) from exc
    coin_rows = db.query(GameCoinTransaction).filter(
        GameCoinTransaction.student_id == student.id,
        GameCoinTransaction.reason != "test_resource_daily_reset",
    ).all()
    diamond_rows = db.query(GameDiamondTransaction).filter_by(student_id=student.id).all()
    rows = []
    for row in coin_rows:
        details = _json_object(row.details_json)
        created = row.created_at
        occurred = created.replace(tzinfo=ZoneInfo("Asia/Shanghai")).isoformat() if created and created.tzinfo is None else (created.isoformat() if created else None)
        rows.append((created or dt.datetime.min, 0, int(row.id), {
            "transactionId": f"portal:{row.idempotency_key}", "studentUuid": student.student_uuid or "",
            "currency": row.currency or "coins", "amount": int(row.amount),
            "reason": row.reason, "referenceId": row.reference_id or "",
            "occurredAt": occurred, "details": details,
        }))
    for row in diamond_rows:
        created = row.created_at
        occurred = created.replace(tzinfo=ZoneInfo("Asia/Shanghai")).isoformat() if created and created.tzinfo is None else (created.isoformat() if created else None)
        rows.append((created or dt.datetime.min, 1, int(row.id), {
            "transactionId": f"check-in:{row.idempotency_key}", "studentUuid": student.student_uuid or "",
            "currency": "diamonds", "amount": int(row.amount), "reason": row.reason,
            "referenceId": row.run_id or "", "occurredAt": occurred,
        }))
    rows.sort(key=lambda item: item[:3], reverse=True)
    if boundary is not None:
        rows = [row for row in rows if row[:3] < boundary]
    page = rows[:limit]
    next_cursor = None
    if len(rows) > limit and page:
        last = page[-1]
        cursor_data = json.dumps([last[0].isoformat(), last[1], last[2]], separators=(",", ":")).encode("utf-8")
        next_cursor = base64.urlsafe_b64encode(cursor_data).decode("ascii").rstrip("=")
    return {"contractVersion": 1, "items": [item[3] for item in page], "nextCursor": next_cursor}


def _question_map(fixture: dict) -> dict[str, dict]:
    return {
        str(item.get("id")): item
        for item in fixture.get("questions", [])
        if isinstance(item, dict) and item.get("id") is not None
    }


def _lookup_question(question_map: dict[str, dict], question_id: str) -> dict | None:
    item = question_map.get(question_id)
    if item:
        return item
    return next((candidate for candidate in question_map.values()
                 if _stable_question_id(candidate) == question_id), None)


def _stable_question_id(item: dict | None, fallback: object = "") -> str:
    if item:
        value = item.get("sourceQuestionId") or item.get("source_question_id") or item.get("id")
        return str(value)
    value = str(fallback or "")
    return value.removeprefix("question-") if value.startswith("question-") else value


def _public_question(item: dict | None, presentation: GameQuestionPresentation | None = None) -> dict | None:
    if not item:
        return None
    return {
        "questionId": str(item.get("id")),
        "sourceQuestionId": item.get("sourceQuestionId") or item.get("source_question_id"),
        "type": item.get("question_type") or "single_choice",
        "stem": item.get("content") or "",
        "latex": "",
        "options": display_presentation_options(
            item.get("options") if isinstance(item.get("options"), list) else [],
            presentation,
        ),
        "knowledgePointId": str(item.get("knowledge_point") or "无理数"),
        "difficulty": str(item.get("difficulty") or "basic"),
        "imagePaths": item.get("image_paths") if isinstance(item.get("image_paths"), list) else [],
        "imageAssets": item.get("imageAssets") if isinstance(item.get("imageAssets"), list) else [],
        **presentation_fields(presentation),
    }


def _run_question_ids(run: FixedDungeonRun, field: str) -> list[str]:
    return [str(value) for value in _json_list(getattr(run, field, "[]"))]


def _fixed_run_timer_data(run: FixedDungeonRun) -> dict:
    return _json_object(run.reward_json)


def _fixed_run_remaining_ms(run: FixedDungeonRun, *, now_ms: int | None = None) -> int | None:
    data = _fixed_run_timer_data(run)
    try:
        limit_ms = max(0, int(data.get("timer_limit_seconds") or 0)) * 1000
    except (TypeError, ValueError, OverflowError):
        limit_ms = 0
    if not limit_ms:
        return None
    try:
        remaining_ms = int(data.get("timer_remaining_ms", limit_ms))
    except (TypeError, ValueError, OverflowError):
        remaining_ms = limit_ms
    if run.status == "in_progress" or (
        run.status == "completed" and run.outcome in {"normal_clear", "perfect_clear"}
    ):
        try:
            deadline_ms = int(data.get("timer_deadline_ms"))
        except (TypeError, ValueError, OverflowError):
            deadline_ms = 0
        if deadline_ms:
            now_ms = now_ms or int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)
            remaining_ms = min(remaining_ms, max(0, deadline_ms - now_ms))
    return max(0, min(limit_ms, remaining_ms))


def _save_fixed_run_timer(run: FixedDungeonRun, remaining_ms: int, *, running: bool,
                          now_ms: int | None = None) -> None:
    data = _fixed_run_timer_data(run)
    limit_ms = max(0, _integer(data.get("timer_limit_seconds"), 0)) * 1000
    if not limit_ms:
        return
    remaining_ms = max(0, min(limit_ms, int(remaining_ms)))
    now_ms = now_ms or int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)
    data["timer_remaining_ms"] = remaining_ms
    data["timer_deadline_ms"] = now_ms + remaining_ms if running and remaining_ms > 0 else None
    run.reward_json = json.dumps(data, ensure_ascii=False)


def fixed_run_snapshot(
    run: FixedDungeonRun,
    fixture: dict | None = None,
    *,
    db: Session | None = None,
) -> dict:
    contract_version = max(2, int(getattr(run, "contract_version", 2) or 2))
    v7_state = _json_object(run.reward_json).get("v7State", {})
    if not isinstance(v7_state, dict):
        v7_state = {}
    question_data = _question_map(fixture or {"questions": _json_list(run.question_pool_json)})
    assigned = _run_question_ids(run, "assigned_question_ids_json")
    pending = _run_question_ids(run, "pending_review_ids_json")
    difficulty = run.package_difficulty or "basic"
    recommended_power = DIFFICULTY_PROFILE.get(difficulty, DIFFICULTY_PROFILE["basic"])[0]
    monster = (v7_state.get("monster") if contract_version >= 7
               and isinstance(v7_state.get("monster"), dict) else None)
    if not monster:
        monster = monster_by_id(run.monster_id) if run.monster_id else monster_for_dungeon(run.dungeon_id)
    enemy_name = str(monster.get("name") or (fixture or {}).get("enemy_name")
                     or stage_config(run.dungeon_id, difficulty).get("enemyName") or "怪物")
    remaining_ms = _fixed_run_remaining_ms(run)
    if remaining_ms is None and run.status == "completed":
        final_components = _json_object(run.reward_json).get("components")
        final_components = final_components if isinstance(final_components, dict) else {}
        completed_seconds = _integer(final_components.get("remainingSecondsAtFinish"), -1)
        if completed_seconds >= 0:
            remaining_ms = completed_seconds * 1000
    current_id = None
    if run.status != "completed":
        if run.phase == "review":
            current_id = pending[0] if pending else None
        elif int(run.next_question_offset) < len(assigned):
            current_id = assigned[int(run.next_question_offset)]
    presentation = None
    if (current_id is not None and db is not None
            and int(getattr(run, "question_presentation_version", 0) or 0) == QUESTION_PRESENTATION_VERSION):
        item = question_data.get(str(current_id))
        stable_id = source_question_id(item, current_id) if item else ""
        occurrence = 1
        if run.phase == "review" and stable_id:
            stable_numeric_id = int(stable_id) if stable_id.isdigit() else 0
            occurrence += db.query(FixedDungeonAttempt).filter_by(
                run_id=run.run_id, question_id=stable_numeric_id, phase="review",
            ).count()
        if item is not None and stable_id:
            presentation = get_or_create_presentation(
                db,
                student_id=int(run.student_id or 0),
                run_id=run.run_id,
                run_type="dungeon",
                question=item,
                phase=run.phase,
                occurrence=occurrence,
                question_id=stable_id,
            )
            if presentation is not None:
                db.flush()
    snapshot = {
        "contractVersion": contract_version,
        "runId": run.run_id,
        "dungeonId": run.dungeon_id,
        "difficulty": difficulty,
        "packageName": run.package_name or None,
        "packageVersion": int(run.question_pool_version or 1),
        "contentVersion": run.package_content_version or None,
        "status": run.status,
        "phase": "finished" if run.status == "completed" else run.phase,
        "outcome": "success" if run.outcome in {"normal_clear", "perfect_clear"} else ("failure" if run.outcome == "failure" else ("abandoned" if run.outcome == "abandoned" else None)),
        "failureReason": str(getattr(run, "failure_reason", "") or "") or None,
        "enemyName": f"{enemy_name}（复活）" if run.phase == "review" else enemy_name,
        "monsterId": run.monster_id or monster["monsterId"],
        "armorType": run.armor_type or monster["armorType"],
        "armor": dict(monster.get("armor") or monster_by_id(run.monster_id or "guardian")["armor"]),
        "enemyHp": max(0, round(float(run.enemy_hp or 0), 2)),
        "enemyMaxHp": round(float(run.enemy_max_hp or 0), 2),
        "enemyArmor": max(0, round(float(run.enemy_armor or 0), 2)),
        "enemyMaxArmor": max(0, round(float(run.enemy_max_armor or 0), 2)),
        "actualPower": round(float(run.actual_power or 0), 2),
        "effectivePower": round(float(run.effective_power or 0), 2),
        "recommendedPower": recommended_power,
        "powerCap": int(run.power_cap or POWER_CAP),
        "criticalStrike": ({"active": True, "weaponItemId": NO_INJURY_BLADE_ID,
                             "weaponLevel": int(run.weapon_level or 0),
                             "comboCorrectCount": max(0, int(run.combo_correct_count or 0)),
                             "comboRequired": int(run.combo_required),
                             "ready": max(0, int(run.combo_correct_count or 0)) >= (
                                 int(run.combo_required) if int(getattr(run, "contract_version", 2) or 2) >= 3
                                 else int(run.combo_required) - 1
                             )}
                            if run.weapon_asset_id and _weapon_definition(run.weapon_asset_id)[0] == NO_INJURY_BLADE_ID
                            and run.combo_required in {3, 4, 5} else
                            {"active": False, "weaponItemId": None, "weaponLevel": None,
                             "comboCorrectCount": 0, "comboRequired": None, "ready": False}),
        "livesRemaining": max(0, int(run.lives_remaining or 0)),
        "maxLives": int(run.max_lives or MAX_LIVES),
        "initialQuestionCount": int(run.base_question_count or 0),
        "wrongQuestionCount": len(_run_question_ids(run, "wrong_question_ids_json")),
        "pendingReviewCount": len(pending),
        "startedDate": run.started_date or None,
        "remainingSeconds": (max(0, (remaining_ms + 999) // 1000)
                             if remaining_ms is not None else None),
        "question": _public_question(question_data.get(str(current_id)), presentation) if current_id is not None else None,
        "settlement": _json_object(run.reward_json) if run.status == "completed" else None,
    }
    if int(getattr(run, "contract_version", 2) or 2) >= 3:
        snapshot.update({
            "currentHp": max(0, round(float(run.current_hp or 0), 2)),
            "maxHp": max(0, round(float(run.max_hp or 0), 2)),
            "damageCap": max(0, round(float(run.damage_cap or 0), 2)),
            "rawDamage": max(0, round(float(run.last_raw_damage or 0), 2)),
            "lastDamage": max(0, round(float(run.last_damage or 0), 2)),
            "armorDamage": max(0, round(float(run.last_armor_damage or 0), 2)),
            "healthDamage": max(0, round(float(run.last_health_damage or 0), 2)),
            "armorOverflowWasted": max(0, round(float(run.last_armor_overflow_wasted or 0), 2)),
            "chestEnergy": max(0, round(float(run.chest_energy or 0), 2)),
            "chestEnergyCap": 60,
            "chestTier": str(run.chest_tier or "none"),
            "questionBatchSize": int(run.question_batch_size or 20),
            "questionBatchIndex": int(run.question_batch_index or 0),
        })
    if int(getattr(run, "contract_version", 2) or 2) >= 5:
        snapshot.pop("livesRemaining", None)
        snapshot.pop("maxLives", None)
        snapshot.update({
            "currentHp": max(0, round(float(run.current_hp or 0), 2)),
            "maxHp": max(0, round(float(run.max_hp or 0), 2)),
            "maxHpBonusRate": max(0, round(float(run.max_hp_bonus_rate or 0), 2)),
            "shieldOnRunStart": max(0, round(float(run.shield_on_run_start or 0), 2)),
            "shieldRemaining": max(0, round(float(run.shield_remaining or 0), 2)),
            "damageReductionRate": max(0, round(float(run.damage_reduction_rate or 0), 2)),
            "dodgeChance": max(0, round(float(run.dodge_chance or 0), 2)),
            "counterChance": max(0, round(float(run.counter_chance or 0), 2)),
            "counterDamage": max(0, round(float(run.counter_damage or 0), 2)),
            "healEveryCorrectCount": max(1, int(run.heal_every_correct_count or 5)),
            "healMaxHpRate": max(0, round(float(run.heal_max_hp_rate or 0), 2)),
            "correctAnswersTowardHealing": max(0, int(run.correct_answers_toward_healing or 0)),
            "assetConfigRevision": max(0, int(run.asset_config_revision or 0)),
            "runStartAssetConfigRevision": max(0, int(run.run_start_asset_config_revision or 0)),
            "weaponDamageType": run.weapon_damage_type or None,
        })
    if contract_version >= 7:
        critical_combo_count = max(0, int(v7_state.get("answerCombo") or 0))
        snapshot.update({
            "criticalStrike": ({
                "active": True,
                "weaponItemId": NO_INJURY_BLADE_ID,
                "weaponLevel": max(0, int(run.weapon_level or 0)),
                "comboCorrectCount": critical_combo_count,
                "comboRequired": max(1, int(run.combo_required or 0)),
                "ready": critical_combo_count >= max(1, int(run.combo_required or 0)),
            } if run.weapon_asset_id and _weapon_definition(run.weapon_asset_id)[0] == NO_INJURY_BLADE_ID
                and run.combo_required in {3, 4, 5} else {
                    "active": False, "weaponItemId": None, "weaponLevel": None,
                    "comboCorrectCount": 0, "comboRequired": None, "ready": False,
                }),
            "answerCombo": max(0, int(v7_state.get("answerCombo") or 0)),
            "currentWeaponId": v7_state.get("currentWeaponId"),
            "weaponLoadout": v7_state.get("weaponLoadout") or {
                "mainWeaponId": None, "secondaryWeaponIds": [], "carriedWeaponIds": [],
                "currentWeaponId": None, "weapons": [],
            },
            "weaponSwitch": v7_state.get("weaponSwitch"),
            "soulLayersRemaining": max(0, int(v7_state.get("soulLayersRemaining") or 0)),
            "soulDamage": max(0, int(v7_state.get("soulDamage") or 0)),
            "monster": v7_state.get("monster") or dict(monster),
            "monsterRace": str((v7_state.get("monster") or monster).get("race") or "") or None,
            "monsterTier": str((v7_state.get("monster") or monster).get("tier") or "") or None,
            "monsterAssignmentVersion": v7_state.get("monsterAssignmentVersion"),
        })
    return snapshot


def _armor_hp_total(assets: list[GameAsset], *, db: Session | None = None) -> float:
    """Convert equipped armor bonuses to HP and round only the final total."""
    return float(100 + _armor_hp_bonus_total(assets, db=db))


def weapon_skill_state(
    weapon_asset_id: str | None,
    weapon_level: int | None,
    combo_count: int,
    combo_required: int | None,
    *,
    correct: bool,
    phase: str,
    run_id: str,
    request_id: str,
    elapsed_seconds: float,
    current_hp: float,
    max_hp: float,
    skill_state: object = None,
) -> dict:
    weapon_id, _ = _weapon_definition(weapon_asset_id)
    level = max(0, min(2, int(weapon_level or 0)))
    combo_count = max(0, int(combo_count or 0))
    multiplier = 1.0
    critical_hit = False
    combo_ready = False
    triggered = []

    if weapon_id == NO_INJURY_BLADE_ID:
        required = int(combo_required or 0)
        critical_hit = bool(correct and phase == "initial" and required in {3, 4, 5}
                            and combo_count >= required)
        if critical_hit:
            triggered.append("critical")
        next_combo = 0 if not correct or critical_hit else combo_count + 1
    elif weapon_id == "combo-dagger":
        combo_ready = combo_count >= 3
        if correct and phase == "initial" and combo_ready:
            multiplier *= 1 + 0.1 * (level + 1)
            triggered.append("combo-damage")
        next_combo = 0 if not correct or (correct and phase == "initial" and combo_ready) else combo_count + 1
    else:
        next_combo = 0

    if correct and phase == "initial" and weapon_id == "no-injury-blade-2" and current_hp >= max_hp:
        multiplier *= 1.25
        triggered.append("full-health-damage")
    if correct and phase == "initial" and weapon_id in {"speed-staff", "time-blade"}:
        time_limit = (5, 7, 10)[level]
        if max(0.0, float(elapsed_seconds or 0)) <= time_limit:
            multiplier *= 1.5
            triggered.append("timed-damage")
    if correct and phase == "initial" and weapon_id in {"precision-pistol", "laser-gun"}:
        if weapon_id == "precision-pistol":
            chance = min(0.3, 0.1 * (level + 1))
        else:
            configured_chance = skill_state.get("criticalChance", 0.1) if isinstance(skill_state, dict) else 0.1
            try:
                chance = max(0.0, min(1.0, float(configured_chance)))
            except (TypeError, ValueError, OverflowError):
                chance = 0.1
        roll = int.from_bytes(hashlib.sha256(f"{run_id}:{request_id}".encode()).digest()[:4], "big") / 2**32
        if roll < chance:
            critical_hit = True
            triggered.append("critical")

    return {
        "criticalHit": critical_hit,
        "damageMultiplier": round(multiplier, 4),
        "comboCorrectCount": max(0, next_combo),
        "comboReady": combo_ready,
        "triggered": triggered,
    }


def resolve_v3_weapon_damage(
    *,
    weapon_asset_id: str | None,
    weapon_level: int | None,
    weapon_power: float,
    effective_power: float,
    weapon_damage_type: str | None,
    armor_type: str | None,
    armor_remaining: float,
    health_remaining: float,
    damage_cap: float,
    critical_hit: bool = False,
    damage_multiplier: float = 1.0,
    attack_override: float | None = None,
) -> dict[str, float]:
    weapon_id, definition = _weapon_definition(weapon_asset_id)
    skill_multiplier = max(0.0, float(damage_multiplier or 0))
    crit_multiplier = 2.0 if critical_hit else 1.0
    if attack_override is not None:
        raw = resolve_damage(
            float(attack_override) * skill_multiplier,
            0,
            weapon_damage_type,
            armor_type,
            armor_remaining,
            matchup_formula_version=3,
        )["damage"]
    elif weapon_id and definition and definition.get("armorPiercing"):
        raw = round(max(0.0, float(weapon_power or 0)) * skill_multiplier * crit_multiplier, 2)
    else:
        raw = resolve_damage(
            round(float(effective_power or 0) * skill_multiplier * crit_multiplier, 2),
            round(float(weapon_power or 0) * skill_multiplier * crit_multiplier, 2),
            weapon_damage_type,
            armor_type,
            armor_remaining,
            matchup_formula_version=3,
        )["damage"]

    cap = max(0.0, float(damage_cap or 0))
    capped = max(0.0, min(float(raw), cap))
    armor = max(0.0, float(armor_remaining or 0))
    hp = max(0.0, float(health_remaining or 0))
    if weapon_id and definition and definition.get("armorPiercing") and attack_override is None:
        armor_damage = 0.0
        health_damage = min(hp, capped)
        armor_overflow = 0.0
    elif armor > 0:
        armor_damage = min(armor, capped)
        armor_overflow = max(0.0, capped - armor)
        bow_ratio = (0.25 if int(weapon_level or 0) < 2 else 0.5) if weapon_id == "cloud-piercing-bow" else 0.0
        health_damage = min(hp, armor_damage * bow_ratio)
    else:
        armor_damage = 0.0
        health_damage = min(hp, capped)
        armor_overflow = 0.0
    return {
        "rawDamage": round(float(raw), 2),
        "damage": round(capped, 2),
        "armorDamage": round(armor_damage, 2),
        "healthDamage": round(health_damage, 2),
        "armorOverflowWasted": round(armor_overflow, 2),
        "chestEnergyGained": round(max(0.0, float(raw) - capped), 2),
    }


def _v3_damage_hit(run: FixedDungeonRun, *, critical_hit: bool = False,
                   damage_multiplier: float = 1.0, attack_override: float | None = None) -> dict[str, float]:
    return resolve_v3_weapon_damage(
        weapon_asset_id=run.weapon_asset_id,
        weapon_level=run.weapon_level,
        weapon_power=float(run.weapon_power or 0),
        effective_power=float(run.effective_power or 0),
        weapon_damage_type=run.weapon_damage_type,
        armor_type=run.armor_type,
        armor_remaining=float(run.enemy_armor or 0),
        health_remaining=float(run.enemy_hp or 0),
        damage_cap=float(run.damage_cap or 0),
        critical_hit=critical_hit,
        damage_multiplier=damage_multiplier,
        attack_override=attack_override,
    )


def award_weapon_skill_proceeds(db: Session, student: Student, *, weapon_id: str,
                                weapon_level: int, run_id: str, request_id: str,
                                damage: float, today: str | None = None) -> dict | None:
    if weapon_id == "fortune-sword":
        numerator, denominator = ((1, 4), (1, 3), (1, 2))[max(0, min(2, int(weapon_level or 0)))]
        resource_key = "coins"
    elif weapon_id == "fortune-staff":
        numerator, denominator = ((1, 10), (1, 9), (1, 8))[max(0, min(2, int(weapon_level or 0)))]
        resource_key = "diamonds"
    else:
        return None
    amount = max(0, int(float(damage or 0) * numerator // denominator))
    if amount <= 0:
        return None
    key = f"weapon-skill:{student.id}:{run_id}:{request_id}:{resource_key}"
    existing = db.query(GameCoinTransaction).filter_by(idempotency_key=key).first()
    if existing:
        return {"resourceKey": resource_key, "amount": amount, "transactionId": str(existing.id)}
    account = ensure_account(db, student.id, today or beijing_date())
    adjust_resource_amount(db, student.id, resource_key, amount)
    account.revision += 1
    transaction = _write_transaction(
        db, student, amount=amount, currency=resource_key, reason="weapon_skill_proceeds",
        reference_id=run_id, idempotency_key=key,
        details={"runId": run_id, "requestId": request_id, "weaponId": weapon_id,
                 "resourceKey": resource_key, "damage": round(float(damage), 2)},
    )
    return {"resourceKey": resource_key, "amount": amount, "transactionId": str(transaction.id)}


def apply_warden_penalty(db: Session, student: Student, *, weapon_asset_id: str | None,
                         weapon_level: int | None, run_id: str, request_id: str,
                         wrong_answer_index: int, today: str | None = None) -> dict:
    weapon_id, _ = _weapon_definition(weapon_asset_id)
    level = max(0, min(2, int(weapon_level or 0)))
    penalty_index = 1 if level == 0 else 2 if level == 1 else 0
    if weapon_id != "road-warden-sword" or wrong_answer_index != penalty_index:
        return {"coinsSpent": 0, "hpFallback": False}
    key = f"weapon-skill:{student.id}:{run_id}:{request_id}:warden"
    existing = db.query(GameCoinTransaction).filter_by(idempotency_key=key).first()
    if existing:
        return {"coinsSpent": 50, "hpFallback": False}
    if get_resource_amount(db, student.id, "coins") < 50:
        return {"coinsSpent": 0, "hpFallback": True}
    account = ensure_account(db, student.id, today or beijing_date())
    adjust_resource_amount(db, student.id, "coins", -50)
    account.revision += 1
    transaction = _write_transaction(
        db, student, amount=-50, reason="weapon_skill_penalty", reference_id=run_id,
        idempotency_key=key, details={"runId": run_id, "requestId": request_id,
                                     "weaponId": weapon_id, "amount": 50},
    )
    return {"coinsSpent": 50, "hpFallback": False, "transactionId": str(transaction.id)}


def _experimental_fixed_caller_transaction(db: Session) -> None:
    """Check a real open SQLite transaction, not its lock mode or authority.

    Only for isolated future wiring: the caller must actually issue BEGIN
    IMMEDIATE before all reads and own rollback/commit. An arbitrary Session or
    callback is not a security boundary; a commit followed by BEGIN can evade this
    check, and detected earlier commits cannot be undone. A returned snapshot is
    provisional until the caller commits and must not be sent to the client first.
    No real route calls this mode, which does not yet preserve terminal history.
    """
    connection = db.connection()
    raw = connection.connection.driver_connection
    if not isinstance(raw, sqlite3.Connection) or not raw.in_transaction or raw.execute('PRAGMA foreign_keys').fetchone()[0] != 1:
        raise RuntimeError('experimental fixed operation requires an existing SQLite transaction and foreign keys')


def start_fixed_run(
    db: Session,
    student: Student,
    fixture: dict,
    *,
    request_id: str,
    today: str | None = None,
    weapon_loadout: object = None,
    _experimental_caller_owns_transaction: bool = False,
) -> dict:
    if type(_experimental_caller_owns_transaction) is not bool:
        raise TypeError('experimental transaction mode must be bool')
    if _experimental_caller_owns_transaction:
        _experimental_fixed_caller_transaction(db)
    today = today or beijing_date()
    request_id = str(request_id or "").strip()
    dungeon_id = str(fixture.get("dungeon_id") or "")
    question_map = _question_map(fixture)
    configured_initial_count = fixture.get("initial_question_count", fixture.get("initialQuestionCount", 20))
    try:
        configured_initial_count = int(configured_initial_count)
    except (TypeError, ValueError, OverflowError):
        configured_initial_count = 20
    initial_count = min(20, max(1, configured_initial_count))
    if (not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,79}", dungeon_id)
            and dungeon_id != "real-numbers") or not request_id or len(request_id) > 160:
        raise PortalError("VALIDATION_ERROR", "副本或请求编号无效", 400)
    if len(question_map) < initial_count or any(not item.get("answer") for item in question_map.values()):
        raise PortalError("UPSTREAM_UNAVAILABLE", "无理数副本题库未达到发布要求", 503)
    duplicate = db.query(FixedDungeonRun).filter_by(student_id=student.id, start_client_id=request_id).first()
    if duplicate:
        run_snapshot = fixed_run_snapshot(duplicate, db=db)
        result = {"contractVersion": run_snapshot["contractVersion"],
                  "run": run_snapshot, "idempotent": True,
                  "snapshot": account_snapshot(db, student, today=today, commit=not _experimental_caller_owns_transaction)}
        if _experimental_caller_owns_transaction:
            _experimental_fixed_caller_transaction(db)
        return result
    active = _active_run(db, student.id)
    if active:
        raise PortalError("ACTIVE_RUN_EXISTS", "请先继续、完成或放弃现有副本挑战")
    difficulty = str(fixture.get("difficulty") or "basic")
    package_contract_version = max(2, _integer(
        fixture.get("package_contract_version", fixture.get("contractVersion", 2)), 2
    ))
    run_contract_version = 8
    rules = game_runtime_config(db)
    if run_contract_version >= 6:
        clear_reward_coins = {"basic": 100, "medium": 200, "advanced": 0}.get(difficulty, 0)
    else:
        clear_reward_coins = max(0, _integer(
            rules["resources"]["clearRewardCoins"].get(difficulty,
                fixture.get("clear_reward_coins", fixture.get("clearRewardCoins"))),
            200 if difficulty == "medium" else WIN_REWARD_COINS,
        ))
    account = ensure_account(db, student.id, today)
    if get_resource_amount(db, student.id, "stamina") <= 0:
        raise PortalError("OUT_OF_STAMINA", "今日副本体力已用完")
    _migrate_legacy_swords(db, student.id)
    assets = _assets(db, student.id)
    rules = game_runtime_config(db)
    armor_effects = _armor_v5_effects(assets, db=db)
    armor_max_hp, max_hp_bonus_rate = _armor_v5_max_hp(assets, db=db)
    asset_config_revision = max(0, int(rules.get("_revision", 0)))
    pet_asset_id = deployed_pet_id(db, student.id, today)
    equipped_weapon = next((asset for asset in assets
                            if asset.kind == "equipment" and asset.slot == "weapon" and asset.equipped
                            and _is_crafted_weapon_asset(asset.asset_id)
                            and int(getattr(asset, "durability", 0) or 0) > 0), None)
    v7_loadout = freeze_v8_weapon_loadout(db, student, today=today)
    current_weapon = next((item for item in v7_loadout["weapons"]
                           if item["itemId"] == v7_loadout["currentWeaponId"]), None)
    weapon_asset_id = current_weapon["itemId"] if current_weapon else ""
    weapon_id, weapon_definition = _weapon_definition(weapon_asset_id)
    weapon_power = float(current_weapon["power"]) if current_weapon else 0.0
    weapon_level = v7_loadout["currentWeaponLevel"] if current_weapon else None
    combo_required = (5 - weapon_level if weapon_id == NO_INJURY_BLADE_ID else None)
    actual_power = float(v7_loadout["actualPower"])
    hearts = _armor_white_hearts(assets)
    max_lives = int(rules["combat"]["maxLives"]) + hearts.numerator // hearts.denominator
    if difficulty not in DIFFICULTY_PROFILE:
        raise PortalError("VALIDATION_ERROR", "副本难度无效", 400)
    difficulty_profile = V6_DIFFICULTY_PROFILE if run_contract_version >= 6 else DIFFICULTY_PROFILE
    _recommended, default_cap, total_enemy_durability = difficulty_profile[difficulty]
    cap = float(rules["combat"]["damageCaps"].get(difficulty, default_cap))
    enemy_hp, enemy_armor = split_durability(total_enemy_durability)
    run_id = f"fixed-{uuid.uuid4().hex}"
    v7_monster = stage_monster_profile(dungeon_id, difficulty)
    monster = {**v7_monster}
    enemy_hp = float(v7_monster["enemyMaxHp"])
    enemy_armor = float(v7_monster["enemyMaxArmor"])
    pet_profile = v7_pet_profile(pet_asset_id)
    question_ids = list(question_map)
    random.SystemRandom().shuffle(question_ids)
    run = FixedDungeonRun(
        run_id=run_id,
        student_id=student.id,
        student_name=student.name,
        pet_asset_id=pet_asset_id,
        dungeon_id=dungeon_id,
        node_id=str(fixture.get("node_id") or "real-numbers-irrational"),
        assigned_question_ids_json=json.dumps(question_ids[:initial_count]),
        base_question_count=initial_count,
        unused_question_ids_json=json.dumps(question_ids[initial_count:]),
        question_pool_json=json.dumps(fixture.get("questions", []), ensure_ascii=False),
        started_date=today,
        start_client_id=request_id,
        question_pool_version=int(fixture.get("version") or 1),
        package_name=str(fixture.get("package_name") or fixture.get("packageName") or "")[:100],
        package_difficulty=str(fixture.get("difficulty") or "")[:20],
        package_content_version=str(fixture.get("content_version") or fixture.get("contentVersion") or "")[:80],
        actual_power=actual_power,
        effective_power=actual_power,
        power_cap=cap,
        contract_version=run_contract_version,
        question_presentation_version=(
            QUESTION_PRESENTATION_VERSION
            if rollout_enabled_for_dungeon(
                dungeon_id,
                os.environ.get("MATHBANK_QUESTION_PRESENTATION_DUNGEON_IDS", ""),
            )
            else 0
        ),
        current_hp=armor_max_hp,
        max_hp=armor_max_hp,
        max_hp_bonus_rate=max_hp_bonus_rate,
        shield_on_run_start=float(armor_effects["shieldOnRunStart"]),
        shield_remaining=float(armor_effects["shieldOnRunStart"]),
        damage_reduction_rate=float(armor_effects["damageReductionRate"]),
        dodge_chance=float(armor_effects["dodgeChance"]),
        counter_chance=float(armor_effects["counterChance"]),
        counter_damage=float(armor_effects["counterDamage"]),
        heal_every_correct_count=int(armor_effects["healEveryCorrectCount"]),
        heal_max_hp_rate=float(armor_effects["healMaxHpRate"]),
        correct_answers_toward_healing=0,
        asset_config_revision=asset_config_revision,
        run_start_asset_config_revision=asset_config_revision,
        damage_cap=float(cap),
        question_batch_size=20,
        question_batch_index=0,
        enemy_max_hp=enemy_hp,
        enemy_hp=enemy_hp,
        enemy_max_armor=enemy_armor,
        enemy_armor=enemy_armor,
        monster_id=monster["monsterId"],
        armor_type=monster["armorType"],
        weapon_asset_id=weapon_asset_id,
        weapon_level=weapon_level,
        weapon_power=weapon_power,
        weapon_damage_type=weapon_definition["damageType"] if weapon_definition else "",
        matchup_formula_version=3,
        combo_correct_count=0,
        combo_required=combo_required,
        max_lives=max_lives,
        lives_remaining=max_lives,
        phase="initial",
        status="in_progress",
        outcome="in_progress",
        reward_json=json.dumps({
            "clear_reward_coins": clear_reward_coins,
            "timer_limit_seconds": FIXED_RUN_TIME_LIMIT_SECONDS,
            "timer_remaining_ms": FIXED_RUN_TIME_LIMIT_SECONDS * 1000,
            "timer_deadline_ms": int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)
                                 + FIXED_RUN_TIME_LIMIT_SECONDS * 1000,
            "v7State": {"answerCombo": 0, "weaponLoadout": v7_loadout,
                        "currentWeaponId": v7_loadout["currentWeaponId"],
                        "weaponSwitch": None, "soulLayersRemaining": 0,
                        "soulDamage": 0, "monster": v7_monster,
                        "monsterAssignmentVersion": v7_monster.get("monsterAssignmentVersion"),
                        "pet": pet_profile},
        }, ensure_ascii=False),
    )
    db.add(run)
    db.flush()
    _mark_student_snapshot_pending(db, student.id)
    if _experimental_caller_owns_transaction:
        db.flush()
    else:
        db.commit()
    result = {"contractVersion": run_contract_version, "run": fixed_run_snapshot(run, fixture, db=db), "idempotent": False,
              "snapshot": account_snapshot(db, student, today=today, commit=not _experimental_caller_owns_transaction)}
    if _experimental_caller_owns_transaction:
        _experimental_fixed_caller_transaction(db)
    return result


def _matches_answer(item: dict, submitted: object) -> bool:
    expected = str(item.get("answer") or "").strip()
    value = str(submitted or "").strip()
    if not expected:
        return False
    if str(item.get("question_type") or "") == "single_choice":
        return value[:1].upper() == expected[:1].upper()
    return re.sub(r"\s+", "", value).casefold() == re.sub(r"\s+", "", expected).casefold()


def _finish_run(db: Session, run: FixedDungeonRun, today: str) -> dict:
    is_v4 = int(getattr(run, "contract_version", 2) or 2) >= 4
    timer_remaining_ms = _fixed_run_remaining_ms(run) if is_v4 else None
    remaining_seconds = max(0, int(timer_remaining_ms or 0) // 1000)
    reward = {"currency": "coins", "amount": 0, "credited": False,
              "transactionId": None, "resourceAwards": [], "components": {}}
    if run.outcome in {"normal_clear", "perfect_clear"}:
        stamina_key = f"stamina:{run.run_id}"
        stamina_transaction = db.query(GameCoinTransaction).filter_by(
            idempotency_key=stamina_key
        ).first()
        account = None
        if stamina_transaction is None:
            account = ensure_account(db, int(run.student_id), today)
            if get_resource_amount(db, int(run.student_id), "stamina") <= 0:
                raise PortalError("OUT_OF_STAMINA", "今日副本通关奖励额度已用完")
            adjust_resource_amount(db, int(run.student_id), "stamina", -1)
            db.add(GameCoinTransaction(
                student_id=int(run.student_id),
                amount=0,
                reason="dungeon_stamina_spent",
                reference_id=run.run_id,
                idempotency_key=stamina_key,
                details_json=json.dumps({
                    "dungeonId": run.dungeon_id,
                    "difficulty": run.package_difficulty or "basic",
                    "date": today,
                }, ensure_ascii=False),
            ))

        achievement_state = ensure_achievement_state(db, int(run.student_id))
        new_achievements = 0
        achievement_specs = [("first_clear", "首次通关")]
        run_contract_version = int(getattr(run, "contract_version", 2) or 2)
        is_v3 = run_contract_version >= 3
        is_v6 = run_contract_version >= 6
        no_damage = (float(run.current_hp or 0) >= float(run.max_hp or 0)) if is_v3 else (
            int(run.lives_remaining) == int(run.max_lives)
        )
        if no_damage:
            achievement_specs.append(("no_damage", "无伤通关"))
        for kind, _title in achievement_specs:
            identifier = f"{run.dungeon_id}:{run.package_difficulty or 'basic'}:{kind}"
            exists = db.query(GameAchievement).filter_by(student_id=run.student_id,
                                                         achievement_id=identifier).first()
            if exists is None:
                db.add(GameAchievement(student_id=int(run.student_id), achievement_id=identifier,
                                       dungeon_id=run.dungeon_id, difficulty=run.package_difficulty or "basic",
                                       kind=kind, status="claimable", reward_coins=100,
                                       source_run_id=run.run_id))
                new_achievements += 1
        if new_achievements:
            achievement_state.revision += new_achievements

        difficulty = str(run.package_difficulty or "basic")
        configured_reward = _json_object(run.reward_json).get("clear_reward_coins")
        clear_reward = max(0, _integer(
            configured_reward,
            200 if difficulty == "medium" else WIN_REWARD_COINS,
        ))
        is_highest = difficulty == "advanced" and not is_v3
        is_v6_highest = is_v6 and difficulty == "advanced"
        chest_tier = str(run.chest_tier or "none") if is_v3 else ("advanced" if is_highest else "none")
        chest_list = []
        if is_v3:
            owner = db.query(Student).filter_by(id=run.student_id).first()
            overflow_chest = create_energy_chest(
                db, owner, run_id=run.run_id, dungeon_id=run.dungeon_id,
                energy=run.chest_energy,
            ) if owner else None
            if overflow_chest is not None:
                chest_list.append(overflow_chest)
        else:
            overflow_chest = None
        if is_v6_highest:
            owner = db.query(Student).filter_by(id=run.student_id).first()
            clear_chest = create_energy_chest(
                db, owner, run_id=run.run_id, dungeon_id=run.dungeon_id,
                energy=60, reward_source="advanced-clear",
            ) if owner else None
            if clear_chest is not None:
                chest_list.append(clear_chest)
            chest = clear_chest
            chest_tier = "advanced" if clear_chest else "none"
        elif is_v3:
            chest = overflow_chest
        elif is_highest:
            chest = None
            chest = db.query(GameChest).filter_by(student_id=run.student_id, source_run_id=run.run_id).first()
            if chest is None:
                puzzle, solution = _make_chest_puzzle()
                chest = GameChest(
                    chest_id=f"chest-{uuid.uuid4().hex}", student_id=int(run.student_id),
                    source_run_id=run.run_id, dungeon_id=run.dungeon_id,
                    difficulty=run.package_difficulty or "advanced", status="locked",
                    puzzle_json=json.dumps(puzzle, ensure_ascii=False),
                    solution_json=json.dumps(solution, ensure_ascii=False),
                    coin_reward=clear_reward, diamond_reward=5, revision=1,
                )
                db.add(chest)
            chest_list = [chest] if chest else []
        else:
            chest = None
        if is_v3 and not is_v6_highest:
            chest_list = [chest] if chest else []
        key = f"dungeon-clear:{run.run_id}"
        amount = 0 if is_highest or is_v6_highest else clear_reward
        transaction = db.query(GameCoinTransaction).filter_by(idempotency_key=key).first()
        if not is_highest and not is_v6_highest and transaction is None:
            account = account or ensure_account(db, int(run.student_id), today)
            adjust_resource_amount(db, int(run.student_id), "coins", clear_reward)
            transaction = _write_transaction(
                db, db.query(Student).filter_by(id=run.student_id).one(), amount=clear_reward,
                reason="dungeon_clear", reference_id=run.run_id, idempotency_key=key,
                details={"dungeonId": run.dungeon_id},
            )
        if account is not None:
            account.revision += 1
        diamond_transaction = None
        if is_v6 and difficulty == "medium":
            diamond_key = f"dungeon-clear-diamonds:{run.run_id}"
            diamond_transaction = db.query(GameCoinTransaction).filter_by(idempotency_key=diamond_key).first()
            if diamond_transaction is None:
                account = account or ensure_account(db, int(run.student_id), today)
                owner = db.query(Student).filter_by(id=run.student_id).one()
                adjust_resource_amount(db, int(run.student_id), "diamonds", 10)
                diamond_transaction = _write_transaction(
                    db, owner, amount=10, currency="diamonds", reason="dungeon_clear",
                    reference_id=run.run_id, idempotency_key=diamond_key,
                    details={"dungeonId": run.dungeon_id, "difficulty": difficulty},
                )
        if is_v6_highest:
            reward = {
                "currency": "diamonds", "amount": 20, "credited": False,
                "transactionId": None,
                "chestId": chest.chest_id if chest else None,
                "chestTier": chest_tier,
                "deferred": {"coins": 0, "diamonds": 20} if chest else None,
                "resourceAwards": [],
                "components": {"clearReward": 0, "noDamageDiamonds": 5 if no_damage else 0},
            }
        elif is_v6:
            reward = {
                "currency": "coins", "amount": clear_reward, "credited": True,
                "transactionId": str(transaction.id) if transaction else None,
                "diamondTransactionId": str(diamond_transaction.id) if diamond_transaction else None,
                "chestId": chest.chest_id if chest else None,
                "chestTier": chest_tier,
                "resourceAwards": [],
                "components": {
                    "clearReward": clear_reward,
                    "clearRewardDiamonds": 10 if difficulty == "medium" else 0,
                    "noDamageDiamonds": 5 if no_damage else 0,
                },
            }
        else:
            reward = ({"currency": "coins", "amount": clear_reward, "credited": True,
                   "transactionId": str(transaction.id) if transaction else None,
                   "chestId": chest.chest_id if chest else None,
                   "chestTier": chest_tier if chest else "none",
                   "deferred": {"coins": 0, "diamonds": int(chest.diamond_reward)} if chest else None,
                   "resourceAwards": [],
                   "components": {"clearReward": clear_reward, "noDamageDiamonds": 5 if no_damage else 0}}
                  if is_v3 else
                  {"currency": "chest", "amount": 0, "credited": False,
                   "chestId": chest.chest_id if chest else None,
                   "deferred": {"coins": clear_reward, "diamonds": 5}, "resourceAwards": [],
                   "components": {"clearReward": 0, "noDamageDiamonds": 5 if no_damage else 0}}
                  if is_highest else
                  {"currency": "coins", "amount": clear_reward, "credited": True,
                   "transactionId": str(transaction.id) if transaction else None, "resourceAwards": [],
                   "components": {"clearReward": clear_reward, "noDamageDiamonds": 5 if no_damage else 0}})
        db.add(FixedDungeonReward(
                run_id=run.run_id,
            student_id=int(run.student_id),
            reward_date=today,
            amount=amount,
            idempotency_key=key,
        ))
        if no_damage:
            owner = db.query(Student).filter_by(id=run.student_id).first()
            if owner:
                _award_run_resource(db, owner, run_id=run.run_id, resource_key="diamonds",
                                    amount=5, reason="no_damage_diamonds", today=today)
        owner = db.query(Student).filter_by(id=run.student_id).first()
        if owner:
            reward["resourceAwards"] = award_successful_run_resources(
                db, owner, run_id=run.run_id, no_damage=no_damage, daily_checkin=False,
                contract_version=int(getattr(run, "contract_version", 2) or 2), today=today,
            )
            if int(getattr(run, "contract_version", 2) or 2) >= 7:
                reward["petHunger"] = consume_pet_hunger_on_dungeon_clear(
                    db, int(run.student_id), run.pet_asset_id, run.run_id, today=today,
                )
                reward["weaponDurabilityAwards"] = apply_success_weapon_durability(
                    db, int(run.student_id), run.run_id,
                    (_json_object(run.reward_json).get("v7State") or {}).get("weaponLoadout"),
                    today=today,
                )
            if is_v4:
                time_bonus = (remaining_seconds // 100) * 10
                time_key = f"dungeon-time-coins:{run.run_id}"
                time_transaction = db.query(GameCoinTransaction).filter_by(
                    idempotency_key=time_key
                ).first()
                if time_bonus > 0 and time_transaction is None:
                    adjust_resource_amount(db, owner.id, "coins", time_bonus)
                    account = ensure_account(db, owner.id, today)
                    account.revision += 1
                    time_transaction = _write_transaction(
                        db, owner, amount=time_bonus, reason="dungeon_remaining_time_bonus",
                        reference_id=run.run_id, idempotency_key=time_key,
                        details={"runId": run.run_id, "remainingSeconds": remaining_seconds,
                                 "coinsPer100Seconds": 10},
                    )
                reward.setdefault("components", {}).update({
                    "remainingSecondsAtFinish": remaining_seconds,
                    "timeCoinBonus": time_bonus,
                })
                if time_transaction:
                    reward["components"]["timeCoinTransactionId"] = str(time_transaction.id)
    run.reward_json = json.dumps(reward, ensure_ascii=False)
    return reward


def answer_fixed_run(
    db: Session,
    student: Student,
    run: FixedDungeonRun,
    fixture: dict,
    *,
    question_id: str,
    answer: object,
    request_id: str,
    question_instance_id: str = "",
    action: str = "",
    target_weapon_id: str = "",
    timed_out: bool = False,
    source_report_id: str | None = None,
    source_report_session_id: int | None = None,
    today: str | None = None,
    on_terminal: Callable[[Session, FixedDungeonRun, dict[str, dict]], None] | None = None,
    _experimental_caller_owns_transaction: bool = False,
) -> dict:
    if type(_experimental_caller_owns_transaction) is not bool:
        raise TypeError('experimental transaction mode must be bool')
    if _experimental_caller_owns_transaction:
        _experimental_fixed_caller_transaction(db)
        if on_terminal is not None:
            raise RuntimeError('experimental fixed operation cannot call an unreviewed terminal callback')
    today = today or beijing_date()
    question_id = str(question_id or "")
    request_id = str(request_id or "").strip()
    if run.student_id != student.id:
        raise PortalError("FORBIDDEN", "无权访问这次副本", 403)
    if not question_id or not request_id or len(request_id) > 160:
        raise PortalError("VALIDATION_ERROR", "题目或请求编号无效", 400)
    previous = db.query(FixedDungeonAttempt).filter_by(run_id=run.run_id, client_id=request_id).first()
    if previous:
        replay_item = _lookup_question(_question_map(fixture), question_id)
        stable_id = _stable_question_id(replay_item, question_id)
        displayed_answer = (str(answer or "").strip().upper()[:500]
                            if previous.question_instance_id else str(answer or "")[:500])
        expected_answer = previous.display_choice if previous.question_instance_id else previous.choice
        prior_feedback = _json_object(previous.feedback_json)
        same_question = str(prior_feedback.get("questionId") or "") == question_id
        if stable_id.isdigit():
            same_question = same_question and str(previous.question_id) == stable_id
        else:
            same_question = same_question and int(previous.question_id or 0) == 0
        if (not same_question or expected_answer != displayed_answer
                or (previous.question_instance_id or "") != str(question_instance_id or "")):
            raise PortalError("IDEMPOTENCY_CONFLICT", "相同请求编号已用于不同答案")
        result = {"contractVersion": max(2, int(getattr(run, "contract_version", 2) or 2)),
                  "run": fixed_run_snapshot(run, fixture, db=db),
                  "answer": _json_object(previous.feedback_json) or None, "idempotent": True,
                  "snapshot": account_snapshot(db, student, today=today, commit=not _experimental_caller_owns_transaction)}
        if _experimental_caller_owns_transaction:
            _experimental_fixed_caller_transaction(db)
        return result
    if source_report_id is None and source_report_session_id is not None:
        raise PortalError("INVALID_STATE", "报错来源无效", 409)
    if source_report_id is not None:
        # Internal report route only: negative evidence, never proof of actor
        # identity or authorization to create a BKT observation. Historical exact
        # answer retries above remain unchanged, including orphaned old reports.
        if (type(source_report_id) is not str or not source_report_id or len(source_report_id) > 120
                or source_report_id != source_report_id.strip() or '\x00' in source_report_id
                or type(source_report_session_id) is not int or source_report_session_id <= 0
                or action != 'reported_question' or timed_out is not False):
            raise PortalError("INVALID_STATE", "报错来源无效", 409)
        report = db.query(GameQuestionReport).filter_by(report_id=source_report_id, session_id=source_report_session_id,
            run_id=run.run_id, student_id=student.id, question_id=question_id, client_request_id=request_id).first()
        if report is None:
            raise PortalError("INVALID_STATE", "报错记录不匹配", 409)
    if run.status != "in_progress":
        raise PortalError("INVALID_STATE", "副本当前没有进行中的挑战")
    if int(getattr(run, "contract_version", 2) or 2) >= 4:
        remaining_ms = _fixed_run_remaining_ms(run)
        if remaining_ms is not None and remaining_ms <= 0:
            return expire_fixed_run(db, student, run, fixture, today=today, on_terminal=on_terminal,
                                    _experimental_caller_owns_transaction=_experimental_caller_owns_transaction)
        if remaining_ms is not None:
            _save_fixed_run_timer(run, remaining_ms, running=True)
    questions = _question_map(fixture)
    item = _lookup_question(questions, question_id)
    if item is None:
        raise PortalError("NOT_FOUND", "题目不属于当前副本", 404)
    current = fixed_run_snapshot(run, fixture, db=db)
    current_question = current.get("question")
    presentation = None
    if current_question and current_question.get("questionPresentationVersion") == QUESTION_PRESENTATION_VERSION:
        if not question_instance_id or question_instance_id != current_question.get("questionInstanceId"):
            raise PortalError("STALE_REVISION", "题目展示已变化，请刷新后重试", 409)
        presentation = db.query(GameQuestionPresentation).filter_by(
            question_instance_id=question_instance_id,
        ).first()
        if presentation is None or presentation.run_id != run.run_id or presentation.student_id != student.id:
            raise PortalError("INVALID_STATE", "题目展示实例无效", 409)
    elif question_instance_id:
        raise PortalError("INVALID_STATE", "当前题目不支持该展示实例", 409)
    source_answer = (canonical_presentation_choice(presentation, str(answer or ""))
                     if presentation is not None else str(answer or ""))
    if not source_answer:
        raise PortalError("VALIDATION_ERROR", "答案格式无效", 400)
    assigned = _run_question_ids(run, "assigned_question_ids_json")
    pending = _run_question_ids(run, "pending_review_ids_json")
    wrong = _run_question_ids(run, "wrong_question_ids_json")
    if run.phase == "review":
        if not pending or pending[0] != question_id:
            raise PortalError("STALE_REVISION", "当前封印题目已经变化")
    else:
        offset = int(run.next_question_offset)
        if offset >= len(assigned) or assigned[offset] != question_id:
            raise PortalError("STALE_REVISION", "当前题目顺序已经变化")

    answer_phase = run.phase
    correct = _matches_answer(item, source_answer)
    is_v3 = int(getattr(run, "contract_version", 2) or 2) >= 3
    is_v5 = int(getattr(run, "contract_version", 2) or 2) >= 5
    is_v7 = int(getattr(run, "contract_version", 2) or 2) >= 7
    v7_state = _json_object(run.reward_json).get("v7State", {})
    if not isinstance(v7_state, dict):
        v7_state = {}
    if action == "weapon_switch" and is_v7:
        switch = v7_state.get("weaponSwitch") if isinstance(v7_state.get("weaponSwitch"), dict) else None
        loadout = v7_state.get("weaponLoadout") if isinstance(v7_state.get("weaponLoadout"), dict) else {}
        secondary = {str(value) for value in (loadout.get("secondaryWeaponIds") or [])}
        if (not switch or switch.get("status") != "pending"
                or switch.get("targetWeaponId") != str(target_weapon_id or "")
                or switch.get("questionId") != question_id
                or str(target_weapon_id or "") not in secondary):
            raise PortalError("INVALID_STATE", "武器切换题状态无效", 409)
    weapon_id, _weapon = _weapon_definition(run.weapon_asset_id)
    active_weapon_skill_state = {}
    if is_v7:
        loadout = v7_state.get("weaponLoadout") if isinstance(v7_state.get("weaponLoadout"), dict) else {}
        active = next((item for item in loadout.get("weapons", [])
                       if isinstance(item, dict) and item.get("itemId") == v7_state.get("currentWeaponId")), None)
        active_weapon_skill_state = (active.get("skillState")
                                     if active and isinstance(active.get("skillState"), dict) else {})
        base_power = float(loadout.get("basePower") or 0)
        if active:
            run.weapon_asset_id = str(active["itemId"])
            run.weapon_level = max(0, int(active.get("level") or 0))
            run.weapon_power = float(active.get("power") or 0)
            run.weapon_damage_type = str(active.get("damageType") or "")
            weapon_id, _weapon = _weapon_definition(run.weapon_asset_id)
        else:
            run.weapon_asset_id = ""
            run.weapon_level = None
            run.weapon_power = 0
            run.weapon_damage_type = ""
            weapon_id = ""
        run.actual_power = round(base_power + float(run.weapon_power or 0), 2)
        run.effective_power = min(float(run.power_cap or POWER_CAP), run.actual_power)
    combo_count = max(0, int(v7_state.get("answerCombo") or 0)) if is_v7 else max(
        0, int(run.combo_correct_count or 0)
    )
    v7_monster_runtime = (v7_state.get("monster")
                          if is_v7 and isinstance(v7_state.get("monster"), dict) else {})
    v7_pet_runtime = (v7_state.get("pet")
                       if is_v7 and isinstance(v7_state.get("pet"), dict) else {})
    pet_answer = {"skillState": {}, "damageMultiplier": 1.0, "healRate": 0.0,
                  "healAmount": 0.0, "soulLayers": 0, "events": []}
    pet_matchup_multiplier = 1.0
    skill_events = []
    if is_v7:
        pet_answer = resolve_v7_pet_answer(
            v7_pet_runtime, v7_pet_runtime.get("skillState"),
            answer_combo=combo_count, correct=correct, phase=answer_phase,
            current_hp=float(run.current_hp or 0), max_hp=float(run.max_hp or 0),
        )
        v7_pet_runtime["skillState"] = pet_answer["skillState"]
        v7_state["pet"] = v7_pet_runtime
        pet_matchup_multiplier = v7_pet_monster_multiplier(v7_pet_runtime, v7_monster_runtime)
        skill_events.extend(pet_answer["events"])
        if (pet_matchup_multiplier != 1.0 and correct and answer_phase == "initial"):
            skill_events.append({
                "skillId": "pet-race-matchup", "displayName": "宠物种族克制",
                "effectText": f"宠物种族克制生效，最终伤害 ×{pet_matchup_multiplier:g}",
                "actualValue": pet_matchup_multiplier,
            })
        if timed_out and any(
            isinstance(skill, dict) and skill.get("skillId") == "time-pressure"
            for skill in v7_monster_runtime.get("skills", [])
        ):
            skill_events.append({
                "skillId": "time-pressure", "displayName": "时间压力",
                "effectText": "120 秒未作答，系统按错误答案处理",
                "actualValue": 120,
            })
    monster_damage_multiplier = 1.0
    if is_v7 and any(isinstance(skill, dict) and skill.get("skillId") == "damage-reduction"
                     for skill in v7_monster_runtime.get("skills", [])):
        monster_damage_multiplier = .8
    if is_v3:
        now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
        question_started = run.updated_at or run.created_at or now
        if question_started.tzinfo is not None:
            question_started = question_started.astimezone(dt.timezone.utc).replace(tzinfo=None)
        elapsed_seconds = max(0.0, (now - question_started).total_seconds())
        weapon_state = weapon_skill_state(
            run.weapon_asset_id, run.weapon_level, combo_count, run.combo_required,
            correct=correct, phase=answer_phase, run_id=run.run_id, request_id=request_id,
            elapsed_seconds=elapsed_seconds, current_hp=float(run.current_hp or 0),
            max_hp=float(run.max_hp or 0),
            skill_state=active_weapon_skill_state,
        )
        critical_hit = bool(weapon_state["criticalHit"])
        if not is_v7:
            run.combo_correct_count = weapon_state["comboCorrectCount"]
    else:
        weapon_state = {"criticalHit": False, "damageMultiplier": 1.0,
                        "comboCorrectCount": combo_count, "triggered": []}
        critical_hit = bool(answer_phase == "initial" and correct and run.combo_required in {3, 4, 5}
                            and combo_count >= int(run.combo_required) - 1)
        if not is_v7 and run.combo_required in {3, 4, 5}:
            run.combo_correct_count = (0 if not correct or critical_hit else combo_count + 1)
    if is_v7 and answer_phase == "review":
        damage_result = {"damage": 0.0, "rawDamage": 0.0, "armorDamage": 0.0,
                         "healthDamage": 0.0, "armorOverflowWasted": 0.0,
                         "chestEnergyGained": 0.0}
    elif is_v3 and correct and answer_phase == "initial":
        damage_result = _v3_damage_hit(
            run, critical_hit=critical_hit,
            damage_multiplier=(weapon_state["damageMultiplier"] *
                               pet_answer["damageMultiplier"] * pet_matchup_multiplier *
                               monster_damage_multiplier),
        )
    elif is_v3 and not correct and answer_phase == "initial" and weapon_id == "counter-hammer":
        reflected = 10 + 5 * max(0, min(2, int(run.weapon_level or 0)))
        damage_result = _v3_damage_hit(
            run, attack_override=reflected,
            damage_multiplier=pet_matchup_multiplier * monster_damage_multiplier,
        )
    elif correct and critical_hit:
        critical_damage = round(float(run.effective_power) * 2, 2)
        damage_result = resolve_damage(
            critical_damage, round(float(run.weapon_power or 0) * 2, 2),
            run.weapon_damage_type, run.armor_type, run.enemy_armor,
            matchup_formula_version=run.matchup_formula_version,
        )
    elif is_v3:
        damage_result = {"damage": 0.0, "rawDamage": 0.0,
                         "armorDamage": 0.0, "healthDamage": 0.0,
                         "armorOverflowWasted": 0.0, "chestEnergyGained": 0.0}
    else:
        damage_result = resolve_damage(
            run.effective_power, run.weapon_power, run.weapon_damage_type,
            run.armor_type, run.enemy_armor,
            matchup_formula_version=run.matchup_formula_version,
        ) if correct else {"damage": 0.0, "armorDamage": 0.0, "healthDamage": 0.0}
    monster_attack_power = 20.0
    if is_v7:
        monster_result = resolve_v7_monster_answer(
            v7_monster_runtime, v7_monster_runtime.get("skillState"),
            correct=correct, phase=answer_phase,
            enemy_hp=float(run.enemy_hp or 0), max_hp=float(run.enemy_max_hp or 0),
            enemy_armor=float(run.enemy_armor or 0),
            damage_result=(damage_result if correct and answer_phase == "initial" else None),
        )
        v7_monster_runtime["skillState"] = monster_result["skillState"]
        if monster_result["skillState"].get("armorType"):
            v7_monster_runtime["armorType"] = monster_result["skillState"]["armorType"]
            v7_monster_runtime["armor"] = dict(ARMOR_TYPES.get(
                v7_monster_runtime["armorType"], ARMOR_TYPES.get("heavy", {})
            ))
        v7_state["monster"] = v7_monster_runtime
        run.enemy_hp = float(monster_result["enemyHp"])
        run.enemy_armor = float(monster_result["enemyArmor"])
        run.armor_type = str(v7_monster_runtime.get("armorType") or run.armor_type)
        monster_attack_power = float(monster_result["attackPower"] or 20)
        if correct and answer_phase == "initial":
            damage_result = monster_result["damageResult"]
            if monster_damage_multiplier < 1.0:
                skill_events.append({
                    "skillId": "damage-reduction", "displayName": "怪物减伤",
                    "effectText": "本次受到的攻击伤害减少 20%", "actualValue": 0.2,
                })
        skill_events.extend(monster_result["events"])
    damage = damage_result["damage"]
    player_hit = None
    counter_triggered = False
    counter_damage_dealt = 0.0
    healing_amount = 0.0
    if is_v5:
        current_effects = _armor_v5_effects(_assets(db, student.id), db=db)
        current_effects["damageReductionRate"] = float(run.damage_reduction_rate or 0)
        config_revision = max(0, int(game_runtime_config(db).get("_revision", 0)))
        run.dodge_chance = float(current_effects["dodgeChance"])
        run.counter_chance = float(current_effects["counterChance"])
        run.counter_damage = float(current_effects["counterDamage"])
        run.heal_every_correct_count = int(current_effects["healEveryCorrectCount"])
        run.heal_max_hp_rate = float(current_effects["healMaxHpRate"])
        run.asset_config_revision = config_revision
        if correct:
            correct_count = max(0, int(run.correct_answers_toward_healing or 0)) + 1
            heal_every = max(1, int(current_effects["healEveryCorrectCount"]))
            if correct_count >= heal_every:
                healing_amount = min(
                    max(0.0, float(run.max_hp or 0) - float(run.current_hp or 0)),
                    round(float(run.max_hp or 0) * float(current_effects["healMaxHpRate"]), 2),
                )
                correct_count = 0
            run.current_hp = round(float(run.current_hp or 0) + healing_amount, 2)
            run.correct_answers_toward_healing = correct_count
        elif is_v7:
            pet_defense = resolve_v7_pet_defense(
                v7_pet_runtime, v7_pet_runtime.get("skillState"),
                incoming_damage=monster_attack_power,
                current_hp=float(run.current_hp or 0), max_hp=float(run.max_hp or 0),
                shield_remaining=float(run.shield_remaining or 0),
                damage_reduction_rate=float(current_effects["damageReductionRate"]),
                dodge_chance=float(current_effects["dodgeChance"]),
            )
            v7_pet_runtime["skillState"] = pet_defense["skillState"]
            v7_state["pet"] = v7_pet_runtime
            run.current_hp = float(pet_defense["currentHp"])
            run.shield_remaining = float(pet_defense["shieldRemaining"])
            player_hit = {
                "baseDamage": round(monster_attack_power, 2),
                "dodgeTriggered": bool(pet_defense["dodged"]),
                "shieldDamage": float(pet_defense["shieldDamage"]),
                "shieldRemaining": float(pet_defense["shieldRemaining"]),
                "damageReductionRate": float(pet_defense["damageReductionRate"]),
                "damageReductionAmount": float(pet_defense["damageReductionAmount"]),
                "healthDamage": float(pet_defense["healthDamage"]),
                "currentHp": float(pet_defense["currentHp"]),
                "maxHp": round(float(run.max_hp or 0), 2),
            }
            skill_events.extend(pet_defense["events"])
            counter_triggered = random.random() < float(current_effects["counterChance"])
            if counter_triggered:
                counter_damage_dealt = min(float(run.enemy_hp or 0),
                                           float(current_effects["counterDamage"]))
        else:
            player_hit = _apply_v5_player_hit(run, current_effects)
            counter_triggered = random.random() < float(current_effects["counterChance"])
            if counter_triggered:
                counter_damage_dealt = min(float(run.enemy_hp or 0),
                                           float(current_effects["counterDamage"]))
    if is_v7 and correct and float(pet_answer.get("healAmount") or 0) > 0:
        pet_heal = min(max(0.0, float(run.max_hp or 0) - float(run.current_hp or 0)),
                       float(pet_answer["healAmount"]))
        run.current_hp = round(float(run.current_hp or 0) + pet_heal, 2)
        healing_amount = round(float(healing_amount) + pet_heal, 2)
    if not correct:
        run.lives_remaining = max(0, int(run.lives_remaining) - 1)
        if is_v3 and not is_v5:
            run.current_hp = max(0, round(float(run.current_hp or 0) - 20, 2))
    penalty = {"coinsSpent": 0, "hpFallback": False}
    if is_v3 and not correct and answer_phase == "initial" and weapon_id == "road-warden-sword":
        wrong_answer_index = db.query(FixedDungeonAttempt).filter_by(
            run_id=run.run_id, phase="initial", correct=False,
        ).count() + 1
        penalty = apply_warden_penalty(
            db, student, weapon_asset_id=run.weapon_asset_id, weapon_level=run.weapon_level,
            run_id=run.run_id, request_id=request_id,
            wrong_answer_index=wrong_answer_index, today=today,
        )
    if is_v3:
        run.last_raw_damage = float(damage_result.get("rawDamage", 0))
        run.last_damage = float(damage_result.get("damage", 0))
        run.last_armor_damage = float(damage_result.get("armorDamage", 0))
        run.last_health_damage = float(damage_result.get("healthDamage", 0))
        run.last_armor_overflow_wasted = float(damage_result.get("armorOverflowWasted", 0))
        gained = max(0.0, float(damage_result.get("chestEnergyGained", 0)))
        run.last_chest_energy_gained = gained
        run.chest_energy = min(60.0, round(float(run.chest_energy or 0) + gained, 2))
        run.chest_tier = (
            "advanced" if run.chest_energy >= 60 else
            "medium" if run.chest_energy >= 40 else
            "basic" if run.chest_energy >= 20 else "none"
        )
    else:
        run.last_raw_damage = float(damage_result["damage"])
        run.last_damage = float(damage_result["damage"])
        run.last_armor_damage = float(damage_result["armorDamage"])
        run.last_health_damage = float(damage_result["healthDamage"])
        run.last_armor_overflow_wasted = 0.0
        run.last_chest_energy_gained = 0.0
    run.enemy_armor = max(0, round(float(run.enemy_armor or 0) - damage_result["armorDamage"], 2))
    run.enemy_hp = max(0, round(float(run.enemy_hp) - damage_result["healthDamage"], 2))
    if is_v5 and counter_triggered:
        counter_damage_dealt = min(float(run.enemy_hp or 0), counter_damage_dealt)
        run.enemy_hp = max(0, round(float(run.enemy_hp or 0) - counter_damage_dealt, 2))
    if is_v7 and float(run.enemy_hp or 0) <= 0:
        defeat = resolve_v7_monster_defeat(
            v7_monster_runtime, v7_monster_runtime.get("skillState"),
            enemy_hp=float(run.enemy_hp or 0), max_hp=float(run.enemy_max_hp or 0),
            enemy_armor=float(run.enemy_armor or 0),
        )
        run.enemy_hp = float(defeat["enemyHp"])
        run.enemy_armor = float(defeat["enemyArmor"])
        v7_monster_runtime["skillState"] = defeat["skillState"]
        v7_state["monster"] = v7_monster_runtime
        skill_events.extend(defeat["events"])
    if answer_phase == "initial":
        run.next_question_offset += 1
        if not correct:
            if question_id not in wrong:
                wrong.append(question_id)
            if not is_v3:
                unused = _run_question_ids(run, "unused_question_ids_json")
                if unused:
                    assigned.append(unused.pop(0))
                run.unused_question_ids_json = json.dumps(unused)
        if is_v3 and run.current_hp <= 0:
            run.phase, run.status, run.outcome = "finished", "completed", "failure"
            run.failure_reason = "hp_exhausted"
        elif not is_v3 and run.lives_remaining <= 0:
            run.phase, run.status, run.outcome = "finished", "completed", "failure"
        elif run.enemy_hp <= 0:
            if wrong:
                run.phase = "review"
                if not is_v3:
                    run.enemy_hp = round(len(wrong) * float(run.effective_power), 2)
                    run.enemy_armor = 0
                pending = list(wrong)
                if is_v7:
                    v7_state["soulLayersRemaining"] = len(pending)
            else:
                run.phase, run.status, run.outcome = "finished", "completed", "perfect_clear"
        elif run.next_question_offset >= len(assigned):
            unused = _run_question_ids(run, "unused_question_ids_json")
            if unused:
                next_batch = unused[:int(run.question_batch_size or 20)] if is_v3 else unused[:1]
                assigned.extend(next_batch)
                unused = unused[len(next_batch):]
                if is_v3:
                    run.question_batch_index = max(0, int(run.question_batch_index or 0)) + 1
                run.unused_question_ids_json = json.dumps(unused)
            else:
                run.phase, run.status, run.outcome = "finished", "completed", "failure"
                run.failure_reason = "question_pool_exhausted" if is_v3 else ""
    else:
        if correct and pending and pending[0] == question_id:
            pending.pop(0)
            weapon_id, _ = _weapon_definition(run.weapon_asset_id)
            if is_v7:
                extra_layers = (1 + max(0, min(2, int(run.weapon_level or 0)))
                                if weapon_id == "wrong-answer-staff" else 0)
                extra_layers += max(0, int(pet_answer.get("soulLayers") or 0))
                removed = min(len(pending), extra_layers)
                if removed:
                    pending = pending[removed:]
                    if weapon_id == "wrong-answer-staff":
                        skill_events.append({
                            "skillId": "wrong-answer-staff", "displayName": "错题法杖",
                            "effectText": f"本次额外削减 {min(removed, 1 + max(0, min(2, int(run.weapon_level or 0))))} 层灵魂",
                            "actualValue": min(removed, 1 + max(0, min(2, int(run.weapon_level or 0)))),
                        })
                v7_state["soulLayersRemaining"] = len(pending)
                v7_state["soulDamage"] = max(0, int(v7_state.get("soulDamage") or 0)) + 1 + removed
            elif is_v3 and weapon_id == "wrong-answer-staff":
                extra_layers = 1 + max(0, min(2, int(run.weapon_level or 0)))
                while extra_layers:
                    try:
                        pending.pop(pending.index(question_id))
                    except ValueError:
                        break
                    extra_layers -= 1
        elif not correct and is_v3:
            pending.append(question_id)
        if not correct and not is_v3:
            source_id = item.get("sourceQuestionId") or item.get("source_question_id") or question_id
            sealed_errors = db.query(FixedDungeonAttempt).filter_by(
                run_id=run.run_id, question_id=int(source_id) if str(source_id).isdigit() else 0,
                phase="review", correct=False
            ).count() + 1
            if sealed_errors >= 3:
                run.lives_remaining = 0
        if is_v3 and run.current_hp <= 0:
            run.phase, run.status, run.outcome = "finished", "completed", "failure"
            run.failure_reason = "hp_exhausted"
        elif not is_v3 and run.lives_remaining <= 0:
            run.phase, run.status, run.outcome = "finished", "completed", "failure"
        elif not pending:
            run.phase, run.status, run.outcome = "finished", "completed", "normal_clear"

    run.assigned_question_ids_json = json.dumps(assigned)
    run.pending_review_ids_json = json.dumps(pending)
    run.wrong_question_ids_json = json.dumps(wrong)
    if is_v7:
        v7_state["answerCombo"] = max(0, int(v7_state.get("answerCombo") or 0)) + 1 if correct else 0
        if run.phase == "review":
            v7_state["soulLayersRemaining"] = len(pending)
        if action == "weapon_switch":
            v7_state["currentWeaponId"] = str(target_weapon_id)
            switch = v7_state.get("weaponSwitch") if isinstance(v7_state.get("weaponSwitch"), dict) else {}
            switch.update({"targetWeaponId": str(target_weapon_id), "status": "confirmed",
                           "confirmedAt": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")})
            v7_state["weaponSwitch"] = switch
        reward_state = _json_object(run.reward_json)
        reward_state["v7State"] = v7_state
        run.reward_json = json.dumps(reward_state, ensure_ascii=False)
    run.cloud_synced_at = None
    feedback = {
        "questionId": str(question_id),
        "correct": correct,
        "damage": damage,
        "criticalHit": critical_hit,
        "armorDamage": damage_result["armorDamage"],
        "healthDamage": damage_result["healthDamage"],
        "correctAnswer": (displayed_correct_answer(presentation, item.get("answer"))
                          if presentation is not None else str(item.get("answer") or "")),
        "explanation": (displayed_explanation(presentation, item.get("answer"), item.get("explanation"))
                        if presentation is not None else str(item.get("explanation") or "")),
        "answeredAt": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    if timed_out:
        feedback["timedOut"] = True
    if source_report_id is not None:
        feedback["serverReportedQuestion"] = True
        feedback["sourceReportId"] = source_report_id
    if presentation is not None:
        feedback.update({
            "questionPresentationVersion": QUESTION_PRESENTATION_VERSION,
            "questionInstanceId": presentation.question_instance_id,
        })
    combined_skill_events = weapon_skill_events(
        run.weapon_asset_id, weapon_state.get("triggered"),
        round(float(damage_result.get("damage") or 0), 2),
    ) + skill_events if is_v3 else list(skill_events)
    if is_v3:
        proceeds = None
        if correct and answer_phase == "initial" and weapon_id in {"fortune-sword", "fortune-staff"}:
            proceeds = award_weapon_skill_proceeds(
                db, student, weapon_id=weapon_id, weapon_level=int(run.weapon_level or 0),
                run_id=run.run_id, request_id=request_id,
                damage=float(damage_result["armorDamage"]) + float(damage_result["healthDamage"]),
                today=today,
            )
        feedback.update({
            "currentHp": round(float(run.current_hp or 0), 2),
            "maxHp": round(float(run.max_hp or 0), 2),
            "rawDamage": round(float(damage_result.get("rawDamage", 0)), 2),
            "damage": round(float(damage_result.get("damage", 0)), 2),
            "armorDamage": round(float(damage_result.get("armorDamage", 0)), 2),
            "healthDamage": round(float(damage_result.get("healthDamage", 0)), 2),
            "armorOverflowWasted": round(float(damage_result.get("armorOverflowWasted", 0)), 2),
            "chestEnergyGained": round(float(damage_result.get("chestEnergyGained", 0)), 2),
            "chestEnergy": round(float(run.chest_energy or 0), 2),
            "weaponSkillTriggered": list(weapon_state.get("triggered") or []),
            "skillEvents": combined_skill_events,
            "weaponDamageMultiplier": float(weapon_state.get("damageMultiplier") or 1),
            "coinsSpent": int(penalty.get("coinsSpent") or 0),
            "hpFallback": bool(penalty.get("hpFallback")),
            "skillResourceAward": proceeds,
        })
    if is_v5:
        feedback.update({
            "playerHit": player_hit,
            "counterTriggered": counter_triggered,
            "counterDamageDealt": round(counter_damage_dealt, 2),
            "healingAmount": round(healing_amount, 2),
            "correctAnswersTowardHealing": max(0, int(run.correct_answers_toward_healing or 0)),
            "currentHp": round(float(run.current_hp or 0), 2),
            "maxHp": round(float(run.max_hp or 0), 2),
            "shieldRemaining": round(float(run.shield_remaining or 0), 2),
            "dodgeChance": round(float(run.dodge_chance or 0), 2),
            "counterChance": round(float(run.counter_chance or 0), 2),
            "counterDamage": round(float(run.counter_damage or 0), 2),
            "healEveryCorrectCount": max(1, int(run.heal_every_correct_count or 5)),
            "healMaxHpRate": round(float(run.heal_max_hp_rate or 0), 2),
            "assetConfigRevision": max(0, int(run.asset_config_revision or 0)),
            "runStartAssetConfigRevision": max(0, int(run.run_start_asset_config_revision or 0)),
        })
    if is_v7:
        feedback.update({
            "answerCombo": max(0, int(v7_state.get("answerCombo") or 0)),
            "currentWeaponId": v7_state.get("currentWeaponId"),
            "soulLayersRemaining": max(0, int(v7_state.get("soulLayersRemaining") or 0)),
            "soulDamage": max(0, int(v7_state.get("soulDamage") or 0)),
            "skillEvents": list(combined_skill_events),
        })
    attempt = FixedDungeonAttempt(
        run_id=run.run_id,
        student_id=student.id,
        question_id=int(_stable_question_id(item, question_id)) if _stable_question_id(item, question_id).isdigit() else 0,
        phase=answer_phase,
        choice=source_answer[:500],
        display_choice=str(answer or "").strip().upper()[:20] if presentation else None,
        question_instance_id=presentation.question_instance_id if presentation else None,
        correct=correct,
        damage=damage,
        feedback_json=json.dumps(feedback, ensure_ascii=False),
        lives_after=int(run.lives_remaining),
        client_id=request_id,
        answered_at_ms=int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000),
    )
    db.add(attempt)
    db.flush()
    if run.status == "completed" and int(getattr(run, "contract_version", 2) or 2) >= 4:
        remaining_ms = _fixed_run_remaining_ms(run)
        if remaining_ms is not None:
            _save_fixed_run_timer(run, remaining_ms, running=False)
    reward = _finish_run(db, run, today) if run.status == "completed" else {}
    if is_v7:
        reward_data = _json_object(run.reward_json)
        reward_data["v7State"] = v7_state
        run.reward_json = json.dumps(reward_data, ensure_ascii=False)
        reward["v7State"] = v7_state
    db.flush()
    if run.status == "completed" and run.outcome in {"normal_clear", "perfect_clear"}:
        record_pet_run_progress(db, student.id, run.pet_asset_id, run.run_id)
        record_weapon_run_progress(db, student.id, run.weapon_asset_id, run.run_id)
    if run.status == "completed" and on_terminal:
        on_terminal(db, run, questions)
    if _experimental_caller_owns_transaction:
        db.flush()
    else:
        db.commit()
    result = {"contractVersion": max(2, int(getattr(run, "contract_version", 2) or 2)),
              "run": fixed_run_snapshot(run, fixture, db=db), "answer": feedback,
              "reward": reward, "idempotent": False,
              "snapshot": account_snapshot(db, student, today=today, commit=not _experimental_caller_owns_transaction)}
    if _experimental_caller_owns_transaction:
        _experimental_fixed_caller_transaction(db)
    return result


def get_fixed_run(db: Session, student: Student, run_id: str, fixture: dict) -> FixedDungeonRun:
    run = db.query(FixedDungeonRun).filter_by(run_id=run_id, student_id=student.id).first()
    if not run:
        raise PortalError("NOT_FOUND", "副本记录不存在", 404)
    return run


def expire_fixed_run(
    db: Session,
    student: Student,
    run: FixedDungeonRun,
    fixture: dict,
    *,
    today: str | None = None,
    on_terminal: Callable[[Session, FixedDungeonRun, dict[str, dict]], None] | None = None,
    _experimental_caller_owns_transaction: bool = False,
) -> dict:
    if type(_experimental_caller_owns_transaction) is not bool:
        raise TypeError('experimental transaction mode must be bool')
    if _experimental_caller_owns_transaction:
        _experimental_fixed_caller_transaction(db)
        if on_terminal is not None:
            raise RuntimeError('experimental fixed operation cannot call an unreviewed terminal callback')
    today = today or beijing_date()
    if run.student_id != student.id:
        raise PortalError("FORBIDDEN", "无权访问这次副本", 403)
    if run.status == "in_progress" and int(getattr(run, "contract_version", 2) or 2) >= 4:
        remaining_ms = _fixed_run_remaining_ms(run)
        if remaining_ms is not None and remaining_ms <= 0:
            _save_fixed_run_timer(run, 0, running=False)
            run.status = "completed"
            run.phase = "finished"
            run.outcome = "failure"
            run.failure_reason = "timeout"
            run.reward_json = json.dumps({
                "currency": "coins", "amount": 0, "credited": False,
                "resourceAwards": [],
                "components": {"remainingSecondsAtFinish": 0, "timeCoinBonus": 0},
            }, ensure_ascii=False)
            run.cloud_synced_at = None
            db.flush()
            if on_terminal:
                on_terminal(db, run, _question_map(fixture))
            if _experimental_caller_owns_transaction:
                db.flush()
            else:
                db.commit()
        elif int(getattr(run, "contract_version", 2) or 2) >= 7:
            question_started = run.updated_at or run.created_at
            now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
            if question_started is not None and question_started.tzinfo is not None:
                question_started = question_started.astimezone(dt.timezone.utc).replace(tzinfo=None)
            elapsed = max(0.0, (now - question_started).total_seconds()) if question_started else 0.0
            if elapsed > 120.0:
                assigned = _run_question_ids(run, "assigned_question_ids_json")
                pending = _run_question_ids(run, "pending_review_ids_json")
                if run.phase == "review":
                    question_id = pending[0] if pending else None
                else:
                    offset = max(0, int(run.next_question_offset or 0))
                    question_id = assigned[offset] if offset < len(assigned) else None
                question_map = _question_map(fixture)
                item = question_map.get(str(question_id)) if question_id is not None else None
                if item is not None and question_id is not None:
                    try:
                        presentation_version = int(getattr(run, "question_presentation_version", 0) or 0)
                    except (TypeError, ValueError, OverflowError):
                        raise PortalError("INVALID_STATE", "当前题目展示版本不受支持", 409)
                    if presentation_version not in (0, QUESTION_PRESENTATION_VERSION):
                        raise PortalError("INVALID_STATE", "当前题目展示版本不受支持", 409)
                    question_type = str(item.get("question_type") or "")
                    shuffle_choice = (presentation_version == QUESTION_PRESENTATION_VERSION and not question_type
                                      and str(item.get("type") or "single_choice") == "single_choice")
                    if question_type == "single_choice" or shuffle_choice:
                        options = item.get("options") if isinstance(item.get("options"), list) else []
                        option_count = max(2, min(4, len(options) or 4))
                        candidates = ["ABCD"[index] for index in range(option_count)
                                      if not _matches_answer(item, "ABCD"[index])]
                        seed_text = f"fixed-question-timeout:{run.run_id}:{run.phase}:{question_id}"
                        digest = hashlib.sha256(seed_text.encode("utf-8")).digest()
                        wrong_answer = candidates[int.from_bytes(digest[:4], "big") % len(candidates)]
                    else:
                        wrong_answer = "__server_timeout_wrong__"
                        while _matches_answer(item, wrong_answer):
                            wrong_answer += "_"
                    question_instance_id = ""
                    if presentation_version == QUESTION_PRESENTATION_VERSION:
                        # Do not call fixed_run_snapshot here: it may create a presentation
                        # and flush the session (including a dirty run and its updated_at).
                        # A timeout must use the instance already shown, never invent one.
                        from mathbank.question_presentation import is_shuffle_eligible, _question_material

                        stable_id = source_question_id(item, question_id)
                        # The presentation content digest excludes the answer.
                        # Compare all scored material against the run's frozen pool,
                        # even when a changed item is no longer shuffle-eligible.
                        frozen_item = _question_map({"questions": _json_list(run.question_pool_json)}).get(str(question_id))
                        if (not isinstance(frozen_item, dict)
                                or source_question_id(frozen_item, question_id) != stable_id
                                or _question_material(frozen_item)[0] != _question_material(item)[0]
                                or any(frozen_item.get(key) != item.get(key) for key in
                                       ("answer", "question_type", "type", "image_paths", "imagePaths", "imageAssets"))):
                            raise PortalError("INVALID_STATE", "副本题目与冻结题池不一致", 409)
                        with db.no_autoflush:
                            occurrence = 1
                            if run.phase == "review":
                                stable_numeric_id = int(stable_id) if stable_id.isdigit() else 0
                                occurrence += db.query(FixedDungeonAttempt).filter_by(
                                    run_id=run.run_id, question_id=stable_numeric_id, phase="review",
                                ).count()
                            instances = db.query(GameQuestionPresentation).filter_by(
                                run_id=run.run_id, question_id=stable_id,
                                phase=run.phase, occurrence=occurrence,
                            ).all()
                        eligible = is_shuffle_eligible(item)
                        if instances and not eligible:
                            raise PortalError("INVALID_STATE", "当前题目展示内容已变化", 409)
                        if eligible:
                            if len(instances) != 1:
                                raise PortalError("INVALID_STATE", "当前题目展示实例缺失或不唯一", 409)
                            presentation = instances[0]
                            content_version, _ = _question_material(item)
                            if (presentation.student_id != student.id or presentation.run_type != "dungeon"
                                    or presentation.source_key != stable_id
                                    or presentation.content_version != content_version
                                    or not isinstance(presentation.question_instance_id, str)
                                    or not presentation.question_instance_id.strip()
                                    or presentation.question_instance_id != presentation.question_instance_id.strip()):
                                raise PortalError("INVALID_STATE", "当前题目展示实例无效", 409)
                            try:
                                order = json.loads(presentation.display_order_json)
                            except (TypeError, ValueError):
                                raise PortalError("INVALID_STATE", "当前题目展示顺序无效", 409)
                            if (not isinstance(order, list) or len(order) != 4
                                    or any(type(index) is not int for index in order)
                                    or set(order) != {0, 1, 2, 3}):
                                raise PortalError("INVALID_STATE", "当前题目展示顺序无效", 409)
                            if wrong_answer not in ("A", "B", "C", "D"):
                                raise PortalError("INVALID_STATE", "无法安全确定超时错误选项", 409)
                            wrong_answer = "ABCD"[order.index("ABCD".index(wrong_answer))]
                            question_instance_id = presentation.question_instance_id
                    matching_attempts = 0
                    for prior in db.query(FixedDungeonAttempt).filter_by(
                        run_id=run.run_id, phase=run.phase,
                    ).all():
                        if str(_json_object(prior.feedback_json).get("questionId") or "") == str(question_id):
                            matching_attempts += 1
                    client_request_id = "timeout:" + hashlib.sha256(
                        f"{run.run_id}:{run.phase}:{question_id}:{matching_attempts}".encode("utf-8")
                    ).hexdigest()[:48]
                    v7_state = _json_object(run.reward_json).get("v7State", {})
                    switch = v7_state.get("weaponSwitch") if isinstance(v7_state, dict) else None
                    switch = switch if isinstance(switch, dict) and switch.get("status") == "pending" else {}
                    result = answer_fixed_run(
                        db, student, run, fixture, question_id=str(question_id),
                        answer=wrong_answer, request_id=client_request_id,
                        question_instance_id=question_instance_id,
                        action=("weapon_switch" if switch else ""),
                        target_weapon_id=str(switch.get("targetWeaponId") or ""),
                        timed_out=True, today=today, on_terminal=on_terminal,
                        _experimental_caller_owns_transaction=_experimental_caller_owns_transaction,
                    )
                    result["timedOut"] = True
                    return result
    result = {
        "contractVersion": max(2, int(getattr(run, "contract_version", 2) or 2)),
        "run": fixed_run_snapshot(run, fixture, db=db),
        "reward": _json_object(run.reward_json) if run.status == "completed" else {},
        "idempotent": run.status == "completed",
        "snapshot": account_snapshot(db, student, today=today, commit=not _experimental_caller_owns_transaction),
    }
    if _experimental_caller_owns_transaction:
        _experimental_fixed_caller_transaction(db)
    return result


def pause_fixed_run(db: Session, student: Student, run: FixedDungeonRun, fixture: dict, *,
                    on_terminal: Callable[[Session, FixedDungeonRun, dict[str, dict]], None] | None = None) -> dict:
    if run.student_id != student.id or run.status != "in_progress":
        raise PortalError("INVALID_STATE", "当前副本不能暂停")
    if int(getattr(run, "contract_version", 2) or 2) >= 4:
        remaining_ms = _fixed_run_remaining_ms(run)
        if remaining_ms is not None and remaining_ms <= 0:
            return expire_fixed_run(db, student, run, fixture, on_terminal=on_terminal)
        if remaining_ms is not None:
            _save_fixed_run_timer(run, remaining_ms, running=False)
    run.status = "paused"
    run.cloud_synced_at = None
    db.commit()
    return {"contractVersion": max(2, int(getattr(run, "contract_version", 2) or 2)),
            "run": fixed_run_snapshot(run, fixture, db=db),
            "snapshot": account_snapshot(db, student, today=run.started_date or None)}


def resume_fixed_run(db: Session, student: Student, run: FixedDungeonRun, fixture: dict) -> dict:
    if run.student_id != student.id or run.status != "paused":
        raise PortalError("INVALID_STATE", "当前副本不能继续")
    if int(getattr(run, "contract_version", 2) or 2) >= 4:
        remaining_ms = _fixed_run_remaining_ms(run)
        if remaining_ms is not None and remaining_ms <= 0:
            return expire_fixed_run(db, student, run, fixture)
        if remaining_ms is not None:
            _save_fixed_run_timer(run, remaining_ms, running=True)
    run.status = "in_progress"
    run.cloud_synced_at = None
    db.commit()
    return {"contractVersion": max(2, int(getattr(run, "contract_version", 2) or 2)),
            "run": fixed_run_snapshot(run, fixture, db=db),
            "snapshot": account_snapshot(db, student, today=run.started_date or None)}


def abandon_fixed_run(
    db: Session,
    student: Student,
    run: FixedDungeonRun,
    fixture: dict,
    *,
    today: str | None = None,
    on_terminal: Callable[[Session, FixedDungeonRun, dict[str, dict]], None] | None = None,
) -> dict:
    if run.student_id != student.id or run.status != "paused":
        raise PortalError("INVALID_STATE", "请先暂停副本，再放弃挑战")
    run.status = "completed"
    run.phase = "finished"
    run.outcome = "abandoned"
    run.enemy_hp = max(0, int(run.enemy_hp))
    run.reward_json = json.dumps({"currency": "coins", "amount": 0, "credited": False}, ensure_ascii=False)
    run.cloud_synced_at = None
    db.flush()
    if on_terminal:
        on_terminal(db, run, _question_map(fixture))
    db.commit()
    return {"contractVersion": max(2, int(getattr(run, "contract_version", 2) or 2)),
            "run": fixed_run_snapshot(run, fixture, db=db), "snapshot": account_snapshot(db, student, today=today)}
