"""Cloud-backed chest and three-variable lock projection helpers.

The game service does not solve locks or grant rewards.  It only normalizes
the public lock question, creates an idempotent command, and applies the
authoritative cloud response to the ``chests`` projection.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
import json


LOCK_STATUSES = {"locked", "warning", "opened", "destroyed"}
CHEST_STATUSES = {"locked", "claimable", "warning", "opened", "destroyed"}
HIGHEST_DIFFICULTIES = {"advanced", "high", "highest", "hardest"}
CHEST_TIERS = {"basic", "medium", "advanced"}


def normalize_chest_drop(raw: Mapping | None) -> dict | None:
    """Accept a cloud-confirmed chest drop only for a successful top tier run.

    This is a filter for an already-authoritative battle response.  It does
    not create a chest, settle currency, or infer a run's difficulty.
    """

    value = raw if isinstance(raw, Mapping) else {}
    outcome = str(value.get("outcome") or "").lower()
    difficulty = str(value.get("difficulty") or value.get("difficultyId") or value.get("difficulty_id") or "").lower()
    chest = value.get("chest") if isinstance(value.get("chest"), Mapping) else value
    chest_id = chest.get("chestId") or chest.get("chest_id") if isinstance(chest, Mapping) else None
    # v3 chest drops are based on server-confirmed overflow energy, not dungeon
    # difficulty.  Keep the old highest-difficulty filter for v2 responses.
    is_v3 = _integer(chest.get("contractVersion", value.get("contractVersion"))) >= 3 if isinstance(chest, Mapping) else False
    if outcome not in {"success", "completed", "won"} or not chest_id:
        return None
    if not is_v3 and difficulty not in {item.lower() for item in HIGHEST_DIFFICULTIES}:
        return None
    return normalize_chest(chest)


def normalize_chest_result(raw: Mapping | None) -> dict:
    """Project cloud-confirmed chest energy and soul metadata without settlement.

    Soul review never contributes new chest energy.  During that phase retain
    only the last energy total explicitly returned by the server and suppress
    any per-answer gain.  This adapter does not derive energy or chest rewards.
    """

    value = raw if isinstance(raw, Mapping) else {}
    version = _integer(value.get("contractVersion", value.get("contract_version")))
    version = max(version, 7 if any(
        key in value for key in ("soulDamage", "soul_damage", "soulLayersRemaining", "soul_layers_remaining")
    ) else 0)
    phase = str(value.get("phase") or "")
    in_soul_review = phase in {"soul", "review"}
    chest_energy = _optional_number(value.get("chestEnergy", value.get("chest_energy")))
    gained = _optional_number(value.get("chestEnergyGained", value.get("chest_energy_gained")))
    if version >= 7 and in_soul_review:
        gained = 0
    return {
        "contractVersion": version,
        "phase": phase or None,
        "chestEnergy": chest_energy,
        "chestEnergyGained": gained,
        "soulDamage": _optional_number(value.get("soulDamage", value.get("soul_damage"))) if version >= 7 else None,
        "soulLayersRemaining": _optional_integer(value.get("soulLayersRemaining", value.get("soul_layers_remaining"))) if version >= 7 else None,
        "chest": normalize_chest_drop(value),
    }


def normalize_chest_snapshot(raw: Mapping | None) -> dict:
    """Normalize a cloud snapshot while keeping explicit null values.

    ``chests`` and ``locks`` are read-only detail used by the chest page.  A
    state handler may project only ``ownedChestIds``, ``activeLockId`` and
    ``revision`` into ``gameState.chests``.
    """

    value = raw if isinstance(raw, Mapping) else {}
    envelope_version = max(0, _integer(value.get("contractVersion", value.get("contract_version"))))
    # Account snapshots may wrap the chest projection under ``chests``.
    if isinstance(value.get("chests"), Mapping):
        value = value["chests"]
    raw_items = value.get("chests")
    if not isinstance(raw_items, list):
        raw_items = value.get("ownedChests")
    items = [normalize_chest(item) for item in raw_items if isinstance(item, Mapping)] if isinstance(raw_items, list) else []
    ids = value.get("ownedChestIds")
    if not isinstance(ids, list):
        ids = value.get("owned_chest_ids")
    if not isinstance(ids, list):
        ids = [item["chestId"] for item in items if item["chestId"]]
    ids = _unique_strings(ids)
    # A server may return only IDs in the fixed projection.  Do not invent
    # chest records or lock questions in that case.
    locks = [item["lock"] for item in items if item.get("lock") is not None]
    return {
        "contractVersion": envelope_version,
        "ownedChestIds": ids,
        "activeLockId": value.get("activeLockId") or value.get("active_lock_id"),
        "revision": max(0, _integer(value.get("revision"))),
        "chests": items,
        "locks": locks,
    }


def normalize_chest(raw: Mapping) -> dict:
    """Normalize a server-owned chest without inferring rewards."""

    lock = raw.get("lock") if isinstance(raw.get("lock"), Mapping) else None
    if lock is None and isinstance(raw.get("lockSnapshot"), Mapping):
        lock = raw["lockSnapshot"]
    status = str(raw.get("status") or "locked")
    if status not in CHEST_STATUSES:
        status = "locked"
    tier = raw.get("tier")
    tier = str(tier) if tier in CHEST_TIERS else None
    return {
        "contractVersion": _integer(raw.get("contractVersion")),
        "chestId": str(raw.get("chestId") or raw.get("chest_id") or ""),
        "tier": tier,
        "energyThreshold": _optional_integer(raw.get("energyThreshold", raw.get("energy_threshold"))),
        "diamondReward": _optional_integer(raw.get("diamondReward", raw.get("diamond_reward"))),
        "sourceRunId": raw.get("sourceRunId") or raw.get("source_run_id"),
        "status": status,
        "settlementTransactionId": raw.get("settlementTransactionId") or raw.get("settlement_transaction_id"),
        "lock": normalize_lock(lock) if lock is not None else None,
        "settlement": _mapping_or_none(raw.get("settlement")),
        "revision": max(0, _integer(raw.get("revision"))),
    }


def normalize_lock(raw: Mapping | None) -> dict | None:
    """Normalize a lock and deliberately omit solution/answer fields."""

    if not isinstance(raw, Mapping):
        return None
    status = str(raw.get("status") or raw.get("lockStatus") or raw.get("lock_status") or "locked")
    if status not in LOCK_STATUSES:
        status = "locked"
    question = raw.get("question") if isinstance(raw.get("question"), Mapping) else raw
    return {
        "lockId": str(raw.get("lockId") or raw.get("lock_id") or ""),
        "chestId": str(raw.get("chestId") or raw.get("chest_id") or ""),
        "status": status,
        "attemptCount": max(0, _integer(raw.get("attemptCount", raw.get("attempt_count")))),
        "question": normalize_lock_question(question),
    }


def normalize_lock_question(raw: Mapping | None) -> dict:
    """Return only the public equation and digit ranges for a lock."""

    value = raw if isinstance(raw, Mapping) else {}
    ranges = value.get("ranges") if isinstance(value.get("ranges"), Mapping) else {}
    equations = value.get("equations")
    if not isinstance(equations, list):
        equation = value.get("equation") or value.get("expression") or value.get("stem")
        equations = [equation] if equation else []
    return {
        "equations": [str(equation) for equation in equations if str(equation).strip()],
        "ranges": {
            "x": _digit_range(ranges.get("x", value.get("xRange", value.get("x_range")))),
            "y": _digit_range(ranges.get("y", value.get("yRange", value.get("y_range")))),
            "z": _digit_range(ranges.get("z", value.get("zRange", value.get("z_range")))),
        },
    }


def validate_lock_input(values: Mapping | None) -> dict:
    """Validate a candidate without attempting to determine correctness."""

    if not isinstance(values, Mapping):
        raise ValueError("lock input must contain x, y and z")
    result: dict[str, int] = {}
    for key in ("x", "y", "z"):
        value = values.get(key)
        try:
            number = int(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"{key} must be a digit from 0 to 9") from exc
        if number < 0 or number > 9 or str(value).strip() not in {str(number), f"+{number}"}:
            raise ValueError(f"{key} must be a digit from 0 to 9")
        result[key] = number
    return result


def build_unlock_request(lock_id: object, values: Mapping | None, client_request_id: object) -> dict:
    """Build the cloud command; the answer is never compared locally."""

    lock = str(lock_id or "")
    request_id = str(client_request_id or "")
    if not lock or not request_id:
        raise ValueError("lock_id and client_request_id are required")
    return {"lockId": lock, "values": validate_lock_input(values), "clientRequestId": request_id}


class ChestProjection:
    """Small idempotent adapter around an injected cloud unlock command."""

    def __init__(self, snapshot: Mapping | None = None):
        self._snapshot = normalize_chest_snapshot(snapshot)
        self._requests: dict[str, tuple[str, dict]] = {}

    def get_snapshot(self) -> dict:
        return deepcopy(self._snapshot)

    def getSnapshot(self) -> dict:  # target interface spelling
        return self.get_snapshot()

    def get_lock(self, lock_id: object) -> dict | None:
        wanted = str(lock_id or "")
        for lock in self._snapshot["locks"]:
            if lock["lockId"] == wanted:
                return deepcopy(lock)
        return None

    def getLock(self, lock_id: object) -> dict | None:  # target interface spelling
        return self.get_lock(lock_id)

    def unlock(self, lock_id: object, values: Mapping | None, client_request_id: object, confirm: Callable[[dict], Mapping]):
        request = build_unlock_request(lock_id, values, client_request_id)
        fingerprint = _fingerprint(request)
        cached = self._requests.get(request["clientRequestId"])
        if cached is not None:
            if cached[0] != fingerprint:
                return _error("IDEMPOTENCY_CONFLICT", "clientRequestId was already used for another unlock")
            return deepcopy(cached[1])
        lock = self.get_lock(request["lockId"])
        if lock is None:
            return _error("NOT_FOUND", "lock was not found")
        if lock["status"] in {"opened", "destroyed"}:
            return _error("INVALID_STATE", "lock is no longer unlockable")
        raw = confirm(deepcopy(request))
        result = apply_unlock_confirmation(self._snapshot, raw)
        self._snapshot = result["snapshot"]
        self._requests[request["clientRequestId"]] = (fingerprint, result)
        return deepcopy(result)


def apply_unlock_confirmation(snapshot: Mapping | None, raw: Mapping | None) -> dict:
    """Apply a cloud-confirmed warning, explosion, or opening exactly once."""

    current = normalize_chest_snapshot(snapshot)
    response = raw if isinstance(raw, Mapping) else {}
    status = str(response.get("status") or response.get("lockStatus") or response.get("lock_status") or "")
    if status not in LOCK_STATUSES:
        status = "locked"
    lock_id = str(response.get("lockId") or response.get("lock_id") or "")
    chest_id = str(response.get("chestId") or response.get("chest_id") or "")
    for chest in current["chests"]:
        lock = chest.get("lock")
        if (lock_id and lock and lock["lockId"] == lock_id) or (chest_id and chest["chestId"] == chest_id):
            chest["status"] = status
            if lock:
                lock["status"] = status
                lock["attemptCount"] = max(lock["attemptCount"], _integer(response.get("attemptCount", response.get("attempt_count"))))
                if status == "warning":
                    current["activeLockId"] = lock["lockId"]
                elif status in {"opened", "destroyed"} and current["activeLockId"] == lock["lockId"]:
                    current["activeLockId"] = None
            if status in {"opened", "destroyed"}:
                current["ownedChestIds"] = [item for item in current["ownedChestIds"] if item != chest["chestId"]]
            break
    if response.get("revision") is not None:
        current["revision"] = max(current["revision"], _integer(response.get("revision")))
    return {"snapshot": current, "status": status, "settlement": _mapping_or_none(response.get("settlement")), "response": deepcopy(dict(response))}


def _digit_range(value: object) -> list[int]:
    if isinstance(value, (list, tuple)) and len(value) == 2:
        low, high = (_integer(value[0], 0), _integer(value[1], 9))
    elif isinstance(value, Mapping):
        low, high = (_integer(value.get("min"), 0), _integer(value.get("max"), 9))
    else:
        low, high = 0, 9
    return [max(0, min(9, low)), max(0, min(9, high))]


def _mapping_or_none(value: object) -> dict | None:
    return deepcopy(dict(value)) if isinstance(value, Mapping) else None


def _unique_strings(values: list) -> list[str]:
    result = []
    for value in values:
        text = str(value or "")
        if text and text not in result:
            result.append(text)
    return result


def _fingerprint(value: Mapping) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _error(code: str, message: str) -> dict:
    return {"ok": False, "data": None, "error": {"code": code, "message": message, "retryable": False, "requestId": ""}}


def _integer(value: object, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _optional_integer(value: object) -> int | None:
    if value is None:
        return None
    return max(0, _integer(value))


def _optional_number(value: object) -> int | float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if number < 0 or number != number or number in (float("inf"), float("-inf")):
        return None
    return int(number) if number.is_integer() else round(number, 2)


# CamelCase aliases make the adapter easy to bind to the frozen target names.
normalizeChestSnapshot = normalize_chest_snapshot
normalizeChestDrop = normalize_chest_drop
normalizeChestResult = normalize_chest_result
normalizeLock = normalize_lock
buildUnlockRequest = build_unlock_request
validateLockInput = validate_lock_input
applyUnlockConfirmation = apply_unlock_confirmation

