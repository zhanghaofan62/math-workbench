"""Pure adapters and request guards for the shop and single gacha pool."""

from __future__ import annotations

from collections.abc import Mapping
from hashlib import sha256
import json
from decimal import Decimal


DRAW_QUANTITIES = frozenset({1, 10})
ARMOR_SLOTS = ("head", "chest", "leftHand", "rightHand", "leftLeg", "rightLeg")
NORMAL_GACHA_POOL = (
    # Armor cards grant the finished asset. They are deliberately not
    # blueprints; the cloud transaction owns the duplicate-to-fragment rule.
    {"itemId": "armor-head", "name": "守路人头盔", "slot": "head", "kind": "armor", "category": "armor", "rarity": "ordinary", "probability": 10},
    {"itemId": "armor-chest", "name": "守路人胸甲", "slot": "chest", "kind": "armor", "category": "armor", "rarity": "ordinary", "probability": 10},
    {"itemId": "armor-left-hand", "name": "守路人左护手", "slot": "leftHand", "kind": "armor", "category": "armor", "rarity": "ordinary", "probability": 10},
    {"itemId": "armor-right-hand", "name": "守路人右护手", "slot": "rightHand", "kind": "armor", "category": "armor", "rarity": "ordinary", "probability": 10},
    {"itemId": "armor-left-leg", "name": "守路人左护腿", "slot": "leftLeg", "kind": "armor", "category": "armor", "rarity": "ordinary", "probability": 10},
    {"itemId": "armor-right-leg", "name": "守路人右护腿", "slot": "rightLeg", "kind": "armor", "category": "armor", "rarity": "ordinary", "probability": 10},
    {"itemId": "best-magic-wand-blueprint", "name": "全村最好的魔法杖", "slot": "blueprint", "kind": "blueprint", "rarity": "advanced", "probability": 14},
    {"itemId": "best-hammer-blueprint", "name": "全村最好的锤", "slot": "blueprint", "kind": "blueprint", "rarity": "advanced", "probability": 14},
    {"itemId": "piercing-rifle-blueprint", "name": "穿甲弹枪", "slot": "blueprint", "kind": "blueprint", "rarity": "rare", "probability": 10},
    {"itemId": "best-bow-blueprint", "name": "全村最好的弓", "slot": "blueprint", "kind": "blueprint", "rarity": "legendary", "unique": True, "probability": 2},
)
RARITIES = ("ordinary", "advanced", "rare", "legendary")
RARITY_WEIGHTS = {"ordinary": 0.60, "advanced": 0.28, "rare": 0.10, "legendary": 0.02}
# Frozen display fallback from the 2026-11-03 fragment exchange work order.
# The cloud catalog is the only authority for rates that actually consume
# fragments; these values are marked catalogFromCloud=false whenever used.
FRAGMENT_EXCHANGE_SOURCES = ("armor", "pet")
FRAGMENT_EXCHANGE_FALLBACK_RATES = {
    "armor": {"ordinary": 1, "advanced": 2, "rare": 4, "legendary": 8},
    "pet": {"ordinary": 1, "advanced": 2, "rare": 4, "legendary": 8},
}
FRAGMENT_EXCHANGE_FALLBACK_MAX_PER_REQUEST = 500
FRAGMENT_EXCHANGE_TARGET_KEY = "weapon_fragments"
RETIRED_SHOP_ITEM_IDS = frozenset({"best-sword"})
PET_FOOD_PRICE = 30
PET_FOOD_HUNGER_GAIN = 40
FOOD_CATALOG = {
    "mithril-ore": {"name": "秘银矿", "foodItemId": "mithril_ore"},
    "salary-card": {"name": "工资卡", "foodItemId": "salary_card"},
    "cat-food": {"name": "猫粮", "foodItemId": "cat_food"},
    "phantom-fruit": {"name": "幻兽果", "foodItemId": "phantom_fruit"},
    "fairy-dew": {"name": "精灵露", "foodItemId": "fairy_dew"},
    "undead-residue": {"name": "亡灵残渣", "foodItemId": "undead_residue"},
}
FOOD_CATALOG_BY_RESOURCE_KEY = {
    details["foodItemId"]: details
    for details in FOOD_CATALOG.values()
}
# These are explicitly shop-only or consumable entries. A malformed cloud
# projection must not accidentally make them eligible for the gacha pool.
SHOP_ONLY_GACHA_EXCLUSIONS = frozenset({
        "schrodinger", "cat-food", "roast-meat", "roast_meat", "salary-card", "salary_card",
    "mithril-ore", "mithril_ore", "phantom-fruit", "phantom_fruit",
    "fairy-dew", "fairy_dew", "undead-residue", "undead_residue", "best-sword-blueprint",
    "no-injury-blade-blueprint", "best-sword",
})
NO_INJURY_BLADE_BLUEPRINT_ID = "no-injury-blade-blueprint"
NO_INJURY_BLADE_BLUEPRINT = {
    "itemId": NO_INJURY_BLADE_BLUEPRINT_ID,
    "name": "无伤之刃1蓝图",
    "description": "永久解锁无伤之刃1配方；制作消耗 2 个武器碎片。",
    "kind": "consumable",
    "priceCurrency": "coins",
    "priceAmount": 200,
    "purchaseLimit": 1,
    "powerBonus": 0,
    "hungerBonus": None,
    "foodItemId": None,
    "rarity": "rare",
}
DEFAULT_CATALOG = (
    # The shop sells the permanent unlock.  The crafted sword is granted by
    # the workbench and must never appear as a purchasable shop item.
    {"itemId": "best-sword-blueprint", "name": "全村最好的剑-蓝图", "description": "永久解锁全村最好的剑配方；每次制作消耗 2 个武器碎片。", "kind": "consumable", "priceCurrency": "coins", "priceAmount": 500, "purchaseLimit": 1, "powerBonus": 0},
    {"itemId": "schrodinger", "name": "薛定谔", "kind": "pet", "priceCurrency": "coins", "priceAmount": 1000, "purchaseLimit": 1, "powerBonus": 3, "rarity": "ordinary"},
    *({"itemId": item_id, "name": details["name"], "description": "所有宠物食物统一售价 30 金币，每份恢复 40 饱食度。",
       "kind": "consumable", "priceCurrency": "coins", "priceAmount": PET_FOOD_PRICE,
       "purchaseLimit": 0, "powerBonus": 0, "hungerBonus": PET_FOOD_HUNGER_GAIN,
       "foodItemId": details["foodItemId"]} for item_id, details in FOOD_CATALOG.items()),
)


