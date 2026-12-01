"""Cloud relay helpers for publishing module-four packages and results."""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from pathlib import Path
from typing import Iterable
from urllib.parse import urlencode

import requests

from mathbank.asset_security import (
    AssetSecurityError,
    InvalidImageError,
    normalize_raster_image,
    resolve_upload_asset,
)


MAX_PACKAGE_BYTES = 100 * 1024 * 1024
MAX_PACKAGE_FILES = 2000
MAX_PACKAGE_IMAGE_BYTES = 10 * 1024 * 1024
MAX_PACKAGE_JSON_BYTES = 5 * 1024 * 1024
MAX_PACKAGE_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
MARKDOWN_IMAGE_RE = re.compile(
    r"!\[.*?\]\((?:/static/uploads/|static/uploads/|/uploads/|uploads/)?([^)]+)\)"
)


def validate_sync_key(value: str) -> str:
    """Validate a relay key before it is placed in an HTTP header.

    HTTP header values used by ``requests`` must stay within the visible
    ASCII range.  Rejecting non-ASCII/control characters here turns the
    otherwise opaque ``latin-1`` encoding exception into an actionable
    configuration error.
    """

    key = str(value or "").strip()
    if not key:
        return ""
    if any(not 0x21 <= ord(character) <= 0x7E for character in key):
        raise ValueError("云端同步密钥只能包含 ASCII 英文、数字和可打印符号，不能包含中文、空格或控制字符")
    return key


def _asset_reference_values(question: dict) -> Iterable[str]:
    for value in question.get("image_paths") or []:
        if value:
            yield str(value)
    for field in ("content", "explanation"):
        for match in MARKDOWN_IMAGE_RE.finditer(str(question.get(field) or "")):
            yield match.group(1)


def collect_package_assets(
    payload: dict,
    *,
    uploads_dir: str | Path,
    upload_url_prefix: str = "static/uploads",
) -> list[tuple[str, Path]]:
    """Resolve and deduplicate only raster assets referenced by a game package."""

    root = Path(uploads_dir).resolve()
    found: dict[str, Path] = {}
    for question in payload.get("questions", []):
        if not isinstance(question, dict):
            continue
        for reference in _asset_reference_values(question):
            path = resolve_upload_asset(
                reference,
                uploads_dir=root,
                url_prefix=upload_url_prefix,
                require_file=True,
            )
            relative = path.relative_to(root).as_posix()
            found.setdefault(relative, path)
    return sorted(found.items())


def build_package_archive(
    payload: dict,
    *,
    uploads_dir: str | Path,
    upload_url_prefix: str = "static/uploads",
) -> bytes:
    """Create a portable package archive without copying unrelated uploads."""

    assets = collect_package_assets(
        payload,
        uploads_dir=uploads_dir,
        upload_url_prefix=upload_url_prefix,
    )
    package_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("package.json", package_json)
        for relative, path in assets:
            data = path.read_bytes()
            if len(data) > MAX_PACKAGE_IMAGE_BYTES:
                raise ValueError(f"package image is too large: {relative}")
            archive.writestr(f"assets/{relative}", data)
    if output.tell() > MAX_PACKAGE_BYTES:
        raise ValueError("package archive is too large")
    return output.getvalue()


def _safe_archive_name(name: str) -> str:
    value = str(name or "").replace("\\", "/")
    if not value or value.startswith("/") or "\x00" in value:
        raise ValueError("invalid package archive path")
    parts = value.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError("invalid package archive path")
    return value


