"""Shared monster definitions and combat rules for Module Five."""

from __future__ import annotations

import hashlib
import random
from collections.abc import Mapping
from datetime import date, datetime
from zoneinfo import ZoneInfo


MONSTERS = {
    "guardian": {
        "monsterId": "guardian",
        "name": "守路人",
        "armorType": "heavy",
        "spriteId": "guardian",
    },
    "slime-king": {
        "monsterId": "slime-king",
        "name": "史莱姆之王",
        "armorType": "magic_shield",
        "spriteId": "slime",
    },
    "bat-monster": {
        "monsterId": "bat-monster",
        "name": "蝙蝠怪",
        "armorType": "light",
        "spriteId": "bat",
    },
}

ARMOR_TYPES = {
    "heavy": {"name": "重甲", "color": "#5B6573", "damageType": "blunt"},
    "magic_shield": {"name": "魔法盾", "color": "#7547B8", "damageType": "magic"},
    "light": {"name": "轻甲", "color": "#F4F6F8", "damageType": "blade"},
}

WEAPON_DAMAGE_TYPES = {
    "blade": "利刃伤害",
    "magic": "魔法伤害",
    "blunt": "钝器伤害",
}

MATCHUP_FORMULA_WEAPON_POWER = 1
MATCHUP_FORMULA_EFFECTIVE_POWER = 2
MATCHUP_FORMULA_V3 = 3

V3_MATCHUP_MULTIPLIERS = {
    ("blade", "light"): 1.5,
    ("blade", "heavy"): 0.5,
    ("blunt", "heavy"): 1.5,
    ("blunt", "magic_shield"): 0.5,
    ("magic", "magic_shield"): 1.5,
    ("magic", "light"): 0.5,
}

DUNGEON_MONSTERS = {
    "irrational-one": "guardian",
    "irrational-two": "guardian",
    "irrational-three": "guardian",
    "real-numbers": "guardian",
    "youlishujiajian": "slime-king",
    "youlishuchengchu": "slime-king",
    "youlishuchengfang": "bat-monster",
    "youlishuhunhe": "bat-monster",
    "yiyuanercifangchenggainian-jiandan": "guardian",
    "yiyuanercifangchenggainian-zhongdeng": "guardian",
    "u76f4-u63a5-u5f00-u5e73-fang-u6cd5-yu-u914d-fang-u6cd5": "slime-king",
    "u56e0-u5f0f-u5206-u89e3-u6cd5-u89e3-one-u5143-two-u6b21-fang-u7a0b": "slime-king",
    "one-u5143-two-u6b21-fang-u7a0b-u6839-de-u5224-u522b-u5f0f": "bat-monster",
    "u516c-u5f0f-u6cd5-yu-u6362-u5143-u6cd5-u89e3-one-u5143-two-u6b21-fang-u7a0b": "bat-monster",
    "one-u5143-two-u6b21-fang-u7a0b-u6839-yu-u7cfb-shu-de-guan-u7cfb": "bat-monster",
    "two-u6b21-u6839-u5f0f-de-u5316-u7b80": "guardian",
    "two-u6b21-u6839-u5f0f-u6982-u5ff5": "guardian",
    "two-u6b21-u6839-u5f0f-de-u6027-zhi-one": "slime-king",
    "two-u6b21-u6839-u5f0f-de-jia-jian-v2": "slime-king",
    "two-u6b21-u6839-u5f0f-de-jia-jian-v1": "bat-monster",
    "u6700-u7b80-two-u6b21-u6839-u5f0f": "bat-monster",
    "two-u6b21-u6839-u5f0f-de-cheng-chu": "bat-monster",
}