def default_catalog() -> list[dict]:
    return [dict(item) for item in DEFAULT_CATALOG]


def normalize_gacha(raw: Mapping | None) -> dict:
    value = raw if isinstance(raw, Mapping) else {}
    fragments = value.get("fragments") if isinstance(value.get("fragments"), Mapping) else {}
    history = value.get("history") if isinstance(value.get("history"), list) else []
    pity = value.get("pity") if isinstance(value.get("pity"), Mapping) else {}
    next_pity_reward = value.get("nextPityReward", value.get("next_pity_reward"))
    raw_armor_by_rarity = fragments.get("armorByRarity", fragments.get("armor_by_rarity", {}))
    raw_armor_by_rarity = raw_armor_by_rarity if isinstance(raw_armor_by_rarity, Mapping) else {}
    has_pool = any(key in value for key in ("normalPool", "normal_pool", "armorPool", "armor_pool",
                                           "weaponPool", "weapon_pool", "blueprintPool", "blueprint_pool", "petPool", "pet_pool",
                                           "cardPool", "card_pool"))
    raw_pool = value.get("normalPool", value.get("normal_pool"))
    if not isinstance(raw_pool, list):
        armor_pool = value.get("armorPool", value.get("armor_pool"))
        weapon_pool = value.get("weaponPool", value.get("weapon_pool"))
        blueprint_pool = value.get("blueprintPool", value.get("blueprint_pool"))
        pet_pool = value.get("petPool", value.get("pet_pool"))
        card_pool = value.get("cardPool", value.get("card_pool"))
        category_rows = [*(armor_pool if isinstance(armor_pool, list) else []),
                         *(weapon_pool if isinstance(weapon_pool, list) else []),
                         *(blueprint_pool if isinstance(blueprint_pool, list) else []),
                         *(pet_pool if isinstance(pet_pool, list) else []),
                         *(card_pool if isinstance(card_pool, list) else [])]
        # The categorized views can overlap (for example, a weapon blueprint
        # may appear in both weaponPool and blueprintPool). Keep one published
        # row per stable item id when reconstructing older snapshots.
        raw_pool = []
        seen_item_ids = set()
        for row in category_rows:
            item_id = str(row.get("itemId") or row.get("item_id") or "") if isinstance(row, Mapping) else ""
            if item_id and item_id in seen_item_ids:
                continue
            if item_id:
                seen_item_ids.add(item_id)
            raw_pool.append(row)
    if not raw_pool and not has_pool:
        # An absent published pool is unavailable, not permission to revive a
        # local probability table. New draw odds come only from the cloud.
        raw_pool = []
    normal_pool = []
    for raw_item in raw_pool:
        if not isinstance(raw_item, Mapping):
            continue
        item_id = str(raw_item.get("itemId") or raw_item.get("item_id") or "")
        # The management service has independent listedInShop/listedInGacha
        # switches. Keep the adapter fail-closed for known shop-only assets
        # and explicit false listing flags.
        listed_in_gacha = raw_item.get("listedInGacha", raw_item.get("listed_in_gacha"))
        raw_kind = str(raw_item.get("kind") or "").lower()
        if (
            item_id in SHOP_ONLY_GACHA_EXCLUSIONS
            or listed_in_gacha is False
            or raw_kind in {"consumable", "shop_item"}
        ):
            continue
        item = normalize_gacha_pool_item(raw_item)
        normal_pool.append(item)
    # Pool odds belong to the published server configuration. Do not derive
    # per-item odds from rarity or reweight the pool for assets already owned.
    configured_probabilities = bool(normal_pool) and all(item["probability"] is not None for item in normal_pool)
    probability_sum = sum(
        (_probability_decimal(item["probability"]) or Decimal(0) for item in normal_pool if item["probability"] is not None),
        start=Decimal(0),
    )
    probability_total = float(probability_sum)
    rare_pity_at = 10
    draws_without_rare = _nonnegative(value.get(
        "drawsSinceRare", value.get("draws_since_rare",
        value.get("consecutiveNonRareDraws", value.get("consecutive_non_rare_draws",
        pity.get("drawsSinceRare", pity.get("draws_since_rare", pity.get("rareStreak", pity.get("rare_streak", 0))))))),
    ))
    draws_without_rare = min(rare_pity_at, draws_without_rare)
    next_pity_at = value.get("nextPityAt", value.get("next_pity_at"))
    if next_pity_at is None:
        next_pity_at = max(0, _integer(value.get("drawCount", value.get("draw_count"))) + rare_pity_at - draws_without_rare)
    return {
        "bannerId": str(value.get("bannerId") or value.get("banner_id") or "starter-banner"),
        "bannerName": str(value.get("bannerName") or value.get("banner_name") or ""),
        "contractVersion": _nullable_integer(value.get("contractVersion", value.get("contract_version"))),
        "configVersion": max(0, _integer(value.get("configVersion", value.get("config_version")))),
        "publishedGachaVersion": max(0, _integer(value.get("publishedGachaVersion", value.get("published_gacha_version", value.get("configVersion", value.get("config_version")))))),
        "drawCost": max(0, _integer(value.get("drawCost", value.get("draw_cost")), 10)),
        "tenDrawCost": max(0, _integer(value.get("tenDrawCost", value.get("ten_draw_cost")), 100)),
        "drawCount": max(0, _integer(value.get("drawCount", value.get("draw_count")))),
        "nextPityAt": max(0, _integer(next_pity_at)),
        "nextPityReward": dict(next_pity_reward) if isinstance(next_pity_reward, Mapping) else None,
        "normalPool": normal_pool,
        "armorPool": [item for item in normal_pool if item["category"] == "armor" or item["kind"] == "armor"],
        "weaponPool": [item for item in normal_pool if item["category"] == "weapon"],
        "blueprintPool": [item for item in normal_pool if item["kind"] == "blueprint"],
        "petPool": [item for item in normal_pool if item["kind"] == "pet"],
        "cardPool": [item for item in normal_pool if item["kind"] == "card"],
        "rarityChances": dict(value.get("rarityChances", value.get("rarity_chances", {})))
        if isinstance(value.get("rarityChances", value.get("rarity_chances")), Mapping) else {},
        "rarityWeights": dict(RARITY_WEIGHTS),
        "probabilityTotal": probability_total,
        "probabilityComplete": configured_probabilities,
        "probabilityValid": configured_probabilities and probability_sum == 100,
        "rarePityAt": rare_pity_at,
        "drawsSinceRare": draws_without_rare,
        "rarePityReady": draws_without_rare >= rare_pity_at - 1,
        "rarePityRemaining": max(0, rare_pity_at - draws_without_rare - 1),
        "legendaryPityAt": 0,
        "pityConfigured": True,
        "pity": {"rareEquipmentAt": rare_pity_at, "rarePetAt": 0},
        "fragments": {
            "armor": max(0, _integer(fragments.get("armor"))),
            "armorByRarity": {rarity: max(0, _integer(raw_armor_by_rarity.get(rarity))) for rarity in RARITIES},
            "weapon": max(0, _integer(fragments.get("weapon", fragments.get("weaponFragments", fragments.get("weapon_fragments"))))),
            "rareEquipment": max(0, _integer(fragments.get("rareEquipment", fragments.get("rare_equipment")))),
            "rarePet": max(0, _integer(fragments.get("rarePet", fragments.get("rare_pet")))),
            "bySlot": _normalize_slot_fragments(fragments.get("armorBySlot", fragments.get("armor_by_slot", fragments.get("bySlot", fragments.get("by_slot", fragments))))),
        },
        "history": [normalize_draw_history(item) for item in history if isinstance(item, Mapping)],
    }


