"""Student game UI and HTTP adapter for MathBank's authoritative game APIs."""

from __future__ import annotations

import json
import re
import uuid
from urllib.parse import quote, urlencode

from fastapi import FastAPI, HTTPException, Request as HttpRequest, Response

from transport import call_main, raw_image
from game.answering import normalize_answer_feedback
from game.battle import (
    DIFFICULTIES as GAME_DIFFICULTIES,
    normalize_skill_events,
    normalize_weapon_loadout,
    normalize_weapon_switch,
)
from game.content import GAME_DUNGEONS, GAME_DUNGEON_PRESENTATION, normalize_catalog
from game.monsters.adapter import normalize_daily_monster, normalize_monster_catalog, normalize_monster_snapshot
from game.resources import snapshot_transactions


GAME_PUBLIC_PATH = '/dungeon-game'
app = FastAPI(title='学生侧适配器', docs_url=None, redoc_url=None, openapi_url=None)
question_bank_request = call_main
question_bank_asset_request = raw_image


def portal_credentials(request: HttpRequest) -> tuple[int, str]:
    try:
        session_id = int(request.cookies.get("rc_demo_game_session", ""))
    except (TypeError, ValueError):
        session_id = 0
    game_token = request.cookies.get("rc_demo_game_token", "")
    if session_id <= 0 or not game_token:
        raise HTTPException(
            status_code=401,
            detail={"code": "UNAUTHENTICATED", "message": "请先登录学生账号"},
        )
    return session_id, game_token


def portal_upstream(
    request: HttpRequest,
    path_suffix: str,
    *,
    method: str = "GET",
    payload: dict | None = None,
) -> dict:
    session_id, game_token = portal_credentials(request)
    path = f"/api/cloud/game/portal/{path_suffix.format(session_id=session_id)}"
    return question_bank_request(path, method=method, payload=payload, game_token=game_token)


@app.get("/api/portal/current")
def portal_current(request: HttpRequest):
    current = question_bank_request("/api/cloud/game/portal/current")
    public_base = str(request.base_url).rstrip("/")
    current["dailyUrl"] = f"{public_base}{GAME_PUBLIC_PATH or ''}/"
    return current



@app.post("/api/portal/login")
def portal_login(payload: dict, request: HttpRequest, response: Response):
    current = question_bank_request("/api/cloud/game/portal/current")
    if not current.get("available"):
        raise HTTPException(
            status_code=409,
            detail={"code": "NOT_FOUND", "message": "教师尚未发布今日打卡题包"},
        )
    device_id = request.cookies.get("rc_demo_game_device") or f"portal-{uuid.uuid4().hex}"
    result = question_bank_request("/api/cloud/game/portal/login", method="POST", payload={
        "studentName": str(payload.get("studentName") or "").strip(),
        "gameCode": str(payload.get("gameCode") or "").strip(),
        "deviceId": device_id,
    })
    cookie_args = {
        "httponly": True,
        "secure": request.url.scheme == "https",
        "samesite": "lax",
        # With no public prefix the root path must be `/`, not `//`; browsers
        # otherwise omit the session cookies from the portal API requests.
        "path": GAME_PUBLIC_PATH or "/",
        "max_age": 12 * 60 * 60,
    }
    response.set_cookie("rc_demo_game_session", str(result["sessionId"]), **cookie_args)
    response.set_cookie("rc_demo_game_token", str(result["gameToken"]), **cookie_args)
    response.set_cookie("rc_demo_game_device", device_id, **cookie_args)
    response.headers["Cache-Control"] = "no-store"
    snapshot = question_bank_request(
        f"/api/cloud/game/portal/snapshot/{int(result['sessionId'])}",
        game_token=str(result["gameToken"]),
    )
    return {
        "session": {key: result.get(key) for key in ("studentUuid", "studentName", "alreadyCompleted")},
        "snapshot": snapshot,
    }


