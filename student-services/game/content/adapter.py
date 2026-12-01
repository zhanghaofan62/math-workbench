"""Helpers for published dungeon catalog and public questions."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date

from game.monsters import normalize_dungeon_monster


GAME_DUNGEONS = ()
GAME_DUNGEON_PRESENTATION = {}
QUESTION_BATCH_SIZE = 20


def normalize_catalog(raw: Mapping | None) -> dict:
    """Keep the published catalog shape stable for the browser."""

    value = raw if isinstance(raw, Mapping) else {}
    dungeons = value.get("dungeons") if isinstance(value.get("dungeons"), list) else []
    raw_chapters = value.get("chapters") if isinstance(value.get("chapters"), list) else []
    chapter_metadata = {}
    for chapter in raw_chapters:
        if not isinstance(chapter, Mapping):
            continue
        chapter_id = str(chapter.get("chapterId") or chapter.get("chapter_id") or "")
        if chapter_id:
            chapter_metadata[chapter_id] = chapter
    normalized = []
    assignment_sources: dict[str, list[tuple[object, object]]] = {}
    for item in dungeons:
        if not isinstance(item, Mapping):
            continue
        stages = item.get("stages") if isinstance(item.get("stages"), list) else []
        dungeon_id = str(item.get("dungeonId") or item.get("dungeon_id") or "")
        presentation = GAME_DUNGEON_PRESENTATION.get(dungeon_id, {})
        monster = normalize_dungeon_monster(dungeon_id, item)
        chapter_id = str(item.get("chapterId") or item.get("chapter_id") or presentation.get("chapterId") or value.get("chapterId") or value.get("chapter_id") or "real-numbers")
        chapter_meta = chapter_metadata.get(chapter_id, {})
        dungeon_assignment_version = _assignment_version(_first(item, "monsterAssignmentVersion", "monster_assignment_version"))
        dungeon_assignment_date = _assignment_date(item)
        inherited_assignment_version = dungeon_assignment_version or _first(
            chapter_meta, "monsterAssignmentVersion", "monster_assignment_version",
            default=_first(value, "monsterAssignmentVersion", "monster_assignment_version"),
        )
        inherited_assignment_version = _assignment_version(inherited_assignment_version)
        inherited_assignment_date = dungeon_assignment_date or _assignment_date(chapter_meta) or _assignment_date(value)
        stage_rows = [
            normalize_stage(
                stage,
                assignment_version=inherited_assignment_version,
                assignment_date=inherited_assignment_date,
            )
            for stage in stages if isinstance(stage, Mapping)
        ]
        effective_assignment_version = inherited_assignment_version
        effective_assignment_date = inherited_assignment_date
        assignment_sources.setdefault(chapter_id, []).append((effective_assignment_version, effective_assignment_date))
        assignment_sources[chapter_id].extend(
            (stage.get("monsterAssignmentVersion"), stage.get("monsterAssignmentDate"))
            for stage in stage_rows
        )
        normalized.append({
            "dungeonId": dungeon_id,
            "gradeId": str(presentation.get("gradeId") or item.get("gradeId") or item.get("grade_id") or "") or None,
            "gradeTitle": str(presentation.get("gradeTitle") or item.get("gradeTitle") or item.get("grade_title") or "") or None,
            "chapterId": chapter_id,
            "chapterTitle": str(item.get("chapterTitle") or item.get("chapter_title") or presentation.get("chapterTitle") or value.get("chapterTitle") or value.get("chapter_title") or "无理数与实数章节"),
            "title": str(presentation.get("title") or item.get("title") or ""),
            "enemyName": monster["name"],
            "monsterId": monster["monsterId"],
            "monsterRace": monster["race"],
            "monsterTier": monster["tier"],
            "monsterSpriteId": monster["spriteId"],
            "armorType": monster["armorType"],
            "armor": monster["armor"],
            "mapVisible": item.get("mapVisible", item.get("map_visible", True)) is not False,
            "monsterAssignmentVersion": inherited_assignment_version,
            "monsterAssignmentDate": inherited_assignment_date,
            "monsterAssignments": [_stage_assignment_summary(stage) for stage in stage_rows],
            "stages": stage_rows,
        })
    if raw_chapters:
        normalized_chapters = []
        for chapter in raw_chapters:
            if not isinstance(chapter, Mapping):
                continue
            chapter_id = str(chapter.get("chapterId") or chapter.get("chapter_id") or "")
            chapter_title = str(chapter.get("chapterTitle") or chapter.get("chapter_title") or "")
            chapter_dungeons = [
                dungeon for dungeon in normalized
                if dungeon["chapterId"] == chapter_id
            ]
            normalized_chapters.append({
                "chapterId": chapter_id,
                "chapterTitle": chapter_title,
                **_chapter_assignment_metadata(
                    chapter,
                    assignment_sources.get(chapter_id, []),
                    fallback_version=_first(value, "monsterAssignmentVersion", "monster_assignment_version"),
                    fallback_date=_assignment_date(value),
                ),
                "dungeons": chapter_dungeons,
            })
    else:
        grouped = {}
        for dungeon in normalized:
            key = dungeon["chapterId"]
            grouped.setdefault(key, {
                "chapterId": key,
                "chapterTitle": dungeon["chapterTitle"],
                "dungeons": [],
            })["dungeons"].append(dungeon)
        normalized_chapters = []
        for chapter_id, chapter in grouped.items():
            normalized_chapters.append({
                **chapter,
                **_chapter_assignment_metadata(
                    {},
                    assignment_sources.get(chapter_id, []),
                    fallback_version=_first(value, "monsterAssignmentVersion", "monster_assignment_version"),
                    fallback_date=_assignment_date(value),
                ),
            })
    fallback_chapter = normalized_chapters[0] if normalized_chapters else {}
    return {
        "contractVersion": 2,
        "chapterId": str(value.get("chapterId") or value.get("chapter_id") or fallback_chapter.get("chapterId") or "real-numbers"),
        "chapterTitle": str(value.get("chapterTitle") or value.get("chapter_title") or fallback_chapter.get("chapterTitle") or "无理数与实数章节"),
        "dungeons": normalized,
        "chapters": normalized_chapters,
    }


def normalize_stage(
    raw: Mapping,
    *,
    assignment_version: object = None,
    assignment_date: object = None,
) -> dict:
    dungeon_id = str(raw.get("dungeonId") or raw.get("dungeon_id") or "")
    monster = normalize_dungeon_monster(dungeon_id, raw)
    return {
        "dungeonId": dungeon_id,
        "title": str(raw.get("title") or ""),
        "nodeId": str(raw.get("nodeId") or raw.get("node_id") or ""),
        "nodeTitle": str(raw.get("nodeTitle") or raw.get("node_title") or ""),
        "enemyName": monster["name"],
        "monsterId": monster["monsterId"],
        "monsterRace": monster["race"],
        "monsterTier": monster["tier"],
        "monsterSpriteId": monster["spriteId"],
        "armorType": monster["armorType"],
        "armor": monster["armor"],
        "monster": monster,
        "difficulty": str(raw.get("difficulty") or "basic"),
        "difficultyTitle": str(raw.get("difficultyTitle") or raw.get("difficulty_title") or "初阶"),
        "recommendedPower": max(0, _integer(raw.get("recommendedPower", raw.get("recommended_power")))),
        "powerCap": max(0, _integer(raw.get("powerCap", raw.get("power_cap")))),
        "enemyMaxHp": max(0, _integer(raw.get("enemyMaxHp", raw.get("enemy_max_hp")))),
        "enemyMaxArmor": max(0, _number(raw.get("enemyMaxArmor", raw.get("enemy_max_armor")))),
        "questionCount": max(0, _integer(raw.get("questionCount", raw.get("question_count")))),
        "initialQuestionCount": max(0, _integer(raw.get("initialQuestionCount", raw.get("initial_question_count")), 20)),
        "packageName": _first(raw, "packageName", "package_name"),
        "packageVersion": _package_version(_first(raw, "packageVersion", "package_version")),
        "contentVersion": _first(raw, "contentVersion", "content_version"),
        "monsterAssignmentVersion": _assignment_version(
            _first(raw, "monsterAssignmentVersion", "monster_assignment_version", default=assignment_version)
        ),
        "monsterAssignmentDate": _assignment_date(raw) or assignment_date,
        "monsterRace": monster["race"],
        "monsterTier": monster["tier"],
        "monsterSpriteId": monster["spriteId"],
        "cleared": bool(raw.get("cleared", False)),
        # Every published difficulty is directly challengeable; retain the field for contract compatibility.
        "unlocked": True,
        "published": bool(raw.get("published")),
        "testOnly": bool(raw.get("testOnly", raw.get("test_only"))),
        "sequence": max(0, _integer(raw.get("sequence"), 0)),
        "majorDungeonId": str(raw.get("majorDungeonId") or raw.get("major_dungeon_id") or ""),
        "majorDungeonTitle": str(raw.get("majorDungeonTitle") or raw.get("major_dungeon_title") or ""),
        "unlockAfterDungeonId": raw.get("unlockAfterDungeonId") or raw.get("unlock_after_dungeon_id"),
        "unlockAfterDifficulty": raw.get("unlockAfterDifficulty") or raw.get("unlock_after_difficulty"),
        "clearRewardCoins": max(0, _integer(raw.get("clearRewardCoins", raw.get("clear_reward_coins")))),
    }


def normalize_public_question(raw: Mapping | None) -> dict | None:
    """Return only fields safe to expose before the student submits."""

    if not isinstance(raw, Mapping):
        return None
    options = raw.get("options") if isinstance(raw.get("options"), list) else []
    safe_options = []
    for option in options:
        if not isinstance(option, Mapping):
            continue
        safe_options.append({
            "key": str(option.get("key") or ""),
            "text": str(option.get("text") or ""),
            "latex": option.get("latex"),
            "imageAssets": _public_image_assets(option.get("imageAssets")),
        })
    return {
        "questionId": str(raw.get("questionId") or raw.get("question_id") or raw.get("id") or ""),
        "type": str(raw.get("type") or raw.get("questionType") or raw.get("question_type") or "single_choice"),
        "stem": str(raw.get("stem") or raw.get("content") or ""),
        "latex": raw.get("latex"),
        "options": safe_options,
        "knowledgePointId": str(raw.get("knowledgePointId") or raw.get("knowledge_point_id") or raw.get("knowledge_point") or ""),
        "difficulty": str(raw.get("difficulty") or ""),
        "imageAssets": _public_image_assets(raw.get("imageAssets")),
        "imagePaths": [str(path) for path in raw.get("imagePaths", []) if isinstance(path, str)] if isinstance(raw.get("imagePaths"), list) else [],
        **({
            "questionPresentationVersion": raw.get("questionPresentationVersion"),
            "questionInstanceId": str(raw.get("questionInstanceId") or ""),
        } if raw.get("questionPresentationVersion") is not None else {}),
    }


def normalize_question_batch(raw: Mapping | None, previously_seen_ids=()) -> dict:
    """Normalize a server-issued v3 batch and exclude ids already shown in this run.

    Pass the same mutable set for each response in a run to retain the seen-id
    history across batches. Batch allocation and the questions themselves stay
    server-owned.
    """
    value = raw if isinstance(raw, Mapping) else {}
    questions = value.get("questions") if isinstance(value.get("questions"), list) else []
    normalized = []
    if previously_seen_ids is None:
        previously_seen_ids = ()
    mutable_seen = previously_seen_ids if isinstance(previously_seen_ids, set) else None
    seen = {item for item in previously_seen_ids if isinstance(item, str) and item}
    batch_index = max(0, _integer(value.get("questionBatchIndex", value.get("question_batch_index"))))
    for question in questions:
        public = normalize_public_question(question)
        if public is None or not public["questionId"] or public["questionId"] in seen:
            continue
        normalized.append(public)
        seen.add(public["questionId"])

    # The v3 batch size is fixed by contract. Do not let an upstream value
    # silently change how many questions constitute a batch.
    if batch_index == 0 and len(normalized) != QUESTION_BATCH_SIZE:
        # A malformed initial batch must not be exposed as a smaller "frozen"
        # batch. The authoritative service must retry or repair the payload.
        normalized = []
    elif mutable_seen is not None:
        mutable_seen.update(question["questionId"] for question in normalized)
    result = {
        "questionBatchSize": QUESTION_BATCH_SIZE,
        "questionBatchIndex": batch_index,
        "questions": normalized,
    }
    result.update(_question_pool_metadata(value))
    return result


def _first(value: Mapping, *keys: str, default=None):
    for key in keys:
        item = value.get(key)
        if item is not None and item != "":
            return item
    return default


def _package_version(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        version = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return version if version >= 0 else None


def _assignment_date(value: Mapping) -> str | None:
    raw_date = _first(
        value,
        "monsterAssignmentDate",
        "monster_assignment_date",
        "assignmentDate",
        "assignment_date",
        "dailyDate",
        "daily_date",
    )
    if raw_date is None:
        return None
    text = str(raw_date).strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        return None


def _assignment_version(value: object) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (str, int)):
        normalized = str(value).strip()
        return normalized or None
    return None


def _chapter_assignment_metadata(
    raw: Mapping,
    sources: list[tuple[object, object]],
    *,
    fallback_version: object = None,
    fallback_date: object = None,
) -> dict:
    versions = {str(version) for version, _ in sources if version is not None and str(version).strip()}
    dates = {str(assigned_date) for _, assigned_date in sources if assigned_date is not None and str(assigned_date).strip()}
    chapter_version = _first(raw, "monsterAssignmentVersion", "monster_assignment_version", default=fallback_version)
    chapter_date = _assignment_date(raw) or fallback_date
    if chapter_version is not None:
        versions.add(str(chapter_version))
    if chapter_date is not None:
        dates.add(str(chapter_date))
    has_assignment = bool(versions or dates)
    complete = (
        all(version is not None and str(version).strip() for version, _ in sources)
        and (not dates or all(assigned_date is not None and str(assigned_date).strip() for _, assigned_date in sources))
    ) if sources and has_assignment else True
    version_consistent = len(versions) <= 1 and all(
        version is not None and str(version).strip() for version, _ in sources
    ) if sources and versions else True
    date_consistent = len(dates) <= 1 and (
        all(assigned_date is not None and str(assigned_date).strip() for _, assigned_date in sources)
        if sources and dates else True
    )
    consistent = version_consistent and date_consistent and complete
    if not versions and not dates:
        return {}
    return {
        "monsterAssignmentVersion": next(iter(versions)) if version_consistent and versions else None,
        "monsterAssignmentDate": next(iter(dates)) if date_consistent and dates else None,
        "monsterAssignmentValid": consistent,
    }


def _stage_assignment_summary(stage: Mapping) -> dict:
    monster = stage.get("monster") if isinstance(stage.get("monster"), Mapping) else {}
    return {
        "stageId": stage.get("nodeId") or stage.get("dungeonId") or "",
        "dungeonId": stage.get("dungeonId", ""),
        "difficulty": stage.get("difficulty", "basic"),
        "monsterAssignmentVersion": stage.get("monsterAssignmentVersion"),
        "monsterAssignmentDate": stage.get("monsterAssignmentDate"),
        "monsterId": monster.get("monsterId", ""),
        "monsterRace": monster.get("race", ""),
        "monsterTier": monster.get("tier", ""),
        "monsterSpriteId": monster.get("spriteId", ""),
        "enemyName": monster.get("name", ""),
        "armorType": monster.get("armorType", ""),
        "armor": monster.get("armor", {}),
    }


def _public_image_assets(raw: object) -> list[dict]:
    if not isinstance(raw, list):
        return []
    assets = []
    for asset in raw:
        if not isinstance(asset, Mapping):
            continue
        safe = {key: asset[key] for key in ("path", "url") if isinstance(asset.get(key), str)}
        if safe:
            assets.append(safe)
    return assets


def _question_pool_metadata(raw: Mapping) -> dict:
    exhausted_value = _first(raw, "questionPoolExhausted", "question_pool_exhausted", default=False)
    exhausted = exhausted_value is True or exhausted_value == 1 or exhausted_value == "true"
    result = {
        "packageName": _first(raw, "packageName", "package_name"),
        "packageVersion": _package_version(_first(raw, "packageVersion", "package_version")),
        "contentVersion": _first(raw, "contentVersion", "content_version"),
        "questionPoolRemaining": max(0, _integer(_first(
            raw,
            "questionPoolRemaining",
            "question_pool_remaining",
            "remainingQuestionCount",
            "remaining_question_count",
        ))) if _first(raw, "questionPoolRemaining", "question_pool_remaining", "remainingQuestionCount", "remaining_question_count") is not None else None,
        "questionPoolExhausted": exhausted,
    }
    failure_reason = _first(raw, "failureReason", "failure_reason")
    if failure_reason in {
        "timeout", "lives_exhausted", "review_attempts_exhausted", "question_pool_exhausted", "abandoned"
    }:
        result["failureReason"] = failure_reason
        result["questionPoolExhausted"] = exhausted or failure_reason == "question_pool_exhausted"
    report = _first(raw, "questionPoolExhaustedMetadata", "question_pool_exhausted_metadata")
    if report is None and result["questionPoolExhausted"]:
        report = raw
    if result["questionPoolExhausted"] and isinstance(report, Mapping):
        allowed = (
            "runId", "runType", "assignmentId", "dungeonId", "majorDungeonId", "stageId",
            "difficulty", "dailyMode", "packageName", "packageVersion", "contentVersion",
            "enemyHp", "enemyArmor", "clientRequestId",
        )
        metadata = {}
        for key in allowed:
            snake_key = _snake_case(key)
            value = _first(report, key, snake_key)
            if value is not None:
                metadata[key] = _package_version(value) if key == "packageVersion" else value
        if metadata:
            result["questionPoolExhaustedMetadata"] = metadata
    return result


def _snake_case(value: str) -> str:
    return "".join(f"_{char.lower()}" if char.isupper() else char for char in value)


def _integer(value: object, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _number(value: object, default: float = 0.0) -> float:
    try:
        number = float(value)
        return round(number, 2) if number >= 0 and number < float("inf") else default
    except (TypeError, ValueError, OverflowError):
        return default