def normalize_gacha_pool_item(raw: Mapping) -> dict:
    item_id = str(raw.get("itemId") or raw.get("item_id") or "")
    fallback = next((item for item in NORMAL_GACHA_POOL if item["itemId"] == item_id), {})
    raw_kind = str(raw.get("kind") or fallback.get("kind") or "blueprint")
    kind = raw_kind if raw_kind in {"armor", "weapon", "equipment", "pet", "card", "blueprint"} else "blueprint"
    blueprint_id = str(raw.get("blueprintId") or raw.get("blueprint_id") or (item_id if kind == "blueprint" else "")) or None
    rarity = str(raw.get("rarity") or fallback.get("rarity") or "ordinary")
    category = str(raw.get("category") or ("tarot" if kind == "card" else kind))
    probability = _nullable_probability(raw.get("probability"))
    armor_hp = raw.get("armorHpBonus", raw.get("armor_hp_bonus"))
    return {
        "itemId": item_id,
        "name": str(raw.get("name") or fallback.get("name") or item_id),
        "description": str(raw.get("description") or ""),
        "slot": str(raw.get("slot") or fallback.get("slot") or ""),
        "kind": kind,
        "category": category,
        "effect": str(raw.get("effect") or ""),
        "rarity": rarity,
        "blueprintId": blueprint_id,
        "unique": bool(raw.get("unique", fallback.get("unique", rarity == "legendary"))),
        "listedInShop": bool(raw.get("listedInShop", raw.get("listed_in_shop", False))),
        "listedInGacha": raw.get("listedInGacha", raw.get("listed_in_gacha", True)) is not False,
        "glowKey": str(raw.get("glowKey") or raw.get("glow_key") or rarity),
        "probability": probability,
        "powerBonus": _nonnegative_number(raw.get("powerBonus", raw.get("power_bonus", 0))),
        "armorHpBonus": _nullable_nonnegative_number(armor_hp),
    }


def normalize_shop_snapshot(raw: Mapping | None) -> dict:
    value = raw if isinstance(raw, Mapping) else {}
    if isinstance(value.get("shop"), Mapping):
        value = value["shop"]
    items = value.get("items", value.get("catalog"))
    if not isinstance(items, list):
        items = []
    normalized_items = [normalize_shop_item(item) for item in items if isinstance(item, Mapping)]
    normalized_items = [
        item for item in normalized_items
        if item["itemId"] not in RETIRED_SHOP_ITEM_IDS
        and item["itemId"] not in {"roast-meat", "roast_meat"}
        and (item["itemId"] != NO_INJURY_BLADE_BLUEPRINT_ID or item["unlocked"])
    ]
    gacha = value.get("gacha") if isinstance(value.get("gacha"), Mapping) else {}
    fragment_catalog_raw = value.get("fragmentExchangeCatalog", value.get("fragment_exchange_catalog"))
    return {
        "items": normalized_items,
        "gacha": normalize_gacha(gacha),
        "fragmentExchangeCatalog": normalize_fragment_exchange_catalog(fragment_catalog_raw),
        "pendingPurchaseId": value.get("pendingPurchaseId", value.get("pending_purchase_id")),
        "lastPurchaseId": value.get("lastPurchaseId", value.get("last_purchase_id")),
    }


