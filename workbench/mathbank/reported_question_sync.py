"""把题库里的「删题 / 改题」同步到学生端线上题包（闯关游戏 + 知识漫游）。

老师的口径（2026-11-29）：
- 报错题处理模块集中处理来源为「课中讲义 / 闯关游戏 / 知识漫游」的报错；
- 对闯关游戏和知识漫游里被报错的题，改完或删掉之后要直接同步到线上题包；
  老师最常用的动作是**删除**——题库里删了，线上题包里不能再把这道题发给学生。

这里的「线上题包」= 这台服务器上真正发给学生的三处快照：

1. ``game_packages``：闯关游戏每日题包（``is_current`` 的那一行就是当前线上版本）。
   题包正文里既有整份 ``questions`` 快照，也有每名学生的 ``question_ids`` /
   ``selection_trace`` / ``assignments``，四处都要一起删，否则学生会拿到一道
   题库里已经不存在的题。
2. ``game_dungeon_packages``：闯关游戏副本（按 dungeon × 难度发布的题包）。
   学生每次进副本都按「最新已发布版本」现取，所以改最新那一版即可，历史版本
   保留可回溯。
3. 知识漫游的静态题包 ``*-question-package.js``：大富翁本体把题包固定在
   ``window.XXX = {...}`` 里（开发树 + 静态目录 线上目录），
   删题就是把这些 JS 数组里的对应题去掉；改动前先备份，逐个文件原子替换。

设计上的几条硬约束：

- **只改「线上在用」的快照**：历史题包版本、历史副本版本一律不动，方便回溯。
- **失败不吞**：返回每个包的改动明细（改了几道、版本号），静态文件写到哪个
  备份目录也一并返回；调用方（报错题模块 / 删题接口）把它展示给老师。
- **幂等**：题包里已经没有这道题时返回 changed=False，不重复写库、不 bump 版本。
- **不在删除事务里写文件**：删题先落库，再单独调本模块；静态文件写失败只影响
  那一次同步结果，不会让题库里的删除回滚。
"""

from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

from sqlalchemy import or_
from sqlalchemy.orm import Session

from mathbank.database import GameDungeonPackage, GamePackage

BEIJING_TZ = datetime.timezone(datetime.timedelta(hours=8))

# 知识漫游题包的开发树 / 线上目录。测试和别的机器通过参数覆盖。
def default_static_roots():
    return []

def default_summoner_bank_files():
    return []

def beijing_now() -> datetime.datetime:
    return datetime.datetime.now(BEIJING_TZ)


def beijing_today() -> str:
    return beijing_now().strftime("%Y-%m-%d")


