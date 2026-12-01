"""Idempotent export and acknowledgement for online game portal events."""

from __future__ import annotations

import datetime as dt

from sqlalchemy.orm import Session

from mathbank.game_portal import canonical_game_asset_name
from mathbank.database import (
    GameAchievement,
    GameAsset,
    GameChest,
    GameChestAttempt,
    FixedDungeonAttempt,
    FixedDungeonReward,
    FixedDungeonRun,
    GameCoinAccount,
    GameCoinTransaction,
    GameGachaDraw,
    GameGachaState,
    GamePetState,
    GameResourceBalance,
    GameResourceDefinition,
    GameQuestionReport,
    GameQuestionPresentation,
    GameWallet,
    Student,
)


def _iso(value: dt.datetime | None) -> str | None:
    return value.isoformat() + "Z" if value else None


def pending_portal_results(db: Session) -> dict:
    resource_definitions = db.query(GameResourceDefinition).filter_by(enabled=True).order_by(
        GameResourceDefinition.sort_order.asc(), GameResourceDefinition.resource_key.asc()
    ).all()
    transactions = db.query(GameCoinTransaction).filter(
        GameCoinTransaction.cloud_synced_at.is_(None)
    ).order_by(GameCoinTransaction.id.asc()).all()
    draws = db.query(GameGachaDraw).filter(
        GameGachaDraw.cloud_synced_at.is_(None)
    ).order_by(GameGachaDraw.id.asc()).all()
    runs = db.query(FixedDungeonRun).filter(
        FixedDungeonRun.cloud_synced_at.is_(None),
        FixedDungeonRun.student_id.is_not(None),
    ).order_by(FixedDungeonRun.id.asc()).all()
    accounts_pending = db.query(GameCoinAccount).filter(GameCoinAccount.cloud_synced_at.is_(None)).all()
    resource_balances_pending = db.query(GameResourceBalance).filter(
        GameResourceBalance.cloud_synced_at.is_(None)
    ).all()
    assets_pending = db.query(GameAsset).filter(GameAsset.cloud_synced_at.is_(None)).all()
    chest_attempts_pending = db.query(GameChestAttempt).filter(GameChestAttempt.cloud_synced_at.is_(None)).all()
    reports_pending = db.query(GameQuestionReport).filter(GameQuestionReport.cloud_synced_at.is_(None)).all()
    student_ids = {int(row.student_id) for row in transactions}
    student_ids.update(int(row.student_id) for row in draws)
    student_ids.update(int(row.student_id) for row in runs if row.student_id is not None)
    student_ids.update(int(row.student_id) for row in accounts_pending)
    student_ids.update(int(row.student_id) for row in resource_balances_pending)
    student_ids.update(int(row.student_id) for row in assets_pending)
    student_ids.update(int(row.student_id) for row in reports_pending if row.student_id is not None)
    pending_chest_ids = {row.chest_id for row in chest_attempts_pending}
    if pending_chest_ids:
        student_ids.update(int(row.student_id) for row in db.query(GameChest).filter(
            GameChest.chest_id.in_(pending_chest_ids)
        ).all())
    students = db.query(Student).filter(Student.id.in_(student_ids)).all() if student_ids else []
    student_map = {int(row.id): row for row in students}
    accounts = {
        int(row.student_id): row
        for row in db.query(GameCoinAccount).filter(GameCoinAccount.student_id.in_(student_ids)).all()
    } if student_ids else {}
    wallets = {
        int(row.student_id): row
        for row in db.query(GameWallet).filter(GameWallet.student_id.in_(student_ids)).all()
    } if student_ids else {}
    gacha_states = {
        int(row.student_id): row
        for row in db.query(GameGachaState).filter(GameGachaState.student_id.in_(student_ids)).all()
    } if student_ids else {}
    pet_states = {
        int(row.student_id): row
        for row in db.query(GamePetState).filter(GamePetState.student_id.in_(student_ids)).all()
    } if student_ids else {}
    resource_balances: dict[int, dict[str, dict[str, int]]] = {}
    if student_ids:
        for row in db.query(GameResourceBalance).filter(
            GameResourceBalance.student_id.in_(student_ids)
        ).order_by(GameResourceBalance.id.asc()).all():
            resource_balances.setdefault(int(row.student_id), {})[row.resource_key] = {
                "amount": int(row.amount), "revision": int(row.revision or 1)
            }
    assets_by_student: dict[int, list[dict]] = {}
    achievements_by_student: dict[int, list[dict]] = {}
    chests_by_student: dict[int, list[dict]] = {}
    chest_attempts_by_student: dict[int, list[dict]] = {}
    reports_by_student: dict[int, list[dict]] = {}
    if student_ids:
        for asset in db.query(GameAsset).filter(GameAsset.student_id.in_(student_ids)).order_by(GameAsset.id.asc()).all():
            assets_by_student.setdefault(int(asset.student_id), []).append({
                "asset_id": asset.asset_id,
                "kind": asset.kind,
                "name": canonical_game_asset_name(asset.asset_id, asset.name),
                "power_bonus": round(float(asset.power_bonus or 0), 2),
                "equipped": bool(asset.equipped),
                "slot": asset.slot,
                "level": int(asset.level or 0),
                "durability": int(asset.durability or 0),
                "max_durability": int(asset.max_durability or 0),
                "hunger_value": asset.hunger_value,
                "hunger_date": asset.hunger_date,
                "upgrade_progress": int(asset.upgrade_progress or 0),
                "revision": int(asset.revision or 0),
            })
        for row in db.query(GameAchievement).filter(GameAchievement.student_id.in_(student_ids)).order_by(GameAchievement.id.asc()).all():
            achievements_by_student.setdefault(int(row.student_id), []).append({
                "achievement_id": row.achievement_id,
                "dungeon_id": row.dungeon_id,
                "difficulty": row.difficulty,
                "kind": row.kind,
                "status": row.status,
                "reward_coins": int(row.reward_coins),
                "source_run_id": row.source_run_id,
                "created_at": _iso(row.created_at),
                "claimed_at": _iso(row.claimed_at),
            })
        for row in db.query(GameChest).filter(GameChest.student_id.in_(student_ids)).order_by(GameChest.id.asc()).all():
            chests_by_student.setdefault(int(row.student_id), []).append({
                "chest_id": row.chest_id,
                "source_run_id": row.source_run_id,
                "dungeon_id": row.dungeon_id,
                "difficulty": row.difficulty,
                "contract_version": int(row.contract_version or 2),
                "tier": row.tier,
                "energy_threshold": int(row.energy_threshold or 0),
                "status": row.status,
                "puzzle_json": row.puzzle_json,
                "solution_json": row.solution_json,
                "attempt_count": int(row.attempt_count),
                "coin_reward": int(row.coin_reward),
                "diamond_reward": int(row.diamond_reward),
                "revision": int(row.revision),
                "created_at": _iso(row.created_at),
                "opened_at": _iso(row.opened_at),
            })
        for row in db.query(GameChestAttempt).join(GameChest, GameChest.chest_id == GameChestAttempt.chest_id).filter(
            GameChest.student_id.in_(student_ids)
        ).order_by(GameChestAttempt.id.asc()).all():
            chest = db.query(GameChest).filter_by(chest_id=row.chest_id).first()
            if chest is not None:
                chest_attempts_by_student.setdefault(int(chest.student_id), []).append({
                    "chest_id": row.chest_id,
                    "client_request_id": row.client_request_id,
                    "request_fingerprint": row.request_fingerprint,
                    "response_json": row.response_json,
                    "created_at": _iso(row.created_at),
                })
        for row in db.query(GameQuestionReport).filter(GameQuestionReport.student_id.in_(student_ids)).order_by(GameQuestionReport.id.asc()).all():
            student = student_map.get(int(row.student_id))
            reports_by_student.setdefault(int(row.student_id), []).append({
                "report_id": row.report_id,
                "client_request_id": row.client_request_id,
                "source_session_id": int(row.session_id),
                "student_uuid": student.student_uuid if student else "",
                "run_id": row.run_id,
                "question_id": row.question_id,
                "dungeon_id": row.dungeon_id,
                "difficulty": row.difficulty,
                "package_version": int(row.package_version),
                "content_version": row.content_version,
                "report_type": row.report_type,
                "description": row.description,
                "status": row.status,
                "revision": int(row.revision),
                "created_at": _iso(row.created_at),
                "updated_at": _iso(row.updated_at),
            })

    bundles: dict[int, dict] = {}
    for student_id in student_ids:
        student = student_map.get(student_id)
        if student is None:
            continue
        account = accounts.get(student_id)
        bundles[student_id] = {
            "student_uuid": student.student_uuid or "",
            "student_name": student.name,
            "account": ({
                "coins": int(account.coins),
                "diamonds": int(wallets[student_id].balance) if student_id in wallets else 0,
                "stamina_date": account.stamina_date,
                "stamina_used": int(account.stamina_used),
                "revision": int(account.revision),
            } if account else None),
            "resources": {
                "balances": {key: value["amount"] for key, value in resource_balances.get(student_id, {}).items()},
                "revisions": {key: value["revision"] for key, value in resource_balances.get(student_id, {}).items()},
            },
            "assets": assets_by_student.get(student_id, []),
            "gacha": ( {
                "banner_id": gacha_states[student_id].banner_id,
                "draw_count": int(gacha_states[student_id].draw_count),
                "draws_since_rare": int(gacha_states[student_id].draws_since_rare or 0),
                "armor_fragments": int(gacha_states[student_id].armor_fragments),
                "armor_fragments_by_slot": gacha_states[student_id].armor_fragments_by_slot_json,
                "weapon_fragments": int(gacha_states[student_id].weapon_fragments),
                "rare_equipment_fragments": int(gacha_states[student_id].rare_equipment_fragments),
                "rare_pet_fragments": int(gacha_states[student_id].rare_pet_fragments),
                "revision": int(gacha_states[student_id].revision),
            } if student_id in gacha_states else None),
            "pet_state": ({
                "cat_food_count": int(pet_states[student_id].cat_food_count),
                "roast_meat_count": int(resource_balances.get(student_id, {}).get("roast_meat", {}).get("amount", 0)),
                "revision": int(pet_states[student_id].revision),
            } if student_id in pet_states else None),
            "achievements": achievements_by_student.get(student_id, []),
            "chests": chests_by_student.get(student_id, []),
            "chest_attempts": chest_attempts_by_student.get(student_id, []),
            "question_reports": reports_by_student.get(student_id, []),
            "gacha_draws": [],
            "transactions": [],
            "runs": [],
        }

    for row in transactions:
        bundle = bundles.get(int(row.student_id))
        if bundle is None:
            continue
        bundle["transactions"].append({
            "idempotency_key": row.idempotency_key,
            "amount": int(row.amount),
            "currency": row.currency,
            "reason": row.reason,
            "reference_id": row.reference_id,
            "details_json": row.details_json,
            "created_at": _iso(row.created_at),
        })

    for row in draws:
        bundle = bundles.get(int(row.student_id))
        if bundle is None:
            continue
        bundle["gacha_draws"].append({
            "draw_id": str(row.id),
            "banner_id": row.banner_id,
            "config_version": int(row.config_version),
            "idempotency_key": row.idempotency_key,
            "quantity": int(row.quantity),
            "cost": int(row.cost),
            "draw_count_before": int(row.draw_count_before),
            "draw_count_after": int(row.draw_count_after),
            "results_json": row.results_json,
            "created_at": _iso(row.created_at),
        })

    run_fields = (
        "run_id", "student_name", "dungeon_id", "node_id", "assigned_question_ids_json",
        "base_question_count", "unused_question_ids_json", "question_pool_json", "started_date",
        "start_client_id", "question_pool_version", "package_name", "package_difficulty",
        "package_content_version", "actual_power", "effective_power", "power_cap",
        "contract_version", "question_presentation_version", "current_hp", "max_hp", "damage_cap", "chest_energy", "chest_tier",
        "last_raw_damage", "last_damage", "last_armor_damage", "last_health_damage",
        "last_armor_overflow_wasted", "last_chest_energy_gained", "question_batch_size",
        "question_batch_index", "failure_reason",
        "weapon_asset_id", "weapon_level", "weapon_power", "weapon_damage_type",
        "matchup_formula_version", "combo_correct_count", "combo_required",
        "enemy_max_hp", "enemy_hp", "max_lives", "lives_remaining", "phase", "status", "outcome",
        "wrong_question_ids_json", "pending_review_ids_json", "next_question_offset", "reward_json",
    )
    for row in runs:
        bundle = bundles.get(int(row.student_id))
        if bundle is None:
            continue
        run = {field: getattr(row, field) for field in run_fields}
        run["created_at"] = _iso(row.created_at)
        run["updated_at"] = _iso(row.updated_at)
        attempts = db.query(FixedDungeonAttempt).filter_by(run_id=row.run_id).order_by(
            FixedDungeonAttempt.id.asc()
        ).all()
        rewards = db.query(FixedDungeonReward).filter_by(run_id=row.run_id).order_by(
            FixedDungeonReward.id.asc()
        ).all()
        bundle["runs"].append({
            "run": run,
            "attempts": [{
                "question_id": int(item.question_id),
                "phase": item.phase,
                "choice": item.choice,
                "display_choice": item.display_choice,
                "question_instance_id": item.question_instance_id,
                "correct": bool(item.correct),
                "damage": round(float(item.damage or 0), 2),
                "feedback_json": item.feedback_json,
                "lives_after": int(item.lives_after),
                "client_id": item.client_id,
                "answered_at_ms": int(item.answered_at_ms),
                "created_at": _iso(item.created_at),
            } for item in attempts],
            "question_presentations": [{
                "question_instance_id": item.question_instance_id,
                "run_type": item.run_type,
                "question_id": item.question_id,
                "source_key": item.source_key,
                "content_version": item.content_version,
                "phase": item.phase,
                "occurrence": int(item.occurrence),
                "display_order_json": item.display_order_json,
                "created_at": _iso(item.created_at),
            } for item in db.query(GameQuestionPresentation).filter_by(run_id=row.run_id).order_by(
                GameQuestionPresentation.id.asc()
            ).all()],
            "rewards": [{
                "reward_date": item.reward_date,
                "amount": int(item.amount),
                "daily_reward_amount": int(item.daily_reward_amount),
                "perfect_bonus": int(item.perfect_bonus),
                "remaining_lives": int(item.remaining_lives),
                "idempotency_key": item.idempotency_key,
                "created_at": _iso(item.created_at),
            } for item in rewards],
        })

    return {
        "status": "success",
        "resource_definitions": [{
            "resource_key": row.resource_key,
            "display_name": row.display_name,
            "unit": row.unit,
            "resource_group": row.resource_group,
            "default_amount": int(row.default_amount or 0),
            "daily_limit": int(row.daily_limit) if row.daily_limit is not None else None,
            "editable": bool(row.editable),
            "enabled": bool(row.enabled),
            "sort_order": int(row.sort_order or 0),
            "metadata_json": row.metadata_json or "{}",
            "revision": int(row.revision or 1),
        } for row in resource_definitions],
        "students": list(bundles.values()),
        "pending_run_ids": [row.run_id for row in runs if int(row.student_id) in bundles],
        "pending_transaction_keys": list(dict.fromkeys(
            [row.idempotency_key for row in transactions if int(row.student_id) in bundles]
            + [row.idempotency_key for row in draws if int(row.student_id) in bundles]
        )),
        "pending_account_student_uuids": list(dict.fromkeys(
            student_map[int(student_id)].student_uuid or ""
            for student_id in ({int(row.student_id) for row in accounts_pending}
                               | {int(row.student_id) for row in resource_balances_pending})
            if int(student_id) in student_map and int(student_id) in bundles
        )),
        "pending_asset_keys": [{
            "student_uuid": student_map[int(row.student_id)].student_uuid or "",
            "asset_id": row.asset_id,
        } for row in assets_pending if int(row.student_id) in student_map and int(row.student_id) in bundles],
        "pending_chest_attempts": [{
            "chest_id": row.chest_id,
            "client_request_id": row.client_request_id,
        } for row in chest_attempts_pending],
        "pending_question_report_ids": [row.report_id for row in reports_pending],
    }