def normalize_shop_item(raw: Mapping) -> dict:
    item_id = str(raw.get("itemId") or raw.get("item_id") or "")
    legacy_roast = item_id in {"roast-meat", "roast_meat"}
    if item_id in {"roast-meat", "roast_meat"}:
        item_id = "mithril-ore" if item_id == "roast-meat" else "mithril_ore"
    food_entry = FOOD_CATALOG.get(item_id) or FOOD_CATALOG_BY_RESOURCE_KEY.get(item_id)
    fallback = next((item for item in DEFAULT_CATALOG if item["itemId"] == item_id), {})
    if item_id == NO_INJURY_BLADE_BLUEPRINT_ID:
        fallback = NO_INJURY_BLADE_BLUEPRINT
    if food_entry:
        fallback = {**fallback, **food_entry, "kind": "consumable"}
    owned = bool(raw.get("owned", False))
    unlocked = bool(raw.get("unlocked", item_id != NO_INJURY_BLADE_BLUEPRINT_ID))
    food_item_id = food_entry["foodItemId"] if food_entry else None
    if food_entry:
        # Contract v7 fixes a shared price and restoration value for every
        # pet food. The cloud still confirms purchase, inventory, and feeding.
        price_amount = PET_FOOD_PRICE
        raw_limit = raw.get("purchaseLimit", raw.get("purchase_limit", fallback.get("purchaseLimit", 0)))
        purchase_limit = max(0, _integer(raw_limit))
        hunger_bonus = PET_FOOD_HUNGER_GAIN
    else:
        price_amount = max(0, _integer(raw.get("priceAmount", raw.get("price_amount", raw.get("price", fallback.get("priceAmount", 0))))))
        purchase_limit = max(0, _integer(raw.get("purchaseLimit", raw.get("purchase_limit", fallback.get("purchaseLimit", 0)))))
        hunger_bonus = _nullable_nonnegative(raw.get("hungerBonus", raw.get("hunger_bonus", fallback.get("hungerBonus"))))
    return {
        "itemId": item_id,
        "name": str(fallback.get("name", "") if legacy_roast else raw.get("name") if raw.get("name") is not None else fallback.get("name", "")),
        "description": str(raw.get("description") if raw.get("description") is not None else fallback.get("description", "")),
        "kind": "consumable" if food_entry else str(raw.get("kind") or fallback.get("kind") or "equipment"),
        "priceCurrency": "coins" if food_entry else str(raw.get("priceCurrency") or raw.get("price_currency") or fallback.get("priceCurrency", "coins")),
        "priceAmount": price_amount,
        "powerBonus": max(0, _integer(raw.get("powerBonus", raw.get("power_bonus", fallback.get("powerBonus", 0))))),
        "purchaseLimit": purchase_limit,
        "hungerBonus": hunger_bonus,
        "foodItemId": food_item_id or _optional_string(raw.get("foodItemId", raw.get("food_item_id", fallback.get("foodItemId")))),
        "quantity": _nullable_nonnegative(raw.get("quantity")),
        "category": _optional_string(raw.get("category")),
        "effect": _optional_string(raw.get("effect")),
        "slot": _optional_string(raw.get("slot")),
        "armorHpBonus": _nullable_nonnegative_number(raw.get("armorHpBonus", raw.get("armor_hp_bonus"))),
        "rarity": str(raw.get("rarity") or fallback.get("rarity") or "ordinary"),
        "unlocked": unlocked,
        "owned": owned,
        # The special blueprint is fail-closed when an older/malformed cloud
        # projection omits availability. Its UI must not infer permission.
        "available": bool(raw.get("available", item_id != NO_INJURY_BLADE_BLUEPRINT_ID and unlocked and not owned)),
    }


def normalize_fragment_exchange_catalog(raw: object) -> dict:
    """Normalize AccountSnapshot.shop.fragmentExchangeCatalog.

    Missing or malformed cloud rows fall back to the frozen display table and
    are marked ``catalogFromCloud: false``.  The fallback is intentionally
    never used as a debit authority; the exchange request only carries
    source/rarity/amount and lets the cloud compute the final rate.
    """
    value = raw if isinstance(raw, Mapping) else {}
    if isinstance(value.get("shop"), Mapping):
        value = value["shop"]
    nested = value.get("fragmentExchangeCatalog", value.get("fragment_exchange_catalog"))
    if isinstance(nested, Mapping):
        value = nested
    raw_rates = value.get("rates") if isinstance(value.get("rates"), Mapping) else {}
    from_cloud = bool(raw_rates) and isinstance(raw_rates.get("armor"), Mapping) and isinstance(raw_rates.get("pet"), Mapping)
    if value.get("catalogFromCloud", value.get("catalog_from_cloud")) is False:
        from_cloud = False
    rates: dict[str, dict[str, int]] = {}
    for source in FRAGMENT_EXCHANGE_SOURCES:
        source_raw = raw_rates.get(source) if isinstance(raw_rates.get(source), Mapping) else {}
        rates[source] = {}
        for rarity in RARITIES:
            rate = _positive_integer(source_raw.get(rarity))
            if rate is None:
                from_cloud = False
                rate = FRAGMENT_EXCHANGE_FALLBACK_RATES[source][rarity]
            rates[source][rarity] = rate
    max_per_request = _positive_integer(value.get("maxPerRequest", value.get("max_per_request")))
    if max_per_request is None:
        from_cloud = False
        max_per_request = FRAGMENT_EXCHANGE_FALLBACK_MAX_PER_REQUEST
    # The frozen contract caps one exchange at 500 units even if a malformed
    # cloud catalog advertises a larger value.
    max_per_request = min(max_per_request, FRAGMENT_EXCHANGE_FALLBACK_MAX_PER_REQUEST)
    return {"maxPerRequest": max_per_request, "rates": rates, "catalogFromCloud": from_cloud}