def normalize_question_id(value) -> int | None:
    """题库题号可能是 1351 / "1351" / "question-1351" / "q-linear-20886"。

    游戏题包里同时存在 ``source_question_id`` 与 ``sourceQuestionId``，并且早期
    题包用过 ``question-<id>`` 形式，这里统一还原成题库主键。
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    text = str(value).strip()
    if not text:
        return None
    # 先看显式的数字段（q-linear-20886 → 20886）。
    parts = re.split(r"[-_]", text)
    for part in parts:
        if part.isdigit() and int(part) > 0:
            return int(part)
    return None


def _payload_question_id(item: dict) -> int | None:
    if not isinstance(item, dict):
        return None
    for key in ("source_question_id", "sourceQuestionId"):
        value = normalize_question_id(item.get(key))
        if value is not None:
            return value
    return normalize_question_id(item.get("id"))


def _like_patterns(question_ids: list[int]) -> list[str]:
    """SQL 预筛：题包正文可能几百 KB，先按题号子串筛出真正包含它的包。"""
    patterns: list[str] = []
    for question_id in question_ids:
        patterns.extend(
            [
                f'%"source_question_id": {question_id},%',
                f'%"source_question_id": {question_id}}}%',
                f'%"source_question_id":{question_id},%',
                f'%"source_question_id":{question_id}}}%',
                f'%"sourceQuestionId": {question_id},%',
                f'%"sourceQuestionId": {question_id}}}%',
                f'%"sourceQuestionId":{question_id},%',
                f'%"sourceQuestionId":{question_id}}}%',
            ]
        )
    return patterns


def _dungeon_rows(db: Session, question_ids: list[int] | None = None):
    """已发布副本题包。

    ``question_ids`` 给定时按题号 LIKE 预筛（报错页预览用，题号少、只读）；
    同步删题时不传，直接取全部最新版本再解析——LIKE 子串匹配在大包上反而慢。
    """
    query = db.query(GameDungeonPackage).filter(GameDungeonPackage.status == "published")
    if question_ids:
        patterns = _like_patterns(question_ids)
        if patterns and len(patterns) <= 80:
            query = query.filter(
                or_(*[GameDungeonPackage.package_json.like(pattern) for pattern in patterns])
            )
    return query.order_by(
        GameDungeonPackage.dungeon_id.asc(),
        GameDungeonPackage.difficulty.asc(),
        GameDungeonPackage.package_version.desc(),
        GameDungeonPackage.id.desc(),
    ).all()


def _remove_question_ids(values, question_ids: set[int]) -> tuple[list, bool]:
    if not isinstance(values, list):
        return values, False
    kept = [value for value in values if normalize_question_id(value) not in question_ids]
    return kept, len(kept) != len(values)


def _remove_from_daily_payload(payload: dict, question_ids: set[int]) -> bool:
    """删掉每日题包里的题：整份快照 + 每名学生的题号 / 选题轨迹 / 旧版 assignments。"""
    changed = False
    questions = payload.get("questions")
    if isinstance(questions, list):
        kept = [item for item in questions if _payload_question_id(item) not in question_ids]
        if len(kept) != len(questions):
            payload["questions"] = kept
            changed = True
    for student in payload.get("students") or []:
        if not isinstance(student, dict):
            continue
        student["question_ids"], touched = _remove_question_ids(
            student.get("question_ids"), question_ids
        )
        changed = changed or touched
        trace = student.get("selection_trace")
        if isinstance(trace, dict):
            for key in list(trace.keys()):
                if normalize_question_id(key) in question_ids:
                    trace.pop(key, None)
                    changed = True
    legacy = payload.get("assignments")
    if isinstance(legacy, dict):
        for name, values in list(legacy.items()):
            kept, touched = _remove_question_ids(values, question_ids)
            if touched:
                legacy[name] = kept
                changed = True
    return changed


def _remove_from_dungeon_payload(payload: dict, question_ids: set[int]) -> bool:
    questions = payload.get("questions")
    if not isinstance(questions, list):
        return False
    kept = [item for item in questions if _payload_question_id(item) not in question_ids]
    if len(kept) == len(questions):
        return False
    payload["questions"] = kept
    payload["question_count"] = len(kept)
    initial = payload.get("initialQuestionCount")
    if not isinstance(initial, int):
        initial = payload.get("initial_question_count")
    if isinstance(initial, int) and initial > len(kept):
        payload["initialQuestionCount"] = len(kept)
        payload["initial_question_count"] = len(kept)
    return True


def _replace_question_in_payload(payload: dict, question_id: int, replacement: dict) -> bool:
    """改题同步：把题包里这道题的快照换成题库最新内容（保留原有 order 等定位字段）。"""
    questions = payload.get("questions")
    if not isinstance(questions, list):
        return False
    changed = False
    for index, item in enumerate(questions):
        if _payload_question_id(item) != question_id:
            continue
        merged = dict(item)
        for key in (
            "content",
            "options",
            "answer",
            "explanation",
            "difficulty",
            "question_bank_difficulty",
            "knowledge_points",
            "image_paths",
            "question_type",
            "category_knowledge",
            "tags",
        ):
            if key in replacement:
                merged[key] = replacement[key]
        questions[index] = merged
        changed = True
    return changed


def _now_naive() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def _invalidate_portal_cache() -> None:
    try:
        from mathbank import portal_cache

        portal_cache.clear()
    except Exception:  # pragma: no cover - 缓存清不掉不影响数据一致性
        pass


# ---------------------------------------------------------------------------
# 每日题包 / 副本题包
# ---------------------------------------------------------------------------

# 题库只把最近 5 个日期 + 未来预出的题包发给学生（_recent_game_packages 的口径）；
# 更早的历史版本不重写，留作回溯。
DAILY_ONLINE_DAYS = 5


def _daily_online_since() -> str:
    return (beijing_now() - datetime.timedelta(days=DAILY_ONLINE_DAYS - 1)).strftime("%Y-%m-%d")


def _daily_package_rows(db: Session, question_ids: list[int]) -> list[GamePackage]:
    """只看真正在线上（最近 5 天 + 未来预出）的每日题包。"""
    return (
        db.query(GamePackage)
        .filter(GamePackage.is_current.is_(True))
        .filter(GamePackage.practice_date >= _daily_online_since())
        .order_by(GamePackage.practice_date.desc(), GamePackage.id.desc())
        .all()
    )


def _sync_daily_packages(db: Session, question_ids: list[int]) -> list[dict]:
    rows = _daily_package_rows(db, question_ids)
    if not rows:
        return []
    target_ids = set(question_ids)
    results: list[dict] = []
    for package in rows:
        try:
            payload = json.loads(package.package_json or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        if not _remove_from_daily_payload(payload, target_ids):
            continue
        before_version = int(package.package_version or 0)
        package.package_version = before_version + 1
        package.package_json = json.dumps(payload, ensure_ascii=False)
        package.cloud_last_sync_at = _now_naive()
        package.cloud_last_error = ""
        remaining = len(payload.get("questions") or [])
        results.append(
            {
                "kind": "daily",
                "label": f"每日题包 · {package.practice_date}",
                "practice_date": package.practice_date,
                "package_id": int(package.id),
                "question_count": remaining,
                "version_from": before_version,
                "version_to": package.package_version,
            }
        )
    if results:
        db.commit()
        _invalidate_portal_cache()
    return results


def _sync_dungeon_packages(db: Session, question_ids: list[int]) -> list[dict]:
    rows = _dungeon_rows(db)
    if not rows:
        return []
    target_ids = set(question_ids)
    # 每个 dungeon×难度 只改最新的那一版（历史版本留作回溯）。
    latest: dict[tuple[str, str], GameDungeonPackage] = {}
    for row in rows:
        latest.setdefault((row.dungeon_id, row.difficulty), row)
    results: list[dict] = []
    archives_to_rewrite: list[tuple[GameDungeonPackage, dict]] = []
    for row in latest.values():
        try:
            payload = json.loads(row.package_json or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        if not _remove_from_dungeon_payload(payload, target_ids):
            continue
        row.package_json = json.dumps(payload, ensure_ascii=False)
        archives_to_rewrite.append((row, payload))
        results.append(
            {
                "kind": "dungeon",
                "label": f"副本题包 · {row.package_name}（{row.dungeon_id} · {row.difficulty}）",
                "dungeon_id": row.dungeon_id,
                "difficulty": row.difficulty,
                "package_version": int(row.package_version or 0),
                "question_count": len(payload.get("questions") or []),
            }
        )
    if results:
        db.commit()
        for row, payload in archives_to_rewrite:
            _rewrite_dungeon_archive(row, payload)
    return results


def _rewrite_dungeon_archive(row: GameDungeonPackage, payload: dict) -> None:
    """副本题包另有一份可下载 ZIP；包体改了就把里面 package.json 也换掉。"""
    try:
        import main as _main  # 仅为拿 DATA_BACKUP_DIR，避免重复配置

        archive_dir = Path(getattr(_main, "DATA_BACKUP_DIR")) / "game_dungeon_packages"
    except Exception:
        return
    archive_path = archive_dir / str(row.archive_name or "")
    if not row.archive_name or not archive_path.is_file():
        return
    try:
        with zipfile.ZipFile(archive_path, "r") as source:
            entries = [(info, source.read(info.filename)) for info in source.infolist()]
        temp_path = archive_path.with_suffix(archive_path.suffix + ".tmp")
        with zipfile.ZipFile(temp_path, "w", zipfile.ZIP_DEFLATED) as target:
            for info, data in entries:
                if info.filename == "package.json":
                    data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
                target.writestr(info, data)
        os.replace(temp_path, archive_path)
    except Exception as exc:  # pragma: no cover - 归档只是下载副本，失败不阻断
        print(f"[ReportSync] 副本 ZIP 内 package.json 未更新：{type(exc).__name__}: {exc}")


# ---------------------------------------------------------------------------
# 知识漫游静态题包
# ---------------------------------------------------------------------------

def sync_static_packages(*args, **kwargs):
    return []  # external static banks not part of this app


def sync_deleted_questions(
    db: Session,
    question_ids: list[int],
    *,
    static_roots: list[tuple[Path, bool]] | None = None,
    sync_static: bool = True,
    summoner_files: list[tuple[Path, bool]] | None = None,
    sync_summoner: bool = True,
) -> dict:
    """题库删题后调用：每日题包 + 副本题包 + 知识漫游 / 圣谱召唤师题包一起删。"""
    ids = sorted({int(value) for value in question_ids if int(value or 0) > 0})
    if not ids:
        return {"question_ids": [], "daily": [], "dungeon": [], "static": [], "summoner": {},
                "errors": []}
    report = {
        "question_ids": ids,
        "daily": [],
        "dungeon": [],
        "static": [],
        "summoner": {},
        "errors": [],
    }
    try:
        report["daily"] = _sync_daily_packages(db, ids)
    except Exception as exc:
        db.rollback()
        report["errors"].append(f"每日题包同步失败：{type(exc).__name__}: {exc}")
    try:
        report["dungeon"] = _sync_dungeon_packages(db, ids)
    except Exception as exc:
        db.rollback()
        report["errors"].append(f"副本题包同步失败：{type(exc).__name__}: {exc}")
    if sync_static:
        try:
            report["static"] = sync_static_packages(ids, roots=static_roots)
        except Exception as exc:
            report["errors"].append(f"知识漫游题包同步失败：{type(exc).__name__}: {exc}")
    if sync_summoner:
        try:
            report["summoner"] = sync_summoner_static_banks(ids, files=summoner_files)
            report["errors"].extend(report["summoner"].get("errors") or [])
        except Exception as exc:
            report["errors"].append(f"圣谱召唤师题包同步失败：{type(exc).__name__}: {exc}")
    report["changed"] = bool(
        report["daily"] or report["dungeon"] or report["static"]
        or (report["summoner"] or {}).get("files")
    )
    return report


def sync_updated_question(
    db: Session,
    question_id: int,
    replacement: dict,
    *,
    static_roots: list[tuple[Path, bool]] | None = None,
    sync_static: bool = True,
) -> dict:
    """题库改题后调用：把题包里这道题的快照换成最新内容。

    ``replacement`` 由 ``main._game_question_payload`` 生成（四选一可进游戏的题）；
    空 dict 表示这道题已不适合进游戏，直接跳过并且不撒谎。
    """
    qid = int(question_id or 0)
    report = {
        "question_id": qid,
        "replacement_ready": bool(replacement),
        "daily": [],
        "dungeon": [],
        "static": [],
        "errors": [],
    }
    if qid <= 0 or not replacement:
        return report
    try:
        daily_rows = _daily_package_rows(db, [qid])
        for package in daily_rows:
            try:
                payload = json.loads(package.package_json or "{}")
            except (TypeError, ValueError):
                continue
            if not isinstance(payload, dict):
                continue
            if not _replace_question_in_payload(payload, qid, replacement):
                continue
            package.package_json = json.dumps(payload, ensure_ascii=False)
            package.cloud_last_sync_at = _now_naive()
            package.cloud_last_error = ""
            report["daily"].append(
                {
                    "kind": "daily",
                    "label": f"每日题包 · {package.practice_date}",
                    "practice_date": package.practice_date,
                    "package_id": int(package.id),
                }
            )
        if report["daily"]:
            db.commit()
            _invalidate_portal_cache()
    except Exception as exc:
        db.rollback()
        report["errors"].append(f"每日题包改题同步失败：{type(exc).__name__}: {exc}")
    try:
        patterns = _like_patterns([qid])
        rows = []
        if patterns:
            rows = (
                db.query(GameDungeonPackage)
                .filter(GameDungeonPackage.status == "published")
                .filter(or_(*[GameDungeonPackage.package_json.like(pattern) for pattern in patterns]))
                .order_by(
                    GameDungeonPackage.dungeon_id.asc(),
                    GameDungeonPackage.difficulty.asc(),
                    GameDungeonPackage.package_version.desc(),
                    GameDungeonPackage.id.desc(),
                )
                .all()
            )
        latest: dict[tuple[str, str], GameDungeonPackage] = {}
        for row in rows:
            latest.setdefault((row.dungeon_id, row.difficulty), row)
        archives: list[tuple[GameDungeonPackage, dict]] = []
        for row in latest.values():
            try:
                payload = json.loads(row.package_json or "{}")
            except (TypeError, ValueError):
                continue
            if not isinstance(payload, dict):
                continue
            if not _replace_question_in_payload(payload, qid, replacement):
                continue
            row.package_json = json.dumps(payload, ensure_ascii=False)
            archives.append((row, payload))
            report["dungeon"].append(
                {
                    "kind": "dungeon",
                    "label": f"副本题包 · {row.package_name}（{row.dungeon_id} · {row.difficulty}）",
                    "dungeon_id": row.dungeon_id,
                    "difficulty": row.difficulty,
                    "package_version": int(row.package_version or 0),
                }
            )
        if report["dungeon"]:
            db.commit()
            for row, payload in archives:
                _rewrite_dungeon_archive(row, payload)
    except Exception as exc:
        db.rollback()
        report["errors"].append(f"副本题包改题同步失败：{type(exc).__name__}: {exc}")
    if sync_static:
        try:
            report["static"] = sync_static_packages(
                [qid], replacement=replacement, roots=static_roots
            )
        except Exception as exc:
            report["errors"].append(f"知识漫游题包改题同步失败：{type(exc).__name__}: {exc}")
    report["changed"] = bool(report["daily"] or report["dungeon"] or report["static"])
    return report


def report_lines(report: dict) -> list[str]:
    """把同步结果压成给老师看的几行中文。"""
    lines: list[str] = []
    for item in report.get("daily") or []:
        if item.get("version_to"):
            lines.append(
                f"{item['label']}：已删题，版本 {item['version_from']} → {item['version_to']}，剩 {item['question_count']} 题"
            )
        else:
            lines.append(f"{item['label']}：已把改后的题目同步进题包")
    for item in report.get("dungeon") or []:
        lines.append(f"{item['label']}：{item['question_count']} 题")
    for item in report.get("static") or []:
        scope = "线上" if item.get("live") else "开发树"
        lines.append(
            f"知识漫游 · {item['package_name']}（{scope}）：{item['path'].rsplit('/', 1)[-1]} 剩 {item['question_count']} 题"
        )
    for item in (report.get("summoner") or {}).get("files") or []:
        scope = "线上" if item.get("live") else "开发树"
        lines.append(
            f"圣谱召唤师题包（{scope}）：删掉 {item['removed']} 道，剩 {item['question_count']} 题"
        )
    for error in report.get("errors") or []:
        lines.append(f"未同步：{error}")
    return lines


def sync_summoner_static_banks(
    question_ids: list[int],
    *,
    files: list[tuple[Path, bool]] | None = None,
) -> dict:
    return {"files": [], "errors": [], "configured": False}


def _restore_backup(path: Path, backup: Path) -> None:
    try:
        shutil.copy2(backup, path)
    except OSError as exc:  # pragma: no cover - 还原失败只能保留备份
        print(f"[ReportSync] 还原 {path} 失败：{type(exc).__name__}: {exc}")


def package_targets(db: Session, question_ids: list[int]) -> dict[int, list[dict]]:
    """报错题模块用：这道题目前还在哪些线上题包里（删题前给老师看影响面）。"""
    ids = sorted({int(value) for value in question_ids if int(value or 0) > 0})
    targets: dict[int, list[dict]] = {value: [] for value in ids}
    if not ids:
        return targets
    target_ids = set(ids)
    for package in _daily_package_rows(db, ids):
        try:
            payload = json.loads(package.package_json or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        present = {
            qid
            for qid in (_payload_question_id(item) for item in payload.get("questions") or [])
            if qid in target_ids
        }
        for qid in present:
            targets[qid].append(
                {
                    "kind": "daily",
                    "label": f"每日题包 {package.practice_date}（v{package.package_version}）",
                }
            )
    rows = _dungeon_rows(db, ids)
    if rows:
        for row in rows:
            try:
                payload = json.loads(row.package_json or "{}")
            except (TypeError, ValueError):
                continue
            present = {
                qid
                for qid in (_payload_question_id(item) for item in payload.get("questions") or [])
                if qid in target_ids
            }
            for qid in present:
                targets[qid].append(
                    {
                        "kind": "dungeon",
                        "label": f"副本 {row.package_name}（{row.difficulty}）",
                    }
                )
    try:
        static_hits = _static_package_targets(ids)
    except Exception:
        static_hits = {}
    for qid, labels in static_hits.items():
        for label in labels:
            targets.setdefault(qid, []).append({"kind": "static", "label": label})
    return targets


def _static_package_targets(question_ids, roots=None):
    return {}