DAILY_MONSTER_ORDER = ("guardian", "slime-king", "bat-monster")
V7_DAILY_MONSTER_SERIES = {
    "dragon": (
        ("young-dragon", "幼龙", "light", []),
        ("fire-dragon", "火龙", "heavy", [{"skillId": "rage", "displayName": "狂暴", "effectText": "生命值低于 30% 时攻击提升至 40"}]),
        ("frost-dragon", "冰霜巨龙", "magic_shield", [
            {"skillId": "deadly-strike", "displayName": "致命一击", "effectText": "答错或超时造成 40 点基础伤害"},
            {"skillId": "time-pressure", "displayName": "时间压力", "effectText": "120 秒内未答题按错误处理"},
        ]),
    ),
    "human": (
        ("apprentice", "学徒", "light", []),
        ("swordsman", "剑士", "heavy", [{"skillId": "start-shield", "displayName": "开局护盾", "effectText": "开局获得 20 点护盾"}]),
        ("general", "将军", "heavy", [
            {"skillId": "damage-reduction", "displayName": "坚守", "effectText": "受到伤害减少 20%"},
            {"skillId": "armor-switch", "displayName": "护甲切换", "effectText": "战斗中切换护甲类型一次"},
        ]),
    ),
    "beast": (
        ("bat-monster", "蝙蝠怪", "light", []),
        ("werewolf", "狼人", "heavy", [{"skillId": "consecutive-error", "displayName": "连击惩罚", "effectText": "连续答错造成双倍伤害"}]),
        ("griffin", "狮鹫", "light", [
            {"skillId": "time-pressure", "displayName": "时间压力", "effectText": "120 秒内未答题按错误处理"},
            {"skillId": "consecutive-error", "displayName": "连击惩罚", "effectText": "连续答错造成双倍伤害"},
        ]),
    ),
    "slime": (
        ("small-slime", "小史莱姆", "magic_shield", []),
        ("venom-slime", "毒液史莱姆", "magic_shield", [{"skillId": "dodge", "chance": 0.2, "displayName": "闪避", "effectText": "有 20% 概率闪避攻击"}]),
        ("slime-king", "史莱姆之王", "magic_shield", [
            {"skillId": "dodge", "chance": 0.3, "displayName": "闪避", "effectText": "有 30% 概率闪避攻击"},
            {"skillId": "start-shield", "displayName": "开局护盾", "effectText": "开局获得 20 点护盾"},
        ]),
    ),
    "elf": (
        ("young-elf", "小精灵", "light", []),
        ("healing-elf", "治愈精灵", "magic_shield", [{"skillId": "post-error-heal", "rate": 0.05, "displayName": "治愈", "effectText": "答错后恢复最大生命值的 5%"}]),
        ("elf-queen", "精灵女王", "magic_shield", [{"skillId": "post-error-heal", "rate": 0.08, "displayName": "治愈", "effectText": "答错后恢复最大生命值的 8%"}]),
    ),
    "undead": (
        ("skeleton", "骷髅兵", "heavy", []),
        ("ghost", "幽灵", "light", [{"skillId": "revive", "count": 1, "displayName": "原地复活", "effectText": "死亡时复活一次且不恢复护甲"}]),
        ("necromancer", "死灵法师", "magic_shield", [
            {"skillId": "revive", "count": 1, "displayName": "原地复活", "effectText": "死亡时复活一次且不恢复护甲"},
            {"skillId": "death-prevention", "count": 1, "displayName": "免死", "effectText": "抵挡一次致命伤害"},
        ]),
    ),
}
V7_TIER_DURABILITY = {"normal": (50, 50), "elite": (75, 75), "boss": (100, 100)}
V7_MONSTER_RACES = ("dragon", "human", "beast", "slime", "elf", "undead")
RANDOM_EQUAL_MONSTER_DUNGEONS = {
    "u5341-u5b57-u76f8-cheng-u5206-u89e3-u56e0-u5f0f",
    "u5df2-u77e5-u56e0-u5f0f-u5206-u89e3-u7ed3-u679c-u6c42-u53c2-shu",
    "u5224-u65ad-u662f-u5426-u662f-u56e0-u5f0f-u5206-u89e3",
    "u63d0-u516c-u56e0-u5f0f-u6cd5-u5206-u89e3-u56e0-u5f0f",
    "u5e73-fang-u5dee-u516c-u5f0f-u5206-u89e3-u56e0-u5f0f",
    "u5b8c-u5168-u5e73-fang-u516c-u5f0f-u5206-u89e3-u56e0-u5f0f",
    "u7efc-he-u63d0-u516c-u56e0-u5f0f-u548c-u516c-u5f0f-u6cd5-u5206-u89e3-u56e0-u5f0" ,
    "u7b80-u5355-two-u6b21-u51fd-shu-u56fe-u50cf",
    "one-u822c-two-u6b21-u51fd-shu-u56fe-u50cf",
    "two-u6b21-u51fd-shu-u56fe-u50cf-yu-u7cfb-shu-guan-u7cfb",
    "two-u6b21-u51fd-shu-de-u5bf9-u79f0",
    "two-u6b21-u51fd-shu-u6c42-u6700-u503c",
    "u5f85-u5b9a-u7cfb-shu-u6cd5-u6c42-two-u6b21-u51fd-shu",
    "two-u6b21-u51fd-shu-de-u5e73-u79fb",
    "two-u6b21-u51fd-shu-yu-one-u5143-two-u6b21-fang-u7a0b",
    "two-u6b21-u51fd-shu-yu-shi-u9645-u95ee-ti",
}


