"""Configuration shared by game-dungeon publishing and runtime rules.

Adding a future major dungeon should only require another entry in
``config/game_dungeons.json`` and the corresponding exported package files.
The importer, catalog, unlock checks, and reward calculation all read this
configuration instead of carrying a second list of special cases. The current
manifest includes rational numbers, seven quadratic-equation stages, and seven
square-root stages; the monster and armor mapping comes from
``mathbank.game_monsters``. Difficulty defaults are centralized here. Legacy
v5 packages retain total durability 200/300/600; v6 shared packages use
100/150/200, split evenly between HP and armor. Recommended power and
single-hit caps remain 10/15/30 and 15/30/45.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping

from mathbank.paths import PROJECT_ROOT
from mathbank.game_monsters import (
    V7_MONSTER_RACES,
    monster_for_dungeon,
    split_durability,
    v7_monster_for_dungeon,
    v7_monster_for_race,
)


DIFFICULTY_DEFAULTS = {
    # Frozen v5 profile for legacy difficulty-specific v2 packages.
    "basic": {"recommendedPower": 10, "powerCap": 15, "enemyHp": 200, "clearRewardCoins": 100},
    "medium": {"recommendedPower": 15, "powerCap": 30, "enemyHp": 300, "clearRewardCoins": 200},
    "advanced": {"recommendedPower": 30, "powerCap": 45, "enemyHp": 600, "clearRewardCoins": 100},
}
V6_DIFFICULTY_DEFAULTS = {
    "basic": {"recommendedPower": 10, "powerCap": 15, "enemyHp": 100, "clearRewardCoins": 100},
    "medium": {"recommendedPower": 15, "powerCap": 30, "enemyHp": 150, "clearRewardCoins": 200},
    "advanced": {"recommendedPower": 30, "powerCap": 45, "enemyHp": 200, "clearRewardCoins": 0},
}

def _load_manifest() -> tuple[dict, ...]:
    path = PROJECT_ROOT / "config" / "game_dungeons.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError):
        return ()
    majors = value.get("majors") if isinstance(value, Mapping) else None
    return tuple(item for item in majors if isinstance(item, Mapping)) if isinstance(majors, list) else ()


GAME_DUNGEON_MANIFESTS = _load_manifest()
DEFAULT_MONSTER_ASSIGNMENT_VERSION = 1

# Preserve the progression rules that were intentionally used before display
# order was separated from access control. New majors need explicit stage
# prerequisites in the manifest to enable gates.
LEGACY_PROGRESSIVE_MAJORS = frozenset({
    "rational-numbers",
    "quadratic-equations",
    "square-roots",
})

def all_stage_configs() -> dict[tuple[str, str], dict]:
    result: dict[tuple[str, str], dict] = {}
    for major in GAME_DUNGEON_MANIFESTS:
        stages = list(major.get("stages") or ())
        major_id = str(major.get("majorDungeonId") or "")
        try:
            assignment_version = max(1, int(major.get("monsterAssignmentVersion") or DEFAULT_MONSTER_ASSIGNMENT_VERSION))
        except (TypeError, ValueError, OverflowError):
            assignment_version = DEFAULT_MONSTER_ASSIGNMENT_VERSION
        ordered_stages = sorted(
            enumerate(stages),
            key=lambda pair: (
                int(pair[1].get("order") or pair[0] + 1),
                str(pair[1].get("dungeonId") or ""),
            ),
        )
        race_for_dungeon: dict[str, str] = {}
        for stage_index, (_, stage) in enumerate(ordered_stages):
            # Each shuffled six-family cycle assigns every race once. Any final
            # partial cycle remains unique, so short majors never repeat a race.
            cycle, position = divmod(stage_index, len(V7_MONSTER_RACES))
            cycle_key = f"module-five-monster-assignment-v1:{major_id}:{assignment_version}:{cycle}"
            race_order = sorted(
                V7_MONSTER_RACES,
                key=lambda race: hashlib.sha256(f"{cycle_key}:{race}".encode("utf-8")).digest(),
            )
            race_for_dungeon[str(stage.get("dungeonId") or "")] = race_order[position]
        for index, stage in enumerate(stages):
            dungeon_id = str(stage["dungeonId"])
            assigned_race = race_for_dungeon.get(dungeon_id)
            value = {
                **major,
                **stage,
                "majorDungeonId": major["majorDungeonId"],
                "majorDungeonTitle": major["majorDungeonTitle"],
                "chapterId": major["chapterId"],
                "chapterTitle": major["chapterTitle"],
                "enemyName": str(major.get("enemyName") or "守路人"),
                "order": int(stage.get("order") or index + 1),
                "monsterRace": assigned_race,
                "monsterAssignmentVersion": assignment_version,
            }
            if index and str(major.get("majorDungeonId")) in LEGACY_PROGRESSIVE_MAJORS:
                previous = stages[index - 1]
                value["unlockAfterDungeonId"] = previous["dungeonId"]
                value["unlockAfterDifficulty"] = previous["difficulty"]
            difficulties = (
                ("basic", "medium", "advanced")
                if stage.get("sharedPackage") is True
                else (str(stage["difficulty"]),)
            )
            for difficulty in difficulties:
                result[(dungeon_id, difficulty)] = {**value, "difficulty": difficulty}
    return result


def stage_config(dungeon_id: str, difficulty: str) -> dict:
    return all_stage_configs().get((str(dungeon_id), str(difficulty)), {})


def stage_monster_profile(dungeon_id: str, difficulty: str) -> dict:
    """Resolve the one versioned monster assignment shared by catalog and run start."""
    configured = stage_config(dungeon_id, difficulty)
    if configured.get("monsterRace"):
        monster = v7_monster_for_race(configured["monsterRace"], difficulty)
        return {
            **monster,
            "monsterAssignmentVersion": int(configured["monsterAssignmentVersion"]),
        }
    legacy = monster_for_dungeon(dungeon_id)
    return v7_monster_for_dungeon(legacy["monsterId"], difficulty)


def package_metadata(package: Mapping, dungeon_id: str, difficulty: str) -> dict:
    """Return manifest defaults without discarding package-specific fields."""

    configured = stage_config(dungeon_id, difficulty)
    package_version = int(package.get("contractVersion") or package.get("contract_version") or 2)
    profiles = V6_DIFFICULTY_DEFAULTS if package_version >= 3 else DIFFICULTY_DEFAULTS
    defaults = profiles.get(difficulty, profiles["basic"])
    monster = stage_monster_profile(dungeon_id, difficulty)
    enemy_max_hp, enemy_max_armor = split_durability(defaults["enemyHp"])
    return {
        "majorDungeonId": configured.get("majorDungeonId") or package.get("majorDungeonId"),
        "majorDungeonTitle": configured.get("majorDungeonTitle") or package.get("majorDungeonTitle"),
        "chapterId": configured.get("chapterId") or package.get("chapterId") or package.get("chapter_id") or "real-numbers",
        "chapterTitle": configured.get("chapterTitle") or package.get("chapterTitle") or package.get("chapter_title") or "无理数与实数章节",
        "enemyName": monster["name"],
        "monsterId": monster["monsterId"],
        "monsterRace": monster.get("race"),
        "monsterTier": monster.get("tier"),
        "monsterAssignmentVersion": monster.get("monsterAssignmentVersion"),
        "armorType": monster["armorType"],
        "enemyMaxHp": enemy_max_hp,
        "enemyMaxArmor": enemy_max_armor,
        "title": configured.get("title") or package.get("title") or dungeon_id,
        "order": int(configured.get("order") or package.get("order") or 0),
        # Only explicit manifest prerequisites are authoritative. Legacy package
        # metadata may contain prerequisites generated from display order.
        "unlockAfterDungeonId": configured.get("unlockAfterDungeonId"),
        "unlockAfterDifficulty": configured.get("unlockAfterDifficulty"),
        "clearRewardCoins": (
            int(defaults["clearRewardCoins"])
            if package_version >= 3
            else int(package.get("clearRewardCoins") or package.get("clear_reward_coins") or configured.get("clearRewardCoins") or defaults["clearRewardCoins"])
        ),
    }


def package_content_version(package: Mapping) -> str:
    """Compute the versioned canonical content hash, including image assets."""

    questions = [
        {key: item.get(key) for key in (
            "id", "sourceQuestionId", "order", "question_type", "difficulty",
            "knowledge_points", "content", "options", "answer", "explanation",
            "image_paths", "source",
        )}
        for item in package.get("questions", [])
    ]
    metadata = {
        "title": str(package.get("title") or package.get("packageName") or "").strip()[:200],
        "subtitle": str(package.get("subtitle") or "").strip()[:200],
        "nodeId": str(package.get("node_id") or "").strip()[:100],
        "nodeTitle": str(package.get("node_title") or package.get("subtitle") or "").strip()[:200],
        "knowledgePath": str(package.get("knowledge_path") or "").strip()[:500],
        "enemyName": str(package.get("enemy_name") or "").strip()[:100],
        "enemyHp": 200,
        "playerPower": 10,
        "powerCap": 14,
        "maxLives": 5,
        "initialQuestionCount": int(package.get("initial_question_count") or 20),
        "paperType": str(package.get("paper_type") or "exam"),
    }
    package_contract_version = int(package.get("contractVersion") or package.get("contract_version") or 2)
    material = {
        "dungeonId": package.get("dungeonId"),
        "packageName": package.get("packageName"),
        "releaseMetadata": metadata,
        "questions": questions,
        "images": [
            {"path": item.get("path"), "sha256": item.get("sha256")}
            for item in package.get("imageAssets", [])
            if isinstance(item, Mapping)
        ],
    }
    if package_contract_version >= 3:
        material["contentDifficulty"] = package.get("contentDifficulty")
    else:
        material["difficulty"] = package.get("difficulty")
    digest = hashlib.sha256(json.dumps(
        material, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"
