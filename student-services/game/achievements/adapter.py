"""Cloud-backed achievement projection and claim request boundary.

This module never awards coins or decides whether a run qualifies.  It only
normalizes cloud snapshots, projects confirmed completion events, and forwards
an idempotent claim command to the integration transport.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from hashlib import sha256
import json


ACHIEVEMENT_KINDS = ("first_clear", "no_damage")
REQUIRED_CLAIM_FIELDS = ("achievementId", "clientRequestId", "expectedRevision")
NO_INJURY_BLADE_BLUEPRINT = {
    "kind": "shop_purchase_access",
    "itemId": "no-injury-blade-blueprint",
    "name": "无伤之刃1蓝图购买资格",
}
RATIONAL_DUNGEON_IDS = {
    "youlishujiajian",
    "youlishuchengchu",
    "youlishuchengfang",
    "youlishuhunhe",
    "rational-numbers-add-subtract",
    "rational-numbers-multiply-divide",
    "rational-numbers-powers",
    "rational-numbers-mixed-operations",
}
BLUEPRINT_UNLOCK_ACHIEVEMENT_ID = "youlishujiajian:basic:no_damage"


def normalize_achievement_snapshot(raw: Mapping | None) -> dict:
    """Return the fixed ``gameState.achievements`` projection shape."""

    value = raw if isinstance(raw, Mapping) else {}
    unlocked = _string_ids(value.get("unlockedIds", value.get("unlocked_ids")))
    claimable = _string_ids(value.get("claimableIds", value.get("claimable_ids")))
    # A cloud snapshot must not expose an achievement in both states.
    unlocked_set = set(unlocked)
    claimable = [item for item in claimable if item not in unlocked_set]
    items = _normalize_items(value.get("items"))
    return {
        "unlockedIds": unlocked,
        "claimableIds": claimable,
        "items": items,
        "revision": max(0, _integer(value.get("revision"))),
    }


def _normalize_items(value: object) -> list[dict]:
    if not isinstance(value, (list, tuple)):
        return []
    items: list[dict] = []
    for raw_item in value:
        if not isinstance(raw_item, Mapping):
            continue
        identifier = str(raw_item.get("achievementId", raw_item.get("achievement_id", "")) or "").strip()
        dungeon_id = str(raw_item.get("dungeonId", raw_item.get("dungeon_id", "")) or "").strip()
        difficulty = str(raw_item.get("difficulty", "") or "").strip()
        kind = str(raw_item.get("kind", "") or "").strip()
        status = str(raw_item.get("status", "") or "").strip()
        if not identifier or not dungeon_id or not difficulty or kind not in ACHIEVEMENT_KINDS or status not in ("claimable", "claimed"):
            continue
        reward = _integer(raw_item.get("rewardCoins", raw_item.get("reward_coins")), -1)
        if reward < 0:
            continue
        bonus_unlocks = _normalize_bonus_unlocks(raw_item.get("bonusUnlocks", raw_item.get("bonus_unlocks")))
        # These rational-number achievements all share the frozen 100-coin reward.
        if dungeon_id in RATIONAL_DUNGEON_IDS and kind == "no_damage":
            reward = 100
        # Claiming this one achievement additionally opens blueprint purchase access.
        if (
            identifier == BLUEPRINT_UNLOCK_ACHIEVEMENT_ID
            or (dungeon_id == "youlishujiajian" and difficulty == "basic" and kind == "no_damage")
        ):
            bonus_unlocks = [dict(NO_INJURY_BLADE_BLUEPRINT)]
        items.append({
            "achievementId": identifier,
            "dungeonId": dungeon_id,
            "difficulty": difficulty,
            "kind": kind,
            "status": status,
            "rewardCoins": reward,
            "rewardDiamonds": max(0, _integer(raw_item.get("rewardDiamonds", raw_item.get("reward_diamonds")))),
            "bonusUnlocks": bonus_unlocks,
            "sourceRunId": str(raw_item.get("sourceRunId", raw_item.get("source_run_id", "")) or ""),
            "createdAt": raw_item.get("createdAt", raw_item.get("created_at")),
        })
    return items


def _normalize_bonus_unlocks(value: object) -> list[dict]:
    """Keep only contract-defined unlocks; unknown entries are not displayed."""
    if not isinstance(value, (list, tuple)):
        return []
    output: list[dict] = []
    for item in value:
        if not isinstance(item, Mapping):
            continue
        if item.get("kind") != "shop_purchase_access":
            continue
        item_id = str(item.get("itemId", item.get("item_id", "")) or "").strip()
        name = str(item.get("name", "") or "").strip()
        if item_id == "no-injury-blade-blueprint" and name:
            entry = {"kind": "shop_purchase_access", "itemId": item_id, "name": name}
            if entry not in output:
                output.append(entry)
    return output


def achievement_id(dungeon_id: object, difficulty: object, kind: str) -> str:
    """Build the stable public id used by the completion projection."""

    dungeon = str(dungeon_id or "").strip()
    level = str(difficulty or "").strip()
    if kind not in ACHIEVEMENT_KINDS or not dungeon or not level:
        raise ValueError("dungeonId, difficulty and a supported achievement kind are required")
    return f"{dungeon}:{level}:{kind}"


def project_confirmed_completion(snapshot: Mapping | None, event: Mapping | None) -> dict:
    """Project one *confirmed successful* run event into achievements.

    The event must carry the server's completion facts.  Local battle state,
    damage calculations, and failed runs are intentionally ignored.
    """

    result = normalize_achievement_snapshot(snapshot)
    value = event if isinstance(event, Mapping) else {}
    run = value.get("run") if isinstance(value.get("run"), Mapping) else value
    outcome = str(run.get("outcome") or run.get("result") or "").lower()
    confirmed = value.get("confirmed", run.get("confirmed", True))
    if outcome != "success" or confirmed is not True:
        return result

    dungeon_id = run.get("dungeonId", run.get("dungeon_id"))
    difficulty = run.get("difficulty") or run.get("tier")
    if not dungeon_id or not difficulty:
        return result

    ids = [achievement_id(dungeon_id, difficulty, "first_clear")]
    no_damage = run.get("noDamage", run.get("no_damage"))
    if no_damage is True:
        ids.append(achievement_id(dungeon_id, difficulty, "no_damage"))
    known = set(result["unlockedIds"]) | set(result["claimableIds"])
    result["claimableIds"].extend(item for item in ids if item not in known)
    if "revision" in value or "revision" in run:
        result["revision"] = max(0, _integer(value.get("revision", run.get("revision"))))
    return result


def build_claim_request(achievement_id_value: object, client_request_id: object, expected_revision: object) -> dict:
    """Validate and shape a claim command for the integration adapter."""

    achievement = str(achievement_id_value or "").strip()
    request_id = str(client_request_id or "").strip()
    if not achievement:
        raise ValueError("achievementId must be a non-empty value")
    if not request_id or len(request_id) > 160:
        raise ValueError("clientRequestId must be a non-empty value of at most 160 characters")
    revision = _integer(expected_revision, -1)
    if revision < 0:
        raise ValueError("expectedRevision must be a non-negative integer")
    return {
        "achievementId": achievement,
        "clientRequestId": request_id,
        "expectedRevision": revision,
    }


class AchievementsAdapter:
    """Adapter for cloud snapshot and claim commands.

    ``transport`` is supplied by integration and is expected to accept the
    frozen operation name and JSON body.  The small request cache makes local
    retries reuse the original response; the cloud remains authoritative.
    """

    def __init__(self, transport: Callable[[str, Mapping], Mapping] | None = None) -> None:
        self._transport = transport
        self._snapshot = normalize_achievement_snapshot(None)
        self._requests: dict[str, tuple[str, dict]] = {}

    def get_snapshot(self) -> dict:
        if self._transport is None:
            return deepcopy(self._snapshot)
        response = self._transport("getAchievements", {})
        self._snapshot = normalize_achievement_snapshot(response.get("data", response) if isinstance(response, Mapping) else None)
        return deepcopy(self._snapshot)

    def claim(self, achievement_id_value: object, client_request_id: object, expected_revision: object) -> Mapping:
        request = build_claim_request(achievement_id_value, client_request_id, expected_revision)
        fingerprint = _fingerprint(request)
        previous = self._requests.get(request["clientRequestId"])
        if previous:
            if previous[0] != fingerprint:
                return _error("IDEMPOTENCY_CONFLICT", "clientRequestId was already used with different content", request["clientRequestId"])
            return deepcopy(previous[1])
        if self._transport is None:
            response: Mapping = _error("UPSTREAM_UNAVAILABLE", "achievement claim transport is not configured", request["clientRequestId"])
        else:
            response = self._transport("claimAchievement", request)
            response = response if isinstance(response, Mapping) else _error("UPSTREAM_UNAVAILABLE", "invalid achievement claim response", request["clientRequestId"])
        self._requests[request["clientRequestId"]] = (fingerprint, dict(response))
        if response.get("ok") is True and isinstance(response.get("data"), Mapping):
            self._snapshot = normalize_achievement_snapshot(response["data"])
        return deepcopy(response)


def _string_ids(value: object) -> list[str]:
    if not isinstance(value, (list, tuple, set)):
        return []
    output: list[str] = []
    for item in value:
        identifier = str(item or "").strip()
        if identifier and identifier not in output:
            output.append(identifier)
    return output


def _fingerprint(value: Mapping) -> str:
    payload = json.dumps(dict(value), ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return sha256(payload.encode("utf-8")).hexdigest()


def _error(code: str, message: str, request_id: str) -> dict:
    return {"ok": False, "data": None, "error": {"code": code, "message": message, "retryable": code == "UPSTREAM_UNAVAILABLE", "requestId": request_id}}


def _integer(value: object, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default