def read_package_archive(raw: bytes) -> tuple[dict, dict[str, bytes]]:
    """Read and validate a package archive before any asset is persisted."""

    if len(raw) > MAX_PACKAGE_BYTES:
        raise ValueError("package archive is too large")
    assets: dict[str, bytes] = {}
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise ValueError("invalid package archive") from exc
    with archive:
        members = archive.infolist()
        if len(members) > MAX_PACKAGE_FILES:
            raise ValueError("package archive contains too many files")
        if sum(member.file_size for member in members) > MAX_PACKAGE_UNCOMPRESSED_BYTES:
            raise ValueError("package archive expands beyond the size limit")
        package_raw = None
        seen_names: set[str] = set()
        for member in members:
            name = _safe_archive_name(member.filename)
            if member.is_dir() or member.file_size > MAX_PACKAGE_IMAGE_BYTES:
                raise ValueError("invalid or oversized package archive member")
            if name in seen_names:
                raise ValueError("duplicate package archive member")
            seen_names.add(name)
            if name == "package.json":
                if member.file_size > MAX_PACKAGE_JSON_BYTES:
                    raise ValueError("package.json is too large")
                package_raw = archive.read(member)
            elif name.startswith("assets/"):
                relative = _safe_archive_name(name[len("assets/"):])
                if relative in assets:
                    raise ValueError("duplicate package asset")
                image_raw = archive.read(member)
                try:
                    normalize_raster_image(image_raw)
                except (InvalidImageError, ValueError) as exc:
                    raise ValueError(f"invalid package image: {relative}") from exc
                assets[relative] = image_raw
            else:
                raise ValueError("package archive contains an unknown file")
    if package_raw is None:
        raise ValueError("package archive is missing package.json")
    try:
        payload = json.loads(package_raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("package.json is invalid") from exc
    if not isinstance(payload, dict):
        raise ValueError("package.json must contain an object")
    return payload, assets


def persist_package_assets(
    assets: dict[str, bytes],
    *,
    uploads_dir: str | Path,
    upload_url_prefix: str = "static/uploads",
) -> None:
    """Persist validated assets without overwriting a different existing file."""

    root = Path(uploads_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    for relative, raw in assets.items():
        target = resolve_upload_asset(
            f"/{upload_url_prefix}/{relative}",
            uploads_dir=root,
            url_prefix=upload_url_prefix,
            require_file=False,
        )
        if target.exists():
            if hashlib.sha256(target.read_bytes()).digest() != hashlib.sha256(raw).digest():
                raise ValueError(f"package asset conflicts with an existing file: {relative}")
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.cloud-tmp")
        temporary.write_bytes(raw)
        temporary.replace(target)


def _cloud_url(base_url: str, path: str) -> str:
    base = str(base_url or "").strip().rstrip("/")
    if not base:
        raise ValueError("cloud sync URL is not configured")
    return f"{base}{path}"


def publish_package(base_url: str, sync_key: str, archive: bytes, *, timeout: float = 30.0) -> dict:
    sync_key = validate_sync_key(sync_key)
    if not sync_key:
        raise ValueError("云端同步密钥尚未配置")
    response = requests.post(
        _cloud_url(base_url, "/api/cloud/packages"),
        headers={"X-MathBank-Sync-Key": sync_key},
        files={"archive": ("mathbank-game-package.zip", archive, "application/zip")},
        timeout=timeout,
    )
    data = response.json()
    if not response.ok:
        raise ValueError(data.get("detail") or data.get("message") or f"cloud publish failed ({response.status_code})")
    return data


def publish_game_dungeon_archive(
    base_url: str,
    sync_key: str,
    dungeon_id: str,
    difficulty: str | None,
    archive: bytes,
    *,
    timeout: float = 60.0,
) -> dict:
    """Publish one immutable game-dungeon archive to the configured cloud."""

    sync_key = validate_sync_key(sync_key)
    if not sync_key:
        raise ValueError("cloud sync key is not configured")
    response = requests.post(
        _cloud_url(
            base_url,
            (f"/api/cloud/game-source/dungeons/{dungeon_id}/packages/import-archive"
             if difficulty is None else
             f"/api/cloud/game-source/dungeons/{dungeon_id}/packages/{difficulty}/import-archive"),
        ),
        headers={"X-MathBank-Sync-Key": sync_key},
        files={"archive": ("mathbank-game-dungeon.zip", archive, "application/zip")},
        timeout=timeout,
    )
    try:
        data = response.json()
    except ValueError as exc:
        raise ValueError(
            f"cloud game-dungeon publish returned invalid JSON ({response.status_code})"
        ) from exc
    if not response.ok:
        error = data.get("detail") or data.get("message") or f"cloud publish failed ({response.status_code})"
        if isinstance(error, dict):
            error = error.get("message") or error.get("code") or str(error)
        raise ValueError(str(error))
    return data


def publish_student_assignment(
    base_url: str,
    sync_key: str,
    archive: bytes,
    *,
    conflict_policy: str = "replace",
    timeout: float = 30.0,
) -> dict:
    """Merge one student's package, optionally refusing a different same-day assignment."""

    sync_key = validate_sync_key(sync_key)
    if not sync_key:
        raise ValueError("云端同步密钥尚未配置")
    if conflict_policy not in {"replace", "skip_different"}:
        raise ValueError("unsupported student assignment conflict policy")
    path = "/api/cloud/packages/student-assignment"
    if conflict_policy != "replace":
        path += "?" + urlencode({"conflict_policy": conflict_policy})
    response = requests.post(
        _cloud_url(base_url, path),
        headers={"X-MathBank-Sync-Key": sync_key},
        files={"archive": ("mathbank-game-student-package.zip", archive, "application/zip")},
        timeout=timeout,
    )
    try:
        data = response.json()
    except ValueError as exc:
        raise ValueError(f"cloud student package sync returned invalid JSON ({response.status_code})") from exc
    if not response.ok:
        raise ValueError(data.get("detail") or data.get("message") or f"cloud student package sync failed ({response.status_code})")
    return data


def publish_audio_config(
    base_url: str,
    sync_key: str,
    assignment_id: str,
    audio_config: dict,
    *,
    timeout: float = 30.0,
) -> dict:
    """Update only the feedback audio policy for an existing cloud package."""

    sync_key = validate_sync_key(sync_key)
    if not sync_key:
        raise ValueError("云端同步密钥尚未配置")
    response = requests.post(
        _cloud_url(base_url, f"/api/cloud/packages/{assignment_id}/audio-config"),
        headers={"X-MathBank-Sync-Key": sync_key, "Content-Type": "application/json"},
        json=audio_config,
        timeout=timeout,
    )
    data = response.json()
    if not response.ok:
        raise ValueError(data.get("detail") or data.get("message") or f"cloud audio update failed ({response.status_code})")
    return data


def fetch_results(base_url: str, sync_key: str, sync_id: str, *, timeout: float = 30.0) -> dict:
    response = requests.get(
        _cloud_url(base_url, f"/api/cloud/packages/{sync_id}/results"),
        headers={"X-MathBank-Sync-Key": sync_key},
        timeout=timeout,
    )
    data = response.json()
    if not response.ok:
        raise ValueError(data.get("detail") or data.get("message") or f"cloud result fetch failed ({response.status_code})")
    return data


def acknowledge_results(
    base_url: str,
    sync_key: str,
    sync_id: str,
    submission_ids: list[str],
    *,
    timeout: float = 30.0,
) -> dict:
    response = requests.post(
        _cloud_url(base_url, f"/api/cloud/packages/{sync_id}/results/ack"),
        headers={"X-MathBank-Sync-Key": sync_key, "Content-Type": "application/json"},
        json={"submission_ids": submission_ids},
        timeout=timeout,
    )
    data = response.json()
    if not response.ok:
        raise ValueError(data.get("detail") or data.get("message") or f"cloud result acknowledgement failed ({response.status_code})")
    return data


def fetch_portal_results(base_url: str, sync_key: str, *, timeout: float = 30.0) -> dict:
    sync_key = validate_sync_key(sync_key)
    if not sync_key:
        raise ValueError("cloud sync key is not configured")
    response = requests.get(
        _cloud_url(base_url, "/api/cloud/game/portal/results"),
        headers={"X-MathBank-Sync-Key": sync_key},
        timeout=timeout,
    )
    data = response.json()
    if not response.ok:
        raise ValueError(data.get("detail") or data.get("message") or f"cloud game result fetch failed ({response.status_code})")
    return data


def fetch_game_run_feedbacks(base_url: str, sync_key: str, date: str,
                             *, timeout: float = 30.0) -> dict:
    """Fetch teacher-visible run feedback from the configured cloud portal."""

    sync_key = validate_sync_key(sync_key)
    if not sync_key:
        raise ValueError("cloud sync key is not configured")
    response = requests.get(
        _cloud_url(base_url, "/api/cloud/game/run-feedbacks"),
        headers={"X-MathBank-Sync-Key": sync_key},
        params={"date": str(date)},
        timeout=timeout,
    )
    try:
        data = response.json()
    except ValueError as exc:
        raise ValueError(
            f"cloud run-feedback request returned invalid JSON ({response.status_code})"
        ) from exc
    if not response.ok:
        error = data.get("detail") or data.get("message") or f"cloud run-feedback request failed ({response.status_code})"
        if isinstance(error, dict):
            error = error.get("message") or error.get("code") or str(error)
        raise ValueError(str(error))
    return data


def fetch_editable_game_resources(base_url: str, sync_key: str, student_uuid: str,
                                 *, timeout: float = 30.0) -> dict:
    sync_key = validate_sync_key(sync_key)
    if not sync_key:
        raise ValueError("cloud sync key is not configured")
    response = requests.get(
        _cloud_url(base_url, f"/api/cloud/game/resources/{student_uuid}/editable"),
        headers={"X-MathBank-Sync-Key": sync_key},
        timeout=timeout,
    )
    try:
        data = response.json()
    except ValueError as exc:
        raise ValueError(f"cloud resource request returned invalid JSON ({response.status_code})") from exc
    if not response.ok:
        error = data.get("detail") or data.get("message") or f"cloud resource request failed ({response.status_code})"
        if isinstance(error, dict):
            error = error.get("message") or error.get("code") or str(error)
        raise ValueError(str(error))
    return data


def fetch_module5_feedback(base_url: str, sync_key: str, student_uuid: str,
                           *, timeout: float = 30.0) -> dict:
    """Fetch one student's lesson feedback and detailed progress from the cloud copy."""

    sync_key = validate_sync_key(sync_key)
    if not sync_key:
        raise ValueError("cloud sync key is not configured")
    response = requests.get(
        _cloud_url(base_url, f"/api/cloud/module5-feedback/{student_uuid}"),
        headers={"X-MathBank-Sync-Key": sync_key},
        timeout=timeout,
    )
    try:
        data = response.json()
    except ValueError as exc:
        raise ValueError(f"cloud module5 feedback request returned invalid JSON ({response.status_code})") from exc
    if not response.ok:
        error = data.get("detail") or data.get("message") or f"cloud module5 feedback request failed ({response.status_code})"
        raise ValueError(str(error))
    return data


def push_game_resource_correction(base_url: str, sync_key: str, payload: dict,
                                  *, timeout: float = 30.0) -> tuple[int, dict]:
    sync_key = validate_sync_key(sync_key)
    if not sync_key:
        raise ValueError("cloud sync key is not configured")
    response = requests.post(
        _cloud_url(base_url, "/api/cloud/game/resources/manual-corrections"),
        headers={"X-MathBank-Sync-Key": sync_key, "Content-Type": "application/json"},
        json=payload,
        timeout=timeout,
    )
    try:
        data = response.json()
    except ValueError as exc:
        raise ValueError(f"cloud resource correction returned invalid JSON ({response.status_code})") from exc
    return response.status_code, data


def push_game_resource_config(base_url: str, sync_key: str, payload: dict,
                              *, timeout: float = 30.0) -> dict:
    """Push versioned resource settings while leaving all card-pool state untouched."""
    sync_key = validate_sync_key(sync_key)
    if not sync_key:
        raise ValueError("云端同步密钥尚未配置")
    response = requests.put(
        _cloud_url(base_url, "/api/cloud/game/resource-management"),
        headers={"X-MathBank-Sync-Key": sync_key, "Content-Type": "application/json"},
        json=payload,
        timeout=timeout,
    )
    try:
        data = response.json()
    except ValueError as exc:
        raise ValueError(f"cloud resource sync returned invalid JSON ({response.status_code})") from exc
    if not response.ok:
        error = data.get("detail") or data.get("message") or f"cloud resource sync failed ({response.status_code})"
        if isinstance(error, dict):
            error = error.get("message") or error.get("code") or str(error)
        raise ValueError(str(error))
    return data


def fetch_game_mail_resources(base_url: str, sync_key: str, *, timeout: float = 30.0) -> dict:
    sync_key = validate_sync_key(sync_key)
    if not sync_key:
        raise ValueError("cloud sync key is not configured")
    response = requests.get(
        _cloud_url(base_url, "/api/cloud/game/portal/mail/resources"),
        headers={"X-MathBank-Sync-Key": sync_key},
        timeout=timeout,
    )
    try:
        data = response.json()
    except ValueError as exc:
        raise ValueError(f"cloud mail resource catalog returned invalid JSON ({response.status_code})") from exc
    if not response.ok:
        error = data.get("detail") or data.get("message") or f"cloud mail resource catalog failed ({response.status_code})"
        if isinstance(error, dict):
            error = error.get("message") or error.get("code") or str(error)
        raise ValueError(str(error))
    return data


def push_game_mail(base_url: str, sync_key: str, payload: dict,
                   *, timeout: float = 30.0) -> tuple[int, dict]:
    sync_key = validate_sync_key(sync_key)
    if not sync_key:
        raise ValueError("cloud sync key is not configured")
    response = requests.post(
        _cloud_url(base_url, "/api/cloud/game/portal/mail"),
        headers={"X-MathBank-Sync-Key": sync_key, "Content-Type": "application/json"},
        json=payload,
        timeout=timeout,
    )
    try:
        data = response.json()
    except ValueError as exc:
        raise ValueError(f"cloud mail send returned invalid JSON ({response.status_code})") from exc
    return response.status_code, data


def push_game_question_report_resolution(base_url: str, sync_key: str, report_id: str,
                                         payload: dict, *, timeout: float = 30.0) -> tuple[int, dict]:
    """Ask the authoritative cloud service to resolve and reward one report."""

    sync_key = validate_sync_key(sync_key)
    if not sync_key:
        raise ValueError("cloud sync key is not configured")
    response = requests.post(
        _cloud_url(base_url, f"/api/cloud/game/question-reports/{report_id}/resolve"),
        headers={"X-MathBank-Sync-Key": sync_key, "Content-Type": "application/json"},
        json=payload,
        timeout=timeout,
    )
    try:
        data = response.json()
    except ValueError as exc:
        raise ValueError(
            f"cloud question report resolution returned invalid JSON ({response.status_code})"
        ) from exc
    return response.status_code, data


def acknowledge_portal_results(
    base_url: str,
    sync_key: str,
    run_ids: list[str],
    transaction_keys: list[str],
    *,
    account_student_uuids: list[str] | None = None,
    asset_keys: list[dict] | None = None,
    chest_attempts: list[dict] | None = None,
    question_report_ids: list[str] | None = None,
    timeout: float = 30.0,
) -> dict:
    sync_key = validate_sync_key(sync_key)
    if not sync_key:
        raise ValueError("cloud sync key is not configured")
    response = requests.post(
        _cloud_url(base_url, "/api/cloud/game/portal/results/ack"),
        headers={"X-MathBank-Sync-Key": sync_key, "Content-Type": "application/json"},
        json={
            "run_ids": run_ids,
            "transaction_keys": transaction_keys,
            "account_student_uuids": account_student_uuids or [],
            "asset_keys": asset_keys or [],
            "chest_attempts": chest_attempts or [],
            "question_report_ids": question_report_ids or [],
        },
        timeout=timeout,
    )
    data = response.json()
    if not response.ok:
        raise ValueError(data.get("detail") or data.get("message") or f"cloud game result acknowledgement failed ({response.status_code})")
    return data

