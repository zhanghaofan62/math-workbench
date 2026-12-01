"""Read-only adapters for cloud balances, stamina and ledgers."""

from __future__ import annotations

from collections.abc import Mapping


RESOURCE_CURRENCIES = {
    "coins", "diamonds", "stamina", "weapon_fragments",
    "no_injury_certificates", "completion_certificates",
}


def normalize_resource_snapshot(raw: Mapping | None) -> dict:
    value = raw if isinstance(raw, Mapping) else {}
    if isinstance(value.get("resources"), Mapping):
        value = value["resources"]
    raw_balances = value.get("balances")
    if not isinstance(raw_balances, Mapping):
        raw_balances = value.get("resourceBalances", value.get("resource_balances", {}))
    balances: dict[str, int] = {}
    if isinstance(raw_balances, Mapping):
        for key, amount in raw_balances.items():
            canonical = _canonical_resource_key(key)
            # Pet food inventory belongs to pets.foodBalances. Ignore legacy
            # resource snapshots that exposed food as general balances.
            if canonical in RESOURCE_CURRENCIES:
                balances[canonical] = max(0, _integer(amount))
    if "diamonds" not in balances:
        balances["diamonds"] = max(0, _integer(value.get("diamonds", value.get("diamond_balance", 0))))
    if "coins" not in balances:
        balances["coins"] = max(0, _integer(value.get("coins", value.get("coin_balance", 0))))
    if "stamina" not in balances:
        balances["stamina"] = max(0, _integer(value.get("staminaRemaining", value.get("stamina_remaining")), 5))
    # Keep the older flat fields as projections, while keyed balances remain
    # authoritative whenever the cloud supplied them.
    for key, aliases in (
        ("weapon_fragments", ("weaponFragments", "weapon_fragments")),
        ("no_injury_certificates", ("noInjuryCertificates", "no_injury_certificates")),
        ("completion_certificates", ("completionCertificates", "completion_certificates")),
    ):
        if key not in balances:
            balances[key] = _fallback_balance(value, aliases)
    for key in RESOURCE_CURRENCIES - {"coins", "diamonds", "stamina"}:
        balances.setdefault(key, 0)
    return {
        "diamonds": balances["diamonds"],
        "coins": balances["coins"],
        "staminaRemaining": balances["stamina"],
        "staminaDate": value.get("staminaDate") or value.get("stamina_date"),
        "revision": max(0, _integer(value.get("revision"))),
        "loaded": True,
        "balances": balances,
        "transactions": normalize_transaction_page({"items": value.get("transactions")}).get("items", []),
    }


def normalize_transaction_page(raw: Mapping | None) -> dict:
    value = raw if isinstance(raw, Mapping) else {}
    items = value.get("items")
    if not isinstance(items, list):
        items = value.get("transactions") if isinstance(value.get("transactions"), list) else []
    normalized = []
    seen_transaction_ids: set[str] = set()
    for item in items:
        if not isinstance(item, Mapping):
            continue
        currency = _canonical_resource_key(item.get("currency") or item.get("resourceKey") or item.get("resource_key") or "coins") or "coins"
        transaction_id = str(item.get("transactionId") or item.get("transaction_id") or item.get("idempotencyKey") or item.get("idempotency_key") or "")
        if transaction_id and transaction_id in seen_transaction_ids:
            continue
        if transaction_id:
            seen_transaction_ids.add(transaction_id)
        normalized.append({
            "transactionId": transaction_id,
            "studentUuid": item.get("studentUuid") or item.get("student_uuid"),
            "currency": currency[:100],
            "amount": _integer(item.get("amount")),
            "reason": str(item.get("reason") or ""),
            "referenceId": str(item.get("referenceId") or item.get("reference_id") or ""),
            "occurredAt": item.get("occurredAt") or item.get("occurred_at") or item.get("createdAt") or item.get("created_at"),
        })
    cursor = value.get("nextCursor") if value.get("nextCursor") is not None else value.get("next_cursor")
    return {"items": normalized, "nextCursor": cursor}


def snapshot_transactions(snapshot: Mapping | None) -> dict:
    """Read optional transactions without inventing an account ledger."""

    value = snapshot if isinstance(snapshot, Mapping) else {}
    resources = value.get("resources") if isinstance(value.get("resources"), Mapping) else {}
    raw = resources.get("transactions")
    if raw is None:
        raw = value.get("transactions")
    return normalize_transaction_page({"items": raw} if isinstance(raw, list) else raw)


def _integer(value: object, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _canonical_resource_key(value: object) -> str:
    key = str(value or "").strip()
    aliases = {
        "coin": "coins",
        "diamond": "diamonds",
        "staminaRemaining": "stamina",
        "stamina_remaining": "stamina",
        "weaponFragments": "weapon_fragments",
        "noInjuryCertificates": "no_injury_certificates",
        "completionCertificates": "completion_certificates",
        "salary-card": "salary_card",
        "salaryCard": "salary_card",
        "mithrilOre": "mithril_ore",
        "mithril-ore": "mithril_ore",
        "catFood": "cat_food",
        "catFoodCount": "cat_food",
        "cat_food_count": "cat_food",
        "cat-food": "cat_food",
        "phantomFruit": "phantom_fruit",
        "phantom-fruit": "phantom_fruit",
        "fairyDew": "fairy_dew",
        "fairy-dew": "fairy_dew",
        "undeadResidue": "undead_residue",
        "undead-residue": "undead_residue",
        "roast-meat": "roast_meat",
        "roastMeat": "roast_meat",
    }
    return aliases.get(key, key)


def _fallback_balance(value: Mapping, aliases: tuple[str, ...]) -> int:
    for key in aliases:
        if key in value:
            return max(0, _integer(value[key]))
    return 0