@app.post("/api/portal/logout")
def portal_logout(response: Response):
    for name in ("rc_demo_game_session", "rc_demo_game_token", "rc_demo_game_device"):
        response.delete_cookie(name, path=GAME_PUBLIC_PATH or "/", httponly=True, samesite="lax")
    response.headers["Cache-Control"] = "no-store"
    return {"ok": True}


@app.get("/api/portal/snapshot")
def portal_snapshot(request: HttpRequest):
    return portal_upstream(request, "snapshot/{session_id}")


@app.get("/api/portal/resources/transactions")
def portal_resource_transactions(request: HttpRequest, cursor: str | None = None, limit: int = 30):
    session_id, game_token = portal_credentials(request)
    query = urlencode({key: value for key, value in {"cursor": cursor, "limit": limit}.items() if value is not None})
    path = f"/api/cloud/game/portal/resources/transactions/{session_id}?{query}"
    return question_bank_request(path, game_token=game_token)


@app.get("/api/portal/mail")
def portal_mail(request: HttpRequest):
    return portal_upstream(request, "mail/{session_id}")


@app.post("/api/portal/mail/{mail_id}/read")
def portal_mail_read(mail_id: str, request: HttpRequest, payload: dict):
    suffix = f"mail/{{session_id}}/{quote(mail_id, safe='')}/read"
    return portal_upstream(request, suffix, method="POST", payload=payload)


@app.post("/api/portal/mail/{mail_id}/claim")
def portal_mail_claim(mail_id: str, request: HttpRequest, payload: dict):
    suffix = f"mail/{{session_id}}/{quote(mail_id, safe='')}/claim"
    return portal_upstream(request, suffix, method="POST", payload=payload)


@app.post("/api/portal/mail/{mail_id}/delete")
def portal_mail_delete(mail_id: str, request: HttpRequest, payload: dict):
    suffix = f"mail/{{session_id}}/{quote(mail_id, safe='')}/delete"
    return portal_upstream(request, suffix, method="POST", payload=payload)


@app.post("/api/portal/shop/purchase")
def portal_purchase(request: HttpRequest, payload: dict):
    return portal_upstream(request, "shop/purchase/{session_id}", method="POST", payload=payload)


@app.post("/api/portal/shop/draw")
def portal_draw(request: HttpRequest, payload: dict):
    return portal_upstream(request, "shop/draw/{session_id}", method="POST", payload=payload)


@app.post("/api/portal/fragments/exchange-weapon")
def portal_exchange_weapon_fragments(request: HttpRequest, payload: dict):
    """Relay the authoritative fragment exchange command to the question bank."""
    return portal_upstream(request, "fragments/exchange-weapon/{session_id}", method="POST", payload=payload)


@app.post("/api/portal/assets/equip")
def portal_equip(request: HttpRequest, payload: dict):
    return portal_upstream(request, "assets/equip/{session_id}", method="POST", payload=payload)


@app.post("/api/portal/assets/upgrade")
def portal_upgrade(request: HttpRequest, payload: dict):
    return portal_upstream(request, "assets/upgrade/{session_id}", method="POST", payload=payload)


@app.post("/api/portal/assets/forge")
def portal_forge(request: HttpRequest, payload: dict):
    return portal_upstream(request, "assets/forge/{session_id}", method="POST", payload=payload)


@app.post("/api/portal/assets/forge-weapon")
def portal_forge_weapon(request: HttpRequest, payload: dict):
    """Relay the authoritative weapon workbench command to the question bank."""
    return portal_upstream(request, "assets/forge-weapon/{session_id}", method="POST", payload=payload)


@app.post("/api/portal/assets/disassemble")
def portal_disassemble_asset(request: HttpRequest, payload: dict):
    return portal_upstream(request, "assets/disassemble/{session_id}", method="POST", payload=payload)


@app.post("/api/portal/pets/feed")
def portal_feed_pet(request: HttpRequest, payload: dict):
    return portal_upstream(request, "pets/feed/{session_id}", method="POST", payload=payload)