def acknowledge_portal_results(db: Session, run_ids: list, transaction_keys: list, *,
                               account_student_uuids: list | None = None,
                               asset_keys: list | None = None,
                               chest_attempts: list | None = None,
                               question_report_ids: list | None = None) -> dict:
    run_ids = list(dict.fromkeys(str(value).strip()[:120] for value in run_ids if str(value).strip()))[:5000]
    transaction_keys = list(dict.fromkeys(str(value).strip()[:240] for value in transaction_keys if str(value).strip()))[:5000]
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    runs = db.query(FixedDungeonRun).filter(
        FixedDungeonRun.run_id.in_(run_ids),
        FixedDungeonRun.cloud_synced_at.is_(None),
    ).all() if run_ids else []
    transactions = db.query(GameCoinTransaction).filter(
        GameCoinTransaction.idempotency_key.in_(transaction_keys),
        GameCoinTransaction.cloud_synced_at.is_(None),
    ).all() if transaction_keys else []
    draws = db.query(GameGachaDraw).filter(
        GameGachaDraw.idempotency_key.in_(transaction_keys),
        GameGachaDraw.cloud_synced_at.is_(None),
    ).all() if transaction_keys else []
    touched_student_ids = {int(row.student_id) for row in runs if row.student_id is not None}
    touched_student_ids.update(int(row.student_id) for row in transactions)
    touched_student_ids.update(int(row.student_id) for row in draws)
    now_uuids = list(dict.fromkeys(str(value).strip()[:64] for value in (account_student_uuids or []) if str(value).strip()))[:5000]
    students = db.query(Student).filter(Student.student_uuid.in_(now_uuids)).all() if now_uuids else []
    student_by_uuid = {row.student_uuid: int(row.id) for row in students}
    touched_student_ids.update(student_by_uuid.values())
    accounts = db.query(GameCoinAccount).filter(
        GameCoinAccount.student_id.in_(touched_student_ids)
    ).all() if touched_student_ids else []
    resource_rows = db.query(GameResourceBalance).filter(
        GameResourceBalance.student_id.in_(touched_student_ids)
    ).all() if touched_student_ids else []
    asset_rows = []
    acknowledged_asset_pairs = set()
    for raw in asset_keys or []:
        if not isinstance(raw, dict):
            continue
        student_id = student_by_uuid.get(str(raw.get("student_uuid") or ""))
        asset_id = str(raw.get("asset_id") or "").strip()[:100]
        if student_id and asset_id:
            row = db.query(GameAsset).filter_by(student_id=student_id, asset_id=asset_id).first()
            if row:
                asset_rows.append(row)
                acknowledged_asset_pairs.add((student_id, asset_id))
    if touched_student_ids:
        for row in db.query(GameAsset).filter(GameAsset.student_id.in_(touched_student_ids)).all():
            pair = (int(row.student_id), row.asset_id)
            if pair not in acknowledged_asset_pairs:
                asset_rows.append(row)
                acknowledged_asset_pairs.add(pair)
    attempt_rows = []
    for raw in chest_attempts or []:
        if not isinstance(raw, dict):
            continue
        chest_id = str(raw.get("chest_id") or "").strip()[:120]
        request_id = str(raw.get("client_request_id") or "").strip()[:160]
        if chest_id and request_id:
            row = db.query(GameChestAttempt).filter_by(chest_id=chest_id, client_request_id=request_id).first()
            if row:
                attempt_rows.append(row)
    report_ids = list(dict.fromkeys(str(value).strip()[:120] for value in (question_report_ids or []) if str(value).strip()))[:5000]
    reports = db.query(GameQuestionReport).filter(GameQuestionReport.report_id.in_(report_ids)).all() if report_ids else []
    for row in runs:
        row.cloud_synced_at = now
    for row in transactions:
        row.cloud_synced_at = now
    for row in draws:
        row.cloud_synced_at = now
    for row in accounts:
        row.cloud_synced_at = now
    for row in resource_rows:
        row.cloud_synced_at = now
    for row in asset_rows:
        row.cloud_synced_at = now
    for row in attempt_rows:
        row.cloud_synced_at = now
    for row in reports:
        row.cloud_synced_at = now
    db.commit()
    return {"status": "success", "acknowledged_runs": len(runs), "acknowledged_transactions": len(transactions),
            "acknowledged_gacha_draws": len(draws), "acknowledged_accounts": len(accounts),
            "acknowledged_assets": len(asset_rows),
            "acknowledged_resource_balances": len(resource_rows),
            "acknowledged_chest_attempts": len(attempt_rows),
            "acknowledged_question_reports": len(reports)}