def monster_by_id(monster_id: object) -> dict:
    value = MONSTERS.get(str(monster_id or ""), MONSTERS["guardian"])
    return {**value, "armor": dict(ARMOR_TYPES[value["armorType"]])}


def monster_for_dungeon(dungeon_id: object, *, seed: object = None) -> dict:
    """Return a configured monster or a run-frozen equal choice."""
    dungeon_value = str(dungeon_id or "")
    if dungeon_value in RANDOM_EQUAL_MONSTER_DUNGEONS:
        seed_value = str(seed or "catalog-preview")
        digest = hashlib.sha256(
            f"module-five-dungeon-monster-v1:{dungeon_value}:{seed_value}".encode("utf-8")
        ).digest()
        monster_id = DAILY_MONSTER_ORDER[int.from_bytes(digest[:8], "big") % len(DAILY_MONSTER_ORDER)]
        return monster_by_id(monster_id)
    return monster_by_id(DUNGEON_MONSTERS.get(dungeon_value, "guardian"))


def daily_monster_for_date(day: str | date | None = None) -> dict:
    day_value = day.isoformat() if isinstance(day, date) else str(
        day or datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    )[:10]
    digest = hashlib.sha256(f"module-five-daily-monster-v2:{day_value}".encode("ascii")).digest()
    monster_id = DAILY_MONSTER_ORDER[int.from_bytes(digest[:8], "big") % len(DAILY_MONSTER_ORDER)]
    return {**monster_by_id(monster_id), "dailyDate": day_value}


def daily_monster_series_for_date(day: str | date | None = None) -> dict:
    """Freeze one uniformly selected monster family and its three daily tiers."""
    day_value = day.isoformat() if isinstance(day, date) else str(
        day or datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    )[:10]
    races = tuple(V7_DAILY_MONSTER_SERIES)
    digest = hashlib.sha256(f"module-five-daily-monster-series-v7:{day_value}".encode("ascii")).digest()
    race = races[int.from_bytes(digest[:8], "big") % len(races)]
    tiers = ("normal", "elite", "boss")
    series = {}
    for tier, (monster_id, name, armor_type, skills) in zip(tiers, V7_DAILY_MONSTER_SERIES[race]):
        hp, armor = V7_TIER_DURABILITY[tier]
        series[tier] = {
            "monsterId": monster_id, "name": name, "race": race, "tier": tier,
            "attackPower": 20, "skills": skills, "armorType": armor_type,
            "armorTypes": [armor_type], "shieldOnStart": 20 if any(
                skill["skillId"] == "start-shield" for skill in skills
            ) else 0,
            "reviveCount": max((int(skill.get("count", 0)) for skill in skills
                                 if skill["skillId"] == "revive"), default=0),
            "skillState": {}, "enemyMaxHp": hp, "enemyMaxArmor": armor,
            "armor": dict(ARMOR_TYPES[armor_type]), "spriteId": monster_id,
        }
    return {"dailyDate": day_value, "race": race, "seriesId": f"daily-v7-{day_value}-{race}",
            "monsterAssignmentVersion": 1, "series": series}


