# -*- coding: utf-8 -*-
"""Daily export bundle for the headless server.

After the early-morning publication run the server has two things the teacher needs

outside the web UI:

* yesterday's graded homework correction booklet (错题订正版, DOCX);
* today's generated daily homework pack (每日作业题包, DOCX).

``export_daily_bundle`` writes both into ``<root>/<YYYY-MM-DD>/`` together with
the publication report, a machine-readable manifest and one ZIP archive.  A
signed download token lets the Server酱 notification open the ZIP from a phone
without exposing the export directory.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import shutil
import time
import zipfile
from urllib.parse import quote
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from mathbank.database import PracticeDraft, Student
from mathbank.homework_export import build_wrong_docx
from mathbank.homework_pack import configured_student_ids
from mathbank.homework_pack import export_docx as export_homework_docx
from mathbank.homework_pack import is_homework_pack
from mathbank.homework_service import HomeworkSubmission, wrong_book_for_submission
from mathbank.paths import DATA_BACKUP_DIR, ENV_FILE, SYSTEM_GENERATED_DIR

BEIJING = dt.timezone(dt.timedelta(hours=8))
DEFAULT_KEEP_DAYS = 14
DEFAULT_TOKEN_TTL_HOURS = 168
_LOGGER = logging.getLogger(__name__)
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SECRET_FILE = SYSTEM_GENERATED_DIR / "daily_export_secret"


def beijing_today() -> str:
    return dt.datetime.now(BEIJING).date().isoformat()


def export_root() -> Path:
    """Return the configured export directory (default under data_backup)."""

    configured = os.environ.get("MATHBANK_DAILY_EXPORT_DIR", "").strip()
    return Path(configured).expanduser() if configured else DATA_BACKUP_DIR / "daily_exports"


def _env() -> dict[str, str]:
    """Read ``.env`` without importing the web app (used by the CLI too)."""

    values: dict[str, str] = {}
    try:
        if ENV_FILE.is_file():
            for raw_line in ENV_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip().strip('"').strip("'")
    except OSError:
        pass
    values.update({key: value for key, value in os.environ.items()})
    return values


def public_base_url() -> str:
    """Return the URL prefix used in the download link."""

    configured = _env().get("MATHBANK_PUBLIC_BASE_URL", "").strip()
    if configured:
        return configured.rstrip("/")
    portal = _env().get("GAME_PORTAL_URL", "").strip()
    if portal.endswith("/dungeon-game"):
        return portal[: -len("/dungeon-game")].rstrip("/")
    return ""  # same-origin relative download unless explicitly configured


def _secret() -> bytes:
    configured = _env().get("MATHBANK_DAILY_EXPORT_SECRET", "").strip()
    if configured:
        return configured.encode("utf-8")
    try:
        if _SECRET_FILE.is_file():
            stored = _SECRET_FILE.read_text(encoding="utf-8").strip()
            if stored:
                return stored.encode("utf-8")
        _SECRET_FILE.parent.mkdir(parents=True, exist_ok=True)
        stored = secrets.token_urlsafe(32)
        _SECRET_FILE.write_text(stored, encoding="utf-8")
        os.chmod(_SECRET_FILE, 0o600)
        return stored.encode("utf-8")
    except OSError:
        # A stable in-process fallback is better than breaking the export.
        _LOGGER.exception("无法读取/创建导出签名密钥，本次链接仅本进程有效")
        return secrets.token_urlsafe(32).encode("utf-8")


def build_download_token(
    date_text: str, filename: str, *, ttl_hours: int = DEFAULT_TOKEN_TTL_HOURS
) -> str:
    expires = int(time.time()) + max(1, int(ttl_hours)) * 3600
    payload = f"{date_text}/{filename}:{expires}".encode("utf-8")
    signature = hmac.new(_secret(), payload, hashlib.sha256).hexdigest()
    return f"{expires}.{signature}"


def verify_download_token(date_text: str, filename: str, token: str) -> bool:
    try:
        expires_text, signature = str(token or "").split(".", 1)
        expires = int(expires_text)
    except (TypeError, ValueError):
        return False
    if expires < int(time.time()):
        return False
    payload = f"{date_text}/{filename}:{expires}".encode("utf-8")
    expected = hmac.new(_secret(), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, expected)


def download_url(date_text: str, filename: str, *, ttl_hours: int = DEFAULT_TOKEN_TTL_HOURS) -> str:
    token = build_download_token(date_text, filename, ttl_hours=ttl_hours)
    # The token signs the raw (decoded) path; the URL itself is percent-encoded
    # so Chinese names and parentheses survive WeChat's Markdown parser.
    quoted = quote(str(filename), safe="/")
    return f"{public_base_url()}/api/daily-exports/{date_text}/{quoted}?token={token}"


def _safe_name(value: Any, fallback: str) -> str:
    text = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", str(value or "")).strip().strip(".")
    return text[:80] or fallback


def _utc_window(date_text: str, *, days_ago: int) -> tuple[dt.datetime, dt.datetime]:
    target = dt.date.fromisoformat(date_text) - dt.timedelta(days=days_ago)
    start = (
        dt.datetime.combine(target, dt.time.min, tzinfo=BEIJING)
        .astimezone(dt.timezone.utc)
        .replace(tzinfo=None)
    )
    return start, start + dt.timedelta(days=1)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_file(path: Path, data: bytes) -> dict[str, Any]:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return {"file": path.name, "bytes": len(data), "sha256": _sha256(path)}


def _correction_files(db: Session, date_text: str, day_dir: Path) -> tuple[list[dict], list[str]]:
    start, end = _utc_window(date_text, days_ago=1)
    rows = (
        db.query(HomeworkSubmission)
        .filter(
            HomeworkSubmission.status == "completed",
            HomeworkSubmission.reviewed_at.isnot(None),
            HomeworkSubmission.reviewed_at >= start,
            HomeworkSubmission.reviewed_at < end,
            HomeworkSubmission.wrong_count > 0,
            # 每日流程只取“每日作业题包”的图片批改；pack_id=0 的一模区卷
            # 属于另一条工作流，不进入每日订正消息。
            HomeworkSubmission.pack_id > 0,
        )
        .order_by(HomeworkSubmission.student_id.asc(), HomeworkSubmission.id.asc())
        .all()
    )
    entries: list[dict[str, Any]] = []
    errors: list[str] = []
    for row in rows:
        try:
            book = wrong_book_for_submission(int(row.id))
            if not book or not book.get("items"):
                continue
            data = build_wrong_docx(
                book["student_name"],
                book["items"],
                title_label=str(book.get("district_name") or "每日作业"),
            )
            name = _safe_name(
                f"{book['student_name']}_{book.get('district_name') or '作业'}_订正_{date_text}",
                f"submission-{row.id}",
            )
            path = day_dir / "corrections" / f"{name}.docx"
            written = _write_file(path, data)
            entries.append({
                "kind": "correction",
                "student_id": int(row.student_id),
                "student_name": book["student_name"],
                "source_id": int(row.id),
                "source_label": str(book.get("district_name") or ""),
                "wrong_count": len(book["items"]),
                **written,
                "relative_path": str(path.relative_to(day_dir)),
            })
        except Exception as exc:  # noqa: BLE001 - one broken file must not abort the day
            _LOGGER.exception("订正版导出失败 submission=%s", row.id)
            errors.append(f"订正 submission {row.id}: {type(exc).__name__}: {exc}")
    return entries, errors


def _homework_files(db: Session, date_text: str, day_dir: Path) -> tuple[list[dict], list[str]]:
    drafts = (
        db.query(PracticeDraft)
        .filter(PracticeDraft.practice_date == date_text)
        .all()
    )
    latest: dict[int, PracticeDraft] = {}
    for draft in drafts:
        if not is_homework_pack(draft):
            continue
        if str(draft.status or "") not in {"draft", "reviewed", "published"}:
            continue
        key = int(draft.student_id)
        current = latest.get(key)
        if current is None or (int(draft.version or 0), int(draft.id)) > (
            int(current.version or 0), int(current.id)
        ):
            latest[key] = draft

    allowed = configured_student_ids()
    if allowed is not None:
        latest = {student_id: draft for student_id, draft in latest.items() if student_id in allowed}

    students = {
        int(row.id): row
        for row in db.query(Student).filter(Student.id.in_(list(latest) or [-1])).all()
    }
    entries: list[dict[str, Any]] = []
    errors: list[str] = []
    for student_id in sorted(latest):
        draft = latest[student_id]
        student = students.get(student_id)
        name = student.name if student else f"学生{student_id}"
        try:
            data, diagnostics = export_homework_docx(db, draft)
            filename = _safe_name(f"{name}_每日作业_{date_text}", f"homework-{draft.id}")
            path = day_dir / "homework" / f"{filename}.docx"
            written = _write_file(path, data)
            entries.append({
                "kind": "homework",
                "student_id": student_id,
                "student_name": name,
                "source_id": int(draft.id),
                "source_label": str(draft.title or ""),
                "question_count": len(json.loads(draft.question_ids_json or "[]") or []),
                "warnings": list((diagnostics or {}).get("warnings") or []),
                **written,
                "relative_path": str(path.relative_to(day_dir)),
            })
        except Exception as exc:  # noqa: BLE001 - per-student isolation
            _LOGGER.exception("每日作业导出失败 student=%s draft=%s", student_id, draft.id)
            errors.append(f"作业 student {student_id}: {type(exc).__name__}: {exc}")
    return entries, errors


def _write_manifest(day_dir: Path, payload: dict[str, Any]) -> Path:
    path = day_dir / "manifest.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _build_zip(day_dir: Path, zip_path: Path) -> None:
    tmp = zip_path.with_name(zip_path.name + ".tmp")
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(day_dir.rglob("*")):
            if not path.is_file() or path == zip_path or path.name.endswith(".tmp"):
                continue
            archive.write(path, path.relative_to(day_dir).as_posix())
    os.replace(tmp, zip_path)


def _cleanup_old(root: Path, keep_days: int) -> list[str]:
    removed: list[str] = []
    cutoff = (dt.date.fromisoformat(beijing_today()) - dt.timedelta(days=max(1, keep_days))).isoformat()
    try:
        children = list(root.iterdir())
    except OSError:
        return removed
    for child in children:
        if not child.is_dir() or not _DATE_RE.match(child.name) or child.name >= cutoff:
            continue
        try:
            shutil.rmtree(child)
            removed.append(child.name)
        except OSError:
            _LOGGER.exception("清理旧导出目录失败: %s", child)
    return removed


def _send_wechat(title: str, body: str) -> dict[str, Any]:
    return {"success": False, "code": "OFFLINE", "message": "未启用推送"}


def export_daily_bundle(
    db: Session,
    date_text: str | None = None,
    *,
    report_path: str | Path | None = None,
    notify: bool | None = None,
    keep_days: int | None = None,
) -> dict[str, Any]:
    """Write corrections + today's homework packs for one Beijing calendar day."""

    job_date = str(date_text or beijing_today())
    if not _DATE_RE.match(job_date):
        raise ValueError("date_text 必须是 YYYY-MM-DD")
    if notify is None:
        notify = (_env().get("MATHBANK_DAILY_EXPORT_NOTIFY", "0").strip().lower()
                  not in {"0", "false", "no", "off"})
    keep = keep_days if keep_days is not None else int(
        _env().get("MATHBANK_DAILY_EXPORT_KEEP_DAYS", DEFAULT_KEEP_DAYS) or DEFAULT_KEEP_DAYS
    )

    root = export_root()
    day_dir = root / job_date
    for sub in ("corrections", "homework"):
        target = day_dir / sub
        if target.is_dir():
            for stale in target.glob("*.docx"):
                try:
                    stale.unlink()
                except OSError:
                    _LOGGER.exception("清理旧导出文件失败: %s", stale)
        target.mkdir(parents=True, exist_ok=True)

    corrections, correction_errors = _correction_files(db, job_date, day_dir)
    homework, homework_errors = _homework_files(db, job_date, day_dir)

    report_file = ""
    if report_path:
        source = Path(report_path)
        if source.is_file():
            target = day_dir / "publish-report.txt"
            target.write_bytes(source.read_bytes())
            report_file = target.name

    manifest = {
        "job_date": job_date,
        "generated_at": dt.datetime.now(BEIJING).isoformat(),
        "export_root": str(root),
        "report_file": report_file,
        "counts": {"corrections": len(corrections), "homework": len(homework)},
        "files": corrections + homework,
        "errors": correction_errors + homework_errors,
    }
    manifest_path = _write_manifest(day_dir, manifest)

    zip_name = f"daily-{job_date}.zip"
    zip_path = day_dir / zip_name
    _build_zip(day_dir, zip_path)
    manifest["zip"] = {"file": zip_name, "bytes": zip_path.stat().st_size, "sha256": _sha256(zip_path)}
    _write_manifest(day_dir, manifest)

    zip_link = download_url(job_date, zip_name)
    notification: dict[str, Any] = {"sent": False}
    if notify:
        title = f"题包与订正 · {job_date}"
        lines: list[str] = []
        if homework:
            lines.append(f"**今日作业题包**（{len(homework)} 份）")
            for item in homework:
                link = download_url(job_date, item["relative_path"])
                lines.append(f"[{item['file']}]({link})")
        if corrections:
            if lines:
                lines.append("")
            lines.append(f"**昨日订正版**（{len(corrections)} 份）")
            for item in corrections:
                link = download_url(job_date, item["relative_path"])
                lines.append(f"[{item['file']}]({link})")
        lines.extend(["", "链接 7 天内有效；可直接保存或转发到文件传输助手。"])
        notification = {
            "sent": True,
            **_send_wechat(title, "\n".join(lines)),
            "files": [item["relative_path"] for item in homework + corrections],
        }

    removed = _cleanup_old(root, keep)
    return {
        "job_date": job_date,
        "dir": str(day_dir),
        "manifest": str(manifest_path),
        "zip": str(zip_path),
        "zip_bytes": zip_path.stat().st_size,
        "zip_download_url": zip_link,
        "counts": manifest["counts"],
        "files": [item["relative_path"] for item in corrections + homework],
        "errors": manifest["errors"],
        "notification": notification,
        "removed_old_dirs": removed,
    }