@app.post("/api/portal/pets/forge")
def portal_forge_pet(request: HttpRequest, payload: dict):
    return portal_upstream(request, "pets/forge/{session_id}", method="POST", payload=payload)


@app.get("/api/portal/achievements")
def portal_achievements(request: HttpRequest):
    return portal_upstream(request, "achievements/{session_id}")


@app.post("/api/portal/achievements/{achievement_id}/claim")
def portal_claim_achievement(achievement_id: str, request: HttpRequest, payload: dict):
    suffix = f"achievements/{{session_id}}/{quote(achievement_id, safe='')}/claim"
    return portal_upstream(request, suffix, method="POST", payload=payload)


@app.get("/api/portal/chests")
def portal_chests(request: HttpRequest):
    return portal_upstream(request, "chests/{session_id}")


@app.post("/api/portal/chests/{chest_id}/unlock")
def portal_unlock_chest(chest_id: str, request: HttpRequest, payload: dict):
    suffix = f"chests/{{session_id}}/{quote(chest_id, safe='')}/unlock"
    return portal_upstream(request, suffix, method="POST", payload=payload)


def normalize_checkin_response(result: dict) -> dict:
    """Keep the cloud-owned run state and normalize its public monster fields."""
    if not isinstance(result, dict):
        return result
    check_in = result.get("checkIn")
    if not isinstance(check_in, dict):
        return result
    monster_source = check_in.get("monster") if isinstance(check_in.get("monster"), dict) else check_in
    monster = normalize_monster_snapshot(monster_source)
    normalized = {**check_in, **monster}
    if _contract_version(check_in) >= 7:
        normalized.update(_normalize_v7_run_fields(check_in, monster))
    response = {**result, "checkIn": normalized}
    answer = result.get("answer")
    if isinstance(answer, dict):
        response["answer"] = normalize_answer_feedback(answer, contract_version=_contract_version(check_in))
    return response


def normalize_battle_response(result: dict) -> dict:
    if not isinstance(result, dict):
        return result
    run = result.get("run")
    if not isinstance(run, dict):
        return result
    monster_source = run.get("monster") if isinstance(run.get("monster"), dict) else run
    monster = normalize_monster_snapshot(monster_source)
    # Run fields contain live combat values; the nested monster is static
    # configuration and must not restore its starting HP or armor.
    normalized = {**monster, **run}
    if _contract_version(run) >= 7:
        normalized.update(_normalize_v7_run_fields(run, monster))
    response = {**result, "run": normalized}
    answer = result.get("answer")
    if isinstance(answer, dict):
        response["answer"] = normalize_answer_feedback(answer, contract_version=_contract_version(run))
    return response


def _contract_version(value: dict) -> int:
    try:
        return max(0, int(value.get("contractVersion", value.get("contract_version", 2))))
    except (TypeError, ValueError, OverflowError):
        return 2


def _normalize_v7_run_fields(run: dict, monster: dict) -> dict:
    def field(camel: str, snake: str, default=None):
        return run.get(camel, run.get(snake, default))

    try:
        answer_combo = max(0, int(field("answerCombo", "answer_combo", 0)))
        soul_layers = max(0, int(field("soulLayersRemaining", "soul_layers_remaining", 0)))
    except (TypeError, ValueError, OverflowError):
        answer_combo = soul_layers = 0
    try:
        soul_damage = max(0, float(field("soulDamage", "soul_damage", 0)))
    except (TypeError, ValueError, OverflowError):
        soul_damage = 0
    current_weapon = field("currentWeaponId", "current_weapon_id")
    loadout = field("weaponLoadout", "weapon_loadout", {})
    switch = field("weaponSwitch", "weapon_switch")
    return {
        "answerCombo": answer_combo,
        "currentWeaponId": current_weapon if isinstance(current_weapon, str) else None,
        "weaponLoadout": normalize_weapon_loadout(loadout),
        "weaponSwitch": normalize_weapon_switch(switch),
        "soulLayersRemaining": soul_layers,
        "soulDamage": soul_damage,
        "monster": monster,
        "skillEvents": normalize_skill_events(field("skillEvents", "skill_events", [])),
    }


