"""Small boundary helpers; business authority remains in the question bank."""

from __future__ import annotations

from collections.abc import Mapping


DAILY_MODES = {"normal", "elite", "boss"}
DUNGEON_DIFFICULTIES = {"basic", "medium", "advanced"}


def require_client_request_id(value: object) -> str:
    request_id = str(value or "").strip()
    if not request_id or len(request_id) > 160:
        raise ValueError("clientRequestId must be a non-empty value of at most 160 characters")
    return request_id


def normalize_error(raw: Mapping | None, *, request_id: str = "") -> dict:
    value = raw if isinstance(raw, Mapping) else {}
    return {
        "code": str(value.get("code") or "UPSTREAM_UNAVAILABLE"),
        "message": str(value.get("message") or "题库服务暂时不可用"),
        "retryable": bool(value.get("retryable", False)),
        "requestId": str(value.get("requestId") or value.get("request_id") or request_id or ""),
    }


def build_daily_start_payload(
    assignment_id: str,
    daily_mode: str,
    weapon_loadout: Mapping,
    client_request_id: str,
) -> dict:
    """Validate and preserve the student's v7 daily selection for the cloud."""
    assignment = str(assignment_id or "").strip()
    mode = str(daily_mode or "").strip()
    if not assignment:
        raise ValueError("assignmentId is required")
    if mode not in DAILY_MODES:
        raise ValueError("dailyMode must be normal, elite, or boss")
    return {
        "assignmentId": assignment,
        "dailyMode": mode,
        "weaponLoadout": validate_weapon_loadout(weapon_loadout),
        "clientRequestId": require_client_request_id(client_request_id),
    }


def build_dungeon_start_payload(
    dungeon_id: str,
    difficulty: str,
    weapon_loadout: Mapping,
    client_request_id: str,
) -> dict:
    """Build a v7 dungeon start intent without performing local asset checks."""
    dungeon = str(dungeon_id or "").strip()
    level = str(difficulty or "").strip()
    if not dungeon:
        raise ValueError("dungeonId is required")
    if level not in DUNGEON_DIFFICULTIES:
        raise ValueError("difficulty must be basic, medium, or advanced")
    return {
        "dungeonId": dungeon,
        "difficulty": level,
        "weaponLoadout": validate_weapon_loadout(weapon_loadout),
        "clientRequestId": require_client_request_id(client_request_id),
    }


def build_weapon_loadout_payload(raw: Mapping) -> dict:
    """Validate only shape and selection consistency; cloud owns asset checks."""
    if not isinstance(raw, Mapping):
        raise ValueError("weaponLoadout must be an object")
    main = raw.get("mainWeaponId")
    if main is not None and (not isinstance(main, str) or not main.strip()):
        raise ValueError("mainWeaponId must be a non-empty string or null")
    secondary = raw.get("secondaryWeaponIds", [])
    if not isinstance(secondary, list) or len(secondary) > 2 or any(
        not isinstance(item, str) or not item.strip() for item in secondary
    ):
        raise ValueError("secondaryWeaponIds may contain at most two weapon ids")
    selected = ([main.strip()] if isinstance(main, str) else []) + [item.strip() for item in secondary]
    if len(selected) > 3 or len(set(selected)) != len(selected):
        raise ValueError("weaponLoadout must contain at most three distinct weapons")
    carried = raw.get("carriedWeaponIds", selected)
    if carried != selected:
        raise ValueError("carriedWeaponIds must match main and secondary weapons")
    return {
        "mainWeaponId": main.strip() if isinstance(main, str) else None,
        "secondaryWeaponIds": [item.strip() for item in secondary],
        "carriedWeaponIds": selected,
    }


def validate_weapon_loadout(raw: Mapping) -> dict:
    return build_weapon_loadout_payload(raw)


def build_weapon_switch_payload(target_weapon_id: str, client_request_id: str) -> dict:
    target = str(target_weapon_id or "").strip()
    if not target:
        raise ValueError("targetWeaponId is required")
    return {
        "targetWeaponId": target,
        "clientRequestId": require_client_request_id(client_request_id),
    }


def build_weapon_switch_answer_payload(
    question_id: str,
    answer: str,
    target_weapon_id: str,
    client_request_id: str,
) -> dict:
    question = str(question_id or "").strip()
    if not question:
        raise ValueError("questionId is required")
    if not isinstance(answer, str) or not answer.strip():
        raise ValueError("answer is required")
    # The cloud resolves source-weapon attack, hit effects, combo and switch.
    return {
        "questionId": question,
        "answer": answer.strip(),
        "action": "weapon_switch",
        **build_weapon_switch_payload(target_weapon_id, client_request_id),
    }


def build_question_pool_exhausted_command(run_id: str, client_request_id: str) -> dict:
    """Create a backend-only idempotent command; identity and time are omitted."""
    run = str(run_id or "").strip()
    if not run:
        raise ValueError("runId is required")
    return {"runId": run, "clientRequestId": require_client_request_id(client_request_id)}


def normalize_confirmed_answer(raw: Mapping | None) -> dict | None:
    """Preserve the cloud confirmation envelope, including all v7-owned fields."""
    if not isinstance(raw, Mapping):
        return None
    # Copy without interpreting settlement, skill events, daily multipliers, or
    # report identity. Their values are authoritative only when cloud-confirmed.
    result = dict(raw)
    version = raw.get("contractVersion", raw.get("contract_version"))
    try:
        version = int(version) if version is not None else 2
    except (TypeError, ValueError, OverflowError):
        version = 2
    if version >= 7:
        result["contractVersion"] = version
    return result