def v7_monster_for_race(race: object, tier: str) -> dict:
    """Return the frozen v7 monster profile for a configured race and tier."""
    race_value = str(race or "")
    if race_value not in V7_DAILY_MONSTER_SERIES:
        race_value = "human"
    tier_value = {"basic": "normal", "medium": "elite", "advanced": "boss"}.get(str(tier), str(tier))
    if tier_value not in V7_TIER_DURABILITY:
        tier_value = "normal"
    row_index = {"normal": 0, "elite": 1, "boss": 2}[tier_value]
    monster_id_value, name, armor_type, skills = V7_DAILY_MONSTER_SERIES[race_value][row_index]
    hp, armor = V7_TIER_DURABILITY[tier_value]
    armor_types = [armor_type]
    if "armor-switch" in {item["skillId"] for item in skills}:
        armor_types = [armor_type, "magic_shield" if armor_type != "magic_shield" else "light"]
    return {
        "monsterId": monster_id_value, "name": name, "race": race_value, "tier": tier_value,
        "attackPower": 20, "skills": [dict(item) for item in skills],
        "armorType": armor_type, "armorTypes": armor_types,
        "shieldOnStart": 20 if any(item["skillId"] == "start-shield" for item in skills) else 0,
        "reviveCount": 1 if any(item["skillId"] == "revive" for item in skills) else 0,
        "skillState": ({"shieldRemaining": 20.0, "shieldInitialized": True}
                       if any(item["skillId"] == "start-shield" for item in skills) else {}),
        "enemyMaxHp": hp, "enemyMaxArmor": armor, "spriteId": monster_id_value,
        "armor": dict(ARMOR_TYPES[armor_type]),
    }


def v7_monster_for_dungeon(monster_id: object, tier: str, *, seed: object = None) -> dict:
    """Upgrade a legacy fixed-stage monster id to its v7 family/tier profile."""
    base_id = str(monster_id or "")
    race_by_id = {"guardian": "human", "slime-king": "slime", "bat-monster": "beast"}
    race = race_by_id.get(base_id)
    if race is None:
        digest = hashlib.sha256(f"module-five-monster-v7:{base_id}:{seed or ''}".encode()).digest()
        race = V7_MONSTER_RACES[int.from_bytes(digest[:8], "big") % len(V7_MONSTER_RACES)]
    return v7_monster_for_race(race, tier)


def split_durability(total: object) -> tuple[float, float]:
    try:
        value = max(0.0, float(total))
    except (TypeError, ValueError, OverflowError):
        value = 0.0
    health = round(value / 2, 2)
    return health, round(value - health, 2)


def resolve_damage(
    effective_power: object,
    weapon_power: object,
    weapon_damage_type: object,
    armor_type: object,
    armor_remaining: object,
    *,
    matchup_formula_version: object = MATCHUP_FORMULA_WEAPON_POWER,
) -> dict[str, float]:
    """Resolve frozen attack power, armor matchup, and non-spilling bar damage."""
    def number(value: object) -> float:
        try:
            return max(0.0, float(value))
        except (TypeError, ValueError, OverflowError):
            return 0.0

    attack = number(effective_power)
    weapon = min(attack, number(weapon_power))
    armor = number(armor_remaining)
    if armor > 0:
        matched = ARMOR_TYPES.get(str(armor_type or ""), {}).get("damageType") == str(weapon_damage_type or "")
        try:
            formula_version = max(1, int(matchup_formula_version or MATCHUP_FORMULA_WEAPON_POWER))
        except (TypeError, ValueError, OverflowError):
            formula_version = MATCHUP_FORMULA_WEAPON_POWER
        if formula_version >= MATCHUP_FORMULA_V3:
            multiplier = V3_MATCHUP_MULTIPLIERS.get((str(weapon_damage_type or ""), str(armor_type or "")), 1.0)
            raw = round(attack * multiplier, 2)
        elif matched and formula_version >= MATCHUP_FORMULA_EFFECTIVE_POWER:
            raw = round(attack * 1.5, 2)
        elif matched:
            raw = round(attack - weapon + weapon * 1.5, 2)
        else:
            raw = attack
        armor_damage = min(armor, raw)
        health_damage = 0.0
    else:
        raw = attack
        armor_damage = 0.0
        health_damage = raw
    return {
        # Report the generated hit, while the two component fields report
        # actual bar changes. Excess armor damage never carries into health.
        "damage": round(raw, 2),
        "armorDamage": round(armor_damage, 2),
        "healthDamage": round(health_damage, 2),
    }