def _validate_weapon_loadout(body: dict) -> None:
    """Reject malformed client intent; ownership and durability stay cloud-owned."""
    loadout = body.get("weaponLoadout")
    if loadout is None:
        return
    if not isinstance(loadout, dict):
        raise HTTPException(status_code=422, detail={"code": "VALIDATION_ERROR", "message": "武器配置格式无效"})
    main_id = loadout.get("mainWeaponId")
    secondary = loadout.get("secondaryWeaponIds", [])
    if main_id is not None and (not isinstance(main_id, str) or not main_id.strip()):
        raise HTTPException(status_code=422, detail={"code": "VALIDATION_ERROR", "message": "主武器编号无效"})
    if not isinstance(secondary, list) or len(secondary) > 2 or any(not isinstance(item, str) or not item.strip() for item in secondary):
        raise HTTPException(status_code=422, detail={"code": "VALIDATION_ERROR", "message": "副武器最多选择两把"})
    selected = ([main_id] if main_id else []) + secondary
    if len(selected) > 3 or len(set(selected)) != len(selected):
        raise HTTPException(status_code=422, detail={"code": "VALIDATION_ERROR", "message": "最多携带三把不同武器"})
    carried = loadout.get("carriedWeaponIds")
    if carried is not None and carried != selected:
        raise HTTPException(status_code=422, detail={"code": "VALIDATION_ERROR", "message": "携带武器列表与主副武器不一致"})
    body["weaponLoadout"] = {
        "mainWeaponId": main_id,
        "secondaryWeaponIds": list(secondary),
        "carriedWeaponIds": list(selected),
    }


def _validate_daily_start(body: dict) -> None:
    mode = body.get("dailyMode", "normal")
    if mode not in {"normal", "elite", "boss"}:
        raise HTTPException(status_code=422, detail={"code": "VALIDATION_ERROR", "message": "每日难度无效"})
    body["dailyMode"] = mode
    _validate_weapon_loadout(body)


def _validate_weapon_switch(payload: dict) -> dict:
    value = payload if isinstance(payload, dict) else {}
    target = value.get("targetWeaponId")
    if not isinstance(target, str) or not target.strip():
        raise HTTPException(status_code=422, detail={"code": "VALIDATION_ERROR", "message": "请选择要切换的副武器"})
    request_id = value.get("clientRequestId")
    if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 160:
        raise HTTPException(status_code=422, detail={"code": "VALIDATION_ERROR", "message": "切换武器请求编号无效"})
    result = {"targetWeaponId": target.strip(), "clientRequestId": request_id.strip()}
    if "confirmFirstUseCost" in value:
        if not isinstance(value["confirmFirstUseCost"], bool):
            raise HTTPException(status_code=422, detail={
                "code": "VALIDATION_ERROR", "message": "confirmFirstUseCost must be a boolean",
            })
        result["confirmFirstUseCost"] = value["confirmFirstUseCost"]
    return result


@app.get("/api/portal/check-in")
def portal_checkin(request: HttpRequest):
    return normalize_checkin_response(portal_upstream(request, "check-in/{session_id}"))


@app.post("/api/portal/check-in/start")
def portal_start_checkin(request: HttpRequest, payload: dict):
    body = dict(payload or {})
    _validate_daily_start(body)
    result = portal_upstream(request, "check-in/{session_id}/start", method="POST", payload=body)
    return normalize_checkin_response(result)