def fragment_source_resource_key(source: object, rarity: object) -> str:
    """Return the frozen resource key for an exchange source.

    Rare pet fragments keep the historical ``rare_pet_fragments`` key.
    """
    source_value, rarity_value = str(source or ""), str(rarity or "")
    if source_value == "armor":
        return f"armor_fragments:{rarity_value}"
    if source_value == "pet":
        return "rare_pet_fragments" if rarity_value == "rare" else f"pet_fragments:{rarity_value}"
    return ""


def fragment_exchange_balances(equipment: Mapping | None = None, pets: Mapping | None = None) -> dict:
    """Read source/target balances from the other domains' public projections."""
    equipment_value = equipment if isinstance(equipment, Mapping) else {}
    if isinstance(equipment_value.get("equipment"), Mapping):
        equipment_value = equipment_value["equipment"]
    pets_value = pets if isinstance(pets, Mapping) else {}
    if isinstance(pets_value.get("pets"), Mapping):
        pets_value = pets_value["pets"]
    armor_raw = equipment_value.get("armorFragmentsByRarity", equipment_value.get("armor_fragments_by_rarity"))
    armor_raw = armor_raw if isinstance(armor_raw, Mapping) else {}
    pet_raw = pets_value.get("petFragmentsByRarity", pets_value.get("pet_fragments_by_rarity"))
    pet_raw = pet_raw if isinstance(pet_raw, Mapping) else {}
    weapon_raw = equipment_value.get("weaponFragments", equipment_value.get("weapon_fragments", 0))
    return {
        "armor": {rarity: max(0, _integer(armor_raw.get(rarity))) for rarity in RARITIES},
        "pet": {rarity: max(0, _integer(pet_raw.get(rarity))) for rarity in RARITIES},
        "weaponFragments": max(0, _integer(weapon_raw)),
    }


def exchange_fragments(
    source: object,
    rarity: object,
    amount: object,
    client_request_id: object,
    expected_revision: object,
    *,
    equipment: Mapping | None = None,
    pets: Mapping | None = None,
    catalog: Mapping | None = None,
    account_revision: object = None,
    battle_status: str | None = None,
) -> dict:
    """Validate a fragment exchange intent without debiting locally.

    Returns a Result-shaped value whose ``request`` is the exact body frozen by
    the work order.  The cloud remains responsible for the exchange rate,
    balance mutation, ledger entry and updated AccountSnapshot.
    """
    normalized_catalog = normalize_fragment_exchange_catalog(catalog)
    source_value = str(source or "")
    rarity_value = str(rarity or "")
    request_id = client_request_id if isinstance(client_request_id, str) else ""
    amount_value = _valid_exchange_amount(amount)
    revision_value = _strict_nonnegative_integer(expected_revision)
    if (
        source_value not in FRAGMENT_EXCHANGE_SOURCES
        or rarity_value not in RARITIES
        or amount_value is None
        or amount_value > normalized_catalog["maxPerRequest"]
        or not request_id.strip()
        or len(request_id) > 160
        or revision_value is None
    ):
        return _fragment_failure(
            "VALIDATION_ERROR",
            "source, rarity, an integer amount within the limit, clientRequestId and expectedRevision are required",
            request_id,
        )
    if battle_status in {"in_progress", "sync_pending"}:
        return _fragment_failure("INVALID_STATE", "fragments cannot be exchanged during an active challenge", request_id)
    if account_revision is not None:
        account_value = _strict_nonnegative_integer(account_revision)
        if account_value is None or account_value != revision_value:
            return _fragment_failure("STALE_REVISION", "the account revision is stale", request_id)
    balances = fragment_exchange_balances(equipment, pets)
    source_balance = balances[source_value][rarity_value]
    if source_balance < amount_value:
        return _fragment_failure("INSUFFICIENT_FUNDS", "source fragments are insufficient", request_id)
    request_body = {
        "source": source_value,
        "rarity": rarity_value,
        "amount": amount_value,
        "clientRequestId": request_id,
        "expectedRevision": revision_value,
    }
    rate = normalized_catalog["rates"][source_value][rarity_value]
    return {
        "ok": True,
        "data": {
            "request": request_body,
            "source": source_value,
            "rarity": rarity_value,
            "amount": amount_value,
            "exchangeRate": rate,
            "exchangeRateFromCloud": normalized_catalog["catalogFromCloud"],
            "maxPerRequest": normalized_catalog["maxPerRequest"],
            "sourceResourceKey": fragment_source_resource_key(source_value, rarity_value),
            "targetResourceKey": FRAGMENT_EXCHANGE_TARGET_KEY,
            "sourceBalance": source_balance,
            "sourceRemaining": source_balance - amount_value,
            "weaponFragments": balances["weaponFragments"],
            "pendingConfirmation": True,
        },
        "error": None,
    }


def can_exchange_fragments(*args: object, **kwargs: object) -> bool:
    """Boolean convenience guard for UI enablement; cloud revalidates it."""
    return exchange_fragments(*args, **kwargs).get("ok") is True


# Contract name retained for adapters that mirror the frozen JSON command.
exchangeFragments = exchange_fragments