PET_RARITY_SKILLS = {
    "dragon": {"ordinary": ("", 0), "advanced": ("dragon-combo-5", .10),
               "rare": ("dragon-combo-4", .20), "legendary": ("dragon-combo-3", .30)},
    "human": {"ordinary": ("", 0), "advanced": ("damage-reduction-10", .10),
              "rare": ("start-shield-20", 20), "legendary": ("guardian-king", 1)},
    "beast": {"ordinary": ("", 0), "advanced": ("cat-combo-3-10", .10),
              "rare": ("cat-combo-3-20", .20), "legendary": ("cat-combo-2-30", .30)},
    "slime": {"ordinary": ("", 0), "advanced": ("wrong-dodge-20", .20),
              "rare": ("wrong-dodge-30", .30), "legendary": ("wrong-dodge-40", .40)},
    "elf": {"ordinary": ("", 0), "advanced": ("heal-every-5-10", .10),
            "rare": ("heal-every-5-15", .15), "legendary": ("heal-every-5-20", .20)},
    "undead": {"ordinary": ("", 0), "advanced": ("soul-extra-1", 1),
               "rare": ("death-prevention-1", 1), "legendary": ("soul-extra-2-death-prevention-2", 2)},
}

PET_ASSET_IDENTITIES = {
    "young-dragon": ("dragon", "ordinary"), "fire-dragon": ("dragon", "advanced"),
    "frost-dragon": ("dragon", "rare"), "dragon-king": ("dragon", "legendary"),
    "apprentice": ("human", "ordinary"), "swordsman": ("human", "advanced"),
    "knight": ("human", "rare"), "king": ("human", "legendary"),
    "stray-cat": ("beast", "ordinary"), "shadow-cat": ("beast", "advanced"),
    "spirit-cat": ("beast", "rare"), "nine-tail-fox": ("beast", "legendary"),
    "small-slime": ("slime", "ordinary"), "venom-slime": ("slime", "advanced"),
    "clone-slime": ("slime", "rare"), "slime-king-pet": ("slime", "legendary"),
    "young-elf": ("elf", "ordinary"), "healing-elf": ("elf", "advanced"),
    "wisdom-elf": ("elf", "rare"), "life-elf": ("elf", "legendary"),
    "skeleton": ("undead", "ordinary"), "ghost": ("undead", "advanced"),
    "necromancer": ("undead", "rare"), "undead-dragon-king": ("undead", "legendary"),
}


def v7_pet_profile(asset_id: object, *, race: object = None, rarity: object = None,
                   skill_id: object = None) -> dict:
    """Resolve a frozen, server-owned pet combat profile."""
    key = str(asset_id or "").strip().lower()
    inferred_race, inferred_rarity = PET_ASSET_IDENTITIES.get(key, ("", ""))
    race_value = str(race or inferred_race).lower()
    rarity_value = str(rarity or inferred_rarity).lower()
    row = PET_RARITY_SKILLS.get(race_value, {}).get(rarity_value)
    if row is None:
        return {"assetId": key, "race": "", "rarity": "", "skillId": "", "skillState": {}}
    skill_key = str(skill_id or row[0])
    state = {}
    if race_value == "human" and rarity_value in {"rare", "legendary"}:
        state["shieldRemaining"] = 20.0
    charges = (2 if race_value == "undead" and rarity_value == "legendary" else
               1 if ((race_value == "undead" and rarity_value == "rare") or
                     (race_value == "human" and rarity_value == "legendary")) else 0)
    return {"assetId": key, "race": race_value, "rarity": rarity_value,
            "skillId": skill_key, "skillState": state,
            "deathPreventionLimit": charges, "deathPreventionUsed": 0}


def v7_pet_monster_multiplier(pet: Mapping | None, monster: Mapping | None) -> float:
    """Return the pet race matchup multiplier for final attack damage."""
    pet_race = str(pet.get("race") or "") if isinstance(pet, Mapping) else ""
    monster_race = str(monster.get("race") or "") if isinstance(monster, Mapping) else ""
    chain = ("dragon", "human", "beast", "slime", "elf", "undead")
    if pet_race not in chain or monster_race not in chain:
        return 1.0
    pet_index, monster_index = chain.index(pet_race), chain.index(monster_race)
    if (pet_index + 1) % len(chain) == monster_index:
        return 1.5
    if (monster_index + 1) % len(chain) == pet_index:
        return 0.5
    return 1.0