@app.get("/api/portal/check-in/preview")
def portal_checkin_preview(request: HttpRequest):
    try:
        result = portal_upstream(request, "check-in/preview/{session_id}")
    except HTTPException as error:
        # The preview is cosmetic; older question-bank deployments may not
        # expose it yet. Keep the check-in itself usable with its default art.
        if error.status_code != 404:
            raise
        result = {}
    raw_daily_monster = result.get("dailyMonster")
    if isinstance(raw_daily_monster, dict):
        raw_daily_monster = dict(raw_daily_monster)
        if not raw_daily_monster.get("series") and result.get("dailyMonsterSeries"):
            raw_daily_monster["series"] = result["dailyMonsterSeries"]
        for key in ("dailyDate", "assignmentId", "seriesId", "monsterAssignmentVersion"):
            if key not in raw_daily_monster and key in result:
                raw_daily_monster[key] = result[key]
    daily_monster = normalize_daily_monster(raw_daily_monster)
    version = _contract_version(result)
    return {
        "contractVersion": 8 if version >= 8 else 7 if version >= 7 or daily_monster.get("series") else 2,
        "dailyMonster": daily_monster,
    }


@app.get("/api/portal/monsters")
def portal_monsters(request: HttpRequest):
    return normalize_monster_catalog(portal_upstream(request, "monsters/{session_id}"))


@app.get("/api/portal/check-in/assets/{question_index}/{asset_index}")
def portal_checkin_asset(question_index: int, asset_index: int, request: HttpRequest):
    if not (0 <= question_index < 200 and 0 <= asset_index < 32):
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "题目图片不存在"})
    session_id, game_token = portal_credentials(request)
    path = f"/api/cloud/game/portal/check-in/{session_id}/assets/{question_index}/{asset_index}"
    return question_bank_asset_request(path, game_token=game_token)


@app.post("/api/portal/check-in/answer")
def portal_answer_checkin(request: HttpRequest, payload: dict):
    result = portal_upstream(request, "check-in/{session_id}/answer", method="POST", payload=payload)
    return normalize_checkin_response(result)


@app.post("/api/portal/check-in/question-reports")
def portal_report_checkin_question(request: HttpRequest, payload: dict):
    body = {
        key: payload[key]
        for key in ("questionId", "clientRequestId", "type", "description", "questionInstanceId")
        if key in payload
    }
    result = portal_upstream(request, "check-in/{session_id}/question-reports", method="POST", payload=body)
    return normalize_checkin_response(result)


@app.post("/api/portal/check-in/weapon-switch")
def portal_request_checkin_weapon_switch(request: HttpRequest, payload: dict):
    body = _validate_weapon_switch(payload)
    result = portal_upstream(request, "check-in/{session_id}/weapon-switch", method="POST", payload=body)
    return normalize_checkin_response(result)


@app.put("/api/portal/check-in/timer")
def portal_checkpoint_checkin_timer(request: HttpRequest, payload: dict):
    result = portal_upstream(request, "check-in/{session_id}/timer", method="PUT", payload=payload)
    return normalize_checkin_response(result)


@app.post("/api/portal/check-in/pause")
def portal_pause_checkin(request: HttpRequest, payload: dict):
    result = portal_upstream(request, "check-in/{session_id}/pause", method="POST", payload=payload)
    return normalize_checkin_response(result)


@app.post("/api/portal/check-in/abandon")
def portal_abandon_checkin(request: HttpRequest, payload: dict):
    result = portal_upstream(request, "check-in/{session_id}/abandon", method="POST", payload=payload)
    return normalize_checkin_response(result)


@app.post("/api/portal/check-in/retry")
def portal_retry_checkin(request: HttpRequest, payload: dict):
    result = portal_upstream(request, "check-in/{session_id}/retry", method="POST", payload=payload)
    return normalize_checkin_response(result)


