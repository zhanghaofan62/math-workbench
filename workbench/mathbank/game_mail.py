"""Authoritative student mail, receipt state, and resource claims."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import uuid
from zoneinfo import ZoneInfo

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from mathbank.database import (
    GameCoinAccount,
    GameCoinTransaction,
    GameMail,
    GameMailRecipient,
    GameResourceDefinition,
    Student,
)
from mathbank.game_portal import (
    PortalError,
    account_snapshot,
    adjust_resource_amount,
    ensure_account,
    ensure_builtin_resource_definitions,
    get_resource_amount,
)


BEIJING = ZoneInfo("Asia/Shanghai")
MAX_MAIL_RECIPIENTS = 2000
MAX_MAIL_CONTENT = 5000
MAX_RESOURCE_AMOUNT = 1_000_000
MAX_MAIL_REWARD_ITEMS = 20
MAIL_REWARD_CURRENCY_GROUP = "currency"
REWARD_KEY_PATTERN = re.compile(r"[A-Za-z0-9:_-]{1,100}")


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def _iso(value: dt.datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(BEIJING).isoformat()


def _fingerprint(value: dict) -> str:
    packed = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(packed.encode("utf-8")).hexdigest()


def _is_mail_reward_resource(definition: GameResourceDefinition | None) -> bool:
    return bool(
        definition
        and definition.enabled
        and definition.resource_key != "stamina"
        and (definition.editable or definition.resource_group == MAIL_REWARD_CURRENCY_GROUP)
    )


def mail_resource_catalog(db: Session) -> dict:
    ensure_builtin_resource_definitions(db)
    definitions = db.query(GameResourceDefinition).filter_by(enabled=True).filter(
        GameResourceDefinition.resource_key != "stamina"
    ).order_by(GameResourceDefinition.sort_order.asc(), GameResourceDefinition.resource_key.asc()).all()
    definitions = [row for row in definitions if _is_mail_reward_resource(row)]
    return {
        "contractVersion": 1,
        "items": [{
            "resourceKey": row.resource_key,
            "displayName": row.display_name,
            "unit": row.unit,
        } for row in definitions],
    }


def _validated_reward_items(
    db: Session,
    *,
    rewards: object,
    reward_resource_key: str | None,
    reward_amount: object,
) -> list[dict]:
    """Validate and enrich one or more mail rewards while preserving order."""

    raw_items: list[object]
    if rewards is not None:
        if not isinstance(rewards, list):
            raise PortalError("VALIDATION_ERROR", "奖励列表格式无效", 400)
        raw_items = list(rewards)
    elif str(reward_resource_key or "").strip() or reward_amount not in (None, 0, "0", ""):
        raw_items = [{"resourceKey": reward_resource_key, "amount": reward_amount}]
    else:
        raw_items = []
    if not raw_items:
        raise PortalError("VALIDATION_ERROR", "请至少选择一种奖励资源", 400)
    if len(raw_items) > MAX_MAIL_REWARD_ITEMS:
        raise PortalError(
            "VALIDATION_ERROR", f"单封邮件最多发放 {MAX_MAIL_REWARD_ITEMS} 种奖励", 400
        )

    parsed: list[tuple[str, int]] = []
    seen: set[str] = set()
    for raw in raw_items:
        if not isinstance(raw, dict):
            raise PortalError("VALIDATION_ERROR", "奖励资源或数量无效", 400)
        resource_key = str(raw.get("resourceKey") or "").strip()
        if not REWARD_KEY_PATTERN.fullmatch(resource_key):
            raise PortalError("VALIDATION_ERROR", "奖励资源或数量无效", 400)
        if resource_key in seen:
            raise PortalError("VALIDATION_ERROR", "同一封邮件不能重复添加同一种奖励资源", 400)
        seen.add(resource_key)
        raw_amount = raw.get("amount")
        if isinstance(raw_amount, bool):
            raise PortalError("VALIDATION_ERROR", "奖励数量必须是正整数", 400)
        try:
            amount = int(raw_amount)
        except (TypeError, ValueError, OverflowError) as exc:
            raise PortalError("VALIDATION_ERROR", "奖励数量必须是正整数", 400) from exc
        if isinstance(raw_amount, float) and not raw_amount.is_integer():
            raise PortalError("VALIDATION_ERROR", "奖励数量必须是正整数", 400)
        if not 1 <= amount <= MAX_RESOURCE_AMOUNT:
            raise PortalError("VALIDATION_ERROR", "奖励资源或数量无效", 400)
        parsed.append((resource_key, amount))

    ensure_builtin_resource_definitions(db)
    definitions = {
        row.resource_key: row
        for row in db.query(GameResourceDefinition).filter(
            GameResourceDefinition.resource_key.in_([key for key, _ in parsed]),
            GameResourceDefinition.enabled.is_(True),
        ).all()
    }
    items = []
    for resource_key, amount in parsed:
        definition = definitions.get(resource_key)
        if not _is_mail_reward_resource(definition):
            raise PortalError("VALIDATION_ERROR", "该资源不能通过邮件发放", 400)
        items.append({
            "resourceKey": resource_key,
            "displayName": definition.display_name,
            "unit": definition.unit,
            "amount": amount,
        })
    return items


def _stored_reward_items(mail: GameMail) -> list:
    """Return only the JSON reward list, ignoring legacy single-reward columns."""

    try:
        stored = json.loads(mail.reward_items_json or "[]")
    except (TypeError, ValueError):
        return []
    return stored if isinstance(stored, list) else []


def _mail_reward_items(mail: GameMail) -> list[dict]:
    """Read the immutable reward list, falling back to legacy single-reward rows."""

    items: list[dict] = []
    for raw in _stored_reward_items(mail):
        if not isinstance(raw, dict):
            continue
        resource_key = str(raw.get("resourceKey") or "").strip()
        if not resource_key:
            continue
        try:
            amount = int(raw.get("amount"))
        except (TypeError, ValueError, OverflowError):
            continue
        if amount <= 0:
            continue
        items.append({
            "resourceKey": resource_key,
            "displayName": str(raw.get("displayName") or resource_key),
            "unit": str(raw.get("unit") or "个"),
            "amount": amount,
        })
    if items:
        return items
    if mail.reward_resource_key and int(mail.reward_amount or 0) > 0:
        return [{
            "resourceKey": mail.reward_resource_key,
            "displayName": mail.reward_display_name or mail.reward_resource_key,
            "unit": mail.reward_unit or "个",
            "amount": int(mail.reward_amount),
        }]
    return []


def _legacy_reward(items: list[dict]) -> dict | None:
    if not items:
        return None
    first = items[0]
    return {
        "resourceKey": first["resourceKey"],
        "displayName": first["displayName"],
        "unit": first["unit"],
        "amount": first["amount"],
    }


def send_game_mail(
    db: Session,
    *,
    category: str,
    title: str,
    content: str,
    all_students: bool,
    recipient_student_uuids: list[str] | None,
    client_request_id: str,
    reward_resource_key: str | None = None,
    reward_amount: int | None = None,
    rewards: list[dict] | None = None,
) -> dict:
    category = str(category or "").strip()
    title = str(title or "").strip()
    content = str(content or "").strip()
    request_id = str(client_request_id or "").strip()
    if category not in {"announcement", "reward"} or not title or len(title) > 160:
        raise PortalError("VALIDATION_ERROR", "邮件类别或标题无效", 400)
    if not content or len(content) > MAX_MAIL_CONTENT:
        raise PortalError("VALIDATION_ERROR", "邮件正文不能为空且不能超过 5000 字", 400)
    if not request_id or len(request_id) > 160:
        raise PortalError("VALIDATION_ERROR", "邮件请求编号无效", 400)

    reward_items: list[dict] = []
    if category == "announcement":
        has_rewards = bool(rewards) or bool(str(reward_resource_key or "").strip()) or (
            reward_amount not in (None, 0, "0", "")
        )
        if has_rewards:
            raise PortalError("VALIDATION_ERROR", "公告邮件不能包含资源奖励", 400)
    else:
        reward_items = _validated_reward_items(
            db,
            rewards=rewards,
            reward_resource_key=reward_resource_key,
            reward_amount=reward_amount,
        )
    reward = _legacy_reward(reward_items)

    if all_students:
        students = db.query(Student).filter(Student.student_uuid != "").order_by(Student.id.asc()).all()
        uuids = [str(row.student_uuid or "").strip() for row in students]
    else:
        uuids = list(dict.fromkeys(
            str(value or "").strip()[:64] for value in (recipient_student_uuids or []) if str(value or "").strip()
        ))
        if not uuids:
            raise PortalError("VALIDATION_ERROR", "至少选择一名收件学生", 400)
        students = db.query(Student).filter(Student.student_uuid.in_(uuids)).order_by(Student.id.asc()).all()
        found = {str(row.student_uuid or "") for row in students}
        if found != set(uuids):
            raise PortalError("NOT_FOUND", "部分收件学生不存在或尚未绑定云端身份", 404)
    if len(students) > MAX_MAIL_RECIPIENTS:
        raise PortalError("VALIDATION_ERROR", "单封邮件收件人数不能超过 2000", 400)
    if not students:
        raise PortalError("INVALID_STATE", "当前没有可发送的云端学生", 409)

    request_content = {
        "category": category,
        "title": title,
        "content": content,
        "allStudents": bool(all_students),
        "recipientStudentUuids": [] if all_students else sorted(uuids),
        "reward": reward,
        "rewards": reward_items,
    }
    fingerprint = _fingerprint(request_content)
    # Databases written before multi-reward mail stored a fingerprint over the
    # same payload without the `rewards` list. Accept that exact legacy shape
    # only for rows that have no reward list of their own, so old pending
    # sends can still be confirmed idempotently without weakening new mail.
    legacy_fingerprint = _fingerprint({
        key: value for key, value in request_content.items() if key != "rewards"
    })
    replay = db.query(GameMail).filter_by(client_request_id=request_id).first()
    if replay:
        if replay.request_fingerprint != fingerprint and not (
            not _stored_reward_items(replay)
            and replay.request_fingerprint == legacy_fingerprint
        ):
            raise PortalError("IDEMPOTENCY_CONFLICT", "相同请求编号已用于不同邮件", 409)
        count = db.query(GameMailRecipient.id).filter_by(mail_id=replay.mail_id).count()
        return {"contractVersion": 1, "mailId": replay.mail_id, "recipientCount": count,
                "createdAt": _iso(replay.created_at), "idempotent": True}

    mail_id = f"mail-{uuid.uuid4().hex}"
    mail = GameMail(
        mail_id=mail_id,
        category=category,
        title=title,
        content=content,
        reward_resource_key=reward["resourceKey"] if reward else None,
        reward_amount=reward["amount"] if reward else 0,
        reward_display_name=reward["displayName"] if reward else None,
        reward_unit=reward["unit"] if reward else None,
        reward_items_json=json.dumps(reward_items, ensure_ascii=False),
        client_request_id=request_id,
        request_fingerprint=fingerprint,
    )
    db.add(mail)
    db.flush()
    db.add_all(GameMailRecipient(mail_id=mail_id, student_id=row.id) for row in students)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        replay = db.query(GameMail).filter_by(client_request_id=request_id).first()
        if replay and (
            replay.request_fingerprint == fingerprint
            or (not _stored_reward_items(replay)
                and replay.request_fingerprint == legacy_fingerprint)
        ):
            count = db.query(GameMailRecipient.id).filter_by(mail_id=replay.mail_id).count()
            return {"contractVersion": 1, "mailId": replay.mail_id, "recipientCount": count,
                    "createdAt": _iso(replay.created_at), "idempotent": True}
        if replay:
            raise PortalError("IDEMPOTENCY_CONFLICT", "相同请求编号已用于不同邮件", 409) from exc
        raise
    return {"contractVersion": 1, "mailId": mail_id, "recipientCount": len(students),
            "createdAt": _iso(mail.created_at), "idempotent": False}


def _mail_item(mail: GameMail, recipient: GameMailRecipient) -> dict:
    rewards = _mail_reward_items(mail) if mail.category == "reward" else []
    reward = rewards[0] if rewards else None
    claimed = recipient.claimed_at is not None
    read = recipient.read_at is not None
    return {
        "mailId": mail.mail_id,
        "category": mail.category,
        "title": mail.title,
        "content": mail.content,
        "sentAt": _iso(mail.created_at),
        "readAt": _iso(recipient.read_at),
        "claimedAt": _iso(recipient.claimed_at),
        "autoPopup": mail.category == "announcement" and not read,
        "canClaim": mail.category == "reward" and not claimed and bool(rewards),
        "canDelete": mail.category != "reward" or claimed,
        "reward": reward,
        "rewards": rewards,
    }


def list_game_mail(db: Session, student: Student, *, limit: int = 100) -> dict:
    try:
        limit = max(1, min(200, int(limit)))
    except (TypeError, ValueError, OverflowError) as exc:
        raise PortalError("VALIDATION_ERROR", "邮件分页参数无效", 400) from exc
    rows = db.query(GameMail, GameMailRecipient).join(
        GameMailRecipient, GameMailRecipient.mail_id == GameMail.mail_id
    ).filter(
        GameMailRecipient.student_id == student.id,
        GameMailRecipient.deleted_at.is_(None),
    ).order_by(GameMail.created_at.desc(), GameMailRecipient.id.desc()).limit(limit).all()
    items = [_mail_item(mail, recipient) for mail, recipient in rows]
    return {
        "contractVersion": 1,
        "items": items,
        "unreadCount": sum(1 for item in items if item["readAt"] is None),
        "pendingRewardCount": sum(1 for item in items if item["canClaim"]),
    }


def mark_game_mail_read(db: Session, student: Student, *, mail_id: str, request_id: str) -> dict:
    if not str(request_id or "").strip() or len(str(request_id)) > 160:
        raise PortalError("VALIDATION_ERROR", "邮件请求编号无效", 400)
    recipient = db.query(GameMailRecipient).filter_by(mail_id=str(mail_id), student_id=student.id).first()
    if recipient is None or recipient.deleted_at is not None:
        raise PortalError("NOT_FOUND", "邮件不存在", 404)
    if recipient.read_at is None:
        recipient.read_at = _utcnow()
        db.commit()
    return {"contractVersion": 1, "mailId": str(mail_id), "readAt": _iso(recipient.read_at)}


def claim_game_mail(
    db: Session,
    student: Student,
    *,
    mail_id: str,
    request_id: str,
    today: str | None = None,
) -> dict:
    request_id = str(request_id or "").strip()
    if not request_id or len(request_id) > 160:
        raise PortalError("VALIDATION_ERROR", "邮件领取请求编号无效", 400)
    mail = db.query(GameMail).filter_by(mail_id=str(mail_id)).first()
    recipient = db.query(GameMailRecipient).filter_by(mail_id=str(mail_id), student_id=student.id).first()
    if mail is None or recipient is None or recipient.deleted_at is not None:
        raise PortalError("NOT_FOUND", "邮件不存在", 404)
    reward_items = _mail_reward_items(mail)
    if mail.category != "reward" or not reward_items:
        raise PortalError("INVALID_STATE", "这封邮件没有可领取的资源奖励", 409)

    fingerprint = _fingerprint({"mailId": mail.mail_id})
    if recipient.claim_request_id == request_id and recipient.claim_fingerprint != fingerprint:
        raise PortalError("IDEMPOTENCY_CONFLICT", "相同请求编号已用于不同邮件领取", 409)
    today = today or dt.datetime.now(BEIJING).date().isoformat()
    transaction_key = recipient.claim_transaction_id or f"mail-claim:{mail.mail_id}:{student.student_uuid or student.id}"
    if recipient.claimed_at is not None:
        return {"contractVersion": 1, "mailId": mail.mail_id, "claimed": True, "idempotent": True,
                "transactionId": transaction_key, "snapshot": account_snapshot(db, student, today=today)}

    try:
        account = ensure_account(db, student.id, today)
        definitions = {
            row.resource_key: row
            for row in db.query(GameResourceDefinition).filter(
                GameResourceDefinition.resource_key.in_(
                    [item["resourceKey"] for item in reward_items]
                )
            ).all()
        }
        if any(item["resourceKey"] not in definitions for item in reward_items):
            raise PortalError("INVALID_STATE", "奖励资源暂时不可用，请联系老师", 409)
        expected_revision = int(account.revision)
        bumped = db.query(GameCoinAccount).filter_by(
            student_id=student.id, revision=expected_revision
        ).update({
            GameCoinAccount.revision: GameCoinAccount.revision + 1,
            GameCoinAccount.cloud_synced_at: None,
        }, synchronize_session=False)
        if bumped != 1:
            raise PortalError("STALE_REVISION", "账户已更新，请重新打开邮件后领取", 409)

        claimed_at = _utcnow()
        claimed = db.query(GameMailRecipient).filter(
            GameMailRecipient.id == recipient.id,
            GameMailRecipient.claimed_at.is_(None),
            GameMailRecipient.deleted_at.is_(None),
        ).update({
            GameMailRecipient.claimed_at: claimed_at,
            GameMailRecipient.claim_request_id: request_id,
            GameMailRecipient.claim_fingerprint: fingerprint,
            GameMailRecipient.claim_transaction_id: transaction_key,
        }, synchronize_session=False)
        if claimed != 1:
            db.rollback()
            recipient = db.query(GameMailRecipient).filter_by(mail_id=mail.mail_id, student_id=student.id).first()
            if recipient and recipient.claimed_at is not None:
                return {"contractVersion": 1, "mailId": mail.mail_id, "claimed": True, "idempotent": True,
                        "transactionId": recipient.claim_transaction_id or transaction_key,
                        "snapshot": account_snapshot(db, student, today=today)}
            raise PortalError("STALE_REVISION", "邮件状态已更新，请刷新后重试", 409)

        reward_total = len(reward_items)
        for index, item in enumerate(reward_items):
            item_key = transaction_key if reward_total == 1 else f"{transaction_key}:{index}"
            resource_key = item["resourceKey"]
            definition = definitions[resource_key]
            existing = db.query(GameCoinTransaction).filter_by(idempotency_key=item_key).first()
            if existing is not None:
                details = json.loads(existing.details_json or "{}")
                if details.get("mailId") != mail.mail_id:
                    raise PortalError("IDEMPOTENCY_CONFLICT", "邮件奖励流水编号冲突", 409)
                continue
            before = get_resource_amount(db, student.id, resource_key)
            adjust_resource_amount(db, student.id, resource_key, int(item["amount"]))
            details = {
                "mailId": mail.mail_id,
                "mailTitle": mail.title,
                "resourceKey": resource_key,
                "resourceDisplayName": item["displayName"] or definition.display_name,
                "resourceUnit": item["unit"] or definition.unit,
                "amount": int(item["amount"]),
                "rewardIndex": index,
                "rewardCount": reward_total,
                "clientRequestId": request_id,
                "requestFingerprint": fingerprint,
                "previousAmount": before,
                "newAmount": before + int(item["amount"]),
            }
            db.add(GameCoinTransaction(
                student_id=student.id,
                amount=int(item["amount"]),
                currency=resource_key,
                reason="mail_reward",
                reference_id=mail.mail_id,
                idempotency_key=item_key,
                details_json=json.dumps(details, ensure_ascii=False),
            ))
        snapshot = account_snapshot(db, student, today=today, commit=False)
        db.commit()
    except Exception:
        db.rollback()
        raise

    return {"contractVersion": 1, "mailId": mail.mail_id, "claimed": True, "idempotent": False,
            "transactionId": transaction_key, "snapshot": snapshot}


def delete_game_mail(db: Session, student: Student, *, mail_id: str, request_id: str) -> dict:
    if not str(request_id or "").strip() or len(str(request_id)) > 160:
        raise PortalError("VALIDATION_ERROR", "邮件删除请求编号无效", 400)
    mail = db.query(GameMail).filter_by(mail_id=str(mail_id)).first()
    recipient = db.query(GameMailRecipient).filter_by(mail_id=str(mail_id), student_id=student.id).first()
    if mail is None or recipient is None:
        raise PortalError("NOT_FOUND", "邮件不存在", 404)
    if mail.category == "reward" and recipient.claimed_at is None:
        raise PortalError("INVALID_STATE", "请先领取奖励，再删除邮件", 409)
    if recipient.deleted_at is None:
        recipient.deleted_at = _utcnow()
        db.commit()
    return {"contractVersion": 1, "mailId": mail.mail_id, "deleted": True}