def resolve_v7_pet_answer(pet: Mapping | None, skill_state: Mapping | None, *,
                          answer_combo: int, correct: bool, phase: str,
                          current_hp: float = 0, max_hp: float = 0) -> dict:
    """Resolve pet attack, recovery, and soul effects; counters are pet-owned."""
    value = pet if isinstance(pet, Mapping) else {}
    state = dict(skill_state) if isinstance(skill_state, Mapping) else {}
    skill_id = str(value.get("skillId") or "")
    race = str(value.get("race") or "")
    rarity = str(value.get("rarity") or "")
    pet_skill = PET_RARITY_SKILLS.get(race, {}).get(rarity)
    match = (race, rarity, pet_skill[1]) if pet_skill else None
    result = {"skillState": state, "damageMultiplier": 1.0, "healRate": 0.0,
              "healAmount": 0.0, "soulLayers": 0, "events": []}
    if match is None:
        return result
    race, rarity, spec = match
    events = result["events"]
    if correct:
        if race == "dragon" and phase == "initial":
            pending_multiplier = max(1.0, float(state.get("nextAttackMultiplier") or 1))
            if pending_multiplier > 1:
                result["damageMultiplier"] *= pending_multiplier
                state["nextAttackMultiplier"] = 1.0
                events.append({"skillId": skill_id, "displayName": "龙族蓄势",
                               "effectText": f"本次攻击伤害提升 {round((pending_multiplier - 1) * 100)}%",
                               "actualValue": pending_multiplier})
        if race in {"dragon", "beast"}:
            count = max(0, int(state.get("correctCombo") or 0)) + 1
            state["correctCombo"] = count
            if race == "dragon":
                threshold = {"advanced": 5, "rare": 4, "legendary": 3}[rarity]
                if count == threshold:
                    state["nextAttackMultiplier"] = 1 + float(spec)
                    events.append({"skillId": skill_id, "displayName": "龙族蓄势",
                                   "effectText": f"连答 {threshold} 题，下次攻击伤害 +{int(spec*100)}%",
                                   "actualValue": int(spec*100)})
            else:
                threshold = 2 if rarity == "legendary" else 3
                if phase == "initial" and count >= threshold and count % threshold == 0:
                    result["damageMultiplier"] *= 1 + float(spec)
                    events.append({"skillId": skill_id, "displayName": "猫族连击",
                                   "effectText": f"连击伤害 +{int(spec*100)}%",
                                   "actualValue": int(spec*100)})
        elif race == "elf":
            count = max(0, int(state.get("correctCount") or 0)) + 1
            if count >= 5:
                count = 0
                result["healRate"] = float(spec)
                result["healAmount"] = min(
                    max(0.0, float(max_hp or 0) - float(current_hp or 0)),
                    round(max(0.0, float(max_hp or 0)) * float(spec), 2),
                )
                events.append({"skillId": skill_id, "displayName": "精灵恢复",
                               "effectText": f"恢复最大生命值的 {int(spec*100)}%",
                               "actualValue": result["healAmount"]})
            state["correctCount"] = count
        elif race == "undead" and phase == "review":
            result["soulLayers"] = int(spec) if rarity in {"advanced", "legendary"} else 0
            if result["soulLayers"]:
                events.append({"skillId": skill_id, "displayName": "亡灵蚀魂",
                               "effectText": f"额外削减 {result['soulLayers']} 层灵魂",
                               "actualValue": result["soulLayers"]})
    else:
        state["correctCombo"] = 0
        state["nextAttackMultiplier"] = 1.0
    result["skillState"] = state
    return result