@app.get("/api/portal/dungeons/catalog")
def portal_dungeon_catalog(request: HttpRequest):
    """Return the published chapter catalog without exposing answer keys."""
    session_id, game_token = portal_credentials(request)
    unlock_state = question_bank_request(
        f"/api/cloud/game/portal/dungeons/{session_id}/catalog", game_token=game_token
    )
    unlock_map = {
        (str(item.get("dungeonId") or ""), str(item.get("difficulty") or "")): item
        for item in unlock_state.get("stages", []) if isinstance(item, dict)
    }
    published = {}
    legacy_map_exclusions = set()
    difficulty_metadata = {
        item[0]: item[1:]
        for item in GAME_DIFFICULTIES
    }
    for (dungeon_id, difficulty), unlock in sorted(unlock_map.items()):
        if difficulty not in difficulty_metadata:
            continue
        if dungeon_id in legacy_map_exclusions:
            continue
        difficulty_title, recommended_power, power_cap, total_durability = difficulty_metadata[difficulty]
        default_enemy_hp = total_durability / 2
        default_enemy_armor = total_durability - default_enemy_hp
        package_path = f"/api/game-source/dungeons/{quote(dungeon_id, safe='')}/packages/latest"
        try:
            package = question_bank_request(package_path, game_token=game_token)
        except HTTPException:
            # Existing v2 packages remain readable while a dungeon has not
            # yet been re-exported as one shared v3 package.
            try:
                package = question_bank_request(
                    f"/api/game-source/dungeons/{quote(dungeon_id, safe='')}/packages/{difficulty}/latest",
                    game_token=game_token,
                )
            except HTTPException:
                continue
        summary = package.get("package") if isinstance(package.get("package"), dict) else package
        if not isinstance(summary, dict):
            continue
        presentation = GAME_DUNGEON_PRESENTATION.get(dungeon_id, {})
        fallback_title, fallback_enemy = next(
            ((title, enemy) for known_id, title, enemy in GAME_DUNGEONS if known_id == dungeon_id),
            (str(summary.get("title") or dungeon_id), "守路人"),
        )
        key = f"{dungeon_id}:{difficulty}"
        monster = normalize_monster_snapshot({
            "monsterId": unlock.get("monsterId") or summary.get("monsterId") or presentation.get("monsterId"),
            "name": unlock.get("enemyName") or summary.get("enemyName") or presentation.get("enemyName") or fallback_enemy,
            "armorType": unlock.get("armorType") or summary.get("armorType") or presentation.get("armorType"),
            "race": unlock.get("monsterRace") or unlock.get("race") or summary.get("monsterRace") or summary.get("race"),
            "tier": unlock.get("monsterTier") or unlock.get("tier") or summary.get("monsterTier") or summary.get("tier"),
            "spriteId": unlock.get("monsterSpriteId") or unlock.get("spriteId") or summary.get("monsterSpriteId") or summary.get("spriteId"),
        })
        published[key] = {
            "dungeonId": dungeon_id,
            "chapterId": str(unlock.get("chapterId") or summary.get("chapterId") or presentation.get("chapterId") or "custom-dungeons"),
            "chapterTitle": str(unlock.get("chapterTitle") or summary.get("chapterTitle") or presentation.get("chapterTitle") or "自定义副本"),
            "title": str(unlock.get("title") or summary.get("title") or presentation.get("title") or fallback_title),
            "nodeId": str(summary.get("nodeId") or summary.get("node_id") or dungeon_id),
            "nodeTitle": str(summary.get("nodeTitle") or summary.get("node_title") or summary.get("title") or ""),
            "enemyName": monster["name"],
            "monsterId": monster["monsterId"],
            "monsterRace": monster["race"],
            "monsterTier": monster["tier"],
            "monsterSpriteId": monster["spriteId"],
            "monsterAssignmentVersion": unlock.get("monsterAssignmentVersion") or summary.get("monsterAssignmentVersion"),
            "monsterAssignmentDate": unlock.get("monsterAssignmentDate") or summary.get("monsterAssignmentDate"),
            "armorType": monster["armorType"],
            "armor": monster["armor"],
            "difficulty": difficulty,
            "difficultyTitle": difficulty_title,
            "recommendedPower": recommended_power,
            "powerCap": power_cap,
            "enemyMaxHp": int(unlock.get("enemyMaxHp") or summary.get("enemyMaxHp") or default_enemy_hp),
            "enemyMaxArmor": int(unlock.get("enemyMaxArmor") or summary.get("enemyMaxArmor") or default_enemy_armor),
            "packageName": summary.get("packageName"),
            "packageVersion": summary.get("packageVersion"),
            "contentVersion": summary.get("contentVersion"),
            "questionCount": int(summary.get("questionCount") or 0),
            "initialQuestionCount": int(summary.get("initialQuestionCount") or 20),
            "cleared": bool(unlock.get("cleared")),
            # Published difficulties have no predecessor requirement in the map UI.
            "unlocked": True,
            "sequence": int(unlock.get("sequence") or summary.get("sequence") or 0),
            "majorDungeonId": unlock.get("majorDungeonId") or summary.get("majorDungeonId"),
            "majorDungeonTitle": unlock.get("majorDungeonTitle") or summary.get("majorDungeonTitle"),
            "unlockAfterDungeonId": unlock.get("unlockAfterDungeonId") or summary.get("unlockAfterDungeonId"),
            "unlockAfterDifficulty": unlock.get("unlockAfterDifficulty") or summary.get("unlockAfterDifficulty"),
            "clearRewardCoins": int(
                unlock.get("clearRewardCoins") if unlock.get("clearRewardCoins") is not None
                else summary.get("clearRewardCoins") if summary.get("clearRewardCoins") is not None
                else (100 if difficulty == "basic" else 200 if difficulty == "medium" else 0)
            ),
            "published": True,
        }

    dungeon_ids = sorted(
        {
            key.split(":", 1)[0]
            for key in published
            if key.split(":", 1)[0] not in legacy_map_exclusions
        },
        key=lambda dungeon_id: min(
            (int(item.get("sequence") or 0) for item in published.values() if item["dungeonId"] == dungeon_id and int(item.get("sequence") or 0) > 0),
            default=10000,
        ),
    )
    dungeons = []
    for dungeon_id in dungeon_ids:
        stages = [published[key] for key in sorted(
            (key for key in published if key.startswith(f"{dungeon_id}:")),
            key=lambda value: (
                int(published[value].get("sequence") or 0) or 10000,
                {item[0]: index for index, item in enumerate(GAME_DIFFICULTIES)}.get(value.split(":", 1)[1], 99),
            ),
        )]
        first = stages[0]
        dungeons.append({
            "dungeonId": dungeon_id,
            "chapterId": first.get("chapterId"),
            "chapterTitle": first.get("chapterTitle"),
            "title": first.get("title") or dungeon_id,
            "enemyName": first.get("enemyName") or "守路人",
            "monsterId": first.get("monsterId"),
            "monsterRace": first.get("monsterRace"),
            "monsterTier": first.get("monsterTier"),
            "monsterSpriteId": first.get("monsterSpriteId"),
            "monsterAssignmentVersion": first.get("monsterAssignmentVersion"),
            "monsterAssignmentDate": first.get("monsterAssignmentDate"),
            "armorType": first.get("armorType"),
            "mapVisible": dungeon_id not in legacy_map_exclusions,
            "stages": stages,
        })
    return normalize_catalog({"dungeons": dungeons})