def normalize_fragment_exchange_result(raw: Mapping | None) -> dict:
    """Normalize a cloud FragmentExchangeConfirmation without local mutation."""
    value = raw if isinstance(raw, Mapping) else {}
    if value.get("ok") is False:
        error = value.get("error") if isinstance(value.get("error"), Mapping) else {}
        return {"ok": False, "data": None, "error": {
            "code": str(error.get("code") or "UPSTREAM_UNAVAILABLE"),
            "message": str(error.get("message") or "fragment exchange was not confirmed"),
            "retryable": bool(error.get("retryable", error.get("code") == "STALE_REVISION")),
            "requestId": str(error.get("requestId") or error.get("request_id") or ""),
        }}
    data = value.get("data") if isinstance(value.get("data"), Mapping) else value
    balance = data.get("balance") if isinstance(data.get("balance"), Mapping) else {}
    snapshot = data.get("snapshot", value.get("snapshot"))
    return {"ok": True, "data": {
        "contractVersion": _nullable_integer(data.get("contractVersion", data.get("contract_version"))),
        "transactionId": str(data.get("transactionId") or data.get("transaction_id") or ""),
        "idempotent": bool(data.get("idempotent", False)),
        "source": data.get("source") if data.get("source") in FRAGMENT_EXCHANGE_SOURCES else None,
        "rarity": data.get("rarity") if data.get("rarity") in RARITIES else None,
        "amountSpent": max(0, _integer(data.get("amountSpent", data.get("amount_spent")))),
        "weaponFragmentsGained": max(0, _integer(data.get("weaponFragmentsGained", data.get("weapon_fragments_gained")))),
        "exchangeRate": max(0, _integer(data.get("exchangeRate", data.get("exchange_rate")))),
        "sourceResourceKey": str(data.get("sourceResourceKey") or data.get("source_resource_key") or ""),
        "targetResourceKey": str(data.get("targetResourceKey") or data.get("target_resource_key") or FRAGMENT_EXCHANGE_TARGET_KEY),
        "balance": {
            "sourceRemaining": max(0, _integer(balance.get("sourceRemaining", balance.get("source_remaining")))),
            "weaponFragments": max(0, _integer(balance.get("weaponFragments", balance.get("weapon_fragments")))),
        },
        "snapshot": dict(snapshot) if isinstance(snapshot, Mapping) else None,
    }, "error": None}


def _fragment_failure(code: str, message: str, request_id: str = "") -> dict:
    return {"ok": False, "data": None, "error": {
        "code": code,
        "message": message,
        "retryable": code == "STALE_REVISION",
        "requestId": str(request_id or ""),
    }}