def resolve_v7_monster_answer(monster: Mapping | None, skill_state: Mapping | None, *,
                              correct: bool, phase: str, enemy_hp: float, max_hp: float,
                              enemy_armor: float, damage_result: Mapping | None = None) -> dict:
    """Resolve deterministic monster effects plus server-side chance rolls."""
    value = monster if isinstance(monster, Mapping) else {}
    state = dict(skill_state) if isinstance(skill_state, Mapping) else {}
    skills = value.get("skills") if isinstance(value.get("skills"), list) else []
    ids = {str(item.get("skillId")) for item in skills if isinstance(item, Mapping)}
    events = []
    hit = dict(damage_result) if isinstance(damage_result, Mapping) else {}
    hp, armor = max(0.0, float(enemy_hp or 0)), max(0.0, float(enemy_armor or 0))
    attack = float(value.get("attackPower") or 20)
    if "rage" in ids and max_hp > 0 and hp / max_hp <= .30:
        attack = 40.0
        if not state.get("rageNotified"):
            events.append({"skillId": "rage", "displayName": "狂暴",
                           "effectText": "怪物进入狂暴，攻击提升至 40", "actualValue": 40})
            state["rageNotified"] = True
    if not correct:
        if "deadly-strike" in ids:
            attack = max(attack, 40.0)
            events.append({"skillId": "deadly-strike", "displayName": "致命一击",
                           "effectText": "错误回答受到 40 点攻击", "actualValue": 40})
        if "consecutive-error" in ids:
            state["errorStreak"] = max(0, int(state.get("errorStreak") or 0)) + 1
            if state["errorStreak"] >= 2:
                attack *= 2
                events.append({"skillId": "consecutive-error", "displayName": "连续惩罚",
                               "effectText": "连续错误，怪物攻击翻倍", "actualValue": attack})
        heal = next((float(item.get("rate") or 0) for item in skills
                     if isinstance(item, Mapping) and item.get("skillId") == "post-error-heal"), 0.0)
        if heal:
            amount = min(max(0.0, max_hp - hp), max_hp * heal)
            hp += amount
            events.append({"skillId": "post-error-heal", "displayName": "怪物恢复",
                           "effectText": f"怪物恢复最大生命值的 {int(heal*100)}%",
                           "actualValue": amount})
    else:
        state["errorStreak"] = 0
        if phase == "initial" and hit:
            dodge = next((float(item.get("chance") or 0) for item in skills
                          if isinstance(item, Mapping) and item.get("skillId") == "dodge"), 0.0)
            if dodge and random.random() < dodge:
                for key in ("damage", "rawDamage", "armorDamage", "healthDamage", "chestEnergyGained"):
                    if key in hit:
                        hit[key] = 0
                events.append({"skillId": "dodge", "displayName": "怪物闪避",
                               "effectText": "怪物闪避了本次攻击", "actualValue": 1})
            if "start-shield" in ids and not state.get("shieldInitialized"):
                state["shieldInitialized"] = True
                state["shieldRemaining"] = 20.0
            shield = max(0.0, float(state.get("shieldRemaining") or 0))
            absorbed = min(shield, float(hit.get("damage") or 0))
            if absorbed:
                state["shieldRemaining"] = shield - absorbed
                left = max(0.0, float(hit.get("damage") or 0) - absorbed)
                armor_damage = min(armor, left)
                hit["damage"] = left
                hit["armorDamage"] = armor_damage
                hit["healthDamage"] = 0.0 if armor > 0 else min(hp, left)
                events.append({"skillId": "start-shield", "displayName": "怪物护盾",
                               "effectText": f"护盾吸收 {absorbed:g} 点伤害",
                               "actualValue": absorbed})
            if "armor-switch" in ids and hit.get("armorDamage", 0) >= armor > 0 and not state.get("armorSwitched"):
                armor_types = value.get("armorTypes") if isinstance(value.get("armorTypes"), list) else []
                current = str(state.get("armorType") or value.get("armorType") or "")
                target = next((str(item) for item in armor_types if str(item) != current), None)
                if target:
                    state["armorType"] = target
                    state["armorSwitched"] = True
                    events.append({"skillId": "armor-switch", "displayName": "护甲切换",
                                   "effectText": f"怪物切换护甲；剩余护甲不恢复",
                                   "actualValue": target})
    return {"skillState": state, "enemyHp": hp, "enemyArmor": armor,
            "attackPower": attack, "damageResult": hit, "events": events}


def resolve_v7_monster_defeat(monster: Mapping | None, skill_state: Mapping | None, *,
                              enemy_hp: float, max_hp: float, enemy_armor: float) -> dict:
    """Apply death-prevention before one-time undead revival."""
    value = monster if isinstance(monster, Mapping) else {}
    state = dict(skill_state) if isinstance(skill_state, Mapping) else {}
    skills = value.get("skills") if isinstance(value.get("skills"), list) else []
    ids = {str(item.get("skillId")) for item in skills if isinstance(item, Mapping)}
    hp, armor = max(0.0, float(enemy_hp or 0)), max(0.0, float(enemy_armor or 0))
    events = []
    prevented = False
    if hp <= 0 and "death-prevention" in ids and int(state.get("deathPreventionCharges") or 0) < 1:
        hp = 1.0
        state["deathPreventionCharges"] = 1
        prevented = True
        events.append({"skillId": "death-prevention", "displayName": "免死",
                       "effectText": "怪物抵挡了一次致命伤害", "actualValue": 1})
    elif hp <= 0 and "revive" in ids and int(state.get("reviveCount") or 0) < 1:
        hp = max(1.0, float(max_hp or 0) * .5)
        state["reviveCount"] = 1
        events.append({"skillId": "revive", "displayName": "原地复活",
                       "effectText": "怪物复活至最大生命值的 50%，护甲不恢复",
                       "actualValue": hp})
    return {"enemyHp": hp, "enemyArmor": armor, "skillState": state,
            "prevented": prevented, "events": events}