@app.get("/api/game-source/dungeon-assets/{content_version}/{asset_name}")
def portal_dungeon_asset(content_version: str, asset_name: str, request: HttpRequest):
    portal_credentials(request)
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", content_version or ""):
        raise HTTPException(status_code=400, detail={"code": "VALIDATION_ERROR", "message": "图片版本标识无效"})
    if not re.fullmatch(r"[0-9a-f]{64}\.(png|jpg|jpeg|gif|webp)", asset_name or "", re.I):
        raise HTTPException(status_code=400, detail={"code": "VALIDATION_ERROR", "message": "图片资源标识无效"})
    _, game_token = portal_credentials(request)
    path = f"/api/game-source/dungeon-assets/{quote(content_version, safe=':')}/{quote(asset_name, safe='.') }"
    return question_bank_asset_request(path, game_token=game_token)


@app.post("/api/portal/dungeons/{dungeon_id}/runs")
def portal_start_run(dungeon_id: str, request: HttpRequest, payload: dict):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,79}", dungeon_id or ""):
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "副本不存在"})
    body = dict(payload or {})
    requested_dungeon = str(body.get("dungeonId") or dungeon_id)
    difficulty = str(body.get("difficulty") or "basic")
    if requested_dungeon != dungeon_id or difficulty not in {item[0] for item in GAME_DIFFICULTIES}:
        raise HTTPException(status_code=422, detail={"code": "VALIDATION_ERROR", "message": "关卡或难度无效"})
    body["dungeonId"] = dungeon_id
    body["difficulty"] = difficulty
    _validate_weapon_loadout(body)

    return normalize_battle_response(portal_upstream(request, "dungeons/{session_id}/runs", method="POST", payload=body))