def _valid_exchange_amount(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= 1 else None


def _positive_integer(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if number <= 0 or not number.is_integer() or number != number or number in (float("inf"), float("-inf")):
        return None
    return int(number)


def _strict_nonnegative_integer(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if number < 0 or not number.is_integer() or number != number or number in (float("inf"), float("-inf")):
        return None
    return int(number)


def can_draw(gacha: Mapping | None, quantity: object, diamonds: object, *, in_battle: bool = False) -> bool:
    value = normalize_gacha(gacha)
    count, balance = _integer(quantity, -1), _integer(diamonds, -1)
    if count not in DRAW_QUANTITIES or balance < 0 or not value["probabilityValid"]:
        return False
    return balance >= (value["drawCost"] if count == 1 else value["tenDrawCost"])


def validate_purchase_request(item_id: object, client_request_id: object, expected_revision: object, *, catalog: list[Mapping] | None = None, owned_item_ids: object = (), in_battle: bool = False) -> dict | None:
    error = _validate_client_request_id(client_request_id)
    if error:
        return error
    if _integer(expected_revision, -1) < 0:
        return _error("VALIDATION_ERROR", "expectedRevision must be non-negative")
    if in_battle:
        return _error("INVALID_STATE", "purchases are unavailable during an active challenge")
    items = [normalize_shop_item(item) for item in (catalog or default_catalog()) if isinstance(item, Mapping)]
    items = [item for item in items if item["itemId"] not in RETIRED_SHOP_ITEM_IDS]
    item = next((item for item in items if item["itemId"] == str(item_id or "")), None)
    if item is None:
        return _error("NOT_FOUND", "shop item was not found")
    if item["itemId"] in {"salary-card", "salary_card", "roast-meat", "roast_meat"} and not item["available"]:
        return _error("INVALID_STATE", "food item is not fully configured in the cloud catalog")
    if item["itemId"] == NO_INJURY_BLADE_BLUEPRINT_ID:
        # Access and ownership must come from a confirmed cloud catalog. Never
        # infer either from achievements or local equipment state.
        if not item["unlocked"]:
            return _error("FORBIDDEN", "blueprint purchase access is locked")
        if item["owned"]:
            return _error("INVALID_STATE", "blueprint is already owned")
        if not item["available"]:
            return _error("INVALID_STATE", "blueprint is not available for purchase")
    if isinstance(owned_item_ids, Mapping):
        owned_count = _integer(owned_item_ids.get(item["itemId"]))
    elif isinstance(owned_item_ids, (list, tuple, set, frozenset)):
        owned_count = sum(1 for value in owned_item_ids if str(value) == item["itemId"])
    else:
        owned_count = 0
    if item["purchaseLimit"] and owned_count >= item["purchaseLimit"]:
        return _error("INVALID_STATE", "purchase limit reached")
    return None


def can_purchase(item_id: object, *, client_request_id: object = "purchase", expected_revision: object = 0, catalog: list[Mapping] | None = None, owned_item_ids: object = (), in_battle: bool = False) -> bool:
    """Boolean convenience wrapper for UI enablement; cloud still rechecks it."""

    return validate_purchase_request(item_id, client_request_id, expected_revision, catalog=catalog, owned_item_ids=owned_item_ids, in_battle=in_battle) is None


def validate_draw_request(quantity: object, client_request_id: object, diamonds: object, gacha: Mapping | None) -> dict | None:
    error = _validate_client_request_id(client_request_id)
    if error:
        return error
    value, count = normalize_gacha(gacha), _integer(quantity, -1)
    if count not in DRAW_QUANTITIES:
        return _error("VALIDATION_ERROR", "quantity must be 1 or 10")
    if not value["probabilityValid"]:
        return _error("INVALID_STATE", "no valid published card pool is available")
    if _integer(diamonds, -1) < (value["drawCost"] if count == 1 else value["tenDrawCost"]):
        return _error("INSUFFICIENT_FUNDS", "not enough diamonds")
    return None


def check_idempotency(client_request_id: object, payload: Mapping, prior: Mapping | None = None) -> dict | None:
    error = _validate_client_request_id(client_request_id)
    if error:
        return error
    if not isinstance(prior, Mapping) or client_request_id not in prior:
        return None
    previous = prior[client_request_id]
    old = previous.get("fingerprint") if isinstance(previous, Mapping) else str(previous)
    if request_fingerprint(payload) != old:
        return _error("IDEMPOTENCY_CONFLICT", "clientRequestId was already used for another request")
    return {"code": "REPLAY", "message": "request already confirmed", "retryable": False, "requestId": str(client_request_id)}


def request_fingerprint(payload: Mapping) -> str:
    body = json.dumps(dict(payload), sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)
    return sha256(body.encode()).hexdigest()


def normalize_draw_result(raw: Mapping | None) -> dict:
    value = raw if isinstance(raw, Mapping) else {}
    draw = value.get("draw") if isinstance(value.get("draw"), Mapping) else value
    snapshot = value.get("snapshot") if isinstance(value.get("snapshot"), Mapping) else {}
    shop_snapshot = snapshot.get("shop") if isinstance(snapshot.get("shop"), Mapping) else {}
    rewards = draw.get("rewards", draw.get("results"))
    rewards = rewards if isinstance(rewards, list) else []
    draw_gacha = draw.get("gacha") if isinstance(draw.get("gacha"), Mapping) else {}
    raw_gacha = draw_gacha if draw_gacha else shop_snapshot.get("gacha")
    resources = draw.get("resources") if isinstance(draw.get("resources"), Mapping) else snapshot.get("resources")
    contract_version = draw.get(
        "contractVersion",
        draw.get("contract_version", value.get("contractVersion", value.get("contract_version", draw_gacha.get("contractVersion", draw_gacha.get("contract_version"))))),
    )
    published_version = draw.get(
        "publishedGachaVersion",
        draw.get("published_gacha_version", value.get("publishedGachaVersion", value.get("published_gacha_version", draw_gacha.get(
            "publishedGachaVersion", draw_gacha.get("published_gacha_version", draw_gacha.get("configVersion", draw_gacha.get("config_version")))
        )))),
    )
    result = {
        "drawId": str(draw.get("drawId") or draw.get("draw_id") or ""),
        "clientRequestId": str(draw.get("clientRequestId") or draw.get("client_request_id") or ""),
        "contractVersion": _nullable_integer(contract_version),
        "publishedGachaVersion": _nullable_integer(published_version),
        "quantity": max(0, _integer(draw.get("quantity"))),
        "cost": max(0, _integer(draw.get("cost"))),
        "drawCountBefore": max(0, _integer(draw.get("drawCountBefore", draw.get("draw_count_before")))),
        "drawCountAfter": max(0, _integer(draw.get("drawCountAfter", draw.get("draw_count_after")))),
        "rewards": [normalize_draw_reward(item) for item in rewards if isinstance(item, Mapping)],
        "gacha": normalize_gacha(raw_gacha if isinstance(raw_gacha, Mapping) else {}),
        "resources": resources,
        "transactionId": draw.get("transactionId") or draw.get("transaction_id"),
    }
    if "rewardMultiplier" in draw or "reward_multiplier" in draw:
        result["rewardMultiplier"] = draw.get("rewardMultiplier", draw.get("reward_multiplier"))
    if "resourceAwards" in draw or "resource_awards" in draw:
        result["resourceAwards"] = _without_salary_card_awards(draw.get("resourceAwards", draw.get("resource_awards")))
    return result


def normalize_purchase_result(raw: Mapping | None) -> dict:
    """Normalize the frozen v2 Result<PurchaseConfirmation> without local grants."""
    value = raw if isinstance(raw, Mapping) else {}
    ok = bool(value.get("ok"))
    if not ok:
        error = value.get("error") if isinstance(value.get("error"), Mapping) else {}
        return {"ok": False, "data": None, "error": {
            "code": str(error.get("code") or "UPSTREAM_UNAVAILABLE"),
            "message": str(error.get("message") or "purchase was not confirmed"),
            "retryable": bool(error.get("retryable", True)),
            "requestId": str(error.get("requestId") or error.get("request_id") or ""),
        }}
    data = value.get("data") if isinstance(value.get("data"), Mapping) else {}
    return {"ok": True, "data": {
        "purchaseId": str(data.get("purchaseId") or data.get("purchase_id") or ""),
        "transactionId": str(data.get("transactionId") or data.get("transaction_id") or ""),
        "itemId": str(data.get("itemId") or data.get("item_id") or ""),
        "resources": data.get("resources") if isinstance(data.get("resources"), Mapping) else None,
        "equipment": data.get("equipment") if isinstance(data.get("equipment"), Mapping) else None,
        "pets": data.get("pets") if isinstance(data.get("pets"), Mapping) else None,
        **({"rewardMultiplier": data.get("rewardMultiplier", data.get("reward_multiplier"))}
           if "rewardMultiplier" in data or "reward_multiplier" in data else {}),
        **({"resourceAwards": _without_salary_card_awards(data.get("resourceAwards", data.get("resource_awards")))}
           if "resourceAwards" in data or "resource_awards" in data else {}),
    }, "error": None}


def _without_salary_card_awards(raw: object) -> object:
    """Salary cards are pet food sold by the shop, never resource awards."""
    if not isinstance(raw, list):
        return raw
    return [
        item for item in raw
        if not isinstance(item, Mapping)
        or str(item.get("resourceKey") or item.get("resource_key") or item.get("itemId") or item.get("item_id") or "")
        not in {"salary-card", "salary_card"}
    ]


def normalize_draw_reward(raw: Mapping) -> dict:
    slot = raw.get("slot") or raw.get("position")
    fragment_slot = raw.get("fragmentSlot", raw.get("fragment_slot", slot))
    rarity = str(raw.get("rarity") or "ordinary")
    blueprint_id = str(raw.get("blueprintId") or raw.get("blueprint_id") or raw.get("itemId") or raw.get("item_id") or raw.get("assetId") or raw.get("asset_id") or "")
    item_id = str(raw.get("itemId") or raw.get("item_id") or blueprint_id)
    duplicate = bool(raw.get("duplicate"))
    asset_kind = str(raw.get("assetKind") or raw.get("asset_kind") or raw.get("kind") or "blueprint")
    fragment_type = raw.get("fragmentType", raw.get("fragment_type"))
    fragment_type_aliases = {
        "armor_fragment": "armor", "armor_fragments": "armor",
        "weapon_fragment": "weapon", "weapon_fragments": "weapon",
    }
    if fragment_type is not None:
        fragment_type = fragment_type_aliases.get(str(fragment_type), str(fragment_type))
    if duplicate and asset_kind == "fragment" and fragment_type in {"armor", "weapon", "pet", "card"}:
        asset_kind = str(fragment_type)
    if duplicate and asset_kind == "armor":
        # Armor duplicates produce one shared fragment for the same rarity;
        # the rolled armor's slot is not a fragment slot.
        fragment_slot = None
    fragment_amount_raw = raw.get("fragmentAmount", raw.get("fragment_amount"))
    return {
        "kind": asset_kind,
        "category": str(raw.get("category") or ""),
        "effect": str(raw.get("effect") or ""),
        "itemId": item_id,
        "assetId": blueprint_id if asset_kind == "blueprint" else item_id,
        "blueprintId": (str(raw.get("blueprintId") or raw.get("blueprint_id") or item_id) or None) if asset_kind == "blueprint" else None,
        "slot": str(slot) if slot is not None else None,
        "duplicate": duplicate,
        # Fragment grants are confirmations from the cloud. If a duplicate
        # response omits the amount, keep the existing numeric shape at zero
        # instead of inventing an amount from rarity on the client.
        "fragmentAmount": max(0, _integer(fragment_amount_raw)) if duplicate and fragment_amount_raw is not None else None if duplicate else 0,
        "fragmentSlot": str(fragment_slot) if fragment_slot is not None else None,
        "fragmentType": str(fragment_type or ("weapon" if duplicate and asset_kind == "blueprint" else "armor" if duplicate and asset_kind == "armor" else "")),
        "armorHpBonus": _nullable_nonnegative_number(raw.get("armorHpBonus", raw.get("armor_hp_bonus"))),
        "powerBonus": _nonnegative_number(raw.get("powerBonus", raw.get("power_bonus", 0))),
        "rarity": rarity,
        "glowKey": str(raw.get("glowKey") or raw.get("glow_key") or rarity),
    }


def normalize_draw_history(raw: Mapping) -> dict:
    return {
        "drawId": str(raw.get("drawId") or raw.get("draw_id") or ""),
        "contractVersion": _nullable_integer(raw.get("contractVersion", raw.get("contract_version"))),
        "publishedGachaVersion": _nullable_integer(raw.get(
            "publishedGachaVersion",
            raw.get("published_gacha_version", raw.get("configVersion", raw.get("config_version"))),
        )),
        "quantity": _integer(raw.get("quantity")),
        "cost": max(0, _integer(raw.get("cost"))),
        "drawCountBefore": max(0, _integer(raw.get("drawCountBefore", raw.get("draw_count_before")))),
        "drawCountAfter": max(0, _integer(raw.get("drawCountAfter", raw.get("draw_count_after")))),
        "transactionId": raw.get("transactionId") or raw.get("transaction_id"),
        "createdAt": raw.get("createdAt") or raw.get("created_at"),
    }


def _normalize_slot_fragments(raw: object) -> dict:
    return {slot: max(0, _integer(raw.get(slot))) for slot in ARMOR_SLOTS} if isinstance(raw, Mapping) else {slot: 0 for slot in ARMOR_SLOTS}


def _validate_client_request_id(value: object) -> dict | None:
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        return _error("VALIDATION_ERROR", "clientRequestId is required")
    return None


def _error(code: str, message: str) -> dict:
    return {"code": code, "message": message, "retryable": code == "UPSTREAM_UNAVAILABLE", "requestId": ""}


def _integer(value: object, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _nullable_integer(value: object) -> int | None:
    if value is None:
        return None
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number >= 0 else None


def _probability_decimal(value: object):
    """Parse a normalized probability without floating point summation drift."""
    try:
        return Decimal(str(value))
    except Exception:
        return None


def _nonnegative(value: object) -> int:
    return max(0, _integer(value))


def _nullable_nonnegative(value: object) -> int | None:
    return None if value is None else max(0, _integer(value))


def _nonnegative_number(value: object) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return max(0.0, number) if number == number and number not in (float("inf"), float("-inf")) else 0.0


def _nullable_nonnegative_number(value: object) -> float | None:
    return None if value is None else _nonnegative_number(value)


def _nullable_probability(value: object) -> float | None:
    if value is None:
        return None
    decimal_value = _probability_decimal(value)
    if decimal_value is None or not decimal_value.is_finite() or decimal_value < 0 or decimal_value > 100:
        return None
    if max(0, -decimal_value.as_tuple().exponent) > 6:
        return None
    return float(decimal_value)


def _optional_string(value: object) -> str | None:
    return None if value is None else str(value)