def resolve_v7_pet_defense(pet: Mapping | None, skill_state: Mapping | None, *,
                           incoming_damage: float, current_hp: float, max_hp: float,
                           shield_remaining: float, damage_reduction_rate: float = 0,
                           dodge_chance: float = 0) -> dict:
    """Apply pet damage reduction, wrong-answer dodge, shields and last stand."""
    value = pet if isinstance(pet, Mapping) else {}
    state = dict(skill_state) if isinstance(skill_state, Mapping) else {}
    race = str(value.get("race") or "")
    rarity = str(value.get("rarity") or "")
    pet_skill = PET_RARITY_SKILLS.get(race, {}).get(rarity)
    profile = (race, rarity, pet_skill[1]) if pet_skill else None
    damage = max(0.0, float(incoming_damage or 0))
    hp = max(0.0, float(current_hp or 0))
    shield = max(0.0, float(shield_remaining or 0))
    reduction = min(.75, max(0.0, float(damage_reduction_rate or 0)))
    dodged = random.random() < max(0.0, min(1.0, float(dodge_chance or 0)))
    events = []
    death_charges = 0
    if profile:
        race, rarity, spec = profile
        if race == "human":
            if rarity == "advanced":
                reduction = min(.75, reduction + .10)
            elif rarity == "legendary":
                reduction = min(.75, reduction + .10)
                death_charges = 1
            if rarity in {"rare", "legendary"} and not state.get("shieldInitialized"):
                state["shieldRemaining"] = 20.0
                state["shieldInitialized"] = True
        elif race == "slime":
            dodge_chance = float(spec)
            pet_dodged = random.random() < dodge_chance
            dodged = dodged or pet_dodged
            if dodged:
                events.append({"skillId": str(value.get("skillId")), "displayName": "史莱姆闪避",
                               "effectText": "宠物闪避了本次错误伤害",
                               "actualValue": dodge_chance})
        elif race == "undead" and rarity in {"rare", "legendary"}:
            death_charges = int(spec)
    armor_shield = shield
    pet_shield = max(0.0, float(state.get("shieldRemaining") or 0))
    shield += pet_shield
    armor_shield_remaining = armor_shield
    shield_damage = reduction_amount = 0.0
    if dodged:
        damage = 0.0
    else:
        absorbed = min(shield, damage)
        shield_damage = absorbed
        damage -= absorbed
        armor_absorbed = min(armor_shield, absorbed)
        armor_shield_remaining = max(0.0, armor_shield - armor_absorbed)
        state["shieldRemaining"] = max(0.0, pet_shield - max(0.0, absorbed - armor_absorbed))
        reduction_amount = damage * reduction
        damage *= 1 - reduction
    next_hp = max(0.0, hp - damage)
    charges_used = max(0, int(state.get("deathPreventionUsed") or 0))
    if hp > 0 and next_hp <= 0 and charges_used < death_charges:
        next_hp = 1.0
        state["deathPreventionUsed"] = charges_used + 1
        events.append({"skillId": str(value.get("skillId")), "displayName": "宠物免死",
                       "effectText": "抵挡一次致命伤害并保留 1 点生命",
                       "actualValue": 1})
    return {"currentHp": next_hp, "shieldRemaining": armor_shield_remaining,
            "damageReductionRate": reduction, "dodged": dodged,
            "incomingDamage": round(damage, 2), "shieldDamage": round(shield_damage, 2),
            "damageReductionAmount": round(reduction_amount, 2),
            "healthDamage": round(hp - next_hp, 2),
            "skillState": state, "events": events}