@app.get("/api/portal/dungeons/runs/{run_id}")
def portal_get_run(run_id: str, request: HttpRequest):
    suffix = f"dungeons/{{session_id}}/runs/{quote(run_id, safe='')}"
    return normalize_battle_response(portal_upstream(request, suffix))


@app.post("/api/portal/dungeons/runs/{run_id}/answer")
def portal_answer_run(run_id: str, request: HttpRequest, payload: dict):
    suffix = f"dungeons/{{session_id}}/runs/{quote(run_id, safe='')}/answer"
    return normalize_battle_response(portal_upstream(request, suffix, method="POST", payload=payload))


@app.post("/api/portal/dungeons/runs/{run_id}/weapon-switch")
def portal_request_run_weapon_switch(run_id: str, request: HttpRequest, payload: dict):
    body = _validate_weapon_switch(payload)
    suffix = f"dungeons/{{session_id}}/runs/{quote(run_id, safe='')}/weapon-switch"
    return normalize_battle_response(portal_upstream(request, suffix, method="POST", payload=body))


@app.post("/api/portal/dungeons/runs/{run_id}/timeout")
def portal_timeout_run(run_id: str, request: HttpRequest, payload: dict):
    suffix = f"dungeons/{{session_id}}/runs/{quote(run_id, safe='')}/timeout"
    return normalize_battle_response(portal_upstream(request, suffix, method="POST", payload=payload))


@app.post("/api/portal/dungeons/runs/{run_id}/question-reports")
def portal_report_question(run_id: str, request: HttpRequest, payload: dict):
    suffix = f"dungeons/{{session_id}}/runs/{quote(run_id, safe='')}/question-reports"
    body = {
        key: payload[key]
        for key in ("questionId", "clientRequestId", "type", "description", "questionInstanceId")
        if key in payload
    }
    return normalize_battle_response(portal_upstream(request, suffix, method="POST", payload=body))


@app.post("/api/portal/runs/{run_id}/feedback")
def portal_submit_run_feedback(run_id: str, request: HttpRequest, payload: dict):
    suffix = f"runs/{{session_id}}/{quote(run_id, safe='')}/feedback"
    body = {
        key: payload[key]
        for key in ("clientRequestId", "description")
        if key in payload
    }
    return portal_upstream(request, suffix, method="POST", payload=body)


@app.post("/api/portal/dungeons/runs/{run_id}/pause")
def portal_pause_run(run_id: str, request: HttpRequest):
    suffix = f"dungeons/{{session_id}}/runs/{quote(run_id, safe='')}/pause"
    return normalize_battle_response(portal_upstream(request, suffix, method="POST", payload={}))


@app.post("/api/portal/dungeons/runs/{run_id}/resume")
def portal_resume_run(run_id: str, request: HttpRequest):
    suffix = f"dungeons/{{session_id}}/runs/{quote(run_id, safe='')}/resume"
    return normalize_battle_response(portal_upstream(request, suffix, method="POST", payload={}))


@app.post("/api/portal/dungeons/runs/{run_id}/abandon")
def portal_abandon_run(run_id: str, request: HttpRequest, payload: dict | None = None):
    suffix = f"dungeons/{{session_id}}/runs/{quote(run_id, safe='')}/abandon"
    return normalize_battle_response(portal_upstream(request, suffix, method="POST", payload=payload or {}))



